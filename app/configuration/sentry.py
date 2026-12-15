import logging
import re
from typing import override

import sentry_sdk
import sentry_sdk.integrations
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.otlp import OTLPIntegration
from sentry_sdk.transport import Transport

from app.constants import BUILD_COMMIT
from app.env import env
from app.environments import is_production, python_environment

# Outside production: valid DSN shape so the client activates, paired with
# SinkholeTransport (never used for network I/O).
SENTRY_DSN = env.str("SENTRY_DSN") if is_production() else "https://public@localhost/1"

# sentry-sdk >= 2.61 removed the default limit (https://github.com/getsentry/sentry-python/pull/6290), letting large local reprs like FastAPI's _IncludedRouter trigger too_large:event drops
SENTRY_MAX_VALUE_LENGTH = 4_096


class SinkholeTransport(Transport):
    """
    Drop all Sentry envelopes instead of sending them.

    We ran into a production-only failure because Sentry was not initialized outside
    production (integrations never patched FastAPI/Starlette locally). Matching prod
    configuration here and sinkholing events keeps instrumentation parity without
    sending data to Sentry.io.

    Official guidance for swapping the transport (e.g. unit-testing / special deploys):
    https://docs.sentry.io/platforms/python/configuration/options/#transport
    """

    @override
    def capture_envelope(self, envelope) -> None:
        from app import log

        item_types = [item.type for item in envelope.items]
        log.warning(
            "sentry event sinkholed (not sent)",
            item_types=item_types,
        )


def configure_sentry(integrations=None):
    """
    - Sentry used to support posthog, but it doesn't anymore: https://github.com/PostHog/posthog-python/pull/262
    - Non-production uses a fake DSN + SinkholeTransport so integrations still load
      without sending events (see SinkholeTransport docstring).
    """

    if integrations is None:
        integrations = []
    else:
        integrations = list(integrations)

    # capture stdlib INFO+ logs as breadcrumbs and ERROR+ logs (including DBOS runtime internals) as Sentry issues
    integrations.append(
        LoggingIntegration(
            level=None,
            breadcrumb_level=logging.INFO,
            event_level=logging.ERROR,
        )
    )

    # link OTel trace context to Sentry errors across all environments; span exporters are configured in app/configuration/otlp.py
    integrations.append(OTLPIntegration(setup_otlp_traces_exporter=False))

    from app import log

    sinkhole = not is_production()

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        # None uses the SDK default HTTP transport
        transport=SinkholeTransport() if sinkhole else None,
        release=BUILD_COMMIT,
        environment=python_environment(),
        traces_sample_rate=0.1,
        profile_lifecycle="trace",
        profile_session_sample_rate=0.1,
        max_value_length=SENTRY_MAX_VALUE_LENGTH,
        # posthog integration is not a standard integration included with Sentry
        # https://docs.sentry.io/platforms/python/integrations/
        integrations=integrations,
        # these have a way of piling up quickly if they aren't ignored!
        ignore_errors=["WebhookDeliveryError"],
        ignore_spans=[
            "/healthcheck",
            "/",
            "/{path:path}",
            "{path:path}",
            re.compile(r"^/assets/.*"),
        ],
    )

    log.info(
        "sentry configured",
        integrations=sentry_sdk.integrations._installed_integrations,
        sinkhole=sinkhole,
    )
