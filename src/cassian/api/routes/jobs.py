from fastapi import APIRouter, HTTPException, Request

from cassian.domain.models import JobAbandon, JobCreate, JobView

router = APIRouter(tags=["jobs"])


@router.post("/jobs", response_model=JobView, status_code=201)
async def create_job(request: Request, payload: JobCreate) -> JobView:
    controller = request.app.state.job_controller

    try:
        return await controller.submit_job(
            workload=payload.workload,
            dataset=payload.dataset,
            chunk_delay_seconds=payload.chunk_delay_seconds,
            total_records=payload.total_records,
            chunk_size=payload.chunk_size,
            required_vcpus=payload.required_vcpus,
            required_memory_gib=payload.required_memory_gib,
            execution_policy=payload.execution_policy,
            max_spot_interruptions=payload.max_spot_interruptions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Failed to dispatch job to a worker.",
        ) from exc


# Routes that only call blocking state methods are plain functions, so FastAPI
# runs them in its threadpool rather than on the event loop.
@router.get("/jobs", response_model=list[JobView])
def list_jobs(request: Request) -> list[JobView]:
    return request.app.state.job_controller.list_jobs()


@router.post("/jobs/{job_id}/abandon", response_model=JobView)
def abandon_job(
    request: Request,
    job_id: str,
    payload: JobAbandon,
) -> JobView:
    controller = request.app.state.job_controller

    try:
        return controller.abandon_job(job_id, reason=payload.reason)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Job not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/jobs/{job_id}", response_model=JobView)
def get_job(request: Request, job_id: str) -> JobView:
    job = request.app.state.job_controller.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job
