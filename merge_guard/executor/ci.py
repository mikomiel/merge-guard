"""The CI evidence provider, as the executor modules and the tests import it.

The code lives in ``merge_guard.evidence`` (``ci-evidence.v1``) and
``merge_guard.failure_excerpt`` (``ci-failure.v1``). This module re-exports the
names that its readers use, and it binds the functions that judge a run to the
CI values that the executor policy states.
"""

from collections.abc import Callable, Mapping
from typing import Any

from .. import evidence as _evidence
from ..evidence import (
    CI_ANSWER_REASONS,
    CI_REASON_CODES,
    CI_VERDICTS,
    RETRY_IN_PROGRESS_SECONDS,
    RETRY_STALE_SECONDS,
    TERMINAL_FAILURE_CONCLUSIONS,
    CiEvidenceAnswer,
    CiPolicy,
    TrustProfile,
    complete_failed_job_names,
    needs_jobs_fetch,
    newer_run_in_flight,
    progress_trust_ok,
    run_status_supports_progress,
    select_newest_run,
    selection_metadata,
    with_job_lifecycle,
)
from ..evidence import CONCLUSION_RE as _CONCLUSION_RE
from ..failure_excerpt import (
    _REDACTION_MARKER,
    FAILURE_EVIDENCE_MAX_BYTES,
    build_failure_evidence,
    failed_jobs_of,
    sanitize_and_redact,
)
from .contracts import port_unconfigured

__all__ = [
    "CI_ANSWER_REASONS",
    "CI_REASON_CODES",
    "CI_VERDICTS",
    "FAILURE_EVIDENCE_MAX_BYTES",
    "POLICY",
    "RETRY_IN_PROGRESS_SECONDS",
    "RETRY_STALE_SECONDS",
    "TERMINAL_FAILURE_CONCLUSIONS",
    "_CONCLUSION_RE",
    "_REDACTION_MARKER",
    "CiEvidenceAnswer",
    "CiPolicy",
    "TrustProfile",
    "admits_narrowed_run",
    "base_push_failed_jobs",
    "build_failure_evidence",
    "ci_evidence_answer",
    "complete_failed_job_names",
    "derive_verdict",
    "evaluate_evidence",
    "failed_jobs_of",
    "needs_jobs_fetch",
    "newer_run_in_flight",
    "profile_meets_requirement",
    "progress_trust_ok",
    "run_status_supports_progress",
    "sanitize_and_redact",
    "select_newest_run",
    "selection_metadata",
    "terminal_full_failure",
    "with_job_lifecycle",
]

# The CI values of the executor policy. `merge_open_prs.configure_policy` sets it.
# Unset, a read of one refuses and names the seam `ci_policy`.
POLICY: CiPolicy | None = None

# The names that are a value of the configured policy.
_POLICY_NAMES: dict[str, Callable[[CiPolicy], object]] = {
    "BASE_RUN_EVENT": lambda policy: policy.base_run_event,
    "FORGEJO_LAUNCHER_PATH": lambda policy: policy.trust_profile.launcher_path,
    "FORGEJO_TRUST_PROFILE": lambda policy: policy.trust_profile,
    "IDENTITY_JOB_NAMES": lambda policy: policy.identity_job_names,
    "NARROWED_PROFILE": lambda policy: policy.narrowed_profile,
    "STRONGEST_PROFILE": lambda policy: policy.strongest_profile,
    "STRONGEST_PROFILE_JOB": lambda policy: policy.strongest_profile_job,
}


def _policy() -> CiPolicy:
    if POLICY is None:
        port_unconfigured("ci_policy")
    return POLICY


def __getattr__(name: str) -> Any:
    if name not in _POLICY_NAMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _POLICY_NAMES[name](_policy())


def admits_narrowed_run(evidence: dict[str, object] | None) -> bool:
    return _evidence.admits_narrowed_run(evidence, policy=_policy())


def terminal_full_failure(evidence: dict[str, object] | None) -> bool:
    return _evidence.terminal_full_failure(evidence, policy=_policy())


def base_push_failed_jobs(**facts: Any) -> frozenset[str] | None:
    return _evidence.base_push_failed_jobs(**facts, policy=_policy())


def ci_evidence_answer(ci_status: Mapping[str, object] | None, **facts: Any) -> CiEvidenceAnswer:
    return _evidence.ci_evidence_answer(ci_status, **facts, policy=_policy())


def profile_meets_requirement(required: str, observed: str) -> bool:
    return _evidence.profile_meets_requirement(required, observed, _policy().job_profiles.values())


def derive_verdict(evidence: dict[str, object]) -> tuple[str, str]:
    return _evidence.derive_verdict(evidence, job_profiles=_policy().job_profiles)


def evaluate_evidence(
    *, trust_profile: TrustProfile | None = None, job_profiles: Mapping[str, str] | None = None,
    **facts: Any,
) -> dict[str, object]:
    return _evidence.evaluate_evidence(
        trust_profile=_policy().trust_profile if trust_profile is None else trust_profile,
        job_profiles=_policy().job_profiles if job_profiles is None else job_profiles,
        **facts)
