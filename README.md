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

- **No lost work.** The latest [Jenkins run](reports/ci/2026-12-11-jenkins-build-70.md)
  passed all six failure scenarios, including the handler-driven notice test
  and a chaos job with [three mid-chunk kills](reports/drills/2026-12-11-1033-chaos.md). Its replacement workers came up
  in [14.5 to 33.7 s](reports/ci/2026-12-11-jenkins-build-70.md), with no
  missing or repeated chunks. Earlier Spot termination runs also passed
  ([evidence](docs/evidence.md)).
- **63% cheaper** worker compute than On-Demand on a 3-million-trip NYC taxi
  job when Spot was not interrupted ([report](reports/cost/2026-12-10-2234.md)).
- **Alerts reach a human.** A controller outage fired `CassianControllerDown`,
  and Alertmanager delivered it by email through Amazon SNS.

![Grafana recovery dashboard after the drill session](docs/images/results/grafana-recovery.png)

## Results

### Failure drills

Jenkins build [`cassian/main/70`](reports/ci/2026-12-11-jenkins-build-70.md)
built, scanned and released the code, waited for Argo CD to roll out the
release, then passed all six failure scenarios. The earlier four-scenario run
is recorded in [build 53](reports/ci/2026-12-10-jenkins-build-53.md).

| Failure injected mid-job | Replacement running after | Chunks lost or repeated | Result |
| --- | --- | --- | --- |
| [Spot instance terminated with no warning](reports/drills/2026-12-10-2359-node-termination.md) | 38.5 s, on On-Demand | 0 | Checksum matches |
| [Spot node drained](reports/drills/2026-12-11-0002-spot-drain.md) | 16.9 s, on On-Demand | 0 | Checksum matches |
| [Worker Pod force-killed](reports/drills/2026-12-11-0004-pod-kill.md) | 32.6 s, on On-Demand | 0 | Checksum matches |
| [Controller restarted](reports/drills/2026-12-11-0006-controller-restart.md) | No replacement needed | 0 | Job untouched, no false recovery |
| [Notice delivered through the handler's metadata mock](reports/drills/2026-12-11-1030-spot-notice.md) | 33.7 s, on On-Demand | 0 | Handler drained the node; worker stopped on SIGTERM |
| [Three random mid-chunk worker kills](reports/drills/2026-12-11-1033-chaos.md) | 14.5 s, 22.5 s, 19.6 s | 0 | All kills recovered; checksum matches |

On the January 2024 NYC taxi workload, node-termination drills recovered in
[27.3 s](reports/drills/2026-12-10-2223-node-termination.md) and
[37.8 s](reports/drills/2026-12-11-0038-node-termination.md), and both outputs
were byte-identical to a single uninterrupted pass. The other two suite runs
are listed in the [evidence log](docs/evidence.md).

### Cost

Priced from measured runtime, the [AWS Price List and Spot price history](reports/cost/2026-12-10-2234.md)
(`m7i-flex.large`: $0.0958/h On-Demand, $0.035 to $0.036/h Spot), worker nodes only:

| Run of the 68-file taxi job | Worker cost | Saving |
| --- | --- | --- |
| [On-Demand only](reports/cost/2026-12-10-2234.md) | $0.00586 | baseline |
| [Spot, not interrupted](reports/cost/2026-12-10-2234.md) | $0.00217 | **63%** |
| [Spot lost after 29 s, finished on On-Demand](reports/cost/2026-12-10-2233.md) | $0.00536 | 8.7% |
| [Spot lost after 20 s, finished on On-Demand](reports/cost/2026-12-11-0748.md) | $0.00553 | 5.8% |

The saving depends on when Spot is lost. Both interruptions came early, so
most of the job ran on On-Demand; the earlier one saved less. A job
interrupted later keeps more of its Spot time.

### Alerting

With the controller scaled to zero, `CassianControllerDown` fired after its
[5-minute window](reports/alerts/2026-12-10-2336-controller-down.md). Alertmanager published it to SNS through its IRSA role, and
SNS reported the email delivered with no failures
([report](reports/alerts/2026-12-10-2336-controller-down.md)).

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
  <img src="docs/images/results/jenkins-build-70.png" alt="Jenkins build 70 stages succeeded" width="49%">
  <img src="docs/images/results/argocd-application.png" alt="Argo CD application synced and healthy" width="49%">
</p>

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

All of these have tests, and the drills above check them on a real cluster.
Running the drills also found problems of its own, such as a Trivy gate
failure, an Alertmanager route error and a dropped port forward; the
[evidence log](docs/evidence.md) lists them.

## Limits

- **No real Spot interruption notice.** The `spot-notice` drill serves a
  simulated two-minute notice through `amazon-ec2-metadata-mock`, then checks
  that the real Node Termination Handler drains the node and the worker stops
  on SIGTERM ([report](reports/drills/2026-12-11-1030-spot-notice.md)). AWS
  FIS needs a subscription this account does not have, so the notice is not
  delivered by AWS ([ADR 0007](docs/decisions/0007-instance-termination-instead-of-fis.md)).
- **One job at a time.** No drill ran several jobs at once.
- **A laptop Jenkins.** The pipeline runs on a local Jenkins agent that uses
  the operator's AWS login.
- **A single instance type.** The free tier allows only `m7i-flex.large`, so
  the Spot node group cannot spread across instance types.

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
| Monitoring | Prometheus, Alertmanager, Grafana, Amazon SNS |

## Repository

```text
src/cassian/       API, controller, worker and their AWS and Kubernetes adapters
tests/             Behaviour tests with fake AWS and Kubernetes clients
charts/cassian/    Helm chart, alert rules and Grafana dashboards
infra/terraform/   Bootstrap, foundation and runtime roots
ci/                Release promotion and checks used by the Jenkinsfile
deploy/            Environment export, cluster bootstrap, Jenkins and Argo CD setup
deploy/release/    Chart and image digests published by Jenkins for Argo CD
scripts/           Failure drills, cost report, dataset loader and output check
reports/           Drill, cost, alert and CI reports from AWS sessions
docs/              Architecture, operations, evidence and decisions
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
- [Revamp plan](docs/cassian-revamp.md): the work that produced these results.

<details>
<summary>The first recovery demonstration, October 2026</summary>

Screenshots from the first drain test on a manually built cluster. A worker
ran on Spot, wrote checkpoints, and resumed on On-Demand after the Spot node
was drained.

![EKS nodes labelled by capacity](docs/images/demo/01-cluster-capacity.png)

<p align="center">
  <img src="docs/images/demo/02-spot-job-before-drain.png" alt="First-generation Kubernetes Job running on Spot" width="49%">
  <img src="docs/images/demo/03-spot-worker-before-drain.png" alt="First-generation worker Pod running on the Spot node" width="49%">
</p>

![Controlled drain of the Spot node](docs/images/demo/05-drain-spot-node.png)

<p align="center">
  <img src="docs/images/demo/06-fallback-job.png" alt="Failed Spot generation followed by running On-Demand generation" width="49%">
  <img src="docs/images/demo/07-fallback-worker.png" alt="Fallback worker running on an On-Demand node" width="49%">
</p>

![Combined recovery API output](docs/images/demo/08-recovery-api-output.png)

</details>

## License

This is a portfolio project. Add a license before redistributing it or
accepting contributions.
