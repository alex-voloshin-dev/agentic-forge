#!/usr/bin/env python3
"""SessionStart hook: inject the routing note, the session's role card and the vault map.

Reads the hook payload on stdin (using ``cwd`` as the repo root), builds a compact map of the
project's knowledge vault via :func:`agentic_forge.vault.session_summary` (ADR 0018), and emits it
as SessionStart ``additionalContext``, after the skill-routing note, the role card of a session
started with ``AGENTIC_FORGE_ROLE`` (ADR 0118), and any once-per-session notices (a half-done state
migration, a config file that had to be dropped, a role card that could not be read). It **never
blocks the session**: any error exits 0 — recorded regardless of the diagnostics toggle and
announced once — because a knowledge injection must never break session startup.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

# The hook ships inside the plugin; add the plugin's lib to the path so we can import the shared,
# tested vault helpers. <plugin>/hooks/scripts/session_start.py -> <plugin>/lib
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

from agentic_forge import diagnostics, observability, roles, settings, vault  # noqa: E402

# The measured problem (ADR 0088): a session reaches for the matching skill on ~0.35 of the
# requests squarely in its domain, and the rate falls the EASIER the task is to just do by hand —
# `skill-factory` (no by-hand path; a maintainer skill since ADR 0105) fired 1.000, `code-review` /
# `develop` fired 0.000. A skill's description makes it findable; nothing told the model that
# finding it is the point. This line does, in the one channel that reaches every session, and its
# whole cost is these two sentences (the note's third, DELEGATION_SENTENCE below, adds ~240
# characters). It used to add "*especially* when doing it directly looks
# straightforward", which a fleet reported fighting `develop`'s own small-change path and project
# rules like "subagents only when the work needs them": the skill sizes its process to the change,
# so the note says that instead of pushing the full process onto a one-line fix. The hook runs on
# every SessionStart source, compaction included; that re-injection is deliberate (it is what
# keeps the routing alive in a long session).
_ROUTING_LEAD = (
    "agentic-forge skills are WORKFLOWS, not reference material: each one runs a multi-step "
    "process (fan-out, review gates, handoff artifacts) that doing the task by hand skips. "
)
_MATCH_ANY = (
    "When a request matches an agentic-forge skill's description — reviewing a change, "
    "implementing a planned step, designing, planning, researching, cutting a release — "
)
_INVOKE = "invoke that skill rather than doing the work directly"
_TAIL = "; the skill itself scales its process to the size of the change."
SKILL_ROUTING_NOTE = _ROUTING_LEAD + _MATCH_ANY + _INVOKE + _TAIL

# How a role card narrows the note (ADR 0118). Advisory, as the field asked: nothing here blocks a
# skill. `main_thread_skills: false` replaces the invoke clause; `skills_allow` replaces the list
# of examples with the skills the role uses; `skills_deny` adds a sentence, worded as the advice it
# is ("should not", field review item 11). Without a role, or with a card that narrows nothing, the
# note is SKILL_ROUTING_NOTE byte for byte.
_IN_A_SUBAGENT = "in this role, run a matching skill in a subagent, not in the main thread"
_MATCH_ALLOWED = (
    "When a request matches the description of one of the agentic-forge skills this role uses — "
    "{skills} — "
)
_NO_SKILLS = "This role runs no agentic-forge skill."
_DENIED = " This role should not run: {skills}."

# Item 6 of the field queue (ADR 0113, amended 2026-11-27): a fleet found that setting a cheaper
# subagent model made each delegation cheaper but started none — eleven sessions over two weeks did
# not hand off bulk reading until a pattern said when. The pattern alone reaches a session only when
# it goes looking for delegation advice, so one sentence here names it. `{pattern}` becomes the
# pattern's absolute path in this install, which the session can `Read` as is.
DELEGATION_SENTENCE = (
    "For large bulk reading (a log, diff or document read only for a few facts) or a mechanical "
    "multi-file edit, delegate to a low-cost subagent with a short brief and keep the judgement "
    "yourself; when and how: `{pattern}`."
)
_DELEGATION_PATTERN = Path(__file__).resolve().parents[2] / "patterns" / "cheap-delegation.md"


def _skills(names: tuple[str, ...]) -> str:
    return ", ".join(f"`agentic-forge:{name}`" for name in names)


def _routing_sentences(role: roles.Role | None) -> str:
    """The routing sentences, narrowed by ``role``'s card when it says so."""
    if role is None or not role.narrows_routing:
        return SKILL_ROUTING_NOTE
    allowed = role.skills_allow
    if allowed is not None:
        allowed = tuple(name for name in allowed if name not in role.skills_deny)
    if allowed == ():
        return _ROUTING_LEAD + _NO_SKILLS
    match = _MATCH_ANY if allowed is None else _MATCH_ALLOWED.format(skills=_skills(allowed))
    act = _INVOKE if role.main_thread_skills else _IN_A_SUBAGENT
    note = _ROUTING_LEAD + match + act + _TAIL
    if role.skills_deny:
        note += _DENIED.format(skills=_skills(role.skills_deny))
    return note


def routing_note(pattern: Path = _DELEGATION_PATTERN, *, role: roles.Role | None = None) -> str:
    """The whole note: the routing sentences (narrowed by ``role``'s card, ADR 0118), then the
    delegation one naming ``pattern``."""
    return f"{_routing_sentences(role)} {DELEGATION_SENTENCE.format(pattern=pattern)}"


def _is_agent(agent_type: object) -> bool:
    """A payload with an ``agent_type`` is a session started as an agent (``claude --agent``), not
    the main session a role card is for (ADR 0118, field review item 5)."""
    return isinstance(agent_type, str) and bool(agent_type.strip())


# Claude Code caps a hook's output at 10,000 characters and replaces a longer one with a file
# pointer and a preview, so a role's instructions would vanish. The whole additionalContext, notices
# included, stays under this many UTF-16 code units, the cap's own measure (ADR 0118, reviews 1-2).
CONTEXT_BUDGET = 9500
NOTICES_BUDGET = 1500  # all notices together; each is at most roles.MAX_NOTICE_UNITS
_VAULT_TRIMMED = (
    "(the vault map is trimmed here to fit the session context; read {vault}/ for the rest)"
)


def _vault_pointer(cwd: str) -> str:
    """The line a trimmed vault map ends with, and all of it when nothing else fits."""
    return _VAULT_TRIMMED.format(vault=os.path.abspath(vault.vault_path(cwd)))


def _fit_vault(summary: str, room: int, cwd: str = ".") -> str:
    """``summary`` whole if it fits in ``room`` units, else its first lines and a pointer to the
    vault's absolute path, or just the pointer, or nothing: the first thing the budget takes."""
    if roles.units(summary) <= room:
        return summary
    pointer = _vault_pointer(cwd)
    kept: list[str] = []
    for line in summary.rstrip("\n").split("\n"):
        if roles.units("\n".join([*kept, line, pointer])) > room:
            break
        kept.append(line)
    text = "\n".join([*kept, pointer])
    return text if roles.units(text) <= room else ""


def bounded_notices(notices: list[str]) -> str:
    """The notices joined, at most :data:`NOTICES_BUDGET` units, the ones that do not fit counted
    in a last line. A role notice is already cut at ``roles.MAX_NOTICE_UNITS`` (its text comes from
    the repository); the plugin's own are kept or left out whole, since one may end in a command to
    run, which a cut would break. Only a first notice longer than the whole budget is cut."""
    present = [n for n in notices if n]
    kept: list[str] = []
    for index, notice in enumerate(present):
        rest = len(present) - index
        tail = f"agentic-forge: … and {rest} more notice{'s' if rest > 1 else ''}"
        if roles.units("\n\n".join([*kept, notice])) <= NOTICES_BUDGET - roles.units(tail) - 2:
            kept.append(notice)
        elif not kept:
            kept.append(roles.clip_units(notice, NOTICES_BUDGET - roles.units(tail) - 2))
        else:
            kept.append(tail)
            break
    return "\n\n".join(kept)


def build_context(
    cwd: str,
    *,
    source: str = "startup",
    agent_type: object = None,
    loaded: roles.Loaded | None = None,
    budget: int = CONTEXT_BUDGET,
) -> str:
    """The ``additionalContext`` to inject for repo ``cwd``, in at most ``budget`` characters.

    The routing note goes first, whether or not the repo has a knowledge vault, unless
    ``routing_note.enabled`` is off (``AGENTIC_FORGE_ROUTING_NOTE=0`` — the switch its own A/B uses,
    ADR 0091). The role block of a session started with ``AGENTIC_FORGE_ROLE`` comes next, whether
    or not the note is on: that switch covers the note only (ADR 0118). ``source`` is the
    SessionStart source (a card with ``inject: compact`` is injected whole on ``compact`` only), and
    a session with an ``agent_type`` gets no role block. ``loaded`` is the role when the caller has
    read it already. The vault map follows when there is one.

    The budget, by priority: the routing note and the role block's first line, pointers and
    re-anchor line are never cut; then the card body; then the ledger's inlined head, whole or its
    longest first part that fits (``roles.render``); the vault map takes what is left, trimmed with
    a pointer. The room of that pointer line is kept out of the role block's, so a session with a
    vault still learns it has one. With no role set and a vault map that fits, the output is what
    it was before roles existed."""
    if _is_agent(agent_type):
        loaded = roles.Loaded()
    elif loaded is None:
        loaded = roles.load(cwd, source=source)
    note = routing_note(role=loaded.role) if settings.resolve(cwd).routing_note_enabled else ""
    summary = vault.session_summary(cwd)
    room = budget - (roles.units(note) + 2 if note else 0)
    if summary.strip():
        room -= roles.units(_vault_pointer(cwd)) + 2  # the vault map's last line, kept for it
    card = roles.render(loaded, source=source, budget=room)
    head = "\n\n".join(p for p in (note, card) if p.strip())
    if summary.strip():
        summary = _fit_vault(summary, budget - (roles.units(head) + 2 if head else 0), cwd)
    context = "\n\n".join(p for p in (head, summary) if p.strip())
    # The last resort, for what no card can reach (a checkout path thousands of characters long):
    # the budget holds whatever the parts above did.
    return roles.clip_units(context, max(0, budget))


_CONFIG_MARKER = "settings:dropped-config"
_OUTSIDE_VAULT_MARKER = "knowledge:outside-repo"
_ROLE_MARKER = "roles:notice"  # {session, items: [digest of each notice text said]}


def config_notice(cwd: str, resolved: settings.Settings, session_id: str | None) -> str:
    """The warnings for config ``resolve`` had to ignore — the FIRST time this session, then "".

    A malformed or schema-invalid ``config.json`` is ignored whole (`test_gate.skip`,
    `pr_watcher.enabled`, every key in it silently at its default), and the stderr line every hook
    printed on every tool call reached nobody. This is the one place a session can read it."""
    if not resolved.warnings:
        return ""
    if not diagnostics.once_per_session(cwd, _CONFIG_MARKER, session_id):
        return ""
    return "\n".join(resolved.warnings)


def outside_vault_notice(cwd: str, session_id: str | None) -> str:
    """Say once per session that a vault is not being read: without this, one kept elsewhere would
    just vanish from the session on upgrade (ADR 0102)."""
    notice = vault.outside_repo_notice(cwd)
    if notice and diagnostics.once_per_session(cwd, _OUTSIDE_VAULT_MARKER, session_id):
        return notice
    return ""


def role_notice(
    cwd: str,
    session_id: str | None,
    *,
    agent_type: object = None,
    loaded: roles.Loaded | None = None,
) -> str:
    """What is wrong with this session's role, if anything: each notice once per session, then "".
    An invalid name, a card that is missing or not read, frontmatter that was ignored, a role left
    unset while cards exist: the role block itself is injected at every start, but these are said
    once (ADR 0118). Each notice is checked on its own, by a hash of its text, so when the set
    changes within a session only the new ones are said: a bad ``roles.applies_to`` entry said
    alone is not said again when the session later moves under a listed directory and "cards
    exist" joins it (ADR 0118, amendment of 2026-12-09). A notice whose text changes (a card fixed
    and broken differently) is a new one and is said. The ones to say keep their order and are
    joined by newlines; a text that occurs twice in one load is said twice, as before. Nothing
    without a session id, nor to a session started as an agent."""
    if _is_agent(agent_type):
        return ""
    notices = (loaded if loaded is not None else roles.load(cwd)).notices
    said: list[str] = []
    fresh: set[str] = set()
    for text in notices:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        # One entry under one key, reset when the session changes, at most 32 digests: it cannot
        # grow (review round 2, G). One load gives at most about 20 notices (one per card field,
        # ten for also_read), so none of them is pushed out by the others of the same start.
        if digest in fresh or diagnostics.once_per_session_item(
            cwd, _ROLE_MARKER, session_id, digest
        ):
            fresh.add(digest)
            said.append(text)
    return "\n".join(said)


def main() -> int:
    cwd = "."
    session_id: str | None = None
    try:
        payload = json.load(sys.stdin)
        cwd = str(payload.get("cwd") or ".")
        session_id = payload.get("session_id")
        source = str(payload.get("source") or "startup")
        agent_type = payload.get("agent_type")
        # Once-per-session log rotation (size-bounded; never raises) — the natural place for it:
        # cheap here, and the per-event hooks stay pure appends. The diagnostics log gets the
        # audit log's bounds: every hook crash is recorded regardless of the toggle now, so it
        # can no longer be left to grow forever.
        limits = settings.resolve(cwd)
        root = diagnostics.main_repo_root(cwd)
        bounds = {
            "max_bytes": limits.logs_max_bytes,
            "keep_bytes": limits.logs_keep_bytes,
            "archives": limits.logs_archives,
        }
        observability.rotate_audit(root, **bounds)
        observability.rotate_diagnostics(root, **bounds)
        # Surface a half-done state migration ONCE per session: it is otherwise silent in
        # both directions — orphaned history and a resurrected in-repo directory (ADR 0080).
        # It used to go to stderr, which a SessionStart hook exiting 0 does not show anyone: the
        # field bundle that reported the orphan was collected two months after this notice
        # "fired". It now goes where a session can actually read it (ADR 0081). A dropped config
        # file is the same story and takes the same channel.
        notices = [
            diagnostics.legacy_state_notice(cwd),
            config_notice(cwd, limits, session_id),
            outside_vault_notice(cwd, session_id),
        ]
        # Separately: its failure must not throw away notices whose once-per-session marker has
        # just been spent, or a repo could hide warnings about itself (ADR 0102).
        context = ""
        notice = bounded_notices(notices)
        try:
            # The role is read once and handed to both uses.
            loaded = roles.Loaded() if _is_agent(agent_type) else roles.load(cwd, source=source)
            notices.append(role_notice(cwd, session_id, agent_type=agent_type, loaded=loaded))
            notice = bounded_notices(notices)
            budget = CONTEXT_BUDGET - (roles.units(notice) + 2 if notice else 0)
            context = build_context(
                cwd, source=source, agent_type=agent_type, loaded=loaded, budget=budget
            )
        except Exception as exc:
            crash = diagnostics.hook_crash(
                cwd, "session-start", exc, session_id=session_id, severity="minor", type_only=True
            )
            notice = bounded_notices([*notices, crash.get("systemMessage", "")])
        if notice:
            context = f"{notice}\n\n{context}" if context.strip() else notice
        context = roles.clip_units(context, CONTEXT_BUDGET)  # the guarantee, whatever came before
        if context.strip():
            output: dict[str, object] = {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": context,
                }
            }
            if notice:
                output["systemMessage"] = notice  # shown to the operator, not just to the model
            print(json.dumps(output))
    except Exception as exc:
        # A knowledge injection must never block session start — fail open (exit 0), but record the
        # crash (regardless of the diagnostics toggle) and say so, so a vault/injection bug isn't
        # silent (parity with the other hooks, ADR 0039).
        crash = diagnostics.hook_crash(
            cwd, "session-start", exc, session_id=session_id, severity="minor", type_only=True
        )
        if crash:
            print(json.dumps(crash))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
