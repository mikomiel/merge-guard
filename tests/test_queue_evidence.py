"""The CI evidence predicates over one inspect answer, and the command that shows them."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

from merge_guard import operations
from merge_guard import queue_evidence as qe

SHA = "a" * 40
MARKS = qe.EvidenceRules(marks_candidates=True)
STALE = {"blocking_reason": "CI_BASE_STALE", "ci_run_conclusion": "success"}
GREEN = {"ci_state": "green"}
NARROW = {"blocking_reason": "CI_PROFILE_INSUFFICIENT", "ci_run_conclusion": "success"}
ACCEPTED = {"ci_review_accepted": True, "ci_run_conclusion": "success", "recorded_base_sha": SHA}
FULL = {**GREEN, "ci_accepted_profile": "checks/c1"}


@pytest.mark.parametrize(("function", "inspected", "expected"), [
    (qe.refresh_eligible, STALE, True),
    (qe.refresh_eligible, {**STALE, "blocking_reason": "PR_BASE_STALE"}, True),
    (qe.refresh_eligible, {**STALE, "blocking_reason": "PR_CI_NOT_GREEN"}, False),
    (qe.refresh_eligible, {**STALE, "ci_run_conclusion": "failure"}, False),
    *[(qe.failed_run, {"ci_state": "red", "ci_run_conclusion": c}, True)
      for c in ("failure", "cancelled", "timed_out", "action_required", "startup_failure", "start_failure")],
    (qe.failed_run, {"ci_state": "unavailable", "ci_run_conclusion": "failure"}, True),
    (qe.failed_run, {"ci_state": "pending", "ci_run_conclusion": "failure"}, False),
    (qe.failed_run, {"ci_state": "red", "ci_run_conclusion": "success"}, False),
    (qe.failed_head, {"ci_state": "red", "ci_run_conclusion": "failure"}, True),
    (qe.failed_head, {"ci_state": "pending", "ci_reason": "CI_BASE_STALE", "ci_run_conclusion": "failure"}, True),
    (qe.failed_head, {"ci_state": "pending", "ci_run_conclusion": "failure"}, False),
    (qe.failed_head, {"ci_state": "green", "ci_reason": "CI_BASE_STALE", "ci_run_conclusion": "failure"}, False),
    (qe.failed_head, {"ci_state": "pending", "ci_reason": "CI_BASE_STALE", "ci_run_conclusion": "success"}, False),
    (qe.lands_next, GREEN, True),
    (qe.lands_next, NARROW, True),
    (qe.lands_next, {**NARROW, "ci_run_conclusion": "failure"}, False),
    (qe.lands_next, {"ci_state": "pending"}, False),
    (qe.lands_next, {**GREEN, "queue_hold": True}, False),
    *[(qe.lands_next, {**GREEN, "renovate_hold": reason}, False) for reason in (
        "renovate_major", "renovate_premerge", "renovate_labels_unknown", "renovate_consent_missing")],
    (qe.lands_next, {**GREEN, "renovate_hold": "other"}, True),
    (qe.lands_next, {**GREEN, "blocking_reason": "PR_REVIEW_CHANGES_REQUESTED"}, False),
    (qe.lands_next, {**GREEN, "mergeable": False}, False),
    (qe.lands_next, {**GREEN, "mergeable": None}, True),
    (qe.approved, {"review_state": "approved"}, True),
    (qe.approved, {"latest_delegated_review_state": "APPROVED"}, True),
    (qe.approved, {"review_state": "not_approved"}, False),
    (qe.full_run_due, {"review_state": "approved", "ci_review_accepted": True}, True),
    (qe.full_run_due, {"ci_review_accepted": True}, False),
    (qe.full_run_due, {"ci_review_accepted": "true"}, True),
    (qe.evidence_unknown, {"ci_evidence_answer": "unknown", "ci_evidence_reason": "X"}, "ci_evidence_unknown:X"),
    (qe.evidence_unknown, {"ci_evidence_answer": "refused"}, None),
    (qe.evidence_unknown, {}, None),
    (qe.narrowed_run_accepted, {"ci_review_accepted": True}, True),
    (qe.narrowed_run_accepted, {"ci_review_accepted": True, **GREEN}, False),
    (qe.narrowed_run_accepted, {"ci_review_accepted": 1}, False),
    (qe.review_ready, {**GREEN, "base_sha": SHA}, True),
    (qe.review_ready, {**GREEN, "base_sha": "A" * 40}, False),
    (qe.review_ready, {**GREEN, "base_sha": None}, False),
    (qe.review_ready, {**GREEN, "base_sha": SHA, "blocking_reason": "PR_BASE_STALE"}, False),
    (qe.review_ready, {**ACCEPTED, "blocking_reason": "PR_BASE_UNVERIFIED"}, False),
    (qe.review_ready, {**ACCEPTED, "ci_state": "red", "ci_run_conclusion": "failure"}, False),
    (qe.review_ready, ACCEPTED, True),
    (qe.review_ready, {**ACCEPTED, "ci_review_accepted": False}, False),
    (qe.review_ready, {**ACCEPTED, "ci_run_conclusion": None}, False),
    (qe.review_ready, {**ACCEPTED, "recorded_base_sha": SHA + "\n"}, False),
    (qe.review_ready, {**ACCEPTED, "recorded_base_sha": 1}, False),
    (qe.review_ready, {**ACCEPTED, "blocking_reason": "PR_BASE_STALE"}, False),
    # A full run on an older base counts too, when a review accepts it.
    (qe.review_ready, {**ACCEPTED, "ci_state": "pending", "blocking_reason": "CI_BASE_STALE",
                       "ci_reason": "CI_BASE_STALE", "ci_accepted_profile": "checks/c1"}, True),
])
def test_the_predicates(function, inspected, expected):
    assert function(inspected) == expected


@pytest.mark.parametrize(("conclusion", "red", "expected"), [
    ("failure", True, True), ("success", True, True), (None, True, False), ("failure", False, False),
])
def test_a_red_renovate_head_can_be_refreshed(conclusion, red, expected):
    inspected = {**STALE, "ci_run_conclusion": conclusion}
    assert qe.refresh_eligible(inspected, red_renovate=red) == expected


@pytest.mark.parametrize(("inspected", "rules", "expected"), [
    ({}, MARKS, True),
    ({}, qe.EvidenceRules(), False),
    ({"merge_candidate": True}, MARKS, False),
    (FULL, MARKS, False),
    ({**FULL, **STALE}, MARKS, True),
    ({**FULL, "ci_state": "pending"}, MARKS, True),
    (FULL, qe.EvidenceRules(True, full_profile="other"), True),
    ({**GREEN, "ci_merge_profile": "checks/c2"}, MARKS, False),
    ({"ci_state": "pending", "ci_merge_profile": "checks/c2"}, MARKS, False),
    ({"ci_state": "red", "ci_merge_profile": "checks/c2"}, MARKS, True),
    ({**GREEN, "ci_merge_profile": "checks/c2"}, qe.EvidenceRules(True, narrowed_profile="other"), True),
])
def test_mark_needed(inspected, rules, expected):
    assert qe.mark_needed(inspected, rules) is expected


@pytest.mark.parametrize(("inspected", "red", "expected"), [
    (NARROW, False, True),
    ({**NARROW, "queue_hold": True}, False, False),
    ({**NARROW, "ci_review_accepted": True}, False, False),
    ({**NARROW, "merge_candidate": True}, False, False),
    ({**GREEN, **STALE}, False, False),
    ({**GREEN, **STALE, "ci_run_conclusion": "failure"}, False, True),
    ({**GREEN, **STALE, "ci_run_conclusion": "failure"}, True, False),
])
def test_mark_due(inspected, red, expected):
    assert qe.mark_due(inspected, MARKS, red_renovate=red) is expected


def show(tmp_path, capsys, text, *extra, name="inspected.json"):
    if name != "-":
        (tmp_path / name).write_text(text, encoding="utf-8")
        name = str(tmp_path / name)
    code = qe.main(["--inspected", name, *extra])
    out, err = capsys.readouterr()
    return code, json.loads(out), err


@pytest.mark.parametrize(("extra", "marks"), [((), False), (("--marks-candidates",), True)])
def test_the_command(tmp_path, capsys, monkeypatch, extra, marks):
    text = json.dumps({"ok": True, **NARROW})
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(text.encode())))
    expected = {name: False for name in (
        "refresh_eligible", "refresh_eligible_red_renovate", "failed_run", "failed_head", "approved",
        "narrowed_run_accepted", "review_ready")}
    expected |= {"lands_next": True, "full_run_due": True, "evidence_unknown": None,
                 "mark_needed": marks, "mark_due": marks, "mark_due_red_renovate": marks}
    assert show(tmp_path, capsys, text, *extra, name="-") == (0, expected, "")


@pytest.mark.parametrize("text", [
    "{", "[]", '{"ok": false}', '{"ok": 1}', "[" * 200_000, " " * (operations.MAX_ANSWER_BYTES + 1),
    '{"ok": true, "blocking_reason": []}', '{"ok": true, "renovate_hold": {}}',
], ids=["not-json", "not-object", "not-ok", "ok-number", "too-deep", "too-large", "list", "object"])
def test_an_unusable_answer_is_refused(tmp_path, capsys, text):
    assert show(tmp_path, capsys, text) == (
        2, {"error": "queue_inspection_unusable"}, "merge_guard_refused: queue_inspection_unusable\n")


def test_another_wrong_type_is_compared_and_not_refused(tmp_path, capsys):
    text = json.dumps({"ok": True, "ci_state": 5, "mergeable": "false", "review_state": {}, "base_sha": 7})
    assert show(tmp_path, capsys, text)[0] == 0
    # Without --marks-candidates no function reads this list.
    text = json.dumps({"ok": True, "ci_state": [], "merge_candidate": False})
    assert show(tmp_path, capsys, text)[0] == 0
    assert show(tmp_path, capsys, text, "--marks-candidates")[0] == 2


def test_a_missing_file_is_refused(tmp_path, capsys):
    assert qe.main(["--inspected", str(tmp_path / "absent")]) == 2
    assert json.loads(capsys.readouterr().out) == {"error": "queue_inspection_unusable"}
