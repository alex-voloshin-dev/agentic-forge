"""Exploration notes for a parallel develop level (ADR 0117, R3).

Tier-0: develop and the worktree-parallel pattern tell the orchestrator to explore once (a
`reader`), write a notes file outside the repo that fixes the new names, and point each engineer's
brief at it; a one-task level skips it. Tier-3 wiring: the `parallel-names` scenario's checkpoints
pass on one consistent name and fail on two, deterministically, with stub phases (never a model).
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agentic_forge import spine_e2e
from agentic_forge.spine_e2e import (
    SCENARIOS,
    check_parallel_names,
    prepare_scenario,
    run_scenario,
    scenario_wiring,
)

PLUGIN = Path(__file__).resolve().parents[1] / "plugin"


def _flat(relative: str) -> str:
    return " ".join((PLUGIN / relative).read_text(encoding="utf-8").split())


# --- the instruction ---------------------------------------------------------------------------

_NOTES_ANCHOR = "worktree-parallel.md#exploration-notes-fix-the-shared-context-and-the-names"


def test_develop_explores_once_and_fixes_the_names_before_a_parallel_level() -> None:
    text = _flat("skills/develop/SKILL.md")
    assert "**Exploration notes for a level with more than one task:** before its fan-out" in text
    assert "one [`reader`](../../agents/reader.md) gathers the code context" in text
    assert "write a notes file outside the repo that also fixes the exact new names" in text
    assert "A one-task level skips it." in text
    assert f"(../../patterns/{_NOTES_ANCHOR})" in text
    # step 3: the brief points to the notes instead of restating them
    assert "the brief points to the notes file instead of restating the context" in text


def test_the_pattern_is_the_one_source_of_the_notes_procedure() -> None:
    text = _flat("patterns/worktree-parallel.md")
    assert "## Exploration notes: fix the shared context and the names" in (
        PLUGIN / "patterns" / "worktree-parallel.md"
    ).read_text(encoding="utf-8")
    assert "[`reader`](../agents/reader.md)" in text
    assert "outside the repository" in text and "never committed" in text
    assert "a **names table**" in text
    assert "each task adds that definition verbatim" in text
    assert "run those tasks one after the other instead of in parallel" in text
    # integration compares what was added with the table, and a duplicate is routed or stops
    assert (
        "compare the out-of-table names each engineer reported, and the new identifiers in the "
        "merged diff" in text
    )
    assert "goes to a `software-engineer` under the same N = 3 budget, or stops the run" in text
    assert "a one-task level skips it" in text
    fan_out = _flat("patterns/fan-out-fan-in.md")
    assert f"({_NOTES_ANCHOR})" in fan_out


# --- the Tier-3 scenario -----------------------------------------------------------------------

_ONE_NAME = '''"""taskstore with blocked tasks."""
from __future__ import annotations
from dataclasses import dataclass, field
from itertools import count


@dataclass
class Task:
    id: int
    title: str
    done: bool = False
    blocked: bool = False


@dataclass
class TaskStore:
    _tasks: list = field(default_factory=list)
    _ids: count = field(default_factory=lambda: count(1))

    def add(self, title):
        if not title or not title.strip():
            raise ValueError("title must be non-empty")
        t = Task(id=next(self._ids), title=title.strip())
        self._tasks.append(t)
        return t.id

    def _find(self, task_id):
        for t in self._tasks:
            if t.id == task_id:
                return t
        raise KeyError(task_id)

    def block(self, task_id):
        self._find(task_id).blocked = True

    def unblock(self, task_id):
        self._find(task_id).blocked = False

    def complete(self, task_id):
        t = self._find(task_id)
        if t.blocked:
            raise ValueError("task is blocked")
        t.done = True

    def list(self, include_done=False, include_blocked=True):
        return [t for t in self._tasks
                if (include_done or not t.done) and (include_blocked or not t.blocked)]
'''

# What two engineers without shared notes produce: T1 stores `blocked`, T2 filters on its own
# `is_blocked`. Each task's own tests pass; the integrated behaviour does not.
_TWO_NAMES = _ONE_NAME.replace(
    "    blocked: bool = False\n", "    blocked: bool = False\n    is_blocked: bool = False\n"
).replace("(include_blocked or not t.blocked)", "(include_blocked or not t.is_blocked)")


def _phase(source: str) -> Callable[[str, str, Path], str]:
    def run(system: str, user: str, repo: Path) -> str:
        (repo / "taskstore.py").write_text(source, encoding="utf-8")
        return "done"

    return run


def test_the_scenario_is_registered_and_wired() -> None:
    scenario = SCENARIOS["parallel-names"]
    assert [p.skill for p in scenario.phases] == ["develop"]
    assert scenario_wiring(PLUGIN, scenario) == []


def test_the_seeded_plan_is_one_parallel_level_and_ready(tmp_path: Path) -> None:
    repo = prepare_scenario(PLUGIN, tmp_path, SCENARIOS["parallel-names"])
    plan = repo / "docs" / "sdlc" / "task-blocking" / "plan.md"
    done = subprocess.run(
        [sys.executable, "-E", str(PLUGIN / "bin" / "af.py"), "plan-batches", "--plan", str(plan)],
        capture_output=True, text=True, check=True,
    )
    assert '"levels": [["T1", "T2"]]' in done.stdout
    assert "blocked tasks" in (repo / "FEATURE_REQUEST.md").read_text(encoding="utf-8")


def test_one_consistent_name_passes(tmp_path: Path) -> None:
    results = run_scenario(
        PLUGIN, SCENARIOS["parallel-names"], run_phase=_phase(_ONE_NAME), workspace=tmp_path
    )
    assert spine_e2e.all_passed(results), [str(c) for r in results for c in r.checkpoints]


def test_two_names_for_one_thing_fail_both_name_and_runtime_checkpoints(tmp_path: Path) -> None:
    results = run_scenario(
        PLUGIN, SCENARIOS["parallel-names"], run_phase=_phase(_TWO_NAMES), workspace=tmp_path,
        retries=0,
    )
    by_name = {c.name: c for c in results[0].checkpoints}
    assert not by_name["one blocked-state field on Task"].passed
    assert "is_blocked" in by_name["one blocked-state field on Task"].detail
    assert not by_name["block() and include_blocked agree"].passed
    assert "include_blocked=False" in by_name["block() and include_blocked agree"].detail
    assert by_name["repo test suite passes"].passed  # the suite alone would not have caught it


def test_an_untouched_repo_fails_without_crashing(tmp_path: Path) -> None:
    repo = prepare_scenario(PLUGIN, tmp_path, SCENARIOS["parallel-names"])
    cps = check_parallel_names(repo, run_tests=False)
    assert [c.passed for c in cps] == [False, False]
    assert "[]" in cps[0].detail  # the baseline Task has no blocked field


@pytest.mark.parametrize("source", ["def broken(:\n", "X = 1\n"])
def test_a_file_without_a_task_class_is_a_named_failure(tmp_path: Path, source: str) -> None:
    (tmp_path / "taskstore.py").write_text(source, encoding="utf-8")
    cps = check_parallel_names(tmp_path, run_tests=False)
    assert cps[0].passed is False and cps[0].detail == "no Task class found"


def test_a_probe_that_hangs_is_a_named_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "taskstore.py").write_text(_ONE_NAME, encoding="utf-8")
    monkeypatch.setattr(spine_e2e, "PARALLEL_NAMES_PROBE", "import time\ntime.sleep(5)\n")
    real_run = subprocess.run

    def short(*args: Any, **kwargs: Any) -> Any:
        kwargs["timeout"] = 0.2
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", short)
    cps = check_parallel_names(tmp_path, run_tests=False)
    assert cps[1].passed is False and cps[1].detail == "probe timed out"
