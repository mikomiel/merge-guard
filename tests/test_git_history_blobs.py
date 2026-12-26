from __future__ import annotations

import os
import shutil
import subprocess
import sys
from ipaddress import IPv4Address
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_history_scan_catches_content_added_and_removed_in_merges(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        completed = subprocess.run(
            [
                "git", "-c", "user.name=Synthetic Test",
                "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false",
                *args,
            ],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        )
        return completed.stdout

    git("init", "-b", "main")
    git("commit", "--allow-empty", "-m", "Base commit")
    git("checkout", "-b", "addition")
    git("commit", "--allow-empty", "-m", "Addition branch")
    git("checkout", "main")
    git("merge", "--no-ff", "--no-commit", "addition")
    identifier = str(IPv4Address(bytes((192, 168, 40, 7))))
    (tmp_path / "synthetic.txt").write_text(identifier, encoding="utf-8")
    git("add", "synthetic.txt")
    git("commit", "-m", "Merge the addition")

    git("checkout", "-b", "removal")
    git("commit", "--allow-empty", "-m", "Removal branch")
    git("checkout", "main")
    git("merge", "--no-ff", "--no-commit", "removal")
    git("rm", "synthetic.txt")
    git("commit", "-m", "Merge the removal")

    assert git("ls-tree", "-r", "--name-only", "HEAD") == ""
    assert identifier not in git("log", "HEAD", "--format=", "--patch")

    history = subprocess.check_output(["bash", SCRIPTS / "git_history_blobs.sh"], cwd=tmp_path)
    assert identifier.encode() in history
    result = subprocess.run(
        [sys.executable, SCRIPTS / "check_estate_identifiers.py", "--stdin"],
        cwd=tmp_path,
        input=history,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1
    assert b"stdin:1: private-ipv4" in result.stdout
    assert identifier.encode() not in result.stdout + result.stderr


BLOBS = {"binary": b"one\0two\nthree\0", "empty": b"", "open": b"no newline at the end", "text": b"a line\n"}


def commit_blobs(root: Path) -> None:
    for name, data in BLOBS.items():
        (root / name).write_bytes(data)
    for args in (
        ("init", "-q", "-b", "main"),
        ("add", "."),
        ("-c", "user.name=Synthetic Test", "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false",
         "commit", "-q", "-m", "Add the files"),
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def read_blobs(root: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["bash", SCRIPTS / "git_history_blobs.sh"], cwd=root, env=env, capture_output=True, check=False, timeout=60
    )


def test_one_git_process_writes_the_exact_bytes_of_every_blob(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    commit_blobs(root)
    trace = tmp_path / "trace"

    result = read_blobs(root, os.environ | {"GIT_TRACE": str(trace)})

    assert result.returncode == 0
    listed = subprocess.check_output(["git", "rev-list", "--objects", "HEAD"], cwd=root, text=True)
    names = [line.split(" ", 1)[1] for line in listed.splitlines() if line.partition(" ")[2]]
    assert result.stdout == b"".join(BLOBS[name] + b"\n" for name in names)
    assert sorted(names) == sorted(BLOBS)
    assert trace.read_text(encoding="utf-8").count("built-in: git cat-file") == 1


def test_a_shallow_clone_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    commit_blobs(root)
    subprocess.run(["git", "clone", "-q", "--depth", "1", root.as_uri(), tmp_path / "shallow"], check=True)

    result = read_blobs(tmp_path / "shallow")

    assert (result.returncode, result.stdout) == (2, b"")
    assert b"requires a full Git clone" in result.stderr


def test_a_missing_blob_is_refused(tmp_path: Path) -> None:
    commit_blobs(tmp_path)
    oid = subprocess.check_output(["git", "rev-parse", "HEAD:text"], cwd=tmp_path, text=True).strip()
    (tmp_path / ".git" / "objects" / oid[:2] / oid[2:]).unlink()

    result = read_blobs(tmp_path)

    assert result.returncode == 2
    assert b"Unable to read a reachable Git object." in result.stderr


@pytest.mark.parametrize("answer", ['"$oid missing"', '"$oid blob 100"; printf short', '"$oid blob 1"; printf ab'])
def test_a_wrong_answer_from_git_is_refused_although_git_exits_zero(tmp_path: Path, answer: str) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    commit_blobs(root)
    # A stand-in for Git that gives one wrong answer to `cat-file --batch` and exits 0.
    stand_in = tmp_path / "bin" / "git"
    stand_in.parent.mkdir()
    stand_in.write_text(
        f'#!/bin/sh\nif [ "$*" = "cat-file --batch" ]; then read -r oid; echo {answer}; exit 0; fi\n'
        f'exec "{shutil.which("git")}" "$@"\n'
    )
    stand_in.chmod(0o755)

    result = read_blobs(root, os.environ | {"PATH": f"{stand_in.parent}{os.pathsep}{os.environ['PATH']}"})

    assert (result.returncode, result.stdout) == (2, b"")
    assert b"Unable to read a reachable Git object." in result.stderr
