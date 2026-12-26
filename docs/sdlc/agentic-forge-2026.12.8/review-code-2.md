---
type: review
feature: agentic-forge-2026.12.8
target: master..release/2026.12.8
iteration: 2
verdict: approve
findings: []
---

# Review: release 2026.12.8

Decision: proceed. Base master 3d68a61 (v2026.12.7).

## Ledger size notice (f4cf763, f4190ee)

- **Round 1.**
  - Reviewer: approve, with minors.
    - The budget test did not cover the longer line.
    - The docs did not say M is at most N.
    - A head that cleaned to nothing was copied as an empty fence.
    - A Windows nit in a test.
  - External lens: approve, with three minors.
    - `os.stat` after close could report another file's size if the path was replaced, and a deleted file gave an
      invented size. Fixed: `fstat` on the open descriptor; an unknown size prints no number.
    - The new `Role` field shifted positional arguments. Fixed: the new fields come last.
    - `write_text` gives CRLF on Windows, so the byte count in a test changes. Fixed: `write_bytes`.
- **Round 2.** External lens with `--prior`: approve, no findings; all three earlier findings addressed.

## ADR 0118: Tier-1b `product` explanation

Docs only, reviewed with the change above.
