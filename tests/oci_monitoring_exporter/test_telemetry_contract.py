"""Drives the exporter's own OTLP instruments for real, so telemetry.yaml sees them.

test_exporter.py swaps the instruments for a recorder; this goes through the real ones.
"""

from src.oci_monitoring_exporter.config import MetricQuery
from src.oci_monitoring_exporter.exporter import Exporter, OCIMetricsCollector
from src.oci_monitoring_exporter.telemetry import create_metrics
from tests.oci_monitoring_exporter.test_exporter import _FakeOCI


def test_poll_records_through_the_real_instruments(make_config, sample_query, otel_meter_provider):
    failing = MetricQuery(
        compartment_id=sample_query.compartment_id,
        namespace="oci_oke",
        metric_names=["KubernetesNodeCondition"],
    )
    cfg = make_config(queries=[sample_query, failing])
    exporter = Exporter(
        cfg,
        _FakeOCI([], raise_for="oci_oke"),
        OCIMetricsCollector(),
        app_metrics=create_metrics(otel_meter_provider),
    )

    assert exporter.poll() == []
