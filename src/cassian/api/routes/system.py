from fastapi import APIRouter, Request, Response

from cassian.domain.models import FleetOverview
from cassian.services.observability import build_fleet_overview

router = APIRouter(prefix="/system", tags=["system"])



# These routes scan job state, a blocking call, so they are plain functions and
# FastAPI runs them in its threadpool rather than on the event loop.
@router.get("/overview", response_model=FleetOverview)
def fleet_overview(request: Request) -> FleetOverview:
    controller = request.app.state.job_controller
    return build_fleet_overview(controller.list_jobs())


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics(request: Request) -> Response:
    controller = request.app.state.job_controller
    payload, media_type = request.app.state.prometheus_metrics.render_cached(
        controller.list_jobs
    )
    return Response(content=payload, media_type=media_type)
