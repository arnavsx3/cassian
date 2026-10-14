# Delivery pipeline

Jenkins handles CI and image publication. Argo CD handles CD using the existing
Helm chart. EKS, ECR, DynamoDB, S3, and the application's workload identities
are provisioned separately through [Terraform](terraform.md); this pipeline does not provision infrastructure.

## Jenkins stages

The root `Jenkinsfile` defines a Multibranch Pipeline:

1. Checkout the source commit.
2. Install locked dependencies with `uv sync --all-groups --frozen`.
3. Run Ruff.
4. Run pytest and publish its JUnit report. Tests use fake AWS credentials.
5. Validate Terraform and run mocked infrastructure tests without AWS access.
6. Lint and render the base, production, and selected environment Helm values.
7. On `main`, when `RELEASE_ENABLED` is true, build the API and worker images.
8. Scan both local images with Trivy.
9. Push the scanned images to ECR and resolve their registry digests.
10. Publish the tested chart, environment values, and both image digests together
   to `deploy/release/` on `main`.

Stages run sequentially. A failed verification, scan, or push prevents release
promotion. Jenkins does not run `helm upgrade` or deploy to EKS.

The Trivy scan fails on
HIGH or CRITICAL vulnerabilities with an available fix (`--ignore-unfixed`).
Both images must pass before either is published. Keep the agent's Trivy version
fixed and review upgrades.

## Jenkins setup

Use a Linux agent with Python 3.12+, uv, Git, Helm, Docker with a working daemon,
the AWS CLI, and Trivy installed. Use a standard Jenkins installation with
Pipeline, Git, GitHub Branch Source, Credentials Binding, and JUnit plugins.

For this local demo, the installed Jenkins service listens on port 8080. The
`cassian-local` inbound agent runs as the operator and uses the operator's
existing Docker access and AWS login session. The Jenkins service account does
not need a copy of AWS credentials. Install Trivy `0.75.0` in the operator's
`~/.local/bin` and keep that version fixed for this demo.

The agent also needs Terraform **1.16.6** for infrastructure verification.

Configure the installed Jenkins after saving a Jenkins administrator API token
in a private local file:

```bash
python3 deploy/jenkins/configure.py --token-file /path/to/jenkins-token
```

This creates the `cassian` Multibranch Pipeline and the `cassian-local` agent,
and binds the existing `gh` login as the `cassian-github` Jenkins credential.
It indexes `main` and origin PRs every two minutes. Agent runtime files and its
secret are ignored under
`.cassian-local/`. Re-run the command after a reboot to reconnect the agent.
The mobile-hotspot demo agent uses `--build-network host`: large package
transfers through Docker's bridge timed out while the same host-network
transfer succeeded. This option sets `CASSIAN_DOCKER_BUILD_NETWORK` only on the
local agent. Other agents retain Docker's default build network unless explicitly
configured. Reconfiguration without the flag preserves the agent's setting.
Refresh the operator's AWS login when it expires. The agent must be online for
builds to run.

Create a Multibranch Pipeline for `https://github.com/arnavsx3/cassian.git`, using
the root `Jenkinsfile`, and enable discovery of `main` and pull requests.
Use a GitHub webhook or periodic branch indexing to trigger builds. Configure
the Git tool as `Default` for the Git credential binding.

The agent needs an existing AWS credential provider that can publish to ECR
(for example, an attached instance role). AWS credentials stay outside the
repository. Configure a Jenkins username/password credential named
`cassian-github`, with the GitHub username and a token as the password, to allow
the release stage to push to this repository. This credential is bound only
during release publication. Use Jenkins' trusted-source policy for fork PRs;
do not run untrusted pipelines on an agent with publishing credentials.

The pipeline parameters are:

| Parameter | Default | Purpose |
| --- | --- | --- |
| `RELEASE_ENABLED` | `true` | Enable image publication and release promotion on `main`; disable for verification only. |
| `AWS_REGION` | `us-east-1` | Region of the existing ECR repositories. |
| `ECR_API_REPOSITORY` | `cassian-api` | API/controller repository name. |
| `ECR_WORKER_REPOSITORY` | `cassian-worker` | Worker repository name. |
| `HELM_VALUES_FILE` | `charts/cassian/values-cassian-demo.yaml` | Non-secret environment values. |
| `GITHUB_CREDENTIALS_ID` | `cassian-github` | Repository write credential. |

The AWS account ID is read from the agent's current AWS identity. Provision the
resources using [Terraform operations](terraform.md) before
releasing to a deleted environment, or select values for another existing one.

Successful `main` builds publish releases by default. PR builds run verification
only. Use **Build with Parameters** and disable `RELEASE_ENABLED` for a manual
verification-only build.

## Argo CD deployment

After the restored cluster's nodes are ready, install the existing monitoring
stack and Argo CD using the pinned versions (`92.3.0` and `v3.5.4`):

```bash
python3 deploy/bootstrap-cluster.py monitoring
python3 deploy/bootstrap-cluster.py argocd
```

The installer uses the operator's existing `gh` login to configure a Kubernetes
repository Secret for this private GitHub repository. Secrets never enter Git.
Then complete one successful Jenkins release to populate `deploy/release/` on
`main`. Apply the Application once:

```bash
python3 deploy/bootstrap-cluster.py application
```

It follows `main` at `deploy/release/chart`, where `ci/promote-release.sh` publishes
the tested snapshot alongside the application source:

```text
deploy/release/
  chart/                      Validated copy of charts/cassian
    values-environment.yaml   Selected non-secret environment values
    values-release.yaml       API/controller and worker image digests
  SOURCE_COMMIT               Source revision that produced the release
```

Argo CD renders the chart with production, environment, then release values.
It automatically syncs new releases into the `cassian` namespace. The API and
controller share the API digest, and new worker Jobs use the worker digest.
Cassian continues to manage individual worker Jobs. Automatic pruning and
live-state self-healing are not enabled. Source chart edits do not change this
snapshot until Jenkins has verified them and published the images.

The repository has one branch: `main`. Jenkins pushes a normal fast-forward
commit that changes only `deploy/release/`. When Jenkins discovers its own release
commit, `ci/is-release-commit.sh` checks the author, parent source revision, and
changed paths, then skips verification and publication. This prevents a build
loop. Mixed source/release edits, manual snapshot edits, and merge commits run CI
normally. Promotion fails if `main` has advanced beyond the tested source; it
does not force-push or overwrite a newer change. The newer source build can
publish its own release.

Check the Application in Argo CD for `Synced` and `Healthy`, then verify the API
and submit a small job. Configure branch protection to require the Jenkins check
after it passes.

Changing the release image values affects newly created worker attempts; existing
Jobs keep their image. Release compatible worker/checkpoint changes together.
To redeploy earlier source, revert the source change on `main` and let Jenkins
verify and publish it.

The local Jenkins job, ECR publication, and Argo CD automatic sync were validated
on 2026-10-11, then rebuilt and revalidated with Terraform on 2026-10-14. See
[Terraform validation](terraform-validation.md) for the current deployment and
[October 11 delivery validation](history/delivery-validation-2026-10-11.md) for historical results.
Recreating this setup still requires the configured external services and an
online local agent with a current AWS login.

## Resuming after a runtime shutdown

Ordinary runtime teardown preserves the foundation: ECR images, job records,
and checkpoints remain. Follow [Terraform operations](terraform.md) to review
and apply the runtime rebuild, export fresh environment values, update kubeconfig,
and bootstrap monitoring and Argo CD. Review/commit any changed Helm values and
complete a Jenkins release before installing the Application with the guarded
bootstrap helper. Existing release images survive runtime-only teardown; if
foundation resources were also deleted, republish the images before deploying.

Reconnect the existing local agent in a dedicated terminal if it was stopped:

```bash
java -jar .cassian-local/agent.jar \
  -url http://localhost:8080/ \
  -secret @.cassian-local/agent-secret \
  -name cassian-local -webSocket \
  -workDir "$PWD/.cassian-local/agent"
```

If the local agent files are missing or Jenkins needs reconfiguration, use
`deploy/jenkins/configure.py` with a private administrator token file as above.
Restart local port forwards after Argo CD reports the application healthy.
The [October 11](history/aws-demo-2026-10-11.md) and
[October 14](history/terraform-shutdown-2026-10-14.md) full shutdowns removed
foundation resources too. Recreate all roots and publish fresh images after
full cleanup.

## Local access

The demo was [fully decommissioned on October 14](history/terraform-shutdown-2026-10-14.md).
The local agent and port forwards are stopped. Recreate all Terraform roots,
export the environment, bootstrap the cluster, and publish a fresh Jenkins
release before using the Kubernetes access commands below.

Jenkins is at `http://localhost:8080/job/cassian/job/main/`. When the cluster is
running, local port forwards expose Argo CD at `https://127.0.0.1:8081`, Grafana at
`http://127.0.0.1:3000`, Prometheus at `http://127.0.0.1:9090`, and the API at
`http://127.0.0.1:8000`. After a reboot, read the context from the exported
environment, then start each needed forward in its own terminal with that
variable set:

```bash
export CASSIAN_CONTEXT=$(python3 -c 'import json; print(json.load(open(".cassian-local/environment.json"))["cluster_context"])')
kubectl --context "$CASSIAN_CONTEXT" -n argocd port-forward svc/argocd-server 8081:443
kubectl --context "$CASSIAN_CONTEXT" -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80
kubectl --context "$CASSIAN_CONTEXT" -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090:9090
kubectl --context "$CASSIAN_CONTEXT" -n cassian port-forward svc/cassian-cassian-api 8000:8000
```

Argo CD and Grafana use username `admin`. Retrieve their demo passwords locally:

```bash
kubectl --context "$CASSIAN_CONTEXT" -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d
kubectl --context "$CASSIAN_CONTEXT" -n monitoring get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d
```
