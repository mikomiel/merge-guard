"""Names that the merge executor modules share, and the types they ask of a host.

This module holds data and pure functions only. It imports the standard
library alone, does no I/O and imports no other executor module, so any
executor module can import it without a cycle.

A *host* is the object that the executor mixins are mixed into. It supplies the
git runner, the forge reads and the checkout context. `PullRequest` and
`WorktreeContext` state what the executor reads from the host's records, so a
host record needs no product base class. A host may also raise its own refusal
class: `refusal_code` reads the code of any refusal, and `GateError` is the
class that the executor itself raises.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import NoReturn, Protocol, runtime_checkable

# -- git and commit ids ---------------------------------------------------------

# The git program that every executor git call runs. The path is absolute so that
# the program does not depend on the PATH of whoever started the executor: a PATH
# lookup can run a different git for a different caller.
GIT_PATH = "/usr/bin/git"
# A commit id: 40 to 64 hex digits (SHA-1 or SHA-256), in either case. `\Z`, not
# `$`, so that a trailing newline does not match.
SHA_RE = re.compile(r"[0-9a-fA-F]{40,64}\Z")
# The branch that the executor merges into.
MAIN_BRANCH = "main"
# The number of records that one forge list request asks for.
PAGE_SIZE = 50

# -- the batched merge train ----------------------------------------------------

# The names of the three train operations: build the train pull request, merge
# one member under the train's evidence, and close the train.
TRAIN_BUILD = "train-build"
TRAIN_MEMBER_MERGE = "train-member-merge"
TRAIN_CLOSE = "train-close"
# The two evidence contracts that a repository can select for a train.
# `train-v1` proves every prefix with its own CI run. `train-v2` runs the full
# candidate once and isolates the prefixes only after a terminal red result.
TRAIN_V1_POLICY = "train-v1"
TRAIN_V2_POLICY = "train-v2"

# -- labels and queue status ----------------------------------------------------

# An author holds a pull request out of the queue with this label.
HOLD_LABEL = "gate/hold"
# Queue priority labels. A pull request with no queue label is normal. One with
# several takes the lowest priority among them.
QUEUE_HIGH_LABEL = "queue/high"
QUEUE_NORMAL_LABEL = "queue/normal"
QUEUE_LOW_LABEL = "queue/low"
# The label of a train pull request. The executor closes a train pull request and
# never merges it.
TRAIN_LABEL = "gate/merge-train"
# The queue is deep when more non-Renovate pull requests than this are open. A
# deep queue defers the `queue/low` pull requests.
QUEUE_BACKPRESSURE_THRESHOLD = 15
# Two descriptions of the queue's commit status on a pull request head.
# QUEUE_DONE is the last description of a pull request that left the queue, merged
# or closed. QUEUE_HELD marks a queued pull request while a deploy holds the pass.
QUEUE_DONE = "queue=done reason=- owner=- pos=-"
QUEUE_HELD = "queue=held reason=deploy_in_progress owner=operator pos=-"

# -- pull request claims --------------------------------------------------------

# Why a pull request description gives no usable claim: it carries none, a
# malformed one, one for an older head, or one that is too large.
CLAIM_ERROR_CODES = frozenset({
    "PR_CLAIM_MISSING", "PR_CLAIM_MALFORMED", "PR_CLAIM_OUTDATED_HEAD", "PR_CLAIM_OVERSIZED",
})


def claim_validation_succeeded(evidence: dict[str, object]) -> bool:
    """Require explicit current validation, rather than an older partial record.

    The record must say that ``ok`` is true, carry a ``claim_error`` key whose
    value is None, and carry a ``claim_sha`` that is a lowercase SHA-256 digest.
    """
    claim_sha = evidence.get("claim_sha")
    return (
        evidence.get("ok") is True
        and "claim_error" in evidence
        and evidence["claim_error"] is None
        and isinstance(claim_sha, str)
        and re.fullmatch(r"[0-9a-f]{64}", claim_sha) is not None
    )


def recorded_base(native_pull: dict[str, object]) -> str | None:
    """The fork point of a pull request's head from the base branch, or None.

    This is the forge's ``merge_base`` for the pull request, in lower case. It is
    not the base that the CI run of the head judged. A missing value, or a value
    that is not a commit id, gives None.
    """
    raw = native_pull.get("merge_base")
    if isinstance(raw, str) and SHA_RE.fullmatch(raw.lower()):
        return raw.lower()
    return None


# -- refusals -------------------------------------------------------------------


class GateError(Exception):
    """A refusal that carries a stable code.

    ``code`` is the identifier that a caller branches on. ``context`` holds
    bounded, additive diagnostic keys. The message is the code. To read the code
    of a refusal that may come from a host's own class, use `refusal_code`.
    """

    def __init__(self, code: str, context: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.context: dict[str, object] = dict(context or {})


def refusal_code(exc: BaseException) -> str | None:
    """The code of a refusal, or None when *exc* carries no string ``code``.

    Duck-typed on purpose. A host may raise its own refusal class, and an
    ``isinstance`` check against `GateError` would not recognise it.
    """
    code = getattr(exc, "code", None)
    return code if isinstance(code, str) else None


def refusal_context(exc: BaseException) -> dict[str, object]:
    """The diagnostic context of a refusal, as a new dict.

    Duck-typed like `refusal_code`. An exception that is no refusal, or a
    refusal whose ``context`` is not a dict, gives an empty dict.
    """
    context = getattr(exc, "context", None)
    if refusal_code(exc) is None or not isinstance(context, dict):
        return {}
    return dict(context)


def fail(code: str) -> NoReturn:
    """Raise the refusal *code*, with no context."""
    raise GateError(code)


def fail_with(code: str, **context: object) -> NoReturn:
    """Raise the refusal *code* with additive diagnostic context.

    A separate name from `fail` on purpose: most refusals carry no context, and
    the split keeps that the default.
    """
    raise GateError(code, context)


# A host behaviour that the executor needs and that no host has set. The
# refusal's context names the seam in ``seam``.
EXECUTOR_PORT_UNCONFIGURED = "EXECUTOR_PORT_UNCONFIGURED"


def port_unconfigured(seam: str) -> NoReturn:
    """Refuse because the host has not set the seam *seam*."""
    fail_with(EXECUTOR_PORT_UNCONFIGURED, seam=seam)


# -- structural types -----------------------------------------------------------
# The executor does not import the host's record types. It asks only for the
# attributes below, so a host record qualifies without a base class.


@runtime_checkable
class PullRequest(Protocol):
    """The facts of one pull request that the train reads.

    The check is runtime-checkable because the train asserts it on the record
    that the host returns. The train also rebinds `head` and `base_commit` with
    ``dataclasses.replace``, so the record must be a dataclass instance.
    """

    index: int
    state: str
    base: str
    base_commit: str
    head: str
    repository: str
    title: str | None

    @property
    def is_draft(self) -> bool:
        """True when the title marks the pull request as a draft."""
        ...


class RepositoryRecord(Protocol):
    """The facts of one repository that the train reads."""

    name: str
    forge: str
    forge_repository: str


class WorktreeContext(Protocol):
    """The checkout that one operation runs in, and the repository it acts on.

    The train also rebinds `branch` with ``dataclasses.replace``, so the host's
    context must be a dataclass instance with a ``branch`` field.
    """

    cwd: Path
    branch: str
    policy: RepositoryRecord
