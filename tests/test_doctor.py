"""``doctor``: each check against the answers of GitHub, through the real adapter."""

from __future__ import annotations

import base64
import copy
import json
import subprocess

import pytest
from test_cli import POLICY, next_line, texts

from merge_guard import cli, reasons

BRANCH = "repos/owner/repo/branches/main"
PROTECTION = f"{BRANCH}/protection"
RULES = "repos/owner/repo/rules/branches/main?per_page=100&page=1"
SEVEN, EIGHT = (f"repos/owner/repo/rulesets/{number}" for number in (7, 8))
FILES = "repos/owner/repo/contents/.github/workflows"
FLOWS = "repos/owner/repo/actions/workflows"
REVIEW, MERGE = "merge-guard-review.yml", "merge-guard-merge.yml"
ACTIONS = 15368
SHA, OLD = "a1" * 20, "b2" * 20


def required(*sources, level="everyone"):
    return {"enabled": True, "required_status_checks": {
        "enforcement_level": level,
        "checks": [{"context": name, "app_id": app} for name, app in sources]}}


def classic(strict=True, force_pushes=False, deletions=False, admins=True):
    return {"required_status_checks": {"strict": strict}, "allow_force_pushes": {"enabled": force_pushes},
            "allow_deletions": {"enabled": deletions}, "enforce_admins": {"enabled": admins}}


def ruleset(strict, *sources, number=7):
    rules = [{"type": "deletion"}, {"type": "non_fast_forward"}, {"type": "required_status_checks", "parameters": {
        "strict_required_status_checks_policy": strict,
        "required_status_checks": [{"context": name, **({"integration_id": app} if app else {})}
                                   for name, app in sources]}}]
    return [{**rule, "ruleset_id": number} for rule in rules]


def pull_request(number=7, **parameters):
    return {"type": "pull_request", "ruleset_id": number, "parameters": parameters}


def bypass(*modes):
    return {"bypass_actors": [{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": mode} for mode in modes]}


def uses(*lines):
    text = "jobs:\n  gate:\n    steps:\n" + "".join(f"      {line}\n" for line in lines)
    return {"content": base64.encodebytes(text.encode()).decode()}


#: Times of runs, the newest first.
AT = [f"2026-01-01T00:{59 - number:02}:00Z" for number in range(8)]


def runs(*ends):
    """The runs as GitHub lists them, newest first. A run without a conclusion is in progress."""
    return {"workflow_runs": [
        {"event": event, "status": "completed" if end else "in_progress", "conclusion": end, "created_at": at}
        for at, (event, end) in zip(AT, ends, strict=False)]}


PINNED = uses("- uses: actions/checkout@v7", f"- uses: mikomiel/merge-guard@{SHA}  # v1")
BOTH = (("checks", ACTIONS), ("review", ACTIONS))
OFF = {"enabled": False, "required_status_checks": {"enforcement_level": "off", "checks": []}}
REPO = {"full_name": "owner/repo", "default_branch": "main", "allow_squash_merge": True}
GOOD = {
    "user/1": {"id": 1, "login": "reviewer[bot]", "type": "Bot"},
    "repos/owner/repo": REPO,
    BRANCH: {"protected": True, "protection": required(*BOTH)},
    PROTECTION: classic(),
    RULES: [],
    **{f"repos/owner/repo/rulesets/{number}": {"bypass_actors": []} for number in (7, 8)},
    f"{FILES}?ref=main": [{"name": REVIEW}, {"name": MERGE}],
    **{f"{FILES}/{name}?ref=main": PINNED for name in (REVIEW, MERGE)},
    **{f"{FLOWS}/{name}": {"state": "active"} for name in (REVIEW, MERGE)},
    **{f"{FLOWS}/{name}/runs?per_page=100": runs(("schedule", "failure"), ("workflow_run", None))
       for name in (REVIEW, MERGE)},
}
#: What is not known when the branch cannot be read.
UNREAD = ["squash_merge", "base_branch", "required_checks", "strict", "protection", "ruleset_bypass"]
#: The same setup with a ruleset. GitHub then has no classic protection to read.
RULED = {BRANCH: {"protected": True, "protection": OFF}, PROTECTION: 404, RULES: ruleset(True, *BOTH)}


@pytest.fixture()
def doctor(monkeypatch, tmp_path, capsys):
    path = tmp_path / "policy.toml"

    def run(changes=None, *flags, policy=POLICY):
        path.write_text(policy)
        answers = {**copy.deepcopy(GOOD), **(changes or {})}

        def gh(command, **_):
            assert command[:6] == ["gh", "api", "--hostname", "github.com", "--method", "GET"]
            assert len(command) == 7
            answer = answers[command[6]]
            if type(answer) is int:
                return subprocess.CompletedProcess(command, 1, "", f"gh: no (HTTP {answer})\n")
            return subprocess.CompletedProcess(command, 0, json.dumps(answer), "")

        monkeypatch.setattr(subprocess, "run", gh)
        code = cli.main(["doctor", "--policy", str(path), *flags])
        return code, *capsys.readouterr()

    return run


@pytest.fixture()
def found(doctor):
    """The result without the texts, as ``(check, state, code, names)`` for each entry that is not ok."""
    def run(changes=None, **kwargs):
        code, out, err = doctor(changes, **kwargs)
        result = json.loads(out)["result"]
        entries = [item for item in result["checks"] if item["state"] != "ok"]
        states = [item["state"] for item in entries]
        assert (code, err) == (cli.EXIT_OK, "")
        assert result["ok"] is (not entries)
        assert (result["problems"], result["not_checked"]) == (
            states.count("problem"), states.count("not_checked"))
        assert all(item["cause"] and item["next_action"] for item in entries)
        return [(item["check"], item["state"], item["code"], item.get("names")) for item in entries]

    return run


def problem(check, code, *names):
    return check, "problem", code, list(names)


@pytest.mark.parametrize("setup", [{}, RULED, {
    # Each half of the setup comes from another place.
    BRANCH: {"protected": True, "protection": required(BOTH[0])}, PROTECTION: 404,
    RULES: ruleset(True, BOTH[1])}], ids=["classic", "ruleset", "both"])
def test_a_good_setup_has_no_problem(found, setup):
    assert found(setup) == []


@pytest.mark.parametrize(("changes", "expected"), [
    ({"user/1": {"id": 1, "login": "octocat", "type": "User"}},
     [problem("reviewer", "setup_reviewer_mismatch", "octocat", "User")]),
    ({"repos/owner/repo": {**REPO, "default_branch": "trunk"}},
     [problem("base_branch", "setup_base_not_default", "trunk")]),
    ({BRANCH: {"protected": False, "protection": OFF}, PROTECTION: 404},
     [problem("base_branch", "setup_base_not_protected", "main"),
      problem("required_checks", "setup_check_not_required", "checks", "review"),
      problem("strict", "setup_not_strict", "main"),
      problem("protection", "setup_force_push_allowed", "main"),
      problem("protection", "setup_deletion_allowed", "main")]),
    ({BRANCH: {"protected": True, "protection": required(("checks", None), ("other", ACTIONS))}},
     [problem("required_checks", "setup_check_not_required", "review"),
      problem("required_checks", "setup_check_source_not_actions", "checks")]),
    ({**RULED, RULES: ruleset(False, ("checks", ACTIONS), ("review", None))},
     [problem("required_checks", "setup_check_source_not_actions", "review"),
      problem("strict", "setup_not_strict", "main")]),
    ({PROTECTION: classic(strict=False)},
     [problem("strict", "setup_not_strict", "main")]),
    ({PROTECTION: {**classic(), "required_status_checks": None}},
     [problem("strict", "setup_not_strict", "main")]),
    # Another letter case, and an old name that GitHub redirects.
    ({"repos/owner/repo": {**REPO, "full_name": "Owner/Repo"}},
     [problem("repository", "setup_repository_mismatch", "Owner/Repo")]),
    ({"repos/owner/repo": {**REPO, "full_name": "owner/renamed"}},
     [problem("repository", "setup_repository_mismatch", "owner/renamed")]),
    ({"repos/owner/repo": {**REPO, "allow_squash_merge": False}},
     [problem("squash_merge", "setup_squash_not_allowed", "owner/repo")]),
    ({BRANCH: {"protected": True, "protection": required(*BOTH, level="non_admins")}},
     [problem("protection", "setup_admins_can_bypass", "main")]),
    # A ruleset requires the checks, but only the classic rule requires an up-to-date branch.
    ({BRANCH: {"protected": True, "protection": required(*BOTH, level="non_admins")},
      RULES: ruleset(False, *BOTH)},
     [problem("protection", "setup_admins_can_bypass", "main")]),
    # The ruleset lacks one check, or takes it from any source.
    *(({BRANCH: {"protected": True, "protection": required(*BOTH, level="non_admins")},
        RULES: ruleset(True, *sources)},
       [problem("protection", "setup_admins_can_bypass", "main")])
      for sources in (BOTH[:1], (BOTH[0], ("review", None)))),
    # The classic rule requires no check, so nobody can bypass one.
    ({BRANCH: {"protected": True, "protection": {**OFF, "enabled": True}}, RULES: ruleset(False, *BOTH),
      PROTECTION: {**classic(), "required_status_checks": None}},
     [problem("strict", "setup_not_strict", "main")]),
    ({PROTECTION: classic(force_pushes=True)},
     [problem("protection", "setup_force_push_allowed", "main")]),
    ({PROTECTION: classic(deletions=True)},
     [problem("protection", "setup_deletion_allowed", "main")]),
    ({**RULED, RULES: ruleset(True, *BOTH)[2:]},
     [problem("protection", "setup_force_push_allowed", "main"),
      problem("protection", "setup_deletion_allowed", "main")]),
    # The file is gone, and GitHub still has the workflow and its runs.
    ({f"{FILES}?ref=main": [{"name": REVIEW}]},
     [problem("workflows", "setup_workflow_missing", MERGE)]),
    ({f"{FLOWS}/{MERGE}": {"state": "disabled_inactivity"}, f"{FLOWS}/{REVIEW}/runs?per_page=100": runs()},
     [problem("workflows", "setup_workflow_never_ran", REVIEW),
      problem("workflows", "setup_workflow_disabled", MERGE, "disabled_inactivity")]),
    # Only the newest run of an event counts.
    ({f"{FLOWS}/{REVIEW}/runs?per_page=100": runs(
        ("workflow_run", "success"), ("pull_request_target", "startup_failure"),
        ("workflow_run", "startup_failure"), ("pull_request_target", "success"))},
     [problem("workflows", "setup_workflow_not_started", REVIEW, "pull_request_target")]),
    ({f"{FILES}/{MERGE}?ref=main": uses(f"  uses: 'mikomiel/merge-guard@{OLD}'")},
     [problem("pins", "setup_pins_differ", SHA, OLD)]),
    ({f"{FILES}/{name}?ref=main": uses(f"- uses: mikomiel/merge-guard@{'0' * 40}")
      for name in (REVIEW, MERGE)},
     [problem("pins", "setup_pin_not_a_commit", REVIEW), problem("pins", "setup_pin_not_a_commit", MERGE)]),
    # One good pin does not hide another in the same file.
    ({f"{FILES}/{REVIEW}?ref=main": uses(f"- uses: mikomiel/merge-guard@{SHA}", "- uses: mikomiel/merge-guard@v1")},
     [problem("pins", "setup_pin_not_a_commit", REVIEW), problem("pins", "setup_pins_differ", SHA, "v1")]),
])
def test_each_difference_is_named(found, changes, expected):
    assert found(changes) == expected


@pytest.mark.parametrize("changes", [
    # The ruleset requires all of it, so it does not matter whom the classic rule exempts.
    {BRANCH: {"protected": True, "protection": required(*BOTH, level="non_admins")},
     RULES: ruleset(True, *BOTH), PROTECTION: 404},
    # A ruleset blocks what the classic rule allows.
    {PROTECTION: classic(force_pushes=True, deletions=True), RULES: ruleset(True, *BOTH)[:2]},
])
def test_a_ruleset_covers_what_the_classic_rule_leaves_open(found, changes):
    assert found(changes) == []


@pytest.mark.parametrize(("methods", "expected"), [
    (["merge", "squash", "rebase"], []), (["squash"], []),
    (["merge", "rebase"], [problem("squash_merge", "setup_ruleset_blocks_squash", "8")]),
    *((unusable, [("squash_merge", "not_checked", "setup_answer_unusable", None)])
      for unusable in (None, "squash", [])),
])
def test_each_ruleset_must_allow_a_squash_merge(found, methods, expected):
    rules = [pull_request(allowed_merge_methods=["squash"]), pull_request(8, allowed_merge_methods=methods)]
    assert found({RULES: rules}) == expected


def test_a_ruleset_without_the_merge_methods_is_not_known(found):
    assert found({RULES: [pull_request()]}) == [("squash_merge", "not_checked", "setup_answer_unusable", None)]


def test_a_ruleset_that_blocks_squash_is_named_when_the_repository_setting_is_hidden(found):
    assert found({"repos/owner/repo": {"default_branch": "main", "full_name": "owner/repo"},
                  RULES: [pull_request(allowed_merge_methods=["merge"])]}) == [
        problem("squash_merge", "setup_ruleset_blocks_squash", "7"),
        ("squash_merge", "not_checked", "setup_answer_unusable", None)]


BYPASS = problem("ruleset_bypass", "setup_ruleset_bypass", "7")
UNKNOWN = ("ruleset_bypass", "not_checked", "setup_answer_unusable", None)
UNREADABLE = ("ruleset_bypass", "not_checked", "github_api_failed", None)
EXEMPT = {"protected": True, "protection": required(*BOTH, level="non_admins")}


@pytest.mark.parametrize(("changes", "expected"), [
    *(({**RULED, SEVEN: bypass(mode)}, [BYPASS]) for mode in ("always", "pull_request", "exempt")),
    # Both rulesets have the rules, and somebody can bypass each.
    ({**RULED, RULES: ruleset(True, *BOTH) + ruleset(True, *BOTH, number=8),
      SEVEN: bypass("always"), EIGHT: bypass("always")},
     [problem("ruleset_bypass", "setup_ruleset_bypass", "7", "8")]),
    # GitHub leaves the list out for a token that cannot change the ruleset.
    ({**RULED, SEVEN: {"current_user_can_bypass": "never"}}, [UNKNOWN]),
    ({**RULED, SEVEN: {"bypass_actors": {}}}, [UNKNOWN]),
    ({**RULED, RULES: ruleset(True, *BOTH) + ruleset(True, *BOTH[:1], number=8),
      SEVEN: bypass("always"), EIGHT: {}}, [BYPASS, UNKNOWN]),
    ({**RULED, SEVEN: 404}, [UNREADABLE]),
    # A later or an earlier failed read does not hide what is proven.
    *(({**RULED, RULES: rules, SEVEN: bypass("always"), EIGHT: 404}, [BYPASS, UNREADABLE])
      for rules in (ruleset(True, *BOTH) + ruleset(True, *BOTH[:1], number=8),
                    ruleset(True, *BOTH[:1], number=8) + ruleset(True, *BOTH))),
    ({BRANCH: {"protected": True, "protection": required(BOTH[0])}, PROTECTION: 403,
      RULES: ruleset(True, *BOTH), SEVEN: bypass("always")}, [BYPASS, UNREADABLE]),
    # The classic rule can still give the rest, so nothing is proven.
    ({PROTECTION: 403, RULES: ruleset(True, *BOTH), SEVEN: bypass("always")}, [UNREADABLE]),
    # Only the ruleset with a rule that nothing else gives is named.
    ({BRANCH: {"protected": True, "protection": required(BOTH[0])},
      RULES: ruleset(True, *BOTH) + ruleset(True, number=8)[:2],
      SEVEN: bypass("always"), EIGHT: bypass("always")}, [BYPASS]),
    # A classic rule that exempts administrators does not prove its blocks for them.
    ({BRANCH: EXEMPT, PROTECTION: classic(admins=False), SEVEN: bypass("always"),
      RULES: ruleset(True, *BOTH) + ruleset(True, *BOTH, number=8)[2:]}, [BYPASS]),
    ({BRANCH: EXEMPT, PROTECTION: {**classic(), "enforce_admins": {}}, SEVEN: bypass("always"),
      RULES: ruleset(True, *BOTH) + ruleset(True, *BOTH, number=8)[2:]}, [UNKNOWN]),
    ({**RULED, RULES: [{**rule, "ruleset_id": "7"} for rule in ruleset(True, *BOTH)]}, [UNKNOWN]),
    # The classic rule holds for administrators too, but not all that the gate needs.
    ({PROTECTION: classic(deletions=True), RULES: ruleset(True, *BOTH), SEVEN: bypass("always")}, [BYPASS]),
    ({BRANCH: {"protected": True, "protection": required(BOTH[0])},
      RULES: ruleset(True, *BOTH), SEVEN: bypass("always")}, [BYPASS]),
    # A ruleset without a check does not make GitHub require an up-to-date branch.
    ({**RULED, RULES: ruleset(True, *BOTH) + ruleset(True, number=8)[2:],
      SEVEN: bypass("always"), EIGHT: bypass()}, [BYPASS]),
    # The classic rule exempts administrators, and somebody can bypass the ruleset.
    ({BRANCH: EXEMPT, PROTECTION: classic(admins=False), RULES: ruleset(True, *BOTH),
      SEVEN: bypass("always")}, [BYPASS]),
])
def test_a_bypass_of_a_ruleset_is_named_or_not_known(found, changes, expected):
    assert found(changes) == expected


@pytest.mark.parametrize("answer", [bypass("always"), {}, 404])
@pytest.mark.parametrize("changes", [
    # The classic rule, or another ruleset, holds for everyone.
    {RULES: ruleset(True, *BOTH)},
    {**RULED, RULES: ruleset(True, *BOTH) + ruleset(True, *BOTH, number=8)},
    {PROTECTION: 403, RULES: ruleset(True, *BOTH) + ruleset(True, *BOTH, number=8)},
    # Each of them holds for everyone in a part, and together they give all of it.
    {PROTECTION: classic(force_pushes=True, deletions=True),
     RULES: ruleset(True, *BOTH) + ruleset(True, number=8)[:2]},
    {BRANCH: {"protected": True, "protection": required(BOTH[0])}, PROTECTION: classic(strict=False),
     RULES: ruleset(True, *BOTH) + ruleset(True, BOTH[1], number=8)[2:]},
    # The classic rule gives only its blocks, for administrators too.
    {BRANCH: {"protected": True, "protection": required(level="off")}, PROTECTION: classic(),
     RULES: ruleset(True, *BOTH) + ruleset(True, *BOTH, number=8)[2:]},
    # A bypass for pull requests only allows no force push and no deletion.
    {PROTECTION: classic(force_pushes=True, deletions=True), RULES: ruleset(True, number=9)[:2],
     "repos/owner/repo/rulesets/9": bypass("pull_request")},
    # The gate does not need the rule.
    {**RULED, RULES: [*ruleset(True, *BOTH, number=8), pull_request(allowed_merge_methods=["squash"])]},
])
def test_a_bypass_that_leaves_the_gate_protected_is_no_problem(found, changes, answer):
    assert found({**changes, SEVEN: answer}) == []


def test_the_text_names_the_permission_for_the_bypass_list(doctor):
    assert ("Not checked, ruleset_bypass: setup_answer_unusable\n"
            "   Token needs: Contents: read, Administration: write\n") in doctor({**RULED, SEVEN: {}}, "--text")[1]


@pytest.mark.parametrize(("path", "answer", "check"), [
    ("repos/owner/repo", {"default_branch": "main", "allow_squash_merge": True}, "repository"),
    ("repos/owner/repo", {"default_branch": "main", "full_name": "owner/repo"}, "squash_merge"),
    ("repos/owner/repo", {**REPO, "allow_squash_merge": None}, "squash_merge"),
    (BRANCH, {"protected": True, "protection": {"enabled": True, "required_status_checks": {
        "checks": required(*BOTH)["required_status_checks"]["checks"]}}}, "protection"),
    (BRANCH, {"protected": True, "protection": required(*BOTH, level="new")}, "protection"),
    (PROTECTION, {"required_status_checks": {"strict": True}}, "protection"),
    (PROTECTION, {**classic(), "allow_deletions": {"enabled": None}}, "protection"),
])
def test_a_setting_that_is_not_in_the_answer_is_not_known(found, path, answer, check):
    assert found({path: answer}) == [(check, "not_checked", "setup_answer_unusable", None)]


@pytest.mark.parametrize("line", [
    "- uses: ./", f"# uses: mikomiel/merge-guard@{SHA}", "- run: python3 scripts/merge_guard.py merge",
    f"uses: mikomiel/merge-guard/.github/workflows/gate.yml@{OLD}",
    f"- uses: mikomiel/merge-guard/actions/release-verify@{OLD}"])
def test_a_workflow_without_the_action_itself_is_not_checked(found, doctor, line):
    changes = {f"{FILES}/{MERGE}?ref=main": uses(line)}
    assert found(changes) == [("pins", "not_checked", "setup_pin_not_found", [MERGE])]
    assert f"Not checked, pins: setup_pin_not_found ({MERGE})\n   Cause:" in doctor(changes, "--text")[1]


@pytest.mark.parametrize("status", [401, 403, 404, 502])
@pytest.mark.parametrize(("path", "checks"), [
    ("user/1", ["reviewer"]), ("repos/owner/repo", ["repository", "squash_merge", "base_branch"]),
    (BRANCH, UNREAD),
    (RULES, [check for check in UNREAD if check != "base_branch"]),
    (PROTECTION, ["strict", "protection"]),
    (f"{FILES}?ref=main", ["workflows"]), (f"{FLOWS}/{REVIEW}", ["workflows"]),
    (f"{FLOWS}/{MERGE}/runs?per_page=100", ["workflows"]), (f"{FILES}/{MERGE}?ref=main", ["pins"]),
])
def test_a_failed_read_is_not_checked_and_never_ok(found, path, checks, status):
    assert found({path: status}) == [
        (check, "not_checked", "github_api_failed", None) for check in checks]


@pytest.mark.parametrize(("path", "answer", "checks"), [
    ("user/1", [], ["reviewer"]), ("user/1", {"id": 2}, ["reviewer"]),
    ("repos/owner/repo", {**REPO, "default_branch": None}, ["base_branch"]),
    (BRANCH, {"protected": None, "protection": OFF}, UNREAD),
    (BRANCH, {"protected": True}, UNREAD),
    # Protected, and neither a classic rule nor a ruleset is visible.
    (BRANCH, {"protected": True, "protection": OFF}, [check for check in UNREAD if check != "base_branch"]),
    (RULES, [{}], [check for check in UNREAD if check != "base_branch"]), (PROTECTION, [], ["strict", "protection"]),
    (f"{FILES}?ref=main", {}, ["workflows"]), (f"{FILES}?ref=main", [{}], ["workflows"]),
    (f"{FLOWS}/{REVIEW}", {"state": None}, ["workflows"]),
    (f"{FLOWS}/{REVIEW}/runs?per_page=100", {}, ["workflows"]),
    (f"{FILES}/{MERGE}?ref=main", {"content": "A"}, ["pins"]),
    (f"{FILES}/{MERGE}?ref=main", {"content": "/w=="}, ["pins"]),
])
def test_an_answer_that_proves_nothing_is_not_checked(found, path, answer, checks):
    assert found({path: answer}) == [
        (check, "not_checked", "setup_answer_unusable", None) for check in checks]


def test_a_problem_stays_when_a_later_read_of_the_check_fails(found):
    assert found({"repos/owner/repo": {**REPO, "default_branch": "trunk"}, BRANCH: 403})[1:3] == [
        problem("base_branch", "setup_base_not_default", "trunk"),
        ("base_branch", "not_checked", "github_api_failed", None)]


REVIEW_RUNS, MERGE_RUNS = (f"{FLOWS}/{name}/runs?per_page=100" for name in (REVIEW, MERGE))
FAILING = problem("workflows", "setup_workflow_failing", REVIEW)


def last_success(doctor, changes=None):
    return json.loads(doctor(changes)[1])["result"]["last_success_at"]


@pytest.mark.parametrize(("ends", "expected", "success"), [
    (("failure", "timed_out", "failure", "success"), [FAILING], AT[3]),
    (("timed_out", "timed_out", "timed_out"), [FAILING], None),
    # One failed run, or two, after a successful one are not enough.
    (("failure", "success", "failure", "failure"), [], AT[1]),
    (("failure", "failure", "success", "failure"), [], AT[2]),
    (("failure", "failure"), [], None),
    # A run in progress has no conclusion yet.
    ((None, "failure", "failure", "failure"), [FAILING], None),
    ((None, "failure", "failure"), [], None),
    # A run in progress is a run.
    ((None,), [], None),
    # Cancelled and skipped runs neither end the row nor add to it.
    (("cancelled", "failure", "skipped", "failure", "cancelled", "failure"), [FAILING], None),
    (("failure", "cancelled", "skipped", "failure"), [], None),
    (("cancelled", "skipped", "cancelled"), [], None),
    # Any other conclusion ends the row.
    (("failure", "failure", "neutral", "failure"), [], None),
])
def test_the_newest_finished_runs_decide_whether_a_workflow_keeps_failing(found, doctor, ends, expected, success):
    # The row is over all events.
    changes = {REVIEW_RUNS: runs(*zip(("schedule", "workflow_run") * 3, ends, strict=False))}
    assert found(changes) == expected
    assert last_success(doctor, changes) == {REVIEW: success, MERGE: None}


def test_the_time_of_a_run_decides_what_is_newest(found, doctor):
    listed = runs(("schedule", "success"), ("schedule", "failure"), ("workflow_run", "failure"),
                  ("schedule", "failure"), ("schedule", "success"))
    listed["workflow_runs"][0]["created_at"] = "2025-12-31T23:59:59Z"
    listed["workflow_runs"][4]["created_at"] = "2025-12-31T23:00:00Z"
    assert found({REVIEW_RUNS: listed}) == [FAILING]
    assert last_success(doctor, {REVIEW_RUNS: listed})[REVIEW] == "2025-12-31T23:59:59Z"


def test_a_run_in_progress_does_not_hide_a_run_that_did_not_start(found):
    assert found({REVIEW_RUNS: runs(("schedule", None), ("schedule", "startup_failure"))}) == [
        problem("workflows", "setup_workflow_not_started", REVIEW, "schedule")]


GREEN = runs(("schedule", "failure"), ("workflow_run", "success"), ("schedule", "success"))


@pytest.mark.parametrize(("changes", "review", "merge"), [
    ({}, None, None),
    ({REVIEW_RUNS: runs(("schedule", "success"), ("schedule", "success")), MERGE_RUNS: GREEN}, AT[0], AT[1]),
    # A problem of the check does not take the times away.
    ({REVIEW_RUNS: GREEN, f"{FLOWS}/{REVIEW}": {"state": "disabled_manually"}}, AT[1], None),
    # The file is gone, so its runs are not read.
    ({f"{FILES}?ref=main": [{"name": REVIEW}], REVIEW_RUNS: GREEN, MERGE_RUNS: GREEN}, AT[1], None),
    # What was read before a read failed stays.
    ({REVIEW_RUNS: GREEN, MERGE_RUNS: 403}, AT[1], None),
    ({f"{FILES}?ref=main": 403}, None, None),
])
def test_the_last_success_of_each_workflow_is_given(doctor, changes, review, merge):
    assert last_success(doctor, changes) == {REVIEW: review, MERGE: merge}


@pytest.mark.parametrize("value", [
    ..., None, 1767225600, "", "2026-01-01", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00.000Z",
    "2026-1-01T00:00:00Z", "2026-02-30T00:00:00Z", "2026-01-01T24:00:00Z", "2026-01-01T00:00:00Z\n"])
def test_a_run_without_a_usable_time_is_not_known(found, doctor, value):
    listed = runs(("schedule", "success"), ("schedule", "failure"))
    if value is ...:
        del listed["workflow_runs"][1]["created_at"]
    else:
        listed["workflow_runs"][1]["created_at"] = value
    assert found({REVIEW_RUNS: listed}) == [("workflows", "not_checked", "setup_answer_unusable", None)]
    assert last_success(doctor, {REVIEW_RUNS: listed}) == {REVIEW: None, MERGE: None}


def test_a_branch_name_is_one_part_of_the_path(found):
    moved = {path.replace("/main", "/release%2F1").replace("=main", "=release%2F1"): answer
             for path, answer in GOOD.items()}
    moved["repos/owner/repo"] = {**REPO, "default_branch": "release/1"}
    assert found(moved, policy=POLICY.replace('"main"', '"release/1"')) == []


def test_a_check_that_is_not_required_can_have_a_wrong_name():
    action = texts("setup_check_not_required")["next_action"]
    order = [action.index(part) for part in (
        "exactly the name of a CI job", "correct `required_checks`", "required status checks")]
    assert order == sorted(order)


def test_the_text_starts_with_the_counts(doctor, monkeypatch, tmp_path):
    monkeypatch.setattr(reasons, "DOCUMENT", tmp_path / "reasons.md")
    reasons.DOCUMENT.write_text("| Code | Cause | Next action |\n| --- | --- | --- |\n"
                                "| `setup_check_not_required` | Not there | Add it |\n")
    changes = {BRANCH: {"protected": True, "protection": required(BOTH[0])}, PROTECTION: 403}
    assert doctor(changes, "--text") == (cli.EXIT_OK, """\
Problems: 1. Not checked: 2. OK: reviewer, repository, squash_merge, base_branch, ruleset_bypass, workflows, pins.

Problem in required_checks: setup_check_not_required (review)
   Cause: Not there
   Next: Add it

Not checked, strict, protection: github_api_failed (HTTP 403)
   Token needs: Contents: read, Administration: read
""", "")


def test_the_text_groups_checks_that_could_not_run_for_the_same_reason(doctor):
    changes = dict.fromkeys(GOOD, 401)
    code, out, err = doctor(changes, "--text")
    assert (code, err) == (cli.EXIT_OK, "")
    assert out.splitlines()[0] == f"Problems: 0. Not checked: {len(ALL_CHECKS)}. OK: none."
    assert out.count("   Cause:") == 1
    assert out.count("   Next:") == 1
    assert f"Not checked, {', '.join(ALL_CHECKS)}: github_api_failed (HTTP 401)" in out
    assert "   Token needs: Metadata: read, Contents: write, Contents: read, Administration: read, " \
           "Administration: write, Actions: read" in out
    json_code, json_out, json_err = doctor(changes)
    assert (json_code, json_err) == (cli.EXIT_OK, "")
    assert [item["check"] for item in json.loads(json_out)["result"]["checks"]] == ALL_CHECKS


@pytest.mark.parametrize(("flags", "forge", "code"), [
    (["--apply"], "github", "doctor_is_read_only"), ([], "forgejo", "doctor_forge_unsupported")])
def test_a_run_that_cannot_answer_is_refused_before_a_read(doctor, flags, forge, code):
    policy = POLICY.replace('"github"', f'"{forge}"')
    refusal = f"merge_guard_refused: {code}\n{next_line(code)}"
    status, out, err = doctor(None, *flags, policy=policy)
    assert (status, json.loads(out), err) == (cli.EXIT_UNUSABLE, {
        "mode": "doctor", "apply": bool(flags), "result": None, "error": code, **texts(code)}, refusal)
    assert doctor(None, *flags, "--text", policy=policy) == (cli.EXIT_UNUSABLE, "", refusal)


# merge_method = "merge" ------------------------------------------------------------

#: On GitHub a merge commit also needs the two review switches.
MERGE_COMMIT_POLICY = POLICY.replace('forge = "github"', 'forge = "github"\nmerge_method = "merge"').replace(
    "[review]", "[review]\ncarry_unchanged_diff = false\nrequire_reviewed_head = true")
MERGES = {**REPO, "allow_merge_commit": True}
UNSAID = {name: value for name, value in MERGES.items() if name != "allow_merge_commit"}
ALL_CHECKS = ["reviewer", "repository", "squash_merge", "base_branch", "required_checks", "strict",
              "protection", "ruleset_bypass", "workflows", "pins"]


def linear(required):
    return {**classic(), "required_linear_history": {"enabled": required}}


def linear_rule(number=7):
    return {"type": "required_linear_history", "ruleset_id": number}


@pytest.fixture()
def merge_found(found):
    """As ``found``, for a repository that is ready for a merge commit."""
    def run(changes=None):
        ready = {"repos/owner/repo": MERGES, PROTECTION: linear(False)}
        return found({**ready, **(changes or {})}, policy=MERGE_COMMIT_POLICY)

    return run


def merge_entries(entries):
    return [item for item in entries if item[0] == "merge_commit"]


NOT_ALLOWED = problem("merge_commit", "setup_merge_commit_not_allowed", "owner/repo")


def blocks(number):
    return problem("merge_commit", "setup_ruleset_blocks_merge_commit", number)


def must_be_linear(name):
    return problem("merge_commit", "setup_linear_history_required", name)


NOT_KNOWN = ("merge_commit", "not_checked", "setup_answer_unusable", None)
NOT_READ = ("merge_commit", "not_checked", "github_api_failed", None)


@pytest.mark.parametrize(("changes", "expected"), [
    ({}, []), (RULED, []),
    ({RULES: [pull_request(allowed_merge_methods=["merge"])]}, []),
    ({"repos/owner/repo": {**MERGES, "allow_merge_commit": False}}, [NOT_ALLOWED]),
    ({RULES: [pull_request(allowed_merge_methods=["merge"]),
              pull_request(8, allowed_merge_methods=["squash", "rebase"])]}, [blocks("8")]),
    ({PROTECTION: linear(True)}, [must_be_linear("main")]),
    ({**RULED, RULES: [*ruleset(True, *BOTH), linear_rule()]}, [must_be_linear("7")]),
    # Every problem at once, and each source of a linear history.
    ({"repos/owner/repo": {**MERGES, "allow_merge_commit": False}, PROTECTION: linear(True),
      RULES: [pull_request(allowed_merge_methods=["squash"]), linear_rule(), linear_rule(8)]},
     [NOT_ALLOWED, blocks("7"), must_be_linear("7"), must_be_linear("8"), must_be_linear("main")]),
])
def test_each_difference_for_a_merge_commit_is_named(merge_found, changes, expected):
    assert merge_found(changes) == expected


def test_what_can_be_read_is_named_when_the_repository_setting_is_hidden(merge_found, doctor):
    changes = {"repos/owner/repo": UNSAID, PROTECTION: linear(True),
               RULES: [pull_request(allowed_merge_methods=["squash"]), linear_rule()]}
    assert merge_found(changes) == [blocks("7"), must_be_linear("7"), must_be_linear("main"), NOT_KNOWN]
    assert ("Not checked, merge_commit: setup_answer_unusable\n"
            "   Token needs: Contents: write, Administration: read\n") in doctor(
                changes, "--text", policy=MERGE_COMMIT_POLICY)[1]


@pytest.mark.parametrize("status", [403, 404])
def test_a_hidden_classic_protection_is_not_ok_for_a_merge_commit(merge_found, status):
    assert merge_entries(merge_found({PROTECTION: status})) == [NOT_READ]
    rules = [pull_request(allowed_merge_methods=["squash"]), linear_rule()]
    assert merge_entries(merge_found({PROTECTION: status, RULES: rules})) == [
        blocks("7"), must_be_linear("7"), NOT_READ]


@pytest.mark.parametrize("path", ["repos/owner/repo", BRANCH, RULES])
def test_a_failed_read_leaves_the_merge_commit_not_checked(merge_found, path):
    assert merge_entries(merge_found({path: 403})) == [NOT_READ]


@pytest.mark.parametrize("changes", [
    {"repos/owner/repo": UNSAID}, {"repos/owner/repo": {**MERGES, "allow_merge_commit": None}},
    *({RULES: [pull_request(allowed_merge_methods=methods)]} for methods in (None, "merge", [])),
    {RULES: [pull_request()]}, {RULES: [linear_rule("7")]},
    {PROTECTION: classic()}, {PROTECTION: linear(None)},
])
def test_an_unusable_answer_leaves_the_merge_commit_not_checked(merge_found, changes):
    assert merge_entries(merge_found(changes)) == [NOT_KNOWN]


@pytest.mark.parametrize(("policy", "method_check", "changes"), [
    # Each repository is ready for the method of its policy, and for no other.
    (POLICY, "squash_merge", {
        "repos/owner/repo": {**REPO, "allow_merge_commit": False}, PROTECTION: linear(True),
        RULES: [pull_request(allowed_merge_methods=["squash"]), linear_rule()]}),
    (MERGE_COMMIT_POLICY, "merge_commit", {
        "repos/owner/repo": {**MERGES, "allow_squash_merge": False}, PROTECTION: linear(False),
        RULES: [pull_request(allowed_merge_methods=["merge"])]}),
])
def test_only_the_check_of_the_method_in_the_policy_runs(doctor, policy, method_check, changes):
    result = json.loads(doctor(changes, policy=policy)[1])["result"]
    names = [method_check if name == "squash_merge" else name for name in ALL_CHECKS]
    assert result["checks"] == [{"check": name, "state": "ok"} for name in names]
