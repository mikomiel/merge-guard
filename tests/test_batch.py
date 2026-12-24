from __future__ import annotations

import os
import random
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from merge_guard import batch, git_proof
from merge_guard.batch import Candidate
from merge_guard.policy import Unusable


def pr(number: int, *paths: str, **fields: Any) -> Candidate:
    values = {"head": f"{number:040x}", "paths": paths or (f"file-{number}",),
              "sensitive": False, **fields}
    return Candidate(number=number, **values)


@pytest.mark.parametrize(("candidates", "members", "left_out"), [
    pytest.param([], [], {}, id="nothing-open"),
    pytest.param([pr(9), pr(10), pr(2)], [2, 9, 10], {}, id="oldest-first"),
    pytest.param([pr(4), pr(3), pr(2), pr(1)], [1, 2, 3], {4: "batch_full"}, id="full"),
    pytest.param([pr(1), pr(2, reason="unresolved_threads"), pr(3)], [1, 3],
                 {2: "unresolved_threads"}, id="not-ready-keeps-the-code-of-the-gate"),
    pytest.param([pr(1, "a", "b"), pr(2, "b", "c"), pr(3, "c")], [1, 3],
                 {2: "batch_path_shared"}, id="shared-path"),
    pytest.param([pr(1, "new", "old"), pr(2, "old"), pr(3)], [1, 3],
                 {2: "batch_path_shared"}, id="old-name-of-a-rename"),
    pytest.param([pr(1, "a/b/c"), pr(2, "a"), pr(3)], [1, 3],
                 {2: "batch_path_shared"}, id="parent-folder-second"),
    pytest.param([pr(1, "a"), pr(2, "a/b/c"), pr(3)], [1, 3],
                 {2: "batch_path_shared"}, id="parent-folder-first"),
    pytest.param([pr(1, "a/b"), pr(2, "a/c"), pr(3, "a-b")], [1, 2, 3], {},
                 id="files-in-one-folder-are-not-shared"),
    pytest.param([pr(1), pr(2, sensitive=True), pr(3)], [1, 3],
                 {2: "batch_sensitive"}, id="sensitive"),
    pytest.param([pr(1), pr(2, paths=None), pr(3)], [1, 3],
                 {2: "batch_paths_unknown"}, id="unknown-paths"),
    pytest.param([pr(1, head="a" * 40), pr(2, head="a" * 40), pr(3), pr(4)], [3, 4],
                 {1: "batch_head_shared", 2: "batch_head_shared"}, id="one-head-twice"),
    pytest.param([pr(1, head="a" * 40), pr(2, head="a" * 40, reason="draft"), pr(3), pr(4)],
                 [3, 4], {1: "batch_head_shared", 2: "draft"},
                 id="one-head-twice-and-one-is-not-ready"),
    pytest.param([pr(1, paths=None, sensitive=True, reason="draft"),
                  pr(2, paths=None, sensitive=True, head="a" * 40),
                  pr(3, sensitive=True, head="a" * 40), pr(4, paths=None, sensitive=True),
                  pr(5), pr(6), pr(7), pr(8, "file-5"), pr(9, "z"), pr(10, "z")], [5, 6, 7],
                 {1: "draft", 2: "batch_head_shared", 3: "batch_head_shared",
                  4: "batch_paths_unknown", 8: "batch_path_shared", 9: "batch_full",
                  10: "batch_full"}, id="first-of-several-reasons"),
    pytest.param([pr(1), pr(2, sensitive=True)], [],
                 {1: "batch_alone", 2: "batch_sensitive"}, id="alone"),
])
def test_plan(candidates: list[Candidate], members: list[int],
              left_out: dict[int, str]) -> None:
    result = batch.plan(candidates, 3)
    assert [item.number for item in result.members] == members
    assert result.left_out == left_out


@pytest.mark.parametrize("size", [1, 0, -2, True, 2.0, "3", None])
def test_plan_refuses_a_bad_maximum_size(size: Any) -> None:
    with pytest.raises(Unusable, match="^batch_size_invalid$"):
        batch.plan([pr(1), pr(2)], size)


@pytest.mark.parametrize("bad", [
    pr(0), pr(1, head="abc"), pr(1, head=None), pr(1, sensitive=None), pr(1, reason=""),
    pr(1, paths=()), pr(1, paths=["a"]), pr(1, paths="a"), pr(1, paths=(None,)),
    pr(1, "/a"), pr(1, "a/"), pr(1, "a//b"), pr(1, "a/../b"), pr(1, "./a"),
    Candidate(True, "1" * 40, ("a",), False), pr(2, "other", head="b" * 40), {"number": 1},
], ids=repr)
def test_plan_refuses_a_malformed_candidate(bad: Any) -> None:
    with pytest.raises(Unusable, match="^batch_candidate_invalid$"):
        batch.plan([pr(2), pr(3), bad], 5)


def test_plan_holds_its_rules_for_any_input_order() -> None:
    rng = random.Random(102)
    names = ["a", "a/b", "a/b/c", "d", "d/e", "f", "g/h", "g/i"]
    batches = 0
    for _ in range(300):
        found = [pr(number, *rng.sample(names, rng.randint(1, 2)),
                    head=f"{rng.randint(1, 12):040x}",
                    sensitive=rng.random() < 0.2,
                    reason="draft" if rng.random() < 0.2 else None)
                 for number in range(1, rng.randint(2, 9))]
        size = rng.randint(2, 4)
        result = batch.plan(found, size)
        assert batch.plan(rng.sample(found, len(found)), size) == result
        numbers = [item.number for item in result.members]
        assert numbers == sorted(numbers) and len(numbers) in {0, *range(2, size + 1)}
        assert sorted([*numbers, *result.left_out]) == [item.number for item in found]
        assert not any(item.sensitive or item.reason for item in result.members)
        paths = [path for item in result.members for path in item.paths or ()
                 if not any(other != path and path.startswith(other + "/")
                            for other in item.paths or ())]
        assert not any(one == two or one.startswith(two + "/")
                       for i, one in enumerate(paths) for j, two in enumerate(paths) if i != j)
        batches += bool(numbers)
    assert batches > 50


def git(repo: Path, *args: str) -> str:
    """Git without the configuration and the GIT_* variables of the host."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "user.name=Synthetic Test", "-c", "user.email=test@example.test", *args],
        cwd=repo, check=True, capture_output=True, text=True,
        env={**env, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}).stdout.strip()


def state(repo: Path) -> dict[Path, bytes]:
    """Every file, so also the refs, the index and the objects."""
    return {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()}


Prepared = tuple[Path, str, dict[str, Candidate]]


@pytest.fixture
def repo(tmp_path_factory: Any) -> Prepared:
    """A base that moved on after its branches were cut, and four pull requests."""
    root = tmp_path_factory.mktemp("repo")
    git(root, "init", "-b", "main")
    for name in ("one", "two", "three"):
        (root / name).write_text(f"{name}\n" * 5, encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "Start")
    start = git(root, "rev-parse", "HEAD")
    members = {}
    for number, name in enumerate(("edit", "rename", "add", "conflict"), 1):
        git(root, "checkout", "-b", name, start)
        if name == "rename":
            git(root, "mv", "two", "moved")
        else:
            target = root / {"edit": "one", "add": "folder/new", "conflict": "one"}[name]
            target.parent.mkdir(exist_ok=True)
            target.write_text(f"{name}\n", encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-m", name)
        members[name] = pr(number, head=git(root, "rev-parse", "HEAD"))
    git(root, "checkout", "main")
    (root / "three").write_text("newer base\n", encoding="utf-8")
    git(root, "commit", "-am", "Move the base")
    # Local work that a checkout or an index write would lose.
    (root / "one").write_text("staged\n", encoding="utf-8")
    git(root, "add", "one")
    (root / "two").write_text("not staged\n", encoding="utf-8")
    return root, git(root, "rev-parse", "HEAD"), members


def by_hand(path: Path, base: str, members: list[Candidate]) -> str:
    """The tree of real merges in a checkout. It leaves its objects in the clone."""
    git(path, "checkout", "--quiet", "--force", "--detach", base)
    for item in members:
        git(path, "merge", "--no-ff", "-m", "By hand", item.head)
    return git(path, "rev-parse", "HEAD^{tree}")


def test_combine_equals_the_merge_by_hand_and_writes_nothing(repo: Prepared) -> None:
    path, base, members = repo
    chosen = [members[name] for name in ("edit", "rename", "add")]
    before = state(path)
    tree = batch.combine(path, base, chosen)
    batch.verify(path, base, chosen, tree)
    assert state(path) == before

    assert tree == by_hand(path, base, chosen)
    assert git(path, "ls-tree", "-r", "--name-only", tree).split() == [
        "folder/new", "moved", "one", "three"]


def test_combine_reads_the_history_of_the_members_it_has_merged(repo: Prepared) -> None:
    path, base, members = repo
    git(path, "checkout", "--quiet", "--force", members["edit"].head)
    git(path, "checkout", f"{base}~", "--", "one")
    (path / "more").write_text("more\n", encoding="utf-8")
    git(path, "add", "more")
    git(path, "commit", "-m", "Take back the edit of the first member")
    later = pr(9, head=git(path, "rev-parse", "HEAD"))
    # The later member changes only `more`, seen from the base.
    tree = batch.combine(path, base, [members["edit"], members["add"], later])
    assert git(path, "show", f"{base}:one") == git(path, "show", f"{later.head}:one")
    assert tree == by_hand(path, base, [members["edit"], members["add"], later])


def test_combine_names_the_pull_request_that_conflicts(repo: Prepared) -> None:
    path, base, members = repo
    before = state(path)
    with pytest.raises(Unusable, match="^batch_conflict: pull request #4$"):
        batch.combine(path, base, [members[name] for name in ("edit", "add", "conflict")])
    assert state(path) == before


def test_verify_refuses_another_tree(repo: Prepared) -> None:
    path, base, members = repo
    chosen = [members["edit"], members["add"]]
    other: Any = batch.combine(path, base, [*chosen, members["rename"]])
    for tree in (other, "", None):
        with pytest.raises(Unusable, match="^batch_tree_mismatch$"):
            batch.verify(path, base, chosen, tree)


def test_combine_refuses_what_git_cannot_merge(repo: Prepared, tmp_path: Path) -> None:
    path, base, members = repo
    head = members["edit"].head
    unrelated = git(path, "commit-tree", f"{base}^{{tree}}", "-m", "No common commit")
    for clone, start, tip in ((path, base, "f" * 40), (path, "f" * 40, head),
                              (path, base, unrelated), (tmp_path, base, head),
                              (tmp_path / "missing", base, head)):
        with pytest.raises(Unusable, match="^batch_git_failed$"):
            batch.combine(clone, start, [pr(1, head=tip)])


def test_combine_refuses_a_shallow_clone_that_hides_the_merge_base(tmp_path: Path) -> None:
    """In this history a partial depth makes git take `old` as the merge base."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-b", "main")

    def commit(name: str, content: str) -> str:
        (origin / name).write_text(content, encoding="utf-8")
        git(origin, "add", name)
        git(origin, "commit", "-m", name)
        return git(origin, "rev-parse", "HEAD")

    old = commit("f", "old\n")
    git(origin, "checkout", "-b", "side")
    commit("side", "side\n")
    git(origin, "checkout", "main")
    base = commit("f", "new\n")
    git(origin, "checkout", "-b", "later")
    later = pr(2, head=commit("later", "later\n"))
    git(origin, "checkout", "-b", "revert", base)
    commit("f", "old\n")
    for number in range(4):
        commit("log", f"{number}\n")
    git(origin, "merge", "--no-ff", "-m", "Merge the side branch", "side")
    members = [pr(1, head=git(origin, "rev-parse", "HEAD")), later]
    assert batch.combine(origin, base, members) == by_hand(origin, base, members)
    assert git(origin, "show", "HEAD:f") == "old"

    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", "--no-single-branch", "--depth", "3",
        origin.as_uri(), str(clone))
    assert git(clone, "merge-base", base, members[0].head) == old
    with pytest.raises(Unusable, match="^batch_clone_shallow$"):
        batch.combine(clone, base, members)


@pytest.mark.parametrize("where", ["working tree", "info", "configuration", "home"])
def test_local_merge_settings_do_not_hide_a_conflict(
        repo: Prepared, where: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, base, members = repo
    if where == "working tree":
        (path / ".gitattributes").write_text("one merge=union\n", encoding="utf-8")
    elif where == "info":
        (path / ".git/info").mkdir(exist_ok=True)
        (path / ".git/info/attributes").write_text("one merge=union\n", encoding="utf-8")
    elif where == "configuration":
        git(path, "config", "merge.default", "union")
    else:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        (tmp_path / ".gitconfig").write_text("[merge]\n\tdefault = union\n", encoding="utf-8")
    with pytest.raises(Unusable, match="^batch_conflict: pull request #4$"):
        batch.combine(path, base, [members["edit"], members["conflict"]])


def test_committed_attributes_count_whatever_is_checked_out(repo: Prepared) -> None:
    path, _, members = repo
    (path / ".gitattributes").write_text("one merge=union\n", encoding="utf-8")
    git(path, "checkout", "--quiet", "--force", "main")
    git(path, "add", ".gitattributes")
    git(path, "commit", "-m", "Merge one by lines")
    base = git(path, "rev-parse", "HEAD")
    chosen = [members["edit"], members["conflict"]]
    git(path, "checkout", "--quiet", members["add"].head)
    tree = batch.combine(path, base, chosen)
    assert tree == by_hand(path, base, chosen)


@pytest.mark.parametrize("kind", ["replace", "graft"])
def test_another_commit_does_not_stand_in_for_an_exact_head(repo: Prepared, kind: str) -> None:
    path, base, members = repo
    chosen = [members["edit"], members["add"]]
    tree = batch.combine(path, base, chosen)
    if kind == "replace":
        git(path, "replace", members["add"].head, members["rename"].head)
    else:
        (path / ".git/info").mkdir(exist_ok=True)
        (path / ".git/info/grafts").write_text(f"{members['add'].head}\n", encoding="utf-8")
    assert batch.combine(path, base, chosen) == tree


def test_variables_of_the_caller_do_not_name_the_repository(
        repo: Prepared, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, base, members = repo
    monkeypatch.setenv("GIT_DIR", str(path / ".git"))
    before = state(path)
    with pytest.raises(Unusable, match="^batch_git_failed$"):
        batch.combine(tmp_path, base, [members["edit"]])
    assert state(path) == before


def test_combine_needs_no_identity_from_the_host(
        repo: Prepared, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, base, members = repo
    # Git guesses an identity on some hosts. This one makes it refuse to guess.
    (tmp_path / "git").write_text(
        f'#!/bin/sh\nexec "{shutil.which("git")}" -c user.useConfigOnly=true "$@"\n',
        encoding="utf-8")
    (tmp_path / "git").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    batch.verify(path, base, [members["edit"]], batch.combine(path, base, [members["edit"]]))


def test_combine_refuses_when_git_is_missing_or_hangs(
        repo: Prepared, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, base, members = repo
    monkeypatch.setattr(git_proof, "GIT_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(Unusable, match="^batch_git_failed$") as missing:
        batch.combine(path, base, [members["edit"]])
    assert isinstance(missing.value.__cause__, FileNotFoundError)
    (tmp_path / "git").write_text("#!/bin/sh\nexec /bin/sleep 3\n", encoding="utf-8")
    (tmp_path / "git").chmod(0o755)
    with pytest.raises(Unusable, match="^batch_git_failed$") as hangs:
        batch.combine(path, base, [members["edit"]])
    assert isinstance(hangs.value.__cause__, subprocess.TimeoutExpired)


@pytest.mark.parametrize(("base", "members"), [
    ("main", [pr(1)]), ("a" * 40, []), ("a" * 40, [pr(1, head="--help")]),
])
def test_combine_refuses_malformed_input(tmp_path: Path, base: str,
                                         members: list[Candidate]) -> None:
    with pytest.raises(Unusable, match="^batch_candidate_invalid$"):
        batch.combine(tmp_path, base, members)


def test_split_keeps_the_order_and_every_member() -> None:
    members = [pr(number) for number in range(1, 6)]
    first, second = batch.split(members)
    assert [*first, *second] == members and len(first) == 3
    assert batch.split(members[:2]) == ((members[0],), (members[1],))
    with pytest.raises(Unusable, match="^batch_size_invalid$"):
        batch.split(members[:1])
