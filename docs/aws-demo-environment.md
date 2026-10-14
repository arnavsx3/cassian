# AWS demo environment

Cassian was rebuilt with Terraform on **2026-10-14** in account `161012475209`,
region `us-east-1`, then **fully decommissioned later that day**. No running
demo remains. [The full shutdown record](history/terraform-shutdown-2026-10-14.md)
lists the Terraform destroys and final account audit. The configuration below
describes the validated deployment and what Terraform creates when rebuilding.
[Terraform validation](terraform-validation.md) records the live no-change plans,
Jenkins/Argo CD checks, and completed 100-million-record checkpoint recovery.

## Infrastructure ownership

| State | Resources | Lifetime |
| --- | --- | --- |
| Bootstrap | `cassian-terraform-161012475209-us-east-1` S3 state bucket | Versioned, encrypted, private, TLS-only, native locking, protected from destroy |
| Foundation | `cassian-jobs` DynamoDB table, checkpoint bucket, API/worker ECR repositories | Retained across runtime teardown |
| Runtime | Dedicated VPC, subnets/routes, EKS, node groups, add-ons, logs, IAM/IRSA | Recreated through Terraform |

The checkpoint bucket is `cassian-checkpoints-161012475209-us-east-1`, with
versioning and the `cassian/checkpoints/` prefix. DynamoDB uses the string
partition key `job_id`, on-demand capacity, 35-day point-in-time recovery, and
deletion protection. ECR repositories `cassian-api` and `cassian-worker` use
immutable tags. Non-empty buckets and ECR repositories are not force-deleted.

## Cluster and capacity

| Setting | Last validated configuration |
| --- | --- |
| Cluster | `cassian-demo`, Kubernetes `1.36`, Standard support, API authentication |
| Network | Dedicated VPC, two public worker subnets in `us-east-1a` and `us-east-1b`, Internet Gateway; no NAT gateway |
| EKS endpoint | Private enabled; public restricted to explicit operator CIDRs |
| Application access | ClusterIP services and local port forwards; no public ingress or load balancer |
| On-Demand pool | `cassian-on-demand`: `m7i-flex.large`, desired/min/max `2/1/2`, capacity label `on-demand` |
| Spot pool | `cassian-spot`: `m7i-flex.large`, desired/min/max `1/0/2`, capacity label `spot`, taint `cassian.io/spot=true:NoSchedule` |
| Worker nodes | AL2023 x86_64 standard AMI, 20-GiB root disks, no SSH remote access |
| Managed add-ons | VPC CNI `v1.22.4-eksbuild.3`, CoreDNS `v1.14.7-eksbuild.10`, kube-proxy `v1.36.0-eksbuild.25` |
| Control-plane logs | API, audit, authenticator, controller manager, scheduler; seven-day retention |

For a running deployment, Terraform inputs and outputs are authoritative for allocated resource IDs and
the operator endpoint allowlist. A changed mobile-hotspot IP needs a reviewed
runtime update; do not widen the endpoint to unrestricted access.

## Application and workload identities

The API, controller, and worker service accounts in namespace `cassian` use
`CassianApiRole`, `CassianControllerRole`, and `CassianWorkerRole` respectively.
Each role trusts only its matching service account and the current EKS OIDC
issuer. Terraform derives that issuer from the cluster when rebuilding.
The API accesses job records, the controller also reads checkpoints, and the
worker reads/writes job records and checkpoints. Pods contain no AWS keys.

[The generated demo values](../charts/cassian/values-cassian-demo.yaml) supply
resource names, roles, scheduling, and monitoring configuration. Jenkins
publishes the tested chart and exact ECR digests under `deploy/release/`;
Argo CD applies that snapshot using Helm templates. The bootstrap helper installs
monitoring through Helm and Argo CD through its pinned manifests; Cassian owns
individual worker Jobs.

## Operate and rebuild

The latest shutdown removed bootstrap, foundation, and runtime. Recreate all
three roots and publish fresh images before deployment; the saved release
digests refer to deleted ECR images.

Use [Terraform operations](terraform.md) to provision, export the environment,
bootstrap the cluster, or tear down runtime separately from durable data.
[Delivery](delivery.md), [monitoring](monitoring.md), and the
[recovery runbook](demo.md) cover application operations.
The manual restoration script and fixed cluster JSON have been removed.
The shared default VPC and historical OIDC provider remain outside Terraform
ownership; the retained Cassian IAM roles and policies were explicitly adopted.

The [October 10–11 manual environment and shutdown record](history/aws-demo-2026-10-11.md),
[October 11 delivery validation](history/delivery-validation-2026-10-11.md), and
[original screenshots](images/demo/) are historical evidence. Their old subnet
IDs, OIDC issuer, and deleted-image references are not rebuild inputs.
