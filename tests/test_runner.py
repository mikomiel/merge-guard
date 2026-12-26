"""Runner behaviour: the ci-burst guards the port must keep."""

import subprocess
from dataclasses import replace

import pytest

from merge_guard import engine as runner
from merge_guard import policy as mg

HEAD = "a" * 40
BASE = "b" * 40
OTHER = "d" * 40
MERGE = "e" * 40
TITLE = "docs: explain the limits"
REVIEWER_ID = 42
COMMITTED_AT = "2026-11-11T07:29:06Z"


def policy():
    return mg.load_policy({
        "repository": {"name": "o/r", "base_branch": "main"},
        "review": {"reviewer_id": REVIEWER_ID, "reviewer_login": "reviewer[bot]",
                   "required_checks": ["checks"], "gate_context": "review"},
        "paths": {"ordinary": ["README.md"]},
    })


def review(state="APPROVED", commit=HEAD):
    return {"id": 1, "state": state, "commit_id": commit,
            "submitted_at": "2026-11-11T07:30:30Z",
            "user": {"id": REVIEWER_ID, "login": "reviewer[bot]", "type": "Bot"}}


def pull(number=1, head=HEAD, mergeable=True, draft=False, state="open", body=None):
    return {"number": number, "state": state, "draft": draft, "mergeable": mergeable,
            "mergeable_state": "clean" if mergeable else "dirty", "changed_files": 1,
            "base": {"ref": "main", "sha": BASE, "repo": {"full_name": "o/r"}},
            "head": {"sha": head, "repo": {"full_name": "o/r"}}, "title": TITLE, "body": body, "user": {"login": "author"}}


def check():
    return {"id": 1, "name": "checks", "head_sha": HEAD, "status": "completed",
            "conclusion": "success", "app": {"id": mg.ACTIONS_APP_ID}}


def status(state="success", description="approved_at_head", rid=1, login="github-actions[bot]"):
    return {"id": rid, "context": "review", "state": state, "description": description,
            "creator": {"login": login, "type": "Bot"}}


class Fake:
    def __init__(self, prs=None, reviews=None, fail_state=None, permission=None,
                 issues=None, close_fails=False, closing=None):
        self.prs = prs or [pull()]
        self.reviews_by = reviews or {}
        self.fail_state = fail_state
        self.permission = permission or {"user": {"id": 99}, "permission": "write"}
        self.published = []
        self.merged = []
        self.texts = []
        self.issues = issues if issues is not None else {}
        self.close_fails = close_fails
        self.closed = []
        self.closing = closing if closing is not None else []

    def pulls(self):
        return [{"number": pr["number"], "head": {"sha": pr["head"]["sha"]}} for pr in self.prs]

    def pull(self, number):
        return next(pr for pr in self.prs if pr["number"] == number)

    def reviews(self, number):
        return self.reviews_by.get(number, [self.reviews_by.get("default", [review()])][0])

    def base_changed_at(self, number):
        return None

    def check_runs(self, sha):
        return [check()]

    def statuses(self, sha):
        return [status()]

    def compare(self, base, head):
        return {"status": "ahead", "base_commit": {"sha": base},
                "merge_base_commit": {"sha": base},
                "commits": [{"sha": head, "commit": {"committer": {"date": COMMITTED_AT}}}],
                "files": [{"filename": "README.md", "status": "modified"}]}

    def commit_time(self, sha):
        return COMMITTED_AT

    def branch_head(self, branch):
        return BASE

    def request(self, path, method="GET", body=None):
        if path.startswith("collaborators/"):
            return self.permission
        if path.startswith("issues/"):
            number = int(path.split("/")[1])
            if number not in self.issues:
                raise runner.ApiError("issue_unreadable")
            return self.issues[number]
        raise AssertionError(path)

    def publish(self, sha, state, description):
        if self.fail_state == state:
            raise runner.ApiError("github_api_failed")
        self.published.append((sha, state, description))

    def merge(self, number, sha, title, message):
        self.merged.append((number, sha))
        self.texts.append((title, message))

    def closing_issues(self, number):
        return list(self.closing)

    def close_issue(self, number):
        if self.close_fails:
            raise runner.ApiError("issue_close_unproven")
        self.closed.append(number)
        self.issues[number]["state"] = "closed"


def test_merge_re_reads_each_pull_before_deciding():
    # The list entry carries only number and head; mergeability comes from pull().
    fake = Fake()
    decisions = runner.run_merge(fake, policy(), apply=True)
    assert decisions[0]["merged"] is True
    assert fake.merged == [(1, HEAD)]


def test_merge_refuses_when_the_re_read_entry_is_dirty():
    fake = Fake(prs=[pull(mergeable=False)])
    decisions = runner.run_merge(fake, policy(), apply=False)
    assert decisions[0]["eligible"] is False
    assert decisions[0]["reason"] == "mergeability_not_clean"


def test_a_closed_pull_during_collection_is_skipped():
    fake = Fake(prs=[pull(state="closed")])
    assert runner.run_merge(fake, policy(), apply=False) == []


def test_success_is_published_only_after_revocations():
    fake = Fake()
    runner.run_review(fake, policy(), apply=True, event_head=None)
    assert fake.published == [(HEAD, "success", "approved_at_head")]


def test_review_names_a_missing_required_check():
    class Missing(Fake):
        def check_runs(self, sha):
            return []

    fake = Missing()
    runner.run_review(fake, policy(), apply=True, event_head=None)
    assert fake.published == [(HEAD, "pending", "required_check_missing: checks")]


def test_an_unusable_check_snapshot_is_named_for_that_head_only():
    prs = [pull(1, HEAD), pull(2, OTHER)]
    fake = Fake(prs=prs, reviews={2: [review("APPROVED", commit=OTHER)],
                                  "default": [review()]})
    runner.run_review(fake, policy(), apply=True, event_head=None)
    # Fake.check_runs always answers about HEAD, so OTHER's snapshot is about a
    # different commit: only that head is degraded, HEAD still publishes success.
    assert sorted(fake.published) == sorted([
        (HEAD, "success", "approved_at_head"),
        (OTHER, "pending", "required_check_unknown: check_head_mismatch"),
    ])


def test_a_check_read_error_is_named_for_that_head_only():
    prs = [pull(1, HEAD), pull(2, OTHER)]

    class Unreadable(Fake):
        def check_runs(self, sha):
            if sha == OTHER:
                raise runner.ApiError("github_check_runs_incomplete")
            return [check()]

    fake = Unreadable(prs=prs, reviews={2: [review("APPROVED", commit=OTHER)],
                                       "default": [review()]})
    runner.run_review(fake, policy(), apply=True, event_head=None)
    assert sorted(fake.published) == sorted([
        (HEAD, "success", "approved_at_head"),
        (OTHER, "pending", "required_check_unknown: github_check_runs_incomplete"),
    ])


def test_merge_refuses_a_head_with_no_required_check_run():
    class Missing(Fake):
        def check_runs(self, sha):
            return []

    decisions = runner.run_merge(Missing(), policy(), apply=False)
    assert decisions[0]["eligible"] is False
    assert decisions[0]["reason"] == "required_check_run_missing"


def test_revocation_failure_publishes_no_success():
    prs = [pull(1, HEAD), pull(2, OTHER)]
    fake = Fake(prs=prs, reviews={2: [review("CHANGES_REQUESTED", commit=OTHER)],
                                  "default": [review()]},
                fail_state="failure")
    with pytest.raises(runner.ApiError):
        runner.run_review(fake, policy(), apply=True, event_head=None)
    assert fake.published == []


def test_changed_refs_revoke_every_head_they_touch():
    class Shifting(Fake):
        def __init__(self):
            super().__init__(prs=[pull(1, HEAD)])
            self.calls = 0

        def pull(self, number):
            self.calls += 1
            return pull(1, HEAD) if self.calls == 1 else pull(1, OTHER)  # refs moved

    fake = Shifting()
    runner.run_review(fake, policy(), apply=True, event_head=OTHER)
    assert sorted(fake.published) == sorted([
        (HEAD, "pending", "review_snapshot_refs_changed"),
        (OTHER, "pending", "review_snapshot_refs_changed"),
    ])


def test_pulls_are_filtered_to_the_base_branch():
    api = runner.GitHub(policy())
    seen = []

    def request(path, method="GET", body=None, jq=None):
        seen.append(path)
        return []

    api.request = request
    api.pulls()
    assert seen == ["pulls?state=open&base=main&per_page=100&page=1"]


@pytest.mark.parametrize("stdout", ["<html>maintenance</html>", "[" * 100_000,
                                    '{"id": ' + "9" * 5000 + "}"])
def test_a_github_body_that_cannot_be_parsed_is_refused(monkeypatch, stdout):
    # The second body nests deeper than the parser's recursion limit; the third
    # holds an integer longer than Python reads from a string.
    def run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(runner.ApiError, match="github_response_unreadable"):
        runner.GitHub(policy()).branch_head("main")


def test_check_runs_pagination_requires_a_stable_total():
    api = runner.GitHub(policy())
    pages = {1: {"total_count": 101, "check_runs": [check()] * 100},
             2: {"total_count": 101, "check_runs": [check()]}}
    api.request = lambda path, method="GET", body=None: pages[int(path.rsplit("page=", 1)[1])]
    assert len(api.check_runs(HEAD)) == 101


def test_check_runs_pagination_mismatch_is_an_error():
    api = runner.GitHub(policy())
    api.request = lambda path, method="GET", body=None: {"total_count": 5, "check_runs": [check()]}
    with pytest.raises(runner.ApiError):
        api.check_runs(HEAD)


def test_check_runs_requires_an_integer_total():
    api = runner.GitHub(policy())
    api.request = lambda path, method="GET", body=None: {"total_count": "1", "check_runs": []}
    with pytest.raises(runner.ApiError):
        api.check_runs(HEAD)


def test_commit_time_reads_the_commit_it_asked_for():
    api = runner.GitHub(policy())
    api.request = lambda path, method="GET", body=None: {
        "sha": HEAD, "commit": {"committer": {"date": COMMITTED_AT}}}
    assert api.commit_time(HEAD) == COMMITTED_AT

    # A response about another commit, or one with no committer date, is not a
    # timestamp for this head.
    api.request = lambda path, method="GET", body=None: {
        "sha": OTHER, "commit": {"committer": {"date": COMMITTED_AT}}}
    with pytest.raises(runner.ApiError):
        api.commit_time(HEAD)

    api.request = lambda path, method="GET", body=None: {"sha": HEAD, "commit": {}}
    with pytest.raises(runner.ApiError):
        api.commit_time(HEAD)


def test_publish_dedups_only_an_unchanged_bot_status():
    api = runner.GitHub(policy(), apply=True)
    posts = []
    statuses = [status(), status(rid=2, state="pending", description="other")]
    api.request = lambda path, method="GET", body=None: posts.append((method, path)) or statuses
    api.publish(HEAD, "success", "approved_at_head")
    # The highest id is "pending", so publishing success is required.
    assert [path for method, path in posts if method == "POST"]


def test_publish_skips_an_identical_official_status():
    api = runner.GitHub(policy(), apply=True)
    posts = []
    statuses = [status()]
    api.request = lambda path, method="GET", body=None: posts.append((method, path)) or statuses
    api.publish(HEAD, "success", "approved_at_head")
    assert [path for method, path in posts if method == "POST"] == []


def test_merge_postcondition_checks_the_put_and_the_re_read():
    api = runner.GitHub(policy(), apply=True)
    api.request = lambda path, method="GET", body=None: {"merged": True, "sha": MERGE}
    api.pull = lambda number: {"merged": True, "state": "closed",
                               "head": {"sha": HEAD}, "base": {"ref": "main"},
                               "merge_commit_sha": MERGE}
    api.merge(1, HEAD, "title", "")

    api.pull = lambda number: {"merged": True, "state": "closed",
                               "head": {"sha": HEAD}, "base": {"ref": "main"},
                               "merge_commit_sha": "f" * 40}
    with pytest.raises(runner.ApiError):
        api.merge(1, HEAD, "title", "")


def test_maintainer_ids_binds_the_permission_to_the_reviewer_id():
    api = Fake(permission={"user": {"id": 7}, "permission": "write"})
    human = {"id": 1, "state": "APPROVED", "commit_id": HEAD,
             "user": {"id": 99, "login": "owner", "type": "User"}}
    with pytest.raises(runner.ApiError):
        runner.maintainer_ids(api, [human], "author")
    assert runner.maintainer_ids(api, [review()], "author") == set()


def test_publish_republishes_when_the_official_status_was_not_from_the_bot():
    api = runner.GitHub(policy(), apply=True)
    posts = []
    statuses = [status(login="someone-else")]
    api.request = lambda path, method="GET", body=None: posts.append((method, path)) or statuses
    api.publish(HEAD, "success", "approved_at_head")
    assert [path for method, path in posts if method == "POST"]


def strict_policy():
    return mg.load_policy({
        "repository": {"name": "o/r", "base_branch": "main"},
        "review": {"reviewer_id": REVIEWER_ID, "reviewer_login": "reviewer[bot]",
                   "required_checks": ["checks"], "gate_context": "review",
                   "carry_unchanged_diff": False},
        "paths": {"ordinary": ["README.md"]},
    })


def test_review_rechecks_lifecycle_without_an_event_head():
    fake = Fake(prs=[pull(draft=True)])
    runner.run_review(fake, strict_policy(), apply=True, event_head=None)
    assert fake.published == [(HEAD, "pending", "pull_request_is_draft")]

    fake.prs = [pull()]
    runner.run_review(fake, strict_policy(), apply=True, event_head=None)
    assert fake.published[-1] == (HEAD, "success", "approved_at_head")

    # Closing between listing and collection leaves a known head to revoke.
    fake.prs = [pull(state="closed")]
    runner.run_review(fake, strict_policy(), apply=True, event_head=None)
    assert fake.published[-1] == (HEAD, "pending", "no_open_pull_carries_head")
    # Once omitted from the open list, the head is no longer available.
    fake.prs = []
    runner.run_review(fake, strict_policy(), apply=True, event_head=None)
    assert len(fake.published) == 3
    assert runner.run_merge(fake, strict_policy(), apply=False) == []

    # Reopen after withdrawal. The historical approval cannot authorize a merge.
    fake.prs = [pull()]
    fake.reviews_by = {1: [review("DISMISSED")]}
    runner.run_review(fake, strict_policy(), apply=True, event_head=None)
    assert fake.published[-1] == (HEAD, "pending", "current_head_approval_required")
    assert runner.run_merge(fake, strict_policy(), apply=False)[0]["eligible"] is False


def test_relay_revokes_an_edited_approval_when_attestation_is_required():
    class Edited(Fake):
        def review_edit_state(self, number):
            return {1: {"body": f"Reviewed-Head: {HEAD}", "last_edited_at": COMMITTED_AT}}

    fake = Edited()
    rule = replace(strict_policy(), require_reviewed_head=True)
    runner.run_review(fake, rule, apply=True, event_head=None)
    assert fake.published == [(HEAD, "pending", "reviewed_head_edited")]
    assert runner.run_merge(fake, rule, apply=False)[0]["eligible"] is False


def test_failed_ci_blocks_merge_even_with_a_current_review():
    class FailedCheck(Fake):
        def check_runs(self, sha):
            return [dict(check(), conclusion="failure")]

    fake = FailedCheck()
    runner.run_review(fake, strict_policy(), apply=True, event_head=None)
    assert fake.published == [(HEAD, "success", "approved_at_head")]
    decision = runner.run_merge(fake, strict_policy(), apply=False)[0]
    assert decision["eligible"] is False
    assert decision["reason"] == "required_check_not_success"


@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
def test_a_head_shared_by_two_pull_requests_gets_the_worst_verdict(order):
    approved, rejected = order
    reviews = {approved: [review()], rejected: [review("CHANGES_REQUESTED")]}
    fake = Fake(prs=[pull(1), pull(2)], reviews=reviews)
    runner.run_review(fake, policy(), apply=True, event_head=None)
    assert fake.published == [(HEAD, "failure", "changes_requested")]


WRITE_WORKFLOWS = {"review": "merge-guard-review.yml", "merge": "merge-guard-merge.yml"}
WRITE_EVENTS = {"review": {"workflow_run", "schedule", "pull_request_target"},
                "merge": {"workflow_run", "schedule"}}


def trusted(monkeypatch, mode, workflow, event="schedule", **changed):
    env = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "o/r", "GITHUB_REF": "refs/heads/main",
           "GITHUB_REF_PROTECTED": "true", "GITHUB_EVENT_NAME": event,
           "GITHUB_WORKFLOW_REF": f"o/r/.github/workflows/{workflow}@refs/heads/main", **changed}
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return runner.trusted_context(policy(), mode)


@pytest.mark.parametrize(("env_override", "expected"), [
    ({}, None),
    ({"GITHUB_ACTIONS": "false"}, "not_github_actions"),
    ({"GITHUB_REPOSITORY": "other/repo"}, "repository_mismatch"),
    ({"GITHUB_EVENT_NAME": "workflow_dispatch"}, "event_not_allowed"),
    ({"GITHUB_REF": "refs/heads/feature"}, "ref_mismatch"),
    ({"GITHUB_REF_PROTECTED": "false"}, "ref_not_protected"),
    ({"GITHUB_WORKFLOW_REF": "o/r/.github/workflows/wrong.yml@refs/heads/main"}, "workflow_ref_mismatch"),
])
def test_trusted_context_problem_reports_first_failing_check(monkeypatch, env_override, expected):
    assert trusted(monkeypatch, "review", "merge-guard-review.yml", **env_override) is (expected is None)
    assert runner.trusted_context_problem(policy(), "review") == expected


@pytest.mark.parametrize("mode", ["review", "merge"])
def test_a_write_needs_the_workflow_file_and_an_event_of_its_mode(monkeypatch, mode):
    events = {*WRITE_EVENTS["review"], "pull_request", "push", "workflow_dispatch",
              "repository_dispatch"}
    accepted = {(workflow, event) for workflow in WRITE_WORKFLOWS.values() for event in events
                if trusted(monkeypatch, mode, workflow, event)}
    assert accepted == {(WRITE_WORKFLOWS[mode], event) for event in WRITE_EVENTS[mode]}


@pytest.mark.parametrize("mode", ["review", "merge"])
@pytest.mark.parametrize(("name", "value"), [
    ("GITHUB_ACTIONS", "false"),
    ("GITHUB_REPOSITORY", "o/fork"),
    ("GITHUB_REF", "refs/heads/next"),
    ("GITHUB_REF_PROTECTED", "false"),
    ("GITHUB_WORKFLOW_REF", "o/r/.github/workflows/{}@refs/heads/next"),
])
def test_one_wrong_variable_refuses_a_write(monkeypatch, mode, name, value):
    workflow = WRITE_WORKFLOWS[mode]
    assert trusted(monkeypatch, mode, workflow)
    assert not trusted(monkeypatch, mode, workflow, **{name: value.format(workflow)})


def fork(number=1, head=HEAD):
    data = pull(number, head)
    data["head"]["repo"] = {"full_name": "someone/r"}
    return data


@pytest.mark.parametrize("apply", [True, False], ids=["applied", "dry run"])
def test_an_approved_documents_only_pull_request_from_a_fork_is_not_merged(apply):
    fake = Fake(prs=[fork()])
    assert runner.run_merge(fake, policy(), apply=apply) == [
        {"number": 1, "head": HEAD, "eligible": False, "merged": False,
         "reason": "pull_request_from_fork"}]
    assert fake.merged == []


def test_an_approval_still_makes_the_review_status_of_a_fork_a_success():
    fake = Fake(prs=[fork()])
    runner.run_review(fake, policy(), apply=True, event_head=None)
    assert fake.published == [(HEAD, "success", "approved_at_head")]
