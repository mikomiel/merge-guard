"""The forge port: what the executor requires of the forge client of a repository.

`ForgePort` names the members that the executor calls on that client. The batch merge takes it
from `forge_for`, which returns what `merge_open_prs.forge_factory` builds for the repository.
The merge train takes it from the `_backend_for` method of its host. The executor reads a status
only through the port's `http_status` and `response_is_2xx` and never parses a result itself, so
each test below gives the port a verdict that the text of the result contradicts.

The git port has the same shape. `GitPort` names the two members that the executor calls on its
git client, and `merge_open_prs.git_port` holds the product's own client until a host sets another.
The tests of the git port run real git in a temporary repository. A test that scripts the answer
instead checks the argument list that the client runs and the text of an error.

The lease port has the same shape. `LeasePort` names the four members that the executor calls on its
lock, and `automerge_queue.lease_port` holds the product's own `FlockLease` until a host sets another
object. The tests of the lock and of its file check run on a real file in a temporary directory. The
tests of the phase run each real call site of the merge train against a lease that records the name.

The state port has the same shape. `StatePort` names the three paths that the executor keeps its files
at, and `automerge_queue.state_port` holds the product's own `FileState` until a host sets another object.
Each site that once took one of those paths as a default argument runs in two worlds: with a host port that
names other paths, and with the product's port after a test has patched the constants that it reads. A
fresh interpreter records every touch of a state path while the executor loads, and then at the first use.

The clock port has the same shape. `ClockPort` names the three members that the executor calls on its
clock, and `merge_open_prs.clock_port` holds the product's own `SystemClock` until a host sets another
object. Each site that once read `time` runs in two worlds: with a host port that a test steps while the
`time` of `merge_open_prs` fails on every read, and with the product's port after a test has replaced
that `time`. A pass on a stepped clock drives each wait of the queue to its bound, and a scan of the syntax
tree finds any read of a clock, or any sleep, that does not go through the port.

The journal port has the same shape. `JournalPort` names the two members that the executor calls to write its
output, and `merge_open_prs.journal_port` holds the product's own `StreamJournal` until a host sets another
object. The output of the product is pinned as literal text: the log lines under each way to ask for the
priority prefix, and the summary of a run in each layout. Each site that writes through the port runs against
a host journal that a test sets after the module loads, while the product's own journal fails the test if it
is asked, and a scan of the syntax tree finds any write that does not go through the port.
"""

from __future__ import annotations

import ast
import contextlib
import inspect
import io
import json
import logging
import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from gitfixtures import commit_file, git, make_origin, rev_parse
from merge_open_prs_fixtures import (
    LOCK_HELD,
    FakeDeployGuard,
    FakeGateApplication,
    _core_repo,
    _in_progress,
    _queue_inspect,
    _queue_store,
)

from merge_guard.executor import (
    automerge_queue,
    contracts,
    merge_open_prs,
    review_followups,
    train,
)
from merge_guard.executor.ports import (
    ClockPort,
    ForgePort,
    GitPort,
    JournalPort,
    LeasePort,
    StatePort,
)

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
        "repositories": [{"repository": "core-repo", "notes": [], "results": []}], "facts": []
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

    # The host is a `ports.TrainLane`, so that its train runs. These tests reach neither read.
    def inspect_pr_by_index(self, context, pr, /, *, review_base=None):
        raise AssertionError(f"the test reads no member: {pr}")

    def _require_merge_profile(self, context, evidence, /, *, train_pr):
        raise AssertionError(f"the test judges no merge profile: {train_pr}")

    def train_refusal(self, code, context, /):
        return contracts.GateError(code, context)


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


# -- the git port -----------------------------------------------------------------

GIT_METHODS = frozenset({"run", "diff_paths"})
HOST_IDENTITY = ["-c", "user.name=Host Name", "-c", "user.email=host@example.invalid"]
# The sources that the scans below read: the executor package, and the two modules beside it
# that hold its CI evidence and its failure excerpt.
EXECUTOR_SOURCES = [
    *sorted(Path(contracts.__file__).parent.glob("*.py")),
    Path(contracts.__file__).parents[1] / "evidence.py",
    Path(contracts.__file__).parents[1] / "failure_excerpt.py",
]


class _Git(merge_open_prs.SubprocessGit):
    """The product's git client, with a record of each call that it was asked to run.

    Given an *answer*, it returns that and starts no process. Without one, each call runs for real.
    """

    def __init__(self, answer=None):
        self.answer = answer
        self.calls = []

    def run(self, argv, cwd, /):
        self.calls.append((list(argv), cwd))
        return super().run(argv, cwd) if self.answer is None else self.answer


class _HostGit:
    """A git port that a host supplies: it answers from a script and starts no process."""

    def __init__(self):
        self.asked = []

    def run(self, argv, cwd, /):
        self.asked.append(("run", list(argv), cwd))
        return _finished(0, stdout="out\n", stderr="err\n")

    def diff_paths(self, checkout, before, after, /, *, merge_base=False):
        self.asked.append(("diff_paths", checkout, before, after, merge_base))
        return {"changed.txt"}


class _GitTrainHost(train.TrainOperationsMixin):
    """The merge train as a host builds it, with a `_run` that starts real git and one fixed chain.

    The chain is one member. Its candidate is the head that the train check is asked about,
    and the merge of the member gives the tree that the test passes in.
    """

    def __init__(self, base, member_head, tree):
        self.base, self.member_head, self.tree = base, member_head, tree

    def _run(self, argv, cwd, code):
        finished = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False)
        if finished.returncode != 0:
            raise contracts.GateError(code)
        return finished.stdout

    def _train_chain(self, context, branch, head):
        return self.base, [{"pr": MEMBER_PR, "head": self.member_head, "candidate": head}]

    def _auto_merge(self, cwd, before, head):
        return self.tree, []


def _shape(function):
    """The parameters of *function* after `self`, as (name, kind, default)."""
    parameters = list(inspect.signature(function).parameters.values())[1:]
    return [(parameter.name, parameter.kind, parameter.default) for parameter in parameters]


def _git_stub(without=None):
    """An object with the members of the git port and no other, less the one that *without* names."""
    methods = {name: lambda self, *arguments, **keywords: None for name in GIT_METHODS - {without}}
    return type("GitStub", (), methods)()


def _pull_with_head(head_sha):
    return merge_open_prs.Pull(number=7, title="a change", head_ref="task/change", head_sha=head_sha,
                               base_ref="main", labels=(), is_draft=False)


def _subcommand(argv):
    """The git subcommand of *argv*: the first item after the program that is no global option."""
    items = iter(argv[1:])
    for item in items:
        if item not in {"-C", "-c"}:
            return item
        next(items)
    raise AssertionError(f"no git subcommand in {argv}")


def _clear_identity_env(monkeypatch):
    """git takes an author and a committer from these variables before it reads any `-c` setting."""
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)


def _commit_identity(repo, commit):
    """The author name, author email, committer name and committer email of *commit*."""
    return git(["show", "-s", "--format=%an%n%ae%n%cn%n%ce", commit], repo).stdout.strip().splitlines()


def test_the_git_port_declares_exactly_these_members():
    assert _methods(GitPort) == GIT_METHODS
    assert set(GitPort.__annotations__) == set()


def test_an_object_with_every_member_satisfies_the_git_port():
    assert isinstance(_git_stub(), GitPort)


@pytest.mark.parametrize("name", sorted(GIT_METHODS))
def test_an_object_without_a_member_does_not_satisfy_the_git_port(name):
    assert not isinstance(_git_stub(without=name), GitPort)


def test_the_product_git_client_satisfies_the_port_and_is_the_default():
    assert isinstance(merge_open_prs.SubprocessGit(), GitPort)
    assert type(merge_open_prs.git_port) is merge_open_prs.SubprocessGit


def test_the_git_port_takes_every_argument_by_position_except_merge_base():
    """A host may name its parameters as it likes, because the executor passes them by position."""
    positional, keyword, none = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.KEYWORD_ONLY,
                                 inspect.Parameter.empty)
    assert _shape(GitPort.run) == [("argv", positional, none), ("cwd", positional, none)]
    assert _shape(GitPort.diff_paths) == [
        ("checkout", positional, none), ("before", positional, none), ("after", positional, none),
        ("merge_base", keyword, False)]


@pytest.mark.parametrize("name", sorted(GIT_METHODS))
def test_the_product_git_client_has_the_shape_that_the_port_declares(name):
    assert _shape(getattr(merge_open_prs.SubprocessGit, name)) == _shape(getattr(GitPort, name))


def test_the_product_git_client_returns_a_call_that_git_refuses(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # no repository above the test

    finished = merge_open_prs.SubprocessGit().run([contracts.GIT_PATH, "rev-parse", "--git-dir"], tmp_path)

    assert finished.returncode != 0
    assert isinstance(finished.stderr, str)
    assert finished.stderr.strip()


def test_the_product_git_client_raises_for_a_program_that_cannot_start(tmp_path):
    with pytest.raises(OSError):
        merge_open_prs.SubprocessGit().run([str(tmp_path / "no-such-git"), "status"], None)


# -- the changed paths of a range: the argument list and the text of an error -----


@pytest.mark.parametrize(("merge_base", "separator"), [(False, ".."), (True, "...")])
def test_diff_paths_runs_one_nul_framed_name_only_diff_of_the_range(merge_base, separator):
    client = _Git(_finished(0, stdout="a.txt\0dir/b.txt\0"))

    paths = client.diff_paths("the-checkout", BASE, HEAD, merge_base=merge_base)

    assert paths == {"a.txt", "dir/b.txt"}
    assert client.calls == [([contracts.GIT_PATH, "-C", "the-checkout", "diff", "--name-only",
                              "--no-renames", "-z", f"{BASE}{separator}{HEAD}"], None)]


def test_diff_paths_reads_a_diff_with_no_output_as_no_change():
    client = _Git(_finished(0))

    assert client.diff_paths("the-checkout", BASE, HEAD) == set()
    assert len(client.calls) == 1  # git ran: the empty set is its answer, not a short cut


@pytest.mark.parametrize("merge_base", [False, True])
@pytest.mark.parametrize(("before", "after"), [("", HEAD), ("", ""), (HEAD, HEAD)],
                         ids=["no-before", "no-revision", "unchanged"])
def test_diff_paths_answers_the_empty_set_without_running_git(before, after, merge_base):
    client = _Git(_finished(128, stderr="a call that must not happen"))

    assert client.diff_paths("the-checkout", before, after, merge_base=merge_base) == set()
    assert client.calls == []


def test_diff_paths_raises_diff_error_with_a_bounded_message():
    client = _Git(_finished(128, stderr="e" * 500, stdout="stdout is read only when stderr is empty"))

    with pytest.raises(merge_open_prs.DiffError) as caught:
        client.diff_paths("the-checkout", "1" * 40, "2" * 40, merge_base=True)

    assert str(caught.value) == f"git diff failed for {'1' * 12}...{'2' * 12}: {'e' * 200}"


def test_diff_paths_names_stdout_when_stderr_is_empty():
    client = _Git(_finished(1, stdout="  what git printed  \n"))

    with pytest.raises(merge_open_prs.DiffError) as caught:
        client.diff_paths("the-checkout", "1" * 40, "2" * 40)

    assert str(caught.value) == f"git diff failed for {'1' * 12}..{'2' * 12}: what git printed"


def test_diff_paths_never_returns_the_paths_of_a_diff_that_failed():
    client = _Git(_finished(1, stdout="a.txt\0"))

    with pytest.raises(merge_open_prs.DiffError):
        client.diff_paths("the-checkout", BASE, HEAD)


# -- the changed paths of a range, on real git ------------------------------------


def test_diff_paths_keeps_a_non_ascii_name_and_a_newline_in_a_name(tmp_path):
    repo = make_origin(tmp_path).clone
    before = rev_parse(repo)
    names = ["zażółć.txt", "line\nbreak.txt", "dir/sub dir/plain.txt"]
    for name in names:
        after = commit_file(repo, name, "content\n", "add one path")

    assert merge_open_prs.SubprocessGit().diff_paths(str(repo), before, after) == set(names)


def test_diff_paths_reports_both_paths_of_a_rename_and_a_path_that_was_deleted(tmp_path):
    repo = make_origin(tmp_path).clone
    commit_file(repo, "old/name.txt", "enough content for git to read the move as a rename\n" * 6, "add")
    commit_file(repo, "gone.txt", "a path that is deleted below\n", "add")
    before = rev_parse(repo)
    (repo / "new").mkdir()
    git(["mv", "old/name.txt", "new/name.txt"], repo)
    git(["rm", "-q", "gone.txt"], repo)
    git(["commit", "-q", "-m", "move one path and delete another"], repo)
    after = rev_parse(repo)

    # The premise: unless `--no-renames` says otherwise, git names only the new side of a rename.
    assert git(["diff", "--name-only", f"{before}..{after}"], repo).stdout.split() == [
        "gone.txt", "new/name.txt"]
    assert merge_open_prs.SubprocessGit().diff_paths(str(repo), before, after) == {
        "old/name.txt", "new/name.txt", "gone.txt"}


def test_diff_paths_reads_the_range_from_the_merge_base_or_from_the_tips(tmp_path):
    repo = make_origin(tmp_path).clone
    git(["checkout", "-q", "-b", "side"], repo)
    side = commit_file(repo, "feature.txt", "feature\n", "the work of the pull request")
    git(["checkout", "-q", "main"], repo)
    main = commit_file(repo, "other.txt", "other\n", "later work on main")
    client = merge_open_prs.SubprocessGit()

    # What the pull request adds to its base, then every path that differs between the two tips.
    assert client.diff_paths(str(repo), main, side, merge_base=True) == {"feature.txt"}
    assert client.diff_paths(str(repo), main, side) == {"feature.txt", "other.txt"}


def test_diff_paths_answers_the_empty_set_for_commits_that_change_no_path(tmp_path):
    repo = make_origin(tmp_path).clone
    before = rev_parse(repo)
    git(["commit", "-q", "--allow-empty", "-m", "no change"], repo)

    assert merge_open_prs.SubprocessGit().diff_paths(str(repo), before, rev_parse(repo)) == set()


def test_diff_paths_raises_diff_error_for_a_revision_that_names_no_object(tmp_path):
    repo = make_origin(tmp_path).clone
    before, missing = rev_parse(repo), "c" * 40

    with pytest.raises(merge_open_prs.DiffError) as caught:
        merge_open_prs.SubprocessGit().diff_paths(str(repo), before, missing)

    prefix = f"git diff failed for {before[:12]}..{missing[:12]}: "
    assert str(caught.value).startswith(prefix)
    assert 0 < len(str(caught.value)) - len(prefix) <= 200  # what git printed, bounded


def test_diff_paths_raises_diff_error_outside_a_repository(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # no repository above the test

    with pytest.raises(merge_open_prs.DiffError):
        merge_open_prs.SubprocessGit().diff_paths(str(tmp_path), BASE, HEAD)


# -- the seam of the batch merge --------------------------------------------------


def test_a_host_git_port_replaces_the_product_client_for_every_git_call(monkeypatch):
    host = _HostGit()
    monkeypatch.setattr(merge_open_prs, "git_port", host)
    status = [contracts.GIT_PATH, "status"]

    assert isinstance(host, GitPort)
    assert merge_open_prs._diff_paths("the-checkout", BASE, HEAD, merge_base=True) == {"changed.txt"}
    assert merge_open_prs._run(status, "the-directory") == (0, "out\nerr")
    assert merge_open_prs._run(status) == (0, "out\nerr")
    assert host.asked == [("diff_paths", "the-checkout", BASE, HEAD, True),
                          ("run", status, "the-directory"), ("run", status, None)]


def test_the_changed_paths_of_a_pull_come_from_the_port_over_the_range_from_its_merge_base(monkeypatch):
    host = _HostGit()
    monkeypatch.setattr(merge_open_prs, "git_port", host)

    assert merge_open_prs.changed_paths(_pull_with_head(HEAD), "the-checkout") == {"changed.txt"}
    assert host.asked == [("diff_paths", "the-checkout", "origin/main", HEAD, True)]


def test_a_diff_that_git_refuses_stops_the_changed_paths_of_a_pull(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # no repository above the test

    with pytest.raises(RuntimeError, match="#7: cannot diff against its base: git diff failed for origin/main"):
        merge_open_prs.changed_paths(_pull_with_head(HEAD), str(tmp_path))


def test_a_diff_that_git_refuses_does_not_park_a_head_as_adding_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))  # no repository above the test

    assert merge_open_prs._head_adds_nothing(
        _repository(tmp_path), {"head_sha": HEAD, "base_sha": BASE}) is False


# -- one program for every git call -----------------------------------------------


def test_every_git_call_of_the_batch_merge_runs_through_the_port_under_one_program(tmp_path, monkeypatch):
    repo = make_origin(tmp_path).clone
    base = rev_parse(repo)
    git(["checkout", "-q", "-b", "side"], repo)
    head = commit_file(repo, "feature.txt", "feature\n", "the head of the pull request")
    git(["checkout", "-q", "main"], repo)
    client = _Git()
    monkeypatch.setattr(merge_open_prs, "git_port", client)
    pull, cwd = _pull_with_head(head), str(repo)

    assert merge_open_prs._fresh_remote_main(cwd) == (base, None)
    assert merge_open_prs._is_ancestor(cwd, base, head)
    assert merge_open_prs.ensure_head_local(pull, cwd)
    assert merge_open_prs.changed_paths(pull, cwd) == {"feature.txt"}
    assert merge_open_prs.conflicting_paths(pull, cwd) == []
    verdict, tree, _conflicted = merge_open_prs._merge_tree(base, head, cwd)
    assert verdict is merge_open_prs.MergeVerdict.CLEAN
    assert merge_open_prs._project(base, head, tree, cwd)

    assert {argv[0] for argv, _cwd in client.calls} == {contracts.GIT_PATH}
    assert {_subcommand(argv) for argv, _cwd in client.calls} == {
        "fetch", "rev-parse", "merge-base", "cat-file", "diff", "merge-tree", "commit-tree"}


@pytest.mark.parametrize("source", EXECUTOR_SOURCES, ids=lambda path: path.name)
def test_no_argument_list_of_the_executor_starts_with_a_literal_git(source):
    """The argument lists write `contracts.GIT_PATH`, so that one rule names the git program."""
    tree = ast.parse(source.read_text(encoding="utf-8"))
    literal = [node.lineno for node in ast.walk(tree)
               if isinstance(node, ast.List) and node.elts
               and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str)
               and Path(node.elts[0].value).name == "git"]

    assert literal == []


# -- the identity of the commits that the executor writes -------------------------


def test_the_preflight_commits_under_the_identity_of_its_seam(tmp_path, monkeypatch):
    _clear_identity_env(monkeypatch)
    repo = make_origin(tmp_path).clone
    base = rev_parse(repo)
    git(["checkout", "-q", "-b", "side"], repo)
    head = commit_file(repo, "feature.txt", "feature\n", "the head of the pull request")
    tree, cwd = rev_parse(repo, "HEAD^{tree}"), str(repo)

    default = merge_open_prs._project(base, head, tree, cwd)
    assert _commit_identity(repo, default) == ["merge-preflight", "merge-preflight@example.invalid"] * 2

    monkeypatch.setattr(merge_open_prs, "_SIM_IDENT", HOST_IDENTITY)

    hosted = merge_open_prs._project(base, head, tree, cwd)
    assert _commit_identity(repo, hosted) == ["Host Name", "host@example.invalid"] * 2


def test_the_merge_train_commits_and_checks_under_the_identity_of_its_seam(tmp_path, monkeypatch):
    _clear_identity_env(monkeypatch)
    repo = make_origin(tmp_path).clone
    base = rev_parse(repo)
    head = commit_file(repo, "feature.txt", "feature\n", "the head of the member")
    tree = rev_parse(repo, "HEAD^{tree}")
    host, context = _GitTrainHost(base, head, tree), _context(repo)

    default = host._train_link(context, base, MEMBER_PR, head, tree=tree)
    assert _commit_identity(repo, default) == ["merge-train", "merge-train@example.invalid"] * 2
    assert host._train_cleanup_chain(context, FAMILY, default)[0] == base

    monkeypatch.setattr(train, "_TRAIN_IDENT", HOST_IDENTITY)

    hosted = host._train_link(context, base, MEMBER_PR, head, tree=tree)
    assert _commit_identity(repo, hosted) == ["Host Name", "host@example.invalid"] * 2
    assert host._train_cleanup_chain(context, FAMILY, hosted)[0] == base
    with pytest.raises(contracts.GateError) as caught:  # a chain from before the seam changed
        host._train_cleanup_chain(context, FAMILY, default)
    assert _refusal(caught.value)[0] == "TRAIN_INVALID"


@pytest.mark.parametrize(("seam", "expected"), [
    (["-c", "user.name=merge-train", "-c", "user.email=merge-train@example.invalid"],
     ["merge-train", "merge-train@example.invalid"] * 2),
    (HOST_IDENTITY, ["Host Name", "host@example.invalid"] * 2),
    (["-c", "user.name=Only Name"], ["Only Name", None] * 2),
    ([], [None, None] * 2),
], ids=["default", "host", "no-email", "empty"])
def test_the_train_identity_is_read_from_its_seam(monkeypatch, seam, expected):
    monkeypatch.setattr(train, "_TRAIN_IDENT", seam)

    assert train._train_identity() == expected


# -- the lease port ---------------------------------------------------------------

LEASE_METHODS = frozenset({"executor_lock", "pass_in_flight", "validate_lock_fd", "phase"})
LOCK_KEYWORDS = ("wait_seconds", "poll_seconds", "clock", "sleep", "on_wait")
# What `automerge_queue.executor_lock` passes to the lease when its caller names none of the five.
LOCK_DEFAULTS = (0.0, automerge_queue.LOCK_POLL_SECONDS, time.monotonic, time.sleep, None)
BUILD_REQUEST = {"expected_base": BASE,
                 "members": [{"pr": MEMBER_PR, "head": HEAD}, {"pr": OTHER_PR, "head": SECOND}]}


class _Stop(Exception):
    """Raised by a lease that stops the train at the call that names a phase."""


class _HostLease:
    """A lease that a host supplies: it takes no lock, and it records what the executor asked.

    `executor_lock` records its arguments and notes when its `with` body starts and ends.
    `validate_lock_fd` answers *sound*. With *stop*, `phase` raises `_Stop` after it records the
    name, so that a method of the train stops at the call under test and no other part of it runs.
    """

    def __init__(self, *, sound=True, stop=False):
        self.asked = []
        self.sound, self.stop = sound, stop

    @contextlib.contextmanager
    def executor_lock(self, lock_path, /, *, wait_seconds, poll_seconds, clock, sleep, on_wait):
        self.asked.append(("executor_lock", lock_path, wait_seconds, poll_seconds, clock, sleep, on_wait))
        self.asked.append(("held",))
        try:
            yield
        finally:
            self.asked.append(("released",))

    def pass_in_flight(self):
        self.asked.append(("pass_in_flight",))
        return True

    def validate_lock_fd(self, fd, euid, /):
        self.asked.append(("validate_lock_fd", fd, euid))
        return self.sound

    def phase(self, name, /):
        self.asked.append(("phase", name))
        if self.stop:
            raise _Stop


class _Judging(automerge_queue.FlockLease):
    """The product's lease with a check of its own: it records each descriptor and answers *sound*."""

    def __init__(self, sound):
        self.sound, self.seen = sound, []

    def validate_lock_fd(self, fd, euid, /):
        self.seen.append((fd, euid))
        return self.sound


def _lease_stub(without=None):
    """An object with the members of the lease port and no other, less the one that *without* names."""
    methods = {name: lambda self, *arguments, **keywords: None for name in LEASE_METHODS - {without}}
    return type("LeaseStub", (), methods)()


def _lock_file(tmp_path, mode):
    """An executor lock file with *mode*, in a private directory that is new."""
    state = tmp_path / "state"
    state.mkdir()
    state.chmod(0o700)
    lock = state / "automerge.lock"
    lock.touch()
    lock.chmod(mode)
    return lock


def test_the_lease_port_declares_exactly_these_members():
    assert _methods(LeasePort) == LEASE_METHODS
    assert set(LeasePort.__annotations__) == set()


def test_an_object_with_every_member_satisfies_the_lease_port():
    assert isinstance(_lease_stub(), LeasePort)


@pytest.mark.parametrize("name", sorted(LEASE_METHODS))
def test_an_object_without_a_member_does_not_satisfy_the_lease_port(name):
    assert not isinstance(_lease_stub(without=name), LeasePort)


def test_a_host_lease_with_the_members_satisfies_the_lease_port():
    assert isinstance(_HostLease(), LeasePort)


def test_the_product_lease_satisfies_the_port_and_is_the_default():
    assert isinstance(automerge_queue.FlockLease(), LeasePort)
    assert type(automerge_queue.lease_port) is automerge_queue.FlockLease


def test_the_lease_port_takes_its_arguments_as_the_executor_passes_them():
    """The lock path, the descriptor, the user and the phase go by position, the lock settings by keyword."""
    positional, keyword, none = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.KEYWORD_ONLY,
                                 inspect.Parameter.empty)
    assert _shape(LeasePort.executor_lock) == (
        [("lock_path", positional, none)] + [(name, keyword, none) for name in LOCK_KEYWORDS])
    assert _shape(LeasePort.pass_in_flight) == []
    assert _shape(LeasePort.validate_lock_fd) == [("fd", positional, none), ("euid", positional, none)]
    assert _shape(LeasePort.phase) == [("name", positional, none)]


@pytest.mark.parametrize("name", sorted(LEASE_METHODS))
def test_the_product_lease_has_the_shape_that_the_port_declares(name):
    assert _shape(getattr(automerge_queue.FlockLease, name)) == _shape(getattr(LeasePort, name))


# -- the phase of the train -------------------------------------------------------

# The methods of the merge train that name a phase, and the phase that each names. Each call comes
# before its method reads or writes anything, so the arguments that carry a method to it are bare.
PHASE_SITES = [
    pytest.param("train-base", lambda host, context: host.train_build(context, BUILD_REQUEST),
                 id="train_build"),
    pytest.param("train-members", lambda host, context: host._train_build_v1(
        context, BASE, [(MEMBER_PR, HEAD), (OTHER_PR, SECOND)]), id="_train_build_v1"),
    pytest.param("train-members", lambda host, context: host._train_build_v2(
        context, BASE, [(MEMBER_PR, HEAD), (OTHER_PR, SECOND)]), id="_train_build_v2"),
    pytest.param("train-history", lambda host, context: host._train_closed_batch_guard(context, BASE, []),
                 id="_train_closed_batch_guard"),
    pytest.param("train-reconcile", lambda host, context: host._train_open_v2(
        context, BASE, [], own_pull=None, own_tip=None), id="_train_open_v2"),
    pytest.param("train-publish", lambda host, context: host._train_publish_ref(
        context, FAMILY, CANDIDATES[0]), id="_train_publish_ref"),
]


def test_the_train_phase_call_reaches_the_lease_that_a_host_sets(monkeypatch):
    host = _HostLease()
    monkeypatch.setattr(automerge_queue, "lease_port", host)

    assert train._lock_phase("train-base") is None
    assert host.asked == [("phase", "train-base")]


@pytest.mark.parametrize(("phase", "call"), PHASE_SITES)
def test_the_train_forwards_each_phase_to_the_lease_of_its_host(monkeypatch, tmp_path, phase, call):
    host = _HostLease(stop=True)
    monkeypatch.setattr(automerge_queue, "lease_port", host)

    with pytest.raises(_Stop):
        call(_TrainHost(FakeForge(_repository(tmp_path))), _context(tmp_path))

    assert host.asked == [("phase", phase)]


def test_the_phase_sites_cover_every_phase_call_of_the_train():
    tree = ast.parse(Path(train.__file__).read_text(encoding="utf-8"))
    named = sorted(node.args[0].value for node in ast.walk(tree)
                   if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                   and node.func.id == "_lock_phase" and node.args
                   and isinstance(node.args[0], ast.Constant))

    assert named == sorted(site.values[0] for site in PHASE_SITES)


def test_the_product_lease_ignores_a_phase():
    assert automerge_queue.FlockLease().phase("train-base") is None
    assert train._lock_phase("train-base") is None


# -- the file of the lock ---------------------------------------------------------


@pytest.mark.parametrize(("mode", "sound"), [
    (0o600, True), (0o700, False), (0o660, False), (0o640, False), (0o604, False), (0o400, False),
], ids=["0600", "0700", "0660", "0640", "0604", "0400"])
def test_a_lock_file_is_sound_only_when_its_mode_is_exactly_0600(tmp_path, mode, sound):
    fd = os.open(_lock_file(tmp_path, mode), os.O_RDONLY)
    try:
        assert automerge_queue.FlockLease().validate_lock_fd(fd, os.geteuid()) is sound
    finally:
        os.close(fd)


def test_a_descriptor_that_cannot_be_read_is_not_sound(tmp_path):
    fd = os.open(_lock_file(tmp_path, 0o600), os.O_RDONLY)
    os.close(fd)
    lease = automerge_queue.FlockLease()

    assert lease.validate_lock_fd(fd, os.geteuid()) is False  # a descriptor that was closed
    assert lease.validate_lock_fd(-1, os.geteuid()) is False


def test_an_open_file_that_is_not_regular_is_not_sound(tmp_path):
    """A pipe has the mode 0600 and the right owner, so only the rule for a regular file refuses it."""
    reader, writer = os.pipe()
    directory = os.open(tmp_path, os.O_RDONLY)
    try:
        assert stat.S_IMODE(os.fstat(reader).st_mode) == 0o600
        for fd in (reader, writer, directory):
            assert automerge_queue.FlockLease().validate_lock_fd(fd, os.geteuid()) is False
    finally:
        for fd in (reader, writer, directory):
            os.close(fd)


@pytest.mark.parametrize(("owner", "sound"), [("the user", True), ("root", True), ("a third account", False)])
def test_a_lock_file_is_sound_only_for_root_or_the_effective_user(monkeypatch, owner, sound):
    euid = 1234
    uid = {"the user": euid, "root": 0, "a third account": euid + 1}[owner]
    with monkeypatch.context() as scoped:  # pytest itself reads descriptors outside this block
        scoped.setattr(automerge_queue.os, "fstat",
                       lambda fd: SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=uid))

        answer = automerge_queue.FlockLease().validate_lock_fd(7, euid)

    assert answer is sound


def test_the_lock_refuses_a_file_that_others_can_use_and_holds_nothing(tmp_path):
    lock = _lock_file(tmp_path, 0o640)

    with pytest.raises(automerge_queue.QueueStateError, match="AUTOMERGE_STATE_FILE_UNSAFE"), \
            automerge_queue.executor_lock(lock):
        pytest.fail("the body ran under a lock on a file that others can use")

    lock.chmod(0o600)
    with automerge_queue.executor_lock(lock):  # the refusal left no lock behind
        pass


def test_the_lock_refuses_a_file_that_its_lease_does_not_accept_and_closes_it(tmp_path, monkeypatch):
    lock = _lock_file(tmp_path, 0o600)  # a file that the product's own check accepts
    lease = _Judging(sound=False)
    monkeypatch.setattr(automerge_queue, "lease_port", lease)
    closed = []
    real_close = os.close

    def close(fd):
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(automerge_queue.os, "close", close)

    with pytest.raises(automerge_queue.QueueStateError, match="AUTOMERGE_STATE_FILE_UNSAFE"), \
            automerge_queue.executor_lock(lock):
        pytest.fail("the body ran under a lock on a file that the lease refused")

    [(fd, euid)] = lease.seen
    assert euid == os.geteuid()
    assert fd in closed


def test_the_lock_accepts_a_file_that_its_lease_accepts(tmp_path, monkeypatch):
    lock = _lock_file(tmp_path, 0o640)  # a file that the product's own check refuses
    monkeypatch.setattr(automerge_queue, "lease_port", _Judging(sound=True))
    ran = []

    with automerge_queue.executor_lock(lock):
        ran.append(True)

    assert ran == [True]


# -- the seam of the queue --------------------------------------------------------


def test_a_host_lease_takes_the_lock_that_the_executor_asks_for(monkeypatch, tmp_path):
    host = _HostLease()
    monkeypatch.setattr(automerge_queue, "lease_port", host)
    path = tmp_path / "automerge.lock"
    clock, sleep, on_wait = (lambda: 0.0), (lambda seconds: None), (lambda: None)

    with automerge_queue.executor_lock(path, wait_seconds=2.5, poll_seconds=0.5, clock=clock,
                                       sleep=sleep, on_wait=on_wait):
        host.asked.append(("body",))

    assert host.asked == [("executor_lock", path, 2.5, 0.5, clock, sleep, on_wait),
                          ("held",), ("body",), ("released",)]


def test_the_lock_passes_its_defaults_to_a_host_lease(monkeypatch):
    host = _HostLease()
    monkeypatch.setattr(automerge_queue, "lease_port", host)

    with automerge_queue.executor_lock():
        pass

    assert host.asked == [("executor_lock", automerge_queue.EXECUTOR_LOCK_PATH, *LOCK_DEFAULTS),
                          ("held",), ("released",)]


def test_a_host_lease_judges_the_descriptor_for_the_check_of_the_module(monkeypatch):
    host = _HostLease(sound=False)
    monkeypatch.setattr(automerge_queue, "lease_port", host)

    assert automerge_queue._validate_lock_fd(7, 1000) is False
    host.sound = True
    assert automerge_queue._validate_lock_fd(7, 1000) is True
    assert host.asked == [("validate_lock_fd", 7, 1000)] * 2


def test_a_pass_takes_its_lock_from_the_host_lease(monkeypatch, tmp_path):
    host = _HostLease()
    monkeypatch.setattr(automerge_queue, "lease_port", host)
    state = tmp_path / "state"
    state.mkdir()
    state.chmod(0o700)
    store = automerge_queue.QueueStore(state / "automerge.json", repositories=["core-repo"])

    with store.locked() as queue:
        host.asked.append(("pass",))

    assert queue == automerge_queue.empty_state()
    assert host.asked == [("executor_lock", state / "automerge.lock", *LOCK_DEFAULTS),
                          ("held",), ("pass",), ("released",)]


def test_the_product_lease_refuses_the_probe_for_a_pass_in_flight():
    """A lock cannot show that no process of a pass runs, so the product answers nothing: it refuses."""
    for lease in (automerge_queue.FlockLease(), automerge_queue.lease_port):
        with pytest.raises(contracts.GateError) as caught:
            lease.pass_in_flight()

        assert _refusal(caught.value) == ("EXECUTOR_PORT_UNCONFIGURED", {"seam": "pass_in_flight"})


# -- the state port ---------------------------------------------------------------

STATE_METHODS = frozenset({"state_path", "lock_path", "followups_root"})
# The paths that the executor has always used: what the product's own port answers.
PRODUCT_ANSWERS = {"state_path": Path("/var/lib/merge-guard/automerge.json"),
                   "lock_path": Path("/var/lib/merge-guard/automerge.lock"),
                   "followups_root": Path("/var/lib/merge-guard/review-followups")}
# `review_followups.status` as the module defines it. The fixture of these tests puts a wrapper in its
# place for the length of a test, and the wrapper fixes the root, so a test of the default root reads it here.
REAL_STATUS = review_followups.status
# What `status` answers for a record that holds no finding, and for a pull request that has no record.
STATUS_RECORDED = {"state": "pending", "scope": "local", "entries": []}
STATUS_ABSENT = {"state": "unavailable", "scope": "local", "reason": "no recorded delivery intent"}
# The names of the constants that hold a state path. A default argument takes its value when the module
# loads, so none may name one: the port would never be asked.
STATE_NAMES = frozenset({"STATE_PATH", "EXECUTOR_LOCK_PATH", "ROOT"})
# The directory that a fresh interpreter puts on its import path to load the executor.
PRODUCT_ROOT = Path(contracts.__file__).resolve().parents[2]

# Runs in a fresh interpreter with no host. It wraps the calls that open, make, list or probe a path, and it
# refuses every path under the product's state directory after it notes the touch. The executor loads first.
# Then the first use of a queue, of the lock and of the follow-ups runs, and each has to touch a path: that
# is the positive control, which shows that the wrapping sees a touch when there is one.
WATCH = """
import builtins, importlib, io, json, os, sys

sys.path.insert(0, sys.argv[1])
touched = []


def watch(owner, name):
    real = getattr(owner, name)

    def watched(*arguments, **keywords):
        path = arguments[0] if arguments else keywords.get("path")
        if isinstance(path, str | bytes | os.PathLike) and os.fsdecode(path).startswith("/var/lib/merge-guard"):
            touched.append(name)
            raise FileNotFoundError(2, "no state directory", os.fsdecode(path))
        return real(*arguments, **keywords)

    setattr(owner, name, watched)


for owner, name in [(os, "stat"), (os, "lstat"), (os, "open"), (os, "mkdir"), (os, "listdir"),
                    (os, "scandir"), (builtins, "open"), (io, "open")]:
    watch(owner, name)
for name in sys.argv[2:]:
    importlib.import_module("merge_guard.executor." + name)
at_import = list(touched)

from merge_guard.executor import automerge_queue, review_followups


def read_queue():
    automerge_queue.QueueStore(repositories=["core-repo"]).read()


def take_lock():
    with automerge_queue.executor_lock():
        pass


first_use = []
for use in (read_queue, take_lock, review_followups.discovery_checkpoint):
    before = len(touched)
    try:
        use()
    except (OSError, automerge_queue.QueueStateError):
        pass
    first_use.append(len(touched) - before)
print(json.dumps({"at_import": at_import, "first_use": first_use}))
"""


class _HostState:
    """A state port that a host supplies: three paths of its own, and a record of each ask.

    The lock lies in another directory than the queue and has no name that the product uses, so a caller
    that derives one path from another gets the wrong one.
    """

    def __init__(self, base):
        self.state = base / "host-queue.json"
        self.lock = base / "locks" / "host-lock"
        self.followups = base / "host-followups"
        self.asked = []

    def state_path(self):
        self.asked.append("state_path")
        return self.state

    def lock_path(self):
        self.asked.append("lock_path")
        return self.lock

    def followups_root(self):
        self.asked.append("followups_root")
        return self.followups


def _state_stub(without=None):
    """An object with the members of the state port and no other, less the one that *without* names."""
    methods = {name: lambda self, *arguments, **keywords: None for name in STATE_METHODS - {without}}
    return type("StateStub", (), methods)()


def _owner_only(parent, name):
    """A new directory that only its owner can use, which is what the executor requires of its own."""
    directory = parent / name
    directory.mkdir()
    directory.chmod(0o700)
    return directory


def _hold(context):
    """Enter the context manager *context* and leave it at once."""
    with context:
        pass


@pytest.fixture(params=["host-port", "patched-constants"])
def state_paths(request, monkeypatch, tmp_path):
    """The three paths that the executor must use, in two worlds that differ in who names them.

    With a host port, `state_port` is a host's object and the constants are the product's. With patched
    constants, `state_port` is the product's own `FileState`, which the module built when it loaded, and a
    patch moved the constants. A site that binds a path at import fails both worlds, and a port that
    caches its answer fails the second. The result has `state`, `lock` and `followups`.
    """
    base = _owner_only(tmp_path, "state")
    if request.param == "host-port":
        host = _HostState(base)
        monkeypatch.setattr(automerge_queue, "state_port", host)
        return host
    moved = SimpleNamespace(state=base / "queue.json", lock=base / "locks" / "queue-lock",
                            followups=base / "followups")
    monkeypatch.setattr(automerge_queue, "STATE_PATH", moved.state)
    monkeypatch.setattr(automerge_queue, "EXECUTOR_LOCK_PATH", moved.lock)
    monkeypatch.setattr(review_followups, "ROOT", moved.followups)
    return moved


def _defaults_that_name_a_state_path(tree):
    """The line of each default value, in a function or a lambda, that names the constant of a state path."""
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            defaults = [*node.args.defaults, *(value for value in node.args.kw_defaults if value is not None)]
            lines += [value.lineno for value in defaults
                      if any(isinstance(part, ast.Name) and part.id in STATE_NAMES
                             or isinstance(part, ast.Attribute) and part.attr in STATE_NAMES
                             for part in ast.walk(value))]
    return sorted(lines)


# One call of each site, with every path named by its caller. `named` is a directory that only its owner can use.
NAMED_PATH_CALLS = [
    pytest.param(lambda named: _hold(automerge_queue.executor_lock(named / "lock")), id="executor_lock"),
    pytest.param(lambda named: _hold(automerge_queue.QueueStore(
        named / "queue.json", repositories=["core-repo"]).locked()), id="QueueStore"),
    pytest.param(lambda named: review_followups.request_path(FORGE_REPOSITORY, MEMBER_PR, named / "f"),
                 id="request_path"),
    pytest.param(lambda named: review_followups.record_request(FORGE_REPOSITORY, MEMBER_PR, root=named / "f"),
                 id="record_request"),
    pytest.param(lambda named: review_followups.discovery_checkpoint(named / "f"), id="discovery_checkpoint"),
    pytest.param(lambda named: REAL_STATUS(FORGE_REPOSITORY, MEMBER_PR, root=named / "f"), id="status"),
]


def test_the_state_port_declares_exactly_these_members():
    assert _methods(StatePort) == STATE_METHODS
    assert set(StatePort.__annotations__) == set()


def test_an_object_with_every_member_satisfies_the_state_port():
    assert isinstance(_state_stub(), StatePort)


@pytest.mark.parametrize("name", sorted(STATE_METHODS))
def test_an_object_without_a_member_does_not_satisfy_the_state_port(name):
    assert not isinstance(_state_stub(without=name), StatePort)


def test_a_host_state_with_the_members_satisfies_the_state_port(tmp_path):
    assert isinstance(_HostState(tmp_path), StatePort)


def test_the_product_state_satisfies_the_port_and_is_the_default():
    assert isinstance(automerge_queue.FileState(), StatePort)
    assert type(automerge_queue.state_port) is automerge_queue.FileState


@pytest.mark.parametrize("name", sorted(STATE_METHODS))
def test_the_state_port_takes_no_argument_and_the_product_state_has_that_shape(name):
    assert _shape(getattr(StatePort, name)) == []
    assert _shape(getattr(automerge_queue.FileState, name)) == []


# -- the paths of the product -----------------------------------------------------


def test_the_product_state_answers_the_paths_that_the_product_always_used():
    port = automerge_queue.state_port

    assert {name: getattr(port, name)() for name in STATE_METHODS} == PRODUCT_ANSWERS
    assert (automerge_queue.STATE_PATH, automerge_queue.EXECUTOR_LOCK_PATH,
            review_followups.ROOT) == tuple(PRODUCT_ANSWERS.values())


@pytest.mark.parametrize(("member", "owner", "constant"), [
    ("state_path", automerge_queue, "STATE_PATH"),
    ("lock_path", automerge_queue, "EXECUTOR_LOCK_PATH"),
    ("followups_root", review_followups, "ROOT"),
], ids=["state_path", "lock_path", "followups_root"])
def test_the_product_state_reads_the_constant_of_a_path_when_it_is_asked_and_no_other(
        monkeypatch, tmp_path, member, owner, constant):
    monkeypatch.setattr(owner, constant, tmp_path)

    answers = {name: getattr(automerge_queue.state_port, name)() for name in STATE_METHODS}

    assert answers == {**PRODUCT_ANSWERS, member: tmp_path}


def test_a_pass_of_the_product_runs_on_the_files_that_its_own_state_names(monkeypatch, tmp_path):
    """The product's lease and the product's port, with no double: the lock and the atomic write."""
    base = _owner_only(tmp_path, "pass")
    monkeypatch.setattr(automerge_queue, "STATE_PATH", base / "queue.json")
    monkeypatch.setattr(automerge_queue, "EXECUTOR_LOCK_PATH", base / "pass.lock")
    store = automerge_queue.QueueStore(repositories=["core-repo"])

    with store.locked() as queue:
        store.save(queue)

    assert sorted(path.name for path in base.iterdir()) == ["pass.lock", "queue.json"]
    assert stat.S_IMODE((base / "pass.lock").stat().st_mode) == 0o600
    assert stat.S_IMODE((base / "queue.json").stat().st_mode) == 0o600


# -- a path that a caller leaves out is asked of the port when the call runs --------


def test_a_lock_taken_without_a_path_holds_the_file_that_the_state_port_names(monkeypatch, state_paths):
    lease = _HostLease()
    monkeypatch.setattr(automerge_queue, "lease_port", lease)

    _hold(automerge_queue.executor_lock())

    assert lease.asked == [("executor_lock", state_paths.lock, *LOCK_DEFAULTS), ("held",), ("released",)]


def test_a_store_built_without_a_path_keeps_its_state_where_the_state_port_names(state_paths):
    store = automerge_queue.QueueStore(repositories=["core-repo"])

    store.save(automerge_queue.empty_state())

    assert store.path == state_paths.state
    assert state_paths.state.is_file()
    assert store.read() == automerge_queue.empty_state()


def test_a_store_built_without_a_path_takes_the_lock_of_its_pass_from_the_state_port(monkeypatch, state_paths):
    lease = _HostLease()
    monkeypatch.setattr(automerge_queue, "lease_port", lease)

    with automerge_queue.QueueStore(repositories=["core-repo"]).locked() as queue:
        assert queue == automerge_queue.empty_state()

    assert lease.asked == [("executor_lock", state_paths.lock, *LOCK_DEFAULTS), ("held",), ("released",)]


def test_a_follow_up_request_path_lies_in_the_directory_that_the_state_port_names(state_paths):
    path = review_followups.request_path(FORGE_REPOSITORY, MEMBER_PR)

    assert path.parent == state_paths.followups
    assert path.suffix == ".json"


def test_a_follow_up_request_is_recorded_in_the_directory_that_the_state_port_names(state_paths):
    path = review_followups.record_request(FORGE_REPOSITORY, MEMBER_PR)

    assert path == review_followups.request_path(FORGE_REPOSITORY, MEMBER_PR)
    assert path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(state_paths.followups.stat().st_mode) == 0o700


def test_the_discovery_checkpoint_lies_in_the_directory_that_the_state_port_names(state_paths):
    path, value = review_followups.discovery_checkpoint()

    assert path == state_paths.followups / "discovery.json"
    assert path.is_file()
    assert value["next_phase"] == "discover"


def test_the_status_of_a_follow_up_is_read_from_the_directory_that_the_state_port_names(state_paths):
    review_followups.record_request(FORGE_REPOSITORY, MEMBER_PR)

    assert REAL_STATUS(FORGE_REPOSITORY, MEMBER_PR) == STATUS_RECORDED
    assert REAL_STATUS(FORGE_REPOSITORY, OTHER_PR) == STATUS_ABSENT


@pytest.mark.parametrize("call", NAMED_PATH_CALLS)
def test_a_caller_that_names_its_paths_asks_the_state_port_for_nothing(monkeypatch, tmp_path, call):
    host = _HostState(_owner_only(tmp_path, "host"))
    monkeypatch.setattr(automerge_queue, "state_port", host)
    monkeypatch.setattr(automerge_queue, "lease_port", _HostLease())

    call(_owner_only(tmp_path, "named"))

    assert host.asked == []


# -- no state path is read or touched while the executor loads ---------------------


@pytest.mark.parametrize("source", EXECUTOR_SOURCES, ids=lambda path: path.name)
def test_no_default_argument_of_the_executor_binds_a_state_path_at_import(source):
    tree = ast.parse(source.read_text(encoding="utf-8"))

    assert _defaults_that_name_a_state_path(tree) == []


def test_the_scan_for_a_default_argument_that_binds_a_state_path_finds_one():
    tree = ast.parse("def a(path=STATE_PATH): ...\n"
                     "def b(*, root=queue.ROOT / 'x'): ...\n"
                     "c = lambda lock=EXECUTOR_LOCK_PATH: lock\n"
                     "def d(path=None, root=ROOTED): ...\n")

    assert _defaults_that_name_a_state_path(tree) == [1, 2, 3]


def test_loading_the_executor_touches_no_state_path_and_the_first_use_of_each_does():
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", WATCH, str(PRODUCT_ROOT),
         "automerge_queue", "review_followups", "merge_open_prs", "train"],
        capture_output=True, text=True, check=False, timeout=60)

    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen["at_import"] == []
    assert len(seen["first_use"]) == 3
    assert min(seen["first_use"]) > 0


def test_the_queue_does_not_load_the_follow_ups_and_the_product_state_loads_them_when_asked():
    """`review_followups` imports the queue, so the queue imports it on the first ask for its directory."""
    code = ("import sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from merge_guard.executor import automerge_queue\n"
            "assert 'merge_guard.executor.review_followups' not in sys.modules\n"
            "print(automerge_queue.state_port.followups_root())\n")

    done = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(PRODUCT_ROOT)],
                          capture_output=True, text=True, check=False, timeout=60)

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == str(PRODUCT_ANSWERS["followups_root"])


# -- the clock port ---------------------------------------------------------------

CLOCK_METHODS = frozenset({"now", "monotonic", "sleep"})
# Where a stepped clock starts. The wall clock reads the first second of the year 2100 and the monotonic clock a
# little over 52000 seconds, so a reading of the other clock, or of a real one, is never what a test expects.
WALL_START, MONO_START = 4_102_444_800.0, 52_000.5
# The modules that read the clock, and sleep, only through the port. The lock of a pass keeps the clock and the
# sleep that its caller passes to it, so `automerge_queue` is not among them.
CLOCK_SOURCES = [PRODUCT_ROOT / "merge_guard" / "executor" / "merge_open_prs.py",
                 PRODUCT_ROOT / "merge_guard" / "executor" / "review_followups.py"]
# The functions of `time` that the port names, and the constructors of `datetime` that read the same wall clock.
CLOCK_TIME_FUNCTIONS = frozenset({"time", "monotonic", "sleep"})
CLOCK_DATETIME_READS = frozenset({"now", "utcnow", "today"})
# A default argument takes its value when the module loads, so none may name the seam: the port is never asked.
CLOCK_NAMES = frozenset({"clock_port"})
# One wait of the queue in each row: what the gate reports for the head, the bound of the wait in seconds, the
# reason that the result names while it lasts, the reason that it names at the bound, and the reason of the park.
CI_WAITS = [
    pytest.param(_in_progress(), merge_open_prs.CI_WAIT_SECONDS,
                 "CI_RUN_IN_PROGRESS", "CI_STALLED", "ci_stalled", id="run-in-progress"),
    pytest.param(_queue_inspect(ci="pending", conclusion=None, blocking_reason="CI_RUN_QUEUED"),
                 merge_open_prs.CI_START_WAIT_SECONDS,
                 "CI_RUN_QUEUED", "CI_STALLED", "ci_stalled", id="run-never-started"),
    pytest.param(_queue_inspect(ci="pending", conclusion=None, run=None, attempt=None,
                                blocking_reason="CI_RUN_MISSING", recorded_base_sha="b" * 40),
                 merge_open_prs.CI_MISSING_SECONDS,
                 "CI_RUN_MISSING", "CI_RUN_MISSING_STALLED", "ci_run_missing", id="run-missing"),
]


class SteppedClock:
    """A clock that a test steps: each reading is the value that the test last set, and `sleep` is the one move.

    `sleep` records its argument and advances `mono` alone, as a real sleep advances the clock that a wait is
    measured on. It fails the test once it is asked for more than *budget* sleeps, so that a loop that waits on
    a clock that never moves ends the test and does not spin.
    """

    def __init__(self, *, budget=100):
        self.wall, self.mono = WALL_START, MONO_START
        self.sleeps = []
        self.budget = budget

    def now(self):
        return self.wall

    def monotonic(self):
        return self.mono

    def sleep(self, seconds, /):
        if len(self.sleeps) >= self.budget:
            pytest.fail(f"the clock was asked for more than {self.budget} sleeps", pytrace=False)
        self.sleeps.append(seconds)
        self.mono += seconds


class _TimeStandIn:
    """What a test puts in the place of `merge_open_prs.time`: three functions, and the real module for the rest.

    The shared `time` module keeps its real clocks, so the waits of a subprocess and of a thread keep theirs.
    """

    def __init__(self, wall, monotonic, sleep):
        self.time, self.monotonic, self.sleep = wall, monotonic, sleep

    def __getattr__(self, name):
        return getattr(time, name)


def _no_read(name):
    """A function of `time` that fails the test that calls it: the executor must have asked its clock port."""

    def read(*arguments):
        pytest.fail(f"the executor called time.{name} although its clock port is not the product's",
                    pytrace=False)

    return read


@pytest.fixture(params=["host-port", "patched-module"])
def stepped_clock(request, monkeypatch):
    """The clock that the executor must read, in two worlds that differ in what stands behind it.

    With a host port, `clock_port` is a host's object that the test steps, and the `time` of `merge_open_prs`
    fails on every clock read and every sleep. With the patched module, `clock_port` is the product's own
    `SystemClock`, which the module built when it loaded, and a patch moved the `time` that it reads. A site that
    reads `time` itself fails the first world, and a port that binds the functions of `time` when it is built
    fails the second. The result is the one clock that both worlds step.
    """
    stepped = SteppedClock()
    if request.param == "host-port":
        monkeypatch.setattr(merge_open_prs, "clock_port", stepped)
        monkeypatch.setattr(merge_open_prs, "time", _TimeStandIn(
            _no_read("time"), _no_read("monotonic"), _no_read("sleep")))
    else:
        assert type(merge_open_prs.clock_port) is merge_open_prs.SystemClock
        monkeypatch.setattr(merge_open_prs, "time", _TimeStandIn(
            lambda: stepped.wall, lambda: stepped.mono, stepped.sleep))
    return stepped


def _clock_stub(without=None):
    """An object with the members of the clock port and no other, less the one that *without* names."""
    methods = {name: lambda self, *arguments, **keywords: None for name in CLOCK_METHODS - {without}}
    return type("ClockStub", (), methods)()


def test_the_clock_port_declares_exactly_these_members():
    assert _methods(ClockPort) == CLOCK_METHODS
    assert set(ClockPort.__annotations__) == set()


def test_an_object_with_every_member_satisfies_the_clock_port():
    assert isinstance(_clock_stub(), ClockPort)


@pytest.mark.parametrize("name", sorted(CLOCK_METHODS))
def test_an_object_without_a_member_does_not_satisfy_the_clock_port(name):
    assert not isinstance(_clock_stub(without=name), ClockPort)


def test_a_stepped_clock_satisfies_the_clock_port():
    assert isinstance(SteppedClock(), ClockPort)


def test_the_product_clock_satisfies_the_port_and_is_the_default():
    assert isinstance(merge_open_prs.SystemClock(), ClockPort)
    assert type(merge_open_prs.clock_port) is merge_open_prs.SystemClock


def test_the_clock_port_takes_the_sleep_by_position():
    """A host may name its parameter as it likes, because the executor passes the seconds by position."""
    positional, none = inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.empty
    assert _shape(ClockPort.now) == []
    assert _shape(ClockPort.monotonic) == []
    assert _shape(ClockPort.sleep) == [("seconds", positional, none)]


@pytest.mark.parametrize("name", sorted(CLOCK_METHODS))
def test_the_product_clock_has_the_shape_that_the_port_declares(name):
    assert _shape(getattr(merge_open_prs.SystemClock, name)) == _shape(getattr(ClockPort, name))


# -- the clock of the product -----------------------------------------------------


def test_the_product_clock_reads_the_clocks_of_the_standard_library_and_sleeps_on_them():
    port = merge_open_prs.SystemClock()

    before = time.time()
    wall = port.now()
    after = time.time()
    assert before <= wall <= after

    before = time.monotonic()
    mono = port.monotonic()
    after = time.monotonic()
    assert before <= mono <= after

    before = time.monotonic()
    assert port.sleep(0.01) is None
    assert time.monotonic() - before >= 0.01


def test_the_product_clock_reads_the_time_module_of_its_own_module_each_time_it_is_asked(monkeypatch):
    stepped = SteppedClock()
    port = merge_open_prs.SystemClock()  # built before the patch, as the module builds `clock_port`
    monkeypatch.setattr(merge_open_prs, "time", _TimeStandIn(
        lambda: stepped.wall, lambda: stepped.mono, stepped.sleep))

    assert (port.now(), port.monotonic()) == (WALL_START, MONO_START)
    port.sleep(3.0)
    stepped.wall += 5
    assert (port.now(), port.monotonic()) == (WALL_START + 5, MONO_START + 3.0)
    assert stepped.sleeps == [3.0]


def test_the_default_clock_of_a_pass_asks_the_port_each_time_it_is_read(stepped_clock):
    assert merge_open_prs._wall_clock() == WALL_START

    stepped_clock.wall += 5

    assert merge_open_prs._wall_clock() == WALL_START + 5


@pytest.mark.parametrize("function", [
    merge_open_prs.run_automerge_pass, merge_open_prs._run_automerge_pass, merge_open_prs._review_ahead,
    merge_open_prs._ReviewBudget.__init__,
], ids=lambda function: function.__qualname__)
def test_the_default_clock_of_each_function_that_takes_one_is_the_reader_of_the_port(function):
    """Neither the function of `time`, which never asks the port, nor `clock_port.now`, the product's object."""
    assert inspect.signature(function).parameters["now"].default is merge_open_prs._wall_clock


# -- a pass on a stepped clock ----------------------------------------------------


def _single_pr_world(tmp_path, response):
    """A store, and a gate that lists the pull request 1 and reports *response* for its head."""
    gate = FakeGateApplication({"core-repo": [1]}, responses={("inspect", "core-repo", 1): dict(response)})
    return _queue_store(tmp_path), gate


def _run_pass(entry, tmp_path, gate, store):
    """One pass through `merge_open_prs.<entry>` that is given no clock: it takes the one of the port."""
    return getattr(merge_open_prs, entry)([_core_repo(tmp_path)], gate, queue_store=store)[0]


def _pass_every_gap(stepped, run, until):
    """Run a pass after each step of the wall clock of at most `PASS_GAP_SECONDS`, until it reads *until*.

    A longer step is a downtime of the executor, which a pass does not count as waiting, so a wait is driven
    on steps that stay under it. The result is the summary of the last pass.
    """
    summary = None
    while stepped.wall < until:
        stepped.wall = min(until, stepped.wall + merge_open_prs.PASS_GAP_SECONDS)
        summary = run()
    return summary


@pytest.mark.parametrize("entry", ["run_automerge_pass", "_run_automerge_pass"])
@pytest.mark.parametrize(("response", "seconds", "waiting", "stalled", "parked"), CI_WAITS)
def test_a_pass_on_a_stepped_clock_parks_a_wait_at_its_bound_and_not_before(
        stepped_clock, tmp_path, entry, response, seconds, waiting, stalled, parked):
    store, gate = _single_pr_world(tmp_path, response)

    def run():
        return _run_pass(entry, tmp_path, gate, store)

    run()
    assert store.read()["repositories"]["core-repo"]["active"]["wait_since"] == WALL_START

    before = _pass_every_gap(stepped_clock, run, WALL_START + seconds - 1)
    assert before["results"] == [{"pr": 1, "outcome": "retained", "reason": waiting}]
    assert store.read()["repositories"]["core-repo"]["parked"] == {}

    at_the_bound = _pass_every_gap(stepped_clock, run, WALL_START + seconds)
    assert at_the_bound["results"] == [{"pr": 1, "outcome": "retained", "reason": stalled}]
    park = store.read()["repositories"]["core-repo"]["parked"]["1"]
    assert (park["reason"], park["since"]) == (parked, WALL_START + seconds)


@pytest.mark.parametrize(("gap", "waited"), [
    (merge_open_prs.PASS_GAP_SECONDS + 1, 30),
    (merge_open_prs.PASS_GAP_SECONDS, merge_open_prs.PASS_GAP_SECONDS + 30),
], ids=["above-the-gap", "at-the-gap"])
def test_a_pass_finds_the_time_that_the_executor_was_down_on_the_clock_of_the_port(
        stepped_clock, tmp_path, gap, waited):
    """A downtime above `PASS_GAP_SECONDS` is not waiting: the wait stamps move forward by the whole gap."""
    store, gate = _single_pr_world(tmp_path, _in_progress())
    with store.locked() as state:
        state["repositories"]["core-repo"] = {
            "active": {"pr": 1, "head": "a" * 40, "base": "b" * 40, "run": [11, 1],
                       "wait_since": WALL_START - gap - 30, "started": True},
            "parked": {}}
        state["last_pass"] = WALL_START - gap
        store.save(state)

    summary = _run_pass("run_automerge_pass", tmp_path, gate, store)

    assert summary["head_wait_s"] == waited
    assert store.read()["repositories"]["core-repo"]["active"]["wait_since"] == WALL_START - waited


def test_a_pass_stamps_the_end_of_its_work_with_the_clock_of_the_port(stepped_clock, tmp_path):
    store, gate = _single_pr_world(tmp_path, _in_progress())
    inspect_pull = gate.inspect

    def inspect_slowly(repository, pr):
        stepped_clock.wall += 7  # The work of the pass takes seven seconds.
        return inspect_pull(repository, pr)

    gate.inspect = inspect_slowly

    _run_pass("run_automerge_pass", tmp_path, gate, store)

    assert stepped_clock.wall > WALL_START
    assert store.read()["last_pass"] == stepped_clock.wall


@pytest.mark.parametrize("pass_clock", [{}, {"now": lambda: 1000.0}], ids=["clock-of-the-port", "own-clock"])
def test_a_pass_that_yields_to_a_deploy_stamps_the_end_of_its_work_with_the_clock_of_the_port(
        stepped_clock, tmp_path, monkeypatch, pass_clock):
    """The start of the pass is stamped as well, and the stamp of the yield is the later of the two.

    Both stamps are on the host clock, so a pass that is given its own clock stamps them on the port too.
    """
    guard = FakeDeployGuard()
    monkeypatch.setattr(merge_open_prs, "deploy_guard", guard)
    store, gate = _single_pr_world(tmp_path, _queue_inspect(review="missing"))
    stamps = []

    def review(repository, pr, head, base, executor_run, retry_of=None):
        stamps.append(store.read()["last_pass"])
        stepped_clock.wall += 40
        guard.lock = LOCK_HELD  # The deploy arrives while the review runs.
        return {"ok": True, "dispatched": True, "verdict": "APPROVED"}

    gate.review = review

    summary = merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=store, **pass_clock)[0]

    assert summary["hold"]["reason"] == "DEPLOY_WAITING"
    assert stamps == [WALL_START]
    assert store.read()["last_pass"] == WALL_START + 40


def test_a_pass_that_is_given_its_own_clock_keeps_it_for_its_waits_and_stamps_its_run_on_the_port(
        stepped_clock, tmp_path):
    store, gate = _single_pr_world(tmp_path, _in_progress())

    merge_open_prs.run_automerge_pass([_core_repo(tmp_path)], gate, queue_store=store, now=lambda: 1000.0)

    state = store.read()
    assert state["repositories"]["core-repo"]["active"]["wait_since"] == 1000.0
    assert state["last_pass"] == WALL_START


def test_the_review_budget_measures_the_pass_deadline_on_the_clock_of_the_port(stepped_clock):
    room = (merge_open_prs.PRIVATE_REVIEW_SUBPROCESS_TIMEOUT_SECONDS
            + merge_open_prs.PASS_DEADLINE_MARGIN_SECONDS)
    budget = merge_open_prs._ReviewBudget(object(), 1, deadline=WALL_START + room + 1)

    assert budget.out_of_time() is False

    stepped_clock.wall += 2

    assert budget.out_of_time() is True


# -- the waits of the batch merge and of the merge train --------------------------


class _MergeabilityForge:
    """A forge client that answers each ask for the mergeability of a pull request from a script."""

    def __init__(self, path, answers):
        self.repository = SimpleNamespace(path=path)
        self.answers = list(answers)
        self.asked = 0

    def mergeable(self, pull):
        self.asked += 1
        return self.answers.pop(0)


def test_a_mergeability_that_the_forge_has_not_computed_is_waited_for_on_the_clock_port(
        stepped_clock, tmp_path):
    forge = _MergeabilityForge(tmp_path, ["UNKNOWN", "HEAD_CHANGED"])

    record = merge_open_prs.merge_one(_pull_with_head(HEAD), forge, False)

    assert record == {"pr": 7, "outcome": "failed",
                      "reason": "pull-request head changed after batch selection"}
    assert forge.asked == 2
    assert stepped_clock.sleeps == [merge_open_prs.UNKNOWN_RETRY_SECONDS]
    assert stepped_clock.mono == MONO_START + merge_open_prs.UNKNOWN_RETRY_SECONDS


def test_a_mergeability_that_the_forge_has_computed_is_not_waited_for(stepped_clock, tmp_path):
    forge = _MergeabilityForge(tmp_path, ["HEAD_CHANGED"])

    merge_open_prs.merge_one(_pull_with_head(HEAD), forge, False)

    assert forge.asked == 1
    assert stepped_clock.sleeps == []


class _RefusingHost:
    """A host whose merge of a train member refuses for a mergeability that the forge has not computed.

    It refuses *refusals* times and then merges. Without a count, it refuses every time. It fails the test
    once it is asked more than *budget* times, so that a wait that no clock ends does not spin.
    """

    def __init__(self, refusals=None, *, budget=100):
        self.refusals = refusals
        self.budget = budget
        self.asked = 0

    def train_member_merge(self, repository, owner, member, head):
        self.asked += 1
        if self.asked > self.budget:
            pytest.fail(f"the host was asked more than {self.budget} times: the wait does not end",
                        pytrace=False)
        if self.refusals is not None and self.asked > self.refusals:
            return {"ok": True}
        return {"ok": False, "code": "PR_MERGE_FAILED", "detail": {"mergeable": False}}


REFUSED = {"ok": False, "code": "PR_MERGE_FAILED", "detail": {"mergeable": False}}


@pytest.mark.parametrize(("elapsed", "refusals", "sleeps", "result"), [
    (0, None, [2.0] * 30, REFUSED),
    (45, None, [2.0] * 7 + [1.0], REFUSED),
    (merge_open_prs.MERGEABLE_SETTLE_SECONDS, None, [], REFUSED),
    (0, 3, [2.0] * 3, {"ok": True}),
    (None, None, [], REFUSED),
], ids=["whole-window", "part-of-the-window", "window-used-up", "mergeable-after-three", "no-window"])
def test_the_wait_of_the_train_for_a_mergeability_runs_on_the_clock_port(
        stepped_clock, tmp_path, elapsed, refusals, sleeps, result):
    """The part of the 60 seconds that is left comes from the wall clock; the wait ends on the monotonic one."""
    host = _RefusingHost(refusals)
    since = None if elapsed is None else stepped_clock.wall - elapsed

    answer = merge_open_prs._settled_train_member_merge(
        host, _repository(tmp_path), {"pr": TRAIN_PR}, {"pr": MEMBER_PR, "head": HEAD},
        stepped_clock.now, since)

    assert answer == result
    assert host.asked == len(sleeps) + 1
    assert stepped_clock.sleeps == sleeps
    assert stepped_clock.mono == MONO_START + sum(sleeps)
    assert stepped_clock.wall == WALL_START


# -- the follow-ups ---------------------------------------------------------------


def test_a_new_discovery_checkpoint_is_stamped_with_the_clock_of_the_port(stepped_clock, tmp_path):
    named = _owner_only(tmp_path, "named")
    stepped_clock.wall = WALL_START + 0.75

    _path, value = review_followups.discovery_checkpoint(named / "f")

    assert value["activated_at"] == "2100-01-01T00:00:00+00:00"
    stepped_clock.wall += 3600
    assert review_followups.discovery_checkpoint(named / "f")[1] == value  # The first time stays.


# -- no read of a clock, and no sleep, outside the port ---------------------------


def _clock_reads(tree):
    """The line of each reference to a clock of the standard library, or to a sleep, outside `SystemClock`.

    A reference counts, and not only a call: a default argument of `time.time` binds the clock when the module
    loads. It is the `time`, `monotonic` or `sleep` of the module `time`, under its own name or under an alias,
    a name that `from time import` brings in, and the `now`, `utcnow` or `today` of `datetime`.
    """
    modules = {"time"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.asname for alias in node.names if alias.name == "time" and alias.asname}
    allowed = {id(inner) for node in ast.walk(tree)
               if isinstance(node, ast.ClassDef) and node.name == "SystemClock" for inner in ast.walk(node)}
    lines = []
    for node in ast.walk(tree):
        if id(node) in allowed:
            continue
        if isinstance(node, ast.ImportFrom):
            lines += [node.lineno for alias in node.names
                      if node.module == "time" and alias.name in CLOCK_TIME_FUNCTIONS]
        elif isinstance(node, ast.Attribute):
            owner = node.value
            from_time = (isinstance(owner, ast.Name) and owner.id in modules
                         and node.attr in CLOCK_TIME_FUNCTIONS)
            from_datetime = node.attr in CLOCK_DATETIME_READS and (
                isinstance(owner, ast.Name) and owner.id in {"datetime", "date"}
                or isinstance(owner, ast.Attribute) and owner.attr in {"datetime", "date"})
            if from_time or from_datetime:
                lines.append(node.lineno)
    return sorted(lines)


def _defaults_that_name_the_clock_port(tree):
    """The line of each default value, in a function or a lambda, that names the seam of the clock."""
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            defaults = [*node.args.defaults, *(value for value in node.args.kw_defaults if value is not None)]
            lines += [value.lineno for value in defaults
                      if any(isinstance(part, ast.Name) and part.id in CLOCK_NAMES
                             or isinstance(part, ast.Attribute) and part.attr in CLOCK_NAMES
                             for part in ast.walk(value))]
    return sorted(lines)


@pytest.mark.parametrize("source", CLOCK_SOURCES, ids=lambda path: path.name)
def test_no_routed_module_reads_a_clock_or_sleeps_outside_the_product_clock(source):
    tree = ast.parse(source.read_text(encoding="utf-8"))

    assert _clock_reads(tree) == []


def test_the_scan_for_a_read_of_a_clock_finds_each_form_of_one():
    tree = ast.parse("import time\n"                                   # 1: not a read
                     "import time as clock\n"                          # 2: not a read
                     "from time import monotonic\n"                    # 3: a name that is brought in
                     "from datetime import UTC, datetime\n"            # 4: not a read
                     "time.sleep(1)\n"                                 # 5: a call
                     "def a(now=time.time): ...\n"                     # 6: a reference
                     "clock.monotonic()\n"                             # 7: an alias
                     "datetime.now(UTC)\n"                             # 8: the wall clock of datetime
                     "datetime.datetime.utcnow()\n"                    # 9: the same, by the module
                     "datetime.fromtimestamp(0, UTC)\n"                # 10: a conversion
                     "datetime.fromisoformat('2100-01-01T00:00:00+00:00')\n"  # 11: a parse
                     "time.strftime('%Y', time.gmtime(0))\n"           # 12: a format of a given instant
                     "class SystemClock:\n"                            # 13: the one place that may read
                     "    def now(self):\n"                            # 14
                     "        return time.time()\n"                    # 15
                     "    def wait(self):\n"                           # 16
                     "        time.sleep(1)\n")                        # 17

    assert _clock_reads(tree) == [3, 5, 6, 7, 8, 9]


def test_the_product_clock_holds_exactly_the_three_reads_of_the_time_module():
    tree = ast.parse(CLOCK_SOURCES[0].read_text(encoding="utf-8"))
    product = next(node for node in ast.walk(tree)
                   if isinstance(node, ast.ClassDef) and node.name == "SystemClock")

    assert sorted(node.attr for node in ast.walk(product)
                  if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                  and node.value.id == "time") == ["monotonic", "sleep", "time"]


@pytest.mark.parametrize("source", CLOCK_SOURCES, ids=lambda path: path.name)
def test_no_default_argument_of_a_routed_module_binds_the_clock_port_at_import(source):
    tree = ast.parse(source.read_text(encoding="utf-8"))

    assert _defaults_that_name_the_clock_port(tree) == []


def test_the_scan_for_a_default_argument_that_binds_the_clock_port_finds_one():
    tree = ast.parse("def a(now=clock_port.now): ...\n"
                     "def b(*, wait=merge_open_prs.clock_port.sleep): ...\n"
                     "c = lambda now=clock_port: now\n"
                     "def d(now=_wall_clock, port=None): ...\n")

    assert _defaults_that_name_the_clock_port(tree) == [1, 2, 3]


# -- the journal port -------------------------------------------------------------

JOURNAL_METHODS = frozenset({"log_handler", "write_summary"})
# The tag that the operator names with `--executor-run`, and the summary of an `--automerge` run over one repository
# that has nothing to merge, as `main` builds it.
RUN_TAG = "run:1"
PAYLOAD = {"repositories": [{"repository": "core-repo", "results": []}], "executor_run": RUN_TAG, "ok": True}
# The text that the product writes for that summary in each layout, the record that a run logs for it, and the
# text of the summary of a batch merge under `--json`. They are literal, so that a change of an indent, of a
# separator or of the order of the keys shows.
SUMMARY_INDENTED = """\
{
  "repositories": [
    {
      "repository": "core-repo",
      "results": []
    }
  ],
  "executor_run": "run:1",
  "ok": true
}
"""
# What the product writes for that summary under `--json`, which adds the facts of the decisions.
SUMMARY_WITH_FACTS = """\
{
  "repositories": [
    {
      "repository": "core-repo",
      "results": []
    }
  ],
  "executor_run": "run:1",
  "ok": true,
  "facts": []
}
"""
SUMMARY_COMPACT = (
    '{"repositories": [{"repository": "core-repo", "results": []}], "executor_run": "run:1", "ok": true}\n')
JOURNAL_RECORD = ('automerge result {"repositories":[{"repository":"core-repo","results":[]}],'
                  '"executor_run":"run:1","ok":true}')
BATCH_SUMMARY = """\
{
  "repositories": [
    {
      "repository": "core-repo",
      "notes": [],
      "results": []
    }
  ],
  "facts": []
}
"""
# A line at each level that has a syslog priority, as the product writes it with the prefix and without it.
JOURNAL_LEVELS = (logging.CRITICAL, logging.ERROR, logging.WARNING, logging.INFO, logging.DEBUG)
PREFIXED_LINES = ["<2>CRITICAL boom", "<3>ERROR boom", "<4>WARNING boom", "<6>INFO boom", "<7>DEBUG boom"]
PLAIN_LINES = ["CRITICAL boom", "ERROR boom", "WARNING boom", "INFO boom", "DEBUG boom"]
# What systemd puts in `JOURNAL_STREAM` for a process whose standard error stream is the journal: a device and
# an inode.
STREAM_OF_A_JOURNAL = "8:12345"
# The tag that a run without `--executor-run` names in its summary.
DEFAULT_RUN_TAG = merge_open_prs.DEFAULT_EXECUTOR_RUN_PREFIX
# The module that holds the journal of the product, and the class that is it. The scan below lets that class build
# handlers and formatters and read `JOURNAL_STREAM`, and nothing else does.
JOURNAL_SOURCE = PRODUCT_ROOT / "merge_guard" / "executor" / "merge_open_prs.py"
JOURNAL_OWNER = "StreamJournal"
# The calls of a logger that give text to a log record.
RECORD_CALLS = frozenset({"debug", "info", "warning", "error", "critical", "exception", "log"})


class _HostHandler(logging.Handler):
    """The handler of a host: it keeps what reaches it as an event, and it writes nothing."""

    def __init__(self, events):
        super().__init__()
        self.events = events

    def emit(self, record):
        self.events.append(("log", record.levelname, record.getMessage()))


class _HostJournal:
    """A host's journal that a test scripts, and that records what the executor asked of it.

    One list holds the requests, in the order of the calls, and each log record that reaches the handler of this
    journal, so that a test reads the order of the output too. The parameters carry names that the port does not
    use, because the port declares them positional-only: a call by keyword fails here.
    """

    def __init__(self):
        self.events = []
        self.handler = _HostHandler(self.events)

    def log_handler(self, wanted, /):
        self.events.append(("log_handler", wanted))
        return self.handler

    def write_summary(self, document, /, *, indent):
        self.events.append(("write_summary", document, indent))


def _no_journal(name):
    """A member of the product's journal that fails the test that calls it: the executor must ask its port."""

    def asked(*arguments, **keywords):
        pytest.fail(f"the executor asked the product's journal for {name}, not its journal port", pytrace=False)

    return asked


@pytest.fixture
def host_journal(monkeypatch):
    """A host's journal in the place of the product's, and the product's journal made to fail a test that asks it.

    The members that fail are set on the class, so an instance that the module built when it loaded fails too. A
    site that does not ask `journal_port` when it runs, or that asks the product's journal itself, fails the test.
    """
    host = _HostJournal()
    monkeypatch.setattr(merge_open_prs, "journal_port", host)
    for name in sorted(JOURNAL_METHODS):
        monkeypatch.setattr(merge_open_prs.StreamJournal, name, _no_journal(name))
    return host


def _journal_stub(without=None):
    """An object with the members of the journal port and no other, less the one that *without* names."""
    methods = {name: lambda self, *arguments, **keywords: None for name in JOURNAL_METHODS - {without}}
    return type("JournalStub", (), methods)()


@contextlib.contextmanager
def _bare_root_logger():
    """The root logger as a process that has just started has it: no handler, so `basicConfig` installs one.

    pytest keeps handlers of its own on the root logger, and `basicConfig` does nothing while there is one. The
    logger comes back as it was, with its handlers and its level, which `basicConfig` sets.
    """
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    for handler in handlers:
        root.removeHandler(handler)
    try:
        yield root
    finally:
        for handler in list(root.handlers):
            root.removeHandler(handler)
        for handler in handlers:
            root.addHandler(handler)
        root.setLevel(level)


def _run_main(argv):
    """`main(argv)` on a bare root logger: its exit code, the handlers that it left on the logger, and the level."""
    with _bare_root_logger() as root:
        code = merge_open_prs.main(argv)
        return code, list(root.handlers), root.level


def _automerge_world(monkeypatch, tmp_path):
    """The `--automerge` command over the default repositories, with a pass that finds nothing to merge."""
    monkeypatch.delenv("GATE_AUTOMERGE_PASS_DEADLINE_SECONDS", raising=False)
    records = {name: merge_open_prs.Repository(name, tmp_path / name, "forgejo", f"acme/{name}")
               for name in merge_open_prs.DEFAULT_REPOSITORIES}
    monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: records)
    monkeypatch.setattr(merge_open_prs, "_deploy_in_progress", lambda: None)
    monkeypatch.setattr(merge_open_prs, "run_automerge_pass",
                        lambda selected, **keywords: [{"repository": "core-repo", "results": []}])


def _batch_world(monkeypatch, tmp_path):
    """The batch merge of `core-repo`, whose run finds no pull request."""
    monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: {"core-repo": _repository(tmp_path)})
    monkeypatch.setattr(merge_open_prs, "run_one", lambda record, args: {
        "repository": record.name, "notes": [], "results": []})


def _no_catalog():
    raise RuntimeError("no catalog")


def test_the_journal_port_declares_exactly_these_members():
    assert _methods(JournalPort) == JOURNAL_METHODS
    assert set(JournalPort.__annotations__) == set()


def test_an_object_with_every_member_satisfies_the_journal_port():
    assert isinstance(_journal_stub(), JournalPort)


@pytest.mark.parametrize("name", sorted(JOURNAL_METHODS))
def test_an_object_without_a_member_does_not_satisfy_the_journal_port(name):
    assert not isinstance(_journal_stub(without=name), JournalPort)


def test_a_host_journal_satisfies_the_journal_port():
    assert isinstance(_HostJournal(), JournalPort)


def test_the_product_journal_satisfies_the_port_and_is_the_default():
    assert isinstance(merge_open_prs.StreamJournal(), JournalPort)
    assert type(merge_open_prs.journal_port) is merge_open_prs.StreamJournal


def test_the_journal_port_takes_its_arguments_as_the_executor_passes_them():
    """A host names its parameters as it likes: the executor passes the flag and the summary by position."""
    positional, keyword, none = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.KEYWORD_ONLY,
                                 inspect.Parameter.empty)
    assert _shape(JournalPort.log_handler) == [("level_prefix", positional, none)]
    assert _shape(JournalPort.write_summary) == [("payload", positional, none), ("indent", keyword, none)]


@pytest.mark.parametrize("name", sorted(JOURNAL_METHODS))
def test_the_product_journal_has_the_shape_that_the_port_declares(name):
    assert _shape(getattr(merge_open_prs.StreamJournal, name)) == _shape(getattr(JournalPort, name))


# -- the journal of the product ---------------------------------------------------


@pytest.mark.parametrize(("indent", "text"), [(2, SUMMARY_INDENTED), (None, SUMMARY_COMPACT)],
                         ids=["indented", "compact"])
def test_the_product_journal_prints_the_summary_in_the_layout_of_its_indent(capsys, indent, text):
    assert merge_open_prs.StreamJournal().write_summary(PAYLOAD, indent=indent) is None

    assert capsys.readouterr() == (text, "")


@pytest.mark.parametrize(("environment", "level_prefix", "prefixed"), [
    pytest.param(None, False, False, id="terminal"),
    pytest.param(STREAM_OF_A_JOURNAL, False, True, id="journal"),
    pytest.param("", False, False, id="empty-journal-stream"),
    pytest.param(None, True, True, id="flag"),
    pytest.param("", True, True, id="flag-and-empty-journal-stream"),
    pytest.param(STREAM_OF_A_JOURNAL, True, True, id="flag-and-journal"),
])
def test_the_product_journal_prefixes_a_line_with_its_priority_for_a_journal_or_on_request(
        monkeypatch, environment, level_prefix, prefixed):
    if environment is None:
        monkeypatch.delenv("JOURNAL_STREAM", raising=False)
    else:
        monkeypatch.setenv("JOURNAL_STREAM", environment)

    handler = merge_open_prs.StreamJournal().log_handler(level_prefix)

    lines = [handler.format(logging.LogRecord("x", level, __file__, 1, "boom", (), None))
             for level in JOURNAL_LEVELS]
    assert lines == (PREFIXED_LINES if prefixed else PLAIN_LINES)
    assert type(handler) is logging.StreamHandler


def test_the_product_journal_reads_the_environment_and_the_streams_when_it_is_asked(monkeypatch):
    monkeypatch.delenv("JOURNAL_STREAM", raising=False)
    # Built before the environment and the streams change, as the module builds `journal_port`.
    journal = merge_open_prs.StreamJournal()
    stderr, stdout = io.StringIO(), io.StringIO()
    monkeypatch.setenv("JOURNAL_STREAM", STREAM_OF_A_JOURNAL)
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(sys, "stdout", stdout)

    handler = journal.log_handler(False)
    handler.handle(logging.LogRecord("x", logging.ERROR, __file__, 1, "boom", (), None))
    journal.write_summary(PAYLOAD, indent=None)

    assert (stderr.getvalue(), stdout.getvalue()) == ("<3>ERROR boom\n", SUMMARY_COMPACT)
    assert journal.log_handler(False) is not handler


# -- what the product writes, byte for byte ---------------------------------------


@pytest.mark.parametrize(("argv", "environment", "tag", "summary", "prefix"), [
    pytest.param(["--json", "--executor-run", RUN_TAG], None, RUN_TAG, SUMMARY_WITH_FACTS, "", id="indented"),
    pytest.param(["--executor-run", RUN_TAG], None, RUN_TAG, SUMMARY_COMPACT, "", id="compact"),
    pytest.param(["--json", "--executor-run", RUN_TAG], STREAM_OF_A_JOURNAL, RUN_TAG, SUMMARY_WITH_FACTS, "<6>",
                 id="journal"),
    pytest.param(["--json", "--executor-run", RUN_TAG, "--level-prefix"], None, RUN_TAG, SUMMARY_WITH_FACTS, "<6>",
                 id="level-prefix"),
    pytest.param(["--json", "--executor-run", RUN_TAG], "", RUN_TAG, SUMMARY_WITH_FACTS, "",
                 id="empty-journal-stream"),
    pytest.param(["--json"], None, DEFAULT_RUN_TAG, SUMMARY_WITH_FACTS, "", id="default-tag"),
])
def test_the_journal_of_an_automerge_run_is_byte_for_byte_what_the_product_always_wrote(
        monkeypatch, tmp_path, capsys, argv, environment, tag, summary, prefix):
    _automerge_world(monkeypatch, tmp_path)
    if environment is None:
        monkeypatch.delenv("JOURNAL_STREAM", raising=False)
    else:
        monkeypatch.setenv("JOURNAL_STREAM", environment)

    code, _, _ = _run_main(["--automerge", *argv])

    assert code == 0
    assert capsys.readouterr() == (summary.replace(RUN_TAG, tag),
                                   f"{prefix}INFO {JOURNAL_RECORD.replace(RUN_TAG, tag)}\n")


@pytest.mark.parametrize(("argv", "line"), [
    pytest.param([], "ERROR automerge: no catalog\n", id="plain"),
    pytest.param(["--level-prefix"], "<3>ERROR automerge: no catalog\n", id="level-prefix"),
])
def test_the_journal_of_a_run_without_a_catalog_is_byte_for_byte_what_the_product_always_wrote(
        monkeypatch, capsys, argv, line):
    monkeypatch.delenv("JOURNAL_STREAM", raising=False)
    monkeypatch.setattr(merge_open_prs, "load_repositories", _no_catalog)

    code, _, _ = _run_main(["--automerge", *argv])

    assert code == 2
    assert capsys.readouterr() == ("", "FATAL: no catalog\n" + line)


def test_the_journal_of_a_batch_merge_under_json_is_byte_for_byte_what_the_product_always_wrote(
        monkeypatch, tmp_path, capsys):
    _batch_world(monkeypatch, tmp_path)

    assert merge_open_prs.main(["--json", "core-repo"]) == 0

    assert capsys.readouterr() == (BATCH_SUMMARY, "")


# -- the sites of an `--automerge` run --------------------------------------------


@pytest.mark.parametrize(("argv", "wanted"), [
    pytest.param([], False, id="no-flag"),
    pytest.param(["--level-prefix"], True, id="level-prefix"),
])
def test_an_automerge_run_installs_the_handler_that_the_journal_port_gives(
        monkeypatch, tmp_path, capsys, host_journal, argv, wanted):
    _automerge_world(monkeypatch, tmp_path)

    code, handlers, level = _run_main(["--automerge", "--json", "--executor-run", RUN_TAG, *argv])

    assert code == 0
    assert [event for event in host_journal.events if event[0] == "log_handler"] == [("log_handler", wanted)]
    assert handlers == [host_journal.handler]
    assert level == logging.INFO
    assert ("log", "INFO", JOURNAL_RECORD) in host_journal.events
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(("argv", "indent", "tag", "facts"), [
    pytest.param(["--json", "--executor-run", RUN_TAG], 2, RUN_TAG, {"facts": []}, id="json"),
    pytest.param(["--executor-run", RUN_TAG], None, RUN_TAG, {}, id="compact"),
    pytest.param(["--json"], 2, DEFAULT_RUN_TAG, {"facts": []}, id="default-tag"),
])
def test_an_automerge_run_hands_its_summary_to_the_journal_port_after_it_logs_the_same_one(
        monkeypatch, tmp_path, capsys, host_journal, argv, indent, tag, facts):
    _automerge_world(monkeypatch, tmp_path)

    code, _, _ = _run_main(["--automerge", *argv])

    assert code == 0
    assert host_journal.events == [
        ("log_handler", False),
        ("log", "INFO", JOURNAL_RECORD.replace(RUN_TAG, tag)),
        ("write_summary", {**PAYLOAD, "executor_run": tag, **facts}, indent)]
    assert capsys.readouterr() == ("", "")


def test_an_automerge_run_asks_the_journal_port_for_its_handler_before_it_reads_the_catalog(
        monkeypatch, capsys, host_journal):
    def read_catalog():
        host_journal.events.append(("catalog",))
        raise RuntimeError("no catalog")

    monkeypatch.setattr(merge_open_prs, "load_repositories", read_catalog)

    code, _, _ = _run_main(["--automerge"])

    assert code == 2
    assert host_journal.events == [("log_handler", False), ("catalog",), ("log", "ERROR", "automerge: no catalog")]
    assert capsys.readouterr() == ("", "FATAL: no catalog\n")


def test_each_automerge_run_asks_the_journal_that_the_host_holds_when_it_runs(monkeypatch, tmp_path, host_journal):
    _automerge_world(monkeypatch, tmp_path)
    later = _HostJournal()

    _run_main(["--automerge"])
    monkeypatch.setattr(merge_open_prs, "journal_port", later)
    _run_main(["--automerge"])

    assert [event[0] for event in host_journal.events] == ["log_handler", "log", "write_summary"]
    assert [event[0] for event in later.events] == ["log_handler", "log", "write_summary"]


# -- the sites of the batch merge, and the commands that are no summary -----------


def test_a_batch_merge_under_json_hands_its_summary_to_the_journal_port(
        monkeypatch, tmp_path, capsys, host_journal):
    _batch_world(monkeypatch, tmp_path)

    assert merge_open_prs.main(["--json", "core-repo"]) == 0

    assert host_journal.events == [
        ("write_summary", {"repositories": [{"repository": "core-repo", "notes": [], "results": []}],
                           "facts": []}, 2)]
    assert capsys.readouterr() == ("", "")


def test_a_batch_merge_without_json_asks_the_journal_port_for_nothing(
        monkeypatch, tmp_path, capsys, host_journal):
    _batch_world(monkeypatch, tmp_path)

    assert merge_open_prs.main(["core-repo"]) == 0

    assert host_journal.events == []
    assert capsys.readouterr() == ("== core-repo ==\n", "")


@pytest.mark.parametrize(("argv", "printed"), [
    pytest.param(["--queue-show", "docs"], {"repositories": {"docs-repo": None}}, id="queue-show"),
    pytest.param(["--unpark", "5", "core-repo"], {"repositories": [{"repository": "core-repo", "unparked": {}}]},
                 id="unpark"),
])
def test_the_result_of_a_queue_command_is_no_summary_and_the_journal_port_is_not_asked(
        monkeypatch, tmp_path, capsys, host_journal, argv, printed):
    records = {name: merge_open_prs.Repository(name, tmp_path / name, "forgejo", f"acme/{name}")
               for name in merge_open_prs.DEFAULT_REPOSITORIES}
    monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: records)

    assert merge_open_prs.main(argv) == 0

    assert json.loads(capsys.readouterr().out) == printed
    assert host_journal.events == []


# -- no write of the output outside the port --------------------------------------


def _callee(call):
    """The name that *call* calls: `f` for `f(...)`, and `g` for `x.g(...)`."""
    function = call.func
    if isinstance(function, ast.Name):
        return function.id
    return function.attr if isinstance(function, ast.Attribute) else None


def _takes_its_handlers_from_the_port(call):
    """Whether a call of `basicConfig` takes each of its handlers from a call of `journal_port.log_handler`."""
    handlers = next((keyword.value for keyword in call.keywords if keyword.arg == "handlers"), None)
    return isinstance(handlers, ast.List | ast.Tuple) and bool(handlers.elts) and all(
        isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute) and item.func.attr == "log_handler"
        and isinstance(item.func.value, ast.Name) and item.func.value.id == "journal_port"
        for item in handlers.elts)


def _is_a_handler_or_a_formatter(name):
    """Whether *name* names a handler or a formatter class: a capital first, and `Handler` or `Formatter` last."""
    return name is not None and name.lstrip("_")[:1].isupper() and name.endswith(("Handler", "Formatter"))


def _is_a_json_write(call):
    """Whether *call* is a call of `json.dumps` or of `json.dump`."""
    function = call.func
    return (isinstance(function, ast.Attribute) and function.attr in {"dump", "dumps"}
            and isinstance(function.value, ast.Name) and function.value.id == "json")


def _journal_bypasses(tree, *, owner=JOURNAL_OWNER):
    """Each write of the executor's output that does not go through `journal_port`, as (line, form).

    The class that *owner* names is the product's own journal, and it may write: it is what the port holds until
    a host sets another object. Four forms count elsewhere. A handler or a formatter that is built here: a call
    of a class whose name ends in `Handler` or `Formatter`, or an import of one. A call of `basicConfig` that
    does not take each handler from the port. The name `JOURNAL_STREAM`, which a journal sets for a process
    whose standard error stream it is. And, in `main`, a call of `json.dumps` or `json.dump` that does not give
    text to a log record: a summary that `main` writes itself, or keeps to write. The results of `--queue-show`,
    `--unpark`, `--unpark-all`, `--reopen-review` and `--reopen-review-all` are no summary, so the functions that
    print them are no part of the scan.
    """
    nodes = list(ast.walk(tree))
    allowed = {id(inner) for node in nodes if isinstance(node, ast.ClassDef) and node.name == owner
               for inner in ast.walk(node)}
    in_main = {id(inner) for node in nodes if isinstance(node, ast.FunctionDef) and node.name == "main"
               for inner in ast.walk(node)}
    records = {id(argument) for node in nodes
               if isinstance(node, ast.Call) and _callee(node) in RECORD_CALLS for argument in node.args}
    found = []
    for node in nodes:
        if id(node) in allowed:
            continue
        if isinstance(node, ast.ImportFrom):
            found += [(node.lineno, alias.name) for alias in node.names
                      if (node.module in {"logging", "logging.handlers"}
                          and _is_a_handler_or_a_formatter(alias.name))
                      or (node.module == "json" and alias.name in {"dump", "dumps"})]
        elif isinstance(node, ast.Constant) and node.value == "JOURNAL_STREAM":
            found.append((node.lineno, "JOURNAL_STREAM"))
        elif isinstance(node, ast.Call):
            name = _callee(node)
            builds = _is_a_handler_or_a_formatter(name)
            configures = name == "basicConfig" and not _takes_its_handlers_from_the_port(node)
            if builds or configures:
                found.append((node.lineno, name))
            elif id(node) in in_main and id(node) not in records and _is_a_json_write(node):
                found.append((node.lineno, f"json.{name}"))
    return sorted(found)


def _reads_of_the_journal_port_outside_a_call_in_main(tree):
    """The line of each load of the name `journal_port` that is not the owner of a call of a member in `main`.

    Any other load binds the port early, or away from the place where it is asked: a default argument takes its
    value when the module loads, and an alias keeps the object that the name held when the alias was made.
    """
    owners = {id(node.func.value) for function in ast.walk(tree)
              if isinstance(function, ast.FunctionDef) and function.name == "main"
              for node in ast.walk(function) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    return sorted(node.lineno for node in ast.walk(tree)
                  if isinstance(node, ast.Name) and node.id == "journal_port" and isinstance(node.ctx, ast.Load)
                  and id(node) not in owners)


@pytest.mark.parametrize("source", EXECUTOR_SOURCES, ids=lambda path: path.name)
def test_no_executor_module_writes_its_output_outside_the_product_journal(source):
    tree = ast.parse(source.read_text(encoding="utf-8"))

    assert _journal_bypasses(tree) == []


def test_the_scan_for_a_write_outside_the_journal_finds_each_form_of_one():
    tree = ast.parse("import json, logging\n"                                         # 1: not a write
                     "from logging import StreamHandler\n"                            # 2: a handler brought in
                     "from logging.handlers import SysLogHandler as Sink\n"           # 3: the same, by an alias
                     "from logging import getLogger\n"                                # 4: not a handler
                     "from json import dumps\n"                                       # 5: a writer brought in
                     "logging.basicConfig(level=logging.INFO)\n"                      # 6: its own handler
                     "logging.basicConfig(handlers=[make()])\n"                       # 7: a handler from elsewhere
                     "logging.basicConfig(handlers=[journal_port.log_handler(a)])\n"  # 8: from the port
                     "handler = logging.StreamHandler()\n"                            # 9: a handler
                     "formatter = logging.Formatter('%(message)s')\n"                 # 10: a formatter
                     "own = _JournalPriorityFormatter('%(message)s')\n"               # 11: the product's formatter
                     "os.environ.get('JOURNAL_STREAM')\n"                             # 12: the variable
                     "os.environ.get('HOME')\n"                                       # 13: another variable
                     "handler.setFormatter(formatter)\n"                              # 14: a formatter that is set
                     "LOGGER.addHandler(handler)\n"                                   # 15: a handler that is added
                     "def other():\n"                                                 # 16
                     "    print(json.dumps({}))\n"                                    # 17: not in `main`
                     "def main():\n"                                                  # 18
                     "    print(json.dumps({}, indent=2))\n"                          # 19: a summary by hand
                     "    sys.stdout.write(json.dumps({}))\n"                         # 20: the same, by a stream
                     "    json.dump({}, sys.stdout)\n"                                # 21: the same, by `dump`
                     "    text = json.dumps({})\n"                                    # 22: kept to be written later
                     "    LOGGER.info('r %s', json.dumps({}))\n"                      # 23: text of a log record
                     "    print(f'== {x} ==')\n"                                      # 24: no JSON
                     "    journal_port.write_summary({}, indent=None)\n"              # 25: through the port
                     "class StreamJournal:\n"                                         # 26: the product's journal
                     "    def log_handler(self, flag):\n"                             # 27
                     "        return logging.StreamHandler()\n"                       # 28
                     "    def write_summary(self, payload):\n"                        # 29
                     "        print(json.dumps(payload))\n")                          # 30

    assert _journal_bypasses(tree) == [
        (2, "StreamHandler"), (3, "SysLogHandler"), (5, "dumps"), (6, "basicConfig"), (7, "basicConfig"),
        (9, "StreamHandler"), (10, "Formatter"), (11, "_JournalPriorityFormatter"), (12, "JOURNAL_STREAM"),
        (19, "json.dumps"), (20, "json.dumps"), (21, "json.dump"), (22, "json.dumps")]


def test_the_product_journal_holds_exactly_the_four_forms_that_the_scan_leaves_to_it():
    tree = ast.parse(JOURNAL_SOURCE.read_text(encoding="utf-8"))
    product = next(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == JOURNAL_OWNER)

    assert sorted(form for _, form in _journal_bypasses(ast.Module([product], []), owner=None)) == [
        "Formatter", "JOURNAL_STREAM", "StreamHandler", "_JournalPriorityFormatter"]


def test_main_asks_the_journal_port_for_its_handler_once_and_for_each_summary():
    tree = ast.parse(JOURNAL_SOURCE.read_text(encoding="utf-8"))
    main = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "main")

    asked = sorted(node.func.attr for node in ast.walk(main)
                   if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and isinstance(node.func.value, ast.Name) and node.func.value.id == "journal_port")

    assert asked == ["log_handler", "write_summary", "write_summary"]
    assert _reads_of_the_journal_port_outside_a_call_in_main(tree) == []


def test_the_scan_for_a_load_of_the_journal_port_that_binds_it_early_finds_each_one():
    tree = ast.parse("journal_port = None\n"                                 # 1: the seam is a store
                     "alias = journal_port\n"                                # 2: kept when the module loads
                     "def a(write=journal_port.write_summary): ...\n"        # 3: a default argument
                     "def b():\n"                                            # 4
                     "    journal_port.log_handler(False)\n"                 # 5: a call out of `main`
                     "def main():\n"                                         # 6
                     "    journal_port.write_summary({}, indent=None)\n"     # 7: asked when it runs
                     "    handler = journal_port.log_handler\n")             # 8: a member that is kept

    assert _reads_of_the_journal_port_outside_a_call_in_main(tree) == [2, 3, 5, 8]
