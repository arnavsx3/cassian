from dataclasses import dataclass

from cassian.infra.kubernetes_status import (
    KubernetesJobInspector,
    KubernetesJobState,
)


@dataclass
class Condition:
    type: str
    status: str
    reason: str | None = None


@dataclass
class Status:
    active: int | None = None
    failed: int | None = None
    conditions: list[Condition] | None = None


@dataclass
class Job:
    status: Status


class NotFound(Exception):
    status = 404


class StubClient:
    def __init__(self, result: Job | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, str]] = []

    def read_namespaced_job(self, *, name: str, namespace: str) -> Job:
        self.calls.append((name, namespace))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_inspector_reports_missing_job() -> None:
    client = StubClient(NotFound())

    observation = KubernetesJobInspector(client, namespace="cassian").inspect(
        name="cassian-worker-job-1"
    )

    assert observation.state == KubernetesJobState.MISSING
    assert client.calls == [("cassian-worker-job-1", "cassian")]


def test_inspector_reports_active_job() -> None:
    observation = KubernetesJobInspector(
        StubClient(Job(status=Status(active=1))), namespace="cassian"
    ).inspect(name="cassian-worker-job-1")

    assert observation.state == KubernetesJobState.RUNNING


def test_inspector_reports_failed_job_and_confirms_spot_interruption() -> None:
    observation = KubernetesJobInspector(
        StubClient(
            Job(
                status=Status(
                    conditions=[
                        Condition(
                            type="Failed",
                            status="True",
                            reason="SpotInterruption",
                        )
                    ]
                )
            )
        ),
        namespace="cassian",
    ).inspect(name="cassian-worker-job-1")

    assert observation.state == KubernetesJobState.FAILED
    assert observation.confirmed_spot_interruption is True


def test_inspector_keeps_workload_failure_separate_from_spot_interruption() -> None:
    observation = KubernetesJobInspector(
        StubClient(
            Job(
                status=Status(
                    conditions=[
                        Condition(
                            type="Failed",
                            status="True",
                            reason="Error",
                        )
                    ]
                )
            )
        ),
        namespace="cassian",
    ).inspect(name="cassian-worker-job-1")

    assert observation.state == KubernetesJobState.FAILED
    assert observation.confirmed_spot_interruption is False
