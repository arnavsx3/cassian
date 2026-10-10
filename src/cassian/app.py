from contextlib import asynccontextmanager

from fastapi import FastAPI

from cassian.api.routes.health import router as health_router
from cassian.api.routes.jobs import router as jobs_router
from cassian.api.routes.system import router as system_router
from cassian.core.config import Settings
from cassian.infra.queueing import JobQueue
from cassian.runtime import build_runtime
from cassian.services.checkpoint_store import CheckpointStore
from cassian.services.job_repository import JobRepository
from cassian.services.prometheus_metrics import CassianPrometheusMetrics


def create_app(
    settings: Settings | None = None,
    job_repository: JobRepository | None = None,
    checkpoint_store: CheckpointStore | None = None,
    job_queue: JobQueue | None = None,
) -> FastAPI:
    runtime = build_runtime(
        settings=settings,
        job_repository=job_repository,
        checkpoint_store=checkpoint_store,
        job_queue=job_queue,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # In Kubernetes mode the controller is the sole owner of recovery.
        # Letting every API replica rewrite incomplete DynamoDB jobs on startup
        # races the controller's optimistic version writes.
        if runtime.settings.worker_execution_mode != "kubernetes":
            await runtime.job_controller.restore_jobs(
                requeue_submitting_only=False
            )

        should_start_embedded_worker = (
            runtime.settings.embedded_worker_enabled
            and runtime.settings.worker_execution_mode == "local"
        )

        if should_start_embedded_worker:
            runtime.worker.start()

        try:
            yield
        finally:
            if should_start_embedded_worker:
                await runtime.worker.stop()

    app = FastAPI(title="Cassian", version="0.1.0", lifespan=lifespan)
    app.state.settings = runtime.settings
    app.state.job_state = runtime.job_state
    app.state.job_queue = runtime.job_queue
    app.state.job_controller = runtime.job_controller
    app.state.prometheus_metrics = CassianPrometheusMetrics()

    app.include_router(health_router)
    app.include_router(system_router)
    app.include_router(jobs_router)

    return app


app = create_app()
