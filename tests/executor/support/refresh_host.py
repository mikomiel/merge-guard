"""A host for the clean-refresh check, for tests that run it against real repositories.

`clean_refresh.CleanRefreshMixin` decides whether an approval that a reviewer gave for one head
and base still holds for a later, refreshed pair. The mixin is no object on its own. It runs each
git call through the `_runner` method of the object that it is mixed into, and it reads one thing
from the context that it is given: the directory `cwd`. A real host supplies both from its own
records. This module supplies the least that the check asks for, so that a test can build a real
repository and run the check on it without a real host:

- `RefreshHost` is the mixin with a runner. Unless a test gives its own, the runner is the
  product's default git client, `merge_open_prs.SubprocessGit`, so each call is real git.
- `CwdContext` is the context: a directory and nothing else. The check reads no branch and no
  repository record, so the double offers none.
- `run_command` is that default runner by itself. A test that fails one call and lets the rest
  through gives `RefreshHost` a runner of its own, and hands the other calls to `run_command`.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from merge_guard.executor.clean_refresh import CleanRefreshMixin
from merge_guard.executor.merge_open_prs import SubprocessGit

# The product's own git client, the object that `merge_open_prs.git_port` holds until a host sets
# another. This module keeps an instance of its own, so a test that replaces that seam cannot
# change what these tests run. It starts the program that the argument list names, in the
# directory that it is given, and returns the finished process whatever its return code.
run_command = SubprocessGit().run


@dataclass(frozen=True)
class CwdContext:
    """The context of the check: the directory of the checkout, and nothing else."""

    cwd: Path


class RefreshHost(CleanRefreshMixin):
    """The check with the one thing that it asks of its host: a `_runner`.

    *runner* answers every git call of the check, as `runner(argv, cwd)`. A test that gives none
    runs real git through the product's own client.
    """

    def __init__(self, runner: Callable[..., subprocess.CompletedProcess[str]] = run_command) -> None:
        self._runner = runner
