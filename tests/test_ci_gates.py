"""The CI checks can fail a pull request, and exceptions are written down (#48)."""

import re
from datetime import date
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


def test_the_security_scan_fails_on_high_and_critical_findings() -> None:
    (scan,) = [s for s in steps("ci.yml", "trivy") if "trivy-action" in s.get("uses", "")]

    assert str(scan["with"]["exit-code"]) == "1"
    assert scan["with"]["severity"] == "HIGH,CRITICAL"
    assert set(scan["with"]["scanners"].split(",")) == {"vuln", "secret", "misconfig"}
    assert scan["with"]["trivyignores"] == ".trivyignore.yaml"


def test_the_scanner_is_pinned_to_a_commit() -> None:
    """A tag or branch can be moved to other code; a commit cannot."""
    (scan,) = [s for s in steps("ci.yml", "trivy") if "trivy-action" in s.get("uses", "")]

    assert re.fullmatch(r"aquasecurity/trivy-action@[0-9a-f]{40}", scan["uses"])


def test_each_accepted_finding_has_a_reason_and_an_end_date() -> None:
    for kind, findings in load(ROOT / ".trivyignore.yaml").items():
        for finding in findings:
            assert finding.get("statement"), f"{kind} {finding['id']} has no statement"
            assert isinstance(finding.get("expired_at"), date), f"{kind} {finding['id']}"
