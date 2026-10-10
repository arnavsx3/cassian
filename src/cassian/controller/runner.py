import asyncio
from datetime import timedelta

from cassian.controller.kubernetes_reconciler import KubernetesReconciler
from cassian.infra.kubernetes_launcher import build_in_cluster_kubernetes_client
from cassian.infra.kubernetes_status import KubernetesJobInspector
from cassian.runtime import build_runtime


async def run_controller() -> None:
    runtime = build_runtime()

    if runtime.settings.worker_execution_mode != "kubernetes":
        raise RuntimeError(
            "WORKER_EXECUTION_MODE=kubernetes is required for the controller process"
        )

    # The controller owns Kubernetes-mode startup recovery. This happens once
    # per controller process rather than once per API replica.
    await runtime.job_controller.restore_jobs(requeue_submitting_only=False)

    stale_after = timedelta(seconds=runtime.settings.worker_heartbeat_timeout_seconds)

    kubernetes_reconciler = KubernetesReconciler(
        controller=runtime.job_controller,
        inspector=KubernetesJobInspector(
            build_in_cluster_kubernetes_client(),
            namespace=runtime.settings.kubernetes_namespace,
        ),
        stale_after=stale_after,
    )

    while True:
        kubernetes_reconciler.reconcile()
        await asyncio.sleep(runtime.settings.controller_reconcile_interval_seconds)


def main() -> None:
    try:
        asyncio.run(run_controller())
    except KeyboardInterrupt:
        pass
