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

**The check.** When the caller names a spec, the reviewer reads it and answers the requirement-coverage question in
three parts, each finding quoting the spec line it rests on:

- requirements **missing or partial** in the resulting source tree (one the diff breaks included);
- behaviour **not asked for** (scope creep) that the diff adds, with the line that defers or excludes it, or a
  statement that no requirement in scope mentions it;
- requirements **implemented wrong**.

**Coverage is judged against the resulting tree, not the diff.** The caller passes the source as it stands after the
change (develop: the integrated base; code-review: the repo, or for a pull request a detached worktree of the reviewed
head), and the reviewer reads it with Read and Grep. A requirement met by code the diff did not touch is met: a
resumed develop run or a follow-up PR implements only part of the spec, and judging coverage by the diff alone would
report the rest as missing. The diff is what the reviewer uses to find added behaviour and regressions. A first
version defined "missing" against the diff; the second review round (external lens) found that misfire.

**Only for a code change.** The same `reviewer` is the skeptic of the document phases (architecture checks a design
against the PRD's goals before any code exists). For a document target (a design, plan, PRD or ux-spec) the spec
check is **traceability**: every requirement in scope is addressed by the artifact, and nothing in it contradicts
the spec; no code is expected, and a requirement not yet built is not missing. Applying the source-tree rule there
would rate every unbuilt goal major and block valid designs; the third review round (external lens) found that
gap. The document phases' skeptic prompts did not name the spec check, so only the role and the multi-aspect pattern
changed.

The wording follows the "Requirement coverage" lens deep-review already uses for designs (every requirement maps to a
component, no orphan requirement or component), applied to a diff. The questions and the scope rule live in one place,
the role body (`plugin/agents/reviewer.md`, "Against a spec"); `code-review`, `develop` and the multi-aspect pattern
point there and say only what to pass.

**Severity.** Missing, partial or wrong is `major` at least. Not asked for is `major` when the spec defers or
excludes the behaviour or the change alters a public contract, otherwise `minor`. A rule rather than a judgement call,
so the verdict follows from the finding.

**Scope.** The source's docs report a failure mode that applies to us directly: a review of an intermediate
implementation against the whole spec reports future work as missing, and the implement/review loop goes round on
it. `develop` reviews after every dependency level, so the check there is scoped, and **cumulative**:

- develop records the run's starting base revision (`<start>`) before the first level, and every review diffs the
  integrated tree from it (`git diff --staged <start>`), so earlier levels' work is in the diff;
- the requirements in scope are those of the tasks completed so far, this level's and every earlier one's, and code
  for any of them is asked for, whichever level wrote it;
- a later task's requirement or a deferred item is not yet due and is never reported as missing;
- intermediate levels pass only `plan.md`, since a PRD or ux-spec has no task ids to scope by; at the last level the
  whole spec (plan, PRD, ux-spec) is in scope, against the cumulative diff.

A first version scoped by the level's own task ids over the level's own diff. Review (internal reviewer and the
external lens) found it misfired from level 2 on: an earlier task's code was out of scope yet in the files touched, and
its requirements were never checked again against later changes. A standalone `code-review` checks the whole spec
unless the caller (develop or the user) names the tasks the change implements.

**Where the spec comes from.** `code-review` (step 1) and `develop` (step 1, used in step 4) resolve it with
`af.py artifact-home --kind plan`: each of `documents.plan`, `documents.prd` and `documents.ux` whose `exists` is true,
passed by its `arg` (develop passes only `documents.plan` before its last level). For a pull request, code-review runs
`artifact-home` against the detached worktree of the head it pinned (`git worktree add --detach <dir> <sha>`, the
command its trial merge already uses), so a spec the PR adds or changes is read as the PR has it, not from the local
checkout. No slug or no document means no spec
check.

**Folded, not a new lens.** The three questions ride on the existing correctness `reviewer`: no extra subagent per
round. The source keeps its spec axis separate so that one axis does not mask another. Which is right here is decided
by measurement: reviewer Tier-2 cases 6 to 10 (a missing acceptance criterion, a deferred feature implemented early,
a level-1 diff whose later requirements must not be reported, a cumulative level-2 diff where T1's code from level
1 is not "not asked for" and T3, due later, is not "missing", and a follow-up change whose diff implements only T2
while T1 sits in unchanged source the case provides, so T1 must not be reported missing), plus case 11, a document
regression: a complete design reviewed against its PRD with nothing implemented, which must be approved with the
traceability checked and no "missing in code" finding. If the folded check misses them, a separate
spec lens is the next step.

**Pinned.** `tests/test_spec_compliance_review.py` holds the instruction in code-review and develop (pass the spec
path(s) and the scope to the reviewer; develop's `<start>` and the cumulative diff; plan-only before the last level),
the role's three checks and cumulative scope rule, the resulting-tree rule and its code-only reach (a document review checks traceability), the PR head worktree for
the spec, and that cases 6 to 10 hand the role the spec their
prompt names; case 10's T1 is in its source file and in none of its diff's added lines;
case 9's diff holds T1 and T2 and no T3, and cases 8-9 add the new field last (a field inserted before `done` would
break positional construction, which an approve case must not carry).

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
   table; a name outside it is reported in the change summary. At integration, the reported out-of-table names and the
   merged diff's new identifiers are compared with the table; two names for one thing go to a `software-engineer`
   under the same N = 3 budget, or stop the run, before the review. The scenario's plan says the blocked state is a
   field on `Task`, so the checkpoint's one-field count is the right measure.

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
the instruction meanwhile (`tests/test_parallel_exploration_notes.py`). `eval.yml`'s live domain job now runs it
too, with the owner's go (2026-11-29).

### 3. R4: pruning tests for skill bodies, and a first pass

**The gap.** skill-factory's guide already said that every body line is recurring context, to state what to do and
why briefly and positively, and (in its `SKILL.md`) to keep one source of truth. It gave no concrete test for what to
cut. Our four largest bodies (develop, pr-watch, architecture, product, 10-14k characters each) had grown by
accretion.

**The tests**, now in `.claude/skills/skill-factory/references/skill.md` ("Pruning tests"), with a pointer from the
build step: the **branch rule** (inline what every run needs; what only some runs reach goes behind a pointer that
says when to load it); a **completion criterion per step**; **leading words** (the compact term the model knows,
not a sentence defining it); **the environment is the cache** (do not restate a command's output, a file the step
reads anyway, a validator's error); **sediment** (a workaround for a fixed bug, a removed behaviour, a field story
whose rule stands alone: keep the rule and its ADR number); **no-op sentences** (would a run act differently
without it?). The guard on all of them: pruning removes words, never rules; each rule ends up in exactly one place
(a step, the Definition of done, or a reference), and wording a test pins as a contract stays. skill-factory's Tier-2
case 1 gains one assertion (each step of the new skill says what finishes it); `tests/test_pruning_guidance.py`
pins the guide.

**The pass** removed redundancy only, by those tests, and kept every rule and every guard's meaning:

| Skill | Before | After | Removed | What went |
| --- | ---: | ---: | ---: | --- |
| develop (after R2 and R3) | 13,887 | 12,592 | 1,295 | the external lens's exit-code semantics (the multi-aspect pattern holds them; develop keeps its own duty to record a failed lens), the integration procedure (worktree-parallel step 4), the systemic-defect hint (engineering-standards), a step-4 sentence and a DoD bullet restating step 5's `proceed`/`escalate`, the Output's restatement of the DoD |
| pr-watch | 12,247 | 11,846 | 401 | the intro's restated invariants and its motivating count (in the roadmap), autonomous step 2's copy of "Conflicts" (with "an autonomous-mode start is the ask", so the condition is the one it had), the observed `gh pr merge` failure (ADR 0065's evidence; rule and reason kept) |
| architecture | 10,500 | 10,500 | 0 | withdrawn before release (see "Measured" below): Tier-3 `product-inception` failed twice on the architecture phase, so the failing phase carries no change from this batch |
| product | 10,348 | 10,039 | 309 | the intro's copy of step 4's ask-or-assume rule, step 5's double read-back and traceability line (DoD and step 6 hold it); step 6's "don't hand off a PRD with untestable acceptance criteria" and the DoD bullet on the skeptic pass became one DoD bullet, "Every acceptance criterion is testable and every success metric measurable", since product's `--gate-green` is only "prd.md validates" and the rule must stay binding |

Characters are Python `len` of the whole `SKILL.md`. No description changed. Review of the first pass found it had
dropped product's testability rule from every binding place (its `--gate-green` reads only that `prd.md` validates);
the DoD bullet above restores it. develop's later R2 fix (the cumulative diff and scope) brought it to 12,994
characters; that is R2 content, not a change to the pruning. Before each removal the pinned wording
was inventoried: every string literal in `tests/` that occurred in the four bodies was listed before and after, and
the only ones lost were three coincidental matches (`refused-input`, `integration`, `disable-model-invocation`)
whose tests read other files. The pr-watch test that requires the fix-commit-push-reply-resolve order and the
stop-on-a-failed-push sentence in both fix mode and autonomous mode pins a contract, so both copies stayed. No
branch was moved behind a reference in this pass: pr-watch's autonomous mode is the one candidate, and moving it
changes what its Tier-2 cases load; that waits for a measured run.

**Gated how.** As the brief proposed: Tier-3 `spine` for develop, Tier-3 `product-inception` for product and
architecture, pr-watch's own Tier-2 and its SKILL.md checks. Not yet run live.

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
- Until Tier-2 cases 6 to 11 run, the folded check is unmeasured. Every develop review now reads a diff that grows
  with the run, the cost of letting each level's check see what earlier levels did.
- A parallel level costs one `reader` session and one small file before its fan-out, and each engineer's brief
  gets shorter. A one-task level pays nothing.
- Three of the four largest bodies (develop, pr-watch, product) are 2,005 characters shorter, loaded on every run of
  those skills; architecture's pruning was withdrawn (see "Measured"). skill-factory
  now asks the same of every new body.

## Measured (2026-11-28/29, before release 2026.11.22)

All runs used Opus 5.5 (`claude-opus-5-5`). Where a judge was involved it was the same model.

| Gate | Result |
| --- | --- |
| reviewer Tier-2, cases 1-11, n = 5 | PASS 0.984 ± 0.000. Every new spec case (6-11) passes. The one consistent miss is an old case-1 assertion ("a concrete fix that adds validation"), which already failed 3/5 at Opus before this change. |
| pr-watch Tier-2, n = 5 | PASS 0.971 ± 0.039 |
| skill-factory Tier-2, n = 5 | PASS 0.871 ± 0.032 first. The new "each step says what finishes it" assertion failed 5/5, so the build step itself now asks for a completion criterion per Process step. The re-run passed at 0.900 ± 0.039, with that assertion at 2/5. |
| Tier-1 (listing pass, ADR 0105 amendment) | All 17 skills: recall 1.000, specificity 1.000 |
| Tier-1b, 80 prompts over 16 skills | 0.950 (76/80) first, then 0.975 (78/80) on the one allowed re-run. The baseline is 0.975. The re-run's two misses are the baseline's: ux-design and marketing, where the model read the question as "what do we already have", not as a request to create. |
| Tier-3 `spine` | PASS |
| Tier-3 `parallel-names` (new) | PASS: one `blocked` field, the probe agreed, suite green. A Tier-3 develop session cannot fan out, so this is the outcome check, not yet evidence for R3. |
| Tier-3 `product-inception` | FAIL twice, at the architecture phase: the design ended `review_decision: escalate`. In the second run's rounds 2 and 3 the internal reviewer approved, and only the external codex lens held `changes`, with new edge-case majors each round (lone-surrogate titles, deeply nested JSON). Run 1 showed the same pattern from round 2. |

**What the product-inception failures led to.** No change in this batch touches the codex lens. Architecture's
SKILL.md, though, was one of the four bodies R4 pruned. To keep the failing phase free of any change from this batch,
architecture's pruning was withdrawn before release; its new description (ADR 0105 amendment) stays. The external
lens holding a design loop alone is now an open item, no longer a watch item: it needs a severity rubric and
prior-round context for document reviews (`external_review.py`), measured on this scenario. No master baseline was
re-run for this batch: the owner asked to keep test runs down. 2026.11.20 passed `product-inception` once, on an
earlier codex.

