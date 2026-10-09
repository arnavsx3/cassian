from datetime import UTC, datetime, timedelta

import pytest

from cassian.controller.ec2_launcher import WorkerLaunchResult
from cassian.controller.job_controller import JobController
from cassian.controller.worker_dispatcher import PlacementSelection
from cassian.domain.models import ExecutionPlacement
from cassian.infra.job_repositories import FileJobRepository
from cassian.infra.queueing import InMemoryJobQueue
from cassian.placement.models import (
    CostEstimate,
    PlacementDecision,
    PlacementStrategyName,
    SpotPoolProfile,
    WorkerMarketType,
)
from cassian.services.job_state import AppState, WorkerFencedError


class NoLaunchDispatcher:
    def __init__(self) -> None:
        self.terminated_instance_ids: list[str] = []
        self.dispatch_calls: list[str] = []

    def select_placement(self, *, job) -> PlacementSelection:
        profile = SpotPoolProfile(
            instance_type="t3.micro",
            region="us-east-1",
            vcpus=job.required_vcpus,
            memory_gib=job.required_memory_gib,
            spot_price_per_hour=0.01,
            on_demand_price_per_hour=0.02,
            interruption_probability_per_hour=0.01,
        )
        return PlacementSelection(
            placement=ExecutionPlacement.SPOT,
            decision=PlacementDecision(
                strategy=PlacementStrategyName.RISK_AWARE,
                market_type=WorkerMarketType.SPOT,
                profile=profile,
                cost_estimate=CostEstimate(
                    base_compute_cost=0.01,
                    interruption_probability=0.01,
                    expected_recovery_cost=0.01,
                    expected_total_cost=0.02,
                ),
            ),
            source="strategy",
        )

    def dispatch(
        self,
        *,
        job,
        worker_generation: int,
        placement: ExecutionPlacement,
        decision: PlacementDecision | None,
    ) -> WorkerLaunchResult:
        self.dispatch_calls.append(job.job_id)
        raise AssertionError("A launch must not occur after the retry limit")

    def terminate(self, *, instance_id: str) -> None:
        self.terminated_instance_ids.append(instance_id)


def test_abandoned_job_fences_its_previous_worker(tmp_path) -> None:
    state = AppState(
        job_repository=FileJobRepository(base_path=tmp_path / "jobs")
    )
    job = state.create_job(total_records=100_000, chunk_size=50_000)
    state.mark_queued(job.job_id)

    launch = state.request_worker_launch(job.job_id, max_attempts=3)
    abandoned = state.abandon_job(job.job_id, reason="Old development test record.")

    assert abandoned.status == "ABANDONED"
    assert abandoned.failure_reason == "Old development test record."
    assert abandoned.worker_generation == launch.worker_generation + 1

    with pytest.raises(WorkerFencedError):
        state.record_worker_heartbeat(
            job.job_id,
            worker_generation=launch.worker_generation,
        )


@pytest.mark.asyncio
async def test_stale_job_is_failed_after_launch_attempt_limit(tmp_path) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    state = AppState(
        job_repository=FileJobRepository(base_path=tmp_path / "jobs")
    )
    dispatcher = NoLaunchDispatcher()

    job = state.create_job(total_records=100_000, chunk_size=50_000)
    state.mark_queued(job.job_id)
    first_launch = state.request_worker_launch(
        job.job_id,
        max_attempts=1,
        now=now - timedelta(minutes=5),
    )
    state.attach_worker_launch(
        job.job_id,
        worker_generation=first_launch.worker_generation,
        instance_id="i-old-worker",
        instance_type="t3.micro",
        market_type="spot",
    )

    controller = JobController(
        state=state,
        job_queue=InMemoryJobQueue(),
        worker_dispatcher=dispatcher,
        enqueue_jobs=False,
        max_worker_launch_attempts=1,
    )

    recovered = await controller.reconcile_stale_workers(
        stale_after=timedelta(seconds=90),
        now=now,
    )
    stored_job = state.get_job(job.job_id)

    assert recovered == []
    assert stored_job is not None
    assert stored_job.status == "FAILED"
    assert stored_job.failure_reason == "Exceeded maximum worker launch attempts (1)."
    assert dispatcher.terminated_instance_ids == ["i-old-worker"]
    assert dispatcher.dispatch_calls == []

    # Terminal jobs never enter the controller's stale-recovery set again.
    second_recovery = await controller.reconcile_stale_workers(
        stale_after=timedelta(seconds=90),
        now=now + timedelta(hours=1),
    )
    assert second_recovery == []
