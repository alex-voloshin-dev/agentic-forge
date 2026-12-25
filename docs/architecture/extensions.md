# Plugin extensions (post-Stage-7)

After the five layers (L0–L4) and the SDLC domains were built, a set of **cross-cutting plugin
extensions** were added — configuration, model routing, and two outward-facing review/automation
seams. They are not a new layer: each plugs into the existing engine, guardrails, or eval gates.
This document is their narrative home; the per-decision detail lives in the linked ADRs.

All of these follow the same house style as the connectors: a **pure, fully-tested core plus a thin
injected seam** for the live call, the seam excluded from coverage. All are opt-in **except the
external reviewer**, which is on by default (ADR 0057) but degrades to a no-op when its CLI is absent
— so it changes default behaviour only where `codex` is installed.

## Configuration (`settings.py`, ADR 0041 / 0049)

One resolver for the plugin's knobs, over a layered precedence:

```
built-in DEFAULTS  <  user-level ~/.agentic-forge/config.json  <  per-repo .agentic-forge/config.json  <  env vars
```

What the checkout must not decide is taken out of the repo file before that merge, not restored after
it: the reviewer's `command`, `isolated`, `model` and `effort` (ADR 0100), `state.in_repo` and
`knowledge.allow_external_vault` (ADR 0102), and everything under `pr_watcher` but `enabled: false`
(ADR 0103).

So a user sets defaults once in their home, a repo overrides them per-project, and CI / one-off env
vars still win. Both files are validated against [`config.schema.json`](../../plugin/schemas/config.schema.json).
`resolve()` **never raises**: a missing file is defaults; a malformed file is defaults + a one-line
stderr warning. `jsonschema` is imported lazily and is optional, so a guardrail hook can resolve
settings under a bare `python3` without the plugin's third-party deps (ADR 0050). Every other
extension here reads its on/off switch and parameters from this resolver. Full key reference:
[configuration.md](../configuration.md).

## Model tiering & runtime routing (`models.py`, ADR 0043 / 0046)

Cheaper models (sonnet / haiku) for simpler work, the strongest (opus) for hard work. Tiering is
**opt-in** via `settings.models` and **validated by the eval gates** — Tier-1 / Tier-2 are
model-dependent, so a downgrade only ships where the component still passes its gate at the cheaper
tier. With an empty `settings.models` every component resolves to the global `default` (no behaviour
change). Runtime routing (ADR 0046) closes the loop: `models.frontmatter_model(name)` maps the
validated tier onto each agent's `model:` frontmatter, and Tier-0 (`validate_agent`) **fails** if an
agent's committed `model:` drifts from the validated policy — so live `Agent` delegation can never run
on an unvalidated tier. `dev/sync_models.py` regenerates the frontmatter from the policy.

**The policy today (ADR 0114).** The tiers are Opus 5.5 / Sonnet 5.5 / Haiku 5.5
(`claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`), and every eval CLI takes its `--model`
default from `TIERS["default"]`. `grader` and `qa-engineer` run at `simple` (`model:
claude-sonnet-5-5`); `reviewer`, `security-engineer`, `architect` and `software-engineer` stay
`default` (`model: inherit`), because their Tier-2 sets scored about 1.0 at both tiers and so cannot
show that a cheaper model holds on the hard cases those roles exist for. `reader` (ADR
0116) is built for a cheaper tier but stays `default` until its Tier-2 set has run at both
tiers. The frontmatter carries the
full model id, not the `sonnet` alias: on Bedrock and Vertex an Anthropic id maps to the provider's
id for that version, while the alias resolves to an older Sonnet there; on Microsoft Foundry the id
must name a deployment or have a `modelOverrides` entry. The Tier-2 runners keep the judge fixed
(`--grader-model`, default `--model`) whatever tier the component under test runs at.

## External reviewer seam (`external_review.py`, ADR 0042 / 0057 / 0060 / 0100)

A different model is an independent review lens — it catches what a same-family `reviewer` pass
misses (see [adversarial-review.md](../../plugin/patterns/adversarial-review.md)). This seam runs a
third-party reviewer CLI (e.g. `codex`) as that extra lens: a pure `build_prompt` / `parse_review`
core plus a thin subprocess seam that **never raises** and degrades gracefully when the CLI is
absent. Gated by the `external_reviewer.*` settings. **On by default (ADR 0057)** and
**auto-wired** as an extra lens into **every workflow that writes a reviewable deliverable** —
`develop`'s multi-aspect code-review gate (`--kind code`, findings inside the bounded N = 3 loop),
`product`'s skeptic pass (`--kind product`), `architecture`'s (`--kind technical`) and `plan`'s
(`--kind plan`) since ADR 0060, `research`'s (`--kind research`) and `ux-design`'s (`--kind ux`)
since ADR 0061, and `marketing`'s claims pass (`--kind marketing`) since ADR 0062.
There is **one `KINDS` entry per review-criteria set** — the failure modes of what a phase hands off,
so a router whose deliverables share one failure mode needs only one (tested: the set is exact, the
criteria distinct) — because an unknown kind falls back to the code criteria, wrong for a brief,
spec, or design. In every case the findings fold into that phase's bounded loop, whose exit
is the shared `review_loop_decision`. codex is driven by *our* strict per-kind prompt (`build_prompt`) and runs
`exec --sandbox read-only`, so its findings aggregate with the internal aspects into one verdict.
This is the one extension whose default is **on**, not opt-in: the safety valve is graceful skip
when `codex` is absent (the common case) — so it only reaches a third party where the CLI is
installed. It sends the target to that third party, so **set `enabled: false` on secret-bearing
repos**. Driver: `plugin/bin/external_review.py`.

**What the prompt holds (ADR 0042, amended 2026-12-25, M2).** `build_prompt(target, kind, prior)` is
the kind's criteria; for a document kind (every kind but `code`) a severity rubric (`blocker`: unusable
as the next phase's input, or a security or data-loss defect; `major`: a reader would build or decide
wrongly; `minor`: an edge case on an unusual input the document does not claim to handle, unclear
wording, a gap the next phase settles; `nit`: style; and "rate an input you can imagine but the document
does not promise to handle as minor, unless mishandling it would cause a security or data-loss defect,
which is a blocker", and a `major` must say what a reader acting on the document would get wrong, or it
is a `minor`); the JSON format; from round 2 the previous round's review; then `TARGET:` and the
target, last. The previous review comes from `--prior <file>` (a loop's `review-<artifact>-<N>.md`, or
the lens's own output), checked like `--target` and again just before the read, of which only the first
20,001 characters are read (at most 80,004 bytes, strict UTF-8, a multibyte character cut at the bound
dropped). It is fenced between two lines of backticks longer than any run in it, marked as untrusted
data along with a sentence that the target's claims about its own history or earlier reviews are not
evidence, and cut at 20,000 characters with a note that a finding beyond the cut keeps its severity. The
lens is told to report each previous finding as `addressed`, `open` or `wrong` in an optional `"prior"`
list, not to re-raise an addressed one, and to keep an open one in its findings, once, in its own words.
Nothing lowers a new finding for being on text that may not have changed: the
lens sees no diff, so that would be a guess, and it could hide a real `major`. `parse_review` keeps the
list (sanitised, an unknown status read as `open`) beside the findings, and does not walk into it for
verdicts, so an earlier review quoted there is not one; but a decoded `changes` anywhere in the list
keeps an approve from standing (no review), and a `prior` that is not a list is walked as before; the CLI prints it under `previous round:` and
writes it to an `--out` header; the verdict still comes from the findings alone. Without the rubric and
the prior, codex raised a new edge-case `major` each round on unchanged text and held document loops
alone (Tier-3 product-inception, 2026.11.22). The `code` prompt without a prior is byte-for-byte what it
was.

**Skips and failures say why (ADR 0100).** `review_outcome` returns a `ReviewOutcome`: `reviewed` with
the review; `skipped` with a reason in `SKIP_REASONS` (`missing-cli`, `command-not-configured`,
`disabled`: there was no reviewer to ask); or `failed` with a reason in `FAILURE_REASONS` (`timeout`,
`process-failure`, `invalid-output`, `isolation-unsupported`: the reviewer was there and enabled and the
attempt produced no review; plus `refused-input`, which only the CLI uses, for arguments it refused
before any call). Each carries a short detail, redacted before it is capped. A failed codex call, that is a
`process-failure`, or an `isolation-unsupported` whose capability check itself failed, gets one fixed hint after
that detail when a line of codex's output is a start-up error on a read-only filesystem: it says `Read-only file
system`, `os error 30` or `EROFS` and also names a fatal start-up marker (`app-server`, `CODEX_HOME` or a `.codex` path; the non-fatal "PATH aliases" warning alone does not count). The hint says codex writes its runtime state under `CODEX_HOME` (default `~/.codex`), so the lens runs
only where that is writable, and the in-session lenses are unaffected. A timeout never gets it, nor does a bare
read-only error, which codex's own read-only sandbox prints whenever the model tries a write; a target line the CLI
echoes verbatim does not count. Nothing sets or redirects `CODEX_HOME` (field item 9). Neither a skip nor a
failure has a verdict, so neither can read as approval. The difference is what the caller does with
it: a skip is expected and the round goes on, while a failure is a lens that dropped out. So the CLI's
exit says which, unambiguously: `0` an approve or a skip, `1` a `changes` verdict and nothing else,
`3` a failure of any kind, refused arguments included. It branches on `status == "skipped"` for `0` and
treats anything else without a review as `3`, so a status added later cannot fail open. The workflows
record a `3` in the round and report it to the user instead of treating it as a skip.

`review()` wraps `configured_review_outcome` for code that calls the library: it returns the review or
`None`. It runs nothing when `enabled` is false (`disabled`), and refuses a `command` other than the
configured one (`command-not-configured`) without running it. The operator's CLI calls
`review_outcome` directly, so `--command` and `--force` still work. **Isolation is opt-in**
(`external_reviewer.isolated`, with `model` and `effort`): it adds `--ignore-user-config --ephemeral`
after `exec --help` confirms both flags, and fails (`isolation-unsupported`) otherwise rather
than falling back. `review()` reads these settings through `settings.resolve`, so the setting reaches
the skills too. Every flag is fixed in `_argv`; there is no free-form args setting. **`command`,
`isolated`, `model` and `effort` are user-level only:** a repo file's values are removed before the
merge, because the repo is what gets reviewed. A repo that picked the executable could have a program
of its choosing run on the operator's machine and forge the verdict, a repo's `isolated` would drop the operator's whole CLI config, and a repo's
`model` or `effort` could weaken its own review. A user-level `enabled: false` also holds against a repo,
because content goes to a third party. `model`, `effort` and `command` are
validated in code rather than by a schema pattern: `jsonschema` may be absent, and a schema failure
would drop the whole file, `isolated` included. This is not a stronger sandbox than those flags provide.

**Reading the reply (ADR 0100).** The reviewer may quote the target, so any review-shaped `changes` in the
reply decides the verdict, with the findings of every `changes` object, de-duplicated. An approve is refused, as
`invalid-output`, when the raw reply also says `changes` in a form that did not decode, or when too many
openings failed to decode for the rest to be read. Every finding field
loses terminal escapes and control characters and has secrets redacted before it reaches the terminal or
`review.md`. The CLI refuses a symlink for `--target` and `--out`, and a symlinked directory inside the
repo on the way to either.

**How the call is made (ADR 0109).** `_argv` builds `codex exec --sandbox read-only --skip-git-repo-check
[isolation flags] [--model] [-c effort] -`, and `_run_cli` writes the prompt to the process's stdin
(`subprocess.run(input=...)`), which `codex exec -` reads as the prompt. The prompt used to be the last
argv element, which failed with `E2BIG` for a diff over 128 KiB, the Linux cap on one argument, and
could not hold a NUL byte at all. Stdin has no such cap, and since it is a pipe holding only the prompt,
the caller's own stdin still never reaches the reviewer. The prompt is encoded with `surrogateescape`,
so a target read that way goes out as its original bytes; any other lone surrogate fails the call as
`process-failure` rather than being replaced. `--skip-git-repo-check` is there because codex refuses to
start outside a trusted git repo, and the CLI's `--repo` may name a directory that is not one. It does
not loosen the sandbox, and it wrote no trust entry when measured. `-C <dir>` was not added: the
subprocess `cwd` already names the directory, and codex 0.167.0 applies the same refusal to a `-C`
directory outside a repo. The `cwd` is `--repo`, so a review of a repo keeps the repo as context.

**Which settings apply: pass `--repo`.** The repo's own `external_reviewer.enabled: false` is read from
`--repo`, and every skill that runs the lens passes `--repo <the repo whose content it is>`. Without
`--repo` the cwd stands in, and outside a git work tree the CLI refuses with `refused-input` (exit `3`)
just before anything would be sent: there, no repo's opt-out could have been read, and the diff could
belong to a repo that opted out. Inside a git work tree the cwd is taken as the repo, as before.

**What codex itself loads from the directory** (measured on codex-cli 0.167.0, with the exact flags
`_argv` passes, plain and isolated). In a directory that is not a git repo, neither its `AGENTS.md` nor
its `.codex/config.toml` reached codex. The same files after `git init` (untrusted): `AGENTS.md` did, in
isolated mode too; the project config did not. A control passing the same MCP server through `-c` did
launch it, so the probe would have seen a loaded config. So the repo directory is the channel, as ADR
0100 recorded, and the findings stay advisory. Running codex from an empty private temporary directory
would close it, since the prompt no longer needs the repo; the cost is the reviewer's view of the
surrounding files. That is a proposed follow-up, not done here.

codex echoes the prompt to stderr, so a failed run's detail drops every line that also appears,
verbatim, as a line of the prompt before it is cut to its tail. This is best-effort: a line the CLI
rewraps or reformats is not recognised.

## PR watcher (`pr_watch.py`, ADR 0044 / 0045)

Parse a GitHub PR's review state from the `gh` GraphQL JSON and drive a **bounded** fix loop:
plan a response to each review thread, build the `gh` / `git` commands, optionally run an injected
`fixer`. Pure parsing / planning over the JSON; the live `gh` / `git` writes and the model fix are
thin injected seams (excluded from coverage, like the connectors). It is off by default and
dry-run unless the caller passes a live `fixer` / `gh_exec` / `push`, and it **never force-pushes** —
there is deliberately no force builder. **Merging is the one reversal (ADR 0063):** the watcher can
now carry a PR to done — triage each review comment (valid → fix through the `software-engineer` +
bounded review loop; invalid → reasoned refutation, thread left open), resolve conflicts, and merge
once the pure `merge_readiness` gate opens (not draft, checks green — *no CI at all blocks*, no
unresolved threads, `MERGEABLE`). The threads are read in pages of 100, up to 1,000
(`pr_watch.read_all_threads`, `THREAD_PAGES`); past that, or when a page is not read, the list is truncated and the gate
holds (ADR 0110, second amendment). An external reviewer's window is the poll interval, not a separate
timeout: a fresh PR has `PENDING` checks, so the earliest merge is one `poll_seconds` after opening.
It is gated by
the user-level `pr_watcher.auto_merge`, **off by default**, and never merges in the same pass that pushed a fix
(the green checks describe the pre-fix commit). The merge is pinned to the commit the gate read. The scheduled driver
reads its settings once, never fetches a fork, runs each pass in a temporary detached worktree so the operator's tree and
HEAD are not involved. Its fixer session has no settings, five tools and the tree as its limit, only threads from people with write access
or reviewer apps the operator lists reach it, and it pushes before it replies (ADR 0103). A `PostToolUse` hook notices `gh pr create` and says what
can follow: `/pr-watch` is a manual command for the user, and an agent checks the PR with `gh` itself.
It only informs — a guardrail must not silently launch an agent that can merge. Two surfaces:
the scheduled multi-repo driver `plugin/bin/pr_watch.py` (maintainer/CI), and the **`pr-watch` skill**
(off-listing, manual `/pr-watch`) — interactive single-PR babysitting over the same lib, added
after field bundles showed users hand-rolling `gh pr view` polling loops. The skill reads one PR through
`af.py pr-state` (ADR 0104): a fork is read-only there too, a person's permission is asked, and `push` and `merge` are
commands it prints for the session to run.

## Related, documented elsewhere

- **Ralph loop** (`ralph.py`, ADR 0048) — bounded autonomous iteration; see
  [the engine overview](overview.md) and [`patterns/ralph.md`](../../plugin/patterns/ralph.md). It
  is CLI-driven (`dev/ralph.py`), not composed into a skill.
- **Self-diagnostics** (`diagnostics.py`, ADR 0039) — the plugin's own error/anomaly channel; see
  [scheduling & observability](scheduling-observability.md).
- **Review-loop non-convergence scan** (ADR 0040) and **hook import safety** (ADR 0050) — guardrail
  hardening; see [guardrails](guardrails.md).
