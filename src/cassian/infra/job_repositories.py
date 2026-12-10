from botocore.exceptions import ClientError

from cassian.core.aws import build_dynamodb_client
from cassian.core.config import Settings
from cassian.domain.models import JobView
from cassian.services.job_repository import (
    JobAlreadyExistsError,
    JobRepository,
    JobRepositoryConflictError,
)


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
    if not settings.dynamodb_job_table:
        raise ValueError("DYNAMODB_JOB_TABLE is required")

    return DynamoDbJobRepository(
        table_name=settings.dynamodb_job_table,
        client=build_dynamodb_client(settings),
    )
