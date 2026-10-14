# Cassian documentation

These documents describe the implemented system, its operating procedures,
and the contracts that changes must preserve.

| Document | Purpose |
| --- | --- |
| [Architecture](architecture.md) | Component responsibilities and data flows |
| [Job lifecycle](job-lifecycle.md) | State transitions, generations, recovery, and fallback |
| [Terraform operations](terraform.md) | AWS provisioning, adoption, state, and teardown |
| [AWS demo environment](aws-demo-environment.md) | Current Terraform-owned resources and operating references |
| [Terraform validation](terraform-validation.md) | October 14 live infrastructure, delivery, and completed checkpoint recovery |
| [Delivery pipeline](delivery.md) | Jenkins verification, image scanning/publication, and Argo CD deployment |
| [Monitoring](monitoring.md) | Prometheus discovery and Grafana dashboards |
| [EKS recovery demonstration](demo.md) | Controlled interruption procedure and evidence checklist |
| [Architecture decisions](decisions/README.md) | Durable records of important design choices |

## Historical evidence

- [Manual AWS environment and shutdowns, October 10–11](history/aws-demo-2026-10-11.md)
- [Jenkins/Argo CD delivery and recovery validation, October 11](history/delivery-validation-2026-10-11.md)
- [Original recovery screenshots](images/demo/)

Historical records preserve what was validated at that time. Use the current
operating guides above for deployment. The completed Terraform proposal has
been superseded by the operating guide, validation record, and ADR 0003.
New infrastructure or runtime behavior should update the relevant document in
the same change.
