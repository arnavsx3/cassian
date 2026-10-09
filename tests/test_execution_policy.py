from cassian.controller.worker_dispatcher import WorkerDispatcher
from cassian.core.config import Settings
from cassian.domain.models import (
    ExecutionPlacement,
    ExecutionPolicy,
    JobView,
)
from cassian.placement.models import WorkerMarketType


def test_spot_preferred_starts_on_spot() -> None:
    job = JobView.new(
        total_records=100_000,
        chunk_size=10_000,
        execution_policy=ExecutionPolicy.SPOT_PREFERRED,
        max_spot_interruptions=2,
    )

    assert job.next_execution_placement() == ExecutionPlacement.SPOT


def test_spot_preferred_falls_back_after_interruption_limit() -> None:
    job = JobView.new(
        total_records=100_000,
        chunk_size=10_000,
        execution_policy=ExecutionPolicy.SPOT_PREFERRED,
        max_spot_interruptions=2,
    )
    job.spot_interruption_count = 2

    assert job.next_execution_placement() == ExecutionPlacement.ON_DEMAND


def test_on_demand_only_never_starts_on_spot() -> None:
    job = JobView.new(
        total_records=100_000,
        chunk_size=10_000,
        execution_policy=ExecutionPolicy.ON_DEMAND_ONLY,
    )

    assert job.next_execution_placement() == ExecutionPlacement.ON_DEMAND


def test_dispatcher_uses_operational_policy_instead_of_risk_prediction() -> None:
    dispatcher = WorkerDispatcher(settings=Settings(aws_region="us-east-1"))
    spot_job = JobView.new(
        total_records=100_000,
        chunk_size=10_000,
        execution_policy=ExecutionPolicy.SPOT_PREFERRED,
    )
    on_demand_job = JobView.new(
        total_records=100_000,
        chunk_size=10_000,
        execution_policy=ExecutionPolicy.ON_DEMAND_ONLY,
    )

    spot_selection = dispatcher.select_placement(job=spot_job)
    on_demand_selection = dispatcher.select_placement(job=on_demand_job)

    assert spot_selection.decision.market_type == WorkerMarketType.SPOT
    assert on_demand_selection.decision.market_type == WorkerMarketType.ON_DEMAND
