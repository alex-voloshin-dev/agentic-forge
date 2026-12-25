# agentic-forge in Codex CLI (unsupported host)

agentic-forge is a Claude Code plugin. Claude Code is the only supported host
([ADR 0001](architecture/decisions/0001-claude-code-only-greenfield.md)), and no Codex pilot has been approved. Codex
CLI can still install this plugin from our marketplace, so this page says what is known about running it there. It is
phase 0 of a parity study: documentation only, nothing changes in the plugin for Codex.

Each statement carries one label:

- **observed**: seen on one machine, codex-cli 0.173.0, 2026-12-06, read-only probes (`~/.codex` was not modified);
- **per source**: read in the openai/codex source at tag `rust-v0.173.0` (paths below are under `codex-rs/`) or in the
  Codex docs, not run;
- **predicted**: what the source implies, not yet seen happen.

Nothing of the plugin is measured on Codex: no eval transport loads it there, so none of this is a parity claim.

## What works

- **Install and update from our marketplace** (observed). `codex plugin list` showed `agentic-forge@agentic-forge
  installed, enabled` at 2026.11.22 in the morning and 2026.12.1 in the evening of the same day, from our
  `.claude-plugin/marketplace.json`. Codex reads `.claude-plugin/plugin.json` after `.codex-plugin/plugin.json`
  (per source, `exec-server-protocol/src/protocol.rs:56-60`). What triggered the update was not traced, and a fresh
  install was not tested.
- **The skills are listed** (observed). `codex debug prompt-input` listed all 29 skills, not the 16 Claude Code shows:
  Codex parses only `name`, `description` and `metadata.short-description` (per source, `skills/src/parser.rs:6-20`),
  so it ignores `disable-model-invocation` and lists the 13 off-listing skills (the `*-patterns` packs,
  `engineering-standards`, `diagnostics-bundle`, `pr-watch`) as model-invocable too. It does not read
  `allowed-tools` either (per source).
- **Our hooks were approved on this machine** (observed: `~/.codex/config.toml` holds approval keys for our
  `pre_tool_use`, `post_tool_use`, `session_start` and `user_prompt_submit` hooks). Whether those approvals still
  matched the updated 2026.12.1 bundle was not checked; per the prediction below they would not. That an approved
  hook runs and a never-approved one is skipped with a start-up warning to open `/hooks` is per the Codex hooks
  docs. Which allow, block and warning outcomes the gates produce on Codex was not observed.
- **The subagent budget counts Codex spawns** (per source; since 2026.12.2). A spawn reaches a hook as `spawn_agent`,
  or `<namespace>spawn_agent` outside the default namespace (`core/src/tools/registry.rs:1273-1281`,
  `core/src/tools/hook_names.rs:41-52`, `core/src/tools/mod.rs:53-67`), and the budget hook counts both. Not run
  against a live Codex.

## What does not hold

- **The subagent roles do not ship** (per source). A Codex plugin manifest has no agents field
  (`plugin/src/manifest.rs:14-22`). Our seven roles in `plugin/agents/` (`software-engineer`, `reviewer`, `architect`,
  and the rest) are not available to a skill that delegates to them by name; Codex's built-in roles are `default`,
  `worker` and `explorer` (`core/src/agent/role.rs:299-340`).
- **Read-only roles are not enforced** (per source). Codex has no per-tool allowlist for a subagent: "they don't
  create a separate read-only sandbox" (Codex subagents docs). A role's `tools:` list has no effect.
- **The `role_scope` hook is skipped** (per source). Its matcher `^(?!(?:Read|Grep|Glob)$).*` uses look-ahead, which
  Rust's `regex` does not support, so Codex skips the whole group with a warning (`hooks/src/engine/matcher.rs:12-22`,
  `hooks/src/engine/discovery.rs:635-649`).
- **Compaction instructions do not apply** (per source). Codex ignores plain stdout from a PreCompact hook, and its
  output schema has no field for instructions (Codex hooks docs; `pre-compact.command.output.schema.json`), so a role
  session's compaction instructions are lost. The SessionStart re-injection should still work (predicted): Codex
  runs SessionStart with `source: compact` before the next model request (Codex hooks docs). Whether the role
  block fits Codex's ~2,500-token cap on hook context was not checked.
- **A shared app-server gives every thread one role** (field reports). `AGENTIC_FORGE_ROLE` does reach the hook:
  field reports saw it on codex-cli 0.177.3 with app-server 0.179.0 and 0.180.0. But threads on one shared
  app-server all get the variable of the process that started that server, so every window got one seat's card.
  `codex app-server daemon stop` returns "stopped" yet leaves the `codex app-server daemon pid-update-loop`
  supervisor alive, and an app-server auto-update later respawns the server from that supervisor's environment,
  so the wrong role comes back. To clear it: stop the daemon, end the supervisor process too, start the daemon
  with `env -u AGENTIC_FORGE_ROLE codex app-server daemon start`, then start a fresh thread for each affected
  window. The durable guard is the card's own `applies_to`: no card is injected in every directory outside those
  it lists ([Configuration](configuration.md#where-a-card-is-injected); ADR 0118, amendment of 2026-12-24). Seats
  that start in one directory, or in subdirectories of one listed directory, still all get the card; for them the
  remedy is keeping the variable off the shared server (the procedure above), giving each seat its own working
  directory, or running one server per seat.
- **Skill commands that call `bin/af.py` may not resolve** (per source). Codex sets `${CLAUDE_PLUGIN_ROOT}` only for
  hook commands (`hooks/src/engine/discovery.rs:315-320, 747-749`). The model's own shell commands run where it is
  unset, so a skill line such as `python3 -E "${CLAUDE_PLUGIN_ROOT}/bin/af.py" stack-detect` points at `/bin/af.py`.
- **Hook approvals go stale after each plugin update** (predicted). The approval covers a fingerprint of the whole
  plugin bundle, every file except `__pycache__`, `.pyc`, `.venv` and `.egg-info`
  (`hooks/src/engine/plugin_fingerprint.rs:13-73`), and every release changes at least `plugin.json`'s version. An
  approved hook whose bundle changed is still registered, then fails its content check before launch with a trust
  error (`hooks/src/engine/discovery.rs:293-311, 881-899, 954-961`; `hooks/src/engine/command_runner.rs:230-248`), so
  our guardrails stop deciding until you re-approve them in `/hooks`. JSONL `codex exec` output does not show hook
  lifecycle events, so a headless run would not reveal it.
- **The Codex sandbox may block our CLIs** (per source and docs). `codex exec` runs read-only by default (Codex
  non-interactive docs), and the probe session ran read-only with restricted network. Skill steps that write the
  plugin's state under `~/.agentic-forge/state/`, run `gh`, or start a nested `codex exec` (the external reviewer)
  may fail there. Which operations fail in which mode was not checked.

## If you run it anyway

- Re-approve the hooks in `/hooks` after every plugin update, and check that `/hooks` lists none as modified.
- Treat the read-only roles and `role_scope` as instructions, not enforcement.
- Do not use `--dangerously-bypass-hook-trust` to skip the approvals: it also runs any other untrusted hook.
- No Codex-only fix is promised. A Codex pilot would start only on a named use case and would need its own
  ADR amending ADR 0001.
