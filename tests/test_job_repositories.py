import boto3
import pytest
from botocore.stub import Stubber
from fakes import FileJobRepository

from cassian.domain.models import JobStatus, JobView
from cassian.infra.job_repositories import DynamoDbJobRepository
from cassian.services.job_repository import JobRepositoryConflictError


def test_test_repository_rejects_stale_writer_like_dynamodb(tmp_path) -> None:
    repository = FileJobRepository(base_path=tmp_path / "jobs")
    created = repository.create(
        JobView.new(total_records=100_000, chunk_size=10_000)
    )
    first_writer = repository.get(created.job_id)
    stale_writer = repository.get(created.job_id)
    assert first_writer is not None
    assert stale_writer is not None

    first_writer.status = JobStatus.QUEUED
    saved = repository.save(first_writer)
    stale_writer.status = JobStatus.FAILED

    with pytest.raises(JobRepositoryConflictError):
        repository.save(stale_writer)

    assert saved.storage_version == 2
    assert repository.get(created.job_id).status == JobStatus.QUEUED


def test_dynamodb_repository_uses_conditional_version_writes() -> None:
    client = boto3.client("dynamodb", region_name="us-east-1")
    repository = DynamoDbJobRepository(table_name="cassian-jobs", client=client)
    job = JobView.new(total_records=100_000, chunk_size=10_000)
    version_one_item = {
        "job_id": {"S": job.job_id},
        "version": {"N": "1"},
        "active_generation": {"N": "0"},
        "payload": {"S": job.model_dump_json()},
    }

    with Stubber(client) as stubber:
        stubber.add_response(
            "put_item",
            {},
            {
                "TableName": "cassian-jobs",
                "Item": version_one_item,
                "ConditionExpression": "attribute_not_exists(job_id)",
            },
        )
        stored = repository.create(job)

        stored.status = JobStatus.QUEUED
        version_two_item = {
            "job_id": {"S": job.job_id},
            "version": {"N": "2"},
            "active_generation": {"N": "0"},
            "payload": {"S": stored.model_dump_json()},
        }
        stubber.add_response(
            "put_item",
            {},
            {
                "TableName": "cassian-jobs",
                "Item": version_two_item,
                "ConditionExpression": "#version = :expected_version",
                "ExpressionAttributeNames": {"#version": "version"},
                "ExpressionAttributeValues": {":expected_version": {"N": "1"}},
            },
        )
        updated = repository.save(stored)

        stubber.add_response(
            "get_item",
            {"Item": version_two_item},
            {
                "TableName": "cassian-jobs",
                "Key": {"job_id": {"S": job.job_id}},
                "ConsistentRead": True,
            },
        )
        loaded = repository.get(job.job_id)

    assert updated.storage_version == 2
    assert loaded is not None
    assert loaded.status == JobStatus.QUEUED
    assert loaded.storage_version == 2
