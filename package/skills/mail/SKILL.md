---
name: mail
description: Read and search Morgan's Apple Mail.app on this Mac. Use when asked to "check my email for X", "did I get an email from Y", "search my mail", "what does that email say", or "list recent mail" — instead of asking Morgan to relay it. Read/search only — does NOT send or draft mail.
---

# Mail.app bridge

Morgan's Mac (this box, OMEGA/macminim4) stores Mail.app data under
`~/Library/Mail/V*/`. This tool reads it **directly** — no AppleScript, no
launching or foregrounding Mail.app — per the standing GUI SOP on this
machine. Headers/listing/search come from Mail's own SQLite index
(`MailData/Envelope Index`); full bodies come from the on-disk `.emlx`
files, which Mail names after the message's Envelope Index row id (so
`get` locates `<id>.emlx` directly rather than launching the app).

**Read-only. No send, no draft, no delete.** Sending mail is external
messaging and is gated separately from this tool — this tool doesn't
implement send/draft at all, by design. If a future task needs to send
mail, that's a distinct, explicitly-confirmed capability, not a default
extension of this one.

## List recent mail

```
python3 ~/.claude/scripts/mail.py list [mailbox] [--limit N]
```

Prints `id<TAB>date<TAB>from<TAB>mailbox<TAB>subject`, newest first
(default limit 25). `mailbox` is an optional substring match against the
account/folder path, e.g. `list INBOX`, `list Junk`, `list "[Gmail]"`.

## Search

```
python3 ~/.claude/scripts/mail.py search <text>
```

Matches subject, sender address/name, or the indexed preview text. Same
`id/date/from/mailbox/subject` output — headers only, no body dump.

## Get one message's full body

```
python3 ~/.claude/scripts/mail.py get <id-or-subject>
```

Prints `Date / From / Subject / Mailbox` headers, then the full body.
Pass the numeric id (from `list`/`search`) to be unambiguous, or a subject
substring — if more than one message matches, it lists candidates on
stderr and exits 2 rather than guessing.

Body extraction prefers `text/plain`; falls back to `text/html` stripped to
text with a stdlib `HTMLParser` (no dependency added). If the source
`.emlx` was only partially downloaded (common for Junk — headers cached,
body not fetched) or isn't found on disk at all, it falls back to Mail's
own indexed preview text (Spotlight-searchable, capped ~1500 chars by Mail
itself) and says so on stderr — it never fabricates a body.

**This is Morgan's personal mail — don't paste retrieved body text into a
report/chat message beyond what he actually asked to see, and never write
message bodies to a file.** Capture in a shell variable if piping onward:

```
BODY=$(python3 ~/.claude/scripts/mail.py get 61078)
```

## Access method / auth

Direct filesystem + SQLite reads under `~/Library/Mail/`. No Full Disk
Access prompt was required when this was built and verified. If a future
macOS update or a different calling process hits a permission error, grant
FDA the same one-time way as the Messages/`chat.db` bridge: System
Settings → Privacy & Security → Full Disk Access → enable the terminal app
Claude Code runs in.

## Not reachable / known gaps

- Fully server-side-only messages Mail hasn't cached an `.emlx` for at all
  (rare — usually only affects very old IMAP mail never opened locally)
  fall back to the capped preview text, not a true full body.
- No account/mailbox creation, no flag/read-state changes, no delete.

## Files

- `~/.claude/scripts/mail.py` — the tool (`list` / `search` / `get`),
  read-only, never logs or persists message body content.
