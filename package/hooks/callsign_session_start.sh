#!/usr/bin/env bash
# Claude Code SessionStart hook (callsign v0.3).
#
# Auto-claims a callsign for the new session, bound to $CLAUDE_SESSION_ID.
# Idempotent on resume/clear (no double-claim). Agent can override with
# `callsign claim <NewName>` and announce the change.
#
# Behavior is implemented in the python module callsign.hooks.session_start
# rather than inline here — heredocs in bash hooks fail silently and we've
# been bitten by that.
#
# Wire into ~/.claude/settings.json for EVERY SessionStart matcher (startup,
# clear, resume, compact) so /clear doesn't strand a session unregistered.

set -uo pipefail

if ! command -v callsign >/dev/null 2>&1; then
    printf '{"continue":true,"suppressOutput":true}\n'
    exit 0
fi

# Resolve the Python that owns the installed `callsign` package. The CLI
# launcher at ~/.local/bin/callsign points at a managed venv; use the same
# interpreter so the hooks module imports without PATH-resolution surprises.
CALLSIGN_PY="${HOME}/.local/share/callsign/venv/bin/python"
if [ ! -x "${CALLSIGN_PY}" ]; then
    CALLSIGN_PY="$(command -v python3 || command -v python)"
fi
if [ -z "${CALLSIGN_PY}" ]; then
    printf '{"continue":true,"suppressOutput":true}\n'
    exit 0
fi

# Pass the bash hook's parent PID — that's Claude Code itself, which lives
# the whole session. Using the python process's getppid() instead would
# resolve to this short-lived bash hook, and reap_dead would retire the
# session the moment the hook exits.
export CALLSIGN_PARENT_PID="${PPID}"

# Ensure the log dir exists BEFORE the stderr redirect, else on a fresh
# install the redirect quietly drops every diagnostic message.
mkdir -p "${HOME}/.callsign/logs" 2>/dev/null || true

# Run the hook module. `-m` ensures the module path resolution works
# regardless of CWD.
"${CALLSIGN_PY}" -m callsign.hooks.session_start 2>>"${HOME}/.callsign/logs/session_start.stderr"
rc=$?

# Defensive: if the python module errored without printing anything, emit a
# minimal continue payload so Claude Code doesn't hang.
if [ $rc -ne 0 ]; then
    printf '{"continue":true,"suppressOutput":true}\n'
fi
exit 0
