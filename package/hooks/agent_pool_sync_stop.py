#!/usr/bin/env python3
"""
Stop hook: mirror any changed ~/.claude/agents/*.md into the git repo and
commit+push (best-effort). Debounced by a content-hash manifest so it only
acts when an agent file actually changed — no git noise per turn.

Always emits a valid, near-silent hook response. Never blocks the turn.
"""
import json
import subprocess
import sys
from pathlib import Path

SYNC = Path.home() / ".claude" / "scripts" / "agent_sync.py"


def main() -> int:
    try:
        sys.stdin.read()  # drain hook JSON; we don't need its fields
    except Exception:
        pass
    try:
        subprocess.run(["python3", str(SYNC), "sync"],
                       capture_output=True, text=True, timeout=90)
    except Exception:
        pass
    sys.stdout.write(json.dumps({"continue": True, "suppressOutput": True}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
