# Drill: node-termination

Run at 2026-12-10 22:23 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `a028a5b`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-A8FB5D89`, 68 records in 1-record chunks |
| Fault injected | 2026-12-10T22:23:47.061114+00:00 |
| Generations | 2 (spot then on_demand) |
| Time to detect (fault to replacement requested) | 25.7 s |
| Time to replacement running | 27.3 s |
| Total job time | 240.5 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 1 |
| Final checksum | `624989282` (expected `None`) |
| Runtime on Spot / On-Demand | 29.1 s / 190.4 s |

## Checks

- [x] `completed`
- [x] `all_records_processed`
- [x] `no_chunk_missing`
- [x] `checksum_matches`
- [x] `output_matches_one_pass`
- [x] `replaced_once`
- [x] `spot_interruption_counted`
- [x] `fell_back_to_on_demand`
- [x] `resumed_from_checkpoint`

## Notes

- Terminated Spot instance `i-0773f16770be078a8` (ip-10-42-0-146.ec2.internal) with no warning.
