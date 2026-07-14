#!/usr/bin/env python3
"""metatron_pref_guard.py — soft isolation check for the METATRON shared brain.

Warns (never blocks) if a string that looks like a PROJECT CODENAME is about to
land in a SHARED preference/lesson file (MEMORY.md / maestro-KB.md /
instincts.jsonl). The multi-session sync contract keeps those files
project-agnostic; project state belongs in projects.json + per-project files.

Deliberately NOT wired as an always-on hook (that would cost latency/tokens on
every Write fleet-wide). Invoke it on demand:

    python3 ~/.claude/scripts/metatron_pref_guard.py <file> ["<text-being-added>"]

Exit 0 always (soft). Prints a one-line warning to stderr if it smells like a
project codename heading into a shared file; silent otherwise.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HOME = Path.home()
SHARED = {
    str(HOME / ".claude" / "projects" / "-Users-morgan" / "memory" / "MEMORY.md"),
    str(HOME / ".claude" / "agents" / "kb" / "maestro-KB.md"),
    str(HOME / ".claude" / "learning" / "instincts.jsonl"),
}
PROJECTS = HOME / ".claude" / "agents" / "projects.json"


def known_codenames() -> set[str]:
    try:
        d = json.loads(PROJECTS.read_text())
        names = set(d.get("keyword_to_lead", {}).keys())
        # top-level project map (CODE -> {...})
        for k, v in d.items():
            if isinstance(v, dict) and "goal" in v:
                names.add(k.upper())
        return {n.upper() for n in names}
    except Exception:
        return set()


def main() -> int:
    if len(sys.argv) < 2:
        return 0
    target = str(Path(sys.argv[1]).expanduser())
    if target not in SHARED:
        return 0
    text = sys.argv[2] if len(sys.argv) > 2 else ""
    hits = set()
    codes = known_codenames()
    for c in codes:
        if c and re.search(rf"\b{re.escape(c)}\b", text):
            hits.add(c)
    # also flag bare ALLCAPS tokens 4-12 chars that look like a codename
    for m in re.findall(r"\b[A-Z][A-Z0-9]{3,11}\b", text):
        if m in codes:
            hits.add(m)
    if hits:
        sys.stderr.write(
            "metatron_pref_guard: WARNING — project codename(s) "
            f"{sorted(hits)} heading into SHARED file {Path(target).name}. "
            "Per the multi-session sync contract, project state stays LOCAL "
            "(projects.json / per-project files), not in shared prefs/lessons.\n"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
