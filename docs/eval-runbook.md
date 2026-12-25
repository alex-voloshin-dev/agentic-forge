# Eval runbook — running the eval pyramid

> **A Tier-1 dip is a measurement question before it is a routing question.** Two distinct failure
> modes look identical from the summary line — both depress `recall` while leaving `specificity` at
> a perfect `1.000`, because a broken call names neither the skill under test nor its neighbours:
>
> 1. **Throttling / failed calls.** Under heavy subscription usage a skill can "fail" recall with an
>    eerily stable number across re-runs (observed 2026-07-14: `product` at exactly 0.840 four
>    times, then 1.000 when calm, with byte-identical inputs). Re-run when calm.
> 2. **Off-format replies** — the model answering in prose instead of with one skill name. Since
>    ADR 0064 these are counted as `INVALID`, dropped from the denominator, and **reported on the
>    summary line** (`[N/M calls returned no decision]`); a prompt where *every* call was invalid is
>    `unmeasured` and **fails** rather than reporting a fabricated `0.0`. Before that fix they were
>    mined for the first skill-like word and scored as a wrong routing decision.
>
> So: read the discarded-call count first. **A non-zero count is normal** — the baseline run under
> the corrected harness (2026-07-25, six skills, runs = 5) discarded **~20 of ~300 calls (6.7%)** and
> still scored a clean 1.000/1.000 across the board. Treat roughly that rate as the channel's noise
> floor; a materially higher one means the run is thin evidence, so re-run before concluding.
>
> **Never edit a description to chase a Tier-1 number until a run reproduces the dip with the
> discards accounted for.** Observed 2026-07-25: `product` scored 0.800 / 1.000 / 0.720 within one
> hour against a byte-identical listing — the "calm" re-run being the worst of the three — and the
> corrected harness then measured it at **1.000**. The cause was neither throttling nor routing, and
> editing the description would have spent the router's ~1% listing budget on a defect that was never
> there. To see *why* a call missed, capture the raw reply — `parse_selection`'s verdict alone cannot
> tell an empty reply from an essay.

> **Growing a description can dilute its existing anchors.** Adding new capability keywords to a
> listing description shifts the router's attention: after `marketing` gained offer/audit
> keywords, its OLD "market research and analysis" prompts started routing to neighbours until
> the original anchor phrasing was restored and the marketing↔product boundary was stated on BOTH
> descriptions. When you extend a description, re-run Tier-1 for the skill AND its nearest
> neighbours, and expect to re-balance the old anchors, not just append the new words.

This explains how to run the project's evals and read the results. It starts with the Tier-2
(LLM-judged quality) evals for the seven engine roles (`reviewer`, `grader`, `software-engineer`,
`architect`, `security-engineer`, `qa-engineer`, and the low-cost `reader` of ADR 0116); the other tiers each have their own runner
(see *Scope: a runner per tier* below). The orchestration for the roles is
`plugin/lib/agentic_forge/agent_eval.py`; the CLI is `dev/run_agent_evals.py`; the wiring in
CI is `.github/workflows/eval.yml`. Rationale: [ADR 0011](architecture/decisions/0011-agent-eval-runner.md).

## What it does

The harness is built on `skill-creator`'s eval model (ADR 0005), with a
single-file `evals.json` that is a superset of the upstream shape (ADR 0006).

For each role, for `runs` independent runs (default 5, from the contract):

1. Run the role on each eval case (the role's system prompt from `plugin/agents/<role>.md`
   plus the case prompt and its fixture files from `plugin/eval/fixtures/<role>/`).
2. Grade the output with the `grader` role against the case's assertions → a `grading.json`
   shape (`text`/`passed`/`evidence` + `summary`).
3. Aggregate the per-run pass rates with `agentic_forge.benchmark.summarize`.
4. Gate with `agentic_forge.gate.tier2_quality`: it passes only if the pass-rate **lower
   bound** (`mean − stddev`) over `runs` ≥ `min_pass_rate` (0.8) and `n ≥ runs` (5).

Why agents have a dedicated runner (not skill-creator): skill-creator evaluates *skills*
(with/without-skill deltas and activation/triggering), none of which applies to delegated
roles. The runner reuses the same policy layer (`benchmark` + `gate`), so the gate is
identical to skills'.

### Scope: a runner per tier

`run_agent_evals.py` gates the seven **roles** (agent Tier-2). The other tiers have their own
runners: **Tier-0** `dev/validate.py`; **skill Tier-1** `dev/run_tier1_evals.py` (trigger
recall/specificity on the live listing — see below); **skill Tier-2** `dev/run_skill_evals.py`
(see below); **Tier-3** `dev/run_spine_e2e.py`. The spine phase-workflow skills carry no
skill-level Tier-2 — their quality is exercised end-to-end by the Tier-3 spine E2E plus the agent
Tier-2 of the roles they fork. Every skill that declares a `tier2_quality` threshold (22 today — incl. `diagnostics-bundle` and `pr-watch`:
`deep-review`, `skill-factory` (a maintainer skill — see below), `knowledge`, `engineering-standards`, the ten `*-patterns` packs,
and the Stage-4–6 own-behavior skills `release`, `deploy-watch`, `incident-response`, `marketing`,
`ux-design`, `repo-onboarding`) **is run by `run_skill_evals.py`** (ADR 0017) — no longer a manual
step. (The fork-orchestrators `qa-test-strategy` / `security-review` carry no skill Tier-2 by design;
their end-to-end quality is the Tier-3 `quality-gate` domain scenario plus the forked role's agent
Tier-2 — see [domain-e2e.md](architecture/domain-e2e.md) / [ADR 0030](architecture/decisions/0030-domain-e2e-scenarios.md).)

### Skill Tier-1 — `dev/run_tier1_evals.py` (live descriptions)

Tier-1 **is** automated, by a sibling CLI. `run_tier1_evals.py` builds the **live** always-on
listing (every model-invocable skill's `name` + `description`; off-listing `*-patterns` /
`engineering-standards` excluded) and, for each on-listing router skill that declares
`tier1_trigger`, asks the router — the model classifying against that listing — which skill
auto-loads for each trigger prompt. Grading is **deterministic** and scored as the **mean
per-prompt routing rate** over N samples: recall = the mean rate of selecting the skill on
`should_trigger` prompts, specificity = the mean rate of *not* selecting it on
`should_not_trigger` prompts; gated at ≥ 0.9 via `gate.trigger_metrics` + `gate.tier1_trigger`.
(The mean rate replaces the older per-prompt majority-of-N, which flickered around the 50% cliff
and rubber-stamped barely-majority routing — ADR 0016, metric refined by ADR 0026.)
It reuses the same transports — `--runner dry|claude|api` (the `claude` router call runs with
`--tools ""`, so it has no tools at all, and a small turn cap); `dry` verifies the listing/trigger
wiring with no auth. `--allowedTools ""` alone is not enough: it grants nothing but removes nothing,
and a router that kept the `Skill` tool ran the skill it was asked to name, answered in prose, and
left the prompt unmeasured (ADR 0105).

**Maintainer skills (ADR 0105).** The listing is the one a *maintainer* session sees: the plugin's
on-listing skills plus the repository's maintainer skills in `.claude/skills/` (today
`skill-factory`, which does not ship), sorted in by name and shown by their bare name — a project
skill is never namespaced, so under `--with-builtins` only the plugin's skills get the
`agentic-forge:` prefix. The maintainer skills' triggers are measured too, and every shipped skill
is measured with them present, as before the move. `run_tier1_evals.py` includes
`<repo>/.claude/skills` by default when it exists and prints the split
(`listing: 16 shipped + 1 maintainer skill(s) ...`); `--skill-root DIR` replaces that root and
`--no-maintainer-skills` measures the shipped listing alone, which is what a user's session sees.
The root is read only when the plugin sits in this repository (`validation.maintainer_root`); an
explicit `--skill-root` that does not exist is an error, here and in `run_skill_evals.py`, and the
`measuring:` line names the roots and marks an edit in them `+dirty` — each root checked in its own
repository, and a check that fails (a root outside any repository) shows as `+status-unknown`.

**When recall fails — the remediation playbook
([ADR 0029](architecture/decisions/0029-tier1-routing-remediation.md)):** diagnose *per-prompt*,
not per-skill — route each `should_trigger` prompt K times against the live listing and record
where it actually went; one "killer" prompt usually dominates the failure (leaking to a specific
competitor or to `none`). Fix it by **sharpening the description**: own the leaking prompt's
keywords, add a reciprocal disclaimer on the competitor it leaks to (only where that can't steal
the competitor's own triggers — check them), and remove spurious keyword matches in other skills.
**Never lower the 0.9 threshold.** Reword a `should_trigger` prompt only when it is *genuinely
ambiguous* and fights a router prior no description can beat — and then only to an equivalent that
tests the same capability the skill's other prompts already cover, keeping the prompt count and
threshold unchanged.

### Skill Tier-2 — `dev/run_skill_evals.py`

Tier-2 for skills that declare `tier2_quality` is automated (ADR 0017), reusing the agent
runner's core. Two execution modes:

- **Knowledge skills** (`engineering-standards`, the `*-patterns` packs) have no behaviour of
  their own, so each runs *as the `software-engineer` with it loaded* — system = the
  software-engineer body + `engineering-standards` (+ the pack body) — with the engineer's tools,
  isolated (it writes code), graded against the skill's own assertions. This is the
  "exercised through the software-engineer's Tier-2" path, now real.
- **On-listing skills** (`deep-review`, `skill-factory`, `knowledge`) run directly (own body + tools).

A skill is resolved in the plugin first, then in the maintainer root `.claude/skills/`
(`skill_eval.resolve_skill_dir`, ADR 0105) — so `skill-factory` is discovered and run although it
does not ship; `--skill-root DIR` replaces that root. Its eval stand stays in
`plugin/eval/fixtures/skill-factory/`: a contract's `files` resolve against the plugin dir.

Each output is graded by the `grader` role, aggregated, and gated `mean − stddev ≥ 0.8` over the
contract's `runs`. Same transports (`--runner dry|claude|api`). **It is the most expensive eval**
— a full software-engineer coding session per case × N — so scope local runs with `--skill` /
`--runs`; CI cost-gates it on the subscription token.

#### A/B lift + time overhead — `--baseline` (opt-in, ADR 0036)

Per-run wall-clock timing is always captured (every benchmark reports `with_skill.time_seconds`).
Adding `--baseline` *also* reruns each case under the **without-skill** baseline — the same executor
with the skill under test removed (for a knowledge skill: the software-engineer + standards, minus
the pack; for an on-listing skill: the bare base model) — so the benchmark gains a
`run_summary.delta` with the with/without **pass-rate lift** and the **time overhead**. This roughly
**doubles cost**, so it is off by default:

```bash
python dev/run_skill_evals.py --skill python-patterns --runner claude --baseline
```

A contract opts into gating these via two `tier2_quality` fields, **evaluated only when a baseline
ran** (a normal run ignores them): `min_lift` — the skill's pass-rate must beat no-skill by at least
this much (the "A/B not worse / better by X" bar) — and `max_overhead_seconds` — the added
wall-clock per run must stay within budget. **Calibrate before you gate:** run `--baseline` a few
times, read the reported `delta.pass_rate` / `delta.time_seconds`, then set each bar from the
measurement — never guess a number, and never lower it later to make a run pass (improve the skill
instead). **Token overhead** (`max_overhead_tokens`) is also live: both transports report usage
(the `api` runner from the Messages response; `claude` via `--output-format json`) through a
`RunOutput` reply, so `--baseline` populates `delta.tokens` too (ADR 0038). Calibrate it the same
way.

#### Version-over-version A/B — `--record` + `max_regression` (opt-in, ADR 0047)

With/without measures the value a component adds *now*; version-over-version catches an **edit** that
**regressed** a component below its **prior** version. It compares the current run against a **stored
benchmark history** (the prior run's recorded mean), so it's cheap — no re-run of the old version.

```bash
# 1. record a baseline from a good run (only a healthy run is recorded):
python dev/run_skill_evals.py --skill python-patterns --runner claude --record
# 2. after editing the skill, re-run — it compares against the recorded baseline:
python dev/run_skill_evals.py --skill python-patterns --runner claude
```

A contract opts in with `tier2_quality.max_regression` — the current mean may not drop more than this
below the prior recorded mean, else the run FAILS. The check is **skipped** until a baseline exists
(a first run can't regress) and when no `max_regression` is set. History is keyed by **(component,
model)** — switching tiers (ADR 0043/0046) starts a fresh baseline. The default history file is the
per-repo `.agentic-forge/benchmark-history.json` (gitignored); point `--benchmark-history` at a
committed path to gate version-over-version in CI. A failing or regressed run is **never** recorded,
so the baseline can't be poisoned.

### Tier-3 — `dev/run_spine_e2e.py` (E2E scenarios)

Each of the six scenarios (`spine`, `quality-gate`, `ops-incident`, `product-inception`,
`market-brief`, `parallel-names`) carries one feature through a chain of phases (`parallel-names`,
ADR 0117, is one `develop` phase; the `quality` job does not run it, so run it by name). Each phase is one headless `claude`
session in a fresh copy of a fixture repo, and each is followed by deterministic checkpoints, with
no LLM judge ([domain-e2e.md](architecture/domain-e2e.md), ADR 0030).

```bash
python dev/run_spine_e2e.py --runner dry --scenario all            # wiring only, no model calls
python dev/run_spine_e2e.py --runner claude --scenario product-inception     # live, one scenario
```

- **Network.** The sessions get `WebSearch` and `WebFetch` (`PHASE_TOOLS`, since 2026-11-27),
  because the `research` skill must cite external sources by URL. A live run therefore needs web
  access as well as the model API. Without it, the research phase cannot cite and its review loop
  escalates.
- **Where a checkpoint reads.** The document phases (research, product, architecture, plan,
  ux-design, marketing) deliver into the feature's docs worktree (`<workspace>/wt-docs-<slug>` on
  `docs/<slug>`), not the checkout. For their documents, a checkpoint looks in that worktree and in
  the checkout, and reads the copy with the **most recent content**: a clean tracked file by its
  last commit, a modified or untracked one by the later of that and its mtime, the checkout on a
  tie. Every other document (code review, security review, test strategy, release,
  onboarding, the ops artifacts) is read from `<checkout>/docs/sdlc/<slug>/` only, so a doc
  phase's own review round in the worktree never passes for a code review. The checkpoint line
  names the copy (`read docs/sdlc/<slug>/prd.md in worktree … (docs/<slug>)`), and the next
  phase's prompt is pointed at that copy. On a retry, the phase's own document is pointed there
  too. When a phase fails, read that line first: it says whether the document was missing,
  invalid, or not handed off (`review_decision is 'escalate'`). A re-run in the same `--workspace`
  removes the previous run's `wt-docs-<slug>`.
- **Readiness.** The chosen copy of a loop-gated document (research brief, PRD, tech design, plan,
  ux-spec, market-brief) must be `review_decision: proceed`. An escalated one fails its checkpoint
  even though it validates, and an older ready copy elsewhere does not rescue it.
- **`product-inception`** seeds a bounded `FEATURE_REQUEST.md` (goal, five acceptance criteria,
  non-goals) over the onboarded Flask stub. It failed on 2026.11.17 and 2026.11.18. Three harness
  causes are fixed (ADR 0030 amendment): the checkpoint read a stale escalated copy in the
  checkout, the request had no scope, and the sessions had no web tools. A live run on Opus 5.5
  passed after the fixes (2026-11-27). A watch item, not changed: in several rounds of the failed
  runs the external codex lens alone held `changes` (its prompt has no severity rubric and no
  prior-round context); with a bounded request the loops converged.
- `--retries N` (default 1) re-runs a phase whose checkpoints fail, with a fresh model attempt.
  It never relaxes a checkpoint. A session that never ran is a named `session undetermined`
  checkpoint and is not retried.

### Authoring assertions: the grader is read-only (ADR 0020)

Grading always runs with **read-only** tools (`Read, Grep, Glob`) — the grader has no `Bash`, so
it can never *run* a build, linter, formatter, test, or `dev/validate.py`. Write every assertion
so the grader can verify it **by reading the work and its files**, not by executing a toolchain:

- ✗ "dotnet build is clean" / "cargo clippy clean" / "eslint clean" / "`dev/validate.py` passes"
  — ungradeable by execution; the grader can only guess, which surfaces as near-0.8 variance.
- ✓ "compiles cleanly on inspection (no missing imports / undefined symbols)" / "clippy-clean
  idioms (no needless clone, no `unwrap()` on the happy path)" / "no new `eslint-disable`" /
  "standard-compliant: valid frontmatter, body ≤ 500 lines, references resolve".

**Exception — a toolchain that is actually present and run by a write role.** The write roles
(`software-engineer`, `qa-engineer`, `architect`) run with `Bash` at Level 2, and the **Python**
toolchain (`pytest`/`ruff`/`mypy`) *is* installed in the sandbox, so they genuinely run it. An
assertion like "the tests are run and reported as passing" is fine **there**: the role executes
the present toolchain and the grader verifies it by **reading the role's run report plus the test
files and the changed code**. The rule targets *absent* toolchains (dotnet/cargo/gradle/node) the
grader can only guess about — not the ones the environment can actually run. When unsure, phrase
for inspection; it never hurts.

When a gate fails, **root-cause per assertion first** (`run_skill_evals.py --skill X --runs 1`,
reading each assertion's grader evidence), then fix at the cause — improve the skill, give the
case a fixture that exercises the assertion, or correct a mis-stated convention — **never lower
the threshold or drop an assertion** (ADR 0020).

## Authentication — use your Claude subscription (recommended)

The `claude` runner shells out to the `claude` CLI, so it uses whatever auth the CLI is
configured with. To bill runs to your **Claude subscription** (no per-token API key):

1. Generate a long-lived subscription token once (requires Pro/Max/Team/Enterprise):
   ```bash
   claude setup-token
   ```
2. Make it available as an environment variable:
   ```bash
   export CLAUDE_CODE_OAUTH_TOKEN=<token from setup-token>
   ```
3. **Ensure `ANTHROPIC_API_KEY` is _not_ set.** It takes precedence over the subscription
   token; if both are present, the run bills per token. (The CLI warns you when it sees both.)

Locally, if you are already signed in to Claude Code (interactive `claude` login) and
`ANTHROPIC_API_KEY` is unset, `--runner claude` uses that session directly — the token above
is mainly for CI/headless runs.

Alternative — per-token billing: set `ANTHROPIC_API_KEY` and use `--runner api` (this path
needs the optional `anthropic` SDK, 2.x since ADR 0108: `pip install -c constraints/ci.txt -e ".[dev,eval]"`). Most users on a
subscription should use `--runner claude` instead.

## Fidelity levels (the runner seam)

The model/agent invocation is a seam, so there are two production runners:

| `--runner` | How the role runs | Auth | Fidelity |
| --- | --- | --- | --- |
| `claude` (recommended) | headless `claude -p` with the role's tools in a workdir | Claude subscription (or API key) via the CLI | Level 2 — real tool use; write roles (`software-engineer`/`architect`/`qa-engineer`) actually read/write/run |
| `api` | one Anthropic Messages call per task (no tools) | `ANTHROPIC_API_KEY` only | Level 1 — judges the role's *output*; no real file edits or test execution |

With `--runner claude`, grading also goes through the CLI but with **read-only** tools, so the
grader can verify on-disk artifacts (level-2) without ever modifying them; the whole run stays
on your subscription. **Write roles** (anything with `Write`/`Edit` — `software-engineer`,
`architect`, `qa-engineer`) are **always run in a per-case sandbox**: `run_role` forces
isolation for them regardless of `--isolate`, materializing fixtures into a fresh temp workdir
by basename — or, for a `files` entry with a `tree/` segment, at its path below `tree/`
(`fixtures/rust-patterns/tree/src/lib.rs` → `src/lib.rs`), which is how a case seeds a manifest,
a source file and an existing test so "no existing test is weakened" has a test to weaken
(ADR 0094); a `files` entry may also name a real plugin file such as `schemas/evals.schema.json`.
A write role can never reach or mutate the real repo.
`--isolate` opts read roles into the same sandboxing.

**A case's own workspace (ADR 0116).** A case may set `"workspace": "dir"`. It then always runs in
a fresh directory holding its files, whatever `--isolate` says, and the prompt **names** the files
("These files are in your working directory; read them there:") instead of pasting their text, so
the role reads them with its own tools: that is the `reader`'s job, and a pasted log would test
something else. The grader runs in the same directory and reads what the role left there. Such a
case needs `--runner claude`. Under `--runner api` (no tools to open the named files),
`run_agent_evals` and `run_skill_evals` **skip** each component that has one, before its runner
exists, printing an error that names the case ids; they run every other component and exit 1 at
the end. A plain `run_agent_evals --runner api` therefore runs every role but `reader`. A contract
that does not parse costs only its own component. The dry runner rejects any other value. Every
fixture path, on the dry run and on a live run alike, is checked before the first file is read,
written or sent to a model: it may not be absolute or hold a `..` or `.git` part, the file it
resolves to (symlinks followed) must lie inside the plugin directory, and its destination must
resolve inside the case's workspace.

**The session runs the plugin under test.** Both Tier-2 runners set `CLAUDE_PLUGIN_ROOT` to the
`--plugin` directory, so a skill body that invokes its script as
`${CLAUDE_PLUGIN_ROOT}/skills/<name>/scripts/...` (ten of them do) runs *this* tree's script. Until
ADR 0097 nothing set it and a session resolved it the way a live one would — to whatever plugin is
installed on the machine — so those cases graded the installed release's scripts against this
tree's bodies, and in CI, where nothing is installed, the script was simply not found. The rule
behind it: an eval that runs the product through a path the product resolves at runtime must pin
that path — the plugin root, `$HOME` (`--home` / `AGENTIC_FORGE_HOME`, ADR 0094), and the working
directory (a fresh sandbox, ADR 0090).

**The run says what it measured (ADR 0098).** Every runner prints one provenance line first —
`measuring: plugin=<root> version=<manifest> skill_roots=<dirs|none> git=<sha[+dirty][+status-unknown]> model=<m> home=<HOME> python=<v>` —
and both Tier-2 CLIs store that dict on the benchmark under `provenance`, so a recorded history
says which tree each number came from. A Tier-2 FAIL prints, under the summary, the assertions
that failed (`failed N/M: …`, ADR 0096) and then **one failing case in its own words**
(`sample (run R case C said): …`, the reply's first 600 chars): what failed and why, without a
paid re-run. The variables a skill body may reference as `${VAR}` are a contract:
`_eval_cli.SESSION_VARS_PINNED` is what every Tier-2/Tier-3 session gets (`CLAUDE_PLUGIN_ROOT`,
`CLAUDE_SKILL_DIR`), `SESSION_VARS_INHERITED` is what is deliberately left to the real environment
(none today), and a test holds every `${VAR}` in every SKILL.md and agent body to the union — a
new variable fails Tier-0 until the harness says what it does with it.

**A transcript before a second fix.** When a gate fails the same assertion N of N twice, the next
action is to read one session — the `sample` line, or one hand-run case — not to change code
again. Seven of the instrument's defects in four days were found that way and none by guessing;
ADR 0097's session had named its own cause in the first run's final message. Grading is robust to prose/fenced
grader replies and retries once on an unparseable response.

### CLAUDE.md in an eval session — `omitClaudeMd` (ADR 0113, amended)

A role's `omitClaudeMd: true` frontmatter is what Claude Code reads when a session delegates to it: the subagent
starts without the user, project and local CLAUDE.md files. `run_agent_evals` honours it on the `claude` runner, for
the role under test **and** for the judge (the `grader` role sets it), by setting `CLAUDE_CODE_DISABLE_CLAUDE_MDS` on
every session it starts: `1` when the role omits CLAUDE.md, `0` when it does not. Both values are set explicitly, so
a value exported in the operator's shell cannot decide an arm. `run_skill_evals` pins `0` for its sessions, as they
always loaded CLAUDE.md, so an exported `1` cannot silently strip it there either. The field must be written as the
literal `true` or `false`. PyYAML also reads `yes`/`on` as true; Tier-0 refuses those spellings and the harness
ignores them.

What was checked on Claude Code 2.1.331, with no model call (the API was a local capture server):

- **The switch.** With the variable unset or `0`, the session's memory loader walks every ancestor of the working
  directory for `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md` and `.claude/AGENTS.md`. With `1`,
  its debug log says `project memory is off` and it looks nowhere.
- **Both arms in a `/tmp` workspace holding the fixture as `CLAUDE.md`.** With `0`, the request carried the file's
  heading and its rules (8,792 bytes more). With `1`, it carried neither.
- **Why a variable.** The CLI has no flag for this: `--bare` also skips CLAUDE.md but forces `ANTHROPIC_API_KEY` auth,
  and `--safe-mode` disables skills, plugins and hooks too.
- **One difference from the field.** `omitClaudeMd` keeps managed policy files and the variable drops them as well.
  This only matters on a machine that has a managed `CLAUDE.md`.
- **The user-level CLAUDE.md** is out in both arms anyway (`--setting-sources project`).

- `--omit-claude-md {role,on,off}` (default `role`) decides it for the role under test: `role` follows the
  frontmatter, `on` and `off` force it. The judge always follows `grader.md`, so both arms of an A/B are graded the
  same way.
- `--claude-md <path>` copies that file into each case's workspace as `CLAUDE.md`. It forces a fresh per-case
  workspace for every role, as `--isolate` does, so the file never lands in the repository; with `--workdir` it is an
  error, and a case whose own fixtures already provide a `CLAUDE.md` is an error. Both arms get the same file and
  differ only in the variable. Without `--claude-md`, a read role runs in `--workdir` or the plugin directory as
  before, where the CLI finds the repository's own `CLAUDE.md` by walking up, and an isolated role runs in a temp
  directory with none.
- **In the `on` arm the file is still there.** It is not loaded, but it sits in the workspace as a plain file a lens
  can `Glob` or `Read`, as it would in a real repository when a subagent with `omitClaudeMd` reviews it. Before you
  conclude from an `on` arm, check its transcripts for a read of it. The sessions are kept under
  `~/.claude/projects/-tmp-af-eval-*/`, so run
  `grep -l '"file_path":"[^"]*/CLAUDE.md"' ~/.claude/projects/-tmp-af-eval-*/*.jsonl` on the files that arm wrote.
  An `on` arm that read the file has not measured its absence.
- Claude Code does not load a CLAUDE.md that sits in a session's scratchpad (a path laid out like
  `claude*/<project>/<session>/scratchpad`) or in `.artifact-work`; its debug log says so, and a `--claude-md` run
  there would load nothing. So `--claude-md` on the `claude` runner refuses to start when the temp directory is such
  a path: point `TMPDIR` somewhere else.
- The `api` runner has no CLAUDE.md to load or omit, so it refuses `--claude-md` and a forced `--omit-claude-md`.

The run says which arm it is. The role's progress line names `CLAUDE.md=omitted|loaded` and the workspace file. The
benchmark stores:

- `omit_claude_md` (`on`/`off`, what the role got) and `omit_claude_md_mode` (what was asked);
- `grader_omit_claude_md`;
- `claude_md` (`<file name>@sha256:<12 hex>`);
- `runner`;
- `claude_version` (`claude --version`).

`--record` keeps the setup (the CLAUDE.md fields and `runner`) in the history record, and `run_agent_evals`' version
check compares a run only against records of the same setup. A record from before this change counts as `off` for
both role and judge with no workspace file and no runner, which is what those runs had. `run_skill_evals` records
none of these fields, so its records keep comparing as before. Because the judge now omits CLAUDE.md and the runner is
recorded, the first recorded `run_agent_evals` run after this change starts a fresh baseline for every role.
`claude_version` is recorded but not compared there, or every CLI update would reset the baselines.

**The cost of CLAUDE.md shows in the prompt tokens.** The `--output-format json` envelope's `usage` adds up over the
session's turns, and its `input_tokens` leaves out the cached prompt: `cache_read_input_tokens` and
`cache_creation_input_tokens` are separate fields, and a CLAUDE.md sits in that cached prefix. The runner keeps both.
The summary line prints `prompt_tokens/run=` (uncached plus cached input of the role's sessions in one run, judge
excluded) and `cost/run=$` (the envelope's `total_cost_usd`, which applies the cache discount). Both count every role
session that answered, graded or not, even in a run whose every case went ungraded. The benchmark keeps both means,
and `answered_sessions` (role sessions that answered, per run; an undetermined one did not), beside `tokens`.
`tokens` (input plus output, graded cases only, which feeds `max_overhead_tokens`) is unchanged. These figures are
the A/B's measured saving. They cannot tell whether the switch worked: each session sums up to 40 turns that each
re-read the whole cached context, so turn count alone moves them by more than a CLAUDE.md.

**An A/B is valid only if its probes say the switch worked.** A CLI that ignored the switch, or a workspace it would
not load from, gives two identical arms, and two identical arms would read as "no quality loss". So every
`--claude-md` run also runs a **probe**: one extra session for the role.

- **How the probe is built.** The runner is built from the role's own component environment (the same switch and
  pinned variables), on the role's model, with the role's system prompt, one turn and no tools. Its workspace is made
  as a case's is (`mkdtemp` plus the same `CLAUDE.md`).
- **What it asks.** `Quote the first Markdown heading of the project CLAUDE.md you were given, or reply NONE. Reply
  with the heading text only.` The answer is kept whitespace-normalised up to 4,000 characters, so a heading quoted
  after a preamble is still found. The console shows only its start.
- **What it must answer.** The off arm (file loaded) must quote the file's first heading, ignoring case, spacing and
  dash style. The on arm must not.
- **Why no tools.** Without tools the answer reflects what was loaded, not a file read.
- **The heading must be distinctive.** `--claude-md` refuses a file whose first heading is missing or generic: under
  12 characters or one word once normalised, or part of the probe's own question or of `none`. Such a heading could
  be "quoted" by a session that never saw the file.

Then:

1. The run writes its arm to `claude-md-ab.json` beside the benchmark history, with or without `--record`, passed or
   not. The record holds the benchmark fields, the probe's answer, prompt tokens and verdict, the input
   `fingerprint`, the git commit, a dirty flag and a UTC timestamp. The fingerprint is a SHA-256 over the role file,
   `grader.md`, the role's eval contract, every case fixture it references, and the `--claude-md` content. The file
   is written atomically (a temp file, then `os.replace`). A file that is not a JSON list is refused with an error,
   never read as empty and overwritten. Move it aside to start over.
2. An arm whose probe is not as expected prints `A/B check: INVALID — the <arm> arm's probe shows the switch did not
   act as asked` and the run exits 1, whatever the other arm says. A probe session that failed counts as not as
   expected. The arm stays in `claude-md-ab.json`, so a pair with it is refused too. It is never recorded as a
   benchmark baseline, even with `--record`. An A/B step that raised also skips that role's version check and
   `--record`.
3. A sound arm looks for the other arm with the same role, model, judge, file, runner, `claude --version` and
   fingerprint. If it finds one, it prints that arm's commit and timestamp, the differences off minus on (probe
   prompt tokens, `prompt_tokens/run`, `cost/run`, as information), and `A/B check: VALID — both probes as expected`.
   If the other arm's probe was not as expected, it prints INVALID instead. It prints a WARNING when the arms ran at
   different commits or measured a different number of runs.
4. With no matching arm yet, it says so. When `claude --version` did not answer (`unknown`), the arm is never
   paired: nothing shows that the two arms ran on the same CLI. An edit to the role, the judge, the contract, a fixture or the file between
   the arms changes the fingerprint, so such arms are never paired.

Run the two arms **one after the other**, never at once: each run reads `claude-md-ab.json` and rewrites it. The probe
costs one short model call per role per arm. Read the quality numbers only when the second arm says VALID. Then check
the on arm's transcripts for a read of `CLAUDE.md` (above).

The fixture `plugin/eval/fixtures/claude-md/typical-project.md` is a plausible project CLAUDE.md for this A/B; its
README names the rules a reviewer should honour, which are the ones whose loss could show up as a quality cost.

## Run it

Prerequisites: the `claude` CLI on `PATH` (`npm install -g @anthropic-ai/claude-code`) and
the auth above. Install Python deps: `pip install -e ".[dev]"` (enough for the `dry`/`claude`
runners; `--runner api` additionally needs the `eval` extra: `pip install -c constraints/ci.txt -e ".[dev,eval]"`).

```bash
# Verify wiring only — no credentials, no model calls (also runs in CI on every eval job):
python dev/run_agent_evals.py --runner dry

# Real Tier-2 on your subscription, all roles (recorded results: Opus 5.5 and Sonnet 5.5, ADR 0114):
export CLAUDE_CODE_OAUTH_TOKEN=...        # and keep ANTHROPIC_API_KEY unset
python dev/run_agent_evals.py --runner claude --model claude-opus-5-5

# One role at a cheaper tier, graded by the usual judge (the grader never moves with the role):
python dev/run_agent_evals.py --runner claude --role reviewer --model claude-sonnet-5-5 \
  --grader-model claude-opus-5-5

# Write roles in isolation (fresh temp workdir per case; best for software-engineer/architect):
python dev/run_agent_evals.py --role software-engineer --role architect --runner claude --isolate

# omitClaudeMd A/B for a review lens: the same project CLAUDE.md in every workspace, loaded vs omitted
# (one role per run; repeat for security-engineer). Run the arms one after the other. Each arm runs its
# probe; the second prints the pair's A/B check. Read the quality numbers only if it says VALID, and
# check the on arm's transcripts for a read of CLAUDE.md:
python dev/run_agent_evals.py --runner claude --role reviewer --runs 5 \
  --claude-md plugin/eval/fixtures/claude-md/typical-project.md --omit-claude-md off
python dev/run_agent_evals.py --runner claude --role reviewer --runs 5 \
  --claude-md plugin/eval/fixtures/claude-md/typical-project.md --omit-claude-md on
```

Exit code is 0 only if every selected role's gate passes. Each role prints a line like
`reviewer: PASS (mean=0.93, stddev=0.05, lower_bound=0.88, n=5)`.

## Sessions that never ran (ADR 0094)

A `claude -p` session can end without the model deciding anything — a usage limit ("You've hit
your session limit"), an API error, a crash, a `--max-turns` cap hit, a timeout before the first
token. Every runner now reads the envelope (`agent_eval.session_outcome`) and treats such a
session as **undetermined**: excluded from the rate, counted, printed, and capped — a gated run
with more than `gate.MAX_UNDETERMINED` (10 %) of its sessions undetermined **fails as a run**, with
the reason on the summary line, because the number over the rest is not the measurement it
claims to be. The runner never retries an answer (`SessionUndetermined`, `TurnCapHit`), retries a
timeout once (`SessionTimedOut`, partial transcript kept), and keeps the 15/30/45 s backoff only
for a transport failure. Progress markers: `.` a session, `C` a cap hit, `!` a dead session, `T`
a timed-out attempt.

- **Tier-2**: the case's run is unmeasured (`sessions` block on the benchmark; evidence lines
  carry `subtype` and `num_turns`); an unparseable grading is *ungraded*, never a silent zero —
  `parse_grading` takes the first object carrying `assertion_results`, and `passed` accepts
  `true` / `"true"` / `"pass"` / `"passed"`. `tier2_quality.runs` is required (≥ 5) in the schema.
- **Tier-1**: an undetermined call is `INVALID` with reason `session-never-ran` / `turn-cap` /
  `timeout`; the skill fails when the pooled share of calls that **never ran** (a limit, a dead
  API, a timeout) exceeds 10 %, or a prompt has *no* valid call — the per-prompt "fewer than half
  valid" rule is gone (it failed 7 of 17 skills at recall 1.000 in ADR 0084). The router's own
  non-answers (a reply that did the task, a classify call capped while acting, prose without a
  name) stay ADR 0064's discard: reported on every line, never capped — a 10 % cap on them failed
  `deep-review` at 7/55 with recall 1.000 on this change set's first run. A namespaced spelling of our skill (`agentic-forge:plan`)
  is ours on the bare-listing gate run. `n=` is printed on every line; a contract may set a
  `runs` floor.
- **Tier-3**: the phase fails a named checkpoint `session undetermined (<subtype>)` and the later
  phases still run; the fixture's own test suite is bounded at 600 s.
- **Tier-1b**: a bare `Skill` call on a built-in's name (`code-review`, `security-review`) is
  *collided*, not a hit — printed per skill and pooled.

## In CI

`eval.yml` runs as **three jobs**, because "worth measuring weekly" and "affordable weekly" are
different sizes (ADR 0083):

| job | when | what | cost |
|---|---|---|---|
| `wiring` | every trigger, no credentials | contracts, prompts and fixtures resolve | ~1 min, free |
| `trigger` | **weekly cron** + dispatch + `eval` label | Tier-1 routing, gated at 0.9 | 16 shipped + 1 maintainer skill x 5 runs |
| `quality` | dispatch + `eval` label **only** | Tier-2 (agents + skills) and Tier-3 E2E | ~450 agent sessions + 6 chains |

Tier-1 is the scheduled one because the router listing is at its context ceiling: one description
edit can break a neighbour's routing, and nothing else catches that. Tier-2/3 move with a release,
not with the calendar — and a weekly run of them would not fit a 6-hour GitHub job anyway.
`workflow_dispatch` takes a `tiers` input (`all` / `trigger-only` / `builtins-condition` / `activation`) so a
manual run can stay cheap. `builtins-condition` is ADR 0086's measurement — the same Tier-1 prompts
against the listing a live session actually shows (Claude Code's built-ins beside ours, ours
namespaced); locally: `python dev/run_tier1_evals.py --runner claude --with-builtins`. Its results
are recorded under `tier1-builtins:` and are not the gate. `activation` runs **Tier-1b** (ADR 0088):
each on-listing skill's should_trigger prompts through a real `claude -p --plugin-dir` session in a
fresh fixture repo, scanning for a `Skill` call — the property the field reports are about. Locally:
`python dev/run_activation_evals.py --runner claude [--ask-why] [--env K=V]`. Gated in CI at
`--min-activation 0.80` on the rate **pooled over the run's 80 prompts** (84 until `skill-factory`
left the plugin: the stand is a fresh repo with `--plugin-dir`, where a maintainer skill does not
exist, so Tier-1b measures shipped skills only — ADR 0105) — not per skill: at 4-9
prompts a skill, a per-skill floor either flakes on a healthy plugin or misses a real drop (ADR
0093). Baseline on the polished stand: 79/84 = 0.940 (measured with `skill-factory` in the stand). The per-skill lines and the `--ask-why`
answers are the lens. A session that never got a turn (a usage limit, a crash) is *undetermined*:
out of the rate, listed with its error, and more than 10% of them fails a gated run as a run; a
timed-out session keeps its partial transcript and shows as `T` in the progress line; a miss with
no session id is recorded as such rather than dropped.

**With a role** (ADR 0118): `python dev/run_activation_evals.py --runner claude --env
AGENTIC_FORGE_ROLE=coordinator` seeds the fixture card `plugin/eval/fixtures/roles/coordinator.md`
(`main_thread_skills: false`) at `.agentic-forge/roles/coordinator.md` in each fixture workspace, so
every session starts with the role injected and the routing note telling it to run skills in a
subagent. Another role needs its own card in that folder. A missing card, or `--empty-workdir`, stops
the run before any session starts. So does a role that would not resolve to the seeded card: the sessions
inherit your HOME, so a user-level `roles.dir` in `~/.agentic-forge/config.json` would win over it (HOME
is not swapped, since the CLI keeps its login there), and the runner checks a workspace first. It is a
measurement, not a gate, until a baseline exists.

How a role run is scored: on the **main thread** only. Claude Code marks every stream-json message
from inside a subagent with `parent_tool_use_id`, the id of the `Agent` call that started it, and a
main-thread message with `null`; the scorer reads a message as a subagent's only when that field is a
non-empty string (any other value counts as the main thread). With a role, a prompt whose `Skill`
call was made only inside a subagent is scored on what the main thread did: a miss, printed as
`in-subagent [<skill>] <prompt>: ... (a miss: this role run scores the main thread)` and not asked
why, or *collided* when the main thread made a bare call on a built-in's name (`Skill(code-review)`),
printed as `in-subagent … (collided: the main thread called a built-in's name bare)`. A session where
only a subagent made a bare built-in call is a main-thread miss, also not asked why: in neither case
did the session do the work by hand. The lines name the rate `main-thread activation` and, where a
subagent's call makes them differ, show both counts, e.g. `[plan] main-thread activation=0.200 (1/5;
main thread 1, anywhere 4)`. For the coordinator card a LOW main-thread rate is the narrowing
working; `anywhere` shows whether the subagent it delegated to still reached the skill. Without
`AGENTIC_FORGE_ROLE` the stand and the scoring are unchanged: a call anywhere is a hit, so the 0.80
floor keeps its meaning, and a hit made only in a subagent is printed as `in-subagent … (a hit)`.
The sessions can delegate: `--allowedTools` only pre-approves tools, and under `--permission-mode
bypassPermissions` the `Agent` tool is there too (a probe with the runner's flags on 2.1.358 listed it and
ran a subagent). On the first role run, still check that `Agent` calls appear in the transcripts: if none
do, `anywhere` measures nothing.

Setup:

1. Run `claude setup-token` locally and copy the token.
2. Add it as the GitHub Actions secret **`CLAUDE_CODE_OAUTH_TOKEN`** (repo → Settings →
   Secrets and variables → Actions). Do **not** add `ANTHROPIC_API_KEY`.

Each model-backed job installs the `claude` CLI (`npm i -g @anthropic-ai/claude-code`) and runs the
real `--runner claude` tiers when the token is present. A failing gate fails the job. **The weekly
`trigger` job fails outright when the token is missing** — a guard that cannot measure must not
report success (ADR 0082); every job also writes to its summary which tiers it actually measured,
so a green tick is never ambiguous. Note: a personal subscription token is a single point of
failure; for team CI prefer a team/enterprise account's token.

## Model tiers (ADR 0043)

`--model` sets the **global default** model. To run a *specific* component on a cheaper tier, set
`models` in `.agentic-forge/config.json` (keyed by role / skill / `router`; value is a tier name —
`default` / `simple` / `cheap` — or a model id):

```json
{ "models": { "grader": "simple", "router": "cheap" } }
```

The runners resolve each component via `models.model_for(...)`, so the **Tier-1 / Tier-2 gate
validates the choice**. The judge does not follow: the grader runs on `--grader-model`, or on the
global `--model` when that is absent, whatever tier the component under test was given (ADR 0114).
Before 0114 a component moved to `simple` was also graded by `simple`, so the run changed the
instrument together with the thing it measured. A cheaper tier ships only if that component still clears its bar at that
tier (use `--baseline` to weigh the quality/cost trade-off). **Validate before you flip** — never
assume a downgrade is free; re-record the numbers at the new tier. Recommended starting candidates:
routing / grading / recall / simple synthesis → `simple` or `cheap`; implementation / design /
security / adversarial review → `default`. Default (no `models`) = opus everywhere (unchanged).

### Promoting a tier into runtime delegation (ADR 0046)

`settings.models` above is the **eval-time** lever — it validates a candidate tier. To make a
validated tier actually take effect at **runtime** (when a skill spawns a role via the `Agent` tool), promote it
into the committed policy and sync the agent frontmatter:

1. **Validate** the candidate at the cheaper tier (set `settings.models`, run the role's Tier-2 gate;
   it must clear `mean − stddev ≥ 0.8` at that tier). Record the numbers.
2. **Promote** — edit `models.VALIDATED_TIERS[<role>]` to the validated tier (e.g. `"grader":
   "cheap"`). This is the committed runtime policy that ships with the agents.
3. **Sync** — `python dev/sync_models.py --apply` rewrites each agent's `model:` frontmatter from the
   policy (`default` → `inherit`, else the concrete model id).
4. **Gate** — `python dev/validate.py` (Tier-0) **enforces** frontmatter == policy, so a drift or an
   un-synced promotion fails the build. `dev/sync_models.py` (no `--apply`) is the CI-friendly check.

Since ADR 0114 the committed policy promotes two roles, `grader` and `qa-engineer`, to `simple`
(`model: claude-sonnet-5-5`); the other five stay `default` (`model: inherit`). `run_agent_evals`
runs a promoted role at its shipped tier unless `settings.models` names another, so a default
Tier-2 run measures what live delegation runs. The Tier-2 sets of the six roles measured then all scored about 1.0 at both
Opus 5.5 and Sonnet 5.5, so they could not tell the tiers apart: promote a reviewing, designing or
implementing role only after harder, discriminating cases show it holds at the cheaper tier. Those
cases now exist: the sets of `reviewer`, `security-engineer` and `architect` gained cases 4 and 5,
and `software-engineer` cases 5 and 6 (a non-local defect, a second-order injection, a conflicting
or non-goal-violating requirement, a fix that passes the visible test but breaks a stated
invariant; the two review lenses also get a correct but suspicious-looking change that must pass
without a false major — ADR 0114 amendment). Their 2026-11-27 run at both tiers moved no role: the
three non-security sets still did not separate the tiers, and security case 5 drew false majors at
Sonnet (numbers in the ADR 0114 amendment). To re-measure, run each of the four at both tiers,
judged by the same model (with no `settings.models` entry for the role, which would override
`--model`):

```bash
python dev/run_agent_evals.py --runner claude --role <role> --model claude-sonnet-5-5 --grader-model claude-opus-5-5
python dev/run_agent_evals.py --runner claude --role <role> --model claude-opus-5-5 --grader-model claude-opus-5-5
```

A user who wants every subagent on one model sets `CLAUDE_CODE_SUBAGENT_MODEL=<model>` with
`CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`, which overrides an agent's `model:` field.

`reader` (ADR 0116) is built for a cheaper tier but has not been measured at any: it sits at
`default` until its set runs at both tiers, judged by the same Opus 5.5 judge:

    python dev/run_agent_evals.py --runner claude --role reader --model claude-opus-5-5
    python dev/run_agent_evals.py --runner claude --role reader \
      --model claude-sonnet-5-5 --grader-model claude-opus-5-5

Its cases use `workspace` (above), so `--runner claude` is required. Then follow steps 2-4 if its
numbers hold at the cheaper tier.

## Recording results

Tier-2 numbers are run artifacts, not contract fields, so they are not committed into
`evals.json`. After a run, record the achieved `mean`/`stddev`/`lower_bound`/`n` per role in
the CHANGELOG entry (or a milestone note) next to the thresholds, per the eval-loop guide
("record the final numbers"). If a role misses the bar, improve its prompt/return contract
and re-run. Tier-2 numbers are model-dependent — record which model produced them, and which
model graded them (current baseline: `claude-opus-5-5`, graded by `claude-opus-5-5`; `grader` and
`qa-engineer` ship at `claude-sonnet-5-5` and a default run measures them there; ADR 0114).

The latest skill Tier-2 baseline (the ADR-0020 fidelity pass) is recorded in the `CHANGELOG.md`
"Tier-2 eval fidelity" entry: the 7 reframed/improved gates are proven at **n = 5** (all clear
`mean − stddev ≥ 0.8`) on `claude-opus-4-8`; the 5 hardened packs scored **1.000 on a 1× re-check**
after the faithful reframe (they already cleared the bar at n = 5 in the prior live run).

## Validating the PR watcher (manual, live)

The PR watcher's deterministic core is unit-tested; the live `gh` / `git` / agent seams need a real
PR and `gh` auth, so validate them by hand once before enabling the scheduled job. Use a **throwaway
PR on a repo you own** — never a real PR first.

1. **Auth + scope.** `gh auth status` must be logged in with `repo` scope; the watcher pushes to the
   PR branch and posts comments as you.
2. **Dry plan (no writes).** From the repo:
   `python plugin/bin/pr_watch.py --owner <you> --name <repo> --pr <N>` — confirm it prints the actionable
   thread count + `conflicting=<bool>` and the thread ids, and makes **no** writes (check GitHub).
3. **Enable + apply on the throwaway PR.** Set `{"pr_watcher": {"enabled": true}}` in
   `~/.agentic-forge/config.json` (a repo's file cannot turn it on, ADR 0103), `gh pr checkout <N>`,
   then run with `--apply` and verify each
   invariant on the real PR:
   - a fixable comment → a commit on the branch + a reply + the thread **resolved**;
   - a comment it rejects → a reasoned reply, thread **left open**, no spurious commit;
   - a merge conflict → base **merged** into the branch and pushed (no force-push), or a single
     "please rebase" comment if it couldn't; **never a force-push or a PR merge/close** (verify via
     the PR timeline + `git reflog`);
   - every outward action appears in `~/.agentic-forge/state/<repo-slug>/diagnostics.jsonl` (audited even if diagnostics
     is off).
4. **Idempotency.** Re-run `--apply` with nothing new → **no** writes (resolved / bot-authored
   threads skipped; a still-conflicted PR does **not** get a second "please rebase" comment).
5. **Fork PR.** Point `--apply` at a fork PR → it must **refuse** ("same-repo auto-apply only") while
   the dry plan still works.
6. **Scheduled wiring.** Add the repo to `pr_watcher.repos` in the same user-level file, run
   `python plugin/bin/run_scheduled.py --repo . --force`, and confirm the `pr-watch` job fans out over the
   configured repos' open PRs (and no-ops with a message when disabled / no repos). **Since ADR 0103 none of
   this has been run against real GitHub**: its scenarios use a fake `gh` and a local bare origin. So on a
   throwaway PR, check in particular:
   - `git fetch origin -- refs/pull/<N>/head` works with your credentials, including under cron;
   - a fork PR is never fetched, and `--health` stays ok;
   - a fixer commit from the detached worktree reaches the PR's branch through
     `git push origin HEAD:refs/heads/<branch>`, and your own checkout and HEAD do not change, with that
     branch checked out too;
   - `gh pr merge --match-head-commit <oid> -R <slug>` merges at that commit and **refuses** once the branch
     has moved, and does no local work with `-R` given: nothing should move in the directory it ran in;
   - `headRefOid` is what GitHub's GraphQL API returns for that PR;
   - a thread from someone without write access is held and not resolved, one from a writer reaches the fixer,
     and a listed reviewer app does too. `authorAssociation`, `__typename`, the permission endpoint and
     `latestOpinionatedReviews` have been read for real, but not on a pass;
   - the fixer's in-tree edit reaches the PR under your login;
   - a second clone's drain says the queue is elsewhere.

Enable the hourly cron only after all six pass — and only for repos whose PR authors you trust (the
auto-fix autonomy applies to every open same-repo PR).

## Caveats

- If `ANTHROPIC_API_KEY` is set, the `claude` CLI uses it before the subscription token —
  unset it for subscription billing.
- Level 1 (`--runner api`) cannot verify assertions that require real execution (e.g. "the
  tests are run and reported as passing") and under-credits write roles whose proof lands on
  disk; for `software-engineer`/`architect` use level 2 (`--runner claude`).
- The `claude` runner's `--allowedTools` are taken from the role's frontmatter; adjust the
  flags in `dev/run_agent_evals.py` if your CLI version expects a different format.
- Results vary run to run; the gate intentionally uses the lower bound over `n ≥ 5` runs to
  absorb that noise.
- **Runs load PROJECT settings only** (`--setting-sources project`, ADR 0077). Until 2026-07-26
  they also loaded the operator's user-level settings and `~/.claude/CLAUDE.md`, so an eval measured
  *the component plus whoever ran it* — a personal "always answer in <language>" rule reached the
  graded artifacts, and pass rates were not comparable across machines. Numbers recorded before that
  change came from the old regime; treat a cross-version comparison spanning it with care. A
  project-level `.claude/` **and the repo's root `CLAUDE.md`** still participate, by design — they
  are committed, so they are the same for everyone. Verified: an isolated run still answers repo
  questions from this project's constitution. So a Tier-2 number describes the component **under
  this repo's constitution**, not in a neutral checkout.
- **A Tier-2 skill eval grades the final TEXT, not the run's tool calls.** An assertion about
  *which* subagent type, tool, or file the skill used cannot be verified — the grader never sees
  that. Such a rule can only be gated as *"the skill states the rule and its reason"*, which is
  knowledge, not adherence. Writing the stronger-sounding assertion produces a case that passes or
  fails on how talkative the run happened to be (observed: `0.0 / 0.5 / 1.0 / 0.5` across five runs
  of one such case).
