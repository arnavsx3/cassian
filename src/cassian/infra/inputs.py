from typing import Any, Protocol

from cassian.core.aws import build_s3_client
from cassian.core.config import Settings

MAX_INPUT_FILES = 1_000


class InputCatalog(Protocol):
    def list_inputs(self, dataset: str) -> list[str]: ...


class S3InputCatalog:
    """Lists a dataset's gzip CSV files under the S3 input prefix."""

    def __init__(self, *, bucket: str, input_prefix: str, client: Any) -> None:
        self.bucket = bucket
        self.input_prefix = input_prefix.strip("/")
        self.client = client

    def list_inputs(self, dataset: str) -> list[str]:
        prefix = f"{self.input_prefix}/{dataset}/"
        keys: list[str] = []
        for page in self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        ):
            keys.extend(
                item["Key"] for item in page.get("Contents", [])
                if item["Key"].endswith(".csv.gz")
            )
            if len(keys) > MAX_INPUT_FILES:
                raise ValueError(f"Dataset {dataset} has more than {MAX_INPUT_FILES} files")
        return sorted(keys)


def build_input_catalog(settings: Settings) -> S3InputCatalog:
    if not settings.s3_checkpoint_bucket:
        raise ValueError("S3_CHECKPOINT_BUCKET is required")
    return S3InputCatalog(
        bucket=settings.s3_checkpoint_bucket,
        input_prefix=settings.s3_input_prefix,
        client=build_s3_client(settings),
    )
