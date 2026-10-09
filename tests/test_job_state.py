from cassian.infra.job_repositories import FileJobRepository
from cassian.services.job_state import AppState


def test_list_jobs_reads_from_job_repository(tmp_path) -> None:
    job_repository = FileJobRepository(base_path=tmp_path / "jobs")

    writer_state = AppState(job_repository=job_repository)
    created_job = writer_state.create_job(total_records=100_000, chunk_size=50_000)
    writer_state.mark_queued(created_job.job_id)

    reader_state = AppState(job_repository=job_repository)
    jobs = reader_state.list_jobs()

    assert len(jobs) == 1
    assert jobs[0].job_id == created_job.job_id
    assert jobs[0].status == "QUEUED"


def test_get_job_reads_latest_state_from_job_repository(tmp_path) -> None:
    job_repository = FileJobRepository(base_path=tmp_path / "jobs")

    writer_state = AppState(job_repository=job_repository)
    created_job = writer_state.create_job(total_records=100_000, chunk_size=50_000)
    writer_state.mark_queued(created_job.job_id)

    updater_state = AppState(job_repository=job_repository)
    updater_state.mark_running(created_job.job_id)

    reader_state = AppState(job_repository=job_repository)
    loaded_job = reader_state.get_job(created_job.job_id)

    assert loaded_job is not None
    assert loaded_job.job_id == created_job.job_id
    assert loaded_job.status == "RUNNING"
