# Terraform deployment and recovery validation — 2026-10-14

Cassian was rebuilt in AWS account `161012475209`, region `us-east-1`, using
Terraform **1.16.6** and AWS provider **6.68.0**. This is a live validation record,
separate from the earlier manual demonstrations and mocked infrastructure tests.
The environment was subsequently fully decommissioned at the operator's request
on the same day. See [the shutdown record](history/terraform-shutdown-2026-10-14.md)
for the completed destroys and account audit.

## Infrastructure and adoption

- A read-only inventory confirmed EKS, ECR, S3, and DynamoDB were absent, while
  the five historical Cassian IAM roles and their policies remained.
- Terraform adopted 12 existing IAM resources: five roles, four managed-policy
  attachments, and three inline policies. No resource deletion was planned.
- Separate S3 state keys own bootstrap, foundation, and runtime. The private,
  encrypted, versioned state bucket is
  `cassian-terraform-161012475209-us-east-1`, with native S3 locking.
- Foundation created private versioned checkpoint storage, the on-demand job
  table with 35-day PITR/deletion protection, and two immutable-tag ECR repos.
- Runtime created VPC `vpc-0e4903d36a555ac8a`, public worker subnets
  `subnet-0cdbf0ca27244c46c` and `subnet-02f1bfdc33ba60623`, routes, EKS, managed
  capacity/add-ons, CloudWatch logs, and the current OIDC provider.
- Cluster `cassian-demo` uses Kubernetes `1.36`; its nodes reported
  `v1.36.4-eks-3b4a6ca`. Two On-Demand nodes and one Spot node were Ready.
- The public EKS endpoint uses an explicit operator `/32` allowlist; its private
  endpoint is enabled. No NAT gateway, load balancer, or public application
  ingress was provisioned.
- Workload-role trusts now use issuer
  `https://oidc.eks.us-east-1.amazonaws.com/id/A01069B1D5C0F5CFD2079C1AEFBD7B3A`.
  Application service-account subjects and the STS audience remain exact.
- Reviewed post-apply plans returned exit code **0** (no changes) for all three
  roots. Local import mappings were archived after adoption so they do not
  interfere with a future fresh runtime apply.

The first runtime apply outlasted the short-lived credentials exported at its
start. Terraform saved `errored.tfstate`; after the apply exited, its stale lock
was released, the recovered state was pushed without bypassing serial/lineage
checks, and the already ACTIVE cluster was verified and untainted. A new plan
contained no deletions and completed provisioning. The wrapper now uses a
refreshable CLI credential process rather than fixed environment credentials.
The recovery procedure and a regression test are included in the repository.

## Delivery and observability

Jenkins `cassian/main/22` verified source
`a8c31dd81bae59b5a889a03566dcc67aeb61df66` and succeeded:

- Ruff and **63 pytest tests** passed.
- Terraform formatting, clean backend-free validation, and **7 mocked plan
  tests** passed across the three roots. These tests made no AWS changes.
- Helm validation passed with the Terraform-generated environment overlay.
- Both images passed Trivy **0.75.0** at the existing HIGH/CRITICAL,
  fixable-vulnerability gate and were pushed to ECR.
- Release snapshot `ee378b4534b4d73e17b405d66d245b3ed3e995ae` was published on
  `main`. Argo CD automatically synchronized it and reported Synced/Healthy.
- Jenkins build **23** recognized that snapshot-only commit and succeeded with
  verification/publication skipped, producing no release loop.

The API image digest was
`sha256:cc58962eca29ebdbdfd628b75fb81d64686b699a3cc17ef0cc29d0f05d1e3392`;
the worker digest was
`sha256:500b9c1d56b24f8276f3ae5e018e97f7c4b766487cf32c838e79a7bf74333d8f`.
Both existing source tags were subsequently pulled by digest, checked against
source-revision labels, and reused by the publishing helper without an overwrite.

A local Docker bridge connection could fetch headers but timed out transferring
Python package bodies; the same exact wheel transferred successfully with host
networking. The local agent now explicitly selects host networking for image
builds. Other agents keep Docker's default unless configured. The subsequent
Jenkins build completed both image builds and scans successfully.

Monitoring (`kube-prometheus-stack` **92.3.0**) and Argo CD **v3.5.4** were
installed using the configured environment contract. Grafana returned healthy
and provisioned all three Cassian dashboards. Prometheus reported the Cassian
API target **up=1**. The API health endpoint returned `{"status":"ok"}`.
A stale local Prometheus port-forward stream was restarted; its server remained
Ready and the fresh connection confirmed target health.

## Completed workload and checkpoint handoff

On-Demand smoke job `JOB-83EFCCE0` completed **200,000 records**.
Recovery job `JOB-2220479A` requested **100,000,000 synthetic records**,
100,000-record chunks, one vCPU, one GiB, `spot_preferred`, and one allowed
Spot interruption.

| Evidence | Result |
| --- | --- |
| Initial placement | Generation 1 on the Cassian Spot managed node group |
| Interruption | Controlled drain of `ip-10-42-1-217.ec2.internal` after a durable checkpoint |
| Last accepted Spot checkpoint | Sequence 88, 8,800,000 records |
| First generation-2 checkpoint | Sequence 89, 8,900,000 records on On-Demand |
| Terminal result | COMPLETED, 100,000,000 records, generation 2 |
| Attempt history | Generation 1 interrupted by SIGTERM; generation 2 succeeded |
| Counters | One Spot interruption and one recovery |
| Final checksum | `602890498` |
| Independent verification | Direct computation from record zero matched the API, DynamoDB record, and final S3 checkpoint |
| Cleanup | Spot node uncordoned and all three nodes Ready |

The consecutive sequences and exact 100,000-record increment verify checkpoint
continuity across generations. Final checkpoint sequence is 1000. Evidence JSON
and operator logs are retained locally under
`.cassian-local/terraform-validation/`; these working artifacts are ignored by
Git. The AWS stores were later deleted during full shutdown; the final job
records and checkpoints were saved locally before deletion.
The original October 10 screenshots are preserved separately.

This was a controlled graceful drain, not an actual AWS Spot reclamation or an
abrupt-loss test. Full runtime, foundation, and backend destruction was later
executed and verified in [the shutdown record](history/terraform-shutdown-2026-10-14.md).
A rebuild after that destruction has not been tested. Separate operating
procedures are in [Terraform operations](terraform.md).
Pricing remains unset, so no cost-savings figure is claimed.
