"""Run a Terraform root using the current AWS CLI login, without saving credentials."""

import argparse
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROOTS = {
    "bootstrap": ROOT / "infra/terraform/bootstrap",
    "foundation": ROOT / "infra/terraform/environments/demo/foundation",
    "runtime": ROOT / "infra/terraform/environments/demo/runtime",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", choices=ROOTS)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.arguments:
        parser.error("Provide a Terraform command, such as plan or apply.")
    # aws login uses a credential provider that not every SDK supports yet.
    # Pass the CLI's temporary session only to the child process; never to disk.
    credentials = json.loads(subprocess.check_output(
        ["aws", "configure", "export-credentials", "--format", "process"], text=True,
    ))
    environment = os.environ.copy()
    for name, key in (("AWS_ACCESS_KEY_ID", "AccessKeyId"),
                      ("AWS_SECRET_ACCESS_KEY", "SecretAccessKey"),
                      ("AWS_SESSION_TOKEN", "SessionToken")):
        environment[name] = credentials[key]
    raise SystemExit(subprocess.call(
        ["terraform", f"-chdir={ROOTS[args.root]}", *args.arguments], env=environment,
    ))


if __name__ == "__main__":
    main()
