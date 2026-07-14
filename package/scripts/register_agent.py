#!/usr/bin/env python3
"""
register_agent.py — install a NEW sub-agent into the live pool + git mirror and
commit/push it to github.com/fleetops/agents.

Usage:
  register_agent.py <path-to-new-agent.md>

This is a thin wrapper over agent_sync.py's `register` command. BEFORE registering
it GUARANTEES the standard self-evolution (KB) capability:
  1. validates the agent has a `name:` in frontmatter,
  2. if the .md lacks a self-evolution section, INJECTS the standard block
     (Self-evolution (KB) section + workflow line + output-contract line),
  3. creates the agent's KB at ~/.claude/agents/kb/<name>-KB.md (idempotent),
  4. writes it to BOTH ~/.claude/agents/ (live pool) and ~/projects/agents/ (mirror),
  5. git add + commit + push (best-effort; commits locally if push fails),
  6. keeps the debounce manifest in lockstep so the Stop hook won't re-fire.

Self-evolution is DEFAULT for every agent — Morgan never has to ask for it.
The KB content is gitignored (kb/ excluded from the agents repo); only the .md syncs.
"""
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import self_evolve  # noqa: E402
import agent_identity  # noqa: E402
import chain_of_command  # noqa: E402
import output_standard  # noqa: E402

SYNC = Path.home() / ".claude" / "scripts" / "agent_sync.py"

# --- Auto-pin heuristic ------------------------------------------------------
# New agents self-pin a `model:` tier at creation so they never silently inherit
# METATRON's Opus (cost leak). Hand-overridable: only stamps when the .md has NO
# `model:` line. Precedence on keyword conflict = opus > haiku > sonnet (never
# silently under-provision a judgment/legal/adversarial agent to haiku).
JUDGMENT_KW = (
    "orchestrat", "architecture", "legal", "case law", "strategy",
    "adversarial", "red team", "decompose",
)
MECHANICAL_KW = (
    "config", "settings", "plist", "profile", "adb", "ssh", "watchdog",
    "liveness", "scene", "send", "format", "serve", "quant", "torrent",
    "theme", "icon", "launcher", "routine query",
)


def default_model(description_and_triggers_text: str) -> str:
    """Pick a default model tier from an agent's description/triggers text.
    opus for judgment/adversarial/legal/orchestration; haiku for mechanical/
    config/dispatch; sonnet as the fallback (never blank)."""
    t = (description_and_triggers_text or "").lower()
    if any(k in t for k in JUDGMENT_KW):
        return "opus"
    if any(k in t for k in MECHANICAL_KW):
        return "haiku"
    return "sonnet"


def stamp_default_model(text: str, model: str) -> tuple[str, bool]:
    """Insert `model: <tier>` into the frontmatter after the `description:` line.
    No-op (idempotent) if any active `model:` line already exists — preserves a
    hand-authored pin. Returns (new_text, changed)."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return text, False
    close = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if close is None:
        return text, False
    fm = lines[1:close]
    if any(re.match(r"^model:\s*", ln) for ln in fm):
        return text, False  # already pinned by hand — leave it
    desc_idx = next((i for i, ln in enumerate(fm) if re.match(r"^description:\s*", ln)), None)
    ins = desc_idx + 1 if desc_idx is not None else len(fm)
    fm.insert(ins, f"model: {model}")
    return "\n".join(lines[:1] + fm + lines[close:]), True


def scaffold(src: Path, title: str | None = None) -> str:
    """Inject the self-evolution block + employee identity (if missing) and create
    the KB. Returns the agent name. Edits `src` in place so the registered version
    already carries both."""
    text = src.read_text(encoding="utf-8")
    m = re.search(r"^name:\s*(.+)$", text, re.MULTILINE)
    name = (m.group(1).strip().strip("'\"") if m else src.stem)
    # Auto-pin a model tier if the agent has no explicit `model:` (hand-overridable).
    dm = re.search(r"^description:\s*(.+)$", text, re.MULTILINE)
    text, model_changed = stamp_default_model(text, default_model(dm.group(1) if dm else text))
    new_text, changed = self_evolve.inject_block(text, name)
    # Every agent is an employee: assign a pool callsign + job title and stamp it in.
    new_text, id_changed = agent_identity.inject_identity(new_text, name, title)
    # Every agent reports to METATRON (HMFIC). Stamp the canonical Chain of Command
    # block (single source of truth in chain_of_command.py). Idempotent.
    new_text, coc_changed = chain_of_command.inject_coc(new_text, name)
    # Every agent ships production-grade work, not off-the-cuff drafts. Stamp the
    # canonical Output Standard block (single source of truth in output_standard.py)
    # right after Chain of Command. Idempotent.
    new_text, os_changed = output_standard.inject_os(new_text)
    if changed or id_changed or coc_changed or os_changed or model_changed:
        src.write_text(new_text, encoding="utf-8")
    ident = agent_identity.assign(name, title)
    print(f"scaffolded {src.name}: self-evolution {'+' if changed else '(present)'}, "
          f"model {'+pinned ' + default_model(dm.group(1) if dm else text) if model_changed else '(present)'}, "
          f"chain-of-command {'+' if coc_changed else '(present)'}, "
          f"output-standard {'+' if os_changed else '(present)'}, "
          f"identity {ident['name']} — {ident['title']}")
    kb = self_evolve.ensure_kb(name)
    print(f"KB ready: {kb}")
    return name


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: register_agent.py <path-to-agent.md> [job title]", file=sys.stderr)
        sys.exit(2)
    src = Path(sys.argv[1]).expanduser().resolve()
    if not src.exists() or src.suffix != ".md":
        print(f"error: {src} is not an existing .md file", file=sys.stderr)
        sys.exit(2)
    title = sys.argv[2] if len(sys.argv) > 2 else None
    scaffold(src, title)
    sys.exit(subprocess.run(["python3", str(SYNC), "register", str(src)]).returncode)
