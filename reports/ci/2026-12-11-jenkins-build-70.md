# Jenkins build `cassian/main/70`: full pipeline with six drills

Run on 2026-12-11 from source commit `5dd81a28709af2e4ba6af3308729699b877b23fa`,
with `RELEASE_ENABLED=true`, `RUN_DRILLS=true` and `DRILL_SCENARIO=all`.
Every stage ran and the build succeeded in 20 min 26 s (10:18:12 to 10:38:38
UTC).

| Stage | Started (UTC) | Result |
| --- | --- | --- |
| Checkout | 10:18:12 | Source revision `5dd81a2`; report-only commit on top of code commit `522db47` |
| Install dependencies | 10:18:19 | `uv sync --all-groups --frozen` passed |
| Lint | 10:18:20 | Ruff passed |
| Test | 10:18:20 | 124 passed, 0 failed |
| Validate Terraform | 10:18:27 | All three roots validated; mocked plan tests 8 passed, 0 failed |
| Validate Helm | 10:19:21 | Chart linted and rendered with default and environment values |
| Build images | 10:19:24 | API and worker images built for the source commit |
| Scan images | 10:19:34 | Trivy found 0 vulnerabilities in either image at HIGH or CRITICAL severity |
| Publish images | 10:19:35 | API digest `sha256:097a94a01120...`; worker digest `sha256:4e9a41efd9ef...` |
| Update Argo CD release | 10:20:09 | Release commit `fc8eeb0` pushed to `main` |
| Failure drills | 10:20:15 | Waited for Argo CD rollout (complete at 10:22:09), then ran all six scenarios |

The drills ran against the release published by this build:

| Drill | Report | Replacement running | Chunks repeated / missing | Result |
| --- | --- | --- | --- | --- |
| node-termination | [2026-12-11-1022](../drills/2026-12-11-1022-node-termination.md) | 28.0 s, On-Demand | 0 / 0 | PASS |
| spot-drain | [2026-12-11-1024](../drills/2026-12-11-1024-spot-drain.md) | 24.9 s, On-Demand | 0 / 0 | PASS |
| pod-kill | [2026-12-11-1026](../drills/2026-12-11-1026-pod-kill.md) | 27.7 s, On-Demand | 0 / 0 | PASS |
| controller-restart | [2026-12-11-1028](../drills/2026-12-11-1028-controller-restart.md) | No replacement | 0 / 0 | PASS |
| spot-notice | [2026-12-11-1030](../drills/2026-12-11-1030-spot-notice.md) | 33.7 s, On-Demand | 0 / 0 | PASS |
| chaos | [2026-12-11-1033](../drills/2026-12-11-1033-chaos.md) | 14.5 / 22.5 / 19.6 s | 0 / 0 | PASS |

The five checksum drills processed 50,000,000 records and matched checksum
`31973925`. The chaos drill processed 400,000,000 records in 20,000,000-record
chunks and matched checksum `142663391`; all three kills landed mid-chunk. The
Jenkins agent archived the Markdown and JSON reports; they were copied into
`reports/drills/` and committed with this report.
