"""Read-only Forgejo Actions failure evidence provider.

The provider is pure: it receives already-fetched API payloads and
gate-derived identity, and returns the closed ``ci-failure.v1`` record. It
performs no network calls itself — the fetch functions live in the Forgejo
backend module. Keeping the decision logic free of I/O is what makes the
redaction/capping rules table-testable against captured API shapes.

Failure evidence: failed terminal jobs and failed steps only,
20,000-byte cap across the response, deterministic sanitization and
redaction before any text leaves this module, and no log content at all
unless the run identity was accepted by ``ci-evidence.v1`` first.
"""

from __future__ import annotations

import re

from .evidence import FAILED_JOB_CONCLUSIONS, FAILED_STEP_CONCLUSIONS

CI_FAILURE_SCHEMA = "ci-failure.v1"

FAILURE_EVIDENCE_MAX_BYTES = 20_000
# In-memory bound on the redacted text kept from one job log before excerpt
# selection. 512 KiB is generous for the failure tail of any job in
# the repository's CI profile while keeping the fetch processing bounded.
JOB_LOG_MAX_REDACTED_BYTES = 512 * 1024


# --- deterministic sanitization and redaction -------------------------------
# A closed pattern set, applied in this fixed order. Every pattern matches a
# concrete secret shape; nothing here is heuristic, because determinism is
# the contract: the same log must yield the same record every time.

# ANSI control sequences (CSI, OSC, and bare escape) and DEL — "untrusted
# terminal escapes".
_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[()][0-9A-Za-z]|[A-Za-z])"
)
# Remaining control characters (keeps tab, newline, carriage return).
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# GitHub classic and fine-grained personal access tokens, plus org/user
# install tokens, as printed by tooling that echoes them.
_GITHUB_TOKEN_RE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{82,})\b"
)
# Private key blocks in PEM form.
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----.*?-----END (?:[A-Z0-9]+ )?PRIVATE KEY-----",
    re.DOTALL,
)
# Userinfo credentials embedded in URLs (https://user:pass@host/...). The
# scheme is kept; only the credential is replaced.
_URL_CREDENTIALS_RE = re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@")

_REDACTION_MARKER = "[REDACTED]"


def sanitize_and_redact(text: str) -> tuple[str, int]:
    """Strip terminal escapes/control characters, then redact secret shapes.

    Returns ``(safe_text, redaction_count)``. Fixed pattern order makes the
    output deterministic: same input, same bytes, same count. The count is
    the number of substituted matches across all patterns. Redaction happens
    before any truncation, so a secret that matched is gone from the output
    regardless of where the byte cap later cuts.
    """
    clean = _ANSI_ESCAPE_RE.sub("", text)
    clean = _CONTROL_RE.sub("", clean)

    def _counted(
        pattern: re.Pattern[str], value: str, replacement: str
    ) -> tuple[str, int]:
        hits = len(pattern.findall(value))
        return pattern.sub(replacement, value), hits

    count = 0
    for pattern, replacement in (
        (_GITHUB_TOKEN_RE, _REDACTION_MARKER),
        (_PRIVATE_KEY_RE, _REDACTION_MARKER),
        (_URL_CREDENTIALS_RE, r"\1" + _REDACTION_MARKER + "@"),
    ):
        clean, hits = _counted(pattern, clean, replacement)
        count += hits
    return clean, count


def redact_log(text: str) -> tuple[str, int]:
    """Sanitize + redact one job log and cap it to the in-memory bound.

    The cap keeps only the tail of the redacted text: failure detail is at
    the end of a log, and a cut after redaction can never recreate a match
    of the closed pattern set (a truncated token is shorter than every
    pattern requires).
    """
    clean, count = sanitize_and_redact(text)
    encoded = clean.encode("utf-8")
    if len(encoded) <= JOB_LOG_MAX_REDACTED_BYTES:
        return clean, count
    tail = encoded[-JOB_LOG_MAX_REDACTED_BYTES:]
    return tail.decode("utf-8", errors="replace"), count


# --- bounded failure evidence -----------------------------------------------


def failed_jobs_of(jobs: dict[str, object]) -> list[dict[str, object]]:
    """The run's failed terminal jobs, ordered deterministically (id asc).

    Only jobs with a conclusion in FAILED_JOB_CONCLUSIONS qualify
    ("failed terminal jobs and failed steps only"); a cancelled job is not
    failure evidence. Entries that are not dicts or carry no integer id are
    skipped — a malformed row cannot shape the record.
    """
    raw_jobs = jobs.get("jobs")
    candidates: list[tuple[int, dict[str, object]]] = []
    if isinstance(raw_jobs, list):
        for entry in raw_jobs:
            if not isinstance(entry, dict):
                continue
            if entry.get("conclusion") not in FAILED_JOB_CONCLUSIONS:
                continue
            raw_id = entry.get("id")
            if isinstance(raw_id, int):
                candidates.append((raw_id, entry))
    candidates.sort(key=lambda pair: pair[0])
    return [entry for _, entry in candidates]


def build_failure_evidence(
    *,
    repository: str,
    pull_request: int | None,
    base_sha: str | None,
    head_sha: str | None,
    run: dict[str, object],
    jobs: dict[str, object],
    log_texts: dict[int, str | None],
    observed_at: str,
) -> dict[str, object]:
    """Assemble ci-failure.v1 for an accepted run.

    ``log_texts`` maps job id to the job's raw log (None when the fetch
    failed — that job's steps then carry no excerpt and ``log_available`` is
    false; log availability is best-effort and time-bounded by forge
    retention, so a missing log must not invalidate the whole record). Every excerpt is sanitized,
    redacted, and capped; the 20,000-byte budget is applied in deterministic
    order (job id asc, step number asc for step excerpts, then smallest log
    first across the job-level ones) and ``truncated`` reports whether
    anything was dropped. Only the redacted bytes are returned; no raw log
    text leaves this function.

    **Step granularity is a GitHub shape, not a universal one.**
    Forgejo's job rows carry no ``steps`` array at all, so keying the
    excerpt on a failed step discarded every log this function had already
    fetched and redacted: ``failed_steps: []`` with ``bytes_returned: 0``
    on every red Forgejo lane. Each job therefore also carries a job-level
    ``excerpt``, populated exactly when the job produced no failed steps to
    hang the log on. The two are mutually exclusive by construction, so a
    consumer reads whichever is non-null and never double-counts the budget.

    The alternative — one synthesised ``failed_steps`` entry per job — was
    rejected: it would assert that a failed step exists where the forge
    reported no steps whatsoever, which is the same fabrication
    the Forgejo backend's ``_translated_job`` is forbidden from making, moved
    one module downstream and into a versioned record.

    **Job-level excerpts are spent smallest log first**, because job-id order
    is not the order of usefulness. A large early log and a short later one,
    spent by id, give the whole budget to the first and nothing to the
    second - dropping the short summary log that actually said what failed. Smallest first maximises how
    many failing jobs are represented and lets a short log arrive whole; the
    large one takes what is left and ``truncated`` says so.
    """
    failed_jobs: list[dict[str, object]] = []
    truncated = False
    budget = FAILURE_EVIDENCE_MAX_BYTES
    returned = 0
    redaction_count = 0

    def take_tail(source: str) -> str:
        """Spend the remaining budget on the tail of one redacted log.

        The tail, not the head: the failure detail is at the end. Callers
        guard on ``budget > 0`` so the slice is never ``[-0:]``, which would
        return the whole log and overspend.
        """
        nonlocal truncated, returned, budget
        encoded = source.encode("utf-8")
        cut = encoded[-budget:]
        if len(cut) < len(encoded):
            truncated = True
        returned += len(cut)
        budget -= len(cut)
        return cut.decode("utf-8", errors="replace")

    #: (encoded log size, job id, redacted log, the record entry to fill)
    deferred: list[tuple[int, int, str, dict[str, object]]] = []

    for job in failed_jobs_of(jobs):
        raw_job_id = job.get("id")
        if not isinstance(raw_job_id, int):
            continue
        job_id = raw_job_id
        job_name = job.get("name")
        raw_log = log_texts.get(job_id)
        excerpt_source: str | None = None
        if raw_log is not None:
            excerpt_source, redactions = redact_log(raw_log)
            redaction_count += redactions
        failed_steps: list[dict[str, object]] = []
        steps = job.get("steps")
        if isinstance(steps, list):
            ordered: list[tuple[int, dict[str, object]]] = []
            for step in steps:
                if not isinstance(step, dict):
                    continue
                raw_number = step.get("number")
                if (
                    isinstance(raw_number, int)
                    and step.get("conclusion") in FAILED_STEP_CONCLUSIONS
                ):
                    ordered.append((raw_number, step))
            ordered.sort(key=lambda pair: pair[0])
            for _number, step in ordered:
                step_name = step.get("name")
                excerpt: str | None = None
                if excerpt_source is not None and budget > 0:
                    excerpt = take_tail(excerpt_source)
                failed_steps.append(
                    {
                        "step_name": step_name if isinstance(step_name, str) else None,
                        "excerpt": excerpt,
                    }
                )
        entry: dict[str, object] = {
            "job_id": job_id,
            "job_name": job_name if isinstance(job_name, str) else None,
            "log_available": raw_log is not None,
            "failed_steps": failed_steps,
            "excerpt": None,
        }
        if not failed_steps and excerpt_source is not None:
            # No failed step to attach the log to — either the forge reports
            # no `steps` array (Forgejo) or it reported one in which nothing
            # carries a failed conclusion. Both are the same condition for a
            # reader: the log is the job's, at job granularity. Spending is
            # deferred to the pass below so the order can be chosen.
            deferred.append((len(excerpt_source.encode("utf-8")), job_id, excerpt_source, entry))
        failed_jobs.append(entry)

    # Smallest log first, job id breaking a tie: see the docstring. The record
    # itself stays in job-id order — `failed_jobs` was appended above, and only
    # the excerpts are filled in here.
    deferred.sort(key=lambda item: (item[0], item[1]))
    for _size, _job_id, source, entry in deferred:
        if budget <= 0:
            break
        entry["excerpt"] = take_tail(source)

    return {
        "schema": CI_FAILURE_SCHEMA,
        "repository": repository,
        "pull_request": pull_request,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "workflow_run_id": run.get("id"),
        "failed_jobs": failed_jobs,
        "bytes_returned": returned,
        "truncated": truncated,
        "redaction_count": redaction_count,
        "observed_at": observed_at,
    }
