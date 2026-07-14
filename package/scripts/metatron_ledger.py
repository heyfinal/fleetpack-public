#!/usr/bin/env python3
"""metatron_ledger.py — shared work-ledger / anti-collision core for METATRON.

Multiple METATRON windows (METATRON / METATRON-2 / METATRON-3 on this machine, and
METATRON on another machine) can each claim an objective. This module is the
near-zero-token core: all detection is cheap Python string/keyword matching run
inside the existing metatron_sync UserPromptSubmit hook. The model only pays
tokens when there is an ACTUAL collision to warn about.

SCOPE SHIPPED: SAME-MACHINE (macminim4). All local METATRON windows share the
local FS, so the ledger coordinates them today. LEDGER_DIR is a single config
constant — repoint it at a shared mount (SMB/NFS on the always-on iMac
192.0.2.230) and cross-machine coordination works for free: the atomic
flock-based writes are already multi-writer safe. Cross-machine is NOT wired
now because no live shared mount exists (trajectory_harvest.py only PULLs peer
configs periodically for evolution; it is not a live bidirectional channel).

session_id = "<CALLSIGN>@<machine>" (e.g. METATRON-2@macminim4). Deliberately
pid-free so the hook and the claim-CLI subprocess (different pids) resolve to
the SAME id for one window.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import socket
import time
from pathlib import Path

HOME = Path.home()

# --- single repointable config constant (-> shared mount for x-machine) ------
# Repoint by editing this line, or transiently via METATRON_LEDGER_DIR (tests).
LEDGER_DIR = Path(os.environ.get("METATRON_LEDGER_DIR") or (HOME / ".claude" / "metatron"))
LEDGER = LEDGER_DIR / "work_ledger.json"
LOCK = LEDGER_DIR / "work_ledger.lock"
CALLSIGNS = HOME / ".claude" / "callsigns.json"

STALE_SECS = 30 * 60   # heartbeat older than this => dead session, pruned
FP_MAX = 12            # rolling topic-fingerprint keyword cap per session
MIN_SHARED = 2         # >= this many shared significant keywords => conflict

_STOP = {
    "the", "and", "for", "with", "this", "that", "from", "into", "your", "you",
    "are", "was", "were", "will", "would", "can", "could", "should", "have",
    "has", "had", "not", "but", "all", "any", "get", "got", "set", "let", "lets",
    "run", "use", "using", "add", "make", "made", "need", "want", "build", "fix",
    "help", "please", "sir", "now", "then", "out", "off", "our", "its", "his",
    "her", "them", "they", "how", "what", "why", "who", "when", "where", "which",
    "some", "more", "most", "just", "like", "also", "than", "too", "very", "one",
    "two", "new", "old", "keep", "work", "working", "task", "thing", "things",
    "still", "again", "over", "under", "about", "onto", "here", "there", "these",
    "those", "each", "both", "same", "other", "next", "prev", "start", "stop",
    "metatron", "sync", "session", "sessions", "window", "windows", "objective",
}
_WORD = re.compile(r"[a-z0-9][a-z0-9_+.\-]{2,}")


def machine() -> str:
    return socket.gethostname().split(".")[0]


def _term_id() -> str:
    for k in ("ITERM_SESSION_ID", "TERM_SESSION_ID", "WEZTERM_PANE",
              "KITTY_WINDOW_ID", "TMUX_PANE", "WINDOWID"):
        v = os.environ.get(k)
        if v and v.strip():
            return f"{k}={v.strip()}"
    return "default"


def keywords(text: str) -> set[str]:
    if not text:
        return set()
    out = set()
    for w in _WORD.findall(text.lower()):
        w = w.strip(".-_")
        if len(w) >= 3 and w not in _STOP:
            out.add(w)
    return out


def is_metatron_callsign(cs: str | None) -> bool:
    return bool(cs) and cs.upper().startswith("METATRON")


def resolve_identity(hook_session_id: str | None = None) -> tuple[str, str, str]:
    """Return (session_id, callsign, machine). session_id = CALLSIGN@machine."""
    # test/override hook: METATRON_SID_OVERRIDE="METATRON-2@macminim4"
    ov = os.environ.get("METATRON_SID_OVERRIDE")
    if ov:
        cs = ov.split("@", 1)[0]
        m = ov.split("@", 1)[1] if "@" in ov else machine()
        return ov, cs, m

    m = machine()
    cs = None
    try:
        data = json.loads(CALLSIGNS.read_text())
        sess = data.get("__sessions__", {})
        if hook_session_id and hook_session_id in sess:
            cs = sess[hook_session_id].get("callsign")
        if not cs:
            term = _term_id()
            for s in sess.values():
                if s.get("term") == term:
                    cs = s.get("callsign")
                    break
    except Exception:
        pass
    if not cs:
        cs = os.environ.get("CLAUDE_CALLSIGN") or "METATRON"
    cs = cs.upper()
    return f"{cs}@{m}", cs, m


def _load() -> dict:
    try:
        d = json.loads(LEDGER.read_text())
        d.setdefault("sessions", {})
        return d
    except Exception:
        return {"sessions": {}}


def _atomic_save(data: dict) -> None:
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER.with_suffix(f".json.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, LEDGER)


class _Lock:
    """Cross-process exclusive lock via flock on a sidecar lockfile."""

    def __enter__(self):
        LEDGER_DIR.mkdir(parents=True, exist_ok=True)
        self.f = open(LOCK, "w")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        try:
            fcntl.flock(self.f, fcntl.LOCK_UN)
            self.f.close()
        except Exception:
            pass


def _prune(data: dict, now: float) -> list[str]:
    dead = [sid for sid, s in list(data.get("sessions", {}).items())
            if now - s.get("last_heartbeat_ts", 0) > STALE_SECS]
    for sid in dead:
        del data["sessions"][sid]
    return dead


def _session(data: dict, sid: str, cs: str, m: str, now: float) -> dict:
    s = data.setdefault("sessions", {}).setdefault(sid, {
        "callsign": cs, "machine": m, "started_ts": now,
        "fingerprint": [], "claims": []})
    s["callsign"], s["machine"] = cs, m
    s["last_heartbeat_ts"] = now
    s["pid"] = os.getpid()
    return s


def _roll_fingerprint(s: dict, prompt_text: str) -> None:
    if not prompt_text:
        return
    new = keywords(prompt_text)
    if not new:
        return
    keep = [w for w in s.get("fingerprint", []) if w not in new]
    s["fingerprint"] = (sorted(new) + keep)[:FP_MAX]  # recent-first


def _detect(data: dict, my_sid: str, my_terms: set[str], now: float):
    if not my_terms:
        return None
    best = None
    best_score = 0
    for sid, s in data.get("sessions", {}).items():
        if sid == my_sid:
            continue
        if now - s.get("last_heartbeat_ts", 0) > STALE_SECS:
            continue
        claim_hit = False
        for c in s.get("claims", []):
            if c.get("status") != "active":
                continue
            shared = my_terms & set(c.get("keywords", []))
            score = len(shared)
            proj = (c.get("project") or "").lower()
            if proj and proj in my_terms:
                score += 5
            if (score >= MIN_SHARED or (proj and proj in my_terms)):
                claim_hit = True
                if score > best_score:
                    best_score = score
                    best = (s.get("callsign", "?"), s.get("machine", "?"),
                            c.get("objective", "?"), c.get("started_ts", now))
        # auto-fingerprint fallback: flag un-claimed topic overlap too
        if not claim_hit:
            shared = my_terms & set(s.get("fingerprint", []))
            if len(shared) >= MIN_SHARED and len(shared) > best_score:
                best_score = len(shared)
                topic = ", ".join(sorted(shared)[:3])
                best = (s.get("callsign", "?"), s.get("machine", "?"),
                        f"topic: {topic}", s.get("last_heartbeat_ts", now))
    if not best:
        return None
    cs, m, obj, started = best
    hhmm = time.strftime("%H:%M", time.localtime(started))
    return (f"⚠ METATRON-SYNC: {cs}@{m} is already active on \"{obj}\" "
            f"(since {hhmm}) — coordinate, don't double-work.")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def sync_and_detect(prompt_text: str, hook_session_id: str | None = None):
    """ONE call for the hook: prune + heartbeat + roll fingerprint + detect.
    Returns a single warning line, or None. Fail-silent by design (caller wraps
    in try/except too)."""
    now = time.time()
    sid, cs, m = resolve_identity(hook_session_id)
    if not is_metatron_callsign(cs):
        return None
    with _Lock():
        data = _load()
        _prune(data, now)
        s = _session(data, sid, cs, m, now)
        mine: set[str] = set()
        for c in s["claims"]:
            if c.get("status") == "active":
                c["last_heartbeat_ts"] = now
                mine |= set(c.get("keywords", []))
        _roll_fingerprint(s, prompt_text)
        my_terms = keywords(prompt_text) | mine | set(s.get("fingerprint", []))
        warn = _detect(data, sid, my_terms, now)
        _atomic_save(data)
    return warn


def claim(objective: str, kw_list=None, project=None,
          hook_session_id: str | None = None) -> str:
    now = time.time()
    sid, cs, m = resolve_identity(hook_session_id)
    kws = sorted(set(kw_list or []) | keywords(objective))
    with _Lock():
        data = _load()
        _prune(data, now)
        s = _session(data, sid, cs, m, now)
        for c in s["claims"]:
            if c["objective"].lower() == objective.lower():
                c.update(keywords=kws, project=project, status="active",
                         last_heartbeat_ts=now)
                break
        else:
            s["claims"].append({
                "objective": objective, "keywords": kws, "project": project,
                "status": "active", "started_ts": now, "last_heartbeat_ts": now})
        _atomic_save(data)
    return f"claimed \"{objective}\" as {sid}"


def release(objective: str | None, all_: bool = False,
            hook_session_id: str | None = None) -> str:
    now = time.time()
    sid, cs, m = resolve_identity(hook_session_id)
    n = 0
    with _Lock():
        data = _load()
        s = data.get("sessions", {}).get(sid)
        if s:
            if all_:
                n = len(s["claims"])
                s["claims"] = []
            elif objective:
                before = len(s["claims"])
                s["claims"] = [c for c in s["claims"]
                               if c["objective"].lower() != objective.lower()]
                n = before - len(s["claims"])
        _atomic_save(data)
    return f"released {n} claim(s) for {sid}"


def heartbeat(prompt_text: str = "", hook_session_id: str | None = None) -> str:
    now = time.time()
    sid, cs, m = resolve_identity(hook_session_id)
    with _Lock():
        data = _load()
        _prune(data, now)
        s = _session(data, sid, cs, m, now)
        _roll_fingerprint(s, prompt_text)
        for c in s["claims"]:
            if c.get("status") == "active":
                c["last_heartbeat_ts"] = now
        _atomic_save(data)
    return sid


def render_list() -> str:
    now = time.time()
    data = _load()
    lines = []
    for sid, s in data.get("sessions", {}).items():
        stale = now - s.get("last_heartbeat_ts", 0) > STALE_SECS
        if stale:
            continue
        active = [c for c in s.get("claims", []) if c.get("status") == "active"]
        if not active:
            continue
        for c in active:
            hhmm = time.strftime("%H:%M", time.localtime(c.get("started_ts", now)))
            proj = c.get("project") or "-"
            lines.append(f"{sid} :: \"{c['objective']}\" [{proj}] since {hhmm}")
    return "\n".join(lines) if lines else "(no active claims)"


if __name__ == "__main__":
    print(render_list())
