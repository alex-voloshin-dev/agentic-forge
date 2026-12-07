---
type: review
feature: agentic-forge-2026.12.2
target: master..release/2026.12.2
iteration: 1
verdict: approve
findings: []
---

# Review: the subagent budget hook counts Agent spawns

Decision: proceed (verdict approve, gate green). The branch is fix/budget-agent-name on master 8b9fd34 (v2026.12.1).

- **Round 1** (d7fc258).
  - Reviewer: changes. The Codex claims had no sources; minor items in the schema description and ADR 0019.
  - Codex: changes. Multi-agent v2 reaches hooks as `collaborationspawn_agent`.
- **Round 2** (33d62b8).
  - Reviewer: approve.
  - Codex: changes. The namespace is configurable.
- **Round 3** (4080844). Codex: changes. A namespace may contain `-`, and an MCP tool ending `spawn_agent` must not
  count.
- **Round 4** (9c608d6, owner-approved). Codex: approve.
- **After review.** The namespace-validation citation was corrected to `core/src/config/mod.rs:3445-3500` (b668cc9).
