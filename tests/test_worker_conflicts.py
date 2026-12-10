import pytest

from cassian.domain.models import JobStatus
from cassian.infra.checkpoints import FileCheckpointStore
from cassian.infra.job_repositories import FileJobRepository
from cassian.infra.queueing import InMemoryJobQueue
from cassian.services.job_repository import JobRepositoryConflictError
from cassian.services.job_state import AppState
from cassian.workers.local_worker import MAX_CONFLICT_RETRIES, LocalWorker
from cassian.workloads.processor import WorkloadProcessor


class InterleavingRepository(FileJobRepository):
    """Lands another writer's update just before selected worker saves."""

    def __init__(self, base_path, *, interleave_saves: set[int]) -> None:
        super().__init__(base_path)
        self.interleave_saves = interleave_saves
        self.save_count = 0

    def save(self, job):
        self.save_count += 1
        if self.save_count in self.interleave_saves:
            current = self.get(job.job_id)
            super().save(current)
        return super().save(job)


@pytest.mark.asyncio
async def test_worker_retries_a_concurrent_write_without_losing_progress(
    tmp_path,
) -> None:
    repository = InterleavingRepository(tmp_path / "jobs", interleave_saves=set())
    state = AppState(
        job_repository=repository,
        checkpoint_store=FileCheckpointStore(tmp_path / "checkpoints"),
    )
    job = state.create_job(total_records=1_000, chunk_size=250)
    job = state.request_worker_launch(job.job_id, max_attempts=3)
    repository.save_count = 0
    # The first save is mark_running; then each chunk saves a heartbeat and
    # an advance. Conflicts hit both kinds of write.
    repository.interleave_saves = {3, 4, 6}

    worker = LocalWorker(
        state=state, job_queue=InMemoryJobQueue(), chunk_delay_seconds=0
    )
    terminated = await worker.process_job(
        job.job_id, worker_generation=job.worker_generation
    )

    final = repository.get(job.job_id)
    assert terminated is False
    assert final is not None
    assert final.status == JobStatus.COMPLETED
    assert final.processed_records == 1_000
    assert final.checkpoint_count == 4
    assert final.result_checksum == WorkloadProcessor().full_checksum(1_000)


@pytest.mark.asyncio
async def test_worker_gives_up_after_repeated_conflicts(tmp_path) -> None:
    repository = InterleavingRepository(tmp_path / "jobs", interleave_saves=set())
    state = AppState(
        job_repository=repository,
        checkpoint_store=FileCheckpointStore(tmp_path / "checkpoints"),
    )
    job = state.create_job(total_records=1_000, chunk_size=250)
    job = state.request_worker_launch(job.job_id, max_attempts=3)
    repository.save_count = 0
    repository.interleave_saves = set(range(1, MAX_CONFLICT_RETRIES + 1))

    worker = LocalWorker(state=state, job_queue=InMemoryJobQueue())
    with pytest.raises(JobRepositoryConflictError):
        await worker.process_job(job.job_id, worker_generation=job.worker_generation)
