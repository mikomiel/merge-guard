"""A repository that is not on Forgejo has no automerge queue.

The queue is the Forgejo queue rules, and this release has no policy key that turns it on. A pass that
meets a GitHub repository, or a repository on any other forge, takes no queue, park or train action
there, and the other repositories of the pass go on as before. The tests run `--automerge` and
`run_automerge_pass` over a policy of their own, through a host that records each call.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from merge_open_prs_fixtures import LOCK_HELD, FakeDeployGuard, _queue_inspect
from test_decision_facts import _Forge, _pull

from merge_guard.executor import ci, merge_open_prs
from merge_guard.executor import policy as executor_policy
from merge_guard.executor.contracts import QUEUE_HELD
from merge_guard.executor.ports import ExecutorOperations, ReviewOperations

# The synthetic policy of the executor tests. Its repositories are replaced; its tables stay.
POLICY = Path(__file__).resolve().parent / "fixtures" / "executor-policy.toml"
IN_PROGRESS = {"reason": "DEPLOY_IN_PROGRESS", "deploy": {"plan_id": "0123abcd"}}
GATE_CALLS = {"inspect", "review", "merge", "refresh"}


@pytest.fixture(autouse=True)
def _a_change_in_every_head(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host's diff seam, set so that no head is already in its base."""
    monkeypatch.setattr(merge_open_prs, "_diff_paths",
                        lambda *_arguments, **_keywords: {"change.txt"})


def _record(name, forge, **keys):
    """One repository record of an executor policy."""
    return {"name": name, "remote": f"git@forge.example.org:acme/{name}.git",
            "writable_forge": forge, "deploy_path": f"/work/{name}", **keys}


def _off(name):
    """The row of a repository that has no queue."""
    return {"repository": name, "skipped": True, "reason": "QUEUE_OFF"}


@pytest.fixture
def catalog(monkeypatch):
    """A function that configures the policy of the given records and returns what the loader reads.

    The first argument holds the default repositories, and the second the other ones. A product
    record carries `gate_profile`, so the automerge selection takes it after the defaults.
    """
    for name in ("POLICY_LOADER", "FORGEJO_LOGIN", "LABEL_ACTORS", "DEFAULT_REPOSITORIES", "ALIASES"):
        monkeypatch.setattr(merge_open_prs, name, getattr(merge_open_prs, name))
    monkeypatch.setattr(ci, "POLICY", ci.POLICY)

    def install(canonical, standalone=()):
        document = {**executor_policy.toml_document(POLICY),
                    "canonical_repos": list(canonical), "standalone_repos": list(standalone)}
        merge_open_prs.configure_policy(executor_policy.PolicyLoader(
            load_document=lambda _path: document, path=POLICY))
        return merge_open_prs.load_repositories()

    return install


class _Host:
    """A host that offers every operation and records each call.

    A call is the name of the operation and its arguments. Each answer is a success, but the
    operations of the merge train, which no test here scripts, refuse. A pull request in *pulls* reads
    green and approved unless *inspected* or *reviewed* says otherwise. *asked* counts the calls of the
    factory, and *stores* the repositories of each queue store that the executor built.
    """

    def __init__(self):
        self.pulls = {}
        self.inspected = {}
        self.reviewed = {}
        self.calls = []
        self.asked = 0
        self.stores = []

    def factory(self):
        """What `operations_factory` is set to."""
        self.asked += 1
        return self

    def _answer(self, name, *arguments, ok=True):
        self.calls.append((name, *arguments))
        return {"ok": ok} if ok else {"ok": False, "code": "NOT_SCRIPTED"}

    def candidates(self, repository):
        self.calls.append(("candidates", repository))
        return {"ok": True, "pull_requests": list(self.pulls.get(repository, []))}

    def inspect(self, repository, pr):
        self.calls.append(("inspect", repository, pr))
        return dict(self.inspected.get((repository, pr)) or _queue_inspect())

    def merge(self, repository, pr, head, base):
        return self._answer("merge", repository, pr, head, base)

    def refresh(self, repository, pr, head, base):
        self.calls.append(("refresh", repository, pr, head, base))
        return {"ok": True, "code": "PR_REFRESHED", "head_sha": "c" * 40}

    def consent_preserved(self, repository, pr, consented_head, head, base):
        self.calls.append(("consent_preserved", repository, pr, consented_head, head, base))
        return False

    def mark_candidate(self, repository, pr, candidate):
        return self._answer("mark_candidate", repository, pr, candidate)

    def queue_status(self, repository, descriptions, published):
        texts = {pr: text for pr, (text, _head) in descriptions.items()}
        self.calls.append(("queue_status", repository, texts))
        return {"ok": True, "published": {str(pr): ["a" * 40, text] for pr, text in texts.items()}}

    def train_inspect(self, repository, train_pr):
        return self._answer("train_inspect", repository, train_pr, ok=False)

    def train_build(self, repository, members, expected_base):
        return self._answer("train_build", repository, members, expected_base, ok=False)

    def train_member_merge(self, repository, train_pr, member_pr, head):
        return self._answer("train_member_merge", repository, train_pr, member_pr, head, ok=False)

    def train_close(self, repository, train_pr, reason):
        return self._answer("train_close", repository, train_pr, reason, ok=False)

    def review(self, repository, pr, head, base, executor_run, retry_of=None):
        self.calls.append(("review", repository, pr, head, base, executor_run, retry_of))
        return dict(self.reviewed.get((repository, pr)) or {"ok": True})

    def retry_review_followups(self):
        return self._answer("retry_review_followups")


@pytest.fixture
def host(monkeypatch):
    """A recording host, set as the factory of the operations, and a count of the queue stores built."""
    recording = _Host()
    monkeypatch.setattr(merge_open_prs, "operations_factory", recording.factory)
    private_store = merge_open_prs.QueueStore

    def counting(**keywords):
        recording.stores.append(sorted(keywords["repositories"]))
        return private_store(**keywords)

    monkeypatch.setattr(merge_open_prs, "QueueStore", counting)
    return recording


def _state_directory(tmp_path):
    """The directory of the private queue store that the conftest sets."""
    return tmp_path / "gate-state"


def _state_files(tmp_path):
    return sorted(path.name for path in _state_directory(tmp_path).iterdir())


def _state(tmp_path):
    return json.loads((_state_directory(tmp_path) / "automerge.json").read_text(encoding="utf-8"))


def _automerge(capsys, *, code=0):
    """The document that `--automerge --json` prints."""
    assert merge_open_prs.main(["--automerge", "--json"]) == code
    return json.loads(capsys.readouterr().out)


def _direct(records, host):
    """The rows of `run_automerge_pass` over the automerge selection, called as another caller would."""
    return merge_open_prs.run_automerge_pass(
        [records[name] for name in merge_open_prs.automerge_selection(records)], host)


def _rows(entry, records, host, capsys):
    return _direct(records, host) if entry == "pass" else _automerge(capsys)["repositories"]


def _called(host, *names):
    """The calls of *host* that name one of *names*."""
    return [call for call in host.calls if call[0] in names]


def _repositories_named(host):
    """The repositories that the calls of *host* name. `retry_review_followups` names none."""
    return {call[1] for call in host.calls if len(call) > 1}


ENTRIES = pytest.mark.parametrize("entry", ["main", "pass"])


def test_the_fake_offers_every_operation_of_the_protocol():
    assert isinstance(_Host(), ExecutorOperations)
    assert isinstance(_Host(), ReviewOperations)


@ENTRIES
@pytest.mark.parametrize(("forge", "keys"), [
    pytest.param("github", {}, id="github"),
    pytest.param("github", {"merge_batch_policy": "train-v1", "merge_candidate_policy": "label-v1",
                            "review_reuse_policy": "clean-refresh-v1"}, id="github-with-queue-keys"),
    pytest.param("gitea", {}, id="neither"),
])
def test_a_repository_that_is_not_on_forgejo_gets_no_call_and_no_state(
        entry, forge, keys, catalog, host, capsys, tmp_path):
    records = catalog([_record("docs-repo", forge, **keys)])
    host.pulls["docs-repo"] = [1, 2]

    assert _rows(entry, records, host, capsys) == [_off("docs-repo")]

    assert host.calls == []
    assert host.asked == 0
    assert host.stores == []
    assert _state_files(tmp_path) == []


@ENTRIES
@pytest.mark.parametrize(("canonical", "standalone"), [
    pytest.param([("core-repo", "forgejo"), ("docs-repo", "github")], [], id="github-last"),
    pytest.param([("docs-repo", "github"), ("core-repo", "forgejo")], [], id="github-first"),
    pytest.param([("core-repo", "forgejo"), ("docs-repo", "github")], [("example.org", "forgejo")],
                 id="github-between"),
])
def test_only_a_forgejo_repository_gets_calls_and_state_and_each_row_keeps_its_place(
        entry, canonical, standalone, catalog, host, capsys, tmp_path):
    layout = canonical + standalone
    records = catalog([_record(name, forge) for name, forge in canonical],
                      [_record(name, forge, gate_profile="product-pr") for name, forge in standalone])
    forgejo = [name for name, forge in layout if forge == "forgejo"]
    host.pulls.update({name: [1] for name, _forge in layout})

    rows = _rows(entry, records, host, capsys)

    assert [row["repository"] for row in rows] == [name for name, _forge in layout]
    assert [row for row in rows if "results" not in row] == [_off("docs-repo")]
    assert [row["results"] for row in rows if "results" in row] == [
        [{"pr": 1, "outcome": "merged"}] for _name in forgejo]
    assert _repositories_named(host) == set(forgejo)
    assert [call[1] for call in _called(host, "merge")] == forgejo
    assert set(_state(tmp_path)["repositories"]) == set(forgejo)


def test_a_decision_is_recorded_for_the_forgejo_repository_only(catalog, host, capsys):
    catalog([_record("core-repo", "forgejo"), _record("docs-repo", "github")])
    host.pulls.update({"core-repo": [1], "docs-repo": [1, 2]})

    document = _automerge(capsys)

    assert [(entry["repository"], entry["pr"], entry["outcome"]) for entry in document["facts"]] == [
        ("core-repo", 1, "merged")]


def test_a_pass_that_has_no_queue_repository_has_no_facts_and_is_ok(catalog, host, capsys):
    catalog([_record("docs-repo", "github")])
    host.pulls["docs-repo"] = [1]

    document = _automerge(capsys)

    assert document["repositories"] == [_off("docs-repo")]
    assert document["facts"] == []
    assert document["ok"] is True


def test_a_deploy_in_progress_holds_the_forgejo_repository_and_no_other(monkeypatch, catalog, host, capsys):
    monkeypatch.setattr(merge_open_prs, "deploy_guard", FakeDeployGuard(fields=IN_PROGRESS))
    catalog([_record("core-repo", "forgejo"), _record("docs-repo", "github")])
    host.pulls.update({"core-repo": [1, 2], "docs-repo": [1, 2]})

    rows = _automerge(capsys)["repositories"]

    assert rows == [{"repository": "core-repo", "skipped": True, **IN_PROGRESS}, _off("docs-repo")]
    assert _called(host, "queue_status") == [
        ("queue_status", "core-repo", {1: QUEUE_HELD, 2: QUEUE_HELD})]
    assert _repositories_named(host) == {"core-repo"}
    assert _called(host, *GATE_CALLS) == []


def test_a_deploy_in_progress_publishes_no_hold_when_no_repository_has_a_queue(
        monkeypatch, catalog, host, capsys, tmp_path):
    monkeypatch.setattr(merge_open_prs, "deploy_guard", FakeDeployGuard(fields=IN_PROGRESS))
    catalog([_record("docs-repo", "github")])
    host.pulls["docs-repo"] = [1, 2]

    assert _automerge(capsys)["repositories"] == [_off("docs-repo")]

    assert host.calls == []
    assert host.asked == 0
    assert host.stores == []
    assert _state_files(tmp_path) == []


def test_a_pass_that_waits_for_a_deploy_holds_the_forgejo_repository_and_no_other(
        monkeypatch, catalog, host, tmp_path):
    monkeypatch.setattr(merge_open_prs, "deploy_guard", FakeDeployGuard(lock=LOCK_HELD))
    records = catalog([_record("core-repo", "forgejo"), _record("docs-repo", "github")])
    host.pulls.update({"core-repo": [1, 2], "docs-repo": [1, 2]})

    core, docs = _direct(records, host)

    assert docs == _off("docs-repo")
    assert core["hold"]["reason"] == "DEPLOY_WAITING"
    assert [call[1] for call in _called(host, "queue_status")] == ["core-repo"]
    assert _repositories_named(host) == {"core-repo"}
    assert _called(host, *GATE_CALLS) == []
    assert set(_state(tmp_path)["repositories"]) == {"core-repo"}


@pytest.mark.parametrize(("error", "code", "row"), [
    pytest.param(merge_open_prs.QueueStateError("AUTOMERGE_PASS_BUSY"), 0,
                 {"skipped": True, "reason": "AUTOMERGE_PASS_BUSY"}, id="busy"),
    pytest.param(RuntimeError("lost"), 2, {"error": "lost"}, id="failed"),
])
def test_a_pass_that_ends_early_still_reports_the_repository_without_a_queue(
        monkeypatch, catalog, capsys, error, code, row):
    catalog([_record("core-repo", "forgejo"), _record("docs-repo", "github")])
    seen = []

    def ending(selected, **keywords):
        seen.append([repository.name for repository in selected])
        raise error

    monkeypatch.setattr(merge_open_prs, "run_automerge_pass", ending)

    document = _automerge(capsys, code=code)

    assert seen == [["core-repo"]]
    assert document["repositories"] == [{"repository": "core-repo", **row}, _off("docs-repo")]


QUEUE_COMMANDS = [
    ["--queue-show", "docs-repo"],
    ["--unpark", "1", "docs-repo"],
    ["--unpark-all", "docs-repo"],
    ["--reopen-review", "1", "docs-repo", "--reason", "retry"],
    ["--reopen-review-all", "docs-repo", "--reason", "retry"],
]


@pytest.fixture
def parked(catalog, host, capsys, tmp_path):
    """A catalog of one GitHub and two Forgejo repositories, after a pass that parked a pull request."""
    catalog([_record("core-repo", "forgejo"), _record("docs-repo", "github")],
            [_record("example.org", "forgejo", gate_profile="product-pr")])
    host.pulls.update({"core-repo": [1], "docs-repo": [1]})
    host.inspected[("core-repo", 1)] = _queue_inspect(review="not_approved")
    host.reviewed[("core-repo", 1)] = {"ok": True, "verdict": "CHANGES_REQUIRED"}
    _automerge(capsys)
    assert set(_state(tmp_path)["repositories"]["core-repo"]["parked"]) == {"1"}
    host.calls.clear()
    return _state_directory(tmp_path)


@pytest.mark.parametrize("argv", QUEUE_COMMANDS, ids=[command[0] for command in QUEUE_COMMANDS])
def test_each_queue_command_refuses_a_repository_without_a_queue_and_keeps_the_state(
        argv, parked, host, capsys):
    before = (parked / "automerge.json").read_bytes()
    listing = sorted(path.name for path in parked.iterdir())

    assert merge_open_prs.main(argv) == 2

    output = capsys.readouterr()
    assert output.err == "FATAL: not in the automerge queue: docs-repo\n"
    assert output.out == ""
    assert (parked / "automerge.json").read_bytes() == before
    assert sorted(path.name for path in parked.iterdir()) == listing
    assert host.calls == []


def test_the_queue_commands_still_serve_a_repository_with_a_queue(parked, capsys):
    assert merge_open_prs.main(["--queue-show", "core-repo"]) == 0
    rows = json.loads(capsys.readouterr().out)["repositories"]
    assert set(rows) == {"core-repo"}
    assert set(rows["core-repo"]["parked"]) == {"1"}


def test_the_queue_show_that_names_no_repository_lists_the_queue_repositories(parked, capsys):
    assert merge_open_prs.main(["--queue-show"]) == 0
    assert set(json.loads(capsys.readouterr().out)["repositories"]) == {"core-repo", "example.org"}


def test_the_batch_merge_still_visits_a_repository_without_a_queue(monkeypatch, catalog, capsys):
    catalog([_record("docs-repo", "github")])
    built = []

    def forge(record):
        built.append(record.name)
        return _Forge(record, [_pull(1, "a" * 40)], states={1: ["MERGEABLE"]})

    monkeypatch.setattr(merge_open_prs, "forge_factory", forge)
    monkeypatch.setattr(merge_open_prs, "ensure_head_local", lambda _pull, _cwd: True)
    monkeypatch.setattr(merge_open_prs, "changed_paths", lambda pull, _cwd: {str(pull.number)})
    monkeypatch.setattr(merge_open_prs, "conflicting_paths", lambda _pull, _cwd: ["x"])
    monkeypatch.setattr(merge_open_prs, "_fresh_remote_main", lambda _cwd: ("b" * 40, None))
    monkeypatch.setattr(merge_open_prs, "_is_ancestor", lambda _cwd, _ancestor, _descendant: True)
    monkeypatch.setattr(merge_open_prs, "UNKNOWN_RETRY_SECONDS", 0)

    assert merge_open_prs.main(["--json", "docs-repo"]) == 0

    document = json.loads(capsys.readouterr().out)
    assert built == ["docs-repo"]
    assert [(entry["repository"], entry["pr"], entry["outcome"]) for entry in document["facts"]] == [
        ("docs-repo", 1, "merged")]
