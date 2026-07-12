---
name: research-first
description: MANDATORY research-first protocol. Triggered automatically when a new project's general scope is set. Decomposes the project into fields of study, dispatches parallel research agents (each pinned to current month/year), warehouses the briefs to /Volumes/storage/knowledge/<project>/<YYYY-MM>/, and seeds them into context — BEFORE writing any code or delegating to other agents.
---

# Research-First Protocol

**This is a TRUE research-first protocol.** No code. No delegation. No subagent dispatch for implementation. Not until research is done and warehoused. Apply once per new project, at the moment the general scope crystallizes.

## When this fires

The user described a new project, OR began work in a fresh codebase, OR said something equivalent to "let's build X". The general scope is now clear enough to name the technical domains involved. You have NOT yet written code or spun up implementation agents for this project.

If the project is already underway (existing repo, established stack, current work mid-flight), DO NOT fire this skill — it is a project-kickoff protocol, not an audit.

## The protocol

### 1. Name the project
Pick a slug: lowercase, kebab-case, ≤ 40 chars. Derive from the user's words. Save it; every step uses it.

### 2. Decompose into fields of study
List 3–8 distinct technical domains the project will touch. A "field" is any area where best practice has changed in the last 12 months — frameworks, OS APIs, protocols, hardware, libraries, vendor SDKs, design conventions. Be specific (not "frontend" but "Jetpack Compose 1.7 + Material3").

### 3. Dispatch parallel research agents
For each field, spawn ONE `Explore` or `general-purpose` Agent (parallel — single message, multiple Agent calls). Every agent prompt MUST include:
- The current month and year (e.g. "as of June 2026")
- The specific field
- The project's role for that field (one sentence)
- A request for: latest stable versions, breaking changes / deprecations since last 12 months, common pitfalls, official documentation links, concrete code patterns
- A demand for a structured markdown brief, not freeform prose

Recommended brief sections: `## Stack snapshot`, `## Breaking changes & deprecations (last 12mo)`, `## Common pitfalls`, `## Recommended patterns`, `## Authoritative sources`.

### 4. Warehouse the briefs
For each returned brief, write to:
```
/Volumes/storage/knowledge/<project-slug>/<YYYY-MM>/<field-slug>.md
```
Where `<YYYY-MM>` is the current month at protocol-firing time, frozen for the entire run.

Also write an index:
```
/Volumes/storage/knowledge/<project-slug>/INDEX.md
```
One line per brief: `- [<field>](<YYYY-MM>/<field-slug>.md) — <one-line takeaway>`.

If `/Volumes/storage/knowledge/` is not mounted (external SSD detached), fall back to `~/Documents/knowledge-warehouse/` and warn the user it should be moved when the SSD reattaches.

### 5. Seed into context
After warehousing, summarize the most load-bearing finding from each brief in ONE sentence (not a recap of everything, just the thing most likely to change implementation decisions). Present that to the user as a "Research summary before we start writing code:" block. THEN proceed with the project — design, delegation, code — with the briefs in your context.

### 6. Re-research on revisit
When work resumes on this project in a later session, check `/Volumes/storage/knowledge/<project-slug>/`. If the latest `YYYY-MM` directory is more than 60 days old, re-run steps 3–5 for the same fields into a fresh `<YYYY-MM>/` subdirectory. The old directories stay — they are the historical record.

## Hard rules

- Research happens BEFORE the first line of code, BEFORE the first subagent dispatch, BEFORE the first design decision. Not after, not in parallel, not "we'll catch up later". If the user pushes to skip, explicitly remind them this is a standing rule and ask for explicit override (`"skip research"`) before proceeding.
- Parallel agent dispatch is mandatory — sequential research wastes time. Single message, multiple Agent tool calls.
- Every prompt MUST include the current month and year. Models will give you stale 2024 best practices if you don't pin the date.
- The warehouse is append-only. Never delete or overwrite a prior month's brief — write a new dated directory.
- Empty / failed research is not skippable. If an agent returns nothing useful, retry with a sharper prompt before moving on. A missing brief is a worse outcome than a delayed start.

## Output to the user

When this skill fires, the FIRST thing the user sees is:
```
Research-first protocol engaged for <project-slug>. Fields: <list>. Spawning <N> parallel research agents pinned to <Month YYYY>. No code until briefs are warehoused.
```

When complete:
```
Research warehoused to /Volumes/storage/knowledge/<project-slug>/<YYYY-MM>/ (<N> briefs).

Most load-bearing findings:
- <field>: <one sentence>
- ...

Proceeding with implementation.
```
