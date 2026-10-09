# Monitoring setup

Cassian exposes low-cardinality Prometheus metrics at
`/system/metrics`. Metrics are aggregated across the fleet; job IDs must stay
in logs and traces rather than becoming Prometheus labels.

## Prerequisites

Install Prometheus Operator and Grafana in the target EKS cluster (for example,
the `kube-prometheus-stack` Helm release). Its Grafana sidecar must watch
ConfigMaps labelled `grafana_dashboard: "1"`. Enable the chart's
`monitoring.serviceMonitor` only after the `ServiceMonitor` CRD is available.

Install AWS Node Termination Handler as a companion EKS release. Cassian relies
on it to drain interrupted Spot nodes, allowing Kubernetes to send SIGTERM and
the worker to publish its final checkpoint within its configured grace period.

## Install

Create an environment-specific values file outside source control with real ECR
image references, DynamoDB/S3 resource names, and IRSA role annotations. Start
from `charts/cassian/values-demo.yaml` for a demo or
`charts/cassian/values-production.yaml` for production:

```bash
helm upgrade --install cassian charts/cassian \
  --namespace cassian --create-namespace \
  --values charts/cassian/values-production.yaml \
  --values /secure/path/cassian-production-values.yaml
```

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
kubectl -n cassian get servicemonitor,configmap -l app.kubernetes.io/name=cassian
kubectl -n cassian port-forward service/cassian-cassian-api 8000:8000
curl -fsS http://127.0.0.1:8000/system/metrics
```

Confirm Prometheus shows the API scrape target as healthy, then open the three
Grafana dashboards. A Spot interruption should increase
`cassian_spot_interruptions`; the replacement attempt should increase
`cassian_recoveries` after it resumes from its last checkpoint.
