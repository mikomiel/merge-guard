"""``doctor``: each check against the answers of GitHub, through the real adapter."""

from __future__ import annotations

import copy
import json
import subprocess

import pytest
from test_cli import POLICY

from merge_guard import cli, reasons

BRANCH = "repos/owner/repo/branches/main"
PROTECTION = f"{BRANCH}/protection"
RULES = "repos/owner/repo/rules/branches/main?per_page=100&page=1"
ACTIONS = 15368


def required(*sources):
    return {"enabled": True, "required_status_checks": {
        "checks": [{"context": name, "app_id": app} for name, app in sources]}}


def ruleset(strict, *sources):
    return [{"type": "deletion"}, {"type": "required_status_checks", "parameters": {
        "strict_required_status_checks_policy": strict,
        "required_status_checks": [{"context": name, **({"integration_id": app} if app else {})}
                                   for name, app in sources]}}]


BOTH = (("checks", ACTIONS), ("review", ACTIONS))
OFF = {"enabled": False, "required_status_checks": {"checks": []}}
GOOD = {
    "user/1": {"id": 1, "login": "reviewer[bot]", "type": "Bot"},
    "repos/owner/repo": {"default_branch": "main"},
    BRANCH: {"protected": True, "protection": required(*BOTH)},
    PROTECTION: {"required_status_checks": {"strict": True}},
    RULES: [],
}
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
    ({"repos/owner/repo": {"default_branch": "trunk"}},
     [problem("base_branch", "setup_base_not_default", "trunk")]),
    ({BRANCH: {"protected": False, "protection": OFF}, PROTECTION: 404},
     [problem("base_branch", "setup_base_not_protected", "main"),
      problem("required_checks", "setup_check_not_required", "checks", "review"),
      problem("strict", "setup_not_strict", "main")]),
    ({BRANCH: {"protected": True, "protection": required(("checks", None), ("other", ACTIONS))}},
     [problem("required_checks", "setup_check_not_required", "review"),
      problem("required_checks", "setup_check_source_not_actions", "checks")]),
    ({**RULED, RULES: ruleset(False, ("checks", ACTIONS), ("review", None))},
     [problem("required_checks", "setup_check_source_not_actions", "review"),
      problem("strict", "setup_not_strict", "main")]),
    ({PROTECTION: {"required_status_checks": {"strict": False}}},
     [problem("strict", "setup_not_strict", "main")]),
    ({PROTECTION: {}}, [problem("strict", "setup_not_strict", "main")]),
])
def test_each_difference_is_named(found, changes, expected):
    assert found(changes) == expected


@pytest.mark.parametrize("status", [401, 403, 404, 502])
@pytest.mark.parametrize(("path", "checks"), [
    ("user/1", ["reviewer"]), ("repos/owner/repo", ["base_branch"]),
    (BRANCH, ["base_branch", "required_checks", "strict"]),
    (RULES, ["required_checks", "strict"]), (PROTECTION, ["strict"]),
])
def test_a_failed_read_is_not_checked_and_never_ok(found, path, checks, status):
    assert found({path: status}) == [
        (check, "not_checked", "github_api_failed", None) for check in checks]


@pytest.mark.parametrize(("path", "answer", "checks"), [
    ("user/1", [], ["reviewer"]), ("user/1", {"id": 2}, ["reviewer"]),
    ("repos/owner/repo", {"default_branch": None}, ["base_branch"]),
    (BRANCH, {"protected": None, "protection": OFF}, ["base_branch", "required_checks", "strict"]),
    (BRANCH, {"protected": True}, ["base_branch", "required_checks", "strict"]),
    # Protected, and neither a classic rule nor a ruleset is visible.
    (BRANCH, {"protected": True, "protection": OFF}, ["required_checks", "strict"]),
    (RULES, [{}], ["required_checks", "strict"]), (PROTECTION, [], ["strict"]),
])
def test_an_answer_that_proves_nothing_is_not_checked(found, path, answer, checks):
    assert found({path: answer}) == [
        (check, "not_checked", "setup_answer_unusable", None) for check in checks]


def test_a_problem_stays_when_a_later_read_of_the_check_fails(found):
    assert found({"repos/owner/repo": {"default_branch": "trunk"}, BRANCH: 403})[:2] == [
        problem("base_branch", "setup_base_not_default", "trunk"),
        ("base_branch", "not_checked", "github_api_failed", None)]


def test_a_branch_name_is_one_part_of_the_path(found):
    moved = {path.replace("/main", "/release%2F1"): answer for path, answer in GOOD.items()}
    moved["repos/owner/repo"] = {"default_branch": "release/1"}
    assert found(moved, policy=POLICY.replace('"main"', '"release/1"')) == []


def test_the_text_starts_with_the_counts(doctor, monkeypatch, tmp_path):
    monkeypatch.setattr(reasons, "DOCUMENT", tmp_path / "reasons.md")
    reasons.DOCUMENT.write_text("| Code | Cause | Next action |\n| --- | --- | --- |\n"
                                "| `setup_check_not_required` | Not there | Add it |\n")
    changes = {BRANCH: {"protected": True, "protection": required(BOTH[0])}, PROTECTION: 403}
    assert doctor(changes, "--text") == (cli.EXIT_OK, """\
Problems: 1. Not checked: 1. OK: reviewer, base_branch.

Problem in required_checks: setup_check_not_required (review)
   Cause: Not there
   Next: Add it

Not checked, strict: github_api_failed (HTTP 403)
   Token needs: Contents: read, Administration: read
""", "")


@pytest.mark.parametrize(("flags", "forge", "code"), [
    (["--apply"], "github", "doctor_is_read_only"), ([], "forgejo", "doctor_forge_unsupported")])
def test_a_run_that_cannot_answer_is_refused_before_a_read(doctor, flags, forge, code):
    policy = POLICY.replace('"github"', f'"{forge}"')
    assert doctor(None, *flags, policy=policy) == (
        cli.EXIT_UNUSABLE, "", f"merge_guard_refused: {code}\n")
