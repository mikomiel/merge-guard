"""The shared release actions refuse a release that the evidence does not support.

The scripts run against real local repositories and an in-memory GitHub. A real tag
and release exist only when a release runs, so none of this proves them.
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
OWN = ROOT / ".github" / "workflows" / "release.yml"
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
    "path", [*sorted(ACTIONS.glob("*/action.yml")), OWN], ids=lambda path: path.parent.name)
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
             "immutable": False, "assets": []},
            {"id": 6, "tag_name": "v0.9.0", "draft": False, "prerelease": False,
             "immutable": True, "assets": []},
        ]
        self.immutable = True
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
        assert args[:2] == ("--method", "PATCH") and args[-1] == "repos/o/r/releases/7", args
        assert self.release["draft"], "a published release is immutable"
        self.writes.append(args[2:-1])
        self.release.update(draft=False, immutable=self.immutable)
        return self.release


@pytest.fixture
def github(monkeypatch):
    fake = GitHub()
    monkeypatch.setattr(finalize, "_api", fake)
    monkeypatch.setattr(finalize, "PAUSE_SECONDS", 0)
    return fake


def _publish():
    finalize.finalize("o/r", "v1.0.0", SHA)


def test_the_draft_is_published_once_and_github_chooses_the_latest(github):
    _publish()
    edit = ("-f", "tag_name=v1.0.0", "-F", "draft=false", "-f", "make_latest=legacy")
    assert github.writes == [edit]
    _publish()
    assert github.writes == [edit], "a second run only checks the published release"


@pytest.mark.parametrize(
    "tag", [{"type": "commit", "sha": "c" * 40}, {"type": "tag", "sha": SHA}])
def test_a_moved_or_annotated_tag_is_refused_before_any_write(github, tag):
    github.tag = tag
    with pytest.raises(finalize.Refused, match="tag_moved"):
        _publish()
    assert github.writes == []


@pytest.mark.parametrize(
    ("change", "code"),
    [({"prerelease": True}, "prerelease"), ({"assets": [{"name": "x"}]}, "assets_unexpected")])
def test_a_draft_of_another_kind_is_refused(github, change, code):
    github.release.update(change)
    with pytest.raises(finalize.Refused, match=code):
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
