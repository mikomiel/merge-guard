"""Exercise the reusable checks with synthetic files and no network."""

import base64
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


PUBLIC = load("reusable-public-content.yml")
DEPENDENCY = load("reusable-dependency-review.yml")
SCAN = PUBLIC["jobs"]["public-content"]["steps"][-1]
RUN = SCAN["run"]


@pytest.mark.parametrize("doc", [PUBLIC, DEPENDENCY])
def test_read_only_call_with_the_same_action_pins_as_checks(doc):
    assert set(doc.get("on", doc.get(True))) == {"workflow_call"}
    assert doc["permissions"] == {"contents": "read"}
    assert "secrets" not in str(doc)
    job, = doc["jobs"].values()
    assert "permissions" not in job
    pins = {step["uses"] for task in load("checks.yml")["jobs"].values()
            for step in task["steps"] if "uses" in step}
    for step in job["steps"]:
        if "uses" in step:
            assert step["uses"] in pins
            assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", step["uses"])
        assert "${{" not in step.get("run", "")


def test_dependency_review_runs_on_prs_without_commenting():
    inputs = DEPENDENCY[True]["workflow_call"]["inputs"]
    assert inputs["fail-on-severity"]["default"] == "low"
    job = DEPENDENCY["jobs"]["dependency-review"]
    assert job["if"] == "github.event_name == 'pull_request'"
    step, = job["steps"]
    assert step["uses"].startswith("actions/dependency-review-action@")
    assert step["with"] == {
        "fail-on-severity": "${{ inputs.fail-on-severity }}", "comment-summary-in-pr": "never",
    }


def test_full_clone_pinned_download_and_blob_only_options():
    inputs = PUBLIC[True]["workflow_call"]["inputs"]
    assert set(inputs) == {"identifier-script", "blob-config", "allow-go-sum-blob-grammar"}
    assert inputs["allow-go-sum-blob-grammar"]["default"] is False
    assert SCAN["env"] == {key.upper().replace("-", "_"): "${{ inputs." + key + " }}" for key in inputs}
    steps = PUBLIC["jobs"]["public-content"]["steps"]
    checkout = steps[1]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"] == {"fetch-depth": 0, "persist-credentials": False}
    assert steps[2]["if"] == "github.event_name == 'pull_request'"
    assert steps[2]["env"] == {"PROPOSED_SHA": "${{ github.event.pull_request.head.sha }}"}
    assert "--is-shallow-repository" in RUN
    original = (WORKFLOWS / "checks.yml").read_text(encoding="utf-8")
    for pattern in (r"https://github.com/gitleaks/[^ ]+\.tar\.gz", r"[a-f0-9]{64}"):
        assert re.search(pattern, original).group() in RUN
    assert RUN.index("sha256sum --check -") < RUN.index("tar --extract")
    assert RUN.count('${blob_args[@]}') == 1
    assert 'emit_blobs "$ALLOW_GO_SUM_BLOB_GRAMMAR" | "$tools/gitleaks" stdin' in RUN
    assert 'emit_blobs false | python3 -I -- "$IDENTIFIER_SCRIPT" --stdin' in RUN
    subprocess.run(["bash", "-n"], input=RUN, text=True, check=True)


@pytest.mark.parametrize("event", ["pull_request", "push", "pull_request_target", "workflow_run",
                                   "issue_comment", "workflow_dispatch", ""])
def test_caller_boundary_precedes_checkout(event):
    guard = PUBLIC["jobs"]["public-content"]["steps"][0]["run"]
    code = subprocess.run(["bash", "-c", guard], check=False, capture_output=True,
                          env={"GITHUB_EVENT_NAME": event}).returncode
    assert code == (0 if event in ("pull_request", "push") else 2)


def test_input_validation_before_download(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts/check.py").write_text("")
    (tmp_path / "outside.py").write_text("")
    (repo / "escape.py").symlink_to(tmp_path / "outside.py")
    validation = RUN.split('[[ "$(git rev-parse', 1)[0]
    assert "validate_repo_file blob-config" in validation

    def check(path, grammar="false"):
        env = dict(os.environ, IDENTIFIER_SCRIPT=path, BLOB_CONFIG=path, ALLOW_GO_SUM_BLOB_GRAMMAR=grammar)
        return subprocess.run(["bash", "-c", validation], cwd=repo, env=env, check=False,
                              capture_output=True).returncode

    assert check("") == check("scripts/check.py") == check("", "true") == 0
    assert check("scripts/check.py", "true") == check("", "maybe") == 2
    for bad in ("/bin/sh", "../outside.py", "scripts/../scripts/check.py", "a\\b", "missing.py",
                "escape.py", "-c", "$(echo hi)", "scripts/x;y", "./scripts/check.py"):
        assert check(bad) == 2, bad


def test_only_supported_lines_unique_to_regular_go_sum_blobs_can_be_filtered(tmp_path):
    program = RUN.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    digest = base64.b64encode(hashlib.sha256(b"synthetic").digest())
    valid = b"example.com/mod/v2 v2.1.3 h1:" + digest
    mod = valid.replace(b" h1:", b"/go.mod h1:")
    invalid = [valid[:-1], valid[:-2] + b"B=", b" " + valid, valid + b" extra",
               valid.replace(b"v2.1.3", b"vxyz"), valid.replace(b"v2.1.3", b"v1"),
               valid.replace(b"/mod/", b"/../"), valid.replace(b"v2.1.3", b"v2.1.3-secret=x")]

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    def emitted(enabled):
        return subprocess.check_output(
            [sys.executable, "-I", "-c", program], cwd=tmp_path,
            env=dict(os.environ, EMIT_FILTER_GO_SUM=enabled),
        ).splitlines()

    git("init", "-b", "main")
    git("config", "user.name", "Synthetic Test")
    git("config", "user.email", "test@example.invalid")
    git("config", "commit.gpgsign", "false")
    data = b"\n".join([valid, mod, *invalid]) + b"\n"
    (tmp_path / "go.sum").write_bytes(data)
    (tmp_path / "notes").write_bytes(valid + b"\n")
    git("add", "go.sum", "notes")
    git("commit", "-m", "synthetic input")
    raw, filtered = emitted("false"), emitted("true")
    assert raw.count(valid) == 2 and mod in raw
    assert filtered.count(valid) == 1 and mod not in filtered
    assert all(line in filtered for line in invalid)

    # A second path may share the same object. Its removal cannot hide history.
    (tmp_path / "z-alias").write_bytes(data)
    git("add", "z-alias")
    git("commit", "-m", "shared blob")
    assert mod in emitted("true")
    (tmp_path / "z-alias").unlink()
    git("commit", "-am", "retired alias")
    assert mod in emitted("true")

    # A test merge must contain exactly the head the event named.
    git("checkout", "-b", "proposal")
    git("commit", "--allow-empty", "-m", "proposal")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    git("checkout", "main")
    git("merge", "--no-ff", "-m", "test merge", "proposal")
    verify = PUBLIC["jobs"]["public-content"]["steps"][2]["run"]
    for sha in [head, "0" * 40, "", "HEAD^2"]:
        result = subprocess.run(["bash", "-c", verify], cwd=tmp_path, check=False,
                                env=dict(os.environ, PROPOSED_SHA=sha))
        assert (result.returncode == 0) == (sha == head)
