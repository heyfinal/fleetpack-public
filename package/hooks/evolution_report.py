#!/usr/bin/env python3
"""SessionStart hook - Evolution report.

Renders a git-diff-style readout of which AGENT files and KB files changed
since the previous session, with per-file line deltas (+added / -removed).
Proof that agents are learning off past work and writing to their KBs.

Design:
  - Tracks:  ~/.claude/agents/**/*.md  and  ~/.claude/agents/kb/*
  - State:   ~/.claude/state/evolution/snapshot.json  (per-file lines + sha)
             ~/.claude/state/evolution/baseline/       (content mirror for diff)
  - Each launch: diff current vs baseline -> render -> refresh baseline.
  - Non-fatal: any error fails silent to an empty passthrough. Never blocks.
  - Fast: reads a few dozen small files; difflib only on changed files.

Modes:
  (default)     run as the hook (reads stdin JSON, emits hook JSON on stdout)
  --install     idempotently register into settings.json SessionStart (last)
  --uninstall   remove the hook entry + wipe state
  --render      print the human-readable report to stdout (debug, no JSON)
"""
import hashlib
import json
import os
import sys
from datetime import datetime
from difflib import unified_diff
from pathlib import Path

HOME = Path.home()
AGENTS = HOME / ".claude" / "agents"
KB = AGENTS / "kb"
STATE = HOME / ".claude" / "state" / "evolution"
SNAP = STATE / "snapshot.json"
BASELINE = STATE / "baseline"
SETTINGS = HOME / ".claude" / "settings.json"
HOOK_CMD = "python3 ~/.claude/hooks/evolution_report.py"

MAX_ROWS = 25          # cap displayed rows; overflow summarized
GLYPH = "◆"       # diamond
ADD = "✚"         # heavy plus (unused in row, kept for header flair)


def _iter_tracked():
    """Yield (relpath, absolute Path) for every tracked agent/KB file."""
    seen = set()
    if AGENTS.is_dir():
        for p in AGENTS.rglob("*.md"):
            if p.is_file():
                seen.add(p.resolve())
                yield p.relative_to(HOME / ".claude").as_posix(), p
    if KB.is_dir():
        for p in KB.iterdir():
            if p.is_file() and p.resolve() not in seen:
                yield p.relative_to(HOME / ".claude").as_posix(), p


def _read(p: Path):
    try:
        return p.read_text(errors="replace")
    except Exception:
        return ""


def _lines(text: str) -> int:
    return len(text.splitlines())


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()


def _baseline_name(rel: str) -> str:
    return rel.replace("/", "__")


def _load_snapshot():
    try:
        return json.loads(SNAP.read_text())
    except Exception:
        return None


def compute():
    """Return (rows, seeded, total). rows: list of dicts sorted by churn."""
    snap = _load_snapshot()
    current = {}
    contents = {}
    for rel, p in _iter_tracked():
        txt = _read(p)
        contents[rel] = txt
        current[rel] = {"lines": _lines(txt), "sha": _sha(txt)}

    if snap is None:
        # First ever run: seed only, nothing to diff.
        _write_snapshot(current, contents)
        return [], True, len(current)

    old_files = snap.get("files", {})
    rows = []

    # Changed or new
    for rel, meta in current.items():
        prev = old_files.get(rel)
        if prev is None:
            rows.append({"rel": rel, "tag": "new",
                         "added": meta["lines"], "removed": 0})
        elif prev.get("sha") != meta["sha"]:
            old_txt = _read(BASELINE / _baseline_name(rel))
            a = r = 0
            for l in unified_diff(old_txt.splitlines(),
                                  contents[rel].splitlines(), n=0):
                if l.startswith("+") and not l.startswith("+++"):
                    a += 1
                elif l.startswith("-") and not l.startswith("---"):
                    r += 1
            if a or r:
                rows.append({"rel": rel, "tag": "mod", "added": a, "removed": r})

    # Removed
    for rel in old_files:
        if rel not in current:
            rows.append({"rel": rel, "tag": "removed",
                         "added": 0, "removed": old_files[rel].get("lines", 0)})

    rows.sort(key=lambda x: (x["added"] + x["removed"]), reverse=True)
    _write_snapshot(current, contents)
    return rows, False, len(current)


def _write_snapshot(current, contents):
    try:
        BASELINE.mkdir(parents=True, exist_ok=True)
        # Refresh baseline mirror to current content.
        keep = set()
        for rel, txt in contents.items():
            name = _baseline_name(rel)
            keep.add(name)
            (BASELINE / name).write_text(txt)
        # Prune stale baseline files for deleted/renamed tracked files.
        for f in BASELINE.iterdir():
            if f.is_file() and f.name not in keep:
                f.unlink()
        SNAP.write_text(json.dumps(
            {"version": 1, "updated": datetime.now().isoformat(timespec="seconds"),
             "files": current}, indent=0))
    except Exception:
        pass


def render(rows, seeded, total) -> str:
    if seeded:
        return f"{GLYPH} Evolution tracking initialized — {total} agent/KB files baselined"
    if not rows:
        return f"{GLYPH} No agent/KB evolution since last session"

    shown = rows[:MAX_ROWS]
    width = min(max((len(r["rel"]) for r in shown), default=0), 44)
    out = [f"{GLYPH} Evolution since last session"]
    for r in shown:
        rel = r["rel"]
        label = rel if len(rel) <= width else "…" + rel[-(width - 1):]
        if r["tag"] == "new":
            label += " (new)"
            delta = f"+{r['added']}"
        elif r["tag"] == "removed":
            label += " (removed)"
            delta = f"-{r['removed']}"
        else:
            delta = f"+{r['added']}"
            if r["removed"]:
                delta += f" -{r['removed']}"
        out.append(f"  {label:<{width + 10}} {delta}")
    extra = len(rows) - len(shown)
    if extra > 0:
        out.append(f"  (+{extra} more file{'s' if extra != 1 else ''} changed)")
    return "\n".join(out)


def run_hook():
    out = {"continue": True, "suppressOutput": True}
    try:
        try:
            sys.stdin.read()
        except Exception:
            pass
        rows, seeded, total = compute()
        body = render(rows, seeded, total)
        if body:
            out["hookSpecificOutput"] = {
                "hookEventName": "SessionStart",
                "additionalContext": body,
            }
    except Exception:
        pass
    sys.stdout.write(json.dumps(out) + "\n")


# ---------------------------------------------------------------- installer

def _load_settings():
    return json.loads(SETTINGS.read_text())


def _matchers(cfg):
    return cfg.setdefault("hooks", {}).setdefault("SessionStart", [])


def install():
    cfg = _load_settings()
    ss = _matchers(cfg)
    if not ss:
        ss.append({"matcher": "startup", "hooks": []})
    changed = False
    for block in ss:
        hooks = block.setdefault("hooks", [])
        if any(h.get("command") == HOOK_CMD for h in hooks):
            continue
        hooks.append({"type": "command", "command": HOOK_CMD})
        changed = True
    if changed:
        SETTINGS.write_text(json.dumps(cfg, indent=2) + "\n")
    STATE.mkdir(parents=True, exist_ok=True)
    BASELINE.mkdir(parents=True, exist_ok=True)
    print(f"installed (last position in {len(ss)} SessionStart matcher(s)); "
          f"changed={changed}")


def uninstall():
    cfg = _load_settings()
    ss = cfg.get("hooks", {}).get("SessionStart", [])
    changed = False
    for block in ss:
        hooks = block.get("hooks", [])
        new = [h for h in hooks if h.get("command") != HOOK_CMD]
        if len(new) != len(hooks):
            block["hooks"] = new
            changed = True
    if changed:
        SETTINGS.write_text(json.dumps(cfg, indent=2) + "\n")
    try:
        import shutil
        shutil.rmtree(STATE, ignore_errors=True)
    except Exception:
        pass
    print(f"uninstalled; settings changed={changed}; state removed")


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "--install":
        install()
    elif arg == "--uninstall":
        uninstall()
    elif arg == "--render":
        rows, seeded, total = compute()
        print(render(rows, seeded, total))
    else:
        run_hook()


if __name__ == "__main__":
    main()
