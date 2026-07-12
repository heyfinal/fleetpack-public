#!/usr/bin/env python3
"""
field_research_evolver.py  —  FIELD-RESEARCH EVOLVER

Keeps every sub-agent current on its field's latest tech/innovations by running a
weekly, staggered, per-agent research pass and APPENDING a dated "Field Update"
block into that agent's KB (~/.claude/agents/kb/<name>-KB.md).

Cost rule (hard): recurring spend ~= $0.
  PRIMARY synthesis  -> LOCAL Ollama on the iMac (http://192.0.2.230:11434)  [FREE]
  FALLBACK synthesis -> DeepSeek free/cheap tier, then OpenRouter (<= $30/mo cap) [logged]
  DATA GATHERING     -> GitHub API (releases/trending), yt-transcript CLI, web fetch [FREE]

Stagger: ~28 real agents split into 7 daily cohorts via a deterministic rotation +
a small state file, so every agent is refreshed once per week and load is spread.

Usage:
  field_research_evolver.py                 # process TODAY's cohort (what launchd runs)
  field_research_evolver.py --cohort-today  # print today's cohort, don't research
  field_research_evolver.py --agent NAME    # research ONE agent immediately (on-demand)
  field_research_evolver.py --all           # research EVERY agent now (heavy)
  field_research_evolver.py --dry-run       # research but PRINT blocks, don't write KBs
  field_research_evolver.py --map           # print the full 7-day cohort map
  field_research_evolver.py --install       # write + load the launchd plist
  field_research_evolver.py --uninstall     # unload + remove plist (KBs left intact)

Stdlib only (urllib). Fail-silent per-agent. Timeouts on every network call.

Owner: LORIA — Claude Code Infrastructure Engineer.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------- paths / config
HOME = Path.home()
AGENTS_DIR = HOME / ".claude" / "agents"
KB_DIR = AGENTS_DIR / "kb"
LEARNING_DIR = HOME / ".claude" / "learning"
STATE_FILE = LEARNING_DIR / "field_research_rotation.json"
LOG_FILE = LEARNING_DIR / "field_research.log"
ENV_SECRETS = HOME / ".env_secrets"

LAUNCH_LABEL = "com.fleetops.claude.field-research"
PLIST_PATH = HOME / "Library" / "LaunchAgents" / f"{LAUNCH_LABEL}.plist"

OLLAMA_HOST = os.environ.get("FRE_OLLAMA_HOST", "http://192.0.2.230:11434")
# STAGE-1 GATHER models (cheap/untrusted first-pass) — first installed wins.
# Fast, proven models first: the iMac is a 4-core CPU box, heavy models drop the
# connection on long generations. Keep ctx/output modest.
GATHER_MODEL_PREFS = [
    "qwen2.5-coder:7b-instruct-q4_K_M",
    "huihui_ai/qwen2.5-coder-abliterate:7b",
    "huihui_ai/qwen3-abliterated:8b",
    "qwen3-coder-abliterated:3b",
]
# STAGE-2 REVIEW — the competent gatekeeper. Preferred order:
#   DeepSeek -> OpenRouter FREE tier (strong 70B/80B, $0) -> strongest local model.
# OpenRouter free models (try in order; free tier gets transient 429s, so we retry
# across the list and back off briefly).
OPENROUTER_FREE_MODELS = [
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen3-next-80b-a3b-instruct:free",
    "qwen/qwen3-coder:free",
    "cognitivecomputations/dolphin-mistral-24b-venice-edition:free",
]
# Local reviewer LAST-RESORT (only if every cloud reviewer is unreachable). Must be
# FAST on the 4-core CPU box — big models time out on the large review prompt — so a
# quick model runs the separate verify/dedupe/compact pass rather than the gate stalling.
REVIEW_MODEL_PREFS = [
    "qwen2.5-coder:7b-instruct-q4_K_M",
    "qwen3-coder-abliterated:3b",
]
NUM_COHORTS = 7
NET_TIMEOUT = 25          # seconds per generic network call
OLLAMA_TIMEOUT = 240      # seconds for a local generation
OLLAMA_NUM_CTX = 4096     # keep context modest so the 4-core box doesn't stall
YT_TIMEOUT = 90           # seconds for a yt-transcript fetch

# Files under agents/ that are NOT real agents.
EXCLUDE_NAMES = {"ROSTER", "TODO", "FEDERATION_ARCH", "MAESTRO_SHIP_PLAN"}
EXCLUDE_RE = re.compile(r"(_spec|_plan|_arch|\.kb)$", re.IGNORECASE)


# ---------------------------------------------------------------------------- small utils
def log(msg: str) -> None:
    ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        LEARNING_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def load_env_secrets() -> dict:
    env = {}
    try:
        for raw in ENV_SECRETS.read_text().splitlines():
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            s = s[7:].strip() if s.startswith("export ") else s
            if "=" not in s:
                continue
            k, v = s.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return env


SECRETS = load_env_secrets()


def keychain(service: str) -> str | None:
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True, text=True, timeout=10,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return None


def http_json(url: str, headers: dict | None = None, data: bytes | None = None,
              timeout: int = NET_TIMEOUT):
    req = urllib.request.Request(url, data=data, headers=headers or {},
                                 method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def url_alive(url: str, timeout: int = 12) -> bool:
    """Verify a link is live (2xx/3xx). GET with tiny read; fail-closed on error."""
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(
                url, method=method,
                headers={"User-Agent": "Mozilla/5.0 (field-research-evolver)"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return 200 <= resp.status < 400
        except urllib.error.HTTPError as e:
            if e.code in (403, 405, 429):  # exists but blocks HEAD/us -> treat alive
                return True
            return False
        except Exception:
            continue
    return False


# ---------------------------------------------------------------------------- agent discovery
def parse_frontmatter(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    fm = {}
    for line in text[3:end].splitlines():
        m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if m:
            fm[m.group(1).strip()] = m.group(2).strip()
    return fm


def discover_agents() -> list[dict]:
    agents = []
    for p in sorted(AGENTS_DIR.glob("*.md")):
        stem = p.stem
        if stem in EXCLUDE_NAMES or EXCLUDE_RE.search(stem):
            continue
        try:
            text = p.read_text(errors="replace")
        except Exception:
            continue
        fm = parse_frontmatter(text)
        if "name" not in fm or "description" not in fm:
            continue  # not a real routable agent
        agents.append({
            "name": fm["name"] or stem,
            "file": stem,
            "path": p,
            "description": fm["description"],
            "body": text,
        })
    return agents


def derive_field(agent: dict) -> str:
    """Human-readable field-of-expertise summary for the research prompt."""
    desc = agent["description"]
    role = ""
    m = re.search(r"\*\*You are [A-Z][a-zA-Z]+ — ([^.*]+)\.\*\*", agent["body"])
    if m:
        role = m.group(1).strip()
    # pull the trigger keyword list if present
    trg = ""
    tm = re.search(r"[Tt]riggers?(?:\s+include)?:\s*(.+)", desc)
    if tm:
        trg = tm.group(1).strip()
    lead = desc.split("Triggers")[0].strip()
    field = (f"Role/title: {role}. " if role else "") + f"Charter: {lead}"
    if trg:
        field += f" Key topics/keywords: {trg}"
    return field[:1400]


def keywords_for(agent: dict) -> list[str]:
    """Best 4-6 search keywords for GitHub/YouTube gathering."""
    desc = agent["description"]
    tm = re.search(r"[Tt]riggers?(?:\s+include)?:\s*(.+)", desc)
    pool = []
    if tm:
        raw = tm.group(1)
        for tok in re.split(r"[,\.]", raw):
            t = tok.strip().strip('"').strip("'")
            # keep short, meaningful multi/single-word tokens
            if 2 <= len(t) <= 28 and not t.lower().startswith(("use ", "do not", "and ")):
                pool.append(t)
    # de-dupe preserving order, drop pure generics
    seen, kws = set(), []
    generic = {"agent", "settings", "config", "query", "text", "sms", "index"}
    for t in pool:
        tl = t.lower()
        if tl in seen or tl in generic:
            continue
        seen.add(tl)
        kws.append(t)
    return kws[:6] or [agent["file"].replace("-", " ")]


# ---------------------------------------------------------------------------- rotation / cohorts
def _iso_week_offset(day: _dt.date) -> int:
    return day.isocalendar()[1]  # ISO week number -> rotates the mapping weekly


def build_cohorts(agents: list[dict], ref: _dt.date) -> dict[int, list[str]]:
    """
    Deterministic 7-day split. Sort agents by name; agent i lands on
    day = (i + week_offset) % 7 so each agent shifts one weekday per ISO week
    (staggered rotation) while still being hit exactly once per week.
    """
    names = sorted(a["file"] for a in agents)
    off = _iso_week_offset(ref)
    cohorts: dict[int, list[str]] = {d: [] for d in range(NUM_COHORTS)}
    for i, name in enumerate(names):
        cohorts[(i + off) % NUM_COHORTS].append(name)
    return cohorts


def today_cohort(agents: list[dict], ref: _dt.date | None = None) -> list[str]:
    ref = ref or _dt.date.today()
    cohorts = build_cohorts(agents, ref)
    return cohorts[ref.weekday()]  # Monday=0 .. Sunday=6


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {"last_processed": {}, "runs": []}


def save_state(state: dict) -> None:
    try:
        LEARNING_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(STATE_FILE)
    except Exception as e:
        log(f"state save failed: {e}")


# ---------------------------------------------------------------------------- data gathering (free)
def gh_headers() -> dict:
    tok = SECRETS.get("GH_TOKEN") or os.environ.get("GH_TOKEN") or keychain("gh-token")
    h = {"Accept": "application/vnd.github+json",
         "User-Agent": "field-research-evolver",
         "X-GitHub-Api-Version": "2022-11-28"}
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


def github_recent(keywords: list[str], month_start: str) -> list[dict]:
    """Repos in the field pushed since the start of the current month, by stars."""
    found: dict[str, dict] = {}
    # Two lenses per keyword: (a) established repos active this window (by stars),
    # (b) NEWLY-CREATED repos this window (genuine novelties the KB won't know yet).
    queries = []
    for kw in keywords[:4]:
        queries.append(f'{kw} pushed:>={month_start}')
        queries.append(f'{kw} created:>={month_start}')
    for q in queries:
        url = ("https://api.github.com/search/repositories?q="
               + urllib.parse.quote(q) + "&sort=stars&order=desc&per_page=4")
        try:
            data = http_json(url, headers=gh_headers(), timeout=NET_TIMEOUT)
        except Exception:
            continue
        for item in data.get("items", []):
            full = item.get("full_name")
            if not full or full in found:
                continue
            created = (item.get("created_at") or "")[:10]
            found[full] = {
                "full_name": full,
                "url": item.get("html_url"),
                "stars": item.get("stargazers_count", 0),
                "desc": (item.get("description") or "").strip()[:160],
                "pushed": (item.get("pushed_at") or "")[:10],
                "created": created,
                "new": created >= month_start,
                "lang": item.get("language") or "",
            }
    repos = sorted(found.values(), key=lambda r: r["stars"], reverse=True)[:8]
    # verify links alive
    for r in repos:
        r["alive"] = bool(r["url"]) and url_alive(r["url"])
    return [r for r in repos if r["alive"]]


def github_releases(repos: list[dict], month_start: str) -> list[dict]:
    """Latest releases for the top repos, if published this month."""
    rels = []
    for r in repos[:5]:
        url = f"https://api.github.com/repos/{r['full_name']}/releases/latest"
        try:
            data = http_json(url, headers=gh_headers(), timeout=NET_TIMEOUT)
        except Exception:
            continue
        pub = (data.get("published_at") or "")[:10]
        if pub and pub >= month_start:
            rels.append({
                "repo": r["full_name"],
                "tag": data.get("tag_name") or "",
                "name": (data.get("name") or "").strip()[:80],
                "url": data.get("html_url"),
                "published": pub,
            })
    return rels


def youtube_transcripts(keywords: list[str], year: int) -> list[dict]:
    """Best-effort: pull 1 transcript for the top field query via yt-transcript CLI."""
    yt = HOME / ".local" / "bin" / "yt-transcript"
    if not yt.exists():
        return []
    query = f"{keywords[0]} {year} latest"
    try:
        # resolve a URL first so we can cite + verify it
        u = subprocess.run([str(yt), "--search", query, "-n", "1", "--urls-only"],
                           capture_output=True, text=True, timeout=45)
        urls = [ln.strip() for ln in u.stdout.splitlines() if ln.strip().startswith("http")]
        if not urls:
            return []
        vid = urls[0]
        t = subprocess.run([str(yt), vid],
                           capture_output=True, text=True, timeout=YT_TIMEOUT)
        text = (t.stdout or "").strip()
        if len(text) < 200:
            return []
        return [{"url": vid, "query": query, "transcript": text[:4000]}]
    except Exception:
        return []


# ---------------------------------------------------------------------------- synthesis engines
def ollama_pick_model(prefs: list[str]) -> str | None:
    try:
        data = http_json(f"{OLLAMA_HOST}/api/tags", timeout=12)
    except Exception:
        return None
    installed = {m.get("name") for m in data.get("models", [])}
    for pref in prefs:
        if pref in installed:
            return pref
    for m in data.get("models", []):       # any non-embedding model
        n = m.get("name", "")
        if "embed" not in n.lower():
            return n
    return None


def ollama_generate(prompt: str, prefs: list[str], num_predict: int = 900,
                    timeout: int = OLLAMA_TIMEOUT) -> tuple[str | None, str]:
    import time
    model = ollama_pick_model(prefs)
    if not model:
        return None, "ollama:unreachable"
    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "10m",
        "options": {"temperature": 0.25, "num_ctx": OLLAMA_NUM_CTX, "num_predict": num_predict},
    }).encode()
    # The 4-core iMac intermittently RESETS the socket under fleet load ("Remote end
    # closed") — that is transient, so retry it. A TIMEOUT means the box is genuinely
    # too slow right now; don't burn another full timeout retrying, fail fast to cloud.
    for attempt in range(3):
        try:
            data = http_json(f"{OLLAMA_HOST}/api/generate", data=body,
                             headers={"Content-Type": "application/json"},
                             timeout=timeout)
            out = (data.get("response") or "").strip()
            if out:
                return out, f"ollama:{model} (iMac, free)"
            return None, "ollama:empty"
        except Exception as e:
            import socket
            is_timeout = isinstance(e, (TimeoutError, socket.timeout)) or (
                isinstance(e, urllib.error.URLError)
                and isinstance(getattr(e, "reason", None), (TimeoutError, socket.timeout)))
            if is_timeout:
                log(f"ollama generate timed out ({model}, {timeout}s) — not retrying: {e}")
                return None, "ollama:timeout"
            log(f"ollama generate attempt {attempt+1}/3 reset ({model}): {e}")
            time.sleep(6)
    return None, "ollama:error"


def deepseek_generate(prompt: str) -> tuple[str | None, str]:
    """DeepSeek — the competent STAGE-2 gatekeeper (few $0.001 calls/wk, << $30 cap)."""
    key = SECRETS.get("DEEPSEEK_API_KEY") or keychain("deepseek-api-key")
    if not key:
        return None, "deepseek:no-key"
    body = json.dumps({
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2, "max_tokens": 900,
    }).encode()
    try:
        data = http_json("https://api.deepseek.com/chat/completions", data=body,
                         headers={"Content-Type": "application/json",
                                  "Authorization": f"Bearer {key}"},
                         timeout=120)
        out = data["choices"][0]["message"]["content"].strip()
        log("SPEND: DeepSeek reviewer call (~$0.001, well under $30/mo cap)")
        return out, "deepseek-chat (reviewer)"
    except Exception as e:
        log(f"deepseek reviewer failed: {e}")
    return None, "deepseek:error"


def openrouter_free_generate(prompt: str) -> tuple[str | None, str]:
    """Reviewer via OpenRouter FREE tier ($0). Try each free model; free tier throws
    transient 429s, so retry across the list with a short back-off."""
    import time
    key = SECRETS.get("OPENROUTER_API_KEY") or os.environ.get("OPENROUTER_API_KEY")
    if not key:
        return None, "openrouter:no-key"
    hdr = {"Content-Type": "application/json", "Authorization": f"Bearer {key}",
           "HTTP-Referer": "https://github.com/fleetops", "X-Title": "field-research-evolver"}
    for attempt in range(3):
        for model in OPENROUTER_FREE_MODELS:
            body = json.dumps({
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2, "max_tokens": 900,
            }).encode()
            try:
                data = http_json("https://openrouter.ai/api/v1/chat/completions",
                                 data=body, headers=hdr, timeout=90)
                choices = data.get("choices")
                if choices:
                    out = choices[0]["message"]["content"].strip()
                    if out:
                        return out, f"openrouter:{model.split('/')[-1]} (free, $0)"
            except urllib.error.HTTPError as e:
                if e.code == 429:      # rate-limited upstream — try next model
                    continue
            except Exception:
                continue
        time.sleep(4)                  # brief back-off before a second sweep
    return None, "openrouter:all-429"


# ---- STAGE 1: cheap/untrusted gather ---------------------------------------
def stage1_gather(field: str, sources: str, today: str) -> tuple[str | None, str]:
    prompt = (
        f"You are a research analyst doing a FIRST-PASS field scan (draft only — it will be "
        f"fact-checked by a senior editor afterward). Current date: {today}. "
        f"Field of expertise:\n{field}\n\n"
        f"Freshly-gathered source material from this month (already link-verified):\n{sources}\n\n"
        f"From ONLY these sources plus your own knowledge, draft what is NEW in this field this "
        f"month: new tools/versions, techniques, notable repos/releases, deprecations. Cite the "
        f"URLs from the sources. Be specific. It is fine to be a bit verbose here — the editor "
        f"will compact it. Keep it under ~200 words. No emoji."
    )
    out, eng = ollama_generate(prompt, GATHER_MODEL_PREFS, num_predict=380)
    if out:
        return out, eng
    # Local box unreachable/saturated -> free cloud gather ($0), never the dead DeepSeek.
    log("Stage-1 local Ollama unavailable/saturated -> OpenRouter FREE gather ($0)")
    out, eng = openrouter_free_generate(prompt)
    return (out, eng + " [gather]") if out else (None, "gather:failed")


# ---- STAGE 2: competent reviewer verify + dedupe + compact -------------------
NO_UPDATE_TOKEN = "NO_UPDATE"


def stage2_review(field: str, raw_draft: str, sources: str, allowed_urls: list[str],
                  existing_kb: str, today: str) -> tuple[str | None, str]:
    allowed = "\n".join(f"- {u}" for u in allowed_urls) or "(none)"
    prompt = (
        f"You are the SENIOR GATEKEEPER/EDITOR. Produce the FINAL, high-signal KB entry for a "
        f"specialist engineer. Current date: {today}.\n\n"
        f"FIELD:\n{field}\n\n"
        f"VERIFIED SOURCES (the authoritative catalog — every one is HTTP-checked alive this run; "
        f"these are the ONLY facts+URLs you may write):\n{sources[:3500]}\n\n"
        f"ALLOWED URLS (cite ONLY these):\n{allowed}\n\n"
        f"UNTRUSTED STAGE-1 DRAFT (a cheaper model's take — use ONLY for interpretation/context, "
        f"NEVER as a source of facts or versions it doesn't tie to VERIFIED SOURCES):\n{raw_draft[:1500]}\n\n"
        f"EXISTING KB (ALREADY KNOWN — never repeat any of this):\n{existing_kb[:1000] or '(empty)'}\n\n"
        f"Rules:\n"
        f"1. Write one tight bullet for each notable item in VERIFIED SOURCES worth the engineer "
        f"knowing (new/updated repo, release, or technique), ATTACHING that item's URL from the "
        f"catalog. Prefer items marked NEW-THIS-MONTH.\n"
        f"2. Never state a version/fact that isn't in VERIFIED SOURCES. Drop anything from the "
        f"draft that the catalog doesn't support (it is likely hallucinated).\n"
        f"3. Cite ONLY URLs from ALLOWED URLS.\n"
        f"4. Dedupe: drop anything already covered in EXISTING KB.\n"
        f"5. Compact HARD: at most 6 bullets, one tight line each, dense and specific. "
        f"No preamble, no closing summary, no filler.\n"
        f"6. Output {NO_UPDATE_TOKEN} (and nothing else) ONLY if VERIFIED SOURCES is empty or "
        f"every item is already in EXISTING KB. If even one catalog item is worth recording, "
        f"WRITE IT rather than {NO_UPDATE_TOKEN}.\n\n"
        f"Output only the final bullets (or {NO_UPDATE_TOKEN})."
    )
    # Gatekeeper chain: DeepSeek -> OpenRouter FREE 70B/80B -> strongest local model.
    out, eng = deepseek_generate(prompt)
    if out:
        return out, eng
    log("Stage-2 DeepSeek unavailable -> OpenRouter FREE tier reviewer")
    out, eng = openrouter_free_generate(prompt)
    if out:
        return out, eng
    log("Stage-2 cloud reviewers unavailable -> strongest LOCAL model as reviewer")
    return ollama_generate(prompt, REVIEW_MODEL_PREFS, num_predict=380, timeout=340)


# ---------------------------------------------------------------------------- KB write
FIELD_SECTION_HDR = "# Field Updates (auto — field-research-evolver)"
FIELD_MARKER = "<!-- FIELD-UPDATES:newest-first -->"


def kb_path_for(agent: dict) -> Path:
    p = KB_DIR / f"{agent['file']}-KB.md"
    if p.is_symlink():
        p = Path(os.path.realpath(p))
    return p


URL_RE = re.compile(r"https?://[^\s)>\]]+")


def clean_links(text: str, allowed: set[str]) -> str:
    """Drop any URL not in the pre-verified allowed set (defense-in-depth vs the LLM)."""
    def _fix(line: str) -> str | None:
        urls = URL_RE.findall(line)
        for u in urls:
            u_clean = u.rstrip(".,;")
            if u_clean not in allowed:
                line = line.replace(u, "").replace("()", "").rstrip(" —-:·")
        return line
    kept = []
    for ln in text.splitlines():
        kept.append(_fix(ln))
    return "\n".join(l for l in kept if l is not None)


def build_block(today: str, compacted: str, gather_eng: str, review_eng: str,
                n_sources: int) -> str:
    return (
        f"## Field Update — {today}\n\n"
        f"{compacted.strip()}\n\n"
        f"_gather: {gather_eng} · review/compact: {review_eng} · "
        f"{n_sources} live source(s) verified this run_\n"
    )


def existing_kb_digest(agent: dict) -> str:
    kb = kb_path_for(agent)
    if not kb.exists():
        return ""
    text = kb.read_text(errors="replace")
    if FIELD_MARKER in text:
        return text.split(FIELD_MARKER, 1)[1][:6000]
    return text[-6000:]


def append_field_update(agent: dict, block: str, today: str) -> Path:
    kb = kb_path_for(agent)
    KB_DIR.mkdir(parents=True, exist_ok=True)
    text = kb.read_text(errors="replace") if kb.exists() else f"# {agent['file']} — Knowledge Base\n"

    if FIELD_MARKER not in text:
        text = text.rstrip() + f"\n\n---\n{FIELD_SECTION_HDR}\n{FIELD_MARKER}\n"

    head, tail = text.split(FIELD_MARKER, 1)

    # Idempotent: strip an existing same-day block from the tail (prune/merge on re-run).
    same_day = re.compile(
        r"\n*## Field Update — " + re.escape(today) + r".*?(?=\n## Field Update — |\Z)",
        re.DOTALL,
    )
    tail = same_day.sub("", tail)

    new_text = head + FIELD_MARKER + "\n\n" + block.rstrip() + "\n" + tail.lstrip("\n")
    kb.write_text(new_text)
    return kb


# ---------------------------------------------------------------------------- per-agent pipeline
def research_one(agent: dict, dry_run: bool = False) -> bool:
    name = agent["file"]
    today = _dt.date.today().isoformat()
    # Rolling ~5-week window so freshness holds even at the start of a calendar month.
    since = (_dt.date.today() - _dt.timedelta(days=35)).isoformat()
    year = _dt.date.today().year
    field = derive_field(agent)
    kws = keywords_for(agent)
    log(f"[{name}] field research start | since={since} kws={kws}")

    repos = rels = yts = []
    try:
        repos = github_recent(kws, since)
    except Exception as e:
        log(f"[{name}] github_recent error: {e}")
    try:
        rels = github_releases(repos, since) if repos else []
    except Exception as e:
        log(f"[{name}] releases error: {e}")
    try:
        yts = youtube_transcripts(kws, year)
    except Exception as e:
        log(f"[{name}] youtube error: {e}")

    # Assemble verified source material for the models.
    src_lines, allowed_urls = [], []
    for r in repos:
        tag = "NEW-THIS-MONTH " if r.get("new") else ""
        src_lines.append(f"- {tag}REPO {r['full_name']} (stars {r['stars']}, created {r.get('created','?')}, "
                         f"pushed {r['pushed']}, {r['lang']}): {r['desc']} :: {r['url']}")
        allowed_urls.append(r["url"])
    for rl in rels:
        src_lines.append(f"- RELEASE {rl['repo']} {rl['tag']} ({rl['published']}) :: {rl['url']}")
        allowed_urls.append(rl["url"])
    for y in yts:
        src_lines.append(f"- VIDEO TRANSCRIPT ({y['url']}): {y['transcript'][:800]}")
        allowed_urls.append(y["url"])
    sources = "\n".join(src_lines) if src_lines else "(no fresh sources gathered this run)"
    n_sources = len(allowed_urls)
    allowed_set = {u.rstrip(".,;") for u in allowed_urls if u}

    # STAGE 1 — cheap/UNTRUSTED gather (local iMac Ollama).
    raw, gather_eng = stage1_gather(field, sources, today)
    if not raw:
        log(f"[{name}] STAGE-1 gather failed (no engine) — skipping")
        return False
    log(f"[{name}] STAGE-1 raw draft ({gather_eng}), {len(raw)} chars:\n----- RAW STAGE-1 -----\n"
        f"{raw}\n----- END RAW -----")

    # STAGE 2 — competent reviewer verifies, dedupes vs existing KB, compacts.
    existing = existing_kb_digest(agent)
    reviewed, review_eng = stage2_review(field, raw, sources, allowed_urls, existing, today)
    if not reviewed:
        log(f"[{name}] STAGE-2 reviewer unavailable — GATE CLOSED, writing nothing")
        return False

    reviewed = clean_links(reviewed, allowed_set).strip()
    if reviewed.replace("`", "").strip().upper().startswith(NO_UPDATE_TOKEN) or len(reviewed) < 25:
        log(f"[{name}] reviewer: nothing genuinely new/verified this week — writing nothing "
            f"(gate: {review_eng})")
        return False

    block = build_block(today, reviewed, gather_eng, review_eng, n_sources)

    if dry_run:
        print("\n" + "=" * 78)
        print(f"[{name}] gather={gather_eng}  review={review_eng}")
        print("--- STAGE-1 RAW (untrusted; goes to LOG, never the KB) ---")
        print(raw)
        print("--- FINAL COMPACTED BLOCK (this is what lands in the KB) ---")
        print(f"KB target: {kb_path_for(agent)}")
        print(block)
        print("=" * 78)
        return True

    kb = append_field_update(agent, block, today)
    log(f"[{name}] GATE PASSED — wrote Field Update -> {kb}  (gather {gather_eng} / review {review_eng})")
    return True


# ---------------------------------------------------------------------------- launchd
PLIST_TMPL = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key>
  <array><string>{python}</string><string>{script}</string></array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>4</integer><key>Minute</key><integer>30</integer></dict>
  <key>RunAtLoad</key><false/>
  <key>StandardErrorPath</key><string>{log}</string>
  <key>StandardOutPath</key><string>{log}</string>
</dict></plist>
"""


def install() -> None:
    script = str(Path(__file__).resolve())
    # Prefer the stable system python (always present, won't move on brew upgrades).
    python = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLIST_PATH.write_text(PLIST_TMPL.format(
        label=LAUNCH_LABEL, python=python, script=script, log=str(LOG_FILE)))
    subprocess.run(["launchctl", "unload", str(PLIST_PATH)],
                   capture_output=True)  # idempotent
    r = subprocess.run(["launchctl", "load", str(PLIST_PATH)], capture_output=True, text=True)
    if r.returncode != 0:
        log(f"launchctl load stderr: {r.stderr.strip()}")
    log(f"installed launchd job {LAUNCH_LABEL} -> daily 04:30  (python={python})")
    print(f"plist: {PLIST_PATH}")


def uninstall() -> None:
    subprocess.run(["launchctl", "unload", str(PLIST_PATH)], capture_output=True)
    if PLIST_PATH.exists():
        PLIST_PATH.unlink()
    log(f"uninstalled {LAUNCH_LABEL} (KBs left intact)")
    print(f"removed: {PLIST_PATH}")


# ---------------------------------------------------------------------------- cohort processing
def process_cohort(names: list[str], agents: list[dict], dry_run: bool) -> None:
    by_file = {a["file"]: a for a in agents}
    state = load_state()
    today = _dt.date.today().isoformat()
    ok, fail = 0, 0
    for nm in names:
        agent = by_file.get(nm)
        if not agent:
            continue
        try:
            if research_one(agent, dry_run=dry_run):
                ok += 1
                if not dry_run:
                    state.setdefault("last_processed", {})[nm] = today
            else:
                fail += 1
        except Exception as e:            # fail-silent per agent
            fail += 1
            log(f"[{nm}] UNCAUGHT: {e}")
    if not dry_run:
        state.setdefault("runs", []).append(
            {"date": today, "cohort": names, "ok": ok, "fail": fail})
        state["runs"] = state["runs"][-30:]
        save_state(state)
    log(f"cohort done: {ok} ok / {fail} fail  ({names})")


# ---------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="Field-Research Evolver")
    ap.add_argument("--agent", help="research ONE agent now (by file/name)")
    ap.add_argument("--all", action="store_true", help="research every agent now")
    ap.add_argument("--cohort-today", action="store_true", help="print today's cohort and exit")
    ap.add_argument("--map", action="store_true", help="print the 7-day cohort map and exit")
    ap.add_argument("--dry-run", action="store_true", help="print blocks; do not write KBs")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()

    if args.install:
        install(); return 0
    if args.uninstall:
        uninstall(); return 0

    agents = discover_agents()
    if not agents:
        log("no agents discovered — abort"); return 1

    if args.map:
        cohorts = build_cohorts(agents, _dt.date.today())
        days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        print(f"Field-research cohort map  ({len(agents)} agents, ISO-week rotation)")
        for d in range(NUM_COHORTS):
            c = cohorts[d]
            mark = "  <-- TODAY" if d == _dt.date.today().weekday() else ""
            print(f"  {days[d]} ({len(c)}): {', '.join(c)}{mark}")
        return 0

    if args.cohort_today:
        print(" ".join(today_cohort(agents)))
        return 0

    if args.agent:
        by = {a["file"]: a for a in agents} | {a["name"]: a for a in agents}
        agent = by.get(args.agent)
        if not agent:
            log(f"unknown agent '{args.agent}'. known: {[a['file'] for a in agents]}")
            return 1
        ok = research_one(agent, dry_run=args.dry_run)
        return 0 if ok else 1

    if args.all:
        process_cohort([a["file"] for a in agents], agents, args.dry_run)
        return 0

    # default: today's cohort (what launchd runs)
    process_cohort(today_cohort(agents), agents, args.dry_run)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
