# AGENTS.md

Orientation for AI agents and new contributors. User-facing behaviour,
metric naming and deployment are in [README.md](README.md); env vars, auth and
test commands are in [DEVELOPMENT.md](DEVELOPMENT.md).

## What this is

A thin long-running service that polls OCI Monitoring's
`SummarizeMetricsData` API and re-exposes the latest datapoints as Prometheus
gauges on `/metrics`. It is **both** a producer of Prometheus exposition metrics
(the point — scraped by the in-cluster Prometheus/Mimir) **and** an OTLP
consumer for its own internal observability. Don't conflate the two:
`exporter.py` handles the former, `telemetry.py` the latter.

## Module map

| Module          | Responsibility                                                              |
|-----------------|-----------------------------------------------------------------------------|
| `config.py`     | `Config.from_env()` (runtime knobs) + `load_queries()` (YAML ConfigMap).    |
| `telemetry.py`  | OTLP setup/teardown + the exporter's own metric instruments.                |
| `oci_client.py` | `OCIMonitoringClient` (SDK wrapper) + `build_mql()` + `summarize()`.|
| `exporter.py`   | `OCIMetricsCollector` (Prometheus collector) + `Exporter.poll()`.           |
| `main.py`       | HTTP server (`/metrics` + `/healthz`), poll loop, SIGTERM handling.         |
| `chart/`        | Workload Helm chart; `observability/` is the second chart. Not Python.      |

## Conventions

- **Config, not code.** The metric queries live in a YAML ConfigMap (the chart's `queries` value, set in docker-apps), never
  hardcoded in the readers. Coverage changes shouldn't require an image rebuild.
- **No instance principals.** Auth is a traditional OCI user + API key
  (mounted from a k8s Secret, mirrors `security-scanner-read-bot`) by default
  (`OCI_AUTH=api_key`), with OCI resource principal fed by a token sidecar
  (`OCI_AUTH=resource_principal`) as the opt-in alternative — never instance
  principals.
- **Metric names are derived, not configured.** `exporter.metric_name()` builds
  them from the series OCI returns; renaming that function's output breaks the
  Grafana rules and dashboard in docker-apps that query these series.
- **Bespoke ≠ feature-rich.** Keep it small; resist caching / multi-tenancy /
  auto-discovery.
- **Crib `oke-security-scanner`.** Test layout, OTLP wiring, Dockerfile, and CI
  shape are settled by that sibling — match it rather than reinventing.

## Telemetry contract

The exporter's own OTLP metrics, spans and log shape are documented in `telemetry.yaml` (rendered to
`docs/TELEMETRY.md`, which TechDocs publishes) and enforced by the `otel-contract` pytest plugin: a test run fails when what the
suite emits differs from the file. After changing an instrument, a label or a logger, run
`pytest tests/ --telemetry-update`, fill in any `TODO` descriptions, and commit both files. A new label needs a
`values:` list or a `bounded_by:` reason with `max_values`; an unbounded metric label is not allowed. Instruments
only appear if a test drives them through the real `create_metrics()`, as `test_telemetry_contract.py` does.
The Prometheus series on `/metrics` are a different surface and are not covered.

## Dashboards and alert rules

`observability/` is shipped as the observability Helm chart; see [DEVELOPMENT.md](DEVELOPMENT.md#dashboards-and-alert-rules).
Queries there are checked against `telemetry.yaml` by `observability-lint`, so a renamed span or label in the
exporter needs the rules and panels updated in the same PR. A rule's `uid` is its identity in Grafana: renaming
one deletes the old rule and loses its history.

## Tests

`tox` runs pytest + pylint + bandit across py3.13 / py3.14 / py3.15. pylint is expected
at 10/10, and CI enforces **100% diff coverage** (`diff-cover --fail-under=100`)
— every changed `src/` line must be tested or `# pragma: no cover`'d.
