"""Run one Cassian failure drill on the live EKS demo and write its report.

Each drill submits a job, waits for its first worker to checkpoint on Spot,
injects one failure, waits for the job to finish, and measures what happened
from the job record and the S3 checkpoints. Reports are written to
reports/drills/<date>-<scenario>.json and .md.

Scenarios:
  node-termination    Terminate the Spot node's EC2 instance with no warning.
  spot-drain          kubectl drain of the Spot node running the worker.
  pod-kill            Force-delete the worker Pod with no grace period.
  controller-restart  Restart the controller while the job runs.
  spot-notice         Serve a fake two-minute Spot interruption notice through
                      amazon-ec2-metadata-mock; the Node Termination Handler
                      must drain the node so the worker stops on SIGTERM.
  chaos               Kill workers at random moments (see scripts/chaos.py).

Run from the repository root with an AWS login and the exported environment:
  uv run python scripts/drill.py spot-drain
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from cassian.workloads.processor import WorkloadProcessor

SCENARIOS = ("node-termination", "spot-drain", "pod-kill", "controller-restart", "spot-notice")
INTERRUPTING_SCENARIOS = {"node-termination", "spot-drain", "pod-kill", "spot-notice"}
ALL_SCENARIOS = (*SCENARIOS, "chaos")
WORKER_SIGTERM_REASON = "Worker received SIGTERM before Kubernetes eviction"

# The spot-notice drill points the Node Termination Handler at a metadata mock.
HANDLER_RELEASE = "aws-node-termination-handler"
HANDLER_CHART = "oci://public.ecr.aws/aws-ec2/helm/aws-node-termination-handler"
MOCK_NAME = "ec2-metadata-mock"
MOCK_NAMESPACE = "kube-system"
MOCK_IMAGE = "public.ecr.aws/aws-ec2/amazon-ec2-metadata-mock:v1.13.0"
MOCK_PORT = 1338
API_SERVICE = "svc/cassian-cassian-api"
API_DEPLOYMENT = "deploy/cassian-cassian-api"
CONTROLLER_DEPLOYMENT = "deploy/cassian-cassian-controller"
CHECKPOINT_KEY = re.compile(r"generations/(\d+)/checkpoints/(\d+)\.json$")


# ---------------------------------------------------------------------------
# Measurements. These are pure functions so they can be unit tested.
# ---------------------------------------------------------------------------


@dataclass
class DrillResult:
    scenario: str
    job_id: str
    passed: bool
    checks: dict[str, bool]
    fault_injected_at: str
    total_records: int
    chunk_size: int
    generations: int
    spot_interruptions: int
    recoveries: int
    final_status: str
    detect_seconds: float | None
    replacement_running_seconds: float | None
    total_seconds: float | None
    chunks_repeated: int
    chunks_missing: int
    expected_checksum: int | None
    actual_checksum: int
    spot_runtime_seconds: float
    on_demand_runtime_seconds: float
    placements: list[str]
    notes: list[str] = field(default_factory=list)


def parse_time(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value)


def seconds_between(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return round((end - start).total_seconds(), 1)


def checkpoint_sequences(keys: list[str]) -> dict[int, list[int]]:
    """Group checkpoint sequence numbers by generation from S3 object keys."""
    by_generation: dict[int, list[int]] = {}
    for key in keys:
        match = CHECKPOINT_KEY.search(key)
        if match:
            generation, sequence = int(match.group(1)), int(match.group(2))
            by_generation.setdefault(generation, []).append(sequence)
    return {generation: sorted(seqs) for generation, seqs in by_generation.items()}


def repeated_and_missing_chunks(
    by_generation: dict[int, list[int]], final_sequence: int
) -> tuple[int, int]:
    """Count chunks written by more than one generation, and chunks never written.

    Each chunk's checkpoint has the next sequence number, and a replacement
    continues from the last sequence the job record accepted. A chunk that an
    old generation wrote to S3 just before it stopped, without recording it,
    is processed again by the next generation under the same sequence.
    """
    seen: dict[int, int] = {}
    for sequences in by_generation.values():
        for sequence in sequences:
            seen[sequence] = seen.get(sequence, 0) + 1
    repeated = sum(count - 1 for count in seen.values())
    missing = sum(1 for sequence in range(1, final_sequence + 1) if sequence not in seen)
    return repeated, missing


def attempt_runtime(attempts: list[dict], placement: str, now: datetime) -> float:
    total = 0.0
    for attempt in attempts:
        if attempt["placement"] != placement or attempt.get("started_at") is None:
            continue
        ended = parse_time(attempt.get("ended_at")) or now
        total += (ended - parse_time(attempt["started_at"])).total_seconds()
    return round(total, 1)


def evaluate(
    *,
    scenario: str,
    job: dict,
    fault_injected_at: datetime,
    submitted_at: datetime,
    checkpoint_keys: list[str],
    expected_checksum: int | None,
    before_fault: dict | None = None,
    output_verified: bool | None = None,
) -> DrillResult:
    attempts = job["attempts"]
    by_generation = checkpoint_sequences(checkpoint_keys)
    repeated, missing = repeated_and_missing_chunks(by_generation, job["checkpoint_count"])
    replacement = attempts[1] if len(attempts) > 1 else None
    finished_at = parse_time(attempts[-1].get("ended_at")) if attempts else None

    checks = {
        "completed": job["status"] == "COMPLETED",
        "all_records_processed": job["processed_records"] == job["total_records"],
        "no_chunk_missing": missing == 0,
        "checksum_matches": expected_checksum is None
        or job["result_checksum"] == expected_checksum,
    }
    if output_verified is not None:
        checks["output_matches_one_pass"] = output_verified
    if scenario in INTERRUPTING_SCENARIOS:
        checks["replaced_once"] = len(attempts) == 2
        checks["spot_interruption_counted"] = job["spot_interruption_count"] == 1
        checks["fell_back_to_on_demand"] = (
            replacement is not None and replacement["placement"] == "on_demand"
        )
        checks["resumed_from_checkpoint"] = (
            2 in by_generation and by_generation[2][0] > 1
        )
        if scenario == "spot-notice":
            checks["worker_stopped_on_sigterm"] = (
                attempts[0].get("failure_reason") == WORKER_SIGTERM_REASON
            )
    else:
        checks["no_replacement"] = len(attempts) == 1
        checks["no_recovery_counted"] = job["recovery_count"] == 0
        if before_fault is not None:
            checks["status_unchanged_by_restart"] = (
                before_fault["status"] in {"RUNNING", "COMPLETED"}
                and before_fault["recovery_count"] == 0
            )

    now = finished_at or datetime.now(UTC)
    return DrillResult(
        scenario=scenario,
        job_id=job["job_id"],
        passed=all(checks.values()),
        checks=checks,
        fault_injected_at=fault_injected_at.isoformat(),
        total_records=job["total_records"],
        chunk_size=job["chunk_size"],
        generations=len(attempts),
        spot_interruptions=job["spot_interruption_count"],
        recoveries=job["recovery_count"],
        final_status=job["status"],
        detect_seconds=seconds_between(
            fault_injected_at, parse_time(replacement["requested_at"]) if replacement else None
        ),
        replacement_running_seconds=seconds_between(
            fault_injected_at,
            parse_time(replacement.get("started_at")) if replacement else None,
        ),
        total_seconds=seconds_between(submitted_at, finished_at),
        chunks_repeated=repeated,
        chunks_missing=missing,
        expected_checksum=expected_checksum,
        actual_checksum=job["result_checksum"],
        spot_runtime_seconds=attempt_runtime(attempts, "spot", now),
        on_demand_runtime_seconds=attempt_runtime(attempts, "on_demand", now),
        placements=[attempt["placement"] for attempt in attempts],
    )


def render_markdown(result: DrillResult, context: dict) -> str:
    def show(value: float | None, unit: str = " s") -> str:
        return "n/a" if value is None else f"{value}{unit}"

    rows = [
        ("Result", "PASS" if result.passed else "FAIL"),
        ("Job", (
            f"`{result.job_id}`, {result.total_records:,} records in "
            f"{result.chunk_size:,}-record chunks"
        )),
        ("Fault injected", result.fault_injected_at),
        ("Generations", f"{result.generations} ({' then '.join(result.placements)})"),
        ("Time to detect (fault to replacement requested)", show(result.detect_seconds)),
        ("Time to replacement running", show(result.replacement_running_seconds)),
        ("Total job time", show(result.total_seconds)),
        ("Chunks processed twice", str(result.chunks_repeated)),
        ("Chunks missing", str(result.chunks_missing)),
        ("Spot interruptions counted", str(result.spot_interruptions)),
        ("Final checksum", (
            f"`{result.actual_checksum}` (expected `{result.expected_checksum}`)"
        )),
        ("Runtime on Spot / On-Demand", (
            f"{result.spot_runtime_seconds} s / {result.on_demand_runtime_seconds} s"
        )),
    ]
    lines = [
        f"# Drill: {result.scenario}",
        "",
        (
            f"Run at {context['run_at']} against `{context['cluster_context']}`, "
            f"source commit `{context['commit']}`."
        ),
        "",
        "| Measurement | Value |",
        "| --- | --- |",
        *[f"| {name} | {value} |" for name, value in rows],
        "",
        "## Checks",
        "",
        *[f"- [{'x' if ok else ' '}] `{name}`" for name, ok in result.checks.items()],
    ]
    if result.notes:
        lines += ["", "## Notes", "", *[f"- {note}" for note in result.notes]]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Live environment access.
# ---------------------------------------------------------------------------


def run(*args: str, capture: bool = True, check: bool = True,
        input_text: str | None = None) -> str:
    result = subprocess.run(args, check=check, capture_output=capture, text=True,
                            input=input_text)
    return result.stdout.strip() if capture else ""


class Environment:
    def __init__(self, path: Path) -> None:
        data = json.loads(path.read_text())
        self.context = data["cluster_context"]
        self.namespace = data["namespace"]
        self.region = data["region"]
        self.bucket = data["checkpoint_bucket"]
        self.prefix = data["checkpoint_prefix"]

    def kubectl(self, *args: str, capture: bool = True, namespaced: bool = True) -> str:
        scope = ["-n", self.namespace] if namespaced else []
        return run("kubectl", "--context", self.context, *scope, *args, capture=capture)

    def aws(self, *args: str) -> str:
        return run("aws", "--region", self.region, *args, "--output", "json")


class ApiForward:
    """A kubectl port forward to the API that restarts itself if it drops."""

    def __init__(self, env: Environment) -> None:
        self.env = env
        self.process: subprocess.Popen | None = None
        self.url = ""

    def start(self) -> None:
        self.stop()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.process = subprocess.Popen(
            ["kubectl", "--context", self.env.context, "-n", self.env.namespace,
             "port-forward", API_SERVICE, f"{port}:8000"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.url = f"http://127.0.0.1:{port}"
        wait_for(lambda: http_json(f"{self.url}/health", quiet=True), "API port forward", 60, 2)

    def stop(self) -> None:
        if self.process is not None:
            self.process.terminate()
            self.process.wait(timeout=10)
            self.process = None

    def call(self, path: str, payload: dict | None = None) -> dict:
        for attempt in range(1, 6):
            result = http_json(f"{self.url}{path}", payload, quiet=True)
            if result is not None:
                return result
            log(f"API call to {path} failed; restarting the port forward ({attempt}/5)")
            time.sleep(3)
            self.start()
        raise RuntimeError(f"API call to {path} kept failing")


@contextlib.contextmanager
def api_forward(env: Environment) -> Iterator[ApiForward]:
    forward = ApiForward(env)
    forward.start()
    try:
        yield forward
    finally:
        forward.stop()


def http_json(url: str, payload: dict | None = None, quiet: bool = False) -> dict | None:
    request = urllib.request.Request(
        url,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"content-type": "application/json"},
        method="GET" if payload is None else "POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
        if quiet:
            return None
        raise


def wait_for(condition, description: str, timeout_seconds: float, interval: float = 5):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(interval)
    raise TimeoutError(f"Timed out after {timeout_seconds:.0f} s waiting for {description}")


def log(message: str) -> None:
    print(f"[{datetime.now(UTC).strftime('%H:%M:%S')}] {message}", flush=True)


def worker_pod(env: Environment, job_id: str, generation: int) -> dict | None:
    pods = json.loads(env.kubectl(
        "get", "pods", "-o", "json",
        "-l", f"cassian.io/job-id={job_id},cassian.io/generation={generation}",
    ))["items"]
    return pods[0] if pods else None


def ready_spot_node(env: Environment) -> bool:
    nodes = json.loads(env.kubectl(
        "get", "nodes", "-o", "json", "-l", "cassian.io/capacity=spot", namespaced=False,
    ))["items"]
    return any(
        not node["spec"].get("unschedulable")
        and any(c["type"] == "Ready" and c["status"] == "True"
                for c in node["status"]["conditions"])
        for node in nodes
    )


def checkpoint_keys(env: Environment, job_id: str) -> list[str]:
    output = env.aws(
        "s3api", "list-objects-v2", "--bucket", env.bucket,
        "--prefix", f"{env.prefix}/jobs/{job_id}/generations/",
        "--query", "Contents[].Key",
    )
    return json.loads(output) or []


def release_rolled_out(deployments: list[dict], digest: str) -> bool:
    """True when every Deployment runs the image `digest` and has finished rolling out."""
    if not deployments:
        return False
    for deployment in deployments:
        spec, status = deployment["spec"], deployment.get("status", {})
        images = [c["image"] for c in spec["template"]["spec"]["containers"]]
        replicas = spec.get("replicas", 1)
        if not all(image.endswith(f"@{digest}") for image in images):
            return False
        if status.get("observedGeneration", 0) < deployment["metadata"]["generation"]:
            return False
        if not (status.get("updatedReplicas", 0) == status.get("availableReplicas", 0)
                == status.get("replicas", 0) == replicas):
            return False
    return True


def wait_for_release(env: Environment, digest: str) -> None:
    def rolled_out():
        deployments = [
            json.loads(env.kubectl("get", name, "-o", "json"))
            for name in (API_DEPLOYMENT, CONTROLLER_DEPLOYMENT)
        ]
        return release_rolled_out(deployments, digest)

    log(f"Waiting for Argo CD to roll out image {digest[:19]}")
    wait_for(rolled_out, "the release to roll out", 15 * 60, interval=15)


def metadata_mock_manifest(trigger_at: datetime) -> dict:
    """A Deployment and Service for amazon-ec2-metadata-mock.

    The mock serves every metadata path the handler reads, and the Spot
    interruption notice from `trigger_at`; before then that path returns 404,
    as on a real instance. It also serves a scheduled event and an Auto Scaling
    "Terminated" state, so the drill turns off the handler's draining for those.
    """
    labels = {"app.kubernetes.io/name": MOCK_NAME}
    trigger = trigger_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"apiVersion": "v1", "kind": "List", "items": [
        {
            "apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": MOCK_NAME, "namespace": MOCK_NAMESPACE, "labels": labels},
            "spec": {
                "replicas": 1,
                "strategy": {"type": "Recreate"},
                "selector": {"matchLabels": labels},
                "template": {
                    "metadata": {"labels": labels},
                    "spec": {
                        "nodeSelector": {"cassian.io/capacity": "on-demand"},
                        "containers": [{
                            "name": "mock",
                            "image": MOCK_IMAGE,
                            "args": ["--mock-trigger-time", trigger],
                            "ports": [{"containerPort": MOCK_PORT}],
                            "readinessProbe": {"tcpSocket": {"port": MOCK_PORT}},
                            "resources": {"requests": {"cpu": "10m", "memory": "32Mi"}},
                        }],
                    },
                },
            },
        },
        {
            "apiVersion": "v1", "kind": "Service",
            "metadata": {"name": MOCK_NAME, "namespace": MOCK_NAMESPACE, "labels": labels},
            "spec": {"selector": labels, "ports": [{"port": MOCK_PORT, "targetPort": MOCK_PORT}]},
        },
    ]}


def apply_metadata_mock(env: Environment, trigger_at: datetime) -> None:
    # Server-side apply: client-side validation downloads the cluster's whole
    # OpenAPI document, which timed out on a slow link.
    run("kubectl", "--context", env.context, "apply", "--server-side",
        "--field-manager=cassian-drill", "-f", "-",
        input_text=json.dumps(metadata_mock_manifest(trigger_at)))
    env.kubectl("-n", MOCK_NAMESPACE, "rollout", "status", f"deployment/{MOCK_NAME}",
                "--timeout=180s", capture=False, namespaced=False)


def point_handler_at(env: Environment, metadata_url: str) -> None:
    """Point the Node Termination Handler at `metadata_url` ("" is the real IMDS).

    Scheduled-event draining is off while the handler reads the mock, whose
    scheduled event would otherwise drain the node before the Spot notice.
    """
    releases = json.loads(run("helm", "--kube-context", env.context, "-n", MOCK_NAMESPACE,
                              "list", "-o", "json", "--filter", f"^{HANDLER_RELEASE}$"))
    if not releases:
        raise RuntimeError("Install the handler first: deploy/bootstrap-cluster.py "
                           "node-termination-handler")
    version = releases[0]["chart"].rsplit("-", 1)[-1]
    run("helm", "upgrade", HANDLER_RELEASE, HANDLER_CHART, "--version", version,
        "--kube-context", env.context, "-n", MOCK_NAMESPACE, "--reuse-values",
        "--set", f"instanceMetadataURL={metadata_url}",
        "--set", f"enableScheduledEventDraining={'false' if metadata_url else 'true'}",
        "--wait", "--timeout", "5m")


def prepare_spot_notice(env: Environment, notes: list[str]) -> None:
    """Start the mock with no notice yet and point the handler at it."""
    apply_metadata_mock(env, datetime(2099, 1, 1, tzinfo=UTC))
    address = env.kubectl("-n", MOCK_NAMESPACE, "get", "service", MOCK_NAME, "-o",
                          "jsonpath={.spec.clusterIP}", namespaced=False)
    point_handler_at(env, f"http://{address}:{MOCK_PORT}")
    notes.append(
        f"The Node Termination Handler read instance metadata from `{MOCK_IMAGE}` "
        "instead of the real IMDS during this drill, and was pointed back afterwards."
    )


def restore_spot_notice(env: Environment) -> None:
    point_handler_at(env, "")
    env.kubectl("uncordon", "-l", "cassian.io/capacity=spot", capture=False, namespaced=False)
    env.kubectl("-n", MOCK_NAMESPACE, "delete", "deployment,service", MOCK_NAME,
                "--ignore-not-found", capture=False, namespaced=False)


def node_unschedulable(env: Environment, node: str) -> bool:
    return env.kubectl("get", "node", node, "-o", "jsonpath={.spec.unschedulable}",
                       namespaced=False) == "true"


def inject(env: Environment, scenario: str, job_id: str, notes: list[str]) -> dict:
    """Cause the scenario's failure and return what is needed to clean up."""
    pod = worker_pod(env, job_id, 1)
    node = pod["spec"]["nodeName"]
    if scenario == "spot-notice":
        # Restart the mock with the notice due shortly, then wait for it to appear.
        trigger_at = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=20)
        apply_metadata_mock(env, trigger_at)
        time.sleep(max(0.0, (trigger_at - datetime.now(UTC)).total_seconds()))
        cordoned = wait_for(lambda: node_unschedulable(env, node) and datetime.now(UTC),
                            "the handler to cordon the node", 180, 1)
        notes.append(
            f"Spot interruption notice served at {trigger_at:%H:%M:%S} UTC; the Node "
            f"Termination Handler cordoned `{node}` "
            f"{(cordoned - trigger_at).total_seconds():.1f} s later and drained it."
        )
        return {"uncordon": node, "fault_at": trigger_at}
    if scenario == "node-termination":
        instance_id = env.kubectl(
            "get", "node", node, "-o", "jsonpath={.spec.providerID}", namespaced=False,
        ).rsplit("/", 1)[-1]
        env.aws("ec2", "terminate-instances", "--instance-ids", instance_id)
        notes.append(f"Terminated Spot instance `{instance_id}` ({node}) with no warning.")
        return {}
    if scenario == "spot-drain":
        env.kubectl("drain", node, "--ignore-daemonsets", "--delete-emptydir-data",
                    "--timeout=5m", capture=False, namespaced=False)
        notes.append(f"Drained Spot node `{node}`.")
        return {"uncordon": node}
    if scenario == "pod-kill":
        env.kubectl("delete", "pod", pod["metadata"]["name"], "--grace-period=0",
                    "--force", "--wait=false")
        notes.append(f"Force-deleted Pod `{pod['metadata']['name']}` on `{node}`.")
        return {}
    env.kubectl("rollout", "restart", CONTROLLER_DEPLOYMENT, capture=False)
    env.kubectl("rollout", "status", CONTROLLER_DEPLOYMENT, "--timeout=5m", capture=False)
    notes.append("Restarted the controller Deployment and waited for the rollout.")
    return {}


def commit() -> str:
    return run("git", "-C", str(ROOT), "rev-parse", "--short", "HEAD")


def run_drill(args: argparse.Namespace) -> DrillResult:
    env = Environment(args.environment)
    notes: list[str] = []
    cleanup: dict = {}

    log("Waiting for a schedulable Spot node")
    wait_for(lambda: ready_spot_node(env), "a Ready Spot node", 15 * 60, interval=15)

    spot_notice = args.scenario == "spot-notice"
    try:
        if spot_notice:
            log("Pointing the Node Termination Handler at the metadata mock")
            prepare_spot_notice(env, notes)
        with api_forward(env) as api:
            submitted_at = datetime.now(UTC)
            job = api.call("/jobs", {
                "workload": args.workload,
                "dataset": args.dataset,
                "total_records": args.records,
                "chunk_size": args.chunk_size,
                "chunk_delay_seconds": args.chunk_delay,
                "required_vcpus": 1,
                "required_memory_gib": 1,
                "execution_policy": "spot_preferred",
                "max_spot_interruptions": 1,
            })
            job_id = job["job_id"]
            log(f"Submitted {job_id}; waiting for {args.warmup_checkpoints} checkpoints on Spot")

            def warmed_up():
                current = api.call(f"/jobs/{job_id}")
                return current if current["checkpoint_count"] >= args.warmup_checkpoints else None

            wait_for(warmed_up, "the first checkpoints", 20 * 60)
            before_fault = api.call(f"/jobs/{job_id}")
            fault_injected_at = datetime.now(UTC)
            log(f"Injecting {args.scenario}")
            try:
                cleanup = inject(env, args.scenario, job_id, notes)
                fault_injected_at = cleanup.get("fault_at", fault_injected_at)
                if args.scenario == "controller-restart":
                    before_fault = api.call(f"/jobs/{job_id}")

                def finished():
                    current = api.call(f"/jobs/{job_id}")
                    done = current["status"] in {"COMPLETED", "FAILED", "ABANDONED"}
                    return current if done else None

                final = wait_for(finished, "the job to finish", args.timeout_minutes * 60, 10)
            finally:
                if "uncordon" in cleanup:
                    env.kubectl("uncordon", cleanup["uncordon"], capture=False, namespaced=False)

    finally:
        if spot_notice:
            log("Pointing the Node Termination Handler back at the real IMDS")
            restore_spot_notice(env)

    log("Job finished; verifying the result and reading checkpoints")
    expected = None
    output_verified = None
    if args.workload == "trip_aggregation":
        import boto3
        from verify import verify

        s3 = boto3.client("s3", region_name=env.region)
        output_verified = verify(s3, env.bucket, job_id)["matches"]
    elif not args.skip_verify:
        expected = WorkloadProcessor().full_checksum(args.records)
    result = evaluate(
        output_verified=output_verified,
        scenario=args.scenario,
        job=final,
        fault_injected_at=fault_injected_at,
        submitted_at=submitted_at,
        checkpoint_keys=checkpoint_keys(env, job_id),
        expected_checksum=expected,
        before_fault=before_fault if args.scenario == "controller-restart" else None,
    )
    result.notes.extend(notes)
    if args.skip_verify:
        result.notes.append("Checksum verification was skipped.")

    context = {
        "run_at": submitted_at.strftime("%Y-%m-%d %H:%M UTC"),
        "cluster_context": env.context,
        "commit": commit(),
    }
    args.report_dir.mkdir(parents=True, exist_ok=True)
    stem = args.report_dir / f"{submitted_at:%Y-%m-%d-%H%M}-{args.scenario}"
    stem.with_suffix(".json").write_text(
        json.dumps({**context, **asdict(result), "job": final}, indent=2) + "\n"
    )
    stem.with_suffix(".md").write_text(render_markdown(result, context))
    log(f"{'PASS' if result.passed else 'FAIL'}: report written to {stem}.md")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", choices=[*ALL_SCENARIOS, "all"])
    parser.add_argument("--workload", choices=["checksum", "trip_aggregation"],
                        default="checksum")
    parser.add_argument("--dataset", help="Input dataset for trip_aggregation.")
    parser.add_argument("--chunk-delay", type=float, default=None,
                        help="Seconds to pause between chunks, to lengthen a short job.")
    parser.add_argument("--records", type=int, default=50_000_000)
    parser.add_argument("--chunk-size", type=int, default=100_000)
    parser.add_argument("--warmup-checkpoints", type=int, default=5)
    parser.add_argument("--timeout-minutes", type=int, default=60)
    parser.add_argument("--skip-verify", action="store_true",
                        help="Skip recomputing the expected checksum locally.")
    parser.add_argument("--environment", type=Path,
                        default=ROOT / ".cassian-local" / "environment.json")
    parser.add_argument("--report-dir", type=Path, default=ROOT / "reports" / "drills")
    parser.add_argument("--release-digest",
                        help="API image digest to wait for before the first drill, "
                             "so the drills run against a release that was just published.")
    import chaos

    chaos.add_arguments(parser)
    args = parser.parse_args()
    if args.release_digest:
        wait_for_release(Environment(args.environment), args.release_digest)

    scenarios = ALL_SCENARIOS if args.scenario == "all" else (args.scenario,)
    results = []
    for scenario in scenarios:
        args.scenario = scenario
        results.append(chaos.run_chaos(args) if scenario == "chaos" else run_drill(args))
    sys.exit(0 if all(result.passed for result in results) else 1)


if __name__ == "__main__":
    main()
