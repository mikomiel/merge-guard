#!/usr/bin/env python3
"""Run the real gate on recorded, made-up GitHub answers: ``python3 scripts/demo.py``.

Each scene is a case of ``tests/fixtures/forge/github``. ``tests/forge_replay.py``
replays it, so nothing here decides anything. It needs a clone, Python 3.11 or
newer and nothing else. Exit 1 when a scene does not end as its case expects.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Before scripts/, which has a merge_guard.py that would hide the package.
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

if sys.version_info < (3, 11):  # noqa: UP036 - a person can start this with any Python
    sys.exit(f"demo: Python 3.11 or newer is needed, and this is {sys.version.split()[0]}")

import forge_replay

from merge_guard import reasons

SCENES = (
    ("approval-on-older-head",
     "A commit was pushed after the approval, so the approval is for an older commit."),
    ("approved-at-head",
     "The same pull request, now approved at its current commit."),
    ("merge-required-check-failed",
     "The current commit is approved, but the required check failed on it."),
    ("merge-sensitive-path",
     "Approved, but the pull request changes a script, outside the allowed paths."),
    ("merge-eligible",
     "Approved, checks green, and only allowed paths changed."),
)


def wrapped(label: str, text: str) -> str:
    return textwrap.fill(f"{label}: {text}", width=88, initial_indent="   ",
                         subsequent_indent="     ", break_long_words=False,
                         break_on_hyphens=False)


def decision(mode: str, result: object) -> tuple[str, str]:
    """What the engine returned, in words, and its code."""
    if mode == "merge":
        item = result[0]
        verdict = ("would merge (dry run, nothing is merged)" if item["eligible"]
                   else "would NOT merge")
        return verdict, item["reason"]
    state, code = next(iter(result["heads"].values()))
    return f"review status is {state}", code


def show(number: int, name: str, situation: str) -> bool:
    """Print one scene, and say whether it ended as its case file expects."""
    case = forge_replay.load(forge_replay.CASES / "github" / f"{name}.json")
    # The replay patches subprocess.run, so no gh process starts.
    real_run = subprocess.run
    try:
        outcome, unused = forge_replay.replay(case, types.SimpleNamespace(setattr=setattr))
    except AssertionError as error:
        print(f"demo: scene {name} did not end as its case file expects: {error}", file=sys.stderr)
        return False
    finally:
        subprocess.run = real_run
    print(f"\n{number}. {situation}")
    if "result" in outcome:
        verdict, code = decision(case["run"]["mode"], outcome["result"])
    else:
        verdict, code = "refused", outcome["refusal"]
    print(f"   Gate: {verdict} - {code}")
    texts = reasons.describe([{"code": code}])[0]
    for label, key in (("Cause", "cause"), ("Next", "next_action")):
        if texts[key]:
            print(wrapped(label, texts[key]))
    if outcome == case["expect"] and not unused:
        return True
    print(f"demo: scene {name} did not end as its case file expects", file=sys.stderr)
    return False


def main() -> int:
    print("merge-guard decides whether a pull request may merge without a person. It needs an")
    print("approval and green checks on the exact current commit, and only allowed paths changed.")
    print("Its `review` status shows whether the approval counts.")
    print("\nOffline demo: the real engine decides five recorded cases. Nothing is contacted, and")
    print("all the data is made up.")
    ended_as_expected = [show(number, *scene) for number, scene in enumerate(SCENES, 1)]
    print("\nNext: README.md says what the gate checks.")
    print("To install it on your repository, follow docs/setup.md.")
    return 0 if all(ended_as_expected) else 1


if __name__ == "__main__":
    sys.exit(main())
