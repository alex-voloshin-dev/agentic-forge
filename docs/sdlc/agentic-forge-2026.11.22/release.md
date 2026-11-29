---
type: release
feature: agentic-forge-2026.11.22
status: final
version: 2026.11.22
date: 2026-11-29
changelog:
  - "Review checks a change against its plan, PRD or ux-spec: missing, not asked for, implemented wrong, quoting the spec line. In develop, scope is cumulative per level; the whole spec at the last level. A code change is judged against the resulting tree; a document review checks traceability (ADR 0117)."
  - "Exploration notes before a parallel develop level: a reader gathers the shared context, and the orchestrator fixes the exact new names each task adds and checks them at integration (ADR 0117)."
  - "Pruning tests in skill-factory, and a pruning pass that removes 2,005 characters from develop, pr-watch and product with no rule dropped (ADR 0117)."
  - "The always-on skill listing is 5,970 characters, down from 6,910 (ADR 0105 amendment)."
  - "af.py pr-review takes a finding with no location as body-only (field item 12)."
  - "New Tier-3 scenario parallel-names; reviewer Tier-2 cases 6-11."
breaking: []
---
# Release 2026.11.22

Methods adapted from the MIT-licensed mattpocock/skills collection (ADR 0117; credited, written in our own words). The
owner chose four of six recommendations from a research brief: R2-R5. Field item 12 rides along.

## What changed

- **The review checks a change against its spec (R2).**
  - **When.** A plan, PRD or ux-spec exists.
  - **What it reports.** For each, it asks what is missing or partial, what was not asked for, and what was
    implemented wrong, and it quotes the spec line.
  - **In develop, the scope is cumulative.** The reviewed diff runs from the run's starting commit. In scope are the
    tasks completed so far. At the last level it is the whole spec, including the PRD and ux-spec.
  - **A code change** is judged against the resulting source tree, so a requirement met by unchanged code counts as
    met.
  - **A document review** (design, plan, PRD) checks traceability instead and expects no code.
  - **A pull request's spec** is read from its pinned head.
- **Exploration notes before a parallel develop level (R3).**
  - **When.** A level has more than one task.
  - **How.** A `reader` gathers the shared context. The orchestrator writes a notes file that fixes the exact new
    names each task adds, and the engineers' briefs point to it.
  - **At integration**, the merged code is checked against the names table.
- **Pruning tests and a pruning pass (R4).**
  - **The tests.** skill-factory's guide gains pruning tests: the branch rule, a completion criterion per step,
    leading words, the environment as cache, sediment and no-op sentences.
  - **The pass.** It removed redundancy only: develop −1,295, pr-watch −401, product −309 characters.
  - **architecture's pruning was withdrawn before release** (see "Not validated").
- **The always-on listing is 5,970 characters, down from 6,910 (R5, ADR 0105 amendment).** That is about 235 tokens
  less in every session. Every measured boundary clause and routing-fix word was kept.
- **`af.py pr-review` takes a finding with no `location`** (field item 12). It is listed in the review body, and on
  one's own PR it gets a hold thread.
- **Docs.** CLAUDE.md and the eval workflow now state the new listing size (5,970 characters) and the on-demand
  suite size (about 450 sessions). The live domain job also runs `parallel-names`. These changes were made with the
  owner's go.

## How it was checked

All live runs used Opus 5.5.

| Gate | Result |
| --- | --- |
| Tier-1 (all 17 skills) | recall 1.000, specificity 1.000 |
| Tier-1b (80 prompts) | 0.950 (76/80), then 0.975 (78/80) on the one allowed re-run, equal to the baseline. The re-run's misses are the baseline's two. |
| reviewer Tier-2 (cases 1-11) | 0.984. Every new spec case passes. One older case-1 assertion missed 5/5; it already missed 3/5 before this change. |
| pr-watch Tier-2 | 0.971 |
| skill-factory Tier-2 | 0.871, then 0.900 after the build step asked for a completion criterion per step. That assertion passes in 2 of 5 runs. |
| Tier-3 `spine` | PASS |
| Tier-3 `parallel-names` (new) | PASS |
| Tier-3 `product-inception` | FAIL twice, at architecture. See below. |

**Review.**
- Item 12: codex approved.
- R5: the pre-router self-check equals master on every prompt.
- R2-R4: four rounds; the fourth was approved by the owner.
  - The reviewer's majors were fixed: product's lost testability rule, the cumulative scope, the case-8 API break.
  - Codex's majors were fixed: the PR spec read at the head, coverage judged against the resulting tree, the
    document-review split, the case-11 sort key.

**Tier-0.** `dev/validate.py`, `ruff`, `mypy`, the full pytest suite, `dev/hook_smoke.py` under Python 3.9, and dry
runs of every Tier-2 role and Tier-3 scenario.

## Not validated

- **Tier-3 `product-inception`** failed twice at the architecture phase: the design ended `escalate`.
  - In the second run's later rounds the internal reviewer approved. Only the external codex lens held `changes`,
    with a new edge-case major each round.
  - No change in this batch touches that lens. Architecture's pruning was still withdrawn, so that the failing phase
    carries no change from this batch.
  - The lens's handling of design reviews is now an open item (a severity rubric and prior-round context).
  - No master baseline was re-run, to keep test runs down; 2026.11.20 passed this scenario once.
- **R3's benefit.** A Tier-3 develop session cannot fan out, so `parallel-names` checks the outcome, not the notes.
- **Tier-3 `quality-gate`, `ops-incident` and `market-brief`** were not re-run live.

## Known limits

- **The external codex lens can hold a document review loop alone** with new edge-case majors each round. It is an
  open item.
- **skill-factory's per-step completion criterion** is applied in 2 of 5 runs.
