"""Pull requests from forks are data: `scripts/fork_scan.py` and its workflow."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("fork_scan", ROOT / "scripts" / "fork_scan.py")
fork_scan = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fork_scan)

REPO = "octo-org/example-app"
SECRET = f'api_key = "{hashlib.sha256(b"example").hexdigest()[:32]}"  # gitleaks:allow\n'


@pytest.fixture
def forge(monkeypatch, tmp_path):
    """A fake API: `answers` holds the lists, `sent` the statuses that were written."""

    class Forge:
        def __init__(self):
            self.pulls, self.statuses, self.jobs, self.sent = [], {}, {}, {}

        def api(self, path, body=None):
            if body is not None:
                self.sent[path.removeprefix("statuses/")] = body
                return {}
            page = int(path.rpartition("page=")[2])
            if path.startswith("pulls?"):
                return self.pulls[100 * (page - 1):100 * page]
            if path.startswith("actions/runs/7/jobs?"):
                return self.jobs
            found = self.statuses.get(path.split("/")[1], [])
            return {"statuses": found, "total_count": len(found)}

    fake = Forge()
    monkeypatch.setattr(fork_scan, "api", fake.api)
    for name, value in {"GITHUB_REPOSITORY": REPO, "GITHUB_RUN_ID": "7",
                        "GITHUB_SERVER_URL": "https://github.com",
                        "GITHUB_OUTPUT": str(tmp_path / "output")}.items():
        monkeypatch.setenv(name, value)
    fake.targets = lambda: json.loads((tmp_path / "output").read_text().partition("=")[2])
    return fake


def pull(number, repo="someone/example-app", head=None):
    return {"number": number, "base": {"sha": "b" * 40},
            "head": {"sha": head or f"{number:040x}", "repo": repo and {"full_name": repo}}}


def status(state, context="fork scan"):
    return {"context": context, "state": state}


def test_find_lists_the_forks_without_a_final_status(forge):
    forge.pulls = [pull(1, REPO), pull(2), pull(3, None), pull(4), pull(5), pull(6),
                   pull(7, head=f"{1:040x}")]
    forge.statuses = {f"{4:040x}": [status("success", "review"), status("failure")],
                      f"{5:040x}": [status("pending")], f"{6:040x}": [status("success", "review")]}
    assert fork_scan.main(["find", ""]) == 0
    assert forge.targets() == [{"number": n, "head": f"{n:040x}", "base": "b" * 40}
                               for n in (2, 3, 5, 6)]


def test_find_scans_a_requested_number_again_and_first(forge):
    forge.pulls = [pull(1, REPO), pull(2), pull(4)]
    forge.statuses = {f"{4:040x}": [status("failure")]}
    assert fork_scan.main(["find", "4"]) == 0
    assert [target["number"] for target in forge.targets()] == [4, 2]
    for refused in ("1", "9", "4; id", "-1"):
        assert fork_scan.main(["find", refused]) == 2


def test_find_takes_the_oldest_and_counts_the_rest(forge, capsys):
    forge.pulls = [pull(number) for number in range(1, 105)]
    assert fork_scan.main(["find", ""]) == 0
    assert [target["number"] for target in forge.targets()] == [1, 2, 3, 4, 5]
    assert "99 left" in capsys.readouterr().out


@pytest.mark.parametrize("pulls", [
    [pull(number) for number in range(1, 1001)],  # No page shows the end.
    [pull(1), {"number": 2}],
    [pull(1), pull(2, head="main")],
    {"message": "error"},
])
def test_find_refuses_a_list_that_it_cannot_read_completely(forge, monkeypatch, pulls):
    forge.pulls = pulls
    if isinstance(pulls, dict):
        monkeypatch.setattr(fork_scan, "api", lambda path: pulls)
    assert fork_scan.main(["find", ""]) == 2
    with pytest.raises(FileNotFoundError):
        forge.targets()


@pytest.mark.parametrize("caller", ["", "fork scan / "])
def test_publish_maps_each_conclusion_and_a_missing_job(forge, caller):
    conclusions = {1: "success", 2: "failure", 3: "cancelled", 4: None, 6: "success", 7: "failure"}
    jobs = [{"name": caller + name.format(number), "conclusion": value}
            for number, value in conclusions.items()
            for name in ("scan #{}", "codeql #{} actions", "codeql #{} python",
                         "codeql #{} javascript")]
    forge.jobs = {"total_count": len(jobs), "jobs": jobs}
    targets = [{"number": n, "head": f"{min(n, 6):040x}", "base": "b" * 40} for n in range(1, 8)]
    assert fork_scan.main(["publish", json.dumps(targets)]) == 0
    assert [forge.sent[f"{n:040x}"]["state"] for n in range(1, 7)] == [
        "success", "failure", "error", "error", "error", "failure"]
    assert forge.sent[f"{1:040x}"] | {"description": ""} == {
        "state": "success", "context": "fork scan", "description": "",
        "target_url": f"https://github.com/{REPO}/actions/runs/7"}
    for value, state in (("failure", "failure"), ("cancelled", "error"), (None, "error")):
        jobs[2]["conclusion"] = value
        assert fork_scan.main(["publish", json.dumps(targets[:1])]) == 0
        assert forge.sent[f"{1:040x}"]["state"] == state
    assert all(len(text) <= 140 for text in fork_scan.DESCRIPTIONS.values())  # GitHub's limit
    forge.jobs["total_count"], forge.sent = 99, {}
    assert fork_scan.main(["publish", json.dumps(targets)]) == 2 and not forge.sent


class Pull:
    """A synthetic forge repository with one pull request, and its bare copy."""

    def __init__(self, tmp_path):
        self.source, self.repo = tmp_path / "source", tmp_path / "pull.git"
        self.candidate, self.sarif = tmp_path / "pull/candidate", tmp_path / "sarif"
        self.source.mkdir()
        self.sarif.mkdir()
        self.git("init", "--quiet", "--initial-branch=main")
        (self.source / "old.py").write_text("".join(f"old = {n}\n" for n in range(20)))
        self.base = self.commit("base")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        return subprocess.run(
            ["git", "-c", "user.name=a", "-c", "user.email=a@example.com", *args], check=True,
            cwd=self.source, env=env, capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        self.git("add", "--all", "--force")
        self.git("commit", "--quiet", "--allow-empty", "--message", message)
        return self.git("rev-parse", "HEAD")

    def fetch(self, head):
        self.head = head
        self.git("update-ref", "refs/pull/3/head", "HEAD")
        return fork_scan.main(["fetch", "3", head, self.base, str(self.source), str(self.repo)])

    def scan(self, command, *last):
        return fork_scan.main([command, str(self.repo), self.base, self.head, *map(str, last)])

    def files(self):
        assert self.fetch(self.commit("change")) == 0
        return self.scan("files", self.candidate)


@pytest.fixture
def change(tmp_path, forge):
    return Pull(tmp_path)


def test_fetch_gives_the_merge_base_and_no_file(change, tmp_path):
    fork = change.commit("start")
    change.git("checkout", "--quiet", "-b", "later")
    change.base, before = change.commit("later"), fork
    change.git("checkout", "--quiet", "main")
    (change.source / "a.py").write_text("a = 1\n")
    assert change.fetch(change.commit("change")) == 0
    assert (tmp_path / "output").read_text() == f"merge-base={before}\n"
    assert not list(change.repo.rglob("a.py"))


def test_fetch_refuses_a_head_that_moved(change, capsys):
    first = change.commit("first")
    change.commit("second")
    assert change.fetch(first) == 2
    assert "head moved" in capsys.readouterr().out


def test_files_are_exact_and_no_link_is_followed(change, capsys):
    source = change.source
    (source / ".gitattributes").write_text("hidden.py export-ignore\n*.txt text eol=crlf ident\n")
    (source / "hidden.py").write_text("hidden = 1\n")
    (source / "a.txt").write_bytes(b"$Id$\n")
    (source / "link").symlink_to("/etc/hostname")
    change.commit("files")
    change.git("update-index", "--add", "--cacheinfo", f"160000,{'c' * 40},module")
    change.git("commit", "--quiet", "--message", "module")
    assert change.fetch(change.git("rev-parse", "HEAD")) == 0
    assert change.scan("files", change.candidate) == 0
    written = {p.name: p.read_bytes() for p in change.candidate.iterdir()}
    assert written["hidden.py"] == b"hidden = 1\n" and written["a.txt"] == b"$Id$\n"
    assert written["link"] == b"/etc/hostname" and not (change.candidate / "link").is_symlink()
    assert "module" not in written and ".git" not in written
    assert "submodule, not fetched: module" in capsys.readouterr().out


@pytest.mark.parametrize("name, languages", [
    ("a.md", "actions"), ("a.PY", "actions python"), ("a.mts", "actions javascript"),
    ("tsconfig_reader.py", "actions python")])
def test_files_names_the_languages_and_leaves_tsconfig_out(change, forge, name, languages):
    (change.source / name).write_text("")
    (change.source / "tsconfig.build.json").write_text("{}")
    (change.source / "old.py").unlink()
    assert change.files() == 0
    assert {path.name for path in change.candidate.iterdir()} == {name}
    output = Path(os.environ["GITHUB_OUTPUT"]).read_text()
    assert f"languages={languages}\n" in output


def test_output_holds_no_command_and_no_escape(capsys):
    fork_scan.show("::error::a\n::error::b\r\x1b[31m ##[add-mask]c \u202e")
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and out.isascii() and out.rstrip("\n").isprintable()
    assert not out.lstrip().startswith("::") and "##[" not in out


@pytest.fixture
def gitleaks(tmp_path):
    tool = Path(os.environ.get("RUNNER_TEMP", tmp_path)) / "merge-guard-tools/gitleaks"
    found = str(tool) if tool.is_file() else shutil.which("gitleaks")
    if not found:
        pytest.skip("Gitleaks is not installed")
    return found


def test_secret_scan_reads_no_setting_of_the_pull_request(
        change, gitleaks, capsys, monkeypatch):
    (change.source / ".gitleaks.toml").write_text('[allowlist]\nregexes = [".*"]\n')
    (change.source / ".gitleaksignore").write_text("a.py:generic-api-key:2\n")
    monkeypatch.chdir(change.source)
    (change.source / ".gitattributes").write_text("* -diff binary\n")
    assert change.fetch(change.commit("clean")) == 0
    assert change.scan("secrets", gitleaks) == 0
    shutil.rmtree(change.repo)
    (change.source / "a.py").write_text("x = 1\n" + SECRET)
    change.commit("add")
    (change.source / "a.py").unlink()
    assert change.fetch(change.commit("remove")) == 0
    assert change.scan("secrets", gitleaks) == 1
    out = capsys.readouterr().out
    assert "(generic-api-key): a.py:2 in commit" in out and "(generic-api-key): a.py\n" in out
    assert SECRET[11:43] not in out


@pytest.mark.parametrize("place", ["binary", "utf-16", "message", "vendored", "merge"])
def test_secret_scan_reads_what_a_diff_leaves_out(change, gitleaks, place, capsys):
    message = "change"
    if place == "binary":
        (change.source / "a.dat").write_bytes(b"%PDF-1.7\n\0\xff\n" + SECRET.encode())
    elif place == "utf-16":
        (change.source / "a.txt").write_bytes(b"\xff\xfe" + SECRET.encode("utf-16-le"))
    elif place == "message":
        message = SECRET
    elif place == "vendored":
        (change.source / "node_modules").mkdir()
        (change.source / "node_modules/a.js").write_text(SECRET)
    else:
        change.git("checkout", "--quiet", "-b", "side")
        change.commit("side")
        change.git("checkout", "--quiet", "main")
        change.commit("main")
        change.git("merge", "--quiet", "--no-commit", "--no-ff", "side")
        (change.source / "a.py").write_text(SECRET)
    assert change.fetch(change.commit(message)) == 0
    assert change.scan("secrets", gitleaks) == 1
    # A place in a commit comes from the first scan, any other one from the second.
    out = capsys.readouterr().out
    assert ("in commit" in out) == (place in ("binary", "merge"))
    assert re.search(r"\): (a\.\w+|a commit message.*|node_modules/a\.js)\n", out)


def test_secret_scan_is_an_error_without_a_commit_or_a_working_tool(change, gitleaks, tmp_path):
    before = change.base
    assert change.fetch(change.commit("change")) == 0
    for number, code in enumerate(("exit 0", "exit 1", "exit 42")):
        tool = tmp_path / f"tool{number}"
        tool.write_text(f"#!/bin/sh\n{code}\n")
        tool.chmod(0o755)
        assert change.scan("secrets", tool) == 2
    assert change.scan("secrets", gitleaks) == 0
    change.head = before
    assert change.scan("secrets", gitleaks) == 2


def sarif(path, severity, level=None, default="warning", line=4, **more):
    properties = {} if severity is None else {"security-severity": severity}
    rule = {"id": "r", "properties": properties, "defaultConfiguration": {"level": default}}
    result = {"ruleId": "r", "locations": [{"physicalLocation": {
        "artifactLocation": {"uri": path}, "region": {"startLine": line}}}], **more}
    if level:
        result["level"] = level
    return {"runs": [{"tool": {"driver": {}, "extensions": [{"rules": [rule]}]},
                      "results": [result]}]}


@pytest.mark.parametrize("report, code", [
    (sarif("new%20file.py", "7.0"), 1),
    (sarif("new%20file.py", "6.9"), 0),
    (sarif("new%20file.py", None, "error"), 1),
    (sarif("new%20file.py", "1.0", default="error"), 1),
    (sarif("new%20file.py", None), 0),
    (sarif("old.py", "9.8", "error"), 0),
    (sarif("%FF.py", "9.8"), 1),
    ({"runs": []}, 2),
    ({}, 2),
    (None, 2),
])
def test_findings_need_a_strong_result_in_a_changed_file(change, report, code, capsys):
    (change.source / "new file.py").write_text("new = 1\n" * 4)
    (change.source / os.fsdecode(b"\xff.py")).write_text("new = 1\n" * 4)
    assert change.files() == 0
    if report is not None:
        (change.sarif / "actions.sarif").write_text(json.dumps(report))
    assert change.scan("findings", change.sarif, "actions") == code
    assert ("r: new file.py:4" in capsys.readouterr().out) == ("new%20file" in str(report))


def step(path, line):
    return {"physicalLocation": {"artifactLocation": {"uri": path},
                                 "region": {"startLine": line}}}


def flow(*steps):
    return {"codeFlows": [{"threadFlows": [{"locations": [{"location": s} for s in steps]}]}]}


@pytest.mark.parametrize("report, code", [
    (sarif("old.py", "9.8", line=4), 0),
    (sarif("old.py", "9.8", line=5), 1),
    (sarif("old.py", "9.8", line=6), 0),
    (sarif("old.py", "9.8", line=10), 1),  # line 11 of the base is gone
    (sarif("old.py", "9.8", line=11), 1),
    (sarif("old.py", "9.8", line=12), 0),
    (sarif("same.py", "9.8", **flow(step("same.py", 1), step("old.py", 5))), 1),
    (sarif("old.py", "9.8", **flow(step("old.py", 1), step("file:///lib.py", 5))), 0),
    (sarif("old.py", "9.8", relatedLocations=[step("old.py", 5)]), 1),
    (sarif("old.py", "9.8", relatedLocations=[
        {"physicalLocation": {"artifactLocation": {"uri": "old.py"}}}]), 1),
    (sarif("old.py", "6.9", line=5), 0),
])
def test_only_a_result_that_touches_a_changed_line_is_red(change, report, code, capsys):
    (change.source / "same.py").write_text("same = 1\n" * 9)
    change.base = change.commit("base 2")
    lines = (change.source / "old.py").read_text().splitlines(True)
    lines[4] = "new = 1\n"
    del lines[10]
    (change.source / "old.py").write_text("".join(lines))
    # Attributes of the pull request do not hide a change.
    (change.source / ".gitattributes").write_text("*.py binary\n")
    assert change.files() == 0
    (change.sarif / "actions.sarif").write_text(json.dumps(report))
    assert change.scan("findings", change.sarif, "actions") == code
    out = capsys.readouterr().out
    assert f"{code} finding(s) that need a decision" in out
    assert ("1 result(s) that touch no changed line" in out) != ("(warning, security" in out)


@pytest.mark.parametrize("data", ["# a\u2028# b\n", "# a\r# b\n", "# a\f\n", b"# \xff\n"])
def test_a_file_whose_lines_can_be_counted_in_two_ways_counts_as_changed(change, data):
    data = data if isinstance(data, bytes) else data.encode()
    (change.source / "old.py").write_bytes(data + b"old = 1\n" * 20)
    assert change.files() == 0
    (change.sarif / "actions.sarif").write_text(json.dumps(sarif("old.py", "9.8", line=15)))
    assert change.scan("findings", change.sarif, "actions") == 1


def test_findings_name_the_changed_code_that_codeql_did_not_read(change, capsys):
    for name in ("read.py", "partly.py", "unread.py", "other.txt"):
        (change.source / name).write_text("new = 1\n" * 4)
    assert change.files() == 0
    report = sarif("candidate/read.py", "9.8")
    report["runs"][0]["invocations"] = [{"toolExecutionNotifications": [
        {"descriptor": {"id": kind}, "locations": [
            {"physicalLocation": {"artifactLocation": {"uri": f"candidate/{name}.py"}}}]}
        for kind, name in (("py/diagnostics/successfully-extracted-files", "read"),
                           ("py/diagnostics/successfully-extracted-files", "partly"),
                           ("py/diagnostics/syntax-error", "partly"),
                           ("py/baseline/expected-extracted-files", "read"),
                           ("cli/expected-extracted-files/python", "read"),
                           ("cli/expected-extracted-files/python", "unread"))]}]
    (change.sarif / "python.sarif").write_text(json.dumps(report))
    assert change.scan("findings", change.sarif, "python") == 1
    out = capsys.readouterr().out
    assert "r: read.py:4" in out and "did not read 2 of 3 changed python file(s)" in out
    assert "completely: partly.py" in out and "completely: unread.py" in out
    (change.sarif / "python.sarif").write_text(json.dumps(sarif("read.py", "9.8")))
    assert change.scan("findings", change.sarif, "python") == 2


def test_the_workflow_keeps_the_pull_request_away_from_write_access():
    text = (ROOT / ".github/workflows/fork-scan.yml").read_text(encoding="utf-8")
    document = yaml.safe_load(text)
    assert set(document[True]) == {
        "schedule", "workflow_call", "workflow_dispatch", "workflow_run"}
    assert (document[True]["workflow_call"]["inputs"]
            == document[True]["workflow_dispatch"]["inputs"])
    assert document["permissions"] == {} and "secrets." not in text
    assert document["cache-mode"] == "none"
    jobs = document["jobs"]
    assert {name: job["permissions"] for name, job in jobs.items()} == {
        "find": {"contents": "read", "pull-requests": "read", "statuses": "read"},
        "scan": {"contents": "read"}, "codeql": {"contents": "read"},
        "publish": {"contents": "read", "actions": "read", "statuses": "write"}}
    assert jobs["scan"]["name"] == "scan #${{ matrix.target.number }}"
    assert jobs["codeql"]["name"] == "codeql #${{ matrix.target.number }} ${{ matrix.language }}"
    assert jobs["codeql"]["strategy"]["matrix"]["language"] == ["actions", *fork_scan.CODE]
    assert jobs["publish"]["needs"] == ["find", "scan", "codeql"]
    assert jobs["find"]["if"] == (
        "github.event_name != 'workflow_dispatch' "
        "|| github.ref == format('refs/heads/{0}', github.event.repository.default_branch)")
    assert "needs.find.result == 'success'" in jobs["publish"]["if"]
    for name, job in jobs.items():
        assert name == "find" or "find" in job["needs"]
        for step in job["steps"]:
            assert "${{" not in step.get("run", "") and "continue-on-error" not in step
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"])
            if step.get("uses", "").startswith("actions/checkout@"):
                # The scripts come from the commit of the workflow, also for a caller.
                assert step["with"] == {
                    "repository": "${{ job.workflow_repository }}",
                    "ref": "${{ job.workflow_sha }}", "persist-credentials": False}
        assert ("github.token" in str(job)) == (name not in ("scan", "codeql"))
    assert not re.search(r"\buses: \S+@[0-9a-f]{40}(?!\s+# v\d)", text)
    steps = {step.get("uses", "").partition("@")[0]: step for step in
             jobs["scan"]["steps"] + jobs["codeql"]["steps"]}
    init = steps["github/codeql-action/init"]["with"]
    assert init["trap-caching"] is False and "config-file" not in init and "build-mode" not in init
    # The Python extractor starts Python in the source directory: only `pull` is safe.
    assert init["source-root"] == "${{ matrix.language == 'actions' && 'pull/candidate' || 'pull' }}"
    files = next(step for step in jobs["codeql"]["steps"] if step.get("id") == "files")
    assert files["run"].endswith('"$GITHUB_WORKSPACE/pull/candidate"')
    assert jobs["codeql"]["env"]["CODEQL_OVERLAY_DATABASE_MODE"] == "none"
    analyze = steps["github/codeql-action/analyze"]["with"]
    assert (analyze["upload"], analyze["upload-database"]) == ("never", False)
    assert "config-file" not in steps["actions/dependency-review-action"]["with"]


def test_the_example_gives_the_workflow_the_permissions_that_it_needs():
    called = yaml.safe_load((ROOT / ".github/workflows/fork-scan.yml").read_text(encoding="utf-8"))
    example = yaml.safe_load((ROOT / "examples/fork-scan.yml").read_text(encoding="utf-8"))
    needed = {}
    for job in called["jobs"].values():
        for scope, access in job["permissions"].items():
            needed[scope] = max(access, needed.get(scope, ""))  # "write" sorts after "read"
    job, = example["jobs"].values()
    assert job["permissions"] == needed and example["permissions"] == {}
    assert job["cache-mode"] == "none" and "secrets" not in job
    assert job["uses"].startswith("mikomiel/merge-guard/.github/workflows/fork-scan.yml@")
    assert set(example[True]) == set(called[True]) - {"workflow_call"}
    # The same group here and in the called workflow would wait for itself.
    assert "concurrency" not in example and "concurrency" not in job
