from dataclasses import dataclass

from cassian.controller.ec2_launcher import Ec2WorkerLauncher
from cassian.controller.job_controller import JobController
from cassian.controller.worker_dispatcher import WorkerDispatcher
from cassian.core.aws import build_sqs_client
from cassian.core.config import Settings, get_settings
from cassian.infra.checkpoints import build_checkpoint_store
from cassian.infra.job_repositories import build_job_repository
from cassian.infra.kubernetes_jobs import KubernetesJobManifestBuilder
from cassian.infra.kubernetes_launcher import (
    KubernetesJobLauncher,
    build_in_cluster_kubernetes_client,
)
from cassian.infra.queueing import InMemoryJobQueue, JobQueue, SqsJobQueue
from cassian.services.checkpoint_store import CheckpointStore
from cassian.services.job_repository import JobRepository
from cassian.services.job_state import AppState
from cassian.workers.interruption import ImdsSpotInterruptionMonitor
from cassian.workers.local_worker import LocalWorker


@dataclass(slots=True)
class AppRuntime:
    settings: Settings
    job_repository: JobRepository
    checkpoint_store: CheckpointStore
    job_queue: JobQueue
    job_state: AppState
    job_controller: JobController
    worker: LocalWorker


@dataclass(slots=True)
class WorkerRuntime:
    settings: Settings
    job_repository: JobRepository
    checkpoint_store: CheckpointStore
    job_state: AppState
    worker: LocalWorker


def build_job_queue(settings: Settings) -> JobQueue:
    if settings.queue_backend == "memory":
        return InMemoryJobQueue()

    if not settings.sqs_queue_url:
        raise ValueError("SQS_QUEUE_URL is required when QUEUE_BACKEND=sqs")

    sqs_client = build_sqs_client(settings)
    return SqsJobQueue(
        queue_url=settings.sqs_queue_url,
        client=sqs_client,
        wait_time_seconds=settings.sqs_wait_time_seconds,
        visibility_timeout=settings.sqs_visibility_timeout,
    )


def build_runtime(
    settings: Settings | None = None,
    job_repository: JobRepository | None = None,
    checkpoint_store: CheckpointStore | None = None,
    job_queue: JobQueue | None = None,
) -> AppRuntime:
    settings = settings or get_settings()
    job_repository = job_repository or build_job_repository(settings)
    checkpoint_store = checkpoint_store or build_checkpoint_store(settings)
    job_queue = job_queue or build_job_queue(settings)

    job_state = AppState(
        job_repository=job_repository,
        checkpoint_store=checkpoint_store,
    )

    kubernetes_job_launcher = (
        KubernetesJobLauncher(build_in_cluster_kubernetes_client())
        if settings.worker_execution_mode == "kubernetes"
        else None
    )
    worker_dispatcher = WorkerDispatcher(
        settings=settings,
        ec2_launcher=Ec2WorkerLauncher(settings)
        if settings.worker_execution_mode == "ec2"
        else None,
        kubernetes_manifest_builder=(
            KubernetesJobManifestBuilder(settings)
            if settings.worker_execution_mode == "kubernetes"
            else None
        ),
        kubernetes_job_launcher=kubernetes_job_launcher,
    )

    job_controller = JobController(
        state=job_state,
        job_queue=job_queue,
        worker_dispatcher=worker_dispatcher,
        enqueue_jobs=settings.worker_execution_mode == "local",
        max_worker_launch_attempts=settings.max_worker_launch_attempts,
    )

    poll_interval_seconds = settings.worker_poll_interval_seconds
    if settings.queue_backend == "sqs":
        poll_interval_seconds = max(
            poll_interval_seconds,
            settings.sqs_wait_time_seconds + 2,
        )

    interruption_monitor = (
        ImdsSpotInterruptionMonitor()
        if settings.worker_execution_mode == "ec2"
        else None
    )

    worker = LocalWorker(
        state=job_state,
        job_queue=job_queue,
        chunk_delay_seconds=settings.worker_chunk_delay_seconds,
        poll_interval_seconds=poll_interval_seconds,
        interruption_monitor=interruption_monitor,
        interruption_poll_seconds=settings.worker_interruption_poll_seconds,
    )

    return AppRuntime(
        settings=settings,
        job_repository=job_repository,
        checkpoint_store=checkpoint_store,
        job_queue=job_queue,
        job_state=job_state,
        job_controller=job_controller,
        worker=worker,
    )


def build_worker_runtime(
    settings: Settings | None = None,
    job_repository: JobRepository | None = None,
    checkpoint_store: CheckpointStore | None = None,
) -> WorkerRuntime:
    """Build a standalone worker without API, controller, or queue dependencies."""

    settings = settings or get_settings()
    job_repository = job_repository or build_job_repository(settings)
    checkpoint_store = checkpoint_store or build_checkpoint_store(settings)
    job_state = AppState(
        job_repository=job_repository,
        checkpoint_store=checkpoint_store,
    )
    worker = LocalWorker(
        state=job_state,
        job_queue=InMemoryJobQueue(),
        chunk_delay_seconds=settings.worker_chunk_delay_seconds,
        poll_interval_seconds=settings.worker_poll_interval_seconds,
    )

    return WorkerRuntime(
        settings=settings,
        job_repository=job_repository,
        checkpoint_store=checkpoint_store,
        job_state=job_state,
        worker=worker,
    )
