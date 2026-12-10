# Evidence

What has been tested on real AWS, when, and what it showed. Every environment
below was destroyed after testing. Tests that use fakes are not evidence for
this page.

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

## 2026-12: Fixes not yet tested on AWS

A code review in December found recovery gaps in paths the drain tests did not
exercise: a controller restart, a node lost without a graceful drain, a Pod that
could not be scheduled, and a hung worker. The fixes pass CI (Jenkins build
`cassian/main/32`) but have not yet run on a real cluster. Phase 1 of the
[revamp plan](cassian-revamp.md) covers that.
