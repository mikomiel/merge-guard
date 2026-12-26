"""The step that prepares the row of one repository after a successful listing.

It drops what the listing no longer shows and clears the candidate marks that wait. It
runs before anything that costs time or money. ``docs/queue-rehearsal.md`` has the steps.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping
from typing import Any

from .queue_evidence import RENOVATE_HOLD_REASONS
from .queue_order import ListingFacts
from .queue_state import QueueStateError
from .queue_turn import RepositoryTurn

LOGGER = logging.getLogger(__name__)


def forget_consent(row: dict[str, Any], key: str) -> None:
    consents = row.get("consented", {})
    consents.pop(key, None)
    if not consents:
        row.pop("consented", None)


def note_bypass(turn: RepositoryTurn, row: dict[str, Any], numbers: list[int]) -> None:
    """Warn once when a held or consented Renovate pull request merged outside the queue.

    Call it before the parks of departed pull requests are dropped. A failed read is only
    logged: the pull request left the queue either way.
    """
    held = {key for key, parked in row["parked"].items() if parked["reason"] in RENOVATE_HOLD_REASONS}
    for key in sorted(held | set(row.get("consented", {})), key=int):
        if int(key) in numbers:
            continue
        forget_consent(row, key)
        inspected = turn.inspect(int(key))
        if not inspected.get("ok"):
            LOGGER.warning("automerge: renovate hold left the queue unread %s#%s %s",
                           turn.name, key, inspected.get("code"))
            continue
        merged_by = inspected.get("merged_by")
        # The queue never merges a held one, so only a consented one can be its own merge.
        if inspected.get("pr_state") == "merged" and (
                key in held or merged_by is None or merged_by != turn.rules.executor_login):
            LOGGER.warning("automerge: renovate hold merged outside the queue %s#%s by %s",
                           turn.name, key, merged_by or "unknown")


def clear_candidate(turn: RepositoryTurn, pr: int, inspected: Mapping[str, Any] | None = None, *,
                    marked: bool = False) -> bool:
    """Clear the merge-candidate mark of a pull request that the queue parks or drops.

    True when the mark is confirmed absent. False leaves it uncertain, for a later try.
    """
    if not turn.rules.evidence.marks_candidates:
        return True
    if inspected is not None and inspected.get("merge_candidate") is not True and not marked:
        return True
    try:
        cleared = turn.gate.mark_candidate(turn.name, pr, False)
    except QueueStateError:
        raise
    except Exception as exc:  # noqa: BLE001 - any adapter error leaves the mark uncertain
        LOGGER.warning("automerge: %s#%s merge-candidate mark not cleared: %s",
                       turn.name, pr, type(exc).__name__)
        return False
    if not cleared.get("ok"):
        LOGGER.warning("automerge: %s#%s merge-candidate mark not cleared: %s",
                       turn.name, pr, cleared.get("code") or "PR_CANDIDATE_UNCONFIRMED")
        return False
    return True


def flush_candidate_clears(turn: RepositoryTurn, row: dict[str, Any], *,
                           open_prs: Collection[int], save: Callable[[], None]) -> None:
    """Clear the marks that wait in ``row``. Each one that is done is saved at once."""
    pending = row.get("clear_candidates")
    if not pending:
        return
    active = row.get("active")
    active_pr = active["pr"] if isinstance(active, dict) else None
    for pr in list(pending):
        # A closed one needs no clear, and the active one must keep its mark.
        if pr in open_prs and pr != active_pr and not clear_candidate(turn, pr):
            continue
        pending.remove(pr)
        if not pending:
            row.pop("clear_candidates", None)
        save()


def prepare_row(turn: RepositoryTurn, row: dict[str, Any], facts: ListingFacts, numbers: list[int], *,
                open_prs: Collection[int], save: Callable[[], None]) -> bool:
    """Bring ``row`` up to date with the listing. True for an integrity stop.

    ``numbers`` are the pull requests that can still get a turn. ``open_prs`` are all that
    the listing showed.
    """
    if turn.summary["authority_integrity_failed"]:
        return True
    note_bypass(turn, row, numbers)
    for key in list(row["parked"]):
        if int(key) not in numbers:
            del row["parked"][key]
    for key, parked in row["parked"].items():
        parked.setdefault("since", turn.now())  # a park that was written without a time
        if parked["reason"] == "ci_failed" and int(key) in facts.renovate:
            # Only the reason changes, so the age and the failure evidence stay.
            parked["reason"] = "renovate_ci_failed"
            LOGGER.info("automerge park reclassified: %s#%s ci_failed -> renovate_ci_failed",
                        turn.name, key)
    if (active := row["active"]) is not None and active["pr"] not in numbers:
        row["active"] = None  # merged before a crash, or closed or made a draft elsewhere
    flush_candidate_clears(turn, row, open_prs=open_prs, save=save)
    save()
    return False
