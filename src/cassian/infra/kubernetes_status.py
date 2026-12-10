"""Read-only Kubernetes Job and Pod status adapter for reconciliation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol


class KubernetesJobState(StrEnum):
    MISSING = "missing"
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class KubernetesJobObservation:
    state: KubernetesJobState
    reason: str | None = None
    # True when the attempt's Pod was stopped from outside (eviction, node
    # loss, preemption, deletion) rather than failing on its own.
    disrupted: bool = False


class KubernetesJobReader(Protocol):
    def read_namespaced_job(self, *, name: str, namespace: str) -> Any: ...


class KubernetesPodReader(Protocol):
    def list_namespaced_pod(self, *, namespace: str, label_selector: str) -> Any: ...


# Pod status reasons Kubernetes sets when it stops a Pod from outside.
_DISRUPTED_POD_REASONS = frozenset(
    {"Evicted", "NodeLost", "NodeShutdown", "Shutdown", "Terminated"}
)
# The worker exits with 143 only after it receives SIGTERM.
_WORKER_SIGTERM_EXIT_CODE = 143


class KubernetesJobInspector:
    """Converts Kubernetes client objects into a small reconciliation view.

    A Job's own failure reason (for example ``BackoffLimitExceeded``) does not
    say why its Pod stopped. When a Pod reader is configured, the inspector
    also reads the attempt's Pods to tell an outside disruption apart from a
    workload failure.
    """

    def __init__(
        self,
        client: KubernetesJobReader,
        *,
        namespace: str,
        pod_client: KubernetesPodReader | None = None,
    ) -> None:
        self.client = client
        self.namespace = namespace
        self.pod_client = pod_client

    def inspect(
        self,
        *,
        name: str,
        pod_selector: str | None = None,
    ) -> KubernetesJobObservation:
        try:
            job = self.client.read_namespaced_job(name=name, namespace=self.namespace)
        except Exception as exc:
            if getattr(exc, "status", None) == 404:
                return KubernetesJobObservation(KubernetesJobState.MISSING)
            raise

        status = _value(job, "status")
        conditions = _sequence(_value(status, "conditions"))

        for condition in conditions:
            if _value(condition, "status") != "True":
                continue
            condition_type = _value(condition, "type")
            reason = _value(condition, "reason") or _value(condition, "message")
            if condition_type == "Complete":
                return KubernetesJobObservation(KubernetesJobState.SUCCEEDED, reason)
            if condition_type == "Failed":
                return self._failed(reason, pod_selector)

        if _value(status, "failed"):
            return self._failed(_value(status, "reason"), pod_selector)

        if _value(status, "active"):
            return KubernetesJobObservation(KubernetesJobState.RUNNING)

        return KubernetesJobObservation(KubernetesJobState.PENDING)

    def _failed(
        self,
        reason: str | None,
        pod_selector: str | None,
    ) -> KubernetesJobObservation:
        job_reason = reason or "Kubernetes Job failed"
        pods = self._pods(pod_selector)
        disruption = _disruption_reason(pods) if pods is not None else None
        if disruption is None:
            return KubernetesJobObservation(KubernetesJobState.FAILED, job_reason)
        return KubernetesJobObservation(
            KubernetesJobState.FAILED,
            f"{job_reason}: {disruption}",
            disrupted=True,
        )

    def _pods(self, pod_selector: str | None) -> list[Any] | None:
        if self.pod_client is None or pod_selector is None:
            return None
        pod_list = self.pod_client.list_namespaced_pod(
            namespace=self.namespace,
            label_selector=pod_selector,
        )
        return list(_sequence(_value(pod_list, "items")))


def _disruption_reason(pods: Sequence[Any]) -> str | None:
    if not pods:
        # Pods of a failed Job are kept until the Job is deleted, so a failed
        # Job with no Pods lost its Pod to deletion, for example when the
        # node disappeared and the Pod was garbage collected.
        return "Pod was deleted before it finished"

    for pod in pods:
        status = _value(pod, "status")
        for condition in _sequence(_value(status, "conditions")):
            if (
                _value(condition, "type") == "DisruptionTarget"
                and _value(condition, "status") == "True"
            ):
                return _value(condition, "reason") or "DisruptionTarget"

        pod_reason = _value(status, "reason")
        if pod_reason in _DISRUPTED_POD_REASONS:
            return pod_reason

        container_statuses = _value(status, "container_statuses", "containerStatuses")
        for container_status in _sequence(container_statuses):
            terminated = _value(_value(container_status, "state"), "terminated")
            exit_code = _value(terminated, "exit_code", "exitCode")
            if exit_code == _WORKER_SIGTERM_EXIT_CODE:
                return "Worker exited after SIGTERM"

    return None


def build_in_cluster_pod_client() -> KubernetesPodReader:
    """Build the controller's read-only Pod client from its pod identity."""
    try:
        from kubernetes import client, config
    except ImportError as exc:  # pragma: no cover - exercised in deployed mode
        raise RuntimeError(
            "The kubernetes package is required for Kubernetes execution mode"
        ) from exc

    config.load_incluster_config()
    return client.CoreV1Api()


def _value(value: Any, *keys: str) -> Any:
    for key in keys:
        if isinstance(value, Mapping):
            item = value.get(key)
        else:
            item = getattr(value, key, None)
        if item is not None:
            return item
    return None


def _sequence(value: Any) -> Sequence[Any]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return value
    return ()
