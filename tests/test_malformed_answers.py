"""An answer of the wrong shape ends in a documented refusal, never in a traceback."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from test_cli import texts
from test_forgejo import adapter as forgejo_adapter
from test_isolation import SUCCESS, THIRD, UNAVAILABLE, Several, run_review, verdicts
from test_merge_report import adapter
from test_runner import HEAD, OTHER, check, policy, pull, review

from merge_guard import cli, github
from merge_guard import engine as runner
from merge_guard import policy as mg
from merge_guard.forge import ApiError

RUN = subprocess.run
HUMAN = {**review(commit=OTHER), "user": {"id": 99, "login": "maint", "type": "User"}}
FORGES = pytest.mark.parametrize("forge", ["github", "forgejo"])


def answer(monkeypatch, stdout, stderr="", code=0):
    """Each ``gh`` call is a real process that writes these bytes, so the real decoding runs."""
    script = ("import sys; sys.stdout.buffer.write(bytes.fromhex(sys.argv[1])); "
              "sys.stderr.write(sys.argv[2]); sys.exit(int(sys.argv[3]))")
    commands = []

    def gh(command, **options):
        commands.append(command)
        return RUN([sys.executable, "-c", script, stdout.hex(), stderr, str(code)], **options)

    monkeypatch.setattr(subprocess, "run", gh)
    return commands


def refusal(monkeypatch, capsys, mode):
    """The one JSON object of a refused run."""
    monkeypatch.setattr(cli, "read_policy", lambda path: policy())
    assert cli.main([*mode, "--forge", "github"]) == cli.EXIT_OPERATIONAL
    return json.loads(capsys.readouterr().out)


# The engine, on both forges --------------------------------------------------------


@FORGES
@pytest.mark.parametrize("entry", [
    "text", {"number": 1, "head": "text"}, {"number": 1, "head": [HEAD]},
    {"number": 1, "head": {"sha": [HEAD]}}])
def test_an_entry_without_a_usable_head_holds_every_known_head(forge, entry):
    fake = Several({1: HEAD})
    fake.name = forge
    # Also the head that is listed after the entry.
    fake.pulls = lambda: [entry, {"number": 2, "head": {"sha": OTHER}}]
    with pytest.raises(ApiError, match=f"^{forge}_pull_listing_head_unusable$"):
        run_review(fake, event_head=THIRD)
    assert verdicts(fake) == dict.fromkeys((OTHER, THIRD), UNAVAILABLE)


RECORDS = [
    ({**HUMAN, "state": ["APPROVED"]}, None, "unknown_review_state"),
    ({**review(commit=OTHER), "state": ["APPROVED"]}, None, "unknown_review_state"),
    ({**HUMAN, "user": {**HUMAN["user"], "id": [99]}}, None, "invalid_review_identity"),
    (HUMAN, {"user": "text", "permission": "write"}, "maintainer_permission_unproven"),
    (HUMAN, {"user": {"id": 99}, "permission": ["write"]}, "maintainer_permission_unproven")]


@FORGES
@pytest.mark.parametrize(("record", "permission", "code"), RECORDS)
def test_a_malformed_review_or_permission_stays_on_its_pull_request(forge, record, permission, code):
    def several():
        fake = Several({1: HEAD, 2: OTHER}, reviews={2: [record]}, permission=permission)
        fake.name = forge
        return fake

    fake = several()
    with pytest.raises((ApiError, mg.Unusable), match=f"^{code}$"):
        run_review(fake)
    assert verdicts(fake) == {HEAD: SUCCESS, OTHER: UNAVAILABLE}
    decisions = runner.run_merge(several(), policy(), apply=False)
    assert {item["number"]: item["reason"] for item in decisions} == {1: "eligible", 2: code}


def test_a_check_whose_conclusion_is_not_text_is_refused():
    fake = Several({1: HEAD})
    fake.check_runs = lambda sha: [check(), {**check(), "id": 2, "name": "x", "conclusion": ["success"]}]
    assert runner.run_merge(fake, policy(), apply=True)[0]["reason"] == "invalid_check_run"
    assert fake.merged == []


def test_a_review_time_that_cannot_be_compared_is_never_an_approval():
    late = {**review(), "submitted_at": "9999-12-31T23:59:59Z"}
    fake = Several({1: HEAD, 2: OTHER}, reviews={1: [late]})
    with pytest.raises(mg.Unusable, match="^invalid_review_submitted_at$"):
        run_review(fake)
    assert verdicts(fake) == {HEAD: UNAVAILABLE, OTHER: SUCCESS}
    decisions = runner.run_merge(fake, policy(), apply=True)
    assert decisions[0]["reason"] == "invalid_review_submitted_at"
    assert fake.merged == [(2, OTHER)]


def base_reader(monkeypatch, forge, body):
    """``branch_head`` of the real adapter, for an answer with this body."""
    if forge == "github":
        answer(monkeypatch, json.dumps(body).encode())
        return github.GitHub(policy()).branch_head
    return forgejo_adapter([{
        "request": {"method": "GET", "path": "/repos/example/widgets/branches/main"},
        "response": {"status": 200, "body": body}}] * 2).branch_head


@pytest.mark.parametrize("mode", [["merge"], ["merge", "--apply"], ["batch"], ["explain", "--pr", "1"]])
@pytest.mark.parametrize(("forge", "body"), [
    *(("github", body) for body in (None, [], "text", {"object": None}, {"object": "text"},
                                    {"object": {"sha": [HEAD]}}, {"object": {"sha": "main"}})),
    *(("forgejo", body) for body in (None, [], {"commit": None}, {"commit": {"id": [HEAD]}},
                                     {"commit": {"id": "main"}}))])
def test_a_base_branch_without_a_readable_commit_stops_the_run(monkeypatch, capsys, mode, forge, body):
    fake = Several({1: HEAD, 2: OTHER})
    fake.branch_head = base_reader(monkeypatch, forge, body)
    monkeypatch.setattr(cli, "read_policy", lambda path: policy())
    monkeypatch.setattr(cli, "trusted_context", lambda *args: True)
    monkeypatch.setattr(cli, "GitHub", lambda policy, apply: fake)
    assert cli.main([*mode, "--forge", "github"]) == cli.EXIT_OPERATIONAL
    assert json.loads(capsys.readouterr().out)["error"] == "invalid_head"
    assert fake.merged == []


# The GitHub adapter ----------------------------------------------------------------


@pytest.mark.parametrize("mode", [["status"], ["merge"], ["batch"], ["explain", "--pr", "1"]])
@pytest.mark.parametrize(("stdout", "stderr", "code", "expected"), [
    (b'[{"number": "\xff"}]', "", 0, {"error": "github_response_unreadable"}),
    (b"\xff", "gh: HTTP 502\n", 1,
     {"error": "github_api_failed", "error_class": "http_error", "http_status": 502})])
def test_an_answer_that_is_not_utf8_is_one_json_refusal(monkeypatch, capsys, mode, stdout, stderr,
                                                        code, expected):
    answer(monkeypatch, stdout, stderr, code)
    assert refusal(monkeypatch, capsys, mode) == {
        "mode": mode[0], "apply": False, "result": None, **expected, **texts(expected["error"])}


@pytest.mark.parametrize(("read", "code"), [
    ("review_edit_state", "review_edit_state_unusable"), ("closing_issues", "closing_issues_unreadable")])
def test_a_graphql_answer_that_is_not_utf8_is_refused(monkeypatch, read, code):
    answer(monkeypatch, b'{"data": "\xff"}')
    with pytest.raises(ApiError, match=f"^{code}$"):
        getattr(github.GitHub(policy()), read)(1)


def test_a_cursor_that_no_command_can_take_is_refused(monkeypatch):
    info = {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": "\0"}}
    data = {"data": {"repository": {"pullRequest": {"reviews": info}}}}
    text = json.dumps(data)

    def gh(command, **options):
        return RUN([sys.executable, "-c", f"print({text!r})", *command], **options)

    monkeypatch.setattr(subprocess, "run", gh)
    with pytest.raises(ApiError, match="^review_edit_state_unusable$"):
        github.GitHub(policy()).review_edit_state(1)


@pytest.mark.parametrize("side", ["head", "base"])
def test_a_merged_pull_request_with_an_unreadable_side_is_not_proven(side):
    api = adapter("github")
    after = {**api.pull(1), side: "text"}
    api.pull = lambda number: after
    with pytest.raises(ApiError, match="^merge_postcondition_unproven$"):
        api.merge(1, HEAD, "title", "")


# The pull list: with a filter, ``gh`` names no status for a body that is not JSON.
HEADERS = "HTTP/2.0 {} x\nContent-Type: text/html\r\nX-Other: HTTP/2.0 500\r\n\r\n"
NOT_JSON = "invalid character '<' looking for beginning of value\n"


@pytest.mark.parametrize(("status", "detail"), [
    (502, {"error_class": "http_error", "http_status": 502}), (200, {"error_class": "no_status"})])
def test_the_pull_list_keeps_the_status_of_an_error(monkeypatch, capsys, status, detail):
    commands = answer(monkeypatch, HEADERS.format(status).encode(), NOT_JSON, 1)
    assert refusal(monkeypatch, capsys, ["status"]) == {
        "mode": "status", "apply": False, "result": None, "error": "github_api_failed", **detail,
        **texts("github_api_failed")}
    assert commands[0][-3:] == ["--include", "--jq", github.PULL_LIST_FIELDS]


def test_the_pull_list_is_read_after_its_headers(monkeypatch):
    listing = [{"number": 1, "head": {"sha": pull()["head"]["sha"]}}]
    answer(monkeypatch, HEADERS.format(200).encode() + json.dumps(listing).encode())
    assert github.GitHub(policy()).pulls() == listing
