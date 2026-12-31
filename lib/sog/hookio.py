"""Hook entrypoint for every host. Called as:

    sog-hook guard  --host claude|codex|cursor|opencode   (before a tool runs)
    sog-hook prompt --host claude|codex|cursor|opencode   (when the user submits a prompt)
    sog-hook skill    --host claude                       (when a skill starts)
    sog-hook subagent --host claude                       (before a built-in subagent starts)

Reads the host's JSON payload on stdin and answers in that host's format.
Fails open (lets the action through) if sog itself crashes, and logs why.
Exception: `subagent` fails closed, because it replaces a permission deny rule.
"""
from __future__ import annotations

import json
import os
import re
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common import STATE_DIR, ensure_dir  # noqa: E402

PATH_KEYS = ("file_path", "path", "filePath", "notebook_path", "target_file", "filename")
PATCH_RX = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$", re.M)


def _command_from(payload: dict) -> str | None:
    if isinstance(payload.get("command"), (str, list)):          # cursor beforeShellExecution
        cmd = payload["command"]
    else:
        ti = payload.get("tool_input") or payload.get("args") or {}
        cmd = ti.get("command") or ti.get("cmd") if isinstance(ti, dict) else None
    if isinstance(cmd, list):
        # codex sometimes sends ["bash","-lc","..."]
        if len(cmd) >= 3 and cmd[1] in ("-c", "-lc"):
            return cmd[2]
        return " ".join(cmd)
    return cmd


def _paths_from(payload: dict) -> list[str]:
    ti = payload.get("tool_input") or payload.get("args") or {}
    paths = []
    if isinstance(ti, dict):
        for k in PATH_KEYS:
            if isinstance(ti.get(k), str):
                paths.append(ti[k])
        for v in ti.values():
            if isinstance(v, str) and "*** " in v:
                for a, b in PATCH_RX.findall(v):
                    paths.append((a or b).strip())
        for e in ti.get("edits", []) if isinstance(ti.get("edits"), list) else []:
            if isinstance(e, dict) and isinstance(e.get("file_path"), str):
                paths.append(e["file_path"])
    return paths


def _cwd(payload: dict) -> str:
    roots = payload.get("workspace_roots") or []
    return payload.get("cwd") or (roots[0] if roots else "") or os.getcwd()


def do_guard(host: str, payload: dict) -> int:
    import guard
    command = _command_from(payload)
    paths = _paths_from(payload)
    if not command and not paths:
        return 0
    allowed, msg = guard.decide(command, paths, _cwd(payload), host)
    if allowed:
        return 0
    if host in ("claude", "codex"):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": msg}}))
        return 0
    if host == "cursor":
        print(json.dumps({"permission": "deny", "agent_message": msg, "user_message": msg}))
        return 2
    print(msg, file=sys.stderr)           # opencode plugin throws with stderr text
    return 2


def do_subagent(payload: dict) -> int:
    import subagents
    msg = subagents.deny_reason(payload)
    if msg:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": msg}}))
    return 0


def do_prompt(host: str, payload: dict) -> int:
    import complain
    if host == "claude":
        import subagents
        subagents.end_on_new_prompt(payload)
    prompt = payload.get("prompt") or payload.get("text") or ""
    context = ""
    user_msg = ""
    if prompt and not os.environ.get("SOG_CHILD"):
        context = complain.maybe_log_from_hook(host, payload, prompt) or ""
        try:
            import brief
            bctx, user_msg = brief.check(payload, prompt, _cwd(payload))
            context = "\n\n".join(x for x in (context, bctx) if x)
        except Exception:
            ensure_dir(STATE_DIR)
            with (STATE_DIR / "hook-errors.log").open("a") as f:
                f.write(f"--- brief {host}\n{traceback.format_exc()}\n")
    if host in ("claude", "codex"):
        if context:
            out = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}
            if user_msg:
                out["systemMessage"] = user_msg
            print(json.dumps(out))
        return 0
    if host == "cursor":
        print(json.dumps({"continue": True}))
        return 0
    if context:
        print(context)
    return 0


def main(argv: list[str]) -> int:
    event = argv[0] if argv else ""
    host = "claude"
    if "--host" in argv:
        host = argv[argv.index("--host") + 1]
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    try:
        if event == "guard":
            return do_guard(host, payload)
        if event == "prompt":
            return do_prompt(host, payload)
        if event == "skill":
            import subagents
            subagents.record(payload)
            return 0
        if event == "subagent":
            return do_subagent(payload)
        print(f"sog-hook: unknown event {event!r}", file=sys.stderr)
        return 0
    except Exception:
        try:
            ensure_dir(STATE_DIR)
            with (STATE_DIR / "hook-errors.log").open("a") as f:
                f.write(f"--- {event} {host}\n{traceback.format_exc()}\n")
        except Exception:
            pass
        if event == "subagent":
            print("sog: the subagent check crashed, so subagents are blocked. See hook-errors.log.", file=sys.stderr)
            return 2
        if host == "cursor" and event == "prompt":
            print(json.dumps({"continue": True}))
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
