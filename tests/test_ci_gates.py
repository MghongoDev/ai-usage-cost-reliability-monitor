"""The CI checks can fail a pull request, and exceptions are written down (#48)."""

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parent.parent
GITHUB = ROOT / ".github"
CYCLE = "./.github/actions/run-cycle"


def load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


def steps(workflow: str, job: str) -> list[dict[str, Any]]:
    return load(GITHUB / "workflows" / workflow)["jobs"][job]["steps"]


def test_pull_requests_and_the_schedule_run_the_same_cycle() -> None:
    assert CYCLE in [step.get("uses") for step in steps("ci.yml", "cycle-check")]
    assert CYCLE in [step.get("uses") for step in steps("pipeline.yml", "cycle")]


def test_the_cycle_is_checked_for_data_after_every_command_ran() -> None:
    commands = [
        step.get("run") for step in load(GITHUB / "actions/run-cycle/action.yml")["runs"]["steps"]
    ]
    cycle = ["make collect", "make probe", "make rules", "make prune-raw", "make check-cycle"]

    assert [command for command in commands if command in cycle] == cycle


def test_coverage_is_uploaded_and_a_missing_report_fails() -> None:
    (upload,) = [
        s for s in steps("ci.yml", "quality-gates") if "upload-artifact" in s.get("uses", "")
    ]

    assert "coverage.xml" in upload["with"]["path"]
    assert upload["with"]["if-no-files-found"] == "error"
