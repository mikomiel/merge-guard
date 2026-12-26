"""What a listing says, the order of the queue and the command that shows both."""

from __future__ import annotations

import io
import json
import os
from types import SimpleNamespace

import pytest

from merge_guard import operations
from merge_guard import queue_order as qo

RULES = qo.QueueRules("Operator")
ADDED = {"queue/high": {"actor": "oPERATOR", "added": True}}
HIGH, TICKET, NORMAL, LOW = qo.PRIORITY_HIGH, qo.PRIORITY_TICKET, qo.PRIORITY_NORMAL, qo.PRIORITY_LOW


def facts(labels, head="task/x", **extra):
    listed = {"labels": {"1": labels}, "head_refs": {"1": head}, **extra}
    return qo.listing_facts(listed, [1], RULES)


@pytest.mark.parametrize(("labels", "rank"), [
    ([], NORMAL), (["queue/high"], HIGH), (["queue/normal"], NORMAL), (["queue/low"], LOW),
    (["queue/high", "queue/low"], LOW), (["queue/high", "queue/normal"], NORMAL), ([7, "other"], NORMAL),
])
def test_the_priority_of_the_labels(labels, rank):
    assert facts(labels, queue_label_events={"1": ADDED}).priorities == {1: rank}


@pytest.mark.parametrize(("event", "rank", "unverified", "untrusted"), [
    (ADDED["queue/high"], HIGH, [], []), ({"actor": "bot", "added": True}, NORMAL, [], [1]),
    ({"actor": "operator", "added": False}, NORMAL, [1], []), (None, NORMAL, [1], []),
], ids=["operator", "other-actor", "removed", "unread"])
def test_who_added_the_high_label(event, rank, unverified, untrusted):
    result = facts(["queue/high"], queue_label_events={"1": {"queue/high": event}})
    assert (result.priorities[1], result.unverified, result.untrusted) == (rank, unverified, untrusted)


@pytest.mark.parametrize(("labels", "head", "renovate", "hold"), [
    (["gate/hold"], "task/x", False, "author_hold"), (["major"], "task/x", False, None),
    (["premerge", "major"], "renovate/x", True, "renovate_major"),
    (["premerge", "renovate"], "task/x", True, "renovate_premerge"),
    (["gate/hold", "major"], "renovate/x", True, "author_hold"),
    (None, "task/x", False, "hold_labels_unknown"), ([1], "task/x", False, "hold_labels_unknown"),
    (None, "renovate/x", True, "renovate_labels_unknown"),
])
def test_renovate_and_holds(labels, head, renovate, hold):
    result = facts(labels, head)
    assert (result.renovate == {1}, result.holds.get(1)) == (renovate, hold)


def test_drafts_and_a_listing_without_labels():
    result = qo.listing_facts({"drafts": [2, True, 9, "1"]}, [1, 2], RULES)
    assert (result.drafts, result.holds, result.priorities) == ({2}, {}, {1: NORMAL, 2: NORMAL})


@pytest.mark.parametrize(("row", "order"), [
    ({}, [5, 4, 1, 2, 3]),
    ({"agent_streak": 3}, [5, 4, 2, 1, 3]),
    ({"normal_streak": 5}, [5, 4, 3, 1, 2]),
    ({"ticket_streak": 3}, [5, 1, 2, 4, 3]),
    ({"ticket_streak": "3"}, [5, 4, 1, 2, 3]),
], ids=["plain", "renovate-slot", "low-slot", "ticket-slot", "damaged-streak"])
def test_the_slots(row, order):
    priorities = {1: NORMAL, 2: NORMAL, 3: LOW, 4: TICKET, 5: HIGH}
    assert qo.slot_order([1, 2, 3, 4, 5], {2}, row, priorities, RULES) == order


@pytest.mark.parametrize(("cursor", "order"), [(2, [4, 3, 1, 2]), (9, [4, 1, 2, 3])],
                         ids=["known", "unknown"])
def test_the_rotation_stays_inside_each_priority(cursor, order):
    assert qo.rotating_order([1, 2, 3, 4], cursor, {4: HIGH}) == order


def test_the_repositories_rotate():
    assert qo.rotate_repositories(["a", "b", "c"], 4) == (["b", "c", "a"], 2)
    assert qo.rotate_repositories([], 4) == ([], 4)


@pytest.mark.parametrize("value", ["", None, 7])
def test_the_rules_need_an_operator(value):
    with pytest.raises(ValueError):
        qo.QueueRules(value)


def show(tmp_path, capsys, listing, name="listing.json"):
    tmp_path.chmod(0o700)
    if name != "-":
        (tmp_path / name).write_text(listing, encoding="utf-8")
        name = str(tmp_path / name)
    code = qo.main(["--state", str(tmp_path / "queue.json"), "--repository", "example", "--from",
                    "example", "--operator", "operator", "--listing", name])
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
@pytest.mark.parametrize(("count", "deep"), [(15, False), (16, True)])
def test_the_command_marks_and_withholds(tmp_path, capsys, monkeypatch, count, deep):
    # Numbers from 101 are not flowing: Renovate, staging, draft and held.
    numbers = [*range(1, count + 1), 101, 102, 103, 104]
    listing = json.dumps({
        "ok": True, "pull_requests": numbers, "drafts": [103],
        "head_refs": {"101": "renovate/x", "102": "mq/main/staging-1"},
        "labels": {**{str(n): [] for n in numbers}, "1": ["queue/low"], "104": ["gate/hold"]}})
    park = {"reason": "stuck", "head": "a" * 40, "run": [None, None], "review": [None, None]}
    state = json.dumps({"version": 1, "cursor": 0, "repositories": {
        "example": {"active": None, "parked": {"101": park}}}})
    (tmp_path / "queue.json").write_text(state)
    (tmp_path / "queue.json").chmod(0o600)
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(listing.encode())))
    code, result = show(tmp_path, capsys, listing, "-")
    assert (code, result["from"], result["deep"], len(result["order"])) == (0, "example", deep, len(numbers))
    assert result["order"][-1] == {
        "pr": 1, "priority": LOW, "effective": LOW, "renovate": False, "draft": False,
        "hold": None, "parked": None, "withheld": deep}
    assert [item["pr"] for item in result["order"]][-3:] == [104, 101, 1]
    assert result["order"][-2]["parked"] == "stuck"
    assert (tmp_path / "queue.json").read_text() == state


@pytest.mark.parametrize("listing", [
    "{", "[]", '{"ok": false, "pull_requests": []}', '{"ok": true, "pull_requests": 1}',
    '{"ok": true, "pull_requests": ["1"]}', '{"ok": true, "pull_requests": [true]}',
    "[" * 200_000, " " * (operations.MAX_ANSWER_BYTES + 1),
], ids=["not-json", "not-object", "not-ok", "not-list", "text", "bool", "too-deep", "too-large"])
def test_an_unusable_listing_is_refused(tmp_path, capsys, listing):
    assert show(tmp_path, capsys, listing) == (2, {"error": "queue_listing_unusable"})


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_a_damaged_state_is_refused(tmp_path, capsys):
    (tmp_path / "queue.json").write_text("{")
    (tmp_path / "queue.json").chmod(0o600)
    assert show(tmp_path, capsys, '{"ok": true}') == (2, {"error": "AUTOMERGE_STATE_INVALID"})
