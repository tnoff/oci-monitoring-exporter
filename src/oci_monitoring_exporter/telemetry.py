"""OpenTelemetry configuration for the exporter's own logs, metrics and traces.

This is the exporter observing *itself* (poll and OCI-call spans, logs)
and shipping to the LGTM stack via OTLP — distinct from the
Prometheus metrics it re-exposes on ``/metrics`` (see :mod:`.exporter`).
"""

import logging
from typing import Optional

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import get_aggregated_resources, OTELResourceDetector
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry._logs import set_logger_provider
from opentelemetry.instrumentation.logging.handler import LoggingHandler

from .config import Config

# Loggers that belong to the OTLP export path itself. Shipping their records over OTLP
# feeds the exporter its own log lines (urllib3 logs every POST), so the queue never
# drains and flush/shutdown can hang.
_EXPORTER_LOGGERS = ("urllib3", "opentelemetry")


class _ExcludeExporterLogs(logging.Filter):
    """Drop records emitted by the OTLP export path from the OTLP log handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not record.name.startswith(_EXPORTER_LOGGERS)


def setup_telemetry(
    cfg: Config,
) -> tuple[Optional[MeterProvider], Optional[LoggerProvider], Optional[TracerProvider]]:
    """Initialize OpenTelemetry with OTLP exporters based on configuration."""

    resource = get_aggregated_resources(detectors=[OTELResourceDetector()])

    meter_provider = None
    logger_provider = None
    tracer_provider = None

    # Metrics
    if cfg.otlp_metrics_enabled:
        metric_reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(),
        )
        meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
        metrics.set_meter_provider(meter_provider)
        logging.info("OTLP metrics enabled")
    else:
        logging.info("OTLP metrics disabled")

    # Logs
    if cfg.otlp_logs_enabled:
        logger_provider = LoggerProvider()
        set_logger_provider(logger_provider)
        log_exporter = OTLPLogExporter()
        logger_provider.add_log_record_processor(BatchLogRecordProcessor(log_exporter))
        handler = LoggingHandler(level=logging.NOTSET, logger_provider=logger_provider)
        handler.addFilter(_ExcludeExporterLogs())
        logging.getLogger().addHandler(handler)
        logging.info("OTLP logs enabled")
    else:
        logging.info("OTLP logs disabled")

    # Traces
    if cfg.otlp_traces_enabled:
        tracer_provider = TracerProvider(resource=resource)
        tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(tracer_provider)
        logging.info("OTLP traces enabled")
    else:
        logging.info("OTLP traces disabled")

    return meter_provider, logger_provider, tracer_provider


def shutdown_telemetry(
    meter_provider: Optional[MeterProvider],
    logger_provider: Optional[LoggerProvider],
    tracer_provider: Optional[TracerProvider] = None,
) -> None:
    """Flush and shut down the OTLP providers so nothing is lost on exit."""
    if meter_provider:
        logging.debug("Flushing metrics...")
        meter_provider.force_flush(timeout_millis=30000)
        meter_provider.shutdown()
    if logger_provider:
        logging.debug("Flushing logs...")
        logger_provider.force_flush(timeout_millis=30000)
        logger_provider.shutdown()
    if tracer_provider:
        logging.debug("Flushing traces...")
        tracer_provider.force_flush(timeout_millis=30000)
        tracer_provider.shutdown()
