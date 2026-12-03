"""The executor, the closed-batch guard and the hidden-owner close name the same lost readings.

The executor retires a v2 family once the selected owner run has read as lost for
the CI start window, when its inspection reads the owner PR as open, no merge is
journaled and every member is still in the open-PR listing. It closes the family
as `TRAIN_OWNER_CI_LOST: <code>` (`merge_open_prs.TRAIN_OWNER_LOST`). The train
module holds two more decisions on the same readings. The closed-batch guard
decides a later build of the same heads on the same base for a proven closed
owner (`train._TRAIN_LOST_OWNER_REASONS` plus the non-strict `CI_RUN_FAILED`
branch), and `train._open_hidden_owner` accepts exactly those close reasons
(`train._TRAIN_OWNER_LOST_CLOSE_RE`). The three decisions differ. The readings
they name must not: a code that one of them misses makes the answers disagree.

Each decision keeps its own constant, so the tests below tie the three together.

The checks are bounded to their inputs: the registered reason codes
(`ci.CI_REASON_CODES`) and one well-formed code outside that registry. A code
that only the pattern spells out, and no registry or executor set names, is not
discovered. The guard is read through its two constants and is not driven: no
test here calls `_train_closed_batch_guard`, so a branch added to its lost
predicate outside the constants is not discovered either. The constants must
also keep their split: `CI_RUN_FAILED` is the non-strict reading and stays out
of the unconditional set, so a strict terminal red whose base failure matches
still parks.
"""

from __future__ import annotations

import re

from merge_guard.executor import ci, merge_open_prs, train

# A reason code that the executor does not retire and the pattern does not accept.
_NOT_LOST = "CI_RUN_IN_PROGRESS"
# Well-formed for the pattern, and registered nowhere.
_UNREGISTERED = "CI_RUN_UNREGISTERED"
# The one lost reading that a strict terminal red can also carry.
_NON_STRICT = "CI_RUN_FAILED"


def _guard_lost_readings() -> frozenset[str]:
    """The readings the guard can treat as lost: its unconditional set and the non-strict one."""
    return train._TRAIN_LOST_OWNER_REASONS | {train._TRAIN_NONSTRICT_RED_REASON}


def _guard_split_drift() -> set[str]:
    """Readings the guard's two constants misplace.

    `CI_RUN_FAILED` is the non-strict reading: `_TRAIN_NONSTRICT_RED_REASON`
    names it and the unconditional set does not hold it. A strict terminal red
    whose base failure matches parks, and in that set it would return to serial.
    """
    named = {train._TRAIN_NONSTRICT_RED_REASON} - {_NON_STRICT}
    held = {_NON_STRICT} & train._TRAIN_LOST_OWNER_REASONS
    return named | held


def _guard_versus_executor() -> set[str]:
    """Readings only one of the two sides treats as lost."""
    return set(_guard_lost_readings() ^ merge_open_prs.TRAIN_OWNER_LOST)


def _close_pattern_accepts(code: str) -> bool:
    """Whether `_open_hidden_owner` would read this lost-run close reason as a lost owner."""
    return train._TRAIN_OWNER_LOST_CLOSE_RE.fullmatch(f"TRAIN_OWNER_CI_LOST: {code}") is not None


def _close_pattern_versus_executor() -> list[str]:
    """Registered reason codes the close pattern and the executor disagree on."""
    return sorted(
        code
        for code in ci.CI_REASON_CODES
        if _close_pattern_accepts(code) != (code in merge_open_prs.TRAIN_OWNER_LOST)
    )


def test_guard_and_executor_treat_the_same_readings_as_lost() -> None:
    assert _guard_versus_executor() == set()


def test_the_guard_keeps_the_non_strict_reading_out_of_its_unconditional_set() -> None:
    assert _guard_split_drift() == set()


def test_close_pattern_accepts_the_executors_lost_codes_and_no_other_registered_code() -> None:
    assert _close_pattern_versus_executor() == []


def test_close_pattern_rejects_a_well_formed_code_outside_the_registry() -> None:
    """The pattern check walks `ci.CI_REASON_CODES`; this one covers a reason it never visits."""
    assert _UNREGISTERED not in ci.CI_REASON_CODES
    assert _UNREGISTERED not in merge_open_prs.TRAIN_OWNER_LOST
    assert not _close_pattern_accepts(_UNREGISTERED)


def test_every_executor_lost_code_is_a_registered_reason_code() -> None:
    """Discovery control: the pattern check walks `ci.CI_REASON_CODES`, so a lost code outside it is unchecked."""
    assert merge_open_prs.TRAIN_OWNER_LOST
    assert merge_open_prs.TRAIN_OWNER_LOST <= ci.CI_REASON_CODES
    assert _NOT_LOST in ci.CI_REASON_CODES
    assert _NOT_LOST not in merge_open_prs.TRAIN_OWNER_LOST


def test_a_reading_dropped_from_the_guard_is_reported(monkeypatch) -> None:
    kept = train._TRAIN_LOST_OWNER_REASONS - {"CI_RUN_SKIPPED"}
    monkeypatch.setattr(train, "_TRAIN_LOST_OWNER_REASONS", kept)
    assert _guard_versus_executor() == {"CI_RUN_SKIPPED"}


def test_a_non_strict_reading_moved_into_the_unconditional_set_is_reported(monkeypatch) -> None:
    moved = train._TRAIN_LOST_OWNER_REASONS | {_NON_STRICT}
    monkeypatch.setattr(train, "_TRAIN_LOST_OWNER_REASONS", moved)
    assert _guard_split_drift() == {_NON_STRICT}
    assert _guard_versus_executor() == set()  # the union check alone stays silent


def test_the_guards_two_constants_swapped_are_reported(monkeypatch) -> None:
    swapped = (train._TRAIN_LOST_OWNER_REASONS - {"CI_RUN_CANCELED"}) | {_NON_STRICT}
    monkeypatch.setattr(train, "_TRAIN_LOST_OWNER_REASONS", swapped)
    monkeypatch.setattr(train, "_TRAIN_NONSTRICT_RED_REASON", "CI_RUN_CANCELED")
    assert _guard_split_drift() == {"CI_RUN_CANCELED", _NON_STRICT}
    assert _guard_versus_executor() == set()  # the union is unchanged


def test_a_code_the_pattern_does_not_accept_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(merge_open_prs, "TRAIN_OWNER_LOST", merge_open_prs.TRAIN_OWNER_LOST | {_NOT_LOST})
    assert _close_pattern_versus_executor() == [_NOT_LOST]


def test_a_code_only_the_pattern_accepts_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(merge_open_prs, "TRAIN_OWNER_LOST", merge_open_prs.TRAIN_OWNER_LOST - {"CI_RUN_FAILED"})
    assert _close_pattern_versus_executor() == ["CI_RUN_FAILED"]


def test_a_broadened_close_pattern_is_reported(monkeypatch) -> None:
    broad = re.compile(r"TRAIN_OWNER_CI_LOST: CI_RUN_[A-Z_]+\Z")
    monkeypatch.setattr(train, "_TRAIN_OWNER_LOST_CLOSE_RE", broad)
    assert _close_pattern_accepts(_UNREGISTERED)
