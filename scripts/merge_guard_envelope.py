"""Derive the action's `merged` output and its job summary from the engine's JSON envelope.

`docs/cli.md` owns the envelope, the modes and the exit codes. This script reads
only what the engine already prints (`result[*].merged`), so reporting whether a
run landed a pull request costs no new command-line flag and no second source of
truth for the same fact.

`--summary` writes the same envelope as a table for a person. It is only a view: it
always exits 0, and it shows only numbers, commit ids and codes, never other text.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

CODE = re.compile(r"[a-z][a-z0-9_]{0,79}")
COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
STATES = ("success", "pending", "failure")
NO_RESULT = "The run gave no result that can be read. See the log of the run."


def merged(envelope: dict[str, Any]) -> bool:
    """True only for an applied merge that landed one pull request."""
    if envelope.get("mode") != "merge" or envelope.get("apply") is not True:
        return False
    result = envelope.get("result")
    return isinstance(result, list) and any(
        isinstance(item, dict) and item.get("merged") is True for item in result
    )


def _codes(reason: Any) -> list[str]:
    """The code of a reason, without its detail. The detail counts only where it is a code."""
    code, _, detail = reason.partition(": ") if isinstance(reason, str) else ("", "", "")
    if not CODE.fullmatch(code):
        return []
    nested = code == "required_check_unknown" and CODE.fullmatch(detail)
    return [code, detail] if nested else [code]


def _reason(item: dict[str, Any], codes: list[str]) -> str:
    """The codes, with the detail that the engine gives in its own words."""
    words = [item.get(name) for name in ("mergeability", "error_class")]
    details = [word for word in words if isinstance(word, str) and CODE.fullmatch(word)]
    if type(item.get("http_status")) is int:
        details.append(f"HTTP {item['http_status']}")
    text = ": ".join(f"`{code}`" for code in codes) or "see the log"
    return text + (f" ({', '.join(details)})" if details else "")


def _next(codes: list[str], texts: dict[str, Any]) -> str:
    # The last code is the most exact one.
    return next((texts[code]["next_action"] for code in reversed(codes)
                 if texts.get(code, {}).get("next_action")), "-")


def _open_issues(item: dict[str, Any]) -> str:
    """What to do about the linked issues that can still be open after a merge."""
    unclosed = item.get("issues_unclosed")
    numbers = [value for value in unclosed if type(value) is int] if isinstance(unclosed, list) else []
    if numbers:
        return ("Check these linked issues and close those that are still open: "
                f"{', '.join(f'#{number}' for number in numbers)}.")
    if unclosed or item.get("issues_unread"):
        return "The linked issues could not be read. Check them by hand."
    return "-"


def _merge_row(item: dict[str, Any], texts: dict[str, Any]) -> tuple[str, str, str, str]:
    number = item.get("number")
    name = f"#{number}" if type(number) is int else "-"
    if item.get("merged") is True:
        # The merge landed, so only the linked issues can need work, also after a failed read.
        return (name, "merged", _reason(item, _codes(item.get("merge_error", item.get("reason")))),
                _open_issues(item))
    codes = _codes(item.get("reason"))
    outcome, action = "not merged", _next(codes, texts)
    if item.get("merge_unproven") is True:
        outcome, action = "not known", "The merge can have landed. Look at the pull request first."
    return name, outcome, _reason(item, codes), action


def _review_row(head: str, verdict: Any, texts: dict[str, Any]) -> tuple[str, str, str, str]:
    state, reason = verdict
    codes = _codes(reason)
    return (f"`{head[:12]}`" if COMMIT.fullmatch(head) else "-",
            state if state in STATES else "-", _reason({}, codes), _next(codes, texts))


def summary(envelope: Any, texts: dict[str, Any]) -> str:
    """The envelope as Markdown. ``texts`` is the table of ``merge_guard/reasons.py``."""
    if not isinstance(envelope, dict) or not {"mode", "result"} <= envelope.keys():
        return f"### merge-guard\n\n{NO_RESULT}\n"
    mode, result = envelope["mode"], envelope["result"]
    lines = [f"### merge-guard {mode}" if mode in ("merge", "review") else "### merge-guard", ""]
    if "error" in envelope:
        codes = _codes(envelope["error"])
        # The merge can have landed, so "run again" is not the first thing to do.
        unproven = isinstance(result, list) and any(item.get("merge_unproven") is True for item in result)
        action = "See the table." if unproven else _next(codes, texts)
        lines += [f"The run failed: {_reason(envelope, codes)}. Next action: {action}", ""]
    heads = result.get("heads") if isinstance(result, dict) else None
    if mode == "merge" and isinstance(result, list):
        first, rows = "Pull request", [_merge_row(item, texts) for item in result]
    elif mode == "review" and isinstance(heads, dict):
        first, rows = "Head commit", [_review_row(*item, texts) for item in sorted(heads.items())]
    else:
        return "\n".join(lines if "error" in envelope else [*lines, NO_RESULT, ""])
    if rows:
        lines += [f"| {first} | Outcome | Reason | Next action |", "| --- | --- | --- | --- |"]
        lines += [f"| {' | '.join(row)} |" for row in rows]
    elif "error" not in envelope:
        lines.append("There is no open pull request to decide.")
    return "\n".join([*lines, ""])


def write_summary(envelope_path: str, summary_path: str) -> None:
    """Append the summary. No failure here may change the result of the gate."""
    try:
        # In front of scripts/, where merge_guard.py would hide the package.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from merge_guard import reasons

        try:
            text = summary(json.loads(Path(envelope_path).read_text(encoding="utf-8")),
                           reasons.read())
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            text = summary(None, {})
        with Path(summary_path).open("a", encoding="utf-8") as handle:
            handle.write(text)
    except (OSError, ImportError) as exc:
        print(f"merge-guard: no job summary ({type(exc).__name__})", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    if len(args) == 4 and args[1] == "--summary":
        write_summary(args[2], args[3])
        return 0
    if len(args) != 3:
        print("merge_guard_refused: envelope_arguments", file=sys.stderr)
        return 2
    envelope_path, output_path = Path(args[1]), Path(args[2])
    try:
        envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        # Fail closed: an unreadable envelope must never read as a merge.
        print("merge_guard_refused: envelope_unreadable", file=sys.stderr)
        return 1
    with output_path.open("a", encoding="utf-8") as handle:
        handle.write(f"merged={'true' if merged(envelope) else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
