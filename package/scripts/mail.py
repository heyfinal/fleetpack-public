#!/usr/bin/env python3
"""mail.py — read-only bridge into Morgan's Apple Mail.app on this Mac, for
agents that need to check or search his mail without asking him to relay it.

Reads Mail's own SQLite index directly (~/Library/Mail/V*/MailData/
"Envelope Index") for headers/listing/search — no AppleScript, no launching
or foregrounding Mail.app (GUI SOP on this box). Full message bodies aren't
in that index; `get` locates the matching .emlx file on disk (Mail names
each message file after its Envelope Index ROWID) and parses it as RFC822.

Usage:
  mail.py list [mailbox] [--limit N]   recent headers: date, from, subject
                                        (default limit 25; mailbox = substring
                                        match against account/folder path)
  mail.py search <text>                headers where subject/sender/preview
                                        contain text
  mail.py get <id-or-subject>          full body of one message

Read-only. No send/draft/delete — sending mail is external messaging and
gated separately; this tool doesn't implement it at all. Never logs or
persists message body content anywhere but the immediate caller's stdout.
"""
from __future__ import annotations

import glob
import html
import os
import re
import sqlite3
import subprocess
import sys
from email import message_from_bytes
from email.message import Message
from html.parser import HTMLParser

MAIL_ROOT = os.path.expanduser("~/Library/Mail")


def _find_index() -> str | None:
    matches = glob.glob(os.path.join(MAIL_ROOT, "V*", "MailData", "Envelope Index"))
    return matches[0] if matches else None


def _connect():
    idx = _find_index()
    if not idx:
        return None
    return sqlite3.connect(f"file:{idx}?mode=ro", uri=True)


def _friendly_mailbox(url: str) -> str:
    # imap://<account-uuid>/INBOX -> "INBOX" ; keep it short, drop the uuid.
    m = re.match(r"^\w+://[0-9A-Fa-f-]+/(.*)$", url or "")
    path = m.group(1) if m else (url or "")
    return html.unescape(path.replace("%20", " ").replace("%5B", "[").replace("%5D", "]"))


_LIST_SQL = """
    SELECT m.ROWID, mb.url,
           datetime(m.date_received, 'unixepoch'),
           a.address, a.comment, sub.subject
    FROM messages m
    LEFT JOIN mailboxes mb ON mb.ROWID = m.mailbox
    LEFT JOIN addresses a ON a.ROWID = m.sender
    LEFT JOIN subjects sub ON sub.ROWID = m.subject
    WHERE m.deleted = 0
"""


def cmd_list(mailbox: str | None, limit: int) -> int:
    con = _connect()
    if not con:
        print("mail: no Envelope Index found under ~/Library/Mail/V*/MailData/", file=sys.stderr)
        return 1
    cur = con.cursor()
    sql = _LIST_SQL
    params: list = []
    if mailbox:
        sql += " AND mb.url LIKE ?"
        params.append(f"%{mailbox}%")
    sql += " ORDER BY m.date_received DESC LIMIT ?"
    params.append(limit)
    cur.execute(sql, params)
    rows = cur.fetchall()
    if not rows:
        print("(no matching messages)")
        return 0
    for rowid, url, dt, addr, name, subj in rows:
        frm = f"{name} <{addr}>" if name else (addr or "?")
        print(f"{rowid}\t{dt}\t{frm}\t{_friendly_mailbox(url)}\t{subj or '(no subject)'}")
    return 0


def cmd_search(text: str, limit: int = 50) -> int:
    con = _connect()
    if not con:
        print("mail: no Envelope Index found under ~/Library/Mail/V*/MailData/", file=sys.stderr)
        return 1
    cur = con.cursor()
    q = f"%{text}%"
    cur.execute(_LIST_SQL.replace(
        "LEFT JOIN subjects sub ON sub.ROWID = m.subject",
        "LEFT JOIN subjects sub ON sub.ROWID = m.subject "
        "LEFT JOIN summaries sm ON sm.ROWID = m.summary"
    ) + " AND (sub.subject LIKE ? OR a.address LIKE ? OR a.comment LIKE ? OR sm.summary LIKE ?)"
      + " ORDER BY m.date_received DESC LIMIT ?",
        [q, q, q, q, limit])
    rows = cur.fetchall()
    if not rows:
        print("(no matches)")
        return 0
    for rowid, url, dt, addr, name, subj in rows:
        frm = f"{name} <{addr}>" if name else (addr or "?")
        print(f"{rowid}\t{dt}\t{frm}\t{_friendly_mailbox(url)}\t{subj or '(no subject)'}")
    return 0


def _resolve_message(cur: sqlite3.Cursor, id_or_subject: str):
    if id_or_subject.isdigit():
        cur.execute(_LIST_SQL.replace("WHERE m.deleted = 0", "WHERE m.deleted = 0 AND m.ROWID = ?"),
                    [int(id_or_subject)])
        return cur.fetchall()
    cur.execute(_LIST_SQL + " AND sub.subject LIKE ? ORDER BY m.date_received DESC", [f"%{id_or_subject}%"])
    return cur.fetchall()


class _TextExtractor(HTMLParser):
    """Stdlib-only HTML-to-text fallback for messages with no text/plain part."""
    def __init__(self):
        super().__init__()
        self.chunks: list[str] = []
        self._skip = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip = True
        if tag in ("br", "p", "div", "tr", "li"):
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = False

    def handle_data(self, data):
        if not self._skip:
            self.chunks.append(data)


def _html_to_text(raw: str) -> str:
    p = _TextExtractor()
    p.feed(raw)
    text = "".join(p.chunks)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _extract_body(msg: Message) -> str:
    if msg.is_multipart():
        plain = html_part = None
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain" and plain is None:
                plain = part
            elif ctype == "text/html" and html_part is None:
                html_part = part
        part = plain or html_part
        if part is None:
            return "(no text part found)"
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        return _html_to_text(text) if part is html_part else text
    else:
        payload = msg.get_payload(decode=True) or b""
        text = payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
        if msg.get_content_type() == "text/html":
            text = _html_to_text(text)
        return text


def _find_emlx(rowid: int) -> str | None:
    for pattern in (f"{rowid}.emlx", f"{rowid}.partial.emlx"):
        matches = glob.glob(os.path.join(MAIL_ROOT, "V*", "**", pattern), recursive=True)
        if matches:
            return matches[0]
    return None


def _parse_emlx(path: str) -> Message:
    raw = open(path, "rb").read()
    nl = raw.index(b"\n")
    count = int(raw[:nl].strip())
    return message_from_bytes(raw[nl + 1:nl + 1 + count])


def cmd_get(id_or_subject: str) -> int:
    con = _connect()
    if not con:
        print("mail: no Envelope Index found under ~/Library/Mail/V*/MailData/", file=sys.stderr)
        return 1
    cur = con.cursor()
    matches = _resolve_message(cur, id_or_subject)
    if not matches:
        print(f"mail: no message found matching {id_or_subject!r}", file=sys.stderr)
        return 1
    if len(matches) > 1:
        print(f"mail: {len(matches)} messages match {id_or_subject!r} — "
              f"disambiguate with the numeric id:", file=sys.stderr)
        for rowid, url, dt, addr, name, subj in matches[:15]:
            print(f"  {rowid}\t{dt}\t{addr}\t{subj}", file=sys.stderr)
        return 2

    rowid, url, dt, addr, name, subj = matches[0]
    print(f"Date: {dt}")
    print(f"From: {name} <{addr}>" if name else f"From: {addr}")
    print(f"Subject: {subj}")
    print(f"Mailbox: {_friendly_mailbox(url)}")
    print()

    path = _find_emlx(rowid)
    if path:
        try:
            msg = _parse_emlx(path)
            print(_extract_body(msg))
            if path.endswith(".partial.emlx"):
                print("\n[mail: this message was only partially downloaded — "
                      "body may be incomplete]", file=sys.stderr)
            return 0
        except Exception as e:
            print(f"mail: failed to parse {path}: {e}", file=sys.stderr)

    # Fallback: Spotlight-indexed preview text, capped ~1500 chars by Mail itself.
    cur.execute("""
        SELECT sm.summary FROM messages m
        LEFT JOIN summaries sm ON sm.ROWID = m.summary
        WHERE m.ROWID = ?
    """, (rowid,))
    row = cur.fetchone()
    if row and row[0]:
        print(row[0])
        print("\n[mail: source .emlx not found on disk — showing indexed "
              "preview text, which may be truncated]", file=sys.stderr)
        return 0
    print("mail: no body available (source file missing, no indexed preview)", file=sys.stderr)
    return 3


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = args[0]
    if cmd == "list":
        rest = args[1:]
        limit = 25
        if "--limit" in rest:
            i = rest.index("--limit")
            limit = int(rest[i + 1])
            del rest[i:i + 2]
        mailbox = rest[0] if rest else None
        return cmd_list(mailbox, limit)
    if cmd == "search":
        if len(args) < 2:
            print("usage: mail.py search <text>", file=sys.stderr)
            return 2
        return cmd_search(" ".join(args[1:]))
    if cmd == "get":
        if len(args) < 2:
            print("usage: mail.py get <id-or-subject>", file=sys.stderr)
            return 2
        return cmd_get(" ".join(args[1:]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
