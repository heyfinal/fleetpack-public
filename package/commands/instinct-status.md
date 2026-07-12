# Instinct Status

Show the current state of the learning system.

## Instructions

Read the following files (silently skip any that don't exist yet):

1. **`~/.claude/learning/instincts.jsonl`** — curated behavioral instincts
2. **`~/.claude/learning/patterns.jsonl`** — DeepSeek-extracted session patterns
3. **`~/.claude/learning/observations.jsonl`** — raw tool usage fingerprints

## Output Format

```
## Learning System Status

### Instincts ([count] active)
| Instinct | Confidence | Category | Last Updated |
|----------|-----------|----------|--------------|
| [description] | [0.0-1.0] | [category] | [date] |

(Sorted by confidence descending. Show top 15.)

### Recent Patterns ([count] total)
Last 10 extracted patterns:
- [type]: [description] (from session on [date])

### Observations
- Total entries: [count]
- Date range: [earliest] → [latest]
- Top 5 tools by frequency:
  1. [tool]: [count] uses
  2. ...

### Health
- Observations file size: [size]
- Last pattern extraction: [date or "never"]
- Last evolution: [date or "never"]
```

If no learning data exists yet, report that and explain:
"The learning system is initialized but empty. Use tools normally — observations are logged automatically. After a few sessions, run `/evolve` to promote patterns to instincts."
