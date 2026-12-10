import pytest

from cassian.controller import runner
from cassian.core.config import Settings
from cassian.domain.models import JobStatus
from cassian.infra.checkpoints import FileCheckpointStore
from cassian.infra.job_repositories import FileJobRepository
from cassian.runtime import build_runtime


class StopController(Exception):
    pass


@pytest.mark.asyncio
async def test_controller_restart_leaves_running_jobs_untouched(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(
        "cassian.runtime.build_in_cluster_kubernetes_client", lambda: object()
    )
    monkeypatch.setattr(
        runner, "build_in_cluster_kubernetes_client", lambda: object()
    )
    monkeypatch.setattr(runner, "build_in_cluster_pod_client", lambda: object())
    settings = Settings(
        worker_execution_mode="kubernetes",
        job_backend="filesystem",
        checkpoint_backend="filesystem",
    )
    repository = FileJobRepository(base_path=tmp_path / "jobs")
    runtime = build_runtime(
        settings=settings,
        job_repository=repository,
        checkpoint_store=FileCheckpointStore(tmp_path / "checkpoints"),
    )
    state = runtime.job_state
    job = state.create_job(total_records=1_000, chunk_size=100)
    job = state.request_worker_launch(job.job_id, max_attempts=3)
    state.mark_running(job.job_id, worker_generation=job.worker_generation)
    running = state.advance_job(job.job_id, worker_generation=job.worker_generation)

    def stop_after_first_pass(self, *, now=None):
        raise StopController

    monkeypatch.setattr(runner, "build_runtime", lambda: runtime)
    monkeypatch.setattr(
        runner.KubernetesReconciler, "reconcile", stop_after_first_pass
    )

    with pytest.raises(StopController):
        await runner.run_controller()

    after = repository.get(job.job_id)
    assert after is not None
    assert after.status == JobStatus.RUNNING
    assert after.recovery_count == 0
    assert after.storage_version == running.storage_version
