"""Why a merge queue parks a pull request, and what ends the park.

The functions read one park record, one ``inspect`` answer or the result of one pass.
Only ``stuck`` changes its input: it counts in the active record. The command reads the
queue state and an ``inspect`` answer, and it writes nothing. Nothing here permits a
merge. ``docs/queue-parks.md`` has the rules.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, MutableMapping
from pathlib import Path
from typing import Any

from .operations import AnswerUnusable, read_answer
from .queue_evidence import (
    RENOVATE_HOLD_REASONS,
    TERMINAL_FAILURE_CONCLUSIONS,
    failed_run,
    review_ready,
)
from .queue_order import AUTHOR_HOLD, HOLD_LABELS_UNKNOWN, RENOVATE_LABELS_UNKNOWN
from .queue_state import (
    DIGEST,
    PARK_OWNERS,
    QUEUE_CODE,
    SHA,
    QueueStateError,
    QueueStore,
    parked_details,
)

#: A review that could not run or whose result cannot be used.
REVIEW_EXECUTION_FAILURE_CODES = frozenset({
    "REVIEW_INCOMPLETE", "REVIEW_EXECUTION_UNCERTAIN", "REVIEW_CLEANUP_UNKNOWN",
    "REVIEW_PUBLICATION_UNCERTAIN", "REVIEW_SUPERVISOR_UNAVAILABLE", "REVIEW_SUPERVISOR_INVALID",
    "REVIEW_RESULT_INVALID", "DELEGATED_REVIEW_READBACK_FAILED", "REVIEW_EXECUTION_FAILED",
    "REVIEW_SNAPSHOT_UNSUPPORTED", "REVIEW_NATIVE_IDENTITY_UNVERIFIED", "REVIEW_RECEIPT_INVALID",
    "REVIEW_RECEIPT_WRITE_FAILED", "CURRENT_REVIEW_FINDINGS_TOO_LARGE", "REVIEW_DIFF_TOO_LARGE",
    "REVIEW_COMMENT_REREVIEWS_EXHAUSTED", "REVIEW_PRIVATE_FILTER_UNAVAILABLE"})
CLAIM_ERROR_CODES = frozenset({
    "PR_CLAIM_MISSING", "PR_CLAIM_MALFORMED", "PR_CLAIM_OUTDATED_HEAD", "PR_CLAIM_OVERSIZED"})
#: The result of a pass that read a hold from the pull request itself.
QUEUE_HOLD_RESULT = "PR_QUEUE_HOLD"
#: A hold ends only when the hold itself goes, never through new CI or a new review.
HOLD_PARK_REASONS = RENOVATE_HOLD_REASONS | {AUTHOR_HOLD, HOLD_LABELS_UNKNOWN}
#: An operator park needs a person, so proven recovery never releases it early.
REVIEW_AHEAD_RECOVERABLE_PARKS = frozenset(
    reason for reason, owner in PARK_OWNERS.items()
    if owner in {"author", "queue"} and reason not in HOLD_PARK_REASONS)
STUCK_PASS_LIMIT = 10
#: Waits with their own deadline, and refusals that say nothing about the pull request.
STUCK_EXEMPT = frozenset({
    "CI_RUN_IN_PROGRESS", "CI_RUN_QUEUED", "CI_RUN_MISSING", "CI_PROFILE_PENDING", "CI_BASE_STALE",
    "PR_BASE_STALE", "PR_CI_NOT_GREEN", "PR_MERGEABILITY_UNKNOWN", "PASS_DEADLINE", "GATE_LOCK_BUSY"})
_STALE_BASE = frozenset({"CI_BASE_STALE", "PR_BASE_STALE"})


def run_identity(inspected: Mapping[str, Any]) -> list[int | None]:
    return [inspected.get("ci_run_id"), inspected.get("ci_run_attempt")]


def review_identity(inspected: Mapping[str, Any]) -> list[Any]:
    """The latest delegated review and the standing rejection. The delegated one wins."""
    delegated = inspected.get("latest_delegated_review_state")
    rejection = ("REQUEST_CHANGES" if delegated == "REQUEST_CHANGES"
                 else "human_changes_requested" if inspected.get("review_state") == "changes_requested"
                 else "none")
    return [inspected.get("latest_delegated_review_id"), rejection]


def park_record(inspected: Mapping[str, Any], reason: str, now: Callable[[], float], *,
                code: str | None = None) -> dict[str, Any]:
    """The evidence at the time of the park. A later answer is compared with it.

    Give the ``code`` of the result for ``stuck``, and for a ``conflict`` that the forge
    reported (``PR_NOT_MERGEABLE``): only that conflict can end without a new head.
    """
    record = {"reason": reason, "head": str(inspected.get("head_sha") or ""),
              "base": str(inspected.get("base_sha") or ""), "run": run_identity(inspected),
              "review": review_identity(inspected), "claim_sha": inspected.get("claim_sha"),
              "since": now()}
    return record if code is None else {**record, "code": code}


def observed_run(inspected: Mapping[str, Any], previous: list[int | None]) -> list[int | None]:
    """The run of ``inspected``. A read without the run or its attempt is no new run."""
    observed = run_identity(inspected)
    unread = observed[0] is None or (observed[0] == previous[0] and observed[1] is None)
    return previous if unread else observed


def comment_rereview_due(inspected: Mapping[str, Any]) -> bool:
    """Whether new agent comments ask for another review of a standing change request."""
    base = inspected.get("agent_comment_review_base")
    return (inspected.get("agent_comments_pending") is True
            and isinstance(base, str) and SHA.fullmatch(base) is not None)


def run_regressed(parked: Mapping[str, Any], inspected: Mapping[str, Any]) -> bool:
    """Whether the answer names an older run of the parked head than the park did.

    A park clears the candidate mark, so an older, narrower run can answer again. It is
    no new evidence, and a release would only start the same full run again.
    """
    parked_id, observed_id = parked["run"][0], inspected.get("ci_run_id")
    return (parked["head"] == inspected.get("head_sha")
            and isinstance(parked_id, int) and isinstance(observed_id, int)
            and observed_id < parked_id)


def claim_valid(inspected: Mapping[str, Any]) -> bool:
    """Whether the answer proves a current claim. An answer without ``claim_error`` does not."""
    claim_sha = inspected.get("claim_sha")
    return (inspected.get("ok") is True and "claim_error" in inspected and inspected["claim_error"] is None
            and isinstance(claim_sha, str) and DIGEST.fullmatch(claim_sha) is not None)


def _stale_success(inspected: Mapping[str, Any]) -> bool:
    """A successful run on a stale base. Only two park reasons read it."""
    return (inspected.get("blocking_reason") in _STALE_BASE
            and inspected.get("ci_run_conclusion") == "success")


def parked_changed(parked: Mapping[str, Any], inspected: Mapping[str, Any]) -> bool:
    """Whether the evidence of the park moved on, so the pull request can be selected again.

    Do not call it for a reason in ``HOLD_PARK_REASONS``. Only the end of the hold ends those.
    """
    reason = parked["reason"]
    same_head = parked["head"] == inspected.get("head_sha")
    # A comment can answer a change request without a new commit.
    if reason == "changes_requested" and same_head and comment_rereview_due(inspected):
        return True
    regressed = run_regressed(parked, inspected)
    run = parked["run"] if regressed else observed_run(inspected, parked["run"])
    blocking = inspected.get("blocking_reason")
    succeeded = inspected.get("ci_run_conclusion") == "success"
    # A rerun or a corrected forge result can turn the parked head green with the same run
    # identity. A moved base or a too narrow run can hide that success from ``ci_state``.
    green = (same_head and not regressed
             and (inspected.get("ci_state") == "green"
                  or (blocking == "CI_BASE_STALE" and succeeded)
                  or (blocking == "CI_PROFILE_INSUFFICIENT"
                      and inspected.get("ci_review_accepted") is True and succeeded)))
    # Base, claim and review changes cannot repair a failed run of a bot.
    if reason == "renovate_ci_failed":
        return not same_head or parked["run"] != run or green
    # Any other release would put it first again after each merge, for ten more passes.
    if reason == "stuck":
        return not same_head
    if reason == "claim_unavailable" and claim_valid(inspected):
        return True
    if reason == "ci_failed" and green:
        return True
    if (not same_head
            or parked.get("claim_sha") != inspected.get("claim_sha")
            or parked["run"] != run
            or parked["review"] != review_identity(inspected)):
        return True
    # Each move of the base gives missing evidence one more try.
    if reason == "evidence_unavailable":
        return (parked.get("base") != inspected.get("base_sha")
                or not regressed and (
                    inspected.get("ci_state") in {"green", "pending", "red"}
                    or review_ready(inspected)
                    or _stale_success(inspected)))
    # A late verdict ends a stall. An older run gives no verdict on the parked one.
    if reason == "ci_stalled":
        return not regressed and (inspected.get("ci_state") == "green" or (
            inspected.get("ci_state") == "red"
            and inspected.get("ci_run_conclusion") in TERMINAL_FAILURE_CONCLUSIONS) or (
            review_ready(inspected)) or _stale_success(inspected))
    if reason == "mergeability_unknown":
        return inspected.get("mergeable") is True
    if reason == "ci_run_missing":
        return blocking != "CI_RUN_MISSING"
    # A moved base makes the next refresh a real push, which can repair the stale ref.
    if reason == "pull_ref_stale":
        return blocking != "CI_RUN_MISSING" or parked.get("base") != inspected.get("base_sha")
    # Only the forge's own refusal can be withdrawn by the forge. A refresh conflict has no code.
    if reason == "conflict" and parked.get("code") == "PR_NOT_MERGEABLE":
        return inspected.get("mergeable") is True
    return False


def stuck(active: MutableMapping[str, Any], result: Mapping[str, Any], ci_wait: bool) -> str | None:
    """Count in ``active`` one more pass that kept the active pull request.

    Return the code after ``STUCK_PASS_LIMIT`` passes in a row with it, else ``None``.
    """
    reason = result.get("reason")
    # A review has its own limits, so codes with these prefixes restart the count like a CI wait.
    if (ci_wait or result["outcome"] != "retained" or not isinstance(reason, str)
            or QUEUE_CODE.fullmatch(reason) is None or reason in STUCK_EXEMPT
            or reason.startswith(("REVIEW_", "PR_REVIEW_"))):
        active.pop("retained", None)
        return None
    previous = active.get("retained")
    passes = previous[1] + 1 if previous is not None and previous[0] == reason else 1
    active["retained"] = [reason, passes]
    return reason if passes >= STUCK_PASS_LIMIT else None


def park_reason(result: Mapping[str, Any], inspected: Mapping[str, Any]) -> str | None:
    """The reason to park after this result, else ``None``. The first rule that fits wins."""
    if result.get("outcome") != "retained":
        return None
    reason = result.get("reason")
    if reason == QUEUE_HOLD_RESULT:
        return AUTHOR_HOLD
    if reason == "PR_RENOVATE_HOLD":
        hold = result.get("hold_reason")
        # An unknown hold still holds.
        return hold if hold in RENOVATE_HOLD_REASONS else RENOVATE_LABELS_UNKNOWN
    if reason == "PR_CLAIM_UNAVAILABLE":
        return "claim_unavailable"
    if reason in {"PR_REVIEW_CHANGES_REQUESTED", "CHANGES_REQUIRED"}:
        return "changes_requested"
    if reason in {"PR_NOT_MERGEABLE", "PR_REFRESH_CONFLICT"}:
        return "conflict"
    if reason == "PR_ALREADY_IN_BASE":
        return "already_in_base"
    if failed_run(inspected):
        return "ci_failed"
    # The next pass reads the receipt of an incomplete review again, unless a person must act.
    if (reason in REVIEW_EXECUTION_FAILURE_CODES
            and (reason != "REVIEW_INCOMPLETE" or result.get("recovery_action") == "operator")):
        return "review_execution_failed"
    # A stale base, a stale head or a silent CI service passes without a park.
    if (inspected.get("ci_state") in {"unavailable", "no_run"}
            and isinstance(reason, str) and reason.startswith("CI_")
            and reason not in {"CI_BASE_STALE", "PR_BASE_STALE", "CI_API_UNAVAILABLE", "CI_HEAD_STALE"}):
        return "evidence_unavailable"
    return None


def releases_early(parked: Mapping[str, Any], inspected: Mapping[str, Any]) -> bool:
    """Whether the cause of a park is proven gone, so the park can end before the turn.

    It ends the park and permits nothing more. The caller still checks that a review can
    start: the state, the holds, the consent and ``review_ready``.
    """
    reason = parked["reason"]
    if reason not in REVIEW_AHEAD_RECOVERABLE_PARKS:
        return False
    if reason == "claim_unavailable":
        return claim_valid(inspected)
    # A standing blocker would only park it again.
    if (inspected.get("pr_state") in {"draft", "closed", "merged"}
            or inspected.get("queue_hold")
            or inspected.get("renovate_hold") in RENOVATE_HOLD_REASONS
            or inspected.get("claim_error") in CLAIM_ERROR_CODES
            or inspected.get("blocking_reason") == "PR_REVIEW_CHANGES_REQUESTED"
            or review_identity(inspected)[1] != "none"
            or inspected.get("mergeable") is False
            or run_regressed(parked, inspected)
            or not review_ready(inspected)):
        return False
    if reason in {"ci_failed", "ci_stalled", "evidence_unavailable"}:
        return True
    if reason == "changes_requested":
        return (parked["head"] != inspected.get("head_sha")
                or parked["review"] != review_identity(inspected))
    if reason == "mergeability_unknown":
        return inspected.get("mergeable") is True
    if reason == "conflict":
        return inspected.get("mergeable") is True and (
            parked.get("code") == "PR_NOT_MERGEABLE" or parked["head"] != inspected.get("head_sha"))
    return False


def _view(row: Mapping[str, Any], number: int, inspected: Mapping[str, Any]) -> dict[str, Any]:
    parked = row.get("parked", {}).get(str(number))
    if parked is None:
        return {"parked": None, "owner": None, "changed": False, "releases_early": False}
    details = parked_details(parked, row.get("consented", {}).get(str(number)))
    return {"parked": details["reason"], "owner": details["owner"],
            "changed": parked_changed(parked, inspected),
            "releases_early": releases_early(parked, inspected)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m merge_guard.queue_parks",
                                     description="Show whether a park can end. Writes nothing.")
    parser.add_argument("--state", required=True, type=Path, metavar="PATH")
    parser.add_argument("--repository", required=True, action="append", metavar="NAME")
    parser.add_argument("--from", dest="source", required=True, metavar="NAME")
    parser.add_argument("--pr", required=True, type=int, metavar="N")
    parser.add_argument("--inspected", required=True, metavar="FILE", help="'-' is standard input")
    args = parser.parse_args(argv)
    if args.source not in args.repository:
        parser.error("--from must be one of the --repository names")
    try:
        inspected = read_answer(args.inspected)
        try:
            rows = QueueStore(args.state, repositories=args.repository).read()["repositories"]
        except OSError as exc:
            raise QueueStateError("AUTOMERGE_STATE_FILE_UNSAFE") from exc
        except RecursionError as exc:
            raise QueueStateError("AUTOMERGE_STATE_INVALID") from exc
        result = _view(rows.get(args.source, {}), args.pr, inspected)
    except (AnswerUnusable, QueueStateError, TypeError) as exc:  # TypeError: a value of a wrong type
        code = str(exc) if isinstance(exc, QueueStateError) else "queue_inspection_unusable"
        print(json.dumps({"error": code}))
        print(f"merge_guard_refused: {code}", file=sys.stderr)
        return 2
    print(json.dumps({"from": args.source, "pr": args.pr, **result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
