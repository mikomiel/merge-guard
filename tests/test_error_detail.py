"""The cause behind a code: how a request failed, and why a pull request is not clean."""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error

import pytest
from test_cli import next_line, texts
from test_forgejo import FORGEJO_TOKEN, FORGEJO_URL, Raising
from test_isolation import SUCCESS, THIRD, UNAVAILABLE, Several, verdicts
from test_merge_report import adapter
from test_runner import HEAD, OTHER, policy, pull

from merge_guard import cli, forgejo
from merge_guard import engine as runner
from merge_guard.forge import MergeLanded

TIMEOUT = runner.ApiError("github_transport_unavailable", error_class="timeout")


@pytest.fixture
def sleeps(monkeypatch):
    calls = []
    monkeypatch.setattr(runner.time, "sleep", calls.append)
    return calls


def unclean(number, head, mergeable, state):
    return {**pull(number, head), "mergeable": mergeable, "mergeable_state": state}


def run(fake, apply=True):
    return runner.run_merge(fake, policy(), apply=apply)


# Mergeability ----------------------------------------------------------------------


@pytest.mark.parametrize(("mergeable", "state", "expected"), [
    (True, "behind", "behind"), (False, "dirty", "conflict"), (True, "blocked", "blocked"),
    (True, "unstable", "unstable"), (True, "has_hooks", "other"), (True, ["x"], "other"),
    (False, None, "conflict"), (None, "unknown", "not_computed"), (True, "unknown", "not_computed"),
    (None, None, "not_computed")])
def test_a_decision_names_the_state_that_is_not_clean(sleeps, mergeable, state, expected):
    fake = Several({1: HEAD, 2: OTHER}, {1: ("pull", 2, unclean(1, HEAD, mergeable, state))})
    assert run(fake) == [
        {"number": 1, "head": HEAD, "eligible": False, "merged": False,
         "reason": "mergeability_not_clean", "mergeability": expected},
        {"number": 2, "head": OTHER, "eligible": True, "merged": True, "reason": "eligible"}]
    assert sleeps == ([5.0] if expected == "not_computed" else [])
    assert fake.calls["pull", 1] == (3 if expected == "not_computed" else 2)


class Computing(Several):
    """The second read finds no mergeability yet; ``later`` is what the third one gives."""

    def __init__(self, heads, later):
        super().__init__(heads)
        self.later = later

    def pull(self, number):
        answer = super().pull(number)
        if number not in self.later or self.calls["pull", number] < 2:
            return answer
        if self.calls["pull", number] == 2:
            return unclean(number, answer["head"]["sha"], None, "unknown")
        if isinstance(self.later[number], Exception):
            raise self.later[number]
        return self.later[number]


def test_a_pull_request_merges_when_the_mergeability_is_ready_after_the_wait(sleeps):
    fake = Computing({1: HEAD, 2: OTHER}, {1: pull(1, HEAD)})
    run(fake)
    assert (fake.merged, sleeps) == ([(1, HEAD)], [5.0])


@pytest.mark.parametrize(("later", "reason", "merged"), [
    (TIMEOUT, "github_transport_unavailable", [(2, OTHER)]),
    (pull(1, OTHER), "refs_changed", [])])
def test_the_read_after_the_wait_is_checked_like_the_one_before(sleeps, later, reason, merged):
    fake = Computing({1: HEAD, 2: OTHER}, {1: later})
    assert run(fake)[0]["reason"] == reason
    assert fake.merged == merged  # a head that 1 moved to is shared


def test_one_run_waits_for_three_pull_requests_at_most(sleeps):
    heads = {number: str(number) * 40 for number in range(1, 6)}
    fake = Computing(heads, {number: unclean(number, head, None, None)
                             for number, head in heads.items()})
    assert {item["mergeability"] for item in run(fake)} == {"not_computed"}
    assert sleeps == [5.0] * 3


# Requests that failed --------------------------------------------------------------


@pytest.mark.parametrize("read", ["pull", "review_edit_state"])
@pytest.mark.parametrize(("outcome", "detail"), [
    (subprocess.TimeoutExpired("gh", 30), {"error_class": "timeout"}),
    (OSError("no gh"), {"error_class": "no_status"}),
    ((1, "", "secret-value\n"), {"error_class": "no_status"}),
    ((1, "secret-value", "gh: secret-value (HTTP 403)\n"),
     {"error_class": "http_error", "http_status": 403}),
    ((1, "<html>secret-value</html>", "gh: HTTP 502\n"),
     {"error_class": "http_error", "http_status": 502}),
    ((1, "", "gh: HTTP 502 secret-value\n"), {"error_class": "no_status"}),
    ((0, "x" * (4 * 1024 * 1024 + 1), ""), {"error_class": "too_large"})])
def test_the_github_adapter_names_how_a_request_failed(monkeypatch, read, outcome, detail):
    def gh(command, **_):
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(command, *outcome)

    monkeypatch.setattr(subprocess, "run", gh)
    with pytest.raises(runner.ApiError) as caught:
        getattr(runner.GitHub(policy()), read)(1)
    assert caught.value.detail == detail


@pytest.mark.parametrize(("error", "detail"), [
    (TimeoutError("slow"), {"error_class": "timeout"}),
    (urllib.error.URLError(TimeoutError("slow")), {"error_class": "timeout"}),
    (urllib.error.URLError("refused"), {"error_class": "no_status"}),
    (urllib.error.HTTPError(FORGEJO_URL, 403, "secret-value", {}, io.BytesIO(b"secret-value")),
     {"error_class": "http_error", "http_status": 403})])
def test_the_forgejo_adapter_names_how_a_request_failed(error, detail):
    api = forgejo.Forgejo(runner.mg.require_forge(policy(), "forgejo"), FORGEJO_URL,
                          FORGEJO_TOKEN, opener=Raising(error))
    with pytest.raises(runner.ApiError) as caught:
        api.branch_head("main")
    assert caught.value.detail == detail


@pytest.mark.parametrize("forge", ["github", "forgejo"])
def test_a_landed_merge_keeps_the_detail_of_the_read_that_failed(forge):
    def read(number):
        raise runner.ApiError("read_failed", 502)

    api = adapter(forge)
    api.pull = read
    with pytest.raises(MergeLanded) as caught:
        api.merge(1, HEAD, "title", "")
    assert caught.value.detail == {"error_class": "http_error", "http_status": 502}


@pytest.mark.parametrize("broken", [("pull", 1), ("reviews", 2)])
def test_a_decision_and_the_failed_run_carry_the_detail(broken):
    error = runner.ApiError("github_api_failed", 403)
    fake = Several({1: HEAD}, {1: (*broken, error)})
    with pytest.raises(runner.MergeRunFailed) as caught:
        run(fake)
    assert caught.value.detail == {"error_class": "http_error", "http_status": 403}
    assert caught.value.decisions == [{
        "number": 1, "head": HEAD, "eligible": False, "merged": False,
        "reason": "github_api_failed", "error_class": "http_error", "http_status": 403}]


def test_a_failed_status_write_names_its_cause():
    fake = Several({1: HEAD}, {1: ("pull", 1, TIMEOUT)})

    def publish(sha, state, description):
        raise runner.ApiError("github_api_failed", 403)

    fake.publish = publish
    with pytest.raises(runner.ApiError, match="^review_publication_incomplete$") as caught:
        runner.run_review(fake, policy(), apply=True, event_head=None)
    assert caught.value.detail == {"error_class": "http_error", "http_status": 403}


@pytest.mark.parametrize(("error", "second"), [
    (runner.ApiError("x", 404), "merge_guard_detail: error_class=http_error http_status=404\n"),
    (TIMEOUT, "merge_guard_detail: error_class=timeout\n"),
    (runner.ApiError("x"), ""), (runner.mg.Unusable("x"), "")])
def test_a_refusal_keeps_its_line_and_the_detail_follows(monkeypatch, tmp_path, capsys, error, second):
    def failed(*_):
        raise error

    monkeypatch.setattr(cli, "read_policy", lambda path: policy())
    monkeypatch.setattr(cli, "run_review", failed)
    assert cli.main(["status", "--forge", "github"]) == cli.EXIT_OPERATIONAL
    out, err = capsys.readouterr()
    assert err == (f"merge_guard_refused: {error}\n{second}"
                   + (next_line(str(error)) if error is TIMEOUT else ""))
    assert json.loads(out) == {"mode": "status", "apply": False, "result": None, "error": str(error),
                               **texts(str(error)), **getattr(error, "detail", {})}


@pytest.mark.parametrize("mode", [["status"], ["review"], ["merge"], ["batch"], ["explain", "--pr", "1"]])
def test_a_refusal_never_holds_the_answer_of_the_forge_or_a_token(monkeypatch, capsys, mode):
    monkeypatch.setenv("GH_TOKEN", "secret-value")
    monkeypatch.setattr(cli, "read_policy", lambda path: policy())
    monkeypatch.setattr(subprocess, "run", lambda command, **_: subprocess.CompletedProcess(
        command, 1, '{"message": "secret-value"}', "gh: secret-value (HTTP 403)\n"))
    assert cli.main([*mode, "--forge", "github"]) == cli.EXIT_OPERATIONAL
    out, err = capsys.readouterr()
    assert json.loads(out) == {"mode": mode[0], "apply": False, "result": None,
                               "error": "github_api_failed", "error_class": "http_error", "http_status": 403,
                               **texts("github_api_failed")}
    assert err.endswith("http_status=403\n" + next_line("github_api_failed"))
    assert "secret-value" not in out + err


# A forge that does not answer --------------------------------------------------------


class Silent(Several):
    """Each read of these pull requests takes 30 seconds and then fails with ``error``."""

    def __init__(self, heads, silent, monkeypatch, error=TIMEOUT):
        super().__init__(heads)
        self.silent, self.error, self.clock = silent, error, 0.0
        monkeypatch.setattr(runner.time, "perf_counter", lambda: self.clock)

    def pull(self, number):
        answer = super().pull(number)
        if number in self.silent:
            self.clock += 30
            raise self.error
        return answer


HEADS = {number: str(number) * 40 for number in range(1, 8)}


def test_a_review_run_stops_reading_a_silent_forge_and_still_writes_every_pending(monkeypatch):
    fake = Silent(HEADS, HEADS, monkeypatch)
    with pytest.raises(runner.ApiError, match="^github_transport_unavailable$"):
        runner.run_review(fake, policy(), apply=True, event_head=None)
    assert fake.clock == 120
    assert verdicts(fake) == dict.fromkeys(HEADS.values(), UNAVAILABLE)


def test_a_review_run_names_the_heads_whose_checks_it_did_not_read(monkeypatch):
    fake = Silent(HEADS, {}, monkeypatch)

    def check_runs(sha):
        fake.clock += 30
        raise TIMEOUT

    fake.check_runs = check_runs
    runner.run_review(fake, policy(), apply=True, event_head=None)
    reasons = ["github_transport_unavailable"] * 4 + ["forge_read_time_exhausted"] * 3
    assert verdicts(fake) == {
        head: ("pending", f"required_check_unknown: {reason}")
        for head, reason in zip(HEADS.values(), reasons, strict=True)}


def test_a_merge_run_names_the_pull_requests_that_it_did_not_read(monkeypatch):
    fake = Silent(HEADS, HEADS, monkeypatch)
    with pytest.raises(runner.MergeRunFailed, match="^github_transport_unavailable$") as caught:
        run(fake)
    assert [item["reason"] for item in caught.value.decisions] == (
        ["github_transport_unavailable"] * 4 + ["forge_read_time_exhausted"] * 3)


def test_nothing_merges_after_the_time_is_used_up(monkeypatch):
    fake = Silent(HEADS, {2, 3, 4, 5}, monkeypatch)
    with pytest.raises(runner.MergeRunFailed) as caught:
        run(fake)
    assert caught.value.decisions[4]["reason"] == "forge_read_time_exhausted"
    assert (fake.merged, fake.calls["pull", 1]) == ([], 1)


def test_the_read_before_a_merge_counts_for_the_time(monkeypatch):
    fake = Silent(HEADS, {}, monkeypatch)
    read = fake.pull

    def pull_just_before_the_merge(number):
        answer = read(number)
        if fake.calls["pull", number] == 3:
            fake.clock += 30
            raise TIMEOUT
        return answer

    fake.pull = pull_just_before_the_merge
    with pytest.raises(runner.MergeRunFailed, match="^github_transport_unavailable$") as caught:
        run(fake)
    assert [item["reason"] for item in caught.value.decisions] == (
        ["github_transport_unavailable"] * 4 + ["forge_read_time_exhausted"] * 3)
    assert (fake.merged, fake.clock) == ([], 120)


def test_an_answered_error_does_not_use_up_the_time(monkeypatch):
    fake = Silent({**HEADS, 8: THIRD}, HEADS, monkeypatch, runner.ApiError("github_api_failed", 502))
    with pytest.raises(runner.ApiError, match="^github_api_failed$"):
        runner.run_review(fake, policy(), apply=True, event_head=None)
    assert fake.calls["pull", 7] == 1
    assert verdicts(fake)[THIRD] == SUCCESS
