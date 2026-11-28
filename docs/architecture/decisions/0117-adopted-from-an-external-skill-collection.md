# ADR 0117 — Adopted from an external skill collection: spec-compliance review, exploration notes, pruning rules

Status: Accepted (implemented; Tier-2 and Tier-3 not yet run)
Date: 2026-11-28

Follows [0056](0056-external-skill-adoption.md), the precedent for taking content from an external skill
library: adapt the method into our own files, in our own words, and credit it here. Uses
[0116](0116-the-reader-role-the-clerk-deferred.md) (the `reader` role), [0034](0034-develop-parallelism.md)
(develop's dependency levels) and [0017](0017-skill-tier2-runner.md) (the SDLC-spine skills carry Tier-1 only and take their quality from
the roles they delegate to and Tier-3).

## Context

A research brief (2026-11-28, on our master `97f7e1c`, v2026.11.21) read the MIT-licensed
[mattpocock/skills](https://github.com/mattpocock/skills) collection at commit `bbadaa6` and asked whether any of it
should come into this plugin, judged by efficiency: less context, fewer turns, or more accurate agents. It found
nothing to import as is, and a few methods worth adapting. The owner accepted three of its recommendations, R2, R3 and
R4; this ADR records them.

**Credit.** The methods below come from that collection, used under its MIT licence ("Copyright (c) 2026 Matt
Pocock"): the spec axis of its `code-review` skill and the scoping lesson in its `implement-spec` docs (R2), the
exploration notes of its `implement-spec` skill (R3), and the pruning rules of its `writing-for-agents` skill (R4).
Everything here is written in our own words; no passage was copied. Were a passage ever copied, the licence notice
would go with it.

The brief ranks the methods by judgement from mechanism, not by measurement: the source's own docs say its writing
guidance has no automated eval. So each decision names the measurement that confirms it or takes it back.

## Decision

### 1. R2: review checks the change against its spec

**The gap.** The `reviewer` judged a diff against "stated acceptance criteria", and no review lens was handed the
plan, PRD or ux-spec as the spec. A missing acceptance criterion, behaviour nobody asked for, or a requirement met in
the wrong way could pass a review that only looked for defects.

**The check.** When the caller names a spec, the reviewer reads it and answers the requirement-coverage question for
the diff in three parts, each finding quoting the spec line it rests on:

- requirements **missing or partial**;
- behaviour **not asked for** (scope creep), with the line that defers or excludes it, or a statement that no
  requirement in scope mentions it;
- requirements **implemented wrong**.

The wording follows the "Requirement coverage" lens deep-review already uses for designs (every requirement maps to a
component, no orphan requirement or component), applied to a diff. The questions and the scope rule live in one place,
the role body (`plugin/agents/reviewer.md`, "Against a spec"); `code-review`, `develop` and the multi-aspect pattern
point there and say only what to pass.

**Severity.** Missing, partial or wrong is `major` at least. Not asked for is `major` when the spec defers or
excludes the behaviour or the change alters a public contract, otherwise `minor`. A rule rather than a judgement call,
so the verdict follows from the finding.

**Scope.** The source's docs report a failure mode that applies to us directly: a review of an intermediate
implementation against the whole spec reports future work as missing, and the implement/review loop goes round on
it. `develop` reviews after every dependency level, so it passes the task ids the level completed, and only their
requirements are in scope; a later task's requirement or a deferred item is not yet due and is never reported as
missing. At the last level, and in a standalone `code-review`, the whole spec is in scope.

**Where the spec comes from.** `code-review` (step 1) and `develop` (step 1, used in step 4) resolve it with
`af.py artifact-home --kind plan`: each of `documents.plan`, `documents.prd` and `documents.ux` whose `exists` is true,
passed by its `arg`. No slug or no document means no spec check.

**Folded, not a new lens.** The three questions ride on the existing correctness `reviewer`: no extra subagent per
round. The source keeps its spec axis separate so that one axis does not mask another. Which is right here is decided
by measurement: reviewer Tier-2 cases 6 to 8 (a missing acceptance criterion, a deferred feature implemented early,
and an intermediate level whose later requirements must not be reported). If the folded check misses them, a separate
spec lens is the next step.

**Pinned.** `tests/test_spec_compliance_review.py` holds the instruction in code-review and develop (pass the spec
path(s) and the scope to the reviewer), the role's three checks and scope rule, and that cases 6 to 8 hand the role the
spec their prompt names.

### 2. R3: exploration notes before a parallel develop level

**The gap.** A worktree per task keeps concurrent edits apart, not their meaning. The source's own example: two
tasks add `blockedSince` and `blockedOn` to the same model, both merge cleanly, and the code now has two names for one
thing. We catch such a semantic collision after the fact (the integrated multi-aspect review, code-review's
concurrent-change lens); nothing agreed the shared context and the new names before the tasks started, and each
engineer read the same code again on its own.

**The step.** When a dependency level has more than one task, before its fan-out:

1. one read-only exploration by the [`reader`](0116-the-reader-role-the-clerk-deferred.md) role returns, anchored and
   capped, the existing definitions the tasks extend or call, the conventions next to them, and where each task will
   change code. The reader reports; it does not choose;
2. the orchestrator writes a notes file outside the repository (scratch, never committed) holding that context and
   a **names table**: the exact new functions, fields, files and config keys each task adds. A name two tasks both
   need is defined once and added verbatim by each, so the merge keeps one copy; when they share more than that, the
   tasks run one after the other;
3. each engineer's brief points to the notes file instead of restating the context and holds the engineer to the
   table; a name outside it is reported in the change summary. Integration checks the merged code against the table.

A one-task level skips it. The procedure lives in `plugin/patterns/worktree-parallel.md` ("Exploration notes");
`develop` steps 2 and 3 and `fan-out-fan-in.md`'s partitioning rule point there. The orchestrator, not a subagent,
writes the file, because `reader` is read-only; exploring in the orchestrator's own context would spend the context
the step is meant to save.

**Measured how.** develop has no Tier-2 of its own (ADR 0017), so the check is a Tier-3 scenario,
`parallel-names`: one `develop` phase on a plan whose single level holds two tasks that both need a "blocked" state on
`Task`. Its checkpoints are deterministic: exactly one `Task` field naming `block` (read with `ast`), a probe outside
the model's reach showing the two tasks agree at runtime, and the suite green. Stub-phase tests show one name passing
and two names failing both the name and the runtime checkpoint while the suite stays green.

**Its limit, stated.** The Tier-3 develop session has no `Task` tool and the plugin's roles are not registered in it,
so it writes both tasks in one context and cannot produce the collision. Until the harness can fan out, a pass is the
outcome check the measurement needs, not evidence that the notes work. The brief's measurement (collisions reaching
the integrated review, and tokens and time per level, with and without notes) needs that fan-out. A Tier-0 test pins
the instruction meanwhile (`tests/test_parallel_exploration_notes.py`). `eval.yml` runs its live Tier-3 scenarios by
name and does not include this one; changing the workflow is the maintainer's call.

## Not adopted

From the same brief, with the reason for each:

- **R1, reproduce-first diagnosis** (a red command before any hypothesis): not accepted in this round. Its gate
  blocks a headless run that has no reproduction, and our two-strike rule already asks for ground truth after two
  failed hypotheses; it needs its own Tier-2 case before it changes anything.
- **R6, moving standards checks from the implementer to the reviewer**: it saves the implementer's context but can
  add review rounds under the N = 3 budget; it waits for a Tier-3 measurement of rounds-to-approve.
- **The skills themselves**: each conflicts with one of our gates. `research` has no recursion guard (one run cost
  about 450k tokens in nested duplicates); `prototype` ships without tests; `implement` does not require acting on
  review findings before commit; `tdd` asks the user to confirm seams, which blocks a headless run; the git guardrail
  greps the command line where our hook parses it; the router skills duplicate our listing and routing note; and
  `claude-handoff` launches an unsupervised background agent.

## Consequences

- A review with a spec at hand can now fail a change for what the spec says, not only for defects, and the finding
  says which line.
- The reviewer reads one more file when a spec exists. No new role, no new subagent per round.
- Until Tier-2 cases 6 to 8 run, the folded check is unmeasured.
- A parallel level costs one `reader` session and one small file before its fan-out, and each engineer's brief
  gets shorter. A one-task level pays nothing.
