---
type: review
feature: agentic-forge-2026.12.3
target: master..release/2026.12.3
iteration: 1
verdict: approve
findings: []
---

# Review: Claude Code floor and role-card items 13-14

Decision: proceed (verdict approve, gate green). Base master ca86bb1 (v2026.12.2).

## The Claude Code floor (141a73c..f62c77d)

- **Round 1** (141a73c, fixed in ca9936b). Codex: approve, with a minor. README.md and configuration.md
  overclaimed that older versions refuse the plugin; they now give the three version bands.
- **Round 2** (fixed in f62c77d).
  - Codex: approve, with a minor. The engines range regex could hit Python's integer-conversion limit;
    components are now capped at 9 digits.
  - Reviewer: one major, fixed. docs/codex.md said our hooks "can run" in Codex; it now says they were
    approved on this machine and that running them was not checked.

## Role cards: items 13 and 14 (34e3838)

- **Round 1.** Reviewer, security-engineer and codex: approve, with minors. The minors were fixed:
  - a nonexistent directory counts as a bad entry;
  - comparison is case-folded;
  - a string is a one-entry list, and an explicit null is a bad entry;
  - the cwd is matched by written or real path;
  - one trailing `/` is dropped;
  - the hub's 120/120 limits are cited;
  - the docs say which older releases drop a file that has the key.
- **Round 2.** Codex: approve. Reviewer: changes, because the CHANGELOG still said the example lists the key.
  The example had been changed to leave the key out. Fixed, along with the stale mentions of the example.
- **Round 3.** Reviewer and codex: changes, for three lines over 100 characters. Rewrapped; `ruff` is clean.
- **Round 4** (owner-approved). Reviewer and codex: approve.
- **Declined: deduplicating each notice separately.** Codex raised it in rounds 2 and 3. A bad-entry notice
  can be repeated in one session when the working directory moves into a listed directory. This is by design
  (ADR 0118): the once-per-session marker is keyed by the whole notice text. The reviewer agreed. Changing it
  would affect every role notice, so it belongs in its own change.
- **Security nit not taken: marking repository board pointers.** The role block already says the card is
  provided by the repository.
