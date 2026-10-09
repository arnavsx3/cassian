"""Read-only Kubernetes Job status adapter for reconciliation."""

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

    @property
    def confirmed_spot_interruption(self) -> bool:
        if self.reason is None:
            return False
        normalized_reason = self.reason.lower()
        return any(
            signal in normalized_reason
            for signal in ("spotinterruption", "preempt", "evict")
        )


class KubernetesJobReader(Protocol):
    def read_namespaced_job(self, *, name: str, namespace: str) -> Any: ...


class KubernetesJobInspector:
    """Converts Kubernetes client objects into a small reconciliation view."""

    def __init__(self, client: KubernetesJobReader, *, namespace: str) -> None:
        self.client = client
        self.namespace = namespace

    def inspect(self, *, name: str) -> KubernetesJobObservation:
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
                return KubernetesJobObservation(KubernetesJobState.FAILED, reason)

        if _value(status, "failed"):
            return KubernetesJobObservation(
                KubernetesJobState.FAILED,
                _value(status, "reason"),
            )
        if _value(status, "active"):
            return KubernetesJobObservation(KubernetesJobState.RUNNING)
        return KubernetesJobObservation(KubernetesJobState.PENDING)


def _value(value: Any, key: str) -> Any:
    if isinstance(value, Mapping):
        return value.get(key)
    return getattr(value, key, None)


def _sequence(value: Any) -> Sequence[Any]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return value
    return ()
