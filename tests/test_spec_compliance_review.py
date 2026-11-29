"""The spec-compliance check in review (ADR 0117, R2): the reviewer role checks a diff against a
named plan, PRD or ux-spec, and the two orchestrators that delegate to it, code-review and develop,
tell the session to hand it the spec path(s) and the scope.

These pin the instructions that carry the contract (what the orchestrator passes, what the role
checks), not the prose around them. Whether the role then does it is Tier-2 (reviewer cases 6-8).
"""

from __future__ import annotations

import re
from pathlib import Path

from agentic_forge.evals import fixture_dest, load_evals

_PLUGIN = Path(__file__).resolve().parents[1] / "plugin"


def _flat(relative: str) -> str:
    """A document's text as one line, so a pinned instruction reads across line breaks."""
    return " ".join((_PLUGIN / relative).read_text(encoding="utf-8").split())


def _section(relative: str, heading: str) -> str:
    text = (_PLUGIN / relative).read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, f"{relative}: no '## {heading}' section"
    return " ".join(match.group(1).split())


def test_the_reviewer_role_states_the_three_checks_the_scope_and_the_quote() -> None:
    spec = _section("agents/reviewer.md", "Against a spec")
    for kind in ("**Missing or partial**", "**Not asked for**", "**Implemented wrong**"):
        assert kind in spec
    # the scope rule: cumulative over the levels done, and a later task's requirement is never a
    # missing one
    assert "When the caller names the tasks completed so far" in spec
    assert "that level's and every earlier level's" in spec
    assert "only the requirements of those tasks are in scope" in spec
    assert "the diff runs from the run's starting base" in spec
    assert "code for any of them is asked for, whichever level wrote it" in spec
    assert "never reported as missing" in spec
    assert "With no tasks named, the whole spec is in scope" in spec
    assert "quotes the spec line it rests on" in spec
    # coverage is judged against the resulting tree, not the diff (resumed runs, follow-up PRs)
    assert "Judge coverage against the **resulting source tree**" in spec
    assert "a requirement met by code the diff did not touch is met" in spec
    assert "Use the diff to find what the change adds and what it breaks" in spec
    assert "a requirement in scope the diff does not implement" not in spec
    # ...but only for a code change: a document review checks traceability and expects no code
    assert "**A code change (a diff): requirement coverage.**" in spec
    assert "**A document (a design, plan, PRD or ux-spec under review): traceability.**" in spec
    assert "No code is expected: a requirement not yet built is not missing" in spec
    assert spec.index("**A code change (a diff)") < spec.index("**resulting source tree**")
    assert spec.index("**resulting source tree**") < spec.index("**A document (a design")


def test_code_review_finds_the_spec_and_passes_its_path_to_the_reviewer() -> None:
    text = _flat("skills/code-review/SKILL.md")
    assert (
        '`python3 -E "${CLAUDE_PLUGIN_ROOT}/bin/af.py" artifact-home --repo <tree> '
        "--slug <feature-slug> --kind plan`" in text
    )
    # a PR's spec is read at the reviewed head, not from the local checkout
    assert (
        "**for a pull request, a detached worktree of the reviewed head** "
        "(`git worktree add --detach <dir> <sha>`" in text
    )
    assert "so a spec the PR adds or changes is read as the PR has it" in text
    assert "`<tree>`, the source it judges coverage against" in text
    assert "`documents.plan`, `documents.prd` and `documents.ux` with `exists` true" in text
    assert "pass the spec path(s) to the reviewer in its prompt" in text
    assert (
        "the whole spec unless the caller (develop or the user) names the tasks the change"
        in text
    )
    assert "When a plan, PRD or ux-spec exists and the slug is known" in text


def test_develop_reviews_a_cumulative_diff_against_the_tasks_done_so_far() -> None:
    text = _flat("skills/develop/SKILL.md")
    # the run's start is recorded once, and every review diffs from it
    assert "Before the first level, record the base branch's revision as `<start>`" in text
    assert "`git -C <repo> add -A && git -C <repo> diff --staged <start>`" in text
    assert "`git -C <repo> diff --staged`" not in text  # the per-level diff is gone
    assert "**Pass the spec path(s) to the reviewer**" in text
    assert "the integrated base's path as the source tree it judges coverage against" in text
    # intermediate: plan.md only, with every task completed so far
    assert (
        "after an intermediate level, step 1's `documents.plan` (its `arg`) with the ids of the "
        "tasks completed so far, this level's and every earlier one's" in text
    )
    # last level: the whole spec; PRD and ux-spec only there
    assert (
        "at the last level, each of `documents.plan`, `documents.prd` and `documents.ux` with "
        "`exists` true, with the whole spec in scope" in text
    )
    assert "A PRD or ux-spec has no task ids, so it is checked only at the last level." in text


def test_the_review_pattern_points_at_the_one_source_of_the_questions() -> None:
    text = _flat("patterns/multi-aspect-review.md")
    assert "[reviewer.md](../agents/reviewer.md#against-a-spec)" in text
    for skill in ("code-review", "develop"):
        assert "(../../agents/reviewer.md#against-a-spec)" in _flat(f"skills/{skill}/SKILL.md")


def test_the_reviewer_spec_cases_hand_the_role_the_spec_they_name() -> None:
    cases = {c["id"]: c for c in load_evals(_PLUGIN / "agents" / "evals" / "reviewer.evals.json")
             ["evals"]}
    for case_id in (6, 7, 8, 9, 10):
        case = cases[case_id]
        dests = [fixture_dest(rel) for rel in case["files"]]
        specs = [d for d in dests if d.endswith("/plan.md")]
        assert len(specs) == 1, case_id
        assert f"The spec is {specs[0]}" in case["prompt"], case_id
        assert any(d.endswith(".diff") for d in dests), case_id
    # the intermediate-level cases name only the tasks completed so far, never the later ones
    assert "Tasks completed so far: T1 (this level)." in cases[8]["prompt"]
    assert "T2" not in cases[8]["prompt"] and "T3" not in cases[8]["prompt"]
    assert "Tasks completed so far: T1 (level 1) and T2 (this level)." in cases[9]["prompt"]
    assert "T3" not in cases[9]["prompt"]
    for case_id in (8, 9):
        assert "from the run's starting base" in cases[case_id]["prompt"]


def test_the_level_two_diff_is_cumulative_and_leaves_the_later_task_undone() -> None:
    fixtures = _PLUGIN / "eval" / "fixtures" / "reviewer"
    level2 = (fixtures / "case9" / "change.diff").read_text(encoding="utf-8")
    assert '+    priority: str = "normal"' in level2  # T1, written at level 1, is in the diff
    assert "+        return sorted(tasks, key=lambda t: _RANK[t.priority])" in level2  # T2
    assert "cli.py" not in level2  # T3 is not due yet


def test_the_follow_up_case_has_a_requirement_met_only_by_untouched_code() -> None:
    fixtures = _PLUGIN / "eval" / "fixtures" / "reviewer" / "case10"
    diff = (fixtures / "change.diff").read_text(encoding="utf-8")
    source = (fixtures / "tree" / "taskstore.py").read_text(encoding="utf-8")
    added = [ln for ln in diff.splitlines() if ln.startswith("+")]
    # T1 is in the tree the reviewer is given...
    assert 'priority: str = "normal"' in source and "if priority not in PRIORITIES" in source
    # ...and nowhere in what the diff adds
    assert not any("priority: str" in ln or "not in PRIORITIES" in ln for ln in added)
    assert any("sorted(tasks, key=lambda t: _RANK[t.priority])" in ln for ln in added)  # T2


def test_the_design_case_has_a_spec_and_a_design_but_no_implementation() -> None:
    cases = {c["id"]: c for c in load_evals(_PLUGIN / "agents" / "evals" / "reviewer.evals.json")
             ["evals"]}
    case = cases[11]
    dests = [fixture_dest(rel) for rel in case["files"]]
    assert "docs/sdlc/task-priorities/tech-design.md" in dests
    assert "docs/sdlc/task-priorities/prd.md" in dests
    assert not any(d.endswith(".diff") for d in dests)  # a document review, not a code change
    assert "The spec is docs/sdlc/task-priorities/prd.md" in case["prompt"]
    source = (_PLUGIN / "eval" / "fixtures" / "reviewer" / "case11" / "tree" / "taskstore.py")
    code = "\n".join(
        ln for ln in source.read_text(encoding="utf-8").splitlines()
        if not ln.lstrip().startswith(("#", '"', "The current"))
    )
    assert "priority" not in code  # nothing of the PRD is implemented


def test_the_new_field_is_added_last_so_positional_construction_still_works() -> None:
    fixtures = _PLUGIN / "eval" / "fixtures" / "reviewer"
    for case in ("case8", "case9"):
        diff = (fixtures / case / "change.diff").read_text(encoding="utf-8")
        assert '     done: bool = False\n+    priority: str = "normal"\n' in diff, case
