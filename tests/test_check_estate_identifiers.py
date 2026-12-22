"""The identifier checker reports what it loaded and refuses a missing rule file."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

CHECKER = Path(__file__).resolve().parents[1] / "scripts" / "check_estate_identifiers.py"


def check(cwd, text="clean\n", **env):
    base = {key: value for key, value in os.environ.items() if key != "ESTATE_IDENTIFIERS"}
    return subprocess.run([sys.executable, CHECKER, "--stdin"], cwd=cwd, input=text, text=True,
                          env=base | env, capture_output=True, check=False)


def test_a_named_rule_file_must_exist(tmp_path):
    for name in ("missing", ""):
        result = check(tmp_path, ESTATE_IDENTIFIERS=name)
        assert result.returncode == 2
        assert "no estate identifiers found" not in result.stdout
        assert "ESTATE_IDENTIFIERS" in result.stderr


def test_every_run_reports_the_number_of_private_rules(tmp_path):
    result = check(tmp_path)
    assert result.returncode == 0 and "0 private rule(s) loaded" in result.stdout
    (tmp_path / ".estate-identifiers").write_text("# comment\n\nsynthetic-one\nsynthetic-two\n")
    result = check(tmp_path)
    assert result.returncode == 0 and "2 private rule(s) loaded" in result.stdout
    result = check(tmp_path, "a synthetic-two b\n")
    assert result.returncode == 1 and "2 private rule(s) loaded" in result.stdout
    assert "stdin:1: private-rule-4" in result.stdout


@pytest.mark.parametrize("root", ["opt", "srv", "home", "Users"])
def test_a_path_matches_with_and_without_a_trailing_slash(tmp_path, root):
    path = f"/{root}/synthetic"
    for text in (path, path + "/", f"cd {path}\n", f'"{path}"'):
        result = check(tmp_path, text)
        assert result.returncode == 1 and "estate-absolute-path" in result.stdout, text
    for text in (f"/{root}\n", f"/{root}/\n", f"/{root}/<name>\n"):
        assert check(tmp_path, text).returncode == 0, text


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be", "latin-1"])
def test_text_that_is_not_utf8_is_checked(tmp_path, encoding):
    data = f"caf\u00e9\nsee CT{100 + 23}\n".encode(encoding)
    result = subprocess.run([sys.executable, CHECKER, "--stdin"], cwd=tmp_path, input=data,
                            capture_output=True, check=False)
    assert result.returncode == 1 and b"stdin:2: container-number" in result.stdout
    (tmp_path / "notes").write_bytes(data)
    result = subprocess.run([sys.executable, CHECKER], cwd=tmp_path, capture_output=True, check=False)
    assert result.returncode == 1 and b"notes:2: container-number" in result.stdout
