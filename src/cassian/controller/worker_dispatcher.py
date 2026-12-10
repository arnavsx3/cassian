from typing import Protocol

from cassian.core.config import Settings
from cassian.domain.models import ExecutionPlacement, JobView
from cassian.infra.kubernetes_jobs import (
    KubernetesJobManifestBuilder,
    kubernetes_job_name,
)
from cassian.infra.kubernetes_launcher import KubernetesJobLauncher


class WorkerDispatchPort(Protocol):
    def dispatch(
        self,
        *,
        job: JobView,
        worker_generation: int,
        placement: ExecutionPlacement,
    ) -> str: ...

    def stop(self, *, job_id: str, worker_generation: int) -> None: ...


class WorkerDispatcher:
    """Runs each worker attempt as a Kubernetes Job."""

    def __init__(
        self,
        settings: Settings,
        manifest_builder: KubernetesJobManifestBuilder,
        launcher: KubernetesJobLauncher,
    ) -> None:
        self.settings = settings
        self.manifest_builder = manifest_builder
        self.launcher = launcher

    def dispatch(
        self,
        *,
        job: JobView,
        worker_generation: int,
        placement: ExecutionPlacement,
    ) -> str:
        """Create the attempt's Kubernetes Job and return its name and UID."""
        manifest = self.manifest_builder.build(
            job=job, generation=worker_generation, placement=placement
        )
        return self.launcher.launch(manifest=manifest).external_id

    def stop(self, *, job_id: str, worker_generation: int) -> None:
        """Delete the Kubernetes Job of a superseded attempt."""
        self.launcher.delete(
            name=kubernetes_job_name(job_id=job_id, generation=worker_generation),
            namespace=self.settings.kubernetes_namespace,
        )
