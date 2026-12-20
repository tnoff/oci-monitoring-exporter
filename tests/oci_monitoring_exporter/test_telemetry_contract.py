"""Drives a failing and a passing poll so telemetry.yaml sees the exporter's spans and logs.

test_exporter.py covers the poll's behaviour; this is the contract's view of what it emits.
"""

from src.oci_monitoring_exporter.config import MetricQuery
from src.oci_monitoring_exporter.exporter import Exporter, OCIMetricsCollector
from tests.oci_monitoring_exporter.test_exporter import _FakeOCI


def test_poll_emits_its_spans_for_the_contract(make_config, sample_query):
    failing = MetricQuery(
        compartment_id=sample_query.compartment_id,
        namespace="oci_oke",
        metric_names=["KubernetesNodeCondition"],
    )
    cfg = make_config(queries=[sample_query, failing])
    exporter = Exporter(cfg, _FakeOCI([], raise_for="oci_oke"), OCIMetricsCollector())

    assert exporter.poll() == []
