import asyncio
import csv
import gzip
import io
import json
import sys
from pathlib import Path

import pytest
from fakes import FakeS3, FileJobRepository, InMemoryCheckpointStore

from cassian.domain.models import AttemptStatus, JobStatus, Workload
from cassian.infra.inputs import S3InputCatalog
from cassian.services.job_state import AppState
from cassian.workers.worker import Worker
from cassian.workloads.trips import (
    TripAggregationProcessor,
    aggregate_rows,
    encode,
    merge,
    part_key,
    result_key,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify

BUCKET = "cassian-checkpoints"


def csv_gzip(rows: list[tuple[str, str]]) -> bytes:
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(["tpep_pickup_datetime", "total_amount"])
    writer.writerows(rows)
    return gzip.compress(text.getvalue().encode())


FILES = {
    "cassian/input/sample/part-0000.csv.gz": [
        ("2024-01-01 00:05:00", "10.50"),
        ("2024-01-01 00:59:59", "4.25"),
        ("2024-01-01 01:10:00", "7.00"),
    ],
    "cassian/input/sample/part-0001.csv.gz": [
        ("2024-01-01 01:20:00", "3.00"),
        ("bad", "1.00"),
        ("2024-01-01 02:00:00", "not-a-number"),
    ],
    "cassian/input/sample/part-0002.csv.gz": [("2024-01-01 02:30:00", "20.00")],
}
EXPECTED = {
    "2024-01-01 00": [2, 1475],
    "2024-01-01 01": [2, 1000],
    "2024-01-01 02": [1, 2000],
}


def dataset() -> FakeS3:
    s3 = FakeS3()
    for key, rows in FILES.items():
        s3.objects[key] = csv_gzip(rows)
    return s3


def test_rows_are_aggregated_by_pickup_hour_and_bad_rows_skipped() -> None:
    rows = [dict(zip(["tpep_pickup_datetime", "total_amount"], row, strict=True))
            for rows in FILES.values() for row in rows]

    assert aggregate_rows(rows) == EXPECTED


def test_catalog_lists_only_the_dataset_gzip_files() -> None:
    s3 = dataset()
    s3.objects["cassian/input/sample/README.txt"] = b""
    s3.objects["cassian/input/other/part-0000.csv.gz"] = b""

    keys = S3InputCatalog(bucket=BUCKET, input_prefix="cassian/input", client=s3).list_inputs(
        "sample"
    )

    assert keys == sorted(FILES)


class StopAfterChunks(InMemoryCheckpointStore):
    def __init__(self, shutdown: asyncio.Event, chunks: int) -> None:
        super().__init__()
        self.shutdown = shutdown
        self.chunks = chunks

    def save(self, checkpoint):
        reference = super().save(checkpoint)
        if checkpoint.sequence >= self.chunks:
            self.shutdown.set()
        return reference


@pytest.mark.asyncio
async def test_interrupted_trip_job_produces_the_same_result_as_one_pass(tmp_path) -> None:
    s3 = dataset()
    shutdown = asyncio.Event()
    checkpoints = StopAfterChunks(shutdown, chunks=2)
    processor = TripAggregationProcessor(s3_client=s3, bucket=BUCKET, output_prefix="cassian/output")
    state = AppState(
        FileJobRepository(tmp_path),
        checkpoints,
        processors={Workload.TRIP_AGGREGATION: processor},
    )
    job = state.create_job(
        total_records=len(FILES),
        chunk_size=1,
        workload=Workload.TRIP_AGGREGATION,
        input_keys=sorted(FILES),
    )
    first = state.request_worker_launch(job.job_id, max_attempts=3)

    assert await Worker(state, 0).process_job(
        job.job_id, worker_generation=first.worker_generation, shutdown_event=shutdown
    )
    # Generation 1 stopped after writing chunk 2's output but before its
    # checkpoint was accepted; generation 2 must overwrite it.
    s3.objects[part_key("cassian/output", job.job_id, 2)] = b'{"stale":[9,9]}'

    checkpoints.chunks = 99
    state.begin_recovery(job.job_id, expected_generation=first.worker_generation)
    second = state.request_worker_launch(job.job_id, max_attempts=3)
    await Worker(state, 0).process_job(job.job_id, worker_generation=second.worker_generation)

    final = state.get_job(job.job_id)
    assert final.status == JobStatus.COMPLETED
    assert final.attempts[0].status == AttemptStatus.INTERRUPTED
    assert json.loads(s3.objects[result_key("cassian/output", job.job_id)]) == EXPECTED
    assert s3.objects[result_key("cassian/output", job.job_id)] == encode(merge([EXPECTED]))
    manifest = json.loads(s3.objects[f"cassian/output/{job.job_id}/manifest.json"])
    assert manifest["trips"] == 5
    assert manifest["checksum"] == final.result_checksum


def test_verifier_detects_a_result_that_differs_from_one_pass(tmp_path) -> None:
    s3 = dataset()
    s3.objects["cassian/output/JOB-1/manifest.json"] = json.dumps(
        {"inputs": sorted(FILES), "trips": 5}
    ).encode()
    s3.objects[result_key("cassian/output", "JOB-1")] = encode(EXPECTED)
    assert verify.verify(s3, BUCKET, "JOB-1")["matches"]

    s3.objects[result_key("cassian/output", "JOB-1")] = encode({"2024-01-01 00": [1, 1]})
    assert not verify.verify(s3, BUCKET, "JOB-1")["matches"]
