#!/usr/bin/env python3
"""Tier-1b activation eval (ADR 0088): does a live Claude Code session invoke the skill unprompted?

Runs each on-listing skill's should_trigger prompts through a real ``claude -p`` session with the
plugin loaded, and scans the transcript for a ``Skill`` tool call naming that skill. Reports the
activation rate per skill and POOLED over the run; a MEASUREMENT by default — ``--min-activation``
gates the pooled rate (per-skill n is 4-9, too small to gate; ADR 0093). Wiring dry-run needs no
credentials.

Shipped skills only: the stand is a temp fixture repo with `--plugin-dir`, where the repository's
maintainer skills (`.claude/skills`, today `skill-factory`; ADR 0105) do not exist. Tier-1 measures
them; this does not, and its dry run checks the shipped listing alone.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO_ROOT / "plugin" / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _eval_cli  # noqa: E402
from agentic_forge import activation, models, roles  # noqa: E402
from agentic_forge.agent_eval import Runner  # noqa: E402

# The tools a real session has when deciding whether to reach for a skill or just do the work. The
# point is to let it do the work (Bash/Read/…) so a Skill call means it CHOSE the skill over that.
_ACTIVATION_TOOLS = "Skill,Bash,Read,Grep,Glob,Write,Edit"


def _cli_runner(
    plugin_dir: Path, model: str, max_turns: int, timeout: int, env: dict[str, str]
) -> Runner:
    def run(system: str, prompt: str, workdir: Path) -> str:  # pragma: no cover -- real CLI
        cmd = [
            "claude", "-p", prompt,
            "--plugin-dir", str(plugin_dir),
            "--output-format", "stream-json", "--verbose",
            "--allowedTools", _ACTIVATION_TOOLS,
            "--permission-mode", "bypassPermissions",
            "--max-turns", str(max_turns),
            "--setting-sources", "project",
        ]
        if model:
            cmd += ["--model", model]
        try:
            done = subprocess.run(
                cmd, cwd=str(workdir), capture_output=True, text=True, timeout=timeout,
                env={**roles.without_role(os.environ), **env},
            )
        except subprocess.TimeoutExpired as exc:
            # A session that ran out of `timeout` counts as a miss unless it had already invoked
            # the skill — so its partial transcript is kept (bytes on POSIX whatever the text
            # mode; it used to be dropped, so the Skill call and the session id went with it) and
            # the progress line shows "T", not nothing: two silent timeouts once read as two
            # `research` misses with no reason attached (ADR 0093).
            print("T", end="", flush=True, file=sys.stderr)
            out = exc.stdout
            return out.decode("utf-8", "replace") if isinstance(out, bytes) else (out or "")
        print(".", end="", flush=True, file=sys.stderr)
        return done.stdout

    return run


def _why_runner(
    plugin_dir: Path, model: str, timeout: int, env: dict[str, str]
) -> Callable[[str, str], str]:
    """Resume a miss's session and ask it why (the diagnostic of ADR 0090). One turn, no tools."""

    def ask(session_id: str, question: str) -> str:  # pragma: no cover -- real CLI
        cmd = [
            "claude", "-p", question, "--resume", session_id,
            "--plugin-dir", str(plugin_dir),
            "--output-format", "json", "--max-turns", "1", "--allowedTools", "",
            "--setting-sources", "project",
        ]
        if model:
            cmd += ["--model", model]
        done = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            env={**roles.without_role(os.environ), **env},
        )
        try:
            data = json.loads(done.stdout)
            return str(data.get("result", "")) if isinstance(data, dict) else done.stdout
        except json.JSONDecodeError:
            return done.stdout

    return ask


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Tier-1b: unprompted skill activation (ADR 0088).")
    parser.add_argument("--plugin", type=Path, default=_REPO_ROOT / "plugin")
    parser.add_argument("--skill", dest="skills", action="append")
    parser.add_argument("--runner", choices=["dry", "claude"], default="dry")
    parser.add_argument("--model", default=models.TIERS["default"])
    # 4, not 3: at 3 the cap stopped `develop` between reading the plan and invoking the skill
    # (ADR 0091) — investigate-first skills need one more turn to reach the decision.
    parser.add_argument("--max-turns", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument(
        "--empty-workdir", action="store_true",
        help="Run every prompt in an EMPTY temp dir (the condition of the first runs, kept only "
        "to reproduce them). Default: a fresh fixture repo per prompt (ADR 0090).",
    )
    parser.add_argument(
        "--ask-why", action="store_true",
        help="For every miss, resume the session and ask why it did the work by hand "
        "(the diagnostic of ADR 0090). Self-reports, bucketed and printed raw.",
    )
    parser.add_argument(
        "--env", action="append", default=[], metavar="KEY=VALUE",
        help="Environment for the sessions under test, e.g. AGENTIC_FORGE_PRE_ROUTER=1 — the "
        "condition you measured, made explicit. AGENTIC_FORGE_ROLE=<name> also seeds the fixture "
        "role card plugin/eval/fixtures/roles/<name>.md into each workspace and scores the main "
        "thread only: a Skill call made only inside a subagent is not a hit (ADR 0118).",
    )
    parser.add_argument(
        "--min-activation", type=float, default=None,
        help="Gate: fail when the rate POOLED over every prompt in the run is below this — one "
        "binomial, not seventeen (per-skill n is 4-9; the per-skill lines are a lens, ADR 0093). "
        "Omit to MEASURE only (the default).",
    )
    args = parser.parse_args(argv[1:])
    plugin_dir: Path = args.plugin.resolve()
    env = dict(kv.split("=", 1) for kv in args.env if "=" in kv)
    role = env.get("AGENTIC_FORGE_ROLE") or None
    problem = _role_problem(plugin_dir, role, args.empty_workdir, "HOME" in env)
    if problem:
        print(f"Tier-1b: {problem}", flush=True)
        return 2

    from agentic_forge import tier1_runner

    if args.runner == "dry":
        problems = tier1_runner.check_wiring(plugin_dir)  # no extra roots: shipped skills only
        for problem in problems:
            print(f"  - {problem}")
        print("\nDry-run:", "OK" if not problems else "problems found")
        return 0 if not problems else 1

    _eval_cli.warn_if_api_key_set(args.runner)
    # Claude Code's own skills (the fixture the Tier-1 built-in condition reads, ADR 0086): a BARE
    # `Skill(code-review)` in a live session is the built-in, not ours, so it scores as a collision
    # rather than a hit (M6). A namespaced call is a hit as before.
    builtins = frozenset(
        c.name
        for c in tier1_runner.load_extra_listing(
            plugin_dir / "eval" / "fixtures" / "claude-code-builtin-skills.json"
        )
    )
    run_fn = _cli_runner(plugin_dir, args.model, args.max_turns, args.timeout, env)
    ask = _why_runner(plugin_dir, args.model, args.timeout, env) if args.ask_why else None
    floor = args.min_activation
    gate = "measure only" if floor is None else f"pooled gate >= {floor}"
    stand = ", EMPTY workdir" if args.empty_workdir else ", fixture repo per prompt"
    cond = (f", env={env}" if env else "") + stand
    print(
        f"running Tier-1b activation via claude (model={args.model}, {gate}{cond})...",
        flush=True,
    )
    print(_eval_cli.provenance_line(_eval_cli.provenance(plugin_dir, args.model)), flush=True)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            counter = [0]

            def fresh_workspace() -> Path:  # pragma: no cover -- exercised by the lib's own test
                counter[0] += 1
                return activation.prepare_workspace(
                    plugin_dir, Path(tmp) / f"p{counter[0]}", role=role
                )

            reports = activation.run_activation(
                plugin_dir, run_fn, skills=args.skills,
                workdir=Path(tmp), ask_why=ask,
                workspace_factory=None if args.empty_workdir else fresh_workspace,
                builtins=builtins, role=role,
            )
    except Exception as exc:  # a crash (mis-wired plugin) — record, then fail
        print(f"Tier-1b ERROR — {exc}", flush=True)
        _eval_cli.record_failure("tier1b-activation", f"{type(exc).__name__}: {exc}")
        return 1

    verdict = activation.pooled(reports, args.min_activation)
    for report in sorted(reports, key=lambda r: r.rate):  # weakest first: the lens
        print(report.summary_line(), flush=True)
    for report in reports:  # a session that never ran is out of the rate, never out of sight
        for prompt, error in report.undetermined:
            print(f"  never ran [{report.skill}] {prompt[:60]}: {error}", flush=True)
        for prompt in report.collided:  # a bare call on a built-in's name: not ours, not by hand
            print(
                f"  bare-collided [{report.skill}] {prompt[:60]}: called `{report.skill}` bare, "
                "a name Claude Code's built-in owns too",
                flush=True,
            )
        collided = Counter(report.in_subagent_collided)
        for prompt in report.in_subagent:  # the main thread delegated; ADR 0118
            scored = _delegated_outcome(prompt, collided, bool(role))
            print(
                f"  in-subagent [{report.skill}] {prompt[:60]}: called `{report.skill}` only "
                f"inside a subagent ({scored})",
                flush=True,
            )
    print(f"\n{verdict.summary_line()}", flush=True)
    if not verdict.passed:
        _eval_cli.record_failure("tier1b-activation", "; ".join(verdict.reasons), kind="anomaly")
    if args.ask_why:
        _print_why(reports)
    return 0 if verdict.passed else 1


def _delegated_outcome(prompt: str, collided: Counter[str], role_run: bool) -> str:
    """How a prompt whose skill ran only inside a subagent was scored. Without a role it is a hit.
    In a role run the main thread decides: collided when it made a bare call on a built-in's name,
    a miss otherwise. ``collided`` holds the report's ``in_subagent_collided`` and is consumed one
    entry per call, so identical prompts get each label as often as it happened."""
    if not role_run:
        return "a hit"
    if collided[prompt] > 0:
        collided[prompt] -= 1
        return "collided: the main thread called a built-in's name bare"
    return "a miss: this role run scores the main thread"


def _role_problem(
    plugin_dir: Path, role: str | None, empty_workdir: bool, home_override: bool = False
) -> str:
    """Why a run with ``role`` cannot measure it, or "". A role session needs its card in the
    workspace, so a role with no fixture card, or a run in an empty directory, would only measure a
    session told "no card" (ADR 0118)."""
    if role is None:
        return ""
    if home_override:
        # The preflight below resolves the role with this process's HOME; a child given another
        # would read another user-level config, so the check would not be about the run (review
        # round 4).
        return (
            "AGENTIC_FORGE_ROLE cannot be combined with --env HOME=...: the role check uses "
            "this HOME"
        )
    if empty_workdir:
        return (
            "AGENTIC_FORGE_ROLE needs the fixture repo, where its card is seeded; drop "
            "--empty-workdir"
        )
    try:
        activation.role_fixture(plugin_dir, role)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    return _seeded_card_selected(plugin_dir, role)


def _seeded_card_selected(plugin_dir: Path, role: str) -> str:
    """"" if, in a workspace as the run builds it, the role resolves to the seeded fixture card.

    The sessions inherit this process's HOME, and so the operator's ~/.agentic-forge/config.json,
    whose user-level ``roles.dir`` wins over the workspace's (ADR 0118). HOME cannot be swapped for
    the sessions, since the CLI keeps its own login there, so the run is checked here instead and
    refused if another card would be measured (ADR 0118, review round 3)."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = activation.prepare_workspace(plugin_dir, Path(tmp), role=role)
        loaded = roles.load(repo, env={roles.ROLE_ENV: role})
        seeded = os.path.join(os.path.realpath(repo), ".agentic-forge", "roles", f"{role}.md")
        if loaded.role is not None and loaded.role.card == seeded:
            return ""
        found = loaded.role.card if loaded.role is not None else "no card"
        return (
            f"AGENTIC_FORGE_ROLE={role} would load {found}, not the seeded fixture card: a "
            "user-level roles.dir in ~/.agentic-forge/config.json takes precedence; unset it for "
            "the run"
        )


def _print_why(reports: list[activation.ActivationReport]) -> None:
    """The stated reasons: a bucket tally first, then every answer raw — the tally is a lens, the
    text is the evidence."""
    tally: dict[str, int] = {}
    for r in reports:
        for _, answer in r.why:
            b = activation.bucket_why(answer)
            tally[b] = tally.get(b, 0) + 1
    total = sum(tally.values())
    print(f"\n=== why the {total} misses did the work by hand (self-reported) ===")
    for b, n in sorted(tally.items(), key=lambda kv: -kv[1]):
        print(f"  {b:22} {n:3}  ({n / total:.0%})" if total else "")
    for r in reports:
        if not r.why:
            continue
        print(f"\n[{r.skill}]")
        for prompt, answer in r.why:
            flat = " ".join(answer.split())[:260]
            print(f"  - {prompt[:60]}\n      [{activation.bucket_why(answer)}] {flat}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
