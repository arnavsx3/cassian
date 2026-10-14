# EKS recovery demonstration

This runbook proves Cassian's operational contract in a non-production EKS
cluster. It is intentionally manual: terminating a node is a disruptive AWS
operation and must be performed only against an explicitly selected demo node
group.

## Preconditions

The latest demo was [fully decommissioned](history/terraform-shutdown-2026-10-14.md);
recreate it before following this runbook.

Provision AWS through [Terraform](terraform.md), export the environment, and
complete bootstrap plus a Jenkins/Argo CD release before running this procedure.
The latest Terraform-created environment and completed recovery are recorded in
[Terraform validation](terraform-validation.md).

- Cassian is installed from digest-pinned images with the controller running.
- DynamoDB, S3, ECR, IRSA, the Spot and On-Demand node groups, Prometheus, and
  Grafana are healthy. AWS Node Termination Handler is not required for EKS
  managed node groups; EKS performs the managed-node interruption handling.
- For cost estimates, set `SPOT_WORKER_HOURLY_RATE` and
  `ON_DEMAND_WORKER_HOURLY_RATE` to actual worker node-group rates. Leave them
  unset when unknown; recovery validation does not require pricing.
- The cluster context targets the non-production demo cluster:

```bash
export CASSIAN_CONTEXT=$(python3 -c 'import json; print(json.load(open(".cassian-local/environment.json"))["cluster_context"])')
printf '%s\n' "$CASSIAN_CONTEXT"
kubectl --context "$CASSIAN_CONTEXT" -n cassian get deploy,pods
kubectl --context "$CASSIAN_CONTEXT" get nodes -L cassian.io/capacity
```

Do not continue unless the selected node has
`cassian.io/capacity=spot` and belongs to the intended demo environment.

## Run

Port-forward the API and submit a workload long enough to interrupt before it
completes. Start the port forward in a separate terminal with
`CASSIAN_CONTEXT` set as above:

```bash
kubectl --context "$CASSIAN_CONTEXT" -n cassian port-forward service/cassian-cassian-api 8000:8000
```

In the submission terminal:

```bash
curl -fsS -X POST http://127.0.0.1:8000/jobs \
  -H 'content-type: application/json' \
  -d '{"total_records":1000000000,"chunk_size":50000,"required_vcpus":1,"required_memory_gib":1,"execution_policy":"spot_preferred","max_spot_interruptions":1}' \
  | tee /tmp/cassian-demo-job.json

JOB_ID=$(jq -r .job_id /tmp/cassian-demo-job.json)
kubectl --context "$CASSIAN_CONTEXT" -n cassian get jobs,pods -l cassian.io/job-id="$JOB_ID" -w
```

The demo requests one CPU because a two-vCPU `m7i-flex.large` node has less
than two CPUs allocatable after system reservations. A two-CPU worker request
would stay Pending on this node shape.

Wait until the initial worker pod is running on a Spot node and has published at
least one checkpoint. Record the initial generation and checkpoint key:

```bash
curl -fsS "http://127.0.0.1:8000/jobs/$JOB_ID" | jq '{status,worker_generation,processed_records,latest_checkpoint_key,attempts}'
```

Using the approved AWS/EKS procedure for the demo environment, terminate or
drain that exact Spot node. The EKS managed node group handles the interruption;
Kubernetes sends the worker SIGTERM. Do not delete the DynamoDB record or the
S3 checkpoint.

Observe the controller create a higher-generation worker Job. With
`max_spot_interruptions: 1`, that replacement must have
`cassian.io/placement=on_demand`:

```bash
kubectl --context "$CASSIAN_CONTEXT" -n cassian get jobs -l cassian.io/job-id="$JOB_ID" \
  -L cassian.io/generation,cassian.io/placement
curl -fsS "http://127.0.0.1:8000/jobs/$JOB_ID" | jq '{status,worker_generation,processed_records,latest_checkpoint_key,spot_interruption_count,recovery_count,attempts}'
```

Wait for `status` to become `COMPLETED`. The second attempt must begin from the
last persisted checkpoint rather than record zero progress. If you drained a
node, uncordon that exact demo node after collecting evidence and verify it is
Ready again before another run.

## Evidence checklist

Capture the following in the demo record or incident ticket:

- Initial Spot Job/pod name, generation, node, and checkpoint key.
- Node-termination/drain event and worker SIGTERM logs.
- Higher-generation replacement Job, its On-Demand placement label, and its
  initial resumed progress.
- Final completed job state and append-only attempt history.
- Grafana screenshots or exported values for:
  - `cassian_spot_interruptions`
  - `cassian_recoveries` and `cassian_recovery_successes`
  - `cassian_checkpoint_age_seconds_p95`
  - `cassian_worker_runtime_seconds` by placement
  - `cassian_on_demand_fallbacks`
  - `cassian_estimated_on_demand_baseline_cost` and
    `cassian_estimated_savings`

The demonstration passes only when the checkpoint is resumed by a higher
generation, no duplicate active generation appears, the configured fallback is
On-Demand, and the job completes.

## Recorded demonstration evidence

The original `cassian-demo` demonstration was validated and then decommissioned
on 2026-10-10. The environment was restored and revalidated on 2026-10-11; see
[Delivery validation](history/delivery-validation-2026-10-11.md). Original screenshot evidence is retained in
[`images/demo`](images/demo/):

- `01-cluster-capacity.png`: dedicated Spot and On-Demand nodes.
- `02-spot-job-before-drain.png` through `04-checkpoint-before-drain.png`:
  first-generation Spot execution and its durable checkpoint state.
- `05-drain-spot-node.png`: controlled Spot-node drain.
- `06-fallback-job.png` and `07-fallback-worker.png`: higher generation running
  on On-Demand capacity.
- `08-recovery-api-output.png`: one combined, exact API record showing the
  interrupted Spot attempt and resumed On-Demand attempt.
- `10-grafana-reliability.png` and `11-grafana-recovery.png`: the final
  Prometheus/Grafana dashboards.
