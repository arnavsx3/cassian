import asyncio

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from cassian.app import create_app
from cassian.domain.models import JobStatus
from cassian.infra.job_repositories import FileJobRepository


class FailingJobQueue:
    async def enqueue(self, job_id: str) -> None:
        raise RuntimeError(f"queue unavailable for {job_id}")

    async def receive(self):
        await asyncio.sleep(3600)

    async def ack(self, message) -> None:
        return None


@pytest.mark.asyncio
async def test_failed_submission_marks_job_as_submission_failed(tmp_path) -> None:
    job_repository = FileJobRepository(base_path=tmp_path / "jobs")
    app = create_app(
        job_repository=job_repository,
        job_queue=FailingJobQueue(),
    )

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/jobs",
                json={"total_records": 100_000, "chunk_size": 50_000},
            )

    assert response.status_code == 503

    jobs = job_repository.list()
    assert len(jobs) == 1
    assert jobs[0].status == JobStatus.SUBMISSION_FAILED
    assert jobs[0].processed_records == 0
