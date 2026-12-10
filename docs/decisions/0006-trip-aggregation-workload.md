# ADR 0006: Add a trip aggregation workload over S3

- Status: Accepted
- Date: 2026-12-12

## Context

The only workload folded a checksum over numbered records. Its progress is a
single integer, so resuming after an interruption is trivially correct, and it
does not show that real input and output survive a hand-over.

## Decision

Add a `trip_aggregation` workload that reads gzip CSV trip records (NYC Yellow
Taxi data) from `cassian/input/<dataset>/` in the existing data bucket. Each
input file is one chunk. The worker writes each file's hourly summary to
`cassian/output/<job>/parts/<index>.json`, a key derived from the job and chunk
index, so a chunk processed twice writes the same bytes to the same key. After
the last chunk it merges the parts into `result.json` and writes a manifest.

The checkpoint still records progress as a count, now of files, plus a checksum
folded from each part's hash. `scripts/verify.py` recomputes the result from the
inputs in one pass and compares the bytes.

The data lives in the same bucket as checkpoints, under separate prefixes, so
no new buckets or Terraform outputs are needed. The API may only list
`cassian/input/`, and the worker may only read inputs and write outputs.

## Consequences

- A drill can show that an interrupted job's output is byte-identical to a
  single pass over the same data.
- The checksum workload stays for fast tests and long synthetic drills.
- Preparing a dataset needs pyarrow on the operator's machine, not in the images.
