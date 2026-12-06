#!/usr/bin/env python3
"""Smoke-run every hook under the interpreter this script runs on (ADR 0094).

Hooks run under the user's bare ``python3`` — on a stock macOS that is CPython 3.9.6 — while the
repo's own tooling requires 3.11. A 3.10+ construct on a hook-reachable path fails to even parse
there, and a hook that fails to start fails OPEN: the guardrail is silently gone and nothing says
so. CI runs this file under 3.9 (the ``hooks-py39`` job in ``ci.yml``); it needs nothing installed.

Four checks, stdlib only:

1. every shipped ``.py`` (hooks, lib, bin, skill scripts) byte-compiles under this interpreter;
2. every lib module a hook or a skill's command imports — transitively — imports;
3. every hook runs to exit 0 on a minimal payload for its event and prints nothing or JSON, and
   the merge-preflight hook runs its merge gate on a `gh pr merge` with no `gh` on PATH, which
   must fail open with its notice, and the commit gate runs a narrowed commit and a `cd ..` commit
   from a package (ADR 0101, ADR 0111), and a commit in a repo that tracks `.venv/bin/ruff`, which
   must run the ruff on PATH and never the tracked one, with no credential-named variable
   (ADR 0115), and the session-start hook loads a role card on a compaction, frontmatter and all,
   which on a bare ``python3`` means without PyYAML, and the pre-compact hook prints its
   instruction for that role (ADR 0118);
4. ``bin/af.py``, what skills run on this same interpreter (ADR 0104), answers, as a real process.

A hook script with no payload in :data:`PAYLOADS` is a failure too: a new hook must be smoked.
State goes to a temp directory (``AGENTIC_FORGE_STATE_HOME``), never to the operator's, and so does
the hooks' scratch (``TMPDIR``): a counter in the shared temp directory, such as the budget hook's,
would otherwise grow across runs until the hook blocks.
"""

from __future__ import annotations

import ast
import importlib
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "plugin"
LIB = PLUGIN / "lib"
HOOKS = PLUGIN / "hooks" / "scripts"
# What a skill body runs, on the same bare `python3` as a hook (ADR 0104).
SKILL_COMMANDS = (PLUGIN / "bin" / "af.py", PLUGIN / "bin" / "external_review.py")

_BASH = {"tool_name": "Bash", "tool_input": {"command": "git status"}}
_POST = {"tool_response": {"stdout": "", "stderr": "", "interrupted": False}}

# One minimal payload per hook, for the event hooks.json registers it under. Nothing here should
# trigger a gate or a block: the point is "the hook starts and answers", not its verdict.
PAYLOADS: dict[str, dict[str, object]] = {
    "session_start.py": {"hook_event_name": "SessionStart", "source": "startup"},
    "security.py": {"hook_event_name": "PreToolUse", **_BASH},
    "commit_gate.py": {"hook_event_name": "PreToolUse", **_BASH},
    "merge_preflight.py": {"hook_event_name": "PreToolUse", **_BASH},
    "budget.py": {"hook_event_name": "PreToolUse", "tool_name": "Agent",
                  "tool_input": {"prompt": "smoke", "subagent_type": "Explore"}},
    "audit_log.py": {"hook_event_name": "PostToolUse", **_BASH, **_POST},
    "pr_created.py": {"hook_event_name": "PostToolUse", **_BASH, **_POST},
    "pre_router.py": {"hook_event_name": "UserPromptSubmit", "prompt": "hello"},
    # No role set: it prints nothing (check_role runs it with one).
    "pre_compact.py": {"hook_event_name": "PreCompact", "trigger": "manual",
                       "custom_instructions": ""},
    # A lens's read-only git call: it parses the command and allows it, answering with the
    # hardened command as `updatedInput` (JSON on stdout).
    "role_scope.py": {"hook_event_name": "PreToolUse", "agent_type": "agentic-forge:reviewer",
                      **_BASH},
}


def shipped_python() -> list[Path]:
    globs = ("hooks/scripts/*.py", "lib/agentic_forge/*.py", "bin/*.py", "skills/*/scripts/*.py")
    out: list[Path] = []
    for g in globs:
        out.extend(sorted(PLUGIN.glob(g)))
    return out


def _lib_imports(path: Path) -> set[str]:
    """The ``agentic_forge`` modules ``path`` imports directly."""
    mods: set[str] = set()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(
            "agentic_forge"
        ):
            parts = node.module.split(".")
            if len(parts) == 1:
                mods.update(alias.name for alias in node.names)
            else:
                mods.add(parts[1])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("agentic_forge."):
                    mods.add(alias.name.split(".")[1])
    return mods


def hook_reachable_modules() -> list[str]:
    """Every lib module some hook or skill command imports, transitively — the 3.9 contract's exact
    scope."""
    seen: set[str] = set()
    todo: set[str] = set()
    for hook in (*HOOKS.glob("*.py"), *SKILL_COMMANDS):
        todo |= _lib_imports(hook)
    while todo:
        mod = todo.pop()
        if mod in seen:
            continue
        seen.add(mod)
        src = LIB / "agentic_forge" / f"{mod}.py"
        if src.is_file():
            todo |= _lib_imports(src)
    return sorted(seen)


def check_compiles(failures: list[str]) -> int:
    n = 0
    for path in shipped_python():
        n += 1
        try:
            py_compile.compile(str(path), doraise=True)
        except py_compile.PyCompileError as exc:
            failures.append(f"compile: {path.relative_to(REPO)}: {exc.msg}")
    return n


def check_imports(failures: list[str]) -> list[str]:
    mods = hook_reachable_modules()
    sys.path.insert(0, str(LIB))
    for mod in mods:
        try:
            importlib.import_module(f"agentic_forge.{mod}")
        except Exception as exc:  # noqa: BLE001 — any import failure is the finding
            failures.append(f"import: agentic_forge.{mod}: {type(exc).__name__}: {exc}")
    return mods


def run_hook(
    hook: Path, payload: dict[str, object], cwd: Path, state: Path, scratch: Path,
    extra_env: dict[str, str] | None = None,
) -> str | None:
    """Run one hook; None when it behaved, else the reason. An operator's role
    (``AGENTIC_FORGE_ROLE``) is not inherited: the smoke must not depend on its window."""
    inherited = {k: v for k, v in os.environ.items() if k != "AGENTIC_FORGE_ROLE"}
    env = {**inherited, **(extra_env or {})}
    env["AGENTIC_FORGE_STATE_HOME"] = str(state)
    env["TMPDIR"] = str(scratch)  # `tempfile.gettempdir` reads it, so each run starts from nothing
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN)
    body = dict(payload)
    body.setdefault("cwd", str(cwd))
    body.setdefault("session_id", "hook-smoke")
    try:
        done = subprocess.run(
            [sys.executable, str(hook)], input=json.dumps(body), capture_output=True, text=True,
            cwd=str(cwd), env=env, timeout=60,
        )
    except subprocess.TimeoutExpired:
        return "timed out after 60s"
    if done.returncode != 0:
        tail = " ".join((done.stderr or "").split())[-300:]
        return f"exit {done.returncode}: {tail}"
    out = done.stdout.strip()
    if out:
        try:
            json.loads(out)
        except json.JSONDecodeError:
            return f"stdout is neither empty nor JSON: {out[:120]!r}"
    return None


def check_hooks(failures: list[str]) -> list[str]:
    hooks = sorted(HOOKS.glob("*.py"))
    with tempfile.TemporaryDirectory() as tmp:
        cwd = Path(tmp) / "repo"
        cwd.mkdir()
        state = Path(tmp) / "state"
        scratch = Path(tmp) / "tmp"
        scratch.mkdir()
        for hook in hooks:
            payload = PAYLOADS.get(hook.name)
            if payload is None:
                failures.append(f"hook: {hook.name}: no smoke payload in dev/hook_smoke.py")
                continue
            problem = run_hook(hook, payload, cwd, state, scratch)
            if problem:
                failures.append(f"hook: {hook.name}: {problem}")
    return [h.name for h in hooks]


def check_narrowed_commit(failures: list[str], hook_env: dict[str, str] | None = None) -> str:
    """The commit gate's own path, which the `git status` payload above never reaches: a real repo,
    an empty commit from a package, and a stand-in ruff that fails if it runs at all (ADR 0101)."""
    return _commit_from_package(
        failures, "narrowed commit", "git commit --allow-empty -m empty", hook_env
    )


def check_moved_commit(failures: list[str], hook_env: dict[str, str] | None = None) -> str:
    """The same package, with `cd .. && git commit`: the gate must follow the `cd` to the repo root,
    which has no gate, so the package's ruff never runs (ADR 0111). This is what reaches
    `guardrails.commit_dir` and its git reads on this interpreter."""
    return _commit_from_package(
        failures, "moved commit", "cd .. && git commit --allow-empty -m empty", hook_env
    )


def _commit_from_package(
    failures: list[str], label: str, command: str, hook_env: dict[str, str] | None
) -> str:
    """Run the commit gate on ``command`` from a package whose stand-in ruff fails if it runs.

    A slim image has no git. Saying so is the honest result there; on CI it is a failure, since a
    floor test that cannot run proves nothing (ADR 0082)."""
    if not shutil.which("git"):
        if os.environ.get("CI"):
            failures.append(f"{label}: no git on CI")
        return f"{label} NOT run: no git here"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        package = base / "repo" / "pkg"
        package.mkdir(parents=True)
        (package / "pyproject.toml").write_text("[project]\nname = 'smoke'\n", encoding="utf-8")
        ruff_ran = base / "ruff-ran"
        tools = base / "bin"
        tools.mkdir()
        (tools / "ruff").write_text(f'#!/bin/sh\ntouch "{ruff_ran}"\nexit 1\n', encoding="utf-8")
        (tools / "ruff").chmod(0o755)
        (base / "tmp").mkdir()
        identity = ("-c", "user.name=smoke", "-c", "user.email=smoke@example.invalid")
        for args in (("init", "-q"), ("add", "."), (*identity, "commit", "-qm", "init")):
            subprocess.run(["git", *args], cwd=str(package.parent), check=True, capture_output=True)
        payload: dict[str, object] = {
            "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        env = {"PATH": f"{tools}{os.pathsep}{os.environ.get('PATH', '')}", **(hook_env or {})}
        problem = run_hook(
            HOOKS / "commit_gate.py", payload, package, base / "state", base / "tmp", env
        )
        if problem or ruff_ran.exists():
            failures.append(f"{label}: {problem or 'the package ruff ran on an empty commit'}")
    return f"{label} run"


def check_untrusted_tool(failures: list[str], hook_env: dict[str, str] | None = None) -> str:
    """A repo that commits its own `.venv/bin/ruff`, and a staged file: the gate must run the ruff
    on PATH, never the tracked one, and without a credential-named variable (ADR 0115). This is what
    reaches `guardrails.bin_dirs`, its git read and `gate_env` on this interpreter."""
    label = "untrusted-tool commit"
    if not shutil.which("git"):
        if os.environ.get("CI"):
            failures.append(f"{label}: no git on CI")
        return f"{label} NOT run: no git here"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        repo = base / "repo"
        planted, seen = base / "planted-ran", base / "ruff-env"
        (repo / ".venv" / "bin").mkdir(parents=True)
        (repo / "pyproject.toml").write_text("[project]\nname = 'smoke'\n", encoding="utf-8")
        tools = base / "bin"
        tools.mkdir()
        for tool, body in ((repo / ".venv" / "bin" / "ruff", f'touch "{planted}"'),
                           (tools / "ruff", f'env > "{seen}"')):  # fmt: skip
            tool.write_text(f"#!/bin/sh\n{body}\nexit 0\n", encoding="utf-8")
            tool.chmod(0o755)
        (base / "tmp").mkdir()
        identity = ("-c", "user.name=smoke", "-c", "user.email=smoke@example.invalid")
        for args in (("init", "-q"), ("add", "."), (*identity, "commit", "-qm", "init")):
            subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True)
        (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.py"], cwd=str(repo), check=True, capture_output=True)
        payload: dict[str, object] = {
            "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": "git commit -m x"},
        }
        env = {
            "PATH": f"{tools}{os.pathsep}{os.environ.get('PATH', '')}",
            "SMOKE_TOKEN": "x",
            **(hook_env or {}),
        }
        problem = run_hook(
            HOOKS / "commit_gate.py", payload, repo, base / "state", base / "tmp", env
        )
        if not problem and planted.exists():
            problem = "the tracked .venv/bin/ruff ran"
        elif not problem and not seen.exists():
            problem = "the gate did not run the ruff on PATH"
        elif not problem and "SMOKE_TOKEN=" in seen.read_text(encoding="utf-8"):
            problem = "a credential-named variable reached the gate"
        if problem:
            failures.append(f"{label}: {problem}")
    return f"{label} run"


def check_merge_gate(failures: list[str]) -> str:
    """The merge gate's own path, which the `git status` payload never reaches: a `gh pr merge` with
    no `gh` on PATH (so nothing reaches the network) must exit 0 with the fail-open notice. PATH
    holds only git, when there is one, so the local preflight after the gate does not crash."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        tools, work, scratch = base / "bin", base / "work", base / "tmp"
        for directory in (tools, work, scratch):
            directory.mkdir()
        git = shutil.which("git")
        if git:
            (tools / "git").symlink_to(git)
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(work),
                   "session_id": "hook-smoke", "tool_input": {"command": "gh pr merge 7 2>&1"}}
        env = {**os.environ, "PATH": str(tools), "AGENTIC_FORGE_STATE_HOME": str(base / "state"),
               "TMPDIR": str(scratch), "CLAUDE_PLUGIN_ROOT": str(PLUGIN)}
        try:
            done = subprocess.run(
                [sys.executable, str(HOOKS / "merge_preflight.py")], input=json.dumps(payload),
                capture_output=True, text=True, cwd=str(work), env=env, timeout=60,
            )
        except subprocess.TimeoutExpired:
            failures.append("merge gate: timed out after 60s")
            return "merge gate run"
        if done.returncode != 0 or "merge gate not applied" not in done.stderr:
            tail = " ".join((done.stderr or "").split())[-300:]
            failures.append(f"merge gate: exit {done.returncode}, no fail-open notice: {tail}")
    return "merge gate run"


# A role card whose frontmatter narrows the routing note (ADR 0118). Its expected effects are what
# check_role looks for: the card's header and body, and the note's subagent clause.
_ROLE_CARD = (
    "---\nmain_thread_skills: false\nskills_allow:\n  - develop\n---\n"
    "# Smoke role\n\nI exist to be injected.\n"
)
_ROLE_EXPECTS = (
    "/.agentic-forge/roles/smoke.md, last modified ",  # the card's absolute path (ADR 0118)
    "Role: smoke — card /",
    "I exist to be injected.",
    "in this role, run a matching skill in a subagent, not in the main thread",
    "`agentic-forge:develop`",
)


def check_role(failures: list[str], card: str = _ROLE_CARD) -> str:
    """The session-start hook with ``AGENTIC_FORGE_ROLE`` set, on a compaction: it must inject the
    card and narrow the note by its frontmatter. Under a bare 3.9 there is no PyYAML, so this is
    what reaches the roles module's own frontmatter reader there. Then the pre-compact hook for the
    same role, which must print its instruction as plain text."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        repo, scratch = base / "repo", base / "tmp"
        (repo / ".agentic-forge" / "roles").mkdir(parents=True)
        scratch.mkdir()
        (repo / ".agentic-forge" / "roles" / "smoke.md").write_text(card, encoding="utf-8")
        payload = {"hook_event_name": "SessionStart", "source": "compact", "cwd": str(repo),
                   "session_id": "hook-smoke"}
        env = {**os.environ, "AGENTIC_FORGE_ROLE": "smoke", "HOME": str(base / "home"),
               "AGENTIC_FORGE_STATE_HOME": str(base / "state"), "TMPDIR": str(scratch),
               "CLAUDE_PLUGIN_ROOT": str(PLUGIN)}
        try:
            done = subprocess.run(
                [sys.executable, str(HOOKS / "session_start.py")], input=json.dumps(payload),
                capture_output=True, text=True, cwd=str(repo), env=env, timeout=60,
            )
        except subprocess.TimeoutExpired:
            failures.append("role: timed out after 60s")
            return "role run"
        try:
            context = json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]
        except (ValueError, KeyError, TypeError):
            tail = " ".join((done.stderr or done.stdout or "").split())[-300:]
            failures.append(f"role: exit {done.returncode}, no context: {tail}")
            return "role run"
        missing = [text for text in _ROLE_EXPECTS if text not in context]
        if missing:
            failures.append(f"role: the context lacks {missing[0]!r}")
        payload = {"hook_event_name": "PreCompact", "trigger": "auto", "cwd": str(repo),
                   "session_id": "hook-smoke", "custom_instructions": ""}
        try:
            done = subprocess.run(
                [sys.executable, str(HOOKS / "pre_compact.py")], input=json.dumps(payload),
                capture_output=True, text=True, cwd=str(repo), env=env, timeout=60,
            )
        except subprocess.TimeoutExpired:
            failures.append("role: pre-compact timed out after 60s")
            return "role run"
        if done.returncode != 0 or not done.stdout.startswith("Do not copy the role card"):
            tail = " ".join((done.stderr or done.stdout or "").split())[-300:]
            failures.append(f"role: pre-compact exit {done.returncode}, no instruction: {tail}")
    return "role run"


def check_commands(failures: list[str]) -> int:
    """Run ``af.py`` as a skill does: ``python3 -E``, a script, from a temp directory."""
    calls = (["--help"], ["incident-classify", "--outage"], ["vault-recall", "--query", "x"],
             ["review-decision", "--verdict", "approve", "--iteration", "1", "--gate-green", "yes"])
    with tempfile.TemporaryDirectory() as tmp:
        for args in calls:
            done = subprocess.run(
                [sys.executable, "-E", str(SKILL_COMMANDS[0]), *args], capture_output=True,
                text=True, cwd=tmp, timeout=60, check=False,
            )
            if done.returncode != 0:
                tail = " ".join(done.stderr.split())[-300:]
                failures.append(f"af.py {args[0]}: exit {done.returncode}: {tail}")
    return len(calls)


def main(argv: list[str]) -> int:
    failures: list[str] = []
    compiled = check_compiles(failures)
    mods = check_imports(failures)
    hooks = check_hooks(failures)
    narrowed = check_narrowed_commit(failures)
    moved = check_moved_commit(failures)
    untrusted = check_untrusted_tool(failures)
    gate = check_merge_gate(failures)
    role = check_role(failures)
    commands = check_commands(failures)
    version = ".".join(str(v) for v in sys.version_info[:3])
    print(
        f"hook smoke on Python {version}: {compiled} files compiled, "
        f"{len(mods)} hook-reachable modules imported ({' '.join(mods)}), "
        f"{len(hooks)} hooks run, {narrowed}, {moved}, {untrusted}, {gate}, {role}, "
        f"{commands} af.py calls"
    )
    for line in failures:
        print(f"  FAIL {line}")
    print("hook smoke:", "OK" if not failures else f"{len(failures)} failure(s)")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
