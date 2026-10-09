import json
from pathlib import Path

from botocore.exceptions import ClientError

from cassian.core.aws import build_dynamodb_client
from cassian.core.config import Settings
from cassian.domain.models import JobView
from cassian.services.job_repository import (
    JobAlreadyExistsError,
    JobRepository,
    JobRepositoryConflictError,
)


class FileJobRepository:
    """Versioned local job-state storage for development and tests."""

    def __init__(self, base_path: Path | None = None) -> None:
        self.base_path = base_path or Path("/tmp/cassian/jobs")
        self.base_path.mkdir(parents=True, exist_ok=True)

    def create(self, job: JobView) -> JobView:
        path = self._path(job.job_id)
        if path.exists():
            raise JobAlreadyExistsError(f"Job {job.job_id} already exists")

        return self._write(job, version=1)

    def save(self, job: JobView) -> JobView:
        current = self.get(job.job_id)
        if current is None:
            raise KeyError(f"Unknown job_id: {job.job_id}")
        if current.storage_version != job.storage_version:
            raise JobRepositoryConflictError(
                f"Job {job.job_id} changed from version {job.storage_version} "
                f"to {current.storage_version}"
            )

        return self._write(job, version=current.storage_version + 1)

    def get(self, job_id: str) -> JobView | None:
        path = self._path(job_id)
        if not path.exists():
            return None

        envelope = json.loads(path.read_text(encoding="utf-8"))
        job = JobView.model_validate(envelope["job"])
        return job.model_copy(update={"storage_version": envelope["version"]})

    def list(self) -> list[JobView]:
        return [
            job
            for path in sorted(self.base_path.glob("*.json"))
            if (job := self.get(path.stem)) is not None
        ]

    def _write(self, job: JobView, *, version: int) -> JobView:
        stored_job = job.model_copy(update={"storage_version": version})
        envelope = {
            "version": version,
            "job": json.loads(stored_job.model_dump_json()),
        }
        path = self._path(job.job_id)
        temporary_path = path.with_suffix(".json.tmp")
        temporary_path.write_text(
            json.dumps(envelope, indent=2),
            encoding="utf-8",
        )
        temporary_path.replace(path)
        return stored_job

    def _path(self, job_id: str) -> Path:
        return self.base_path / f"{job_id}.json"


class DynamoDbJobRepository:
    """DynamoDB job-state storage with optimistic concurrency control."""

    def __init__(self, table_name: str, client=None) -> None:
        self.table_name = table_name
        self.client = client

    def create(self, job: JobView) -> JobView:
        stored_job = job.model_copy(update={"storage_version": 1})
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._item(stored_job),
                ConditionExpression="attribute_not_exists(job_id)",
            )
        except ClientError as exc:
            if self._is_conditional_failure(exc):
                raise JobAlreadyExistsError(
                    f"Job {job.job_id} already exists"
                ) from exc
            raise
        return stored_job

    def save(self, job: JobView) -> JobView:
        if job.storage_version <= 0:
            raise JobRepositoryConflictError(
                f"Job {job.job_id} has no persisted storage version"
            )

        stored_job = job.model_copy(
            update={"storage_version": job.storage_version + 1}
        )
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._item(stored_job),
                ConditionExpression="#version = :expected_version",
                ExpressionAttributeNames={"#version": "version"},
                ExpressionAttributeValues={
                    ":expected_version": {"N": str(job.storage_version)}
                },
            )
        except ClientError as exc:
            if self._is_conditional_failure(exc):
                raise JobRepositoryConflictError(
                    f"Job {job.job_id} changed concurrently"
                ) from exc
            raise
        return stored_job

    def get(self, job_id: str) -> JobView | None:
        response = self.client.get_item(
            TableName=self.table_name,
            Key={"job_id": {"S": job_id}},
            ConsistentRead=True,
        )
        item = response.get("Item")
        if item is None:
            return None
        return self._job_from_item(item)

    def list(self) -> list[JobView]:
        jobs: list[JobView] = []
        request: dict = {"TableName": self.table_name, "ConsistentRead": True}

        while True:
            response = self.client.scan(**request)
            jobs.extend(self._job_from_item(item) for item in response.get("Items", []))

            last_key = response.get("LastEvaluatedKey")
            if last_key is None:
                break
            request["ExclusiveStartKey"] = last_key

        return sorted(jobs, key=lambda job: job.job_id)

    def _item(self, job: JobView) -> dict[str, dict[str, str]]:
        return {
            "job_id": {"S": job.job_id},
            "version": {"N": str(job.storage_version)},
            "active_generation": {"N": str(job.worker_generation)},
            "payload": {"S": job.model_dump_json()},
        }

    def _job_from_item(self, item: dict) -> JobView:
        job = JobView.model_validate_json(item["payload"]["S"])
        return job.model_copy(update={"storage_version": int(item["version"]["N"])})

    def _is_conditional_failure(self, exc: ClientError) -> bool:
        return exc.response.get("Error", {}).get("Code") == (
            "ConditionalCheckFailedException"
        )


def build_job_repository(settings: Settings) -> JobRepository:
    if settings.job_backend == "filesystem":
        return FileJobRepository(base_path=settings.job_state_dir)

    if not settings.dynamodb_job_table:
        raise ValueError(
            "DYNAMODB_JOB_TABLE is required when JOB_BACKEND=dynamodb"
        )

    return DynamoDbJobRepository(
        table_name=settings.dynamodb_job_table,
        client=build_dynamodb_client(settings),
    )
