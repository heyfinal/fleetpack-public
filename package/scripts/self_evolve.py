#!/usr/bin/env python3
"""
self_evolve.py — single source of truth for the STANDARD self-evolution (KB)
capability that every one of Morgan's sub-agents carries by default.

What "self-evolution" means (standardized, modeled on print-forge / android-pwn):
  1. At task START: READ the agent's KB file; prefer KB-proven methods over generic.
  2. After EACH engagement: APPEND a dated one-line lesson to the KB Lessons log
     (what worked / failed / new tool versions / new facts / new traps); update
     matrices on newer observations; prune/merge disproven or duplicate entries.
  3. The KB is the agent's authoritative memory — it outranks generic knowledge.

KB location convention (robust, consistent):
  Canonical, always-present, machine-local:  ~/.claude/agents/kb/<name>-KB.md
  Agents that already seed a richer KB on external storage
  (/Volumes/storage/knowledge/<name>/...) keep it as PRIMARY; the local path is a
  stable reference / fallback (symlink when the storage path exists & is a file).

KB *content* is machine-specific + may hold sensitive recon → it is NEVER pushed
to the public agents repo (kb/ is gitignored in ~/projects/agents).

Public API (imported by register_agent.py and the migration runner):
  has_self_evolution(text)            -> bool
  inject_block(text, name)            -> (new_text, changed: bool)
  ensure_kb(name, purpose="")         -> Path   (creates local KB if absent)
  STORAGE_KB                          -> dict of name -> storage KB path (primary)

Idempotent: re-running never duplicates the section, the workflow line, the
output-contract line, or the KB file.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
KB_DIR = HOME / ".claude" / "agents" / "kb"

# Sentinel the injector and detector agree on. Presence == agent already evolves.
MARKER = "## Self-evolution (KB)"
# Legacy/equivalent markers in the 3 hand-authored reference agents — treat as
# "already has it" so we never double-inject.
LEGACY_MARKERS = (
    "## Self-evolution (KB)",
    "## SELF-EVOLUTION KB",
    "## Self-evolution protocol",
    "## KNOWLEDGE BASE (READ FIRST",
    "Self-evolves via a knowledge base",
)

# Agents whose PRIMARY KB lives on external storage (keep as-is; local path is a
# stable symlink/fallback). Maps agent-name -> primary storage KB file.
STORAGE_KB = {
    "android-pwn": Path("/Volumes/storage/knowledge/android-pwn/KB.md"),
    "jailbreak": Path("/Volumes/storage/knowledge/jailbreak/KB.md"),
}


def kb_local(name: str) -> Path:
    return KB_DIR / f"{name}-KB.md"


def kb_ref_line(name: str) -> str:
    """The KB reference clause used inside the injected section, picking the
    right primary path (storage-primary agents get both, local-only get local)."""
    local = f"`~/.claude/agents/kb/{name}-KB.md`"
    if name in STORAGE_KB:
        prim = f"`{STORAGE_KB[name]}`"
        return (f"- **KB (memory):** {prim} (primary) with stable fallback {local}. "
                f"**READ it at task START**; prefer KB-proven methods over generic ones.")
    return (f"- **KB (memory):** {local}. **READ it at task START**; prefer "
            f"KB-proven methods over generic ones — the KB outranks generic knowledge.")


def keyring_ref_line(name: str) -> str:
    """The per-agent credential-keyring clause. Every agent owns exactly one
    keyring file for individual accountability — never a shared 'secrets' file."""
    path = f"`~/.claude/agents/.hstore/{name}.hlog`"
    return (f"- **Credential keyring:** store any credential/key/token you need for YOUR duties "
            f"in your OWN keyring at {path} (`KEY=VALUE`, one per line, chmod 600 — "
            f"use `~/.claude/scripts/keyring.py get/set/list {name} ...` or edit directly). "
            f"You are individually accountable for it. Read it at task start; append the instant "
            f"you acquire a new credential. NEVER commit it, NEVER echo/print its contents in "
            f"reports/logs/chat, NEVER sync it to another machine or METATRON window — it is "
            f"machine-local and gitignored by design.")


def block(name: str) -> str:
    return f"""{MARKER}
{kb_ref_line(name)}
- **After EVERY engagement, APPEND** one dated line to the KB "Lessons log" (newest first): what worked / what failed / new tool versions / new facts / new traps. Update any matrices/tables on newer observations; prune or merge disproven/duplicate entries. One line per entry — no bloat.
- **Point-of-pain capture (in-flight — do NOT wait for the end):** the moment you had to REVISE or WORK AROUND something to reach success, immediately append a dated micro-entry to the Lessons log in this exact shape: `- YYYY-MM-DD [PAIN][<PROJECT>] <issue> → <workaround/fix> → prevent: <rule>` (include the project code in `[...]` if known). This stops the same trap recurring mid-task and in parallel live sessions, and the project debrief harvests these first.
- **Scope routing:** agent-specific lessons stay in THIS KB. If the lesson is about CROSS-AGENT coordination / handoff / routing / orchestration, ALSO tag the micro-entry `[XAGENT]` — the project debrief promotes those to the orchestrator's KB (`maestro-KB.md`) so METATRON learns coordination failures, not just each silo.
- **Tool empowerment (build your own shovels):** You are EMPOWERED and EXPECTED to gather, install, or BUILD any tool/script/data-source/access you need to do your job efficiently — proactively, without asking permission for routine tooling. Don't limp along the slow/manual way when a better tool exists or could be built. When you build or discover a tool, LOG it to your KB (with how to invoke it) so it becomes permanent arsenal for every future session in your lane. Prefer the EFFICIENT, authoritative method — right tool, resource-smart, correct and complete the first time — never brute force or a fast-but-half-assed shortcut. Speed is a byproduct of doing it right, not the goal. And if you lack a tool/data/access you need — or a guardrail, permission limit, or unclear prompt is blocking you from doing the job right — SPEAK UP and name the missing shovel; never silently limp along the slow way, ship a degraded result, or fail quietly. The orchestrator will provision the tool or clear the block.
{keyring_ref_line(name)}
- The KB is authoritative ground truth for this fleet/domain; when it conflicts with generic knowledge, the KB wins.
"""


WORKFLOW_LINE = (
    "- **Evolve the KB.** READ it before starting; APPEND a dated one-line lesson "
    "after finishing (see Self-evolution (KB) section). This is a hard step, not optional."
)
OUTPUT_LINE = (
    "- **KB updated:** end every engagement by appending a dated lesson to the KB "
    "Lessons log (or note explicitly that nothing new was learned)."
)


def has_self_evolution(text: str) -> bool:
    return any(m in text for m in LEGACY_MARKERS)


def _split_frontmatter(text: str) -> tuple[str, str]:
    """Return (frontmatter_incl_fences, body). Body is everything after the
    closing '---'. If no frontmatter, frontmatter='' and body=text."""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            close = text.find("\n", end + 1)
            close = close if close != -1 else len(text)
            return text[: close + 1], text[close + 1 :]
    return "", text


# Section headers (case-insensitive) that the OUTPUT-contract line should attach
# to, and before which the Self-evolution section is inserted.
_OUTPUT_HEADERS = (
    "## output contract",
    "## output contract — always use this exact shape",
    "## default output format",
    "## how to respond",
)
# Headers we should insert the Self-evolution section BEFORE (output or anti-pattern
# style closers), so it lands near the end but above the closers.
_INSERT_BEFORE = _OUTPUT_HEADERS + (
    "## anti-patterns",
    "## anti-patterns to refuse",
    "## don't",
    "## how to wrap up a session",
)
_WORKFLOW_HEADERS = ("## workflow", "## workflow when invoked", "## problem-solving framework")


def _find_header(lines: list[str], headers: tuple[str, ...]) -> int:
    for i, ln in enumerate(lines):
        if ln.strip().lower() in headers:
            return i
    return -1


def _next_header_after(lines: list[str], start: int) -> int:
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("## "):
            return i
    return len(lines)


def _replace_canonical_section(text: str, name: str) -> str:
    """Replace the canonical MARKER section (marker line .. next '## ' header)
    with the current block(). Used to REFRESH existing agents idempotently."""
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if ln.strip() == MARKER), -1)
    if start == -1:
        return text
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    fresh = block(name).rstrip("\n").split("\n")
    # keep exactly one blank line before the next header (if any)
    tail = [""] if end < len(lines) else []
    lines[start:end] = fresh + tail
    return "\n".join(lines)


def inject_block(text: str, name: str) -> tuple[str, bool]:
    """Idempotent upsert of the Self-evolution section (+ workflow / output-contract
    lines) into an agent body. Returns (new_text, changed).

    - Canonical MARKER present -> REFRESH it to the current block() text.
    - Only a legacy/hand-authored marker present -> leave untouched.
    - No marker -> full inject."""
    if MARKER in text:
        new = _replace_canonical_section(text, name)
        return new, (new != text)
    if has_self_evolution(text):
        return text, False

    fm, body = _split_frontmatter(text)
    lines = body.split("\n")

    # 1) Add output-contract line under the output-contract header (if present).
    oh = _find_header(lines, _OUTPUT_HEADERS)
    if oh != -1:
        nxt = _next_header_after(lines, oh)
        # insert just before the next header (end of the output section)
        ins = nxt
        # trim trailing blank lines inside the section
        while ins - 1 > oh and lines[ins - 1].strip() == "":
            ins -= 1
        if OUTPUT_LINE not in body:
            lines.insert(ins, OUTPUT_LINE)

    # 2) Add a workflow line under the workflow header (if present).
    wh = _find_header(lines, _WORKFLOW_HEADERS)
    if wh != -1:
        nxt = _next_header_after(lines, wh)
        ins = nxt
        while ins - 1 > wh and lines[ins - 1].strip() == "":
            ins -= 1
        if WORKFLOW_LINE not in "\n".join(lines):
            lines.insert(ins, WORKFLOW_LINE)

    # 3) Insert the Self-evolution section before the first closer header, else
    #    append at end.
    sec = block(name).rstrip("\n")
    ib = _find_header(lines, _INSERT_BEFORE)
    if ib != -1:
        # insert with a blank line padding
        lines[ib:ib] = [sec, ""]
    else:
        if lines and lines[-1].strip() != "":
            lines.append("")
        lines.append(sec)
        lines.append("")

    new_body = "\n".join(lines)
    return fm + new_body, True


def ensure_kb(name: str, purpose: str = "") -> Path:
    """Create the local KB file if it doesn't exist; if a storage-primary KB
    exists as a real file, symlink the local path to it (don't clobber content).
    Idempotent. Returns the local KB path."""
    KB_DIR.mkdir(parents=True, exist_ok=True)
    local = kb_local(name)

    # Storage-primary agents: make local a stable symlink to the storage KB when
    # that storage file actually exists; otherwise drop a local stub that points
    # at the storage path so the reference never dangles.
    if name in STORAGE_KB:
        storage = STORAGE_KB[name]
        if local.exists() or local.is_symlink():
            return local
        if storage.exists():
            try:
                local.symlink_to(storage)
                return local
            except OSError:
                pass  # cross-device / perms → fall through to stub
        local.write_text(_seed(name, purpose, storage_hint=storage))
        return local

    if local.exists():
        return local
    local.write_text(_seed(name, purpose))
    return local


def _seed(name: str, purpose: str, storage_hint: Path | None = None) -> str:
    today = time.strftime("%Y-%m-%d")
    hint = ""
    if storage_hint is not None:
        hint = (f"\n> PRIMARY KB is on external storage: `{storage_hint}` "
                f"(richer, mount-dependent). This local file is the stable "
                f"fallback — keep distilled lessons here too.\n")
    purpose_line = f"**Purpose:** {purpose}\n" if purpose else ""
    return f"""# {name} — Knowledge Base (calibrated truth)

{purpose_line}This KB is **{name}**'s memory. Read it at task START; it outranks generic
knowledge. After every engagement, append a dated one-line lesson below.
One-liners only — promote/merge over duplicate; delete what a later finding disproved.
{hint}
## Lessons log (newest first)
- {today} — KB created (bootstrap). No lessons logged yet; populate from real engagements.
"""


# --------------------------------------------------------------------------- #
# CLI: migrate one or all live-pool agents (idempotent)
# --------------------------------------------------------------------------- #
def _purpose_from(text: str) -> str:
    m = re.search(r"^description:\s*(.+)", text.split("\n---", 1)[0] if text.startswith("---") else "", re.MULTILINE)
    if not m:
        return ""
    d = re.sub(r"\s+", " ", m.group(1)).strip().strip("'\"")
    return d[:160]


def migrate_file(path: Path) -> dict:
    name = path.stem
    text = path.read_text(encoding="utf-8")
    # frontmatter name override
    m = re.search(r"^name:\s*(.+)$", text, re.MULTILINE)
    if m:
        name = m.group(1).strip().strip("'\"")
    had = has_self_evolution(text)
    new_text, changed = inject_block(text, name)
    if changed:
        path.write_text(new_text, encoding="utf-8")
    kb = ensure_kb(name, _purpose_from(text))
    return {"name": name, "had": had, "added": changed, "kb": str(kb)}


def main() -> int:
    import sys
    pool = HOME / ".claude" / "agents"
    args = sys.argv[1:]
    targets = [Path(a) for a in args] if args else sorted(pool.glob("*.md"))
    print(f"{'AGENT':<32} {'HAD':<5} {'ADDED':<6} KB")
    print("-" * 90)
    explicit = bool(args)
    for p in targets:
        # In whole-pool mode, only touch real agent files (frontmatter name+description);
        # skip planning docs / ROSTER / TODO that also live in the agents dir.
        if not explicit:
            head = p.read_text(encoding="utf-8")[:400]
            if not (head.startswith("---") and "name:" in head and "description:" in head):
                continue
        r = migrate_file(p)
        print(f"{r['name']:<32} {str(r['had']):<5} {str(r['added']):<6} {r['kb']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
