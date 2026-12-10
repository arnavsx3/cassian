from fakes import FileJobRepository, InMemoryCheckpointStore

from cassian.services.job_state import AppState


def test_list_jobs_reads_from_job_repository(tmp_path) -> None:
    job_repository = FileJobRepository(base_path=tmp_path / "jobs")
    writer_state = AppState(job_repository, InMemoryCheckpointStore())
    created_job = writer_state.create_job(total_records=100_000, chunk_size=50_000)
    writer_state.mark_queued(created_job.job_id)

    jobs = AppState(job_repository, InMemoryCheckpointStore()).list_jobs()

    assert len(jobs) == 1
    assert jobs[0].job_id == created_job.job_id
    assert jobs[0].status == "QUEUED"


def test_get_job_reads_latest_state_from_job_repository(tmp_path) -> None:
    job_repository = FileJobRepository(base_path=tmp_path / "jobs")
    writer_state = AppState(job_repository, InMemoryCheckpointStore())
    created_job = writer_state.create_job(total_records=100_000, chunk_size=50_000)
    launched = writer_state.request_worker_launch(created_job.job_id, max_attempts=3)

    AppState(job_repository, InMemoryCheckpointStore()).mark_running(
        created_job.job_id, worker_generation=launched.worker_generation
    )

    loaded_job = AppState(job_repository, InMemoryCheckpointStore()).get_job(
        created_job.job_id
    )
    assert loaded_job.status == "RUNNING"
