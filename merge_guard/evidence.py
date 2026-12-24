"""The CI evidence rules: does one workflow run prove a commit of a pull request?

Every function here is pure. The caller reads the forge and passes the answers in.
The caller also names the identity to prove: the pull request, its base and head
commits, and the profile that the change needs. Nothing here reads a policy file.

The module imports only the standard library, never this package, so a consumer that
vendors a release can load this one file by its path.

The four results are ``PASS``, ``FAIL``, ``NOT_RUN`` and ``UNAVAILABLE``. A run that is
still queued or in progress is ``UNAVAILABLE`` with a retry hint, not a fifth result.

This module grows in small steps. It has the rules for the state and the identity of a
run. The rules for its jobs, and the record that joins them, are not here yet, so no
command uses this module.
"""

from __future__ import annotations

from typing import Any, NamedTuple

#: The closed set. A code is never renamed and never reused.
CI_REASON_CODES = frozenset({
    "CI_NOT_ONBOARDED", "CI_LANE_HEAD_MISMATCH", "CI_RUN_MISSING", "CI_RUN_QUEUED",
    "CI_RUN_IN_PROGRESS", "CI_RUN_CANCELED", "CI_RUN_SKIPPED", "CI_RUN_TIMED_OUT",
    "CI_RUN_FAILED", "CI_BASE_STALE", "CI_HEAD_STALE", "CI_PULL_REQUEST_MISMATCH",
    "CI_WORKFLOW_UNTRUSTED", "CI_PROFILE_PENDING", "CI_PROFILE_MISSING",
    "CI_PROFILE_INSUFFICIENT", "CI_RESULT_AMBIGUOUS", "CI_API_UNAVAILABLE",
    "CI_RESPONSE_INVALID",
})

# Seconds until a caller reads again. Without a hint, waiting does not help.
RETRY_QUEUED_SECONDS = 60
RETRY_IN_PROGRESS_SECONDS = 30
#: Another head or base than the run's is a race with a push, so the next read can settle it.
RETRY_STALE_SECONDS = 30


class TrustProfile(NamedTuple):
    """The event and the workflow file of the one workflow whose runs count.

    The caller chooses them so that a pull request cannot change the CI that judges
    it, and proves that the file exists at the commit that the event loads it from.
    """

    event: str
    launcher_path: str


def _run_state(
    *, api_failure: bool, malformed_response: bool, required_profile: str | None,
    head_pushed: bool, run: dict[str, Any] | None, awaiting_task_rows: object,
    require_successful_run: bool,
) -> dict[str, Any] | None:
    """The answer that the state of the run gives alone, or None to look further.

    An answer holds only the record fields that differ from an ``UNAVAILABLE`` record
    without a retry hint. The order is part of the contract: a run that did not finish
    gets no statement about its workflow or its commits.
    """
    if api_failure:
        return {"reason_code": "CI_API_UNAVAILABLE"}
    if malformed_response:
        return {"reason_code": "CI_RESPONSE_INVALID"}
    if required_profile is None:
        return {"result": "NOT_RUN", "reason_code": "CI_NOT_ONBOARDED", "run": None}
    if not head_pushed:
        # The forge never saw this head, so no run can appear: no retry hint.
        return {"reason_code": "CI_LANE_HEAD_MISMATCH", "run": None}
    if run is None:
        # ``awaiting_task_rows`` is True when the forge lists a run of this head whose
        # jobs it does not list yet. Another value proves no gap that time can close.
        return {
            "reason_code": "CI_RUN_MISSING" if awaiting_task_rows is False else "CI_RESULT_AMBIGUOUS",
            "retry_after_seconds": (
                RETRY_IN_PROGRESS_SECONDS if isinstance(awaiting_task_rows, bool) else None),
        }
    status, conclusion = run.get("status"), run.get("conclusion")
    if status == "queued":
        return {"reason_code": "CI_RUN_QUEUED", "retry_after_seconds": RETRY_QUEUED_SECONDS}
    if status == "in_progress":
        return {"reason_code": "CI_RUN_IN_PROGRESS",
                "retry_after_seconds": RETRY_IN_PROGRESS_SECONDS}
    if status != "completed":
        return {"reason_code": "CI_RESPONSE_INVALID"}
    if conclusion == "cancelled":
        return {"reason_code": "CI_RUN_CANCELED"}
    if conclusion == "skipped":
        return {"reason_code": "CI_RUN_SKIPPED"}
    if conclusion == "timed_out":
        return {"reason_code": "CI_RUN_TIMED_OUT"}
    if require_successful_run and conclusion != "success":
        if conclusion == "failure":
            return {"result": "FAIL", "reason_code": "CI_RUN_FAILED"}
        return {"reason_code": "CI_RESPONSE_INVALID"}
    return None


def _identity_refusal(
    run: dict[str, Any], *, trust_profile: TrustProfile, launcher_file_exists: bool | None,
    pull_request: int | None, base_sha: str | None, head_sha: str | None,
) -> dict[str, Any] | None:
    """Why a finished run is no evidence for this pull request, or None when it is.

    The run must be the trusted workflow's, and the one pull request that the run
    itself records must have this number, base and head.
    """
    if run.get("event") != trust_profile.event or run.get("path") != trust_profile.launcher_path:
        return {"reason_code": "CI_WORKFLOW_UNTRUSTED"}
    if launcher_file_exists is not True:  # None: nobody looked, so nothing is proven
        return {"reason_code": "CI_WORKFLOW_UNTRUSTED"}
    records = run.get("pull_requests")
    if not isinstance(records, list) or len(records) != 1:
        return {"reason_code": "CI_RESULT_AMBIGUOUS"}
    record = records[0]
    if not isinstance(record, dict):
        return {"reason_code": "CI_RESPONSE_INVALID"}
    if pull_request is not None and record.get("number") != pull_request:
        return {"reason_code": "CI_PULL_REQUEST_MISMATCH"}
    head, base = record.get("head"), record.get("base")
    run_head = head.get("sha") if isinstance(head, dict) else None
    run_base = base.get("sha") if isinstance(base, dict) else None
    if not isinstance(run_head, str) or not isinstance(run_base, str):
        return {"reason_code": "CI_RESPONSE_INVALID"}
    stale = {"retry_after_seconds": RETRY_STALE_SECONDS}
    if run_head != run.get("head_sha"):
        return {"reason_code": "CI_RESPONSE_INVALID", **stale}
    if head_sha is not None and run_head != head_sha:
        return {"reason_code": "CI_HEAD_STALE", **stale}
    if base_sha is not None and run_base != base_sha:
        return {"reason_code": "CI_BASE_STALE", **stale}
    return None


