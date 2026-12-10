"""Hourly trip aggregation over CSV files in S3, one file per chunk.

Each input file is a gzip CSV of trip records with a pickup time and a fare.
The worker turns each file into an hourly summary (trip count and fare total),
writes it to an output key named after the job and chunk index, and folds a
hash of that summary into the job's checksum. A chunk processed twice writes
the same bytes to the same key, so repeating it changes nothing. After the
last chunk the worker merges the summaries into one result and a manifest.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
from collections.abc import Iterable
from typing import Any

from cassian.domain.models import JobView

MODULUS = 1_000_000_007
PICKUP_COLUMN = "tpep_pickup_datetime"
FARE_COLUMN = "total_amount"


def aggregate_rows(rows: Iterable[dict[str, str]]) -> dict[str, list[int]]:
    """Return {"YYYY-MM-DD HH": [trips, fare_cents]} for valid rows."""
    hours: dict[str, list[int]] = {}
    for row in rows:
        pickup = row.get(PICKUP_COLUMN) or ""
        try:
            fare_cents = round(float(row[FARE_COLUMN]) * 100)
        except (KeyError, TypeError, ValueError):
            continue
        if len(pickup) < 13:
            continue
        bucket = hours.setdefault(pickup[:13], [0, 0])
        bucket[0] += 1
        bucket[1] += fare_cents
    return hours


def aggregate_csv_gzip(body: bytes) -> dict[str, list[int]]:
    with gzip.open(io.BytesIO(body), mode="rt", newline="") as text:
        return aggregate_rows(csv.DictReader(text))


def merge(summaries: Iterable[dict[str, list[int]]]) -> dict[str, list[int]]:
    merged: dict[str, list[int]] = {}
    for summary in summaries:
        for hour, (trips, fare_cents) in summary.items():
            bucket = merged.setdefault(hour, [0, 0])
            bucket[0] += trips
            bucket[1] += fare_cents
    return dict(sorted(merged.items()))


def encode(summary: dict[str, list[int]]) -> bytes:
    """Serialise deterministically, so the same summary is the same bytes."""
    return json.dumps(dict(sorted(summary.items())), separators=(",", ":")).encode()


def fold_checksum(checksum: int, part: bytes) -> int:
    return (checksum + int(hashlib.sha256(part).hexdigest()[:12], 16)) % MODULUS


def part_key(output_prefix: str, job_id: str, index: int) -> str:
    return f"{output_prefix}/{job_id}/parts/{index:05d}.json"


def result_key(output_prefix: str, job_id: str) -> str:
    return f"{output_prefix}/{job_id}/result.json"


def manifest_key(output_prefix: str, job_id: str) -> str:
    return f"{output_prefix}/{job_id}/manifest.json"


class TripAggregationProcessor:
    def __init__(self, *, s3_client: Any, bucket: str, output_prefix: str) -> None:
        self.s3 = s3_client
        self.bucket = bucket
        self.output_prefix = output_prefix.strip("/")

    def process_chunk(self, job: JobView) -> JobView:
        index = job.processed_records
        if index >= len(job.input_keys):
            return job

        body = self.s3.get_object(Bucket=self.bucket, Key=job.input_keys[index])
        part = encode(aggregate_csv_gzip(body["Body"].read()))
        self.s3.put_object(
            Bucket=self.bucket,
            Key=part_key(self.output_prefix, job.job_id, index),
            Body=part,
            ContentType="application/json",
        )

        job.result_checksum = fold_checksum(job.result_checksum, part)
        job.processed_records = index + 1
        job.last_checkpoint_records = job.processed_records
        job.checkpoint_count += 1
        job.progress_percent = round(job.processed_records / job.total_records * 100, 2)

        if job.processed_records >= job.total_records:
            self._write_result(job)
        return job

    def _write_result(self, job: JobView) -> None:
        parts = [
            json.loads(
                self.s3.get_object(
                    Bucket=self.bucket,
                    Key=part_key(self.output_prefix, job.job_id, index),
                )["Body"].read()
            )
            for index in range(len(job.input_keys))
        ]
        result = encode(merge(parts))
        self.s3.put_object(
            Bucket=self.bucket,
            Key=result_key(self.output_prefix, job.job_id),
            Body=result,
            ContentType="application/json",
        )
        summary = json.loads(result)
        manifest = {
            "job_id": job.job_id,
            "inputs": job.input_keys,
            "parts": len(parts),
            "hours": len(summary),
            "trips": sum(trips for trips, _ in summary.values()),
            "fare_cents": sum(cents for _, cents in summary.values()),
            "result_sha256": hashlib.sha256(result).hexdigest(),
            "checksum": job.result_checksum,
        }
        self.s3.put_object(
            Bucket=self.bucket,
            Key=manifest_key(self.output_prefix, job.job_id),
            Body=json.dumps(manifest, indent=2).encode(),
            ContentType="application/json",
        )
