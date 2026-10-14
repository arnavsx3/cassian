# Full Terraform shutdown — 2026-10-14

At the operator's request, the Terraform-managed demo in AWS account
`161012475209`, region `us-east-1`, was fully decommissioned after the
[deployment and completed recovery validation](../terraform-validation.md).
This was a full cleanup including durable data and images, rather than a
runtime-only shutdown.

## Executed cleanup

- Confirmed all three demo jobs were completed. Disabled Argo CD automatic sync,
  scaled the API/controller to zero, and stopped the local Jenkins inbound agent
  and all four Kubernetes port forwards. The Jenkins installation and history
  remain local; the agent is offline.
- Saved all three Terraform states, the three DynamoDB job records, and their
  final S3 checkpoints locally before deleting AWS data. Existing recovery
  validation evidence is also retained locally.
- Reviewed and applied the runtime destroy plan: **28 resources destroyed**,
  including both managed node groups, EKS, its dedicated VPC/subnets/routes,
  all five adopted Cassian IAM roles and their policies, the cluster OIDC
  provider, managed add-ons, and control-plane log group.
- Applied a protection-only Terraform update to disable DynamoDB deletion
  protection. Emptied **1,021 checkpoint object versions/delete markers** and
  **nine image manifests per ECR repository**, then reviewed/applied the
  foundation destroy plan: **eight resources destroyed**.
- Migrated bootstrap state from S3 to a private local backend, verifying it
  exactly matched the saved remote state. After runtime/foundation state was
  empty, emptied all **52 state-bucket object versions/delete markers**. Used a
  temporary local lifecycle override to authorize bucket retirement, reviewed
  the plan, and destroyed **five bootstrap resources**. Removed the override;
  the checked-in `prevent_destroy` protection remains enabled for future setups.

All **41 Terraform-managed resources** were destroyed. All three final states
contain no resources. The private local bootstrap backend and state backups
remain under `.cassian-local/teardown-2026-10-14/`, ignored by Git; this directory
also holds plans, apply logs, inventory results, job records, and checkpoints.

## Account verification

The final audit covered all **17 enabled regions** and global S3, Route 53, and
CloudFront inventories. No resources or API errors remained in the successfully
checked inventories: EKS, live EC2 instances, EBS volumes/owned snapshots, Elastic IPs,
NAT gateways, VPC endpoints, active capacity reservations, ECR, DynamoDB tables
and user backups, RDS instances/clusters/manual snapshots/retained instance
backups, both load-balancer APIs, CloudWatch log groups/metric alarms, SQS,
Auto Scaling groups, active Spot requests, EFS, Secrets Manager, ECS clusters,
Lambda, OpenSearch domains, ElastiCache clusters, and AWS Backup vaults. S3 buckets, Route 53 hosted zones, and CloudFront distributions
were also absent. Redshift inventory returned `OptInRequired` in all 17 regions
(the account is not subscribed to that service), so it is excluded from the
verified-empty service list.

Free shared/default networking and historical OIDC identities remain outside
Terraform ownership. DynamoDB also reported two service-managed deleted-table
backups; AWS retains these PITR deletion snapshots for 35 days
[at no additional cost](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/PointInTimeRecovery_Howitworks.html).
No user-created DynamoDB backups remain. This resource audit records the checked
services at shutdown; it does not erase previously incurred AWS usage charges.

## Rebuild

Use [Terraform operations](../terraform.md) from backend bootstrap onward.
The local bootstrap backend is now empty; recreate the state bucket locally
before migrating bootstrap state back to S3. Reinitialize foundation/runtime
backends against the recreated bucket, provision both roots, export fresh
configuration, and bootstrap monitoring/Argo CD. Retained-resource import
mappings are unnecessary for the deleted Cassian roles.

All previous ECR digests refer to deleted images. Reconnect the Jenkins agent
with a current AWS login and publish a fresh verified release before applying
the Argo CD Application. Old job records and checkpoints will not exist in the
new AWS stores unless explicitly restored from local evidence. The deployment
source and provider lock files are preserved in Git.
