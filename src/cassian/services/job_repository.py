from typing import Protocol

from cassian.domain.models import JobView


class JobRepositoryConflictError(RuntimeError):
    """Raised when a concurrent writer has already changed a job."""


class JobAlreadyExistsError(RuntimeError):
    """Raised when a job ID is created more than once."""


class JobRepository(Protocol):
    def create(self, job: JobView) -> JobView: ...

    def save(self, job: JobView) -> JobView: ...

    def get(self, job_id: str) -> JobView | None: ...

    def list(self) -> list[JobView]: ...
