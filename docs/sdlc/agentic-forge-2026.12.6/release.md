---
type: release
feature: agentic-forge-2026.12.6
status: final
version: 2026.12.6
date: 2026-12-25
changelog:
  - "Added: a role card's applies_to lists the directories it is injected in; outside them, or when the key is malformed, duplicated, nested, misspelt or pushed out of readable frontmatter, the card is not injected (ADR 0118 amendment of 2026-12-24; Origin25 field report, known issues 15 and 16)."
  - "Fixed: a byte-order mark or blank lines before a role card's frontmatter no longer hide it."
  - "Changed: after a compaction a ledger head that does not fit whole is inlined in part, cut to fit, and the vault map keeps its pointer line (ADR 0118 amendment of 2026-12-25; field wish from three f4ai windows)."
  - "Changed: the subagent budget warning names the hard cap and how many spawns are left (field wish, Origin25)."
  - "Changed: docs/codex.md records how a role reaches a Codex thread on a shared app-server and the restart procedure that also ends the pid-update-loop supervisor."
breaking:
  - "Supported Claude Code is now 2.1.332 or later (ADR 0119)."
  - "A role card whose body has a line starting with applies_to: is no longer injected; neither is a card whose unreadable frontmatter contains applies_to, words like apply to, or a YAML escape."
---
# Release 2026.12.6

Two field reports and the owner-requested wishes poll. A shared Codex app-server gave six seats one seat's role card,
so a card can now say where it applies. Role windows lost their ledger after a compaction, so the ledger is now cut
to fit instead of dropped. A review seat sizing a fan-out could not see the hard cap.

## What changed

- **A role card can say which directories it applies in** ([ADR 0118](../../architecture/decisions/0118-role-profiles.md), amendment of 2026-12-24).
  - `applies_to` is one `/...` or `~/...` directory or a list of up to 32. The session's `cwd` from the hook
    payload must be absolute, and its real path must be an entry or lie beneath it, compared case-sensitively.
    Entries are taken as written and never resolved or stat'ed.
  - Outside every entry, no card is injected; the session gets a one-line header and a notice saying why.
  - The key is honoured only as exactly one top-level `applies_to`. A duplicate (even one written as a YAML
    escape), a nested key, a misspelling or near-synonym, a key pushed into the body by a title line above the
    fence, or unreadable frontmatter that mentions it, all withhold the card (fail closed).
  - It separates seats only by directory. Seats that start in one directory still all get the card; for them,
    keep the variable off the shared server (docs/codex.md) or give each seat its own working directory.
- **A BOM or blank lines before a card's frontmatter no longer hide it**, for every card.
- **The ledger head is cut to fit after a compaction** ([ADR 0118](../../architecture/decisions/0118-role-profiles.md), amendment of 2026-12-25).
  It is cut at a line end, or at a character when no line end leaves 400 units. A line says where it was cut and
  which file to read. Only below 400 units is it left out as before. The vault map keeps its pointer line.
- **The budget warning names the hard cap**: `warning: 41 subagents this session (soft cap 25, hard cap 50: 9 more
  before spawns are blocked)`.
- **docs/codex.md**: the role variable reaches the hook. A shared app-server gives every thread the variable of the
  process that started it. `codex app-server daemon stop` leaves the `pid-update-loop` supervisor alive, and an
  auto-update respawns the server from its environment. The restart procedure ends the supervisor too.

## Breaking

- Supported Claude Code is now 2.1.332 or later (the version current on 2026-11-25).
- A card body line that starts with `applies_to:` withholds the card. So does unreadable frontmatter containing
  `applies_to`, words such as `apply to`, or a YAML escape. Mention the key mid-line, in a `#` comment line, or
  without the colon.

## Validation

- Tier-0 green on the release branch: `dev/validate.py`, ruff, mypy, pytest with coverage 96.33%, and
  `dev/hook_smoke.py` under Python 3.9.25.
- Review: [review-code-6.md](review-code-6.md). The applies_to change went through six rounds plus a polish pass;
  the owner approved going past the three-round budget. The ledger and budget wishes went through two rounds.
- Not validated: Tier-1, Tier-1b, Tier-2 and Tier-3. No SKILL.md description and no subagent role changed; role
  cards are repository content, not plugin roles.
