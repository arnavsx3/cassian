import asyncio

import pytest
from fakes import FileJobRepository, InMemoryCheckpointStore

from cassian.domain.models import AttemptStatus, JobStatus
from cassian.services.checkpoint_store import CheckpointReference
from cassian.services.job_state import AppState
from cassian.workers.worker import Worker


class SignalAfterCheckpointStore:
    def __init__(self, shutdown_event: asyncio.Event) -> None:
        self.inner = InMemoryCheckpointStore()
        self.shutdown_event = shutdown_event

    def save(self, checkpoint) -> CheckpointReference:
        reference = self.inner.save(checkpoint)
        self.shutdown_event.set()
        return reference

    def load(self, key):
        return self.inner.load(key)


@pytest.mark.asyncio
async def test_worker_stops_after_durable_checkpoint_on_termination(tmp_path) -> None:
    shutdown_event = asyncio.Event()
    checkpoint_store = SignalAfterCheckpointStore(shutdown_event)
    state = AppState(
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=checkpoint_store,
    )
    job = state.create_job(total_records=100_000, chunk_size=50_000)
    job = state.request_worker_launch(job.job_id, max_attempts=3)

    terminated = await Worker(state, chunk_delay_seconds=0).process_job(
        job.job_id,
        worker_generation=job.worker_generation,
        shutdown_event=shutdown_event,
    )

    interrupted_job = state.get_job(job.job_id)
    assert terminated is True
    assert interrupted_job.status == JobStatus.INTERRUPTING
    assert interrupted_job.attempts[-1].status == AttemptStatus.INTERRUPTED
    assert interrupted_job.processed_records == 50_000
    assert interrupted_job.last_checkpoint_records == 50_000
    checkpoint = checkpoint_store.load(interrupted_job.latest_checkpoint_key)
    assert checkpoint is not None
    assert checkpoint.processed_records == 50_000
