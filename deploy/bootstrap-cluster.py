"""Install monitoring, Argo CD and the Node Termination Handler on cassian-demo."""

import argparse
import json
import secrets
import subprocess
from pathlib import Path

from aws.environment import load_environment

CONTEXT = None
ENVIRONMENT = None
REPOSITORY_URL = "https://github.com/arnavsx3/cassian.git"
ROOT = Path(__file__).resolve().parents[1]
ARGOCD_VERSION = "v3.5.4"
MONITORING_VERSION = "92.3.0"
NODE_TERMINATION_HANDLER_VERSION = "0.27.7"


def kubectl(*args, data=None, capture=False):
    return subprocess.run(
        ["kubectl", "--context", CONTEXT, *args], input=data, text=True,
        check=True, capture_output=capture,
    ).stdout


def namespace(name):
    document = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name}}
    kubectl("apply", "-f", "-", data=json.dumps(document))


def secret(namespace_name, name, values, labels=None):
    document = {
        "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
        "metadata": {"name": name, "namespace": namespace_name, "labels": labels or {}},
        "stringData": values,
    }
    # Server-side apply avoids a second plaintext copy in last-applied annotations.
    kubectl("apply", "--server-side", "--field-manager=cassian-setup", "-f", "-",
            data=json.dumps(document))


def monitoring():
    namespace("monitoring")
    existing = kubectl("-n", "monitoring", "get", "secret", "grafana-admin",
                       "--ignore-not-found", "-o", "name", capture=True)
    if not existing.strip():
        secret("monitoring", "grafana-admin", {
            "admin-user": "admin", "admin-password": secrets.token_urlsafe(32),
        })
    subprocess.run([
        "helm", "upgrade", "--install", "kube-prometheus-stack",
        ("https://github.com/prometheus-community/helm-charts/releases/download/"
         f"kube-prometheus-stack-{MONITORING_VERSION}/"
         f"kube-prometheus-stack-{MONITORING_VERSION}.tgz"),
        "--kube-context", CONTEXT,
        "--namespace", "monitoring", "--values",
        str(ROOT / "deploy/monitoring/kube-prometheus-stack-demo.yaml"),
        "--values", "-",
        # Helm 4's default "watcher" wait reported the chart's CRDs as not ready
        # even once Established, and on a slow link to the API server the 6 MB
        # OpenAPI download timed out. The chart is pinned, so skip both.
        "--wait=legacy", "--disable-openapi-validation", "--timeout", "15m",
    ], input=json.dumps(alertmanager_values()), text=True, check=True)


def alertmanager_values():
    """Route every alert to the environment's SNS topic through IRSA."""
    return {"alertmanager": {
        "serviceAccount": {"annotations": {
            "eks.amazonaws.com/role-arn": ENVIRONMENT["alertmanager_role_arn"],
        }},
        "config": {
            # The chart's default sub-routes and inhibit rules refer to a
            # "null" receiver that this config replaces, so clear them.
            "route": {"receiver": "sns", "group_by": ["alertname"],
                      "repeat_interval": "4h", "routes": []},
            "inhibit_rules": [],
            "receivers": [{"name": "sns", "sns_configs": [{
                "topic_arn": ENVIRONMENT["alert_topic_arn"],
                "sigv4": {"region": ENVIRONMENT["region"]},
                "subject": "[Cassian] {{ .CommonLabels.alertname }}",
                "message": ("{{ range .Alerts }}{{ .Status }}: "
                            "{{ .Annotations.summary }}\n{{ end }}"),
            }]}],
        },
    }}


def node_termination_handler():
    """Drain Spot nodes when the instance metadata posts an interruption notice."""
    subprocess.run([
        "helm", "upgrade", "--install", "aws-node-termination-handler",
        "oci://public.ecr.aws/aws-ec2/helm/aws-node-termination-handler",
        "--version", NODE_TERMINATION_HANDLER_VERSION,
        "--kube-context", CONTEXT, "--namespace", "kube-system",
        "--values", str(ROOT / "deploy/node-termination-handler/values.yaml"),
        "--wait", "--timeout", "5m",
    ], check=True)
    print("Node Termination Handler installed on the Spot node group.")


def argocd():
    namespace("argocd")
    kubectl("apply", "--server-side", "-n", "argocd", "-f",
            f"https://raw.githubusercontent.com/argoproj/argo-cd/{ARGOCD_VERSION}/manifests/install.yaml")
    token = subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    secret("argocd", "cassian-repository", {
        "type": "git", "url": REPOSITORY_URL,
        "username": "arnavsx3", "password": token,
    }, {"argocd.argoproj.io/secret-type": "repository"})
    for name in ("argocd-server", "argocd-repo-server", "argocd-redis"):
        kubectl("-n", "argocd", "rollout", "status", f"deployment/{name}", "--timeout=300s")
    kubectl("-n", "argocd", "rollout", "status", "statefulset/argocd-application-controller",
            "--timeout=300s")
    print("Argo CD installed and private repository access configured.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("monitoring", "argocd", "node-termination-handler", "application"))
    parser.add_argument("--environment", type=Path, default=ROOT / ".cassian-local/environment.json")
    parser.add_argument("--repository-url", default=REPOSITORY_URL)
    args = parser.parse_args()
    account = subprocess.check_output(
        ["aws", "sts", "get-caller-identity", "--query", "Account", "--output", "text"],
        text=True,
    ).strip()
    ENVIRONMENT = load_environment(args.environment, account)
    CONTEXT = ENVIRONMENT["cluster_context"]
    REPOSITORY_URL = args.repository_url
    kubectl("get", "nodes")
    if args.phase == "application":
        kubectl("apply", "-f", str(ROOT / "deploy/argocd/application.yaml"))
    else:
        {"monitoring": monitoring, "argocd": argocd,
         "node-termination-handler": node_termination_handler}[args.phase]()
