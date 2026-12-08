"""The names in `RENAMED` have one public spelling, and no private one beside it.

The private spelling is the public one with a leading underscore. An alias would
let a caller keep importing a name that is private by convention.
`_retryable_uncertain` is the contrast: nothing outside its module reaches it, so
it stays private.
"""

from __future__ import annotations

import pytest

from merge_guard.executor import automerge_queue, merge_open_prs

# The module that defines the name, and its public spelling.
RENAMED = [
    pytest.param(merge_open_prs, "TRAIN_OWNER_LOST", id="TRAIN_OWNER_LOST"),
    pytest.param(merge_open_prs, "queue_priorities", id="queue_priorities"),
    pytest.param(merge_open_prs, "failed_head", id="failed_head"),
    pytest.param(merge_open_prs, "queue_descriptions", id="queue_descriptions"),
    pytest.param(automerge_queue, "private_directory", id="private_directory"),
]


@pytest.mark.parametrize(("module", "public"), RENAMED)
def test_a_name_has_a_public_spelling_and_no_private_one(module, public):
    private = f"_{public}"
    assert hasattr(module, public), f"{module.__name__}.{public} is missing"
    assert not hasattr(module, private), f"{module.__name__}.{private} still exists"


def test_retryable_uncertain_stays_private():
    assert hasattr(merge_open_prs, "_retryable_uncertain")
    assert not hasattr(merge_open_prs, "retryable_uncertain")
