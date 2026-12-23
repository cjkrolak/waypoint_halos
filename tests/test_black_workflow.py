"""Tests for the shared Black formatter workflow."""

# built-in imports
import os
import re
import subprocess
import unittest
from pathlib import Path

# third-party imports

# local imports


WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/black-formatter.yml"


class BlackWorkflowTests(unittest.TestCase):
    """Test the shared Black formatter configuration."""

    def test_triggers_and_shared_action(self) -> None:
        """Run on supported pushes and pull requests using the configured action."""
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            workflow,
            r"on:\n  push:\n"
            r"""    branches: \[develop, (['"]?)feature/\*\*\1, """
            r"""(['"]?)bugfix/\*\*\2, (['"]?)hotfix/\*\*\3\]\n"""
            r"  pull_request:\n    branches: \[develop\]\n",
        )
        self.assertIn("  contents: read\n", workflow)
        self.assertIn("repository: cjkrolak/shared_workflows\n", workflow)
        self.assertIn("ref: ${{ vars.SHARED_ACTION_BRANCH }}\n", workflow)
        self.assertIn("path: shared-workflows\n", workflow)
        self.assertIn("persist-credentials: false\n", workflow)
        self.assertIn("uses: ./shared-workflows/actions/black-formatter\n", workflow)
        self.assertIn(
            "black_formatter_token: ${{ secrets.BLACK_FORMATTER_TOKEN }}", workflow
        )
        self.assertIn(
            "group: black-formatter-${{ github.head_ref || github.ref_name }}",
            workflow,
        )
        self.assertIn("cancel-in-progress: false", workflow)

    def test_missing_shared_action_branch_fails(self) -> None:
        """Reject an unset shared action branch instead of using a fallback."""
        workflow = WORKFLOW.read_text(encoding="utf-8")
        match = re.search(
            r"(?m)^      - name: Validate shared action branch\n"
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
