from dbos import DBOS
from flexmock import flexmock
import pytest
import sentry_sdk
import structlog.contextvars
from whenever import ZonedDateTime

from app import log
import app.commands.generate_sitemap
import app.jobs.generate_sitemap
import app.jobs.prune_dbos_workflows
import app.jobs.sync
from app.jobs.prune_dbos_workflows import prune_workflows_before


def test_prune_workflows_before_deletes_only_expired_workflows(dbos_runtime):
    handle = app.jobs.sync.queue()
    handle.get_result()
    workflow_id = handle.workflow_id

    past_cutoff = ZonedDateTime.now("UTC").subtract(years=2).to_instant().format_iso()
    assert prune_workflows_before(past_cutoff) == 0
    assert len(DBOS.list_workflows(workflow_ids=[workflow_id])) == 1

    future_cutoff = ZonedDateTime.now("UTC").add(minutes=5).to_instant().format_iso()
    deleted_count = prune_workflows_before(future_cutoff)
    assert deleted_count >= 1
    assert DBOS.list_workflows(workflow_ids=[workflow_id]) == []


def test_prune_dbos_workflows_perform_keeps_recent_history(dbos_runtime):
    handle = app.jobs.sync.queue()
    handle.get_result()

    app.jobs.prune_dbos_workflows.perform()
    assert len(DBOS.list_workflows(workflow_ids=[handle.workflow_id])) == 1


def test_job_workflow_captures_exceptions_in_sentry(dbos_runtime, monkeypatch):
    captured: list[BaseException] = []
    monkeypatch.setattr(sentry_sdk, "capture_exception", captured.append)

    flexmock(app.commands.generate_sitemap).should_receive("perform").once().and_raise(
        RuntimeError("boom")
    )

    with pytest.raises(RuntimeError, match="boom"):
        app.jobs.generate_sitemap.perform()

    assert len(captured) == 1
    assert isinstance(captured[0], RuntimeError)


def test_job_workflow_uses_sentry_monitor_only_for_scheduled_runs(
    dbos_runtime, monkeypatch
):
    monitor_calls: list[tuple[str | None, object]] = []
    real_monitor = sentry_sdk.monitor

    def spy_monitor(monitor_slug=None, monitor_config=None):
        monitor_calls.append((monitor_slug, monitor_config))
        return real_monitor(monitor_slug=monitor_slug, monitor_config=monitor_config)

    monkeypatch.setattr(sentry_sdk, "monitor", spy_monitor)

    flexmock(app.commands.generate_sitemap).should_receive("perform").twice()

    # ad-hoc queued run should not emit a cron monitor check-in
    ad_hoc_handle = app.jobs.generate_sitemap.queue()
    ad_hoc_handle.get_result()
    assert monitor_calls == []

    # scheduled run should emit a cron monitor check-in with matching crontab config
    sched_handle = DBOS.trigger_schedule("generate_sitemap_daily")
    sched_handle.get_result()
    assert monitor_calls == [
        (
            "generate_sitemap_daily",
            {
                "schedule": {"type": "crontab", "value": "30 3 * * *"},
                "timezone": "UTC",
            },
        )
    ]


def test_job_workflow_clears_structlog_contextvars(dbos_runtime):
    observed_during_job: dict[str, object] = {}

    def fake_perform():
        observed_during_job.update(structlog.contextvars.get_contextvars())
        log.local(leaked_from_job="yes")

    flexmock(app.commands.generate_sitemap).should_receive("perform").once().replace_with(
        fake_perform
    )

    log.local(stale_before_job="yes")
    app.jobs.generate_sitemap.perform()

    assert observed_during_job == {}
    assert structlog.contextvars.get_contextvars() == {}
