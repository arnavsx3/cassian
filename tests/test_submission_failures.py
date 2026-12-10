import pytest
from fakes import (
    FakeKubernetesBatchClient,
    FileCheckpointStore,
    FileJobRepository,
    kubernetes_settings,
)
from httpx import ASGITransport, AsyncClient

from cassian.app import create_app
from cassian.domain.models import AttemptStatus, JobStatus


class UnavailableKubernetes(FakeKubernetesBatchClient):
    def create_namespaced_job(self, *, namespace: str, body: dict) -> dict:
        raise RuntimeError("Kubernetes API unavailable")


@pytest.mark.asyncio
async def test_failed_submission_marks_job_as_submission_failed(tmp_path) -> None:
    job_repository = FileJobRepository(base_path=tmp_path / "jobs")
    app = create_app(
        settings=kubernetes_settings(),
        job_repository=job_repository,
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        kubernetes_client=UnavailableKubernetes(),
    )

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
    assert jobs[0].attempts[0].status == AttemptStatus.FAILED
