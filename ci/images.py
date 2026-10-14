"""Build or reuse immutable source images, then publish only the scanned artifact."""

import argparse
import json
import os
import subprocess
import tempfile
from contextlib import contextmanager


def aws(region, *arguments, missing=False):
    result = subprocess.run(["aws", "--region", region, *arguments],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        if missing and "(ImageNotFoundException)" in result.stderr:
            return None
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout)


def digest(region, repository, revision):
    result = aws(region, "ecr", "describe-images", "--repository-name", repository,
                 "--image-ids", f"imageTag={revision}", "--output", "json", missing=True)
    return result["imageDetails"][0]["imageDigest"] if result else None


@contextmanager
def registry_login(region, registry):
    password = subprocess.check_output(
        ["aws", "ecr", "get-login-password", "--region", region], text=True,
    )
    with tempfile.TemporaryDirectory() as directory:
        environment = {**os.environ, "DOCKER_CONFIG": directory}
        subprocess.run(["docker", "login", "--username", "AWS", "--password-stdin", registry],
                       input=password, text=True, env=environment, check=True)
        yield environment


def verify_source(image, revision):
    details = json.loads(subprocess.check_output(["docker", "image", "inspect", image]))[0]
    if (details["Config"].get("Labels") or {}).get("org.opencontainers.image.revision") != revision:
        raise RuntimeError("Existing source image has a missing or mismatched revision label.")
    return details


def prepare(region, repository, image, revision, dockerfile, network=None):
    network = network or os.environ.get("CASSIAN_DOCKER_BUILD_NETWORK", "default")
    if network not in {"default", "host"}:
        raise ValueError("Build network must be default or host.")
    existing = digest(region, repository, revision)
    if existing:
        with registry_login(region, image.split("/")[0]) as environment:
            subprocess.run(["docker", "pull", f"{image}@{existing}"], env=environment, check=True)
            verify_source(f"{image}@{existing}", revision)
            subprocess.run(["docker", "tag", f"{image}@{existing}", f"{image}:{revision}"], check=True)
    else:
        subprocess.run(["docker", "build", "--network", network, "--file", dockerfile, "--label",
                        f"org.opencontainers.image.revision={revision}",
                        "--tag", f"{image}:{revision}", "."], check=True)


def publish(region, repository, image, revision):
    details = verify_source(f"{image}:{revision}", revision)
    existing = digest(region, repository, revision)
    if existing:
        if f"{image}@{existing}" not in (details.get("RepoDigests") or []):
            raise RuntimeError("Refusing to reuse a registry tag that differs from the scanned local image.")
        print(f"Reusing scanned immutable source image {image}@{existing}")
        return
    with registry_login(region, image.split("/")[0]) as environment:
        subprocess.run(["docker", "push", f"{image}:{revision}"], env=environment, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "publish"))
    parser.add_argument("--region", required=True)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--dockerfile")
    parser.add_argument("--network", choices=("default", "host"))
    args = parser.parse_args()
    if args.action == "prepare":
        if not args.dockerfile:
            parser.error("prepare requires --dockerfile")
        prepare(args.region, args.repository, args.image, args.revision, args.dockerfile, args.network)
    else:
        publish(args.region, args.repository, args.image, args.revision)


if __name__ == "__main__":
    main()
