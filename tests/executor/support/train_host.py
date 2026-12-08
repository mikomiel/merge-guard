"""A host for the merge train, for tests that run it against real repositories.

`train.TrainOperationsMixin` decides what a train may do, and `clean_refresh.CleanRefreshMixin`
decides whether an approval survives a refresh. Neither is an object on its own: each is mixed into
the class of a host, which supplies the reads and records that the mixins ask for. A real host
supplies them from its own forge client, its own review records and its own operation journal.
This module supplies the least of them that lets a test drive the train over real git, a stub
forge and a stub CI read, without a real host:

- `TrainHost` is both mixins with the host members that they call. It is a `ports.TrainLane`. Its
  git runs through `_runner`, by default the product's own git client. Its forge is the stub that a
  test registers in `FORGE_BACKENDS` under the policy's `forge`, wrapped in `ForgeClient`. Its CI
  read, `_automerge_ci_status`, has no answer of its own: a test sets one.
- `Policy` is the repository record, `Context` the context of one operation, and `Pull` the record
  of one pull request. Each carries only the fields that the train and this host read.
- `REPOSITORIES` maps an alias to its policy. `execute` and `managed_checkout_context` read it.
- The description of a pull request and the identity of its claim are this module's own
  (`describe` and `TrainHost._claim_identity`): a claim is the part of the description above
  `---`, bound to the head that the description names. The train reads the identity only to
  compare two of them.
- `run_command` is the default runner by itself, for a test that fails one call and lets the
  rest through.

What this host reads of a member, `inspect_pr_by_index`, follows the rule that the train relies
on: the forge's head and base, the CI read of the exact pair, and, for a review over the
recorded base, the read of the run's own base when ancestry proves it. The CI-evidence answer is
the product's `ci.ci_evidence_answer`. The host has no classifier of changed paths: it reads a
range as classified while it changes at most `range_paths_limit` paths.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from merge_guard.executor import ci
from merge_guard.executor.clean_refresh import CleanRefreshMixin
from merge_guard.executor.contracts import (
    GIT_PATH,
    HOLD_LABEL,
    MAIN_BRANCH,
    PAGE_SIZE,
    SHA_RE,
    GateError,
    fail,
    fail_with,
    recorded_base,
)
from merge_guard.executor.merge_open_prs import SubprocessGit
from merge_guard.executor.train import TrainOperationsMixin

# The product's own git client, the object that `merge_open_prs.git_port` holds until a host sets
# another. This module keeps an instance of its own, so a test that replaces that seam cannot
# change what these tests run.
run_command = SubprocessGit().run

# The label that marks the merge candidate, which a repository whose CI narrows every other head
# runs in full.
CANDIDATE_LABEL = "gate/candidate"
# The fields of a claim, in the order that `describe` writes them.
CAPSULE_FIELDS = ("Intent", "Change", "Risk", "Verification")
_CAPSULE_MARKER = "Review-Capsule: v2"
# The claim identity of a description that is no claim of this module: a native pull request,
# whose body is quoted data, so an edit of it needs no new review.
NATIVE_CLAIM = hashlib.sha256(b"native-pr-v2\0").hexdigest()
# The account whose review the train reads, as (id, login).
DELEGATED_REVIEWER = (7, "reviewer-user")
_REVIEW_MARKER_RE = re.compile(
    r"<!-- delegated-review\.v1\n"
    r"run: ([A-Za-z0-9._:-]{1,160})\n"
    r"base: ([0-9a-f]{40})\n"
    r"worker: ([A-Za-z0-9._-]{1,80})\n"
    r"harness: ([A-Za-z0-9._-]{1,80})\n"
    r"model: ([A-Za-z0-9._:/+-]{1,160})\n"
    r"(?:claim: ([0-9a-f]{64})\n)?-->\Z"
)
_HTTP_STATUS_RE = re.compile(r"^HTTP/\S+\s+(\d{3})\b", re.MULTILINE)
# The pages of open pull requests that `list_open_pulls` reads at most.
MAX_PAGES = 20

# alias -> policy, and forge name -> stub. A test registers its own with `monkeypatch.setitem`.
REPOSITORIES: dict[str, Policy] = {}
FORGE_BACKENDS: dict[str, object] = {}


@dataclass(frozen=True)
class Policy:
    """The record of one repository: its identity, its checkout and the policies the train reads."""

    name: str
    remote_url: str
    managed_checkout: str
    task_root: str
    forge: str
    forge_repository: str
    automatic_review_workflow: str = ""
    review_disclosure_policy: str = ""
    review_reuse_policy: str = ""
    merge_batch_policy: str = ""
    merge_candidate_policy: str = ""


@dataclass(frozen=True)
class Context:
    """The context of one operation: the checkout, the branch it acts on and the repository."""

    cwd: Path
    branch: str
    policy: Policy


@dataclass(frozen=True)
class Pull:
    """The record of one pull request, as `contracts.PullRequest` asks."""

    index: int
    state: str
    base: str
    base_commit: str
    head: str
    repository: str
    title: str | None

    @property
    def is_draft(self) -> bool:
        return self.title is None or self.title.startswith(("WIP:", "[WIP]"))


def describe(fields: dict[str, str], head: str, base: str) -> str:
    """The description of a pull request whose claim is *fields*, at *head* on *base*."""
    claim = "\n".join([_CAPSULE_MARKER, *(f"{name}: {fields[name]}" for name in CAPSULE_FIELDS)])
    return f"{claim}\n---\nBase SHA: {base}\nHead SHA: {head}\n"


def _http_status(result: subprocess.CompletedProcess[str]) -> int | None:
    """The first status line of a forge response, or None for a failed call or none."""
    if result.returncode != 0:
        return None
    for stream in (result.stderr, result.stdout):
        if isinstance(stream, str) and (match := _HTTP_STATUS_RE.search(stream)):
            return int(match.group(1))
    return None


class ForgeClient:
    """A registered forge stub as the `ports.ForgePort` of the train.

    It reads a status from the stub's own response text, as a forge client does. Every other
    member is the stub's, looked up when it is called, so a test that replaces one on the stub
    replaces it here, and one that removes a member removes it here.
    """

    def __init__(self, stub: object) -> None:
        self._stub = stub

    def __getattr__(self, name: str) -> object:
        return getattr(self._stub, name)

    @staticmethod
    def http_status(result: subprocess.CompletedProcess[str], /) -> int | None:
        return _http_status(result)

    @staticmethod
    def response_is_2xx(result: subprocess.CompletedProcess[str], /) -> bool:
        status = _http_status(result)
        return status is not None and 200 <= status < 300


def _label_state(raw: object, label: str) -> bool | None:
    """Whether a label list carries *label*, or None when the list cannot be read."""
    if not isinstance(raw, list):
        return None
    found = False
    for item in raw:
        name = item.get("name") if isinstance(item, dict) else item
        if not isinstance(name, str) or not name:
            return None
        found = found or name == label
    return found


def _review_user(entry: dict[str, object]) -> tuple[int | None, str | None]:
    user = entry.get("user")
    if not isinstance(user, dict):
        return None, None
    user_id, login = user.get("id"), user.get("login")
    return (user_id if type(user_id) is int else None,
            login.lower() if isinstance(login, str) else None)


def _newest(entries: list[dict[str, object]]) -> dict[str, object] | None:
    """The newest review by its submission instant, then its id; None when there is none."""
    def key(entry: dict[str, object]) -> tuple[datetime, int]:
        raw = entry.get("submitted_at")
        when = datetime.fromisoformat(raw) if isinstance(raw, str) else datetime.min
        review_id = entry.get("id")
        return when.replace(tzinfo=None), review_id if type(review_id) is int else 0
    return max(entries, key=key, default=None)


class TrainHost(CleanRefreshMixin, TrainOperationsMixin):
    """The merge train with the host members that it calls, for tests only."""

    # A range that changes more paths than this reads as unclassified.
    range_paths_limit = 1000

    def __init__(self, runner: Callable[..., subprocess.CompletedProcess[str]] = run_command) -> None:
        self._runner = runner
        # True while `execute` runs an operation: the repository lock of a real host.
        self.repository_locked = False

    # -- the train lane ------------------------------------------------------

    @staticmethod
    def train_refusal(code: str, context: dict[str, object], /) -> Exception:
        return GateError(code, context)

    @staticmethod
    def _require_merge_profile(context: Context, evidence: dict[str, object], /,
                               **detail: object) -> None:
        """Where CI narrows every head that is no candidate, only the full run may land."""
        if not context.policy.merge_candidate_policy:
            return
        accepted = evidence.get("accepted_profile")
        if accepted != ci.STRONGEST_PROFILE:
            fail_with("PR_CI_NOT_GREEN", ci_verdict="green",
                      accepted_profile=accepted if isinstance(accepted, str) else None,
                      required_merge_profile=ci.STRONGEST_PROFILE, **detail)

    def inspect_pr_by_index(self, context: Context, pr: int, /, *,
                            review_base: str | None = None) -> dict[str, object]:
        """Read one open pull request before a merge, fetching its head and main."""
        pull = self.pull_by_index(context, pr)
        if (pull.repository != context.policy.forge_repository or pull.base != MAIN_BRANCH
                or pull.state != "open"):
            fail("PR_SELECTION_MISMATCH")
        if pull.is_draft:
            fail("PR_DRAFT")
        native = self._read_pr_state(context, pr)
        head = native.get("head")
        raw_head = head.get("sha") if isinstance(head, dict) else None
        if not isinstance(raw_head, str) or not SHA_RE.fullmatch(raw_head):
            fail("REMOTE_HEAD_INVALID")
        head_sha = raw_head.lower()
        if not isinstance(head, dict) or head.get("ref") != pull.head:
            fail("PR_SELECTION_MISMATCH")
        tracking = f"refs/remotes/origin/{pull.head}"
        if self._runner([GIT_PATH, "fetch", "origin", f"+refs/heads/{pull.head}:{tracking}"],
                        context.cwd).returncode != 0:
            fail("FETCH_FAILED")
        if self._run([GIT_PATH, "rev-parse", tracking], context.cwd,
                     "REMOTE_HEAD_INVALID").strip().lower() != head_sha:
            fail("REMOTE_HEAD_MISMATCH")
        self._fetch_main(context.cwd, "FETCH_FAILED")
        main = self._origin_main_head(context.cwd)
        if pull.base_commit != main:
            fail("STALE_BRANCH")
        recorded = recorded_base(native)
        if review_base not in (None, main) and review_base == recorded:
            if any(self._runner([GIT_PATH, "merge-base", "--is-ancestor", review_base, tip],
                                context.cwd).returncode != 0 for tip in (head_sha, main)):
                fail("STALE_BRANCH")
            projected = self._project(context, replace(pull, base_commit=review_base), native,
                                      head_sha, review_base, accept=(review_base, main))
            projected["_pull"] = pull
            return self._answer(context, projected)
        return self._answer(context, self._project(context, pull, native, head_sha, main))

    # -- what `inspect_pr_by_index` projects -----------------------------------

    def _run_base_within(self, cwd: Path, recorded: str, tip: str, run_base: str) -> bool | None:
        """Whether *run_base* lies between *recorded* and *tip*; None when *tip* is not here."""
        if self._runner([GIT_PATH, "cat-file", "-e", f"{tip}^{{commit}}"], cwd).returncode != 0:
            return None
        return all(self._runner([GIT_PATH, "merge-base", "--is-ancestor", older, newer],
                                cwd).returncode == 0
                   for older, newer in ((recorded, run_base), (run_base, tip)))

    def _ci_read(self, context: Context, pull: Pull, head_sha: str, *, candidate: bool,
                 accept: tuple[str, str] | None) -> dict[str, object]:
        keywords: dict[str, object] = {"merge_candidate": True} if candidate else {}
        if accept is not None:
            lower, tip = accept
            keywords["accept_run_base"] = lambda run_base: self._run_base_within(
                context.cwd, lower, tip, run_base)
        return self._automerge_ci_status(replace(context, branch=pull.head), pull, head_sha,
                                         **keywords)

    def _project(self, context: Context, pull: Pull, native: dict[str, object], head_sha: str,
                 base_sha: str, *, accept: tuple[str, str] | None = None) -> dict[str, object]:
        candidate = bool(context.policy.merge_candidate_policy) and (
            pull.head.startswith("train/")
            or _label_state(native.get("labels"), CANDIDATE_LABEL) is not False)
        status = self._ci_read(context, pull, head_sha, candidate=candidate, accept=accept)
        evidence = status.get("ci_evidence")
        evidence = evidence if isinstance(evidence, dict) else {}
        ci_state = str(status.get("verdict", "unavailable"))
        reason = evidence.get("reason_code")
        reason = reason if isinstance(reason, str) and reason in ci.CI_REASON_CODES else None
        conclusion = evidence.get("workflow_run_conclusion")
        reviews = self._list_pull_reviews(context, pull.index)
        claim = self._claim_identity(native.get("body"), head_sha,
                                     native_claim=self._native_claim_allowed(pull, native))
        latest = self._latest_delegated_review(reviews)
        rejected = (latest is not None
                    and str(latest.get("commit_id", "")).lower() == head_sha
                    and str(latest.get("state", "")).upper() == "REQUEST_CHANGES"
                    and (provenance := self._delegated_review_provenance(latest)) is not None
                    and claim is not None and provenance["claim_sha"] == claim)
        decision = self._review_decision_for_head(reviews, head_sha, base_sha, claim)
        ancestry = self._runner([GIT_PATH, "merge-base", "--is-ancestor", base_sha, head_sha],
                                context.cwd).returncode
        if decision == "changes_requested" or rejected:
            blocker = "PR_REVIEW_CHANGES_REQUESTED"
        elif native.get("mergeable") is False:
            blocker = "PR_NOT_MERGEABLE"
        elif ci_state != "green":
            blocker = reason or "PR_CI_NOT_GREEN"
        elif ancestry == 1:
            blocker = "PR_BASE_STALE"
        elif ancestry != 0:
            blocker = "PR_BASE_UNVERIFIED"
        elif decision != "approved":
            blocker = "PR_REVIEW_NOT_APPROVED"
        else:
            blocker = None
        projected: dict[str, object] = {
            "repository": context.policy.name, "pull_request": pull.index,
            "head_sha": head_sha, "base_sha": base_sha, "pr_state": "open",
            "ci_state": ci_state, "ci_reason": reason,
            "ci_run_conclusion": conclusion if isinstance(conclusion, str) else None,
            "review_state": decision, "mergeable": native.get("mergeable"), "claim_sha": claim,
            "blocking_reason": blocker, "_pull": pull, "_ci_status": status,
            **({"recorded_base_sha": recorded} if (recorded := recorded_base(native)) else {}),
        }
        if (reason == "CI_BASE_STALE" and recorded is not None and recorded != base_sha):
            # The review's read over the recorded base, bound to a run base that ancestry proves.
            projected["_review_ci_status"] = self._ci_read(
                context, replace(pull, base_commit=recorded), head_sha, candidate=candidate,
                accept=(recorded, base_sha))
        judged = self._answer_status(projected).get("ci_evidence")
        if (isinstance(judged, dict) and judged.get("reason_code") == "CI_PROFILE_INSUFFICIENT"
                and judged.get("workflow_run_conclusion") == "success"
                and not (context.policy.merge_candidate_policy and ci.admits_narrowed_run(judged))):
            projected["_range_classified"] = len(self._git_port().diff_paths(
                str(context.cwd), recorded or pull.base_commit, head_sha,
                merge_base=True)) <= self.range_paths_limit
        return projected

    def _automerge_ci_status(self, context: Context, pull: Pull, head_sha: str,
                             **keywords: object) -> dict[str, object]:
        """The CI read of *head_sha* on `pull.base_commit`. A test sets its own."""
        raise AssertionError(f"no CI read is set for #{pull.index} at {head_sha}")

    @staticmethod
    def _answer_status(projected: dict[str, object]) -> dict[str, object]:
        for key in ("_review_ci_status", "_ci_status"):
            status = projected.get(key)
            if isinstance(status, dict):
                return status
        return {"verdict": projected.get("ci_state")}

    def _answer(self, context: Context, projected: dict[str, object]) -> dict[str, object]:
        """Add the CI-evidence answer of the read, as the product rule gives it."""
        pull = projected["_pull"]
        recorded = projected.get("recorded_base_sha")
        own = (isinstance(pull, Pull) and pull.index == projected["pull_request"]
               and projected["base_sha"] in {pull.base_commit, recorded})
        answer = ci.ci_evidence_answer(
            self._answer_status(projected),
            pull_request=pull.index if own else None,
            head_sha=str(projected["head_sha"]),
            main_tip=pull.base_commit if own else None,
            recorded_base=recorded if isinstance(recorded, str) else None,
            narrowed_policy=bool(context.policy.merge_candidate_policy),
            range_known=projected.get("_range_classified") is not False,
        )
        projected["ci_review_accepted"] = answer.state == "accepted"
        projected["ci_evidence_answer"] = answer.state
        projected["ci_evidence_reason"] = answer.reason
        return projected

    @staticmethod
    def _git_port() -> SubprocessGit:
        return SubprocessGit()

    # -- dispatch ------------------------------------------------------------

    def managed_checkout_context(self, alias: str) -> Context:
        """The context of a train operation: the repository's checkout, on main."""
        policy = REPOSITORIES.get(alias)
        if policy is None:
            fail("USAGE")
        return Context(cwd=Path(policy.managed_checkout), branch=MAIN_BRANCH, policy=policy)

    def execute(self, operation: str, alias: str, *,
                train_request: dict[str, object]) -> dict[str, object]:
        """Run one train operation on the repository *alias*."""
        context = self.managed_checkout_context(alias)
        operations = {"train-build": self.train_build,
                      "train-member-merge": self.train_member_merge,
                      "train-close": self.train_close}
        if operation not in operations:
            fail("USAGE")
        self.repository_locked = True
        try:
            return operations[operation](context, train_request)
        finally:
            self.repository_locked = False

    # -- git -----------------------------------------------------------------

    def _run(self, argv: list[str], cwd: Path, code: str) -> str:
        """The output of one git call, or the refusal *code* when it fails."""
        finished = self._runner(argv, cwd)
        if finished.returncode != 0 or not isinstance(finished.stdout, str):
            fail(code)
        return finished.stdout

    def _fetch_main(self, cwd: Path, code: str) -> None:
        argv = [GIT_PATH, "fetch", "origin", f"{MAIN_BRANCH}:refs/remotes/origin/{MAIN_BRANCH}"]
        if self._runner(argv, cwd).returncode != 0:
            fail(code)

    def _origin_main_head(self, cwd: Path) -> str:
        main = self._run([GIT_PATH, "rev-parse", "origin/main"], cwd, "ORIGIN_MAIN_INVALID").strip()
        if not SHA_RE.fullmatch(main):
            fail("ORIGIN_MAIN_INVALID")
        return main.lower()

    def _auto_merge(self, cwd: Path, before: str, head: str) -> tuple[str, list[str]]:
        """The tree of *head* merged into *before*, and the paths that conflict."""
        result = self._runner([GIT_PATH, "merge-tree", "--write-tree", "-z", "--name-only",
                               before, head], cwd)
        if result.returncode not in (0, 1) or not isinstance(result.stdout, str):
            fail("RESOLUTION_RECOMPUTE_FAILED")
        entries = result.stdout.split("\0")
        tree = entries[0].strip()
        if not SHA_RE.fullmatch(tree):
            fail("RESOLUTION_RECOMPUTE_FAILED")
        conflicting: list[str] = []
        for entry in entries[1:]:
            if not entry:
                break
            conflicting.append(entry)
        return tree, sorted(set(conflicting))

    # -- the forge -----------------------------------------------------------

    @staticmethod
    def _backend_for(policy: Policy) -> ForgeClient:
        stub = FORGE_BACKENDS.get(policy.forge)
        if stub is None:
            fail("INTERNAL_ERROR")
        return ForgeClient(stub)

    def _refresh_forge_auth(self, cwd: Path, policy: Policy) -> None:
        """The stub forge needs no credential."""

    def _read_pr_state(self, context: Context, index: int) -> dict[str, object]:
        result = self._backend_for(context.policy).read_pr_state(
            self._runner, context.cwd, context.policy.forge_repository, index)
        try:
            record = json.loads(result.stdout) if result.returncode == 0 else None
        except (TypeError, json.JSONDecodeError):
            record = None
        if not isinstance(record, dict):
            fail("PR_STATE_UNAVAILABLE")
        return record

    def pull_by_index(self, context: Context, index: int) -> Pull:
        if type(index) is not int or index <= 0:
            fail("PR_EXACT_MATCH_REQUIRED")
        record = self._read_pr_state(context, index)
        base, head, title = record.get("base"), record.get("head"), record.get("title")
        if (record.get("number") != index or not isinstance(record.get("state"), str)
                or not isinstance(base, dict) or not isinstance(head, dict)
                or not isinstance(base.get("ref"), str)
                or not SHA_RE.fullmatch(str(base.get("sha", "")))
                or not isinstance(head.get("ref"), str) or not head["ref"]
                or (title is not None and not isinstance(title, str))):
            fail("PR_SELECTION_MISMATCH")
        return Pull(index=index, state=str(record["state"]), base=base["ref"],
                    base_commit=str(base["sha"]).lower(), head=head["ref"],
                    repository=context.policy.forge_repository, title=title)

    def list_open_pulls(self, policy: Policy, cwd: Path) -> list[Pull]:
        backend = self._backend_for(policy)
        pulls: list[Pull] = []
        for page in range(1, MAX_PAGES + 1):
            result = backend.list_pulls(self._runner, cwd, policy.forge_repository, page, PAGE_SIZE)
            if result.returncode != 0:
                fail("PR_LIST_FAILED")
            try:
                rows = json.loads(result.stdout)
            except json.JSONDecodeError:
                fail("PR_LIST_INVALID")
            if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
                fail("PR_LIST_INVALID")
            for row in rows:
                if (not isinstance(row, dict) or type(row.get("index")) is not int
                        or not SHA_RE.fullmatch(str(row.get("base-commit", "")))):
                    fail("PR_LIST_INVALID")
                pulls.append(Pull(index=row["index"], state=row["state"], base=row["base"],
                                  base_commit=row["base-commit"], head=row["head"],
                                  repository=policy.forge_repository, title=row.get("title")))
            if len(rows) < PAGE_SIZE:
                return pulls
        fail("PR_PAGINATION_LIMIT")

    @staticmethod
    def same_branch_pull(pulls: list[Pull], context: Context) -> Pull | None:
        matching = [pull for pull in pulls if pull.head == context.branch]
        if len(matching) > 1:
            fail("PR_EXACT_MATCH_AMBIGUOUS")
        if not matching:
            return None
        pull = matching[0]
        if (pull.repository != context.policy.forge_repository or pull.base != MAIN_BRANCH
                or pull.state != "open"):
            fail("PR_SELECTION_MISMATCH")
        return pull

    @staticmethod
    def _queue_hold(raw: object) -> bool | None:
        return _label_state(raw, HOLD_LABEL)

    def _ensure_classification_labels(self, context: Context, desired: set[str]) -> None:
        """Create each label in *desired* that the forge does not have yet."""
        backend = self._backend_for(context.policy)

        def available() -> set[str]:
            listed = backend.list_labels(self._runner, context.cwd, context.policy.forge_repository)
            if listed.returncode != 0:
                fail("PR_CLASSIFICATION_LABEL_UNCONFIRMED")
            return {row["name"] for row in json.loads(listed.stdout)}

        for name in sorted(desired - available()):
            backend.create_label(self._runner, context.cwd, context.policy.forge_repository,
                                 name, "ededed", "")
        if not desired <= available():
            fail("PR_CLASSIFICATION_LABEL_UNCONFIRMED")

    # -- reviews and claims ----------------------------------------------------

    def _list_pull_reviews(self, context: Context, index: int) -> list[dict[str, object]]:
        backend = self._backend_for(context.policy)
        reviews: list[dict[str, object]] = []
        for page in range(1, MAX_PAGES + 1):
            result = backend.list_reviews(self._runner, context.cwd,
                                          context.policy.forge_repository, index, page, PAGE_SIZE)
            rows = json.loads(result.stdout) if result.returncode == 0 else None
            if not isinstance(rows, list):
                fail("REVIEW_LIST_UNAVAILABLE")
            reviews.extend(rows)
            if len(rows) < PAGE_SIZE:
                return reviews
        fail("REVIEW_LIST_UNAVAILABLE")

    @staticmethod
    def _latest_delegated_review(reviews: list[dict[str, object]]) -> dict[str, object] | None:
        """The newest live approval or change request of the delegated reviewer, stale or not."""
        return _newest([entry for entry in reviews
                        if str(entry.get("state", "")).upper() in {"APPROVED", "REQUEST_CHANGES"}
                        and entry.get("dismissed") is False
                        and _review_user(entry) == DELEGATED_REVIEWER])

    @staticmethod
    def _delegated_review_provenance(entry: dict[str, object], *,
                                     base_sha: str | None = None) -> dict[str, str] | None:
        """The marker of a delegated review: who reviewed which base and claim."""
        body = entry.get("body")
        match = _REVIEW_MARKER_RE.search(body) if isinstance(body, str) else None
        if match is None or (base_sha is not None and match.group(2) != base_sha):
            return None
        return dict(zip(("run_id", "base_sha", "worker", "harness", "model", "claim_sha"),
                        match.groups(), strict=True))

    @staticmethod
    def _review_decision_for_head(reviews: list[dict[str, object]], head_sha: str,
                                  base_sha: str, claim_sha: str | None) -> str:
        """`approved`, `changes_requested` or `not_approved` for the exact pair."""
        decisive: dict[int, dict[str, object]] = {}
        for entry in reviews:
            user_id, _login = _review_user(entry)
            if (user_id is None or entry.get("stale") is not False
                    or entry.get("dismissed") is not False
                    or str(entry.get("state", "")).upper() not in {"APPROVED", "REQUEST_CHANGES"}):
                continue
            decisive[user_id] = _newest([entry, *([decisive[user_id]] if user_id in decisive else [])])
        reviewer_id, _login = DELEGATED_REVIEWER
        for user_id, entry in decisive.items():
            if user_id != reviewer_id and str(entry.get("state")).upper() == "REQUEST_CHANGES":
                return "changes_requested"
        delegated = decisive.get(reviewer_id)
        if (delegated is None or str(delegated.get("commit_id", "")).lower() != head_sha.lower()
                or (provenance := TrainHost._delegated_review_provenance(
                    delegated, base_sha=base_sha)) is None
                or claim_sha is None or provenance["claim_sha"] != claim_sha):
            return "not_approved"
        if str(delegated.get("state")).upper() == "REQUEST_CHANGES":
            return "changes_requested"
        return "approved"

    @staticmethod
    def _native_claim_allowed(pull: Pull, native: dict[str, object]) -> bool:
        """Whether the claim of *pull* is a native one: a Renovate branch or label.

        A label list that cannot be read refuses, so the read of a member fails closed.
        """
        labels = native.get("labels", [])
        names = [item.get("name") if isinstance(item, dict) else item
                 for item in (labels if isinstance(labels, list) else [None])]
        if not all(isinstance(name, str) and name for name in names):
            fail("PR_HARNESS_LABEL_READ_FAILED")
        return pull.head.startswith("renovate/") or "renovate" in names

    @staticmethod
    def _claim_identity(description: object, head_sha: str, *,
                        native_claim: bool = False) -> str | None:
        """The identity of the claim in *description* at *head_sha*, or None when there is none."""
        if not isinstance(description, str) or not description.strip():
            return None
        claim, separator, landing = description.partition("\n---\n")
        if not claim.startswith(_CAPSULE_MARKER) or not separator:
            if native_claim and not description.lstrip().startswith(_CAPSULE_MARKER):
                return NATIVE_CLAIM
            return None
        if f"Head SHA: {head_sha.lower()}\n" not in landing:
            return None
        return hashlib.sha256(claim.encode("utf-8")).hexdigest()

    @staticmethod
    def _build_pr_description_v2(fields: dict[str, str], head: str, base: str,
                                 _checks: list[str]) -> str:
        return describe(fields, head, base)

    # -- results ---------------------------------------------------------------

    @staticmethod
    def _success(context: Context, operation: str, index: int | None) -> dict[str, object]:
        return {"ok": True, "operation": operation, "repository": context.policy.forge_repository,
                "branch": context.branch, **({"pull_index": index} if index is not None else {})}

    @staticmethod
    def _record_lifecycle(policy: Policy, operation: str, event_name: str, *,
                          branch: str | None = None, revision: str | None = None,
                          pull_request: int | None = None) -> None:
        """Append one event to `$OPERATION_LOG_ROOT/gate/<operation>.jsonl`, when that is set.

        The event names the lane by a digest of the repository and *branch*, never by the branch.
        """
        root = os.environ.get("OPERATION_LOG_ROOT")
        if not root:
            return
        attributes: dict[str, object] = {"operation": operation}
        if branch is not None:
            lane = json.dumps([policy.name, branch], separators=(",", ":")).encode("ascii")
            attributes["lane_key"] = hashlib.sha256(lane).hexdigest()
        if revision is not None:
            attributes["revision"] = revision
        if pull_request is not None:
            attributes["pull_request"] = pull_request
        directory = Path(root) / "gate"
        directory.mkdir(parents=True, exist_ok=True)
        event = {"event_name": event_name, "attributes": attributes,
                 "parent_run_id": os.environ.get("OPERATION_LOG_PARENT_ID")}
        with (directory / f"{operation}.jsonl").open("a", encoding="utf-8") as journal:
            journal.write(json.dumps(event) + "\n")
