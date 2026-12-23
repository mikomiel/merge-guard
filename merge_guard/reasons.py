"""The cause and the next action of each code, read from ``docs/reasons.md``.

That document is the only source of these texts. A copied installation can lack
it, so a missing or damaged table gives None and is never an error: a text must
not change a verdict or an exit code.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

DOCUMENT = Path(__file__).resolve().parents[1] / "docs" / "reasons.md"
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_CODE = re.compile(r"`([a-z0-9_]+(?:: [a-z_]+)?)(?::[^`]*)?`")


def read(path: Path | None = None) -> dict[str, dict[str, str | None]]:
    """Each code of the document with its ``cause`` and ``next_action``.

    A fixed word after the code, as in ``pull_not_ready: merged``, is part of the key.
    """
    try:
        lines = (path or DOCUMENT).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return {}
    found: dict[str, dict[str, str | None]] = {}
    columns: list[str] = []
    for line in lines:
        if not line.startswith("|"):
            columns = []
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        columns = columns or cells
        row = dict(zip(columns, cells, strict=False))
        if len(cells) != len(columns) or not {"Code", "Cause", "Next action"} <= row.keys():
            continue
        # A link is relative to the document, and a reader of the output is not there.
        cause, action = (_LINK.sub(r"\1 (docs/\2)", row[name]) or None
                         for name in ("Cause", "Next action"))
        for code in _CODE.findall(row["Code"]):
            found[code] = {"cause": cause, "next_action": action}
    return found


def describe(blockers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The blockers, each with the texts of its code, or of its code and ``state``."""
    texts = read()
    return [{"cause": None, "next_action": None, **blocker, **texts.get(blocker["code"], {}),
             **texts.get(f"{blocker['code']}: {blocker.get('state')}", {})}
            for blocker in blockers]
