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
    # the scope rule: a later task's requirement is never a missing one
    assert "only the requirements of those tasks are in scope" in spec
    assert "never reported as missing" in spec
    assert "With no tasks named, the whole spec is in scope" in spec
    assert "quotes the spec line it rests on" in spec


def test_code_review_finds_the_spec_and_passes_its_path_to_the_reviewer() -> None:
    text = _flat("skills/code-review/SKILL.md")
    assert (
        '`python3 -E "${CLAUDE_PLUGIN_ROOT}/bin/af.py" artifact-home --repo <repo> '
        "--slug <feature-slug> --kind plan`" in text
    )
    assert "`documents.plan`, `documents.prd` and `documents.ux` with `exists` true" in text
    assert "pass the spec path(s) to the reviewer in its prompt" in text
    assert "the whole spec unless `develop` named its completed tasks" in text


def test_develop_passes_the_spec_path_and_the_completed_tasks_to_the_reviewer() -> None:
    text = _flat("skills/develop/SKILL.md")
    assert "**Pass the spec path(s) to the reviewer**" in text
    assert "`documents.plan`, `documents.prd` and `documents.ux` with `exists` true" in text
    assert "the task ids this level completed, or the whole spec at the last level" in text


def test_the_review_pattern_points_at_the_one_source_of_the_questions() -> None:
    text = _flat("patterns/multi-aspect-review.md")
    assert "[reviewer.md](../agents/reviewer.md#against-a-spec)" in text
    for skill in ("code-review", "develop"):
        assert "(../../agents/reviewer.md#against-a-spec)" in _flat(f"skills/{skill}/SKILL.md")


def test_the_reviewer_spec_cases_hand_the_role_the_spec_they_name() -> None:
    cases = {c["id"]: c for c in load_evals(_PLUGIN / "agents" / "evals" / "reviewer.evals.json")
             ["evals"]}
    for case_id in (6, 7, 8):
        case = cases[case_id]
        dests = [fixture_dest(rel) for rel in case["files"]]
        specs = [d for d in dests if d.endswith("/plan.md")]
        assert len(specs) == 1, case_id
        assert f"The spec is {specs[0]}" in case["prompt"], case_id
        assert any(d.endswith(".diff") for d in dests), case_id
    # the intermediate-level case names only the completed task, never the later ones
    assert "This level completed task T1." in cases[8]["prompt"]
    assert "T2" not in cases[8]["prompt"] and "T3" not in cases[8]["prompt"]
