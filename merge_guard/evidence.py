"""The CI evidence rules: does one workflow run prove a commit of a pull request?

Every function here is pure. The caller reads the forge and passes the answers in.
The caller also names the identity to prove: the pull request, its base and head
commits, and the profile that the change needs. Nothing here reads a policy file.

The module imports only the standard library, never this package, so a consumer that
vendors a release can load this one file by its path.

The four results are ``PASS``, ``FAIL``, ``NOT_RUN`` and ``UNAVAILABLE``. A run that is
still queued or in progress is ``UNAVAILABLE`` with a retry hint, not a fifth result.

``evaluate_evidence`` joins the rules into one record. The rules that choose the run to
judge are not here yet, so no command uses this module.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, NamedTuple

CI_EVIDENCE_SCHEMA = "ci-evidence.v1"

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


#: A job with one of these conclusions ran. A skipped job did not.
_RAN_CONCLUSIONS = frozenset({
    "success", "failure", "cancelled", "timed_out", "neutral", "action_required", "stale",
    "start_failure", "startup_failure",
})


def run_member_rows(jobs: dict[str, Any], run_id: object) -> list[dict[str, Any]]:
    """The rows of a jobs answer that name this run by its integer id.

    A run without an integer id has no rows. ``True`` and ``41.0`` are not integer ids,
    although they compare equal to one.
    """
    rows = jobs.get("jobs")
    if not isinstance(rows, list) or type(run_id) is not int:
        return []
    return [row for row in rows
            if isinstance(row, dict) and type(row.get("run_id")) is int and row["run_id"] == run_id]


def _job_ran(job: dict[str, Any]) -> bool:
    conclusion = job.get("conclusion")
    return (job.get("status") == "completed" and isinstance(conclusion, str)
            and conclusion in _RAN_CONCLUSIONS)


def _satisfies(required: str, observed: str, job_profiles: dict[str, str]) -> bool:
    """Whether the observed profile is the required one or a stronger one.

    ``job_profiles`` maps each identity job to its profile, strongest first. A required
    profile that the map does not hold is satisfied by nothing.
    """
    order = list(job_profiles.values())
    return required in order and order.index(observed) <= order.index(required)


def _profile_jobs(
    jobs: dict[str, Any], run: dict[str, Any], job_profiles: dict[str, str],
) -> tuple[list[dict[str, Any]], list[str] | None, str | None]:
    """The identity jobs of the run, the profiles that ran, and the one that succeeded.

    An identity job is a job whose name is in ``job_profiles`` and that belongs to this
    run. A job of the same name in another run says nothing about this pull request.
    The profiles are None when more than one ran, because then the run is ambiguous.
    """
    names = list(job_profiles)
    identity = sorted((row for row in run_member_rows(jobs, run.get("id"))
                       if row.get("name") in names),
                      key=lambda row: names.index(row["name"]))
    ran = [row for row in identity if _job_ran(row)]
    if len(ran) > 1:
        return identity, None, None
    accepted = next((job_profiles[row["name"]] for row in ran
                     if row.get("conclusion") == "success"), None)
    return identity, [job_profiles[row["name"]] for row in ran], accepted


def _instant(value: object) -> datetime | None:
    """A time with an offset, or None. A time without one cannot be compared."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _job_timing(job: dict[str, Any]) -> dict[str, Any]:
    """The forge's own times of a job. The duration is None unless both can be read."""
    started, completed = (value if isinstance(value, str) else None
                          for value in (job.get("started_at"), job.get("completed_at")))
    start, end = _instant(started), _instant(completed)
    return {"id": job.get("id"), "name": job.get("name"), "started_at": started,
            "completed_at": completed,
            "duration_seconds": round((end - start).total_seconds()) if start and end else None}


#: A forge can end a run before it lists the run's last jobs. After this many seconds
#: without the identity job, the job is not late but absent.
PROFILE_MATERIALIZATION_WINDOW_SECONDS = 300
#: The same limit for a run without any job. It is longer, because only the last change
#: of the run dates it, and not the end of a job.
EMPTY_JOBS_WINDOW_SECONDS = 600
FAILED_JOB_CONCLUSIONS = frozenset({"failure", "timed_out"})
#: An adapter can report a state that it does not know as a completed run with another
#: conclusion, and that run can still be moving. Only these two are surely an end.
_SETTLED_RUN_CONCLUSIONS = ("success", "failure")


def _older_than(moment: datetime | None, now: datetime | None, seconds: int) -> bool:
    """An unknown time is never old: an unreadable clock must not end a wait."""
    return moment is not None and now is not None and (now - moment).total_seconds() > seconds


def _materialization_window_closed(
    jobs: dict[str, Any], run: dict[str, Any], observed_at: str,
) -> bool:
    """Whether the identity job had enough time to appear.

    The newest end of a job dates the run. A job that is not finished keeps the window
    open, because the identity job can still follow it. A run without any job is dated
    by its own last change.
    """
    listed, now = jobs.get("jobs"), _instant(observed_at)
    if not isinstance(listed, list):
        return False
    rows = [row for row in listed if isinstance(row, dict)]
    if not rows:
        return (run.get("status") == "completed"
                and run.get("conclusion") in _SETTLED_RUN_CONCLUSIONS
                and _older_than(_instant(run.get("updated_at")), now, EMPTY_JOBS_WINDOW_SECONDS))
    if any(row.get("status") != "completed" for row in rows):
        return False
    ends = [_instant(row.get("completed_at")) for row in rows]
    return None not in ends and _older_than(max(ends), now, PROFILE_MATERIALIZATION_WINDOW_SECONDS)


def _blocked_aggregate_terminal(
    jobs: dict[str, Any], run: dict[str, Any], observed_at: str, job_profiles: dict[str, str],
) -> bool:
    """Whether an identity job waits for jobs that all ended long ago.

    Forgejo can leave such a job ``blocked`` for ever after an interruption. A blocked
    job has no times, so the last change of the run dates it.
    """
    listed = jobs.get("jobs")
    rows = [row for row in listed if isinstance(row, dict)] if isinstance(listed, list) else []
    blocked = [row.get("forge_status") == "blocked" and row.get("name") in list(job_profiles)
               for row in rows]
    others = [row for row, stuck in zip(rows, blocked, strict=True) if not stuck]
    return (any(blocked) and bool(others)
            and all(row.get("status") == "completed" for row in others)
            and _older_than(_instant(run.get("updated_at")), _instant(observed_at),
                            PROFILE_MATERIALIZATION_WINDOW_SECONDS))


def _stranded_by_failed_job(run: dict[str, Any], jobs: dict[str, Any]) -> bool:
    """Whether a run that Forgejo calls ``blocked`` waits only behind a failed job.

    Every job has finished or is blocked, and at least one failed. A job that waits for
    a runner can still run, so with one the answer is False.
    """
    rows = jobs.get("jobs")
    if (run.get("forge_status") != "blocked" or not isinstance(rows, list)
            or not all(isinstance(row, dict) for row in rows)):
        return False
    failed = any(row.get("status") == "completed" and isinstance(row.get("conclusion"), str)
                 and row["conclusion"] in FAILED_JOB_CONCLUSIONS for row in rows)
    return failed and all(row.get("status") == "completed" or row.get("forge_status") == "blocked"
                          for row in rows)


def _missing_profile(
    jobs: dict[str, Any], run: dict[str, Any], identity: list[dict[str, Any]],
    required_profile: str, observed_at: str, job_profiles: dict[str, str],
) -> dict[str, Any]:
    """The answer for a run whose identity job did not run: late, stuck or absent."""
    candidates = [row for row in jobs["jobs"]
                  if isinstance(row, dict) and row.get("name") in list(job_profiles)
                  and _satisfies(required_profile, job_profiles[row["name"]], job_profiles)]
    waiting = not candidates or any(row.get("status") != "completed" for row in identity)
    if waiting and (_stranded_by_failed_job(run, jobs)
                    or _blocked_aggregate_terminal(jobs, run, observed_at, job_profiles)):
        return {"result": "FAIL", "reason_code": "CI_RUN_FAILED", **_job_fields(identity)}
    if waiting and not _materialization_window_closed(jobs, run, observed_at):
        return {"reason_code": "CI_PROFILE_PENDING",
                "retry_after_seconds": RETRY_IN_PROGRESS_SECONDS}
    return {"reason_code": "CI_PROFILE_MISSING"}


def _job_fields(identity: list[dict[str, Any]]) -> dict[str, Any]:
    return {"job_ids": [row["id"] for row in identity],
            "job_timings": [_job_timing(row) for row in identity]}


def _profile_answer(
    jobs: dict[str, Any] | None, run: dict[str, Any], required_profile: str,
    observed_at: str, job_profiles: dict[str, str],
) -> dict[str, Any]:
    """The answer of the identity job of a trusted run."""
    if not isinstance(jobs, dict) or not isinstance(jobs.get("jobs"), list):
        return {"reason_code": "CI_RESPONSE_INVALID"}
    identity, observed, accepted = _profile_jobs(jobs, run, job_profiles)
    if any("id" not in row for row in identity):
        return {"reason_code": "CI_RESPONSE_INVALID"}
    if observed is None:
        return {"reason_code": "CI_RESULT_AMBIGUOUS"}
    if not observed:
        return _missing_profile(jobs, run, identity, required_profile, observed_at, job_profiles)
    seen = {"observed_profiles": observed, "accepted_profile": accepted}
    if not _satisfies(required_profile, observed[0], job_profiles):
        return {"reason_code": "CI_PROFILE_INSUFFICIENT", **seen}
    conclusion = next(row["conclusion"] for row in identity if _job_ran(row))
    if conclusion == "success":
        return {"result": "PASS", "reason_code": None, **seen, **_job_fields(identity)}
    if conclusion == "failure":
        return {"result": "FAIL", "reason_code": "CI_RUN_FAILED", **seen, **_job_fields(identity)}
    code = {"cancelled": "CI_RUN_CANCELED", "timed_out": "CI_RUN_TIMED_OUT"}.get(conclusion)
    return {"reason_code": code or "CI_RESPONSE_INVALID", **seen}


def evaluate_evidence(
    *, repository: str, trust_profile: TrustProfile, job_profiles: dict[str, str],
    pull_request: int | None, base_sha: str | None, head_sha: str | None,
    required_profile: str | None, run: dict[str, Any] | None, jobs: dict[str, Any] | None,
    launcher_file_exists: bool | None, api_failure: bool, malformed_response: bool,
    observed_at: str, head_pushed: bool = True, awaiting_task_rows: object = False,
    require_successful_run: bool = False,
) -> dict[str, Any]:
    """The ``ci-evidence.v1`` record of one run for one pull request.

    ``run`` is the run to judge, or None when the forge has none for the head, and
    ``jobs`` is the forge's jobs answer for it. ``launcher_file_exists`` says whether
    the workflow file exists at the commit that the trusted event loads it from.
    ``head_pushed`` is False when the forge does not have the head. ``job_profiles``
    maps each identity job to its profile, strongest first.

    With a ``retry_after_seconds`` a caller reads again. ``UNAVAILABLE`` without one does
    not change by waiting.
    """
    answer = _run_state(
        api_failure=api_failure, malformed_response=malformed_response,
        required_profile=required_profile, head_pushed=head_pushed, run=run,
        awaiting_task_rows=awaiting_task_rows, require_successful_run=require_successful_run,
    )
    if answer is None:
        answer = _identity_refusal(
            run, trust_profile=trust_profile, launcher_file_exists=launcher_file_exists,
            pull_request=pull_request, base_sha=base_sha, head_sha=head_sha,
        ) or _profile_answer(jobs, run, required_profile, observed_at, job_profiles)
    answer = {"result": "UNAVAILABLE", "run": run, "observed_profiles": [],
              "accepted_profile": None, "job_ids": [], "job_timings": [],
              "retry_after_seconds": None, **answer}
    named = answer.pop("run") or {}
    url = named.get("html_url")
    return {
        "schema": CI_EVIDENCE_SCHEMA,
        "repository": repository,
        "pull_request": pull_request,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "required_profile": required_profile,
        "observed_profiles": answer["observed_profiles"],
        "accepted_profile": answer["accepted_profile"],
        "result": answer["result"],
        "reason_code": answer["reason_code"],
        "workflow_id": named.get("workflow_id"),
        "workflow_run_id": named.get("id"),
        "workflow_run_attempt": named.get("run_attempt"),
        "workflow_run_conclusion": named.get("conclusion"),
        "workflow_path": named.get("path"),
        "trusted_workflow_ref": None,  # reserved: no supported forge reports it
        "job_ids": answer["job_ids"],
        "job_timings": answer["job_timings"],
        "target_url": url if isinstance(url, str) else None,
        "observed_at": observed_at,
        "retry_after_seconds": answer["retry_after_seconds"],
        "failure_summary_available": answer["result"] == "FAIL",
    }
