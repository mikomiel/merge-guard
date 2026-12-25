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


# The jobs of the run -----------------------------------------------------------------

PROFILES = {"full": "ci/full", "quick": "ci/quick"}  # strongest first
NOW = "2026-01-01T01:00:00Z"
BLOCKED = {"status": "queued", "conclusion": None, "forge_status": "blocked"}


def ago(seconds):
    minutes, rest = divmod(3600 - seconds, 60)
    return f"2026-01-01T00:{minutes:02}:{rest:02}Z"


def job(name="full", **changes):
    return {"id": 5, "run_id": 41, "name": name, "status": "completed", "conclusion": "success",
            "started_at": ago(900), "completed_at": ago(301), **changes}


def jobs(*rows):
    return {"jobs": list(rows)}


def profiles(*rows):
    return evidence._profile_jobs(jobs(*rows), run(), PROFILES)


def test_only_a_row_with_the_integer_id_of_the_run_is_its_job():
    mine = job()
    others = [job(run_id=value) for value in (42, "41", 41.0, None)]
    assert evidence.run_member_rows(jobs(*others, mine, "row"), 41) == [mine]
    assert evidence.run_member_rows(jobs(job(run_id=True), job(run_id=1)), 1) == [job(run_id=1)]


@pytest.mark.parametrize(("answer", "run_id"), [
    ({"jobs": None}, 41), ({}, 41), (jobs(job()), None), (jobs(job()), 41.0),
    (jobs(job(run_id=1)), True), (jobs(job(run_id=None)), None),
])
def test_an_answer_or_a_run_without_an_identity_has_no_jobs(answer, run_id):
    assert evidence.run_member_rows(answer, run_id) == []


@pytest.mark.parametrize("conclusion", [
    "failure", "cancelled", "timed_out", "neutral", "action_required", "stale",
    "start_failure", "startup_failure",
])
def test_a_job_that_ended_without_success_ran_but_proves_nothing(conclusion):
    assert profiles(job(conclusion=conclusion))[1:] == (["ci/full"], None)


@pytest.mark.parametrize("changes", [
    {"conclusion": "skipped"}, {"conclusion": None}, {"conclusion": "unknown"},
    {"conclusion": ["success"]}, {"status": "in_progress"},
])
def test_a_job_that_did_not_run_observes_no_profile(changes):
    row = job(**changes)
    assert profiles(row) == ([row], [], None)


def test_the_successful_identity_job_names_the_accepted_profile():
    skipped, ran = job("full", conclusion="skipped"), job("quick")
    assert profiles(ran, job("lint"), skipped) == ([skipped, ran], ["ci/quick"], "ci/quick")


def test_two_identity_jobs_that_ran_are_ambiguous():
    assert profiles(job("quick"), job("full", conclusion="failure"))[1:] == (None, None)


def test_an_identity_job_of_another_run_does_not_count():
    assert profiles(job(run_id=42)) == ([], [], None)


@pytest.mark.parametrize(("required", "observed", "enough"), [
    ("ci/quick", "ci/quick", True), ("ci/quick", "ci/full", True),
    ("ci/full", "ci/quick", False), ("ci/unknown", "ci/full", False),
])
def test_a_stronger_profile_satisfies_a_weaker_one(required, observed, enough):
    assert evidence._satisfies(required, observed, PROFILES) is enough


@pytest.mark.parametrize(("started", "completed", "seconds"), [
    ("2026-01-01T00:00:00Z", "2026-01-01T00:03:22Z", 202),
    ("2026-01-01T01:00:00+01:00", "2026-01-01T00:00:05+00:00", 5),
    ("2026-01-01T00:00:00", "2026-01-01T00:03:22Z", None),
    ("2026-01-01T00:00:00", "2026-01-01T00:03:22", None),
    ("soon", "2026-01-01T00:03:22Z", None), ("", "", None),
])
def test_a_duration_needs_two_times_with_an_offset(started, completed, seconds):
    assert evidence._job_timing(job(started_at=started, completed_at=completed)) == {
        "id": 5, "name": "full", "started_at": started, "completed_at": completed,
        "duration_seconds": seconds}


def test_a_time_that_is_not_text_is_reported_as_unknown():
    timing = evidence._job_timing(job(started_at=7, completed_at=None))
    assert (timing["started_at"], timing["completed_at"], timing["duration_seconds"]) == (None,) * 3


# The time windows --------------------------------------------------------------------


def closed(*rows, now=NOW, **changes):
    return evidence._materialization_window_closed(jobs(*rows), run(**changes), now)


def test_the_newest_end_of_a_job_dates_the_window():
    assert closed(job("lint"), job("docs", completed_at=ago(900)))
    assert not closed(job("lint", completed_at=ago(300)), job("docs"))


@pytest.mark.parametrize("changes", [
    {"status": "in_progress"}, {"completed_at": None}, {"completed_at": "2026-01-01T00:00:00"},
])
def test_a_job_without_a_known_end_keeps_the_window_open(changes):
    assert not closed(job("lint"), job("docs", **changes))


def test_an_unreadable_clock_or_answer_keeps_the_window_open():
    assert not closed(job("lint"), now="later")
    assert not closed(updated_at=ago(601), now="later")
    assert not evidence._materialization_window_closed({"jobs": None}, run(updated_at=ago(601)), NOW)


@pytest.mark.parametrize(("changes", "expected"), [
    ({"updated_at": ago(601)}, True),
    ({"updated_at": ago(601), "conclusion": "failure"}, True),
    ({"updated_at": ago(600)}, False),
    ({"updated_at": ago(601), "conclusion": "action_required"}, False),
    ({"updated_at": ago(601), "status": "in_progress"}, False),
    ({}, False),
])
def test_a_run_without_jobs_is_dated_by_its_own_last_change(changes, expected):
    assert closed(**changes) is expected


@pytest.mark.parametrize(("rows", "seconds", "expected"), [
    ([job(**BLOCKED), job("lint")], 301, True),
    ([job(**BLOCKED), job("lint")], 300, False),
    ([job(**BLOCKED), job("lint", status="in_progress")], 301, False),
    ([job(**BLOCKED), job("lint", **BLOCKED)], 301, False),
    ([job("lint", **BLOCKED), job("docs")], 301, False),
    ([job(**BLOCKED)], 301, False),
    ([job(), job("lint")], 301, False),
])
def test_an_identity_job_is_stuck_when_all_others_ended_long_ago(rows, seconds, expected):
    found = run(updated_at=ago(seconds))
    assert evidence._blocked_aggregate_terminal(jobs(*rows), found, NOW, PROFILES) is expected


@pytest.mark.parametrize(("rows", "expected"), [
    ([job("lint", conclusion="failure"), job(**BLOCKED)], True),
    ([job("lint", conclusion="timed_out"), job()], True),
    ([job("lint", conclusion="cancelled"), job(**BLOCKED)], False),
    ([job("lint", conclusion="failure"), job(status="queued", forge_status="waiting")], False),
    ([job("lint", conclusion="failure"), "row"], False),
    ([], False),
])
def test_a_blocked_run_failed_when_nothing_in_it_can_still_run(rows, expected):
    assert evidence._stranded_by_failed_job(run(forge_status="blocked"), jobs(*rows)) is expected
    assert not evidence._stranded_by_failed_job(run(forge_status="running"), jobs(*rows))


# The evidence record -----------------------------------------------------------------

REPOSITORY = "example/project"
PASSED = run(updated_at=ago(601), html_url="https://forge.example/runs/41", workflow_id=3,
             run_attempt=2)


def judge(found=PASSED, answer=None, **changes):
    known = {"repository": REPOSITORY, "trust_profile": TRUST, "job_profiles": PROFILES,
             "pull_request": 1, "base_sha": BASE, "head_sha": HEAD, "required_profile": "ci/full",
             "launcher_file_exists": True, "api_failure": False, "malformed_response": False,
             "observed_at": NOW}
    return evidence.evaluate_evidence(
        run=found, jobs=jobs(job()) if answer is None else answer, **{**known, **changes})


def verdict(record):
    return record["result"], record["reason_code"], record["retry_after_seconds"]


def test_the_record_of_a_proven_commit_is_complete():
    assert judge() == {
        "schema": "ci-evidence.v1", "repository": REPOSITORY, "pull_request": 1,
        "base_sha": BASE, "head_sha": HEAD, "required_profile": "ci/full",
        "observed_profiles": ["ci/full"], "accepted_profile": "ci/full",
        "result": "PASS", "reason_code": None,
        "workflow_id": 3, "workflow_run_id": 41, "workflow_run_attempt": 2,
        "workflow_run_conclusion": "success", "workflow_path": TRUST.launcher_path,
        "trusted_workflow_ref": None, "job_ids": [5],
        "job_timings": [{"id": 5, "name": "full", "started_at": ago(900),
                         "completed_at": ago(301), "duration_seconds": 599}],
        "target_url": "https://forge.example/runs/41", "observed_at": NOW,
        "retry_after_seconds": None, "failure_summary_available": False,
    }


def test_a_failed_identity_job_fails_the_commit():
    record = judge(answer=jobs(job(conclusion="failure"), job("lint")))
    assert verdict(record) == ("FAIL", "CI_RUN_FAILED", None)
    assert record["failure_summary_available"] is True
    assert (record["observed_profiles"], record["accepted_profile"]) == (["ci/full"], None)
    assert record["job_ids"] == [5] and record["job_timings"]


@pytest.mark.parametrize(("found", "answer", "changes", "expected"), [
    (PASSED, None, {"api_failure": True}, ("UNAVAILABLE", "CI_API_UNAVAILABLE", None)),
    (PASSED, None, {"required_profile": None}, ("NOT_RUN", "CI_NOT_ONBOARDED", None)),
    (PASSED, None, {"head_pushed": False}, ("UNAVAILABLE", "CI_LANE_HEAD_MISMATCH", None)),
    (None, None, {}, ("UNAVAILABLE", "CI_RUN_MISSING", 30)),
    (None, None, {"awaiting_task_rows": True}, ("UNAVAILABLE", "CI_RESULT_AMBIGUOUS", 30)),
    (run(status="queued"), None, {}, ("UNAVAILABLE", "CI_RUN_QUEUED", 60)),
    (run(conclusion="failure"), None, {"require_successful_run": True},
     ("FAIL", "CI_RUN_FAILED", None)),
    (run(event="push"), {"jobs": None}, {}, ("UNAVAILABLE", "CI_WORKFLOW_UNTRUSTED", None)),
    (PASSED, None, {"base_sha": OTHER}, ("UNAVAILABLE", "CI_BASE_STALE", 30)),
])
def test_the_state_and_the_identity_come_before_the_jobs(found, answer, changes, expected):
    record = judge(found, answer, **changes)
    assert verdict(record) == expected
    assert (record["observed_profiles"], record["accepted_profile"], record["job_ids"],
            record["job_timings"]) == ([], None, [], [])


@pytest.mark.parametrize(("found", "changes"), [
    (PASSED, {"required_profile": None}), (PASSED, {"head_pushed": False}), (None, {}),
])
def test_a_record_that_judged_no_run_names_no_run(found, changes):
    record = judge(found, **changes)
    assert {name: record[name] for name in record if name.startswith("workflow_")} == dict.fromkeys(
        ("workflow_id", "workflow_run_id", "workflow_run_attempt", "workflow_run_conclusion",
         "workflow_path"))
    assert record["target_url"] is None


def test_a_link_that_is_not_text_is_left_out():
    assert judge(run(html_url=4))["target_url"] is None


@pytest.mark.parametrize(("answer", "code", "observed", "accepted"), [
    ({}, "CI_RESPONSE_INVALID", [], None),
    ({"jobs": "none"}, "CI_RESPONSE_INVALID", [], None),
    (jobs(job(), job("quick")), "CI_RESULT_AMBIGUOUS", [], None),
    (jobs(job("quick")), "CI_PROFILE_INSUFFICIENT", ["ci/quick"], "ci/quick"),
    (jobs(job("quick", conclusion="failure")), "CI_PROFILE_INSUFFICIENT", ["ci/quick"], None),
    (jobs(job(conclusion="cancelled")), "CI_RUN_CANCELED", ["ci/full"], None),
    (jobs(job(conclusion="timed_out")), "CI_RUN_TIMED_OUT", ["ci/full"], None),
    (jobs(job(conclusion="neutral")), "CI_RESPONSE_INVALID", ["ci/full"], None),
    (jobs(job(conclusion="skipped")), "CI_PROFILE_MISSING", [], None),
    (jobs(job(run_id=42)), "CI_PROFILE_MISSING", [], None),
])
def test_an_identity_job_without_a_verdict_makes_no_evidence(answer, code, observed, accepted):
    record = judge(answer=answer)
    assert verdict(record) == ("UNAVAILABLE", code, None)
    assert (record["observed_profiles"], record["accepted_profile"]) == (observed, accepted)
    assert record["job_ids"] == [] and code in evidence.CI_REASON_CODES
    assert record["failure_summary_available"] is False


def test_a_stronger_profile_is_enough_and_is_the_accepted_one():
    record = judge(required_profile="ci/quick")
    assert (record["result"], record["accepted_profile"]) == ("PASS", "ci/full")


def test_a_skipped_stronger_job_does_not_decide():
    record = judge(answer=jobs(job(conclusion="skipped"), job("quick")), required_profile="ci/quick")
    assert (record["result"], record["accepted_profile"]) == ("PASS", "ci/quick")


@pytest.mark.parametrize(("rows", "expected"), [
    ([job("lint", completed_at=ago(300))], ("UNAVAILABLE", "CI_PROFILE_PENDING", 30)),
    ([job("lint")], ("UNAVAILABLE", "CI_PROFILE_MISSING", None)),
    ([], ("UNAVAILABLE", "CI_PROFILE_MISSING", None)),
    ([job(status="in_progress", conclusion=None)], ("UNAVAILABLE", "CI_PROFILE_PENDING", 30)),
    ([job("quick", conclusion="skipped"), job("lint", completed_at=ago(1))],
     ("UNAVAILABLE", "CI_PROFILE_PENDING", 30)),
    ([job(conclusion="skipped"), job("lint", completed_at=ago(1))],
     ("UNAVAILABLE", "CI_PROFILE_MISSING", None)),
    ([job(**BLOCKED), job("lint")], ("FAIL", "CI_RUN_FAILED", None)),
])
def test_an_absent_identity_job_is_late_stuck_or_missing(rows, expected):
    assert verdict(judge(answer=jobs(*rows))) == expected


def test_a_run_that_is_stuck_behind_a_failed_job_fails_at_once():
    found = run(conclusion="failure", forge_status="blocked", updated_at=NOW)
    record = judge(found, jobs(job("lint", conclusion="failure"), job(**BLOCKED)))
    assert verdict(record) == ("FAIL", "CI_RUN_FAILED", None)
    assert (record["job_ids"], record["observed_profiles"]) == ([5], [])


@pytest.mark.parametrize("odd", [["full"], {"full": 1}, 7])
def test_a_value_of_another_type_makes_no_evidence_and_no_error(odd):
    """The forge's answer is data: a value that no rule knows is a refusal."""
    late = {"observed_at": "2027-01-01T00:00:00Z"}
    for rows in ([job(name=odd)], [job(conclusion=odd)], [job(name=odd, status="queued", forge_status="blocked")]):
        assert judge(answer=jobs(*rows), **late)["result"] == "UNAVAILABLE"
    assert judge(run(conclusion=odd), jobs(), **late)["reason_code"] == "CI_PROFILE_PENDING"


def test_an_identity_job_without_an_id_makes_no_evidence():
    nameless = {name: value for name, value in job().items() if name != "id"}
    assert judge(answer=jobs(nameless))["reason_code"] == "CI_RESPONSE_INVALID"


# Which run is judged ------------------------------------------------------------------


def listed(number, status="completed", conclusion="success", **changes):
    return run(id=number, status=status, conclusion=conclusion, **changes)


MOVES = {"status": "in_progress", "conclusion": None}


def number_of(found):
    return None if found is None else found["id"]


@pytest.mark.parametrize(("runs", "expected"), [
    ([listed(1), listed(3, conclusion="failure"), listed(2)], 3),
    ([listed(1), listed(2, **MOVES)], 1),
    ([listed(1), listed(2, conclusion="cancelled")], 1),
    ([listed(1, **MOVES), listed(2, conclusion="skipped")], 1),
    ([listed(1, conclusion="cancelled"), listed(2, conclusion="skipped")], 2),
    ([listed(1, status="in_progress"), listed(2, conclusion="skipped")], 1),
    ([listed(1), listed(2, status="in_progress")], 1),
    ([listed(-1)], None),
    ([], None),
    (None, None),
    ([None, "x", listed(None), listed("9"), listed(1)], 1),
])
def test_a_verdict_comes_before_a_moving_run_and_that_before_any_other(runs, expected):
    assert number_of(evidence.select_newest_run(runs)) == expected


WANTED = {"event": TRUST.event, "path": TRUST.launcher_path, "pull_request": 1}


@pytest.mark.parametrize("changes", [
    {"head_sha": OTHER},
    {"event": "push"},
    {"path": ".example/workflows/other.yml"},
    {"pull_requests": None},
    {"pull_requests": []},
    {"pull_requests": run()["pull_requests"] * 2},
    {"pull_requests": ["x"]},
    {"pull_requests": [{"number": 2}]},
])
def test_a_run_of_another_identity_is_never_chosen(changes):
    runs = [listed(1), listed(2, **changes)]
    assert number_of(evidence.select_newest_run(runs, HEAD, **WANTED)) == 1
    assert number_of(evidence.select_newest_run(runs)) == 2
    assert evidence.selection_metadata(runs, HEAD, None, **WANTED)["candidate_run_ids"] == [1]
    runs = [listed(1), listed(2, **{**MOVES, **changes})]
    assert evidence.newer_run_in_flight(runs, runs[0], HEAD, **WANTED) is None
    assert number_of(evidence.newer_run_in_flight(runs, runs[0], None)) == 2


@pytest.mark.parametrize(("newer", "expected"), [
    ([listed(6, **MOVES), listed(7, conclusion="cancelled")], 6),
    ([listed(6, **MOVES), listed(7, status="queued", conclusion=None)], 7),
    ([listed(6, conclusion="cancelled")], 6),
    ([listed(6, conclusion="timed_out")], 6),
    ([listed(6, conclusion="action_required")], 6),
    ([listed(6, conclusion="skipped")], None),
    ([listed(6, conclusion="neutral")], None),
    ([listed(6), listed(7, conclusion="failure")], None),
    ([listed(4, **MOVES)], None),
    ([listed(5, **MOVES)], None),
])
def test_a_newer_run_can_replace_one_with_a_too_weak_profile(newer, expected):
    selected = listed(5)
    assert number_of(evidence.newer_run_in_flight([selected, *newer], selected, HEAD)) == expected


@pytest.mark.parametrize("selected", [None, {}, {"id": "5"}, 5])
def test_nothing_is_newer_than_an_unknown_run(selected):
    assert evidence.newer_run_in_flight([listed(6, **MOVES)], selected, HEAD) is None


def test_the_selection_names_the_runs_it_saw_and_the_newest_verdict():
    runs = [listed(3, **MOVES), listed(2, conclusion="failure"), listed(1)]
    assert evidence.selection_metadata(runs, HEAD, runs[0]) == {
        "candidate_run_ids": [1, 2, 3], "selected_run_id": 3,
        "terminal_candidate_run_id": 2, "terminal_candidate_conclusion": "failure"}


@pytest.mark.parametrize("chosen", [None, {}, {"id": "3"}])
def test_a_selection_without_a_verdict_names_none(chosen):
    assert evidence.selection_metadata([listed(3, **MOVES)], HEAD, chosen) == {
        "candidate_run_ids": [3], "selected_run_id": None}
    assert evidence.selection_metadata(None, HEAD, chosen)["candidate_run_ids"] == []


# When the jobs are needed, and what they say about the run ------------------------------


@pytest.mark.parametrize(("changes", "expected"), [
    ({}, True),
    ({"conclusion": "failure"}, True),
    ({"conclusion": None}, True),
    ({"conclusion": "cancelled"}, False),
    ({"conclusion": "skipped"}, False),
    ({"conclusion": "timed_out"}, False),
    ({"status": "in_progress"}, False),
    ({"status": "queued", "forge_status": "blocked"}, True),
])
def test_the_jobs_are_read_only_when_they_can_decide(changes, expected):
    assert evidence.needs_jobs_fetch(run(**changes)) is expected


LEFT = {"status": "queued", "conclusion": None}


@pytest.mark.parametrize(("changes", "rows", "expected"), [
    ({}, [job()], ("completed", "success")),
    ({}, [], ("completed", "success")),
    ({}, [job(), job(**MOVES)], ("in_progress", None)),
    ({}, [job(**LEFT)], ("in_progress", None)),
    ({}, [job(), job(status="paused")], ("unknown", None)),
    ({}, [job(**MOVES), "x"], ("unknown", None)),
    ({}, [job(), job(**LEFT, forge_status="blocked")], ("completed", "success")),
    ({}, [job(), job(**LEFT, forge_status="blocked"), job(**LEFT)], ("in_progress", None)),
    ({}, [job(**LEFT, forge_status="blocked")], ("in_progress", None)),
    (LEFT, [job(), job(status="paused")], ("queued", None)),
    ({**LEFT, "forge_status": "blocked"},
     [job(conclusion="failure"), job(**LEFT, forge_status="blocked")], ("completed", "failure")),
])
def test_the_jobs_correct_the_state_of_the_run(changes, rows, expected):
    before = run(**changes)
    after = evidence.with_job_lifecycle(before, jobs(*rows))
    assert (after["status"], after["conclusion"]) == expected
    assert before == run(**changes)
    assert {**after, "status": None, "conclusion": None} == {**before, "status": None, "conclusion": None}


@pytest.mark.parametrize("answer", [None, {}, {"jobs": None}, {"jobs": {"full": job()}}])
def test_an_answer_without_jobs_leaves_the_run_as_it_is(answer):
    assert evidence.with_job_lifecycle(run(), answer) == run()


@pytest.mark.parametrize("answer", [[], [job()], "x"])
def test_a_jobs_answer_that_is_not_an_object_is_refused(answer):
    after = evidence.with_job_lifecycle(PASSED, answer)
    assert after == PASSED
    assert judge(after, answer)["reason_code"] == "CI_RESPONSE_INVALID"


# The verdict and the start of a review -------------------------------------------------


@pytest.mark.parametrize(("changes", "word"), [
    ({"result": "PASS"}, "green"),
    ({"result": "FAIL"}, "red"),
    ({"result": "NOT_RUN"}, "no_run"),
    ({"retry_after_seconds": 30}, "pending"),
    ({"retry_after_seconds": 0}, "pending"),
    ({"retry_after_seconds": None}, "unavailable"),
    ({"retry_after_seconds": True}, "unavailable"),
    ({"result": "pass"}, "unavailable"),
    ({"result": None, "retry_after_seconds": 30}, "unavailable"),
    ({"result": ["PASS"]}, "unavailable"),
    ({"result": "PASS", "pull_request": None}, "no_pr"),
    ({"result": "FAIL", "pull_request": None}, "no_pr"),
])
def test_a_record_has_one_word_for_a_status_line(changes, word):
    assert evidence.derive_verdict({"pull_request": 1, "result": "UNAVAILABLE", **changes}) == word


NARROWED = judge(answer=jobs(job(name="quick")))
STALE = judge(pull(base={"sha": OTHER}))
TIP, PROVEN = "d" * 40, "e" * 40


def answer(record, **changes):
    known = {"pull_request": 1, "head_sha": HEAD, "main_tip": TIP, "recorded_base": BASE,
             "strongest_profile": "ci/full", "narrowed_profile": "ci/quick",
             "narrowed_policy": True, "range_known": True}
    given = evidence.ci_evidence_answer(record, **{**known, **changes})
    assert given.reason in evidence.CI_ANSWER_REASONS[given.state]
    return tuple(given)


@pytest.mark.parametrize("change", [
    {"result": "PASS"}, {"reason_code": "CI_PROFILE_MISSING"}, {"required_profile": "ci/quick"},
    {"observed_profiles": ["ci/quick", "ci/full"]}, {"accepted_profile": None},
    {"workflow_run_conclusion": "failure"},
])
def test_only_a_successful_narrowed_run_is_admitted_as_one(change):
    profiles = {"strongest_profile": "ci/full", "narrowed_profile": "ci/quick"}
    assert evidence.admits_narrowed_run(NARROWED, **profiles)
    assert not evidence.admits_narrowed_run({**NARROWED, **change}, **profiles)


@pytest.mark.parametrize(("record", "changes", "expected"), [
    (judge(), {"head_sha": OTHER}, ("accepted", "GREEN")),
    (NARROWED, {}, ("accepted", "NARROWED_RUN")),
    ({**NARROWED, "base_sha": TIP}, {}, ("accepted", "NARROWED_RUN")),
    ({**NARROWED, "base_sha": PROVEN}, {"accepted_run_base": PROVEN}, ("accepted", "NARROWED_RUN")),
])
def test_a_review_can_start_on_a_green_or_a_bound_narrowed_run(record, changes, expected):
    assert answer(record, **changes) == expected


@pytest.mark.parametrize(("record", "changes"), [
    ({**NARROWED, "base_sha": PROVEN}, {}),
    ({**NARROWED, "base_sha": PROVEN}, {"run_base_proof": "unknown"}),
    ({**NARROWED, "base_sha": PROVEN}, {"run_base_proof": "refused"}),
    ({**NARROWED, "base_sha": None}, {"main_tip": None}),
    ({**NARROWED, "base_sha": "main"}, {"main_tip": "main"}),
    (NARROWED, {"pull_request": 2}), (NARROWED, {"pull_request": None}),
    ({**NARROWED, "pull_request": True}, {"pull_request": True}),
    (NARROWED, {"head_sha": OTHER}),
    ({**NARROWED, "head_sha": None}, {"head_sha": None}),
])
def test_a_narrowed_run_of_another_identity_is_rejected(record, changes):
    assert answer(record, **changes) == ("rejected", "EVIDENCE_BINDING_MISMATCH")


@pytest.mark.parametrize(("record", "changes", "expected"), [
    (NARROWED, {"narrowed_policy": False}, ("rejected", "NARROWED_POLICY_OFF")),
    (judge(answer=jobs(job(conclusion="failure"))), {}, ("rejected", "CI_RUN_FAILED")),
    (judge(run(status="queued")), {}, ("rejected", "CI_RUN_QUEUED")),
    (judge(run(status="queued")), {"run_base_proof": "refused"}, ("rejected", "CI_RUN_QUEUED")),
    (judge(answer=jobs(job(name="other"))), {"range_known": False},
     ("rejected", "CI_PROFILE_MISSING")),
    (STALE, {}, ("rejected", "CI_BASE_STALE")),
    (STALE, {"run_base_proof": "refused"}, ("rejected", "RUN_BASE_OUTSIDE_RANGE")),
    ({**NARROWED, "retry_after_seconds": 30}, {}, ("rejected", "CI_PROFILE_INSUFFICIENT")),
    ({**NARROWED, "workflow_run_conclusion": "failure"}, {"range_known": False},
     ("rejected", "CI_PROFILE_INSUFFICIENT")),
    ({**judge(), "pull_request": None}, {}, ("rejected", "PR_CI_NOT_GREEN")),
    ({**NARROWED, "reason_code": "CI_NEW_CODE"}, {}, ("rejected", "PR_CI_NOT_GREEN")),
    ({**NARROWED, "reason_code": ["CI_RUN_FAILED"]}, {}, ("rejected", "PR_CI_NOT_GREEN")),
    ({}, {}, ("rejected", "PR_CI_NOT_GREEN")),
])
def test_a_record_that_proves_too_little_is_rejected_with_its_reason(record, changes, expected):
    assert answer(record, **changes) == expected


@pytest.mark.parametrize(("record", "changes", "reason"), [
    (None, {}, "CI_EVIDENCE_UNAVAILABLE"),
    (judge(api_failure=True), {}, "CI_EVIDENCE_UNAVAILABLE"),
    (judge(malformed_response=True), {}, "CI_EVIDENCE_UNAVAILABLE"),
    (judge(answer=jobs(job(), job(name="quick", id=8))), {}, "CI_EVIDENCE_UNAVAILABLE"),
    (NARROWED, {"narrowed_policy": False, "range_known": False}, "RANGE_UNCLASSIFIED"),
    (NARROWED, {"recorded_base": None}, "RECORDED_BASE_MISSING"),
    (NARROWED, {"recorded_base": "main"}, "RECORDED_BASE_MISSING"),
    (STALE, {"recorded_base": None, "run_base_proof": "refused"}, "RECORDED_BASE_MISSING"),
    (STALE, {"run_base_proof": "unknown"}, "MAIN_TIP_MISSING"),
    ({**NARROWED, "retry_after_seconds": 30}, {"range_known": False}, "RANGE_UNCLASSIFIED"),
])
def test_a_missing_fact_does_not_refuse_the_commit(record, changes, reason):
    assert answer(record, **changes) == ("unknown", reason)


# The page ------------------------------------------------------------------------------


def test_the_page_has_one_row_for_each_code_and_for_no_other():
    page = Path(__file__).resolve().parents[1] / "docs" / "ci-evidence.md"
    rows = [line.split("|")[1] for line in page.read_text(encoding="utf-8").splitlines()
            if line.startswith("| `CI_")]
    assert sorted(row.strip(" `") for row in rows) == sorted(evidence.CI_REASON_CODES)


def test_the_page_names_each_reason_that_only_a_review_answer_has():
    page = Path(__file__).resolve().parents[1] / "docs" / "ci-evidence.md"
    rows = [line.split("|")[1:3] for line in page.read_text(encoding="utf-8").splitlines()
            if line.startswith(("| `accepted`", "| `rejected`", "| `unknown`"))]
    own = [(state, reason) for state, reasons in evidence.CI_ANSWER_REASONS.items()
           for reason in reasons - evidence.CI_REASON_CODES]
    assert sorted((state.strip(" `"), reason.strip(" `")) for state, reason in rows) == sorted(own)


def test_boolean_run_ids_are_ignored_everywhere():
    runs = [listed(True), listed(False), listed(3)]
    assert evidence.select_newest_run(runs, HEAD)["id"] == 3
    assert evidence.newer_run_in_flight(runs, {"id": True}, HEAD) is None
    meta = evidence.selection_metadata(runs, HEAD, {"id": True})
    assert meta["candidate_run_ids"] == [3]
    assert meta["selected_run_id"] is None


def test_foreign_run_id_jobs_do_not_leak_into_pending_or_blocked_checks():
    fresh_run = run(id=10, status="completed", conclusion="success", updated_at=NOW)
    foreign_identity = job(id=99, run_id=999, name="ci/full", status="completed",
                           conclusion="success", completed_at="2020-01-01T00:00:00Z")
    res = judge(fresh_run, jobs(foreign_identity))
    assert res["reason_code"] == "CI_PROFILE_PENDING"

    blocked_run = run(id=10, status="queued", conclusion=None, forge_status="blocked")
    foreign_failed = job(id=88, run_id=999, name="other", status="completed",
                         conclusion="failure", completed_at="2020-01-01T00:00:00Z")
    own_pending = job(id=11, run_id=10, name="ci/full", status="queued",
                      conclusion=None, forge_status="blocked")
    res_blocked = judge(blocked_run, jobs(foreign_failed, own_pending))
    assert res_blocked["reason_code"] == "CI_PROFILE_PENDING"
