"""Reusable script registry so agents stop rewriting the same throwaway scripts.

Lookup order: <repo>/.sog/scripts/  then  $SOG_HOME/scripts/
Each script declares itself with header comments:
    # sog: one-line description
    # usage: sog run <name> [args]
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from common import SOG_HOME, die, git_root

EXT_RUNNERS = {".py": [sys.executable], ".js": ["node"], ".mjs": ["node"], ".ts": ["npx", "--yes", "tsx"],
               ".rb": ["ruby"], ".sh": ["bash"], ".bash": ["bash"], "": []}


def dirs() -> list[tuple[str, Path]]:
    out = []
    root = git_root()
    if root:
        out.append(("repo", Path(root) / ".sog" / "scripts"))
    out.append(("global", SOG_HOME / "scripts"))
    return out


def _meta(path: Path) -> dict:
    desc, usage = "", ""
    try:
        head = path.read_text(errors="replace").splitlines()[:15]
    except Exception:
        head = []
    for line in head:
        m = re.match(r"^\s*(#|//)\s*sog:\s*(.+)", line)
        if m:
            desc = m.group(2).strip()
        m = re.match(r"^\s*(#|//)\s*usage:\s*(.+)", line)
        if m:
            usage = m.group(2).strip()
    return {"desc": desc, "usage": usage}


def all_scripts() -> dict[str, dict]:
    found: dict[str, dict] = {}
    for scope, d in dirs():
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if p.is_file() and not p.name.startswith((".", "_")) and p.name != "README.md":
                name = p.stem
                if name not in found:  # repo scope wins
                    found[name] = {"name": name, "path": p, "scope": scope, **_meta(p)}
    return found


def cmd_list(query: str | None):
    s = all_scripts()
    items = [v for v in s.values() if not query or query.lower() in (v["name"] + " " + v["desc"]).lower()]
    if not items:
        print("No matching scripts." + ("" if query else " Save one with: sog save <name> <file> -d \"what it does\""))
        return
    w = max(len(v["name"]) for v in items)
    for v in items:
        print(f"{v['name']:<{w}}  [{v['scope']}]  {v['desc'] or '(no description)'}")
        if v["usage"]:
            print(f"{'':<{w}}           usage: {v['usage']}")


def cmd_run(name: str, args: list[str]) -> int:
    s = all_scripts()
    if name not in s:
        die(f"no script '{name}'. `sog scripts` lists them.")
    p: Path = s[name]["path"]
    if os.access(p, os.X_OK):
        cmd = [str(p), *args]
    else:
        cmd = [*EXT_RUNNERS.get(p.suffix, ["bash"]), str(p), *args]
    env = dict(os.environ, SOG_HOME=str(SOG_HOME))
    return subprocess.call(cmd, env=env)


def cmd_save(name: str, src: str, desc: str | None, usage: str | None, global_scope: bool, force: bool):
    srcp = Path(src)
    if not srcp.is_file():
        die(f"{src} is not a file")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-_]*", name):
        die("name must be lowercase letters, digits, - or _")
    root = git_root()
    target_dir = SOG_HOME / "scripts" if (global_scope or not root) else Path(root) / ".sog" / "scripts"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / (name + srcp.suffix)
    if dest.exists() and not force:
        die(f"{dest} exists (use --force to overwrite)")
    body = srcp.read_text()
    lines = body.splitlines()
    shebang = lines[0] + "\n" if lines and lines[0].startswith("#!") else ""
    rest = "\n".join(lines[1:] if shebang else lines)
    comment = "//" if srcp.suffix in (".js", ".mjs", ".ts") else "#"
    header = ""
    if desc and "sog:" not in "\n".join(lines[:15]):
        header += f"{comment} sog: {desc}\n"
    if usage and "usage:" not in "\n".join(lines[:15]):
        header += f"{comment} usage: {usage}\n"
    if not shebang and srcp.suffix in ("", ".sh", ".bash"):
        shebang = "#!/usr/bin/env bash\n"
    dest.write_text(shebang + header + rest + ("\n" if not rest.endswith("\n") else ""))
    dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if not desc and not _meta(dest)["desc"]:
        print("sog: warning — no description. Add '# sog: what it does' so agents can find it.", file=sys.stderr)
    scope = "global (all repos, synced)" if target_dir == SOG_HOME / "scripts" else "this repo (.sog/scripts)"
    print(f"sog: saved '{name}' to {scope}: {dest}")
