"""Run merge-guard for one repository: publish the review status, or merge.

Ported from mikomiel/ci-burst `scripts/github_pr_automation.py` at main
31a0fefe: the same trusted-context guard, listing/deep-collection split,
revocation ordering, unchanged-status dedup, merge postcondition and
one-merge-per-run, with the repository constants replaced by the consumer's
policy file.

The engine reads the forge only through the port in ``forge.py``; the GitHub
and Forgejo adapters answer it.

Local execution is a dry run. Writes need `--apply` *and* a trusted workflow
context bound to the default branch, so a pull-request run cannot publish or
merge.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from . import batch, dispatch, reasons
from . import policy as mg
from .forge import ApiError, Forge, MergeLanded
from .github import GitHub  # noqa: F401 -- importable from here, as before the port

#: GitHub puts "_" in the login of an enterprise managed user, between the name
#: and the short code of the enterprise.
SAFE_LOGIN = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")
MAINTAINER_PERMISSIONS = {"write", "maintain", "admin"}
#: A Forgejo login can also hold ".", and Forgejo reports the
#: permission of a repository owner as "owner". These apply on Forgejo only.
FORGEJO_SAFE_LOGIN = SAFE_LOGIN | {"."}
FORGEJO_MAINTAINER_PERMISSIONS = MAINTAINER_PERMISSIONS | {"owner"}


def _forge_name(api: Forge) -> str:
    """The adapter's forge. An object without a name is read as GitHub, as before the port."""
    return getattr(api, "name", "github")


def maintainer_ids(api: Forge, reviews: Any, author: str) -> set[int]:
    """Numeric ids the API confirms have write, maintain or admin permission.

    Reviews are pre-filtered before the API call: human identity, not the
    author, a decisive state and a login usable as an API path segment. The
    permission payload must name the same user id, and each user is asked once.
    On Forgejo a login can also hold ".", and "owner" also counts.
    """
    if not isinstance(reviews, list):
        raise ApiError("reviews_unusable")
    forgejo = _forge_name(api) == "forgejo"
    alphabet = FORGEJO_SAFE_LOGIN if forgejo else SAFE_LOGIN
    granted = FORGEJO_MAINTAINER_PERMISSIONS if forgejo else MAINTAINER_PERMISSIONS
    ids: set[int] = set()
    seen: set[int] = set()
    for item in reviews:
        if not isinstance(item, dict):
            raise ApiError("review_unusable")
        user = item.get("user")
        if not isinstance(user, dict):
            raise mg.Unusable("review_user_unusable")
        if not isinstance(item.get("state"), str):
            raise mg.Unusable("unknown_review_state")
        login = user.get("login")
        if (user.get("type") != "User" or login == author
                or item.get("state") not in mg.DECISIVE):
            continue
        if (not isinstance(login, str) or not login
                or any(char not in alphabet for char in login)
                # On Forgejo, a leading "." or a ".." could name another path.
                or (forgejo and (login.startswith(".") or ".." in login))):
            raise ApiError("maintainer_identity_unusable")
        if type(user.get("id")) is not int:
            raise mg.Unusable("invalid_review_identity")
        if user["id"] in seen:
            continue
        seen.add(user["id"])
        permission = api.request(f"collaborators/{login}/permission")
        named = permission.get("user") if isinstance(permission, dict) else None
        if (not isinstance(named, dict) or named.get("id") != user["id"]
                or not isinstance(permission.get("permission"), str)):
            raise ApiError("maintainer_permission_unproven")
        if permission["permission"] in granted:
            ids.add(user["id"])
    return ids


def with_edit_state(api: Forge, pr: dict[str, Any], reviews: list[Any],
                    maintainers: set[int], policy: mg.Policy) -> list[Any]:
    """The reviews, with ``edit_state`` on each approval that the verdict counts.

    Only a policy with ``require_reviewed_head`` reads it: any other gets
    ``reviews`` back, and the forge is not asked. The line is never read from the
    REST body. ``edit_state`` is built here from one answer of the forge, and a
    key of that name that a review already carried is dropped, so nothing else
    can supply it.

    The approvals are those of ``mg.approvals_at_head`` for these maintainers,
    joined to the answer by review id. One that the answer lacks, and a record
    that is not usable, are refused: a review is never read as unedited because
    the forge was silent. A pull request with no such approval has nothing to
    read, so the forge is not asked.
    """
    if not policy.require_reviewed_head:
        return reviews
    counted = {item["id"] for item in mg.approvals_at_head(
        reviews, pr["head"]["sha"], pr["user"]["login"], maintainers, policy)}
    states = api.review_edit_state(pr["number"]) if counted else {}
    attached: list[Any] = []
    for item in reviews:
        review = {key: value for key, value in item.items() if key != "edit_state"}
        if item["id"] in counted:
            state = states.get(item["id"]) if isinstance(states, dict) else None
            if not mg.edit_state_usable(state):
                raise ApiError("review_edit_state_unusable")
            review["edit_state"] = {"body": state["body"],
                                    "last_edited_at": state["last_edited_at"]}
        attached.append(review)
    return attached


def _carried_review(reviews: list[Any], head: str, policy: mg.Policy) -> str | None:
    """The configured reviewer's latest decisive review, when it approved an older head."""
    latest: dict[str, Any] | None = None
    for item in reviews:
        if not isinstance(item, dict):
            continue
        user = item.get("user")
        if not isinstance(user, dict) or not mg.is_configured_reviewer(user, policy):
            continue
        if item.get("state") not in mg.DECISIVE or type(item.get("id")) is not int:
            continue
        if latest is None or item["id"] > latest["id"]:
            latest = item
    if latest is None or latest["state"] != "APPROVED":
        return None
    commit = latest.get("commit_id")
    if not mg.valid_sha(commit) or commit == head:
        return None
    return commit


def _patch_snapshot(comparison: Any) -> list[tuple[Any, Any, Any, Any]] | None:
    """Every file's own patch, or None when any patch is missing (binary, too large)."""
    if not isinstance(comparison, dict):
        return None
    items = comparison.get("files")
    if not isinstance(items, list):
        return None
    snapshot = []
    for item in items:
        if not isinstance(item, dict) or "patch" not in item:
            return None
        snapshot.append((item.get("filename"), item.get("previous_filename"),
                         item.get("status"), item.get("patch")))
    return sorted(snapshot, key=lambda row: (str(row[0]), str(row[1])))


def carried_heads(api: Forge, pr: dict[str, Any], reviews: list[Any],
                  policy: mg.Policy) -> set[str]:
    """Heads the reviewer approved whose own change is identical to the current one.

    Both sides are the same comparison shape: the current base against the head,
    and the current base against the older head. That is the pull request's own
    change in each case, including renames and conflict-resolution merges.

    A policy that turns ``carry_unchanged_diff`` off gets no carry at all: an
    unchanged patch is not an approval of the commit that carries it, and that
    repository binds every approval to its own head. So does one that requires
    the reviewed head, whose attestation names exactly one commit.
    """
    if not policy.carry_unchanged_diff or policy.require_reviewed_head:
        return set()
    old = _carried_review(reviews, pr["head"]["sha"], policy)
    if old is None:
        return set()
    base, head = pr["base"]["sha"], pr["head"]["sha"]
    current = _patch_snapshot(api.compare(base, head))
    previous = _patch_snapshot(api.compare(base, old))
    if current is None or previous is None or not current:
        return set()
    changed = pr.get("changed_files")
    # The compare endpoint returns at most 300 files without paging. A truncated
    # list would compare only the visible files, so a difference past the cap
    # could carry an approval it should not.
    if type(changed) is not int or changed < 1 or len(current) != changed:
        return set()
    if len(current) >= 300 or len(previous) >= 300:
        return set()
    return {old} if current == previous else set()


#: How long the reads of one run may wait for a forge that does not answer. The job
#: has ten minutes, and it still has to write the pending statuses after the reads.
MAX_SILENCE_SECONDS = 120.0


class Silence:
    """Refuses further reads once the forge left too many of them without an answer.

    A call that ended without an answer counts with its whole time, so also with the
    answered requests before the failed one. A call that ended in any other way does
    not count, so a long list of pull requests alone does not use the time up.
    """

    def __init__(self) -> None:
        self.seconds = 0.0

    def read(self, call: Callable[..., Any], *args: Any) -> Any:
        if self.seconds >= MAX_SILENCE_SECONDS:
            raise ApiError("forge_read_time_exhausted")
        started = time.perf_counter()
        try:
            return call(*args)
        except ApiError as exc:
            if exc.error_class in ("timeout", "no_status"):
                self.seconds += time.perf_counter() - started
            raise


def _detail(exc: ApiError | mg.Unusable) -> dict[str, Any]:
    return exc.detail if isinstance(exc, ApiError) else {}


@dataclass(frozen=True)
class Unread:
    """An open pull request that could not be read, and the heads seen on it, newest last."""

    number: Any
    heads: list[str]
    error: ApiError | mg.Unusable


def _read_pull(api: Forge, number: Any, mismatch: str | None = None) -> dict[str, Any]:
    """One pull request, read now. ``mismatch`` replaces the code for a wrong number."""
    pr = api.pull(number)
    if not isinstance(pr, dict):
        raise ApiError(f"{_forge_name(api)}_pull_unreadable")
    # Without a number the answer proves nothing. Each caller refuses it, with its own code.
    if pr.get("number") not in (None, number):
        raise ApiError(mismatch or f"{_forge_name(api)}_pull_number_mismatch")
    return pr


def _named_head(pr: Any, policy: mg.Policy) -> str | None:
    """The head that an answer names for an open pull request, usable or not.

    An answer that fails the scope check can still name a head that another pull
    request carries. A readable other base branch left the scope.
    """
    if not isinstance(pr, dict) or pr.get("state") == "closed":
        return None
    now, base = pr.get("head"), pr.get("base")
    head = now.get("sha") if isinstance(now, dict) else None
    ref = base.get("ref") if isinstance(base, dict) else None
    in_scope = not isinstance(ref, str) or ref == policy.base_branch
    return head if in_scope and mg.valid_sha(head) else None


def _deep_read(api: Forge, number: Any, heads: list[str], policy: mg.Policy,
               request: dispatch.Request | None) -> dict[str, Any] | None:
    """One pull request with its review evidence, or None when it closed meanwhile.

    The head it carries now is added to ``heads`` before anything else is read.
    """
    pr = _read_pull(api, number, "request_target_changed" if request else None)
    if request and not request.matches(pr, policy):
        raise ApiError("request_target_changed")
    if pr.get("state") == "closed" and pr.get("number") is not None:
        return None
    head = _named_head(pr, policy)
    if head is not None:
        heads.append(head)
    if not mg.pull_scope(pr, policy):
        raise ApiError(f"{_forge_name(api)}_pull_scope_unusable")
    pr["reviews"] = api.reviews(pr["number"])
    pr["head_committed_at"] = api.commit_time(pr["head"]["sha"])
    pr["maintainers"] = sorted(maintainer_ids(api, pr["reviews"], pr["user"]["login"]))
    pr["reviews"] = with_edit_state(api, pr, pr["reviews"], set(pr["maintainers"]), policy)
    pr["carried_heads"] = sorted(carried_heads(api, pr, pr["reviews"], policy))
    pr["base_changed_at"] = None
    # Evidence that the verdict cannot use is a failure of this pull request.
    if mg.review_plan([pr], policy)[pr["head"]["sha"]][0] == "success":
        # Only an approval that would count is worth the read.
        pr["base_changed_at"] = api.base_changed_at(number)
        mg.review_plan([pr], policy)
    return pr


def collect_reviews(api: Forge, known_heads: set[str] | Counter[str], policy: mg.Policy,
                    request: dispatch.Request | None = None,
                    unread: list[Unread] | None = None,
                    silence: Silence | None = None,
                    only: int | None = None) -> list[dict[str, Any]]:
    """List first (recording every head), then deep-read each open pull, oldest first.

    A pull request that cannot be read goes to ``unread`` and the others are
    still read. Without that list, the first failure ends the collection. A
    listing that is not usable always does.

    ``known_heads`` gets every head once for each listed pull request that
    carries it, as listed or as read, so a ``Counter`` sees a shared head even
    when one of its pull requests cannot be read. With ``only``, the listing still
    gives every head, and that pull request alone is read.

    The four refusal codes for a listing and a pull request name the forge:
    ``github_...`` is unchanged on GitHub, and Forgejo gets ``forgejo_...``.
    """
    forge = _forge_name(api)
    silence = silence or Silence()
    listing = api.pulls()
    if not isinstance(listing, list):
        raise ApiError(f"{forge}_pull_listing_unusable")
    listed = [entry.get("head") if isinstance(entry, dict) else None for entry in listing]
    usable = [head["sha"] for head in listed
              if isinstance(head, dict) and mg.valid_sha(head.get("sha"))]
    known_heads.update(usable)
    if len(usable) != len(listing):
        raise ApiError(f"{forge}_pull_listing_head_unusable")
    # The adapters read every page first, so this is the order of the whole list.
    listing = sorted(listing, key=lambda entry: (
        entry["number"] if type(entry.get("number")) is int else float("inf")))
    if request:
        # Preserve the shared-head refusal without deep-reading unrelated pulls.
        listing = [entry for entry in listing if entry["head"]["sha"] == request.head]
        if len(listing) != 1 or listing[0].get("number") != request.number:
            raise ApiError("request_target_not_unique")
    if only is not None:
        listing = [entry for entry in listing if entry.get("number") == only]
    snapshot: list[dict[str, Any]] = []
    for entry in listing:
        number, heads = entry.get("number"), [entry["head"]["sha"]]
        pr = None
        try:
            pr = silence.read(_deep_read, api, number, heads, policy, request)
        except (ApiError, mg.Unusable) as exc:
            if unread is None:
                raise
            unread.append(Unread(number, heads, exc))
        known_heads.update(set(heads[1:]) - {heads[0]})
        if pr is not None:
            snapshot.append(pr)
    return snapshot


def run_review(api: Forge, policy: mg.Policy, apply: bool, event_head: str | None) -> dict[str, Any]:
    known = {event_head} if mg.valid_sha(event_head) else set()
    unread: list[Unread] = []
    silence = Silence()
    try:
        snapshot = collect_reviews(api, known, policy, unread=unread, silence=silence)
        plan = mg.review_plan(snapshot, policy)
        set_aside: dict[str, str] = {}
        for pr in snapshot:
            head = pr["head"]["sha"]
            try:
                current = silence.read(_read_pull, api, pr["number"])
            except ApiError as exc:
                unread.append(Unread(pr["number"], [head], exc))
                continue
            if not mg.same_refs(pr, current, policy):
                # A normal race. The head it moved to can belong to another pull
                # request in this run, so that one is no longer decided either.
                now = current.get("head")
                moved = now.get("sha") if isinstance(now, dict) else None
                for sha in {head, moved} if mg.valid_sha(moved) else {head}:
                    set_aside[sha] = "review_snapshot_refs_changed"
        for item in unread:
            set_aside.update(dict.fromkeys(item.heads, "review_snapshot_unavailable"))
        # Only for a head this run knows, and never over a stricter verdict.
        for head in known & set_aside.keys():
            if plan.get(head, ("success",))[0] == "success":
                plan[head] = ("pending", set_aside[head])
        # A head whose review verdict is a success can still be blocked by a
        # required check that never ran. The roll-up then simply lacks the
        # context, so the status has to name it (#14); a present-but-red run
        # stays the checks context's signal, not this one.
        approved = sorted({pr["head"]["sha"] for pr in snapshot
                           if plan[pr["head"]["sha"]][0] == "success"})
        for head in approved:
            try:
                missing = mg.missing_required_check(
                    silence.read(api.check_runs, head), head, policy)
            except (mg.Unusable, ApiError) as exc:
                # A check snapshot that cannot be read for this head is local to
                # it: the other heads still get their status, and this one names
                # the reason instead of aborting the whole run. ApiError covers
                # transport failures and incomplete pagination as well.
                plan[head] = ("pending", f"required_check_unknown: {exc}")
                continue
            if missing is not None:
                plan[head] = ("pending", f"required_check_missing: {missing}")
    except (ApiError, mg.Unusable):
        if apply:
            for head in sorted(known):
                try:
                    api.publish(head, "pending", "review_snapshot_unavailable")
                except ApiError:
                    pass
        raise
    for head in known - plan.keys():
        plan[head] = ("pending", "no_open_pull_carries_head")
    if apply:
        # Every non-success verdict first. A failed revocation aborts before any
        # success is published, so a broken context cannot leave an old green.
        failed: ApiError | None = None
        for head, (state, reason) in sorted(plan.items()):
            if state == "success":
                continue
            try:
                api.publish(head, state, reason)
            except ApiError as exc:
                failed = failed or exc
        if failed:
            raise ApiError("review_publication_incomplete", failed.status,
                           failed.error_class) from failed
        for head, (state, reason) in sorted(plan.items()):
            if state == "success":
                api.publish(head, state, reason)
    if unread:
        # Every other head has its verdict; the run still fails, so that an
        # operator sees the pull request that could not be read.
        raise unread[0].error
    return {"heads": {head: verdict for head, verdict in plan.items()}}


#: Cleanup is best effort and must never threaten the report of a proven merge:
#: the job that merges has ten minutes, so the close attempt is bounded in both
#: requests and wall-clock time, and whatever is left is reported as unclosed.
MAX_CLOSES = 3
CLOSING_DEADLINE_SECONDS = 20.0


def close_referenced_issues(api: Forge, pull_number: int) -> tuple[list[int], list[int], bool]:
    """Close the issues the forge itself says this merge closes, if still open.

    The forge parses the body; the engine never does. GitHub skips its own
    auto-close when the identity that performs the merge lacks `issues: write`,
    so this repeats the same authoritative list (`closingIssuesReferences`)
    instead of reimplementing the parser.
    """
    closed: list[int] = []
    refused: list[int] = []
    unread = False
    # The budget starts before the list read: the read is cleanup traffic too.
    deadline = time.monotonic() + CLOSING_DEADLINE_SECONDS
    try:
        numbers = api.closing_issues(pull_number)
    except (ApiError, mg.Unusable):
        # The merge is proven; a cleanup that could not be evaluated is reported
        # as unread rather than as "this merge names no issues".
        return closed, refused, True
    for index, number in enumerate(numbers):
        if index >= MAX_CLOSES or time.monotonic() >= deadline:
            # Named but not attempted: reported, never silently dropped.
            refused.extend(numbers[index:])
            break
        if number == pull_number:
            continue
        try:
            issue = api.request(f"issues/{number}")
            if (not isinstance(issue, dict) or issue.get("pull_request")
                    or issue.get("state") != "open"):
                continue
            api.close_issue(number)
            closed.append(number)
        except (ApiError, mg.Unusable):
            refused.append(number)
    return closed, refused, unread


def _evidence(api: Forge, current: dict[str, Any], policy: mg.Policy,
              comparison: Any = None) -> tuple[Any, ...]:
    """Everything that the merge decision for one pull request needs, read now."""
    head, author = current["head"]["sha"], current["user"]["login"]
    reviews = api.reviews(current["number"])
    maintainers = maintainer_ids(api, reviews, author)
    reviews = with_edit_state(api, current, reviews, maintainers, policy)
    comparison = comparison or api.compare(current["base"]["sha"], head)
    carried = carried_heads(api, current, reviews, policy)
    approved = carried or mg.approvals_at_head(reviews, head, author, maintainers, policy)
    base_changed_at = api.base_changed_at(current["number"]) if approved else None
    return (current, reviews, api.check_runs(head), api.statuses(head), comparison,
            maintainers, policy, carried, base_changed_at)


def _decide(api: Forge, current: dict[str, Any], policy: mg.Policy,
            comparison: Any = None) -> tuple[bool, str]:
    return mg.merge_decision(*_evidence(api, current, policy, comparison))


class MergeRunFailed(ApiError):
    """The first error of a merge run that landed nothing, or of a preview of one.

    ``decisions`` is what the run would have returned.
    """

    def __init__(self, error: ApiError | mg.Unusable, decisions: Any) -> None:
        super().__init__(str(error), getattr(error, "status", None),
                         getattr(error, "error_class", None))
        self.decisions = decisions


#: GitHub computes the mergeability in the background, and the first read of a pull
#: request starts that. One run waits this long, for this many pull requests.
MERGEABILITY_WAIT_SECONDS = 5.0
MAX_MERGEABILITY_WAITS = 3
MERGEABILITY = {"behind": "behind", "dirty": "conflict", "blocked": "blocked",
                "unstable": "unstable"}


def _mergeability(pr: dict[str, Any]) -> str:
    """The state behind ``mergeability_not_clean``, as one of our own words."""
    state = pr.get("mergeable_state")
    if pr.get("mergeable") is None or state == "unknown":
        return "not_computed"
    known = MERGEABILITY.get(state) if isinstance(state, str) else None
    return known or ("conflict" if pr["mergeable"] is False else "other")


def _count_move(counts: Counter[str], pr: Any, head: str, policy: mg.Policy) -> None:
    """Count the head a pull request moved to, so that a later one is refused as shared."""
    now = _named_head(pr, policy)
    if now is not None and now != head:
        counts[now] += 1


def _landed(api: Forge, number: int, head: str, policy: mg.Policy,
            counts: Counter[str]) -> bool | None:
    """Whether this head is merged into the base branch, or None when that is unknown."""
    try:
        pr = _read_pull(api, number)
    except (ApiError, mg.Unusable):
        return None
    _count_move(counts, pr, head, policy)
    if pr.get("number") is None:
        return None
    if pr.get("merged") is False:
        return False
    now, base = pr.get("head"), pr.get("base")
    return True if (pr.get("merged") is True and pr.get("state") == "closed"
                    and isinstance(now, dict) and now.get("sha") == head
                    and isinstance(base, dict) and base.get("ref") == policy.base_branch) else None


def _merge(api: Forge, decision: dict[str, Any], current: dict[str, Any], policy: mg.Policy,
           counts: Counter[str]) -> ApiError | None:
    """Merge, and record what is proven. The error comes back unless the merge landed.

    The text of the commit comes from ``current``, the read that the decision used.

    Only an answer that refuses the request, together with a pull request that is
    not merged, proves that nothing lands: after a lost answer or a server error
    the forge can still complete the merge.
    """
    number, head = decision["number"], decision["head"]
    try:
        api.merge(number, head, *mg.merge_text(current, policy))
    except ApiError as exc:
        decision.update(exc.detail)
        landed = (True if isinstance(exc, MergeLanded)
                  else _landed(api, number, head, policy, counts))
        if landed is not True:
            decision["reason"] = str(exc)
            refused = exc.status is not None and 400 <= exc.status < 500 and exc.status != 408
            if landed is None or not refused:
                decision["merge_unproven"] = True
            return exc
        decision["merge_error"] = str(exc)
    decision["merged"] = True
    return None


@dataclass
class _Queue:
    """The open pull requests that one run decides, oldest first, and what it found."""

    api: Forge
    policy: mg.Policy
    request: dispatch.Request | None = None
    #: Also hand out a pull request whose base branch moved on, with the new base.
    stale: bool = False
    #: Read this pull request alone, and go on after a blocker to find the others.
    only: int | None = None
    #: Give every pull request a reason, also after the base branch could not be read.
    every: bool = False
    base_error: ApiError | mg.Unusable | None = None
    silence: Silence = field(default_factory=Silence)
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[ApiError | mg.Unusable] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)

    def unreadable(self, decision: dict[str, Any], exc: ApiError | mg.Unusable) -> None:
        if self.request:
            raise exc
        self.errors.append(exc)
        self.refuse(decision, str(exc), **_detail(exc))

    def refuse(self, decision: dict[str, Any], reason: str, **detail: Any) -> bool:
        """Record why the gate refuses, and say whether this pull request is settled."""
        if self.only is None:
            decision.update(detail, reason=reason)
            return True
        blockers = decision.setdefault("blockers", [])
        if all(item["code"] != reason for item in blockers):
            blockers.append({"code": reason, **detail})
        return False

    def undecided(self) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
        """Each pull request that needs the merge decision: its record, and the pull read now.

        Any other one already has its reason in ``decisions``. The caller can act on
        one before the next is read, so each read sees what that changed.
        """
        api, policy, request, silence = self.api, self.policy, self.request, self.silence
        counts, waits = self.counts, MAX_MERGEABILITY_WAITS
        unread: list[Unread] = []
        snapshot = collect_reviews(api, counts, policy, request, None if request else unread,
                                   silence, self.only)
        plan = mg.review_plan(snapshot, policy)
        for item in unread:
            self.decisions.append({"number": item.number, "head": item.heads[-1],
                                   "eligible": False, "merged": False})
            self.unreadable(self.decisions[-1], item.error)
        for pr in snapshot:
            head, base, number = pr["head"]["sha"], pr["base"]["sha"], pr["number"]
            decision = {"number": number, "head": head, "eligible": False, "merged": False}
            self.decisions.append(decision)
            if counts[head] > 1 and self.refuse(decision, "shared_head"):
                continue
            if plan[head][0] != "success" and self.refuse(decision, plan[head][1]):
                continue
            if self.base_error:
                self.unreadable(decision, self.base_error)
                continue
            # The list view carries no mergeable/changed_files: re-read the PR.
            try:
                current = silence.read(api.pull, number)
                _count_move(counts, current, head, policy)
                if (waits and mg.same_refs(pr, current, policy)
                        and _mergeability(current) == "not_computed"):
                    waits -= 1
                    time.sleep(MERGEABILITY_WAIT_SECONDS)
                    current = silence.read(api.pull, number)
                    _count_move(counts, current, head, policy)
            except (ApiError, mg.Unusable) as exc:
                self.unreadable(decision, exc)
                continue
            tip = None
            try:
                changed = (not mg.same_refs(pr, current, policy)
                           or (request and not request.matches(current, policy)))
                if not changed:
                    # GitHub names the base as it was at the last update of the pull request.
                    tip = api.branch_head(policy.base_branch)
                    changed = tip != base and not (self.stale and mg.valid_sha(tip))
            except (ApiError, mg.Unusable) as exc:
                self.unreadable(decision, exc)
                self.base_error = exc
                if self.every:
                    continue
                return  # Every pull request needs the base branch.
            # There is no tip when the pull request itself changed: nothing is left to decide.
            if changed and (self.refuse(decision, "refs_changed") or not mg.valid_sha(tip)):
                continue
            yield decision, {**current, "base": {**current["base"], "sha": tip}}


def run_merge(api: Forge, policy: mg.Policy, apply: bool) -> list[dict[str, Any]]:
    """Merge the oldest eligible pull request, and say why each older one was not.

    A dry run decides every open pull request, each one alone against the base as it
    is now. An applied run merges the first eligible one of that list. It reads that
    one again just before the merge, and leaves it out when its refs changed.

    A pull request that cannot be read, or whose merge the forge refused, gets the
    error code as its reason, and the run goes on. A merge that may have landed
    stops it, because the base may have moved, and so does a base branch that
    cannot be read. When nothing landed (in a dry run: when nothing is eligible, or
    the base branch could not be read), the first such error ends the run. An
    explicit request has one target, so there every error ends the run.
    """
    request = None
    if policy.request_sender_id is not None:
        if not trusted_context(policy, "merge"):
            raise ApiError("request_context_required")
        request = dispatch.receive(api, policy)
    queue = _Queue(api, policy, request, every=not apply)
    errors, decisions = queue.errors, queue.decisions
    for decision, current in queue.undecided():
        try:
            eligible, reason = queue.silence.read(_decide, api, current, policy)
            if eligible and apply and not request:
                # The merge call names the head, but not the base branch.
                latest = queue.silence.read(api.pull, decision["number"])
                _count_move(queue.counts, latest, decision["head"], policy)
                if not mg.same_refs(current, latest, policy):
                    eligible, reason = False, "refs_changed"
        except (ApiError, mg.Unusable) as exc:
            queue.unreadable(decision, exc)
            continue
        decision.update(eligible=eligible, reason=reason)
        if reason == "mergeability_not_clean":
            decision["mergeability"] = _mergeability(current)
        if eligible and apply:
            if request:
                request.confirm(api, policy)
            error = _merge(api, decision, current, policy, queue.counts)
            if error is not None:
                errors.append(error)
                if request or decision.get("merge_unproven"):
                    break
                continue
            if request:
                break  # Only the requested merge. No separate issue writes.
            closed, refused, unread = close_referenced_issues(api, decision["number"])
            # Present only when there is something to report, so an ordinary merge
            # keeps the envelope the fixture cases and consumers already know.
            if closed:
                decision["issues_closed"] = closed
            if refused:
                decision["issues_unclosed"] = refused
            if unread:
                decision["issues_unread"] = True
            # One admitted merge per run; the base moved, so the next run decides.
            break
    if errors and (queue.base_error or not any(
            item["merged" if apply else "eligible"] for item in decisions)):
        raise MergeRunFailed(errors[0], decisions) from errors[0]
    return decisions


#: The most members of a previewed batch.
MAX_BATCH_SIZE = 8


def _batch_candidate(api: Forge, current: dict[str, Any],
                     policy: mg.Policy) -> tuple[batch.Candidate | None, str]:
    """The pull request as a member, or the reason of the gate that keeps it out.

    A batch saves the base update. A pull request that is behind the base is therefore
    decided against the commit it started from, by the same decision as any other.
    """
    base, head = current["base"]["sha"], current["head"]["sha"]
    comparison = api.compare(base, head)
    ancestor = comparison.get("merge_base_commit") if isinstance(comparison, dict) else None
    start = ancestor.get("sha") if isinstance(ancestor, dict) else None
    if (mg.valid_sha(start) and start != base
            and current.get("mergeable_state") in ("clean", "behind")):
        current = {**current, "mergeable_state": "clean", "base": {**current["base"], "sha": start}}
        comparison = api.compare(start, head)
    eligible, reason = _decide(api, current, policy, comparison)
    if not eligible and reason != "sensitive_paths":
        return None, reason
    paths = mg.changed_paths(comparison, current["changed_files"], current["base"]["sha"])
    return batch.Candidate(current["number"], head, tuple(paths), not eligible), reason


def run_batch(api: Forge, policy: mg.Policy) -> dict[str, Any]:
    """Show which pull requests could land together, and why each other one could not.

    Nothing is written. A read that fails ends the run with an error after all the
    others, because the counts are then not complete.
    """
    queue = _Queue(api, policy, stale=True)
    ready: list[tuple[dict[str, Any], batch.Candidate]] = []
    for decision, current in queue.undecided():
        try:
            candidate, reason = queue.silence.read(_batch_candidate, api, current, policy)
        except (ApiError, mg.Unusable) as exc:
            queue.unreadable(decision, exc)
            continue
        decision["reason"] = reason
        if reason == "mergeability_not_clean":
            decision["mergeability"] = _mergeability(current)
        if candidate is not None:
            ready.append((decision, candidate))
    candidates = [candidate for _, candidate in ready]
    planned = batch.plan(candidates, MAX_BATCH_SIZE)
    for decision, candidate in ready:
        decision["reason"] = planned.left_out.get(candidate.number)  # None: a member.
    left_out = [{name: value for name, value in item.items() if name not in ("eligible", "merged")}
                for item in queue.decisions if item["reason"] is not None]
    result = {
        "batch": [{"number": item.number, "head": item.head} for item in planned.members],
        "left_out": left_out,
        "ready": len(ready),
        "reasons": dict(Counter(item["reason"] for item in left_out)),
        "empty_by_order": not planned.members and any(
            batch.plan(pair, 2).members for pair in combinations(candidates, 2)),
    }
    if queue.errors:
        raise MergeRunFailed(queue.errors[0], result) from queue.errors[0]
    return result


def _unlisted_state(api: Forge, number: int, policy: mg.Policy) -> str | None:
    """Why the list of open pull requests does not have this one.

    None means that it belongs there now, so it changed during the run.
    """
    try:
        pr = _read_pull(api, number)
    except ApiError as exc:
        # The list was readable, so this is not a missing permission.
        if exc.status == 404:
            return "not_found"
        raise
    state, merged, base = pr.get("state"), pr.get("merged"), pr.get("base")
    ref = base.get("ref") if isinstance(base, dict) else None
    known = (state == "open" and isinstance(ref, str)
             or state == "closed" and type(merged) is bool)
    if pr.get("number") is None or not known:
        raise ApiError(f"{_forge_name(api)}_pull_scope_unusable")
    if state == "closed":
        return "merged" if merged else "closed"
    if ref != policy.base_branch:
        return "other_base"
    return "draft" if pr.get("draft") is True else None


#: The conclusions with which ``explain`` shows a check as failed.
_FAILED = frozenset({"failure", "timed_out", "startup_failure"})


def _explained_checks(runs: Any, statuses: Any, head: str,
                      policy: mg.Policy) -> dict[str, dict[str, Any]]:
    """For each code about check runs: the fields that ``explain`` adds to its blocker.

    ``checks`` holds the names. ``state`` says how to show the runs: it picks a
    text and is no part of the decision.
    """
    found: dict[str, tuple[list[str], list[dict[str, Any]]]] = {}
    try:
        for code, names, runs_of_code in mg.check_findings(runs, statuses, head, policy):
            if names:
                entry = found.setdefault(code, ([], []))
                entry[0].extend(names)
                entry[1].extend(runs_of_code)
    except mg.Unusable:
        pass  # The decision gives this code itself.

    def failed(run: dict[str, Any]) -> bool:
        return run.get("status") == "completed" and run.get("conclusion") in _FAILED

    # A failed run is never green, so it is under one of the codes.
    any_failed = any(failed(run) for _, blocking in found.values() for run in blocking)
    result: dict[str, dict[str, Any]] = {}
    for code, (names, blocking) in found.items():
        result[code] = {"checks": list(dict.fromkeys(names))}
        if not blocking:  # A missing run.
            continue
        if any(map(failed, blocking)):
            result[code]["state"] = "failed"
        elif all(run.get("status") == "completed" for run in blocking):
            result[code]["state"] = "not_passed"
        # On Forgejo a job that waits for a failed one is not finished, and never runs.
        elif not any_failed:
            result[code]["state"] = "unfinished"
    return result


def run_explain(api: Forge, policy: mg.Policy, number: int) -> dict[str, Any]:
    """Every blocker of one pull request, found by the code that decides a merge.

    Nothing is written. The first blocker is the reason that a merge run gives. A
    read that fails is a blocker too, and ends the run with an error, because what
    it hides is unknown.
    """
    queue = _Queue(api, policy, only=number)
    accepted = None
    for decision, current in queue.undecided():
        try:
            evidence = queue.silence.read(_evidence, api, current, policy)
        except (ApiError, mg.Unusable) as exc:
            queue.unreadable(decision, exc)
            continue
        # Grouped by code first: ``refuse`` keeps only the first record of a code.
        checks = _explained_checks(evidence[2], evidence[3], current["head"]["sha"], policy)
        for code in mg.merge_blockers(*evidence):
            state = ({"mergeability": _mergeability(current)}
                     if code == "mergeability_not_clean" else
                     {"state": "draft"} if code == "pull_not_ready" and current["draft"] else
                     checks.get(code, {}))
            queue.refuse(decision, code, **state)
        accepted = mg.merge_decision(*evidence)[1]
    found = queue.decisions[0] if queue.decisions else {"head": None}
    if not found.get("blockers") and accepted is None:
        # The listing has every open pull request into the base branch, and not this one.
        try:
            why = queue.silence.read(_unlisted_state, api, number, policy)
            queue.refuse(found, "pull_not_ready", **({"state": why} if why else {}))
        except ApiError as exc:
            queue.unreadable(found, exc)
    blockers = found.get("blockers", [])
    result = {"number": number, "head": found["head"], "eligible": not blockers,
              "reason": blockers[0]["code"] if blockers else accepted,
              "blockers": reasons.describe(blockers)}
    if queue.errors:
        raise MergeRunFailed(queue.errors[0], result) from queue.errors[0]
    return result


def trusted_context(policy: mg.Policy, mode: str) -> bool:
    """Writes only from the pinned default-branch workflow file."""
    workflow = policy.review_workflow if mode == "review" else policy.merge_workflow
    events = ({"workflow_run", "schedule", "pull_request_target"} if mode == "review"
              else {"workflow_run", "schedule"})
    if mode == "merge" and policy.request_sender_id is not None:
        events = {"repository_dispatch"}
    return (
        os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("GITHUB_REPOSITORY") == policy.repository
        and os.environ.get("GITHUB_EVENT_NAME") in events
        and os.environ.get("GITHUB_REF") == f"refs/heads/{policy.base_branch}"
        and os.environ.get("GITHUB_REF_PROTECTED") == "true"
        and os.environ.get("GITHUB_WORKFLOW_REF") ==
        f"{policy.repository}/.github/workflows/{workflow}@refs/heads/{policy.base_branch}"
    )
