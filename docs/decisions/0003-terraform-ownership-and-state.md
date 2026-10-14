# ADR 0003: Terraform owns AWS infrastructure with separate lifecycles

- Status: Accepted
- Date: 2026-10-14

## Context

Cassian's AWS restoration helper assumes pre-existing networking and IAM roles,
and skips existing resources rather than reconciling their configuration. The
application already has a tested Jenkins/Argo CD delivery boundary. Demo
shutdown should not require deleting authoritative job state or checkpoints.

## Decision

Terraform's AWS provider owns networking, EKS, managed capacity, add-ons,
CloudWatch logs, IAM/IRSA, ECR, S3 checkpoints, and DynamoDB. Separate roots/state
keys own the backend, durable foundation, and runtime. A dedicated versioned
S3 bucket holds remote state with native S3 locking.

An explicitly validated output contract supplies Helm's non-secret AWS values
and the bootstrap cluster context. Jenkins still publishes tested chart/image
snapshots; Argo CD owns Cassian's Helm resources; Cassian owns worker Jobs.
Monitoring and Argo CD installation remain a separate bootstrap operation.
Secrets are created outside Terraform and never enter its state or Git.

## Consequences

- A dedicated demo VPC removes dependency on the shared default VPC.
- Runtime teardown preserves job/checkpoint/image data and the backend.
- Recreated OIDC issuers automatically update exact service-account trusts.
- Retained roles/policies are imported before adoption, with one state owner.
- Provisioning uses the operator's AWS login; ordinary CI has no AWS access.
- Public demo nodes retain the existing network model; a private-node topology
  is a separate change. Public endpoint access requires explicit operator CIDRs.
- Creator access is retained for the current root AWS login. Explicit role/user
  access entries are supported; root/session ARNs cannot be used as entries.
