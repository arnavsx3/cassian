from cassian.core.config import Settings
from cassian.domain.models import ExecutionPlacement, JobView
from cassian.infra.kubernetes_jobs import (
    KubernetesJobManifestBuilder,
    kubernetes_job_name,
)


def build_settings() -> Settings:
    return Settings(
        aws_region="ap-south-1",
        dynamodb_job_table="cassian-jobs",
        s3_checkpoint_bucket="cassian-checkpoints",
        s3_checkpoint_prefix="jobs",
        kubernetes_namespace="cassian-workers",
        kubernetes_worker_image="123456789012.dkr.ecr.ap-south-1.amazonaws.com/cassian-worker@sha256:abc",
        kubernetes_worker_service_account="cassian-worker",
        kubernetes_spot_node_selector={"cassian.io/capacity": "spot"},
        kubernetes_spot_tolerations=[
            {
                "key": "cassian.io/spot",
                "operator": "Equal",
                "value": "true",
                "effect": "NoSchedule",
            }
        ],
        kubernetes_on_demand_node_selector={"cassian.io/capacity": "on-demand"},
    )


def build_job() -> JobView:
    return JobView.new(
        total_records=100_000,
        chunk_size=10_000,
        required_vcpus=3,
        required_memory_gib=5.5,
    ).model_copy(update={"job_id": "JOB-ABCD1234"})


def environment(manifest: dict) -> dict[str, str]:
    values = manifest["spec"]["template"]["spec"]["containers"][0]["env"]
    return {item["name"]: item["value"] for item in values}


def test_spot_manifest_targets_spot_capacity() -> None:
    manifest = KubernetesJobManifestBuilder(build_settings()).build(
        job=build_job(), generation=2, placement=ExecutionPlacement.SPOT
    )

    pod_spec = manifest["spec"]["template"]["spec"]
    assert pod_spec["nodeSelector"] == {"cassian.io/capacity": "spot"}
    assert pod_spec["tolerations"] == [
        {
            "key": "cassian.io/spot",
            "operator": "Equal",
            "value": "true",
            "effect": "NoSchedule",
        }
    ]
    assert manifest["metadata"]["labels"]["cassian.io/placement"] == "spot"


def test_on_demand_manifest_targets_on_demand_capacity_without_spot_toleration() -> None:
    manifest = KubernetesJobManifestBuilder(build_settings()).build(
        job=build_job(), generation=3, placement=ExecutionPlacement.ON_DEMAND
    )

    pod_spec = manifest["spec"]["template"]["spec"]
    assert pod_spec["nodeSelector"] == {"cassian.io/capacity": "on-demand"}
    assert "tolerations" not in pod_spec
    assert manifest["metadata"]["labels"]["cassian.io/placement"] == "on_demand"


def test_job_name_is_deterministic_dns_safe_and_generation_scoped() -> None:
    first = kubernetes_job_name(job_id="JOB-ABCD1234", generation=7)

    assert first == "cassian-worker-job-abcd1234-7"
    assert first == kubernetes_job_name(job_id="JOB-ABCD1234", generation=7)
    assert first != kubernetes_job_name(job_id="JOB-ABCD1234", generation=8)
    assert len(kubernetes_job_name(job_id="JOB-" + "X" * 100, generation=1)) <= 63


def test_manifest_passes_job_and_generation_environment() -> None:
    manifest = KubernetesJobManifestBuilder(build_settings()).build(
        job=build_job(), generation=4, placement=ExecutionPlacement.SPOT
    )

    assert environment(manifest) == {
        "CASSIAN_JOB_ID": "JOB-ABCD1234",
        "CASSIAN_WORKER_GENERATION": "4",
        "JOB_BACKEND": "dynamodb",
        "CHECKPOINT_BACKEND": "s3",
        "AWS_REGION": "ap-south-1",
        "AWS_DEFAULT_REGION": "ap-south-1",
        "DYNAMODB_JOB_TABLE": "cassian-jobs",
        "S3_CHECKPOINT_BUCKET": "cassian-checkpoints",
        "S3_CHECKPOINT_PREFIX": "jobs",
    }


def test_manifest_uses_dedicated_service_account_and_restricted_security_context() -> None:
    manifest = KubernetesJobManifestBuilder(build_settings()).build(
        job=build_job(), generation=1, placement=ExecutionPlacement.SPOT
    )

    pod_spec = manifest["spec"]["template"]["spec"]
    container = pod_spec["containers"][0]
    assert pod_spec["serviceAccountName"] == "cassian-worker"
    assert pod_spec["automountServiceAccountToken"] is False
    assert pod_spec["securityContext"] == {
        "runAsNonRoot": True,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["ALL"]},
        "readOnlyRootFilesystem": True,
        "runAsNonRoot": True,
    }


def test_manifest_disables_job_retries_and_allows_checkpoint_shutdown() -> None:
    manifest = KubernetesJobManifestBuilder(build_settings()).build(
        job=build_job(), generation=1, placement=ExecutionPlacement.SPOT
    )

    assert manifest["spec"]["backoffLimit"] == 0
    assert manifest["spec"]["template"]["spec"]["restartPolicy"] == "Never"
    assert manifest["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] == 120


def test_manifest_derives_resource_requests_from_job_requirements() -> None:
    manifest = KubernetesJobManifestBuilder(build_settings()).build(
        job=build_job(), generation=1, placement=ExecutionPlacement.SPOT
    )

    assert manifest["spec"]["template"]["spec"]["containers"][0]["resources"] == {
        "requests": {"cpu": "3", "memory": "5.5Gi"}
    }
