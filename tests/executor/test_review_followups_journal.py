"""The review follow-up journal: the key of a finding, and a journal that is damaged.

The key of a finding stands for the finding and its pull request, not for the way its
text is spaced. A journal that holds a record outside its schema is refused when it is
read, and its status is unavailable: it is never reported as a journal with nothing in it.
"""

from __future__ import annotations

import pytest

from merge_guard.executor import review_followups

# `review_followups.status` as the module defines it. The fixture of this directory puts a
# wrapper in its place for the length of a test, and the wrapper fixes the root of the
# journal, so a test that names its own root reads the function here.
REAL_STATUS = review_followups.status

REPOSITORY = "acme/core-repo"
PULL_REQUEST = 7
# What `status` answers for a journal that records the pull request and holds no finding.
STATUS_RECORDED = {"state": "pending", "scope": "local", "entries": []}
# What it answers for a journal that cannot be read.
STATUS_DAMAGED = {
    "state": "unavailable",
    "scope": "local",
    "reason": "delivery journal unavailable",
}


def _finding() -> dict[str, str]:
    """A finding with the seven fields that the schema of the journal names."""
    return {
        "class": "OPTIONAL",
        "path": "src/example.py",
        "line_or_symbol": "example",
        "condition": "Repeated source lookup",
        "consequence": "An extra read per request",
        "smallest_correction": "Reuse the existing result",
        "verification": "Count the boundary reads",
    }


@pytest.fixture
def journal(tmp_path):
    """The file of a recorded delivery intent, in a private directory of its own."""
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    return review_followups.record_request(
        REPOSITORY, PULL_REQUEST, root=state / "followups"
    )


def test_a_finding_key_survives_extra_whitespace_and_differs_between_pull_requests():
    spaced = {**_finding(), "condition": "Repeated\n source    lookup"}
    key = review_followups.finding_key(REPOSITORY, PULL_REQUEST, _finding())

    assert review_followups.finding_key(REPOSITORY, PULL_REQUEST, spaced) == key
    assert review_followups.finding_key(REPOSITORY, PULL_REQUEST + 1, _finding()) != key


@pytest.mark.parametrize("part", ["entry", "source", "diagnostic"])
def test_a_damaged_journal_is_refused_and_not_reported_as_empty(journal, part):
    record = review_followups.read(journal)
    assert REAL_STATUS(REPOSITORY, PULL_REQUEST, root=journal.parent) == STATUS_RECORDED
    if part == "entry":
        record["entries"]["a" * 64] = {}
    elif part == "source":
        record["source"] = {}
    else:
        del record["diagnostic"]

    review_followups.save(journal, record)

    with pytest.raises(ValueError, match="REVIEW_FOLLOWUPS_INVALID"):
        review_followups.read(journal)
    assert REAL_STATUS(REPOSITORY, PULL_REQUEST, root=journal.parent) == STATUS_DAMAGED
