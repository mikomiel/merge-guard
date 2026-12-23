"""The oldest pull request merges first, and a merge that landed is always reported."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace

import pytest
from test_cli import next_line, texts
from test_forgejo import FORGEJO_TOKEN, FORGEJO_URL
from test_isolation import THIRD, Several
from test_runner import HEAD, MERGE, OTHER, policy, pull

from merge_guard import cli, forgejo
from merge_guard import engine as runner
from merge_guard.forge import MergeLanded

REFUSED = runner.ApiError("github_api_failed", 409)
LOST = runner.ApiError("github_transport_unavailable")


def merged_pull(number, head):
    return {**pull(number, head, state="closed"), "merged": True, "merge_commit_sha": MERGE}


class Merging(Several):
    """``failures`` maps a number to the error of its merge call and the next read of it."""

    def __init__(self, heads, failures=None, **kwargs):
        super().__init__(heads, **kwargs)
        self.failures = failures or {}

    def merge(self, number, sha, title, message):
        super().merge(number, sha, title, message)
        if number in self.failures:
            error, after = self.failures[number]
            self.broken[number] = ("pull", 1, after)
            raise error


def run(fake, apply=True):
    return runner.run_merge(fake, policy(), apply=apply)


def not_merged(number, head):
    return {**pull(number, head), "merged": False}


def test_the_oldest_eligible_pull_request_merges_first():
    fake = Merging({12: HEAD, 9: OTHER, 10: THIRD})
    assert [item["number"] for item in run(fake)] == [9]
    assert fake.merged == [(9, OTHER)]


def test_a_listing_entry_without_a_number_is_tried_last():
    fake = Merging({3: HEAD})
    listing = [{"number": None, "head": {"sha": OTHER}}, *fake.pulls()]
    fake.pulls = lambda: listing
    fake.broken = {None: ("pull", 1, runner.ApiError("pull_number_unusable"))}
    fake.prs.append(pull(None, OTHER))
    assert run(fake)[0]["reason"] == "pull_number_unusable"
    assert [number for method, number in fake.calls if method == "pull"] == [3, None]
    assert fake.merged == [(3, HEAD)]


@pytest.mark.parametrize("status", [400, 403, 404, 405, 409, 422, 499])
def test_a_refused_merge_is_recorded_and_the_next_pull_request_merges(status):
    refused = runner.ApiError("github_api_failed", status)
    fake = Merging({1: HEAD, 2: OTHER}, {1: (refused, not_merged(1, HEAD))})
    assert run(fake) == [
        {"number": 1, "head": HEAD, "eligible": True, "merged": False, "reason": "github_api_failed",
         **refused.detail},
        {"number": 2, "head": OTHER, "eligible": True, "merged": True, "reason": "eligible"}]


@pytest.mark.parametrize("change", [{}, {"user": None}, {"base": None}])
@pytest.mark.parametrize("late", [False, True])
def test_a_head_that_an_earlier_pull_request_moved_to_is_not_merged(late, change):
    # Seen by the read before the decision, or by the read after a refused merge.
    moved = {**not_merged(1, OTHER), **change}
    fake = (Merging({1: HEAD, 2: OTHER, 3: THIRD}, {1: (REFUSED, moved)}) if late
            else Merging({1: HEAD, 2: OTHER, 3: THIRD}, broken={1: ("pull", 2, moved)}))
    assert [(item["number"], item["merged"], item["reason"]) for item in run(fake)] == [
        (1, False, "github_api_failed" if late else "refs_changed"),
        (2, False, "shared_head"), (3, True, "eligible")]


@pytest.mark.parametrize("change", [{"state": "closed"}, {"base": {"ref": "next"}}])
def test_a_pull_request_that_left_the_scope_does_not_hold_the_head_it_names(change):
    moved = {**pull(1, OTHER), **change}
    fake = Merging({1: HEAD, 2: OTHER}, broken={1: ("pull", 2, moved)})
    assert run(fake)[1]["merged"] is True


@pytest.mark.parametrize("error", [LOST, REFUSED, runner.ApiError("merge_not_confirmed")])
def test_a_merge_that_landed_behind_an_error_is_reported_and_is_the_only_one(error):
    fake = Merging({1: HEAD, 2: OTHER}, {1: (error, merged_pull(1, HEAD))},
                   issues={11: {"state": "open"}}, closing=[11])
    assert run(fake) == [{"number": 1, "head": HEAD, "eligible": True, "merged": True,
                          "reason": "eligible", "merge_error": str(error), "issues_closed": [11],
                          **error.detail}]
    assert fake.merged == [(1, HEAD)]


@pytest.mark.parametrize(("error", "after"), [
    (LOST, not_merged(1, HEAD)),
    (runner.ApiError("github_api_failed"), not_merged(1, HEAD)),
    *((runner.ApiError("github_api_failed", status), not_merged(1, HEAD))
      for status in (399, 408, 500, 502, 504)),
    (REFUSED, pull(1, HEAD)),  # no ``merged`` at all
    (REFUSED, {**pull(1, HEAD), "merged": None}),
    (REFUSED, {**merged_pull(1, HEAD), "state": "open"}),
    (REFUSED, runner.ApiError("github_api_failed")),
    (REFUSED, None),
    (REFUSED, merged_pull(1, "9" * 40)),
    # Merged at this head, but into another branch.
    *((error, {**merged_pull(1, HEAD), "base": base}) for base in ({"ref": "next"}, None)
      for error in (REFUSED, runner.ApiError("merge_postcondition_unproven"))),
    # Another pull request, or one without a number: the answer proves nothing.
    (REFUSED, {**pull(9, HEAD), "merged": False}),
    (REFUSED, {**pull(None, HEAD), "merged": False}),
    (REFUSED, merged_pull(None, HEAD)),
])
def test_a_merge_that_may_have_landed_stops_the_run(error, after):
    fake = Merging({1: HEAD, 2: OTHER}, {1: (error, after)})
    with pytest.raises(runner.MergeRunFailed, match=f"^{error}$") as caught:
        run(fake)
    assert caught.value.decisions == [
        {"number": 1, "head": HEAD, "eligible": True, "merged": False, "reason": str(error),
         "merge_unproven": True, **error.detail}]
    assert fake.merged == [(1, HEAD)]


def test_an_unreadable_base_branch_keeps_the_first_error_and_every_decision():
    fake = Merging({1: HEAD, 2: OTHER, 3: THIRD}, {1: (REFUSED, not_merged(1, HEAD))})
    answers = iter([fake.branch_head("main"), runner.ApiError("base_unreadable")])

    def branch_head(branch):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    fake.branch_head = branch_head
    with pytest.raises(runner.MergeRunFailed, match="^github_api_failed$") as caught:
        run(fake)
    assert [(item["number"], item["eligible"], item["reason"]) for item in caught.value.decisions] == [
        (1, True, "github_api_failed"), (2, False, "base_unreadable")]
    assert fake.merged == [(1, HEAD)]


def test_a_pull_request_that_moved_is_refused_without_a_read_of_the_base_branch():
    fake = Merging({1: HEAD, 2: OTHER}, broken={1: ("pull", 2, pull(1, THIRD))})
    asked = []

    def branch_head(branch):
        asked.append(branch)
        raise runner.ApiError("base_unreadable")

    fake.branch_head = branch_head
    with pytest.raises(runner.MergeRunFailed, match="^base_unreadable$") as caught:
        run(fake)
    assert [(item["number"], item["reason"]) for item in caught.value.decisions] == [
        (1, "refs_changed"), (2, "base_unreadable")]
    assert asked == ["main"]


def test_a_run_with_only_refused_merges_fails_with_every_decision():
    fake = Merging({1: HEAD, 2: OTHER}, {1: (REFUSED, not_merged(1, HEAD)),
                                         2: (REFUSED, not_merged(2, OTHER))})
    with pytest.raises(runner.MergeRunFailed, match="^github_api_failed$") as caught:
        run(fake)
    assert [item["number"] for item in caught.value.decisions] == [1, 2]
    assert not any(item["merged"] for item in caught.value.decisions)


def test_a_confirmed_merge_is_reported_when_every_later_read_fails():
    down = runner.ApiError("github_api_failed")
    fake = Merging({1: HEAD, 2: OTHER}, {1: (MergeLanded("github_api_failed"), down)})

    def closing_issues(number):
        raise down

    fake.closing_issues = closing_issues
    assert run(fake) == [{"number": 1, "head": HEAD, "eligible": True, "merged": True,
                          "reason": "eligible", "merge_error": "github_api_failed",
                          "issues_unread": True}]


# The adapters ----------------------------------------------------------------------


def adapter(forge, answer=None):
    """An adapter whose forge confirms every merge, or gives this answer on GitHub."""
    if forge == "github":
        api = runner.GitHub(policy(), apply=True)
        api.request = lambda path, method="GET", body=None: answer or {"merged": True, "sha": MERGE}
    else:
        api = forgejo.Forgejo(replace(policy(), forge="forgejo"), FORGEJO_URL, FORGEJO_TOKEN, apply=True)
        api._send = lambda method, url, body=None: ({}, None)
    api.pull = lambda number: merged_pull(number, HEAD)
    return api


@pytest.mark.parametrize(("forge", "change"), [
    *((forge, change) for forge in ("github", "forgejo") for change in (
        {"state": "open"}, {"merged": False}, {"merged": None}, {"head": {"sha": OTHER}},
        {"base": {"ref": "next"}}, {"base": None}, {"merge_commit_sha": None})),
    ("github", {"merge_commit_sha": "8" * 40})])
def test_a_read_that_contradicts_the_merge_is_not_reported_as_landed(forge, change):
    api = adapter(forge)
    api.merge(1, HEAD, "title", "")  # the unchanged answer proves the merge
    api.pull = lambda number: {**merged_pull(number, HEAD), **change}
    with pytest.raises(runner.ApiError, match="^merge_postcondition_unproven$") as caught:
        api.merge(1, HEAD, "title", "")
    assert type(caught.value) is runner.ApiError


@pytest.mark.parametrize("answer", [
    {"merged": False, "sha": MERGE}, {"sha": MERGE}, {"merged": True}, ["merged"]])
def test_an_answer_that_does_not_confirm_the_merge_is_not_reported_as_landed(answer):
    with pytest.raises(runner.ApiError, match="^merge_not_confirmed$") as caught:
        adapter("github", answer).merge(1, HEAD, "title", "")
    assert type(caught.value) is runner.ApiError


@pytest.mark.parametrize("after", [runner.ApiError("read_failed"), None])
@pytest.mark.parametrize("forge", ["github", "forgejo"])
def test_an_adapter_says_when_only_the_read_after_a_merge_failed(forge, after):
    def read(number):
        if after is not None:
            raise after

    api = adapter(forge)
    api.pull = read
    with pytest.raises(MergeLanded, match="merge_postcondition_unproven" if after is None
                       else "read_failed"):
        api.merge(1, HEAD, "title", "")


@pytest.mark.parametrize(("stderr", "status"), [
    ("gh: Head branch was modified (HTTP 409)\n", 409),
    ("gh: Not Found (HTTP 404)\ngh: This API operation needs a scope\n", 404),
    ("gh: HTTP 409 in a message\n", None), ("error connecting to github.com\n", None), (None, None)])
def test_the_github_adapter_reads_the_status_from_gh(monkeypatch, stderr, status):
    monkeypatch.setattr(subprocess, "run", lambda command, **_: subprocess.CompletedProcess(
        command, 1, stdout="", stderr=stderr))
    with pytest.raises(runner.ApiError, match="^github_api_failed$") as caught:
        runner.GitHub(policy()).pull(1)
    assert caught.value.status == status


# The command line ------------------------------------------------------------------


def test_a_failed_merge_run_prints_its_decisions_and_exits_1(monkeypatch, tmp_path, capsys):
    decision = {"number": 1, "merged": False, "reason": "github_api_failed"}

    def failed(api, policy, apply):
        raise runner.MergeRunFailed(runner.ApiError("github_api_failed", 403), [decision])

    monkeypatch.setattr(cli, "run_merge", failed)
    path = tmp_path / "policy.toml"
    path.write_text('[repository]\nname = "o/r"\nbase_branch = "main"\nforge = "github"\n'
                    '[review]\nreviewer_id = 42\nreviewer_login = "reviewer[bot]"\n'
                    'required_checks = ["checks"]\n[paths]\nordinary = ["README.md"]\n')
    assert cli.main(["merge", "--policy", str(path)]) == cli.EXIT_OPERATIONAL
    out, err = capsys.readouterr()
    assert json.loads(out) == {"mode": "merge", "apply": False, "result": [decision],
                               "error": "github_api_failed", "error_class": "http_error",
                               "http_status": 403, **texts("github_api_failed")}
    assert err == ("merge_guard_refused: github_api_failed\n"
                   "merge_guard_detail: error_class=http_error http_status=403\n"
                   + next_line("github_api_failed"))
