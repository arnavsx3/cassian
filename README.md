# Cassian

---

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Kubernetes Jobs](https://img.shields.io/badge/Kubernetes-Jobs-326CE5?logo=kubernetes&logoColor=white)
![Amazon EKS](https://img.shields.io/badge/Amazon-EKS-FF9900?logo=amazon-eks&logoColor=white)
![Project](https://img.shields.io/badge/project-portfolio-6E40C9)

> A self-healing batch platform for turning volatile AWS Spot capacity into
> reliable, observable long-running work.

Cassian runs long-lived batch workloads on lower-cost Spot nodes without
pretending that Spot is reliable. It records authoritative job state in
DynamoDB, checkpoints progress to S3, responds safely to worker SIGTERM, and
relaunches interrupted work as a higher-generation Kubernetes Job. When the
configured interruption limit is reached, the replacement moves to On-Demand
capacity instead of gambling on another Spot attempt.

It is deliberately complete as an operational exercise: the application is
tested, containerised, published to ECR, and observed through Prometheus and
Grafana. Terraform provisions the AWS environment, with separate state for the backend,
durable data, and cluster runtime. Delivery is defined by Jenkins for CI and
Argo CD for Helm-based CD to EKS. The recovery path
was validated with a real controlled node drain—not a simulated retry.

## What makes Cassian useful

- **Spot-first, not Spot-only:** `spot_preferred` starts cheaply, then uses
  On-Demand only when the reliability policy calls for it.
- **Recovery that has state:** workers persist progress checkpoints; the next
  generation resumes rather than silently starting from zero.
- **Fenced execution:** monotonically increasing generations prevent a stale
  worker from overwriting the live job after a recovery.
- **Operational proof:** Kubernetes placement, append-only attempt history,
  checkpoint continuity, and Grafana metrics all make the recovery visible.
- **Reproducible AWS infrastructure:** Terraform owns the dedicated VPC, EKS,
  managed capacity, data stores, image repositories, and workload roles.
- **Workload identity:** Pods use EKS IRSA for AWS access. Jenkins uses the
  AWS credential provider configured on its agent.

## Architecture

```mermaid
flowchart TB
    Client[Client / API consumer] --> API[FastAPI control plane]

    subgraph EKS[Amazon EKS]
        API --> DDB[(DynamoDB job state)]
        API --> K8s[Kubernetes API]
        Controller[Recovery controller] --> DDB
        Controller --> K8s
        K8s --> Spot[Spot worker Job]
        K8s --> OnDemand[On-Demand fallback Job]
        Spot -->|checkpoint| S3[(Amazon S3)]
        OnDemand -->|checkpoint / resume| S3
        API --> Metrics[/Prometheus metrics/]
        Prometheus[Prometheus] -->|scrapes| Metrics
        Grafana[Grafana] --> Prometheus
    end

    Terraform[Terraform AWS provisioning] --> EKS
    Drain[Node drain / Spot interruption] -->|SIGTERM| Spot
    Jenkins[Jenkins CI] --> ECR[Amazon ECR]
    Jenkins -->|tested chart + image digests| Git[main: deploy/release]
    Git --> Argo[Argo CD]
    Argo -->|deploy chart| EKS
```

## Real recovery demonstration

The AWS environment was rebuilt with Terraform on **2026-10-14**. Jenkins
passed 63 application/delivery tests, 7 Terraform tests, Helm validation, and
both image scans; Argo CD deployed the release successfully. A controlled Spot
node drain recovered a **100-million-record** job onto On-Demand and completed
it with an independently verified checksum. All three Terraform roots returned
no-change plans. See [the Terraform validation record](docs/terraform-validation.md)
and [the operating guide](docs/terraform.md).

The Terraform-managed demo was fully decommissioned on **2026-10-14**, including
its durable stores, images, and state bucket. See [the shutdown record](docs/history/terraform-shutdown-2026-10-14.md)
for deletion and account-verification results; use the operating guide to rebuild.
Runtime-only teardown normally preserves durable resources; this cleanup removed
them as well, with local validation evidence retained. The screenshots below
preserve the original
**2026-10-10** demonstration; its environment was shut down after validation and
again after the October 11 Jenkins/Argo CD checks.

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
4. SIGTERM stops new work, preserves the latest completed checkpoint, and
   returns a non-zero exit status so Kubernetes marks an interrupted Job as failed.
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
| AWS provisioning | Terraform, versioned S3 state with native locking |
| Container delivery | Docker, Jenkins, Trivy, Amazon ECR, Helm, Argo CD |
| Workload identity | EKS IRSA |
| Observability | Prometheus and Grafana |

## Repository map

```text
charts/cassian/          Helm chart, demo overlay, and Grafana dashboards
ci/                      Release snapshot publication and checks
deploy/argocd/           Argo CD application
deploy/monitoring/       Prometheus/Grafana stack values
deploy/release/          Tested chart snapshot and image digests on main
docs/                    Architecture, deployment records, runbooks, and evidence
infra/terraform/         Backend, durable foundation, and EKS runtime roots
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

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Git, and Helm
(the release promotion tests use temporary local Git repositories and render the
Helm chart).

```bash
uv sync --all-groups

AWS_ACCESS_KEY_ID=test \
AWS_SECRET_ACCESS_KEY=test \
AWS_SESSION_TOKEN=test \
AWS_EC2_METADATA_DISABLED=true \
uv run pytest

uv run ruff check .
EMBEDDED_WORKER_ENABLED=true uv run cassian
```

The test credentials are deliberately fake. The automated test suite uses
botocore stubs and does not contact AWS. The local server uses filesystem state
and an embedded worker; AWS and Kubernetes are not needed. If an EKS API port
forward already occupies port 8000, stop that forward before starting locally.
Copy `.env.example` to `.env` to customize local settings.

## Documentation

- [System architecture](docs/architecture.md)
- [Job lifecycle and safety invariants](docs/job-lifecycle.md)
- [Terraform provisioning and operations](docs/terraform.md)
- [Terraform deployment and recovery validation](docs/terraform-validation.md)
- [Current AWS demo configuration](docs/aws-demo-environment.md)
- [EKS recovery runbook](docs/demo.md)
- [Helm, Prometheus, and Grafana setup](docs/monitoring.md)
- [Jenkins and Argo CD delivery pipeline](docs/delivery.md)
- [Architecture decisions](docs/decisions/README.md)

## License

This repository is a portfolio and learning project. Add a license before
redistributing it or accepting external contributions.
