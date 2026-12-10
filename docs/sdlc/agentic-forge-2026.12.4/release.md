---
type: release
feature: agentic-forge-2026.12.4
status: final
version: 2026.12.4
date: 2026-12-10
changelog:
  - "Fixed: a review.md finding may leave location out; the review handoff schema requires only severity, and an absent, empty or null location are accepted alike, as af.py pr-review reads them (ADR 0110, closing the item-12 limit)."
  - "Fixed: the SessionStart hook says each role notice once per session on its own, instead of repeating every notice when one more is added (ADR 0118 amendment of 2026-12-09)."
breaking: []
---
# Release 2026.12.4

Two fixes that close known limits listed on the feedback board: review findings without a location, and
role notices said again in one session.

## What changed

- **A `review.md` finding may leave `location` out** ([ADR 0110](../../architecture/decisions/0110-the-field-queue-items-7-to-15.md)).
  - Since 2026.11.22 `af.py pr-review` posts a finding about the change as a whole with no location, but the
    `review` handoff schema still required `location`, so such a `review.md` failed
    `af.py handoff-load --type review`.
  - The schema now requires only `severity`. A missing key, an empty string (what `external_review` writes)
    and `null` mean the same; a number, a list or a mapping is refused with `findings/<n>/location: ...`.
  - The `reviewer` and `security-engineer` return contracts and the handoff pattern say a finding names a
    location when it has one.
- **Each role notice is said once per session on its own** ([ADR 0118](../../architecture/decisions/0118-role-profiles.md), amendment of 2026-12-09).
  - `role_notice` used to remember one hash of all notices joined, so a notice that came up later in a
    session made every earlier one repeat (a bad `roles.applies_to` entry, then "cards exist").
  - It now keeps one digest per notice in the same bounded `roles:notice` entry (at most 32, reset with the
    session) and says only the new ones, in order. A changed text is said again; agent sessions get none.
- **Claude Code floor unchanged at 2.1.323** ([ADR 0119](../../architecture/decisions/0119-supported-claude-code-versions.md)).
  The version current one month before 2026-12-10 is 2.1.322 (npm, published 2026-11-10), below the
  2.1.323 minimum, so the floor stays.

## How it was checked

| Gate | Result |
| --- | --- |
| Tier-0 | `dev/validate.py`, `ruff check`, `mypy`, `dev/hook_smoke.py` under Python 3.9, the dry eval runs, `dev/sync_models.py`, the full pytest suite |
| Tier-2, live (Opus 5.5, n=5) | `reviewer` PASS, mean 0.971, lower bound 0.950; `security-engineer` PASS, mean 0.992, lower bound 0.973. Both return contracts changed, so both roles were re-run. |
| Review | One round: reviewer and codex approve; their nits were fixed (see review-code-1.md). |

## Not validated

- **Tier-1, Tier-1b and Tier-3 were not re-run.** No skill description, routing text or skill body changed.
- **The per-notice dedup was not run in a live role window.** It is covered by ten unit tests of the
  notice dedup, including a notice added mid-session, a changed notice text and a new session.
- **A `review.md` with a location-less finding was not produced by a live review run**; the schema change is
  covered by handoff schema tests and `af.py handoff-load` tests.
