import logging
from datetime import UTC, datetime, timedelta

from cassian.controller.worker_dispatcher import WorkerDispatchPort
from cassian.domain.models import ExecutionPolicy, JobView
from cassian.infra.queueing import JobQueue
from cassian.services.job_state import (
    AppState,
    WorkerFencedError,
    WorkerLaunchLimitExceeded,
)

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
        estimated_runtime_hours: float,
        checkpoint_interval_hours: float,
        execution_policy: ExecutionPolicy = ExecutionPolicy.SPOT_PREFERRED,
        max_spot_interruptions: int = 2,
    ) -> JobView:
        job = self.state.create_job(
            total_records=total_records,
            chunk_size=chunk_size,
            required_vcpus=required_vcpus,
            required_memory_gib=required_memory_gib,
            estimated_runtime_hours=estimated_runtime_hours,
            checkpoint_interval_hours=checkpoint_interval_hours,
            execution_policy=execution_policy,
            max_spot_interruptions=max_spot_interruptions,
        )

        try:
            job = self.state.mark_queued(job.job_id)

            if self.enqueue_jobs:
                await self.job_queue.enqueue(job.job_id)
                return job

            return self._launch_worker(job.job_id)
        except Exception:
            logger.exception("Failed to submit job %s", job.job_id)
            self.state.mark_submission_failed(job.job_id)
            raise

    async def restore_jobs(self, *, requeue_submitting_only: bool) -> None:
        job_ids_to_enqueue = self.state.restore_incomplete_jobs(
            requeue_submitting_only=requeue_submitting_only
        )

        if not self.enqueue_jobs:
            return

        for job_id in job_ids_to_enqueue:
            await self.job_queue.enqueue(job_id)

    def get_job(self, job_id: str) -> JobView | None:
        return self.state.get_job(job_id)

    def list_jobs(self) -> list[JobView]:
        return self.state.list_jobs()

    def abandon_job(self, job_id: str, *, reason: str) -> JobView:
        job = self.state.get_job(job_id)
        if job is None:
            raise KeyError(f"Unknown job_id: {job_id}")

        if job.worker_instance_id is not None:
            self._terminate_worker_safely(job.worker_instance_id)

        return self.state.abandon_job(job_id, reason=reason)

    async def reconcile_interrupted_workers(
        self,
        *,
        now: datetime | None = None,
    ) -> list[JobView]:
        if self.enqueue_jobs or self.worker_dispatcher is None:
            return []

        current_time = now or datetime.now(UTC)
        relaunched_jobs: list[JobView] = []

        for interrupted_job in self.state.find_interrupted_jobs():
            try:
                if interrupted_job.worker_instance_id is not None:
                    self._terminate_worker_safely(interrupted_job.worker_instance_id)

                self.state.begin_recovery(
                    interrupted_job.job_id,
                    expected_generation=interrupted_job.worker_generation,
                    now=current_time,
                )
                relaunched_jobs.append(self._launch_worker(interrupted_job.job_id))
            except WorkerLaunchLimitExceeded:
                logger.warning(
                    "Job %s exhausted worker launch attempts and was marked FAILED",
                    interrupted_job.job_id,
                )
            except WorkerFencedError:
                logger.info(
                    "Skipping interruption recovery for job %s because it changed",
                    interrupted_job.job_id,
                )
            except Exception:
                logger.exception(
                    "Failed to recover interrupted worker for job %s",
                    interrupted_job.job_id,
                )

        return relaunched_jobs

    async def reconcile_stale_workers(
        self,
        *,
        stale_after: timedelta,
        now: datetime | None = None,
    ) -> list[JobView]:
        if self.enqueue_jobs or self.worker_dispatcher is None:
            return []

        current_time = now or datetime.now(UTC)
        relaunched_jobs: list[JobView] = []

        for stale_job in self.state.find_stale_worker_jobs(
            stale_after=stale_after,
            now=current_time,
        ):
            try:
                if stale_job.worker_instance_id is not None:
                    self._terminate_worker_safely(stale_job.worker_instance_id)

                self.state.begin_recovery(
                    stale_job.job_id,
                    expected_generation=stale_job.worker_generation,
                    now=current_time,
                )
                relaunched_jobs.append(self._launch_worker(stale_job.job_id))
            except WorkerLaunchLimitExceeded:
                logger.warning(
                    "Job %s exhausted worker launch attempts and was marked FAILED",
                    stale_job.job_id,
                )
            except WorkerFencedError:
                logger.info(
                    "Skipping stale recovery for job %s because it changed",
                    stale_job.job_id,
                )
            except Exception:
                logger.exception(
                    "Failed to recover stale worker for job %s",
                    stale_job.job_id,
                )

        return relaunched_jobs

    def recover_attempt(
        self,
        *,
        job_id: str,
        expected_generation: int,
        reason: str,
        confirmed_spot_interruption: bool,
        now: datetime | None = None,
    ) -> JobView:
        """Finish one fenced attempt and launch its deterministic replacement."""
        if self.enqueue_jobs or self.worker_dispatcher is None:
            raise RuntimeError("Direct worker dispatch is not configured")

        current_time = now or datetime.now(UTC)
        if confirmed_spot_interruption:
            self.state.mark_spot_interruption(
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
        return self._launch_worker(job_id)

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

    def _terminate_worker_safely(self, instance_id: str) -> None:
        if self.worker_dispatcher is None:
            return

        try:
            self.worker_dispatcher.terminate(instance_id=instance_id)
        except Exception:
            # A terminated/missing instance is already safe; recovery can proceed.
            logger.warning(
                "Could not terminate worker %s; continuing recovery",
                instance_id,
                exc_info=True,
            )
