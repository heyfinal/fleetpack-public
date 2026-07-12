#!/usr/bin/env python3
"""notes.py — read-only bridge into Morgan's Apple Notes.app on this Mac, for
agents that need to look something up he already wrote down instead of
asking him to repeat it.

Reads the Notes SQLite store directly (~/Library/Group Containers/
group.com.apple.notes/NoteStore.sqlite) — no AppleScript, no launching or
foregrounding Notes.app (GUI SOP on this box). Note bodies are stored as
gzipped protobuf blobs; this parses just enough of the protobuf wire format
(varint tag/length walk, no .proto schema needed) to pull out the plaintext.

Usage:
  notes.py list [query]              titles + folder + modified date, optionally
                                      filtered by a substring in title or body
  notes.py get <title-or-id>         full text of one note
  notes.py search <text>             notes whose body contains text: title + snippet
  notes.py create <title> <body>     create a new note (WRITE — not default; see below)

Read-only for list/get/search. `create` is the one write path, used only when
explicitly asked to save something. Never logs/persists note body content
anywhere but the immediate caller's stdout.
"""
from __future__ import annotations

import gzip
import os
import sqlite3
import subprocess
import sys

STORE = os.path.expanduser(
    "~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite"
)
# Notes/Core Data epoch is 2001-01-01, not the Unix epoch.
CORE_DATA_EPOCH = 978307200


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(f"file:{STORE}?mode=ro", uri=True)


def _read_varint(buf: bytes, i: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return result, i


def _longest_text(buf: bytes) -> str:
    """Walk protobuf wire bytes depth-first; return the longest field that
    decodes cleanly as mostly-printable UTF-8 — that's the note body text.
    No .proto schema needed: Notes' body is always the single largest
    UTF-8-decodable length-delimited field in the tree."""
    best = ""
    i, n = 0, len(buf)
    try:
        while i < n:
            tag, i = _read_varint(buf, i)
            wire = tag & 7
            if wire == 0:
                _, i = _read_varint(buf, i)
            elif wire == 1:
                i += 8
            elif wire == 5:
                i += 4
            elif wire == 2:
                ln, i = _read_varint(buf, i)
                if ln < 0 or i + ln > n:
                    break
                chunk = buf[i:i + ln]
                i += ln
                try:
                    txt = chunk.decode("utf-8")
                    printable = sum(1 for c in txt if c.isprintable() or c in "\n\t")
                    if txt and printable / len(txt) > 0.85 and len(txt) > len(best):
                        best = txt
                except UnicodeDecodeError:
                    pass
                sub = _longest_text(chunk)
                if len(sub) > len(best):
                    best = sub
            else:
                break
    except IndexError:
        pass
    return best


def _note_body(cur: sqlite3.Cursor, note_pk: int) -> str:
    cur.execute("SELECT ZDATA FROM ZICNOTEDATA WHERE ZNOTE=?", (note_pk,))
    row = cur.fetchone()
    if not row or not row[0]:
        return ""
    try:
        data = gzip.decompress(row[0])
    except OSError:
        return ""
    return _longest_text(data)


def _list_rows(cur: sqlite3.Cursor):
    cur.execute("""
        SELECT n.Z_PK, n.ZTITLE1, f.ZTITLE2,
               datetime(n.ZMODIFICATIONDATE1 + ?, 'unixepoch')
        FROM ZICCLOUDSYNCINGOBJECT n
        LEFT JOIN ZICCLOUDSYNCINGOBJECT f ON f.Z_PK = n.ZFOLDER
        WHERE n.ZTITLE1 IS NOT NULL
          AND (n.ZMARKEDFORDELETION IS NULL OR n.ZMARKEDFORDELETION = 0)
        ORDER BY n.ZMODIFICATIONDATE1 DESC
    """, (CORE_DATA_EPOCH,))
    return cur.fetchall()


def cmd_list(query: str | None) -> int:
    con = _connect()
    cur = con.cursor()
    rows = _list_rows(cur)
    q = query.lower() if query else None
    shown = 0
    for pk, title, folder, mtime in rows:
        if q:
            hit = q in (title or "").lower()
            if not hit:
                # fall back to a body scan only when the title doesn't match
                hit = q in _note_body(cur, pk).lower()
            if not hit:
                continue
        print(f"{pk}\t{title}\t[{folder or 'Notes'}]\t{mtime}")
        shown += 1
    if not shown:
        print("(no matching notes)")
    return 0


def _resolve_note(cur: sqlite3.Cursor, title_or_id: str):
    if title_or_id.isdigit():
        cur.execute(
            "SELECT Z_PK, ZTITLE1 FROM ZICCLOUDSYNCINGOBJECT WHERE Z_PK=?",
            (int(title_or_id),),
        )
        row = cur.fetchone()
        return [row] if row else []
    cur.execute(
        "SELECT Z_PK, ZTITLE1 FROM ZICCLOUDSYNCINGOBJECT "
        "WHERE ZTITLE1 = ? AND (ZMARKEDFORDELETION IS NULL OR ZMARKEDFORDELETION = 0)",
        (title_or_id,),
    )
    exact = cur.fetchall()
    if exact:
        return exact
    cur.execute(
        "SELECT Z_PK, ZTITLE1 FROM ZICCLOUDSYNCINGOBJECT "
        "WHERE ZTITLE1 LIKE ? AND (ZMARKEDFORDELETION IS NULL OR ZMARKEDFORDELETION = 0)",
        (f"%{title_or_id}%",),
    )
    return cur.fetchall()


def cmd_get(title_or_id: str) -> int:
    con = _connect()
    cur = con.cursor()
    matches = _resolve_note(cur, title_or_id)
    if not matches:
        print(f"notes: no note found matching {title_or_id!r}", file=sys.stderr)
        return 1
    if len(matches) > 1:
        print(f"notes: {len(matches)} notes match {title_or_id!r} — "
              f"disambiguate with the numeric id:", file=sys.stderr)
        for pk, title in matches:
            print(f"  {pk}\t{title}", file=sys.stderr)
        return 2
    pk, title = matches[0]
    body = _note_body(cur, pk)
    if not body:
        print(f"notes: note {pk!r} ({title!r}) has no extractable text "
              f"— may be password-protected or attachment-only.", file=sys.stderr)
        return 3
    print(body)
    return 0


def cmd_search(text: str) -> int:
    con = _connect()
    cur = con.cursor()
    q = text.lower()
    rows = _list_rows(cur)
    hits = 0
    for pk, title, folder, mtime in rows:
        body = _note_body(cur, pk)
        if q in body.lower() or q in (title or "").lower():
            idx = body.lower().find(q)
            if idx >= 0:
                start = max(0, idx - 40)
                snippet = body[start:idx + len(text) + 40].replace("\n", " ")
            else:
                snippet = body[:80].replace("\n", " ")
            print(f"{pk}\t{title}\t[{folder or 'Notes'}]\t...{snippet}...")
            hits += 1
    if not hits:
        print("(no matches)")
    return 0


def cmd_create(title: str, body: str) -> int:
    # Write path — AppleScript is correct here (there is no safe direct-DB
    # insert into Notes' CloudKit-synced store). Runs WITHOUT `activate` so
    # it doesn't foreground Notes.app, per GUI SOP.
    script = f'''
    tell application "Notes"
        tell account "iCloud"
            make new note at folder "Notes" with properties {{name:{_applescript_str(title)}, body:{_applescript_str(title + "\n\n" + body)}}}
        end tell
    end tell
    '''
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        print(f"notes: create failed: {proc.stderr.strip()}", file=sys.stderr)
        return proc.returncode
    print("created")
    return 0


def _applescript_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    if not os.path.exists(STORE):
        print(f"notes: store not found at {STORE}", file=sys.stderr)
        return 1
    cmd = args[0]
    if cmd == "list":
        return cmd_list(args[1] if len(args) > 1 else None)
    if cmd == "get":
        if len(args) < 2:
            print("usage: notes.py get <title-or-id>", file=sys.stderr)
            return 2
        return cmd_get(" ".join(args[1:]))
    if cmd == "search":
        if len(args) < 2:
            print("usage: notes.py search <text>", file=sys.stderr)
            return 2
        return cmd_search(" ".join(args[1:]))
    if cmd == "create":
        if len(args) < 3:
            print("usage: notes.py create <title> <body>", file=sys.stderr)
            return 2
        return cmd_create(args[1], " ".join(args[2:]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
