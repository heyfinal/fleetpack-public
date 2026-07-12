#!/usr/bin/env python3
"""
recall.py — Search past Claude conversations.

Titles/summaries are cached from DeepSeek on first access, but searching
works instantly via transcript keyword matching (no API needed).

Usage:
  python3 ~/.claude/hooks/recall.py                  # list recent 10
  python3 ~/.claude/hooks/recall.py "blender stl"    # keyword search
  python3 ~/.claude/hooks/recall.py --full "query"   # include transcript excerpt
  python3 ~/.claude/hooks/recall.py --summarize      # batch-summarize all uncached
"""

import fcntl
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

INDEX = Path.home() / "AI" / ".claude" / ".conversations" / "index.jsonl"
CACHE = Path.home() / "AI" / ".claude" / ".conversations" / "cache.json"
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"


def load_index() -> list[dict]:
    if not INDEX.exists():
        return []
    entries_by_session = {}
    for line in INDEX.read_text().splitlines():
        if line.strip():
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                pass
            else:
                sid = entry.get("session_id")
                if not sid:
                    continue
                current = entries_by_session.get(sid)
                if not current or entry.get("updated", "") >= current.get("updated", ""):
                    entries_by_session[sid] = entry
    return sorted(entries_by_session.values(), key=lambda e: e.get("updated", ""), reverse=True)


def load_cache() -> dict:
    if CACHE.exists():
        try:
            return json.loads(CACHE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_cache(cache: dict):
    lock = CACHE.with_suffix(".lock")
    try:
        with open(lock, "w") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                tmp = CACHE.with_suffix(".tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(cache, f, indent=2)
                os.replace(tmp, CACHE)
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
    except OSError as e:
        print(f"[recall] Cache write failed: {e}", file=sys.stderr)


def parse_transcript(path: str) -> list[dict]:
    messages = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue

                msg = entry.get("message", entry)
                role = msg.get("role") or entry.get("type", "")
                content = msg.get("content", "")

                if isinstance(content, list):
                    parts = []
                    for block in content:
                        if isinstance(block, dict) and block.get("type") == "text":
                            parts.append(block.get("text", ""))
                        elif isinstance(block, str):
                            parts.append(block)
                    content = "\n".join(parts)

                if role in ("human", "user", "assistant") and content:
                    messages.append({"role": role, "content": content.strip()})
    except Exception as e:
        print(f"[recall] Error parsing {path}: {e}", file=sys.stderr)
    return messages


def extract_preview(messages: list[dict]) -> str:
    """Extract first few user messages as a preview (no API call)."""
    user_msgs = [m["content"][:200] for m in messages if m["role"] in ("human", "user")][:3]
    return " | ".join(user_msgs)[:500]


def deepseek_summarize(messages: list[dict]) -> dict:
    """Call DeepSeek for title + summary."""
    if not DEEPSEEK_API_KEY:
        return {"title": "Untitled", "summary": "(DEEPSEEK_API_KEY not set)"}

    # Build compact transcript: first 4 + last 2 exchanges
    selected = messages[:8]
    if len(messages) > 10:
        selected += messages[-4:]

    lines = []
    for m in selected:
        label = "USER" if m["role"] in ("human", "user") else "CLAUDE"
        lines.append(f"{label}: {m['content'][:500]}")
    transcript_text = "\n\n".join(lines)

    try:
        payload = json.dumps({
            "model": "deepseek-chat",
            "messages": [
                {"role": "system", "content": (
                    "Given this Claude AI conversation, return ONLY a JSON object:\n"
                    '{"title": "max 8 word title", "summary": "2-3 sentence summary"}\n'
                    "No markdown, no extra text."
                )},
                {"role": "user", "content": transcript_text},
            ],
            "max_tokens": 256,
            "temperature": 0.2,
        }).encode()

        req = urllib.request.Request(
            DEEPSEEK_URL,
            data=payload,
            headers={
                "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
        result = data["choices"][0]["message"]["content"].strip()
        result = re.sub(r"^```[a-z]*\n?|```$", "", result, flags=re.MULTILINE).strip()
        return json.loads(result)
    except Exception as e:
        return {"title": "Untitled", "summary": f"(failed: {e})"}


def get_session_info(entry: dict, cache: dict, summarize: bool = False) -> dict | None:
    """Get session info. Uses cache, falls back to preview, optionally summarizes."""
    sid = entry["session_id"]
    path = entry["transcript_path"]

    if not Path(path).exists():
        return None

    cached = cache.get(sid)
    if cached:
        return {
            "session_id": sid,
            "title": cached["title"],
            "summary": cached.get("summary", ""),
            "msg_count": cached.get("msg_count", 0),
            "updated": entry.get("updated", ""),
            "transcript_path": path,
        }

    # Parse to get message count and preview
    messages = parse_transcript(path)
    if not messages:
        return None

    msg_count = len(messages)

    if summarize:
        meta = deepseek_summarize(messages)
        cache[sid] = {
            "title": meta.get("title", "Untitled"),
            "summary": meta.get("summary", ""),
            "msg_count": msg_count,
        }
        save_cache(cache)
        return {
            "session_id": sid,
            "title": meta["title"],
            "summary": meta.get("summary", ""),
            "msg_count": msg_count,
            "updated": entry.get("updated", ""),
            "transcript_path": path,
        }

    # No cache, no summarize — use preview from first user messages
    preview = extract_preview(messages)
    return {
        "session_id": sid,
        "title": preview[:80],
        "summary": "",
        "msg_count": msg_count,
        "updated": entry.get("updated", ""),
        "transcript_path": path,
    }


def search(query: str, full: bool = False, batch_summarize: bool = False):
    entries = load_index()
    if not entries:
        print("No conversations indexed yet.")
        return

    cache = load_cache()

    if batch_summarize:
        count = 0
        for entry in entries:
            sid = entry["session_id"]
            if sid not in cache:
                print(f"Summarizing {sid[:8]}...", end=" ", flush=True)
                info = get_session_info(entry, cache, summarize=True)
                if info:
                    print(info["title"])
                    count += 1
                else:
                    print("(skipped)")
        print(f"\nSummarized {count} sessions.")
        return

    terms = query.lower().split() if query else []
    results = []

    for entry in entries:
        info = get_session_info(entry, cache)
        if not info:
            continue

        if terms:
            # First check title + summary
            haystack = (info["title"] + " " + info["summary"]).lower()
            if all(t in haystack for t in terms):
                results.append(info)
                continue

            # Fall back to transcript keyword scan
            messages = parse_transcript(entry["transcript_path"])
            text = " ".join(m["content"] for m in messages[:30]).lower()
            if all(t in text for t in terms):
                results.append(info)
                continue

            # Deep scan if not found in first 30 messages
            if len(messages) > 30:
                text = " ".join(m["content"] for m in messages).lower()
                if all(t in text for t in terms):
                    results.append(info)
        else:
            results.append(info)

    if not results:
        print(f"No conversations matched: {query!r}")
        return

    limit = len(results) if query else 10
    for i, info in enumerate(results[:limit]):
        sid_short = info["session_id"][:16]
        date = info["updated"][:19] if info["updated"] else "?"
        print(f"\n{'='*60}")
        print(f"[{i+1}] {info['title']}")
        print(f"    Date: {date}")
        print(f"    Session: {sid_short}...")
        print(f"    Messages: {info['msg_count']}")
        if info["summary"]:
            print(f"\n    Summary:\n    {info['summary'][:400]}")

        if full:
            messages = parse_transcript(info["transcript_path"])
            lines = []
            for m in messages[:20]:
                label = "USER" if m["role"] in ("human", "user") else "CLAUDE"
                lines.append(f"### {label}\n{m['content'][:300]}\n")
            print(f"\n    Transcript (first 20 messages):\n{''.join(lines)[:3000]}")


if __name__ == "__main__":
    args = sys.argv[1:]
    full = "--full" in args
    batch = "--summarize" in args
    args = [a for a in args if a not in ("--full", "--summarize")]
    query = " ".join(args)
    search(query, full=full, batch_summarize=batch)
