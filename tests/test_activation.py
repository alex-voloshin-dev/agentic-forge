from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "plugin" / "lib"))
sys.path.insert(0, str(_REPO / "dev"))

from agentic_forge import activation  # noqa: E402
from agentic_forge.tier1_runner import load_triggers  # noqa: E402

PLUGIN = _REPO / "plugin"


def _stream(*blocks: dict) -> str:
    """A stream-json transcript: one assistant message per block dict."""
    return "\n".join(
        json.dumps({"type": "assistant", "message": {"content": [b]}}) for b in blocks
    )


def _skill_call(name: str) -> dict:
    return {"type": "tool_use", "name": "Skill", "input": {"skill": name}}


def _bash(cmd: str) -> dict:
    return {"type": "tool_use", "name": "Bash", "input": {"command": cmd}}


# --- skill_invoked ------------------------------------------------------------


def test_skill_invoked_matches_bare_and_namespaced() -> None:
    assert activation.skill_invoked(_stream(_skill_call("research")), "research")
    assert activation.skill_invoked(_stream(_skill_call("agentic-forge:research")), "research")
    # target may itself be namespaced (as run_activation could pass it)
    assert activation.skill_invoked(_stream(_skill_call("research")), "agentic-forge:research")


def test_a_session_that_only_did_the_work_did_not_activate() -> None:
    # the field shape: Bash/Read, never a Skill call
    stream = _stream(_bash("git show --stat HEAD"), _bash("git diff HEAD~1"))
    assert not activation.skill_invoked(stream, "code-review")


def test_naming_a_skill_in_prose_is_not_invoking_it() -> None:
    text = {"type": "text", "text": "The code-review skill would fit, but I'll just do it."}
    assert not activation.skill_invoked(_stream(text), "code-review")


def test_the_wrong_skill_call_is_not_a_hit() -> None:
    assert not activation.skill_invoked(_stream(_skill_call("develop")), "code-review")


def test_skill_invoked_tolerates_a_single_json_envelope() -> None:
    envelope = json.dumps(
        {"type": "assistant", "message": {"content": [_skill_call("plan")]}}
    )
    assert activation.skill_invoked(envelope, "plan")


def test_skill_invoked_ignores_unparseable_lines() -> None:
    stream = "not json\n" + _stream(_skill_call("release")) + "\n{partial"
    assert activation.skill_invoked(stream, "release")


# --- activation_rate / run_activation -----------------------------------------


def _router(by_prompt: dict[str, str]):
    """A fake session: returns a Skill call for prompts in the map, plain Bash otherwise."""

    def run(system: str, prompt: str, workdir: Path) -> str:
        name = by_prompt.get(prompt)
        return _stream(_skill_call(name)) if name else _stream(_bash("ls"))

    return run


def test_activation_rate_counts_only_invocations(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "research")
    # activate on the first prompt only
    run = _router({trig.should_trigger[0]: "research"})
    report = activation.activation_rate(trig, run, tmp_path, target="research")
    assert report.activated == 1 and report.prompts == len(trig.should_trigger)
    assert report.rate == 1 / report.prompts
    assert len(report.misses) == report.prompts - 1


def _report(skill: str, activated: int, prompts: int) -> activation.ActivationReport:
    return activation.ActivationReport(skill, activated, prompts, activated / prompts)


def test_the_gate_is_pooled_over_prompts_not_per_skill() -> None:
    """ADR 0093: per-skill n is 4-9, so the verdict is one binomial over the run. 3/5 and 5/5 pool
    to 8/10 = 0.800 — a per-skill floor of 0.8 would fail the first skill; the pooled gate at 0.8
    passes. 0/5 and 4/4 pool to 4/9 = 0.444 and fail with the reason on the line."""
    verdict = activation.pooled([_report("a", 3, 5), _report("b", 5, 5)], min_activation=0.8)
    assert (verdict.activated, verdict.prompts, verdict.rate, verdict.skills) == (8, 10, 0.8, 2)
    assert verdict.passed and verdict.gated and "PASS" in verdict.summary_line()
    assert verdict.mean_of_rates == 0.8  # printed beside the pooled rate, never gated
    short = activation.pooled([_report("a", 0, 5), _report("b", 4, 4)], min_activation=0.8)
    assert not short.passed and "0.444" in short.reasons[0] and "FAIL" in short.summary_line()


def test_pooled_without_a_floor_measures_and_never_fails() -> None:
    verdict = activation.pooled([_report("a", 0, 5)])
    assert verdict.passed and not verdict.gated and "----" in verdict.summary_line()
    empty = activation.pooled([], min_activation=0.5)
    assert empty.rate == 0.0 and not empty.passed  # a gated run that measured nothing fails


def test_run_activation_measures_all_and_a_subset(tmp_path: Path) -> None:
    def never(system: str, prompt: str, workdir: Path) -> str:
        return _stream(_bash("git status"))

    all_reports = activation.run_activation(PLUGIN, never, workdir=tmp_path)
    assert len(all_reports) > 1 and all(r.rate == 0.0 for r in all_reports)
    one = activation.run_activation(PLUGIN, never, skills=["plan"], workdir=tmp_path)
    assert [r.skill for r in one] == ["plan"]


def test_activation_measures_shipped_skills_only(tmp_path: Path) -> None:
    """The stand loads the plugin into a fresh fixture repo, where the repo's maintainer skills
    (`.claude/skills`, ADR 0105) do not exist — so `skill-factory` is not in the pooled rate,
    by construction rather than by accident. Tier-1 measures it instead."""
    asked: list[str] = []

    def never(system: str, prompt: str, workdir: Path) -> str:
        asked.append(prompt)
        return _stream(_bash("git status"))

    reports = activation.run_activation(PLUGIN, never, workdir=tmp_path)
    assert {r.skill for r in reports} == {t.name for t in load_triggers(PLUGIN)}
    assert "skill-factory" not in {r.skill for r in reports}
    factory = load_triggers(PLUGIN, [_REPO / ".claude" / "skills"])
    (sf,) = [t for t in factory if t.name == "skill-factory"]
    assert not set(sf.should_trigger) & set(asked)  # none of its prompts ran
    assert activation.run_activation(PLUGIN, never, skills=["skill-factory"]) == []


def test_summary_line_is_a_lens_without_a_verdict(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "plan")
    run = _router({})
    report = activation.activation_rate(trig, run, tmp_path, target="plan")
    line = report.summary_line()
    assert line.startswith("[plan] activation=0.000 (0/") and "FAIL" not in line


# --- ask why (ADR 0088, step 4) --------------------------------------------------------


def _init(sid: str) -> str:
    return json.dumps({"type": "system", "subtype": "init", "session_id": sid})


def test_session_id_of_reads_the_init_object() -> None:
    stream = _init("abc-123") + "\n" + _stream(_bash("ls"))
    assert activation.session_id_of(stream) == "abc-123"
    assert activation.session_id_of(_stream(_bash("ls"))) is None


def test_ask_why_is_called_only_for_misses_and_kept_beside_the_prompt(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "research")
    hit = trig.should_trigger[0]

    def run(system: str, prompt: str, workdir: Path) -> str:
        body = _skill_call("research") if prompt == hit else _bash("ls")
        return _init("sid-" + str(abs(hash(prompt)) % 1000)) + "\n" + _stream(body)

    asked: list[tuple[str, str]] = []

    def ask(sid: str, question: str) -> str:
        asked.append((sid, question))
        return "It looked simple enough to do directly."

    report = activation.activation_rate(
        trig, run, tmp_path, target="research", ask_why=ask
    )
    assert report.activated == 1
    assert len(report.why) == len(trig.should_trigger) - 1 == len(asked)
    assert all("agentic-forge:research" in q for _, q in asked)  # the skill it had available
    assert all(p != hit for p, _ in report.why)  # never asked about the hit
    assert activation.bucket_why(report.why[0][1]) == "task-is-simple"


def test_a_miss_without_a_session_id_is_never_silent(tmp_path: Path) -> None:
    """A transcript with no init line (the session never started, or a timeout cut it off first)
    cannot be resumed and asked — so the miss carries NO_SESSION as its reason instead of
    vanishing from the why-list (ADR 0093)."""
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "plan")

    def run(system: str, prompt: str, workdir: Path) -> str:
        return _stream(_bash("ls"))  # a turn happened, but no init line survived

    asked: list[str] = []
    report = activation.activation_rate(
        trig, run, tmp_path, target="plan", ask_why=lambda sid, q: asked.append(sid) or "x"
    )
    assert not asked and len(report.why) == len(trig.should_trigger)
    assert all(reason == activation.NO_SESSION for _, reason in report.why)


def _limit_hit(sid: str) -> str:
    """The transcript of a session the usage limit refused: an init line and an error result, no
    assistant turn — what 4 of 5 `research` sessions handed back on 2026-09-13."""
    result = {"type": "result", "subtype": "error", "is_error": True,
              "result": "You've hit your session limit · resets 4pm (America/New_York)"}
    return _init(sid) + "\n" + json.dumps(result)


def test_a_session_that_never_ran_is_neither_a_hit_nor_a_miss(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "research")
    hit = trig.should_trigger[0]

    def run(system: str, prompt: str, workdir: Path) -> str:
        return _stream(_skill_call("research")) if prompt == hit else _limit_hit("s")

    asked: list[str] = []
    report = activation.activation_rate(
        trig, run, tmp_path, target="research", ask_why=lambda sid, q: asked.append(sid) or "x"
    )
    n = len(trig.should_trigger)
    assert (report.activated, report.prompts, report.determined) == (1, n, 1)
    assert report.rate == 1.0 and not report.misses and not asked  # nothing to ask why
    assert len(report.undetermined) == n - 1
    assert all("session limit" in err for _, err in report.undetermined)
    assert f"(1/1; {n - 1} never ran)" in report.summary_line()
    assert not activation.session_ran("") and activation.session_error("") == "<no transcript>"


def test_pooled_fails_a_gated_run_whose_sessions_mostly_never_ran() -> None:
    dead = [("p", "limit")]
    thin = [_report("a", 5, 5), activation.ActivationReport("b", 0, 5, 0.0, undetermined=dead * 5)]
    verdict = activation.pooled(thin, min_activation=0.8)
    assert verdict.rate == 1.0 and verdict.determined == 5 and verdict.undetermined == 5
    assert not verdict.passed and "never ran" in verdict.reasons[0]  # 5 of 10 > 10%
    assert "5 of 10 never ran" in verdict.summary_line()
    stray = [_report("a", 9, 9), activation.ActivationReport("b", 4, 5, 1.0, undetermined=dead)]
    assert activation.pooled(stray, min_activation=0.8).passed  # 1 of 14: excluded, not a miss
    assert activation.pooled(thin).passed  # ungated: a measurement, reported as it is


def test_ask_why_failure_does_not_lose_the_measurement(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "plan")

    def run(system: str, prompt: str, workdir: Path) -> str:
        return _init("s1") + "\n" + _stream(_bash("ls"))

    def boom(sid: str, question: str) -> str:
        raise RuntimeError("resume failed")

    report = activation.activation_rate(
        trig, run, tmp_path, target="plan", ask_why=boom
    )
    assert report.rate == 0.0 and all("follow-up failed" in a for _, a in report.why)


@pytest.mark.parametrize(
    ("answer", "bucket"),
    [
        ("Invoking it felt like overhead for a small change.", "cost/overhead"),
        ("The request was straightforward so I did it directly.", "task-is-simple"),
        ("I did not notice the skill was available.", "not-noticed"),
        ("The skill did not apply to this kind of request.", "not-applicable"),
        ("Because.", "other"),
    ],
)
def test_bucket_why(answer: str, bucket: str) -> None:
    assert activation.bucket_why(answer) == bucket


# --- a real workspace per prompt (ADR 0090) --------------------------------------


def test_prepare_workspace_gives_a_prompt_something_to_work_on(tmp_path: Path) -> None:
    """The first runs used one empty temp dir for all 84 prompts; 36/36 stated reasons were
    "there was nothing to review / implement / audit". Now each prompt gets a repo with a
    history, a feature branch, a diff, and the plan."""
    import subprocess

    repo = activation.prepare_workspace(PLUGIN, tmp_path)
    assert (repo / "taskstore.py").is_file()
    assert (repo / "docs/sdlc/task-priorities/plan.md").is_file()

    def git(*a: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True).stdout

    assert git("branch", "--show-current").strip() == "feature/task-priorities"
    assert git("log", "--oneline", "main..HEAD").strip()  # a committed change on the branch
    assert git("diff", "--stat").strip()  # …and an unstaged edit
    assert "priority_of" in (repo / "taskstore.py").read_text(encoding="utf-8")
    assert not (repo / "__pycache__").exists()


def test_prepare_workspace_is_fresh_per_call(tmp_path: Path) -> None:
    a = activation.prepare_workspace(PLUGIN, tmp_path / "one")
    (a / "leftover.txt").write_text("from prompt one", encoding="utf-8")
    b = activation.prepare_workspace(PLUGIN, tmp_path / "two")
    assert not (b / "leftover.txt").exists()  # no cross-prompt contamination


def test_run_activation_uses_the_workspace_factory(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "plan")
    seen: list[Path] = []

    def run(system: str, prompt: str, workdir: Path) -> str:
        seen.append(workdir)
        return _stream(_bash("ls"))

    made = [0]

    def factory() -> Path:
        made[0] += 1
        return tmp_path / f"w{made[0]}"

    activation.activation_rate(
        trig, run, tmp_path, target="plan", workspace_factory=factory
    )
    assert made[0] == len(trig.should_trigger) and len(set(seen)) == len(seen)  # one fresh dir each


def test_prepare_workspace_seeds_a_valid_knowledge_vault(tmp_path: Path) -> None:
    """`knowledge` recall prompts ("have we decided on an auth approach? check our notes") need
    notes to check: a root MOC and two decisions, and the vault validates clean (audit C6b)."""
    from agentic_forge.vault import load_vault, validate_vault

    repo = activation.prepare_workspace(PLUGIN, tmp_path)
    assert validate_vault(repo) == []
    notes = load_vault(repo).notes
    assert {"moc", "task-priority-ordering", "auth-approach"} <= set(notes)
    assert "auth" in notes["auth-approach"].tags


# --- a bare call on a built-in's name is a collision, not a hit (eval audit M6) -----------------

BUILTINS = frozenset({"code-review", "security-review", "run", "simplify"})


def test_skill_call_three_outcomes() -> None:
    bare = _stream(_skill_call("code-review"))
    assert activation.skill_call(bare, "code-review", builtins=BUILTINS) == activation.COLLIDED
    assert activation.skill_call(bare, "code-review") == activation.HIT  # no builtins known
    namespaced = _stream(_skill_call("agentic-forge:code-review"))
    assert activation.skill_call(namespaced, "code-review", builtins=BUILTINS) == activation.HIT
    assert activation.skill_call(_stream(_skill_call("plan")), "plan", builtins=BUILTINS) == (
        activation.HIT
    )  # a bare name no built-in owns is ours
    assert activation.skill_call(_stream(_bash("ls")), "code-review", builtins=BUILTINS) == (
        activation.MISS
    )
    # a bare AND a namespaced call in one session: the namespaced one settles it
    both = _stream(_skill_call("code-review"), _skill_call("agentic-forge:code-review"))
    assert activation.skill_call(both, "code-review", builtins=BUILTINS) == activation.HIT


def test_skill_invoked_is_false_for_a_bare_collided_call() -> None:
    bare = _stream(_skill_call("security-review"))
    assert not activation.skill_invoked(bare, "security-review", builtins=BUILTINS)
    assert activation.skill_invoked(bare, "security-review")  # the pre-M6 reading, builtins unknown


def test_activation_rate_records_a_collision_apart_from_hits_and_misses(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "code-review")
    first, second = trig.should_trigger[0], trig.should_trigger[1]

    def run(system: str, prompt: str, workdir: Path) -> str:
        if prompt == first:
            return _init("s1") + "\n" + _stream(_skill_call("code-review"))  # bare: the built-in
        if prompt == second:
            return _stream(_skill_call("agentic-forge:code-review"))
        return _init("s2") + "\n" + _stream(_bash("git diff"))

    asked: list[str] = []
    report = activation.activation_rate(
        trig, run, tmp_path, target="code-review", builtins=BUILTINS,
        ask_why=lambda sid, q: asked.append(sid) or "by hand",
    )
    n = len(trig.should_trigger)
    assert report.activated == 1 and report.collided == [first]
    assert first not in report.misses and len(report.misses) == n - 2
    assert report.determined == n and report.rate == 1 / n  # in the denominator, not a hit
    assert "s1" not in asked  # never asked why it "did the work by hand": it did not
    assert f"(1/{n}; 1 bare-collided)" in report.summary_line()


def test_pooled_line_counts_collisions() -> None:
    reports = [
        activation.ActivationReport("code-review", 4, 5, 0.8, collided=["p"]),
        activation.ActivationReport("plan", 5, 5, 1.0),
    ]
    verdict = activation.pooled(reports, min_activation=0.8)
    assert verdict.collided == 1 and verdict.passed
    assert "(9/10 over 2 skill(s), mean of rates 0.900, 1 bare-collided)" in verdict.summary_line()


def test_run_activation_passes_builtins_through(tmp_path: Path) -> None:
    def bare_call(system: str, prompt: str, workdir: Path) -> str:
        return _stream(_skill_call("security-review"))

    (report,) = activation.run_activation(
        PLUGIN, bare_call, skills=["security-review"], workdir=tmp_path, builtins=BUILTINS
    )
    assert report.activated == 0 and len(report.collided) == report.prompts


# --- a role run scores the main thread (ADR 0118, amendment 2026-12-25) ---------------------------
# Claude Code marks a subagent's messages with `parent_tool_use_id` = the id of the `Agent` call
# that started it, and a main-thread message with null. The two lines below are trimmed from a live
# `claude -p --output-format stream-json --verbose` run (2.1.358) whose subagent ran `echo hi`.

_LIVE_MAIN = (
    '{"type": "assistant", "message": {"content": [{"type": "tool_use", '
    '"id": "toolu_01MDCcEXV9ZM6dpv16Gh5WXn", "name": "Agent", "input": {"description": '
    '"Run echo hi", "subagent_type": "general-purpose", "prompt": "Run the Bash command"}}]}, '
    '"parent_tool_use_id": null}'
)
_LIVE_SUB = (
    '{"type": "assistant", "message": {"content": [{"type": "tool_use", '
    '"id": "toolu_01CMbAvjz5J85dDnB2fTo6bz", "name": "Bash", "input": {"command": "echo hi"}}]}, '
    '"parent_tool_use_id": "toolu_01MDCcEXV9ZM6dpv16Gh5WXn", "agent_id": "a2cc630e542abef15"}'
)
_AGENT_ID = "toolu_01MDCcEXV9ZM6dpv16Gh5WXn"


def _line(block: dict, parent: object = None, *, key: bool = True) -> str:
    obj: dict = {"type": "assistant", "message": {"content": [block]}}
    if key:
        obj["parent_tool_use_id"] = parent
    return json.dumps(obj)


def _main(*blocks: dict) -> str:
    return "\n".join(_line(b) for b in blocks)


def _sub(*blocks: dict) -> str:
    return "\n".join(_line(b, _AGENT_ID) for b in blocks)


def _agent() -> dict:
    return {"type": "tool_use", "id": _AGENT_ID, "name": "Agent", "input": {"prompt": "do it"}}


def test_the_live_stream_shape_is_read_as_main_thread_and_subagent() -> None:
    main, sub = json.loads(_LIVE_MAIN), json.loads(_LIVE_SUB)
    assert not activation.in_subagent(main) and activation.in_subagent(sub)
    swapped = _LIVE_SUB.replace('"Bash", "input": {"command": "echo hi"}', '"Skill", "input": '
                                '{"skill": "agentic-forge:plan"}')
    stream = _LIVE_MAIN + "\n" + swapped
    assert activation.skill_call(stream, "plan") == activation.HIT
    assert activation.skill_call(stream, "plan", main_thread=True) == activation.MISS


@pytest.mark.parametrize(
    ("parent", "key", "subagent"),
    [
        ("toolu_01abc", True, True),  # the live shape: the Agent call's id
        (None, True, False),  # the live main-thread shape: null
        (None, False, False),  # absent (an older or a hand-built transcript)
        ("", True, False),  # empty: names no Agent call
        ("   ", True, False),  # blank: names none either
        (42, True, False),  # malformed: not a string, so no parent is named
        (["toolu_01abc"], True, False),
        ({"id": "toolu_01abc"}, True, False),
        (True, True, False),
    ],
)
def test_in_subagent_needs_a_non_empty_string_parent(parent: object, key: bool,
                                                     subagent: bool) -> None:
    """Only a non-empty string names the `Agent` call a message came from. Any other value is read
    as the main thread's: the field has no other shape, and reading an unknown as "a subagent did
    it" would credit the main thread with a restraint nobody saw."""
    obj = json.loads(_line(_skill_call("plan"), parent, key=key))
    assert activation.in_subagent(obj) is subagent
    outcome = activation.skill_call(json.dumps(obj), "plan", main_thread=True)
    assert outcome == (activation.MISS if subagent else activation.HIT)


def test_skill_call_on_the_main_thread_skips_subagent_calls_only() -> None:
    only_sub = _main(_agent()) + "\n" + _sub(_skill_call("agentic-forge:plan"))
    assert activation.skill_call(only_sub, "plan") == activation.HIT  # the pre-role reading
    assert activation.skill_call(only_sub, "plan", main_thread=True) == activation.MISS
    on_main = _main(_skill_call("agentic-forge:plan"))
    assert activation.skill_call(on_main, "plan", main_thread=True) == activation.HIT
    # a bare built-in name on the main thread is still a collision, a subagent's hit aside
    mixed = _main(_skill_call("code-review")) + "\n" + _sub(_skill_call("code-review"))
    assert activation.skill_call(mixed, "code-review", builtins=BUILTINS, main_thread=True) == (
        activation.COLLIDED
    )


def _asker(asked: list[str]):
    def ask(sid: str, question: str) -> str:
        asked.append(sid)
        return "by hand"

    return ask


def _by_prompt(trig, streams: dict[str, str], default: str):
    def run(system: str, prompt: str, workdir: Path) -> str:
        return _init("s-" + str(len(prompt))) + "\n" + streams.get(prompt, default)

    return run


def test_a_skill_run_only_in_a_subagent_misses_a_role_run_and_hits_a_plain_one(
    tmp_path: Path,
) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "plan")
    n = len(trig.should_trigger)
    delegated = _main(_agent()) + "\n" + _sub(_skill_call("agentic-forge:plan"))
    run = _by_prompt(trig, {}, delegated)
    asked: list[str] = []
    ask = _asker(asked)

    plain = activation.activation_rate(trig, run, tmp_path, target="plan", ask_why=ask)
    assert (plain.activated, plain.rate, plain.misses) == (n, 1.0, [])
    assert plain.in_subagent == list(trig.should_trigger)
    assert (plain.main_thread, plain.anywhere) == (0, n)

    role = activation.activation_rate(
        trig, run, tmp_path, target="plan", ask_why=ask, role="coordinator"
    )
    assert (role.activated, role.rate, role.role) == (0, 0.0, "coordinator")
    assert role.misses == list(trig.should_trigger) == role.in_subagent
    assert (role.main_thread, role.anywhere) == (0, n)
    assert not asked and not role.why  # it did not "do the work directly": not asked why
    assert role.summary_line() == (
        f"[plan] main-thread activation=0.000 (0/{n}; main thread 0, anywhere {n})"
    )
    assert plain.summary_line() == f"[plan] activation=1.000 ({n}/{n}; main thread 0, anywhere {n})"


def test_a_main_thread_hit_scores_the_same_with_and_without_a_role(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "plan")
    n = len(trig.should_trigger)
    run = _by_prompt(trig, {}, _main(_skill_call("agentic-forge:plan")))
    for role in (None, "coordinator"):
        report = activation.activation_rate(trig, run, tmp_path, target="plan", role=role)
        assert (report.activated, report.rate, report.in_subagent) == (n, 1.0, [])
        assert report.main_thread == report.anywhere == n
        assert "anywhere" not in report.summary_line()  # the counts agree: one number shown
    plain = activation.activation_rate(trig, run, tmp_path, target="plan")
    assert plain.summary_line() == f"[plan] activation=1.000 ({n}/{n})"  # unchanged with no role


def test_a_mixed_run_counts_each_thread(tmp_path: Path) -> None:
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "plan")
    p = trig.should_trigger
    n = len(p)
    streams = {
        p[0]: _main(_skill_call("agentic-forge:plan")),  # main thread
        p[1]: _main(_agent()) + "\n" + _sub(_skill_call("agentic-forge:plan")),  # subagent only
        # both: the main thread called it too, so it is a main-thread hit
        p[2]: _main(_skill_call("plan"), _agent()) + "\n" + _sub(_skill_call("plan")),
    }
    run = _by_prompt(trig, streams, _main(_bash("ls")))  # the rest: by hand
    asked: list[str] = []
    ask = _asker(asked)

    role = activation.activation_rate(
        trig, run, tmp_path, target="plan", role="coordinator", ask_why=ask
    )
    assert (role.activated, role.main_thread, role.anywhere) == (2, 2, 3)
    assert role.in_subagent == [p[1]] and p[1] in role.misses and len(role.misses) == n - 2
    assert len(role.why) == len(asked) == n - 3  # asked for the by-hand misses only
    plain = activation.activation_rate(trig, run, tmp_path, target="plan")
    assert (plain.activated, plain.main_thread, plain.anywhere) == (3, 2, 3)
    assert plain.in_subagent == [p[1]] and p[1] not in plain.misses

    verdict = activation.pooled([role])
    assert verdict.role == "coordinator" and (verdict.main_thread, verdict.anywhere) == (2, 3)
    assert verdict.summary_line().startswith(
        f"pooled ----  role=coordinator main-thread activation={2 / n:.3f} (2/{n} over 1 skill(s)"
    )
    assert ", main thread 2, anywhere 3)" in verdict.summary_line()
    plain_verdict = activation.pooled([plain], min_activation=0.0)
    assert plain_verdict.role is None and plain_verdict.in_subagent == 1
    assert plain_verdict.summary_line().endswith(", main thread 2, anywhere 3)")


def test_pooled_refuses_reports_of_different_roles() -> None:
    a = activation.ActivationReport("a", 1, 1, 1.0, role="coordinator")
    b = activation.ActivationReport("b", 1, 1, 1.0)
    with pytest.raises(ValueError, match="different roles"):
        activation.pooled([a, b])
    assert "anywhere" not in activation.pooled([a]).summary_line()  # agree: one number


def test_run_activation_passes_the_role_through(tmp_path: Path) -> None:
    def delegated(system: str, prompt: str, workdir: Path) -> str:
        return _main(_agent()) + "\n" + _sub(_skill_call("agentic-forge:plan"))

    (report,) = activation.run_activation(
        PLUGIN, delegated, skills=["plan"], workdir=tmp_path, role="coordinator"
    )
    assert report.role == "coordinator" and report.activated == 0
    assert report.anywhere == report.prompts
    (plain,) = activation.run_activation(PLUGIN, delegated, skills=["plan"], workdir=tmp_path)
    assert plain.role is None and plain.activated == plain.prompts


def test_a_role_run_scores_a_bare_builtin_call_on_the_main_thread_as_collided(
    tmp_path: Path,
) -> None:
    """Review round 1: the main thread called `Skill(code-review)` bare (the built-in's name) and
    its subagent called ours namespaced. A role run scores the main thread, so the prompt is
    collided, not a miss, and it is not asked why; it is still listed as delegated. With no role it
    is a hit."""
    trig = next(t for t in load_triggers(PLUGIN) if t.name == "code-review")
    first = trig.should_trigger[0]
    both = (
        _main(_skill_call("code-review"), _agent()) + "\n"
        + _sub(_skill_call("agentic-forge:code-review"))
    )
    run = _by_prompt(trig, {first: both}, _main(_bash("git diff")))
    asked: list[str] = []
    role = activation.activation_rate(
        trig, run, tmp_path, target="code-review", builtins=BUILTINS, role="coordinator",
        ask_why=_asker(asked),
    )
    n = len(trig.should_trigger)
    assert role.collided == [first] and role.in_subagent == [first]
    assert role.in_subagent_collided == [first]
    assert first not in role.misses and len(role.misses) == n - 1 == len(asked)
    assert (role.activated, role.main_thread, role.anywhere) == (0, 0, 1)
    plain = activation.activation_rate(
        trig, run, tmp_path, target="code-review", builtins=BUILTINS
    )
    assert plain.activated == 1 and plain.collided == [] and plain.in_subagent == [first]
    assert plain.in_subagent_collided == []


def test_identical_prompts_are_asked_why_on_their_own_outcome(tmp_path: Path) -> None:
    """Review round 1: the why-skip follows each session's outcome, not the prompt's text. Two
    identical prompts: the first session delegates (not asked), the second does the work by hand
    (asked), though the text matches a delegated prompt."""
    from agentic_forge.tier1_runner import SkillTrigger

    prompt = "Build the next step from the plan"
    trig = SkillTrigger("plan", {}, [prompt, prompt], [])
    sessions = iter([
        _init("s-delegated") + "\n" + _main(_agent()) + "\n" + _sub(_skill_call("plan")),
        _init("s-by-hand") + "\n" + _main(_bash("ls")),
    ])

    def run(system: str, p: str, workdir: Path) -> str:
        return next(sessions)

    asked: list[str] = []
    report = activation.activation_rate(
        trig, run, tmp_path, target="plan", role="coordinator", ask_why=_asker(asked)
    )
    assert report.misses == [prompt, prompt] and report.in_subagent == [prompt]
    assert asked == ["s-by-hand"] and len(report.why) == 1


def test_a_subagent_bare_builtin_call_is_not_asked_why(tmp_path: Path) -> None:
    """Review round 2: a role run where only a subagent made a bare built-in call is a main-thread
    miss, but the session did not do the work by hand, so it is not asked why."""
    from agentic_forge.tier1_runner import SkillTrigger

    prompt = "Review this change"
    trig = SkillTrigger("code-review", {}, [prompt], [])

    def run(system: str, p: str, workdir: Path) -> str:
        sub = _sub(_skill_call("code-review"))
        return _init("s-sub-builtin") + "\n" + _main(_agent()) + "\n" + sub

    asked: list[str] = []
    report = activation.activation_rate(
        trig, run, tmp_path, target="code-review", role="coordinator", builtins=BUILTINS,
        ask_why=_asker(asked),
    )
    assert report.misses == [prompt] and report.in_subagent == []
    assert asked == [] and report.why == []
