"""``explain``: every blocker of one pull request, decided as ``merge`` decides."""

from __future__ import annotations

import json

import pytest
from test_batch_preview import DOWN, NOT_READY, Open, policy, sha
from test_cli import POLICY, next_line, texts
from test_reasons import _table_codes
from test_runner import pull, review

from merge_guard import cli, reasons
from merge_guard import engine as runner

FILES = {1: ["docs/a.md"], 2: ["docs/b.md"], 3: ["docs/c.md"]}


def explain(fake, number=1):
    result = runner.run_explain(fake, policy(), number)
    assert (fake.published, fake.merged, fake.closed) == ([], [], [])
    return result


def codes(result):
    return [item["code"] for item in result["blockers"]]


def faulty(fault, **kwargs):
    """Pull request 1 with a fault, as in the tests of the batch preview."""
    fake = Open(FILES, **kwargs)
    fake.change(1, **fault.get("pull", {}))
    for method in fault.keys() - {"pull"}:
        real, wanted = getattr(fake, method), 1 if method == "reviews" else sha(1)
        setattr(fake, method, lambda key, real=real, wanted=wanted, answer=fault[method]:
                answer if key == wanted else real(key))
    return fake


FAULTS = {**NOT_READY, "none": {}, "draft": {"pull": {"draft": True}},
          "closed": {"pull": {"state": "closed", "merged": False}}}


@pytest.mark.parametrize("stale", [[], [1]])
@pytest.mark.parametrize("fault", FAULTS.values(), ids=FAULTS)
def test_the_reason_is_the_one_that_merge_gives(fault, stale):
    decisions = runner.run_merge(faulty(fault, stale=stale), policy(), apply=False)
    merge = next((item for item in decisions if item["number"] == 1),
                 {"eligible": False, "reason": "pull_not_ready"})
    result = explain(faulty(fault, stale=stale))
    assert (result["eligible"], result["reason"]) == (merge["eligible"], merge["reason"])
    assert codes(result)[:1] == ([] if merge["eligible"] else [merge["reason"]])


def test_every_blocker_is_named_once_in_the_order_of_the_decision():
    fake = Open({1: ["src/x.py"], 2: ["docs/b.md"]}, stale=[1])
    fake.change(1, head={"sha": sha(2)}, draft=True)
    fake.files[sha(2)], fake.stale = fake.files[sha(1)], {sha(2)}
    fake.reviews = lambda number: [review("CHANGES_REQUESTED", sha(2))]
    fake.check_runs = lambda head: []
    fake.statuses = lambda head: []
    result = explain(fake)
    assert codes(result) == [
        "shared_head", "pull_request_is_draft", "refs_changed", "pull_not_ready",
        "mergeability_not_clean", "changes_requested", "required_check_run_missing",
        "review_status_not_success", "head_is_behind_base"]
    assert result["blockers"][4]["mergeability"] == "behind"
    assert (result["number"], result["head"], result["eligible"]) == (1, sha(2), False)


def test_only_the_named_pull_request_is_read():
    fake = Open(FILES)
    assert explain(fake, 2) == {"number": 2, "head": sha(2), "eligible": True,
                                "reason": "eligible", "blockers": []}
    assert {number for _, number in fake.calls} == {2}


def unlisted(answer):
    """Pull request 9 is not in the list; reading it alone gives ``answer``."""
    fake, real = Open(FILES), Open.pull

    def read(number):
        if number != 9:
            return real(fake, number)
        if isinstance(answer, Exception):
            raise answer
        return answer

    fake.pull = read
    return fake


CLOSED = {**pull(9, sha(9), state="closed"), "merged": False}
OTHER_BASE = {**pull(9, sha(9)), "base": {**pull()["base"], "ref": "next"}}


@pytest.mark.parametrize(("answer", "state", "action"), [
    ({**CLOSED, "merged": True}, "merged", "Nothing to do"),
    (CLOSED, "closed", "Reopen it"),
    (OTHER_BASE, "other_base", "Change its base"),
    ({**OTHER_BASE, "draft": True}, "other_base", "Change its base"),
    (pull(9, sha(9), draft=True), "draft", "Mark it ready"),
    (runner.ApiError("github_api_failed", 404), "not_found", "Correct the number"),
])
def test_a_pull_request_that_is_not_listed_names_its_state(answer, state, action):
    result = explain(unlisted(answer), 9)
    assert (result["head"], result["eligible"], result["reason"]) == (None, False, "pull_not_ready")
    (blocker,) = result["blockers"]
    assert (blocker["code"], blocker["state"]) == ("pull_not_ready", state)
    assert blocker["next_action"].startswith(action)
    assert blocker["cause"] != texts("pull_not_ready")["cause"]


def test_a_pull_request_that_came_back_during_the_run_has_no_state():
    (blocker,) = explain(unlisted(pull(9, sha(9))), 9)["blockers"]
    assert blocker == {"code": "pull_not_ready", **texts("pull_not_ready")}
    assert blocker["next_action"].endswith("run again")


def test_a_listed_draft_has_the_state_too():
    result = explain(faulty(FAULTS["draft"]))
    assert codes(result) == ["pull_request_is_draft", "pull_not_ready"]
    assert (result["head"], result["blockers"][1]["state"]) == (sha(1), "draft")


@pytest.mark.parametrize(("answer", "code"), [
    (DOWN, "github_api_failed"), (runner.ApiError("github_api_failed", 403), "github_api_failed"),
    (None, "github_pull_unreadable"), (pull(8, sha(8)), "github_pull_number_mismatch"),
    ({**CLOSED, "merged": None}, "github_pull_scope_unusable"),
    ({**CLOSED, "number": None}, "github_pull_scope_unusable"),
    ({**OTHER_BASE, "base": None}, "github_pull_scope_unusable"),
    ({**CLOSED, "state": None}, "github_pull_scope_unusable"),
])
def test_a_failed_read_of_an_unlisted_pull_request_fails_the_run(answer, code):
    with pytest.raises(runner.MergeRunFailed, match=f"^{code}$") as failed:
        explain(unlisted(answer), 9)
    result = failed.value.decisions
    assert (result["eligible"], result["reason"], codes(result)) == (False, code, [code])


def test_a_pull_request_that_changes_during_the_run_has_no_further_blocker():
    fake = Open(FILES)
    fake.broken = {1: ("pull", 2, {**fake.pull(1), "head": {"sha": sha(9)}, "mergeable": False})}
    fake.calls.clear()
    assert codes(explain(fake)) == ["refs_changed"]


@pytest.mark.parametrize(("broken", "expected"), [
    (("pull", 1, DOWN), ["github_api_failed"]),
    (("pull", 2, DOWN), ["changes_requested", "github_api_failed"]),
    (("reviews", 2, DOWN), ["changes_requested", "github_api_failed"]),
])
def test_a_failed_read_keeps_what_was_found_before_it(broken, expected):
    fake = Open(FILES, {1: broken})
    fake.reviews_by = {1: [review("CHANGES_REQUESTED", sha(1))]}
    with pytest.raises(runner.MergeRunFailed, match="github_api_failed") as failed:
        explain(fake)
    result = failed.value.decisions
    assert (codes(result), result["reason"], result["eligible"]) == (expected, expected[0], False)
    assert result["blockers"][-1]["http_status"] == 502


# The texts ---------------------------------------------------------------------------


def test_every_documented_code_comes_out_with_its_cause_and_next_action(monkeypatch):
    listed = sorted(_table_codes())
    monkeypatch.setattr(runner.mg, "merge_blockers", lambda *evidence: iter(listed))
    result = explain(Open(FILES))
    assert codes(result) == listed
    for item in result["blockers"]:
        assert item["cause"] and item["next_action"], item["code"]
        assert not item["next_action"].startswith("The same as"), item["code"]
        assert "](" not in item["cause"] + item["next_action"], item["code"]


@pytest.mark.parametrize("content", [
    None, b"", b"\xff\xfe", b"| `changes_requested` |", b"| Code | Cause |\n| --- | --- |\n",
    b"| Code | Cause | Next action |\n| --- | --- | --- |\n| `changes_requested` | a | b | c |\n",
    b"| Code | Cause | Next action |\n| --- | --- | --- |\n| `changes_requested` |  |  |\n",
])
def test_a_missing_or_damaged_table_only_removes_the_texts(monkeypatch, tmp_path, content):
    path = tmp_path / "reasons.md"
    if content is not None:
        path.write_bytes(content)
    fault = NOT_READY["changes requested"]
    complete = explain(faulty(fault))
    monkeypatch.setattr(reasons, "DOCUMENT", path)
    assert explain(faulty(fault)) == {**complete, "blockers": [
        {**item, "cause": None, "next_action": None} for item in complete["blockers"]]}


# The command line --------------------------------------------------------------------


@pytest.fixture()
def command(monkeypatch, tmp_path, capsys):
    path = tmp_path / "policy.toml"
    path.write_text(POLICY.replace("owner/repo", "o/r").replace("reviewer_id = 1", "reviewer_id = 42"))

    def run(fake, *flags, mode="explain"):
        def build(policy, apply):
            assert fake is not None and apply is False
            return fake

        monkeypatch.setattr(cli, "GitHub", build)
        code = cli.main([mode, "--policy", str(path), *flags])
        return code, *capsys.readouterr()

    return run


def test_the_command_prints_one_object_and_exits_zero_for_a_refusal(command):
    code, out, err = command(faulty(NOT_READY["conflict"]), "--pr", "1")
    assert (code, err) == (cli.EXIT_OK, "")
    assert json.loads(out) == {"mode": "explain", "apply": False,
                               "result": explain(faulty(NOT_READY["conflict"]))}


def test_the_text_names_each_blocker_with_the_next_action(command, monkeypatch, tmp_path):
    monkeypatch.setattr(reasons, "DOCUMENT", tmp_path / "reasons.md")
    reasons.DOCUMENT.write_text("| Code | Cause | Next action |\n| --- | --- | --- |\n"
                                "| `mergeability_not_clean` | It conflicts | See [this](cli.md#x) |\n")
    fake = faulty({**NOT_READY["conflict"], **NOT_READY["changes requested"]})
    assert command(fake, "--pr", "1", "--text") == (cli.EXIT_OK, f"""\
Pull request 1 at {sha(1)[:12]}: the gate would not merge it.

1. changes_requested

2. mergeability_not_clean (conflict)
   Cause: It conflicts
   Next: See this (docs/cli.md#x)
""", "")
    assert command(Open(FILES), "--pr", "2", "--text")[1] == (
        f"Pull request 2 at {sha(2)[:12]}: the gate would merge it.\n")


def test_the_text_of_a_merged_pull_request_says_that_nothing_is_left(command):
    assert command(unlisted({**CLOSED, "merged": True}), "--pr", "9", "--text") == (cli.EXIT_OK, """\
Pull request 9: the gate would not merge it.

1. pull_not_ready (merged)
   Cause: The pull request is already merged
   Next: Nothing to do
""", "")


def test_a_failed_read_exits_one_and_still_prints_the_blockers(command):
    broken = {1: ("pull", 2, DOWN)}
    code, out, err = command(Open(FILES, broken), "--pr", "1")
    assert (code, json.loads(out)["error"]) == (cli.EXIT_OPERATIONAL, "github_api_failed")
    assert "merge_guard_refused: github_api_failed" in err
    code, out, _ = command(Open(FILES, broken), "--pr", "1", "--text")
    assert code == cli.EXIT_OPERATIONAL
    assert out.endswith("A read failed (github_api_failed), so there can be more blockers.\n")


def test_apply_is_refused_before_anything_is_read(command):
    refusal = "merge_guard_refused: explain_is_read_only\n" + next_line("explain_is_read_only")
    code, out, err = command(None, "--pr", "1", "--apply")
    assert (code, json.loads(out), err) == (cli.EXIT_UNUSABLE, {
        "mode": "explain", "apply": True, "result": None, "error": "explain_is_read_only",
        **texts("explain_is_read_only")}, refusal)
    assert command(None, "--pr", "1", "--apply", "--text") == (cli.EXIT_UNUSABLE, "", refusal)


@pytest.mark.parametrize(("mode", "flags"), [
    ("explain", []), ("explain", ["--pr", "0"]), ("explain", ["--pr", "x"]),
    ("merge", ["--pr", "1"]), ("status", ["--text"]),
])
def test_wrong_arguments_are_a_usage_error(command, capsys, mode, flags):
    with pytest.raises(SystemExit) as stopped:
        command(None, *flags, mode=mode)
    assert stopped.value.code == cli.EXIT_UNUSABLE
    assert "--pr" in capsys.readouterr().err
