"""Restore the documented demo using the AWS CLI's existing login session."""

import argparse
import json
import subprocess
from pathlib import Path

REGION = "us-east-1"
ACCOUNT = "161012475209"
CLUSTER = "cassian-demo"
BUCKET = f"cassian-checkpoints-{ACCOUNT}-{REGION}"
OLD_ISSUER = "oidc.eks.us-east-1.amazonaws.com/id/30593D10C0640808D41A400F5A07CE2E"
CONFIG = json.loads(Path(__file__).with_name("cluster.json").read_text())


def aws(service, action, *, missing=(), **payload):
    command = ["aws", service, action, "--region", REGION, "--output", "json"]
    if payload:
        command += ["--cli-input-json", json.dumps(payload)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        if any(f"({code})" in result.stderr for code in missing):
            return None
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout) if result.stdout.strip() else {}


def foundation():
    if aws("eks", "describe-cluster", name=CLUSTER,
           missing=("ResourceNotFoundException",)) is None:
        aws("eks", "create-cluster", **CONFIG)
        print("Requested EKS cluster creation.", flush=True)
    for name in ("cassian-api", "cassian-worker"):
        if aws("ecr", "describe-repositories", repositoryNames=[name],
               missing=("RepositoryNotFoundException",)) is None:
            aws("ecr", "create-repository", repositoryName=name)
        print(f"ECR ready: {name}", flush=True)
    buckets = aws("s3api", "list-buckets")["Buckets"]
    if not any(bucket["Name"] == BUCKET for bucket in buckets):
        aws("s3api", "create-bucket", Bucket=BUCKET)
    aws("s3api", "put-public-access-block", Bucket=BUCKET,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True,
            "BlockPublicPolicy": True, "RestrictPublicBuckets": True,
        })
    print(f"Private checkpoint bucket ready: {BUCKET}", flush=True)
    if aws("dynamodb", "describe-table", TableName="cassian-jobs",
           missing=("ResourceNotFoundException",)) is None:
        aws("dynamodb", "create-table", TableName="cassian-jobs",
            AttributeDefinitions=[{"AttributeName": "job_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "job_id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST")
    subprocess.run(["aws", "dynamodb", "wait", "table-exists", "--region", REGION,
                    "--table-name", "cassian-jobs"], check=True)
    aws("dynamodb", "update-continuous-backups", TableName="cassian-jobs",
        PointInTimeRecoverySpecification={
            "PointInTimeRecoveryEnabled": True, "RecoveryPeriodInDays": 35,
        })
    print("DynamoDB ready with 35-day point-in-time recovery.", flush=True)


def compute():
    cluster = aws("eks", "describe-cluster", name=CLUSTER)["cluster"]
    if cluster["status"] != "ACTIVE":
        raise RuntimeError(f"Cluster is {cluster['status']}; retry once ACTIVE.")
    versions = {
        "vpc-cni": "v1.22.4-eksbuild.3",
        "coredns": "v1.14.7-eksbuild.10",
        "kube-proxy": "v1.36.0-eksbuild.25",
    }
    for name, version in versions.items():
        if aws("eks", "describe-addon", clusterName=CLUSTER, addonName=name,
               missing=("ResourceNotFoundException",)) is None:
            aws("eks", "create-addon", clusterName=CLUSTER, addonName=name,
                addonVersion=version)
        print(f"Managed add-on requested: {name} {version}", flush=True)
    for suffix, capacity, scaling in (
        ("on-demand", "ON_DEMAND", {"desiredSize": 2, "minSize": 1, "maxSize": 2}),
        ("spot", "SPOT", {"desiredSize": 1, "minSize": 0, "maxSize": 2}),
    ):
        name = f"cassian-{suffix}"
        if aws("eks", "describe-nodegroup", clusterName=CLUSTER, nodegroupName=name,
               missing=("ResourceNotFoundException",)) is None:
            node = {
                "clusterName": CLUSTER, "nodegroupName": name,
                "nodeRole": f"arn:aws:iam::{ACCOUNT}:role/CassianEKSNodeRole",
                "subnets": CONFIG["resourcesVpcConfig"]["subnetIds"],
                "amiType": "AL2023_x86_64_STANDARD", "instanceTypes": ["m7i-flex.large"],
                "diskSize": 20, "capacityType": capacity, "scalingConfig": scaling,
                "labels": {"cassian.io/capacity": suffix},
                "nodeRepairConfig": {"enabled": False},
                "tags": {"project": "cassian", "environment": "demo"},
            }
            if suffix == "spot":
                node["taints"] = [{"key": "cassian.io/spot", "value": "true",
                                   "effect": "NO_SCHEDULE"}]
            aws("eks", "create-nodegroup", **node)
        print(f"Node group requested: {name}", flush=True)


def identity():
    cluster = aws("eks", "describe-cluster", name=CLUSTER)["cluster"]
    issuer = cluster["identity"]["oidc"]["issuer"]
    host = issuer.removeprefix("https://")
    provider = f"arn:aws:iam::{ACCOUNT}:oidc-provider/{host}"
    if aws("iam", "get-open-id-connect-provider", OpenIDConnectProviderArn=provider,
           missing=("NoSuchEntity",)) is None:
        aws("iam", "create-open-id-connect-provider", Url=issuer,
            ClientIDList=["sts.amazonaws.com"])
    for role, service_account in (
        ("CassianApiRole", "cassian-api"),
        ("CassianControllerRole", "cassian-controller"),
        ("CassianWorkerRole", "cassian-worker"),
    ):
        trust = {"Version": "2012-10-17", "Statement": [{
            "Effect": "Allow", "Principal": {"Federated": provider},
            "Action": "sts:AssumeRoleWithWebIdentity",
            "Condition": {"StringEquals": {
                f"{host}:aud": "sts.amazonaws.com",
                f"{host}:sub": f"system:serviceaccount:cassian:{service_account}",
            }},
        }]}
        aws("iam", "update-assume-role-policy", RoleName=role,
            PolicyDocument=json.dumps(trust))
        print(f"Updated workload trust: {role}", flush=True)
    old_provider = f"arn:aws:iam::{ACCOUNT}:oidc-provider/{OLD_ISSUER}"
    # Retire only the documented old EKS issuer, after all three trusts are updated.
    if old_provider != provider and aws(
        "iam", "get-open-id-connect-provider", OpenIDConnectProviderArn=old_provider,
        missing=("NoSuchEntity",),
    ) is not None:
        roles = []
        marker = None
        while True:
            page = aws("iam", "list-roles", **({"Marker": marker} if marker else {}))
            roles.extend(page["Roles"])
            if not page.get("IsTruncated"):
                break
            marker = page["Marker"]
        if any(old_provider in json.dumps(role["AssumeRolePolicyDocument"]) for role in roles):
            raise RuntimeError("Old EKS provider is still trusted by another role; retained.")
        aws("iam", "delete-open-id-connect-provider", OpenIDConnectProviderArn=old_provider)
        print("Retired old EKS OIDC provider.", flush=True)
    print(f"Current EKS OIDC issuer: {issuer}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("foundation", "compute", "identity"))
    args = parser.parse_args()
    if aws("sts", "get-caller-identity")["Account"] != ACCOUNT:
        raise SystemExit("Wrong AWS account; no resources changed.")
    {"foundation": foundation, "compute": compute, "identity": identity}[args.phase]()
