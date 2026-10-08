# ADR 0001: Separate job state from checkpoint payloads

- Status: Accepted
- Date: 2026-10-09

## Context

The prototype serializes the complete job view to filesystem or S3 and uses that
object as both lifecycle state and workload checkpoint. EKS reconciliation needs
queryable, conditionally updated state while workers need durable, potentially
larger checkpoint payloads.

## Decision

DynamoDB is the authoritative job repository. S3 stores only resumable workload
checkpoint payloads. The job record contains metadata and a pointer to the latest
accepted checkpoint. Generation-fenced DynamoDB conditional updates decide which
worker updates are current.

## Consequences

- Reconciliation can query lifecycle state without listing or parsing S3 objects.
- Worker and control-plane permissions can be independently minimized with IRSA.
- Checkpoint uploads and job-state updates form a small publish protocol rather
  than one atomic write; orphaned S3 objects are acceptable and can be expired.
- Existing `CheckpointStore` and `JobRepository` interfaces must be separated.
