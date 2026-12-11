# Drill: node-termination

Run at 2026-12-11 10:22 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `5dd81a2`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-ABBB4C69`, 50,000,000 records in 100,000-record chunks |
| Fault injected | 2026-12-11T10:22:30.678912+00:00 |
| Generations | 2 (spot then on_demand) |
| Time to detect (fault to replacement requested) | 26.1 s |
| Time to replacement running | 28.0 s |
| Total job time | 80.8 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 1 |
| Final checksum | `31973925` (expected `31973925`) |
| Runtime on Spot / On-Demand | 17.3 s / 41.4 s |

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

- Terminated Spot instance `i-0696b2c2d9f4cff40` (ip-10-42-0-249.ec2.internal) with no warning.
