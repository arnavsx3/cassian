import pytest
from fakes import FileCheckpointStore, FileJobRepository

from cassian.domain.models import AttemptStatus, JobStatus
from cassian.services.job_state import AppState
from cassian.workers.worker import Worker


@pytest.mark.asyncio
async def test_worker_processes_its_attempt_through_shared_storage(tmp_path) -> None:
    job_repository = FileJobRepository(base_path=tmp_path / "jobs")
    checkpoint_store = FileCheckpointStore(base_path=tmp_path / "checkpoints")
    controller_state = AppState(job_repository, checkpoint_store)
    created = controller_state.create_job(total_records=100_000, chunk_size=50_000)
    launched = controller_state.request_worker_launch(created.job_id, max_attempts=3)

    # The worker Pod shares nothing with the controller except storage.
    worker = Worker(AppState(job_repository, checkpoint_store), chunk_delay_seconds=0)
    terminated = await worker.process_job(
        created.job_id, worker_generation=launched.worker_generation
    )

    final_job = AppState(job_repository, checkpoint_store).get_job(created.job_id)
    assert terminated is False
    assert final_job.status == JobStatus.COMPLETED
    assert final_job.processed_records == 100_000
    assert final_job.last_checkpoint_records == 100_000
    assert final_job.checkpoint_count == 2
    assert final_job.attempts[-1].status == AttemptStatus.SUCCEEDED
    assert final_job.attempts[-1].checkpoint_key == final_job.latest_checkpoint_key
