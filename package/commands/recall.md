# Recall

Search and load past session snapshots from memory.

## Arguments

`$ARGUMENTS` — keywords, date, or label to search for (e.g., "drilling outreach", "network audit", "2026-03-24", "corva"). If blank, show the full index.

## Instructions

### If no arguments provided:
Read and display `~/.claude/projects/-Users-morgan/memory/snapshots/INDEX.md` to show all remembered sessions.

### If arguments provided:

1. **Read the index**: `~/.claude/projects/-Users-morgan/memory/snapshots/INDEX.md`
2. **Search snapshots**: Use Grep to search snapshot files for matching keywords:
   ```
   grep -rl "<keywords>" ~/.claude/projects/-Users-morgan/memory/snapshots/
   ```
3. **Load matching snapshots**: Read the best-matching snapshot file(s)
4. **Present to user**: Summarize what was found in a concise format:
   - Session label and date
   - What was done
   - Current state
   - Next steps (if any)
5. **Load into context**: Keep the snapshot data in working memory so the user can reference it naturally (e.g., "continue where we left off", "who did we email?", "what tools did we use?")

### Search priority:
1. Exact label match
2. Keyword match in frontmatter `keywords` array
3. Full-text search across snapshot content
4. Date match

### If no matches found:
- Also check `~/.claude/projects/-Users-morgan/memory/` for non-snapshot memory files that might be relevant
- Also check `~/AI/.claude/.conversations/` using the recall script: `python3 ~/.claude/hooks/recall.py "<keywords>"`
- Tell the user what was searched and suggest alternative keywords

## Rules
- Always show the source file path so the user can read the full snapshot if needed
- If multiple snapshots match, list them all and ask which one to load
- Keep the recall output concise — the user wants answers, not the whole file
