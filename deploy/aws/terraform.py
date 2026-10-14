"""Run Terraform with a refreshable credential process backed by the AWS CLI login."""

import argparse
import configparser
import os
import shlex
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROOTS = {
    "bootstrap": ROOT / "infra/terraform/bootstrap",
    "foundation": ROOT / "infra/terraform/environments/demo/foundation",
    "runtime": ROOT / "infra/terraform/environments/demo/runtime",
}


@contextmanager
def terraform_environment():
    # Preserve the CLI's original profile, including its aws-login session. The
    # SDK profile invokes the CLI whenever its short-lived credentials expire.
    original_profile = os.environ.get("AWS_PROFILE", os.environ.get("AWS_DEFAULT_PROFILE", "default"))
    original_config = Path(os.environ.get("AWS_CONFIG_FILE", Path.home() / ".aws/config"))
    config = configparser.RawConfigParser()
    config.read(original_config)
    profile = "cassian-terraform-refresh"
    if original_profile == profile:
        raise ValueError("Run the wrapper with the original AWS CLI profile.")
    section = f"profile {profile}"
    if config.has_section(section):
        config.remove_section(section)
    config.add_section(section)
    config.set(section, "credential_process", shlex.join([
        shutil.which("aws") or "aws", "configure", "export-credentials",
        "--profile", original_profile, "--format", "process",
    ]))
    with tempfile.TemporaryDirectory(prefix="cassian-terraform-") as directory:
        path = Path(directory) / "config"
        with path.open("w") as stream:
            config.write(stream)
        path.chmod(0o600)
        environment = os.environ.copy()
        # Explicit profiles in the CLI process select the original provider;
        # Terraform selects only the SDK-compatible credential-process profile.
        for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                     "AWS_SECURITY_TOKEN", "AWS_DEFAULT_PROFILE"):
            environment.pop(name, None)
        environment.update(AWS_CONFIG_FILE=str(path), AWS_PROFILE=profile)
        yield environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", choices=ROOTS)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.arguments:
        parser.error("Provide a Terraform command, such as plan or apply.")
    with terraform_environment() as environment:
        code = subprocess.call(
            ["terraform", f"-chdir={ROOTS[args.root]}", *args.arguments], env=environment,
        )
    raise SystemExit(code)


if __name__ == "__main__":
    main()
