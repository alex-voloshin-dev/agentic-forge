# agentic-forge

A skill-centric, eval-driven Claude Code plugin for the full software lifecycle.

This file is the project constitution. Every contributor (human or agent) MUST follow it.

## What this is

- A **Claude Code plugin only** (ADR 0001). No multi-vendor packaging. We use Claude Code native
  primitives directly: skills, subagents, hooks, plan mode, git worktrees, review loops,
  Ralph loops, and headless runs.
- **Standard-compliant** (ADR 0002): every skill conforms to the [Agent Skills](https://agentskills.io)
  open standard and passes `python dev/validate.py` (a `skills-ref`-style check; the external
  `skills-ref` CLI is not required). Claude Code extensions live only in
  documented optional frontmatter fields.
- **Supports Claude Code from about the last month** (ADR 0119, owner-directed): plugin.json declares
  the floor as `engines["claude-code"]`, moved up at each release; no code is kept for older versions.

## Core principles (non-negotiable)

1. **Skill-centric** (ADR 0004)**.** Skills are the primary unit and express *workflows*. Users do not
   call agents or commands by hand — skills auto-load by `name` + `description`. Agents are
   executors that skills delegate to via the `Agent` tool (declared in `allowed-tools`,
   referencing the subagent role by name); hooks are guardrails.

2. **Router discipline.** The skill listing has a hard context budget (~1% of the model
   window), and it is ONE budget shared by every plugin and skill source the user has loaded; over
   it, Claude Code keeps the names and drops the descriptions of the least-used skills (ADR 0105).
   So we keep a SMALL set of
   always-on entry/router skills with sharp descriptions, and push depth into `references/`
   (loaded on demand, so it never sits in the listing). Note: `user-invocable: false` does
   *not* save listing budget — it only hides a skill from the user's `/` menu while keeping
   it model-invocable with its description still in the listing; `disable-model-invocation:
   true` is what drops a skill from the listing (manual `/name` only).
   The shipped on-listing set today is 5,970 chars, ~1,490 tokens (16 skills, ADR 0105 and its 2026-11-28 amendment). Every
   char of it is taken from the same budget as the user's other plugins, so **adding an on-listing
   skill (or growing a description) requires a budget review** —
   enforced by Tier-0 since ADR 0095, as a *ratchet*: `validation.LISTING_BUDGET_CHARS` is today's
   size, `dev/validate.py` prints the figure on every run and fails on growth, and raising that
   constant **is** the budget review. To make room: tighten
   the longest descriptions or move a router off-listing. A weekly CI cron re-runs **Tier-1** so a
   routing regression surfaces — **but only while `CLAUDE_CODE_OAUTH_TOKEN` is set in the repo
   secrets**: without it the model-backed step is skipped and the run goes green having measured
   nothing. It did exactly that for months (ADR 0082), so the weekly job now fails when the token
   is missing, and every job says on its summary which tiers it measured. Tier-2/Tier-3 are **not**
   weekly — ~450 agent sessions do not fit a 6-hour job; run them on demand (`workflow_dispatch`,
   or the `eval` label on a PR) before a release or after touching a role (ADR 0083).

3. **Eval-driven, contract-first** (ADR 0008)**.** No component is built before its contract and its
   eval set exist. Order is always: (a) contract (purpose, triggers, inputs/outputs),
   (b) `evals/evals.json` with numeric thresholds, (c) implementation, (d) pass the gate.
   Numeric thresholds are the definition of done.

4. **The eval pyramid** (ADR 0003)**.**
   - Tier 0 (static, always blocks): `dev/validate.py` (skills-ref-style validation of the plugin
     and of the maintainer skills in `.claude/skills/`, ADR 0105), frontmatter
     lint, body <= 500 lines, references resolve, doc-sync (the meta-core lib table + the ADR index
     match the tree), the always-on listing budget (ADR 0095), the Claude Code floor in plugin.json
     (ADR 0119), `pytest` green, `ruff` + `mypy`
     clean, script coverage >= 80%. (`validate.py`
     covers the structural + doc-sync checks; `pytest`/`ruff`/`mypy`/`--cov-fail-under=80` are
     enforced via the CI Tier-0 job in `ci.yml`, not by `validate.py` itself.)
   - Tier 1 (trigger): should-trigger recall >= 0.9, should-not-trigger specificity >= 0.9.
   - Tier 1b (activation, on demand): a live session with the plugin loaded invokes the skill
     unprompted; the rate pooled over the run >= 0.80 (ADR 0088/0093).
   - Tier 2 (quality, LLM-judge, N >= 5 runs): (mean - sigma) pass-rate >= 0.8. Tier-2 is
     declared by self-contained skills and all seven roles; the SDLC-spine skills carry only
     Tier-1 and inherit quality from their delegated roles' Tier-2 plus the Tier-3 spine
     scenario (ADR 0017; see eval-runbook.md). The opt-in
     `--baseline` skill run also gates the with/without A/B pass-rate lift (`min_lift`), the
     (`max_overhead_seconds`), and the token overhead (`max_overhead_tokens`). Version-over-version
     A/B (a cross-version regression vs a stored benchmark history, gated by `max_regression`) is
     opt-in via `--record` + `--benchmark-history` — see ADR 0047 / eval-runbook.md.
   - Tier 3 (E2E): workflow scenarios pass with all checkpoints green.
   Thresholds are starting points; recalibrate per component and record the rationale.

5. **Python-only scripts, all tested** (ADR 0007)**.** No shell scripts. Skill-specific executables live
   in `skills/<name>/scripts/` (referenced via `${CLAUDE_SKILL_DIR}`); shared code lives in
   `plugin/lib/agentic_forge/` and is imported by scripts and hooks. Everything under
   `pytest`.

6. **Knowledge base.** The plugin deploys and maintains an Obsidian-format markdown vault
   in the target repo (`[[wikilinks]]` + maps-of-content), and reads it to enrich context.

## Layers

- L0 Meta-core: `skill-factory` (a maintainer skill in `.claude/skills/`, not shipped — ADR 0105) +
  eval-harness + `lib/` + Tier-0 validator. Builds everything else.
- L1 Engine: subagent roles + native patterns (router, fan-out/fan-in, multi-aspect/adversarial
  review, review loop, Ralph loop, worktree(-parallel), knowledge-recall, handoff).
- L2 Workflow skills: a phase-workflow per SDLC phase (fan out → synthesize a handoff artifact), depth via references.
- L3 Knowledge base: Obsidian vault, recall skill, session-start injection.
- L4 Guardrails & observability: hooks (security, test-gate, merge-preflight, logging, budgets, pr-created, pre-router, role-scope); scheduling + audit
  digest; an opt-in self-diagnostics channel (`diagnostics.py`, ADR 0039) for errors/anomalies.
- Plugin extensions (cross-cutting, opt-in; not a new layer — see `docs/architecture/extensions.md`):
  plugin config (`settings.py`, ADR 0041/0049), model tiering + runtime routing (`models.py`, ADR
  0043/0046), the external-reviewer seam (ADR 0042), and the PR watcher (ADR 0044/0045).

## Repository layout

```
.claude/skills/<name>/{SKILL.md, references/, assets/, evals/evals.json}  # maintainer skills (skill-factory) — NOT shipped (ADR 0105)
plugin/
  .claude-plugin/plugin.json
  skills/<name>/{SKILL.md, references/, assets/, scripts/, evals/evals.json}
  agents/<name>.md          # + agents/evals/<name>.evals.json (agent contracts)
  patterns/                 # engine pattern references (handoff, multi-aspect/adversarial review, review-loop, fan-out/fan-in, worktree(-parallel), knowledge-recall, ralph)
  hooks/{hooks.json, scripts/*.py}        # L3 session-start + L4 guardrail hooks (security, test-gate, merge-preflight, logging, budgets, pr-created, pre-router, role-scope)
  lib/agentic_forge/        # shared, importable, tested
  eval/{README.md, fixtures/}             # harness docs + agent eval fixtures
  schemas/                  # JSON Schema for evals.json + contract
tests/                      # pytest for lib + hooks + harness
dev/{validate.py, run_agent_evals.py, run_skill_evals.py, run_tier1_evals.py, run_activation_evals.py, run_spine_e2e.py, hook_smoke.py, audit_digest.py, diagnostics_digest.py, ralph.py, sync_models.py}  # maintainer + eval CLIs — NOT shipped
plugin/bin/{af.py, run_scheduled.py, pr_watch.py, external_review.py, state_migrate.py}  # runtime CLIs that DO ship (ADR 0072)
docs/                       # product vision, architecture, ADRs, roadmap
CHANGELOG.md                # what changed, by milestone
```

## Documentation discipline

Document as you build, not after. Any change that adds, changes, or removes functionality
MUST, in the same unit of work:

1. Add a `CHANGELOG.md` entry (Added / Changed / Fixed / Removed).
2. Update the affected docs under `docs/` (vision, architecture, meta-core, roadmap).
3. Record any significant decision as an ADR in `docs/architecture/decisions/`.
4. Explain how the functionality works — not just that it exists.

Docs live in `docs/` and are the source of truth for intent and design; `CLAUDE.md` is the
rulebook. Plan and design a stage in `docs/` (goal, analysis, alternatives, exit criteria)
before implementing it.

## Editing rules

- All persisted content (skills, code, comments, docs) in English.
- `SKILL.md` body <= 500 lines; move detail to `references/` (one level deep).
- Use relative runtime paths and `${CLAUDE_SKILL_DIR}` / `${CLAUDE_PLUGIN_ROOT}`; never absolute user paths.
- Every model-invocable skill MUST ship `evals/evals.json` with thresholds, or Tier 0 fails.
- **Hook-reachable code runs on Python 3.9.** Hooks run under the user's bare `python3` — a stock
  macOS gives CPython 3.9.6 — and a hook that fails to start fails *open*, silently. So
  `plugin/hooks/scripts/*` and every lib module they import (transitively) keep `from __future__
  import annotations` and avoid 3.10+ constructs (`match`, `zip(strict=)`, `datetime.UTC`, dataclass
  `slots=`/`kw_only=`, runtime `X | Y` unions). CI proves it: `dev/hook_smoke.py` under 3.9
  (ADR 0094). The dev tooling itself is 3.11+.
- Run `python dev/validate.py` and `pytest` before every commit.
- **Inventory before you change a shared thing.** Before editing a shared constant, path, helper
  signature, or any contract with more than one caller: `grep` every reference across `plugin/`,
  `dev/`, `tests/` and `docs/`, list the sites, and change them in **one pass**. The gate exists to
  *confirm* the change, not to *discover* the callers — letting failing tests find them one at a
  time costs rounds and leaves the docs behind (ADR 0067's "who actually calls this?", applied to
  our own edits).
- **Edit by reading, not by blind replace.** Use the editing tool (which requires a prior read and a
  unique anchor). A scripted bulk edit must assert the anchor is *unique* (`count(a) == 1`), not
  merely present, and must re-run the format check — a replace that lands on the wrong heading or
  silently over-matches has corrupted this repo's CHANGELOG more than once.
