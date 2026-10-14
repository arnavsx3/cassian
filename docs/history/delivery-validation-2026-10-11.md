# Jenkins and Argo CD validation — 2026-10-11

The demo was restored in account `161012475209`, region `us-east-1`, with EKS
`cassian-demo` on Kubernetes `1.36`, two On-Demand nodes and one Spot node. The
existing VPC, node/cluster roles, and three workload roles were reused. The
three managed add-ons are at the versions in [AWS demo environment](aws-demo-2026-10-11.md).

Jenkins CI and Argo CD CD replace the previous delivery mechanism. Application
source, workload orchestration, persistence, checkpoint behavior, and the Helm
chart's application permissions were preserved.

The AWS demo was decommissioned again after these checks on 2026-10-11. This
document records historical validation; it does not imply the cluster or app is
currently running. The shutdown record is in [the historical AWS environment](aws-demo-2026-10-11.md).
For the current rebuild procedure, use [Terraform operations](../terraform.md);
see [Terraform validation](../terraform-validation.md) for the October 14 deployment.

## Initial delivery (before consolidation onto main)

- Jenkins build `cassian/main/7` automatically discovered source commit
  `7ab4e3d` after it was pushed to `main` and completed successfully.
- Ruff, all 36 pytest tests, and Helm validation passed. Jenkins also validated
  the declarative pipeline through its live validation endpoint.
- Both images passed Trivy `0.75.0` with the HIGH/CRITICAL, fixable-vulnerability
  gate before ECR publication.
- Jenkins published the tested chart and image digests to `deploy`, revision
  `d8564ba9720233252ea6ada604287f08e0a047ac`.
- Argo CD `v3.5.4` automatically synchronized that revision and reported
  `Synced` and `Healthy`. Jenkins did not deploy Kubernetes resources.
- The monitoring release is `kube-prometheus-stack` `92.3.0`. Prometheus reported
  Cassian's API target `up=1`, and Grafana provisioned all three Cassian dashboards.

## Single-branch delivery

The `deploy` history was merged into `main` in `a04b24b`. Its tested snapshot
was moved to `deploy/release/`; Argo CD now tracks `main` at
`deploy/release/chart`. The remote `deploy` branch was deleted after validation.

- Jenkins `cassian/main/9` verified the merge: Ruff, 40 tests (including four
  temporary-Git promotion tests), Helm validation, both Trivy scans, and ECR
  publication passed.
- Jenkins published release commit `0004e45` directly to `main`, changing only
  the source marker and image digests under `deploy/release/`.
- Jenkins `cassian/main/10` discovered that release commit and succeeded with
  verification and publication skipped. It produced no further release commit.
- Argo CD automatically synchronized `0004e45` and reported `Synced`/`Healthy`.
- The API health check passed, and new On-Demand smoke job `JOB-ED695FB3`
  completed all 100,000 records.
- GitHub's branch listing contained only `main`. The local checkout was updated
  to the release commit without rewriting history.

The promotion tests verify source preservation, the release-only skip check,
normal CI for manual/mixed changes, and rejection of a stale source revision
when `main` has advanced. Normal pushes also reject concurrent non-fast-forward
updates.

## Final validation before shutdown

Jenkins `cassian/main/15` completed successfully for source `4385e04`, with all
44 tests passing and none failed or skipped. It also passed Ruff, Helm
validation, both Trivy scans, and ECR publication, then published release
`8427886` on `main`. Build `16` recognized that release-only snapshot and
succeeded without publishing another release. Argo CD was `Synced`/`Healthy`
at that release, and the final smoke and active-job cancellation checks passed.
The local Jenkins build history is retained after the AWS shutdown.

## Application and durable recovery

The API health endpoint returned `{"status":"ok"}`. On-Demand smoke job
`JOB-3CE7D923` completed 200,000 records using a one-CPU, 1-GiB worker.

Recovery job `JOB-983CA346` processed 20,000,000 records with
`spot_preferred`, one allowed Spot interruption, and the same worker resources:

| Evidence | Result |
| --- | --- |
| Initial attempt | Generation 1 on the `cassian-spot` node group |
| Controlled interruption | Exact Spot node drained after a durable checkpoint; worker received SIGTERM |
| Final generation-1 checkpoint | 10,200,000 records, sequence 102 |
| Replacement | Generation 2 on On-Demand capacity |
| First generation-2 checkpoint | 10,300,000 records, sequence 103; confirms resume from prior progress |
| Completion | 20,000,000 records; interrupted then succeeded attempt history |
| Checksum | `569602157`, equal to an independent full computation from record zero |
| Persistence | DynamoDB completed state and final S3 checkpoint agree |
| Node cleanup | Spot node uncordoned and Ready after the test |

The controlled drain proves graceful interruption and recovery. It does not
simulate an abrupt loss without SIGTERM or claim a real AWS Spot reclamation.

One existing observability nuance was recorded during the overlapping release:
the API returned `recovery_count=2` with `spot_interruption_count=1` and exactly
two attempts. Startup restoration can also increment the recovery counter.
The persisted attempt history and S3 checkpoints are the evidence for the one
Spot-to-On-Demand fallback; no application counter behavior was changed in this
delivery migration. Pricing remains unset, so no savings amount is claimed.
