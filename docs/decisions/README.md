# Architecture decisions

Architecture decision records (ADRs) explain the decisions that shape
Cassian's design. They are short and versioned with the code.

| ADR | Status | Decision |
| --- | --- | --- |
| [0001](0001-state-and-checkpoint-boundaries.md) | Accepted | DynamoDB owns job state; S3 owns checkpoint payloads |
| [0002](0002-operational-placement-policy.md) | Accepted | Use deterministic Spot-first fallback instead of risk prediction |
| [0003](0003-terraform-ownership-and-state.md) | Accepted | Terraform owns AWS infrastructure with separate backend, foundation, and runtime states |
| [0004](0004-single-active-controller.md) | Accepted | Run one controller without leader election |
| [0005](0005-failure-drills.md) | Accepted | Prove recovery with scripted failure drills, the Node Termination Handler and a chaos drill |
| [0006](0006-trip-aggregation-workload.md) | Accepted | Add a trip aggregation workload over S3 |
