"""The queue state file: what is accepted and refused, the lock, the write and the command."""

from __future__ import annotations

import copy
import json
import os

import pytest

from merge_guard import queue_state as qs

A, B, C, DIGEST = "a" * 40, "b" * 40, "c" * 40, "d" * 64
posix = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
MEMBER = {"pr": 3, "head": A, "base": B, "claim": DIGEST, "review": "none"}
FULL = {"version": 1, "cursor": 0, "last_pass": 5.5, "repositories": {"example": {
    "active": {"pr": 1, "head": A, "base": B, "run": [7, 1], "wait_since": 10, "started": True,
               "scanned": 1, "refreshed": C, "refreshed_head": C, "progress": ["CI_RUN_QUEUED", 20],
               "ci_missing": [A, 1], "unmergeable": [A, B, 1], "retained": ["SOME_CODE", 2]},
    "parked": {"2": {"reason": "renovate_major", "head": B, "run": [None, None],
                     "review": [4, "none"], "base": A, "since": 1, "claim_sha": DIGEST, "code": "X"}},
    "published": {"2": [A, "text"]}, "consented": {"2": [A, "renovate_major"]},
    "rejected": {"2": [A, 4, "X"]}, "suspects": {"2": [A, 9, None, 0]}, "held": "plan:1",
    "review_ahead": 1, "serial_due": 2, "agent_streak": 0, "normal_streak": 0, "ticket_streak": "any",
    "main_rerun_checked": [A, "RERUN_NOT_RED"], "clear_candidates": [2],
    "author_review_reruns": {"2": [A]}, "pending_splits": [[1, 2]],
    "batch": {"pr": 9, "branch": "mq/main/staging-1", "base": A, "head": B, "tree": C,
              "members": [MEMBER, {**MEMBER, "pr": 4, "head": B}], "run": [1, None], "wait_since": 0,
              "rerun_used": False, "progress": ["CI_RUN_MISSING", 1]}}}}
ROW = ("repositories", "example")
ACTIVE, PARKED, BATCH = (*ROW, "active"), (*ROW, "parked", "2"), (*ROW, "batch")
DROP = object()


def changed(path, value):
    state = copy.deepcopy(FULL)
    target = state
    for key in path[:-1]:
        target = target[key]
    if value is DROP:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return state


def refused(state):
    with pytest.raises(qs.QueueStateError, match="^AUTOMERGE_STATE_INVALID$"):
        qs.validate(state, {"example"})


OPTIONAL = [("last_pass",)]
OPTIONAL += [(*ROW, key) for key in FULL["repositories"]["example"] if key not in ("active", "parked")]
OPTIONAL += [(*ACTIVE, key) for key in ("started", "scanned", "refreshed", "refreshed_head", "progress",
                                        "ci_missing", "unmergeable", "retained")]
OPTIONAL += [(*PARKED, key) for key in ("base", "since", "claim_sha", "code")] + [(*BATCH, "progress")]
BAD = [
    (("version",), True), (("version",), 2), (("cursor",), -1), (("cursor",), 0.0),
    (("last_pass",), float("nan")), (("last_pass",), 10**400), (("extra",), 1), (("repositories",), []),
    (("repositories", "other"), {"active": None, "parked": {}}), (ROW, []), ((*ROW, "extra"), 1),
    ((*ROW, "active"), DROP), ((*ROW, "parked"), []), ((*ROW, "held"), "a b"),
    ((*ROW, "review_ahead"), 0), ((*ROW, "agent_streak"), True), ((*ROW, "serial_due"), 1.0),
    ((*ROW, "published"), None), ((*ROW, "published", "02"), [A, ""]),
    ((*ROW, "published", "9" * 5000), [A, ""]), ((*ROW, "consented", "2", 1), ["renovate_major"]),
    ((*ROW, "rejected", "2", 1), None), ((*ROW, "suspects", "2", 3), -1),
    ((*ROW, "main_rerun_checked", 1), {}), ((*ROW, "clear_candidates"), [2, 2]),
    ((*ROW, "author_review_reruns", "2"), [A, A]), ((*ROW, "pending_splits"), [[]]),
    ((*ROW, "pending_splits"), [[1]] * 17), ((*ACTIVE, "pr"), True), ((*ACTIVE, "head"), A + "\n"),
    ((*ACTIVE, "run"), [None, 1]), ((*ACTIVE, "wait_since"), float("inf")), ((*ACTIVE, "started"), 1),
    ((*ACTIVE, "progress", 0), "lower"), ((*PARKED, "reason"), []), ((*PARKED, "run"), DROP),
    ((*PARKED, "review", 1), "APPROVED"), ((*PARKED, "claim_sha"), "D" * 64),
    ((*BATCH, "branch"), "main"), ((*BATCH, "rerun_used"), 0), ((*BATCH, "members"), []),
    ((*BATCH, "members"), [MEMBER, MEMBER]), ((*BATCH, "members", 0, "review"), 1),
    ((*BATCH, "progress", 0), "OTHER"),
]


def test_a_full_state_is_returned_as_the_same_object():
    assert qs.validate(FULL, {"example"}) is FULL


@pytest.mark.parametrize("path", OPTIONAL, ids=lambda path: ".".join(path[-2:]))
def test_each_optional_field_can_be_absent(path):
    qs.validate(changed(path, DROP), {"example"})


@pytest.mark.parametrize(("path", "value"), BAD,
                         ids=[f"{'.'.join(map(str, path[-2:]))}-{n}" for n, (path, _) in enumerate(BAD)])
def test_a_changed_state_is_refused(path, value):
    refused(changed(path, value))


def state_file(tmp_path, content):
    tmp_path.chmod(0o700)
    path = tmp_path / "queue.json"
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)
    return path


def show(path, capsys):
    code = qs.main(["--state", str(path), "--repository", "example", "--repository", "empty"])
    out, err = capsys.readouterr()
    return code, json.loads(out), err


@posix
def test_the_command_shows_the_queue_and_writes_nothing(tmp_path, capsys):
    path = state_file(tmp_path, json.dumps(FULL))
    before = path.stat().st_mtime_ns
    nothing = {"active": None, "parked": {}, "batch": None}
    assert show(path, capsys) == (0, {"repositories": {"empty": nothing, "example": {
        "active": {"pr": 1, "head": A, "waiting_since": 20},
        "parked": {"2": {"head": B, "reason": "renovate_consent_stale", "owner": "operator",
                         "consented_head": A, "hold_label": "major"}},
        "batch": {"pr": 9, "members": [3, 4]}}}}, "")
    assert path.stat().st_mtime_ns == before and list(tmp_path.iterdir()) == [path]
    path.unlink()
    assert show(path, capsys)[1] == {"repositories": {"empty": nothing, "example": nothing}}


@posix
@pytest.mark.parametrize(("spoil", "code"), [
    (lambda path: path.chmod(0o640), "FILE_UNSAFE"),
    (lambda path: os.link(path, path.with_name("second")), "FILE_UNSAFE"),
    (lambda path: (path.rename(path.with_name("real")), path.symlink_to("real")), "FILE_UNSAFE"),
    (lambda path: path.parent.chmod(0o750), "DIRECTORY_UNSAFE"),
    (lambda path: path.write_text(" " * (qs.MAX_BYTES + 1)), "INVALID"),
    (lambda path: path.write_text("{"), "INVALID"),
    (lambda path: path.write_bytes(b"\xff"), "INVALID"),
    (lambda path: path.write_text("[" * 200_000), "INVALID"),
], ids=["group-readable", "hard-link", "symlink", "directory-mode", "too-large", "not-json",
        "not-utf8", "too-deep"])
def test_an_unsafe_or_unreadable_file_is_refused(tmp_path, capsys, spoil, code):
    path = state_file(tmp_path, json.dumps(FULL))
    spoil(path)
    code = f"AUTOMERGE_STATE_{code}"
    assert show(path, capsys) == (2, {"error": code}, f"merge_guard_refused: {code}\n")


@posix
def test_a_missing_directory_is_refused(tmp_path, capsys):
    assert show(tmp_path / "absent" / "queue.json", capsys)[1] == {
        "error": "AUTOMERGE_STATE_DIRECTORY_UNAVAILABLE"}


def store_of(tmp_path, content=None):
    path = state_file(tmp_path, json.dumps(content or FULL))
    return qs.QueueStore(path, repositories={"example"})


def refusal(code):
    return pytest.raises(qs.QueueStateError, match=f"^AUTOMERGE_{code}$")


@posix
@pytest.mark.parametrize("name", ["automerge.lock", ".automerge-queue.json"])
def test_a_reserved_name_is_refused_and_kept(tmp_path, capsys, name):
    path = state_file(tmp_path, json.dumps(FULL)).rename(tmp_path / name)
    assert unpark(path, "--from", "example", "--unpark-all") == 2
    assert json.loads(capsys.readouterr().out) == {"error": "AUTOMERGE_STATE_FILE_UNSAFE"}
    assert json.loads(path.read_text()) == FULL


@posix
def test_a_saved_state_is_private_compact_and_read_back(tmp_path):
    tmp_path.chmod(0o700)
    store = qs.QueueStore(tmp_path / "queue.json", repositories={"example"})
    (tmp_path / ".automerge-stale").write_text("left by a killed writer")
    with store.locked() as state:
        assert state == qs.empty_state()
        store.save(FULL)
    assert store.read() == FULL
    assert store.path.read_bytes() == json.dumps(FULL, separators=(",", ":"), sort_keys=True).encode()
    assert store.path.stat().st_mode & 0o777 == 0o600
    assert sorted(item.name for item in tmp_path.iterdir()) == ["automerge.lock", "queue.json"]


@posix
@pytest.mark.parametrize(("path", "value", "code"), [
    (("cursor",), -1, "STATE_INVALID"),
    ((*ROW, "published", "2", 1), "x" * qs.MAX_BYTES, "STATE_FULL"),
], ids=["invalid", "too-large"])
def test_a_refused_save_keeps_the_old_file(tmp_path, path, value, code):
    store = store_of(tmp_path)
    before = store.path.read_bytes()
    with refusal(code):
        store.save(changed(path, value))
    assert store.path.read_bytes() == before


@posix
def test_a_failed_replace_keeps_the_old_file_and_no_temporary(tmp_path, monkeypatch):
    store = store_of(tmp_path)
    before = store.path.read_bytes()

    def fail(*paths):
        raise OSError("synthetic")

    monkeypatch.setattr(os, "replace", fail)
    with refusal("STATE_WRITE_FAILED"):
        store.save(qs.empty_state())
    assert store.path.read_bytes() == before and list(tmp_path.iterdir()) == [store.path]


@posix
def test_a_second_holder_waits_and_gets_the_lock_after_release(tmp_path):
    store = store_of(tmp_path)
    lock = tmp_path / "automerge.lock"
    now, naps, waits = [0.0], [], []

    def sleep(seconds):
        naps.append(seconds)
        now[0] += seconds

    with store.locked():
        with refusal("PASS_BUSY"), store.locked():
            pass
        with refusal("PASS_BUSY"), qs.executor_lock(
                lock, wait_seconds=2.5, clock=lambda: now[0], sleep=sleep,
                on_wait=lambda: waits.append(1)):
            pass
    assert naps == [1.0, 1.0, 0.5] and waits == [1]
    with store.locked() as state:
        assert state == FULL


@posix
@pytest.mark.parametrize(("spoil", "code"), [
    (lambda lock: lock.chmod(0o640), "STATE_FILE_UNSAFE"),
    (lambda lock: os.link(lock, lock.with_name("second")), "STATE_FILE_UNSAFE"),
    (lambda lock: (lock.rename(lock.with_name("real")), lock.symlink_to("real")), "LOCK_UNAVAILABLE"),
    (lambda lock: lock.parent.chmod(0o750), "STATE_DIRECTORY_UNSAFE"),
], ids=["group-readable", "hard-link", "symlink", "directory-mode"])
def test_an_unsafe_lock_is_refused(tmp_path, spoil, code):
    store = store_of(tmp_path)
    with store.locked():
        pass
    spoil(tmp_path / "automerge.lock")
    with refusal(code), store.locked():
        pass


def unpark(path, *arguments):
    return qs.main(["--state", str(path), "--repository", "example", "--repository", "empty",
                    *arguments])


@posix
@pytest.mark.parametrize("which", [["--unpark", "2", "2", "8"], ["--unpark-all"]], ids=["some", "all"])
def test_unpark_removes_and_reports_the_records(tmp_path, capsys, which):
    store = store_of(tmp_path)
    assert unpark(store.path, "--from", "example", *which) == 0
    record = FULL["repositories"]["example"]["parked"]["2"]
    assert json.loads(capsys.readouterr().out) == {"from": "example", "unparked": {"2": record}}
    assert store.read() == changed(PARKED, DROP)


@posix
@pytest.mark.parametrize("arguments", [["--from", "example", "--unpark", "8"],
                                       ["--from", "empty", "--unpark-all"]], ids=["number", "row"])
def test_unpark_without_a_match_writes_no_state(tmp_path, capsys, arguments):
    store = store_of(tmp_path)
    before = store.path.read_bytes()
    assert unpark(store.path, *arguments) == 0
    assert json.loads(capsys.readouterr().out)["unparked"] == {}
    assert store.path.read_bytes() == before


@posix
def test_unpark_of_a_busy_queue_exits_1(tmp_path, capsys):
    store = store_of(tmp_path)
    with store.locked():
        assert unpark(store.path, "--from", "example", "--unpark-all") == 1
    assert json.loads(capsys.readouterr().out) == {"error": "AUTOMERGE_PASS_BUSY"}
    assert store.read() == FULL


@pytest.mark.parametrize("arguments", [
    ["--unpark", "2"], ["--from", "example"], ["--from", "other", "--unpark-all"],
    ["--from", "example", "--unpark", "2", "--unpark-all"], ["--from", "example", "--unpark"],
], ids=["no-from", "no-unpark", "unknown-row", "both", "no-number"])
def test_wrong_unpark_arguments_are_a_usage_error(tmp_path, arguments):
    with pytest.raises(SystemExit) as stop:
        unpark(tmp_path / "queue.json", *arguments)
    assert stop.value.code == 2
