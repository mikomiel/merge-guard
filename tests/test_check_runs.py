"""Which check runs of one head count when several runs share a name."""

from __future__ import annotations

import pytest

from merge_guard import policy as mg
from merge_guard.forge import ApiError
from merge_guard.github import GitHub

HEAD = "a" * 40
CI, OTHER = 701, 702
GATE = [{"id": 1, "context": "review", "state": "success",
         "creator": {"login": "github-actions[bot]", "type": "Bot"}}]
GREEN = (True, "checks_green")
RED = (False, "required_check_not_success")


def policy():
    return mg.load_policy({
        "repository": {"name": "o/r", "base_branch": "main"},
        "review": {"reviewer_id": 1, "reviewer_login": "r[bot]", "required_checks": ["checks"]},
    })


def check(rid, suite, conclusion="success", name="checks", app=mg.ACTIONS_APP_ID):
    return {"id": rid, "name": name, "head_sha": HEAD, "app": {"id": app},
            "check_suite": {"id": suite} if suite else None,
            "status": "completed" if conclusion else "in_progress", "conclusion": conclusion}


def decide(runs, workflows=None):
    """The verdict on ``runs``, and the paths the adapter read for it.

    ``workflows`` maps a check suite to its workflow, or is the list of raw pages
    that the forge answers. Without it the read of the workflow runs fails.
    """
    api, asked = GitHub(policy()), []

    def request(path, method="GET", body=None):
        asked.append(path.partition("?")[0])
        if path.startswith("commits/"):
            # The policy relies on it: GitHub then leaves out the older attempts.
            assert path.startswith(f"{CHECK_RUNS}?filter=latest&")
            return {"total_count": len(runs), "check_runs": runs}
        if workflows is None:
            raise ApiError("github_api_failed")
        page = asked.count("actions/runs")
        assert path == f"actions/runs?head_sha={HEAD}&per_page=100&page={page}"
        if isinstance(workflows, list):
            return workflows[page - 1]
        return {"total_count": len(workflows), "workflow_runs": [
            {"check_suite_id": suite, "workflow_id": workflow}
            for suite, workflow in workflows.items()]}

    api.request = request
    return mg.checks_green(api.check_runs(HEAD), GATE, HEAD, policy()), asked


CHECK_RUNS = f"commits/{HEAD}/check-runs"
BOTH_READS = [CHECK_RUNS, "actions/runs"]


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", "neutral", None])
@pytest.mark.parametrize("newer", [CI, OTHER])
def test_a_required_name_must_pass_in_every_workflow_that_has_it(conclusion, newer):
    older = OTHER if newer == CI else CI
    runs = [check(1, 11, conclusion), check(2, 12)]
    assert decide(runs, {11: older, 12: newer}) == (RED, BOTH_READS)
    assert decide([check(1, 11), check(2, 12, conclusion)], {11: older, 12: newer})[0] == RED


def test_an_additional_name_must_not_be_red_in_any_workflow():
    runs = [check(1, 10), check(2, 11, "failure", "lint"), check(3, 12, "success", "lint")]
    assert decide(runs, {11: CI, 12: OTHER})[0] == (False, "additional_check_not_green")
    assert decide(runs, {11: CI, 12: CI})[0] == GREEN


def test_the_newest_run_of_one_workflow_replaces_its_older_runs():
    assert decide([check(1, 11, "failure"), check(2, 12)], {11: CI, 12: CI}) == (GREEN, BOTH_READS)
    assert decide([check(1, 11), check(2, 12, "failure")], {11: CI, 12: CI})[0] == RED
    assert decide([check(1, 11), check(2, 12, None)], {11: CI, 12: CI})[0] == RED


@pytest.mark.parametrize("workflows", [None, {}, {11: CI}, {12: CI}, {11: "x", 12: "x"}])
def test_an_unknown_workflow_keeps_an_older_red_run(workflows):
    assert decide([check(1, 11, "failure"), check(2, 12)], workflows) == (RED, BOTH_READS)


def test_the_id_decides_which_run_is_newer_and_not_the_order_of_the_list():
    for runs, verdict in (([check(1, 11, "failure"), check(2, 12)], GREEN),
                          ([check(1, 11), check(2, 12, "failure")], RED)):
        assert decide(runs, {11: CI, 12: CI})[0] == verdict
        assert decide(runs[::-1], {11: CI, 12: CI})[0] == verdict


@pytest.mark.parametrize("answer", [
    [], None, {}, {"workflow_runs": None}, {"workflow_runs": [None]}, {"workflow_runs": [{}]},
])
def test_an_unusable_answer_leaves_the_workflow_unknown(answer):
    assert decide([check(1, 11, "failure"), check(2, 12)], [answer]) == (RED, BOTH_READS)


def test_the_workflow_runs_are_read_to_the_last_page():
    first = [{"check_suite_id": suite, "workflow_id": CI} for suite in range(100, 200)]
    last = [{"check_suite_id": suite, "workflow_id": CI} for suite in (11, 12)]
    pages = [{"workflow_runs": first}, {"workflow_runs": last}]
    assert decide([check(1, 11, "failure"), check(2, 12)], pages) == (
        GREEN, [*BOTH_READS, "actions/runs"])


def test_only_the_workflow_runs_name_the_workflow():
    runs = [{**check(1, 11, "failure"), "workflow_id": CI}, {**check(2, 12), "workflow_id": CI}]
    assert decide(runs) == (RED, BOTH_READS)


@pytest.mark.parametrize("suite", [None, {}, {"id": None}])
def test_a_run_without_a_check_suite_is_replaced_by_nothing(suite):
    older, newer = check(1, 11, "failure"), check(2, 11)
    older["check_suite"] = newer["check_suite"] = suite
    assert decide([older, newer]) == (RED, [CHECK_RUNS])
    assert decide([newer]) == (GREEN, [CHECK_RUNS])


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", None])
@pytest.mark.parametrize("order", [1, -1])
def test_every_job_of_one_name_in_a_workflow_run_counts(conclusion, order):
    # Two jobs of one attempt. The list holds no older attempt (filter=latest).
    for runs in ([check(1, 11, conclusion), check(2, 11)], [check(1, 11), check(2, 11, conclusion)]):
        assert decide(runs[::order]) == (RED, [CHECK_RUNS])
    assert decide([check(1, 11), check(2, 11)]) == (GREEN, [CHECK_RUNS])


@pytest.mark.parametrize("conclusion, verdict", [
    ("failure", (False, "additional_check_not_green")), ("skipped", GREEN), ("neutral", GREEN)])
def test_every_job_of_an_additional_name_counts(conclusion, verdict):
    runs = [check(1, 11), check(2, 11, conclusion, "lint"), check(3, 11, "success", "lint")]
    assert decide(runs)[0] == verdict


def test_a_newer_workflow_run_replaces_every_job_of_the_older_one():
    older = [check(1, 11, "failure"), check(2, 11)]
    workflows = {11: CI, 12: CI}
    assert decide([*older, check(3, 12), check(4, 12)], workflows) == (GREEN, BOTH_READS)
    assert decide([*older, check(3, 12, "failure"), check(4, 12)], workflows)[0] == RED
    assert decide([*older, check(3, 12), check(4, 12)], {11: OTHER, 12: CI})[0] == RED


@pytest.mark.parametrize("app", [mg.ACTIONS_APP_ID, 57789])
@pytest.mark.parametrize("conclusion", [
    "failure", "cancelled", "stale", "timed_out", "action_required", "startup_failure", None])
def test_an_additional_check_of_any_app_must_not_be_red_or_pending(app, conclusion):
    runs = [check(1, 11), check(2, 12, conclusion, "scan", app)]
    assert decide(runs)[0] == (False, "additional_check_not_green")


@pytest.mark.parametrize("state", ["pending", "failure", "error"])
def test_an_additional_status_must_be_a_success(state):
    def verdict(value):
        status = {"id": 2, "context": "external", "state": value}
        return mg.checks_green([check(1, 11)], [*GATE, status], HEAD, policy())

    assert verdict(state) == (False, "additional_status_not_green")
    assert verdict("success") == GREEN


def test_another_app_keeps_its_newest_run_of_a_name():
    runs = [check(1, 10), check(2, 20, "failure", "scan", 57789), check(3, 21, "neutral", "scan", 57789)]
    assert decide(runs) == (GREEN, [CHECK_RUNS])
    one_suite = [check(1, 10), check(2, 20, "failure", "scan", 57789), check(3, 20, "neutral", "scan", 57789)]
    assert decide(one_suite) == (GREEN, [CHECK_RUNS])


@pytest.mark.parametrize("runs", [
    [check(1, 11), check(2, 11, "failure", "lint")],
    [check(1, 11), check(2, 12), check(3, 13)],
    [check(1, 11, "failure"), check(2, 12, "success", "lint")],
], ids=["one suite", "one name in several green suites", "two names"])
def test_an_ordinary_head_costs_no_extra_read(runs):
    assert decide(runs)[1] == [CHECK_RUNS]


def test_a_missing_required_check_is_still_named():
    assert mg.missing_required_check([check(1, 11, "failure", "lint")], HEAD, policy()) == "checks"
    assert mg.missing_required_check([check(1, 11, "failure")], HEAD, policy()) is None


def test_a_run_of_another_app_is_not_the_required_check():
    runs = [check(1, 11, app=57789), check(2, 12, name="lint")]
    assert mg.missing_required_check(runs, HEAD, policy()) == "checks"
    assert decide(runs)[0] == (False, "required_check_run_missing")
