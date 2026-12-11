# Architecture

Cassian runs long batch jobs on EC2 Spot capacity without losing work. It
starts each job on Spot, checkpoints progress after every chunk, and when a
Spot node is taken away it relaunches the job from its last checkpoint. After
a configured number of Spot interruptions, the next attempt runs on
On-Demand capacity.

## Components

| Component | Runs as | Responsibility |
| --- | --- | --- |
| API | FastAPI Deployment | Accepts jobs, creates the job record, launches the first worker, reports status and Prometheus metrics |
| Controller | Single-replica Deployment | Watches each job's Kubernetes Job and Pods, and replaces attempts that failed, were disrupted, hung or never started |
| Worker | One Kubernetes Job per attempt | Processes chunks, writes a checkpoint after each one, heartbeats, and stops cleanly on SIGTERM |
| DynamoDB | `cassian-jobs` table | The authoritative job record: status, active generation, attempt history, counters, latest checkpoint key |
| S3 | Checkpoint bucket | Immutable checkpoint objects, one per generation and sequence |
| Node Termination Handler | DaemonSet on the Spot node group, IMDS mode | Watches instance metadata for the two-minute Spot notice and drains the node, so the worker gets SIGTERM |

The API and controller share one image, which includes the Kubernetes client.
The worker image does not; workers only talk to DynamoDB and S3.

Exactly one controller runs at a time. The chart rejects more than one replica
and rolls the controller out with `Recreate`
([ADR 0004](decisions/0004-single-active-controller.md)).

## Workloads

| Workload | Chunk | Output |
| --- | --- | --- |
| `checksum` | A range of numbered records | A running checksum |
| `trip_aggregation` | One gzip CSV file of NYC taxi trips from `cassian/input/<dataset>/` | Hourly trip counts and fare totals in `cassian/output/<job>/` |

For `trip_aggregation`, each chunk's summary is written to a key named after the
job and chunk index, so repeating a chunk overwrites the same object with the
same bytes. After the last chunk the worker merges the parts into
`result.json` and a manifest ([ADR 0006](decisions/0006-trip-aggregation-workload.md)).

## Placement

A job uses one of two policies:

| Policy | Behaviour |
| --- | --- |
| `spot_preferred` | Runs on Spot until `max_spot_interruptions` is reached, then on On-Demand |
| `on_demand_only` | Runs every attempt on On-Demand |

Placement uses node selectors and a taint. Spot workers carry a toleration for
`cassian.io/spot=true:NoSchedule` and select `cassian.io/capacity=spot`;
On-Demand workers select `cassian.io/capacity=on-demand`. The API, controller,
Prometheus and Grafana run on On-Demand nodes.

## Generations and fencing

Every attempt has a generation number. The first attempt is generation 1, and
each replacement increments it before the new Kubernetes Job is created. The
Job name contains the job ID and generation, so creating the same attempt twice
is idempotent.

Two checks protect the job record:

- **Generation fencing.** A worker's update is accepted only if its generation
  is the job's active generation. A worker that has been replaced cannot change
  the job, even if it is still running.
- **Versioned writes.** DynamoDB writes are conditional on the record's version,
  so a writer that read stale state is rejected. A worker that loses this race
  re-reads the record and retries, up to five times.

## Checkpoints

A checkpoint holds the job ID, generation, sequence number, records processed
and a running checksum. Its S3 key is derived from the generation and sequence,
and the object is written with `If-None-Match: *`, so it can never be
overwritten with different content. Writing an identical checkpoint again is
accepted, which makes retries safe.

The worker writes the checkpoint to S3 first and then records its key in
DynamoDB. A replacement loads the checkpoint named in the job record, checks it
against the record, and continues from there.

On SIGTERM the worker finishes its current chunk, records the interruption, and
exits with code 143 so Kubernetes marks the attempt as failed rather than
complete.

## Job lifecycle

| Transition | Trigger |
| --- | --- |
| `SUBMITTING -> QUEUED` | Submission accepted |
| `SUBMITTING/QUEUED -> SUBMISSION_FAILED` | The first Kubernetes Job could not be created; the API returns 503 |
| `QUEUED -> RUNNING` | The worker starts with no prior progress |
| `RUNNING/RECOVERING -> INTERRUPTING` | The worker or controller records an interruption |
| Any active state `-> RECOVERING` | The controller launches a replacement |
| `RUNNING/RECOVERING -> COMPLETED` | The final checkpoint and record are written |
| `RECOVERING -> FAILED` | The launch budget is spent |
| Any state except `COMPLETED` `-> ABANDONED` | An operator calls `POST /jobs/{id}/abandon` |

Each attempt also has its own status: `pending`, `running`, `interrupted`,
`succeeded`, `failed` or `cancelled`.

## Recovery

The controller lists the job records every 30 seconds and inspects the
Kubernetes Job and Pods of each active attempt.

| What the controller sees | Action |
| --- | --- |
| The Job is missing | Replace the attempt as failed |
| The Job failed and its Pod was disrupted | Replace the attempt as interrupted |
| The Job failed for any other reason | Replace the attempt as failed |
| The Job succeeded but the record is not `COMPLETED` | Replace the attempt as failed |
| The Pod is running but has not heartbeated for 90 s | Replace the attempt and delete the old Job |
| The Pod has not started running 600 s after launch | Replace the attempt and delete the old Job; a Spot job moves to On-Demand |
| The job has no attempt 90 s after it was created | Launch its first worker |

A Spot reclaim normally reaches the worker as SIGTERM: the AWS Node
Termination Handler sees the two-minute notice in the instance metadata and
drains the node, and the worker records the interruption after its current
chunk. When there is no notice, the controller detects the loss from the Pod.

A Pod counts as **disrupted** when it has a `DisruptionTarget` condition, a Pod
reason such as `Evicted` or `NodeShutdown`, the worker's exit code 143, or when
it was deleted. A disrupted Spot attempt increases the job's Spot interruption
count, whether or not the worker managed to record the SIGTERM itself. An
interruption seen by both the worker and the controller is counted once.

The **launch budget** (`MAX_WORKER_LAUNCH_ATTEMPTS`, default 3) limits attempts
that end in failure, including On-Demand disruptions. Spot interruptions do not
spend it, because `max_spot_interruptions` already limits them. A job therefore
makes at most `max_spot_interruptions + MAX_WORKER_LAUNCH_ATTEMPTS` launches.

The controller changes nothing at startup. Workers keep running while it
restarts, and its next pass picks up from the job records.

## Observability

The API serves Prometheus metrics at `/system/metrics`. Metrics are aggregated
across all jobs and never labelled by job ID. Each scrape scans the job table;
scrapes within `METRICS_CACHE_SECONDS` (default 15) reuse the last scan.

| Metric | Meaning |
| --- | --- |
| `cassian_jobs_by_status` | Jobs in each lifecycle status |
| `cassian_processed_records`, `cassian_checkpoints` | Work done and checkpoints written |
| `cassian_spot_interruptions`, `cassian_recoveries`, `cassian_recovery_successes` | Interruptions, replacements, and completed jobs that needed one |
| `cassian_on_demand_fallbacks` | On-Demand attempts that followed a Spot interruption |
| `cassian_worker_runtime_seconds{placement}` | Measured worker runtime on Spot and On-Demand |
| `cassian_checkpoint_age_seconds_p95` | How stale the newest checkpoints of active jobs are |
| `cassian_completed_job_duration_seconds{quantile}` | p50 and p95 completed-job duration |

Grafana loads three dashboards from the chart: Reliability, Recovery and
Capacity. Four Prometheus alerts (no progress, controller down, job failed,
stale checkpoints) go through Alertmanager to an SNS topic that emails the
operator; each has a page in [the runbooks](runbooks.md).

## Security

- Each Pod uses its own IRSA role. The worker can read and write job records
  and checkpoints; the API and controller can read checkpoints but not write
  them. No AWS keys exist in the repository, images or Helm values.
- The API and controller can create, read and delete Jobs in the `cassian`
  namespace. Only the controller can read Pods. The worker has no Kubernetes
  API access and does not mount a service-account token.
- All containers run as non-root with a read-only root filesystem, no
  privilege escalation and all capabilities dropped.
- The EKS public endpoint accepts only the operator's CIDRs. There is no public
  ingress or load balancer; access is through port forwards.

## Delivery

Terraform provisions AWS in three roots with separate state: `bootstrap` (the
state bucket), `foundation` (DynamoDB, S3, ECR) and `runtime` (VPC, EKS, node
groups, IAM) ([ADR 0003](decisions/0003-terraform-ownership-and-state.md)).

Jenkins runs lint, tests, Terraform validation and Helm validation, then builds
both images, scans them with Trivy, pushes them to ECR, and commits the tested
chart and image digests to `deploy/release/` on `main`. Argo CD watches that
path and syncs it to the cluster. See [Operations](operations.md).
