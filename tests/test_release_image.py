"""`release-image` tags only an image that has an attestation and that anyone can pull.

Its shell steps run in bash with stub `docker` and `gh` commands. A real registry and
attestation exist only in a release, so none of this proves them.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ACTION = Path(__file__).resolve().parents[1] / "actions" / "release-image" / "action.yml"
STEPS = yaml.safe_load(ACTION.read_text(encoding="utf-8"))["runs"]["steps"]
DIGEST = "sha256:" + "b" * 64
IMAGE = {"IMAGE": "ghcr.io/o/r", "VERSION": "1.0.0", "DIGEST": DIGEST}
INSPECT = f'if [ "$3" = inspect ]; then echo {DIGEST}; fi'
# Like the engine of the runner, this one holds one platform of a digest and refuses the next.
ENGINE = f"""{INSPECT}
if [ "$1" = pull ]; then [ ! -e held ] || exit 1; touch held; fi
if [ "$2" = rm ]; then rm held; fi"""


def test_latest_is_decided_after_the_build():
    """An input would carry the answer of a job that a repeated run does not run again."""
    *_, checkout, now, publish = STEPS
    assert checkout["uses"].startswith("actions/checkout@") and checkout["with"]["fetch-depth"] == 0
    assert now["run"] == 'python3 -I "$GITHUB_ACTION_PATH/../release-verify/release_verify.py"'
    assert (ACTION.parent / "../release-verify/release_verify.py").is_file()
    assert publish["env"]["LATEST"] == "${{ steps.now.outputs.latest }}"


def _run(tmp_path, step_id, docker, gh="exit 0", **env):
    """Run one shell step as GitHub does, with stubs that log every call."""
    (step,) = [step for step in STEPS if step.get("id") == step_id]
    stubs, log, output = tmp_path / "bin", tmp_path / "calls", tmp_path / "output"
    stubs.mkdir()
    log.touch()
    output.touch()
    for name, body in {"docker": docker, "gh": gh}.items():
        (stubs / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{log}"\n{body}\n')
        (stubs / name).chmod(0o755)
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        cwd=tmp_path, capture_output=True, text=True, check=False,
        env={"PATH": f"{stubs}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output),
             "GITHUB_STEP_SUMMARY": os.devnull, "GITHUB_REPOSITORY": "o/r",
             "GITHUB_REF": "refs/tags/v1.0.0", "GITHUB_SHA": "a" * 40, **env},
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
    result, written, _ = _run(tmp_path, "existing", docker, **env)
    assert (result.returncode, written) == (code, output)


@pytest.mark.parametrize("latest", ["true", "false"])
def test_the_tags_name_the_checked_digest(tmp_path, latest):
    result, _, calls = _run(tmp_path, "publish", ENGINE, LATEST=latest, **IMAGE)
    assert result.returncode == 0, result.stdout + result.stderr
    (create,) = [call for call in calls if "imagetools create" in call]
    assert ("--tag ghcr.io/o/r:latest" in create) is (latest == "true")
    assert create.endswith(f"ghcr.io/o/r@{DIGEST}")
    # Every check comes before the first tag, and the look at the version tag is the last.
    *checks, look = calls[: calls.index(create)]
    assert [call.split()[0:2] for call in checks] == [
        ["gh", "attestation"], *[["docker", "pull"], ["docker", "image"]] * 2]
    assert look.startswith("docker buildx imagetools inspect ghcr.io/o/r:1.0.0 ")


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
    result, _, calls = _run(tmp_path, "publish", docker, gh, **env)
    assert result.returncode == 1
    assert not [call for call in calls if "create" in call]


@pytest.mark.parametrize(
    ("answer", "tagged"),
    [
        (f"echo {DIGEST}", True),
        ("echo 'ERROR: ghcr.io/o/r:1.0.0: not found' >&2; exit 1", True),
        (f"echo sha256:{'c' * 64}", False),
        ("echo 'ERROR: denied: denied' >&2; exit 1", False),
        ("echo 'ERROR: unexpected status: 403 Forbidden' >&2; exit 1", False),
        ("echo 'ERROR: 503 Service Unavailable' >&2; exit 1", False),
        ("echo 'ERROR: builder not found' >&2; exit 1", False),
    ],
    ids=["same image", "free", "other image", "denied", "forbidden", "unavailable", "other not found"],
)
def test_only_a_free_version_tag_or_the_same_image_is_tagged(tmp_path, answer, tagged):
    """The first look counts `denied` as absent, so a published version can still be there."""
    first = f'if [ "$3" = inspect ] && [ ! -e looked ]; then touch looked; {answer}; exit; fi'
    result, _, calls = _run(tmp_path, "publish", f"{first}\n{ENGINE}", LATEST="true", **IMAGE)
    assert (result.returncode == 0) is tagged, result.stdout + result.stderr
    assert any("imagetools create" in call for call in calls) is tagged
    assert ("::error::release_image_refused: " in result.stdout) is not tagged


def test_a_version_tag_that_changes_after_it_is_set_is_refused(tmp_path):
    docker = f"""if [ "$3" = create ]; then touch tagged; fi
if [ "$3" = inspect ] && [ -e tagged ]; then echo sha256:{'c' * 64}; exit; fi
{ENGINE}"""
    result, _, _ = _run(tmp_path, "publish", docker, LATEST="true", **IMAGE)
    assert result.returncode == 1
    assert f"release_image_refused: ghcr.io/o/r:1.0.0 names sha256:{'c' * 64}, not" in result.stdout


@pytest.mark.parametrize(
    ("fails", "refusal"),
    [
        ('[ "$3" = create ]', "did not accept the tags of ghcr.io/o/r@"),
        ('[ "$3" = inspect ]', "cannot say after the push whether ghcr.io/o/r:1.0.0 exists"),
        ('[ "$3" = inspect ] && [ -e tagged ]', "cannot say what ghcr.io/o/r:1.0.0 names"),
    ],
    ids=["create", "inspect before create", "inspect after create"],
)
def test_a_tag_that_the_registry_does_not_confirm_is_refused(tmp_path, fails, refusal):
    docker = f"""if {fails}; then exit 1; fi
if [ "$3" = create ]; then touch tagged; fi
{ENGINE}"""
    result, _, _ = _run(tmp_path, "publish", docker, LATEST="true", **IMAGE)
    assert result.returncode == 1
    assert f"::error::release_image_refused: the registry {refusal}" in result.stdout
