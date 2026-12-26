"""The shared release actions refuse a release that the evidence does not support.

The scripts run against real local repositories and an in-memory GitHub. A real tag,
PyPI and release exist only when a release runs, so none of this proves them.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = ROOT / "actions"
OWN = ROOT / ".github" / "workflows" / "release.yml"
EXAMPLE = ROOT / "examples" / "release.yml"
SHA = "a" * 40


def _yaml(path: Path) -> dict:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def _module(action: str):
    name = action.replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, ACTIONS / action / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = _module("release-verify")
finalize = _module("release-finalize")


# -- structure ---------------------------------------------------------------


@pytest.mark.parametrize(
    "path", [*sorted(ACTIONS.glob("*/action.yml")), OWN, EXAMPLE], ids=lambda path: path.parent.name)
def test_every_step_is_pinned_and_no_script_expands_an_expression(path):
    document = _yaml(path)
    assert "secrets." not in path.read_text(encoding="utf-8"), "the workflow token is enough"
    jobs = document.get("jobs", {"action": document.get("runs")})
    for step in (step for job in jobs.values() for step in job["steps"]):
        assert "continue-on-error" not in step
        assert "${{" not in step.get("run", "")
        uses = step.get("uses", "$/")
        assert uses.startswith("$/") or re.fullmatch(r"[^@]+@[0-9a-f]{40}", uses), uses
        if uses.startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False


def test_only_a_version_tag_starts_a_release_and_finalize_waits_for_verify():
    document = _yaml(OWN)
    # PyYAML reads the key `on` as True.
    assert document[True] == {"push": {"tags": ["v*.*.*"]}, "workflow_dispatch": None}
    assert document["permissions"] == {}
    assert document["concurrency"]["cancel-in-progress"] is False
    jobs = document["jobs"]
    assert {name: (job.get("needs"), job["permissions"]) for name, job in jobs.items()} == {
        "verify": (None, {"contents": "read"}),
        "finalize": ("verify", {"contents": "write"}),
    }


def test_the_example_uses_each_action_and_publishes_only_after_what_can_fail():
    own, example = _yaml(OWN), _yaml(EXAMPLE)
    for key in (True, "permissions", "concurrency"):
        assert example[key] == own[key]
    jobs = example["jobs"]
    used = [step["uses"].partition("@")[0] for job in jobs.values() for step in job["steps"]]
    assert {f"mikomiel/merge-guard/actions/{path.name}" for path in ACTIONS.iterdir()} <= set(used)
    assert {name: job.get("needs") for name, job in jobs.items()} == {
        "verify": None,
        "python": "verify",
        "go": "verify",
        "image": "verify",
        "pypi": ["python", "go", "image"],
        "finalize": ["verify", "python", "go", "image", "pypi"],
    }
    # An output that a job does not declare expands to nothing. Follow it to the action.
    text = EXAMPLE.read_text(encoding="utf-8")
    read = set(re.findall(r"needs\.(\w+)\.outputs\.(\w+)", text))
    assert read == {("verify", "version")}
    assert jobs["verify"]["outputs"] == {"version": "${{ steps.verify.outputs.version }}"}
    assert [step["id"] for step in jobs["verify"]["steps"]] == ["verify"]
    assert "version" in _yaml(ACTIONS / "release-verify" / "action.yml")["outputs"]
    # PyPI trusts this job, so it runs no script and holds no other grant.
    assert jobs["pypi"]["permissions"] == {"id-token": "write"}
    assert jobs["pypi"]["environment"] == "pypi"
    assert not any("run" in step for step in jobs["pypi"]["steps"])


def test_a_release_starts_as_a_draft_with_its_tag():
    config = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
    assert config["packages"]["."]["draft"] is True
    assert config["packages"]["."]["force-tag-creation"] is True


# -- release-verify ----------------------------------------------------------


class Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.git("init", "--quiet", "--initial-branch=main")

    def git(self, *args: str) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        return subprocess.run(
            ["git", *identity, *args], cwd=self.path, capture_output=True, text=True, check=True
        ).stdout.strip()

    def commit(self, manifest: str | None, pyproject: str | None) -> str:
        """Commit both version files on the current branch. None leaves a file out."""
        for name, text in {
            ".release-please-manifest.json": manifest and json.dumps({".": manifest}),
            "pyproject.toml": pyproject,
        }.items():
            (self.path / name).unlink(missing_ok=True)
            if text is not None:
                (self.path / name).write_text(text, encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "--message", "release")
        return self.git("rev-parse", "HEAD")

    def release(self, version: str) -> str:
        sha = self.commit(version, f'[project]\nversion = "{version}"\n')
        self.git("tag", f"v{version}")
        self.git("update-ref", verify.MAIN, "HEAD")
        return sha


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.chdir(tmp_path)
    return Repo(tmp_path)


@pytest.mark.parametrize(
    ("manifest", "pyproject", "accepted"),
    [
        ("1.0.0", '[project]\nversion = "1.0.0"\n', True),
        ("1.0.0", None, True),
        ("1.0.0", "[tool.ruff]\n", True),  # it only configures tools
        ("1.0.0", '[project]\nversion = "1.0.1"\n', False),
        ("1.0.0", "[project]\n", False),
        ("1.0.1", '[project]\nversion = "1.0.0"\n', False),
        (None, '[project]\nversion = "1.0.0"\n', False),
    ],
)
def test_the_version_files_of_the_tagged_commit_decide(repo, manifest, pyproject, accepted):
    sha = repo.commit(manifest, pyproject)
    repo.git("tag", "v1.0.0")
    repo.git("update-ref", verify.MAIN, "HEAD")
    if accepted:
        assert verify.verify("refs/tags/v1.0.0", sha)["version"] == "1.0.0"
    else:
        with pytest.raises(verify.Refused, match="version_mismatch"):
            verify.verify("refs/tags/v1.0.0", sha)


def test_an_annotated_tag_is_refused(repo):
    sha = repo.release("1.0.0")
    repo.git("tag", "--force", "--annotate", "--message", "x", "v1.0.0")
    with pytest.raises(verify.Refused, match="tag_annotated"):
        verify.verify("refs/tags/v1.0.0", sha)


def test_a_tag_outside_main_is_refused(repo):
    main = repo.release("1.0.0")
    side = repo.release("1.1.0")
    repo.git("update-ref", verify.MAIN, main)
    with pytest.raises(verify.Refused, match="tag_not_on_main"):
        verify.verify("refs/tags/v1.1.0", side)


def test_a_moved_tag_and_a_checkout_without_main_are_refused(repo):
    first = repo.commit("1.0.0", None)
    repo.release("1.0.0")
    with pytest.raises(verify.Refused, match="commit_mismatch"):
        verify.verify("refs/tags/v1.0.0", first)
    repo.git("update-ref", "-d", verify.MAIN)
    with pytest.raises(verify.Refused, match="main_missing"):
        verify.verify("refs/tags/v1.0.0", first)


@pytest.mark.parametrize(
    "ref", ["refs/heads/main", "refs/heads/v1.0.0", "refs/tags/v1.0.0-rc1", "refs/tags/1.0.0",
            "refs/tags/v01.0.0", "refs/tags/v1.0.0\n"]
)
def test_only_a_stable_version_tag_is_a_release(repo, ref):
    with pytest.raises(verify.Refused, match="not_a_release_tag"):
        verify.verify(ref, repo.release("1.0.0"))


def test_the_highest_release_of_main_is_latest(repo):
    old = repo.release("0.9.0")
    new = repo.release("0.10.0")
    assert verify.verify("refs/tags/v0.10.0", new) == {"version": "0.10.0", "latest": "true"}
    repo.git("checkout", "--quiet", old)
    assert verify.verify("refs/tags/v0.9.0", old) == {"version": "0.9.0", "latest": "false"}


def test_a_higher_tag_that_is_not_a_release_does_not_hold_latest_back(repo):
    sha = repo.release("1.0.0")
    repo.git("tag", "v98.0.0", sha)  # another version in the files
    repo.commit("99.0.0", None)
    repo.git("tag", "v99.0.0")  # not on main
    repo.git("checkout", "--quiet", sha)
    assert verify.verify("refs/tags/v1.0.0", sha)["latest"] == "true"


# -- release-finalize --------------------------------------------------------


class GitHub:
    """The part of the REST API that the script uses, with one draft of v1.0.0."""

    def __init__(self) -> None:
        self.tag = {"type": "commit", "sha": SHA}
        self.releases = [
            {"id": 7, "tag_name": "v1.0.0", "draft": True, "prerelease": False,
             "immutable": False, "assets": [{"id": 1, "name": "left-over", "digest": None}]},
            {"id": 6, "tag_name": "v0.9.0", "draft": False, "prerelease": False,
             "immutable": True, "assets": []},
        ]
        self.immutable = True
        self.corrupt = False
        self.writes: list[tuple[str, ...]] = []

    @property
    def release(self) -> dict:
        return self.releases[0]

    def __call__(self, *args: str):
        if args == ("--paginate", "--slurp", "repos/o/r/releases?per_page=100"):
            return [[item] for item in self.releases]
        if args == ("repos/o/r/git/ref/tags/v1.0.0",):
            return {"object": self.tag}
        if args == ("repos/o/r/releases/7",):
            return self.release
        assert self.release["draft"], "a published release is immutable"
        _, method, *options, path = args
        self.writes.append((method, *(options if method == "PATCH" else ())))
        if (method, path) == ("DELETE", "repos/o/r/releases/assets/1"):
            self.release["assets"] = []
        elif method == "POST":
            url, _, name = path.partition("?name=")
            assert url == "https://uploads.github.com/repos/o/r/releases/7/assets"
            data = b"changed" if self.corrupt else Path(options[-1]).read_bytes()
            digest = "sha256:" + hashlib.sha256(data).hexdigest()
            self.release["assets"].append({"id": 9, "name": name, "digest": digest})
        else:
            assert (method, path) == ("PATCH", "repos/o/r/releases/7")
            self.release.update(draft=False, immutable=self.immutable)


EDIT = ("PATCH", "-f", "tag_name=v1.0.0", "-F", "draft=false", "-f", "make_latest=legacy")


@pytest.fixture
def github(monkeypatch):
    fake = GitHub()
    monkeypatch.setattr(finalize, "_api", fake)
    monkeypatch.setattr(finalize, "PAUSE_SECONDS", 0)
    return fake


@pytest.fixture
def files(tmp_path):
    """A package and one more archive that never goes to PyPI."""
    directory = tmp_path / "files"
    directory.mkdir()
    for name in ("x-1.0.0-py3-none-any.whl", "x-1.0.0.tar.gz", "x-1.0.0-linux.tar.gz"):
        (directory / name).write_text(name)
    finalize.write_checksums(directory)
    return directory


def _publish(directory=None, pypi=""):
    finalize.finalize("o/r", "v1.0.0", SHA, directory, pypi)


def test_the_draft_holds_exactly_the_files_before_it_is_published(github, files):
    _publish(files)
    writes = [("DELETE",), *[("POST",)] * 4, EDIT]
    assert github.writes == writes
    assert {asset["name"] for asset in github.release["assets"]} == {
        path.name for path in files.iterdir()}
    _publish(files)
    assert github.writes == writes, "a second run only checks the published release"


def test_a_release_without_files_is_published_empty(github):
    _publish()
    assert github.writes == [("DELETE",), EDIT]


@pytest.mark.parametrize(
    ("value", "code"),
    [("true", 0), ("false", 0), *[(value, 1) for value in ("", "True", "yes", "true ", "fales")]])
def test_only_true_and_false_choose_the_files(value, code):
    """The first step, so that nothing is downloaded, attested or published before it."""
    step = _yaml(ACTIONS / "release-finalize" / "action.yml")["runs"]["steps"][0]
    assert step["env"] == {"FILES": "${{ inputs.files }}"} and "if" not in step
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        capture_output=True, text=True, check=False, env={"PATH": os.environ["PATH"], "FILES": value})
    assert result.returncode == code
    assert ("::error::release_finalize_refused: files_invalid: " in result.stdout) is bool(code)


def test_the_checksums_have_the_format_that_sha256sum_reads(files):
    result = subprocess.run(
        ["sha256sum", "--check", "--strict", "SHA256SUMS"], cwd=files, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def test_the_build_jobs_must_give_usable_files(tmp_path):
    with pytest.raises(finalize.Refused, match="files_missing"):
        finalize.write_checksums(tmp_path / "absent")
    (tmp_path / "SHA256SUMS").touch()
    with pytest.raises(finalize.Refused, match="files_missing"):
        finalize.write_checksums(tmp_path)
    (tmp_path / "a b").touch()
    with pytest.raises(finalize.Refused, match="file_unusable"):
        finalize.write_checksums(tmp_path)


def _downloaded(tmp_path, monkeypatch, *names: str) -> Path:
    """Write what the download step leaves behind, and point the checksums step at it."""
    for name in names:
        path = tmp_path / "artifacts" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    monkeypatch.setenv("RELEASE_ARTIFACTS", str(tmp_path / "artifacts"))
    monkeypatch.setenv("RELEASE_FILES", str(tmp_path / "files"))
    return tmp_path / "files"


@pytest.mark.parametrize(
    "names",
    [("release-python", "my-tool"), ("release-linux/release-linux", "release-darwin/my-tool-darwin")],
    ids=["one artifact, unpacked without a folder", "several artifacts, one folder each"],
)
def test_the_files_of_every_artifact_reach_the_release(tmp_path, monkeypatch, names):
    directory = _downloaded(tmp_path, monkeypatch, *names)
    assert finalize.main(["checksums"]) == 0
    assert sorted(path.name for path in directory.iterdir()) == sorted(
        ["SHA256SUMS", *[Path(name).name for name in names]])


def test_two_artifacts_with_one_file_name_stop_the_release(tmp_path, monkeypatch, capsys):
    directory = _downloaded(tmp_path, monkeypatch, "release-darwin/my-tool", "release-linux/my-tool")
    assert finalize.main(["checksums"]) == 1
    assert "::error::release_finalize_refused: file_duplicate: " in capsys.readouterr().out
    assert not (directory / "SHA256SUMS").exists()


def test_each_artifact_is_downloaded_into_its_own_folder():
    """A merged download replaces a file before the script can see its name twice."""
    steps = _yaml(ACTIONS / "release-finalize" / "action.yml")["runs"]["steps"]
    (download,) = [s for s in steps if s.get("uses", "").startswith("actions/download-artifact@")]
    (checksums,) = [s for s in steps if s.get("run", "").endswith(" checksums")]
    assert "merge-multiple" not in download["with"]
    assert download["with"]["path"] == checksums["env"]["RELEASE_ARTIFACTS"]
    assert download["with"]["path"] != checksums["env"]["RELEASE_FILES"]


def test_a_changed_asset_is_never_published(github, files):
    github.corrupt = True
    with pytest.raises(finalize.Refused, match="assets_mismatch"):
        _publish(files)
    assert EDIT not in github.writes


def test_a_published_release_with_other_files_is_refused_and_left_alone(github, files):
    github.release.update(draft=False, immutable=True, assets=[])
    with pytest.raises(finalize.Refused, match="assets_mismatch"):
        _publish(files)
    assert github.writes == []


def _serve(monkeypatch, served, known, project="x"):
    """PyPI answers with *served*: each name, and whether it has the bytes of this run."""

    def urlopen(url, timeout):
        assert url == f"https://pypi.org/pypi/{project}/1.0.0/json"
        if served is None:
            raise finalize.urllib.error.URLError("404")
        return io.StringIO(json.dumps({"urls": [
            {"filename": name, "digests": {"sha256": known.get(name) if same else "0" * 64}}
            for name, same in served.items()]}))

    monkeypatch.setattr(finalize.urllib.request, "urlopen", urlopen)


@pytest.mark.parametrize(
    ("served", "accepted"),
    [
        ({"x-1.0.0-py3-none-any.whl": True, "x-1.0.0.tar.gz": True}, True),
        ({"x-1.0.0-py3-none-any.whl": True, "x-1.0.0.tar.gz": False}, False),
        ({"x-1.0.0-py3-none-any.whl": True}, False),
        ({"x-1.0.0-py3-none-any.whl": True, "x-1.0.0-linux.tar.gz": True}, False),
        (None, False),
    ],
    ids=["same", "other bytes", "no sdist", "another archive for the sdist", "not found"],
)
def test_pypi_must_serve_the_same_distributions_first(github, files, monkeypatch, served, accepted):
    _serve(monkeypatch, served, finalize.digests(files))
    if accepted:
        _publish(files, pypi="x")
        assert github.writes[-1] == EDIT
    else:
        with pytest.raises(finalize.Refused, match="pypi_mismatch"):
            _publish(files, pypi="x")
        assert github.writes == []


LINUX = "my_tool-1.0.0-py3-none-manylinux_2_17_x86_64.whl"
MAC = "my_tool-1.0.0-py3-none-macosx_11_0_arm64.whl"
WINDOWS = "my_tool-1.0.0-py3-none-win_amd64.whl"
PLATFORMS = {LINUX: True, MAC: True, WINDOWS: True}


@pytest.mark.parametrize(
    ("served", "accepted"),
    [
        (PLATFORMS, True),
        ({LINUX: True, MAC: True}, False),
        (PLATFORMS | {MAC: False}, False),
        (PLATFORMS | {"my_tool-1.0.0.tar.gz": False}, False),
        (PLATFORMS | {"other-1.0.0-py3-none-any.whl": True}, False),
    ],
    ids=["same", "a wheel is missing", "other bytes", "a file of another run", "another project"],
)
def test_pypi_must_serve_every_platform_wheel_when_there_is_no_sdist(monkeypatch, served, accepted):
    known = {name: name * 2 for name in (
        *PLATFORMS, "other-1.0.0-py3-none-any.whl", "my-tool-1.0.0-linux.tar.gz")}
    monkeypatch.setattr(finalize, "PAUSE_SECONDS", 0)
    _serve(monkeypatch, served, known, "My.Tool")
    if accepted:
        finalize.check_pypi("My.Tool", "1.0.0", known)
    else:
        with pytest.raises(finalize.Refused, match="pypi_mismatch"):
            finalize.check_pypi("My.Tool", "1.0.0", known)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("my_tool-1.0.0-py3-none-any.whl", True),
        ("My.Tool-1.0.0-1-cp312-abi3-win_amd64.whl", True),
        ("my_tool-1.0.0.tar.gz", True),
        ("my-tool-1.0.0.tar.gz", True),
        ("my_tool-1.0.0.4-py3-none-any.whl", False),
        ("my_tool_1-0.0-py3-none-any.whl", False),
        ("my_tool_extra-1.0.0-py3-none-any.whl", False),
        ("my-tool-1.0.0-linux.tar.gz", False),
        ("my_tool-1.0.0.4.tar.gz", False),
        ("my_tool-1.0.0.zip", False),
    ],
)
def test_a_file_belongs_to_the_project_only_with_its_exact_version(name, expected):
    assert (name in finalize.distributions("my-tool", "1.0.0", {name: "a"})) is expected


def test_a_run_without_a_wheel_of_the_project_is_refused_before_pypi_is_read():
    with pytest.raises(finalize.Refused, match="pypi_mismatch: this run has no wheel"):
        finalize.check_pypi("x", "1.0.0", {"x-1.0.0.tar.gz": "a", "x-1.0.1-py3-none-any.whl": "b"})


@pytest.mark.parametrize(
    "tag", [{"type": "commit", "sha": "c" * 40}, {"type": "tag", "sha": SHA}])
def test_a_moved_or_annotated_tag_is_refused_before_any_write(github, tag):
    github.tag = tag
    with pytest.raises(finalize.Refused, match="tag_moved"):
        _publish()
    assert github.writes == []


def test_a_pre_release_is_refused(github):
    github.release["prerelease"] = True
    with pytest.raises(finalize.Refused, match="prerelease"):
        _publish()
    assert github.writes == []


@pytest.mark.parametrize("count", [0, 2])
def test_the_tag_must_have_exactly_one_release(github, count):
    github.releases = [dict(github.release, id=7 + index) for index in range(count)]
    with pytest.raises(finalize.Refused, match=f"release_missing: {count}"):
        _publish()
    assert github.writes == []


def test_a_release_that_does_not_become_immutable_fails(github):
    github.immutable = False
    with pytest.raises(finalize.Refused, match="not_immutable"):
        _publish()


REAL_API = finalize._api  # the `github` fixture replaces it


def _gh(monkeypatch, stdout="", error=None):
    """Replace `gh`, and give the command and the time limit of each call."""
    calls = []

    def run(command, **options):
        calls.append((command, options["timeout"]))
        if error == "timeout":
            raise subprocess.TimeoutExpired(command, options["timeout"])
        if error:
            raise error
        return subprocess.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr(finalize.subprocess, "run", run)
    return calls


def test_every_github_call_names_the_host_and_has_a_time_limit(monkeypatch):
    calls = _gh(monkeypatch)
    finalize._api("repos/o/r")
    finalize._api("--method", "POST", "--input", "file", "url")
    assert [command[:4] for command, _ in calls] == [["gh", "api", "--hostname", "github.com"]] * 2
    assert [limit for _, limit in calls] == [60, 600]


@pytest.mark.parametrize(
    "answer",
    [{"error": "timeout"}, {"error": FileNotFoundError("gh")}, {"stdout": "<html>"},
     {"stdout": "[" * 100_000}],
    ids=["no answer", "no gh", "not JSON", "too deep"],
)
def test_a_github_call_without_a_usable_answer_is_refused(monkeypatch, answer):
    _gh(monkeypatch, **answer)
    with pytest.raises(finalize.Refused, match="github_failed: repos/o/r: "):
        finalize._api("repos/o/r")


def test_a_publish_without_an_answer_says_that_the_result_is_unknown(github, monkeypatch):
    _gh(monkeypatch, error="timeout")
    monkeypatch.setattr(
        finalize, "_api", lambda *args: (REAL_API if "PATCH" in args else github)(*args))
    with pytest.raises(finalize.Refused, match="the result of publishing v1.0.0 is unknown"):
        _publish()


@pytest.mark.parametrize(
    "answer",
    [b"<html>", b"{}", b"[]", b'{"urls": null}', b'{"urls": [{}]}',
     b'{"urls": [{"filename": "a", "digests": null}]}', b"[" * 100_000,
     # The right files, in an answer over the size limit.
     b'{"urls": [{"filename": "x-1.0.0-py3-none-any.whl", "digests": {"sha256": "a"}}]}'
     + b" " * (4 * 1024 * 1024),
     ConnectionResetError(), http.client.IncompleteRead(b"")],
    ids=["not JSON", "no urls", "a list", "urls is null", "no filename", "no digest", "too deep",
         "too large", "connection lost", "answer cut"],
)
def test_a_pypi_answer_that_cannot_be_read_is_refused(monkeypatch, answer):
    class Response(io.BytesIO):
        def read(self, size=-1):
            assert size == 4 * 1024 * 1024 + 1
            if isinstance(answer, Exception):
                raise answer
            return super().read(size)

    monkeypatch.setattr(finalize, "PAUSE_SECONDS", 0)
    monkeypatch.setattr(finalize.urllib.request, "urlopen", lambda url, timeout: Response(
        b"" if isinstance(answer, Exception) else answer))
    with pytest.raises(finalize.Refused, match="pypi_mismatch: PyPI does not serve"):
        finalize.check_pypi("x", "1.0.0", {"x-1.0.0-py3-none-any.whl": "a"})


def test_the_digest_covers_a_whole_large_file(tmp_path, monkeypatch):
    data = os.urandom(300 * 1024)
    (tmp_path / "large").write_bytes(data)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("the file is read at once"))
    assert finalize.digests(tmp_path) == {"large": hashlib.sha256(data).hexdigest()}


# -- release-python ----------------------------------------------------------


def test_the_build_tool_is_installed_only_from_a_wheel_with_a_known_hash():
    action = ACTIONS / "release-python"
    steps = _yaml(action / "action.yml")["runs"]["steps"]
    (install,) = [step["run"] for step in steps if "pip install" in step.get("run", "")]
    assert "--require-hashes --only-binary :all:" in install
    # One requirement: a version and its hashes. pip refuses a requirement without a hash.
    (requirement,) = (action / "requirements.txt").read_text().replace("\\\n", "").splitlines()
    assert re.fullmatch(r"uv==[0-9.]+( +--hash=sha256:[0-9a-f]{64})+ *", requirement)


def test_a_build_takes_its_time_from_the_commit(repo, tmp_path):
    """A second run must give the bytes that PyPI already has."""
    repo.release("1.0.0")
    steps = _yaml(ACTIONS / "release-python" / "action.yml")["runs"]["steps"]
    (step,) = [step for step in steps if step.get("name") == "Build the distribution"]
    stub = tmp_path / "bin" / "uv"
    stub.parent.mkdir()
    stub.write_text('#!/bin/bash\necho "$SOURCE_DATE_EPOCH $*"\n')
    stub.chmod(0o755)
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        cwd=repo.path, capture_output=True, text=True, check=True,
        env={"PATH": f"{stub.parent}:{os.environ['PATH']}", "DIST": "out"},
    )
    committed = repo.git("log", "-1", "--format=%ct")
    assert result.stdout == f"{committed} build --no-sources --out-dir out\n"


WHEEL, SDIST = "x-1.0.0-py3-none-any.whl", "x-1.0.0.tar.gz"
BUILT = {WHEEL: "built", SDIST: "built"}


def _after_the_build(tmp_path, built=(WHEEL, SDIST), command_exit=0):
    """Run the steps after the build in their order, and give the exit code and the upload.

    The stub `uv` changes every file of the build, as an installed package could.
    """
    dist, stub = tmp_path / "release-python", tmp_path / "bin" / "uv"
    dist.mkdir()
    for name in built:
        (dist / name).write_text("built")
    stub.parent.mkdir()
    stub.write_text(
        "#!/bin/bash\n"
        f'[ "$*" = "tool run --isolated --no-config --from {dist}/{WHEEL} -- x --help" ] || exit 9\n'
        f'for file in "{dist}"/*; do printf changed > "$file"; done\n'
        f"exit {command_exit}\n")
    stub.chmod(0o755)
    steps = _yaml(ACTIONS / "release-python" / "action.yml")["runs"]["steps"]
    (build,) = [i for i, step in enumerate(steps) if step.get("name") == "Build the distribution"]
    uploaded = None
    for step in steps[build + 1:]:
        assert "if" not in step
        if "uses" in step:
            assert step["uses"].startswith("actions/upload-artifact@")
            assert (step["with"]["name"], step["with"]["overwrite"]) == ("release-python", True)
            patterns = [Path(line).name for line in step["with"]["path"].split("\n") if line]
            uploaded = {path.name: path.read_text()
                        for pattern in patterns for path in dist.glob(pattern)}
            continue
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
            cwd=tmp_path, capture_output=True, text=True, check=False,
            env={"PATH": f"{stub.parent}:{os.environ['PATH']}", "DIST": str(dist),
                 "COMMAND": "x --help"},
        )
        if result.returncode:
            return result.returncode, uploaded
    return 0, uploaded


def test_the_installed_package_cannot_change_the_uploaded_files(tmp_path):
    assert _after_the_build(tmp_path) == (0, BUILT)


def test_a_package_that_does_not_start_fails_the_job(tmp_path):
    assert _after_the_build(tmp_path, command_exit=3) == (3, BUILT)


@pytest.mark.parametrize(
    "built", [(), (SDIST,), (WHEEL,), (WHEEL, "x-1.0.0-cp312-none-any.whl", SDIST)])
def test_an_incomplete_build_uploads_nothing(tmp_path, built):
    assert _after_the_build(tmp_path, built) == (1, None)
