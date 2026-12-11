# Cassian revamp plan

This plan gets Cassian ready to show on a resume for cloud DevOps roles. It
keeps the current stack (Terraform, EKS, Helm, Jenkins, Argo CD, Prometheus
and Grafana) and adds only what changes what the project can prove. All work
is built and tested on AWS; there is no local cluster.

Before Phase 1, the project was cut down to the Spot recovery path (commit
`dec4cf0`): local mode, hand-entered cost estimates, leftover fields and most of
the documentation were removed so that what remains is the one feature this
plan proves.

## The goal: three resume bullets backed by evidence

The plan works backwards from what a recruiter or interviewer reads. At the
end, each of these statements must be true and backed by a committed report:

1. "Ran long batch jobs on EC2 Spot with automatic fallback to On-Demand;
   survived abrupt termination of the Spot node with no lost work."
2. "Cut worker compute cost by N% compared with On-Demand only, measured from
   Spot price history and node runtime."
3. "Automated failure drills in Jenkins that produce recovery-time reports, and
   alerting through Prometheus, Alertmanager and Amazon SNS."

`N` and every recovery time come from the reports. No number is written down
before a drill measures it.

### Measured bullets (2026-12-11)

- Built a self-healing batch platform on Amazon EKS that runs jobs on EC2 Spot
  and resumes them from S3 checkpoints. The latest [six-scenario Jenkins run](../reports/ci/2026-12-11-jenkins-build-70.md)
  passed with no missing or repeated chunks; its interrupted workers were
  replaced in 14.5 to 33.7 s. Earlier Spot termination runs also passed
  ([evidence](evidence.md)).
- Measured a 63% worker compute saving against On-Demand on a 3-million-trip
  NYC taxi job, priced from AWS Spot price history; early interruptions cut
  the saving to 5.8 to 8.7%, and every resumed output was byte-identical to a
  single pass.
- Automated the pipeline end to end in Jenkins: lint, 124 tests, Terraform and
  Helm checks, a Trivy gate, ECR publish and an Argo CD GitOps release, then
  [all six failure drills against the new release](../reports/ci/2026-12-11-jenkins-build-70.md);
  Prometheus alerts reach email through Alertmanager and Amazon SNS.

## Rules

- **Every number has a report.** Recovery times, lost work and cost figures
  appear in the README only if a committed report under `reports/` produced
  them.
- **Short AWS sessions.** Rebuild, run, record, tear down. Each session gets an
  entry in `docs/evidence.md` with start and end times and what was destroyed.
- **Budget first.** Before the first session, set an AWS Budget with an email
  alert, and tag every resource `project=cassian`.
- **Design choices get an ADR** in `docs/decisions/`.

## Phase 1: Prove it and measure it

Show that the December fixes work on EKS, and turn the drills into one command.

- [x] Rebuild the bootstrap, foundation and runtime roots with Terraform.
- [x] Run a Jenkins release with `RELEASE_ENABLED` ticked; Argo CD syncs it.
- [x] Add `scripts/drill.py`. It submits a job, causes one failure, waits for
      the job to finish, and writes `reports/drills/<date>-<scenario>.md` and
      `.json`. Scenarios:
  - `spot-drain`: drain the Spot node.
  - `node-termination`: terminate the Spot node's instance with no warning
    (AWS FIS needs a subscription this account does not have; see ADR 0007).
  - `pod-kill`: force-delete the worker Pod with no grace period.
  - `controller-restart`: restart the controller mid-job.
  - `spot-notice`: serve a simulated notice through the metadata mock and check the Node Termination Handler's drain and worker SIGTERM.
  - `chaos`: kill running workers at random moments, then verify every checkpoint and the final checksum.
- [x] Each report records: time to detect the failure, time until the
      replacement is running, chunks processed twice, whether the result
      matched the expected checksum, and Spot and On-Demand runtime.
- [x] ~~Add the FIS experiment template.~~ Removed: the account has no FIS
      subscription.
- [x] Add a `RUN_DRILLS` parameter to the Jenkins pipeline that runs the suite
      against the live environment and archives the reports.

**Done when:** all scenarios pass on EKS from one Jenkins build and their
reports are committed. The original four-scenario suite passed in build 53;
the expanded six-scenario suite passed in build 70, which built and released
the code it drilled ([report](../reports/ci/2026-12-11-jenkins-build-70.md)).

## Phase 2: A real workload

The current workload folds a checksum over numbered records, which makes
checkpointing trivial. Replace it with work that reads and writes real data,
while keeping it small.

- [x] Input: a public dataset copied into an S3 input prefix, for example a
      month of NYC taxi trip files.
- [x] Each chunk is one input file. The worker computes aggregates (trips and
      revenue per hour) and writes them to a key named after the job and chunk.
      A chunk that runs twice overwrites the same object, so nothing is
      duplicated.
- [x] The checkpoint records the next chunk to process. A replacement worker
      resumes there.
- [x] A final step merges the chunk outputs and writes a manifest with row
      counts and a hash. `scripts/verify.py` recomputes the result directly
      from the input and compares it with the manifest.
- [x] Keep the checksum workload as the fast workload for unit tests.
- [x] Scope the worker's IAM role to the input and output prefixes in Terraform.
- [x] ADR: workload contract and how repeated chunks stay safe.

**Done when:** the drill suite from Phase 1 passes on the real workload, and
`verify.py` confirms that an interrupted run matches an uninterrupted one.

## Phase 3: Harden Spot and add alerts

- [x] ~~Give the Spot node group several instance types.~~ Dropped: the
      account's free tier allows only `m7i-flex.large`, so both node groups
      keep that single type.
- [x] Fall back to On-Demand when a Spot attempt stays pending past the pending
      timeout, instead of retrying on Spot.
- [x] Recover jobs stranded before their first worker: the reconciler launches
      the first worker for a `QUEUED` job that is older than a threshold and
      never had one.
- [x] Add PrometheusRules for these alerts:
  - a job has made no progress for 10 minutes;
  - the controller is down;
  - a job used up its launch budget;
  - the newest checkpoint is older than a threshold.
- [x] Route alerts from Alertmanager to an SNS topic (created by Terraform)
      with an email subscription.
- [x] Write a short runbook for each alert in `docs/runbooks.md`.
- [x] Re-run the drill suite. Each report notes which alerts fired.

**Done when:** the drills pass with the new node group, and each failure
scenario fires its expected alert by email. Partly done: the drills pass, and
the controller-down alert was delivered by email on 2026-12-10. The drills do
not create the conditions for the other alerts (10 minutes without progress,
a used-up launch budget, a stale checkpoint), so those were not fired on AWS.

## Phase 4: Cost evidence and the story

- [x] Add `scripts/cost_report.py`, which prices each attempt as described below.
- [x] Run the same real workload twice: once `on_demand_only`, once
      `spot_preferred` with a `node-termination` drill. Price each run from measured
      node runtime, Spot price history (`aws ec2 describe-spot-price-history`)
      and the On-Demand price. Write `reports/cost/<date>.md`.
- [ ] Record the total cost of each AWS session from Cost Explorer, filtered by
      the `project=cassian` tag. Blocked: the tag is not yet activated as a
      cost allocation tag, and activation only applies to later usage.
- [x] Rewrite the README to lead with the results: the drill table, the cost
      comparison, then the architecture and how to run it.
- [x] Add a "What went wrong" section covering the December review findings
      and how each was fixed and then proven by a drill.
- [x] Write the final resume bullets with the measured numbers.

**Done when:** each of the three goal statements is true and links to the
report that proves it.

## AWS sessions

| Phase | Sessions | What runs |
| --- | --- | --- |
| 1 | 1 to 2 | Rebuild, release, drill script development, drill suite |
| 2 | 1 | Real workload with the drill suite |
| 3 | 1 | New node group, alerts, drill suite |
| 4 | 1 | Cost comparison runs |

Estimate each session's cost from current AWS pricing before starting and
record the actual cost afterwards. Destroy the runtime root after every
session.

## Not included

These were considered and left out to keep the project light:

- A local cluster (kind) and AWS emulation (LocalStack).
- Karpenter. Several instance types in the managed Spot node group give most
  of the benefit with no new controller.
- Image signing, admission policies, External Secrets and NetworkPolicies.
- Log shipping with Fluent Bit and SLO dashboards.
- Multi-region deployment and a web UI.

## Decisions made

- **Budget:** $50, AWS Budget `cassian-project` with email alerts.
- **Dataset:** NYC Yellow Taxi trips, January 2024.
- **Alert email:** a confirmed SNS email subscription set in the runtime input.

## Still open

- Price a mid-job interruption: both measured interruptions came within 30 s
  of the start.
- Activate the `project` cost allocation tag so session costs can be recorded.
