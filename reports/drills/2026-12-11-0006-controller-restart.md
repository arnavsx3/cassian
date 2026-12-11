# Drill: controller-restart

Run at 2026-12-11 00:06 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `c081991`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-2C82CCFE`, 50,000,000 records in 100,000-record chunks |
| Fault injected | 2026-12-11T00:06:17.837839+00:00 |
| Generations | 1 (spot) |
| Time to detect (fault to replacement requested) | n/a |
| Time to replacement running | n/a |
| Total job time | 69.6 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 0 |
| Final checksum | `31973925` (expected `31973925`) |
| Runtime on Spot / On-Demand | 67.0 s / 0.0 s |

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
