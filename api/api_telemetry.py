# api_telemetry.py — retail-api
import os
import logging

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.instrumentation.logging import LoggingInstrumentor
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.instrumentation.sqlite3 import SQLite3Instrumentor

_bootstrapped = False


def _build_resource() -> Resource:
    """
    Reads OTEL_RESOURCE_ATTRIBUTES + OTEL_SERVICE_NAME from env via detectors.
    Only fills a hard safety default if missing.
    """
    res = Resource.create()
    if not res.attributes.get("service.name"):
        res = res.merge(Resource.create({"service.name": "retail-api"}))
    return res


def bootstrap(app):
    """
    Call once after Flask app is created (before serving requests).
    """
    global _bootstrapped
    if _bootstrapped:
        return
    _bootstrapped = True

    # ---- provider + exporter ----
    resource = _build_resource()
    provider = TracerProvider(resource=resource)
    trace.set_tracer_provider(provider)

    exporter = OTLPSpanExporter(
        endpoint=os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"),
    )
    provider.add_span_processor(BatchSpanProcessor(exporter))

    # ---- Logs: also send the app's log messages to the Collector ----
    # Each one carries the trace ID of the request that wrote it.
    if os.getenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"):
        log_provider = LoggerProvider(resource=resource)
        log_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
        logging.getLogger().addHandler(LoggingHandler(level=logging.INFO, logger_provider=log_provider))

    # ---- programmatic-instrumentation ----
    FlaskInstrumentor().instrument_app(app)
    RequestsInstrumentor().instrument()

    # sqlite3 auto spans 
    SQLite3Instrumentor().instrument()

    # ---- log correlation (optional) ----
    LoggingInstrumentor().instrument(set_logging_format=False)
    logging.getLogger("opentelemetry").setLevel(logging.WARNING)


def current_trace_span_ids():
    span = trace.get_current_span()
    ctx = span.get_span_context()
    if ctx and getattr(ctx, "is_valid", False):
        return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
    return None, None


def annotate_response(resp):
    tid, sid = current_trace_span_ids()
    if tid:
        resp.headers["x-trace-id"] = tid
        resp.headers["x-span-id"] = sid or ""
    return resp
