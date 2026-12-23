"""The merge workflow runs once per gate publication, not once per prerequisite.

`checks` beside `merge-guard review` in the same `workflow_run` list evaluated
every head twice: the CI-triggered run always finished before the gate had
published, so it could not see a review that arrived after CI (issue #23). The
review workflow is itself triggered by CI and by the review relay, so the single
trigger keeps both paths and the "merge runs when the gate publishes" property
that `docs/trusted-relay.md` owns.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

RELAY_PULL_REQUEST_TYPES = [
    "opened",
    "reopened",
    "synchronize",
    "ready_for_review",
    "converted_to_draft",
    "closed",
    "edited",
]
RELAY_REVIEW_TYPES = ["submitted", "edited", "dismissed"]


def _load(path: Path) -> dict:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _triggers(path: Path) -> dict:
    document = _load(path)
    # PyYAML resolves the YAML 1.1 boolean spelling of ``on`` to True.
    value = document.get("on", document.get(True))
    assert isinstance(value, dict), f"{path} must declare a mapping of triggers"
    return value


def _workflow(name: str) -> Path:
    return ROOT / name


def test_the_merge_workflow_has_one_prerequisite_trigger():
    triggers = _triggers(_workflow(".github/workflows/merge-guard-merge.yml"))
    assert triggers["workflow_run"] == {
        "workflows": ["merge-guard review"],
        "types": ["completed"],
    }
    assert triggers["schedule"] == [{"cron": "17 * * * *"}]


def test_the_example_teaches_the_same_single_trigger():
    triggers = _triggers(_workflow("examples/merge.yml"))
    assert triggers["workflow_run"] == {
        "workflows": ["merge-guard review"],
        "types": ["completed"],
    }


def test_no_workflow_uses_pull_request_target():
    paths = sorted((ROOT / ".github" / "workflows").glob("*.y*ml")) + sorted(
        (ROOT / "examples").glob("*.y*ml")
    )
    assert paths
    for path in paths:
        assert "pull_request_target" not in _triggers(path), path


@pytest.mark.parametrize(
    "path",
    [".github/workflows/review-relay.yml", "examples/review-relay.yml"],
)
def test_review_relay_is_zero_permission_and_covers_all_transitions(path):
    document = _load(_workflow(path))
    assert document["name"] == "review relay"
    assert document["permissions"] == {}
    triggers = _triggers(_workflow(path))
    assert triggers == {
        "pull_request": {"branches": ["main"], "types": RELAY_PULL_REQUEST_TYPES},
        "pull_request_review": {"types": RELAY_REVIEW_TYPES},
    }
    assert document["jobs"] == {"relay": {
        "if": "github.event_name != 'pull_request' || github.event.action != 'edited'"
              " || github.event.changes.base",
        "runs-on": "ubuntu-24.04",
        "timeout-minutes": 5,
        "steps": [{"run": 'echo "Pull request or review event received"'}],
    }}
    assert "env" not in document and "defaults" not in document


@pytest.mark.parametrize(
    "path, ci_workflow",
    [
        (".github/workflows/merge-guard-review.yml", "checks"),
        ("examples/review.yml", "CI"),
    ],
)
def test_review_workflow_uses_trusted_workflow_run_and_default_branch_checkout(
    path, ci_workflow
):
    document = _load(_workflow(path))
    triggers = _triggers(_workflow(path))
    assert triggers["workflow_run"] == {
        "workflows": [ci_workflow, "review relay"],
        "types": ["completed"],
    }
    assert set(triggers) == {"workflow_run", "schedule"}
    assert triggers["schedule"] == [{"cron": "*/5 * * * *"}]
    assert document["permissions"] == {
        "contents": "read",
        "pull-requests": "read",
        "checks": "read",
        "statuses": "write",
    }
    job = document["jobs"]["gate"]
    assert set(document["jobs"]) == {"gate"}
    assert "if" not in job and "permissions" not in job
    checkout, guard = job["steps"]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"] == {
        "ref": "${{ github.event.repository.default_branch }}",
        "persist-credentials": False,
    }
    assert guard["uses"].startswith("mikomiel/merge-guard@")
    assert guard["with"] == {"mode": "review", "token": "${{ github.token }}"}
    assert "EVENT_HEAD" not in _workflow(path).read_text(encoding="utf-8")
