"""The operations protocol: what the `--automerge` path requires of its host.

`ExecutorOperations` names the methods that the executor calls on the object that
`operations_factory` returns and that the protocol requires. `review` and
`retry_review_followups` are the optional facet `ReviewOperations` of the same
object, and `rerun_lost` is an optional method, so the protocol lists none of them.
Without `rerun_lost` the executor asks for no lost-job rerun and logs nothing.
A fake of the executor tests that serves every required name satisfies the protocol
structurally. The executor asks for each member of the facet alone: without `review`
it retains a candidate that needs a review, without `retry_review_followups` it
retries no follow-up, and the same pass with the facet is pinned by the tests of
`merge_open_prs`.
"""

from __future__ import annotations

import inspect
import json
import logging
import typing
from types import SimpleNamespace

import pytest
from merge_open_prs_fixtures import (
    _in_progress,
    _queue_inspect,
    _queue_store,
    merge_open_prs,
)
from test_merge_open_prs import _MarkingTrainGate

from merge_guard.executor.ports import (
    ExecutorOperations,
    OperationsFactory,
    ReviewOperations,
)

# The methods that the protocol requires.
REQUIRED = frozenset({
    "merge", "refresh", "inspect", "consent_preserved", "candidates", "mark_candidate",
    "queue_status", "train_inspect", "train_build", "train_member_merge", "train_close",
})
# The methods that the executor also calls on the same object. They are optional
# facets, not members of the protocol.
OPTIONAL = ("review", "retry_review_followups", "rerun_lost")
# The members of the one optional facet that `ports` describes.
REVIEW_FACET = frozenset({"review", "retry_review_followups"})
HEAD, BASE = "a" * 40, "b" * 40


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


# -- the review facet ------------------------------------------------------------------


class _Offering:
    """The operations that *served* answers for the named members, and no other attribute.

    A name that is not served raises AttributeError, so a call that the executor makes
    beyond those members fails the test instead of being answered.
    """

    def __init__(self, served: object, *names: str) -> None:
        for name in names:
            setattr(self, name, getattr(served, name))


def _required_only(served: object) -> _Offering:
    """The eleven required methods of *served* and nothing else."""
    return _Offering(served, *REQUIRED)


def _review_gate() -> _MarkingTrainGate:
    """core-repo #1 needs a review and heads the queue; #2 is approved and green."""
    return _MarkingTrainGate({"core-repo": [1, 2]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(review="not_approved"),
        ("inspect", "core-repo", 2): _queue_inspect(review="approved"),
    })


@pytest.fixture
def a_change_in_every_head(monkeypatch):
    """The host's diff seam, set so that no head is already in its base.

    A pass parks a PR whose head adds nothing before any review, and the diff is the
    host's to supply. The tests that run a pass use this fixture so that every head
    has a file to land.
    """
    monkeypatch.setattr(merge_open_prs, "_diff_paths",
                        lambda *_arguments, **_keywords: {"change.txt"})


def _passes(tmp_path, gate, application, count=1, *, queue_after=(1,), **keywords):
    """*count* passes over *application*, 400 s apart on a fake clock: the summaries and the store.

    After each pass the gate lists *queue_after* for core-repo: by default PR 2 has merged.
    """
    repository = merge_open_prs.Repository(
        "core-repo", tmp_path / "core-repo", "forgejo", "acme/core-repo")
    store = _queue_store(tmp_path, repositories=("core-repo",))
    clock = [1_000_000.0]
    summaries = []
    for _ in range(count):
        summaries.append(merge_open_prs.run_automerge_pass(
            [repository], application, queue_store=store, now=lambda: clock[0], **keywords)[0])
        gate.by_repository["core-repo"] = list(queue_after)
        clock[0] += 400
    return summaries, store


def test_the_review_facet_names_exactly_these_methods():
    assert _members(ReviewOperations) == REVIEW_FACET


def test_the_review_facet_is_no_part_of_the_required_protocol():
    assert REVIEW_FACET.isdisjoint(_members(ExecutorOperations))
    assert ReviewOperations not in ExecutorOperations.__mro__
    assert ExecutorOperations not in ReviewOperations.__mro__


def test_an_object_with_only_the_required_methods_satisfies_the_protocol_but_not_the_facet():
    assert isinstance(_stub(), ExecutorOperations)
    assert not isinstance(_stub(), ReviewOperations)


def test_a_fake_of_the_suite_satisfies_the_review_facet():
    assert isinstance(_fake(), ReviewOperations)


@pytest.mark.parametrize("name", sorted(REVIEW_FACET))
def test_an_object_without_a_facet_member_does_not_satisfy_the_facet(name):
    served = _Offering(_fake(), *REQUIRED, *(REVIEW_FACET - {name}))
    assert isinstance(served, ExecutorOperations)
    assert not isinstance(served, ReviewOperations)


def test_the_review_signature_has_five_positional_arguments_and_a_keyword_retry():
    """The executor passes `retry_of` by keyword, and only on its one linked retry."""
    parameters = list(inspect.signature(ReviewOperations.review).parameters.values())[1:]
    assert [parameter.name for parameter in parameters] == [
        "repository", "pr", "head", "base", "executor_run", "retry_of"]
    assert [parameter.kind for parameter in parameters] == (
        [inspect.Parameter.POSITIONAL_ONLY] * 5 + [inspect.Parameter.KEYWORD_ONLY])
    served = inspect.signature(_fake().review)
    served.bind(*[None] * 5)
    served.bind(*[None] * 5, retry_of="gate-review-" + "a" * 24)
    inspect.signature(_fake().retry_review_followups).bind()


class _StrictReviewer:
    """A host written to `ReviewOperations` to the letter.

    Its `review` takes five positional-only arguments and `retry_of` by keyword only,
    so a call in any other form raises TypeError.
    """

    def __init__(self, *answers: dict) -> None:
        self.answers = list(answers)
        self.reviews: list[tuple] = []

    def review(self, repository, pr, head, base, executor_run, /, *, retry_of=None):
        self.reviews.append((repository, pr, head, base, executor_run, retry_of))
        return self.answers.pop(0)


@pytest.mark.parametrize("wrap", [False, True], ids=["bare", "in_a_budget"])
def test_the_executor_calls_review_in_the_form_that_the_protocol_declares(wrap):
    """The retry is the one call that passes `retry_of`, and it passes it by keyword."""
    marker = "gate-review-" + "a" * 24
    host = _StrictReviewer(
        {"ok": False, "code": "REVIEW_EXECUTION_UNCERTAIN", "cleanup_proven": True,
         "run_marker": marker, "recovery_action": "retry"},
        {"ok": True, "code": "REVIEW_PUBLISHED", "verdict": "ACCEPT_STATIC_CHANGE"})
    application = merge_open_prs._ReviewBudget(host, None) if wrap else host

    answer = merge_open_prs._review_with_recovery(application, "core-repo", 1, HEAD, BASE, "run")

    assert answer["ok"] is True
    assert host.reviews == [("core-repo", 1, HEAD, BASE, "run", None),
                            ("core-repo", 1, HEAD, BASE, "run", marker)]


@pytest.mark.parametrize("member", sorted(REVIEW_FACET))
def test_the_helper_asks_for_each_facet_member_alone(member):
    other = next(iter(REVIEW_FACET - {member}))
    served = _Offering(_fake(), member)
    assert merge_open_prs._offers(served, member)
    assert not merge_open_prs._offers(served, other)
    # A budget defines `review` itself, so it is asked about the operations that it wraps.
    wrapped = merge_open_prs._ReviewBudget(served, None)
    assert merge_open_prs._offers(wrapped, member)
    assert not merge_open_prs._offers(wrapped, other)


def test_the_helper_takes_a_member_that_is_no_function_for_absent():
    assert not merge_open_prs._offers(SimpleNamespace(review=None), "review")


@pytest.mark.parametrize("wrap", [False, True], ids=["bare", "in_a_budget"])
def test_a_review_that_the_host_does_not_offer_is_refused_before_any_dispatch(wrap):
    application = _required_only(_fake())
    if wrap:
        application = merge_open_prs._ReviewBudget(application, 1, 1)
    answer = merge_open_prs._review_with_recovery(application, "core-repo", 1, HEAD, BASE, "run")
    assert answer == {"ok": False, "code": "REVIEW_NOT_OFFERED", "dispatched": False}


def test_the_budget_counts_no_slot_for_a_review_that_the_host_does_not_offer():
    budget = merge_open_prs._ReviewBudget(_required_only(_fake()), 1, 1)
    answer = budget.review("core-repo", 1, HEAD, BASE, "run")
    assert answer == {"ok": False, "code": "REVIEW_NOT_OFFERED", "dispatched": False}
    assert (budget.review_count, budget.repository_counts, budget.spent()) == (0, {}, False)


def test_a_candidate_that_needs_a_review_is_retained_when_the_host_offers_none(tmp_path):
    repository = merge_open_prs.Repository("core-repo", tmp_path, "forgejo", "acme/core-repo")
    gate = _review_gate()
    result = merge_open_prs._automerge_candidate(_required_only(gate), repository, 1, "run")
    assert result == {"pr": 1, "outcome": "retained", "reason": "REVIEW_NOT_OFFERED"}
    assert [call[0] for call in gate.calls] == ["inspect"]


def test_a_comment_rereview_without_the_facet_leaves_the_standing_request_parked(tmp_path):
    """The PR was blocked by its change request before; the absent review releases nothing."""
    repository = merge_open_prs.Repository("core-repo", tmp_path, "forgejo", "acme/core-repo")
    result, park = merge_open_prs._comment_rereview(
        _required_only(_fake()), repository, 1, HEAD, {"agent_comment_review_base": BASE}, "run")
    assert result == {"pr": 1, "outcome": "retained", "reason": "REVIEW_NOT_OFFERED",
                      "comment_rereview": True}
    assert park == "changes_requested"


@pytest.mark.usefixtures("a_change_in_every_head")
@pytest.mark.parametrize("keywords", [
    pytest.param({}, id="unbounded"),
    pytest.param({"max_reviews": 3, "max_reviews_per_repo": 1, "review_workers": 2},
                 id="bounded_with_lookahead"),
])
def test_a_pass_over_the_required_methods_alone_merges_nothing_that_needs_a_review(
        tmp_path, caplog, keywords):
    """The approved PR merges. The PR that needs a review is retained on every pass,
    for 4400 s: past the stall deadline and the stuck limit, so it is parked by neither."""
    caplog.set_level(logging.INFO)
    gate = _review_gate()

    summaries, store = _passes(tmp_path, gate, _required_only(gate), count=12, **keywords)

    assert summaries[0]["results"] == [
        {"pr": 2, "outcome": "merged"},
        {"pr": 1, "outcome": "retained", "reason": "REVIEW_NOT_OFFERED"}]
    assert all(summary["results"] == [
        {"pr": 1, "outcome": "retained", "reason": "REVIEW_NOT_OFFERED"}]
        for summary in summaries[1:])
    assert [call for call in gate.calls if call[0] in {"merge", "review"}] == [
        ("merge", "core-repo", 2, HEAD, BASE)]
    row = store.read()["repositories"]["core-repo"]
    assert row["parked"] == {}
    assert row["active"]["pr"] == 1
    assert "reason=waiting_review" in gate.statuses[-1][1][1]
    assert not [message for message in caplog.messages if "follow-up retry" in message]
    ahead = [message for message in caplog.messages if "review ahead skipped" in message]
    assert ahead == (["automerge: review ahead skipped REVIEW_NOT_OFFERED"] * 12
                     if keywords else [])


@pytest.mark.usefixtures("a_change_in_every_head")
def test_an_approved_pr_that_arrives_behind_a_retained_candidate_waits_behind_it(tmp_path):
    """The consequence of "retained, never parked". The candidate keeps its place at the
    head of its repository's queue, as any retained candidate does, so PR 3 merges
    only after PR 1 leaves the queue."""
    gate = _MarkingTrainGate({"core-repo": [1]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(review="not_approved"),
        ("inspect", "core-repo", 3): _queue_inspect(review="approved"),
    })

    summaries, store = _passes(tmp_path, gate, _required_only(gate), count=3,
                               queue_after=(1, 3))

    assert [summary["results"] for summary in summaries] == [
        [{"pr": 1, "outcome": "retained", "reason": "REVIEW_NOT_OFFERED"}]] * 3
    assert not [call for call in gate.calls if call[0] == "merge"]
    row = store.read()["repositories"]["core-repo"]
    assert (row["active"]["pr"], row["parked"]) == (1, {})


@pytest.mark.usefixtures("a_change_in_every_head")
def test_the_logged_result_names_the_reason_and_the_pass_goes_on_to_the_next_repository(
        tmp_path, monkeypatch, capsys, caplog):
    """The command line of the executor: PR 1 of core-repo waits for a review, and
    docs-repo, the next repository, merges its approved PR 5 in the same pass."""
    gate = _MarkingTrainGate({"core-repo": [1], "docs-repo": [5]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(review="not_approved"),
        ("inspect", "docs-repo", 5): _queue_inspect(review="approved"),
    })
    repositories = {
        name: merge_open_prs.Repository(name, tmp_path / name, "forgejo", f"acme/{name}")
        for name in ("core-repo", "docs-repo")
    }
    monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: repositories)
    monkeypatch.setattr(merge_open_prs, "operations_factory", lambda: _required_only(gate))
    caplog.set_level(logging.INFO, logger=merge_open_prs.__name__)

    assert merge_open_prs.main(["--automerge", "--json"]) == 0

    results = {summary["repository"]: summary["results"]
               for summary in json.loads(capsys.readouterr().out)["repositories"]}
    assert results == {
        "core-repo": [{"pr": 1, "outcome": "retained", "reason": "REVIEW_NOT_OFFERED"}],
        "docs-repo": [{"pr": 5, "outcome": "merged"}]}
    logged = [message for message in caplog.messages if message.startswith("automerge result ")]
    assert len(logged) == 1
    assert '{"pr":1,"outcome":"retained","reason":"REVIEW_NOT_OFFERED"}' in logged[0]
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


@pytest.mark.usefixtures("a_change_in_every_head")
def test_a_bounded_pass_without_the_facet_lends_no_slot_to_a_review_ahead(tmp_path, caplog):
    """The queue of `test_review_ahead_reviews_next_green_pr_without_queue_mutation`: with
    the facet, the idle slot of PR 1 reviews PR 2. Without it the pass reads PR 2 once, in
    selection, and moves no review-ahead cursor."""
    caplog.set_level(logging.INFO)
    gate = _MarkingTrainGate({"core-repo": [1, 2]}, responses={
        ("inspect", "core-repo", 1): _in_progress(),
        ("inspect", "core-repo", 2): _queue_inspect(head="e", base="f", review="not_approved"),
    })

    summaries, store = _passes(tmp_path, gate, _required_only(gate), max_reviews=1)

    assert summaries[0]["results"] == [
        {"pr": 1, "outcome": "retained", "reason": "CI_RUN_IN_PROGRESS"}]
    assert [call[:3] for call in gate.calls].count(("inspect", "core-repo", 2)) == 1
    assert not [call for call in gate.calls if call[0] == "review"]
    assert "review_ahead" not in store.read()["repositories"]["core-repo"]
    assert caplog.messages.count("automerge: review ahead skipped REVIEW_NOT_OFFERED") == 1


@pytest.mark.usefixtures("a_change_in_every_head")
def test_the_same_pass_over_an_object_with_the_facet_reviews_the_candidate(tmp_path):
    """The control of the test above: only the missing facet makes the candidate wait."""
    gate = _review_gate()

    summaries, _store = _passes(tmp_path, gate, gate)

    assert [call[:3] for call in gate.calls if call[0] == "review"] == [("review", "core-repo", 1)]
    assert "REVIEW_NOT_OFFERED" not in [record.get("reason") for record in summaries[0]["results"]]


@pytest.mark.usefixtures("a_change_in_every_head")
def test_a_host_that_offers_only_the_follow_up_retry_has_it_asked_and_reviews_nothing(tmp_path):
    gate = _review_gate()
    application = _required_only(gate)
    asked: list[str] = []
    application.retry_review_followups = lambda: asked.append("retried") or {"ok": True}

    summaries, _store = _passes(tmp_path, gate, application)

    assert asked == ["retried"]
    assert [record.get("reason") for record in summaries[0]["results"]] == [
        None, "REVIEW_NOT_OFFERED"]


@pytest.mark.usefixtures("a_change_in_every_head")
def test_a_host_that_offers_only_review_has_its_reviews_run_and_retries_no_follow_up(tmp_path):
    gate = _review_gate()

    summaries, _store = _passes(tmp_path, gate, _Offering(gate, *REQUIRED, "review"))

    assert [call[:3] for call in gate.calls if call[0] == "review"] == [("review", "core-repo", 1)]
    assert "REVIEW_NOT_OFFERED" not in [record.get("reason") for record in summaries[0]["results"]]


class _Rerunning:
    """A host that offers `rerun_lost` and records each call."""

    def __init__(self, answer: object) -> None:
        self.answer = answer
        self.calls: list[tuple[str, int]] = []

    def rerun_lost(self, repository, pr):
        self.calls.append((repository, pr))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize("wrap", [False, True], ids=["bare", "in_a_budget"])
def test_a_host_without_rerun_lost_is_not_asked_and_nothing_is_logged(wrap, caplog):
    """The park stands with no warning: a missing optional method is no failed call."""
    caplog.set_level(logging.DEBUG, logger=merge_open_prs.__name__)
    application = _stub()
    if wrap:
        application = merge_open_prs._ReviewBudget(application, None)
    assert not merge_open_prs._offers(application, "rerun_lost")

    answer = merge_open_prs._rerun_lost_ci(application, SimpleNamespace(name="core-repo"), 1)

    assert answer is None
    assert caplog.records == []


@pytest.mark.parametrize("wrap", [False, True], ids=["bare", "in_a_budget"])
def test_an_offered_rerun_lost_is_asked_once_and_a_started_rerun_is_retained(wrap):
    host = _Rerunning({"ok": True, "code": "RERUN_STARTED", "run_id": 7, "head_sha": HEAD,
                       "rerun_jobs": [3]})
    application = merge_open_prs._ReviewBudget(host, None) if wrap else host

    answer = merge_open_prs._rerun_lost_ci(application, SimpleNamespace(name="core-repo"), 1)

    assert host.calls == [("core-repo", 1)]
    assert answer == {"pr": 1, "outcome": "retained", "reason": merge_open_prs.CI_RERUN_LOST,
                      "run_id": 7, "head_sha": HEAD, "rerun_jobs": [3]}


def test_an_offered_rerun_lost_that_fails_is_still_logged_as_a_failed_call(caplog):
    """Only an absent method is silent; an error inside an offered one parks with a warning."""
    caplog.set_level(logging.WARNING, logger=merge_open_prs.__name__)
    host = _Rerunning(AttributeError("inside the host"))

    answer = merge_open_prs._rerun_lost_ci(host, SimpleNamespace(name="core-repo"), 1)

    assert answer is None
    assert host.calls == [("core-repo", 1)]
    assert caplog.messages == ["automerge: core-repo#1 lost-job rerun not asked: AttributeError"]
