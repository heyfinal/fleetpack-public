#!/usr/bin/env python3
"""PostToolUse hook — logs minimal tool fingerprints to observations.jsonl.
Must complete in <10ms. Async, fire-and-forget."""

import json
import os
import sys
import time

OBSERVATIONS_PATH = os.path.expanduser("~/.claude/learning/observations.jsonl")


def extract_context(tool_name: str, tool_input: dict) -> str:
    if tool_name == "Bash":
        cmd = tool_input.get("command", "")
        return cmd.split()[0] if cmd.split() else ""
    elif tool_name in ("Read", "Write", "Edit"):
        path = tool_input.get("file_path", "")
        if path:
            ext = os.path.splitext(path)[1]
            return ext if ext else os.path.basename(path)
        return ""
    elif tool_name in ("Glob", "Grep"):
        return tool_input.get("pattern", "")[:40]
    elif tool_name == "WebFetch":
        url = tool_input.get("url", "")
        return url.split("/")[2] if url.count("/") >= 2 else ""
    elif tool_name.startswith("mcp__"):
        parts = tool_name.split("__")
        return parts[1] if len(parts) >= 2 else ""
    return ""


def main():
    hook_input = json.loads(sys.stdin.read())

    tool_name = hook_input.get("tool_name", "")
    tool_input = hook_input.get("tool_input", {})

    if not tool_name:
        return

    ctx = extract_context(tool_name, tool_input)

    entry = {
        "ts": int(time.time()),
        "tool": tool_name,
        "ctx": ctx,
    }

    os.makedirs(os.path.dirname(OBSERVATIONS_PATH), exist_ok=True)

    with open(OBSERVATIONS_PATH, "a") as f:
        f.write(json.dumps(entry, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
