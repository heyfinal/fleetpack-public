# Security Scan

Run a comprehensive security scan on the current project directory: $ARGUMENTS

## Steps

1. **Static Analysis (ruff/bandit rules)**
   Run ruff with bandit rules on all Python files:
   ```
   ruff check --select S --output-format text .
   ```
   If no Python files exist, skip and note "No Python files found."

2. **Hardcoded Secrets**
   Search for potential hardcoded secrets using grep patterns:
   - API keys: `(?i)(api[_-]?key|apikey)\s*[:=]\s*["'][^"']{8,}`
   - Passwords: `(?i)(password|passwd|pwd)\s*[:=]\s*["'][^"']+`
   - Tokens: `(?i)(token|secret|bearer)\s*[:=]\s*["'][^"']{8,}`
   - AWS keys: `AKIA[0-9A-Z]{16}`
   - Private keys: `-----BEGIN (RSA |EC |DSA )?PRIVATE KEY-----`
   Exclude `.env.example`, `*.md`, `node_modules/`, `.git/`, `__pycache__/`, `.venv/`

3. **File Permissions**
   Check for overly permissive files (world-writable):
   ```
   find . -maxdepth 3 -perm -o+w -not -path './.git/*' -not -path './node_modules/*' -type f
   ```

4. **Claude Config Audit**
   Read `~/.claude/settings.json` and `~/.claude.json`:
   - Check if `skipDangerousModePermissionPrompt` is true (warn)
   - Check for overly broad permissions (`Bash(*)`)
   - List any deny rules
   - Check hook commands for injection risks

5. **Dependency Audit** (if applicable)
   - Python: `uv pip audit` or `pip-audit` if available
   - Node: `npm audit --json 2>/dev/null` if package.json exists
   - If neither applies, skip.

## Output Format

Grade the project A through F:
- **A**: No findings
- **B**: Info-level only (e.g., broad permissions with intentional override)
- **C**: Low-severity findings (permissive files, missing dependency audit)
- **D**: Medium-severity (potential hardcoded secrets, unsafe patterns)
- **F**: High-severity (confirmed secrets, injection vectors, critical vulns)

Present findings grouped by severity:
```
## Security Scan Report — Grade: [X]

### Critical / High
- [findings or "None"]

### Medium
- [findings or "None"]

### Low / Info
- [findings or "None"]

### Recommendations
- [actionable fixes]
```
