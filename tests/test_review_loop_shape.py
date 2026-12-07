"""The shared review-loop shape is a GATE, not a convention (ADR 0067).

Every skill below claims the same contract: fork a reviewer, run the external lens on **its own**
criteria, and exit through `handoff.review_loop_decision`. Nothing enforced that, and the gap has
already shipped twice — `product` was told to call the external reviewer while its `allowed-tools`
had no `Bash` (ADR 0060 §4), then `research` and `ux-design` the same way (ADR 0061). Both were
found by a human sweep, because Tier-0 checks structure, Tier-1 checks routing, and five of the
seven declare no Tier-2 at all.

The mapping is spelled out rather than derived: a skill silently passing the *wrong* kind would
fall back to the CODE criteria (`external_review.KINDS.get(kind, KINDS["code"])`) with every gate
still green.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_forge import external_review
from agentic_forge.frontmatter import parse as parse_frontmatter

PLUGIN = Path(__file__).resolve().parents[1] / "plugin"

# skill -> the external-reviewer kind it must use.
REVIEW_LOOP_SKILLS = {
    "research": "research",
    "product": "product",
    "architecture": "technical",
    "plan": "plan",
    "ux-design": "ux",
    "develop": "code",
    "marketing": "marketing",
}


def _skill(name: str) -> tuple[dict[str, object], str]:
    raw = (PLUGIN / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    fm, body = parse_frontmatter(raw)
    return fm, " ".join(body.split())  # normalise wrapping: the body wraps mid-sentence


@pytest.mark.parametrize("skill", sorted(REVIEW_LOOP_SKILLS))
def test_skill_can_reach_the_tools_its_body_calls(skill: str) -> None:
    # `allowed-tools` is a real restriction: without Bash the library calls in the body are dead
    # instructions, and without `Agent` the loop cannot spawn a reviewer.
    tools = str(_skill(skill)[0].get("allowed-tools", ""))
    assert "Bash" in tools, f"{skill} calls lib functions but cannot run them"
    assert "Agent" in tools, f"{skill} must spawn a reviewer"


@pytest.mark.parametrize("skill", sorted(REVIEW_LOOP_SKILLS))
def test_skill_exits_through_the_shared_rule(skill: str) -> None:
    body = _skill(skill)[1]
    assert 'af.py" review-decision --verdict' in body, f"{skill} skips the shared exit criterion"
    assert "escalate" in body, f"{skill} does not describe the escalate exit"


@pytest.mark.parametrize(("skill", "kind"), sorted(REVIEW_LOOP_SKILLS.items()))
def test_skill_passes_its_own_external_reviewer_kind(skill: str, kind: str) -> None:
    body = _skill(skill)[1]
    assert kind in external_review.KINDS, f"{kind} is not a real KINDS key"
    assert 'bin/external_review.py" --target' in body, f"{skill} must run the reviewer CLI"
    assert f"--kind {kind}" in body, f"{skill} must document --kind {kind}"


def _reviewer_calls() -> list[tuple[str, str]]:
    """Every line in a skill, reference or pattern that runs the reviewer CLI."""
    calls = []
    for path in sorted([*(PLUGIN / "skills").rglob("*.md"), *(PLUGIN / "patterns").rglob("*.md")]):
        for line in path.read_text(encoding="utf-8").splitlines():
            if 'bin/external_review.py"' in line:
                calls.append((str(path.relative_to(PLUGIN)), line))
    return calls


def test_every_documented_reviewer_call_names_the_repo() -> None:
    # The repo's own `external_reviewer.enabled: false` is read from --repo. Without it the CLI
    # reads the cwd's settings, and develop writes the diff outside the repo, so a repo that opted
    # out could have its diff sent anyway.
    calls = _reviewer_calls()
    assert len(calls) >= len(REVIEW_LOOP_SKILLS) + 3  # + deep-review and both review patterns
    missing = [where for where, line in calls if "--repo <" not in line]
    assert missing == [], f"reviewer calls without --repo: {missing}"


def test_every_kind_is_claimed_by_exactly_one_skill() -> None:
    # A kind nobody uses is dead criteria; two skills sharing one means a phase is reviewed on
    # another phase's failure modes.
    assert sorted(REVIEW_LOOP_SKILLS.values()) == sorted(external_review.KINDS)


# --- ADR 0070: the delivery contract is a gate too ---------------------------

DOC_PHASES = ("research", "product", "architecture", "plan", "ux-design", "marketing")


@pytest.mark.parametrize("skill", DOC_PHASES)
def test_doc_phase_references_the_delivery_pattern(skill: str) -> None:
    # The delivery procedure lives in one pattern rather than six bodies, so the only thing tying a
    # phase to it is a link. Nothing else would notice if a body lost it — and this contract class
    # has already shipped broken twice (ADR 0060 §4, 0061).
    assert "doc-delivery" in _skill(skill)[1], f"{skill} must link the delivery pattern"


@pytest.mark.parametrize("skill", DOC_PHASES)
def test_doc_phase_states_both_exit_branches(skill: str) -> None:
    body = _skill(skill)[1]
    assert "commit this phase's artifact" in body, f"{skill} must commit on proceed"
    assert "mark the feature PR a draft" in body, f"{skill} must re-draft the PR on escalate"


def test_the_delivery_pattern_documents_the_one_pr_rule() -> None:
    # The load-bearing choice: per-phase PRs would leave the next phase unable to read its input.
    pattern = (PLUGIN / "patterns" / "doc-delivery.md").read_text(encoding="utf-8")
    assert "per FEATURE" in pattern and "never per phase" in pattern


def test_every_loop_indexes_its_review_artifact_by_iteration(  # noqa: D103
) -> None:
    # A single fixed filename cannot hold a history — writing it each round overwrites the previous
    # one — so "persist each round" + "the history is auditable" are incompatible unless the
    # iteration is in the NAME. Field report: the writer invented its own convention and left a pile
    # of files behind (ADR 0071).
    for skill in (*REVIEW_LOOP_SKILLS,):
        body = _skill(skill)[1]
        assert "review-<artifact>-<iteration>.md" in body, f"{skill} must index the review file"
        assert "on `proceed` keep only the" in body, f"{skill} must state the cleanup rule"


def test_the_pattern_owns_the_persistence_contract() -> None:
    pattern = (PLUGIN / "patterns" / "review-loop.md").read_text(encoding="utf-8")
    assert "Persisting the loop" in pattern
    assert "One artifact per round" in pattern  # not one per lens
    assert "delete the earlier ones" in pattern  # the lifecycle the field report was missing
