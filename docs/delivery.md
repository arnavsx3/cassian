# Delivery pipeline

Cassian's GitHub Actions workflows keep build credentials short-lived and deploy
immutable images only. They do not provision cloud resources; EKS, ECR,
DynamoDB, S3, GitHub OIDC, and IRSA must already be configured for the target
environment.

## Continuous verification

`.github/workflows/verify.yml` runs on pull requests and `main`. It installs
the locked Python dependencies, runs Ruff and the test suite, and renders the
Helm chart with its base, demo, and production overlays.

## Publishing and deployment

`.github/workflows/release.yml` is deliberately inert until the repository
variable `DEPLOY_ENABLED` is set to `true`. It uses GitHub OIDC to assume
`AWS_DEPLOY_ROLE_ARN`; it never reads AWS access keys from GitHub secrets.

Set these repository variables before enabling it:

| Variable | Purpose |
| --- | --- |
| `AWS_DEPLOY_ROLE_ARN` | Deploy role trusted by this repository's GitHub OIDC subject. |
| `AWS_REGION` | Region containing ECR and the EKS cluster. |
| `ECR_API_REPOSITORY` | Existing ECR repository for the API/control-plane image. |
| `ECR_WORKER_REPOSITORY` | Existing ECR repository for the worker image. |
| `EKS_CLUSTER_NAME` | Existing EKS cluster name. |
| `HELM_VALUES_FILE` | Path in the repository to a non-secret production Helm values file. |
| `DEPLOY_ENABLED` | Set exactly to `true` only after the preceding values and IAM are ready. |

Use a protected GitHub `production` environment to require approval before the
deployment job runs. The deploy role needs ECR push permissions and EKS access;
Kubernetes RBAC then limits it to the Cassian namespace. The workflow builds
both images, scans their pushed digests with Trivy, and passes those exact
digests to Helm. A vulnerable image is never deployed.

Every third-party action is pinned to a reviewed commit SHA; Trivy itself is
requested at a fixed release version. Update either only after reviewing the
upstream release and its integrity information.

The `HELM_VALUES_FILE` must not contain static AWS credentials. It should hold
only non-secret environment settings, including real DynamoDB/S3 names, IRSA
role annotations, and node selectors. Follow
[monitoring setup](monitoring.md) for the monitoring companion releases.
