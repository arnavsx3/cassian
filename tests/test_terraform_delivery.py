import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


environment = load("terraform_environment", "deploy/aws/environment.py")
images = load("release_images", "ci/images.py")


@pytest.fixture
def deployment():
    account = "123456789012"
    return {
        "schema_version": 1, "account_id": account, "region": "us-east-1",
        "cluster_name": "cassian-demo",
        "cluster_context": f"arn:aws:eks:us-east-1:{account}:cluster/cassian-demo",
        "namespace": "cassian", "dynamodb_table": "cassian-jobs",
        "checkpoint_bucket": f"cassian-checkpoints-{account}-us-east-1",
        "checkpoint_prefix": "cassian/checkpoints",
        "api_repository": f"{account}.dkr.ecr.us-east-1.amazonaws.com/cassian-api",
        "worker_repository": f"{account}.dkr.ecr.us-east-1.amazonaws.com/cassian-worker",
        "api_role_arn": f"arn:aws:iam::{account}:role/Api",
        "controller_role_arn": f"arn:aws:iam::{account}:role/Controller",
        "worker_role_arn": f"arn:aws:iam::{account}:role/Worker",
        "alert_topic_arn": f"arn:aws:sns:us-east-1:{account}:cassian-alerts",
        "alertmanager_role_arn": f"arn:aws:iam::{account}:role/Alertmanager",
    }


@pytest.mark.parametrize("field,value", [
    ("account_id", "999999999999"), ("region", "us-west-2"),
    ("cluster_context", "arn:aws:eks:us-east-1:123456789012:cluster/other"),
    ("worker_role_arn", "arn:aws:iam::999999999999:role/Worker"),
    ("worker_repository", "999999999999.dkr.ecr.us-east-1.amazonaws.com/cassian-worker"),
    ("namespace", "other"), ("checkpoint_prefix", "terraform/state"),
    ("schema_version", True), ("github_token", "must-not-export"),
    ("alert_topic_arn", "arn:aws:sns:us-east-1:999999999999:cassian-alerts"),
])
def test_export_rejects_inconsistent_or_secret_fields(deployment, field, value):
    deployment[field] = value
    with pytest.raises(ValueError):
        environment.validate_environment(deployment, "123456789012")


def test_export_preserves_deployment_contract_and_renders_helm(deployment, tmp_path):
    import subprocess

    values = tmp_path / "values.yaml"
    values.write_text(environment.helm_values(deployment))
    result = subprocess.check_output([
        "helm", "template", "cassian", str(ROOT / "charts/cassian"),
        "--namespace", "cassian", "--values", str(values),
        "--set", "api.image.repository=example/api", "--set", "controller.image.repository=example/api",
        "--set", "kubernetes.workerImage=example/worker@sha256:" + "a" * 64,
    ], text=True)
    assert deployment["worker_role_arn"] in result
    assert deployment["checkpoint_bucket"] in result
    assert "kind: ServiceMonitor" in result
    assert "prometheus.io/scrape" not in result
    assert "REPLACE_WITH" not in result


def test_existing_tag_reuses_exact_scanned_artifact(monkeypatch):
    monkeypatch.setattr(images, "digest", lambda *args: "sha256:abc")
    monkeypatch.setattr(images, "verify_source", lambda *args: {"RepoDigests": ["registry/api@sha256:abc"]})
    monkeypatch.setattr(images.subprocess, "run", lambda *args, **kwargs: pytest.fail("must not push an existing tag"))
    images.publish("us-east-1", "cassian-api", "registry/api", "revision")


def test_existing_tag_rejects_different_local_artifact(monkeypatch):
    monkeypatch.setattr(images, "digest", lambda *args: "sha256:abc")
    monkeypatch.setattr(images, "verify_source", lambda *args: {"RepoDigests": []})
    monkeypatch.setattr(images.subprocess, "run", lambda *args, **kwargs: pytest.fail("must not overwrite"))
    with pytest.raises(RuntimeError, match="differs from the scanned"):
        images.publish("us-east-1", "cassian-api", "registry/api", "revision")


def test_existing_tag_requires_matching_source_revision(monkeypatch):
    monkeypatch.setattr(images.subprocess, "check_output", lambda *args: json.dumps([
        {"Config": {"Labels": {"org.opencontainers.image.revision": "different"}}},
    ]).encode())
    with pytest.raises(RuntimeError, match="revision label"):
        images.verify_source("registry/api:revision", "revision")


@pytest.mark.parametrize("code,missing", [("ImageNotFoundException", True), ("AccessDeniedException", False), ("RepositoryNotFoundException", False)])
def test_only_absent_image_allows_a_new_build(monkeypatch, code, missing):
    from types import SimpleNamespace

    monkeypatch.setattr(images.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
        returncode=1, stdout="", stderr=f"An error occurred ({code})",
    ))
    if missing:
        assert images.digest("us-east-1", "cassian-api", "revision") is None
    else:
        with pytest.raises(RuntimeError, match=code):
            images.digest("us-east-1", "cassian-api", "revision")


def test_terraform_credentials_remain_refreshable_and_out_of_state(monkeypatch, tmp_path):
    import configparser
    import shlex

    wrapper = load("terraform_wrapper", "deploy/aws/terraform.py")
    original = tmp_path / "aws-config"
    original.write_text("[profile operator]\nlogin_session = session-id\nregion = us-east-1\n")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(original))
    monkeypatch.setenv("AWS_PROFILE", "operator")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "expired-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "expired-secret")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "expired-token")
    with wrapper.terraform_environment() as child:
        assert "AWS_ACCESS_KEY_ID" not in child and "AWS_SESSION_TOKEN" not in child
        config = configparser.RawConfigParser()
        path = Path(child["AWS_CONFIG_FILE"])
        config.read(path)
        assert path.stat().st_mode & 0o777 == 0o600
        assert config["profile operator"]["login_session"] == "session-id"
        command = shlex.split(config["profile " + child["AWS_PROFILE"]]["credential_process"])
        assert command[1:] == ["configure", "export-credentials", "--profile", "operator", "--format", "process"]
        assert "expired-secret" not in path.read_text()
    assert not path.exists()


@pytest.mark.parametrize("network", ["default", "host"])
def test_image_build_network_is_explicit_and_configurable(monkeypatch, network):
    commands = []
    monkeypatch.setenv("CASSIAN_DOCKER_BUILD_NETWORK", network)
    monkeypatch.setattr(images, "digest", lambda *args: None)
    monkeypatch.setattr(images.subprocess, "run", lambda command, **kwargs: commands.append(command))
    images.prepare("us-east-1", "cassian-api", "registry/api", "revision", "docker/api.Dockerfile")
    assert commands[0][:4] == ["docker", "build", "--network", network]
    assert "org.opencontainers.image.revision=revision" in commands[0]
