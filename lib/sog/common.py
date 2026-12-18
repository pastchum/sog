"""Shared helpers for sog. Stdlib only, Python 3.8+."""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

SOG_HOME = Path(os.environ.get("SOG_HOME") or Path(__file__).resolve().parents[2])
STATE_DIR = Path(os.environ.get("SOG_STATE") or
                 Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "sog")
DATA_DIR = Path(os.environ.get("SOG_DATA") or SOG_HOME / "data")
LEARNED_FILE = SOG_HOME / "learned" / "rules.md"  # personal, gitignored; installed next to AGENTS.md
LEARNED_HEADING = "## Learned rules (from your complaints)"


def read_learned() -> str:
    """The learned-rule bullets, or '' if none yet."""
    if not LEARNED_FILE.exists():
        return ""
    return "\n".join(l for l in LEARNED_FILE.read_text().splitlines() if l.strip() != LEARNED_HEADING).strip()
USER_CONFIG = Path(os.environ.get("SOG_CONFIG") or
                   Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "sog" / "config.env")
HOSTNAME = re.sub(r"[^A-Za-z0-9_.-]", "_", socket.gethostname().split(".")[0] or "host")


# ---------------------------------------------------------------- output

def eprint(*a):
    print(*a, file=sys.stderr)


def die(msg: str, code: int = 1):
    eprint(f"sog: {msg}")
    sys.exit(code)


def isatty() -> bool:
    return sys.stdout.isatty()


def c(text: str, color: str) -> str:
    if not isatty() or os.environ.get("NO_COLOR"):
        return text
    codes = {"red": 31, "green": 32, "yellow": 33, "blue": 34, "dim": 2, "bold": 1}
    return f"\033[{codes.get(color, 0)}m{text}\033[0m"


# ---------------------------------------------------------------- config

def _parse_env_file(path: Path) -> dict:
    out = {}
    if not path.is_file():
        return out
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #", 1)[0].strip().strip('"').strip("'")
        out[k.strip()] = v
    return out


def config() -> dict:
    """defaults.env < ~/.config/sog/config.env < <repo>/.sog/config.env < environment."""
    cfg = _parse_env_file(SOG_HOME / "config" / "defaults.env")
    cfg.update(_parse_env_file(USER_CONFIG))
    root = git_root()
    if root:
        cfg.update(_parse_env_file(Path(root) / ".sog" / "config.env"))
    for k, v in os.environ.items():
        if k.startswith("SOG_"):
            cfg[k] = v
    return cfg


def cfg_int(key: str, default: int) -> int:
    try:
        return int(config().get(key, default))
    except ValueError:
        return default


# ---------------------------------------------------------------- shell / git

def run(cmd, cwd=None, check=False, input=None, timeout=None, env=None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, input=input, text=True, capture_output=True,
                          check=check, timeout=timeout, env=env)


def sh(cmd: str, cwd=None, timeout=None) -> str:
    """Run a shell string, return stdout ('' on failure)."""
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, text=True, capture_output=True, timeout=timeout)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""


def git(*args, cwd=None) -> str:
    try:
        p = run(["git", *args], cwd=cwd)
        return p.stdout.rstrip("\n") if p.returncode == 0 else ""
    except FileNotFoundError:
        return ""


def git_root(cwd=None) -> str:
    return git("rev-parse", "--show-toplevel", cwd=cwd)


def git_branch(cwd=None) -> str:
    return git("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)


def default_branch(cwd=None) -> str:
    cfgb = config().get("SOG_BASE_BRANCH")
    if cfgb:
        return cfgb
    ref = git("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", cwd=cwd)
    if ref:
        return ref.replace("refs/remotes/", "")
    for b in ("origin/main", "origin/master", "main", "master", "origin/develop", "develop"):
        if git("rev-parse", "--verify", "--quiet", b, cwd=cwd):
            return b
    return "HEAD"


def merge_base(base: str | None = None, cwd=None) -> str:
    base = base or default_branch(cwd)
    return git("merge-base", base, "HEAD", cwd=cwd) or base


def which(name: str) -> str | None:
    return shutil.which(name)


# ---------------------------------------------------------------- json from LLM output

def extract_json(text: str):
    """Pull the first JSON object/array out of model output (fenced or bare)."""
    if not text:
        return None
    for m in re.finditer(r"```(?:json)?\s*\n(.*?)```", text, re.S):
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    # bare: scan for balanced braces
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        while start != -1:
            depth, in_str, esc = 0, False, False
            for i in range(start, len(text)):
                ch = text[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start:i + 1])
                        except Exception:
                            break
            start = text.find(opener, start + 1)
    return None


# ---------------------------------------------------------------- misc

def now_ts() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def ensure_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def parse_duration(s: str) -> int:
    """'15m' '2h' '90s' '1h30m' '30' (minutes) -> seconds."""
    s = s.strip().lower()
    if s.isdigit():
        return int(s) * 60
    total = 0
    for num, unit in re.findall(r"(\d+)\s*([smhd])", s):
        total += int(num) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    if not total:
        raise ValueError(f"bad duration: {s}")
    return total


def truncate(text: str, limit: int, note: str = "truncated") -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [{note}: {len(text) - limit} more chars]\n"


def repo_slug(cwd=None) -> str:
    root = git_root(cwd)
    return Path(root).name if root else Path.cwd().name
