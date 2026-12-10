# Drill: controller-restart

Run at 2026-12-10 22:14 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `a028a5b`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-CED19DA6`, 100,000,000 records in 100,000-record chunks |
| Fault injected | 2026-12-10T22:15:02.164234+00:00 |
| Generations | 1 (spot) |
| Time to detect (fault to replacement requested) | n/a |
| Time to replacement running | n/a |
| Total job time | 125.0 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 0 |
| Final checksum | `602890498` (expected `602890498`) |
| Runtime on Spot / On-Demand | 122.3 s / 0.0 s |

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
