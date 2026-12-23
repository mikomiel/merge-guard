"""Policy decisions for merge-guard: a parameterised port of ci-burst's gate.

Ported from mikomiel/ci-burst `scripts/pr_policy.py` at main 31a0fefe. The
logic is deliberately kept: same snapshot checks, same review precedence, same
allowlist model. What changed is only where the rules live — a consumer's
`.github/merge-guard.toml` instead of module constants — plus the fixes the
shared engine needs (reviewer id, segment-aware globbing, root-level dependency
manifests).

Native `reviewDecision` is never an input: it is derived by GitHub and drops
approvals on a new commit in ways this gate cannot verify from a snapshot.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

ACTIONS_APP_ID = 15368
DECISIVE = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})
REVIEW_STATES = DECISIVE | {"COMMENTED", "PENDING"}
DEPENDENCY_MANIFESTS = frozenset({
    "requirements.txt", "requirements-dev.txt", "uv.lock", "poetry.lock",
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "go.sum", "Cargo.lock",
})
SEVERITY = {"success": 0, "pending": 1, "failure": 2}
#: The forges a policy can name. There is no default: see :func:`require_forge`.
FORGES = ("github", "forgejo")
#: How the gate merges. Both forge APIs take these words.
MERGE_METHODS = ("squash", "merge")
#: The creator the gate trusts for its own status, as (login, type). On GitHub
#: it is the identity that a workflow using the repository token writes as. A
#: Forgejo adapter reports a status written by its own account this way.
GATE_PUBLISHER = ("github-actions[bot]", "Bot")
GITHUB_ACTIONS_USER_ID = 41898282
# A review and the commit it names are timestamped by different clocks: the
# review's server timestamp by the forge, the commit's own committer date by
# whoever authored it. Clock skew between them must not reject a genuine
# approval, and 300 s allows limited clock skew and nothing more. It is a
# plausibility check, not a proof: a head timestamped inside the tolerance, or
# one whose date was written to look older, still reads as approved
# (issue #20).
REVIEW_ASSOCIATION_TOLERANCE_SECONDS = 300


class Unusable(ValueError):
    """A complete policy decision cannot be established from these inputs."""


def unknown_fields(data: Any) -> list[str]:
    """Fields the schema does not accept, as dotted paths.

    A missing or mistyped known section is left to :func:`load_policy`, which
    reports it as ``policy_missing_field``; this function only reports the
    fields nothing reads.
    """
    if not isinstance(data, dict):
        raise Unusable("policy_not_a_table")
    found = [key for key in data if key not in KNOWN_FIELDS]
    for section, allowed in KNOWN_FIELDS.items():
        value = data.get(section)
        if value is None:
            continue
        if not isinstance(value, dict):
            continue
        found += [f"{section}.{key}" for key in value if key not in allowed]
    return found


@dataclass(frozen=True)
class Policy:
    repository: str
    base_branch: str
    reviewer_id: int
    reviewer_login: str
    reviewer_type: str
    required_checks: tuple[str, ...]
    gate_context: str
    ordinary_paths: tuple[str, ...]
    dependency_update_exemption: bool
    review_workflow: str
    merge_workflow: str
    # Defaults on so an existing consumer keeps the behaviour it pinned. A
    # repository that must bind the approval to the commit itself turns it off
    # and then a new commit always needs a new approval.
    carry_unchanged_diff: bool
    # The forge the policy names, or None when the file names none. A file
    # written before the key existed still loads; whatever opens the forge then
    # has to name it (require_forge), because there is no default forge.
    forge: str | None = None
    # Off by default, so a policy built directly keeps the rule it had. On, an
    # approval counts only when its unedited body ends with a line that names
    # the head (docs/design/reviewed-head.md). It never carries.
    require_reviewed_head: bool = False
    request_sender_id: int | None = None
    require_app_approval: bool = False
    merge_method: str = "squash"


#: Every field the schema accepts. An unknown field is a refusal, not a warning:
#: a typo would otherwise silently change which rule runs. ``docs/cli.md`` owns
#: the prose and ``tests/test_contract.py`` pins these sets against it.
KNOWN_FIELDS: dict[str, frozenset[str]] = {
    "repository": frozenset({"name", "base_branch", "forge", "merge_method"}),
    "review": frozenset({
        "reviewer_id", "reviewer_login", "reviewer_type", "required_checks",
        "gate_context", "review_workflow", "merge_workflow", "carry_unchanged_diff",
        "require_reviewed_head", "request_sender_id", "require_app_approval",
    }),
    "paths": frozenset({"ordinary", "dependency_update_exemption"}),
}
#: Accepted today, removed when the clean-refresh rule replaces it.
DEPRECATED_FIELDS = frozenset({"review.carry_unchanged_diff"})


def load_policy(data: Any) -> Policy:
    unknown = unknown_fields(data)
    if unknown:
        raise Unusable("policy_unknown_field: " + ", ".join(sorted(unknown)))
    try:
        repo = data["repository"]
        review = data["review"]
        paths = data.get("paths", {})
        repository = repo["name"]
        base_branch = repo["base_branch"]
        forge = repo.get("forge")
        merge_method = repo.get("merge_method", "squash")
        reviewer_id = review["reviewer_id"]
        reviewer_login = review["reviewer_login"]
        reviewer_type = review.get("reviewer_type", "Bot")
        checks = review["required_checks"]
        gate = review.get("gate_context", "review")
        ordinary = paths.get("ordinary", [])
        exemption = bool(paths.get("dependency_update_exemption", False))
        review_workflow = review.get("review_workflow", "merge-guard-review.yml")
        merge_workflow = review.get("merge_workflow", "merge-guard-merge.yml")
        carry = review.get("carry_unchanged_diff", True)
        reviewed_head = review.get("require_reviewed_head", False)
    except (KeyError, TypeError, AttributeError) as exc:
        raise Unusable(f"policy_missing_field: {exc}") from exc
    if not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise Unusable("policy_repository_invalid")
    if not all(isinstance(x, str) and x for x in (base_branch, reviewer_login, reviewer_type, gate,
                                                  review_workflow, merge_workflow)):
        raise Unusable("policy_identity_invalid")
    if type(reviewer_id) is not int or reviewer_id < 1:
        raise Unusable("policy_reviewer_id_invalid")
    if not isinstance(checks, (list, tuple)) or not checks or not all(
            isinstance(x, str) and x for x in checks):
        raise Unusable("policy_required_checks_invalid")
    if not isinstance(ordinary, (list, tuple)) or not all(
            isinstance(x, str) and bool(x) for x in ordinary):
        raise Unusable("policy_ordinary_paths_invalid")
    for pattern in ordinary:
        # `ordinary` reads `**` only as a trailing `/**`, after a directory that it
        # compares literally. Anywhere else `**` would act like `*`, and a `*` before
        # it would match nothing, so the rule that runs is not the rule that was written.
        directory = pattern.removesuffix("/**")
        if "**" in directory or (directory != pattern and "*" in directory):
            raise Unusable(f"policy_ordinary_paths_invalid: {pattern!r} uses `**` in an unsupported "
                           "place; write `DIR/**` for everything under DIR, a path without `*`, or "
                           "`*` for a part of one path segment")
    if not isinstance(data.get("paths", {}).get("dependency_update_exemption", False), bool):
        raise Unusable("policy_dependency_exemption_invalid")
    if type(carry) is not bool:
        raise Unusable("policy_carry_unchanged_diff_invalid")
    if type(reviewed_head) is not bool:
        raise Unusable("policy_require_reviewed_head_invalid")
    if reviewed_head and carry:
        # The carry finds the older head through `commit_id`, the field that the
        # switch stops trusting, and the key is true when absent. Retired with
        # the key (docs/design/reviewed-head.md, "Carry and refresh").
        raise Unusable("policy_reviewed_head_requires_carry_off")
    if merge_method not in MERGE_METHODS:
        raise Unusable("policy_merge_method_invalid")
    if merge_method == "merge" and carry:
        raise Unusable("policy_merge_method_requires_carry_off")
    if forge is not None and forge not in FORGES:
        raise Unusable("policy_forge_invalid")
    app_only = review.get("require_app_approval", False)
    if type(app_only) is not bool:
        raise Unusable("policy_require_app_approval_invalid")
    if app_only and (forge != "github" or reviewer_type != "Bot"
                     or reviewer_id == GITHUB_ACTIONS_USER_ID or reviewer_login == GATE_PUBLISHER[0]):
        raise Unusable("policy_app_approval_requires_github_bot")
    sender = review.get("request_sender_id")
    if "request_sender_id" in review:
        if type(sender) is not int or sender < 1 or sender in (reviewer_id, GITHUB_ACTIONS_USER_ID):
            # Never the reviewer or the shared github-actions[bot] account.
            raise Unusable("policy_request_sender_invalid")
        if (forge != "github" or base_branch != "main" or reviewer_type != "Bot"
                or not reviewed_head or exemption
                or not re.fullmatch(r"[A-Za-z0-9_-]+\.ya?ml", merge_workflow)):
            raise Unusable("policy_request_requires_strict_github")
    return Policy(repository, base_branch, reviewer_id, reviewer_login, reviewer_type,
                  tuple(checks), gate, tuple(ordinary), exemption,
                  review_workflow, merge_workflow, carry, forge, reviewed_head, sender, app_only,
                  merge_method)


def require_forge(policy: Policy, named: str | None = None) -> Policy:
    """The policy with its forge named, or a refusal: there is no default forge.

    ``named`` is a forge named outside the file, for example by the composite
    action's run line. The two must agree when both are present, so a surface
    cannot silently retarget a policy written for the other forge.

    The reviewed-head rule reads a review's edit state, which only the GitHub
    adapter can read in this release. The forge may be unnamed when the file is
    loaded, so the refusal belongs here, once the forge is known.
    """
    if named is not None and named not in FORGES:
        raise Unusable("policy_forge_invalid")
    if policy.forge is None and named is None:
        raise Unusable("policy_forge_missing")
    if policy.forge is not None and named is not None and named != policy.forge:
        raise Unusable("policy_forge_conflict")
    forge = policy.forge or named
    if policy.require_reviewed_head and forge == "forgejo":
        raise Unusable("policy_reviewed_head_forge_unsupported")
    # A merge commit on GitHub needs the reviewed-head rule, so it waits for the forge too.
    if policy.merge_method == "merge" and forge == "github" and not policy.require_reviewed_head:
        raise Unusable("policy_merge_method_requires_reviewed_head")
    return replace(policy, forge=forge)


def valid_sha(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) is not None


def is_configured_reviewer(user: dict[str, Any], policy: Policy) -> bool:
    return (user.get("id"), user.get("login"), user.get("type")) == (
        policy.reviewer_id, policy.reviewer_login, policy.reviewer_type)


def _timestamp(value: Any, unusable: str) -> datetime:
    """An ISO 8601 instant with an explicit offset; a trailing ``Z`` is UTC.

    A timestamp without an offset cannot be ordered against the other side, so
    it counts as unusable rather than being guessed at.
    """
    if not isinstance(value, str) or not value:
        raise Unusable(unusable)
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        raise Unusable(unusable) from None
    if stamp.tzinfo is None:
        raise Unusable(unusable)
    return stamp


def newest_base_change(entries: list[Any], kind: str, names: frozenset[str]) -> str | None:
    """The time of the newest entry whose ``kind`` is in ``names``, or None without one.

    ``entries`` is the complete list of a forge. An entry that cannot be judged is
    a refusal: it could be the base change.
    """
    newest: tuple[datetime, str] | None = None
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get(kind), str):
            raise Unusable("base_change_unusable")
        if entry[kind] in names:
            stamp = _timestamp(entry.get("created_at"), "base_change_unusable")
            if newest is None or stamp > newest[0]:
                newest = stamp, entry["created_at"]
    return newest[1] if newest else None


#: A line of an approval's body is a candidate for the reviewed-head line when,
#: without its leading spaces and tabs, it starts with this key in any case.
#: ``docs/design/reviewed-head.md`` ("The line") owns the grammar.
_REVIEWED_HEAD_KEY = "reviewed-head"
#: The only line that attests: this exact case, one space, 40 lowercase hex.
_REVIEWED_HEAD_LINE = re.compile(r"Reviewed-Head: ([0-9a-f]{40})")


def reviewed_head_code(body: str, head: str) -> str | None:
    """Why an approval body does not attest ``head``, or None when its line does.

    The code is ``reviewed_head_missing``, ``reviewed_head_malformed`` or
    ``reviewed_head_mismatch``. The body is split at LF only: ``splitlines``
    would also split at CR and at the Unicode line separators. Each line loses
    one trailing CR, then its trailing spaces and tabs, and the empty lines at
    the end are ignored. Exactly one line may be a candidate, it must be the
    last line, and that line must match the pattern from its first character:
    a leading space, a short or upper-case value, or text after it never counts.
    """
    lines = []
    for raw in body.split("\n"):
        line = raw.removesuffix("\r")
        lines.append(line.rstrip(" \t"))
    while lines and not lines[-1]:
        lines.pop()
    candidates = [index for index, line in enumerate(lines)
                  if line.lstrip(" \t")[:len(_REVIEWED_HEAD_KEY)].lower() == _REVIEWED_HEAD_KEY]
    if not candidates:
        return "reviewed_head_missing"
    # One candidate, and it is the last line: a second one or a later line breaks it.
    match = _REVIEWED_HEAD_LINE.fullmatch(lines[-1])
    if candidates != [len(lines) - 1] or match is None:
        return "reviewed_head_malformed"
    if match.group(1) != head:
        return "reviewed_head_mismatch"
    return None


def edit_state_usable(state: Any) -> bool:
    """Whether ``state`` is a record of ``Forge.review_edit_state``.

    It holds the raw Markdown ``body`` and ``last_edited_at``, which is None only
    for a review that was never edited. Any other value of the key, an absent key
    included, is not a usable record: it is never read as "unedited".
    """
    return (isinstance(state, dict) and isinstance(state.get("body"), str)
            and "last_edited_at" in state
            and (state["last_edited_at"] is None or isinstance(state["last_edited_at"], str)))


def _review_reviewed_head_code(item: dict[str, Any], head: str) -> str | None:
    """The ``reviewed_head_*`` code for one approval of ``head``, or None when it attests.

    The engine attaches ``edit_state`` from one response of the forge. REST has
    no edit time, so a review without a usable attachment is refused here, and
    the engine refuses it first. Any edit refuses, the reviewer's own included,
    and an edited body is not parsed.
    """
    state = item.get("edit_state")
    if not edit_state_usable(state):
        raise Unusable("review_edit_state_unusable")
    if state["last_edited_at"] is not None:
        return "reviewed_head_edited"
    return reviewed_head_code(state["body"], head)


def _latest_decisive(reviews: list[Any], author: str, maintainers: Any,
                     policy: Policy) -> dict[int, dict[str, Any]]:
    """The latest decisive review of each trusted identity, by user id.

    Trusted is the configured reviewer, or a user whose id is in ``maintainers``.
    The pull request author never counts. Every review is validated, counted or
    not, so a malformed one is refused whoever wrote it.

    GitHub documents ``commit_id`` null for a commit that no longer exists. Such
    a review can still request changes or withdraw a change request, but as an
    approval it is for no head: null never equals one.
    """
    latest: dict[int, dict[str, Any]] = {}
    for item in reviews:
        if not isinstance(item, dict):
            raise Unusable("invalid_review")
        user = item.get("user")
        if not isinstance(user, dict) or type(user.get("id")) is not int:
            raise Unusable("invalid_review_identity")
        if type(item.get("id")) is not int or item["id"] < 1:
            raise Unusable("invalid_review_id")
        state = item.get("state")
        if not isinstance(state, str) or state not in REVIEW_STATES:
            raise Unusable("unknown_review_state")
        trusted = is_configured_reviewer(user, policy) or (
            user.get("type") == "User" and user["id"] in maintainers)
        if not trusted or user.get("login") == author or state not in DECISIVE:
            continue
        if "commit_id" not in item or not (
                item["commit_id"] is None or valid_sha(item["commit_id"])):
            raise Unusable("invalid_review_commit")
        previous = latest.get(user["id"])
        if previous is None or item["id"] > previous["id"]:
            latest[user["id"]] = item
    return latest


def _counts_as_approval(item: dict[str, Any], policy: Policy) -> bool:
    # Decide after selecting the latest review. A human approval can withdraw
    # that person's earlier veto even when only the App may grant approval.
    return item["state"] == "APPROVED" and (
        not policy.require_app_approval or is_configured_reviewer(item["user"], policy))


def approvals_at_head(reviews: Any, head: str, author: str, maintainers: Any,
                      policy: Policy) -> list[dict[str, Any]]:
    """The approvals of ``head`` that :func:`review_verdict` weighs.

    These are the latest decisive reviews of the trusted identities that are
    eligible to approve with ``commit_id`` equal to ``head``, before the timestamp
    check and the line. The engine reads the edit state of exactly these, so
    the definition of a counted approval has one owner.
    """
    if not valid_sha(head) or not isinstance(reviews, list) or not author:
        raise Unusable("invalid_review_snapshot")
    if not isinstance(maintainers, (set, frozenset)):
        raise Unusable("invalid_maintainer_set")
    return [item for item in _latest_decisive(reviews, author, maintainers, policy).values()
            if _counts_as_approval(item, policy) and item["commit_id"] == head]


def review_verdict(reviews: Any, head: str, author: str, maintainers: Any, policy: Policy,
                   head_committed_at: str, carried: Any = frozenset(),
                   base_changed_at: str | None = None) -> tuple[str, str]:
    """Latest decisive state per verified identity; any change request blocks.

    ``maintainers`` holds numeric user ids the API verified as write/maintain/
    admin (or owner, on Forgejo). Association labels alone never grant that
    authority, and a review by the pull request author never counts.

    An approval of ``head`` counts only when the review could have seen it. The
    forge may reassign a review's ``commit_id`` to a commit that did not exist
    at submission time, and ``original_commit_id`` is null in observed data, so
    ``head_committed_at`` is required rather than optional: a caller that cannot
    supply it cannot get ``approved_at_head``.

    An approval of ``head`` and a carried one count only when they were submitted
    after ``base_changed_at``, the newest change of the base branch: another base
    gives another diff. None says that the base never changed, so a caller that
    acts on a success must have read it (``Forge.base_changed_at``). Both times
    come from the forge's clock, so there is no tolerance, and an approval of the
    same second does not count.

    With ``policy.require_reviewed_head`` an approval of ``head`` that passes
    the timestamp check must also attest the head: its review carries
    ``edit_state`` (see :func:`_review_reviewed_head_code`), unedited, with a last
    line that names ``head``.

    The rank is a change request, then an approval that counts, then the code of
    the newest approval that was set aside (``reviewed_head_*``, or
    ``approval_before_base_change`` when nothing else is wrong with it), then
    ``current_head_approval_required``. An approval of an earlier head that does
    not carry is never examined, so it keeps that last reason. A bad line is a
    reason, never an :class:`Unusable`.
    """
    if not valid_sha(head) or not isinstance(reviews, list) or not author:
        raise Unusable("invalid_review_snapshot")
    if not isinstance(maintainers, (set, frozenset)):
        raise Unusable("invalid_maintainer_set")
    if not isinstance(carried, (set, frozenset)):
        raise Unusable("invalid_carried_set")
    head_committed = _timestamp(head_committed_at, "invalid_head_commit_time")
    base_changed = (None if base_changed_at is None
                    else _timestamp(base_changed_at, "base_change_unusable"))
    if not policy.carry_unchanged_diff or policy.require_reviewed_head:
        # The runner never supplies carry evidence under this policy. Zeroing it
        # here as well means a direct caller of this function cannot reintroduce
        # it, so the guarantee does not depend on one call site remembering. The
        # reviewed-head rule never carries: it needs `carry_unchanged_diff` off,
        # and a policy built without `load_policy` is held to that here.
        carried = frozenset()
    latest = _latest_decisive(reviews, author, maintainers, policy)
    if any(x["state"] == "CHANGES_REQUESTED" for x in latest.values()):
        return "failure", "changes_requested"
    attested = False
    set_aside: list[tuple[int, str]] = []
    for item in latest.values():
        if not _counts_as_approval(item, policy):
            continue
        code = None
        at_head = item["commit_id"] == head
        if at_head:
            submitted = _timestamp(item.get("submitted_at"), "invalid_review_submitted_at")
            try:
                tolerated = submitted + timedelta(seconds=REVIEW_ASSOCIATION_TOLERANCE_SECONDS)
            except OverflowError:
                raise Unusable("invalid_review_submitted_at") from None
            if tolerated < head_committed:
                # The commit did not exist when this approval was written, so
                # the approval says nothing about it. Let the carried branch and
                # the final refusal decide instead of inventing a success.
                continue
            if policy.require_reviewed_head:
                code = _review_reviewed_head_code(item, head)
        elif item["commit_id"] not in carried:
            continue
        if code is None and base_changed is not None and _timestamp(
                item.get("submitted_at"), "invalid_review_submitted_at") <= base_changed:
            code = "approval_before_base_change"
        if code is not None:
            set_aside.append((item["id"], code))
        elif policy.require_reviewed_head:
            # Every approval of the head is weighed before the rank, so the
            # answer does not depend on the order of the reviews.
            attested = True
        elif at_head:
            return "success", "approved_at_head"
        else:
            return "success", f"approved at {item['commit_id'][:12]} (carried, unchanged diff)"
    if attested:
        return "success", "approved_at_head"
    if set_aside:
        return "pending", max(set_aside, key=lambda entry: entry[0])[1]
    return "pending", "current_head_approval_required"


def pull_scope(pr: Any, policy: Policy) -> bool:
    if not isinstance(pr, dict):
        return False
    base, head, user = pr.get("base"), pr.get("head"), pr.get("user")
    if not all(isinstance(value, dict) for value in (base, head, user)):
        return False
    if not isinstance(base.get("repo"), dict):
        return False
    return (
        pr.get("state") == "open"
        and type(pr.get("number")) is int
        and type(pr.get("draft")) is bool
        and base.get("ref") == policy.base_branch
        and (base.get("repo") or {}).get("full_name") == policy.repository
        and valid_sha(base.get("sha"))
        and valid_sha(head.get("sha"))
        and isinstance(user.get("login"), str) and bool(user["login"])
    )


def review_plan(prs: Any, policy: Policy) -> dict[str, tuple[str, str]]:
    """One verdict per SHA, worst open-PR verdict winning for a shared head.

    Each snapshot entry must carry ``head_committed_at``: the runner reads it
    from the head commit itself, and an entry without it is unusable rather
    than approved. So is one without ``base_changed_at`` (None: no change).
    """
    if not isinstance(prs, list):
        raise Unusable("invalid_pull_snapshot")
    result: dict[str, tuple[str, str]] = {}
    for pr in prs:
        if not pull_scope(pr, policy):
            raise Unusable("invalid_pull_scope")
        if "base_changed_at" not in pr:
            raise Unusable("invalid_pull_snapshot")
        head = pr["head"]["sha"]
        state, reason = review_verdict(
            pr.get("reviews"), head, pr["user"]["login"], set(pr.get("maintainers", ())),
            policy, pr.get("head_committed_at"), frozenset(pr.get("carried_heads", ())),
            pr["base_changed_at"])
        if pr["draft"]:
            state, reason = "pending", "pull_request_is_draft"
        if head not in result or SEVERITY[state] > SEVERITY[result[head][0]]:
            result[head] = (state, reason)
    return result


def _check_suite(run: dict[str, Any]) -> int | None:
    suite = run.get("check_suite")
    return suite["id"] if isinstance(suite, dict) and type(suite.get("id")) is int else None


def _check_source(run: dict[str, Any]) -> tuple[str, int] | None:
    """What a newer run of the same name and app must share to replace this one.

    For the Actions app it is the workflow, which the adapter adds as
    ``workflow_id``. A run whose workflow is unknown has its own check suite as
    the source, or itself without a suite: it stays separate evidence.
    Another app has no workflow, so its newest run of a name counts.
    """
    if run["app"]["id"] != ACTIONS_APP_ID:
        return None
    if type(run.get("workflow_id")) is int:
        return "workflow", run["workflow_id"]
    suite = _check_suite(run)
    return ("run", run["id"]) if suite is None else ("suite", suite)


def latest_check_runs(runs: Any, head: str) -> list[dict[str, Any]]:
    """The check runs that count for this exact head.

    Runs of one name from different workflows are separate evidence, so a newer
    run of one workflow never replaces the run of another (:func:`_check_source`).
    Of one workflow, every run of the name in its newest check suite counts: they
    are different jobs of one attempt, so none replaces another. The adapter
    leaves out the runs of an older attempt, which has the same suite
    (``filter=latest`` on GitHub), so a re-run still replaces what it ran again.

    A snapshot about another commit is unusable, not evidence of absence: the
    missing-required-run state (#14) must never be inferred from a response that
    describes a different head.
    """
    if not isinstance(runs, list) or not valid_sha(head):
        raise Unusable("invalid_check_snapshot")
    newest: dict[tuple[Any, ...], dict[str, Any]] = {}
    keyed: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for run in runs:
        if (not isinstance(run, dict) or type(run.get("id")) is not int
                or not isinstance(run.get("name"), str) or not run["name"]
                or not isinstance(run.get("app"), dict) or type(run["app"].get("id")) is not int
                or not isinstance(run.get("conclusion"), str | None)):
            raise Unusable("invalid_check_run")
        if run.get("head_sha") != head:
            raise Unusable("check_head_mismatch")
        key = (run["name"], run["app"]["id"], _check_source(run))
        keyed.append((key, run))
        if key not in newest or run["id"] > newest[key]["id"]:
            newest[key] = run
    return [run for key, run in keyed if run is newest[key] or (
        run["app"]["id"] == ACTIONS_APP_ID and _check_suite(run) == _check_suite(newest[key]))]


def missing_required_check(runs: Any, head: str, policy: Policy) -> str | None:
    """The first required check with no run for this head, or None.

    Absence is a different state from a failed or pending run: the remedy is
    recovery (dispatch the workflow for the branch), not a code change (#14).
    """
    present = {(run["name"], run["app"]["id"]) for run in latest_check_runs(runs, head)}
    for name in policy.required_checks:
        if (name, ACTIONS_APP_ID) not in present:
            return name
    return None


def checks_green(runs: Any, statuses: Any, head: str, policy: Policy) -> tuple[bool, str]:
    """Positive exact-head CI plus the trusted gate status; absence never passes.

    A required context with no run for this head is the named
    ``required_check_run_missing`` refusal; a run that exists but is not
    completed successfully stays ``required_check_not_success``. Every job of a
    required name must have passed, in every workflow that has one. The gate status
    must be published by the Actions app itself (`github-actions[bot]`), which is
    the identity a workflow using the repository token gets. Only the
    default-branch workflows hold `statuses: write`, and `trusted_context` pins
    the workflow ref.
    """
    code = next(_check_blockers(runs, statuses, head, policy), None)
    return (True, "checks_green") if code is None else (False, code)


def _check_blockers(runs: Any, statuses: Any, head: str, policy: Policy) -> Iterator[str]:
    """Each reason why :func:`checks_green` refuses, the one it reports first."""
    return (code for code, _names, _runs in check_findings(runs, statuses, head, policy))


def check_findings(runs: Any, statuses: Any, head: str,
                   policy: Policy) -> Iterator[tuple[str, tuple[str, ...], list[dict[str, Any]]]]:
    """Each reason of :func:`checks_green` with the names and the runs that block.

    One item for each time that a code applies, in the order of the decision. A
    missing required run has its name and no run. A status reason has neither.
    Lazy: an unusable status raises only after the reasons of the check runs.
    """
    if not isinstance(statuses, list):
        raise Unusable("invalid_check_snapshot")
    latest_runs = latest_check_runs(runs, head)
    required = {(name, ACTIONS_APP_ID) for name in policy.required_checks}
    for name in policy.required_checks:
        named = [run for run in latest_runs
                 if (run["name"], run["app"]["id"]) == (name, ACTIONS_APP_ID)]
        if not named:
            yield "required_check_run_missing", (name,), []
        elif blocking := [run for run in named if run.get("status") != "completed"
                          or run.get("conclusion") != "success"]:
            yield "required_check_not_success", (name,), blocking
    # A required run has its own code above, and the gate status has one below.
    blocking = [r for r in latest_runs if (r["name"], r["app"]["id"]) not in required and (
        r.get("status") != "completed" or r.get("conclusion") not in {"success", "neutral", "skipped"})]
    if blocking:
        yield "additional_check_not_green", tuple(r["name"] for r in blocking), blocking
    latest_statuses: dict[str, dict[str, Any]] = {}
    for status in statuses:
        if (not isinstance(status, dict) or type(status.get("id")) is not int
                or not isinstance(status.get("context"), str) or not status["context"]):
            raise Unusable("invalid_commit_status")
        key = status["context"]
        if key not in latest_statuses or status["id"] > latest_statuses[key]["id"]:
            latest_statuses[key] = status
    gate = latest_statuses.pop(policy.gate_context, None)
    if not gate or gate.get("state") != "success":
        yield "review_status_not_success", (), []
    if gate:
        creator = gate.get("creator")
        if (not isinstance(creator, dict)
                or (creator.get("login"), creator.get("type")) != GATE_PUBLISHER):
            yield "untrusted_review_status", (), []
    if any(s.get("state") != "success" for s in latest_statuses.values()):
        yield "additional_status_not_green", (), []


#: The changed-file statuses that GitHub and Forgejo document, together.
CHANGED_FILE_STATUSES = frozenset({"added", "removed", "deleted", "modified", "changed",
                                   "renamed", "copied", "unchanged"})


def changed_paths(comparison: Any, declared: Any, base: str) -> list[str]:
    """Only the immutable comparison of this complete, current-base diff."""
    if type(declared) is not int or declared < 1 or not isinstance(comparison, dict):
        raise Unusable("invalid_changed_file_count")
    origin, ancestor = comparison.get("base_commit"), comparison.get("merge_base_commit")
    if not isinstance(origin, dict) or origin.get("sha") != base:
        raise Unusable("comparison_base_mismatch")
    if not isinstance(ancestor, dict) or ancestor.get("sha") != base:
        raise Unusable("head_is_behind_base")
    if comparison.get("status") != "ahead":
        raise Unusable("comparison_not_ahead")
    files = comparison.get("files")
    if not isinstance(files, list) or len(files) != declared:
        raise Unusable("incomplete_changed_files")
    paths: list[str] = []
    for item in files:
        if not isinstance(item, dict) or not item.get("filename"):
            raise Unusable("invalid_changed_path")
        # A file whose status is unknown could be a rename that names no old
        # path, so only a status that a forge documents is read.
        status = item.get("status")
        if not isinstance(status, str) or status not in CHANGED_FILE_STATUSES:
            raise Unusable("invalid_changed_path")
        # A rename changes its old path as well, so a rename that does not name
        # that path would be judged on its new path alone.
        if status == "renamed" and item.get("previous_filename") is None:
            raise Unusable("invalid_changed_path")
        for key in ("filename", "previous_filename"):
            path = item.get(key)
            if path is None:
                continue
            if (not isinstance(path, str) or not path or path.startswith("/")
                    or "\\" in path or "\0" in path
                    or any(part in {".", "..", ""} for part in path.split("/"))):
                raise Unusable("invalid_changed_path")
            paths.append(path)
    return paths


def _segment_match(pattern: str, path: str) -> bool:
    """Glob that never lets `*` cross a `/` boundary. Only `*` is a wildcard."""
    pattern_parts = pattern.split("/")
    path_parts = path.split("/")
    if len(pattern_parts) != len(path_parts):
        return False
    for want, got in zip(pattern_parts, path_parts):
        if want == "*" or want == got:
            continue
        if "*" in want:
            import fnmatch
            # fnmatch also reads `[` and `?`. In brackets each is a plain character.
            if fnmatch.fnmatchcase(got, re.sub(r"[\[?]", r"[\g<0>]", want)):
                continue
        return False
    return True


def ordinary(path: str, policy: Policy) -> bool:
    """An allowlist, not a denylist: anything unmatched is human-only."""
    for pattern in policy.ordinary_paths:
        if pattern.endswith("/**"):
            prefix = pattern[:-3]
            if path == prefix or path.startswith(prefix + "/"):
                return True
        elif _segment_match(pattern, path):
            return True
    return False


def dependency_update_only(paths: list[str], policy: Policy) -> bool:
    """A root-manifest bump only, and only when the consumer opted in."""
    return (
        policy.dependency_update_exemption is True
        and bool(paths)
        and all("/" not in path and PurePosixPath(path).name in DEPENDENCY_MANIFESTS for path in paths)
    )


def _comparison_head_commit_time(comparison: Any, head: str) -> str:
    """The head's own committer date, proven by the comparison's last commit.

    A compare response is ordered base..head, so its last entry is the head only
    when that entry says so. Anything else is a refusal, never a guess: a
    timestamp taken from the wrong commit would support a head nobody reviewed.
    """
    commits = comparison.get("commits") if isinstance(comparison, dict) else None
    if not isinstance(commits, list) or not commits:
        raise Unusable("invalid_comparison_commits")
    last = commits[-1]
    if not isinstance(last, dict) or last.get("sha") != head:
        raise Unusable("comparison_head_mismatch")
    commit = last.get("commit")
    committer = commit.get("committer") if isinstance(commit, dict) else None
    date = committer.get("date") if isinstance(committer, dict) else None
    if not isinstance(date, str) or not date:
        raise Unusable("invalid_head_commit_time")
    return date


def merge_decision(pr: Any, reviews: Any, runs: Any, statuses: Any, comparison: Any,
                   maintainers: Any, policy: Policy, carried: Any = frozenset(),
                   base_changed_at: str | None = None) -> tuple[bool, str]:
    """Whether the gate merges this pull request, and the first reason if it does not."""
    code = next(merge_blockers(pr, reviews, runs, statuses, comparison, maintainers, policy,
                               carried, base_changed_at), None)
    if code is not None:
        return False, code
    paths = changed_paths(comparison, pr.get("changed_files"), pr["base"]["sha"])
    return True, "eligible_dependency_update" if dependency_update_only(paths, policy) else "eligible"


def merge_blockers(pr: Any, reviews: Any, runs: Any, statuses: Any, comparison: Any,
                   maintainers: Any, policy: Policy, carried: Any = frozenset(),
                   base_changed_at: str | None = None) -> Iterator[str]:
    """Each reason why the gate refuses this pull request, in the order of the decision.

    The first one is the decision, and nothing after it is computed until the
    caller asks for it. Evidence that is unusable ends its own group of rules (the
    review, the checks or the paths) with its code, and the next group still runs.
    A code can repeat, once for each required check.
    """
    if not pull_scope(pr, policy):
        yield "pull_not_ready"
        return
    head = pr["head"]["sha"]
    if pr["draft"]:
        yield "pull_not_ready"
    mergeable, state = pr.get("mergeable") is True, pr.get("mergeable_state")
    checks = _until_unusable(_check_blockers(runs, statuses, head, policy))
    if mergeable and state == "blocked":
        # The motivating case for #14 — a required check with no run —
        # normally reads "blocked" here. Name that specific reason first;
        # a blocked head never becomes eligible.
        yield from checks
    if not mergeable or state != "clean":
        yield "mergeability_not_clean"
    yield from _until_unusable(_review_blockers(
        pr, reviews, comparison, maintainers, policy, carried, base_changed_at))
    # Nothing is left of them here when a blocked head already named them.
    yield from checks
    yield from _until_unusable(_path_blockers(pr, comparison, policy))
    try:
        squash_message(pr)
    except Unusable as exc:
        yield str(exc)


def _until_unusable(codes: Iterator[str]) -> Iterator[str]:
    try:
        yield from codes
    except Unusable as exc:
        yield str(exc)


def _review_blockers(pr: Any, reviews: Any, comparison: Any, maintainers: Any, policy: Policy,
                     carried: Any, base_changed_at: str | None) -> Iterator[str]:
    head, author = pr["head"]["sha"], pr["user"]["login"]
    head_committed_at = _comparison_head_commit_time(comparison, head)
    state, reason = review_verdict(reviews, head, author, maintainers, policy,
                                   head_committed_at, carried, base_changed_at)
    if state != "success":
        yield reason
    # Even when a maintainer can approve, unattended merges require
    # the configured reviewer.
    elif review_verdict(reviews, head, author, set(), policy,
                        head_committed_at, carried, base_changed_at)[0] != "success":
        yield "configured_reviewer_required_for_automerge"


def _path_blockers(pr: Any, comparison: Any, policy: Policy) -> Iterator[str]:
    paths = changed_paths(comparison, pr.get("changed_files"), pr["base"]["sha"])
    if not dependency_update_only(paths, policy) and any(not ordinary(path, policy) for path in paths):
        yield "sensitive_paths"


_CO_AUTHOR = re.compile(r"\s*co-authored-by\s*:", re.IGNORECASE)
_LEADING_BLANK_LINES = re.compile(r"\A(?:[^\S\n]*\n)+")


def squash_message(pr: dict[str, Any]) -> tuple[str, str]:
    """The title and the message of the squash commit, from the pull request alone.

    The title gets the number, as GitHub adds it. The message is the description
    without its ``Co-authored-by`` lines, and an empty one gives an empty message.
    """
    title, body = pr.get("title"), pr.get("body")
    if (not isinstance(title, str) or not title.strip()
            or "body" not in pr or not isinstance(body, str | None)):
        raise Unusable("pull_text_unusable")
    lines = (body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    message = "\n".join(line for line in lines if not _CO_AUTHOR.match(line))
    return (f"{' '.join(title.split())} (#{pr['number']})",
            _LEADING_BLANK_LINES.sub("", message).rstrip())


def merge_text(pr: dict[str, Any], policy: Policy) -> tuple[str, str]:
    """The title and the message of the commit that the policy's method writes."""
    title, message = squash_message(pr)  # also refuses an unusable text
    if policy.merge_method == "merge":
        title = f"Merge pull request #{pr['number']}: {' '.join(pr['title'].split())}"
    return title, message


def same_refs(before: Any, after: Any, policy: Policy) -> bool:
    return (pull_scope(before, policy) and pull_scope(after, policy)
            and before["draft"] == after["draft"]
            and before["number"] == after["number"]
            and before["head"]["sha"] == after["head"]["sha"]
            and before["base"]["sha"] == after["base"]["sha"])
