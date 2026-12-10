from fastapi import FastAPI

from cassian.api.routes.health import router as health_router
from cassian.api.routes.jobs import router as jobs_router
from cassian.api.routes.system import router as system_router
from cassian.core.config import Settings
from cassian.infra.inputs import InputCatalog
from cassian.infra.kubernetes_launcher import KubernetesBatchClient
from cassian.runtime import build_runtime
from cassian.services.checkpoint_store import CheckpointStore
from cassian.services.job_repository import JobRepository
from cassian.services.prometheus_metrics import CassianPrometheusMetrics


def create_app(
    settings: Settings | None = None,
    job_repository: JobRepository | None = None,
    checkpoint_store: CheckpointStore | None = None,
    kubernetes_client: KubernetesBatchClient | None = None,
    input_catalog: InputCatalog | None = None,
) -> FastAPI:
    runtime = build_runtime(
        settings=settings,
        job_repository=job_repository,
        checkpoint_store=checkpoint_store,
        kubernetes_client=kubernetes_client,
        input_catalog=input_catalog,
    )

    app = FastAPI(title="Cassian", version="0.1.0")
    app.state.settings = runtime.settings
    app.state.job_controller = runtime.job_controller
    app.state.prometheus_metrics = CassianPrometheusMetrics(
        cache_seconds=runtime.settings.metrics_cache_seconds
    )
    app.include_router(health_router)
    app.include_router(system_router)
    app.include_router(jobs_router)
    return app
