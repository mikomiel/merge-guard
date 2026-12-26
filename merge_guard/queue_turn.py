"""What one repository carries through one pass of a merge queue: its gate, rules and results.

A failed read of one pull request is a result, not the end of the pass. Two failures are
more: damaged queue state always goes to the caller, and a stop code marks the summary, so
the pass must do no more work. ``docs/queue-rehearsal.md`` shows the results.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .operations import GateOperations, OperationRefused
from .queue_evidence import EvidenceRules
from .queue_parks import CLAIM_ERROR_CODES
from .queue_state import QueueStateError

#: After one of these codes nothing about the gate is certain. An adapter adds its own.
STOP_CODES = frozenset({
    "INTERNAL_ERROR", "PR_MERGE_POSTCONDITION_FAILED", "PR_MERGE_POSTCONDITION_FETCH_FAILED",
    "REVIEW_SUPERVISOR_INVALID", "REVIEW_SUPERVISOR_UNAVAILABLE"})


@dataclass(frozen=True)
class TurnRules:
    """What one repository expects. ``executor_login`` is the account that the queue merges with."""

    evidence: EvidenceRules = field(default_factory=EvidenceRules)
    stop_codes: frozenset[str] = STOP_CODES
    executor_login: str | None = None


def _summary() -> dict[str, Any]:
    return {"results": [], "authority_integrity_failed": False}


def failure_record(pull_request: int, error: Exception) -> dict[str, Any]:
    """The result of a pull request whose operation raised ``error``."""
    if isinstance(error, QueueStateError):
        raise error
    refused = error if isinstance(error, OperationRefused) else None
    record = {"pr": pull_request, "outcome": "retained",
              "reason": (refused and refused.code) or f"CANDIDATE_ERROR:{type(error).__name__}"}
    claim_error = refused.claim_error if refused else None
    # An adapter can break the declared type, and an unhashable value must not raise here.
    if isinstance(claim_error, str) and claim_error in CLAIM_ERROR_CODES:
        record["claim_error"] = claim_error
    return record


@dataclass
class RepositoryTurn:
    """One repository in one pass. ``summary`` holds the results in the order they came."""

    name: str
    gate: GateOperations
    now: Callable[[], float]
    rules: TurnRules = field(default_factory=TurnRules)
    summary: dict[str, Any] = field(default_factory=_summary)

    def inspect(self, pull_request: int) -> dict[str, Any]:
        """The answer of ``inspect``. A read that raised has ``ok`` false and its code."""
        try:
            return dict(self.gate.inspect(self.name, pull_request))
        except Exception as exc:  # noqa: BLE001 - any adapter error is one failed read
            return {"ok": False, "code": failure_record(pull_request, exc)["reason"]}

    def record(self, result: dict[str, Any]) -> bool:
        """Add ``result`` to the summary. True for a code after which the pass must stop."""
        stop = result.get("reason") in self.rules.stop_codes
        if stop:
            result["authority_integrity_failed"] = self.summary["authority_integrity_failed"] = True
        self.summary["results"].append(result)
        return stop
