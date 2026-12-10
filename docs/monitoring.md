# Monitoring setup

Cassian exposes low-cardinality Prometheus metrics at
`/system/metrics`. Metrics are aggregated across the fleet; job IDs must stay
in logs and traces rather than becoming Prometheus labels. Each scrape is
built from a scan of the job table; scrapes within `METRICS_CACHE_SECONDS`
(default 15) of the last scan on the same API replica reuse its result.

## Prerequisites

Provision AWS and export `.cassian-local/environment.json` using
[Terraform operations](terraform.md). The bootstrap helper validates that
contract and uses its cluster context.

Install Prometheus Operator and Grafana in the target EKS cluster (for example,
the `kube-prometheus-stack` Helm release). Its Grafana sidecar must watch
ConfigMaps labelled `grafana_dashboard: "1"`. Enable the chart's
`monitoring.serviceMonitor` only after the `ServiceMonitor` CRD is available.

For EKS managed node groups, do not install AWS Node Termination Handler.
EKS handles interrupted Spot nodes; Kubernetes terminates the worker Pod and
Cassian stops new work and preserves the latest completed chunk checkpoint
within its configured termination grace period.

## Install

For the `cassian-demo` EKS cluster, install the pinned
`kube-prometheus-stack` version with
[`kube-prometheus-stack-demo.yaml`](../deploy/monitoring/kube-prometheus-stack-demo.yaml).
It disables EKS control-plane component scrapes (those endpoints are AWS
managed), keeps seven days of non-persistent demo data, and schedules the
central monitoring workloads on On-Demand capacity. Grafana credentials belong
in the Kubernetes `grafana-admin` Secret, never this repository.

Install the pinned monitoring stack with its private Grafana Secret:

```bash
python3 deploy/bootstrap-cluster.py monitoring
```

After monitoring is ready, Jenkins publishes Cassian's tested ECR digests and
chart to the release snapshot on `main`; Argo CD installs the application with
its ECR/IRSA overlay. Follow [Delivery pipeline](delivery.md) for setup and release steps.

The bundled API Service annotations support annotation-based Prometheus
discovery. With Prometheus Operator, set `monitoring.serviceMonitor.enabled=true`
instead; its selector discovers the same API Service and scrapes every 30
seconds by default. Do not enable both mechanisms if your Prometheus setup would
scrape the service twice.

Grafana provisions the bundled Reliability, Recovery, and Cost Signals
dashboards from labelled ConfigMaps. Set `pricing.spotWorkerHourlyRate` and
`pricing.onDemandWorkerHourlyRate` to the actual hourly rates for the deployed
worker node-group shape. Cassian records those rates with each attempt, then
calculates runtime, On-Demand baseline cost, and savings from persisted attempt
timestamps. Leave either value empty when it is not known; this deliberately
suppresses a made-up savings estimate.

## Verify

```bash
export CASSIAN_CONTEXT=$(python3 -c 'import json; print(json.load(open(".cassian-local/environment.json"))["cluster_context"])')
kubectl --context "$CASSIAN_CONTEXT" -n cassian get servicemonitor,configmap -l app.kubernetes.io/name=cassian
kubectl --context "$CASSIAN_CONTEXT" -n cassian port-forward service/cassian-cassian-api 8000:8000
```

Keep the forward running; in another terminal:

```bash
curl -fsS http://127.0.0.1:8000/system/metrics
```

Confirm Prometheus shows the API scrape target as healthy, then open the three
Grafana dashboards. A Spot interruption should increase
`cassian_spot_interruptions`; the replacement attempt should increase
`cassian_recoveries` after it resumes from its last checkpoint.
