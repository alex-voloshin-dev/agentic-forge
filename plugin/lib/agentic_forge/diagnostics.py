"""Self-diagnostics channel: collect the plugin's own errors + behaviour anomalies (ADR 0039).

Where :mod:`observability` rolls up tool *usage* from ``audit.jsonl``, this module collects what
went *wrong* — guardrail denials/warnings, hook crashes, and pipeline failures — into a redacted,
user-level ``diagnostics.jsonl`` (see :func:`state_root`) so maintainers can fix the plugin.
Capture is
**opt-in** (``AGENTIC_FORGE_DIAGNOSTICS``) except for what must always be auditable — outward
actions and the hooks' own crashes (``force``) — **never blocks** a caller, **never leaks secrets**
(every string is passed through :func:`guardrails.redact_secrets`), and **never sends anything
outward** — it is a local log a maintainer reviews/digests.

Pure (deterministic, fully tested): ``signature`` / ``make_event`` / ``parse_lines`` / ``digest`` /
``render``. Thin I/O seam: ``enabled`` / ``record_event`` / ``emit`` / ``load``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import artifact_home, guardrails, handoff, settings, state_io

__all__ = [
    "DIAGNOSTICS_PATH",
    "DIAGNOSTICS_FILE",
    "STATE_DIRNAME",
    "repo_slug",
    "state_root",
    "user_state_root",
    "state_file",
    "state_anchor",
    "DROPPED_LEGACY_FILES",
    "LEGACY_STATE_FILES",
    "write_state",
    "append_state",
    "once_per_session",
    "once_per_session_item",
    "hook_notice",
    "hook_crash_notice",
    "hook_crash",
    "current_state_file",
    "dropped_legacy_notice",
    "existing_state_file",
    "ignored_legacy_files",
    "KINDS",
    "DEFAULT_REVIEW_CAP",
    "Problem",
    "Digest",
    "main_repo_root",
    "signature",
    "make_event",
    "record_event",
    "emit",
    "parse_lines",
    "digest",
    "render",
    "load",
    "review_anomaly",
    "review_paths",
    "scan_reviews",
]

DIAGNOSTICS_PATH = ".agentic-forge/diagnostics.jsonl"  # legacy in-repo location (readers only)
DIAGNOSTICS_FILE = "diagnostics.jsonl"  # resolved under state_root() — ADR 0072
KINDS = ("block", "warning", "error", "anomaly")
DEFAULT_REVIEW_CAP = handoff.REVIEW_LOOP_BUDGET  # canonical bounded review-loop budget (handoff.py)
REVIEW_GLOB = "docs/sdlc/**/review*.md"  # review handoff artifacts: code-review's
# `review.md` AND the per-round `review-<artifact>.md` the seven writer loops persist (0067). The
# loops write them into a repository's own feature folder when it has one (artifact_home), so
# `scan_reviews` also reads `review*.md` beside a feature document anywhere in the bounded walk.
_MAX_LEN = 500  # cap each string so a giant traceback can't bloat the log
_SEVERITY_ORDER = {"blocker": 0, "major": 1, "minor": 2, "nit": 3}
# Volatile bits (hex/object ids, absolute paths, bare numbers) normalised out so the SAME problem
# fingerprints to one stable signature across runs (different temp paths / line counts / pids).
_VOLATILE = re.compile(r"0x[0-9a-fA-F]+|/[^\s'\"]+|\b\d+\b")


# Plugin-GENERATED state (logs, queues, job state) lives at the USER level by default (ADR 0072).
# A field report: a standing operator policy forbids agent state inside project repositories —
# earlier tools leaked state dirs into src/, build output, worktrees and deep package trees, and
# sweeping them up was recurring manual toil. `<repo>/.agentic-forge/config.json` is exempt: it is
# committed CONFIGURATION, not generated state, and is legitimately repo-scoped.
STATE_DIRNAME = ".agentic-forge"


def repo_slug(root: Path | str) -> str:
    """A stable, collision-resistant directory name for a repo under the user-level state root.

    The basename alone would collide across two checkouts of the same project, so a short digest
    of the absolute path is appended."""
    resolved = Path(root).resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
    return f"{resolved.name}-{digest}"


def state_root(cwd: Path | str) -> Path:
    """Where this plugin writes generated state for the repo containing ``cwd``.

    ``~/.agentic-forge/state/<repo>-<hash>/`` by default; ``<repo>/.agentic-forge/`` only when
    the operator's own config enables ``state.in_repo``: a repo's config cannot (ADR 0102). Never
    raises — an unreadable config falls back to the user-level default, which is the direction that
    cannot dirty someone's repository. The repo's file is not opened, since it cannot change the
    answer, and this runs while the tree may be a pull request's (ADR 0103)."""
    root = main_repo_root(cwd)
    try:
        from . import settings as _settings

        if _settings.resolve(root, repo_file=False).state_in_repo:
            return root / STATE_DIRNAME
    except Exception:  # noqa: BLE001 — a state path must resolve even if config resolution breaks
        pass
    return user_state_root(cwd)


def user_state_root(cwd: Path | str) -> Path:
    """The user-level state directory for the repo containing ``cwd``, whatever ``state.in_repo``
    says: what must not sit in a repo uses this rather than :func:`state_root` (ADR 0103)."""
    root = main_repo_root(cwd)
    base = os.environ.get("AGENTIC_FORGE_STATE_HOME")
    # The env override exists for two reasons: an operator relocating state (XDG-style layouts,
    # a shared box), and hermetic tests — without it every test would write into the developer's
    # real home directory, which is the exact pollution this ADR is removing from repos.
    home = Path(base) if base else Path.home() / STATE_DIRNAME
    return home / "state" / repo_slug(root)


def legacy_state_notice(cwd: Path | str) -> str:
    """A one-line notice when a legacy in-repo state dir still holds files, or "" if not.

    The migration failure this exists for is **silent in both directions at once** (ADR 0080): a
    user who moves the directory to a guessed name orphans their history *and* keeps the in-repo
    directory alive, because :func:`existing_state_file` finds no file at the resolved root and
    falls back to the legacy path — which then keeps growing. Everything behaves correctly and the
    cleanup looks like it worked. Naming the resolved root is what turns a wrong guess visible."""
    root = main_repo_root(cwd)
    legacy = root / STATE_DIRNAME
    if not legacy.is_dir():
        return ""
    # Only the names the migration handles, so that following this notice ends it, and never a name
    # read from the directory: a repo chooses those, and this line reaches the model (ADR 0102).
    stale = sorted(n for n in LEGACY_STATE_FILES if state_io.readable(legacy / n, root))
    if not stale:
        return ""
    resolved = state_root(cwd)
    if resolved == legacy:  # state.in_repo is on — this is where it belongs
        return ""
    # The real path, not ${CLAUDE_PLUGIN_ROOT}: hooks get that variable, a shell usually does not.
    command = f"python3 -E {shlex.quote(str(_MIGRATE_CLI))} --repo {shlex.quote(str(root))}"
    moving = [name for name in stale if name not in DROPPED_LEGACY_FILES]
    dropped = [name for name in stale if name in DROPPED_LEGACY_FILES]
    parts = ["agentic-forge:"]
    if moving:
        parts.append(
            f"runtime state still lives in the repo ({', '.join(moving)}). "
            f"Its home is now {resolved}."
        )
    if dropped:
        parts.append(dropped_legacy_notice(dropped))
    parts.append(
        f"To see what would happen, run `{command}`; add `--apply` to merge what moves and "
        "remove them from the repo (ADR 0072/0080/0103)."
    )
    return " ".join(parts)


def dropped_legacy_notice(names: list[str]) -> str:
    """The sentence that names legacy files which are no longer read. ``names`` come from
    :data:`DROPPED_LEGACY_FILES`, never from a directory listing."""
    return (
        f"Not read and not imported, because a repo can commit them: {', '.join(names)} under "
        f"{STATE_DIRNAME}/ (ADR 0103)."
    )


def ignored_legacy_files(cwd: Path | str) -> list[str]:
    """Which of :data:`DROPPED_LEGACY_FILES` sit at the in-repo location without it being the state
    root, so that a caller about to ignore one can say so."""
    root = main_repo_root(cwd)
    legacy = root / STATE_DIRNAME
    if state_root(cwd) == legacy:
        return []
    return [name for name in DROPPED_LEGACY_FILES if state_io.readable(legacy / name, root)]


def state_file(cwd: Path | str, filename: str) -> Path:
    """The path a WRITER must use for a state file (ADR 0072/0081) — always under
    :func:`state_root`, never the legacy in-repo location.

    It exists because the rule "writes always go to the state root" was only a docstring, and four
    write sites reached for the reader helper instead. That made the legacy directory
    self-perpetuating: once a legacy audit log existed in the repo, every later append went back
    into the repository, so the migration could never finish. A field bundle found 18 765 records
    written there over 19 days, *after* that repo had been migrated."""
    return state_root(cwd) / filename


def _state_location(cwd: Path | str) -> tuple[Path, Path]:
    """``(state root, anchor)`` for the repo containing ``cwd``; see :func:`state_anchor`."""
    root = main_repo_root(cwd)
    state = state_root(root)
    return state, root if state == root / STATE_DIRNAME else state


def state_anchor(cwd: Path | str) -> Path:
    """The directory below which a state path may not cross a symlink (ADR 0102). In a repo that is
    the repo root, so a linked ``.agentic-forge`` is refused. At user level it is the state root
    itself: a checkout cannot plant anything at or above it, and relocating ``~/.agentic-forge``, or
    one repo's ``<slug>``, with a link is the operator's to do."""
    return _state_location(cwd)[1]


def write_state(cwd: Path | str, filename: str, text: str) -> Path:
    """Atomically write a state file; return its path. Raises ``OSError``, including
    :class:`state_io.StateWriteRefused` for a path a checkout has made unsafe."""
    state, anchor = _state_location(cwd)
    path = state / filename
    state_io.write_text(path, text, anchor=anchor)
    return path


def append_state(cwd: Path | str, filename: str, text: str) -> Path:
    """Append to a state file without following a symlink; return its path. Raises as
    :func:`write_state` does."""
    state, anchor = _state_location(cwd)
    path = state / filename
    state_io.append_text(path, text, anchor=anchor)
    return path


NOTICES_FILE = "notices.json"  # marker -> the session that last saw this notice
# What the in-repo location may hold of ours: what the migration moves, and what it deletes.
LEGACY_STATE_FILES = (
    "audit.jsonl",
    DIAGNOSTICS_FILE,
    NOTICES_FILE,
    "pr-watch-queue.json",
    "schedule-state.json",
)
# Of those, the ones that decide what the scheduler does: which PRs it acts on, and whether a job is
# due. A repo can commit a file at these names, so they are read from the state root only and the
# migration deletes them rather than importing them (ADR 0103).
DROPPED_LEGACY_FILES = ("pr-watch-queue.json", "schedule-state.json")
_MIGRATE_CLI = Path(__file__).resolve().parents[2] / "bin" / "state_migrate.py"


def once_per_session(
    cwd: Path | str, marker: str, session_id: str | None, *, if_unsaved: bool = True
) -> bool:
    """True the FIRST time ``marker`` comes up in ``session_id`` — the gate for a notice that a
    session should see once, not on every tool call (ADR 0081).

    Keyed by the last session id per marker, so the file stays one small object however long the
    plugin runs. Never raises. If the marker cannot be saved, the answer is ``if_unsaved``: by
    default True, so the notice is simply shown again, which is the harmless direction for one that
    comes up rarely. :func:`hook_crash` passes False when state is in the repo, because a state root
    a checkout has made unwritable must not become a line on every tool call."""
    if not session_id:
        return False
    seen, path, anchor = _notices(cwd)
    if seen.get(marker) == session_id:
        return False
    seen[marker] = session_id
    try:
        state_io.write_text(path, json.dumps(seen), anchor=anchor)
    except OSError:
        return if_unsaved
    return True


def once_per_session_item(
    cwd: Path | str, marker: str, session_id: str | None, item: str, *, limit: int = 32
) -> bool:
    """True the FIRST time ``item`` comes up under ``marker`` in ``session_id``: for a notice whose
    text can change within a session, which should be said again when it does (ADR 0118).

    ``marker`` holds one ``{"session": ..., "items": [...]}`` entry, reset when the session changes
    and holding at most ``limit`` items, so it stays small however many texts come and go. Never
    raises; an entry it cannot save shows the notice again, as :func:`once_per_session` does."""
    if not session_id:
        return False
    seen, path, anchor = _notices(cwd)
    entry = seen.get(marker)
    items: list[Any] = []
    if isinstance(entry, dict) and entry.get("session") == session_id:
        stored = entry.get("items")
        items = [i for i in stored if isinstance(i, str)] if isinstance(stored, list) else []
    if item in items:
        return False
    seen[marker] = {"session": session_id, "items": [*items, item][-limit:]}
    try:
        state_io.write_text(path, json.dumps(seen), anchor=anchor)
    except OSError:
        return True
    return True


def _notices(cwd: Path | str) -> tuple[dict[str, Any], Path, Path]:
    """The notices file's content (empty if absent or unreadable), its path, and its anchor."""
    state, anchor = _state_location(cwd)
    path = state / NOTICES_FILE
    seen: dict[str, Any] = {}
    try:
        if state_io.readable(path, anchor):
            loaded = json.loads(path.read_text(encoding="utf-8"))
            seen = loaded if isinstance(loaded, dict) else {}
    # ValueError: bad JSON, or bytes that are not UTF-8. RecursionError: JSON nested too deeply.
    except (ValueError, RecursionError, OSError):
        seen = {}
    return seen, path, anchor


HOOK_CRASH_MARKER = "hook-crash:"  # + component — the once-per-session key of the crash notice


def hook_notice(event: str, message: str) -> dict[str, Any]:
    """The JSON a hook prints to say ``message`` to SOMEONE: ``systemMessage`` reaches the
    operator, ``additionalContext`` reaches the model. ``event`` is the hook event the output is
    for (``PreToolUse`` / ``PostToolUse`` / ...).

    The channels that do not work, verified against the hooks contract: stderr from a hook that
    exits 0 goes to the debug log only, and bare stdout from a Pre/PostToolUse hook is shown in
    transcript mode only, never to the model. Three hooks' only output went there."""
    return {
        "systemMessage": message,
        "hookSpecificOutput": {"hookEventName": event, "additionalContext": message},
    }


def hook_crash_notice(
    component: str, message: str, log: Path | str, *, failed_closed: bool = False
) -> str:
    """The one line for a hook that crashed: which hook, what raised, whether it failed open or
    (``failed_closed``, a guardrail that refuses what it could not check) refused the call, and
    where the record is."""
    name = component[: -len("-hook")] if component.endswith("-hook") else component
    outcome = (
        "failing closed (the call it could not check was refused)" if failed_closed
        else "failing open (the hook exited 0 and did not do its job for this call)"
    )
    return f"agentic-forge {name} hook crashed: {message} — {outcome}; see {log}"


def hook_crash(
    cwd: Path | str,
    component: str,
    exc: BaseException,
    *,
    session_id: str | None = None,
    severity: str = "blocker",
    type_only: bool = False,
    failed_closed: bool = False,
) -> dict[str, Any]:
    """Record a hook's own crash and return the JSON the hook should print (``{}`` once it has
    already said so this session).

    Every hook fails OPEN on an internal error (ADR 0039) and "records the crash" — but the record
    was gated on ``diagnostics.enabled``, which is off by default, so on a default install a
    crashing guardrail left no record and no message: indistinguishable from a healthy one. The
    event is now written regardless of the toggle (``force``, like an outward action), and the
    first crash of a session per hook reaches the operator through ``systemMessage``. If that
    "first" cannot be saved, the message repeats: a hook must not fail silently, and an unwritable
    home is the operator's own to fix. The exception is state in the repo, where a checkout controls
    the path and could put a line on every tool call, so there it is not shown (ADR 0102). With
    ``type_only`` the notice names the exception's type and not its text, for a hook whose
    exceptions can repeat what a repo's files say; the record keeps both. ``failed_closed`` says in
    the notice that the call was refused instead of allowed. Never raises — the caller
    is an except-clause that must still exit 0."""
    try:
        message = guardrails.redact_secrets(f"{type(exc).__name__}: {exc}")[:_MAX_LEN]
        emit(
            cwd, kind="error", component=component, message=message, severity=severity,
            session_id=session_id, force=True,
        )
        repo_controls_path = settings.resolve(main_repo_root(cwd), repo_file=False).state_in_repo
        marker = HOOK_CRASH_MARKER + component
        if once_per_session(cwd, marker, session_id, if_unsaved=not repo_controls_path):
            log = state_root(cwd) / DIAGNOSTICS_FILE
            shown = type(exc).__name__ if type_only else message
            notice = hook_crash_notice(component, shown, log, failed_closed=failed_closed)
            return {"systemMessage": notice}
    except Exception:
        pass
    return {}


def existing_state_file(cwd: Path | str, filename: str, legacy_rel: str) -> Path:
    """The path a READER should use for a state file (ADR 0072).

    Writes always go to :func:`state_file`, but an upgrading user already has data at the old
    in-repo location — so a reader prefers the new path when it exists and otherwise falls back to
    the legacy one. Without this, moving the state root would silently blank every digest and job
    history on upgrade. **Readers only** — writing through it resurrects the legacy directory.

    A path that crosses a symlink is never returned: what is behind the link is another file, and
    readers put this one's lines in a digest or a bundle meant to be shared (ADR 0102). Nor is one
    that holds something other than a regular file. If that leaves nothing, the answer is
    ``os.devnull``, which is not a regular file and reads as empty, so every reader sees "no state
    yet"."""
    state, anchor = _state_location(cwd)
    new = state / filename
    if state_io.readable(new, anchor):
        return new
    root = main_repo_root(cwd)
    legacy = root / legacy_rel
    if state_io.readable(legacy, root):
        return legacy
    return current_state_file(cwd, filename)


def current_state_file(cwd: Path | str, filename: str) -> Path:
    """The path a READER should use for a state file a repo must not be able to supply: the state
    root and nowhere else (ADR 0103). As in :func:`existing_state_file`, what crosses a symlink or
    is not a regular file comes back as ``os.devnull``, which reads as "no state yet"."""
    state, anchor = _state_location(cwd)
    new = state / filename
    if state_io.readable(new, anchor):
        return new
    if state_io.symlink_below(new, anchor) or os.path.lexists(new):
        return Path(os.devnull)
    return new


def main_repo_root(cwd: Path | str) -> Path:
    """The MAIN working-tree root for ``cwd``: walk up to the nearest ``.git``. A ``.git``
    *file* is a linked worktree marker — its ``gitdir:`` pointer (``<main>/.git/worktrees/<n>``)
    is resolved back to the primary tree, so plugin logs written during worktree phases land in
    the main repo and survive the worktree's removal (field bundles showed the trail dying with
    the worktree). No ``git`` subprocess (hooks run per tool call); anything unresolvable falls
    back to the nearest checkout root, or ``cwd`` itself."""
    start = Path(cwd).resolve()
    for candidate in (start, *start.parents):
        marker = candidate / ".git"
        if marker.is_dir():
            return candidate
        if marker.is_file():
            try:
                text = marker.read_text(encoding="utf-8")
            except OSError:
                return candidate
            for line in text.splitlines():
                if line.startswith("gitdir:"):
                    gitdir = Path(line.partition(":")[2].strip())
                    if not gitdir.is_absolute():
                        gitdir = (candidate / gitdir).resolve()
                    parts = gitdir.parts
                    if ".git" in parts:
                        idx = parts.index(".git")
                        # <main>/.git/worktrees/<name> -> <main>; a submodule's
                        # .git/modules/<name> stays at its own checkout root. A stale pointer
                        # (main moved/deleted) must not resurrect a ghost dir — verify it.
                        if len(parts) > idx + 1 and parts[idx + 1] == "worktrees":
                            main = Path(*parts[:idx])
                            if (main / ".git").exists():
                                return main
                    return candidate
            return candidate
    return start


def signature(component: str, kind: str, message: str) -> str:
    """A stable fingerprint that groups recurrences of one problem: ``component:kind:`` + the
    message with volatile bits (paths, hex/ids, numbers) normalised out and collapsed."""
    norm = _VOLATILE.sub("#", message.lower())
    norm = re.sub(r"\s+", " ", norm).strip()[:120]
    return f"{component}:{kind}:{norm}"


def make_event(
    *,
    ts: str,
    kind: str,
    component: str,
    message: str,
    severity: str = "minor",
    context: dict[str, Any] | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Build a redacted diagnostic event (pure). ``ts`` is supplied by the caller (the impure
    emitter stamps it); an unknown ``kind`` falls back to ``anomaly``. Secrets are stripped from the
    message and every context value before they are stored."""
    if kind not in KINDS:
        kind = "anomaly"
    msg = guardrails.redact_secrets(str(message))[:_MAX_LEN]
    event: dict[str, Any] = {
        "ts": str(ts),
        "kind": kind,
        "severity": str(severity),
        "component": str(component),
        "signature": signature(str(component), kind, msg),
        "message": msg,
    }
    if context:
        event["context"] = {
            str(k): guardrails.redact_secrets(str(v))[:_MAX_LEN] for k, v in context.items()
        }
    if session_id:
        event["session_id"] = str(session_id)
    return event


def record_event(
    repo: Path | str,
    event: dict[str, Any],
    *,
    env: dict[str, str] | None = None,
    force: bool = False,
) -> Path | None:
    """Append ``event`` to the project diagnostics log **iff capture is enabled** (per
    :func:`settings.resolve`), or ``force=True``; return the (resolved, absolute) path written, or
    ``None`` (disabled, or any I/O error). ``repo`` is normalised through :func:`main_repo_root`,
    so an event emitted from inside a linked worktree lands in the main repo's log — and the
    **gating follows the log's home** (the main root's config decides, since that repo owns the
    file). ``force`` is for outward actions that must always be auditable (e.g. the PR watcher's
    GitHub writes — ADR 0044), independent of the diagnostics toggle. Never raises."""
    try:
        root = main_repo_root(repo)
    except Exception:
        root = Path(repo)
    if not force and not settings.resolve(root, env=env).diagnostics_enabled:
        return None
    try:
        return append_state(root, DIAGNOSTICS_FILE, json.dumps(event) + "\n")
    except Exception:
        return None


def emit(
    repo: Path | str,
    *,
    kind: str,
    component: str,
    message: str,
    severity: str = "minor",
    context: dict[str, Any] | None = None,
    session_id: str | None = None,
    now: str | None = None,
    env: dict[str, str] | None = None,
    force: bool = False,
) -> bool:
    """The emitter entry point for the impure boundaries (hooks / CLIs): stamp + build + record a
    diagnostic in one non-blocking call. Returns True iff written (``record_event`` is the enable
    gate; ``force`` records regardless of the toggle — for must-audit outward actions). Stamps
    ``ts`` itself (UTC ISO) unless ``now`` is given. Swallows everything — a diagnostics failure
    must never block its caller."""
    try:
        ts = now or datetime.now(timezone.utc).isoformat()
        event = make_event(
            ts=ts,
            kind=kind,
            component=component,
            message=message,
            severity=severity,
            context=context,
            session_id=session_id,
        )
        return record_event(repo, event, env=env, force=force) is not None
    except Exception:
        return False


@dataclass(frozen=True)
class Problem:
    """One recurring problem (a signature group): worst severity seen, occurrence count, the time
    window, and a sample message."""

    signature: str
    kind: str
    severity: str
    component: str
    count: int
    first_ts: str
    last_ts: str
    sample: str


@dataclass(frozen=True)
class Digest:
    """A summary of the diagnostics log: totals, per-kind / per-component counts, the ranked
    recurring problems, and the number of distinct sessions."""

    total: int
    by_kind: dict[str, int]
    by_component: dict[str, int]
    problems: list[Problem]
    sessions: int


def parse_lines(lines: list[str]) -> list[dict[str, Any]]:
    """Parse JSONL diagnostic records, skipping blank/malformed lines (a partial write must not
    break the digest)."""
    out: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _worst_severity(records: list[dict[str, Any]]) -> str:
    """The most severe severity in a signature group (blocker < major < minor < nit)."""
    return min(
        (str(r.get("severity", "nit")) for r in records),
        key=lambda s: _SEVERITY_ORDER.get(s, 9),
        default="nit",
    )


def digest(lines: list[str]) -> Digest:
    """Summarise diagnostics JSONL ``lines`` into a :class:`Digest` (pure). Events are grouped by
    ``signature`` into ranked recurring problems (most frequent, then most severe, first)."""
    records = parse_lines(lines)
    by_kind = Counter(str(r.get("kind", "unknown")) for r in records)
    by_component = Counter(str(r.get("component", "unknown")) for r in records)
    sessions = {str(r["session_id"]) for r in records if r.get("session_id")}

    groups: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        groups.setdefault(str(r.get("signature", "?")), []).append(r)

    problems: list[Problem] = []
    for sig, recs in groups.items():
        tss = sorted(str(x.get("ts", "")) for x in recs)
        problems.append(
            Problem(
                signature=sig,
                kind=str(recs[0].get("kind", "unknown")),
                severity=_worst_severity(recs),
                component=str(recs[0].get("component", "unknown")),
                count=len(recs),
                first_ts=tss[0] if tss else "",
                last_ts=tss[-1] if tss else "",
                sample=str(recs[0].get("message", "")),
            )
        )
    problems.sort(key=lambda p: (-p.count, _SEVERITY_ORDER.get(p.severity, 9), p.signature))

    return Digest(
        total=len(records),
        by_kind=dict(sorted(by_kind.items(), key=lambda kv: (-kv[1], kv[0]))),
        by_component=dict(sorted(by_component.items(), key=lambda kv: (-kv[1], kv[0]))),
        problems=problems,
        sessions=len(sessions),
    )


def render(d: Digest) -> str:
    """A compact 'top problems' report of a :class:`Digest` (for the CLI / a scheduled job)."""
    if d.total == 0:
        return "Diagnostics: no events recorded."
    out = [
        f"Diagnostics: {d.total} event(s) across {d.sessions} session(s).",
        "By kind: " + ", ".join(f"{k}={v}" for k, v in d.by_kind.items()),
        "Top problems:",
    ]
    out += [
        f"  [{p.severity}] {p.component} ({p.kind}) x{p.count} — {p.sample[:80]}"
        for p in d.problems[:10]
    ]
    return "\n".join(out)


def load(repo: Path | str, *, max_lines: int | None = None) -> list[str]:
    """Read the diagnostics log lines (``[]`` if absent), optionally only the last ``max_lines`` —
    a bounded window so a long-lived log doesn't load wholesale. ``repo`` is normalised like the
    writer (:func:`main_repo_root`), so readers and writers agree on the log's home even from
    inside a worktree. Thin I/O seam; the digest is tested."""
    path = existing_state_file(repo, DIAGNOSTICS_FILE, DIAGNOSTICS_PATH)
    if not path.is_file():
        return []
    # errors="replace": the parser then skips a line that cannot be decoded, like a torn one.
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines[-max_lines:] if max_lines is not None else lines


def review_anomaly(
    header: dict[str, Any], *, cap: int = DEFAULT_REVIEW_CAP, ts: str
) -> dict[str, Any] | None:
    """If a ``review`` handoff header shows a bounded loop that exhausted its budget without
    converging — verdict still ``changes`` at ``iteration >= cap`` — return a diagnostics anomaly
    event; otherwise ``None`` (pure; ADR 0040). A ``changes`` verdict *below* the cap is a loop
    still in progress, not a non-convergence."""
    if str(header.get("verdict", "")).strip().lower() != "changes":
        return None
    try:
        iteration = int(header.get("iteration", 0))
    except (TypeError, ValueError):
        return None
    if iteration < cap:
        return None
    target = str(header.get("target", "?"))
    return make_event(
        ts=ts,
        kind="anomaly",
        component="review-loop",
        severity="major",
        message=f"review loop did not converge after {iteration} iteration(s) on {target}",
        context={"target": target, "iteration": str(iteration)},
    )


def review_paths(repo: Path | str) -> list[Path]:
    """Every review artifact the loops may have written: :data:`REVIEW_GLOB`, and the
    ``review*.md`` files beside a feature document wherever the repository keeps its feature
    folders (:func:`artifact_home.review_files`, a bounded walk that never follows a symlink)."""
    root = Path(repo)
    found = set(root.glob(REVIEW_GLOB))
    walked = artifact_home.scan(str(root))
    found.update(root.joinpath(*rel.split("/")) for rel in artifact_home.review_files(walked))
    return sorted(found)


def scan_reviews(
    repo: Path | str, *, cap: int = DEFAULT_REVIEW_CAP, now: str | None = None
) -> list[dict[str, Any]]:
    """Walk the repo's ``review.md`` handoff artifacts (:func:`review_paths`) and return a
    diagnostics anomaly for each bounded review loop that exhausted its budget without converging
    (ADR 0040). Thin I/O over the pure :func:`review_anomaly`; malformed / non-``review`` files are
    skipped, so it never raises. The caller records the returned events (gated by
    :func:`enabled`)."""
    ts = now or datetime.now(timezone.utc).isoformat()
    events: list[dict[str, Any]] = []
    for path in review_paths(repo):
        try:
            artifact = handoff.load_artifact(path, expected_type="review")
        except Exception:
            continue  # malformed / not a review artifact — can't assess, skip
        event = review_anomaly(artifact.header, cap=cap, ts=ts)
        if event is not None:
            events.append(event)
    return events
