# Job lifecycle and safety invariants

## Submission model

Each job has an execution policy:

| Policy | Initial placement | Fallback behavior |
| --- | --- | --- |
| `spot_preferred` | Spot | On-Demand after the configured Spot interruption limit |
| `on_demand_only` | On-Demand | Remains On-Demand |

The fallback threshold counts confirmed Spot interruptions, not ordinary workload
failures. Workload failures follow a separate bounded retry policy.

## States

The target lifecycle is:

```text
SUBMITTED -> SCHEDULED -> RUNNING -> SUCCEEDED
                 |           |
                 |           +-> INTERRUPTED -> RECOVERING -> SCHEDULED
                 |           +-> FAILED ------> RETRYING ---> SCHEDULED
                 |
                 +-----------------------------> FAILED
```

Cancellation may move any non-terminal state to `CANCELLED`. `SUCCEEDED`,
`FAILED`, and `CANCELLED` are terminal.

An interrupted attempt is not a failed job. The job becomes terminal only after
successful completion, explicit cancellation, or exhaustion of its retry policy.

## Generations and attempts

Generation starts at one and increases before every replacement attempt. A
generation identifies the only attempt allowed to mutate current job progress.
The attempt history remains append-only for recovery and cost analysis.

The following conditional check protects every worker-originated state update:

```text
stored active_generation == worker generation
```

This prevents a delayed pod from overwriting progress or completion recorded by a
replacement.

## Checkpoint contract

A checkpoint contains workload progress, a deterministic integrity value, job ID,
generation, sequence, creation time, and schema version. Writing a checkpoint is
safe to retry. Publishing it as the latest checkpoint requires a generation-fenced
DynamoDB update.

A replacement worker resumes the latest accepted checkpoint. If none exists, it
starts from zero. Completion is reported only after the final workload result is
durable.

## Reconciliation

The reconciler continuously compares DynamoDB state with Kubernetes Job state.
For each non-terminal job it:

1. verifies whether the active Kubernetes Job exists and is progressing;
2. classifies a missing, terminated, or timed-out attempt;
3. records the attempt outcome exactly once;
4. chooses Spot or On-Demand from policy and interruption count;
5. increments the generation with a conditional update; and
6. creates the deterministically named replacement Job.

Repeated reconciliation is safe. A deterministic Job name plus DynamoDB
conditional writes prevents duplicate active attempts.

## Core invariants

- At most one generation may update a job.
- At most one Kubernetes Job is active for a job generation.
- Terminal jobs are never retried automatically.
- Checkpoint progress never moves backward.
- Spot fallback is deterministic and visible in job history.
- A worker interruption cannot silently become success.
- Metrics are derived from persisted transitions, so restarts do not erase proof.
