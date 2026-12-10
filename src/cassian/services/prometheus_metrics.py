"""Low-cardinality Prometheus metrics derived from persisted job state."""

import threading
import time
from collections.abc import Callable, Iterable

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Gauge,
    generate_latest,
)

from cassian.domain.models import JobStatus, JobView
from cassian.services.observability import build_fleet_overview


class CassianPrometheusMetrics:
    def __init__(
        self,
        *,
        cache_seconds: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._cached: tuple[float, bytes] | None = None
        self.registry = CollectorRegistry()
        self.jobs_by_status = Gauge(
            "cassian_jobs_by_status",
            "Current Cassian jobs by lifecycle status.",
            ["status"],
            registry=self.registry,
        )
        self.processed_records = Gauge(
            "cassian_processed_records",
            "Records processed across all Cassian jobs.",
            registry=self.registry,
        )
        self.checkpoints = Gauge(
            "cassian_checkpoints",
            "Checkpoints published across all Cassian jobs.",
            registry=self.registry,
        )
        self.recoveries = Gauge(
            "cassian_recoveries",
            "Recovery attempts across all Cassian jobs.",
            registry=self.registry,
        )
        self.spot_interruptions = Gauge(
            "cassian_spot_interruptions",
            "Confirmed Spot interruptions across all Cassian jobs.",
            registry=self.registry,
        )
        self.worker_runtime = Gauge(
            "cassian_worker_runtime_seconds",
            "Observed worker runtime by placement.",
            ["placement"],
            registry=self.registry,
        )
        self.fallbacks = Gauge(
            "cassian_on_demand_fallbacks",
            "On-Demand replacement attempts following a Spot interruption.",
            registry=self.registry,
        )
        self.recovery_successes = Gauge(
            "cassian_recovery_successes",
            "Completed jobs that recovered at least once.",
            registry=self.registry,
        )
        self.checkpoint_age_p95 = Gauge(
            "cassian_checkpoint_age_seconds_p95",
            "95th percentile checkpoint age for active jobs.",
            registry=self.registry,
        )
        self.completed_duration = Gauge(
            "cassian_completed_job_duration_seconds",
            "Completed job duration quantiles.",
            ["quantile"],
            registry=self.registry,
        )
        self.on_demand_baseline_cost = Gauge(
            "cassian_estimated_on_demand_baseline_cost",
            "Estimated cost at configured On-Demand rates.",
            registry=self.registry,
        )
        self.estimated_savings = Gauge(
            "cassian_estimated_savings",
            "Estimated savings versus configured On-Demand rates.",
            registry=self.registry,
        )

    def render_cached(
        self, load_jobs: Callable[[], Iterable[JobView]]
    ) -> tuple[bytes, str]:
        """Render metrics, reusing a recent result instead of rescanning jobs.

        Loading jobs scans the whole job table, so scrapes within
        ``cache_seconds`` of the last scan share its result. The lock also
        keeps concurrent scrapes from interleaving updates to the shared
        gauges, since the route runs in FastAPI's threadpool.
        """
        with self._lock:
            now = self._clock()
            if self._cached is not None and now - self._cached[0] < self._cache_seconds:
                return self._cached[1], CONTENT_TYPE_LATEST
            payload, media_type = self.render(load_jobs())
            self._cached = (now, payload)
            return payload, media_type

    def render(self, jobs: Iterable[JobView]) -> tuple[bytes, str]:
        overview = build_fleet_overview(jobs)
        for status in JobStatus:
            self.jobs_by_status.labels(status=status.value).set(
                overview.jobs_by_status[status.value]
            )
        self.processed_records.set(overview.processed_records)
        self.checkpoints.set(overview.total_checkpoints)
        self.recoveries.set(overview.total_recoveries)
        self.spot_interruptions.set(overview.total_spot_interruptions)
        self.worker_runtime.labels(placement="spot").set(overview.spot_runtime_seconds)
        self.worker_runtime.labels(placement="on_demand").set(
            overview.on_demand_runtime_seconds
        )
        self.fallbacks.set(overview.fallback_count)
        self.recovery_successes.set(overview.recovery_successes)
        self.checkpoint_age_p95.set(overview.checkpoint_age_seconds_p95 or 0)
        self.completed_duration.labels(quantile="0.5").set(
            overview.completed_job_duration_seconds_p50 or 0
        )
        self.completed_duration.labels(quantile="0.95").set(
            overview.completed_job_duration_seconds_p95 or 0
        )
        self.on_demand_baseline_cost.set(overview.estimated_on_demand_baseline_cost)
        self.estimated_savings.set(overview.estimated_savings)
        return generate_latest(self.registry), CONTENT_TYPE_LATEST
