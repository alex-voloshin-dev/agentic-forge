"""The hook smoke (dev/hook_smoke.py, ADR 0094) — CI runs it under Python 3.9, the floor the
field's bare ``python3`` gives; here it runs under the dev interpreter so a broken hook, a missing
payload or a non-JSON stdout fails Tier-0 before it fails 3.9."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "dev"))

import hook_smoke  # noqa: E402


def test_every_hook_has_a_smoke_payload() -> None:
    hooks = {p.name for p in hook_smoke.HOOKS.glob("*.py")}
    assert hooks == set(hook_smoke.PAYLOADS), "a new hook must be smoked: add its payload"


def test_hook_reachable_closure_is_the_3_9_contract() -> None:
    mods = hook_smoke.hook_reachable_modules()
    assert {"guardrails", "diagnostics", "settings", "vault", "pre_router", "role_scope"} <= set(
        mods
    )
    assert "agent_eval" not in mods  # the eval harness is dev-side, not on the hook path


def test_smoke_passes_under_this_interpreter(capsys: object) -> None:
    assert hook_smoke.main([]) == 0


def test_the_smoke_says_it_ran_the_narrowed_commit(capsys) -> None:
    assert hook_smoke.main([]) == 0
    assert "narrowed commit run" in capsys.readouterr().out


def test_the_smoke_runs_the_merge_gate_without_gh() -> None:
    failures: list[str] = []
    assert hook_smoke.check_merge_gate(failures) == "merge gate run"
    assert failures == []


def test_the_merge_gate_smoke_fails_without_the_notice(monkeypatch) -> None:
    """A gate that crashed, or never ran, prints no fail-open notice: the smoke must say so."""
    monkeypatch.setattr(hook_smoke, "HOOKS", hook_smoke.HOOKS.parent / "no-such-dir")
    failures: list[str] = []
    hook_smoke.check_merge_gate(failures)
    assert failures and failures[0].startswith("merge gate: exit")


def test_the_smoke_reaches_the_narrowed_commit_gate() -> None:
    failures: list[str] = []
    assert hook_smoke.check_narrowed_commit(failures) == "narrowed commit run"
    assert failures == []


def test_the_narrowed_commit_smoke_fails_when_the_gate_runs_on_an_empty_commit(monkeypatch) -> None:
    """The stand-in ruff exits 1, so a gate that did not narrow would block and be reported."""
    failures: list[str] = []
    hook_smoke.check_narrowed_commit(failures, hook_env={"GIT_DIR": "x"})  # the whole gate runs
    assert failures and "narrowed commit" in failures[0]


def test_the_smoke_reaches_the_moved_commit_gate() -> None:
    failures: list[str] = []
    assert hook_smoke.check_moved_commit(failures) == "moved commit run"
    assert failures == []


def test_the_moved_commit_smoke_fails_when_the_gate_stays_in_the_package() -> None:
    """With a git-steering variable in the hook's environment the gate keeps the start directory,
    so the package's failing ruff runs and the smoke reports it: the check can fail."""
    failures: list[str] = []
    hook_smoke.check_moved_commit(failures, hook_env={"GIT_DIR": "x"})
    assert failures and failures[0].startswith("moved commit")


def test_the_smoke_reaches_the_untrusted_tool_gate() -> None:
    failures: list[str] = []
    assert hook_smoke.check_untrusted_tool(failures) == "untrusted-tool commit run"
    assert failures == []


def test_the_untrusted_tool_smoke_fails_when_no_gate_runs() -> None:
    """With the gate skipped, PATH's ruff never runs and the smoke says so: the check can fail."""
    failures: list[str] = []
    hook_smoke.check_untrusted_tool(failures, hook_env={"AGENTIC_FORGE_SKIP_TEST_GATE": "1"})
    assert failures == ["untrusted-tool commit: the gate did not run the ruff on PATH"]


def test_the_untrusted_tool_smoke_says_when_there_is_no_git(monkeypatch) -> None:
    monkeypatch.setattr(hook_smoke.shutil, "which", lambda name: None)
    monkeypatch.delenv("CI", raising=False)
    failures: list[str] = []
    assert "NOT run" in hook_smoke.check_untrusted_tool(failures) and failures == []


@pytest.mark.parametrize(("ci", "fails"), [("true", True), (None, False)])
def test_no_git_says_so_and_fails_only_on_ci(monkeypatch, ci: str | None, fails: bool) -> None:
    monkeypatch.setattr(hook_smoke.shutil, "which", lambda name: None)
    if ci:
        monkeypatch.setenv("CI", ci)
    else:
        monkeypatch.delenv("CI", raising=False)
    failures: list[str] = []
    assert "NOT run" in hook_smoke.check_narrowed_commit(failures)
    assert bool(failures) is fails


def _budget_count(tmp: Path) -> str:
    """Run the budget hook through the smoke's own runner and read its counter."""
    cwd, state, scratch = tmp / "repo", tmp / "state", tmp / "scratch"
    for path in (cwd, state, scratch):
        path.mkdir(exist_ok=True)
    hook = hook_smoke.HOOKS / "budget.py"
    assert hook_smoke.run_hook(hook, hook_smoke.PAYLOADS["budget.py"], cwd, state, scratch) is None
    counters = list(scratch.glob("agentic-forge-budget-*"))
    assert len(counters) == 1  # the hook wrote to the run's own scratch directory
    return counters[0].read_text(encoding="utf-8").strip()


def test_the_budget_payload_spawns_with_the_current_tool_name() -> None:
    """Claude Code calls the subagent tool `Agent`; a smoke on `Task` alone hid that the budget
    never counted a spawn on it. `_budget_count` below then proves the hook counts this payload."""
    assert hook_smoke.PAYLOADS["budget.py"]["tool_name"] == "Agent"


def test_the_budget_counter_is_in_the_runs_own_scratch_directory(tmp_path: Path) -> None:
    assert _budget_count(tmp_path) == "1"
    assert _budget_count(tmp_path) == "2"  # same scratch, same session: it does count
    (tmp_path / "next-run").mkdir()
    assert _budget_count(tmp_path / "next-run") == "1"  # a new run starts from nothing


def test_repeated_smoke_runs_do_not_accumulate_in_the_shared_temp_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The whole smoke, past a hard cap of 1: this failed on any machine that had run it often.
    shared = tmp_path / "shared"
    shared.mkdir()
    monkeypatch.setenv("TMPDIR", str(shared))
    monkeypatch.setattr(tempfile, "tempdir", None)  # re-read TMPDIR, here and in the runs below
    assert tempfile.gettempdir() == str(shared)
    monkeypatch.setenv("AGENTIC_FORGE_SUBAGENT_HARD", "1")
    for _ in range(3):
        failures: list[str] = []
        hook_smoke.check_hooks(failures)
        assert failures == []
    assert os.listdir(shared) == []
