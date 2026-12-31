"""Allow Claude Code's built-in subagents only while an allowlisted skill runs.

SOG_SUBAGENT_SKILLS lists the skills. Starting one leaves a grant file named after the
session id, the user's next prompt removes it, and the Agent/Task hook allows a spawn only
if the grant is there. Not keyed on prompt_id: a finished background subagent reports back
as a new prompt, which would cut off a skill that has more subagents to start.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from common import STATE_DIR, config, ensure_dir

GRANTS = STATE_DIR / "subagent-grants"
GRANT_KEEP_SECONDS = 7 * 86400


def allowed_skills() -> list[str]:
    return re.split(r"[\s,]+", config().get("SOG_SUBAGENT_SKILLS", "").strip(" ,"))


def _grant_file(payload: dict) -> Path | None:
    sid = payload.get("session_id")
    return GRANTS / sid if isinstance(sid, str) and re.fullmatch(r"[\w-]+", sid) else None


# How a background subagent reaches the prompt hook: its finish notice, or its report.
SUBAGENT_REPORT = re.compile(r'<task-notification>|(Another Claude session sent a message:\s*)?'
                             r'<agent-message from="[^"]*">\s*\[Subagent hand-back\]')


def end_on_new_prompt(payload: dict) -> None:
    grant = _grant_file(payload)
    if grant and not SUBAGENT_REPORT.match(str(payload.get("prompt", ""))):
        grant.unlink(missing_ok=True)


def record(payload: dict) -> None:
    """A skill is starting: typed by the user (command_name) or called by Claude (tool_input.skill)."""
    skill = payload.get("command_name") or (payload.get("tool_input") or {}).get("skill")
    grant = _grant_file(payload)
    if not skill or not grant or skill.lstrip("/") not in allowed_skills():
        return
    ensure_dir(GRANTS)
    grant.write_text(skill)
    for old in GRANTS.iterdir():
        if time.time() - old.stat().st_mtime > GRANT_KEEP_SECONDS:
            old.unlink(missing_ok=True)


def deny_reason(payload: dict) -> str:
    """'' if this session may spawn subagents, else why not."""
    grant = _grant_file(payload)
    if grant and grant.is_file():
        return ""
    names = ", ".join(s for s in allowed_skills() if s) or "none"
    return (f"sog: built-in subagents are only allowed while one of these skills runs: {names}. "
            "Use `sog explore` or `sog fanout` instead. Do not start a listed skill just to unlock subagents.")
