# Cassian revamp plan

This plan takes Cassian from a solid demo to a portfolio project aimed at
cloud DevOps, SRE and platform roles. It keeps the current stack (Terraform,
EKS, Helm, Jenkins, Argo CD, Prometheus and Grafana) and builds on it. Nothing
in the stack is removed.

Work through the phases in order. Each phase ends with evidence committed to
the repository, and a phase is finished only when its "Done when" list is true.

## Where the project stands

| Area | Now | Gap |
| --- | --- | --- |
| Design | Strong | Two recovery gaps remain: jobs stranded before their first worker, and Pods pending on Spot with no On-Demand fallback |
| Infrastructure and delivery | Strong | Jenkins is configured by hand and its agent is started by hand |
| Evidence | Partial | One manual drain on 2026-10-10; the fixes from the December review have not run on a real cluster |
| Workload | Weak | A checksum loop over numbered records, so checkpointing is trivial |
| Testing | Partial | 98 unit and behaviour tests with stand-ins for AWS and Kubernetes; no end-to-end test |
| Security and operations | Partial | No API authentication, no alerts, no network policies, logs not shipped anywhere |
| Reviewer experience | Partial | Good docs, but CI history is local and the demo environment is torn down |

## Rules for the revamp

- **Every claim has a report.** No recovery time, data-loss or cost figure goes
  in the README unless a committed drill report under `reports/drills/`
  produced it.
- **AWS sessions are short.** Rebuild, test, record, tear down. Log each session
  in `docs/history/` with its start time, end time and what was destroyed.
- **One logical change per commit**, with the docs that describe it updated in
  the same commit.
- **Design choices get an ADR** in `docs/decisions/`.

## Phase 0: Prove the December fixes

The review fixes (commits `c1afc7e` to `1be529c`) pass CI but have only run
against stand-ins. Prove them on EKS before building anything new.

- [ ] Recreate the bootstrap, foundation and runtime Terraform roots.
- [ ] Run a Jenkins release with `RELEASE_ENABLED` ticked and let Argo CD sync it.
- [ ] Run each drill by hand and record what happens:
  - [ ] Drain the Spot node during a job (the original demo).
  - [ ] Restart the controller during a job. The job's status and
        `recovery_count` must not change.
  - [ ] Force-delete a Spot worker Pod with `--grace-period=0`. The interruption
        must count, and the job must move to On-Demand at the limit.
  - [ ] Submit a job that cannot be scheduled. It must stay pending, then be
        replaced after `WORKER_PENDING_TIMEOUT_SECONDS`.
- [ ] Write `reports/drills/2026-12-phase-0.md` with the commands, timings and
      results, then tear the environment down.

**Done when:** all four drills pass on EKS, or each failure has a fix
committed and the drill has been re-run.

## Phase 1: A real workload

Replace the checksum loop with work that has real input and output, so that
checkpointing and resuming must be correct for real.

**Workload:** process a public dataset from S3 in chunks. For example, read
NYC taxi trip files, compute per-hour aggregates, and write the partial results
to S3. Each chunk is one input object or one byte range.

- [ ] Add a `Workload` interface so the current checksum workload stays as the
      fast test workload and the S3 workload sits next to it.
- [ ] Write each chunk's output to a key derived from the job, chunk and
      generation, so a repeated chunk overwrites the same object rather than
      duplicating it.
- [ ] Record the chunk index and the output keys written so far in the
      checkpoint. A replacement worker resumes from the next chunk.
- [ ] Add a final step that merges the partial outputs and writes a manifest
      with row counts and a content hash.
- [ ] Add a verification script that recomputes the result from scratch and
      compares it with the manifest.
- [ ] Add Terraform for the input and output buckets, and scope the worker's
      IRSA role to those prefixes.
- [ ] ADR: workload contract and output idempotency.

**Done when:** a job interrupted twice produces output identical to an
uninterrupted run, and the verification script proves it.

## Phase 2: Spot resilience

Fixed node groups with one Spot instance type are the setup most likely to be
reclaimed. Add the tools that Spot users rely on in practice.

- [ ] Add Karpenter, installed by Terraform and Helm, with two NodePools:
      `spot` (several instance families and sizes) and `on-demand`. Keep the
      managed node group for system Pods.
- [ ] Turn on Karpenter interruption handling: an SQS queue fed by EventBridge
      rules for Spot interruption warnings, rebalance recommendations and
      instance state changes. Nodes are then drained when the 2-minute warning
      arrives, not when the instance disappears.
- [ ] Have the worker checkpoint immediately on SIGTERM, not after the current
      chunk, so the 2-minute warning is enough even for large chunks.
- [ ] Fall back to On-Demand when a Spot attempt stays pending past the
      pending timeout, instead of retrying on Spot.
- [ ] Recover jobs stranded at generation 0. The reconciler launches the first
      worker for a `QUEUED` job that is older than a threshold and has never
      had a worker.
- [ ] ADR: Karpenter capacity and interruption handling.

**Done when:** a drill that simulates a Spot interruption warning (an AWS FIS
experiment or a test EventBridge event) produces a clean handover with no
lost chunks, and the report records the time from warning to the new worker
running.

## Phase 3: Automated drills and reports

Turn the manual drills into one command that produces repeatable evidence.

- [ ] Add `scripts/drill.py` with these scenarios: `spot-drain`,
      `spot-warning`, `pod-kill`, `controller-restart`, `unschedulable` and
      `node-loss`.
- [ ] Each run submits a job, injects the failure, waits for completion, and
      writes `reports/drills/<date>-<scenario>.json` and a Markdown summary.
- [ ] Measure for each run: time to detect, time to the replacement running,
      chunks reprocessed, final output verified (yes or no), and Spot versus
      On-Demand runtime.
- [ ] Add a Jenkins job `cassian-drills` that runs the suite against a live
      environment and archives the reports.
- [ ] Add AWS FIS experiment templates in Terraform for the scenarios FIS can
      cause (Spot interruption, instance termination).

**Done when:** the full suite runs from Jenkins in one build and the committed
reports back every number in the README.

## Phase 4: Testing and policy in CI

- [ ] Add an end-to-end stage in Jenkins: create a kind cluster with labelled
      `spot` and `on-demand` nodes, deploy the chart against LocalStack for
      DynamoDB and S3, run a job, drain the Spot node, and assert that the job
      completes with verified output.
- [ ] Add infrastructure policy checks: Checkov or Trivy config scanning for
      Terraform, and kubeconform plus kube-linter for the rendered chart.
- [ ] Generate an SBOM for each image with Syft and sign images with cosign.
      An admission policy (Kyverno or the Sigstore policy controller) rejects
      unsigned images in the `cassian` namespace.
- [ ] Add a Jenkins stage that runs `terraform plan` against the live
      environment and fails on drift.

**Done when:** a pull request that breaks recovery, a Terraform policy or the
chart fails in Jenkins before merge.

## Phase 5: Operations and security

- [ ] **Alerts.** Add PrometheusRules and Alertmanager for: job stuck with no
      progress, recovery rate above a threshold, checkpoint age above a
      threshold, controller down, and launch budget exhausted. Send them to
      Slack or email.
- [ ] **SLOs.** Define two: share of jobs completed without manual action, and
      time from interruption to replacement running. Add a Grafana SLO panel
      with error budgets.
- [ ] **Logs.** Use structured JSON logs with `job_id` and `generation` on every
      line, shipped to CloudWatch Logs through Fluent Bit, with a saved Logs
      Insights query per drill scenario.
- [ ] **API access.** Require a bearer token stored in AWS Secrets Manager and
      synced into the cluster by External Secrets Operator.
- [ ] **Cluster hardening.** Add NetworkPolicies so workers can reach only AWS
      endpoints and the API only DynamoDB and the Kubernetes API, and enforce
      the `restricted` Pod Security Standard on the namespace.
- [ ] **Runbooks.** Write one page per alert: what it means, how to check it,
      and how to fix it.

**Done when:** each drill in Phase 3 fires the expected alert and the matching
runbook leads to the fix.

## Phase 6: Reviewer experience

Jenkins stays, but a reviewer must be able to see and rebuild it.

- [ ] **Jenkins as code.** Use Configuration as Code (JCasC) and a
      `docker compose` file that starts the Jenkins controller and the
      `cassian-local` agent with all plugins pinned, replacing the manual
      `configure.py` and agent commands.
- [ ] **Visible CI.** Report every stage to GitHub as commit status checks and
      publish test, scan and drill reports as build artifacts linked from the
      README.
- [ ] **README rewrite.** Lead with the measured results from Phase 3, then the
      architecture, then how to run it. Add a "What went wrong" section that
      covers the December review findings and how each was fixed.
- [ ] **Demo recording.** Record a short screen capture of a drill: the job
      running, the interruption, the handover and the Grafana panels.
- [ ] **Cost record.** Publish the measured cost of a full drill session from
      AWS Cost Explorer, tagged by session.

**Done when:** someone who has never seen the project can understand what it
proves from the README alone, and can rebuild Jenkins with one command.

## Target scorecard

| Area | Now | After the revamp |
| --- | --- | --- |
| Design | 8 | 9: no known recovery gaps, Karpenter interruption handling |
| Infrastructure and delivery | 8 | 9: Jenkins as code, signed images, drift checks |
| Evidence | 6 | 9: an automated drill suite with committed reports |
| Workload | 4 | 8: real S3 input and output, verified results |
| Testing | 6 | 9: end-to-end on kind, policy gates |
| Security and operations | 5 | 8: alerts, SLOs, secrets, network policies |
| Reviewer experience | 6 | 9: visible CI, results-first README, demo recording |

## Cost and AWS sessions

The runtime costs money only while it exists. The EKS control plane, the
nodes, public IPv4 addresses and CloudWatch Logs are billed by the hour.
Phases 1, 4 and most of 5 can be built and tested locally with kind and
LocalStack; Phases 0, 2 and 3 need real AWS sessions.

- [ ] Before Phase 0, set an AWS Budget with an email alert at a cap you choose.
- [ ] Tag every resource with `project=cassian` and a session ID so the cost of
      each session can be read in Cost Explorer.
- [ ] Destroy the runtime root at the end of every session, and the
      foundation root at the end of each phase that needs a full rebuild.
- [ ] Estimate each session's cost from current AWS pricing before starting,
      and record the actual cost afterwards.

## Out of scope

- Multi-region or multi-account deployment.
- Replacing Jenkins, Argo CD, Terraform or any other part of the current stack.
- A web UI for submitting jobs.

## Open decisions

- **Workload:** the NYC taxi aggregation suggested above, or another dataset.
- **Budget:** the cap for the AWS Budget alert.
- **Alert channel:** Slack or email.
- **Karpenter:** confirm before Phase 2. It adds a controller, an SQS queue and
  EventBridge rules to the stack.
