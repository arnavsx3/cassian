# ADR 0005: Prove recovery with scripted failure drills

- Status: Accepted
- Date: 2026-12-11

## Context

Cassian claims that a job survives the loss of its worker with no lost work.
That claim has to hold for every way an attempt can end on EKS: a Spot
instance reclaimed with or without its two-minute notice, a drain, a Pod that
dies without warning, and a controller restart. It also has to produce numbers
that can be compared between runs, not screenshots.

This AWS account has no AWS Fault Injection Service subscription, so FIS
cannot send a real Spot interruption.

## Decision

Recovery is proven by `scripts/drill.py`, which injects a failure into a
running job and writes a report measured from the job record and the S3
checkpoints. The scenarios are:

| Scenario | How the failure is caused |
| --- | --- |
| `node-termination` | The drill terminates the Spot node's EC2 instance with the operator's credentials, with no warning and no drain |
| `spot-drain` | `kubectl drain` of the Spot node |
| `pod-kill` | The worker Pod is force-deleted with no grace period |
| `controller-restart` | The controller Deployment is restarted mid-job |
| `spot-notice` | `amazon-ec2-metadata-mock` serves a two-minute Spot notice to the AWS Node Termination Handler, which must drain the node |
| `chaos` | `scripts/chaos.py` kills workers repeatedly at random moments, mid-chunk |

The AWS Node Termination Handler runs in IMDS mode on the Spot node group, so
a real notice drains the node and the worker stops on SIGTERM. The
`spot-notice` drill points that same handler at the metadata mock only for the
length of the drill.

The drills run from the Jenkins pipeline behind a `RUN_DRILLS` parameter. A
build that also releases waits until Argo CD has rolled out the new image
before the first drill.

## Consequences

- Every recovery claim in the README points to a report with measured times,
  repeated and missing chunks, and a verified checksum or output.
- `node-termination` tests the harshest reclaim: the node disappears with no
  notice, so recovery depends on the controller reading the Pod status. The
  managed node group replaces the instance, as it would after a real reclaim.
- `spot-notice` tests the handler and the worker's SIGTERM path, but the
  notice comes from the mock, not from AWS. EventBridge does not accept
  `aws.ec2` events through `PutEvents`, so the notice cannot be injected there
  either.
- Drills need a live cluster, so they run in planned AWS sessions rather than
  on every build.
