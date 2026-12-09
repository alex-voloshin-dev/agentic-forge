from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from agentic_forge import handoff
from agentic_forge.handoff import (
    ARTIFACT_TYPES,
    SCHEMAS,
    Artifact,
    HandoffError,
    load_artifact,
    parse_artifact,
    schema_for,
    validate_header,
)

# --- valid headers per artifact type -------------------------------------------------

VALID_HEADERS: dict[str, dict] = {
    "research-brief": {
        "type": "research-brief",
        "feature": "search",
        "status": "draft",
        "date": "2026-06-20",
        "sources": ["https://example.com/a", "https://example.com/b"],
    },
    "prd": {
        "type": "prd",
        "feature": "search",
        "status": "approved",
        "goals": ["Find results fast"],
        "non_goals": ["Personalization"],
        "metrics": ["p95 < 200ms"],
        "acceptance": ["Query returns ranked results"],
    },
    "tech-design": {
        "type": "tech-design",
        "feature": "search",
        "status": "in-review",
        "decisions": ["Use an inverted index"],
        "components": ["indexer", "query-api"],
        "risks": ["Index staleness"],
    },
    "plan": {
        "type": "plan",
        "feature": "search",
        "status": "approved",
        "tasks": [
            {"id": "T1", "title": "Build indexer"},
            {"id": "T2", "deps": ["T1"], "title": "Build query API"},
        ],
        "checkpoints": ["Indexer green"],
        "deferred": ["Faceted search"],
    },
    "review": {
        "type": "review",
        "target": "docs/sdlc/search/tech-design.md",
        "iteration": 1,
        "verdict": "changes",
        "findings": [
            {"severity": "major", "location": "tech-design.md#cache", "suggestion": "Add TTL"}
        ],
    },
    "test-strategy": {
        "type": "test-strategy",
        "feature": "search",
        "status": "draft",
        "scope": "The new ranking parameter",
        "risks": ["Ranking regressions", {"risk": "latency", "mitigation": "cache"}],
        "test_levels": ["unit", "integration", "e2e"],
        "cases": ["empty query", "huge query"],
    },
    "release": {
        "type": "release",
        "feature": "search",
        "status": "final",
        "version": "1.4.0",
        "changelog": [{"group": "Added", "items": ["Ranking param"]}, "Fixed: cache TTL"],
        "breaking": [],
        "date": "2026-06-24",
    },
    "incident": {
        "type": "incident",
        "severity": "sev2",
        "status": "mitigating",
        "impact": "Search latency p95 > 2s for 8% of users",
        "timeline": [{"at": "10:02", "event": "alert fired"}, "10:15 mitigation applied"],
        "remediation": ["Roll back ranking change"],
        "action_items": ["Add a latency canary"],
    },
    "deploy-status": {
        "type": "deploy-status",
        "environment": "production",
        "pipeline": "passing",
        "deploys": [{"sha": "abc123", "at": "10:00"}],
        "alerts": [],
        "action": "none — healthy",
    },
    "market-brief": {
        "type": "market-brief",
        "feature": "search",
        "status": "draft",
        "segments": ["enterprise", "SMB"],
        "competitors": ["Algolia", "Elastic"],
        "sizing": "TAM ~$2B (source: Gartner 2025)",
        "sources": ["https://example.com/gartner-2025"],
    },
    "marketing-strategy": {
        "type": "marketing-strategy",
        "feature": "search",
        "status": "draft",
        "positioning": "The fastest typo-tolerant search for SMBs",
        "segments": ["SMB"],
        "channels": ["content", "paid-search"],
        "messaging": ["fast", "typo-tolerant"],
        "metrics": ["signups", "CAC"],
    },
    "ux-spec": {
        "type": "ux-spec",
        "feature": "search",
        "status": "draft",
        "flows": ["search → results → detail"],
        "screens": [{"name": "results", "states": ["empty", "loading", "error", "list"]}],
        "accessibility": ["keyboard-navigable", "AA contrast", "ARIA live region for results"],
        "design_system": ["SearchInput", "ResultCard"],
    },
    "onboarding": {
        "type": "onboarding",
        "feature": "acme-repo",
        "status": "draft",
        "components": ["api", "worker", "web"],
        "entry_points": ["cmd/server/main.go"],
        "conventions": ["errors wrapped with %w"],
        "risks": ["no integration tests"],
    },
}


def _artifact_text(header_lines: str, body: str = "Body text.\n") -> str:
    return f"---\n{header_lines}\n---\n{body}"


# --- schema_for ----------------------------------------------------------------------


def test_artifact_types_match_schemas() -> None:
    assert set(ARTIFACT_TYPES) == set(SCHEMAS)


def test_schema_for_known() -> None:
    schema = schema_for("review")
    assert schema["properties"]["type"]["const"] == "review"


def test_schema_for_unknown_raises() -> None:
    with pytest.raises(HandoffError, match="unknown artifact type"):
        schema_for("nope")


# --- validate_header: valid cases ----------------------------------------------------


@pytest.mark.parametrize("artifact_type", list(VALID_HEADERS))
def test_valid_headers_pass(artifact_type: str) -> None:
    assert validate_header(VALID_HEADERS[artifact_type]) == []


def test_review_approve_without_findings_is_valid() -> None:
    header = {"type": "review", "target": "diff", "iteration": 2, "verdict": "approve"}
    assert validate_header(header) == []


# --- validate_header: invalid cases --------------------------------------------------


def test_missing_type_field() -> None:
    errors = validate_header({"feature": "x", "status": "draft"})
    assert errors == ["header is missing the required 'type' field"]


def test_unknown_type_field() -> None:
    errors = validate_header({"type": "mystery"})
    assert len(errors) == 1
    assert "unknown artifact type" in errors[0]


def test_missing_required_field_reports_root() -> None:
    # prd without goals/acceptance: required errors are reported at <root>.
    errors = validate_header({"type": "prd", "feature": "x", "status": "draft"})
    assert any("<root>" in e and "goals" in e for e in errors)
    assert any("acceptance" in e for e in errors)


def test_status_accepts_free_string() -> None:
    # Real artifacts use labels beyond the recommended set (e.g. "complete") — accept any string.
    assert validate_header({**VALID_HEADERS["prd"], "status": "complete"}) == []


def test_bad_status_type() -> None:
    # ...but a non-string (or empty) status is still rejected.
    errors = validate_header({**VALID_HEADERS["prd"], "status": 123})
    assert any(e.startswith("status:") for e in errors)


def test_research_brief_accepts_date_object() -> None:
    # YAML parses an unquoted ISO date into a date object; the schema must tolerate it.
    header = {**VALID_HEADERS["research-brief"], "date": datetime.date(2026, 6, 21)}
    assert validate_header(header) == []


def test_wrong_field_type_reports_location() -> None:
    header = {**VALID_HEADERS["research-brief"], "sources": "not-a-list"}
    errors = validate_header(header)
    assert any(e.startswith("sources:") for e in errors)


def test_tech_design_accepts_structured_list_items() -> None:
    # Real artifacts carry structured entries (a decision/component/risk as an object), not just
    # bare strings — the schema must accept both.
    header = {
        "type": "tech-design",
        "feature": "search",
        "status": "draft",
        "decisions": [{"id": "ADR-001", "title": "Use an inverted index", "adr": "adr-001.md"}],
        "components": [{"name": "indexer", "change": "build it"}],
        "risks": [{"risk": "staleness", "mitigation": "ttl"}],
    }
    assert validate_header(header) == []


def test_prd_empty_goals_rejected() -> None:
    header = {**VALID_HEADERS["prd"], "goals": []}
    errors = validate_header(header)
    assert any(e.startswith("goals:") for e in errors)


def test_plan_task_missing_id() -> None:
    header = {**VALID_HEADERS["plan"], "tasks": [{"title": "no id"}]}
    errors = validate_header(header)
    assert any(e.startswith("tasks/0") for e in errors)


def test_review_bad_verdict() -> None:
    header = {**VALID_HEADERS["review"], "verdict": "maybe"}
    errors = validate_header(header)
    assert any(e.startswith("verdict:") for e in errors)


def test_review_bad_finding_severity() -> None:
    header = {
        **VALID_HEADERS["review"],
        "findings": [{"severity": "huge", "location": "x"}],
    }
    errors = validate_header(header)
    assert any(e.startswith("findings/0/severity") for e in errors)


@pytest.mark.parametrize(
    "finding",
    [
        # About the change as a whole: no file, so no location (field item 12, ADR 0110).
        {"severity": "major", "issue": "The PR description omits the migration"},
        # What external_review writes for a finding that had none.
        {"severity": "minor", "location": "", "issue": "No changelog entry"},
        # A YAML `location:` with nothing after it, which pr-review also reads as no location.
        {"severity": "minor", "location": None, "issue": "No changelog entry"},
    ],
)
def test_review_finding_without_a_location_is_valid(finding: dict[str, object]) -> None:
    header = {**VALID_HEADERS["review"], "findings": [finding]}
    assert validate_header(header) == []


@pytest.mark.parametrize("location", [12, ["a.py:1"], {"path": "a.py"}, True])
def test_review_finding_location_that_is_there_must_be_a_string_or_null(location: object) -> None:
    header = {
        **VALID_HEADERS["review"],
        "findings": [{"severity": "major", "location": location, "issue": "x"}],
    }
    errors = validate_header(header)
    assert any(e.startswith("findings/0/location") for e in errors)


def test_review_finding_still_needs_a_severity() -> None:
    header = {
        **VALID_HEADERS["review"],
        "findings": [{"location": "a.py:3", "issue": "no severity"}],
    }
    assert validate_header(header) == ["findings/0: 'severity' is a required property"]


def test_a_review_file_with_a_located_and_an_unlocated_finding_loads(tmp_path: Path) -> None:
    path = tmp_path / "review.md"
    path.write_text(
        _artifact_text(
            "type: review\ntarget: diff\niteration: 1\nverdict: changes\nfindings:\n"
            "  - severity: major\n    location: app.py:12\n    issue: unchecked index\n"
            "  - severity: minor\n    issue: the PR description omits the migration\n"
        ),
        encoding="utf-8",
    )
    art = load_artifact(path, expected_type="review")
    assert [f.get("location") for f in art.header["findings"]] == ["app.py:12", None]


def test_incident_bad_severity() -> None:
    errors = validate_header({**VALID_HEADERS["incident"], "severity": "sev9"})
    assert any(e.startswith("severity:") for e in errors)


def test_incident_empty_timeline_rejected() -> None:
    errors = validate_header({**VALID_HEADERS["incident"], "timeline": []})
    assert any(e.startswith("timeline:") for e in errors)


def test_release_empty_changelog_rejected() -> None:
    errors = validate_header({**VALID_HEADERS["release"], "changelog": []})
    assert any(e.startswith("changelog:") for e in errors)


def test_test_strategy_empty_levels_rejected() -> None:
    errors = validate_header({**VALID_HEADERS["test-strategy"], "test_levels": []})
    assert any(e.startswith("test_levels:") for e in errors)


def test_deploy_status_missing_environment_reports_root() -> None:
    errors = validate_header({"type": "deploy-status", "pipeline": "passing"})
    assert any("<root>" in e and "environment" in e for e in errors)


def test_market_brief_empty_competitors_rejected() -> None:
    errors = validate_header({**VALID_HEADERS["market-brief"], "competitors": []})
    assert any(e.startswith("competitors:") for e in errors)


def test_marketing_strategy_requires_positioning_and_channels() -> None:
    errors = validate_header({"type": "marketing-strategy", "feature": "x", "status": "draft"})
    assert any("<root>" in e and "positioning" in e for e in errors)
    assert any("channels" in e for e in errors)


def test_ux_spec_empty_flows_rejected() -> None:
    errors = validate_header({**VALID_HEADERS["ux-spec"], "flows": []})
    assert any(e.startswith("flows:") for e in errors)


def test_onboarding_requires_components() -> None:
    errors = validate_header({"type": "onboarding", "feature": "x", "status": "draft"})
    assert any("<root>" in e and "components" in e for e in errors)


def test_expected_type_mismatch() -> None:
    # A valid-looking prd header validated against research-brief fails on the type const.
    header = {"type": "prd", "feature": "x", "status": "draft"}
    errors = validate_header(header, expected_type="research-brief")
    assert any(e.startswith("type:") for e in errors)


def test_validate_header_unknown_expected_type() -> None:
    errors = validate_header({"type": "prd"}, expected_type="bogus")
    assert errors == [
        "unknown artifact type 'bogus'; expected one of " + str(sorted(SCHEMAS))
    ]


# --- parse_artifact ------------------------------------------------------------------


def test_parse_artifact_returns_artifact() -> None:
    text = _artifact_text(
        "type: review\ntarget: diff\niteration: 1\nverdict: approve", body="All good.\n"
    )
    art = parse_artifact(text)
    assert isinstance(art, Artifact)
    assert art.type == "review"
    assert art.header["verdict"] == "approve"
    assert art.body == "All good.\n"


def test_parse_artifact_with_expected_type() -> None:
    text = _artifact_text("type: review\ntarget: diff\niteration: 1\nverdict: approve")
    art = parse_artifact(text, expected_type="review")
    assert art.type == "review"


def test_parse_artifact_malformed_frontmatter() -> None:
    with pytest.raises(HandoffError):
        parse_artifact("no frontmatter at all")


def test_parse_artifact_invalid_header() -> None:
    text = _artifact_text("type: prd\nfeature: x\nstatus: draft")  # missing goals/acceptance
    with pytest.raises(HandoffError, match="goals"):
        parse_artifact(text)


# --- load_artifact -------------------------------------------------------------------


def test_load_artifact_from_file(tmp_path: Path) -> None:
    path = tmp_path / "tech-design.md"
    path.write_text(
        _artifact_text(
            "type: tech-design\nfeature: search\nstatus: draft\n"
            "decisions:\n  - Use an index\ncomponents:\n  - indexer",
            body="# Design\n",
        ),
        encoding="utf-8",
    )
    art = load_artifact(path)
    assert art.type == "tech-design"
    assert art.header["components"] == ["indexer"]
    assert art.body == "# Design\n"


def test_load_artifact_accepts_str_path(tmp_path: Path) -> None:
    path = tmp_path / "review.md"
    path.write_text(
        _artifact_text("type: review\ntarget: diff\niteration: 1\nverdict: approve"),
        encoding="utf-8",
    )
    art = load_artifact(str(path))
    assert art.type == "review"


def test_load_artifact_missing_file(tmp_path: Path) -> None:
    with pytest.raises(HandoffError, match="cannot read"):
        load_artifact(tmp_path / "does-not-exist.md")


# --- the title-first form (ADR 0112) -----------------------------------------------------------

_REVIEW_HEADER = "type: review\ntarget: diff\niteration: 1\nverdict: approve"


def test_a_title_may_open_the_artifact_and_stays_in_the_body() -> None:
    text = "# Search review\n\n" + _artifact_text(_REVIEW_HEADER, body="\nAll good.\n")
    art = parse_artifact(text, expected_type="review")
    assert art.header["verdict"] == "approve"
    assert art.body == "# Search review\n\nAll good.\n"


def test_load_artifact_reads_a_title_first_file(tmp_path: Path) -> None:
    path = tmp_path / "review.md"
    path.write_bytes(
        ("# Search review\n" + _artifact_text(_REVIEW_HEADER, body="Ok.\n"))
        .replace("\n", "\r\n")
        .encode("utf-8")
    )
    art = load_artifact(path, expected_type="review")
    assert art.type == "review"
    assert art.body == "# Search review\nOk.\n"  # read_text translates CRLF, as it always has


@pytest.mark.parametrize(
    "prefix",
    ["# Search review\n# Again\n", "## Search review\n", "#Search review\n", "Intro\n", "\ufeff"],
)
def test_only_one_h1_title_may_come_before_the_header(prefix: str) -> None:
    with pytest.raises(HandoffError, match="'# Title' line"):
        parse_artifact(prefix + _artifact_text(_REVIEW_HEADER))


def test_a_title_with_no_header_after_it_is_refused() -> None:
    with pytest.raises(HandoffError, match="'# Title' line"):
        parse_artifact("# Search review\n\nAll good.\n")


def test_a_title_first_header_is_still_validated() -> None:
    with pytest.raises(HandoffError, match="goals"):
        parse_artifact("# Search\n" + _artifact_text("type: prd\nfeature: x\nstatus: draft"))


def test_module_exposes_vocabularies() -> None:
    assert handoff.VERDICTS == ["approve", "changes"]
    assert "blocker" in handoff.SEVERITIES
    assert "draft" in handoff.STATUSES
    assert handoff.INCIDENT_SEVERITIES == ["sev1", "sev2", "sev3", "sev4"]
    assert handoff.REVIEW_LOOP_BUDGET == 3
    assert handoff.BLOCKING_SEVERITIES == ("blocker", "major")
    assert handoff.LOOP_DECISIONS == ("proceed", "revise", "escalate")


# --- blocks_approve ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("findings", "expected"),
    [
        (None, False),
        ([], False),
        ([{"severity": "nit"}, {"severity": "minor"}], False),
        ([{"severity": "major"}], True),
        ([{"severity": "blocker"}], True),
        ([{"severity": "nit"}, {"severity": "Blocker"}], True),  # case-insensitive
        ([{"severity": " major "}], True),  # whitespace-tolerant
        ([{"severity": "unknown"}], False),  # unknown severity is not blocking
        (["not-a-dict", {"severity": "blocker"}], True),  # tolerates malformed entries
    ],
)
def test_blocks_approve(findings: object, expected: bool) -> None:
    assert handoff.blocks_approve(findings) is expected  # type: ignore[arg-type]


# --- review_loop_decision (the shared exit criterion) --------------------------------


def test_review_loop_decision_proceed_on_approve_and_green() -> None:
    # The success exit: approve + downstream gate green -> the workflow may hand off.
    assert handoff.review_loop_decision("approve", 1, gate_green=True) == "proceed"


def test_review_loop_decision_approve_but_gate_not_green_revises() -> None:
    # e.g. develop: review approved, but QA/tests not yet green -> keep working, don't ship.
    assert handoff.review_loop_decision("approve", 2, gate_green=False) == "revise"


def test_review_loop_decision_changes_below_cap_revises() -> None:
    assert handoff.review_loop_decision("changes", 1) == "revise"
    assert handoff.review_loop_decision("changes", 2, cap=3) == "revise"


def test_review_loop_decision_changes_at_cap_escalates() -> None:
    # Budget exhausted, still changes -> escalate (surface, never auto-ship).
    assert handoff.review_loop_decision("changes", 3, cap=3) == "escalate"
    assert handoff.review_loop_decision("changes", 4, cap=3) == "escalate"


def test_review_loop_decision_unknown_verdict_fails_safe() -> None:
    # A malformed reviewer reply must never be a silent proceed.
    assert handoff.review_loop_decision("", 1) == "revise"
    assert handoff.review_loop_decision("garbage", 3, cap=3) == "escalate"


def test_review_loop_decision_verdict_is_case_insensitive() -> None:
    assert handoff.review_loop_decision("APPROVE", 1) == "proceed"


# --- readiness: review_decision, else the legacy status rule ----------------------------


@pytest.mark.parametrize(
    ("decision", "ready"), [("proceed", True), ("revise", False), ("escalate", False)]
)
def test_review_decision_decides_readiness(decision: str, ready: bool) -> None:
    header = {**VALID_HEADERS["plan"], "review_decision": decision}
    assert handoff.handoff_readiness(header) == (ready, "review_decision")
    assert handoff.is_handoff_ready(header) is ready


@pytest.mark.parametrize(
    ("status", "ready"),
    [
        ("approved", True),
        ("final", True),
        (" Approved ", True),
        ("draft", False),
        ("in-review", False),
        ("in-progress", False),
        ("complete", False),
        ("", False),
    ],
)
def test_without_review_decision_the_legacy_status_rule_decides(status: str, ready: bool) -> None:
    # Artifacts written before review_decision existed keep handing off exactly as before.
    header = {**VALID_HEADERS["plan"], "status": status}
    assert handoff.handoff_readiness(header) == (ready, "status")


def test_a_missing_status_without_review_decision_is_not_ready() -> None:
    assert handoff.handoff_readiness({"type": "plan"}) == (False, "status")


@pytest.mark.parametrize("status", ["in-progress", "draft", "building", "complete"])
def test_a_repo_lifecycle_status_does_not_block_a_proceeded_artifact(status: str) -> None:
    # The field report: a repo runs its own lifecycle in `status`; a plan being built
    # (`in-progress`) that the review loop passed must hand off without anyone rewriting status.
    header = {**VALID_HEADERS["plan"], "status": status, "review_decision": "proceed"}
    assert validate_header(header) == []
    assert handoff.handoff_readiness(header) == (True, "review_decision")


@pytest.mark.parametrize("status", ["approved", "final"])
@pytest.mark.parametrize("decision", ["revise", "escalate"])
def test_review_decision_wins_when_it_disagrees_with_status(status: str, decision: str) -> None:
    header = {**VALID_HEADERS["prd"], "status": status, "review_decision": decision}
    assert handoff.handoff_readiness(header) == (False, "review_decision")


@pytest.mark.parametrize("value", [None, "", "approved", "yes", True])
def test_an_unknown_or_empty_review_decision_is_not_ready_and_never_falls_back(
    value: object,
) -> None:
    # Present but not `proceed` -> not ready, even with a status the legacy rule would pass.
    header = {**VALID_HEADERS["prd"], "status": "approved", "review_decision": value}
    assert handoff.handoff_readiness(header) == (False, "review_decision")


@pytest.mark.parametrize("value", ["Proceed", "PROCEED", " proceed", "proceed\n"])
def test_review_decision_is_compared_exactly_like_the_schema(value: str) -> None:
    # Without jsonschema the header is not validated; readiness must not be more lenient than the
    # schema, which accepts only the exact lowercase `proceed`.
    header = {**VALID_HEADERS["prd"], "review_decision": value}
    assert handoff.handoff_readiness(header) == (False, "review_decision")
    assert validate_header(header) != []


def test_the_review_decision_vocabulary_is_the_loop_decisions() -> None:
    assert handoff.REVIEW_DECISION_FIELD == "review_decision"
    for artifact_type, schema in SCHEMAS.items():
        if "status" in schema["properties"]:
            prop = schema["properties"]["review_decision"]
            assert prop == {"enum": list(handoff.LOOP_DECISIONS)}, artifact_type


@pytest.mark.parametrize(
    "artifact_type", [t for t in VALID_HEADERS if "status" in VALID_HEADERS[t]]
)
@pytest.mark.parametrize("decision", ["proceed", "revise", "escalate"])
def test_schema_accepts_each_review_decision(artifact_type: str, decision: str) -> None:
    header = {**VALID_HEADERS[artifact_type], "review_decision": decision}
    assert validate_header(header) == []


@pytest.mark.parametrize("value", ["approved", "Proceed", "", None, True, 1])
def test_schema_rejects_a_review_decision_outside_the_vocabulary(value: object) -> None:
    errors = validate_header({**VALID_HEADERS["plan"], "review_decision": value})
    assert any(e.startswith("review_decision:") for e in errors), errors


def test_schema_still_accepts_any_lifecycle_status_beside_review_decision() -> None:
    for status in ("in-progress", "draft", "shipped", "approved"):
        header = {**VALID_HEADERS["incident"], "status": status, "review_decision": "proceed"}
        assert validate_header(header) == []


def test_parse_artifact_of_an_in_progress_plan_that_proceeded_is_ready() -> None:
    text = _artifact_text(
        "type: plan\nfeature: search\nstatus: in-progress\nreview_decision: proceed\n"
        "tasks:\n  - id: T1"
    )
    art = parse_artifact(text, expected_type="plan")
    assert handoff.is_handoff_ready(art.header) is True
