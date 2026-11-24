"""The automerge executor lock as a stand-alone owner."""

from __future__ import annotations

import os

import pytest

from merge_guard.executor import automerge_queue
from merge_guard.executor.automerge_queue import QueueStateError, executor_lock


@pytest.fixture
def lock_path(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    state_dir.chmod(0o700)
    return state_dir / "automerge.lock"


class _Clock:
    """A clock the injected sleep advances, so no test waits for real time."""

    def __init__(self, on_sleep=None):
        self.now = 0.0
        self.sleeps: list[float] = []
        self._on_sleep = on_sleep

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        if self._on_sleep is not None:
            self._on_sleep(len(self.sleeps))


def test_busy_lock_without_wait_raises_at_once(lock_path):
    clock = _Clock()
    with executor_lock(lock_path):  # noqa: SIM117
        with pytest.raises(QueueStateError, match="AUTOMERGE_PASS_BUSY"):
            with executor_lock(lock_path, clock=clock, sleep=clock.sleep):
                pass
    assert clock.sleeps == []


def test_wait_acquires_once_the_holder_releases_within_the_deadline(lock_path):
    holder = executor_lock(lock_path)
    holder.__enter__()
    waiting_notices = []

    def release_on_second_sleep(count):
        if count == 2:
            holder.__exit__(None, None, None)

    clock = _Clock(release_on_second_sleep)
    with executor_lock(
        lock_path, wait_seconds=10, poll_seconds=1, clock=clock, sleep=clock.sleep,
        on_wait=lambda: waiting_notices.append(clock.now),
    ):
        pass
    assert clock.sleeps == [1, 1]
    assert waiting_notices == [0.0]


def test_wait_past_the_deadline_raises_busy_without_overshooting(lock_path):
    clock = _Clock()
    with executor_lock(lock_path):  # noqa: SIM117
        with pytest.raises(QueueStateError, match="AUTOMERGE_PASS_BUSY"):
            with executor_lock(
                lock_path, wait_seconds=2.5, poll_seconds=1, clock=clock, sleep=clock.sleep,
            ):
                pass
    assert clock.sleeps == [1, 1, 0.5]


def test_lock_is_released_when_the_body_raises(lock_path):
    with pytest.raises(RuntimeError):  # noqa: SIM117
        with executor_lock(lock_path):
            raise RuntimeError("boom")
    with executor_lock(lock_path):
        pass


def test_descriptor_is_not_inheritable_by_children(lock_path, monkeypatch):
    opened: list[int] = []
    real_open = os.open

    def spy(*args, **kwargs):
        fd = real_open(*args, **kwargs)
        opened.append(fd)
        return fd

    monkeypatch.setattr(automerge_queue.os, "open", spy)
    with executor_lock(lock_path):
        assert len(opened) == 1
        assert os.get_inheritable(opened[0]) is False


def test_missing_directory_is_unavailable(tmp_path):
    with pytest.raises(QueueStateError, match="AUTOMERGE_STATE_DIRECTORY_UNAVAILABLE"):  # noqa: SIM117
        with executor_lock(tmp_path / "absent" / "automerge.lock"):
            pass


def test_group_readable_directory_is_unsafe(lock_path):
    lock_path.parent.chmod(0o750)
    with pytest.raises(QueueStateError, match="AUTOMERGE_STATE_DIRECTORY_UNSAFE"):  # noqa: SIM117
        with executor_lock(lock_path):
            pass


def test_symlinked_lock_file_is_unavailable(lock_path):
    target = lock_path.parent / "elsewhere"
    target.write_text("")
    lock_path.symlink_to(target)
    with pytest.raises(QueueStateError, match="AUTOMERGE_LOCK_UNAVAILABLE"):  # noqa: SIM117
        with executor_lock(lock_path):
            pass


def test_hard_linked_lock_file_is_unsafe(lock_path):
    lock_path.write_text("")
    lock_path.chmod(0o600)
    os.link(lock_path, lock_path.parent / "second-name")
    with pytest.raises(QueueStateError, match="AUTOMERGE_STATE_FILE_UNSAFE"):  # noqa: SIM117
        with executor_lock(lock_path):
            pass
