"""An approval counts only when it is newer than the last change of the base branch."""

from __future__ import annotations

import pytest
from forge_replay import CASES, load, replay
from test_isolation import SUCCESS, THIRD, UNAVAILABLE, Several, verdicts
from test_reviewed_head_engine import Edits, record, strict
from test_runner import BASE, COMMITTED_AT, HEAD, OTHER, Fake, policy, pull, review

from merge_guard import engine as runner
from merge_guard import policy as mg

OLD = "c" * 40
#: Around the submission of ``review()``, 07:30:30Z. The third one is 07:30:29Z.
BEFORE, SAME, OFFSET = "2026-11-11T07:30:29Z", "2026-11-11T07:30:30Z", "2026-11-11T08:30:29+01:00"
AFTER = "2026-11-11T07:30:31Z"
SET_ASIDE = ("pending", "approval_before_base_change")
CARRIED = ("success", "approved at cccccccccccc (carried, unchanged diff)")


def later(double, *times):
    """The double, with one answer for each read of the base change. The last repeats."""
    reads = []

    def base_changed_at(number):
        reads.append(number)
        answer = times[min(len(reads), len(times)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    double.base_changed_at = base_changed_at
    double.base_reads = reads
    return double


def carrying():
    fake = Fake(reviews={"default": [review(commit=OLD)]})
    compare = fake.compare
    fake.compare = lambda base, head: {**compare(base, head), "files": [
        {"filename": "README.md", "status": "modified", "patch": "@@ -1 +1 @@"}]}
    return fake


@pytest.mark.parametrize("make, rule, success", [
    (Fake, policy(), SUCCESS),
    (carrying, policy(), CARRIED),
    (lambda: Edits([{1: record()}]), strict(), SUCCESS),
], ids=["direct", "carried", "reviewed-head"])
def test_an_approval_counts_only_after_the_last_base_change(make, rule, success):
    for changed, verdict in [(None, success), (BEFORE, success), (OFFSET, success),
                             (SAME, SET_ASIDE), (AFTER, SET_ASIDE)]:
        fake = later(make(), changed)
        runner.run_review(fake, rule, apply=True, event_head=None)
        assert fake.published == [(HEAD, *verdict)], changed
        [decision] = runner.run_merge(later(fake, changed), rule, apply=True)
        assert decision["merged"] is (verdict == success), changed
        assert decision["reason"] == ("eligible" if verdict == success else SET_ASIDE[1])
        assert bool(fake.merged) is (verdict == success)
        # The base changed after the first read of the same merge run.
        fake = later(make(), None, changed)
        [decision] = runner.run_merge(fake, rule, apply=True)
        assert bool(fake.merged) is (verdict == success), changed
        assert len(fake.base_reads) == 2


def test_a_change_request_still_blocks_and_a_new_approval_counts():
    def verdict(*reviews):
        return mg.review_verdict(list(reviews), HEAD, "author", {99}, policy(), COMMITTED_AT,
                                 base_changed_at=AFTER)

    human = {"id": 99, "login": "maint", "type": "User"}
    assert verdict({**review(), "id": 2, "user": human, "state": "CHANGES_REQUESTED"},
                   review()) == ("failure", "changes_requested")
    fresh = {**review(), "id": 3, "submitted_at": "2026-11-11T07:30:32Z"}
    assert verdict(review(), fresh) == SUCCESS
    assert verdict(review(), {**fresh, "user": human}) == SUCCESS


def test_the_configured_reviewer_must_also_approve_after_the_base_change():
    # A maintainer approves the new diff, so the verdict is a success, but not for a merge.
    human = {**review(), "id": 3, "submitted_at": "2026-11-11T07:30:32Z",
             "user": {"id": 99, "login": "maint", "type": "User"}}
    fake = later(Fake(reviews={"default": [review(), human]}), AFTER)
    runner.run_review(fake, policy(), apply=True, event_head=None)
    assert fake.published == [(HEAD, *SUCCESS)]
    [decision] = runner.run_merge(fake, policy(), apply=True)
    assert (decision["reason"], fake.merged) == ("configured_reviewer_required_for_automerge", [])


@pytest.mark.parametrize("fake", [
    Fake(prs=[pull(draft=True)]),
    Fake(reviews={"default": []}),
    Fake(reviews={"default": [review("CHANGES_REQUESTED")]}),
    Fake(reviews={"default": [review(commit=OLD)]}),
], ids=["draft", "no-review", "change-request", "older-head"])
def test_no_read_without_an_approval_that_would_count(fake):
    later(fake, AssertionError("the base change was read"))
    runner.run_review(fake, policy(), apply=True, event_head=None)
    runner.run_merge(fake, policy(), apply=False)
    assert fake.base_reads == []


@pytest.mark.parametrize("answer, code", [
    (runner.ApiError("github_api_failed"), "github_api_failed"),
    ("yesterday", "base_change_unusable"),
])
def test_an_unreadable_base_change_refuses_that_pull_request_alone(answer, code):
    fake = Several({1: HEAD, 2: OTHER})
    fake.base_changed_at = lambda number: later(Fake(), answer).base_changed_at(1) if number == 1 else None
    with pytest.raises((runner.ApiError, mg.Unusable), match=code):
        runner.run_review(fake, policy(), apply=True, event_head=None)
    assert verdicts(fake) == {HEAD: UNAVAILABLE, OTHER: SUCCESS}
    first, second = runner.run_merge(fake, policy(), apply=True)
    assert (first["reason"], first["merged"], second["merged"]) == (code, False, True)
    with pytest.raises(mg.Unusable, match="invalid_pull_snapshot"):
        mg.review_plan([{**pull(), "reviews": [review()], "head_committed_at": COMMITTED_AT}], policy())


def change(kind, at=AFTER):
    # One entry has the fields of both forges: GitHub names it in `event`, Forgejo in `type`.
    return {"id": 1, "event": kind, "type": kind, "created_at": at}


@pytest.mark.parametrize("forge, kind", [
    ("github", "base_ref_changed"), ("github", "automatic_base_change_succeeded"),
    ("forgejo", "change_target_branch"),
])
def test_the_adapters_read_the_newest_base_change(forge, kind, monkeypatch):
    case = load(CASES / forge / "approved-at-head.json")
    paths = (["/repos/example/widgets/issues/7/timeline"] if forge == "forgejo" else
             [f"/repos/example/widgets/issues/7/events?per_page=100&page={page}" for page in range(1, 11)])

    def outcome(*pages, count=None):
        recorded = [{"request": {"method": "GET", "path": path}, "response": {
            "status": 200, "headers": {"X-Total-Count": str(count or len(body or []))}, "body": body}}
            for path, body in zip(paths, pages, strict=False)]
        result, unused = replay({**case, "exchanges": case["exchanges"] + recorded}, monkeypatch)
        # A refused review run does not go on to the checks: only these reads must be used up.
        assert [item for item in unused if item in recorded] == []
        return result.get("refusal") or tuple(result["result"]["heads"][HEAD])

    old, new = change(kind, "2020-01-01T00:00:00Z"), change(kind, "2099-01-01T00:00:00Z")
    noise = change("labeled", None)
    assert outcome([noise, old]) == SUCCESS
    assert outcome([old, new, old, noise]) == SET_ASIDE
    for entry in (None, {"id": 1}, change(None), change(kind, None), change(kind, "2099-01-01T00:00:00")):
        assert outcome([old, entry]) == "base_change_unusable", entry
    assert outcome(None) == f"{forge}_page_unreadable"
    if forge == "github":
        assert outcome([noise] * 100, [new]) == SET_ASIDE
        assert outcome(*[[noise] * 100] * 10) == "github_pagination_exhausted"
    else:
        assert outcome([noise, noise], count=1) == "forgejo_pagination_incomplete"


@pytest.mark.parametrize("change_at, pages, counts, expected", [
    # Forgejo 17: one answer holds the whole list, and no page is read.
    (119, [], [120], SET_ASIDE),
    (None, [], [120], SUCCESS),
    # A Forgejo that always returns pages: the first answer holds 30 of 120 entries.
    (119, [(0, 50), (50, 100), (100, 120)], [120] * 4, SET_ASIDE),
    (None, [(0, 50), (50, 100), (100, 120)], [120] * 4, SUCCESS),
    # The count of a page is only the length of that page.
    (119, [(0, 50)], [120, 50], "forgejo_pagination_incomplete"),
    (119, [(0, 50), (50, 100), (100, 119)], [120] * 4, "forgejo_pagination_incomplete"),
    (119, [(0, 50), (49, 99), (100, 120)], [120] * 4, "forgejo_page_item_repeated"),
    (119, [(0, 50), (50, 100)], [120, 120, 121], "forgejo_page_total_changed"),
    (119, [(0, 50)] * 10, [501] * 11, "forgejo_pagination_exhausted"),
    (119, [], [None], "forgejo_pagination_incomplete"),
], ids=["whole", "whole-unchanged", "pages", "pages-unchanged", "page-count", "short", "repeated",
        "count-changed", "endless", "no-count"])
def test_the_forgejo_timeline_is_proven_complete(change_at, pages, counts, expected, monkeypatch):
    case = load(CASES / "forgejo" / "approved-at-head.json")
    entries = [{"id": index, "type": "label", "created_at": "2020-01-01T00:00:00Z"}
               for index in range(120)]
    if change_at is not None:
        entries[change_at] = {**change("change_target_branch", "2099-01-01T00:00:00Z"), "id": change_at}
    path = "/repos/example/widgets/issues/7/timeline"
    reads = [(path, entries[:30] if pages else entries)] + [
        (f"{path}?limit=50&page={page}", entries[first:end])
        for page, (first, end) in enumerate(pages, 1)]
    recorded = [{"request": {"method": "GET", "path": target}, "response": {
        "status": 200, "headers": {} if count is None else {"X-Total-Count": str(count)}, "body": body}}
        for (target, body), count in zip(reads, counts, strict=True)]
    result, unused = replay({**case, "exchanges": case["exchanges"] + recorded}, monkeypatch)
    assert [item for item in unused if item in recorded] == []
    assert (result.get("refusal") or tuple(result["result"]["heads"][HEAD])) == expected


def test_a_pull_request_that_leaves_the_base_branch_during_a_merge_run_does_not_merge():
    # The other branch has the same tip, so only its name tells them apart.
    fake = Fake()
    moved = pull()
    moved["base"] = {**moved["base"], "ref": "release"}
    answers = [pull(), moved]
    fake.pull = lambda number: answers.pop(0) if len(answers) > 1 else answers[0]
    assert moved["base"]["sha"] == fake.branch_head("main") == BASE
    [decision] = runner.run_merge(fake, policy(), apply=True)
    assert (decision["reason"], decision["merged"], fake.merged) == ("refs_changed", False, [])


@pytest.mark.parametrize(("answer", "reason", "merged"), [
    ({**pull(1, HEAD), "base": {**pull()["base"], "ref": "release"}}, "refs_changed", [(2, OTHER)]),
    (pull(1, THIRD), "refs_changed", [(2, OTHER)]),
    (pull(1, HEAD, state="closed"), "refs_changed", [(2, OTHER)]),
    (None, "refs_changed", [(2, OTHER)]),
    (runner.ApiError("github_api_failed"), "github_api_failed", [(2, OTHER)]),
    (pull(1, OTHER), "refs_changed", []),  # 2 now shares its head
])
def test_a_change_after_the_decision_leaves_that_pull_request_alone_undecided(answer, reason, merged):
    # The first read collects, the second decides, the third is just before the merge.
    fake = Several({1: HEAD, 2: OTHER}, {1: ("pull", 3, answer)})
    first, second = runner.run_merge(fake, policy(), apply=True)
    assert first == {"number": 1, "head": HEAD, "eligible": False, "merged": False, "reason": reason}
    assert second["reason"] == ("eligible" if merged else "shared_head")
    assert fake.merged == merged


@pytest.mark.parametrize(("apply", "reads"), [(True, 3), (False, 2)])
def test_only_a_run_that_merges_reads_the_pull_request_once_more(apply, reads):
    fake = Several({1: HEAD})
    assert runner.run_merge(fake, policy(), apply=apply)[0]["eligible"] is True
    assert fake.calls["pull", 1] == reads
