import asyncio
import logging
from datetime import UTC, datetime

from cassian.controller.worker_dispatcher import WorkerDispatchPort
from cassian.domain.models import ExecutionPolicy, JobView, Workload
from cassian.infra.inputs import InputCatalog
from cassian.services.job_state import AppState

logger = logging.getLogger(__name__)


class JobController:
    def __init__(
        self,
        state: AppState,
        worker_dispatcher: WorkerDispatchPort,
        max_worker_launch_attempts: int = 3,
        input_catalog: InputCatalog | None = None,
    ) -> None:
        self.state = state
        self.worker_dispatcher = worker_dispatcher
        self.max_worker_launch_attempts = max_worker_launch_attempts
        self.input_catalog = input_catalog

    async def submit_job(
        self,
        *,
        total_records: int,
        chunk_size: int,
        required_vcpus: int,
        required_memory_gib: float,
        execution_policy: ExecutionPolicy = ExecutionPolicy.SPOT_PREFERRED,
        max_spot_interruptions: int = 2,
        workload: Workload = Workload.CHECKSUM,
        dataset: str | None = None,
        chunk_delay_seconds: float | None = None,
    ) -> JobView:
        input_keys: list[str] = []
        if workload == Workload.TRIP_AGGREGATION:
            if dataset is None or self.input_catalog is None:
                raise ValueError("trip_aggregation jobs need a dataset")
            input_keys = await asyncio.to_thread(self.input_catalog.list_inputs, dataset)
            if not input_keys:
                raise ValueError(f"Dataset {dataset} has no .csv.gz files")
            # Each input file is one chunk.
            total_records, chunk_size = len(input_keys), 1

        # State and Kubernetes calls block on network I/O, so they run in a
        # worker thread instead of stalling the API's event loop.
        job = await asyncio.to_thread(
            self.state.create_job,
            total_records=total_records,
            chunk_size=chunk_size,
            required_vcpus=required_vcpus,
            required_memory_gib=required_memory_gib,
            execution_policy=execution_policy,
            max_spot_interruptions=max_spot_interruptions,
            workload=workload,
            input_keys=input_keys,
            chunk_delay_seconds=chunk_delay_seconds,
        )

        try:
            await asyncio.to_thread(self.state.mark_queued, job.job_id)
            return await asyncio.to_thread(self._launch_worker, job.job_id)
        except Exception:
            logger.exception("Failed to submit job %s", job.job_id)
            await asyncio.to_thread(self.state.mark_submission_failed, job.job_id)
            raise

    def get_job(self, job_id: str) -> JobView | None:
        return self.state.get_job(job_id)

    def list_jobs(self) -> list[JobView]:
        return self.state.list_jobs()

    def abandon_job(self, job_id: str, *, reason: str) -> JobView:
        abandoned = self.state.abandon_job(job_id, reason=reason)
        # Abandonment advances the generation, so the previous one is the
        # attempt that may still be running.
        self._stop_superseded_job(job_id, abandoned.worker_generation - 1)
        return abandoned

    def recover_attempt(
        self,
        *,
        job_id: str,
        expected_generation: int,
        reason: str,
        disrupted: bool,
        stop_previous_job: bool = False,
        spot_capacity_unavailable: bool = False,
        now: datetime | None = None,
    ) -> JobView:
        """Finish one fenced attempt and launch its deterministic replacement.

        ``disrupted`` means Kubernetes stopped the attempt's Pod from outside.
        The attempt is then recorded as interrupted, and a Spot attempt counts
        towards the job's Spot interruption limit. If the worker already
        recorded the interruption after SIGTERM, it is not counted again.

        ``stop_previous_job`` deletes the replaced attempt's Kubernetes Job
        once its generation is fenced. Use it when that Job is still active,
        for example a hung worker or a Pod that never got a node.

        ``spot_capacity_unavailable`` means a Spot attempt never got a node,
        so the job's later attempts run on On-Demand.
        """
        current_time = now or datetime.now(UTC)
        if disrupted:
            self.state.mark_worker_interruption(
                job_id,
                worker_generation=expected_generation,
                action=reason,
                now=current_time,
            )
        self.state.begin_recovery(
            job_id,
            expected_generation=expected_generation,
            reason=reason,
            spot_capacity_unavailable=spot_capacity_unavailable,
            now=current_time,
        )
        try:
            return self._launch_worker(job_id)
        finally:
            if stop_previous_job:
                current = self.state.get_job(job_id)
                # Only stop the old attempt once a newer generation fences it.
                if current is not None and current.worker_generation > expected_generation:
                    self._stop_superseded_job(job_id, expected_generation)

    def launch_first_worker(self, job_id: str) -> JobView:
        """Launch generation 1 for a job whose submission never got that far."""
        return self._launch_worker(job_id)

    def _stop_superseded_job(self, job_id: str, worker_generation: int) -> None:
        if worker_generation < 1:
            return
        try:
            self.worker_dispatcher.stop(
                job_id=job_id, worker_generation=worker_generation
            )
        except Exception:
            # The fenced worker stops at its next state update anyway.
            logger.warning(
                "Could not delete Kubernetes Job for %s generation %s",
                job_id,
                worker_generation,
                exc_info=True,
            )

    def _launch_worker(self, job_id: str) -> JobView:
        launch_request = self.state.request_worker_launch(
            job_id,
            max_attempts=self.max_worker_launch_attempts,
        )
        generation = launch_request.worker_generation
        placement = launch_request.attempts[-1].placement
        external_id = self.worker_dispatcher.dispatch(
            job=launch_request,
            worker_generation=generation,
            placement=placement,
        )
        return self.state.attach_worker_launch(
            job_id,
            worker_generation=generation,
            external_id=external_id,
        )
