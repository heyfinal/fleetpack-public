---
name: callsign-display
description: Per-project agent callsign shown in the OS terminal title bar and injected into session context.
---

# Callsign Display

Gives every Claude Code session a stable, per-PROJECT aviation/military callsign
(COBRA, RONIN, VIPER, ...) shown in the OS terminal title as `CALLSIGN — PROJECT`
and injected into context ("You are <CALLSIGN>") at session start.

## How it actually works (June 2026)

This is NOT a JS-module hook. Claude Code does not execute `beforeMessage`
JS modules — the old `hook.js` in this directory was a no-op and is retained
only as a historical stub (`hook.js.disabled`).

The real implementation is a command hook:

- Script: `~/.claude/scripts/project_callsign.py`
- Wired in `~/.claude/settings.json`:
  - `SessionStart` (all matchers) → `project_callsign.py session-start`
    emits `hookSpecificOutput.sessionTitle` (native CC title) +
    `additionalContext` ("You are <CALLSIGN>") and writes an OSC 2 escape.
  - `Stop` → `project_callsign.py stop` re-asserts the OSC 2 title after each
    turn so it stays pinned.
- `env.CLAUDE_CODE_DISABLE_TERMINAL_TITLE=1` stops CC overwriting the title.

## Storage

`~/.claude/callsigns.json`, keyed by project root (git toplevel, else cwd).
Callsign is `sha256(project_root) % wordlist` — deterministic and stable per
project. The legacy `~/.claude/callsign.json` (RONIN) was migrated once to
`/Users/morgan`.

## Manual override

```bash
# pin a callsign for the current project (cwd)
python3 ~/.claude/scripts/project_callsign.py set GHOST

# pin for an explicit project path (robust)
python3 ~/.claude/scripts/project_callsign.py set GHOST /Users/morgan/myproj

# show the callsign for a project
python3 ~/.claude/scripts/project_callsign.py show /Users/morgan/myproj
```

`manual: true` entries are never overwritten by the deterministic hash.

## Not to be confused with

The separate `callsign` Python package (`~/.local/share/callsign`, daemon +
registry.db) assigns per-SESSION friendly names for iMessage routing. That is
a different system; this skill does not touch it.
