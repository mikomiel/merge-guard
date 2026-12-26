"""The prepare step of one queue row, the candidate marks, stop codes and failure records."""

from __future__ import annotations

import pytest

from merge_guard import queue_prepare as qp
from merge_guard.operations import OperationRefused
from merge_guard.queue_evidence import EvidenceRules
from merge_guard.queue_order import ListingFacts
from merge_guard.queue_state import QueueStateError
from merge_guard.queue_turn import RepositoryTurn, TurnRules, failure_record

A = "a" * 40


class Gate:
    """One answer for each operation. An exception as the answer is raised."""

    def __init__(self, answer=None):
        self.answer, self.calls = answer or {"ok": True}, []

    def inspect(self, repository, pull_request):
        self.calls.append(pull_request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def mark_candidate(self, repository, pull_request, candidate):
        return self.inspect(repository, pull_request)


def turn(answer=None, marks=True):
    rules = TurnRules(EvidenceRules(marks), executor_login="bot")
    return RepositoryTurn("example", Gate(answer), lambda: 9, rules)


def park(reason, **extra):
    return {"reason": reason, "head": A, "run": [None, None], "review": [None, None], **extra}


@pytest.mark.parametrize(("reason", "answer", "warning"), [
    ("renovate_major", {"ok": True, "pr_state": "merged", "merged_by": "bot"}, "outside the queue"),
    (None, {"ok": True, "pr_state": "merged", "merged_by": "bot"}, None),
    (None, {"ok": True, "pr_state": "merged", "merged_by": "other"}, "example#2 by other"),
    (None, {"ok": True, "pr_state": "merged"}, "example#2 by unknown"),
    ("renovate_major", {"ok": True, "pr_state": "closed"}, None),
    ("renovate_major", {"ok": False, "code": "EXAMPLE"}, "unread example#2 EXAMPLE"),
    ("renovate_major", {"ok": False, "code": "INTERNAL_ERROR"}, "unread example#2 INTERNAL_ERROR"),
    ("renovate_major", OSError(), "unread example#2 CANDIDATE_ERROR:OSError"),
])
def test_a_departed_renovate_hold_or_consent(caplog, reason, answer, warning):
    parked = {"2": park(reason)} if reason else {}
    row = {"active": None, "parked": {**parked, "3": park(reason or "stuck")},
           "consented": {"2": [A, "renovate_major"], "3": [A, "renovate_major"]}}
    one = turn(answer)
    qp.note_bypass(one, row, [3])
    assert one.gate.calls == [2] and row["consented"] == {"3": [A, "renovate_major"]}
    assert one.summary["results"] == []  # also a stop code of this read is only logged
    assert (warning in caplog.text) if warning else not caplog.text


def test_prepare_row_drops_what_left_the_listing_and_reclassifies():
    row = {"active": {"pr": 9}, "parked": {
        "1": park("ci_failed"), "2": park("ci_failed", since=3), "4": park("stuck")}}
    facts, saved = ListingFacts({2}, set(), {}, {}, {}, [], []), []
    assert qp.prepare_row(turn(), row, facts, [1, 2], open_prs={1, 2}, save=lambda: saved.append(1)) is False
    assert row == {"active": None, "parked": {
        "1": park("ci_failed", since=9), "2": park("renovate_ci_failed", since=3)}}
    row["active"] = {"pr": 1}
    qp.prepare_row(turn(), row, facts, [1, 2], open_prs={1, 2}, save=lambda: saved.append(1))
    assert row["active"] == {"pr": 1} and len(saved) == 2
    stopped = turn()
    assert stopped.record({"pr": 1, "reason": "INTERNAL_ERROR"}) is True
    assert qp.prepare_row(stopped, row, facts, [], open_prs=set(), save=pytest.fail) is True
    assert row["active"] == {"pr": 1}


@pytest.mark.parametrize(("answer", "marks", "left", "calls"), [
    ({"ok": True}, True, None, [1]),
    ({"ok": False, "code": "EXAMPLE"}, True, [1], [1]),
    (OSError(), True, [1], [1]),
    (OSError(), False, None, []),
], ids=["cleared", "refused", "raised", "no-marks"])
def test_the_marks_that_wait(answer, marks, left, calls):
    # 2 is active and 3 is closed: neither needs a write.
    row = {"active": {"pr": 2}, "parked": {}, "clear_candidates": [1, 2, 3]}
    one, saved = turn(answer, marks), []
    qp.flush_candidate_clears(one, row, open_prs={1, 2}, save=lambda: saved.append(1))
    assert (row.get("clear_candidates"), one.gate.calls) == (left, calls)
    assert len(saved) == (3 if left is None else 2)
    qp.flush_candidate_clears(one, {"active": None}, open_prs={1}, save=pytest.fail)


def test_one_mark_is_cleared_only_when_it_can_be_there():
    one = turn()
    assert qp.clear_candidate(one, 1, {}) and one.gate.calls == []
    assert qp.clear_candidate(one, 1, {}, marked=True)
    assert qp.clear_candidate(one, 2, {"merge_candidate": True}) and one.gate.calls == [1, 2]
    with pytest.raises(QueueStateError):
        qp.clear_candidate(turn(QueueStateError("AUTOMERGE_STATE_FULL")), 1)


def test_the_failure_record_and_the_stop_codes():
    refused = OperationRefused("EXAMPLE", claim_error="PR_CLAIM_MISSING")
    assert failure_record(1, refused) == {
        "pr": 1, "outcome": "retained", "reason": "EXAMPLE", "claim_error": "PR_CLAIM_MISSING"}
    for other in ("other", [], {}):
        assert "claim_error" not in failure_record(1, OperationRefused("EXAMPLE", claim_error=other))
    assert failure_record(1, KeyError())["reason"] == "CANDIDATE_ERROR:KeyError"
    with pytest.raises(QueueStateError):
        failure_record(1, QueueStateError("AUTOMERGE_STATE_FULL"))
    one = turn()
    assert one.record({"pr": 1, "reason": "EXAMPLE"}) is False
    assert one.record({"pr": 2, "reason": "INTERNAL_ERROR"}) is True
    assert one.summary["authority_integrity_failed"] is True
    assert [r.get("authority_integrity_failed") for r in one.summary["results"]] == [None, True]
