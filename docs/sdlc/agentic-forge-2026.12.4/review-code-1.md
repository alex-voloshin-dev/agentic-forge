---
type: review
feature: agentic-forge-2026.12.4
target: master..release/2026.12.4
iteration: 1
verdict: approve
findings: []
---

# Review: review findings without a location; role notices said once each

Decision: proceed (verdict approve, gate green). Base master 7d18a8c (v2026.12.3), work commit eb34384.

## Round 1

- **Reviewer: approve**, with nits, all fixed before eb34384:
  - the comment in `handoff.py` now says why `location` is optional and which values are accepted;
  - `spine_e2e` treats a `null` location like a missing one;
  - a test annotation was corrected.
- **Codex (external lens): approve.**
- **Tier-2 (live, Opus 5.5, n=5)**, run because both roles' return contracts changed: `reviewer` mean 0.971,
  lower bound 0.950; `security-engineer` mean 0.992, lower bound 0.973. Both PASS.

## Closed by this change

- The pr-review known limit "a finding with no location can be posted, but the review.md handoff schema still
  requires `location`".
- The roles.applies_to known limit "a bad-entry notice can repeat in one session". Codex raised the
  per-notice dedup in 2026.12.3 review rounds 2 and 3; it was declined there as a change to every role
  notice that belonged in its own change, and it is this one.
