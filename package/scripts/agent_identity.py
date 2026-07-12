#!/usr/bin/env python3
"""agent_identity.py — every sub-agent is an EMPLOYEE: a persistent human NAME
pulled from the callsign pool + a job TITLE (their position on Morgan's team).

- Pool: ~/.claude/scripts/callsign_names.txt (3000 REAL names; uppercase).
- Roster (source of truth): ~/.claude/agents/roster.json  (lane -> {name,title,assigned_at})
- Org chart (human-readable): ~/.claude/agents/ROSTER.md
- Names are chosen to avoid collision with other agents AND with names currently
  held by live sessions / project paths in ~/.claude/callsigns.json.

Public API:
  assign(lane, title=None)            -> dict {name,title,assigned_at}
  inject_identity(text, lane, title)  -> (new_text, changed)   # idempotent, marker-gated
  roster()                            -> dict
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
POOL_FILE = HOME / ".claude" / "scripts" / "callsign_names.txt"
CALLSIGNS = HOME / ".claude" / "callsigns.json"
ROSTER_JSON = HOME / ".claude" / "agents" / "roster.json"
ROSTER_MD = HOME / ".claude" / "agents" / "ROSTER.md"

IDENTITY_MARKER = "<!-- employee-identity -->"
_FALLBACK = ("RONIN", "VESPER", "ATLAS", "ARCHER", "SLOANE", "MAVERICK", "BISHOP", "WREN")


def _pool() -> list[str]:
    try:
        names = [ln.strip().upper() for ln in POOL_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()]
        return names or list(_FALLBACK)
    except Exception:
        return list(_FALLBACK)


def roster() -> dict:
    try:
        return json.loads(ROSTER_JSON.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _taken(r: dict) -> set[str]:
    taken = {e.get("name", "").upper() for e in r.values() if e.get("name")}
    try:
        d = json.loads(CALLSIGNS.read_text(encoding="utf-8"))
        for k, v in d.items():
            if isinstance(v, dict) and not k.startswith("__") and v.get("callsign"):
                taken.add(v["callsign"].upper())
        for e in d.get("__sessions__", {}).values():
            if isinstance(e, dict) and e.get("callsign"):
                taken.add(e["callsign"].upper())
    except Exception:
        pass
    return taken


def _pick(lane: str, r: dict) -> str:
    pool = _pool()
    taken = _taken(r)
    start = int(hashlib.sha256(lane.encode()).hexdigest(), 16) % len(pool)
    for i in range(len(pool)):
        cand = pool[(start + i) % len(pool)]
        if cand not in taken:
            return cand
    return pool[start]


def _write_md(r: dict) -> None:
    rows = sorted(r.items(), key=lambda kv: kv[1].get("name", ""))
    out = [
        "# Agent Roster — Morgan's team",
        "",
        "Every sub-agent is an employee: a callsign (from the 3000-name pool) + a job title.",
        "Source of truth: `roster.json`. Assigned automatically at registration by `agent_identity.py`.",
        "",
        "| Callsign | Title | Agent (lane) | Hired |",
        "|---|---|---|---|",
    ]
    for lane, e in rows:
        out.append(f"| {e.get('name','')} | {e.get('title','')} | `{lane}` | {e.get('assigned_at','')} |")
    ROSTER_MD.write_text("\n".join(out) + "\n", encoding="utf-8")


def _save(r: dict) -> None:
    ROSTER_JSON.parent.mkdir(parents=True, exist_ok=True)
    ROSTER_JSON.write_text(json.dumps(r, indent=2, sort_keys=True), encoding="utf-8")
    _write_md(r)


def assign(lane: str, title: str | None = None) -> dict:
    """Return this lane's employee identity, assigning + persisting on first call."""
    r = roster()
    if lane in r:
        e = r[lane]
        if title and not e.get("title"):
            e["title"] = title
            _save(r)
        return e
    e = {
        "name": _pick(lane, r),
        "title": title or "Specialist",
        "assigned_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    }
    r[lane] = e
    _save(r)
    return e


def inject_identity(text: str, lane: str, title: str | None = None) -> tuple[str, bool]:
    """Inject a one-line employee-identity banner just after the frontmatter.
    Idempotent (marker-gated). Returns (text, changed)."""
    if IDENTITY_MARKER in text:
        return text, False
    e = assign(lane, title)
    banner = (
        f"{IDENTITY_MARKER}\n"
        f"**You are {e['name']} — {e['title']}.** A member of Morgan's team; the `{lane}` "
        f"desk is yours. Own it end-to-end and sign your work as {e['name']} ({e['title']}).\n"
    )
    lines = text.split("\n")
    fences = [i for i, ln in enumerate(lines) if ln.strip() == "---"]
    if len(fences) >= 2:
        lines.insert(fences[1] + 1, "\n" + banner)
        return "\n".join(lines), True
    return banner + "\n" + text, True


if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 2 and sys.argv[1] == "list":
        for lane, e in sorted(roster().items(), key=lambda kv: kv[1].get("name", "")):
            print(f"{e.get('name',''):14} {e.get('title',''):38} {lane}")
    elif len(sys.argv) >= 3 and sys.argv[1] == "assign":
        print(assign(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None))
    else:
        print("usage: agent_identity.py list | assign <lane> [title]", file=sys.stderr)
        sys.exit(2)
