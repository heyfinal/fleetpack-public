#!/bin/bash
#
# VNC Resolution Auto-Flipper — detects active Screen Sharing clients and flips display
# Install: launchd plist at ~/.launchAgents/com.morgan.vnc-res-watcher.plist
# Uninstall: launchctl unload ~/.launchAgents/com.morgan.vnc-res-watcher.plist && rm ~/.launchAgents/com.morgan.vnc-res-watcher.plist
#

set -euo pipefail

# Config
DISPLAY_ID="93C05DF9-AB78-46A7-AD9B-745326F6BEB9"
NATIVE_RES="3440x1440"
NATIVE_HZ="50"
AIR_RES="1680x1050"
AIR_HZ="60"
POLL_INTERVAL=2
LOG_FILE="${HOME}/.claude/logs/vnc_res_watcher.log"
DISPLAYPLACER_BIN="/opt/homebrew/opt/displayplacer/bin/displayplacer"

# Ensure log dir exists
mkdir -p "$(dirname "$LOG_FILE")"

log() {
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG_FILE"
}

get_current_res() {
  $DISPLAYPLACER_BIN list 2>/dev/null | grep "^Resolution:" | awk '{print $2}'
}

has_vnc_clients() {
  # Check for ESTABLISHED connections on port 5900 (VNC/RFB)
  # Returns 0 if clients are connected, 1 if not
  [[ -n "$(lsof -iTCP:5900 -sTCP:ESTABLISHED 2>/dev/null)" ]]
}

set_resolution() {
  local res_w res_h hz
  res_w="${1%x*}"
  res_h="${1#*x}"
  hz="$2"
  $DISPLAYPLACER_BIN "id:${DISPLAY_ID} res:${res_w}x${res_h} hz:${hz} color_depth:8 enabled:true scaling:off origin:(0,0) degree:0" 2>/dev/null || return 1
}

main() {
  local current_res target_res

  while true; do
    current_res="$(get_current_res)"

    if has_vnc_clients; then
      target_res="$AIR_RES"
      if [[ "$current_res" != "$AIR_RES" ]]; then
        set_resolution "$AIR_RES" "$AIR_HZ" && \
          log "VNC client detected → switched to $AIR_RES @ ${AIR_HZ}Hz"
      fi
    else
      target_res="$NATIVE_RES"
      if [[ "$current_res" != "$NATIVE_RES" ]]; then
        set_resolution "$NATIVE_RES" "$NATIVE_HZ" && \
          log "No VNC clients → switched back to $NATIVE_RES @ ${NATIVE_HZ}Hz"
      fi
    fi

    sleep "$POLL_INTERVAL"
  done
}

main "$@"
