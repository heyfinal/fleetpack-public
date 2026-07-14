#!/usr/bin/env python3
"""keyring.py — per-agent credential keyring helper.

Every sub-agent stores the credentials/keys/tokens it needs for ITS OWN duties
in its OWN file at ~/.claude/agents/.hstore/<lane>.hlog (KEY=VALUE, one per
line, '#' comments allowed). One file per agent = individual accountability.
Deliberately NOT named "secrets"/"keyring" on disk (Morgan's convention — the
obvious name is the giveaway). Dir is chmod 700, each file chmod 600. NEVER
git-committed, NEVER synced across machines/METATRON windows, NEVER printed in
full to stdout/logs/reports.

Usage:
  keyring.py get   <lane> <KEY>          print one value (empty if unset)
  keyring.py set   <lane> <KEY> <VALUE>  idempotent upsert (create-or-update)
  keyring.py list  <lane>                print KEY NAMES ONLY (audit-safe, no values)
  keyring.py path  <lane>                print the store's file path
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

KEYRING_DIR = Path.home() / ".claude" / "agents" / ".hstore"

HEADER_TMPL = (
    "# {lane}.hlog — private data store for the '{lane}' agent.\n"
    "# KEY=VALUE, one per line. Owned + read/written ONLY by the '{lane}' agent.\n"
    "# chmod 600. NEVER git-committed, NEVER synced, NEVER printed in full.\n"
)


def _path(lane: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", lane):
        raise SystemExit(f"invalid lane name: {lane!r}")
    return KEYRING_DIR / f"{lane}.hlog"


def ensure(lane: str) -> Path:
    KEYRING_DIR.mkdir(parents=True, exist_ok=True)
    KEYRING_DIR.chmod(0o700)
    p = _path(lane)
    if not p.exists():
        p.write_text(HEADER_TMPL.format(lane=lane), encoding="utf-8")
    p.chmod(0o600)
    return p


def _parse(p: Path) -> tuple[list[str], dict[str, int]]:
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    idx: dict[str, int] = {}
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        idx[s.split("=", 1)[0].strip()] = i
    return lines, idx


def get(lane: str, key: str) -> str | None:
    p = ensure(lane)
    lines, idx = _parse(p)
    if key not in idx:
        return None
    return lines[idx[key]].split("=", 1)[1]


def list_keys(lane: str) -> list[str]:
    p = ensure(lane)
    _, idx = _parse(p)
    return sorted(idx.keys())


def set_(lane: str, key: str, value: str) -> Path:
    p = ensure(lane)
    lines, idx = _parse(p)
    entry = f"{key}={value}"
    if key in idx:
        lines[idx[key]] = entry
    else:
        lines.append(entry)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    p.chmod(0o600)
    return p


def main() -> int:
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "get":
        v = get(args[1], args[2])
        print(v if v is not None else "")
    elif len(args) == 2 and args[0] == "list":
        print("\n".join(list_keys(args[1])))
    elif len(args) == 4 and args[0] == "set":
        p = set_(args[1], args[2], args[3])
        print(f"set {args[2]} in {p}")
    elif len(args) == 2 and args[0] == "path":
        print(ensure(args[1]))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
