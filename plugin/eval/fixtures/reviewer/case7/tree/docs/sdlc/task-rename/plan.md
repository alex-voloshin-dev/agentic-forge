---
type: plan
feature: task-rename
status: in-progress
review_decision: proceed
tasks:
  - id: T1
    title: Rename a task
checkpoints:
  - All existing taskstore tests stay green
deferred:
  - Deleting tasks, which waits for an undo design (a later plan)
---

# Plan: rename a task

- **T1**: `TaskStore.rename(task_id, title)` gives an existing task a new title. Acceptance:
  1. The new title follows the rule `add()` applies: surrounding whitespace is stripped, and an
     empty or blank title raises `ValueError`.
  2. An unknown `task_id` raises `KeyError`, as `complete()` does.
  3. Tests cover the rename and both errors.

Out of scope: deleting tasks. It is deferred until there is an undo design, because a deleted
task cannot be recovered today.
