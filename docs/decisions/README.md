# Architecture decisions

Architecture decision records (ADRs) explain decisions that constrain future
implementation. They are short, versioned with the code, and should be superseded
rather than silently rewritten after implementation depends on them.

| ADR | Status | Decision |
| --- | --- | --- |
| [0001](0001-state-and-checkpoint-boundaries.md) | Accepted | DynamoDB owns job state; S3 owns checkpoint payloads |
| [0002](0002-operational-placement-policy.md) | Accepted | Use deterministic Spot-first fallback instead of risk prediction |
| [0003](0003-terraform-ownership-and-state.md) | Accepted | Terraform owns AWS infrastructure with separate backend, foundation, and runtime states |
| [0004](0004-single-active-controller.md) | Accepted | Run one controller without leader election |
| [0005](0005-failure-drills-with-fis.md) | Accepted | Prove recovery with scripted drills and AWS FIS |
| [0006](0006-trip-aggregation-workload.md) | Accepted | Add a trip aggregation workload over S3 |
