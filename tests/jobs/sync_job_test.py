from dbos import DBOS

import app.jobs.sync
from app.configuration.jobs import DEFAULT_JOB_QUEUE_NAME


def test_example_normal_task(dbos_runtime):
    assert app.jobs.sync.perform() is True


def test_queue_enqueues_sync_job_on_dbos_queue(dbos_runtime):
    handle = app.jobs.sync.queue()
    assert handle.get_result() is True


def test_sync_jobs_runs_enqueued_job_synchronously(sync_jobs):
    handle = app.jobs.sync.queue()
    assert handle.get_status().status == "SUCCESS"
    assert handle.get_result() is True


def test_clerk_sync_schedule_registered(dbos_runtime):
    schedules = DBOS.list_schedules()
    matching = [s for s in schedules if s["schedule_name"] == "clerk_sync_daily"]
    assert len(matching) == 1

    schedule = matching[0]
    assert schedule["schedule"] == "0 0 * * *"
    assert schedule["status"] == "ACTIVE"
    assert schedule["queue_name"] == DEFAULT_JOB_QUEUE_NAME
