from __future__ import annotations

import random
import subprocess
from pathlib import Path
from typing import Any

import pytest

from merge_guard import batch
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
    return subprocess.run(
        ["git", "-c", "user.name=Synthetic Test", "-c", "user.email=test@example.test",
         "-c", "commit.gpgsign=false", *args],
        cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def state(repo: Path) -> tuple[Any, ...]:
    files = {path.relative_to(repo): path.read_bytes() for path in repo.rglob("*")
             if path.is_file() and ".git" not in path.relative_to(repo).parts}
    return (git(repo, "for-each-ref"), (repo / ".git/HEAD").read_bytes(),
            (repo / ".git/index").read_bytes(), files)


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


def test_combine_equals_the_merge_by_hand_and_moves_nothing(
        repo: Prepared, tmp_path: Path) -> None:
    path, base, members = repo
    chosen = [members[name] for name in ("edit", "rename", "add")]
    before = state(path)
    tree = batch.combine(path, base, chosen)
    batch.verify(path, base, chosen, tree)
    assert state(path) == before

    hand = tmp_path / "clone"
    git(path, "clone", "--quiet", str(path), str(hand))
    for item in chosen:
        git(hand, "merge", "--no-ff", "-m", "By hand", item.head)
    assert tree == git(hand, "rev-parse", "HEAD^{tree}")
    assert git(hand, "ls-tree", "-r", "--name-only", tree).split() == [
        "folder/new", "moved", "one", "three"]


def test_combine_reads_the_history_of_the_members_it_has_merged(
        repo: Prepared, tmp_path: Path) -> None:
    path, base, members = repo
    clone = tmp_path / "clone"
    git(path, "clone", "--quiet", str(path), str(clone))
    git(clone, "checkout", "--quiet", members["edit"].head)
    (clone / "one").write_text("edited again\n", encoding="utf-8")
    git(clone, "commit", "-am", "Continue the first member")
    later = pr(9, head=git(clone, "rev-parse", "HEAD"))
    tree = batch.combine(clone, base, [members["edit"], later])
    assert git(clone, "show", f"{tree}:one") == "edited again"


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
