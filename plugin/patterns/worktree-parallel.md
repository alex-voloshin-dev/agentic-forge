# Pattern: parallel worktrees (fan out independent tasks, then integrate)

`${CLAUDE_PLUGIN_ROOT}` below is the plugin's directory, the one holding `skills/` and `patterns/`, and is not normally set in a shell: if this file reached you unexpanded, use the path your skill's own commands show.

Implement **mutually-independent** plan tasks concurrently — one git worktree per task — then
integrate them in dependency order. The parallel counterpart of [worktree.md](worktree.md), used by
the `develop` workflow for plans with independent work
(ADR 0034 — `docs/architecture/decisions/0034-develop-parallelism.md` in the agentic-forge
repository, not shipped with the plugin).

## When

A `plan.md` has tasks with dependencies. Tasks in the same dependency **level** (no path between
them) are independent and can run at once; dependency chains stay sequential. A plan with no
parallelism (a single chain) degrades to the plain one-worktree flow — no orchestration overhead.

## The method

1. **Batch.** `python3 -E "${CLAUDE_PLUGIN_ROOT}/bin/af.py" plan-batches --plan <path>` → ordered **levels**; each level is a set of
   independent task ids.
2. **Exploration notes (per level with more than one task).** See
   [below](#exploration-notes-fix-the-shared-context-and-the-names); a one-task level skips it.
3. **Fan out (per level).** Create one worktree per task off the base branch and run a
   `software-engineer` in each **concurrently** (`Agent` fan-out — [fan-out-fan-in.md](fan-out-fan-in.md)),
   each scoped to its task, each **reading** the stack pack + `engineering-standards` from
   `${CLAUDE_PLUGIN_ROOT}/skills/<pack>/SKILL.md` (off the listing — `Read`, not invoke), and each
   brief pointing to the level's notes file when step 2 wrote one.
4. **Integrate (per level).** Merge the level's worktrees back into the base in a **deterministic
   order** (e.g. by task id), resolving conflicts as they surface — integration is where cross-task
   conflicts live, so it is explicit, not silent. If a conflict can't be resolved mechanically,
   route it back to the task's `software-engineer` (bounded by the review loop's N = 3) or surface
   it and stop — the same stop discipline as review/QA. Then check the names: compare the
   out-of-table names each engineer reported, and the new identifiers in the merged diff, against
   the notes' names table. Two names for one thing goes to a `software-engineer` under the same
   N = 3 budget, or stops the run, before the review.
5. **Review the integrated level** with the [multi-aspect review](multi-aspect-review.md); loop back
   (bounded — [review-loop.md](review-loop.md)) on `changes`; run QA. Advance to the next level only
   when this one is integrated, approved, and green.
6. **Clean up.** Remove each worktree once merged or abandoned (worktree.md), and the level's
   notes file with it.

## Exploration notes: fix the shared context and the names

Worktrees keep concurrent edits apart, not their meaning. Two tasks that each add a "blocked"
field to the same model merge without a conflict as `blocked_since` and `blocked_on`, and the
integrated code then has two names for one thing; the review can catch that only after the fact
(ADR 0117). So before a level with more than one task fans out:

1. **One exploration, read-only.** Delegate it to the [`reader`](../agents/reader.md) role (brief
   shape: [cheap-delegation.md](cheap-delegation.md)). Input: the level's task entries from the
   plan and the paths they name. Ask for the existing definitions the tasks will extend or call
   (models, schemas, registries, config, public functions), the naming conventions next to them,
   and where each task will change code, every item as `path:line`, within about 40 lines. The
   reader reports; it does not choose names.
2. **The notes file, written by you.** Put it outside the repository (the session's scratch or
   temp directory), so it is never committed and every worktree reads the same copy. It holds the
   reader's answer as the shared context, and a **names table**: for each task, the exact new
   functions, fields, files and config keys it adds. A name two tasks both need is defined once in
   the table (name, type, default) and each task adds that definition verbatim, so the merge keeps
   one copy. When what they share is more than such a definition, run those tasks one after the
   other instead of in parallel.
3. **Briefs point, they don't restate.** Each engineer's `Agent` prompt gives the notes file's path
   in place of the shared context, binds the engineer to the names table, and asks it to report in
   its change summary any new name outside the table.

The step is done when the notes file exists and its table names every function, field, file and
config key the level's tasks will add.

## Contention (ADR 0074 — isolation is not automatic)

A worktree isolates the *source tree*. It does not isolate what the build and the tests reach for.

- **Serialize agents that compile the same module.** Fan out across **modules**, not within one:
  two concurrent builds in the same module directory clobber the shared build output
  (`target/`, `dist/`, `build/`) — one deletes classes the other is mid-way through using, and it
  surfaces as nondeterministic compile or missing-class errors. Parallel builds across *different*
  modules are fine. If two agents must touch one module, give each a worktree with its own build
  directory, or run them in sequence.
- **Suspect contention before regression.** Container-backed suites (Testcontainers and the like)
  running concurrently across worktrees produce transient startup failures that read exactly like
  real test regressions. **A failure in a parallel run is contention until proven otherwise:**
  re-run that suite in isolation *before* reporting a regression or starting a bisect.
- The same applies to any other shared singleton the tests grab — a fixed port, a named volume, a
  shared database, a lockfile in the user's home.

## Why

- **Worktree isolation** keeps concurrent edits from colliding; conflicts are contained to the
  integration step, not scattered through the run.
- **Level-by-level** preserves dependency order and the review/QA gate while parallelizing the
  independent work.

## Composition

Built on [worktree.md](worktree.md) + [fan-out-fan-in.md](fan-out-fan-in.md); the integrated diff
feeds [multi-aspect-review.md](multi-aspect-review.md), bounded by [review-loop.md](review-loop.md).
Batching is the tested `plan-batches`; the exploration notes come from one
[`reader`](../agents/reader.md) (ADR 0116).
