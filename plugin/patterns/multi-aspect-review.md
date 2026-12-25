# Pattern: multi-aspect code review

`${CLAUDE_PLUGIN_ROOT}` below is the plugin's directory, the one holding `skills/` and `patterns/`, and is not normally set in a shell: if this file reached you unexpanded, use the path your skill's own commands show.

Review a code change by fanning out **one reviewer per aspect** — correctness/bugs, security,
integration + API, and style/lint/warnings — then verify and synthesize a single verdict with
findings. It is [fan-out/fan-in](fan-out-fan-in.md) specialised for code, and it is the review
gate inside the `develop` workflow and the engine of the `code-review` phase. For non-code
targets (docs, design) use [adversarial-review.md](adversarial-review.md) / `deep-review`.

## Aspects (the partition)

| Aspect | Looks for | Executor |
| --- | --- | --- |
| **Correctness / bugs** | logic errors, edge cases, error handling, concurrency, leaks | `reviewer` / `software-engineer` (or stack engineer) |
| **Security** | injection, authz/authn, secrets, unsafe defaults, supply chain | `security-engineer` |
| **Integration + API** | contract/back-compat breaks, signature/behavior drift, cross-service effects | `reviewer` / the relevant stack engineer |
| **Style / lint / warnings** | formatter, linter, type, and compiler warnings | deterministic tools first (run them), then `reviewer` for what tools miss |

**The spec check rides on the correctness aspect.** When a plan, PRD or ux-spec exists for the
change, the orchestrator passes its path(s) to the correctness `reviewer`, with the scope. After an
intermediate develop level that is `plan.md` with the tasks completed so far (this level's and
every earlier one's), over a diff from the run's starting base; at the last level, and in
`code-review` unless the caller names tasks, the whole spec (plan, PRD, ux-spec). It also gets
the source tree as it stands after the change (the integrated base; for a pull request, a worktree
of the reviewed head), since coverage is judged against that tree and the diff shows only what
changed. The reviewer then also reports requirements missing or partial, behaviour not asked
for, and requirements implemented wrong, each quoting its spec line; the questions, the scope rule
and the document-review variant (traceability, no code expected) live in
[reviewer.md](../agents/reviewer.md#against-a-spec). It is not a separate aspect
until Tier-2 shows the folded check missing what a dedicated lens would catch (ADR 0117).

Add an aspect only when the change warrants it (assess per case — e.g. a DB migration adds a
data-safety aspect). The style aspect runs the project's real tools (ruff/mypy/eslint/…) and
treats their output as evidence, not opinion.

**External reviewer lens (on by default, ADR 0042 / 0057).** When `external_reviewer.enabled`
(settings — on by default), add the external CLI (`codex`) as one more lens over the same diff via
`python3 -E "${CLAUDE_PLUGIN_ROOT}/bin/external_review.py" --target <a file holding the diff> --repo <the repo under review> --kind code`
(`--repo` is what makes that repo's own opt-out hold); from round 2 of a review loop, add
`--prior <the previous round's review file>` ([review-loop.md](review-loop.md#the-external-lens-sees-the-previous-round)). Its *different model*
catches what the same-family aspects miss. It runs **read-only**, **degrades gracefully** when the
CLI is absent or disabled (skipped, not a failure: exit 0, no `verdict:` line), and its findings are
**advisory** (prompt-injectable) — verify against the source, then fold them into the synthesis at
their severity like any aspect. Exit 1 is a `changes` verdict and nothing else. **Exit 3 is a failed
lens, not a skip:** no usable verdict came back, because the reviewer failed or the CLI refused an
argument (the reason is on stderr). Record it in the synthesis as a lost
lens, `external lens: failed (<reason>)`, and report it to the user; never read it as an approval.
The diff goes to the reviewer on stdin, so its size is not capped by argv.

The specialist executors (`software-engineer`, `security-engineer`, stack engineers) are the
gated Stage 2 roster (see `docs/architecture/spine.md` and ADR 0014 in the agentic-forge
repository — not shipped with the plugin); until a role ships, that aspect falls back to the generic `reviewer` with an aspect-specific prompt.

## The method

1. **Scope** the diff and pick the aspects that apply.
2. **Fan out** one reviewer per aspect (independent, structured findings: `severity`,
   `location`, `issue`, `suggestion`, `evidence` — the canonical shape in
   [handoff.md](handoff.md)) — see fan-out/fan-in.
3. **Verify** each finding against the source (open the file, re-run the tool/test). Drop or
   downgrade what doesn't hold.
4. **Synthesize one verdict.** Aggregate across aspects: **any `blocker` or `major` from any
   aspect → `changes`**; otherwise `approve`. Dedupe overlapping findings; when two aspects
   rate the same finding differently, **keep the highest severity**. Write a `review.md`
   artifact (see [handoff.md](handoff.md)) with the verdict + findings.

## In the `develop` workflow

This pattern is the **review gate** between implementation and QA: a `changes` verdict
**loops back** to implementation (bounded by [review-loop.md](review-loop.md)); `approve`
proceeds to QA. The standalone `code-review` phase runs the same method on a diff and
emits `review.md` for the spine.

## Composition

- Built on [fan-out-fan-in.md](fan-out-fan-in.md); bounded by [review-loop.md](review-loop.md);
  emits [handoff.md](handoff.md) `review.md`; reuses the `reviewer` role and Stage 2 specialist
  roles. `deep-review` / [adversarial-review.md](adversarial-review.md) cover non-code review.
