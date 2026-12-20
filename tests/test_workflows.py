"""Guard the CI configuration itself.

A workflow file that cannot be parsed makes GitHub silently skip the run (the
job list stays empty and the whole check fails in 0 s), which is easy to miss.
These tests keep the YAML valid and the required jobs/steps present.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml", reason="PyYAML is only installed in CI and dev envs")

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


class WorkflowFileTests(unittest.TestCase):
    def test_all_workflow_files_parse(self) -> None:
        paths = sorted(WORKFLOWS.glob("*.yml"))
        self.assertTrue(paths, "no workflow files found")
        for path in paths:
            with self.subTest(workflow=path.name):
                document = yaml.safe_load(path.read_text(encoding="utf-8"))
                self.assertIsInstance(document, dict, path.name)
                self.assertIn("jobs", document, path.name)
                self.assertTrue(document["jobs"], path.name)

    def test_validate_runs_lint_and_tests(self) -> None:
        document = _load("validate.yml")
        jobs = document["jobs"]
        self.assertIn("tests", jobs)
        self.assertIn("tests-windows", jobs)
        steps = jobs["tests"]["steps"]
        commands = "\n".join(str(step.get("run", "")) for step in steps)
        self.assertIn("ruff check", commands)
        self.assertIn("pytest", commands)
        self.assertIn("--timeout", commands)

    def test_every_job_has_a_runner(self) -> None:
        for name, path in ((p.name, p) for p in sorted(WORKFLOWS.glob("*.yml"))):
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
            for job_name, job in document["jobs"].items():
                with self.subTest(workflow=name, job=job_name):
                    self.assertIn("runs-on", job)
                    self.assertTrue(job.get("steps"), f"{job_name} has no steps")

    def test_test_jobs_put_the_project_root_on_the_path(self) -> None:
        """conftest.py must keep working when pytest runs from another cwd."""
        conftest = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
        self.assertIn("sys.path.insert", conftest)
        self.assertIn("QT_QPA_PLATFORM", conftest)


if __name__ == "__main__":
    unittest.main()
