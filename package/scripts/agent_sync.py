#!/usr/bin/env python3
"""
agent_sync.py — agent-pool plumbing shared by the Stop sync hook, the
SessionStart roster hook, and register_agent.py.

Responsibilities
  - Parse the agent pool (name + one-line description from each *.md frontmatter).
  - Maintain a content-hash manifest of ~/.claude/agents so the Stop hook can
    detect *actual* agent-file changes (debounce: no git noise per turn).
  - Mirror changed/new agents from the live pool into the git repo mirror.
  - git add + commit + push to origin, using gh's KEYRING token (not the broken
    GH_TOKEN env var) via an Authorization header. Push failure degrades to a
    local commit + log — never hard-fails.

Live pool (authoritative for what Claude Code runs):  ~/.claude/agents/
Git mirror (origin = github.com/fleetops/agents):      ~/projects/agents/

Subcommands:
  roster              one-line-per-agent roster for SessionStart context (cheap)
  list                same as roster but human-formatted (skill use)
  sync                detect pool changes vs manifest, mirror + commit + push
  register <file.md>  install a new agent into BOTH dirs, commit + push
  push                force a commit+push of the current mirror (manual)

All git pushes are best-effort. NEVER raises on push failure.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
POOL = HOME / ".claude" / "agents"
MIRROR = HOME / "projects" / "agents"
MANIFEST = HOME / ".claude" / "state" / "agent_pool_manifest.json"
LOG = HOME / ".claude" / "state" / "agent_sync.log"
REMOTE = "origin"


# --------------------------------------------------------------------------- #
# logging
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with LOG.open("a") as fh:
            fh.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# frontmatter parsing
# --------------------------------------------------------------------------- #
def parse_agent(path: Path) -> tuple[str, str]:
    """Return (name, one-line description) from an agent *.md frontmatter.
    Falls back to filename stem / empty description on malformed files."""
    name = path.stem
    desc = ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return name, desc
    if text.startswith("---"):
        end = text.find("\n---", 3)
        fm = text[3:end] if end != -1 else text[3:]
        # name:
        m = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
        if m:
            name = m.group(1).strip().strip("'\"")
        # description: (may span lines until next top-level key)
        m = re.search(r"^description:\s*(.+(?:\n(?!\w+:).*)*)", fm, re.MULTILINE)
        if m:
            desc = " ".join(part.strip() for part in m.group(1).splitlines())
            desc = desc.strip().strip("'\"")
    # one-line, trimmed
    desc = re.sub(r"\s+", " ", desc)
    if len(desc) > 140:
        desc = desc[:137].rstrip() + "..."
    return name, desc


def pool_agents() -> list[tuple[str, str, Path]]:
    if not POOL.exists():
        return []
    out = []
    for p in sorted(POOL.glob("*.md")):
        name, desc = parse_agent(p)
        out.append((name, desc, p))
    return out


# --------------------------------------------------------------------------- #
# manifest (content-hash; debounce)
# --------------------------------------------------------------------------- #
def _hash_file(p: Path) -> str:
    h = hashlib.sha256()
    h.update(p.read_bytes())
    return h.hexdigest()


def current_manifest() -> dict[str, str]:
    m = {}
    for p in sorted(POOL.glob("*.md")):
        try:
            m[p.name] = _hash_file(p)
        except Exception:
            continue
    return m


def load_manifest() -> dict[str, str]:
    if MANIFEST.exists():
        try:
            return json.loads(MANIFEST.read_text())
        except Exception:
            return {}
    return {}


def save_manifest(m: dict[str, str]) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    tmp = MANIFEST.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(m, indent=2, sort_keys=True))
    tmp.replace(MANIFEST)


def diff_pool(old: dict[str, str], new: dict[str, str]) -> list[str]:
    """Filenames added or content-changed. (Deletions are reported but NOT
    mirrored-as-delete: spec says never silently delete an agent.)"""
    changed = []
    for name, h in new.items():
        if old.get(name) != h:
            changed.append(name)
    return sorted(changed)


# --------------------------------------------------------------------------- #
# git with gh keyring token (bypass broken GH_TOKEN env)
# --------------------------------------------------------------------------- #
def _gh_token() -> str | None:
    """Pull the working token from gh's keyring, ignoring any GH_TOKEN env var
    that may be invalid/expired in this environment."""
    env = dict(os.environ)
    env.pop("GH_TOKEN", None)
    env.pop("GITHUB_TOKEN", None)
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True,
                           text=True, env=env, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except Exception:
        pass
    return None


def _git(args: list[str], extra: list[str] | None = None) -> subprocess.CompletedProcess:
    cmd = ["git", "-C", str(MIRROR)] + (extra or []) + args
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60)


def git_commit_push(message: str) -> dict:
    """Stage *.md, commit if there's anything to commit, push best-effort.
    Returns {committed, pushed, detail}. Never raises."""
    result = {"committed": False, "pushed": False, "detail": ""}
    if not (MIRROR / ".git").exists():
        result["detail"] = f"mirror {MIRROR} is not a git repo"
        log(result["detail"])
        return result

    _git(["add", "-A", "--", "."])
    status = _git(["status", "--porcelain"])
    if not status.stdout.strip():
        result["detail"] = "nothing to commit"
        return result

    c = _git(["commit", "-m", message])
    if c.returncode != 0:
        result["detail"] = f"commit failed: {c.stderr.strip()}"
        log(result["detail"])
        return result
    result["committed"] = True
    log(f"committed: {message}")

    # Test/offline guard: commit locally but skip the actual push.
    if os.environ.get("AGENT_SYNC_NO_PUSH") == "1":
        result["detail"] = "committed locally; push skipped (AGENT_SYNC_NO_PUSH=1)"
        log(result["detail"])
        return result

    # Push best-effort with keyring token injected as an auth header.
    token = _gh_token()
    if not token:
        result["detail"] = "committed locally; no gh keyring token, skipped push"
        log(result["detail"])
        return result

    import base64
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    p = _git(["push", REMOTE, "HEAD"],
             extra=["-c", f"http.https://github.com/.extraheader=Authorization: Basic {auth}"])
    if p.returncode == 0:
        result["pushed"] = True
        result["detail"] = "committed + pushed"
        log("pushed to origin")
    else:
        result["detail"] = f"committed locally; push failed: {p.stderr.strip()[:200]}"
        log(result["detail"])
    return result


# --------------------------------------------------------------------------- #
# mirroring
# --------------------------------------------------------------------------- #
def mirror_files(names: list[str]) -> list[str]:
    """Copy named agent files pool -> mirror. Returns names actually copied."""
    MIRROR.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in names:
        src = POOL / name
        if not src.exists():
            continue
        dst = MIRROR / name
        dst.write_bytes(src.read_bytes())
        copied.append(name)
    return copied


# --------------------------------------------------------------------------- #
# subcommands
# --------------------------------------------------------------------------- #
def cmd_roster() -> int:
    """Compact roster for SessionStart additionalContext (token-cheap)."""
    agents = pool_agents()
    lines = [f"AGENT POOL ({len(agents)}) — auto-delegate by matching the task to a lane:"]
    for name, desc, _ in agents:
        short = desc.split(". ")[0] if desc else ""
        # Strip the proactive-routing preamble so the roster line reads as a lane.
        short = re.sub(r"^Use\s+PROACTIVELY.*?(?:—|--|-)\s*", "", short, flags=re.IGNORECASE)
        short = re.sub(r"^(?:and\s+)?automatically.*?(?:—|--|-)\s*", "", short, flags=re.IGNORECASE)
        short = re.sub(r"^do\s+not\s+wait\s+to\s+be\s+asked.*?(?:—|--|-)?\s*(?=for|to|when|\b)", "", short, flags=re.IGNORECASE)
        short = re.sub(r"^[—\-\s]+", "", short)
        if len(short) > 90:
            short = short[:87].rstrip() + "..."
        lines.append(f"  {name}: {short}" if short else f"  {name}")
    print("\n".join(lines))
    return 0


def cmd_list() -> int:
    agents = pool_agents()
    print(f"Agent pool: {len(agents)} agents in {POOL}\n")
    for name, desc, _ in agents:
        print(f"• {name}")
        if desc:
            print(f"    {desc}")
    return 0


def cmd_sync(silent_hook: bool = False) -> int:
    """Detect pool changes vs manifest; mirror + commit + push if changed."""
    old = load_manifest()
    new = current_manifest()
    changed = diff_pool(old, new)
    if not changed:
        if not silent_hook:
            print("agent-pool: no changes since last sync")
        return 0

    mirror_files(changed)
    # Commit message should name only files that are ACTUALLY different in the
    # mirror's git tree (truth), not the manifest-bootstrap set. On first run
    # the manifest is empty so `changed` is the whole pool, but the repo only
    # differs by the files that genuinely changed.
    if (MIRROR / ".git").exists():
        _git(["add", "-A", "--", "."])
        staged = _git(["diff", "--cached", "--name-only"]).stdout.split()
        real = sorted(n[:-3] for n in staged if n.endswith(".md"))
    else:
        real = []
    names = ", ".join(real) if real else ", ".join(sorted(n[:-3] for n in changed))
    res = git_commit_push(f"agent-pool: sync {names} (auto)")
    # Advance manifest only after a successful local commit (or if nothing to
    # commit because mirror already matched), so a failed commit retries next time.
    if res["committed"] or res["detail"] == "nothing to commit":
        save_manifest(new)

    summary = f"agent-pool sync: changed=[{names}] {res['detail']}"
    log(summary)
    if not silent_hook:
        print(summary)
    return 0


def cmd_register(path_arg: str) -> int:
    src = Path(os.path.expanduser(path_arg)).resolve()
    if not src.exists() or src.suffix != ".md":
        print(f"error: {src} is not an existing .md file", file=sys.stderr)
        return 2
    name, desc = parse_agent(src)
    # Validate frontmatter has at least a name.
    if not name:
        print("error: agent has no `name:` in frontmatter", file=sys.stderr)
        return 2
    # GUARANTEE self-evolution by default: inject the standard KB block if missing
    # and create the KB. Path-independent (works even when register_agent.py's
    # wrapper is bypassed). Idempotent.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import self_evolve
        text = src.read_text(encoding="utf-8")
        new_text, changed = self_evolve.inject_block(text, name)
        if changed:
            src.write_text(new_text, encoding="utf-8")
            log(f"register: scaffolded self-evolution into {name}")
        self_evolve.ensure_kb(name)
    except Exception as e:  # never block a registration on the scaffold
        log(f"register: self-evolution scaffold skipped ({e})")
    fname = src.name
    POOL.mkdir(parents=True, exist_ok=True)
    MIRROR.mkdir(parents=True, exist_ok=True)
    (POOL / fname).write_bytes(src.read_bytes())
    (MIRROR / fname).write_bytes(src.read_bytes())
    print(f"installed agent '{name}' -> {POOL/fname} and {MIRROR/fname}")

    res = git_commit_push(f"agent-pool: register {name} (manual)")
    print(f"git: {res['detail']}")
    # Keep manifest in lockstep so the Stop hook won't re-fire on this.
    save_manifest(current_manifest())
    return 0


def main() -> int:
    args = sys.argv[1:]
    cmd = args[0] if args else "list"
    if cmd == "roster":
        return cmd_roster()
    if cmd == "list":
        return cmd_list()
    if cmd == "sync":
        # When invoked as a hook, stdin carries hook JSON; stay quiet on stdout
        # unless something changed (hooks should be near-silent).
        return cmd_sync(silent_hook=True)
    if cmd == "sync-verbose":
        return cmd_sync(silent_hook=False)
    if cmd == "register":
        if len(args) < 2:
            print("usage: agent_sync.py register <path-to-agent.md>", file=sys.stderr)
            return 2
        return cmd_register(args[1])
    if cmd == "push":
        res = git_commit_push("agent-pool: manual push")
        print(res["detail"])
        return 0
    print(f"unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
