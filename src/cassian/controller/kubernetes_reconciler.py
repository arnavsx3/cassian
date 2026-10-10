"""Idempotent reconciliation between Cassian state and Kubernetes Jobs."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from cassian.controller.job_controller import JobController
from cassian.domain.models import JobStatus, JobView
from cassian.infra.kubernetes_jobs import kubernetes_job_name
from cassian.infra.kubernetes_status import (
    KubernetesJobInspector,
    KubernetesJobState,
)
from cassian.services.job_repository import JobRepositoryConflictError
from cassian.services.job_state import WorkerFencedError, WorkerLaunchLimitExceeded

logger = logging.getLogger(__name__)

_TERMINAL_STATUSES = {
    JobStatus.COMPLETED,
    JobStatus.FAILED,
    JobStatus.ABANDONED,
    JobStatus.SUBMISSION_FAILED,
}


class KubernetesReconciler:
    def __init__(
        self,
        *,
        controller: JobController,
        inspector: KubernetesJobInspector,
        stale_after: timedelta,
    ) -> None:
        self.controller = controller
        self.inspector = inspector
        self.stale_after = stale_after

    def reconcile(self, *, now: datetime | None = None) -> list[JobView]:
        current_time = now or datetime.now(UTC)
        replacements: list[JobView] = []

        for job in self.controller.list_jobs():
            if job.status in _TERMINAL_STATUSES or job.worker_generation < 1:
                continue

            observation = self.inspector.inspect(
                name=kubernetes_job_name(
                    job_id=job.job_id,
                    generation=job.worker_generation,
                )
            )
            recovery = self._recovery_request(
                job=job,
                state=observation.state,
                reason=observation.reason,
                now=current_time,
            )
            if recovery is None:
                continue

            reason, confirmed_spot_interruption = recovery
            try:
                replacements.append(
                    self.controller.recover_attempt(
                        job_id=job.job_id,
                        expected_generation=job.worker_generation,
                        reason=reason,
                        confirmed_spot_interruption=confirmed_spot_interruption,
                        now=current_time,
                    )
                )
            except (JobRepositoryConflictError, WorkerFencedError):
                logger.info(
                    "Skipping Kubernetes recovery for job %s because it changed",
                    job.job_id,
                )
            except WorkerLaunchLimitExceeded:
                logger.warning(
                    "Job %s exhausted worker launch attempts and was marked FAILED",
                    job.job_id,
                )
            except Exception:
                logger.exception("Failed to reconcile Kubernetes Job for %s", job.job_id)

        return replacements

    def _recovery_request(
        self,
        *,
        job: JobView,
        state: KubernetesJobState,
        reason: str | None,
        now: datetime,
    ) -> tuple[str, bool] | None:
        if state == KubernetesJobState.MISSING:
            return ("Kubernetes Job is missing", False)
        if state == KubernetesJobState.FAILED:
            failure_reason = reason or "Kubernetes Job failed"
            confirmed_spot_interruption = self._is_spot_interruption(
                job=job,
                reason=failure_reason,
            )
            return (failure_reason, confirmed_spot_interruption)
        # A Pending Job has not started its worker, so it cannot heartbeat yet.
        # Treating its launch request as a heartbeat causes capacity shortages to
        # churn through recovery attempts before the scheduler can place it.
        if state == KubernetesJobState.RUNNING:
            last_signal = job.worker_heartbeat_at or job.worker_launch_requested_at
            if last_signal is not None and last_signal <= now - self.stale_after:
                return ("Worker heartbeat exceeded the configured timeout", False)
        return None

    @staticmethod
    def _is_spot_interruption(*, job: JobView, reason: str) -> bool:
        active_attempt = next(
            (
                attempt
                for attempt in reversed(job.attempts)
                if attempt.generation == job.worker_generation
            ),
            None,
        )
        if active_attempt is None or active_attempt.placement.value != "spot":
            return False
        normalized_reason = reason.lower()
        return any(
            signal in normalized_reason
            for signal in ("spotinterruption", "preempt", "evict")
        )
