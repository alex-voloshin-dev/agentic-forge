# ADR 0118 — Role profiles for long-lived role sessions

Status: Accepted (implemented; Tier-1b with a role not yet run)
Date: 2026-12-05

## Context

Two fleets run Claude Code (and Codex) sessions that live for days or weeks, each holding one role. f4ai has 13 windows;
Origin25 has 12 seats (thread e95893d4, field answers #454 and #457). Both GMs report the same things:

- **Where the role lives.** The role text is in their own repository: f4ai keeps a role card of about 2 KB plus a task
  ledger under 6,000 characters; Origin25 keeps a short versioned role card. Both re-read the card, the adopted
  decisions and the handoff at a unit change, at compaction and at restart.
- **What breaks.** Nothing role-specific comes back after compaction, so f4ai wrote its own hook for it. Compaction
  loses the exact rule wording, agreements from the last hour that were not written to disk, and the schemas of
  deferred tools. The main quality cost is stale assumptions.
- **Our routing note gets in the way.** Its "invoke the matching skill rather than doing the work directly"
  contradicts role rules. f4ai's GM, for one, runs no skill in its main thread. Every role window carries a
  counter-rule against our note.
- **What they ask for.** A SessionStart injection keyed by role, which also fires after compaction. The role text
  stays in the user's repository. The fields are scope and non-scope with the owning role, allowed and forbidden
  skills, the standing loop, escalation targets, and a size cap.
- **What they don't want.** A manual-only skill: it is needed exactly when the session has forgotten it exists. Nor a
  copy of the skill catalogue, or timers set by the plugin. Advisory routing, with local roles defining their own
  gates.
- **Mail does not wake a session.** A message does not start a turn in an idle hook-only window (kommutator
  maintainer, #459). A self-sustaining role session must re-arm its own wake-up each turn.

ADR 0110 declined a built-in manager role, a fleet CLI and a fleet-status skill. This ADR adds none of them. It adds a
general mechanism for roles the user defines.

## Decision

1. **The session names its role at launch** with `AGENTIC_FORGE_ROLE=<name>`, set in the environment Claude Code
   starts with.
   - Per process, so every window can differ.
   - Vendor-neutral: no hub name or status is read.
   - With no role set, behaviour is unchanged.
   - A name is `[a-z0-9][a-z0-9-]{0,39}`; anything else is ignored with a notice.
2. **The role card lives in the user's repository** at `.agentic-forge/roles/<name>.md`. `roles.dir` in
   `.agentic-forge/config.json` can move that directory. It must stay inside the repository.
   - **The body** is free Markdown: who I am, what I own, what is not mine and whose it is, hard rules, and whom I go
     to.
   - **Optional frontmatter:**
     - `main_thread_skills: false`: skills run only in a subagent;
     - `skills_allow: [...]`;
     - `skills_deny: [...]`;
     - `ledger: <repo path>`;
     - `handoff: <free text pointer>`, for example a board key.
   - **The card can only narrow.** It can restrict which skills the routing note names. It never grants a permission,
     a tool or a hook behaviour. This is the same rule as repo config, which "may only switch things off".
3. **The SessionStart hook injects the card at every start: startup, resume, clear and compact.** Compaction is the
   case that matters. The injection comes after the routing note:
   - a header: `Role: <name>`, and where the card comes from (`<repo path>`, provided by this repository);
   - the card body, capped at 4,000 characters. A longer card is cut, with a notice naming the cap;
   - if `ledger` is set, a pointer and an instruction: "read it now, before acting". The ledger is not inlined, so the
     per-start cost stays bounded.
   - **A re-anchor line:** "After a compaction, a restart or a change of work unit: re-read this card, your ledger
     and the latest handoff, compare them with a live artifact (the PR, the board key, the file) before you act, and
     write facts agreed this turn to disk before the turn ends."
4. **The routing note follows the role.**
   - **`main_thread_skills: false`:** the sentence "invoke that skill rather than doing the work directly" becomes "in
     this role, run a matching skill in a subagent, not in the main thread".
   - **`skills_allow`:** the note names only those skills.
   - **`skills_deny`:** the note adds "this role never runs: …".
   - This is advisory, as the field asked. Nothing blocks a skill.
5. **Safety.**
   - The card is read the way the vault is: inside the repository only, no symlink outside it, a regular file, a size
     cap, and fail-soft. An unreadable card gives a notice, never a crash.
   - It is repository text, with the same trust as the repository's CLAUDE.md, and the injection says so.
   - The role name never builds a path outside `roles.dir`.
6. **`patterns/fleet-coordination.md` gains a "Role sessions" section:**
   - the card template;
   - ledger discipline: few active rows, a ranked next list, a self-check stamp;
   - the recovery procedure. Store the hub session id together with the last fully handled sequence. Same id: replay
     after the cursor. New id: walk the new mailbox from zero and reconcile open commitments with their owners;
   - "nobody waits silently";
   - the wake caveat: re-arm your own wake-up every turn, because mail does not start a turn.

## Not in this decision

- A Stop hook that enforces the loop or the ledger stamp. f4ai runs its own, and a plugin one needs field data first.
- Role-specific skills in the listing, role subagents, timers, or any hub-specific binding.
- Enforcing `skills_deny`. Routing stays advisory. A role that needs a hard block uses Claude Code permissions.

## Evals

- **Tier-0 tests.** No role set leaves today's context unchanged. The card is injected on startup and on compact. The
  cap and its notice. The frontmatter narrowing of the routing note. Invalid names and paths are refused. Symlink and
  outside-repo cards are refused. A missing card gives a notice. Python 3.9 hook compatibility (`hook_smoke`).
- **Tier-1b**, unchanged when no role is set. One run with `AGENTIC_FORGE_ROLE` set to a fixture role card with
  `main_thread_skills: false` records how often the main thread still invokes a skill. That is a measurement, not a
  gate, until a baseline exists.
- **Field check.** f4ai and Origin25 run it in one window each and report what came back after a compaction.

## Consequences

- A role window gets its role back after every compaction, with no hook of its own, and the routing note stops
  contradicting it.
- The cost is the card, up to 4,000 characters, at each start and compaction, and only in windows that set a role.
- No change at all for users who set no role.

## Implementation (2026-12-05)

Built as decided: `plugin/lib/agentic_forge/roles.py` reads and renders the card, and
`plugin/hooks/scripts/session_start.py` composes it. The SessionStart entry in `hooks.json` has no
matcher, so the card comes back on every source. What the draft left open, and the three places where
the implementation says more than the draft did:

- **"Inside the repository"** is the vault's boundary, `vault.repo_boundary` (renamed from the private
  `_boundary`): the nearest directory up from the session's working directory that holds `.git`. Paths
  in the card and in `roles.dir` are relative to the session's working directory, the same base as
  `.agentic-forge/config.json` and the vault. When the session starts at the repository root, which is
  the usual case, the two are the same.
- **Links (said more precisely than the draft).** The draft said "no symlink outside it". A card, or the
  roles directory, that is a link resolving **inside** the repository is read, because a versioned card
  (`reviewer.md -> reviewer-v3.md`) is a field shape. A link that resolves outside is refused. Vault
  notes are stricter: every link there is skipped. The card is opened at its real path with
  `O_NOFOLLOW | O_NONBLOCK` and must be a regular file.
- **Frontmatter without PyYAML (added).** Hooks run under a bare `python3`, and the 3.9 interpreter the
  hook smoke uses has no PyYAML. With only the repository's parser, every narrowing in Decision 4 would
  have been dropped on exactly that interpreter, with a notice. So when PyYAML is missing,
  `roles._parse_simple` reads the shapes a card uses: `key: value`, `[a, b]`, `- item` lists, YAML 1.1
  booleans, quotes and `#` comments. Anything else is reported as unread, never guessed. A test holds
  both readers to the documented example card.
- **Caps.** The card file must be at most 64 KiB, or it is not read at all. The body is cut at 4,000
  characters, with a line naming the cap. `handoff` is one line of at most 200 characters, cut with a
  notice. `roles.dir` and `ledger` must be relative paths of at most 200 characters, with no `~`. Control
  and bidi characters are dropped from the body.
- **Notices.** Each is said once per session, through the same `diagnostics.once_per_session` channel as
  the other SessionStart notices: an invalid name (never echoed), a `roles.dir` that is bad or outside
  (never echoed), a missing or unreadable card, ignored frontmatter, a field of the wrong shape, and
  unknown skill names. The role block itself is injected every time, and that includes `ledger not
  found: <path>` and the cut line.
- **The routing note (said more precisely than the draft).** Skills are named with their namespace,
  `` `agentic-forge:<name>` ``, because a bare `code-review` is also a Claude Code built-in. Names are
  checked against the plugin's `skills/` folders, and an unknown one is dropped with a notice.
  `skills_deny` is subtracted from `skills_allow`. An allow list left empty makes the note say "This
  role runs no agentic-forge skill." The delegation sentence stays in every case. With
  `routing_note.enabled` off, the card is still injected, because that switch covers the note only.
- **Tier-1b.** `dev/run_activation_evals.py --runner claude --env AGENTIC_FORGE_ROLE=coordinator`
  seeds `plugin/eval/fixtures/roles/coordinator.md` (`main_thread_skills: false`) into each fixture
  workspace. A role with no fixture card, or a run with `--empty-workdir`, stops before any session
  starts. **This measures less than the Evals section asks.** The activation scorer counts a `Skill`
  call anywhere in the transcript, and it does not separate the main thread from a subagent. The
  main-thread split, read from the `parent_tool_use_id` of the stream, is a follow-up. The run has not
  been made.
