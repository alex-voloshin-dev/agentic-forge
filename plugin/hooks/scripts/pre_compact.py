#!/usr/bin/env python3
"""PreCompact hook: tell a role session's compaction summary what not to copy (ADR 0118).

Per Claude Code's hook documentation (not yet confirmed in a live session), a PreCompact hook's
stdout on exit 0 becomes instructions for the compaction summary, for manual and automatic
compaction alike, and hook output is capped at 10,000 characters; this prints at most 9,500. For a
session started with ``AGENTIC_FORGE_ROLE`` this prints
:data:`agentic_forge.roles.COMPACT_INSTRUCTION`: the card, the ledger and the ``also_read`` files
are re-read from disk after the compaction, so the summary keeps the open work and this sitting's
commitments instead, and each user instruction or approval with its scope, never widened, and only
approvals the user gave in this conversation (``consent_scope: sitting`` adds that approvals end
with the sitting). A repository card's ``compact_keep`` is a pointer; only the user's own card's is
inlined, fenced and labelled as not from the user. With no role set, or in a session started as an
agent (its payload carries ``agent_type``), it prints nothing.

It **never blocks a compaction**: any error exits 0 with nothing on stdout, and is recorded like
every hook crash (ADR 0039). Python 3.9, stdlib only.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# <plugin>/hooks/scripts/pre_compact.py -> <plugin>/lib
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))

from agentic_forge import diagnostics, roles  # noqa: E402

# Claude Code caps hook output at 10,000 characters; this stays at 9,500 UTF-16 units, print's
# newline included (ADR 0118, reviews 1-2). roles.compact_instructions leaves a block out whole.
_LIMIT = 9500


def instructions(payload: dict[str, object]) -> str:
    """What to print for ``payload``: "" for no role, or for a session started as an agent."""
    agent_type = payload.get("agent_type")
    if isinstance(agent_type, str) and agent_type.strip():
        return ""
    text = roles.compact_instructions(str(payload.get("cwd") or "."), budget=_LIMIT - 1)
    return roles.clip_units(text, _LIMIT - 1)  # a last resort: the parts above already fit


def main() -> int:
    cwd = "."
    session_id: str | None = None
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
        cwd = str(payload.get("cwd") or ".")
        sid = payload.get("session_id")
        session_id = sid if isinstance(sid, str) else None
        text = instructions(payload)
        if text:
            print(text)
    except Exception as exc:
        # Fail open: a compaction must happen with or without our instruction. The crash JSON goes
        # to stderr, not stdout, where it would be read as an instruction for the summary.
        crash = diagnostics.hook_crash(
            cwd, "pre-compact", exc, session_id=session_id, severity="minor", type_only=True
        )
        if crash:
            print(json.dumps(crash), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
