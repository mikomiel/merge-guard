"""Acceptance cases from issue #2 plus the guards the second review asked for."""

import tomllib
from pathlib import Path

import pytest

from merge_guard import policy as mg

HEAD = "a" * 40
BASE = "b" * 40
OLD = "c" * 40
REVIEWER_ID = 42
# The head commits at 07:29:06Z and the reviewer approves it a minute later.
HEAD_COMMITTED_AT = "2026-11-11T07:29:06Z"
REVIEW_SUBMITTED_AT = "2026-11-11T07:30:30Z"


def make_policy(**overrides):
    data = {
        "repository": {"name": "o/r", "base_branch": "main"},
        "review": {
            "reviewer_id": REVIEWER_ID,
            "reviewer_login": "reviewer[bot]",
            "reviewer_type": "Bot",
            "required_checks": ["checks"],
            "gate_context": "review",
        },
        "paths": {"ordinary": ["README.md", "docs/**"]},
    }
    for key, value in overrides.items():
        data[key].update(value)
    return mg.load_policy(data)


def review(state, commit=HEAD, login="reviewer[bot]", kind="Bot", rid=1, user_id=REVIEWER_ID,
           submitted_at=REVIEW_SUBMITTED_AT):
    return {"id": rid, "state": state, "commit_id": commit, "submitted_at": submitted_at,
            "user": {"id": user_id, "login": login, "type": kind}}


def run(name="checks", sha=HEAD, conclusion="success", rid=1):
    return {"id": rid, "name": name, "head_sha": sha, "status": "completed",
            "conclusion": conclusion, "app": {"id": mg.ACTIONS_APP_ID}}


def gate_status(state="success", login="github-actions[bot]", kind="Bot", rid=1):
    return {"id": rid, "context": "review", "state": state,
            "creator": {"login": login, "type": kind}}


def comparison(files, sha=BASE, head_committed_at=HEAD_COMMITTED_AT):
    return {"status": "ahead", "base_commit": {"sha": sha}, "merge_base_commit": {"sha": sha},
            "commits": [{"sha": HEAD, "commit": {"committer": {"date": head_committed_at}}}],
            "files": [{"filename": f, "status": "modified"} if isinstance(f, str) else f
                      for f in files]}


def pull(**over):
    data = {
        "number": 1, "state": "open", "draft": False, "mergeable": True,
        "mergeable_state": "clean", "changed_files": 1,
        "base": {"ref": "main", "sha": BASE, "repo": {"full_name": "o/r"}},
        "head": {"sha": HEAD, "repo": {"full_name": "o/r"}}, "title": "docs: explain the limits", "body": None,
        "user": {"login": "author"},
    }
    data.update(over)
    return data


def decide(policy=None, pr=None, reviews=None, runs=None, statuses=None, files=None,
           maintainers=(), head_committed_at=HEAD_COMMITTED_AT, comparison_data=None):
    policy = policy or make_policy()
    return mg.merge_decision(
        pr or pull(),
        reviews if reviews is not None else [review("APPROVED")],
        runs if runs is not None else [run()],
        statuses if statuses is not None else [gate_status()],
        comparison_data if comparison_data is not None else comparison(
            files or ["README.md"], head_committed_at=head_committed_at),
        set(maintainers), policy)


def test_draft_pull_request_is_not_eligible():
    assert decide(pr=pull(draft=True)) == (False, "pull_not_ready")


def test_rename_is_judged_on_both_sides():
    rename = {"filename": "docs/guide.md", "status": "renamed",
              "previous_filename": ".github/workflows/x.yml"}
    assert decide(pr=pull(changed_files=1), files=[rename]) == (False, "sensitive_paths")


@pytest.mark.parametrize("source", [{}, {"previous_filename": None}, {"previous_filename": ""}])
def test_a_rename_that_does_not_name_its_old_path_is_refused(source):
    # The old path could be a workflow, and the new path alone does not show it.
    rename = {"filename": "docs/guide.md", "status": "renamed", **source}
    assert decide(pr=pull(changed_files=1), files=[rename]) == (False, "invalid_changed_path")


@pytest.mark.parametrize("status", [{}, {"status": None}, {"status": ""}, {"status": "moved"},
                                    {"status": "Renamed"}, {"status": ["renamed"]}])
def test_a_changed_file_without_a_documented_status_is_refused(status):
    # The record could be a rename that names no old path.
    item = {"filename": "docs/guide.md", **status}
    assert decide(pr=pull(changed_files=1), files=[item]) == (False, "invalid_changed_path")


def test_a_rename_between_ordinary_paths_is_eligible():
    rename = {"filename": "docs/b.md", "status": "renamed", "previous_filename": "docs/a.md"}
    assert decide(pr=pull(changed_files=1), files=[rename]) == (True, "eligible")


def test_a_copy_is_judged_on_its_new_path():
    # A copy leaves its source unchanged, and Forgejo names no source for one.
    copy = {"filename": "docs/ci.yml", "status": "copied"}
    assert decide(pr=pull(changed_files=1), files=[copy]) == (True, "eligible")


def test_status_from_untrusted_creator_blocks():
    assert decide(statuses=[gate_status(login="someone", kind="User")]) == (
        False, "untrusted_review_status")


def test_stale_head_check_blocks():
    assert decide(runs=[run(sha=OLD)]) == (False, "check_head_mismatch")


def test_a_blocked_head_names_a_missing_required_run():
    blocked = pull()
    blocked["mergeable_state"] = "blocked"
    assert decide(pr=blocked, runs=[]) == (False, "required_check_run_missing")


def test_a_blocked_green_head_is_still_mergeability_not_clean():
    blocked = pull()
    blocked["mergeable_state"] = "blocked"
    assert decide(pr=blocked) == (False, "mergeability_not_clean")


def test_approval_on_an_older_head_does_not_count():
    assert decide(reviews=[review("APPROVED", commit=OLD)]) == (
        False, "current_head_approval_required")


def test_lock_file_only_change_is_sensitive_by_default():
    assert decide(pr=pull(changed_files=1), files=["requirements-dev.txt"]) == (
        False, "sensitive_paths")


def test_lock_file_only_change_needs_the_exemption():
    policy = make_policy(paths={"dependency_update_exemption": True})
    assert decide(policy=policy, pr=pull(changed_files=1), files=["uv.lock"]) == (
        True, "eligible_dependency_update")


@pytest.mark.parametrize("files", [
    ["requirements.txt", "deploy.py"], ["deploy.py", "requirements.txt"],
    # This file holds build settings as well as pins.
    ["pyproject.toml"],
])
def test_the_exemption_covers_only_a_change_of_nothing_but_pins(files):
    policy = make_policy(paths={"dependency_update_exemption": True})
    assert decide(policy=policy, pr=pull(changed_files=len(files)), files=files) == (
        False, "sensitive_paths")


def test_nested_manifest_is_not_a_dependency_update():
    policy = make_policy(paths={"dependency_update_exemption": True})
    assert decide(policy=policy, pr=pull(changed_files=1), files=["tools/uv.lock"]) == (
        False, "sensitive_paths")


def test_approval_after_ci_is_eligible():
    assert decide() == (True, "eligible")


def test_a_review_whose_commit_is_gone_approves_no_head():
    gone = review("APPROVED", commit=None)
    assert decide(reviews=[gone]) == (False, "current_head_approval_required")
    for state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
        older = review(state, commit=None)
        assert decide(reviews=[older, review("APPROVED", rid=2)]) == (True, "eligible")


def test_a_change_request_whose_commit_is_gone_still_blocks():
    veto = review("CHANGES_REQUESTED", commit=None, login="owner", kind="User", user_id=99)
    assert decide(reviews=[review("APPROVED", rid=2), veto], maintainers=[99]) == (
        False, "changes_requested")
    assert decide(reviews=[review("APPROVED"), review("CHANGES_REQUESTED", commit=None, rid=2)]) == (
        False, "changes_requested")


@pytest.mark.parametrize("commit", ["", "invalid", HEAD[:12], HEAD.upper(), 0, False, [], {}])
def test_a_malformed_review_commit_is_refused(commit):
    reviews = [review("APPROVED", commit=commit), review("APPROVED", rid=2)]
    assert decide(reviews=reviews) == (False, "invalid_review_commit")


def test_a_review_without_a_commit_field_is_refused():
    incomplete = review("APPROVED")
    del incomplete["commit_id"]
    assert decide(reviews=[incomplete]) == (False, "invalid_review_commit")


def test_author_review_is_ignored():
    assert decide(reviews=[review("APPROVED", login="author", kind="User", user_id=7)]) == (
        False, "current_head_approval_required")


def test_changes_requested_by_the_reviewer_blocks():
    assert decide(reviews=[review("CHANGES_REQUESTED")]) == (False, "changes_requested")


def test_maintainer_review_satisfies_the_verdict_but_not_automerge():
    maintainer = review("APPROVED", login="owner", kind="User", user_id=99)
    policy = make_policy()
    assert mg.review_verdict([maintainer], HEAD, "author", {99}, policy,
                             HEAD_COMMITTED_AT)[0] == "success"
    assert decide(policy=policy, reviews=[maintainer], maintainers=[99]) == (
        False, "configured_reviewer_required_for_automerge")


@pytest.mark.parametrize("value", [None, "false", 0, 1, []])
def test_app_approval_requires_a_boolean(value):
    with pytest.raises(mg.Unusable, match="policy_require_app_approval_invalid"):
        make_policy(review={"require_app_approval": value})


@pytest.mark.parametrize(("repository", "identity"), [
    ({}, {}), ({"forge": "forgejo"}, {}), ({"forge": "github"}, {"reviewer_type": "User"}),
    ({"forge": "github"}, {"reviewer_id": 41898282}),
    ({"forge": "github"}, {"reviewer_login": "github-actions[bot]"}),
])
def test_app_approval_requires_a_github_bot(repository, identity):
    with pytest.raises(mg.Unusable, match="policy_app_approval_requires_github_bot"):
        make_policy(repository=repository, review={"require_app_approval": True, **identity})


def test_app_only_preserves_the_latest_human_veto_and_validates_reviews():
    policy = make_policy(repository={"forge": "github"}, review={"require_app_approval": True})
    human = review("APPROVED", login="owner", kind="User", user_id=99, rid=4)
    veto = dict(human, state="CHANGES_REQUESTED", id=3)
    app = review("APPROVED")
    dismissed = review("DISMISSED", rid=2)

    def check(rows):
        return mg.review_verdict(rows, HEAD, "author", {99}, policy, HEAD_COMMITTED_AT)

    pending = ("pending", "current_head_approval_required")
    assert check([human]) == pending
    assert check([human, veto]) == pending
    assert check([app, veto]) == ("failure", "changes_requested")
    assert decide(policy=policy, reviews=[app, veto], maintainers=[99]) == (False, "changes_requested")
    assert decide(policy=policy, reviews=[human, veto, app], maintainers=[99]) == (True, "eligible")
    assert check([dismissed, app, human]) == pending
    assert check([review("APPROVED", commit=OLD), human]) == pending
    assert check([dict(human, commit_id=OLD)]) == pending
    assert check([review("APPROVED", commit=OLD)]) == pending
    assert mg.review_verdict([app], HEAD, "reviewer[bot]", set(), policy, HEAD_COMMITTED_AT) == pending
    for mismatch in ({"login": "other[bot]"}, {"user_id": 58}, {"kind": "User"}):
        assert check([review("APPROVED", **mismatch)]) == pending
    with pytest.raises(mg.Unusable, match="invalid_review_commit"):
        check([app, dict(human, commit_id="invalid")])
    for default in (make_policy(), make_policy(review={"require_app_approval": False})):
        assert mg.review_verdict([human], HEAD, "author", {99}, default, HEAD_COMMITTED_AT)[0] == "success"


def test_an_approval_submitted_after_the_head_commits_is_still_approved_at_head():
    # The forge's own example: the review at 07:30:30Z names a head committed a
    # minute earlier, which is the only order in which it proves anything.
    assert mg.review_verdict([review("APPROVED")], HEAD, "author", set(), make_policy(),
                             HEAD_COMMITTED_AT) == ("success", "approved_at_head")


def test_an_approval_submitted_34_minutes_before_the_head_commit_is_refused():
    # review 5855285914 was submitted 34 minutes before the commit the forge
    # later reassigned it to; `commit_id` matched the head but proves nothing.
    late_head = "2026-11-11T08:04:39Z"
    assert mg.review_verdict([review("APPROVED")], HEAD, "author", set(), make_policy(),
                             late_head) == ("pending", "current_head_approval_required")
    assert decide(head_committed_at=late_head) == (False, "current_head_approval_required")


def test_an_approval_submitted_60_seconds_before_the_head_commit_is_accepted():
    assert mg.review_verdict(
        [review("APPROVED", submitted_at="2026-11-11T07:28:06Z")], HEAD, "author", set(),
        make_policy(), HEAD_COMMITTED_AT) == ("success", "approved_at_head")


def test_an_approval_without_a_usable_submitted_at_is_refused():
    missing = review("APPROVED")
    del missing["submitted_at"]
    for item in (missing, review("APPROVED", submitted_at="not-a-timestamp")):
        with pytest.raises(mg.Unusable, match="invalid_review_submitted_at"):
            mg.review_verdict([item], HEAD, "author", set(), make_policy(), HEAD_COMMITTED_AT)


def test_an_unparseable_head_commit_time_is_refused():
    with pytest.raises(mg.Unusable, match="invalid_head_commit_time"):
        mg.review_verdict([review("APPROVED")], HEAD, "author", set(), make_policy(),
                          "the day before yesterday")


def test_a_comparison_whose_last_commit_is_not_the_head_is_refused():
    shifted = comparison(["README.md"])
    shifted["commits"] = [{"sha": OLD, "commit": {"committer": {"date": HEAD_COMMITTED_AT}}}]
    assert decide(comparison_data=shifted) == (False, "comparison_head_mismatch")


def test_a_comparison_without_commits_is_refused():
    stripped = comparison(["README.md"])
    del stripped["commits"]
    assert decide(comparison_data=stripped) == (False, "invalid_comparison_commits")


def test_the_tolerance_boundary_is_exactly_300_seconds():
    # 300 s of clock skew is allowed and one second more is not, so the rule
    # cannot drift into admitting a head that moved after the review.
    assert mg.review_verdict(
        [review("APPROVED", submitted_at="2026-11-11T07:24:06Z")], HEAD, "author", set(),
        make_policy(), HEAD_COMMITTED_AT) == ("success", "approved_at_head")
    assert mg.review_verdict(
        [review("APPROVED", submitted_at="2026-11-11T07:24:05Z")], HEAD, "author", set(),
        make_policy(), HEAD_COMMITTED_AT) == ("pending", "current_head_approval_required")


def test_offset_bearing_timestamps_are_ordered_as_instants():
    # 08:24:06+01:00 is 07:24:06Z, the 300 s boundary, and 08:24:05+01:00 is one
    # second past it. Both cases would pass if the offset were dropped and the
    # clock read as UTC, so they are what makes this an ordering test.
    def verdict(submitted_at):
        return mg.review_verdict(
            [review("APPROVED", submitted_at=submitted_at)], HEAD, "author", set(),
            make_policy(), HEAD_COMMITTED_AT)

    assert verdict("2026-11-11T08:24:06+01:00") == ("success", "approved_at_head")
    assert verdict("2026-11-11T08:24:05+01:00") == (
        "pending", "current_head_approval_required")
    # The same instant written in UTC and with an offset is one instant.
    assert verdict("2026-11-11T08:29:06+01:00") == ("success", "approved_at_head")


def test_a_timestamp_without_an_offset_is_refused():
    # An offset-free stamp cannot be ordered against the other side, so it is
    # unusable rather than assumed to be UTC.
    with pytest.raises(mg.Unusable, match="invalid_review_submitted_at"):
        mg.review_verdict([review("APPROVED", submitted_at="2026-11-11T07:30:30")], HEAD,
                          "author", set(), make_policy(), HEAD_COMMITTED_AT)


def test_an_empty_comparison_commit_list_is_refused():
    empty = comparison(["README.md"])
    empty["commits"] = []
    assert decide(comparison_data=empty) == (False, "invalid_comparison_commits")


def test_a_backdated_head_is_a_documented_limit():
    # A committer date is chosen by whoever creates the commit, so a head with a
    # forged date still reads as approved. Issue #20 owns closing that gap; this
    # test pins the limit so it cannot be mistaken for a proof of intent.
    assert mg.review_verdict(
        [review("APPROVED", submitted_at="2026-11-11T07:30:30Z")], HEAD, "author", set(),
        make_policy(), "2026-11-11T07:29:06Z") == ("success", "approved_at_head")


def test_policy_requires_a_reviewer_id():
    with pytest.raises(mg.Unusable):
        mg.load_policy({"repository": {"name": "o/r", "base_branch": "main"},
                        "review": {"reviewer_login": "x[bot]", "required_checks": ["c"]}})


def test_policy_refuses_a_string_ordinary_list():
    with pytest.raises(mg.Unusable):
        make_policy(paths={"ordinary": "docs/**"})


def test_policy_refuses_a_string_boolean():
    with pytest.raises(mg.Unusable):
        make_policy(paths={"dependency_update_exemption": "false"})


def test_ordinary_is_an_allowlist_and_star_cannot_cross_a_slash():
    policy = make_policy(paths={"ordinary": ["docs/*"]})
    assert mg.ordinary("docs/guide.md", policy)
    assert not mg.ordinary("docs/nested/guide.md", policy)
    assert not mg.ordinary("scripts/engine.py", policy)


@pytest.mark.parametrize("pattern, path, other", [
    ("app/[id]*.md", "app/[id]-notes.md", "app/index.md"),
    ("app/[!a]*.md", "app/[!a]b.md", "app/b.md"),
    ("docs/v?-*.md", "docs/v?-notes.md", "docs/v2-notes.md"),
    ("app/[id].md", "app/[id].md", "app/i.md"),
    ("docs/*]*.md", "docs/a]b.md", "docs/ab.md"),
])
def test_only_a_star_is_a_wildcard(pattern, path, other):
    policy = make_policy(paths={"ordinary": [pattern]})
    assert mg.ordinary(path, policy)
    assert not mg.ordinary(other, policy)


@pytest.mark.parametrize("pattern", [
    "**", "**/README.md", "docs/**/guide.md", "docs/**.md", "docs**", "docs/***", "docs/**/",
    "docs/**/**", "docs/*/**", "*/**", "docs/v*/**",
])
def test_a_double_star_that_is_not_a_trailing_directory_glob_is_refused(pattern):
    with pytest.raises(mg.Unusable) as refused:
        make_policy(paths={"ordinary": ["README.md", pattern]})
    assert str(refused.value).startswith(f"policy_ordinary_paths_invalid: {pattern!r} ")
    assert "`DIR/**`" in str(refused.value)


@pytest.mark.parametrize("pattern", [
    "README.md", "docs/**", "docs/*.md", "docs/usage/read-*.md", "src/*/py.typed", "*",
])
def test_the_supported_path_patterns_load(pattern):
    assert make_policy(paths={"ordinary": [pattern]}).ordinary_paths == (pattern,)


def test_a_directory_glob_also_matches_the_directory_itself():
    policy = make_policy(paths={"ordinary": ["docs/**"]})
    assert mg.ordinary("docs", policy) and mg.ordinary("docs/a/b.md", policy)
    assert not mg.ordinary("docs2/a.md", policy)


def test_a_missing_required_check_blocks():
    policy = make_policy(review={"required_checks": ["checks", "dependency-review"]})
    assert decide(policy=policy) == (False, "required_check_run_missing")


def test_a_missing_run_is_not_a_failed_run():
    policy = make_policy()
    assert decide(policy=policy, runs=[]) == (False, "required_check_run_missing")
    assert decide(policy=policy, runs=[run(conclusion="failure")]) == (
        False, "required_check_not_success")


def test_a_skipped_required_check_blocks():
    policy = make_policy(review={"required_checks": ["checks", "dependency-review"]})
    assert decide(policy=policy, runs=[run(), run("dependency-review", conclusion="skipped")]) == (
        False, "required_check_not_success")


def test_a_failed_required_check_blocks():
    policy = make_policy(review={"required_checks": ["checks", "dependency-review"]})
    assert decide(policy=policy, runs=[run(), run("dependency-review", conclusion="failure")]) == (
        False, "required_check_not_success")


def test_both_required_checks_green_is_eligible():
    policy = make_policy(review={"required_checks": ["checks", "dependency-review"]})
    assert decide(policy=policy, runs=[run(), run("dependency-review")]) == (True, "eligible")


def test_the_repository_policy_requires_dependency_review():
    root = Path(__file__).resolve().parents[1]
    data = tomllib.loads((root / ".github/merge-guard.toml").read_text())
    policy = mg.load_policy(data)
    assert policy.required_checks == ("checks", "dependency-review")


def test_the_repository_policy_requires_the_reviewed_head():
    root = Path(__file__).resolve().parents[1]
    data = tomllib.loads((root / ".github/merge-guard.toml").read_text())
    policy = mg.load_policy(data)
    assert policy.require_reviewed_head is True
    # The review workflow must pin an engine that reads the switch: v0.4.0 or later.
    workflow = (root / ".github/workflows/merge-guard-review.yml").read_text()
    assert "mikomiel/merge-guard@584351e58a32f9f576f412e82aa8268379522563" in workflow


def test_the_example_policy_loads():
    root = Path(__file__).resolve().parents[1]
    data = tomllib.loads((root / "examples/merge-guard.toml").read_text())
    data["review"]["reviewer_id"] = 1
    policy = mg.load_policy(data)
    assert policy.repository == "OWNER/REPO"
    assert policy.dependency_update_exemption is False
    assert policy.carry_unchanged_diff is False
    assert policy.merge_method == "squash"


def test_the_merge_method_is_squash_unless_the_policy_names_another():
    assert make_policy().merge_method == "squash"
    assert make_policy(repository={"merge_method": "squash"}) == make_policy()


@pytest.mark.parametrize("value", ["rebase", "", 1, True, "MERGE", ["merge"]])
def test_an_unknown_merge_method_is_refused(value):
    with pytest.raises(mg.Unusable, match="^policy_merge_method_invalid$"):
        make_policy(repository={"merge_method": value})


def test_a_merge_commit_refuses_an_explicit_carry():
    with pytest.raises(mg.Unusable, match="^policy_merge_method_requires_carry_off$"):
        make_policy(repository={"merge_method": "merge"}, review={"carry_unchanged_diff": True})


def test_a_merge_commit_loads_without_the_carry_key():
    policy = make_policy(repository={"merge_method": "merge"})
    assert policy.carry_unchanged_diff is False
    assert mg.require_forge(policy, "forgejo").merge_method == "merge"
    with pytest.raises(mg.Unusable, match="^policy_merge_method_requires_reviewed_head$"):
        mg.require_forge(policy, "github")


@pytest.mark.parametrize(("in_file", "named"), [("github", None), (None, "github")])
def test_a_merge_commit_on_github_requires_the_reviewed_head(in_file, named):
    repository = {"merge_method": "merge", "forge": in_file}
    review_fields = {"carry_unchanged_diff": False}
    loose = make_policy(repository=repository, review=review_fields)
    with pytest.raises(mg.Unusable, match="^policy_merge_method_requires_reviewed_head$"):
        mg.require_forge(loose, named)
    strict = make_policy(repository=repository,
                         review={**review_fields, "require_reviewed_head": True})
    assert mg.require_forge(strict, named).merge_method == "merge"


def test_a_merge_commit_on_forgejo_requires_only_the_carry_off():
    policy = make_policy(repository={"merge_method": "merge"},
                         review={"carry_unchanged_diff": False})
    assert mg.require_forge(policy, "forgejo").merge_method == "merge"


@pytest.mark.parametrize("repo", [
    {"full_name": "someone/r"}, {"full_name": "o/r-fork"}, None, {}, {"full_name": None}, "o/r",
], ids=["other", "same owner", "deleted", "unnamed", "null name", "not an object"])
def test_a_head_outside_the_repository_is_for_a_person_to_merge(repo):
    assert decide(pr=pull(head={"sha": HEAD, "repo": repo})) == (False, "pull_request_from_fork")


def test_a_head_without_a_repository_field_counts_as_a_fork():
    assert decide(pr=pull(head={"sha": HEAD})) == (False, "pull_request_from_fork")


def test_a_head_in_the_repository_is_eligible():
    assert decide(pr=pull(head={"sha": HEAD, "repo": {"full_name": "o/r"}})) == (True, "eligible")


def test_a_fork_without_an_approval_reads_the_review_reason_first():
    fork = pull(head={"sha": HEAD, "repo": {"full_name": "someone/r"}})
    assert decide(pr=fork, reviews=[]) == (False, "current_head_approval_required")


def test_explicit_requests_load_for_a_base_branch_that_is_not_main():
    policy = make_policy(repository={"forge": "github", "base_branch": "master"},
                         review={"request_sender_id": 71, "require_reviewed_head": True,
                                 "carry_unchanged_diff": False})
    assert (policy.base_branch, policy.request_sender_id) == ("master", 71)
