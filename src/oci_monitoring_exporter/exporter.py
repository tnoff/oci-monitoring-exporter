"""Prometheus exposition side of the exporter.

A custom collector holds the latest datapoints pulled from OCI Monitoring and
yields them on each Prometheus scrape; :class:`Exporter` runs the poll cycle
that refreshes that collector and records the exporter's own OTLP metrics.
"""

import logging
import re
import time
from threading import Lock

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from .config import Config
from .oci_client import OCIMonitoringClient, Datapoint
from .telemetry import Metrics

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

# Prometheus metric-name prefix for everything this exporter re-publishes.
METRIC_PREFIX = "oci_monitoring"

_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")


def _to_snake(name: str) -> str:
    """CpuUtilization → cpu_utilization."""
    return _CAMEL_BOUNDARY.sub("_", name).lower()


def metric_name(namespace: str, metric: str) -> str:
    """Map an OCI ``(namespace, metric)`` to a Prometheus metric name.

    ``oci_computeagent`` / ``CpuUtilization`` → ``oci_monitoring_computeagent_cpu_utilization``.
    The redundant ``oci_`` namespace prefix is stripped before joining.
    """
    ns = namespace[4:] if namespace.startswith("oci_") else namespace
    return f"{METRIC_PREFIX}_{_to_snake(ns)}_{_to_snake(metric)}"


class OCIMetricsCollector(Collector):
    """Holds the latest OCI datapoints and yields them on each scrape.

    Thread-safe: :meth:`update` is called from the poll loop while
    :meth:`collect` is called from the HTTP server thread.
    """

    def __init__(self):
        self._lock = Lock()
        self._latest: list[Datapoint] = []

    def update(self, datapoints: list[Datapoint]) -> None:
        with self._lock:
            self._latest = list(datapoints)

    def collect(self):
        with self._lock:
            datapoints = list(self._latest)

        # Group by Prometheus metric name. Each family needs a single, stable
        # label set, but OCI may return differing dimension keys across series
        # of the same metric — so use the union of keys and fill missing ones
        # with "" (a label every family member shares, just empty).
        grouped: dict[str, list[Datapoint]] = {}
        descriptions: dict[str, str] = {}
        for dp in datapoints:
            name = metric_name(dp.namespace, dp.metric_name)
            grouped.setdefault(name, []).append(dp)
            descriptions.setdefault(name, f"OCI Monitoring {dp.namespace}/{dp.metric_name}")

        for name, points in grouped.items():
            label_keys = sorted({k for dp in points for k in dp.dimensions})
            family = GaugeMetricFamily(name, descriptions[name], labels=label_keys)
            for dp in points:
                family.add_metric([dp.dimensions.get(k, "") for k in label_keys], dp.value)
            yield family


class Exporter:
    """Runs one poll cycle: query OCI for every configured query, refresh gauges."""

    def __init__(
        self,
        cfg: Config,
        oci_client: OCIMonitoringClient,
        collector: OCIMetricsCollector,
        app_metrics: Metrics | None = None,
    ):
        self._cfg = cfg
        self._oci = oci_client
        self._collector = collector
        self._metrics = app_metrics

    def poll(self) -> list[Datapoint]:
        """Query OCI for every configured query and refresh the collector."""
        collected: list[Datapoint] = []
        with tracer.start_as_current_span(
            "oci_exporter.poll", attributes={"queries": len(self._cfg.queries)}
        ) as cycle:
            failed = 0
            for query in self._cfg.queries:
                if not self._poll_query(query, collected):
                    failed += 1
            self._collector.update(collected)
            cycle.set_attribute("datapoints", len(collected))
            cycle.set_attribute("failed_queries", failed)
            if failed:
                cycle.set_status(Status(StatusCode.ERROR, f"{failed} query(ies) failed"))
            else:
                cycle.set_status(Status(StatusCode.OK))
        logger.info(
            "poll cycle complete: %d datapoint(s) from %d query(ies)",
            len(collected), len(self._cfg.queries),
        )
        return collected

    def _poll_query(self, query, collected: list[Datapoint]) -> bool:
        """Poll one query, record its metrics and span; True when it succeeded."""
        start = time.monotonic()
        outcome = "ok"
        with tracer.start_as_current_span(
            "oci_exporter.namespace.poll", attributes={"namespace": query.namespace}
        ) as span:
            try:
                collected.extend(self._oci.summarize(query))
                span.set_status(Status(StatusCode.OK))
            except Exception as e:
                outcome = "error"
                span.record_exception(e)
                span.set_status(Status(StatusCode.ERROR, str(e)))
                logger.error("poll failed for namespace %s: %s", query.namespace, e)
            finally:
                if self._metrics:
                    self._metrics.poll_total.add(1, {"namespace": query.namespace, "outcome": outcome})
                    self._metrics.poll_duration.record(
                        time.monotonic() - start, {"namespace": query.namespace}
                    )
        return outcome == "ok"
