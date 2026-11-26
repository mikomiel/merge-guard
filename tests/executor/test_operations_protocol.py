"""The operations protocol: what the `--automerge` path requires of its host.

`ExecutorOperations` names the methods that the executor calls on the object that
`operations_factory` returns and that the protocol requires. `review`,
`retry_review_followups` and `rerun_lost` are optional facets of the same object,
so the protocol does not list them. A fake of the executor tests that serves
every required name satisfies the protocol structurally.
"""

from __future__ import annotations

import inspect
import typing

import pytest
from test_merge_open_prs import _MarkingTrainGate

from merge_guard.executor.ports import ExecutorOperations, OperationsFactory

# The methods that the protocol requires.
REQUIRED = frozenset({
    "merge", "refresh", "inspect", "consent_preserved", "candidates", "mark_candidate",
    "queue_status", "train_inspect", "train_build", "train_member_merge", "train_close",
})
# The methods that the executor also calls on the same object. They are optional
# facets, not members of the protocol.
OPTIONAL = ("review", "retry_review_followups", "rerun_lost")


def _members(protocol: type) -> set[str]:
    """The public methods that *protocol* declares, read from its own namespace."""
    return {name for name, value in vars(protocol).items()
            if not name.startswith("_") and callable(value)}


def _stub(without: str | None = None) -> object:
    """An object with the required methods and no other, less the one that *without* names."""
    methods = {name: lambda self, *arguments: None for name in REQUIRED if name != without}
    return type("Stub", (), methods)()


def _fake() -> _MarkingTrainGate:
    """The one fake of the suite that serves every required method."""
    return _MarkingTrainGate({"core-repo": [1]})


def test_the_protocol_requires_exactly_these_methods():
    assert _members(ExecutorOperations) == REQUIRED


@pytest.mark.parametrize("name", OPTIONAL)
def test_an_optional_facet_is_not_a_member_of_the_protocol(name):
    assert name not in _members(ExecutorOperations)
    assert not hasattr(ExecutorOperations, name)


def test_an_object_with_only_the_required_methods_satisfies_the_protocol():
    assert isinstance(_stub(), ExecutorOperations)
    assert not any(hasattr(_stub(), name) for name in OPTIONAL)


@pytest.mark.parametrize("name", sorted(REQUIRED))
def test_an_object_without_a_required_method_does_not_satisfy_the_protocol(name):
    assert not isinstance(_stub(without=name), ExecutorOperations)


def test_a_fake_of_the_suite_satisfies_the_protocol():
    assert isinstance(_fake(), ExecutorOperations)


@pytest.mark.parametrize("name", sorted(REQUIRED))
def test_a_fake_method_takes_the_arguments_that_the_protocol_declares(name):
    """The executor passes each argument by position, so the fake must accept that many."""
    declared = inspect.signature(getattr(ExecutorOperations, name))
    served = inspect.signature(getattr(_fake(), name))
    served.bind(*[None] * (len(declared.parameters) - 1))  # the protocol's `self` is no argument


def test_the_factory_takes_no_argument_and_returns_the_operations():
    assert typing.get_args(OperationsFactory) == ([], ExecutorOperations)
