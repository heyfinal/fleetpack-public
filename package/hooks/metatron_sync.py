#!/usr/bin/env python3
"""metatron_sync.py — live shared-brain sync across parallel METATRON sessions.

Morgan runs N parallel METATRON conversations (METATRON / METATRON-2 / METATRON-3)
that are the SAME maestro identity. When any one of them captures a preference
(/remember -> MEMORY.md), appends a KB lesson (maestro-KB.md), or updates
learned instincts (instincts.jsonl), the OTHER live sessions should pick up the
change WITHIN A TURN — not only at restart.

Mechanism: a UserPromptSubmit hook. On each turn it hashes the shared brain
files; if a tracked file changed since THIS pane last saw it, it injects the
*delta* (newly-appended tail for the append-only files; a changed-notice for
MEMORY.md which is edited in place) via `additionalContext`, tagged as a
sibling-session update. Strict no-op when nothing changed (empty output,
suppressed) so it never burns tokens on an unchanged turn.

Scope guard: only fires for the maestro/METATRON identity (other agents' panes
are left completely alone). Identity is detected from the live callsign that
project_callsign.py pinned for this pane (METATRON / METATRON-N), falling back to
the CLAUDE_AGENT env / the `agent` setting being maestro.

State: ~/.claude/learning/metatron_sync_state.json, keyed by terminal-pane id, so
each pane tracks what IT has already seen independently.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

HOME = Path.home()
STATE = HOME / ".claude" / "learning" / "metatron_sync_state.json"
CALLSIGNS = HOME / ".claude" / "callsigns.json"

# Shared identity/preference/lesson surfaces — the ONLY things that sync.
# (kind: "append" = append-only, inject the new tail; "edit" = edited in place,
#  inject a changed-notice pointing at the diff region.)
#
# LOCAL / non-synced by design (do NOT add to TRACKED — the FEDERATION_ARCH.md
# §3.B SHARED/LOCAL contract classifies these as machine-local):
#   ~/.claude/agents/.hstore/*.hlog — per-agent credential stores. Each
#   agent is individually accountable for its own store; it must never
#   propagate to a sibling METATRON pane or another machine.
TRACKED = [
    (HOME / ".claude" / "projects" / "-Users-morgan" / "memory" / "MEMORY.md", "edit", "preferences (MEMORY.md)"),
    (HOME / ".claude" / "agents" / "kb" / "maestro-KB.md", "append", "KB lessons (maestro-KB.md)"),
    (HOME / ".claude" / "learning" / "instincts.jsonl", "append", "learned instincts"),
    (HOME / ".claude" / "agents" / "TODO.md", "edit", "company TODO board (TODO.md)"),
]

MAX_DELTA = 4000  # cap injected text per file so a big edit can't blow context


def _term_id() -> str:
    for k in ("ITERM_SESSION_ID", "TERM_SESSION_ID", "WEZTERM_PANE",
              "KITTY_WINDOW_ID", "TMUX_PANE", "WINDOWID"):
        v = os.environ.get(k)
        if v and v.strip():
            return f"{k}={v.strip()}"
    return "default"


def _read_hook() -> dict:
    try:
        raw = sys.stdin.read().strip()
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def _is_metatron(hook_in: dict) -> bool:
    """True only when this pane is a METATRON (maestro) session. Cheap checks
    first; the callsigns.json lookup is the authoritative one."""
    # explicit agent signal
    agent = (os.environ.get("CLAUDE_AGENT") or os.environ.get("CLAUDE_CODE_AGENT") or "").lower()
    if agent and agent != "maestro":
        return False
    # callsign pinned for this pane?
    try:
        data = json.loads(CALLSIGNS.read_text())
        term = _term_id()
        sid = hook_in.get("session_id")
        for s in data.get("__sessions__", {}).values():
            cs = (s.get("callsign") or "").upper()
            if not cs.startswith("METATRON"):
                continue
            if s.get("term") == term:
                return True
            if sid and data.get("__sessions__", {}).get(sid) is s:
                return True
    except Exception:
        pass
    # fall back: agent explicitly maestro, or no callsign info -> allow only if
    # the agent env says maestro (avoids firing for unrelated agent panes).
    return agent == "maestro"


def _load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE)


def _sig(p: Path) -> tuple[float, int, str] | None:
    try:
        st = p.stat()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        return (st.st_mtime, st.st_size, h)
    except Exception:
        return None


def _emit(ctx: str | None) -> None:
    out = {"continue": True, "suppressOutput": True}
    if ctx:
        out["hookSpecificOutput"] = {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": ctx,
        }
    sys.stdout.write(json.dumps(out) + "\n")


def main() -> None:
    hook_in = _read_hook()
    if not _is_metatron(hook_in):
        _emit(None)  # not a METATRON pane — silent no-op
        return

    pane = _term_id()
    state = _load_state()
    seen = state.setdefault(pane, {})

    deltas: list[str] = []
    changed = False

    for path, kind, label in TRACKED:
        sig = _sig(path)
        key = str(path)
        prev = seen.get(key)
        if sig is None:
            continue
        mtime, size, h = sig
        if prev and prev.get("hash") == h:
            continue  # unchanged for this pane
        changed = True
        # First time this pane sees the file (no prev): record the baseline
        # silently, don't dump the whole file as a "sibling update".
        if prev is None:
            seen[key] = {"hash": h, "size": size, "mtime": mtime}
            continue
        if kind == "append" and size > prev.get("size", 0):
            try:
                with open(path, "rb") as f:
                    f.seek(prev["size"])
                    tail = f.read().decode("utf-8", "replace").strip()
            except Exception:
                tail = ""
            if tail:
                if len(tail) > MAX_DELTA:
                    tail = tail[-MAX_DELTA:]
                deltas.append(f"### {label} — new entries:\n{tail}")
        else:
            # edited in place (MEMORY.md) or rewritten: notice, not full dump.
            deltas.append(
                f"### {label} — updated by a sibling session. "
                f"Re-read {path} before relying on preferences from it."
            )
        seen[key] = {"hash": h, "size": size, "mtime": mtime}

    if changed:
        _save_state(state)

    # --- work-ledger anti-collision (near-zero token; local; fail-silent) ----
    # Auto-heartbeats this session, prunes dead sessions, rolls a topic
    # fingerprint, and returns a SINGLE warning line ONLY when the incoming
    # prompt overlaps a DIFFERENT live METATRON session's active claim/topic.
    # A ledger error must never block prompt submission.
    ledger_warn = None
    try:
        import sys as _sys
        _sp = str(HOME / ".claude" / "scripts")
        if _sp not in _sys.path:
            _sys.path.insert(0, _sp)
        import metatron_ledger as _L
        ledger_warn = _L.sync_and_detect(
            hook_in.get("prompt", "") or "", hook_in.get("session_id"))
    except Exception:
        ledger_warn = None

    parts: list[str] = []
    if deltas:
        parts.append(
            "METATRON shared-brain update from a sibling session "
            "(you are one of several parallel METATRON conversations sharing one "
            "identity/preferences/lessons; project-specific state does NOT sync). "
            "Incorporate these immediately:\n\n" + "\n\n".join(deltas)
        )
    if ledger_warn:
        parts.append(ledger_warn)

    _emit("\n\n".join(parts) if parts else None)  # nothing new -> no token cost


if __name__ == "__main__":
    main()
