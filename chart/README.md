# oci-monitoring-exporter-chart

The exporter's workload manifests as a Helm chart: Deployment (with the rpst sidecar), Service, ConfigMap (the queries
file) and ServiceAccount. The observability (dashboard and alert rules) is a second chart built from `../observability`.

Structure lives in `templates/`; what an environment tunes lives in `values.yaml`, and tnoff/docker-apps sets it through
its HelmRelease: region, node selector, resources, polling interval, the OTLP endpoint, the real `queries`, and the
sidecar's image tag and identity domain. Values with no safe default (`oci.region`, `rpst.image.tag`, `rpst.domainUrl`)
fail the render when unset. The app name (`oci-monitoring-exporter`) is not a value: it is the catalog Component, the
`kubernetes-id` label and the OTEL `service.name`.

`values.schema.json` is checked by `helm lint`, `template` and the install: a misspelled key (which Helm would otherwise ignore), a number where a tag must be a string (an all-digit sha written without quotes), or a malformed region or URL fails the render. CI renders with `ci/test-values.yaml` (placeholders, not prod values). `Chart.yaml` versions are placeholders: the
release packages with `--version` and `--app-version` so one number names the chart and the image it runs.
