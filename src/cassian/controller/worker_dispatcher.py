from dataclasses import dataclass
from typing import Protocol

from cassian.core.config import Settings
from cassian.domain.models import ExecutionPlacement, JobView
from cassian.infra.kubernetes_jobs import KubernetesJobManifestBuilder
from cassian.infra.kubernetes_launcher import KubernetesJobLauncher


@dataclass(frozen=True, slots=True)
class WorkerLaunchResult:
    external_id: str
    placement: ExecutionPlacement


class WorkerDispatchPort(Protocol):
    def select_placement(self, *, job: JobView) -> ExecutionPlacement: ...
    def dispatch(self, *, job: JobView, worker_generation: int, placement: ExecutionPlacement) -> WorkerLaunchResult | None: ...
    def terminate(self, *, external_id: str) -> None: ...


class WorkerDispatcher:
    def __init__(self, settings: Settings, kubernetes_manifest_builder: KubernetesJobManifestBuilder | None = None, kubernetes_job_launcher: KubernetesJobLauncher | None = None) -> None:
        self.settings = settings
        self.kubernetes_manifest_builder = kubernetes_manifest_builder
        self.kubernetes_job_launcher = kubernetes_job_launcher

    def select_placement(self, *, job: JobView) -> ExecutionPlacement:
        return job.next_execution_placement()

    def dispatch(self, *, job: JobView, worker_generation: int, placement: ExecutionPlacement) -> WorkerLaunchResult | None:
        if self.settings.worker_execution_mode == "local":
            return None
        if self.kubernetes_manifest_builder is None or self.kubernetes_job_launcher is None:
            raise ValueError("Kubernetes dispatch is not configured")
        manifest = self.kubernetes_manifest_builder.build(job=job, generation=worker_generation, placement=placement)
        launched = self.kubernetes_job_launcher.launch(manifest=manifest)
        return WorkerLaunchResult(external_id=launched.external_id, placement=placement)

    def terminate(self, *, external_id: str) -> None:
        return None
