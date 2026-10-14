# Cassian documentation

These documents describe the implemented system, its operating procedures,
and the contracts that changes must preserve.

| Document | Purpose |
| --- | --- |
| [Architecture](architecture.md) | Component responsibilities and data flows |
| [Job lifecycle](job-lifecycle.md) | State transitions, generations, recovery, and fallback |
| [Terraform operations](terraform.md) | AWS provisioning, adoption, state, and teardown |
| [Terraform validation](terraform-validation.md) | Live infrastructure, delivery, and completed checkpoint recovery |
| [Delivery pipeline](delivery.md) | Jenkins verification, scanning/publishing images, and Argo CD deployment |
| [Delivery validation](delivery-validation.md) | Live pipeline, application, and checkpoint-recovery results |
| [AWS demo environment](aws-demo-environment.md) | Recorded EKS configuration and infrastructure restoration |
| [EKS recovery demonstration](demo.md) | Safe interruption demo and evidence checklist |
| [Architecture decisions](decisions/README.md) | Durable records of important design choices |

Documentation should describe the implemented system or clearly label target
behavior. New infrastructure or runtime behavior should update the relevant
document in the same change.
