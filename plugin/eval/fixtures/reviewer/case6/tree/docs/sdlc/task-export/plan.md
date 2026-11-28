---
type: plan
feature: task-export
status: in-progress
review_decision: proceed
tasks:
  - id: T1
    title: Export tasks as CSV
checkpoints:
  - All existing taskstore tests stay green
deferred:
  - Importing tasks from CSV
---

# Plan: task export

- **T1**: a new module `taskexport.py` with `export_csv(tasks, out)`, which writes the tasks to
  the text stream `out` as CSV. Acceptance:
  1. The first row is the header `id,title,done`.
  2. One row per task, in the order the tasks are given.
  3. A title that holds a comma, a double quote or a line break is quoted as CSV requires (use
     the standard `csv` module, not string joins).
  4. `export_csv` returns the number of task rows it wrote, the header not counted, so the CLI
     can print "exported N tasks".
  5. Tests cover criteria 1 to 4.
