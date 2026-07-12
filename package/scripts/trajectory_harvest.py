#!/usr/bin/env python3
"""
trajectory_harvest.py — Phase 1 of the self-evolution upgrade.

Harvests Claude Code session transcripts (~/.claude/projects/-Users-morgan/*.jsonl)
into training-grade tool-calling trajectories in Hermes' ShareGPT schema, appends
them to ~/.claude/learning/trajectories/trajectories.jsonl and indexes them into a
sqlite db. Idempotent (session-id + content-hash dedup), incremental, self-contained.

Does NOT touch observe.py, evolve_runner.py, or the politeness gate.

Modes:
  (default)            incremental harvest of new/changed sessions
  --since <ISO8601>    only sessions whose latest timestamp >= cutoff
  --rebuild            wipe trajectories.jsonl + db and re-harvest everything
  --stats              print corpus summary and exit (no harvest)
  --example [N]        print one full trajectory (smallest if no id) and exit
  --install-launchd    install daily incremental launchd job and exit
  --uninstall          remove trajectories/ dir + launchd job and exit
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
PROJECTS_GLOB = os.path.join(HOME, ".claude/projects/-Users-morgan/*.jsonl")
LEARN_DIR = os.path.join(HOME, ".claude/learning")
TRAJ_DIR = os.path.join(LEARN_DIR, "trajectories")
TRAJ_JSONL = os.path.join(TRAJ_DIR, "trajectories.jsonl")
TRAJ_DB = os.path.join(TRAJ_DIR, "trajectories.db")
LAUNCHD_LABEL = "com.fleetops.claude.trajectory"
LAUNCHD_PLIST = os.path.join(HOME, "Library/LaunchAgents", LAUNCHD_LABEL + ".plist")

TOOL_RESULT_CAP = 4096  # bytes; truncate long tool_result content
SELF = os.path.abspath(__file__)

# Canonical tool key set so the corpus loads cleanly as a HF dataset (zero-default
# normalization). Discovered tools are unioned in at harvest time, but seeding the
# common Claude Code tools guarantees a stable schema across trajectories.
CANONICAL_TOOLS = [
    "Bash", "Read", "Edit", "Write", "Glob", "Grep", "LS", "MultiEdit",
    "NotebookEdit", "Task", "Agent", "TodoWrite", "WebFetch", "WebSearch",
    "ToolSearch", "Skill",
]

# ---------------------------------------------------------------------------
# deps (only sqlite3/json/stdlib used; kept here for the self-install contract)
# ---------------------------------------------------------------------------
def ensure_deps() -> None:
    """No third-party deps are required (stdlib only). If future deps are added,
    install them via uv into a local venv — never system pip / --break-system-packages."""
    return


# ---------------------------------------------------------------------------
# transcript parsing
# ---------------------------------------------------------------------------
def _iso(ts) -> str:
    if not ts:
        return ""
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    return str(ts)


def _truncate(s: str) -> str:
    b = s.encode("utf-8", "replace")
    if len(b) <= TOOL_RESULT_CAP:
        return s
    head = b[:TOOL_RESULT_CAP].decode("utf-8", "ignore")
    return head + f"\n[truncated {len(b) - TOOL_RESULT_CAP} bytes]"


def _flatten_result_content(content) -> str:
    """Normalize a tool_result.content (str | list[block]) to a single string.
    Images are NEVER embedded — replaced with a placeholder."""
    if isinstance(content, str):
        return _truncate(content)
    if isinstance(content, list):
        parts = []
        for b in content:
            if not isinstance(b, dict):
                parts.append(_truncate(str(b)))
                continue
            t = b.get("type")
            if t == "text":
                parts.append(b.get("text", ""))
            elif t == "image":
                src = b.get("source", {}) or {}
                mt = src.get("media_type", "image")
                parts.append(f"[image omitted: {mt}]")
            elif t == "tool_reference":
                parts.append(f"[tool_reference: {b.get('tool_name', '?')}]")
            else:
                parts.append(_truncate(json.dumps(b, default=str)))
        return _truncate("\n".join(parts))
    return _truncate(json.dumps(content, default=str))


def parse_session(path: str):
    """Parse one Claude Code transcript file into a normalized event stream.

    Returns (session_id, model, completed, conversations, enrichment, latest_ts)
    or None if the file has no usable assistant/user turns.
    """
    records = []
    with open(path, "r", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    session_id = os.path.splitext(os.path.basename(path))[0]
    model_counter: dict = {}
    last_assistant_stop = None
    latest_ts = None

    conversations = []
    # enrichment accumulators
    tool_stats: dict = {}
    tool_error_counts: dict = {}
    toolsets = set()
    api_calls = 0
    gpt_turns = 0
    gpt_with_think = 0
    # map tool_use_id -> tool name so we can attribute results / count success
    pending_tool_names: dict = {}

    def bump(tool, ok):
        e = tool_stats.setdefault(tool, {"count": 0, "success": 0, "failure": 0})
        e["count"] += 1
        if ok:
            e["success"] += 1
        else:
            e["failure"] += 1
            tool_error_counts[tool] = tool_error_counts.get(tool, 0) + 1

    seen_system = False
    for o in records:
        t = o.get("type")
        ts = o.get("timestamp")
        if ts:
            latest_ts = ts
        m = o.get("message")

        if t == "system":
            # Claude Code system records carry hook summaries / level, not the
            # canonical system prompt. Emit at most one lightweight system turn.
            if not seen_system:
                sub = o.get("subtype")
                content = o.get("content")
                if isinstance(content, str) and content.strip():
                    conversations.append({"from": "system", "value": content.strip()})
                    seen_system = True
                elif sub:
                    # skip noise like stop_hook_summary unless it carries content
                    pass
            continue

        if t == "user" and isinstance(m, dict):
            c = m.get("content")
            if isinstance(c, str):
                if c.strip():
                    conversations.append({"from": "human", "value": c})
            elif isinstance(c, list):
                # may contain tool_result(s) and/or text
                tool_msgs = []
                text_parts = []
                for b in c:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_result":
                        tuid = b.get("tool_use_id", "")
                        name = pending_tool_names.get(tuid, "")
                        is_err = bool(b.get("is_error"))
                        flat = _flatten_result_content(b.get("content"))
                        # attribute success/failure to the originating tool_use
                        if name:
                            bump(name, not is_err)
                        payload = {
                            "tool_call_id": tuid,
                            "name": name,
                            "content": flat,
                        }
                        if is_err:
                            payload["is_error"] = True
                        tool_msgs.append(
                            "<tool_response>"
                            + json.dumps(payload, ensure_ascii=False)
                            + "</tool_response>"
                        )
                    elif b.get("type") == "text":
                        text_parts.append(b.get("text", ""))
                if tool_msgs:
                    conversations.append({"from": "tool", "value": "\n".join(tool_msgs)})
                # bare user text accompanying tool results (rare) -> human turn
                joined = "".join(tp for tp in text_parts if tp.strip())
                if joined:
                    conversations.append({"from": "human", "value": joined})
            continue

        if t == "assistant" and isinstance(m, dict):
            mdl = m.get("model")
            if mdl:
                model_counter[mdl] = model_counter.get(mdl, 0) + 1
            sr = m.get("stop_reason")
            if sr is not None:
                last_assistant_stop = sr
            api_calls += 1

            c = m.get("content")
            think_parts = []
            text_parts = []
            tool_calls = []
            if isinstance(c, list):
                for b in c:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "thinking":
                        th = b.get("thinking", "")
                        if th and th.strip():
                            think_parts.append(th)
                    elif bt == "redacted_thinking":
                        think_parts.append("[redacted_thinking]")
                    elif bt == "text":
                        text_parts.append(b.get("text", ""))
                    elif bt == "tool_use":
                        name = b.get("name", "")
                        pending_tool_names[b.get("id", "")] = name
                        toolsets.add(name)
                        tool_calls.append(
                            "<tool_call>"
                            + json.dumps(
                                {"name": name, "arguments": b.get("input", {})},
                                ensure_ascii=False,
                            )
                            + "</tool_call>"
                        )
            elif isinstance(c, str):
                text_parts.append(c)

            think_block = "\n".join(think_parts).strip()
            # GUARANTEE every gpt turn has a <think> block
            value_parts = [f"<think>{think_block}</think>"]
            body = "".join(text_parts).strip()
            if body:
                value_parts.append(body)
            value_parts.extend(tool_calls)
            conversations.append({"from": "gpt", "value": "\n".join(value_parts)})

            gpt_turns += 1
            if think_block:
                gpt_with_think += 1
            continue

    if not conversations or gpt_turns == 0:
        return None

    # pick session model = most frequent real assistant model
    real = {k: v for k, v in model_counter.items() if k and k != "<synthetic>"}
    pool = real or model_counter
    model = max(pool, key=pool.get) if pool else "unknown"
    if model in ("<synthetic>", "unknown"):
        model = "anthropic/unknown"
    elif "/" not in model and not model.startswith("deepseek"):
        model = "anthropic/" + model  # provider/model per Hermes schema

    completed = last_assistant_stop in ("end_turn", "stop_sequence")

    # normalize tool_stats to canonical union key set with zero defaults
    all_tools = set(CANONICAL_TOOLS) | set(tool_stats) | toolsets
    norm_stats = {}
    for tool in sorted(all_tools):
        e = tool_stats.get(tool, {"count": 0, "success": 0, "failure": 0})
        norm_stats[tool] = {
            "count": e.get("count", 0),
            "success": e.get("success", 0),
            "failure": e.get("failure", 0),
        }

    total_tool_calls = sum(s["count"] for s in norm_stats.values())
    enrichment = {
        "tool_stats": norm_stats,
        "toolsets_used": sorted(toolsets),
        "api_calls": api_calls,
        "tool_error_counts": dict(sorted(tool_error_counts.items())),
        "turn_count": len(conversations),
        "tool_calls": total_tool_calls,
        "reasoning_coverage": round(gpt_with_think / gpt_turns, 4) if gpt_turns else 0.0,
    }

    return session_id, model, completed, conversations, enrichment, latest_ts


def build_trajectory(parsed) -> dict:
    session_id, model, completed, conversations, enrichment, latest_ts = parsed
    return {
        "conversations": conversations,
        "timestamp": _iso(latest_ts) or datetime.now(timezone.utc).isoformat(),
        "model": model,
        "completed": completed,
        "session_id": session_id,
        **enrichment,
    }


# ---------------------------------------------------------------------------
# sqlite index
# ---------------------------------------------------------------------------
def db_connect() -> sqlite3.Connection:
    os.makedirs(TRAJ_DIR, exist_ok=True)
    con = sqlite3.connect(TRAJ_DB)
    con.execute(
        """CREATE TABLE IF NOT EXISTS trajectories (
            session_id TEXT PRIMARY KEY,
            timestamp TEXT,
            model TEXT,
            turn_count INTEGER,
            tool_calls INTEGER,
            reasoning_coverage REAL,
            completed INTEGER,
            content_hash TEXT,
            json TEXT
        )"""
    )
    con.commit()
    return con


def upsert(con: sqlite3.Connection, traj: dict, blob: str, chash: str) -> None:
    con.execute(
        """INSERT INTO trajectories
           (session_id,timestamp,model,turn_count,tool_calls,reasoning_coverage,completed,content_hash,json)
           VALUES (?,?,?,?,?,?,?,?,?)
           ON CONFLICT(session_id) DO UPDATE SET
             timestamp=excluded.timestamp, model=excluded.model,
             turn_count=excluded.turn_count, tool_calls=excluded.tool_calls,
             reasoning_coverage=excluded.reasoning_coverage, completed=excluded.completed,
             content_hash=excluded.content_hash, json=excluded.json""",
        (
            traj["session_id"], traj["timestamp"], traj["model"],
            traj["turn_count"], traj["tool_calls"], traj["reasoning_coverage"],
            1 if traj["completed"] else 0, chash, blob,
        ),
    )


def rewrite_jsonl(con: sqlite3.Connection) -> None:
    """Rewrite trajectories.jsonl from the db so it stays the single source of
    truth and never accumulates duplicates."""
    os.makedirs(TRAJ_DIR, exist_ok=True)
    rows = con.execute(
        "SELECT json FROM trajectories ORDER BY timestamp"
    ).fetchall()
    tmp = TRAJ_JSONL + ".tmp"
    with open(tmp, "w") as fh:
        for (blob,) in rows:
            fh.write(blob + "\n")
    os.replace(tmp, TRAJ_JSONL)


# ---------------------------------------------------------------------------
# harvest driver
# ---------------------------------------------------------------------------
def harvest(rebuild: bool = False, since: str | None = None) -> dict:
    ensure_deps()
    os.makedirs(TRAJ_DIR, exist_ok=True)
    if rebuild:
        for p in (TRAJ_JSONL, TRAJ_DB):
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
    con = db_connect()
    existing = {
        sid: ch
        for sid, ch in con.execute("SELECT session_id, content_hash FROM trajectories")
    }
    cutoff = None
    if since:
        try:
            cutoff = datetime.fromisoformat(since.replace("Z", "+00:00"))
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=timezone.utc)
        except ValueError:
            print(f"bad --since value: {since}", file=sys.stderr)
            sys.exit(2)

    added = updated = skipped = errors = 0
    for path in sorted(glob.glob(PROJECTS_GLOB)):
        try:
            if cutoff is not None:
                mtime = datetime.fromtimestamp(os.path.getmtime(path), tz=timezone.utc)
                if mtime < cutoff:
                    skipped += 1
                    continue
            parsed = parse_session(path)
            if parsed is None:
                skipped += 1
                continue
            traj = build_trajectory(parsed)
            blob = json.dumps(traj, ensure_ascii=False)
            chash = hashlib.sha256(blob.encode("utf-8")).hexdigest()
            sid = traj["session_id"]
            prev = existing.get(sid)
            if prev == chash:
                skipped += 1
                continue
            upsert(con, traj, blob, chash)
            if prev is None:
                added += 1
            else:
                updated += 1
            existing[sid] = chash
        except Exception as e:  # noqa: BLE001 — one bad transcript must not kill the run
            errors += 1
            print(f"error on {os.path.basename(path)}: {e}", file=sys.stderr)
    con.commit()
    rewrite_jsonl(con)
    total = con.execute("SELECT COUNT(*) FROM trajectories").fetchone()[0]
    con.close()
    return {"added": added, "updated": updated, "skipped": skipped,
            "errors": errors, "total": total}


# ---------------------------------------------------------------------------
# stats / example
# ---------------------------------------------------------------------------
def stats() -> None:
    if not os.path.exists(TRAJ_DB):
        print("no corpus yet — run a harvest first")
        return
    con = db_connect()
    rows = con.execute("SELECT json FROM trajectories").fetchall()
    n = len(rows)
    if n == 0:
        print("0 trajectories")
        return
    total_calls = 0
    cov_sum = 0.0
    hist: dict = {}
    models: dict = {}
    completed = 0
    tmin = tmax = None
    for (blob,) in rows:
        t = json.loads(blob)
        total_calls += t.get("tool_calls", 0)
        cov_sum += t.get("reasoning_coverage", 0.0)
        completed += 1 if t.get("completed") else 0
        models[t["model"]] = models.get(t["model"], 0) + 1
        for tool, s in t.get("tool_stats", {}).items():
            if s["count"]:
                hist[tool] = hist.get(tool, 0) + s["count"]
        ts = t.get("timestamp", "")
        if ts:
            tmin = ts if tmin is None or ts < tmin else tmin
            tmax = ts if tmax is None or ts > tmax else tmax
    con.close()
    print("=" * 56)
    print("TRAJECTORY CORPUS STATS")
    print("=" * 56)
    print(f"trajectories      : {n}")
    print(f"completed         : {completed} ({completed*100//n}%)")
    print(f"total tool calls  : {total_calls}")
    print(f"mean reasoning cov: {cov_sum / n:.3f}")
    print(f"date range        : {tmin}  ->  {tmax}")
    print(f"models            : " + ", ".join(f"{k}={v}" for k, v in sorted(models.items(), key=lambda x: -x[1])))
    print("per-tool histogram (top 20):")
    for tool, c in sorted(hist.items(), key=lambda x: -x[1])[:20]:
        print(f"  {tool:<28} {c}")


def example(session_id: str | None) -> None:
    if not os.path.exists(TRAJ_DB):
        print("no corpus yet — run a harvest first")
        return
    con = db_connect()
    if session_id:
        row = con.execute(
            "SELECT json FROM trajectories WHERE session_id=?", (session_id,)
        ).fetchone()
    else:
        # smallest non-trivial: fewest turns but >=4
        row = con.execute(
            "SELECT json FROM trajectories WHERE turn_count>=4 ORDER BY turn_count ASC LIMIT 1"
        ).fetchone()
        if not row:
            row = con.execute(
                "SELECT json FROM trajectories ORDER BY turn_count ASC LIMIT 1"
            ).fetchone()
    con.close()
    if not row:
        print("no trajectory found")
        return
    print(json.dumps(json.loads(row[0]), indent=2, ensure_ascii=False))


# ---------------------------------------------------------------------------
# launchd install / uninstall
# ---------------------------------------------------------------------------
def install_launchd() -> None:
    os.makedirs(os.path.dirname(LAUNCHD_PLIST), exist_ok=True)
    py = sys.executable
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LAUNCHD_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{py}</string>
    <string>{SELF}</string>
    <string>--since</string>
    <string>__YESTERDAY__</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>5</integer><key>Minute</key><integer>15</integer></dict>
  <key>Nice</key><integer>10</integer>
  <key>RunAtLoad</key><false/>
  <key>StandardOutPath</key><string>{TRAJ_DIR}/harvest.log</string>
  <key>StandardErrorPath</key><string>{TRAJ_DIR}/harvest.err</string>
</dict>
</plist>
"""
    # We can't compute "yesterday" at plist-write time and have it stay correct,
    # so use a tiny self-dispatch: the job runs with a fixed lookback flag instead.
    plist = plist.replace(
        "<string>--since</string>\n    <string>__YESTERDAY__</string>",
        "<string>--since-days</string>\n    <string>2</string>",
    )
    os.makedirs(TRAJ_DIR, exist_ok=True)
    with open(LAUNCHD_PLIST, "w") as fh:
        fh.write(plist)
    subprocess.run(["launchctl", "unload", LAUNCHD_PLIST],
                   capture_output=True, check=False)
    r = subprocess.run(["launchctl", "load", LAUNCHD_PLIST],
                       capture_output=True, text=True, check=False)
    if r.returncode != 0:
        print(f"launchctl load warning: {r.stderr.strip()}", file=sys.stderr)
    print(f"installed launchd job {LAUNCHD_LABEL} -> {LAUNCHD_PLIST}")
    print("schedule: daily 05:15, incremental (--since-days 2), nice 10")


def uninstall() -> None:
    import shutil
    if os.path.exists(LAUNCHD_PLIST):
        subprocess.run(["launchctl", "unload", LAUNCHD_PLIST],
                       capture_output=True, check=False)
        os.remove(LAUNCHD_PLIST)
        print(f"removed launchd job {LAUNCHD_LABEL}")
    if os.path.isdir(TRAJ_DIR):
        shutil.rmtree(TRAJ_DIR)
        print(f"removed {TRAJ_DIR}")
    print("uninstall complete")


# ---------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="Claude Code trajectory harvester")
    ap.add_argument("--rebuild", action="store_true", help="wipe + re-harvest all")
    ap.add_argument("--since", metavar="ISO8601", help="only sessions modified >= cutoff")
    ap.add_argument("--since-days", type=int, metavar="N",
                    help="incremental: sessions modified within last N days")
    ap.add_argument("--stats", action="store_true", help="print corpus summary and exit")
    ap.add_argument("--example", nargs="?", const="__SMALLEST__", metavar="SESSION_ID",
                    help="print one full trajectory and exit")
    ap.add_argument("--install-launchd", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()

    if args.uninstall:
        uninstall(); return
    if args.install_launchd:
        install_launchd(); return
    if args.stats:
        stats(); return
    if args.example is not None:
        example(None if args.example == "__SMALLEST__" else args.example); return

    since = args.since
    if args.since_days is not None:
        from datetime import timedelta
        since = (datetime.now(timezone.utc) - timedelta(days=args.since_days)).isoformat()

    res = harvest(rebuild=args.rebuild, since=since)
    print(f"harvest: +{res['added']} new, ~{res['updated']} updated, "
          f"{res['skipped']} skipped, {res['errors']} errors, "
          f"{res['total']} total in corpus")


if __name__ == "__main__":
    main()
