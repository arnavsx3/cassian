from pathlib import Path

from botocore.exceptions import ClientError

from cassian.core.aws import build_s3_client
from cassian.core.config import Settings
from cassian.domain.models import WorkloadCheckpoint
from cassian.services.checkpoint_store import (
    CheckpointConflictError,
    CheckpointReference,
    CheckpointStore,
    checkpoint_key,
    checkpoints_match,
)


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


class S3CheckpointStore:
    def __init__(
        self,
        bucket: str,
        prefix: str = "cassian/checkpoints",
        client=None,
    ) -> None:
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.client = client

    def save(self, checkpoint: WorkloadCheckpoint) -> CheckpointReference:
        key = self._key(checkpoint_key(checkpoint))
        try:
            response = self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=checkpoint.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
                IfNoneMatch="*",
            )
        except ClientError as exc:
            if not self._is_conflict(exc):
                raise
            existing = self.load(key)
            if existing is None or not checkpoints_match(existing, checkpoint):
                raise CheckpointConflictError(
                    f"Checkpoint {key} already exists with different content"
                ) from exc
            return CheckpointReference(key=key)

        return CheckpointReference(key=key, etag=response.get("ETag"))

    def load(self, key: str) -> WorkloadCheckpoint | None:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            error_code = exc.response.get("Error", {}).get("Code")
            if error_code in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise

        return WorkloadCheckpoint.model_validate_json(
            response["Body"].read().decode("utf-8")
        )

    def _key(self, relative_key: str) -> str:
        return f"{self.prefix}/{relative_key}" if self.prefix else relative_key

    def _is_conflict(self, exc: ClientError) -> bool:
        return exc.response.get("Error", {}).get("Code") in {
            "409",
            "412",
            "ConditionalRequestConflict",
            "PreconditionFailed",
        }


def build_checkpoint_store(settings: Settings) -> CheckpointStore:
    if settings.checkpoint_backend == "filesystem":
        return FileCheckpointStore(base_path=settings.checkpoint_dir)

    if not settings.s3_checkpoint_bucket:
        raise ValueError("S3_CHECKPOINT_BUCKET is required when CHECKPOINT_BACKEND=s3")

    return S3CheckpointStore(
        bucket=settings.s3_checkpoint_bucket,
        prefix=settings.s3_checkpoint_prefix,
        client=build_s3_client(settings),
    )
