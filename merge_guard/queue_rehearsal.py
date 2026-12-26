"""Show what a merge queue would do with recorded data. The command writes nothing.

It reads a queue state, a listing and recorded answers of the gate, and runs the steps of
the queue on a copy of one row. ``docs/queue-rehearsal.md`` has the files and the output.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import math
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .operations import AnswerUnusable, CheckedOperations, OperationRefused, read_answer
from .queue_evidence import EvidenceRules
from .queue_order import QueueRules, _read_listing, listing_facts, queue_row
from .queue_prepare import prepare_row
from .queue_state import QueueStateError, QueueStore, encoded_state
from .queue_turn import RepositoryTurn, TurnRules

_SECTIONS = ("inspect", "consent_preserved", "mark_candidate", "queue_status")

#: The steps of one turn, in order. Each takes the arguments of ``prepare_row``.
#: True stops the turn.
STEPS = (prepare_row,)


class RecordedGate:
    """``GateOperations`` from an answers file. A write is only noted in ``operations``."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.operations: list[dict[str, Any]] = []

    def _read(self, operation: str, pull_request: int) -> Any:
        try:
            return self.answers.get(operation, {})[str(pull_request)]
        except KeyError:
            raise OperationRefused("REHEARSAL_ANSWER_MISSING") from None

    def candidates(self, repository):
        raise OperationRefused("REHEARSAL_ANSWER_MISSING")  # the listing is a file of its own

    def inspect(self, repository, pull_request):
        return self._read("inspect", pull_request)

    def consent_preserved(self, repository, pull_request, consented_head, expected_head, expected_base):
        return self._read("consent_preserved", pull_request)

    def mark_candidate(self, repository, pull_request, candidate):
        self.operations.append({"operation": "mark_candidate", "pr": pull_request, "candidate": candidate})
        return self.answers.get("mark_candidate", {}).get(str(pull_request), {"ok": True})

    def queue_status(self, repository, descriptions, published):
        self.operations.append({"operation": "queue_status", "descriptions": dict(descriptions),
                                "published": dict(published)})
        return self.answers.get("queue_status", {"ok": False, "code": "REHEARSAL_ANSWER_MISSING"})

    def merge(self, repository, pull_request, expected_head, expected_base):
        raise OperationRefused("REHEARSAL_WRITE_REFUSED")

    refresh = merge


@contextmanager
def _captured_log() -> Iterator[list[str]]:
    """The log lines of this package, as an operator would read them."""
    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())
    logger = logging.getLogger(__package__)
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield lines
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)


def _read_answers(source: str) -> dict[str, Any]:
    answers = read_answer(source)
    if not all(isinstance(answers.get(section, {}), dict) for section in _SECTIONS):
        raise AnswerUnusable
    return answers


def _rehearse(args: argparse.Namespace, state: dict[str, Any], before: dict[str, Any],
              listed: dict[str, Any], numbers: list[int], answers: dict[str, Any]) -> dict[str, Any]:
    facts = listing_facts(listed, numbers, QueueRules(args.operator))
    row = queue_row(state, args.source)
    gate = RecordedGate(answers)
    turn = RepositoryTurn(
        args.source, CheckedOperations(gate), time.time if args.now is None else lambda: args.now,
        TurnRules(EvidenceRules(args.marks_candidates), executor_login=args.executor))
    # Renovate comes after the others inside each priority.
    ordered = sorted(numbers, key=lambda n: (facts.priorities[n], n in facts.renovate))

    def save() -> None:  # a state that a real queue could not write is a refusal here too
        encoded_state(state, args.repository)

    with _captured_log() as messages:
        stopped = any(step(turn, row, facts, ordered, open_prs=frozenset(numbers), save=save)
                      for step in STEPS)
    return {"from": args.source, "stopped": stopped, "results": turn.summary["results"],
            "operations": gate.operations, "messages": messages, "before": before, "after": row}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m merge_guard.queue_rehearsal",
                                     description="Show what a merge queue would do. Writes nothing.")
    parser.add_argument("--state", required=True, type=Path, metavar="PATH")
    parser.add_argument("--repository", required=True, action="append", metavar="NAME")
    parser.add_argument("--from", dest="source", required=True, metavar="NAME")
    parser.add_argument("--operator", required=True, metavar="LOGIN")
    parser.add_argument("--executor", required=True, metavar="LOGIN", help="the account that merges")
    parser.add_argument("--listing", required=True, metavar="FILE", help="'-' is standard input")
    parser.add_argument("--answers", required=True, metavar="FILE")
    parser.add_argument("--marks-candidates", action="store_true",
                        help="CI runs in full only on a marked merge candidate")
    parser.add_argument("--now", type=float, metavar="SECONDS", help="default: the clock")
    args = parser.parse_args(argv)
    if args.source not in args.repository:
        parser.error("--from must be one of the --repository names")
    if not args.operator or not args.executor:
        parser.error("--operator and --executor must not be empty")
    if args.now is not None and not 0 <= args.now < math.inf:
        parser.error("--now must be a time of 0 or more")
    unusable = "queue_listing_unusable"
    try:
        listed, numbers = _read_listing(args.listing)
        unusable = "queue_answers_unusable"
        answers = _read_answers(args.answers)
        state = QueueStore(args.state, repositories=args.repository).read()
        # Outside the next ``try``: a row too deep to copy is damaged state, not a damaged answer.
        before = copy.deepcopy(queue_row(state, args.source))
        try:
            report = _rehearse(args, state, before, listed, numbers, answers)
        except RecursionError as exc:  # an answer value that is too deep to log
            raise AnswerUnusable from exc
    except (AnswerUnusable, QueueStateError, OSError, RecursionError) as exc:
        if isinstance(exc, AnswerUnusable):
            code = unusable
        elif isinstance(exc, QueueStateError):
            code = str(exc)
        else:  # as in queue_state: the system refused the read, or the JSON is too deep
            code = "AUTOMERGE_STATE_FILE_UNSAFE" if isinstance(exc, OSError) else "AUTOMERGE_STATE_INVALID"
        print(json.dumps({"error": code}))
        print(f"merge_guard_refused: {code}", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
