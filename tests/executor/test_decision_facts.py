"""The values of `facts` in the `--json` document: what each decision used.

`main` is driven as the other executor tests drive it, with the same fakes. A host whose read changes between
two decisions shows that an entry holds the read of its own decision.
"""

from __future__ import annotations

import json
import logging

import pytest
from merge_open_prs_fixtures import (
    FakeDeployGuard,
    FakeGateApplication,
    _in_progress,
    _queue_inspect,
)

from merge_guard.executor import merge_open_prs

A, B, C, D = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)
ACTIVE = {"state": "active", "reason": None}
WAITING = {"state": "waiting", "reason": None}


def _parked(reason):
    return {"state": "parked", "reason": reason}


def _entry(pr, outcome, *, repository="core-repo", **facts):
    """An entry whose facts are null, less the ones that the test names."""
    return {"repository": repository, "pr": pr, "outcome": outcome, "head": None, "base": None, "mergeable": None,
            "review": None, "review_head": None, "ci": None, "ci_reason": None, "ci_head": None, "labels": None,
            "queue": None, **facts}


def _approved(**facts):
    """The facts of an approved green read of the head A on the base B."""
    return {"head": A, "base": B, "review": "approved", "review_head": A, "ci": "green", "ci_head": A, **facts}


@pytest.fixture
def passes(monkeypatch, tmp_path, capsys):
    """A function that runs one `--automerge --json` pass over *application*: its document."""
    def run(application, *argv, code=0, policy="", names=("core-repo", "docs-repo")):
        repositories = {name: merge_open_prs.Repository(
            name, tmp_path / name, "forgejo", f"acme/{name}", merge_batch_policy=policy) for name in names}
        for name in names:
            application.by_repository.setdefault(name, [])
        monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: repositories)
        monkeypatch.setattr(merge_open_prs, "operations_factory", lambda: application)
        assert merge_open_prs.main(["--automerge", "--json", *argv]) == code
        assert merge_open_prs._FACTS.get() is None
        return json.loads(capsys.readouterr().out)

    return run


def _row():
    """The queue row that the passes of this test kept."""
    return merge_open_prs.QueueStore(repositories=["core-repo", "docs-repo"]).read()["repositories"]["core-repo"]


# -- an automerge pass ------------------------------------------------------------


def test_a_merge_records_the_read_that_it_was_decided_on(passes):
    application = FakeGateApplication({"core-repo": [42]}, labels={"core-repo": {42: ["bug", "queue/low"]}},
                                      responses={("inspect", "core-repo", 42): [
        _queue_inspect(head="c", base="d", ci_reason="CI_FIRST"),
        _queue_inspect(mergeable=True, ci_reason="CI_GREEN"),
    ]})
    assert passes(application)["facts"] == [_entry(42, "merged", **_approved(
        mergeable=True, ci_reason="CI_GREEN", labels=["bug", "queue/low"], queue=ACTIVE))]


def test_a_refresh_and_the_merge_after_it_each_record_their_own_read(passes):
    stale = {"ok": True, "head_sha": A, "base_sha": B, "ci_state": "pending", "review_state": "approved",
             "blocking_reason": "CI_BASE_STALE", "ci_reason": "CI_BASE_STALE", "ci_run_conclusion": "success",
             "mergeable": True}
    application = FakeGateApplication({"core-repo": [1]}, responses={("inspect", "core-repo", 1): [
        stale, _in_progress(head="c", base="d"), _queue_inspect(head="c", base="d"), _queue_inspect(head="c", base="d"),
    ]})
    refreshed, merged = passes(application), passes(application)
    # The pass reads the new head after the refresh. The refresh did not use that read.
    assert refreshed["repositories"][0]["results"] == [{"pr": 1, "outcome": "refreshed", "head_sha": C}]
    assert refreshed["facts"] == [_entry(1, "refreshed", **_approved(
        mergeable=True, ci="pending", ci_reason="CI_BASE_STALE", queue=ACTIVE))]
    assert merged["facts"] == [_entry(1, "merged", **_approved(
        head=C, base=D, review_head=C, ci_head=C, queue=ACTIVE))]
    assert application.responses[("inspect", "core-repo", 1)] == []


def test_a_park_records_the_row_before_it_and_the_next_decision_the_park(passes):
    application = FakeGateApplication({"core-repo": [1]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(review="not_approved"),
        ("review", "core-repo", 1): {"ok": True, "verdict": "CHANGES_REQUIRED"},
    })
    first = passes(application)
    assert _row()["parked"]["1"]["reason"] == "changes_requested"
    application.responses[("inspect", "core-repo", 1)] = _queue_inspect(head="c", review="changes_requested")
    again = passes(application)
    application.responses[("inspect", "core-repo", 1)] = {"ok": False, "code": "FETCH_FAILED"}
    unread = passes(application)
    read = {"head": A, "base": B, "review": "not_approved", "ci": "green", "ci_head": A}
    assert first["facts"] == [_entry(1, "retained", **read, queue=ACTIVE)]
    assert again["facts"] == [_entry(1, "retained", **{**read, "head": C, "review": "changes_requested", "ci_head": C},
                                     queue=_parked("changes_requested"))]
    assert unread["facts"] == [_entry(1, "retained", queue=_parked("changes_requested"))]


def test_a_read_after_the_decision_is_not_in_its_entry(passes):
    """A rejected review reads the pull request again after its decision, to park it."""
    class RejectingGate(FakeGateApplication):
        def review(self, repository, pr, head, base, executor_run, retry_of=None):
            self.responses[("inspect", repository, pr)] = _queue_inspect(head="c", review="not_approved")
            return {"ok": True, "verdict": "CHANGES_REQUIRED"}

    application = RejectingGate({"core-repo": [1]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(review="not_approved")})
    facts = passes(application)["facts"]
    assert application.calls[-1] == ("inspect", "core-repo", 1)
    assert [entry["head"] for entry in facts] == [A]


def test_two_pull_requests_hold_their_own_facts(passes):
    application = FakeGateApplication({"core-repo": [1, 2], "docs-repo": [2]}, responses={
        ("inspect", "core-repo", 1): _queue_inspect(head="a"), ("inspect", "core-repo", 2): _queue_inspect(head="c"),
        ("inspect", "docs-repo", 2): _queue_inspect(head="d"),
    }, labels={"core-repo": {1: ["one"], 2: ["two"]}, "docs-repo": {2: []}})
    facts = passes(application)["facts"]
    assert [(entry["repository"], entry["pr"], entry["head"], entry["labels"]) for entry in facts] == [
        ("core-repo", 1, A, ["one"]), ("core-repo", 2, C, ["two"]), ("docs-repo", 2, D, [])]


@pytest.mark.parametrize(("labels", "expected"), [
    (None, None), ({}, None), ({"core-repo": {1: None}}, None), ({"core-repo": {1: []}}, []),
    ({"core-repo": {1: ["bug"]}}, ["bug"]),
], ids=["no-map", "not-in-the-map", "not-read", "no-label", "one-label"])
def test_labels_that_the_listing_did_not_report_are_not_an_empty_list(passes, labels, expected):
    application = FakeGateApplication({"core-repo": [1]}, labels=labels)
    facts = passes(application)["facts"]
    assert [(entry["pr"], entry["labels"]) for entry in facts] == [(1, expected)]


@pytest.mark.parametrize(("read", "expected"), [
    ({"review_state": "approved"}, A),
    ({"review_state": "approved", "reviewed_head_sha": C}, C),
    ({"review_state": "not_approved", "latest_delegated_review_state": "APPROVED"}, None),
    ({"review_state": "changes_requested"}, None),
    ({}, None),
], ids=["approved", "carried", "not-approved", "changes-requested", "not-reported"])
def test_the_head_that_a_review_covers(passes, read, expected):
    application = FakeGateApplication({"core-repo": [1]}, responses={("inspect", "core-repo", 1): {
        "ok": True, "head_sha": A, "base_sha": B, "blocking_reason": "CI_RUN_IN_PROGRESS", "ci_state": "pending",
        **read}})
    assert passes(application)["facts"] == [_entry(
        1, "retained", head=A, base=B, review=read.get("review_state"), review_head=expected, ci="pending",
        ci_head=A, queue=ACTIVE)]


def test_a_value_that_the_host_did_not_report_is_null(passes):
    application = FakeGateApplication({"core-repo": [1]}, responses={
        ("inspect", "core-repo", 1): {"ok": True, "head_sha": A, "base_sha": B,
                                      "blocking_reason": "PR_REVIEW_CHANGES_REQUESTED"}})
    assert passes(application)["facts"] == [_entry(1, "retained", head=A, base=B, queue=WAITING)]


def test_a_read_that_raises_reported_nothing(passes):
    class BrokenRead(FakeGateApplication):
        def inspect(self, repository, pr):
            if ("inspect", repository, pr) in self.calls:
                raise OSError("lost")
            return super().inspect(repository, pr)

    document = passes(BrokenRead({"core-repo": [1]}))
    assert document["repositories"][0]["results"] == [
        {"pr": 1, "outcome": "retained", "reason": "CANDIDATE_ERROR:OSError"}]
    assert document["facts"] == [_entry(1, "retained", queue=ACTIVE)]


def test_a_listing_hold_of_the_active_pull_request_is_a_decision_without_a_read(passes):
    application = FakeGateApplication({"core-repo": [1]}, labels={"core-repo": {1: []}},
                                      responses={("inspect", "core-repo", 1): _in_progress()})
    passes(application)
    application.labels["core-repo"][1] = ["gate/hold"]
    assert passes(application)["facts"] == [_entry(1, "retained", labels=["gate/hold"], queue=ACTIVE)]
    assert (_row()["active"], list(_row()["parked"])) == (None, ["1"])


def test_a_hold_of_a_waiting_pull_request_records_the_row_before_its_park(passes):
    application = FakeGateApplication({"core-repo": [1]}, labels={"core-repo": {1: ["gate/hold"]}})
    assert passes(application)["facts"] == [_entry(1, "retained", **_approved(labels=["gate/hold"], queue=WAITING))]
    assert list(_row()["parked"]) == ["1"]


def test_a_stale_consent_records_the_row_before_its_park(passes):
    application = FakeGateApplication({"core-repo": [1]}, head_refs={"core-repo": {1: "renovate/a"}},
                                      labels={"core-repo": {1: ["major", "renovate"]}})
    passes(application)
    application.labels["core-repo"][1] = ["renovate"]
    application.responses[("inspect", "core-repo", 1)] = _in_progress()
    passes(application)
    application.responses[("inspect", "core-repo", 1)] = _queue_inspect(head="c")
    assert [(entry["head"], entry["queue"]) for entry in passes(application)["facts"]] == [(C, ACTIVE)]
    assert _row()["parked"]["1"]["code"] == "RENOVATE_CONSENT_STALE"


@pytest.mark.parametrize(("second", "reason"), [
    (_queue_inspect(ci="red", conclusion="failure", blocking_reason="CI_RUN_FAILED"), "renovate_ci_failed"),
    (_queue_inspect(head="c", review="not_approved"), "review_execution_failed"),
], ids=["failed-run", "failed-review"])
def test_a_review_ahead_records_the_row_before_its_park(passes, second, reason):
    application = FakeGateApplication(
        {"core-repo": [1, 2]}, head_refs={"core-repo": {1: "task/x", 2: "renovate/a"}},
        labels={"core-repo": {1: [], 2: ["renovate"]}}, responses={
            ("inspect", "core-repo", 1): _in_progress(), ("inspect", "core-repo", 2): second,
            ("review", "core-repo", 2): {"ok": False, "code": "REVIEW_INCOMPLETE", "recovery_action": "operator",
                                         "cleanup_proven": True}})
    facts = passes(application, "--max-reviews", "1")["facts"]
    assert [(entry["pr"], entry["queue"]) for entry in facts] == [(1, ACTIVE), (2, WAITING)]
    assert _row()["parked"]["2"]["reason"] == reason


def test_a_pull_request_that_is_not_in_the_queue_has_no_queue_state(passes):
    """The close of an abandoned train: a pull request that the pass never queued."""
    application = FakeGateApplication({"core-repo": [900]}, head_refs={"core-repo": {900: "train/x"}})
    application.train_close = lambda repository, pr, reason: {"ok": False, "code": "EXECUTOR_HOST_REQUIRED"}
    document = passes(application, code=2, policy="train-v1")
    assert document["facts"] == [_entry(900, "retained")]


class _TrainGate(FakeGateApplication):
    """Two riders of a train in one repository. *inspected* is what the host reads of the train."""

    def __init__(self, candidates, inspected, **kwargs):
        super().__init__(candidates, **kwargs)
        self.inspected = inspected
        for pr, head in ((1, "a"), (2, "c")):
            self.responses["inspect", "core-repo", pr] = _queue_inspect(
                head=head, ci="pending", review="not_approved", pr_state="open", ci_review_accepted=True,
                blocking_reason="CI_BASE_STALE", latest_delegated_review_state="APPROVED",
                ci_evidence_answer="accepted", ci_evidence_reason="GREEN")

    def train_build(self, repository, members, base):
        branch = f"train/{base[:12]}-1"
        self.built = {
            "members": [{"pr": pr, "head": head, "candidate": candidate}
                        for (pr, head), candidate in zip(members, (C, D))],
            "prefixes": [{"position": 1, "pr": 901, "branch": f"{branch}-prefix-1", "candidate": C},
                         {"position": 2, "pr": 900, "branch": branch, "candidate": D}]}
        return {"ok": True, "train_pr": 900, "train_branch": branch, "base_sha": base, "candidate_tree": "f" * 40,
                "dropped": [], **self.built}

    def train_inspect(self, repository, pr):
        return {"ok": True, "head_sha": D, "base_sha": B, "members": self.built["members"],
                "prefixes": [{**prefix, "ci_state": "green"} for prefix in self.built["prefixes"]], **self.inspected}

    def train_member_merge(self, repository, train_pr, pr, head):
        return {"ok": True}

    def train_close(self, repository, pr, reason):
        return {"ok": False, "code": "EXECUTOR_HOST_REQUIRED"}


def test_the_close_of_a_train_records_the_reads_of_its_members(passes):
    application = _TrainGate({"core-repo": [1, 2], "docs-repo": [7]}, {
        "pr_state": "closed", "ci_state": "red", "ci_reason": "CI_RUN_FAILED",
    }, responses={("inspect", "docs-repo", 7): _queue_inspect(review="not_approved")})
    # The train is built in this pass. The review of the other repository advances it, and it closes.
    document = passes(application, code=2, policy="train-v1")
    read = {"base": B, "mergeable": None, "review": "not_approved", "review_head": None, "ci": "pending",
            "ci_reason": None}
    assert document["facts"] == [_entry(
        900, "retained", head=D, base=B, ci="red", ci_reason="CI_RUN_FAILED", ci_head=D,
        members=[{"pr": 1, **read, "head": A, "ci_head": A}, {"pr": 2, **read, "head": C, "ci_head": C}])]


def test_each_member_of_a_train_is_active_and_holds_no_read_that_the_pass_did_not_make(passes):
    application = _TrainGate({"core-repo": [1, 2]}, {"pr_state": "open"})
    assert passes(application, policy="train-v1")["facts"] == []
    assert passes(application, code=2, policy="train-v1")["facts"] == [
        _entry(1, "merged", queue=ACTIVE), _entry(2, "merged", queue=ACTIVE),
        _entry(900, "retained", head=D, base=B, members=[])]


def test_a_held_leader_of_a_train_is_active_while_the_train_keeps_the_slot(passes):
    application = _TrainGate({"core-repo": [1, 2]}, {"ok": False, "code": "EXECUTOR_HOST_REQUIRED"},
                             labels={"core-repo": {1: [], 2: []}})
    passes(application, policy="train-v1")
    application.labels["core-repo"][1] = ["gate/hold"]
    passes(application, code=2, policy="train-v1")
    assert _row()["active"]["pr"] == 1
    assert list(_row()["parked"]) == ["1"]
    assert [(entry["pr"], entry["queue"]) for entry in passes(application, code=2, policy="train-v1")["facts"]] == [
        (1, ACTIVE)]


def test_a_pass_that_skips_has_an_empty_list(monkeypatch, passes):
    monkeypatch.setattr(merge_open_prs, "deploy_guard", FakeDeployGuard(
        fields={"reason": "DEPLOY_IN_PROGRESS", "deploy": {"plan_id": "0123abcd"}}))
    assert passes(FakeGateApplication({"core-repo": [1]}))["facts"] == []


@pytest.mark.parametrize("error", [merge_open_prs.QueueStateError("AUTOMERGE_PASS_BUSY"), RuntimeError("lost")],
                         ids=["busy", "failed"])
def test_a_pass_that_ends_with_an_error_has_an_empty_list(monkeypatch, passes, error):
    def failing(*args, **kwargs):
        raise error

    monkeypatch.setattr(merge_open_prs, "run_automerge_pass", failing)
    assert passes(FakeGateApplication({}), code=2 if "lost" in str(error) else 0)["facts"] == []


def test_the_log_line_and_the_compact_line_hold_no_facts(monkeypatch, tmp_path, capsys, caplog):
    repositories = {"core-repo": merge_open_prs.Repository("core-repo", tmp_path, "forgejo", "acme/core-repo"),
                    "docs-repo": merge_open_prs.Repository("docs-repo", tmp_path, "forgejo", "acme/docs-repo")}
    monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: repositories)
    caplog.set_level(logging.INFO, logger=merge_open_prs.__name__)
    for argv in (["--json"], []):
        monkeypatch.setattr(merge_open_prs, "operations_factory",
                            lambda: FakeGateApplication({"core-repo": [1], "docs-repo": []}))
        assert merge_open_prs.main(["--automerge", *argv]) == 0
        assert ("facts" in json.loads(capsys.readouterr().out)) is bool(argv)
    logged = [record.getMessage() for record in caplog.records if "automerge result" in record.getMessage()]
    assert len(logged) == 2
    assert not any("facts" in line for line in logged)


# -- the batch merge --------------------------------------------------------------


class _Forge:
    """A forge client whose answers the test scripts. Its pull requests have a title that no entry may show."""

    def __init__(self, repository, pulls, *, states=(), green=()):
        self.repository = repository
        self.pulls = pulls
        self.states = {number: list(answers) for number, answers in dict(states).items()}
        self.green = dict(green)

    def open_pulls(self):
        return self.pulls

    def mergeable(self, pull):
        return self.states[pull.number].pop(0)

    def not_green_reason(self, pull):
        return self.green.get(pull.number)

    def merge(self, pull):
        return 0, ""


def _pull(number, head, *, labels=(), base="main"):
    return merge_open_prs.Pull(number=number, title="a title", head_ref="task/x", head_sha=head, base_ref=base,
                               labels=labels, is_draft=False)


@pytest.fixture
def batch(monkeypatch, tmp_path, capsys):
    """A function that runs one batch merge with `--json`: its document."""
    def run(*argv, code, pulls, **answers):
        repository = merge_open_prs.Repository("core-repo", tmp_path, "forgejo", "acme/core-repo")
        monkeypatch.setattr(merge_open_prs, "load_repositories", lambda: {"core-repo": repository})
        monkeypatch.setattr(merge_open_prs, "forge_factory", lambda record: _Forge(record, pulls, **answers))
        monkeypatch.setattr(merge_open_prs, "ensure_head_local", lambda _pull, _cwd: True)
        monkeypatch.setattr(merge_open_prs, "changed_paths", lambda pull, _cwd: {str(pull.number)})
        monkeypatch.setattr(merge_open_prs, "conflicting_paths", lambda _pull, _cwd: ["x"])
        monkeypatch.setattr(merge_open_prs, "_fresh_remote_main", lambda _cwd: (B, None))
        monkeypatch.setattr(merge_open_prs, "_is_ancestor", lambda _cwd, _ancestor, _descendant: True)
        monkeypatch.setattr(merge_open_prs, "UNKNOWN_RETRY_SECONDS", 0)
        assert merge_open_prs.main(["--json", *argv, "core-repo"]) == code
        assert merge_open_prs._FACTS.get() is None
        return json.loads(capsys.readouterr().out)

    return run


def test_a_batch_merge_records_the_answers_of_the_forge(batch):
    document = batch(code=1, pulls=[_pull(1, A, labels=("bug",)), _pull(2, C), _pull(3, "short")],
                     states={1: ["UNKNOWN", "MERGEABLE"], 2: ["CONFLICTING"]})
    assert document["facts"] == [
        _entry(1, "merged", head=A, base="main", mergeable="MERGEABLE", labels=["bug"]),
        _entry(2, "skipped", head=C, base="main", mergeable="CONFLICTING", labels=[]),
        _entry(3, "failed", head="short", base="main", labels=[])]


def test_a_batch_merge_that_requires_green_records_the_reason(batch):
    document = batch("--require-green", code=1, pulls=[_pull(1, A), _pull(2, C)],
                     states={1: ["MERGEABLE"], 2: ["MERGEABLE"]}, green={2: "checks failed"})
    assert [(entry["pr"], entry["outcome"], entry["ci_reason"]) for entry in document["facts"]] == [
        (1, "merged", None), (2, "skipped", "checks failed")]


def test_a_dry_run_records_its_verdicts(monkeypatch, batch):
    monkeypatch.setattr(merge_open_prs, "_merge_tree", lambda _base, head, _cwd: (
        (merge_open_prs.MergeVerdict.CONFLICT, "", ["x"]) if head == C
        else (merge_open_prs.MergeVerdict.CLEAN, "tree", [])))
    monkeypatch.setattr(merge_open_prs, "_project", lambda *_args: D)
    document = batch("--dry-run", code=0, pulls=[_pull(1, A, labels=("bug",)), _pull(2, C), _pull(3, "", base="next")])
    assert document["facts"] == [
        _entry(1, "clean", head=A, base="main", labels=["bug"]),
        _entry(2, "conflict", head=C, base="main", labels=[]),
        _entry(3, "unknown", base="next", labels=[])]


def test_a_batch_with_nothing_to_merge_has_an_empty_list(batch):
    assert batch(code=0, pulls=[])["facts"] == []
