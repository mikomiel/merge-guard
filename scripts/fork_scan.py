"""List pull requests from forks, fetch them as data, and publish the scan results.

`.github/workflows/fork-scan.yml` runs the subcommands; `docs/trusted-relay.md`
describes them. Nothing here runs, imports or checks out a file of a pull request.

Exit status: 0, 1 for a finding, or 2 for a scan, a read or a write that did not complete.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

CONTEXT = "fork scan"
MAX_TARGETS = 5
MAX_PAGES = 10
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
LEAKS = 42
# The files that need CodeQL and are counted when it did not read them.
CODE = {"python": (".py", ".pyw"),
        "javascript": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")}
SHA = re.compile(r"[0-9a-f]{40}")
HUNK = re.compile(rb"^@@ -[0-9,]+ \+([0-9]+)(?:,([0-9]+))? @@", re.MULTILINE)
OTHER_LINE_ENDS = re.compile("\r(?!\n)|[\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")
DESCRIPTIONS = {
    "success": ("No strong finding. This is not a review: weaker findings and unread code are "
                "possible, open the run"),
    "failure": "Findings, or a scanner that failed: open the run",
    "error": "The scan did not finish: open the run",
}


class ScanError(Exception):
    """A result that must not be read as "no findings"."""


def show(text: str) -> None:
    """Print text of a pull request as one line that is neither a command nor an escape."""
    line = text.encode("unicode_escape").decode("ascii")
    # The runner finds `::` at the start of a line, and `##[` anywhere in it.
    print("- " + line.replace("##[", "## ["), flush=True)


def git(repo: Path, *args: str) -> bytes:
    """Run Git without the configuration of the machine, the user or the environment."""
    done = subprocess.run(["git", "-C", str(repo), *args], env=git_env(), check=False,
                          capture_output=True)
    if done.returncode:
        raise ScanError(f"git {args[0]}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def git_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return env | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                  "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}


def output(name: str, value: str) -> None:
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
        file.write(f"{name}={value}\n")


# The API ------------------------------------------------------------------------


def api(path: str, body: Any = None) -> Any:
    command = ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"]
    if body is not None:
        command += ["--method", "POST", "--input", "-"]
    answer = subprocess.run(command, input=None if body is None else json.dumps(body).encode(),
                            stdout=subprocess.PIPE, timeout=60, check=True).stdout
    if len(answer) > MAX_RESPONSE_BYTES:
        raise ScanError("an answer of the API is too large")
    return json.loads(answer)


def pages(path: str, key: str | None = None) -> list[Any]:
    """Every item of a list. A list that does not end, or that has a gap, is an error."""
    items: list[Any] = []
    for page in range(1, MAX_PAGES + 1):
        answer = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        chunk = answer if key is None else answer[key]
        if not isinstance(chunk, list):
            raise ScanError(f"unreadable list: {path}")
        items += chunk
        if len(chunk) < 100:
            if key is not None and answer["total_count"] != len(items):
                raise ScanError(f"incomplete list: {path}")
            return items
    raise ScanError(f"the list is too long: {path}")


def checked(target: dict[str, Any]) -> dict[str, Any]:
    if (type(target["number"]) is not int or target["number"] < 1
            or not all(SHA.fullmatch(target[key]) for key in ("head", "base"))):
        raise ScanError("unusable pull request record")
    return {key: target[key] for key in ("number", "head", "base")}


def find(requested: str) -> int:
    if requested and not re.fullmatch(r"[1-9][0-9]{0,8}", requested):
        raise ScanError("pull_request must be a number")
    forks, own = [], set()
    for pull in pages("pulls?state=open&sort=created&direction=asc"):
        target = checked({"number": pull["number"], "head": pull["head"]["sha"],
                          "base": pull["base"]["sha"]})
        # The API gives null for a repository that was deleted.
        if (pull["head"]["repo"] or {}).get("full_name") == os.environ["GITHUB_REPOSITORY"]:
            own.add(target["head"])
        else:
            forks.append(target)
    waiting = []
    for target in forks:
        wanted = str(target["number"]) == requested
        if target["head"] in own:
            # A status belongs to the commit, so it would also count for the other one.
            show(f"#{target['number']}: skipped, a pull request of this repository has this head")
        elif wanted:
            waiting.insert(0, target)
        elif not any(status["context"] == CONTEXT and status["state"] != "pending"
                     for status in pages(f"commits/{target['head']}/status", "statuses")):
            waiting.append(target)
    if requested and not any(str(target["number"]) == requested for target in waiting):
        raise ScanError(f"#{requested} is not an open pull request from a fork that can be scanned")
    show(f"{len(waiting[:MAX_TARGETS])} to scan, {len(waiting[MAX_TARGETS:])} left for a later run")
    output("targets", json.dumps(waiting[:MAX_TARGETS], separators=(",", ":")))
    return 0


def publish(targets: str) -> int:
    run = os.environ["GITHUB_RUN_ID"]
    # In a called workflow, each name starts with the name of the calling job.
    jobs = {job["name"].rpartition(" / ")[2]: job["conclusion"]
            for job in pages(f"actions/runs/{run}/jobs?filter=latest", "jobs")}
    states: dict[str, str] = {}
    for target in map(checked, json.loads(targets)):
        number = target["number"]
        names = [f"scan #{number}", *(f"codeql #{number} {name}" for name in ("actions", *CODE))]
        conclusions = {jobs.get(name) for name in names}
        state = ("failure" if "failure" in conclusions
                 else "success" if conclusions == {"success"} else "error")
        # Two pull requests can have one head: a result that is not green stays.
        if states.get(target["head"], "success") == "success":
            states[target["head"]] = state
    url = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run}"
    failed = False
    for head, state in states.items():
        show(f"{head}: {state}")
        try:
            api(f"statuses/{head}", {"state": state, "context": CONTEXT, "target_url": url,
                                     "description": DESCRIPTIONS[state]})
        except (OSError, ValueError, subprocess.SubprocessError):
            show(f"{head}: the status was not written")
            failed = True
    return 2 if failed else 0


def fetch(number: int, head: str, base: str, source: str, repo: Path) -> int:
    """Fetch both commits as Git objects. The head must still be the one that was listed."""
    checked({"number": number, "head": head, "base": base})
    repo.mkdir()
    git(repo, "init", "--quiet", "--bare")
    git(repo, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", source,
        f"+refs/pull/{number}/head:refs/scan/head", f"+{base}:refs/scan/base")
    fetched = git(repo, "rev-parse", "--verify", "refs/scan/head^{commit}").decode().strip()
    if fetched != head:
        raise ScanError(f"head moved: #{number} is at {fetched} now, not at {head}. "
                        "A later run scans the new head")
    merge_base = git(repo, "merge-base", base, head).decode().strip()
    output("merge-base", merge_base)
    show(f"#{number}: {head}, compared with {merge_base}")
    return 0


def objects(repo: Path, ids: list[str]) -> Iterator[tuple[bytes, bytes]]:
    """The type and the bytes of each object, in order."""
    with tempfile.TemporaryFile() as wanted:
        wanted.write("".join(f"{oid}\n" for oid in ids).encode())
        wanted.seek(0)
        with subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"], stdin=wanted,
                              stdout=subprocess.PIPE, env=git_env()) as process:
            assert process.stdout is not None
            for oid in ids:
                header = process.stdout.readline().split()
                if len(header) != 3 or header[0].decode() != oid:
                    raise ScanError("unreadable Git object")
                size = int(header[2])
                data = process.stdout.read(size + 1)
                if len(data) != size + 1:
                    raise ScanError("incomplete Git object")
                yield header[1], data[:-1]


def secrets(repo: Path, base: str, head: str, gitleaks: str) -> int:
    """Gitleaks over the new commits, then over the new blobs, messages and names.

    docs/reusable-workflows.md describes the same two scans. The second one also reads
    what Git calls binary, and paths that the built-in rules leave out.
    """
    new = f"{base}..{head}"
    if not git(repo, "rev-list", new):
        raise ScanError("the pull request has no new commit")
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        (work / "empty").mkdir()
        (work / "rules.toml").write_text("[extend]\nuseDefault = true\n", encoding="utf-8")
        places = write_stream(repo, new, work / "stream")
        command = [str(Path(gitleaks).resolve()), "--redact", "--no-banner", "--no-color",
                   "--ignore-gitleaks-allow", "--gitleaks-ignore-path", str(work / "empty"),
                   "--config", str(work / "rules.toml"), "--exit-code", str(LEAKS),
                   "--report-format", "json", "--report-path", str(work / "report.json")]
        found = 0
        for scan in (["git", f"--log-opts=--text --diff-merges=separate {new}",
                      str(repo.resolve())], ["stdin"]):
            with (work / "stream").open("rb") as stream:
                done = subprocess.run([*command, *scan], cwd=work / "empty", env=git_env(),
                                      stdin=stream, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, check=False)
            if done.returncode not in (0, LEAKS) or b" ERR " in done.stdout:
                show(done.stdout.decode(errors="replace"))
                raise ScanError("Gitleaks did not complete")
            leaks = json.loads((work / "report.json").read_bytes()) or []
            if bool(leaks) != (done.returncode == LEAKS):
                raise ScanError("Gitleaks gave a result without a report")
            for leak in leaks:
                line = leak["StartLine"]
                place = (f"{leak['File']}:{line} in commit {leak['Commit']}" if scan[0] == "git"
                         else [label for start, label in places if start <= line][-1])
                show(f"possible secret ({leak['RuleID']}): {place}")
            found += len(leaks)
    show(f"{found} possible secret(s)")
    return 1 if found else 0


def write_stream(repo: Path, new: str, path: Path) -> list[tuple[int, str]]:
    """What the new commits add, as one text. Returns the first line of each part.

    The start is fixed text, longer than one Gitleaks read: it decides the file type
    from that. The second copy has no NUL bytes and has a blank line after each line.
    """
    rows = [row.partition(b" ") for row in
            git(repo, "rev-list", "--objects", new).splitlines()]
    names = {oid.decode(): os.fsdecode(name) for oid, _, name in rows}
    metadata = git(repo, "-c", "core.quotePath=false", "log", "--name-only", "--no-renames",
                   "--diff-merges=separate", "--format=%an %ae %cn %ce%n%B", new)
    places = [(0, "stream")]
    with path.open("wb") as stream:
        line = 1

        def write(label: str, data: bytes) -> None:
            nonlocal line
            places.append((line, label))
            stream.write(data)
            line += data.count(b"\n")

        def both() -> Iterator[tuple[str, bytes]]:
            for name, (kind, data) in zip(names.values(), objects(repo, list(names)),
                                          strict=True):
                if kind == b"blob":
                    yield name, data + b"\n"
            yield "a commit message, author or file name", metadata + b"\n"

        write("stream", b"text" * 25000 + b"\n\n")
        for label, data in both():
            write(label, data)
        write("stream", b"\n\n")
        for label, data in both():
            write(label, data.replace(b"\0", b"").replace(b"\n", b"\n\n"))
    return places


def changed(repo: Path, base: str, head: str) -> set[str]:
    names = git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=d", "-z", base, head)
    return {os.fsdecode(name) for name in names.split(b"\0")[:-1]}


def changed_lines(repo: Path, base: str, head: str, name: str) -> list[tuple[int, float]]:
    """The first and last line of each change in the head's file."""
    try:
        text = git(repo, "cat-file", "blob", f"{head}:{name}").decode()
    except UnicodeDecodeError:
        return [(1, math.inf)]
    # CodeQL can count these as the end of a line. Git does not, so the numbers can differ.
    if OTHER_LINE_ENDS.search(text):
        return [(1, math.inf)]
    diff = git(repo, "--literal-pathspecs", "diff", "--unified=0", "--no-renames", "--no-color",
               "--no-ext-diff", "--no-textconv", "--text", base, head, "--", name)
    spans = []
    for start, count in HUNK.findall(diff):
        first, size = int(start), int(count or 1)
        # Removed lines leave no line behind: the two lines around them count.
        spans.append((first, first + size - 1) if size else (first, first + 1))
    return spans


def files(repo: Path, base: str, head: str, candidate: Path) -> int:
    """Write the files for CodeQL, and name the languages that have a changed file."""
    write_files(repo, head, candidate)
    names = changed(repo, base, head)
    output("languages", " ".join(["actions", *(
        language for language, suffixes in CODE.items()
        if any(name.lower().endswith(suffixes) for name in names))]))
    return 0


def write_files(repo: Path, head: str, candidate: Path) -> None:
    """Write each file of a commit from its blob, without a checkout or an archive.

    So no attribute, filter or hook changes, hides or runs a file. A symbolic link
    becomes a file that holds its target. A `tsconfig` file is left out: CodeQL does not
    read the directory that it names as `outDir`.
    """
    candidate.mkdir(parents=True)
    files: list[tuple[str, str]] = []
    for entry in git(repo, "ls-tree", "-r", "-z", "--full-tree", head).split(b"\0")[:-1]:
        meta, _, raw = entry.partition(b"\t")
        mode, kind, oid = meta.decode().split()
        path = os.fsdecode(raw)
        if any(part.casefold() in ("", ".", "..", ".git") for part in path.split("/")):
            raise ScanError("unusable path in the pull request")
        if kind != "blob":
            show(f"submodule, not fetched: {path}")
            continue
        name = path.rpartition("/")[2].casefold()
        if "tsconfig" in name and name.endswith(".json"):
            show(f"TypeScript configuration, left out: {path}")
            continue
        if mode == "120000":
            show(f"symbolic link, written as a text file: {path}")
        files.append((path, oid))
    contents = objects(repo, [oid for _, oid in files])
    for (path, _), (_, data) in zip(files, contents, strict=True):
        target = candidate / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as file:
            file.write(data)


def findings(repo: Path, base: str, head: str, sarif: Path, language: str) -> int:
    """The results in the files of the pull request. A strong one on a changed line, or with a
    step of its data flow on one, makes it red."""
    names = changed(repo, base, head)
    root = "" if language == "actions" else "candidate/"

    def source(item: dict[str, Any]) -> str:
        path = unquote(item["physicalLocation"]["artifactLocation"]["uri"],
                       errors="surrogateescape")
        if not path.startswith(root):
            raise ScanError(f"CodeQL names a file outside the pull request: {path}")
        return path.removeprefix(root)

    spans: dict[str, list[tuple[int, float]]] = {}

    def touched(item: dict[str, Any]) -> bool:
        place = item.get("physicalLocation", {})
        path = unquote(place.get("artifactLocation", {}).get("uri", ""),
                       errors="surrogateescape")
        name = path.removeprefix(root)
        if not path.startswith(root) or name not in names:
            return False
        if name not in spans:
            spans[name] = changed_lines(repo, base, head, name)
        region = place.get("region", {"startLine": 1, "endLine": math.inf})
        first = region.get("startLine", 1)
        last = region.get("endLine", first)
        return any(start <= last and first <= end for start, end in spans[name])

    read: set[str] = set()
    problems: set[str] = set()
    reports = sorted(sarif.glob("*.sarif"))
    if not reports:
        raise ScanError("CodeQL left no result file")
    strong = elsewhere = 0
    for report in reports:
        runs = json.loads(report.read_bytes())["runs"]
        if not runs:
            raise ScanError("a result file has no run")
        for run in runs:
            tools = [run["tool"]["driver"], *run["tool"].get("extensions", [])]
            rules = {rule["id"]: rule for tool in tools for rule in tool.get("rules", [])}
            for note in (note for invocation in run.get("invocations", [])
                         for note in invocation.get("toolExecutionNotifications", [])):
                kind = note["descriptor"]["id"]
                # Others, such as `cli/expected-extracted-files/python`, name every file.
                if "/diagnostics/" in kind:
                    done = kind.endswith("/successfully-extracted-files")
                    (read if done else problems).update(map(source, note.get("locations", [])))
            for result in run["results"]:
                place = result["locations"][0]["physicalLocation"]
                path = source(result["locations"][0])
                steps = [step["location"] for flow in result.get("codeFlows", [])
                         for thread in flow["threadFlows"] for step in thread["locations"]]
                if not any(map(touched, [
                        *result["locations"], *result.get("relatedLocations", []), *steps])):
                    elsewhere += 1
                    continue
                rule = rules[result["ruleId"]]
                level = (result.get("level")
                         or rule.get("defaultConfiguration", {}).get("level", "warning"))
                score = rule.get("properties", {}).get("security-severity")
                strong += level == "error" or float(score or 0) >= 7.0
                show(f"{result['ruleId']}: {path}:{place.get('region', {}).get('startLine', 1)} "
                     f"({level}, security severity {score or 'none'})")
    if language in CODE:
        code = {name for name in names if name.lower().endswith(CODE[language])}
        unread = sorted(code - (read - problems))
        for name in unread:
            show(f"not read, or not completely: {name}")
        show(f"CodeQL did not read {len(unread)} of {len(code)} changed {language} file(s)")
    show(f"{strong} finding(s) that need a decision; "
         f"{elsewhere} result(s) that touch no changed line")
    return 1 if strong else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan pull requests from forks as data.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("find").add_argument("requested")
    commands.add_parser("publish").add_argument("targets")
    command = commands.add_parser("fetch")
    command.add_argument("number", type=int)
    for name in ("head", "base", "source"):
        command.add_argument(name)
    command.add_argument("repo", type=Path)
    command = commands.add_parser("secrets")
    command.add_argument("repo", type=Path)
    for name in ("base", "head", "gitleaks"):
        command.add_argument(name)
    for name, last in (("files", "candidate"), ("findings", "sarif")):
        command = commands.add_parser(name)
        command.add_argument("repo", type=Path)
        command.add_argument("base")
        command.add_argument("head")
        command.add_argument(last, type=Path)
    command.add_argument("language", choices=["actions", *CODE])
    options = vars(parser.parse_args(argv))
    try:
        return globals()[options.pop("command")](**options)
    except (ScanError, OSError, ValueError, LookupError, TypeError, AttributeError,
            RecursionError, subprocess.SubprocessError) as exc:
        show(f"error: {type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
