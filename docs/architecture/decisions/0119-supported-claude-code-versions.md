# ADR 0119 — Supported Claude Code versions: about the last month

Status: Accepted (implemented)
Date: 2026-12-07

## Context

The owner's policy, 2026-12-07: the plugin does not support old Claude Code versions; the furthest back it goes is
the versions from one month before. Until now nothing said which versions were supported, so the code carried
branches for versions nobody here runs:

- The budget hook counted `Task` as well as `Agent`. Claude Code renamed the subagent tool in 2.1.63
  ([sub-agents docs](https://code.claude.com/docs/en/sub-agents)); ADR 0019's 2026-12-06 amendment kept `Task` "for
  older versions".
- The diagnostics bundle read the pre-rename plugin registry `~/.claude/plugins/config.json` when
  `installed_plugins.json` was missing.
- ADR 0103 says "The plugin pins no CLI version"; ADR 0113 and 0116 qualify `omitClaudeMd` with "Claude Code 2.1.271
  or later".
- Skills, patterns and docs named the subagent tool `Task`, the name before 2.1.63.

Claude Code 2.1.323 added `engines` to `plugin.json`: "plugins outside their stated Claude Code version range are not
installed, updated or loaded" (CHANGELOG 2.1.323; [plugins reference](https://code.claude.com/docs/en/plugins-reference),
which gives the syntax `"engines": {"claude-code": ">=2.1.323"}`, a node-semver range, and says the field requires
Claude Code v2.1.323 or later; versions v2.0.15 to v2.1.75 reject the key as "Unrecognized key"). So three bands
behave differently: 2.1.323 and later read the range and refuse a plugin outside it (per the docs;
a `--plugin-dir` load is not refused, see Consequences); 2.1.76 to 2.1.322 ignore the
key and load the plugin; 2.0.15 to 2.1.75 reject the manifest. The docs do not describe the message a user sees
when a plugin is out of range.

Release dates from the npm registry (`npm view @anthropic-ai/claude-code time --json`): 2.1.319 was current on
2026-11-06, 2.1.321 on 2026-11-09, and 2.1.337, the latest, was published on 2026-12-04. The maintainer's machine runs
2.1.333.

## Decision

1. **Supported means released within about the last month.** At a release, the supported versions are those from
   the version current one month before the release date up to the newest.
2. **The floor is declared, not described.** `plugin/.claude-plugin/plugin.json` carries
   `"engines": {"claude-code": ">=2.1.323"}`. 2.1.323 is the first version that reads `engines`, and it is inside
   today's window: the version current a month ago (2.1.319 to 2.1.321) is older, and a floor below 2.1.323 would
   name versions that never read it. At this floor the key refuses no version that reads it; it starts excluding
   versions once the floor moves past 2.1.323. The declaration states the policy; it does not by itself keep an
   older Claude Code from loading the plugin (see Consequences). `engines` goes in `plugin.json` only.
   `marketplace.json` does not carry it:
   the docs do not say whether a marketplace entry's value is checked, and a second copy would be a second place to
   drift.
3. **The floor moves at each release** to the newest version published on or before the release date minus one
   month (UTC, npm registry dates), never past the version the maintainer ran the gate and the live evals on, never
   below 2.1.323, and never down. The step is in CONTRIBUTING.md, "Cutting a release".
4. **Tier-0 holds it.** `validation.validate_engines`, run by `dev/validate.py` in this repository, fails unless
   `engines["claude-code"]` is exactly `>=X.Y.Z` with `X.Y.Z` at least 2.1.323. It runs only with the repository
   marker, as the docs checks do: the floor is this project's policy, not a rule for any plugin directory.
5. **Code for versions below the floor goes, in the same change that moves it.**
   - Dropped now: `Task` in `guardrails.is_subagent_tool` and in the budget hook's matcher, now
     `^(Agent|[A-Za-z0-9_-]*spawn_agent)$` (the Codex `<namespace>spawn_agent` rule and the `mcp__` exclusion stay;
     they are another host, not an old version); the diagnostics bundle's fallback to
     `~/.claude/plugins/config.json`.
   - Renamed: the subagent tool is `Agent` in every skill's `allowed-tools`, in skill, reference and pattern prose,
     in the maintainer skill, in library comments and in the living architecture docs. "Fork a reviewer (via
     `Task`)" became "spawn a reviewer via the `Agent` tool": `fork` names a subagent type that inherits the
     parent's context (ADR 0073), not spawning in general. A Tier-0 test fails if a skill, role or pattern names
     `Task` as the tool again.
6. **What stays.** Notes that say which version something was measured on ("measured on Claude Code 2.1.331"): they
   are provenance, not compatibility. ADR bodies, `docs/sdlc/` release records and CHANGELOG history: they are the
   record of what was true then. `Bash(git diff:*)`-style permission rules: the permissions docs still give
   `Bash(x:*)` as equivalent to `Bash(x *)`, so it is not a compatibility form. `agent_eval._parse_cli_json` still
   degrades on unexpected CLI output; it now says it guards against odd or garbled output, not an older CLI.

## What was verified

- **`Agent` in `allowed-tools` changes no permission.** Live on Claude Code 2.1.333, 2026-12-07: a throwaway plugin
  skill run with `claude -p "run spawnprobe" --permission-mode default --allowedTools "Skill"` spawned a
  general-purpose subagent with no prompt and no `permission_denials`, whether its `allowed-tools` named `Agent`,
  `Task`, or neither (`Read`). The subagent tool needs no approval in default mode, so `allowed-tools` does not gate
  it, and the rename only corrects the name. This answers the open question in the 2026.12.2 release record
  ("Whether `Task` in a skill's `allowed-tools` still grants the `Agent` tool").
- **`--plugin-dir` does not enforce the range.** Live on Claude Code 2.1.333, 2026-12-07: a throwaway plugin loaded
  with `claude --plugin-dir` and `"engines": {"claude-code": ">=9.0.0"}` still loaded its skill.
- **Not verified:** that a marketplace install outside the range is refused. That is the docs' statement (CHANGELOG
  2.1.323) and was not exercised here. Tier-0 checks the key's form and minimum, and a test checks that README.md and
  docs/configuration.md name the same floor as `plugin.json`.

## Alternatives considered

- **Keep the compatibility branches, declare nothing.** Rejected by the owner's policy, and it leaves code for versions
  no one here runs or tests.
- **A floor at the version current one month ago (2.1.319 or 2.1.321).** Those versions do not read `engines`, so the
  declared range would mean nothing to them; 2.1.323 is the lowest floor any version reads.
- **An upper bound too (`>=2.1.323 <2.2`).** Rejected: a newer Claude Code is always supported, and a cap would stop
  the plugin loading on the day a version ships.
- **`engines` in `marketplace.json` as well.** Deferred until the docs say whether it is read there.

## Consequences

- Supported: Claude Code 2.1.323 or later (about the last month). Older versions are not supported even where the
  plugin still loads. README.md and docs/configuration.md say exactly that; the fix for an old version is to update
  Claude Code (`claude update`).
- What an older Claude Code does with the manifest depends on its band. 2.1.76 to 2.1.322 ignore `engines` and load
  the plugin, unsupported. 2.0.15 to 2.1.75 reject the key ("Unrecognized key"), so the manifest no longer passes
  their check: a breaking change for anyone still on them. 2.1.323 and later read the range; at today's floor it
  excludes none of them.
- **Each later floor move is breaking** for the versions it passes: per the docs, a marketplace install on a version
  below the floor is no longer installed, updated or loaded. `--plugin-dir` loads the plugin regardless (verified
  above). The CHANGELOG flags each move.
- Each release costs one more step: look up the dates, move the floor, delete what fell below it.
- A user who stays on one version for more than a month falls out of support at the next release.

## Exit criteria

- `plugin.json` declares `engines["claude-code"]` as `>=2.1.323`; `dev/validate.py` fails without it, on another
  range form, or below 2.1.323.
- No `Task` in the budget hook, its matcher, the diagnostics bundle, any skill's `allowed-tools`, or skill, pattern
  and role prose; a test guards the last two.
- CONTRIBUTING.md has the release step; README.md, docs/configuration.md and CLAUDE.md state the policy, and a test
  holds README.md and docs/configuration.md to the floor in `plugin.json`.

## Amends

- [0019](0019-l4-guardrails.md): `Task` is no longer counted by the budget hook.
- [0103](0103-a-checkout-does-not-steer-the-watcher.md): the plugin now declares a minimum Claude Code version.
- [0113](0113-cheap-delegation-first-steps.md), [0116](0116-the-reader-role-the-clerk-deferred.md): "Claude Code
  2.1.271 or later" for `omitClaudeMd` is now inside the supported range.
