"""Recompute a trip_aggregation job's result in one pass and compare it.

Reads the job's manifest from S3, aggregates every input file directly in a
single pass, and checks that the bytes match the job's stored result. A job
that was interrupted and resumed must produce exactly the same result.

  uv run python scripts/verify.py JOB-1234ABCD
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cassian.workloads.trips import (
    aggregate_csv_gzip,
    encode,
    manifest_key,
    merge,
    result_key,
)


def verify(s3: Any, bucket: str, job_id: str, output_prefix: str = "cassian/output") -> dict:
    manifest = json.loads(
        s3.get_object(Bucket=bucket, Key=manifest_key(output_prefix, job_id))["Body"].read()
    )
    stored = s3.get_object(Bucket=bucket, Key=result_key(output_prefix, job_id))["Body"].read()
    expected = encode(merge(
        aggregate_csv_gzip(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        for key in manifest["inputs"]
    ))
    return {
        "job_id": job_id,
        "inputs": len(manifest["inputs"]),
        "trips": manifest["trips"],
        "matches": stored == expected,
        "stored_sha256": hashlib.sha256(stored).hexdigest(),
        "expected_sha256": hashlib.sha256(expected).hexdigest(),
    }


def main() -> None:
    import boto3

    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("job_id")
    parser.add_argument("--environment", type=Path,
                        default=ROOT / ".cassian-local" / "environment.json")
    args = parser.parse_args()
    environment = json.loads(args.environment.read_text())
    s3 = boto3.client("s3", region_name=environment["region"])
    result = verify(s3, environment["checkpoint_bucket"], args.job_id)
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["matches"] else 1)


if __name__ == "__main__":
    main()
