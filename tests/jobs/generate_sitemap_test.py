from dbos import DBOS

import app.commands.generate_sitemap as generate_sitemap_command
import app.jobs.generate_sitemap as generate_sitemap_job
from app.configuration.jobs import DEFAULT_JOB_QUEUE_NAME


def test_generate_sitemap_schedule_registered(dbos_runtime):
    schedules = DBOS.list_schedules()
    matching = [s for s in schedules if s["schedule_name"] == "generate_sitemap_daily"]
    assert len(matching) == 1

    schedule = matching[0]
    assert schedule["schedule"] == "30 3 * * *"
    assert schedule["status"] == "ACTIVE"
    assert schedule["queue_name"] == DEFAULT_JOB_QUEUE_NAME


def test_generate_sitemap_job_queues_and_writes_sitemap(
    dbos_runtime, tmp_path, monkeypatch
):
    output_path = tmp_path / "sitemap.xml"
    monkeypatch.setattr(generate_sitemap_command.sitemap, "output", output_path)

    handle = generate_sitemap_job.queue()
    handle.get_result()

    assert output_path.exists()
