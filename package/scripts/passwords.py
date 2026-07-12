#!/usr/bin/env python3
"""passwords.py — read-only bridge into Morgan's Apple Passwords.app / macOS
Keychain, for agents that need a credential he already stores natively
instead of duplicating it into a per-agent keyring.py file.

Passwords.app entries (and iCloud Keychain items generally) live in the login
keychain, readable via `security`. Metadata (service/account names) reads
with ZERO prompt. The password VALUE may trigger a one-time Touch-ID/"Always
Allow" system dialog the first time an item is fetched — after Morgan
approves once, later fetches of that same item are silent (verified).

Usage:
  passwords.py list [query]            metadata only (service + account), NEVER values
  passwords.py get <service> [account] print ONE password value to stdout, nothing else

Read-only. No create/modify/delete. No bulk value dump — `get` fetches
exactly one item's value per call and never logs/writes it anywhere but
stdout of this process.
"""
from __future__ import annotations

import re
import subprocess
import sys

# Apple keychain item classes worth showing; certs/keys (0x0F/0x10/0x80001000)
# aren't password-retrievable via find-*-password, so they're skipped.
WANTED_CLASSES = {"genp", "inet"}

BLOCK_RE = re.compile(r'^keychain: "')
CLASS_RE = re.compile(r'^class: "(\w+)"')
# Attribute line: either "tag"<type>=... or 0xHEXTAG <type>=...
ATTR_RE = re.compile(r'^\s*(?:"(\w+)"|(0x[0-9A-Fa-f]+))\s*<\w+>=(.*)$')
QUOTED_RE = re.compile(r'"((?:[^"\\]|\\.)*)"\s*$')


def _dump_items() -> list[dict]:
    """Parse `security dump-keychain` into one dict per genp/inet item."""
    try:
        out = subprocess.run(
            ["security", "dump-keychain"],
            capture_output=True, text=True, timeout=15,
        ).stdout
    except Exception as e:
        print(f"passwords: failed to read keychain: {e}", file=sys.stderr)
        return []
    return _parse_blocks(out)


def _parse_blocks(out: str) -> list[dict]:
    lines = out.splitlines()
    starts = [i for i, ln in enumerate(lines) if BLOCK_RE.match(ln)]
    starts.append(len(lines))
    items = []
    for i in range(len(starts) - 1):
        block = lines[starts[i]:starts[i + 1]]
        item: dict = {}
        for ln in block:
            m = CLASS_RE.match(ln)
            if m:
                item["class"] = m.group(1)
                continue
            m = ATTR_RE.match(ln)
            if not m:
                continue
            tag = m.group(1) or m.group(2)
            rest = m.group(3)
            if "<NULL>" in rest:
                val = None
            else:
                vm = QUOTED_RE.search(rest)
                val = vm.group(1) if vm else None
            if tag == "acct":
                item["acct"] = val
            elif tag in ("svce", "srvr"):
                item["service"] = val
            elif tag == "0x00000007":
                item["label"] = val
            elif tag == "path":
                item["path"] = val
        if item.get("class") in WANTED_CLASSES and item.get("service"):
            items.append(item)
    return items


def cmd_list(query: str | None) -> int:
    items = _dump_items()
    q = query.lower() if query else None
    seen = set()
    rows = []
    for it in items:
        svc, acct = it["service"], it.get("acct") or "(no account)"
        if q and q not in svc.lower() and q not in acct.lower():
            continue
        key = (svc, acct, it["class"])
        if key in seen:
            continue
        seen.add(key)
        rows.append((svc, acct, it["class"]))
    if not rows:
        print("(no matching entries)")
        return 0
    for svc, acct, cls in sorted(rows):
        kind = "internet" if cls == "inet" else "generic"
        print(f"{svc}\t{acct}\t[{kind}]")
    return 0


def cmd_get(service: str, account: str | None) -> int:
    items = _dump_items()
    matches = [
        it for it in items
        if it["service"].lower() == service.lower()
        and (account is None or (it.get("acct") or "").lower() == account.lower())
    ]
    if not matches:
        print(f"passwords: no keychain entry found for service={service!r}"
              + (f" account={account!r}" if account else ""), file=sys.stderr)
        return 1

    accounts = {it.get("acct") for it in matches}
    if len(accounts) > 1:
        print(f"passwords: {len(accounts)} accounts match service={service!r} — "
              f"disambiguate with an account:", file=sys.stderr)
        for a in sorted(x or "(no account)" for x in accounts):
            print(f"  {a}", file=sys.stderr)
        return 2

    it = matches[0]
    acct = it.get("acct")
    cls = it["class"]
    cmd = ["security", "find-internet-password" if cls == "inet" else "find-generic-password"]
    flag = "-s"
    cmd += [flag, service]
    if acct:
        cmd += ["-a", acct]
    cmd += ["-w"]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        print(
            "passwords: retrieval timed out — this item likely needs a "
            "one-time Touch-ID/\"Always Allow\" approval. Re-run this exact "
            "command in an interactive terminal Morgan is watching so he can "
            "approve the system prompt once; after that it's silent.",
            file=sys.stderr,
        )
        return 3

    if proc.returncode != 0:
        # Fall back to the other class in case dump-keychain's class tag
        # disagreed with what find-*-password expects (rare, defensive).
        other = "find-generic-password" if cls == "inet" else "find-internet-password"
        cmd2 = ["security", other, "-s", service]
        if acct:
            cmd2 += ["-a", acct]
        cmd2 += ["-w"]
        try:
            proc = subprocess.run(cmd2, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired:
            print("passwords: retrieval timed out on fallback lookup too.", file=sys.stderr)
            return 3
        if proc.returncode != 0:
            print(f"passwords: retrieval failed: {proc.stderr.strip()}", file=sys.stderr)
            return proc.returncode

    sys.stdout.write(proc.stdout.rstrip("\n"))
    sys.stdout.write("\n")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    if args[0] == "list":
        return cmd_list(args[1] if len(args) > 1 else None)
    if args[0] == "get":
        if len(args) < 2:
            print("usage: passwords.py get <service> [account]", file=sys.stderr)
            return 2
        return cmd_get(args[1], args[2] if len(args) > 2 else None)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
