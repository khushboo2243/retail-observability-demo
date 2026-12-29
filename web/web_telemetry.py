# web_telemetry.py — retail-web
import os
import logging
from opentelemetry import trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.instrumentation.logging import LoggingInstrumentor

_bootstrapped = False


def _build_resource() -> Resource:
    """
    Best practice: Resource.create() reads OTEL_SERVICE_NAME + OTEL_RESOURCE_ATTRIBUTES from env.
    We only fill a safe fallback if OTEL_SERVICE_NAME is missing.
    """
    res = Resource.create()
    if not res.attributes.get("service.name"):
        res = res.merge(Resource.create({"service.name": "retail-web"}))
    return res


def bootstrap(app):
    global _bootstrapped
    if _bootstrapped:
        return

    # ---- Provider / Resource ----
    provider = TracerProvider(resource=_build_resource())
    trace.set_tracer_provider(provider)

    # ---- Exporter ----
    # OTLPSpanExporter (HTTP/protobuf) picks up:
    #   OTEL_EXPORTER_OTLP_TRACES_ENDPOINT
    #   OTEL_EXPORTER_OTLP_HEADERS
    exporter = OTLPSpanExporter()
    provider.add_span_processor(BatchSpanProcessor(exporter))

    # ---- Logs: also send the app's log messages to the Collector ----
    # Each one carries the trace ID of the request that wrote it.
    send_logs = bool(os.getenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"))
    if send_logs:
        log_provider = LoggerProvider(resource=_build_resource())
        log_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
        set_logger_provider(log_provider)

    # ---- Instrumentation ----
    FlaskInstrumentor().instrument_app(app)
    RequestsInstrumentor().instrument()
    LoggingInstrumentor().instrument(
        set_logging_format=False,                  # keep the app's own JSON format
        inject_trace_context=True,                 # add trace IDs to those JSON lines
        enable_log_auto_instrumentation=send_logs, # pass log messages to OpenTelemetry
    )

    logging.getLogger("opentelemetry").setLevel(logging.WARNING)

    _bootstrapped = True


def current_trace_span_ids():
    span = trace.get_current_span()
    ctx = span.get_span_context()
    if ctx and ctx.is_valid:
        return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
    return None, None


def annotate_response(resp):
    tid, sid = current_trace_span_ids()
    if tid:
        resp.headers["x-trace-id"] = tid
        resp.headers["x-span-id"] = sid or ""
    return resp
