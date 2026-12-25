"""The checked wrapper of the gate operations: what reaches the adapter and what returns."""

from __future__ import annotations

import pytest

from merge_guard.operations import CheckedOperations
from merge_guard.policy import Unusable

HEAD, BASE, OLD = "a" * 40, "b" * 40, "c" * 40
#: One good call of each operation.
CALLS = {
    "candidates": ("example",),
    "inspect": ("example", 1),
    "consent_preserved": ("example", 1, OLD, HEAD, BASE),
    "merge": ("example", 2, HEAD, BASE),
    "refresh": ("a-1.b--c", 3, HEAD, BASE),
    "mark_candidate": ("example", 4, False),
    "queue_status": ("example", {5: (HEAD, None)}, {"5": [HEAD, "queued"]}),
}
RECORDS = [name for name in CALLS if name != "consent_preserved"]


class Gate:
    def __init__(self, answer=None, **members):
        self.calls = []
        self.answer = {"ok": True} if answer is None else answer
        for name in CALLS:
            setattr(self, name, self._member(name))
        for name, member in members.items():
            setattr(self, name, member)

    def _member(self, name):
        def call(*arguments):
            self.calls.append((name, arguments))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        return call


@pytest.mark.parametrize("name", CALLS)
@pytest.mark.parametrize("absent", [True, False])
def test_a_member_that_is_absent_or_not_callable_is_refused(name, absent):
    gate = Gate(**{name: "text"})
    if absent:
        delattr(gate, name)
    with pytest.raises(Unusable) as refused:
        CheckedOperations(gate)
    assert str(refused.value) == f"operations_incomplete: {name}"
    assert gate.calls == []


def test_all_absent_members_are_named_in_order():
    with pytest.raises(Unusable) as refused:
        CheckedOperations(object())
    assert str(refused.value) == "operations_incomplete: " + ", ".join(sorted(CALLS))


@pytest.mark.parametrize("name", CALLS)
def test_the_arguments_arrive_in_their_order(name):
    gate = Gate()
    getattr(CheckedOperations(gate), name)(*CALLS[name])
    assert gate.calls == [(name, CALLS[name])]


BAD = [
    *[(name, 0, value, "repository")
      for name in CALLS for value in ("", "A", "../x", ".x", "x.", None)],
    *[(name, 1, value, "pull request")
      for name in CALLS if name not in ("candidates", "queue_status")
      for value in (0, -1, True, "1")],
    *[("queue_status", 1, {value: (HEAD, None)}, "pull request") for value in (0, -1, True, "1")],
    *[(name, position, value, label)
      for name, position, label in (
          ("consent_preserved", 2, "consented head"), ("consent_preserved", 3, "expected head"),
          ("consent_preserved", 4, "expected base"), ("merge", 2, "expected head"),
          ("merge", 3, "expected base"), ("refresh", 2, "expected head"),
          ("refresh", 3, "expected base"))
      for value in ("a" * 39, "g" * 40, None)],
    ("mark_candidate", 2, 1, "candidate"),
    ("queue_status", 1, None, "descriptions"), ("queue_status", 1, [5], "descriptions"),
]


@pytest.mark.parametrize(("name", "position", "value", "label"), BAD)
def test_unusable_input_does_not_reach_the_adapter(name, position, value, label):
    gate = Gate()
    arguments = list(CALLS[name])
    arguments[position] = value
    with pytest.raises(Unusable) as refused:
        getattr(CheckedOperations(gate), name)(*arguments)
    assert str(refused.value) == f"operations_input_unusable: {label}"
    assert gate.calls == []


def test_queue_status_without_descriptions_still_checks_the_key():
    gate = Gate()
    with pytest.raises(Unusable):
        CheckedOperations(gate).queue_status("A", {}, {})
    assert gate.calls == []


def test_an_upper_case_sha_arrives_in_lower_case():
    gate = Gate()
    CheckedOperations(gate).consent_preserved("example", 1, OLD.upper(), HEAD.upper(), BASE.upper())
    assert gate.calls == [("consent_preserved", CALLS["consent_preserved"])]


@pytest.mark.parametrize("name", RECORDS)
@pytest.mark.parametrize("answer", [
    [], {}, {"ok": 1}, {"ok": False}, {"ok": False, "code": ""}, {"ok": False, "code": 1},
])
def test_an_unreadable_answer_is_unusable(name, answer):
    with pytest.raises(Unusable) as refused:
        getattr(CheckedOperations(Gate(answer)), name)(*CALLS[name])
    assert str(refused.value) == f"operations_answer_unusable: {name}"


def test_no_answer_is_unusable():
    checked = CheckedOperations(Gate(merge=lambda *arguments: None))
    with pytest.raises(Unusable):
        checked.merge(*CALLS["merge"])


@pytest.mark.parametrize("answer", [
    {"ok": True, "extra": [1]}, {"ok": False, "code": "example_refused", "extra": None},
])
def test_a_proper_answer_returns_as_a_copy_with_all_keys(answer):
    original = dict(answer)
    result = CheckedOperations(Gate(answer)).inspect("example", 1)
    assert result == original
    result["ok"] = None
    assert answer == original


@pytest.mark.parametrize("name", CALLS)
def test_an_exception_of_the_adapter_passes(name):
    error = OSError("no answer")
    with pytest.raises(OSError) as raised:
        getattr(CheckedOperations(Gate(error)), name)(*CALLS[name])
    assert raised.value is error


@pytest.mark.parametrize(("answer", "preserved"), [
    (True, True), (False, False), (1, False), ("yes", False), ({"ok": True}, False),
])
def test_consent_is_preserved_only_for_true(answer, preserved):
    checked = CheckedOperations(Gate(answer))
    assert checked.consent_preserved(*CALLS["consent_preserved"]) is preserved
