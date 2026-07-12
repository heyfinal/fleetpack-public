---
name: passwords
description: Retrieve a credential Morgan already has stored in Apple Passwords.app / macOS Keychain on this Mac, instead of asking him to re-enter it or duplicating it into a per-agent keyring. Use when asked to "get the X password", "look up the Y credential from Passwords.app / keychain", or when a task needs a login/API key/token Morgan is likely to have saved natively rather than in an agent's own keyring.
---

# Passwords.app / Keychain bridge

Morgan's Mac (this box) stores his passwords in the native macOS Keychain,
which is what Passwords.app (macOS 27+) reads and displays. Any agent can
retrieve a credential from there directly instead of maintaining a duplicate
copy in `~/.claude/agents/.hstore/<lane>.hlog`.

This is **read-only**: no create/modify/delete, no bulk export. One value
per `get` call, printed to stdout only — never logged, never written to a
file, never echoed back into a report or chat message.

## Find what's available

```
python3 ~/.claude/scripts/passwords.py list [query]
```

Prints `service<TAB>account<TAB>[generic|internet]` rows — metadata only,
never values. Pass a query substring (matched against service or account,
case-insensitive) to narrow it, e.g. `list github`, `list bluebubbles`.

## Retrieve one value

```
python3 ~/.claude/scripts/passwords.py get <service> [account]
```

Prints ONLY the password value to stdout (plus a trailing newline), nothing
else. If more than one account matches the service, it refuses to guess —
it lists the candidate accounts on stderr and exits 2; re-run with the
account as the second argument.

**Capture the value, don't print it into a transcript or report.** In a
shell one-liner:

```
PW=$(python3 ~/.claude/scripts/passwords.py get <service> <account>)
```

Use `$PW` directly in the command that needs it (e.g. `curl -u user:$PW`);
do not `echo "$PW"` or paste it into any message back to Morgan.

## Auth model — what's silent vs what needs Morgan once

- **Metadata (`list`, and the lookup `get` does internally) never prompts** —
  reading service/account names doesn't touch the item's ACL.
- **Value retrieval (`get`)** may pop a one-time macOS Touch-ID / "Always
  Allow" system dialog the FIRST time a given item's value is fetched by
  the `security` binary, unless that item's ACL already permits it (many of
  Morgan's existing items — e.g. `claude-sudo`, `github.com`/fleetops — are
  already always-allowed because something already approved them once).
- If `get` hangs and times out after 30s, it means that item has never been
  approved for headless CLI access. It prints exactly what to do: re-run the
  same command in a terminal Morgan is watching so he can tap Touch ID once.
  After that one approval, every future `get` on that item is instant and
  silent — no repeat prompts.
- There is a fully headless way to pre-grant an item (`security
  set-generic-password-partition-list` / `set-internet-password-partition-list
  -S apple-tool:,apple:,security: -s <service> -k <login-keychain-password>`)
  but it requires Morgan's own macOS login-keychain password, which no agent
  should solicit or store — this is Morgan's call to run himself if he wants
  to pre-approve a batch of items instead of hitting them one at a time.

## Not reachable via this tool

- Certificates, private keys, and identities (X.509/keypair items) aren't
  password-retrievable via `find-generic-password`/`find-internet-password`
  — `list` already filters these out.
- Any item Morgan deliberately protects with a stronger ACL (e.g. requiring
  his device passcode every single time, "Ask every time" in Keychain
  Access) will time out on every `get`, not just the first — that's the ACL
  working as designed, not a tool bug.

## Files

- `~/.claude/scripts/passwords.py` — the tool (`list` / `get`), read-only,
  never logs or persists a value.
