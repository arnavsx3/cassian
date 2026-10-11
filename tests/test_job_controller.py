import pytest

from cassian.controller.job_controller import JobController
from cassian.domain.models import AttemptStatus, JobStatus
from cassian.infra.job_repositories import FileJobRepository
from cassian.infra.queueing import InMemoryJobQueue
from cassian.services.job_state import AppState, WorkerFencedError


def test_abandonment_fences_an_existing_worker_without_a_termination_hook(tmp_path):
    state = AppState(job_repository=FileJobRepository(tmp_path))
    job = state.create_job(total_records=100_000, chunk_size=50_000)
    job = state.request_worker_launch(job.job_id, max_attempts=3)
    state.attach_worker_launch(
        job.job_id,
        worker_generation=job.worker_generation,
        instance_id="cassian-worker/uid",
        instance_type="kubernetes-job",
        market_type="spot",
    )
    controller = JobController(state=state, job_queue=InMemoryJobQueue())

    abandoned = controller.abandon_job(job.job_id, reason="Operator stopped this work")

    assert abandoned.status == JobStatus.ABANDONED
    assert abandoned.attempts[-1].status == AttemptStatus.CANCELLED
    assert abandoned.worker_generation > job.worker_generation
    with pytest.raises(WorkerFencedError):
        state.advance_job(job.job_id, worker_generation=job.worker_generation)
