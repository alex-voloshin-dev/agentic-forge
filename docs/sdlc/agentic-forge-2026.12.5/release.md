---
type: release
feature: agentic-forge-2026.12.5
status: final
version: 2026.12.5
date: 2026-12-11
changelog:
  - "Fixed: the read-only roles (reviewer, security-engineer, reader, grader, architect) can hand their report back again; role_scope lets SubagentHandback through for every held role (ADR 0106 amendment of 2026-12-10)."
  - "Fixed: a first push of a new branch with no upstream is narrowed, not gated whole; the remote is resolved as git resolves it and cross-checked with git's own push target (ADR 0101 amendment of 2026-12-10, field report 49a123b2)."
  - "Fixed: a commit message with a real newline inside its quotes is read, so the commit's directory is followed and a multi-line -m narrows (ADRs 0101 and 0111 amendments, field report 026ec13e)."
  - "Changed (behaviour change): a push runs the whole gate when the remote-tracking refs may not describe where it goes: a push url other than the fetch url, a remote with no configured url, another remote's fetch writing under refs/remotes/<r>/, any legacy .git/remotes file, a remote named <r>/..., or a remote name with a blank or +."
breaking: []
---
# Release 2026.12.5

Three fixes from the field and from our own review runs: the read-only roles lost their reports on current
Claude Code, a first push of a new branch ran the whole commit gate, and a multi-line commit message kept the
gate in the wrong directory.

## What changed

- **The read-only roles hand their report back again** ([ADR 0106](../../architecture/decisions/0106-the-read-only-roles-are-held-by-a-hook.md), amendment of 2026-12-10).
  - Claude Code 2.1.341 delivers a background subagent's final report only through `SubagentHandback`.
    `role_scope` refused it for every held role, so a review step came back as "ended without delivering a
    report".
  - The hook script lets exactly `SubagentHandback` through before any import, and `role_scope.decide` does
    the same; every other tool outside a role's list is still refused.
- **A first push of a new branch narrows** ([ADR 0101](../../architecture/decisions/0101-the-commit-gate-only-narrows.md), amendment of 2026-12-10; field report 49a123b2).
  - With `branch.<b>.merge` unset, the remote is the one git picks: `branch.<b>.pushRemote`,
    `remote.pushDefault`, `branch.<b>.remote`, the only remote, then `origin`.
  - It narrows only when `for-each-ref` `%(push:remotename)` / `%(push)` names that remote and
    `refs/remotes/<r>/<branch>`. Anything else, or any failed read, runs the whole gate.
- **Behaviour change: some pushes that used to narrow now run the whole gate**, on every push path.
  - The cases: a push url other than the fetch url (`pushurl`, `pushInsteadOf`, a second url); a remote with
    no configured url; another remote whose fetch refspec can write under `refs/remotes/<r>/`; any legacy
    `.git/remotes` file; a remote named `<r>/...`; a remote name with a blank or `+`.
  - Names and fetch destinations compare case-folded. All of these came from the review rounds; each was
    reproduced with real git, where a file failing lint reached the remote unchecked.
- **A real newline inside a quoted commit message is read** (ADRs [0101](../../architecture/decisions/0101-the-commit-gate-only-narrows.md) and [0111](../../architecture/decisions/0111-commit-gate-follows-the-commits-directory.md); field report 026ec13e).
  - The shared word pattern refused any newline, so the commit's directory was not followed. A newline inside
    single or double quotes is now part of the word; outside quotes it still separates.
  - The field line is followed to the root, whose own gate runs whole: a `cd` line and a commit `&&` push
    chain are never narrowed. A multi-line `-m` with no `cd` now narrows.
- **ADR 0118 records the 10,000-character hook-output cap as observed in the field** (f4ai, Claude Code
  2.1.339; report b25ce596). Documentation only.
- **Claude Code floor unchanged at 2.1.323** ([ADR 0119](../../architecture/decisions/0119-supported-claude-code-versions.md)).
  The version current one month before 2026-12-11 is 2.1.322 (npm, published 2026-11-10), below the 2.1.323
  minimum, so the floor stays.

## How it was checked

| Gate | Result |
| --- | --- |
| Tier-0 | `dev/validate.py`, `ruff check`, `mypy`, `dev/hook_smoke.py` under Python 3.9, the dry eval runs, `dev/sync_models.py`, the full pytest suite (coverage 97.31%) |
| Review | Three rounds (reviewer, security-engineer, codex). Round 3: all approve. The two last minor findings were fixed after approval; see review-code-3.md. |
| Real git and real shells | The narrowing tests push to bare remotes and read back what landed; the word tests run bash, zsh and dash. |

## Not validated

- **Tier-1, Tier-1b, Tier-2 and Tier-3 were not re-run.** No skill description, skill body or role file
  changed; the change is in hooks and their library, covered by direct tests.
- **The `SubagentHandback` fix was not run in a live held-role session.** The live A/B check was declined by
  the auto-mode classifier. It is covered by unit tests of the hook script and the library; it will be
  checked live on the installed 2026.12.5 with a `reader` probe.
- **The case-folded comparison was not run on a case-insensitive file system** (macOS, Windows); it is
  covered by unit tests on ext4.
