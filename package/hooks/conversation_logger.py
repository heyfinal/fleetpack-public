#!/usr/bin/env python3
"""
Conversation Logger — Claude Code Stop hook
Appends session reference to index. No parsing, no API calls.
"""

import fcntl
import json
import sys
from errno import ENOSPC
from datetime import datetime, timezone
from pathlib import Path

INDEX = Path.home() / "AI" / ".claude" / ".conversations" / "index.jsonl"
LOCK = INDEX.with_suffix(".lock")


def append_entry(entry: dict) -> None:
    with open(INDEX, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, separators=(",", ":")) + "\n")


def main():
    raw = sys.stdin.read().strip()
    if not raw:
        sys.exit(0)

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        sys.exit(0)

    if data.get("stop_hook_active"):
        sys.exit(0)

    session_id = data.get("session_id", "")
    transcript_path = data.get("transcript_path", "")
    if not session_id or not transcript_path:
        sys.exit(0)

    INDEX.parent.mkdir(parents=True, exist_ok=True)

    try:
        with open(LOCK, "w") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                entry = {
                    "session_id": session_id,
                    "transcript_path": transcript_path,
                    "updated": datetime.now(timezone.utc).isoformat(),
                }

                entries = {}
                if INDEX.exists():
                    try:
                        for line in INDEX.read_text(encoding="utf-8").splitlines():
                            if line.strip():
                                try:
                                    e = json.loads(line)
                                    entries[e["session_id"]] = e
                                except (json.JSONDecodeError, KeyError):
                                    pass
                    except OSError as e:
                        if e.errno != ENOSPC:
                            raise

                existing = entries.get(session_id)
                if existing and existing.get("transcript_path") == transcript_path:
                    return

                append_entry(entry)
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
    except BlockingIOError:
        pass  # Another instance holds the lock, skip this update
    except OSError as e:
        if e.errno != ENOSPC:
            raise


if __name__ == "__main__":
    main()
