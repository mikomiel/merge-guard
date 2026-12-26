"""What one "inspect" answer says about the CI and review evidence of a pull request.

The functions are pure. They read the answer of the ``inspect`` operation and say what a
merge queue may do next. The command only prints their results. Nothing here permits a
merge. ``docs/queue-evidence.md`` has the fields and the rules.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .operations import AnswerUnusable, read_answer
from .queue_order import RENOVATE_LABELS_UNKNOWN
from .queue_state import CONSENT_REASONS, SHA

#: Run conclusions that mean the run failed. ``evidence.FAILED_JOB_CONCLUSIONS`` differs:
#: it has two of these and selects job logs, so do not use it here. GitHub reports
#: ``startup_failure``; an adapter can report ``start_failure``, as in ``evidence``.
TERMINAL_FAILURE_CONCLUSIONS = frozenset(
    {"failure", "cancelled", "timed_out", "action_required", "startup_failure", "start_failure"})
#: A ``renovate_hold`` that keeps a Renovate pull request out of the next landing.
RENOVATE_HOLD_REASONS = CONSENT_REASONS | {RENOVATE_LABELS_UNKNOWN, "renovate_consent_missing"}


@dataclass(frozen=True)
class EvidenceRules:
    """What a repository expects of CI.

    ``marks_candidates`` says that CI runs in full only on a marked merge candidate.
    A run of ``full_profile`` is the full run, and ``narrowed_profile`` the smaller one.
    """

    marks_candidates: bool = False
    full_profile: str = "checks/c1"
    narrowed_profile: str = "checks/c2"


def refresh_eligible(inspected: Mapping[str, Any], *, red_renovate: bool = False) -> bool:
    """Whether a run on an older base is a reason to refresh the branch.

    The run must have succeeded. With ``red_renovate`` a failed run counts too.
    """
    conclusion = inspected.get("ci_run_conclusion")
    return (inspected.get("blocking_reason") in {"CI_BASE_STALE", "PR_BASE_STALE"}
            and (conclusion == "success"
                 or red_renovate and conclusion in TERMINAL_FAILURE_CONCLUSIONS))


def failed_run(inspected: Mapping[str, Any]) -> bool:
    """Whether the CI run of the head is confirmed as failed."""
    return (inspected.get("ci_run_conclusion") in TERMINAL_FAILURE_CONCLUSIONS
            and inspected.get("ci_state") in {"red", "unavailable"})


def failed_head(inspected: Mapping[str, Any]) -> bool:
    """``failed_run``, or a run that failed on an older base and reads as pending."""
    return failed_run(inspected) or (
        inspected.get("ci_reason") == "CI_BASE_STALE"
        and inspected.get("ci_state") == "pending"
        and inspected.get("ci_run_conclusion") in TERMINAL_FAILURE_CONCLUSIONS)


def lands_next(inspected: Mapping[str, Any]) -> bool:
    """Whether nothing holds the pull request and its CI succeeded.

    A successful run that is only too narrow counts: the full run comes later.
    """
    if (inspected.get("queue_hold")
            or inspected.get("renovate_hold") in RENOVATE_HOLD_REASONS
            or inspected.get("blocking_reason") == "PR_REVIEW_CHANGES_REQUESTED"
            or inspected.get("mergeable") is False):
        return False
    return (inspected.get("ci_state") == "green"
            or (inspected.get("blocking_reason") == "CI_PROFILE_INSUFFICIENT"
                and inspected.get("ci_run_conclusion") == "success"))


def approved(inspected: Mapping[str, Any]) -> bool:
    """Approved on this base, or by a delegated review of this head on an older one."""
    return (inspected.get("review_state") == "approved"
            or inspected.get("latest_delegated_review_state") == "APPROVED")


def full_run_due(inspected: Mapping[str, Any]) -> bool:
    """Whether the full run may start: the head is approved, or a review would refuse it.

    Only ``ci_review_accepted`` of ``true`` says that a review accepts the CI of the head.
    """
    return approved(inspected) or inspected.get("ci_review_accepted") is not True


def evidence_unknown(inspected: Mapping[str, Any]) -> str | None:
    """The reason to report when the gate could not decide the CI evidence, else ``None``."""
    if inspected.get("ci_evidence_answer") != "unknown":
        return None
    return f"ci_evidence_unknown:{inspected.get('ci_evidence_reason')}"


def mark_needed(inspected: Mapping[str, Any], rules: EvidenceRules) -> bool:
    """Whether a merge candidate needs the mark that starts a new full run.

    It needs none with a current full green run, or with a narrowed run that is enough to
    merge this change. A missing or unknown ``ci_merge_profile`` keeps the mark.
    """
    return (rules.marks_candidates
            and inspected.get("merge_candidate") is not True
            and not (inspected.get("ci_state") == "green"
                     and inspected.get("ci_accepted_profile") == rules.full_profile
                     and not refresh_eligible(inspected))
            and not (inspected.get("ci_state") in {"green", "pending"}
                     and inspected.get("ci_merge_profile") == rules.narrowed_profile))


def mark_due(inspected: Mapping[str, Any], rules: EvidenceRules, *,
             red_renovate: bool = False) -> bool:
    """Whether to set the mark now. A head that needs a refresh is marked after it."""
    return (not refresh_eligible(inspected, red_renovate=red_renovate)
            and lands_next(inspected)
            and full_run_due(inspected)
            and mark_needed(inspected, rules))


def narrowed_run_accepted(inspected: Mapping[str, Any]) -> bool:
    """Whether a head that is not green has CI that a review accepts."""
    return inspected.get("ci_review_accepted") is True and inspected.get("ci_state") != "green"


def review_ready(inspected: Mapping[str, Any]) -> bool:
    """Whether a review can start before its turn: accepted CI and a known base."""
    if (failed_head(inspected)
            or inspected.get("blocking_reason") in {"PR_BASE_STALE", "PR_BASE_UNVERIFIED"}):
        return False
    if inspected.get("ci_state") == "green":
        base = inspected.get("base_sha")
        return isinstance(base, str) and SHA.fullmatch(base) is not None
    recorded = inspected.get("recorded_base_sha")
    return (
        narrowed_run_accepted(inspected)
        and inspected.get("ci_run_conclusion") == "success"
        and isinstance(recorded, str)
        and SHA.fullmatch(recorded) is not None
    )


def _results(inspected: Mapping[str, Any], rules: EvidenceRules) -> dict[str, Any]:
    plain = (failed_run, failed_head, lands_next, approved, full_run_due, evidence_unknown,
             narrowed_run_accepted, review_ready)
    return {
        **{function.__name__: function(inspected) for function in plain},
        "refresh_eligible": refresh_eligible(inspected),
        "refresh_eligible_red_renovate": refresh_eligible(inspected, red_renovate=True),
        "mark_needed": mark_needed(inspected, rules),
        "mark_due": mark_due(inspected, rules),
        "mark_due_red_renovate": mark_due(inspected, rules, red_renovate=True),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m merge_guard.queue_evidence",
                                     description="Show what an inspect answer allows. Writes nothing.")
    parser.add_argument("--inspected", required=True, metavar="FILE", help="'-' is standard input")
    parser.add_argument("--marks-candidates", action="store_true",
                        help="CI runs in full only on a marked merge candidate")
    args = parser.parse_args(argv)
    try:
        result = _results(read_answer(args.inspected), EvidenceRules(args.marks_candidates))
    except (AnswerUnusable, TypeError):  # TypeError: a value of a wrong type
        code = "queue_inspection_unusable"
        print(json.dumps({"error": code}))
        print(f"merge_guard_refused: {code}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
