---
type: review
feature: agentic-forge-2026.12.1
target: master..release/2026.12.1
iteration: 1
verdict: approve
findings: []
---

# Review: role profiles (ADR 0118)

The release branch is feat/role-profiles on master 9d27d7c (v2026.11.22), plus the version bump. Decision: proceed
(verdict approve, gate green).

- **Round 1** (on 374135c).
  - Reviewer: changes, because relative pointers in a linked worktree led to a different ledger.
  - Codex: changes, on the same issue and on the 10,000-character hook-output cap.
  - Security: changes. A repository `compact_keep` could plant a fake approval in the compaction summary, and a
    repository card could inline any checkout file.
- **Round 2** (on b25b22c).
  - Reviewer: approve.
  - Security: changes. Cleaning a path for display could forge `..` segments.
  - Codex: changes, on link cards, trust taken from a link target, and unbounded notices.
  - The fixes closed these by class: refuse, never clean.
- **Round 3** (on 1c0e68e).
  - Security: approve.
  - Codex: changes, because a linked allowlisted directory moved the inline boundary.
- **Round 4** (owner-approved, on 24c6c55). Codex: approve. Its two minors (caps in UTF-16 units, the HOME override
  in the role eval) were fixed in 3d17382.
