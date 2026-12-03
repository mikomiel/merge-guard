"""The optional deploy guard: unset, nothing pauses the executor; set, its answers do.

A host that deploys the executor's own code sets `merge_open_prs.deploy_guard` to an
object that answers `ports.DeployGuard`. These tests drive the executor through a
`FakeDeployGuard` and read what the command and the pass do with each answer.
"""

from __future__ import annotations

import contextlib
import json

import pytest
from merge_open_prs_fixtures import (
    LOCK_HELD,
    LOCK_UNAVAILABLE,
    FakeDeployGuard,
    FakeGateApplication,
    _core_repo,
    _queue_store,
    merge_open_prs,
)

from merge_guard.executor import ports

GATE_CALLS = {"inspect", "review", "merge", "refresh"}


@pytest.fixture(autouse=True)
def _a_change_in_every_head(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host's diff seam, set so that no head is already in its base.

    A pass parks a PR whose head adds nothing before any review, and the diff is
    the host's to supply. Every head here has a file to land.
    """
    monkeypatch.setattr(merge_open_prs, "_diff_paths",
                        lambda *_arguments, **_keywords: {"change.txt"})


def _command(monkeypatch, tmp_path, capsys, gate):
    """The summaries of `--automerge` over core-repo and docs-repo, which read *gate*."""
    repositories = {name: merge_open_prs.Repository(
        name, tmp_path / name, "forgejo", f"acme/{name}")
        for name in ("core-repo", "docs-repo")}
    monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: repositories)
    monkeypatch.setattr(merge_open_prs, "operations_factory", lambda: gate)
    assert merge_open_prs.main(["--automerge", "--json"]) == 0
    return json.loads(capsys.readouterr().out)["repositories"]


def _pass(monkeypatch, tmp_path, gate, guard):
    """The summary of one pass over core-repo with *guard* set."""
    monkeypatch.setattr(merge_open_prs, "deploy_guard", guard)
    return merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=_queue_store(tmp_path))[0]


def test_with_no_deploy_guard_a_pass_proceeds(tmp_path):
    assert merge_open_prs.deploy_guard is None
    gate = FakeGateApplication({"core-repo": [1]})

    summary = merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=_queue_store(tmp_path))[0]

    assert "hold" not in summary
    assert summary["results"] == [{"pr": 1, "outcome": "merged"}]
    assert [call[:3] for call in gate.calls if call[0] == "merge"] == [("merge", "core-repo", 1)]


def test_with_no_deploy_guard_the_command_merges(monkeypatch, tmp_path, capsys):
    gate = FakeGateApplication({"core-repo": [1], "docs-repo": [2]})

    summaries = _command(monkeypatch, tmp_path, capsys, gate)

    assert [(summary["repository"], summary["results"]) for summary in summaries] == [
        ("core-repo", [{"pr": 1, "outcome": "merged"}]),
        ("docs-repo", [{"pr": 2, "outcome": "merged"}])]
    assert [call[:3] for call in gate.calls if call[0] == "merge"] == [
        ("merge", "core-repo", 1), ("merge", "docs-repo", 2)]


def test_a_deploy_in_progress_makes_the_command_skip_every_repository(
        monkeypatch, tmp_path, capsys):
    fields = {"reason": "DEPLOY_IN_PROGRESS", "deploy": {"plan_id": "0123abcd"}}
    guard = FakeDeployGuard(fields=fields)
    monkeypatch.setattr(merge_open_prs, "deploy_guard", guard)
    gate = FakeGateApplication({"core-repo": [1], "docs-repo": [2]})

    summaries = _command(monkeypatch, tmp_path, capsys, gate)

    assert summaries == [{"repository": name, "skipped": True, **fields}
                         for name in ("core-repo", "docs-repo")]
    assert not any(call[0] in GATE_CALLS for call in gate.calls)
    assert guard.asked == ["in_progress"]


def test_a_held_lock_yields_the_pass_while_the_deploy_has_not_applied_source(
        monkeypatch, tmp_path):
    guard = FakeDeployGuard(applied=False, lock=LOCK_HELD)
    gate = FakeGateApplication({"core-repo": [1]})

    summary = _pass(monkeypatch, tmp_path, gate, guard)

    assert summary["ok"] is True and summary["skipped"] is True
    assert summary["hold"] == {"reason": "DEPLOY_WAITING", "detail": LOCK_HELD[1]}
    assert not any(call[0] in GATE_CALLS for call in gate.calls)
    assert guard.asked == ["in_progress", "probe_lock", "source_applied"]


def test_a_held_lock_does_not_yield_the_pass_once_the_deploy_has_applied_source(
        monkeypatch, tmp_path):
    guard = FakeDeployGuard(applied=True, lock=LOCK_HELD)
    gate = FakeGateApplication({"core-repo": [1]})

    summary = _pass(monkeypatch, tmp_path, gate, guard)

    assert "hold" not in summary
    assert summary["results"] == [{"pr": 1, "outcome": "merged"}]
    assert "source_applied" in guard.asked


def test_an_unavailable_lock_refuses_the_pass(monkeypatch, tmp_path):
    guard = FakeDeployGuard(applied=True, lock=LOCK_UNAVAILABLE)
    gate = FakeGateApplication({"core-repo": [1]})

    summary = _pass(monkeypatch, tmp_path, gate, guard)

    assert summary["ok"] is False
    assert summary["hold"] == {"reason": "DEPLOY_LOCK_UNAVAILABLE", "detail": LOCK_UNAVAILABLE[1]}
    assert summary["error"] == "DEPLOY_LOCK_UNAVAILABLE"
    assert gate.calls == []
    assert "source_applied" not in guard.asked, "an unreadable lock is never excused"


def test_a_guard_that_raises_stops_the_pass_before_any_gate_call(monkeypatch, tmp_path):
    class Broken(FakeDeployGuard):
        def probe_lock(self):
            raise OSError("the outer deploy lock cannot be read")

    monkeypatch.setattr(merge_open_prs, "deploy_guard", Broken())
    gate = FakeGateApplication({"core-repo": [1]})

    with pytest.raises(OSError, match="cannot be read"):
        merge_open_prs.run_automerge_pass(
            [_core_repo(tmp_path)], gate, queue_store=_queue_store(tmp_path))

    assert gate.calls == []


def test_a_guard_that_raises_between_inspections_lets_no_write_through(monkeypatch, tmp_path):
    """The error leaves the pass, or the pass reports it as the `CANDIDATE_ERROR` result."""
    gate = FakeGateApplication({"core-repo": [1]})

    class Broken(FakeDeployGuard):
        def probe_lock(self):
            if any(call[0] == "inspect" for call in gate.calls):
                raise OSError("the outer deploy lock cannot be read")
            return super().probe_lock()

    monkeypatch.setattr(merge_open_prs, "deploy_guard", Broken())

    with contextlib.suppress(OSError):
        merge_open_prs.run_automerge_pass(
            [_core_repo(tmp_path)], gate, queue_store=_queue_store(tmp_path))

    assert any(call[0] == "inspect" for call in gate.calls), "the guard must fail mid-pass"
    assert not any(call[0] in {"review", "merge", "refresh"} for call in gate.calls)


def test_a_guard_answers_the_deploy_guard_protocol_by_its_three_names():
    class WithoutLock:
        def in_progress(self):
            return None

        def source_applied(self):
            return False

    assert isinstance(FakeDeployGuard(), ports.DeployGuard)
    assert not isinstance(WithoutLock(), ports.DeployGuard)
