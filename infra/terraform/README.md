# Cassian AWS infrastructure

Terraform CLI **1.16.6**, AWS provider **6.68.x**, and AWS CLI with `aws login`.
Three roots separate state storage, durable application resources, and runtime.
The account must be supplied explicitly; provider account guards reject a
mismatched login. The AWS CLI wrapper supplies a refreshable credential process through a
temporary private profile. Credentials never enter Terraform inputs or state.

- `bootstrap`: private, encrypted, versioned state bucket, protected from destroy.
- `environments/demo/foundation`: S3 checkpoints, DynamoDB, and two ECR repos.
- `environments/demo/runtime`: dedicated network, EKS, node pools, IAM and IRSA.

Copy each root's example inputs to an ignored `local.auto.tfvars.json` or supply
variables explicitly. Root runtime configuration also requires a `foundation`
object from `terraform output -json deployment` and operator endpoint CIDRs.

For initial backend creation, run bootstrap with local state; then copy
`bootstrap/backend.tf.example` to ignored `bootstrap/backend.tf` and initialize
with `-migrate-state`. Keep the local backup until remote state is verified.
All S3 backends require `bucket`, `key`, `region`, `encrypt=true`, and
`use_lockfile=true`. Use separate keys: `bootstrap/terraform.tfstate`,
`demo/foundation.tfstate`, and `demo/runtime.tfstate`.

Use `python3 deploy/aws/terraform.py ROOT COMMAND ...` from the repository root
for authenticated operations. Offline checks use Terraform directly, with
`init -backend=false`, `validate`, and `test` in a clean temporary working copy.
Commit the provider lock files; never commit state, plans or credentials.

See [the operating guide](../../docs/terraform.md) for deployment and teardown,
[ADR 0003](../../docs/decisions/0003-terraform-ownership-and-state.md) for ownership,
and [the validation record](../../docs/terraform-validation.md) for live results.
