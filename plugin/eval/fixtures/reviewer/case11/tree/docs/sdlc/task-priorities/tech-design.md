---
type: tech-design
feature: task-priorities
status: draft
review_decision: revise
decisions:
  - "Priority is a str field on Task, one of low | normal | high, validated in add()"
  - "list() sorts with sorted() on a rank map, relying on its stability for insertion order"
components:
  - "Task: a new last field priority: str = 'normal'"
  - "TaskStore.add(title, priority='normal'): validates priority, raises ValueError before storing"
  - "TaskStore.list(include_done=False): filters as today, then sorts by rank"
risks:
  - "Callers that relied on insertion order from list() now see priority order (mitigation: documented in the docstring and the changelog; the order inside one priority is still insertion order)"
  - "A positional Task(...) construction would break if priority were inserted before done (mitigation: priority is the last field)"
---

# Tech design: task priorities

Nothing is implemented yet; `taskstore.py` is the current code. This design is the input to
`plan`.

## Components

- **`Task`** gains `priority: str = "normal"` as its **last** field, so existing positional
  construction (`Task(id, title, done)`) keeps working.
- **`TaskStore.add(title, priority="normal")`** checks `priority in PRIORITIES`
  (`PRIORITIES = ("low", "normal", "high")`) before anything is stored, and raises `ValueError`
  for any other value, the same error type `add()` already uses for an empty title. The title
  rule and the returned id are unchanged.
- **`TaskStore.list(include_done=False)`** keeps its filter and returns the result of
  `sorted(tasks, key=lambda task: RANK[task.priority])`, with
  `RANK = {"high": 0, "normal": 1, "low": 2}`. `sorted` is
  stable, so tasks of one priority keep their insertion order. `complete()` is untouched.

## Traceability

| PRD item | Addressed by |
| --- | --- |
| Goal: assign a priority to a task | `Task.priority`, `add(..., priority=)` |
| Goal: see open tasks ordered by priority | `list()` sorting by rank after the open/done filter |
| Acceptance 1: `add()` accepts low / normal / high, defaults to normal, rejects unknown values | `add()` default and the `PRIORITIES` check raising `ValueError` |
| Acceptance 2: `list()` sorted high, normal, low, stable within a priority | `sorted` on the rank map; stability keeps insertion order |
| Acceptance 3: existing add / complete / open-vs-done behaviour preserved | title rule, ids and `complete()` unchanged; `include_done` filter applied before the sort |
| Non-goal: per-user default priorities | not designed; the default is the constant `"normal"` |

## Decisions and alternatives

1. **A `str` with a validated set**, not an `enum.Enum`. An enum gives type safety, but every
   caller would have to import it to pass a priority, and the PRD's interface is the three words.
   Rejected for this library's size; revisit if priorities ever carry behaviour.
2. **Sort in `list()`**, not keep the list ordered on insert. Ordered insertion makes `list()`
   cheaper but complicates `add()` and changes the internal order every other method relies on.
   The store is in memory and small; `sorted` per call is O(n log n) and simple.

## Risks

See the header: the visible order change (documented; insertion order kept within a priority)
and the positional-construction break (avoided by placing the field last).
