"""Configuration for the OCI Monitoring exporter.

Two sources, kept deliberately separate:

* **Environment variables** — runtime knobs (OTLP, HTTP port, poll cadence,
  OCI auth pointers). Loaded by :meth:`Config.from_env`.
* **A YAML query file** — the ``(compartment, namespace, metric_names)``
  tuples to poll, mounted as a ConfigMap in production. Parsed by
  :func:`load_queries`.

The query list is intentionally *not* hardcoded here — terraform/docker-apps
stamps it into a ConfigMap so coverage changes don't require an image rebuild.
A query may omit ``compartment_id``; ``OCI_COMPARTMENT_ID`` then supplies it, so
the query file can live in a public repo without naming the compartment.
"""

import os
from dataclasses import dataclass, field

import yaml


AUTH_API_KEY = "api_key"
AUTH_RESOURCE_PRINCIPAL = "resource_principal"
AUTH_MODES = (AUTH_API_KEY, AUTH_RESOURCE_PRINCIPAL)

DEFAULT_LOOKBACK_MINUTES = 15


def _is_text(value) -> bool:
    """True for a non-empty string; YAML hands back None, ints and lists for malformed values."""
    return isinstance(value, str) and bool(value)


@dataclass
class MetricQuery:
    """One OCI Monitoring query — a ``(compartment, namespace, metrics)`` tuple.

    At poll time each query expands into one or more Prometheus series (one per
    resource × dimension set OCI returns for the named metrics).
    """

    compartment_id: str
    namespace: str
    metric_names: list[str]
    # OCI resourceGroup filter; None means "no resourceGroup dimension".
    resource_group: str | None = None
    # Aggregation applied in the MQL statement, e.g. "mean" → `Metric[1m].mean()`.
    statistic: str = "mean"
    # MQL window.
    interval: str = "1m"
    # How far back to ask OCI for datapoints. Metrics OCI publishes sparsely
    # (Object Storage sizes, about hourly) need a window wider than the default
    # or most polls see nothing and the series vanishes from /metrics.
    lookback_minutes: int = DEFAULT_LOOKBACK_MINUTES

    def __post_init__(self):
        # Type-check as well as presence-check: YAML happily parses
        # `metric_names: CpuUtilization` as a bare string (which summarize()
        # would then iterate character by character), `statistic:` as None
        # (→ MQL `.None()`), and `interval: 5` as an int (→ `Metric[5]`).
        # Malformed contents are documented to fail fast, so reject them here
        # with a ValueError main() can report as a configuration error.
        if not _is_text(self.compartment_id):
            raise ValueError(
                "metric query is missing 'compartment_id' (set it on the query or via OCI_COMPARTMENT_ID)"
            )
        if not _is_text(self.namespace):
            raise ValueError(f"metric query for {self.compartment_id} is missing 'namespace'")
        if (
            not isinstance(self.metric_names, list)
            or not self.metric_names
            or not all(_is_text(name) for name in self.metric_names)
        ):
            raise ValueError(
                f"metric query for namespace '{self.namespace}' needs 'metric_names' "
                "as a non-empty list of metric names"
            )
        if self.resource_group is not None and not _is_text(self.resource_group):
            raise ValueError(
                f"metric query for namespace '{self.namespace}' needs 'resource_group' as a string or null"
            )
        for field_name in ("statistic", "interval"):
            value = getattr(self, field_name)
            if not _is_text(value):
                raise ValueError(
                    f"metric query for namespace '{self.namespace}' needs '{field_name}' as a non-empty string"
                )
        if (
            isinstance(self.lookback_minutes, bool)
            or not isinstance(self.lookback_minutes, int)
            or self.lookback_minutes <= 0
        ):
            raise ValueError(
                f"metric query for namespace '{self.namespace}' needs a positive 'lookback_minutes'"
            )


@dataclass
class Config:
    """Exporter configuration from environment variables + the YAML query file."""

    # OTLP — the exporter's *own* observability (poll counts, errors, OCI API
    # latency). Distinct from the Prometheus metrics it re-exposes on /metrics.
    otlp_endpoint: str
    otlp_insecure: bool
    otlp_metrics_enabled: bool
    otlp_logs_enabled: bool
    otlp_traces_enabled: bool

    # HTTP server exposing /metrics + /healthz.
    metrics_addr: str
    metrics_port: int

    # Polling cadence (OCI Monitoring aggregates to a 1-minute minimum).
    poll_interval_seconds: int

    # OCI auth (see DEVELOPMENT.md). In ``api_key`` mode the SDK reads the config
    # file itself; we only point it at the right file/profile/region. In
    # ``resource_principal`` mode the config file is not read at all.
    oci_config_file: str
    oci_profile: str
    oci_region: str

    # Path to the YAML query file, plus the parsed queries.
    queries_file: str

    # When False (default) the chatty third-party HTTP loggers (urllib3 — every
    # OTLP export POST + OCI API call) are quieted to WARNING so they don't drown
    # the exporter's own DEBUG logs or echo back through OTLP. Flip to True to
    # restore them for debugging the HTTP/OTLP path.
    third_party_debug_logs: bool = False

    # "api_key" (default: user API key from oci_config_file) or
    # "resource_principal" (session token + key files fed by a sidecar).
    oci_auth: str = AUTH_API_KEY

    queries: list[MetricQuery] = field(default_factory=list)

    def __post_init__(self):
        if self.poll_interval_seconds <= 0:
            raise ValueError("POLL_INTERVAL_SECONDS must be a positive integer")
        if not 1 <= self.metrics_port <= 65535:
            raise ValueError("METRICS_PORT must be between 1 and 65535")
        if self.oci_auth not in AUTH_MODES:
            raise ValueError(
                f"OCI_AUTH must be one of {', '.join(AUTH_MODES)} (got {self.oci_auth!r})"
            )

    @classmethod
    def from_env(cls) -> "Config":
        """Load configuration from environment variables (and the YAML query file)."""
        queries_file = os.getenv("QUERIES_FILE", "/etc/oci-monitoring-exporter/queries.yaml")
        return cls(
            otlp_endpoint=os.getenv("OTLP_ENDPOINT", "http://localhost:4318"),
            otlp_insecure=os.getenv("OTLP_INSECURE", "true").lower() == "true",
            otlp_metrics_enabled=os.getenv("OTLP_METRICS_ENABLED", "false").lower() == "true",
            otlp_logs_enabled=os.getenv("OTLP_LOGS_ENABLED", "false").lower() == "true",
            otlp_traces_enabled=os.getenv("OTLP_TRACES_ENABLED", "false").lower() == "true",
            # Binds all interfaces by design — the exporter exists to be scraped.
            metrics_addr=os.getenv("METRICS_ADDR", "0.0.0.0"),  # nosec B104
            metrics_port=int(os.getenv("METRICS_PORT", "9090")),
            poll_interval_seconds=int(os.getenv("POLL_INTERVAL_SECONDS", "60")),
            oci_config_file=os.getenv("OCI_CONFIG_FILE", "~/.oci/config"),
            oci_profile=os.getenv("OCI_PROFILE", "DEFAULT"),
            oci_region=os.getenv("OCI_REGION", ""),
            queries_file=queries_file,
            third_party_debug_logs=os.getenv("THIRD_PARTY_DEBUG_LOGS", "false").lower() == "true",
            oci_auth=os.getenv("OCI_AUTH", AUTH_API_KEY).strip().lower() or AUTH_API_KEY,
            queries=load_queries(queries_file, os.getenv("OCI_COMPARTMENT_ID", "").strip()),
        )


def load_queries(path: str, default_compartment_id: str = "") -> list[MetricQuery]:
    """Parse the YAML query file into :class:`MetricQuery` objects.

    ``default_compartment_id`` fills in any query that has no ``compartment_id``
    of its own; a query that sets one keeps it.

    Expected shape::

        queries:
          - compartment_id: ocid1.compartment.oc1..aaaa
            namespace: oci_computeagent
            metric_names: [CpuUtilization, MemoryUtilization]
            resource_group: null
            statistic: mean
            interval: 1m
            lookback_minutes: 15

    A missing file yields an empty list (the exporter starts, serves an empty
    ``/metrics``, and logs the gap) rather than crash-looping. Malformed
    contents fail fast.
    """
    expanded = os.path.expanduser(path)
    if not os.path.exists(expanded):
        return []
    with open(expanded, "r", encoding="utf-8") as fh:
        try:
            raw = yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            raise ValueError(f"YAML config {path} is not valid YAML: {exc}") from exc
    if raw is None:  # an empty file, or one holding only comments
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("YAML config must be a mapping with a 'queries' list")
    entries = raw.get("queries", [])
    if not isinstance(entries, list):
        raise ValueError("'queries' must be a list in the YAML config")
    queries = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("each entry in 'queries' must be a mapping in the YAML config")
        queries.append(
            MetricQuery(
                compartment_id=entry.get("compartment_id") or default_compartment_id,
                namespace=entry.get("namespace", ""),
                metric_names=entry.get("metric_names", []) or [],
                resource_group=entry.get("resource_group") or None,
                statistic=entry.get("statistic", "mean"),
                interval=entry.get("interval", "1m"),
                # No int() coercion: it would turn `true` into 1, truncate
                # 15.9, and raise an uncaught TypeError on null. MetricQuery
                # validates the type and raises ValueError instead.
                lookback_minutes=entry.get("lookback_minutes", DEFAULT_LOOKBACK_MINUTES),
            )
        )
    return queries
