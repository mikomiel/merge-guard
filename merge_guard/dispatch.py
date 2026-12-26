"""One protected GitHub dispatch. Never infer the sender from client_payload."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from . import policy as mg
from .forge import ApiError, Forge

MAX_AGE_SECONDS = 300


def _bot(user: Any, sender: int | None) -> bool:
    return (isinstance(user, dict) and type(user.get("id")) is int
            and user["id"] == sender and user.get("type") == "Bot")


@dataclass(frozen=True)
class Request:
    number: int
    base: str
    head: str
    created: datetime

    def matches(self, pr: Any, policy: mg.Policy) -> bool:
        return (mg.pull_scope(pr, policy) and not pr["draft"] and pr.get("merged") is False
                and pr["number"] == self.number and pr["base"]["sha"] == self.base
                and pr["head"]["sha"] == self.head)

    def fresh(self) -> None:
        age = (datetime.now(UTC) - self.created).total_seconds()
        if not 0 <= age <= MAX_AGE_SECONDS:
            raise ApiError("request_expired")

    def confirm(self, api: Forge, policy: mg.Policy) -> None:
        pr = api.pull(self.number)
        if (not self.matches(pr, policy) or pr.get("mergeable") is not True
                or pr.get("mergeable_state") != "clean" or api.branch_head(policy.base_branch) != self.base):
            raise ApiError("request_target_changed")
        self.fresh()


def _first_run(api: Forge, policy: mg.Policy, base: str, title: str) -> datetime:
    """Prove a contiguous prefix back to run one or the previous base tip.

    Do not filter the listing: a missing run number could hide a prior refusal.
    Only the first delivery may act, regardless of workflow execution order.
    """
    data = api.request(f"actions/workflows/{policy.merge_workflow}/runs?per_page=100")
    runs = data.get("workflow_runs") if isinstance(data, dict) else None
    if not isinstance(runs, list) or not runs or len(runs) > 100:
        raise ApiError("request_history_unproven")
    expected = None
    created = None
    for run in runs:
        if (not isinstance(run, dict) or type(run.get("run_number")) is not int
                or run["run_number"] < 1 or (expected is not None and run["run_number"] != expected)
                or run.get("path") != f".github/workflows/{policy.merge_workflow}"
                or run.get("event") != "repository_dispatch" or run.get("head_branch") != policy.base_branch
                or not mg.valid_sha(run.get("head_sha")) or not isinstance(run.get("display_title"), str)
                or not run["display_title"] or type(run.get("id")) is not int):
            raise ApiError("request_history_unproven")
        expected = run["run_number"] - 1
        if str(run["id"]) == os.environ.get("GITHUB_RUN_ID"):
            if (created is not None or str(run["run_number"]) != os.environ.get("GITHUB_RUN_NUMBER")
                    or run["head_sha"] != base or run["display_title"] != title
                    or type(run.get("run_attempt")) is not int or run["run_attempt"] != 1
                    or run.get("status") != "in_progress"
                    or not _bot(run.get("actor"), policy.request_sender_id)):
                raise ApiError("request_run_unproven")
            created = mg._timestamp(run.get("created_at"), "request_time_unusable")
        elif created is not None:
            if run["head_sha"] != base:
                return created
            if not re.fullmatch(r"PR [1-9][0-9]* [0-9a-f]{40}", run["display_title"]):
                raise ApiError("request_history_unproven")
            if run["display_title"] == title:
                raise ApiError("request_duplicate")
    if created is None or expected != 0:
        raise ApiError("request_history_unproven")
    return created


def receive(api: Forge, policy: mg.Policy) -> Request:
    sender = policy.request_sender_id
    env = os.environ
    if not sender or env.get("GITHUB_ACTOR_ID") != str(sender) or env.get("GITHUB_RUN_ATTEMPT") != "1":
        raise ApiError("request_source_refused")
    try:
        with open(env["GITHUB_EVENT_PATH"], "rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ApiError("request_event_unusable")
        event = json.loads(raw)
    except (KeyError, OSError, ValueError, RecursionError) as exc:
        raise ApiError("request_event_unusable") from exc
    if (not isinstance(event, dict) or event.get("action") != "merge-request-v1"
            or not _bot(event.get("sender"), sender) or not isinstance(event.get("repository"), dict)
            or event["repository"].get("full_name") != policy.repository
            or event["repository"].get("default_branch") != policy.base_branch):
        raise ApiError("request_source_refused")
    body = event.get("client_payload")
    if (not isinstance(body, dict)
            or set(body) != {"repository", "pull_request", "expected_base", "expected_head"}
            or body["repository"] != policy.repository or type(body["pull_request"]) is not int
            or body["pull_request"] < 1 or not mg.valid_sha(body["expected_head"])
            or not mg.valid_sha(body["expected_base"])):
        raise ApiError("request_payload_invalid")
    number, base, head = body["pull_request"], body["expected_base"], body["expected_head"]
    if env.get("GITHUB_SHA") != base or env.get("GITHUB_WORKFLOW_SHA") != base:
        raise ApiError("request_base_mismatch")
    created = _first_run(api, policy, base, f"PR {number} {head}")
    request = Request(number, base, head, created)
    request.fresh()
    return request
