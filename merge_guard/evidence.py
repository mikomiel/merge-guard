"""The CI evidence rules: does one workflow run prove a commit of a pull request?

Every function here is pure. The caller reads the forge and passes the answers in.
The caller also names the identity to prove: the pull request, its base and head
commits, and the profile that the change needs. Nothing here reads a policy file.

The module imports only the standard library, never this package, so a consumer that
vendors a release can load this one file by its path.

The four results are ``PASS``, ``FAIL``, ``NOT_RUN`` and ``UNAVAILABLE``. A run that is
still queued or in progress is ``UNAVAILABLE`` with a retry hint, not a fifth result.

``select_newest_run`` chooses the run to judge, and ``evaluate_evidence`` joins the rules
into one record. ``docs/ci-evidence.md`` has the order of the calls and the reason codes.
No command uses this module yet.
"""

from __future__ import annotations

import re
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


def _rows_of_run(jobs: dict[str, Any], run_id: object) -> list[dict[str, Any]]:
    """The rows that do not name another run.

    A row without an integer run id stays: it can belong to this run and still wait.
    """
    rows = jobs.get("jobs")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)
            and (type(row.get("run_id")) is not int or row["run_id"] == run_id)]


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
    rows = _rows_of_run(jobs, run.get("id"))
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
    rows = _rows_of_run(jobs, run.get("id"))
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
    listed = jobs.get("jobs")
    if (run.get("forge_status") != "blocked" or not isinstance(listed, list)
            or not all(isinstance(row, dict) for row in listed)):
        return False
    rows = _rows_of_run(jobs, run.get("id"))
    failed = any(row.get("status") == "completed" and isinstance(row.get("conclusion"), str)
                 and row["conclusion"] in FAILED_JOB_CONCLUSIONS for row in rows)
    return failed and all(row.get("status") == "completed" or row.get("forge_status") == "blocked"
                          for row in rows)


def _missing_profile(
    jobs: dict[str, Any], run: dict[str, Any], identity: list[dict[str, Any]],
    required_profile: str, observed_at: str, job_profiles: dict[str, str],
) -> dict[str, Any]:
    """The answer for a run whose identity job did not run: late, stuck or absent."""
    candidates = [row for row in _rows_of_run(jobs, run.get("id"))
                  if row.get("name") in list(job_profiles)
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


def _is_settled(run: dict[str, Any]) -> bool:
    return run.get("status") == "completed" and run.get("conclusion") in _SETTLED_RUN_CONCLUSIONS


def _runs_of(
    workflow_runs: object, head_sha: str | None, event: str | None, path: str | None,
    pull_request: int | None,
) -> list[dict[str, Any]]:
    """The listed runs with an integer id that match every given identity value."""
    def matches(run: dict[str, Any]) -> bool:
        if pull_request is not None:
            records = run.get("pull_requests")
            if (not isinstance(records, list) or len(records) != 1
                    or not isinstance(records[0], dict) or records[0].get("number") != pull_request):
                return False
        return (head_sha in (None, run.get("head_sha")) and event in (None, run.get("event"))
                and path in (None, run.get("path")))

    if not isinstance(workflow_runs, list):
        return []
    return [run for run in workflow_runs
            if isinstance(run, dict) and type(run.get("id")) is int and matches(run)]


def select_newest_run(
    workflow_runs: object, head_sha: str | None = None, *, event: str | None = None,
    path: str | None = None, pull_request: int | None = None,
) -> dict[str, Any] | None:
    """The run to judge for a head, or None: the newest one of the first group with a run.

    1. Runs that ended with success or failure. A newer run that still moves does not
       take away the verdict that the same commit already has.
    2. Runs that did not end. A skipped run can be newer than the one that will judge.
    3. All other runs.
    """
    runs = _runs_of(workflow_runs, head_sha, event, path, pull_request)
    group = ([run for run in runs if _is_settled(run)]
             or [run for run in runs if run.get("status") != "completed"] or runs)
    return max((run for run in group if run["id"] > -1), key=lambda run: run["id"], default=None)


def newer_run_in_flight(
    workflow_runs: object, selected: dict[str, Any] | None, head_sha: str | None, *,
    event: str | None = None, path: str | None = None, pull_request: int | None = None,
) -> dict[str, Any] | None:
    """The newer run of the head that replaces a selected run with a too weak profile.

    A run that did not end comes first, because it can still have the profile. Then a
    run that was cancelled, timed out or waits for an approval, so that a cancelled full
    run is not hidden by the weaker success before it. No other run replaces anything.
    """
    selected_id = selected.get("id") if isinstance(selected, dict) else None
    if type(selected_id) is not int:
        return None
    newer = [run for run in _runs_of(workflow_runs, head_sha, event, path, pull_request)
             if run["id"] > selected_id]
    return (select_newest_run([run for run in newer if run.get("status") != "completed"])
            or select_newest_run([run for run in newer if run.get("status") == "completed"
                                  and run.get("conclusion") in (
                                      "cancelled", "timed_out", "action_required")]))


def selection_metadata(
    workflow_runs: object, head_sha: str | None, run: dict[str, Any] | None, *,
    event: str | None = None, path: str | None = None, pull_request: int | None = None,
) -> dict[str, Any]:
    """Which runs of the head were seen and which one was judged. It decides nothing.

    The newest run with a verdict is named too, so that a caller who waits for another
    run knows that the commit already has one.
    """
    runs = _runs_of(workflow_runs, head_sha, event, path, pull_request)
    chosen = run.get("id") if isinstance(run, dict) else None
    found = {"candidate_run_ids": sorted(entry["id"] for entry in runs),
             "selected_run_id": chosen if type(chosen) is int else None}
    settled = select_newest_run([entry for entry in runs if _is_settled(entry)])
    if settled is not None:
        found |= {"terminal_candidate_run_id": settled["id"],
                  "terminal_candidate_conclusion": settled["conclusion"]}
    return found


def needs_jobs_fetch(run: dict[str, Any]) -> bool:
    """Whether the caller must read the jobs of the run before the run can be judged."""
    if run.get("forge_status") == "blocked":  # it can be stuck behind a failed job
        return True
    return run.get("status") == "completed" and run.get("conclusion") not in (
        "cancelled", "skipped", "timed_out")


def with_job_lifecycle(run: dict[str, Any], jobs: object) -> dict[str, Any]:
    """The run with the state that its jobs prove.

    Forgejo can call a run finished while a job still runs, and can leave a run blocked
    for ever behind a failed job. When only blocked jobs are left of a finished run, the
    run keeps its state, and ``evaluate_evidence`` decides by its age. An answer that is
    not an object changes nothing, and ``evaluate_evidence`` refuses it.
    """
    if not isinstance(jobs, dict):
        return run
    if _stranded_by_failed_job(run, jobs):
        return {**run, "status": "completed", "conclusion": "failure"}
    rows = jobs.get("jobs")
    if run.get("status") != "completed" or not isinstance(rows, list) or not rows:
        return run
    if all(isinstance(row, dict) for row in rows):
        left = [row for row in rows if row.get("status") != "completed"]
        if 0 < len(left) < len(rows) and all(row.get("forge_status") == "blocked" for row in left):
            return run
    states = [row.get("status") if isinstance(row, dict) else None for row in rows]
    if any(state not in ("queued", "in_progress", "completed") for state in states):
        return {**run, "status": "unknown", "conclusion": None}
    if any(state != "completed" for state in states):
        return {**run, "status": "in_progress", "conclusion": None}
    return run


def derive_verdict(record: dict[str, Any]) -> str:
    """One word for a status line: what a record says about its pull request.

    ``no_pr`` comes first: without a pull request there is nothing to report. Only
    ``green`` is evidence. ``pending`` can change by waiting, ``unavailable`` cannot. A
    result that this function does not know is ``unavailable``.
    """
    if record.get("pull_request") is None:
        return "no_pr"
    result = record.get("result")
    for known, word in (("PASS", "green"), ("FAIL", "red"), ("NOT_RUN", "no_run")):
        if result == known:
            return word
    if result == "UNAVAILABLE" and type(record.get("retry_after_seconds")) is int:
        return "pending"
    return "unavailable"


def admits_narrowed_run(
    record: dict[str, Any], *, strongest_profile: str, narrowed_profile: str,
) -> bool:
    """Whether the run proves the narrowed profile where the strongest one is required.

    A repository can run a smaller CI until a pull request is next to merge. Such a run
    is trusted and it succeeded, but it is not enough for a merge.
    """
    return (
        record.get("result") == "UNAVAILABLE"
        and record.get("reason_code") == "CI_PROFILE_INSUFFICIENT"
        and record.get("required_profile") == strongest_profile
        and record.get("observed_profiles") == [narrowed_profile]
        and record.get("accepted_profile") == narrowed_profile
        and record.get("workflow_run_conclusion") == "success"
    )


# The codes of a read that did not finish. They say nothing about the commit.
_UNDECIDED_CODES = frozenset({"CI_API_UNAVAILABLE", "CI_RESPONSE_INVALID", "CI_RESULT_AMBIGUOUS"})

#: The closed reasons of ``ci_evidence_answer``, for each state.
CI_ANSWER_REASONS = {
    "accepted": frozenset({"GREEN", "NARROWED_RUN"}),
    "rejected": (CI_REASON_CODES - _UNDECIDED_CODES) | {
        "RUN_BASE_OUTSIDE_RANGE", "EVIDENCE_BINDING_MISMATCH", "NARROWED_POLICY_OFF",
        "PR_CI_NOT_GREEN"},
    "unknown": frozenset({
        "CI_EVIDENCE_UNAVAILABLE", "RECORDED_BASE_MISSING", "MAIN_TIP_MISSING",
        "RANGE_UNCLASSIFIED"}),
}


class CiEvidenceAnswer(NamedTuple):
    """A key of ``CI_ANSWER_REASONS`` and one of its reasons."""

    state: str
    reason: str


def _is_commit(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) is not None


def ci_evidence_answer(
    record: dict[str, Any] | None, *, pull_request: int | None, head_sha: str | None,
    main_tip: str | None, recorded_base: str | None, strongest_profile: str,
    narrowed_profile: str, narrowed_policy: bool, range_known: bool,
    accepted_run_base: str | None = None, run_base_proof: str | None = None,
) -> CiEvidenceAnswer:
    """Whether a record is enough to start a review. It never admits a merge.

    The caller names the identity: the pull request, its head, the tip of the base branch
    and the base commit that the forge recorded for the pull request.
    ``accepted_run_base`` is another base that the caller proved to lie between those two.
    ``run_base_proof`` is the result of that proof: ``refused``, or ``unknown`` when it
    could not run. It counts only for a ``CI_BASE_STALE`` record. ``narrowed_policy`` says
    whether the repository narrows its CI, and ``range_known`` whether the caller could tell
    which profile the changed files need.

    ``unknown`` does not refuse the commit: a fact is missing. A green record is accepted
    without a look at the identity, because the merge must judge the exact commits again.
    """
    if not isinstance(record, dict):
        return CiEvidenceAnswer("unknown", "CI_EVIDENCE_UNAVAILABLE")
    verdict = derive_verdict(record)
    if verdict == "green":
        return CiEvidenceAnswer("accepted", "GREEN")
    raw = record.get("reason_code")
    code = raw if isinstance(raw, str) and raw in CI_REASON_CODES else "PR_CI_NOT_GREEN"
    if code in _UNDECIDED_CODES:
        return CiEvidenceAnswer("unknown", "CI_EVIDENCE_UNAVAILABLE")
    if verdict == "unavailable" and admits_narrowed_run(
            record, strongest_profile=strongest_profile, narrowed_profile=narrowed_profile):
        if not narrowed_policy:
            return (CiEvidenceAnswer("rejected", "NARROWED_POLICY_OFF") if range_known
                    else CiEvidenceAnswer("unknown", "RANGE_UNCLASSIFIED"))
        if not _is_commit(recorded_base):
            return CiEvidenceAnswer("unknown", "RECORDED_BASE_MISSING")
        bound = (
            type(pull_request) is int and record.get("pull_request") == pull_request
            and isinstance(head_sha, str) and record.get("head_sha") == head_sha
            and _is_commit(record.get("base_sha"))
            and record["base_sha"] in (recorded_base, main_tip, accepted_run_base)
        )
        return (CiEvidenceAnswer("accepted", "NARROWED_RUN") if bound
                else CiEvidenceAnswer("rejected", "EVIDENCE_BINDING_MISMATCH"))
    if code == "CI_BASE_STALE":
        if not _is_commit(recorded_base):
            return CiEvidenceAnswer("unknown", "RECORDED_BASE_MISSING")
        if run_base_proof == "unknown":
            return CiEvidenceAnswer("unknown", "MAIN_TIP_MISSING")
        if run_base_proof == "refused":
            return CiEvidenceAnswer("rejected", "RUN_BASE_OUTSIDE_RANGE")
    if (code == "CI_PROFILE_INSUFFICIENT" and not range_known
            and record.get("workflow_run_conclusion") == "success"):
        # The caller asked for this profile only because it does not know the change.
        return CiEvidenceAnswer("unknown", "RANGE_UNCLASSIFIED")
    return CiEvidenceAnswer("rejected", code)
