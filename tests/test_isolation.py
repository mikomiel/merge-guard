"""A failure that belongs to one pull request stays on that pull request."""

from __future__ import annotations

import pytest
from test_runner import HEAD, OTHER, Fake, check, policy, pull, review

from merge_guard import engine as runner

THIRD, FOURTH = "f" * 40, "9" * 40
SUCCESS = ("success", "approved_at_head")
UNAVAILABLE = ("pending", "review_snapshot_unavailable")
REFS_CHANGED = ("pending", "review_snapshot_refs_changed")


class Several(Fake):
    """Approved, green pull requests. ``broken`` maps a number to its failure.

    A failure is (method, call, answer): from that call on, the method answers
    with ``answer`` for this pull request, or raises it.
    """

    def __init__(self, heads, broken=None, **kwargs):
        super().__init__(prs=[pull(number, head) for number, head in heads.items()], **kwargs)
        self.broken = broken or {}
        self.calls = {}

    def _answer(self, method, number, answer):
        self.calls[method, number] = self.calls.get((method, number), 0) + 1
        broken, call, instead = self.broken.get(number, (None, 0, None))
        if broken != method or self.calls[method, number] < call:
            return answer
        if isinstance(instead, Exception):
            raise instead
        return instead

    def pull(self, number):
        return self._answer("pull", number, super().pull(number))

    def reviews(self, number):
        head = super().pull(number)["head"]["sha"]
        return self._answer("reviews", number, self.reviews_by.get(number, [review(commit=head)]))

    def check_runs(self, sha):
        return [{**check(), "head_sha": sha}]


def run_review(fake, apply=True, event_head=None):
    return runner.run_review(fake, policy(), apply=apply, event_head=event_head)


def verdicts(fake):
    return {sha: (state, reason) for sha, state, reason in fake.published}


ERROR = runner.ApiError("github_api_failed")
UNUSABLE = [{**review(), "state": "NEW"}]
UNREADABLE = [
    (("pull", 1, ERROR), "github_api_failed"),
    (("pull", 1, None), "github_pull_unreadable"),
    (("pull", 1, {"state": "open"}), "github_pull_scope_unusable"),
    (("pull", 1, {**pull(1, state="closed"), "number": None}), "github_pull_scope_unusable"),
    (("pull", 1, pull(9, "9" * 40)), "github_pull_number_mismatch"),
    (("pull", 1, pull(9, "9" * 40, state="closed")), "github_pull_number_mismatch"),
    (("reviews", 1, ERROR), "github_api_failed"),
    (("reviews", 1, UNUSABLE), "unknown_review_state"),
    (("pull", 2, ERROR), "github_api_failed"),
    (("pull", 2, None), "github_pull_unreadable"),
    (("pull", 2, pull(9, OTHER)), "github_pull_number_mismatch"),
]


# Review runs -----------------------------------------------------------------------


@pytest.mark.parametrize(("broken", "error"), UNREADABLE)
def test_an_unreadable_pull_request_is_pending_alone_and_fails_the_run(broken, error):
    fake = Several({1: HEAD, 2: OTHER, 3: THIRD}, {2: broken})
    with pytest.raises((runner.ApiError, runner.mg.Unusable), match=f"^{error}$"):
        run_review(fake)
    assert verdicts(fake) == {HEAD: SUCCESS, OTHER: UNAVAILABLE, THIRD: SUCCESS}
    assert fake.published[0][0] == OTHER  # before every success


@pytest.mark.parametrize("change", [
    {"head": {"sha": "9" * 40}}, {"head": None}, {"draft": True}, {"state": "closed"},
    {"base": {**pull()["base"], "sha": "9" * 40}}])
def test_changed_refs_are_pending_alone_and_do_not_fail_the_run(change):
    fake = Several({1: HEAD, 2: OTHER}, {2: ("pull", 2, {**pull(2, OTHER), **change})})
    assert run_review(fake) == {"heads": {HEAD: SUCCESS, OTHER: REFS_CHANGED}}
    assert fake.published == [(OTHER, *REFS_CHANGED), (HEAD, *SUCCESS)]


@pytest.mark.parametrize("call", [1, 2])
def test_a_pull_request_that_moves_to_the_head_of_another_one_holds_that_head(call):
    # Read at its new head and then unreadable, or moved after it was read.
    fake = Several({1: HEAD, 2: OTHER}, {2: ("pull", call, pull(2, HEAD))})
    if call == 1:
        fake.reviews_by = {2: UNUSABLE}
        with pytest.raises(runner.mg.Unusable):
            run_review(fake)
    else:
        run_review(fake)
    assert verdicts(fake) == dict.fromkeys((HEAD, OTHER), UNAVAILABLE if call == 1 else REFS_CHANGED)


@pytest.mark.parametrize(("moved", "expected"), [
    ({**pull(2, HEAD), "user": None}, {HEAD: UNAVAILABLE}),
    ({**pull(2, HEAD), "base": None}, {HEAD: UNAVAILABLE}),
    ({**pull(2, HEAD), "base": {"ref": "next"}}, {HEAD: SUCCESS}),
    (pull(2, THIRD), {HEAD: SUCCESS, THIRD: UNAVAILABLE}),
])
def test_an_unusable_answer_still_holds_the_head_that_it_names(moved, expected):
    fake = Several({1: HEAD, 2: OTHER}, {2: ("pull", 1, moved)}, reviews={2: UNUSABLE})
    with pytest.raises((runner.ApiError, runner.mg.Unusable)):
        run_review(fake)
    assert verdicts(fake) == {OTHER: UNAVAILABLE, **expected}


@pytest.mark.parametrize("broken", [1, 2])
@pytest.mark.parametrize(("state", "expected"), [
    ("APPROVED", UNAVAILABLE), ("CHANGES_REQUESTED", ("failure", "changes_requested"))])
def test_a_shared_head_gets_no_success_when_one_pull_request_is_unreadable(broken, state, expected):
    fake = Several({1: HEAD, 2: HEAD, 3: THIRD}, {broken: ("reviews", 1, ERROR)},
                   reviews={3 - broken: [review(state)]})
    with pytest.raises(runner.ApiError, match="github_api_failed"):
        run_review(fake)
    assert verdicts(fake) == {HEAD: expected, THIRD: SUCCESS}


def test_a_failed_pending_write_for_an_unreadable_pull_request_stops_every_success():
    fake = Several({1: HEAD, 2: OTHER}, {2: ("pull", 1, ERROR)}, fail_state="pending")
    with pytest.raises(runner.ApiError, match="review_publication_incomplete"):
        run_review(fake)
    assert fake.published == []


def test_a_dry_run_with_an_unreadable_pull_request_fails_and_writes_nothing():
    fake = Several({1: HEAD, 2: OTHER}, {2: ("pull", 1, ERROR)})
    with pytest.raises(runner.ApiError, match="github_api_failed"):
        run_review(fake, apply=False)
    assert fake.published == []


@pytest.mark.parametrize("listing", [ERROR, None, [
    {"number": 1, "head": {"sha": HEAD}}, {"number": 2, "head": {"sha": "short"}}]])
def test_an_unusable_listing_still_holds_every_known_head(listing):
    fake = Several({1: HEAD})

    def pulls():
        if isinstance(listing, Exception):
            raise listing
        return listing

    fake.pulls = pulls
    with pytest.raises(runner.ApiError):
        run_review(fake, event_head=THIRD)
    known = [THIRD, HEAD] if isinstance(listing, list) else [THIRD]
    assert verdicts(fake) == dict.fromkeys(known, UNAVAILABLE)


# Merge runs ------------------------------------------------------------------------


@pytest.mark.parametrize("apply", [True, False])
@pytest.mark.parametrize(("broken", "error"), [
    *UNREADABLE[:-2], (("reviews", 2, ERROR), "github_api_failed"),
    (("reviews", 2, [{**review(), "user": None}]), "review_user_unusable"),
    (("pull", 2, pull(1, "9" * 40)), "refs_changed"),
    (("pull", 2, pull(9, HEAD)), "refs_changed"),
    (("pull", 2, pull(1, HEAD, mergeable=False)), "mergeability_not_clean")])
def test_a_merge_run_names_a_pull_request_it_refuses_and_decides_the_others(broken, error, apply):
    fake = Several({1: HEAD, 2: OTHER}, {1: broken})
    decisions = runner.run_merge(fake, policy(), apply=apply)
    assert decisions == [
        {"number": 1, "head": HEAD, "eligible": False, "merged": False, "reason": error,
         **({"mergeability": "conflict"} if error == "mergeability_not_clean" else {})},
        {"number": 2, "head": OTHER, "eligible": True, "merged": apply, "reason": "eligible"}]
    assert fake.merged == ([(2, OTHER)] if apply else [])


def test_a_merge_run_decides_nothing_after_the_first_eligible_pull_request():
    fake = Several({1: HEAD, 2: OTHER})
    assert runner.run_merge(fake, policy(), apply=True) == [
        {"number": 1, "head": HEAD, "eligible": True, "merged": True, "reason": "eligible"}]
    assert fake.merged == [(1, HEAD)]


def test_a_dry_merge_run_decides_every_pull_request():
    fake = Several({1: HEAD, 2: OTHER, 3: THIRD, 4: FOURTH}, {4: ("pull", 1, ERROR)}, reviews={2: []})
    decisions = {item["number"]: item for item in runner.run_merge(fake, policy(), apply=False)}
    assert {number: (item["eligible"], item["reason"]) for number, item in decisions.items()} == {
        1: (True, "eligible"), 2: (False, "current_head_approval_required"),
        3: (True, "eligible"), 4: (False, "github_api_failed")}
    assert fake.merged == []


@pytest.mark.parametrize(("failing", "decided"), [(1, []), (2, [(1, True, "eligible")])])
def test_a_dry_merge_run_fails_when_the_base_branch_cannot_be_read(failing, decided):
    """Also after an eligible pull request: the others have no decision of their own."""
    heads = dict(zip(range(1, 5), (HEAD, OTHER, THIRD, FOURTH), strict=True))
    fake = Several(heads, reviews={3: []})
    base, reads = fake.branch_head, []

    def branch_head(branch):
        reads.append(branch)
        if len(reads) == failing:
            raise runner.ApiError("github_api_failed", 502)
        return base(branch)

    fake.branch_head = branch_head
    with pytest.raises(runner.MergeRunFailed, match="^github_api_failed$") as caught:
        runner.run_merge(fake, policy(), apply=False)
    assert caught.value.detail == {"error_class": "http_error", "http_status": 502}
    decisions = caught.value.decisions
    assert [(item["number"], item["eligible"], item["reason"]) for item in decisions] == [
        *decided, *((number, False, "current_head_approval_required" if number == 3
                     else "github_api_failed") for number in range(failing, 5))]
    assert decisions[-1]["http_status"] == 502
    assert len(reads) == failing and fake.calls["pull", 4] == 1  # Nothing more is read.


def test_a_merge_run_with_nothing_eligible_ends_with_the_first_error():
    fake = Several({1: HEAD, 2: OTHER, 3: THIRD}, {
        1: ("reviews", 2, runner.ApiError("third")), 2: ("pull", 1, runner.ApiError("first")),
        3: ("pull", 1, runner.ApiError("second"))})
    with pytest.raises(runner.ApiError, match="^first$"):
        runner.run_merge(fake, policy(), apply=True)
    assert fake.merged == []


@pytest.mark.parametrize("broken", [("pull", 1, ERROR), ("pull", 1, pull(2, HEAD, state="closed"))])
def test_a_merge_run_counts_a_shared_head_from_the_listing(broken):
    fake = Several({1: HEAD, 2: HEAD, 3: THIRD}, {2: broken})
    decisions = {item["number"]: item for item in runner.run_merge(fake, policy(), apply=True)}
    assert decisions[1]["reason"] == "shared_head"
    assert fake.merged == [(3, THIRD)]


@pytest.mark.parametrize(("moved", "reviews", "reason"), [
    (pull(2, HEAD), UNUSABLE, "unknown_review_state"),
    ({**pull(2, HEAD), "user": None}, [review()], "github_pull_scope_unusable"),
    (pull(2, HEAD), [review()], "shared_head")])
def test_a_merge_run_counts_a_head_that_another_pull_request_moved_to(moved, reviews, reason):
    fake = Several({1: HEAD, 2: OTHER, 3: THIRD}, {2: ("pull", 1, moved)}, reviews={2: reviews})
    decisions = {item["number"]: item for item in runner.run_merge(fake, policy(), apply=True)}
    assert decisions[1]["reason"] == "shared_head"
    assert (decisions[2]["head"], decisions[2]["reason"]) == (HEAD, reason)
    assert fake.merged == [(3, THIRD)]


def test_an_unreadable_base_branch_still_ends_a_merge_run():
    fake = Several({1: HEAD, 2: OTHER})

    def branch_head(branch):
        raise runner.ApiError("base_unreadable")

    fake.branch_head = branch_head
    with pytest.raises(runner.ApiError, match="base_unreadable"):
        runner.run_merge(fake, policy(), apply=True)
    assert fake.calls["pull", 1] == 2 and fake.calls["pull", 2] == 1
