# Terraform integration plan

Status: implementation and live deployment/recovery validated on 2026-10-14.
This document preserves the original plan; use [operations](terraform.md) and
[validation](terraform-validation.md) for the implemented workflow and evidence.
Runtime teardown/rebuild is documented but was not executed after validation.
Date: 2026-10-14.

## Intended outcome

Make Cassian's AWS environment reproducible from versioned infrastructure code,
including networking, EKS, capacity pools, workload identities, persistent data,
and image repositories. Preserve Cassian's existing checkpoint, generation,
placement, and delivery contracts.

Terraform will replace `deploy/aws/restore-demo.py` as the AWS provisioning path.
Jenkins will continue to build and publish application releases. Argo CD will
continue to deploy the release snapshot. The existing cluster bootstrap helper
will install monitoring and Argo CD after AWS provisioning.

Implementation can be reviewed and checked locally before any AWS deployment.
Live provisioning and recovery validation are separate milestones.

## Current integration points

- `deploy/aws/restore-demo.py` creates missing AWS resources, but assumes that
  the default VPC, cluster/node roles, and three workload roles already exist.
  Its identity phase replaces workload-role trusts with the recreated cluster's
  OIDC issuer. It skips existing resources rather than reconciling drift.
- `deploy/aws/cluster.json` embeds the account, subnets, role, cluster version,
  endpoint settings, and cluster name.
- `charts/cassian/values-cassian-demo.yaml` embeds three IRSA role ARNs, the
  checkpoint bucket, and the DynamoDB table.
- `deploy/bootstrap-cluster.py` embeds the cluster context and private repository
  details. It installs monitoring, Argo CD, and repository/admin Secrets.
- `Jenkinsfile` verifies source, scans and publishes images, and invokes
  `ci/promote-release.sh`. That script copies the chosen environment overlay
  into `deploy/release/chart/values-environment.yaml` with exact image digests.
- The worker manifest builder requires the current capacity labels, Spot taint,
  service-account identity, and checkpoint configuration to remain consistent.

The last documented shutdown was 2026-10-11. That is historical evidence, not a
live inventory. Before adoption, inspect only the target account's Cassian
resources and record what still exists.

## Ownership

| Owner | Resources and responsibilities |
| --- | --- |
| Terraform | VPC, subnets, routes, security groups, EKS cluster and managed add-ons, managed node groups, EKS access entries, CloudWatch log group, AWS IAM roles/policies, cluster OIDC provider, S3, DynamoDB, ECR |
| Cluster bootstrap helper | Initial installation of monitoring and Argo CD; out-of-band creation of Grafana and Git repository Secrets |
| Helm through Argo CD | Cassian Deployments, Services, service accounts, namespace RBAC, ServiceMonitor, dashboard ConfigMaps |
| Jenkins | Application verification, image scanning/publication, release snapshot promotion |
| Cassian controller | Individual generation-scoped worker Jobs and recovery |

Use the AWS provider for the first integration. Avoid Helm/Kubernetes providers
and shell provisioners inside the AWS roots: cluster creation, application
installation, and their deletion order remain explicit. Terraform must not
manage Cassian worker Jobs or the same service accounts already owned by Helm.

## Infrastructure layout and state

Use three small root configurations with distinct lifecycles:

```text
infra/terraform/
  README.md
  bootstrap/                 State bucket and its access/security settings
  environments/demo/
    foundation/              Checkpoint bucket, job table, ECR repositories
    runtime/                 Network, EKS, node groups, IAM, OIDC, access, logs
  tests/                     Shared fixtures where useful
deploy/aws/
  export-environment.py      Validated outputs -> deployment configuration
docs/
  terraform.md               Provision, adopt, rebuild, and teardown runbook
  decisions/
    0003-terraform-ownership-and-state.md
```

Each root gets version constraints, provider configuration, variables, outputs,
example inputs, and focused `.tftest.hcl` tests. Start with directly readable AWS
resources; introduce child modules only for actual reuse. Pin the Terraform CLI
used in CI, constrain the AWS provider, and commit provider lock files. Verify
the chosen provider supports the EKS settings before selecting its version.

The backend uses a dedicated private, encrypted, versioned S3 bucket and native
S3 state locking (`use_lockfile = true`). Application checkpoints and Terraform
state use different buckets and permissions. No additional DynamoDB lock table
is needed; `cassian-jobs` remains exclusively application state.

Bootstrap the backend once using local state, then migrate its state into the
new backend using a documented bootstrap procedure. Retain the local backup
until the migration is verified. Give bootstrap, foundation, and runtime their
own state keys. The backend survives ordinary demo teardown.

Foundation exports a small, non-secret contract consumed as validated runtime
inputs. Prefer explicit exported values over giving runtime consumers access
to the complete foundation state. Never commit state, saved plans, backend
credentials, generated working inputs, or `.terraform/`; do commit lock files.

## Resource design

### Network and EKS

Recommended demo topology: a dedicated Cassian VPC with DNS enabled and public
subnets in two EKS-supported Availability Zones, an Internet Gateway, route
tables, and automatic public IPv4 assignment for worker nodes. This makes a
fresh account reproducible without importing or altering the shared default
VPC. It deliberately preserves the existing demo's public-node topology and
avoids adding a NAT gateway. Public IPv4 and the running cluster/nodes still
incur charges. Private workers with managed egress are a future topology change.

Public worker addresses do not imply public inbound access: security-group
rules must permit the required cluster/node communication without opening SSH
or application ports to the internet.

Use public and private EKS endpoints. Require an operator-provided public
endpoint CIDR allowlist; do not silently reproduce `0.0.0.0/0`. Keep the local
bootstrap operator's access usable through explicit EKS access entries and
policy associations. Use API authentication and document the recovery/admin
principal rather than depending solely on the initial cluster creator.

Preserve IPv4, managed node groups, standard support, managed control-plane
egress, and EKS Auto Mode disabled. Manage the cluster/node roles and required
policy attachments. Provision control-plane logs with explicit retention.

Treat documented Kubernetes `1.36` and add-on versions as the starting baseline.
Verify EKS availability and add-on compatibility in the selected region before
the first live apply; any changed pin must be explained in the validation
record. Manage VPC CNI, kube-proxy, and CoreDNS through the AWS API. Order CNI
availability and node creation appropriately; CoreDNS readiness requires nodes.

| Capacity pool | Initial settings | Required scheduling contract |
| --- | --- | --- |
| On-Demand | `m7i-flex.large`, desired 2 / min 1 / max 2, 20-GiB disk | `cassian.io/capacity=on-demand`, no Spot taint |
| Spot | `m7i-flex.large`, desired 1 / min 0 / max 2, 20-GiB disk | `cassian.io/capacity=spot`; `cassian.io/spot=true:NoSchedule` |

Keep AL2023 x86_64 and preserve enough On-Demand allocatable capacity for the
one-vCPU fallback worker alongside platform services. Instance types and sizes
are inputs; the first integration does not add an autoscaler or redesign
placement. Terraform owns desired capacity until an autoscaler is deliberately
introduced. No AWS Node Termination Handler is added for these managed groups.

### Data and images

- DynamoDB: string `job_id` partition key, on-demand billing, 35-day PITR,
  encryption, and deletion protection by default.
- S3 checkpoints: private access, public-access blocking, encryption, TLS-only
  access, and versioning. Preserve `cassian/checkpoints/` and the immutable
  generation/sequence key contract. Do not expire live checkpoints or add
  worker delete permissions. Start without automatic checkpoint expiry.
- ECR: separate API and worker repositories, encryption, and immutable source
  tags. Preserve Jenkins's Trivy gate and digest resolution. Test repeat release
  behavior against immutable tags before enabling that change: a rerun must
  verify/reuse an existing source image rather than fail on an unconditional
  push. Defer aggressive lifecycle cleanup so retained releases can still run.

Foundation persists during normal runtime teardown. Full data deletion is a
separate procedure with an explicit protection-change plan and backup decision.
Never automatically empty checkpoint buckets or force-delete ECR contents as
part of ordinary cluster shutdown. Data retention has a continuing storage cost.

### Workload identities

Manage distinct API, controller, and worker IAM roles. Bind each role to the new
cluster OIDC issuer and exact `cassian` namespace/service-account subject, with
`sts.amazonaws.com` as the audience. Derive the issuer from EKS so rebuilding a
cluster automatically updates the trust relationship.

Scope DynamoDB actions to the job table and S3 actions to the checkpoint bucket
and prefix. Audit actual startup and runtime adapter calls before finalizing
each policy; retain the documented API/table, controller/table+checkpoint-read,
and worker/table+checkpoint-read-write boundaries. Workload roles get no state
backend access. Helm continues to create and annotate service accounts, and its
namespace RBAC remains the Kubernetes permission boundary.

## Terraform-to-delivery contract

Export region, account ID, cluster name/context, checkpoint bucket and prefix,
job-table name, ECR repository URLs, and the three workload-role ARNs.

Add a small exporter that accepts a versioned, explicitly selected set of JSON
outputs from the foundation/runtime roots and writes deterministic deployment
configuration. It must validate account/environment identity and reject missing
or inconsistent values; do not scrape human-readable Terraform output.

The generated Helm overlay retains demo replicas, ServiceMonitor labels, and
empty pricing values, and adds the actual AWS/IRSA settings. No credentials,
Grafana passwords, kubeconfig tokens, or GitHub tokens enter this artifact.

For the existing single-environment GitOps workflow, review and commit the
non-secret overlay as the environment source before Jenkins builds its release.
The exporter writes to an explicit output path and never pushes or edits a
release snapshot directly. Jenkins still takes `HELM_VALUES_FILE` from its
tested source commit; promotion still fails if `main` has advanced. Use exported
ECR values for the existing repository parameters and check they match the
authenticated account and configured region. Digests remain Jenkins outputs.

Parameterize `deploy/bootstrap-cluster.py` to consume the same environment
contract for context, account, and repository settings. Preserve pinned
monitoring/Argo CD installation and existing out-of-band Secret handling.

The normal dependency order becomes:

```text
Backend bootstrap
  -> Foundation apply
  -> Runtime apply
  -> Export/review environment configuration
  -> Bootstrap monitoring and Argo CD
  -> Jenkins verifies and publishes a fresh release
  -> Apply Argo CD Application
  -> Application smoke and recovery checks
```

## Adoption and replacement of old provisioning

1. Inventory the target account using read-only access. Confirm existing
   Cassian roles, policy attachments, OIDC providers, data stores, and any live
   cluster. Do not infer absence from the historical shutdown document.
2. Import retained Cassian resources into their owning root, including policy
   resources/attachments as applicable. Use explicit reviewed import mappings.
   Each resource must have one state owner.
3. Inspect imported role policies and compare them with the intended policy
   before changing them. Confirm retained roles have no unexpected consumers;
   otherwise use new environment-scoped roles rather than repointing shared
   trusts. Leave unrelated IAM resources and GitHub's OIDC provider alone.
4. For an absent cluster, create the proposed dedicated network. If a live
   cluster exists in the default VPC, import and baseline it first; changing its
   VPC is a separate replacement/migration, not an incidental adoption action.
5. Create missing resources and inspect the saved plan for unintended
   replacements. Import itself is not a reason to recreate healthy resources.
6. After Terraform deployment and recovery validation pass, retire
   `restore-demo.py` and `cluster.json` from the supported provisioning workflow
   so two tools cannot mutate the same resources. Preserve historical demo docs.

## Implementation sequence

1. **Terraform roots and backend:** ownership ADR, versions/locks, inputs,
   account guards, naming/tags, backend bootstrap, and state conventions.
2. **Foundation:** S3, DynamoDB, ECR, protection controls, output contract, and
   retained-resource import instructions.
3. **Runtime:** dedicated network, IAM, EKS/access/add-ons/logs, capacity pools,
   and IRSA. Preserve the scheduling and service-account names used by Cassian.
4. **Delivery connection:** exporter, environment overlay workflow, bootstrap
   configuration, ECR rerun handling if needed, and updated runbooks.
5. **CI checks:** formatting, backend-free initialization and validation,
   mocked-provider plan tests, exporter contract tests, and Helm rendering.
   Keep the existing Python/release-promotion suite. Ordinary PR verification
   requires no AWS credentials or infrastructure creation.
6. **Live proof:** review/apply AWS plans, fresh Jenkins release, Argo sync,
   smoke workload, controlled Spot drain, checkpoint continuity, checksum
   verification, repeat no-change plans, and documented runtime teardown/rebuild.

Infrastructure apply/destroy is an operator workflow initially. Application CI
does not acquire infrastructure mutation permissions. If infrastructure plan
automation is later added, give it a separate trusted workflow and identity;
do not run it for Jenkins's generated release-only commits.

## Acceptance criteria

- Every root passes formatting, validation, and focused mocked plan tests;
  these checks are explicitly distinguished from live AWS validation.
- Tests cover Spot taint/labels, On-Demand placement, IRSA subject/audience,
  table/prefix-scoped policies, data protections, endpoint inputs, and exported
  environment consistency. Terraform tests use plan runs with mocked providers.
- The exported overlay renders with production and release values, without
  unresolved AWS placeholders. Existing source/release promotion tests pass.
- A reviewed apply creates the environment; after readiness and refresh, the
  same configuration produces a no-change plan, including adopted resources.
- Jenkins publishes images, Argo CD is Synced/Healthy, the API is healthy,
  and an On-Demand smoke job completes.
- A controlled Spot-node drain yields an interrupted attempt, higher generation,
  expected On-Demand fallback, resumed checkpoint sequence/progress, and eventual
  completion with an independently verified checksum. Metrics agree with the
  observed lifecycle within their documented semantics.
- Runtime teardown removes cluster/node/network/log resources while preserving
  foundation and backend. First stop new submissions and finish or abandon
  active jobs, because rebuilding against retained incomplete records may
  otherwise trigger reconciliation and consume worker-launch attempts.
- Rebuild recreates the cluster issuer and correctly rebinds IRSA. Regenerate
  environment values and release if any infrastructure identity has changed.
- A separate full-cleanup runbook explains foundation deletion and the retained
  backend. Do not claim zero ongoing charges while storage is retained.

## Documentation to update when implemented

Update the root README, docs index, architecture, AWS environment runbook,
delivery guide, and delivery validation record. Add the Terraform operating
guide and ownership/state ADR. Keep old screenshot dates and historical
validation results intact; add a dated Terraform validation record with actual
versions, commit, plan/apply evidence, recovery results, and teardown outcome.

Do not describe Terraform provisioning as implemented or live-validated in the
README or resume until those respective milestones are completed.

## Reference documentation

- [HashiCorp S3 backend: locking, versioning, and permissions](https://developer.hashicorp.com/terraform/language/backend/s3)
- [HashiCorp resource imports](https://developer.hashicorp.com/terraform/language/import)
- [HashiCorp mocked Terraform tests](https://developer.hashicorp.com/terraform/language/tests/mocking)
- [AWS EKS network and subnet requirements](https://docs.aws.amazon.com/eks/latest/userguide/network-reqs.html)
- [AWS IRSA](https://docs.aws.amazon.com/eks/latest/userguide/iam-roles-for-service-accounts.html)
- [AWS EKS access entries](https://docs.aws.amazon.com/eks/latest/userguide/setting-up-access-entries.html)
