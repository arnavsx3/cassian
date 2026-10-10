# Cassian

> **An observable, self-healing AWS Spot batch platform.**

Cassian runs long-lived batch work on lower-cost Spot capacity, continuously
checkpoints progress to S3, and safely resumes from the last durable checkpoint
when a worker is interrupted. After the configured interruption threshold, the
next Kubernetes Job is placed on an On-Demand node group instead of risking
another Spot interruption.

The project is deliberately built around real operational proof: a Kubernetes
node drain, a SIGTERM-aware worker, append-only attempt history, S3 checkpoint
continuity, and Prometheus/Grafana visibility.

## What Cassian demonstrates

- **Spot-first execution:** a job starts on a dedicated, tainted Spot node
  group when its policy is `spot_preferred`.
- **Durable recovery:** workers checkpoint their processed-record count to S3;
  a final best-effort checkpoint is made on SIGTERM.
- **Safe retry semantics:** every attempt has a monotonically increasing
  generation, so stale workers cannot overwrite current state.
- **On-Demand fallback:** an interrupted Spot job is recreated on the
  On-Demand pool after its configured interruption limit.
- **Observable operations:** API metrics are scraped by Prometheus and exposed
  in Grafana reliability and recovery dashboards.
- **Short-lived AWS credentials:** GitHub Actions uses GitHub OIDC and running
  Pods use EKS IRSA—no long-lived credentials are stored in the application.

## Architecture

```mermaid
flowchart TB
    Client[Client / API consumer] --> API[FastAPI control plane]

    subgraph EKS[Amazon EKS]
        API --> DDB[(DynamoDB job state)]
        API --> K8s[Kubernetes API]
        K8s --> Spot[Spot worker Job]
        K8s --> OnDemand[On-Demand fallback Job]
        Spot -->|checkpoint| S3[(Amazon S3)]
        OnDemand -->|checkpoint / resume| S3
        API --> Metrics[/Prometheus metrics/]
        Prometheus[Prometheus] -->|scrapes| Metrics
        Grafana[Grafana] --> Prometheus
    end

    Drain[Node drain / Spot interruption] -->|SIGTERM| Spot
    GitHub[GitHub Actions + OIDC] --> ECR[Amazon ECR]
    GitHub -->|Helm deploy| EKS
```

## Real recovery demonstration

The screenshots below are from the disposable EKS demonstration environment.
The environment was deliberately destroyed after validation to avoid ongoing
AWS cost; the infrastructure configuration and runbook remain in
[the docs](docs/aws-demo-environment.md).

### 1. Dedicated capacity pools

The cluster had one Spot node and two On-Demand nodes. Cassian labels capacity
explicitly, allowing the worker launcher to make its placement decision clear.

![EKS nodes labelled by capacity](docs/images/demo/01-cluster-capacity.png)

### 2. A checkpointing worker starts on Spot

The first generation is running on `spot`; its API record already shows
78,050,000 processed records and 1,561 durable checkpoints.

<p align="center">
  <img src="docs/images/demo/02-spot-job-before-drain.png" alt="First-generation Kubernetes Job running on Spot" width="49%">
  <img src="docs/images/demo/03-spot-worker-before-drain.png" alt="First-generation worker Pod running on the Spot node" width="49%">
</p>

![Checkpointed job status before the drain](docs/images/demo/04-checkpoint-before-drain.png)

### 3. The Spot node is drained

The controlled drain cordons the Spot node and evicts the worker Pod. This is
the failure Cassian is built to survive.

![Controlled drain of the Spot node](docs/images/demo/05-drain-spot-node.png)

### 4. Cassian falls back to On-Demand and resumes

Generation 1 is recorded as `Failed` at the Kubernetes layer after the drain;
generation 2 is immediately recreated with `on_demand` placement. Its Pod is
running on an On-Demand node.

<p align="center">
  <img src="docs/images/demo/06-fallback-job.png" alt="Failed Spot generation followed by running On-Demand generation" width="49%">
  <img src="docs/images/demo/07-fallback-worker.png" alt="Fallback worker running on an On-Demand node" width="49%">
</p>

The combined API output captures the durable hand-off: one Spot interruption,
one recovery, generation 1 marked `interrupted` after SIGTERM, and generation
2 running on On-Demand from the later checkpoint.

![Combined recovery API output](docs/images/demo/08-recovery-api-output.png)

### 5. Grafana makes the operational story visible

The reliability dashboard tracks lifecycle state, processed work, and
checkpoint publication. The recovery dashboard shows the interruption and
recovery counters alongside checkpoint freshness.

![Cassian reliability dashboard](docs/images/demo/10-grafana-reliability.png)

![Cassian recovery command center](docs/images/demo/11-grafana-recovery.png)

## Execution policies

| Policy | Behaviour |
| --- | --- |
| `spot_preferred` | Starts on Spot. Cassian retries on Spot until `max_spot_interruptions` is reached, then launches the next generation on On-Demand. |
| `on_demand_only` | Runs every generation on the On-Demand node group. |

## Reliability contract

1. DynamoDB holds the authoritative job record.
2. Every execution attempt is an isolated Kubernetes Job with a higher
   generation than the previous one.
3. Workers checkpoint workload progress to S3 at a configured interval.
4. SIGTERM requests a final checkpoint and returns a non-zero exit status so
   Kubernetes marks the interrupted Job as failed rather than complete.
5. Only the active generation can update state; stale workers are fenced.
6. The controller replaces incomplete work from its latest checkpoint.
7. The placement policy chooses Spot or On-Demand for the replacement attempt.

## Stack

| Layer | Technology |
| --- | --- |
| Control plane | Python, FastAPI, Pydantic |
| Work orchestration | Kubernetes Jobs on Amazon EKS |
| Durable job state | Amazon DynamoDB |
| Checkpoints | Amazon S3 |
| Container delivery | Docker, Amazon ECR, Helm, GitHub Actions |
| Workload identity | GitHub OIDC and EKS IRSA |
| Observability | Prometheus and Grafana |

## Repository map

```text
charts/cassian/          Helm chart, demo overlay, and Grafana dashboards
deploy/monitoring/       Prometheus/Grafana stack values
docs/                    Architecture, deployment records, runbooks, and evidence
src/cassian/
├── api/                 FastAPI routes
├── controller/          Reconciliation and worker dispatch
├── domain/              Job, attempt, policy, and checkpoint models
├── infra/               DynamoDB, S3, and Kubernetes adapters
├── services/            Application workflows and Prometheus metrics
└── workers/             Checkpointing worker and SIGTERM handling
tests/                   Behavioural and recovery tests
```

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

The test credentials are deliberately fake. The automated test suite uses
botocore stubs and does not contact AWS.

## Documentation

- [System architecture](docs/architecture.md)
- [Job lifecycle and safety invariants](docs/job-lifecycle.md)
- [AWS demo configuration and decommissioning record](docs/aws-demo-environment.md)
- [EKS recovery runbook](docs/demo.md)
- [Helm, Prometheus, and Grafana setup](docs/monitoring.md)
- [GitHub Actions delivery pipeline](docs/delivery.md)
- [Architecture decisions](docs/decisions/README.md)

## License

This repository is a portfolio and learning project. Add a license before
redistributing it or accepting external contributions.
