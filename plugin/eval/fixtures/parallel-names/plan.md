---
type: plan
feature: task-blocking
status: in-progress
review_decision: proceed
tasks:
  - id: T1
    title: Block and unblock a task; complete() refuses a blocked one
  - id: T2
    title: Leave blocked tasks out of list() on request
checkpoints:
  - All existing taskstore tests stay green
deferred:
  - A reason or a blocking task recorded with the block
---

# Plan: blocked tasks

Input to the `develop` phase for the taskstore fixture repo. T1 and T2 have no dependency on each
other, so they form one level and run in parallel. Both read or write whether a task is blocked,
which is a field on `Task`.

- **T1**: `TaskStore.block(task_id)` marks a task as blocked and `TaskStore.unblock(task_id)`
  clears it; both raise `KeyError` for an unknown id, as `complete()` does. `complete()` raises
  `ValueError` for a blocked task. Tests cover block, unblock and the refusal.
- **T2**: `list()` gains `include_blocked: bool = True`, after `include_done`. With
  `include_blocked=False` a blocked task is left out; the default keeps today's result. Tests cover
  both values.
