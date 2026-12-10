# Drill: node-termination

Run at 2026-12-10 22:02 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `a028a5b`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-25FC0D45`, 100,000,000 records in 100,000-record chunks |
| Fault injected | 2026-12-10T22:02:25.530866+00:00 |
| Generations | 2 (spot then on_demand) |
| Time to detect (fault to replacement requested) | 22.8 s |
| Time to replacement running | 26.3 s |
| Total job time | 143.6 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 1 |
| Final checksum | `602890498` (expected `602890498`) |
| Runtime on Spot / On-Demand | 11.0 s / 108.3 s |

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

- Terminated Spot instance `i-01781487957022beb` (ip-10-42-0-215.ec2.internal) with no warning.
