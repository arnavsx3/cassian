"""Deterministic Kubernetes Job manifests for Cassian worker attempts."""

from __future__ import annotations

import re
from hashlib import sha256
from typing import Any

from cassian.core.config import Settings
from cassian.domain.models import ExecutionPlacement, JobView

_MAX_JOB_NAME_LENGTH = 63
_INVALID_DNS_LABEL_CHARACTERS = re.compile(r"[^a-z0-9-]+")


def kubernetes_job_name(*, job_id: str, generation: int) -> str:
    """Build the stable DNS-label name for one Cassian attempt."""
    if generation < 1:
        raise ValueError("Worker generation must be at least one")

    normalized_job_id = _INVALID_DNS_LABEL_CHARACTERS.sub("-", job_id.lower())
    normalized_job_id = normalized_job_id.strip("-") or "job"
    name = f"cassian-worker-{normalized_job_id}-{generation}"
    if len(name) <= _MAX_JOB_NAME_LENGTH:
        return name

    suffix = sha256(f"{job_id}:{generation}".encode()).hexdigest()[:8]
    prefix_length = _MAX_JOB_NAME_LENGTH - len(suffix) - 1
    return f"{name[:prefix_length].rstrip('-')}-{suffix}"


def worker_pod_selector(*, job_id: str, generation: int) -> str:
    """Select the Pods of one Cassian attempt by its identity labels."""
    return f"cassian.io/job-id={job_id},cassian.io/generation={generation}"


class KubernetesJobManifestBuilder:
    """Creates worker Job manifests without importing a Kubernetes client."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def build(
        self,
        *,
        job: JobView,
        generation: int,
        placement: ExecutionPlacement,
    ) -> dict[str, Any]:
        self._validate_settings()
        name = kubernetes_job_name(job_id=job.job_id, generation=generation)
        labels = self._labels(
            job_id=job.job_id,
            generation=generation,
            placement=placement,
        )

        pod_spec: dict[str, Any] = {
            "serviceAccountName": self.settings.kubernetes_worker_service_account,
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "terminationGracePeriodSeconds": (
                self.settings.kubernetes_worker_termination_grace_period_seconds
            ),
            "securityContext": {
                "runAsNonRoot": True,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    "name": "worker",
                    "image": self.settings.kubernetes_worker_image,
                    "imagePullPolicy": "IfNotPresent",
                    "env": self._environment(job_id=job.job_id, generation=generation),
                    "resources": {
                        "requests": {
                            "cpu": str(job.required_vcpus),
                            "memory": self._memory_quantity(job.required_memory_gib),
                        }
                    },
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "capabilities": {"drop": ["ALL"]},
                        "readOnlyRootFilesystem": True,
                        "runAsNonRoot": True,
                    },
                }
            ],
        }
        if placement == ExecutionPlacement.SPOT:
            pod_spec["nodeSelector"] = self.settings.kubernetes_spot_node_selector
            pod_spec["tolerations"] = self.settings.kubernetes_spot_tolerations
        else:
            pod_spec["nodeSelector"] = self.settings.kubernetes_on_demand_node_selector

        return {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {
                "name": name,
                "namespace": self.settings.kubernetes_namespace,
                "labels": labels,
            },
            "spec": {
                "backoffLimit": 0,
                "template": {
                    "metadata": {"labels": labels},
                    "spec": pod_spec,
                },
            },
        }

    def _validate_settings(self) -> None:
        required = {
            "AWS_REGION": self.settings.aws_region,
            "DYNAMODB_JOB_TABLE": self.settings.dynamodb_job_table,
            "S3_CHECKPOINT_BUCKET": self.settings.s3_checkpoint_bucket,
            "KUBERNETES_WORKER_IMAGE": self.settings.kubernetes_worker_image,
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise ValueError(f"Missing Kubernetes worker settings: {', '.join(missing)}")

    def _environment(self, *, job_id: str, generation: int) -> list[dict[str, str]]:
        return [
            {"name": "CASSIAN_JOB_ID", "value": job_id},
            {"name": "CASSIAN_WORKER_GENERATION", "value": str(generation)},
            {"name": "JOB_BACKEND", "value": "dynamodb"},
            {"name": "CHECKPOINT_BACKEND", "value": "s3"},
            {"name": "AWS_REGION", "value": self.settings.aws_region or ""},
            {"name": "AWS_DEFAULT_REGION", "value": self.settings.aws_region or ""},
            {
                "name": "DYNAMODB_JOB_TABLE",
                "value": self.settings.dynamodb_job_table or "",
            },
            {
                "name": "S3_CHECKPOINT_BUCKET",
                "value": self.settings.s3_checkpoint_bucket or "",
            },
            {
                "name": "S3_CHECKPOINT_PREFIX",
                "value": self.settings.s3_checkpoint_prefix,
            },
        ]

    @staticmethod
    def _labels(
        *,
        job_id: str,
        generation: int,
        placement: ExecutionPlacement,
    ) -> dict[str, str]:
        return {
            "app.kubernetes.io/name": "cassian",
            "app.kubernetes.io/component": "worker",
            "app.kubernetes.io/managed-by": "cassian",
            "cassian.io/job-id": job_id,
            "cassian.io/generation": str(generation),
            "cassian.io/placement": placement.value,
            "cassian.io/owner": "cassian-control-plane",
        }

    @staticmethod
    def _memory_quantity(memory_gib: float) -> str:
        if memory_gib.is_integer():
            return f"{int(memory_gib)}Gi"
        return f"{memory_gib:g}Gi"
