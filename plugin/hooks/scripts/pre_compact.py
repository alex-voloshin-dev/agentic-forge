#!/usr/bin/env python3
"""PreCompact hook: tell a role session's compaction summary what not to copy (ADR 0118).

Claude Code reads a PreCompact hook's stdout, on exit 0, as instructions for the compaction summary
(manual and automatic compaction alike; at most 10,000 characters). For a session started with
``AGENTIC_FORGE_ROLE`` this prints :data:`agentic_forge.roles.COMPACT_INSTRUCTION`: the card, the
ledger and the ``also_read`` files are re-read from disk after the compaction, so the summary keeps
the open work and this sitting's commitments instead, and each user instruction or approval with its
scope, never widened (``consent_scope: sitting`` adds that approvals end with the sitting). A card's
``compact_keep`` file follows, cut at 4,000 characters. With no role set, or in a session started as
an agent (its payload carries ``agent_type``), it prints nothing.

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

_LIMIT = 10000  # what Claude Code takes from a PreCompact hook


def instructions(payload: dict[str, object]) -> str:
    """What to print for ``payload``: "" for no role, or for a session started as an agent."""
    agent_type = payload.get("agent_type")
    if isinstance(agent_type, str) and agent_type.strip():
        return ""
    text = roles.compact_instructions(str(payload.get("cwd") or "."))
    return text[:_LIMIT]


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
