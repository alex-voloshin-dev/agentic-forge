# Layer 3 — Knowledge base

Status: **Built** ([ADR 0018](decisions/0018-l3-knowledge-base.md)). The plugin deploys and
maintains an Obsidian-format knowledge vault in the target repo, reads it to enrich context via a
recall/capture skill, and injects its map at session start through the plugin's first hook.

The vault is durable project knowledge that does **not** belong in code or git history: the *why*
behind a decision, prior art, gotchas, "how we think about X." Obsidian-format so a human can
browse and edit it in Obsidian and on GitHub.

## The vault

Lives at `docs/knowledge/` in the target repo:

- **Notes** — atomic, one idea each; kebab-case `.md` with YAML frontmatter (`title` / `type:
  note` / `tags`) and a body using `[[wikilinks]]`.
- **Maps-of-content (MOCs)** — `type: moc` index notes that link related notes by theme.
- **Root map** — the entry point: `MOC.md` (what `scaffold` writes), else `INDEX.md`, `Home.md`
  or `README.md`, in that order, at the vault root itself and in any case. `README.md` is
  otherwise the vault's meta-doc, not a note, so it is the map only when none of the others is
  there, and nothing writes to it. A capture (or `vault-scaffold`) into a vault whose map is its
  README therefore scaffolds `MOC.md`, and seeds it with every `[[wikilink]]` the README holds
  (bar one to the MOC itself): the new MOC takes over as the map with the same reach, README.md
  goes back to being the meta-doc, and every note the README made reachable stays reachable, so
  the vault validates as it did. Copying the links, rather than keeping README loaded as a note
  linked from the MOC, keeps one rule for README (a map only when it is the only one) and writes
  nothing to it. `index` and `home`, like `moc` and `readme`, are refused as a captured note's
  name. The README that `scaffold` writes names the root map in use.
- **Folders** — notes may sit in folders, at any depth, as in Obsidian (`decisions/`,
  `learnings/`, ...). A note's name is its file stem wherever it sits, so `[[name]]` /
  `[[name|alias]]` resolves to `name.md` in any folder (case-insensitively); `[[folder/name]]` and
  `[[name.md]]`, which Obsidian also writes, resolve by the last part.

### How the vault is read

Since ADR 0109 the vault is read from every folder, not only its top level.

`load_vault` walks the vault breadth first, each folder's entries in name order (the entry cap
below can stop partway through a folder, and which of its entries were looked at by then is the
filesystem's listing order). It skips any
entry whose name starts with `.` (`.obsidian`, `.git`, `.trash`), any folder whose name starts
with `_` (Obsidian's convention for `_templates`, `_attachments`: a template's placeholders and
links are not knowledge), every `README.md` in a folder, and every symlink, file or folder. A link
is never followed, so the walk cannot leave the vault, loop, or read a note twice; a linked file
in the vault was already skipped before folders were read (ADR 0102).

The vault is read on every session start in a repo nobody vetted, so the walk is bounded. It
reads at most **5,000** notes, enters folders at most **8** deep, looks at most at **20,000**
directory entries of any kind, and reads at most **32 MiB** of note files (each at most 2 MiB, as
before, and never read past that even if it grew after it was measured). The 32 MiB is charged
with each file's size **before** it is read, for every file read, the README map included, whether
it then decodes and parses or not, so frontmatter and undecodable files cost what they cost.
Frontmatter is parsed as YAML only when its block closes within **64 KiB**; past that the note is
read as having none (real frontmatter is a few lines, and pure-Python YAML on megabytes is where
the time would go). Past a cap the load keeps what it reached, shallowest first, and stops. The
depth cap counts only for a folder past it that holds something (one entry looked at). When a cap
was hit, `validate_vault` reports that the vault is larger than one load reads and **does not
check links or orphans**: a link to a note past the cap would read as broken, and a note only it
links to as an orphan. Measured on generated vaults in 20 folders: 382
notes load in about 0.2 s, 2,000 in about 1-1.2 s with PyYAML installed (parsing frontmatter is
most of it; the walk itself is a few milliseconds) and 0.4 s without it, and 5,000, the cap, in
about 3 s: inside the SessionStart hook's 15 s timeout, past which the hook would fail open. A
hostile vault of 200 files of nearly 2 MiB of frontmatter loads in about 0.3 s (16 read, then the
byte budget stops it), and one of 200 undecodable 2 MiB files in a few tens of milliseconds.

**Two notes of one name** (case aside) in two folders: the one nearer the vault root is the note,
then the one whose path sorts lower, so a note at the root always wins and the result does not
depend on the filesystem's order. The other is not read, and `validate_vault` reports it as
`<name>: duplicate note name, <path> is not read because <path> is`. A file that cannot be read
does not shadow a readable one of its name.

**Capture** writes a new note at the vault root, since a link names no folder; an existing note of
that name is replaced where it is, in whatever folder, and a themed MOC is found the same way. The
file it replaces is the one the reader reads: the first of that name, case aside, in the same
order (so `X.md` before `x.md` at the root on a case-sensitive filesystem), skipping one that
cannot be read (not UTF-8, or past 2 MiB). With no readable one, a link of that name at the root
is refused rather than passed by, else an unreadable file is replaced in place. The root map it
links from is the vault's own (MOC, INDEX or Home), else the scaffolded `MOC.md`.

## Deterministic core — `lib/agentic_forge/vault.py`

What must be exact and tested: parse/resolve wikilinks, load the note graph, **validate** (broken
links, orphans, duplicate names, missing root map), **scaffold** an empty vault, **add+link** an atomic note (and
create a themed MOC on demand), **rank recall candidates** by token/tag/title overlap, and build
the **session-start summary**. Near-full line+branch coverage (99% when last measured, with
the Tier-0 floor at 80%). The *semantic* last mile — which candidates
matter, how to synthesise, what's worth capturing — is the skill's, exactly as detection
(deterministic) vs application (LLM) is split in by-stack.

## Recall + capture — the `knowledge` skill

On-listing (router) skill, reaching the library through `plugin/bin/af.py` (ADR 0104). **Recall:** detect the vault,
`vault-recall` for candidates, read the
top notes, answer grounded in them citing `[[links]]` (or say the vault is silent — never
invent). **Capture:** distill to atomic notes, `vault-add-note` (writes + links from a MOC; exits 1 rather than write through a linked file or into a vault
that resolves outside the repo, ADR 0102, and the skill reports that the note was not saved: it has no way of writing one by hand;
a new note's title and tags are quoted, and `moc`, `index`, `home` and `readme` are not note names, ADR 0104),
`vault-validate` and fix any broken link/orphan. It reads **our** notes — distinct from
`research` (the outside world). Gated by Tier-1 triggers and a Tier-2 capture-quality contract
(`run_skill_evals.py`).

## Recall in the spine — the session recalls, the roles receive hits

Each spine phase recalls before it produces its artifact
([patterns/knowledge-recall.md](../../plugin/patterns/knowledge-recall.md), ADR 0033). **The
session running the skill does the recall, not the roles it spawns**: a subagent cannot call the
project's MCP tools (the read-only roles are refused every MCP tool by `role_scope`), and only
`software-engineer` and `qa-engineer` have a shell. In a field repository with a project search
server, 20 subagents over 19 hours ran 0 searches, 107 doc greps and 38 whole-file `.md` reads. So
the session uses the project's own search when it has one (a search server the repository
configures in its `.mcp.json`, or a search command or server documented in the repo's `AGENTS.md` /
`CLAUDE.md`; never a user-level cloud connector such as Notion, Google Drive or a web search,
whatever its name), and otherwise `af.py vault-recall`, then passes the top 5-8 hits (a path plus one line on why) in each
`Agent` prompt — never whole files. A role may still `Read` a cited file. The same sentence is in
the spine skills' **Recall first** line and in
[patterns/fan-out-fan-in.md](../../plugin/patterns/fan-out-fan-in.md)'s spawn step. A repo-level
search-command setting and an MCP wildcard in the role tools were considered and not taken: the
first adds configuration the session can already discover, the second widens every read-only role.

## Session-start injection — the first hook

`plugin/hooks/hooks.json` registers a `SessionStart` command hook (auto-discovered at the plugin
root) running `hooks/scripts/session_start.py` via `${CLAUDE_PLUGIN_ROOT}`. The script reads the
payload's `cwd`, builds `vault.session_summary` (root map + highest-degree notes; each name and
title on one line, whitespace collapsed, control and bidi characters dropped, titles cut at 120
characters), and emits it as SessionStart `additionalContext` so a session starts already aware of what the project knows. It
is a no-op without a vault and **never blocks the session** (any error exits 0). All logic lives
in the tested `vault.py`; the hook is thin glue. This establishes the `plugin/hooks/` pattern that
L4 (guardrails) will reuse.

What the hook injects today, in order: the once-per-session notices; the skill-routing note (ADR
0088, switchable with `routing_note.enabled`); the **role block** of a session started with
`AGENTIC_FORGE_ROLE=<name>` (ADR 0118); then the vault map. `roles.py` reads the card from
`<roles.dir>/<name>.md` in the **main checkout** (`diagnostics.main_repo_root`), so every linked
worktree of a role sees one card, and shows every path absolute; the directory, the card and the paths
it points at must resolve inside that checkout, unless the card is the user's own (from a user-level
absolute directory, outside the checkout). The card must be a regular UTF-8 file of at most 64 KiB. The
block opens with a fixed line naming the card and its last modification time (UTC), then the body cut
at 6,000 characters and fenced between nonce-marked `BEGIN`/`END` lines, a ledger pointer (its head
inlined after a compaction only, with `ledger_inline`, and from a repository card only from under
`.agentic-forge/`), `also_read` and handoff pointers, and a
re-anchor line that also says a card, a ledger or a peer message never creates a permission
(`consent_scope: sitting` adds that approvals end with the sitting). The card's frontmatter can only narrow
the routing note (`main_thread_skills`, `skills_allow`, `skills_deny`), and with the note switched off
the card is still injected. Its `applies_to` (ADR 0118, amendment of 2026-12-24) lists the directories
(`/...` or `~/...`) the card is injected in: the real path of the session's `cwd` from the hook payload
must be an entry or lie beneath it, case-sensitively, each entry taken as written and never stat'ed.
Outside them only a one-line header and a notice are injected and nothing of the card is used; present
with no usable directory, in unreadable frontmatter that mentions `applies_to` in any spelling, or when the
card names it other than as exactly one top-level key (counted in the frontmatter, and on body lines it
starts), it fails closed, and a `cwd` that is not absolute is outside. It guards
against a role variable carried into another window, as by one Codex app-server shared by several
threads. A session started as an agent (its payload carries `agent_type`) gets no
role block. The hook has no `source` matcher, so all of this comes back after a compaction, which is the
case role sessions need; `inject: compact` keeps the full card for that case only. A second hook,
`pre_compact.py` on `PreCompact`, prints instructions for the compaction summary when a role is set
(per Claude Code's hook documentation, confirmed live on 2026-12-05). The whole
`additionalContext` stays within 9,500 UTF-16 code units, since Claude Code replaces a hook output over
10,000 with a pointer: the note and the role block's fixed lines are never cut, then the body, then the
ledger copy (whole, or its longest first part that fits, at least 400 units, cut at a line end, or at a
character, and said so), and the vault map takes what is left, trimmed with a pointer. The room of that
pointer line is kept out of the role block's, so a session with a vault still learns it has one. With no role set the context
is byte-identical to what it was before roles, apart from a one-time notice when cards exist.

## Eval model

- **Tier-0:** `validate.py`; `vault.py` and the hook are unit-tested (vault 99% line+branch when last measured).
- **`knowledge` skill:** Tier-1 (trigger recall/specificity ≥ 0.9 on the live listing) and a
  Tier-2 capture-quality contract run by `run_skill_evals.py`.
