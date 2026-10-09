from datetime import UTC, datetime, timedelta

from cassian.domain.models import (
    AttemptStatus,
    ExecutionPlacement,
    ExecutionPolicy,
    JobAttempt,
    JobStatus,
    JobView,
    WorkloadCheckpoint,
)
from cassian.placement.models import PlacementDecision, WorkerMarketType
from cassian.services.checkpoint_store import (
    CheckpointStore,
    InMemoryCheckpointStore,
)
from cassian.services.job_repository import JobRepository
from cassian.workloads.processor import WorkloadProcessor

CURATED_PRICING_SOURCE = "curated placement catalog"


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
        estimated_runtime_hours: float = 6.0,
        checkpoint_interval_hours: float = 0.5,
        execution_policy: ExecutionPolicy = ExecutionPolicy.SPOT_PREFERRED,
        max_spot_interruptions: int = 2,
    ) -> JobView:
        job = JobView.new(
            total_records=total_records,
            chunk_size=chunk_size,
            required_vcpus=required_vcpus,
            required_memory_gib=required_memory_gib,
            estimated_runtime_hours=estimated_runtime_hours,
            checkpoint_interval_hours=checkpoint_interval_hours,
            execution_policy=execution_policy,
            max_spot_interruptions=max_spot_interruptions,
        )
        return self.job_repository.create(job)

    def record_placement_decision(
        self,
        job_id: str,
        *,
        worker_generation: int,
        decision: PlacementDecision,
        source: str,
    ) -> JobView:
        job = self._require_worker_generation(job_id, worker_generation)
        job.placement_strategy = decision.strategy.value
        job.placement_source = source
        job.placement_instance_type = decision.profile.instance_type
        job.placement_market_type = decision.market_type.value
        job.placement_expected_total_cost = decision.cost_estimate.expected_total_cost
        job.placement_interruption_probability = (
            decision.cost_estimate.interruption_probability
        )
        job.worker_hourly_rate = self._worker_hourly_rate(decision)
        job.pricing_source = CURATED_PRICING_SOURCE
        attempt = self._current_attempt(job)
        if attempt is not None:
            attempt.placement = (
                ExecutionPlacement.SPOT
                if decision.market_type == WorkerMarketType.SPOT
                else ExecutionPlacement.ON_DEMAND
            )
        return self.job_repository.save(job)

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
    ) -> JobView:
        """Record policy-derived placement without the retired risk catalogue."""
        job = self._require_worker_generation(job_id, worker_generation)
        job.placement_strategy = "operational_policy"
        job.placement_source = source
        job.placement_instance_type = None
        job.placement_market_type = placement.value
        job.placement_expected_total_cost = None
        job.placement_interruption_probability = None
        job.worker_hourly_rate = None
        job.pricing_source = None
        attempt = self._current_attempt(job)
        if attempt is not None:
            attempt.placement = placement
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

    def mark_spot_interruption(
        self,
        job_id: str,
        *,
        worker_generation: int,
        action: str,
        now: datetime | None = None,
    ) -> JobView:
        job = self._require_worker_generation(job_id, worker_generation)

        if job.status == JobStatus.COMPLETED:
            raise WorkerFencedError(f"Job {job_id} already completed")

        job.status = JobStatus.INTERRUPTING
        job.spot_interruption_count += 1
        job.last_spot_interruption_at = now or datetime.now(UTC)
        job.last_spot_interruption_action = action
        self._finish_current_attempt(
            job,
            status=AttemptStatus.INTERRUPTED,
            ended_at=job.last_spot_interruption_at,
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

    def restore_incomplete_jobs(
        self,
        *,
        requeue_submitting_only: bool,
    ) -> list[str]:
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
                should_enqueue = not requeue_submitting_only
            else:
                job.status = JobStatus.QUEUED
                should_enqueue = not requeue_submitting_only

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

        if job.worker_launch_attempts >= max_attempts:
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

    def find_interrupted_jobs(self) -> list[JobView]:
        return [
            job
            for job in self.job_repository.list()
            if job.status == JobStatus.INTERRUPTING
        ]

    def find_stale_worker_jobs(
        self,
        *,
        stale_after: timedelta,
        now: datetime | None = None,
    ) -> list[JobView]:
        current_time = now or datetime.now(UTC)
        cutoff = current_time - stale_after
        stale_jobs: list[JobView] = []

        for job in self.job_repository.list():
            if job.status not in {
                JobStatus.QUEUED,
                JobStatus.RUNNING,
                JobStatus.RECOVERING,
            }:
                continue

            last_signal = job.worker_heartbeat_at or job.worker_launch_requested_at
            if last_signal is not None and last_signal <= cutoff:
                stale_jobs.append(job)

        return stale_jobs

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

    def _worker_hourly_rate(self, decision: PlacementDecision) -> float:
        if decision.market_type == WorkerMarketType.SPOT:
            return decision.profile.spot_price_per_hour

        return decision.profile.on_demand_price_per_hour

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
