#!/usr/bin/env python3
"""Stop hook — extracts patterns from session using DeepSeek API.
Async, 30s timeout, silent failure. Never blocks session end."""

import glob
import json
import os
import sys
import time
from datetime import datetime

PATTERNS_PATH = os.path.expanduser("~/.claude/learning/patterns.jsonl")
CONVERSATIONS_DIR = os.path.expanduser("~/AI/.claude/.conversations/")
MIN_MESSAGES = 10


def get_latest_conversation() -> str | None:
    files = glob.glob(os.path.join(CONVERSATIONS_DIR, "*.md"))
    if not files:
        return None
    latest = max(files, key=os.path.getmtime)
    if time.time() - os.path.getmtime(latest) > 300:
        return None
    try:
        with open(latest) as f:
            content = f.read()
        msg_count = content.count("## Human") + content.count("## Assistant")
        if msg_count < MIN_MESSAGES:
            return None
        if len(content) > 30000:
            content = content[:30000]
        return content
    except Exception:
        return None


def extract_via_deepseek(transcript: str) -> list[dict]:
    import urllib.request

    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        key_file = os.path.expanduser("~/.env_secrets")
        if os.path.exists(key_file):
            with open(key_file) as f:
                for line in f:
                    if line.startswith("DEEPSEEK_API_KEY="):
                        api_key = line.strip().split("=", 1)[1].strip("\"'")
                        break
    if not api_key:
        return []

    prompt = f"""Analyze this Claude Code session transcript and extract reusable patterns.

For each pattern found, output a JSON object with:
- "type": one of "tool_pattern", "error_resolution", "user_preference", "reusable_solution"
- "description": concise description of the pattern (1-2 sentences)
- "context": when this pattern applies

Output ONLY a JSON array of pattern objects, nothing else. If no patterns found, output [].
Extract at most 5 patterns. Focus on non-obvious, actionable patterns.

Transcript (truncated):
{transcript[:15000]}"""

    payload = json.dumps({
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 1000,
    }).encode()

    req = urllib.request.Request(
        "https://api.deepseek.com/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read())
        content = result["choices"][0]["message"]["content"]
        content = content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[1].rsplit("```", 1)[0]
        patterns = json.loads(content)
        if isinstance(patterns, list):
            return patterns
    except Exception:
        pass
    return []


def main():
    transcript = get_latest_conversation()
    if not transcript:
        return

    patterns = extract_via_deepseek(transcript)
    if not patterns:
        return

    os.makedirs(os.path.dirname(PATTERNS_PATH), exist_ok=True)
    date = datetime.now().strftime("%Y-%m-%d")

    with open(PATTERNS_PATH, "a") as f:
        for p in patterns:
            entry = {
                "type": p.get("type", "unknown"),
                "description": p.get("description", ""),
                "context": p.get("context", ""),
                "date": date,
            }
            f.write(json.dumps(entry, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
