from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from merge_guard import git_proof
from merge_guard.git_proof import is_clean_refresh, run_base_proof

Files = dict[bytes, tuple[str, bytes] | None]
FILE, TOOL, MODULE = "100644", "100755", "160000"
LINES = b"".join(b"%d\n" % number for number in range(40))

START: Files = {b"text": (FILE, LINES), b"other": (FILE, b"other\n"), b"old": (FILE, b"name\n"),
                b"gone": (FILE, b"gone\n"), b"image": (FILE, b"\0\1"), b"tool": (FILE, b"run\n"),
                b"module": (MODULE, b"1" * 40),
                b".gitmodules": (FILE, b'[submodule "m"]\n\tpath = module\n\tignore = all\n')}
CHANGE: Files = {b"text": (FILE, LINES.replace(b"20\n", b"twenty\n")), b"old": None,
                 b"new": (FILE, b"name\n"), b"gone": None, b"image": (FILE, b"\0\2"),
                 b"tool": (TOOL, b"run\n"), b"module": (MODULE, b"2" * 40),
                 b"\xff\r": (FILE, b"no text\n")}
MOVE: Files = {b"other": (FILE, b"newer\n"), b"added": (FILE, b"added\n")}


def git(repo: Path, *args: str, given: bytes = b"") -> str:
    """Git without the configuration and the GIT_* variables of the host."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "user.name=Synthetic Test", "-c", "user.email=test@example.test", *args],
        cwd=repo, check=True, capture_output=True, input=given,
        env={**env, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
    ).stdout.decode().strip()


def commit(repo: Path, *layers: Files, parents: tuple[str, ...] = ()) -> str:
    """A commit with these files. Git does not compare its tree with its parents."""
    rows = b""
    for path, file in {key: value for layer in layers for key, value in layer.items()}.items():
        if file is not None:
            mode, data = file
            kind, name = ("commit", data.decode()) if mode == MODULE else (
                "blob", git(repo, "hash-object", "-w", "--stdin", given=data))
            rows += f"{mode} {kind} {name}\t".encode() + path + b"\0"
    tree = git(repo, "mktree", "-z", "--missing", given=rows)
    return git(repo, "commit-tree", tree, "-m", "Synthetic",
               *(word for parent in parents for word in ("-p", parent)))


class History:
    """A reviewed change, and a base branch that moved on after the review."""

    def __init__(self, repo: Path) -> None:
        git(repo, "init", "-b", "main")
        self.repo = repo
        self.reviewed_base = commit(repo, START)
        self.reviewed = commit(repo, START, CHANGE, parents=(self.reviewed_base,))
        self.base = commit(repo, START, MOVE, parents=(self.reviewed_base,))

    def refresh(self, *more: Files, parents: tuple[str, ...] | None = None) -> str:
        return commit(self.repo, START, CHANGE, MOVE, *more,
                      parents=parents or (self.reviewed, self.base))

    def clean(self, head: str, **other: str) -> bool:
        return is_clean_refresh(self.repo, **{
            "reviewed_base": self.reviewed_base, "reviewed_head": self.reviewed,
            "base": self.base, "head": head, **other})


@pytest.fixture
def history(tmp_path_factory: pytest.TempPathFactory) -> History:
    return History(tmp_path_factory.mktemp("clone"))


def test_a_merge_of_the_base_branch_is_a_clean_refresh(history: History) -> None:
    assert history.clean(history.refresh())


def test_a_real_merge_is_a_clean_refresh(tmp_path: Path) -> None:
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "folder").mkdir()
    (tmp_path / "folder/text").write_bytes(LINES)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Start")
    start = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "checkout", "-b", "change")
    (tmp_path / "folder/new").write_bytes(b"new\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "Change")
    reviewed = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "checkout", "main")
    (tmp_path / "folder/text").write_bytes(LINES * 2)
    git(tmp_path, "commit", "-am", "Move the base")
    base = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "checkout", "change")
    git(tmp_path, "merge", "--no-edit", "main")
    assert is_clean_refresh(tmp_path, reviewed_base=start, reviewed_head=reviewed, base=base,
                            head=git(tmp_path, "rev-parse", "HEAD"))


def test_a_chain_of_refreshes_is_a_clean_refresh(history: History) -> None:
    head = history.reviewed
    for number in range(10):
        step: Files = {b"other": (FILE, b"%d\n" % number)}
        history.base = commit(history.repo, START, step, parents=(history.base,))
        head = commit(history.repo, START, CHANGE, step, parents=(head, history.base))
    assert history.clean(head)


@pytest.mark.parametrize("more", [
    pytest.param({b"text": (FILE, LINES.replace(b"20\n", b" twenty\n"))}, id="one-space"),
    pytest.param({b"text": (FILE, LINES.replace(b"20\n", b"twenty\r\n"))}, id="line-ending"),
    pytest.param({b"image": (FILE, b"\0\3")}, id="binary"),
    pytest.param({b"tool": (FILE, b"run\n")}, id="mode"),
    pytest.param({b"module": (MODULE, b"3" * 40)}, id="submodule"),
    pytest.param({b"gone": (FILE, b"gone\n")}, id="deleted-file-is-back"),
    pytest.param({b"old": (FILE, b"name\n")}, id="old-name-is-back"),
    pytest.param({b"extra": (FILE, b"extra\n")}, id="one-more-file"),
    pytest.param({b"other": START[b"other"]}, id="change-of-the-base-is-lost"),
    pytest.param({b"\xff\r": None, b"\xfe\r": CHANGE[b"\xff\r"]}, id="another-path-byte"),
    pytest.param({b"\xff\r": None, b"\xff\n": CHANGE[b"\xff\r"]}, id="another-line-ending-in-path"),
])
def test_a_merge_with_another_tree_needs_a_review(history: History, more: Files) -> None:
    assert not history.clean(history.refresh(more))


def test_a_base_change_in_a_reviewed_file_needs_a_review(history: History) -> None:
    # The change is far from the reviewed line, so git merges it without a conflict.
    far = {b"text": (FILE, b"first\n" + LINES)}
    base = commit(history.repo, START, MOVE, far, parents=(history.reviewed_base,))
    both = {b"text": (FILE, b"first\n" + CHANGE[b"text"][1])}
    assert not history.clean(history.refresh(both, parents=(history.reviewed, base)), base=base)


@pytest.mark.parametrize("shape", [
    "same-head", "head-is-base", "rebased", "commit-after", "commit-and-revert", "side-branch",
    "three-parents", "base-first", "refresh-second", "review-is-lost", "base-is-newer", "reviewed-base-is-gone",
    "older-review", "rewritten-base", "merged-and-reverted"])
def test_another_shape_needs_a_review(history: History, shape: str) -> None:
    repo, reviewed, base, clean = history.repo, history.reviewed, history.base, history.refresh()
    assert history.clean(clean)
    side = commit(repo, START, CHANGE, MOVE, parents=(history.reviewed_base,))
    new = commit(repo, START, MOVE)
    # The base branch merged the reviewed commit and then reverted it.
    landed = commit(repo, START, CHANGE, MOVE, parents=(base, reviewed))
    back = commit(repo, START, MOVE, parents=(landed,))
    head, other = {
        "same-head": lambda: (reviewed, {"base": history.reviewed_base}),
        "head-is-base": lambda: (clean, {"base": clean}),
        "rebased": lambda: (history.refresh(parents=(base,)), {}),
        "commit-after": lambda: (history.refresh(parents=(clean,)), {}),
        "commit-and-revert": lambda: (
            history.refresh(parents=(history.refresh({b"x": (FILE, b"x")}, parents=(clean,)),)), {}),
        "side-branch": lambda: (history.refresh(parents=(clean, side)), {}),
        "three-parents": lambda: (history.refresh(parents=(reviewed, base, history.reviewed_base)), {}),
        "base-first": lambda: (history.refresh(parents=(base, reviewed)), {}),
        "refresh-second": lambda: (history.refresh(parents=(reviewed, clean)), {}),
        "review-is-lost": lambda: (
            history.refresh(parents=(history.reviewed_base, base)), {}),
        "base-is-newer": lambda: (clean, {"base": commit(repo, START, MOVE, parents=(base,))}),
        "reviewed-base-is-gone": lambda: (
            clean, {"reviewed_base": commit(repo, START)[:39] + "0"}),
        "older-review": lambda: (clean, {"reviewed_base": commit(repo, START, parents=(base,))}),
        # The base branch got a new history with the same files.
        "rewritten-base": lambda: (history.refresh(parents=(reviewed, new)), {"base": new}),
        # The refresh puts the reverted change back.
        "merged-and-reverted": lambda: (history.refresh(parents=(reviewed, back)), {"base": back}),
    }[shape]()
    assert not history.clean(head, **other)


def test_a_review_base_outside_the_reviewed_head_needs_a_review(history: History) -> None:
    # The branch was behind at the review. The merge then drops what the base branch added,
    # and both comparisons with the base show the same reversal.
    head = commit(history.repo, START, CHANGE, parents=(history.reviewed, history.base))
    assert not history.clean(head, reviewed_base=history.base)
    # A true refresh of that branch is clean from the commit where it left the base branch.
    assert history.clean(history.refresh())


def test_a_change_that_the_base_branch_took_back_needs_a_review(history: History) -> None:
    repo, start = history.repo, history.reviewed_base
    short: Files = {b"other": (FILE, b"for a short time\n")}
    between = commit(repo, START, short, parents=(start,))
    # The branch merged that state before the review. The base branch then reverted it.
    reviewed = commit(repo, START, CHANGE, short, parents=(history.reviewed, between))
    base = commit(repo, START, parents=(between,))
    head = commit(repo, START, CHANGE, short, parents=(reviewed, base))
    for reviewed_base in (start, between):
        assert not history.clean(head, reviewed_head=reviewed, base=base,
                                 reviewed_base=reviewed_base)
    # A merge that keeps the revert is clean from the merge base.
    assert history.clean(commit(repo, START, CHANGE, parents=(reviewed, base)),
                         reviewed_head=reviewed, base=base, reviewed_base=between)
    # A replace ref of the clone does not move the merge base.
    git(repo, "replace", reviewed, commit(repo, START, CHANGE, short, parents=(history.reviewed,)))
    assert not history.clean(head, reviewed_head=reviewed, base=base, reviewed_base=start)


def test_two_merge_bases_need_a_review(history: History) -> None:
    repo, start = history.repo, history.reviewed_base
    one = commit(repo, START, MOVE, parents=(start,))
    two = commit(repo, START, MOVE, parents=(commit(repo, START, parents=(start,)),))
    # Each side merged both commits, so neither of them is the one merge base.
    reviewed = commit(repo, START, CHANGE, MOVE, parents=(one, two))
    extra: Files = {b"extra": (FILE, b"extra\n")}
    base = commit(repo, START, MOVE, extra, parents=(two, one))
    head = commit(repo, START, CHANGE, MOVE, extra, parents=(reviewed, base))
    assert set(git(repo, "merge-base", "--all", reviewed, base).split()) == {one, two}
    for reviewed_base in (one, two):
        assert not history.clean(head, reviewed_head=reviewed, base=base,
                                 reviewed_base=reviewed_base)


def test_a_review_of_no_change_carries_nothing(history: History) -> None:
    empty = commit(history.repo, START, parents=(history.reviewed_base,))
    head = commit(history.repo, START, MOVE, parents=(empty, history.base))
    assert not history.clean(head, reviewed_head=empty)


def test_the_settings_of_the_clone_do_not_count(history: History) -> None:
    for name, value in (("diff.external", "true"), ("diff.renames", "copies"),
                        ("diff.ignoreSubmodules", "all"), ("submodule.m.ignore", "all"),
                        ("color.ui", "always"), ("core.quotePath", "true"), ("core.abbrev", "4")):
        git(history.repo, "config", name, value)
    (history.repo / ".git/info/attributes").write_text("* -diff\n", encoding="utf-8")
    git(history.repo, "read-tree", history.refresh())
    git(history.repo, "checkout-index", ".gitmodules")
    assert history.clean(history.refresh())
    assert not history.clean(history.refresh({b"module": (MODULE, b"3" * 40)}))


@pytest.mark.parametrize("kind", ["replace", "graft"])
def test_a_local_history_does_not_stand_in_for_the_real_one(history: History, kind: str) -> None:
    head = history.refresh(parents=(history.base,))
    if kind == "replace":
        git(history.repo, "replace", head, history.refresh())
    else:
        (history.repo / ".git/info/grafts").write_text(
            f"{head} {history.reviewed} {history.base}\n", encoding="utf-8")
    assert git(history.repo, "rev-list", "--parents", "-1", head).split()[1:] == [
        history.reviewed, history.base]
    assert not history.clean(head)


@pytest.mark.parametrize("name", ["reviewed_base", "reviewed_head", "base", "head"])
@pytest.mark.parametrize("value", ["", "main", "--all", "A" * 40, "a" * 40, None])
def test_an_unusable_commit_needs_a_review(history: History, name: str, value: str) -> None:
    head = history.refresh()
    assert not history.clean(**{"head": head, name: value})


@pytest.mark.parametrize(("run_base", "answer"), [
    ("recorded", "proven"), ("between", "proven"), ("merge", "proven"), ("tip", "proven"),
    ("older", "refused"), ("newer", "refused"), ("side", "refused"), ("inside", "refused"),
    ("a" * 40, "refused"), ("main", "refused"), (None, "refused")])
def test_run_base_proof(history: History, run_base: str, answer: str) -> None:
    repo, commits = history.repo, {}
    for name in ("older", "recorded", "between"):
        commits[name] = commit(repo, START, parents=tuple(commits.values())[-1:])
    # A commit of a merged branch. The base branch was never at this commit.
    commits["inside"] = commit(repo, START, MOVE, parents=(commits["recorded"],))
    commits["merge"] = commit(repo, START, parents=(commits["between"], commits["inside"]))
    for name in ("tip", "newer"):
        commits[name] = commit(repo, START, parents=tuple(commits.values())[-1:])
    git(repo, "update-ref", "refs/heads/main", commits["tip"])
    commits["side"] = commit(repo, MOVE, parents=(commits["recorded"],))
    facts = {"recorded_base": commits["recorded"], "main_tip": commits["tip"],
             "run_base": commits.get(run_base, run_base)}
    assert run_base_proof(repo, **facts) == answer
    # A replace ref of the clone does not move the first-parent line.
    git(repo, "replace", commits["merge"],
        commit(repo, START, parents=(commits["inside"], commits["between"])))
    assert run_base_proof(repo, **facts) == answer
    for name in ("recorded_base", "main_tip"):
        assert run_base_proof(repo, **{**facts, name: "main"}) == "unknown"
    assert run_base_proof(repo, **{**facts, "main_tip": "b" * 40}) == "unknown"


def test_the_run_base_contains_the_recorded_base_and_so_does_the_tip(history: History) -> None:
    repo, start = history.repo, history.reviewed_base
    side = commit(repo, START, CHANGE, parents=(start,))
    before = commit(repo, START, MOVE, parents=(start,))
    merge = commit(repo, START, MOVE, CHANGE, parents=(before, side))

    def proof(recorded_base: str, run_base: str, main_tip: str) -> str:
        return run_base_proof(repo, recorded_base=recorded_base, run_base=run_base,
                              main_tip=main_tip)

    assert proof(side, merge, merge) == proof(side, side, merge) == "proven"
    # On the first-parent line of the tip, and older than the recorded base.
    assert proof(side, before, merge) == "refused"
    # The recorded base itself, which the tip does not contain.
    assert proof(side, side, before) == "refused"


def test_a_shallow_clone_proves_nothing(history: History, tmp_path: Path) -> None:
    repo = history.repo
    # The clone gets every commit that is named here, and not the parent of the review base.
    history.reviewed_base = commit(repo, START, parents=(commit(repo, MOVE),))
    history.reviewed = commit(repo, START, CHANGE, parents=(history.reviewed_base,))
    history.base = commit(repo, START, MOVE, parents=(history.reviewed_base,))
    head = history.refresh()
    git(repo, "update-ref", "refs/heads/main", head)
    git(tmp_path, "clone", "--depth=3", repo.as_uri(), "shallow")
    facts = {"recorded_base": history.reviewed_base, "run_base": history.base,
             "main_tip": history.base}
    assert history.clean(head) and run_base_proof(repo, **facts) == "proven"
    history.repo = tmp_path / "shallow"
    assert not history.clean(head)
    assert run_base_proof(history.repo, **facts) == "unknown"


def test_a_partial_clone_fetches_nothing(history: History, tmp_path: Path) -> None:
    repo, head = history.repo, history.refresh()
    git(repo, "update-ref", "refs/heads/main", head)
    git(repo, "config", "uploadpack.allowFilter", "true")
    git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    git(tmp_path, "clone", "--no-checkout", "--filter=tree:0", repo.as_uri(), "partial")
    partial = tmp_path / "partial"
    later = commit(repo, START, parents=(history.base,))  # The clone does not have this one.
    facts = {"recorded_base": history.reviewed_base, "run_base": history.base,
             "main_tip": later}
    assert history.clean(head) and run_base_proof(repo, **facts) == "proven"
    objects = sorted((partial / ".git/objects").rglob("*"))
    history.repo = partial
    assert not history.clean(head)
    assert run_base_proof(partial, **facts) == "unknown"
    assert sorted((partial / ".git/objects").rglob("*")) == objects


def test_git_that_is_missing_or_hangs_proves_nothing(
        history: History, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = history.refresh()
    facts = {"recorded_base": history.reviewed_base, "run_base": history.base,
             "main_tip": history.base}
    assert history.clean(head) and run_base_proof(history.repo, **facts) == "proven"
    monkeypatch.setattr(git_proof, "GIT_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert not history.clean(head) and run_base_proof(history.repo, **facts) == "unknown"
    (tmp_path / "git").write_text("#!/bin/sh\nexec /bin/sleep 3\n", encoding="utf-8")
    (tmp_path / "git").chmod(0o755)
    assert not history.clean(head) and run_base_proof(history.repo, **facts) == "unknown"


def test_a_failure_of_any_git_call_proves_nothing(
        history: History, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The failing call still prints its answer: the exit code must count."""
    head = history.refresh()
    facts = {"recorded_base": history.reviewed_base, "run_base": history.base,
             "main_tip": history.base}
    real, count, step = shutil.which("git"), tmp_path / "count", tmp_path / "step"
    (tmp_path / "git").write_text(
        f'#!/bin/sh\necho >> "{count}"\n"{real}" "$@" || exit\n'
        f'[ "$(wc -l < "{count}")" -ne "$(cat "{step}")" ]\n', encoding="utf-8")
    (tmp_path / "git").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    for proves in (lambda: history.clean(head),
                   lambda: run_base_proof(history.repo, **facts) == "proven"):
        step.write_text("0", encoding="utf-8")
        count.write_text("", encoding="utf-8")
        assert proves()
        calls = len(count.read_text(encoding="utf-8"))
        assert calls > 3
        for number in range(1, calls + 1):
            step.write_text(str(number), encoding="utf-8")
            count.write_text("", encoding="utf-8")
            assert not proves(), number


def test_variables_of_the_caller_do_not_name_the_repository(
        history: History, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head = history.refresh()
    monkeypatch.setenv("GIT_DIR", str(tmp_path))
    assert history.clean(head)
