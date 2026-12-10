# Drill: controller-restart

Run at 2026-12-10 23:50 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `0c93ca8`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-160DE56D`, 50,000,000 records in 100,000-record chunks |
| Fault injected | 2026-12-10T23:50:19.241398+00:00 |
| Generations | 1 (spot) |
| Time to detect (fault to replacement requested) | n/a |
| Time to replacement running | n/a |
| Total job time | 61.0 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 0 |
| Final checksum | `31973925` (expected `31973925`) |
| Runtime on Spot / On-Demand | 58.7 s / 0.0 s |

## Checks

- [x] `completed`
- [x] `all_records_processed`
- [x] `no_chunk_missing`
- [x] `checksum_matches`
- [x] `no_replacement`
- [x] `no_recovery_counted`
- [x] `status_unchanged_by_restart`

## Notes

- Restarted the controller Deployment and waited for the rollout.
