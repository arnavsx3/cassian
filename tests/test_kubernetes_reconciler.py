from datetime import UTC, datetime, timedelta

from cassian.controller.ec2_launcher import WorkerLaunchResult
from cassian.controller.job_controller import JobController
from cassian.controller.kubernetes_reconciler import KubernetesReconciler
from cassian.controller.worker_dispatcher import PlacementSelection
from cassian.domain.models import ExecutionPlacement, JobStatus
from cassian.infra.job_repositories import FileJobRepository
from cassian.infra.kubernetes_jobs import kubernetes_job_name
from cassian.infra.kubernetes_status import (
    KubernetesJobObservation,
    KubernetesJobState,
)
from cassian.infra.queueing import InMemoryJobQueue
from cassian.services.job_state import AppState


class DispatcherStub:
    def __init__(self) -> None:
        self.placements: list[ExecutionPlacement] = []

    def select_placement(self, *, job) -> PlacementSelection:
        return PlacementSelection(
            placement=job.next_execution_placement(),
            source="operational_policy",
        )

    def dispatch(
        self,
        *,
        job,
        worker_generation: int,
        placement: ExecutionPlacement,
        decision,
    ) -> WorkerLaunchResult:
        assert decision is None
        self.placements.append(placement)
        return WorkerLaunchResult(
            instance_id=f"cassian-worker-{job.job_id}-{worker_generation}/uid",
            instance_type="kubernetes-job",
            market_type=placement.value,
        )

    def terminate(self, *, instance_id: str) -> None:
        return None


class InspectorStub:
    def __init__(self) -> None:
        self.observations: dict[str, KubernetesJobObservation] = {}

    def inspect(self, *, name: str) -> KubernetesJobObservation:
        return self.observations.get(
            name,
            KubernetesJobObservation(KubernetesJobState.RUNNING),
        )


def build_controller(tmp_path) -> tuple[JobController, DispatcherStub, AppState]:
    state = AppState(job_repository=FileJobRepository(base_path=tmp_path / "jobs"))
    dispatcher = DispatcherStub()
    return (
        JobController(
            state=state,
            job_queue=InMemoryJobQueue(),
            worker_dispatcher=dispatcher,
            enqueue_jobs=False,
            max_worker_launch_attempts=5,
        ),
        dispatcher,
        state,
    )


def launch_job(state: AppState, controller: JobController, *, max_spot_interruptions=2):
    job = state.create_job(
        total_records=100_000,
        chunk_size=50_000,
        max_spot_interruptions=max_spot_interruptions,
    )
    state.mark_queued(job.job_id)
    return controller._launch_worker(job.job_id)


def reconcile(controller, inspector, *, now):
    return KubernetesReconciler(
        controller=controller,
        inspector=inspector,
        stale_after=timedelta(seconds=90),
    ).reconcile(now=now)


def test_reconciler_replaces_missing_kubernetes_job(tmp_path) -> None:
    controller, dispatcher, state = build_controller(tmp_path)
    first = launch_job(state, controller)
    inspector = InspectorStub()
    inspector.observations[kubernetes_job_name(job_id=first.job_id, generation=1)] = (
        KubernetesJobObservation(KubernetesJobState.MISSING)
    )

    replacements = reconcile(
        controller, inspector, now=datetime(2026, 1, 1, tzinfo=UTC)
    )

    assert len(replacements) == 1
    assert replacements[0].worker_generation == 2
    assert replacements[0].attempts[0].status == "failed"
    assert dispatcher.placements == [ExecutionPlacement.SPOT, ExecutionPlacement.SPOT]


def test_reconciler_records_workload_job_failure_without_spot_interruption(tmp_path) -> None:
    controller, _, state = build_controller(tmp_path)
    first = launch_job(state, controller)
    inspector = InspectorStub()
    inspector.observations[kubernetes_job_name(job_id=first.job_id, generation=1)] = (
        KubernetesJobObservation(KubernetesJobState.FAILED, "Error")
    )

    replacement = reconcile(
        controller, inspector, now=datetime(2026, 1, 1, tzinfo=UTC)
    )[0]

    assert replacement.spot_interruption_count == 0
    assert replacement.attempts[0].failure_reason == "Error"
    assert replacement.attempts[0].status == "failed"


def test_reconciler_falls_back_to_on_demand_after_confirmed_spot_interruption(
    tmp_path,
) -> None:
    controller, dispatcher, state = build_controller(tmp_path)
    first = launch_job(state, controller, max_spot_interruptions=1)
    inspector = InspectorStub()
    inspector.observations[kubernetes_job_name(job_id=first.job_id, generation=1)] = (
        KubernetesJobObservation(KubernetesJobState.FAILED, "SpotInterruption")
    )

    replacement = reconcile(
        controller, inspector, now=datetime(2026, 1, 1, tzinfo=UTC)
    )[0]

    assert replacement.spot_interruption_count == 1
    assert replacement.attempts[0].status == "interrupted"
    assert replacement.attempts[1].placement == ExecutionPlacement.ON_DEMAND
    assert dispatcher.placements == [ExecutionPlacement.SPOT, ExecutionPlacement.ON_DEMAND]


def test_reconciler_replaces_worker_with_stale_heartbeat(tmp_path) -> None:
    controller, _, state = build_controller(tmp_path)
    first = launch_job(state, controller)
    stale_at = datetime(2026, 1, 1, tzinfo=UTC)
    job = state.get_job(first.job_id)
    assert job is not None
    job.worker_heartbeat_at = stale_at - timedelta(minutes=2)
    state.job_repository.save(job)

    replacements = reconcile(controller, InspectorStub(), now=stale_at)

    assert [job.worker_generation for job in replacements] == [2]


def test_reconciler_never_retries_terminal_job(tmp_path) -> None:
    controller, dispatcher, state = build_controller(tmp_path)
    first = launch_job(state, controller)
    state.mark_failed(first.job_id, reason="operator decision")
    inspector = InspectorStub()
    inspector.observations[kubernetes_job_name(job_id=first.job_id, generation=1)] = (
        KubernetesJobObservation(KubernetesJobState.MISSING)
    )

    assert reconcile(controller, inspector, now=datetime(2026, 1, 1, tzinfo=UTC)) == []
    assert state.get_job(first.job_id).status == JobStatus.FAILED
    assert dispatcher.placements == [ExecutionPlacement.SPOT]


def test_repeated_reconciliation_does_not_duplicate_replacement(tmp_path) -> None:
    controller, dispatcher, state = build_controller(tmp_path)
    first = launch_job(state, controller)
    inspector = InspectorStub()
    first_name = kubernetes_job_name(job_id=first.job_id, generation=1)
    inspector.observations[first_name] = KubernetesJobObservation(KubernetesJobState.MISSING)
    now = datetime(2026, 1, 1, tzinfo=UTC)

    reconcile(controller, inspector, now=now)
    replacements = reconcile(controller, inspector, now=now)

    assert replacements == []
    stored = state.get_job(first.job_id)
    assert stored is not None
    assert stored.worker_generation == 2
    assert len(stored.attempts) == 2
    assert dispatcher.placements == [ExecutionPlacement.SPOT, ExecutionPlacement.SPOT]
