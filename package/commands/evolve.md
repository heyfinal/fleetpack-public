# Evolve

Analyze learning data and evolve instincts.

## Instructions

### Step 1: Load Data
Read these files (skip missing ones):
- `~/.claude/learning/observations.jsonl` — raw tool fingerprints
- `~/.claude/learning/patterns.jsonl` — extracted session patterns
- `~/.claude/learning/instincts.jsonl` — existing instincts (if any)

If both observations and patterns are empty, report "Not enough data to evolve. Use tools in a few more sessions first." and stop.

### Step 2: Analyze Patterns
Look for patterns that appear 3+ times or have strong signal:
- **tool_pattern**: Repeated tool sequences or preferences
- **error_resolution**: How errors were diagnosed and fixed
- **user_preference**: Workflow choices the user consistently makes
- **reusable_solution**: Approaches that worked well and could generalize

### Step 3: Score & Promote
For each candidate instinct:
- If it matches an existing instinct: bump confidence by +0.1 (cap at 1.0)
- If it's new and appears in 3+ patterns: create with confidence 0.3
- If it's new and appears in 2 patterns: create with confidence 0.2
- Apply weekly decay: reduce all existing instincts by 0.05 per week since last evolution
- Prune any instinct below 0.1 confidence

### Step 4: Write Results
Write the updated instincts to `~/.claude/learning/instincts.jsonl` (overwrite).

Each line is a JSON object:
```json
{"instinct": "description", "confidence": 0.5, "category": "tool_pattern|error_resolution|user_preference|reusable_solution", "created": "2026-03-03", "updated": "2026-03-03", "evidence_count": 3}
```

### Step 5: Report
```
## Evolution Report

### Promoted (new instincts)
- [instinct] — confidence: [score], evidence: [count]

### Reinforced (confidence increased)
- [instinct] — [old] → [new]

### Decayed
- [instinct] — [old] → [new]

### Pruned (removed, confidence < 0.1)
- [instinct] — was [score]

### Summary
- Active instincts: [count]
- Average confidence: [avg]
- Next evolution recommended after: [N] more sessions
```
