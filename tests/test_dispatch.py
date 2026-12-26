"""Synthetic Actions context and GitHub responses. No live dispatch."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from test_reviewed_head_engine import Edits, record, rest, strict
from test_runner import BASE, HEAD, OTHER, REVIEWER_ID, check, pull

from merge_guard import engine, policy
from merge_guard.forge import ApiError

BOT = {"type": "Bot", "id": 71}
RULE = replace(strict(), forge="github", request_sender_id=71, merge_workflow="merge-request.yml")


@pytest.fixture
def job(tmp_path, monkeypatch):
    path = tmp_path / "event.json"
    payload = {"repository": "o/r", "pull_request": 2, "expected_head": HEAD, "expected_base": BASE}
    event = {
        "action": "merge-request-v1",
        "client_payload": payload,
        "sender": BOT,
        "repository": {"full_name": "o/r", "default_branch": "main"},
    }
    path.write_text(json.dumps(event))
    for key, value in {
        "ACTIONS": "true",
        "REPOSITORY": "o/r",
        "EVENT_NAME": "repository_dispatch",
        "EVENT_PATH": str(path),
        "SHA": BASE,
        "WORKFLOW_SHA": BASE,
        "REF": "refs/heads/main",
        "WORKFLOW_REF": "o/r/.github/workflows/merge-request.yml@refs/heads/main",
        "REF_PROTECTED": "true",
        "ACTOR_ID": "71",
        "RUN_ID": "84",
        "RUN_NUMBER": "2",
        "RUN_ATTEMPT": "1",
    }.items():
        monkeypatch.setenv("GITHUB_" + key, value)
    current = {
        "id": 84,
        "run_number": 2,
        "run_attempt": 1,
        "status": "in_progress",
        "actor": BOT,
        "head_sha": BASE,
        "head_branch": "main",
        "event": "repository_dispatch",
        "display_title": f"PR 2 {HEAD}",
        "path": ".github/workflows/merge-request.yml",
        "created_at": datetime.now(UTC).isoformat(),
    }
    history = [current, dict(current, id=83, run_number=1, display_title=f"PR 1 {OTHER}")]
    api = Edits([{1: record()}], prs=[dict(pull(1, OTHER), merged=False), dict(pull(2), merged=False)])

    def runs(route):
        assert route == "actions/workflows/merge-request.yml/runs?per_page=100"
        return {"workflow_runs": history}

    api.request = runs
    api.history = history
    api.event = path
    return api


def run(api):
    return engine.run_merge(api, RULE, apply=True)


def test_a_request_does_not_merge_an_approval_from_before_the_base_change(job):
    job.base_changed_at = lambda number: "2026-11-11T07:30:30Z"
    [decision] = run(job)
    assert (decision["reason"], job.merged) == ("approval_before_base_change", [])


def test_a_request_does_not_merge_a_pull_request_from_a_fork(job):
    job.prs[1]["head"]["repo"] = {"full_name": "someone/r"}
    [decision] = run(job)
    assert (decision["eligible"], decision["reason"], job.merged) == (False, "pull_request_from_fork", [])


def test_first_delivery_only_merges_requested_head(job):
    read = job.pull
    def target_only(number):
        assert number == 2
        return read(number)

    job.pull = target_only
    job.closing = [9]
    job.issues = {9: {"state": "open"}}
    assert run(job) == [{"number": 2, "head": HEAD, "eligible": True, "merged": True, "reason": "eligible"}]
    assert job.merged == [(2, HEAD)] and not job.closed
    assert not engine.trusted_context(strict(), "merge")


@pytest.mark.parametrize(
    "key,value",
    [
        ("EVENT_NAME", "schedule"),
        ("EVENT_NAME", "workflow_run"),
        ("ACTOR_ID", "72"),
        ("RUN_ATTEMPT", "2"),
        ("SHA", OTHER),
        ("WORKFLOW_SHA", OTHER),
        ("REF_PROTECTED", "false"),
        ("WORKFLOW_REF", "other"),
        ("RUN_ID", "99"),
    ],
)
def test_wrong_context(job, monkeypatch, key, value):
    monkeypatch.setenv("GITHUB_" + key, value)
    with pytest.raises(ApiError, match="request_"):
        run(job)
    assert not job.merged


@pytest.mark.parametrize(
    "event,body",
    [
        ({"sender": dict(BOT, type="User")}, {}),
        ({"sender": dict(BOT, id=72)}, {}),
        ({"action": "other"}, {}),
        ({}, {"repository": "o/other"}),
        ({}, {"pull_request": True}),
        ({}, {"sender": BOT}),
        ({}, {"expected_head": HEAD.upper()}),
        ({}, {"expected_base": OTHER}),
    ],
)
def test_event_refusals(job, event, body):
    data = json.loads(job.event.read_text())
    data.update(event)
    data["client_payload"].update(body)
    job.event.write_text(json.dumps(data))
    with pytest.raises(ApiError, match="request_"):
        run(job)
    assert not job.merged


@pytest.mark.parametrize(
    "change",
    [
        {"actor": dict(BOT, id=72)},
        {"run_attempt": 2},
        {"display_title": "other"},
        {"created_at": "2000-01-01T00:00:00Z"},
        {"status": "completed"},
        {"head_sha": OTHER},
        {"run_number": 3},
    ],
)
def test_run_evidence(job, change):
    job.history[0].update(change)
    with pytest.raises(ApiError, match="request_"):
        run(job)
    assert not job.merged


def test_prior_refusal_or_gap_is_not_permission(job):
    job.history[1].update(display_title=f"PR 2 {HEAD}", conclusion="failure")
    with pytest.raises(ApiError, match="request_duplicate"):
        run(job)
    job.history.pop()
    with pytest.raises(ApiError, match="request_history_unproven"):
        run(job)
    assert not job.merged


@pytest.mark.parametrize(
    "case",
    [
        "draft",
        "moved",
        "closed",
        "shared",
        "withdrawn",
        "unknown",
        "missing",
        "failed",
        "pending",
        "veto",
        "edited",
        "renamed",
    ],
)
def test_no_fallthrough(job, case):
    if case == "draft":
        job.prs[1]["draft"] = True
    if case == "moved":
        job.prs[1]["head"]["sha"] = OTHER
    if case == "closed":
        job.prs[1]["state"] = "closed"
    if case == "shared":
        job.prs[0]["head"]["sha"] = HEAD
    if case in ("withdrawn", "veto"):
        job.reviews_by[2] = [rest(1, "DISMISSED" if case == "withdrawn" else "CHANGES_REQUESTED")]
    if case == "edited":
        job.answers = [{1: record(edited="2026-01-01T00:00:00Z")}]
    if case in ("failed", "pending", "missing"):
        job.check_runs = lambda sha: [] if case == "missing" else [dict(check(), conclusion=case)]
    if case in ("unknown", "renamed"):
        diff = job.compare(BASE, HEAD)
        diff["files"][0].update(status="renamed", previous_filename="scripts/check.py")
        if case == "unknown":
            diff["files"][0].pop("previous_filename")
        job.compare = lambda base, head: diff
    if case in ("draft", "moved", "closed", "shared"):
        with pytest.raises(ApiError, match="request_target_"):
            run(job)
    else:
        assert not run(job)[0]["eligible"]
    assert not job.merged


def test_read_failure_and_veto_after_collection(job):
    def unreadable(sha):
        raise ApiError("github_api_failed")

    job.check_runs = unreadable
    with pytest.raises(ApiError, match="github_api_failed"):
        run(job)
    job.check_runs = lambda sha: [check()]
    reviews = iter([[rest(1)], [rest(1), rest(2, "CHANGES_REQUESTED", maintainer=True)]])
    job.reviews = lambda number: next(reviews)
    job.request = lambda route: ({"workflow_runs": job.history} if route.startswith("actions/")
                                 else job.permission)
    assert run(job)[0]["reason"] == "changes_requested"
    assert not job.merged


def test_an_answer_for_another_pull_request_keeps_the_code_of_a_request(job):
    job.pull = lambda number: {**job.prs[1], "number": 9}
    with pytest.raises(ApiError, match="^request_target_changed$"):
        run(job)
    assert not job.merged


def test_last_read_and_uncertain_write(job):
    heads = iter([BASE, OTHER])
    job.branch_head = lambda branch: next(heads)
    with pytest.raises(ApiError, match="request_target_changed"):
        run(job)
    assert not job.merged
    job.branch_head = lambda branch: BASE

    def lost(number, head, title, message):
        job.merged.append((number, head))
        raise ApiError("github_transport_unavailable")

    job.merge = lost
    with pytest.raises(ApiError, match="github_transport_unavailable"):
        run(job)
    assert job.merged == [(2, HEAD)]


def test_a_request_sends_the_text_that_its_decision_read(job):
    title, seen = "docs: explain the limits", []
    read = job.pull

    def edited_after_the_decision(number):
        seen.append(number)
        # Collected, decided, and then confirmed just before the write.
        body = "Decided.\nCo-authored-by: A <a@example.com>" if len(seen) < 3 else "Edited."
        return {**read(number), "title": title, "body": body}

    job.pull = edited_after_the_decision
    assert run(job)[0]["merged"] is True
    assert (len(seen), job.texts) == (3, [(f"{title} (#2)", "Decided.")])


def test_a_request_with_an_unusable_text_writes_nothing(job):
    job.prs[1]["title"] = " "
    assert run(job)[0]["reason"] == "pull_text_unusable"
    assert not job.merged


def test_a_request_reports_a_merge_that_landed_behind_a_lost_reply(job):
    def lost(number, head, title, message):
        job.merged.append((number, head))
        job.prs[1].update(merged=True, state="closed")
        raise ApiError("github_transport_unavailable")

    job.merge = lost
    assert run(job) == [{"number": 2, "head": HEAD, "eligible": True, "merged": True,
                         "reason": "eligible", "merge_error": "github_transport_unavailable"}]
    assert job.merged == [(2, HEAD)] and not job.closed


def test_policy_and_workflow():
    data = {
        "repository": {"name": "o/r", "base_branch": "main", "forge": "github"},
        "review": {
            "reviewer_id": REVIEWER_ID,
            "reviewer_login": "reviewer[bot]",
            "required_checks": ["checks"],
            "carry_unchanged_diff": False,
            "require_reviewed_head": True,
            "request_sender_id": 71,
            "merge_workflow": "merge-request.yml",
        },
        "paths": {"ordinary": ["README.md"]},
    }
    assert policy.load_policy(data) == RULE
    for sender in (True, 0, "71", REVIEWER_ID, 41898282):
        with pytest.raises(policy.Unusable, match="policy_request_sender_invalid"):
            policy.load_policy(dict(data, review=dict(data["review"], request_sender_id=sender)))
    for section, change in [
        ("paths", {"dependency_update_exemption": True}),
        ("review", {"require_reviewed_head": False}),
        ("repository", {"forge": "forgejo"}),
    ]:
        with pytest.raises(policy.Unusable, match="policy_request_requires_strict_github"):
            policy.load_policy({**data, section: {**data[section], **change}})
    flow = yaml.safe_load((Path(__file__).parents[1] / "examples/request.yml").read_text())
    assert flow[True] == {"repository_dispatch": {"types": ["merge-request-v1"]}}
    assert (
        flow["run-name"]
        == "PR ${{ github.event.client_payload.pull_request }} ${{ github.event.client_payload.expected_head }}"
    )
    checkout, gate = flow["jobs"]["merge"]["steps"]
    assert checkout["with"] == {"ref": "${{ github.sha }}", "persist-credentials": False}
    assert gate["with"] == {"mode": "merge"}


MASTER = replace(RULE, base_branch="master")


@pytest.fixture
def master(job, monkeypatch):
    """The same request in a repository whose default branch is `master`."""
    monkeypatch.setenv("GITHUB_REF", "refs/heads/master")
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", "o/r/.github/workflows/merge-request.yml@refs/heads/master")
    data = json.loads(job.event.read_text())
    data["repository"]["default_branch"] = "master"
    job.event.write_text(json.dumps(data))
    for item in job.history:
        item["head_branch"] = "master"
    for item in job.prs:
        item["base"] = dict(item["base"], ref="master")
    job.branch_head = lambda branch: {"master": BASE}.get(branch, OTHER)
    return job


def test_a_request_merges_into_a_base_branch_that_is_not_main(master):
    [decision] = engine.run_merge(master, MASTER, apply=True)
    assert (decision["reason"], master.merged) == ("eligible", [(2, HEAD)])


def test_a_request_refuses_another_default_branch(master):
    data = json.loads(master.event.read_text())
    data["repository"]["default_branch"] = "main"
    master.event.write_text(json.dumps(data))
    with pytest.raises(ApiError, match="^request_source_refused$"):
        engine.run_merge(master, MASTER, apply=True)
    assert not master.merged


def test_a_request_refuses_a_run_from_another_branch(master):
    master.history[1]["head_branch"] = "main"
    with pytest.raises(ApiError, match="^request_history_unproven$"):
        engine.run_merge(master, MASTER, apply=True)
    assert not master.merged


def test_a_request_refuses_another_ref(master, monkeypatch):
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    with pytest.raises(ApiError, match="^request_context_required$"):
        engine.run_merge(master, MASTER, apply=True)
    assert not master.merged
