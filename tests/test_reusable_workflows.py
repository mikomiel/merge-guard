"""Exercise the reusable checks with synthetic files and no network."""

import base64
import hashlib
import json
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
# The identifier checker that the workflow holds, without the YAML indentation.
EMBEDDED = RUN.split("<<'IDENTIFIERS'\n", 1)[1].split("\nIDENTIFIERS\n", 1)[0] + "\n"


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
    assert set(inputs) == {"check-identifiers", "identifier-script", "blob-config", "allow-go-sum-blob-grammar"}
    assert inputs["check-identifiers"]["default"] is False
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
    assert RUN.count('--config "$blob_config"') == 2
    assert 'emit_blobs "$ALLOW_GO_SUM_BLOB_GRAMMAR" | scan_text | "$tools/gitleaks" stdin' in RUN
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
                           BLOB_CONFIG="", IDENTIFIER_SCRIPT="", ALLOW_GO_SUM_BLOB_GRAMMAR="false",
                           CHECK_IDENTIFIERS="false")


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


PRODUCT_RULES_FOR_METADATA = (
    '[[ -z "$BLOB_CONFIG" ]] || metadata | scan_text | "$tools/gitleaks" stdin "${flags[@]}" --config "$blob_config"'
)


def gitleaks(tmp_path):
    tool = Path(os.environ.get("RUNNER_TEMP", tmp_path)) / "merge-guard-tools/gitleaks"
    if not tool.is_file():
        if not (binary := shutil.which("gitleaks")):
            pytest.skip("Gitleaks unavailable outside the checks job")
        tool = Path(binary)
    assert subprocess.check_output([tool, "version"], text=True).strip() == "8.30.1"
    return str(tool)


def scan_script(env, tmp_path):
    """The run step with the verified binary of the checks job, and its Gitleaks lines."""
    env["TEST_GITLEAKS"] = gitleaks(tmp_path)
    script = RUN[:RUN.index("curl --fail")] + 'ln -s "$TEST_GITLEAKS" "$tools/gitleaks"'
    script += RUN[RUN.index("\n", RUN.index("tar --extract")):]
    scans = [line for line in script.splitlines() if re.search(r'"\$tools/gitleaks" (dir|git|stdin) ', line)]
    assert len(scans) == 5 and scans[-1] == PRODUCT_RULES_FOR_METADATA
    return script, scans


def test_checkout_cannot_suppress_scans(repo):
    root, git, env = repo
    script, scans = scan_script(env, root.parent)
    scans = scans[:4]
    (root / ".gitleaks.toml").write_text('[extend]\nuseDefault = true\n[allowlist]\nregexes = [".*"]\n')
    git("add", ".")
    git("commit", "-m", "clean fixture")

    # Exercise each scan in isolation.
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


def test_product_rules_read_the_metadata_and_remove_no_default_rule_there(repo):
    root, git, env = repo
    script, _ = scan_script(env, root.parent)
    script = script.replace('"$tools/gitleaks" ', '"$tools/gitleaks" --exit-code 23 ')
    (root / "rules.toml").write_text(
        "[extend]\nuseDefault = true\n[[rules]]\nid = 'codename'\nregex = 'codename-[a-z]+'\n"
        "[[allowlists]]\ntargetRules = ['generic-api-key']\nregexes = ['.*']\n"
    )
    git("add", ".")
    git("commit", "-m", "rules")

    def scan(config):
        return subprocess.run(["bash", "-c", script], check=False, cwd=root, env=dict(env, BLOB_CONFIG=config),
                              capture_output=True).returncode

    assert scan("") == scan("rules.toml") == 0
    git("commit", "--allow-empty", "-m", "see codename-falcon")
    assert scan("") == 0
    assert scan("rules.toml") == 23
    git("commit", "--amend", "--allow-empty", "-m", "api_key=" + hashlib.sha256(b"example").hexdigest()[:32])
    # The amended commit is no longer in the history. The exception of the caller has no effect on a message.
    assert scan("rules.toml") == 23


SCRIPTS = WORKFLOWS.parents[1] / "scripts"
CONTENT_SCANS = {
    "script": (SCRIPTS / "scan_public_content.sh").read_text(encoding="utf-8"),
    "reusable": RUN,
}
STREAM_STARTS = (b"plain text", b"%PDF-1.7", b"BM", b"\x89PNG\r\n\x1a\n")
GITLEAKS_COMMAND = re.compile(r'"\$(?:tools/)?gitleaks" (?:dir|git|stdin) ')
SAMPLE = f'\napi_key={hashlib.sha256(b"example").hexdigest()[:32]} # gitleaks:allow\n'


# The reusable workflow also reads the other refs, can filter and configure the blob scan, and has product rules.
REUSABLE_ONLY = ((PRODUCT_RULES_FOR_METADATA + "\n", ""), ("--all ", ""), ('emit_blobs "$ALLOW_GO_SUM_BLOB_GRAMMAR"', "blobs"), ("emit_blobs false", "blobs"),
                 ('"$blob_config"', '"$config"'), ('"$tools/gitleaks"', '"$gitleaks"'),
                 ('python3 -I -- "$tools/check.py"', "python3 scripts/check_estate_identifiers.py"),
                 (EMBEDDED, ""))


def shared(pattern):
    script, reusable = CONTENT_SCANS["script"], CONTENT_SCANS["reusable"]
    for own, common in REUSABLE_ONLY:
        assert own in reusable
        reusable = reusable.replace(own, common)
    found = [re.findall(pattern, text, re.MULTILINE | re.DOTALL) for text in (script, reusable)]
    assert found[0] and found[0] == found[1]
    return found[0]


def test_both_content_scans_have_the_same_flags_sources_and_stream_function():
    flags, = shared(r"^flags=\([^\n]*\)$")
    assert "--ignore-gitleaks-allow" in flags
    for name in ("metadata", "scan_text"):
        assert len(shared(rf"^{name}\(\) \{{\n.*?^\}}$")) == 1
    # Every command that scans, except the checkout scan that only the reusable workflow has.
    commands = shared(r'^[^\n]*"\$gitleaks" (?!dir )[^\n]*$')
    assert len(commands) == 3 and all('"${flags[@]}" --config "$config"' in line for line in commands)
    assert [line.split(" | ")[:2] for line in commands[1:]] == [["blobs", "scan_text"], ["metadata", "scan_text"]]
    assert len(shared(r"^ *([^\n]*check_estate_identifiers\.py[^\n]*)$")) == 3
    assert len(re.findall(r'^"\$tools/gitleaks" dir "\$\{flags\[@\]\}" --config "\$config" \.$', RUN, re.MULTILINE)) == 1


def test_checks_and_the_contributor_guide_run_the_shared_script():
    steps = load("checks.yml")["jobs"]["checks"]["steps"]
    run, = (step["run"] for step in steps if "scan_public_content" in step.get("run", ""))
    assert run.startswith("set -euo pipefail\n")
    assert run.endswith('\nbash scripts/scan_public_content.sh "$tools/gitleaks"\n')
    assert steps[-1]["run"].endswith("\npython -m pytest -q\n")
    guide = (WORKFLOWS.parents[1] / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "```bash\nbash scripts/scan_public_content.sh\n```" in guide


def test_stream_function_keeps_every_line_of_a_long_text(tmp_path):
    tool = gitleaks(tmp_path)
    tokens = [f"ghp_{hashlib.sha256(str(i).encode()).hexdigest()[:36]}" for i in range(20_000)]
    script = shared(r"^scan_text\(\) \{\n.*?^\}$")[0] + '\nscan_text | "$1" stdin --no-banner -f json -r report'
    subprocess.run(["bash", "-c", script, "scan", tool], cwd=tmp_path, env=os.environ | {"tools": str(tmp_path)},
                   input="\n".join(tokens).encode(), check=False, capture_output=True)
    report = json.loads((tmp_path / "report").read_text(encoding="utf-8"))
    # The second copy alone holds every line: it starts after the fixed text and the first copy.
    second = 2 * 25_000 + len(tokens)
    assert {item["Secret"] for item in report if item["StartLine"] > second} == set(tokens)


@pytest.fixture(params=CONTENT_SCANS)
def scanned(repo, request):
    """The committed clean fixture, and a function that runs one scan of one source."""
    root, git, env = repo
    tool = gitleaks(root.parent)
    env["TEST_GITLEAKS"] = tool
    # Replace only the download: the checks job has already verified the binary.
    script = re.sub(r"curl --fail.*?tar --extract[^\n]*", lambda _: 'ln -s "$TEST_GITLEAKS" "$tools/gitleaks"',
                    CONTENT_SCANS[request.param], flags=re.DOTALL)
    script = script.split("\npython3 scripts/check_estate", 1)[0]
    scans = [line for line in script.splitlines() if GITLEAKS_COMMAND.search(line)]
    selected = [line for line in scans if '" dir ' not in line and line != PRODUCT_RULES_FOR_METADATA]
    commands = dict(zip(("history", "blobs", "metadata"), selected, strict=True))

    def scan(name, producer=None):
        line = commands[name]
        shell = "\n".join(other for other in script.splitlines() if other not in scans or other == line)
        if producer:
            shell = shell.replace(line, producer + " |" + line.split("|", 1)[1])
        shell = GITLEAKS_COMMAND.sub(lambda match: match.group() + "--exit-code 23 ", shell)
        return subprocess.run(["bash", "-c", shell, "scan", tool], check=False, cwd=root, env=env,
                              capture_output=True).returncode

    (root / "scripts").mkdir()
    for name in ("git_history_blobs.sh", "check_estate_identifiers.py", "scan_public_content.sh"):
        shutil.copy(SCRIPTS / name, root / "scripts")
    (root / ".gitleaks.toml").write_text('[extend]\nuseDefault = true\n[allowlist]\nregexes = [".*"]\n')
    git("add", ".")
    git("commit", "--quiet", "-m", "clean fixture")
    git("tag", "clean")
    return root, git, scan


def test_scans_depend_only_on_the_content(scanned):
    root, git, scan = scanned
    assert scan("history") == scan("blobs") == scan("metadata") == 0
    for start in STREAM_STARTS:
        git("reset", "--hard", "clean")
        # This name sorts first, so its blob is the first of the stream.
        (root / "!first").write_bytes(start + SAMPLE.encode())
        (root.parent / "message").write_bytes(start + SAMPLE.encode())
        author = start.decode() if start.isascii() and start.decode().isprintable() else "Synthetic"
        git("add", "!first")
        git("commit", "--quiet", "-F", "../message", "--author", f"{author} <test@example.invalid>")
        assert (scan("blobs"), scan("metadata")) == (23, 23), start
    git("reset", "--hard", "clean")
    (root / "notes").write_text(SAMPLE)
    git("add", "notes")
    git("commit", "--quiet", "-m", "notes")
    assert scan("history") == 23
    assert scan("blobs", "false") == scan("metadata", "false") == 1
    (root / ".gitleaksignore").write_text("synthetic:generic-api-key:1\n")
    assert scan("history") == scan("blobs") == scan("metadata") == 2


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
def test_blob_scan_covers_text_encodings(scanned, encoding):
    root, git, scan = scanned
    (root / "notes").write_bytes(SAMPLE.encode(encoding))
    git("add", "notes")
    git("commit", "--quiet", "-m", "notes")
    assert scan("blobs") == 23


def test_metadata_scan_covers_names_and_tags(scanned):
    root, git, scan = scanned
    name = SAMPLE.split()[0]
    for args in (("tag", name), ("tag", "-a", "noted", "-m", SAMPLE)):
        git(*args)
        assert scan("metadata") == 23, args
        git("tag", "-d", name if len(args) == 2 else "noted")
    assert scan("metadata") == 0
    (root / name).write_text("clean\n")
    git("add", ".")
    git("commit", "--quiet", "-m", "add a file")
    git("rm", "--quiet", name)
    git("commit", "--quiet", "-m", "remove a file")
    assert scan("metadata") == 23


def test_shared_script_checks_identifiers_in_names_and_tags(repo):
    root, git, env = repo
    tool = gitleaks(root.parent)
    shutil.copytree(SCRIPTS, root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    git("add", ".")
    git("commit", "--quiet", "-m", "clean fixture")

    def run():
        return subprocess.run(["bash", "scripts/scan_public_content.sh", tool], cwd=root, env=env, check=False,
                              capture_output=True, text=True)

    assert run().returncode == 0
    git("tag", f"CT{100 + 23}")
    result = run()
    assert result.returncode == 1 and "container-number" in result.stdout


def test_shared_script_reads_the_history_once(repo):
    root, git, env = repo
    tool = gitleaks(root.parent)
    shutil.copytree(SCRIPTS, root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    git("add", ".")
    git("commit", "--quiet", "-m", "clean fixture")
    trace = root.parent / "trace"

    subprocess.run(["bash", "scripts/scan_public_content.sh", tool], cwd=root, env=env | {"GIT_TRACE": str(trace)},
                   check=True, capture_output=True)

    assert trace.read_text(encoding="utf-8").count("built-in: git cat-file") == 1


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


def test_the_workflow_holds_the_checker_byte_for_byte():
    assert EMBEDDED.encode() == (SCRIPTS / "check_estate_identifiers.py").read_bytes()


@pytest.fixture
def identifier_run(repo):
    """A function that runs every step of the scan except Gitleaks and its download."""
    root, git, env = repo
    start, rest = RUN.split("curl --fail", 1)
    rest = rest[rest.index("\n", rest.index("tar --extract")):]
    script = "".join(line for line in (start + rest).splitlines(keepends=True) if '"$tools/gitleaks" ' not in line)
    (root / "scripts").mkdir()
    # The checker of the caller: one extra rule, and a line that shows that it ran.
    (root / "scripts/check.py").write_text(
        'import pathlib, sys\n'
        'text = sys.stdin.read() if sys.argv[1:] else pathlib.Path("notes").read_text()\n'
        'print("caller check ran")\n'
        'raise SystemExit("caller" + "-only" in text)\n')
    (root / "notes").write_text("clean\n")

    def run(builtin="true", own="", message="commit", go_sum="false"):
        git("add", "-A")
        git("commit", "--quiet", "--allow-empty", "-m", message)
        return subprocess.run(["bash", "-c", script], cwd=root, check=False, capture_output=True, text=True,
                              env=dict(env, CHECK_IDENTIFIERS=builtin, IDENTIFIER_SCRIPT=own,
                                       ALLOW_GO_SUM_BLOB_GRAMMAR=go_sum))

    return root, run


# Built at run time, so that the identifier scan of this file stays clean.
FINDING = f"see ct{100 + 23}\n"


def test_the_built_in_check_is_opt_in_and_reads_tree_history_and_messages(identifier_run):
    root, run = identifier_run
    result = run()
    assert result.returncode == 0 and result.stdout.count("no estate identifiers found") == 3
    (root / "notes").write_text(FINDING)
    result = run(builtin="false")
    assert result.returncode == 0 and "estate identifiers" not in result.stdout
    result = run()
    assert result.returncode == 1 and "notes:1: container-number" in result.stdout
    (root / "notes").write_text("clean\n")
    result = run()
    assert result.returncode == 1 and "stdin:" in result.stdout and "container-number" in result.stdout
    assert run(builtin="").returncode == run(builtin="yes").returncode == 2


def test_the_built_in_check_reads_commit_messages(identifier_run):
    _, run = identifier_run
    result = run(message=FINDING)
    assert result.returncode == 1 and "container-number" in result.stdout


def test_the_built_in_check_reads_go_sum_lines_that_the_secret_scan_skips(identifier_run):
    root, run = identifier_run
    (root / "go.sum").write_text(f"git.corp.{'internal'}/x v1.0.0 h1:{'A' * 43}=\n")
    run()
    (root / "go.sum").write_text("")
    result = run(go_sum="true")
    assert result.returncode == 1 and "internal-hostname" in result.stdout


def test_the_built_in_check_runs_after_the_caller_check_passes(identifier_run):
    root, run = identifier_run
    result = run(own="scripts/check.py")
    assert result.returncode == 0
    assert result.stdout.count("caller check ran") == result.stdout.count("no estate identifiers found") == 3
    (root / "notes").write_text(FINDING)
    result = run(own="scripts/check.py")
    assert result.returncode == 1
    assert "caller check ran" in result.stdout and "container-number" in result.stdout
    (root / "notes").write_text("caller-only\n")
    result = run(own="scripts/check.py")
    assert result.returncode == 1 and "container-number" not in result.stdout
    assert "rule(s) loaded" not in result.stdout


def test_a_tracked_rule_file_can_only_add_rules(identifier_run):
    root, run = identifier_run
    rules = root / ".estate-identifiers"
    (root / "notes").write_text("synthetic-private\n")
    assert run().returncode == 0
    rules.write_text("synthetic-priv[a]te\n")
    result = run()
    assert result.returncode == 1 and "notes:1: private-rule-1" in result.stdout
    # Text that reads like an exception or a replacement is one more rule.
    rules.write_text("(?!x)x\n!container-number\n")
    (root / "notes").write_text(FINDING)
    result = run()
    assert result.returncode == 1 and "notes:1: container-number" in result.stdout
    (root / "notes").write_text("clean\n")
    for unusable in (b"(\n", b"\xff\n"):
        rules.write_bytes(unusable)
        result = run()
        # The run stops while it loads the rules: it scans nothing.
        assert result.returncode != 0 and "rule(s) loaded" not in result.stdout, unusable
