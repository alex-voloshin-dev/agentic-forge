---
type: release
feature: agentic-forge-2026.12.7
status: final
version: 2026.12.7
date: 2026-12-26
changelog:
  - "Fixed: code-review and deep-review put the diff in each lens's prompt; on another repository's PR the lens must not run git, and the session runs any git it needs (Origin25, 967540fb)."
  - "Fixed: the five held roles say they may hand their report back (SubagentHandback)."
  - "Fixed: the external reviewer refuses a symlinked directory inside the repository on a path that starts with // too."
  - "Changed: the external codex lens gets a severity rubric for documents and, with --prior, the previous round's review; the parser never takes a quoted or cut-short approve as this round's verdict (M2, ADR 0042 amendment)."
  - "Changed (maintainer tooling): Tier-1b scores a role run on the main thread; first run recorded in ADR 0118."
breaking: []
---
# Release 2026.12.7

One field report, one maintainer item that blocked a Tier-3 scenario, and the queue behind them, shipped together
because consumers update rarely.

## What changed

- **code-review and deep-review on another repository's pull request** (Origin25, 967540fb).
  - `reviewer` and `security-engineer` may run git only in the session's own repository (`role_scope`, ADR 0106).
    On a PR checked out from another repository, `git -C <worktree>` is refused, and git without `-C` answers from
    the wrong repository with no error.
  - Both skills now say:
    - put the diff text in each lens's prompt;
    - give the head tree, placed under the scratch directory, for Read, Grep and Glob;
    - tell the lens not to run git for this review;
    - the session runs any `git show`, `log`, `blame` or `grep` the lens needs.
- **The five held roles name the hand-back.** reviewer, security-engineer, reader, grader and architect said the hook
  refuses anything else. It has let `SubagentHandback` through since 2026.12.5, and each body now says so.
- **External codex lens: a rubric for documents, and the previous round** (M2, [ADR 0042](../../architecture/decisions/0042-external-reviewer.md), amendment of 2026-12-25).
  - **Rubric (document kinds).** An input the document does not promise to handle is minor, unless mishandling it is
    a security or data-loss defect. A major must say what a reader acting on the document would get wrong. The
    `code` prompt is unchanged.
  - **`--prior <file>`.** It passes the previous round's review, fenced, capped at 20,000 characters, and read with
    a byte bound. The lens marks each earlier finding addressed, open or wrong and does not re-raise an addressed
    one. No rule lowers a severity on text the lens only guesses is unchanged. Skills pass it from round 2.
  - **Parser.** These never count as this round's approve:
    - an approve quoted in a `prior` list;
    - an approve inside the `prior` of a reply with no verdict of its own;
    - an approve decoded after an object that did not decode (a reply cut short).
    A decoded `changes` in any `prior` list refuses an approve.
  - **Path check.** A path starting with `//` no longer skips the symlink-inside-the-repository refusal.
- **Tier-1b with a role** (maintainer tooling, [ADR 0118](../../architecture/decisions/0118-role-profiles.md)).
  - A role run is scored on the main thread's `Skill` calls; a no-role run is scored as before.
  - First run, with the coordinator card (`main_thread_skills: false`): the main thread ran a skill in 0 of 80
    prompts, and a delegate reached it in 66 of 80. `product` reached its skill in 0 of 5 through a delegate.

## Breaking

None. Supported Claude Code stays 2.1.332 or later: it is still the newest release on or before 2026-11-26
(ADR 0119).

## Validation

- **Tier-0** on the release branch: `dev/validate.py`, ruff, mypy, `hook_smoke` under Python 3.9.25, and pytest with
  coverage 96.38%.
- **Tier-2, live, n = 5, Opus 5.5 judge, for the five changed roles:**

  | Role | Lower bound | Mean |
  |---|---|---|
  | reviewer | 0.966 | 0.987 |
  | security-engineer | 0.973 | 0.992 |
  | reader | 0.959 | 0.983 |
  | grader | 1.000 | 1.000 |
  | architect | 1.000 | 1.000 |

  All PASS.
- **Tier-1b with the coordinator role, live:** main thread 0 of 80, anywhere 66 of 80.
- **Tier-3 product-inception, live:** PASS.
  - The lens ran with `--prior` in all four document loops.
  - Architecture's first loop escalated at round 3; the phase retry approved at round 2.
- **Review:** [review-code-4.md](review-code-4.md).
- **Not validated:**
  - Tier-1: no SKILL.md description changed.
  - Tier-3 scenarios other than product-inception.
