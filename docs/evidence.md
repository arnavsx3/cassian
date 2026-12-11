# Evidence

What has been tested on real AWS, when, and what it showed. Every environment
below was destroyed after testing. Tests that use fakes are not evidence for
this page.

## 2026-12-11: expanded Jenkins drills and teardown

Session from 08:26 to 11:02 UTC. The runtime was already up at the start of
this session. Jenkins build [`cassian/main/70`](../reports/ci/2026-12-11-jenkins-build-70.md)
ran with `RELEASE_ENABLED=true`, `RUN_DRILLS=true` and `DRILL_SCENARIO=all`.
It built and released source commit `5dd81a2` (on top of code commit
`522db47`), waited for Argo CD to deploy the image, then passed every drill.
Lint, all 124 tests, Terraform and Helm validation, image scans and publication
also passed. The six drill reports are linked from the CI report.

**Shell drills.** Before Jenkins, the updated chaos drill passed with seed `8`:
400,000,000 records in 20,000,000-record chunks, three mid-chunk kills, no
missing or repeated chunks and a matching checksum
([report](../reports/drills/2026-12-11-1006-chaos.md)). The one-off
`spot-notice` drill also passed, including the handler drain and worker SIGTERM
check ([report](../reports/drills/2026-12-11-1013-spot-notice.md)).

**Build indexing.** Jenkins branch indexing had already started build 69 on
code commit `522db47` before it could be canceled. It completed successfully,
released the commit and skipped drills because `RUN_DRILLS` was false. Build
70 was the requested parameterized run. A later default indexing build 74
started after the documentation push and was aborted during Terraform
validation, before release.

**Problems found and fixes.** The slow EKS API link caused Kubernetes
client-side validation and Helm OpenAPI downloads to time out; cluster applies
use `kubectl apply --server-side` and Helm uses
`--disable-openapi-validation --wait=legacy`. The metadata mock's Spot-only
mode crashed the Node Termination Handler, so the drill uses the mock's full
metadata mode and points the real handler at it. In full mode the mock
also serves a scheduled maintenance event and an Auto Scaling `Terminated`
lifecycle state, and the handler drained the node on those before the Spot
notice arrived. The drill now turns off the handler's scheduled-event draining
while it reads from the mock, and the handler's settings turn off Auto Scaling
lifecycle draining, which managed node groups do not need. The first chaos job had finished in 16 seconds before its
first kill, so the job defaults were increased and late faults are dropped;
the updated shell and Jenkins runs passed.

**Teardown.** Terraform destroyed all 32 runtime resources. At 11:02 UTC, the
audit found no EKS clusters, non-terminated EC2 instances, Elastic IPs, NAT
gateways, ELBv2 or classic load balancers, EBS volumes or VPCs tagged
`project=cassian`. The foundation and Terraform state bucket remain.

## 2026-12-10 to 11: Drills from Jenkins, email alert, second cost run

Session from 23:04 to 00:59 UTC. The runtime was rebuilt from Terraform
(32 resources), then monitoring, Argo CD and the Application were installed and
Argo CD synced release `0c93ca8`.

**Full pipeline.** Jenkins build `cassian/main/53` ran every stage on commit
`c081991`: lint, 117 tests, Terraform validation with 8 mocked plan tests, Helm
validation, image build, a Trivy gate with no findings, ECR publish and the
release commit `1a2cd1e`. The drill stage then waited until Argo CD had rolled
out the new API digest and ran the suite against it
([build report](../reports/ci/2026-12-10-jenkins-build-53.md)). Build 54
recognised the release commit and skipped CI.

| Build | Report | Failure | Detected | Replacement running | Chunks repeated / missing | Result |
| --- | --- | --- | --- | --- | --- | --- |
| 52 | [node-termination](../reports/drills/2026-12-10-2344-node-termination.md) | Spot instance terminated, no warning | 24.4 s | 27.9 s | 0 / 0 | PASS |
| 52 | [spot-drain](../reports/drills/2026-12-10-2346-spot-drain.md) | Spot node drained | 33.6 s | 35.2 s | 0 / 0 | PASS |
| 52 | [pod-kill](../reports/drills/2026-12-10-2348-pod-kill.md) | Worker Pod force-deleted | 11.9 s | 13.5 s | 0 / 0 | PASS |
| 52 | [controller-restart](../reports/drills/2026-12-10-2350-controller-restart.md) | Controller restarted | n/a | n/a | 0 / 0 | PASS, no replacement |
| 53 | [node-termination](../reports/drills/2026-12-10-2359-node-termination.md) | Spot instance terminated, no warning | 36.4 s | 38.5 s | 0 / 0 | PASS |
| 53 | [spot-drain](../reports/drills/2026-12-11-0002-spot-drain.md) | Spot node drained | 15.2 s | 16.9 s | 0 / 0 | PASS |
| 53 | [pod-kill](../reports/drills/2026-12-11-0004-pod-kill.md) | Worker Pod force-deleted | 29.8 s | 32.6 s | 0 / 0 | PASS |
| 53 | [controller-restart](../reports/drills/2026-12-11-0006-controller-restart.md) | Controller restarted | n/a | n/a | 0 / 0 | PASS, no replacement |
| shell | [node-termination, taxi data](../reports/drills/2026-12-11-0038-node-termination.md) | Spot instance terminated, no warning | 35.8 s | 37.8 s | 0 / 0 | PASS, output matches a single pass |

Build 52 ran only the drill stage, because the head of `main` was a Jenkins
release commit. The checksum drills used 50,000,000 records in 100,000-record
chunks; every final checksum was `31973925`, matching a local computation.

**Cost.** The taxi drill's job, `JOB-8A63E58B`, lost Spot after 19.7 s of
Spot runtime and cost $0.00553 against $0.00586 On-Demand only, a 5.8% saving
([report](../reports/cost/2026-12-11-0748.md)).

**Alerts.** With the SNS subscription confirmed, `CassianControllerDown` fired
at 23:41:43 and SNS reported one email notification delivered and none failed
([report](../reports/alerts/2026-12-10-2336-controller-down.md)).

**Problems found during the session.**

- The first runtime apply failed with `EntityAlreadyExists` for
  `CassianApiRole`. The role's creation time matched the other roles from the
  same apply, so the create succeeded in AWS but never reached the state. It
  was imported with an `import` block, the apply finished, and a fresh plan
  showed no changes.
- The Jenkins drill stage was skipped whenever the head of `main` was a
  Jenkins release commit; requested drills now always run (`8ed381a`).
- In a build that also releases, the drills could start before Argo CD had
  deployed the new images; they now wait for the new digest (`c081991`).

**Limits.** Both interrupted taxi runs lost Spot within 30 s, so a mid-job
interruption has not been priced. Cost Explorer cannot report the session's
cost because the `project` tag is not activated as a cost allocation tag.

**Teardown.** The runtime root was destroyed at the end of the session
(32 resources). A check afterwards found no EKS cluster, EC2 instances, Elastic
IPs, NAT gateways, load balancers, EBS volumes or Cassian VPC in `us-east-1`.
The foundation and the state bucket were kept.

## 2026-12-10: Drill suite, taxi workload, cost and alerts

The environment was rebuilt from Terraform (bootstrap 5, foundation 8 and
runtime 33 resources, then a no-change plan), released by Jenkins build
`cassian/main/42` (release commit `3017a10`) and synced by Argo CD. All drills
ran from `scripts/drill.py` against that release.

| Report | Failure | Detected | Replacement running | Chunks repeated / missing | Result |
| --- | --- | --- | --- | --- | --- |
| [node-termination](../reports/drills/2026-12-10-2202-node-termination.md) | Spot instance terminated, no warning | 22.8 s | 26.3 s | 0 / 0 | PASS, checksum `602890498` |
| [spot-drain](../reports/drills/2026-12-10-2208-spot-drain.md) | Spot node drained | 24.7 s | 26.7 s | 0 / 0 | PASS |
| [pod-kill](../reports/drills/2026-12-10-2211-pod-kill.md) | Worker Pod force-deleted | 18.7 s | 20.4 s | 0 / 0 | PASS |
| [controller-restart](../reports/drills/2026-12-10-2214-controller-restart.md) | Controller restarted | n/a | n/a | 0 / 0 | PASS, no replacement, no recovery counted |
| [node-termination, taxi data](../reports/drills/2026-12-10-2223-node-termination.md) | Spot instance terminated, no warning | 25.7 s | 27.3 s | 0 / 0 | PASS, output matches a single pass |

The checksum drills used 100,000,000 records in 100,000-record chunks; the taxi
drill used 68 files holding 2,964,624 January 2024 trips. Every interrupted job
moved to On-Demand after its one allowed Spot interruption.

**Cost.** The same 68-file job cost $0.00586 On-Demand only, $0.00217 on Spot
without interruption (63% less, [report](../reports/cost/2026-12-10-2234.md)),
and $0.00536 when Spot was lost 22 s in (8.7% less,
[report](../reports/cost/2026-12-10-2233.md)).

**Alerts.** With the controller scaled to zero, `CassianControllerDown` fired
and Alertmanager published it to SNS with no failures
([report](../reports/alerts/2026-12-10-controller-down.md)).

**Problems found during the session.**

- AWS FIS needs a subscription the account does not have, so the Spot
  interruption drill terminates the instance directly
  ([ADR 0007](decisions/0007-instance-termination-instead-of-fis.md)).
- Jenkins build 41 failed the Trivy gate on new Debian, certifi and oauthlib
  advisories; the images now apply security updates at build time.
- Alertmanager did not start because the chart's default routes referred to a
  receiver the config replaced.
- The drill's port forward to the API dropped during a node drain; the drill
  now restarts it.

**Limits.** The drills ran from the operator's shell, not from the Jenkins
`RUN_DRILLS` stage. The alert email was not delivered because the SNS
subscription had not been confirmed.

**Teardown.** The runtime root was destroyed the same evening (32 resources).
A check afterwards found no EKS cluster, running instances, Elastic IPs, NAT
gateways, load balancers or cluster volumes. The foundation (job table,
checkpoint and data bucket, ECR images) and the state bucket were kept for the
next session.

## 2026-10-14: Terraform rebuild and Spot recovery

The whole environment was built from Terraform in account `161012475209`,
`us-east-1`, then released through Jenkins and Argo CD.

**Infrastructure.** Terraform 1.16.6 built all three roots. EKS `cassian-demo`
ran Kubernetes 1.36 with two On-Demand nodes and one Spot node. After apply,
`terraform plan` showed no changes in all three roots.

**Delivery.** Jenkins build `cassian/main/22` passed lint, 63 tests, 7 mocked
Terraform plan tests and Helm validation. Both images passed the Trivy gate and
were pushed to ECR. Jenkins published release `ee378b4`, Argo CD synced it and
reported `Synced`/`Healthy`, and build 23 recognised the release commit and
skipped, so there was no release loop. Prometheus reported the API target up
and Grafana loaded all dashboards.

**Recovery.** Job `JOB-2220479A`: 100,000,000 records in 100,000-record
chunks, `spot_preferred`, one Spot interruption allowed.

| Step | Result |
| --- | --- |
| Start | Generation 1 on the Spot node |
| Interruption | `kubectl drain` of the Spot node after a checkpoint |
| Last Spot checkpoint | Sequence 88, 8,800,000 records |
| First replacement checkpoint | Sequence 89, 8,900,000 records, generation 2 on On-Demand |
| Result | `COMPLETED`, 100,000,000 records, final checkpoint sequence 1000 |
| Counters | 1 Spot interruption, 1 recovery |
| Checksum | `602890498`, matching a direct computation from record zero, the DynamoDB record and the final S3 checkpoint |

Consecutive checkpoint sequences across the hand-over show that no chunk was
lost or repeated.

**Limits of this test.** It was a graceful drain, not a real Spot reclaim or
an abrupt node loss. No cost was measured.

**Teardown.** The same day, all 41 Terraform-managed resources were destroyed:
28 in the runtime, 8 in the foundation and 5 in the bootstrap. An audit of all
17 enabled regions found no EKS, EC2, EBS, ECR, DynamoDB, S3, load balancer or
log group resources left; only the free default VPC and an old OIDC identity
remained.

## 2026-10-11: Jenkins and Argo CD

On a manually built cluster, Jenkins built, scanned and published the images,
and Argo CD synced the release from `main`. A release commit made by Jenkins
was recognised and skipped. An On-Demand smoke job completed 100,000 records.
The environment was then torn down.

## 2026-10-10: First recovery demonstration

The first drain test, on a manually built cluster. A long job started on Spot
and had written 1,561 checkpoints (78,050,000 records) when the Spot node was
drained. Generation 2 resumed on On-Demand from the last checkpoint. The screenshots are in
[`images/demo/`](images/demo/) and shown in the [README](../README.md).
