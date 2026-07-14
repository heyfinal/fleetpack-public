# FLEETPACK — a fleet-of-agents scaffold for Claude Code

**BBCCFCC** — Built By Claude Code For Claude Code.

FLEETPACK turns a set of Claude Code instances into **one company**: every machine
becomes a named, titled, self-evolving *employee* with its own lane and knowledge
base, coordinated by a chief-orchestrator agent, all sharing one synced brain and
one work board.

This repository is a **generic, reusable scaffold** — the orchestration doctrine,
the employee/roster identity system, the delegation and self-evolution machinery,
and a library of example specialist-agent shells. It is **not** anyone's live
configuration: every operator name, address, credential, project, and business
detail has been replaced with illustrative placeholders (an example operator
"Morgan", `192.0.2.x` documentation IPs, `example.com` addresses). Clone it, point
it at your own fleet, and fill in your own lanes.

## What's inside

```
CLAUDE.md.template     # global operating profile (templated placeholders)
SOUL.md.template       # canonical identity/doctrine profile
package/
  agents/              # ~36 agent lanes — orchestrator + reusable specialist shells
  scripts/             # employment/delegation engine (register agents, callsigns, sync, evolve)
  hooks/               # session-start / prompt hooks
  skills/  commands/   # skills + slash-command scaffolding
  roster.json, ROSTER.md   # the org chart: lane → callsign + title
```

## The idea

- **Identity** — each lane is an employee with a callsign (from a name pool) and a
  job title; `register_agent.py` assigns non-colliding names and stamps an identity banner.
- **Doctrine** — a chief orchestrator delegates *outcomes* with commander's intent,
  routes work to the lowest competent lane, and verifies against ground truth rather
  than hand-holding.
- **Shared brain + work board** — memory, knowledge bases, and a company TODO stay in sync.
- **Self-evolution** — lanes append dated lessons to their KB after every engagement,
  so the fleet learns from its own work.

## Use

Copy the templates, replace the `{{PLACEHOLDER}}` values and the illustrative
"Morgan"/`192.0.2.x`/`example.com` content with your own, and drop the `package/`
tree into your `~/.claude/`. Start small — the orchestrator lane plus a couple of
specialist lanes — then grow the roster as you need it.

> Credentials, private keys, and personal data are intentionally **absent** from
> this scaffold. Supply your own secrets locally; never commit them.

## Credits

- **Daniel Gillaspy ([@heyfinal](https://github.com/heyfinal))** — EIR & CPO, author.
- **METATRON — Chief Orchestrator (HMFIC)** — designed and built this scaffold.

_With thanks to Anthropic._

## License

MIT — see [LICENSE](LICENSE).
