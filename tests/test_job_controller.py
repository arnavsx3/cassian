import asyncio
import time

import pytest
from fakes import FileJobRepository, InMemoryCheckpointStore

from cassian.controller.job_controller import JobController
from cassian.domain.models import AttemptStatus, JobStatus
from cassian.services.job_state import AppState, WorkerFencedError


class StubDispatcher:
    def __init__(self) -> None:
        self.stopped: list[int] = []

    def dispatch(self, *, job, worker_generation, placement) -> str:
        return f"job-{worker_generation}/uid"

    def stop(self, *, job_id: str, worker_generation: int) -> None:
        self.stopped.append(worker_generation)


def test_abandonment_fences_an_existing_worker_without_a_termination_hook(tmp_path):
    state = AppState(FileJobRepository(tmp_path), InMemoryCheckpointStore())
    job = state.create_job(total_records=100_000, chunk_size=50_000)
    job = state.request_worker_launch(job.job_id, max_attempts=3)
    state.attach_worker_launch(
        job.job_id,
        worker_generation=job.worker_generation,
        external_id="cassian-worker/uid",
    )
    controller = JobController(state=state, worker_dispatcher=StubDispatcher())

    abandoned = controller.abandon_job(job.job_id, reason="Operator stopped this work")

    assert abandoned.status == JobStatus.ABANDONED
    assert abandoned.attempts[-1].status == AttemptStatus.CANCELLED
    assert abandoned.worker_generation > job.worker_generation
    with pytest.raises(WorkerFencedError):
        state.advance_job(job.job_id, worker_generation=job.worker_generation)


class SlowRepository(FileJobRepository):
    """Blocks like a network round trip to DynamoDB."""

    def create(self, job):
        time.sleep(0.2)
        return super().create(job)


@pytest.mark.asyncio
async def test_job_submission_does_not_block_the_event_loop(tmp_path) -> None:
    state = AppState(SlowRepository(tmp_path), InMemoryCheckpointStore())
    controller = JobController(state=state, worker_dispatcher=StubDispatcher())
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.01)

    ticker = asyncio.create_task(tick())
    job = await controller.submit_job(
        total_records=1_000,
        chunk_size=100,
        required_vcpus=1,
        required_memory_gib=1.0,
    )
    ticker.cancel()

    assert job.attempts[0].external_id == "job-1/uid"
    assert ticks >= 5
