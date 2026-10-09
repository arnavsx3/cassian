import asyncio
from datetime import timedelta

from cassian.controller.kubernetes_reconciler import KubernetesReconciler
from cassian.infra.kubernetes_launcher import build_in_cluster_kubernetes_client
from cassian.infra.kubernetes_status import KubernetesJobInspector
from cassian.runtime import build_runtime


async def run_controller() -> None:
    runtime = build_runtime()

    if runtime.settings.worker_execution_mode not in {"ec2", "kubernetes"}:
        raise RuntimeError(
            "WORKER_EXECUTION_MODE must be ec2 or kubernetes for the controller process"
        )

    stale_after = timedelta(seconds=runtime.settings.worker_heartbeat_timeout_seconds)

    kubernetes_reconciler = (
        KubernetesReconciler(
            controller=runtime.job_controller,
            inspector=KubernetesJobInspector(
                build_in_cluster_kubernetes_client(),
                namespace=runtime.settings.kubernetes_namespace,
            ),
            stale_after=stale_after,
        )
        if runtime.settings.worker_execution_mode == "kubernetes"
        else None
    )

    while True:
        if kubernetes_reconciler is not None:
            kubernetes_reconciler.reconcile()
        else:
            await runtime.job_controller.reconcile_interrupted_workers()
            await runtime.job_controller.reconcile_stale_workers(stale_after=stale_after)
        await asyncio.sleep(runtime.settings.controller_reconcile_interval_seconds)


def main() -> None:
    try:
        asyncio.run(run_controller())
    except KeyboardInterrupt:
        pass
