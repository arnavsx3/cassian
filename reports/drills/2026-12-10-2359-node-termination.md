# Drill: node-termination

Run at 2026-12-10 23:59 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `c081991`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-2D933CEE`, 50,000,000 records in 100,000-record chunks |
| Fault injected | 2026-12-10T23:59:41.449798+00:00 |
| Generations | 2 (spot then on_demand) |
| Time to detect (fault to replacement requested) | 36.4 s |
| Time to replacement running | 38.5 s |
| Total job time | 96.6 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 1 |
| Final checksum | `31973925` (expected `31973925`) |
| Runtime on Spot / On-Demand | 12.9 s / 48.9 s |

## Checks

- [x] `completed`
- [x] `all_records_processed`
- [x] `no_chunk_missing`
- [x] `checksum_matches`
- [x] `replaced_once`
- [x] `spot_interruption_counted`
- [x] `fell_back_to_on_demand`
- [x] `resumed_from_checkpoint`

## Notes

- Terminated Spot instance `i-000cc8ada66eb1c7a` (ip-10-42-1-123.ec2.internal) with no warning.
