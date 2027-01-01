# OCI Monitoring → Prometheus exporter

A small Python service that polls OCI Monitoring's
[`SummarizeMetricsData`](https://docs.oracle.com/en-us/iaas/api/#/en/monitoring/20180401/MetricData/SummarizeMetricsData)
API and re-exposes the latest datapoints in Prometheus exposition format on
`/metrics`, so the in-cluster Prometheus/Mimir stack can scrape OCI-resource
metrics (instance CPU/network, Object Storage usage, OKE node health, load
balancer 5xx rate, …) that otherwise live only inside OCI Monitoring.

Once the metrics are in Prometheus, alerts are re-authored in Grafana and
delivered through Grafana's existing Discord wiring — no ONS → Discord relay
needed for this class of alarm.

## How it works

```
                 poll every POLL_INTERVAL_SECONDS
   OCI Monitoring  ───────────────────────────────▶  exporter  ──▶  /metrics
   SummarizeMetricsData                               (gauges)        (scraped by
                                                                       Prometheus/Mimir)
```

- Reads a YAML config (mounted as a ConfigMap) describing
  `(compartment_ocid, namespace, metric_names, resource_group)` tuples.
- On each interval, queries OCI for every tuple and stores the latest
  datapoint per resource.
- A custom Prometheus collector re-publishes those datapoints as gauges,
  labelled with the OCI dimensions (`resource_id`, `region`, …).
- Exposes `/healthz` for liveness and `/metrics` for scraping.
- Emits its own OTLP logs + metrics to the LGTM stack (see below) — distinct
  from the Prometheus metrics it re-exposes.

## Metrics

Each OCI series becomes a gauge named
`oci_monitoring_<namespace>_<metric>`, with the leading `oci_` stripped from the
namespace and CamelCase converted to snake_case, taking the metric name OCI
returns. For example `oci_computeagent` / `CpuUtilization` is
`oci_monitoring_computeagent_cpu_utilization`, and `oci_oke` /
`KubernetesNodeCondition` is `oci_monitoring_oke_kubernetes_node_condition`.
Labels are the OCI dimension keys as returned (`resourceId`,
`resourceDisplayName`, `nodePoolId`, `nodeCondition`, …); where series of one
metric carry differing dimensions the label set is their union, with missing
values empty. Only the newest datapoint per series from the lookback window is
exposed (15 minutes unless a query sets `lookback_minutes`).

The exporter's own telemetry is sent over OTLP when `OTLP_METRICS_ENABLED` /
`OTLP_LOGS_ENABLED` / `OTLP_TRACES_ENABLED` are on. Traces are one `oci_exporter.poll`
span per cycle, an `oci_exporter.namespace.poll` child per query and an
`oci_exporter.oci.summarize` client span per OCI call (see `docs/TELEMETRY.md`), plus its logs. It emits no OTLP metrics of its own: poll
health is read from the span metrics the collector derives from these traces
(`traces_span_metrics_calls` and `traces_span_metrics_duration_*`), which is what its alerts
and dashboard use. `OTLP_METRICS_ENABLED` is still read, but nothing emits through it.

## Endpoints

| Path       | Purpose                                  |
|------------|------------------------------------------|
| `/metrics` | Prometheus exposition of the OCI metrics |
| `/healthz` | Liveness probe (always `200 ok`)         |

## Authentication

Selected with `OCI_AUTH` (invalid values are a configuration error):

- `api_key` (default): traditional OCI user + API key (a `~/.oci/config`
  profile + PEM key mounted into the Pod, `OCI_CONFIG_FILE` / `OCI_PROFILE`),
  matching the `security-scanner-read-bot` pattern; the user needs
  `read metrics` on the polled compartments.
- `resource_principal`: OCI resource principal, fed by a sidecar container that
  writes a session token and private key to files. `OCI_CONFIG_FILE` is not
  read. The Deployment sets the variables the OCI SDK reads:

  | Variable                              | Value                          |
  |---------------------------------------|--------------------------------|
  | `OCI_RESOURCE_PRINCIPAL_VERSION`      | `2.2`                          |
  | `OCI_RESOURCE_PRINCIPAL_RPST`         | path to the session token file |
  | `OCI_RESOURCE_PRINCIPAL_PRIVATE_PEM`  | path to the private key PEM    |
  | `OCI_RESOURCE_PRINCIPAL_REGION`       | OCI region, e.g. `us-sanjose-1`|

  The signer is created once and reused; the SDK re-reads the token file as the
  sidecar refreshes it. If the files are not there yet (sidecar starting, or
  retrying after an IAM change) the exporter logs a WARNING and retries on each
  poll instead of exiting; failed polls are logged and counted as
  `outcome="error"` as usual.

In the cluster this runs as `resource_principal`: the Helm chart in [`chart/`](chart/) adds the `rpst_sidecar` container, and the
IAM policy it is matched against is `k8s_workloads` in `tnoff/terraform` `oci/`.
How the pieces fit together, and how to put another workload on the same path, is in
[the workload federation doc](https://github.com/tnoff/terraform-admin/blob/main/docs/k8s-workload-federation.md).

Instance principals are not supported. See [DEVELOPMENT.md](DEVELOPMENT.md) for
the environment-variable reference.

## Configuration

Runtime knobs come from environment variables; the metric queries come from a
YAML file (see [`config.example.yaml`](config.example.yaml)). Both are
documented in [DEVELOPMENT.md](DEVELOPMENT.md).

## Deployment

Runs as a single-replica Deployment in the `monitoring` namespace of the OKE cluster. The repo ships it as two Helm
charts, both pushed to OCIR (`oci://iad.ocir.io/tnoff`) at the same `VERSION` by every release:

- `oci-monitoring-exporter-chart` ([`chart/`](chart/)): the Deployment (with the `rpst` sidecar), Service, ConfigMap of
  queries and ServiceAccount. Its `appVersion` is the image tag built by the same release
  (`iad.ocir.io/tnoff/oci-monitoring-exporter`).
- `oci-monitoring-exporter-observability` ([`observability/`](observability/)): the dashboard and alert rules, rendered
  with `kubectl kustomize` and published verbatim.

[tnoff/docker-apps](https://github.com/tnoff/docker-apps/tree/main/monitoring/oci-monitoring-exporter) runs them as two
HelmReleases that pin a version, and holds what an environment tunes as chart values: the image tag, region, node
selector, the sidecar's tag and identity domain, and the real `queries`. The chart owns the structure. A version bump there
is a reviewed pull request that the release opens by itself, so a release reaches the cluster when that is merged, not when this repo is.

- It authenticates as a resource principal (`OCI_AUTH=resource_principal`): a
  native `rpst` sidecar exchanges the pod's ServiceAccount token for a short-lived
  token and rewrites it on a timer, so no API key is stored. The access is the
  `k8s-workload-oci-monitoring-exporter` policy in `tnoff/terraform`.
- The query list is the ConfigMap `oci-monitoring-exporter-queries`, mounted at
  `/etc/oci-monitoring-exporter/queries.yaml`, from the `queries` chart value. Currently `oci_computeagent`
  (CPU, memory), `oci_oke` (node condition) and `oci_objectstorage` (stored
  bytes, object count).
- The monitoring OTel collector scrapes `:9090/metrics` every 60s (job
  `oci-monitoring-exporter`) and forwards to Mimir; a NetworkPolicy in docker-apps allows only
  the collector to reach that port. Grafana alert rules and the
  `oci-monitoring` dashboard (the observability chart) are built on these series.

## Development

```bash
pip install -e '.[dev]'
tox                 # pytest + pylint + bandit across py3.13 / py3.14 / py3.15
python -m src.oci_monitoring_exporter
```
