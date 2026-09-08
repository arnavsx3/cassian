import pytest

from cassian.domain.models import JobStatus
from cassian.infra.checkpoints import FileCheckpointStore
from cassian.infra.queueing import InMemoryJobQueue
from cassian.services.job_state import AppState
from cassian.workers.interruption import SpotInterruptionNotice
from cassian.workers.local_worker import LocalWorker


class InterruptingMonitor:
    def check(self) -> SpotInterruptionNotice:
        return SpotInterruptionNotice(
            action="terminate",
            interruption_time="2026-09-08T18:00:00Z",
        )


@pytest.mark.asyncio
async def test_worker_persists_interruption_before_stopping(tmp_path) -> None:
    checkpoint_store = FileCheckpointStore(base_path=tmp_path / "checkpoints")
    state = AppState(checkpoint_store=checkpoint_store)

    job = state.create_job(
        total_records=100_000,
        chunk_size=25_000,
    )
    state.mark_queued(job.job_id)
    launch = state.request_worker_launch(job.job_id, max_attempts=3)

    worker = LocalWorker(
        state=state,
        job_queue=InMemoryJobQueue(),
        interruption_monitor=InterruptingMonitor(),
        interruption_poll_seconds=5.0,
    )

    await worker.process_job(
        job.job_id,
        worker_generation=launch.worker_generation,
    )

    interrupted_job = state.get_job(job.job_id)
    assert interrupted_job is not None
    assert interrupted_job.status == JobStatus.INTERRUPTING
    assert interrupted_job.processed_records == 0
    assert interrupted_job.spot_interruption_count == 1
    assert interrupted_job.last_spot_interruption_action == "terminate"
