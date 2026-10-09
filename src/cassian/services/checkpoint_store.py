from dataclasses import dataclass
from typing import Protocol

from cassian.domain.models import WorkloadCheckpoint


class CheckpointConflictError(RuntimeError):
    """Raised when immutable checkpoint content differs at an existing key."""


@dataclass(frozen=True, slots=True)
class CheckpointReference:
    key: str
    etag: str | None = None


class CheckpointStore(Protocol):
    def save(self, checkpoint: WorkloadCheckpoint) -> CheckpointReference: ...

    def load(self, key: str) -> WorkloadCheckpoint | None: ...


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


def checkpoint_key(checkpoint: WorkloadCheckpoint) -> str:
    return (
        f"jobs/{checkpoint.job_id}/generations/{checkpoint.generation}/"
        f"checkpoints/{checkpoint.sequence:08d}.json"
    )


def checkpoints_match(
    first: WorkloadCheckpoint,
    second: WorkloadCheckpoint,
) -> bool:
    return first.model_dump(exclude={"created_at"}) == second.model_dump(
        exclude={"created_at"}
    )
