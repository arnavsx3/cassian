"""Install the demo's existing monitoring stack and Argo CD on cassian-demo."""

import argparse
import json
import secrets
import subprocess
from pathlib import Path

CONTEXT = "arn:aws:eks:us-east-1:161012475209:cluster/cassian-demo"
ROOT = Path(__file__).resolve().parents[1]
ARGOCD_VERSION = "v3.5.4"
MONITORING_VERSION = "92.3.0"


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
        "--wait", "--timeout", "10m",
    ], check=True)


def argocd():
    namespace("argocd")
    kubectl("apply", "--server-side", "-n", "argocd", "-f",
            f"https://raw.githubusercontent.com/argoproj/argo-cd/{ARGOCD_VERSION}/manifests/install.yaml")
    token = subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    secret("argocd", "cassian-repository", {
        "type": "git", "url": "https://github.com/arnavsx3/cassian.git",
        "username": "arnavsx3", "password": token,
    }, {"argocd.argoproj.io/secret-type": "repository"})
    for name in ("argocd-server", "argocd-repo-server", "argocd-redis"):
        kubectl("-n", "argocd", "rollout", "status", f"deployment/{name}", "--timeout=300s")
    kubectl("-n", "argocd", "rollout", "status", "statefulset/argocd-application-controller",
            "--timeout=300s")
    print("Argo CD installed and private repository access configured.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("monitoring", "argocd", "application"))
    args = parser.parse_args()
    kubectl("get", "nodes")
    if args.phase == "application":
        kubectl("apply", "-f", str(ROOT / "deploy/argocd/application.yaml"))
    else:
        {"monitoring": monitoring, "argocd": argocd}[args.phase]()
