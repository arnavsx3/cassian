# Alert runbooks

Alertmanager sends these alerts to the `cassian-alerts` SNS topic, which emails
the address in the runtime root's `alert_email`. Run the commands below with
`CASSIAN_CONTEXT` set as in [Operations](operations.md#access) and the API port
forward open.

## CassianNoProgress

**Means:** at least one job is `RUNNING` or `RECOVERING`, but the total of
processed records has not moved in 10 minutes.

**Check:** find the job and its current attempt, then look at its Pod.

```bash
curl -fsS http://127.0.0.1:8000/jobs | jq '.[] | select(.status=="RUNNING" or .status=="RECOVERING") | {job_id,status,worker_generation,worker_heartbeat_at,processed_records}'
kubectl --context "$CASSIAN_CONTEXT" -n cassian get pods -l cassian.io/job-id=JOB_ID -o wide
kubectl --context "$CASSIAN_CONTEXT" -n cassian logs -l cassian.io/job-id=JOB_ID --tail=50
```

**Fix:** a hung worker is replaced automatically once its heartbeat is 90 s
old, and a Pod waiting for a node after 10 minutes. If neither happens, the
controller is not reconciling; see CassianControllerDown. A job that cannot
make progress can be stopped with `POST /jobs/JOB_ID/abandon`.

## CassianControllerDown

**Means:** the controller Deployment has had no available replica for 5
minutes. Running workers continue, but nothing is recovered.

**Check:**

```bash
kubectl --context "$CASSIAN_CONTEXT" -n cassian get deploy,pods -l app.kubernetes.io/component=controller
kubectl --context "$CASSIAN_CONTEXT" -n cassian describe pods -l app.kubernetes.io/component=controller
kubectl --context "$CASSIAN_CONTEXT" -n cassian logs deploy/cassian-cassian-controller --tail=100
```

**Fix:** the usual causes are no schedulable On-Demand node, an image that
cannot be pulled, or an IRSA error in the logs (DynamoDB access denied). Fix
the cause; the controller needs no state repair, because it rebuilds its view
from the job records on its first pass.

## CassianJobFailed

**Means:** a job reached `FAILED` because its attempts kept failing and used up
`MAX_WORKER_LAUNCH_ATTEMPTS`. Spot interruptions do not count towards it.

**Check:** read the attempt history for the failure reasons.

```bash
curl -fsS http://127.0.0.1:8000/jobs | jq '.[] | select(.status=="FAILED") | {job_id,failure_reason,attempts:[.attempts[] | {generation,placement,status,failure_reason}]}'
kubectl --context "$CASSIAN_CONTEXT" -n cassian logs job/cassian-worker-JOB_ID-GENERATION
```

**Fix:** failed Kubernetes Jobs are kept, so their logs show the error. A
workload error needs a code or input fix and a new job; a job that failed for
lack of capacity can be resubmitted once capacity is back.

## CassianCheckpointStale

**Means:** the newest checkpoints of active jobs are more than 10 minutes old
(p95), so an interruption now would lose more than 10 minutes of work.

**Check:** compare each active job's `latest_checkpoint_at` with its status,
and check that workers can write to S3.

```bash
curl -fsS http://127.0.0.1:8000/jobs | jq '.[] | select(.status=="RUNNING" or .status=="RECOVERING") | {job_id,latest_checkpoint_at,chunk_size,chunk_delay_seconds}'
kubectl --context "$CASSIAN_CONTEXT" -n cassian logs -l app.kubernetes.io/component=worker --tail=50 | grep -i -E "error|denied"
```

**Fix:** a chunk that takes longer than 10 minutes needs a smaller
`chunk_size` or a shorter `chunk_delay_seconds`. An S3 `AccessDenied` points to
the worker's IRSA role or the bucket policy.
