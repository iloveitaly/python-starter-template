"""
Loop through all Users in our DB, retrieve the associated Clerk user,
and update the User record's email column from the Clerk data.
"""

# DBOS passes a stdlib datetime as the first argument when invoking a scheduled workflow
from datetime import datetime as StdlibDateTime

from clerk_backend_api.models import ClerkBaseError
from dbos import DBOS

from app import log
from app.configuration.clerk import clerk
from app.configuration.jobs import DEFAULT_JOB_QUEUE_NAME, job_workflow


@job_workflow
def perform(
    _scheduled_time: StdlibDateTime | None = None,
    _context: object = None,
) -> None:
    """
    Perform the syncing of User email addresses with Clerk user data.
    """

    from app.models.user import User

    # TODO support deleted flag in clerk

    for user in User.all():
        try:
            clerk_user = clerk.users.get(user_id=user.clerk_id)
        except ClerkBaseError:
            log.warning("no clerk user found for user", user=user)
            continue

        assert clerk_user

        if not clerk_user.email_addresses:
            log.warning("no email addresses found for clerk user", user=user)
            continue

        if len(clerk_user.email_addresses) > 1:
            log.info("multiple email addresses found for clerk user", user=user)

        user_email = clerk_user.email_addresses[0].email_address

        user.email = user_email
        user.save()

    log.info("users synced with clerk")


def queue():
    "always use this method to queue jobs so it's easy to swap out the job system"
    return DBOS.enqueue_workflow(DEFAULT_JOB_QUEUE_NAME, perform)
