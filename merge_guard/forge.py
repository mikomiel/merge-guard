"""The forge port: everything the engine reads from or writes to a forge.

The engine reads only this port. Each adapter (``github.GitHub``,
``forgejo.Forgejo``) answers it with the records described below, so the same
verdict rules and the same refusal codes run on both forges. A record carries
the fields the engine reads and nothing it does not; an adapter maps its own
forge's response onto these fields. A field that the forge does not return is
derived from a response that proves it, or left absent so that the rule which
reads it refuses. A value an adapter cannot map is passed through unchanged, so
the engine's own validation refuses it with the shared code.

Records:

- pull listing entry: ``number``, ``head.sha``.
- pull: ``number``, ``state`` (``open`` or ``closed``), ``draft``, ``title``,
  ``body`` (the raw Markdown of the description, or None when it is empty),
  ``mergeable``, ``mergeable_state`` (``clean`` is the only state that can
  merge), ``changed_files``, ``merged``, ``merge_commit_sha``, ``base.ref``,
  ``base.sha``, ``base.repo.full_name``, ``head.sha``, ``head.repo.full_name``
  (the repository of the head branch; None or absent, as for a deleted fork,
  counts as a fork, which the gate does not merge), ``user.login``.
- review: ``id`` (ordered by time), ``user.id``, ``user.login``, ``user.type``
  (``User`` for a person), ``state`` (``APPROVED``, ``CHANGES_REQUESTED``,
  ``DISMISSED``, ``COMMENTED`` or ``PENDING``), ``commit_id`` (None when the
  forge no longer has the commit: such a review never approves a head),
  ``submitted_at``. When ``policy.require_reviewed_head`` is on, the engine
  also attaches ``edit_state`` from ``review_edit_state``: the raw Markdown
  ``body`` and ``last_edited_at``, which is None only for a review that was
  never edited. An adapter never fills ``edit_state`` in ``reviews``.
- check run: CI evidence for one commit. ``id``, ``name``, ``head_sha``,
  ``status`` (``completed`` when finished), ``conclusion``, ``app.id``. The
  engine counts a required check only when ``app.id`` is
  ``policy.ACTIONS_APP_ID``, which means the forge's own CI service wrote it.
  Optional: ``workflow_id`` and ``check_suite.id``. For that app they say which
  runs of one name replace each other: a run of a newer suite of the same
  workflow does. Without ``workflow_id`` nothing does, so an older red run still
  refuses. Runs of one suite never replace each other, so an adapter leaves out
  the runs of an older attempt.
- status: any other commit status, the gate's own included. ``id``,
  ``context``, ``state``, ``description``, ``creator.login``, ``creator.type``.
  The gate's own status counts only when its creator is
  ``policy.GATE_PUBLISHER``.
- comparison of ``base...head``: ``status`` (``ahead`` when the head contains
  the base), ``base_commit.sha``, ``merge_base_commit.sha``, ``commits``
  (oldest first, so the last one is the head, each with
  ``commit.committer.date``) and ``files`` (``filename``,
  ``previous_filename``, which a ``renamed`` file must have, and ``status``,
  one of ``policy.CHANGED_FILE_STATUSES``).
- permission: ``request("collaborators/{login}/permission")`` answers
  ``permission`` and ``user.id``. Both forges serve that path in that shape.
  The engine also reads ``request("issues/{number}")`` before closing an issue,
  to confirm it is open and is not itself a pull request, and asks
  ``closing_issues(number)`` which issues the merge closes. The test double the
  engine is tested against implements all three calls.

Writes (``publish``, ``merge``, ``comment``, ``close_issue``) need an adapter
built with ``apply=True``. ``merge`` is the expected-head merge: it merges
``sha`` or refuses, and it proves the result, the base branch included, by re-reading
the pull request. When the forge confirmed the merge and only that read failed, it
raises ``MergeLanded``.
``close_issue`` proves the issue reports ``state: closed`` or refuses.
"""

from __future__ import annotations

from typing import Any, Protocol


class ApiError(RuntimeError):
    """A forge operation is unavailable or its postcondition is unproven.

    ``status`` is the HTTP status when the forge answered with an error, and None
    when it gave no answer or the status is not known. ``error_class`` says how a
    request failed: ``http_error``, ``timeout``, ``no_status`` or ``too_large``.
    Neither ever holds text from the forge.
    """

    def __init__(self, code: str, status: int | None = None,
                 error_class: str | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.error_class = "http_error" if status is not None else error_class

    @property
    def detail(self) -> dict[str, Any]:
        """The output fields that go with the code; empty when no request failed."""
        fields = {"error_class": self.error_class, "http_status": self.status}
        return {name: value for name, value in fields.items() if value is not None}


class MergeLanded(ApiError):
    """The forge confirmed the merge, but the pull request could not be read after it."""


class Forge(Protocol):
    """The port. ``name`` prefixes the engine's forge-specific refusal codes."""

    name: str

    def pulls(self) -> list[dict[str, Any]]:
        """Open pull requests against the policy's base branch."""
        ...

    def pull(self, number: int) -> dict[str, Any]:
        """One pull request, read now."""
        ...

    def reviews(self, number: int) -> list[dict[str, Any]]:
        """Every review of the pull request; review requests are not reviews."""
        ...

    def review_edit_state(self, number: int) -> dict[int, dict[str, Any]]:
        """The body and the edit state of the reviews, read together, by review id.

        The key is the id that ``reviews`` gives the review. Each value holds
        ``body``, the raw Markdown, and ``last_edited_at``, None for a review
        that was never edited. Only a run with ``policy.require_reviewed_head``
        calls it. An unreadable or malformed answer, or one that cannot be
        read completely, raises ``ApiError("review_edit_state_unusable")``,
        and so does a forge that records no edit time.
        """
        ...

    def base_changed_at(self, number: int) -> str | None:
        """When the pull request last got another base branch, or None for never.

        The time is the forge's own, like ``submitted_at``. An automatic change
        counts too. The engine asks only when an approval would count. A list
        that is not proven complete, or that has an unusable entry, is refused.
        """
        ...

    def request(self, path: str) -> Any:
        """A repository-relative read: collaborator permission, and the issue a close names."""
        ...

    def check_runs(self, sha: str) -> list[dict[str, Any]]:
        """CI evidence written for exactly this commit."""
        ...

    def statuses(self, sha: str) -> list[dict[str, Any]]:
        """Commit statuses for exactly this commit that are not CI evidence."""
        ...

    def compare(self, base: str, head: str) -> dict[str, Any]:
        """The pull request's own change: ``base...head``."""
        ...

    def commit_time(self, sha: str) -> str:
        """The committer date that the commit itself carries."""
        ...

    def branch_head(self, branch: str) -> str:
        """The commit the branch points at now.

        An answer that names no commit raises ``ApiError("invalid_head")``.
        """
        ...

    def publish(self, sha: str, state: str, description: str) -> None:
        """Write the gate status unless the newest one already says this."""
        ...

    def merge(self, number: int, sha: str, title: str, message: str) -> None:
        """Merge exactly ``sha`` by the policy's ``merge_method``, or raise.

        ``MergeLanded`` means that only the re-read failed.

        ``title`` and ``message`` are the text of the commit. Only GitHub gets them.
        """
        ...

    def comment(self, number: int, body: str) -> None:
        """Add a comment to the pull request."""
        ...

    def close_issue(self, number: int) -> None:
        """Close one issue; the adapters refuse rather than assume it worked."""
        ...

    def closing_issues(self, number: int) -> list[int]:
        """Issue numbers the forge itself says this pull request closes.

        GitHub answers from ``closingIssuesReferences``, its own parse of the body;
        a forge without such a list answers empty, and the engine then closes
        nothing rather than modelling Markdown itself.
        """
        ...
