# Authoring a skill

A skill is a directory `<name>/` with `SKILL.md` plus optional `references/`,
`assets/`, `scripts/`, and the required `evals/evals.json`. It must validate with
`skills-ref` and `dev/validate.py`.

## Frontmatter

Required by the standard:

- `name` — must equal the directory name; 1-64 chars; lowercase `a-z 0-9 -`; no leading/
  trailing or doubled hyphen.
- `description` — <=1024 chars; says **what it does and when to use it**, with trigger
  keywords a user would actually type. This is the single biggest lever on auto-loading.

Common Claude Code extensions (use only when needed):

- `disable-model-invocation: true` — manual-only (`/name`): the skill is **dropped from the
  model's listing**, so this is the one field that saves listing budget. Use it for
  side-effecting actions (deploy, commit, send) and for leaf/knowledge packs
  (`engineering-standards`, the `*-patterns` packs — ADR 0015), which roles reach by `Read`ing
  `${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md`, never by name.
- `user-invocable: false` — hides the skill from the user's `/` menu only; it stays
  model-invocable and its description **still sits in the listing** — it saves no budget.
- `allowed-tools` — pre-approve tools while active (e.g. `Read, Write, Edit, Grep, Glob`).
- `context: fork` + `agent` — a Claude Code field binding the skill to one subagent type;
  **this plugin does not use it** — skills delegate at runtime via the `Agent` tool instead.
- `paths` — glob(s) that gate auto-loading to matching files.
- `argument-hint`, `arguments`, `model`, `effort` — as documented.

## Body rules

- Keep under 500 lines; move detail to `references/` (one level deep) and reference each
  file so Claude knows when to load it.
- Write standing instructions, not narration — the body stays in context across turns,
  so every line is recurring cost.
- State *what to do* and *why* briefly; avoid rigid ALWAYS/NEVER walls.
- Dynamic context: `` !`command` `` runs before the skill loads and inlines output.
  `${CLAUDE_SKILL_DIR}` resolves to this skill's directory for script paths.

## Pruning tests

Run these over a body before the gate, and over an existing body when it grows. They extend the
rules above (recurring cost, brief positive instructions) and the one-source rule in
`SKILL.md`; ADR 0117 credits where they come from.

- **Branch rule.** Inline what every run needs. What only some runs reach (the pull-request path,
  the monorepo case, a failure procedure) goes into a reference behind a one-line pointer that
  says when to load it.
- **A completion criterion per step.** Each step says what finishes it: the file written, the
  check that passes, the condition met. A step without one gets cut short or repeated.
- **Leading words.** Use the compact term the model already knows (`idempotent`, `fail closed`,
  `worst-first`) instead of a sentence that defines it.
- **The environment is the cache.** Do not restate what the run can see: a command's printed
  output or its `--help`, a file the step reads anyway, the error a validator reports. Name the
  command or the file.
- **Sediment.** Remove what an earlier version needed and this one does not: a workaround for a
  fixed bug, a note about a removed behaviour, a field story whose rule now stands alone (keep the
  rule and its ADR number; the story lives in the ADR).
- **No-op sentences.** Delete a sentence that changes no action: a restated heading, a summary of
  the list above it, an exhortation. The test: would a run do anything differently without it?

Pruning removes words, never rules: each rule ends up in exactly one place (a step, the
Definition of done, or a reference). Before removing wording, grep `tests/` for it. A test that
pins a contract (a command line, a field name, a guard) keeps the wording; a test that pins prose
is updated with the change.

## Router vs leaf

- **Router skill** (domain entry): sharp description, small body, delegates depth to
  `references/` and possibly forked subagents. Few of these; they carry auto-loading.
- **Leaf/knowledge skill**: `disable-model-invocation: true` (ADR 0015), so it costs the
  listing nothing; a workflow or role pulls it in by reading its file path, never by name. Its
  description still says what it is — humans browse the tree.

## Checklist

- Directory name == `name`; description has real trigger keywords.
- Body < 500 lines; references resolve; no absolute paths.
- The pruning tests above applied; every step has its completion criterion.
- `evals/evals.json` written first, with `triggers` and `thresholds`.
- `dev/validate.py` clean before running quality evals.
