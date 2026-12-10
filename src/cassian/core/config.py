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
    job_state_dir: Path = Path("/tmp/cassian/jobs")
    dynamodb_job_table: str | None = None

    checkpoint_backend: Literal["filesystem", "s3"] = "filesystem"
    checkpoint_dir: Path = Path("/tmp/cassian/checkpoints")
    aws_region: str | None = None
    s3_checkpoint_bucket: str | None = None
    s3_checkpoint_prefix: str = "cassian/checkpoints"

    worker_chunk_delay_seconds: float = 0.05
    embedded_worker_enabled: bool = False
    worker_poll_interval_seconds: float = 1.0
    worker_execution_mode: Literal["local", "kubernetes"] = "local"
    worker_heartbeat_timeout_seconds: int = Field(default=90, gt=0)
    # How long a launched worker Pod may wait for a node or an image before
    # the attempt is replaced. Pending Pods cannot heartbeat, so this is
    # separate from, and longer than, the heartbeat timeout.
    worker_pending_timeout_seconds: int = Field(default=600, gt=0)
    controller_reconcile_interval_seconds: int = Field(default=30, gt=0)
    max_worker_launch_attempts: int = Field(default=3, gt=0)
    # Metrics scrapes within this many seconds of the last job-table scan
    # reuse its result. Zero scans on every scrape.
    metrics_cache_seconds: float = Field(default=15.0, ge=0)
    # Set these from the actual node-group rates used by this environment. They
    # intentionally default to None so Cassian never invents a savings figure.
    spot_worker_hourly_rate: float | None = Field(default=None, ge=0)
    on_demand_worker_hourly_rate: float | None = Field(default=None, ge=0)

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


    @property
    def aws_enabled(self) -> bool:
        return (
            self.job_backend == "dynamodb"
            or self.checkpoint_backend == "s3"
            or self.worker_execution_mode == "kubernetes"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
