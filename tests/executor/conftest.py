"""Shared setup and isolation for the executor tests.

The executor modules take what a host supplies from module-level seams. This file
puts the support modules on the import path, configures the synthetic executor
policy that the tests expect, as a host would, and adds the isolation that the
tests inherit: a deterministic git environment, private automerge state and a
tripwire for a real forge client.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent / "support"))

from gitfixtures import DETERMINISTIC_GIT_ENV
from merge_open_prs_fixtures import _private_automerge_state  # noqa: F401

from merge_guard.executor import merge_open_prs
from merge_guard.executor import policy as executor_policy

# The synthetic executor policy: the default document of every catalog read under
# test. It names the repositories, the login and the label actors that the tests
# expect.
EXECUTOR_POLICY = Path(__file__).resolve().parent / "fixtures" / "executor-policy.toml"


def _yaml_or_toml_document(path: Path) -> object:
    """The document at *path*: YAML for a `.yaml` or `.yml` file, else the product's TOML.

    Two tests feed the catalog YAML text: one writes a YAML catalog, and one raises
    the YAML loader's error. PyYAML is a development dependency only, so the
    product's loader reads no YAML and the harness adds it.
    """
    if path.suffix in {".yaml", ".yml"}:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    return executor_policy.toml_document(path)


# Set at import, before pytest collects a test module: one test module reads the
# executor's own login in a parametrize, so a fixture would run too late. The
# catalog, the login and the label actors come from the synthetic policy. None of
# this is restored, so a test outside this directory that runs in the same session
# sees it: one that needs the seams unset reads them in a fresh interpreter, as
# tests/test_executor_boundary.py does.
merge_open_prs.configure_policy(executor_policy.PolicyLoader(
    load_document=_yaml_or_toml_document,
    document_errors=(yaml.YAMLError, *executor_policy.TOML_ERRORS),
    path=EXECUTOR_POLICY,
))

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
    forbidden = {"tea"} | NETWORK_PROGRAMS

    class GuardedPopen(subprocess.Popen):
        def __init__(self, args, *rest, **kwargs):
            argv = [args] if isinstance(args, str | bytes | os.PathLike) else list(args)
            program = Path(os.fsdecode(argv[0])).name if argv else ""
            if program in forbidden:
                pytest.fail(f"tripwire: a test started the real program {program!r}: {argv}", pytrace=False)
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", GuardedPopen)
