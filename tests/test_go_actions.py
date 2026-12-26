"""The Go actions refuse a program whose version, licences or checks the evidence does not support.

A real Go toolchain builds a tiny module in a temporary Git repository, without network.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ACTIONS = Path(__file__).resolve().parents[1] / "actions"
MAIN = """package main

import (
\t"fmt"

\t"example.invalid/dep"
)

var version = "dev"

func main() { fmt.Println(version, dep.Name) }
"""


def _module(action: str):
    name = action.replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, ACTIONS / action / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclass looks its module up
    spec.loader.exec_module(module)
    return module


release_go = _module("release-go")
go_check = _module("go-check")


@pytest.fixture(autouse=True)
def toolchain(monkeypatch):
    """CI must run these tests; a developer without Go may skip them."""
    if not shutil.which("go"):
        if os.environ.get("CI"):
            pytest.fail("CI needs Go 1.24 or later on PATH")
        pytest.skip("Go is not installed")
    monkeypatch.setenv("GOPROXY", "off")
    monkeypatch.setenv("GOTOOLCHAIN", "local")


def _git(path: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *identity, *args], cwd=path, capture_output=True, check=True)


def _repository(path: Path, module: str = ".", files: dict[str, str] | None = None) -> Path:
    """A tagged repository with a program and a second module that a `replace` names."""
    tree = {
        "LICENSE": "consumer licence\n",
        f"{module}/go.mod": (
            "module example.invalid/tool\n\ngo 1.24\n\n"
            "require example.invalid/dep v0.0.0\n\nreplace example.invalid/dep => ./dep\n"
        ),
        f"{module}/main.go": MAIN,
        f"{module}/dep/go.mod": "module example.invalid/dep\n\ngo 1.24\n",
        f"{module}/dep/dep.go": 'package dep\n\n// Name is linked in.\nconst Name = "dep"\n',
        f"{module}/dep/LICENSE": "dependency licence\n",
        f"{module}/dep/NOTICE": "dependency notice\n",
        **(files or {}),
    }
    for name, text in tree.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text, encoding="utf-8")
    _git(path, "init", "--quiet", "--initial-branch=main")
    _git(path, "add", "--all")
    _git(path, "commit", "--quiet", "--message", "release")
    _git(path, "tag", "v1.2.3")
    return path


def _release(source: Path, output: Path, variable: str = "", targets: str = "linux/amd64") -> None:
    release_go.release(str(source), "1.2.3", ".", targets, str(output), variable)


def _digests(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in directory.rglob("*")
        if path.is_file()
    }


def test_two_builds_give_equal_bytes_and_the_archive_holds_fixed_metadata(tmp_path):
    repository = _repository(tmp_path / "repository")
    for output in ("one", "two"):
        _release(repository, tmp_path / output, targets="linux/amd64\nwindows/amd64")
    assert _digests(tmp_path / "one") == _digests(tmp_path / "two")

    archive = tmp_path / "one" / "tool_1.2.3_linux_amd64.tar.gz"
    epoch = int(subprocess.check_output(["git", "log", "-1", "--format=%ct"], cwd=repository))
    header = archive.read_bytes()[:10]
    assert header[3] == 0, "no file name in the gzip header"
    assert int.from_bytes(header[4:8], "little") == epoch
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
    names = [member.name.partition("/")[2] for member in members]
    assert names == sorted(names)
    assert {name for name, member in zip(names, members, strict=True) if member.isfile()} == {
        "tool",
        "licenses/LICENSE",
        "licenses/go/LICENSE",
        "licenses/go/PATENTS",
        "licenses/example.invalid/dep/LICENSE",
        "licenses/example.invalid/dep/NOTICE",
    }
    for name, member in zip(names, members, strict=True):
        assert (member.mtime, member.uid, member.gid, member.uname, member.gname) == (
            epoch, 0, 0, "", "")
        assert member.mode == (0o755 if member.isdir() or name == "tool" else 0o644)
    assert (tmp_path / "one" / "tool_1.2.3_windows_amd64" / "tool.exe").is_file()


@pytest.mark.parametrize(
    ("variable", "refusal"),
    [
        ("main.version", None),
        ("", "version_unproven"),  # the tag v1.2.3 does not version a module in a subdirectory
        ("main.Version", "version_variable_unknown"),
    ],
)
def test_a_module_in_a_subdirectory_needs_a_variable_that_the_linker_sets(
    tmp_path, variable, refusal
):
    source = _repository(tmp_path / "repository", "go") / "go"
    if refusal:
        with pytest.raises(release_go.Refused, match=refusal):
            _release(source, tmp_path / "out", variable)
        assert not (tmp_path / "out").exists()
    else:
        _release(source, tmp_path / "out", variable)
        assert (tmp_path / "out" / "tool_1.2.3_linux_amd64.tar.gz").is_file()


def test_a_modified_checkout_and_an_output_inside_it_are_refused(tmp_path):
    repository = _repository(tmp_path / "repository")
    with pytest.raises(release_go.Refused, match="output_inside_checkout"):
        _release(repository, repository / "dist")
    (repository / "untracked.go").write_text("package main\n", encoding="utf-8")
    with pytest.raises(release_go.Refused, match="version_unproven"):
        _release(repository, tmp_path / "out", "main.version")


def test_a_notice_or_a_source_file_is_not_a_licence(tmp_path):
    for name in ("NOTICE", "license.go", "license.h", "license-check.py", "licensed"):
        (tmp_path / name).write_text("text\n", encoding="utf-8")
    with pytest.raises(release_go.Refused, match="license_missing: example.invalid/m"):
        release_go.license_files("example.invalid/m", tmp_path)
    accepted = {"LICENSE", "Licence.txt", "LICENSE-APACHE-2.0", "license_mit.md", "COPYING.LESSER"}
    for name in accepted:
        (tmp_path / name).write_text("text\n", encoding="utf-8")
    found = release_go.license_files("example.invalid/m", tmp_path)
    assert set(found) == {"NOTICE", *accepted}


def test_a_program_with_the_name_of_the_licence_directory_is_refused(tmp_path):
    files = {"./cmd/licenses/main.go": MAIN}
    repository = _repository(tmp_path / "repository", files=files)
    with pytest.raises(release_go.Refused, match="package_invalid: licenses"):
        release_go.release(
            str(repository), "1.2.3", "./cmd/licenses", "linux/amd64", str(tmp_path / "out"), "")
    assert not (tmp_path / "out").exists()


def test_a_missing_go_and_shell_text_are_refused(tmp_path, monkeypatch):
    with pytest.raises(release_go.Refused, match="packages_invalid"):
        release_go.release(".", "1.2.3", "./x;id", "linux/amd64", str(tmp_path), "")
    with pytest.raises(go_check.Refused, match="fuzz_invalid"):
        go_check.check(".", "", "120s", ". FuzzA -exec=id", "10s")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(release_go.Refused, match="go_missing"):
        _release(tmp_path, tmp_path / "out")
    with pytest.raises(go_check.Refused, match="go_missing"):
        go_check.check(".", "", "120s", "", "10s")


def test_go_check_names_an_unformatted_file(tmp_path):
    source = _repository(tmp_path, files={"./extra.go": "package main\nvar  spaced = 1\n"})
    with pytest.raises(go_check.Refused, match=r"unformatted: gofmt would change extra\.go"):
        go_check.check(str(source), "", "120s", "", "10s")


def test_go_check_passes_with_a_cross_build_and_fuzzing_and_refuses_an_unknown_fuzz(tmp_path):
    compiler = os.environ.get("CC", "gcc").split()[0]
    if not shutil.which(compiler) and not os.environ.get("CI"):
        pytest.skip("`go test -race` needs a C compiler")
    fuzz = 'package main\n\nimport "testing"\n\nfunc FuzzA(f *testing.F) {\n' \
        "\tf.Fuzz(func(*testing.T, int) {})\n}\n"
    # In workspace mode the program would not compile: this copy of the module has no Name.
    workspace = {
        "go.work": "go 1.24\n\nuse (\n\t.\n\t./other\n)\n",
        "other/go.mod": "module example.invalid/dep\n\ngo 1.24\n",
        "other/dep.go": "package dep\n",
    }
    source = _repository(tmp_path, files={"./main_test.go": fuzz, **workspace})
    go_check.check(str(source), "windows/amd64", "120s", ". FuzzA", "1s")
    with pytest.raises(go_check.Refused, match="fuzz_missing"):
        go_check.check(str(source), "", "120s", ". FuzzB", "1s")
