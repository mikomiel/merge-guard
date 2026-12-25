"""The gate decides with the first blocker, and the list behind it is complete and lazy."""

from itertools import chain, combinations

import pytest
from test_policy import (
    BASE,
    HEAD,
    OLD,
    comparison,
    gate_status,
    make_policy,
    pull,
    review,
    run,
)

from merge_guard import policy as mg

POLICY = make_policy(review={"required_checks": ["build", "tests"]})


def evidence():
    """Everything the decision reads, for a pull request that the gate merges."""
    return {"pr": pull(), "reviews": [review("APPROVED")],
            "runs": [run("build"), run("tests", rid=2), run("lint", rid=3)],
            "statuses": [gate_status(), {"id": 2, "context": "other", "state": "success"}],
            "comparison": comparison(["README.md"])}


def broken(*names):
    data = evidence()
    for name in names:
        BREAK[name](data)
    return data


def first(data):
    return mg.merge_decision(**data, maintainers=set(), policy=POLICY)


def every(data):
    return list(mg.merge_blockers(**data, maintainers=set(), policy=POLICY))


BREAK = {
    "pull_not_ready": lambda d: d["pr"].update(draft=True),
    "mergeability_not_clean": lambda d: d["pr"].update(mergeable_state="behind"),
    "changes_requested": lambda d: d["reviews"][0].update(state="CHANGES_REQUESTED"),
    "required_check_run_missing": lambda d: d["runs"].pop(0),
    "required_check_not_success": lambda d: d["runs"][-2].update(conclusion="failure"),
    "additional_check_not_green": lambda d: d["runs"][-1].update(conclusion="failure"),
    "review_status_not_success": lambda d: d["statuses"][0].update(state="pending"),
    "untrusted_review_status": lambda d: d["statuses"][0].update(creator=None),
    "additional_status_not_green": lambda d: d["statuses"][1].update(state="failure"),
    "pull_request_from_fork": lambda d: d["pr"]["head"].update(repo=None),
    "sensitive_paths": lambda d: d["comparison"]["files"][0].update(filename="setup.py"),
    "pull_text_unusable": lambda d: d["pr"].update(title=""),
}
CHECKS = [code for code in BREAK if "check" in code or "status" in code]
#: A blocked head names its checks before its mergeability.
BLOCKED_ORDER = ["pull_not_ready", *CHECKS, "mergeability_not_clean", "changes_requested",
                 "pull_request_from_fork", "sensitive_paths", "pull_text_unusable"]
COMBINATIONS = list(chain.from_iterable(combinations(BREAK, n) for n in range(len(BREAK) + 1)))


def test_the_decision_is_the_first_blocker_of_every_combination():
    for names in COMBINATIONS:
        expected = (False, names[0]) if names else (True, "eligible")
        assert first(broken(*names)) == expected, names


def test_every_combination_lists_all_its_blockers_in_the_order_of_the_decision():
    for names in COMBINATIONS:
        assert every(broken(*names)) == list(names), names


def blocked(names):
    data = broken(*names)
    data["pr"]["mergeable_state"] = "blocked"
    return data, [code for code in BLOCKED_ORDER if code in {*names, "mergeability_not_clean"}]


def test_the_decision_on_a_blocked_head_names_its_checks_first():
    for names in COMBINATIONS:
        data, expected = blocked(names)
        assert first(data) == (False, expected[0]), names


def test_a_blocked_head_lists_its_checks_once():
    for names in COMBINATIONS:
        data, expected = blocked(names)
        assert every(data) == expected, names


UNUSABLE = {
    "comparison_head_mismatch": lambda d: d["comparison"]["commits"][-1].update(sha=OLD),
    "check_head_mismatch": lambda d: d["runs"][0].update(head_sha=OLD),
    "invalid_commit_status": lambda d: d["statuses"][1].update(id=None),
    "head_is_behind_base": lambda d: d["comparison"].update(merge_base_commit={"sha": OLD}),
}


@pytest.mark.parametrize(("code", "others"), [
    ("comparison_head_mismatch", ["additional_check_not_green", "review_status_not_success",
                                  "sensitive_paths"]),
    ("check_head_mismatch", ["changes_requested", "sensitive_paths"]),
    ("invalid_commit_status", ["changes_requested", "additional_check_not_green",
                               "sensitive_paths"]),
    ("head_is_behind_base", ["changes_requested", "additional_check_not_green",
                             "review_status_not_success"]),
])
def test_unusable_evidence_ends_only_its_own_group(code, others):
    data = broken("changes_requested", "additional_check_not_green", "review_status_not_success",
                  "sensitive_paths")
    UNUSABLE[code](data)
    assert sorted(every(data)) == sorted([code, *others])


@pytest.mark.parametrize("code", UNUSABLE)
def test_unusable_evidence_alone_is_the_decision(code):
    data = evidence()
    UNUSABLE[code](data)
    assert first(data) == (False, code)


def test_a_pull_request_out_of_scope_has_no_other_blocker():
    data = broken("changes_requested", "sensitive_paths")
    data["pr"]["base"] = {"ref": "other", "sha": BASE}
    assert every(data) == ["pull_not_ready"]


@pytest.mark.parametrize(("code", "read"), [
    ("pull_not_ready", []),
    ("mergeability_not_clean", []),
    ("changes_requested", ["review_verdict"]),
    ("required_check_run_missing", ["review_verdict"] * 2 + ["latest_check_runs"]),
    ("additional_status_not_green", ["review_verdict"] * 2 + ["latest_check_runs"]),
    ("pull_request_from_fork", ["review_verdict"] * 2 + ["latest_check_runs"]),
    ("sensitive_paths", ["review_verdict"] * 2 + ["latest_check_runs", "changed_paths"]),
])
def test_the_decision_evaluates_no_rule_after_its_reason(monkeypatch, code, read):
    seen = []

    def spy(name, rule):
        monkeypatch.setattr(mg, name, lambda *args: (seen.append(name), rule(*args))[1])

    for name in ("review_verdict", "latest_check_runs", "changed_paths"):
        spy(name, getattr(mg, name))
    assert first(broken(code)) == (False, code)
    assert seen == read


def test_each_missing_required_check_is_a_blocker():
    data = evidence()
    data["runs"] = []
    assert every(data) == ["required_check_run_missing"] * 2
    assert mg.checks_green([], data["statuses"], HEAD, POLICY) == (
        False, "required_check_run_missing")


def test_the_check_findings_are_the_check_blockers_with_their_names():
    names_of = {"required_check_run_missing": ("build",), "required_check_not_success": ("tests",),
                "additional_check_not_green": ("lint",)}
    for names in COMBINATIONS:
        data = broken(*names)
        found = list(mg.check_findings(data["runs"], data["statuses"], HEAD, POLICY))
        assert [code for code, _, _ in found] == [name for name in names if name in CHECKS], names
        for code, named, runs in found:
            assert named == names_of.get(code, ()), names
            assert [run["name"] for run in runs] == (
                [] if code == "required_check_run_missing" else list(named)), names


def test_two_jobs_of_one_name_are_one_finding():
    runs = [run("build", conclusion="failure"), run("build", conclusion="cancelled", rid=2),
            run("tests", rid=3)]
    ((code, names, blocking),) = mg.check_findings(runs, [gate_status()], HEAD, POLICY)
    assert (code, names, blocking) == ("required_check_not_success", ("build",), runs[:2])


def test_the_check_findings_come_before_an_unusable_status():
    data = broken("required_check_not_success")
    data["statuses"][1]["id"] = None
    found = mg.check_findings(data["runs"], data["statuses"], HEAD, POLICY)
    assert next(found)[0] == "required_check_not_success"
    with pytest.raises(mg.Unusable, match="invalid_commit_status"):
        next(found)
    assert first(data) == (False, "required_check_not_success")
