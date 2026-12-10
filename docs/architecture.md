# System architecture

## Goal

Cassian is a batch execution platform built around a simple policy: start cheaply
on Spot, recover safely from interruption, and escalate to On-Demand after a
configured number of interrupted attempts.

The control plane owns orchestration. Workers own workload execution and durable
checkpoint creation. Infrastructure adapters keep AWS and Kubernetes details out
of the domain model.

## Components

### FastAPI control plane

The API validates job submissions, creates the initial DynamoDB record, returns
job status, and exposes Prometheus metrics. A reconciler in the separate
controller deployment observes incomplete attempts and creates replacement
Kubernetes Jobs. Exactly one controller runs at a time; the chart rejects more
than one replica and rolls the controller out with `Recreate` (see
[ADR 0004](decisions/0004-single-active-controller.md)).

The API never performs batch work in-process in production.
Its container includes the Kubernetes client; the separate worker image does
not, because workers only use DynamoDB and S3 through their IRSA role.

### DynamoDB job repository

DynamoDB is the authoritative store for:

- job policy and lifecycle status;
- active generation and attempt history;
- placement and interruption counters;
- checkpoint metadata, not checkpoint payloads;
- failure and recovery timestamps; and
- runtime and estimated-cost accounting inputs.

State mutations use conditional writes. A worker update is accepted only when its
generation matches the job's active generation.

### S3 checkpoint store

S3 stores only the workload state required to resume execution. Checkpoints are
immutable by generation and sequence, for example:

```text
s3://<bucket>/cassian/checkpoints/jobs/<job-id>/generations/<generation>/checkpoints/<sequence>.json
```

The job record points to the latest accepted checkpoint. DynamoDB, not an S3
object listing, determines the current job status.

### Kubernetes Jobs

Every attempt is a separate Kubernetes Job. The scheduler selects a node group
through node selectors, labels, taints, and tolerations:

- Spot attempts run only on the Spot worker node group.
- fallback and `on_demand_only` attempts run on the On-Demand node group.
- the API, Prometheus, Grafana, and platform controllers run On-Demand.

Job names include the Cassian job ID and generation so reconciliation is
idempotent and inspectable.

The control plane builds these manifests deterministically before talking to the
Kubernetes API. Each manifest uses the dedicated worker IRSA service account,
does not mount a Kubernetes API token, sets `restartPolicy: Never` and
`backoffLimit: 0`, and grants enough termination time for checkpoint shutdown.
Spot and On-Demand scheduling labels/tolerations are configuration rather than
hard-coded cluster assumptions.

The Job launcher treats a name conflict as successful only after checking the
existing Job's Cassian identity labels. This makes a repeated control-plane
request idempotent without silently adopting another workload's Job.

The reconciler consumes a read-only Job and Pod status adapter. A failed Job's
own reason, such as `BackoffLimitExceeded`, does not say why its Pod stopped, so
the adapter also reads the attempt's Pods. A `DisruptionTarget` condition, a
Pod reason such as `Evicted` or `NodeShutdown`, the worker's SIGTERM exit code
143, or a Pod that was deleted marks the attempt as disrupted rather than
failed. A disrupted Spot attempt counts towards the Spot interruption limit
whether or not the worker managed to record its SIGTERM; a SIGTERM seen by both
the worker and the reconciler is counted once. Worker pods do not receive
Kubernetes API tokens.

When Kubernetes execution mode is selected, the control plane chooses placement
directly from the job's operational policy, records the generation-scoped
attempt, launches the Job, and stores its name/UID as the external identity.

### Worker

The worker receives a job ID and generation, loads the job record and latest
checkpoint, processes bounded units of work, writes checkpoints, and reports
heartbeats and terminal state. Each completed chunk publishes a checkpoint.
On SIGTERM, it stops starting new work, preserves the latest completed checkpoint,
records the interruption, and exits non-zero within the termination grace period.

Generation fencing remains authoritative even if an old worker survives long
enough to issue another update.

### Node termination handling

EKS managed node groups react to Spot interruption notices and drain the node.
Kubernetes sends SIGTERM to the worker pod. The worker preserves its completed
checkpoint progress and exits; the reconciler then observes the incomplete attempt and creates the next
generation. AWS Node Termination Handler is not installed for this managed-node
group deployment.

### Observability

The API exposes low-cardinality Prometheus metrics at `/system/metrics`, derived
from persisted job state and never labelled with job IDs. The Helm API Service is
discoverable through annotations or a ServiceMonitor. The demo uses a
ServiceMonitor with annotation-based scraping disabled. Grafana has three dashboards:

- Reliability: running/queued/failed jobs, checkpoints, recovery success ratio,
  and p50/p95 completed-job duration.
- Recovery: interruptions, recovery attempts/successes, and p95 checkpoint age.
- Cost: Spot and On-Demand runtime, estimated On-Demand baseline, estimated
  savings, and fallback count.

Job IDs belong in logs and traces, not metric labels.

## Security boundaries

- Jenkins uses its agent's configured AWS identity to publish images to ECR;
  Argo CD applies the release chart inside the cluster.
- Pods access DynamoDB or S3 through separate least-privilege IRSA roles.
- No AWS credentials are committed to the repository, images, or Helm values.
- The API service account can mutate only Cassian Jobs in its namespace.
- The reconciler has the same namespace-scoped Job permission and can also
  get and list Pods in its namespace; the worker service account is
  deliberately excluded from Kubernetes RBAC.
- Worker containers run without Kubernetes API write access.
- Helm exposes the worker's IRSA annotation, Spot/On-Demand node selectors,
  Spot tolerations, and checkpoint termination grace period as deployment values.

## Deployment flow

Terraform provisions the AWS network, EKS cluster/capacity/add-ons, IAM/IRSA,
logs, S3 checkpoints, DynamoDB, and ECR. Separate backend, foundation, and
runtime states preserve durable resources during ordinary cluster shutdown.
Its validated outputs supply Helm environment values and cluster bootstrap.
Terraform does not own Helm releases or generation-scoped worker Jobs. See
[Terraform operations](terraform.md) and [ADR 0003](decisions/0003-terraform-ownership-and-state.md).

Jenkins runs tests, linting, and Helm validation, builds API and worker images,
scans both with Trivy, and pushes them to ECR. It publishes a tested chart and
exact image digests to `deploy/release/` on `main`. Argo CD renders that Helm chart
and syncs it to EKS. Infrastructure provisioning remains separate from delivery.
See [Delivery pipeline](delivery.md) for setup and stage details.
