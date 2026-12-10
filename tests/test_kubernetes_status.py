from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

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


@dataclass
class Terminated:
    exit_code: int


@dataclass
class Running:
    started_at: datetime


@dataclass
class ContainerState:
    terminated: Terminated | None = None
    running: Running | None = None


@dataclass
class ContainerStatus:
    state: ContainerState


@dataclass
class PodStatus:
    phase: str = "Failed"
    reason: str | None = None
    conditions: list[Condition] = field(default_factory=list)
    container_statuses: list[ContainerStatus] = field(default_factory=list)


@dataclass
class Pod:
    status: PodStatus


@dataclass
class PodList:
    items: list[Pod]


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


class StubPodClient:
    def __init__(self, pods: list[Pod]) -> None:
        self.pods = pods
        self.calls: list[tuple[str, str]] = []

    def list_namespaced_pod(self, *, namespace: str, label_selector: str) -> PodList:
        self.calls.append((namespace, label_selector))
        return PodList(items=self.pods)


def failed_job() -> Job:
    return Job(
        status=Status(
            failed=1,
            conditions=[
                Condition(type="Failed", status="True", reason="BackoffLimitExceeded")
            ],
        )
    )


def exited(code: int) -> list[ContainerStatus]:
    return [ContainerStatus(state=ContainerState(terminated=Terminated(code)))]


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


def test_inspector_without_pod_access_reports_failure_as_undisrupted() -> None:
    observation = KubernetesJobInspector(
        StubClient(failed_job()), namespace="cassian"
    ).inspect(name="cassian-worker-job-1", pod_selector="cassian.io/job-id=JOB-1")

    assert observation.state == KubernetesJobState.FAILED
    assert observation.reason == "BackoffLimitExceeded"
    assert observation.disrupted is False


@pytest.mark.parametrize(
    "pod,expected_reason",
    [
        (
            Pod(
                PodStatus(
                    conditions=[
                        Condition(
                            type="DisruptionTarget",
                            status="True",
                            reason="EvictionByEvictionAPI",
                        )
                    ],
                    container_statuses=exited(143),
                )
            ),
            "EvictionByEvictionAPI",
        ),
        (
            Pod(
                PodStatus(
                    conditions=[
                        Condition(
                            type="DisruptionTarget",
                            status="True",
                            reason="DeletionByPodGC",
                        )
                    ]
                )
            ),
            "DeletionByPodGC",
        ),
        (Pod(PodStatus(reason="NodeShutdown")), "NodeShutdown"),
        (Pod(PodStatus(container_statuses=exited(143))), "Worker exited after SIGTERM"),
    ],
)
def test_inspector_reports_pod_disruptions(pod: Pod, expected_reason: str) -> None:
    pods = StubPodClient([pod])

    observation = KubernetesJobInspector(
        StubClient(failed_job()), namespace="cassian", pod_client=pods
    ).inspect(
        name="cassian-worker-job-1",
        pod_selector="cassian.io/job-id=JOB-1,cassian.io/generation=1",
    )

    assert observation.state == KubernetesJobState.FAILED
    assert observation.disrupted is True
    assert observation.reason == f"BackoffLimitExceeded: {expected_reason}"
    assert pods.calls == [
        ("cassian", "cassian.io/job-id=JOB-1,cassian.io/generation=1")
    ]


def test_inspector_treats_a_failed_job_without_pods_as_disrupted() -> None:
    observation = KubernetesJobInspector(
        StubClient(failed_job()), namespace="cassian", pod_client=StubPodClient([])
    ).inspect(name="cassian-worker-job-1", pod_selector="cassian.io/job-id=JOB-1")

    assert observation.disrupted is True
    assert observation.reason == (
        "BackoffLimitExceeded: Pod was deleted before it finished"
    )


@pytest.mark.parametrize("exit_code", [1, 137])
def test_inspector_keeps_workload_failures_separate_from_disruptions(
    exit_code: int,
) -> None:
    observation = KubernetesJobInspector(
        StubClient(failed_job()),
        namespace="cassian",
        pod_client=StubPodClient([Pod(PodStatus(container_statuses=exited(exit_code)))]),
    ).inspect(name="cassian-worker-job-1", pod_selector="cassian.io/job-id=JOB-1")

    assert observation.state == KubernetesJobState.FAILED
    assert observation.reason == "BackoffLimitExceeded"
    assert observation.disrupted is False


def test_inspector_reads_camel_case_pod_mappings() -> None:
    pod = {
        "status": {
            "phase": "Failed",
            "containerStatuses": [{"state": {"terminated": {"exitCode": 143}}}],
        }
    }

    observation = KubernetesJobInspector(
        StubClient(failed_job()),
        namespace="cassian",
        pod_client=StubPodClient([pod]),  # type: ignore[list-item]
    ).inspect(name="cassian-worker-job-1", pod_selector="cassian.io/job-id=JOB-1")

    assert observation.disrupted is True


def test_active_job_with_an_unscheduled_pod_is_pending() -> None:
    observation = KubernetesJobInspector(
        StubClient(Job(status=Status(active=1))),
        namespace="cassian",
        pod_client=StubPodClient([Pod(PodStatus(phase="Pending"))]),
    ).inspect(name="cassian-worker-job-1", pod_selector="cassian.io/job-id=JOB-1")

    assert observation.state == KubernetesJobState.PENDING


def test_active_job_with_a_running_pod_reports_its_start_time() -> None:
    started_at = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    pod = Pod(
        PodStatus(
            phase="Running",
            container_statuses=[
                ContainerStatus(state=ContainerState(running=Running(started_at)))
            ],
        )
    )

    observation = KubernetesJobInspector(
        StubClient(Job(status=Status(active=1))),
        namespace="cassian",
        pod_client=StubPodClient([pod]),
    ).inspect(name="cassian-worker-job-1", pod_selector="cassian.io/job-id=JOB-1")

    assert observation.state == KubernetesJobState.RUNNING
    assert observation.running_since == started_at


def test_running_pod_start_time_is_parsed_from_mappings() -> None:
    pod = {
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {"state": {"running": {"startedAt": "2026-01-01T12:00:00Z"}}}
            ],
        }
    }

    observation = KubernetesJobInspector(
        StubClient(Job(status=Status(active=1))),
        namespace="cassian",
        pod_client=StubPodClient([pod]),  # type: ignore[list-item]
    ).inspect(name="cassian-worker-job-1", pod_selector="cassian.io/job-id=JOB-1")

    assert observation.running_since == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
