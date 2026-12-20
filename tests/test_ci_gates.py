"""The CI checks can fail a pull request, and exceptions are written down (#48)."""

import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest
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
    assert scan["env"]["TRIVY_INCLUDE_DEV_DEPS"] == "true"


def test_the_scanner_is_pinned_to_a_commit() -> None:
    """A tag or branch can be moved to other code; a commit cannot."""
    (scan,) = [s for s in steps("ci.yml", "trivy") if "trivy-action" in s.get("uses", "")]

    assert re.fullmatch(r"aquasecurity/trivy-action@[0-9a-f]{40}", scan["uses"])


def test_each_accepted_finding_has_a_reason_and_an_end_date() -> None:
    for kind, findings in load(ROOT / ".trivyignore.yaml").items():
        for finding in findings:
            assert finding.get("statement"), f"{kind} {finding['id']} has no statement"
            assert isinstance(finding.get("expired_at"), date), f"{kind} {finding['id']}"


@pytest.mark.parametrize(
    "prefix", ["sk-ant-api03", "sk-ant-admin01", "sk-proj", "sk-svcacct", "sk-admin"]
)
def test_a_committed_provider_key_fails_the_scan(prefix: str) -> None:
    """Trivy's own rules miss most of these, and skip Markdown files and tests."""
    config = load(ROOT / "trivy-secret.yaml")
    key = f"{prefix}-{'aB3_x-9' * 12}"  # made up, and joined here so the scan ignores it

    assert any(re.search(rule["regex"], key) for rule in config["rules"])
    assert {rule["severity"] for rule in config["rules"]} == {"CRITICAL"}
    assert {"markdown", "tests"} <= set(config["disable-allow-rules"])


@pytest.mark.parametrize("workflow", ["ci.yml", "pipeline.yml"])
def test_a_workflow_can_only_read_the_repository(workflow: str) -> None:
    assert load(GITHUB / "workflows" / workflow)["permissions"] == {"contents": "read"}


def test_pull_requests_fail_when_the_backtest_table_is_out_of_date() -> None:
    """A change that can move the table must come with it (#46, ADR-0016)."""
    job = load(GITHUB / "workflows" / "ci.yml")["jobs"]["backtest"]
    (run,) = [s for s in job["steps"] if s.get("run") == "make backtest ARGS=--check"]

    assert "postgres" in job["services"]
    assert run["if"] == "steps.scope.outputs.needed == 'true'"


def backtest_needed(*changed: str) -> bool:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "backtest_needed.py")],
        input="\n".join(changed),
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip() == "needed=true"


@pytest.mark.parametrize(
    "path",
    [
        "src/monitor/rules/anomaly.py",
        "migrations/versions/0009_x.py",
        "rules.yaml",
        "scenarios.yaml",
        "backtest.yaml",
        "budgets.yaml",
        "uv.lock",
        "pyproject.toml",
        "docs/alert-eval.md",
        ".github/workflows/ci.yml",
        "Makefile",
        "scripts/backtest_needed.py",
    ],
)
def test_a_change_the_table_depends_on_runs_the_backtest(path: str) -> None:
    assert backtest_needed("README.md", path)


def test_a_change_to_docs_or_tests_alone_skips_the_backtest() -> None:
    assert not backtest_needed("README.md", "docs/how-to/debug-a-probe.md", "tests/test_x.py")


def test_a_failed_diff_fails_the_backtest_job_instead_of_skipping_it() -> None:
    """Without pipefail, a failed git diff would print needed=false and pass."""
    job = load(GITHUB / "workflows" / "ci.yml")["jobs"]["backtest"]
    (scope,) = [s for s in job["steps"] if s.get("id") == "scope"]

    assert scope["shell"] == "bash"
