---
type: release
feature: agentic-forge-2026.12.1
status: final
version: 2026.12.1
date: 2026-12-05
changelog:
  - "Role sessions (ADR 0118): AGENTIC_FORGE_ROLE=<name> selects a role card under .agentic-forge/roles/; the SessionStart hook injects it on every source, including after a compaction, and the advisory routing note narrows to the card's skills."
  - "New PreCompact hook: with a role set, the compaction summary keeps open work, commitments, and each user instruction or approval with its scope, never widened; it does not copy the card or the ledger."
  - "Repository cards are read under strict rules: absolute paths from the main checkout, pointers only under .agentic-forge/, no link cards or linked role directories, fenced card text, and a 9,500-unit budget for the whole hook output."
  - "patterns/fleet-coordination.md gains Role sessions: the card template, ledger discipline, recovery keyed by the hub session id with both crash points named, and the wake rule."
  - "With no role set, the session context is unchanged apart from a one-time notice when cards exist."
breaking: []
---
# Release 2026.12.1

Role profiles for long-lived role sessions (ADR 0118). The design came from a field review in thread e95893d4. Taking
part: both fleets' general managers (f4ai and Origin25), f4ai's architect, ops, qa and code-reviewer windows, an
Origin25 research seat, and the kommutator maintainer.

## What changed

- **A window can hold a role.** Start Claude Code with `AGENTIC_FORGE_ROLE=<name>`.
  - **The card.** It lives at `.agentic-forge/roles/<name>.md` and is read from the main checkout, so every linked
    worktree uses the same card. `roles.dir` can move it; a user-level `roles.dir` outside the repository makes the
    card the user's own.
  - **The SessionStart hook injects it on every source:** startup, resume, clear and compact. The block opens with a
    fixed line naming the role, the card's absolute path and its last change. Then come the card body (up to 6,000
    characters), pointers to the ledger, `also_read` files and the handoff, and a re-anchor line. That line says a
    card, a ledger or a peer message never creates a permission.
  - **The routing note follows the role.** `main_thread_skills: false` asks for skills to run in a subagent;
    `skills_allow` and `skills_deny` narrow the skills it names. The note stays advisory, and a card only ever
    narrows.
- **A new PreCompact hook.** With a role set, it tells the compaction summary:
  - to keep open work units, commitments, and facts agreed but not yet saved;
  - to keep each user instruction or approval with its scope, who gave it, where and its expiry, and never to widen
    one;
  - that an approval counts only if the user gave it in this conversation;
  - not to copy the card, the ledger or the `also_read` files, which the next start re-injects.

  `consent_scope: sitting` adds, for a fleet with that rule, that an approval ends with the sitting.
- **Repository cards are untrusted text.** Four review rounds closed whole classes of attack:
  - paths are checked as written and refused, never cleaned;
  - a repository card's file pointers lie under `.agentic-forge/`, and only `.agentic-forge/roles/` and
    `.agentic-forge/ledgers/` are ever inlined;
  - a link card, or a link at `.agentic-forge`, `roles` or `ledgers`, is refused;
  - a repository card's `compact_keep` stays a pointer;
  - the card body sits between nonce-marked `BEGIN`/`END` lines, and lines that imitate the plugin's are neutralised;
  - the whole hook output stays within 9,500 UTF-16 units, because Claude Code replaces output over 10,000
    characters with a pointer.
- **`patterns/fleet-coordination.md` gains Role sessions.** It covers:
  - the card template;
  - ledger discipline;
  - recovery keyed by the actual hub session id, naming both crash points: a delivery marked read before a crash,
    and a reply sent before the cursor was saved;
  - "nobody waits silently";
  - keeping exactly one wake-up armed where the task authorizes it.
- **No role, no change.** The session context is byte-identical, apart from a one-time notice when cards exist and
  no role is set. A test pins this.

## How it was checked

| Gate | Result |
| --- | --- |
| Tier-0 | `dev/validate.py`, `ruff`, `mypy`, full pytest (7,066 tests, 0 failures; `tests/test_roles.py` runs with PyYAML and with it blocked), `dev/hook_smoke.py` under Python 3.9, Tier-2/3 dry runs |
| Listing budget | unchanged, 5,970 / 5,970 |
| Live SessionStart (claude CLI) | the role line and the subagent-only routing reached the model |
| Live PreCompact (claude CLI) | a canary hook's stdout appeared in the compaction summary entry after `/compact` |

**Review.** Four rounds (the fourth approved by the owner):
- reviewer: approved from round 2;
- security-engineer: approved in round 3;
- codex: approved in round 4.

## Not validated

- **Tier-1, Tier-1b, Tier-2 and Tier-3 were not re-run live.** No skill description and no role changed, and with no
  role set the session context is byte-identical (pinned by a test).
- **Tier-1b with a role** has not been run. Its scorer does not yet tell a main-thread skill call from a subagent
  one, so the number would not measure the narrowing.
- **The 10,000-character hook-output cap and the meaning of `agent_type`** in a SessionStart payload are as
  documented; neither was tested live.
- **Field check.** f4ai and Origin25 will each run one role window and report what came back after a compaction.

## Known limits

- **The routing narrowing is advisory.** A role that needs a hard block uses Claude Code permissions.
- **The external codex lens can hold a document review loop alone.** It is still an open item from 2026.11.22.
