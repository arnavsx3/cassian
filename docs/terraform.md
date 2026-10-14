# Terraform operations

Terraform provisions Cassian's AWS resources. Application releases still flow
through Jenkins -> ECR/release snapshot -> Argo CD -> Helm. See
[ADR 0003](decisions/0003-terraform-ownership-and-state.md) for ownership.

## Prerequisites

Install Terraform **1.16.6**, AWS CLI with `aws login`, Python 3.12+, Helm,
Docker, kubectl, and the existing Jenkins agent tools. The locked AWS provider
is **6.68.0**. Authenticate with `aws login` and verify the intended account:

```bash
aws sts get-caller-identity
```

Authenticated Terraform commands below use `deploy/aws/terraform.py`, which
uses a temporary AWS profile with a refreshable CLI credential process.
This allows long EKS operations to refresh short-lived credentials without
writing credentials to Terraform configuration or state.
Never put credentials into backend configuration or variable files.

The demo uses `us-east-1`, Kubernetes `1.36`, two On-Demand `m7i-flex.large`
nodes and one Spot node. Public worker subnets need automatic public IPv4
assignment and internet routes. The dedicated VPC has no NAT gateway. Security
groups permit cluster communication; no public SSH or application ingress is
created. The public EKS endpoint requires operator CIDRs (for example a current
public IP with `/32`), and the private endpoint serves in-VPC communication.
A changed mobile-hotspot IP requires a reviewed runtime update.

The root AWS login is supported through creator administrator access. For an
IAM role/user operator, set `admin_principal_arns` explicitly. Never put an STS
session ARN or the account-root ARN into an EKS access entry.

The October 14 demo has been [fully decommissioned](history/terraform-shutdown-2026-10-14.md),
including foundation and the remote state bucket. Its empty bootstrap state is
now local. Rebuild from backend bootstrap, then reinitialize the other backends
and create fresh images before application deployment.

## Inputs and backend bootstrap

Supply `account_id` and `region` in an ignored `local.auto.tfvars.json` in each
root. Example (replace the account before use):

```json
{"account_id":"123456789012","region":"us-east-1"}
```

First create the backend using bootstrap's initial local state:

```bash
python3 deploy/aws/terraform.py bootstrap init
python3 deploy/aws/terraform.py bootstrap plan -out=bootstrap.tfplan
python3 deploy/aws/terraform.py bootstrap apply bootstrap.tfplan
```

The bucket name is `cassian-terraform-ACCOUNT-REGION`. Copy
`infra/terraform/bootstrap/backend.tf.example` to `backend.tf` in that directory
(the latter is ignored), then initialize the remote backend with migration:

```bash
python3 deploy/aws/terraform.py bootstrap init -migrate-state \
  -backend-config=bucket=cassian-terraform-ACCOUNT-REGION \
  -backend-config=key=bootstrap/terraform.tfstate \
  -backend-config=region=us-east-1 \
  -backend-config=encrypt=true -backend-config=use_lockfile=true
```

Verify `bootstrap state list` and a no-change plan against remote state before
removing any local backup. The state bucket has `prevent_destroy`, versioning,
public-access blocking, encryption, and a TLS-only policy.

Initialize foundation and runtime using the same backend options and keys
`demo/foundation.tfstate` and `demo/runtime.tfstate`. Subsequent checkouts must
initialize each backend before authenticated plans; backend configuration is
local configuration, not secrets.

## Foundation and runtime

Plan and apply the foundation first:

```bash
python3 deploy/aws/terraform.py foundation plan -out=foundation.tfplan
python3 deploy/aws/terraform.py foundation apply foundation.tfplan
python3 deploy/aws/terraform.py foundation output -json deployment
```

Copy that JSON object into the runtime input's `foundation` field, alongside
`account_id`, `region`, and `public_access_cidrs`. The runtime rejects a
foundation contract from another account/region or schema. Runtime example
inputs list the additional required fields. Select two supported Availability
Zones and verify Kubernetes/add-on compatibility with EKS in the chosen region.
The demo defaults preserve the validated application scheduling contract.

Before applying to an existing account, inventory retained Cassian IAM resources.
The runtime's `adoption.tf.example` contains explicit import mappings for the
five historical roles, four managed-policy attachments, and three inline
policies. Copy only the mappings for resources that actually exist into ignored
`adoption.tf`. Inspect the policies and consumers before adopting roles. Keep
unrelated IAM and OIDC providers out of Terraform ownership. A fresh account
requires no adoption file. After successful adoption, archive/remove the local
import mappings before a future destroy/rebuild. The provider checks the account
ID on every root.

```bash
python3 deploy/aws/terraform.py runtime plan -out=runtime.tfplan
python3 deploy/aws/terraform.py runtime apply runtime.tfplan
```

Review plans for unintended deletions/replacements before apply. This is a real
AWS deployment: EKS, EC2, disks, public IPv4, logs, and storage incur charges.
The original restoration helper is retired; do not use another provisioning
script to mutate Terraform-owned AWS resources.

## Export and release

Save only the explicitly selected runtime output object:

```bash
mkdir -p .cassian-local
python3 deploy/aws/terraform.py runtime output -json deployment > .cassian-local/runtime-output.json
python3 deploy/aws/environment.py \
  --input .cassian-local/runtime-output.json --account-id ACCOUNT \
  --values charts/cassian/values-cassian-demo.yaml \
  --environment .cassian-local/environment.json
aws eks update-kubeconfig --name cassian-demo --region us-east-1
```

The exporter checks account, region, cluster context, service-account namespace,
repository URLs, role boundaries, and checkpoint prefix. It refuses unknown
fields, so secret-bearing data cannot silently enter the output schema. Review
and commit the non-secret Helm overlay before releasing its source revision.
Use its matching ECR repository names and region in the Jenkins parameters.
The bootstrap helper validates the environment against the current AWS account
and uses its context for every kubectl/Helm operation:

```bash
python3 deploy/bootstrap-cluster.py monitoring
python3 deploy/bootstrap-cluster.py argocd
# After a fresh successful Jenkins release:
python3 deploy/bootstrap-cluster.py application
```

GitHub and Grafana credentials stay in their existing out-of-band Kubernetes
Secrets. Terraform does not manage Secrets or kubeconfig. Jenkins's image helper
labels source images with their commit, reuses existing immutable tags only by
pulling and checking their exact digest/source before scanning, and refuses to
publish a local artifact that differs from an existing tag. Both images must
still pass Trivy before publication/promotion.

## Verification and shutdown

Run `bash ci/validate-terraform.sh` locally or through Jenkins for formatting,
backend-free validation, and mocked-provider plan tests. The script uses clean
copies without ignored local inputs/imports and an external provider cache.
These checks do not create AWS resources. The existing pytest/Helm/release
checks also run in Jenkins. Infrastructure apply is an operator workflow.

After deployment, verify a no-change plan in all three roots, application health,
Argo CD Synced/Healthy, Prometheus target health, and an On-Demand smoke job.
Use [the recovery runbook](demo.md) for a controlled drain and checksum-verified
completed workload. Record actual versions, revisions, and results separately
from mocked test results.

For normal shutdown, stop new submissions and finish or abandon incomplete
jobs. Retained incomplete records can trigger recovery when the cluster returns.
Remove installed workloads that create AWS resources before destroying EKS;
the default configuration uses ClusterIP services and no persistent monitoring
volumes or load balancers. Stop local port forwards and the Jenkins agent when
they are no longer needed, then review and apply only a runtime destroy plan:

```bash
python3 deploy/aws/terraform.py runtime plan -destroy -out=runtime-destroy.tfplan
python3 deploy/aws/terraform.py runtime apply runtime-destroy.tfplan
```

This deletes runtime-owned IAM roles along with compute/network/logs; foundation
and backend remain. Reapply runtime, regenerate deployment configuration, and
bootstrap/release to rebuild. The new EKS issuer automatically rebinds IRSA.
A retained source image can be reused by digest, but new code needs a fresh
Jenkins release.

Full cleanup is separate: decide which records/checkpoints/images must be
backed up; set `data_deletion_protection=false` and apply that protection-only
change before reviewing a foundation destroy. Nonempty S3 buckets (including
versions and delete markers) and populated ECR repositories deliberately block
delete. Empty them only after the explicit data-deletion decision. The backend
survives both destroys; retiring it requires state backup/migration and a
separate reviewed removal of its static destruction protection. Do not delete
the backend while it is still the authoritative state store.

Retained storage/PITR/images and state versions can cost money. Runtime shutdown
does not establish a zero-charge account. Re-run Terraform plans to detect
configuration drift; never hand-delete Terraform-owned infrastructure and
assume its state has followed automatically.

## Interrupted applies and state recovery

If an apply loses access to its backend, preserve any `errored.tfstate` and the
existing remote state before doing more work. Confirm the original apply has
exited and no other operator is running against that state key. Only then
release its stale lock using `force-unlock`, and push the recovered state with
`state push errored.tfstate` (without overriding serial/lineage safeguards).
Inspect the actual AWS resource before deciding how to resume. A cluster that
finished creating after a credential failure may be marked tainted locally;
verify it is healthy and matches the intended configuration before explicitly
untainting it. Generate and review a fresh plan rather than reusing the failed
apply's plan. Never delete a lock while an apply is still active.
