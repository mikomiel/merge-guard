"""List pull requests from forks, fetch them as data, and publish the scan results.

`.github/workflows/fork-scan.yml` runs the subcommands; `docs/trusted-relay.md`
describes them. Nothing here runs, imports or checks out a file of a pull request.

Exit status: 0, or 2 for a read or a write that did not complete.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

CONTEXT = "fork scan"
MAX_TARGETS = 5
MAX_PAGES = 10
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{40}")
DESCRIPTIONS = {
    "success": "No findings in this commit",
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
    jobs = {job["name"]: job["conclusion"]
            for job in pages(f"actions/runs/{run}/jobs?filter=latest", "jobs")}
    states: dict[str, str] = {}
    for target in map(checked, json.loads(targets)):
        conclusion = jobs.get(f"scan #{target['number']}")
        state = conclusion if conclusion in ("success", "failure") else "error"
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
    options = vars(parser.parse_args(argv))
    try:
        return globals()[options.pop("command")](**options)
    except (ScanError, OSError, ValueError, LookupError, TypeError, AttributeError,
            RecursionError, subprocess.SubprocessError) as exc:
        show(f"error: {type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
