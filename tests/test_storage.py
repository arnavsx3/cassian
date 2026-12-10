from datetime import UTC, datetime, timedelta
from io import BytesIO

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from cassian.domain.models import WorkloadCheckpoint
from cassian.infra.checkpoints import S3CheckpointStore
from cassian.services.checkpoint_store import CheckpointConflictError


def test_s3_checkpoint_store_round_trip() -> None:
    client = boto3.client("s3", region_name="ap-south-1")
    store = S3CheckpointStore(
        bucket="cassian-checkpoints",
        prefix="cassian/checkpoints",
        client=client,
    )
    checkpoint = WorkloadCheckpoint(
        job_id="JOB-TEST1234",
        generation=2,
        sequence=3,
        processed_records=150_000,
        result_checksum=123456,
        created_at=datetime(2026, 10, 9, 12, 0, tzinfo=UTC),
    )
    payload = checkpoint.model_dump_json(indent=2)
    key = (
        "cassian/checkpoints/jobs/JOB-TEST1234/generations/2/"
        "checkpoints/00000003.json"
    )

    with Stubber(client) as stubber:
        stubber.add_response(
            "put_object",
            {"ETag": '"etag-1"'},
            {
                "Bucket": "cassian-checkpoints",
                "Key": key,
                "Body": payload.encode("utf-8"),
                "ContentType": "application/json",
                "IfNoneMatch": "*",
            },
        )
        stubber.add_response(
            "get_object",
            {
                "Body": StreamingBody(BytesIO(payload.encode("utf-8")), len(payload)),
                "ETag": '"etag-1"',
            },
            {"Bucket": "cassian-checkpoints", "Key": key},
        )

        reference = store.save(checkpoint)
        loaded = store.load(reference.key)

    assert reference.key == key
    assert reference.etag == '"etag-1"'
    assert loaded == checkpoint


def test_s3_checkpoint_retry_is_idempotent_but_immutable() -> None:
    client = boto3.client("s3", region_name="ap-south-1")
    store = S3CheckpointStore(bucket="cassian-checkpoints", prefix="", client=client)
    checkpoint = WorkloadCheckpoint(
        job_id="JOB-TEST1234",
        generation=2,
        sequence=3,
        processed_records=150_000,
        result_checksum=123456,
        created_at=datetime(2026, 10, 9, 12, 0, tzinfo=UTC),
    )
    stored = checkpoint.model_dump_json(indent=2).encode("utf-8")
    key = "jobs/JOB-TEST1234/generations/2/checkpoints/00000003.json"
    retry = checkpoint.model_copy(
        update={"created_at": checkpoint.created_at + timedelta(seconds=1)}
    )

    with Stubber(client) as stubber:
        for _ in range(2):
            stubber.add_client_error(
                "put_object",
                service_error_code="PreconditionFailed",
                http_status_code=412,
            )
            stubber.add_response(
                "get_object",
                {"Body": StreamingBody(BytesIO(stored), len(stored))},
                {"Bucket": "cassian-checkpoints", "Key": key},
            )
        reference = store.save(retry)
        with pytest.raises(CheckpointConflictError):
            store.save(checkpoint.model_copy(update={"result_checksum": 999}))

    assert reference.key == key
