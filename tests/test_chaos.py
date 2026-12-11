import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import chaos

START = datetime(2026, 12, 12, 10, 0, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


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
        "requested_at": at(requested).isoformat(),
        "started_at": at(started).isoformat(),
        "ended_at": at(ended).isoformat(),
    }


def fault(index, generation, placement, seconds, method="pod-kill"):
    return chaos.Fault(
        index=index, method=method, generation=generation, placement=placement,
        node="node", injected_at=at(seconds).isoformat(), seconds_after_submit=seconds,
    )


def chaos_job(**overrides) -> dict:
    job = {
        "job_id": "JOB-1",
        "status": "COMPLETED",
        "total_records": 20,
        "processed_records": 20,
        "chunk_size": 1,
        "checkpoint_count": 6,
        "result_checksum": 42,
        "spot_interruption_count": 2,
        "max_spot_interruptions": 2,
        "recovery_count": 3,
        "attempts": [
            attempt(1, "spot", "interrupted", 0, 2, 12),
            attempt(2, "spot", "interrupted", 20, 25, 34),
            attempt(3, "on_demand", "interrupted", 50, 52, 60),
            attempt(4, "on_demand", "succeeded", 70, 72, 80),
        ],
    }
    job.update(overrides)
    return job


# Checkpoints every 4 s from each attempt's start; the kills land 2 s into a chunk.
KEYS = [key(1, 1), key(1, 2), key(2, 3), key(2, 4), key(3, 5), key(4, 6)]
TIMES = {1: [at(6), at(10)], 2: [at(29), at(33)], 3: [at(56)], 4: [at(76)]}
FAULTS = [
    fault(1, 1, "spot", 12, "node-termination"),
    fault(2, 2, "spot", 35),
    fault(3, 3, "on_demand", 58),
]


def evaluate(job=None, faults=None, requested=3, expected=42):
    return chaos.evaluate_chaos(
        job=job or chaos_job(), faults=faults or [*FAULTS], requested_faults=requested,
        seed=7, submitted_at=START, checkpoint_keys=KEYS, checkpoint_times=TIMES,
        expected_checksum=expected,
    )


def test_on_demand_workers_are_only_ever_pod_killed() -> None:
    rng = random.Random(1)

    methods = {chaos.choose_method(rng, "spot") for _ in range(50)}

    assert methods == {"node-termination", "pod-kill"}
    assert {chaos.choose_method(rng, "on_demand") for _ in range(50)} == {"pod-kill"}


def test_work_in_flight_is_measured_from_the_last_checkpoint_or_the_start() -> None:
    assert chaos.in_flight_seconds(at(12), [at(6), at(10), at(14)], at(2)) == 2.0
    assert chaos.in_flight_seconds(at(5), [], at(2)) == 3.0
    assert chaos.chunk_seconds([at(10), at(6), at(14)]) == 4.0
    assert chaos.chunk_seconds([at(6)]) is None


def test_random_kills_with_a_clean_handover_pass_and_are_timed() -> None:
    result = evaluate()

    assert result.passed, result.checks
    first, _, third = result.faults
    assert first.in_flight_seconds == 2.0
    assert first.chunk_seconds == 4.0
    assert first.mid_chunk is True
    assert first.replacement_requested_seconds == 8.0
    assert first.replacement_running_seconds == 13.0
    # Generation 3 wrote one checkpoint, so the typical chunk comes from the others.
    assert third.chunk_seconds == 4.0
    assert result.placements == ["spot", "spot", "on_demand", "on_demand"]


def test_spot_after_the_interruption_limit_fails_the_drill() -> None:
    job = chaos_job()
    job["attempts"][2]["placement"] = "spot"

    result = evaluate(job=job)

    assert not result.checks["on_demand_after_spot_limit"]
    assert not result.passed


def test_a_missed_kill_a_lost_chunk_or_a_wrong_checksum_fails_the_drill() -> None:
    assert not evaluate(requested=4).checks["every_fault_injected"]
    assert not evaluate(job=chaos_job(checkpoint_count=7)).checks["no_chunk_missing"]
    assert not evaluate(expected=41).checks["checksum_matches"]
    assert not evaluate(job=chaos_job(spot_interruption_count=1)).passed
