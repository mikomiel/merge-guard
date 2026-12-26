"""The command line contract: modes, exit codes and the JSON envelope."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from merge_guard import cli, engine, reasons

POLICY = """
[repository]
name = "owner/repo"
base_branch = "main"
forge = "github"

[review]
reviewer_id = 1
reviewer_login = "reviewer[bot]"
required_checks = ["checks"]

[paths]
ordinary = ["docs/**"]
"""


def texts(code: str) -> dict[str, str | None]:
    """The keys that a refusal with this code adds to the object."""
    return reasons.read().get(code, {"cause": None, "next_action": None})


def next_line(code: str) -> str:
    """The last line of a refusal with this code on stderr."""
    return f"merge_guard_next: {texts(code)['next_action']}\n"


@pytest.fixture()
def policy_file(tmp_path: Path) -> Path:
    path = tmp_path / "merge-guard.toml"
    path.write_text(POLICY, encoding="utf-8")
    return path


class Recorded:
    """Stands in for the forge client; records the apply flag it was built with."""

    def __init__(self) -> None:
        self.apply: bool | None = None

    def factory(self, policy, apply: bool = False) -> Recorded:
        self.apply = apply
        return self


def test_status_is_read_only(monkeypatch, policy_file, capsys):
    record = Recorded()
    calls: list[bool] = []

    def fake_review(api, policy, apply, event_head):
        calls.append(apply)
        return {"heads": {}}

    monkeypatch.setattr(cli, "GitHub", record.factory)
    monkeypatch.setattr(cli, "run_review", fake_review)
    code = cli.main(["status", "--policy", str(policy_file)])
    out = json.loads(capsys.readouterr().out)
    assert code == cli.EXIT_OK
    assert record.apply is False
    assert calls == [False]
    assert out == {"mode": "status", "apply": False, "result": {"heads": {}}}


def test_status_refuses_apply(policy_file, capsys):
    code = cli.main(["status", "--apply", "--policy", str(policy_file)])
    assert code == cli.EXIT_UNUSABLE
    assert "status_is_read_only" in capsys.readouterr().err


def test_review_without_apply_is_a_dry_run(monkeypatch, policy_file, capsys):
    record = Recorded()
    monkeypatch.setattr(cli, "GitHub", record.factory)
    monkeypatch.setattr(
        cli, "run_review", lambda api, policy, apply, head: {"heads": {}}
    )
    assert cli.main(["review", "--policy", str(policy_file)]) == cli.EXIT_OK
    assert record.apply is False


def test_apply_outside_a_trusted_context_is_refused(monkeypatch, policy_file, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    code = cli.main(["review", "--apply", "--policy", str(policy_file)])
    assert code == cli.EXIT_UNUSABLE
    out, err = capsys.readouterr()
    assert err == (
        "write_refused_outside_trusted_workflow\n"
        + "merge_guard_detail: check=repository_mismatch\n"
        + next_line("write_refused_outside_trusted_workflow")
    )
    assert json.loads(out) == {
        "mode": "review",
        "apply": True,
        "result": None,
        "error": "write_refused_outside_trusted_workflow",
        "check": "repository_mismatch",
        **texts("write_refused_outside_trusted_workflow"),
    }


def test_an_operational_failure_exits_1(monkeypatch, policy_file, capsys):
    def broken(api, policy, apply, head):
        raise engine.ApiError("api_unavailable")

    monkeypatch.setattr(cli, "GitHub", Recorded().factory)
    monkeypatch.setattr(cli, "run_review", broken)
    code = cli.main(["status", "--policy", str(policy_file)])
    assert code == cli.EXIT_OPERATIONAL
    assert "merge_guard_refused: api_unavailable" in capsys.readouterr().err


def test_an_unknown_policy_field_is_refused(tmp_path, capsys):
    path = tmp_path / "policy.toml"
    path.write_text(POLICY + "\n[review.extra]\nignored = true\n", encoding="utf-8")
    code = cli.main(["status", "--policy", str(path)])
    assert code == cli.EXIT_UNUSABLE
    assert "policy_unknown_field" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("content", "flags", "error"),
    [
        (None, [], "[Errno 2] No such file or directory: '{path}'"),
        (b"\xff", [], "policy_not_utf8"),
        (b"version = 1", [], "policy_unknown_field: version"),
        (POLICY.replace('forge = "github"', "").encode(), [], "policy_forge_missing"),
        (
            POLICY.replace('"github"', '"forgejo"').encode(),
            ["--apply"],
            "forgejo_write_unsupported",
        ),
        (POLICY.replace('"github"', '"forgejo"').encode(), [], "forgejo_url_missing"),
    ],
)
def test_each_unusable_input_is_an_object_and_a_line(
    monkeypatch, tmp_path, capsys, content, flags, error
):
    for name in ("FORGEJO_URL", "FORGEJO_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "policy.toml"
    if content is not None:
        path.write_bytes(content)
    error = error.format(path=path)
    lookup = {None: "policy_file_unreadable"}.get(content, error.partition(":")[0])
    about = {"policy": str(path)} if content in (None, b"\xff") else {}
    detail = f"merge_guard_detail: policy={path}\n" if about else ""
    assert cli.main(["merge", "--policy", str(path), *flags]) == cli.EXIT_UNUSABLE
    out, err = capsys.readouterr()
    assert err == f"merge_guard_refused: {error}\n{detail}{next_line(lookup)}"
    assert json.loads(out) == {
        "mode": "merge",
        "apply": bool(flags),
        "result": None,
        "error": error,
        **texts(lookup),
        **about,
    }


def test_a_toml_error_names_the_file_and_the_next_action(tmp_path, capsys):
    path = tmp_path / "policy.toml"
    path.write_text("[repository\n")
    assert cli.main(["status", "--policy", str(path)]) == cli.EXIT_UNUSABLE
    out, err = capsys.readouterr()
    refusal = json.loads(out)
    assert refusal["error"].startswith("Expected ']'") and refusal["policy"] == str(
        path
    )
    assert (
        "not valid TOML" in refusal["cause"]
        and "Correct that line" in refusal["next_action"]
    )
    assert err == (
        f"merge_guard_refused: {refusal['error']}\nmerge_guard_detail: policy={path}\n"
        f"merge_guard_next: {refusal['next_action']}\n"
    )


def test_a_refusal_without_the_table_keeps_its_line_and_has_no_next_action(
    monkeypatch, tmp_path, policy_file, capsys
):
    monkeypatch.setattr(reasons, "DOCUMENT", tmp_path / "missing.md")
    assert (
        cli.main(["status", "--apply", "--policy", str(policy_file)])
        == cli.EXIT_UNUSABLE
    )
    out, err = capsys.readouterr()
    assert err == "merge_guard_refused: status_is_read_only\n"
    assert json.loads(out) == {
        "mode": "status",
        "apply": True,
        "result": None,
        "error": "status_is_read_only",
        "cause": None,
        "next_action": None,
    }


def test_apply_outside_trusted_context_reports_check_detail(
    monkeypatch, policy_file, capsys
):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    code = cli.main(["review", "--apply", "--policy", str(policy_file)])
    out, err = capsys.readouterr()
    assert code == cli.EXIT_UNUSABLE
    assert err.startswith("write_refused_outside_trusted_workflow\n")
    assert "merge_guard_detail: check=not_github_actions\n" in err
    payload = json.loads(out)
    assert payload["error"] == "write_refused_outside_trusted_workflow"
    assert payload["check"] == "not_github_actions"


@pytest.mark.parametrize("argv", [[], ["nosuch"], ["status", "--text"], ["explain"]])
def test_wrong_arguments_print_the_usage_and_no_object(capsys, argv):
    with pytest.raises(SystemExit) as raised:
        cli.main(argv)
    out, err = capsys.readouterr()
    assert (raised.value.code, out) == (cli.EXIT_UNUSABLE, "")
    assert err.startswith("usage: merge-guard ")


def test_json_flag_changes_nothing(monkeypatch, policy_file, capsys):
    monkeypatch.setattr(cli, "GitHub", Recorded().factory)
    monkeypatch.setattr(
        cli, "run_review", lambda api, policy, apply, head: {"heads": {}}
    )
    assert cli.main(["status", "--policy", str(policy_file)]) == cli.EXIT_OK
    plain = capsys.readouterr().out
    assert cli.main(["status", "--json", "--policy", str(policy_file)]) == cli.EXIT_OK
    assert capsys.readouterr().out == plain


def test_version_exits_zero(capsys):
    with pytest.raises(SystemExit) as raised:
        cli.main(["--version"])
    assert raised.value.code == 0
    assert capsys.readouterr().out.startswith("merge-guard ")


def test_the_action_entry_point_still_runs():
    root = Path(__file__).resolve().parents[1]
    done = subprocess.run(
        [sys.executable, str(root / "scripts" / "merge_guard.py"), "--version"],
        capture_output=True,
        text=True,
        cwd=root,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("merge-guard ")


def test_an_unreadable_policy_encoding_is_refused(tmp_path, capsys):
    path = tmp_path / "policy.toml"
    path.write_bytes(b'[repository]\nname = "b\xffd"\n')
    code = cli.main(["status", "--policy", str(path)])
    assert code == cli.EXIT_UNUSABLE
    assert "policy_not_utf8" in capsys.readouterr().err


def test_entrypoint_exits_2_with_clear_message_before_python_3_11():
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[1] / "scripts" / "merge_guard.py"
    code = (
        "import runpy, sys; "
        "sys.version_info = (3, 10, 0, 'final', 0); "
        f"runpy.run_path({str(script)!r}, run_name='__main__')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 2
    assert "3.11" in proc.stderr
    assert "3.10.0" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_a_negative_review_verdict_still_exits_zero(monkeypatch, policy_file, capsys):
    head = "a" * 40
    monkeypatch.setattr(cli, "GitHub", Recorded().factory)
    monkeypatch.setattr(
        cli,
        "run_review",
        lambda api, policy, apply, event_head: {
            "heads": {head: ["pending", "current_head_approval_required"]}
        },
    )
    assert cli.main(["status", "--policy", str(policy_file)]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out) == {
        "mode": "status",
        "apply": False,
        "result": {"heads": {head: ["pending", "current_head_approval_required"]}},
    }


def test_the_merge_envelope_lists_decisions(monkeypatch, policy_file, capsys):
    decision = {
        "number": 7,
        "head": "b" * 40,
        "eligible": False,
        "merged": False,
        "reason": "shared_head",
    }
    monkeypatch.setattr(cli, "GitHub", Recorded().factory)
    monkeypatch.setattr(cli, "run_merge", lambda api, policy, apply: [decision])
    assert cli.main(["merge", "--policy", str(policy_file)]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out) == {
        "mode": "merge",
        "apply": False,
        "result": [decision],
    }


def test_the_action_combinations_reach_the_trusted_context_check(
    monkeypatch, policy_file, capsys
):
    # The action always passes --apply. review and merge must therefore be
    # accepted by the parser and refused by the trust check, not by argparse.
    for name in (
        "GITHUB_REPOSITORY",
        "GITHUB_REF",
        "GITHUB_REF_PROTECTED",
        "GITHUB_EVENT_NAME",
        "GITHUB_WORKFLOW_REF",
    ):
        monkeypatch.delenv(name, raising=False)
    for mode in ("review", "merge"):
        code = cli.main([mode, "--apply", "--policy", str(policy_file)])
        assert code == cli.EXIT_UNUSABLE
        assert "write_refused_outside_trusted_workflow" in capsys.readouterr().err
    # status is CLI-only, and the documented refusal is what the action gets.
    code = cli.main(["status", "--apply", "--policy", str(policy_file)])
    assert code == cli.EXIT_UNUSABLE
    assert "status_is_read_only" in capsys.readouterr().err


def test_help_describes_every_mode():
    text = cli.parser().format_help()
    assert "``" not in text
    for mode in cli.MODES:
        assert mode + ": " in text
    assert "docs/cli.md" in text
    assert ".github/merge-guard.toml" in text


@pytest.mark.parametrize(
    ("argv", "flag", "other"),
    [
        (["status", "--pr", "7"], "--pr", "--text"),
        (["status", "--text"], "--text", "--pr"),
    ],
)
def test_a_wrong_flag_names_only_that_flag(argv, flag, other, capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(argv)
    assert caught.value.code == 2
    message = capsys.readouterr().err.strip().splitlines()[-1]
    assert flag in message
    assert other not in message
