# Drill: node-termination

Run at 2026-12-10 23:44 UTC against `arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo`, source commit `0c93ca8`.

| Measurement | Value |
| --- | --- |
| Result | PASS |
| Job | `JOB-6169FD4D`, 50,000,000 records in 100,000-record chunks |
| Fault injected | 2026-12-10T23:44:27.485800+00:00 |
| Generations | 2 (spot then on_demand) |
| Time to detect (fault to replacement requested) | 24.4 s |
| Time to replacement running | 27.9 s |
| Total job time | 87.6 s |
| Chunks processed twice | 0 |
| Chunks missing | 0 |
| Spot interruptions counted | 1 |
| Final checksum | `31973925` (expected `31973925`) |
| Runtime on Spot / On-Demand | 9.7 s / 50.8 s |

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

- Terminated Spot instance `i-09849b964454a70ba` (ip-10-42-1-199.ec2.internal) with no warning.
