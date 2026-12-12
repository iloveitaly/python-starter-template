from typing import Literal

import httpx2
from dbos import DBOS
from typeid import TypeID
from whenever import Instant

from app import log
from app.configuration.jobs import DEFAULT_JOB_QUEUE_NAME, job_workflow
from app.constants import BUILD_COMMIT

from activemodel.mixins import TypeIDField

DEFAULT_WEBHOOK_TIMEOUT = 30


class WebhookDeliveryError(Exception):
    """Raised when a webhook delivery attempt fails."""


@job_workflow
def perform(event_id: TypeID[Literal["wh"]] | TypeIDField[Literal["wh"]] | str) -> None:
    from app.models.webhook_event import WebhookEvent

    event = WebhookEvent.one(event_id)

    # do not resend if it already succeeded
    if event.succeeded_at is not None:
        log.info(
            "webhook already processed",
            event_id=event.id,
            destination=event.destination,
            event_type=event.type,
            skipped=True,
        )
        return

    log.info(
        "POST webhook",
        event_id=event.id,
        destination=event.destination,
        event_type=event.type,
        timeout=DEFAULT_WEBHOOK_TIMEOUT,
    )

    try:
        response = httpx2.post(
            event.destination,
            json=event.payload,
            headers={
                "Content-Type": "application/json",
                "X-Application-Version": BUILD_COMMIT,
            },
            timeout=DEFAULT_WEBHOOK_TIMEOUT,
        )

        response.raise_for_status()
        event.response_payload = response.json()
    except (httpx2.HTTPError, ValueError) as exception:
        event.failed_at = Instant.now()
        event.save()

        raise WebhookDeliveryError() from exception

    event.failed_at = None
    event.succeeded_at = Instant.now()
    event.save()

    log.info(
        "process webhook end",
        event_id=event.id,
        destination=event.destination,
        event_type=event.type,
        status_code=response.status_code,
    )


def queue(event_id: TypeID[Literal["wh"]] | TypeIDField[Literal["wh"]] | str):
    "always use this method to queue jobs so it's easy to swap out the job system"
    return DBOS.enqueue_workflow(DEFAULT_JOB_QUEUE_NAME, perform, event_id)
