import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from db.git_metadata_prototype import GitMetadataError, GitMetadataRepository


class GitTestHarnessWorkspace:
    """Local-only Git remote and client for exercising the GUI."""

    def __init__(self):
        if shutil.which("git") is None:
            raise GitMetadataError("Git is required to run the test harness")

        self._temporary_directory = tempfile.TemporaryDirectory(
            prefix="fossa-git-harness-"
        )
        self.root = Path(self._temporary_directory.name)
        self.remote = self.root / "metadata.git"
        seed = self.root / "seed"
        client = self.root / "client"

        self._git(
            self.root,
            "init",
            "--bare",
            self.remote,
        )
        self._git(seed.parent, "init", seed)
        self._git(seed, "config", "user.name", "Fossa Test Harness")
        self._git(
            seed,
            "config",
            "user.email",
            "fossa-harness@example.invalid",
        )
        self._git(seed, "remote", "add", "origin", self.remote)
        state = {
            "schema_version": GitMetadataRepository.SCHEMA_VERSION,
            "artists": {},
            "files": {},
            "projects": {
                "demo-project": {
                    "name": "Demo Project",
                    "directory_path": "test-assets/demo-project",
                    "structure": {
                        "scenes": [],
                        "characters": [],
                        "props": [],
                        "status": "Not Started",
                        "project_code": "DEMO",
                    },
                    "pending_change": None,
                    "change_history": [],
                }
            },
        }
        (seed / "metadata.json").write_text(
            json.dumps(state, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        self._git(seed, "add", "--", "metadata.json")
        self._git(seed, "commit", "--quiet", "-m", "Initialize demo metadata")
        self._git(seed, "branch", "-M", "main")
        self._git(seed, "push", "--quiet", "--set-upstream", "origin", "main")
        self._git(
            self.root,
            "--git-dir",
            self.remote,
            "symbolic-ref",
            "HEAD",
            "refs/heads/main",
        )
        self.repository = GitMetadataRepository.clone(
            self.remote,
            client,
            "Fossa Test Harness",
            "fossa-harness@example.invalid",
        )

    def close(self):
        self._temporary_directory.cleanup()

    @staticmethod
    def _git(cwd, *arguments):
        result = subprocess.run(
            ["git", *map(str, arguments)],
            cwd=cwd,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip()
            raise GitMetadataError(f"Test repository setup failed: {detail}")
        return result.stdout.strip()
