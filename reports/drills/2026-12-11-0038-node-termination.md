# Drill: node-termination

Run at 2026-12-11 00:38 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `2528779`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-8A63E58B`, 68 records in 1-record chunks |
| Fault injected | 2026-12-11T00:38:45.325848+00:00 |
| Generations | 2 (spot then on_demand) |
| Time to detect (fault to replacement requested) | 35.8 s |
| Time to replacement running | 37.8 s |
| Total job time | 253.5 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 1 |
| Final checksum | `624989282` (expected `None`) |
| Runtime on Spot / On-Demand | 19.7 s / 200.5 s |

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

- Terminated Spot instance `i-089c886dcbf66f1cb` (ip-10-42-1-136.ec2.internal) with no warning.
