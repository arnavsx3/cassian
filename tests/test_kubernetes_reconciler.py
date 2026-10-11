from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from cassian.controller.kubernetes_reconciler import KubernetesReconciler
from cassian.domain.models import ExecutionPlacement, JobAttempt, JobView
from cassian.infra.kubernetes_status import KubernetesJobState


def test_pending_worker_is_not_recovered_before_it_can_heartbeat() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = JobView.new(total_records=100_000, chunk_size=50_000)
    job.worker_generation = 1
    job.worker_launch_requested_at = now - timedelta(minutes=10)

    reconciler = SimpleNamespace(stale_after=timedelta(seconds=90))
    recovery = KubernetesReconciler._recovery_request(
        reconciler,  # type: ignore[arg-type]
        job=job,
        state=KubernetesJobState.PENDING,
        reason=None,
        now=now,
    )

    assert recovery is None


def test_running_worker_with_stale_heartbeat_is_recovered() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = JobView.new(total_records=100_000, chunk_size=50_000)
    job.worker_generation = 1
    job.worker_heartbeat_at = now - timedelta(minutes=10)

    reconciler = SimpleNamespace(stale_after=timedelta(seconds=90))
    recovery = KubernetesReconciler._recovery_request(
        reconciler,  # type: ignore[arg-type]
        job=job,
        state=KubernetesJobState.RUNNING,
        reason=None,
        now=now,
    )

    assert recovery == ("Worker heartbeat exceeded the configured timeout", False)


@pytest.mark.parametrize(
    "placement,reason,confirmed",
    [
        (ExecutionPlacement.SPOT, "SpotInterruption", True),
        (ExecutionPlacement.SPOT, "Error", False),
        (ExecutionPlacement.ON_DEMAND, "Evicted", False),
    ],
)
def test_failed_job_classification_uses_both_reason_and_attempt_placement(
    placement, reason, confirmed
):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    job = JobView.new(total_records=100_000, chunk_size=50_000)
    job.worker_generation = 1
    job.attempts = [JobAttempt(generation=1, placement=placement, requested_at=now)]
    reconciler = KubernetesReconciler(
        controller=SimpleNamespace(),
        inspector=SimpleNamespace(),
        stale_after=timedelta(seconds=90),
    )

    assert reconciler._recovery_request(
        job=job, state=KubernetesJobState.FAILED, reason=reason, now=now
    ) == (reason, confirmed)
