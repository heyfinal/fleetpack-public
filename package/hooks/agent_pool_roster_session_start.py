#!/usr/bin/env python3
"""
SessionStart hook: inject a compact roster of the available sub-agent pool into
session context so every new Claude instance boots knowing its agents and can
auto-delegate. Names + one-line lanes only — token-cheap, capped ~40 lines.
"""
import json
import subprocess
import sys
from pathlib import Path

SYNC = Path.home() / ".claude" / "scripts" / "agent_sync.py"


def main() -> int:
    try:
        sys.stdin.read()
    except Exception:
        pass
    roster = ""
    try:
        r = subprocess.run(["python3", str(SYNC), "roster"],
                          capture_output=True, text=True, timeout=15)
        if r.returncode == 0:
            roster = r.stdout.strip()
    except Exception:
        roster = ""

    if roster:
        # Hard cap at 40 lines to keep context cheap.
        lines = roster.splitlines()[:40]
        roster = "\n".join(lines)

    out = {"continue": True, "suppressOutput": True}
    if roster:
        out["hookSpecificOutput"] = {
            "hookEventName": "SessionStart",
            "additionalContext": roster,
        }
    sys.stdout.write(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
