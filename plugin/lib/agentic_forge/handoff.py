"""Load and validate SDLC handoff artifacts (Markdown + YAML frontmatter).

Each phase of the SDLC spine writes an artifact that the next phase reads. The body is for
humans and Claude; the YAML frontmatter header carries the structured fields the next phase
parses. This module loads those artifacts (reusing :mod:`frontmatter`) and validates the
header against a small per-type JSON Schema, so a downstream phase can rely on the key
fields being present and well-typed.

The header opens the file, or follows one ``# Title`` line for a repository whose documents must
open with a title (ADR 0112); the title then stays the first line of the body.

Artifact types and their producers (see docs/architecture/engine.md):

- ``research-brief`` — Explore-based research phase.
- ``prd`` — product-spec phase.
- ``tech-design`` — architect role.
- ``plan`` — Plan-based work-planning phase.
- ``review`` — reviewer role (the unit the bounded review loop branches on); also produced by the
  ``security-review`` phase (security-lensed, same verdict + severity-tagged findings). The
  ``deep-review`` / multi-aspect reviews reuse the finding *shape* (adding ``evidence``) but emit no
  handoff artifact of their own.
- ``test-strategy`` — ``qa-test-strategy`` phase (test levels, risks, prioritized cases).
- ``release`` — ``release`` phase (semver version + Keep-a-Changelog groups).
- ``incident`` — ``incident-response`` phase (severity sev1–4, timeline, remediation).
- ``deploy-status`` — ``deploy-watch`` phase (environment, pipeline state, alerts, action).
- ``market-brief`` — ``marketing`` (market-research): segments, named competitors, cited sources.
- ``marketing-strategy`` — ``marketing`` (strategy): positioning, channels, messaging, metrics.
- ``ux-spec`` — ``ux-design`` phase: user flows, screens/states, accessibility, design-system refs.
- ``onboarding`` — ``repo-onboarding`` phase: components, entry points, conventions, risks.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .frontmatter import FrontmatterError, parse

__all__ = [
    "STATUSES",
    "VERDICTS",
    "SEVERITIES",
    "BLOCKING_SEVERITIES",
    "REVIEW_LOOP_BUDGET",
    "LOOP_DECISIONS",
    "INCIDENT_SEVERITIES",
    "SCHEMAS",
    "ARTIFACT_TYPES",
    "HandoffError",
    "Artifact",
    "schema_for",
    "validate_header",
    "parse_artifact",
    "load_artifact",
    "blocks_approve",
    "review_loop_decision",
    "READY_STATUSES",
    "REVIEW_DECISION_FIELD",
    "handoff_readiness",
    "is_handoff_ready",
]

# A suggested `status` vocabulary for feature artifacts. It is NOT enforced and NOT read for
# readiness when the artifact carries `review_decision`: `status` belongs to the repository, which
# may run its own lifecycle in it (`in-progress`, `complete`, …), so the schema accepts any
# non-empty string there and no phase may rewrite it to make an artifact hand off.
STATUSES = ["draft", "in-review", "approved", "final", "superseded"]

# Bounded-review-loop exit decisions (review-loop.md). `proceed` is the success exit (the artifact
# is done); `revise` loops back to the writer; `escalate` is the budget-exhausted exit (surface the
# unresolved findings, do NOT ship).
LOOP_DECISIONS = ("proceed", "revise", "escalate")

# The header field that carries the phase's review outcome, from the closed vocabulary
# LOOP_DECISIONS. A loop-gated phase writes `revise` when it first writes the artifact and replaces
# it with the decision `review-decision` printed when the loop exits (`proceed` or `escalate`). It
# is the readiness signal — only `proceed` hands off — and it has a field of its own so that
# readiness never competes with the repository's lifecycle in `status`.
REVIEW_DECISION_FIELD = "review_decision"

# The legacy readiness rule, read only when an artifact has no `review_decision` (one written
# before that field existed): these statuses meant "the review loop reached `proceed`". Before ADR
# 0067 an escalated artifact was already on disk and schema-valid, so the next phase consumed a
# rejected one and Tier-3 scored the run green; readiness is what makes "escalate does not hand
# off" enforceable.
READY_STATUSES = ("approved", "final")

# Review verdict vocabulary. `approve` is the early-exit signal for the bounded review loop.
VERDICTS = ["approve", "changes"]

# Finding severities, ordered most to least serious. `blocker`/`major` block an `approve`.
SEVERITIES = ["blocker", "major", "minor", "nit"]

# Severities that block an `approve` verdict (a review with any of these must return `changes`).
BLOCKING_SEVERITIES = ("blocker", "major")

# The canonical bounded review-loop budget N (review-loop.md / ADR 0040 / 0057). One home for the
# constant so the loop logic here, the non-convergence scan (diagnostics), and the skills agree.
REVIEW_LOOP_BUDGET = 3

# Incident severities (operations), most to least serious — distinct from review-finding
# SEVERITIES: sev1 = critical (outage / data loss), sev2 = major (degraded, no workaround),
# sev3 = minor (degraded, workaround exists), sev4 = low (cosmetic / latent). See quality-ops.md.
INCIDENT_SEVERITIES = ["sev1", "sev2", "sev3", "sev4"]

_DRAFT7 = "http://json-schema.org/draft-07/schema#"
# A list entry may be a bare string OR a structured object — real artifacts carry both (a
# decision as {id, title, adr}, a component as {name, change}, a risk as {risk, mitigation}),
# which is richer than a bare string and just as valid.
_ENTRY: dict[str, Any] = {"type": ["string", "object"]}
_LIST: dict[str, Any] = {"type": "array", "items": _ENTRY}
_NONEMPTY_LIST: dict[str, Any] = {"type": "array", "minItems": 1, "items": _ENTRY}

# A plan task: an id plus optional dependency ids and a title.
_TASKS: dict[str, Any] = {
    "type": "array",
    "minItems": 1,
    "items": {
        "type": "object",
        "required": ["id"],
        "additionalProperties": True,
        "properties": {
            "id": {"type": ["string", "integer"]},
            "deps": {"type": "array", "items": {"type": ["string", "integer"]}},
            "title": {"type": "string"},
        },
    },
}

# A review finding: a severity, with an optional location and suggested fix. A finding about the
# change as a whole (the PR description, the design) has no file: it leaves `location` out, as
# `af.py pr-review` accepts since field item 12 (ADR 0110). An empty string (what `external_review`
# writes for a finding that had none) and `null` (a YAML `location:` with nothing after it) mean the
# same, as pr-review reads them; any other non-string is refused.
_FINDINGS: dict[str, Any] = {
    "type": "array",
    "items": {
        "type": "object",
        "required": ["severity"],
        "additionalProperties": True,
        "properties": {
            "severity": {"enum": SEVERITIES},
            "location": {"type": ["string", "null"]},
            "issue": {"type": "string"},
            "suggestion": {"type": "string"},
        },
    },
}

# The review outcome, optional: a closed vocabulary, unlike `status`. A misspelt value is refused
# rather than read as "not ready", so the writer hears about it instead of the next phase.
_REVIEW_DECISION: dict[str, Any] = {"enum": list(LOOP_DECISIONS)}


def _feature_schema(
    type_id: str,
    *,
    required_extra: list[str],
    properties_extra: dict[str, Any],
) -> dict[str, Any]:
    """Build a header schema for a feature-scoped artifact (type + feature + status)."""
    properties: dict[str, Any] = {
        "type": {"const": type_id},
        "feature": {"type": "string", "minLength": 1},
        # Any non-empty status string: the repository's own lifecycle label, never readiness.
        "status": {"type": "string", "minLength": 1},
        REVIEW_DECISION_FIELD: _REVIEW_DECISION,
    }
    properties.update(properties_extra)
    return {
        "$schema": _DRAFT7,
        "type": "object",
        "required": ["type", "feature", "status", *required_extra],
        "additionalProperties": True,
        "properties": properties,
    }


SCHEMAS: dict[str, dict[str, Any]] = {
    "research-brief": _feature_schema(
        "research-brief",
        required_extra=[],
        properties_extra={"date": {}, "sources": _LIST},
    ),
    "prd": _feature_schema(
        "prd",
        required_extra=["goals", "acceptance"],
        properties_extra={
            "goals": _NONEMPTY_LIST,
            "non_goals": _LIST,
            "metrics": _LIST,
            "acceptance": _NONEMPTY_LIST,
        },
    ),
    "tech-design": _feature_schema(
        "tech-design",
        required_extra=["decisions", "components"],
        properties_extra={
            "decisions": _NONEMPTY_LIST,
            "components": _NONEMPTY_LIST,
            "risks": _LIST,
        },
    ),
    "plan": _feature_schema(
        "plan",
        required_extra=["tasks"],
        properties_extra={
            "tasks": _TASKS,
            "checkpoints": _LIST,
            "deferred": _LIST,
        },
    ),
    "review": {
        "$schema": _DRAFT7,
        "type": "object",
        "required": ["type", "target", "iteration", "verdict"],
        "additionalProperties": True,
        "properties": {
            "type": {"const": "review"},
            "target": {"type": "string", "minLength": 1},
            "iteration": {"type": "integer", "minimum": 1},
            "verdict": {"enum": VERDICTS},
            "findings": _FINDINGS,
        },
    },
    "test-strategy": _feature_schema(
        "test-strategy",
        required_extra=["test_levels"],
        properties_extra={
            "scope": {"type": "string"},
            "risks": _LIST,
            "test_levels": _NONEMPTY_LIST,  # unit / integration / e2e / perf / security …
            "cases": _LIST,
        },
    ),
    "release": _feature_schema(
        "release",
        required_extra=["version", "changelog"],
        properties_extra={
            "version": {"type": "string", "minLength": 1},  # semver
            "changelog": _NONEMPTY_LIST,  # Keep-a-Changelog groups (Added/Changed/Fixed/Removed)
            "breaking": _LIST,
            "date": {},
        },
    ),
    "incident": {
        "$schema": _DRAFT7,
        "type": "object",
        "required": ["type", "severity", "status", "impact", "timeline"],
        "additionalProperties": True,
        "properties": {
            "type": {"const": "incident"},
            "severity": {"enum": INCIDENT_SEVERITIES},
            "status": {"type": "string", "minLength": 1},
            REVIEW_DECISION_FIELD: _REVIEW_DECISION,
            "impact": {"type": "string", "minLength": 1},
            "timeline": _NONEMPTY_LIST,  # ≥1 entry (at least the detection event)
            "remediation": _LIST,
            "action_items": _LIST,
        },
    },
    "deploy-status": {
        "$schema": _DRAFT7,
        "type": "object",
        "required": ["type", "environment", "pipeline"],
        "additionalProperties": True,
        "properties": {
            "type": {"const": "deploy-status"},
            "environment": {"type": "string", "minLength": 1},
            "pipeline": {"type": ["string", "object"]},  # state label or structured pipeline info
            "deploys": _LIST,
            "alerts": {"type": ["array", "object"]},  # a raw list or a severity→count triage dict
            "action": {"type": "string"},
        },
    },
    "market-brief": _feature_schema(
        "market-brief",
        required_extra=["competitors"],
        properties_extra={
            "segments": _LIST,
            "competitors": _NONEMPTY_LIST,  # named competitors, not "various players"
            "sizing": {"type": ["string", "object"]},
            "sources": _LIST,  # citations backing the claims
        },
    ),
    "marketing-strategy": _feature_schema(
        "marketing-strategy",
        required_extra=["positioning", "channels"],
        properties_extra={
            "positioning": {"type": "string", "minLength": 1},
            "segments": _LIST,
            "channels": _NONEMPTY_LIST,
            "messaging": _LIST,
            "metrics": _LIST,
        },
    ),
    "ux-spec": _feature_schema(
        "ux-spec",
        required_extra=["flows"],
        properties_extra={
            "flows": _NONEMPTY_LIST,  # user flows (specs, not pixels)
            "screens": _LIST,  # screens + their states (empty/loading/error/success)
            "accessibility": _LIST,  # WCAG: keyboard, contrast, semantics/ARIA
            "design_system": _LIST,  # referenced components/tokens
        },
    ),
    "onboarding": _feature_schema(
        "onboarding",
        required_extra=["components"],
        properties_extra={
            "components": _NONEMPTY_LIST,  # the real modules/components found
            "entry_points": _LIST,
            "conventions": _LIST,
            "risks": _LIST,
        },
    ),
}

ARTIFACT_TYPES: tuple[str, ...] = tuple(SCHEMAS)


class HandoffError(ValueError):
    """Raised when a handoff artifact cannot be read, parsed, or validated."""


@dataclass
class Artifact:
    """A parsed, validated handoff artifact."""

    type: str
    header: dict[str, Any]
    body: str


def schema_for(artifact_type: str) -> dict[str, Any]:
    """Return the JSON Schema for an artifact type, or raise HandoffError if unknown."""
    try:
        return SCHEMAS[artifact_type]
    except KeyError:
        raise HandoffError(
            f"unknown artifact type {artifact_type!r}; expected one of {sorted(SCHEMAS)}"
        ) from None


def validate_header(
    header: dict[str, Any], *, expected_type: str | None = None
) -> list[str]:
    """Return a list of header-validation messages. Empty list means valid.

    The type validated against is ``expected_type`` when given, otherwise the header's own
    ``type`` field. Each schema pins ``type`` with ``const``, so a header whose declared
    type disagrees with ``expected_type`` fails with a clear message.
    """
    target_type = expected_type if expected_type is not None else header.get("type")
    if not target_type:
        return ["header is missing the required 'type' field"]
    if target_type not in SCHEMAS:
        return [f"unknown artifact type {target_type!r}; expected one of {sorted(SCHEMAS)}"]

    try:
        import jsonschema  # lazy: keeps the hook import path (diagnostics -> handoff) stdlib-only
    except ImportError:
        return []  # no validator available (bare env) — skip header validation rather than crash

    validator = jsonschema.Draft7Validator(SCHEMAS[target_type])
    errors = []
    for err in sorted(validator.iter_errors(header), key=lambda e: list(e.path)):
        location = "/".join(str(p) for p in err.path) or "<root>"
        errors.append(f"{location}: {err.message}")
    return errors


def parse_artifact(text: str, *, expected_type: str | None = None) -> Artifact:
    """Parse artifact text into a validated Artifact, or raise HandoffError.

    The header may follow one ``# Title`` line (ADR 0112); ``body`` then starts with that line."""
    try:
        header, body = parse(text, allow_title=True)
    except FrontmatterError as exc:
        raise HandoffError(str(exc)) from exc
    errors = validate_header(header, expected_type=expected_type)
    if errors:
        raise HandoffError("; ".join(errors))
    return Artifact(type=str(header["type"]), header=header, body=body)


def load_artifact(path: Path | str, *, expected_type: str | None = None) -> Artifact:
    """Load and validate a handoff artifact from a file, or raise HandoffError."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise HandoffError(f"cannot read {path}: {exc}") from exc
    return parse_artifact(text, expected_type=expected_type)


def blocks_approve(findings: list[dict[str, Any]] | None) -> bool:
    """True if any finding has a blocking severity (``blocker``/``major``) — a review carrying one
    of these must return ``changes``, not ``approve``. Unknown/malformed severities are ignored
    (they are not blocking); pure. This is the severity half of the review loop's exit criterion."""
    for f in findings or []:
        if not isinstance(f, dict):
            continue
        if str(f.get("severity", "")).strip().lower() in BLOCKING_SEVERITIES:
            return True
    return False


def review_loop_decision(
    verdict: str,
    iteration: int,
    *,
    cap: int = REVIEW_LOOP_BUDGET,
    gate_green: bool = True,
) -> str:
    """Decide the next action in a bounded review loop from the latest review — the single, tested
    **exit criterion** shared by ``develop`` and ``product`` (review-loop.md). Returns one of
    :data:`LOOP_DECISIONS`:

    - ``proceed`` — the success exit: ``approve`` **and** ``gate_green``. The loop is done and the
      artifact is complete (for ``develop`` ``gate_green`` = suite green + QA passed; for
      ``product`` = the PRD validates). This is the only path that lets the workflow hand off.
    - ``revise`` — loop back to the writer, while ``iteration < cap``: still ``changes``, **or**
      ``approve`` but a downstream gate is not yet green (e.g. QA surfaced a defect).
    - ``escalate`` — the budget-exhausted exit: either of those at ``iteration >= cap``. Surface
      the unresolved findings and stop; never auto-ship (review-loop.md / ADR 0040).

    Pure; ``iteration`` is 1-based. An unknown ``verdict`` is treated as ``changes`` (never a silent
    ``proceed``) so a malformed reviewer reply fails safe. That is for library callers: the command
    line in front of it, ``af.py review-decision``, takes only :data:`VERDICTS` (either case) and
    exits 2 on anything else, since there the verdict is typed by an orchestrator and a misspelling
    would spend a round, then escalate an approved change."""
    approved = str(verdict).strip().lower() == "approve"
    if approved and gate_green:
        return "proceed"
    # `changes` (or unknown → treated as changes), or approved with a downstream gate (QA/schema)
    # not yet green: loop while budget remains, else stop. A red gate must not revise for ever.
    return "revise" if iteration < cap else "escalate"


def handoff_readiness(header: dict[str, Any]) -> tuple[bool, str]:
    """Whether an artifact may be handed off, and the header field that decided it.

    Returns ``(ready, field)`` where ``field`` is :data:`REVIEW_DECISION_FIELD` or ``"status"``:

    - **``review_decision`` present** — it alone decides: ready iff it is exactly the string
      ``proceed`` (lowercase, no padding — what the schema accepts, so a header read without
      jsonschema is not judged more leniently than a validated one). ``status``
      is not read at all, so a repository's lifecycle label (``in-progress``, ``draft``, even
      ``approved``) can neither block nor grant a handoff. When the two disagree the review outcome
      wins, because it is the record of the loop that gates the handoff and ``status`` is not.
    - **absent** — the legacy rule, for artifacts written before the field existed: ready iff
      ``status`` is one of :data:`READY_STATUSES`.

    Conservative both ways: any other value, an empty one, or a missing status reads as not ready.
    The key's presence is what counts, so an empty ``review_decision:`` never falls back to a
    ``status`` that would pass — which is also why a loop-gated phase writes ``revise`` on its first
    write: nothing it produces is ready before its loop proceeds.
    """
    if REVIEW_DECISION_FIELD in header:
        decision = header[REVIEW_DECISION_FIELD]
        return isinstance(decision, str) and decision == "proceed", REVIEW_DECISION_FIELD
    return str(header.get("status", "")).strip().lower() in READY_STATUSES, "status"


def is_handoff_ready(header: dict[str, Any]) -> bool:
    """True if an artifact's header says its review loop reached ``proceed`` (ADR 0067).

    A consuming phase calls this on the artifact it loaded. Schema validation is not enough: an
    escalated run leaves a **schema-valid** artifact on disk (it is written before the loop runs),
    so without this check "escalate stops the handoff" is unenforceable the moment anyone starts the
    next phase. The rule — ``review_decision`` when present, else the legacy ``status`` mapping — is
    :func:`handoff_readiness`.
    """
    return handoff_readiness(header)[0]
