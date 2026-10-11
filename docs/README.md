# Cassian documentation

These documents define the target platform and the contracts that implementation
changes must preserve.

| Document | Purpose |
| --- | --- |
| [Architecture](architecture.md) | Component responsibilities and data flows |
| [Job lifecycle](job-lifecycle.md) | State transitions, generations, recovery, and fallback |
| [Migration plan](migration-plan.md) | Ordered, testable path from the prototype to EKS |
| [Delivery pipeline](delivery.md) | Jenkins verification, scanning/publishing images, and Argo CD deployment |
| [AWS demo environment](aws-demo-environment.md) | Actual EKS configuration and remaining cloud setup |
| [EKS recovery demonstration](demo.md) | Safe interruption demo and evidence checklist |
| [Architecture decisions](decisions/README.md) | Durable records of important design choices |

Documentation should describe the implemented system or clearly label target
behavior. New infrastructure or runtime behavior should update the relevant
document in the same change.
