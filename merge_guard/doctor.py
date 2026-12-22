"""``doctor``: compare a GitHub repository's settings with what the gate needs.

It only reads. A setting that could not be read is ``not_checked``, never ``ok``.
GitHub answers 404 also to a token without the permission, so a failed read proves
nothing: only an answer can make a problem.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Iterator
from functools import cached_property
from typing import Any
from urllib.parse import quote

from . import policy as mg
from . import reasons
from .forge import ApiError
from .github import GitHub

#: A code, and the names of the settings that it is about.
Problem = tuple[str, list[str]]
#: The action itself, not one of its other actions or a reusable workflow.
_PIN = re.compile(r"""^\s*(?:-\s+)?uses:\s*["']?mikomiel/merge-guard@([^\s"'#]+)""", re.MULTILINE | re.IGNORECASE)
#: The one code that says that an answer was read and still proves nothing.
NO_PIN = "setup_pin_not_found"


class _Setup:
    """The settings, each read once, when a check asks for it."""

    def __init__(self, api: GitHub, policy: mg.Policy) -> None:
        self.api, self.policy = api, policy
        self.path = f"branches/{quote(policy.base_branch, safe='')}"
        self.workflows = (policy.review_workflow, policy.merge_workflow)

    def files(self, name: str = "") -> Any:
        """The workflow directory of the base branch, or one file in it."""
        return self.api.request(f"contents/.github/workflows{name and '/' + quote(name, safe='')}"
                                f"?ref={quote(self.policy.base_branch, safe='')}")

    @cached_property
    def branch(self) -> dict[str, Any]:
        branch = self.api.request(self.path)
        if type(branch["protected"]) is not bool or type(branch["protection"]["enabled"]) is not bool:
            raise ApiError("setup_answer_unusable")
        return branch

    @property
    def classic(self) -> bool:
        """Whether the branch has a protection rule that is not a ruleset."""
        return self.branch["protection"]["enabled"]

    @cached_property
    def rules(self) -> list[dict[str, Any]]:
        """What the active rulesets require of the checks."""
        rules = self.api.pages(f"rules/{self.path}")
        if self.branch["protected"] and not self.classic and not rules:
            raise ApiError("setup_answer_unusable")  # Something protects it that is not visible.
        return [rule["parameters"] for rule in rules if rule["type"] == "required_status_checks"]


def _reviewer(setup: _Setup) -> Iterator[Problem]:
    account = setup.api.call(f"user/{setup.policy.reviewer_id}")
    if not mg.is_configured_reviewer(account, setup.policy):
        yield "setup_reviewer_mismatch", [account["login"], account["type"]]


def _base_branch(setup: _Setup) -> Iterator[Problem]:
    default = setup.api.call(f"repos/{setup.policy.repository}")["default_branch"]
    if default != setup.policy.base_branch:
        yield "setup_base_not_default", [default]
    if not setup.branch["protected"]:
        yield "setup_base_not_protected", [setup.policy.base_branch]


def _required_checks(setup: _Setup) -> Iterator[Problem]:
    sources: dict[str, set[Any]] = {}
    if setup.classic:
        for check in setup.branch["protection"]["required_status_checks"]["checks"]:
            sources.setdefault(check["context"], set()).add(check["app_id"])
    for rule in setup.rules:
        for check in rule["required_status_checks"]:
            sources.setdefault(check["context"], set()).add(check.get("integration_id"))
    needed = dict.fromkeys((*setup.policy.required_checks, setup.policy.gate_context))
    missing = [name for name in needed if name not in sources]
    if missing:
        yield "setup_check_not_required", missing
    unbound = [name for name in needed if mg.ACTIONS_APP_ID not in sources.get(name, {mg.ACTIONS_APP_ID})]
    if unbound:
        yield "setup_check_source_not_actions", unbound


def _strict(setup: _Setup) -> Iterator[Problem]:
    if any(rule["strict_required_status_checks_policy"] is True for rule in setup.rules):
        return
    if setup.classic:
        checks = setup.api.request(f"{setup.path}/protection").get("required_status_checks")
        if checks and checks["strict"] is True:
            return
    yield "setup_not_strict", [setup.policy.base_branch]


def _workflows(setup: _Setup) -> Iterator[Problem]:
    # GitHub still lists a workflow as active when its file is gone from the branch.
    files = setup.files()
    if not isinstance(files, list):
        raise ApiError("setup_answer_unusable")
    present = {item["name"] for item in files}
    for name in setup.workflows:
        if name not in present:
            yield "setup_workflow_missing", [name]
            continue
        path = f"actions/workflows/{quote(name, safe='')}"
        state = setup.api.request(path)["state"]
        if state != "active":
            yield "setup_workflow_disabled", [name, state]
        latest: dict[str, Any] = {}
        for run in setup.api.request(f"{path}/runs?per_page=100")["workflow_runs"]:
            latest.setdefault(run["event"], run["conclusion"])
        if not latest:
            yield "setup_workflow_never_ran", [name]
        blocked = sorted(event for event, end in latest.items() if end == "startup_failure")
        if blocked:
            yield "setup_workflow_not_started", [name, *blocked]


def _pins(setup: _Setup) -> Iterator[Problem]:
    different: set[str] = set()
    for name in setup.workflows:
        pins = _PIN.findall(base64.b64decode(setup.files(name)["content"]).decode())
        different.update(pins)
        if not pins:
            yield NO_PIN, [name]
        elif not all(mg.valid_sha(pin) and pin.strip("0") for pin in pins):
            yield "setup_pin_not_a_commit", [name]
    if len(different) > 1:
        yield "setup_pins_differ", sorted(different)


#: Each check, and the permissions that a token needs for it.
CHECKS: dict[str, tuple[Callable[[_Setup], Iterator[Problem]], str | None]] = {
    "reviewer": (_reviewer, None),
    "base_branch": (_base_branch, "Contents: read"),
    "required_checks": (_required_checks, "Contents: read"),
    "strict": (_strict, "Contents: read, Administration: read"),
    "workflows": (_workflows, "Contents: read, Actions: read"),
    "pins": (_pins, "Contents: read"),
}


def run_doctor(api: GitHub, policy: mg.Policy) -> dict[str, Any]:
    """Every difference between the setup and what the gate needs. Nothing is written."""
    setup = _Setup(api, policy)
    results: list[dict[str, Any]] = []
    for name, (check, needs) in CHECKS.items():
        found: list[dict[str, Any]] = []
        try:
            for code, names in check(setup):
                if not all(isinstance(item, str) for item in names):
                    raise ApiError("setup_answer_unusable")
                state = {"state": "not_checked", "needs": None} if code == NO_PIN else {"state": "problem"}
                found.append({"check": name, **state, "code": code, "names": names})
        except (ApiError, AttributeError, KeyError, TypeError, ValueError) as exc:
            error = exc if isinstance(exc, ApiError) else ApiError("setup_answer_unusable")
            found.append({"check": name, "state": "not_checked", "code": str(error),
                          "needs": needs, **error.detail})
        results += reasons.describe(found) or [{"check": name, "state": "ok"}]
    states = [item["state"] for item in results]
    return {"ok": set(states) == {"ok"}, "problems": states.count("problem"),
            "not_checked": states.count("not_checked"), "checks": results}
