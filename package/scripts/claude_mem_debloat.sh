#!/bin/bash
# claude-mem periodic debloat: VACUUM db+chroma, prune aged observer-session
# transcripts + own logs beyond retention. Runs every 3 days via launchd.
# Also installs a lightweight hourly orphan-reaper for the chroma-mcp leak
# (upstream bug: SessionEnd hook never kills its spawned chroma-mcp child).
set -uo pipefail

PLIST_LABEL="com.fleetops.claude.mem-debloat"
REAPER_LABEL="com.fleetops.claude.mem-reaper"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_LABEL}.plist"
REAPER_PLIST_PATH="$HOME/Library/LaunchAgents/${REAPER_LABEL}.plist"
SCRIPT_PATH="$HOME/.claude/scripts/claude_mem_debloat.sh"
MAINT_LOG="$HOME/.claude/scripts/claude-mem-debloat.log"
SSD_MOUNT="/Volumes/storage"
DATA_DIR="$SSD_MOUNT/claude-mem"
OBSERVER_TRANSCRIPTS="$HOME/.claude/projects/-Users-morgan--claude-mem-observer-sessions"
RETENTION_DAYS=14
DRY_RUN=0
REAP_ONLY=0

# kill only orphaned chroma-mcp procs (dead parent = owning session/daemon
# already exited) — leaves live sessions' active connections untouched.
# ponytail: PPID-alive check, not an age heuristic — correct, not a guess.
reap_orphans() {
  local killed=0
  while read -r pid ppid; do
    [ -z "$pid" ] && continue
    if ! kill -0 "$ppid" 2>/dev/null; then
      kill -9 "$pid" 2>/dev/null && killed=$((killed+1))
    fi
  done < <(/bin/ps -axo pid=,ppid=,command= | grep -i chroma-mcp | grep -v grep | awk '{print $1, $2}')
  echo "$killed"
}

for arg in "$@"; do
  case "$arg" in
    --install)
      cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>${PLIST_LABEL}</string>
  <key>ProgramArguments</key>
  <array><string>${SCRIPT_PATH}</string></array>
  <key>StartInterval</key><integer>259200</integer>
  <key>StandardOutPath</key><string>${MAINT_LOG}</string>
  <key>StandardErrorPath</key><string>${MAINT_LOG}</string>
  <key>RunAtLoad</key><false/>
</dict></plist>
EOF
      cat > "$REAPER_PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>${REAPER_LABEL}</string>
  <key>ProgramArguments</key>
  <array><string>${SCRIPT_PATH}</string><string>--reap-only</string></array>
  <key>StartInterval</key><integer>3600</integer>
  <key>StandardOutPath</key><string>${MAINT_LOG}</string>
  <key>StandardErrorPath</key><string>${MAINT_LOG}</string>
  <key>RunAtLoad</key><false/>
</dict></plist>
EOF
      launchctl unload "$PLIST_PATH" 2>/dev/null
      launchctl load "$PLIST_PATH"
      launchctl unload "$REAPER_PLIST_PATH" 2>/dev/null
      launchctl load "$REAPER_PLIST_PATH"
      echo "installed + loaded: $PLIST_LABEL (every 3 days), $REAPER_LABEL (hourly orphan reap)"
      exit 0
      ;;
    --uninstall)
      launchctl unload "$PLIST_PATH" 2>/dev/null
      launchctl unload "$REAPER_PLIST_PATH" 2>/dev/null
      rm -f "$PLIST_PATH" "$REAPER_PLIST_PATH"
      echo "uninstalled: $PLIST_LABEL, $REAPER_LABEL"
      exit 0
      ;;
    --dry-run) DRY_RUN=1 ;;
    --reap-only) REAP_ONLY=1 ;;
  esac
done

if [ "$REAP_ONLY" = "1" ]; then
  log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$MAINT_LOG"; }
  n=$(reap_orphans)
  [ "$n" -gt 0 ] && log "REAP: killed $n orphaned chroma-mcp process(es)"
  exit 0
fi

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$MAINT_LOG"; }

# ponytail: mount check via mount(8), no extra dep, fails safe if SSD absent
if ! mount | grep -q " on ${SSD_MOUNT} "; then
  log "SKIP: ${SSD_MOUNT} not mounted, refusing to touch/recreate claude-mem paths"
  exit 0
fi
if [ ! -d "$DATA_DIR" ]; then
  log "SKIP: ${DATA_DIR} missing under mounted SSD (unexpected), not auto-creating"
  exit 0
fi

before_total=$(du -sh "$DATA_DIR" 2>/dev/null | awk '{print $1}')
before_obs=$(du -sh "$OBSERVER_TRANSCRIPTS" 2>/dev/null | awk '{print $1}')

if [ "$DRY_RUN" = "1" ]; then
  log "DRY-RUN: would VACUUM claude-mem.db + chroma.sqlite3, prune >${RETENTION_DAYS}d in observer transcripts + own logs"
  n=$(find "$OBSERVER_TRANSCRIPTS" -name "*.jsonl" -mtime +${RETENTION_DAYS} 2>/dev/null | wc -l | tr -d ' ')
  m=$(find "$DATA_DIR/logs" -name "*.log" -mtime +${RETENTION_DAYS} 2>/dev/null | wc -l | tr -d ' ')
  log "DRY-RUN: would delete $n aged observer transcripts, $m aged own logs (data=$before_total observer=$before_obs)"
  exit 0
fi

# stop live writers so VACUUM gets a clean lock; they respawn lazily on next tool use
pkill -9 -f "worker-service.cjs --daemon" 2>/dev/null
pkill -9 -f "chroma-mcp" 2>/dev/null
sleep 1

sqlite3 "$DATA_DIR/claude-mem.db" "VACUUM;" 2>>"$MAINT_LOG"
sqlite3 "$DATA_DIR/chroma/chroma.sqlite3" "VACUUM;" 2>>"$MAINT_LOG"

find "$OBSERVER_TRANSCRIPTS" -name "*.jsonl" -mtime +${RETENTION_DAYS} -delete 2>/dev/null
find "$DATA_DIR/logs" -name "*.log" -mtime +${RETENTION_DAYS} -delete 2>/dev/null

after_total=$(du -sh "$DATA_DIR" 2>/dev/null | awk '{print $1}')
after_obs=$(du -sh "$OBSERVER_TRANSCRIPTS" 2>/dev/null | awk '{print $1}')
log "data: $before_total -> $after_total | observer-transcripts: $before_obs -> $after_obs"
