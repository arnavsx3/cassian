# ADR 0007: Terminate the Spot instance directly instead of using FIS

- Status: Accepted
- Date: 2026-12-12
- Supersedes: the AWS FIS part of [ADR 0005](0005-failure-drills-with-fis.md)

## Context

ADR 0005 chose an AWS FIS experiment to send a real Spot interruption. Creating
the experiment template failed with `SubscriptionRequiredException`: this AWS
account is not subscribed to FIS.

## Decision

The `node-termination` drill terminates the EC2 instance behind the Spot node
that runs the worker, using the operator's credentials, with no warning and no
drain. The FIS template and its IAM role are removed from Terraform.

## Consequences

- The drill tests the harshest form of a Spot reclaim: the node disappears
  without the two-minute notice, so the worker never gets SIGTERM and recovery
  depends on the controller reading the Pod status.
- It does not test the graceful notice path; the `spot-drain` drill covers
  SIGTERM handling.
- The managed node group replaces the terminated instance, as it would after a
  real reclaim.
