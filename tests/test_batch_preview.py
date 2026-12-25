"""``batch``: which pull requests could land together, decided as ``merge`` decides."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from test_cli import POLICY, next_line, texts
from test_isolation import Several
from test_runner import BASE, check, review, status

from merge_guard import cli
from merge_guard import engine as runner
from merge_guard import policy as mg
from merge_guard.batch import Candidate, plan

START = "9" * 40  # the commit on the base branch that a stale pull request started from
OLD = "8" * 40  # the base branch when GitHub last updated a stale pull request
DOWN = runner.ApiError("github_api_failed", 502)


def sha(number):
    return f"{number:040x}"


def policy():
    return mg.load_policy({
        "repository": {"name": "o/r", "base_branch": "main"},
        "review": {"reviewer_id": 42, "reviewer_login": "reviewer[bot]", "required_checks": ["checks"]},
        "paths": {"ordinary": ["docs/**"]},
    })


class Open(Several):
    """Approved, green pull requests: a number and the files it changes."""

    def __init__(self, files, broken=None, stale=()):
        super().__init__({number: sha(number) for number in files}, broken)
        self.files = {sha(number): [name if isinstance(name, dict)
                                    else {"filename": name, "status": "modified"} for name in names]
                      for number, names in files.items()}
        self.stale = {sha(number) for number in stale}
        for pr in self.prs:
            pr["changed_files"] = len(self.files[pr["head"]["sha"]])
            if pr["number"] in stale:
                pr["mergeable_state"] = "behind"
                pr["base"] = {**pr["base"], "sha": OLD}

    def compare(self, base, head):
        behind = head in self.stale and base == BASE
        return {**super().compare(base, head), "files": self.files.get(head, []),
                "status": "diverged" if behind else "ahead",
                "merge_base_commit": {"sha": START if behind else base}}

    def change(self, number, **fields):
        self.pull(number).update(fields)
        return self


def preview(fake):
    result = runner.run_batch(fake, policy())
    assert (fake.published, fake.merged, fake.closed) == ([], [], [])
    return result


def summary(fake):
    result = preview(fake)
    return ([item["number"] for item in result["batch"]],
            {item["number"]: item["reason"] for item in result["left_out"]}, result["ready"])


def test_the_preview_names_the_batch_and_a_reason_for_every_other_pull_request():
    fake = Open({6: ["docs/b.md"], 2: ["docs/a.md"], 3: ["docs/a.md"], 4: ["src/x.py"], 5: ["docs/c.md"]})
    fake.change(5, draft=True)
    assert preview(fake) == {
        "batch": [{"number": 2, "head": sha(2)}, {"number": 6, "head": sha(6)}],
        "left_out": [{"number": 3, "head": sha(3), "reason": "batch_path_shared"},
                     {"number": 4, "head": sha(4), "reason": "batch_sensitive"},
                     {"number": 5, "head": sha(5), "reason": "pull_request_is_draft"}],
        "ready": 4,
        "reasons": {"batch_path_shared": 1, "batch_sensitive": 1, "pull_request_is_draft": 1},
        "empty_by_order": False,
    }


NOT_READY = {
    "changes requested": {"reviews": [review("CHANGES_REQUESTED", sha(1))]},
    "approval of another head": {"reviews": [review(commit=sha(9))]},
    "no check run": {"check_runs": []},
    "red check": {"check_runs": [{**check(), "head_sha": sha(1), "conclusion": "failure"}]},
    "red gate status": {"statuses": [status("pending")]},
    "conflict": {"pull": {"mergeable": False, "mergeable_state": "dirty"}},
    "unstable": {"pull": {"mergeable_state": "unstable"}},
    "blocked": {"pull": {"mergeable_state": "blocked"}},
    "cut-off file list": {"pull": {"changed_files": 2}},
    "shared head": {"pull": {"head": {"sha": sha(2), "repo": {"full_name": "o/r"}}}},
}


@pytest.mark.parametrize("stale", [False, True])
@pytest.mark.parametrize("fault", NOT_READY.values(), ids=NOT_READY)
def test_a_pull_request_that_is_not_ready_keeps_the_reason_of_merge(fault, stale):
    def queue(stale):
        fake = Open({1: ["docs/a.md"], 2: ["docs/b.md"], 3: ["docs/c.md"]}, stale=[1] if stale else [])
        fake.change(1, **fault.get("pull", {}))
        for method in fault.keys() - {"pull"}:
            real = getattr(fake, method)
            wanted = 1 if method == "reviews" else sha(1)
            setattr(fake, method, lambda key, real=real, wanted=wanted, answer=fault[method]:
                    answer if key == wanted else real(key))
        return fake

    decision = runner.run_merge(queue(False), policy(), apply=False)[0]
    assert decision["number"] == 1 and decision["eligible"] is False
    expected = {name: value for name, value in decision.items() if name not in ("eligible", "merged")}
    result = preview(queue(stale))
    assert result["left_out"][0] == expected
    assert [item["number"] for item in result["batch"]] == ([] if "head" in fault.get("pull", {}) else [2, 3])


@pytest.mark.parametrize("stale", [False, True])
def test_a_pull_request_from_a_fork_is_left_out_of_the_batch(stale):
    fake = Open({1: ["docs/a.md"], 2: ["docs/b.md"], 3: ["docs/c.md"]}, stale=[1] if stale else [])
    fake.pull(1)["head"]["repo"] = {"full_name": "someone/r"}
    assert summary(fake) == ([2, 3], {1: "pull_request_from_fork"}, 2)


@pytest.mark.parametrize("state", ["behind", "clean"])
def test_a_pull_request_that_only_needs_a_base_update_is_ready(state):
    fake = Open({1: ["docs/a.md"], 2: ["docs/b.md"], 3: ["src/x.py"]}, stale=[1, 2, 3])
    for number in (1, 2, 3):
        fake.change(number, mergeable_state=state)
    assert {item["reason"] for item in runner.run_merge(fake, policy(), apply=True)} == {"refs_changed"}
    assert summary(fake) == ([1, 2], {3: "batch_sensitive"}, 3)


def test_a_base_branch_without_a_usable_head_is_not_a_base_update():
    fake = Open({1: ["docs/a.md"], 2: ["docs/b.md"]})
    fake.branch_head = lambda branch: ""
    assert summary(fake) == ([], {1: "refs_changed", 2: "refs_changed"}, 0)


def test_a_stale_pull_request_without_a_known_start_stays_out():
    fake = Open({1: ["docs/a.md"], 2: ["docs/b.md"], 3: ["docs/c.md"]}, stale=[1])
    real = fake.compare
    fake.compare = lambda base, head: {**real(base, head), "merge_base_commit": None}
    fake.change(1, mergeable_state="clean")  # Forgejo reports no other state
    assert summary(fake)[1][1] == "head_is_behind_base"


def test_a_rename_counts_with_its_old_name():
    renamed = {"filename": "docs/new.md", "previous_filename": "docs/a.md", "status": "renamed"}
    assert summary(Open({1: ["docs/a.md"], 2: [renamed], 3: ["docs/c.md"]})) == (
        [1, 3], {2: "batch_path_shared"}, 3)


@pytest.mark.parametrize(("files", "by_order"), [
    ({1: ["docs/a", "docs/b"], 2: ["docs/a"], 3: ["docs/b"]}, True),
    ({1: ["docs/a"], 2: ["docs/a"], 3: ["docs/a"]}, False),
    ({1: ["docs/a"], 2: ["src/x"], 3: ["src/y"]}, False),
    ({1: ["docs/a"]}, False),
])
def test_an_empty_batch_says_whether_the_order_is_the_cause(files, by_order):
    result = preview(Open(files))
    assert (result["batch"], result["empty_by_order"]) == ([], by_order)
    assert result["reasons"]["batch_alone"] == 1


def test_a_batch_has_at_most_eight_members():
    members, left_out, ready = summary(Open({number: [f"docs/{number}"] for number in range(1, 11)}))
    assert (members, left_out, ready) == ([*range(1, 9)], {9: "batch_full", 10: "batch_full"}, 10)


def test_no_open_pull_request_gives_an_empty_preview():
    fake = Open({1: ["docs/a"]})
    fake.prs = []
    assert preview(fake) == {"batch": [], "left_out": [], "ready": 0, "reasons": {}, "empty_by_order": False}


def test_a_policy_with_a_requested_merge_still_previews_every_pull_request():
    result = runner.run_batch(Open({1: ["docs/a"], 2: ["docs/b"]}), replace(policy(), request_sender_id=7))
    assert len(result["batch"]) == 2


# The command line ------------------------------------------------------------------


def command(monkeypatch, tmp_path, capsys, fake, *flags):
    path = tmp_path / "policy.toml"
    path.write_text(POLICY.replace("owner/repo", "o/r").replace("reviewer_id = 1", "reviewer_id = 42"))
    built = []
    monkeypatch.setattr(cli, "GitHub", lambda policy, apply: built.append(apply) or fake)
    code = cli.main(["batch", "--policy", str(path), *flags])
    out, err = capsys.readouterr()
    return code, json.loads(out) if out else None, err, built


def test_the_command_prints_one_object_and_never_builds_a_writer(monkeypatch, tmp_path, capsys):
    fake = Open({1: ["docs/a"], 2: ["docs/b"]})
    assert command(monkeypatch, tmp_path, capsys, fake) == (
        cli.EXIT_OK, {"mode": "batch", "apply": False, "result": preview(fake)}, "", [False])


def test_apply_is_refused_before_anything_is_read(monkeypatch, tmp_path, capsys):
    assert command(monkeypatch, tmp_path, capsys, None, "--apply") == (
        cli.EXIT_UNUSABLE, {"mode": "batch", "apply": True, "result": None, "error": "batch_is_read_only",
                             **texts("batch_is_read_only")},
        "merge_guard_refused: batch_is_read_only\n" + next_line("batch_is_read_only"), [])


@pytest.mark.parametrize("broken", [("pull", 1, DOWN), ("pull", 2, DOWN), ("reviews", 2, DOWN)])
def test_an_unreadable_pull_request_fails_the_run_after_the_others(monkeypatch, tmp_path, capsys, broken):
    fake = Open({1: ["docs/a"], 2: ["docs/b"], 3: ["docs/c"]}, {1: broken})
    code, out, err, _ = command(monkeypatch, tmp_path, capsys, fake)
    assert (code, out["error"], out["http_status"]) == (cli.EXIT_OPERATIONAL, "github_api_failed", 502)
    assert [item["number"] for item in out["result"]["batch"]] == [2, 3]
    assert out["result"]["left_out"] == [
        {"number": 1, "head": sha(1), "reason": "github_api_failed", **DOWN.detail}]
    assert "merge_guard_refused: github_api_failed" in err


def test_an_unreadable_base_branch_fails_the_run(monkeypatch, tmp_path, capsys):
    fake = Open({1: ["docs/a"], 2: ["docs/b"]})

    def branch_head(branch):
        raise DOWN

    fake.branch_head = branch_head
    code, out, _, _ = command(monkeypatch, tmp_path, capsys, fake)
    assert (code, out["error"], out["result"]["batch"]) == (cli.EXIT_OPERATIONAL, "github_api_failed", [])


def test_the_preview_agrees_with_the_plan_of_the_same_candidates():
    files = {1: ["docs/a"], 2: ["docs/a", "docs/b"], 3: ["docs/b"], 4: ["src/x", "docs/c"], 5: ["docs/c"]}
    expected = plan([Candidate(number, sha(number), tuple(names), "src/x" in names)
                     for number, names in files.items()], runner.MAX_BATCH_SIZE)
    members, left_out, _ = summary(Open(files))
    assert (members, left_out) == ([item.number for item in expected.members], expected.left_out)


def test_the_document_names_every_reason_that_keeps_a_ready_pull_request_out():
    text = (Path(__file__).resolve().parents[1] / "docs" / "cli.md").read_text(encoding="utf-8")
    for code in ("batch_sensitive", "batch_path_shared", "batch_full", "batch_alone"):
        assert f"| `{code}` |" in text
