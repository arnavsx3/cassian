from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    job_backend: Literal["filesystem", "dynamodb"] = "filesystem"
    job_state_dir: Path = Path("data/jobs")
    dynamodb_job_table: str | None = None

    checkpoint_backend: Literal["filesystem", "s3"] = "filesystem"
    checkpoint_dir: Path = Path("data/checkpoints")
    aws_region: str | None = None
    s3_checkpoint_bucket: str | None = None
    s3_checkpoint_prefix: str = "cassian/checkpoints"

    queue_backend: Literal["memory", "sqs"] = "memory"
    sqs_queue_url: str | None = None
    sqs_visibility_timeout: int = 120
    sqs_wait_time_seconds: int = 5

    worker_chunk_delay_seconds: float = 0.05
    embedded_worker_enabled: bool = False
    worker_poll_interval_seconds: float = 1.0
    worker_execution_mode: Literal["local", "ec2", "kubernetes"] = "local"
    worker_interruption_poll_seconds: float = Field(default=5.0, gt=0)
    worker_heartbeat_timeout_seconds: int = Field(default=90, gt=0)
    controller_reconcile_interval_seconds: int = Field(default=30, gt=0)
    max_worker_launch_attempts: int = Field(default=3, gt=0)

    placement_checkpoint_recovery_cost: float = Field(default=2.0, ge=0)
    placement_relaunch_cost: float = Field(default=8.0, ge=0)

    ec2_worker_ami_id: str | None = None
    ec2_worker_artifact_s3_uri: str | None = None
    ec2_worker_instance_type_override: str | None = None
    ec2_worker_instance_profile_name: str | None = None
    ec2_worker_subnet_id: str | None = None
    ec2_worker_security_group_ids: list[str] = Field(default_factory=list)

    kubernetes_namespace: str = "cassian"
    kubernetes_worker_image: str | None = None
    kubernetes_worker_service_account: str = "cassian-worker"
    kubernetes_spot_node_selector: dict[str, str] = Field(
        default_factory=lambda: {"cassian.io/capacity": "spot"}
    )
    kubernetes_spot_tolerations: list[dict[str, str]] = Field(
        default_factory=lambda: [
            {
                "key": "cassian.io/spot",
                "operator": "Equal",
                "value": "true",
                "effect": "NoSchedule",
            }
        ]
    )
    kubernetes_on_demand_node_selector: dict[str, str] = Field(
        default_factory=lambda: {"cassian.io/capacity": "on-demand"}
    )
    kubernetes_worker_termination_grace_period_seconds: int = Field(
        default=120,
        gt=0,
    )

    default_total_records: int = 200_000
    default_chunk_size: int = 50_000

    @property
    def aws_enabled(self) -> bool:
        return (
            self.job_backend == "dynamodb"
            or self.queue_backend == "sqs"
            or self.checkpoint_backend == "s3"
            or self.worker_execution_mode in {"ec2", "kubernetes"}
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
