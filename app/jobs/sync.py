from dbos import DBOS

from app import log
from app.configuration.jobs import DEFAULT_JOB_QUEUE_NAME, job_workflow


@job_workflow
def perform() -> bool:
    log.info("can run multiple instances with the same argument")
    return True


def queue():
    "always use this method to queue jobs so it's easy to swap out the job system"
    return DBOS.enqueue_workflow(DEFAULT_JOB_QUEUE_NAME, perform)
