# Migration plan

The migration is incremental: every phase ends with a green test suite and a
deployable or locally runnable system. Old paths are removed only after their
replacement is tested.

## Phase 0 — lock the contract

- Define the target architecture, lifecycle, execution policies, and safety
  invariants.
- Keep the existing recovery and generation-fencing tests as regression coverage.
- Clearly distinguish current prototype behavior from target behavior.

Exit condition: the repository has one unambiguous product story and an ordered
delivery plan.

## Phase 1 — separate job state from checkpoints

Status: complete. The execution policy, explicit attempt history, versioned job
repository boundary, DynamoDB adapter, immutable checkpoint model, and
S3/filesystem checkpoint adapters are implemented.

- Introduce `ExecutionPolicy`, placement, attempt, and checkpoint metadata domain
  types.
- Replace the repository's dependency on `CheckpointStore` with a dedicated job
  repository port.
- Add in-memory/file test adapters and a DynamoDB implementation with conditional
  generation updates.
- Redesign S3 storage to save checkpoint payloads only.

Exit condition: job lifecycle state is persisted independently of checkpoint
payloads and stale-worker writes are rejected by repository tests.

## Phase 2 — make the worker container-native

Status: in progress. Separate API and worker Dockerfiles plus cooperative SIGTERM
handling are implemented. Standalone workers now bootstrap without SQS or the API
runtime, and embedded execution is opt-in. Removing EC2 bootstrap and production
filesystem state remains.

- Give API and worker separate Dockerfiles and entrypoints.
- Replace EC2 metadata interruption polling with SIGTERM handling.
- Resume the latest accepted S3 checkpoint and publish periodic checkpoints.
- Remove production filesystem state and embedded workers.

Exit condition: a local worker can be terminated, restarted with a higher
generation, and complete from its checkpoint.

## Phase 3 — add Kubernetes orchestration

Status: in progress. Deterministic worker Job manifests and an idempotent,
identity-validating Kubernetes Job launcher are implemented and covered by unit
tests. Kubernetes execution mode now uses operational placement and records the
Kubernetes Job identity. The controller reconciles missing, failed, and stale
Kubernetes attempts, with deterministic Spot-to-On-Demand fallback.

- Implement a Kubernetes Job adapter behind the worker-dispatch port.
- Add deterministic Job manifests for Spot and On-Demand placement.
- Implement idempotent reconciliation against DynamoDB and Kubernetes state.
- Add integration tests for missing pods, failed pods, duplicate reconciliation,
  and Spot-to-On-Demand fallback.

Exit condition: a local Kubernetes cluster demonstrates termination and recovery.

## Phase 4 — package the platform

Status: in progress. The chart packages separate API and reconciler deployments
with IRSA-ready service accounts and namespace-scoped Job RBAC. Worker
placement configuration is passed to the deterministic Job builder through
values. The API exposes low-cardinality Prometheus state metrics and supports
annotation-based Prometheus discovery. Demo and production value overlays,
optional Prometheus Operator discovery, provisioned Grafana dashboards, and
monitoring setup documentation are included.

- Create a Helm chart for the API, reconciler, service accounts, RBAC, Jobs,
  Prometheus scrape configuration, and Grafana dashboards.
- Add values schemas and separate local/demo values.
- Install the monitoring stack as a documented companion release; rely on EKS
  managed node groups for Spot-interruption handling rather than adding AWS Node
  Termination Handler.

Exit condition: one documented Helm flow installs Cassian into an existing EKS
cluster.

## Phase 5 — provision AWS and delivery automation

Status: in progress. Jenkins pipeline definitions replace GitHub Actions for
verification, Trivy scanning, and ECR publishing; Argo CD deploys the chart and
image digests from the Git release branch. Live delivery validation requires
configured Jenkins and Argo CD instances. Cloud resources and IAM trust
relationships remain environment-owned prerequisites.
The EKS demo cluster and its Spot/On-Demand managed node groups were
decommissioned after validation; their configuration is recorded in
[AWS demo environment](aws-demo-environment.md).

- Provision EKS, Spot and On-Demand managed node groups, DynamoDB, S3, ECR,
  and least-privilege IRSA roles.
- Use Jenkins for tests, lint, Trivy, and image publication; use Argo CD for CD.
- Deploy images by immutable digest.

Exit condition: a commit can produce scanned images and an authenticated Helm
deployment without stored AWS keys.

## Phase 6 — prove the platform

Status: in progress. Fleet-level Prometheus metrics and the Reliability,
Recovery, and Cost dashboards now cover status, job duration, checkpoint age,
Spot/On-Demand runtime, interruptions, recovery success, fallback, and
rate-backed baseline/savings estimates. A safe EKS recovery demonstration
runbook and evidence checklist are available; the live run and its recorded
evidence remain environment-dependent work.

- Add Prometheus metrics and the reliability, recovery, and cost dashboards.
- Run the forced Spot-node termination demonstration.
- Record success criteria and evidence in `docs/demo.md`.
- Remove Streamlit, SQS, direct EC2 launching, UserData/ZIP artifacts, the
  placement catalogue, and simulator outputs.

Exit condition: the demo proves checkpoint resume, bounded recovery, fallback,
and estimated savings from persisted operational data.

## First implementation slice

Phase 1 begins with the domain and persistence boundary, not EKS manifests. If
DynamoDB and S3 responsibilities remain mixed, Kubernetes only distributes the
existing coupling and makes recovery harder to reason about. Once this boundary
is tested, the worker and orchestrator can evolve independently.
