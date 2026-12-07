# 0019 — L4 guardrails: deterministic hooks (security, test-gate, logging, budgets)

Status: Accepted

> **Amended 2026-12-06** (below): the subagent tool is now `Agent`; the hook matches the names listed there.
>
> *Amended 2026-12-07 by [ADR 0119](0119-supported-claude-code-versions.md): `Task` is dropped. The plugin supports
> only a Claude Code from about the last month, so the hook counts `Agent` and the Codex names, and its matcher is
> `^(Agent|[A-Za-z0-9_-]*spawn_agent)$`. The skill and pattern prose now says the `Agent` tool.*

## Context

L0–L3 are built; L4 (guardrails / observability) is the last layer. CLAUDE.md scopes it as
"hooks (security, test-gate, logging, budgets)"; roadmap Stage 7 frames it more broadly as
"Guardrails, observability, **scheduling**." The session-start hook (ADR 0018) established the
`plugin/hooks/` pattern — `hooks.json` + thin Python scripts that reuse a tested `lib/` module.
L4 generalises that pattern to runtime guardrails on tool use.

## Decision

- **Scope = the four guardrail hooks** in CLAUDE.md (security, test-gate, logging, budgets).
  **Scheduling is out of L4** — it is headless cadence, not a guardrail; deferred to a later
  Stage-7 increment. (This reconciles the scope drift: CLAUDE.md + `overview.md` already list the
  four hooks; the roadmap's "scheduling" is the broader superset, recorded as a follow-on.)
- **Deterministic core in `lib/agentic_forge/guardrails.py`** (tested, aim 100%); the hook
  scripts under `plugin/hooks/scripts/` only parse the hook JSON (stdin) and call the lib — the
  same split as `vault.py` ↔ `session_start.py`. New `hooks.json` entries register them.
- **security** — a `PreToolUse` hook: **block (exit 2)** unambiguously-dangerous `Bash`
  commands (`rm -rf` of `/` or `$HOME`, fork bombs, `curl|sh`, `mkfs`/`dd` to a device,
  `chmod -R 777 /`, force-push to a protected branch). A conservative **deny-list** — false
  positives cause friction, so it blocks only clear hazards and otherwise allows. (Path/worktree
  isolation stays the worktree pattern's job; the hook does **not** block out-of-cwd writes,
  which would fight legitimate worktrees.)
- **test-gate** — a `PreToolUse` hook on `git commit` / `git push`: run a **fast** gate and block
  on failure — `dev/validate.py` if the repo has it, else the detected stack's lint/typecheck
  (`stacks.primary(cwd).toolchain`, reusing by-stack). Skippable via an env flag for emergencies.
- **logging** — a `PostToolUse` hook: append a redacted JSONL audit line (tool, brief, secrets
  redacted) under `${CLAUDE_PROJECT_DIR}/.agentic-forge/`. **Never blocks** (pure observability).
- **budgets** — a `PreToolUse` hook on the `Task` (subagent) tool (now `Agent`; see the amendment): count spawns per session
  (state in a session-scoped file keyed by `session_id`), **warn** over a soft cap and **block**
  over a hard cap. Configurable.
- **Fail-open by default.** A guardrail bug must never break a session: every hook catches its
  own errors and exits 0 (allow) — *except* the security and test-gate blocks, where exit 2 is
  the intended behaviour. Each hook is unit-tested on **both** allow and block paths.

## Alternatives considered

- **Guardrails as rules (CLAUDE.md text), not hooks:** rejected for the enforceable ones —
  instructions are advisory; only a hook deterministically blocks. (Soft guidance stays as
  skill/role text; the hard guarantees are hooks.)
- **Run the full test suite in the test-gate hook:** rejected — too slow for a PreToolUse hook;
  use the fast Tier-0 / lint gate, scoped to commit/push only.
- **LLM-judged security:** rejected — blocking must be deterministic and fast; a tested,
  conservative deny-list classifier instead.
- **Block out-of-project writes in the security hook:** rejected — it would block legitimate git
  worktrees (which can live outside cwd); isolation is the worktree pattern's responsibility.
- **Include scheduling in L4:** rejected — not a guardrail; keeps L4 = the four hooks per
  CLAUDE.md, scheduling deferred.

## Consequences

- New `guardrails.py` + four hook scripts + `hooks.json` PreToolUse/PostToolUse entries; the
  plugin gains runtime enforcement on top of L3's session-start injection.
- test-gate + budgets reuse `stacks` and session state; logging writes under the project dir.
- Friction risk (the roadmap's stated risk) is mitigated: conservative classifiers, fail-open on
  hook errors, allow+block tests, a skippable test-gate.
- Completes L4; scheduling / observability dashboards remain a documented Stage-7 follow-on.

## Exit criteria

- `guardrails.py` unit-tested on allow + block, coverage ≥ 80% (aim 100%); each hook script
  tested (block → exit 2, allow → exit 0, internal error → fail open exit 0).
- `hooks.json` valid; Tier-0 + full gate green; independent adversarial review clean.
- Docs: this ADR, `docs/architecture/guardrails.md`, and overview / roadmap / CLAUDE / meta-core
  updated; CHANGELOG entries per step.

## Amendment 2026-12-06: the subagent tool is `Agent`

**The gap.** "In version 2.1.63, the Task tool was renamed to Agent. Existing Task(...) references in settings and
agent definitions still work as aliases" ([Claude Code docs](https://code.claude.com/docs/en/sub-agents)). The docs
do not name the hook payload's `tool_name`; one maintainer's local audit log has 158 `Agent` calls and no `Task`
call since 2026-11-02. The budget hook was registered on the matcher `Task` and, whatever that matcher let through,
counted only a `tool_name` of `Task`. So on current Claude Code neither cap ever fired.

- **The names, in one place.** `guardrails.is_subagent_tool` decides what is a spawn: a `tool_name` of exactly
  `Agent` (Claude Code 2.1.63 and later) or `Task` (earlier), or `spawn_agent` with an optional `[A-Za-z0-9_-]`
  prefix (Codex CLI), and never a name starting `mcp__`: both hosts name MCP tools `mcp__<server>__<tool>` ([hooks
  docs](https://code.claude.com/docs/en/hooks#match-mcp-tools)), so `mcp__jobs__spawn_agent` is a server's tool,
  not a spawn. Codex was observed installing this plugin on one machine (codex-cli 0.173.0, `codex plugin list`,
  2026-12-06). Per openai/codex source at rust-v0.173.0, a `spawn_agent` call in the default or `multi_agent_v1`
  namespace reaches a hook as `spawn_agent` with the matcher alias `Agent` (core/src/tools/registry.rs:1273-1281,
  core/src/tools/hook_names.rs:41-52); in any other namespace the hook name is namespace + name, unseparated and
  with no alias (core/src/tools/mod.rs:53-67); the namespace is configurable, `collaboration` by default for
  multi-agent v2 (tools/src/indirect_namespace_prefixes.rs:65-81), and may contain `-`
  (core/src/config/mod.rs:3445-3500). So the rule is any `<namespace>spawn_agent`, not a list of known namespaces.
  Not exercised against a live Codex here. `budget.py` counts only what the helper accepts and ignores every other
  tool, `TaskCreate` and `TaskOutput` included, without touching the counter.
- **The matcher is `^(Task|Agent|[A-Za-z0-9_-]*spawn_agent)$`.** A list of plain names cannot cover a configurable
  namespace, so it is a regex: anchored, with no look-around, valid and read alike in JavaScript and Rust. Both
  hosts evaluate a matcher that is not plain names as a regex (Claude Code's hooks docs: a matcher is exact names
  or a regex; Codex per hooks/src/engine/matcher.rs:12-22). It can let an MCP tool such as `mcp__jobs__spawn_agent`
  through, since excluding it would need look-around; `budget.py`'s own check is what decides, so the count stays
  exact whatever a host's matcher lets through. A test holds the matcher to every counted name and none of the
  ignored non-MCP ones, and forbids look-around. Confirmed live on Claude Code on 2026-12-06: with
  `AGENTIC_FORGE_SUBAGENT_HARD=0` a spawn named `Agent` was blocked with "subagent budget exceeded (1 > hard cap
  0)", where the previous release let it through.
- **Left alone.** Skill and pattern prose that says a skill delegates "via the `Task` tool" names the tool
  generically, and Claude Code's documentation keeps `Task` as an alias. Whether `Task` in a skill's `allowed-tools`
  still grants `Agent` is not checked here; it is a separate question from the budget.
