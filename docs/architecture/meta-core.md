# Meta-core (Layer 0) — how it works

Layer 0 is the foundation that builds and gates every other component. It is fully
implemented and green (Tier-0 validator, unit tests, lint, types). This document explains
each piece and how they fit together.

## Why it exists and the bootstrap order

`skill-factory` is meant to create every component "evals-first", but it cannot validate
itself before the validator and harness exist. To avoid the chicken-and-egg trap, the
meta-core is built bottom-up and deterministically:

1. **Skeleton + shared lib + Tier-0 validator** — hand-written, covered by `pytest`. No
   LLM involved, so it is testable by ordinary means.
2. **Eval-harness** — deterministic aggregation and gate logic; LLM judgment is external
   (skill-creator), so our logic is unit-tested with plain data.
3. **Contract schema** — `evals.json` superset; the readiness definition.
4. **`skill-factory`** — the only component whose evals are hand-written (the bootstrap
   exception). It is then dogfooded by using it to produce gate-passing components. It is a
   **maintainer skill**: it lives in this repository's `.claude/skills/`, not in the plugin, and
   does not ship (ADR 0105).

## Repository layout (built)

```
.claude/skills/skill-factory/         # the meta-skill (L0 deliverable) — a maintainer skill, NOT shipped (ADR 0105)
  SKILL.md  references/  assets/  evals/evals.json
plugin/
  .claude-plugin/plugin.json          # plugin manifest
  lib/agentic_forge/                  # shared, importable, tested
    naming.py frontmatter.py evals.py validation.py benchmark.py gate.py
    handoff.py agent_eval.py          # L1/eval-harness additions
    artifact_home.py                  # L2: where a feature's documents and ADRs go in the target repo
    spine_e2e.py stacks.py            # L2 spine: Tier-3 E2E + by-stack detection
    tier1_runner.py skill_eval.py     # L2: skill Tier-1 (live listing) + skill Tier-2 runners
    activation.py                     # L2: skill Tier-1b (unprompted activation, ADR 0088)
    pre_router.py                     # L4: deterministic pre-router for the UserPromptSubmit hook (ADR 0089)
    vault.py                          # L3: Obsidian knowledge-vault core (ADR 0018)
    roles.py                          # L3: role cards for long-lived role sessions (ADR 0118)
    guardrails.py                     # L4: guardrail hook logic (ADR 0019)
    gate_scope.py                     # L4: narrows the commit gate to what a simple command changes (ADR 0101)
    role_scope.py                     # L4: holds the read-only roles to their tool scope (ADR 0106)
    ops.py release.py                 # Stage 4: deploy/incident assessment + release core (ADR 0021)
    schedule.py observability.py      # Stage 7: scheduled-job registry + audit digest (ADR 0024)
    connectors.py                     # real provider connectors behind the ops seams (ADR 0025)
    skill_contract.py planning.py     # quality-hardening: handoff/recall guards + plan batches (ADR 0032/0034)
    diagnostics.py                    # opt-in self-diagnostics channel: errors/anomalies (ADR 0039)
    state_io.py                       # plugin state writes that never follow a symlink (ADR 0102)
    settings.py models.py             # plugin config (ADR 0041/0049) + model tiering/routing (ADR 0043/0046)
    external_review.py pr_watch.py pr_hook.py   # external-reviewer seam (ADR 0042) + PR-watcher core (ADR 0044/0045/0063)
    pr_review.py                      # builds a GitHub PR review from findings, for af.py pr-review
    ralph.py                          # bounded autonomous Ralph-loop core (ADR 0048)
  schemas/{evals,config}.schema.json  # the component contract schema (superset) + the config schema
  eval/{README.md, fixtures/}         # harness architecture + eval fixtures (incl. skill-factory's stand, fixtures/skill-factory/)
  hooks/{hooks.json, scripts/*.py}    # L3 session-start + pre-compact (ADR 0018/0118) + L4 guardrail hooks (ADR 0019)
dev/{validate.py, run_agent_evals.py, run_skill_evals.py, run_tier1_evals.py, run_activation_evals.py, run_spine_e2e.py, hook_smoke.py, audit_digest.py, diagnostics_digest.py, ralph.py, sync_models.py}  # maintainer + eval CLIs — NOT shipped
plugin/bin/{af.py, run_scheduled.py, pr_watch.py, external_review.py, state_migrate.py}  # runtime CLIs that DO ship to users (ADR 0072); af.py is what skills run (ADR 0104)
tests/                                # pytest for lib + harness + plugin integrity
pyproject.toml                        # uv / pytest / ruff / mypy config
.github/workflows/{ci.yml,eval.yml,scheduled.yml}  # Tier-0 + hooks-on-3.9 always; Tier-1 weekly, Tier-2/3 on demand; scheduled wiring smoke
```

## The shared library (`plugin/lib/agentic_forge/`)

| Module | Responsibility |
| --- | --- |
| `naming.py` | Validate skill names against the standard (1–64 chars, `a-z0-9-`, no leading/trailing/doubled hyphen, matches directory). |
| `frontmatter.py` | Parse YAML frontmatter into `(mapping, body)`; raise on missing/malformed blocks. The block must open the text; `parse(text, allow_title=True)` (handoff artifacts only, ADR 0112) also accepts one `# Title` line before it and keeps that line as the body's first, and `split_title` separates such a title from the rest. |
| `evals.py` | Load `evals.json` and validate it against `schemas/evals.schema.json` (Draft-07). `fixture_dest` maps a `files` entry to its sandbox path: basename, or the path below a `tree/` segment (ADR 0094). |
| `validation.py` | Tier-0 checks for skills, agents, and the manifest; aggregate into a `Report`. `listing_budget`/`validate_listing_budget` measure the always-on listing (`- agentic-forge:<name>: <description>` per model-invocable skill) against `LISTING_BUDGET_CHARS` — a ratchet on growth, printed on every run, raised deliberately (ADR 0095). `validate_maintainer_skills` runs the same `validate_skill` (plus the inline-Python checks and a no-namesake rule) over the repo's `.claude/skills/*`, resolving their eval `files` in the plugin; they are not in the budget (ADR 0105). |
| `benchmark.py` | Aggregate per-run `grading.json` pass rates into a `benchmark.json` shape (mean/stddev/n, delta). `passed_value` reads the grader's `passed` in its spellings (`true`/`"pass"`/`"passed"`); the `sessions` block counts undetermined/ungraded runs (ADR 0094). |
| `gate.py` | Apply thresholds: `trigger_metrics`, `tier1_trigger`, `tier2_quality`, `evaluate`. Pure functions. `MAX_UNDETERMINED` (0.10): the share of sessions that never ran above which a gated run fails as a run, in every tier (ADR 0093/0094); `tier1_trigger` honours an optional contract `runs` floor. `tier2_evidence_lines` prints the failing assertions and one failing case's own words (ADR 0096/0098). |
| `handoff.py` | Load + validate SDLC handoff artifacts (Markdown + frontmatter) against per-type header schemas (L1); a `review` finding needs only `severity`, and leaves `location` out when it is about the change as a whole. Readiness (`handoff_readiness`) reads the header's `review_decision` (`proceed`/`revise`/`escalate`) when present and falls back to the legacy `status` rule (`approved`/`final`) only without it, so `status` stays the repository's lifecycle field. |
| `artifact_home.py` | Where a feature's documents go in the target repo, detected and never configured (ADR 0102/0103): `home(repo, slug, kind, path)` (`af.py artifact-home`) returns the existing feature folder (a directory named `<slug>` holding a feature document, `ux-spec.md` included) or the `docs/sdlc/<slug>` fallback; per document kind its path in the spelling on disk, absolute path, existence, `format` (`handoff` or `foreign`) and `unsafe` (a symlink or non-regular file at or on the way to it, by `lstat`); the ADR series to continue (`adr-001`, `ADR-G14`, adr-tools' `0001-` in an `adr`/`adrs`/`decisions` directory, never a dated name or the top; the feature's own first, else the nearest shared one; `next_id`, `next_file`, `create_dir`); and an `ambiguous` flag with its reasons. Only paths whose every component is `SAFE_COMPONENT` are proposed; others are skipped and named. `relative_document` maps a user-named file in any checkout to the same relative path in the worktree. `af.py` adds `shlex`-quoted `arg`s and ready-to-run `commands`. Pure `resolve` over a `Scan`; `scan` is a bounded breadth-first walk (depth 12, 200,000 entries, `depth_capped`) that never follows a symlink and skips hidden directories, dependency/build output (not one named like the slug) and nested repositories. `review_files` feeds `diagnostics.scan_reviews`; `dir_names`/`marks_feature`/`holds_series` are what the role-scope hook asks. Hook-reachable, Python 3.9. |
| `agent_eval.py` | Tier-2 quality runner for subagent roles, over a pluggable model seam (eval-harness; see ADR 0011); its `run_eval_cases` core is shared with the skill Tier-2 runner. `session_outcome` reads the `claude -p` envelope; `SessionUndetermined`/`TurnCapHit`/`SessionTimedOut` are raised at once (no retry for an answer, one for a timeout, backoff only for transport); an unparseable grading is *ungraded*, never a zero (ADR 0094). `sessions.failed_sample` keeps the first assertion-failing case's reply (run, case, 600 chars) so a FAIL says why without a re-run (ADR 0098). |
| `spine_e2e.py` | Tier-3 end-to-end runner — a `Scenario` registry (the SDLC `spine` + the `quality-gate` / `ops-incident` / `product-inception` / `market-brief` domain scenarios + `parallel-names`, develop's one-name check, ADR 0117) carried through their phases on an isolated fixture copy, with deterministic per-phase checkpoints (L2; ADR 0030). The fixture's test suite is bounded (`TEST_TIMEOUT`, a named failed checkpoint on expiry); an undetermined phase fails a named checkpoint and later phases still run (ADR 0094). |
| `stacks.py` | Deterministic stack detection for target repos: `detect`/`primary` from hints (one or several stacks, comma-separated) and manifests, scanning one bounded level of subdirectories when the root matches nothing (each profile carries its `dir`; unreadable or oddly named directories skipped; the commit gate reads the narrower `gate_profile`: cwd only, a hint's first name), plus the toolchain registry the spine's `develop`/`code-review` consume, resolved per directory (the declared JS package manager and only declared scripts/tools, golangci-lint when configured, the JVM wrapper's `verify`/`check`, `terraform test` only with tests, `tflint` only with a `.tflint.hcl`) (by-stack; ADR 0015). Every toolchain is a fallback (`TOOLCHAIN_ROLE`); `declared_gate_sources` lists where a repo declares its own gate. Hook-reachable: Python 3.9, bounded reads, no execution, no read through a symlink out of the repo. `pack_path`/`pack_paths` resolve a pack to `skills/<pack>/SKILL.md`: off-listing packs are reached by `Read`, never by name (ADR 0094). |
| `tier1_runner.py` | Tier-1 trigger runner on the **live** skill listing: classify each on-listing skill's trigger prompts via the router, gate recall/specificity (ADR 0016). `skill_roots` adds extra skills dirs — the maintainer skills in `.claude/skills` — to the listing (bare names, sorted in) and to the skills measured (ADR 0105). An off-format reply is `INVALID` — dropped from the denominator and reported, never mined for a skill name; an all-invalid prompt is `unmeasured` and fails (ADR 0064). Gates on the pooled never-ran share (`MAX_UNDETERMINED`; the router's own non-answers are reported, not capped) instead of a per-prompt half-rule; a namespaced spelling of our skill is ours; `n=` on every line (ADR 0094). |
| `activation.py` | **Tier-1b** activation runner (ADR 0088): run each skill's should_trigger prompts through a REAL Claude Code session with the plugin loaded and scan the transcript for a `Skill` tool call naming that skill — the fraction that fire unprompted, where Tier-1 only measures the router answering when asked. Gated on the rate **pooled** over the run (`pooled()`, `--min-activation 0.80` in CI — ADR 0093); the per-skill lines are a lens, since at 4-9 prompts a skill they cannot be a gate. A measurement when no floor is given. A role run (`AGENTIC_FORGE_ROLE`, ADR 0118) is scored on the main thread only: a `Skill` call in a message whose `parent_tool_use_id` names a subagent's `Agent` call is listed as `in_subagent`, not counted as a hit. |
| `pre_router.py` | Deterministic pre-router (ADR 0089): on each prompt, IDF-weighted coverage of the prompt by each skill's profile (description ∪ trigger prompts, minus other skills' trigger vocabulary — the contrastive-clause leak) names the clearly-matching skill in `additionalContext`. Abstains on ambiguity; `self_check` is the leave-one-out calibration (thresholds 0.40 / 0.15, ADR 0089/0092; re-measured in ADR 0105 over the 80 trigger + 68 anti-trigger prompts of the 16 shipped skills: recall 0.463 (37/80) / precision 0.974 / wrong-skill 1 / false-suggest 0/68). A request to author a new skill, agent or component (an authoring verb, then "a" / "an" / "new" and the noun) abstains (`is_authoring_request`): its owner `skill-factory` is a maintainer skill, not in the index (ADR 0105). Suggests only, never invokes. |
| `skill_eval.py` | Skill Tier-2 quality runner: knowledge skills run as the `software-engineer` with them loaded, others directly; reuses `agent_eval.run_eval_cases` (ADR 0017). `resolve_skill_dir` finds a skill in the plugin first, then in the extra `skill_roots` (the maintainer skills, ADR 0105). |
| `vault.py` | L3 knowledge-vault core: parse/resolve `[[wikilinks]]`, load (every folder, by name, bounded; never through a link) + validate the note graph (incl. duplicate names, root map MOC/INDEX/Home/README), scaffold, add+link notes, rank recall candidates, build the session-start summary (ADR 0018). Writes go through `state_io` with the vault as anchor, so a linked note or MOC raises `StateWriteRefused`, and a linked or undecodable file is skipped when reading. A vault directory that resolves outside the repo (the nearest directory up holding a `.git` entry) is refused for writes and reads as empty, unless the user-level `knowledge.allow_external_vault` says otherwise; `outside_repo_notice` is the line session start prints then (ADR 0102). |
| `roles.py` | Role profiles for long-lived role sessions (ADR 0118): `load(cwd, source=)` reads the card `<roles.dir>/<name>.md` of a session started with `AGENTIC_FORGE_ROLE=<name>` (name `[a-z0-9][a-z0-9-]{0,39}`; `roles.dir` defaults to `.agentic-forge/roles`) from the **main checkout** (`diagnostics.main_repo_root`), so every linked worktree sees one card, and shows every path absolute. The directory, the card and every path it points at (`ledger`, `also_read`, `compact_keep`) must resolve inside it, unless a user-level absolute `roles.dir` makes the card the user's own. The card is a regular UTF-8 file under 64 KiB and never a link; every path is checked as written (`[A-Za-z0-9._/@+-]`, no `.`/`..` segment) and refused, never cleaned; sizes are UTF-16 code units; its body is cut at 6,000 characters after the frontmatter is parsed. Optional frontmatter only narrows the routing note (`main_thread_skills`, `skills_allow`, `skills_deny`) or points (`ledger`, `ledger_inline`, `also_read`, `handoff`, `compact_keep`, `inject`, `consent_scope: sitting`), and its `applies_to` lists the directories the card is injected in, matched strictly (the cwd's real path at or beneath an entry taken as written, case-sensitive, at most 32, never stat'ed): outside them `load` returns no card, a header and a notice, and a key with no usable directory, unreadable frontmatter mentioning `appl(?:y|ies|ied)[\s_.-]{0,3}to` in any case, or a card naming it other than as exactly one top-level key (every occurrence in the frontmatter, and body lines it starts, count; `_key_count`, linear), fails closed (a non-absolute cwd is outside; a leading BOM and blank lines are skipped before the frontmatter) (amendment of 2026-12-24); without PyYAML a strict reader takes the few shapes a card uses. A board pointer is `board:<topic>/<key>` or `board:<topic>#<key>` (a topic with `:` or `/`), shown, never read. Never raises: every problem is a notice, and a role left unset while cards exist is one too (with the user's own cards, only in the directories a user-level `roles.applies_to` lists, when it lists any). `render(loaded, source=, budget=)` is the block the session-start hook injects, under a fixed first line with the card's UTC modification time, the body fenced between nonce-marked `BEGIN`/`END` lines, fitted to a character budget; a repository card points only under `.agentic-forge/` and inlines only from `.agentic-forge/roles/` or `ledgers/`, and trust follows the configured user-level directory (outside the checkout as written and resolved); a link on the way to a repository card's roles directory or at `.agentic-forge`, `roles` or `ledgers` refuses the card; `compact_instructions` is what the pre-compact hook prints (a repository card's `compact_keep` only as a pointer); `without_role` strips the variable from a `claude` the plugin starts. Hook-reachable (Python 3.9). |
| `guardrails.py` | L4 guardrail logic: dangerous-command deny-list, test-gate command choice and the directory a commit acts on (`commit_dir`: an allowlisted `cd`/`git -C` line, the start directory's own work tree only, ADR 0111), the gate's tool resolution and environment (`bin_dirs`: project-local bins git tracks nothing in, read once per run; no credential-named variables; the program by absolute path, ADR 0115), secret redaction + audit record, subagent-budget counter (ADR 0019). |
| `role_scope.py` | L4 role scope (ADR 0106): `respond(payload)` returns the decision and the hook's JSON for a `PreToolUse` call by the calling subagent's namespaced `agent_type` (`agentic-forge:reviewer`, `:security-engineer`, `:grader`, `:architect`; any other caller, the main session included, is allowed silently; `decide` is the decision alone). Per-role tool allowlists equal to the roles' `tools:` lines, `architect`'s Write held to Markdown design documents under `docs/` of the session's working tree (`.md`, no hidden segment, no agent instruction or skill file) or, outside `docs/`, to `tech-design.md` or a decision record's name in an existing, safely named feature folder, its `adr`/`adrs`/`decisions` directory, or an ADR series directory (`_feature_home`/`_design_name`, over `artifact_home`'s predicates, one listing per directory), with the `.git`/settings/plugin-config blocklist under it. For the two review lenses, Bash only for one read-only git command (`parse_git`/`git_problem`: no shell syntax, backslash or unquoted expansion character, `git` first, globals one `-C <session-repo worktree>` without `~` / `--no-pager`, a read-only subcommand, no option that writes a file, runs a configured program or leaves the repository), answered with `allow` and an `updatedInput` holding `hardened_command`: the checked words, each single-quoted, behind `env -u` of the git variables (`UNSET_ENV`) and `GIT_NO_LAZY_FETCH=1`, `-c` hardening, `--no-pager` and, on git 2.41+ (`git_supports_attr_source`, one `git --version` per call), `--attr-source=<empty tree>`, with `--no-ext-diff`/`--no-textconv` per subcommand (`HARDENING_FLAGS`). The refusal names the role's scope and that tools are the orchestrator's to run, with any echoed word redacted. Hook-reachable, Python 3.9. |
| `gate_scope.py` | L4 commit-gate narrowing (ADR 0101): a strict matcher for simple `git add`/`commit`/`push` commands, git reads of what they change, and `narrow`, which leaves `choose_gate`'s gate as it is, skips it, or gives ruff the changed files. Anything uncertain leaves it as it is. |
| `ops.py` | Stage-4 ops assessment behind provider-agnostic `PipelineSource`/`AlertSource` seams: `rollout_health`, `triage_alerts`, `deploy_status`, `classify_incident` (sev1–4) (ADR 0021). `SourceUnavailable` is what a seam raises instead of `[]`; `deploy_status` carries `unavailable` and the `unknown` health — never "healthy" from no data (ADR 0094). `UnavailablePipeline` is a configured source that cannot answer and says why — distinct from an empty in-memory one (ADR 0095). |
| `release.py` | Stage-4 release core: classify conventional commits → semver bump + Keep-a-Changelog grouping; thin `commits_since` git seam (ADR 0021). |
| `schedule.py` | Stage-7 scheduled-job registry + pure `due_jobs` due-logic + last-run state I/O (ADR 0024). |
| `observability.py` | Stage-7 audit-log digest: parse the logging hook's JSONL → per-tool/session counts + report (ADR 0024); size-bounded rotation of the audit log **and** `diagnostics.jsonl` at session start, archives kept (ADR 0080/0081/0094). |
| `connectors.py` | Real provider connectors behind the `ops` seams: `GhPipelineSource`, `GrafanaAlertSource` — pure parsers + thin fetch seams (ADR 0025). `gh run list` is bounded (60 s); a failed, timed-out or non-JSON fetch raises `ops.SourceUnavailable` (ADR 0094). `slug_from_remote_url`/`remote_slug` resolve `owner/name` from a checkout's `origin`; `pipeline_source` takes a path *or* a slug and is `UnavailablePipeline` when `gh` is present without a GitHub remote (ADR 0095). |
| `skill_contract.py` | Guards on skill bodies: each artifact skill documents its handoff schema's required fields (`handoff_contract_problems`, ADR 0032), and each spine phase references the knowledge-recall step (`recall_problems`, ADR 0033). |
| `planning.py` | Pure dependency batching of plan tasks into topological levels (`plan_batches`) for parallel `develop` (ADR 0034). |
| `diagnostics.py` | Opt-in self-diagnostics channel: collect the plugin's *own* errors/denials/anomalies into a redacted, gitignored `diagnostics.jsonl` + pure `digest`/`render` (ADR 0039). Contrast `observability.py` (usage) — this is what went *wrong*. `hook_crash` records a hook's own crash regardless of the opt-in and announces it once per session (`failed_closed=True` says the call was refused instead, for the role-scope hook, ADR 0106); `hook_notice` is the one JSON shape a hook's warning takes (`systemMessage` + `additionalContext`) (ADR 0094). `scan_reviews` reads review rounds from `docs/sdlc/**` and from beside a feature document in the repository's own feature folders (`review_paths`, over `artifact_home`'s bounded walk). `write_state`/`append_state` are how state is written; `existing_state_file` never returns a path that crosses a symlink (ADR 0102), and `current_state_file` is the same with no legacy fallback, for what a repo must not be able to supply; `user_state_root` ignores `state.in_repo`, for what must not sit in a repo (ADR 0103). |
| `state_io.py` | Plugin state I/O that never follows a symlink: `write_text`/`write_bytes` (temp file + `os.replace`), `append_text` (`O_NOFOLLOW`, regular files only), both refusing a symlink below the caller's anchor, or the wrong type at the name or a parent, with `StateWriteRefused`, an `OSError`; `refuse_unsafe` is that check alone and `readable` is the same test for readers. Stdlib only (ADR 0102). |
| `settings.py` | One resolver for the plugin's knobs over a layered precedence (built-in < user `~/.agentic-forge/config.json` < repo `.agentic-forge/config.json` < env); (reviewer exceptions: ADR 0100; `state.in_repo` and `knowledge.allow_external_vault` are user-level only: ADR 0102; so is `pr_watcher`, of which a repo can only switch off `enabled`, `auto_merge` and `auto_watch`: ADR 0103); `resolve()` never raises, validates against `config.schema.json` (ADR 0041/0049); a dropped config is carried as `Settings.warnings` and announced once per session by SessionStart (ADR 0094). |
| `models.py` | Model tiering: resolve which model a component runs on (cheaper tiers for simpler work), opt-in via `settings.models` and gate-validated, mapping the validated tier to each agent's `model:` frontmatter (ADR 0043/0046). |
| `external_review.py` | External-reviewer seam: run a third-party reviewer CLI (codex) as an independent lens — pure `build_prompt`/`parse_review` + a thin subprocess seam that never raises (ADR 0042); `review_outcome` names why a review was skipped (no reviewer to ask) or failed (it was there and produced no review), and opt-in isolation fails rather than falling back (ADR 0100); the prompt goes on stdin and the call works from any cwd. |
| `pr_watch.py` | PR-watcher core: parse a GitHub PR's review state, drive the bounded fix loop over `gh`/`git`/fix seams, and gate the merge (`merge_readiness` — not draft, checks green, no unresolved threads, mergeable). Never force-pushes; merges only via an opt-in seam (ADR 0044/0045, autonomous mode 0063). A thread whose fixer session never ran is `undetermined`: nothing posted, retried next poll; `fixer_timeout` bounds one attempt under the watch budget; `reply_never_ran` recognises CLI/limit error text (ADR 0094). |
| `pr_review.py` | Builds a GitHub pull-request review from a reviewer's findings, for `af.py pr-review`; pure, stdlib only, hook-reachable (Python 3.9). `parse_findings` validates the review-finding shape (severity, issue/description, suggestion/fix, optional location and evidence; at most 200; a location left out, null or blank is a body-only finding about the PR as a whole, kept as `""`) and derives the verdict when none is given, refusing an `approve` over a blocker or major. `commentable_lines` reads a unified diff by its hunk counts for the RIGHT-side line numbers GitHub accepts an inline comment on (added and context lines, renamed files by their new name, none for a deletion). `build_review` places a finding whose `file:line` or `file:start-end` is on those lines inline and every other one in the body with the reason, pins `commit_id`, and caps each comment (8,000) and the body (60,000), saying how many findings it left out. `neutralise_mentions` puts a zero-width space after every `@` not right after an ASCII letter or digit, code included, turns `&#64;`/`&#x40;`/`&commat;` into the same, and escapes a `<` that starts a line. `review_event` maps the verdict and `--event` to COMMENT / REQUEST_CHANGES / APPROVE: an `approve` is a COMMENT unless APPROVE is asked for, and on one's own PR either is a COMMENT, as GitHub refuses them. `holds_by_thread` says when that downgrade hides a `changes` verdict (one's own PR, `--event request-changes`); `build_review(hold=True)` then also posts every body finding as an inline comment, so the unresolved thread holds the merge. The comment is anchored on the nearest added or context line of its file; for a deleted file on its nearest removed line (`side: LEFT`, old number); else on the diff's first added line, else its first context line, else its first removed line (LEFT). It opens with its real location and says the line it sits on is not the finding's. It warns when the diff has no line to anchor on (ADR 0110, amendment). The diff reader also records renames, so a finding citing a renamed file's old path resolves to the new one. `reviewable_problem` refuses a closed or merged PR and a head that is not the reviewed commit. |
| `doc_delivery.py` | Document-phase delivery isolation: deterministic naming + argv for the shared feature worktree, branch, commit, push and PR (one worktree and one PR **per feature**, not per phase — otherwise the next phase cannot read what this one wrote). Slug validated, never force-pushes (ADR 0070). `proceed_plan` commits without pushing when the repo has no remote and pushes without a PR when `gh` is absent, saying so in the delivery line (ADR 0094). |
| `pr_hook.py` | PR-created detection for the PostToolUse hook: command-position match on `gh pr create` plus the printed PR URL, producing the notice of who can do what next (ADR 0063). |
| `ralph.py` | Bounded autonomous Ralph-loop core: the pure iteration state + continue/done/exhausted/stalled decision over injected run/done/progress seams; the live wiring is `dev/ralph.py` (ADR 0048). An unlaunchable `--done-cmd` or a non-git repo is an error (`DoneCommandError`/`RepoStateError`), not "not done"/"stalled" (ADR 0094). |
| `diag_bundle.py` | Diagnostics bundle packager: pure `plan_bundle` (redacted file manifest: logs, env, plugin/config metadata) + `filter_by_window` / `default_output_path` + a thin `build_bundle` zip seam — a consistent, shareable production-diagnostics artifact (last N days, default 7 → `~/Downloads`); shipped as the off-listing `diagnostics-bundle` skill (ADR 0052/0053). |

Everything here is dependency-light (pyyaml, jsonschema) and unit-tested. Skill scripts and
hooks import from this package.

## Tier-0 validator (`dev/validate.py`)

A CLI that walks `plugin/skills/*` and `plugin/agents/*.md` and runs `validation.py`. For
each skill it checks: directory/name rules, required non-empty `description` (≤1024), body
≤500 lines, that local (`references/`/`assets/`/`scripts/`) **and cross-tree (`](../...)`) links
resolve**, and that a valid `evals/evals.json` (with `component.type: skill`) exists. Each agent is
gated the same way: a sibling contract at `plugin/agents/evals/<name>.evals.json` with
`component.type: agent` is required. Errors fail the gate (exit 1); warnings (e.g. unknown
frontmatter field) never fail. Standard fields and documented Claude Code extension fields are both
recognized; anything else warns as a possible typo. It also runs the two **skill-body contract
guards** (`skill_contract`, ADR 0032/0033) over the present skills — documented handoff fields +
the spine recall step — so a single `validate.py` run enforces them (they also block via pytest).
It fails on **inline Python**, or a shipped script run without `-E`, in any `.md` under `skills/`, `patterns/` or
`agents/` (`validate_no_inline_python`, ADR 0104): `python -c` takes the working directory's modules first, and
`PYTHONPATH` reaches the interpreter before a script's first line, so what a skill needs from the library is a narrow
command in `plugin/bin/af.py`, run as `python3 -E`.
When the repository has `.claude-plugin/marketplace.json`, it also fails unless the marketplace's entry for the plugin
carries the version in `plugin.json` (`validate_marketplace`, ADR 0108): a release bumps both, and 2026.11.8 shipped
with the marketplace one release behind.
In this repository (the docs marker present) it also fails unless `plugin.json` declares the supported Claude Code
floor as `"engines": {"claude-code": ">=X.Y.Z"}` with `X.Y.Z` at least 2.1.323, the first version that reads the key
(`validate_engines`, ADR 0119). The floor moves up at each release, so a check keeps it from disappearing in an
edit; a pytest test holds README.md and docs/configuration.md to the same version.

Coverage and types are part of Tier 0 too, enforced in CI: `pytest --cov=agentic_forge
--cov-fail-under=80`, `ruff`, and `mypy` (see [ci.yml](../../.github/workflows/ci.yml)).

Run it:

```bash
python dev/validate.py            # validates ./plugin
python dev/validate.py <path>     # validates a specific plugin dir
```

## Eval harness (hybrid on skill-creator)

agentic-forge does not run or grade LLM evals itself — the official `skill-creator` loop
does that (isolated subagent runs, assertion grading to `grading.json`, timing capture).
The meta-core adds the **policy layer**:

- `benchmark.summarize(with_skill, without_skill, with_skill_timing=…, without_skill_timing=…)`
  turns `grading.json` (and optional per-run timing) lists into the aggregate `benchmark.json`
  shape, including the with/without pass-rate delta and the time overhead delta.
- `gate.tier2_quality(benchmark, thresholds)` passes only when the pass-rate **lower
  bound** `mean − stddev` over the required number of runs meets `min_pass_rate`, the with/without
  A-B lift meets `min_lift`, and the time and token overheads stay within `max_overhead_seconds` /
  `max_overhead_tokens`. Gating on the lower bound absorbs LLM run-to-run noise. *(The runners
  always capture per-run wall-clock timing; the skill runner's opt-in `--baseline` (ADR 0036)
  reruns each case without the skill to populate the with/without delta, and the transports report
  token usage via `RunOutput` (ADR 0038), so the `min_lift` / `max_overhead_seconds` /
  `max_overhead_tokens` branches are all live. Version-over-version A-B is also live now (ADR 0047):
  `gate.version_regression` compares a run against a stored `benchmark` history record and FAILs on a
  `max_regression` drop, wired into both runners via `--record` / `--benchmark-history`. Pass-rate is
  the always-on Tier-2 gate.)*
- `gate.trigger_metrics(...)` + `gate.tier1_trigger(...)` score auto-loading: recall over
  should-trigger prompts, specificity over should-not-trigger prompts.

See [../../plugin/eval/README.md](../../plugin/eval/README.md) for the full division of
labour and flow.

## The contract: single-file `evals.json` superset

Each component ships exactly one `evals/evals.json`, a **superset** of the skill-creator
format (`schemas/evals.schema.json`):

- `skill_name`, `evals[]` (`id`, `prompt`, `expected_output`, `files`, `assertions[]` as
  strings) — read by skill-creator.
- `component` (`id`, `type`, `purpose`), `thresholds` (tier1/tier2/tier3), `triggers`
  (should/should-not) — read by agentic-forge; ignored by skill-creator.

One file, two consumers. The schema requires the superset keys and rejects malformed
contracts, so Tier-0 enforces "evals exist and are well-formed" before any body is judged.

## `skill-factory` (the meta-skill)

A **maintainer skill** (ADR 0105): it lives at `.claude/skills/skill-factory/` in this
repository and does not ship. Claude Code loads a project's `.claude/skills/` for every session
whose working directory is the repository (worktrees included), so a maintainer has it,
model-invocable, under the bare name `skill-factory`; a user's project never sees it — its
paths (`plugin/skills/<name>/`, `plugin/agents/`, `plugin/schemas/`) only resolve here, and its
description no longer takes a share of the listing budget common to every plugin. Its gate is
unchanged: Tier-0 validates it (`dev/validate.py` → `validate_maintainer_skills`, not counted in
the budget); Tier-1 measures it against the listing a maintainer sees, the plugin's on-listing
skills plus the maintainer skills (`dev/run_tier1_evals.py` includes `.claude/skills` by
default); Tier-2 resolves it after the plugin and runs it directly. Its eval stand stays at
`plugin/eval/fixtures/skill-factory/`, because a contract's `files` resolve against the plugin
and its cases seed the real `plugin/schemas/evals.schema.json` beside the stand. Tier-1b does not
measure it: the activation stand loads the plugin into a fresh repo, where the skill does not
exist.

A router-pattern skill: a lean `SKILL.md` (well under the 500-line cap) plus references per component type
(`skill.md`, with the pruning tests a body is held to (ADR 0117); `agent.md`, `script.md`) and the `eval-loop.md` guide, with templates in
`assets/`. It encodes the standing process — **contract → evals → implementation → gate** —
and refuses to write a component body before its `evals/evals.json` exists. v1 builds
skills, subagents, and Python scripts.

Its own `evals/evals.json` is hand-written (the bootstrap exception — every other component
gets its evals via `skill-factory`). It declares the standard Tier-1/Tier-2 thresholds and
is gated like any skill once the skill-creator loop is run against it; today it is enforced
at Tier 0, and the plugin-integrity test dogfoods that the whole plugin — and the maintainer
skills — pass their own Tier-0 gate.

## CI

- `ci.yml` runs the Tier-0 gate on every push/PR: `validate`, `pytest`, `ruff`, `mypy`, on Python 3.11 and again
  on 3.15 inside the one required job, with tools installed from the pinned `constraints/ci.txt` (ADR 0107) — plus
  `hooks-py39`, which compiles, imports and smoke-runs every hook under **Python 3.9** with nothing
  installed (`dev/hook_smoke.py`): the floor a stock macOS `python3` gives the field, tested rather
  than assumed, because a hook that cannot start fails open and silent (ADR 0094).
- `eval.yml` runs three jobs (ADR 0083): `wiring` on every trigger; `trigger` — Tier-1 routing —
  on the **weekly cron**, on dispatch and on the `eval` label, failing when the token is missing
  (ADR 0082); `quality` — Tier-2 + Tier-3 — on demand only. The dispatch input `tiers` (`all` /
  `trigger-only` / `builtins-condition` / `activation`) maps each value to exactly one path, by
  positive list; `activation` runs Tier-1b gated at pooled ≥ 0.80 (ADR 0093), and the job summary
  names the step that ran. Model-backed steps use a Claude **subscription** token
  (`CLAUDE_CODE_OAUTH_TOKEN`) via the `claude` CLI and deliberately leave `ANTHROPIC_API_KEY`
  unset (it would override the subscription); skills are run by `dev/run_skill_evals.py`
  (ADR 0017), and the optional `--runner api` path uses `ANTHROPIC_API_KEY`. `scheduled.yml` is a
  wiring smoke for the scheduled entry point. Expensive LLM evals stay off the always-on path.

## How to extend

Use `skill-factory`: start a Claude Code session in this repository (or a worktree of it) and
describe the component — `skill-factory` is a project skill there, so it auto-loads with no
`--plugin-dir`, and writes the contract and evals first, before you implement and run the gate
(see [handoff-to-cli.md](../handoff-to-cli.md) §4). Load the plugin too (`claude --plugin-dir
plugin`) only when you want the session to use the plugin's own skills and hooks from the tree.
The plugin-integrity test guarantees nothing merges that breaks Tier-0.
