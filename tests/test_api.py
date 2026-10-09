import asyncio

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from cassian.app import create_app
from cassian.core.config import Settings
from cassian.infra.checkpoints import FileCheckpointStore
from cassian.infra.job_repositories import FileJobRepository
from cassian.infra.queueing import InMemoryJobQueue


@pytest.mark.asyncio
async def test_health(tmp_path) -> None:
    app = create_app(
        settings=Settings(
            queue_backend="memory",
            checkpoint_backend="filesystem",
            embedded_worker_enabled=True,
            worker_execution_mode="local",
        ),
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        job_queue=InMemoryJobQueue(),
    )

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_runtime_endpoint(tmp_path) -> None:
    app = create_app(
        settings=Settings(
            queue_backend="memory",
            checkpoint_backend="filesystem",
            embedded_worker_enabled=False,
            worker_execution_mode="local",
        ),
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        job_queue=InMemoryJobQueue(),
    )

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/system/runtime")

    assert response.status_code == 200
    assert response.json() == {
        "job_backend": "filesystem",
        "checkpoint_backend": "filesystem",
        "embedded_worker_enabled": False,
        "worker_execution_mode": "local",
        "aws_enabled": False,
    }


@pytest.mark.asyncio
async def test_metrics_endpoint_exposes_low_cardinality_job_metrics(tmp_path) -> None:
    app = create_app(
        settings=Settings(
            queue_backend="memory",
            checkpoint_backend="filesystem",
            embedded_worker_enabled=False,
            worker_execution_mode="local",
        ),
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        job_queue=InMemoryJobQueue(),
    )

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/system/metrics")

    assert response.status_code == 200
    assert "cassian_jobs_by_status" in response.text
    assert "cassian_spot_interruptions" in response.text
    assert "cassian_worker_runtime_seconds" in response.text
    assert "cassian_estimated_savings" in response.text


@pytest.mark.asyncio
async def test_job_flows_to_completion(tmp_path) -> None:
    app = create_app(
        settings=Settings(
            queue_backend="memory",
            checkpoint_backend="filesystem",
            embedded_worker_enabled=True,
            worker_execution_mode="local",
        ),
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        job_queue=InMemoryJobQueue(),
    )

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            create_response = await client.post(
                "/jobs",
                json={"total_records": 100_000, "chunk_size": 50_000},
            )

            assert create_response.status_code == 201
            job_id = create_response.json()["job_id"]

            final_payload = None
            for _ in range(20):
                job_response = await client.get(f"/jobs/{job_id}")
                final_payload = job_response.json()
                if final_payload["status"] == "COMPLETED":
                    break
                await asyncio.sleep(0.05)

    assert final_payload is not None
    assert final_payload["status"] == "COMPLETED"
    assert final_payload["processed_records"] == 100_000


@pytest.mark.asyncio
async def test_job_accepts_execution_policy(tmp_path) -> None:
    app = create_app(
        settings=Settings(
            queue_backend="memory",
            checkpoint_backend="filesystem",
            embedded_worker_enabled=False,
            worker_execution_mode="local",
        ),
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        job_queue=InMemoryJobQueue(),
    )

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/jobs",
                json={
                    "total_records": 100_000,
                    "chunk_size": 50_000,
                    "execution_policy": "on_demand_only",
                    "max_spot_interruptions": 4,
                },
            )

    assert response.status_code == 201
    assert response.json()["execution_policy"] == "on_demand_only"
    assert response.json()["max_spot_interruptions"] == 4
