"""Conservative, deterministic change classifier.

It turns the changed paths and the shape of a diff into a class (``C1``, ``C2``
or ``C3``), the ids of the matched rules and an assurance route. It never runs
code of the change it classifies. The classification functions are pure; the
only I/O is :func:`load_rules` reading the file a caller names, so importing the
module reads no file.

The policy is data, a TOML rule file that ``docs/classifier-rules.md``
documents. There is no default: a call without rules is refused, and
``reference-rules.toml`` is an example, read only when a caller passes it.

``C3`` requires first that every changed path is an approved model-definition
file. The reference set approves none, so ``C3`` never fires with it.

The module was extracted from another repository. The section labels (§) in its
tests are those of the specification it was written against, which is not here.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
import unicodedata
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The rule ids this module emits itself. They are not policy, so no rule file
# defines them, and a path rule may not reuse one: an id names exactly one rule.
_C1_UNKNOWN_CONTRADICTORY = "C1-UNKNOWN-CONTRADICTORY"
C3_MODEL_DEFINITION_ONLY = "C3-MODEL-DEFINITION-ONLY"
DEFAULT_C2 = "DEFAULT-C2"
_ENGINE_RULE_IDS = frozenset(
    {_C1_UNKNOWN_CONTRADICTORY, C3_MODEL_DEFINITION_ONLY, DEFAULT_C2}
)

# A path rule only ever escalates a change, so the one class it can select is
# the strongest. Weaker classes come from the C3 allowlist and the C2 default.
_PATH_RULE_CLASS = "C1"


class RulesUnusable(ValueError):
    """A rule file or rule table cannot be used.

    The message is a stable ``rules_*`` reason, optionally followed by ``: `` and a
    detail. Callers branch on the reason; the detail is for people.
    """


class RulesRequired(RulesUnusable):
    """A call gave no rule set (``rules_required``).

    It is a :class:`RulesUnusable`, so a caller that refuses an unusable file refuses
    this too.
    """


class PathQuoted(ValueError):
    """A changed path starts with ``"``: Git printed it in quoted form.

    No rule would match the quoted text. The message is ``path_quoted: `` and the
    path.
    """


#: Every field a rule file accepts, by section. An unknown field is a refusal, not
#: a warning: a typo would otherwise silently change which paths escalate. ``rule``
#: is an array of tables (``[[rule]]``); the other two sections are plain tables.
RULE_FILE_FIELDS: dict[str, frozenset[str]] = {
    "rule": frozenset({"id", "class", "exact", "prefixes", "exempt_prefixes", "exempt_suffixes"}),
    "doc_only": frozenset({"suffixes", "prefixes"}),
    "model_definition": frozenset({"files", "fields"}),
}

# Entries are matched as plain text. These characters almost always mean the
# entry was written as a glob, which would silently match nothing, so it is
# refused. A path that really contains one is covered by a prefix that stops
# before it.
_GLOB_CHARACTERS = re.compile(r"[*?\[\]]")


@dataclass(frozen=True)
class PathRule:
    """One path rule: the paths it selects, minus the paths it exempts."""

    rule_id: str
    exact: frozenset[str]
    prefixes: tuple[str, ...]
    exempt_prefixes: tuple[str, ...]
    exempt_suffixes: tuple[str, ...]

    def matches(self, path: str) -> bool:
        if path not in self.exact and not path.startswith(self.prefixes):
            return False
        return not (path.startswith(self.exempt_prefixes) or path.endswith(self.exempt_suffixes))


@dataclass(frozen=True)
class Rules:
    """A validated rule set: the policy the classification functions apply."""

    path_rules: tuple[PathRule, ...]
    doc_only_suffixes: tuple[str, ...]
    doc_only_prefixes: tuple[str, ...]
    model_files: frozenset[str]
    model_fields: frozenset[str]


#: The segments of an entry that a path holds whole, by what the entry is matched
#: against. A prefix may stop inside its last segment and a suffix may start inside
#: its first, so the prefix ``a/.`` selects ``a/.ci``.
_WHOLE_SEGMENTS = {"path": slice(None), "prefix": slice(None, -1), "suffix": slice(1, None)}


def _entries(value: Any, where: str, *, kind: str | None) -> tuple[str, ...]:
    """A list of literal strings; an entry that is almost certainly a mistake is refused.

    *kind* is ``path``, ``prefix``, ``suffix`` or, for names that are not paths,
    ``None``. ``docs/classifier-rules.md`` lists what is refused.
    """

    if not isinstance(value, list):
        raise RulesUnusable(f"rules_wrong_type: {where}")
    for index, entry in enumerate(value):
        if not isinstance(entry, str):
            raise RulesUnusable(f"rules_wrong_type: {where}[{index}]")
        if (
            not entry
            or entry != entry.strip()
            or _GLOB_CHARACTERS.search(entry)
            or "\\" in entry
            or "\0" in entry
            or (kind in ("path", "prefix") and entry.startswith(("/", "./")))
            or (kind and {"", ".", ".."}.intersection(entry.split("/")[_WHOLE_SEGMENTS[kind]]))
        ):
            raise RulesUnusable(f"rules_entry_invalid: {where}[{index}]")
    return tuple(value)


def _has_control_character(text: str) -> bool:
    """Whether *text* could end an output line early or shift a column."""

    return any(unicodedata.category(char) == "Cc" or char in "\u2028\u2029" for char in text)


def _refusal_text(value: Any) -> str:
    """*value* as a refusal may print it: as written if it is plain text, else escaped.

    A key or a path that a caller chose must not split the refusal line or forge a
    second one.
    """

    if isinstance(value, str) and not _has_control_character(value):
        return value
    try:
        text = str(value)
    except Exception:  # noqa: BLE001 - any failure to render must still refuse
        return f"<{type(value).__name__}>"
    return ascii(text)


def _invisible_at_an_end(text: str) -> bool:
    """Whether *text* starts or ends with whitespace or a format character (``Cf``)."""

    return any(
        char.isspace() or unicodedata.category(char) == "Cf" for char in (text[0], text[-1])
    )


def _unknown_fields(data: dict[str, Any]) -> list[str]:
    """Fields the format does not accept, as dotted paths.

    A section of the wrong type is left to :func:`validate_rules`.
    """

    found = [_refusal_text(key) for key in data if key not in RULE_FILE_FIELDS]
    for section in ("doc_only", "model_definition"):
        table = data.get(section)
        if isinstance(table, dict):
            found += [
                f"{section}.{_refusal_text(key)}"
                for key in table
                if key not in RULE_FILE_FIELDS[section]
            ]
    rules = data.get("rule")
    if isinstance(rules, list):
        for index, item in enumerate(rules):
            if isinstance(item, dict):
                found += [
                    f"rule[{index}].{_refusal_text(key)}"
                    for key in item
                    if key not in RULE_FILE_FIELDS["rule"]
                ]
    return found


def _path_rule(index: int, item: Any, seen: set[str]) -> PathRule:
    where = f"rule[{index}]"
    if not isinstance(item, dict):
        raise RulesUnusable(f"rules_wrong_type: {where}")
    for field in ("id", "class"):
        if field not in item:
            raise RulesUnusable(f"rules_missing_field: {where}.{field}")
    rule_id = item["id"]
    if not isinstance(rule_id, str):
        raise RulesUnusable(f"rules_wrong_type: {where}.id")
    if _has_control_character(rule_id):
        # The detail names the field, never the id: the id is the text at fault.
        # Checked before blankness, so an id of only tabs or newlines is invalid.
        raise RulesUnusable(f"rules_rule_id_invalid: {where}.id")
    if not rule_id.strip():
        raise RulesUnusable(f"rules_rule_id_empty: {where}.id")
    if _invisible_at_an_end(rule_id):
        # Padding does not show in a row: ``AUTH`` and ``AUTH `` would read as one id,
        # and ``DEFAULT-C2 `` as the engine's own. The same holds for an invisible
        # format character (Unicode category ``Cf``, such as a zero-width space) at
        # either end. Spaces inside an id are fine. The detail names the field,
        # never the id, as for a control character.
        raise RulesUnusable(f"rules_rule_id_invalid: {where}.id")
    if rule_id in seen or rule_id in _ENGINE_RULE_IDS:
        raise RulesUnusable(f"rules_rule_id_duplicate: {rule_id}")
    seen.add(rule_id)
    if item["class"] != _PATH_RULE_CLASS:
        raise RulesUnusable(f"rules_class_invalid: {where}.class")
    exact = _entries(item.get("exact", []), f"{where}.exact", kind="path")
    prefixes = _entries(item.get("prefixes", []), f"{where}.prefixes", kind="prefix")
    if not exact and not prefixes:
        # A rule that selects nothing never fires: a hole, not a policy.
        raise RulesUnusable(f"rules_missing_field: {where}.exact or {where}.prefixes")
    return PathRule(
        rule_id,
        frozenset(exact),
        prefixes,
        _entries(item.get("exempt_prefixes", []), f"{where}.exempt_prefixes", kind="prefix"),
        _entries(item.get("exempt_suffixes", []), f"{where}.exempt_suffixes", kind="suffix"),
    )


def validate_rules(data: Any) -> Rules:
    """Validate a parsed rule table; raises :class:`RulesUnusable`, never falls back."""

    if not isinstance(data, dict):
        raise RulesUnusable("rules_wrong_type: (top level)")
    unknown = _unknown_fields(data)
    if unknown:
        raise RulesUnusable("rules_unknown_field: " + ", ".join(sorted(unknown)))
    missing = [name for name in RULE_FILE_FIELDS if name not in data]
    if data.get("rule") == []:
        missing.append("rule")
    if missing:
        raise RulesUnusable("rules_missing_section: " + ", ".join(sorted(missing)))
    if not isinstance(data["rule"], list):
        raise RulesUnusable("rules_wrong_type: rule")
    for section in ("doc_only", "model_definition"):
        if not isinstance(data[section], dict):
            raise RulesUnusable(f"rules_wrong_type: {section}")
    seen: set[str] = set()
    path_rules = tuple(_path_rule(index, item, seen) for index, item in enumerate(data["rule"]))
    doc_only, model = data["doc_only"], data["model_definition"]
    return Rules(
        path_rules,
        _entries(doc_only.get("suffixes", []), "doc_only.suffixes", kind="suffix"),
        _entries(doc_only.get("prefixes", []), "doc_only.prefixes", kind="prefix"),
        frozenset(_entries(model.get("files", []), "model_definition.files", kind="path")),
        frozenset(_entries(model.get("fields", []), "model_definition.fields", kind=None)),
    )


def load_rules(path: str | os.PathLike[str]) -> Rules:
    """Read and validate a TOML rule file; raises :class:`RulesUnusable`."""

    # Each refusal below names the file. The path is text the caller chose, and one
    # command-line argument can hold a line break, so it is printed through
    # _refusal_text, as a key is. A Path is converted first: anything that is not
    # a str would be quoted.
    shown = _refusal_text(str(path))
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        # A file that is not UTF-8 text raises UnicodeDecodeError, and a NUL in the
        # path raises a plain ValueError from open(). Both are ValueError, not OSError.
        raise RulesUnusable(f"rules_unreadable: {shown}: {type(exc).__name__}") from exc
    try:
        data = tomllib.loads(text)
    except ValueError as exc:
        # TOMLDecodeError is a ValueError. So is what int() raises for an integer
        # literal over the interpreter's digit limit, which tomllib lets through.
        raise RulesUnusable(f"rules_not_toml: {shown}: {exc}") from exc
    except RecursionError as exc:
        # Nesting deeper than the parser can follow is not a usable rule file.
        raise RulesUnusable(f"rules_not_toml: {shown}: nesting too deep") from exc
    return validate_rules(data)


def _refuse(reason: RulesUnusable | PathQuoted) -> int:
    """Print the stable refusal line for a rule set or a path; return 2."""

    print(f"merge_guard_refused: {reason}", file=sys.stderr)
    return 2


#: The example layout shipped beside this file: a synthetic monorepo, to read and
#: to pass explicitly, as ``load_rules(REFERENCE_RULES_PATH)``. It is not a default
#: and nothing here reads it. The path is computed, not opened, so importing the
#: module needs no such file.
REFERENCE_RULES_PATH = Path(__file__).resolve().with_name("reference-rules.toml")

# One line, no control character: the command line prints it as a refusal.
_RULES_REQUIRED = (
    "rules_required: a rule set is required; pass --rules FILE, or "
    "rules=load_rules(path) in process; the example layout is REFERENCE_RULES_PATH"
)


def _require(rules: Rules | None) -> Rules:
    """*rules*, or :class:`RulesRequired`: the classifier has no rule set of its own."""

    if rules is None:
        raise RulesRequired(_RULES_REQUIRED)
    return rules


def _unquoted(paths: Iterable[str]) -> list[str]:
    """*paths* as a list, or :class:`PathQuoted` naming the first quoted one in order."""

    listed = list(paths)
    quoted = sorted(path for path in listed if path.startswith('"'))
    if quoted:
        raise PathQuoted(f"path_quoted: {_refusal_text(quoted[0])}")
    return listed


_CLASS_STRENGTH = {"C3": 0, "C2": 1, "C1": 2}


@dataclass(frozen=True)
class ClassificationResult:
    """The class computed from a change and the ids of the rules that matched."""

    gate_class: str
    matched_rule_ids: tuple[str, ...]


def stronger(a: str, b: str) -> str:
    """The stronger of two classes, C1 > C2 > C3."""

    return a if _CLASS_STRENGTH[a] >= _CLASS_STRENGTH[b] else b


def effective_class(gate_class: str, proposed_change_class: str | None) -> str:
    """The computed class, raised to the proposed one if that is stronger."""

    if proposed_change_class is None:
        return gate_class
    return stronger(gate_class, proposed_change_class)


def _matched_path_rules(changed_paths: Iterable[str], rules: Rules) -> set[str]:
    return {
        rule.rule_id
        for path in changed_paths
        for rule in rules.path_rules
        if rule.matches(path)
    }


def c1_path_rules_by_path(
    changed_paths: Iterable[str], *, rules: Rules | None = None
) -> list[tuple[str, str]]:
    """``(rule_id, path)`` for every path rule that each path matches.

    Raises :class:`RulesRequired` without *rules* and :class:`PathQuoted` for a
    quoted path.
    """

    rules = _require(rules)
    return [
        (rule, path)
        for path in _unquoted(changed_paths)
        for rule in sorted(_matched_path_rules([path], rules))
    ]


def main(stdin: Iterable[str], argv: Sequence[str] = ()) -> int:
    """Changed paths on stdin, one ``<rule_id>\\t<path>`` row per match on stdout.

    ``--rules FILE`` is required. Returns 0, or 2 with no rows for a refusal or a
    bad command line: empty output means "no path matched" only with status 0.
    """

    if not argv:
        return _refuse(RulesRequired(_RULES_REQUIRED))
    if len(argv) != 2 or argv[0] != "--rules":
        print("usage: assurance.py --rules FILE < changed-paths", file=sys.stderr)
        return 2
    try:
        rules = load_rules(argv[1])
    except RulesUnusable as exc:
        return _refuse(exc)
    # Only the line ending is cut: white space at either end is part of the name.
    paths = [line.removesuffix("\n").removesuffix("\r") for line in stdin if line.strip()]
    try:
        rows = c1_path_rules_by_path(paths, rules=rules)
    except PathQuoted as exc:
        return _refuse(exc)
    for rule, path in rows:
        print(f"{rule}\t{path}")
    return 0


def _diff_shape_is_contradictory(
    raw_diff_lines: Iterable[str], numstat_lines: Iterable[str] = ()
) -> bool:
    """Whether the diff holds a symlink, a submodule, a binary file or an unreadable record.

    The arguments are the lines of ``git diff --raw`` and ``git diff --numstat``.
    Only the numstat line (``-`` for a count) shows that a file is binary.
    """

    for line in raw_diff_lines:
        if not line:
            continue
        if not line.startswith(":"):
            return True  # unparseable -- conservative: treat as contradictory
        header, tab, path = line[1:].partition("\t")
        fields = header.split(" ")
        if not tab or not path or len(fields) != 5:
            return True  # unparseable -- a raw record is five fields, a tab, a path
        old_mode, new_mode = fields[0], fields[1]
        if old_mode == "120000" or new_mode == "120000":
            return True  # symlink
        if old_mode == "160000" or new_mode == "160000":
            return True  # submodule (gitlink)

    for line in numstat_lines:
        if not line:
            continue
        fields = line.split("\t", 2)
        if len(fields) < 3 or not fields[2]:
            return True  # unparseable -- conservative: treat as contradictory
        added, deleted, _path = fields
        if added == "-" or deleted == "-":
            return True  # binary file
        if not all(re.fullmatch(r"[0-9]+", count) for count in (added, deleted)):
            return True  # unparseable -- a count is "-" or ASCII digits

    return False


def _c3_model_definition_only(
    changed_paths: AbstractSet[str],
    field_diffs: dict[str, AbstractSet[str]] | None,
    rules: Rules,
) -> bool:
    """Whether only approved fields of approved model-definition files changed.

    Any other file, a generated consumer included, fails the first check. Whether
    tests pass is not checked here: the classifier never runs the changed code.
    """

    if not changed_paths or not changed_paths <= rules.model_files:
        return False  # condition 1
    if field_diffs is None:
        return False  # cannot prove conditions 2-3 without diff content
    for path in changed_paths:
        fields = field_diffs.get(path)
        if fields is None or not fields <= rules.model_fields:
            return False  # conditions 2-3
    return True


def classify_change(
    changed_paths: AbstractSet[str] | None,
    raw_diff_lines: Iterable[str],
    numstat_lines: Iterable[str] = (),
    field_diffs: dict[str, AbstractSet[str]] | None = None,
    *,
    rules: Rules | None = None,
) -> ClassificationResult:
    """Classify one change into C1, C3 or the C2 default.

    *changed_paths* is ``None`` when the caller could not compute it, which is C1.
    *field_diffs* maps each path to the top-level fields that changed in it.

    Raises :class:`RulesRequired` without *rules*, even when the paths are ``None``,
    and :class:`PathQuoted` for a quoted path.
    """

    rules = _require(rules)
    if changed_paths is None:
        return ClassificationResult("C1", (_C1_UNKNOWN_CONTRADICTORY,))
    changed_paths = frozenset(_unquoted(changed_paths))

    matched = _matched_path_rules(changed_paths, rules)
    if _diff_shape_is_contradictory(raw_diff_lines, numstat_lines):
        matched.add(_C1_UNKNOWN_CONTRADICTORY)
    if matched:
        return ClassificationResult("C1", tuple(sorted(matched)))

    if _c3_model_definition_only(changed_paths, field_diffs, rules):
        return ClassificationResult("C3", (C3_MODEL_DEFINITION_ONLY,))

    return ClassificationResult("C2", (DEFAULT_C2,))


def assurance_route_for(
    change_class: str, changed_paths: AbstractSet[str] | None, *, rules: Rules | None = None
) -> str:
    """``tests``, ``review`` or ``tests_and_review`` for one class.

    C1 is ``tests_and_review`` and C3 is ``tests``. C2 is ``review`` when every path
    is documentation and ``tests_and_review`` otherwise, also with no paths or
    ``None``. Raises for missing *rules* or a quoted path as :func:`classify_change`
    does, whatever the class.
    """

    rules = _require(rules)
    paths = _unquoted(changed_paths or ())
    if change_class == "C1":
        return "tests_and_review"
    if change_class == "C3":
        return "tests"
    if paths and all(
        path.endswith(rules.doc_only_suffixes) or path.startswith(rules.doc_only_prefixes)
        for path in paths
    ):
        return "review"
    return "tests_and_review"


def required_check_profile_for(change_class: str, ci_applicability: str) -> str | None:
    """``checks/c1``, ``checks/c2`` or ``checks/c3``; ``None`` if not onboarded.

    The class alone decides. The assurance route does not lower the CI evidence.
    """

    if ci_applicability == "not_onboarded":
        return None
    return f"checks/{change_class.lower()}"


def independent_review_required_for(assurance_route: str) -> bool:
    """Whether the route includes ``review``."""

    return assurance_route in ("review", "tests_and_review")


if __name__ == "__main__":
    # A file name is bytes. Every locale reads and writes it as UTF-8, and a byte
    # that is not UTF-8 stays as it is, so the locale changes no row.
    for stream in (sys.stdin, sys.stdout):
        if stream is not None:  # The caller closed it.
            stream.reconfigure(encoding="utf-8", errors="surrogateescape")
    raise SystemExit(main(sys.stdin, sys.argv[1:]))
