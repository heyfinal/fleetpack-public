---
name: agent-pool
description: Inspect and manage Morgan's Claude Code sub-agent pool. Lists the installed agents (name + lane), documents how to create and register a new agent, and exposes the register/sync tooling that mirrors agents to the github.com/fleetops/agents repo and auto-syncs changes. Use when asked to list available agents, see the agent roster, create/add/register a new sub-agent, or sync agents to GitHub.
---

# Agent Pool

Morgan's sub-agents live in two places that are kept in lockstep:

- **Live pool** `~/.claude/agents/*.md` — what Claude Code actually reads and runs (authoritative).
- **Git mirror** `~/projects/agents/*.md` — backed by `origin = https://github.com/fleetops/agents.git`.

A SessionStart hook injects a compact roster into every new session, and a Stop
hook auto-mirrors + commits + pushes any changed agent to GitHub (debounced by a
content-hash manifest, so it only fires when an agent file truly changed).

## List the current pool

```
python3 ~/.claude/scripts/agent_sync.py list      # human-formatted, full descriptions
python3 ~/.claude/scripts/agent_sync.py roster    # compact one-liner roster (what SessionStart injects)
```

Each entry is parsed from the agent's `name:` + `description:` frontmatter.

## Every agent self-evolves by DEFAULT (you never add this by hand)

ALL agents carry a standard **self-evolution (KB)** capability — it is scaffolded
automatically at registration, so a newly-created agent inherits it with zero extra
work. The standard contract (modeled on `print-forge` / `android-pwn`):

1. At task START — READ the agent's KB; prefer KB-proven methods over generic ones.
2. After EACH engagement — APPEND a dated one-line lesson to the KB "Lessons log"
   (what worked / failed / new tool versions / new facts / new traps); update
   matrices on newer observations; prune/merge disproven or duplicate entries.
3. The KB is the agent's authoritative memory — it outranks generic knowledge.

This is enforced by `self_evolve.py` (the single source of truth for the block +
KB scaffolding). `register_agent.py` calls it before every registration, and
`agent_sync.py register` calls it too (so the guarantee holds even if the wrapper
is bypassed). Both are idempotent — re-registering never duplicates the section.

**KB location convention:**
- Canonical, always-present, machine-local: `~/.claude/agents/kb/<name>-KB.md`.
- Agents with a richer external KB (`/Volumes/storage/knowledge/<name>/KB.md` —
  e.g. `android-pwn`, `jailbreak`) keep it as PRIMARY; the local path is a stable
  symlink/fallback (see `STORAGE_KB` in `self_evolve.py`). `print-forge`'s local
  path symlinks to `~/3dprint/print-forge/KNOWLEDGE.md`.
- **KB content NEVER syncs to GitHub** — `kb/` + `*-KB.md` + `KNOWLEDGE.md` are
  gitignored in `~/projects/agents`. Only the agent `.md` files sync.

Backfill all live agents at once (idempotent):

```
python3 ~/.claude/scripts/self_evolve.py            # inject block + create KB for every pool agent
python3 ~/.claude/scripts/self_evolve.py <file.md>  # one agent
```

## Create a new agent (workflow)

1. Author `~/somewhere/<agent-name>.md`. Frontmatter must contain ONLY valid keys:
   `name`, `description` (required) and optional `tools`, `model`, `color`.
   Do NOT add invalid keys (`triggers:`, `invoke:`, `skills:`, `type:`) — Claude
   Code silently fails to load/route them.
2. Lead the `description` with the proactive routing phrase so the main loop
   auto-delegates, e.g.
   `Use PROACTIVELY and automatically — do not wait to be asked — for <lane>; triggers: <keywords>.`
   (You do NOT need to write a self-evolution section — registration scaffolds it.)
3. Register it (scaffolds self-evolution + KB, installs to BOTH dirs + commits + pushes):

```
python3 ~/.claude/scripts/register_agent.py ~/somewhere/<agent-name>.md
```

`register_agent.py` validates the frontmatter has a `name`, **injects the standard
self-evolution block if missing and creates `~/.claude/agents/kb/<name>-KB.md`**,
writes the file into `~/.claude/agents/` and `~/projects/agents/`, then
`git add + commit + push` to origin. If push fails (offline / no auth) it commits
locally and reports — it never hard-fails. The debounce manifest is updated so the
Stop hook won't re-commit the same change.

## Auto-sync (no action needed)

The Stop hook `~/.claude/hooks/agent_pool_sync_stop.py` runs `agent_sync.py sync`
after each turn. It compares `~/.claude/agents` against a content-hash manifest
(`~/.claude/state/agent_pool_manifest.json`); only when an agent file actually
changed does it mirror the change to `~/projects/agents` and commit+push with a
`agent-pool: sync <names> (auto)` message. Push uses gh's keyring token (the
`GH_TOKEN` env var on this box is stale and is deliberately ignored).

Manual one-shot sync / push:

```
python3 ~/.claude/scripts/agent_sync.py sync-verbose   # mirror+commit+push if changed, print result
python3 ~/.claude/scripts/agent_sync.py push           # force commit+push of current mirror
```

## Files

- `~/.claude/scripts/agent_sync.py` — core: parse / manifest / mirror / git push
- `~/.claude/scripts/register_agent.py` — register a new agent (scaffolds self-evolution first)
- `~/.claude/scripts/self_evolve.py` — single source of truth for the self-evolution (KB) block + KB scaffolding; CLI backfills the whole pool
- `~/.claude/agents/kb/<name>-KB.md` — per-agent knowledge base (machine-local; gitignored, never pushed)
- `~/.claude/hooks/agent_pool_sync_stop.py` — Stop hook (auto-sync, debounced)
- `~/.claude/hooks/agent_pool_roster_session_start.py` — SessionStart hook (roster injection)
- `~/.claude/state/agent_pool_manifest.json` — debounce manifest
- `~/.claude/state/agent_sync.log` — sync/push audit log

## Limitations

- Pushes are best-effort; on auth/offline failure the change is committed locally
  and the next successful sync (or `push`) ships it. Check `agent_sync.log`.
- Deletions are never mirrored as deletes — an agent removed from the live pool
  is NOT auto-removed from the repo (safety: no silent agent loss). Remove from
  the repo by hand if intended.
