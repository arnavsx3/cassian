# What went wrong, and how Cassian was upgraded

Cassian's first version worked in a demo but had not been tested where it
mattered. This page records what was wrong with it, what broke on the way to
the current design, and how each problem was fixed. The current design and
its results are in the [README](../README.md) and the [evidence](evidence.md).

## The October version

In October 2026 Cassian ran on EKS and recovered a job after a Spot node was
drained: the worker resumed on On-Demand from its last checkpoint, and a
checksum confirmed nothing was lost. Jenkins built and scanned the images, and
Argo CD deployed them. The first runs used a manually built cluster; by
14 October Terraform built the whole environment.

That proved less than it seemed:

- **Only the easy path was tested.** A `kubectl drain` is graceful, so the
  worker always got SIGTERM and recorded its own interruption. Nothing tested
  a node that disappears without warning, which is what a real Spot reclaim
  can look like.
- **The proof was screenshots.** One run produced pictures, not measurements
  that could be compared between runs.
- **There was no cost figure,** even though saving money is the reason to use
  Spot.
- **Alerts were not wired to anyone.** Prometheus and Grafana ran, but no alert
  reached a person.
- **The code carried leftovers:** a local mode, hand-entered cost estimates and
  unused fields from earlier ideas.

## Bugs found in the December review

A code review in December found that the recovery logic was broken on every
path except the graceful drain:

| Problem | Effect | Fix | Commit |
| --- | --- | --- | --- |
| The controller rewrote every running job's status on startup | Every release marked live jobs as recovering and counted recoveries that never happened | Startup changes nothing; the reconciler recovers from Kubernetes state | `c1afc7e` |
| Spot interruptions were detected from the Job's failure reason, which Kubernetes never sets to anything Spot-related | A node lost without a graceful drain was not counted, so the job never moved to On-Demand | Read the Pod's `DisruptionTarget` condition, reason and exit code | `f1b2c7c` |
| Spot interruptions used up the launch budget | A job allowed several interruptions failed before it reached On-Demand | Only failures spend the budget | `b77fba2` |
| A Pod waiting for a node counted as running | A capacity shortage caused a replacement on every heartbeat timeout | Only a `Running` Pod counts as running; a pending attempt times out after 10 minutes and moves to On-Demand | `5d5b1d9`, `738bbed` |
| Two controller replicas with no leader election | Both could recover the same attempt | One controller, rolled out with `Recreate` | `c9470cd` |
| A job whose first worker never launched stayed queued for ever | The job never started | The reconciler launches the first worker for an old `QUEUED` job | `738bbed` |

Each fix came with a behaviour test. The project was then cut down to the Spot
recovery path (`dec4cf0`), removing the local mode, the hand-entered cost
estimates and the leftover fields.

## The upgrade

The plan was to make three resume claims true and back each one with a
committed report: no lost work when Spot fails, a measured cost saving, and
automated drills with alerts that reach a person.

1. **Scripted failure drills.** `scripts/drill.py` injects a failure into a
   running job and writes a report with the detection time, the replacement
   time, repeated and missing chunks, and a checksum check. It covers
   instance termination with no warning, drain, Pod kill and controller
   restart.
2. **A real workload.** A `trip_aggregation` workload processes a month of NYC
   taxi trips from S3, one file per chunk, and `scripts/verify.py` checks that
   an interrupted run's output is identical to a single pass
   ([ADR 0006](decisions/0006-trip-aggregation-workload.md)).
3. **Alerts to email.** PrometheusRules for a stalled job, a controller outage,
   a used-up launch budget and a stale checkpoint, routed by Alertmanager to an
   SNS topic created by Terraform, with a runbook for each.
4. **Measured cost.** `scripts/cost_report.py` prices every attempt from its
   measured runtime, the AWS Price List and Spot price history.
5. **Drills in the pipeline.** A `RUN_DRILLS` parameter runs the drills from
   Jenkins after the release, once Argo CD has rolled out the new images.
6. **The two-minute notice.** The AWS Node Termination Handler drains a Spot
   node when its notice appears, and a `spot-notice` drill tests that path
   with `amazon-ec2-metadata-mock`
   ([ADR 0005](decisions/0005-failure-drills.md)).
7. **Chaos.** `scripts/chaos.py` kills workers repeatedly at random moments,
   mid-chunk, and checks that the job still finishes with a matching checksum.

## Problems found while running it on AWS

Running the drills on EKS found problems that tests with fakes could not:

| Problem | Fix | Commit |
| --- | --- | --- |
| AWS FIS, the planned way to send a real Spot interruption, needs a subscription this account does not have | `node-termination` terminates the instance directly; the notice path is tested through the Node Termination Handler and a metadata mock | `f5569bb`; [ADR 0005](decisions/0005-failure-drills.md) |
| New Debian, certifi and oauthlib advisories failed the Trivy gate | The images apply security updates at build time | `dd31c46` |
| Alertmanager did not start: the chart's default routes referred to a receiver the config replaced | Clear the chart's default routes | `a028a5b` |
| The drill's port forward to the API dropped during a node drain | The drill restarts the forward | `8b182b2` |
| The Jenkins drill stage was skipped when the head of `main` was a release commit | Requested drills always run | `8ed381a` |
| In a build that also released, drills could start before Argo CD deployed the new images | Drills wait for the new image digest | `c081991` |
| Over a slow link to EKS, Helm's default wait reported CRDs as not ready, and its OpenAPI download timed out | Helm uses `--wait=legacy --disable-openapi-validation`; drills use server-side apply | `bc578a2`, `be54a79` |
| The metadata mock's Spot-only mode crashed the Node Termination Handler, and its full mode served other signals that drained the node first | Run the mock in full mode and turn off the handler's scheduled-event and Auto Scaling lifecycle draining | `be54a79` |
| The first chaos job finished before the first kill | Longer chunks and a bigger job; a kill that lands after the attempt ended is dropped | `522db47` |
| Both priced interruptions happened early, so they saved little | Reported as measured; the uninterrupted run shows the full saving | |

## Before and after

| | October | Now |
| --- | --- | --- |
| Failures tested | Graceful drain | No-warning termination, two-minute notice, drain, Pod kill, controller restart, random mid-chunk kills |
| Proof | Screenshots | Committed reports with measured times and checksums |
| Workload | Checksum over numbered records | Checksum and a real S3 taxi-trip aggregation |
| Recovery logic | Correct only for a graceful drain | Detects disruptions from Pod status, with tests for every path |
| Cost | Not measured | Priced from Spot price history |
| Alerts | None delivered | Email through Alertmanager and SNS |
| Pipeline | Build, scan, release | Build, scan, release, then drills against the release |
