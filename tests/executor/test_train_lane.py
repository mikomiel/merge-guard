"""The train lane: what the merge train asks of the host that it is mixed into.

`ports.TrainLane` names the three members that no port owns: the host's read of one member, its
rule for the profile of a merge run, and the constructor of its refusals. Each of the four
operations of the train refuses with `EXECUTOR_PORT_UNCONFIGURED` and the seam `train_lane` on a
host that is not a lane, before it reads anything. On a lane each runs as it ran before the check
existed. A refusal that the train makes leaves an operation as the host's own class, and inside
the train a refusal of any class is caught by its code.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest
from merge_open_prs_fixtures import QUEUE_STORE_TYPE, FakeGateApplication
from test_merge_train_gate import ALIAS, REPOSITORY, TrainWorld, _three_members
from train_host import TrainHost

from merge_guard.executor import contracts, merge_open_prs, train
from merge_guard.executor.ports import TrainLane

MEMBERS = frozenset({"inspect_pr_by_index", "_require_merge_profile", "train_refusal"})
OPERATIONS = ("train_build", "train_member_merge", "train_close", "inspect_train_by_index")


class HostRefusal(Exception):
    """A refusal class of a host's own, which is no `contracts.GateError`."""

    def __init__(self, code: str, context: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.context = dict(context or {})


class _Unread:
    """A host that is no lane: any member that the train reads fails the test."""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"the train read {name} of a host that is no lane")


class _Bare(train.TrainOperationsMixin, _Unread):
    """The mixin alone, on a host that offers nothing."""


def _members(protocol: type) -> set[str]:
    """The methods that *protocol* declares, read from its own namespace."""
    return {name for name, value in vars(protocol).items()
            if callable(value) and not name.startswith("__")}


def _lane_stub(without: str | None = None) -> object:
    methods = {name: lambda self, *arguments, **keywords: None for name in MEMBERS - {without}}
    return type("LaneStub", (), methods)()


def _context() -> SimpleNamespace:
    policy = SimpleNamespace(name="core-repo", forge="forgejo", forge_repository="acme/core-repo",
                             merge_batch_policy=contracts.TRAIN_V1_POLICY)
    return SimpleNamespace(cwd=Path("unused-checkout"), branch="main", policy=policy)


# -- the protocol ------------------------------------------------------------------


def test_the_lane_declares_exactly_these_members():
    assert _members(TrainLane) == MEMBERS
    assert set(TrainLane.__annotations__) == set()


def test_an_object_with_every_member_is_a_lane():
    assert isinstance(_lane_stub(), TrainLane)


@pytest.mark.parametrize("name", sorted(MEMBERS))
def test_an_object_without_a_member_is_no_lane(name):
    assert not isinstance(_lane_stub(without=name), TrainLane)


def test_the_mixin_alone_is_no_lane_and_the_test_host_is_one():
    assert not isinstance(_Bare(), TrainLane)
    assert isinstance(TrainHost(), TrainLane)


def test_the_lane_takes_its_arguments_as_the_train_passes_them():
    """The train passes the context, the pull request and the evidence by position, the rest by keyword."""
    for name, keywords in (("inspect_pr_by_index", {"review_base"}),
                           ("_require_merge_profile", {"train_pr"}),
                           ("train_refusal", set())):
        parameters = list(inspect.signature(getattr(TrainLane, name)).parameters.values())[1:]
        assert {p.name for p in parameters if p.kind is p.KEYWORD_ONLY} == keywords, name
        assert all(p.kind in {p.POSITIONAL_ONLY, p.KEYWORD_ONLY} for p in parameters), name


# -- a host that is no lane ------------------------------------------------------------


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_train_operation_refuses_on_a_host_that_is_no_lane(operation):
    """The refusal comes before the train reads the request, the context or the host."""
    with pytest.raises(contracts.GateError) as refused:
        getattr(_Bare(), operation)(SimpleNamespace(), {})

    assert (refused.value.code, refused.value.context) == (
        contracts.EXECUTOR_PORT_UNCONFIGURED, {"seam": "train_lane"})


@pytest.mark.parametrize("missing", sorted(MEMBERS))
def test_a_host_that_lacks_one_member_of_the_lane_is_refused(missing):
    members = {name: (lambda self, *arguments, **keywords: None) for name in MEMBERS - {missing}}
    host = type("Partial", (train.TrainOperationsMixin, _Unread), members)()

    with pytest.raises(contracts.GateError) as refused:
        host.train_build(_context(), {})

    assert refused.value.context == {"seam": "train_lane"}


def test_every_operation_of_the_train_checks_its_lane():
    """The four operations are the public methods of the mixin, and each is a lane operation."""
    public = {name for name, value in vars(train.TrainOperationsMixin).items()
              if callable(value) and not name.startswith("_")}
    assert public == set(OPERATIONS)
    assert all(getattr(train.TrainOperationsMixin, name).__wrapped__ for name in OPERATIONS)


# -- the refusals of a lane ---------------------------------------------------------------


class _RefusingHost(TrainHost):
    """The test host with a refusal class of its own."""

    @staticmethod
    def train_refusal(code: str, context: dict[str, object], /) -> Exception:
        return HostRefusal(code, context)


def test_a_refusal_of_the_train_leaves_an_operation_as_the_host_class():
    """`_train_request` has no host to ask, so its `USAGE` is translated where it leaves."""
    with pytest.raises(HostRefusal) as refused:
        _RefusingHost().train_build(_context(), {"expected_base": "not a commit"})

    assert (refused.value.code, refused.value.context) == ("USAGE", {})
    assert type(refused.value.__cause__) is contracts.GateError


def test_a_refusal_with_context_keeps_its_context_in_the_host_class(tmp_path, monkeypatch):
    world = TrainWorld(tmp_path, monkeypatch)
    first = world.member(11, "shared.txt", "".join(f"s{n}\n" for n in range(1, 12)) + "ONE\n")
    second = world.member(12, "shared.txt", "".join(f"s{n}\n" for n in range(1, 12)) + "TWO\n")
    world.advance_main()
    host = _RefusingHost(runner=world.gate._runner)
    monkeypatch.setattr(host, "_automerge_ci_status", world._ci)

    with pytest.raises(HostRefusal) as refused:
        host.train_build(host.managed_checkout_context(ALIAS), {
            "expected_base": world.forge.main(),
            "members": [{"pr": 11, "head": first}, {"pr": 12, "head": second}]})

    assert refused.value.code == "TRAIN_TOO_SHORT"
    assert refused.value.context == {"dropped": [{"pr": 12, "reason": "PR_REFRESH_CONFLICT"}]}


def test_a_refusal_of_the_host_leaves_an_operation_unchanged():
    raised = HostRefusal("FETCH_FAILED", {"detail": "kept"})

    class _FetchRefused(_RefusingHost):
        def _fetch_main(self, cwd, code):
            raise raised

    with pytest.raises(HostRefusal) as refused:
        _FetchRefused().inspect_train_by_index(_context(), 7)

    assert refused.value is raised


class HostGateRefusal(contracts.GateError):
    """A refusal class of a host's own that is a subclass of `contracts.GateError`."""


def test_a_refusal_of_the_host_in_a_subclass_of_the_product_class_leaves_unchanged():
    raised = HostGateRefusal("FETCH_FAILED", {"detail": "kept"})

    class _FetchRefused(_RefusingHost):
        def _fetch_main(self, cwd, code):
            raise raised

    with pytest.raises(HostGateRefusal) as refused:
        _FetchRefused().inspect_train_by_index(_context(), 7)

    assert refused.value is raised


def test_a_merge_whose_profile_the_host_refuses_refuses_and_writes_nothing(tmp_path, monkeypatch):
    """`train_member_merge` asks the host's rule for the profile of the run, and lands nothing on its refusal."""
    world = TrainWorld(tmp_path, monkeypatch)
    members = _three_members(world)
    built = world.build(members)
    world.green(built)
    main = world.forge.main()
    raised = HostRefusal("PR_CI_NOT_GREEN", {"accepted_profile": "narrow"})
    asked = []

    def refuse(context, evidence, /, *, train_pr):
        asked.append((evidence.get("head_sha"), train_pr))
        raise raised

    monkeypatch.setattr(world.gate, "_require_merge_profile", refuse)

    with pytest.raises(HostRefusal) as refused:
        world.merge(built, *members[0])

    assert refused.value is raised
    assert asked == [(built["members"][0]["candidate"], int(built["train_pr"]))]
    assert world.forge.merges == []
    assert world.forge.main() == main


def test_a_method_of_the_mixin_called_directly_raises_the_product_class():
    """Only the four operations translate. The cause is read from the host's class by its code."""
    with pytest.raises(contracts.GateError) as refused:
        _RefusingHost()._train_reconcile_refusal(HostRefusal("COMMAND_TIMEOUT"))

    assert (refused.value.code, refused.value.context) == (
        "TRAIN_BUILD_FAILED", {"park": True, "step": "reconcile_failed", "cause": "COMMAND_TIMEOUT"})


# -- where the train catches a refusal -------------------------------------------------------


def test_a_member_whose_read_the_host_refuses_is_dropped_with_that_code():
    class _Drafted(_RefusingHost):
        def inspect_pr_by_index(self, context, pr, /, *, review_base=None):
            raise HostRefusal("PR_DRAFT")

    assert _Drafted()._train_member_refusal(_context(), 11, "a" * 40) == "PR_DRAFT"


def test_a_prefix_whose_ci_read_the_host_refuses_reads_as_unavailable():
    class _Unreadable(_RefusingHost):
        def list_open_pulls(self, policy, cwd):
            return []

        def _train_prefix_pull(self, context, owner, base, chain, position, pulls):
            raise HostRefusal("PR_LIST_FAILED")

    owner = SimpleNamespace(head="train/0123456789ab-11", index=900)
    chain = [{"pr": 11, "head": "a" * 40, "candidate": "b" * 40},
             {"pr": 12, "head": "c" * 40, "candidate": "d" * 40}]

    prefixes = _Unreadable()._train_prefixes(_context(), owner, "e" * 40, chain)

    assert [(row["ci_state"], row["blocking_reason"]) for row in prefixes] == [
        ("unavailable", "PR_LIST_FAILED")] * 2


def test_an_owner_lookup_that_the_host_refuses_parks_the_build():
    class _Forge:
        def list_pulls_by_head(self, *arguments):
            raise HostRefusal("COMMAND_TIMEOUT")

    class _LookupRefused(_RefusingHost):
        def _backend_for(self, policy):
            return _Forge()

    with pytest.raises(contracts.GateError) as refused:
        _LookupRefused()._train_owner_pulls(_context(), ["train/0123456789ab-11"])

    assert (refused.value.code, refused.value.context) == (
        "TRAIN_BUILD_FAILED", {"step": "owner_lookup_unavailable", "park": True})


def test_an_error_that_is_no_refusal_still_leaves_the_train():
    class _Broken(_RefusingHost):
        def inspect_pr_by_index(self, context, pr, /, *, review_base=None):
            raise KeyError("a defect, not a refusal")

    with pytest.raises(KeyError):
        _Broken()._train_member_refusal(_context(), 11, "a" * 40)


def test_the_train_names_the_product_class_only_where_it_translates_a_refusal():
    """Every other handler reads a refusal by its code, so it catches a host's class too."""
    tree = ast.parse(Path(train.__file__).read_text(encoding="utf-8"))
    named = []
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(function):
            caught = node.type if isinstance(node, ast.ExceptHandler) else None
            tested = (node.args[1] if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                      and node.func.id == "isinstance" and len(node.args) == 2 else None)
            for expression in (caught, tested):
                if expression is not None and any(
                        isinstance(name, ast.Name) and name.id == "GateError"
                        for name in ast.walk(expression)):
                    named.append(function.name)

    # `_lane_operation` and the function `run` within it, which translates a refusal.
    assert sorted(set(named)) == ["_lane_operation", "run"]


# -- the operations on a lane run as they ran before ------------------------------------


def _operation_results(base: Path, monkeypatch, call) -> list[object]:
    """Build a train, merge its first member, read it and close it, each through *call*."""
    base.mkdir()
    world = TrainWorld(base, monkeypatch)
    context = world.gate.managed_checkout_context(ALIAS)
    members = _three_members(world)
    results: list[object] = []

    def run(name: str, *arguments: object) -> None:
        try:
            results.append(call(name)(world.gate, context, *arguments))
        except contracts.GateError as exc:
            results.append((exc.code, exc.context))

    run("train_build", {"expected_base": world.forge.main(),
                        "members": [{"pr": pr, "head": head} for pr, head in members[:1]]})
    run("train_build", {"expected_base": world.forge.main(),
                        "members": [{"pr": pr, "head": head} for pr, head in members]})
    built = results[-1]
    assert isinstance(built, dict) and built["code"] == "TRAIN_BUILT"
    world.green(built)
    train_pr = int(built["train_pr"])
    run("inspect_train_by_index", train_pr)
    run("train_member_merge", {"train_pr": train_pr, "member_pr": members[0][0],
                               "member_head": members[0][1]})
    run("train_member_merge", {"train_pr": train_pr, "member_pr": members[2][0],
                               "member_head": members[2][1]})
    run("train_close", {"train_pr": train_pr, "reason": "TRAIN_ORPHANED"})
    run("inspect_train_by_index", train_pr)
    return results


def test_each_operation_on_a_lane_answers_as_the_operation_without_the_check(tmp_path, monkeypatch):
    """Two worlds from the same commits: one through the operations, one through their bodies alone.

    The bodies are the operations as they were before the lane check, so a lane is refused
    nothing that it was not refused before, and every answer, a refusal included, is the same.
    """
    on_lane = _operation_results(tmp_path / "lane", monkeypatch,
                                 lambda name: getattr(train.TrainOperationsMixin, name))
    before = _operation_results(tmp_path / "before", monkeypatch,
                                lambda name: getattr(train.TrainOperationsMixin, name).__wrapped__)

    assert on_lane == before
    # A refusal without context, a build, a read, a merge, a refusal with context, a close, a read.
    assert [row[0] if isinstance(row, tuple) else row.get("code", row.get("pr_state"))
            for row in on_lane] == ["USAGE", "TRAIN_BUILT", "open", "TRAIN_MEMBER_MERGED",
                                    "TRAIN_BASE_MOVED", "TRAIN_CLOSED", "closed"]
    assert not any(isinstance(row, tuple) and row[0] == contracts.EXECUTOR_PORT_UNCONFIGURED
                   for row in on_lane)


class _RequiredOnly:
    """The operations of the executor without the review facet and without `rerun_lost`.

    The train operations run on the lane of *world*. Every other required one is the fake's.
    """

    def __init__(self, world: TrainWorld, application: object) -> None:
        self._world, self._application = world, application

    def __getattr__(self, name: str) -> object:
        if name in {"review", "retry_review_followups", "rerun_lost"}:
            raise AttributeError(name)
        return getattr(self._application, name)

    def train_inspect(self, repository: str, train_pr: int) -> dict[str, object]:
        context = self._world.gate.managed_checkout_context(ALIAS)
        return {"ok": True, **self._world.gate.inspect_train_by_index(context, train_pr)}

    def _execute(self, operation: str, **request: object) -> dict[str, object]:
        try:
            return self._world.execute(operation, **request)
        except contracts.GateError as exc:
            return {"ok": False, "code": exc.code}

    def train_member_merge(self, repository: str, train_pr: int, member_pr: int,
                           head: str) -> dict[str, object]:
        return self._execute(contracts.TRAIN_MEMBER_MERGE, train_pr=train_pr,
                             member_pr=member_pr, member_head=head)

    def train_close(self, repository: str, train_pr: int, reason: str) -> dict[str, object]:
        return self._execute(contracts.TRAIN_CLOSE, train_pr=train_pr, reason=reason)


def test_the_executor_merges_a_train_through_a_lane_without_the_optional_hooks(tmp_path, monkeypatch):
    """No deploy guard, no review facet and no `rerun_lost`: a green train lands and closes."""
    world = TrainWorld(tmp_path, monkeypatch)
    members = _three_members(world)
    built = world.build(members)
    world.green(built)
    directory = tmp_path / "queue"
    directory.mkdir(mode=0o700)
    store = QUEUE_STORE_TYPE(directory / "automerge.json", repositories=(REPOSITORY,))
    with store.locked() as state:
        state["repositories"][REPOSITORY] = {"active": {
            "pr": members[0][0], "head": members[0][1], "base": built["base_sha"],
            "run": [None, None], "wait_since": 1000.0, "started": False,
            "train": {"pr": built["train_pr"], "branch": built["train_branch"],
                      "base": built["base_sha"], "started": 1000.0,
                      "members": built["members"], "prefixes": built["prefixes"]},
        }, "parked": {}}
        store.save(state)
    application = FakeGateApplication({REPOSITORY: [pr for pr, _head in members]})
    operations = _RequiredOnly(world, application)
    assert merge_open_prs.deploy_guard is None
    assert not any(hasattr(operations, name) for name in ("review", "retry_review_followups",
                                                          "rerun_lost"))
    repository = merge_open_prs.Repository(REPOSITORY, world.checkout, "forgejo", REPOSITORY,
                                           merge_batch_policy="train-v1")

    summary = merge_open_prs.run_automerge_pass([repository], operations, queue_store=store,
                                                now=lambda: 1000.0)[0]

    assert world.forge.merges == members
    assert [(row["pr"], row["outcome"], row["ci_basis"]) for row in summary["results"]] == [
        (pr, "merged", "train") for pr, _head in members]
    assert (summary["train"]["outcome"], summary["train"].get("close_failed")) == ("merged", None)
    assert world.forge.pulls[int(built["train_pr"])]["state"] == "closed"
    assert contracts.EXECUTOR_PORT_UNCONFIGURED not in repr(summary)
