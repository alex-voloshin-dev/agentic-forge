---
type: review
feature: agentic-forge-2026.12.6
target: master..release/2026.12.6
iteration: 6
verdict: approve
findings: []
---

# Review: card applies_to, ledger head cut to fit, budget warning

Decision: proceed. Base master 278d343 (v2026.12.5). The owner approved a fourth round after round 3 (2026-12-25)
and then gave standing authority to decide and release, which covered rounds 5 and 6.

## Card `applies_to` (52e8708)

- **Round 1.** Codex: changes, two majors. The lenient comparison let a card in through a case-variant directory
  or a link inside a listed one. Reviewer: changes. The docs contradicted themselves on seats that share a
  directory, and unreadable frontmatter switched the key off. Security: two minors. The same unreadable-frontmatter
  gap, and committed text making the hook stat arbitrary paths.
  Fixed: a strict match on the real path of the cwd; entries lexical, never stat'ed, at most 32; unreadable
  frontmatter with the key fails closed.
- **Round 2.** Reviewer: approve. Codex and security: the line rule missed quoted or indented keys, a BOM or
  blank lines hid frontmatter, and a missing cwd fell back to the hook's own directory. Fixed: BOM and blank-line
  strip, any token in unreadable frontmatter, near-miss keys, non-absolute cwd counts as outside.
- **Round 3.** Reviewer and security: approve. Codex: changes, a duplicate key is last-wins. Budget exhausted, so
  escalated; the owner chose one structural rule plus round 4.
- **Round 4.** Security: approve. Reviewer: changes; the key regex was quadratic, confirmed at 2.5 s on 32k
  blanks, and English "Applies to:" in a card body withheld the card. Codex: changes, a one-line flow duplicate.
  Fixed: bounded linear patterns, occurrence counting in the frontmatter, line-start keys only in the body,
  near-synonyms.
- **Round 5.** Reviewer and security: approve. Codex: changes, an escaped-key duplicate and `applies.to` in the
  body. Fixed: a roles-only loader refuses repeated keys when the block may name the key, the body rule takes `.`
  and a bare `? applies_to`, and the comment test uses YAML whitespace.
- **Round 6.** Reviewer (also acting as the security lens on the new loader): approve. Codex: changes. Two cases
  were accepted as documented residuals in ADR 0118, since neither widens where a card is injected. A key-shaped
  mention inside a scalar value withholds the card (fail closed). A merge source as the only `applies_to` applies
  the author's own restriction. A polish pass followed: the repeat refusal is named in the notice, the escaped line
  break is guarded, aliases are refused in the loader, typed keys are compared, and timing tests sit under the card
  size cap with a 5 s whole-load bound.

## Ledger head and budget warning (af4a979)

- **Round 1.** Reviewer and codex: approve. Minors: the vault map could lose its pointer; the character cut always
  ran; the character bisection could miss a fitting part on a neutralised word.
- **Round 2.** All fixed. The pointer's room is reserved, the character cut is lazy, one extra probe was added
  after bisection, a brute-force comparison test was added, and the astral, CRLF and fence-forgery tests were added.

## Integrated

The two branches were rebased into one. CHANGELOG, ADR 0118 and its index row were merged by hand. The full gate
is green: validate, ruff, mypy, hook_smoke under 3.9, and pytest with coverage 96.33%.
