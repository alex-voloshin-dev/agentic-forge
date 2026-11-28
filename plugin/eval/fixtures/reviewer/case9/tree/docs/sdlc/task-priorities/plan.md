---
type: plan
feature: task-priorities
status: in-progress
review_decision: proceed
tasks:
  - id: T1
    title: Add a priority field to Task and to add()
  - id: T2
    deps: [T1]
    title: Sort list() by priority
  - id: T3
    deps: [T2]
    title: A --priority option for the CLI's add command
checkpoints:
  - All existing taskstore tests stay green
deferred:
  - Per-user default priorities
---

# Plan: task priorities

- **T1**: `Task` gains `priority`, one of `low`, `normal` or `high`, default `normal`, as its last
  field so existing positional construction keeps working. `add(title, priority="normal")` stores
  it and raises `ValueError` for any other value, adding nothing. Tests cover the default, each
  valid value and the rejection.
- **T2** (deps: T1): `list()` returns tasks sorted high, then normal, then low, keeping insertion
  order within one priority and the existing `include_done` filter. Tests cover the order and the
  filter.
- **T3** (deps: T2): `cli.py add` gains `--priority {low,normal,high}`, passed through to
  `add()`, and `cli.py list` prints each task's priority. Tests cover the option and its default.
