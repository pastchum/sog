"""First-prompt brief: on the first prompt of a session in a workspace folder (Conductor by default),
spot what the prompt leaves unstated (delivery, base branch, files) and hand the agent git facts plus a
safe default to announce. Called from hookio.do_prompt.

Config (defaults.env < config.env < env):
  SOG_BRIEF=1                       0 turns it off
  SOG_BRIEF_PATHS=~/conductor/workspaces   colon-separated folder prefixes it applies under ("*" = any git repo)
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from common import STATE_DIR, config, default_branch, ensure_dir, git

DELIVERY = re.compile(r"push|\bpr\b|pull request|commit|merge|draft|ship", re.I)
BASE = re.compile(r"origin/|\bbase\b|\b(off|against|onto|from) (of )?(main|master|staging|develop|dev)\b|\bbranch\b", re.I)
FILES = re.compile(r"[\w-]+\.[a-z]{1,5}\b|/[\w.-]+/|#\d+|figma\.com|\badr-?\d+", re.I)


def _applies(cwd: str, cfg: dict) -> bool:
    if cfg.get("SOG_BRIEF", "1") == "0" or os.environ.get("SOG_CHILD"):
        return False
    paths = cfg.get("SOG_BRIEF_PATHS", "~/conductor/workspaces")
    if paths.strip() == "*":
        return True
    real = os.path.realpath(cwd)
    return any(real.startswith(os.path.realpath(os.path.expanduser(p)) + os.sep)
               for p in paths.split(":") if p.strip())


def _first_time(session: str) -> bool:
    d = ensure_dir(STATE_DIR / "brief")
    mark = d / re.sub(r"[^\w-]", "_", session or "nosession")
    if mark.exists():
        return False
    mark.touch()
    cutoff = time.time() - 7 * 86400
    for old in d.iterdir():
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass
    return True


def check(payload: dict, prompt: str, cwd: str) -> tuple[str, str]:
    """Return (agent_context, user_message); empty strings when nothing to say."""
    cfg = config()
    p = prompt.strip()
    if not _applies(cwd, cfg) or p.startswith("/") or len(p) < 25:
        return "", ""
    if not git("rev-parse", "--git-dir", cwd=cwd):
        return "", ""
    if not _first_time(payload.get("session_id") or payload.get("conversation_id") or ""):
        return "", ""
    missing = [n for n, rx in (("delivery", DELIVERY), ("base", BASE), ("files", FILES)) if not rx.search(p)]
    if not missing:
        return "", ""

    br = git("branch", "--show-current", cwd=cwd) or "HEAD"
    up = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", cwd=cwd) or "none"
    base = default_branch(cwd)
    counts = git("rev-list", "--left-right", "--count", f"{base}...HEAD", cwd=cwd).split()
    ab = f"{counts[0]} behind/{counts[1]} ahead" if len(counts) == 2 else "unknown"
    dirty = len([l for l in git("status", "--short", cwd=cwd).splitlines() if l.strip()])

    lines = [f"[sog brief] First prompt in {Path(cwd).name} leaves unstated: {' '.join(missing)}.",
             f"Facts: branch={br} upstream={up} base={base} ({ab} vs base) uncommitted={dirty}.",
             "Defaults to apply (state each in one line in your first reply, so the user can correct):"]
    if "delivery" in missing:
        lines.append(f"- delivery: work on {br}, commit when done; do NOT push or open a PR unless the user says so.")
    if "base" in missing:
        lines.append(f"- base: {base}. If {br} is behind it, say so before editing; don't rebase or merge without asking.")
    if "files" in missing:
        lines.append("- files: none named. Find the owners with one `sog explore` call, not serial greps; "
                     "if two plausible owners, ask before editing.")
    user = (f"[sog brief] not in prompt: {' '.join(missing)} — defaulting to commit-only, base {base}. "
            "Say it up front to skip this.")
    return "\n".join(lines), user
