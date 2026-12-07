# Architecture overview

agentic-forge is a non-application asset repository: it produces a Claude Code plugin, not
a deployable service. Its architecture is organized as five concentric layers, built from
the inside out. The inner layers are machinery; the outer layers are the workflows users
actually experience.

## The five layers

```
┌──────────────────────────────────────────────────────────────┐
│ L4  Guardrails & observability  (hooks: security, gate, logs)  │
│  ┌──────────────────────────────────────────────────────────┐ │
│  │ L3  Knowledge base  (Obsidian vault, recall, injection)    │ │
│  │  ┌──────────────────────────────────────────────────────┐ │ │
│  │  │ L2  Workflow skills  (one router per domain + depth)   │ │ │
│  │  │  ┌──────────────────────────────────────────────────┐ │ │ │
│  │  │  │ L1  Engine  (subagent roles + native patterns)     │ │ │ │
│  │  │  │  ┌──────────────────────────────────────────────┐ │ │ │ │
│  │  │  │  │ L0  Meta-core  (skill-factory, eval-harness,  │ │ │ │ │
│  │  │  │  │     lib, Tier-0 validator) — builds the rest   │ │ │ │ │
│  │  │  │  └──────────────────────────────────────────────┘ │ │ │ │
│  │  │  └──────────────────────────────────────────────────┘ │ │ │
│  │  └──────────────────────────────────────────────────────┘ │ │
│  └──────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────┘
```

| Layer | Responsibility | Status |
| --- | --- | --- |
| L0 Meta-core | `skill-factory`, eval-harness, `lib/`, Tier-0 validator. Builds everything else. | **Built** — `skill-factory` is a maintainer skill in this repo's `.claude/skills/`, gated by every tier but not shipped (ADR 0105). |
| L1 Engine | Subagent roles + native patterns (router, fan-out/fan-in, review loop, Ralph loop, worktree, file handoff). | **Built** — seven roles + handoff schemas + fan-out-fan-in / multi-aspect-review / adversarial-review / review-loop / ralph / worktree / worktree-parallel / knowledge-recall / fleet-coordination / cheap-delegation patterns; **Ralph loop built** (bounded autonomous loop — ADR 0048; `lib/ralph.py` + `dev/ralph.py`). |
| L2 Workflow skills | A phase-workflow per SDLC phase; each fans out subagents and synthesizes a handoff artifact; depth in references. | **Built** — six-phase spine (research → product → architecture → plan → develop → code-review), proven end-to-end (Tier-3); stack-parametric via `stacks.py` detection + ten `*-patterns` packs; **+ Stage-4 quality/ops domains** (qa-test-strategy, security-review, deploy-watch, incident-response, release) on the `ops`/`release` cores, Tier-1/Tier-2 gated (ADR 0021); **+ Stage-5 marketing domain** (one evidence-first `marketing` router, ADR 0022); **+ Stage-6 design & onboarding** (`ux-design` specs, `repo-onboarding` → seeds the Stage-3 vault, ADR 0023). |
| L3 Knowledge base | Obsidian-format vault the plugin deploys, maintains, and reads for context. | **Built** — vault lib + `knowledge` recall/capture skill + session-start hook (ADR 0018). |
| L4 Guardrails & ops | Hooks for security, the test/eval gate, logging, subagent budgets; plus scheduling & observability. | **Built** — four PreToolUse/PostToolUse guardrail hooks (ADR 0019) **+ scheduling & observability** (ADR 0024): declarative scheduled-job registry + audit-log digest + `run_scheduled`/`audit_digest` CLIs + cron CI; **+ an opt-in self-diagnostics channel** (ADR 0039): errors/denials/anomalies → `diagnostics.jsonl` + `diagnostics_digest`. |
| Plugin extensions | Cross-cutting, opt-in seams that plug into the layers above (not a new layer). | **Built** — see [extensions.md](extensions.md): plugin config (ADR 0041/0049), model tiering + runtime routing (ADR 0043/0046), the external-reviewer seam (ADR 0042), and the PR watcher (ADR 0044/0045). |

## Component taxonomy

Claude Code merged custom commands into skills, so the unit set is deliberately small:

- **Skill** — the primary unit; expresses a workflow or reusable knowledge. Auto-loads by
  description. Lives in `plugin/skills/<name>/`.
- **Subagent** — an isolated execution role (own tools/model). Skills delegate to it; users
  don't call it. Lives in `plugin/agents/<name>.md`.
- **Hook** — deterministic event enforcement (Python). Guardrails, not logic.
- **Script** — deterministic, unit-tested Python. Shared code in `plugin/lib/`,
  skill-specific in `skills/<name>/scripts/`.
- **Pattern reference** — an on-demand Markdown guide to an engine pattern (fan-out/fan-in,
  multi-aspect-review, adversarial-review, review loop, worktree, worktree-parallel, handoff,
  knowledge-recall, fleet-coordination, cheap-delegation) that workflow skills link to. Lives in `plugin/patterns/`.
- **Knowledge note** — Obsidian markdown in the target repo's vault.
- **Eval contract** — `evals/evals.json` per component; the readiness source of truth.

Skill-centric means skills are the spine; everything else is something a skill uses.

## Native patterns we rely on

These are Claude Code capabilities we use directly rather than reimplement:

- **Progressive disclosure** — name+description in the listing; body on activation;
  references on demand. The basis of router discipline.
- **Router** — a small set of always-on entry skills with sharp descriptions; depth pushed
  into `references/` (loaded on demand, so it never sits in the listing). Required because the
  skill listing has a context budget (~1% of the model window) and overflow drops
  descriptions. (`user-invocable: false` only hides a skill from the user's `/` menu — its
  description still counts against the budget; `disable-model-invocation: true` removes a
  skill from the listing.)
- **Forked skills / subagents** — the `Agent` tool spawns subagents (the convention this plugin
  uses for delegation + fan-out/fan-in); `context: fork` + `agent` is an alternative Claude Code
  mechanism (binds a skill to one subagent type) that the plugin does not use.
- **Fan-out / fan-in** — partition work into independent units, run one subagent each in
  parallel, then synthesize one result (the backbone of Stage 2 phase-workflows;
  `patterns/fan-out-fan-in.md`, specialised by `patterns/multi-aspect-review.md`).
- **Review loop** — writer → reviewer → revise, always with an iteration budget and a
  "converged-enough" criterion.
- **Adversarial fan-out review** — decompose a review into lenses, fan out independent
  reviewers, verify each finding against the source, then synthesize one report (the
  `deep-review` skill / `patterns/adversarial-review.md`).
- **Ralph loop** — a bounded, self-restarting agent loop for long autonomous
  tasks (the agent re-runs itself until a stop condition is met). **Built** (ADR 0048):
  `lib/ralph.py` core + `dev/ralph.py` driver + `patterns/ralph.md`.
- **Git worktree isolation** — parallel work on isolated checkouts.
- **File-based handoff** — phase A writes a contract artifact (PRD, ADR, plan) that phase B
  reads. Auditable and decoupled; the backbone of the SDLC spine.
- **Scheduling** — not native to Claude Code; delegated to CI / headless `claude -p` runs.
  **Built** as a declarative job registry + `run_scheduled` CLI + cron CI (ADR 0024) — no daemon.

## The eval pyramid (cross-cutting)

Quality is enforced the same way at every layer:

- **Tier 0 — static** (always blocks, no LLM): standard validation, frontmatter lint, body
  length, reference resolution, the always-on listing budget (a ratchet — ADR 0095), `pytest`,
  `ruff`, `mypy`, script coverage ≥ 80%.
- **Tier 1 — trigger**: should-trigger recall ≥ 0.9, should-not-trigger specificity ≥ 0.9.
- **Tier 1b — activation** (on demand): a live session with the plugin loaded invokes the skill
  unprompted; the rate pooled over the run ≥ 0.80 (ADR 0088/0093).
- **Tier 2 — quality** (LLM judge, N ≥ 5): pass-rate lower bound (mean − σ) ≥ 0.8. The opt-in
  `--baseline` skill run also gates the with/without A/B pass-rate lift, the wall-clock time
  overhead, and the token overhead; version-over-version A/B (regression vs a stored benchmark
  history) is also wired, opt-in via `--record` + `--benchmark-history` (ADR 0047) — see
  CLAUDE.md §4 / meta-core.md / [ADR 0036](decisions/0036-tier2-ab-overhead-wiring.md) +
  [0038](decisions/0038-token-overhead-wiring.md) + [0047](decisions/0047-version-over-version-ab.md).
  For subagent **roles**,
  only the lower-bound pass-rate applies — there is no with/without baseline, trigger surface,
  or overhead delta to compare (see [ADR 0011](decisions/0011-agent-eval-runner.md)).
- **Tier 3 — E2E**: workflow scenarios with checkpoints (added with L2).

See [meta-core.md](meta-core.md) for how the harness implements this, and
[../../plugin/eval/README.md](../../plugin/eval/README.md) for the engine split.

## Key constraints

- Claude Code only; no application code; no deployable artifact.
- All persisted content in English; `SKILL.md` bodies ≤ 500 lines.
- Relative runtime paths and `${CLAUDE_SKILL_DIR}` / `${CLAUDE_PLUGIN_ROOT}` only.
- One source of truth per component: behavior in `SKILL.md`, readiness in `evals/evals.json`.
