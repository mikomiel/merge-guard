"""The CI evidence rules, on synthetic runs."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from merge_guard import evidence

HEAD, BASE, OTHER = "a" * 40, "b" * 40, "c" * 40
TRUST = evidence.TrustProfile("pull_request_target", ".example/workflows/checks.yml")


def run(**changes):
    """A finished, successful run of the trusted workflow for pull request 1."""
    return {"id": 41, "status": "completed", "conclusion": "success", "event": TRUST.event,
            "path": TRUST.launcher_path, "head_sha": HEAD,
            "pull_requests": [{"number": 1, "head": {"sha": HEAD}, "base": {"sha": BASE}}],
            **changes}


def state(run=None, **changes):
    known = {"api_failure": False, "malformed_response": False, "required_profile": "full",
             "head_pushed": True, "awaiting_task_rows": False, "require_successful_run": False}
    return evidence._run_state(run=run, **{**known, **changes})


def identity(run, **changes):
    known = {"trust_profile": TRUST, "launcher_file_exists": True, "pull_request": 1,
             "base_sha": BASE, "head_sha": HEAD}
    return evidence._identity_refusal(run, **{**known, **changes})


def pull(**changes):
    return run(pull_requests=[{**run()["pull_requests"][0], **changes}])


def test_the_module_imports_only_the_standard_library():
    """A consumer that vendors a release loads this file alone, by its path."""
    tree = ast.parse(Path(evidence.__file__).read_text(encoding="utf-8"))
    names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
             for alias in node.names]
    names += ["." * node.level + (node.module or "") for node in ast.walk(tree)
              if isinstance(node, ast.ImportFrom)]
    assert names and {name.split(".")[0] for name in names} <= sys.stdlib_module_names


# The state of the run ----------------------------------------------------------------


@pytest.mark.parametrize(("found", "changes", "code", "retry"), [
    (run(), {"api_failure": True, "malformed_response": True}, "CI_API_UNAVAILABLE", None),
    (run(), {"malformed_response": True}, "CI_RESPONSE_INVALID", None),
    (None, {"head_pushed": False}, "CI_LANE_HEAD_MISMATCH", None),
    (None, {}, "CI_RUN_MISSING", 30),
    (None, {"awaiting_task_rows": True}, "CI_RESULT_AMBIGUOUS", 30),
    (None, {"awaiting_task_rows": None}, "CI_RESULT_AMBIGUOUS", None),
    (None, {"awaiting_task_rows": "yes"}, "CI_RESULT_AMBIGUOUS", None),
    (run(status="queued", conclusion=None), {}, "CI_RUN_QUEUED", 60),
    (run(status="in_progress", conclusion=None), {}, "CI_RUN_IN_PROGRESS", 30),
    (run(status="paused"), {}, "CI_RESPONSE_INVALID", None),
    (run(status=None), {}, "CI_RESPONSE_INVALID", None),
    (run(conclusion="cancelled"), {}, "CI_RUN_CANCELED", None),
    (run(conclusion="skipped"), {}, "CI_RUN_SKIPPED", None),
    (run(conclusion="timed_out"), {}, "CI_RUN_TIMED_OUT", None),
    (run(conclusion="neutral"), {"require_successful_run": True}, "CI_RESPONSE_INVALID", None),
])
def test_a_run_that_gives_no_verdict_is_named_by_its_state(found, changes, code, retry):
    answer = state(found, **changes)
    assert answer["reason_code"] == code and code in evidence.CI_REASON_CODES
    assert answer.get("retry_after_seconds") == retry
    assert "result" not in answer


def test_no_required_profile_needs_no_run():
    assert state(run(), required_profile=None) == {
        "result": "NOT_RUN", "reason_code": "CI_NOT_ONBOARDED", "run": None}


def test_a_failed_run_fails_only_when_the_run_itself_must_succeed():
    failed = run(conclusion="failure")
    assert state(failed) is None  # its identity job decides
    assert state(failed, require_successful_run=True) == {
        "result": "FAIL", "reason_code": "CI_RUN_FAILED"}


@pytest.mark.parametrize("conclusion", ["success", "neutral", "action_required", None])
def test_any_other_finished_run_is_looked_at_further(conclusion):
    assert state(run(conclusion=conclusion)) is None


def test_an_unfinished_run_gets_no_statement_about_its_workflow():
    assert state(run(status="queued", event="push"))["reason_code"] == "CI_RUN_QUEUED"


@pytest.mark.parametrize(("found", "changes", "code"), [
    (run(), {"api_failure": True, "required_profile": None}, "CI_API_UNAVAILABLE"),
    (run(), {"malformed_response": True, "required_profile": None}, "CI_RESPONSE_INVALID"),
    (None, {"required_profile": None, "head_pushed": False}, "CI_NOT_ONBOARDED"),
    (run(status="queued"), {"head_pushed": False}, "CI_LANE_HEAD_MISMATCH"),
    (run(conclusion="cancelled"), {"require_successful_run": True}, "CI_RUN_CANCELED"),
])
def test_the_first_state_that_decides_gives_the_answer(found, changes, code):
    assert state(found, **changes)["reason_code"] == code


# The identity of the run -------------------------------------------------------------


def test_the_run_of_this_exact_pull_request_is_accepted():
    assert identity(run()) is None


@pytest.mark.parametrize(("found", "changes", "code", "retry"), [
    (run(event="push"), {}, "CI_WORKFLOW_UNTRUSTED", None),
    (run(event=None), {}, "CI_WORKFLOW_UNTRUSTED", None),
    (run(path=".example/workflows/other.yml"), {}, "CI_WORKFLOW_UNTRUSTED", None),
    (run(), {"launcher_file_exists": False}, "CI_WORKFLOW_UNTRUSTED", None),
    (run(), {"launcher_file_exists": None}, "CI_WORKFLOW_UNTRUSTED", None),
    (run(pull_requests=None), {}, "CI_RESULT_AMBIGUOUS", None),
    (run(pull_requests=[]), {}, "CI_RESULT_AMBIGUOUS", None),
    (run(pull_requests=run()["pull_requests"] * 2), {}, "CI_RESULT_AMBIGUOUS", None),
    (run(pull_requests=["1"]), {}, "CI_RESPONSE_INVALID", None),
    (pull(number=2), {}, "CI_PULL_REQUEST_MISMATCH", None),
    (pull(number=None), {}, "CI_PULL_REQUEST_MISMATCH", None),
    (pull(head=None), {}, "CI_RESPONSE_INVALID", None),
    (pull(base={"sha": 7}), {}, "CI_RESPONSE_INVALID", None),
    (pull(head={"sha": OTHER}), {}, "CI_RESPONSE_INVALID", 30),
    (run(), {"head_sha": OTHER}, "CI_HEAD_STALE", 30),
    (run(), {"base_sha": OTHER}, "CI_BASE_STALE", 30),
    (run(), {"head_sha": OTHER, "base_sha": OTHER}, "CI_HEAD_STALE", 30),
])
def test_a_run_that_is_no_evidence_for_this_pull_request(found, changes, code, retry):
    answer = identity(found, **changes)
    assert answer == {"reason_code": code} | ({"retry_after_seconds": retry} if retry else {})
    assert code in evidence.CI_REASON_CODES


@pytest.mark.parametrize("unknown", ["pull_request", "base_sha", "head_sha"])
def test_an_identity_value_that_the_caller_does_not_have_is_not_compared(unknown):
    assert identity(run(), **{unknown: None}) is None


@pytest.mark.parametrize(("found", "code"), [
    (run(event="push", pull_requests=[]), "CI_WORKFLOW_UNTRUSTED"),
    (pull(number=2, head=None), "CI_PULL_REQUEST_MISMATCH"),
    (pull(head={"sha": OTHER}, base={"sha": OTHER}), "CI_RESPONSE_INVALID"),
])
def test_the_first_identity_that_does_not_match_gives_the_answer(found, code):
    assert identity(found)["reason_code"] == code
