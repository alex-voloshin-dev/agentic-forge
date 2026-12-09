---
type: release
feature: agentic-forge-2026.12.3
status: final
version: 2026.12.3
date: 2026-12-09
changelog:
  - "Changed (breaking): supported Claude Code is 2.1.323 or later, about the last month (ADR 0119). plugin.json declares engines claude-code >=2.1.323; Tier-0 checks the form and the minimum; CONTRIBUTING.md moves the floor at each release."
  - "Changed: the subagent tool is called Agent everywhere: allowed-tools of 15 skills, skill and pattern prose, CLAUDE.md and the living docs. A test keeps Task from coming back as a tool name."
  - "Removed (breaking on Claude Code before 2.1.63): the budget hook no longer counts Task; the diagnostics bundle no longer reads the pre-2.1 ~/.claude/plugins/config.json registry."
  - "Added: docs/codex.md, agentic-forge in Codex CLI as an unsupported host (phase 0 of the Codex parity study), every statement labelled observed, per source or predicted."
  - "Added: a role card can point at a key on a kommutator project topic with board:<topic>#<key> (topic may hold ':' and '/'); board:<topic>/<key> is unchanged (ADR 0118 amendment, item 13)."
  - "Added: user-level roles.applies_to limits where the one-time 'no role set - cards exist' notice is given for cards from a user-level roles.dir (ADR 0118 amendment, item 14)."
breaking:
  - "Claude Code before 2.1.323 is no longer supported. 2.1.323 and later read the field and meet it; 2.1.76-2.1.322 ignore the engines field and still load the plugin, unsupported; 2.0.15-2.1.75 reject the manifest key."
  - "The budget hook no longer counts a Task spawn, so Claude Code before 2.1.63 has no subagent budget."
  - "Releases 2026.12.1 and 2026.12.2 drop a whole config file (user-level or repo) that contains roles.applies_to when jsonschema is installed; update every installation before adding the key, and keep it out of committed repo files."
---
# Release 2026.12.3

Two field items for role cards, plus the supported-version policy: agentic-forge now supports Claude Code
versions from about the last month.

## What changed

- **Supported Claude Code: 2.1.323 or later** ([ADR 0119](../../architecture/decisions/0119-supported-claude-code-versions.md)).
  - `plugin/.claude-plugin/plugin.json` declares `"engines": {"claude-code": ">=2.1.323"}`. 2.1.323 is the
    first version that reads the field, so it is also the lowest floor the field can express.
  - The policy's own rule (the version current one month before the release date) gives 2.1.321 for
    2026-12-09; the floor never goes below 2.1.323, so it stays there.
  - CONTRIBUTING.md "Moving the Claude Code floor" moves it at each release from the npm publish dates.
    Tier-0 checks the form and the minimum; a test checks that README.md and docs/configuration.md name it.
- **Compatibility code for older versions removed.**
  - The budget hook counts `Agent` and Codex's `<namespace>spawn_agent`, no longer `Task`.
  - The diagnostics bundle no longer falls back to `~/.claude/plugins/config.json`.
  - `Task` is renamed `Agent` in the `allowed-tools` of 15 skills (14 plugin skills plus skill-factory),
    in skill and pattern prose, CLAUDE.md and the living docs. Descriptions are unchanged, so the listing
    stays 5,970 characters.
- **docs/codex.md** says what is known about running the plugin in Codex CLI, an unsupported host: observed on
  one machine, per the openai/codex source with file and line, or predicted.
- **Role cards, item 13.** `handoff` and `also_read` accept `board:<topic>#<key>`, whose topic may hold `:` and
  `/`, so a card can name `project:github.com/org/repo`. The old `board:<topic>/<key>` is unchanged. Neither
  is read.
- **Role cards, item 14.** A user-level `roles.applies_to` (a list, or one string, of absolute or `~/`
  directories) limits the "no role set — cards exist" notice for cards from a user-level `roles.dir` to
  sessions inside a listed directory. Bad entries are counted in a notice. Unset changes nothing.
  A repo-level value is ignored with a warning. `plugin/config.example.json` leaves the key out on purpose.

## How it was checked

| Gate | Result |
| --- | --- |
| Tier-0 | `dev/validate.py` (listing 5970/5970), `ruff`, `mypy`, `dev/hook_smoke.py` under Python 3.9, the dry runs, `dev/sync_models.py`, the full pytest suite |
| Live, Claude Code 2.1.333 | `--plugin-dir` loads a plugin whatever its `engines` says (a throwaway plugin with `>=9.0.0` loaded). The budget hook fired on an `Agent` spawn (2026.12.2). |
| Review, floor | Two rounds: codex approved both; the reviewer's round-2 major (docs/codex.md overclaimed that hooks run) was fixed. |
| Review, items 13-14 | Four rounds, the fourth approved by the owner: reviewer, security-engineer, codex. All approve in the end. |

## Not validated

- **Refusal at install from the marketplace below the floor** was not tested live: no Claude Code below 2.1.323
  that reads `engines` exists, and the floor equals that first version.
- **Tier-1, Tier-1b, Tier-2 and Tier-3 were not re-run.** Skill bodies changed only by the `Task` to `Agent`
  rename in prose and `allowed-tools`; no description, role or routing text changed.
- **The Codex statements in docs/codex.md** are per source unless labelled observed; none was run end to end.
- **Items 13 and 14 were not run in a live role window.** They are covered by unit tests through
  `roles.load`, `settings.resolve` and the session-start hook's `main`.
