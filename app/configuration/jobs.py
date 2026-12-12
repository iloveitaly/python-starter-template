"""
DBOS durable workflow, queue, and cron schedule configuration.

By default, the web process embeds DBOS and executes queued and scheduled jobs in-process.
Set DISABLED_EMBEDDED_WORKER=true on web and run `python worker.py` to move job execution to a dedicated worker process.
"""

import functools
from collections.abc import AsyncGenerator, Callable
from contextlib import ExitStack, asynccontextmanager

import dbos._scheduler
import funcy as f
import sentry_sdk
from dbos import DBOS, DBOSConfig, ScheduleInput
from fastapi import FastAPI

from app import log
from app.configuration.database import database_url
from app.constants import BUILD_COMMIT
from app.env import env, loose_env
from app.environments import is_integration_testing, is_productionish, is_testing
from app.utils.patching import hash_function_code

from activemodel.session_manager import global_session

DBOS_APP_NAME = "app"
"namespaces workflows, queues, and schedules inside the shared DBOS system tables"

DBOS_SYSTEM_SCHEMA = "dbos"
"dedicated Postgres schema where DBOS stores its internal tables, separate from app models in public"

DEFAULT_JOB_QUEUE_NAME = "default"
"name of the shared DBOS queue that all background and scheduled jobs are enqueued onto"

DEFAULT_WORKER_EXECUTOR_ID = "worker.1"
"fallback DBOS executor slot ID for standalone worker.py when Dokku's DYNO env var (<process>.<index>, e.g. worker.1) is unset; reusing the same ID across restarts lets DBOS recover interrupted workflows"

DBOS_SYS_DB_POOL_SIZE = 10
"max connections in DBOS's internal Postgres pool (separate from ActiveModel's pool); DBOS defaults to 20"

DBOS_MAX_EXECUTOR_THREADS = 16
"max threads in DBOS's ThreadPoolExecutor for running sync workflows concurrently; DBOS defaults to unbounded"

DBOS_SHUTDOWN_TIMEOUT_SEC = 20
"seconds DBOS.destroy() waits for in-flight workflows on shutdown; leaves headroom inside Dokku's default 30s stop window before SIGKILL"

DISABLED_EMBEDDED_WORKER = loose_env.bool("DISABLED_EMBEDDED_WORKER", False)
"when true, web only enqueues jobs instead of executing queued and scheduled jobs in-process; run `python worker.py` separately"


def build_dbos_config(*, executor_id: str | None = None) -> DBOSConfig:
    """
    Build the DBOS configuration dict from application environment settings.
    """

    config: DBOSConfig = {
        "name": DBOS_APP_NAME,
        "application_version": BUILD_COMMIT if is_productionish() else None,
        "system_database_url": database_url(),
        "dbos_system_schema": DBOS_SYSTEM_SCHEMA,
        # Dokku's scheduler-docker-local injects DYNO=<process_type>.<index> (e.g. web.1, worker.1) into each container;
        # passing it as executor_id lets DBOS crash recovery reclaim the same slot after restarts
        "executor_id": executor_id or loose_env.str("DYNO"),
        "sys_db_pool_size": DBOS_SYS_DB_POOL_SIZE,
        "max_executor_threads": DBOS_MAX_EXECUTOR_THREADS,
        "log_level": env.str("LOG_LEVEL", "INFO").upper(),
        # always enable DBOS native OTLP spans; non-production routes them to SinkholeSpanExporter in app/configuration/otlp.py
        "enable_otlp": True,
        "otel_attribute_format": "semconv",
    }

    if is_testing():
        # DBOS defaults to 1.0s notification polling; lower it in tests so queued workflows resolve quickly
        config["notification_listener_polling_interval_sec"] = 0.01

    return config


assert (
    hash_function_code(dbos._scheduler._enqueue_ticks)
    == "ec5830b543fc9a48dbdbe220c678449af757febee514190c47c10b1591996e56"
), (
    "dbos._scheduler._enqueue_ticks changed after upgrading dbos; "
    "check whether scheduled workflow IDs still use the 'sched-<schedule_name>-' prefix "
    "(or replace _find_schedule_for_workflow if DBOS added a schedule_name context API) and update this hash"
)
assert (
    hash_function_code(dbos._scheduler.trigger_schedule)
    == "6ffec57bb7e05752d90c691f60b2105f39ba54dfce9baebc938b09a44dc51428"
), (
    "dbos._scheduler.trigger_schedule changed after upgrading dbos; "
    "check whether manually triggered schedule workflow IDs still use the 'sched-<schedule_name>-' prefix "
    "and update _find_schedule_for_workflow and this hash"
)


def _find_schedule_for_workflow(
    workflow_id: str | None,
) -> tuple[str, str] | None:
    # DBOS has no runtime API on the context to read the triggering schedule, but its scheduler always assigns
    # workflow_id = "sched-<schedule_name>-<timestamp>" (and "sched-<schedule_name>-trigger-<timestamp>" for trigger_schedule);
    # ad-hoc queued/direct workflows get a plain UUID, so they return None and skip Sentry Crons monitoring
    if not workflow_id or not workflow_id.startswith("sched-"):
        return None

    for schedule in job_schedules():
        schedule_name = schedule.get("schedule_name")
        crontab = schedule.get("schedule")
        if (
            schedule_name
            and crontab
            and workflow_id.startswith(f"sched-{schedule_name}-")
        ):
            return (schedule_name, crontab)

    return None


def job_workflow[**P, R](perform_fn: Callable[P, R]) -> Callable[P, R]:
    """
    Register a job's perform function as a DBOS workflow named after its module, with Sentry telemetry, timing logs, and an isolated ActiveModel session.
    """

    job_name = perform_fn.__module__

    # DBOS defaults workflow names to __qualname__, which collides because every job module defines perform();
    # py-jobs-single-workflow enforces one workflow per job module, so __module__ is globally unique
    @DBOS.workflow(name=job_name)
    @functools.wraps(perform_fn)
    def _job_workflow(*args: P.args, **kwargs: P.kwargs) -> R:
        workflow_id = DBOS.workflow_id
        matched_schedule = _find_schedule_for_workflow(workflow_id)
        schedule_name = matched_schedule[0] if matched_schedule else None
        status = "error"

        # ExitStack composes conditional context managers (e.g. sentry_sdk.monitor for crons only)
        # and guarantees teardown runs in reverse order on both normal return and exception
        with ExitStack() as stack:
            # DBOS reuses worker threads in its ThreadPoolExecutor; clear thread-local structlog contextvars
            # on entry and exit so bindings from one job never leak into the next
            log.clear()
            stack.callback(log.clear)

            # isolate Sentry tags, breadcrumbs, and context per job run on the shared worker thread pool
            scope = stack.enter_context(sentry_sdk.isolation_scope())
            scope.set_tag("dbos.workflow_name", job_name)
            if workflow_id:
                scope.set_tag("dbos.workflow_id", workflow_id)
            scope.set_context(
                "dbos",
                {
                    "workflow_name": job_name,
                    "workflow_id": workflow_id,
                    "schedule_name": schedule_name,
                },
            )

            # Sentry Crons tracks IN_PROGRESS -> OK/ERROR check-ins and upserts the crontab monitor automatically
            # (alerting if a schedule stops firing); skipped for non-cron workflows and ad-hoc .queue() calls
            if matched_schedule:
                slug, crontab = matched_schedule
                stack.enter_context(
                    sentry_sdk.monitor(
                        monitor_slug=slug,
                        monitor_config={
                            "schedule": {
                                "type": "crontab",
                                "value": crontab,
                            },
                            "timezone": "UTC",
                        },
                    )
                )

            # DBOS does not log normal workflow start/completion at INFO; emit uniform timing logs for every job
            log.info("job started", job=job_name, workflow_id=workflow_id)
            stack.enter_context(
                f.log_durations(
                    lambda duration: log.info(
                        "job finished",
                        job=job_name,
                        workflow_id=workflow_id,
                        status=status,
                        duration=duration.strip(),
                    )
                )
            )

            try:
                # DBOS runs sync workflows on ThreadPoolExecutor threads with no FastAPI request session;
                # global_session() stores the session in a ContextVar so each thread gets its own isolated SQLAlchemy session
                with global_session():
                    result = perform_fn(*args, **kwargs)
            except Exception as exc:
                # DBOS catches workflow exceptions inside its worker thread without re-raising; capture while this
                # isolated Sentry scope is still active, then re-raise so Sentry Crons and DBOS both record the failure
                sentry_sdk.capture_exception(exc)
                raise

            status = "ok"
            return result

    return _job_workflow


def job_schedules() -> list[ScheduleInput]:
    """
    Return all recurring DBOS cron schedules to sync into Postgres on startup.
    """

    from app.jobs import clerk_sync, generate_sitemap, prune_dbos_workflows

    return [
        {
            "schedule_name": "clerk_sync_daily",
            "workflow_fn": clerk_sync.perform,
            # every day at midnight (UTC)
            "schedule": "0 0 * * *",
            "queue_name": DEFAULT_JOB_QUEUE_NAME,
        },
        {
            "schedule_name": "generate_sitemap_daily",
            "workflow_fn": generate_sitemap.perform,
            # every day at 03:30 UTC (offset from hourly jobs at :00)
            "schedule": "30 3 * * *",
            "queue_name": DEFAULT_JOB_QUEUE_NAME,
        },
        {
            "schedule_name": "prune_dbos_workflows_weekly",
            "workflow_fn": prune_dbos_workflows.perform,
            # every Sunday at 04:15 UTC
            "schedule": "15 4 * * 0",
            "queue_name": DEFAULT_JOB_QUEUE_NAME,
        },
    ]


def init_dbos(
    *,
    executor_id: str | None = None,
    execute_jobs: bool = True,
) -> None:
    """
    Initialize and launch the DBOS runtime in the current process.

    Called once on startup by FastAPI's `jobs_lifespan` (web), `worker.py` (standalone Dokku worker),
    and the `dbos_runtime` test fixture.

    When `execute_jobs=True` (default), this starts the in-process worker: DBOS spawns its
    ThreadPoolExecutor plus background queue-polling and cron-scheduler threads to execute jobs in
    this process, runs DBOS's internal schema migrations in the `dbos` schema, and recovers any
    workflows interrupted by a prior crash.

    When `execute_jobs=False` (`DISABLED_EMBEDDED_WORKER=true` on web), `DBOS.listen_queues([])`
    stops this process from dequeuing or executing jobs so it only connects to Postgres to enqueue
    workflows for a separate `worker.py` process. Callers still register queues and apply schedules
    after `init_dbos()` returns.
    """

    # DBOS requires every @DBOS.workflow to be imported before DBOS.launch() so crash recovery can find them
    import app.jobs  # noqa: F401

    DBOS(config=build_dbos_config(executor_id=executor_id))

    # must be called before DBOS.launch(): listening to no queues keeps web able to enqueue jobs while a separate worker.py executes them
    if not execute_jobs:
        DBOS.listen_queues([])

    # runs DBOS system schema migrations, starts its ThreadPoolExecutor + queue/scheduler threads, and recovers pending workflows
    DBOS.launch()


@asynccontextmanager
async def jobs_lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    """
    FastAPI lifespan hook that runs DBOS alongside the web server and drains workflows on shutdown.
    """

    # skip background DBOS threads in unit/route TestClient tests
    if is_testing() and not is_integration_testing():
        yield
        return

    execute_jobs = not DISABLED_EMBEDDED_WORKER
    init_dbos(execute_jobs=execute_jobs)

    # DBOS 3.x requires queues and schedules to be registered after launch, using *_async inside an active asyncio loop
    await DBOS.register_queue_async(DEFAULT_JOB_QUEUE_NAME)

    if not is_testing() and execute_jobs:
        await DBOS.apply_schedules_async(job_schedules())

        # Dokku container disks are ephemeral across deploys, so enqueue an immediate build if sitemap.xml is absent
        if is_productionish():
            from app.commands.generate_sitemap import sitemap
            from app.jobs import generate_sitemap

            assert sitemap.output is not None
            if not sitemap.output.exists():
                generate_sitemap.queue()

    log.info("dbos web runtime started", execute_jobs=execute_jobs)

    try:
        yield
    finally:
        # on SIGTERM/SIGINT (e.g. Dokku deploy or stop), Uvicorn exits the lifespan after draining HTTP requests;
        # DBOS.destroy() stops polling for new jobs, waits up to timeout_sec for in-flight workflows to finish,
        # and closes DBOS's thread pool and Postgres connections so jobs aren't killed mid-run (0 in tests avoids waiting)
        timeout_sec = 0 if is_testing() else DBOS_SHUTDOWN_TIMEOUT_SEC
        DBOS.destroy(workflow_completion_timeout_sec=timeout_sec)
        log.info("dbos web runtime stopped", timeout_sec=timeout_sec)
