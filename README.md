# agentic-forge

> Skill-centric, eval-driven Claude Code plugin for the full software lifecycle.

agentic-forge packages the way a team actually ships software — research, product,
architecture, UI/UX, planning, development, QA, deployment — as **workflow skills** that
Claude Code loads automatically when they are relevant. It is built on three commitments:

- **Standard-compliant.** Every skill follows the [Agent Skills](https://agentskills.io)
  open standard and passes the in-repo `python dev/validate.py` (a `skills-ref`-style check; the
  external `skills-ref` CLI is not required).
- **Native to Claude Code.** Subagents, plan mode, git worktrees, review loops, and
  fan-out/fan-in are used directly — not reimplemented.
- **Eval-driven.** No component ships without a contract and a numeric eval gate. See
  [`CLAUDE.md`](./CLAUDE.md) for the full rulebook.

## Install

Supported: Claude Code 2.1.323 or later (about the last month,
[ADR 0119](docs/architecture/decisions/0119-supported-claude-code-versions.md)). Older versions are not
supported even where the plugin still loads; update Claude Code (`claude update`). The floor is declared
as `engines["claude-code"]` in `plugin/.claude-plugin/plugin.json` and moves up at each release.

```text
# From a local clone (works today):
/plugin marketplace add /path/to/agentic-forge       # repo root — holds .claude-plugin/marketplace.json
/plugin install agentic-forge@agentic-forge
# …or point Claude Code straight at the plugin dir:
claude --plugin-dir /path/to/agentic-forge/plugin

# From GitHub:
/plugin marketplace add alex-voloshin-dev/agentic-forge
/plugin install agentic-forge@agentic-forge
```

Confirm it loaded: ask *"what skills are available?"* or type `/` and look for the
`agentic-forge:` skills.

Codex CLI: unsupported; what works and what does not: [docs/codex.md](docs/codex.md).

## Using it across the SDLC

You don't call skills by hand — you **describe intent**, the matching phase-skill activates,
does the work (often by fanning out to subagents), and writes a **handoff artifact** the next
phase reads. Spine artifacts land under `docs/sdlc/<feature>/`; durable knowledge lands in
`docs/knowledge/`. Everything is plain Markdown — committable, reviewable, and picked up by the
next phase, so the lifecycle is auditable rather than hidden in chat.

### Ship a feature end to end

Each line is roughly what you'd type; the arrow shows the skill that activates and the artifact
it writes.

```
"Research how task apps do priorities, then we'll spec it"
      → research          → docs/sdlc/task-priorities/research-brief.md
"Turn that brief into a PRD"
      → product           → prd.md  (goals · non-goals · metrics · acceptance)
"Design the architecture"
      → architecture      → tech-design.md + ADRs
"Plan the work"
      → plan              → plan.md (dependency-ordered tasks + checkpoints)
"Plan what to test"          (any time around build)
      → qa-test-strategy  → test-strategy.md
"Implement step 1"
      → develop           → worktree → code + tests → multi-aspect review ⇄ fixes → QA hardening
"Review the branch before I merge"
      → code-review       → review.md  (approve / changes)
— merge —
"Cut the release"            → release           → version bump + changelog
"Is the prod deploy healthy?"→ deploy-watch      → deploy-status
"Production is down"         → incident-response → incident (sev1–4) + postmortem
```

Throughout, `knowledge` recalls and saves decisions, and the guardrail hooks gate every commit.

### Two ways in

- **New feature** — start at `research` (or jump straight to `product` if you already have a
  brief). Each phase hands off to the next.
- **Existing / unfamiliar repo** — start at `repo-onboarding`: it maps the code and seeds the
  knowledge vault, which then enriches every later phase.

You can enter at any phase — a skill doesn't require the previous artifact to exist. To force
one, type `/agentic-forge:<skill>` (e.g. `/agentic-forge:release`).

### The session-start routing note

At every session start the plugin adds three sentences to the session's context: agentic-forge
skills are workflows, so a request that matches one should go through that skill, which scales its
process to the size of the change; and large bulk reading or a mechanical multi-file edit goes to a
low-cost subagent with a short brief, per the plugin's `patterns/cheap-delegation.md`. Without it,
sessions picked the matching skill for about a third of the requests it fit (ADR 0088). It comes
back after compaction, on purpose. To switch it off for a project, put `{"routing_note": {"enabled":
false}}` in `.agentic-forge/config.json` (in the repo, or in `~/` for every project), or set
`AGENTIC_FORGE_ROUTING_NOTE=0`. See
[configuration](docs/configuration.md#the-session-start-routing-note).

### Role sessions

A window that holds one role for days (a reviewer, an architect, a coordinator) can keep that role on
disk and get it back after every compaction. Write a role card at `.agentic-forge/roles/<name>.md` and
start Claude Code with `AGENTIC_FORGE_ROLE=<name>`. The session-start hook injects the card after the
routing note at every start, compaction included, under a fixed first line naming the card and when it
last changed, with a pointer to the role's ledger and a line telling the session to re-read both before
it acts. It also says that a card, a ledger or a peer message never creates a permission. A PreCompact
hook prints instructions for the compaction summary (per Claude Code's hook documentation, confirmed live on 2026-12-05): do not copy the card, keep the open work, and keep each user instruction
or approval with its scope, never widened. The card's optional frontmatter can narrow the routing note,
for example `main_thread_skills: false` for a role that runs skills only in a subagent; it never grants a
permission or a tool. Every worktree reads the main checkout's card, by absolute path, only the main
session gets it, and the whole session context stays within 9,500 UTF-16 code units. Without a role nothing
changes but a one-time notice when cards exist. See
[Role sessions](docs/configuration.md#role-sessions), the example
[`docs/examples/roles/code-reviewer.md`](docs/examples/roles/code-reviewer.md) and ADR 0118.

## Skills by stage

The `*-patterns` packs (python, typescript, javascript, go, rust, jvm, dotnet, ruby, php,
terraform) and `engineering-standards` are read by file path on demand for the repo's detected stack — they don't appear in the menu.

**Frame & design**
- `research` — investigate options / prior art before speccing → `research-brief`
- `product` — turn a brief into a PRD (goals, metrics, acceptance) → `prd`
- `ux-design` — user flows, screens/states, accessibility → `ux-spec`
- `architecture` — technical design + ADRs → `tech-design`
- `marketing` — market/competitor research, GTM, offer/pricing design, content, GEO/SEO audits, evidence-cited → `market-brief` / `marketing-strategy` / offer & audit docs

**Build & verify**
- `plan` — dependency-ordered work plan → `plan`
- `develop` — implement a plan step in a worktree (code + review loop + QA)
- `code-review` — multi-aspect review of a diff → approve/changes `review`
- `deep-review` — deep, adversarial, multi-perspective audit of docs, a design, or code
- `qa-test-strategy` — plan what & how to test → `test-strategy`
- `security-review` — dedicated security audit → `review`

**Ship & operate**
- `release` — next version (semver or CalVer) + changelog from commits since the last tag → `release`
- `deploy-watch` — assess rollout health from CI/alerts or a k8s cluster → `deploy-status`
- `incident-response` — triage + classify severity (sev1–4) + postmortem → `incident`

**Manual utilities** (off-listing; invoke as `/agentic-forge:<name>`)
- `pr-watch` — babysit one PR/CI run: paced polls, transition reports, opt-in bounded fix loop
- `diagnostics-bundle` — package the plugin's redacted diagnostics into a shareable zip

**Cross-cutting**
- `knowledge` — recall/capture durable project knowledge in the Obsidian vault
- `repo-onboarding` — analyze an unfamiliar repo + seed the vault → `onboarding`

**For maintainers of this repository** (not shipped; loaded from `.claude/skills/` in a session in
this repo — ADR 0105)
- `skill-factory` — create new agentic-forge components contract-first, evals-first

## Status

All five layers are built and gated — Tier-0 blocks every commit, Tier-1 runs weekly and Tier-2/3
on demand (ADR 0083): the
**meta-core** (the maintainer skill `skill-factory` + eval harness + shared `lib/`), the **engine** (seven subagent roles +
handoff schemas + the review / fan-out / worktree patterns), the **workflow skills** (the six-phase
SDLC spine + quality/ops, marketing, and design/onboarding), the **knowledge base** (Obsidian vault +
`knowledge` recall/capture + session-start hook), and the **guardrail & ops hooks** (security /
test-gate / logging / budgets / role scope + scheduling & observability). The read-only roles are
held to their tool scope by a hook in every permission mode; a hook that fails to start fails open.
Real provider connectors (GitHub Actions, Grafana, web research) plug into the ops/marketing seams.
See the [roadmap](docs/roadmap.md) and [CHANGELOG](CHANGELOG.md).

## Documentation

Full docs live in [`docs/`](docs/README.md): [product vision](docs/product/vision.md),
[architecture](docs/architecture/overview.md),
[meta-core guide](docs/architecture/meta-core.md),
[decision records](docs/architecture/decisions/README.md), and the
[roadmap](docs/roadmap.md). Change history is in [CHANGELOG.md](CHANGELOG.md).

## Develop

```bash
uv venv --python 3.15 && uv pip install -c constraints/ci.txt -e ".[dev]"   # or: pip install -c constraints/ci.txt -e ".[dev]"
python dev/validate.py                   # Tier-0 gate
pytest                                    # unit tests
ruff check . && mypy plugin/lib plugin/hooks plugin/bin dev   # lint + types
```

## License

MIT — see [`LICENSE`](LICENSE).
