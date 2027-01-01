# Runbook

What to do when one of this service's alerts fires, or when its data looks wrong. The six rules live in
`observability/alerts/oci-monitoring-exporter.yaml` (Grafana folder `system-monitoring`, Discord receiver) and all carry
`system: monitoring`, `component: oci-monitoring-exporter`. Dashboard: **OCI Monitoring Exporter** (uid `oci-exporter`).

Commands are read-only unless marked **changes prod**. Ask before running those.

## How it fits together

```
 pod oci-monitoring-exporter (ns monitoring, 1 replica, RollingUpdate)
   init container rpst  ── trades the ServiceAccount token for an OCI session token, every 5400s ──▶ files
   container oci-monitoring-exporter ── signs OCI Monitoring calls with those files ──▶ /metrics :9090
                                                                                          ▲ scraped every 60s
                                                       OTel collector (job oci-monitoring-exporter) ──▶ Mimir
```

- The alerts read **span metrics** (`traces_span_metrics_calls`, made by the collector from the exporter's traces), so an
  alert can fire because the exporter is broken, or because traces stopped reaching the collector.
- Access is the `k8s-workload-oci-monitoring-exporter` policy (`k8s_workloads` in `tnoff/terraform`, `oci/oci.tf`): it
  grants `read metrics in tenancy` to `system:serviceaccount:monitoring:oci-monitoring-exporter` and nothing else.
- The pod is deployed by two HelmReleases in `monitoring` (`oci-monitoring-exporter` and
  `oci-monitoring-exporter-observability`), pinned in `tnoff/docker-apps` `monitoring/oci-monitoring-exporter/release.yaml`.

## First look (any alert)

```bash
kubectl -n monitoring get pods -l app=oci-monitoring-exporter          # Ready 1/1? restarts?
kubectl -n monitoring logs deploy/oci-monitoring-exporter -c oci-monitoring-exporter --tail=50
kubectl -n monitoring logs deploy/oci-monitoring-exporter -c rpst --tail=20
kubectl -n monitoring get helmrelease oci-monitoring-exporter oci-monitoring-exporter-observability
```

A healthy exporter logs `poll cycle complete: N datapoint(s) from 3 query(ies)` each minute, the sidecar logs
`rpst issued ... Next refresh in 5400s`, and both HelmReleases say `Helm upgrade succeeded`.

Log lines that mean something:

| Line | Where | Means |
|---|---|---|
| `RPST exchange failed ...` | `rpst` | The token exchange was refused or unreachable. See *Poll Stalled / Poll Errors: token*. |
| `Resource principal signer not ready (...); will retry on the next poll` | exporter | The token files are not there yet. Normal for a few seconds after a start; a problem if it persists. |
| `poll failed for namespace <ns>: ...` | exporter | One query failed. The text carries the OCI status code (401, 403, 404, 429, 5xx). |
| `poll cycle raised: ...` | exporter | Something outside a single query failed. |

## Alerts

### OCI Exporter Poll Stalled

Rule uid: `oci-monitoring-exporter-poll-stalled`.

No successful `oci_exporter.namespace.poll` span in 15 minutes (5m `for`). No data also fires it.

1. Pod not running, or restarting: `kubectl -n monitoring describe pod -l app=oci-monitoring-exporter`. An image pull or
   scheduling problem shows in the events.
2. Pod is running and logging `poll cycle complete`: the exporter is fine and the **traces are not arriving**. Check the
   collector (`otel-collector` in `monitoring`), and whether other services' span metrics are also missing in Mimir. That
   is a platform problem, not this service's.
3. Pod is running and logging errors: see *Poll Errors*.

### OCI Exporter Poll Errors

Rule uid: `oci-monitoring-exporter-poll-errors`.

More than 3 failed polls in 15 minutes. Read the status code in `poll failed for namespace ...`:

| Status | Likely cause | Next step |
|---|---|---|
| 401 | Token missing, expired or not accepted | *Token* below |
| 403 / 404 | Policy changed or removed, or the compartment or metric no longer exists | Check the policy in terraform; check `queries` in docker-apps `release.yaml` |
| 429 | OCI rate limiting | Usually clears; if not, the query list grew. Look at the OCI call panels |
| 5xx / timeout | OCI side | Check OCI status; it clears by itself |

**Token.** In the `rpst` log, a success is `rpst issued jti=... sub=system:serviceaccount:monitoring:oci-monitoring-exporter`.
If you see `RPST exchange failed`, the workload-federation path is the problem, not this service. Check whether the
canary is failing too (`kubectl -n monitoring get cronjob rpst-canary`, and its latest Job): if it is, every federated
workload is affected and the fix is in the `workload-federation` system (the trust in terraform, the hosted JWKS kept
fresh by the `jwks-publisher` CronJob, which runs every 10 minutes). If only this pod fails, check that the
ServiceAccount name and namespace still match the `oci-monitoring-exporter` entry in `k8s_workloads`.

### OCI Exporter Span Success Rate Low

Rule uid: `oci-monitoring-exporter-span-success`.

Under 95% of the exporter's spans ended without error over 15 minutes. It also catches a failing OCI call inside a poll
that still completes. The **Error Spans** panel lists them; in Tempo:
`{resource.service.name="oci-monitoring-exporter" && status=error}`. Then as *Poll Errors*.

### OCI Exporter Poll Slow

Rule uid: `oci-monitoring-exporter-poll-slow`.

p95 of a poll cycle over 10s for 30 minutes (normally about a second). OCI Monitoring is slow or rate limiting. The
duration panels show which namespace or metric. A cycle longer than the 60s interval delays the next one. Nothing to
fix on our side unless the query list grew; there is no action besides watching it.

### OCI Exporter Output Missing

Rule uid: `oci-monitoring-exporter-output-missing`.

No `oci_monitoring_<family>` series in Mimir for 15 minutes (`family` is one of `computeagent_cpu_utilization`,
`computeagent_memory_utilization`, `oke_kubernetes_node_condition`, `objectstorage_stored_bytes`, `objectstorage_object_count`).

This one matters beyond the exporter: the **OKE node alerts in docker-apps read these series** (Default Pool CPU High, Node
Memory High and Suspiciously Low, Ready Nodes Low), and an empty result reads as healthy there. While it fires, those
alerts cannot.

1. The poll alerts are quiet and the pod is healthy: the exporter is running but not exporting that family. Check
   `queries` in `release.yaml` (a metric or namespace renamed or removed) and the OCI call errors panel.
2. Exporter is healthy and `/metrics` has the series: the scrape is the problem. The `otel-collector` Deployment scrapes
   `oci-monitoring-exporter.monitoring.svc.cluster.local:9090` and only the collector may reach that port (NetworkPolicy
   `allow-oci-monitoring-exporter-ingress`). Check `up{job="oci-monitoring-exporter"}` and the collector's logs.
3. To see what the exporter itself exports, from a pod that is allowed to reach it or with a port-forward:
   `kubectl -n monitoring port-forward deploy/oci-monitoring-exporter 9090` then `curl -s localhost:9090/metrics | grep ^oci_monitoring_ | head`.

## Deploys and rollback

A release of this repo publishes both charts and opens a bump PR in docker-apps (`bump-chart/oci-monitoring-exporter-<version>`).
Nothing deploys until that PR is merged, and the charts' `appVersion` is the image, so the image changes with it.

**Every release restarts the pod**, including one that only changes alerts, dashboards or docs. Each release builds a new
image from its commit and the workload chart's `appVersion` names it, so merging the bump replaces the pod (same Deployment,
about 30 seconds, metrics resume on the next scrape). Seen on 0.3.6, which changed only alert annotations.

- **Bad release after merge:** revert the bump PR in docker-apps (or bump to the last good version). Flux applies it.
- **Failed upgrade:** the HelmRelease retries twice and rolls back on its own. This has never been exercised here, so
  check `kubectl -n monitoring describe helmrelease oci-monitoring-exporter` rather than assuming it worked.
- **Not a revert:** installing over the old Flux-managed objects was a one-time adoption. Do not delete the HelmReleases
  to "reset" them: that uninstalls the Deployment.

## Not covered

- The exporter has no persistent state, so there is nothing to restore.
- **Changes prod:** `kubectl -n monitoring rollout restart deploy/oci-monitoring-exporter` restarts the pod and forces a
  new token exchange. It is safe (one replica, stateless, metrics resume in a minute) but is the last resort, not the first.
