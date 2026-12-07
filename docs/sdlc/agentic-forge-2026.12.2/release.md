---
type: release
feature: agentic-forge-2026.12.2
status: final
version: 2026.12.2
date: 2026-12-07
changelog:
  - "Fixed: the subagent budget counts spawns again. Claude Code renamed the subagent tool from Task to Agent in 2.1.63, and the budget hook counted only Task, so subagent_budget.soft (25) never warned and subagent_budget.hard (50) never blocked. One helper, guardrails.is_subagent_tool, now decides what is a spawn (Task, Agent, or any Codex <namespace>spawn_agent, never an MCP tool); the hook is registered on an anchored, look-around-free matcher."
breaking: []
---
# Release 2026.12.2

One fix: the subagent budget hook works again on current Claude Code.

## What changed

- **The defect.**
  - Claude Code 2.1.63 renamed the subagent tool from `Task` to `Agent`
    ([sub-agents docs](https://code.claude.com/docs/en/sub-agents)).
  - The budget hook was registered on the matcher `Task` and counted only a `tool_name` of `Task`.
  - So since that version it counted no spawn: `subagent_budget.soft` (25) never warned and `subagent_budget.hard`
    (50) never blocked.
  - One maintainer's audit log has 158 `Agent` calls and no `Task` call since 2026-11-02.
- **The fix.** One helper, `guardrails.is_subagent_tool`, decides what is a spawn. It accepts:
  - exactly `Task`, kept for Claude Code before 2.1.63;
  - exactly `Agent`;
  - any `<namespace>spawn_agent`, which is how Codex CLI names its spawn tool. The namespace is configurable and
    validated as `^[a-zA-Z0-9_-]+$` in openai/codex at rust-v0.173.0.

  A name starting `mcp__` never counts. The hook is registered on `^(Task|Agent|[A-Za-z0-9_-]*spawn_agent)$`, which is
  anchored and has no look-around. The handler's own check keeps the count exact, whatever a host's matcher lets
  through.
- **Docs.** ADR 0019 is amended. `docs/architecture/guardrails.md`, `docs/configuration.md` and the config schema's
  description are updated.

## How it was checked

| Gate | Result |
| --- | --- |
| Tier-0 | `dev/validate.py`, `ruff`, `mypy`, the full pytest suite, `dev/hook_smoke.py` under Python 3.9 (the smoke now spawns with `Agent`) |
| Live, Claude Code | With `AGENTIC_FORGE_SUBAGENT_HARD=0`, `claude -p` with this build blocked a spawn: "subagent budget exceeded (1 > hard cap 0)". The tool name was `Agent`, and the anchored matcher fired. The same run on 2026.12.1 spawned without a block. |
| Review | Four rounds, the fourth approved by the owner. The reviewer approved from round 2; codex approved in round 4. Codex's findings added the Codex v2 and custom-namespace names and the MCP exclusion. |

## Not validated

- **The Codex names have not been run against a live Codex.** They come from the openai/codex source at rust-v0.173.0,
  and the docs cite file and line for each.
- **Tier-1, Tier-1b, Tier-2 and Tier-3 were not re-run.** No skill description, role or routing text changed.
- **Whether `Task` in a skill's `allowed-tools` still grants the `Agent` tool** is not documented by Claude Code and was
  not tested. The documented alias covers settings and agent definitions.
