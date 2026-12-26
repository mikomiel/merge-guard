"""The rehearsal command: its output, its refusals and that it writes nothing."""

from __future__ import annotations

import json
import os

import pytest

from merge_guard import queue_rehearsal as qr
from merge_guard.operations import OperationRefused
from merge_guard.queue_state import MAX_BYTES

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
PARK = {"reason": "renovate_major", "head": "a" * 40, "run": [None, None], "review": [None, None]}
ROW = {"active": None, "parked": {"2": PARK}, "clear_candidates": [1]}
LISTING = {"ok": True, "pull_requests": [1]}


def compact(state):
    return json.dumps(state, separators=(",", ":"))


def run(tmp_path, capsys, answers, listing=LISTING, row=ROW, extra=(), state=None):
    """Run the command on a state file with ``row``, or with the text ``state``."""
    tmp_path.chmod(0o700)
    text = state or json.dumps({"version": 1, "cursor": 0, "repositories": {"example": row}})
    state = tmp_path / "queue.json"
    state.write_text(text)
    state.chmod(0o600)
    files = {"listing": listing, "answers": answers}
    for name, content in files.items():
        (tmp_path / name).write_text(content if isinstance(content, str) else json.dumps(content))
    written = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    code = qr.main(["--state", str(state), "--repository", "example", "--from", "example",
                    "--operator", "owner", "--executor", "bot", "--now", "5", *extra,
                    "--listing", str(tmp_path / "listing"), "--answers", str(tmp_path / "answers")])
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == written
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(("answers", "message"), [
    ({"inspect": {"2": {"ok": True, "pr_state": "merged"}}}, "merged outside the queue example#2"),
    ({}, "unread example#2 REHEARSAL_ANSWER_MISSING"),
    ({"inspect": {"2": []}}, "unread example#2 CANDIDATE_ERROR:Unusable"),
], ids=["merged", "missing", "damaged"])
def test_the_command_shows_one_turn(tmp_path, capsys, answers, message):
    code, report = run(tmp_path, capsys, {"ok": True, **answers}, extra=["--marks-candidates"])
    assert code == 0 and message in report.pop("messages")[0]
    assert report == {
        "from": "example", "stopped": False, "results": [], "before": ROW,
        "after": {"active": None, "parked": {}},
        "operations": [{"operation": "mark_candidate", "pr": 1, "candidate": False}]}


def test_a_recorded_write_answer_counts(tmp_path, capsys):
    answers = {"ok": True, "mark_candidate": {"1": {"ok": False, "code": "EXAMPLE"}}}
    report = run(tmp_path, capsys, answers, extra=["--marks-candidates"])[1]
    assert report["after"]["clear_candidates"] == [1]
    assert report["messages"][-1].endswith("mark not cleared: EXAMPLE")


def test_a_row_too_deep_to_copy_is_damaged_state(tmp_path, capsys):
    deep = "[" * 700 + "]" * 700
    state = ('{"version": 1, "cursor": 0, "repositories": {"example": '
             '{"active": null, "parked": {}, "ticket_streak": ' + deep + "}}}")
    assert run(tmp_path, capsys, {"ok": True}, state=state) == (2, {"error": "AUTOMERGE_STATE_INVALID"})


def test_a_state_that_grows_above_the_limit_is_refused(tmp_path, capsys):
    # The parks fill the file almost to the limit, and the run gives each one a ``since``.
    size = len(compact({"10000": {**PARK, "reason": "ci_failed"}})) - 1
    parks = {str(n): {**PARK, "reason": "ci_failed"} for n in range(10000, 10000 + (MAX_BYTES - 200) // size)}
    state = compact({"version": 1, "cursor": 0, "repositories": {"example": {"active": None, "parked": parks}}})
    assert len(state) < MAX_BYTES
    listing = {"ok": True, "pull_requests": [int(n) for n in parks]}
    assert run(tmp_path, capsys, {"ok": True}, listing, state=state) == (2, {"error": "AUTOMERGE_STATE_FULL"})


@pytest.mark.parametrize(("listing", "answers", "row", "error"), [
    ("{", {"ok": True}, ROW, "queue_listing_unusable"),
    (LISTING, "{", ROW, "queue_answers_unusable"),
    (LISTING, {"ok": False}, ROW, "queue_answers_unusable"),
    (LISTING, {"ok": True, "inspect": []}, ROW, "queue_answers_unusable"),
    (LISTING, {"ok": True}, {}, "AUTOMERGE_STATE_INVALID"),
], ids=["listing", "not-json", "not-ok", "wrong-type", "state"])
def test_the_command_refuses_a_damaged_file(tmp_path, capsys, listing, answers, row, error):
    assert run(tmp_path, capsys, answers, listing, row) == (2, {"error": error})


@pytest.mark.parametrize("extra", [["--now", "nan"], ["--executor", ""], ["--from", "other"]])
def test_the_command_refuses_a_wrong_argument(tmp_path, capsys, extra):
    with pytest.raises(SystemExit):
        run(tmp_path, capsys, {"ok": True}, extra=extra)


def test_the_recorded_gate():
    gate = qr.RecordedGate({"consent_preserved": {"1": True}})
    assert gate.consent_preserved("example", 1, "a", "b", "c") is True
    assert gate.queue_status("example", {1: ("a", None)}, {}) == {
        "ok": False, "code": "REHEARSAL_ANSWER_MISSING"}
    assert gate.operations[0]["operation"] == "queue_status"
    for call, code in ((lambda: gate.candidates("example"), "REHEARSAL_ANSWER_MISSING"),
                       (lambda: gate.merge("example", 1, "a", "b"), "REHEARSAL_WRITE_REFUSED"),
                       (lambda: gate.refresh("example", 1, "a", "b"), "REHEARSAL_WRITE_REFUSED")):
        with pytest.raises(OperationRefused, match=code):
            call()
