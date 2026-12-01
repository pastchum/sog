"""Safety guard: blocks risky agent actions unless the human ran `sog unlock`.

This is a seatbelt, not a sandbox. It catches the common destructive mistakes
(force pushes, rm -rf of broad paths, discarding work, publishing, dropping
tables). A determined or obfuscated command can get past regexes; keep your
agent's own sandbox on for anything that matters.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

from common import SOG_HOME, STATE_DIR, ensure_dir, git_branch, iso_now

UNLOCK_FILE = STATE_DIR / "unlock.json"
LOG_FILE = STATE_DIR / "guard.log"

# rules that `sog unlock` (with no rule names, i.e. "all") does NOT include;
# they must be named explicitly: `sog unlock 10m self`
EXPLICIT_ONLY = {"self"}
# never unlockable: an agent must not be able to unlock or yolo itself
HARD = {"agent-unlock"}

SEG_SPLIT = re.compile(r"\|\||&&|;|\n|(?<![|>])\|(?!\|)")

REGEX_RULES = [
    ("sql-destroy", re.compile(r"\b(drop\s+(table|database|schema)|truncate\s+(table\s+)?\w)", re.I),
     "drops or truncates database objects"),
    ("pipe-to-shell", re.compile(r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(ba|z|da)?sh\b"),
     "pipes a download straight into a shell"),
    ("disk", re.compile(r"\bmkfs(\.\w+)?\b|\bdd\b[^;&|]*\bof=/dev/|>\s*/dev/(sd|nvme|disk)"),
     "writes to a raw disk device"),
    ("perms", re.compile(r"\bchmod\s+(-R\s+)?(0?777|a\+rwx)\s|\bchown\s+-R\s+\S+\s+/(\s|$)"),
     "opens up file permissions broadly"),
    ("publish", re.compile(r"\b(npm|pnpm|yarn|bun)\s+publish\b|\bcargo\s+publish\b|\btwine\s+upload\b|"
                           r"\bgem\s+push\b|\bgh\s+release\s+create\b|\bgh\s+pr\s+merge\b|\bpoetry\s+publish\b"),
     "publishes or merges something public"),
    ("infra", re.compile(r"\bterraform\s+(apply|destroy)\b|\bkubectl\s+(delete|apply|replace|drain)\b|"
                         r"\bhelm\s+(uninstall|delete|upgrade)\b|\bpulumi\s+(up|destroy)\b"),
     "changes live infrastructure"),
    ("secrets", re.compile(r"(~|\$HOME|/home/[^/\s]+|/Users/[^/\s]+)/\.(ssh|aws|gnupg)/|\.ssh/id_[a-z0-9]+"),
     "touches SSH/AWS/GPG credentials"),
    ("agent-unlock", re.compile(r"(^|[;&|(`]|\$\()\s*(\S*/)?sog\s+(unlock|yolo)\b"),
     "agents may not unlock the guard or start yolo sessions; the human runs this"),
]

PROTECTED_WRITE_PATHS = [  # (rule, path prefix)
    ("self", str(STATE_DIR)),
    ("self", str(SOG_HOME / "lib" / "sog" / "guard.py")),
    ("self", str(SOG_HOME / "lib" / "sog" / "hookio.py")),
    ("self", str(SOG_HOME / "bin")),
    ("secrets", str(Path.home() / ".ssh")),
    ("secrets", str(Path.home() / ".aws")),
    ("secrets", str(Path.home() / ".gnupg")),
]


# ---------------------------------------------------------------- unlock state

def unlock_state() -> dict | None:
    try:
        st = json.loads(UNLOCK_FILE.read_text())
    except Exception:
        return None
    if st.get("until", 0) < time.time():
        return None
    return st


def is_unlocked(rule: str, cwd: str | None) -> bool:
    if rule in HARD:
        return False
    st = unlock_state()
    if not st:
        return False
    rules = st.get("rules") or ["*"]
    if rule in EXPLICIT_ONLY and rule not in rules:
        return False
    if "*" not in rules and rule not in rules:
        return False
    repo = st.get("repo")
    if repo and cwd and not str(Path(cwd).resolve()).startswith(repo):
        return False
    return True


def log(event: dict):
    try:
        ensure_dir(STATE_DIR)
        with LOG_FILE.open("a") as f:
            f.write(json.dumps({"ts": iso_now(), **event}) + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- command analysis

def _argv(segment: str) -> list[str]:
    try:
        argv = shlex.split(segment, comments=False)
    except ValueError:
        argv = segment.split()
    while argv and (argv[0] in ("sudo", "env", "command", "exec", "nohup", "time") or "=" in argv[0]):
        argv = argv[1:]
    return argv


def _rm_violation(argv: list[str]) -> str | None:
    if not argv or Path(argv[0]).name != "rm":
        return None
    flags = [a for a in argv[1:] if a.startswith("-")]
    targets = [a for a in argv[1:] if not a.startswith("-")]
    recursive = any(f in ("--recursive",) or (not f.startswith("--") and ("r" in f or "R" in f)) for f in flags)
    if not recursive:
        return None
    home = str(Path.home())
    for t in targets:
        t_clean = t.rstrip("/") or "/"
        if t_clean in ("/", "~", "$HOME", "${HOME}", ".", "..", "*", "./*", "~/*", "/*", home):
            return f"rm -r of a broad path ({t})"
        if t_clean.endswith("/.git") or t_clean == ".git":
            return f"rm -r of a .git directory ({t})"
        if ".." in Path(t_clean).parts:
            return f"rm -r with '..' in the path ({t})"
        if t_clean.startswith("/") and not t_clean.startswith(("/tmp/", "/var/tmp/", "/private/tmp/")):
            return f"rm -r of an absolute path outside /tmp ({t})"
        if t_clean.startswith(("~/", "$HOME/", "${HOME}/")) and t_clean.count("/") <= 1:
            return f"rm -r of a top-level home folder ({t})"
    return None


def _git_violation(argv: list[str], cwd: str | None) -> tuple[str, str] | None:
    if len(argv) < 2 or Path(argv[0]).name != "git":
        return None
    # skip git global options like -C path, -c k=v
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    if i >= len(argv):
        return None
    sub, rest = argv[i], argv[i + 1:]
    if sub == "push":
        if any(a in ("--force", "-f") or (a.startswith("-") and not a.startswith("--") and "f" in a)
               for a in rest) or any(a.startswith("+") for a in rest):
            return "git-force-push", "force-pushes (rewrites remote history)"
        if "--delete" in rest or "-d" in rest or any(a.startswith(":") for a in rest):
            return "git-force-push", "deletes a remote branch"
        protected = ("main", "master", "trunk", "production", "prod", "release")
        targets = [a.split(":")[-1].replace("refs/heads/", "") for a in rest if not a.startswith("-")]
        if any(t in protected for t in targets[1:] if t) or (len(targets) <= 1 and git_branch(cwd) in protected):
            return "git-push-main", "pushes directly to a protected branch"
        if any(a.startswith("--force-with-lease") for a in rest):
            return "git-force-push", "force-pushes with lease"
    if sub == "reset" and "--hard" in rest:
        return "git-discard", "git reset --hard discards uncommitted work"
    if sub == "clean" and any(a.startswith("-") and "f" in a for a in rest):
        return "git-discard", "git clean -f deletes untracked files"
    if sub in ("checkout", "restore") and ("." in rest or "--" in rest and rest[-1] in (".", "*")) \
            and "--staged" not in rest:
        return "git-discard", f"git {sub} . throws away local changes"
    if sub == "stash" and rest[:1] and rest[0] in ("drop", "clear"):
        return "git-discard", f"git stash {rest[0]} deletes stashed work"
    if sub == "branch" and any(a in ("-D", "--delete", "-d") for a in rest) and "-D" in rest:
        return "git-discard", "git branch -D force-deletes a branch"
    if sub in ("filter-branch", "filter-repo"):
        return "git-force-push", "rewrites repository history"
    return None


def check_command(command: str, cwd: str | None = None) -> tuple[str, str] | None:
    """Return (rule, reason) for the first violation, else None."""
    for name, rx, why in REGEX_RULES:
        if rx.search(command):
            return name, why
    for seg in SEG_SPLIT.split(command):
        seg = seg.strip().lstrip("(").rstrip(")")
        if not seg:
            continue
        argv = _argv(seg)
        if argv and argv[0] == "sudo":
            return "sudo", "runs as root"
        if re.match(r"^\s*sudo\b", seg):
            return "sudo", "runs as root"
        v = _rm_violation(argv)
        if v:
            return "rm-rf", v
        g = _git_violation(argv, cwd)
        if g:
            return g
        # nested shells: bash -c "..."
        if argv and Path(argv[0]).name in ("bash", "sh", "zsh") and "-c" in argv:
            idx = argv.index("-c")
            if idx + 1 < len(argv):
                inner = check_command(argv[idx + 1], cwd)
                if inner:
                    return inner
    # writes into protected paths via redirection / tee / cp / mv
    for rule, prefix in PROTECTED_WRITE_PATHS:
        for tilde in (prefix, prefix.replace(str(Path.home()), "~"), prefix.replace(str(Path.home()), "$HOME")):
            if re.search(r"(>|>>|\btee\b|\bcp\b|\bmv\b|\brm\b|\bsed\s+-i)[^;&|]*" + re.escape(tilde), command):
                return rule, f"modifies a protected path ({tilde})"
    return None


def check_paths(paths: list[str], cwd: str | None = None) -> tuple[str, str] | None:
    for p in paths:
        try:
            full = str((Path(cwd or ".") / os.path.expanduser(p)).resolve())
        except Exception:
            full = p
        for rule, prefix in PROTECTED_WRITE_PATHS:
            if full == prefix or full.startswith(prefix.rstrip("/") + "/"):
                return rule, f"edits a protected path ({p})"
    return None


def decide(command: str | None, paths: list[str], cwd: str | None, host: str) -> tuple[bool, str]:
    """-> (allowed, message_for_agent)"""
    hit = check_command(command, cwd) if command else None
    hit = hit or check_paths(paths, cwd)
    if not hit:
        return True, ""
    rule, why = hit
    if is_unlocked(rule, cwd):
        log({"host": host, "rule": rule, "action": "allowed-unlocked", "command": command, "paths": paths, "cwd": cwd})
        return True, ""
    log({"host": host, "rule": rule, "action": "blocked", "command": command, "paths": paths, "cwd": cwd})
    if rule in HARD:
        msg = f"[sog guard] Blocked: {why}. Do not try to work around this. Ask the user."
    else:
        unlock = f"sog unlock 15m {rule}" if rule in EXPLICIT_ONLY else "sog unlock 15m"
        msg = (f"[sog guard] Blocked ({rule}): this {why}. Do not try another way to do the same thing. "
               f"Stop and tell the user exactly what you wanted to run and why. "
               f"If they agree, they can run `{unlock}` in their own terminal and ask you to retry.")
    return False, msg


# ---------------------------------------------------------------- CLI: unlock / lock / status

def _in_agent() -> bool:
    markers = ("SOG_CHILD", "CLAUDECODE", "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED",
               "CURSOR_AGENT", "OPENCODE", "OPENCODE_BIN_PATH")
    return any(os.environ.get(m) for m in markers)


def cmd_unlock(duration: str, rules: list[str], repo_only: bool):
    from common import config, git_root, parse_duration, die
    if _in_agent() or not sys.stdin.isatty():
        die("`sog unlock` must be run by you in a real terminal, not by an agent.", 2)
    secs = parse_duration(duration or config().get("SOG_UNLOCK_DEFAULT", "15m"))
    if secs > 8 * 3600:
        die("max unlock is 8h")
    repo = str(Path(git_root() or os.getcwd()).resolve()) if repo_only else None
    st = {"until": time.time() + secs, "rules": rules or ["*"], "repo": repo,
          "created": iso_now(), "user": os.environ.get("USER", "")}
    ensure_dir(STATE_DIR)
    UNLOCK_FILE.write_text(json.dumps(st))
    os.chmod(UNLOCK_FILE, 0o600)
    log({"action": "unlock", **st})
    scope = f" in {repo}" if repo else " everywhere"
    print(f"sog: guard unlocked for {secs // 60}m{scope} — rules: {', '.join(st['rules'])}. `sog lock` to end early.")


def cmd_lock():
    if UNLOCK_FILE.exists():
        UNLOCK_FILE.unlink()
    log({"action": "lock"})
    print("sog: guard locked.")


def status_text() -> str:
    st = unlock_state()
    if not st:
        return "guard: LOCKED (risky commands blocked)"
    mins = int((st["until"] - time.time()) // 60)
    return (f"guard: UNLOCKED for {mins}m more — rules: {', '.join(st['rules'])}"
            + (f" — repo: {st['repo']}" if st.get("repo") else ""))


def cmd_test(command: str):
    allowed, msg = decide(command, [], os.getcwd(), "test")
    print("ALLOW" if allowed else msg)
    return 0 if allowed else 2
