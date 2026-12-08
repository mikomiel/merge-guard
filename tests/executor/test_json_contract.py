"""The key sets of the `--json` document of an automerge pass, pinned as literals.

`main(["--automerge", "--json"])` is driven as the other executor tests drive it, with the same fakes,
for a pass that merges, a pass that parks and a pass that skips. In each case the key set of the document
and of the first row of every list in it must equal a literal, so a key that is added or dropped shows as a
difference. A field that a later change adds goes into the one literal of the row that carries it.
"""

from __future__ import annotations

import json

from merge_open_prs_fixtures import (
    FakeDeployGuard,
    FakeGateApplication,
    _queue_inspect,
    merge_open_prs,
)

REPOSITORIES = ("core-repo", "docs-repo")

# An entry of `facts`. The decision that closes a train adds `members`.
FACTS = {"repository", "pr", "outcome", "head", "base", "mergeable", "review", "review_head", "ci", "ci_reason",
         "ci_head", "labels", "queue"}
MERGE = {
    "document": {"repositories", "executor_run", "ok", "facts"},
    "repository": {"repository", "results", "authority_integrity_failed", "elected", "queue_depth",
                   "head_wait_s", "park_wait_s"},
    "results": {"pr", "outcome"},
    "elected": {"pr", "tier"},
}
PARK = {
    "document": {"repositories", "executor_run", "ok", "facts"},
    "repository": {"repository", "results", "authority_integrity_failed", "elected", "queue_depth",
                   "head_wait_s", "park_wait_s"},
    "results": {"pr", "outcome", "reason"},
    "elected": {"pr", "tier"},
}
# A skipped pass has no `results` or `elected` list. Its `reason` and `deploy` are the fields of the
# deploy guard, passed through; the pass itself adds `repository` and `skipped`.
SKIP = {
    "document": {"repositories", "executor_run", "ok", "facts"},
    "repository": {"repository", "skipped", "reason", "deploy"},
}


def _print_json(monkeypatch, tmp_path, capsys, application, guard=None):
    """The document that an automerge pass over two repositories prints with `--json`."""
    repositories = {name: merge_open_prs.Repository(name, tmp_path / name, "forgejo", f"acme/{name}")
                    for name in REPOSITORIES}
    monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: repositories)
    monkeypatch.setattr(merge_open_prs, "operations_factory", lambda: application)
    if guard is not None:
        monkeypatch.setattr(merge_open_prs, "deploy_guard", guard)
    assert merge_open_prs.main(["--automerge", "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def _shapes(document):
    """Key sets of the document, of its first repository row, and of the first row of each list in that row."""
    repository = document["repositories"][0]
    rows = {"document": document, "repository": repository}
    rows.update({name: value[0] for name, value in repository.items()
                 if isinstance(value, list) and value and isinstance(value[0], dict)})
    return {name: set(row) for name, row in rows.items()}


def test_a_pass_that_merges_prints_exactly_these_keys(monkeypatch, tmp_path, capsys):
    application = FakeGateApplication({"core-repo": [42], "docs-repo": []})
    document = _print_json(monkeypatch, tmp_path, capsys, application)
    assert any(call[:3] == ("merge", "core-repo", 42) for call in application.calls)
    assert _shapes(document) == MERGE


def test_a_pass_that_parks_prints_exactly_these_keys(monkeypatch, tmp_path, capsys):
    application = FakeGateApplication({"core-repo": [1], "docs-repo": []}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(review="not_approved"),
        ("review", "core-repo", 1): {"ok": True, "verdict": "CHANGES_REQUIRED"},
    })
    document = _print_json(monkeypatch, tmp_path, capsys, application)
    queue = merge_open_prs.QueueStore(repositories=list(REPOSITORIES)).read()
    assert set(queue["repositories"]["core-repo"]["parked"]) == {"1"}
    assert _shapes(document) == PARK


def test_a_pass_that_skips_prints_exactly_these_keys(monkeypatch, tmp_path, capsys):
    application = FakeGateApplication({name: [] for name in REPOSITORIES})
    guard = FakeDeployGuard(fields={"reason": "DEPLOY_IN_PROGRESS", "deploy": {"plan_id": "0123abcd"}})
    document = _print_json(monkeypatch, tmp_path, capsys, application, guard)
    assert not any(call[0] in {"inspect", "review", "merge", "refresh"} for call in application.calls)
    assert _shapes(document) == SKIP


def test_an_entry_of_the_facts_holds_exactly_these_keys(monkeypatch, tmp_path, capsys):
    application = FakeGateApplication({"core-repo": [42], "docs-repo": []})
    document = _print_json(monkeypatch, tmp_path, capsys, application)
    assert [set(entry) for entry in document["facts"]] == [FACTS]
