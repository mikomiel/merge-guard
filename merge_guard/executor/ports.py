"""The operations that the merge executor calls on its host.

The executor decides what happens to each open pull request. The host does the
work on the forge: it lists pull requests, reads them, labels them, refreshes a
branch and merges. The host offers that work as the methods of one object, and
`ExecutorOperations` names the methods that the `--automerge` path requires of it.

A host sets `merge_open_prs.operations_factory` to a function that takes no
argument and returns that object. The executor calls the function when it needs
the object. Until a host sets it, the executor refuses with
`EXECUTOR_PORT_UNCONFIGURED`.

Each operation returns a dict, except `consent_preserved`, which returns a bool.
The classes below give the shape of each dict as a `TypedDict`, and each class
holds only the keys that the executor reads. A result may carry other keys, which
the executor ignores. A key that is absent reads as unknown, except where a class
says that the executor indexes it. A result without a true ``ok`` is a refusal,
and its ``code`` names it.

`review`, `retry_review_followups` and `rerun_lost` are not required members. The
executor also calls them on the same object, so a host that runs a whole pass
offers them too. They are optional facets: this module does not describe them, and
an object satisfies `ExecutorOperations` with or without them.

This module holds types only, and it imports the standard library alone.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, TypedDict, runtime_checkable

# -- the operations -------------------------------------------------------------


@runtime_checkable
class ExecutorOperations(Protocol):
    """The operations that the `--automerge` path requires of its host.

    They read the queue, write its labels and statuses, refresh and merge a pull
    request, and drive a batched merge train. *repository* is always the name that
    the executor policy gives the repository. The executor passes every argument
    by position, so each parameter is positional-only and a host may name its own
    parameters as it likes.

    The check is runtime-checkable so that a test can assert it on the object that
    a factory returns. It compares names, not signatures.
    """

    def candidates(self, repository: str, /) -> CandidateListing:
        """The open pull requests of *repository*, and what the executor needs to order them."""
        ...

    def inspect(self, repository: str, pr: int, /) -> Inspection:
        """The host's read of pull request *pr*: its head, its base, its CI and its review."""
        ...

    def merge(self, repository: str, pr: int, head: str, base: str, /) -> OperationResult:
        """Merge *pr*, which the executor last read at *head* on *base*.

        The host re-reads both and refuses the merge when either has moved.
        """
        ...

    def refresh(self, repository: str, pr: int, head: str, base: str, /) -> RefreshResult:
        """Bring the branch of *pr* up to date with its base.

        *head* and *base* are what the executor last read. The host refuses when
        either has moved.
        """
        ...

    def consent_preserved(
        self, repository: str, pr: int, consented_head: str, head: str, base: str, /
    ) -> bool:
        """Whether the consent that was given at *consented_head* still holds at *head*.

        It holds when a clean refresh produced *head* on *base*. The host may raise
        ValueError for an identity that is malformed, and the executor reads that
        as False.
        """
        ...

    def mark_candidate(self, repository: str, pr: int, candidate: bool, /) -> MarkResult:
        """Set the merge-candidate mark of *pr* when *candidate* is true, else clear it."""
        ...

    def queue_status(
        self,
        repository: str,
        descriptions: dict[int, tuple[str, str | None]],
        published: dict[str, list[str]],
        /,
    ) -> QueueStatusResult:
        """Publish the queue status of each pull request in *descriptions*.

        A description pairs the status text with the head that a parked pull
        request was parked on, or None. *published* holds the `[head, description]`
        pair that an earlier call published for each pull request, keyed by its
        number as a string, so that the host can skip a status that did not change.
        """
        ...

    def train_inspect(self, repository: str, train_pr: int, /) -> TrainInspection:
        """The host's read of the train pull request *train_pr*, its members and its CI."""
        ...

    def train_build(
        self, repository: str, members: list[tuple[int, str]], expected_base: str, /
    ) -> TrainBuildResult:
        """Build a train of *members* on *expected_base*.

        A member is a pair of a pull request number and its head.
        """
        ...

    def train_member_merge(
        self, repository: str, train_pr: int, member_pr: int, head: str, /
    ) -> TrainMemberMergeResult:
        """Merge the member *member_pr* at *head*, under the evidence of *train_pr*."""
        ...

    def train_close(self, repository: str, train_pr: int, reason: str, /) -> TrainCloseResult:
        """Close the train pull request *train_pr* and delete its branches.

        *reason* says why the train closes.
        """
        ...


# A function with no argument that returns the host's operations. A host sets
# `merge_open_prs.operations_factory` to one.
OperationsFactory = Callable[[], ExecutorOperations]

# -- result shapes --------------------------------------------------------------


class OperationResult(TypedDict, total=False):
    """The keys that every result may carry."""

    ok: bool
    code: str


class LabelEvent(TypedDict, total=False):
    """The newest timeline event of one label on one pull request."""

    actor: str
    added: bool


class CandidateListing(OperationResult, total=False):
    """What `candidates` returns.

    *pull_requests* holds the numbers of the open pull requests. The three maps
    are keyed by the number as a string. A listing without a map carries no data
    of that kind.
    """

    pull_requests: list[int]
    # The label names of each pull request, or None when the host could not read them.
    labels: dict[str, list[str] | None]
    # The head branch of each pull request.
    head_refs: dict[str, str]
    # The newest event of each queue label, for each pull request.
    queue_label_events: dict[str, dict[str, LabelEvent]]


class Inspection(OperationResult, total=False):
    """What `inspect` returns: the host's read of one pull request.

    The executor indexes `head_sha` and `base_sha` without a default, so a result
    with ``ok`` true carries both. A key that is absent reads as unknown.
    """

    # The pull request.
    pr_state: str
    head_sha: str
    base_sha: str
    recorded_base_sha: str
    pull_ref_sha: str  # the commit that the forge's pull ref names
    mergeable: bool | None
    merged_by: str | None
    queue_hold: bool
    merge_candidate: bool
    label_history: list[str]  # each label that the forge timeline shows added or removed
    # The review.
    review_state: str
    latest_delegated_review_id: int | None
    latest_delegated_review_state: str | None
    agent_comments_pending: bool
    agent_comment_review_base: str
    claim_error: str
    claim_sha: str | None
    # Set when an approval was carried across a clean refresh to this head.
    approval_basis: str
    reviewed_head_sha: str
    reviewed_base_sha: str
    # The CI evidence.
    blocking_reason: str | None
    ci_state: str
    ci_reason: str
    ci_run_id: int | None
    ci_run_attempt: int | None
    ci_run_conclusion: str | None
    ci_required_profile: str
    ci_accepted_profile: str
    ci_merge_profile: str
    ci_review_accepted: bool
    ci_evidence_answer: str
    ci_evidence_reason: str


class RefreshResult(OperationResult, total=False):
    """What `refresh` returns. *head_sha* is the head after the refresh."""

    head_sha: str


class MarkResult(OperationResult, total=False):
    """What `mark_candidate` returns. *label_changed* is true when the call changed the label."""

    label_changed: bool


class QueueStatusResult(OperationResult, total=False):
    """What `queue_status` returns.

    *published* maps the number of each pull request, as a string, to the
    `[head, description]` pair that the host published, or to None when it could
    not prove the write. The executor indexes it when ``ok`` is true.
    """

    published: dict[str, list[str] | None]


class TrainMember(TypedDict, total=False):
    """One member of a train: its pull request, its head and the candidate commit built for it."""

    pr: int
    head: str
    candidate: str


class TrainPrefix(TypedDict, total=False):
    """One prefix of a train: its position, its pull request, its branch and its candidate commit.

    A build result carries those four keys. An inspection adds the CI evidence of
    the prefix, and *pr* is then None when the host found no pull request for it.
    """

    position: int
    pr: int | None
    branch: str
    candidate: str
    ci_state: str
    ci_reason: str
    blocking_reason: str | None
    ci_run_id: int | None
    ci_run_attempt: int | None
    ci_run_conclusion: str | None


class DroppedMember(TypedDict, total=False):
    """A pull request that the host left out of a build, and why."""

    pr: int
    reason: str


class TrainInspection(OperationResult, total=False):
    """What `train_inspect` returns: the host's read of one train pull request."""

    pr_state: str
    # "full" when one owner run proves the whole chain. "legacy" is read for cleanup only.
    mode: str
    generation: str
    train_branch: str
    head_sha: str
    base_sha: str
    members: list[TrainMember]
    prefixes: list[TrainPrefix]
    # False once main has left the chain: no member can merge under the train.
    main_on_chain: bool
    # True once main carries the whole train.
    main_is_final: bool
    candidate_tree: str | None
    blocking_reason: str | None
    ci_state: str
    ci_reason: str
    ci_run_id: int | None
    ci_run_attempt: int | None
    ci_run_conclusion: str | None
    # Whether the owner's red verdict is terminal.
    ci_terminal_red: bool
    # Whether the failed jobs of the red owner also failed on the base, or None when unknown.
    base_failure_match: bool | None
    # The sorted names of those jobs, or None when unknown.
    owner_failed_jobs: list[str] | None


class TrainBuildDetail(TypedDict, total=False):
    """The `detail` of a refused `train_build`."""

    step: str
    train_pr: int
    train_branch: str
    base_sha: str
    members: list[TrainMember]
    dropped: list[DroppedMember]
    # The code of a cleanup that failed. The executor keeps the train for its retry.
    cleanup_failed: str
    park: bool
    serial_only: bool


class TrainBuildResult(OperationResult, total=False):
    """What `train_build` returns.

    The executor indexes `train_pr`, `train_branch`, `base_sha` and `members` when
    ``ok`` is true, and `generation` when *mode* is "full". A refusal carries
    *detail*.
    """

    train_pr: int
    train_branch: str
    base_sha: str
    mode: str
    generation: str
    members: list[TrainMember]
    prefixes: list[TrainPrefix]
    candidate_tree: str | None
    dropped: list[DroppedMember]
    detail: TrainBuildDetail


class MemberMergeDetail(TypedDict, total=False):
    """The `detail` of a refused `train_member_merge`."""

    # The forge reports False while it recomputes the member's mergeability.
    mergeable: bool


class TrainMemberMergeResult(OperationResult, total=False):
    """What `train_member_merge` returns."""

    approval_basis: str
    detail: MemberMergeDetail


class TrainCloseDetail(TypedDict, total=False):
    """The `detail` of a refused `train_close`."""

    # False when the host refused before it changed anything.
    cleanup_started: bool


class TrainCloseResult(OperationResult, total=False):
    """What `train_close` returns. *branch_deleted* is false when a branch is left."""

    branch_deleted: bool
    detail: TrainCloseDetail
