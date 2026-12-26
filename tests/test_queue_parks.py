"""Which result parks a pull request, what ends a park, the stuck count and the command."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from merge_guard import queue_evidence as qe
from merge_guard import queue_parks as qp

A, B, C, DIGEST = "a" * 40, "b" * 40, "c" * 40, "d" * 64
GREEN = {"ci_state": "green"}
RED = {"ci_state": "red", "ci_run_conclusion": "failure"}
STALE = {"blocking_reason": "CI_BASE_STALE", "ci_run_conclusion": "success"}
BASE_STALE = {**STALE, "blocking_reason": "PR_BASE_STALE"}
NARROW = {"blocking_reason": "CI_PROFILE_INSUFFICIENT", "ci_run_conclusion": "success",
          "ci_review_accepted": True}
READY = {**GREEN, "base_sha": B}
CLAIM = {"ok": True, "claim_error": None, "claim_sha": DIGEST}
COMMENTS = {"agent_comments_pending": True, "agent_comment_review_base": A}
OLDER = {"ci_run_id": 6}


def answer(**changes):
    """An answer that changes nothing against ``record``."""
    return {"head_sha": A, "base_sha": B, "ci_run_id": 7, "ci_run_attempt": 1, **changes}


def record(reason, **changes):
    return {**qp.park_record(answer(), reason, lambda: 5), **changes}


@pytest.mark.parametrize(("reason", "extra", "inspected", "park"), [
    ("PR_QUEUE_HOLD", {}, RED, "author_hold"),
    ("PR_RENOVATE_HOLD", {"hold_reason": "renovate_major"}, {}, "renovate_major"),
    ("PR_RENOVATE_HOLD", {"hold_reason": "other"}, {}, "renovate_labels_unknown"),
    ("PR_CLAIM_UNAVAILABLE", {}, RED, "claim_unavailable"),
    ("PR_REVIEW_CHANGES_REQUESTED", {}, {}, "changes_requested"),
    ("CHANGES_REQUIRED", {}, {}, "changes_requested"),
    ("PR_NOT_MERGEABLE", {}, {}, "conflict"), ("PR_REFRESH_CONFLICT", {}, {}, "conflict"),
    ("PR_ALREADY_IN_BASE", {}, {}, "already_in_base"),
    ("REVIEW_RESULT_INVALID", {}, RED, "ci_failed"),
    ("REVIEW_RESULT_INVALID", {}, {}, "review_execution_failed"),
    ("REVIEW_INCOMPLETE", {}, {}, None),
    ("REVIEW_INCOMPLETE", {"recovery_action": "operator"}, {}, "review_execution_failed"),
    ("CI_EVIDENCE_MISSING", {}, {"ci_state": "unavailable"}, "evidence_unavailable"),
    ("CI_EVIDENCE_MISSING", {}, {"ci_state": "no_run"}, "evidence_unavailable"),
    ("CI_EVIDENCE_MISSING", {}, {"ci_state": "pending"}, None),
    *[(code, {}, {"ci_state": "unavailable"}, None)
      for code in ("CI_BASE_STALE", "PR_BASE_STALE", "CI_API_UNAVAILABLE", "CI_HEAD_STALE")],
    (None, {}, {"ci_state": "unavailable"}, None),
    ("FETCH_FAILED", {}, {"ci_state": "unavailable"}, None),
])
def test_the_park_reason_of_a_result(reason, extra, inspected, park):
    result = {"outcome": "retained", "reason": reason, **extra}
    assert qp.park_reason(result, inspected) == park
    assert qp.park_reason({**result, "outcome": "merged"}, inspected) is None


@pytest.mark.parametrize(("reason", "changes", "ends"), [
    ("renovate_ci_failed", {"head_sha": C}, True), ("renovate_ci_failed", {"ci_run_attempt": 2}, True),
    ("renovate_ci_failed", GREEN, True), ("renovate_ci_failed", {"claim_sha": DIGEST}, False),
    ("stuck", {"head_sha": C}, True), ("stuck", {**GREEN, "ci_run_id": 8}, False),
    ("claim_unavailable", CLAIM, True), ("claim_unavailable", {"ok": True}, False),
    ("ci_failed", GREEN, True), ("ci_failed", STALE, True), ("ci_failed", NARROW, True),
    ("ci_failed", {**NARROW, "ci_review_accepted": None}, False), ("ci_failed", BASE_STALE, False),
    ("ci_failed", {**GREEN, **OLDER}, False), ("ci_failed", {"ci_run_id": None}, False),
    ("ci_failed", {"ci_run_attempt": None}, False), ("ci_failed", {"ci_run_id": 8}, True),
    ("ci_failed", {"review_state": "changes_requested"}, True),
    ("changes_requested", COMMENTS, True), ("changes_requested", GREEN, False),
    ("evidence_unavailable", {"base_sha": C, **OLDER}, True),
    ("evidence_unavailable", {"ci_state": "pending"}, True), ("evidence_unavailable", BASE_STALE, True),
    ("evidence_unavailable", {**GREEN, **OLDER}, False), ("evidence_unavailable", {}, False),
    ("ci_stalled", GREEN, True), ("ci_stalled", RED, True), ("ci_stalled", BASE_STALE, True),
    ("ci_stalled", {**NARROW, "recorded_base_sha": B}, True), ("ci_stalled", {"ci_state": "pending"}, False),
    ("ci_stalled", {**RED, **OLDER}, False),
    ("mergeability_unknown", {"mergeable": True}, True), ("mergeability_unknown", {}, False),
    ("ci_run_missing", {}, True), ("ci_run_missing", {"blocking_reason": "CI_RUN_MISSING"}, False),
    ("pull_ref_stale", {"blocking_reason": "CI_RUN_MISSING"}, False),
    ("pull_ref_stale", {"blocking_reason": "CI_RUN_MISSING", "base_sha": C}, True),
    ("conflict", {"mergeable": True}, False), ("already_in_base", GREEN, False),
    ("already_in_base", {"head_sha": C}, True), ("already_in_base", {"claim_sha": DIGEST}, True),
    ("changes_requested", {**COMMENTS, "agent_comment_review_base": "x"}, False),
    ("changes_requested", {**COMMENTS, "agent_comments_pending": False}, False),
    ("ci_failed", COMMENTS, False),
    ("ci_failed", {**STALE, "ci_run_conclusion": "failure"}, False),
    ("ci_failed", {**NARROW, "ci_run_conclusion": "failure"}, False),
    ("ci_stalled", {"ci_state": "red"}, False), ("evidence_unavailable", RED, True),
    ("pull_ref_stale", {}, True),
])
def test_what_ends_a_park(reason, changes, ends):
    assert qp.parked_changed(record(reason), answer(**changes)) is ends


@pytest.mark.parametrize("inspected", [
    {**CLAIM, "ok": False}, {"ok": True, "claim_sha": DIGEST}, {**CLAIM, "claim_error": "PR_CLAIM_MISSING"},
], ids=["not-ok", "no-claim-error", "claim-error"])
def test_an_unproven_claim_keeps_the_park(inspected):
    parked = record("claim_unavailable", claim_sha=DIGEST)
    assert qp.parked_changed(parked, answer(**inspected)) is False


def test_a_damaged_blocking_reason_is_read_only_where_it_counts():
    assert qp.parked_changed(record("stuck"), answer(blocking_reason=[])) is False
    assert qp.parked_changed(record("stuck"), answer(blocking_reason=[], head_sha=C)) is True


def test_a_hold_park_is_not_ended_by_parked_changed():
    assert not qp.HOLD_PARK_REASONS & qp.REVIEW_AHEAD_RECOVERABLE_PARKS
    # Both read as changed while the hold stays, so a caller must skip hold parks.
    assert qp.parked_changed(record("author_hold"), answer(queue_hold=True, ci_run_id=8))
    assert qp.parked_changed(record("author_hold", review=[None, None]), answer(queue_hold=True))


def test_a_forge_conflict_is_released_on_the_same_head_and_another_claim_error_does_not_stop_it():
    forge = record("conflict", code="PR_NOT_MERGEABLE")
    assert qp.releases_early(forge, answer(**READY, mergeable=True))
    assert qp.releases_early(record("ci_failed"), answer(**READY, claim_error="PR_CLAIM_OTHER"))


def test_the_pages_name_what_an_adapter_must_give():
    docs = Path(__file__).resolve().parents[1] / "docs"
    pages = (docs / "queue-evidence.md").read_text() + (docs / "queue-parks.md").read_text()
    sources = Path(qe.__file__).read_text() + Path(qp.__file__).read_text()
    keys = set(re.findall(r'inspected(?:\.get\(|\[)"(\w+)"', sources))
    values = qe.RENOVATE_HOLD_REASONS | qp.CLAIM_ERROR_CODES | {
        "no_run", "changes_requested", "REQUEST_CHANGES", "PR_BASE_UNVERIFIED"}
    assert {name for name in keys | values if f"`{name}`" not in pages} == set()


def test_the_record_the_identities_and_a_forge_conflict():
    inspected = answer(latest_delegated_review_id=4, latest_delegated_review_state="REQUEST_CHANGES",
                       review_state="changes_requested", claim_sha=DIGEST)
    assert qp.park_record(inspected, "stuck", lambda: 9) == {
        "reason": "stuck", "head": A, "base": B, "run": [7, 1], "review": [4, "REQUEST_CHANGES"],
        "claim_sha": DIGEST, "since": 9}
    assert qp.park_record(inspected, "stuck", lambda: 9, code="PR_HEAD_MOVED")["code"] == "PR_HEAD_MOVED"
    assert qp.review_identity({"review_state": "changes_requested"}) == [None, "human_changes_requested"]
    assert qp.observed_run({"ci_run_id": 8}, [7, 1]) == [8, None]
    assert qp.run_regressed(record("stuck"), answer(**OLDER))
    assert not qp.run_regressed(record("stuck"), answer(head_sha=C, **OLDER))
    forge = record("conflict", code="PR_NOT_MERGEABLE")
    assert qp.parked_changed(forge, answer(mergeable=True))


@pytest.mark.parametrize(("reason", "changes", "released"), [
    ("claim_unavailable", CLAIM, True), ("claim_unavailable", {**CLAIM, "claim_sha": "d"}, False),
    ("ci_failed", READY, True), ("ci_stalled", READY, True), ("evidence_unavailable", READY, True),
    ("ci_failed", {**NARROW, "recorded_base_sha": B}, True), ("ci_failed", GREEN | {"base_sha": "x"}, False),
    *[("ci_failed", {**READY, **blocker}, False) for blocker in (
        {"pr_state": "draft"}, {"pr_state": "closed"}, {"pr_state": "merged"}, {"queue_hold": True},
        {"renovate_hold": "renovate_major"}, {"claim_error": "PR_CLAIM_MISSING"},
        {"blocking_reason": "PR_REVIEW_CHANGES_REQUESTED"}, {"review_state": "changes_requested"},
        {"mergeable": False}, OLDER)],
    ("changes_requested", {**READY, "head_sha": C}, True), ("changes_requested", READY, False),
    ("changes_requested", {**READY, "latest_delegated_review_id": 4}, True),
    ("mergeability_unknown", {**READY, "mergeable": True}, True), ("mergeability_unknown", READY, False),
    ("conflict", {**READY, "mergeable": True, "head_sha": C}, True),
    ("conflict", {**READY, "mergeable": True}, False), ("conflict", {**READY, "head_sha": C}, False),
    ("stuck", {**READY, "head_sha": C}, False), ("author_hold", READY, False),
])
def test_the_release_for_an_early_review(reason, changes, released):
    assert qp.releases_early(record(reason), answer(**changes)) is released


def test_the_tenth_pass_with_one_code_is_stuck():
    active, result = {}, {"outcome": "retained", "reason": "FETCH_FAILED"}
    assert [qp.stuck(active, result, False) for _ in range(10)] == [None] * 9 + ["FETCH_FAILED"]
    assert qp.stuck(active, result, False) == "FETCH_FAILED"
    assert qp.stuck(active, {**result, "reason": "OTHER"}, False) is None
    assert active == {"retained": ["OTHER", 1]}


@pytest.mark.parametrize(("changes", "ci_wait"), [
    ({}, True), ({"outcome": "refreshed"}, False), ({"reason": None}, False), ({"reason": "text"}, False),
    ({"reason": "REVIEW_X"}, False), ({"reason": "PR_REVIEW_X"}, False),
    *[({"reason": code}, False) for code in sorted(qp.STUCK_EXEMPT)],
])
def test_the_count_starts_again(changes, ci_wait):
    active = {"retained": ["FETCH_FAILED", 9]}
    assert qp.stuck(active, {"outcome": "retained", "reason": "FETCH_FAILED", **changes}, ci_wait) is None
    assert active == {}


def run(tmp_path, capsys, number, inspected, reason="renovate_major"):
    tmp_path.chmod(0o700)
    state, given = tmp_path / "queue.json", tmp_path / "inspected.json"
    row = {"active": None, "parked": {"2": record(reason)},
           "consented": {"2": [C, "renovate_major"]}}
    state.write_text(json.dumps({"version": 1, "cursor": 0, "repositories": {"example": row}}))
    state.chmod(0o600)
    given.write_text(inspected)
    code = qp.main(["--state", str(state), "--repository", "example", "--from", "example",
                    "--pr", str(number), "--inspected", str(given)])
    assert sorted(path.name for path in tmp_path.iterdir()) == ["inspected.json", "queue.json"]
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
@pytest.mark.parametrize(("number", "parked", "owner", "changed"), [
    (2, "renovate_consent_stale", "operator", True), (3, None, None, False)], ids=["parked", "other"])
def test_the_command_shows_one_park(tmp_path, capsys, number, parked, owner, changed):
    inspected = json.dumps(answer(ok=True, head_sha=C))
    assert run(tmp_path, capsys, number, inspected) == (0, {
        "from": "example", "pr": number, "parked": parked, "owner": owner, "changed": changed,
        "releases_early": False})


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
@pytest.mark.parametrize("inspected", ["{", '{"ok": false}', '{"ci_state": []}'],
                         ids=["not-json", "not-ok", "wrong-type"])
def test_the_command_refuses_an_unusable_answer(tmp_path, capsys, inspected):
    if "ci_state" in inspected:  # only some park reasons read it
        inspected = json.dumps(answer(ok=True, ci_state=[]))
    expected = (2, {"error": "queue_inspection_unusable"})
    assert run(tmp_path, capsys, 2, inspected, "evidence_unavailable") == expected


def test_the_command_refuses_a_missing_state_directory(tmp_path, capsys):
    given = tmp_path / "inspected.json"
    given.write_text('{"ok": true}')
    assert qp.main(["--state", str(tmp_path / "absent" / "queue.json"), "--repository", "example",
                    "--from", "example", "--pr", "2", "--inspected", str(given)]) == 2
    assert json.loads(capsys.readouterr().out) == {"error": "AUTOMERGE_STATE_DIRECTORY_UNAVAILABLE"}


@pytest.mark.parametrize("result, ends", [("PR_NOT_MERGEABLE", True), ("PR_REFRESH_CONFLICT", False)])
def test_a_forge_conflict_ends_on_the_same_head_only_with_its_recorded_code(result, ends):
    reason = qp.park_reason({"outcome": "retained", "reason": result}, answer())
    parked = qp.park_record(answer(), reason, lambda: 5, code=result if ends else None)
    later = answer(**READY, mergeable=True)
    assert (reason, qp.parked_changed(parked, later), qp.releases_early(parked, later)) == ("conflict", ends, ends)


def test_a_valid_claim_ends_the_park_of_a_claim_whatever_else_blocks():
    claim = {"ok": True, "claim_error": None, "claim_sha": DIGEST}
    for blocker in ({}, {"pr_state": "draft"}, {"mergeable": False}):
        assert qp.releases_early(record("claim_unavailable"), answer(**claim, **blocker))
