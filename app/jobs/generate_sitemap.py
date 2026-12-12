"""
Regenerate the XML sitemap in the static public directory on a schedule.
"""

# DBOS passes a stdlib datetime as the first argument when invoking a scheduled workflow
from datetime import datetime as StdlibDateTime

from dbos import DBOS

from app.commands import generate_sitemap
from app.configuration.jobs import DEFAULT_JOB_QUEUE_NAME, job_workflow


@job_workflow
def perform(
    _scheduled_time: StdlibDateTime | None = None,
    _context: object = None,
) -> None:
    """
    Regenerate sitemap.xml from current React Router routes.
    """

    generate_sitemap.perform()


def queue():
    "always use this method to queue jobs so it's easy to swap out the job system"
    return DBOS.enqueue_workflow(DEFAULT_JOB_QUEUE_NAME, perform)
