from datetime import UTC, datetime

from cassian.domain.models import (
    AttemptStatus,
    ExecutionPlacement,
    JobAttempt,
    JobStatus,
    JobView,
)
from cassian.services.observability import build_fleet_overview
from cassian.services.prometheus_metrics import CassianPrometheusMetrics

NOW = datetime(2026, 9, 9, 12, 10, tzinfo=UTC)


def make_job(
    *,
    status: JobStatus,
    total_records: int,
    processed_records: int,
    checkpoint_count: int = 0,
    recovery_count: int = 0,
    spot_interruption_count: int = 0,
    running_since: datetime | None = None,
) -> JobView:
    job = JobView.new(total_records=total_records, chunk_size=50_000)
    job.status = status
    job.processed_records = processed_records
    job.checkpoint_count = checkpoint_count
    job.recovery_count = recovery_count
    job.spot_interruption_count = spot_interruption_count
    if running_since is not None:
        job.worker_generation = 1
        job.attempts = [
            JobAttempt(
                generation=1,
                placement=ExecutionPlacement.SPOT,
                status=AttemptStatus.RUNNING,
                requested_at=running_since,
                started_at=running_since,
            )
        ]
    return job


def test_build_fleet_overview_aggregates_job_health() -> None:
    overview = build_fleet_overview(
        [
            make_job(
                status=JobStatus.COMPLETED,
                total_records=100,
                processed_records=100,
                checkpoint_count=2,
            ),
            make_job(
                status=JobStatus.RECOVERING,
                total_records=200,
                processed_records=80,
                checkpoint_count=3,
                recovery_count=1,
                spot_interruption_count=1,
                running_since=datetime(2026, 9, 9, 12, 8, tzinfo=UTC),
            ),
            make_job(
                status=JobStatus.FAILED,
                total_records=100,
                processed_records=20,
                recovery_count=2,
                spot_interruption_count=2,
            ),
            make_job(
                status=JobStatus.ABANDONED,
                total_records=100,
                processed_records=0,
            ),
        ],
        now=NOW,
    )

    assert overview.generated_at == NOW
    assert overview.total_jobs == 4
    assert overview.active_jobs == 1
    assert overview.completed_jobs == 1
    assert overview.failed_jobs == 1
    assert overview.abandoned_jobs == 1
    assert overview.jobs_by_status["RECOVERING"] == 1
    assert overview.total_records == 500
    assert overview.processed_records == 200
    assert overview.processed_records_percent == 40.0
    assert overview.total_checkpoints == 5
    assert overview.total_recoveries == 3
    assert overview.total_spot_interruptions == 3
    assert overview.active_worker_count == 1
    assert overview.observed_worker_runtime_seconds == 120.0


def test_fleet_overview_measures_runtime_by_placement_and_fallbacks() -> None:
    started_at = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)
    spot_ended_at = datetime(2026, 9, 9, 12, 2, tzinfo=UTC)
    completed_at = datetime(2026, 9, 9, 12, 4, tzinfo=UTC)
    job = make_job(
        status=JobStatus.COMPLETED,
        total_records=100,
        processed_records=100,
        recovery_count=1,
    )
    job.attempts = [
        JobAttempt(
            generation=1,
            placement=ExecutionPlacement.SPOT,
            status=AttemptStatus.INTERRUPTED,
            requested_at=started_at,
            started_at=started_at,
            ended_at=spot_ended_at,
        ),
        JobAttempt(
            generation=2,
            placement=ExecutionPlacement.ON_DEMAND,
            status=AttemptStatus.SUCCEEDED,
            requested_at=spot_ended_at,
            started_at=spot_ended_at,
            ended_at=completed_at,
        ),
    ]

    overview = build_fleet_overview([job], now=completed_at)

    assert overview.spot_runtime_seconds == 120.0
    assert overview.on_demand_runtime_seconds == 120.0
    assert overview.fallback_count == 1
    assert overview.recovery_successes == 1
    assert overview.completed_job_duration_seconds_p50 == 240.0
    assert overview.completed_job_duration_seconds_p95 == 240.0

    payload, _ = CassianPrometheusMetrics().render([job])
    rendered = payload.decode()
    assert 'cassian_worker_runtime_seconds{placement="spot"} 120.0' in rendered
    assert "cassian_on_demand_fallbacks 1.0" in rendered


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_cached_metrics_reuse_a_recent_job_scan() -> None:
    clock = FakeClock()
    metrics = CassianPrometheusMetrics(cache_seconds=15, clock=clock)
    scans = 0

    def load_jobs():
        nonlocal scans
        scans += 1
        return []

    first, _ = metrics.render_cached(load_jobs)
    clock.now = 14.9
    second, _ = metrics.render_cached(load_jobs)
    clock.now = 15.0
    metrics.render_cached(load_jobs)

    assert second == first
    assert scans == 2


def test_zero_cache_seconds_scans_on_every_scrape() -> None:
    metrics = CassianPrometheusMetrics(cache_seconds=0, clock=FakeClock())
    scans = 0

    def load_jobs():
        nonlocal scans
        scans += 1
        return []

    metrics.render_cached(load_jobs)
    metrics.render_cached(load_jobs)

    assert scans == 2
