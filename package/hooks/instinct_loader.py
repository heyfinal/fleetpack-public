#!/usr/bin/env python3
"""SessionStart hook — inject learned instincts into context so Claude evolves.

Reads ~/.claude/learning/instincts.jsonl (built off-context by evolve_runner.py),
surfaces the top high-confidence instincts. This is the step that closes the
loop: without it, the learning system's output never reaches the model. Cheap —
a handful of one-line instincts, no file scanning.
"""
import json
import sys
from pathlib import Path

INST = Path.home() / ".claude" / "learning" / "instincts.jsonl"


def main() -> None:
    out = {"continue": True, "suppressOutput": True}
    try:
        insts = [json.loads(l) for l in INST.read_text().splitlines() if l.strip()]
    except Exception:
        sys.stdout.write(json.dumps(out) + "\n")
        return
    insts = sorted((i for i in insts if i.get("confidence", 0) >= 0.3),
                   key=lambda x: -x.get("confidence", 0))[:10]
    if insts:
        body = "\n".join(f"- ({i['confidence']:.1f}) {i['instinct']}" for i in insts)
        out["hookSpecificOutput"] = {
            "hookEventName": "SessionStart",
            "additionalContext": (
                "Learned instincts from your past sessions (confidence in parens; "
                "act on these unless the current task overrides):\n" + body),
        }
    sys.stdout.write(json.dumps(out) + "\n")


if __name__ == "__main__":
    main()
