"""The offline demo: it runs from a clone alone, and prints what the engine returns."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests" / "fixtures" / "forge" / "github"
SCENES = ("approval-on-older-head", "approved-at-head", "merge-required-check-failed",
          "merge-sensitive-path", "merge-eligible")
# Runs the script with an audit hook that stops any socket or process.
GUARD = """
import runpy, sys
def hook(event, args):
    if event.startswith("socket.") or event in ("subprocess.Popen", "os.system"):
        raise RuntimeError("the demo must stay offline: " + event)
sys.addaudithook(hook)
runpy.run_path(sys.argv[1], run_name="__main__")
"""


def run(script: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Without site-packages, and with a PATH on which there is no gh."""
    return subprocess.run([sys.executable, "-I", "-S", "-B", "-c", GUARD, str(script)],
                          cwd=cwd, env={"PATH": str(cwd)}, capture_output=True, check=False,
                          text=True, timeout=60)


def expected_code(name: str) -> str:
    result = json.loads((CASES / f"{name}.json").read_text(encoding="utf-8"))["expect"]["result"]
    if isinstance(result, list):
        return result[0]["reason"]
    return next(iter(result["heads"].values()))[1]


def test_the_demo_runs_offline_and_shows_the_expected_codes(tmp_path):
    done = run(ROOT / "scripts" / "demo.py", tmp_path)
    assert (done.returncode, done.stderr) == (0, "")
    codes = [line.rsplit(" - ", 1)[1] for line in done.stdout.splitlines()
             if line.startswith("   Gate: ")]
    assert codes == [expected_code(name) for name in SCENES]
    assert done.stdout.isascii()
    assert len(done.stdout.splitlines()) < 45
    # The three refusals carry the texts of docs/reasons.md.
    assert done.stdout.count("   Cause: ") == done.stdout.count("   Next: ") == 3


def test_a_scene_that_ends_otherwise_fails_the_demo(tmp_path):
    clone = tmp_path / "clone"
    for part in ("merge_guard", "tests/fixtures/forge/github"):
        shutil.copytree(ROOT / part, clone / part)
    for part in ("scripts/demo.py", "tests/forge_replay.py", "docs/reasons.md"):
        (clone / part).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / part, clone / part)
    path = clone / "tests" / "fixtures" / "forge" / "github" / "merge-eligible.json"
    case = json.loads(path.read_text(encoding="utf-8"))
    case["expect"]["result"][0]["reason"] = "sensitive_paths"
    path.write_text(json.dumps(case), encoding="utf-8")
    done = run(clone / "scripts" / "demo.py", tmp_path)
    assert done.returncode == 1
    assert "scene merge-eligible did not end" in done.stderr
    assert "Gate: would merge (dry run, nothing is merged) - eligible" in done.stdout
