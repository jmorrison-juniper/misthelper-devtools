"""Guard the rules that the shared workflows took over from MistHelper.

MistHelper kept these rules in its own workflow files, and a guardrail test
read each file. The rules now live in the reusable workflows of this
repository, so the guards move here with them. A change that drops a rule
fails here, before a consumer pins the change.

The rules and the issues that record them:

* jmorrison-juniper/MistHelper#1926: a closing keyword never closed its issue.
  The close job must read the links, sweep on a schedule, keep an issue that
  a person reopened, and report a failed close.
* jmorrison-juniper/MistHelper#2623: a run on main closed the gate issue of an
  open pull request. Only the run of that pull request may close that issue.
* jmorrison-juniper/MistHelper#1960: a push after the merge lost its commit.
  The orphan job must write one notice for each such commit.

The self-test workflow runs each shared workflow. These tests read the text,
so they also hold a rule that a dry run cannot reach.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"

# PyYAML reads the bare key `on` as the boolean True.
TRIGGERS = True


def load_workflow(name: str) -> dict[str, Any]:
    """Parse one workflow file of this repository.

    Args:
        name: The file name below .github/workflows.

    Returns:
        The parsed workflow.
    """
    document = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert isinstance(document, dict), f"{name} must parse to a mapping."
    return document


def job_script(document: dict[str, Any], job: str) -> str:
    """Join the run scripts of one job.

    Args:
        document: The parsed workflow.
        job: The job ID.

    Returns:
        Each run script of the job, one after the other.
    """
    steps = document["jobs"][job]["steps"]
    return "\n".join(str(step.get("run", "")) for step in steps)


def input_default(document: dict[str, Any], name: str) -> Any:
    """Return the default value of one workflow_call input.

    Args:
        document: The parsed workflow.
        name: The input name.

    Returns:
        The default value of the input.
    """
    return document[TRIGGERS]["workflow_call"]["inputs"][name]["default"]


@pytest.fixture(scope="module")
def close_workflow() -> dict[str, Any]:
    """Parse the shared workflow that closes the linked issues."""
    return load_workflow("reusable-close-linked-issues.yml")


@pytest.fixture(scope="module")
def gate_workflow() -> dict[str, Any]:
    """Parse the shared workflow that syncs the quality gate issues."""
    return load_workflow("reusable-quality-gate-issues.yml")


@pytest.fixture(scope="module")
def merge_workflow() -> dict[str, Any]:
    """Parse the shared auto-merge workflow."""
    return load_workflow("reusable-auto-merge.yml")


class TestCloseLinkedIssues:
    """The close job closes each linked issue once and keeps a human reopen."""

    JOB = "close-linked-issues"

    def test_the_job_reads_the_links_that_github_records(self, close_workflow: dict[str, Any]) -> None:
        """GitHub records each closing link, so the job must read that list."""
        script = job_script(close_workflow, self.JOB)
        assert "closingIssuesReferences" in script
        # A pull request with no link is normal, so the list can be empty.
        assert ".closingIssuesReferences[]?" in script

    def test_the_sweep_reads_the_merged_pull_requests(self, close_workflow: dict[str, Any]) -> None:
        """An auto-merge starts no closed event, so the sweep must find the merge."""
        assert "gh pr list --state merged" in job_script(close_workflow, self.JOB)

    def test_the_job_keeps_an_issue_that_a_person_reopened(self, close_workflow: dict[str, Any]) -> None:
        """A reopen after the merge is a human decision, and the sweep keeps it."""
        script = job_script(close_workflow, self.JOB)
        assert "timeline?per_page=100" in script
        # A busy issue can put a recent reopen on a later page.
        assert "--paginate" in script
        assert '.event == "reopened"' in script
        assert '.actor.type == "User"' in script
        # A reopen before the merge must not stop the close.
        assert ".created_at >" in script

    def test_the_job_closes_an_open_issue_only(self, close_workflow: dict[str, Any]) -> None:
        """A second close call on a closed issue fails, so the job reads the state first."""
        script = job_script(close_workflow, self.JOB)
        assert "--json state" in script
        assert '!= "OPEN"' in script

    def test_the_job_closes_for_a_merge_into_the_default_branch_only(self, close_workflow: dict[str, Any]) -> None:
        """GitHub records a closing link only for a pull request into the default branch."""
        assert ".baseRefName == $base" in job_script(close_workflow, self.JOB)

    def test_a_failed_close_fails_the_job(self, close_workflow: dict[str, Any]) -> None:
        """Issue #1926 stayed hidden because nothing reported the missed close."""
        script = job_script(close_workflow, self.JOB)
        assert "set -euo pipefail" in script
        assert "::error::" in script
        assert 'exit "${failed}"' in script

    def test_the_job_holds_the_least_permission(self, close_workflow: dict[str, Any]) -> None:
        """The job closes issues and reads pull requests, and it needs nothing more."""
        permissions = close_workflow["jobs"][self.JOB]["permissions"]
        assert permissions == {"issues": "write", "pull-requests": "read"}


class TestQualityGateIssues:
    """An open pull request keeps its own gate issue."""

    JOB = "sync-issues"

    def test_a_main_run_reads_the_state_of_the_named_pull_request(self, gate_workflow: dict[str, Any]) -> None:
        """A sweep that never reads the state cannot keep an open pull request."""
        script = job_script(gate_workflow, self.JOB)
        assert "gh pr view" in script
        assert "--json state" in script

    def test_a_main_run_keeps_the_issue_of_an_open_pull_request(self, gate_workflow: dict[str, Any]) -> None:
        """The skip is the repair of issue #2623."""
        script = job_script(gate_workflow, self.JOB)
        # The title suffix is the one marker that names the owner of an issue.
        assert "(PR #" in script
        assert '[ "${pr_state}" = "OPEN" ]' in script
        assert "continue" in script

    def test_a_pull_request_run_closes_its_own_title_only(self, gate_workflow: dict[str, Any]) -> None:
        """A pull request run matches the exact title, and a main run matches any title."""
        script = job_script(gate_workflow, self.JOB)
        assert 'mode="exact"' in script
        assert 'mode="any"' in script

    def test_a_passing_gate_still_closes_an_issue(self, gate_workflow: dict[str, Any]) -> None:
        """A guard that closes nothing leaves each repaired gate issue open."""
        assert "gh issue close" in job_script(gate_workflow, self.JOB)

    def test_the_default_scope_is_main(self, gate_workflow: dict[str, Any]) -> None:
        """A pull request run changes no issue unless the caller asks for that."""
        assert input_default(gate_workflow, "scope") == "main"

    def test_the_hold_label_input_defaults_to_hold(self, gate_workflow: dict[str, Any]) -> None:
        """A repository keeps an issue open with the default hold label, without a setting."""
        assert input_default(gate_workflow, "hold-label") == "hold"  # The default name of the hold label

    def test_a_held_issue_is_kept_before_any_close(self, gate_workflow: dict[str, Any]) -> None:
        """The hold check runs before the close call, or a held issue closes."""
        script = job_script(gate_workflow, self.JOB)  # Join the run scripts of the sync job
        assert script.index('"${issue_held}" = "true"') < script.index("gh issue close")  # The hold check comes first

    def test_an_issue_fault_keeps_a_green_run_green(self, gate_workflow: dict[str, Any]) -> None:
        """An issue API fault must not fail the gate run."""
        job = gate_workflow["jobs"][self.JOB]
        assert job["continue-on-error"] == "${{ !inputs.fail-on-error }}"
        assert input_default(gate_workflow, "fail-on-error") is False

    def test_the_job_holds_the_least_permission(self, gate_workflow: dict[str, Any]) -> None:
        """The job writes issues and reads pull requests, and it needs nothing more."""
        permissions = gate_workflow["jobs"][self.JOB]["permissions"]
        assert permissions == {"issues": "write", "pull-requests": "read"}


GH_STUB = """#!/usr/bin/env bash
echo "CALL $*" >> "${HOLD_CALL_LOG}"
case "$1 $2" in
  "issue list") cat "${HOLD_ISSUE_LIST}" ;;
  "pr view") echo "${HOLD_PR_STATE}" ;;
  "issue create") echo "https://example.invalid/issues/1" ;;
esac
"""
PASSING = '{"pytest":{"result":"success"}}'
FAILING = '{"pytest":{"result":"failure"}}'
PULL_REQUEST_TITLE = "CI: quality-gate `pytest` failed (PR #12)"
MAIN_TITLE = "CI: quality-gate `pytest` failed"
BASH = shutil.which("bash")  # Resolve the path, because Windows starts a System32 bash before PATH
JQ = shutil.which("jq")
MAIN_RUN_ENV = {
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_SHA": "0123456789abcdef0123456789abcdef01234567",
    "SCOPE": "main",
    "DEFAULT_BRANCH": "main",
    "LABELS": "bug,ci,quality-gate",
    "HOLD_LABEL": "hold",
    "DRY_RUN": "false",
    "EVENT_NAME": "push",
    "PR_NUMBER": "",
    "PR_TITLE": "",
    "HEAD_REF": "main",
    "RUN_URL": "https://example.invalid/actions/runs/1",
}
PULL_REQUEST_RUN_ENV = {
    "GITHUB_REF": "refs/pull/12/merge",
    "SCOPE": "all",
    "EVENT_NAME": "pull_request",
    "PR_NUMBER": "12",
    "PR_TITLE": "fix: stabilize the show-command test",
    "HEAD_REF": "fix/9-show-command-timing",
}


@dataclass
class HoldCase:
    """One run of the sync script, with its inputs and the calls that it must make."""

    closes: int
    creates: int
    log: str = ""
    env: dict[str, str] = field(default_factory=dict)
    results: str = PASSING
    issues: list[dict[str, Any]] = field(default_factory=list)
    pr_state: str = "MERGED"


def hold_issue(number: int, title: str, labels: list[str]) -> dict[str, Any]:
    """Build one open issue in the shape that gh issue list returns."""
    return {"number": number, "title": title, "labels": [{"name": name} for name in labels]}


HOLD_CASES = [
    pytest.param(
        HoldCase(
            closes=0,
            creates=0,
            log="Kept issue #15 open. It carries the hold label hold.",
            issues=[hold_issue(15, PULL_REQUEST_TITLE, ["hold"])],
        ),
        id="held issue stays open on a main run",
    ),
    pytest.param(
        HoldCase(
            closes=0,
            creates=0,
            log="Kept issue #15 open. It carries the hold label hold.",
            env=PULL_REQUEST_RUN_ENV,
            pr_state="OPEN",
            issues=[hold_issue(15, PULL_REQUEST_TITLE, ["hold"])],
        ),
        id="held issue stays open on a pull request run",
    ),
    pytest.param(
        HoldCase(
            closes=0, creates=0, log="Kept issue #15 open.", issues=[hold_issue(15, PULL_REQUEST_TITLE, ["Hold"])]
        ),
        id="label match ignores case",
    ),
    pytest.param(
        HoldCase(
            closes=0,
            creates=0,
            log="Kept issue #15 open. It carries the hold label keep-open.",
            env={"HOLD_LABEL": "keep-open"},
            issues=[hold_issue(15, PULL_REQUEST_TITLE, ["keep-open"])],
        ),
        id="repository name keeps a labeled issue open",
    ),
    pytest.param(
        HoldCase(
            closes=1,
            creates=0,
            log="Closed issue #15.",
            env={"HOLD_LABEL": "keep-open"},
            issues=[hold_issue(15, PULL_REQUEST_TITLE, ["hold"])],
        ),
        id="repository name replaces the default name",
    ),
    pytest.param(
        HoldCase(
            closes=1,
            creates=0,
            log="Closed issue #15.",
            env={"HOLD_LABEL": ""},
            issues=[hold_issue(15, PULL_REQUEST_TITLE, ["hold"])],
        ),
        id="empty name disables the hold",
    ),
    pytest.param(
        HoldCase(closes=1, creates=0, log="Closed issue #15.", issues=[hold_issue(15, PULL_REQUEST_TITLE, [])]),
        id="unheld issue of a merged pull request closes",
    ),
    pytest.param(
        HoldCase(
            closes=0,
            creates=0,
            log="Kept issue #15 open. Pull request #12 is still open.",
            pr_state="OPEN",
            issues=[hold_issue(15, PULL_REQUEST_TITLE, [])],
        ),
        id="unheld issue of an open pull request stays open",
    ),
    pytest.param(
        HoldCase(
            closes=0,
            creates=0,
            log="Issue #16 is open already.",
            results=FAILING,
            issues=[hold_issue(16, MAIN_TITLE, ["hold"])],
        ),
        id="failing gate with a held issue opens no new issue",
    ),
    pytest.param(
        HoldCase(closes=0, creates=0, pr_state="CLOSED", issues=[]),
        id="held issue that a person closed is not touched",
    ),
]


def run_sync_script(script: str, tmp_path: Path, case: HoldCase) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the sync script under bash with a stub gh command, and return its output and its gh calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "gh"
    stub.write_text(GH_STUB, encoding="utf-8")
    stub.chmod(0o755)
    issues = tmp_path / "issues.json"
    issues.write_text(json.dumps(case.issues), encoding="utf-8")
    calls = tmp_path / "calls.log"
    calls.write_text("", encoding="utf-8")
    script_path = tmp_path / "sync.sh"
    script_path.write_text(script, encoding="utf-8")
    env = {
        **os.environ,
        **MAIN_RUN_ENV,
        **case.env,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "RESULTS": case.results,
        "HOLD_ISSUE_LIST": str(issues),
        "HOLD_PR_STATE": case.pr_state,
        "HOLD_CALL_LOG": str(calls),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
    }
    completed = subprocess.run(
        [BASH, script_path.as_posix()], env=env, capture_output=True, text=True, timeout=60, check=False
    )
    return completed, calls.read_text(encoding="utf-8").splitlines()


@pytest.mark.skipif(
    sys.platform != "linux" or BASH is None or JQ is None,
    reason="The sync script needs bash 4 and jq, so this check runs on Linux only.",
)
class TestQualityGateHoldBehavior:
    """The sync script keeps a held issue open, and it applies the close rule to every other issue."""

    JOB = "sync-issues"

    @pytest.mark.parametrize("case", HOLD_CASES)
    def test_the_hold_decides_each_run(self, gate_workflow: dict[str, Any], tmp_path: Path, case: HoldCase) -> None:
        """Each run makes the close and create calls that the hold rules require."""
        completed, calls = run_sync_script(job_script(gate_workflow, self.JOB), tmp_path, case)
        assert completed.returncode == 0, completed.stderr
        assert sum(call.startswith("CALL issue close ") for call in calls) == case.closes
        assert sum(call.startswith("CALL issue create ") for call in calls) == case.creates
        assert case.log in completed.stdout


class TestAutoMerge:
    """The auto-merge jobs react to the correct events only."""

    def test_merge_and_dispatch_contracts_remain_unchanged(self, merge_workflow: dict[str, Any]) -> None:
        """The new dispatch path must preserve the reusable workflow safeguards."""
        inputs = merge_workflow[TRIGGERS]["workflow_call"]["inputs"]
        assert set(inputs) == {
            "label",
            "merge-method",
            "main-workflows",
            "default-branch",
            "report-orphaned-push",
        }
        assert {name: item["default"] for name, item in inputs.items()} == {
            "label": "auto-merge",
            "merge-method": "squash",
            "main-workflows": "",
            "default-branch": "main",
            "report-orphaned-push": False,
        }
        assert {name: item["type"] for name, item in inputs.items()} == {
            "label": "string",
            "merge-method": "string",
            "main-workflows": "string",
            "default-branch": "string",
            "report-orphaned-push": "boolean",
        }
        assert all(item["required"] is False for item in inputs.values())
        assert merge_workflow["jobs"]["enable-auto-merge"]["permissions"] == {
            "contents": "write",
            "pull-requests": "write",
        }
        assert merge_workflow["jobs"]["dispatch-main-workflows"]["permissions"] == {
            "actions": "write",
            "contents": "read",
        }
        enable_script = job_script(merge_workflow, "enable-auto-merge")
        assert (
            "contains(github.event.pull_request.labels.*.name, inputs.label)"
            in merge_workflow["jobs"]["enable-auto-merge"]["if"]
        )
        assert "grep -q '^\\.github/workflows/'" in enable_script
        assert "blocked=true" in enable_script
        assert "squash|merge|rebase" in enable_script
        dispatch = merge_workflow["jobs"]["dispatch-main-workflows"]
        assert dispatch["concurrency"]["cancel-in-progress"] is False
        assert dispatch["env"]["COVERAGE_CHECKS"] == "5"
        assert dispatch["env"]["COVERAGE_CHECK_INTERVAL"] == "20"

    def test_a_closed_pull_request_skips_the_merge_job(self, merge_workflow: dict[str, Any]) -> None:
        """A closed pull request cannot accept auto-merge, so the job would fail each time."""
        condition = merge_workflow["jobs"]["enable-auto-merge"]["if"]
        assert "github.event.action != 'closed'" in condition

    def test_the_dispatch_job_runs_after_a_merge_and_on_the_schedule(self, merge_workflow: dict[str, Any]) -> None:
        """A merge repairs the default branch at once, and the schedule is the backstop."""
        condition = merge_workflow["jobs"]["dispatch-main-workflows"]["if"]
        assert "github.event.pull_request.merged == true" in condition
        assert "github.event_name == 'schedule'" in condition

    def test_the_dispatch_job_looks_for_a_run_on_the_tip_commit(self, merge_workflow: dict[str, Any]) -> None:
        """The newest run on the branch can come from old data, and that answer started duplicate runs."""
        script = job_script(merge_workflow, "dispatch-main-workflows")
        assert "head_sha=${tip}" in script
        assert "gh run list" not in script

    def test_the_dispatch_job_checks_again_for_more_than_a_minute(self, merge_workflow: dict[str, Any]) -> None:
        """The old answers came in bursts of about a minute, so one answer of no run is not proof."""
        job = merge_workflow["jobs"]["dispatch-main-workflows"]
        wait = (int(job["env"]["COVERAGE_CHECKS"]) - 1) * int(job["env"]["COVERAGE_CHECK_INTERVAL"])
        assert wait >= 60
        # The checks must end well before the job times out.
        assert wait <= job["timeout-minutes"] * 60 // 2

    def test_one_dispatch_job_runs_at_a_time(self, merge_workflow: dict[str, Any]) -> None:
        """Two jobs that wait at the same time would start two runs on the newest tip."""
        concurrency = merge_workflow["jobs"]["dispatch-main-workflows"]["concurrency"]
        assert concurrency["cancel-in-progress"] is False
        assert "github.repository" in concurrency["group"]
        assert "inputs.default-branch" in concurrency["group"]

    def test_the_orphan_notice_is_opt_in(self, merge_workflow: dict[str, Any]) -> None:
        """The notice needs a push trigger, so a caller must ask for it."""
        assert input_default(merge_workflow, "report-orphaned-push") is False
        condition = merge_workflow["jobs"]["report-orphaned-push"]["if"]
        assert "inputs.report-orphaned-push" in condition
        assert "github.event_name == 'push'" in condition
        # A push that deletes a branch adds no commit.
        assert "github.event.deleted != true" in condition

    def test_the_orphan_job_writes_one_notice_for_each_commit(self, merge_workflow: dict[str, Any]) -> None:
        """A rerun must add no second copy of the notice."""
        script = job_script(merge_workflow, "report-orphaned-push")
        assert "<!-- auto-merge:orphaned-push:${PUSHED_SHA} -->" in script
        assert 'grep -qF "${marker}"' in script

    def test_the_orphan_job_skips_a_branch_with_an_open_pull_request(self, merge_workflow: dict[str, Any]) -> None:
        """An open pull request takes the push to a review, so no notice is necessary."""
        assert "--state open" in job_script(merge_workflow, "report-orphaned-push")

    def test_the_orphan_notice_names_the_recovery(self, merge_workflow: dict[str, Any]) -> None:
        """The notice gives the one command that recovers the commits."""
        script = job_script(merge_workflow, "report-orphaned-push")
        assert "git cherry-pick ${merged_head}..${PUSHED_SHA}" in script


@pytest.fixture(scope="module")
def ste_workflow() -> dict[str, Any]:
    """Parse the shared STE lint workflow."""
    return load_workflow("reusable-ste-lint.yml")


class TestSteLintBackend:
    """CI grades with the same spaCy backend as a workstation (issue #53)."""

    JOB = "ste-lint"

    def test_the_job_installs_the_grammar_extra_and_a_pinned_model(self, ste_workflow: dict[str, Any]) -> None:
        """Without the extra and the model, the linter falls back to a backend with a different score."""
        steps = ste_workflow["jobs"][self.JOB]["steps"]
        install = next(step for step in steps if "reference backend" in step["name"] and "Install" in step["name"])
        assert '"./.misthelper-devtools[grammar]"' in install["run"]
        assert '"spacy>=3.8,<3.9"' in install["run"]
        model = install["env"]["SPACY_MODEL"]
        assert model.startswith("en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/")
        assert "en_core_web_sm-3.8.0-py3-none-any.whl#sha256=" in model

    def test_the_job_stops_when_the_model_does_not_load(self, ste_workflow: dict[str, Any]) -> None:
        """The fallback has no message, so the job must load the model before it grades."""
        steps = ste_workflow["jobs"][self.JOB]["steps"]
        names = [step["name"] for step in steps]
        confirm = names.index("Confirm the reference backend")
        assert confirm < names.index("Grade the files")
        assert "spacy.load('en_core_web_sm')" in steps[confirm]["run"]
        assert "continue-on-error" not in steps[confirm]

    def test_the_template_prefers_the_spacy_backend(self) -> None:
        """The workstation reads the template, so it must select the same backend as CI."""
        template = WORKFLOWS.parents[1] / "templates" / "agent-instructions" / "ste-linter.toml"
        assert "prefer_spacy = true" in template.read_text(encoding="utf-8")
