"""Deploy intent finishes one review and yields the gate without parking its PR."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from merge_open_prs_fixtures import (
    LOCK_FREE,
    LOCK_HELD,
    LOCK_UNAVAILABLE,
    FakeDeployGuard,
    FakeGateApplication,
    _core_repo,
    _queue_inspect,
    _queue_store,
    merge_open_prs,
)


@pytest.fixture(autouse=True)
def _a_change_in_every_head(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host's diff seam, set so that no head is already in its base.

    A pass parks a PR whose head adds nothing before any review, and the diff is
    the host's to supply. Every head here has a file to land.
    """
    monkeypatch.setattr(merge_open_prs, "_diff_paths",
                        lambda *_arguments, **_keywords: {"change.txt"})


@pytest.fixture
def guard(monkeypatch: pytest.MonkeyPatch) -> FakeDeployGuard:
    """The host's deploy guard: no deploy in flight and a free lock until a test says so."""
    fake = FakeDeployGuard()
    monkeypatch.setattr(merge_open_prs, "deploy_guard", fake)
    return fake


def test_waiting_deploy_yields_at_start_without_a_candidate_action(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    gate = FakeGateApplication({"core-repo": [1, 2]})
    store = _queue_store(tmp_path)
    guard.lock = LOCK_HELD
    summary = merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=store,
        executor_run_prefix="systemd:merge-guard-automerge:test",
    )[0]
    assert summary["ok"] is True
    assert summary["hold"]["reason"] == "DEPLOY_WAITING"
    assert summary["executor_run"] == "systemd:merge-guard-automerge:test"
    assert not any(call[0] in {"inspect", "review", "merge", "refresh"} for call in gate.calls)
    assert store.read()["repositories"]["core-repo"]["parked"] == {}
    assert gate.statuses[-1][1] == {1: "queue=held reason=deploy_in_progress owner=operator pos=-",
                                     2: "queue=held reason=deploy_in_progress owner=operator pos=-"}


@pytest.mark.parametrize("ahead", [False, True])
def test_review_publication_finishes_before_yield_and_no_second_action_starts(
    tmp_path: Path, guard: FakeDeployGuard, ahead: bool,
) -> None:
    target = 2 if ahead else 1
    gate = FakeGateApplication({"core-repo": [1, 2]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(
            ci="pending" if ahead else "green", review="missing", conclusion=None,
        ),
        ("inspect", "core-repo", 2): _queue_inspect(review="missing"),
    })
    store = _queue_store(tmp_path)
    published: list[int] = []

    def review(repository: str, pr: int, head: str, base: str,
               executor_run: str, retry_of: str | None = None) -> dict:
        gate.calls.append(("review", repository, pr, head, base, executor_run, retry_of))
        guard.lock = LOCK_HELD
        published.append(pr)  # The gate's .review returns only after publication.
        return {"ok": True, "dispatched": True, "verdict": "APPROVED"}

    gate.review = review
    summary = merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=store,
        max_reviews=3, max_reviews_per_repo=1,
    )[0]
    assert published == [target]
    assert summary["hold"]["reason"] == "DEPLOY_WAITING"
    assert not any(call[0] in {"merge", "refresh"} for call in gate.calls)
    row = store.read()["repositories"]["core-repo"]
    assert row["active"]["pr"] == 1
    assert row["parked"] == {}
    # A held write after unwind proves _publish_hold reacquired the real
    # executor lock instead of recursively locking the active pass.
    assert gate.statuses[-1][1][target] == "queue=held reason=deploy_in_progress owner=operator pos=-"


def test_deploy_intent_after_one_refresh_blocks_the_next_repository(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    repositories = [merge_open_prs.Repository(
        name, tmp_path / name, "forgejo", f"acme/{name}")
        for name in ("core-repo", "docs-repo")]
    gate = FakeGateApplication({"core-repo": [1], "docs-repo": [2]}, responses={
        ("inspect", name, pr): _queue_inspect(ci="pending", blocking_reason="CI_BASE_STALE")
        for name, pr in (("core-repo", 1), ("docs-repo", 2))
    })
    store = _queue_store(tmp_path)
    original_refresh = gate.refresh

    def refresh(repository: str, pr: int, head: str, base: str) -> dict:
        result = original_refresh(repository, pr, head, base)
        guard.lock = LOCK_HELD
        return result

    gate.refresh = refresh
    summaries = merge_open_prs.run_automerge_pass(repositories, gate, queue_store=store)
    assert guard.lock == LOCK_HELD, "the first refresh must announce a deploy intent"
    assert [call[1:3] for call in gate.calls if call[0] == "refresh"] == [("core-repo", 1)]
    assert ("inspect", "docs-repo", 2) not in gate.calls
    assert all(summary["hold"]["reason"] == "DEPLOY_WAITING" for summary in summaries)
    assert all(row["parked"] == {} for row in store.read()["repositories"].values())


def test_new_deploy_intent_during_preparation_prevents_every_hold_release(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    repositories = [merge_open_prs.Repository(
        name, tmp_path / name, "forgejo", f"acme/{name}")
        for name in ("core-repo", "docs-repo")]
    gate = FakeGateApplication(
        {"core-repo": [1], "docs-repo": [2]},
        head_refs={"core-repo": {1: "task/x"}, "docs-repo": {2: "renovate/x"}},
        labels={"core-repo": {1: []}, "docs-repo": {2: ["renovate", "premerge"]}},
    )
    store = _queue_store(tmp_path)
    merge_open_prs._publish_hold(repositories, {"reason": "DEPLOY_IN_PROGRESS"},
                                 gate, queue_store=store)
    gate.statuses.clear()
    original_inspect = gate.inspect

    def inspect(repository: str, pr: int) -> dict:
        result = original_inspect(repository, pr)
        if repository == "docs-repo":
            guard.lock = LOCK_HELD
        return result

    gate.inspect = inspect
    summaries = merge_open_prs.run_automerge_pass(repositories, gate, queue_store=store)
    assert guard.lock == LOCK_HELD, "the final repository's preparation must encounter a deploy intent"
    assert all(summary["hold"]["reason"] == "DEPLOY_WAITING" for summary in summaries)
    assert gate.statuses == [], "no prior hold may be released after deployment announces intent"
    assert not any(call[0] in {"review", "merge", "refresh"} for call in gate.calls)
    assert all(row["held"] == "-" for row in store.read()["repositories"].values())


@pytest.mark.parametrize("action", ["merge", "refresh", "train_build", "train_member_merge", "train_close"])
def test_each_gate_mutation_rechecks_deploy_intent(action: str) -> None:
    calls: list[str] = []

    class Application:
        def __getattr__(self, name: str):
            return lambda *args: calls.append(name)

    budget = merge_open_prs._ReviewBudget(Application(), None)

    def yield_pass() -> None:
        raise merge_open_prs._DeployYield("DEPLOY_WAITING", "held", [])

    budget.checkpoint = yield_pass
    with pytest.raises(merge_open_prs._DeployYield):
        getattr(budget, action)("core-repo", 1)
    assert calls == []


def test_unusable_deploy_probe_refuses_the_pass_without_parking(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    guard.lock = LOCK_UNAVAILABLE
    gate = FakeGateApplication({"core-repo": [1]})
    store = _queue_store(tmp_path)
    summary = merge_open_prs.run_automerge_pass([_core_repo(tmp_path)], gate, queue_store=store)[0]
    assert summary["ok"] is False
    assert summary["hold"]["reason"] == "DEPLOY_LOCK_UNAVAILABLE"
    assert summary["error"] == "DEPLOY_LOCK_UNAVAILABLE"
    assert gate.calls == []
    assert store.read()["repositories"] == {}


def test_deploy_intent_during_review_status_prevents_dispatch(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    gate = FakeGateApplication({"core-repo": [1]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(review="missing"),
    })
    store = _queue_store(tmp_path)
    original_status = gate.queue_status

    def publish_status(repository, descriptions, published):
        if any("reason=reviewing" in value[0] for value in descriptions.values()):
            guard.lock = LOCK_HELD
        return original_status(repository, descriptions, published)

    gate.queue_status = publish_status
    summary = merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=store, max_reviews=1,
    )[0]
    assert guard.lock == LOCK_HELD, "the status callback must exercise the deployment arrival"
    assert not any(call[0] == "review" for call in gate.calls)
    assert summary["hold"]["reason"] == "DEPLOY_WAITING"
    assert store.read()["repositories"]["core-repo"]["parked"] == {}


def test_deploy_intent_during_review_ahead_yields_at_the_next_repository(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    """Review ahead only inspects between reviews, and an inspection is no
    gate mutation, so the boundary between its repositories must probe."""
    repositories = [_core_repo(tmp_path), merge_open_prs.Repository(
        "docs-repo", tmp_path / "docs-repo", "forgejo", "acme/docs-repo")]
    waiting = _queue_inspect(ci="pending", conclusion=None, blocking_reason="CI_RUN_IN_PROGRESS")
    gate = FakeGateApplication({"core-repo": [1, 2], "docs-repo": [5, 6]}, responses={
        ("inspect", name, pr): waiting
        for name, pr in (("core-repo", 1), ("core-repo", 2), ("docs-repo", 5))
    } | {("inspect", "docs-repo", 6): _queue_inspect(review="missing")})
    store = _queue_store(tmp_path)
    original_inspect = gate.inspect

    def inspect(repository: str, pr: int) -> dict:
        if (repository, pr) == ("core-repo", 2):  # Reached only by review ahead.
            guard.lock = LOCK_HELD
        return original_inspect(repository, pr)

    gate.inspect = inspect
    summaries = merge_open_prs.run_automerge_pass(
        repositories, gate, queue_store=store, max_reviews=2, max_reviews_per_repo=1)
    assert guard.lock == LOCK_HELD, "review ahead must reach the second core-repo PR"
    assert ("inspect", "docs-repo", 6) not in gate.calls
    assert not any(call[0] == "review" for call in gate.calls)
    assert all(summary["hold"]["reason"] == "DEPLOY_WAITING" for summary in summaries)
    assert all(row["parked"] == {} for row in store.read()["repositories"].values())


def test_a_mid_pass_deploy_yield_stamps_the_end_of_its_work(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    """The next pass measures executor downtime from `last_pass`; the work
    done before a yield is not downtime and must not be re-based as one."""
    gate = FakeGateApplication({"core-repo": [1]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(review="missing"),
    })
    store = _queue_store(tmp_path)
    stamps: list[float] = []

    def review(repository: str, pr: int, head: str, base: str,
               executor_run: str, retry_of: str | None = None) -> dict:
        gate.calls.append(("review", repository, pr, head, base, executor_run, retry_of))
        entry = store.read()["last_pass"]
        deadline = time.monotonic() + 5
        while time.time() <= entry and time.monotonic() < deadline:
            time.sleep(0.001)
        stamps.extend([entry, time.time()])
        guard.lock = LOCK_HELD
        return {"ok": True, "dispatched": True, "verdict": "APPROVED"}

    gate.review = review
    summary = merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=store)[0]
    assert summary["hold"]["reason"] == "DEPLOY_WAITING"
    entry, reviewed = stamps
    assert entry < reviewed, "the host clock must advance past the entry stamp"
    assert store.read()["last_pass"] >= reviewed


def test_a_yield_before_any_work_keeps_the_gap_for_the_next_pass(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    """A pass that yields at its first probe did no work, so the downtime
    before it is still owed a re-base by the next pass that runs."""
    store = _queue_store(tmp_path)
    gap_start = time.time() - 12 * 3600
    with store.locked() as state:
        state["repositories"]["core-repo"] = {
            "active": {"pr": 1, "head": "a" * 40, "base": "b" * 40, "run": [11, 1],
                       "wait_since": gap_start - 30, "started": True},
            "parked": {}}
        state["last_pass"] = gap_start
        store.save(state)
    gate = FakeGateApplication({"core-repo": [1]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(
            ci="pending", conclusion=None, blocking_reason="CI_RUN_IN_PROGRESS")})
    guard.lock = LOCK_HELD
    held = merge_open_prs.run_automerge_pass([_core_repo(tmp_path)], gate, queue_store=store)[0]
    guard.lock = LOCK_FREE  # The deploy has left.
    assert held["hold"]["reason"] == "DEPLOY_WAITING"
    assert store.read()["last_pass"] == gap_start

    summary = merge_open_prs.run_automerge_pass([_core_repo(tmp_path)], gate, queue_store=store)[0]

    assert summary["results"] == [{"pr": 1, "outcome": "retained", "reason": "CI_RUN_IN_PROGRESS"}]
    assert summary["head_wait_s"] == pytest.approx(30, abs=2)


def test_a_held_outer_lock_does_not_yield_once_its_deploy_has_applied_source(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    """The holder released the executor lock after source apply; its remaining
    steps leave the executor's code alone, so the pass goes on."""
    guard.applied = True
    guard.lock = LOCK_HELD
    gate = FakeGateApplication({"core-repo": [1]})
    summary = merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=_queue_store(tmp_path))[0]
    assert "hold" not in summary
    assert any(call[0] == "inspect" for call in gate.calls)


def test_an_unusable_probe_refuses_even_with_an_applied_marker(
    tmp_path: Path, guard: FakeDeployGuard,
) -> None:
    guard.applied = True
    guard.lock = LOCK_UNAVAILABLE
    gate = FakeGateApplication({"core-repo": [1]})
    summary = merge_open_prs.run_automerge_pass(
        [_core_repo(tmp_path)], gate, queue_store=_queue_store(tmp_path))[0]
    assert summary["hold"]["reason"] == "DEPLOY_LOCK_UNAVAILABLE"
    assert gate.calls == []
