# Pattern: bounded review loop

`${CLAUDE_PLUGIN_ROOT}` below is the plugin's directory, the one holding `skills/` and `patterns/`, and is not normally set in a shell: if this file reached you unexpanded, use the path your skill's own commands show.

A writer produces work; the `reviewer` critiques it; the writer revises. Repeat until the
reviewer approves or a budget is exhausted. The loop is **bounded** so it always terminates,
and it **exits early** on approval so it does not waste iterations.

## Participants

- **Writer** — the skill or role that produced the work: the `software-engineer` for code, the
  `architect` for a design, or a workflow skill for an artifact.
- **Reviewer** — the [`reviewer`](../agents/reviewer.md) role, invoked in a fresh subagent (never
  the `fork` type, which would inherit the author's context — see
  [fan-out-fan-in.md](fan-out-fan-in.md#choosing-the-subagent-type))
  by the orchestrator so it judges in a clean context. It returns a `verdict` (`approve` |
  `changes`) and structured `findings`.
- **Orchestrator** — the workflow skill that owns the loop, the iteration budget, and the
  decision of what to do when the budget runs out.

## The loop

Default budget: **N = 3** iterations. Stop early on `approve`.

```
iteration = 1
approved = False
while iteration <= N:
    review = reviewer(target, criteria)            # fresh subagent: verdict + findings
    write review.md (type: review, target, iteration, verdict, findings[])
    if review.verdict == "approve":
        approved = True
        break
    writer.revise(review.findings)                 # address blockers/majors first
    iteration += 1
if not approved:
    escalate(last_review.findings)                 # budget exhausted — see "exit" below
```

## Persisting the loop (ADR 0071)

Each round writes **one** review artifact — `review-<artifact>-<iteration>.md` in the feature
folder, `<feature-dir>/`, which is `docs/sdlc/<feature-slug>/` unless the repository keeps its own
([where a feature's documents go](handoff.md#where-a-features-documents-go)) — with `type: review`,
`target`, `iteration`, `verdict` and `findings[]` (see [handoff.md](handoff.md)). The
non-convergence scan reads rounds in either place.

Three rules, because getting any of them wrong litters the user's repository:

1. **The iteration is in the FILENAME, not only the frontmatter.** A single fixed name cannot hold a
   history — writing it every round overwrites the previous one — so a fixed name and "the history
   is auditable" are incompatible asks. Indexing the name resolves it without the writer inventing
   a convention.
2. **One artifact per round, aggregating every lens.** The internal reviewer and the external
   reviewer both run in a round; their verdicts are already aggregated into the one verdict the exit
   rule consumes, so their findings belong in one file too. Writing a separate file per lens
   multiplies the output by the number of lenses for no gain.
3. **Lifecycle.** On `escalate` **keep every round** — they are the evidence for the unresolved
   findings, and the non-convergence scan (ADR 0040) reads them. On `proceed` keep only the **final**
   round (the one recording the `approve`) and delete the earlier ones: they gate nothing, the scan
   can never flag a converged loop, and leaving them means handing the user files they did not ask
   for.

## The external lens sees the previous round

The internal `reviewer` is a fresh subagent each round, and so was the external lens: it got only
the target and judged it from scratch, so it could raise a new edge-case `major` every round on text
that had not changed, and hold the loop alone (Tier-3 product-inception, 2026.11.22). So **from
round 2, add `--prior <the previous round's review file>`** to the external reviewer's command: the
`review-<artifact>-<n-1>.md` this loop wrote in the last round. Where the skill runs a printed
`commands.external_review.shell`, append ` --prior ` and then `feature_arg` followed by
`/review-<artifact>-<n-1>.md`: `feature_arg` is the feature folder already quoted for a shell, and a
round's file name holds only lower-case letters, digits, `-` and `.`, so nothing is typed into the
command unquoted. Round 1 has no prior.

The lens gets that review fenced as untrusted data (cut at 20,000 characters), and is told to say
for each previous finding whether it is `addressed`, `open` or `wrong` (printed under
`previous round:`, and the `prior` list of an `--out` header), not to re-raise an addressed one,
and to keep an open one in its findings, once. A document kind (every `--kind` but `code`) also
gets a severity rubric, under which a `major` must say what a reader acting on the document would
get wrong. Nothing lowers a new finding for being on text that did not change, since the lens sees
no diff: it can still raise a new `major` in any round, and a loop that keeps getting ones that meet
the bar escalates. The verdict rule is the same: `approve` only with no `blocker` or `major` left. A
`--prior` that is missing, a symlink, or not UTF-8 text is refused like a bad `--target` (exit 3,
`refused-input`): a missing or symlinked one before the reviewer's availability is checked, one that
is not UTF-8 text when it is read, just before the reviewer runs.

## Convergence and exit

The exit criterion is one **pure, tested function** so every orchestrator decides identically:
`python3 -E "${CLAUDE_PLUGIN_ROOT}/bin/af.py" review-decision --verdict <approve or changes> --iteration <n> --gate-green <yes, no or unknown>` →
`proceed` | `revise` | `escalate` (and `python3 -E "${CLAUDE_PLUGIN_ROOT}/bin/af.py" review-blocks --findings-json <file>` is the severity half — a
`blocker`/`major` must force `changes`). `unknown` is a gate that could not be run (`handoff-load` exited 3) and always escalates. `--verdict` takes `approve` or `changes`, in either case; anything else (`approved`, `ok`) is bad usage and exits 2 with the valid values, so a misspelt verdict cannot spend a round. The library function behind it, `handoff.review_loop_decision`, still reads an unknown verdict as `changes`: that is the safe reading of a garbled reviewer reply, never a `proceed`. The gate is the workflow's downstream gate: QA green for
`develop`; the artifact validating for `product`, `research`, `ux-design` and `architecture` (goals
trace, ADRs weigh real alternatives), and for `plan` also `plan-batches` resolving — no
cycle. It is not always a schema check: `marketing`'s gate is schema validation for a typed handoff
but, for its untyped deliverables (content, offer doc, audit report), the evidence discipline itself
— so there the loop reduces to exit-on-`approve` / `escalate` at N (ADR 0062).

- **Approve → `proceed`** is the success signal (and the loop's *only* exit that hands off) — but
  only when the gate is `yes`. The reviewer returns `approve` only when no `blocker` or `major` findings
  remain; `minor`/`nit` findings may be left as follow-ups. `approve` with the gate not yet green
  (e.g. QA surfaced a defect) is `revise`, not an exit, until the budget runs out.
- **The artifact carries `review_decision: revise` from its first write**, so nothing the loop is
  still judging can be read as ready — the field's presence switches off the legacy `status`
  fallback, whatever lifecycle label the repository keeps there.
- **On `proceed`, set the artifact's `review_decision` to `proceed` and run `handoff-load` again
  before staging it.** It still says `revise`, which `ready` refuses, so the next phase would reject
  the artifact this loop just passed. Leave `status` alone: it is the repository's field, not the
  loop's ([handoff.md](handoff.md) has the readiness table).
- **Budget exhausted → `escalate`** (still `changes` after N, or a gate still red after N): do **not**
  silently ship. Escalate =
  persist the final `review.md` (verdict `changes`), set the artifact's `review_decision` to
  `escalate` (it wins over any `status`, so the next phase refuses the artifact), and return it to
  the orchestrating skill, which surfaces the unresolved findings to the user and stops — it never
  auto-merges.
- Address findings worst-first (blocker → major → minor → nit). A revision that only fixes
  nits while a blocker stands will not converge.

## Variations

- **Self-review:** the writer reviews its own work once before the formal loop to catch easy
  issues cheaply; the bounded loop with the independent `reviewer` still follows.
- **Quality-threshold convergence** (grade every iteration with the `grader` instead of an
  approve signal) is possible but costlier; the approve-signal loop is the default (ADR 0009).

## Why bounded

An unbounded loop can oscillate or run forever on a finding the writer cannot resolve. A
fixed budget guarantees termination; the early exit keeps the common case cheap. The cap is a
starting point — a workflow may tune `N` and record why.

See also: [worktree.md](worktree.md) — for code, the reviewer reviews the worktree diff.
