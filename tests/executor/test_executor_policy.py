"""The executor policy: a document of its own, read by a strict loader.

The executor reads its own policy document, not the policy of the command line,
and each loader refuses the other's document. A key that the schema does not
name is refused at every level. No login has a default: a login that the policy
leaves out matches no account.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from merge_guard import policy as cli_policy
from merge_guard.evidence import CiPolicy, TrustProfile
from merge_guard.executor import ci, contracts, merge_open_prs, policy, train

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "executor-policy.toml"
CLI_POLICIES = [ROOT / "examples" / "merge-guard.toml", ROOT / ".github" / "merge-guard.toml"]
# The seams that configure_policy sets. A test that configures a policy restores them.
POLICY_SEAMS = ("POLICY_LOADER", "FORGEJO_LOGIN", "LABEL_ACTORS", "DEFAULT_REPOSITORIES",
                "ALIASES")

CORE_RECORD = """
[[canonical_repos]]
name = "core-repo"
remote = "git@forge.example.org:acme/core-repo.git"
writable_forge = "forgejo"
deploy_path = "/work/core-repo"
"""


def _record(name: str, alias: str | None = None, section: str = "canonical_repos") -> str:
    """One complete repository record as TOML text, with an alias when one is given."""
    alias_line = "" if alias is None else f'alias = "{alias}"\n'
    return (f'\n[[{section}]]\nname = "{name}"\n{alias_line}'
            f'remote = "git@forge.example.org:acme/{name}.git"\n'
            f'writable_forge = "forgejo"\ndeploy_path = "/work/{name}"\n')


def _policy_file(tmp_path: Path, text: str, name: str = "executor-policy.toml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _refusal(error: BaseException) -> tuple[str | None, dict[str, object]]:
    return contracts.refusal_code(error), contracts.refusal_context(error)


@pytest.fixture
def restore_policy_seams(monkeypatch):
    """Put back the seams that the test harness configured, after the test."""
    for name in POLICY_SEAMS:
        monkeypatch.setattr(merge_open_prs, name, getattr(merge_open_prs, name))
    monkeypatch.setattr(ci, "POLICY", ci.POLICY)


def _high_label_by(actor: str) -> dict[str, object]:
    return {"labels": {"1": ["queue/high"]},
            "queue_label_events": {"1": {"queue/high": {"actor": actor, "added": True}}}}


# -- the document and its loader --------------------------------------------------


def test_a_loader_given_only_a_path_reads_toml_and_declares_its_errors(tmp_path):
    path = _policy_file(tmp_path, '[forge]\nlogin = "gate-bot"\n' + CORE_RECORD)
    loader = policy.PolicyLoader(path=path)
    document = loader.read()
    assert document["forge"] == {"login": "gate-bot"}
    assert [record["name"] for record in document["canonical_repos"]] == ["core-repo"]
    assert loader.error_types == (policy.ExecutorPolicyError, tomllib.TOMLDecodeError,
                                  UnicodeDecodeError)


def test_a_read_with_a_path_reads_that_document_instead(tmp_path):
    loader = policy.PolicyLoader(path=_policy_file(tmp_path, CORE_RECORD))
    other = _policy_file(tmp_path, '[trust]\nlabel_actors = ["acme"]\n', name="other.toml")
    assert loader.read(other) == {"trust": {"label_actors": ["acme"]}}


@pytest.mark.parametrize(("text", "keys"), [
    ('colour = "blue"\n', ["colour"]),
    (CORE_RECORD + 'colour = "blue"\n', ["canonical_repos[0].colour"]),
    ('[[standalone_repos]]\nname = "shop-repo"\nforge = "forgejo"\n',
     ["standalone_repos[0].forge"]),
    ('[forge]\nlogin = "gate-bot"\nemail = "bot@example.invalid"\n', ["forge.email"]),
    # A misspelt trust key is refused rather than read as an absent one.
    ('[trust]\noperator = "acme"\n', ["trust.operator"]),
    ('flavour = "plain"\nshapes = []\n', ["flavour", "shapes"]),
], ids=["top-level", "repository", "second-section", "forge", "trust", "every-unknown-key"])
def test_an_unknown_key_is_refused(tmp_path, text, keys):
    loader = policy.PolicyLoader(path=_policy_file(tmp_path, text))
    with pytest.raises(policy.ExecutorPolicyError) as caught:
        loader.read()
    assert _refusal(caught.value) == ("EXECUTOR_POLICY_KEY_UNKNOWN", {"keys": keys})
    assert str(caught.value) == "EXECUTOR_POLICY_KEY_UNKNOWN: " + ", ".join(keys)


@pytest.mark.parametrize(("text", "keys"), [
    ('canonical_repos = "core-repo"\n', ["canonical_repos"]),
    ('canonical_repos = ["core-repo"]\n', ["canonical_repos[0]"]),
    ('[[standalone_repos]]\nname = "shop-repo"\ndeploy_path = 7\n',
     ["standalone_repos[0].deploy_path"]),
    ('forge = "gate-bot"\n', ["forge"]),
    ('[forge]\nlogin = ["gate-bot"]\n', ["forge.login"]),
], ids=["section-not-an-array", "record-not-a-table", "record-value", "table-not-a-table",
        "login-not-a-string"])
def test_a_known_key_with_a_value_of_the_wrong_type_is_refused(tmp_path, text, keys):
    loader = policy.PolicyLoader(path=_policy_file(tmp_path, text))
    with pytest.raises(policy.ExecutorPolicyError) as caught:
        loader.read()
    assert _refusal(caught.value) == ("EXECUTOR_POLICY_VALUE_INVALID", {"keys": keys})


def test_an_injected_document_loader_is_checked_like_the_default(tmp_path):
    """The strict check applies to whatever the document loader parses."""
    path = _policy_file(tmp_path, "")
    for document, code in ((["core-repo"], "EXECUTOR_POLICY_VALUE_INVALID"),
                           ({"colour": "blue"}, "EXECUTOR_POLICY_KEY_UNKNOWN")):
        loader = policy.PolicyLoader(load_document=lambda _path, document=document: document,
                                     document_errors=(), path=path)
        with pytest.raises(policy.ExecutorPolicyError) as caught:
            loader.read()
        assert contracts.refusal_code(caught.value) == code
        assert loader.error_types == (policy.ExecutorPolicyError,)


@pytest.mark.parametrize(("content", "error"), [
    (b'[forge\nlogin = "gate-bot"\n', tomllib.TOMLDecodeError),
    (b'[forge]\nlogin = "gate-\xff"\n', UnicodeDecodeError),
], ids=["not-toml", "not-utf-8"])
def test_a_document_that_does_not_parse_raises_a_declared_error(tmp_path, content, error):
    path = tmp_path / "executor-policy.toml"
    path.write_bytes(content)
    loader = policy.PolicyLoader(path=path)
    with pytest.raises(error) as caught:
        loader.read()
    assert isinstance(caught.value, loader.error_types)


# -- the ci table ------------------------------------------------------------------

CI_TABLE = """
[ci]
event = "proposal"
launcher_path = "ci/gate.yml"
base_run_event = "landed"
narrowed_profile = "suite/smoke"

[[ci.profiles]]
name = "suite/full"
job = "everything"

[[ci.profiles]]
name = "suite/smoke"
job = "puff"
"""
CI_POLICY = CiPolicy(
    trust_profile=TrustProfile(event="proposal", launcher_path="ci/gate.yml"),
    base_run_event="landed",
    job_profiles={"everything": "suite/full", "puff": "suite/smoke"},
    narrowed_profile="suite/smoke",
)
FULL = {"name": "suite/full", "job": "everything"}
SMOKE = {"name": "suite/smoke", "job": "puff"}
ABSENT = object()
CI_UNKNOWN, CI_INVALID = "EXECUTOR_POLICY_KEY_UNKNOWN", "EXECUTOR_POLICY_VALUE_INVALID"
# A value that each key refuses, by the name of its fault.
CI_FAULTS = {"missing": ABSENT, "empty": "", "wrong-type": 7}


def _changed(table, changes):
    return {key: value for key, value in {**table, **changes}.items() if value is not ABSENT}


@pytest.mark.parametrize(("changes", "code", "keys"), [
    *(pytest.param({key: value}, CI_INVALID, [f"ci.{key}"], id=f"{key}-{fault}")
      for key in ("event", "launcher_path", "base_run_event", "profiles")
      for fault, value in CI_FAULTS.items()),
    *(pytest.param({"profiles": [FULL, _changed(SMOKE, {key: value})]}, CI_INVALID,
                   [f"ci.profiles[1].{key}"], id=f"profile-{key}-{fault}")
      for key in ("name", "job")
      for fault, value in {**CI_FAULTS, "repeated": FULL[key]}.items()),
    pytest.param({"narrowed_profile": ""}, CI_INVALID, ["ci.narrowed_profile"], id="narrowed-empty"),
    pytest.param({"narrowed_profile": 7}, CI_INVALID, ["ci.narrowed_profile"], id="narrowed-wrong-type"),
    # The name of a job is no profile.
    pytest.param({"narrowed_profile": "puff"}, CI_INVALID, ["ci.narrowed_profile"],
                 id="narrowed-is-no-profile"),
    pytest.param({"profiles": []}, CI_INVALID, ["ci.profiles"], id="no-profile"),
    pytest.param({"profiles": ["suite/full"]}, CI_INVALID, ["ci.profiles[0]"], id="profile-not-a-table"),
    pytest.param({"event": ABSENT, "base_run_event": ""}, CI_INVALID, ["ci.event", "ci.base_run_event"],
                 id="every-bad-key"),
    pytest.param({"colour": "blue"}, CI_UNKNOWN, ["ci.colour"], id="unknown-key"),
    pytest.param({"profiles": [FULL, {**SMOKE, "alias": "p"}]}, CI_UNKNOWN, ["ci.profiles[1].alias"],
                 id="unknown-profile-key"),
    pytest.param(None, CI_INVALID, ["ci"], id="not-a-table"),
])
def test_a_ci_table_with_a_fault_is_refused(changes, code, keys):
    table = tomllib.loads(CI_TABLE)["ci"]
    assert policy.check_document({"ci": table}) == {"ci": table}
    with pytest.raises(policy.ExecutorPolicyError) as caught:
        policy.check_document({"ci": "gate.yml" if changes is None else _changed(table, changes)})
    assert _refusal(caught.value) == (code, {"keys": keys})


@pytest.mark.parametrize(("text", "expected"), [
    (CI_TABLE, CI_POLICY),
    (CI_TABLE.replace('narrowed_profile = "suite/smoke"\n', ""), replace(CI_POLICY, narrowed_profile=None)),
    (CORE_RECORD, None),
], ids=["whole-table", "no-narrowed-profile", "no-table"])
def test_the_ci_values_come_from_the_policy(restore_policy_seams, tmp_path, text, expected):
    loader = policy.PolicyLoader(path=_policy_file(tmp_path, text))
    values = policy.ci_policy(loader.read())
    assert values == expected
    if expected is not None:
        # The order is the strength, and two equal mappings may differ in it.
        assert list(values.job_profiles) == list(expected.job_profiles)
    merge_open_prs.configure_policy(loader)
    assert ci.POLICY == expected


def test_a_ci_table_that_does_not_load_changes_no_seam(restore_policy_seams, tmp_path):
    before = ci.POLICY
    path = _policy_file(tmp_path, CI_TABLE + 'colour = "blue"\n')
    with pytest.raises(policy.ExecutorPolicyError):
        merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert ci.POLICY is before


# -- two documents, two loaders ---------------------------------------------------


def test_the_command_line_loader_refuses_an_executor_document():
    document = tomllib.loads(FIXTURE.read_text(encoding="utf-8"))
    with pytest.raises(cli_policy.Unusable, match="policy_unknown_field"):
        cli_policy.load_policy(document)
    # The executor's own loader takes the same document.
    assert policy.PolicyLoader(path=FIXTURE).read() == document


@pytest.mark.parametrize("path", CLI_POLICIES, ids=lambda path: path.relative_to(ROOT).as_posix())
def test_the_executor_loader_refuses_a_command_line_policy_file(path):
    document = tomllib.loads(path.read_text(encoding="utf-8"))
    # The command line's schema knows every field of the same file.
    assert cli_policy.unknown_fields(document) == []
    with pytest.raises(policy.ExecutorPolicyError) as caught:
        policy.PolicyLoader(path=path).read()
    assert _refusal(caught.value) == ("EXECUTOR_POLICY_KEY_UNKNOWN", {"keys": list(document)})


# -- the logins -------------------------------------------------------------------


@pytest.mark.parametrize("trust", [
    "",
    "[trust]\n",
    "[trust]\nlabel_actors = []\n",
], ids=["no-trust-table", "no-operator-key", "empty-operator-login"])
def test_a_policy_without_an_operator_login_trusts_nobody(restore_policy_seams, tmp_path, trust):
    path = _policy_file(tmp_path, '[forge]\nlogin = "gate-bot"\n' + trust + CORE_RECORD)
    merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert merge_open_prs.LABEL_ACTORS == frozenset()
    for actor in ("acme", "gate-bot", ""):
        assert merge_open_prs.queue_priorities(_high_label_by(actor), [1]) == (
            {1: merge_open_prs.PRIORITY_NORMAL}, [], [1])


def test_the_operator_login_of_the_policy_is_the_one_trusted_account(restore_policy_seams,
                                                                    tmp_path):
    path = _policy_file(tmp_path, '[trust]\nlabel_actors = ["acme"]\n' + CORE_RECORD)
    merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert merge_open_prs.queue_priorities(_high_label_by("Acme"), [1]) == (
        {1: merge_open_prs.PRIORITY_HIGH}, [], [])
    assert merge_open_prs.queue_priorities(_high_label_by("gate-bot"), [1]) == (
        {1: merge_open_prs.PRIORITY_NORMAL}, [], [1])


def test_the_executor_login_comes_from_the_policy(restore_policy_seams, tmp_path):
    path = _policy_file(tmp_path, '[forge]\nlogin = "executor-account"\n' + CORE_RECORD)
    merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert merge_open_prs.FORGEJO_LOGIN == "executor-account"


def test_a_policy_with_no_login_leaves_the_executor_login_unset(
    restore_policy_seams, tmp_path
):
    path = _policy_file(tmp_path, CORE_RECORD)
    merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert merge_open_prs.FORGEJO_LOGIN is None


def test_a_policy_that_does_not_load_changes_no_seam(restore_policy_seams, tmp_path):
    before = [getattr(merge_open_prs, name) for name in POLICY_SEAMS]
    path = _policy_file(tmp_path, '[trust]\nlabel_actors = ["someone"]\ncolour = "blue"\n')
    with pytest.raises(policy.ExecutorPolicyError):
        merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert [getattr(merge_open_prs, name) for name in POLICY_SEAMS] == before


def test_the_harness_takes_its_catalog_and_its_logins_from_the_fixture():
    fixture = policy.PolicyLoader(path=FIXTURE).read()
    assert (policy.executor_login(fixture), policy.label_actors(fixture)) == (
        "gate-bot", frozenset({"acme"}))
    assert (merge_open_prs.FORGEJO_LOGIN, merge_open_prs.LABEL_ACTORS) == (
        policy.executor_login(fixture), policy.label_actors(fixture))
    assert merge_open_prs.load_repositories() == merge_open_prs.load_repositories(FIXTURE)


# -- the label actors, the default repositories and the aliases ----------------------


@pytest.mark.parametrize(("actor", "trusted"), [
    ("acme", True), ("deputy", True), ("Deputy", True),
    ("gate-bot", False), ("deputy2", False), ("", False),
], ids=["first-listed", "second-listed", "second-listed-in-other-case", "executor", "longer-name",
        "empty-name"])
def test_a_high_label_counts_when_a_listed_account_added_it(restore_policy_seams, tmp_path,
                                                            actor, trusted):
    path = _policy_file(tmp_path, '[trust]\nlabel_actors = ["acme", "deputy"]\n' + CORE_RECORD)
    merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert merge_open_prs.LABEL_ACTORS == frozenset({"acme", "deputy"})
    assert merge_open_prs.queue_priorities(_high_label_by(actor), [1]) == (
        ({1: merge_open_prs.PRIORITY_HIGH}, [], []) if trusted
        else ({1: merge_open_prs.PRIORITY_NORMAL}, [], [1]))


def test_a_high_label_is_ignored_while_no_label_actor_is_listed(monkeypatch):
    """No `trust` table, no key and an empty array all leave the set empty, and it trusts nobody."""
    for document in ({}, {"trust": {}}, {"trust": {"label_actors": []}}):
        assert policy.label_actors(document) == frozenset()
        monkeypatch.setattr(merge_open_prs, "LABEL_ACTORS", policy.label_actors(document))
        for actor in ("acme", "gate-bot", "Acme", ""):
            assert merge_open_prs.queue_priorities(_high_label_by(actor), [1]) == (
                {1: merge_open_prs.PRIORITY_NORMAL}, [], [1])


@pytest.mark.parametrize(("text", "code", "keys"), [
    ('[trust]\nlabel_actors = "acme"\n', policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["trust.label_actors"]),
    ('[trust]\nlabel_actors = { name = "acme" }\n', policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["trust.label_actors"]),
    ('[trust]\nlabel_actors = [""]\n', policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["trust.label_actors"]),
    ('[trust]\nlabel_actors = ["acme", ""]\n', policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["trust.label_actors"]),
    ('[trust]\nlabel_actors = ["acme", 7]\n', policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["trust.label_actors"]),
    ('[trust]\nlabel_actors = [["acme"]]\n', policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["trust.label_actors"]),
    ('trust = ["acme"]\n', policy.EXECUTOR_POLICY_VALUE_INVALID, ["trust"]),
    # The login of the operator is no key of the schema any more.
    ('[trust]\noperator_login = "acme"\n', policy.EXECUTOR_POLICY_KEY_UNKNOWN,
     ["trust.operator_login"]),
    (CORE_RECORD + 'alias = ""\n', policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["canonical_repos[0].alias"]),
    (CORE_RECORD + "alias = 7\n", policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["canonical_repos[0].alias"]),
    (_record("core-repo", "core-repo"), policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["canonical_repos[0].alias"]),
    # The name of a record of the other section, which the document lists later.
    (_record("core-repo", "shop-repo") + _record("shop-repo", section="standalone_repos"),
     policy.EXECUTOR_POLICY_VALUE_INVALID, ["canonical_repos[0].alias"]),
    (_record("core-repo", "c") + _record("docs-repo", "c"), policy.EXECUTOR_POLICY_VALUE_INVALID,
     ["canonical_repos[1].alias"]),
    (_record("core-repo", "c") + _record("shop-repo", "c", "standalone_repos"),
     policy.EXECUTOR_POLICY_VALUE_INVALID, ["standalone_repos[0].alias"]),
], ids=["actors-not-an-array", "actors-a-table", "actors-one-empty", "actors-second-empty",
        "actors-not-a-string", "actors-nested-array", "trust-not-a-table",
        "operator-login-unknown", "alias-empty", "alias-not-a-string", "alias-is-its-own-name",
        "alias-is-a-later-name", "alias-repeated", "alias-repeated-in-the-other-section"])
def test_a_label_actors_or_an_alias_with_a_fault_is_refused(tmp_path, text, code, keys):
    loader = policy.PolicyLoader(path=_policy_file(tmp_path, text))
    with pytest.raises(policy.ExecutorPolicyError) as caught:
        loader.read()
    assert _refusal(caught.value) == (code, {"keys": keys})


def test_the_default_repositories_and_the_aliases_come_from_the_policy(restore_policy_seams,
                                                                       tmp_path):
    text = (_record("zulu", "z") + _record("alpha") + _record("shop-repo", "shop", "standalone_repos")
            + _record("hub-repo", section="standalone_repos"))
    merge_open_prs.configure_policy(policy.PolicyLoader(path=_policy_file(tmp_path, text)))
    # The canonical records alone, in the order of the document.
    assert merge_open_prs.DEFAULT_REPOSITORIES == ("zulu", "alpha")
    assert merge_open_prs.ALIASES == {"z": "zulu", "shop": "shop-repo"}
    records = merge_open_prs.load_repositories()
    assert [record.name for record in merge_open_prs.resolve_selection([], records)] == [
        "zulu", "alpha"]
    assert [record.name for record in merge_open_prs.resolve_selection(["shop", "z"], records)] == [
        "shop-repo", "zulu"]


def test_a_policy_with_no_canonical_record_and_no_alias_gives_no_default_and_no_alias(
        restore_policy_seams, tmp_path, capsys):
    path = _policy_file(tmp_path, _record("shop-repo", section="standalone_repos"))
    merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert (merge_open_prs.DEFAULT_REPOSITORIES, merge_open_prs.ALIASES) == ((), {})
    records = merge_open_prs.load_repositories()
    with pytest.raises(RuntimeError, match="no default repository"):
        merge_open_prs.resolve_selection([], records)
    # A bare merge reports the refusal and exits 2. A named repository still resolves.
    assert merge_open_prs.main(["--dry-run"]) == 2
    assert "FATAL: no repository is named" in capsys.readouterr().err
    assert [record.name for record in merge_open_prs.resolve_selection(["shop-repo"], records)] == [
        "shop-repo"]


def test_the_harness_takes_its_default_repositories_and_aliases_from_the_fixture():
    fixture = policy.PolicyLoader(path=FIXTURE).read()
    assert (policy.default_repositories(fixture), policy.aliases(fixture)) == (
        ("core-repo", "docs-repo"), {"core": "core-repo", "docs": "docs-repo"})
    assert (merge_open_prs.DEFAULT_REPOSITORIES, merge_open_prs.ALIASES) == (
        policy.default_repositories(fixture), policy.aliases(fixture))


# A document that differs from the fixture in every value that `configure_policy` takes.
ONLY_RECORD = {"name": "only-repo", "alias": "only", "writable_forge": "forgejo",
               "remote": "git@forge.example.org:acme/only-repo.git", "deploy_path": "/work/only-repo"}
OTHER_DOCUMENT = {
    "forge": {"login": "other-bot"},
    "trust": {"label_actors": ["other"]},
    "canonical_repos": [ONLY_RECORD],
    "ci": tomllib.loads(CI_TABLE)["ci"],
}


@pytest.mark.parametrize("fault", [
    {"colour": "blue"},
    {"trust": {"label_actors": [""]}},
    {"standalone_repos": [{**ONLY_RECORD, "name": "second-repo"}]},
], ids=["unknown-key", "label-actor", "alias"])
def test_a_document_that_does_not_load_leaves_every_seam_as_it_was(restore_policy_seams, tmp_path,
                                                                   fault):
    assert policy.check_document(OTHER_DOCUMENT) == OTHER_DOCUMENT
    before = [getattr(merge_open_prs, name) for name in POLICY_SEAMS] + [ci.POLICY]
    document = {**OTHER_DOCUMENT, **fault}
    loader = policy.PolicyLoader(load_document=lambda _path: document, document_errors=(),
                                 path=tmp_path / "other.toml")
    with pytest.raises(policy.ExecutorPolicyError):
        merge_open_prs.configure_policy(loader)
    assert [getattr(merge_open_prs, name) for name in POLICY_SEAMS] + [ci.POLICY] == before


# -- the catalog read -------------------------------------------------------------


def test_the_configured_policy_is_the_default_catalog(restore_policy_seams, tmp_path):
    path = _policy_file(tmp_path, CORE_RECORD + 'review_reuse_policy = "clean-refresh-v1"\n'
                        'merge_batch_policy = "train-v2"\n')
    merge_open_prs.configure_policy(policy.PolicyLoader(path=path))
    assert merge_open_prs.load_repositories() == {
        "core-repo": merge_open_prs.Repository(
            "core-repo", Path("/work/core-repo"), "forgejo", "acme/core-repo",
            merge_batch_policy="train-v2", review_reuse_policy="clean-refresh-v1"),
    }


# One argv for each command that reads the catalog before it does anything else.
CATALOG_COMMANDS = {
    "merge": ["--dry-run"],
    "queue": ["--queue-show"],
    "reopen": ["--reopen-review", "7", "--reason", "retry the review", "core-repo"],
}
BROKEN_DOCUMENTS = {
    "unknown-key": b'colour = "blue"\n',
    "not-toml": b"[forge\n",
    "not-utf-8": b'[forge]\nlogin = "\xff"\n',
}


@pytest.mark.parametrize("document", BROKEN_DOCUMENTS)
@pytest.mark.parametrize("command", CATALOG_COMMANDS)
def test_each_command_reports_a_declared_policy_error_and_exits_2(monkeypatch, tmp_path, capsys,
                                                                  command, document):
    path = tmp_path / "executor-policy.toml"
    path.write_bytes(BROKEN_DOCUMENTS[document])
    loader = policy.PolicyLoader(path=path)
    with pytest.raises(loader.error_types) as refused:
        loader.read()
    monkeypatch.setattr(merge_open_prs, "POLICY_LOADER", loader)
    assert merge_open_prs.main(CATALOG_COMMANDS[command]) == 2
    # The line names the loader's own error. A catalog that loaded and named no
    # repository would exit 2 too, but for an unknown repository.
    assert f"FATAL: {refused.value}\n" in capsys.readouterr().err


@pytest.mark.parametrize("command", CATALOG_COMMANDS)
def test_an_error_that_the_loader_does_not_declare_is_not_reported(monkeypatch, tmp_path,
                                                                   command):
    path = tmp_path / "executor-policy.toml"
    path.write_bytes(BROKEN_DOCUMENTS["not-toml"])
    monkeypatch.setattr(merge_open_prs, "POLICY_LOADER",
                        policy.PolicyLoader(path=path, document_errors=()))
    with pytest.raises(tomllib.TOMLDecodeError):
        merge_open_prs.main(CATALOG_COMMANDS[command])


def test_without_a_configured_policy_the_catalog_read_refuses(monkeypatch):
    monkeypatch.setattr(merge_open_prs, "POLICY_LOADER", None)
    with pytest.raises(contracts.GateError) as caught:
        merge_open_prs.load_repositories()
    assert _refusal(caught.value) == ("EXECUTOR_PORT_UNCONFIGURED",
                                      {"seam": "load_catalog_document"})


# -- what the train reads from a repository record ---------------------------------


@pytest.mark.parametrize(("record", "mode"), [
    (SimpleNamespace(merge_batch_policy="train-v1"), "train-v1"),
    (SimpleNamespace(merge_batch_policy="train-v2"), "train-v2"),
    (SimpleNamespace(merge_batch_policy=""), ""),
    (SimpleNamespace(merge_batch_policy="train-v3"), ""),
    (SimpleNamespace(merge_batch_policy=["train-v1"]), ""),
    (SimpleNamespace(), ""),
], ids=["v1", "v2", "empty", "unknown", "not-a-string", "absent"])
def test_the_train_mode_is_the_batch_policy_of_the_record(record, mode):
    assert policy.merge_train_mode(record) == mode


@pytest.mark.parametrize(("record", "enabled"), [
    (SimpleNamespace(review_reuse_policy="clean-refresh-v1"), True),
    (SimpleNamespace(review_reuse_policy=""), False),
    (SimpleNamespace(review_reuse_policy="clean-refresh-v2"), False),
    (SimpleNamespace(review_reuse_policy=["clean-refresh-v1"]), False),
    (SimpleNamespace(), False),
], ids=["clean-refresh", "empty", "unknown", "not-a-string", "absent"])
def test_review_reuse_is_the_reuse_policy_of_the_record(record, enabled):
    assert policy.review_reuse_enabled(record) is enabled


def test_the_train_reads_the_repository_record():
    """The train reads its mode and its review reuse from the repository record itself.

    No host binds a reader, so a record decides both.
    """
    batched = merge_open_prs.Repository(
        "core-repo", Path("/work/core-repo"), "forgejo", "acme/core-repo",
        merge_batch_policy="train-v1", review_reuse_policy="clean-refresh-v1")
    serial = merge_open_prs.Repository(
        "docs-repo", Path("/work/docs-repo"), "forgejo", "acme/docs-repo")
    assert (train.merge_train_mode(batched), train.merge_train_mode(serial)) == ("train-v1", "")
    assert train._train_mode_of(batched) == "train-v1"
    with pytest.raises(contracts.GateError) as caught:
        train._train_mode_of(serial)
    assert contracts.refusal_code(caught.value) == "TRAIN_POLICY_DISABLED"
    assert (train.review_reuse_enabled(batched), train.review_reuse_enabled(serial)) == (
        True, False)


# Runs in an isolated interpreter that no harness configured: no conftest, no
# PYTHON* variable, and no working directory on the import path. It prints, as
# JSON, what the train answers for a record that names both policies and for one
# that names neither. A refusal shows its code in place of an answer.
TRAIN_ANSWERS = """
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from merge_guard.executor import contracts, merge_open_prs, train

batched = merge_open_prs.Repository(
    "core-repo", Path("/work/core-repo"), "forgejo", "acme/core-repo",
    merge_batch_policy="train-v2", review_reuse_policy="clean-refresh-v1")
serial = merge_open_prs.Repository(
    "docs-repo", Path("/work/docs-repo"), "forgejo", "acme/docs-repo")


def answer(read, record):
    try:
        return read(record)
    except contracts.GateError as exc:
        return exc.code


print(json.dumps({
    "mode": [answer(train.merge_train_mode, record) for record in (batched, serial)],
    "reuse": [answer(train.review_reuse_enabled, record) for record in (batched, serial)],
}))
"""


def test_the_train_reads_the_repository_record_in_a_fresh_interpreter():
    """Nothing binds the readers there, and the train still answers from the record."""
    done = subprocess.run([sys.executable, "-I", "-B", "-c", TRAIN_ANSWERS, str(ROOT)],
                          capture_output=True, text=True, check=False, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"mode": ["train-v2", ""], "reuse": [True, False]}


# -- the closure ------------------------------------------------------------------

# Runs in an isolated interpreter and prints every top-level module that loading the
# policy module brought in, other than the standard library and this package.
LOAD = """
import sys

sys.path.insert(0, sys.argv[1])
before = set(sys.modules)
import merge_guard.executor.policy
loaded = {name.partition(".")[0] for name in set(sys.modules) - before}
print(*sorted(loaded - set(sys.stdlib_module_names) - {"merge_guard"}))
"""


def test_the_policy_module_loads_with_the_standard_library_alone():
    done = subprocess.run([sys.executable, "-I", "-B", "-c", LOAD, str(ROOT)],
                          capture_output=True, text=True, check=False, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == []
