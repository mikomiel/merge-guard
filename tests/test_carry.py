"""An approval of an earlier head does not count, whatever ``carry_unchanged_diff`` says."""

import pytest
from forge_replay import CASES, load, replay
from test_runner import BASE, COMMITTED_AT, HEAD, Fake, pull, review

from merge_guard import engine as runner
from merge_guard import policy as mg

OLD = "c" * 40
SETTINGS = [{"carry_unchanged_diff": True}, {"carry_unchanged_diff": False}, {}]
IDS = ["true", "false", "absent"]
REFUSED = "current_head_approval_required"


def policy(**setting):
    return mg.load_policy({
        "repository": {"name": "o/r", "base_branch": "main"},
        "review": {"reviewer_id": 42, "reviewer_login": "reviewer[bot]",
                   "required_checks": ["checks"], **setting},
        "paths": {"ordinary": ["README.md"]},
    })


class SamePatch(Fake):
    """One approval, of an earlier head by default, and the same patch for every comparison."""

    def __init__(self, commit=OLD):
        super().__init__(reviews={"default": [review(commit=commit)]})
        self.compared = []

    def compare(self, base, head):
        self.compared.append((base, head))
        found = super().compare(base, head)
        found["files"][0]["patch"] = "@@ -1 +1 @@\n-a\n+b"
        return found


@pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
def test_an_identical_patch_does_not_keep_an_approval(setting):
    fake = SamePatch()
    rule = policy(**setting)
    runner.run_review(fake, rule, apply=True, event_head=None)
    assert fake.published == [(HEAD, "pending", REFUSED)]
    assert runner.run_explain(fake, rule, 1)["reason"] == REFUSED
    [decision] = runner.run_merge(fake, rule, apply=True)
    assert (decision["reason"], decision["merged"], fake.merged) == (REFUSED, False, [])


@pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
def test_no_patch_comparison_is_requested(setting):
    fake = SamePatch()
    rule = policy(**setting)
    runner.run_review(fake, rule, apply=True, event_head=None)
    runner.run_merge(fake, rule, apply=True)
    assert fake.compared == []
    # `explain` reads all the evidence: the change of the current head, and no other.
    runner.run_explain(fake, rule, 1)
    assert fake.compared == [(BASE, HEAD)]


@pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
def test_an_approval_of_the_head_counts(setting):
    fake = SamePatch(commit=HEAD)
    [decision] = runner.run_merge(fake, policy(**setting), apply=True)
    assert (decision["reason"], fake.merged) == ("eligible", [(1, HEAD)])


@pytest.mark.parametrize("forge", ["github", "forgejo"])
@pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
def test_no_adapter_sends_a_request_for_an_earlier_head(forge, setting, monkeypatch):
    case = load(CASES / forge / "approval-on-older-head.json")
    del case["policy"]["review"]["carry_unchanged_diff"]
    case["policy"]["review"].update(setting)
    # The replay fails on a request that the case did not record, such as a comparison.
    result, unused = replay(case, monkeypatch)
    assert unused == []
    assert result["result"]["heads"][HEAD] == ["pending", REFUSED]


def test_the_key_is_off_when_the_policy_leaves_it_out():
    assert policy().carry_unchanged_diff is False


def test_a_stale_approval_plans_a_refusal_in_review_mode():
    # Review mode publishes what review_plan decides, so a head that postdates
    # the approval must plan a refusal rather than `approved_at_head` (#15).
    pr_data = dict(pull(), reviews=[review()], maintainers=[], base_changed_at=None,
                   head_committed_at="2026-11-11T08:04:39Z")
    assert mg.review_plan([pr_data], policy())[HEAD] == ("pending", REFUSED)
    pr_data["head_committed_at"] = COMMITTED_AT
    assert mg.review_plan([pr_data], policy())[HEAD] == ("success", "approved_at_head")


def test_a_non_boolean_carry_setting_is_refused():
    with pytest.raises(mg.Unusable, match="policy_carry_unchanged_diff_invalid"):
        policy(carry_unchanged_diff="false")
