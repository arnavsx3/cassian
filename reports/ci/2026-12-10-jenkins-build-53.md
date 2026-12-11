# Jenkins build `cassian/main/53`: full pipeline with drills

Run on 2026-12-10 from source commit `c081991`, with `RELEASE_ENABLED` and
`RUN_DRILLS` ticked and `DRILL_SCENARIO=all`. Every stage ran; none was
skipped. Result: `SUCCESS` in 12 min 22 s (23:55:17 to 00:07:39 UTC).

| Stage | Started (UTC) | Result |
| --- | --- | --- |
| Checkout | 23:55:17 | Revision `c0819912534bfce15a5cd62aa0683d4bdad19689` |
| Install dependencies, Lint | 23:55:20 | `uv sync --frozen`; Ruff passed |
| Test | 23:55:21 | 117 passed, 0 failed (fake AWS and Kubernetes clients) |
| Validate Terraform | 23:55:24 | Formatting and validation of all three roots; mocked plan tests 8 passed, 0 failed |
| Validate Helm | 23:55:52 | Chart linted and rendered, with and without the environment values |
| Build images | 23:55:54 | `docker build` of the API and worker images, labelled with the source commit; unchanged layers came from the agent's Docker cache |
| Scan images | 23:56:02 | Trivy gate (HIGH and CRITICAL with a fix): 0 findings on both images |
| Publish images | 23:56:03 | Pushed to ECR; API digest `sha256:e12062918811...` |
| Update Argo CD release | 23:56:27 | Release commit `1a2cd1e` pushed to `main` at 23:56:31 (only `deploy/release/` changed) |
| Failure drills | 23:56:32 | Waited for Argo CD to roll out the new API digest (done 23:59:25), then ran the suite |

The drills ran against the release this build had just published:

| Drill | Report | Replacement running | Chunks repeated / missing | Result |
| --- | --- | --- | --- | --- |
| node-termination | [2026-12-10-2359](../drills/2026-12-10-2359-node-termination.md) | 38.5 s, on On-Demand | 0 / 0 | PASS |
| spot-drain | [2026-12-11-0002](../drills/2026-12-11-0002-spot-drain.md) | 16.9 s, on On-Demand | 0 / 0 | PASS |
| pod-kill | [2026-12-11-0004](../drills/2026-12-11-0004-pod-kill.md) | 32.6 s, on On-Demand | 0 / 0 | PASS |
| controller-restart | [2026-12-11-0006](../drills/2026-12-11-0006-controller-restart.md) | No replacement | 0 / 0 | PASS |

Each checksum drill processed 50,000,000 records and its final checksum,
`31973925`, matched one computed locally from record zero. Jenkins archived the
reports; they were copied from the agent workspace into `reports/drills/`.

The Jenkins release commit `1a2cd1e` triggered build 54, which recognised it as
a release-only change and skipped CI, so there was no release loop.
