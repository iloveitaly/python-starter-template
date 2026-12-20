import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path

import httpx2
import pytest
from dbos import DBOS, DBOSClient
from dbos_healthcheck import DEFAULT_PATH, start_healthcheck_server

from app import root
from app.configuration.database import database_url
from app.configuration.jobs import (
    DBOS_APP_NAME,
    DBOS_SYSTEM_SCHEMA,
    DEFAULT_JOB_QUEUE_NAME,
    init_dbos,
    job_schedules,
)

LOCALHOST = "127.0.0.1"
SYNC_WORKFLOW_NAME = "app.jobs.sync"
HTTP_TIMEOUT_SEC = 5.0
HEALTHCHECK_POLL_INTERVAL_SEC = 0.05
WORKER_STARTUP_TIMEOUT_SEC = 20.0
WORKER_SHUTDOWN_TIMEOUT_SEC = 15.0
WORKER_KILL_TIMEOUT_SEC = 5.0


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((LOCALHOST, 0))
        return int(sock.getsockname()[1])


def _healthcheck_url(port: int, path: str = DEFAULT_PATH) -> str:
    return f"http://{LOCALHOST}:{port}{path}"


def _wait_for_healthcheck_ready(
    port: int,
    proc: subprocess.Popen[str],
    log_path: Path,
) -> httpx2.Response:
    """
    Poll the worker healthcheck endpoint until it responds 200 OK or fail early if the subprocess exits.
    """

    deadline = time.monotonic() + WORKER_STARTUP_TIMEOUT_SEC
    last_status: int | None = None
    last_body: str | None = None

    while time.monotonic() < deadline:
        if proc.poll() is not None:
            worker_logs = log_path.read_text() if log_path.exists() else ""
            pytest.fail(
                f"worker.py exited prematurely with code {proc.returncode}\n{worker_logs}"
            )

        try:
            response = httpx2.get(_healthcheck_url(port), timeout=HTTP_TIMEOUT_SEC)
        except httpx2.TransportError:
            time.sleep(HEALTHCHECK_POLL_INTERVAL_SEC)
            continue

        if response.status_code == HTTPStatus.OK:
            return response

        last_status = response.status_code
        last_body = response.text
        time.sleep(HEALTHCHECK_POLL_INTERVAL_SEC)

    worker_logs = log_path.read_text() if log_path.exists() else ""
    pytest.fail(
        f"timed out waiting for HTTP 200 on port {port} "
        f"(last_status={last_status}, last_body={last_body})\n{worker_logs}"
    )


def test_worker_healthcheck_states(dbos_reset):
    stop_event = threading.Event()
    ready_event = threading.Event()

    with start_healthcheck_server(
        stop_event=stop_event,
        ready_event=ready_event,
        host=LOCALHOST,
        port=0,
    ) as server:
        pre_init = httpx2.get(_healthcheck_url(server.port), timeout=HTTP_TIMEOUT_SEC)
        assert pre_init.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert pre_init.headers["cache-control"] == "no-store"
        assert pre_init.json() == {
            "status": "unhealthy",
            "reason": "dbos not initialized",
        }

        init_dbos()
        DBOS.register_queue(DEFAULT_JOB_QUEUE_NAME, polling_interval_sec=0.05)
        DBOS.apply_schedules(job_schedules())

        # still 503 until ready_event signals queue and schedule registration finished
        pre_ready = httpx2.get(_healthcheck_url(server.port), timeout=HTTP_TIMEOUT_SEC)
        assert pre_ready.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert pre_ready.json() == {
            "status": "unhealthy",
            "reason": "worker starting",
        }

        ready_event.set()

        healthy = httpx2.get(_healthcheck_url(server.port), timeout=HTTP_TIMEOUT_SEC)
        assert healthy.status_code == HTTPStatus.OK
        assert healthy.json() == {"status": "ok"}

        head_response = httpx2.head(
            _healthcheck_url(server.port),
            timeout=HTTP_TIMEOUT_SEC,
        )
        assert head_response.status_code == HTTPStatus.OK
        assert head_response.content == b""

        not_found = httpx2.get(
            _healthcheck_url(server.port, "/unknown"),
            timeout=HTTP_TIMEOUT_SEC,
        )
        assert not_found.status_code == HTTPStatus.NOT_FOUND
        assert not_found.json() == {"status": "not_found"}

        # simulate SIGTERM graceful shutdown drain while DBOS is still running
        stop_event.set()
        draining = httpx2.get(_healthcheck_url(server.port), timeout=HTTP_TIMEOUT_SEC)
        assert draining.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert draining.json() == {
            "status": "unhealthy",
            "reason": "shutting down",
        }

        stop_event.clear()
        # keep destroy_registry=False so @job_workflow registrations persist across tests
        DBOS.destroy(workflow_completion_timeout_sec=0)

        destroyed = httpx2.get(_healthcheck_url(server.port), timeout=HTTP_TIMEOUT_SEC)
        assert destroyed.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert destroyed.json() == {
            "status": "unhealthy",
            "reason": "dbos not initialized",
        }


def test_standalone_worker_subprocess_serves_healthcheck_and_runs_jobs(
    dbos_reset,
    tmp_path: Path,
):
    port = _get_free_port()
    log_path = tmp_path / "worker.log"

    worker_env = dict(os.environ)
    worker_env["PYTHON_ENV"] = "test"
    worker_env["PYTHONPATH"] = str(root)
    worker_env["WORKER_HEALTHCHECK_HOST"] = LOCALHOST
    worker_env["WORKER_HEALTHCHECK_PORT"] = str(port)

    with log_path.open("w") as log_handle:
        proc = subprocess.Popen(
            [sys.executable, str(root / "worker.py")],
            cwd=root,
            env=worker_env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
        )

        try:
            response = _wait_for_healthcheck_ready(port, proc, log_path)
            assert response.json() == {"status": "ok"}

            client = DBOSClient(
                system_database_url=database_url(),
                dbos_system_schema=DBOS_SYSTEM_SCHEMA,
                application_name=DBOS_APP_NAME,
            )
            try:
                handle = client.enqueue(
                    {
                        "workflow_name": SYNC_WORKFLOW_NAME,
                        "queue_name": DEFAULT_JOB_QUEUE_NAME,
                    }
                )
                assert handle.get_result() is True
            finally:
                client.destroy()

            proc.send_signal(signal.SIGTERM)
            exit_code = proc.wait(timeout=WORKER_SHUTDOWN_TIMEOUT_SEC)
            assert exit_code == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=WORKER_KILL_TIMEOUT_SEC)
