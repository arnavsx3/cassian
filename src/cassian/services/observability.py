from collections.abc import Iterable
from datetime import UTC, datetime

from cassian.domain.models import FleetOverview, JobStatus, JobView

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
        estimated_observed_worker_cost=round(
            sum(job.estimated_worker_compute_cost for job in job_list),
            6,
        ),
    )
