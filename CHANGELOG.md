# Changelog

All notable changes to the OCI Monitoring exporter will be documented in this
file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.8] - 2027-01-02

### Changed

- The observability chart now also carries the exporter's `telemetry.yaml` and `lint.yaml` in a ConfigMap named `oci-monitoring-exporter-telemetry`, labelled `tnoff.dev/telemetry-manifest`, so a job in the cluster can compare the telemetry contract of the running release with what the exporter emits (tnoff/docker-apps#2648). Nothing mounts it and the exporter is unchanged. The publish job renders the chart with the new `observability_allow_outside_files` input of `helm-push-oidc` v1.1.0, because `telemetry.yaml` sits at the repo root, and CI checks that the rendered ConfigMap equals the repo's two files. This is the first release that carries it: the 0.3.7 publish did not include it.

## [0.3.7] - 2027-01-01

### Changed

- Bumped oci to v2.195.1

## [0.3.6] - 2027-01-01

### Changed

- The alert rules link to a runbook (`docs/RUNBOOK.md`) through a `runbook_url` annotation, so the Discord message and the Grafana rule page point at what to check first. No change to what the exporter does or to any alert's query or threshold.

## [0.3.5] - 2027-01-01

### Changed

- The Helm chart has a `values.schema.json`, so a misspelled value key (which Helm ignored) or an unquoted all-digit tag (a number, not a string) now fails the render instead of changing nothing or deploying a different tag. No change to what the exporter does or to the rendered manifests.

## [0.3.4] - 2027-01-01

### Changed

- A release now also publishes the exporter's two Helm charts to OCIR, `oci-monitoring-exporter-chart` (Deployment with the rpst sidecar, Service, ConfigMap, ServiceAccount) and `oci-monitoring-exporter-observability` (the dashboard and alert rules), both at the release version and naming the image built with it. Nothing deploys from them yet: docker-apps still runs its own manifests. The exporter itself is unchanged.

## [0.3.3] - 2026-12-30

### Changed

- A malformed query in the YAML config is now rejected at startup as a configuration error (logged, exit 1) instead of misbehaving at poll time or raising an uncaught exception. This covers YAML syntax errors, a root or query entry that is not a mapping (including `[]` and `0`, which used to pass as an empty file), and mistyped fields: `metric_names` must be a list of strings (a bare string used to be iterated character by character), and `statistic`, `interval` and `resource_group` must be non-empty strings. `lookback_minutes` is no longer coerced with `int()`, so a quoted number such as `"180"`, a float or `true` is now rejected; write it as a plain integer.

## [0.3.2] - 2026-12-27

### Changed

- A query can set `lookback_minutes` (default 15) to widen how far back the exporter asks OCI for datapoints. Object Storage metrics are published about hourly, so with the fixed 15-minute window most polls returned nothing and the `oci_monitoring_objectstorage_*` series kept vanishing from `/metrics`, which fired OCI Exporter Output Missing.

## [0.3.1] - 2026-12-26

### Changed

- Bumped oci to v2.195.0

## [0.3.0] - 2026-12-20

### Changed

- The exporter no longer emits its own `oci_exporter_poll_total` and `oci_exporter_poll_duration_seconds` OTLP metrics. Poll health is read from the span metrics the collector derives from its traces instead (`traces_span_metrics_calls` for `oci_exporter.namespace.poll` and `traces_span_metrics_duration_*` for `oci_exporter.oci.summarize`), which is what its alerts and dashboard already use. The per-namespace label on those two series is gone with them. The Prometheus series it re-exposes on `/metrics` are unchanged, and `OTLP_METRICS_ENABLED` is still read but nothing emits through it.
- The exporter's spans now end with status `OK` when they succeed (the poll cycle, each namespace poll and each OCI call) instead of the default `UNSET`; failures are still `ERROR`. This makes a successful span distinguishable from one that never recorded a result, and matches how discord-bot marks success. Its `Poll Stalled` alert now counts any span that is not an error as a success, so it works with either status.

## [0.2.31] - 2026-12-19

### Changed

- Excluded the exporter's own `urllib3` and `opentelemetry` log records from the OTLP log handler, so export logging can no longer feed back into the export queue and stall flush or shutdown.

## [0.2.30] - 2026-12-19

### Changed

- Bumped prometheus-client to v0.27.0

## [0.2.29] - 2026-12-19

### Changed

- Bumped oci to v2.194.0

## [0.2.28] - 2026-12-18

### Changed

- Added OTLP tracing, off by default (`OTLP_TRACES_ENABLED=true`): an `oci_exporter.poll` span per poll cycle, an `oci_exporter.namespace.poll` child per configured query and an `oci_exporter.oci.summarize` client span around each OCI Monitoring call. Failures set the span status and record the exception. The spans are documented, with their kinds, in `telemetry.yaml` and `docs/TELEMETRY.md`.

## [0.2.27] - 2026-12-18

### Changed

- Bumped opentelemetry-sdk to v1.46.2 and PyYAML to v6.0.5, so the pins match the exact ones the `otel-contract` test plugin (now v0.3.1) declares; the two would not resolve together otherwise.

## [0.2.26] - 2026-12-05

### Changed

- Bumped oci to v2.193.0

## [0.2.25] - 2026-12-05

### Changed

- Bumped opentelemetry-sdk to v1.46.1

## [0.2.24] - 2026-11-28

### Changed

- Bumped oci to v2.192.0

## [0.2.23] - 2026-11-21

### Changed

- Bumped oci to v2.191.0

## [0.2.22] - 2026-11-21

### Changed

- Bumped pyyaml to v6.0.4

## [0.2.21] - 2026-11-14

### Changed

- Bumped oci to v2.190.0

## [0.2.20] - 2026-10-31

### Changed

- Bumped opentelemetry-sdk to v1.45.2

## [0.2.19] - 2026-10-31

### Changed

- Bumped oci to v2.189.0

## [0.2.18] - 2026-10-25

### Changed

- Bumped oci to v2.188.0

## [0.2.17] - 2026-10-20

### Changed

- Changed tox to also test Python 3.15, with pylint and bandit moving to 3.15; the 3.13 floor is unchanged

## [0.2.16] - 2026-10-17

### Changed

- chore(deps): update python docker tag to v3.15

## [0.2.15] - 2026-10-17

### Changed

- Bumped oci to v2.187.2

## [0.2.14] - 2026-10-07

### Changed

- Bumped opentelemetry-sdk to v1.45.1

## [0.2.13] - 2026-10-07

### Changed

- Bumped oci to v2.187.1

## [0.2.12] - 2026-08-22

### Changed

- Bumped oci to v2.184.1

## [0.2.11] - 2026-08-07

### Changed

- Bumped oci to v2.184.0

## [0.2.10] - 2026-08-01

### Changed

- Bumped oci to v2.183.0

## [0.2.9] - 2026-07-25

### Changed

- Bumped prometheus-client to v0.26.0

## [0.2.8] - 2026-07-25

### Changed

- Bumped oci to v2.182.1

## [0.2.7] - 2026-07-20

### Changed

- Bumped opentelemetry-sdk to v1.44.0

## [0.2.6] - 2026-07-19

### Changed

- Bumped oci to v2.182.0

## [0.2.5] - 2026-07-17

### Changed

- pyproject.toml now reads its version dynamically from the VERSION file

## [0.2.4] - 2026-07-12

### Changed

- Bumped oci to v2.181.1

## [0.2.3] - 2026-07-11

### Changed

- Bumped opentelemetry-sdk to v1.43.0

## [0.2.2] - 2026-07-10

### Changed

- Bumped prometheus-client to v0.25.0

## [0.2.1] - 2026-07-03

### Changed

- Bumped pyyaml to v6.0.3

## [Unreleased]

### Added

- `THIRD_PARTY_DEBUG_LOGS` env toggle (default `false`). When off, the chatty
  `urllib3` logger is quieted to `WARNING` at startup so its per-request DEBUG
  lines — one for *every* OTLP export POST (`"POST /v1/logs HTTP/1.1" 200`) and
  OCI API call, which the OTLP `LoggingHandler` then ships straight back out —
  no longer drown the exporter's own logs. Set it to `true` to restore them for
  debugging the HTTP/OTLP path. The exporter's own logs stay at DEBUG either way.

## [0.2.0] - 2026-06-18

### Added

- Step 2 — the OCI read path. `OCIMonitoringClient.summarize` now calls
  `summarize_metrics_data` for each metric in a query (over a 15-minute
  window), keeps the newest aggregated datapoint per series, and flattens it
  into a `Datapoint` carrying the OCI dimensions (`resourceId`, `region`, …)
  as Prometheus labels. The exporter now serves live OCI metrics on
  `/metrics` instead of an empty registry.

### Changed

- `OCIMetricsCollector` now builds each gauge family from the *union* of its
  series' dimension keys (filling missing keys with `""`), so series of the
  same metric with differing OCI dimensions no longer break exposition.

## [0.1.0] - 2026-06-17

### Added

- Initial repo skeleton (Step 1b). Runs end-to-end and serves an empty
  `/metrics`; the OCI read path lands in Step 2.
  - `src/oci_monitoring_exporter/` package: `config` (env vars + YAML query
    loader), `telemetry` (OTLP logs + metrics for the exporter's own
    observability), `oci_client` (Monitoring SDK wrapper + MQL builder;
    `summarize()` stubbed), `exporter` (Prometheus collector + poll cycle),
    `main` (HTTP server for `/metrics` + `/healthz`, poll loop, signal
    handling).
  - Two-stage `Dockerfile` (`python:3.14-slim`, non-root `exporter` user,
    `build-essential` confined to the builder for `crc32c`).
  - `.gitlab-ci.yml` with the shared tag / docker-push / renovate / trufflehog
    / bump-version / trigger-bump / tox-pipeline templates.
  - `pyproject.toml` (`oci`, `prometheus-client`, `PyYAML`, `opentelemetry-*`)
    + `tox.ini` (py3.13 / py3.14) + `renovate.json`.
  - Test suite covering config loading/validation, telemetry setup, the MQL
    builder, the Prometheus collector, and the HTTP/poll-loop wiring.
  - `config.example.yaml`, `README.md`, `DEVELOPMENT.md`.
