"""The executor modules stand on the standard library and this package alone.

Each listed module loads in an isolated interpreter and imports only the
standard library and ``merge_guard``, so no module needs a name that this
package does not hold. The names that the modules share live in
``merge_guard.executor.contracts``, with the values that callers depend on.

A module under test loads inside its test, so a module that does not load fails
its own test and does not stop the collection of this file.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "merge_guard.executor"
# The modules that load without a host. A module joins this tuple when it does.
BOUNDARY_MODULES = ("contracts", "ci", "automerge_queue", "review_followups", "clean_refresh")

GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

# Runs in an isolated interpreter: no PYTHON* variable, no working directory and
# no script directory on the import path. The product root is added by argument.
LOAD = """
import importlib
import sys

sys.path.insert(0, sys.argv[1])
before = set(sys.modules)
importlib.import_module("merge_guard.executor." + sys.argv[2])
loaded = {name.partition(".")[0] for name in set(sys.modules) - before}
print(*sorted(loaded - set(sys.stdlib_module_names) - {"merge_guard"}))
"""


def _load(name: str):
    return importlib.import_module(f"{PACKAGE}.{name}")


def _imports(module: str) -> list[tuple[int, str]]:
    """Every module that an executor module imports, as a dotted name, with its line."""
    path = ROOT / "merge_guard" / "executor" / f"{module}.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            name = "." * node.level + (node.module or "")
            found.append((node.lineno, importlib.util.resolve_name(name, PACKAGE)
                          if node.level else name))
    return sorted(found)


def _is_package_module(dotted: str) -> bool:
    target = ROOT.joinpath(*dotted.split("."))
    return target.with_suffix(".py").is_file() or (target / "__init__.py").is_file()


@pytest.mark.parametrize("module", BOUNDARY_MODULES)
def test_a_module_loads_in_an_isolated_interpreter(module):
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", LOAD, str(ROOT), module],
        capture_output=True, text=True, check=False, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == [], "loaded a top-level module that is neither standard nor ours"


@pytest.mark.parametrize("module", BOUNDARY_MODULES)
def test_a_module_imports_only_the_standard_library_and_this_package(module):
    stray = []
    for lineno, name in _imports(module):
        if name.partition(".")[0] == "merge_guard":
            if not _is_package_module(name):
                stray.append(f"{module}.py:{lineno} imports {name}, which is not in this package")
        elif name.partition(".")[0] not in sys.stdlib_module_names:
            stray.append(f"{module}.py:{lineno} imports {name}, which is not standard library")
    assert not stray, "\n".join(stray)


def test_contracts_imports_the_standard_library_alone():
    """Every executor module may import it, so it must import none of them."""
    assert [name for _, name in _imports("contracts")
            if name.partition(".")[0] not in sys.stdlib_module_names] == []


@pytest.mark.parametrize(("name", "value"), [
    ("MAIN_BRANCH", "main"),
    ("PAGE_SIZE", 50),
    ("TRAIN_BUILD", "train-build"),
    ("TRAIN_MEMBER_MERGE", "train-member-merge"),
    ("TRAIN_CLOSE", "train-close"),
    ("TRAIN_V1_POLICY", "train-v1"),
    ("TRAIN_V2_POLICY", "train-v2"),
    ("HOLD_LABEL", "gate/hold"),
    ("QUEUE_HIGH_LABEL", "queue/high"),
    ("QUEUE_NORMAL_LABEL", "queue/normal"),
    ("QUEUE_LOW_LABEL", "queue/low"),
    ("TRAIN_LABEL", "gate/merge-train"),
    ("QUEUE_BACKPRESSURE_THRESHOLD", 15),
    ("QUEUE_DONE", "queue=done reason=- owner=- pos=-"),
    ("QUEUE_HELD", "queue=held reason=deploy_in_progress owner=operator pos=-"),
    ("CLAIM_ERROR_CODES", frozenset({
        "PR_CLAIM_MISSING", "PR_CLAIM_MALFORMED", "PR_CLAIM_OUTDATED_HEAD", "PR_CLAIM_OVERSIZED",
    })),
])
def test_a_shared_name_keeps_the_value_that_callers_depend_on(name, value):
    assert getattr(_load("contracts"), name) == value


@pytest.mark.parametrize(("value", "valid"), [
    ("a" * 40, True),
    ("A" * 40, True),
    ("0123456789abcdefABCDEF" + "0" * 18, True),
    ("f" * 64, True),
    ("a" * 39, False),
    ("a" * 65, False),
    ("g" * 40, False),
    ("a" * 40 + "\n", False),
    ("", False),
])
def test_a_commit_id_is_forty_to_sixty_four_hex_digits(value, valid):
    pattern = _load("contracts").SHA_RE
    assert (pattern.match(value) is not None) is valid
    assert (pattern.fullmatch(value) is not None) is valid


GOOD_CLAIM = {"ok": True, "claim_error": None, "claim_sha": "a" * 64}


@pytest.mark.parametrize(("evidence", "succeeded"), [
    (GOOD_CLAIM, True),
    ({**GOOD_CLAIM, "ok": False}, False),
    ({**GOOD_CLAIM, "ok": 1}, False),
    ({"ok": True, "claim_sha": "a" * 64}, False),
    ({**GOOD_CLAIM, "claim_error": "PR_CLAIM_MISSING"}, False),
    ({**GOOD_CLAIM, "claim_sha": "A" * 64}, False),
    ({**GOOD_CLAIM, "claim_sha": "a" * 63}, False),
    ({**GOOD_CLAIM, "claim_sha": None}, False),
    ({}, False),
])
def test_claim_validation_needs_an_explicit_current_record(evidence, succeeded):
    assert _load("contracts").claim_validation_succeeded(evidence) is succeeded


@pytest.mark.parametrize(("native", "expected"), [
    ({"merge_base": "a" * 40}, "a" * 40),
    ({"merge_base": "B" * 40}, "b" * 40),
    ({"merge_base": "c" * 64}, "c" * 64),
    ({"merge_base": "d" * 39}, None),
    ({"merge_base": "not a commit id"}, None),
    ({"merge_base": 12}, None),
    ({"merge_base": None}, None),
    ({}, None),
])
def test_the_recorded_base_is_the_lower_case_merge_base_or_none(native, expected):
    assert _load("contracts").recorded_base(native) == expected


def test_a_refusal_carries_its_code_and_its_context():
    contracts = _load("contracts")
    bare = contracts.GateError("SOME_CODE")
    assert (bare.code, bare.context) == ("SOME_CODE", {})
    detailed = contracts.GateError("SOME_CODE", {"step": "probe", "park": True})
    assert detailed.context == {"step": "probe", "park": True}
    assert isinstance(detailed, Exception)


class HostRefusal(Exception):
    """A refusal class that a host owns: it carries a code and is no product subclass."""

    def __init__(self, code):
        super().__init__("host refusal")
        self.code = code


@pytest.mark.parametrize(("make", "expected"), [
    (lambda contracts: contracts.GateError("PRODUCT_CODE"), "PRODUCT_CODE"),
    (lambda contracts: HostRefusal("HOST_CODE"), "HOST_CODE"),
    (lambda contracts: HostRefusal(7), None),
    (lambda contracts: ValueError("no code"), None),
])
def test_the_code_of_any_refusal_is_read_by_duck_typing(make, expected):
    contracts = _load("contracts")
    assert contracts.refusal_code(make(contracts)) == expected


def test_a_host_record_with_the_pull_request_fields_is_a_pull_request():
    pull_request = _load("contracts").PullRequest

    @dataclass(frozen=True)
    class HostPull:
        index: int
        state: str
        base: str
        base_commit: str
        head: str
        repository: str
        title: str | None = None

        @property
        def is_draft(self) -> bool:
            return False

    assert isinstance(HostPull(1, "open", "main", "a" * 40, "task/x", "owner/repo"), pull_request)
    assert not isinstance(SimpleNamespace(index=1, state="open"), pull_request)


def test_the_clean_refresh_ceiling_is_one_public_name():
    assert _load("clean_refresh").CLEAN_REFRESH_MAX_MERGES == 8


def _clean_refresh_host(runner):
    """A clean-refresh host whose git calls all go to *runner*."""
    mixin = _load("clean_refresh").CleanRefreshMixin

    class Host(mixin):
        def _runner(self, argv, cwd):
            return runner(argv, cwd)

    return Host()


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, check=True, env=GIT_ENV,
    )
    return done.stdout.strip()


def _real_git(argv, cwd):
    """Run a git call of the executor with the git on PATH, after checking its program."""
    assert argv[0] == _load("contracts").GIT_PATH
    return subprocess.run(["git", *argv[1:]], cwd=cwd, capture_output=True, text=True,
                          check=False, env=GIT_ENV)


def _refreshed_lane(tmp_path: Path, *, tamper: str | None = None):
    """A lane that was reviewed, a base that moved on another file, then a refresh merge.

    With *tamper*, the refresh commit also rewrites the lane's file to that text.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "lane.txt").write_text("base\n", encoding="utf-8")
    (repo / "other.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "branch", "-M", "main")
    reviewed_base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "lane")
    (repo / "lane.txt").write_text("lane\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-a", "-m", "lane")
    reviewed_head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    (repo / "other.txt").write_text("main\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-a", "-m", "main moves")
    base_sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "lane")
    if tamper is None:
        _git(repo, "merge", "-q", "--no-ff", "-m", "refresh", "main")
    else:
        _git(repo, "merge", "-q", "--no-ff", "--no-commit", "main")
        (repo / "lane.txt").write_text(tamper, encoding="utf-8")
        _git(repo, "commit", "-q", "-a", "-m", "refresh")
    return SimpleNamespace(cwd=repo), {
        "reviewed_head": reviewed_head,
        "reviewed_base": reviewed_base,
        "head_sha": _git(repo, "rev-parse", "HEAD"),
        "base_sha": base_sha,
    }


def test_a_clean_refresh_is_recognised_through_the_shared_names(tmp_path):
    context, shas = _refreshed_lane(tmp_path)
    host = _clean_refresh_host(_real_git)
    assert host._clean_refresh_preserves_review(context, **shas) is True


def test_a_refresh_whose_tree_was_edited_is_not_clean(tmp_path):
    context, shas = _refreshed_lane(tmp_path, tamper="tampered\n")
    host = _clean_refresh_host(_real_git)
    assert host._clean_refresh_preserves_review(context, **shas) is False


# Four well-formed commit ids. The runner of these tests fails on its first call, so
# the ids need not name a commit.
WELL_FORMED_IDS = {"reviewed_head": "a" * 40, "reviewed_base": "b" * 40,
                   "head_sha": "c" * 40, "base_sha": "d" * 40}


@pytest.mark.parametrize("make", [
    lambda contracts: contracts.GateError("RUNNER_REFUSED"),
    lambda contracts: HostRefusal("HOST_CODE"),
], ids=["product-class", "host-class"])
def test_a_refusal_from_the_runner_answers_false(tmp_path, make):
    """A refusal answers False whichever class carries it: the product's or a host's."""
    contracts = _load("contracts")
    seen = []

    def refuse(argv, cwd):
        seen.append(argv)
        raise make(contracts)

    host = _clean_refresh_host(refuse)
    assert host._clean_refresh_preserves_review(
        SimpleNamespace(cwd=tmp_path), **WELL_FORMED_IDS) is False
    assert [argv[0] for argv in seen] == [contracts.GIT_PATH]


@pytest.mark.parametrize("error", [
    OSError("git is unavailable"),
    ValueError("the output was malformed"),
], ids=["os-error", "value-error"])
def test_an_os_error_or_a_value_error_from_the_runner_answers_false(tmp_path, error):
    def broken(argv, cwd):
        raise error

    host = _clean_refresh_host(broken)
    assert host._clean_refresh_preserves_review(
        SimpleNamespace(cwd=tmp_path), **WELL_FORMED_IDS) is False


@pytest.mark.parametrize("make", [
    lambda contracts: RuntimeError("the runner broke"),
    lambda contracts: HostRefusal(7),
], ids=["no-code-attribute", "non-string-code"])
def test_an_error_that_is_no_refusal_propagates_from_the_runner(tmp_path, make):
    """Only a refusal, an OSError or a ValueError degrades to False; a defect must surface."""
    error = make(_load("contracts"))

    def broken(argv, cwd):
        raise error

    host = _clean_refresh_host(broken)
    with pytest.raises(type(error)) as caught:
        host._clean_refresh_preserves_review(SimpleNamespace(cwd=tmp_path), **WELL_FORMED_IDS)
    assert caught.value is error


def test_a_malformed_commit_id_answers_false_before_any_git_call(tmp_path):
    def forbidden(argv, cwd):
        raise AssertionError(f"git was called: {argv}")

    host = _clean_refresh_host(forbidden)
    shas = {"reviewed_head": "a" * 40, "reviewed_base": "b" * 40,
            "head_sha": "not a commit id", "base_sha": "d" * 40}
    assert host._clean_refresh_preserves_review(SimpleNamespace(cwd=tmp_path), **shas) is False


def test_a_lock_descriptor_is_sound_only_for_a_private_regular_file(tmp_path):
    validate = _load("automerge_queue")._validate_lock_fd
    euid = os.geteuid()
    for mode, sound in ((0o600, True), (0o640, False), (0o400, False)):
        path = tmp_path / f"lock-{mode:o}"
        path.touch()
        path.chmod(mode)
        fd = os.open(path, os.O_RDONLY)
        try:
            assert validate(fd, euid) is sound, oct(mode)
        finally:
            os.close(fd)
    directory = os.open(tmp_path, os.O_RDONLY)
    try:
        assert validate(directory, euid) is False
    finally:
        os.close(directory)
    assert validate(-1, euid) is False
