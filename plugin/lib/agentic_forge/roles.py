"""Role profiles for long-lived role sessions (ADR 0118).

A session started with ``AGENTIC_FORGE_ROLE=<name>`` holds one role the user defines. Its card is
``<roles.dir>/<name>.md`` in the user's repository (``roles.dir`` defaults to
``.agentic-forge/roles``): free Markdown, with optional frontmatter that can only **narrow** what
the session-start routing note says. The session-start hook injects the card at every start —
startup, resume, clear and compact — so a role comes back after a compaction.

This module reads and renders; the hook composes. Reading is held to the vault's rules: the roles
directory and the card must resolve inside the repository (:func:`vault.repo_boundary`), however
they get there, the card must be a regular UTF-8 file under :data:`MAX_CARD_BYTES`, and nothing
here raises. A problem becomes a notice, which the hook shows once per session. With no role set,
:func:`load` returns nothing and the session context is what it was.

The role name never builds a path outside ``roles.dir``: it is :data:`ROLE_NAME_PATTERN`, with no
separator and no dot. Nothing a card says grants a permission, a tool or a hook behaviour.

Hook-reachable: Python 3.9, stdlib only, PyYAML optional. Without PyYAML (a bare ``python3``) the
frontmatter is read by :func:`_parse_simple`, a strict reader for the few shapes a card uses, so
the narrowing still applies where the field runs it.
"""

from __future__ import annotations

import errno
import os
import posixpath
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_forge import settings
from agentic_forge.frontmatter import FrontmatterError
from agentic_forge.frontmatter import parse as parse_frontmatter
from agentic_forge.vault import repo_boundary

__all__ = [
    "ROLE_ENV",
    "ROLE_NAME_PATTERN",
    "MAX_CARD_BYTES",
    "MAX_BODY_CHARS",
    "MAX_HANDOFF_CHARS",
    "REANCHOR",
    "Role",
    "Loaded",
    "plugin_skills",
    "load",
    "render",
]

ROLE_ENV = "AGENTIC_FORGE_ROLE"
ROLE_NAME_PATTERN = "[a-z0-9][a-z0-9-]{0,39}"
_ROLE_NAME = re.compile(ROLE_NAME_PATTERN)
MAX_CARD_BYTES = 64 * 1024  # a card is about 2 KB in the field; past this it is not read at all
MAX_BODY_CHARS = 4000  # what is injected at every start and compaction
MAX_HANDOFF_CHARS = 200
_MAX_PATH_CHARS = 200  # roles.dir and ledger, as written
_NAMESPACE = "agentic-forge"
_SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
# A skill name as it may be echoed back in a notice; anything else is only counted.
_SHOWABLE = re.compile(r"[A-Za-z0-9:_.-]{1,64}")
# The frontmatter block, as frontmatter.parse takes it: to drop a block that did not parse.
_BLOCK = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n?(.*)\Z", re.DOTALL)

REANCHOR = (
    "After a compaction, a restart or a change of work unit: re-read this card, your ledger and "
    "the latest handoff, compare them with a live artifact (the PR, the board key, the file) "
    "before you act, and write facts agreed this turn to disk before the turn ends."
)
_INVALID_NAME = (
    f"agentic-forge: {ROLE_ENV} is not a role name ({ROLE_NAME_PATTERN}), so no role is loaded."
)
_BAD_DIR = (
    "agentic-forge: roles.dir must be a relative path inside this repository, so no role card is "
    "read."
)
_OUTSIDE_DIR = (
    "agentic-forge: roles.dir resolves outside this repository, so no role card is read."
)


@dataclass(frozen=True)
class Role:
    """A loaded role card. ``card`` and ``ledger`` are paths as shown to the session: relative to
    its working directory, POSIX. ``skills_allow`` is None when the card does not narrow the
    skills, and an empty tuple when it allows none; both hold bare skill names that exist."""

    name: str
    card: str
    body: str
    cut: bool = False
    main_thread_skills: bool = True
    skills_allow: tuple[str, ...] | None = None
    skills_deny: tuple[str, ...] = ()
    ledger: str | None = None
    ledger_found: bool = False
    handoff: str | None = None

    @property
    def narrows_routing(self) -> bool:
        return (
            not self.main_thread_skills or self.skills_allow is not None or bool(self.skills_deny)
        )


@dataclass(frozen=True)
class Loaded:
    """What :func:`load` found: the role, if one is loaded, and the notices for the session."""

    role: Role | None = None
    notices: tuple[str, ...] = ()


def plugin_skills(skills_dir: Path = _SKILLS_DIR) -> frozenset[str]:
    """The names of the skills this plugin ships: every folder of ``skills_dir`` with a SKILL.md."""
    try:
        return frozenset(
            entry.name for entry in skills_dir.iterdir() if (entry / "SKILL.md").is_file()
        )
    except OSError:
        return frozenset()


def load(
    cwd: Path | str,
    *,
    env: Mapping[str, str] | None = None,
    skills_dir: Path = _SKILLS_DIR,
) -> Loaded:
    """The role this session holds, read from its card, and what is worth telling about it.

    No role set (unset or empty) gives ``Loaded()``: nothing is read. Never raises: an error that
    is not foreseen below becomes a notice naming its type, like a hook crash."""
    source = os.environ if env is None else env
    name = source.get(ROLE_ENV, "")
    if not name:
        return Loaded()
    if not _ROLE_NAME.fullmatch(name):
        return Loaded(notices=(_INVALID_NAME,))
    try:
        return _load(cwd, name, skills_dir)
    except Exception as exc:  # fail-soft: a role card must never break a session start
        return Loaded(notices=(f"agentic-forge: role {name}: not loaded ({type(exc).__name__}).",))


def _inside(real: str, boundary: str) -> bool:
    return real == boundary or real.startswith(boundary.rstrip(os.sep) + os.sep)


def _relative(value: Any) -> str | None:
    """``value`` if it is a path that may be joined to the session's directory: a non-empty string,
    not absolute, not too long, no NUL. None otherwise."""
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_PATH_CHARS:
        return None
    if "\x00" in value or os.path.isabs(value) or value.startswith(("~", "\\")):
        return None
    return value


def _shown_path(*parts: str) -> str:
    """A path for the session to read: POSIX, normalised, printable characters only."""
    joined = posixpath.normpath(posixpath.join(*(p.replace("\\", "/") for p in parts)))
    return "".join(ch for ch in joined if ch.isprintable())


def _load(cwd: Path | str, name: str, skills_dir: Path) -> Loaded:
    boundary = repo_boundary(cwd)
    roles_dir = _relative(settings.resolve(cwd).roles_dir)
    if roles_dir is None:
        return Loaded(notices=(_BAD_DIR,))
    directory = Path(cwd) / roles_dir
    if not _inside(os.path.realpath(directory), boundary):
        return Loaded(notices=(_OUTSIDE_DIR,))
    card_path = directory / f"{name}.md"
    shown = _shown_path(roles_dir, f"{name}.md")
    text, problem = _read_card(card_path, boundary)
    if text is None:
        return Loaded(notices=(f"agentic-forge: role {name}: {problem} {shown}.",))
    notices: list[str] = []
    front, body = _split(text)
    if front is None:
        notices.append(
            f"agentic-forge: role {name}: the card's frontmatter could not be read, so it is "
            "ignored; the card body is still injected."
        )
        front = {}
    fields = _Fields(name, front, plugin_skills(skills_dir), notices)
    ledger, ledger_found = _ledger(cwd, boundary, fields)
    body, cut = _body(body)
    role = Role(
        name=name,
        card=shown,
        body=body,
        cut=cut,
        main_thread_skills=fields.main_thread_skills(),
        skills_allow=fields.skills("skills_allow"),
        skills_deny=fields.skills("skills_deny") or (),
        ledger=ledger,
        ledger_found=ledger_found,
        handoff=fields.handoff(),
    )
    return Loaded(role=role, notices=tuple(notices))


def _read_card(path: Path, boundary: str) -> tuple[str | None, str]:
    """The card's text, or None and why not (the reason reads before the card's path). The card
    may be a link, as long as it resolves inside the repository; it is opened at its real path,
    without following a link and without blocking, and must be a regular UTF-8 file."""
    if not os.path.lexists(path):
        return None, "no card at"
    real = os.path.realpath(path)
    if not _inside(real, boundary):
        return None, "not read: the card resolves outside this repository:"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(real, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:  # it became a link after it was resolved
            return None, "not read: the card changed while it was read:"
        return None, f"not read ({type(exc).__name__}):"
    if not stat.S_ISREG(os.fstat(fd).st_mode):  # before fdopen, which refuses a directory
        os.close(fd)
        return None, "not read: not a regular file:"
    with os.fdopen(fd, "rb") as handle:
        raw = handle.read(MAX_CARD_BYTES + 1)
    if len(raw) > MAX_CARD_BYTES:
        return None, f"not read: the card is larger than {MAX_CARD_BYTES} bytes:"
    try:
        return raw.decode("utf-8"), ""
    except UnicodeDecodeError:
        return None, "not read: the card is not UTF-8 text:"


def _split(text: str) -> tuple[dict[str, Any] | None, str]:
    """``(frontmatter, body)``. A card with no frontmatter is ``({}, text)``; one whose frontmatter
    cannot be read is ``(None, body)``, the block dropped when its fences close."""
    if not text.startswith("---"):
        return {}, text
    try:
        return parse_frontmatter(text)
    except FrontmatterError as exc:
        block = _BLOCK.match(text)
        if block is None:
            return None, text
        if isinstance(exc.__cause__, ImportError):  # a bare python3 without PyYAML
            simple = _parse_simple(block.group(1))
            if simple is not None:
                return simple, block.group(2)
        return None, block.group(2)


_KEY_LINE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*):[ \t]*(.*)")
_ITEM_LINE = re.compile(r"[ \t]*-[ \t]+(.*)")
_COMMENT = re.compile(r"[ \t]#")


def _uncommented(value: str) -> str:
    """``value`` without a trailing ``# comment``, as YAML reads it: a ``#`` after a blank starts
    one, except inside a quoted scalar."""
    value = value.strip()
    if value[:1] in ("'", '"'):
        end = value.find(value[0], 1)
        if end != -1 and (not value[end + 1 :].strip() or value[end + 1 :].lstrip()[:1] == "#"):
            return value[: end + 1]
        return value
    found = _COMMENT.search(value)
    return value[: found.start()].rstrip() if found else value


# The booleans PyYAML reads (YAML 1.1), so a card means the same with and without it.
_YAML_BOOLS = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False}


def _scalar(text: str) -> Any:
    """One YAML scalar of the shapes a card uses: a boolean, a quoted or a plain string."""
    value = text.strip()
    if value.lower() in _YAML_BOOLS:
        return _YAML_BOOLS[value.lower()]
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _parse_simple(block: str) -> dict[str, Any] | None:
    """The frontmatter ``block`` without PyYAML, or None if it holds anything but ``key: value``
    lines, ``key: [a, b]`` flow lists, ``key:`` followed by ``- item`` lines, blank lines and
    ``#`` comment lines. Strict on purpose: what it cannot read is reported as unread, never
    guessed."""
    data: dict[str, Any] = {}
    open_list: list[Any] | None = None
    for line in block.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = _ITEM_LINE.fullmatch(line)
        if item is not None:
            if open_list is None:
                return None
            open_list.append(_scalar(_uncommented(item.group(1))))
            continue
        pair = _KEY_LINE.fullmatch(line)
        if pair is None:
            return None
        key, value = pair.group(1), _uncommented(pair.group(2))
        open_list = None
        if not value:
            open_list = data[key] = []
        elif value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            data[key] = [_scalar(part) for part in inner.split(",")] if inner else []
        else:
            data[key] = _scalar(value)
    return data


class _Fields:
    """The card's frontmatter, field by field: a value of the wrong shape is ignored with a notice,
    and an unknown key is ignored without one."""

    def __init__(
        self, name: str, front: dict[str, Any], skills: frozenset[str], notices: list[str]
    ) -> None:
        self.name, self.front, self.known, self.notices = name, front, skills, notices

    def ignore(self, key: str, why: str) -> None:
        self.notices.append(f"agentic-forge: role {self.name}: {key} {why}, so it is ignored.")

    def main_thread_skills(self) -> bool:
        value = self.front.get("main_thread_skills", True)
        if isinstance(value, bool):
            return value
        self.ignore("main_thread_skills", "is not true or false")
        return True

    def skills(self, key: str) -> tuple[str, ...] | None:
        """The skills a list names that this plugin ships, deduplicated, in order; an
        ``agentic-forge:`` prefix is allowed. The rest are dropped, with a notice naming them."""
        if key not in self.front or self.front[key] is None:
            return None
        value = self.front[key]
        if not isinstance(value, list):
            self.ignore(key, "is not a list of skill names")
            return None
        kept: list[str] = []
        dropped: list[str] = []
        unshown = 0
        for entry in value:
            bare = entry.strip() if isinstance(entry, str) else ""
            if bare.startswith(f"{_NAMESPACE}:"):
                bare = bare[len(_NAMESPACE) + 1 :]
            if bare in self.known:
                if bare not in kept:
                    kept.append(bare)
            elif isinstance(entry, str) and _SHOWABLE.fullmatch(entry.strip()):
                dropped.append(entry.strip())
            else:
                unshown += 1
        if dropped or unshown:
            named = ", ".join(dropped)
            if unshown:
                more = f"{unshown} other entr{'y' if unshown == 1 else 'ies'}"
                named = f"{named} and {more}" if named else more
            self.notices.append(
                f"agentic-forge: role {self.name}: {key} names no agentic-forge skill called "
                f"{named}; dropped."
            )
        return tuple(kept)

    def ledger(self) -> Any:
        return self.front.get("ledger")

    def handoff(self) -> str | None:
        value = self.front.get("handoff")
        if value is None:
            return None
        if not isinstance(value, str):
            self.ignore("handoff", "is not text")
            return None
        line = "".join(ch for ch in " ".join(value.split()) if ch.isprintable())
        if len(line) > MAX_HANDOFF_CHARS:
            self.notices.append(
                f"agentic-forge: role {self.name}: handoff is longer than {MAX_HANDOFF_CHARS} "
                "characters, so it is cut."
            )
            line = line[: MAX_HANDOFF_CHARS - 1].rstrip() + "…"
        return line or None


def _ledger(cwd: Path | str, boundary: str, fields: _Fields) -> tuple[str | None, bool]:
    """``(shown path, found)`` for the card's ledger, or ``(None, False)`` without a usable one.
    A pointer only: the ledger is never read here, so the per-start cost stays bounded."""
    raw = fields.ledger()
    if raw is None:
        return None, False
    value = _relative(raw)
    if value is None:
        fields.ignore("ledger", "is not a relative path inside this repository")
        return None, False
    real = os.path.realpath(Path(cwd) / value)
    if not _inside(real, boundary):
        fields.ignore("ledger", "resolves outside this repository")
        return None, False
    return _shown_path(value), os.path.isfile(real)


def _body(text: str) -> tuple[str, bool]:
    """The card body as injected: newlines normalised, control and bidi characters dropped (tabs
    and line breaks kept), cut at :data:`MAX_BODY_CHARS`. ``(body, cut)``."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    clean = "".join(ch for ch in text if ch.isprintable() or ch in "\n\t").strip()
    if len(clean) <= MAX_BODY_CHARS:
        return clean, False
    return clean[:MAX_BODY_CHARS].rstrip(), True


def render(role: Role) -> str:
    """The role block the session-start hook injects after the routing note."""
    lines = [f"Role: {role.name} (card from {role.card}, provided by this repository)", ""]
    if role.body:
        lines += [role.body, ""]
    if role.cut:
        lines.append(
            f"(The card was cut at {MAX_BODY_CHARS:,} characters; the rest is not injected. Keep "
            "a role card under that.)"
        )
    if role.ledger is not None:
        if role.ledger_found:
            lines.append(f"Ledger: `{role.ledger}`. Read it now, before acting.")
        else:
            lines.append(f"ledger not found: {role.ledger}")
    if role.handoff:
        lines.append(f"Handoff: {role.handoff}")
    lines.append(REANCHOR)
    return "\n".join(lines)
