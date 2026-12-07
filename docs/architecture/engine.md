# Stage 1 — Engine foundations

Status: Implemented. This document is the worked-through design for Stage 1; the engine
roles, the handoff helper, and the pattern references described below are now built and
Tier-0 green. Implementation choices made on top of this design are recorded in
[ADR 0010](decisions/0010-handoff-schemas-and-pattern-references.md).

## Decisions

- **Dedicated roles:** `reviewer`, `grader`, `software-engineer`, `architect`. Research uses the
  built-in `Explore` agent; planning uses the built-in `Plan` agent; generic delegation
  uses `general-purpose`. Stage 2 (the SDLC spine) extends this roster with two specialists —
  `security-engineer` and `qa-engineer` — that the phase-workflows fan out to; see
  [spine.md](spine.md).
- **Handoff format:** Markdown + YAML frontmatter, committed to the target repo so it is
  human-readable, Obsidian-linkable, and machine-parseable on the key fields.
- **Review loop:** bounded — at most `N` iterations (default `N = 3`), stop early when the
  reviewer returns `approve`.
- **Agent eval:** a dedicated runner (`agent_eval.py`) over our gate (`component.type:
  agent`) — skill-creator is skill-shaped, so it is not reused for agents. See
  [ADR 0011](decisions/0011-agent-eval-runner.md).

These are recorded in [ADR 0009](decisions/0009-engine-roles-and-handoff.md).

## Subagent roles

Each role is a single Markdown file under `plugin/agents/<name>.md`. Skills delegate to
them via the `Agent` tool (named in `allowed-tools`); users never call them.

| Role | Purpose | Tools (narrowed) | Returns |
| --- | --- | --- | --- |
| `reviewer` | Critique a diff or a design artifact in isolation; given a spec (plan, PRD, ux-spec) and a scope (the tasks completed so far, or the whole spec), also check the diff against it (ADR 0117) | `Read, Grep, Glob, Bash(git diff:*)` | Verdict `approve`/`changes` + findings (severity, location, suggested fix); a spec finding quotes its spec line |
| `grader` | Grade eval assertions impartially against outputs | `Read, Grep, Glob` | `grading.json` (`text`/`passed`/`evidence` + summary); never edits the work |
| `software-engineer` | Write code in an isolated worktree | `Read, Write, Edit, Bash, Grep, Glob` | Summary of changes, files touched, tests added |
| `architect` | Produce technical design from requirements | `Read, Grep, Glob, Write` (docs only) | ADR(s) + component design artifact |
| `reader` | Read bulk material for the facts a brief asks (cheap delegation) | `Read, Grep, Glob` | The brief's form within its line cap, facts anchored `path:line`, `not found` where the material is silent |

Why these and not more: `reviewer` and `grader` are needed almost everywhere (review loop,
self-review, Tier-2 grading) and benefit from a clean context. `software-engineer` needs a full
write toolset and worktree isolation. `architect` benefits from a design-focused prompt.
Researcher/planner are well covered by `Explore`/`Plan`, so we do not duplicate them.
`grader` is the one role no workflow skill delegates to — it is invoked mainly by the eval harness
(`run_agent_evals` / `run_skill_evals`) for Tier-2 grading. Its definition sets `omitClaudeMd: true`
(ADR 0113): a session that does delegate to it (the review loop's optional quality-threshold
convergence, or a user's own grading) starts it without the user, project and local CLAUDE.md files,
because everything it judges comes in the delegation prompt; managed policy files still load. The
harness passes the role body as the system prompt and, on the `claude` runner, honours the field for the
role under test and for the judge by setting `CLAUDE_CODE_DISABLE_CLAUDE_MDS` per session (ADR 0113,
amended; [eval-runbook.md](../eval-runbook.md)). Stage 2 adds two
more specialists the phase-workflows fan out to — `security-engineer` (security lens; `Read, Grep,
Glob, Bash(git diff:*)`; `omitClaudeMd: true` since a valid A/B showed no loss, ADR 0113 amended) and `qa-engineer` (tests; `Read, Write, Edit, Bash, Grep, Glob`); see
[spine.md](spine.md) — for a six-role roster. [ADR 0116](decisions/0116-the-reader-role-the-clerk-deferred.md) adds the
low-cost `reader`, the role the [cheap-delegation pattern](../../plugin/patterns/cheap-delegation.md) delegates bulk
reading to, for seven: it reads a long log, a large diff, many review threads or files, and returns only what the
brief asks, in its form and line cap, every fact anchored, a secret reported by kind and anchor with its value
withheld. It gives no verdict and acts outward in no way. It sets `omitClaudeMd: true`, like the grader, because the
brief is its whole input, and ships `model: inherit` until its Tier-2 set has run at both tiers (ADR 0114); its eval
cases run in a workspace of their own (`"workspace": "dir"`, see the [eval runbook](../eval-runbook.md)). The
pattern's clerk has no role yet: it ships only when `role_scope` holds it (ADR 0116 lists what that takes), and until
then a clerk is a general-purpose agent.

**What holds the narrowed roles** ([ADR 0106](decisions/0106-the-read-only-roles-are-held-by-a-hook.md)).
A `Bash(git diff:*)` specifier in a plugin agent's `tools:` restricts nothing: the agent gets Bash.
The `role_scope` hook ([guardrails.md](guardrails.md#role-scope)) enforces the five read-only roles
in every permission mode: `reviewer` and `security-engineer` get Read, Grep, Glob and one read-only
git command per Bash call, which the hook rewrites into a hardened form before it runs; `grader`
and `reader` get Read, Grep, Glob; `architect` gets those plus Write for Markdown design documents under
`docs/` of the session's own working tree. Every other tool, MCP tools included, is refused for them, and an error inside the
hook refuses too. The `tools:` lines stay as documentation and
match the hook's allowlists (a test pins them together). Tests and linters are the orchestrating
skill's to run, not a lens's.

## Handoff artifact model

Phases communicate by writing artifacts the next phase reads — auditable and decoupled.

- **Location:** the feature's folder in the target repo (committed; links into the knowledge base
  in Stage 3): the one the repository already keeps (a directory named `<feature-slug>` holding a
  feature document), detected by `af.py artifact-home`, else `docs/sdlc/<feature-slug>/`. ADRs
  continue the repository's own decision series when it has one. Detected, not configured: a
  repository's config may only switch things off (ADR 0102/0103).
- **Shape:** Markdown body (for humans and Claude) with a YAML frontmatter header carrying
  the fields the next phase parses. The header opens the file, or follows exactly one `# Title`
  line when the repository requires its documents to open with a title (ADR 0112): `handoff.py`
  parses with `frontmatter.parse(text, allow_title=True)` and keeps the title as the body's first
  line, and `artifact_home.artifact_format` reads the same form. Skill and agent frontmatter stays
  strictly header-first.

The artifact types, their producers, and key header fields are specified canonically in
[patterns/handoff.md](../../plugin/patterns/handoff.md) (and enforced by the per-type schemas
in `handoff.py`). This document does not restate that table, to avoid drift.

The shared helper `plugin/lib/agentic_forge/handoff.py` loads and validates these headers
against small per-type JSON Schemas, reusing `frontmatter.py`. It exposes `load_artifact` /
`parse_artifact` (raise `HandoffError`), `validate_header` (returns a list of problems), and
`schema_for`, plus the `status`, `verdict`, and `severity` vocabularies. See
[ADR 0010](decisions/0010-handoff-schemas-and-pattern-references.md) for the schema rules.

**Readiness has a field of its own (ADR 0109).** A consuming phase builds only on an artifact whose review
loop reached `proceed`; `handoff_readiness(header)` decides that and returns `(ready, field)`. When
the header carries `review_decision` (closed vocabulary `proceed | revise | escalate`) that field
alone decides: ready iff it is exactly `proceed`, whatever `status` says. A loop-gated phase writes
`revise` when it first writes the artifact and replaces it with the decision `af.py
review-decision` printed when its loop exits, so nothing the plugin writes is ready before its loop
proceeds. Without the field the legacy rule applies — ready iff `status` is `approved` or `final` —
so hand-written artifacts, and those written before the field existed, still hand off. `status` is therefore free for the repository's own lifecycle (`in-progress`, `draft`,
`complete`, …): before the split, a repo whose plans said `status: in-progress` while being built
had them refused by `develop`, or saw a session rewrite its lifecycle field to `approved`. `af.py
handoff-load` reports both, as `ready` and `ready_from`, so a caller can see which field decided.
The canonical table is in [patterns/handoff.md](../../plugin/patterns/handoff.md).

## Patterns delivered

Each pattern is documented as an on-demand reference under `plugin/patterns/`, so Stage 2
skills link to it rather than restating it:

- **File-based handoff** ([patterns/handoff.md](../../plugin/patterns/handoff.md)) — the
  artifacts above; each phase reads predecessor frontmatter for structured fields and the
  body for detail.
- **Bounded review loop** ([patterns/review-loop.md](../../plugin/patterns/review-loop.md)) —
  writer (skill or role) → `reviewer` → revise, capped at `N = 3`, exiting on `approve`. The
  orchestrating workflow skill owns the loop and the budget. Each round's next step comes from
  `af.py review-decision`, whose `--verdict` accepts only `approve` or `changes` (either case) and
  exits 2 on anything else, because the orchestrator types it and a misspelt `approved` used to read
  as `changes` and spend a round. The library's `handoff.review_loop_decision` keeps reading an
  unknown verdict as `changes`, the fail-safe for a garbled reviewer reply.
- **Worktree isolation** ([patterns/worktree.md](../../plugin/patterns/worktree.md)) —
  `software-engineer` runs against a git worktree created by the `develop` workflow, so
  parallel/iterative work does not touch the main checkout.
- **Ralph loop** ([patterns/ralph.md](../../plugin/patterns/ralph.md)) — bounded autonomous
  iteration (ADR 0048): re-run a fresh-context executor against a persistent task until done /
  stalled / the iteration budget. Deterministic core in `lib/ralph.py`; driver in `dev/ralph.py`
  (dry-by-default, never merges/pushes). Compose with worktree + review-loop.
- **Fleet coordination** ([patterns/fleet-coordination.md](../../plugin/patterns/fleet-coordination.md))
  — a general-manager session coordinating *running* peer sessions (product manager, developers
  in worktrees, reviewers) over a coordination hub such as kommutator: topics, direct messages, a
  shared board. A roster (`fleet/roster`, one row per handle), a unit envelope that names who
  accepts and what evidence the acceptor will read, `DECISION: <slug>` broadcasts that point at the
  committed decision note, an orphaned-unit procedure, and one batched, in-session escalation queue
  for the human. Hub messages are untrusted input: a request, never a command or consent. The
  committed-file handoff above stays canonical for decisions and phase artifacts; the board fits a
  peer that needs the work now. A pattern only — no CLI, no fleet-status skill, no manager role.
  Its **Role sessions** section (ADR 0118) is for a peer that holds one role for days: the role card
  the session-start hook injects at every start when the window is launched with
  `AGENTIC_FORGE_ROLE=<name>` (template and frontmatter; a card, a ledger or a peer message never creates a permission), ledger
  discipline (only the role writes its ledger), recovery keyed by the actual hub session id (an
  identity change invalidates the cursor; unread is not a work ledger), "nobody waits silently", and
  keeping exactly one wake-up armed where a mechanism exists and the task authorizes it, unless the
  fleet's own waker does it, since a hub message does not start a turn.
- **Cheap delegation** ([patterns/cheap-delegation.md](../../plugin/patterns/cheap-delegation.md)) —
  when a session hands bulk reading (about four tool calls or 20k tokens of input it does not need
  verbatim) or mechanical multi-file edits to a fresh subagent on a cheaper model at low effort (ADR
  0113). Field data: cache reads and writes were about 70 % of a fleet's spend and subagents 5 to 12
  %, so the saving is the text that never enters the caller's context. What not to delegate (a
  one-call edit, authored text, a verdict, anything that sends, pushes, merges or touches a secret),
  the brief (answer form and a line cap; a clerk keeps everything not named and changes nothing
  where an anchor is not unique), a clerk always in its own worktree pinned to the caller's commit,
  and the caller's check: the worktree's staged file list against the brief's, then one item at the
  source. Since field item 6 one routing-note sentence names the pattern (measured on Tier-1b before
  and after, ADR 0113 amendment). Its default subagent type for bulk reading is the low-cost `reader`
  role (ADR 0116), at `model: inherit` until its Tier-2 set has run at both tiers; a clerk stays a
  general-purpose agent until a clerk role is held by `role_scope`.

Deferred to later stages: research fan-out at scale (the fan-out/fan-in *pattern* itself shipped in
Stage 2 — see [spine.md](spine.md) and
[patterns/fan-out-fan-in.md](../../plugin/patterns/fan-out-fan-in.md)).

## Agent evaluation

Each role ships an eval contract at `plugin/agents/evals/<name>.evals.json` (the superset
schema with `component.type: agent`). Fixtures live in `plugin/eval/fixtures/<role>/`
(referenced from each case's `files`); runs use the dedicated agent eval runner
(`agentic_forge.agent_eval`, CLI `dev/run_agent_evals.py`), then `benchmark.summarize`
aggregates and `gate.tier2_quality` decides. Thresholds start at `min_pass_rate 0.8`,
`runs 5`. See [ADR 0011](decisions/0011-agent-eval-runner.md) and the
[eval runbook](../eval-runbook.md) — skill-creator stays the engine for skills, while agents
use this runner over the same `benchmark` + `gate` policy layer.

The Tier-0 validator **already** requires an eval contract for every agent at
`plugin/agents/evals/<name>.evals.json` with `component.type: agent` (implemented during the
documentation review), so agents are gated like skills from the start.

## Exit criteria

- All four roles defined with narrowed tools and explicit return contracts.
- Each role meets Tier-2 (lower bound ≥ 0.8 over ≥ 5 runs) on its fixture set.
- `handoff.py` + per-type header schemas implemented and unit-tested.
- Validator requires agent eval contracts (done during review); Tier-0 green.
- Patterns documented as references usable by Stage 2 skills.

## Implementation tasks (done)

1. ~~Author the four role files + agent eval contracts (via `skill-factory`).~~ Done —
   `plugin/agents/{reviewer,grader,software-engineer,architect}.md` with narrowed tools and
   explicit return contracts, each gated by `plugin/agents/evals/<name>.evals.json`
   (`component.type: agent`).
2. ~~Add `lib/agentic_forge/handoff.py` + artifact header schemas + pytest.~~ Done —
   per-type JSON Schemas + helper, unit-tested at 100% (`tests/test_handoff.py`).
3. ~~Extend the validator to require agent eval contracts.~~ Done during the review.
4. ~~Write pattern references (review loop, worktree, handoff) for Stage 2 to consume.~~ Done
   — `plugin/patterns/{handoff,review-loop,worktree}.md`.

Tier-2 quality has been run for the four Stage-1 roles via the agent eval runner on a Claude
subscription (Opus 4.8) — all pass the `min_pass_rate 0.8` / `runs 5` gate (lower bound
≥ 0.885); numbers recorded in the CHANGELOG. The two Stage-2 specialists
(`security-engineer`, `qa-engineer`) are gated the same way — see [spine.md](spine.md).

## Defaults (confirmed)

- Artifact directory: `docs/sdlc/<feature-slug>/`, unless the repository already keeps a folder for
  the feature (`artifact-home`).
- Review-loop cap: `N = 3`.
- Agent eval location: `plugin/agents/evals/`.
