"""Role profiles for long-lived role sessions (ADR 0118): the card, its safety, the routing note.

A session started with ``AGENTIC_FORGE_ROLE=<name>`` gets ``<roles.dir>/<name>.md`` injected after
the routing note at every SessionStart, and the card's frontmatter can only narrow that note. With
no role set the context is byte-identical to before.
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "plugin" / "hooks" / "scripts"))
sys.path.insert(0, str(_REPO / "dev"))

import session_start  # noqa: E402

import hook_smoke  # noqa: E402
from agentic_forge import activation, roles, settings, vault  # noqa: E402

PLUGIN = _REPO / "plugin"
_ROLES = ".agentic-forge/roles"
# The routing sentences as they read before roles existed. A role-less session must get exactly
# this, so a regression in the composition is caught here and not by a fleet.
_NOTE_BEFORE_ROLES = (
    "agentic-forge skills are WORKFLOWS, not reference material: each one runs a multi-step "
    "process (fan-out, review gates, handoff artifacts) that doing the task by hand skips. When a "
    "request matches an agentic-forge skill's description — reviewing a change, implementing a "
    "planned step, designing, planning, researching, cutting a release — invoke that skill rather "
    "than doing the work directly; the skill itself scales its process to the size of the change."
)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)  # the boundary: the nearest directory holding .git
    return repo


def _card(repo: Path, text: str, name: str = "reviewer", where: str = _ROLES) -> Path:
    path = repo / where / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _main(repo: Path, monkeypatch, capsys, *, source: str = "startup", sid: str = "s1") -> dict:
    payload = {"cwd": str(repo), "source": source, "session_id": sid}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert session_start.main() == 0
    out = capsys.readouterr().out
    return json.loads(out) if out.strip() else {}


@pytest.fixture
def role(monkeypatch):
    monkeypatch.delenv("AGENTIC_FORGE_ROUTING_NOTE", raising=False)

    def _set(name: str) -> None:
        monkeypatch.setenv(roles.ROLE_ENV, name)

    return _set


# --- no role: nothing changes -------------------------------------------------------------------


def test_the_routing_sentences_are_unchanged() -> None:
    assert session_start.SKILL_ROUTING_NOTE == _NOTE_BEFORE_ROLES
    assert session_start.routing_note() == session_start.routing_note(role=None)


@pytest.mark.parametrize("env", [None, ""])
@pytest.mark.parametrize("with_vault", [False, True])
def test_no_role_leaves_the_context_byte_identical(
    tmp_path: Path, monkeypatch, env: str | None, with_vault: bool
) -> None:
    """Unset or empty: no card is read even when one is on disk, and the context is the note then
    the vault map, as it was."""
    repo = _repo(tmp_path)
    _card(repo, "---\nmain_thread_skills: false\n---\nI am a card.\n")
    if with_vault:
        vault.add_note(repo, "central", "Central idea", "the hub")
    if env is None:
        monkeypatch.delenv(roles.ROLE_ENV, raising=False)
    else:
        monkeypatch.setenv(roles.ROLE_ENV, env)
    pattern = session_start._DELEGATION_PATTERN
    note = f"{_NOTE_BEFORE_ROLES} {session_start.DELEGATION_SENTENCE.format(pattern=pattern)}"
    summary = vault.session_summary(repo)
    expected = f"{note}\n\n{summary}" if with_vault else note
    assert session_start.build_context(str(repo)) == expected
    assert roles.load(repo) == roles.Loaded()


# --- the card is injected at every start ---------------------------------------------------------


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact"])
def test_the_card_is_injected_on_every_source(tmp_path: Path, monkeypatch, capsys, role, source):
    repo = _repo(tmp_path)
    vault.add_note(repo, "central", "Central idea", "the hub")
    _card(repo, "# Reviewer\n\nI review pull requests and own no code.\n")
    role("reviewer")
    context = _main(repo, monkeypatch, capsys, source=source)["hookSpecificOutput"][
        "additionalContext"
    ]
    header = (
        "Role: reviewer (card from .agentic-forge/roles/reviewer.md, provided by this repository)"
    )
    assert header in context and "I review pull requests and own no code." in context
    assert roles.REANCHOR in context
    # after the routing note, before the vault map
    assert context.index(session_start.SKILL_ROUTING_NOTE) < context.index(header)
    assert context.index(header) < context.index("# Project knowledge")


def test_the_hook_fires_on_every_source() -> None:
    """The card matters most after a compaction: the SessionStart entry must have no matcher."""
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert all("matcher" not in entry for entry in hooks["hooks"]["SessionStart"])


def test_a_long_card_is_cut_at_the_cap_and_says_so(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "x" * (roles.MAX_BODY_CHARS + 500) + "TAIL")
    role("reviewer")
    context = session_start.build_context(str(repo))
    assert "x" * roles.MAX_BODY_CHARS in context and "TAIL" not in context
    assert "x" * (roles.MAX_BODY_CHARS + 1) not in context
    assert "(The card was cut at 4,000 characters" in context


def test_a_card_at_the_cap_is_not_cut(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "y" * roles.MAX_BODY_CHARS)
    role("reviewer")
    assert "cut at" not in session_start.build_context(str(repo))


def test_control_and_bidi_characters_are_dropped_from_the_body(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "line one\r\nline‮ two\x07\n\tindented\n")
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is not None
    assert loaded.role.body == "line one\nline two\n\tindented"


def test_routing_note_off_still_injects_the_card(tmp_path: Path, monkeypatch, role) -> None:
    """The switch covers the note only (ADR 0118)."""
    repo = _repo(tmp_path)
    _card(repo, "---\nmain_thread_skills: false\n---\nThe card.\n")
    role("reviewer")
    monkeypatch.setenv("AGENTIC_FORGE_ROUTING_NOTE", "0")
    context = session_start.build_context(str(repo))
    assert context.startswith("Role: reviewer") and "The card." in context
    assert "WORKFLOWS" not in context and "subagent" not in context


def test_ledger_and_handoff_pointers(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    (repo / "docs").mkdir()
    (repo / "docs" / "ledger.md").write_text("- row\n", encoding="utf-8")
    _card(repo, "---\nledger: docs/ledger.md\nhandoff: board key roles/reviewer\n---\nBody.\n")
    role("reviewer")
    context = session_start.build_context(str(repo))
    assert "Ledger: `docs/ledger.md`. Read it now, before acting." in context
    assert "- row" not in context  # a pointer, never inlined
    assert "Handoff: board key roles/reviewer" in context


def test_a_missing_ledger_is_named(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "---\nledger: docs/none.md\n---\nBody.\n")
    role("reviewer")
    assert "ledger not found: docs/none.md" in session_start.build_context(str(repo))


def test_a_long_handoff_is_cut(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, f"---\nhandoff: \"{'h' * 300}\"\n---\nBody.\n")
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is not None and loaded.role.handoff is not None
    assert len(loaded.role.handoff) == roles.MAX_HANDOFF_CHARS
    assert any("handoff is longer than 200" in n for n in loaded.notices)


# --- the routing note follows the role -----------------------------------------------------------


def test_main_thread_skills_false_moves_skills_to_a_subagent(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "---\nmain_thread_skills: false\n---\nBody.\n")
    role("reviewer")
    context = session_start.build_context(str(repo))
    assert "invoke that skill rather than doing the work directly" not in context
    assert "in this role, run a matching skill in a subagent, not in the main thread" in context
    assert "reviewing a change, implementing a planned step" in context  # examples kept
    assert session_start.DELEGATION_SENTENCE.split("{")[0] in context  # delegation kept


def test_skills_allow_names_only_those_skills(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "---\nskills_allow: [code-review, agentic-forge:develop]\n---\nBody.\n")
    role("reviewer")
    context = session_start.build_context(str(repo))
    assert (
        "one of the agentic-forge skills this role uses — `agentic-forge:code-review`, "
        "`agentic-forge:develop` — invoke that skill rather than doing the work directly" in context
    )
    assert "cutting a release" not in context  # the any-skill examples are gone
    assert "low-cost subagent" in context  # the delegation sentence stays


def test_skills_deny_adds_a_sentence(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "---\nskills_deny:\n  - release\n  - pr-watch\n---\nBody.\n")
    role("reviewer")
    context = session_start.build_context(str(repo))
    assert "This role never runs: `agentic-forge:release`, `agentic-forge:pr-watch`." in context
    assert "invoke that skill rather than doing the work directly" in context


def test_deny_wins_over_allow_and_an_empty_allow_runs_nothing() -> None:
    both = roles.Role("r", "c", "", skills_allow=("develop", "release"), skills_deny=("release",))
    note = session_start.routing_note(role=both)
    assert "this role uses — `agentic-forge:develop` —" in note
    assert "never runs: `agentic-forge:release`" in note
    none = roles.Role("r", "c", "", skills_allow=())
    assert "This role runs no agentic-forge skill." in session_start.routing_note(role=none)
    assert "invoke" not in session_start.routing_note(role=none)


def test_a_card_that_narrows_nothing_keeps_the_note(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "---\nmain_thread_skills: true\nowner: me\n---\nBody.\n")  # an unknown key
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.notices == ()  # unknown keys are ignored quietly
    assert session_start.routing_note(role=loaded.role) == session_start.routing_note()


def test_unknown_skill_names_are_dropped_with_a_notice(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "---\nskills_allow: [develop, no-such-skill, 7]\nskills_deny: [ghost]\n---\nB\n")
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is not None
    assert loaded.role.skills_allow == ("develop",) and loaded.role.skills_deny == ()
    assert any("skills_allow names no agentic-forge skill called no-such-skill and 1 other entry"
               in n for n in loaded.notices)
    assert any("skills_deny names no agentic-forge skill called ghost" in n for n in loaded.notices)
    assert "no-such-skill" not in session_start.build_context(str(repo))


def test_the_skill_names_come_from_the_plugin() -> None:
    names = roles.plugin_skills()
    assert {"develop", "code-review", "release"} <= names
    assert names == {p.parent.name for p in (PLUGIN / "skills").glob("*/SKILL.md")}


@pytest.mark.parametrize(
    ("front", "key"),
    [
        ("main_thread_skills: maybe", "main_thread_skills"),
        ("skills_allow: develop", "skills_allow"),
        ("handoff: [a, b]", "handoff"),
        ("ledger: /etc/passwd", "ledger"),
    ],
)
def test_a_field_of_the_wrong_shape_is_ignored_with_a_notice(
    tmp_path: Path, role, front: str, key: str
) -> None:
    repo = _repo(tmp_path)
    _card(repo, f"---\n{front}\n---\nBody.\n")
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is not None and loaded.role.body == "Body."
    assert any(f"role reviewer: {key} " in n and "ignored" in n for n in loaded.notices)
    assert session_start.routing_note(role=loaded.role) == session_start.routing_note()


# --- frontmatter: malformed, and without PyYAML --------------------------------------------------


def test_malformed_frontmatter_still_injects_the_body(tmp_path: Path, monkeypatch, capsys, role):
    repo = _repo(tmp_path)
    _card(repo, "---\nmain_thread_skills: [unclosed\n---\nThe body survives.\n")
    role("reviewer")
    out = _main(repo, monkeypatch, capsys)
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "The body survives." in context and "[unclosed" not in context
    assert "frontmatter could not be read, so it is ignored" in out["systemMessage"]
    assert "invoke that skill rather than doing the work directly" in context


def test_without_pyyaml_the_card_still_narrows(tmp_path: Path, monkeypatch, role) -> None:
    """Hooks run under a bare python3, which often has no PyYAML: the narrowing must still apply."""
    monkeypatch.setitem(sys.modules, "yaml", None)
    repo = _repo(tmp_path)
    _card(
        repo,
        "---\n# a comment\nmain_thread_skills: no\nskills_allow:\n  - develop\n  - 'code-review'\n"
        "skills_deny: [release]\nhandoff: \"board: roles/x\"\n---\nBody.\n",
    )
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.notices == ()
    assert loaded.role == roles.Role(
        name="reviewer",
        card=".agentic-forge/roles/reviewer.md",
        body="Body.",
        main_thread_skills=False,
        skills_allow=("develop", "code-review"),
        skills_deny=("release",),
        handoff="board: roles/x",
    )


def _example_role(tmp_path: Path, monkeypatch, *, yaml: bool) -> roles.Loaded:
    if not yaml:
        monkeypatch.setitem(sys.modules, "yaml", None)
    repo = _repo(tmp_path / ("yaml" if yaml else "plain"))
    example = _REPO / "docs" / "examples" / "roles" / "code-reviewer.md"
    _card(repo, example.read_text(encoding="utf-8"), name="code-reviewer")
    return roles.load(repo, env={roles.ROLE_ENV: "code-reviewer"})


def test_the_documented_example_card_reads_the_same_with_and_without_pyyaml(
    tmp_path: Path, monkeypatch
) -> None:
    """Comments, a flow list, a block list, a quoted string: one card, two readers, one role."""
    with_yaml = _example_role(tmp_path, monkeypatch, yaml=True)
    without = _example_role(tmp_path, monkeypatch, yaml=False)
    assert with_yaml == without and with_yaml.notices == ()
    role = with_yaml.role
    assert role is not None and role.main_thread_skills is False
    assert role.skills_allow == ("code-review", "security-review", "knowledge")
    assert role.skills_deny == ("release", "pr-watch")
    assert role.ledger == "docs/roles/code-reviewer-ledger.md" and not role.ledger_found
    assert role.handoff == "board key roles/code-reviewer/handoff"
    assert not role.cut and role.body.startswith("# Role: code-reviewer")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("false  # a comment", False),
        ("'a # b'  # c", "a # b"),
        ('"x"', "x"),
        ("a#b", "a#b"),  # no blank before '#': not a comment
        ("[a, b] # c", ["a", "b"]),
    ],
)
def test_the_simple_reader_drops_comments_as_yaml_does(value: str, expected: object) -> None:
    assert roles._parse_simple(f"k: {value}") == {"k": expected}


@pytest.mark.parametrize(
    "block",
    ["key: {a: 1}\nnested:\n  sub: 1", "- orphan item", "not a pair", "a: [x]\n  - stray"],
)
def test_the_simple_reader_refuses_what_it_cannot_read(block: str) -> None:
    assert roles._parse_simple(block) is None


def test_without_pyyaml_an_unreadable_block_is_reported(tmp_path: Path, monkeypatch, role) -> None:
    monkeypatch.setitem(sys.modules, "yaml", None)
    repo = _repo(tmp_path)
    _card(repo, "---\nskills_allow: {develop: 1}\nx:\n  y: 1\n---\nBody.\n")
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is not None and loaded.role.body == "Body."
    assert any("frontmatter could not be read" in n for n in loaded.notices)


# --- refusals: name, directory, card, ledger -----------------------------------------------------


@pytest.mark.parametrize("name", ["Reviewer", "-x", "a/b", "../x", "a.b", "x" * 41, " reviewer"])
def test_an_invalid_role_name_is_refused_once_per_session(
    tmp_path: Path, monkeypatch, capsys, role, name: str
) -> None:
    repo = _repo(tmp_path)
    _card(repo, "Body.\n", name="reviewer")
    role(name)
    out = _main(repo, monkeypatch, capsys)
    assert "is not a role name" in out["systemMessage"]
    assert name.strip() not in out["systemMessage"].replace("reviewer", "")  # never echoed
    assert out["hookSpecificOutput"]["additionalContext"].endswith(session_start.routing_note())
    assert "Role:" not in out["hookSpecificOutput"]["additionalContext"]
    again = _main(repo, monkeypatch, capsys)  # same session: said once
    assert "systemMessage" not in again


def test_a_missing_card_gives_a_notice_not_a_crash(tmp_path: Path, monkeypatch, capsys, role):
    repo = _repo(tmp_path)
    role("ghost")
    out = _main(repo, monkeypatch, capsys)
    assert "agentic-forge: role ghost: no card at .agentic-forge/roles/ghost.md." in (
        out["systemMessage"]
    )
    assert "Role:" not in out["hookSpecificOutput"]["additionalContext"]


@pytest.mark.parametrize("value", ["../outside", "/abs/roles", "~/roles"])
def test_roles_dir_outside_the_repo_is_refused(tmp_path: Path, role, value: str) -> None:
    repo = _repo(tmp_path)
    _card(tmp_path, "Outside.\n", where="outside")
    (repo / ".agentic-forge").mkdir(exist_ok=True)
    (repo / ".agentic-forge" / "config.json").write_text(
        json.dumps({"roles": {"dir": value}}), encoding="utf-8"
    )
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is None and len(loaded.notices) == 1
    assert "roles.dir" in loaded.notices[0] and value not in loaded.notices[0]
    assert "Outside." not in session_start.build_context(str(repo))


def test_roles_dir_through_a_link_outside_the_repo_is_refused(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(tmp_path, "Outside.\n", where="elsewhere")
    (repo / ".agentic-forge").mkdir()
    os.symlink(tmp_path / "elsewhere", repo / ".agentic-forge" / "roles")
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is None
    assert loaded.notices == ("agentic-forge: roles.dir resolves outside this repository, so no "
                              "role card is read.",)


def test_roles_dir_moves_the_cards(tmp_path: Path, role) -> None:
    repo = _repo(tmp_path)
    _card(repo, "Moved.\n", where="team/roles")
    (repo / ".agentic-forge").mkdir()
    (repo / ".agentic-forge" / "config.json").write_text(
        json.dumps({"roles": {"dir": "./team/roles/"}}), encoding="utf-8"
    )
    role("reviewer")
    assert settings.resolve(repo).roles_dir == "./team/roles/"
    context = session_start.build_context(str(repo))
    assert "card from team/roles/reviewer.md" in context and "Moved." in context


def test_a_card_linked_outside_the_repo_is_refused(tmp_path: Path, monkeypatch, capsys, role):
    repo = _repo(tmp_path)
    secret = tmp_path / "secret.md"
    secret.write_text("SECRET OUTSIDE\n", encoding="utf-8")
    (repo / _ROLES).mkdir(parents=True)
    os.symlink(secret, repo / _ROLES / "reviewer.md")
    role("reviewer")
    out = _main(repo, monkeypatch, capsys)
    assert "the card resolves outside this repository" in out["systemMessage"]
    assert "SECRET OUTSIDE" not in json.dumps(out)


def test_a_card_linked_inside_the_repo_is_read(tmp_path: Path, role) -> None:
    """A versioned card (`reviewer.md -> reviewer-v3.md`) is a real field shape."""
    repo = _repo(tmp_path)
    target = _card(repo, "Version three.\n", name="reviewer-v3")
    os.symlink(target, repo / _ROLES / "reviewer.md")
    role("reviewer")
    assert "Version three." in session_start.build_context(str(repo))


@pytest.mark.parametrize("kind", ["directory", "too-large", "not-utf8"])
def test_a_card_that_is_not_a_readable_file_gives_a_notice(
    tmp_path: Path, role, kind: str
) -> None:
    repo = _repo(tmp_path)
    path = repo / _ROLES / "reviewer.md"
    path.parent.mkdir(parents=True)
    if kind == "directory":
        path.mkdir()
    elif kind == "too-large":
        path.write_bytes(b"x" * (roles.MAX_CARD_BYTES + 1))
    else:
        path.write_bytes(b"\xff\xfe not text")
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is None and len(loaded.notices) == 1
    assert loaded.notices[0].startswith("agentic-forge: role reviewer: not read")


@pytest.mark.parametrize("ledger", ["../outside.md", "/tmp/ledger.md", "link/ledger.md"])
def test_a_ledger_outside_the_repo_is_refused(tmp_path: Path, role, ledger: str) -> None:
    repo = _repo(tmp_path)
    (tmp_path / "outside.md").write_text("x", encoding="utf-8")
    os.symlink(tmp_path, repo / "link")
    _card(repo, f"---\nledger: {ledger}\n---\nBody.\n")
    role("reviewer")
    loaded = roles.load(repo)
    assert loaded.role is not None and loaded.role.ledger is None
    assert any("role reviewer: ledger" in n and "ignored" in n for n in loaded.notices)
    assert "Ledger" not in session_start.build_context(str(repo))


def test_load_never_raises(tmp_path: Path, monkeypatch, role) -> None:
    def boom(*_args: object) -> roles.Loaded:
        raise RuntimeError("card exploded")

    monkeypatch.setattr(roles, "_load", boom)
    role("reviewer")
    loaded = roles.load(_repo(tmp_path))
    assert loaded == roles.Loaded(notices=("agentic-forge: role reviewer: not loaded "
                                           "(RuntimeError).",))


def test_the_role_notice_is_said_once_per_session(tmp_path: Path, monkeypatch, capsys, role):
    repo = _repo(tmp_path)
    _card(repo, "---\nskills_allow: [nope]\n---\nBody.\n")
    role("reviewer")
    first = _main(repo, monkeypatch, capsys, sid="a")
    assert "no agentic-forge skill called nope" in first["systemMessage"]
    second = _main(repo, monkeypatch, capsys, sid="a", source="compact")
    assert "systemMessage" not in second
    assert "Body." in second["hookSpecificOutput"]["additionalContext"]  # the card comes back
    third = _main(repo, monkeypatch, capsys, sid="b")
    assert "nope" in third["systemMessage"]


# --- settings, smoke, Tier-1b --------------------------------------------------------------------


def test_roles_dir_defaults_and_survives_an_unvalidated_value(tmp_path: Path, monkeypatch) -> None:
    assert settings.resolve(tmp_path, env={}).roles_dir == ".agentic-forge/roles"
    monkeypatch.setitem(sys.modules, "jsonschema", None)
    (tmp_path / ".agentic-forge").mkdir()
    (tmp_path / ".agentic-forge" / "config.json").write_text(
        json.dumps({"roles": {"dir": 7}}), encoding="utf-8"
    )
    assert settings.resolve(tmp_path, env={}).roles_dir == ".agentic-forge/roles"


def test_the_smoke_role_check_fails_when_the_card_is_not_narrowing() -> None:
    failures: list[str] = []
    assert hook_smoke.check_role(failures) == "role run"
    assert failures == []
    hook_smoke.check_role(failures, card="# Smoke role\n\nI exist to be injected.\n")
    assert failures and "in this role, run a matching skill in a subagent" in failures[0]


def test_the_activation_stand_seeds_a_role_card_only_when_asked(tmp_path: Path) -> None:
    plain = activation.prepare_workspace(PLUGIN, tmp_path / "plain")
    assert not (plain / ".agentic-forge").exists()
    repo = activation.prepare_workspace(PLUGIN, tmp_path / "role", role="coordinator")
    card = repo / _ROLES / "coordinator.md"
    assert card.read_text(encoding="utf-8") == (
        PLUGIN / "eval" / "fixtures" / "roles" / "coordinator.md"
    ).read_text(encoding="utf-8")
    loaded = roles.load(repo, env={roles.ROLE_ENV: "coordinator"})
    assert loaded.notices == () and loaded.role is not None
    assert loaded.role.main_thread_skills is False


@pytest.mark.parametrize(
    ("role_name", "error"), [("../x", ValueError), ("no-such-role", FileNotFoundError)]
)
def test_the_activation_stand_refuses_an_unknown_role(tmp_path: Path, role_name, error) -> None:
    with pytest.raises(error):
        activation.prepare_workspace(PLUGIN, tmp_path, role=role_name)


def test_the_activation_runner_checks_the_role_before_any_session(capsys) -> None:
    import run_activation_evals

    argv = ["x", "--env", "AGENTIC_FORGE_ROLE=no-such-role"]
    assert run_activation_evals.main(argv) == 2
    assert "no fixture role card" in capsys.readouterr().out
    argv = ["x", "--env", "AGENTIC_FORGE_ROLE=coordinator", "--empty-workdir"]
    assert run_activation_evals.main(argv) == 2
    assert run_activation_evals.main(["x", "--env", "AGENTIC_FORGE_ROLE=coordinator"]) == 0


# --- the docs a user follows --------------------------------------------------------------------


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


@pytest.mark.parametrize("yaml", [True, False])
def test_the_patterns_card_template_loads_as_documented(tmp_path: Path, monkeypatch, yaml: bool):
    import re

    text = (PLUGIN / "patterns" / "fleet-coordination.md").read_text(encoding="utf-8")
    template = re.search(r"```markdown\n(.*?)```", text, re.DOTALL)
    assert template is not None
    if not yaml:
        monkeypatch.setitem(sys.modules, "yaml", None)
    repo = _repo(tmp_path)
    _card(repo, template.group(1), name="reviewer")
    loaded = roles.load(repo, env={roles.ROLE_ENV: "reviewer"})
    assert loaded.notices == () and loaded.role is not None
    assert loaded.role.main_thread_skills is False
    assert loaded.role.skills_allow == ("code-review",) and loaded.role.skills_deny == ("release",)
    assert loaded.role.ledger == "docs/roles/reviewer-ledger.md"
    assert loaded.role.handoff == "board key roles/reviewer/handoff"


@pytest.mark.parametrize(
    "needle",
    [
        "## Role sessions",
        "`AGENTIC_FORGE_ROLE=<name>`",
        "**What is not mine, and whose it is.**",
        "**Hard rules, with where each came from.**",
        "**Few active rows.**",
        "**A ranked next list.**",
        "**A self-check stamp.**",
        "**A size cap.**",
        "the **hub session id** and the **cursor**",
        "including any a hook has already marked read",
        "walk the new mailbox from zero",
        "Keep the old id-and-cursor pair",
        "**Advance the cursor only after handling** a message",
        "### Nobody waits silently",
        "A hub message does **not** start a turn in an idle window",
        "re-arms its own wake-up on every turn",
        "The card can only **narrow**",
    ],
)
def test_the_fleet_pattern_teaches_role_sessions(needle: str) -> None:
    assert needle in _flat(PLUGIN / "patterns" / "fleet-coordination.md")


def test_the_configuration_doc_says_what_a_role_does_and_does_not() -> None:
    text = _flat(_REPO / "docs" / "configuration.md")
    for needle in (
        "| `roles.dir` | string | `\".agentic-forge/roles\"` |",
        "| `AGENTIC_FORGE_ROLE` |",
        "So is a [role card](#role-sessions): the switch covers the note only.",
        "**The card can only narrow.**",
        "`role <name>: no card at <path>`",
        "in this role, run a matching skill in a subagent, not in the main thread",
    ):
        assert needle in text, needle
    assert "AGENTIC_FORGE_ROLE=<name>" in _flat(_REPO / "README.md")


def test_the_re_anchor_line_is_the_adrs() -> None:
    adr = _flat(_REPO / "docs" / "architecture" / "decisions" / "0118-role-profiles.md")
    assert roles.REANCHOR in adr
    assert "Status: Accepted (implemented" in adr
