"""
OpenTelemetry (OTLP) trace exporter configuration for Sentry and PostHog.

Configures a single global TracerProvider so DBOS (`enable_otlp=True`) and any
future OpenTelemetry instrumentation run through the same pipeline in all environments
(exporting to Sentry + PostHog in production and SinkholeSpanExporter otherwise).
"""

from collections.abc import Sequence
from typing import override

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from sentry_sdk.integrations.otlp import setup_otlp_traces_exporter

from app.configuration.posthog import POSTHOG_HOST, POSTHOG_SECRET_KEY
from app.configuration.sentry import SENTRY_DSN
from app.constants import BUILD_COMMIT
from app.environments import application_name, is_production, python_environment


class SinkholeSpanExporter(SpanExporter):
    """
    Drop all OpenTelemetry spans outside production instead of sending them over HTTP.

    Mirrors Sentry's SinkholeTransport so the full OTLP + DBOS tracing stack exercises
    in dev and test without making outbound network calls.
    """

    @override
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        from app import log

        log.info(
            "otlp spans sinkholed (not sent)",
            span_names=[span.name for span in spans],
        )
        return SpanExportResult.SUCCESS


def configure_otlp() -> None:
    from app import log

    service_name = application_name()
    sinkhole = not is_production()

    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": BUILD_COMMIT,
            "deployment.environment": python_environment(),
        }
    )
    provider = TracerProvider(resource=resource)
    trace.set_tracer_provider(provider)

    if sinkhole:
        provider.add_span_processor(SimpleSpanProcessor(SinkholeSpanExporter()))
        log.info("otlp configured", service_name=service_name, sinkhole=sinkhole)
        return

    # Sentry's OTLPIntegration attaches trace linking; register its span exporter onto our provider
    setup_otlp_traces_exporter(dsn=SENTRY_DSN)

    posthog_traces_endpoint = f"{POSTHOG_HOST.rstrip('/')}/i/v1/traces"
    provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(
                endpoint=posthog_traces_endpoint,
                headers={"Authorization": f"Bearer {POSTHOG_SECRET_KEY}"},
            )
        )
    )

    log.info(
        "otlp configured",
        service_name=service_name,
        posthog_traces_endpoint=posthog_traces_endpoint,
        sinkhole=sinkhole,
    )
