"""What the commits of a clone prove about a pull request.

These functions read a clone and answer. They read no forge, write nothing and move no
ref. ``docs/git-proof.md`` says what each answer means.

No command uses the two proofs yet.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .policy import valid_sha

GIT_TIMEOUT_SECONDS = 60
#: A replace ref or a graft is local to a clone, and it could forge the history.
_REAL_HISTORY = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull}


def git(repository: Path, *args: str, **settings: str) -> tuple[int, bytes]:
    """Run git. A GIT_* variable of the caller could name another repository."""
    inherited = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(["git", "-C", str(repository), *args], capture_output=True,
                          timeout=GIT_TIMEOUT_SECONDS, check=False,
                          env={**inherited, **settings})
    return done.returncode, done.stdout


def _contains(clone: Path, newer: str, older: str) -> bool:
    return git(clone, "merge-base", "--is-ancestor", older, newer, **_REAL_HISTORY)[0] == 0


def _changes(clone: Path, base: str, head: str) -> bytes:
    """Each changed path with its modes and blobs on both sides, or nothing.

    A rename is two entries, so both names count. The bytes stay bytes: two paths that
    are no valid text must not become the same text. Git quotes a line end in a path.
    """
    status, output = git(clone, "diff-tree", "-r", "--raw", "--no-abbrev",
                         "--ignore-submodules=none", base, head, **_REAL_HISTORY)
    return output if status == 0 else b""


def is_clean_refresh(clone: Path, *, reviewed_base: str, reviewed_head: str,
                     base: str, head: str) -> bool:
    """Whether ``head`` only merges the base branch into the reviewed commit.

    False also when git cannot tell. A wrong False costs one more review, and a wrong True
    merges a change that nobody read.
    """
    if not all(map(valid_sha, (reviewed_base, reviewed_head, base, head))):
        return False
    try:
        return (_only_merges_base(clone, reviewed_head, base, head)
                and _contains(clone, base, reviewed_base)
                and _contains(clone, reviewed_head, reviewed_base)
                and (reviewed := _changes(clone, reviewed_base, reviewed_head)) != b""
                and _changes(clone, base, head) == reviewed)
    except (OSError, subprocess.TimeoutExpired):
        return False


def _only_merges_base(clone: Path, reviewed_head: str, base: str, head: str) -> bool:
    """Each added commit merges a commit of the base branch into the line of the review."""
    if not _contains(clone, head, base):
        return False
    status, output = git(clone, "rev-list", "--parents", head, f"^{reviewed_head}", f"^{base}",
                         **_REAL_HISTORY)
    rows = [line.split() for line in output.decode("ascii", "replace").splitlines()]
    if status != 0 or not rows or any(len(row) != 3 for row in rows):
        return False
    # A first parent leads to another of these merges and in the end to the reviewed head.
    line_of_the_review = {reviewed_head, *(row[0] for row in rows)}
    if any(first not in line_of_the_review for _, first, _ in rows):
        return False
    # A merged commit that the base branch does not contain is printed here.
    status, output = git(clone, "rev-list", "--max-count=1", *(second for *_, second in rows),
                         f"^{base}", **_REAL_HISTORY)
    return status == 0 and output == b""


def run_base_proof(clone: Path, *, recorded_base: str, run_base: str, main_tip: str) -> str:
    """Whether a CI run used a base between the recorded base and the tip.

    ``proven``, ``refused``, or ``unknown`` when the clone cannot prove it: it does not have
    the tip, or it is shallow.
    """
    if not (valid_sha(recorded_base) and valid_sha(main_tip)):
        return "unknown"
    try:
        if (git(clone, "rev-parse", "--is-shallow-repository") != (0, b"false\n")
                or git(clone, "cat-file", "-e", f"{main_tip}^{{commit}}", **_REAL_HISTORY)[0]):
            return "unknown"
        within = (valid_sha(run_base) and _contains(clone, run_base, recorded_base)
                  and _contains(clone, main_tip, run_base))
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return "proven" if within else "refused"
