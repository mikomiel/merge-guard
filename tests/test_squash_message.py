"""The gate writes its commit from the title and the description it decided on."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace

import pytest
from forge_replay import FORGEJO_TOKEN, FORGEJO_URL
from test_isolation import THIRD, Several
from test_merge_report import Merging, merged_pull, not_merged
from test_reviewed_head_engine import Edits, record, strict
from test_runner import HEAD, MERGE, OTHER, TITLE, policy, pull

from merge_guard import cli, forgejo
from merge_guard import engine as runner
from merge_guard import policy as mg

UNSET = object()


@pytest.mark.parametrize(("body", "message"), [
    (None, ""), ("", ""), (" \r\n\t\n", ""),
    ("Text.", "Text."),
    ("\n \n    indented\n\nText.  \n\n", "    indented\n\nText."),
    ("One.\r\nTwo.\rThree.", "One.\nTwo.\nThree."),
    ("Text.\n\nCloses #3", "Text.\n\nCloses #3"),
    ("BREAKING CHANGE: x\nSigned-off-by: A <a@example.com>",
     "BREAKING CHANGE: x\nSigned-off-by: A <a@example.com>"),
    # Every spelling of the trailer, wherever the line is.
    ("Co-authored-by: A <a@example.com>", ""),
    ("One.\r\nco-Authored-By : A\r\n\t CO-AUTHORED-BY:B\r\nTwo.", "One.\nTwo."),
    ("```\nCo-authored-by: A\n```", "```\n```"),
    # A mention is not the trailer.
    ("- Co-authored-by: A\n> Co-authored-by: B\nA Co-authored-by: line.\nCo-authored-by A",
     "- Co-authored-by: A\n> Co-authored-by: B\nA Co-authored-by: line.\nCo-authored-by A"),
    ("x" * 300_000, "x" * 300_000),
])
def test_the_message_is_the_description_without_co_author_lines(body, message):
    assert mg.squash_message({**pull(7), "body": body}) == (f"{TITLE} (#7)", message)


@pytest.mark.parametrize("title", ["fix: a b", "  fix:\ta\r\n b "])
def test_the_title_is_one_line_with_the_number(title):
    assert mg.squash_message({**pull(7), "title": title}) == ("fix: a b (#7)", "")


UNUSABLE = [("title", UNSET), ("title", None), ("title", ""), ("title", " \n"), ("title", 5),
            ("body", UNSET), ("body", 5), ("body", ["x"])]


@pytest.mark.parametrize("apply", [True, False])
@pytest.mark.parametrize(("name", "value"), UNUSABLE)
def test_an_unusable_text_refuses_that_pull_request_alone(name, value, apply):
    current = {**pull(1, HEAD), name: value}
    if value is UNSET:
        del current[name]
    fake = Several({1: HEAD, 2: OTHER}, {1: ("pull", 2, current)})
    assert runner.run_merge(fake, policy(), apply=apply) == [
        {"number": 1, "head": HEAD, "eligible": False, "merged": False,
         "reason": "pull_text_unusable"},
        {"number": 2, "head": OTHER, "eligible": True, "merged": apply, "reason": "eligible"}]
    assert fake.merged == ([(2, OTHER)] if apply else [])


def test_the_commit_gets_the_text_of_the_read_that_the_decision_used():
    # The description changes after the listing, and again after the decision.
    fake = Several({1: HEAD}, {1: ("pull", 2, {**pull(1, HEAD), "body": "Decided."})})
    checks = fake.check_runs

    def edited(sha):
        if fake.calls.get(("pull", 1)) == 2:
            fake.broken[1] = ("pull", 1, {**pull(1, HEAD), "body": "Edited."})
        return checks(sha)

    fake.check_runs = edited
    assert runner.run_merge(fake, policy(), apply=True)[0]["merged"] is True
    assert fake.pull(1)["body"] == "Edited."
    assert fake.texts == [(f"{TITLE} (#1)", "Decided.")]


@pytest.mark.parametrize(("body", "message"), [(None, ""), ("Text.\nCo-authored-by: A", "Text.")])
@pytest.mark.parametrize(("method", "title"), [
    ("squash", "fix: a b (#12)"), ("merge", "Merge pull request #12: fix: a b")])
def test_each_method_has_its_title_and_the_same_message(method, title, body, message):
    current = {**pull(12), "title": "  fix:\ta\r\n b ", "body": body}
    assert mg.merge_text(current, replace(policy(), merge_method=method)) == (title, message)


def test_a_merge_commit_run_lands_and_prints_the_same_json_as_a_squash(monkeypatch, capsys):
    monkeypatch.setattr(cli, "trusted_context", lambda policy, mode: True)
    printed, texts = [], []
    for method in ("squash", "merge"):
        fake = Edits([{1: record()}])
        chosen = replace(strict(), forge="github", merge_method=method)
        monkeypatch.setattr(cli, "GitHub", lambda policy, apply, fake=fake: fake)
        monkeypatch.setattr(cli, "read_policy", lambda path, chosen=chosen: chosen)
        assert cli.main(["merge", "--apply"]) == cli.EXIT_OK
        printed.append(json.loads(capsys.readouterr().out))
        texts += fake.texts
    assert printed[0] == printed[1]
    assert printed[1]["result"] == [
        {"number": 1, "head": HEAD, "eligible": True, "merged": True, "reason": "eligible"}]
    assert texts == [(f"{TITLE} (#1)", ""), (f"Merge pull request #1: {TITLE}", "")]


@pytest.mark.parametrize("method", ["squash", "merge"])
@pytest.mark.parametrize("message", ["Text.\n\nCloses #3", ""])
def test_the_request_names_the_method_the_head_and_the_text(monkeypatch, message, method):
    sent = []

    def gh(command, input=None, **_):
        sent.append((command[5:7], json.loads(input)))
        return subprocess.CompletedProcess(command, 0, json.dumps({"merged": True, "sha": MERGE}), "")

    monkeypatch.setattr(subprocess, "run", gh)
    api = runner.GitHub(replace(policy(), merge_method=method), apply=True)
    api.pull = lambda number: merged_pull(number, HEAD)
    api.merge(1, HEAD, "fix: a (#1)", message)
    assert sent == [(["PUT", "repos/o/r/pulls/1/merge"], {
        "sha": HEAD, "merge_method": method, "commit_title": "fix: a (#1)",
        "commit_message": message})]


@pytest.mark.parametrize("method", ["squash", "merge"])
def test_forgejo_gets_the_method_and_the_head_and_no_text(method):
    chosen = replace(policy(), forge="forgejo", merge_method=method)
    api = forgejo.Forgejo(chosen, FORGEJO_URL, FORGEJO_TOKEN, apply=True)
    sent = []
    api._send = lambda *request: sent.append(request)
    api.pull = lambda number: merged_pull(number, HEAD)
    api.merge(1, HEAD, "fix: a (#1)", "Text.")
    assert sent == [("POST", f"{FORGEJO_URL}/api/v1/repos/o/r/pulls/1/merge",
                     {"Do": method, "head_commit_id": HEAD})]


@pytest.mark.parametrize("method", ["rebase", "", None])
def test_an_adapter_with_an_unknown_method_makes_no_request(monkeypatch, method):
    def request(*_, **__):
        raise AssertionError("a request was made")

    monkeypatch.setattr(subprocess, "run", request)
    unknown = replace(policy(), merge_method=method)
    other = forgejo.Forgejo(replace(unknown, forge="forgejo"), FORGEJO_URL, FORGEJO_TOKEN,
                            apply=True)
    other._send = request
    for api in (runner.GitHub(unknown, apply=True), other):
        with pytest.raises(runner.ApiError, match="merge_write_refused"):
            api.merge(1, HEAD, "title", "")


def test_a_text_that_github_refuses_stops_no_other_merge_and_is_never_printed(
        monkeypatch, capsys):
    text = "private-marker " * 20_000

    class Refusing(Merging):
        """GitHub refuses the text of 1 through the real adapter, and repeats it in its answer."""

        def merge(self, number, sha, title, message):
            super().merge(number, sha, title, message)
            if number == 1:
                runner.GitHub(policy(), apply=True).merge(number, sha, title, message)

    def gh(command, input=None, **_):
        assert json.loads(input)["commit_message"] == text.strip()  # whole, not cut
        return subprocess.CompletedProcess(command, 1, input, f"gh: {text} (HTTP 422)\n")

    fake = Refusing({1: HEAD, 2: OTHER, 3: THIRD})
    fake.prs[0] = {**not_merged(1, HEAD), "body": text}
    monkeypatch.setattr(subprocess, "run", gh)
    monkeypatch.setattr(cli, "GitHub", lambda policy, apply: fake)
    monkeypatch.setattr(cli, "trusted_context", lambda policy, mode: True)
    monkeypatch.setattr(cli, "read_policy", lambda path: replace(policy(), forge="github"))
    assert cli.main(["merge", "--apply"]) == cli.EXIT_OK
    out, err = capsys.readouterr()
    assert json.loads(out)["result"] == [
        {"number": 1, "head": HEAD, "eligible": True, "merged": False,
         "reason": "github_api_failed", "error_class": "http_error", "http_status": 422},
        {"number": 2, "head": OTHER, "eligible": True, "merged": True, "reason": "eligible"}]
    assert "private-marker" not in out + err
