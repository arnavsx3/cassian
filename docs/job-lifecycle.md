# Job lifecycle and safety invariants

## Submission and placement

Each job uses `spot_preferred` or `on_demand_only`. Spot-preferred work starts
on Spot and falls back to On-Demand after `max_spot_interruptions`. Ordinary
workload failures do not increment that counter. `MAX_WORKER_LAUNCH_ATTEMPTS`
(default 3) bounds the worker launches a job may spend, including the initial
attempt. Spot interruptions do not spend it, because `max_spot_interruptions`
already bounds them before placement moves to On-Demand. Every other attempt
does: workload failures, missing Jobs, stale heartbeats and On-Demand
disruptions. A job can therefore make at most `max_spot_interruptions +
MAX_WORKER_LAUNCH_ATTEMPTS` launches.

The API accepts record/chunk counts, CPU/memory requests, execution policy,
and the Spot interruption limit. Checkpoints are written after every processed
chunk; `chunk_size` controls their frequency. The retired runtime prediction
and hourly checkpoint interval fields do not control execution.

## Implemented states

| Transition | Trigger |
| --- | --- |
| `SUBMITTING -> QUEUED` | Submission is accepted for dispatch |
| `SUBMITTING/QUEUED -> SUBMISSION_FAILED` | Initial dispatch raises an error |
| `QUEUED -> RUNNING` | Worker starts without prior progress |
| `RUNNING/RECOVERING -> INTERRUPTING` | Worker records termination |
| `INTERRUPTING -> RECOVERING` | Controller launches a replacement |
| `QUEUED/RUNNING/RECOVERING -> RECOVERING` | Missing, failed, or stale attempt is replaced |
| `RUNNING/RECOVERING -> COMPLETED` | Final checkpoint and state are persisted |
| `QUEUED/RECOVERING -> FAILED` | Worker launch limit is exhausted |
| Any non-completed state `-> ABANDONED` | Operator abandons the job |

`SUBMISSION_FAILED` records an initial dispatch error; submission returns HTTP
503 and the reconciler does not retry that state. In local mode, startup
restoration returns incomplete records to `QUEUED` or `RECOVERING` because the
embedded worker stopped with the process. Kubernetes mode has no startup
restoration. A replacement that resumes existing progress remains `RECOVERING`
while processing.

`COMPLETED`, `FAILED`, and `ABANDONED` jobs are excluded from automatic recovery.
`POST /jobs/{job_id}/abandon` marks work `ABANDONED`, closes the current attempt
as `cancelled`, and advances its generation. In Kubernetes mode it then deletes
the attempt's Kubernetes Job and its Pod. If the deletion fails, the stale
worker still stops when its next state update is fenced. Completed jobs cannot
be abandoned.

An attempt's status is separate from the job status: `pending`, `running`,
`interrupted`, `succeeded`, `failed`, or `cancelled`. An interrupted or failed
attempt can therefore be followed by a successful replacement without making
the overall job terminal.

## Generations and persistence

The first Kubernetes attempt uses generation one. Every replacement increments
the generation before launch and appends a new attempt record. The embedded
local development worker uses generation zero.

Worker updates first check that the supplied generation matches the stored job.
The repository then saves only if the persisted storage version has not changed.
Together these checks fence stale workers and reject concurrent writes. A
DynamoDB record stores both the active generation and version alongside the job
payload. When another writer changes the record first, the worker re-reads it
and retries the update up to five times. Retrying a chunk rewrites an identical
checkpoint at the same key, so progress is neither lost nor counted twice. A
generation change during the retry still fences the worker.

## Checkpoint contract

A checkpoint contains workload progress, a deterministic checksum, job ID,
generation, sequence, creation time, and schema version. S3 objects are immutable
by generation and sequence. Repeating an identical write is safe; conflicting
content at the same key is rejected. Only a fenced job-state update can publish
that key as the latest accepted checkpoint.

A replacement loads the accepted checkpoint and verifies its job ID and progress
against the job record. If no checkpoint exists, it starts from zero. Completion
is persisted after the final chunk's checkpoint is durable. The standalone worker
responds to SIGTERM by preserving completed chunk progress, recording the
interruption, and exiting non-zero so Kubernetes does not report success.

## Reconciliation

The controller's `KubernetesReconciler` reads persisted jobs and Kubernetes Job
status. It recovers missing/failed Jobs, Jobs that succeeded while the record is
not `COMPLETED`, and running workers with stale heartbeats.
A Job counts as running only when its worker Pod is in the `Running` phase;
a Pod still waiting for a node or pulling its image is pending. Pending Jobs
can wait for capacity without being treated as stale, up to
`WORKER_PENDING_TIMEOUT_SECONDS` (default 600) after launch. After that the
attempt is replaced as a failure. Until a new worker's first heartbeat, the
heartbeat timeout counts from its container start time.
Failure classification reads the failed attempt's Pods. An outside disruption
(a `DisruptionTarget` condition, an eviction or node-shutdown Pod reason, the
worker's SIGTERM exit code 143, or a deleted Pod) records the attempt as
`interrupted`; anything else records it as `failed`. Only a disrupted Spot
attempt counts as a Spot interruption, and an interruption the worker already
recorded after SIGTERM is not counted again.

Recovery records the prior attempt's outcome, chooses the next placement,
increments the generation within the launch limit, and creates the deterministic
replacement Job. When the replaced Job is still pending or running, for example
a hung worker, the reconciler deletes it once the new generation fences it.
Failed Jobs are kept so their Pods and logs can be inspected. A name conflict
is accepted only if the existing Job's Cassian identity labels match. In
Kubernetes mode neither the API nor the controller rewrites job records at
startup. Workers keep running while the controller restarts, so the reconciler
loop recovers each attempt from its Kubernetes Job.

## Core invariants

- At most one generation may update a job.
- Deterministic Job names prevent duplicate Jobs for the same generation.
- Completed, failed, and abandoned jobs are not automatically retried.
- A replacement resumes the latest accepted checkpoint.
- Spot fallback follows the interruption limit and remains visible in attempts.
- A worker interruption cannot silently become success.
- Metrics derive from persisted state and attempt timestamps.
