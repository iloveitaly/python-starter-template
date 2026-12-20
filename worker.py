"""
Standalone DBOS worker entrypoint for running background jobs and cron schedules.

Designed to run as a dedicated Dokku process (e.g. `worker: "python worker.py"` in Procfile).
Set DISABLED_EMBEDDED_WORKER=true on the web process when running this separately.
"""

import signal
import threading
from types import FrameType

from dbos import DBOS
from dbos_healthcheck import DEFAULT_HOST, DEFAULT_PORT, start_healthcheck_server

from app import log
from app.configuration.jobs import (
    DBOS_SHUTDOWN_TIMEOUT_SEC,
    DEFAULT_JOB_QUEUE_NAME,
    DEFAULT_WORKER_EXECUTOR_ID,
    init_dbos,
    job_schedules,
)
from app.env import loose_env

SHUTDOWN_SIGNALS = (signal.SIGTERM, signal.SIGINT)

# Dokku's default local Docker scheduler (plugins/scheduler-docker-local/bin/scheduler-deploy-process-container)
# injects DYNO=<process_type>.<index> (e.g. "worker.1", "worker.2") into every deployed container;
# reusing that slot ID across restarts lets DBOS recover workflows interrupted when the container stopped
WORKER_EXECUTOR_ID = loose_env.str("DYNO") or DEFAULT_WORKER_EXECUTOR_ID

WORKER_HEALTHCHECK_HOST = loose_env.str("WORKER_HEALTHCHECK_HOST", DEFAULT_HOST)
WORKER_HEALTHCHECK_PORT = loose_env.int("WORKER_HEALTHCHECK_PORT", DEFAULT_PORT)


def run_worker() -> None:
    """
    Launch the DBOS worker runtime and HTTP healthcheck server, blocking until SIGTERM or SIGINT triggers graceful shutdown.
    """

    stop_event = threading.Event()
    ready_event = threading.Event()
    received_signal: int | None = None

    def request_shutdown(signum: int, _frame: FrameType | None) -> None:
        nonlocal received_signal
        received_signal = signum
        stop_event.set()

    # overwrite app.configuration.signals' SIGTERM handler so Dokku stops drain workflows instead of exiting immediately
    for sig in SHUTDOWN_SIGNALS:
        signal.signal(sig, request_shutdown)

    # start before init_dbos() so probes receive 503 during DBOS schema migrations/recovery/registration and while draining on shutdown
    with start_healthcheck_server(
        stop_event=stop_event,
        ready_event=ready_event,
        host=WORKER_HEALTHCHECK_HOST,
        port=WORKER_HEALTHCHECK_PORT,
    ):
        init_dbos(executor_id=WORKER_EXECUTOR_ID)
        DBOS.register_queue(DEFAULT_JOB_QUEUE_NAME)
        DBOS.apply_schedules(job_schedules())
        ready_event.set()
        log.info(
            "dbos worker ready",
            executor_id=WORKER_EXECUTOR_ID
        )

        try:
            stop_event.wait()
            log.info(
                "dbos worker shutting down",
                executor_id=WORKER_EXECUTOR_ID,
                signal_name=signal.Signals(received_signal).name
                if received_signal is not None
                else None,
            )
        finally:
            # stop polling for new jobs, wait for in-flight workflows to finish, and close DBOS's Postgres connections
            DBOS.destroy(workflow_completion_timeout_sec=DBOS_SHUTDOWN_TIMEOUT_SEC)
            log.info("dbos worker stopped", timeout_sec=DBOS_SHUTDOWN_TIMEOUT_SEC)


if __name__ == "__main__":
    run_worker()
