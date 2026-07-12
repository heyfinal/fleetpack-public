#!/bin/bash
FILE="${CLAUDE_TOOL_INPUT_FILE_PATH:-}"
if [ -n "$FILE" ] && [ -f "$FILE" ]; then
  BACKUP_DIR="$HOME/.claude/backups/$(date +%Y%m%d)"
  mkdir -p "$BACKUP_DIR"
  cp "$FILE" "$BACKUP_DIR/$(basename "$FILE").$(date +%H%M%S).bak" 2>/dev/null || true
fi
