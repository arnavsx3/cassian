# Operations

How to build the AWS environment, release Cassian, run a recovery drill and
tear it all down. Every step creates or deletes real AWS resources; EKS, EC2,
public IPv4 addresses, logs and storage are billed while they exist.

## What gets built

| Terraform root | Resources | Lifetime |
| --- | --- | --- |
| `bootstrap` | S3 state bucket `cassian-terraform-ACCOUNT-REGION` (versioned, encrypted, TLS-only, `prevent_destroy`) | Kept across rebuilds |
| `foundation` | DynamoDB `cassian-jobs` (on-demand, 35-day PITR, deletion protection), checkpoint bucket, ECR `cassian-api` and `cassian-worker` (immutable tags) | Kept across runtime teardown |
| `runtime` | Dedicated VPC with two public subnets and no NAT gateway, EKS `cassian-demo`, node groups, add-ons, control-plane logs, IAM and IRSA roles | Rebuilt per session |

The runtime creates two node groups of `m7i-flex.large` instances. The
On-Demand group (`cassian-on-demand`, 2 nodes) is labelled
`cassian.io/capacity=on-demand`. The Spot group (`cassian-spot`, 1 node) is
labelled `cassian.io/capacity=spot` and tainted `cassian.io/spot=true:NoSchedule`.
The public EKS endpoint accepts only the CIDRs in `public_access_cidrs`.

## Prerequisites

- Terraform 1.16.6 (AWS provider 6.68.0 is locked), AWS CLI, Python 3.12+,
  `uv`, Helm, Docker, kubectl, Trivy 0.75.0 and `gh`.
- An AWS login: run `aws login`, then check the account with
  `aws sts get-caller-identity`.
- Each Terraform root needs an ignored `local.auto.tfvars.json`, for example
  `{"account_id":"123456789012","region":"us-east-1"}`. The runtime also needs
  `public_access_cidrs` and the foundation output (see below); its
  `terraform.tfvars.example` lists every field.

All authenticated Terraform commands go through `deploy/aws/terraform.py`. It
uses a temporary AWS profile with a refreshable credential process, so long EKS
applies do not fail when short-lived credentials expire. Never put credentials
in backend or variable files.

## Build the environment

**1. Bootstrap the state bucket.** It starts with local state:

```bash
python3 deploy/aws/terraform.py bootstrap init
python3 deploy/aws/terraform.py bootstrap plan -out=bootstrap.tfplan
python3 deploy/aws/terraform.py bootstrap apply bootstrap.tfplan
```

Copy `infra/terraform/bootstrap/backend.tf.example` to `backend.tf` (ignored by
Git) and migrate the state into the new bucket:

```bash
python3 deploy/aws/terraform.py bootstrap init -migrate-state \
  -backend-config=bucket=cassian-terraform-ACCOUNT-REGION \
  -backend-config=key=bootstrap/terraform.tfstate \
  -backend-config=region=us-east-1 \
  -backend-config=encrypt=true -backend-config=use_lockfile=true
```

To receive alert emails, set `alert_email` in the runtime input and accept the
confirmation email AWS sends after the runtime apply.

Initialise `foundation` and `runtime` with the same options and the keys
`demo/foundation.tfstate` and `demo/runtime.tfstate`.

**2. Apply the foundation:**

```bash
python3 deploy/aws/terraform.py foundation plan -out=foundation.tfplan
python3 deploy/aws/terraform.py foundation apply foundation.tfplan
python3 deploy/aws/terraform.py foundation output -json deployment
```

Copy that JSON object into the runtime input's `foundation` field. The runtime
rejects a foundation from another account, region or schema version.

**3. Apply the runtime.** Review the plan for unexpected replacements first:

```bash
python3 deploy/aws/terraform.py runtime plan -out=runtime.tfplan
python3 deploy/aws/terraform.py runtime apply runtime.tfplan
```

**4. Export the environment** for Helm and the bootstrap helper:

```bash
mkdir -p .cassian-local
python3 deploy/aws/terraform.py runtime output -json deployment > .cassian-local/runtime-output.json
python3 deploy/aws/environment.py \
  --input .cassian-local/runtime-output.json --account-id ACCOUNT \
  --values charts/cassian/values-cassian-demo.yaml \
  --environment .cassian-local/environment.json
aws eks update-kubeconfig --name cassian-demo --region us-east-1
```

The exporter checks the account, region, cluster context, roles and bucket
prefix, and refuses unknown fields so nothing secret can slip into the values
file. Commit the regenerated `values-cassian-demo.yaml` if it changed.

**5. Install monitoring, Argo CD and the Node Termination Handler**
(`kube-prometheus-stack` 92.3.0, Argo CD v3.5.4 and
`aws-node-termination-handler` chart 0.27.7):

```bash
python3 deploy/bootstrap-cluster.py monitoring
python3 deploy/bootstrap-cluster.py argocd
python3 deploy/bootstrap-cluster.py node-termination-handler
```

The Node Termination Handler runs in IMDS mode on the Spot node group only.
When the instance metadata posts the two-minute Spot interruption notice, it
cordons and drains the node, so the worker gets SIGTERM and stops after its
current chunk.

The helper runs every command against the exported cluster context. It creates
the Grafana admin Secret and an Argo CD repository Secret from your `gh` login;
neither enters Git.

## Release with Jenkins and Argo CD

### Jenkins setup

The `Jenkinsfile` runs as the `cassian` Multibranch Pipeline on a local Jenkins
(port 8080) with one inbound agent, `cassian-local`, which runs as the operator
and uses the operator's Docker access and AWS login. To create the pipeline,
the agent and the `cassian-github` credential, save a Jenkins admin API token
to a private file and run:

```bash
python3 deploy/jenkins/configure.py --token-file ~/.config/jenkins/cassian-token
```

Start the agent in its own terminal from the repository root:

```bash
java -jar .cassian-local/agent.jar \
  -url http://localhost:8080/ \
  -secret @.cassian-local/agent-secret \
  -name cassian-local -webSocket \
  -workDir "$PWD/.cassian-local/agent"
```

The local agent builds images with `--build-network host`, because large
package downloads timed out through Docker's bridge network on the operator's
connection.

### Pipeline

| Stage | What it does |
| --- | --- |
| Checkout, Install dependencies | `uv sync --all-groups --frozen` |
| Lint, Test | Ruff and pytest; tests use fakes and never call AWS |
| Validate Terraform | Formatting, backend-free validation and mocked plan tests for all three roots |
| Validate Helm | Lint and render the chart with the environment values |
| Build images | Build the API and worker images, labelled with the source commit |
| Scan images | Trivy; fails on HIGH or CRITICAL vulnerabilities that have a fix |
| Publish images | Push to ECR and resolve the digests |
| Update Argo CD release | Commit the tested chart and digests to `deploy/release/` on `main` |

The release stages run only on `main` with `RELEASE_ENABLED` ticked; untick it
in **Build with Parameters** for a check-only build. Other parameters set the
ECR region and repository names, the Helm values file and the GitHub
credential.

Jenkins never deploys to the cluster itself. Its release commit changes only
`deploy/release/`, and `ci/is-release-commit.sh` recognises such commits so they
do not trigger another release. Promotion refuses to publish if `main` has moved
past the tested commit.

### Argo CD

After the first successful release, install the Application once:

```bash
python3 deploy/bootstrap-cluster.py application
```

Argo CD renders `deploy/release/chart` with `values-environment.yaml` and
`values-release.yaml` (the image digests) and syncs automatically to the
`cassian` namespace. Pruning and self-heal are off. Check that the Application
reports `Synced` and `Healthy`.

## Access

```bash
export CASSIAN_CONTEXT=$(python3 -c 'import json; print(json.load(open(".cassian-local/environment.json"))["cluster_context"])')
kubectl --context "$CASSIAN_CONTEXT" -n cassian port-forward svc/cassian-cassian-api 8000:8000
kubectl --context "$CASSIAN_CONTEXT" -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80
kubectl --context "$CASSIAN_CONTEXT" -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090:9090
kubectl --context "$CASSIAN_CONTEXT" -n argocd port-forward svc/argocd-server 8081:443
```

Run each forward in its own terminal. Grafana and Argo CD use the user `admin`;
read the passwords from their Secrets:

```bash
kubectl --context "$CASSIAN_CONTEXT" -n monitoring get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d
kubectl --context "$CASSIAN_CONTEXT" -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d
```

Check that `curl -fsS http://127.0.0.1:8000/health` returns `{"status":"ok"}`
and that Prometheus shows the Cassian API target as up.

## Load the trip dataset

The `trip_aggregation` workload reads NYC Yellow Taxi trips from S3. Load one
month (about 3 million rows, 60 files of 50,000 rows) into the data bucket:

```bash
uv run --with pyarrow python scripts/prepare_dataset.py --months 2024-01
```

Check a finished job's output against a single pass over the same files:

```bash
uv run python scripts/verify.py JOB-1234ABCD
```

## Failure drills

`scripts/drill.py` runs one failure scenario against the live cluster and
writes a report to `reports/drills/<date>-<scenario>.md` and `.json`:

| Scenario | Failure injected |
| --- | --- |
| `node-termination` | The Spot node's EC2 instance is terminated with no warning, the worst case of a Spot reclaim |
| `spot-drain` | `kubectl drain` of the Spot node running the worker (uncordoned afterwards) |
| `pod-kill` | The worker Pod is force-deleted with no grace period, so the worker gets no chance to record anything |
| `controller-restart` | The controller Deployment is restarted while the job runs |
| `spot-notice` | A fake two-minute Spot interruption notice is served to the Node Termination Handler by `amazon-ec2-metadata-mock`; the handler must drain the node and the worker must stop on SIGTERM |
| `chaos` | Workers are killed at random moments, mid-chunk, until the job has been hit several times (`scripts/chaos.py`) |

Each drill waits for a schedulable Spot node, opens its own port forward to the
API, submits a `spot_preferred` job that allows one Spot interruption, waits
for five checkpoints, then injects the failure and waits for the job to finish.
It then reads the job record and lists the job's checkpoints in S3.

The report records the time from the fault to the replacement being requested
and to it running, chunks processed twice, chunks missing, Spot and On-Demand
runtime, and the final checksum compared with one computed locally from record
zero. An interruption drill passes when the job completes with every chunk
present, exactly one replacement, on On-Demand, resumed from a checkpoint, and
a matching checksum. The controller-restart drill passes when the job completes
with no replacement and no recovery counted.

```bash
uv run python scripts/drill.py spot-drain
uv run python scripts/drill.py all
uv run python scripts/drill.py node-termination --workload trip_aggregation \
  --dataset nyc-yellow-2024-01 --chunk-delay 3
```

For `trip_aggregation` the drill runs `scripts/verify.py` instead of the
checksum comparison. `--chunk-delay` pauses between files so the 68-file job
lasts long enough to interrupt.

**spot-notice.** Before the job starts, the drill runs the metadata mock in
`kube-system` with no notice due and points the handler at it
(`instanceMetadataURL`). At the fault it restarts the mock with the notice due
20 seconds later, and measures when the handler cordons the node. Afterwards it
points the handler back at the real IMDS, deletes the mock and uncordons the
node. The drill also checks that the worker, not the controller, recorded the
interruption, which shows the SIGTERM path ran. AWS does not accept
`aws.ec2` events through EventBridge `PutEvents`, so the mock is the closest
test of the notice without FIS.

**chaos.** One checksum job of 400,000,000 records in 20,000,000-record chunks
runs with no pause between chunks, so the worker is almost always inside a
chunk. Each time a worker is running, the drill waits a random 1 to 6 seconds
and kills it: a Spot worker by terminating its instance or force-deleting its
Pod, an On-Demand worker only by force-deleting its Pod, because those nodes
also run the API, the controller and monitoring. A kill that lands after its
attempt has ended is dropped and noted in the report. The job allows two Spot
interruptions, so later generations run on On-Demand. The report lists each
kill with the work in flight and the replacement time, and the random seed:

```bash
uv run python scripts/drill.py chaos --faults 3 --seed 7
```

AWS FIS was the first choice for sending a real Spot interruption, but this
account has no FIS subscription, so `node-termination` terminates the instance
directly with the operator's credentials
([ADR 0007](decisions/0007-instance-termination-instead-of-fis.md)).

To run drills from Jenkins, use **Build with Parameters**, tick `RUN_DRILLS`
and choose `DRILL_SCENARIO`. Untick `RELEASE_ENABLED` to drill the release
that is already deployed. With it ticked, the build releases first and the
drills wait, up to 15 minutes, until Argo CD has rolled out the new API digest
(`--release-digest`). The drill stage runs even when the head of `main` is a
Jenkins release commit, which skips the other stages. The build archives the
reports; copy them from the agent workspace
(`.cassian-local/agent/workspace/cassian_main/reports/drills/`) into
`reports/drills/` and commit them to keep them.

## Cost comparison

Run the same trip job twice, once `on_demand_only` and once `spot_preferred`
with a `node-termination` drill, then price both:

```bash
uv run python scripts/cost_report.py --on-demand JOB-AAAA --spot JOB-BBBB
```

The script reads both job records, prices each attempt's measured runtime at
the On-Demand rate from the AWS Price List API or at the mean Spot price over
the attempt's window, and writes `reports/cost/<date>.md` with the saving. It
counts worker node time only; the control plane, system nodes and storage are
the same for both runs.

## Tear down

Finish or abandon running jobs, stop the port forwards and the Jenkins agent,
then destroy the runtime:

```bash
python3 deploy/aws/terraform.py runtime plan -destroy -out=runtime-destroy.tfplan
python3 deploy/aws/terraform.py runtime apply runtime-destroy.tfplan
```

This removes EKS, the nodes, the VPC, the logs and the IAM roles. The
foundation and state bucket remain, so the next rebuild reuses the job table,
checkpoints and images. Storage, PITR and ECR images still cost a little while
they exist.

For a full cleanup, first set `data_deletion_protection=false` in the
foundation and apply that change alone. Then empty the checkpoint bucket (all
versions and delete markers) and both ECR repositories, and destroy the
foundation. Retiring the state bucket needs a state migration and a separate,
reviewed removal of its `prevent_destroy` guard. Never hand-delete
Terraform-owned resources.

## If an apply is interrupted

If an apply loses its backend or credentials, keep any `errored.tfstate` and
the current remote state. Confirm the apply has exited and nobody else is
running against that state, then release the stale lock with `force-unlock` and
push the recovered state with `state push errored.tfstate`, without overriding
the serial or lineage checks. Check the real AWS resource before resuming: an
EKS cluster that finished creating may be marked tainted, and should be
untainted only after confirming it is healthy. Then make a fresh plan.
