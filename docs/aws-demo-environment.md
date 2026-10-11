# AWS demo environment

This records the EKS environment used for the Cassian demo. It was intentionally
decommissioned on 2026-10-10 and restored on 2026-10-11 for Jenkins CI and Argo CD
delivery, using the same cluster, node-group, network, and application-resource
configuration. After validation, it was decommissioned again on 2026-10-11 to
stop ongoing charges. The configuration below is the rebuild specification,
not a list of currently running resources. It is a disposable demo environment. See the
[delivery validation record](delivery-validation.md) for the live checks.

## Restore the demo

The checked-in AWS CLI inputs reuse the existing network and IAM roles. Run
these phases from the repository root using an authenticated AWS CLI session
for account `161012475209`:

```bash
python3 deploy/aws/restore-demo.py foundation
# Wait for cassian-demo to become ACTIVE, then:
python3 deploy/aws/restore-demo.py compute
python3 deploy/aws/restore-demo.py identity
aws eks update-kubeconfig --name cassian-demo --region us-east-1
```

The foundation phase starts cluster creation and restores ECR, the private S3
bucket, and DynamoDB with 35-day PITR. The compute phase requests the three
pinned managed add-ons and the original two node groups. The identity phase
creates the new EKS OIDC provider, updates the three existing workload-role
trusts. The one-time removal of the prior EKS provider was completed during
the 2026-10-11 restoration; it is not repeated by this helper. The helper leaves
other OIDC providers alone. Re-running a phase skips resources
that already exist; it does not reconcile configuration drift or destroy data.

Infrastructure restoration is an operator task, separate from Jenkins CI and
Argo CD application delivery. See [Delivery pipeline](delivery.md).

## Cluster

| Setting | Selected value |
| --- | --- |
| AWS Region | `us-east-1` |
| Cluster name | `cassian-demo` |
| Provisioning mode | EKS custom configuration; EKS Auto Mode disabled |
| Kubernetes version | `1.36` with Standard support |
| Cluster access | EKS API authentication; bootstrap administrator enabled |
| IP family | IPv4 |
| Endpoint access | Public and private |
| Control-plane egress | AWS managed |
| Control-plane scaling | Standard tier; custom configuration disabled |
| Envelope encryption | AWS-owned key |
| ARC zonal shift | Disabled |
| Deletion protection | Disabled for this disposable demo environment |

The public endpoint allowlist is temporarily `0.0.0.0/0` because the operator
uses a changing mobile-hotspot address. Restrict it to a trusted CIDR or use
private endpoint access with an in-VPC runner before production use.

## Networking

The cluster uses default VPC `vpc-01dd94f667a139e37` and these public subnets:

| Availability Zone | Subnet ID | CIDR |
| --- | --- | --- |
| `us-east-1a` | `subnet-00bb3908271f9e406` | `172.31.0.0/20` |
| `us-east-1b` | `subnet-03566638b7bf9553a` | `172.31.80.0/20` |
| `us-east-1c` | `subnet-0ee0da60565cf7b09` | `172.31.16.0/20` |
| `us-east-1d` | `subnet-0b74dbb9f8d32663d` | `172.31.32.0/20` |
| `us-east-1f` | `subnet-0a83cf8a5851dd635` | `172.31.64.0/20` |

Each subnet must retain automatic public IPv4 assignment and an Internet
Gateway route. The initial node group failed with `ImagePullBackOff` until the
node role received private ECR pull permission; CNI `NotReady` was only the
downstream symptom.

## EKS add-ons and logs

| Component | Configuration |
| --- | --- |
| Amazon VPC CNI | `v1.22.4-eksbuild.3` |
| CoreDNS | `v1.14.7-eksbuild.10` |
| kube-proxy | `v1.36.0-eksbuild.25` |
| Amazon Managed Prometheus | Not enabled; Cassian uses a Helm-installed stack |
| CloudWatch Observability add-on | Not enabled |
| Network monitoring | Disabled |
| Control-plane logs | API, Audit, Authenticator, Controller manager, Scheduler enabled |

## Node IAM role

Both node groups use `CassianEKSNodeRole`. It must retain:

- `AmazonEKSWorkerNodePolicy`
- `AmazonEC2ContainerRegistryPullOnly`
- `AmazonEKS_CNI_Policy`

`AmazonEC2ContainerRegistryPullOnly` lets nodes obtain an ECR authorization
token and pull the VPC CNI and kube-proxy images. Public-ECR read permission is
not required for Cassian.

## Managed node groups

| Node group | Capacity | Instance type | Disk | Desired / min / max | Label | Taint |
| --- | --- | --- | --- | --- | --- | --- |
| `cassian-on-demand` | On-Demand | `m7i-flex.large` | 20 GiB | 2 / 1 / 2 | `cassian.io/capacity=on-demand` | None |
| `cassian-spot` | Spot | `m7i-flex.large` | 20 GiB | 1 / 0 / 2 | `cassian.io/capacity=spot` | `cassian.io/spot=true:NoSchedule` |

Both use the Amazon Linux 2023 x86_64 standard EKS AMI, the five subnets above,
no SSH remote access, no warm pool, default update strategy, and node auto
repair disabled. The Spot taint keeps API/controller pods on On-Demand capacity;
Cassian worker Jobs tolerate it only for Spot attempts.

During the interruption demonstration, the On-Demand desired capacity was
temporarily raised to `2` (within its configured maximum of `2`) so there was a
full vCPU available for a fallback worker alongside the control plane and
monitoring workloads.

## Application AWS resources

| Resource | Demo value | Configuration |
| --- | --- | --- |
| DynamoDB table | `cassian-jobs` | String partition key `job_id`; on-demand capacity; PITR retained for 35 days |
| Checkpoint bucket | `cassian-checkpoints-161012475209-us-east-1` | Private bucket for the `cassian/checkpoints/` prefix |
| API ECR repository | `161012475209.dkr.ecr.us-east-1.amazonaws.com/cassian-api` | Private repository |
| Worker ECR repository | `161012475209.dkr.ecr.us-east-1.amazonaws.com/cassian-worker` | Private repository |
| EKS OIDC provider | `oidc.eks.us-east-1.amazonaws.com/id/419491AAAD4B412D832EB5814E0EC361` | New cluster issuer for the 2026-10-11 rebuild; distinct from GitHub OIDC |

## Workload identities (IRSA)

The Helm chart creates these service accounts in the `cassian` namespace. The
following roles trust only their matching service account through the EKS OIDC
provider, so no AWS access keys are placed in Pods.

| Service account | IAM role | Access |
| --- | --- | --- |
| `cassian-api` | `arn:aws:iam::161012475209:role/CassianApiRole` | DynamoDB job reads, writes, scans, and table description |
| `cassian-controller` | `arn:aws:iam::161012475209:role/CassianControllerRole` | DynamoDB job access and checkpoint reads |
| `cassian-worker` | `arn:aws:iam::161012475209:role/CassianWorkerRole` | DynamoDB job reads/writes and checkpoint reads/writes |

The account-specific environment overlay is
[`values-cassian-demo.yaml`](../charts/cassian/values-cassian-demo.yaml). It sets
the AWS resources, service-account roles, replicas, and monitoring selection.
Jenkins supplies the current API/controller and worker ECR repositories and
immutable digests in `deploy/release/chart/values-release.yaml`. Argo CD combines
production, environment, and release values; the environment overlay alone is
not a complete release.

## Decommissioning record

After the recovery demonstration, the EKS cluster and managed node groups,
Helm workloads, ECR repositories/images, DynamoDB table, S3 checkpoint bucket,
and EKS CloudWatch log group were deleted. The IAM roles and OIDC identity
providers were intentionally retained for a future reproducible deployment.

On 2026-10-11, the resources were restored with the existing VPC and IAM roles.
The old EKS OIDC provider was replaced with the new issuer listed above, and
all three application-role trusts were updated. The separate GitHub provider
was retained. The saved local API and worker images were scanned and restored
to ECR before the first fresh Jenkins release.

After the Jenkins/Argo CD and application checks, a second shutdown on
2026-10-11 removed the cluster, both managed node groups and their EC2 workers,
the three root EBS volumes and worker public IPv4 addresses, both ECR
repositories and all images, the DynamoDB table, the S3 checkpoint bucket and
its contents, the remaining `cassian-jobs` SQS queue, and the EKS CloudWatch
log group. The account's old Aurora snapshot `database-1-final-snapshot` was
also deleted; that snapshot was not part of Cassian.

The final account sweep on 2026-10-11 checked all 17 enabled regions and found
no remaining billable resources in the checked services. EKS clusters, live
EC2 instances, EBS volumes/snapshots, ECR repositories, S3 buckets, DynamoDB
tables/backups, RDS databases/snapshots, load balancers, NAT gateways, public-IP
allocations, CloudWatch log groups/alarms, SQS queues, Auto Scaling groups, and
active Spot requests were absent. The local Jenkins agent was confirmed offline.

The VPC, subnets, Internet Gateway, IAM roles/policies, and OIDC providers were
retained because they have no standing resource charges and support rebuilding.
Local Docker images and the checked-in configuration and validation evidence
remain available. Old job records, checkpoints, and the Aurora backup were
deleted; infrastructure restoration creates a fresh environment.

The local Jenkins inbound agent was stopped so queued builds cannot publish
while AWS is absent. The Jenkins installation, job, credentials, and build
history remain local. Restore the foundation, compute, and identity phases
above, bootstrap monitoring and Argo CD as documented in
[Delivery pipeline](delivery.md), then reconnect the agent and complete a new
Jenkins release. A recreated EKS cluster has a new OIDC issuer; always run the
identity phase to update the existing workload-role trusts.

The original stored proof is in [`images/demo`](images/demo/). Check the restored
resources before running the recovery procedure. If the disposable environment
has since been removed, use the restoration phases above, then complete a
Jenkins release and Argo CD sync before testing recovery.

AWS Node Termination Handler is intentionally not installed. Both capacity
pools are EKS managed node groups, for which the upstream handler documents
that it is unnecessary. EKS handles managed-node-group Spot interruptions;
Cassian handles the workload-level retry and checkpoint recovery after the
worker Pod is removed.

See [Monitoring setup](monitoring.md) and [EKS recovery demonstration](demo.md)
for deployment and final proof.
