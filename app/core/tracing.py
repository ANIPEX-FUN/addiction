"""Optional OTLP export. No raw URLs, payloads or exception strings in traces."""

from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

propagator = TraceContextTextMapPropagator()
provider = None


def configure_tracing(settings, service):
    global provider
    if not settings.otlp_endpoint or provider:
        return
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": "addiction-" + service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otlp_endpoint, timeout=2)))
    trace.set_tracer_provider(provider)


def traceparent():
    headers = {}
    propagator.inject(headers)
    return headers.get("traceparent")


@contextmanager
def span(name, parent=None, **attrs):
    context = propagator.extract({"traceparent": parent}) if parent else None
    with trace.get_tracer("addiction").start_as_current_span(
        name, context=context, attributes=attrs, record_exception=False, set_status_on_exception=False
    ) as current:
        try:
            yield current
        except Exception:
            current.set_status(trace.StatusCode.ERROR)
            raise
