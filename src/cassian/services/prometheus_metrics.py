"""Low-cardinality Prometheus metrics derived from persisted job state."""

from collections.abc import Iterable

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Gauge,
    generate_latest,
)

from cassian.domain.models import JobStatus, JobView
from cassian.services.observability import build_fleet_overview


class CassianPrometheusMetrics:
    def __init__(self) -> None:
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
        return generate_latest(self.registry), CONTENT_TYPE_LATEST
