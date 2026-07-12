---
name: notes
description: Read (and optionally create) notes in Morgan's Apple Notes.app on this Mac. Use when asked to "check my notes for X", "what did I write down about Y", "search notes", "get the note titled Z", or "save this to Notes" — instead of asking Morgan to look it up or retype it himself.
---

# Notes.app bridge

Morgan's Mac (this box, OMEGA/macminim4) stores Notes.app content in
`~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite`. This
tool reads that store **directly** — no AppleScript, no launching or
foregrounding Notes.app — per the standing GUI SOP on this machine (agents
never pop windows on Morgan's daily-driver). Note bodies are gzipped
protobuf blobs; the tool walks the protobuf wire format generically (no
`.proto` schema needed) to pull out the plaintext.

Read-only for `list` / `get` / `search`. `create` is the one write path and
uses AppleScript (there's no safe way to insert into Notes' CloudKit-synced
store directly) — it still runs **without** `activate`, so it does not
foreground the app.

## Find a note

```
python3 ~/.claude/scripts/notes.py list [query]
```

Prints `id<TAB>title<TAB>[folder]<TAB>modified-date`, newest first. With a
query, matches title first, and falls back to a body scan if the title
doesn't match — so `list "cause number"` finds a note by content even if
the title doesn't mention it.

## Search note bodies

```
python3 ~/.claude/scripts/notes.py search <text>
```

Prints `id<TAB>title<TAB>[folder]<TAB>...snippet...` for every note whose
title or body contains `text`.

## Get one note's full text

```
python3 ~/.claude/scripts/notes.py get <title-or-id>
```

Prints the note's full plaintext to stdout, nothing else. Pass the numeric
id (from `list`/`search`) to be unambiguous, or a title/substring — if more
than one note matches, it lists the candidates on stderr and exits 2 rather
than guessing; re-run with the numeric id.

**These are Morgan's personal notes — don't paste retrieved text into a
report/chat message beyond what he actually asked to see, and never write
note bodies to a file.** Capture in a shell variable if you need to pipe it
onward:

```
BODY=$(python3 ~/.claude/scripts/notes.py get 847)
```

## Create a note (write path — use only when explicitly asked)

```
python3 ~/.claude/scripts/notes.py create <title> <body>
```

Creates a new note in the default "Notes" folder via AppleScript
(no `activate`). This is the only mutating command in this tool; everything
else is read-only.

## Access method / auth

Direct SQLite read of `NoteStore.sqlite` — no Full Disk Access prompt was
required when this was built and verified (this Mac's Terminal/Claude Code
process already had the necessary access). If a future macOS update or a
different calling process hits a permission error reading that path, grant
Full Disk Access the same one-time way as the Messages/`chat.db` bridge:
System Settings → Privacy & Security → Full Disk Access → enable the
terminal app Claude Code runs in.

## Not reachable via this tool

- Password-protected notes: the note body is encrypted in the store; `get`
  will report "no extractable text" for these rather than guess.
- Notes that are attachment-only (a photo/PDF/scan with no typed text) have
  little or nothing for `_longest_text` to extract.
- Notes still syncing from iCloud that haven't landed in the local
  `NoteStore.sqlite` yet won't show up until they do.

## Files

- `~/.claude/scripts/notes.py` — the tool (`list` / `get` / `search` /
  `create`), read-only except `create`, never logs or persists a note body.
