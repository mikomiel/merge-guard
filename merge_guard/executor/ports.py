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

`ReviewOperations` is an optional facet of the same object: `review` and
`retry_review_followups`. It is not part of `ExecutorOperations`, which an object
satisfies with or without it. The executor asks for each member of the facet alone,
and it never requires one. Without `review`, the executor starts no review. A
candidate that needs a review is neither merged nor parked: the pass retains it with
`REVIEW_NOT_OFFERED` and spends no review slot. Like any retained candidate, it keeps
its place at the head of its repository's queue, and a candidate behind it waits
until it leaves. A candidate that needs no review is handled as it is with the
facet, and the pass goes on to the next repository. The pass reviews no later pull
request ahead of its turn. `--reopen-review` refuses with `EXECUTOR_PORT_UNCONFIGURED`
and names the seam `review`. Without `retry_review_followups`, the pass retries no
follow-up and goes on.

`rerun_lost(repository, pr)` is an optional method too. It asks the host for the one
rerun of a CI job lost to infrastructure. Without it, a pull request that the pass
would park `ci_failed` is parked as before, and nothing is asked or logged.

`DeployGuard` is a separate hook, and no part of that object. A host that deploys the
executor's own code sets `merge_open_prs.deploy_guard` to an object with its three
methods, and they tell the executor when to pause. The executor never requires one:
until a host sets it, no deploy is ever in flight and the outer deploy lock is absent.

This module holds types only, and it imports the standard library alone.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol, TypedDict, runtime_checkable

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


@runtime_checkable
class ReviewOperations(Protocol):
    """The optional operations that review a pull request before the executor merges it.

    A host that reviews offers them on the object that offers `ExecutorOperations`.
    The facet is a protocol of its own and no part of that one: the executor asks for
    each member alone, and it never requires one (see the module docstring for what it
    does without them). The check is runtime-checkable so that a test can assert it
    on the object that a factory returns. It compares names, not signatures.

    One review is bounded by `merge_open_prs.PRIVATE_REVIEW_SUBPROCESS_TIMEOUT_SECONDS`,
    which a host sets on that module, as it sets a seam. The executor reads that name
    to keep a pass deadline from starting a review that could outlast it. It is no
    member of this protocol, because a member would give the bound a second owner.
    """

    def review(
        self, repository: str, pr: int, head: str, base: str, executor_run: str, /,
        *, retry_of: str | None = None,
    ) -> ReviewResult:
        """Review *pr*, which the executor last read at *head* on *base*.

        The host reviews that range, publishes the verdict and answers with it.
        *executor_run* names the executor's attempt: the run prefix, *repository* and
        *pr*, joined by colons. The executor passes *retry_of* by keyword, and only
        to retry once an uncertain result that asked for it: *retry_of* is the
        `run_marker` of that result.
        """
        ...

    def retry_review_followups(self) -> OperationResult:
        """Retry the delivery of the follow-ups that earlier reviews left pending.

        The executor asks once at the start of a pass. It logs a refusal and goes on.
        """
        ...


@runtime_checkable
class DeployGuard(Protocol):
    """The optional hook that pauses the executor while its host deploys the executor's own code.

    A host that does so sets `merge_open_prs.deploy_guard` to an object with these three
    methods. The hook is no part of `ExecutorOperations`, and the executor never requires
    it: unset, no deploy is ever in flight and the outer deploy lock is absent. The check
    is runtime-checkable so that a test can assert it on the object that a host sets. It
    compares names, not signatures.

    The `--automerge` command asks `in_progress` before it starts a pass. The pass asks
    `in_progress` and `probe_lock` at its checkpoints: when it starts, between its
    inspections and before each write that it asks of the host. The answers describe the
    host at that moment, so the executor asks again each time and keeps none. It does not
    read a method that raises as an answer, and the write that the checkpoint precedes is
    not asked of the host, so a guard that cannot answer lets no write through. The error
    leaves the pass, or the pass reports it as the `CANDIDATE_ERROR:<type>` result of the
    pull request that it was working on.
    """

    def in_progress(self) -> Mapping[str, Any] | None:
        """The fields of the skip record while a deploy is in flight on the executor host, else None.

        On an answer the `--automerge` command runs no pass and merges nothing. It skips
        every repository that it selected, copies the fields into the summary of each, and
        publishes a hold on the queued pull requests. The fields carry `reason`, which is
        `DEPLOY_IN_PROGRESS`, and may carry `deploy`, a mapping that describes the deploy.
        The executor reads one key of `deploy`: `plan_id`, a string of 1 to 128 letters,
        digits and `._:+-` that names the hold. A hold is published once while it keeps its
        name, and a hold without one is named `-`.

        At a checkpoint of a pass, an answer counts as a held lock whatever `probe_lock`
        says, and the executor does not ask `source_applied`.
        """
        ...

    def source_applied(self) -> bool:
        """True when the holder of the outer deploy lock has applied source, so the pass need not yield to it.

        The pass asks it at a checkpoint only when `in_progress` answers None and
        `probe_lock` answers `held`. On True the pass goes on, because the steps of the
        holder that remain leave the executor's code alone. On False it yields. Answer
        True only when that is certain: a new deploy may hold the lock while it waits for
        the executor.
        """
        ...

    def probe_lock(self) -> tuple[str, str]:
        """The state of the outer deploy lock and a detail.

        The state is `held`, `free`, `absent` or `unavailable`. On `held` the pass yields
        with `DEPLOY_WAITING`, unless `source_applied` answers True: it saves its state,
        publishes a hold on the queued pull requests and parks none. On `unavailable` it
        yields with `DEPLOY_LOCK_UNAVAILABLE`, which is an error, because a lock that
        cannot be read is not shown free. On `free` or `absent` it goes on. The executor
        copies the detail into the hold of the summary of each repository.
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


class PrimaryNotStarted(TypedDict, total=False):
    """The outage that a review reports when its primary reviewer never started."""

    worker: str
    error: str


class ReviewResult(OperationResult, total=False):
    """What `review` returns.

    A review that does not reject carries ``ok`` true and a *verdict* other than
    ``CHANGES_REQUIRED``. The executor then reads the pull request again, and it merges
    only on the approval that read shows. It indexes no key that it did not find first,
    and a key that is absent reads as unknown.
    """

    # "CHANGES_REQUIRED" rejects the head. "ACCEPT_STATIC_CHANGE" is the verdict that
    # the re-review of a standing change request reads.
    verdict: str
    # False when the host refused before it dispatched a review: the pass then spends no
    # review slot. True marks a fresh dispatch, and only then is *primary_not_started* logged.
    dispatched: bool
    primary_not_started: PrimaryNotStarted
    # A refusal of ``REVIEW_EXECUTION_UNCERTAIN`` that carries a non-empty *run_marker*
    # and a true *cleanup_proven* spends no review slot. With a *recovery_action* of
    # "retry", the executor retries once and passes *run_marker* back as *retry_of*.
    # On a ``REVIEW_INCOMPLETE`` refusal, "operator" parks the pull request for the operator.
    recovery_action: str
    run_marker: str
    cleanup_proven: bool
    # The executor copies these into the record of a refused review. It reads
    # *claim_error* only when the code is one of the claim error codes.
    review_error: str
    review_error_detail: str
    claim_error: str
    # Set when an approval was carried across a clean refresh to this head, as in `Inspection`.
    approval_basis: str
    reviewed_head_sha: str
    reviewed_base_sha: str
