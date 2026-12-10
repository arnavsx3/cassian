"""Kubernetes Job creation adapter for the Cassian control plane."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class KubernetesBatchClient(Protocol):
    """The small portion of the Kubernetes batch API Cassian needs."""

    def create_namespaced_job(self, *, namespace: str, body: dict[str, Any]) -> Any: ...

    def read_namespaced_job(self, *, name: str, namespace: str) -> Any: ...

    def delete_namespaced_job(
        self, *, name: str, namespace: str, propagation_policy: str
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class KubernetesJobLaunchResult:
    job_name: str
    job_uid: str

    @property
    def external_id(self) -> str:
        return f"{self.job_name}/{self.job_uid}"


class KubernetesJobLauncher:
    """Creates worker Jobs and makes repeated creation safe."""

    def __init__(self, client: KubernetesBatchClient) -> None:
        self.client = client

    def launch(self, *, manifest: dict[str, Any]) -> KubernetesJobLaunchResult:
        metadata = _mapping_value(manifest, "metadata")
        name = _required_string(metadata, "name")
        namespace = _required_string(metadata, "namespace")
        expected_labels = _string_mapping(_mapping_value(metadata, "labels"))

        try:
            created = self.client.create_namespaced_job(
                namespace=namespace,
                body=manifest,
            )
        except Exception as exc:
            if getattr(exc, "status", None) != 409:
                raise
            created = self.client.read_namespaced_job(name=name, namespace=namespace)
            self._validate_existing_job(
                existing=created,
                expected_labels=expected_labels,
                name=name,
            )

        created_metadata = _object_value(created, "metadata")
        return KubernetesJobLaunchResult(
            job_name=_required_string(created_metadata, "name"),
            job_uid=_required_string(created_metadata, "uid"),
        )

    def delete(self, *, name: str, namespace: str) -> None:
        """Delete a worker Job and its Pods; a Job already gone is fine."""
        try:
            self.client.delete_namespaced_job(
                name=name,
                namespace=namespace,
                propagation_policy="Background",
            )
        except Exception as exc:
            if getattr(exc, "status", None) != 404:
                raise

    @staticmethod
    def _validate_existing_job(
        *,
        existing: Any,
        expected_labels: dict[str, str],
        name: str,
    ) -> None:
        existing_metadata = _object_value(existing, "metadata")
        existing_labels = _string_mapping(_object_value(existing_metadata, "labels"))
        identity_labels = {
            key: value
            for key, value in expected_labels.items()
            if key.startswith("cassian.io/")
        }
        mismatched = {
            key: {"expected": value, "actual": existing_labels.get(key)}
            for key, value in identity_labels.items()
            if existing_labels.get(key) != value
        }
        if mismatched:
            raise ValueError(
                f"Existing Kubernetes Job {name!r} has a different Cassian identity: "
                f"{mismatched}"
            )


def build_in_cluster_kubernetes_client() -> KubernetesBatchClient:
    """Build the control-plane Kubernetes client from its pod identity."""
    try:
        from kubernetes import client, config
    except ImportError as exc:  # pragma: no cover - exercised in deployed mode
        raise RuntimeError(
            "The kubernetes package is required for Kubernetes execution mode"
        ) from exc

    config.load_incluster_config()
    return client.BatchV1Api()


def _object_value(value: Any, key: str) -> Any:
    if isinstance(value, Mapping):
        return value.get(key)
    return getattr(value, key, None)


def _mapping_value(value: Any, key: str) -> Mapping[str, Any]:
    item = _object_value(value, key)
    if not isinstance(item, Mapping):
        raise TypeError(f"Kubernetes Job is missing mapping field {key!r}")
    return item


def _string_mapping(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError("Kubernetes Job labels must be a mapping")
    return {str(key): str(item) for key, item in value.items()}


def _required_string(value: Any, key: str) -> str:
    item = _object_value(value, key)
    if not isinstance(item, str) or not item:
        raise ValueError(f"Kubernetes Job is missing string field {key!r}")
    return item
