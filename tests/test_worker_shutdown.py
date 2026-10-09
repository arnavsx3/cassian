import asyncio

import pytest

from cassian.infra.job_repositories import FileJobRepository
from cassian.infra.queueing import InMemoryJobQueue
from cassian.services.checkpoint_store import (
    CheckpointReference,
    InMemoryCheckpointStore,
)
from cassian.services.job_state import AppState
from cassian.workers.local_worker import LocalWorker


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
    state.mark_queued(job.job_id)
    worker = LocalWorker(
        state=state,
        job_queue=InMemoryJobQueue(),
        chunk_delay_seconds=0,
    )

    terminated = await worker.process_job(job.job_id, shutdown_event=shutdown_event)

    interrupted_job = state.get_job(job.job_id)
    assert interrupted_job is not None
    assert interrupted_job.status == "RUNNING"
    assert interrupted_job.processed_records == 50_000
    assert interrupted_job.last_checkpoint_records == 50_000
    assert interrupted_job.latest_checkpoint_key is not None
    checkpoint = checkpoint_store.load(interrupted_job.latest_checkpoint_key)
    assert checkpoint is not None
    assert checkpoint.processed_records == 50_000
    assert terminated is True
