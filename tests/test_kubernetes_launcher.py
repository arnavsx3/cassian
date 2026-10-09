from dataclasses import dataclass

import pytest

from cassian.infra.kubernetes_launcher import KubernetesJobLauncher


@dataclass
class Metadata:
    name: str
    uid: str
    labels: dict[str, str]


@dataclass
class KubernetesJob:
    metadata: Metadata


class ConflictError(Exception):
    status = 409


class StubKubernetesClient:
    def __init__(self, *, existing: KubernetesJob | None = None) -> None:
        self.existing = existing
        self.create_calls: list[tuple[str, dict]] = []
        self.read_calls: list[tuple[str, str]] = []

    def create_namespaced_job(self, *, namespace: str, body: dict) -> KubernetesJob:
        self.create_calls.append((namespace, body))
        if self.existing is not None:
            raise ConflictError()
        metadata = body["metadata"]
        return KubernetesJob(
            metadata=Metadata(
                name=metadata["name"],
                uid="created-uid",
                labels=metadata["labels"],
            )
        )

    def read_namespaced_job(self, *, name: str, namespace: str) -> KubernetesJob:
        self.read_calls.append((name, namespace))
        assert self.existing is not None
        return self.existing


def manifest() -> dict:
    return {
        "metadata": {
            "name": "cassian-worker-job-abcd1234-2",
            "namespace": "cassian",
            "labels": {
                "app.kubernetes.io/name": "cassian",
                "cassian.io/job-id": "JOB-ABCD1234",
                "cassian.io/generation": "2",
                "cassian.io/placement": "spot",
                "cassian.io/owner": "cassian-control-plane",
            },
        }
    }


def test_launcher_creates_job_in_configured_namespace() -> None:
    client = StubKubernetesClient()

    result = KubernetesJobLauncher(client).launch(manifest=manifest())

    assert result.job_name == "cassian-worker-job-abcd1234-2"
    assert result.job_uid == "created-uid"
    assert result.external_id == "cassian-worker-job-abcd1234-2/created-uid"
    assert client.create_calls == [("cassian", manifest())]


def test_launcher_treats_matching_existing_job_as_idempotent_success() -> None:
    expected = manifest()["metadata"]
    client = StubKubernetesClient(
        existing=KubernetesJob(
            metadata=Metadata(
                name=expected["name"],
                uid="existing-uid",
                labels=expected["labels"],
            )
        )
    )

    result = KubernetesJobLauncher(client).launch(manifest=manifest())

    assert result.job_uid == "existing-uid"
    assert client.read_calls == [("cassian-worker-job-abcd1234-2", "cassian")]


def test_launcher_rejects_existing_job_with_different_cassian_identity() -> None:
    expected = manifest()["metadata"]
    labels = {**expected["labels"], "cassian.io/generation": "1"}
    client = StubKubernetesClient(
        existing=KubernetesJob(
            metadata=Metadata(
                name=expected["name"],
                uid="other-uid",
                labels=labels,
            )
        )
    )

    with pytest.raises(ValueError, match="different Cassian identity"):
        KubernetesJobLauncher(client).launch(manifest=manifest())
