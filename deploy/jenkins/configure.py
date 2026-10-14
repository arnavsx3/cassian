"""Configure the installed Jenkins and start a local inbound build agent."""

import argparse
import base64
import json
import os
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8080")
    parser.add_argument("--user", default="arnavsx3")
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--build-network", choices=("default", "host"),
                        help="Optional local-agent Docker build network; otherwise preserve its setting.")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    runtime = root / ".cassian-local"
    runtime.mkdir(mode=0o700, exist_ok=True)
    runtime.chmod(0o700)
    github_token = subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    config = {
        "githubUser": "arnavsx3", "githubToken": github_token,
        "agentDir": str(runtime / "agent"), "buildNetwork": args.build_network,
        "toolPath": f"{Path.home()}/.local/bin:/usr/local/bin:/usr/sbin:/usr/bin:/bin",
    }
    encoded = base64.b64encode(json.dumps(config).encode()).decode()
    script = Path(__file__).with_name("bootstrap.groovy").read_text().replace(
        "// CONFIG_INSERTION",
        "def config = new groovy.json.JsonSlurper().parseText("
        f"new String('{encoded}'.decodeBase64(), 'UTF-8'))",
    )
    authorization = base64.b64encode(
        f"{args.user}:{args.token_file.read_text().strip()}".encode()
    ).decode()
    request = urllib.request.Request(
        args.url.rstrip("/") + "/scriptText",
        data=urllib.parse.urlencode({"script": script}).encode(),
        headers={"Authorization": f"Basic {authorization}"},
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        output = response.read().decode()
    lines = [line for line in output.splitlines() if line.startswith("CASSIAN_SETUP=")]
    if not lines:
        raise RuntimeError(output.replace(github_token, "[REDACTED]").replace(encoded, "[REDACTED]"))
    result = json.loads(lines[-1].split("=", 1)[1])
    secret_path = runtime / "agent-secret"
    descriptor = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as secret:
        secret.write(result["agentSecret"])
    secret_path.chmod(0o600)
    jar = runtime / "agent.jar"
    urllib.request.urlretrieve(args.url.rstrip("/") + "/jnlpJars/agent.jar", jar)
    pid_file = runtime / "agent.pid"
    running = False
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text())
            os.kill(pid, 0)
            running = str(jar).encode() in Path(f"/proc/{pid}/cmdline").read_bytes()
        except (ProcessLookupError, FileNotFoundError, ValueError):
            pass
    if not running:
        with (runtime / "agent.log").open("a") as log:
            process = subprocess.Popen(
                ["java", "-jar", str(jar), "-url", args.url,
                 "-secret", f"@{secret_path}", "-name", "cassian-local",
                 "-webSocket", "-workDir", config["agentDir"]],
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
            )
        pid_file.write_text(str(process.pid))
    print(f"Jenkins configured: {args.url}/{result['jobUrl']}")
    print(f"Agent log: {runtime / 'agent.log'}")


if __name__ == "__main__":
    main()
