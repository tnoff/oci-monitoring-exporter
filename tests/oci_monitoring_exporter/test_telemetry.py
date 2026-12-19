"""Tests for OTLP telemetry setup."""

import logging
from src.oci_monitoring_exporter import telemetry


def test_setup_telemetry_disabled(make_config):
    cfg = make_config(otlp_metrics_enabled=False, otlp_logs_enabled=False, otlp_traces_enabled=False)
    meter_provider, logger_provider, tracer_provider = telemetry.setup_telemetry(cfg)
    assert meter_provider is None
    assert logger_provider is None
    assert tracer_provider is None


def test_setup_telemetry_enabled(make_config, monkeypatch):
    # The telemetry-contract plugin already owns the global tracer provider; a second
    # set would log a warning through the OTLP handler and stall the flush on an
    # unreachable endpoint.
    installed = []
    monkeypatch.setattr(telemetry.trace, "set_tracer_provider", installed.append)
    cfg = make_config(otlp_metrics_enabled=True, otlp_logs_enabled=True, otlp_traces_enabled=True)
    meter_provider, logger_provider, tracer_provider = telemetry.setup_telemetry(cfg)
    try:
        assert meter_provider is not None
        assert logger_provider is not None
        assert tracer_provider is not None
        assert installed == [tracer_provider]
    finally:
        telemetry.shutdown_telemetry(meter_provider, logger_provider, tracer_provider)


def test_exporter_logs_excluded_from_otlp_handler():
    log_filter = telemetry._ExcludeExporterLogs()  # pylint: disable=protected-access

    def record(name):
        return logging.LogRecord(name, logging.INFO, __file__, 1, "msg", None, None)

    assert not log_filter.filter(record("urllib3.connectionpool"))
    assert not log_filter.filter(record("opentelemetry.exporter.otlp.proto.http._log_exporter"))
    assert log_filter.filter(record("src.oci_monitoring_exporter.exporter"))
    assert log_filter.filter(record("root"))


def test_setup_telemetry_attaches_filter_to_otlp_handler(make_config):
    root = logging.getLogger()
    before = list(root.handlers)
    cfg = make_config(otlp_logs_enabled=True)
    _, logger_provider, _ = telemetry.setup_telemetry(cfg)
    try:
        added = [h for h in root.handlers if h not in before]
        assert len(added) == 1
        assert any(isinstance(f, telemetry._ExcludeExporterLogs)  # pylint: disable=protected-access
                   for f in added[0].filters)
    finally:
        for handler in added:
            root.removeHandler(handler)
        telemetry.shutdown_telemetry(None, logger_provider)


def test_create_metrics_none_without_provider():
    assert telemetry.create_metrics(None) is None


def test_create_metrics_builds_instruments(make_config):
    cfg = make_config(otlp_metrics_enabled=True)
    meter_provider, _, _ = telemetry.setup_telemetry(cfg)
    try:
        metrics = telemetry.create_metrics(meter_provider)
        assert metrics is not None
        assert metrics.poll_total is not None
        assert metrics.poll_duration is not None
    finally:
        telemetry.shutdown_telemetry(meter_provider, None)


def test_shutdown_telemetry_handles_none():
    # Should be a no-op, not raise.
    telemetry.shutdown_telemetry(None, None, None)
