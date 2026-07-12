# Remember

Snapshot the current session into persistent, recallable memory.

## Arguments

`$ARGUMENTS` — optional label or keywords describing what to remember (e.g., "drilling outreach campaign", "network audit tools"). If blank, auto-generate from context.

## Instructions

Create a **session snapshot** — a compact, AI-readable summary of the current conversation that can be recalled in future sessions.

### Step 1: Analyze Current Session

Scan the full conversation and extract:

1. **Label**: Short title (from $ARGUMENTS if provided, otherwise infer)
2. **Date**: Today's date
3. **What we did**: Bullet list of actions taken, in order
4. **Tools & techniques used**: Commands, scripts, APIs, AppleScript, MCP tools, etc.
5. **Files created or modified**: Full paths
6. **Key decisions & reasoning**: Why we chose approach X over Y
7. **Contacts / entities involved**: People, companies, IPs, services — anything that might be referenced later
8. **Current state**: Where things stand right now (paused, complete, blocked, etc.)
9. **Continuation plan**: What to do next if picking this back up
10. **Keywords**: 10-15 searchable terms for future recall

### Step 2: Write the Snapshot

Save to: `~/.claude/projects/-Users-morgan/memory/snapshots/<date>_<slugified-label>.md`

Use this format:

```markdown
---
label: <short title>
date: <YYYY-MM-DD>
keywords: [keyword1, keyword2, ...]
status: <complete|paused|in-progress|blocked>
related_files: [/path/to/file1, /path/to/file2]
---

## What We Did
- <action 1>
- <action 2>

## Tools & Techniques
- <tool/technique 1>
- <tool/technique 2>

## Files Touched
- `/path/to/file` — created/modified, what it contains

## Key Decisions
- <decision and why>

## Entities
- <person, company, IP, service — with context>

## Current State
<where things stand>

## Next Steps
<what to do if resuming>
```

### Step 3: Update the Snapshot Index

Append an entry to `~/.claude/projects/-Users-morgan/memory/snapshots/INDEX.md`:

```
- [<date>] **<label>** — <one-line summary> → `<filename>`
```

If `INDEX.md` doesn't exist, create it with a header:
```markdown
# Session Snapshots Index
Searchable index of remembered sessions. Use keywords to find relevant past work.

```

### Step 4: Confirm

Tell the user:
- What was saved and where
- The keywords assigned (so they know what to say to recall it)
- Remind them they can say "recall <keywords>" in any future session to pull it up

## Rules

- Keep snapshots **compact** — AI-readable, not human prose. Bullet points, not paragraphs.
- **No sensitive data** (passwords, API keys, tokens) in snapshots
- If a snapshot with a similar label already exists, **update it** rather than creating a duplicate
- Maximum snapshot size: ~150 lines
- Always include enough context that a future Claude session can understand the work without reading the original conversation
