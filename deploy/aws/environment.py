"""Validate Terraform deployment outputs and export non-secret Helm configuration."""

import argparse
import json
import re
from pathlib import Path

FIELDS = {
    "schema_version", "account_id", "region", "dynamodb_table", "checkpoint_bucket",
    "checkpoint_prefix", "api_repository", "worker_repository", "cluster_name",
    "cluster_context", "namespace", "api_role_arn", "controller_role_arn", "worker_role_arn",
    "alert_topic_arn", "alertmanager_role_arn",
}


def validate_environment(data, account_id=None):
    if not isinstance(data, dict) or set(data) != FIELDS:
        raise ValueError("Expected exactly the versioned Terraform deployment output fields.")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("Unsupported environment schema version.")
    if any(not isinstance(data[key], str) or not data[key] for key in FIELDS - {"schema_version"}):
        raise ValueError("Environment values must be nonempty strings.")
    account = data["account_id"]
    region = data["region"]
    if not re.fullmatch(r"\d{12}", account) or (account_id and account != account_id):
        raise ValueError("Environment account does not match the selected account.")
    if not re.fullmatch(r"[a-z]{2}(?:-gov)?-[a-z]+-\d", region):
        raise ValueError("Invalid AWS region.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", data["cluster_name"]):
        raise ValueError("Invalid cluster name.")
    context = f"arn:aws:eks:{region}:{account}:cluster/{data['cluster_name']}"
    if data["cluster_context"] != context or data["namespace"] != "cassian":
        raise ValueError("Cluster context or service-account namespace is inconsistent.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", data["checkpoint_bucket"]):
        raise ValueError("Invalid checkpoint bucket.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,255}", data["dynamodb_table"]):
        raise ValueError("Invalid DynamoDB table.")
    if data["checkpoint_prefix"] != "cassian/checkpoints":
        raise ValueError("Checkpoint prefix must match the Cassian storage contract.")
    for component in ("api", "worker"):
        expected = f"{account}.dkr.ecr.{region}.amazonaws.com/cassian-{component}"
        if data[f"{component}_repository"] != expected:
            raise ValueError("ECR repository must match the account, region and Cassian image.")
    for component in ("api", "controller", "worker"):
        if not re.fullmatch(rf"arn:aws:iam::{account}:role/[A-Za-z0-9_+=,.@/-]+", data[f"{component}_role_arn"]):
            raise ValueError("Workload roles must belong to the environment account.")
    if len({data[f"{component}_role_arn"] for component in ("api", "controller", "worker")}) != 3:
        raise ValueError("Each workload must have a separate IAM role.")
    if not re.fullmatch(rf"arn:aws:sns:{region}:{account}:[A-Za-z0-9_-]+", data["alert_topic_arn"]):
        raise ValueError("The alert topic must belong to the environment account and region.")
    if not re.fullmatch(rf"arn:aws:iam::{account}:role/[A-Za-z0-9_+=,.@/-]+", data["alertmanager_role_arn"]):
        raise ValueError("The Alertmanager role must belong to the environment account.")
    return data


def load_environment(path, account_id=None):
    return validate_environment(json.loads(Path(path).read_text()), account_id)


def helm_values(data):
    validate_environment(data)
    quote = json.dumps
    return "# Generated from Terraform deployment outputs; contains no credentials.\n" + f'''api:
  replicaCount: 1
  serviceAccount:
    annotations:
      eks.amazonaws.com/role-arn: {quote(data["api_role_arn"])}
controller:
  replicaCount: 1
  serviceAccount:
    annotations:
      eks.amazonaws.com/role-arn: {quote(data["controller_role_arn"])}
worker:
  serviceAccount:
    annotations:
      eks.amazonaws.com/role-arn: {quote(data["worker_role_arn"])}
monitoring:
  prometheusScrape:
    enabled: false
  serviceMonitor:
    enabled: true
    labels:
      release: kube-prometheus-stack
  prometheusRules:
    enabled: true
aws:
  region: {quote(data["region"])}
  dynamodbJobTable: {quote(data["dynamodb_table"])}
  checkpointBucket: {quote(data["checkpoint_bucket"])}
  checkpointPrefix: {quote(data["checkpoint_prefix"])}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True,
                        help="Output of the runtime root's output -json deployment command.")
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--values", type=Path, required=True)
    parser.add_argument("--environment", type=Path, required=True)
    args = parser.parse_args()
    data = load_environment(args.input, args.account_id)
    args.values.parent.mkdir(parents=True, exist_ok=True)
    args.environment.parent.mkdir(parents=True, exist_ok=True)
    args.values.write_text(helm_values(data))
    args.environment.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print(f"Exported {data['cluster_name']} environment for account {data['account_id']}.")


if __name__ == "__main__":
    main()
