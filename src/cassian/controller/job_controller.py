import asyncio
import logging
from datetime import UTC, datetime

from cassian.controller.worker_dispatcher import WorkerDispatchPort
from cassian.domain.models import ExecutionPolicy, JobView
from cassian.infra.queueing import JobQueue
from cassian.services.job_state import AppState

logger = logging.getLogger(__name__)


class JobController:
    def __init__(
        self,
        state: AppState,
        job_queue: JobQueue,
        worker_dispatcher: WorkerDispatchPort | None = None,
        enqueue_jobs: bool = True,
        max_worker_launch_attempts: int = 3,
        spot_worker_hourly_rate: float | None = None,
        on_demand_worker_hourly_rate: float | None = None,
    ) -> None:
        self.state = state
        self.job_queue = job_queue
        self.worker_dispatcher = worker_dispatcher
        self.enqueue_jobs = enqueue_jobs
        self.max_worker_launch_attempts = max_worker_launch_attempts
        self.spot_worker_hourly_rate = spot_worker_hourly_rate
        self.on_demand_worker_hourly_rate = on_demand_worker_hourly_rate

    async def submit_job(
        self,
        *,
        total_records: int,
        chunk_size: int,
        required_vcpus: int,
        required_memory_gib: float,
        execution_policy: ExecutionPolicy = ExecutionPolicy.SPOT_PREFERRED,
        max_spot_interruptions: int = 2,
    ) -> JobView:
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
        )

        try:
            job = await asyncio.to_thread(self.state.mark_queued, job.job_id)

            if self.enqueue_jobs:
                await self.job_queue.enqueue(job.job_id)
                return job

            return await asyncio.to_thread(self._launch_worker, job.job_id)
        except Exception:
            logger.exception("Failed to submit job %s", job.job_id)
            await asyncio.to_thread(self.state.mark_submission_failed, job.job_id)
            raise

    async def restore_jobs(self) -> None:
        job_ids_to_enqueue = self.state.restore_incomplete_jobs()

        if not self.enqueue_jobs:
            return

        for job_id in job_ids_to_enqueue:
            await self.job_queue.enqueue(job_id)

    def get_job(self, job_id: str) -> JobView | None:
        return self.state.get_job(job_id)

    def list_jobs(self) -> list[JobView]:
        return self.state.list_jobs()

    def abandon_job(self, job_id: str, *, reason: str) -> JobView:
        abandoned = self.state.abandon_job(job_id, reason=reason)
        # Abandonment advances the generation, so the previous one is the
        # attempt that may still be running.
        if not self.enqueue_jobs:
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
        """
        if self.enqueue_jobs or self.worker_dispatcher is None:
            raise RuntimeError("Direct worker dispatch is not configured")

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

    def _stop_superseded_job(self, job_id: str, worker_generation: int) -> None:
        if self.worker_dispatcher is None or worker_generation < 1:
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
        if self.worker_dispatcher is None:
            raise RuntimeError("Worker dispatcher is not configured")

        launch_request = self.state.request_worker_launch(
            job_id,
            max_attempts=self.max_worker_launch_attempts,
        )
        placement = self.worker_dispatcher.select_placement(job=launch_request)
        placed_job = self.state.record_operational_placement(
            job_id,
            worker_generation=launch_request.worker_generation,
            placement=placement,
            source="operational_policy",
            hourly_rate=(
                self.spot_worker_hourly_rate
                if placement.value == "spot"
                else self.on_demand_worker_hourly_rate
            ),
            on_demand_hourly_rate=self.on_demand_worker_hourly_rate,
        )
        launch = self.worker_dispatcher.dispatch(
            job=placed_job,
            worker_generation=placed_job.worker_generation,
            placement=placement,
        )

        if launch is None:
            raise RuntimeError("Kubernetes worker dispatch returned no launch result")

        return self.state.attach_worker_launch(
            job_id,
            worker_generation=placed_job.worker_generation,
            instance_id=launch.external_id,
            instance_type="kubernetes-job",
            market_type=launch.placement.value,
        )
