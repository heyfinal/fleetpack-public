#!/usr/bin/env python3
"""or-image — OpenRouter Unified Image API helper (SOPHIE / graphic-artist lane).

Thin wrapper around POST https://openrouter.ai/api/v1/images. Verified live
2026-07-03 (DUNCAN): response is {data:[{b64_json}], usage:{cost, ...}}. Cost
comes back EXACT in usage.cost (confirmed $0.04 on a real Seedream 4.5 call).

HARD RULE: non-sensitive design work only — same no-secrets/no-client-data
policy as every OpenRouter call on this fleet (see
~/.claude/agents/kb/openrouter-offload.md). Never pass client data, PII, or
proprietary/confidential prompts through this helper.

Usage (CLI):
  or-image "prompt text" out.png                      # Seedream 4.5 draft, 1K
  or-image "prompt text" out.png --final               # FLUX.2 Pro, higher quality
  or-image "prompt text" out.png --model bytedance-seed/seedream-4.5 --resolution 2K

Usage (import):
  from or_image import or_image
  path, cost_usd = or_image("prompt", out_path="/path/to/file.png")

Key: Keychain service 'agentos-openrouter-api-key' (falls back to OPENROUTER_API_KEY env)
     — same lookup as or_budget.py / or_config.py, one key for the whole OR lane.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

API_URL = "https://openrouter.ai/api/v1/images"

# Draft-tier default: cheapest usable model for iteration.
MODEL_DRAFT = "bytedance-seed/seedream-4.5"   # ~$0.04/image
# Final-tier: higher quality for approved/shipped assets.
MODEL_FINAL = "black-forest-labs/flux.2-pro"  # ~$0.03/megapixel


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


def or_image(prompt: str, out_path: str, model: str = MODEL_DRAFT,
             resolution: str = "1K", aspect_ratio: str | None = None) -> tuple[str, float]:
    """Generate one image, save it to out_path, return (out_path, cost_usd).
    Raises on HTTP/API error or a non-sensitive-prompt violation is the
    caller's responsibility to have already screened for."""
    key = _key()
    if not key:
        raise RuntimeError("no OpenRouter key (Keychain 'agentos-openrouter-api-key' / OPENROUTER_API_KEY)")

    body = {"model": model, "prompt": prompt, "resolution": resolution}
    if aspect_ratio:
        body["aspect_ratio"] = aspect_ratio

    req = urllib.request.Request(
        API_URL,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        resp = json.loads(r.read().decode())

    data = resp.get("data") or []
    if not data or "b64_json" not in data[0]:
        raise RuntimeError(f"unexpected response shape (no data[0].b64_json): keys={list(resp.keys())}")

    raw = base64.b64decode(data[0]["b64_json"])
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(raw)

    cost = float(resp.get("usage", {}).get("cost", 0.0))
    return str(out), cost


def main() -> int:
    ap = argparse.ArgumentParser(description="OpenRouter Image API — generate one image.")
    ap.add_argument("prompt")
    ap.add_argument("out_path")
    ap.add_argument("--model", default=None, help="explicit OpenRouter image model slug")
    ap.add_argument("--final", action="store_true", help=f"use final-quality model ({MODEL_FINAL})")
    ap.add_argument("--resolution", default="1K", help="512|1K|2K|4K (default 1K)")
    ap.add_argument("--aspect-ratio", default=None, help="e.g. 16:9, 1:1")
    args = ap.parse_args()

    model = args.model or (MODEL_FINAL if args.final else MODEL_DRAFT)
    try:
        path, cost = or_image(args.prompt, args.out_path, model=model,
                               resolution=args.resolution, aspect_ratio=args.aspect_ratio)
    except Exception as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1

    print(f"✓ saved {path}  (model={model}  cost=${cost:.4f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
