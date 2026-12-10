import asyncio
from datetime import timedelta

from cassian.controller.kubernetes_reconciler import KubernetesReconciler
from cassian.infra.kubernetes_launcher import build_in_cluster_kubernetes_client
from cassian.infra.kubernetes_status import (
    KubernetesJobInspector,
    build_in_cluster_pod_client,
)
from cassian.runtime import build_runtime


async def run_controller() -> None:
    runtime = build_runtime()

    # Workers keep running while the controller restarts, so startup changes
    # nothing; the loop below recovers each attempt from its Kubernetes Job.
    stale_after = timedelta(seconds=runtime.settings.worker_heartbeat_timeout_seconds)

    kubernetes_reconciler = KubernetesReconciler(
        controller=runtime.job_controller,
        inspector=KubernetesJobInspector(
            build_in_cluster_kubernetes_client(),
            namespace=runtime.settings.kubernetes_namespace,
            pod_client=build_in_cluster_pod_client(),
        ),
        stale_after=stale_after,
        pending_after=timedelta(
            seconds=runtime.settings.worker_pending_timeout_seconds
        ),
    )

    while True:
        kubernetes_reconciler.reconcile()
        await asyncio.sleep(runtime.settings.controller_reconcile_interval_seconds)


def main() -> None:
    try:
        asyncio.run(run_controller())
    except KeyboardInterrupt:
        pass
