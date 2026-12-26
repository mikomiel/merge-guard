"""The ``merged`` output comes from the envelope the engine already prints.

`docs/cli.md` owns the envelope and the modes; this pins only the derivation, so a
consumer can gate a release on "this run landed something" without a new flag.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "merge_guard_envelope.py"


def _module():
    spec = importlib.util.spec_from_file_location("merge_guard_envelope", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(tmp_path: Path, envelope: object) -> tuple[int, str]:
    source = tmp_path / "envelope.json"
    source.write_text(json.dumps(envelope), encoding="utf-8")
    output = tmp_path / "output"
    output.write_text("", encoding="utf-8")
    code = _module().main(["envelope", str(source), str(output)])
    return code, output.read_text(encoding="utf-8")


def test_an_applied_merge_that_landed_a_pull_request_reports_true(tmp_path):
    envelope = {
        "mode": "merge",
        "apply": True,
        "result": [{"number": 1, "merged": False}, {"number": 2, "merged": True}],
    }
    assert _run(tmp_path, envelope) == (0, "merged=true\n")


def test_a_sweep_that_landed_nothing_reports_false(tmp_path):
    envelope = {"mode": "merge", "apply": True, "result": [{"number": 1, "merged": False}]}
    assert _run(tmp_path, envelope) == (0, "merged=false\n")


def test_an_empty_merge_result_reports_false(tmp_path):
    envelope = {"mode": "merge", "apply": True, "result": []}
    assert _run(tmp_path, envelope) == (0, "merged=false\n")


def test_a_truthy_non_boolean_never_reports_a_merge(tmp_path):
    # The engine prints real booleans; a string must not be read as one.
    envelope = {"mode": "merge", "apply": True, "result": [{"merged": "true"}]}
    assert _run(tmp_path, envelope) == (0, "merged=false\n")


def test_a_result_that_is_not_a_list_reports_false(tmp_path):
    envelope = {"mode": "merge", "apply": True, "result": {"merged": True}}
    assert _run(tmp_path, envelope) == (0, "merged=false\n")


def test_a_review_run_never_claims_a_merge(tmp_path):
    envelope = {"mode": "review", "apply": True, "result": [{"merged": True}]}
    assert _run(tmp_path, envelope) == (0, "merged=false\n")


def test_a_dry_run_never_claims_a_merge(tmp_path):
    envelope = {"mode": "merge", "apply": False, "result": [{"merged": True}]}
    assert _run(tmp_path, envelope) == (0, "merged=false\n")


def test_a_refusal_never_reports_a_merge(tmp_path):
    refusal = {"mode": "merge", "apply": True, "result": None, "error": "github_api_failed"}
    assert _run(tmp_path, refusal) == (0, "merged=false\n")


def test_an_unreadable_envelope_fails_closed_without_writing_an_output(tmp_path):
    output = tmp_path / "output"
    output.write_text("", encoding="utf-8")
    code = _module().main(["envelope", str(tmp_path / "missing.json"), str(output)])
    assert code == 1
    assert output.read_text(encoding="utf-8") == ""


def test_malformed_json_fails_closed_without_writing_an_output(tmp_path):
    source = tmp_path / "envelope.json"
    source.write_text("{not json", encoding="utf-8")
    output = tmp_path / "output"
    output.write_text("", encoding="utf-8")
    code = _module().main(["envelope", str(source), str(output)])
    assert code == 1
    assert output.read_text(encoding="utf-8") == ""


HEAD = "a" * 40
EVIL = "x](http://evil.example) | <img src=x> @someone"


def _summary(tmp_path: Path, output: object) -> str:
    """The summary of one run, written by the command that ``action.yml`` runs."""
    source, target = tmp_path / "envelope.json", tmp_path / "summary.md"
    source.write_text(output if isinstance(output, str) else json.dumps(output), encoding="utf-8")
    target.write_text("before\n", encoding="utf-8")
    done = subprocess.run([sys.executable, str(SCRIPT), "--summary", str(source), str(target)],
                          capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    text = target.read_text(encoding="utf-8")
    assert text.startswith("before\n")
    return text.removeprefix("before\n")


def _merge(*result: dict[str, object], **extra: object) -> dict[str, object]:
    return {"mode": "merge", "apply": True, "result": list(result), **extra}


def test_the_summary_of_a_merge_run_has_a_row_for_each_pull_request(tmp_path):
    text = _summary(tmp_path, _merge(
        {"number": 6, "merged": False, "reason": "current_head_approval_required"},
        {"number": 7, "merged": False, "reason": "mergeability_not_clean",
         "mergeability": "not_computed"},
        {"number": 8, "merged": False, "reason": "github_api_failed",
         "error_class": "http_error", "http_status": 403},
        {"number": 9, "merged": True, "reason": "eligible"}))
    assert text.startswith("### merge-guard merge\n\n| Pull request | Outcome | Reason | Next action |\n")
    assert ("| #6 | not merged | `current_head_approval_required` "
            "| Request a review of this head from the configured reviewer.") in text
    assert "| #7 | not merged | `mergeability_not_clean` (not_computed) | Resolve conflicts" in text
    assert "| #8 | not merged | `github_api_failed` (http_error, HTTP 403) | On GitHub, outside a workflow" in text
    assert text.endswith("| #9 | merged | `eligible` | - |\n")


def test_the_summary_does_not_ask_for_a_new_run_after_a_merge_that_can_have_landed(tmp_path):
    text = _summary(tmp_path, _merge(
        {"number": 1, "merged": True, "reason": "eligible", "merge_error": "github_api_failed"},
        {"number": 2, "merged": False, "reason": "github_api_failed", "merge_unproven": True},
        error="github_api_failed", error_class="http_error", http_status=502))
    assert "The run failed: `github_api_failed` (http_error, HTTP 502). Next action: See the table." in text
    assert "run again" not in text.lower()
    assert "| #1 | merged | `github_api_failed` | - |" in text
    assert "| #2 | not known | `github_api_failed` | The merge can have landed. Look at" in text


@pytest.mark.parametrize(("fields", "action"), [
    ({"issues_unclosed": [11, 12]},
     "Check these linked issues and close those that are still open: #11, #12."),
    ({"issues_unclosed": [EVIL, 11, True, None]},
     "Check these linked issues and close those that are still open: #11."),
    ({"issues_unclosed": [EVIL]}, "The linked issues could not be read. Check them by hand."),
    ({"issues_unclosed": EVIL}, "The linked issues could not be read. Check them by hand."),
    ({"issues_unread": True}, "The linked issues could not be read. Check them by hand."),
    ({"issues_closed": [11]}, "-"),
])
def test_the_summary_names_linked_issues_that_can_still_be_open(tmp_path, fields, action):
    text = _summary(tmp_path, _merge({"number": 1, "merged": True, "reason": "eligible", **fields}))
    assert text.endswith(f"| #1 | merged | `eligible` | {action} |\n")


def test_the_summary_of_a_review_run_has_a_row_for_each_head(tmp_path):
    text = _summary(tmp_path, {"mode": "review", "apply": True, "result": {"heads": {
        HEAD: ["success", "approved_at_head"],
        "b" * 40: ["pending", "required_check_missing: secret job"],
        "c" * 40: ["pending", "required_check_unknown: github_response_unreadable"]}}})
    assert "| Head commit | Outcome | Reason | Next action |" in text
    assert "| `aaaaaaaaaaaa` | success | `approved_at_head` | - |" in text
    assert "| `bbbbbbbbbbbb` | pending | `required_check_missing` | Check that" in text
    assert "secret job" not in text
    assert "| `required_check_unknown`: `github_response_unreadable` | Run again |" in text


def test_the_summary_shows_the_error_of_the_run_and_keeps_the_decisions(tmp_path):
    text = _summary(tmp_path, _merge({"number": 3, "merged": False, "reason": "shared_head"},
                                     error="github_api_failed", error_class="timeout"))
    assert "The run failed: `github_api_failed` (timeout). Next action: On GitHub, outside a workflow" in text
    assert "| #3 | not merged | `shared_head` |" in text
    refusal = {"mode": "review", "apply": True, "result": None, "error": "[Errno 2] no: 'a.toml'"}
    assert _summary(tmp_path, refusal) == (
        "### merge-guard review\n\nThe run failed: see the log. Next action: -\n")


@pytest.mark.parametrize("output", [
    {"mode": "merge", "apply": True, "result": []},
    {"mode": "review", "apply": True, "result": {"heads": {}}}])
def test_the_summary_says_when_there_is_no_pull_request(tmp_path, output):
    assert _summary(tmp_path, output).endswith("\n\nThere is no open pull request to decide.\n")


@pytest.mark.parametrize("output", [
    "", "{not json", "[" * 100_000, "[]", "{}", _merge({"number": 1}, "text"),
    {"mode": "merge", "result": None}, {"mode": "review", "result": {"heads": {HEAD: "pending"}}}])
def test_output_that_is_no_result_points_to_the_log(tmp_path, output):
    text = _summary(tmp_path, output)
    assert "The run gave no result that can be read. See the log of the run." in text
    assert "|" not in text


def test_only_numbers_commit_ids_and_codes_reach_the_summary(tmp_path):
    fields = ("number", "reason", "merge_error", "mergeability", "error_class", "http_status",
              "head", "title")
    item = dict.fromkeys(fields, EVIL)
    outputs = [
        _merge({**item, "merged": False}, {**item, "merged": True}, error=EVIL, error_class=EVIL),
        _merge({"number": 1, "reason": f"required_check_unknown: {EVIL}"}),
        {"mode": EVIL, "result": None, "error": f"eligible\n{EVIL}"},
        {"mode": "review", "result": {"heads": {EVIL: [EVIL, EVIL], f"{HEAD}\n": ["x", "a\n"]}}}]
    for output in outputs:
        text = _summary(tmp_path, output)
        assert text.startswith("### merge-guard")
        assert not [part for part in ("evil", "img", "someone", HEAD[:12]) if part in text]


def test_a_summary_that_cannot_be_written_does_not_fail_the_step(tmp_path, capsys):
    source = tmp_path / "envelope.json"
    source.write_text(json.dumps(_merge()), encoding="utf-8")
    for target in (str(tmp_path), "", str(tmp_path / "absent" / "file")):
        assert _module().main(["envelope", "--summary", str(source), target]) == 0
        assert "merge-guard: no job summary" in capsys.readouterr().err
