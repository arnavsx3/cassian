# Cassian revamp plan

Cassian claims to run long batch jobs on EC2 Spot without losing work, and to
save money doing it. This plan does only what is needed to prove those two
claims on AWS. It keeps the current stack and adds nothing heavy.

## What the project must be able to say

1. "Survived real Spot interruptions, injected with AWS FIS, with no lost
   work."
2. "Cut worker compute cost by N% compared with On-Demand only."

Both statements need a committed report. `N` and every recovery time come from
those reports. No number is written down before a run measures it.

## Rules

- **Every number has a report** under `reports/`.
- **Short AWS sessions.** Rebuild, run, record, tear down.
- **Budget first.** Set an AWS Budget with an email alert before the first
  session.

## Phase 1: Prove recovery

- [ ] Rebuild the Terraform roots and run a Jenkins release with
      `RELEASE_ENABLED` ticked.
- [ ] Add an AWS FIS experiment template and its IAM role to the runtime
      Terraform root to send real Spot interruptions.
- [ ] Add `scripts/drill.py`. It submits a job, causes one failure, waits for the
      job to finish, checks the result against the expected checksum, and
      writes `reports/drills/<date>-<scenario>.md`. Scenarios:
  - `spot-interruption`: a real Spot interruption from FIS.
  - `spot-drain`: drain the Spot node.
  - `pod-kill`: force-delete the worker Pod with no grace period.
  - `controller-restart`: restart the controller mid-job.
- [ ] Each report records the time until the replacement is running, the work
      processed twice, and whether the final checksum matched.
- [ ] Fix whatever the drills expose, and re-run until all four pass.

**Done when:** all four scenarios pass on EKS and their reports are committed.

## Phase 2: Prove the savings and tell the story

- [ ] Run the same job twice: once `on_demand_only`, once `spot_preferred` with
      a FIS interruption. Price each run from measured node runtime, Spot price
      history (`aws ec2 describe-spot-price-history`) and the On-Demand price.
      Write `reports/cost/<date>.md`.
- [ ] Rewrite the README to lead with the drill results and the cost
      comparison, then the architecture.
- [ ] Add a "What went wrong" section: the December review findings, how each
      was fixed, and the drill that proved it.

**Done when:** both statements above are true and each links to its report.

## AWS sessions

Two or three sessions in total: one or two for Phase 1, one for Phase 2.
Destroy the runtime root after every session and record its actual cost.

## Left out on purpose

These do not change what the project proves, so they are not included:
a different workload, alerting, extra node types, Karpenter, a local cluster,
image signing, log shipping and dashboards beyond the current three.

## Open decision

- **Budget:** the cap for the AWS Budget alert.
