"""Exercise the reusable checks with synthetic files and no network."""

import base64
import hashlib
import os
import re
import shutil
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
    assert steps[2]["env"] == {
        "PROPOSED_SHA": "${{ github.event.pull_request.head.sha }}",
        "BASE_SHA": "${{ github.event.pull_request.base.sha }}",
    }
    assert "--is-shallow-repository" in RUN
    original = (WORKFLOWS / "checks.yml").read_text(encoding="utf-8")
    for pattern in (r"https://github.com/gitleaks/[^ ]+\.tar\.gz", r"[a-f0-9]{64}"):
        assert re.search(pattern, original).group() in RUN
    assert RUN.index("sha256sum --check -") < RUN.index("tar --extract")
    assert RUN.count('--config "$blob_config"') == 1
    assert 'emit_blobs "$ALLOW_GO_SUM_BLOB_GRAMMAR" | lead_text | "$tools/gitleaks" stdin' in RUN
    assert 'emit_blobs false | python3 -I -- "$tools/check.py" --stdin' in RUN
    subprocess.run(["bash", "-n"], input=RUN, text=True, check=True)


@pytest.mark.parametrize("event", ["pull_request", "push", "pull_request_target", "workflow_run",
                                   "issue_comment", "workflow_dispatch", ""])
def test_caller_boundary_precedes_checkout(event):
    guard = PUBLIC["jobs"]["public-content"]["steps"][0]["run"]
    code = subprocess.run(["bash", "-c", guard], check=False, capture_output=True,
                          env={"GITHUB_EVENT_NAME": event}).returncode
    assert code == (0 if event in ("pull_request", "push") else 2)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "checkout"
    root.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    git("init", "-b", "main")
    git("config", "user.name", "Synthetic Test")
    git("config", "user.email", "test@example.invalid")
    git("config", "commit.gpgsign", "false")
    return root, git, dict(os.environ, GITHUB_EVENT_NAME="push", RUNNER_TEMP=str(tmp_path),
                           BLOB_CONFIG="", IDENTIFIER_SCRIPT="", ALLOW_GO_SUM_BLOB_GRAMMAR="false")


def test_input_validation_before_download(repo):
    root, git, env = repo
    (root / "scripts").mkdir()
    checker = root / "scripts/check.py"
    original = "[extend]\nuseDefault = true\n"
    checker.write_text("original")
    controls_file = root / "scripts/blob.toml"
    controls_file.write_text(original)
    invalid = ['extend.path = ".gitleaks.toml"', "extend.useDefault = false",
               "extend.useDefault = 1", original + 'disabledRules = ["generic-api-key"]',
               'Extend.path = "other"\n' + original, '"extend.path" = "other"\n' + original]
    for i, contents in enumerate(invalid):
        (root / f"bad{i}.toml").write_text(contents)
    (root / "escape.py").symlink_to("scripts/check.py")
    git("add", ".")
    git("commit", "-m", "checks")
    validation = RUN.split("curl --fail", 1)[0]

    def check(path, grammar="false"):
        controls = dict(env, IDENTIFIER_SCRIPT=path, BLOB_CONFIG="scripts/blob.toml" if path else "", ALLOW_GO_SUM_BLOB_GRAMMAR=grammar)
        return subprocess.run(["bash", "-c", validation], cwd=root, env=controls, check=False,
                              capture_output=True).returncode

    assert check("") == check("scripts/check.py") == check("", "true") == 0
    assert check("scripts/check.py", "true") == check("", "maybe") == 2
    for bad in ("/bin/sh", "../outside.py", "scripts/../scripts/check.py", "a\\b", "missing.py",
                "escape.py", "-c", "$(echo hi)", "scripts/x;y", "./scripts/check.py"):
        assert check(bad) == 2, bad

    for i in range(len(invalid)):
        bad_env = dict(env, BLOB_CONFIG=f"bad{i}.toml")
        result = subprocess.run(["bash", "-c", validation], cwd=root, env=bad_env, check=False, capture_output=True)
        assert result.returncode == 1 and b"must extend only" in result.stderr

    base = git("rev-parse", "HEAD")
    git("checkout", "-b", "proposal")
    checker.write_text("changed")
    controls_file.write_text("changed")
    git("commit", "-am", "change controls")
    head = git("rev-parse", "HEAD")
    git("checkout", "main")
    git("merge", "--no-ff", "-m", "test merge", "proposal")
    verify = PUBLIC["jobs"]["public-content"]["steps"][2]["run"]
    for first, second in [(base, head), (head, base), ("0" * 40, head), (base, ""), (base, "HEAD^2")]:
        result = subprocess.run(["bash", "-c", verify], cwd=root, check=False,
                                env=dict(env, BASE_SHA=first, PROPOSED_SHA=second))
        assert (result.returncode == 0) == (first == base and second == head)
    env.update(GITHUB_EVENT_NAME="pull_request", IDENTIFIER_SCRIPT="scripts/check.py",
               BLOB_CONFIG="scripts/blob.toml")
    inspect = validation + 'cat "$tools/check.py" "$tools/blobs.toml"'
    assert subprocess.check_output(["bash", "-c", inspect], cwd=root, env=env) == b"original" + original.encode()


def gitleaks(tmp_path):
    tool = Path(os.environ.get("RUNNER_TEMP", tmp_path)) / "merge-guard-tools/gitleaks"
    if not tool.is_file():
        if not (binary := shutil.which("gitleaks")):
            pytest.skip("Gitleaks unavailable outside the checks job")
        tool = Path(binary)
    assert subprocess.check_output([tool, "version"], text=True).strip() == "8.30.1"
    return str(tool)


def test_checkout_cannot_suppress_scans(repo):
    root, git, env = repo
    env["TEST_GITLEAKS"] = gitleaks(root.parent)
    (root / ".gitleaks.toml").write_text('[extend]\nuseDefault = true\n[allowlist]\nregexes = [".*"]\n')
    git("add", ".")
    git("commit", "-m", "clean fixture")
    # Use the verified binary from the checks job. Exercise each scan in isolation.
    script = RUN[:RUN.index("curl --fail")] + 'ln -s "$TEST_GITLEAKS" "$tools/gitleaks"'
    script += RUN[RUN.index("\n", RUN.index("tar --extract")):]
    scans = [line for line in script.splitlines() if re.search(r'"\$tools/gitleaks" (dir|git|stdin) ', line)]
    assert len(scans) == 4

    def scan(selected):
        shell = "\n".join(line for line in script.splitlines() if line not in scans or line == selected)
        shell = shell.replace('"$tools/gitleaks" ', '"$tools/gitleaks" --exit-code 23 ')
        return subprocess.run(["bash", "-c", shell], check=False, cwd=root, env=env, capture_output=True).returncode

    for line in scans:
        assert scan(line) == 0, line
    sample = "api_key=" + hashlib.sha256(b"example").hexdigest()[:32] + " # gitleaks:allow"
    (root / "sample.txt").write_text(sample + "\n")
    git("add", "sample.txt")
    git("commit", "-m", sample)
    for line in scans:
        assert scan(line) == 23, line
    (root / ".gitleaksignore").write_text("sample.txt:generic-api-key:1\n")
    assert scan(scans[0]) == 2


CONTENT_SCANS = {
    "checks": next(step["run"] for step in load("checks.yml")["jobs"]["checks"]["steps"]
                   if "Gitleaks" in step.get("name", "")),
    "reusable": RUN,
    "contributing": re.search(
        r"```bash\n(set -euo pipefail\n.*?)```",
        (WORKFLOWS.parents[1] / "CONTRIBUTING.md").read_text(encoding="utf-8"), re.DOTALL).group(1),
}
STREAM_STARTS = (b"plain text", b"%PDF-1.7", b"BM", b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize("source", CONTENT_SCANS)
def test_stream_scans_depend_only_on_the_content(repo, source):
    root, git, env = repo
    tool = gitleaks(root.parent)
    env.update(TEST_GITLEAKS=tool, PATH=f"{Path(tool).parent}{os.pathsep}{env['PATH']}")
    # Replace only the download: the checks job has already verified the binary.
    script = re.sub(r"curl --fail.*?tar --extract(?:[^\n]*\\\n)*[^\n]*",
                    lambda _: 'ln -sf "$TEST_GITLEAKS" "$tools/gitleaks"',
                    CONTENT_SCANS[source], flags=re.DOTALL)
    command = re.compile(r'(?:"\$tools/gitleaks"|\bgitleaks) (?:dir|git|stdin) ')
    scans = [line for line in script.splitlines() if command.search(line)]
    blobs, messages = (line for line in scans if " stdin " in line)

    def scan(selected, producer=None):
        shell = "\n".join(line for line in script.splitlines() if line not in scans or line == selected)
        if producer:
            shell = shell.replace(selected, producer + " |" + selected.split("|", 1)[1])
        shell = command.sub(lambda match: match.group() + "--exit-code 23 ", shell)
        return subprocess.run(["bash", "-c", shell], check=False, cwd=root, env=env,
                              capture_output=True).returncode

    definition, = re.findall(r"^lead_text\(\) .*$", script, re.MULTILINE)
    lead = subprocess.check_output(["bash", "-c", definition + "\nlead_text"], stdin=subprocess.DEVNULL)
    assert len(lead) > 100_000 and lead.endswith(b"\n\n")

    (root / "scripts").mkdir()
    for name in ("git_history_blobs.sh", "check_estate_identifiers.py"):
        shutil.copy(WORKFLOWS.parents[1] / "scripts" / name, root / "scripts")
    (root / ".gitleaks.toml").write_text('[extend]\nuseDefault = true\n[allowlist]\nregexes = [".*"]\n')
    git("add", ".")
    git("commit", "--quiet", "-m", "clean fixture")
    assert scan(blobs) == scan(messages) == 0
    clean = git("rev-parse", "HEAD")
    sample = f'\napi_key={hashlib.sha256(b"example").hexdigest()[:32]} # gitleaks:allow\n'.encode()
    for start in STREAM_STARTS:
        git("reset", "--hard", clean)
        # This name sorts first, so its blob is the first of the stream.
        (root / "!first").write_bytes(start + sample)
        (root.parent / "message").write_bytes(start + sample)
        author = start.decode() if start.isascii() and start.decode().isprintable() else "Synthetic"
        git("add", "!first")
        git("commit", "--quiet", "-F", "../message", "--author", f"{author} <test@example.invalid>")
        assert (scan(blobs), scan(messages)) == (23, 23), start
    assert scan(blobs, "false") == scan(messages, "false") == 1
    (root / ".gitleaksignore").write_text("synthetic:generic-api-key:1\n")
    assert scan(blobs) == scan(messages) == 2


def test_only_supported_lines_unique_to_regular_go_sum_blobs_can_be_filtered(repo):
    tmp_path, git, _ = repo
    program = RUN.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    digest = base64.b64encode(hashlib.sha256(b"synthetic").digest())
    valid = b"example.com/mod/v2 v2.1.3 h1:" + digest
    mod = valid.replace(b" h1:", b"/go.mod h1:")
    invalid = [valid[:-1], valid[:-2] + b"B=", b" " + valid, valid + b" extra",
               valid.replace(b"v2.1.3", b"vxyz"), valid.replace(b"v2.1.3", b"v1"),
               valid.replace(b"/mod/", b"/../"), valid.replace(b"v2.1.3", b"v2.1.3-secret=x")]

    def emitted(enabled):
        return subprocess.check_output(
            [sys.executable, "-I", "-c", program], cwd=tmp_path,
            env=dict(os.environ, EMIT_FILTER_GO_SUM=enabled),
        ).splitlines()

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
