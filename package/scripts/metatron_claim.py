#!/usr/bin/env python3
"""metatron_claim.py — METATRON work-ledger CLI (model-invoked at objective
boundaries only). Output is intentionally one line to keep token cost near zero.

  metatron_claim.py claim "<objective>" [--keywords a,b,c] [--project CODE]
  metatron_claim.py release "<objective>"        # mark this session's claim done
  metatron_claim.py release --all                # release all of this session's
  metatron_claim.py heartbeat                    # keep-alive this session
  metatron_claim.py list                         # active claims across sessions

SOP: on starting a substantive/multi-step objective, `claim`; `release` on
completion; heed any "⚠ METATRON-SYNC" collision warning the hook injects.
"""
import os
import sys

sys.path.insert(0, os.path.expanduser("~/.claude/scripts"))
import metatron_ledger as L  # noqa: E402


def main() -> int:
    a = sys.argv[1:]
    if not a:
        print("usage: metatron_claim.py claim|release|heartbeat|list ...")
        return 1
    cmd = a[0]
    rest = a[1:]

    if cmd == "claim":
        kws, proj, pos, i = [], None, [], 0
        while i < len(rest):
            if rest[i] == "--keywords" and i + 1 < len(rest):
                kws = [k.strip() for k in rest[i + 1].split(",") if k.strip()]
                i += 2
            elif rest[i] == "--project" and i + 1 < len(rest):
                proj = rest[i + 1]
                i += 2
            else:
                pos.append(rest[i])
                i += 1
        obj = " ".join(pos).strip()
        if not obj:
            print("claim: need an objective")
            return 1
        print(L.claim(obj, kws, proj))
    elif cmd == "release":
        if "--all" in rest:
            print(L.release(None, all_=True))
        else:
            obj = " ".join(x for x in rest if x != "--all").strip()
            if not obj:
                print("release: need an objective (or --all)")
                return 1
            print(L.release(obj))
    elif cmd == "heartbeat":
        print(f"heartbeat {L.heartbeat()}")
    elif cmd == "list":
        print(L.render_list())
    else:
        print(f"unknown command: {cmd}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
