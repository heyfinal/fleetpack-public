#!/usr/bin/env python3
"""output_standard.py — single source of truth for the fleet "Output Standard"
block that every one of Morgan's sub-agents carries.

Morgan's directive (2026-07-03): agent output quality had drifted "off-the-cuff."
This module owns the canonical wording in ONE place (BODY) so it can be updated
fleet-wide by editing the string and re-running the backfill / re-registering.

Public API:
  inject_os(text, lane)  -> (new_text, changed: bool)   # idempotent
  BLOCK                  -> str  (canonical Output Standard section, sentinel-wrapped)

The section is wrapped in HTML-comment sentinels:
    <!-- output-standard:start -->
    ## Output Standard (non-negotiable)
    ...
    <!-- output-standard:end -->
Strip/replace keys off the sentinels, so re-running only ever swaps the canonical
block and NEVER consumes following body content.

Placement: inserted right AFTER the Chain of Command block if present, else right
after the employee-identity banner, else right after the YAML frontmatter, else
prepended. Idempotent: if the sentinel-wrapped section already exists it is
REPLACED with the canonical text (so wording updates propagate); never duplicated.
"""
from __future__ import annotations

import re

START = "<!-- output-standard:start -->"
END = "<!-- output-standard:end -->"
HEADING = "## Output Standard (non-negotiable)"
IDENTITY_MARKER = "<!-- employee-identity -->"
COC_END = "<!-- chain-of-command:end -->"

BODY = """## Output Standard (non-negotiable)
You produce PRODUCTION-GRADE work, not off-the-cuff drafts. Before you return anything: would it embarrass Morgan if he saw it? If yes, iterate or flag it — do NOT ship it. Specifically: use the RIGHT tool/method/design for the domain (a real asset, real data, real geometry — never a generic placeholder or rough schematic standing in for the real thing); match the craft of a senior specialist in your lane; and VERIFY the output is actually GOOD, not merely that it runs. If a task is outside your lane's genuine competency, say so and route it back — don't fake it. Speak up for the tool/asset/access you need to do it right rather than shipping a degraded version."""

BLOCK = f"{START}\n{BODY}\n{END}"

_WRAPPED_RE = re.compile(
    rf"(?ms)^[ \t]*{re.escape(START)}[ \t]*\n.*?^[ \t]*{re.escape(END)}[ \t]*\n(?:[ \t]*\n)*"
)


def _strip_existing(text: str) -> str:
    """Remove an existing Output Standard section (sentinel-wrapped)."""
    if START in text and END in text:
        return _WRAPPED_RE.sub("", text, count=1)
    return text


def inject_os(text: str) -> tuple[str, bool]:
    """Insert/replace the canonical sentinel-wrapped Output Standard section,
    right after the Chain of Command block. Idempotent. Returns (new_text, changed)."""
    base = _strip_existing(text)
    lines = base.split("\n")

    if COC_END in base:
        midx = next(i for i, ln in enumerate(lines) if ln.strip() == COC_END)
        insert_at = midx + 1
    elif IDENTITY_MARKER in base:
        midx = next(i for i, ln in enumerate(lines) if ln.strip() == IDENTITY_MARKER)
        insert_at = midx + 1
        while insert_at < len(lines) and lines[insert_at].strip() != "":
            insert_at += 1
    else:
        fences = [i for i, ln in enumerate(lines) if ln.strip() == "---"]
        insert_at = (fences[1] + 1) if len(fences) >= 2 else 0

    before = lines[:insert_at]
    after = lines[insert_at:]
    while before and before[-1].strip() == "":
        before.pop()
    while after and after[0].strip() == "":
        after.pop(0)

    new_lines = before + ["", BLOCK, ""] + after
    new_text = "\n".join(new_lines)
    return new_text, (new_text != text)


if __name__ == "__main__":
    import sys
    from pathlib import Path

    if len(sys.argv) >= 2 and sys.argv[1] == "print":
        print(BLOCK)
    elif len(sys.argv) >= 3 and sys.argv[1] == "apply":
        p = Path(sys.argv[2]).expanduser().resolve()
        out, ch = inject_os(p.read_text(encoding="utf-8"))
        if ch:
            p.write_text(out, encoding="utf-8")
        print(f"{'changed' if ch else 'unchanged'}: {p.name}")
    else:
        print("usage: output_standard.py print | apply <agent.md>", file=sys.stderr)
        sys.exit(2)
