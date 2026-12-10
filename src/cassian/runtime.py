from dataclasses import dataclass

from cassian.controller.job_controller import JobController
from cassian.controller.worker_dispatcher import WorkerDispatcher
from cassian.core.aws import build_s3_client
from cassian.core.config import Settings, get_settings
from cassian.domain.models import Workload
from cassian.infra.checkpoints import build_checkpoint_store
from cassian.infra.inputs import InputCatalog, build_input_catalog
from cassian.infra.job_repositories import build_job_repository
from cassian.infra.kubernetes_jobs import KubernetesJobManifestBuilder
from cassian.infra.kubernetes_launcher import (
    KubernetesBatchClient,
    KubernetesJobLauncher,
    build_in_cluster_kubernetes_client,
)
from cassian.services.checkpoint_store import CheckpointStore
from cassian.services.job_repository import JobRepository
from cassian.services.job_state import AppState, ChunkProcessor
from cassian.workers.worker import Worker
from cassian.workloads.trips import TripAggregationProcessor


@dataclass(slots=True)
class AppRuntime:
    settings: Settings
    job_state: AppState
    job_controller: JobController


@dataclass(slots=True)
class WorkerRuntime:
    settings: Settings
    job_state: AppState
    worker: Worker


def build_runtime(
    settings: Settings | None = None,
    job_repository: JobRepository | None = None,
    checkpoint_store: CheckpointStore | None = None,
    kubernetes_client: KubernetesBatchClient | None = None,
    input_catalog: InputCatalog | None = None,
) -> AppRuntime:
    """Build the API and controller runtime; tests inject their own adapters."""
    settings = settings or get_settings()
    job_state = AppState(
        job_repository=job_repository or build_job_repository(settings),
        checkpoint_store=checkpoint_store or build_checkpoint_store(settings),
    )
    worker_dispatcher = WorkerDispatcher(
        settings=settings,
        manifest_builder=KubernetesJobManifestBuilder(settings),
        launcher=KubernetesJobLauncher(
            kubernetes_client or build_in_cluster_kubernetes_client()
        ),
    )
    job_controller = JobController(
        state=job_state,
        worker_dispatcher=worker_dispatcher,
        max_worker_launch_attempts=settings.max_worker_launch_attempts,
        input_catalog=input_catalog or build_input_catalog(settings),
    )
    return AppRuntime(
        settings=settings,
        job_state=job_state,
        job_controller=job_controller,
    )


def build_worker_runtime(
    settings: Settings | None = None,
    job_repository: JobRepository | None = None,
    checkpoint_store: CheckpointStore | None = None,
    processors: dict[Workload, ChunkProcessor] | None = None,
) -> WorkerRuntime:
    """Build a standalone worker without API or controller dependencies."""
    settings = settings or get_settings()
    if processors is None:
        processors = {
            Workload.TRIP_AGGREGATION: TripAggregationProcessor(
                s3_client=build_s3_client(settings),
                bucket=settings.s3_checkpoint_bucket or "",
                output_prefix=settings.s3_output_prefix,
            )
        }
    job_state = AppState(
        job_repository=job_repository or build_job_repository(settings),
        checkpoint_store=checkpoint_store or build_checkpoint_store(settings),
        processors=processors,
    )
    worker = Worker(
        state=job_state,
        chunk_delay_seconds=settings.worker_chunk_delay_seconds,
    )
    return WorkerRuntime(settings=settings, job_state=job_state, worker=worker)
