from collections.abc import Iterable
from datetime import UTC, datetime

from cassian.domain.models import (
    AttemptStatus,
    ExecutionPlacement,
    FleetOverview,
    JobStatus,
    JobView,
)

ACTIVE_STATUSES = frozenset(
    {
        JobStatus.SUBMITTING,
        JobStatus.SUBMISSION_FAILED,
        JobStatus.QUEUED,
        JobStatus.RUNNING,
        JobStatus.INTERRUPTING,
        JobStatus.RECOVERING,
    }
)


def build_fleet_overview(
    jobs: Iterable[JobView],
    *,
    now: datetime | None = None,
) -> FleetOverview:
    job_list = list(jobs)
    jobs_by_status = {status.value: 0 for status in JobStatus}

    for job in job_list:
        jobs_by_status[job.status.value] += 1

    total_records = sum(job.total_records for job in job_list)
    processed_records = sum(job.processed_records for job in job_list)
    active_worker_ids = {
        job.worker_instance_id
        for job in job_list
        if job.status in ACTIVE_STATUSES and job.worker_instance_id is not None
    }

    processed_records_percent = 0.0
    if total_records > 0:
        processed_records_percent = round(
            (processed_records / total_records) * 100,
            2,
        )

    current_time = now or datetime.now(UTC)
    spot_runtime_seconds = 0.0
    on_demand_runtime_seconds = 0.0
    estimated_on_demand_baseline_cost = 0.0
    estimated_observed_worker_cost = 0.0
    has_on_demand_baseline = False
    fallback_count = 0
    checkpoint_ages: list[float] = []
    completed_durations: list[float] = []

    for job in job_list:
        had_interrupted_spot_attempt = False
        observed_cost_from_attempts = 0.0
        has_priced_attempt = False
        for attempt in job.attempts:
            if attempt.placement == ExecutionPlacement.ON_DEMAND and had_interrupted_spot_attempt:
                fallback_count += 1
            if (
                attempt.placement == ExecutionPlacement.SPOT
                and attempt.status == AttemptStatus.INTERRUPTED
            ):
                had_interrupted_spot_attempt = True

            if attempt.started_at is None:
                continue
            ended_at = attempt.ended_at or current_time
            runtime_seconds = max(0.0, (ended_at - attempt.started_at).total_seconds())
            if attempt.placement == ExecutionPlacement.SPOT:
                spot_runtime_seconds += runtime_seconds
            else:
                on_demand_runtime_seconds += runtime_seconds
            if attempt.hourly_rate is not None:
                observed_cost_from_attempts += runtime_seconds / 3600 * attempt.hourly_rate
                has_priced_attempt = True
            if job.on_demand_hourly_rate is not None:
                has_on_demand_baseline = True
                estimated_on_demand_baseline_cost += (
                    runtime_seconds / 3600 * job.on_demand_hourly_rate
                )

        estimated_observed_worker_cost += (
            observed_cost_from_attempts
            if has_priced_attempt
            else job.estimated_worker_compute_cost
        )

        if job.latest_checkpoint_at is not None and job.status in ACTIVE_STATUSES:
            checkpoint_ages.append(
                max(0.0, (current_time - job.latest_checkpoint_at).total_seconds())
            )
        if job.status == JobStatus.COMPLETED and job.attempts:
            started_at = min(attempt.requested_at for attempt in job.attempts)
            ended_at = max(
                (attempt.ended_at or current_time) for attempt in job.attempts
            )
            completed_durations.append(max(0.0, (ended_at - started_at).total_seconds()))

    return FleetOverview(
        generated_at=now or datetime.now(UTC),
        total_jobs=len(job_list),
        active_jobs=sum(job.status in ACTIVE_STATUSES for job in job_list),
        completed_jobs=jobs_by_status[JobStatus.COMPLETED.value],
        failed_jobs=jobs_by_status[JobStatus.FAILED.value],
        abandoned_jobs=jobs_by_status[JobStatus.ABANDONED.value],
        jobs_by_status=jobs_by_status,
        total_records=total_records,
        processed_records=processed_records,
        processed_records_percent=processed_records_percent,
        total_checkpoints=sum(job.checkpoint_count for job in job_list),
        total_recoveries=sum(job.recovery_count for job in job_list),
        total_spot_interruptions=sum(job.spot_interruption_count for job in job_list),
        active_worker_count=len(active_worker_ids),
        estimated_placement_cost=round(
            sum(job.placement_expected_total_cost or 0.0 for job in job_list),
            6,
        ),
        observed_worker_runtime_seconds=round(
            sum(job.worker_runtime_seconds for job in job_list),
            3,
        ),
        estimated_observed_worker_cost=round(estimated_observed_worker_cost, 6),
        spot_runtime_seconds=round(spot_runtime_seconds, 3),
        on_demand_runtime_seconds=round(on_demand_runtime_seconds, 3),
        fallback_count=fallback_count,
        recovery_successes=sum(
            job.status == JobStatus.COMPLETED and job.recovery_count > 0
            for job in job_list
        ),
        checkpoint_age_seconds_p95=_quantile(checkpoint_ages, 0.95),
        completed_job_duration_seconds_p50=_quantile(completed_durations, 0.5),
        completed_job_duration_seconds_p95=_quantile(completed_durations, 0.95),
        estimated_on_demand_baseline_cost=round(estimated_on_demand_baseline_cost, 6),
        estimated_savings=round(
            (
                estimated_on_demand_baseline_cost - estimated_observed_worker_cost
                if has_on_demand_baseline
                else 0.0
            ),
            6,
        ),
    )


def _quantile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = round((len(ordered) - 1) * quantile)
    return round(ordered[index], 3)
