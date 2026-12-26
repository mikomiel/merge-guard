"""docs/reasons.md has a row for every refusal code in the source, and for no other.

The source is read, not imported: every string that has the shape of a code counts,
so a new one fails here until it has a row or is listed as something else.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [
    *sorted((ROOT / "merge_guard").glob("*.py")),
    ROOT / "scripts" / "assurance.py",
    ROOT / "scripts" / "merge_guard_envelope.py",
    *sorted((ROOT / "actions").glob("*/*.py")),
]
#: Strings with the shape of a code that are no refusal.
NOT_A_CODE = {
    "approved_at_head", "checks_green", "doc_only", "eligible_dependency_update", "in_progress",
    "merge_guard_refused", "model_definition", "previous_filename", "pull_request_target",
    "store_true", "tests_and_review", "workflow_runs",
    # Fields of a GitHub answer that `doctor` reads.
    "allow_deletions", "allow_force_pushes", "pull_request",
    # The second line of a refusal and the values of its fields: docs/cli.md has them.
    "error_class", "http_error", "merge_guard_detail", "merge_guard_next", "no_status", "not_computed", "too_large",
    # The state of a setting that `doctor` could not read.
    "not_checked",
    # The state of a pull request in `explain`.
    "not_found", "other_base",
    # The state of a check in `explain`.
    "not_passed",
    # The verdict words of a CI evidence record: docs/ci-evidence.md has them.
    "no_pr", "no_run",
    # A field and a park reason of the queue state: docs/queue-state.md has them.
    "author_review_reruns", "renovate_consent_stale",
    # Hold reasons of the queue order: docs/queue-order.md has them.
    "author_hold", "hold_labels_unknown", "renovate_labels_unknown", "renovate_major", "renovate_premerge",
    # Park reasons and a review verdict of the queue state: docs/queue-state.md has them.
    "already_in_base", "ci_failed", "claim_unavailable", "evidence_unavailable",
    "human_changes_requested", "review_execution_failed",
    # The text for CI evidence that the gate could not decide: docs/queue-evidence.md has it.
    "ci_evidence_unknown",
    # Trusted-context check labels in `merge_guard/engine.py`.
    "event_not_allowed", "not_github_actions", "ref_mismatch",
    "ref_not_protected", "repository_mismatch", "workflow_ref_mismatch",
}
#: A refusal is written with one of these; its code can be a single word.
REFUSALS = {"ApiError", "MergeLanded", "Refused", "RulesUnusable", "Unusable"}
CODE = re.compile(r"([a-z]+(?:_[a-z0-9]+)+)(?::.*)?", re.DOTALL)
WORD = re.compile(r"([a-z]+(?:_[a-z0-9]+)*)(?::.*)?", re.DOTALL)


def _name(node: ast.AST) -> str:
    return getattr(node, "attr", getattr(node, "id", ""))


def _keys(tree: ast.AST) -> set[int]:
    """The nodes that name a field, a key or a value to compare with: never a report."""
    found: set[int] = set()
    for node in ast.walk(tree):
        parts: list[ast.AST | None] = []
        if isinstance(node, ast.Dict):
            parts = node.keys
        elif isinstance(node, ast.Subscript):
            parts = [node.slice]
        elif isinstance(node, ast.Set):
            parts = node.elts
        elif isinstance(node, ast.Compare):
            parts = [node.left, *node.comparators]
        elif isinstance(node, ast.Call) and _name(node.func) in {"get", "pop"}:
            parts = node.args[:1]
        elif isinstance(node, ast.Call) and _name(node.func) == "_at":
            parts = node.args
        for part in parts:
            if part is not None:
                found.update(map(id, ast.walk(part)))
    return found


def _strings(tree: ast.AST):
    """Each string literal. An f-string gives its start, once for each forge if it needs one."""
    skip = _keys(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            skip.update(map(id, node.values))
            first, *rest = node.values
            if isinstance(first, ast.Constant):
                yield first.value
            elif rest and isinstance(rest[0], ast.Constant) and rest[0].value.startswith("_"):
                yield from (forge + rest[0].value for forge in ("github", "forgejo"))
        elif isinstance(node, ast.Constant) and id(node) not in skip and isinstance(node.value, str):
            yield node.value


def _source_codes() -> set[str]:
    codes: set[str] = set()
    for path in SOURCES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for text in _strings(tree):
            match = CODE.fullmatch(text.removeprefix("merge_guard_refused: "))
            if match:
                codes.add(match[1])
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _name(node.func) in REFUSALS and node.args:
                found = (WORD.fullmatch(text) for text in _strings(node.args[0]))
                codes.update(match[1] for match in found if match)
    # An action written in shell has no code after its prefix: the prefix is the code.
    for path in sorted((ROOT / "actions").glob("*/action.yml")):
        # A shell step can write the line itself, with a code after the colon.
        for line in re.findall(r"(release_[a-z]+_refused)(?:: ([a-z]+(?:_[a-z0-9]+)+):)?",
                               path.read_text(encoding="utf-8")):
            codes.add(line[1] or line[0])  # the prefix is the code only without one
    return codes - NOT_A_CODE


def _table_codes() -> set[str]:
    codes: set[str] = set()
    for line in (ROOT / "docs" / "reasons.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("| `"):
            for token in re.findall(r"`([^`]+)`", line.split("|")[1]):
                match = WORD.fullmatch(token)
                if match:
                    codes.add(match[1])
    return codes


def test_github_api_failed_names_gh_auth_login() -> None:
    row = next(
        line
        for line in (ROOT / "docs" / "reasons.md").read_text().splitlines()
        if "`github_api_failed`" in line
    )
    assert "`gh auth login`" in row
    assert "On Forgejo" in row


def test_every_refusal_code_has_a_row():
    assert sorted(_source_codes() - _table_codes()) == [], "add a row to docs/reasons.md"


def test_no_row_names_a_code_that_the_source_does_not_publish():
    assert sorted(_table_codes() - _source_codes()) == []
