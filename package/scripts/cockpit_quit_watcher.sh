#!/bin/zsh
# cockpit_quit_watcher.sh — DETACHED one-shot watcher, v3 (deterministic).
# Waits for a live iTerm2 to fully quit, then:
#   1. dedups the plist "New Bookmarks" array against the DynamicProfiles
#      GUIDs so the METATRON-DECK arrangement is not greyed out,
#   2. RETIRES the OpenArrangementAtStartup/OpenNoWindowsAtStartup native
#      flag combo as the cockpit-opening mechanism (both set False) — the
#      deterministic opener is now restore_cockpit.py, an AutoLaunch
#      Python-API script that runs inside iTerm2 itself and idempotently
#      restores METATRON-DECK as a new window. See AutoLaunch/restore_cockpit.py.
#   3. wipes iTerm2's OWN restorable-state snapshot (SavedState/ dir) so
#      a manual Cmd+Q relaunch behaves like a cold boot instead of
#      restoring whatever window was frontmost at quit time,
#   4. flushes cfprefsd and then ACTIVELY VERIFIES (via `defaults read`,
#      the same NSUserDefaults/cfprefsd path iTerm2 itself uses at launch —
#      NOT PlistBuddy, which reads the file directly and can look fine
#      while cfprefsd's served copy is still stale) that METATRON-DECK is
#      visible before relaunching. ROOT CAUSE FOUND 2026-07-02: v2 called
#      `open -a iTerm` immediately after `killall cfprefsd` with no settle
#      time; cfprefsd hadn't finished repopulating from the fresh disk
#      write by the time iTerm2's own launch-time prefs read fired, so
#      iTerm2 loaded with a genuinely EMPTY in-memory saved-arrangements
#      registry for its entire session (confirmed via the Python API 50
#      minutes into that session: still empty, proving it's a one-shot
#      load-at-launch registry, not something that self-heals). This is
#      the actual mechanism behind "relaunch shows blank/default window"
#      — independent of and in addition to the flag-conflict regression.
#   5. relaunches iTerm2 only once step 4's verification passes, so Morgan
#      lands straight in the cockpit (opened by restore_cockpit.py).
# Never touches a live iTerm2 — all writes gated on confirmed-not-running.
# Built by WINIFRED (Terminal Environment Engineer) 2026-07-02.

set -u
LOG="$HOME/.claude/logs/cockpit_watcher.log"
PLIST="$HOME/Library/Preferences/com.googlecode.iterm2.plist"
DYNJSON="$HOME/Library/Application Support/iTerm2/DynamicProfiles/fleetops-profiles.json"
BAKDIR="$HOME/Library/Preferences"
SAVEDSTATE_DIR="$HOME/Library/Application Support/iTerm2/SavedState"
TS="$(date +%Y%m%d-%H%M%S)"

mkdir -p "$HOME/.claude/logs"

log() {
  print -r -- "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"
}

log "=== cockpit_quit_watcher armed (pid $$) ==="
log "waiting for iTerm2 to fully quit..."

# NOTE: on this box, /usr/bin/pgrep does NOT reliably see the main
# iTerm2 GUI process (observed 2026-07-02, cause unconfirmed — possibly
# sandbox/process-visibility quirk). Use /bin/ps instead, which does.
is_iterm_running() {
  /bin/ps ax | grep "Contents/MacOS/iTerm2" | grep -v grep > /dev/null 2>&1
}

# Poll until iTerm2 is gone. No upper bound — this is a detached
# one-shot watcher meant to sit and wait for Morgan's manual ⌘Q.
while is_iterm_running; do
  sleep 3
done

log "iTerm2 process gone. Settling 2s for final on-quit plist write..."
sleep 2

# Re-check in case of a fast relaunch race before we proceed.
if is_iterm_running; then
  log "iTerm2 relaunched before settle completed — aborting this pass, re-arming wait loop."
  while is_iterm_running; do
    sleep 3
  done
  log "iTerm2 gone again. Settling 2s..."
  sleep 2
fi

log "iTerm2 confirmed not running. Proceeding with plist work."

BAK="$BAKDIR/com.googlecode.iterm2.plist.bak.cockpit-watcher.$TS"
cp "$PLIST" "$BAK"
if [[ $? -ne 0 ]]; then
  log "FATAL: backup copy failed ($BAK). Aborting — will not touch plist."
  exit 1
fi
log "backup written: $BAK"

# Wipe iTerm2's OWN restorable-state snapshot (its private SQLite-backed
# window-restore mechanism, independent of macOS's system window
# restoration which iTerm2 explicitly opts out of via
# NoSyncIgnoreSystemWindowRestoration=true). This directory is what
# remembers "what window was open when you last quit" and is the prime
# suspect for why a manual Cmd+Q relaunch reopens Morgan's plain default
# window instead of METATRON-DECK, while a full reboot (which does not
# cleanly walk this save path) does not. It is disposable cache — iTerm2
# recreates it fresh on next launch — NOT the arrangement definition
# itself (that lives in the plist's "Saved Arrangements" key, untouched).
if [[ -d "$SAVEDSTATE_DIR" ]]; then
  SS_BAK="$BAKDIR/iterm2-SavedState.bak.$TS"
  mkdir -p "$SS_BAK"
  cp -a "$SAVEDSTATE_DIR"/. "$SS_BAK"/ 2>/dev/null
  rm -f "$SAVEDSTATE_DIR"/restorable-state.sqlite* "$SAVEDSTATE_DIR"/lock
  log "wiped iTerm2 restorable-state snapshot ($SAVEDSTATE_DIR/restorable-state.sqlite*, lock); backup at $SS_BAK"
else
  log "no SavedState dir present — nothing to wipe"
fi

# Dedup New Bookmarks against DynamicProfiles GUIDs, and verify/repair
# the arrangement auto-restore keys, all in one plistlib pass.
python3 <<PYEOF >> "$LOG" 2>&1
import plistlib, json, glob, os, sys, datetime

plist_path = "$PLIST"
dynjson_path = "$DYNJSON"
bakdir = "$BAKDIR"

def log(msg):
    print(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} [py] {msg}")

with open(plist_path, "rb") as f:
    plist = plistlib.load(f)

# --- Step 1: dedup New Bookmarks against dynamic-profile GUIDs ---
dyn_guids = set()
try:
    with open(dynjson_path) as f:
        dyn = json.load(f)
    profs = dyn.get("Profiles", dyn) if isinstance(dyn, dict) else dyn
    for p in profs:
        g = p.get("Guid")
        if g:
            dyn_guids.add(g)
    log(f"loaded {len(dyn_guids)} dynamic-profile GUIDs from {dynjson_path}")
except Exception as e:
    log(f"WARNING: could not load DynamicProfiles JSON ({e}) — skipping dedup, only doing arrangement-key verification")
    dyn_guids = set()

nb = plist.get("New Bookmarks", [])
before = len(nb)
if dyn_guids:
    kept = [b for b in nb if b.get("Guid") not in dyn_guids]
    removed = before - len(kept)
    plist["New Bookmarks"] = kept
    log(f"New Bookmarks: {before} -> {len(kept)} (removed {removed} colliding dynamic-profile entries)")
else:
    log(f"New Bookmarks: {before} (no dedup performed)")

# --- Step 2: retire the native flag-based auto-restore, hand the job to
# restore_cockpit.py (AutoLaunch/Python API, idempotent). Both flags are
# set False so NEITHER fights the AutoLaunch script: OpenNoWindowsAtStartup
# =True previously suppressed the arrangement race (2026-07-02 regression);
# OpenArrangementAtStartup is retired outright as the opener. Keep the
# "Default Arrangement Name"/"DefaultArrangement" keys populated anyway —
# harmless metadata, and lets Morgan flip OpenArrangementAtStartup back on
# by hand later (Window menu) without re-typing the arrangement name.
plist["OpenArrangementAtStartup"] = False
plist["OpenNoWindowsAtStartup"] = False
plist["Default Arrangement Name"] = "METATRON-DECK"
plist["DefaultArrangement"] = "METATRON-DECK"
# Best-effort: iTerm2 ships an internal (undocumented/experimental)
# "restorable state controller" (its own SQLite-backed window-restore,
# see SavedState wipe above) gated by an Advanced Setting whose ObjC
# property is 'useRestorableStateController'. iTerm2's AdvancedSettings
# convention capitalizes the first letter for the persisted defaults key
# (matches already-verified UseMetal/TabStyleWithAutomaticOption in this
# same plist) but this one could not be confirmed as a literal string in
# the app binary/resources (likely built at runtime). Setting it False is
# inert if the key name is wrong; if right, it durably disables the
# mechanism instead of relying on wiping its cache every cycle.
plist["UseRestorableStateController"] = False
log("asserted OpenArrangementAtStartup=False, OpenNoWindowsAtStartup=False (AutoLaunch restore_cockpit.py is now sole cockpit opener), Default Arrangement Name=METATRON-DECK, DefaultArrangement=METATRON-DECK (kept as inert metadata), UseRestorableStateController=False (best-effort)")

sa = plist.get("Saved Arrangements", {})
if "METATRON-DECK" not in sa or not sa.get("METATRON-DECK"):
    log("METATRON-DECK arrangement payload MISSING or empty in current plist — attempting recovery from most recent good backup")
    candidates = sorted(
        glob.glob(os.path.join(bakdir, "com.googlecode.iterm2.plist.bak.wilson-cockpit-fix-*")) +
        glob.glob(os.path.join(bakdir, "com.googlecode.iterm2.plist.bak.wilson-cockpit-diag-*")) +
        glob.glob(os.path.join(bakdir, "com.googlecode.iterm2.plist.bak.wilson-*")),
        key=os.path.getmtime, reverse=True
    )
    recovered = False
    for c in candidates:
        try:
            with open(c, "rb") as f:
                cand_plist = plistlib.load(f)
            cand_sa = cand_plist.get("Saved Arrangements", {})
            if "METATRON-DECK" in cand_sa and cand_sa["METATRON-DECK"]:
                plist["Saved Arrangements"] = sa
                plist["Saved Arrangements"]["METATRON-DECK"] = cand_sa["METATRON-DECK"]
                log(f"recovered METATRON-DECK arrangement payload from {c}")
                recovered = True
                break
        except Exception as e:
            log(f"could not inspect candidate {c}: {e}")
    if not recovered:
        log("FATAL: no backup contained a valid METATRON-DECK payload — leaving plist arrangement keys as-is, NOT writing this change. Manual intervention required.")
        sys.exit(2)
else:
    log(f"METATRON-DECK arrangement payload present and non-empty ({len(sa['METATRON-DECK'])} window(s)) — no recovery needed")

# --- Step 3: write back ---
with open(plist_path, "wb") as f:
    plistlib.dump(plist, f, fmt=plistlib.FMT_BINARY)
log(f"plist written back (binary) to {plist_path}")
PYEOF

PYRC=$?
if [[ $PYRC -ne 0 ]]; then
  log "python plist repair step exited $PYRC — see log above for detail. Restoring pre-watcher backup to be safe."
  cp "$BAK" "$PLIST"
  log "restored $BAK over $PLIST due to repair failure."
  log "=== COCKPIT WATCHER DONE (WITH ERRORS) — check log before relaunch ==="
  exit $PYRC
fi

# cfprefsd caches; flush so nothing stomps our on-disk write on next read.
killall cfprefsd > /dev/null 2>&1
log "flushed cfprefsd"

# Final verification re-read (direct file read via PlistBuddy — proves the
# WRITE succeeded, but NOT that cfprefsd has caught up yet; see next step).
NB_COUNT=$(/usr/libexec/PlistBuddy -c "Print :New\ Bookmarks" "$PLIST" 2>/dev/null | grep -c "Guid =")
OAAS=$(/usr/libexec/PlistBuddy -c "Print :OpenArrangementAtStartup" "$PLIST" 2>/dev/null)
DAN=$(/usr/libexec/PlistBuddy -c "Print :Default\ Arrangement\ Name" "$PLIST" 2>/dev/null)
log "file-write verify: New Bookmarks count=$NB_COUNT, OpenArrangementAtStartup=$OAAS, Default Arrangement Name=$DAN"

# CRITICAL SETTLE STEP (added 2026-07-02 after root-causing the actual
# "relaunch shows blank window" bug): killall cfprefsd does not mean
# cfprefsd has already re-read and re-served the fresh plist by the time
# this line returns — it just kills the old cached daemon; a NEW one
# spins up lazily on the next query. If iTerm2 launches before that
# respawn+reread settles, it loads its in-memory saved-arrangements
# registry as EMPTY for its entire session (confirmed: still empty via
# the Python API 50 minutes into a session launched this way — it never
# self-heals mid-session). So: actively poll `defaults read` (the same
# cfprefsd path iTerm2 itself uses) until it reports METATRON-DECK, with a
# hard cap, BEFORE relaunching. This is the fix for the actual root cause.
CFPREFSD_OK=0
for i in $(seq 1 20); do
  if defaults read com.googlecode.iterm2 "Saved Arrangements" 2>/dev/null | grep -q "METATRON-DECK"; then
    CFPREFSD_OK=1
    break
  fi
  sleep 0.25
done
if [[ $CFPREFSD_OK -eq 1 ]]; then
  log "cfprefsd settle verified: METATRON-DECK visible via 'defaults read' after ${i} check(s) (~$(echo "$i * 0.25" | bc 2>/dev/null || echo "?")s) — safe to relaunch"
else
  log "WARNING: cfprefsd did not serve METATRON-DECK within 5s of flush — relaunching anyway (better than never relaunching), but the arrangement may load empty again. Investigate cfprefsd health if this recurs."
fi

# Relaunch iTerm2. Safe here specifically because we already confirmed
# (is_iterm_running, above) that the process is fully gone — this is a
# cold launch of a NEW process, not a restore/replace of a live window.
log "relaunching iTerm2 (open -a iTerm)..."
open -a iTerm
RELAUNCH_OK=0
for i in $(seq 1 15); do
  sleep 1
  if is_iterm_running; then
    RELAUNCH_OK=1
    break
  fi
done
if [[ $RELAUNCH_OK -eq 1 ]]; then
  log "iTerm2 relaunched successfully (pid confirmed via /bin/ps within ${i}s)"
else
  log "WARNING: iTerm2 did not appear in /bin/ps within 15s of 'open -a iTerm' — relaunch may have failed, check manually"
fi

log "=== COCKPIT WATCHER DONE — cleanup applied$( [[ $RELAUNCH_OK -eq 1 ]] && echo ' + relaunched' || echo ' — relaunch UNCONFIRMED' ) ==="

# Self-unload the one-shot LaunchAgent so it doesn't loiter registered
# with launchd after doing its job. Backgrounded so it doesn't block
# our own exit (a process can't synchronously bootout itself).
( sleep 1; launchctl bootout "gui/$(id -u)/com.fleetops.cockpitwatcher" > /dev/null 2>&1 ) &
disown

exit 0
