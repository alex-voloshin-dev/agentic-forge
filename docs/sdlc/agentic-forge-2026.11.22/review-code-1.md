---
type: review
feature: agentic-forge-2026.11.22
target: master..release/2026.11.22
iteration: 1
verdict: approve
findings: []
---

# Review: R2-R5 from the mattpocock/skills research, and field item 12

The release branch combines three reviewed branches on master 97f7e1c (v2026.11.21). Decision: proceed (verdict
approve, gate green).

- **Item 12 (fix/pr-review-no-location).** Codex: approve, no findings.
- **R5 (feat/listing-second-pass).** Description lines only.
  - The pre-router leave-one-out self-check equals master on every prompt (recall 0.463, precision 0.974).
  - Tier-1 is 1.000 for all 17 skills.
  - Tier-1b is 0.975 on the allowed re-run.
- **R2-R4 (feat/review-spec-explore-prune).**
  - **Round 1.** Reviewer: changes.
    - Product lost its testability stop rule.
    - The spec scope misfired after level 1.
    - Case 8 had a positional API break.
    - Six minors.

    Codex: changes, on the last level's diff and on case 8.
  - **Round 2.** Codex: changes. The PR's spec must be read at the head; coverage must be judged against the resulting
    tree.
  - **Round 3.** Codex: changes. The document-review split was missing.
  - **Round 4.** Owner-approved. Codex flagged a sort-key bug in the case-11 fixture, which was fixed.
- **After the live runs.**
  - skill-factory's build step was strengthened: the per-step criterion had failed 5/5.
  - Architecture's pruning was withdrawn: Tier-3 product-inception failed twice at architecture, with the external lens
    alone holding `changes` in the later rounds.
