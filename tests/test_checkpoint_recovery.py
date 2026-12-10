import asyncio

import pytest
from fakes import FileCheckpointStore, FileJobRepository

from cassian.domain.models import AttemptStatus, JobStatus
from cassian.services.job_state import AppState
from cassian.workers.worker import Worker
from cassian.workloads.processor import WorkloadProcessor


class StopAfterFirstCheckpoint(FileCheckpointStore):
    """Signals SIGTERM to the worker once its first checkpoint is durable."""

    def __init__(self, base_path, shutdown_event: asyncio.Event) -> None:
        super().__init__(base_path)
        self.shutdown_event = shutdown_event

    def save(self, checkpoint):
        reference = super().save(checkpoint)
        self.shutdown_event.set()
        return reference


@pytest.mark.asyncio
async def test_replacement_generation_resumes_from_the_latest_checkpoint(
    tmp_path,
) -> None:
    repository = FileJobRepository(base_path=tmp_path / "jobs")
    shutdown = asyncio.Event()
    first_state = AppState(
        job_repository=repository,
        checkpoint_store=StopAfterFirstCheckpoint(tmp_path / "checkpoints", shutdown),
    )
    job = first_state.create_job(total_records=150_000, chunk_size=50_000)
    job = first_state.request_worker_launch(job.job_id, max_attempts=3)

    terminated = await Worker(first_state, chunk_delay_seconds=0).process_job(
        job.job_id,
        worker_generation=job.worker_generation,
        shutdown_event=shutdown,
    )

    interrupted = repository.get(job.job_id)
    assert terminated is True
    assert interrupted.status == JobStatus.INTERRUPTING
    assert interrupted.processed_records == 50_000
    assert interrupted.spot_interruption_count == 1
    assert interrupted.attempts[0].status == AttemptStatus.INTERRUPTED

    state = AppState(
        job_repository=repository,
        checkpoint_store=FileCheckpointStore(tmp_path / "checkpoints"),
    )
    state.begin_recovery(job.job_id, expected_generation=job.worker_generation)
    replacement = state.request_worker_launch(job.job_id, max_attempts=3)
    terminated = await Worker(state, chunk_delay_seconds=0).process_job(
        job.job_id, worker_generation=replacement.worker_generation
    )

    final = repository.get(job.job_id)
    assert terminated is False
    assert final.status == JobStatus.COMPLETED
    assert final.processed_records == 150_000
    assert final.checkpoint_count == 3
    assert final.recovery_count == 1
    assert final.result_checksum == WorkloadProcessor().full_checksum(150_000)
