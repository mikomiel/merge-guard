"""The executor policy: the document that names what the merge executor acts on.

This is not the policy of the merge-guard command line. That one is
`merge_guard.policy`, and `tests/test_contract.py` freezes its schema. The
executor reads its own document through its own strict loader, and each loader
refuses the other's document, so neither schema can widen the other.

A `PolicyLoader` is the triple that a host injects: the document loader, the
errors that it declares, and the path of the document. The default document
loader reads TOML with the standard library's `tomllib`, so the package needs
nothing outside the standard library at run time. Whatever loader parses the
document, `check_document` then refuses each key that the schema does not name.
A misspelt key would otherwise change silently what the executor acts on.

No login has a default. A login that the document leaves out is unset, and an
unset login matches no account. Without its own login no merge reads as the
executor's own. Without a label actor it trusts no `queue/high` label. Without a
canonical record a merge that names no repository has no default to act on, and
without an alias no name is a shorthand. No value of the `ci` table has a default
either. Without the table, each read of a CI value refuses.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..evidence import CiPolicy, TrustProfile
from .contracts import TRAIN_V1_POLICY, TRAIN_V2_POLICY

# -- refusals -------------------------------------------------------------------

# A key that the schema does not name, at any level of the document.
EXECUTOR_POLICY_KEY_UNKNOWN = "EXECUTOR_POLICY_KEY_UNKNOWN"
# A known key whose value has the wrong type, a document that is not a table, a
# `ci` table whose value is missing, empty, repeated or not one of its profiles, a
# `trust.label_actors` that is no array or holds an item that is empty or no string,
# or an alias that is empty, the name of a record or repeated.
EXECUTOR_POLICY_VALUE_INVALID = "EXECUTOR_POLICY_VALUE_INVALID"


class ExecutorPolicyError(ValueError):
    """An executor policy document that the strict check refuses.

    ``code`` names the rule that refused, and ``context["keys"]`` names the keys
    that broke it, as dotted paths. `contracts.refusal_code` reads the code, as it
    reads the code of any refusal.
    """

    def __init__(self, code: str, keys: list[str]) -> None:
        super().__init__(f"{code}: {', '.join(keys)}")
        self.code = code
        self.context: dict[str, object] = {"keys": list(keys)}


# -- the schema -----------------------------------------------------------------

# The two sections that list repositories, in the order that the executor reads
# them. A merge treats both alike, but the records of `canonical_repos` are also
# the default repositories.
REPOSITORY_SECTIONS = ("canonical_repos", "standalone_repos")
# Every key of one repository record. Each value is a string. `alias` is another name
# that the merge command takes for the record.
REPOSITORY_KEYS = frozenset({
    "name", "remote", "writable_forge", "deploy_path", "gate_profile",
    "merge_batch_policy", "merge_candidate_policy", "review_reuse_policy", "alias",
})
# The tables that hold one string for each key, with the keys of each table.
# `forge.login` is the forge account that the executor acts as.
STRING_TABLES: dict[str, frozenset[str]] = {"forge": frozenset({"login"})}
# The keys of the `trust` table. `label_actors` is an array of the forge accounts whose
# `queue/high` label counts. Each is a string that is not empty.
TRUST_KEYS = frozenset({"label_actors"})
# The keys of the `ci` table, and of each record of its array `profiles`. Every value
# is a string that is not empty, and only `narrowed_profile` may be absent.
CI_REQUIRED_KEYS = ("event", "launcher_path", "base_run_event")
CI_KEYS = frozenset({*CI_REQUIRED_KEYS, "narrowed_profile", "profiles"})
CI_PROFILE_KEYS = ("name", "job")
TOP_LEVEL_KEYS = frozenset({*REPOSITORY_SECTIONS, *STRING_TABLES, "trust", "ci"})


def check_document(document: object) -> dict[str, Any]:
    """*document* as a checked executor policy, or an `ExecutorPolicyError`.

    The document must be a table. A repository section, when present, is an
    array of tables, and no alias in it is empty, the name of a record or repeated.
    `trust.label_actors`, when present, is an array of strings that are not empty.
    The `ci` table, when present, is complete. Every other table holds strings. A
    key that the schema does not name is refused at every level. Each refusal
    names every bad key of one table.
    """
    root = _table(document, "(document)")
    _refuse_unknown(root, TOP_LEVEL_KEYS, "")
    for section in REPOSITORY_SECTIONS:
        records = root.get(section, [])
        if not isinstance(records, list):
            raise ExecutorPolicyError(EXECUTOR_POLICY_VALUE_INVALID, [section])
        for index, record in enumerate(records):
            _check_string_table(record, REPOSITORY_KEYS, f"{section}[{index}]")
    _check_aliases(root)
    for name, keys in STRING_TABLES.items():
        if name in root:
            _check_string_table(root[name], keys, name)
    if "trust" in root:
        _check_trust_table(root["trust"])
    if "ci" in root:
        _check_ci_table(root["ci"])
    return root


def _table(value: object, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ExecutorPolicyError(EXECUTOR_POLICY_VALUE_INVALID, [where])
    return value


def _refuse_unknown(table: dict[str, Any], keys: frozenset[str], prefix: str) -> None:
    unknown = [f"{prefix}{key}" for key in table if key not in keys]
    if unknown:
        raise ExecutorPolicyError(EXECUTOR_POLICY_KEY_UNKNOWN, unknown)


def _check_string_table(value: object, keys: frozenset[str], where: str) -> None:
    table = _table(value, where)
    _refuse_unknown(table, keys, f"{where}.")
    _refuse_invalid([f"{where}.{key}" for key, item in table.items() if not isinstance(item, str)])


def _check_aliases(root: dict[str, Any]) -> None:
    """Refuse the first alias that is empty, is the name of a record or repeats one."""
    records = [(f"{section}[{index}]", record) for section in REPOSITORY_SECTIONS
               for index, record in enumerate(root.get(section, []))]
    names = {record["name"] for _where, record in records if "name" in record}
    seen: set[str] = set()
    for where, record in records:
        if "alias" in record:
            alias = record["alias"]
            if alias == "" or alias in names or alias in seen:
                _refuse_invalid([f"{where}.alias"])
            seen.add(alias)


def _check_trust_table(value: object) -> None:
    table = _table(value, "trust")
    _refuse_unknown(table, TRUST_KEYS, "trust.")
    actors = table.get("label_actors", [])
    if not isinstance(actors, list) or not all(_is_text(actor) for actor in actors):
        _refuse_invalid(["trust.label_actors"])


def _check_ci_table(value: object) -> None:
    table = _table(value, "ci")
    _refuse_unknown(table, CI_KEYS, "ci.")
    records = table.get("profiles")
    invalid = [f"ci.{key}" for key in CI_REQUIRED_KEYS if not _is_text(table.get(key))]
    if "narrowed_profile" in table and not _is_text(table["narrowed_profile"]):
        invalid.append("ci.narrowed_profile")
    if not isinstance(records, list) or not records:
        invalid.append("ci.profiles")
    _refuse_invalid(invalid)
    seen: dict[str, set[str]] = {key: set() for key in CI_PROFILE_KEYS}
    for index, item in enumerate(records):
        where = f"ci.profiles[{index}]"
        record = _table(item, where)
        _refuse_unknown(record, frozenset(CI_PROFILE_KEYS), f"{where}.")
        _refuse_invalid([f"{where}.{key}" for key in CI_PROFILE_KEYS
                         if not _is_text(record.get(key)) or record[key] in seen[key]])
        for key in CI_PROFILE_KEYS:
            seen[key].add(record[key])
    if "narrowed_profile" in table and table["narrowed_profile"] not in seen["name"]:
        _refuse_invalid(["ci.narrowed_profile"])


def _is_text(value: object) -> bool:
    return isinstance(value, str) and value != ""


def _refuse_invalid(keys: list[str]) -> None:
    if keys:
        raise ExecutorPolicyError(EXECUTOR_POLICY_VALUE_INVALID, keys)


# -- the loader -----------------------------------------------------------------

DocumentLoader = Callable[[Path], object]


def toml_document(path: Path) -> object:
    """The TOML document at *path*. This is the default document loader.

    It raises OSError for a file that it cannot read, and one of `TOML_ERRORS`
    for content that is not a TOML document.
    """
    with path.open("rb") as handle:
        return tomllib.load(handle)


# The errors that `toml_document` raises for content that is not a TOML document:
# text that is not TOML, and bytes that are not UTF-8.
TOML_ERRORS: tuple[type[BaseException], ...] = (tomllib.TOMLDecodeError, UnicodeDecodeError)


@dataclass(frozen=True, kw_only=True)
class PolicyLoader:
    """The executor policy that a host injects: how to parse it, its errors, and its path.

    *load_document* parses the document at a path. *document_errors* are the
    exceptions that it raises for a document that it cannot parse. Both default
    to the TOML loader. A read without a path takes the document at *path*.
    """

    load_document: DocumentLoader = toml_document
    document_errors: tuple[type[BaseException], ...] = TOML_ERRORS
    path: Path

    @property
    def error_types(self) -> tuple[type[BaseException], ...]:
        """Every error that a read raises for a document that it refuses.

        These are the refusal of the strict check and *document_errors*. A file
        that cannot be read raises OSError, which a caller handles on its own.
        """
        return (ExecutorPolicyError, *self.document_errors)

    def read(self, path: Path | None = None) -> dict[str, Any]:
        """The checked document at *path*, or at this loader's own path."""
        return check_document(self.load_document(self.path if path is None else path))


# -- readers --------------------------------------------------------------------


def executor_login(document: Mapping[str, Any]) -> str | None:
    """The executor's forge login, from a checked *document*.

    The login has no default. One that the document leaves out, or leaves empty,
    is None.
    """
    return document.get("forge", {}).get("login") or None


def label_actors(document: Mapping[str, Any]) -> frozenset[str]:
    """The forge accounts whose `queue/high` label counts, from a checked *document*.

    There is no default. A document that names none trusts no account.
    """
    return frozenset(document.get("trust", {}).get("label_actors", []))


def default_repositories(document: Mapping[str, Any]) -> tuple[str, ...]:
    """The names of the `canonical_repos` of a checked *document*, in order.

    A merge that names no repository acts on these. A record without a name has none.
    """
    return tuple(record["name"] for record in document.get("canonical_repos", [])
                 if record.get("name"))


def aliases(document: Mapping[str, Any]) -> dict[str, str]:
    """Each alias of a checked *document*, mapped to the name of the record that has it."""
    return {record["alias"]: record["name"]
            for section in REPOSITORY_SECTIONS for record in document.get(section, [])
            if record.get("alias") and record.get("name")}


def ci_policy(document: Mapping[str, Any]) -> CiPolicy | None:
    """The CI values of a checked *document*, or None when it has no `ci` table."""
    table = document.get("ci")
    if table is None:
        return None
    return CiPolicy(
        trust_profile=TrustProfile(event=table["event"], launcher_path=table["launcher_path"]),
        base_run_event=table["base_run_event"],
        job_profiles={record["job"]: record["name"] for record in table["profiles"]},
        narrowed_profile=table.get("narrowed_profile"),
    )


# The batched-merge contracts that a repository record can select. An absent or
# empty value keeps the serial queue.
MERGE_BATCH_POLICIES = frozenset({TRAIN_V1_POLICY, TRAIN_V2_POLICY})
# The one review-reuse contract. An approval of an earlier head keeps its merge
# authority at a head that a clean, content-identical refresh produced.
REVIEW_REUSE_POLICIES = frozenset({"clean-refresh-v1"})


def merge_train_mode(record: object) -> str:
    """The batched-merge contract that *record* selects, or "" for the serial queue.

    This is the record's ``merge_batch_policy``. A record without the field, or
    with a value that no contract has, keeps the serial queue.
    """
    value = getattr(record, "merge_batch_policy", "")
    return value if isinstance(value, str) and value in MERGE_BATCH_POLICIES else ""


def review_reuse_enabled(record: object) -> bool:
    """Whether *record* lets an approval keep its authority through a clean refresh.

    This is the record's ``review_reuse_policy``. A record without the field, or
    with a value that no contract has, gives False.
    """
    value = getattr(record, "review_reuse_policy", "")
    return isinstance(value, str) and value in REVIEW_REUSE_POLICIES
