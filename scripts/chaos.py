"""Kill a running job's workers at random moments, then check that no work was lost.

The chaos drill submits one checksum job with long chunks, so that a kill
almost always lands in the middle of a chunk. Each time a worker is running it
waits a random time, then either terminates the worker's Spot instance with no
warning or force-deletes the worker Pod (the same as kill -9). Workers on
On-Demand are only ever Pod-killed, because those nodes also run the API, the
controller and monitoring. After the last kill it waits for the job to finish
and checks the result against a checksum computed locally from record zero.

The report records, for every kill, how long the worker had been working on
the chunk in flight and how long the replacement took, and is written to
reports/drills/<date>-chaos.md and .json.

  uv run python scripts/chaos.py --faults 3 --seed 7
"""

from __future__ import annotations

import argparse
import itertools
import json
import random
import secrets
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import drill


@dataclass
class Fault:
    index: int
    method: str
    generation: int
    placement: str
    node: str
    injected_at: str
    seconds_after_submit: float
    in_flight_seconds: float | None = None
    chunk_seconds: float | None = None
    mid_chunk: bool | None = None
    replacement_requested_seconds: float | None = None
    replacement_running_seconds: float | None = None


@dataclass
class ChaosResult:
    job_id: str
    seed: int
    passed: bool
    checks: dict[str, bool]
    faults: list[Fault]
    total_records: int
    chunk_size: int
    generations: int
    placements: list[str]
    spot_interruptions: int
    max_spot_interruptions: int
    total_seconds: float | None
    chunks_repeated: int
    chunks_missing: int
    expected_checksum: int | None
    actual_checksum: int
    spot_runtime_seconds: float
    on_demand_runtime_seconds: float
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Decisions and measurements. Pure functions so they can be unit tested.
# ---------------------------------------------------------------------------


def choose_method(rng: random.Random, placement: str) -> str:
    """Pick how to kill a worker. On-Demand nodes are shared, so only their Pod dies."""
    if placement == "spot":
        return rng.choice(("node-termination", "pod-kill"))
    return "pod-kill"


def in_flight_seconds(
    fault_at: datetime, checkpoint_times: list[datetime], started_at: datetime | None
) -> float | None:
    """Seconds the worker had spent on the chunk in flight when it was killed.

    That is the time since its last checkpoint before the fault, or since the
    attempt started if it had not checkpointed yet.
    """
    earlier = [moment for moment in checkpoint_times if moment <= fault_at]
    since = max(earlier) if earlier else started_at
    if since is None:
        return None
    return round((fault_at - since).total_seconds(), 2)


def chunk_seconds(checkpoint_times: list[datetime]) -> float | None:
    """Median time between consecutive checkpoints of one generation."""
    ordered = sorted(checkpoint_times)
    gaps = [(b - a).total_seconds() for a, b in itertools.pairwise(ordered)]
    return round(statistics.median(gaps), 2) if gaps else None


def placement_rule_held(attempts: list[dict], faults: list[Fault], limit: int) -> bool:
    """Once the job has used its Spot interruptions, every later attempt is On-Demand."""
    spot_faults = 0
    for attempt in attempts:
        if spot_faults >= limit and attempt["placement"] != "on_demand":
            return False
        if any(f.generation == attempt["generation"] and f.placement == "spot" for f in faults):
            spot_faults += 1
    return True


def evaluate_chaos(
    *,
    job: dict,
    faults: list[Fault],
    requested_faults: int,
    seed: int,
    submitted_at: datetime,
    checkpoint_keys: list[str],
    checkpoint_times: dict[int, list[datetime]],
    expected_checksum: int | None,
) -> ChaosResult:
    attempts = job["attempts"]
    by_generation = drill.checkpoint_sequences(checkpoint_keys)
    repeated, missing = drill.repeated_and_missing_chunks(by_generation, job["checkpoint_count"])
    by_number = {attempt["generation"]: attempt for attempt in attempts}
    all_chunks = [gap for times in checkpoint_times.values() if (gap := chunk_seconds(times))]
    typical_chunk = round(statistics.median(all_chunks), 2) if all_chunks else None

    for fault in faults:
        fault_at = datetime.fromisoformat(fault.injected_at)
        attempt = by_number.get(fault.generation, {})
        times = checkpoint_times.get(fault.generation, [])
        fault.in_flight_seconds = in_flight_seconds(
            fault_at, times, drill.parse_time(attempt.get("started_at"))
        )
        fault.chunk_seconds = chunk_seconds(times) or typical_chunk
        if fault.in_flight_seconds is not None and fault.chunk_seconds:
            fault.mid_chunk = 0 < fault.in_flight_seconds < fault.chunk_seconds
        replacement = by_number.get(fault.generation + 1)
        if replacement:
            fault.replacement_requested_seconds = drill.seconds_between(
                fault_at, drill.parse_time(replacement.get("requested_at"))
            )
            fault.replacement_running_seconds = drill.seconds_between(
                fault_at, drill.parse_time(replacement.get("started_at"))
            )

    spot_faults = sum(1 for fault in faults if fault.placement == "spot")
    checks = {
        "completed": job["status"] == "COMPLETED",
        "all_records_processed": job["processed_records"] == job["total_records"],
        "no_chunk_missing": missing == 0,
        "checksum_matches": expected_checksum is None
        or job["result_checksum"] == expected_checksum,
        "every_fault_injected": len(faults) == requested_faults,
        "one_replacement_per_fault": len(attempts) == len(faults) + 1,
        "spot_interruptions_counted": job["spot_interruption_count"] == spot_faults,
        "on_demand_after_spot_limit": placement_rule_held(
            attempts, faults, job["max_spot_interruptions"]
        ),
    }
    finished_at = drill.parse_time(attempts[-1].get("ended_at")) if attempts else None
    now = finished_at or datetime.now(UTC)
    return ChaosResult(
        job_id=job["job_id"],
        seed=seed,
        passed=all(checks.values()),
        checks=checks,
        faults=faults,
        total_records=job["total_records"],
        chunk_size=job["chunk_size"],
        generations=len(attempts),
        placements=[attempt["placement"] for attempt in attempts],
        spot_interruptions=job["spot_interruption_count"],
        max_spot_interruptions=job["max_spot_interruptions"],
        total_seconds=drill.seconds_between(submitted_at, finished_at),
        chunks_repeated=repeated,
        chunks_missing=missing,
        expected_checksum=expected_checksum,
        actual_checksum=job["result_checksum"],
        spot_runtime_seconds=drill.attempt_runtime(attempts, "spot", now),
        on_demand_runtime_seconds=drill.attempt_runtime(attempts, "on_demand", now),
    )


def render_markdown(result: ChaosResult, context: dict) -> str:
    def show(value, unit=" s"):
        return "n/a" if value is None else f"{value}{unit}"

    mid = sum(1 for fault in result.faults if fault.mid_chunk)
    lines = [
        "# Drill: chaos",
        "",
        (
            f"Run at {context['run_at']} against `{context['cluster_context']}`, "
            f"source commit `{context['commit']}`, random seed `{result.seed}`."
        ),
        "",
        "| Measurement | Value |",
        "| --- | --- |",
        f"| Result | {'PASS' if result.passed else 'FAIL'} |",
        (
            f"| Job | `{result.job_id}`, {result.total_records:,} records in "
            f"{result.chunk_size:,}-record chunks |"
        ),
        f"| Workers killed | {len(result.faults)}, {mid} of them mid-chunk |",
        f"| Generations | {result.generations} ({' then '.join(result.placements)}) |",
        (
            f"| Spot interruptions counted | {result.spot_interruptions} "
            f"(limit {result.max_spot_interruptions}) |"
        ),
        f"| Total job time | {show(result.total_seconds)} |",
        f"| Chunks processed twice | {result.chunks_repeated} |",
        f"| Chunks missing | {result.chunks_missing} |",
        (
            f"| Final checksum | `{result.actual_checksum}` "
            f"(expected `{result.expected_checksum}`) |"
        ),
        (
            f"| Runtime on Spot / On-Demand | {result.spot_runtime_seconds} s / "
            f"{result.on_demand_runtime_seconds} s |"
        ),
        "",
        "## Kills",
        "",
        (
            "| # | Method | Generation | Placement | Seconds after submit | "
            "Work in flight | Typical chunk | Replacement running after |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
        *[
            (
                f"| {f.index} | {f.method} | {f.generation} | {f.placement} | "
                f"{f.seconds_after_submit} | {show(f.in_flight_seconds)} | "
                f"{show(f.chunk_seconds)} | {show(f.replacement_running_seconds)} |"
            )
            for f in result.faults
        ],
        "",
        (
            "Work in flight is the time the worker had spent on its current chunk "
            "since its last checkpoint. That chunk is redone by the replacement; "
            "checkpointed chunks are never redone unless counted above."
        ),
        "",
        "## Checks",
        "",
        *[f"- [{'x' if ok else ' '}] `{name}`" for name, ok in result.checks.items()],
    ]
    if result.notes:
        lines += ["", "## Notes", "", *[f"- {note}" for note in result.notes]]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Live run.
# ---------------------------------------------------------------------------


def checkpoint_created_times(s3, bucket: str, keys: list[str]) -> dict[int, list[datetime]]:
    times: dict[int, list[datetime]] = {}
    for key in keys:
        match = drill.CHECKPOINT_KEY.search(key)
        if not match:
            continue
        body = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        times.setdefault(int(match.group(1)), []).append(
            datetime.fromisoformat(body["created_at"])
        )
    return times


def kill(env: drill.Environment, method: str, pod: dict) -> str:
    node = pod["spec"]["nodeName"]
    if method == "node-termination":
        instance_id = env.kubectl(
            "get", "node", node, "-o", "jsonpath={.spec.providerID}", namespaced=False,
        ).rsplit("/", 1)[-1]
        env.aws("ec2", "terminate-instances", "--instance-ids", instance_id)
        return f"terminated instance `{instance_id}` ({node})"
    env.kubectl("delete", "pod", pod["metadata"]["name"], "--grace-period=0",
                "--force", "--wait=false")
    return f"force-deleted Pod `{pod['metadata']['name']}` on `{node}`"


def run_chaos(args: argparse.Namespace) -> ChaosResult:
    env = drill.Environment(args.environment)
    seed = args.seed if args.seed is not None else secrets.randbelow(10**6)
    rng = random.Random(seed)
    faults: list[Fault] = []
    notes: list[str] = []

    drill.log(f"Chaos drill, seed {seed}; waiting for a schedulable Spot node")
    drill.wait_for(lambda: drill.ready_spot_node(env), "a Ready Spot node", 15 * 60, 15)
    with drill.api_forward(env) as api:
        submitted_at = datetime.now(UTC)
        job_id = api.call("/jobs", {
            "total_records": args.chaos_records,
            "chunk_size": args.chaos_chunk_size,
            "chunk_delay_seconds": 0,
            "required_vcpus": 1,
            "required_memory_gib": 1,
            "execution_policy": "spot_preferred",
            "max_spot_interruptions": args.spot_limit,
        })["job_id"]
        drill.log(f"Submitted {job_id}")

        def current():
            return api.call(f"/jobs/{job_id}")

        for index in range(1, args.faults + 1):
            def running_worker():
                job = current()
                if job["status"] in {"COMPLETED", "FAILED", "ABANDONED"}:
                    return job, None
                pod = drill.worker_pod(env, job_id, job["worker_generation"])
                if pod and pod["status"].get("phase") == "Running" \
                        and not pod["metadata"].get("deletionTimestamp"):
                    return job, pod
                return None

            job, pod = drill.wait_for(running_worker, "a running worker", 20 * 60, 2)
            if pod is None:
                notes.append(f"The job finished before kill {index}.")
                break
            generation = job["worker_generation"]
            delay = rng.uniform(args.min_delay, args.max_delay)
            drill.log(f"Generation {generation} is running; killing it in {delay:.1f} s")
            time.sleep(delay)
            placement = next(a["placement"] for a in job["attempts"]
                             if a["generation"] == generation)
            method = choose_method(rng, placement)
            injected_at = datetime.now(UTC)
            action = kill(env, method, pod)
            job_after_kill = current()
            attempt = next(
                (a for a in job_after_kill["attempts"] if a["generation"] == generation),
                None,
            )
            ended_at = drill.parse_time(attempt.get("ended_at")) if attempt else None
            if ended_at is not None and ended_at <= injected_at:
                note = (
                    f"Dropped kill {index}: generation {generation} had ended at "
                    f"{ended_at.isoformat()} before the kill was injected."
                )
                notes.append(note)
                drill.log(note)
                break
            drill.log(f"Kill {index}: {method} on generation {generation} ({placement})")
            notes.append(f"Kill {index}: {action}.")
            faults.append(Fault(
                index=index, method=method, generation=generation, placement=placement,
                node=pod["spec"]["nodeName"], injected_at=injected_at.isoformat(),
                seconds_after_submit=round((injected_at - submitted_at).total_seconds(), 1),
            ))

            def replaced(killed=generation):
                job = current()
                done = job["status"] in {"COMPLETED", "FAILED", "ABANDONED"}
                return job if done or job["worker_generation"] > killed else None

            drill.wait_for(replaced, "the replacement", 15 * 60, 2)

        def finished():
            job = current()
            return job if job["status"] in {"COMPLETED", "FAILED", "ABANDONED"} else None

        final = drill.wait_for(finished, "the job to finish", args.timeout_minutes * 60, 10)

    drill.log("Job finished; reading checkpoints and computing the expected checksum")
    import boto3

    s3 = boto3.client("s3", region_name=env.region)
    keys = drill.checkpoint_keys(env, job_id)
    expected = None if args.skip_verify else \
        drill.WorkloadProcessor().full_checksum(args.chaos_records)
    result = evaluate_chaos(
        job=final, faults=faults, requested_faults=args.faults, seed=seed,
        submitted_at=submitted_at, checkpoint_keys=keys,
        checkpoint_times=checkpoint_created_times(s3, env.bucket, keys),
        expected_checksum=expected,
    )
    result.notes.extend(notes)
    context = {
        "run_at": submitted_at.strftime("%Y-%m-%d %H:%M UTC"),
        "cluster_context": env.context,
        "commit": drill.commit(),
    }
    args.report_dir.mkdir(parents=True, exist_ok=True)
    stem = args.report_dir / f"{submitted_at:%Y-%m-%d-%H%M}-chaos"
    stem.with_suffix(".json").write_text(
        json.dumps({**context, **asdict(result), "job": final}, indent=2, default=str) + "\n"
    )
    stem.with_suffix(".md").write_text(render_markdown(result, context))
    drill.log(f"{'PASS' if result.passed else 'FAIL'}: report written to {stem}.md")
    return result


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--faults", type=int, default=3, help="Workers to kill.")
    parser.add_argument("--seed", type=int, help="Random seed; recorded in the report.")
    parser.add_argument("--min-delay", type=float, default=1.0,
                        help="Shortest wait, once a worker runs, before killing it.")
    parser.add_argument("--max-delay", type=float, default=6.0,
                        help="Longest wait, once a worker runs, before killing it.")
    parser.add_argument("--spot-limit", type=int, default=2,
                        help="Spot interruptions the job allows before On-Demand.")
    parser.add_argument("--chaos-records", dest="chaos_records", type=int, default=400_000_000)
    parser.add_argument("--chaos-chunk-size", dest="chaos_chunk_size", type=int, default=20_000_000,
                        help="Long chunks make a random kill land mid-chunk.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    add_arguments(parser)
    parser.add_argument("--timeout-minutes", type=int, default=60)
    parser.add_argument("--skip-verify", action="store_true")
    parser.add_argument("--environment", type=Path,
                        default=drill.ROOT / ".cassian-local" / "environment.json")
    parser.add_argument("--report-dir", type=Path, default=drill.ROOT / "reports" / "drills")
    sys.exit(0 if run_chaos(parser.parse_args()).passed else 1)


if __name__ == "__main__":
    main()
