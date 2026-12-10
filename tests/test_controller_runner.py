import pytest
from fakes import (
    FakeKubernetesBatchClient,
    FileCheckpointStore,
    FileJobRepository,
    kubernetes_settings,
)

from cassian.controller import runner
from cassian.domain.models import JobStatus
from cassian.runtime import build_runtime


class StopController(Exception):
    pass


@pytest.mark.asyncio
async def test_controller_restart_leaves_running_jobs_untouched(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(
        runner, "build_in_cluster_kubernetes_client", lambda: object()
    )
    monkeypatch.setattr(runner, "build_in_cluster_pod_client", lambda: object())
    repository = FileJobRepository(base_path=tmp_path / "jobs")
    runtime = build_runtime(
        settings=kubernetes_settings(),
        job_repository=repository,
        checkpoint_store=FileCheckpointStore(tmp_path / "checkpoints"),
        kubernetes_client=FakeKubernetesBatchClient(),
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
