from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from environment variables set by the Helm chart."""

    model_config = SettingsConfigDict(extra="ignore")

    aws_region: str | None = None
    dynamodb_job_table: str | None = None
    s3_checkpoint_bucket: str | None = None
    s3_checkpoint_prefix: str = "cassian/checkpoints"
    # Trip aggregation reads and writes under these prefixes of the same bucket.
    s3_input_prefix: str = "cassian/input"
    s3_output_prefix: str = "cassian/output"

    worker_chunk_delay_seconds: float = 0.05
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
