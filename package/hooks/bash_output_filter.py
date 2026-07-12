#!/usr/bin/env python3
"""bash_output_filter.py — PreToolUse(Bash) token-saver.

Rewrites a narrow allowlist of KNOWN-verbose Bash commands (test runners,
builds) so their output is captured to a temp file and only a filtered view
(error/fail lines + head + tail + line count + full-output path) reaches the
model. Conservative by design:
  * acts ONLY on an allowlist of verbose-prone program invocations
  * NEVER touches commands the user/model already paginated, redirected,
    piped to a filter, backgrounded, or that use heredocs/process-subst
  * small output (<=200 lines) passes through untouched (nothing swallowed)
  * full output is always preserved on disk and its path is reported
  * preserves the real exit status so pass/fail is never hidden
  * permissionDecision = "defer" -> normal permission flow is unchanged

Contract (Claude Code 2.x): emit hookSpecificOutput.updatedInput on stdout,
exit 0. updatedInput REPLACES tool_input, so all original fields are kept.
"""
from __future__ import annotations

import json
import re
import sys

# Verbose-prone program invocations (whole-word / phrase). Curated, not broad.
TRIGGER = re.compile(
    r"""(?xi)
    (?:^|[\s;&|(])
    (?:
        pytest | py\.test
      | (?:python3?\s+-m\s+(?:pytest|unittest))
      | (?:uv\s+run\s+(?:pytest|-m\s+pytest))
      | jest | vitest | mocha
      | npm\s+(?:test|run\s+(?:test|build|lint))
      | (?:pnpm|yarn)\s+(?:test|build|lint)
      | cargo\s+(?:test|build|check|clippy)
      | go\s+(?:test|build|vet)
      | (?:make|ninja|ctest|bazel|tox|gradle|\./gradlew|mvn)
    )
    \b
    """
)

# If any of these are present the user/model already controls output volume,
# or wrapping would change semantics -> leave the command alone.
HAS_FILTER = re.compile(
    r"""(?xi)
    (\|\s*(head|tail|less|more|wc|grep|rg|jq|awk|sed|cut|sort|uniq|tee|fzf))
    | (>\s*/|>>|\btee\b|2>&1\s*>|\s>\s)
    | (<<|<\() | (\$\{__co)          # heredoc / procsub / our own sentinel
    | (&\s*$) | (\s&\s)              # backgrounded
    """
)

WRAPPER = (
    '__co="$(mktemp -t ccbash 2>/dev/null || mktemp)"; (\n'
    "{orig}\n"
    ') >"$__co" 2>&1; __ec=$?; '
    '__n="$(wc -l <"$__co" | tr -d " ")"; '
    'if [ "${{__n:-0}}" -le 200 ]; then cat "$__co"; else '
    'echo "-- filtered: ${{__n}} lines | full output: $__co | exit ${{__ec}} --"; '
    'echo "-- matched (error/fail/warn) --"; '
    "grep -niE 'error|fail|fatal|exception|traceback|panic|assert|FAILED|✗|❌' "
    '"$__co" | head -60; '
    'echo "-- head 40 --"; head -40 "$__co"; '
    'echo "-- tail 60 --"; tail -60 "$__co"; fi; '
    'exit "${{__ec:-0}}"'
)


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0  # never block on parse error
    if data.get("tool_name") != "Bash":
        return 0
    ti = data.get("tool_input") or {}
    cmd = ti.get("command") or ""
    if not cmd.strip():
        return 0
    if ti.get("run_in_background"):
        return 0  # streaming/background output, don't capture
    if HAS_FILTER.search(cmd):
        return 0
    if not TRIGGER.search(cmd):
        return 0

    orig = cmd.strip().rstrip(";").rstrip()
    new_cmd = WRAPPER.format(orig=orig)
    updated = dict(ti)
    updated["command"] = new_cmd
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "defer",
            "updatedInput": updated,
        }
    }
    json.dump(out, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
