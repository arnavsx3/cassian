import pytest
from fakes import (
    FakeKubernetesBatchClient,
    FileCheckpointStore,
    FileJobRepository,
    kubernetes_settings,
)
from httpx import ASGITransport, AsyncClient

from cassian.app import create_app
from cassian.runtime import build_worker_runtime


def build_app(tmp_path, kubernetes: FakeKubernetesBatchClient | None = None):
    return create_app(
        settings=kubernetes_settings(metrics_cache_seconds=0),
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        kubernetes_client=kubernetes or FakeKubernetesBatchClient(),
    )


def client_for(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_health(tmp_path) -> None:
    async with client_for(build_app(tmp_path)) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_metrics_endpoint_exposes_low_cardinality_job_metrics(tmp_path) -> None:
    async with client_for(build_app(tmp_path)) as client:
        response = await client.get("/system/metrics")

    assert response.status_code == 200
    assert "cassian_jobs_by_status" in response.text
    assert "cassian_spot_interruptions" in response.text
    assert "cassian_worker_runtime_seconds" in response.text


@pytest.mark.asyncio
async def test_submitted_job_runs_as_a_kubernetes_job_to_completion(
    tmp_path,
) -> None:
    kubernetes = FakeKubernetesBatchClient()
    app = build_app(tmp_path, kubernetes)

    async with client_for(app) as client:
        create_response = await client.post(
            "/jobs",
            json={"total_records": 100_000, "chunk_size": 50_000},
        )
        assert create_response.status_code == 201
        job = create_response.json()

        # The Pod that Kubernetes would start for the created Job.
        manifest = kubernetes.jobs[job["attempts"][0]["external_id"].split("/")[0]]
        environment = {
            item["name"]: item["value"]
            for item in manifest["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        worker = build_worker_runtime(
            settings=kubernetes_settings(worker_chunk_delay_seconds=0),
            job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
            checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        ).worker
        terminated = await worker.process_job(
            environment["CASSIAN_JOB_ID"],
            worker_generation=int(environment["CASSIAN_WORKER_GENERATION"]),
        )

        final = (await client.get(f"/jobs/{job['job_id']}")).json()

    assert job["status"] == "QUEUED"
    assert job["attempts"][0]["placement"] == "spot"
    assert terminated is False
    assert final["status"] == "COMPLETED"
    assert final["processed_records"] == 100_000


@pytest.mark.asyncio
async def test_job_accepts_execution_policy(tmp_path) -> None:
    async with client_for(build_app(tmp_path)) as client:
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
    assert response.json()["attempts"][0]["placement"] == "on_demand"


class StaticCatalog:
    def __init__(self, keys: list[str]) -> None:
        self.keys = keys

    def list_inputs(self, dataset: str) -> list[str]:
        return self.keys if dataset == "sample" else []


@pytest.mark.asyncio
async def test_trip_job_turns_each_input_file_into_a_chunk(tmp_path) -> None:
    app = create_app(
        settings=kubernetes_settings(),
        job_repository=FileJobRepository(base_path=tmp_path / "jobs"),
        checkpoint_store=FileCheckpointStore(base_path=tmp_path / "checkpoints"),
        kubernetes_client=FakeKubernetesBatchClient(),
        input_catalog=StaticCatalog(["in/a.csv.gz", "in/b.csv.gz"]),
    )

    async with client_for(app) as client:
        accepted = await client.post(
            "/jobs", json={"workload": "trip_aggregation", "dataset": "sample"}
        )
        missing = await client.post(
            "/jobs", json={"workload": "trip_aggregation", "dataset": "empty"}
        )

    assert accepted.status_code == 201
    assert accepted.json()["total_records"] == 2
    assert accepted.json()["input_keys"] == ["in/a.csv.gz", "in/b.csv.gz"]
    assert missing.status_code == 422
