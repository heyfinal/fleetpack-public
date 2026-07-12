#!/usr/bin/env python3
"""evolve_runner.py — closes Claude's learning loop OFF-context and cheap.

observations.jsonl  --(aggregate digest)-->  DeepSeek  -->  scored instincts.jsonl

Run by launchd (weekly) so Claude keeps evolving without burning interactive
tokens. The heavy read happens here (a compact digest, one DeepSeek call ≈ pennies);
instinct_loader.py then feeds the top instincts into each session so behavior
actually changes. Confidence scoring + weekly decay + prune, per the /evolve spec.
"""
import json
import os
import re
import subprocess
import sys
import urllib.request
from collections import Counter
from datetime import date
from pathlib import Path

LEARN = Path.home() / ".claude" / "learning"
OBS = LEARN / "observations.jsonl"
PAT = LEARN / "patterns.jsonl"
INST = LEARN / "instincts.jsonl"


def _or_key() -> str:
    """Use the OpenRouter staff lane (valid, $30-capped, budget-tracked)."""
    try:
        k = subprocess.run(["security", "find-generic-password", "-s", "agentos-openrouter-api-key",
                            "-a", os.environ.get("USER", ""), "-w"],
                           capture_output=True, text=True, timeout=5).stdout.strip()
        if k:
            return k
    except Exception:
        pass
    sec = Path.home() / ".env_secrets"
    if sec.exists():
        for line in sec.read_text(errors="ignore").splitlines():
            m = re.match(r'^(?:export\s+)?OPENROUTER_API_KEY=(.+)$', line.strip())
            if m:
                return m.group(1).strip().strip('"\'')
    return os.environ.get("OPENROUTER_API_KEY", "")


def _digest(n: int = 8000) -> dict:
    lines = OBS.read_text(errors="ignore").splitlines()[-n:] if OBS.exists() else []
    tools, ctx, seq = Counter(), Counter(), Counter()
    prev = None
    for l in lines:
        try:
            o = json.loads(l)
        except Exception:
            continue
        t = o.get("tool", "?")
        tools[t] += 1
        if o.get("ctx"):
            ctx[f"{t}:{o['ctx']}"] += 1
        if prev:
            seq[f"{prev}->{t}"] += 1
        prev = t
    return {"sample_size": len(lines), "top_tools": tools.most_common(12),
            "top_contexts": ctx.most_common(25), "top_sequences": seq.most_common(15)}


def _call_deepseek(key: str, dg: dict) -> dict:
    prompt = (
        "You analyze a developer's Claude Code tool-usage telemetry digest and extract durable, "
        "ACTIONABLE behavioral instincts that would make an AI coding agent work better FOR THIS "
        "specific user. Focus on workflow preferences, tool habits, and repeated sequences. Be "
        "specific and practical, never generic boilerplate. Respond ONLY with JSON: "
        '{"patterns":[{"type":"...","description":"..."}],'
        '"instincts":[{"instinct":"imperative actionable guidance","category":'
        '"tool_pattern|user_preference|error_resolution|reusable_solution","evidence_count":N}]}. '
        "Max 8 instincts; only high-signal ones.\n\nDIGEST:\n" + json.dumps(dg)
    )
    payload = {"model": "deepseek/deepseek-v4-flash",
               "messages": [{"role": "user", "content": prompt}],
               "response_format": {"type": "json_object"},
               "provider": {"data_collection": "deny", "sort": "price"},
               "max_tokens": 1500, "temperature": 0.3}
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.loads(r.read().decode())
    return json.loads(d["choices"][0]["message"]["content"])


def _load_instincts() -> dict:
    out = {}
    if INST.exists():
        for l in INST.read_text().splitlines():
            try:
                o = json.loads(l)
                out[o["instinct"].lower()] = o
            except Exception:
                continue
    return out


def main() -> int:
    key = _or_key()
    if not key:
        print("no deepseek key", file=sys.stderr)
        return 1
    if not OBS.exists():
        print("no observations yet", file=sys.stderr)
        return 1
    try:
        res = _call_deepseek(key, _digest())
    except Exception as e:
        print(f"deepseek error: {e}", file=sys.stderr)
        return 1

    today = date.today().isoformat()
    existing = _load_instincts()
    for o in existing.values():  # weekly decay
        try:
            wk = (date.today() - date.fromisoformat(o.get("updated", today))).days / 7
        except Exception:
            wk = 0
        o["confidence"] = round(max(0.0, o.get("confidence", 0.3) - 0.05 * wk), 3)

    for inst in res.get("instincts", []):
        k = inst.get("instinct", "").lower()
        if not k:
            continue
        ev = int(inst.get("evidence_count", 2) or 2)
        if k in existing:
            existing[k]["confidence"] = round(min(1.0, existing[k]["confidence"] + 0.1), 3)
            existing[k]["updated"] = today
            existing[k]["evidence_count"] = existing[k].get("evidence_count", 0) + ev
        else:
            existing[k] = {"instinct": inst["instinct"],
                           "confidence": 0.3 if ev >= 3 else 0.2,
                           "category": inst.get("category", "tool_pattern"),
                           "created": today, "updated": today, "evidence_count": ev}

    kept = sorted((o for o in existing.values() if o["confidence"] >= 0.1),
                  key=lambda x: -x["confidence"])
    LEARN.mkdir(parents=True, exist_ok=True)
    INST.write_text("\n".join(json.dumps(o) for o in kept) + "\n")
    with open(PAT, "a") as f:
        for p in res.get("patterns", []):
            f.write(json.dumps({**p, "date": today}) + "\n")
    print(f"evolved: {len(kept)} instincts kept ({len(res.get('instincts', []))} candidates)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
