# Cassian

**Cassian is an observable, self-healing AWS Spot batch platform.**

Cassian runs long batch workloads on low-cost Spot capacity, checkpoints progress
to S3, survives worker or node termination, retries safely, and falls back to
On-Demand capacity when reliability requires it. Prometheus and Grafana make the
recovery and cost story measurable.

> [!NOTE]
> Cassian is being migrated from its original EC2/SQS/Streamlit prototype to the
> EKS architecture described below. The existing recovery and fencing tests stay
> in place while each production boundary is replaced.

## Target architecture

```mermaid
flowchart TB
    Client[CLI / FastAPI client] --> API[Cassian control plane]

    subgraph EKS["Amazon EKS"]
        API --> DB[(DynamoDB job state)]
        API --> K8s[Kubernetes API]

        K8s --> Spot[Spot worker Kubernetes Job]
        K8s --> OD[On-Demand fallback Job]

        NTH[AWS Node Termination Handler] -->|SIGTERM before Spot termination| Spot

        Spot -->|checkpoint / resume| S3[(S3 checkpoint store)]
        OD -->|checkpoint / resume| S3

        Spot -->|status and metrics| API
        OD -->|status and metrics| API

        Prom[Prometheus] -->|scrapes metrics| API
        Prom --> Grafana[Grafana]
    end

    Actions[GitHub Actions] --> ECR[ECR]
    Actions -->|Helm upgrade| EKS
```

## Execution policy

Clients choose one operational policy per job:

- `spot_preferred`: start on Spot and recover there until the interruption limit
  is reached, then create the next attempt on On-Demand.
- `on_demand_only`: run every attempt on the On-Demand node group.

There is no interruption-probability catalogue. Cassian proves reliability by
recovering real work and exposes actual placement, interruption, recovery, and
runtime metrics.

## Reliability contract

1. The control plane creates the authoritative job record in DynamoDB.
2. Each execution attempt is an isolated Kubernetes Job with a monotonically
   increasing generation.
3. Workers periodically write workload progress to S3.
4. SIGTERM triggers a final best-effort checkpoint before pod termination.
5. Only the active generation may update job state; stale workers are fenced.
6. The reconciler replaces incomplete attempts and resumes their checkpoints.
7. Repeated Spot interruptions move the next attempt to On-Demand.

## Stack

- FastAPI control plane and Prometheus metrics endpoint
- Amazon EKS and Kubernetes Jobs
- Separate Spot and On-Demand managed node groups
- DynamoDB for job lifecycle state
- S3 for durable workload checkpoints only
- AWS Node Termination Handler
- Prometheus and Grafana
- Helm, ECR, and GitHub Actions
- GitHub OIDC and IRSA for short-lived AWS access

## Repository map

```text
docs/                    Architecture, lifecycle, decisions, and delivery plan
src/cassian/
├── api/                 FastAPI routes
├── controller/          Reconciliation and worker dispatch
├── core/                Configuration and shared infrastructure clients
├── domain/              Job, attempt, policy, and checkpoint models
├── infra/               Persistence and platform adapters
├── services/            Application workflows and observability
├── workers/             Worker runtime and termination handling
└── workloads/           Checkpointable workload implementation
tests/                   Automated behavior and recovery tests
```

The obsolete `dashboard/`, `placement/`, SQS, and direct-EC2 paths remain only
while their replacements are introduced. See [the migration
plan](docs/migration-plan.md) for the removal order.

## Local development

Requirements: Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-groups
AWS_ACCESS_KEY_ID=test \
AWS_SECRET_ACCESS_KEY=test \
AWS_SESSION_TOKEN=test \
AWS_EC2_METADATA_DISABLED=true \
uv run pytest
uv run ruff check .
uv run cassian
```

The dummy AWS environment prevents local AWS profiles from affecting tests that
use botocore stubs. It does not contact AWS.

## Documentation

- [System architecture](docs/architecture.md)
- [Job lifecycle and safety invariants](docs/job-lifecycle.md)
- [Incremental migration plan](docs/migration-plan.md)
- [Architecture decisions](docs/decisions/README.md)

## Final demonstration

Submit a long-running job, terminate or drain its Spot node, watch the replacement
resume from S3 and complete, then use Grafana to show the interruption, recovery
latency, successful completion, fallback behavior, and estimated savings.
