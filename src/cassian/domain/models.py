from datetime import UTC, datetime
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field


class JobStatus(str, Enum):
    SUBMITTING = "SUBMITTING"
    SUBMISSION_FAILED = "SUBMISSION_FAILED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    INTERRUPTING = "INTERRUPTING"
    RECOVERING = "RECOVERING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    ABANDONED = "ABANDONED"


class ExecutionPolicy(str, Enum):
    SPOT_PREFERRED = "spot_preferred"
    ON_DEMAND_ONLY = "on_demand_only"


class ExecutionPlacement(str, Enum):
    SPOT = "spot"
    ON_DEMAND = "on_demand"


class AttemptStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    INTERRUPTED = "interrupted"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobAttempt(BaseModel):
    generation: int = Field(ge=0)
    placement: ExecutionPlacement
    status: AttemptStatus = AttemptStatus.PENDING
    requested_at: datetime
    started_at: datetime | None = None
    ended_at: datetime | None = None
    external_id: str | None = None
    checkpoint_key: str | None = None
    failure_reason: str | None = None
    hourly_rate: float | None = Field(default=None, ge=0)


class WorkloadCheckpoint(BaseModel):
    schema_version: int = 1
    job_id: str
    generation: int = Field(ge=0)
    sequence: int = Field(gt=0)
    processed_records: int = Field(ge=0)
    result_checksum: int = Field(ge=0)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class JobCreate(BaseModel):
    total_records: int = Field(default=200_000, gt=0)
    chunk_size: int = Field(default=50_000, gt=0)
    required_vcpus: int = Field(default=2, gt=0)
    required_memory_gib: float = Field(default=4.0, gt=0)
    estimated_runtime_hours: float = Field(default=6.0, gt=0)
    checkpoint_interval_hours: float = Field(default=0.5, gt=0)
    execution_policy: ExecutionPolicy = ExecutionPolicy.SPOT_PREFERRED
    max_spot_interruptions: int = Field(default=2, gt=0)


class JobAbandon(BaseModel):
    reason: str = Field(
        default="Abandoned by an operator.",
        min_length=1,
        max_length=500,
    )


class FleetOverview(BaseModel):
    generated_at: datetime
    total_jobs: int
    active_jobs: int
    completed_jobs: int
    failed_jobs: int
    abandoned_jobs: int
    jobs_by_status: dict[str, int]
    total_records: int
    processed_records: int
    processed_records_percent: float
    total_checkpoints: int
    total_recoveries: int
    total_spot_interruptions: int
    active_worker_count: int
    estimated_placement_cost: float
    observed_worker_runtime_seconds: float
    estimated_observed_worker_cost: float
    spot_runtime_seconds: float
    on_demand_runtime_seconds: float
    fallback_count: int
    recovery_successes: int
    checkpoint_age_seconds_p95: float | None = None
    completed_job_duration_seconds_p50: float | None = None
    completed_job_duration_seconds_p95: float | None = None
    estimated_on_demand_baseline_cost: float
    estimated_savings: float


class JobView(BaseModel):
    job_id: str
    status: JobStatus
    total_records: int
    chunk_size: int
    required_vcpus: int
    required_memory_gib: float
    estimated_runtime_hours: float
    checkpoint_interval_hours: float
    execution_policy: ExecutionPolicy = ExecutionPolicy.SPOT_PREFERRED
    max_spot_interruptions: int = Field(default=2, gt=0)
    processed_records: int
    progress_percent: float
    last_checkpoint_records: int
    recovery_count: int
    checkpoint_count: int
    result_checksum: int
    latest_checkpoint_key: str | None = None
    latest_checkpoint_at: datetime | None = None
    worker_instance_id: str | None
    worker_instance_type: str | None
    worker_market_type: str | None
    worker_launch_requested_at: datetime | None = None
    worker_started_at: datetime | None = None
    worker_heartbeat_at: datetime | None = None
    worker_launch_attempts: int = 0
    worker_generation: int = 0
    worker_runtime_seconds: float = 0.0
    estimated_worker_compute_cost: float = 0.0
    worker_hourly_rate: float | None = None
    worker_runtime_accounted_generation: int = 0
    pricing_source: str | None = None
    on_demand_hourly_rate: float | None = Field(default=None, ge=0)
    spot_interruption_count: int = 0
    last_spot_interruption_at: datetime | None = None
    last_spot_interruption_action: str | None = None
    attempts: list[JobAttempt] = Field(default_factory=list)
    placement_strategy: str | None = None
    placement_source: str | None = None
    placement_instance_type: str | None = None
    placement_market_type: str | None = None
    placement_expected_total_cost: float | None = None
    placement_interruption_probability: float | None = None
    failure_reason: str | None = None
    failed_at: datetime | None = None
    storage_version: int = Field(default=0, exclude=True)

    @classmethod
    def new(
        cls,
        *,
        total_records: int,
        chunk_size: int,
        required_vcpus: int = 2,
        required_memory_gib: float = 4.0,
        estimated_runtime_hours: float = 6.0,
        checkpoint_interval_hours: float = 0.5,
        execution_policy: ExecutionPolicy = ExecutionPolicy.SPOT_PREFERRED,
        max_spot_interruptions: int = 2,
    ) -> "JobView":
        return cls(
            job_id=f"JOB-{uuid4().hex[:8].upper()}",
            status=JobStatus.SUBMITTING,
            total_records=total_records,
            chunk_size=chunk_size,
            required_vcpus=required_vcpus,
            required_memory_gib=required_memory_gib,
            estimated_runtime_hours=estimated_runtime_hours,
            checkpoint_interval_hours=checkpoint_interval_hours,
            execution_policy=execution_policy,
            max_spot_interruptions=max_spot_interruptions,
            processed_records=0,
            progress_percent=0.0,
            last_checkpoint_records=0,
            recovery_count=0,
            checkpoint_count=0,
            result_checksum=0,
            worker_instance_id=None,
            worker_instance_type=None,
            worker_market_type=None,
        )

    def next_execution_placement(self) -> ExecutionPlacement:
        if self.execution_policy == ExecutionPolicy.ON_DEMAND_ONLY:
            return ExecutionPlacement.ON_DEMAND

        if self.spot_interruption_count >= self.max_spot_interruptions:
            return ExecutionPlacement.ON_DEMAND

        return ExecutionPlacement.SPOT
