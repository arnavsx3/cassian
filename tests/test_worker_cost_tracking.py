from datetime import UTC, datetime, timedelta

import pytest

from cassian.infra.checkpoints import FileCheckpointStore
from cassian.placement.models import (
    CostEstimate,
    PlacementDecision,
    PlacementStrategyName,
    SpotPoolProfile,
    WorkerMarketType,
)
from cassian.services.job_state import AppState


def test_completed_job_records_observed_spot_worker_cost(tmp_path) -> None:
    checkpoint_store = FileCheckpointStore(base_path=tmp_path / "checkpoints")
    state = AppState(checkpoint_store=checkpoint_store)

    job = state.create_job(total_records=50_000, chunk_size=50_000)
    state.mark_queued(job.job_id)

    launch = state.request_worker_launch(job.job_id, max_attempts=3)
    decision = PlacementDecision(
        strategy=PlacementStrategyName.RISK_AWARE,
        market_type=WorkerMarketType.SPOT,
        profile=SpotPoolProfile(
            instance_type="t3.micro",
            region="us-east-1",
            vcpus=2,
            memory_gib=1.0,
            spot_price_per_hour=0.0031,
            on_demand_price_per_hour=0.0104,
            interruption_probability_per_hour=0.003,
        ),
        cost_estimate=CostEstimate(
            base_compute_cost=0.001,
            interruption_probability=0.003,
            expected_recovery_cost=0.0,
            expected_total_cost=0.001,
        ),
    )
    state.record_placement_decision(
        job.job_id,
        worker_generation=launch.worker_generation,
        decision=decision,
        source="strategy",
    )

    started_at = datetime(2026, 9, 9, tzinfo=UTC)
    state.mark_running(job.job_id, worker_generation=launch.worker_generation)
    running_job = state.get_job(job.job_id)
    assert running_job is not None
    running_job.worker_started_at = started_at
    running_job.worker_heartbeat_at = started_at + timedelta(seconds=120)
    checkpoint_store.save_job(running_job)

    completed_job = state.advance_job(
        job.job_id,
        worker_generation=launch.worker_generation,
    )

    assert completed_job.status == "COMPLETED"
    assert completed_job.worker_runtime_seconds == 120.0
    assert completed_job.estimated_worker_compute_cost == 0.00010333333333333333
    assert completed_job.worker_runtime_accounted_generation == 1
    assert completed_job.pricing_source == "curated placement catalog"


def test_recovery_accounts_each_worker_generation_once(tmp_path) -> None:
    checkpoint_store = FileCheckpointStore(base_path=tmp_path / "checkpoints")
    state = AppState(checkpoint_store=checkpoint_store)

    job = state.create_job(total_records=100_000, chunk_size=50_000)
    state.mark_queued(job.job_id)

    launch = state.request_worker_launch(job.job_id, max_attempts=3)
    job = state.get_job(job.job_id)
    assert job is not None
    job.worker_hourly_rate = 0.036
    job.worker_started_at = datetime(2026, 9, 9, tzinfo=UTC)
    job.worker_heartbeat_at = job.worker_started_at + timedelta(seconds=300)
    checkpoint_store.save_job(job)

    recovered_job = state.begin_recovery(
        job.job_id,
        expected_generation=launch.worker_generation,
        now=job.worker_heartbeat_at + timedelta(seconds=90),
    )
    recovered_again = state.get_job(job.job_id)
    assert recovered_again is not None

    assert recovered_job.worker_runtime_seconds == 300.0
    assert recovered_job.estimated_worker_compute_cost == pytest.approx(0.003)
    assert recovered_again.worker_runtime_accounted_generation == 1
