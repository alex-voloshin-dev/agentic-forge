"""skill-factory's pruning tests (ADR 0117, R4).

The maintainer guidance names six concrete tests for a skill body and the rule that pruning keeps
every rule in exactly one place; skill-factory's build step points at them, and its Tier-2 case 1
asks for the completion criterion per step they require. These pin the tests' presence, not their
prose; the guidance's effect is measured by the skill's Tier-2.
"""

from __future__ import annotations

import json
from pathlib import Path

_FACTORY = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "skill-factory"


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_skill_guide_names_the_six_pruning_tests_and_the_keep_every_rule_rule() -> None:
    raw = (_FACTORY / "references" / "skill.md").read_text(encoding="utf-8")
    assert "\n## Pruning tests\n" in raw
    text = _flat(_FACTORY / "references" / "skill.md")
    for test in (
        "**Branch rule.**",
        "**A completion criterion per step.**",
        "**Leading words.**",
        "**The environment is the cache.**",
        "**Sediment.**",
        "**No-op sentences.**",
    ):
        assert test in text, test
    assert "Pruning removes words, never rules: each rule ends up in exactly one place" in text
    assert "grep `tests/` for it" in text


def test_the_build_step_points_at_the_pruning_tests() -> None:
    text = _flat(_FACTORY / "SKILL.md")
    assert "[pruning tests](references/skill.md#pruning-tests)" in text


def test_the_tier2_contract_asks_for_a_completion_criterion_per_step() -> None:
    cases = json.loads((_FACTORY / "evals" / "evals.json").read_text(encoding="utf-8"))["evals"]
    case1 = next(c for c in cases if c["id"] == 1)
    assert any("says what finishes it" in a for a in case1["assertions"])


_SKILLS = Path(__file__).resolve().parents[1] / "plugin" / "skills"


def test_the_pruning_pass_kept_the_guards_review_found_at_risk() -> None:
    # product's --gate-green reads only that prd.md validates, so its testability rule must stay
    # binding in the Definition of done (review of the first pass, ADR 0117).
    product = (_SKILLS / "product" / "SKILL.md").read_text(encoding="utf-8")
    dod = product[product.index("## Definition of done"):]
    assert "Every acceptance criterion is testable and every success metric measurable." in (
        " ".join(dod.split())
    )
    # pr-watch's Conflicts section resolves "if asked"; autonomous mode keeps saying it is the ask.
    pr_watch = _flat(_SKILLS / "pr-watch" / "SKILL.md")
    assert (
        "resolve it as [Conflicts](#conflicts) says (an autonomous-mode start is the ask), then "
        "push; do not merge a conflicted PR" in pr_watch
    )
