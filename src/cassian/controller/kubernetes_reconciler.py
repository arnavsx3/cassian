"""Idempotent reconciliation between Cassian state and Kubernetes Jobs."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from cassian.controller.job_controller import JobController
from cassian.domain.models import JobStatus, JobView
from cassian.infra.kubernetes_jobs import kubernetes_job_name, worker_pod_selector
from cassian.infra.kubernetes_status import (
    KubernetesJobInspector,
    KubernetesJobObservation,
    KubernetesJobState,
)
from cassian.services.job_repository import JobRepositoryConflictError
from cassian.services.job_state import WorkerFencedError, WorkerLaunchLimitExceeded

logger = logging.getLogger(__name__)

# A job in one of these states with no generation was accepted but never got
# its first worker, for example because the API stopped mid-submission.
_UNLAUNCHED_STATUSES = {JobStatus.SUBMITTING, JobStatus.QUEUED}

_TERMINAL_STATUSES = {
    JobStatus.COMPLETED,
    JobStatus.FAILED,
    JobStatus.ABANDONED,
    JobStatus.SUBMISSION_FAILED,
}


# A replaced attempt in one of these states still holds, or is waiting for, a
# node, so its Kubernetes Job is deleted once the replacement fences it.
_ACTIVE_STATES = {KubernetesJobState.PENDING, KubernetesJobState.RUNNING}


class KubernetesReconciler:
    def __init__(
        self,
        *,
        controller: JobController,
        inspector: KubernetesJobInspector,
        stale_after: timedelta,
        pending_after: timedelta | None = None,
    ) -> None:
        self.controller = controller
        self.inspector = inspector
        self.stale_after = stale_after
        self.pending_after = pending_after

    def reconcile(self, *, now: datetime | None = None) -> list[JobView]:
        current_time = now or datetime.now(UTC)
        replacements: list[JobView] = []

        for job in self.controller.list_jobs():
            if job.status in _TERMINAL_STATUSES:
                continue
            if job.worker_generation < 1:
                launched = self._launch_stranded(job, current_time)
                if launched is not None:
                    replacements.append(launched)
                continue

            observation = self.inspector.inspect(
                name=kubernetes_job_name(
                    job_id=job.job_id,
                    generation=job.worker_generation,
                ),
                pod_selector=worker_pod_selector(
                    job_id=job.job_id,
                    generation=job.worker_generation,
                ),
            )
            recovery = self._recovery_request(
                job=job,
                observation=observation,
                now=current_time,
            )
            if recovery is None:
                continue

            reason, disrupted = recovery
            never_scheduled = observation.state == KubernetesJobState.PENDING
            try:
                replacements.append(
                    self.controller.recover_attempt(
                        job_id=job.job_id,
                        expected_generation=job.worker_generation,
                        reason=reason,
                        disrupted=disrupted,
                        stop_previous_job=observation.state in _ACTIVE_STATES,
                        spot_capacity_unavailable=never_scheduled,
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

    def _launch_stranded(self, job: JobView, now: datetime) -> JobView | None:
        if job.status not in _UNLAUNCHED_STATUSES or job.created_at is None:
            return None
        # Leave a new job to the API that is still submitting it.
        if job.created_at > now - self.stale_after:
            return None
        try:
            logger.warning("Launching the first worker for stranded job %s", job.job_id)
            return self.controller.launch_first_worker(job.job_id)
        except (JobRepositoryConflictError, WorkerFencedError):
            return None
        except Exception:
            logger.exception("Failed to launch stranded job %s", job.job_id)
            return None

    def _recovery_request(
        self,
        *,
        job: JobView,
        observation: KubernetesJobObservation,
        now: datetime,
    ) -> tuple[str, bool] | None:
        """Return the recovery reason and whether the attempt was disrupted."""
        state = observation.state
        if state == KubernetesJobState.MISSING:
            return ("Kubernetes Job is missing", False)

        if state == KubernetesJobState.FAILED:
            return (
                observation.reason or "Kubernetes Job failed",
                observation.disrupted,
            )

        # A worker exits 0 without completing the job when it stops on a
        # checkpoint conflict. Its Job then looks finished while the record
        # still expects progress. If the worker completed the job after this
        # pass listed it, recovery re-reads the record and is fenced.
        if state == KubernetesJobState.SUCCEEDED:
            return ("Kubernetes Job succeeded before the job completed", False)

        # A Pending Job has not started its worker, so it cannot heartbeat yet.
        # Treating its launch request as a heartbeat causes capacity shortages to
        # churn through recovery attempts before the scheduler can place it. A
        # separate, longer timeout stops it waiting forever.
        if state == KubernetesJobState.PENDING:
            requested_at = job.worker_launch_requested_at
            if (
                self.pending_after is not None
                and requested_at is not None
                and requested_at <= now - self.pending_after
            ):
                seconds = int(self.pending_after.total_seconds())
                return (f"Worker Pod did not start running within {seconds}s", False)

        # Until the worker's first heartbeat, the container start time is the
        # latest sign of life; the launch request may be much older.
        if state == KubernetesJobState.RUNNING:
            last_signal = (
                job.worker_heartbeat_at
                or observation.running_since
                or job.worker_launch_requested_at
            )
            if last_signal is not None and last_signal <= now - self.stale_after:
                return ("Worker heartbeat exceeded the configured timeout", False)

        return None
