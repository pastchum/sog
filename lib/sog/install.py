"""Install / uninstall sog into each coding agent on this machine. Idempotent.

What it touches (only for hosts you select):
  ~/.local/bin/sog                          symlink to the CLI
  skills    -> ~/.claude/skills, ~/.codex/skills + ~/.agents/skills, ~/.config/opencode/skills, ~/.cursor/skills
  rules     -> ~/.claude/CLAUDE.md (@import), ~/.codex/AGENTS.md, ~/.config/opencode/AGENTS.md (managed block)
               AGENTS.md plus learned/rules.md (personal, gitignored) when it exists
  hooks     -> ~/.claude/settings.json, ~/.codex/hooks.json, ~/.cursor/hooks.json,
               ~/.config/opencode/plugins/sog.js
Every JSON file is backed up once per run (<file>.sog-bak-<timestamp>) before it is changed.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import LEARNED_FILE, LEARNED_HEADING, SOG_HOME, USER_CONFIG, read_learned, which  # noqa: E402

HOME = Path.home()
HOOK = SOG_HOME / "bin" / "sog-hook"
STAMP = time.strftime("%Y%m%d-%H%M%S")
BEGIN, END = "<!-- sog:begin (managed by `sog install`; edit $SOG_HOME/AGENTS.md instead) -->", "<!-- sog:end -->"
MARK = "sog-hook"          # how we recognise our own hook entries
ALL_HOSTS = ["claude", "codex", "opencode", "cursor"]

SKILL_DIRS = {
    "claude": [HOME / ".claude" / "skills"],
    "codex": [HOME / ".codex" / "skills", HOME / ".agents" / "skills"],
    "opencode": [HOME / ".config" / "opencode" / "skills"],
    "cursor": [HOME / ".cursor" / "skills"],
}
DETECT = {
    "claude": (HOME / ".claude", "claude"),
    "codex": (HOME / ".codex", "codex"),
    "opencode": (HOME / ".config" / "opencode", "opencode"),
    "cursor": (HOME / ".cursor", "cursor-agent"),
}

DRY = False
LOG: list[str] = []


def say(msg: str):
    LOG.append(msg)
    print(("[dry-run] " if DRY else "") + msg)


def hook_cmd(event: str, host: str) -> str:
    return f"{shlex.quote(str(HOOK))} {event} --host {host}"


def sog_cmd(args: str) -> str:
    """A hook that runs the sog CLI directly. The trailing marker lets reinstall/uninstall find it."""
    return f"{shlex.quote(str(SOG_HOME / 'bin' / 'sog'))} {args}  # {MARK}"


def backup(p: Path):
    if p.exists() and not DRY:
        b = p.with_name(p.name + f".sog-bak-{STAMP}")
        if not b.exists():
            shutil.copy2(p, b)


def read_json(p: Path) -> dict:
    if not p.exists() or not p.read_text().strip():
        return {}
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError as e:
        raise SystemExit(f"sog install: {p} is not valid JSON ({e}). Fix it and re-run; nothing was changed in it.")


def write_json(p: Path, data: dict):
    if DRY:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    backup(p)
    p.write_text(json.dumps(data, indent=2) + "\n")


def symlink(src: Path, dst: Path):
    if dst.is_symlink() and Path(os.readlink(dst)) == src:
        return
    if dst.exists() and not dst.is_symlink():
        say(f"  skip {dst} (exists and is not a sog symlink)")
        return
    if not DRY:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_symlink():
            dst.unlink()
        dst.symlink_to(src)
    say(f"  link {dst} -> {src}")


def unlink_if_ours(dst: Path):
    if dst.is_symlink() and str(SOG_HOME) in os.readlink(dst):
        if not DRY:
            dst.unlink()
        say(f"  removed {dst}")


def skills() -> list[Path]:
    return sorted(p for p in (SOG_HOME / "skills").iterdir() if (p / "SKILL.md").is_file())


# ---------------------------------------------------------------- managed text blocks

def set_block(p: Path, body: str | None):
    text = p.read_text() if p.exists() else ""
    if BEGIN in text:
        pre, rest = text.split(BEGIN, 1)
        post = rest.split(END, 1)[1] if END in rest else ""
        text = pre.rstrip("\n") + ("\n\n" if pre.strip() else "") + (f"{BEGIN}\n{body}\n{END}" if body else "") + post
    elif body:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + f"{BEGIN}\n{body}\n{END}\n"
    else:
        return
    if not DRY:
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            backup(p)
        p.write_text(text.strip("\n") + "\n" if text.strip() else "")
    say(f"  {'updated' if body else 'cleaned'} {p}")


def agents_md_text() -> str:
    """Shared AGENTS.md plus this machine's gitignored learned rules."""
    text = (SOG_HOME / "AGENTS.md").read_text().strip()
    learned = read_learned()
    return f"{text}\n\n{LEARNED_HEADING}\n{learned}" if learned else text


def claude_imports() -> str:
    lines = [f"@{SOG_HOME / 'AGENTS.md'}"]
    if LEARNED_FILE.exists():
        lines.append(f"@{LEARNED_FILE}")
    return "\n\n".join(lines)


# ---------------------------------------------------------------- hook config per host

def _strip_ours(groups: list) -> list:
    out = []
    for g in groups or []:
        hooks = [h for h in g.get("hooks", []) if MARK not in str(h.get("command", ""))]
        if hooks:
            out.append({**g, "hooks": hooks})
        elif not g.get("hooks"):
            out.append(g)
    return out


def claude_hooks(install: bool, block_subagents: bool):
    p = HOME / ".claude" / "settings.json"
    s = read_json(p)
    hooks = s.setdefault("hooks", {})
    for ev in ("PreToolUse", "UserPromptSubmit", "UserPromptExpansion", "SessionEnd", "SessionStart"):
        hooks[ev] = _strip_ours(hooks.get(ev, []))
    perms = s.setdefault("permissions", {})
    deny = [d for d in perms.get("deny", []) if d not in ("Task", "Agent")]
    if install:
        hooks["PreToolUse"].append({"matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit",
                                    "hooks": [{"type": "command", "command": hook_cmd("guard", "claude"), "timeout": 15}]})
        hooks["UserPromptSubmit"].append({"hooks": [{"type": "command", "command": hook_cmd("prompt", "claude"), "timeout": 15}]})
        # session reviews: review in the background when a session ends, announce the to-do list on start
        hooks["SessionEnd"].append({"hooks": [{"type": "command", "command": sog_cmd("review --hook claude"), "timeout": 20}]})
        hooks["SessionStart"].append({"matcher": "startup", "hooks": [{"type": "command", "command": sog_cmd("todo --hook claude"), "timeout": 10}]})
        if block_subagents:
            # a hook, not a deny rule: a deny rule can't make an exception for SOG_SUBAGENT_SKILLS
            skill = {"type": "command", "command": hook_cmd("skill", "claude"), "timeout": 15}
            hooks["UserPromptExpansion"].append({"hooks": [skill]})
            hooks["PreToolUse"].append({"matcher": "Skill", "hooks": [skill]})
            hooks["PreToolUse"].append({"matcher": "Agent|Task", "hooks": [
                {"type": "command", "command": hook_cmd("subagent", "claude"), "timeout": 15}]})
    perms["deny"] = deny
    if not perms["deny"]:
        perms.pop("deny")
    if not perms:
        s.pop("permissions")
    for ev in list(hooks):
        if not hooks[ev]:
            hooks.pop(ev)
    if not hooks:
        s.pop("hooks")
    write_json(p, s)
    say(f"  {'wired' if install else 'unwired'} hooks in {p}" + (" (+ built-in subagents limited to SOG_SUBAGENT_SKILLS)" if install and block_subagents else ""))


def codex_hooks(install: bool):
    p = HOME / ".codex" / "hooks.json"
    s = read_json(p)
    hooks = s.setdefault("hooks", {})
    for ev in ("PreToolUse", "UserPromptSubmit"):
        hooks[ev] = _strip_ours(hooks.get(ev, []))
    if install:
        hooks["PreToolUse"].append({"matcher": ".*", "hooks": [{"type": "command", "command": hook_cmd("guard", "codex"),
                                                                 "timeout": 15, "statusMessage": "sog guard"}]})
        hooks["UserPromptSubmit"].append({"hooks": [{"type": "command", "command": hook_cmd("prompt", "codex"), "timeout": 15}]})
    for ev in list(hooks):
        if not hooks[ev]:
            hooks.pop(ev)
    if not hooks and not install:
        s.pop("hooks", None)
    write_json(p, s)
    say(f"  {'wired' if install else 'unwired'} hooks in {p}" + ("  ← open Codex and run /hooks once to trust them" if install else ""))


def cursor_hooks(install: bool):
    p = HOME / ".cursor" / "hooks.json"
    s = read_json(p)
    s.setdefault("version", 1)
    hooks = s.setdefault("hooks", {})
    for ev in ("beforeShellExecution", "beforeSubmitPrompt"):
        hooks[ev] = [h for h in hooks.get(ev, []) if MARK not in str(h.get("command", ""))]
    if install:
        hooks["beforeShellExecution"].append({"command": hook_cmd("guard", "cursor"), "timeout": 15})
        hooks["beforeSubmitPrompt"].append({"command": hook_cmd("prompt", "cursor"), "timeout": 15})
    for ev in list(hooks):
        if not hooks[ev]:
            hooks.pop(ev)
    write_json(p, s)
    say(f"  {'wired' if install else 'unwired'} hooks in {p}")


def opencode_plugin(install: bool):
    p = HOME / ".config" / "opencode" / "plugins" / "sog.js"
    if install:
        src = (SOG_HOME / "hooks" / "opencode-sog.js").read_text().replace("__SOG_HOOK__", str(HOOK).replace("\\", "\\\\"))
        if not DRY:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(src)
        say(f"  wrote {p}")
    elif p.exists():
        if not DRY:
            p.unlink()
        say(f"  removed {p}")


def vendor_mermaid():
    """Best effort: keep a local mermaid.min.js so xray diagrams render offline."""
    dst = SOG_HOME / "vendor" / "mermaid.min.js"
    if dst.is_file() or DRY or not which("npm"):
        return
    import subprocess, tarfile, tempfile
    with tempfile.TemporaryDirectory() as td:
        p = subprocess.run(["npm", "pack", "mermaid@11", "--silent"], cwd=td, text=True, capture_output=True, timeout=120)
        tgz = next(Path(td).glob("mermaid-*.tgz"), None)
        if p.returncode != 0 or not tgz:
            say("  (couldn't vendor mermaid for offline diagrams; xray will use the CDN)")
            return
        with tarfile.open(tgz) as tf:
            member = tf.getmember("package/dist/mermaid.min.js")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(tf.extractfile(member).read())
    say(f"  vendored {dst} (offline xray diagrams)")


# ---------------------------------------------------------------- main

def detect_hosts() -> list[str]:
    return [h for h, (d, b) in DETECT.items() if d.exists() or which(b) or (h == "cursor" and which("agent"))]


def main(argv=None) -> int:
    global DRY
    ap = argparse.ArgumentParser(prog="sog install", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hosts", help=f"comma list of {','.join(ALL_HOSTS)} (default: the ones found on this machine)")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-subagents", action="store_true", help="don't limit Claude Code's built-in Task/Agent tool to SOG_SUBAGENT_SKILLS")
    ap.add_argument("--no-hooks", action="store_true")
    ap.add_argument("--bin-dir", default=str(HOME / ".local" / "bin"))
    a = ap.parse_args(argv)
    DRY = a.dry_run
    hosts = [h.strip() for h in a.hosts.split(",")] if a.hosts else detect_hosts()
    bad = [h for h in hosts if h not in ALL_HOSTS]
    if bad:
        raise SystemExit(f"unknown host(s): {bad}. Choose from {ALL_HOSTS}")
    if not hosts:
        print("sog install: no agents detected (looked for ~/.claude, ~/.codex, ~/.config/opencode, ~/.cursor).\n"
              f"Pass --hosts {','.join(ALL_HOSTS)} to install anyway.")
        return 1
    install = not a.uninstall
    verb = "Installing" if install else "Uninstalling"
    print(f"{verb} sog from {SOG_HOME} for: {', '.join(hosts)}")

    # CLI on PATH
    bin_link = Path(a.bin_dir) / "sog"
    if install:
        symlink(SOG_HOME / "bin" / "sog", bin_link)
        for f in (SOG_HOME / "bin").iterdir():
            if not DRY:
                f.chmod(f.stat().st_mode | 0o111)
    else:
        unlink_if_ours(bin_link)

    # skills
    for h in hosts:
        for d in SKILL_DIRS[h]:
            for sk in skills():
                (symlink(sk, d / sk.name) if install else unlink_if_ours(d / sk.name))

    # global instructions
    rules = agents_md_text() if install else None
    for h in hosts:
        if h == "claude":
            set_block(HOME / ".claude" / "CLAUDE.md", claude_imports() if install else None)
        elif h == "codex":
            set_block(HOME / ".codex" / "AGENTS.md", rules)
        elif h == "opencode":
            set_block(HOME / ".config" / "opencode" / "AGENTS.md", rules)
        elif h == "cursor" and install:
            say("  cursor: no global rules file — paste $SOG_HOME/AGENTS.md into Cursor Settings → Rules → User Rules once")

    # hooks
    if not a.no_hooks or not install:
        for h in hosts:
            {"claude": lambda: claude_hooks(install, not a.allow_subagents),
             "codex": lambda: codex_hooks(install),
             "cursor": lambda: cursor_hooks(install),
             "opencode": lambda: opencode_plugin(install)}[h]()

    if install:
        vendor_mermaid()

    # per-machine config
    if install and not USER_CONFIG.exists() and not DRY:
        USER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        USER_CONFIG.write_text("# per-machine overrides for sog (not synced). See $SOG_HOME/config/defaults.env\n"
                               "# SOG_SMART=claude:opus\n# SOG_FAST=codex:gpt-5-mini\n# SOG_EXPLORE=claude:haiku\n")
        say(f"  created {USER_CONFIG}")

    if install:
        path_dirs = os.environ.get("PATH", "").split(os.pathsep)
        if str(Path(a.bin_dir)) not in path_dirs:
            print(f"\nAdd to your shell rc:  export PATH=\"{a.bin_dir}:$PATH\"")
        print("\nDone. Restart your agents so they pick up skills and hooks. Check with: sog status")
    else:
        print("\nUninstalled. Backups of edited files are next to them as *.sog-bak-*. The repo itself is untouched.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
