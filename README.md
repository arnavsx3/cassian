# Cassian

**Risk-aware AWS Spot worker orchestration with durable checkpoint recovery.**

Cassian chooses an EC2 worker pool using placement strategies, runs a checkpointed workload, and recovers safely when a worker disappears. It is built as a learning project around a practical question:

> Is the cheapest Spot instance actually the cheapest choice once interruption and recovery cost are included?

Cassian answers that question in two ways:

- A deterministic simulator compares `CHEAPEST`, `RISK_AWARE`, and `ON_DEMAND` placement.
- A real AWS execution path launches Spot workers that persist state to S3, self-terminate, and can recover through replacement workers.

## Highlights

- Durable `JobView` records stored in filesystem or S3 checkpoints.
- SQS or in-memory job queues for local development.
- `CHEAPEST`, `RISK_AWARE`, and `ON_DEMAND` placement strategies.
- Workload eligibility filtering by vCPU, memory, and estimated runtime.
- Immutable worker deployments using Git-SHA ZIP artifacts in S3.
- IAM instance profiles instead of AWS keys on EC2 workers.
- Generation fencing and S3 ETag conditional writes to prevent stale workers from overwriting newer state.
- Bounded worker launch attempts and terminal `FAILED` / `ABANDONED` job states.
- Controller-based stale-worker and Spot interruption recovery.
- Streamlit operations dashboard for fleet state, placement, recovery, and estimated worker cost.
- Deterministic simulator CSV and JSON exports.

## Architecture

```text
                    +----------------------+
                    |  Streamlit Dashboard  |
                    |  localhost:8501       |
                    +----------+-----------+
                               |
                               | HTTP
                               v
+--------------+      +----------------------+      +------------------+
| Client / CLI | ---> | FastAPI Control Plane | ---> | Placement Engine |
+--------------+      | localhost:8000        |      | Risk-aware pick  |
                      +----+-------------+----+      +------------------+
                           |             |
                           |             |
                    +------v---+     +---v----------------+
                    | S3 State |     | EC2 Spot Launcher  |
                    | Job data |     | IAM instance role  |
                    +------+---+     +---+----------------+
                           ^             |
                           |             v
                           |      +-----------------------+
                           +------| EC2 Worker            |
                                  | Checkpointed workload |
                                  | Self-terminates       |
                                  +-----------+-----------+
                                              |
                                              v
                                       +------+------+
                                       | S3 Checkpoint|
                                       +-------------+

                    +----------------------+
                    | Recovery Controller  |
                    | Stale / interrupted  |
                    | worker replacement   |
                    +----------------------+
```

## Placement Strategies

| Strategy     | Decision rule                                              | Intended use          |
| ------------ | ---------------------------------------------------------- | --------------------- |
| `CHEAPEST`   | Lowest eligible Spot hourly price                          | Baseline comparison   |
| `RISK_AWARE` | Lowest expected total cost including interruption recovery | Default Spot strategy |
| `ON_DEMAND`  | Lowest eligible On-Demand price                            | Reliability baseline  |

Cassian uses this model for a Spot candidate:

```text
expected_cost =
    spot_compute_cost +
    interruption_probability * recovery_cost
```

The placement catalog is currently a curated, fixed demo dataset. It makes simulation deterministic and reproducible; it is not a live AWS pricing feed or an AWS interruption guarantee.

## Verified AWS Recovery Run

A real Spot recovery test was completed in `us-east-1`:

| Field                     | Result             |
| ------------------------- | ------------------ |
| Job                       | `JOB-57A2691B`     |
| Workload                  | 50,000,000 records |
| Checkpoints               | 1,000              |
| Forced worker termination | Yes                |
| Recovery count            | 1                  |
| Replacement generation    | 2                  |
| Final status              | `COMPLETED`        |
| Replacement instance      | Self-terminated    |

The worker resumed from the durable S3 checkpoint after the original Spot worker was manually terminated. This validates the full recovery path: checkpoint persistence, stale-worker detection, replacement launch, generation fencing, and completion.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- AWS CLI, only for AWS-backed runs
- An AWS account, only for S3/SQS/EC2 Spot execution
- PowerShell on Windows for the artifact publishing script

## Local Setup

```powershell
git clone <YOUR_REPOSITORY_URL>
cd cassian
uv sync --all-groups
Copy-Item .env.example .env
```

Run tests and linting:

```powershell
uv run pytest
uv run ruff check .
```

Start local mode:

```powershell
uv run cassian
```

The API is available at `http://127.0.0.1:8000`.

Create a local job:

```powershell
Invoke-RestMethod `
  -Method Post `
  -Uri "http://127.0.0.1:8000/jobs" `
  -ContentType "application/json" `
  -Body '{
    "total_records": 200000,
    "chunk_size": 50000
  }'
```

## Dashboard

Start the API first:

```powershell
uv run cassian
```

In a second terminal:

```powershell
uv run streamlit run src/cassian/dashboard/app.py
```

Open `http://localhost:8501`.

The dashboard reads only from the FastAPI control plane. It does not call AWS directly.

It shows:

- Fleet status and job counts
- Progress, checkpoint, recovery, and interruption totals
- Job-level placement decisions
- Worker generation and recovery history
- Planned placement cost and observed worker-cost estimates
- Simulator CSV/JSON uploads

> Observed worker cost is calculated from recorded worker runtime and the curated placement catalog rate. It is not an AWS billing statement and does not include EC2 bootstrap time.

## Simulator

Run the default deterministic comparison:

```powershell
uv run cassian-simulate
```

Export CSV results:

```powershell
uv run cassian-simulate `
  --jobs 1000 10000 100000 `
  --seed 42 `
  --output-format csv `
  --output-dir data/simulations
```

Export JSON for one job count:

```powershell
uv run cassian-simulate `
  --jobs 100000 `
  --seed 42 `
  --output-format json `
  --output-file data/simulations/simulation_100000.json
```

Upload a CSV or JSON export into the dashboard under **Simulator Comparison**.

## AWS EC2 Spot Mode

### 1. Create AWS resources

Cassian requires:

- An S3 bucket for durable job checkpoints and immutable worker artifacts.
- An SQS queue if using the SQS backend.
- A worker IAM role and instance profile.
- A default-VPC subnet and security group with outbound access.
- An Amazon Linux 2023 AMI or compatible AMI.

The worker IAM role should use least privilege:

- `s3:GetObject` and `s3:PutObject` for the checkpoint and artifact prefixes only.
- `sqs:ReceiveMessage` and `sqs:DeleteMessage` for the configured queue only, if SQS is used.

The local control-plane IAM identity needs:

- `ec2:RunInstances`
- `ec2:TerminateInstances`
- `ec2:DescribeInstances`
- `ec2:CreateTags`
- `iam:PassRole` for the worker role

### 2. Publish an immutable worker artifact

Commit the worker code first, then publish the exact commit:

```powershell
.\scripts\publish-worker-artifact.ps1 `
  -Bucket YOUR_CHECKPOINT_BUCKET `
  -Region us-east-1
```

The script prints an immutable URI like:

```text
s3://YOUR_CHECKPOINT_BUCKET/releases/cassian/GIT_SHA.zip
```

Set that full URI as `EC2_WORKER_ARTIFACT_S3_URI` in `.env`.

The EC2 UserData bootstrap process:

1. Writes non-secret worker configuration.
2. Installs `uv` and `unzip`.
3. Downloads the exact Git-SHA artifact from S3.
4. Runs `uv sync --frozen --no-dev`.
5. Starts `cassian-worker`.
6. Shuts the instance down on worker exit or bootstrap failure.

### 3. Configure `.env`

Copy `.env.example` to `.env` and fill the EC2-specific values.

```powershell
Copy-Item .env.example .env
```

Never commit `.env`, AWS credentials, bucket names tied to your account, account IDs, or subnet/security-group IDs.

### 4. Start the API

```powershell
uv run cassian
```

For an ordinary EC2 job, the API launches the selected worker directly. The worker processes the job, persists S3 checkpoints, and self-terminates when finished.

### 5. Start the recovery controller only when needed

```powershell
uv run cassian-controller
```

The controller checks for interrupted or stale EC2 workers and launches replacements. Do not run it against old unfinished development jobs until those records have been explicitly marked `ABANDONED` or `FAILED`.

## Safety Model

Cassian is designed to avoid unattended or duplicate worker behavior:

- **Immutable artifacts:** workers run a specific committed Git revision, not `latest`.
- **IAM roles:** EC2 workers receive AWS access through an instance profile, not hardcoded API keys.
- **Self-termination:** worker instances terminate after success, failure, or bootstrap failure.
- **Launch limits:** jobs stop retrying after `MAX_WORKER_LAUNCH_ATTEMPTS`.
- **Terminal states:** `FAILED` and `ABANDONED` jobs are never recovered automatically.
- **Generation fencing:** replaced workers cannot update the job after a newer generation exists.
- **Conditional S3 writes:** ETag preconditions reject concurrent stale updates.
- **Recovery controller:** stale or interrupted workers are replaced only through durable job state.

Check active Cassian-managed instances:

```powershell
aws ec2 describe-instances `
  --region us-east-1 `
  --filters `
    "Name=tag:CassianManaged,Values=true" `
    "Name=instance-state-name,Values=pending,running,stopping,stopped" `
  --query "Reservations[].Instances[].[InstanceId,State.Name,InstanceType,Tags[?Key=='CassianJobId']|[0].Value]" `
  --output table
```

No rows means no active Cassian-managed EC2 instances.

## API Endpoints

| Method | Endpoint                 | Purpose                                    |
| ------ | ------------------------ | ------------------------------------------ |
| `GET`  | `/health`                | Health check                               |
| `POST` | `/jobs`                  | Submit a workload                          |
| `GET`  | `/jobs`                  | List durable jobs                          |
| `GET`  | `/jobs/{job_id}`         | Get a job                                  |
| `POST` | `/jobs/{job_id}/abandon` | Stop recovery for an unfinished job        |
| `GET`  | `/system/runtime`        | Active backend and execution configuration |
| `GET`  | `/system/overview`       | Fleet metrics for the dashboard            |

## Repository Layout

```text
src/cassian/
├── api/            FastAPI routes
├── controller/     EC2 dispatch and recovery controller
├── core/           Settings and AWS client construction
├── dashboard/      Streamlit operations dashboard
├── domain/         Job state and API models
├── infra/          S3/filesystem checkpoints and queues
├── placement/      Catalog, strategies, cost model, simulator
├── services/       Durable job state and fleet observability
├── workers/        Worker runner and IMDS interruption monitor
└── workloads/      Checkpointed deterministic workload

scripts/
└── publish-worker-artifact.ps1

tests/
└── Unit and integration-style test coverage
```

## Limitations and Next Improvements

- Pricing and interruption data is a curated static dataset, not live AWS market data.
- Observed worker cost excludes EC2 boot time and is not a substitute for AWS Cost Explorer.
- The dashboard is a local read-only operations view; it has no authentication or multi-user access control.
- The controller has been tested with forced worker termination. Natural Spot interruption behavior can vary by AWS capacity conditions.
- Production deployment would add centralized logging, metrics, alarms, authentication, and infrastructure-as-code.

## Commands

```powershell
uv run pytest
uv run ruff check .
uv run cassian
uv run cassian-controller
uv run cassian-simulate
uv run streamlit run src/cassian/dashboard/app.py
```
