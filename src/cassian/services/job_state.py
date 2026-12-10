from datetime import UTC, datetime

from cassian.domain.models import (
    AttemptStatus,
    ExecutionPlacement,
    ExecutionPolicy,
    JobAttempt,
    JobStatus,
    JobView,
    WorkloadCheckpoint,
)
from cassian.services.checkpoint_store import (
    CheckpointStore,
    InMemoryCheckpointStore,
)
from cassian.services.job_repository import JobRepository
from cassian.workloads.processor import WorkloadProcessor


class WorkerFencedError(RuntimeError):
    """Raised when a replaced worker tries to update a job."""


class WorkerLaunchLimitExceeded(RuntimeError):
    """Raised after a job reaches its configured worker-launch limit."""


class AppState:
    def __init__(
        self,
        job_repository: JobRepository,
        checkpoint_store: CheckpointStore | None = None,
        workload_processor: WorkloadProcessor | None = None,
    ) -> None:
        self.job_repository = job_repository
        self.checkpoint_store = checkpoint_store or InMemoryCheckpointStore()
        self.workload_processor = workload_processor or WorkloadProcessor()

    def create_job(
        self,
        *,
        total_records: int,
        chunk_size: int,
        required_vcpus: int = 2,
        required_memory_gib: float = 4.0,
        execution_policy: ExecutionPolicy = ExecutionPolicy.SPOT_PREFERRED,
        max_spot_interruptions: int = 2,
    ) -> JobView:
        job = JobView.new(
            total_records=total_records,
            chunk_size=chunk_size,
            required_vcpus=required_vcpus,
            required_memory_gib=required_memory_gib,
            execution_policy=execution_policy,
            max_spot_interruptions=max_spot_interruptions,
        )
        return self.job_repository.create(job)

    def attach_worker_launch(
        self,
        job_id: str,
        *,
        worker_generation: int,
        instance_id: str,
        instance_type: str,
        market_type: str,
    ) -> JobView:
        job = self._require_worker_generation(job_id, worker_generation)
        job.worker_instance_id = instance_id
        job.worker_instance_type = instance_type
        job.worker_market_type = market_type
        attempt = self._current_attempt(job)
        if attempt is not None:
            attempt.external_id = instance_id
        return self.job_repository.save(job)

    def record_operational_placement(
        self,
        job_id: str,
        *,
        worker_generation: int,
        placement: ExecutionPlacement,
        source: str,
        hourly_rate: float | None = None,
        on_demand_hourly_rate: float | None = None,
    ) -> JobView:
        """Record policy-derived placement without the retired risk catalogue."""
        job = self._require_worker_generation(job_id, worker_generation)
        job.placement_strategy = "operational_policy"
        job.placement_source = source
        job.placement_market_type = placement.value
        job.worker_hourly_rate = hourly_rate
        job.on_demand_hourly_rate = on_demand_hourly_rate
        attempt = self._current_attempt(job)
        if attempt is not None:
            attempt.placement = placement
            attempt.hourly_rate = hourly_rate
        return self.job_repository.save(job)

    def mark_submission_failed(self, job_id: str) -> JobView:
        job = self._require_job(job_id)
        job.status = JobStatus.SUBMISSION_FAILED
        self._finish_current_attempt(
            job,
            status=AttemptStatus.FAILED,
            ended_at=datetime.now(UTC),
            reason="Worker submission failed",
        )
        return self.job_repository.save(job)

    def mark_queued(self, job_id: str) -> JobView:
        job = self._require_job(job_id)
        job.status = JobStatus.QUEUED
        return self.job_repository.save(job)

    def mark_worker_interruption(
        self,
        job_id: str,
        *,
        worker_generation: int,
        action: str,
        now: datetime | None = None,
    ) -> JobView:
        """Record that the current attempt was stopped from outside.

        The worker calls this after SIGTERM, and the controller calls it when
        Kubernetes reports a disrupted Pod. Spot attempts increment the
        interruption counter so the next attempt can obey the configured
        fallback policy. On-Demand attempts remain interruptions, but must not
        be misclassified as Spot events. Recording the same attempt twice
        changes nothing, so a SIGTERM seen by both is counted once.
        """

        job = self._require_worker_generation(job_id, worker_generation)
        if job.status == JobStatus.COMPLETED:
            raise WorkerFencedError(f"Job {job_id} already completed")

        attempt = self._current_attempt(job)
        if attempt is not None and attempt.status == AttemptStatus.INTERRUPTED:
            return job

        interrupted_at = now or datetime.now(UTC)
        if attempt is not None and attempt.placement == ExecutionPlacement.SPOT:
            job.spot_interruption_count += 1
            job.last_spot_interruption_at = interrupted_at
            job.last_spot_interruption_action = action

        job.status = JobStatus.INTERRUPTING
        self._finish_current_attempt(
            job,
            status=AttemptStatus.INTERRUPTED,
            ended_at=interrupted_at,
            reason=action,
        )
        return self.job_repository.save(job)

    def mark_failed(
        self,
        job_id: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> JobView:
        job = self._require_job(job_id)

        if job.status == JobStatus.COMPLETED:
            raise WorkerFencedError(f"Job {job_id} already completed")

        self._account_worker_runtime(job, ended_at=now or datetime.now(UTC))
        self._finish_current_attempt(
            job,
            status=AttemptStatus.FAILED,
            ended_at=now or datetime.now(UTC),
            reason=reason,
        )
        job.worker_generation += 1
        job.status = JobStatus.FAILED
        job.failure_reason = reason
        job.failed_at = now or datetime.now(UTC)
        job.worker_instance_id = None
        job.worker_instance_type = None
        job.worker_market_type = None
        job.worker_started_at = None
        job.worker_heartbeat_at = None
        return self.job_repository.save(job)

    def abandon_job(
        self,
        job_id: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> JobView:
        job = self._require_job(job_id)

        if job.status == JobStatus.COMPLETED:
            raise ValueError("Completed jobs cannot be abandoned")

        self._account_worker_runtime(job, ended_at=now or datetime.now(UTC))
        self._finish_current_attempt(
            job,
            status=AttemptStatus.CANCELLED,
            ended_at=now or datetime.now(UTC),
            reason=reason,
        )
        job.worker_generation += 1
        job.status = JobStatus.ABANDONED
        job.failure_reason = reason
        job.failed_at = now or datetime.now(UTC)
        job.worker_instance_id = None
        job.worker_instance_type = None
        job.worker_market_type = None
        job.worker_launch_requested_at = None
        job.worker_started_at = None
        job.worker_heartbeat_at = None
        return self.job_repository.save(job)

    def restore_incomplete_jobs(self) -> list[str]:
        job_ids_to_enqueue: list[str] = []

        for job in self.job_repository.list():
            if job.status in {
                JobStatus.COMPLETED,
                JobStatus.FAILED,
                JobStatus.ABANDONED,
            }:
                continue

            if job.status == JobStatus.INTERRUPTING:
                self.job_repository.save(job)
                continue

            should_enqueue = False

            if job.status in {JobStatus.SUBMITTING, JobStatus.SUBMISSION_FAILED}:
                job.status = JobStatus.QUEUED
                should_enqueue = True
            elif job.processed_records > 0:
                job.status = JobStatus.RECOVERING
                job.recovery_count += 1
                should_enqueue = True
            else:
                job.status = JobStatus.QUEUED
                should_enqueue = True

            self.job_repository.save(job)

            if should_enqueue:
                job_ids_to_enqueue.append(job.job_id)

        return job_ids_to_enqueue

    def get_job(self, job_id: str) -> JobView | None:
        return self.job_repository.get(job_id)

    def list_jobs(self) -> list[JobView]:
        return self.job_repository.list()

    def mark_running(
        self,
        job_id: str,
        *,
        worker_generation: int | None = None,
    ) -> JobView:
        job = self._require_worker_generation(job_id, worker_generation)
        self._restore_checkpoint(job)
        now = datetime.now(UTC)
        attempt = self._ensure_current_attempt(job, requested_at=now)
        attempt.status = AttemptStatus.RUNNING
        attempt.started_at = now
        job.status = (
            JobStatus.RUNNING if job.processed_records == 0 else JobStatus.RECOVERING
        )
        job.worker_started_at = now
        job.worker_heartbeat_at = now
        return self.job_repository.save(job)

    def advance_job(
        self,
        job_id: str,
        *,
        worker_generation: int | None = None,
    ) -> JobView:
        job = self._require_worker_generation(job_id, worker_generation)
        job = self.workload_processor.process_chunk(job)
        checkpoint = WorkloadCheckpoint(
            job_id=job.job_id,
            generation=job.worker_generation,
            sequence=job.checkpoint_count,
            processed_records=job.processed_records,
            result_checksum=job.result_checksum,
        )
        checkpoint_reference = self.checkpoint_store.save(checkpoint)
        job.latest_checkpoint_key = checkpoint_reference.key
        job.latest_checkpoint_at = checkpoint.created_at
        attempt = self._current_attempt(job)
        if attempt is not None:
            attempt.checkpoint_key = checkpoint_reference.key

        if job.processed_records >= job.total_records:
            self._account_worker_runtime(job, ended_at=datetime.now(UTC))
            job.status = JobStatus.COMPLETED
            self._finish_current_attempt(
                job,
                status=AttemptStatus.SUCCEEDED,
                ended_at=datetime.now(UTC),
            )

        return self.job_repository.save(job)

    def _restore_checkpoint(self, job: JobView) -> None:
        if job.latest_checkpoint_key is None:
            return

        checkpoint = self.checkpoint_store.load(job.latest_checkpoint_key)
        if checkpoint is None:
            raise RuntimeError(
                f"Checkpoint {job.latest_checkpoint_key} does not exist"
            )
        if checkpoint.job_id != job.job_id:
            raise RuntimeError(
                f"Checkpoint {job.latest_checkpoint_key} belongs to another job"
            )
        if checkpoint.processed_records != job.last_checkpoint_records:
            raise RuntimeError(
                f"Checkpoint progress does not match job state for {job.job_id}"
            )

        job.processed_records = checkpoint.processed_records
        job.result_checksum = checkpoint.result_checksum

    def request_worker_launch(
        self,
        job_id: str,
        *,
        max_attempts: int,
        now: datetime | None = None,
    ) -> JobView:
        job = self._require_job(job_id)

        if self._spent_launch_attempts(job) >= max_attempts:
            self.mark_failed(
                job_id,
                reason=f"Exceeded maximum worker launch attempts ({max_attempts}).",
                now=now,
            )
            raise WorkerLaunchLimitExceeded(
                f"Job {job_id} exceeded {max_attempts} worker launch attempts"
            )

        job.worker_generation += 1
        job.worker_launch_attempts += 1
        job.worker_launch_requested_at = now or datetime.now(UTC)
        job.attempts.append(
            JobAttempt(
                generation=job.worker_generation,
                placement=job.next_execution_placement(),
                requested_at=job.worker_launch_requested_at,
            )
        )
        job.worker_started_at = None
        job.worker_heartbeat_at = None
        return self.job_repository.save(job)

    def begin_recovery(
        self,
        job_id: str,
        *,
        expected_generation: int,
        reason: str = "Worker became unavailable",
        now: datetime | None = None,
    ) -> JobView:
        job = self._require_worker_generation(job_id, expected_generation)

        if job.status == JobStatus.COMPLETED:
            raise WorkerFencedError(f"Job {job_id} already completed")

        self._account_worker_runtime(job, ended_at=now or datetime.now(UTC))
        attempt = self._current_attempt(job)
        if attempt is not None and attempt.status not in {
            AttemptStatus.INTERRUPTED,
            AttemptStatus.FAILED,
        }:
            self._finish_current_attempt(
                job,
                status=AttemptStatus.FAILED,
                ended_at=now or datetime.now(UTC),
                reason=reason,
            )
        job.status = JobStatus.RECOVERING
        job.recovery_count += 1
        job.worker_instance_id = None
        job.worker_instance_type = None
        job.worker_market_type = None
        job.worker_started_at = None
        job.worker_heartbeat_at = None
        job.worker_launch_requested_at = now or datetime.now(UTC)
        return self.job_repository.save(job)

    def record_worker_heartbeat(
        self,
        job_id: str,
        *,
        worker_generation: int | None = None,
        now: datetime | None = None,
    ) -> JobView:
        job = self._require_worker_generation(job_id, worker_generation)
        job.worker_heartbeat_at = now or datetime.now(UTC)
        return self.job_repository.save(job)

    def _account_worker_runtime(self, job: JobView, *, ended_at: datetime) -> None:
        if (
            job.worker_started_at is None
            or job.worker_hourly_rate is None
            or job.worker_runtime_accounted_generation >= job.worker_generation
        ):
            return

        last_known_worker_time = job.worker_heartbeat_at or ended_at
        effective_end = min(last_known_worker_time, ended_at)

        if effective_end <= job.worker_started_at:
            return

        runtime_seconds = (effective_end - job.worker_started_at).total_seconds()
        estimated_cost = runtime_seconds / 3600 * job.worker_hourly_rate

        job.worker_runtime_seconds += runtime_seconds
        job.estimated_worker_compute_cost += estimated_cost
        job.worker_runtime_accounted_generation = job.worker_generation

    def _ensure_current_attempt(
        self,
        job: JobView,
        *,
        requested_at: datetime,
    ) -> JobAttempt:
        attempt = self._current_attempt(job)
        if attempt is not None:
            return attempt

        attempt = JobAttempt(
            generation=job.worker_generation,
            placement=job.next_execution_placement(),
            requested_at=requested_at,
        )
        job.attempts.append(attempt)
        return attempt

    @staticmethod
    def _spent_launch_attempts(job: JobView) -> int:
        """Count the attempts that use up the job's launch budget.

        Spot interruptions are bounded separately by ``max_spot_interruptions``,
        after which placement moves to On-Demand, so they do not spend the
        launch budget. Otherwise a job allowed several Spot interruptions could
        run out of launches before it ever reached On-Demand.
        """
        return sum(
            1
            for attempt in job.attempts
            if not (
                attempt.status == AttemptStatus.INTERRUPTED
                and attempt.placement == ExecutionPlacement.SPOT
            )
        )

    def _current_attempt(self, job: JobView) -> JobAttempt | None:
        for attempt in reversed(job.attempts):
            if attempt.generation == job.worker_generation:
                return attempt
        return None

    def _finish_current_attempt(
        self,
        job: JobView,
        *,
        status: AttemptStatus,
        ended_at: datetime,
        reason: str | None = None,
    ) -> None:
        attempt = self._current_attempt(job)
        if attempt is None:
            return
        attempt.status = status
        attempt.ended_at = ended_at
        attempt.checkpoint_key = job.latest_checkpoint_key
        attempt.failure_reason = reason

    def _require_job(self, job_id: str) -> JobView:
        job = self.job_repository.get(job_id)
        if job is None:
            raise KeyError(f"Unknown job_id: {job_id}")
        return job

    def _require_worker_generation(
        self,
        job_id: str,
        worker_generation: int | None,
    ) -> JobView:
        job = self._require_job(job_id)

        if worker_generation is not None and job.worker_generation != worker_generation:
            raise WorkerFencedError(
                f"Worker generation {worker_generation} is fenced for {job_id}"
            )

        return job
