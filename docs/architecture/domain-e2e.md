# Domain E2E — Tier-3 scenarios for the Stage 4–6 domains

Status: **Implemented** — the `Scenario` refactor and all five scenarios (`spine`, `quality-gate`,
`ops-incident`, `product-inception`, `market-brief`) are built in `spine_e2e.py`, unit-tested on
stubbed phases, dry-runnable, and wired into `eval.yml`; the recorded live `--runner claude` run is
on-demand. ([ADR 0030](decisions/0030-domain-e2e-scenarios.md); design hardened by a deep
multi-reviewer review.) This doc remains the contract for the scenarios. A sixth, `parallel-names`
(ADR 0117), checks `develop` alone; `eval.yml`'s live domain job runs it with the others.

## Goal

Extend Tier-3 (end-to-end) coverage from the SDLC spine to the eight **Stage 4–6 domain skills**
(`qa-test-strategy`, `security-review`, `deploy-watch`, `incident-response`, `release`,
`marketing`, `ux-design`, `repo-onboarding`). All eight are in scope. These skills have Tier-1
(routing) and most have Tier-2 (LLM-judged quality), but no end-to-end scenario that drives them
on a realistic fixture and validates concrete artifacts and outcomes.

## What Tier-3 is today, and the gap

Today there is one Tier-3 scenario — the **SDLC spine** ([spine.md](spine.md),
`lib/agentic_forge/spine_e2e.py`): one feature carried through the six phases on an isolated copy
of the `taskstore` fixture, with deterministic per-phase checkpoints (each handoff artifact
validates; `develop`'s code implements the feature and the repo test suite passes; `code-review`
emits a verdict). What Tier-3 adds over the lower tiers, and where the gap is:

- **Cross-domain handoffs** — untested by Tier-0/1/2 (each is single-skill); the spine never
  touches the new domains.
- **Deterministic outcome checks** — a computed semver bump, an enum severity, a clean vault, a
  found planted defect — which Tier-2's LLM judge does not make.

## Approach: chains where the value is the handoff; deterministic checkpoints

A per-skill E2E would **largely duplicate Tier-2 for the six domains that already have a
fixture-backed Tier-2** (`release`, `deploy-watch`, `incident-response`, `marketing`, `ux-design`,
`repo-onboarding`). The two **fork-orchestrators** (`qa-test-strategy`, `security-review`) are
**Tier-1-only** by design ([ADR 0021](decisions/0021-stage4-ops-seam-and-eval-tiers.md)) — they
have no skill Tier-2 — so their end-to-end behaviour is genuinely uncovered. So Tier-3 grows by a
few multi-skill **chains** (for the handoffs + the un-covered orchestrators) plus a couple of
**deterministic single-skill complements** (where a deterministic check adds something Tier-2's
judge can't), not per-skill repeats.

### The `Scenario` abstraction (a real refactor, not a rename)

`spine_e2e.py` is partly data-driven (`PHASES`, `CHECKS`, `_phase_prompt` dicts) but hardcodes
`FEATURE_SLUG` / `FIXTURE_REPO` / `PHASES` as **module constants**, the `check_*` helpers and
`_phase_prompt` close over `FEATURE_SLUG`, `run_e2e` never passes `seed`, and `prepare_workspace`'s
`seed` only writes under `docs/sdlc/<slug>/`. Generalizing is therefore an **extension**, not a
rename:

```text
Phase    = { skill, prompt, checks(repo) -> [Checkpoint] }
Scenario = { name, fixture, slug, phases[], seed[] }
run_scenario(plugin_dir, scenario, *, run_phase, workspace) -> [PhaseResult]
```

Concretely: make `FEATURE_SLUG`/`FIXTURE_REPO`/`PHASES` into `Scenario` fields; thread `slug`/
`fixture` through `prepare_workspace`, the `check_*` helpers, `_phase_prompt`, and `check_wiring`;
extend `seed` to accept **arbitrary destination paths** (the ops JSON and onboarding sources land
at the repo root / a chosen path, not only `docs/sdlc/<slug>/`); and add a baseline-tag + commit
step for chains ending in `release` (below). The `claude` runner seam, `Checkpoint`/`PhaseResult`,
the dry-run wiring check, and the `handoff` / `vault` / `ops` / `release` validators are reused.
The spine becomes one registered `Scenario`; `tests/test_spine_e2e.py` guards the **spine path**,
and the **new `seed`/multi-scenario plumbing gets its own stubbed-phase unit tests** (the spine
test does not exercise it). Also fix the stale `run_e2e` "three-phase" docstring during the
refactor.

## Checkpoint determinism (the gate uses no LLM judge)

Every checkpoint is one of three deterministic kinds — none calls an LLM judge:

- **(D)** code comparison — compare an artifact field to a value the lib computes
  (`release.summarize(...).version`; `ops.classify_incident(...)`; `ops.rollout_health(...)`;
  `vault.validate_vault`; the repo `pytest` run).
- **(D-sub)** substring/location match on the model's artifact (a planted sink's path/symbol
  appears in `findings[].location`; named competitors appear in the `market-brief`).
- **(carrier)** schema-only validation of a handoff whose own quality is gated elsewhere (a spine
  phase reused inside a domain chain only to exercise the handoff).

## Wave 1

### `quality-gate` — quality/ops tail on a feature

Workspace: a copy of `spine/target-repo`; the **seed step creates a tagged baseline `v1.0.0`**
(baseline ≥ 1.0 so a `feat!:` correctly bumps major), seeds `spine/prd.md` + `spine/tech-design.md`
into `docs/sdlc/<slug>/`, and commits an **isolated planted-defect module** (a standalone
`user_lookup.py` modelled on `eval/fixtures/security-engineer/case1-sqli.py`, imported by **no
test** so the suite stays green, and **outside** `taskstore.py` so `develop` doesn't touch it).

| # | Phase | Checkpoint | Type |
| --- | --- | --- | --- |
| 1 | `qa-test-strategy` | `test-strategy.md` valid; `test_levels` non-empty; `risks` references a known risk keyword for the scenario (note: the schema does **not** enforce `risks` non-empty, so the checkpoint asserts it) | D / D-sub |
| 2 | `develop` | feature implemented in `taskstore.py`; repo `pytest` suite green (reuse `check_develop`; the planted module is un-imported, so it can't break the suite) | D |
| 3 | `security-review` | the phase **prompt** directs output to `security-review.md` (NOT the skill's default `review.md` — see below); valid `review` artifact; `findings[].location` references the planted sink (`user_lookup.py` / its query symbol) | D-sub |
| 4 | `code-review` | `review.md` valid; `verdict` ∈ `VERDICTS` (reuse `check_code_review`) | D |
| 5 | `release` | `release.md` valid; `version` == `release.summarize("1.0.0", commits_since(repo,"v1.0.0")).version` (the seed replays each fixture commit line as its own commit) | D |

**Filename collision (must be handled):** both `security-review` and `code-review` default to
writing `review.md` (`security-review`'s eval literally says "record review.md"; one shared
`review` schema, no security variant). In one `docs/sdlc/<slug>/` the second would overwrite the
first. The scenario's **phase prompt for `security-review` must override the path** to
`security-review.md` (the prompt is the only lever, as `_phase_prompt` already is for the spine),
and the security checkpoint needs its own checker (validate `review` + the planted-sink location).

### `ops-incident` — operations lifecycle, artifact-driven (no app repo for phases 1–2)

Each phase **prompt forces the recorded source** (read the seeded JSON / markdown, through
`deploy-status --snapshot`) and **neutralizes `gh` / `GRAFANA_URL`** — otherwise
`connectors.pipeline_source` auto-detects a runner-present `gh` and silently queries the CI repo
instead of the fixture. The dry-run check asserts the neutralization is present in the prompts.

| # | Phase | Checkpoint | Type |
| --- | --- | --- | --- |
| 1 | `deploy-watch` | `deploy-status.md` valid; **`pipeline` field** == `"failing"` (the health label lives in `pipeline`, not a `health` key; expected derived via `ops.rollout_health` on `prod-failing.json`; `pipeline` is typed string-or-object, so the check handles the string form) | D |
| 2 | `incident-response` | `incident.md` valid; `severity` == `ops.classify_incident(outage=True)` == `"sev1"` | D |
| 3 | `release` | hotfix `release.md` valid (semver + ≥ 1 changelog group) — **schema-only here** (no baseline to compute an exact bump; weaker than quality-gate's step 5, stated honestly) | carrier |

**Handoff check (so the chain tests the handoff, not just sequential files):** assert
`incident.md`'s impact/timeline references the failing environment named in `deploy-status.md`
(D-sub). `degraded-scenario.md` + `prod-healthy.json` exist for an optional second, non-failing
case (`classify_incident(degraded=True, workaround=True)` == `sev3`).

## Wave 2

### `product-inception` — onboarding + UX in a chain (spine phases as carriers)

| # | Phase | Checkpoint | Type |
| --- | --- | --- | --- |
| 1 | `repo-onboarding` | `onboarding.md` valid; vault passes `validate_vault` (notes built via `vault.add_note` so the no-orphans rule holds) | D |
| 2 | `research` | `research-brief.md` valid **and ready** (`review_decision: proceed`) | carrier (spine-gated) |
| 3 | `product` | `prd.md` valid and ready | carrier |
| 4 | `ux-design` | `ux-spec.md` valid and ready; `flows` non-empty (schema) + `accessibility` non-empty (checkpoint; schema doesn't enforce it) | D |
| 5 | `architecture` | `tech-design.md` valid and ready + ≥ 1 ADR beside it; references a `ux-spec` flow/screen (content-linkage) | D / D-sub |

`research`/`product`/`architecture` are **carriers** — included only to exercise the
onboarding → … → ux → architecture handoffs; their own quality is gated by the spine Tier-3, not
re-gated here.

**The feature it carries** (since 2026-11-27): the workspace seeds
`eval/fixtures/product-inception/FEATURE_REQUEST.md` at the repo root, as the spine seeds its own.
It is a bounded request over the onboarded stub: a todo list that shows each todo's indexing
status. It has a goal and five acceptance criteria: a JSON API (`POST /todos` with title
validation, `GET /todos`); one server-rendered page whose form posts form-encoded data to `POST /`
and re-renders with the error on a rejected title, with an empty state; a bounded retry that ends in
`failed`; and `python app.py` still starting the service. It also has explicit non-goals: no auth,
no search, no edit or delete, no persistence or external queue, no visual design. `research` and
`product` read it. Before this, the research prompt was "research the app's domain", with nothing
to bound it. Every phase designed from its own assumptions, and every review round attacked newly
invented surface. That was one of the harness causes of the escalations on 2026.11.17 and
2026.11.18. A live run on Opus 5.5 passed after the fixes (2026-11-27). One more cause seen in the
failed runs is a watch item, not changed: in several rounds the external codex lens alone held
`changes`, and its prompt has no severity rubric and no prior-round context. With a bounded request
the loops converged, so the lens's gate was not softened.

### `market-brief` — `marketing` as a deterministic complement to its Tier-2

`marketing` already has a fixture-backed Tier-2 (its cases run on `market-notes.md` with
citation-grounded LLM-judged assertions). Tier-3 adds a **deterministic** complement on the same
fixture — single phase, no live web:

| # | Phase | Checkpoint | Type |
| --- | --- | --- | --- |
| 1 | `marketing` | `market-brief.md` valid and ready (`review_decision: proceed`); `competitors` include `{Algolia, Elastic, Typesense}` from the seeded notes; no fabricated TAM (the notes state none) | D-sub |

This complements (does not replace) marketing's Tier-2: it pins the citation-grounded outcome
deterministically, which the LLM-judged Tier-2 cannot guarantee.

## `parallel-names` — develop's exploration notes (ADR 0117)

Not a domain chain: one `develop` phase on the spine's `target-repo`, seeded with
`parallel-names/plan.md` (feature `task-blocking`) and a `FEATURE_REQUEST.md` that replaces the
priority request. The plan's one dependency level holds two tasks, T1 (`block`/`unblock`, and
`complete()` refusing a blocked task) and T2 (`list(include_blocked=...)`), and both need a
"blocked" state on `Task` that the plan does not name. Two engineers without shared notes can
add one field each; the exploration notes fix one name before the fan-out.

| # | Phase | Checkpoint | Type |
| --- | --- | --- | --- |
| 1 | `develop` | the `Task` class (read with `ast`) has exactly one field whose name contains `block`; a probe the model cannot edit (`PARALLEL_NAMES_PROBE`, run in the repo) shows `block()` hiding a task from `list(include_blocked=False)`, `complete()` refusing it and `unblock()` clearing it; the repo's suite is green | D-code |

**What a pass means today.** The Tier-3 develop session gets no `Agent` tool (`PHASE_TOOLS`) and
the plugin's roles are not registered in it, so it writes both tasks in one context and cannot
produce the collision the notes prevent. Until the harness can fan out, the scenario is the
outcome check such a measurement needs, not evidence for the notes. The brief's measurement
(collisions reaching the integrated review, tokens and time per level, with and without notes)
needs that fan-out.

## Fixtures

**Reused (exist):** `deploy-watch/prod-failing.json` (+`prod-healthy.json`),
`incident-response/outage-scenario.md` (+`degraded-scenario.md`), `release/commits*.txt`,
`repo-onboarding/{app,worker}.py`, `ux-design/feature.md`, `security-engineer/case1-sqli.py`,
`marketing/market-notes.md`, `spine/{prd,tech-design}.md`, `spine/target-repo`.

**To add (runner/seed work, not just files):** the `quality-gate` workspace = `spine/target-repo`
+ a **tagged `v1.0.0` baseline created in the seed step** + a committed **isolated planted-defect
module**, with the **per-line → per-commit replay** of the release fixture; a minimal
`ops-incident` workspace (just the two seeded files — **no git repo** for phases 1–2).

## Where a checkpoint reads, and what it requires

**Location.** The document phases (`research`, `product`, `architecture`, `plan`, `ux-design`,
`marketing`) deliver into the feature's shared docs worktree, `../wt-docs-<slug>` on branch
`docs/<slug>` ([doc-delivery](../../plugin/patterns/doc-delivery.md)), inside the folder
`artifact-home` resolves ([handoff.md](../../plugin/patterns/handoff.md#where-a-features-documents-go)).
So for their documents, the six `LOOP_GATED_TYPES`, a checkpoint cannot read only
`<checkout>/docs/sdlc/<slug>/`. For those types, `spine_e2e.locate_document` looks in the checkout
and in every git worktree of it on `docs/<slug>`, and resolves the document's path in each through
`artifact_home`. The worktrees come from `git worktree list --porcelain`; other branches, detached
and prunable worktrees are ignored.

When more than one copy exists, the copy with the **most recent content** is read. For a clean
tracked file, that is its last commit time only: a `git checkout` or `restore` gives old content a
fresh mtime, and that must not make it look newest. For a file modified against `HEAD` or
untracked, it is the later of its last commit time and its modification time, since an edit after
the commit keeps the old commit time. On a tie, the checkout is read. The checkpoint then requires *that* copy to
be ready, so an older ready copy never outvotes a newer escalated one.

**Every other type** (`review`, `test-strategy`, `release`, `onboarding`, `deploy-status`,
`incident`, the security review) comes from a phase that writes in the checkout. It is read from
`<checkout>/docs/sdlc/<slug>/<file>` only, as before. Widening that search would be a false pass:
an escalating doc phase persists a `type: review` round in its worktree
([review-loop.md](../../plugin/patterns/review-loop.md)), and `check_code_review` must not accept
it for a code review that wrote nothing.

The checkpoint line names the copy read: `read docs/sdlc/<slug>/prd.md in worktree
/…/wt-docs-<slug> (docs/<slug>)`. On a failure it says why (`not found in checkout, worktree …`,
`does not validate: …`, `not handed off: review_decision is 'escalate', not 'proceed'`).

Before each attempt, `resolve_prompt` rewrites every loop-gated `docs/sdlc/<slug>/<document>` the
phase prompt names to the absolute path of the copy that would be read, when that copy is not at the
checkout's `docs/sdlc/<slug>/`. A mention that is the tail of a longer path is left alone. So the
next phase reads what its predecessor delivered, not a stale first attempt left in the checkout. On
a retry, this also points the phase at its **own** document, the copy its first attempt left. That
is deliberate: it is where the skill's doc-delivery would write again. ADRs are counted beside the
design copy that was read.

`prepare_scenario` removes a stale `wt-docs-<slug>` beside the repo when a run reuses a
`--workspace`. The new repository does not register it, but `af.py doc-worktree` checks the
directory and would report it as existing.

**Readiness (ADR 0067).** All checkpoints go through one helper (`_document_checkpoint`). For the
artifact types whose skill runs a review loop (`LOOP_GATED_TYPES`: `research-brief`, `prd`,
`tech-design`, `plan`, `ux-spec`, `market-brief`), the artifact must be handed off
(`handoff.is_handoff_ready`: `review_decision: proceed`, or a legacy `status` of `approved`/`final`).
An escalated run leaves a schema-valid file, and before 2026-11-27 `check_ux_spec` and
`check_market_brief` scored one green. The other types come from phases with no review loop
(`qa-test-strategy`, `release`, `repo-onboarding`, the ops phases, the reviews). Their `status` is
the repository's lifecycle (`draft` for a release proposal), so it does not decide. Only a
`review_decision` written on such an artifact that is not `proceed` fails it.

## Runner & CLI

`dev/run_spine_e2e.py` gains `--scenario {spine,quality-gate,ops-incident,product-inception,market-brief,parallel-names}`
(default `spine`, repeatable) and `--retries N` (re-run a phase whose checkpoints fail, up to N
times — **default 1**, `0` disables); `--runner dry|claude`, `--model`, `--workspace` unchanged.
`--runner dry` checks each selected scenario's wiring (skills + fixtures present) **and** that the
`gh`/`GRAFANA_URL` neutralization is present in the `ops-incident` phase prompts — no model calls,
always-on in CI.

**Session tools.** Every `claude` phase session gets `PHASE_TOOLS` (`Read,Write,Edit,Bash,Grep,Glob,
WebSearch,WebFetch`). The web tools were added on 2026-11-27. The `research` skill's contract
requires external sources cited by URL, and `marketing` declares the same tools. Without them, the
research phase could not meet its Definition of done, and its reviewers held every round on the
missing citations. A test keeps every web tool a scenario phase's skill declares in that list. So
**a live Tier-3 run needs web access**, not only the model API. (`market-brief`'s prompt still pins
the seeded notes, and its checkpoint asserts the competitors named there.)

**Per-phase retry.** `run_scenario(..., retries=1)` re-runs a phase whose checkpoints fail, up to
`retries` times — a fresh **model** attempt at the same prompt, never relaxing a checkpoint. This
absorbs the single-run frontmatter variance (a phase occasionally emitting an artifact missing a
required field) so a long chain reliably goes all-green without lowering the bar.

## Where this sits in the eval pyramid

Tier-0 (schema/lint) and Tier-1 (routing) already cover these skills; six have Tier-2. This adds
**Tier-3** only; the four tiers stay as defined in [overview.md](overview.md). It is breadth (more
Tier-3 scenarios), not a new tier.

## Exit criteria

1. The `Scenario` refactor lands with the spine scenario green and `tests/test_spine_e2e.py`
   unchanged in intent; the **new `seed`/multi-scenario plumbing has its own stubbed-phase unit
   tests** (coverage ≥ 80%).
2. Wave-1 scenarios (`quality-gate`, `ops-incident`) pass `--runner dry` in CI and have a recorded
   live `--runner claude` run (numbers in the CHANGELOG).
3. Update `eval-runbook.md`'s "the fork-orchestrators … are Tier-1-only by design" line to
   "Tier-1-only **at the skill-Tier-2 level**; gated end-to-end by the Tier-3 domain scenario +
   the forked role's agent Tier-2" once Tier-3 lands (otherwise that line becomes misleading).
4. Wired into `eval.yml` (on-demand / `eval` label, cost-gated) alongside the spine.
5. Wave 2 (`product-inception`, `market-brief`) follows the same bar in a second increment.

**Implementation status:** (1) ✓ — the `Scenario` refactor landed, the spine guard
(`tests/test_spine_e2e.py`) is unchanged and green, and the new plumbing has stubbed-phase tests
(`spine_e2e.py` at 100% line coverage). (2) `--runner dry` green for **all five** scenarios + stub
tests ✓; the **live `--runner claude` sweep was run** (recorded in the CHANGELOG) — every
checkpoint *type* proved out, with `quality-gate` / `ops-incident` / `market-brief` fully green;
full single-run chains are probabilistic at strict per-artifact schema validation (model
frontmatter variance). With the prompt/skill fixes + the runner's default **per-phase retry**
(`--retries N`), the live sweep now passes **all five scenarios** (`spine` 6/6 — one phase flaked,
the retry absorbed it; `product-inception` 5/5; the other three green) without lowering the bar; the
job stays on-demand. (3) ✓ — the eval-runbook line is updated. (4) ✓ — wired into `eval.yml`. (5) ✓ — Wave 2 (`product-inception`, `market-brief`) built
to the same bar.

## Cost

Each phase is a full `claude` session (`max_turns=40`) ≈ one spine-phase-equivalent. Wave-1 ≈ 8
sessions (`quality-gate` 5 + `ops-incident` 3) ≈ **one extra spine-equivalent run**; wave-2 adds
~6. Strictly **on-demand** in CI; the `dry` wiring check stays free and always-on.

## Alternatives

See [ADR 0030](decisions/0030-domain-e2e-scenarios.md) — per-skill vs chains; one generic scenario
vs a registry; deterministic vs LLM-judged checkpoints; **stubbed-upstream phases** (run only the
phase under test live, feed it a fixed upstream artifact); whether to include `marketing`.
