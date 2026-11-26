"""The executor modules stand on the standard library and this package alone.

Each listed module loads in an isolated interpreter and imports only the
standard library and ``merge_guard``, so no module needs a name that this
package does not hold. The names that the modules share live in
``merge_guard.executor.contracts``, with the values that callers depend on.

A module under test loads inside its test, so a module that does not load fails
its own test and does not stop the collection of this file.

Where a module uses a behaviour that its host supplies, it holds a seam: a
module-level name that the host sets. An unset seam refuses with one code and
names itself, except the deploy reads and the private review, whose unset
answer is that no deploy is in flight and that there is no private review.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "merge_guard.executor"
# The modules that load without a host. A module joins this tuple when it does.
BOUNDARY_MODULES = ("contracts", "ci", "automerge_queue", "review_followups", "clean_refresh",
                    "merge_open_prs", "train")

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


def test_fail_raises_a_bare_refusal_and_fail_with_one_with_context():
    contracts = _load("contracts")
    with pytest.raises(contracts.GateError) as bare:
        contracts.fail("SOME_CODE")
    assert (bare.value.code, bare.value.context) == ("SOME_CODE", {})
    with pytest.raises(contracts.GateError) as detailed:
        contracts.fail_with("SOME_CODE", step="probe", park=True)
    assert (detailed.value.code, detailed.value.context) == ("SOME_CODE", {"step": "probe", "park": True})


class HostRefusalWithContext(HostRefusal):
    """A host refusal that also carries a context."""

    def __init__(self, code, context):
        super().__init__(code)
        self.context = context


class NoRefusalWithContext(Exception):
    """An exception with a context attribute but no code: no refusal."""

    def __init__(self):
        super().__init__("no refusal")
        self.context = {"step": "probe"}


@pytest.mark.parametrize(("make", "expected"), [
    (lambda contracts: contracts.GateError("PRODUCT_CODE", {"step": "probe"}), {"step": "probe"}),
    (lambda contracts: contracts.GateError("PRODUCT_CODE"), {}),
    (lambda contracts: HostRefusalWithContext("HOST_CODE", {"park": True}), {"park": True}),
    (lambda contracts: HostRefusalWithContext("HOST_CODE", ["not", "a", "dict"]), {}),
    (lambda contracts: HostRefusal("HOST_CODE"), {}),
    (lambda contracts: NoRefusalWithContext(), {}),
    (lambda contracts: ValueError("no code"), {}),
])
def test_the_context_of_any_refusal_is_read_by_duck_typing(make, expected):
    contracts = _load("contracts")
    error = make(contracts)
    context = contracts.refusal_context(error)
    assert context == expected
    context["added"] = True
    assert "added" not in (getattr(error, "context", None) or {}), "the reader returned the original"


# -- host seams -------------------------------------------------------------------
# A host configures a seam by setting a name on the module, so a process that has
# loaded a host, or a test harness, holds configured modules. The unset answers
# are therefore read in a fresh isolated interpreter, where nothing has set them.

SHA_A, SHA_B = "a" * 40, "b" * 40

# Runs in an isolated interpreter. It evaluates each expression and prints its
# value, or the code and context of the refusal that it raised, as JSON.
UNSET = """
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])
from merge_guard.executor import contracts, merge_open_prs as mop, train

tmp = Path("unused-checkout")
repository = mop.Repository("core-repo", tmp, "forgejo", "acme/core-repo")
pull = mop.Pull(number=7, title="change", head_ref="task/change", head_sha="a" * 40,
                base_ref="main", labels=(), is_draft=False)
completed = subprocess.CompletedProcess(["forge"], 0, stdout="", stderr="HTTP/1.1 200 OK")
answers = {}
for key, source in json.loads(sys.argv[2]).items():
    try:
        answers[key] = {"value": eval(source)}
    except contracts.GateError as exc:
        answers[key] = {"code": exc.code, "context": exc.context}
print(json.dumps(answers))
"""

# (id, module, seam, an expression that reaches the seam). An expression through
# a caller shows that the caller looks the seam up when it runs.
REFUSING_SEAMS = [
    ("load_catalog_document", "merge_open_prs", "load_catalog_document",
     'mop.load_catalog_document(tmp / "catalog")'),
    ("load_repositories", "merge_open_prs", "load_catalog_document",
     'mop.load_repositories(tmp / "catalog")'),
    ("main", "merge_open_prs", "load_catalog_document", 'mop.main(["--dry-run"])'),
    ("_diff_paths", "merge_open_prs", "_diff_paths",
     'mop._diff_paths(str(tmp), "b" * 40, "a" * 40, merge_base=True)'),
    ("changed_paths", "merge_open_prs", "_diff_paths", "mop.changed_paths(pull, str(tmp))"),
    ("_head_adds_nothing", "merge_open_prs", "_diff_paths",
     'mop._head_adds_nothing(repository, {"head_sha": "a" * 40, "base_sha": "b" * 40})'),
    ("merge_pr", "merge_open_prs", "merge_pr",
     ('mop.merge_pr(lambda argv, cwd: completed, tmp, "acme/core-repo", 7, "a" * 40, '
      'login="executor")')),
    ("merge_open_prs._http_status", "merge_open_prs", "_http_status", "mop._http_status(completed)"),
    ("forge_for", "merge_open_prs", "forge_for", "mop.forge_for(repository)"),
    ("operations_factory", "merge_open_prs", "operations_factory", "mop._operations()"),
    # The seam of the optional review facet: a member of the operations object, no module name.
    ("_require_review", "merge_open_prs", "review", "mop._require_review(SimpleNamespace())"),
    ("ForgejoForge", "merge_open_prs", "FORGEJO_LOGIN", "mop.ForgejoForge(repository)"),
    ("train._http_status", "train", "_http_status", "train._http_status(completed)"),
    ("train._response_is_2xx", "train", "_response_is_2xx", "train._response_is_2xx(completed)"),
]

# (id, expression, its unset value). No deploy is in flight, there is no private
# review, nobody is trusted, and the trace does nothing. The train reads its mode
# and its review reuse from the record: without a batch policy it keeps the serial
# queue, and without a reuse policy no approval survives a refresh.
UNSET_ANSWERS = [
    ("probe_deploy_lock", "mop.probe_deploy_lock()", ["absent", ""]),
    ("DEPLOY_MARKER_PATH", "mop.DEPLOY_MARKER_PATH", None),
    ("_deploy_in_progress", "mop._deploy_in_progress()", None),
    ("_deploy_source_applied", "mop._deploy_source_applied()", False),
    ("private_reopen_review",
     ('{key: value for key, value in mop.private_reopen_review(["core-repo", "7", "a" * 40, '
      '"b" * 40]).items() if key != "detail"}'),
     {"ok": False, "code": "REVIEW_REOPEN_UNAVAILABLE"}),
    ("logins", "[mop.FORGEJO_LOGIN, mop.FORGEJO_OPERATOR_LOGIN]", [None, None]),
    ("CATALOG_ERRORS", "[error.__name__ for error in mop.CATALOG_ERRORS]",
     ["RuntimeError", "OSError"]),
    ("_lock_phase", 'train._lock_phase("train-base")', None),
    ("merge_train_mode", "train.merge_train_mode(SimpleNamespace())", ""),
    ("review_reuse_enabled", "train.review_reuse_enabled(SimpleNamespace())", False),
]


@pytest.fixture(scope="module")
def unset():
    """What each expression answers in an interpreter where no host set a seam."""
    sources = {key: source for key, _module, _seam, source in REFUSING_SEAMS}
    sources.update({key: source for key, source, _value in UNSET_ANSWERS})
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", UNSET, str(ROOT), json.dumps(sources)],
        capture_output=True, text=True, check=False, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize(("key", "seam"),
                         [(key, seam) for key, _module, seam, _source in REFUSING_SEAMS],
                         ids=[key for key, _module, _seam, _source in REFUSING_SEAMS])
def test_an_unset_seam_refuses_with_one_code_and_names_itself(unset, key, seam):
    assert unset[key] == {"code": "EXECUTOR_PORT_UNCONFIGURED", "context": {"seam": seam}}


@pytest.mark.parametrize(("key", "value"),
                         [(key, value) for key, _source, value in UNSET_ANSWERS],
                         ids=[key for key, _source, _value in UNSET_ANSWERS])
def test_an_unset_read_gives_its_absent_answer(unset, key, value):
    assert unset[key] == {"value": value}


def test_a_record_without_a_batch_policy_admits_no_train():
    """A record without a batch policy admits no train, and the refusal is the train's own.

    The refusal is no absent answer, so it is no row of `UNSET_ANSWERS`. The
    interpreter is isolated, so no host or harness has set the reader of the mode.
    """
    sources = {"_train_mode_of": "train._train_mode_of(SimpleNamespace())"}
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", UNSET, str(ROOT), json.dumps(sources)],
        capture_output=True, text=True, check=False, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    answer = json.loads(done.stdout)["_train_mode_of"]
    assert answer.get("code") == "TRAIN_POLICY_DISABLED", answer


def _refusing_seams_in_source(module: str) -> set[str]:
    path = ROOT / "merge_guard" / "executor" / f"{module}.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {node.args[0].value for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "port_unconfigured"
            and node.args and isinstance(node.args[0], ast.Constant)}


@pytest.mark.parametrize("module", ["merge_open_prs", "train"])
def test_every_refusing_seam_in_a_module_has_a_refusal_test(module):
    tested = {seam for _key, owner, seam, _source in REFUSING_SEAMS if owner == module}
    assert _refusing_seams_in_source(module) == tested


def _repository(mop, tmp_path):
    return mop.Repository("core-repo", tmp_path, "forgejo", "acme/core-repo")


def _pull(mop):
    return mop.Pull(number=7, title="change", head_ref="task/change", head_sha=SHA_A,
                    base_ref="main", labels=(), is_draft=False)


def test_a_set_diff_seam_is_looked_up_when_it_runs(monkeypatch, tmp_path):
    mop = _load("merge_open_prs")
    seen = []

    def diff(checkout, before, after, *, merge_base=False):
        seen.append((checkout, before, after, merge_base))
        return set()

    monkeypatch.setattr(mop, "_diff_paths", diff)
    assert mop._head_adds_nothing(_repository(mop, tmp_path),
                                  {"head_sha": SHA_A, "base_sha": SHA_B}) is True
    assert seen == [(str(tmp_path), SHA_B, SHA_A, True)]

    def broken(checkout, before, after, *, merge_base=False):
        raise mop.DiffError("git diff failed")

    monkeypatch.setattr(mop, "_diff_paths", broken)
    assert mop._head_adds_nothing(_repository(mop, tmp_path),
                                  {"head_sha": SHA_A, "base_sha": SHA_B}) is False
    with pytest.raises(RuntimeError, match="cannot diff against its base"):
        mop.changed_paths(_pull(mop), str(tmp_path))


def test_only_a_catalog_error_is_reported(monkeypatch, capsys):
    mop = _load("merge_open_prs")

    class CatalogSyntaxError(Exception):
        """The error type of a host's catalog loader."""

    def load(path):
        raise CatalogSyntaxError("the catalog is not valid")

    monkeypatch.setattr(mop, "load_catalog_document", load)
    monkeypatch.setattr(mop, "CATALOG_ERRORS", (RuntimeError, OSError))
    with pytest.raises(CatalogSyntaxError):
        mop.main(["--dry-run"])
    monkeypatch.setattr(mop, "CATALOG_ERRORS", (RuntimeError, OSError, CatalogSyntaxError))
    assert mop.main(["--dry-run"]) == 2
    assert "FATAL: the catalog is not valid" in capsys.readouterr().err


def test_a_set_deploy_marker_path_is_read_when_the_pass_asks(monkeypatch, tmp_path):
    mop = _load("merge_open_prs")
    marker = tmp_path / "marker.json"
    claimed = datetime.fromtimestamp(time.time() - 60, tz=UTC).isoformat()
    marker.write_text(json.dumps({"schema": "deploy-marker.v1", "state": "running",
                                  "claimed_at": claimed}), encoding="utf-8")
    monkeypatch.setattr(mop, "DEPLOY_MARKER_PATH", marker)
    assert mop._deploy_in_progress() == {
        "reason": "DEPLOY_IN_PROGRESS", "deploy": {"claimed_at": claimed, "state": "running"}}
    assert mop._deploy_source_applied() is False
    marker.write_text(json.dumps({"schema": "deploy-marker.v1", "state": "running",
                                  "claimed_at": claimed, "applied_at": claimed}),
                      encoding="utf-8")
    assert mop._deploy_in_progress() is None
    assert mop._deploy_source_applied() is True


# -- trust ------------------------------------------------------------------------


@pytest.mark.parametrize(("actor", "login", "fold_case", "matches"), [
    ("operator", "operator", False, True),
    ("Operator", "operator", False, False),
    ("Operator", "operator", True, True),
    ("", None, False, False),
    ("", "", False, False),
    ("", "", True, False),
    (None, None, False, False),
    (None, "operator", False, False),
    ("operator", None, True, False),
    ("operator", "", True, False),
])
def test_an_unset_login_matches_no_account(actor, login, fold_case, matches):
    assert _load("merge_open_prs")._is_login(actor, login, fold_case=fold_case) is matches


def _high_label_by(actor):
    return {"labels": {"1": ["queue/high"]},
            "queue_label_events": {"1": {"queue/high": {"actor": actor, "added": True}}}}


@pytest.mark.parametrize("operator", [None, ""])
@pytest.mark.parametrize("actor", ["", "operator"])
def test_a_high_label_is_untrusted_while_the_operator_login_is_unset(monkeypatch, operator, actor):
    mop = _load("merge_open_prs")
    monkeypatch.setattr(mop, "FORGEJO_OPERATOR_LOGIN", operator)
    ranks, unverified, untrusted = mop.queue_priorities(_high_label_by(actor), [1])
    assert (ranks, unverified, untrusted) == ({1: mop.PRIORITY_NORMAL}, [], [1])


def test_a_high_label_counts_when_the_set_operator_login_added_it(monkeypatch):
    mop = _load("merge_open_prs")
    monkeypatch.setattr(mop, "FORGEJO_OPERATOR_LOGIN", "operator")
    assert mop.queue_priorities(_high_label_by("Operator"), [1]) == ({1: mop.PRIORITY_HIGH}, [], [])
    assert mop.queue_priorities(_high_label_by("someone"), [1]) == ({1: mop.PRIORITY_NORMAL}, [], [1])


def test_a_forge_client_reads_the_login_when_it_is_built(monkeypatch, tmp_path):
    mop = _load("merge_open_prs")
    monkeypatch.setattr(mop, "FORGEJO_LOGIN", "executor")
    assert mop.ForgejoForge(_repository(mop, tmp_path)).LOGIN == "executor"
