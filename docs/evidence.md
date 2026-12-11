# Evidence

What Cassian's current design has shown on real AWS, and the reports behind
each result. Every environment was built by Terraform in account
`161012475209`, `us-east-1`, released through Jenkins and Argo CD, and
destroyed after testing. Tests that use fakes are not evidence for this page.

## Full pipeline and failure drills (2026-12-11)

The runtime root was built by Terraform (32 resources). Monitoring, Argo CD and
the AWS Node Termination Handler were installed with
`deploy/bootstrap-cluster.py`, and Argo CD synced the Application.

Jenkins build [`cassian/main/70`](../reports/ci/2026-12-11-jenkins-build-70.md)
ran with `RELEASE_ENABLED`, `RUN_DRILLS` and `DRILL_SCENARIO=all` on commit
`5dd81a2`. It passed lint, 124 tests, Terraform validation with 8 mocked plan
tests, Helm validation, the image build, a Trivy gate with no findings, the
ECR publish and the release commit `fc8eeb0`. The drill stage waited until
Argo CD had rolled out the new API image, then ran all six drills against it:

| Report | Failure | Detected | Replacement running | Chunks repeated / missing | Result |
| --- | --- | --- | --- | --- | --- |
| [node-termination](../reports/drills/2026-12-11-1022-node-termination.md) | Spot instance terminated, no warning | 26.1 s | 28.0 s | 0 / 0 | PASS |
| [spot-notice](../reports/drills/2026-12-11-1030-spot-notice.md) | Two-minute Spot notice from `amazon-ec2-metadata-mock` | 31.8 s | 33.7 s | 0 / 0 | PASS, handler cordoned the node 3.1 s after the notice; worker stopped on SIGTERM |
| [spot-drain](../reports/drills/2026-12-11-1024-spot-drain.md) | Spot node drained | 23.4 s | 24.9 s | 0 / 0 | PASS |
| [pod-kill](../reports/drills/2026-12-11-1026-pod-kill.md) | Worker Pod force-deleted | 26.0 s | 27.7 s | 0 / 0 | PASS |
| [controller-restart](../reports/drills/2026-12-11-1028-controller-restart.md) | Controller restarted | n/a | n/a | 0 / 0 | PASS, no replacement and no recovery counted |
| [chaos](../reports/drills/2026-12-11-1033-chaos.md) | Three random mid-chunk Pod kills | n/a | 14.5, 22.5, 19.6 s | 0 / 0 | PASS, two Spot generations then On-Demand |

The five single-fault drills processed 50,000,000 records in 100,000-record
chunks and every final checksum was `31973925`, matching a local computation.
The chaos job processed 400,000,000 records in 20,000,000-record chunks and
matched checksum `142663391`.

The same drills were also run from the operator's shell before the build:

- [chaos](../reports/drills/2026-12-11-1006-chaos.md), seed `8`: three
  mid-chunk kills, the second of them a Spot instance termination; no chunk
  missing or repeated, checksum matched.
- [spot-notice](../reports/drills/2026-12-11-1013-spot-notice.md): the handler
  cordoned the node 3.7 s after the notice, and a replacement was running on
  On-Demand 12.8 s after it.

In the `spot-notice` drill the handler reads instance metadata from the mock.
The mock also serves a scheduled maintenance event and an Auto Scaling
`Terminated` lifecycle state, so the drill turns off the handler's
scheduled-event draining while it reads from the mock, and the handler's
settings turn off Auto Scaling lifecycle draining, which managed node groups do
not need.

**Teardown.** Terraform destroyed all 32 runtime resources. At 11:02 UTC a
check found no EKS clusters, EC2 instances, Elastic IPs, NAT gateways, load
balancers, EBS volumes or VPCs tagged `project=cassian`.

## Taxi workload, cost and alerting (2026-12-10)

These runs used the same services and recovery rules. The Node Termination
Handler was not yet installed; it plays no part in a `node-termination` drill,
where the instance disappears with no notice.

**Taxi workload.** Two `node-termination` drills ran on the
`trip_aggregation` workload, 68 files of January 2024 NYC Yellow Taxi trips.
Both recovered on On-Demand with no file missing or repeated, and
`scripts/verify.py` found each output identical to a single pass over the same
files:

| Report | Detected | Replacement running | Result |
| --- | --- | --- | --- |
| [2026-12-10-2223](../reports/drills/2026-12-10-2223-node-termination.md) | 25.7 s | 27.3 s | PASS |
| [2026-12-11-0038](../reports/drills/2026-12-11-0038-node-termination.md) | 35.8 s | 37.8 s | PASS |

**Cost.** The 68-file job cost $0.00586 On-Demand only and $0.00217 on Spot
without interruption, 63% less
([report](../reports/cost/2026-12-10-2234.md)). Interrupted runs saved 8.7%
([report](../reports/cost/2026-12-10-2233.md)) and 5.8%
([report](../reports/cost/2026-12-11-0748.md)); both lost Spot within 30 s,
so most of the work ran on On-Demand.

**Alerting.** With the controller scaled to zero, `CassianControllerDown`
fired after its 5-minute window, and Alertmanager published it to the
`cassian-alerts` SNS topic through its IRSA role. SNS reported one email
notification delivered and none failed
([report](../reports/alerts/2026-12-10-2336-controller-down.md)).

**Teardown.** Terraform destroyed all 32 runtime resources, and a check found
no EKS cluster, EC2 instances, Elastic IPs, NAT gateways, load balancers, EBS
volumes or Cassian VPC. The foundation (job table, checkpoint and data bucket,
ECR images) and the Terraform state bucket are kept between sessions.
