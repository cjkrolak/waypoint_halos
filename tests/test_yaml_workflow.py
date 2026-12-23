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
            "    paths: ['**/*.yml', '**/*.yaml']\n",
            workflow,
        )
        self.assertEqual(workflow.count("    needs: changes\n"), 2)
        self.assertEqual(
            workflow.count("    if: needs.changes.outputs.yaml == 'true'\n"), 2
        )

    def test_shared_actions_use_configured_branch(self) -> None:
        """Both gated jobs check out the configured shared action branch."""
        workflow = WORKFLOW.read_text(encoding="utf-8")
        for job, action in (("lint", "yamllint"), ("format", "yaml-formatter")):
            with self.subTest(job=job):
                section = workflow.split(f"  {job}:\n", 1)[1]
                section = re.split(r"(?m)^  \w+:\n", section, maxsplit=1)[0]
                self.assertIn("repository: cjkrolak/shared_workflows\n", section)
                self.assertIn("ref: ${{ vars.SHARED_ACTION_BRANCH }}\n", section)
                self.assertIn("path: shared-workflows\n", section)
                self.assertIn("persist-credentials: false\n", section)
                self.assertIn(f"uses: ./shared-workflows/actions/{action}\n", section)
        self.assertIn(
            "yaml_formatter_token: ${{ secrets.YAML_FORMATTER_TOKEN }}", workflow
        )
        self.assertIn(
            "group: yaml-formatter-${{ github.head_ref || github.ref_name }}",
            workflow,
        )
        self.assertIn("cancel-in-progress: false", workflow)

    def test_missing_shared_action_branch_fails(self) -> None:
        """An unset branch is rejected rather than using a default."""
        workflow = WORKFLOW.read_text(encoding="utf-8")
        match = re.search(
            r"(?m)^      - name: Validate shared action branch\n"
            r"        if: steps.changes.outputs.yaml == 'true'\n"
            r"        env:\n"
            r"          SHARED_ACTION_BRANCH: \${{ vars.SHARED_ACTION_BRANCH }}\n"
            r"        run: \|\n((?:          [^\n]*\n)+)",
            workflow,
        )
        self.assertIsNotNone(match)
        script = "\n".join(line[10:] for line in match.group(1).splitlines())
        for branch, expected in (("", 1), ("feature/test", 0)):
            with self.subTest(branch=branch):
                result = subprocess.run(
                    ["bash", "-eo", "pipefail", "-c", script],
                    env={**os.environ, "SHARED_ACTION_BRANCH": branch},
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, expected)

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
