"""The classifier's policy is data: the rule file format, its validator, and what a
supplied file does.

``tests/test_classifier.py`` pins how the reference set classifies.
This file pins the seam around it: every way a rule file is refused, that a
call without a rule set is refused, that a supplied file replaces another rule
set instead of extending it, that an unusable file never falls back to a weaker
answer, that importing the module needs no file, and that the documentation and
the worked example match the code. Every layout in here is synthetic.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import re
import shutil
import subprocess
import sys
import tomllib
import unicodedata
from pathlib import Path

import pytest

from scripts import assurance

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "assurance.py"
EXAMPLE = ROOT / "examples" / "classifier-rules.toml"
DOCUMENT = ROOT / "docs" / "classifier-rules.md"
ENGINE_IDS = ("C1-UNKNOWN-CONTRADICTORY", "C3-MODEL-DEFINITION-ONLY", "DEFAULT-C2")

#: How many digits of an integer literal the interpreter converts by default. A longer
#: one is a plain ``ValueError`` out of ``tomllib``, not its own ``TOMLDecodeError``.
INTEGER_DIGIT_LIMIT = sys.int_info.default_max_str_digits

#: A rule file that is nothing but one integer literal over that limit.
OVER_LONG_INTEGER = "x = " + "9" * (INTEGER_DIGIT_LIMIT + 1) + "\n"


@pytest.fixture(autouse=True)
def _default_integer_digit_limit():
    """Run each test under the default limit, so ``OVER_LONG_INTEGER`` is over it in
    process too. ``PYTHONINTMAXSTRDIGITS`` can lift it; a ``-I`` subprocess ignores that."""
    before = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(INTEGER_DIGIT_LIMIT)
    yield
    sys.set_int_max_str_digits(before)


def _valid() -> dict:
    return {
        "rule": [{"id": "ONE", "class": "C1", "exact": ["a.txt"]}],
        "doc_only": {},
        "model_definition": {},
    }


def _with_rule(**fields) -> dict:
    data = _valid()
    data["rule"] = [{"id": "ONE", "class": "C1", "exact": ["a.txt"], **fields}]
    return data


def _without(key: str) -> dict:
    data = _valid()
    del data[key]
    return data


def _with(**sections) -> dict:
    return {**_valid(), **sections}


def _two_rules(first: str, second: str) -> dict:
    return _with(rule=[
        {"id": first, "class": "C1", "exact": ["a.txt"]},
        {"id": second, "class": "C1", "exact": ["b.txt"]},
    ])


def _with_id(rule_id: str) -> dict:
    return _with(rule=[{"id": rule_id, "class": "C1", "exact": ["a.txt"]}])


#: Characters an id may not hold, as a (label, character) pair: each would end the
#: row, or the line, that the id is printed on. A refusal does not print one raw in a
#: key or in the path of the file either.
CONTROL_CHARACTERS = [
    ("a tab", "\t"),
    ("a newline", "\n"),
    ("a carriage return", "\r"),
    ("a vertical tab", "\x0b"),
    ("a form feed", "\x0c"),
    ("a file separator", "\x1c"),
    ("a NUL", "\0"),
    ("a bell", "\a"),
    ("an escape", "\x1b"),
    ("a DEL", "\x7f"),
    ("a C1 next line", "\x85"),
    ("a line separator", "\u2028"),
    ("a paragraph separator", "\u2029"),
]

#: The line breaks among them, for the tests that run a process for each one.
LINE_BREAKS = [case for case in CONTROL_CHARACTERS if case[1] in "\n\r\u2028\u2029"]


class _Unprintable:
    """A key that an in-process caller can pass and that cannot be turned into text."""

    def __hash__(self) -> int:
        return 0

    def __str__(self) -> str:
        raise RuntimeError("no text")


#: A table holding one entry, by the dotted name a refusal gives its list.
ENTRY_LISTS = {
    "rule[0].exact": lambda entry: _with_rule(exact=[entry]),
    "rule[0].prefixes": lambda entry: _with_rule(prefixes=[entry]),
    "rule[0].exempt_prefixes": lambda entry: _with_rule(exempt_prefixes=[entry]),
    "rule[0].exempt_suffixes": lambda entry: _with_rule(exempt_suffixes=[entry]),
    "doc_only.suffixes": lambda entry: _with(doc_only={"suffixes": [entry]}),
    "doc_only.prefixes": lambda entry: _with(doc_only={"prefixes": [entry]}),
    "model_definition.files": lambda entry: _with(model_definition={"files": [entry]}),
}

#: Entries no repository-relative path can match, by the kind of list: a whole path, the
#: start of a path and the end of a path.
_NEVER = {
    "path": ("a//b", "a/", ".", "..", "a/.", "a/..", "a/./b", "a/../b", "../a"),
    "prefix": ("a//", "a//b", "a/./", "a/../b", "../"),
    "suffix": ("a//b", "//a", "a/", "/", "/.", "a/..", "a/./b"),
}

#: Entries that look close to the ones above and do match some path.
_MATCHING = {
    "path": (".a", "..a", "a/.b", "a./b", "a..b"),
    "prefix": ("a/", ".", "..", "a/.", "a/..", ".a/"),
    "suffix": (".", "..", "./a", "../a", "/a", ".a"),
}

_KINDS = {
    "rule[0].exact": "path",
    "rule[0].prefixes": "prefix",
    "rule[0].exempt_prefixes": "prefix",
    "rule[0].exempt_suffixes": "suffix",
    "doc_only.suffixes": "suffix",
    "doc_only.prefixes": "prefix",
    "model_definition.files": "path",
}

NEVER_MATCHING = [
    (where, ENTRY_LISTS[where], entry) for where, kind in _KINDS.items() for entry in _NEVER[kind]
]


#: (label, data, stable reason, a fragment the detail must contain)
REFUSALS = [
    ("top level is not a table", lambda: ["rule"], "rules_wrong_type", "(top level)"),
    ("unknown section", lambda: _with(extras={}), "rules_unknown_field", "extras"),
    ("unknown rule field", lambda: _with_rule(colour="red"), "rules_unknown_field", "rule[0].colour"),
    ("singular selector name", lambda: _with_rule(prefix=["a/"]), "rules_unknown_field", "rule[0].prefix"),
    ("unknown doc_only field", lambda: _with(doc_only={"suffix": [".md"]}),
     "rules_unknown_field", "doc_only.suffix"),
    ("unknown model_definition field", lambda: _with(model_definition={"file": []}),
     "rules_unknown_field", "model_definition.file"),
    ("every unknown field is listed", lambda: _with(zeta=1, alpha=2),
     "rules_unknown_field", "alpha, zeta"),
    # A key that is not plain text is listed as ascii(str(key)), so a refusal stays one line.
    ("a key with a line break is listed escaped", lambda: _with(**{"a\nb": 1}),
     "rules_unknown_field", r"'a\nb'"),
    ("a doc_only key with a tab is listed escaped", lambda: _with(doc_only={"a\tb": []}),
     "rules_unknown_field", r"doc_only.'a\tb'"),
    ("a model_definition key with a carriage return is listed escaped",
     lambda: _with(model_definition={"a\rb": []}), "rules_unknown_field", r"model_definition.'a\rb'"),
    ("a rule key with a line separator is listed escaped",
     lambda: _with_rule(**{"a\u2028b": 1}), "rules_unknown_field", r"rule[0].'a\u2028b'"),
    ("a plain key that is not ASCII is listed as written", lambda: _with(règle=1),
     "rules_unknown_field", "règle"),
    ("a key that is not a string", lambda: {**_valid(), 7: 1},
     "rules_unknown_field", "'7'"),
    ("a key that is not a string beside a string one", lambda: {**_valid(), 7: 1, "zeta": 2},
     "rules_unknown_field", "'7', zeta"),
    ("a doc_only key that is not a string", lambda: _with(doc_only={7: []}),
     "rules_unknown_field", "doc_only.'7'"),
    ("a rule key that is not a string",
     lambda: _with(rule=[{"id": "ONE", "class": "C1", "exact": ["a.txt"], 7: 1}]),
     "rules_unknown_field", "rule[0].'7'"),
    ("rule section absent", lambda: _without("rule"), "rules_missing_section", "rule"),
    ("doc_only section absent", lambda: _without("doc_only"), "rules_missing_section", "doc_only"),
    ("model_definition section absent", lambda: _without("model_definition"),
     "rules_missing_section", "model_definition"),
    ("several sections absent", lambda: {"rule": _valid()["rule"]},
     "rules_missing_section", "doc_only, model_definition"),
    ("empty file", dict, "rules_missing_section", "doc_only, model_definition, rule"),
    ("rule list empty", lambda: _with(rule=[]), "rules_missing_section", "rule"),
    ("rule is a table, not an array of tables", lambda: _with(rule={"id": "ONE"}),
     "rules_wrong_type", "rule"),
    ("doc_only is not a table", lambda: _with(doc_only=[".md"]), "rules_wrong_type", "doc_only"),
    ("model_definition is not a table", lambda: _with(model_definition="none"),
     "rules_wrong_type", "model_definition"),
    ("a rule is not a table", lambda: _with(rule=["ONE"]), "rules_wrong_type", "rule[0]"),
    ("rule without an id", lambda: _with(rule=[{"class": "C1", "exact": ["a.txt"]}]),
     "rules_missing_field", "rule[0].id"),
    ("rule without a class", lambda: _with(rule=[{"id": "ONE", "exact": ["a.txt"]}]),
     "rules_missing_field", "rule[0].class"),
    ("rule that selects nothing", lambda: _with(rule=[{"id": "ONE", "class": "C1"}]),
     "rules_missing_field", "rule[0].exact or rule[0].prefixes"),
    ("rule whose selectors are empty lists",
     lambda: _with(rule=[{"id": "ONE", "class": "C1", "exact": [], "prefixes": []}]),
     "rules_missing_field", "rule[0].exact or rule[0].prefixes"),
    ("id is not a string", lambda: _with(rule=[{"id": 7, "class": "C1", "exact": ["a.txt"]}]),
     "rules_wrong_type", "rule[0].id"),
    ("id is empty", lambda: _with(rule=[{"id": "", "class": "C1", "exact": ["a.txt"]}]),
     "rules_rule_id_empty", "rule[0].id"),
    ("id is only whitespace", lambda: _with(rule=[{"id": "  ", "class": "C1", "exact": ["a.txt"]}]),
     "rules_rule_id_empty", "rule[0].id"),
    ("id is only a tab", lambda: _with(rule=[{"id": "\t", "class": "C1", "exact": ["a.txt"]}]),
     "rules_rule_id_invalid", "rule[0].id"),
    ("id is only newlines", lambda: _with(rule=[{"id": "\n\n", "class": "C1", "exact": ["a.txt"]}]),
     "rules_rule_id_invalid", "rule[0].id"),
    *[
        (f"id holds {label}", lambda char=char: _with_id(f"A{char}B"),
         "rules_rule_id_invalid", "rule[0].id")
        for label, char in CONTROL_CHARACTERS
    ],
    ("id has leading whitespace", lambda: _with_id(" ONE"), "rules_rule_id_invalid", "rule[0].id"),
    ("id has trailing whitespace", lambda: _with_id("ONE "), "rules_rule_id_invalid", "rule[0].id"),
    ("id is padded on both sides", lambda: _with_id(" ONE "), "rules_rule_id_invalid", "rule[0].id"),
    ("id is the engine id with padding", lambda: _two_rules("ONE", "DEFAULT-C2 "),
     "rules_rule_id_invalid", "rule[1].id"),
    ("id repeats an earlier id with padding", lambda: _two_rules("AUTH", "AUTH "),
     "rules_rule_id_invalid", "rule[1].id"),
    ("id ends with a zero-width space", lambda: _two_rules("AUTH", "AUTH\u200b"),
     "rules_rule_id_invalid", "rule[1].id"),
    ("id starts with a byte order mark", lambda: _with_id("\ufeffONE"),
     "rules_rule_id_invalid", "rule[0].id"),
    ("id is the engine id with a word joiner", lambda: _two_rules("ONE", "DEFAULT-C2\u2060"),
     "rules_rule_id_invalid", "rule[1].id"),
    ("a key whose text cannot be rendered", lambda: {**_with(), _Unprintable(): 1},
     "rules_unknown_field", "<_Unprintable>"),
    ("id repeats", lambda: _two_rules("ONE", "ONE"), "rules_rule_id_duplicate", "ONE"),
    *[
        (f"id reuses the engine id {engine_id}", lambda engine_id=engine_id: _two_rules("ONE", engine_id),
         "rules_rule_id_duplicate", engine_id)
        for engine_id in ENGINE_IDS
    ],
    *[
        (f"class {value!r}", lambda value=value: _with_rule(**{"class": value}),
         "rules_class_invalid", "rule[0].class")
        for value in ("C2", "C3", "C4", "c1", "", 1, ["C1"])
    ],
    ("exact is not a list", lambda: _with_rule(exact="a.txt"), "rules_wrong_type", "rule[0].exact"),
    ("prefixes is not a list", lambda: _with_rule(prefixes="a/"), "rules_wrong_type", "rule[0].prefixes"),
    ("an entry is not a string", lambda: _with_rule(exact=[3]), "rules_wrong_type", "rule[0].exact[0]"),
    ("an entry is empty", lambda: _with_rule(exact=["a.txt", ""]),
     "rules_entry_invalid", "rule[0].exact[1]"),
    ("an empty prefix would match every path", lambda: _with_rule(prefixes=[""]),
     "rules_entry_invalid", "rule[0].prefixes[0]"),
    ("an empty exempt prefix would exempt every path", lambda: _with_rule(exempt_prefixes=[""]),
     "rules_entry_invalid", "rule[0].exempt_prefixes[0]"),
    ("an entry is padded", lambda: _with_rule(exact=[" a.txt"]), "rules_entry_invalid", "rule[0].exact[0]"),
    ("a glob prefix", lambda: _with_rule(prefixes=["docs/**"]),
     "rules_entry_invalid", "rule[0].prefixes[0]"),
    ("a glob exact", lambda: _with_rule(exact=["src/*.py"]),
     "rules_entry_invalid", "rule[0].exact[0]"),
    ("a bracket class", lambda: _with_rule(exact=["src/[ab].py"]),
     "rules_entry_invalid", "rule[0].exact[0]"),
    ("an absolute path", lambda: _with_rule(exact=["/etc/a.txt"]),
     "rules_entry_invalid", "rule[0].exact[0]"),
    ("a ./ path", lambda: _with_rule(prefixes=["./src/"]),
     "rules_entry_invalid", "rule[0].prefixes[0]"),
    ("a backslash is not a separator", lambda: _with_rule(exact=["src\\a.py"]),
     "rules_entry_invalid", "rule[0].exact[0]"),
    *[
        (f"a {where} entry {entry!r} can never match", lambda build=build, entry=entry: build(entry),
         "rules_entry_invalid", f"{where}[0]")
        for where, build, entry in NEVER_MATCHING
    ],
    ("exempt_prefixes is not a list", lambda: _with_rule(exempt_prefixes="t/"),
     "rules_wrong_type", "rule[0].exempt_prefixes"),
    ("a glob exempt suffix", lambda: _with_rule(exempt_suffixes=["*.md"]),
     "rules_entry_invalid", "rule[0].exempt_suffixes[0]"),
    ("doc_only suffixes is not a list", lambda: _with(doc_only={"suffixes": ".md"}),
     "rules_wrong_type", "doc_only.suffixes"),
    ("a glob doc_only suffix", lambda: _with(doc_only={"suffixes": ["*.md"]}),
     "rules_entry_invalid", "doc_only.suffixes[0]"),
    ("a glob doc_only prefix", lambda: _with(doc_only={"prefixes": ["docs/**"]}),
     "rules_entry_invalid", "doc_only.prefixes[0]"),
    ("a model_definition file is a glob", lambda: _with(model_definition={"files": ["m/*.yaml"]}),
     "rules_entry_invalid", "model_definition.files[0]"),
    ("a model_definition field is not a string", lambda: _with(model_definition={"fields": [1]}),
     "rules_wrong_type", "model_definition.fields[0]"),
    ("a model_definition field is empty", lambda: _with(model_definition={"fields": [""]}),
     "rules_entry_invalid", "model_definition.fields[0]"),
]

#: Refusals that come from reading the file, not from validating its table.
FILE_REFUSALS = ("rules_unreadable", "rules_not_toml")

#: Refusals that come from a call that names no rule set at all, not from a file. The
#: tests under "A call without a rule set" are its failing cases.
CALL_REFUSALS = ("rules_required",)

#: Refusals of a changed path. The tests under "A quoted path" are its failing cases.
PATH_REFUSALS = ("path_quoted",)


def _refusal(data) -> str:
    with pytest.raises(assurance.RulesUnusable) as caught:
        assurance.validate_rules(data)
    return str(caught.value)


@pytest.mark.parametrize(
    ("label", "build", "reason", "fragment"), REFUSALS, ids=[case[0] for case in REFUSALS]
)
def test_an_unusable_table_is_refused_with_a_stable_reason(label, build, reason, fragment):
    message = _refusal(build())
    assert message.partition(":")[0] == reason, message
    assert fragment in message.partition(":")[2], message


def test_the_smallest_usable_table_is_accepted():
    rules = assurance.validate_rules(_valid())
    assert [rule.rule_id for rule in rules.path_rules] == ["ONE"]
    assert rules.doc_only_suffixes == () and rules.doc_only_prefixes == ()
    assert rules.model_files == frozenset() and rules.model_fields == frozenset()


@pytest.mark.parametrize("where", _KINDS)
def test_an_entry_some_path_can_match_is_accepted(where):
    """``./a`` and ``/a`` open a suffix only: elsewhere a leading ``./`` or ``/`` is refused."""
    for entry in _MATCHING[_KINDS[where]]:
        assurance.validate_rules(ENTRY_LISTS[where](entry))


def test_a_model_definition_field_is_a_name_not_a_path():
    for name in ("a//b", "a/", ".", ".."):
        assurance.validate_rules(_with(model_definition={"fields": [name]}))


def test_every_published_reason_has_a_failing_case_and_a_document_row():
    """Each ``rules_*`` and ``path_*`` code is permanent, so none ships untested or undocumented."""
    in_code = set(re.findall(r'"(rules_[a-z_]+|path_quoted)', SCRIPT.read_text(encoding="utf-8")))
    tested = {case[2] for case in REFUSALS} | set(FILE_REFUSALS) | set(CALL_REFUSALS)
    tested |= set(PATH_REFUSALS)
    assert in_code == tested
    document = DOCUMENT.read_text(encoding="utf-8")
    for reason in sorted(in_code):
        assert f"`{reason}`" in document, reason


def test_a_missing_or_unreadable_file_is_refused(tmp_path):
    with pytest.raises(assurance.RulesUnusable, match="rules_unreadable"):
        assurance.load_rules(tmp_path / "absent.toml")
    with pytest.raises(assurance.RulesUnusable, match="rules_unreadable"):
        assurance.load_rules(tmp_path)


def test_a_path_with_a_nul_is_refused_as_unreadable():
    """``open`` raises ``ValueError``, not ``OSError``, for a NUL in the path. A command
    line cannot carry one, so only a caller in process can. The refusal writes the path
    as ``ascii(path)``, as it does for any path that holds a control character."""
    path = "rules\0.toml"
    with pytest.raises(assurance.RulesUnusable) as caught:
        assurance.load_rules(path)
    assert str(caught.value) == f"rules_unreadable: {path!a}: ValueError"


@pytest.mark.parametrize(
    ("label", "char"), CONTROL_CHARACTERS, ids=[case[0] for case in CONTROL_CHARACTERS]
)
def test_a_path_with_a_control_character_is_written_escaped_in_the_refusal(label, char):
    """The refusal names the file, and its path is text the caller chose: a command-line
    argument can hold a line break. It is written as ``ascii(path)``, as a key is, so the
    refusal stays one line."""
    path = f"rules{char}.toml"
    with pytest.raises(assurance.RulesUnusable) as caught:
        assurance.load_rules(path)
    message = str(caught.value)
    assert message.startswith(f"rules_unreadable: {path!a}: "), message
    assert len(message.splitlines()) == 1, message


@pytest.mark.parametrize("path", ["règles.toml", "規則.toml", "my rules.toml", "it's.toml"])
def test_a_path_without_a_control_character_is_written_as_given_in_the_refusal(path):
    """Only a control character is escaped: a path that is not ASCII, or holds a space or a
    quote, names the file as the caller wrote it."""
    with pytest.raises(assurance.RulesUnusable) as caught:
        assurance.load_rules(path)
    assert str(caught.value) == f"rules_unreadable: {path}: FileNotFoundError"


def test_a_file_that_is_not_utf8_is_refused(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_bytes(b"\xff\xfe[[rule]]\n")
    with pytest.raises(assurance.RulesUnusable, match="rules_unreadable"):
        assurance.load_rules(path)


def test_a_file_that_is_not_toml_is_refused(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_text("[[rule]\nid = 'ONE'\n", encoding="utf-8")
    with pytest.raises(assurance.RulesUnusable, match="rules_not_toml"):
        assurance.load_rules(path)


def test_nesting_deeper_than_the_parser_can_follow_is_refused(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_text("x = " + "[" * 5000 + "]" * 5000 + "\n", encoding="utf-8")
    with pytest.raises(assurance.RulesUnusable, match="rules_not_toml: .*nesting too deep"):
        assurance.load_rules(path)


def test_the_cli_refuses_a_rule_file_nested_too_deep(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_text("x = " + "[" * 5000 + "]" * 5000 + "\n", encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--rules", str(path)],
        input="README.md\n",
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr == f"merge_guard_refused: rules_not_toml: {path}: nesting too deep\n"


def test_an_integer_over_the_digit_limit_is_refused_as_not_toml(tmp_path):
    """The parser lets the interpreter's plain ``ValueError`` out for it, and a rule file
    the parser cannot read is not TOML to this module either."""
    path = tmp_path / "rules.toml"
    path.write_text(OVER_LONG_INTEGER, encoding="utf-8")
    with pytest.raises(assurance.RulesUnusable) as caught:
        assurance.load_rules(path)
    # The wording after the path is CPython's, which differs between versions.
    assert str(caught.value).startswith(f"rules_not_toml: {path}: ")
    assert len(str(caught.value).splitlines()) == 1


def test_the_cli_refuses_a_rule_file_with_an_integer_over_the_digit_limit(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_text(OVER_LONG_INTEGER, encoding="utf-8")
    done = _run_script(tmp_path, "README.md\n", "--rules", str(path))
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr.startswith(f"merge_guard_refused: rules_not_toml: {path}: ")
    assert len(done.stderr.splitlines()) == 1, done.stderr
    assert "Traceback" not in done.stderr


def test_a_repeated_toml_key_is_refused_by_the_parser(tmp_path):
    path = tmp_path / "rules.toml"
    path.write_text(
        '[[rule]]\nid = "ONE"\nid = "TWO"\nclass = "C1"\nexact = ["a"]\n'
        "[doc_only]\n[model_definition]\n",
        encoding="utf-8",
    )
    with pytest.raises(assurance.RulesUnusable, match="rules_not_toml"):
        assurance.load_rules(path)


def test_a_file_loads_the_same_from_a_string_and_from_a_path():
    assert assurance.load_rules(str(EXAMPLE)) == assurance.load_rules(EXAMPLE)


#: Ids a rule file can write with a control character, as (label, the id as it is
#: spelled between the quotes of a TOML basic string). The format forbids a raw
#: control character there, a tab apart, so the others have to be escapes.
CONTROL_IDS_IN_TOML = [
    ("an escaped tab", r"A\tB"),
    ("a raw tab", "A\tB"),
    ("an escaped newline", r"A\nB"),
    ("an escaped carriage return", r"A\rB"),
    ("an escaped form feed", r"A\fB"),
    ("an escaped bell", r"A\u0007B"),
    ("an escaped escape", r"A\u001bB"),
    ("an escaped DEL", r"A\u007fB"),
    ("an escaped C1 next line", r"A\u0085B"),
    ("an escaped line separator", r"A B"),
    ("an escaped paragraph separator", r"A B"),
    ("a control character first", r"\tAB"),
    ("a control character last", r"AB\n"),
]


def _id_file(directory: Path, spelled: str) -> Path:
    """A rule file whose only rule has the id *spelled*, as TOML source between quotes."""
    path = directory / "rules.toml"
    path.write_text(
        f'[[rule]]\nid = "{spelled}"\nclass = "C1"\nexact = ["a.txt"]\n[doc_only]\n[model_definition]\n',
        encoding="utf-8",
    )
    return path


def _key_file(directory: Path, spelled: str) -> Path:
    """A rule file that opens with a top-level key it does not accept, *spelled* as TOML
    source between quotes, and is otherwise usable."""
    path = directory / "rules.toml"
    path.write_text(
        f'"{spelled}" = 1\n[[rule]]\nid = "ONE"\nclass = "C1"\nexact = ["a.txt"]\n'
        "[doc_only]\n[model_definition]\n",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    ("label", "spelled"), CONTROL_IDS_IN_TOML, ids=[case[0] for case in CONTROL_IDS_IN_TOML]
)
def test_a_rule_file_whose_id_holds_a_control_character_is_refused(tmp_path, label, spelled):
    with pytest.raises(assurance.RulesUnusable) as caught:
        assurance.load_rules(_id_file(tmp_path, spelled))
    # The detail names the field: the id itself is the text that must not be echoed.
    assert str(caught.value) == "rules_rule_id_invalid: rule[0].id"


def test_every_control_character_is_refused_in_an_id():
    """Enumerated from the Unicode tables, not listed by hand: all of category ``Cc``,
    and the two line separators that line-splitting readers also break on."""
    controls = [
        chr(code) for code in range(sys.maxunicode + 1) if unicodedata.category(chr(code)) == "Cc"
    ]
    assert len(controls) == 65, "U+0000-U+001F and U+007F-U+009F: the enumeration can find them"
    for char in [*controls, " ", " "]:
        for rule_id in (f"A{char}B", f"{char}AB", f"AB{char}"):
            assert _refusal(_with_id(rule_id)) == "rules_rule_id_invalid: rule[0].id", repr(rule_id)


@pytest.mark.parametrize(
    "rule_id",
    ["ONE", "C1-GATE-AUTHORITY", "two words", "two  spaces", "a\u3000b", "règle-ß", "規則"],
)
def test_an_id_without_a_control_character_or_padding_is_accepted(rule_id):
    rules = assurance.validate_rules(_with_id(rule_id))
    assert [rule.rule_id for rule in rules.path_rules] == [rule_id]


@pytest.mark.parametrize(
    "rule_id", [" ONE", "ONE ", " ONE ", "  ONE", "ONE\xa0", "\u3000ONE", "ONE\u2003"]
)
def test_an_id_with_leading_or_trailing_whitespace_is_refused(rule_id):
    """Padding does not show in a row, so ``AUTH`` and ``AUTH `` would read as one id.
    The detail names the field, not the id, as it does for a control character."""
    assert _refusal(_with_id(rule_id)) == "rules_rule_id_invalid: rule[0].id"


@pytest.mark.parametrize("rule_id", [" ", "   ", "\xa0", "\u3000 "])
def test_an_id_of_only_whitespace_is_empty_not_padded(rule_id):
    """Blankness is checked before padding, so a blank id keeps the reason it always had."""
    assert _refusal(_with_id(rule_id)) == "rules_rule_id_empty: rule[0].id"


# The reference set and the worked example.

def test_the_reference_file_is_usable_and_names_its_rule_ids():
    rules = assurance.load_rules(assurance.REFERENCE_RULES_PATH)
    assert sorted(rule.rule_id for rule in rules.path_rules) == [
        "C1-AUTOMATION-RUNTIME",
        "C1-CI-TRUST",
        "C1-DEPLOY-ACTIVATE",
        "C1-GATE-AUTHORITY",
        "C1-NETWORK-HYPERVISOR",
        "C1-REPOSITORY-AUTHORITY",
        "C1-SECRETS-PERMISSIONS",
    ]


def _layout(rules: assurance.Rules) -> set[str]:
    """Every path entry a rule set names, as the layout it encodes."""
    entries = set(rules.doc_only_prefixes) | rules.model_files
    for rule in rules.path_rules:
        entries |= rule.exact | set(rule.prefixes) | set(rule.exempt_prefixes)
    return entries


def test_the_worked_example_is_not_the_reference_layout():
    example = assurance.load_rules(EXAMPLE)
    reference = assurance.load_rules(assurance.REFERENCE_RULES_PATH)
    assert _layout(example).isdisjoint(_layout(reference))
    assert {rule.rule_id for rule in example.path_rules}.isdisjoint(
        {rule.rule_id for rule in reference.path_rules}
    )


def _required_message() -> str:
    """What a call without a rule set is refused with: the reason ``classify_change`` raises."""
    with pytest.raises(assurance.RulesRequired) as caught:
        assurance.classify_change(frozenset({"repos.yaml"}), [])
    return str(caught.value)


def test_a_copy_of_the_module_has_no_layout_of_its_own(tmp_path):
    """A copy of the module carries no rules: with no reference file beside it, and none
    passed, it refuses.

    Run as a script that is the stable refusal: exit 2, no rows, one line on stderr, the
    one the function raises for a call without a rule set.
    """
    copy = tmp_path / "assurance.py"
    shutil.copy(SCRIPT, copy)
    done = subprocess.run(
        [sys.executable, "-I", str(copy)], input="repos.yaml\n",
        capture_output=True, text=True, check=False,
    )
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr == f"merge_guard_refused: {_required_message()}\n"


#: A fresh interpreter's program for a copy of the module in the directory ``sys.argv[1]``:
#: import it, call it without rules, and report what happened and whether a reference file
#: sits beside it.
IMPORT_THEN_CALL_WITHOUT_RULES = """\
import json
import sys

sys.path.insert(0, sys.argv[1])
import assurance

try:
    assurance.classify_change(frozenset({"repos.yaml"}), [])
except assurance.RulesUnusable as exc:
    outcome = {"raised": type(exc).__name__, "message": str(exc)}
else:
    outcome = {"raised": None, "message": None}
outcome["reference_exists"] = assurance.REFERENCE_RULES_PATH.exists()
print(json.dumps(outcome))
"""


def test_a_copy_of_the_module_alone_imports_and_still_refuses_without_rules(tmp_path):
    """Importing the module reads no file. A fresh isolated interpreter imports a copy of
    ``assurance.py`` that is alone in its directory, with no ``reference-rules.toml``
    beside it, and the copy refuses a call without rules instead of classifying."""
    shutil.copy(SCRIPT, tmp_path / "assurance.py")
    assert [entry.name for entry in tmp_path.iterdir()] == ["assurance.py"]
    done = subprocess.run(
        [sys.executable, "-I", "-c", IMPORT_THEN_CALL_WITHOUT_RULES, str(tmp_path.resolve())],
        capture_output=True, text=True, check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {
        "raised": "RulesRequired",
        "message": _required_message(),
        "reference_exists": False,
    }


#: Ways the reference file beside a copy of the module can be unusable, as (label,
#: how to write it, the refusal reason as a regular expression in which ``{path}``
#: stands for the file). ``None`` leaves the file out and ``"directory"`` puts a
#: directory in its place.
BROKEN_REFERENCES = [
    ("missing", None, r"rules_unreadable: {path}: FileNotFoundError"),
    ("a directory", "directory", r"rules_unreadable: {path}: IsADirectoryError"),
    ("not UTF-8", b"\xff\xfe[[rule]]\n", r"rules_unreadable: {path}: UnicodeDecodeError"),
    ("not TOML", "[[rule]\nid = 'ONE'\n", r"rules_not_toml: {path}: [^\n]+"),
    ("an over-long integer", OVER_LONG_INTEGER, r"rules_not_toml: {path}: [^\n]+"),
    ("fails validation", "[doc_only]\n[model_definition]\n", r"rules_missing_section: rule"),
    ("an id with a control character",
     '[[rule]]\nid = "A\\tB"\nclass = "C1"\nexact = ["a.txt"]\n[doc_only]\n[model_definition]\n',
     r"rules_rule_id_invalid: rule\[0\]\.id"),
]


def _module_copy(tmp_path: Path, how) -> tuple[Path, Path]:
    """A copy of the module in its own directory, with the reference file made as *how* says."""
    copy = tmp_path / "assurance.py"
    shutil.copy(SCRIPT, copy)
    reference = copy.resolve().with_name("reference-rules.toml")
    if how == "directory":
        reference.mkdir()
    elif isinstance(how, bytes):
        reference.write_bytes(how)
    elif how is not None:
        reference.write_text(how, encoding="utf-8")
    return copy, reference


def _refusal_pattern(pattern: str, reference: Path) -> str:
    return pattern.replace("{path}", re.escape(str(reference)))


@pytest.mark.parametrize(
    ("label", "how", "pattern"), BROKEN_REFERENCES, ids=[case[0] for case in BROKEN_REFERENCES]
)
def test_a_broken_reference_file_is_the_stable_refusal_not_a_traceback(
    tmp_path, label, how, pattern
):
    """Passed with ``--rules``, a reference file that cannot be used is the stable
    refusal: exit 2, no rows, one refusal line, whatever is wrong with it."""
    copy, reference = _module_copy(tmp_path, how)
    done = subprocess.run(
        [sys.executable, "-I", str(copy), "--rules", str(reference)],
        input="repos.yaml\nsrc/auth/login.py\n",
        capture_output=True, text=True, check=False,
    )
    assert done.returncode == 2
    assert done.stdout == ""
    refusal = "merge_guard_refused: " + _refusal_pattern(pattern, reference) + "\n"
    assert re.fullmatch(refusal, done.stderr), done.stderr
    assert "Traceback" not in done.stderr


@pytest.mark.parametrize(
    "argv",
    [(), ("--rules", str(EXAMPLE)), ("--bogus",)],
    ids=["no arguments", "a usable --rules file", "a malformed command line"],
)
@pytest.mark.parametrize(
    ("label", "how", "pattern"), BROKEN_REFERENCES, ids=[case[0] for case in BROKEN_REFERENCES]
)
def test_a_broken_file_beside_the_module_is_never_read(tmp_path, label, how, pattern, argv):
    """The module reads no file of its own, so what sits beside it changes nothing, however
    broken: no arguments is the refusal for a missing rule set, a malformed command line is
    the usage line, and a usable ``--rules`` file classifies."""
    copy, _ = _module_copy(tmp_path, how)
    done = subprocess.run(
        [sys.executable, "-I", str(copy), *argv], input="repos.yaml\nsrc/auth/login.py\n",
        capture_output=True, text=True, check=False,
    )
    if argv == ():
        expected = (2, "", f"merge_guard_refused: {_required_message()}\n")
    elif argv == ("--bogus",):
        expected = (2, "", "usage: assurance.py --rules FILE < changed-paths\n")
    else:
        expected = (0, "AUTH\tsrc/auth/login.py\n", "")
    assert (done.returncode, done.stdout, done.stderr) == expected


@pytest.mark.parametrize(
    ("label", "how", "pattern"), BROKEN_REFERENCES, ids=[case[0] for case in BROKEN_REFERENCES]
)
def test_a_copy_with_a_broken_reference_file_imports_and_passing_it_fails_closed(
    tmp_path, monkeypatch, label, how, pattern
):
    """Nothing reads the file beside the copy, so the import succeeds. A caller that passes
    it anyway gets the refusal for what is wrong with it, with the same reason as ever:
    in process nothing falls back."""
    copy, reference = _module_copy(tmp_path, how)
    name = "assurance_copy"
    spec = importlib.util.spec_from_file_location(name, copy)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)  # dataclasses look a module up by name
    spec.loader.exec_module(module)
    assert module.REFERENCE_RULES_PATH == reference
    with pytest.raises(ValueError) as caught:
        module.load_rules(module.REFERENCE_RULES_PATH)
    # The copy defines its own RulesUnusable, so the class cannot be named from here.
    assert type(caught.value).__name__ == "RulesUnusable"
    assert re.fullmatch(_refusal_pattern(pattern, reference), str(caught.value)), str(caught.value)


def test_the_file_beside_the_module_is_not_the_policy_until_it_is_passed(tmp_path):
    """A usable reference file beside the module is not picked up: the same copy refuses
    without ``--rules``, and classifies another layout when the file is passed."""
    copy = tmp_path / "assurance.py"
    shutil.copy(SCRIPT, copy)
    beside = tmp_path / "reference-rules.toml"
    shutil.copy(EXAMPLE, beside)
    stdin = "repos.yaml\nsrc/auth/login.py\n"

    def run(*argv):
        return subprocess.run(
            [sys.executable, "-I", str(copy), *argv], input=stdin,
            capture_output=True, text=True, check=False,
        )

    refused = run()
    assert refused.returncode == 2
    assert refused.stdout == ""
    assert refused.stderr == f"merge_guard_refused: {_required_message()}\n"
    passed = run("--rules", str(beside))
    assert passed.returncode == 0, passed.stderr
    assert passed.stdout == "AUTH\tsrc/auth/login.py\n"


# A supplied file.

@pytest.fixture(scope="module")
def example() -> assurance.Rules:
    return assurance.load_rules(EXAMPLE)


@pytest.fixture(scope="module")
def reference() -> assurance.Rules:
    """The shipped example layout, passed explicitly: the classifier has no default."""
    return assurance.load_rules(assurance.REFERENCE_RULES_PATH)


def _classify(paths, rules, raw=()):
    return assurance.classify_change(frozenset(paths), list(raw), rules=rules)


def test_a_supplied_file_replaces_the_reference_set(example, reference):
    assert _classify({"repos.yaml"}, reference).gate_class == "C1"
    assert _classify({"repos.yaml"}, example) == assurance.ClassificationResult(
        "C2", ("DEFAULT-C2",)
    )
    assert _classify({"src/auth/login.py"}, reference).gate_class == "C2"
    assert _classify({"src/auth/login.py"}, example) == assurance.ClassificationResult(
        "C1", ("AUTH",)
    )


def test_every_matching_rule_is_reported_in_sorted_order(example):
    result = _classify({"src/auth/a.py", "Dockerfile", "db/migrations/1.sql"}, example)
    assert result == assurance.ClassificationResult("C1", ("AUTH", "MIGRATIONS", "RELEASE-PATH"))


def test_the_order_of_the_rules_never_changes_a_result():
    forward = assurance.validate_rules(_two_rules("A-RULE", "B-RULE"))
    backward = assurance.validate_rules(
        _with(rule=list(reversed(_two_rules("A-RULE", "B-RULE")["rule"])))
    )
    paths = {"a.txt", "b.txt"}
    assert _classify(paths, forward) == _classify(paths, backward)
    assert _classify(paths, forward).matched_rule_ids == ("A-RULE", "B-RULE")


def test_one_matching_path_is_enough_whatever_else_the_change_holds(example):
    result = _classify({"src/ui/button.py", "docs/intro.md", "Dockerfile"}, example)
    assert result == assurance.ClassificationResult("C1", ("RELEASE-PATH",))


def test_an_exemption_applies_per_path(example):
    assert _classify({"db/migrations/README.md"}, example).gate_class == "C2"
    mixed = _classify({"db/migrations/README.md", "db/migrations/1.sql"}, example)
    assert mixed == assurance.ClassificationResult("C1", ("MIGRATIONS",))


def test_an_exemption_suppresses_only_its_own_rule_on_a_shared_path():
    rules = assurance.validate_rules(
        _with(
            rule=[
                {"id": "WIDE", "class": "C1", "prefixes": ["svc/"], "exempt_suffixes": [".yml"]},
                {"id": "YAML", "class": "C1", "prefixes": ["svc/"]},
            ]
        )
    )
    assert _classify({"svc/deploy.yml"}, rules) == assurance.ClassificationResult("C1", ("YAML",))
    assert _classify({"svc/app.py"}, rules) == assurance.ClassificationResult("C1", ("WIDE", "YAML"))


def test_exact_entries_match_whole_paths_and_prefixes_match_literally(example):
    for path in ("Dockerfile.bak", "x/Dockerfile", "ci/release.shx", "src/authors/a.py", "src/auth"):
        assert _classify({path}, example).gate_class == "C2", path
    for path in ("Dockerfile", "ci/release.sh", "src/auth/a.py", ".ci/deep/er/a.yml"):
        assert _classify({path}, example).gate_class == "C1", path


def test_a_rule_file_can_escalate_changes_to_itself(example):
    assert _classify({"ci/classifier-rules.toml"}, example).matched_rule_ids == ("RELEASE-PATH",)


def test_the_engine_ids_do_not_depend_on_the_file(example):
    assert assurance.classify_change(None, [], rules=example) == assurance.ClassificationResult(
        "C1", ("C1-UNKNOWN-CONTRADICTORY",)
    )
    symlink = [":000000 120000 000000 abc1234 A\tsrc/link"]
    result = _classify({"src/auth/a.py", "src/link"}, example, raw=symlink)
    assert result.matched_rule_ids == ("AUTH", "C1-UNKNOWN-CONTRADICTORY")


def test_rows_follow_the_supplied_rules(example):
    rows = assurance.c1_path_rules_by_path(
        ["src/auth/a.py", "docs/x.md", "Dockerfile", ".ci/b.yml"], rules=example
    )
    assert rows == [
        ("AUTH", "src/auth/a.py"),
        ("RELEASE-PATH", "Dockerfile"),
        ("RELEASE-PATH", ".ci/b.yml"),
    ]


def test_the_documentation_lists_come_from_the_supplied_file(example, reference):
    def route(*paths, rules):
        return assurance.assurance_route_for("C2", frozenset(paths), rules=rules)

    assert route("notes.rst", rules=reference) == "tests_and_review"
    assert route("notes.rst", rules=example) == "review"
    assert route("docs/a.py", rules=example) == "review"
    assert route("docs/a.py", "src/app.py", rules=example) == "tests_and_review"
    assert route("docs/a.py", rules=reference) == "tests_and_review"
    assert assurance.assurance_route_for("C1", frozenset({"docs/a.py"}), rules=example) == (
        "tests_and_review"
    )
    assert assurance.assurance_route_for("C3", frozenset({"docs/a.py"}), rules=example) == "tests"


def test_a_supplied_model_definition_allowlist_enables_c3_for_that_set_only(reference):
    data = _with(model_definition={"files": ["m/model.yaml"], "fields": ["model", "provider"]})
    rules = assurance.validate_rules(data)
    paths = frozenset({"m/model.yaml"})

    def classify(fields, *, rules):
        return assurance.classify_change(paths, [], field_diffs={"m/model.yaml": fields}, rules=rules)

    assert classify(frozenset({"model"}), rules=rules) == assurance.ClassificationResult(
        "C3", ("C3-MODEL-DEFINITION-ONLY",)
    )
    assert classify(frozenset({"model", "tools"}), rules=rules).gate_class == "C2"
    assert classify(frozenset({"model"}), rules=reference).gate_class == "C2"
    assert assurance.classify_change(paths, [], rules=rules).gate_class == "C2"
    escalated = assurance.validate_rules(_with(
        rule=[{"id": "ONE", "class": "C1", "exact": ["m/model.yaml"]}],
        model_definition=data["model_definition"],
    ))
    assert classify(frozenset({"model"}), rules=escalated).gate_class == "C1"


# The entry point.

def _main(capsys, lines, argv):
    status = assurance.main(lines, argv)
    captured = capsys.readouterr()
    return status, captured.out.splitlines(), captured.err.splitlines()


def test_the_entry_point_reads_a_supplied_file(capsys):
    status, rows, errors = _main(
        capsys, ["src/auth/login.py\n", "repos.yaml\n", "Dockerfile\n"], ["--rules", str(EXAMPLE)]
    )
    assert (status, errors) == (0, [])
    assert rows == ["AUTH\tsrc/auth/login.py", "RELEASE-PATH\tDockerfile"]


def test_the_entry_point_refuses_an_unusable_file_and_prints_no_rows(capsys, tmp_path):
    bad = tmp_path / "rules.toml"
    bad.write_text(
        '[[rule]]\nid = "ONE"\nclass = "C2"\nexact = ["repos.yaml"]\n[doc_only]\n[model_definition]\n',
        encoding="utf-8",
    )
    status, rows, errors = _main(capsys, ["repos.yaml\n"], ["--rules", str(bad)])
    assert status == 2
    assert rows == []
    assert errors == ["merge_guard_refused: rules_class_invalid: rule[0].class"]


def test_the_entry_point_refuses_a_missing_file(capsys, tmp_path):
    missing = tmp_path / "absent.toml"
    status, rows, errors = _main(capsys, ["repos.yaml\n"], ["--rules", str(missing)])
    assert (status, rows) == (2, [])
    assert len(errors) == 1 and errors[0].startswith("merge_guard_refused: rules_unreadable: ")


def test_the_entry_point_refuses_a_path_with_a_nul(capsys):
    path = "rules\0.toml"
    status, rows, errors = _main(capsys, ["a.txt\n"], ["--rules", path])
    assert (status, rows) == (2, [])
    assert errors == [f"merge_guard_refused: rules_unreadable: {path!a}: ValueError"]


def test_empty_input_checks_a_file_without_classifying_anything(capsys, tmp_path):
    """The documented way to validate a file: run it with no changed paths."""
    assert _main(capsys, [], ["--rules", str(EXAMPLE)]) == (0, [], [])
    bad = tmp_path / "rules.toml"
    bad.write_text("[doc_only]\n[model_definition]\n", encoding="utf-8")
    status, rows, errors = _main(capsys, [], ["--rules", str(bad)])
    assert (status, rows) == (2, [])
    assert errors == ["merge_guard_refused: rules_missing_section: rule"]


@pytest.mark.parametrize(
    "argv", [["--rules"], ["--rules", "a", "b"], ["--bogus"], ["rules.toml"], ["--rules=a.toml"]]
)
def test_the_entry_point_rejects_a_malformed_command_line(capsys, argv):
    status, rows, errors = _main(capsys, ["repos.yaml\n"], argv)
    assert (status, rows) == (2, [])
    assert errors == ["usage: assurance.py --rules FILE < changed-paths"]


def test_the_entry_point_reads_the_reference_set_when_it_is_passed(capsys):
    status, rows, errors = _main(
        capsys,
        ["repos.yaml\n", "src/auth/login.py\n"],
        ["--rules", str(assurance.REFERENCE_RULES_PATH)],
    )
    assert (status, errors) == (0, [])
    assert rows == ["C1-REPOSITORY-AUTHORITY\trepos.yaml"]


def _run_script(tmp_path, stdin, *argv):
    """The script as a CI entrypoint runs it: isolated, from another directory."""
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *argv], input=stdin, cwd=tmp_path,
        capture_output=True, text=True, check=False,
    )


def test_the_script_runs_the_reference_file_passed_from_another_directory(tmp_path):
    """The example's path is computed from the module, not from the working directory, so
    it names the same file wherever the script runs."""
    assert assurance.REFERENCE_RULES_PATH == SCRIPT.with_name("reference-rules.toml")
    done = _run_script(
        tmp_path, "repos.yaml\nREADME.md\n", "--rules", str(assurance.REFERENCE_RULES_PATH)
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == "C1-REPOSITORY-AUTHORITY\trepos.yaml\n"


def test_the_script_runs_a_supplied_file(tmp_path):
    done = _run_script(tmp_path, "repos.yaml\nDockerfile\n", "--rules", str(EXAMPLE))
    assert done.returncode == 0, done.stderr
    assert done.stdout == "RELEASE-PATH\tDockerfile\n"


#: Runs the script with the standard streams that a locale of the given encoding opens.
_IN_A_LOCALE = """
import runpy, sys
for stream in (sys.stdin, sys.stdout):
    stream.reconfigure(encoding=sys.argv[1], errors="strict")
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@pytest.mark.parametrize("encoding", ["utf-8", "latin-1", "ascii"])
def test_the_locale_changes_no_row_of_the_script(tmp_path, encoding):
    """A name that is not UTF-8 is classified, and a UTF-8 name matches a UTF-8 rule."""
    rules = tmp_path / "rules.toml"
    rules.write_text(
        '[[rule]]\nid = "CAFE"\nclass = "C1"\nprefixes = ["caf\u00e9/"]\n'
        '[doc_only]\n[model_definition]\n',
        encoding="utf-8",
    )
    paths = b"caf\xc3\xa9/menu.py\ncaf\xc3\xa9/caf\xe9.py\n"
    done = subprocess.run(
        [sys.executable, "-I", "-c", _IN_A_LOCALE, encoding, str(SCRIPT), "--rules", str(rules)],
        input=paths, cwd=tmp_path, capture_output=True, check=False,
    )
    rows = b"".join(b"CAFE\t" + path for path in paths.splitlines(keepends=True))
    assert (done.returncode, done.stdout, done.stderr) == (0, rows, b"")


def test_the_script_never_falls_back_when_the_supplied_file_is_unusable(tmp_path):
    done = _run_script(tmp_path, "repos.yaml\n", "--rules", str(tmp_path / "absent.toml"))
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr.startswith("merge_guard_refused: rules_unreadable: ")


@pytest.mark.parametrize(
    ("label", "spelled"), CONTROL_IDS_IN_TOML, ids=[case[0] for case in CONTROL_IDS_IN_TOML]
)
def test_the_script_refuses_an_id_that_would_inject_a_row(tmp_path, label, spelled):
    """An id is the first column of each row the script prints, so one holding a tab or a
    line break would print as extra columns, or as rows no rule produced. The file that
    defines it is refused instead: exit 2, no rows, the refusal line on stderr."""
    rules = _id_file(tmp_path, spelled)
    done = _run_script(tmp_path, "a.txt\n", "--rules", str(rules))
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr == "merge_guard_refused: rules_rule_id_invalid: rule[0].id\n"


@pytest.mark.parametrize(
    ("label", "spelled"), CONTROL_IDS_IN_TOML, ids=[case[0] for case in CONTROL_IDS_IN_TOML]
)
def test_the_script_refuses_an_unknown_key_with_a_control_character_as_one_line(
    tmp_path, label, spelled
):
    """A quoted key can hold what an id may not, and the refusal for an unknown field
    names the key. It is listed as ``ascii(key)``: one line, whatever the key holds."""
    rules = _key_file(tmp_path, spelled)
    key = next(iter(tomllib.loads(rules.read_text(encoding="utf-8"))))
    done = _run_script(tmp_path, "a.txt\n", "--rules", str(rules))
    assert done.returncode == 2
    assert done.stdout == ""
    assert len(done.stderr.splitlines()) == 1, done.stderr
    assert done.stderr == f"merge_guard_refused: rules_unknown_field: {key!a}\n"


def test_a_key_cannot_forge_a_refusal_line(tmp_path):
    # Three layers of escaping: this source, the TOML key, and the line that is printed.
    forged = r"x\nmerge_guard_refused: rules_class_invalid: rule[0].class"
    done = _run_script(tmp_path, "a.txt\n", "--rules", str(_key_file(tmp_path, forged)))
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr == (
        "merge_guard_refused: rules_unknown_field: "
        + r"'x\nmerge_guard_refused: rules_class_invalid: rule[0].class'"
        + "\n"
    )


def _parser_message(source: str) -> str:
    """What ``tomllib`` says about *source*, which is not TOML. The wording is CPython's."""
    try:
        tomllib.loads(source)
    except ValueError as exc:
        return str(exc)
    raise AssertionError(f"{source!r} is TOML")


#: Text that reads as a second refusal, for a path to carry after a line break.
FORGED_REFUSAL = "merge_guard_refused: rules_class_invalid: rule[0].class"

#: Rule files the command line can name whose refusal echoes the path, as (label, the
#: file's text or ``None`` for no file, the reason, what the refusal says after the path).
PATH_ECHOES = [
    ("a missing file", None, "rules_unreadable", "FileNotFoundError"),
    ("a file that is not TOML", "[[rule]\n", "rules_not_toml", _parser_message("[[rule]\n")),
    ("a file nested too deep", "x = " + "[" * 5000 + "]" * 5000 + "\n",
     "rules_not_toml", "nesting too deep"),
]


@pytest.mark.parametrize(
    ("label", "text", "reason", "tail"), PATH_ECHOES, ids=[case[0] for case in PATH_ECHOES]
)
@pytest.mark.parametrize(
    ("break_label", "char"), LINE_BREAKS, ids=[case[0] for case in LINE_BREAKS]
)
def test_a_path_cannot_forge_a_refusal_line(
    tmp_path, break_label, char, label, text, reason, tail
):
    """The refusal names the file, and one command-line argument can hold a line break.
    Printed raw, what follows the break would read as a second refusal, and a consumer
    that reads the last line would get a reason the file never earned. The path is written
    as ``ascii(path)``, as a key is: the refusal stays one line."""
    path = tmp_path / f"x{char}{FORGED_REFUSAL}"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    done = _run_script(tmp_path, "a.txt\n", "--rules", str(path))
    assert done.returncode == 2
    assert done.stdout == ""
    assert len(done.stderr.splitlines()) == 1, done.stderr
    assert done.stderr == f"merge_guard_refused: {reason}: {str(path)!a}: {tail}\n"


# A call without a rule set.

#: Every public function that takes ``rules=``, as (label, a call that forwards the keyword
#: arguments it is given). There is one entry for each input shape that a careless early
#: return could answer without a rule set: a change whose paths could not be computed, and
#: each class of route, since the route of a C1 or C3 change reads no rule list.
ENTRY_POINTS = [
    ("classify_change", lambda **rules: assurance.classify_change(
        frozenset({"repos.yaml"}), [], **rules)),
    ("classify_change, paths not computed", lambda **rules: assurance.classify_change(
        None, [], **rules)),
    ("c1_path_rules_by_path", lambda **rules: assurance.c1_path_rules_by_path(
        ["repos.yaml"], **rules)),
    ("assurance_route_for C1", lambda **rules: assurance.assurance_route_for(
        "C1", frozenset({"repos.yaml"}), **rules)),
    ("assurance_route_for C2", lambda **rules: assurance.assurance_route_for(
        "C2", frozenset({"notes.md"}), **rules)),
    ("assurance_route_for C3", lambda **rules: assurance.assurance_route_for(
        "C3", frozenset({"notes.md"}), **rules)),
    ("assurance_route_for, paths not computed", lambda **rules: assurance.assurance_route_for(
        "C2", None, **rules)),
]


def test_classify_change_without_rules_raises_rules_required():
    """The classifier has no rule set of its own: a call that names none is refused, never
    classified against a default. The refusal is a ``RulesUnusable``, so a caller that
    refuses an unusable file refuses this too, and its message says how to pass a rule set."""
    with pytest.raises(assurance.RulesRequired) as caught:
        assurance.classify_change(frozenset({"repos.yaml"}), [])
    assert isinstance(caught.value, assurance.RulesUnusable)
    message = str(caught.value)
    assert message.partition(":")[0] == "rules_required", message
    for fragment in (
        "a rule set is required", "--rules FILE", "rules=load_rules(path)", "REFERENCE_RULES_PATH"
    ):
        assert fragment in message, message
    assert len(message.splitlines()) == 1, message


@pytest.mark.parametrize(("label", "call"), ENTRY_POINTS, ids=[case[0] for case in ENTRY_POINTS])
@pytest.mark.parametrize("keywords", [{}, {"rules": None}], ids=["rules omitted", "rules=None"])
def test_every_entry_point_refuses_a_call_without_rules(label, call, keywords, reference):
    with pytest.raises(assurance.RulesRequired) as caught:
        call(**keywords)
    assert str(caught.value) == _required_message()
    # The refusal is about the rule set alone: the same call answers when one is passed.
    call(rules=reference)


def test_every_public_function_that_takes_rules_is_refused_above():
    """A function added with ``rules=None`` and a quiet fallback would be the implicit
    default again, so a public function that takes ``rules`` has to be named here and in
    ``ENTRY_POINTS``. ``rules`` stays passable by keyword, and omitting it is ``None``."""
    taking_rules = {
        name
        for name, member in vars(assurance).items()
        if not name.startswith("_")
        and inspect.isfunction(member)
        and member.__module__ == assurance.__name__
        and "rules" in inspect.signature(member).parameters
    }
    assert taking_rules == {"classify_change", "c1_path_rules_by_path", "assurance_route_for"}
    for name in sorted(taking_rules):
        parameter = inspect.signature(getattr(assurance, name)).parameters["rules"]
        assert parameter.default is None, name
        assert parameter.kind in (
            inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD
        ), name


def test_the_entry_point_without_rules_refuses_and_prints_no_rows(capsys):
    status, rows, errors = _main(capsys, ["repos.yaml\n", "src/auth/login.py\n"], [])
    assert (status, rows) == (2, [])
    assert errors == [f"merge_guard_refused: {_required_message()}"]


def test_the_script_without_rules_refuses_and_prints_no_rows(tmp_path):
    done = _run_script(tmp_path, "repos.yaml\nREADME.md\n")
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr == f"merge_guard_refused: {_required_message()}\n"
    assert "Traceback" not in done.stderr


# A quoted path.

#: How Git prints ``café.py`` by default, and a name with a tab under any setting.
QUOTED_PATHS = [r'"src/auth/caf\303\251.py"', r'"src/auth/a\tb.py"']


@pytest.mark.parametrize("quoted", QUOTED_PATHS)
@pytest.mark.parametrize("call", [
    lambda paths, rules: assurance.classify_change(frozenset(paths), [], rules=rules),
    lambda paths, rules: assurance.c1_path_rules_by_path(iter(paths), rules=rules),
    lambda paths, rules: assurance.assurance_route_for("C1", frozenset(paths), rules=rules),
    lambda paths, rules: assurance.assurance_route_for("C2", frozenset(paths), rules=rules),
    lambda paths, rules: assurance.assurance_route_for("C3", frozenset(paths), rules=rules),
], ids=["classify_change", "c1_path_rules_by_path", "route C1", "route C2", "route C3"])
def test_every_entry_point_refuses_a_quoted_path(call, quoted, reference):
    """A quoted path starts with ``"``, so no rule would select it. The other paths of
    the change do not make it answer."""
    with pytest.raises(assurance.PathQuoted) as caught:
        call(["repos.yaml", quoted], reference)
    assert str(caught.value) == f"path_quoted: {quoted}"


def test_a_quoted_path_with_a_line_break_is_written_escaped(reference):
    """Only an in-process caller can pass one: the script reads one path per line."""
    with pytest.raises(assurance.PathQuoted) as caught:
        assurance.classify_change(frozenset({'"a\nb'}), [], rules=reference)
    assert str(caught.value) == "path_quoted: " + ascii('"a\nb')


def test_a_quote_inside_a_path_is_not_a_quoted_path(reference):
    result = assurance.classify_change(frozenset({'notes/a"b.md'}), [], rules=reference)
    assert result.gate_class == "C2"


@pytest.mark.parametrize("quoted", QUOTED_PATHS)
def test_the_script_refuses_a_quoted_path_and_prints_no_rows(tmp_path, quoted):
    done = _run_script(tmp_path, f"repos.yaml\n{quoted}\n", "--rules",
                       str(assurance.REFERENCE_RULES_PATH))
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr == f"merge_guard_refused: path_quoted: {quoted}\n"


# The documentation.

def test_the_document_names_every_section_and_field():
    document = DOCUMENT.read_text(encoding="utf-8")
    assert "[[rule]]" in document
    for section, fields in assurance.RULE_FILE_FIELDS.items():
        assert f"`{section}`" in document, section
        for field in fields:
            assert f"`{field}`" in document, f"{section}.{field}"


def test_the_document_embeds_the_example_file_verbatim():
    assert EXAMPLE.read_text(encoding="utf-8").strip() in DOCUMENT.read_text(encoding="utf-8")


#: Changed-path sets the document classifies with the worked example.
DOCUMENT_CASES = [
    ["src/auth/login.py"],
    ["db/migrations/0042_add_index.sql"],
    ["db/migrations/README.md"],
    ["Dockerfile"],
    ["ci/classifier-rules.toml"],
    ["src/ui/button.py"],
    ["docs/intro.md"],
    ["docs/intro.md", "src/ui/button.py"],
    ["src/auth/login.py", "Dockerfile"],
]


def _document_row(paths, rules) -> str:
    result = assurance.classify_change(frozenset(paths), [], rules=rules)
    route = assurance.assurance_route_for(result.gate_class, frozenset(paths), rules=rules)
    named = ", ".join(f"`{path}`" for path in paths)
    ids = ", ".join(f"`{rule_id}`" for rule_id in result.matched_rule_ids)
    return f"| {named} | {ids} | {result.gate_class} | `{route}` |"


@pytest.mark.parametrize("paths", DOCUMENT_CASES, ids=[", ".join(paths) for paths in DOCUMENT_CASES])
def test_the_document_table_is_what_the_classifier_reports(paths, example):
    assert _document_row(paths, example) in DOCUMENT.read_text(encoding="utf-8")


def test_a_closed_input_keeps_the_refusal_for_missing_rules():
    done = subprocess.run(["sh", "-c", 'exec "$0" -I "$1" <&-', sys.executable, str(SCRIPT)],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 2
    assert done.stderr.startswith("merge_guard_refused: rules_required")
