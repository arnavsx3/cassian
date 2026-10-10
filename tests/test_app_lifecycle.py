import pytest
from asgi_lifespan import LifespanManager

from cassian.app import create_app
from cassian.core.config import Settings
from cassian.infra.checkpoints import FileCheckpointStore
from cassian.infra.job_repositories import FileJobRepository


@pytest.mark.asyncio
async def test_kubernetes_api_startup_does_not_restore_jobs(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "cassian.runtime.build_in_cluster_kubernetes_client", lambda: object()
    )
    settings = Settings(
        worker_execution_mode="kubernetes",
        job_backend="filesystem",
        checkpoint_backend="filesystem",
    )
    repository = FileJobRepository(base_path=tmp_path / "jobs")
    app = create_app(
        settings=settings,
        job_repository=repository,
        checkpoint_store=FileCheckpointStore(tmp_path / "checkpoints"),
    )

    async with LifespanManager(app):
        assert repository.list() == []
