# ADR 0004: Run a single active controller

- Status: Accepted
- Date: 2026-12-10

## Context

The production values ran two controller replicas and the controller has no
leader election. Optimistic versioning stops two reconcilers from overwriting
each other's writes, but both can still pass `begin_recovery` for the same
attempt. When that happens the recovery count rises twice, the generation
advances twice, and one launch attempt is wasted on a replacement that is
fenced before it starts.

The controller is not on the request path. If its Pod is lost, running
workers continue, and Kubernetes restarts the controller, which resumes from
the persisted job state.

## Decision

Run at most one controller. The chart schema limits `controller.replicaCount`
to 0 or 1, and the controller Deployment uses the `Recreate` strategy so a
rollout stops the old Pod before starting the new one.

A Kubernetes Lease-based leader election was the alternative. It allows a warm
standby, but adds a coordination path and Lease RBAC to gain a faster failover
that recovery does not need.

## Consequences

- Recovery decisions for an attempt are made by one process.
- While the controller restarts, recoveries wait. Workers keep running and
  checkpointing in the meantime.
- Running more than one controller later requires leader election and a new
  ADR that supersedes this one.
