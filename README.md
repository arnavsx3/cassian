# Cassian

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Amazon EKS](https://img.shields.io/badge/Amazon-EKS-FF9900?logo=amazon-eks&logoColor=white)
![Terraform](https://img.shields.io/badge/Terraform-1.16-844FBA?logo=terraform&logoColor=white)
![Jenkins](https://img.shields.io/badge/Jenkins-CI-D24939?logo=jenkins&logoColor=white)
![Argo CD](https://img.shields.io/badge/Argo%20CD-GitOps-EF7B4D?logo=argo&logoColor=white)

Cassian runs long batch jobs on cheap EC2 Spot capacity without losing work.

Spot instances cost less than On-Demand, but AWS can take them back at any
time. Cassian saves each job's progress to S3 after every chunk of work. When a
Spot node disappears, it relaunches the job from its last checkpoint, and after
a set number of interruptions it moves the job to On-Demand capacity.

## Results

Measured on EKS on 2026-12-10, on an environment built by Terraform and
released through Jenkins and Argo CD. Each row links to its report.

| Failure injected mid-job | Replacement running after | Work lost or repeated | Result |
| --- | --- | --- | --- |
| [Spot instance terminated with no warning](reports/drills/2026-12-10-2202-node-termination.md) | 26.3 s, on On-Demand | 0 chunks | Checksum matches |
| [Same, on the NYC taxi workload](reports/drills/2026-12-10-2223-node-termination.md) (2.96 million trips) | 27.3 s, on On-Demand | 0 files | Output byte-identical to a single pass |
| [Spot node drained](reports/drills/2026-12-10-2208-spot-drain.md) | 26.7 s, on On-Demand | 0 chunks | Checksum matches |
| [Worker Pod force-killed](reports/drills/2026-12-10-2211-pod-kill.md) | 20.4 s, on On-Demand | 0 chunks | Checksum matches |
| [Controller restarted](reports/drills/2026-12-10-2214-controller-restart.md) | No replacement needed | 0 chunks | Job untouched, no false recovery |

Cost, priced from measured runtime, the AWS Price List and Spot price history
(`m7i-flex.large`: $0.0958/h On-Demand, about $0.036/h Spot):

| Run of the 68-file taxi job | Worker cost | Saving |
| --- | --- | --- |
| On-Demand only | $0.00586 | baseline |
| [Spot, not interrupted](reports/cost/2026-12-10-2234.md) | $0.00217 | **63%** |
| [Spot, interrupted 22 s in and finished on On-Demand](reports/cost/2026-12-10-2233.md) | $0.00536 | 8.7% |

The saving depends on when Spot is lost: an early interruption sends most of
the work to On-Demand. The [alert test](reports/alerts/2026-12-10-controller-down.md)
showed a controller outage firing `CassianControllerDown` and reaching SNS.

## How it works

```mermaid
flowchart TB
    Client[Client] --> API[API]
    subgraph EKS[Amazon EKS]
        API --> DDB[(DynamoDB job records)]
        API --> K8s[Kubernetes API]
        Controller[Controller] --> DDB
        Controller --> K8s
        K8s --> Spot[Worker Job on Spot]
        K8s --> OnDemand[Worker Job on On-Demand]
        Spot -->|checkpoint| S3[(S3 checkpoints)]
        OnDemand -->|resume| S3
        Prometheus[Prometheus] -->|scrape| API
        Grafana[Grafana] --> Prometheus
    end
    Terraform[Terraform] --> EKS
    Jenkins[Jenkins] -->|scanned images| ECR[Amazon ECR]
    Jenkins -->|chart + digests| Git[main: deploy/release]
    Git --> Argo[Argo CD]
    Argo --> EKS
```

1. The API stores the job in DynamoDB and starts generation 1 as a Kubernetes
   Job on the Spot node group.
2. The worker processes the job in chunks and writes an immutable checkpoint to
   S3 after each one.
3. When the Spot node goes away, the worker gets SIGTERM, finishes its chunk
   and records the interruption. If it gets no warning, the controller reads
   the Pod's status and records it instead.
4. The controller starts generation 2 from the last checkpoint. Once the job
   reaches its Spot interruption limit, the new generation runs on On-Demand.
5. Only the current generation can update the job, so a replaced worker that is
   still running cannot overwrite anything.

[Architecture](docs/architecture.md) covers the job lifecycle, the recovery
rules and the security model.

## What went wrong

The October demo only exercised the clean path: a graceful drain where the
worker always got SIGTERM. A code review in December found that the less tidy
paths were broken:

| Problem | Effect | Fix |
| --- | --- | --- |
| The controller rewrote every running job's status on startup | Every release marked live jobs as recovering and counted recoveries that never happened | Startup changes nothing; the reconciler recovers from Kubernetes state |
| Spot interruptions were detected from the Job's failure reason, which Kubernetes never sets to anything Spot-related | A node lost without a graceful drain was not counted, so the job never moved to On-Demand | Read the Pod's `DisruptionTarget` condition, reason and exit code |
| Spot interruptions used up the launch budget | A job allowed several interruptions failed before it reached On-Demand | Only failures spend the budget |
| A Pod waiting for a node counted as running | Capacity shortages caused a replacement every 90 s | Only a `Running` Pod is running; pending attempts time out after 10 minutes and move to On-Demand |
| Two controller replicas with no leader election | Both could recover the same attempt | One controller, `Recreate` rollouts |

All of these have tests. The [failure drills](docs/operations.md#failure-drills)
check them on a real cluster.

## Recovery, step by step

Screenshots from the first drain test, on 2026-10-10.

**One Spot node and two On-Demand nodes**, labelled by capacity type.

![EKS nodes labelled by capacity](docs/images/demo/01-cluster-capacity.png)

**Generation 1 runs on Spot** and has written 1,561 checkpoints.

<p align="center">
  <img src="docs/images/demo/02-spot-job-before-drain.png" alt="First-generation Kubernetes Job running on Spot" width="49%">
  <img src="docs/images/demo/03-spot-worker-before-drain.png" alt="First-generation worker Pod running on the Spot node" width="49%">
</p>

![Checkpointed job status before the drain](docs/images/demo/04-checkpoint-before-drain.png)

**The Spot node is drained.**

![Controlled drain of the Spot node](docs/images/demo/05-drain-spot-node.png)

**Generation 2 starts on On-Demand** and resumes from the last checkpoint.

<p align="center">
  <img src="docs/images/demo/06-fallback-job.png" alt="Failed Spot generation followed by running On-Demand generation" width="49%">
  <img src="docs/images/demo/07-fallback-worker.png" alt="Fallback worker running on an On-Demand node" width="49%">
</p>

![Combined recovery API output](docs/images/demo/08-recovery-api-output.png)

**Grafana shows the interruption and the recovery.**

![Cassian reliability dashboard](docs/images/demo/10-grafana-reliability.png)
![Cassian recovery dashboard](docs/images/demo/11-grafana-recovery.png)

## Stack

| Area | Tools |
| --- | --- |
| Application | Python 3.12, FastAPI, Pydantic |
| Compute | Amazon EKS, Kubernetes Jobs, Spot and On-Demand managed node groups |
| State | DynamoDB (job records, versioned writes), S3 (immutable checkpoints) |
| Infrastructure | Terraform with separate state for bootstrap, foundation and runtime |
| CI | Jenkins, Ruff, pytest, Trivy, Amazon ECR |
| CD | Argo CD syncing a Helm chart from `deploy/release/` |
| Identity | EKS IRSA, one role per component |
| Monitoring | Prometheus and Grafana |

## Repository

```text
src/cassian/       API, controller, worker and their AWS and Kubernetes adapters
tests/             Behaviour tests with fake AWS and Kubernetes clients
charts/cassian/    Helm chart and Grafana dashboards
infra/terraform/   Bootstrap, foundation and runtime roots
ci/                Release promotion and checks used by the Jenkinsfile
deploy/            Environment export, cluster bootstrap, Jenkins and Argo CD setup
deploy/release/    Chart and image digests published by Jenkins for Argo CD
docs/              Architecture, operations, evidence and decisions
```

## Tests

```bash
uv sync --all-groups
AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_SESSION_TOKEN=test \
  AWS_EC2_METADATA_DISABLED=true uv run pytest
uv run ruff check .
```

The tests replace DynamoDB, S3 and Kubernetes with fakes and never call AWS;
the credentials are deliberately fake.

## Documentation

- [Architecture](docs/architecture.md): components, job lifecycle, recovery
  rules, metrics and security.
- [Operations](docs/operations.md): build, release, drill and tear down.
- [Evidence](docs/evidence.md): what has been tested on AWS and what it showed.
- [Decisions](docs/decisions/README.md): architecture decision records.
- [Revamp plan](docs/cassian-revamp.md): the work that proves the remaining
  claims.

## License

This is a portfolio project. Add a license before redistributing it or
accepting contributions.
