"""The merge-guard command line: the consumer contract.

``docs/cli.md`` documents the modes, the JSON envelope, the exit codes and the
policy schema; ``tests/test_contract.py`` pins them. Changing any of them is a
breaking change, not a cleanup.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

from . import __version__
from . import policy as mg
from .engine import (
    ApiError,
    MergeRunFailed,
    run_batch,
    run_explain,
    run_merge,
    run_review,
    trusted_context,
)
from .forgejo import Forgejo
from .github import GitHub

MODES = ("status", "review", "merge", "batch", "explain")
#: The modes that never write, and how each one refuses ``--apply``.
READ_ONLY = {"status": "status_is_read_only", "batch": "batch_is_read_only",
             "explain": "explain_is_read_only"}

#: The run completed. It does NOT mean the verdict was positive: the verdict is
#: in the JSON ``result`` and in the forge status. Never gate on this code.
EXIT_OK = 0
#: An operation failed after the inputs were accepted (API, postcondition).
EXIT_OPERATIONAL = 1
#: The inputs are unusable, or a write was attempted outside a trusted context.
EXIT_UNUSABLE = 2


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="merge-guard", description=__doc__)
    result.add_argument("mode", choices=MODES)
    result.add_argument("--policy", default=".github/merge-guard.toml")
    result.add_argument("--forge", choices=mg.FORGES,
                        help="the forge, when the policy file does not name it")
    result.add_argument("--apply", action="store_true",
                        help="publish or merge; trusted default-branch workflow only")
    result.add_argument("--json", action="store_true",
                        help="machine output; already the default, accepted explicitly")
    result.add_argument("--pr", type=int, metavar="N",
                        help="explain: the number of the pull request")
    result.add_argument("--text", action="store_true",
                        help="explain: a short text for a person instead of JSON")
    result.add_argument("--version", action="version",
                        version=f"merge-guard {__version__}")
    return result


def read_policy(path: str) -> mg.Policy:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    return mg.load_policy(data)


def explanation(result: dict[str, Any], error: str | None) -> str:
    """The result of ``explain`` for a person."""
    head = f" at {result['head'][:12]}" if result["head"] else ""
    verdict = "would merge it" if result["eligible"] else "would not merge it"
    lines = [f"Pull request {result['number']}{head}: the gate {verdict}."]
    for count, item in enumerate(result["blockers"], 1):
        state = f" ({item['mergeability']})" if "mergeability" in item else ""
        lines += ["", f"{count}. {item['code']}{state}"]
        texts = (("Cause", item["cause"]), ("Next", item["next_action"]))
        lines += [f"   {label}: {text}" for label, text in texts if text]
    if error:
        lines += ["", f"A read failed ({error}), so there can be more blockers."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    known = parser()
    args = known.parse_args(argv)
    if args.apply and args.mode in READ_ONLY:
        print(f"merge_guard_refused: {READ_ONLY[args.mode]}", file=sys.stderr)
        return EXIT_UNUSABLE
    if args.mode == "explain":
        if args.pr is None or args.pr < 1:
            known.error("explain needs --pr with the number of a pull request")
    elif args.pr is not None or args.text:
        known.error("--pr and --text belong to explain")
    try:
        policy = read_policy(args.policy)
    except UnicodeDecodeError:
        print("merge_guard_refused: policy_not_utf8", file=sys.stderr)
        return EXIT_UNUSABLE
    except (OSError, tomllib.TOMLDecodeError, mg.Unusable) as exc:
        print(f"merge_guard_refused: {exc}", file=sys.stderr)
        return EXIT_UNUSABLE
    try:
        policy = mg.require_forge(policy, args.forge)
    except mg.Unusable as exc:
        print(f"merge_guard_refused: {exc}", file=sys.stderr)
        return EXIT_UNUSABLE
    # The trusted context is a GitHub workflow context. A Forgejo write needs a
    # trust argument of its own, which this release does not define, so no
    # context makes one: that is its own code, not the trusted-context refusal.
    if args.apply and policy.forge == "forgejo":
        print("merge_guard_refused: forgejo_write_unsupported", file=sys.stderr)
        return EXIT_UNUSABLE
    if args.apply and not trusted_context(policy, args.mode):
        print("write_refused_outside_trusted_workflow", file=sys.stderr)
        return EXIT_UNUSABLE
    try:
        api = (GitHub(policy, apply=args.apply) if policy.forge == "github"
               else Forgejo.from_environment(policy, apply=args.apply))
    except mg.Unusable as exc:
        print(f"merge_guard_refused: {exc}", file=sys.stderr)
        return EXIT_UNUSABLE

    def envelope(result: Any, **extra: Any) -> str:
        if args.text:
            return explanation(result, extra.get("error"))
        return json.dumps({"mode": args.mode, "apply": args.apply, "result": result, **extra},
                          sort_keys=True)

    try:
        if args.mode == "review":
            result = run_review(api, policy, args.apply, os.environ.get("EVENT_HEAD"))
        elif args.mode == "merge":
            result = run_merge(api, policy, args.apply)
        elif args.mode == "batch":
            result = run_batch(api, policy)
        elif args.mode == "explain":
            result = run_explain(api, policy, args.pr)
        else:
            result = run_review(api, policy, False, None)
    except (ApiError, mg.Unusable) as exc:
        if isinstance(exc, MergeRunFailed):
            print(envelope(exc.decisions, error=str(exc), **exc.detail))
        print(f"merge_guard_refused: {exc}", file=sys.stderr)
        if isinstance(exc, ApiError) and exc.detail:
            print("merge_guard_detail:", *(f"{name}={value}" for name, value
                                           in exc.detail.items()), file=sys.stderr)
        return EXIT_OPERATIONAL
    print(envelope(result))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
