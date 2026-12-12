import app.commands.generate_sitemap as generate_sitemap_command
import app.jobs.generate_sitemap as generate_sitemap_job
from app.celery import celery_app


def test_generate_sitemap_job_is_scheduled_and_runs(
    tmp_path, monkeypatch, sync_celery
):
    schedule = celery_app.conf.beat_schedule["generate_sitemap_daily"]
    assert schedule["task"] == "app.jobs.generate_sitemap.perform"
    assert schedule["task"] in celery_app.tasks

    output_path = tmp_path / "sitemap.xml"
    monkeypatch.setattr(generate_sitemap_command.sitemap, "output", output_path)

    generate_sitemap_job.queue()

    assert output_path.exists()
