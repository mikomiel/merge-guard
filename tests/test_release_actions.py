"""The shared release actions refuse a release that the evidence does not support.

The Python scripts run against real local repositories and an in-memory GitHub. The
shell steps of `release-image` run in bash with stub `docker` and `gh` commands. A real
tag, registry and attestation exist only in a release, so none of this proves them.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ACTIONS = ROOT / "actions"
SHA = "a" * 40
DIGEST = "sha256:" + "b" * 64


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


def _steps(document: dict) -> list[dict]:
    jobs = document.get("jobs", {"action": document.get("runs")})
    return [step for job in jobs.values() for step in job.get("steps", [])]


RELEASE_FILES = [
    *sorted(ACTIONS.glob("*/action.yml")),
    ROOT / ".github" / "workflows" / "release.yml",
    ROOT / "examples" / "release.yml",
]


@pytest.mark.parametrize("path", RELEASE_FILES, ids=lambda path: path.parent.name)
def test_every_step_is_pinned_and_no_script_expands_an_expression(path):
    text = path.read_text(encoding="utf-8")
    assert "secrets." not in text, "a release needs the workflow token and OIDC only"
    for step in _steps(_yaml(path)):
        assert "continue-on-error" not in step
        assert "${{" not in step.get("run", "")
        uses = step.get("uses", "$/")
        assert uses.startswith("$/") or re.fullmatch(r"[^@]+@[0-9a-f]{40}", uses), uses
        if uses.startswith("actions/checkout@"):
            assert step["with"]["persist-credentials"] is False


def test_the_shared_actions_are_the_four_that_the_example_uses():
    used = {
        step["uses"].partition("@")[0].removeprefix("mikomiel/merge-guard/actions/")
        for step in _steps(_yaml(ROOT / "examples" / "release.yml"))
        if step["uses"].startswith("mikomiel/")
    }
    assert used == {path.name for path in ACTIONS.iterdir() if path.is_dir()}


@pytest.mark.parametrize("path", RELEASE_FILES[-2:], ids=["own", "example"])
def test_only_a_version_tag_starts_a_release_and_every_job_waits_for_verify(path):
    document = _yaml(path)
    triggers = document.get("on", document.get(True))
    assert triggers == {"push": {"tags": ["v*.*.*"]}, "workflow_dispatch": None}
    assert document["permissions"] == {}
    assert document["concurrency"]["cancel-in-progress"] is False
    jobs = document["jobs"]
    first, *others = jobs
    assert first == "verify" and "needs" not in jobs["verify"]
    needs = {name: jobs[name].get("needs", []) for name in jobs}
    needs = {name: {value} if isinstance(value, str) else set(value) for name, value in needs.items()}

    def before(name: str) -> set[str]:
        return needs[name].union(*(before(other) for other in needs[name]))

    for name in others:
        assert "verify" in before(name), name
    # The release becomes visible last, after every other channel.
    assert before("finalize") == set(jobs) - {"finalize"}


@pytest.mark.parametrize("action", ["release-image", "release-finalize"])
def test_latest_is_decided_immediately_before_the_publication(action):
    """An input would carry the answer of a job that a repeated run does not run again."""
    document = _yaml(ACTIONS / action / "action.yml")
    assert "latest" not in document["inputs"]
    *_, checkout, now, publish = document["runs"]["steps"]
    assert checkout["uses"].startswith("actions/checkout@") and checkout["with"]["fetch-depth"] == 0
    assert now["id"] == "now"
    assert now["run"] == 'python3 -I "$GITHUB_ACTION_PATH/../release-verify/release_verify.py"'
    assert (ACTIONS / action / "../release-verify/release_verify.py").is_file()
    assert publish["env"]["LATEST"] == "${{ steps.now.outputs.latest }}"


def test_the_job_that_can_publish_to_pypi_runs_no_script():
    job = _yaml(ROOT / "examples" / "release.yml")["jobs"]["pypi"]
    assert job["permissions"] == {"id-token": "write"}
    assert job["environment"] == "pypi"
    assert not any("run" in step for step in job["steps"])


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

    def commit(self, manifest: str | None, project: str | None = None) -> str:
        for name, text in {
            ".release-please-manifest.json": manifest and json.dumps({".": manifest}),
            "pyproject.toml": project and f'[project]\nname = "x"\nversion = "{project}"\n',
        }.items():
            if text is None:
                (self.path / name).unlink(missing_ok=True)
            else:
                (self.path / name).write_text(text, encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "--message", f"release {manifest}")
        return self.git("rev-parse", "HEAD")

    def release(self, version: str) -> str:
        sha = self.commit(version, version)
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


def test_the_highest_release_of_main_is_latest(repo):
    old = repo.release("0.9.0")
    new = repo.release("0.10.0")
    assert verify.verify("refs/tags/v0.10.0", new) == {"version": "0.10.0", "latest": "true"}
    repo.git("checkout", "--quiet", old)
    assert verify.verify("refs/tags/v0.9.0", old) == {"version": "0.9.0", "latest": "false"}


def test_a_higher_tag_that_is_not_a_release_does_not_hold_latest_back(repo):
    sha = repo.release("1.0.0")
    repo.commit("99.0.0")
    repo.git("tag", "v99.0.0")
    repo.git("tag", "v98.0.0", sha)
    repo.git("checkout", "--quiet", sha)
    assert verify.verify("refs/tags/v1.0.0", sha)["latest"] == "true"


@pytest.mark.parametrize(
    ("manifest", "project", "code"),
    [
        ("1.0.1", "1.0.0", "version_mismatch"),
        ("1.0.0", "1.0.1", "version_mismatch"),
        (None, "1.0.0", "version_mismatch"),
        ("1.0.0", None, None),
    ],
)
def test_the_version_files_of_the_tagged_commit_decide(repo, manifest, project, code):
    sha = repo.commit(manifest, project)
    repo.git("tag", "v1.0.0")
    repo.git("update-ref", verify.MAIN, "HEAD")
    if code is None:
        assert verify.verify("refs/tags/v1.0.0", sha)["version"] == "1.0.0"
    else:
        with pytest.raises(verify.Refused, match=code):
            verify.verify("refs/tags/v1.0.0", sha)


@pytest.mark.parametrize(("project", "accepted"), [("[tool.ruff]", True), ("[project]", False)])
def test_a_pyproject_that_only_configures_tools_names_no_version(repo, project, accepted):
    (repo.path / "pyproject.toml").write_text(f"{project}\n", encoding="utf-8")
    (repo.path / ".release-please-manifest.json").write_text('{".": "1.0.0"}', encoding="utf-8")
    repo.git("add", "--all")
    repo.git("commit", "--quiet", "--message", "release")
    repo.git("tag", "v1.0.0")
    repo.git("update-ref", verify.MAIN, "HEAD")
    sha = repo.git("rev-parse", "HEAD")
    if accepted:
        assert verify.verify("refs/tags/v1.0.0", sha)["version"] == "1.0.0"
    else:
        with pytest.raises(verify.Refused, match="version_mismatch"):
            verify.verify("refs/tags/v1.0.0", sha)


def test_an_annotated_tag_is_refused_before_anything_is_published(repo):
    sha = repo.commit("1.0.0", "1.0.0")
    repo.git("tag", "--annotate", "--message", "x", "v1.0.0")
    repo.git("update-ref", verify.MAIN, "HEAD")
    with pytest.raises(verify.Refused, match="tag_annotated"):
        verify.verify("refs/tags/v1.0.0", sha)


def test_a_tag_outside_main_is_refused(repo):
    repo.release("1.0.0")
    side = repo.commit("1.1.0", "1.1.0")
    repo.git("tag", "v1.1.0")
    with pytest.raises(verify.Refused, match="tag_not_on_main"):
        verify.verify("refs/tags/v1.1.0", side)


def test_a_moved_tag_and_a_checkout_without_main_are_refused(repo):
    first = repo.commit("1.0.0", "1.0.0")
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
        self.writes: list[str] = []
        self.latest: str | None = None

    @property
    def release(self) -> dict:
        return self.releases[0]

    def __call__(self, *args: str):
        path = args[-1]
        method = args[args.index("--method") + 1] if "--method" in args else "GET"
        if method != "GET":
            self.writes.append(method)
        if method == "GET" and path == "repos/o/r/releases?per_page=100":
            return [[item] for item in self.releases]
        if method == "GET" and path == "repos/o/r/git/ref/tags/v1.0.0":
            return {"object": self.tag}
        if method == "GET" and path == "repos/o/r/releases/7":
            return self.release
        assert self.release["draft"], "a published release is immutable"
        if method == "DELETE" and path == "repos/o/r/releases/assets/1":
            self.release["assets"] = []
        elif method == "POST":
            url, _, name = path.partition("?name=")
            assert url == "https://uploads.github.com/repos/o/r/releases/7/assets"
            data = b"changed" if self.corrupt else Path(args[args.index("--input") + 1]).read_bytes()
            digest = "sha256:" + finalize.hashlib.sha256(data).hexdigest()
            self.release["assets"].append({"id": 9, "name": name, "digest": digest})
        elif method == "PATCH" and path == "repos/o/r/releases/7":
            assert "tag_name=v1.0.0" in args and "draft=false" in args
            self.latest = args[args.index("PATCH") + 6].partition("=")[2]
            self.release.update(draft=False, immutable=self.immutable)
        else:
            raise AssertionError((method, path))


@pytest.fixture
def github(monkeypatch):
    fake = GitHub()
    monkeypatch.setattr(finalize, "_api", fake)
    monkeypatch.setattr(finalize, "PAUSE_SECONDS", 0)
    return fake


@pytest.fixture
def files(tmp_path):
    directory = tmp_path / "files"
    directory.mkdir()
    (directory / "x-1.0.0.tar.gz").write_bytes(b"sdist")
    (directory / "x-1.0.0-py3-none-any.whl").write_bytes(b"wheel")
    finalize.write_checksums(directory)
    return directory


def _publish(directory, latest=True, pypi=""):
    finalize.finalize("o/r", "v1.0.0", SHA, directory, latest, pypi)


def test_the_draft_holds_exactly_the_files_before_it_is_published(github, files):
    _publish(files)
    assert github.writes == ["DELETE", "POST", "POST", "POST", "PATCH"]
    assert {asset["name"] for asset in github.release["assets"]} == {
        "SHA256SUMS", "x-1.0.0.tar.gz", "x-1.0.0-py3-none-any.whl"}
    assert github.latest == "true"
    # A second run checks the published release and writes nothing.
    github.writes.clear()
    _publish(files)
    assert github.writes == []


def test_the_checksums_have_the_format_that_sha256sum_reads(files):
    result = subprocess.run(
        ["sha256sum", "--check", "--strict", "SHA256SUMS"], cwd=files, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr


def test_a_release_without_files_and_an_older_release(github):
    _publish(None, latest=False)
    assert github.writes == ["DELETE", "PATCH"]
    assert github.latest == "false"


def test_a_changed_asset_is_never_published(github, files):
    github.corrupt = True
    with pytest.raises(finalize.Refused, match="assets_mismatch"):
        _publish(files)
    assert github.release["draft"] is True


@pytest.mark.parametrize(
    "tag", [{"type": "commit", "sha": "c" * 40}, {"type": "tag", "sha": SHA}])
def test_a_moved_or_annotated_tag_is_refused_before_any_write(github, files, tag):
    github.tag = tag
    with pytest.raises(finalize.Refused, match="tag_moved"):
        _publish(files)
    assert github.writes == []


def test_the_tag_must_have_exactly_one_stable_release(github, files):
    github.release["prerelease"] = True
    with pytest.raises(finalize.Refused, match="prerelease"):
        _publish(files)
    github.releases.append(dict(github.release, id=8))
    with pytest.raises(finalize.Refused, match="release_missing: 2"):
        _publish(files)
    github.releases.clear()
    with pytest.raises(finalize.Refused, match="release_missing: 0"):
        _publish(files)
    assert github.writes == []


def test_a_published_release_with_other_files_is_refused_and_left_alone(github, files):
    github.release.update(draft=False, immutable=True, assets=[])
    with pytest.raises(finalize.Refused, match="assets_mismatch"):
        _publish(files)
    assert github.writes == []


def test_a_release_that_does_not_become_immutable_fails(github, files):
    github.immutable = False
    with pytest.raises(finalize.Refused, match="not_immutable"):
        _publish(files)


@pytest.mark.parametrize("served", ["same", "other", "missing"])
def test_pypi_must_serve_the_same_distributions_first(github, files, monkeypatch, tmp_path, served):
    known = finalize.digests(files)
    known.pop("SHA256SUMS")
    if served == "other":
        known["x-1.0.0.tar.gz"] = "0" * 64
    answer = tmp_path / "pypi.json"
    answer.write_text(json.dumps(
        {"urls": [{"filename": name, "digests": {"sha256": d}} for name, d in known.items()]}))

    def urlopen(url, timeout):
        assert url == "https://pypi.org/pypi/x/1.0.0/json"
        if served == "missing":
            raise finalize.urllib.error.URLError("404")
        return answer.open("rb")

    monkeypatch.setattr(finalize.urllib.request, "urlopen", urlopen)
    if served == "same":
        _publish(files, pypi="x")
        assert github.release["draft"] is False
    else:
        with pytest.raises(finalize.Refused, match="pypi_mismatch"):
            _publish(files, pypi="x")
        assert github.writes == []


def test_the_build_jobs_must_give_usable_files(tmp_path):
    with pytest.raises(finalize.Refused, match="files_missing"):
        finalize.write_checksums(tmp_path / "absent")
    (tmp_path / "SHA256SUMS").write_text("")
    with pytest.raises(finalize.Refused, match="files_missing"):
        finalize.write_checksums(tmp_path)
    (tmp_path / "a b").write_text("")
    with pytest.raises(finalize.Refused, match="file_unusable"):
        finalize.write_checksums(tmp_path)


# -- release-image -----------------------------------------------------------


def test_a_build_takes_its_time_from_the_commit(repo, tmp_path):
    """A second run must give the bytes that PyPI already has."""
    repo.release("1.0.0")
    (step,) = [s for s in _yaml(ACTIONS / "release-python" / "action.yml")["runs"]["steps"]
               if s.get("name") == "Build the distribution"]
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


def _run_image_step(tmp_path, step_id, docker, gh="exit 0", **env):
    """Run one shell step as GitHub does, with stubs that log every call."""
    step = next(s for s in _yaml(ACTIONS / "release-image" / "action.yml")["runs"]["steps"]
                if s.get("id") == step_id)
    stubs = tmp_path / "bin"
    stubs.mkdir(exist_ok=True)
    log = tmp_path / "calls"
    log.write_text("")
    for name, body in {"docker": docker, "gh": gh}.items():
        (stubs / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{log}"\n{body}\n')
        (stubs / name).chmod(0o755)
    output = tmp_path / "output"
    output.write_text("")
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        cwd=tmp_path, capture_output=True, text=True, check=False,
        env={"PATH": f"{stubs}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output),
             "GITHUB_STEP_SUMMARY": os.devnull, "GITHUB_REPOSITORY": "o/r",
             "GITHUB_REF": "refs/tags/v1.0.0", "GITHUB_SHA": SHA, **env},
    )
    return result, output.read_text(), log.read_text().splitlines()


@pytest.mark.parametrize(
    ("docker", "code", "output"),
    [
        (f"echo {DIGEST}", 0, f"digest={DIGEST}\n"),
        ("echo 'ERROR: ghcr.io/o/r:1.0.0: not found' >&2; exit 1", 0, ""),
        ("echo 'ERROR: denied: denied' >&2; exit 1", 0, ""),
        ("echo 'ERROR: 503 Service Unavailable' >&2; exit 1", 1, ""),
    ],
)
def test_only_an_absent_version_is_built(tmp_path, docker, code, output):
    env = {"REFERENCE": "ghcr.io/o/r:1.0.0", "ERRORS": str(tmp_path / "errors")}
    result, written, _ = _run_image_step(tmp_path, "existing", docker, **env)
    assert (result.returncode, written) == (code, output)


IMAGE = {"IMAGE": "ghcr.io/o/r", "VERSION": "1.0.0", "DIGEST": DIGEST}
INSPECT = f'if [ "$3" = inspect ]; then echo {DIGEST}; fi'


@pytest.mark.parametrize("latest", ["true", "false"])
def test_the_tags_name_the_checked_digest(tmp_path, latest):
    result, output, calls = _run_image_step(tmp_path, "publish", INSPECT, LATEST=latest, **IMAGE)
    assert result.returncode == 0, result.stdout + result.stderr
    assert output == f"digest={DIGEST}\n"
    (create,) = [call for call in calls if "imagetools create" in call]
    assert ("--tag ghcr.io/o/r:latest" in create) is (latest == "true")
    assert create.endswith(f"ghcr.io/o/r@{DIGEST}")
    # Every check comes before the first tag.
    assert [call.split()[0:2] for call in calls[: calls.index(create)]] == [
        ["gh", "attestation"], ["docker", "pull"], ["docker", "pull"]]


@pytest.mark.parametrize(
    ("docker", "gh", "digest"),
    [
        (INSPECT, "exit 1", DIGEST),
        ('if [ "$1" = pull ]; then exit 1; fi', "exit 0", DIGEST),
        (INSPECT, "exit 0", ""),
    ],
    ids=["no attestation", "private package", "no digest"],
)
def test_an_image_that_fails_a_check_gets_no_tag(tmp_path, docker, gh, digest):
    env = {**IMAGE, "DIGEST": digest, "LATEST": "true"}
    result, output, calls = _run_image_step(tmp_path, "publish", docker, gh, **env)
    assert result.returncode == 1 and output == ""
    assert not [call for call in calls if "create" in call]
