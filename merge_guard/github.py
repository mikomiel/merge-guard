"""The GitHub adapter: the forge port over the GitHub REST API, through ``gh``.

The class moved here from ``engine.py`` unchanged, apart from its ``name``, the
check that the policy does not name another forge, and ``comment``. Its
requests, its refusal codes and its postconditions are the ones the engine had.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

from . import policy as mg
from .forge import ApiError, MergeLanded

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
#: One page only. A longer list is refused rather than followed: every page is
#: another transport timeout, and cleanup must leave the job time to report a merge.
MAX_CLOSING_PAGES = 1
MAX_PAGES = 10
#: Reviews per GraphQL page. With MAX_PAGES this reads as many reviews as the
#: REST list can return (``pages``), so a pull request that the REST read
#: accepts is not refused by the edit-state read for its size alone.
REVIEW_EDIT_PAGE_SIZE = 100
#: The two fields that the engine reads from the pull list. ``gh`` drops the
#: rest, descriptions included, so the size of a page does not depend on what
#: authors write. A field that cannot be read becomes null, so that the engine
#: still sees the entry. An answer that is not a list stays as it is and is refused.
PULL_LIST_FIELDS = ('if type == "array" then map({number: (try .number catch null), '
                    "head: {sha: (try .head.sha catch null)}}) else . end")
#: What ``gh --include`` writes before the answer.
HEADERS = re.compile(r"HTTP/\S+ (\d{3})\b.*?\n\n", re.DOTALL)
#: GitHub writes the second one when it moves a pull request itself, because its
#: base branch was merged and deleted. There is then no ``base_ref_changed``.
BASE_CHANGE_EVENTS = frozenset({"base_ref_changed", "automatic_base_change_succeeded"})
BOT_CREATOR = ("github-actions[bot]", "Bot")


def _database_id(value: Any) -> int | None:
    """A review's id as GraphQL gives it, or None when it is not one.

    ``fullDatabaseId`` is a ``BigInt``, which GraphQL serialises as a decimal
    string; an integer is read the same way. Anything else, and a string that is
    not the canonical decimal form of a positive number, is not an id.
    """
    if type(value) is int:
        return value if value >= 1 else None
    if (isinstance(value, str) and value.isascii() and value.isdigit()
            and len(value) <= 18 and value[0] != "0"):
        return int(value)
    return None


def _gh(command: list[str], body: Any = None) -> subprocess.CompletedProcess[str]:
    """Run ``gh``. Bytes that are not UTF-8 stay in the text, and ``_read`` refuses them."""
    return subprocess.run(
        command, input=json.dumps(body) if body is not None else None, encoding="utf-8",
        errors="surrogateescape", capture_output=True, timeout=30, check=False)


def _too_large(text: str) -> bool:
    return len(text.encode(errors="surrogateescape")) > MAX_RESPONSE_BYTES


def _read(text: str) -> Any:
    """The JSON of an answer, or a ValueError or a RecursionError.

    ValueError covers bytes that are not UTF-8, a decode error and an integer
    longer than Python's digit limit; RecursionError a body nested past the
    recursion limit.
    """
    text.encode()
    return json.loads(text)


def _failed(code: str, cause: subprocess.CompletedProcess[str] | Exception,
            headers: re.Match[str] | None = None) -> ApiError:
    """The refusal for a ``gh`` call that failed, with what is known about the failure."""
    if isinstance(cause, Exception):
        timeout = isinstance(cause, subprocess.TimeoutExpired)
        return ApiError(code, error_class="timeout" if timeout else "no_status")
    if cause.returncode == 0:
        return ApiError(code, error_class="too_large")
    # gh ends its error line with the status, when GitHub answered at all. The
    # line is only the status when the body held no message that gh could read.
    stderr = cause.stderr or ""
    status = (re.search(r"\(HTTP (\d{3})\)$", stderr, re.MULTILINE)
              or re.search(r"^gh: HTTP (\d{3})$", stderr, re.MULTILINE))
    if status is None and headers is not None and headers[1] >= "400":
        # With a filter, gh ends on a body that is not JSON before it names the status.
        status = headers
    return ApiError(code, int(status[1]) if status else None, "no_status")


class GitHub:
    name = "github"

    def __init__(self, policy: mg.Policy, apply: bool = False) -> None:
        # A policy written before the forge key existed names no forge; one
        # that names another forge must never be read through this adapter.
        if policy.forge not in (None, "github"):
            raise mg.Unusable("policy_forge_conflict")
        self.policy = policy
        self.apply = apply

    def request(self, path: str, method: str = "GET", body: Any = None,
                jq: str | None = None) -> Any:
        return self.call(f"repos/{self.policy.repository}/{path}", method, body, jq)

    def call(self, path: str, method: str = "GET", body: Any = None,
             jq: str | None = None) -> Any:
        """One request to a path that is not inside the repository's own.

        With ``jq``, ``gh`` applies that filter before the answer is captured.
        """
        if method != "GET" and not self.apply:
            raise ApiError("write_disabled")
        command = ["gh", "api", "--hostname", "github.com", "--method", method, path]
        if body is not None:
            command += ["--input", "-"]
        if jq is not None:
            command += ["--include", "--jq", jq]
        try:
            result = _gh(command, body)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise _failed("github_transport_unavailable", exc) from exc
        headers = HEADERS.match(result.stdout) if jq is not None else None
        if result.returncode != 0 or _too_large(result.stdout):
            raise _failed("github_api_failed", result, headers)
        try:
            return _read(result.stdout[headers.end() if headers else 0:])
        except (ValueError, RecursionError) as exc:
            raise ApiError("github_response_unreadable") from exc

    def _each_page(self, path: str, **options: str) -> Iterator[list[Any]]:
        """The pages of a list in order. A list longer than MAX_PAGES ends in a refusal."""
        for page in range(1, MAX_PAGES + 1):
            chunk = self.request(
                f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}", **options)
            if not isinstance(chunk, list):
                raise ApiError("github_page_unreadable")
            yield chunk
            if len(chunk) < 100:
                return
        raise ApiError("github_pagination_exhausted")

    def pages(self, path: str, **options: str) -> list[Any]:
        return [item for chunk in self._each_page(path, **options) for item in chunk]

    def pulls(self) -> list[dict[str, Any]]:
        """The number and the head of each open pull request into the base branch."""
        base = quote(self.policy.base_branch, safe="")
        return self.pages(f"pulls?state=open&base={base}", jq=PULL_LIST_FIELDS)

    def pull(self, number: int) -> dict[str, Any]:
        if type(number) is not int or number < 1:
            raise ApiError("pull_number_unusable")
        return self.request(f"pulls/{number}")

    def reviews(self, number: int) -> list[dict[str, Any]]:
        return self.pages(f"pulls/{number}/reviews")

    def base_changed_at(self, number: int) -> str | None:
        return mg.newest_base_change(self.pages(f"issues/{number}/events"), "event",
                                     BASE_CHANGE_EVENTS)

    def check_runs(self, sha: str) -> list[dict[str, Any]]:
        if not mg.valid_sha(sha):
            raise ApiError("invalid_head")
        latest: list[dict[str, Any]] = []
        total: int | None = None
        for page in range(1, MAX_PAGES + 1):
            data = self.request(
                f"commits/{sha}/check-runs?filter=latest&per_page=100&page={page}")
            if not isinstance(data, dict) or not isinstance(data.get("check_runs"), list):
                raise ApiError("github_check_runs_unreadable")
            page_total = data.get("total_count")
            if type(page_total) is not int or page_total < 0:
                raise ApiError("github_check_runs_total_unusable")
            if total is None:
                total = page_total
            elif page_total != total:
                raise ApiError("github_check_runs_total_changed")
            latest.extend(data["check_runs"])
            if len(data["check_runs"]) < 100:
                break
        if total is None or len(latest) != total:
            raise ApiError("github_check_runs_incomplete")
        self._name_workflows(sha, latest)
        return latest

    def _name_workflows(self, sha: str, runs: list[Any]) -> None:
        """Add ``workflow_id`` to the Actions runs where the policy needs it.

        A check run names its suite but not its workflow. The workflow matters
        only when runs of one name are in more than one suite and one of them is
        not a success, so any other head costs no extra read. A workflow that
        cannot be read stays absent: the policy then lets no run of another
        suite replace that run, so a failed read can refuse but never admit.
        """
        actions: list[tuple[dict[str, Any], int]] = []
        suites: dict[str, set[int]] = {}
        unsettled: set[str] = set()
        for run in runs:
            try:
                run.pop("workflow_id", None)  # Only the read below may name a workflow.
                name, app, suite = run["name"], run["app"]["id"], run["check_suite"]["id"]
            except (AttributeError, KeyError, TypeError):
                continue  # The policy judges a record without these fields.
            if app != mg.ACTIONS_APP_ID or type(name) is not str or type(suite) is not int:
                continue
            actions.append((run, suite))
            suites.setdefault(name, set()).add(suite)
            if run.get("conclusion") != "success":
                unsettled.add(name)
        if not any(len(suites[name]) > 1 for name in unsettled):
            return
        workflows: dict[int, int] = {}
        try:
            for page in range(1, MAX_PAGES + 1):
                chunk = self.request(
                    f"actions/runs?head_sha={sha}&per_page=100&page={page}")["workflow_runs"]
                workflows.update((item["check_suite_id"], item["workflow_id"]) for item in chunk)
                if len(chunk) < 100:
                    break
        except (ApiError, KeyError, TypeError):
            pass
        for run, suite in actions:
            if suite in workflows:
                run["workflow_id"] = workflows[suite]

    def statuses(self, sha: str) -> list[dict[str, Any]]:
        return self.pages(f"commits/{sha}/statuses")

    def compare(self, base: str, head: str) -> dict[str, Any]:
        return self.request(f"compare/{base}...{head}")

    def commit_time(self, sha: str) -> str:
        """The committer date the commit itself carries, read from that commit.

        The date is part of the commit and cannot move, unlike a review's
        ``commit_id``, which the forge may reassign after the fact.
        """
        if not mg.valid_sha(sha):
            raise ApiError("invalid_head")
        data = self.request(f"commits/{sha}")
        if not isinstance(data, dict) or data.get("sha") != sha:
            raise ApiError("commit_time_unusable")
        commit = data.get("commit")
        committer = commit.get("committer") if isinstance(commit, dict) else None
        date = committer.get("date") if isinstance(committer, dict) else None
        if not isinstance(date, str) or not date:
            raise ApiError("commit_time_unusable")
        return date

    def branch_head(self, branch: str) -> str:
        answer = self.request(f"git/ref/heads/{quote(branch)}")
        target = answer.get("object") if isinstance(answer, dict) else None
        sha = target.get("sha") if isinstance(target, dict) else None
        if not mg.valid_sha(sha):
            raise ApiError("invalid_head")
        return sha

    def _gate_status(self, sha: str) -> dict[str, Any] | None:
        """The newest status of the gate's own context, or None when none was found.

        GitHub lists the newest status first, so the first page that holds one
        is enough. None also covers a head with more statuses than MAX_PAGES
        holds: ``publish`` then writes, and never takes that for unchanged.
        """
        try:
            for chunk in self._each_page(f"commits/{sha}/statuses"):
                if any(not isinstance(status, dict) or type(status.get("id")) is not int
                       or not isinstance(status.get("context"), str) or not status["context"]
                       for status in chunk):
                    raise ApiError("github_status_unusable")
                own = [status for status in chunk if status["context"] == self.policy.gate_context]
                if own:
                    return max(own, key=lambda status: status["id"])
        except ApiError as exc:
            if str(exc) != "github_pagination_exhausted":
                raise
        return None

    def publish(self, sha: str, state: str, description: str) -> None:
        """Publish unless the newest gate status already says exactly this.

        Only this workflow's own bot identity counts as unchanged; a status
        written by anything else is replaced rather than trusted.
        """
        current = self._gate_status(sha)
        if current is not None:
            creator = current.get("creator") if isinstance(current.get("creator"), dict) else {}
            if (current.get("state") == state and current.get("description") == description[:140]
                    and (creator.get("login"), creator.get("type")) == BOT_CREATOR):
                return
        self.request(f"statuses/{sha}", "POST", {
            "state": state, "context": self.policy.gate_context, "description": description[:140],
        })

    def merge(self, number: int, sha: str, title: str, message: str) -> None:
        method = self.policy.merge_method
        if (not self.apply or type(number) is not int or not mg.valid_sha(sha)
                or method not in mg.MERGE_METHODS):
            raise ApiError("merge_write_refused")
        result = self.request(f"pulls/{number}/merge", "PUT",
                              {"sha": sha, "merge_method": method,
                               # An empty message is sent too: GitHub writes its own
                               # text for one that is left out.
                               "commit_title": title, "commit_message": message})
        if (not isinstance(result, dict) or result.get("merged") is not True
                or not mg.valid_sha(result.get("sha"))):
            raise ApiError("merge_not_confirmed")
        try:
            after = self.pull(number)
        except ApiError as exc:
            raise MergeLanded(str(exc), exc.status, exc.error_class) from exc
        if not isinstance(after, dict):
            raise MergeLanded("merge_postcondition_unproven")
        now, into = after.get("head"), after.get("base")
        if (after.get("merged") is not True or after.get("state") != "closed"
                or not isinstance(now, dict) or now.get("sha") != sha
                or not isinstance(into, dict) or into.get("ref") != self.policy.base_branch
                or after.get("merge_commit_sha") != result["sha"]):
            raise ApiError("merge_postcondition_unproven")

    def comment(self, number: int, body: str) -> None:
        if (not self.apply or type(number) is not int or number < 1
                or not isinstance(body, str) or not body):
            raise ApiError("comment_write_refused")
        created = self.request(f"issues/{number}/comments", "POST", {"body": body})
        if not isinstance(created, dict) or type(created.get("id")) is not int:
            raise ApiError("comment_not_confirmed")

    def close_issue(self, number: int) -> None:
        """Close one issue.

        GitHub closes a pull request's linked issues itself once the merging
        identity holds ``issues: write``; this is the engine's repeat of that
        close for anything GitHub left open.
        """
        if not self.apply or type(number) is not int or number < 1:
            raise ApiError("issue_close_refused")
        closed = self.request(f"issues/{number}", "PATCH", {"state": "closed"})
        if not isinstance(closed, dict) or closed.get("state") != "closed":
            raise ApiError("issue_close_unproven")

    def closing_issues(self, number: int) -> list[int]:
        """GitHub's own answer to "which issues does this pull request close?".

        ``closingIssuesReferences`` is parsed by GitHub itself, so a reference
        hidden in code, an HTML comment or a link title is GitHub's problem, and
        its list is authoritative. GitHub also skips its own auto-close when the
        merging identity lacks ``issues: write``, which is why the engine repeats
        the close from this list instead of guessing from the body.

        The list is paginated and bounded: a pull request that names more
        references than the bound allows is refused as an incomplete read rather
        than closed from a partial list.
        """
        if type(number) is not int or number < 1:
            raise ApiError("pull_number_unusable")
        owner, _, name = self.policy.repository.partition("/")
        if not owner or not name:
            raise ApiError("repository_unusable")
        numbers: list[int] = []
        cursor: str | None = None
        for _ in range(MAX_CLOSING_PAGES):
            references = self._closing_page(owner, name, number, cursor)
            nodes = references.get("nodes")
            if not isinstance(nodes, list):
                raise ApiError("closing_issues_unusable")
            for node in nodes:
                value = node.get("number") if isinstance(node, dict) else None
                repository = node.get("repository") if isinstance(node, dict) else None
                owner_name = repository.get("nameWithOwner") if isinstance(repository, dict) else None
                if type(value) is not int or value < 1 or not isinstance(owner_name, str) or not owner_name:
                    raise ApiError("closing_issues_unusable")
                if owner_name != self.policy.repository:
                    # Another repository's issue: its number means nothing here, and
                    # closing this repository's issue of the same number would be a lie.
                    continue
                numbers.append(value)
            info = references.get("pageInfo")
            more = info.get("hasNextPage") if isinstance(info, dict) else None
            if more is False:
                return numbers
            next_cursor = info.get("endCursor") if isinstance(info, dict) else None
            if more is not True or not isinstance(next_cursor, str) or not next_cursor:
                raise ApiError("closing_issues_unusable")
            cursor = next_cursor
        raise ApiError("closing_issues_incomplete")

    def _closing_page(self, owner: str, name: str, number: int,
                      cursor: str | None) -> dict[str, Any]:
        """One page of ``closingIssuesReferences``, as GitHub answers it."""
        query = ("query($owner:String!,$name:String!,$number:Int!,$after:String){"
                 "repository(owner:$owner,name:$name){pullRequest(number:$number){"
                 "closingIssuesReferences(first:50,after:$after){"
                 "pageInfo{hasNextPage endCursor}"
                 "nodes{number repository{nameWithOwner}}}}}}")
        command = ["gh", "api", "graphql", "--hostname", "github.com",
                   "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}",
                   "-F", f"number={number}"]
        if cursor is not None:
            command += ["-f", f"after={cursor}"]
        try:
            completed = _gh(command)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            # ValueError: the cursor of an answer cannot be an argument.
            raise ApiError("closing_issues_unreadable") from exc
        if completed.returncode != 0 or _too_large(completed.stdout):
            raise ApiError("closing_issues_unreadable")
        try:
            payload = _read(completed.stdout)
        except (ValueError, RecursionError) as exc:
            raise ApiError("closing_issues_unreadable") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        repository = data.get("repository") if isinstance(data, dict) else None
        pull = repository.get("pullRequest") if isinstance(repository, dict) else None
        references = pull.get("closingIssuesReferences") if isinstance(pull, dict) else None
        if not isinstance(references, dict):
            # A missing structure is a broken read, not "this merge closes nothing".
            raise ApiError("closing_issues_unusable")
        return references

    def review_edit_state(self, number: int) -> dict[int, dict[str, Any]]:
        """The body and the edit state of every review, read together, by review id.

        REST gives a review no edit time, and anyone with write access can edit
        a review, so the gate reads each review's raw Markdown ``body`` and its
        ``lastEditedAt`` from one node of one GraphQL answer: no edit can fall
        between two reads. ``lastEditedAt`` is null only for a review that was
        never edited. The gate reads that field and never ``userContentEdits``,
        which also holds the original content once a review has been edited.

        The reviews are paginated, with the same bound as the REST read. Every
        failure is one refusal, ``review_edit_state_unusable``: a read that
        failed, timed out or was too large, an answer of another shape, a review
        named twice, and a list that does not end within the bound. The caller
        joins the answer to the REST reviews by id, and a missing record is
        never read as an unedited review.
        """
        if type(number) is not int or number < 1:
            raise ApiError("pull_number_unusable")
        owner, _, name = self.policy.repository.partition("/")
        if not owner or not name:
            raise ApiError("repository_unusable")
        states: dict[int, dict[str, Any]] = {}
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            reviews = self._review_edit_page(owner, name, number, cursor)
            nodes = reviews.get("nodes")
            if not isinstance(nodes, list):
                raise ApiError("review_edit_state_unusable")
            for node in nodes:
                identity, record = self._edit_record(node)
                if identity in states:
                    raise ApiError("review_edit_state_unusable")
                states[identity] = record
            info = reviews.get("pageInfo")
            more = info.get("hasNextPage") if isinstance(info, dict) else None
            if more is False:
                return states
            next_cursor = info.get("endCursor") if isinstance(info, dict) else None
            if more is not True or not isinstance(next_cursor, str) or not next_cursor:
                raise ApiError("review_edit_state_unusable")
            cursor = next_cursor
        raise ApiError("review_edit_state_unusable")

    @staticmethod
    def _edit_record(node: Any) -> tuple[int, dict[str, Any]]:
        """One review node as ``(id, {"body", "last_edited_at"})``, or a refusal.

        A node without ``lastEditedAt`` is refused rather than read as unedited:
        the query always asks for the field, so a response without it is not the
        answer that was asked for.
        """
        identity = _database_id(node.get("fullDatabaseId")) if isinstance(node, dict) else None
        if identity is None or "lastEditedAt" not in node or not isinstance(node.get("body"), str):
            raise ApiError("review_edit_state_unusable")
        edited = node["lastEditedAt"]
        if edited is not None and (not isinstance(edited, str) or not edited):
            raise ApiError("review_edit_state_unusable")
        return identity, {"body": node["body"], "last_edited_at": edited}

    def _review_edit_page(self, owner: str, name: str, number: int,
                          cursor: str | None) -> dict[str, Any]:
        """One page of the pull request's reviews, as GitHub answers it."""
        query = ("query($owner:String!,$name:String!,$number:Int!,$after:String){"
                 "repository(owner:$owner,name:$name){pullRequest(number:$number){"
                 "reviews(first:" + str(REVIEW_EDIT_PAGE_SIZE) + ",after:$after){"
                 "pageInfo{hasNextPage endCursor}"
                 "nodes{fullDatabaseId body lastEditedAt}}}}}")
        command = ["gh", "api", "graphql", "--hostname", "github.com",
                   "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}",
                   "-F", f"number={number}"]
        if cursor is not None:
            command += ["-f", f"after={cursor}"]
        try:
            completed = _gh(command)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            # ValueError: the cursor of an answer cannot be an argument.
            raise _failed("review_edit_state_unusable", exc) from exc
        if completed.returncode != 0 or _too_large(completed.stdout):
            raise _failed("review_edit_state_unusable", completed)
        try:
            payload = _read(completed.stdout)
        except (ValueError, RecursionError) as exc:
            raise ApiError("review_edit_state_unusable") from exc
        if not isinstance(payload, dict) or payload.get("errors"):
            # An answer that carries errors is partial at best: never read it.
            raise ApiError("review_edit_state_unusable")
        data = payload.get("data")
        repository = data.get("repository") if isinstance(data, dict) else None
        pull = repository.get("pullRequest") if isinstance(repository, dict) else None
        reviews = pull.get("reviews") if isinstance(pull, dict) else None
        if not isinstance(reviews, dict):
            raise ApiError("review_edit_state_unusable")
        return reviews
