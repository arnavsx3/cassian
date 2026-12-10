# ADR 0005: Prove recovery with scripted drills and AWS FIS

- Status: Superseded in part by [ADR 0007](0007-instance-termination-instead-of-fis.md)
- Date: 2026-12-12

## Context

Cassian's recovery had been shown once with a manual `kubectl drain`. A drain
is graceful: the worker always gets SIGTERM. It does not show what happens when
AWS reclaims a Spot instance, or when a Pod dies without warning, and a manual
run produces screenshots rather than numbers that can be compared between
runs.

## Decision

Recovery is proven by `scripts/drill.py`, which injects one failure per run and
writes a report measured from the job record and the S3 checkpoints. Four
scenarios cover the different ways an attempt can end: a real Spot
interruption sent by AWS FIS, a drain, a force-deleted Pod, and a controller
restart.

The FIS experiment template is managed by the runtime Terraform root. It
targets only instances tagged `cassian-drill=target`, and its IAM role can send
Spot interruptions only to such instances. The drill tags the instance that
runs its worker just before starting the experiment, so it never interrupts a
node it did not choose.

The drills run from the existing Jenkins pipeline behind a `RUN_DRILLS`
parameter rather than from a second Jenkins job, so no extra job configuration
is needed.

## Consequences

- Every recovery claim in the README points to a report with measured times,
  repeated and missing chunks, and a verified checksum.
- A FIS experiment is billed per minute, and drills need a live cluster, so
  they run in planned AWS sessions rather than on every build.
- The FIS template exists only while the runtime root exists.
