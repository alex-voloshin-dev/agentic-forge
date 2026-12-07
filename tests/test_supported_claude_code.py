"""The plugin supports Claude Code from about the last month (ADR 0119).

plugin.json declares the floor as `engines["claude-code"]`, Tier-0 keeps it there and well-formed,
and the shipped skills, roles and patterns name the subagent tool by its current name, `Agent`.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from agentic_forge import validation
from agentic_forge.frontmatter import parse
from agentic_forge.validation import (
    ENGINES_MIN_FLOOR,
    claude_code_floor,
    validate_engines,
)

_REPO = Path(__file__).resolve().parents[1]
_PLUGIN = _REPO / "plugin"
sys.path.insert(0, str(_REPO / "dev"))

import validate as validate_cli  # noqa: E402


def _plugin(tmp_path: Path, manifest: object) -> Path:
    plugin = tmp_path / "plugin"
    (plugin / ".claude-plugin").mkdir(parents=True)
    text = manifest if isinstance(manifest, str) else json.dumps(manifest)
    (plugin / ".claude-plugin" / "plugin.json").write_text(text, encoding="utf-8")
    return plugin


# --- the shipped manifest -----------------------------------------------------


def test_the_shipped_manifest_declares_a_claude_code_floor() -> None:
    manifest = json.loads((_PLUGIN / ".claude-plugin" / "plugin.json").read_text("utf-8"))
    assert re.fullmatch(r">=\d+\.\d+\.\d+", manifest["engines"]["claude-code"])
    floor = claude_code_floor(manifest)
    assert floor is not None and floor >= ENGINES_MIN_FLOOR
    assert validate_engines(_PLUGIN).ok


def test_the_marketplace_entry_does_not_carry_engines_yet() -> None:
    """Only plugin.json is documented to be checked (ADR 0119); a marketplace copy would be a
    second place for the floor to drift."""
    market = json.loads((_REPO / ".claude-plugin" / "marketplace.json").read_text("utf-8"))
    assert all("engines" not in entry for entry in market["plugins"])


# --- claude_code_floor / validate_engines ------------------------------------


@pytest.mark.parametrize(
    ("value", "floor"),
    [(">=2.1.323", (2, 1, 323)), (">=2.1.337", (2, 1, 337)), (">=3.0.0", (3, 0, 0))],
)
def test_a_floor_is_read_from_a_plain_lower_bound(value: str, floor: tuple[int, int, int]) -> None:
    assert claude_code_floor({"engines": {"claude-code": value}}) == floor


@pytest.mark.parametrize(
    "manifest",
    [
        {},
        {"engines": None},
        {"engines": ">=2.1.323"},
        {"engines": {"node": ">=18"}},
        {"engines": {"claude-code": 2}},
        {"engines": {"claude-code": "2.1.323"}},
        {"engines": {"claude-code": "^2.1.323"}},
        {"engines": {"claude-code": ">=2.1.323 <3"}},
        {"engines": {"claude-code": ">= 2.1.323"}},
        {"engines": {"claude-code": ">=2.1"}},
        {"engines": {"claude-code": "*"}},
        [],
        None,
    ],
)
def test_anything_but_a_plain_lower_bound_has_no_floor(manifest: object) -> None:
    assert claude_code_floor(manifest) is None


def test_validate_engines_accepts_the_minimum_and_above(tmp_path: Path) -> None:
    assert validate_engines(_plugin(tmp_path, {"engines": {"claude-code": ">=2.1.323"}})).ok


def test_validate_engines_fails_when_the_floor_is_missing(tmp_path: Path) -> None:
    report = validate_engines(_plugin(tmp_path, {"name": "p", "version": "1"}))
    assert not report.ok
    assert 'engines["claude-code"] must be a ">=X.Y.Z" floor' in report.render()
    assert "None" in report.render()


def test_validate_engines_fails_on_another_range_form(tmp_path: Path) -> None:
    report = validate_engines(_plugin(tmp_path, {"engines": {"claude-code": "^2.1.323"}}))
    assert not report.ok and "'^2.1.323'" in report.render()


def test_validate_engines_fails_below_the_first_version_that_reads_the_key(
    tmp_path: Path,
) -> None:
    report = validate_engines(_plugin(tmp_path, {"engines": {"claude-code": ">=2.1.63"}}))
    assert not report.ok
    assert "floor 2.1.63 is below 2.1.323" in report.render()


@pytest.mark.parametrize("text", ["{not json", None])
def test_validate_engines_leaves_an_unreadable_manifest_to_validate_manifest(
    tmp_path: Path, text: str | None
) -> None:
    plugin = _plugin(tmp_path, "{}")
    if text is None:
        (plugin / ".claude-plugin" / "plugin.json").unlink()
    else:
        (plugin / ".claude-plugin" / "plugin.json").write_text(text, encoding="utf-8")
    assert validate_engines(plugin).ok


def test_the_tier0_cli_fails_this_repository_without_the_floor(tmp_path: Path, capsys) -> None:
    (tmp_path / validation.REPO_MARKER).parent.mkdir(parents=True)
    (tmp_path / validation.REPO_MARKER).write_text("# m\n", encoding="utf-8")
    plugin = _plugin(tmp_path, {"name": "p", "version": "1"})
    assert validate_cli.main(["validate", str(plugin)]) == 1
    assert 'engines["claude-code"]' in capsys.readouterr().out


def test_the_tier0_cli_does_not_impose_the_floor_on_another_plugin(tmp_path: Path) -> None:
    plugin = _plugin(tmp_path, {"name": "p", "version": "1"})  # no repo marker beside it
    assert validate_cli.main(["validate", str(plugin)]) == 0


# --- the subagent tool is `Agent` ---------------------------------------------

# Prose that names `Task` as the subagent tool: "via `Task`", "the `Task` tool", "a `Task` prompt",
# "Task fan-out", "every `Task` the phase spawns". A `## Task` heading, a table column named Task,
# and the fixtures' `Task` class are not the tool.
_TASK_AS_TOOL = re.compile(
    r"via `Task`|`Task` (?:tool|prompt|fan-out)|\bTask (?:tool|fan-out)\b"
    r"|(?:[Ee]very|[Ee]ach) `Task`"
)


def _shipped_markdown() -> list[Path]:
    files = [
        *(_PLUGIN / "skills").rglob("*.md"),
        *(_PLUGIN / "agents").glob("*.md"),
        *(_PLUGIN / "patterns").glob("*.md"),
        *(_REPO / ".claude" / "skills").rglob("*.md"),
    ]
    return sorted(files)


def _tools(frontmatter: dict[str, object], key: str) -> list[str]:
    value = frontmatter.get(key)
    items = value if isinstance(value, list) else str(value or "").split(",")
    return [str(item).strip().split("(", 1)[0] for item in items]


def test_the_guard_scans_the_skills_roles_and_patterns() -> None:
    names = {p.name for p in _shipped_markdown()}
    assert {"SKILL.md", "reviewer.md", "fan-out-fan-in.md"} <= names


@pytest.mark.parametrize("path", _shipped_markdown(), ids=lambda p: p.relative_to(_REPO).as_posix())
def test_no_shipped_skill_role_or_pattern_names_task_as_the_subagent_tool(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if text.startswith("---"):
        fm, _ = parse(text)
        for key in ("allowed-tools", "tools", "disallowedTools"):
            assert "Task" not in _tools(fm, key), f"{key} names `Task`; the tool is `Agent`"
    hits = [m.group(0) for m in _TASK_AS_TOOL.finditer(text)]
    assert not hits, f"names `Task` as the subagent tool: {hits}; write the `Agent` tool"


@pytest.mark.parametrize(
    "line",
    [
        "Fork a fresh `reviewer` (via `Task`) to attack",
        "Run them concurrently with the Task tool",
        "pass the top hits in every `Task` prompt you send",
        "(Task fan-out; a Workflow when the user opted in)",
        "Every `Task` the phase spawns carries the top hits",
    ],
)
def test_the_guard_catches_the_old_phrasings(line: str) -> None:
    assert _TASK_AS_TOOL.search(line)


@pytest.mark.parametrize(
    "line",
    [
        "## Task", "| Task | Reference | Output |", "class Task:", "the `TaskCreate` tool",
        "one task fan-out per level",
    ],
)
def test_the_guard_leaves_other_uses_of_the_word(line: str) -> None:
    assert not _TASK_AS_TOOL.search(line)
