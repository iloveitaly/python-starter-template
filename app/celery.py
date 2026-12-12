import asyncio
from multiprocessing import current_process
from typing import override

import celery_healthcheck
import whenever
from celery import Celery, signals
from celery.app.task import Task
from celery.schedules import crontab
from celery_once import QueueOnce

from activemodel import SessionManager
from activemodel.celery import register_celery_typeid_encoder
from activemodel.session_manager import global_session

from . import log, root
from .configuration.redis import redis_url
from .configuration.sentry import configure_sentry

# https://github.com/sbdchd/celery-types
Task.__class_getitem__ = classmethod(lambda cls, *args, **kwargs: cls)  # ty: ignore[missing-attribute]

register_celery_typeid_encoder()


class DBSessionTask(Task[..., object]):
    """
    Base task class that ensures a database session is available to the task.
    """

    abstract = True

    @override
    def __call__(self, *args, **kwargs):
        with global_session():
            return super().__call__(*args, **kwargs)


class QueueOnceWithDBSessionTask(QueueOnce):
    """
    queue-once subclass that ensures a database session is available to the task.
    """

    abstract = True

    @override
    def __call__(self, *args, **kwargs):
        with global_session():
            return super().__call__(*args, **kwargs)


class BaseTaskWithRetry(DBSessionTask):
    """
    Base task class with extended retry capabilities. The default retry sequence is very fast, we use a longer
    retry sequence in case an external system is down.

    This class extends the Celery Task class to implement a slower retry sequence,
    which is useful when dealing with external systems that might be temporarily down
    or rate limited.

    Attributes:
        autoretry_for (tuple): Exceptions that trigger automatic retry. Default is (Exception,),
                              which means any exception will trigger a retry.
        max_retries (int): Maximum number of retry attempts. Default is 20.
        retry_backoff (bool): Whether to use exponential backoff. Default is True.
        retry_backoff_max (int): Maximum backoff time in seconds.
        retry_jitter (bool): Whether to add random jitter to backoff. Default is True.
    """

    # prevents this from being registered as a task
    abstract = True

    autoretry_for = (Exception,)
    max_retries = 20
    retry_backoff = True
    # 12 hr max, takes ~10 backoffs to reach max
    retry_backoff_max = 12 * 60 * 60
    retry_jitter = True

    # TODO should probably add a CM for the database session here...


# TODO not currently used, would be better to have a pool for async execution. Need to consider a better approach here
#      and see what community options have been built.
class AsyncTask(Task[..., object]):
    abstract = True

    @override
    def __call__(self, *args, **kwargs):
        loop = asyncio.get_event_loop()
        return loop.run_until_complete(self.run(*args, **kwargs))

    @override
    async def run(self, *args, **kwargs):
        raise NotImplementedError


celery_app = Celery(
    # TODO why `tasks`? is there something better to use here?
    "tasks",
    broker=redis_url(),
    result_backend=redis_url(),
    redbeat_redis_url=redis_url(),
    task_cls=BaseTaskWithRetry,
)


@signals.worker_process_init.connect(weak=False)
def init_worker(**kwargs):
    # SessionManager caches one engine on its singleton, so a forked pool process inherits the parent's connection
    # pool and its sockets. Sharing them across processes surfaces as psycopg errors like "can't change 'autocommit'
    # now: connection in transaction status INTRANS" on the first task. close=False drops the inherited pool without
    # closing the parent's connections, per https://docs.sqlalchemy.org/en/20/core/pooling.html#pooling-multiprocessing
    SessionManager.get_instance().get_engine().dispose(close=False)


@signals.worker_process_shutdown.connect
def shutdown_worker(**kwargs):
    # Dispose engine pool per process
    SessionManager.get_instance().get_engine().dispose()


# ensures all job classes are available to celery and avoids circular imports
# that would be caused by adding them as a top-level import
celery_app.autodiscover_tasks(["app.jobs"])

# endpoint for running a TCP healthcheck on the container
celery_healthcheck.register(celery_app)

# define a hard timeout to limit infinitely running processes
# 35m is an arbitrary number, but should be long enough to handle most tasks
celery_app.conf.task_time_limit = 60 * 35

# keep results around for 30d, otherwise they are pulled from the flower UI and it's hard to see what happened
celery_app.conf.result_expires = 60 * 60 * 24 * 30

# By default, is a worker is killed without warning (OOM, etc) which can occur more easily in containerized environments
# the job will get into a stale state where it looks like it is executing indefinitely and will never be retried.
# in order to ensure that the job is retried if the process is killed abruptly, we need to enable two settings:
#
#   - acks_late: "The acks_late setting would be used when you need the task to be executed again if the worker (for some reason) crashes mid-execution"
#   - task_reject_on_worker_lost: job is not retried if the worker is lost
#
# References:
#
#   - https://stackoverflow.com/questions/45045980/what-different-between-task-reject-on-worker-lost-and-task-acks-late-in-celery
#   - https://stackoverflow.com/questions/69107860/celery-what-is-the-reason-to-have-acks-late-true-without-setting-task-reject-on
celery_app.conf.task_reject_on_worker_lost = True
celery_app.conf.task_acks_late = True

celery_app.conf.beat_schedule_filename = str(root / "tmp/celerybeat-schedule")

# beat is a singleton guarded by the RedBeat lock, whose TTL defaults to 5x the max loop interval (25m). On a redeploy
# the new beat starts while the old one holds the lock; if the old one is SIGKILLed it never releases it, and the new
# beat can't start until the TTL expires, which is far longer than a typical deploy window. Keep
# lock_timeout > max_loop_interval so a live beat always re-extends the lock before it expires.
celery_app.conf.beat_max_loop_interval = 60
celery_app.conf.redbeat_lock_timeout = 60 * 3


@signals.celeryd_init.connect
def init_sentry(**_kwargs):
    # according to sentry documentation, this must be done here, even if it's executed on application start
    # https://docs.sentry.io/platforms/python/integrations/celery/
    from sentry_sdk.integrations.celery import CeleryIntegration

    configure_sentry(integrations=[CeleryIntegration(monitor_beat_tasks=True)])


@signals.setup_logging.connect
def receiver_setup_logging(
    loglevel, logfile, format, colorize, **kwargs
):  # pragma: no cover
    # this ensures celery does not override our application's logging configuration
    pass


@signals.worker_process_init.connect
def worker_process_init_setup_logging(**kwargs):
    # TODO should add PID and worker ID to the log content, we want the `WARNING/ForkPoolWorker-8` ID in the logs
    #      https://github.com/celery/celery/discussions/9378
    # might need to grab this from? https://pypi.org/project/setproctitle/#history
    # log.local(celery_pid=sender.pid)
    pass


# tag all jobs with the job name (module path) and uuid for the task
@signals.task_prerun.connect
def on_task_prerun(sender, task_id, task, args, kwargs, **_kwargs):
    "https://github.com/hynek/structlog/issues/287#issuecomment-991182054"
    log.clear()
    log.local(
        celery_task_id=task_id,
        celery_task_name=task.name,
        # TODO unsure of perf penalty of this...
        celery_process_name=current_process().name,
        celery_process_pid=current_process().pid,
    )


# TODO below should be cleaned up and is probably overkill, need to determine exactly which one we should use
@signals.task_postrun.connect
def on_task_postrun(sender, task_id, task, args, kwargs, retval, state, **_kwargs):
    log.clear()


@signals.worker_shutdown.connect
def capture_worker_stop(sender, **kwargs):
    log.clear()


# celery.conf.app_name = "tasks"
# celery.conf.log_level = "INFO"

# https://stackoverflow.com/questions/26831103/avoiding-duplicate-tasks-in-celery-broker
celery_app.conf.ONCE = {
    "backend": "celery_once.backends.Redis",
    "settings": {"url": redis_url(), "default_timeout": 60 * 60},
}

celery_app.conf.beat_schedule = {
    "example_normal": {
        "task": "app.jobs.sync.perform",
        # can run sub-minute schedules
        "schedule": whenever.seconds(2).to_stdlib(),
    },
    "sync_clerk": {
        "task": "app.jobs.clerk_sync.perform",
        "schedule": crontab(minute="0", hour="0"),
    },
}
