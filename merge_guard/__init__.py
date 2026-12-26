"""merge-guard: a review gate and a single-pull-request merger for GitHub.

The package owns the engine and the command line. ``scripts/merge_guard.py``
stays a thin entry point because the composite action invokes that path, and
consumers pin the action by tag.
"""

from __future__ import annotations

from . import engine, policy

#: The source version. Release Please owns this value: its release pull request
#: changes it.
__version__ = "0.21.0"

__all__ = ["__version__", "engine", "policy"]
