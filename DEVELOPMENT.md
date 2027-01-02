# Development

## Local setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
```

Run the full check suite (matches CI):

```bash
tox            # pytest + pylint + bandit across py3.13 / py3.14 / py3.15
tox -e pytest  # tests + HTML coverage only
tox -e pylint  # lint only
tox -e bandit  # security lint only
```

Run the exporter locally (needs a `~/.oci/config` profile, or `OCI_AUTH=resource_principal` with the variables below and a query file):

```bash
export QUERIES_FILE=$(pwd)/config.example.yaml   # edit the compartment OCIDs first
export METRICS_PORT=9090
python -m src.oci_monitoring_exporter
# then: curl localhost:9090/metrics  and  curl localhost:9090/healthz
```

## Authentication

Two modes, chosen with `OCI_AUTH` (instance principals are not supported):

- `api_key` (default): a traditional OCI user + API key. The SDK reads a
  standard `~/.oci/config` profile; in production the profile + PEM key are
  mounted into the Pod from a Kubernetes Secret. Production no longer uses this
  mode; it is for local runs.
  The reader user needs `read metrics` on the compartments it polls.
- `resource_principal`: `oci.auth.signers.get_resource_principals_signer()`,
  fed by a sidecar that writes a session token and private key to files. The
  signer is built once (lazily, retried each poll until the files exist) and
  reused. `OCI_CONFIG_FILE` / `OCI_PROFILE` are ignored; `OCI_REGION` is passed
  as the client region when set. The Helm chart (not the code) sets the
  `OCI_RESOURCE_PRINCIPAL_*` variables below.

## Environment variables

| Variable                | Default                                       | Purpose                                                      |
|-------------------------|-----------------------------------------------|--------------------------------------------------------------|
| `QUERIES_FILE`          | `/etc/oci-monitoring-exporter/queries.yaml`   | Path to the YAML query config (mounted as a ConfigMap).      |
| `OCI_COMPARTMENT_ID`    | _(unset)_                                      | Compartment OCID for any query in the YAML that omits `compartment_id`. A query's own value wins. Lets the query file be committed without naming the compartment. |
| `METRICS_ADDR`          | `0.0.0.0`                                      | Bind address for the HTTP server.                            |
| `METRICS_PORT`          | `9090`                                         | Port for `/metrics` + `/healthz`.                            |
| `POLL_INTERVAL_SECONDS` | `60`                                           | Seconds between OCI poll cycles (OCI aggregates to 1m min).  |
| `OCI_AUTH`              | `api_key`                                      | Auth mode: `api_key` or `resource_principal`; anything else fails startup. |
| `OCI_CONFIG_FILE`       | `~/.oci/config`                                | OCI SDK config file location (`api_key` mode only).          |
| `OCI_PROFILE`           | `DEFAULT`                                      | Profile within the OCI config file.                          |
| `OCI_REGION`            | _(unset → profile's region)_                   | Override the region for the Monitoring client.               |
| `OTLP_METRICS_ENABLED`  | `false`                                        | Emit the exporter's own OTLP metrics.                        |
| `OTLP_LOGS_ENABLED`     | `false`                                        | Ship Python logs to OTLP via the OTel `LoggingHandler`.      |
| `OTLP_TRACES_ENABLED`   | `false`                                        | Emit the poll-cycle spans over OTLP.                         |
| `THIRD_PARTY_DEBUG_LOGS`| `false`                                        | Keep urllib3's per-request DEBUG lines (every OTLP/OCI HTTP call). Off by default so they don't drown the app's logs or echo back through OTLP. |

In `resource_principal` mode the OCI SDK itself reads these, set by the
Deployment (the Helm chart; never the code):

| Variable                             | Value                                  |
|--------------------------------------|----------------------------------------|
| `OCI_RESOURCE_PRINCIPAL_VERSION`     | `2.2`                                  |
| `OCI_RESOURCE_PRINCIPAL_RPST`        | Path to the session token file         |
| `OCI_RESOURCE_PRINCIPAL_PRIVATE_PEM` | Path to the private key PEM            |
| `OCI_RESOURCE_PRINCIPAL_REGION`      | OCI region                             |

The OTLP exporters are configured through the standard `OTEL_EXPORTER_OTLP_*`
environment variables (the chart sets `OTEL_EXPORTER_OTLP_ENDPOINT`,
`OTEL_SERVICE_NAME` and friends). `Config` also parses `OTLP_ENDPOINT` and
`OTLP_INSECURE`, but nothing reads them, so setting them has no effect.

## Query config

See [`config.example.yaml`](config.example.yaml). In the cluster the file is the chart's `queries` value, set in
docker-apps. Each entry is one
`(compartment, namespace, metric_names)` tuple with optional `resource_group`,
`statistic` (default `mean`), `interval` (default `1m`), and `lookback_minutes` (default `15`;
raise it for metrics OCI publishes sparsely, such as Object Storage, or the series drops out of `/metrics` between datapoints). A missing file
starts the exporter with no queries (empty `/metrics`) rather than crash-looping.

## Layout

```
src/oci_monitoring_exporter/
  config.py      env vars + YAML query loader
  telemetry.py   OTLP setup for the exporter's own observability
  oci_client.py  OCI Monitoring SDK wrapper + MQL builder (`summarize()` reads the latest datapoint per series)
  exporter.py    Prometheus collector + poll cycle
  main.py        HTTP server (/metrics + /healthz), poll loop, signal handling
chart/           the workload Helm chart: Deployment, Service, ConfigMap, ServiceAccount (see Helm charts)
observability/   the Grafana folder, dashboard and alert rules, shipped as the observability Helm chart (see below)
```

## Helm charts

Two charts are published by every release, both at `VERSION`: `oci-monitoring-exporter-chart` (from `chart/`) and
`oci-monitoring-exporter-observability` (from `observability/`, see the next section). `Chart.yaml`'s versions are
placeholders; the release packages with `--version` and `--app-version`, so one number names the chart and the image
tag it runs.

- The chart owns structure: the pod shape, the sidecar wiring, the labels, the app name (`oci-monitoring-exporter` is
  the catalog Component, the `kubernetes-id` label and the OTEL `service.name`, so it is not a value).
- tnoff/docker-apps owns values: image tag, `oci.region`, node selector, resources, the real `queries`, and the
  sidecar's `rpst.image.tag` and `rpst.domainUrl`. `oci.region`, `rpst.image.tag` and `rpst.domainUrl` have no default and fail the render when unset. `chart/values.schema.json` rejects unknown keys and wrong types, so a new value needs an entry there too. Add a
  new knob to `values.yaml` with a safe default, and document it in `chart/README.md`.
- `chart/ci/test-values.yaml` holds placeholder values for CI (not prod values). The `Helm chart` CI job runs
  `helm lint --strict`, renders with those values and checks the result with kubeconform. To do the same locally:
  `helm lint chart -f chart/ci/test-values.yaml --strict` and `helm template x chart -f chart/ci/test-values.yaml`.
- A chart change needs a `VERSION` bump and a changelog fragment to reach the cluster, like code does. The release
  then asks docker-apps to move its two pins: that opens a gated pull request (`bump-chart/oci-monitoring-exporter-<version>`),
  and nothing deploys until it is merged.
- The query format is the same file described in Query config below; `chart/values.yaml`'s `queries` is its default.

## Dashboards and alert rules

`observability/` holds the exporter's dashboard and its alerts as Grafana Operator resources. A release renders the
folder with `kubectl kustomize` and publishes it as the `oci-monitoring-exporter-observability` Helm chart (at the same
`VERSION` as the workload chart); docker-apps runs it as a HelmRelease in the `monitoring` namespace. A merge that does
not bump `VERSION` therefore changes nothing in Grafana until the next release, and a release only reaches Grafana when
docker-apps merges the bump to its pinned chart versions. Nothing here is applied by hand.

- `dashboards/oci-exporter.json` is the dashboard as plain JSON. `kustomization.yaml` wraps it in a ConfigMap, and
  `nameref.yaml` makes kustomize follow the ConfigMap's hashed name into the dashboard resource.
- `alerts/oci-monitoring-exporter.yaml` has the Poll Stalled, Poll Errors, Span Success Rate Low, Poll Slow and Output Missing rules
  (each has a `runbook_url` into `docs/RUNBOOK.md`). The poll rules read the collector's span metrics (`traces_span_metrics_calls`): Poll Stalled and Poll Errors for
  `oci_exporter.namespace.poll`, Span Success Rate Low for every span the exporter emits. Poll Slow reads the duration
  buckets (`traces_span_metrics_duration_bucket`) of `oci_exporter.poll`: it fires when the p95 over 30 minutes is over
  10s (the poll is every 60s and normally takes about a second), and stays quiet under 10 polls in the window.
- `lint.yaml` tells `observability-lint` that the collector produces span metrics.
- The `oci-monitoring-exporter-telemetry` ConfigMap (label `tnoff.dev/telemetry-manifest`) carries `telemetry.yaml` and
  `lint.yaml` into the observability chart, so the cluster has the contract of the release that is running. The
  daily drift job in tnoff/docker-apps#2648 lists ConfigMaps by that label and compares the manifest with what Mimir
  and Tempo see. Nothing mounts it. `telemetry.yaml` is at the repo root, outside `observability/`, so rendering needs
  `--load-restrictor LoadRestrictionsNone` (CI and the publish workflow pass it).

Check a change before pushing: `pip install "git+https://github.com/tnoff/observability-lint@v0.11.0"`, then
`observability-lint check .` and `kubectl kustomize --load-restrictor LoadRestrictionsNone observability`. CI runs both.

## Workflows

Three files in `.github/workflows/`, plus the fleet failure notifier:

- `ci.yml` runs on pull requests. The `CI result` job is the one the branch ruleset requires. Which jobs run
  depends on the files changed: the tests when `src/`, `tests/`, `pyproject.toml`, `tox.ini`, `.pylintrc*` or
  `.github/` change; the image build when the Dockerfile, `pyproject.toml` or `src/` change; the workflow contracts
  check when `.github/` changes; the observability check when `observability/`, `telemetry.yaml` or `.github/`
  change. The secret scan always runs. The lists are in the `changes` job, so a new top-level
  source directory has to be added there.
- `cd.yml` runs on pushes to `main`: the release, the image push (when an image input changed), the two Helm chart
  pushes and the docker-apps chart bump (on a release), the mirror, the docs, and a tox cache re-warm when `pyproject.toml` or `tox.ini` changed.
- `scheduled.yml` runs weekly, and by hand from the Actions tab. The weekly run does Renovate, branch cleanup and
  a full tox run on every interpreter (the coverage report is kept as an artifact for 30 days, and a failure
  alerts like any other). A manual run does Renovate only, unless you tick branch cleanup or set `tox` to `cache`
  (build the environments and save the cache for pull requests) or `full`.

## Releasing

`VERSION` is the single source of truth: bump it and add a changelog fragment under `changelog.d/`, and CD folds the
fragments into `CHANGELOG.md`, tags the commit and creates the GitHub release in the one run. A merge that does not
change `VERSION` releases nothing, and a fragment merged without a bump waits for the next one. Don't tag by hand.

The image is pushed to OCIR (`iad.ocir.io/tnoff/oci-monitoring-exporter`, with a short-lived token from the job's
GitHub OIDC identity) only when `VERSION` changed **and** the Dockerfile, `pyproject.toml` or `src/` changed: the
image and the version go hand in hand. Every release also pushes both Helm charts at `VERSION`.

Renovate's code updates go on `renovate/dev-` branches, which bump `VERSION`. Everything that is not code (action
and workflow pins, test and lint tooling) is one grouped `ci tooling` PR with no bump, so it never releases.
