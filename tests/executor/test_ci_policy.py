"""The CI values come from the policy: `evidence` holds none, and the executor's facade binds them.

`merge_guard.evidence` judges a run against the values that its caller gives. `executor.ci` gives it the
configured ones. Without a configured policy, each of its reads refuses.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from merge_guard import evidence, failure_excerpt
from merge_guard.executor import ci, contracts, merge_open_prs, policy, train

HEAD, BASE = "a" * 40, "b" * 40
# Every value differs from the one of the synthetic policy that the harness configures.
POLICY = evidence.CiPolicy(
    trust_profile=evidence.TrustProfile(event="proposal", launcher_path="ci/gate.yml"),
    base_run_event="landed",
    job_profiles={"everything": "suite/full", "short": "suite/quick", "puff": "suite/smoke"},
    narrowed_profile="suite/smoke",
)


def _run(policy=POLICY, **changes):
    """A completed pull request run that *policy* trusts."""
    pull = {"number": 14, "head": {"sha": HEAD}, "base": {"sha": BASE}}
    return {"id": 7001, "head_sha": HEAD, "event": policy.trust_profile.event, "status": "completed",
            "conclusion": "success", "workflow_id": 3001, "path": policy.trust_profile.launcher_path,
            "run_attempt": 1, "html_url": "https://forge.example.invalid/runs/7001",
            "pull_requests": [pull], **changes}


def _jobs(name, conclusion="success"):
    job = {"id": 200, "run_id": 7001, "name": name, "status": "completed", "conclusion": conclusion,
           "started_at": "2020-01-01T00:00:00Z", "completed_at": "2020-01-01T00:03:22Z"}
    return {"total_count": 1, "jobs": [job], "native_graph_complete": True}


def _facts(**changes):
    """The facts of one `evaluate_evidence` call, without the two policy values."""
    return {"repository": "acme/core-repo", "pull_request": 14, "base_sha": BASE, "head_sha": HEAD,
            "required_profile": "suite/full", "run": _run(), "jobs": _jobs("everything"),
            "launcher_file_exists": True, "api_failure": False, "malformed_response": False,
            "observed_at": "2020-01-01T01:00:00Z", **changes}


def _evaluate(policy=POLICY, **changes):
    return evidence.evaluate_evidence(
        trust_profile=policy.trust_profile, job_profiles=policy.job_profiles, **_facts(**changes))


def _base_run(**changes):
    return _run(event="landed", head_sha=BASE, push_head_sha=BASE, conclusion="failure",
                pull_requests=[], **changes)


def _base_failures(policy, run, job="everything"):
    return evidence.base_push_failed_jobs(base_sha=BASE, run=run, jobs=_jobs(job, "failure"),
                                          launcher_file_exists=True, policy=policy)


def _answer(status, policy):
    return evidence.ci_evidence_answer(status, pull_request=14, head_sha=HEAD, main_tip=BASE,
                                       recorded_base=BASE, narrowed_policy=True, range_known=True,
                                       policy=policy)


def test_the_evidence_functions_read_the_policy_that_they_get_and_no_other():
    """Each function accepts what this policy names, and refuses it under another one."""
    configured = ci.POLICY
    assert (POLICY.strongest_profile, POLICY.strongest_profile_job) == ("suite/full", "everything")
    assert POLICY.identity_job_names == {"everything", "puff"}
    assert replace(POLICY, narrowed_profile=None).identity_job_names == {"everything"}

    passed = _evaluate()
    assert (passed["result"], passed["accepted_profile"]) == ("PASS", "suite/full")
    for run in (_run(event=configured.trust_profile.event),
                _run(path=configured.trust_profile.launcher_path)):
        assert _evaluate(run=run)["reason_code"] == "CI_WORKFLOW_UNTRUSTED"
    assert _evaluate(jobs=_jobs("c1"))["reason_code"] == "CI_PROFILE_MISSING"
    for missing in ("trust_profile", "job_profiles"):
        given = {"trust_profile": POLICY.trust_profile, "job_profiles": POLICY.job_profiles}
        del given[missing]
        with pytest.raises(TypeError, match=missing):
            evidence.evaluate_evidence(**given, **_facts())

    narrowed = _evaluate(jobs=_jobs("puff"))
    assert narrowed["reason_code"] == "CI_PROFILE_INSUFFICIENT"
    status = {"verdict": "unavailable", "ci_evidence": narrowed}
    assert evidence.admits_narrowed_run(narrowed, policy=POLICY) is True
    assert _answer(status, POLICY) == ("accepted", "NARROWED_RUN")
    # A run of a middle profile is not the narrowed one.
    assert evidence.admits_narrowed_run(_evaluate(jobs=_jobs("short")), policy=POLICY) is False

    failed = _evaluate(run=_run(conclusion="failure"), jobs=_jobs("everything", "failure"))
    assert evidence.terminal_full_failure(failed, policy=POLICY) is True
    assert _base_failures(POLICY, _base_run()) == {"everything"}
    assert _base_failures(POLICY, {**_base_run(), "event": configured.base_run_event}) is None
    assert _base_failures(POLICY, _base_run(path=configured.trust_profile.launcher_path)) is None
    assert _base_failures(POLICY, _base_run(), "puff") is None

    for other in (configured, replace(POLICY, narrowed_profile="suite/quick")):
        assert evidence.admits_narrowed_run(narrowed, policy=other) is False
        assert _answer(status, other) == ("rejected", "CI_PROFILE_INSUFFICIENT")
    assert evidence.terminal_full_failure(failed, policy=configured) is False
    assert _base_failures(configured, _base_run()) is None

    missing = _evaluate(jobs=_jobs("validate"))
    _verdict, headline = evidence.derive_verdict(missing, job_profiles=POLICY.job_profiles)
    assert "everything/short/puff identity job" in headline


def test_the_order_of_the_job_profiles_is_the_strength_order():
    order = ["suite/full", "suite/quick", "suite/smoke"]
    for index, required in enumerate(order):
        for rank, observed in enumerate(order):
            assert evidence.profile_meets_requirement(required, observed, order) is (rank <= index)
            result = _evaluate(required_profile=required,
                               jobs=_jobs(list(POLICY.job_profiles)[rank]))["result"]
            assert result == ("PASS" if rank <= index else "UNAVAILABLE")
    for required, observed in (("suite/full", "checks/c1"), ("checks/c1", "suite/full")):
        with pytest.raises(KeyError):
            evidence.profile_meets_requirement(required, observed, order)
    # A run never satisfies a requirement outside the order.
    assert _evaluate(required_profile="checks/c1")["reason_code"] == "CI_PROFILE_INSUFFICIENT"


@pytest.mark.parametrize("profile", ["suite/smoke", None])
def test_a_policy_without_a_narrowed_profile_admits_no_run(profile):
    record = {"result": "UNAVAILABLE", "reason_code": "CI_PROFILE_INSUFFICIENT",
              "required_profile": "suite/full", "observed_profiles": [profile],
              "accepted_profile": profile, "workflow_run_conclusion": "success"}
    assert evidence.admits_narrowed_run(record, policy=replace(POLICY, narrowed_profile=None)) is False


@pytest.mark.parametrize("profile", [None, "suite/smoke"])
def test_a_policy_without_a_narrowed_profile_marks_every_green_head(monkeypatch, profile):
    repository = merge_open_prs.Repository("core-repo", Path("unused"), "forgejo", "acme/core-repo",
                                           merge_candidate_policy="label-v1")
    inspected = {"merge_candidate": False, "ci_state": "green", "ci_merge_profile": profile}
    monkeypatch.setattr(ci, "POLICY", POLICY)
    assert merge_open_prs._mark_needed(repository, inspected) is (profile is None)
    monkeypatch.setattr(ci, "POLICY", replace(POLICY, narrowed_profile=None))
    assert merge_open_prs._mark_needed(repository, inspected) is True


# The names of the facade that are a value of the policy, with their value.
NAMES = {
    "BASE_RUN_EVENT": "landed",
    "FORGEJO_LAUNCHER_PATH": "ci/gate.yml",
    "FORGEJO_TRUST_PROFILE": POLICY.trust_profile,
    "IDENTITY_JOB_NAMES": {"everything", "puff"},
    "NARROWED_PROFILE": "suite/smoke",
    "STRONGEST_PROFILE": "suite/full",
    "STRONGEST_PROFILE_JOB": "everything",
}
NARROWED = {"result": "UNAVAILABLE", "reason_code": "CI_PROFILE_INSUFFICIENT",
            "required_profile": "suite/full", "observed_profiles": ["suite/smoke"],
            "accepted_profile": "suite/smoke", "workflow_run_conclusion": "success", "pull_request": 14,
            "head_sha": HEAD, "base_sha": BASE}
# One call of each function of the facade that the policy binds, with its answer.
CALLS = {
    "admits_narrowed_run": (lambda: ci.admits_narrowed_run(NARROWED), True),
    "base_push_failed_jobs": (
        lambda: ci.base_push_failed_jobs(base_sha=BASE, run=_base_run(), launcher_file_exists=True,
                                         jobs=_jobs("everything", "failure")), {"everything"}),
    "ci_evidence_answer": (
        lambda: ci.ci_evidence_answer(
            {"verdict": "unavailable", "ci_evidence": NARROWED}, pull_request=14, head_sha=HEAD,
            main_tip=BASE, recorded_base=BASE, narrowed_policy=True, range_known=True),
        ("accepted", "NARROWED_RUN")),
    "derive_verdict": (
        lambda: "everything/short/puff" in ci.derive_verdict(
            {"pull_request": 14, "result": "UNAVAILABLE", "reason_code": "CI_PROFILE_MISSING"})[1], True),
    "evaluate_evidence": (lambda: ci.evaluate_evidence(**_facts())["result"], "PASS"),
    "evaluate_evidence-trust_profile": (
        lambda: ci.evaluate_evidence(trust_profile=POLICY.trust_profile, **_facts())["result"], "PASS"),
    "evaluate_evidence-job_profiles": (
        lambda: ci.evaluate_evidence(job_profiles=POLICY.job_profiles, **_facts())["result"], "PASS"),
    "profile_meets_requirement": (
        lambda: ci.profile_meets_requirement("suite/full", "suite/smoke"), False),
    "terminal_full_failure": (
        lambda: ci.terminal_full_failure({
            **NARROWED, "result": "FAIL", "reason_code": "CI_RUN_FAILED",
            "observed_profiles": ["suite/full"], "workflow_run_conclusion": "failure",
            "workflow_run_id": 7001}), True),
}


@pytest.mark.parametrize("name", [*NAMES, *CALLS])
def test_the_facade_reads_the_configured_policy_and_refuses_without_one(monkeypatch, name):
    read, expected = (CALLS[name] if name in CALLS else (lambda: getattr(ci, name), NAMES[name]))
    monkeypatch.setattr(ci, "POLICY", POLICY)
    assert read() == expected
    monkeypatch.setattr(ci, "POLICY", None)
    with pytest.raises(contracts.GateError) as caught:
        read()
    assert (caught.value.code, caught.value.context) == ("EXECUTOR_PORT_UNCONFIGURED",
                                                         {"seam": "ci_policy"})


def test_the_facade_has_no_other_dynamic_name():
    with pytest.raises(AttributeError, match="PROFILE_STRENGTH"):
        ci.PROFILE_STRENGTH  # noqa: B018


def test_an_explicit_value_of_the_facade_wins_over_the_configured_one(monkeypatch):
    monkeypatch.setattr(ci, "POLICY", replace(
        POLICY, trust_profile=evidence.TrustProfile(event="other", launcher_path="ci/other.yml"),
        job_profiles={"elsewhere": "suite/full"}))
    given = {"trust_profile": POLICY.trust_profile, "job_profiles": POLICY.job_profiles}
    assert ci.evaluate_evidence(**given, **_facts())["result"] == "PASS"
    for omitted, reason in (("trust_profile", "CI_WORKFLOW_UNTRUSTED"),
                            ("job_profiles", "CI_PROFILE_MISSING")):
        rest = {key: value for key, value in given.items() if key != omitted}
        assert ci.evaluate_evidence(**rest, **_facts())["reason_code"] == reason
    # No profile is an answer too: it does not fall back to the configured ones.
    assert ci.evaluate_evidence(
        **{**given, "job_profiles": {}}, **_facts())["reason_code"] == "CI_PROFILE_MISSING"


@pytest.mark.parametrize("module", [evidence, failure_excerpt, ci, merge_open_prs, policy, train],
                         ids=lambda module: module.__name__)
def test_a_module_holds_no_ci_value_of_one_host(module):
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef)
                  and node.body and isinstance(node.body[0], ast.Expr)}
    strings = [node for node in ast.walk(tree)
               if isinstance(node, ast.Constant) and isinstance(node.value, str)]
    assert len(strings) > len(docstrings) > 0
    assert [(node.lineno, node.value) for node in strings if id(node) not in docstrings
            and any(value in node.value for value in
                    ("checks/", "c1", "c2", "product/", ".forgejo/", "pull_request_target"))] == []
    # `push` is a git command too, so only a literal event counts.
    assert [node.lineno for node in ast.walk(tree) if isinstance(node, ast.keyword)
            and node.arg == "event" and isinstance(node.value, ast.Constant)] == []
