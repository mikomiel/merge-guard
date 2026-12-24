"""``doctor``: compare a GitHub repository's settings with what the gate needs.

It only reads. A setting that could not be read is ``not_checked``, never ``ok``.
GitHub answers 404 also to a token without the permission, so a failed read proves
nothing: only an answer can make a problem.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Iterator
from datetime import datetime
from functools import cached_property, partial
from typing import Any
from urllib.parse import quote

from . import policy as mg
from . import reasons
from .forge import ApiError
from .github import GitHub

#: A code, and the names of the settings that it is about.
Problem = tuple[str, list[str]]
#: What an answer that cannot be used raises.
_UNUSABLE = (ApiError, AttributeError, KeyError, TypeError, ValueError)
#: The action itself, not one of its other actions or a reusable workflow.
_PIN = re.compile(r"""^\s*(?:-\s+)?uses:\s*["']?mikomiel/merge-guard@([^\s"'#]+)""", re.MULTILINE | re.IGNORECASE)
#: The one code that says that an answer was read and still proves nothing.
NO_PIN = "setup_pin_not_found"
#: The one form of a time of GitHub that is read here. Such times sort as text.
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
#: One failed run is not enough: `review` exits 1 on purpose for a pull request that it cannot read.
_FAILED_IN_A_ROW = 3


class _Setup:
    """The settings, each read once, when a check asks for it."""

    def __init__(self, api: GitHub, policy: mg.Policy) -> None:
        self.api, self.policy = api, policy
        self.path = f"branches/{quote(policy.base_branch, safe='')}"
        self.workflows = (policy.review_workflow, policy.merge_workflow)
        self.needed = dict.fromkeys((*policy.required_checks, policy.gate_context))
        #: The ``workflows`` check fills this from the runs that it reads.
        self.last_success_at: dict[str, str | None] = dict.fromkeys(self.workflows)

    def files(self, name: str = "") -> Any:
        """The workflow directory of the base branch, or one file in it."""
        return self.api.request(f"contents/.github/workflows{name and '/' + quote(name, safe='')}"
                                f"?ref={quote(self.policy.base_branch, safe='')}")

    @cached_property
    def repo(self) -> dict[str, Any]:
        return self.api.call(f"repos/{self.policy.repository}")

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
    def protection(self) -> dict[str, Any]:
        """The classic rule in full."""
        return self.api.request(f"{self.path}/protection")

    def allows(self, setting: str) -> bool:
        """Whether the classic rule, or the lack of one, leaves this open."""
        if not self.classic:
            return True
        return _enabled(self.protection[setting])

    @cached_property
    def active_rules(self) -> list[dict[str, Any]]:
        """The rules of the active rulesets for the base branch."""
        rules = self.api.pages(f"rules/{self.path}")
        if self.branch["protected"] and not self.classic and not rules:
            raise ApiError("setup_answer_unusable")  # Something protects it that is not visible.
        return rules

    @property
    def rules(self) -> list[dict[str, Any]]:
        """What the active rulesets require of the checks."""
        return [rule["parameters"] for rule in self.active_rules if rule["type"] == "required_status_checks"]

    @property
    def classic_level(self) -> str:
        """For whom the classic rule requires its checks. "off": it requires no check."""
        level = self.branch["protection"]["required_status_checks"]["enforcement_level"]
        if level not in ("everyone", "non_admins", "off"):
            raise ApiError("setup_answer_unusable")
        return level

    def gives(self, rule: dict[str, Any]) -> set[Any]:
        """What the gate needs and this rule of a ruleset requires: the type of a block, "strict",
        or ("check", name) for each check from GitHub Actions."""
        if rule["type"] in ("non_fast_forward", "deletion"):
            return {rule["type"]}
        if rule["type"] != "required_status_checks":
            return set()
        checks = rule["parameters"]
        # Without a check, GitHub has nothing to run on an up-to-date branch.
        strict = checks["strict_required_status_checks_policy"] is True and checks["required_status_checks"]
        return {("check", check["context"]) for check in checks["required_status_checks"]
                if check.get("integration_id") == mg.ACTIONS_APP_ID and check["context"] in self.needed
                } | ({"strict"} if strict else set())


def _enabled(setting: dict[str, Any]) -> bool:
    """The switch of one setting of a classic rule."""
    if type(setting["enabled"]) is not bool:
        raise ApiError("setup_answer_unusable")
    return setting["enabled"]


def _ruleset(rule: dict[str, Any]) -> int:
    """The number of the ruleset that a rule belongs to."""
    number = rule["ruleset_id"]
    if type(number) is not int:
        raise ApiError("setup_answer_unusable")
    return number


def _reviewer(setup: _Setup) -> Iterator[Problem]:
    account = setup.api.call(f"user/{setup.policy.reviewer_id}")
    if not mg.is_configured_reviewer(account, setup.policy):
        yield "setup_reviewer_mismatch", [account["login"], account["type"]]


def _repository(setup: _Setup) -> Iterator[Problem]:
    # GitHub also answers to another letter case and to an old name. The gate compares exactly.
    name = setup.repo["full_name"]
    if name != setup.policy.repository:
        yield "setup_repository_mismatch", [name]


def _rulesets_without(setup: _Setup, method: str) -> Iterator[str]:
    """The number of each active ruleset for the base branch that does not allow ``method``."""
    for rule in setup.active_rules:
        if rule["type"] == "pull_request":
            methods = rule["parameters"]["allowed_merge_methods"]
            if not isinstance(methods, list) or not methods:
                raise ApiError("setup_answer_unusable")
            if method not in methods:
                yield str(_ruleset(rule))


def _squash_merge(setup: _Setup) -> Iterator[Problem]:
    allowed = setup.repo.get("allow_squash_merge")
    if allowed is False:
        yield "setup_squash_not_allowed", [setup.policy.repository]
    for number in _rulesets_without(setup, "squash"):
        yield "setup_ruleset_blocks_squash", [number]
    # Last, because GitHub hides this setting from most tokens, and the rules from none.
    if type(allowed) is not bool:
        raise ApiError("setup_answer_unusable")


def _merge_commit(setup: _Setup) -> Iterator[Problem]:
    allowed = setup.repo.get("allow_merge_commit")
    if allowed is False:
        yield "setup_merge_commit_not_allowed", [setup.policy.repository]
    for number in _rulesets_without(setup, "merge"):
        yield "setup_ruleset_blocks_merge_commit", [number]
    for rule in setup.active_rules:
        if rule["type"] == "required_linear_history":
            yield "setup_linear_history_required", [str(_ruleset(rule))]
    # The two that a token can lack the right for come last.
    if setup.classic and _enabled(setup.protection["required_linear_history"]):
        yield "setup_linear_history_required", [setup.policy.base_branch]
    if type(allowed) is not bool:
        raise ApiError("setup_answer_unusable")


def _base_branch(setup: _Setup) -> Iterator[Problem]:
    default = setup.repo["default_branch"]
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
    missing = [name for name in setup.needed if name not in sources]
    if missing:
        yield "setup_check_not_required", missing
    unbound = [name for name in setup.needed if mg.ACTIONS_APP_ID not in sources.get(name, {mg.ACTIONS_APP_ID})]
    if unbound:
        yield "setup_check_source_not_actions", unbound


def _strict(setup: _Setup) -> Iterator[Problem]:
    if any(rule["strict_required_status_checks_policy"] is True for rule in setup.rules):
        return
    if setup.classic:
        checks = setup.protection.get("required_status_checks")
        if checks and checks["strict"] is True:
            return
    yield "setup_not_strict", [setup.policy.base_branch]


def _protection(setup: _Setup) -> Iterator[Problem]:
    branch = setup.policy.base_branch
    given = set().union(*map(setup.gives, setup.active_rules))
    # The classic rule matters to administrators only where no ruleset requires the same.
    if (setup.classic and not given >= {"strict", *(("check", name) for name in setup.needed)}
            and setup.classic_level == "non_admins"):
        yield "setup_admins_can_bypass", [branch]
    if "non_fast_forward" not in given and setup.allows("allow_force_pushes"):
        yield "setup_force_push_allowed", [branch]
    if "deletion" not in given and setup.allows("allow_deletions"):
        yield "setup_deletion_allowed", [branch]


def _ruleset_bypass(setup: _Setup) -> Iterator[Problem]:
    given: dict[int, set[Any]] = {}
    for rule in setup.active_rules:
        if needs := setup.gives(rule):
            given.setdefault(_ruleset(rule), set()).update(needs)
    wanted = set().union(*given.values())

    def no_bypass(number: int, harmless: tuple[str, ...]) -> bool:
        # GitHub leaves the list out for a token that cannot change the ruleset.
        actors = setup.api.request(f"rulesets/{number}")["bypass_actors"]
        if not isinstance(actors, list):
            raise ApiError("setup_answer_unusable")
        return all(actor["bypass_mode"] in harmless for actor in actors)

    def binds_admins() -> bool:
        enabled = setup.protection["enforce_admins"]["enabled"]
        if type(enabled) is not bool:
            raise ApiError("setup_answer_unusable")
        return enabled

    # Each source, what it gives, and whether that holds for everyone.
    sources: list[tuple[set[Any], Callable[[], bool]]] = []
    if setup.classic:
        checks = setup.branch["protection"]["required_status_checks"]["checks"]
        sources = [
            ({("check", check["context"]) for check in checks if check["app_id"] == mg.ACTIONS_APP_ID},
             lambda: setup.classic_level == "everyone"),
            ({"strict"}, lambda: setup.classic_level == "everyone"
             and setup.protection["required_status_checks"]["strict"] is True),
            # GitHub does not say clearly that these two hold for exempt administrators.
            ({"non_fast_forward"}, lambda: binds_admins() and not setup.allows("allow_force_pushes")),
            ({"deletion"}, lambda: binds_admins() and not setup.allows("allow_deletions"))]
    blocks = {"non_fast_forward", "deletion"}
    for number, needs in given.items():
        # A bypass for pull requests only allows no push, so these blocks still hold.
        sources += [(needs & blocks, partial(no_bypass, number, ("pull_request",))),
                    (needs - blocks, partial(no_bypass, number, ()))]

    held: set[Any] = set()
    unread: list[tuple[set[Any], Exception]] = []
    for needs, holds in sources:
        if needs & wanted <= held:
            continue
        try:
            if holds():
                held |= needs
        except _UNUSABLE as exc:
            unread.append((needs, exc))
    # A source that could not be read may still hold, so what it gives proves no problem.
    lost = wanted - held.union(*(needs for needs, _ in unread))
    if lost:
        yield "setup_ruleset_bypass", [str(number) for number in sorted(given) if given[number] & lost]
    for needs, error in unread:
        if needs & wanted - held:
            raise error


def _created(run: dict[str, Any]) -> str:
    """When GitHub created the run."""
    value = run["created_at"]
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ApiError("setup_answer_unusable")
    datetime.fromisoformat(value)  # A time that does not exist raises ValueError.
    return value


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
        runs = setup.api.request(f"{path}/runs?per_page=100")["workflow_runs"]
        # Newest first. A run that is not finished has no conclusion yet.
        finished = sorted((run for run in runs if run["status"] == "completed"), key=_created, reverse=True)
        setup.last_success_at[name] = next(
            (run["created_at"] for run in finished if run["conclusion"] == "success"), None)
        latest: dict[str, Any] = {}
        for run in finished:
            latest.setdefault(run["event"], run["conclusion"])
        if not runs:
            yield "setup_workflow_never_ran", [name]
        blocked = sorted(event for event, end in latest.items() if end == "startup_failure")
        if blocked:
            yield "setup_workflow_not_started", [name, *blocked]
        # A cancelled or skipped run is normal. It is neither a failure nor a success.
        ends = [run["conclusion"] for run in finished if run["conclusion"] not in ("cancelled", "skipped")]
        row = ends[:_FAILED_IN_A_ROW]
        if len(row) == _FAILED_IN_A_ROW and all(end in ("failure", "timed_out") for end in row):
            yield "setup_workflow_failing", [name]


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
    "repository": (_repository, "Metadata: read"),
    "squash_merge": (_squash_merge, "Contents: write"),
    "merge_commit": (_merge_commit, "Contents: write, Administration: read"),
    "base_branch": (_base_branch, "Contents: read"),
    "required_checks": (_required_checks, "Contents: read"),
    "strict": (_strict, "Contents: read, Administration: read"),
    "protection": (_protection, "Contents: read, Administration: read"),
    "ruleset_bypass": (_ruleset_bypass, "Contents: read, Administration: write"),
    "workflows": (_workflows, "Contents: read, Actions: read"),
    "pins": (_pins, "Contents: read"),
}
#: The checks that run only when the policy names this merge method.
ONLY_FOR = {"squash_merge": "squash", "merge_commit": "merge"}


def run_doctor(api: GitHub, policy: mg.Policy) -> dict[str, Any]:
    """Every difference between the setup and what the gate needs. Nothing is written."""
    setup = _Setup(api, policy)
    results: list[dict[str, Any]] = []
    for name, (check, needs) in CHECKS.items():
        if ONLY_FOR.get(name, policy.merge_method) != policy.merge_method:
            continue
        found: list[dict[str, Any]] = []
        try:
            for code, names in check(setup):
                if not all(isinstance(item, str) for item in names):
                    raise ApiError("setup_answer_unusable")
                state = {"state": "not_checked", "needs": None} if code == NO_PIN else {"state": "problem"}
                found.append({"check": name, **state, "code": code, "names": names})
        except _UNUSABLE as exc:
            error = exc if isinstance(exc, ApiError) else ApiError("setup_answer_unusable")
            found.append({"check": name, "state": "not_checked", "code": str(error),
                          "needs": needs, **error.detail})
        results += reasons.describe(found) or [{"check": name, "state": "ok"}]
    states = [item["state"] for item in results]
    return {"ok": set(states) == {"ok"}, "problems": states.count("problem"),
            "not_checked": states.count("not_checked"), "last_success_at": setup.last_success_at,
            "checks": results}
