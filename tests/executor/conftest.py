"""Shared setup and isolation for the executor tests.

The executor modules take what a host supplies from module-level seams. This file
puts the support modules on the import path, gives the two forge logins the
synthetic values that the tests expect, and adds the isolation that the tests
inherit: a deterministic git environment, private automerge state and a tripwire
for a real forge client.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))

from gitfixtures import DETERMINISTIC_GIT_ENV
from merge_open_prs_fixtures import _private_automerge_state  # noqa: F401

from merge_guard.executor import merge_open_prs

# Set at import, before pytest collects a test module: one test module reads the
# executor's own login in a parametrize, so a fixture would run too late. These
# are the names that the tests use for the executor's account and the operator's.
# They are never restored, so a test outside this directory that runs in the same
# session sees them: one that needs them unset reads them in a fresh interpreter,
# as tests/test_executor_boundary.py does.
merge_open_prs.FORGEJO_LOGIN = "gate-bot"
merge_open_prs.FORGEJO_OPERATOR_LOGIN = "acme"

# Programs that reach a forge or the network. No test here starts one for real: a
# test that needs an answer from a forge patches the seam that asks for it.
NETWORK_PROGRAMS = frozenset({"curl", "wget", "ssh"})


@pytest.fixture(autouse=True)
def _contain_deterministic_git_env() -> Iterator[None]:
    """A fixture that pins git for its own repository leaves this process as it was.

    `gitfixtures.git_config_deterministic` exports the pinned settings into
    `os.environ`, because the executor's own git calls take no environment.
    """
    saved = {key: os.environ.get(key) for key in DETERMINISTIC_GIT_ENV}
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture(autouse=True)
def _forge_subprocess_tripwire(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail a test that starts the forge client or a network client for real.

    `subprocess.run` and its relatives start their child through `Popen`, so
    guarding `Popen` covers them all. A test that patches either replaces the guard.
    The guard ends the test with `pytest.fail`, which an `except Exception` in the
    code under test cannot swallow.
    """
    forbidden = {Path(merge_open_prs.TEA_PATH).name} | NETWORK_PROGRAMS

    class GuardedPopen(subprocess.Popen):
        def __init__(self, args, *rest, **kwargs):
            argv = [args] if isinstance(args, str | bytes | os.PathLike) else list(args)
            program = Path(os.fsdecode(argv[0])).name if argv else ""
            if program in forbidden:
                pytest.fail(f"tripwire: a test started the real program {program!r}: {argv}", pytrace=False)
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", GuardedPopen)
