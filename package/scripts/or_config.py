#!/usr/bin/env python3
"""or-config — single-pane view of the whole OpenRouter account + Claude's policy.

Shows everything reachable with the runtime key (credits, this key's limit/usage,
cheap-lane model availability + live pricing) and Claude's operating policy
(~/.claude/state/openrouter_policy.json). Management/write (key creation, hard
caps) needs a PROVISIONING key — flagged at the bottom if absent.

Usage: or-config            full view
       or-config --json     machine-readable
"""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

POLICY = Path.home() / ".claude" / "state" / "openrouter_policy.json"
PROV_SERVICE = "openrouter-provisioning-key"


def _kc(service: str) -> str:
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service,
             "-a", os.environ.get("USER", ""), "-w"],
            capture_output=True, text=True, timeout=5)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return ""


def _get(url: str, key: str = "") -> dict:
    h = {"Authorization": f"Bearer {key}"} if key else {}
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=20) as r:
        return json.loads(r.read().decode())


def main() -> int:
    key = _kc("agentos-openrouter-api-key") or os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        print("✗ no OpenRouter key")
        return 1
    policy = json.loads(POLICY.read_text()) if POLICY.exists() else {}

    credits = _get("https://openrouter.ai/api/v1/credits", key).get("data", {})
    keyinfo = _get("https://openrouter.ai/api/v1/key", key).get("data", {})
    models = _get("https://openrouter.ai/api/v1/models").get("data", [])
    by_id = {m["id"]: m for m in models}

    def price(mid):
        m = by_id.get(mid)
        if not m:
            return "NOT FOUND"
        p = m.get("pricing", {})
        pin = float(p.get("prompt", 0)) * 1_000_000
        pout = float(p.get("completion", 0)) * 1_000_000
        return f"${pin:.2f}/${pout:.2f} per Mtok"

    prov = _kc(PROV_SERVICE)

    if "--json" in sys.argv:
        print(json.dumps({
            "credits": credits, "key": keyinfo, "model_count": len(models),
            "policy": policy, "roster_pricing": {k: price(v) for k, v in policy.get("roster", {}).items()},
            "provisioning_key_present": bool(prov)}, indent=2))
        return 0

    rem = credits.get("total_credits", 0) - credits.get("total_usage", 0)
    print("╔═ OPENROUTER ACCOUNT ═══════════════════════════════")
    print(f"  credits: ${credits.get('total_credits',0):.2f} total · "
          f"${credits.get('total_usage',0):.2f} used · ${rem:.2f} left")
    print(f"  this key: limit ${keyinfo.get('limit')} · used ${keyinfo.get('usage')} · "
          f"remaining ${keyinfo.get('limit_remaining')}")
    print(f"  models available: {len(models)}")
    print("╠═ CLAUDE POLICY · roster (live pricing) ════════════")
    for role, mid in policy.get("roster", {}).items():
        print(f"  {role:13s} {mid:32s} {price(mid)}")
    print(f"  monthly cap: ${policy.get('monthly_cap_usd')}  ·  provider sort: "
          f"{policy.get('provider',{}).get('sort')}  ·  data_collection: "
          f"{policy.get('provider',{}).get('data_collection')}")
    print("╠═ WRITE / MANAGEMENT ═══════════════════════════════")
    if prov:
        try:
            keys = _get("https://openrouter.ai/api/v1/keys", prov).get("data", [])
            print(f"  ✓ provisioning key present — full key management ({len(keys)} keys)")
        except Exception as e:
            print(f"  ⚠ provisioning key present but error: {e}")
    else:
        print("  ✗ no provisioning key — cannot create/cap keys server-side.")
        print("    To grant: dashboard → Settings → Provisioning Keys → Create,")
        print("    then: security add-generic-password -a $USER -s openrouter-provisioning-key -w '<key>'")
    print("╚════════════════════════════════════════════════════")
    return 0


if __name__ == "__main__":
    sys.exit(main())
