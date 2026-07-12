#!/usr/bin/env bash
# Skill wrapper — POSTs the user's text to the firetv-fleet API on Kali.
set -euo pipefail

API="${FIRETV_API:-http://192.0.2.230:7090}"
TEXT="$*"

if [ -z "${TEXT}" ]; then
  cat <<'EOF'
{"ok": false, "error": "empty_args", "hint": "provide a command — e.g. 'living room pause' or 'all home'"}
EOF
  exit 2
fi

# Build JSON body safely (no shell quoting issues).
BODY="$(python3 -c 'import json,sys; print(json.dumps({"text": sys.argv[1]}))' "${TEXT}")"

RESP="$(curl -sS --max-time 30 -w '\n__HTTP_CODE__%{http_code}\n' \
  -H 'content-type: application/json' \
  -X POST "${API}/api/v1/intent" \
  -d "${BODY}" 2>&1)" || {
  cat <<EOF
{"ok": false, "error": "kali_unreachable", "hint": "firetv-fleet-api on 192.0.2.230 isn't responding. SSH in and check 'systemctl status firetv-fleet-api'."}
EOF
  exit 3
}

CODE="$(echo "${RESP}" | sed -n 's/^__HTTP_CODE__//p')"
JSON="$(echo "${RESP}" | sed '/^__HTTP_CODE__/d')"

if [ "${CODE}" = "200" ]; then
  echo "${JSON}" | python3 -m json.tool
  exit 0
else
  echo "${JSON}" | python3 -m json.tool 2>/dev/null || echo "${JSON}"
  exit 1
fi
