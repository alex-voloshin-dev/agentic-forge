---
type: release
feature: agentic-forge-2026.12.8
status: final
version: 2026.12.8
date: 2026-12-26
changelog:
  - "Added: a ledger longer than ledger_inline says so after a compaction, with its size in bytes (ADR 0118 amendment 2026-12-26; f4ai, 6c3caa1a)."
  - "Changed (docs): ADR 0118 explains the Tier-1b product result with a coordinator role."
breaking: []
---
# Release 2026.12.8

One wish from the f4ai fleet, and the note that closes a Tier-1b watch item.

## What changed

- **A ledger longer than `ledger_inline` says so** (f4ai, 6c3caa1a;
  [ADR 0118](../../architecture/decisions/0118-role-profiles.md), amendment of 2026-12-26).
  - After a compaction the role card's ledger copy used to end without a word when the file held more, so a window
    could read its first rows as the whole ledger.
  - A line after the copy now says
    `ledger copy is the first M chars (ledger_inline: N); the ledger file is longer, B bytes — read <path> for the rest`.
    When the copy was also cut to fit the session context, the `ledger head cut at …` line carries the same size.
  - The size is in bytes, from `fstat` on the descriptor that was read: counting characters would mean reading the
    whole file. When the size is unknown the number is left out.
  - A ledger that fits gets no new line. A head that cleans to nothing is no longer copied as an empty fence.
  - The two new `Role` fields come last, so no positional argument moves.
- **ADR 0118 explains the Tier-1b `product` result** (docs only). With the coordinator card, `product` was reached
  through a delegate in 0 of 5 prompts. A rerun with the why-question showed the reason: the fixture holds an
  approved PRD with a plan and code built on it, and a coordinator declines to rewrite it. With no role the skill
  runs 5 of 5. Nothing in the plugin changes.

## Breaking

None. Supported Claude Code stays 2.1.332 or later: it is still the newest release on or before 2026-11-26
(ADR 0119).

## Validation

- **Tier-0** on the release branch: `dev/validate.py`, ruff, mypy, `hook_smoke` under Python 3.9, and pytest with
  coverage 96.37%.
- **Tier-1b, live, `product` rerun:** no role 5 of 5; with the coordinator role, main thread 0 and anywhere 1 of 5,
  explained above.
- **Review:** [review-code-2.md](review-code-2.md).
- **Not validated:**
  - Tier-1 and Tier-2: no SKILL.md description and no role changed.
  - Tier-3: the change touches only the SessionStart role text after a compaction.
