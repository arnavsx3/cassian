from fastapi import APIRouter, Request, Response

from cassian.domain.models import FleetOverview
from cassian.services.observability import build_fleet_overview

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/queue")
async def queue_config(request: Request) -> dict[str, str]:
    settings = request.app.state.settings
    return {"backend": settings.queue_backend}


@router.get("/checkpoints")
async def checkpoint_config(request: Request) -> dict[str, str]:
    settings = request.app.state.settings
    return {"backend": settings.checkpoint_backend}


@router.get("/runtime")
async def runtime_config(request: Request) -> dict[str, str | bool]:
    settings = request.app.state.settings
    return {
        "job_backend": settings.job_backend,
        "queue_backend": settings.queue_backend,
        "checkpoint_backend": settings.checkpoint_backend,
        "embedded_worker_enabled": settings.embedded_worker_enabled,
        "worker_execution_mode": settings.worker_execution_mode,
        "aws_enabled": settings.aws_enabled,
    }


@router.get("/overview", response_model=FleetOverview)
async def fleet_overview(request: Request) -> FleetOverview:
    controller = request.app.state.job_controller
    return build_fleet_overview(controller.list_jobs())


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request) -> Response:
    controller = request.app.state.job_controller
    payload, media_type = request.app.state.prometheus_metrics.render(
        controller.list_jobs()
    )
    return Response(content=payload, media_type=media_type)
