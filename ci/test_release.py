"""Exercise single-branch promotion against temporary Git repositories."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.remote = self.base / "remote.git"
        self.repo = self.base / "source"
        self.repo.mkdir()
        self.run_command("git", "init", "--bare", "--initial-branch=main", str(self.remote))
        self.git("init", "--initial-branch=main")
        self.git("config", "user.name", "Release test")
        self.git("config", "user.email", "test@example.com")
        self.git("remote", "add", "origin", str(self.remote))
        shutil.copytree(ROOT / "charts", self.repo / "charts")
        shutil.copytree(ROOT / "ci", self.repo / "ci")
        (self.repo / "application.txt").write_text("Application source stays intact.\n")
        self.git("add", ".")
        self.git("commit", "-m", "Source")
        self.git("push", "origin", "main")
        self.source = self.git("rev-parse", "HEAD").stdout.strip()
        self.env = {
            **os.environ,
            "SOURCE_COMMIT": self.source,
            "HELM_VALUES_FILE": "charts/cassian/values-cassian-demo.yaml",
            "API_REPOSITORY": "example.com/cassian-api",
            "WORKER_REPOSITORY": "example.com/cassian-worker",
            "API_DIGEST": "sha256:" + "a" * 64,
            "WORKER_DIGEST": "sha256:" + "b" * 64,
        }

    def run_command(self, *args, check=True, env=None):
        return subprocess.run(
            args, cwd=self.repo, env=env, check=check, capture_output=True, text=True
        )

    def git(self, *args):
        return self.run_command("git", *args)

    def promote(self, check=True):
        return self.run_command("bash", "ci/promote-release.sh", env=self.env, check=check)

    def is_release(self):
        return self.run_command("bash", "ci/is-release-commit.sh", check=False).returncode == 0

    def test_promotes_snapshot_on_main_and_preserves_source(self):
        self.assertFalse(self.is_release())
        self.promote()
        self.git("pull", "--ff-only", "origin", "main")
        self.assertEqual(self.git("rev-parse", "HEAD^").stdout.strip(), self.source)
        self.assertEqual((self.repo / "application.txt").read_text(), "Application source stays intact.\n")
        self.assertEqual((self.repo / "deploy/release/SOURCE_COMMIT").read_text().strip(), self.source)
        self.assertIn(self.env["API_DIGEST"], (self.repo / "deploy/release/chart/values-release.yaml").read_text())
        self.assertTrue(self.is_release())
        self.assertEqual(len(self.git("ls-remote", "--heads", "origin").stdout.splitlines()), 1)

    def test_rejects_source_that_is_no_longer_main(self):
        newer = self.base / "newer"
        self.git("clone", str(self.remote), str(newer))
        self.run_command("git", "-C", str(newer), "config", "user.name", "Other developer")
        self.run_command("git", "-C", str(newer), "config", "user.email", "other@example.com")
        (newer / "new.txt").write_text("Newer source\n")
        self.run_command("git", "-C", str(newer), "add", ".")
        self.run_command("git", "-C", str(newer), "commit", "-m", "Newer source")
        self.run_command("git", "-C", str(newer), "push", "origin", "main")
        expected = self.git("ls-remote", "origin", "refs/heads/main").stdout
        result = self.promote(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("main advanced", result.stderr)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").stdout, expected)

    def test_mixed_source_and_release_changes_run_ci(self):
        self.promote()
        self.git("pull", "--ff-only", "origin", "main")
        parent = self.git("rev-parse", "HEAD").stdout.strip()
        (self.repo / "application.txt").write_text("Changed application\n")
        (self.repo / "deploy/release/SOURCE_COMMIT").write_text(parent + "\n")
        self.git("add", ".")
        self.git("-c", "user.email=jenkins@localhost", "commit", "-m", "Mixed changes")
        self.assertFalse(self.is_release())

    def test_manual_snapshot_changes_run_ci(self):
        self.promote()
        self.git("pull", "--ff-only", "origin", "main")
        parent = self.git("rev-parse", "HEAD").stdout.strip()
        (self.repo / "deploy/release/SOURCE_COMMIT").write_text(parent + "\n")
        self.git("add", ".")
        self.git("commit", "-m", "Manual snapshot changes")
        self.assertFalse(self.is_release())


if __name__ == "__main__":
    unittest.main(verbosity=2)
