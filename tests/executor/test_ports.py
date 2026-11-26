"""The forge port: what the executor requires of the forge client of a repository.

`ForgePort` names the members that the executor calls on that client. The batch merge takes it
from `forge_for`, which returns what `merge_open_prs.forge_factory` builds for the repository.
The merge train takes it from the `_backend_for` method of its host. The executor reads a status
only through the port's `http_status` and `response_is_2xx` and never parses a result itself, so
each test below gives the port a verdict that the text of the result contradicts.
"""

from __future__ import annotations

import inspect
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from merge_guard.executor import contracts, merge_open_prs, train
from merge_guard.executor.ports import ForgePort

# The methods of the port, and its one data member.
METHODS = frozenset({
    "open_pulls", "mergeable", "not_green_reason", "merge", "http_status", "response_is_2xx",
    "list_pulls_by_head", "create_pr", "write_description", "merge_pr", "add_pr_comment",
    "close_pr", "actions_runs_for_workflow", "actions_run_jobs",
})
MEMBERS = METHODS | {"repository"}

FORGE_REPOSITORY = "acme/core-repo"
HEAD, SECOND, BASE = "a" * 40, "d" * 40, "b" * 40
CANDIDATES = ("e" * 40, "f" * 40)
FAMILY = f"train/{BASE[:12]}-5"
TRAIN_PR, MEMBER_PR, OTHER_PR, PREFIX_PR = 5, 6, 7, 8


def _finished(code: int = 0, *, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["forge"], code, stdout=stdout, stderr=stderr)


def _repository(tmp_path: Path) -> merge_open_prs.Repository:
    return merge_open_prs.Repository("core-repo", tmp_path, "forgejo", FORGE_REPOSITORY)


def _refusal(error: BaseException) -> tuple[str | None, dict[str, object]]:
    return contracts.refusal_code(error), contracts.refusal_context(error)


class FakeForge:
    """A host's forge client that a test scripts, and that records what the executor asked.

    `http_status` answers *status* and `response_is_2xx` answers *is_2xx*, whatever the
    text of the result says. Each refuses a result that this client did not return itself,
    so the executor must hand back what it was given. Every call that returns a result
    returns *result*.
    """

    def __init__(self, repository, *, result=None, status=200, is_2xx=True, pulls=()):
        self.repository = repository
        self.result = _finished() if result is None else result
        self.status = status
        self.is_2xx = is_2xx
        self.pulls = list(pulls)
        self.calls = []
        self.asked = []

    def _call(self, method, *arguments):
        self.calls.append((method, *arguments))
        return self.result

    def _verdict(self, method, result):
        assert result is self.result, f"{method} was asked about a result that this client did not return"
        self.asked.append(method)

    def open_pulls(self):
        self.calls.append(("open_pulls",))
        return list(self.pulls)

    def mergeable(self, pull):
        return "MERGEABLE"

    def not_green_reason(self, pull):
        return None

    def merge(self, pull):
        return 0, ""

    def http_status(self, result):
        self._verdict("http_status", result)
        return self.status

    def response_is_2xx(self, result):
        self._verdict("response_is_2xx", result)
        return self.is_2xx

    def list_pulls_by_head(self, runner, cwd, forge_repository, branch):
        return self._call("list_pulls_by_head", forge_repository, branch)

    def create_pr(self, runner, cwd, forge_repository, title, head, base, label):
        return self._call("create_pr", forge_repository, title, head, base, label)

    def write_description(self, runner, cwd, forge_repository, pr, body):
        return self._call("write_description", forge_repository, pr, body)

    def merge_pr(self, runner, cwd, forge_repository, pr, head, *, merge_message=None):
        return self._call("merge_pr", forge_repository, pr, head)

    def add_pr_comment(self, runner, cwd, forge_repository, pr, body):
        return self._call("add_pr_comment", forge_repository, pr, body)

    def close_pr(self, runner, cwd, forge_repository, pr):
        return self._call("close_pr", forge_repository, pr)

    def actions_runs_for_workflow(self, runner, cwd, forge_repository, workflow, ref, limit):
        return self._call("actions_runs_for_workflow", forge_repository, workflow, ref, limit)

    def actions_run_jobs(self, runner, cwd, forge_repository, run, limit):
        return self._call("actions_run_jobs", forge_repository, run, limit)


# -- the port ---------------------------------------------------------------------


def _methods(protocol: type) -> set[str]:
    """The public methods that *protocol* declares, read from its own namespace."""
    return {name for name, value in vars(protocol).items()
            if not name.startswith("_") and callable(value)}


def _stub(without: str | None = None) -> object:
    """An object with the members of the port and no other, less the one that *without* names."""
    methods = {name: lambda self, *arguments, **keywords: None for name in METHODS - {without}}
    stub = type("Stub", (), methods)()
    if without != "repository":
        stub.repository = object()
    return stub


def test_the_port_declares_exactly_these_members():
    assert _methods(ForgePort) == METHODS
    assert set(ForgePort.__annotations__) == {"repository"}


def test_an_object_with_every_member_satisfies_the_port():
    assert isinstance(_stub(), ForgePort)


@pytest.mark.parametrize("name", sorted(MEMBERS))
def test_an_object_without_a_member_does_not_satisfy_the_port(name):
    assert not isinstance(_stub(without=name), ForgePort)


def test_a_fake_with_the_members_satisfies_the_port(tmp_path):
    assert isinstance(FakeForge(_repository(tmp_path)), ForgePort)


@pytest.mark.parametrize("name", sorted(METHODS))
def test_a_fake_method_takes_the_arguments_that_the_port_declares(name, tmp_path):
    """The executor passes each argument by position, so the fake must accept that many."""
    declared = inspect.signature(getattr(ForgePort, name))
    served = inspect.signature(getattr(FakeForge(_repository(tmp_path)), name))
    positional = [parameter for parameter in declared.parameters.values()
                  if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)]
    keywords = {parameter.name: None for parameter in declared.parameters.values()
                if parameter.kind is parameter.KEYWORD_ONLY}
    served.bind(*[None] * (len(positional) - 1), **keywords)  # the port's `self` is no argument


# -- the seam of the batch merge --------------------------------------------------


def test_forge_for_returns_the_port_that_the_factory_builds(monkeypatch, tmp_path):
    repository = _repository(tmp_path)
    forge = FakeForge(repository)
    asked = []

    def factory(record):
        asked.append(record)
        return forge

    monkeypatch.setattr(merge_open_prs, "forge_factory", factory)

    assert merge_open_prs.forge_for(repository) is forge
    assert asked == [repository]
    assert isinstance(forge, ForgePort)


def test_forge_for_refuses_while_no_factory_is_set(monkeypatch, tmp_path):
    monkeypatch.setattr(merge_open_prs, "forge_factory", None)

    with pytest.raises(contracts.GateError) as caught:
        merge_open_prs.forge_for(_repository(tmp_path))

    assert _refusal(caught.value) == ("EXECUTOR_PORT_UNCONFIGURED", {"seam": "forge_factory"})


def test_the_batch_merge_takes_its_forge_from_the_factory(monkeypatch, tmp_path, capsys):
    repository = _repository(tmp_path)
    forge = FakeForge(repository)
    monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: {"core-repo": repository})
    monkeypatch.setattr(merge_open_prs, "forge_factory", lambda record: forge)

    assert merge_open_prs.main(["--json", "core-repo"]) == 0

    assert json.loads(capsys.readouterr().out) == {
        "repositories": [{"repository": "core-repo", "notes": [], "results": []}]
    }
    assert forge.calls == [("open_pulls",)]


# -- the merge train reads its statuses from the port -----------------------------


def _context(tmp_path):
    policy = SimpleNamespace(name="core-repo", forge="forgejo", forge_repository=FORGE_REPOSITORY,
                             merge_batch_policy=contracts.TRAIN_V1_POLICY)
    return SimpleNamespace(cwd=tmp_path, branch="task/change", policy=policy)


class _TrainHost(train.TrainOperationsMixin):
    """The merge train as a host builds it: the mixin, the forge client of a policy and a runner.

    The runner starts no process, and a test that reaches one fails.
    """

    def __init__(self, forge):
        self.forge = forge

    def _backend_for(self, policy):
        return self.forge

    def _runner(self, argv, cwd):
        raise AssertionError(f"the test starts no process: {argv}")

    def _refresh_forge_auth(self, cwd, policy):
        """The host's refresh of its forge credentials: nothing to refresh here."""


class _MergingHost(_TrainHost):
    """A host whose train reaches the merge of a member: each read before it answers as a green train."""

    def _train_fetch_main(self, context):
        return BASE

    def _train_head(self, context, train_index):
        return SimpleNamespace(head=FAMILY, index=train_index), CANDIDATES[1]

    def _train_chain(self, context, branch, candidate):
        return BASE, [{"pr": MEMBER_PR, "head": HEAD, "candidate": CANDIDATES[0]},
                      {"pr": OTHER_PR, "head": SECOND, "candidate": CANDIDATES[1]}]

    def _train_tree(self, context, commit):
        return "one tree: main carries the tree of the candidate before the member"

    def list_open_pulls(self, policy, cwd):
        return []

    def _train_prefix_pull(self, context, train_pull, base, chain, position, opened):
        return SimpleNamespace(index=PREFIX_PR)

    def _train_ci_status(self, context, pull, candidate, base, *, full):
        return {"verdict": "green", "ci_evidence": {
            "result": "PASS", "head_sha": candidate, "base_sha": base, "pull_request": pull.index}}

    def _require_merge_profile(self, context, evidence, *, train_pr):
        """The profile that the evidence names is the one the merge needs."""

    def _train_member_ready(self, context, pr, head):
        return SimpleNamespace(head="task/change"), {"mergeable": True}

    def _train_approval(self, context, pr, head, before, after):
        return "approved", None

    def _fetch_main(self, cwd, code):
        """The first step after the status check of the merge: it fails, so a test can see it reached."""
        raise contracts.GateError(code)


class _ClosingHost(_TrainHost):
    """A host whose train closes a family that has no ref left, so that only its pull request remains."""

    def _train_remote_refs(self, context, family):
        return {}

    def list_open_pulls(self, policy, cwd):
        return []


def _merge_member(tmp_path, *, code, status):
    """The forge client and the refusal of a member merge whose `merge_pr` returned *code*.

    The result reads as the opposite of what the port says: a 200 status line behind a
    status that the port gives as *status*, so only the port can decide.
    """
    forge = FakeForge(_repository(tmp_path), status=status,
                      result=_finished(code, stderr="HTTP/1.1 200 OK"))
    request = {"train_pr": TRAIN_PR, "member_pr": MEMBER_PR, "member_head": HEAD}
    with pytest.raises(contracts.GateError) as caught:
        _MergingHost(forge).train_member_merge(_context(tmp_path), request)
    return forge, caught.value


def test_a_2xx_status_from_the_port_lets_a_member_merge_go_on(tmp_path):
    forge = FakeForge(_repository(tmp_path), status=200,
                      result=_finished(0, stderr="HTTP/1.1 500 Internal Server Error"))
    request = {"train_pr": TRAIN_PR, "member_pr": MEMBER_PR, "member_head": HEAD}

    with pytest.raises(contracts.GateError) as caught:
        _MergingHost(forge).train_member_merge(_context(tmp_path), request)

    # The fetch of main after the merge is the first step that follows the status check.
    assert _refusal(caught.value)[0] == "PR_MERGE_POSTCONDITION_FETCH_FAILED"
    assert [call[:4] for call in forge.calls] == [("merge_pr", FORGE_REPOSITORY, MEMBER_PR, HEAD)]
    assert forge.asked == ["http_status"]


def test_a_non_2xx_status_from_the_port_fails_a_member_merge(tmp_path):
    forge, refusal = _merge_member(tmp_path, code=0, status=405)

    assert _refusal(refusal) == ("PR_MERGE_FAILED", {"pull_index": MEMBER_PR, "http_status": 405})
    assert [call[:4] for call in forge.calls] == [("merge_pr", FORGE_REPOSITORY, MEMBER_PR, HEAD)]
    assert forge.asked == ["http_status"]


@pytest.mark.parametrize(("code", "refused"), [(0, "PR_MERGE_POSTCONDITION_FETCH_FAILED"),
                                               (1, "PR_MERGE_FAILED")])
def test_an_unreadable_merge_status_leaves_the_verdict_to_the_return_code(tmp_path, code, refused):
    forge, refusal = _merge_member(tmp_path, code=code, status=None)

    assert _refusal(refusal)[0] == refused
    assert forge.asked == ["http_status"]


def _close_family(tmp_path, forge):
    """Close the family of `FAMILY`, whose only pull request is the open owner."""
    owner = SimpleNamespace(index=TRAIN_PR, state="open", base=contracts.MAIN_BRANCH,
                            repository=FORGE_REPOSITORY, head=FAMILY,
                            title=f"{train.TRAIN_TITLE_PREFIX} #{MEMBER_PR}, #{OTHER_PR}")
    return _ClosingHost(forge)._train_cleanup_family(
        _context(tmp_path), FAMILY, "TRAIN_OWNER_RED", anchor=owner)


def test_a_2xx_response_from_the_port_counts_a_close_as_done(tmp_path):
    forge = FakeForge(_repository(tmp_path), is_2xx=True,
                      result=_finished(0, stderr="HTTP/1.1 500 Internal Server Error"))

    assert _close_family(tmp_path, forge) == {"closed_prs": [TRAIN_PR], "deleted_branches": []}
    assert [call[:3] for call in forge.calls] == [("add_pr_comment", FORGE_REPOSITORY, TRAIN_PR),
                                                  ("close_pr", FORGE_REPOSITORY, TRAIN_PR)]
    assert forge.asked == ["response_is_2xx"]


def test_a_response_that_the_port_does_not_call_2xx_fails_the_close(tmp_path):
    forge = FakeForge(_repository(tmp_path), is_2xx=False,
                      result=_finished(0, stderr="HTTP/1.1 204 No Content"))

    with pytest.raises(contracts.GateError) as caught:
        _close_family(tmp_path, forge)

    code, context = _refusal(caught.value)
    assert code == "TRAIN_CLOSE_FAILED"
    assert (context["failed_prs"], context["closed_prs"]) == ([TRAIN_PR], [])
    assert forge.asked == ["response_is_2xx"]


def test_status_200_from_the_port_lets_an_owner_lookup_go_on(tmp_path):
    forge = FakeForge(_repository(tmp_path), status=200, result=_finished(
        0, stdout="[]", stderr="HTTP/1.1 500 Internal Server Error\nX-Total-Count: 0\n"))

    assert _TrainHost(forge)._train_owner_pulls(_context(tmp_path), [FAMILY]) == {}
    assert forge.calls == [("list_pulls_by_head", FORGE_REPOSITORY, FAMILY)]
    assert forge.asked == ["http_status"]


@pytest.mark.parametrize("status", [404, None])
def test_a_listing_status_other_than_200_from_the_port_parks_the_build(tmp_path, status):
    forge = FakeForge(_repository(tmp_path), status=status, result=_finished(
        0, stdout="[]", stderr="HTTP/1.1 200 OK\nX-Total-Count: 0\n"))

    with pytest.raises(contracts.GateError) as caught:
        _TrainHost(forge)._train_owner_pulls(_context(tmp_path), [FAMILY])

    assert _refusal(caught.value) == (
        "TRAIN_BUILD_FAILED", {"step": "owner_lookup_unavailable", "park": True})
    assert forge.asked == ["http_status"]
