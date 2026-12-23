"""How the GitHub adapter reads its lists: every page, bounded, and at the right path."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace
from urllib.parse import parse_qs

import pytest
from test_runner import COMMITTED_AT, HEAD, OTHER, policy, pull, review, status

from merge_guard import github
from merge_guard import policy as mg
from merge_guard.forge import ApiError

RUN = subprocess.run
NEEDS_JQ = pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")
#: GitHub allows 65,536 characters in a description. This one takes four bytes.
LONGEST = "\U0001f600" * 65_536
FOREIGN = [{**status(), "context": "other"}] * 100


def jq(text):
    return RUN(["jq", "-c", github.PULL_LIST_FIELDS], input=text, text=True,
               capture_output=True, check=False)


def serve(monkeypatch, page, filtered=False):
    """Answer ``gh api`` with ``page(n)``. Returns the (method, path) of each request.

    With ``filtered`` the filter of the command runs on the answer, as in ``gh``.
    """
    asked = []

    def gh(command, **_):
        method, path = command[5:7]
        asked.append((method, path))
        if method != "GET":
            return subprocess.CompletedProcess(command, 0, "{}", "")
        answer = page(int(parse_qs(path.partition("?")[2]).get("page", ["1"])[0]))
        if answer is None:
            return subprocess.CompletedProcess(command, 1, "", "gh: down (HTTP 502)\n")
        text = json.dumps(answer, ensure_ascii=False)
        if filtered and "--jq" in command:
            assert command[command.index("--jq") + 1] == github.PULL_LIST_FIELDS
            return jq(text)
        return subprocess.CompletedProcess(command, 0, text, "")

    monkeypatch.setattr(subprocess, "run", gh)
    return asked


# Paging ----------------------------------------------------------------------------


def test_a_review_on_the_second_page_counts(monkeypatch):
    first = [{**review(), "id": number} for number in range(1, 101)]
    later = {**review("CHANGES_REQUESTED"), "id": 101}
    asked = serve(monkeypatch, {1: first, 2: [later]}.get)
    reviews = github.GitHub(policy()).reviews(1)
    assert reviews == [*first, later]
    assert mg.review_verdict(reviews, HEAD, "author", set(), policy(), COMMITTED_AT) == (
        "failure", "changes_requested")
    assert asked == [("GET", f"repos/o/r/pulls/1/reviews?per_page=100&page={page}")
                     for page in (1, 2)]


@pytest.mark.parametrize(("read", "argument"), [
    ("pulls", ()), ("reviews", (1,)), ("statuses", (HEAD,))])
def test_a_list_is_read_to_its_end_or_refused(monkeypatch, read, argument):
    entry = {"number": 1, "head": {"sha": HEAD}}
    serve(monkeypatch, lambda page: [entry] * (100 if page < 10 else 99))
    assert len(getattr(github.GitHub(policy()), read)(*argument)) == 999
    asked = serve(monkeypatch, lambda page: [entry] * 100)
    with pytest.raises(ApiError, match="^github_pagination_exhausted$"):
        getattr(github.GitHub(policy()), read)(*argument)
    assert len(asked) == 10


# The list of open pull requests ----------------------------------------------------


@NEEDS_JQ
def test_long_descriptions_do_not_make_the_pull_list_unreadable(monkeypatch):
    first = [pull(number, HEAD, body=LONGEST) for number in range(1, 101)]
    assert len(json.dumps(first, ensure_ascii=False).encode()) > 6 * github.MAX_RESPONSE_BYTES
    serve(monkeypatch, {1: first, 2: [pull(101, OTHER)]}.get, filtered=True)
    assert github.GitHub(policy()).pulls() == [
        *({"number": number, "head": {"sha": HEAD}} for number in range(1, 101)),
        {"number": 101, "head": {"sha": OTHER}}]


@NEEDS_JQ
def test_the_pull_list_filter_never_drops_an_entry():
    entries = [{"number": 1, "head": None}, {"head": {}}, {"number": 3, "head": {"sha": HEAD}},
               {"number": 4, "head": "text"}, "text"]
    nothing = {"number": None, "head": {"sha": None}}
    assert json.loads(jq(json.dumps(entries)).stdout) == [
        {**nothing, "number": 1}, nothing, {"number": 3, "head": {"sha": HEAD}},
        {**nothing, "number": 4}, nothing]
    # An answer that is not a list must not become an empty one.
    assert json.loads(jq("{}").stdout) == {}


@pytest.mark.parametrize(("branch", "query", "path"), [
    ("C++", "C%2B%2B", "C%2B%2B"), ("a&b#c%d", "a%26b%23c%25d", "a%26b%23c%25d"),
    ("release/1.0", "release%2F1.0", "release/1.0")])
def test_the_base_branch_is_encoded_in_a_request(monkeypatch, branch, query, path):
    asked = serve(monkeypatch, lambda page: [])
    api = github.GitHub(replace(policy(), base_branch=branch))
    assert api.pulls() == []
    serve_head = serve(monkeypatch, lambda page: {"object": {"sha": HEAD}})
    assert api.branch_head(branch) == HEAD
    assert asked == [("GET", f"repos/o/r/pulls?state=open&base={query}&per_page=100&page=1")]
    assert serve_head == [("GET", f"repos/o/r/git/ref/heads/{path}")]


# The gate's own status -------------------------------------------------------------


@pytest.mark.parametrize(("pages", "reads", "posts"), [
    ([[status(), *FOREIGN[1:]]], 1, 0),                            # unchanged, on page 1
    ([FOREIGN, [status()]], 2, 0),                                 # unchanged, on page 2
    ([FOREIGN, [status(rid=2, state="pending"), status()]], 2, 1),  # the newest one differs
    ([[]], 1, 1),
    ([FOREIGN] * 10, 10, 1)])                                      # not read to the end
def test_publish_reads_up_to_the_newest_gate_status(monkeypatch, pages, reads, posts):
    asked = serve(monkeypatch, lambda page: pages[page - 1])
    github.GitHub(policy(), apply=True).publish(HEAD, "success", "approved_at_head")
    assert [method for method, _ in asked] == ["GET"] * reads + ["POST"] * posts


def test_publish_refuses_when_a_status_page_cannot_be_read(monkeypatch):
    asked = serve(monkeypatch, {1: FOREIGN}.get)
    with pytest.raises(ApiError, match="^github_api_failed$"):
        github.GitHub(policy(), apply=True).publish(HEAD, "success", "approved_at_head")
    assert [method for method, _ in asked] == ["GET", "GET"]


def test_publish_refuses_a_malformed_status(monkeypatch):
    asked = serve(monkeypatch, lambda page: [{**status(), "id": None}])
    with pytest.raises(ApiError, match="^github_status_unusable$"):
        github.GitHub(policy(), apply=True).publish(HEAD, "success", "approved_at_head")
    assert [method for method, _ in asked] == ["GET"]


def test_a_status_write_needs_apply(monkeypatch):
    asked = serve(monkeypatch, lambda page: [])
    with pytest.raises(ApiError, match="^write_disabled$"):
        github.GitHub(policy()).publish(HEAD, "success", "approved_at_head")
    assert [method for method, _ in asked] == ["GET"]
