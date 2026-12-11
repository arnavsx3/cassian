import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import drill

FAULT = datetime(2026, 12, 12, 10, 0, 0, tzinfo=UTC)


def key(generation: int, sequence: int) -> str:
    return (
        f"cassian/checkpoints/jobs/JOB-1/generations/{generation}/"
        f"checkpoints/{sequence:08d}.json"
    )


def attempt(generation, placement, status, requested, started, ended):
    return {
        "generation": generation,
        "placement": placement,
        "status": status,
        "requested_at": requested,
        "started_at": started,
        "ended_at": ended,
    }


def interrupted_job(**overrides) -> dict:
    job = {
        "job_id": "JOB-1",
        "status": "COMPLETED",
        "total_records": 1_000,
        "processed_records": 1_000,
        "chunk_size": 100,
        "checkpoint_count": 10,
        "result_checksum": 42,
        "spot_interruption_count": 1,
        "recovery_count": 1,
        "attempts": [
            attempt(1, "spot", "interrupted", "2026-12-12T09:58:00+00:00",
                    "2026-12-12T09:58:10+00:00", "2026-12-12T10:00:02+00:00"),
            attempt(2, "on_demand", "succeeded", "2026-12-12T10:00:20+00:00",
                    "2026-12-12T10:00:45+00:00", "2026-12-12T10:02:00+00:00"),
        ],
    }
    job.update(overrides)
    return job


def test_checkpoint_keys_are_grouped_by_generation() -> None:
    keys = [key(1, 2), key(1, 1), key(2, 3), "cassian/checkpoints/other.json"]

    assert drill.checkpoint_sequences(keys) == {1: [1, 2], 2: [3]}


def test_a_chunk_written_by_two_generations_counts_as_repeated() -> None:
    repeated, missing = drill.repeated_and_missing_chunks({1: [1, 2, 3], 2: [3, 4]}, 4)

    assert (repeated, missing) == (1, 0)


def test_a_sequence_no_generation_wrote_counts_as_missing() -> None:
    repeated, missing = drill.repeated_and_missing_chunks({1: [1, 2], 2: [4]}, 4)

    assert (repeated, missing) == (0, 1)


def test_clean_spot_handover_passes_and_is_timed_from_the_fault() -> None:
    keys = [key(1, s) for s in range(1, 5)] + [key(2, s) for s in range(5, 11)]

    result = drill.evaluate(
        scenario="spot-drain",
        job=interrupted_job(),
        fault_injected_at=FAULT,
        submitted_at=datetime(2026, 12, 12, 9, 58, tzinfo=UTC),
        checkpoint_keys=keys,
        expected_checksum=42,
    )

    assert result.passed
    assert result.detect_seconds == 20.0
    assert result.replacement_running_seconds == 45.0
    assert result.total_seconds == 240.0
    assert result.chunks_repeated == 0
    assert result.placements == ["spot", "on_demand"]
    assert result.spot_runtime_seconds == 112.0


def test_wrong_checksum_or_spot_retry_fails_the_drill() -> None:
    job = interrupted_job()
    job["attempts"][1]["placement"] = "spot"
    keys = [key(1, s) for s in range(1, 5)] + [key(2, s) for s in range(5, 11)]

    result = drill.evaluate(
        scenario="pod-kill",
        job=job,
        fault_injected_at=FAULT,
        submitted_at=FAULT,
        checkpoint_keys=keys,
        expected_checksum=7,
    )

    assert not result.passed
    assert not result.checks["checksum_matches"]
    assert not result.checks["fell_back_to_on_demand"]


def test_controller_restart_must_not_replace_the_worker() -> None:
    job = interrupted_job(spot_interruption_count=0, recovery_count=0)
    job["attempts"] = job["attempts"][:1]
    job["attempts"][0]["status"] = "succeeded"

    result = drill.evaluate(
        scenario="controller-restart",
        job=job,
        fault_injected_at=FAULT,
        submitted_at=FAULT,
        checkpoint_keys=[key(1, s) for s in range(1, 11)],
        expected_checksum=42,
        before_fault={"status": "RUNNING", "recovery_count": 0},
    )

    assert result.passed
    assert result.detect_seconds is None
    assert "controller-restart" in drill.render_markdown(
        result, {"run_at": "now", "cluster_context": "ctx", "commit": "abc"}
    )


DIGEST = "sha256:" + "a" * 64


def deployment(image: str, generation: int = 2, observed: int = 2, updated: int = 1,
               available: int = 1, replicas: int = 1) -> dict:
    return {
        "metadata": {"generation": generation},
        "spec": {"replicas": 1, "template": {"spec": {"containers": [{"image": image}]}}},
        "status": {"observedGeneration": observed, "updatedReplicas": updated,
                   "availableReplicas": available, "replicas": replicas},
    }


def test_release_counts_as_rolled_out_once_every_deployment_runs_the_digest() -> None:
    image = f"registry/cassian-api@{DIGEST}"

    assert drill.release_rolled_out([deployment(image), deployment(image)], DIGEST)


def test_release_is_not_rolled_out_while_an_old_image_or_old_pod_remains() -> None:
    new = f"registry/cassian-api@{DIGEST}"
    old = "registry/cassian-api@sha256:" + "b" * 64

    assert not drill.release_rolled_out([deployment(new), deployment(old)], DIGEST)
    assert not drill.release_rolled_out([deployment(new, observed=1)], DIGEST)
    assert not drill.release_rolled_out([deployment(new, replicas=2, updated=1)], DIGEST)
    assert not drill.release_rolled_out([], DIGEST)


def test_metadata_mock_serves_only_the_spot_notice_at_the_trigger_time() -> None:
    manifest = drill.metadata_mock_manifest(datetime(2026, 12, 12, 10, 0, 20, tzinfo=UTC))

    deployment = manifest["items"][0]
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["image"] == drill.MOCK_IMAGE
    assert container["args"] == [
        "spot", "--action", "terminate", "--mock-trigger-time", "2026-12-12T10:00:20Z",
    ]
    assert deployment["spec"]["template"]["spec"]["nodeSelector"] == {
        "cassian.io/capacity": "on-demand",
    }


def test_spot_notice_passes_only_when_the_worker_stopped_on_sigterm() -> None:
    job = interrupted_job()
    job["attempts"][0]["failure_reason"] = drill.WORKER_SIGTERM_REASON
    keys = [key(1, n) for n in range(1, 6)] + [key(2, n) for n in range(6, 11)]

    def run(job):
        return drill.evaluate(
            scenario="spot-notice", job=job, fault_injected_at=FAULT,
            submitted_at=FAULT, checkpoint_keys=keys, expected_checksum=None,
        )

    assert run(job).checks["worker_stopped_on_sigterm"]
    job["attempts"][0]["failure_reason"] = "Pod disrupted: NodeShutdown"
    assert not run(job).passed
