"""The state file of a merge queue: its format, its validation, its lock and its write.

The file is only a scheduling memory: which pull request owns the next turn and why
another one was parked. The forge, CI and the reviews stay the authority. A file that
is unsafe or not in this format is refused as a whole, never repaired or partly read.
A change holds the executor lock and replaces the file atomically, so two writers cannot
undo each other and a crash leaves the old or the new file. ``docs/queue-state.md`` has
the format and the command.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

VERSION = 1
MAX_BYTES = 256 * 1024
#: The lock beside the state file. Do not rename it: a second executor on the same
#: directory must take the same lock.
LOCK_FILE_NAME = "automerge.lock"
STAGING_BRANCH_PREFIX = "mq/main/staging-"
SHA = re.compile(r"[0-9a-f]{40}\Z")
QUEUE_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")
HOLD_ID = re.compile(r"[A-Za-z0-9._:+-]{1,128}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_REVIEW_ID = re.compile(r"(?:[0-9]+|none)\Z")
CI_RUN_STATES = frozenset({"CI_RUN_MISSING", "CI_RUN_QUEUED", "CI_RUN_IN_PROGRESS"})
MAIN_RERUN_SETTLED = frozenset({"RERUN_NOT_RED", "RERUN_LIMIT_REACHED"})
#: Who must act before a parked pull request can move.
PARK_OWNERS = {reason: owner for owner, reasons in {
    "author": "changes_requested conflict ci_failed claim_unavailable author_hold",
    "queue": "ci_stalled evidence_unavailable mergeability_unknown",
    "operator": """review_execution_failed gate_blocked stuck ci_run_missing pull_ref_stale
        already_in_base renovate_ci_failed renovate_changes_requested renovate_major renovate_premerge
        renovate_labels_unknown renovate_consent_missing hold_labels_unknown batch_orphan_untrusted""",
}.items() for reason in reasons.split()}
PARK_REASONS = frozenset(PARK_OWNERS)
CONSENT_REASONS = frozenset({"renovate_major", "renovate_premerge"})
AUTHOR_REVIEW_RERUNS = "author_review_reruns"


class QueueStateError(RuntimeError):
    """The queue cannot safely use its scheduling state. The message is the code."""


Check = Callable[[Any], bool]


def _integer(least: int) -> Check:
    return lambda value: type(value) is int and value >= least


_count, _number = _integer(0), _integer(1)


def _time(value: Any) -> bool:
    return type(value) in {int, float} and math.isfinite(value) and value >= 0


def _matches(pattern: re.Pattern[str]) -> Check:
    return lambda value: isinstance(value, str) and pattern.fullmatch(value) is not None


def _one_of(words: frozenset[str]) -> Check:
    return lambda value: isinstance(value, str) and value in words


def _or_none(check: Check) -> Check:
    return lambda value: value is None or check(value)


_sha, _code = _matches(SHA), _matches(QUEUE_CODE)


def _array(*checks: Check) -> Check:
    """A list with one check for each position."""
    return lambda value: (isinstance(value, list) and len(value) == len(checks)
                          and all(check(item) for check, item in zip(checks, value)))


def _list(check: Check, least: int = 0, most: float = math.inf) -> Check:
    return lambda value: (isinstance(value, list) and least <= len(value) <= most
                          and all(check(item) for item in value))


def _unique(check: Check) -> Check:
    """A list that passes ``check`` and repeats no item."""
    return lambda value: check(value) and len(set(value)) == len(value)


def _number_key(key: Any) -> bool:
    return isinstance(key, str) and key.isdecimal() and int(key) > 0 and str(int(key)) == key


def _by_number(check: Check) -> Check:
    """An object from a pull request number, written as a string, to a checked value."""
    return lambda value: (isinstance(value, dict)
                          and all(_number_key(key) and check(item) for key, item in value.items()))


def _object(required: Mapping[str, Check], optional: Mapping[str, Check] | None = None) -> Check:
    """An object with all required keys, no unknown key and every value checked."""
    checks = {**required, **(optional or {})}
    return lambda value: (isinstance(value, dict) and required.keys() <= value.keys() <= checks.keys()
                          and all(checks[key](item) for key, item in value.items()))


def _run(value: Any) -> bool:
    pair = _array(_or_none(_number), _or_none(_number))(value)
    return pair and (value[0] is not None or value[1] is None)


_MEMBER = _object({"pr": _number, "head": _sha, "base": _sha, "claim": _matches(DIGEST),
                   "review": _matches(_REVIEW_ID)})


def _members(value: Any) -> bool:
    return (_list(_MEMBER, 1, 8)(value)
            and all(len({member[key] for member in value}) == len(value) for key in ("pr", "head")))


_BATCH = _object(
    {"pr": _number, "branch": lambda value: isinstance(value, str) and value.startswith(STAGING_BRANCH_PREFIX),
     "base": _sha, "head": _sha, "tree": _sha, "members": _members, "run": _run,
     "wait_since": _time, "rerun_used": lambda value: type(value) is bool},
    {"progress": _array(_one_of(CI_RUN_STATES), _time)})
_ACTIVE = _object(
    {"pr": _number, "head": _sha, "base": _sha, "run": _run, "wait_since": _time},
    {"started": lambda value: type(value) is bool, "scanned": _time, "refreshed": _sha,
     "refreshed_head": _sha, "progress": _array(_code, _time), "ci_missing": _array(_sha, _time),
     "unmergeable": _array(_sha, _sha, _time), "retained": _array(_code, _number)})
_PARKED = _object(
    {"reason": _one_of(PARK_REASONS), "head": _sha, "run": _run,
     "review": _array(_or_none(_number), _or_none(_one_of(
         frozenset({"REQUEST_CHANGES", "human_changes_requested", "none"}))))},
    {"base": _sha, "since": _time, "claim_sha": _or_none(_matches(DIGEST)), "code": _code})
_ROW = _object(
    {"active": _or_none(_ACTIVE), "parked": _by_number(_PARKED)},
    {"published": _by_number(_array(_sha, lambda value: isinstance(value, str))),
     "consented": _by_number(_array(_sha, _one_of(CONSENT_REASONS))),
     "rejected": _by_number(_array(_sha, _number, _code)),
     "suspects": _by_number(_array(_sha, _number, _or_none(_number), _count)),
     "held": _matches(HOLD_ID), "review_ahead": _number, "serial_due": _number,
     "agent_streak": _count, "normal_streak": _count,
     # Any value: a damaged count must not stop the queue.
     "ticket_streak": lambda value: True,
     "main_rerun_checked": _array(_sha, _one_of(MAIN_RERUN_SETTLED)),
     "clear_candidates": _unique(_list(_number)),
     AUTHOR_REVIEW_RERUNS: _by_number(_unique(_list(_sha))),
     "batch": _or_none(_BATCH),
     "pending_splits": _list(_unique(_list(_number, 1, 8)), most=16)})
_STATE = _object(
    {"version": lambda value: type(value) is int and value == VERSION,
     "repositories": lambda value: isinstance(value, dict) and all(map(_ROW, value.values())),
     "cursor": _count},
    {"last_pass": _time})


def validate(state: Any, repositories: Iterable[str]) -> dict[str, Any]:
    """Return ``state`` itself, or raise when it is not a state of these repositories."""
    try:
        if _STATE(state) and set(state["repositories"]) <= set(repositories):
            return state
    except (OverflowError, ValueError) as exc:  # a time or a number key too large to convert
        raise QueueStateError("AUTOMERGE_STATE_INVALID") from exc
    raise QueueStateError("AUTOMERGE_STATE_INVALID")


def encoded_state(state: Any, repositories: Iterable[str]) -> bytes:
    """The bytes of ``state`` as a store writes them, or raise when it must not be written."""
    validate(state, repositories)
    payload = json.dumps(state, separators=(",", ":"), sort_keys=True).encode()
    if len(payload) > MAX_BYTES:
        raise QueueStateError("AUTOMERGE_STATE_FULL")
    return payload


def empty_state() -> dict[str, Any]:
    return {"version": VERSION, "repositories": {}, "cursor": 0}


def parked_details(parked: Mapping[str, Any], consent: list[str] | None) -> dict[str, Any]:
    """The reason and owner of a park. A consent for another head explains a renewed hold."""
    reason = parked["reason"]
    details = {"reason": reason, "owner": PARK_OWNERS[reason]}
    if consent is not None and reason == consent[1] and parked["head"] != consent[0]:
        details.update(reason="renovate_consent_stale", consented_head=consent[0],
                       hold_label=reason.removeprefix("renovate_"))
    return details


def stall_since(record: Mapping[str, Any]) -> float:
    """When the CI stall budget started: the wait start or the last run-state change, if later."""
    progress = record.get("progress")
    return max(record["wait_since"], progress[1]) if progress is not None else record["wait_since"]


def _private_directory(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise QueueStateError("AUTOMERGE_STATE_DIRECTORY_UNSAFE")


def _regular_private(path: Path) -> None:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise QueueStateError("AUTOMERGE_STATE_FILE_UNSAFE")


@contextmanager
def executor_lock(
    lock_path: Path, *, wait_seconds: float = 0.0, poll_seconds: float = 1.0,
    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
    on_wait: Callable[[], None] | None = None,
) -> Iterator[None]:
    """Hold the exclusive lock for the ``with`` body.

    A busy lock is polled for ``wait_seconds``, and ``on_wait`` is called once before
    the first wait. A lock that stays busy raises ``AUTOMERGE_PASS_BUSY``.
    """
    import fcntl  # not on Windows, where the rest of this module must still import

    try:
        _private_directory(lock_path.parent)
    except (FileNotFoundError, PermissionError) as exc:
        raise QueueStateError("AUTOMERGE_STATE_DIRECTORY_UNAVAILABLE") from exc
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise QueueStateError("AUTOMERGE_LOCK_UNAVAILABLE") from exc
    try:
        try:
            info = os.fstat(fd)
        except OSError as exc:
            raise QueueStateError("AUTOMERGE_STATE_FILE_UNSAFE") from exc
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o777 != 0o600):
            raise QueueStateError("AUTOMERGE_STATE_FILE_UNSAFE")
        deadline = clock() + wait_seconds
        waited = False
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                remaining = deadline - clock()
                if remaining <= 0:
                    raise QueueStateError("AUTOMERGE_PASS_BUSY") from exc
            if not waited and on_wait is not None:
                on_wait()
            waited = True
            sleep(min(poll_seconds, remaining))
        yield
    finally:
        os.close(fd)


def write_private(path: Path, payload: bytes) -> None:
    """Replace a private file atomically. The caller holds ``executor_lock``."""
    _private_directory(path.parent)
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".automerge-", dir=path.parent)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists() or path.is_symlink():
            _regular_private(path)
        os.replace(temporary, path)
        temporary = None
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError as exc:
        raise QueueStateError("AUTOMERGE_STATE_WRITE_FAILED") from exc
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


class QueueStore:
    """The state of exactly ``repositories``: a row of any other one refuses the whole file."""

    def __init__(self, path: Path, *, repositories: Iterable[str]) -> None:
        # The store replaces or removes files with these names.
        if path.name == LOCK_FILE_NAME or path.name.startswith(".automerge-"):
            raise QueueStateError("AUTOMERGE_STATE_FILE_UNSAFE")
        self.path = path
        self.repositories = frozenset(repositories)

    @contextmanager
    def locked(self) -> Iterator[dict[str, Any]]:
        """Hold the lock, without waiting for it, and give the state."""
        with executor_lock(self.path.with_name(LOCK_FILE_NAME)):
            # Left by a killed writer. Only the lock holder writes, so none is in use.
            for stale in self.path.parent.glob(".automerge-*"):
                try:
                    stale.unlink()
                except OSError:
                    pass
            yield self.read()

    def save(self, state: dict[str, Any]) -> None:
        """Validate and write the whole state. Call it inside ``locked``."""
        write_private(self.path, encoded_state(state, self.repositories))

    def read(self) -> dict[str, Any]:
        try:
            _private_directory(self.path.parent)
        except FileNotFoundError as exc:
            raise QueueStateError("AUTOMERGE_STATE_DIRECTORY_UNAVAILABLE") from exc
        try:
            _regular_private(self.path)
            if self.path.stat().st_size > MAX_BYTES:
                raise QueueStateError("AUTOMERGE_STATE_INVALID")
            with self.path.open("r", encoding="utf-8") as handle:
                return validate(json.load(handle), self.repositories)
        except FileNotFoundError:
            return empty_state()
        except ValueError as exc:  # includes bad JSON and bad UTF-8
            raise QueueStateError("AUTOMERGE_STATE_INVALID") from exc


def _view(row: Mapping[str, Any]) -> dict[str, Any]:
    active, batch = row.get("active"), row.get("batch")
    consented = row.get("consented", {})
    return {
        "active": None if active is None else {
            "pr": active["pr"], "head": active["head"], "waiting_since": stall_since(active)},
        "parked": {pr: {"head": parked["head"], **parked_details(parked, consented.get(pr))}
                   for pr, parked in row.get("parked", {}).items()},
        "batch": None if batch is None else {
            "pr": batch["pr"], "members": [member["pr"] for member in batch["members"]]},
    }


def _unpark(store: QueueStore, name: str, numbers: list[int] | None) -> dict[str, Any]:
    """Remove and return the parked records of ``numbers``, or all of them for ``None``."""
    with store.locked() as state:
        parked = state["repositories"].get(name, {}).get("parked", {})
        keys = list(parked) if numbers is None else parked.keys() & {str(n) for n in numbers}
        removed = {key: parked.pop(key) for key in keys}
        if removed:
            store.save(state)
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m merge_guard.queue_state",
                                     description="Show a merge queue state file, or unpark.")
    parser.add_argument("--state", required=True, type=Path, metavar="PATH")
    parser.add_argument("--repository", required=True, action="append", metavar="NAME")
    unpark = parser.add_mutually_exclusive_group()
    unpark.add_argument("--unpark", nargs="+", type=int, metavar="N")
    unpark.add_argument("--unpark-all", action="store_true")
    parser.add_argument("--from", dest="source", metavar="NAME", help="the row to unpark from")
    args = parser.parse_args(argv)
    changes = args.unpark is not None or args.unpark_all
    if changes != (args.source is not None):
        parser.error("--from goes with --unpark or --unpark-all, and they need it")
    if changes and args.source not in args.repository:
        parser.error("--from must be one of the --repository names")
    try:
        store = QueueStore(args.state, repositories=args.repository)
        if changes:
            result = {"from": args.source, "unparked": _unpark(store, args.source, args.unpark)}
        else:
            rows = store.read()["repositories"]
            result = {"repositories": {name: _view(rows.get(name, {})) for name in args.repository}}
    except (QueueStateError, OSError, RecursionError) as exc:
        # RecursionError: JSON nested too deeply to parse.
        code = str(exc) if isinstance(exc, QueueStateError) else (
            "AUTOMERGE_STATE_FILE_UNSAFE" if isinstance(exc, OSError) else "AUTOMERGE_STATE_INVALID")
        print(json.dumps({"error": code}))
        print(f"merge_guard_refused: {code}", file=sys.stderr)
        return 1 if code == "AUTOMERGE_PASS_BUSY" else 2  # 1: a retry helps
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
