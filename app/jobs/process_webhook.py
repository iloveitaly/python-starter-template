from typing import Literal

import httpx2
from typeid import TypeID
from whenever import Instant

from app import log
from app.celery import BaseTaskWithRetry, celery_app
from app.constants import BUILD_COMMIT

DEFAULT_WEBHOOK_TIMEOUT = 30


class WebhookDeliveryError(Exception):
    """Raised when a webhook delivery attempt fails."""


@celery_app.task(base=BaseTaskWithRetry)
def perform(event_id: TypeID[Literal["wh"]]) -> None:
    from app.models.webhook_event import WebhookEvent

    event = WebhookEvent.one(event_id)

    # TODO this is problematic as it can flood the queues with rate limit retries since there is not delay when it's put back on the queue
    # if not domain_limiter.hit("gohighlevel"):
    #     # TODO we should end up hitting this limit in some way?
    #     log.info("rate limit exceeded", domain="gohighlevel")
    #     raise RateLimitExceeded("rate limit exceeded")
    #     raise Reject("rate limit exceeded", requeue=True)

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
    except Exception as exception:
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


queue = perform.delay
