#!/usr/bin/env python3
"""project_debrief.py — Fleet After-Action Review (AAR) system.

Fires twice per project: --phase beta (first beta) and --phase final (completion).
For each involved agent it records challenge -> root_cause -> solution -> prevention_rule,
appends a compact block to that agent's KB (so it never repeats the mistake), writes a
consolidated project AAR, and marks projects.json debriefs[phase] done.

Entry sourcing (cheapest-first, per Morgan's no-metered-tokens rule):
  1. METATRON-supplied entries via --entries FILE or stdin  (override, always wins)
  2. --auto-report -> FREE local draft from iMac Ollama (http://192.0.2.230:11434)
     falling back to DeepSeek/Gemini free tiers if configured. NEVER metered claude calls.
Missing entries are noted in the AAR, never written as filler into a KB.

Stdlib only — no deps to install.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HOME = Path.home()
AGENTS_DIR = HOME / ".claude" / "agents"
PROJECTS_JSON = AGENTS_DIR / "projects.json"
KB_DIR = AGENTS_DIR / "kb"
DEBRIEFS_DIR = AGENTS_DIR / "debriefs"
SELF = Path(__file__).resolve()

OLLAMA_URL = os.environ.get("DEBRIEF_OLLAMA_URL", "http://192.0.2.230:11434")
OLLAMA_MODEL = os.environ.get("DEBRIEF_OLLAMA_MODEL", "llama3.2:3b")

META_KEYS = {"default_lead", "keyword_to_lead", "projects", "org_structure"}
FIELDS = ("challenge", "root_cause", "solution", "prevention_rule")
KB_SECTION = "## Project Debrief"
KB_SECTION_HDR = (
    f"{KB_SECTION}\n"
    "<!-- After-Action Reviews. Newest first. One block per project+phase. "
    "Read before starting; do not repeat these. -->\n"
)


def today() -> str:
    return _dt.date.today().isoformat()


# ---------- projects.json helpers ----------

def load_projects() -> dict:
    return json.loads(PROJECTS_JSON.read_text())


def save_projects(data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(AGENTS_DIR), suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, PROJECTS_JSON)


def find_project(data: dict, code: str):
    """Return the mutable project dict for CODE, searching top-level and projects{}."""
    code = code.upper()
    if code in data.get("projects", {}):
        return data["projects"][code]
    if code in data and code not in META_KEYS and isinstance(data[code], dict):
        return data[code]
    return None


def ensure_debrief_schema(proj: dict) -> dict:
    proj.setdefault("agents_involved", [])
    d = proj.setdefault("debriefs", {})
    for ph in ("beta", "final"):
        d.setdefault(ph, {"done": False})
    return proj


def register_involved(proj: dict, lane: str) -> bool:
    ensure_debrief_schema(proj)
    lane = lane.strip()
    if lane and lane not in proj["agents_involved"]:
        proj["agents_involved"].append(lane)
        return True
    return False


def involved_lanes(proj: dict, extra: list[str] | None) -> list[str]:
    ensure_debrief_schema(proj)
    lanes = list(proj["agents_involved"])
    lead = proj.get("lead_lane")
    if lead:
        lanes.append(lead)
    if extra:
        lanes.extend(extra)
    seen, out = set(), []
    for l in lanes:
        l = (l or "").strip()
        if l and l not in seen:
            seen.add(l)
            out.append(l)
    return out


# ---------- entry sourcing ----------

def normalize_entries(raw) -> dict:
    """Accept {lane: {..}} or [{agent, ..}] -> {lane: {fields}}."""
    out = {}
    items = raw.items() if isinstance(raw, dict) else (
        (e.get("agent") or e.get("lane"), e) for e in raw
    )
    for lane, e in items:
        if not lane:
            continue
        out[lane] = {k: (e.get(k) or "").strip() for k in FIELDS}
    return out


def load_supplied(entries_arg: str | None) -> dict:
    # Only read stdin when explicitly asked (--entries -). Never read stdin
    # implicitly: a non-tty-but-empty stdin (cron/subagent shells) would block.
    if not entries_arg:
        return {}
    text = sys.stdin.read() if entries_arg == "-" else Path(entries_arg).read_text()
    text = text.strip()
    return normalize_entries(json.loads(text)) if text else {}


def _parse_pain(after_tags: str) -> tuple[str, str, str]:
    segs = [s.strip() for s in re.split(r"→|->", after_tags) if s.strip()]
    issue = segs[0] if segs else ""
    fix = segs[1] if len(segs) > 1 else ""
    rule = segs[2] if len(segs) > 2 else ""
    rule = re.sub(r"^(prevent(ion)?|rule)\s*:\s*", "", rule, flags=re.I).strip()
    return issue, fix, rule


def _harvest_pain_lines(lane: str, code: str, want_xagent: bool) -> list[tuple[str, str, str]]:
    """Pull point-of-pain micro-entries for CODE from a lane's KB.
    want_xagent=False -> agent-silo lines (exclude [XAGENT]); True -> only [XAGENT]."""
    kb = KB_DIR / f"{lane}-KB.md"
    if not kb.exists():
        return []
    code_tag = f"[{code}]".lower()
    out, seen = [], set()
    for line in kb.read_text().splitlines():
        u = line.upper()
        if "[PAIN]" not in u or code_tag not in line.lower():
            continue
        is_x = "[XAGENT]" in u
        if is_x != want_xagent:
            continue
        after = line[line.rindex("]") + 1:] if "]" in line else line
        i, f, r = _parse_pain(after)
        key = i.lower()
        if (i or f or r) and key not in seen:
            seen.add(key)
            out.append((i, f, r))
    return out


def _triples_to_entry(triples: list[tuple[str, str, str]], root: str = "") -> dict | None:
    if not triples:
        return None
    return {
        "challenge": "; ".join(t[0] for t in triples if t[0]),
        "root_cause": root,
        "solution": "; ".join(t[1] for t in triples if t[1]),
        "prevention_rule": "; ".join(t[2] for t in triples if t[2]),
    }


def harvest_inflight(lane: str, code: str) -> dict | None:
    """Synthesize an agent's AAR entry from its in-flight [PAIN] micro-entries."""
    return _triples_to_entry(
        _harvest_pain_lines(lane, code, want_xagent=False),
        root="captured in-flight at point-of-pain",
    )


def harvest_xagent(lanes: list[str], code: str) -> dict | None:
    """Collect cross-agent [XAGENT] pain entries across all involved lanes -> maestro."""
    triples = []
    for lane in lanes:
        triples += _harvest_pain_lines(lane, code, want_xagent=True)
    # dedupe by issue text across lanes
    seen, uniq = set(), []
    for t in triples:
        if t[0].lower() not in seen:
            seen.add(t[0].lower())
            uniq.append(t)
    return _triples_to_entry(uniq, root="cross-agent coordination")


def ollama_draft(lane: str, code: str, phase: str, goal: str) -> dict | None:
    prompt = (
        f"You are the '{lane}' engineer doing a {phase} after-action review of project "
        f"{code} ({goal}). Reply ONLY with compact JSON: "
        '{"challenge":"","root_cause":"","solution":"","prevention_rule":""}. '
        "One tight sentence each, from your lane's perspective. No prose outside JSON."
    )
    body = json.dumps({
        "model": OLLAMA_MODEL, "prompt": prompt, "stream": False,
        "format": "json", "options": {"temperature": 0.2},
    }).encode()
    try:
        req = urllib.request.Request(
            f"{OLLAMA_URL}/api/generate", data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=90) as r:
            resp = json.loads(r.read().decode())
        obj = json.loads(resp.get("response", "{}"))
        return {k: (obj.get(k) or "").strip() for k in FIELDS}
    except Exception as e:  # noqa: BLE001 — free path is best-effort
        print(f"  [ollama draft failed for {lane}: {e}]", file=sys.stderr)
        return None


def complete(entry: dict | None) -> bool:
    return bool(entry) and any(entry.get(k) for k in FIELDS)


# ---------- KB write ----------

BLOCK_RE = lambda code, phase: re.compile(  # noqa: E731
    rf"(?ms)^### {re.escape(code)} — {re.escape(phase)} \(.*?\)\n.*?(?=^### |\Z)"
)


def kb_block(code: str, phase: str, entry: dict) -> str:
    return (
        f"### {code} — {phase} ({today()})\n"
        f"- **Challenge:** {entry['challenge']}\n"
        f"- **Root cause:** {entry['root_cause']}\n"
        f"- **Solution:** {entry['solution']}\n"
        f"- **Prevention:** {entry['prevention_rule']}\n\n"
    )


def append_kb(lane: str, code: str, phase: str, entry: dict) -> Path:
    kb = KB_DIR / f"{lane}-KB.md"
    text = kb.read_text() if kb.exists() else f"# {lane} — Knowledge Base\n"
    block = kb_block(code, phase, entry)
    if KB_SECTION in text:
        idx = text.index(KB_SECTION)
        head = text[:idx].rstrip("\n")
        # body = everything after the section marker line (drop old hdr/comment lines)
        after = text[idx + len(KB_SECTION):]
        body = re.sub(r"\A[^\n]*\n(?:<!--.*?-->\n)?", "", after, count=1, flags=re.S)
        body = BLOCK_RE(code, phase).sub("", body).lstrip("\n")  # idempotent: drop prior same block
        text = f"{head}\n\n{KB_SECTION_HDR}\n{block}{body}"
    else:
        text = text.rstrip() + "\n\n" + KB_SECTION_HDR + "\n" + block
    kb.write_text(text)
    return kb


# ---------- AAR write ----------

_SRC_TAG = {"supplied": "", "in-flight": " _(from in-flight [PAIN] entries)_",
            "ollama": " _(free-model draft)_"}


def write_aar(code: str, phase: str, goal: str, results: dict, missing: list[str],
              sources: dict, xa: dict | None) -> Path:
    DEBRIEFS_DIR.mkdir(parents=True, exist_ok=True)
    path = DEBRIEFS_DIR / f"{code}-{phase}-{today()}.md"
    lines = [
        f"# AAR — {code} ({phase})  {today()}",
        f"**Goal:** {goal}",
        f"**Agents involved:** {', '.join(results) or '—'}",
        "",
        "## Per-agent findings",
    ]
    for lane, e in results.items():
        lines += [
            f"### {lane}{_SRC_TAG.get(sources.get(lane), '')}",
            f"- **Challenge:** {e['challenge']}",
            f"- **Root cause:** {e['root_cause']}",
            f"- **Solution:** {e['solution']}",
            f"- **Prevention:** {e['prevention_rule']}",
            "",
        ]
    if complete(xa):
        lines += [
            "## Cross-agent / orchestration (→ maestro-KB)",
            f"- **Challenge:** {xa['challenge']}",
            f"- **Solution:** {xa['solution']}",
            f"- **Prevention:** {xa['prevention_rule']}",
            "",
        ]
    lines += ["## What to do differently next time"]
    prevs = [f"- ({l}) {r['prevention_rule']}" for l, r in results.items() if r["prevention_rule"]]
    if complete(xa) and xa.get("prevention_rule"):
        prevs.append(f"- (orchestration) {xa['prevention_rule']}")
    lines += prevs or ["- (none recorded)"]
    if missing:
        lines += ["", f"> Missing entries (no KB write): {', '.join(missing)}"]
    lines.append("")
    path.write_text("\n".join(lines))
    return path


# ---------- commands ----------

def cmd_run(args) -> int:
    data = load_projects()
    code = args.project.upper()
    proj = find_project(data, code)
    if proj is None:
        print(f"ERROR: project {code} not found in {PROJECTS_JSON}", file=sys.stderr)
        return 2
    ensure_debrief_schema(proj)
    goal = proj.get("goal", "")
    extra = [a.strip() for a in args.agents.split(",")] if args.agents else None
    lanes = involved_lanes(proj, extra)
    if not lanes:
        print(f"ERROR: no involved agents for {code} (pass --agents or set agents_involved)", file=sys.stderr)
        return 2

    supplied = load_supplied(args.entries)
    # Sourcing order (cheapest/best-signal first):
    #   1. METATRON-supplied --entries (override)
    #   2. In-flight [PAIN] micro-entries harvested from the agent's own KB (preferred)
    #   3. --auto-report -> FREE local Ollama reconstruction (fallback only)
    results, missing, sources = {}, [], {}
    for lane in lanes:
        entry = supplied.get(lane)
        src = "supplied"
        if not complete(entry):
            entry = harvest_inflight(lane, code)
            src = "in-flight"
        if not complete(entry) and args.auto_report:
            entry = ollama_draft(lane, code, args.phase, goal)
            src = "ollama"
        if complete(entry):
            results[lane] = entry
            sources[lane] = src
            append_kb(lane, code, args.phase, entry)
        else:
            missing.append(lane)

    if not results:
        print("ERROR: no entries collected (add in-flight [PAIN] KB entries, supply --entries, or --auto-report)", file=sys.stderr)
        return 3

    # Cross-agent / orchestration findings -> METATRON's KB (not each silo).
    # Supplied 'orchestration' key overrides; else harvest [XAGENT] pain lines.
    xa = None
    for k in ("orchestration", "maestro", "cross-agent", "xagent"):
        if complete(supplied.get(k)):
            xa = supplied[k]
            break
    if not complete(xa):
        xa = harvest_xagent(lanes, code)
    if complete(xa):
        append_kb("maestro", code, args.phase, xa)

    aar = write_aar(code, args.phase, goal, results, missing, sources, xa)
    proj["debriefs"][args.phase] = {"done": True, "date": today(), "aar_file": str(aar)}
    for lane in results:
        register_involved(proj, lane)
    save_projects(data)

    drafted = [l for l, s in sources.items() if s == "ollama"]
    inflight = [l for l, s in sources.items() if s == "in-flight"]
    print(f"AAR written: {aar}")
    print(f"KB updated for: {', '.join(results)}")
    if inflight:
        print(f"Synthesized from in-flight [PAIN] entries: {', '.join(inflight)}")
    if drafted:
        print(f"Free-model drafted (Ollama {OLLAMA_MODEL}): {', '.join(drafted)}")
    if complete(xa):
        print("Cross-agent findings promoted to maestro-KB.")
    if missing:
        print(f"Missing (no entry, skipped KB): {', '.join(missing)}")
    return 0


def cmd_register(args) -> int:
    data = load_projects()
    proj = find_project(data, args.project.upper())
    if proj is None:
        print(f"ERROR: project {args.project} not found", file=sys.stderr)
        return 2
    changed = any(register_involved(proj, l.strip()) for l in args.register_agent.split(","))
    save_projects(data)
    print("registered" if changed else "already present")
    return 0


def cmd_list(_args) -> int:
    data = load_projects()
    rows = []
    for code, proj in list(data.get("projects", {}).items()) + [
        (k, v) for k, v in data.items() if k not in META_KEYS and isinstance(v, dict) and "goal" in v
    ]:
        d = proj.get("debriefs", {})
        b = "✓" if d.get("beta", {}).get("done") else "·"
        f = "✓" if d.get("final", {}).get("done") else "·"
        ag = ",".join(proj.get("agents_involved", [])) or "—"
        rows.append(f"  {code:<12} beta[{b}] final[{f}]  involved: {ag}")
    print("Project debrief status:")
    print("\n".join(rows) or "  (no projects)")
    return 0


def cmd_uninstall(_args) -> int:
    if SELF.exists():
        SELF.unlink()
        print(f"removed {SELF}")
    print("KBs, AARs, and projects.json left intact.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Fleet After-Action Review (AAR) system")
    p.add_argument("--project")
    p.add_argument("--phase", choices=["beta", "final"])
    p.add_argument("--agents", help="comma lanes; else read agents_involved + lead")
    p.add_argument("--entries", help="JSON file of METATRON-supplied entries, or '-' for stdin")
    p.add_argument("--auto-report", action="store_true",
                   help="draft missing entries from FREE iMac Ollama (never metered claude)")
    p.add_argument("--register-agent", help="add lane(s) to agents_involved (needs --project)")
    p.add_argument("--list", action="store_true")
    p.add_argument("--uninstall", action="store_true")
    a = p.parse_args()

    if a.uninstall:
        return cmd_uninstall(a)
    if a.list:
        return cmd_list(a)
    if a.register_agent:
        if not a.project:
            p.error("--register-agent needs --project")
        return cmd_register(a)
    if a.project and a.phase:
        return cmd_run(a)
    p.error("need --project and --phase (or --list / --register-agent / --uninstall)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
