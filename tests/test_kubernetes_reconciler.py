from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fakes import FileJobRepository, InMemoryCheckpointStore

from cassian.controller.job_controller import JobController
from cassian.controller.kubernetes_reconciler import KubernetesReconciler
from cassian.domain.models import (
    AttemptStatus,
    ExecutionPlacement,
    JobAttempt,
    JobStatus,
    JobView,
)
from cassian.infra.kubernetes_status import (
    KubernetesJobObservation,
    KubernetesJobState,
)
from cassian.services.job_state import AppState


def observed(state: KubernetesJobState, **kwargs) -> KubernetesJobObservation:
    return KubernetesJobObservation(state, **kwargs)


def test_pending_worker_is_not_recovered_before_it_can_heartbeat() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = JobView.new(total_records=100_000, chunk_size=50_000)
    job.worker_generation = 1
    job.worker_launch_requested_at = now - timedelta(minutes=10)
    reconciler = SimpleNamespace(
        stale_after=timedelta(seconds=90), pending_after=timedelta(minutes=15)
    )

    recovery = KubernetesReconciler._recovery_request(
        reconciler,  # type: ignore[arg-type]
        job=job,
        observation=observed(KubernetesJobState.PENDING),
        now=now,
    )

    assert recovery is None


def test_running_worker_with_stale_heartbeat_is_recovered() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = JobView.new(total_records=100_000, chunk_size=50_000)
    job.worker_generation = 1
    job.worker_heartbeat_at = now - timedelta(minutes=10)
    reconciler = SimpleNamespace(stale_after=timedelta(seconds=90), pending_after=None)

    recovery = KubernetesReconciler._recovery_request(
        reconciler,  # type: ignore[arg-type]
        job=job,
        observation=observed(KubernetesJobState.RUNNING),
        now=now,
    )

    assert recovery == ("Worker heartbeat exceeded the configured timeout", False)


def test_pending_worker_is_recovered_after_the_pending_timeout() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = JobView.new(total_records=100_000, chunk_size=50_000)
    job.worker_generation = 1
    job.worker_launch_requested_at = now - timedelta(minutes=11)
    reconciler = SimpleNamespace(
        stale_after=timedelta(seconds=90), pending_after=timedelta(minutes=10)
    )

    recovery = KubernetesReconciler._recovery_request(
        reconciler,  # type: ignore[arg-type]
        job=job,
        observation=observed(KubernetesJobState.PENDING),
        now=now,
    )

    assert recovery == ("Worker Pod did not start running within 600s", False)


def test_newly_running_worker_is_not_stale_after_a_long_pending_wait() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = JobView.new(total_records=100_000, chunk_size=50_000)
    job.worker_generation = 1
    job.worker_launch_requested_at = now - timedelta(minutes=8)
    reconciler = SimpleNamespace(
        stale_after=timedelta(seconds=90), pending_after=timedelta(minutes=10)
    )

    recovery = KubernetesReconciler._recovery_request(
        reconciler,  # type: ignore[arg-type]
        job=job,
        observation=observed(
            KubernetesJobState.RUNNING, running_since=now - timedelta(seconds=5)
        ),
        now=now,
    )

    assert recovery is None


@pytest.mark.parametrize("disrupted", [True, False])
def test_failed_job_recovery_carries_the_pod_disruption_flag(disrupted) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = JobView.new(total_records=100_000, chunk_size=50_000)
    job.worker_generation = 1
    job.attempts = [
        JobAttempt(generation=1, placement=ExecutionPlacement.SPOT, requested_at=now)
    ]
    reconciler = KubernetesReconciler(
        controller=SimpleNamespace(),  # type: ignore[arg-type]
        inspector=SimpleNamespace(),  # type: ignore[arg-type]
        stale_after=timedelta(seconds=90),
    )

    assert reconciler._recovery_request(
        job=job,
        observation=observed(
            KubernetesJobState.FAILED,
            reason="BackoffLimitExceeded",
            disrupted=disrupted,
        ),
        now=now,
    ) == ("BackoffLimitExceeded", disrupted)


class StubDispatcher:
    def __init__(self) -> None:
        self.launches: list[tuple[int, ExecutionPlacement]] = []
        self.stopped: list[int] = []

    def dispatch(self, *, job, worker_generation, placement) -> str:
        self.launches.append((worker_generation, placement))
        return f"job-{worker_generation}/uid"

    def stop(self, *, job_id: str, worker_generation: int) -> None:
        self.stopped.append(worker_generation)


class StubInspector:
    def __init__(self, observation: KubernetesJobObservation) -> None:
        self.observation = observation

    def inspect(self, *, name: str, pod_selector: str | None = None):
        return self.observation


def launched_spot_job(tmp_path, *, max_spot_interruptions: int = 2):
    state = AppState(FileJobRepository(tmp_path), InMemoryCheckpointStore())
    dispatcher = StubDispatcher()
    controller = JobController(
        state=state,
        worker_dispatcher=dispatcher,
        max_worker_launch_attempts=3,
    )
    job = state.create_job(
        total_records=1_000,
        chunk_size=100,
        max_spot_interruptions=max_spot_interruptions,
    )
    job = controller._launch_worker(job.job_id)
    state.mark_running(job.job_id, worker_generation=job.worker_generation)
    return state, controller, dispatcher, job


def reconcile_once(controller, observation) -> None:
    KubernetesReconciler(
        controller=controller,
        inspector=StubInspector(observation),  # type: ignore[arg-type]
        stale_after=timedelta(seconds=90),
    ).reconcile()


def test_sigterm_and_pod_disruption_count_one_spot_interruption(tmp_path) -> None:
    state, controller, _, job = launched_spot_job(tmp_path)
    state.mark_worker_interruption(
        job.job_id,
        worker_generation=job.worker_generation,
        action="Worker received SIGTERM before Kubernetes eviction",
    )

    reconcile_once(
        controller,
        observed(
            KubernetesJobState.FAILED,
            reason="BackoffLimitExceeded: EvictionByEvictionAPI",
            disrupted=True,
        ),
    )

    recovered = state.get_job(job.job_id)
    assert recovered.spot_interruption_count == 1
    assert recovered.attempts[0].status == AttemptStatus.INTERRUPTED
    assert recovered.attempts[-1].placement == ExecutionPlacement.SPOT


def test_disruption_without_sigterm_still_counts_as_spot_interruption(
    tmp_path,
) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)

    reconcile_once(
        controller,
        observed(
            KubernetesJobState.FAILED,
            reason="BackoffLimitExceeded: Pod was deleted before it finished",
            disrupted=True,
        ),
    )

    recovered = state.get_job(job.job_id)
    assert recovered.spot_interruption_count == 1
    assert recovered.attempts[0].status == AttemptStatus.INTERRUPTED
    assert dispatcher.launches[-1] == (2, ExecutionPlacement.SPOT)


def test_repeated_spot_disruptions_fall_back_to_on_demand(tmp_path) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)
    disruption = observed(
        KubernetesJobState.FAILED,
        reason="BackoffLimitExceeded: DeletionByPodGC",
        disrupted=True,
    )

    reconcile_once(controller, disruption)
    reconcile_once(controller, disruption)

    recovered = state.get_job(job.job_id)
    assert recovered.spot_interruption_count == 2
    assert dispatcher.launches[-1] == (3, ExecutionPlacement.ON_DEMAND)


def test_workload_failure_is_not_a_spot_interruption(tmp_path) -> None:
    state, controller, _, job = launched_spot_job(tmp_path)

    reconcile_once(
        controller,
        observed(KubernetesJobState.FAILED, reason="BackoffLimitExceeded"),
    )

    recovered = state.get_job(job.job_id)
    assert recovered.spot_interruption_count == 0
    assert recovered.attempts[0].status == AttemptStatus.FAILED


SPOT_DISRUPTION = KubernetesJobObservation(
    KubernetesJobState.FAILED,
    reason="BackoffLimitExceeded: EvictionByEvictionAPI",
    disrupted=True,
)
WORKLOAD_FAILURE = KubernetesJobObservation(
    KubernetesJobState.FAILED, reason="BackoffLimitExceeded"
)


def test_spot_interruptions_do_not_spend_the_launch_budget(tmp_path) -> None:
    state, controller, dispatcher, job = launched_spot_job(
        tmp_path, max_spot_interruptions=4
    )

    for _ in range(4):
        reconcile_once(controller, SPOT_DISRUPTION)

    recovered = state.get_job(job.job_id)
    assert recovered.status == JobStatus.RECOVERING
    assert recovered.spot_interruption_count == 4
    assert dispatcher.launches[-1] == (5, ExecutionPlacement.ON_DEMAND)


def test_on_demand_disruption_after_fallback_is_relaunched(tmp_path) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)

    reconcile_once(controller, SPOT_DISRUPTION)
    reconcile_once(controller, SPOT_DISRUPTION)
    reconcile_once(controller, SPOT_DISRUPTION)

    recovered = state.get_job(job.job_id)
    assert recovered.status == JobStatus.RECOVERING
    assert recovered.spot_interruption_count == 2
    assert recovered.attempts[2].placement == ExecutionPlacement.ON_DEMAND
    assert recovered.attempts[2].status == AttemptStatus.INTERRUPTED
    assert dispatcher.launches[-1] == (4, ExecutionPlacement.ON_DEMAND)


def test_workload_failures_exhaust_the_launch_budget(tmp_path) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)

    for _ in range(3):
        reconcile_once(controller, WORKLOAD_FAILURE)

    failed = state.get_job(job.job_id)
    assert failed.status == JobStatus.FAILED
    assert failed.failure_reason == "Exceeded maximum worker launch attempts (3)."
    assert len(dispatcher.launches) == 3


def test_succeeded_kubernetes_job_for_an_incomplete_job_is_recovered(
    tmp_path,
) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)

    reconcile_once(controller, observed(KubernetesJobState.SUCCEEDED))

    recovered = state.get_job(job.job_id)
    assert recovered.status == JobStatus.RECOVERING
    assert recovered.attempts[0].status == AttemptStatus.FAILED
    assert recovered.attempts[0].failure_reason == (
        "Kubernetes Job succeeded before the job completed"
    )
    assert dispatcher.launches[-1] == (2, ExecutionPlacement.SPOT)


class CompletingInspector:
    """Completes the job between the reconciler's list and its recovery."""

    def __init__(self, state: AppState, job_id: str, generation: int) -> None:
        self.state = state
        self.job_id = job_id
        self.generation = generation

    def inspect(self, *, name: str, pod_selector: str | None = None):
        while self.state.get_job(self.job_id).status != JobStatus.COMPLETED:
            self.state.advance_job(self.job_id, worker_generation=self.generation)
        return observed(KubernetesJobState.SUCCEEDED)


def test_job_completed_during_reconciliation_is_not_relaunched(tmp_path) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)

    KubernetesReconciler(
        controller=controller,
        inspector=CompletingInspector(  # type: ignore[arg-type]
            state, job.job_id, job.worker_generation
        ),
        stale_after=timedelta(seconds=90),
    ).reconcile()

    assert state.get_job(job.job_id).status == JobStatus.COMPLETED
    assert len(dispatcher.launches) == 1


def test_stale_running_attempt_is_deleted_after_its_replacement(tmp_path) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)
    stale = datetime.now(UTC) - timedelta(minutes=10)
    current = state.get_job(job.job_id)
    current.worker_heartbeat_at = stale
    state.job_repository.save(current)

    reconcile_once(controller, observed(KubernetesJobState.RUNNING))

    assert dispatcher.launches[-1][0] == 2
    assert dispatcher.stopped == [1]


def test_failed_attempt_job_is_kept_for_inspection(tmp_path) -> None:
    _, controller, dispatcher, _ = launched_spot_job(tmp_path)

    reconcile_once(controller, WORKLOAD_FAILURE)

    assert dispatcher.launches[-1][0] == 2
    assert dispatcher.stopped == []


def test_active_attempt_is_deleted_when_the_launch_budget_is_spent(
    tmp_path,
) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)
    reconcile_once(controller, WORKLOAD_FAILURE)
    reconcile_once(controller, WORKLOAD_FAILURE)
    current = state.get_job(job.job_id)
    current.worker_launch_requested_at = datetime.now(UTC) - timedelta(hours=1)
    state.job_repository.save(current)

    KubernetesReconciler(
        controller=controller,
        inspector=StubInspector(observed(KubernetesJobState.PENDING)),  # type: ignore[arg-type]
        stale_after=timedelta(seconds=90),
        pending_after=timedelta(minutes=10),
    ).reconcile()

    assert state.get_job(job.job_id).status == JobStatus.FAILED
    assert dispatcher.stopped == [3]


def test_abandoning_a_kubernetes_job_deletes_its_active_attempt(tmp_path) -> None:
    _, controller, dispatcher, job = launched_spot_job(tmp_path)

    abandoned = controller.abandon_job(job.job_id, reason="Operator stopped it")

    assert abandoned.status == JobStatus.ABANDONED
    assert dispatcher.stopped == [1]


def test_failure_to_delete_an_old_job_does_not_block_recovery(tmp_path) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path)

    def refuse(**_):
        raise RuntimeError("Kubernetes API unavailable")

    dispatcher.stop = refuse  # type: ignore[method-assign]
    current = state.get_job(job.job_id)
    current.worker_heartbeat_at = datetime.now(UTC) - timedelta(minutes=10)
    state.job_repository.save(current)

    reconcile_once(controller, observed(KubernetesJobState.RUNNING))

    assert state.get_job(job.job_id).worker_generation == 2


def test_spot_attempt_that_never_started_falls_back_to_on_demand(tmp_path) -> None:
    state, controller, dispatcher, job = launched_spot_job(tmp_path, max_spot_interruptions=5)
    current = state.get_job(job.job_id)
    current.worker_launch_requested_at = datetime.now(UTC) - timedelta(hours=1)
    state.job_repository.save(current)

    KubernetesReconciler(
        controller=controller,
        inspector=StubInspector(observed(KubernetesJobState.PENDING)),  # type: ignore[arg-type]
        stale_after=timedelta(seconds=90),
        pending_after=timedelta(minutes=10),
    ).reconcile()

    recovered = state.get_job(job.job_id)
    assert recovered.spot_capacity_unavailable
    assert recovered.spot_interruption_count == 0
    assert dispatcher.launches[-1] == (2, ExecutionPlacement.ON_DEMAND)


def test_job_stranded_before_its_first_worker_is_launched(tmp_path) -> None:
    state = AppState(FileJobRepository(tmp_path), InMemoryCheckpointStore())
    dispatcher = StubDispatcher()
    controller = JobController(state=state, worker_dispatcher=dispatcher)
    stranded = state.create_job(total_records=1_000, chunk_size=100)
    state.mark_queued(stranded.job_id)
    current = state.get_job(stranded.job_id)
    current.created_at = datetime.now(UTC) - timedelta(minutes=5)
    state.job_repository.save(current)
    fresh = state.create_job(total_records=1_000, chunk_size=100)

    reconcile_once(controller, observed(KubernetesJobState.MISSING))

    assert state.get_job(stranded.job_id).worker_generation == 1
    assert state.get_job(fresh.job_id).worker_generation == 0
    assert dispatcher.launches == [(1, ExecutionPlacement.SPOT)]
