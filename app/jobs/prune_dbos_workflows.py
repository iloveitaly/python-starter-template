"""
Prune expired terminal workflow history from the DBOS system tables on a schedule.
"""

# DBOS passes a stdlib datetime as the first argument when invoking a scheduled workflow
from datetime import datetime as StdlibDateTime

from dbos import DBOS
from whenever import ZonedDateTime

from app import log
from app.configuration.jobs import DEFAULT_JOB_QUEUE_NAME, job_workflow

DEFAULT_WORKFLOW_RETENTION_YEARS = 2
PRUNE_BATCH_SIZE = 500
PRUNABLE_WORKFLOW_STATUSES = [
    "SUCCESS",
    "ERROR",
    "CANCELLED",
    "MAX_RECOVERY_ATTEMPTS_EXCEEDED",
]


def prune_workflows_before(cutoff_iso: str) -> int:
    """
    Delete terminal DBOS workflow rows created on or before `cutoff_iso`.
    """

    current_workflow_id = DBOS.workflow_id
    deleted_count = 0

    while True:
        workflows = DBOS.list_workflows(
            status=PRUNABLE_WORKFLOW_STATUSES,
            end_time=cutoff_iso,
            load_input=False,
            load_output=False,
            limit=PRUNE_BATCH_SIZE,
        )
        workflow_ids = [
            workflow.workflow_id
            for workflow in workflows
            if workflow.workflow_id != current_workflow_id
        ]
        if not workflow_ids:
            break

        DBOS.delete_workflows(workflow_ids, delete_children=True)
        deleted_count += len(workflow_ids)

        if len(workflows) < PRUNE_BATCH_SIZE:
            break

    return deleted_count


@job_workflow
def perform(
    _scheduled_time: StdlibDateTime | None = None,
    _context: object = None,
) -> None:
    """
    Delete completed DBOS workflow history older than the retention window.
    """

    cutoff_iso = (
        ZonedDateTime.now("UTC")
        .subtract(years=DEFAULT_WORKFLOW_RETENTION_YEARS)
        .to_instant()
        .format_iso()
    )
    deleted_count = prune_workflows_before(cutoff_iso)
    log.info(
        "pruned dbos workflow history",
        deleted_count=deleted_count,
        cutoff=cutoff_iso,
        retention_years=DEFAULT_WORKFLOW_RETENTION_YEARS,
    )


def queue():
    "always use this method to queue jobs so it's easy to swap out the job system"
    return DBOS.enqueue_workflow(DEFAULT_JOB_QUEUE_NAME, perform)
