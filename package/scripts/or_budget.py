#!/usr/bin/env python3
"""or-budget — OpenRouter monthly spend accountability against Claude's $30/mo cap.

Claude (tech lead) owns the OpenRouter "employee" lane and its $30/month budget.
OpenRouter only enforces a TOTAL credit limit, not a monthly one, so this tracks
month-to-date spend as a delta from a baseline snapped at the start of each
calendar month and reports it against the $30 line.

Usage:
  or-budget            # show month-to-date spend vs $30 cap
  or-budget --json     # machine-readable
State: ~/.claude/state/openrouter_budget.json
Key:   Keychain service 'agentos-openrouter-api-key' (falls back to OPENROUTER_API_KEY)
"""
import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CAP = 30.0
STATE = Path.home() / ".claude" / "state" / "openrouter_budget.json"


def _key() -> str:
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", "agentos-openrouter-api-key",
             "-a", os.environ.get("USER", ""), "-w"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return os.environ.get("OPENROUTER_API_KEY", "")


def _usage(key: str) -> float:
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/key",
        headers={"Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return float(json.loads(r.read().decode())["data"]["usage"])


def _roll_hard_cap(new_limit: float) -> None:
    """Best-effort: set the staff key's server-side total limit to month-start
    usage + cap, making the $30 a hard MONTHLY ceiling. Needs the provisioning
    key + staff_key_hash in the policy; silently skips if either is absent."""
    try:
        pol = json.loads((Path.home() / ".claude/state/openrouter_policy.json").read_text())
        h = pol.get("staff_key_hash")
        prov = subprocess.run(
            ["security", "find-generic-password", "-s", "openrouter-provisioning-key",
             "-a", os.environ.get("USER", ""), "-w"],
            capture_output=True, text=True, timeout=5).stdout.strip()
        if not (h and prov):
            return
        req = urllib.request.Request(
            f"https://openrouter.ai/api/v1/keys/{h}",
            data=json.dumps({"limit": round(new_limit, 2)}).encode(),
            headers={"Authorization": f"Bearer {prov}", "Content-Type": "application/json"},
            method="PATCH")
        urllib.request.urlopen(req, timeout=15).read()
    except Exception:
        pass


def _load() -> dict:
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def _save(d: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(d, indent=2))


def main() -> int:
    key = _key()
    if not key:
        print("✗ no OpenRouter key (Keychain 'agentos-openrouter-api-key' / OPENROUTER_API_KEY)")
        return 1
    try:
        usage = _usage(key)
    except Exception as e:
        print(f"✗ OpenRouter API error: {e}")
        return 1

    month = datetime.now(timezone.utc).strftime("%Y-%m")
    st = _load()
    if st.get("month") != month:
        st = {"month": month, "baseline_usage": usage, "cap": CAP}
        _save(st)
        _roll_hard_cap(usage + CAP)  # bump server-side key limit for the new month

    spent = max(0.0, usage - st["baseline_usage"])
    cap = st.get("cap", CAP)
    remaining = cap - spent
    pct = (spent / cap * 100) if cap else 0

    if "--json" in sys.argv:
        print(json.dumps({"month": month, "spent": round(spent, 4),
                          "cap": cap, "remaining": round(remaining, 4),
                          "pct": round(pct, 1), "lifetime_usage": usage}))
        return 0

    bar_n = min(20, int(pct / 5))
    bar = "█" * bar_n + "░" * (20 - bar_n)
    flag = "🟢" if pct < 80 else ("🟡" if pct < 100 else "🔴 OVER")
    print(f"OpenRouter budget · {month}")
    print(f"  [{bar}] {pct:.1f}%  {flag}")
    print(f"  spent ${spent:.4f} / ${cap:.0f}   remaining ${remaining:.4f}")
    if pct >= 80:
        print("  ⚠ approaching cap — route only cheapest models, no premium.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
