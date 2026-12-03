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

`ForgePort` is the forge client of one repository, and no part of that object either. The
batch merge lists, reads and merges pull requests through it, and the merge train reads and
writes the forge through it. A host sets `merge_open_prs.forge_factory` to a function that
takes a repository record and returns one, and `merge_open_prs.forge_for` calls it. Until a
host sets it, `forge_for` refuses with `EXECUTOR_PORT_UNCONFIGURED` and names the seam
`forge_factory`. The train takes its client from the `_backend_for` method of its host.

`GitPort` is the git of the executor, and no part of that object either. The batch merge
runs every git call through its `run`, and it reads the paths that a pull request changes from
its `diff_paths`. A host sets `merge_open_prs.git_port` to an object that has both. Until a
host sets it, that name holds the product's own `merge_open_prs.SubprocessGit`, so the executor
never refuses for a missing git port. The executor writes `contracts.GIT_PATH` as the first
item of every git argument list it builds, in the batch merge, the merge train and the
clean-refresh check alike. A host that keeps git elsewhere maps that item in its own `run`.
The merge train and the clean-refresh check run their calls with the `_runner` method of their
host.

`LeasePort` is the lease of the executor, and no part of that object either. Its `executor_lock` holds
the exclusive lock of one pass, and its `validate_lock_fd` is the check that the lock makes of its file.
Its `pass_in_flight` asks the host whether a process of a pass still runs, and its `phase` tells the
host which part of the merge train works under the repository lock. A host sets
`automerge_queue.lease_port` to an object that has the four. Until a host sets it, that name holds the
product's own `automerge_queue.FlockLease`, so the executor never refuses for a missing lease: it locks
a file with `flock` and ignores a phase. Only `pass_in_flight` refuses, with `EXECUTOR_PORT_UNCONFIGURED`
and the seam `pass_in_flight`, because a lock cannot show that no process of an earlier pass still runs.

`StatePort` is the state of the executor, and no part of that object either. It answers three paths:
`state_path` for the file of the queue, `lock_path` for the file of the executor lock, and `followups_root`
for the directory of the review follow-ups. A host sets `automerge_queue.state_port` to an object that has
the three. Until a host sets it, that name holds the product's own `automerge_queue.FileState`, so the
executor never refuses for a missing state port: it answers `automerge_queue.STATE_PATH`,
`automerge_queue.EXECUTOR_LOCK_PATH` and `review_followups.ROOT`, which lie under `/var/lib/merge-guard`.
The executor asks for a path when it first uses a store, the lock or a follow-up directory, and no module
asks when it loads. The port names paths only: the executor still writes the queue and the follow-ups
itself, atomically and private to its owner.

`ClockPort` is the clock of the executor, and no part of that object either. Its `now` reads the wall clock,
which a pass takes for its deadlines and for the stamps that it keeps on the queue, and which
`review_followups` takes for the time of a new discovery checkpoint. Its `monotonic` reads the clock that a
bounded wait is measured on, and its `sleep` waits. A host sets `merge_open_prs.clock_port` to an object that
has the three. Until a host sets it, that name holds the product's own `merge_open_prs.SystemClock`, so the
executor never refuses for a missing clock: it reads the clocks of the standard library and sleeps for real.
A pass that is given its own `now` takes its deadlines and the stamps of its waits from that clock; the stamps
of its own start and end, and the time that the executor was down, stay on `clock_port`. The lock of a pass
keeps the `clock` and the `sleep` that `LeasePort.executor_lock` is given, and this port does not name them.

`JournalPort` is the journal of the executor, and no part of that object either. Its `log_handler` gives the
handler that carries the log lines of an `--automerge` run, and its `write_summary` writes the summary that a
run ends with: the one of `--automerge`, and the one of the batch merge under `--json`. A host sets
`merge_open_prs.journal_port` to an object that has both. Until a host sets it, that name holds the product's
own `merge_open_prs.StreamJournal`, so the executor never refuses for a missing journal: it logs to the
standard error stream, with the syslog priority prefix that journald reads when `JOURNAL_STREAM` is set or the
operator passes `--level-prefix`, and it prints the summary on the standard output stream. The command asks
for the handler once per `--automerge` run, before it reads the catalog, and writes the summary once, when the
run has its result: a run that cannot read its catalog writes none. The tag that `--executor-run` names is no
part of the journal. It reaches this port only as the `executor_run` key of the `--automerge` summary, so the
port has no member for it. The results of `--queue-show`, `--unpark`, `--unpark-all`, `--reopen-review` and
`--reopen-review-all` are no summary, and they do not go through it.

`TrainLane` is what the merge train asks of the host that `train.TrainOperationsMixin` is mixed into,
beyond the ports: its read of one member before a merge, its rule for the profile of a merge run, and the
class of its refusals. Each of the four operations of the train refuses with `EXECUTOR_PORT_UNCONFIGURED`
and the seam `train_lane` when its host is not one. A refusal that the train makes leaves an operation as
the host's own class.

This module holds types only, and it imports the standard library alone.
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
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
        every repository that has a queue, copies the fields into the summary of each, and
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


# The function that runs an argument list in a directory and returns the finished process.
# It is the host's own function: the executor passes it on to the forge client, which runs
# its calls with it.
ProcessRunner = Callable[[list[str], Path], subprocess.CompletedProcess[str]]


@runtime_checkable
class ForgePort(Protocol):
    """The forge client of one repository: how the executor reads and merges its pull requests.

    It is the executor's own port and no `merge_guard.forge.Forge`, which serves the engine.
    The batch merge takes one from `merge_open_prs.forge_for`, and it reads `repository` and
    the four members after it. The merge train takes one from the `_backend_for` method of its
    host, which returns it for the policy of a repository. The train reads the members from
    `http_status` on, and each of its calls names the repository by argument, so it reads no
    `repository`. The executor passes every argument by position, except *merge_message*, so
    each parameter is positional-only and a host may name its own parameters as it likes.

    The train asks for `list_pulls_by_head`, `actions_runs_for_workflow` and
    `actions_run_jobs` with a default, so a host may leave them out. Without the first, a
    build parks before it reads or writes a ref. Without either of the other two, the
    comparison of a failed owner with its base reads as unknown. A host should offer all three.

    The executor never parses the result of a call to find a status. It asks `http_status`
    or `response_is_2xx`, so the host owns what its client reports and how.

    The check is runtime-checkable so that a test can assert it on the object that a factory
    returns. It compares names, not signatures.
    """

    # The repository record (a `merge_open_prs.Repository`) that this client serves. The batch
    # merge reads its `path`, the checkout where it runs git for the repository.
    repository: Any

    def open_pulls(self) -> list[Any]:
        """The open pull requests of the repository, as `merge_open_prs.Pull` records.

        The batch merge holds back drafts and Renovate pull requests, orders the rest by
        collision and merges them. Each `head_sha` is the head as the forge reports it now.
        A host that cannot read the list, or that reads a head that is not a commit id,
        raises RuntimeError. The batch reports that error for the repository and goes on to
        the next one.
        """
        ...

    def mergeable(self, pull: Any, /) -> str:
        """The merge state of *pull*, read from the forge now.

        `MERGEABLE`: the executor goes on to merge. `CONFLICTING`: it skips the pull request,
        and names the colliding paths when its own check finds them. `UNKNOWN`: the forge
        still computes the state, so the executor asks once more after a short wait.
        `HEAD_CHANGED`: the head that the forge reports is no longer `pull.head_sha`, and
        `HEAD_INVALID`: it is not a commit id. On either the executor fails the pull request
        and merges nothing. Any other value skips the pull request and names itself, in
        lower case, as the reason.
        """
        ...

    def not_green_reason(self, pull: Any, /) -> str | None:
        """Why the checks of *pull* are not all green, or None when they are.

        The executor asks it only when the run requires green, and after `mergeable` says
        `MERGEABLE`. A reason skips the pull request, and the executor reports it as given.
        A host that cannot read the checks answers with a reason: None says that every check
        passed, and the executor merges on it.
        """
        ...

    def merge(self, pull: Any, /) -> tuple[int, str]:
        """Merge *pull* at `pull.head_sha`, and answer the return code and the output.

        The host merges that head alone, so a pull request that moved after `mergeable` is
        not merged. A return code other than 0 says that the forge did not merge: the
        executor fails the pull request and reports the first line of the output. On 0 the
        executor fetches canonical main and proves that it carries the head. A main that
        does not stops the batch.
        """
        ...

    def http_status(self, result: subprocess.CompletedProcess[str], /) -> int | None:
        """The HTTP status of the forge response that *result* carries, or None when unreadable.

        *result* is what one of the calls below returned. On `list_pulls_by_head` only 200
        counts: any other answer, None too, parks the build. On `merge_pr` a status outside
        200 to 299 fails the merge, and None leaves the verdict to the return code of *result*.
        """
        ...

    def response_is_2xx(self, result: subprocess.CompletedProcess[str], /) -> bool:
        """Whether the forge response that *result* carries has a 2xx status.

        The executor asks it of a close. A response whose status cannot be read is not 2xx:
        the pull request then counts as not closed.
        """
        ...

    def list_pulls_by_head(
        self, runner: ProcessRunner, cwd: Path, forge_repository: str, branch: str, /
    ) -> subprocess.CompletedProcess[str]:
        """The pull requests whose head is exactly *branch*, in one read.

        *forge_repository* is the forge's name of the repository, `owner/name`. The match
        is exact, so a prefix of *branch* matches nothing, and the read finds a closed pull
        request whose branch was deleted. `stdout` holds the rows as a JSON array. A row
        carries `number`, `state` (`open` or `closed`) and `head`, which carries `ref`,
        `label` and `repo.full_name`. `stderr` holds the lines of the response head, among
        them one `X-Total-Count: <n>`. The train accepts the read only when the return code
        is 0, `http_status` answers 200, the total appears once, and it equals the number of
        rows and fits in one page. Any other answer parks the build.
        """
        ...

    def create_pr(
        self, runner: ProcessRunner, cwd: Path, forge_repository: str, title: str,
        head: str, base: str, label: str, /,
    ) -> subprocess.CompletedProcess[str]:
        """Open a pull request of *head* into *base*, titled *title* and labelled *label*.

        The train opens the technical pull request of a build this way. The executor reads
        the return code alone. On a code other than 0, or when the listing of open pull
        requests then shows none on *head*, the build refuses with `TRAIN_BUILD_FAILED`.
        """
        ...

    def write_description(
        self, runner: ProcessRunner, cwd: Path, forge_repository: str, pr: int, body: str, /,
    ) -> subprocess.CompletedProcess[str]:
        """Replace the description of pull request *pr* with *body*.

        The executor reads the return code alone. A code other than 0 leaves the
        description as it was and does not stop the build: the build result then reports
        `description_written` as false.
        """
        ...

    def merge_pr(
        self, runner: ProcessRunner, cwd: Path, forge_repository: str, pr: int, head: str, /,
        *, merge_message: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Merge pull request *pr* of a train member, which the executor last read at *head*.

        The host merges that head alone. *merge_message* names the train run in trailers, and
        the host puts it into the message of the merge commit when the forge takes one. The
        executor fails the merge with `PR_MERGE_FAILED` when the return code is not 0, or
        when `http_status` answers a status outside 200 to 299. A status that cannot be read
        leaves the verdict to the return code.
        """
        ...

    def add_pr_comment(
        self, runner: ProcessRunner, cwd: Path, forge_repository: str, pr: int, body: str, /,
    ) -> subprocess.CompletedProcess[str]:
        """Add the comment *body* to pull request *pr*.

        The train names the reason before it closes a technical pull request. The executor
        reads nothing from the result, so a comment that did not land does not stop the close.
        """
        ...

    def close_pr(
        self, runner: ProcessRunner, cwd: Path, forge_repository: str, pr: int, /
    ) -> subprocess.CompletedProcess[str]:
        """Close pull request *pr* without a merge.

        The executor counts the pull request as closed when the return code is 0 and
        `response_is_2xx` answers True. Any other answer leaves it among the failed ones,
        and the close ends with `TRAIN_CLOSE_FAILED`.
        """
        ...

    def actions_runs_for_workflow(
        self, runner: ProcessRunner, cwd: Path, forge_repository: str, workflow: str,
        ref: str, limit: int, /,
    ) -> subprocess.CompletedProcess[str]:
        """The CI runs of the workflow file *workflow* at the commit *ref*, at most *limit*.

        On a return code of 0, `stdout` holds a JSON object. Its `workflow_runs` is the list
        of run records that `ci.select_newest_run` reads. Its `awaiting_task_rows` is true
        when runs exist whose rows the forge's bounded listing does not show yet, and the
        executor then reads the answer as unknown. A return code other than 0, or a `stdout`
        that is no JSON, reads as unknown too.
        """
        ...

    def actions_run_jobs(
        self, runner: ProcessRunner, cwd: Path, forge_repository: str, run: int, limit: int, /,
    ) -> subprocess.CompletedProcess[str]:
        """The jobs of the CI run *run*, at most *limit*.

        On a return code of 0, `stdout` holds the JSON object that `ci.complete_failed_job_names`
        reads: `native_graph_complete`, true only when the rows are the forge's complete job
        graph, `jobs`, the rows with `id`, `name`, `run_id`, `status` and `conclusion` (and
        `forge_status` on a queued row), and `total_count`, the number of rows. The executor
        compares failed job names only on a complete inventory. Any other answer reads as
        unknown.
        """
        ...


@runtime_checkable
class GitPort(Protocol):
    """The git of the executor: how it runs a git call, and which paths a range of commits changes.

    The batch merge takes the object from `merge_open_prs.git_port`. The executor passes every
    argument by position, except *merge_base*, so each parameter is positional-only and a host
    may name its own parameters as it likes.

    The check is runtime-checkable so that a test can assert it on the object that a host sets.
    It compares names, not signatures.
    """

    def run(self, argv: list[str], cwd: str | Path | None, /) -> subprocess.CompletedProcess[str]:
        """Run the git argument list *argv* in *cwd*, and return the finished process.

        The first item of *argv* is the git program. The executor writes `contracts.GIT_PATH`
        there for every git call, so a host that keeps git elsewhere maps that item here. *cwd*
        is None when the call names its own directory, as `git -C` does. A call that git
        refuses is no error of `run`: the process comes back with its return code, and
        `stdout` and `stderr` hold its text. A program that cannot start raises OSError.
        """
        ...

    def diff_paths(
        self, checkout: str, before: str, after: str, /, *, merge_base: bool = False
    ) -> set[str]:
        """The paths that change from *before* to *after* in the checkout *checkout*.

        With *merge_base*, the range is `before...after`: the paths that a pull request adds
        to its base. Without it, the range is `before..after`: the paths that moved from one
        revision to the other. A rename gives both of its paths. A path keeps its non-ASCII
        characters and its newlines.

        An empty *before*, or a *before* equal to *after*, is an ordinary outcome: the answer
        is the empty set, and no git call runs. A diff that git cannot compute raises
        `merge_open_prs.DiffError`. The empty set never stands for "could not tell", because
        the executor reads it as "this range changes nothing", and a pull request that changes
        nothing looks independent of every other.
        """
        ...


@runtime_checkable
class LeasePort(Protocol):
    """The lease of the executor: the lock of one pass, the check of its file, and the phase of the train.

    The queue takes the object from `automerge_queue.lease_port`, and `automerge_queue.executor_lock`
    and the merge train look it up when they run. The executor passes every argument by position,
    except the five that `executor_lock` takes by keyword, so each other parameter is positional-only
    and a host may name its own parameters as it likes.

    The check is runtime-checkable so that a test can assert it on the object that a host sets. It
    compares names, not signatures.
    """

    def executor_lock(
        self, lock_path: Path, /, *, wait_seconds: float, poll_seconds: float,
        clock: Callable[[], float], sleep: Callable[[float], None],
        on_wait: Callable[[], None] | None,
    ) -> AbstractContextManager[None]:
        """Hold the exclusive executor lock on the file *lock_path* for the whole `with` body.

        The body runs once the lock is held, and the lock is released when the body ends, whether
        it returns or raises. A lock that another holder owns is tried again until *wait_seconds*
        have passed on *clock*: *sleep* waits for the shorter of *poll_seconds* and the time that
        is left, and a *wait_seconds* of 0 tries once. *on_wait* is called once, before the first
        wait, and it is None when there is nothing to call.

        Every refusal is an `automerge_queue.QueueStateError` whose message is its code. A lock
        that stays busy refuses with `AUTOMERGE_PASS_BUSY`, and the executor reads that code to
        skip a pass. A directory or a file that cannot be used safely refuses with another code.
        """
        ...

    def pass_in_flight(self) -> bool:
        """Whether a process of an executor pass still runs.

        True when one does, and False only when the host has proved that none does. A lock cannot
        give that proof, because a process that a pass started may outlive the lock, so the host
        answers from what it can read of its own process supervisor. A host that cannot tell
        raises, and no caller may read a raise as False. A host that deploys the executor's own
        code asks it before it replaces that code.
        """
        ...

    def validate_lock_fd(self, fd: int, euid: int, /) -> bool:
        """True when the open file *fd* is sound as the file of the executor lock.

        It is sound when it is a regular file that only its owner can use: the owner is root or
        the user *euid*, never a third account, and the mode is exactly 0600. A descriptor that
        cannot be read is not sound. The answer is False then, and no error is raised. A lease
        whose lock is a file asks it of every file that it opens, and refuses the file with
        `AUTOMERGE_STATE_FILE_UNSAFE` on False.
        """
        ...

    def phase(self, name: str, /) -> None:
        """Name the part of the merge train that now works under the repository lock.

        The train calls it as it enters each part, with `train-base`, `train-members`,
        `train-history`, `train-reconcile` or `train-publish`, and it reads nothing from the call.
        A host keeps the name in a context of its own, so that its diagnostics say which part held
        the lock when something went wrong.
        """
        ...


@runtime_checkable
class StatePort(Protocol):
    """The state of the executor: where it keeps the queue, the lock of a pass and the review follow-ups.

    The queue takes the object from `automerge_queue.state_port`, and a caller looks it up when it
    needs a path and was given none: a `QueueStore` when it is built without a path,
    `automerge_queue.executor_lock` when it is called without one, and each function of
    `review_followups` when it is called without a root. No module asks it when it loads. Each member
    takes no argument and answers one path. The port says where a file or a directory lies and never
    opens it: the executor writes the queue and the follow-ups itself, atomically and in a directory
    that only its owner can use, and it refuses a directory or a file that is not private, whatever
    the port answers. The lock file is the lease's own, as `LeasePort` says.

    The check is runtime-checkable so that a test can assert it on the object that a host sets. It
    compares names, not signatures.
    """

    def state_path(self) -> Path:
        """The file of the queue: whose turn is next, and why a pull request is parked.

        A `QueueStore` that is built without a path keeps its state in this file, and the temporaries
        of its atomic write go to the directory of the file.
        """
        ...

    def lock_path(self) -> Path:
        """The file of the executor lock.

        `executor_lock` called without a path holds this file, and so does the pass of a `QueueStore`
        that is built without a path. A host that fences a pass with `executor_lock` therefore locks
        the file that the pass locks. A `QueueStore` that is built with a path locks the file
        `automerge.lock` beside it and does not ask for this one.
        """
        ...

    def followups_root(self) -> Path:
        """The directory that holds the review follow-up records and the checkpoint of their discovery.

        A function of `review_followups` that is called without a root keeps its files in this
        directory.
        """
        ...


@runtime_checkable
class ClockPort(Protocol):
    """The clock of the executor: the wall clock, the clock that a wait is measured on, and the wait.

    The batch merge and the merge train take the object from `merge_open_prs.clock_port`, and
    `review_followups` takes the time of a new discovery checkpoint from it. Each caller looks it up
    when it runs. The executor passes the one argument of `sleep` by position, so that parameter is
    positional-only and a host may name it as it likes.

    The check is runtime-checkable so that a test can assert it on the object that a host sets. It
    compares names, not signatures.
    """

    def now(self) -> float:
        """The wall clock, in seconds since the epoch.

        A pass that is not given its own clock takes its deadlines and the stamps of its waits from this
        one: when a head began to wait, and when a pull request was parked. The pass always stamps the start
        and the end of its own run with it, and compares the stamp of its last run with it to find the time
        that the executor was down. Those stamps outlive the process, so this is the wall clock and never the
        clock that `monotonic` reads. `review_followups` writes it as the time at which a discovery
        checkpoint was first made.
        """
        ...

    def monotonic(self) -> float:
        """A clock that does not go back, in seconds from a point of its own.

        The merge train measures the bounded wait for the forge to compute the mergeability of a member on
        it, and the executor reads it for that wait alone. A reading means nothing outside the process, and
        the executor never compares one with a reading of `now`.
        """
        ...

    def sleep(self, seconds: float, /) -> None:
        """Wait for *seconds*, and return once `monotonic` has advanced by at least that much.

        The wait of the merge train loops until `monotonic` reaches its deadline and sleeps between two
        readings, so a `sleep` that returns without advancing that clock keeps the loop spinning. A host that
        steps its own clock advances `monotonic` here. The batch merge also sleeps here, for a few seconds,
        when the forge has not yet computed the mergeability of a pull request, and then asks again.
        """
        ...


@runtime_checkable
class JournalPort(Protocol):
    """The journal of the executor: the handler of its log lines, and the writer of the summary of a run.

    The command takes the object from `merge_open_prs.journal_port`, and it looks the name up when it
    runs. The executor passes every argument by position, except *indent*, so each other parameter is
    positional-only and a host may name its own parameters as it likes.

    The check is runtime-checkable so that a test can assert it on the object that a host sets. It
    compares names, not signatures.
    """

    def log_handler(self, level_prefix: bool, /) -> logging.Handler:
        """The handler that carries the log lines of an `--automerge` run.

        The command asks once per run, before it reads the catalog, and installs the answer with
        `logging.basicConfig(level=logging.INFO, handlers=[handler])`. The handler decides where a line goes,
        and its formatter decides the form of the line: `basicConfig` gives a handler that has no formatter
        the default form `%(levelname)s:%(name)s:%(message)s`. It installs nothing while the root logger
        already has a handler, and the answer is then unused. *level_prefix* is true when the operator passed
        `--level-prefix`, which asks for the syslog priority prefix `<N>` in front of each line even where
        the host would not add it on its own. The executor reads no environment variable for this: whether
        the standard error stream is a journal is for the answer to tell.
        """
        ...

    def write_summary(self, payload: Mapping[str, Any], /, *, indent: int | None) -> None:
        """Write the summary of one run, a mapping of JSON values.

        The command calls it once, when the run has its result. The summary of an `--automerge` run holds
        `repositories`, one summary for each repository, `executor_run`, the tag that names the run, and
        `ok`. The summary of a batch merge under `--json` holds `repositories` alone, and a batch merge
        without `--json` writes none. *indent* is the argument that `json.dumps` takes: 2 when the operator
        passed `--json`, and None for the single compact line of an `--automerge` run without it. An
        `--automerge` run has logged the same summary as its `automerge result` record before it calls, so a
        host that writes the summary elsewhere loses no journal line.
        """
        ...


@runtime_checkable
class TrainLane(Protocol):
    """What the merge train asks of the host that it is mixed into, beyond the ports.

    `train.TrainOperationsMixin` is no object on its own: a host mixes it into its own class. The
    four operations of the train, `train_build`, `train_member_merge`, `train_close` and
    `inspect_train_by_index`, each check first that the host is a lane, and refuse with
    `EXECUTOR_PORT_UNCONFIGURED` and the seam `train_lane` when it is not. This protocol holds three
    members: the host's read of one member, its rule for the profile of a merge run, and the class
    of its refusals.

    It is not all that the train calls on its host. The train makes its forge calls on the
    `ForgePort` that the `_backend_for` method of its host returns, and its git calls through the
    `_runner` and `_run` methods of its host, and it calls further methods of its host by their own
    names: the reads of a pull request, of its reviews and of its claim, and the records of a
    result. Those keep the names that the host gives them, and the check does not look for them.

    The train passes every argument by position, except the keywords that a member names, so each
    other parameter is positional-only and a host may name its own parameters as it likes. The
    check is runtime-checkable because the train asserts it on its host. It compares names, not
    signatures.
    """

    def inspect_pr_by_index(
        self, context: Any, pr: int, /, *, review_base: str | None = None
    ) -> Mapping[str, Any]:
        """The host's read of the member *pr*, as it reads a pull request before a merge.

        *context* is the context of the train's own operation. The train asks it once for each
        member that it admits to a train. A `train-v1` build asks without *review_base*. A
        `train-v2` build passes the recorded base of the member as *review_base* when the forge
        reports one, and then the host judges the CI and the review of the member against that
        base, not against the tip of the base branch.

        A refusal that the host raises drops the member, with its code as the reason. The train
        indexes `_pull`, the host's record of the pull request (a `contracts.PullRequest`),
        `head_sha` and `blocking_reason`. Under `train-v1` it also indexes `ci_state` and, when the
        blocking reason is `CI_BASE_STALE`, `ci_run_conclusion`, and it reads
        `ci_review_accepted`. Under `train-v2` it reads `ci_evidence_answer`, and indexes
        `ci_evidence_reason` when that answer is `unknown`. The keys mean what they mean in
        `Inspection`.
        """
        ...

    def _require_merge_profile(
        self, context: Any, evidence: Mapping[str, Any], /, *, train_pr: int
    ) -> None:
        """Refuse when the CI run in *evidence* is not of the profile that a merge needs.

        *evidence* is the CI evidence of the run that judged the candidate of a member, and
        *train_pr* is the train pull request, for the context of a refusal. The train asks it in
        `train_member_merge`, after it has found the run green and bound to the candidate and the
        base, and before it writes anything. The rule is the host's: where a repository narrows
        the CI of the heads that are no merge candidate, only the full run may land.
        """
        ...

    def train_refusal(self, code: str, context: dict[str, object], /) -> Exception:
        """A refusal of the host's own class, with the code *code* and the context *context*.

        The train raises the refusals that it makes itself as `contracts.GateError`. When one
        leaves one of its four operations, the operation raises the answer of this member in its
        place, so a host that catches its own class sees every refusal of the train. A refusal that
        a member of the host raised leaves unchanged. Inside, the train reads the code of any
        refusal with `contracts.refusal_code`, so a refusal of either class is caught and judged
        the same way. A host that keeps no class of its own answers `contracts.GateError(code,
        context)`. A method of the mixin that a host calls directly, rather than one of the four
        operations, raises `contracts.GateError`.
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
