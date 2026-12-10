"""Filesystem and in-memory stores used in place of DynamoDB and S3 in tests."""

import json
from pathlib import Path

from cassian.domain.models import JobView, WorkloadCheckpoint
from cassian.services.checkpoint_store import (
    CheckpointConflictError,
    CheckpointReference,
    checkpoint_key,
    checkpoints_match,
)
from cassian.services.job_repository import (
    JobAlreadyExistsError,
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


class FileCheckpointStore:
    def __init__(self, base_path: Path | None = None) -> None:
        self.base_path = base_path or Path("/tmp/cassian/checkpoints")
        self.base_path.mkdir(parents=True, exist_ok=True)

    def save(self, checkpoint: WorkloadCheckpoint) -> CheckpointReference:
        key = checkpoint_key(checkpoint)
        path = self.base_path / key
        path.parent.mkdir(parents=True, exist_ok=True)

        if path.exists():
            existing = WorkloadCheckpoint.model_validate_json(
                path.read_text(encoding="utf-8")
            )
            if not checkpoints_match(existing, checkpoint):
                raise CheckpointConflictError(f"Checkpoint {key} already exists")
            return CheckpointReference(key=key)

        path.write_text(checkpoint.model_dump_json(indent=2), encoding="utf-8")
        return CheckpointReference(key=key)

    def load(self, key: str) -> WorkloadCheckpoint | None:
        path = self.base_path / key
        if not path.exists():
            return None
        return WorkloadCheckpoint.model_validate_json(
            path.read_text(encoding="utf-8")
        )


class InMemoryCheckpointStore:
    def __init__(self) -> None:
        self._checkpoints: dict[str, WorkloadCheckpoint] = {}

    def save(self, checkpoint: WorkloadCheckpoint) -> CheckpointReference:
        key = checkpoint_key(checkpoint)
        existing = self._checkpoints.get(key)
        if existing is not None and not checkpoints_match(existing, checkpoint):
            raise CheckpointConflictError(f"Checkpoint {key} already exists")
        self._checkpoints[key] = checkpoint.model_copy(deep=True)
        return CheckpointReference(key=key)

    def load(self, key: str) -> WorkloadCheckpoint | None:
        checkpoint = self._checkpoints.get(key)
        return checkpoint.model_copy(deep=True) if checkpoint is not None else None


class FakeKubernetesBatchClient:
    """Records worker Jobs as the Kubernetes batch API would create them."""

    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self.deleted: list[str] = []

    def create_namespaced_job(self, *, namespace: str, body: dict) -> dict:
        name = body["metadata"]["name"]
        created = {
            "metadata": {
                "name": name,
                "uid": f"uid-{name}",
                "labels": body["metadata"]["labels"],
            },
            "spec": body["spec"],
        }
        self.jobs[name] = created
        return created

    def read_namespaced_job(self, *, name: str, namespace: str) -> dict:
        return self.jobs[name]

    def delete_namespaced_job(
        self, *, name: str, namespace: str, propagation_policy: str
    ) -> None:
        self.deleted.append(name)
        self.jobs.pop(name, None)


def kubernetes_settings(**overrides):
    """Settings with every value a worker manifest needs."""
    from cassian.core.config import Settings

    values = {
        "aws_region": "us-east-1",
        "dynamodb_job_table": "cassian-jobs",
        "s3_checkpoint_bucket": "cassian-checkpoints",
        "kubernetes_worker_image": "cassian-worker:test",
    }
    values.update(overrides)
    return Settings(**values)


class FakeS3:
    """The few S3 calls the trip workload and input catalog make."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.puts: list[str] = []

    def get_object(self, *, Bucket: str, Key: str) -> dict:
        import io

        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **_) -> dict:
        self.objects[Key] = Body
        self.puts.append(Key)
        return {}

    def get_paginator(self, name: str):
        objects = self.objects

        class Paginator:
            def paginate(self, *, Bucket: str, Prefix: str):
                yield {
                    "Contents": [
                        {"Key": key} for key in sorted(objects) if key.startswith(Prefix)
                    ]
                }

        return Paginator()
