"""The `ci-evidence.v1` record and the closed vocabularies around it, pinned as literals.

Every name is reached as an attribute of `merge_guard.executor.ci` and nothing is patched, so the pin
holds wherever the code behind that module lives. The records come from `evaluate_evidence` over a plain
in-memory run and jobs envelope, built with the field names and defaults the evaluator reads.
"""

from __future__ import annotations

import pytest

from merge_guard.executor import ci

HEAD, BASE, LATER = "a" * 40, "b" * 40, "d" * 40
SETTLED = "2020-01-01T00:03:22Z"
LAUNCHER = ".forgejo/workflows/checks.yml"
RUN_URL = "https://forge.example.invalid/acme/core-repo/actions/runs/7001"

RECORD_KEYS = {
    "schema", "repository", "pull_request", "base_sha", "head_sha", "required_profile",
    "observed_profiles", "accepted_profile", "result", "reason_code", "workflow_id",
    "workflow_run_id", "workflow_run_attempt", "workflow_run_conclusion", "workflow_path",
    "trusted_workflow_ref", "job_ids", "job_timings", "target_url", "observed_at",
    "retry_after_seconds", "failure_summary_available",
}
RESULTS = {"PASS", "FAIL", "NOT_RUN", "UNAVAILABLE"}
REASON_CODES = {
    "CI_NOT_ONBOARDED", "CI_LANE_HEAD_MISMATCH", "CI_RUN_MISSING", "CI_RUN_QUEUED",
    "CI_RUN_IN_PROGRESS", "CI_RUN_CANCELED", "CI_RUN_SKIPPED", "CI_RUN_TIMED_OUT", "CI_RUN_FAILED",
    "CI_BASE_STALE", "CI_HEAD_STALE", "CI_PULL_REQUEST_MISMATCH", "CI_WORKFLOW_UNTRUSTED",
    "CI_PROFILE_PENDING", "CI_PROFILE_MISSING", "CI_PROFILE_INSUFFICIENT", "CI_RESULT_AMBIGUOUS",
    "CI_API_UNAVAILABLE", "CI_RESPONSE_INVALID",
}
# The three codes that say the read itself could not be completed; an answer built on one cannot decide.
UNDECIDED = {"CI_API_UNAVAILABLE", "CI_RESPONSE_INVALID", "CI_RESULT_AMBIGUOUS"}
ANSWER_REASONS = {
    "accepted": {"GREEN", "NARROWED_RUN"},
    "rejected": {
        "CI_NOT_ONBOARDED", "CI_LANE_HEAD_MISMATCH", "CI_RUN_MISSING", "CI_RUN_QUEUED",
        "CI_RUN_IN_PROGRESS", "CI_RUN_CANCELED", "CI_RUN_SKIPPED", "CI_RUN_TIMED_OUT",
        "CI_RUN_FAILED", "CI_BASE_STALE", "CI_HEAD_STALE", "CI_PULL_REQUEST_MISMATCH",
        "CI_WORKFLOW_UNTRUSTED", "CI_PROFILE_PENDING", "CI_PROFILE_MISSING",
        "CI_PROFILE_INSUFFICIENT", "RUN_BASE_OUTSIDE_RANGE", "EVIDENCE_BINDING_MISMATCH",
        "NARROWED_POLICY_OFF", "PR_CI_NOT_GREEN",
    },
    "unknown": {
        "CI_EVIDENCE_UNAVAILABLE", "RECORDED_BASE_MISSING", "MAIN_TIP_MISSING", "RANGE_UNCLASSIFIED",
    },
}


def _run(**changes):
    """One workflow run as the evaluator reads it: the trusted event and launcher, one pull request."""
    pull = {"number": 14, "head": {"sha": HEAD}, "base": {"sha": BASE}}
    return {"id": 7001, "head_sha": HEAD, "event": "pull_request_target", "status": "completed",
            "conclusion": "success", "workflow_id": 3001, "path": LAUNCHER, "run_attempt": 1,
            "html_url": RUN_URL, "pull_requests": [pull], **changes}


def _jobs(name, conclusion):
    """The jobs envelope of that run: its one identity job."""
    job = {"id": 200, "run_id": 7001, "name": name, "status": "completed",
           "conclusion": conclusion, "started_at": "2020-01-01T00:00:00Z", "completed_at": SETTLED}
    return {"total_count": 1, "jobs": [job]}


def _evaluate(**changes):
    """`evaluate_evidence` over the lane facts of a pass, with *changes* applied.

    Every case of this file goes through here, so each reason code it gives is checked against the closed set.
    """
    facts = {"repository": "acme/core-repo", "pull_request": 14, "base_sha": BASE, "head_sha": HEAD,
             "required_profile": "checks/c1", "run": _run(), "jobs": _jobs("c1", "success"),
             "launcher_file_exists": True, "api_failure": False, "malformed_response": False,
             "observed_at": "2020-01-01T00:00:00Z"}
    record = ci.evaluate_evidence(**{**facts, **changes})
    assert record["reason_code"] is None or record["reason_code"] in ci.CI_REASON_CODES
    return record


FAILED = {"run": _run(conclusion="failure"), "jobs": _jobs("c1", "failure")}
UNCONFIGURED = {"required_profile": None, "run": None, "jobs": None}
C2_ONLY = {"jobs": _jobs("c2", "success")}

TIMING = {"id": 200, "name": "c1", "started_at": "2020-01-01T00:00:00Z",
          "completed_at": SETTLED, "duration_seconds": 202}
PASS = {
    "schema": "ci-evidence.v1", "repository": "acme/core-repo", "pull_request": 14,
    "base_sha": BASE, "head_sha": HEAD, "required_profile": "checks/c1",
    "observed_profiles": ["checks/c1"], "accepted_profile": "checks/c1", "result": "PASS",
    "reason_code": None, "workflow_id": 3001, "workflow_run_id": 7001, "workflow_run_attempt": 1,
    "workflow_run_conclusion": "success", "workflow_path": LAUNCHER, "trusted_workflow_ref": None,
    "job_ids": [200], "job_timings": [TIMING], "target_url": RUN_URL,
    "observed_at": "2020-01-01T00:00:00Z", "retry_after_seconds": None,
    "failure_summary_available": False,
}
FAIL = {**PASS, "result": "FAIL", "reason_code": "CI_RUN_FAILED", "accepted_profile": None,
        "workflow_run_conclusion": "failure", "failure_summary_available": True}
NOT_RUN = {**PASS, "result": "NOT_RUN", "reason_code": "CI_NOT_ONBOARDED", "required_profile": None,
           "observed_profiles": [], "accepted_profile": None, "workflow_id": None,
           "workflow_run_id": None, "workflow_run_attempt": None, "workflow_run_conclusion": None,
           "workflow_path": None, "job_ids": [], "job_timings": [], "target_url": None}
# A successful `checks/c2` run under a `checks/c1` requirement: the narrowed run.
UNAVAILABLE = {**PASS, "result": "UNAVAILABLE", "reason_code": "CI_PROFILE_INSUFFICIENT",
               "observed_profiles": ["checks/c2"], "accepted_profile": "checks/c2",
               "job_ids": [], "job_timings": []}


@pytest.mark.parametrize(("changes", "expected"), [
    pytest.param({}, PASS, id="PASS"),
    pytest.param(FAILED, FAIL, id="FAIL"),
    pytest.param(UNCONFIGURED, NOT_RUN, id="NOT_RUN"),
    pytest.param(C2_ONLY, UNAVAILABLE, id="UNAVAILABLE"),
])
def test_a_record_of_each_result_is_the_whole_literal_record(changes, expected):
    record = _evaluate(**changes)
    assert set(record) == RECORD_KEYS
    assert record == expected


def test_the_four_results_are_all_the_results():
    results = {_evaluate(**changes)["result"] for changes in (
        {}, FAILED, UNCONFIGURED, C2_ONLY, {"api_failure": True})}
    assert results == RESULTS


def test_the_reason_codes_are_a_closed_set():
    assert ci.CI_REASON_CODES == REASON_CODES
    assert isinstance(ci.CI_REASON_CODES, frozenset)


def test_the_answer_reasons_are_closed_and_the_answer_has_two_fields():
    assert ci.CI_ANSWER_REASONS == ANSWER_REASONS
    assert ci.CiEvidenceAnswer._fields == ("state", "reason")


ANSWER_FACTS = {"pull_request": 14, "head_sha": HEAD, "main_tip": BASE, "recorded_base": LATER,
                "narrowed_policy": True, "range_known": True}


def _status(reason, **extra):
    return {"verdict": "unavailable", "ci_evidence": {"reason_code": reason}, **extra}


NARROWED = {"verdict": "unavailable", "ci_evidence": UNAVAILABLE}
UNKNOWN_RANGE = {"verdict": "unavailable", "ci_evidence": {
    "reason_code": "CI_PROFILE_INSUFFICIENT", "workflow_run_conclusion": "success"}}


@pytest.mark.parametrize(("status", "changes", "state", "reason"), [
    pytest.param({"verdict": "green"}, {}, "accepted", "GREEN", id="green"),
    pytest.param(NARROWED, {}, "accepted", "NARROWED_RUN", id="narrowed run of the record"),
    pytest.param(NARROWED, {"head_sha": "e" * 40}, "rejected", "EVIDENCE_BINDING_MISMATCH",
                 id="narrowed run of another head"),
    pytest.param(NARROWED, {"narrowed_policy": False}, "rejected", "NARROWED_POLICY_OFF",
                 id="narrowed run without the policy"),
    pytest.param(_status("CI_BASE_STALE", run_base_proof="refused"), {}, "rejected",
                 "RUN_BASE_OUTSIDE_RANGE", id="stale base refused by the proof"),
    pytest.param({"verdict": "red", "ci_evidence": {}}, {}, "rejected", "PR_CI_NOT_GREEN",
                 id="no reason code"),
    pytest.param(None, {}, "unknown", "CI_EVIDENCE_UNAVAILABLE", id="no ci status"),
    pytest.param({"verdict": "red"}, {}, "unknown", "CI_EVIDENCE_UNAVAILABLE", id="no evidence record"),
    pytest.param(NARROWED, {"recorded_base": None}, "unknown", "RECORDED_BASE_MISSING",
                 id="narrowed run without a recorded base"),
    pytest.param(_status("CI_BASE_STALE"), {"recorded_base": None}, "unknown", "RECORDED_BASE_MISSING",
                 id="stale base without a recorded base"),
    pytest.param(_status("CI_BASE_STALE", run_base_proof="unknown"), {}, "unknown",
                 "MAIN_TIP_MISSING", id="stale base the proof could not judge"),
    pytest.param(NARROWED, {"narrowed_policy": False, "range_known": False}, "unknown",
                 "RANGE_UNCLASSIFIED", id="narrowed run of an unknown range"),
    pytest.param(UNKNOWN_RANGE, {"range_known": False}, "unknown", "RANGE_UNCLASSIFIED",
                 id="insufficient profile of an unknown range"),
])
def test_ci_evidence_answer_gives_each_answer(status, changes, state, reason):
    answer = ci.ci_evidence_answer(status, **{**ANSWER_FACTS, **changes})
    assert isinstance(answer, ci.CiEvidenceAnswer)
    assert (answer.state, answer.reason) == (state, reason)
    assert reason in ANSWER_REASONS[state]


@pytest.mark.parametrize("code", sorted(REASON_CODES))
def test_a_reason_code_is_passed_through_or_leaves_the_read_undecided(code):
    answer = ci.ci_evidence_answer(_status(code), **ANSWER_FACTS)
    assert answer == (("unknown", "CI_EVIDENCE_UNAVAILABLE") if code in UNDECIDED
                      else ("rejected", code))


@pytest.mark.parametrize(("required", "observed", "admitted"), [
    ("checks/c1", "checks/c1", False), ("checks/c1", "checks/c2", True),
    ("checks/c1", "checks/c3", False), ("checks/c2", "checks/c1", False),
    ("checks/c2", "checks/c2", False), ("checks/c2", "checks/c3", False),
    ("checks/c3", "checks/c1", False), ("checks/c3", "checks/c2", False),
    ("checks/c3", "checks/c3", False),
])
def test_only_a_narrowed_run_under_the_strongest_requirement_is_admitted(required, observed, admitted):
    evidence = {"result": "UNAVAILABLE", "reason_code": "CI_PROFILE_INSUFFICIENT",
                "required_profile": required, "observed_profiles": [observed],
                "accepted_profile": observed, "workflow_run_conclusion": "success"}
    assert ci.admits_narrowed_run(evidence) is admitted
