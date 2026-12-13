# Cassian

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Amazon EKS](https://img.shields.io/badge/Amazon-EKS-FF9900?logo=amazon-eks&logoColor=white)
![Terraform](https://img.shields.io/badge/Terraform-1.16-844FBA?logo=terraform&logoColor=white)
![Jenkins](https://img.shields.io/badge/Jenkins-CI-D24939?logo=jenkins&logoColor=white)
![Argo CD](https://img.shields.io/badge/Argo%20CD-GitOps-EF7B4D?logo=argo&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-alerts-E6522C?logo=prometheus&logoColor=white)

Cassian runs long batch jobs on cheap EC2 Spot capacity without losing work.

Spot instances cost less than On-Demand, but AWS can take them back at any
time. Cassian saves each job's progress to S3 after every chunk of work. When a
Spot node disappears, it relaunches the job from its last checkpoint, and after
a set number of interruptions it moves the job to On-Demand capacity.

Everything below was measured on Amazon EKS, on infrastructure built by
Terraform and released through Jenkins and Argo CD. Every number links to the
committed report that produced it.

- **No lost work.** One [Jenkins build](reports/ci/2026-12-11-jenkins-build-70.md)
  built, scanned and released the code, then passed all six failure drills
  against that release. After each fault a replacement worker was running in
  14.5 to 33.7 s, with no chunk lost or repeated.
- **Random kills, mid-chunk.** A chaos drill killed workers three times at
  random moments, each one mid-chunk, including a
  [Spot instance termination](reports/drills/2026-12-11-1006-chaos.md), and
  the final checksum still matched.
- **63% cheaper** worker compute than On-Demand on a month of NYC taxi trips
  when Spot was not interrupted ([report](reports/cost/2026-12-10-2234.md)).
- **Alerts reach a human.** A controller outage fired `CassianControllerDown`,
  and Alertmanager delivered it by email through Amazon SNS
  ([report](reports/alerts/2026-12-10-2336-controller-down.md)).

![Grafana recovery dashboard after the drill session](docs/images/results/grafana-recovery.png)

## Results

### Failure drills

Jenkins build [`cassian/main/70`](reports/ci/2026-12-11-jenkins-build-70.md)
ran lint, 124 tests, Terraform and Helm validation, the image build, a Trivy
gate and the release. It then waited for Argo CD to roll out the new images
and ran every drill against them:

| Failure injected mid-job | Replacement running after | Chunks lost or repeated | Result |
| --- | --- | --- | --- |
| [Spot instance terminated with no warning](reports/drills/2026-12-11-1022-node-termination.md) | 28.0 s, on On-Demand | 0 | Checksum matches |
| [Two-minute Spot notice](reports/drills/2026-12-11-1030-spot-notice.md) | 33.7 s, on On-Demand | 0 | Node Termination Handler drained the node; worker stopped on SIGTERM |
| [Spot node drained](reports/drills/2026-12-11-1024-spot-drain.md) | 24.9 s, on On-Demand | 0 | Checksum matches |
| [Worker Pod force-killed](reports/drills/2026-12-11-1026-pod-kill.md) | 27.7 s, on On-Demand | 0 | Checksum matches |
| [Controller restarted](reports/drills/2026-12-11-1028-controller-restart.md) | No replacement needed | 0 | Job untouched, no false recovery |
| [Three random mid-chunk kills](reports/drills/2026-12-11-1033-chaos.md) | 14.5 s, 22.5 s, 19.6 s | 0 | Moved to On-Demand after two Spot losses; checksum matches |

The chaos drill runs one 400,000,000-record job and, each time a worker is
running, kills it after a random 1 to 6 seconds: a Spot worker by terminating
its instance or force-deleting its Pod, an On-Demand worker by force-deleting
its Pod. In the [shell run](reports/drills/2026-12-11-1006-chaos.md) the
second kill terminated a Spot instance.

On the NYC taxi workload (68 files of January 2024 trips),
node-termination drills recovered in
[27.3 s](reports/drills/2026-12-10-2223-node-termination.md) and
[37.8 s](reports/drills/2026-12-11-0038-node-termination.md), and both outputs
were byte-identical to a single uninterrupted pass.

### Cost

Priced from measured runtime, the AWS Price List and Spot price history
(`m7i-flex.large`: $0.0958/h On-Demand, $0.035 to $0.036/h Spot), worker nodes
only:

| Run of the 68-file taxi job | Worker cost | Saving |
| --- | --- | --- |
| [On-Demand only](reports/cost/2026-12-10-2234.md) | $0.00586 | baseline |
| [Spot, not interrupted](reports/cost/2026-12-10-2234.md) | $0.00217 | **63%** |
| [Spot lost after 29 s, finished on On-Demand](reports/cost/2026-12-10-2233.md) | $0.00536 | 8.7% |
| [Spot lost after 20 s, finished on On-Demand](reports/cost/2026-12-11-0748.md) | $0.00553 | 5.8% |

The saving depends on when Spot is lost. Both interruptions came early, so
most of the job ran on On-Demand; a job interrupted later keeps more of its
Spot time.

### Alerting

With the controller scaled to zero, `CassianControllerDown` fired after its
5-minute window. Alertmanager published it to SNS through its IRSA role, and
SNS reported the email delivered with no failures
([report](reports/alerts/2026-12-10-2336-controller-down.md)).

![Grafana reliability dashboard](docs/images/results/grafana-reliability.png)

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
        NTH[Node Termination Handler] -->|drain on Spot notice| Spot
        Spot -->|checkpoint| S3[(S3 checkpoints)]
        OnDemand -->|resume| S3
        Prometheus[Prometheus] -->|scrape| API
        Prometheus --> Alertmanager[Alertmanager]
        Grafana[Grafana] --> Prometheus
    end
    Alertmanager --> SNS[Amazon SNS email]
    Terraform[Terraform] --> EKS
```

1. The API stores the job in DynamoDB and starts generation 1 as a Kubernetes
   Job on the Spot node group.
2. The worker processes the job in chunks and writes an immutable checkpoint to
   S3 after each one.
3. When AWS posts the two-minute Spot notice, the AWS Node Termination Handler
   drains the node. The worker gets SIGTERM, finishes its chunk and records
   the interruption.
4. If a worker disappears with no warning, the controller reads the Pod's
   `DisruptionTarget` condition, reason or exit code and records the
   interruption itself.
5. The controller starts the next generation from the last checkpoint. Once the
   job reaches its Spot interruption limit, the new generation runs on
   On-Demand.
6. Only the current generation can update the job, so a replaced worker that is
   still running cannot overwrite anything.

[Architecture](docs/architecture.md) covers the job lifecycle, the recovery
rules and the security model.

## Delivery pipeline

```mermaid
flowchart LR
    Commit[Commit on main] --> CI[Jenkins: lint, tests,<br>Terraform and Helm checks]
    CI --> Build[Build images]
    Build --> Scan[Trivy gate]
    Scan --> ECR[Push to ECR]
    ECR --> Release[Commit chart + digests<br>to deploy/release/]
    Release --> Argo[Argo CD syncs EKS]
    Argo --> Drills[Jenkins runs the drills<br>against the new release]
```

Jenkins never touches the cluster. It commits the tested chart and the image
digests to `deploy/release/`, and Argo CD deploys them. A release commit is
recognised and skipped, so a release never triggers another release.

<p align="center">
  <img src="docs/images/results/jenkins-build-70.png" alt="Jenkins build 70 with every stage passed" width="49%">
  <img src="docs/images/results/argocd-application.png" alt="Argo CD application synced and healthy" width="49%">
</p>

## Limits

- **The Spot notice is simulated.** This account has no AWS FIS
  subscription, so the `spot-notice` drill serves the notice through
  `amazon-ec2-metadata-mock` to the real Node Termination Handler
  ([ADR 0005](docs/decisions/0005-failure-drills.md)).
- **One job at a time.** No drill ran several jobs at once.
- **A laptop Jenkins.** The pipeline runs on a local Jenkins agent that uses
  the operator's AWS login.
- **A single instance type.** Every node is `m7i-flex.large`, one of the
  free-tier instance types, so the Spot node group cannot spread across
  instance types.

## Stack

| Area | Tools |
| --- | --- |
| Application | Python 3.12, FastAPI, Pydantic |
| Compute | Amazon EKS, Kubernetes Jobs, Spot and On-Demand managed node groups |
| State | DynamoDB (job records, versioned writes), S3 (immutable checkpoints) |
| Infrastructure | Terraform with separate state for bootstrap, foundation and runtime |
| CI | Jenkins, Ruff, pytest, Trivy, Amazon ECR |
| CD | Argo CD syncing a Helm chart from `deploy/release/` |
| Resilience | AWS Node Termination Handler, scripted failure drills, chaos drill |
| Identity | EKS IRSA, one role per component |
| Monitoring | Prometheus, Alertmanager, Grafana, Amazon SNS |

## Repository

```text
src/cassian/       API, controller, worker and their AWS and Kubernetes adapters
tests/             Behaviour tests with fake AWS and Kubernetes clients
charts/cassian/    Helm chart, alert rules and Grafana dashboards
infra/terraform/   Bootstrap, foundation and runtime roots
ci/                Release promotion and checks used by the Jenkinsfile
deploy/            Environment export, cluster bootstrap, Jenkins, Argo CD and Node Termination Handler setup
deploy/release/    Chart and image digests published by Jenkins for Argo CD
scripts/           Failure and chaos drills, cost report, dataset loader and output check
reports/           Drill, cost, alert and CI reports from AWS sessions
docs/              Architecture, operations, runbooks, evidence and decisions
```

## Run it

The [operations guide](docs/operations.md) covers building the environment
with Terraform, releasing with Jenkins and Argo CD, running the drills and
tearing everything down. Destroy the runtime after each session, because EKS
and EC2 bill while they exist.

Tests need no AWS account; they replace DynamoDB, S3 and Kubernetes with fakes,
and the credentials are deliberately fake:

```bash
uv sync --all-groups
AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_SESSION_TOKEN=test \
  AWS_EC2_METADATA_DISABLED=true uv run pytest
uv run ruff check .
```

## Documentation

- [Architecture](docs/architecture.md): components, job lifecycle, recovery
  rules, metrics and security.
- [Operations](docs/operations.md): build, release, drill and tear down.
- [Runbooks](docs/runbooks.md): what to do when each alert fires.
- [Evidence](docs/evidence.md): every AWS session, what it showed and what was
  destroyed.
- [Decisions](docs/decisions/README.md): architecture decision records.
- [What went wrong](docs/what-went-wrong.md): the bugs in the first version and
  how the project was upgraded.

## License

This is a portfolio project. Add a license before redistributing it or
accepting contributions.
