"""Tests for the YAML quality workflow's change detection."""

# built-in imports
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

# third-party imports

# local imports


WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/yaml-quality.yml"


class YamlWorkflowTests(unittest.TestCase):
    """Test when the shared YAML workflows are called."""

    def test_pull_request_trigger_and_job_gates(self) -> None:
        """Only YAML changes on pull requests into develop start the workflow."""
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "on:\n  pull_request:\n    branches: [develop]\n"
            "    paths:\n      - '**/*.yml'\n      - '**/*.yaml'\n",
            workflow,
        )
        self.assertEqual(workflow.count("    needs: changes\n"), 2)
        self.assertEqual(
            workflow.count("    if: needs.changes.outputs.yaml == 'true'\n"), 2
        )

    def test_detect_added_and_modified_yaml(self) -> None:
        """Git changes trigger checks only for added or modified YAML paths."""
        workflow = WORKFLOW.read_text(encoding="utf-8")
        match = re.search(
            r"(?m)^      - name: Detect YAML changes\n[\s\S]*?"
            r"^        run: \|\n((?:          [^\n]*\n)+)",
            workflow,
        )
        self.assertIsNotNone(match)
        script = "\n".join(line[10:] for line in match.group(1).splitlines())

        cases = (
            ("add root", "new.yml", "add", True),
            ("add nested", ".github/new.yaml", "add", True),
            ("modify", "existing.yml", "modify", True),
            ("delete", "existing.yml", "delete", False),
            ("non-yaml", "other.txt", "add", False),
            ("rename to yaml", "new.yaml", "rename", True),
        )
        for label, name, operation, expected in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)

                def git(*args: str) -> str:
                    return subprocess.check_output(
                        ["git", *args], cwd=root, text=True, stderr=subprocess.PIPE
                    ).strip()

                git("init", "-q")
                git("config", "user.email", "test@example.invalid")
                git("config", "user.name", "Test")
                (root / "existing.yml").write_text("value: old\n", encoding="utf-8")
                (root / "existing.txt").write_text("text\n", encoding="utf-8")
                git("add", ".")
                git("commit", "-qm", "base")
                base = git("rev-parse", "HEAD")
                path = root / name
                if operation == "delete":
                    path.unlink()
                elif operation == "rename":
                    (root / "existing.txt").rename(path)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("value: new\n", encoding="utf-8")
                git("add", "-A")
                git("commit", "-qm", "change")
                output = root / "output"
                subprocess.run(
                    ["bash", "-eo", "pipefail", "-c", script],
                    cwd=root,
                    env={
                        **os.environ,
                        "BASE_SHA": base,
                        "HEAD_SHA": git("rev-parse", "HEAD"),
                        "GITHUB_OUTPUT": str(output),
                    },
                    check=True,
                )
                self.assertEqual(
                    output.read_text(encoding="utf-8").strip(),
                    f"yaml={str(expected).lower()}",
                )
