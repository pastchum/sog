"""sog — one CLI for your coding agents, whichever model runs them."""
from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common import SOG_HOME, STATE_DIR, c, config, die  # noqa: E402

HELP = """\
sog — skills, hooks and helpers for any coding agent

safety      sog unlock [15m] [rule...] [--repo]   let risky commands through for a while (human only)
            sog lock | sog status | sog guard-test "<cmd>"
            sog yolo <claude|codex|opencode|cursor> [args]   no permission prompts, guard still on
scripts     sog scripts [query]      list reusable scripts      sog run <name> [args]
            sog save <name> <file> -d "what it does" [--global]
delegate    sog explore "question" [-c file[:10-80]]...        read-only worker, returns a short answer
            sog agent "task" [-r fast|smart|explore|agent:model] [--mode readonly|exec|write] [-c ...] [--diff]
            sog fanout "q1" "q2" ...                           parallel explorers
verify      sog verify [-m "what the change should do"] [--base REF|--staged]   smart plans, fast agents check
pr          sog xray [PR#|url] [-R owner/repo] [--no-verify] [--shot URL]...  visual PR report
metrics     sog halstead [paths...] | sog halstead --diff [BASE]
review      sog review [SESSION|--last] [--no-llm] [--batch --since 7d]   score a session, say what to do better
            sog reviews [list|stats|distill --apply]   sog todo [--refresh] [done N]   ranked improvements
complaints  sog complain "text" [--what "decision"] | sog complaints [list|stats|distill --apply]
setup       sog install [--hosts ...] | sog uninstall | sog sync | sog config
"""


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    cmd, rest = argv[0], argv[1:]

    # ---------------------------------------------------------------- safety
    if cmd == "unlock":
        import guard
        p = argparse.ArgumentParser(prog="sog unlock")
        p.add_argument("duration", nargs="?", default=None, help="e.g. 15m, 1h (default SOG_UNLOCK_DEFAULT)")
        p.add_argument("rules", nargs="*", help="only these rules (default: all except 'self')")
        p.add_argument("--repo", action="store_true", help="only inside the current repo")
        a = p.parse_args(rest)
        dur = a.duration
        rules = list(a.rules)
        if dur and not any(ch.isdigit() for ch in dur):  # `sog unlock git-force-push`
            rules.insert(0, dur)
            dur = None
        guard.cmd_unlock(dur, rules, a.repo)
        return 0
    if cmd == "lock":
        import guard
        guard.cmd_lock()
        return 0
    if cmd == "guard-test":
        import guard
        return guard.cmd_test(" ".join(rest))
    if cmd == "guard-log":
        log = STATE_DIR / "guard.log"
        if log.exists():
            print("\n".join(log.read_text().splitlines()[-int(rest[0]) if rest else -30:]))
        return 0
    if cmd == "yolo":
        import agents
        if not rest:
            die("usage: sog yolo <claude|codex|opencode|cursor> [agent args]")
        agents.yolo(rest[0], rest[1:])
        return 0
    if cmd == "status":
        import guard
        from complain import load_all
        cfg = config()
        print(guard.status_text())
        for r in ("SOG_SMART", "SOG_FAST", "SOG_EXPLORE"):
            print(f"{r[4:].lower():8} {cfg.get(r)}")
        print(f"home     {SOG_HOME}\nstate    {STATE_DIR}\ncomplaints {len(load_all())}")
        return 0

    # ---------------------------------------------------------------- scripts
    if cmd in ("scripts", "ls"):
        import scripts_reg
        scripts_reg.cmd_list(" ".join(rest) or None)
        return 0
    if cmd == "run":
        import scripts_reg
        if not rest:
            die("usage: sog run <name> [args]")
        return scripts_reg.cmd_run(rest[0], rest[1:])
    if cmd == "save":
        import scripts_reg
        p = argparse.ArgumentParser(prog="sog save")
        p.add_argument("name")
        p.add_argument("file")
        p.add_argument("-d", "--desc")
        p.add_argument("-u", "--usage")
        p.add_argument("--global", dest="glob", action="store_true", help="save to $SOG_HOME/scripts (all repos)")
        p.add_argument("-f", "--force", action="store_true")
        a = p.parse_args(rest)
        scripts_reg.cmd_save(a.name, a.file, a.desc, a.usage, a.glob, a.force)
        return 0

    # ---------------------------------------------------------------- delegation
    if cmd in ("agent", "explore", "fanout"):
        import delegate
        p = argparse.ArgumentParser(prog=f"sog {cmd}")
        p.add_argument("task", nargs="+")
        p.add_argument("-r", "--role", default={"agent": "fast"}.get(cmd, "explore"),
                       help="smart|fast|explore or agent:model, e.g. codex:gpt-5-mini")
        p.add_argument("-c", "--ctx", action="append", default=[], help="file, file:10-80, or glob")
        p.add_argument("--diff", action="store_true", help="include current git diff")
        p.add_argument("--base")
        p.add_argument("--mode", choices=["readonly", "exec", "write"], default="readonly")
        p.add_argument("-o", "--out")
        a = p.parse_args(rest)
        if cmd == "agent":
            return delegate.cmd_agent(" ".join(a.task), a.role, a.mode, a.ctx, a.diff, a.base, a.out)
        if cmd == "explore":
            return delegate.cmd_explore(" ".join(a.task), a.role, a.ctx, a.diff)
        return delegate.cmd_fanout(a.task, a.role, a.ctx, a.mode)

    # ---------------------------------------------------------------- verify
    if cmd == "verify":
        import verify
        p = argparse.ArgumentParser(prog="sog verify")
        p.add_argument("-m", "--task", default="", help="what the change is supposed to do")
        p.add_argument("--base")
        p.add_argument("--staged", action="store_true")
        p.add_argument("-n", "--checks", type=int)
        p.add_argument("--smart", default="smart")
        p.add_argument("--fast", default="fast")
        p.add_argument("--no-judge", action="store_true")
        p.add_argument("--json", action="store_true")
        a = p.parse_args(rest)
        return verify.cmd_verify(a.base, a.staged, a.task, a.checks, a.smart, a.fast, not a.no_judge, a.json)

    # ---------------------------------------------------------------- xray
    if cmd == "xray":
        import xray
        p = argparse.ArgumentParser(prog="sog xray")
        p.add_argument("pr", nargs="?", help="PR number or URL (default: PR for current branch)")
        p.add_argument("-R", "--repo")
        p.add_argument("--base", help="base ref for local mode")
        p.add_argument("--no-verify", action="store_true", help="skip worker-agent verification (faster)")
        p.add_argument("--shot", action="append", default=[], help="URL to screenshot (needs playwright)")
        p.add_argument("-o", "--out")
        p.add_argument("--no-open", action="store_true")
        p.add_argument("--from-json", help="re-render an existing report.json")
        p.add_argument("--smart", default="smart")
        p.add_argument("--fast", default="fast")
        a = p.parse_args(rest)
        return xray.cmd_xray(a.pr, a.repo, a.base, not a.no_verify, a.shot, a.out, not a.no_open,
                             a.from_json, a.smart, a.fast)

    # ---------------------------------------------------------------- halstead
    if cmd == "halstead":
        import halstead
        p = argparse.ArgumentParser(prog="sog halstead")
        p.add_argument("paths", nargs="*")
        p.add_argument("--diff", nargs="?", const="", default=None, help="compare against BASE (default: merge-base)")
        p.add_argument("--head", help="compare against this ref instead of the working tree")
        p.add_argument("--json", action="store_true")
        p.add_argument("--top", type=int, default=30)
        p.add_argument("--max-delta", type=float, help="exit 1 if total volume grows more than this")
        a = p.parse_args(rest)
        return halstead.cmd_halstead(a.paths, a.diff, a.head, a.json, a.top, a.max_delta)

    # ---------------------------------------------------------------- session reviews
    if cmd == "review":
        import review
        p = argparse.ArgumentParser(prog="sog review")
        p.add_argument("session", nargs="?", help="session id (prefix ok) or transcript path; default: latest")
        p.add_argument("--host", choices=["claude", "codex"])
        p.add_argument("--last", action="store_true", help="the most recent session (default)")
        p.add_argument("--no-llm", action="store_true", help="metrics and automatic flags only, no model call")
        p.add_argument("--force", action="store_true", help="re-review even if already reviewed")
        p.add_argument("--reviewer", help="role or agent:model (default SOG_REVIEWER, else smart)")
        p.add_argument("--batch", action="store_true", help="review every session in --since")
        p.add_argument("--since", default="7d")
        p.add_argument("--limit", type=int, default=50)
        p.add_argument("--min-calls", type=int, default=15)
        p.add_argument("--hook", metavar="HOST", help="(hooks) SessionEnd: review in the background")
        p.add_argument("--quiet", action="store_true")
        p.add_argument("--json", action="store_true")
        a = p.parse_args(rest)
        if a.hook:
            return review.cmd_hook(a.hook)
        if a.batch:
            return review.cmd_batch(a.host, a.since, a.limit, not a.no_llm, a.min_calls)
        if a.quiet:
            h, path = review.find_session(a.session, a.host)
            review.review(h, path, not a.no_llm, a.force, a.reviewer, quiet=True)
            return 0
        return review.cmd_review(a.session, a.host, not a.no_llm, a.force, a.reviewer, a.json)
    if cmd == "reviews":
        import review
        sub = rest[0] if rest and not rest[0].startswith("-") else "list"
        rest2 = rest[1:] if rest and not rest[0].startswith("-") else rest
        p = argparse.ArgumentParser(prog=f"sog reviews {sub}")
        p.add_argument("--since")
        p.add_argument("--limit", type=int, default=40)
        p.add_argument("--apply", action="store_true")
        a = p.parse_args(rest2)
        if sub == "stats":
            return review.cmd_stats(a.since)
        if sub == "distill":
            return review.cmd_distill(a.since, a.apply)
        return review.cmd_list(a.since, a.limit)
    if cmd == "todo":
        import review
        p = argparse.ArgumentParser(prog="sog todo")
        p.add_argument("args", nargs="*", help="`done N [N...]` to tick items off")
        p.add_argument("--refresh", action="store_true", help="rebuild the list from recent reviews now")
        p.add_argument("--since", default="30d")
        p.add_argument("--no-llm", action="store_true")
        p.add_argument("--hook", metavar="HOST", help="(hooks) SessionStart: announce a new list once")
        a = p.parse_args(rest)
        if a.hook:
            return review.cmd_todo_hook(a.hook)
        return review.cmd_todo(a.args, a.refresh, a.since, a.no_llm)

    # ---------------------------------------------------------------- complaints
    if cmd == "complain":
        import complain
        p = argparse.ArgumentParser(prog="sog complain")
        p.add_argument("text", nargs="*")
        p.add_argument("--what", help="the agent decision being complained about")
        p.add_argument("--amend", help="add --what to an existing complaint id")
        p.add_argument("--agent")
        a = p.parse_args(rest)
        complain.cmd_complain(" ".join(a.text), a.what, a.amend, a.agent)
        return 0
    if cmd == "complaints":
        import complain
        sub = rest[0] if rest and not rest[0].startswith("-") else "list"
        rest2 = rest[1:] if rest and not rest[0].startswith("-") else rest
        p = argparse.ArgumentParser(prog=f"sog complaints {sub}")
        p.add_argument("--since")
        p.add_argument("--repo")
        p.add_argument("--json", action="store_true")
        p.add_argument("--limit", type=int, default=50)
        p.add_argument("--apply", action="store_true")
        a = p.parse_args(rest2)
        if sub == "stats":
            complain.cmd_stats()
        elif sub == "distill":
            complain.cmd_distill(a.apply, a.since)
        else:
            complain.cmd_list(a.since, a.repo, a.json, a.limit)
        return 0

    # ---------------------------------------------------------------- setup
    if cmd in ("install", "uninstall"):
        import install
        return install.main((["--uninstall"] if cmd == "uninstall" else []) + rest)
    if cmd == "sync":
        return sync(rest)
    if cmd == "config":
        cfg = config()
        for k in sorted(cfg):
            print(f"{k}={cfg[k]}")
        return 0
    if cmd == "version":
        print(subprocess.run(["git", "-C", str(SOG_HOME), "describe", "--always", "--dirty"],
                             text=True, capture_output=True).stdout.strip() or "dev")
        return 0

    die(f"unknown command '{cmd}'. `sog help` lists commands.")


def sync(rest) -> int:
    """Commit scripts/AGENTS.md/skills on main, pull main, and open or update this machine's PR."""
    # without user.email git would build one from the hostname, and the repo may be public
    g = ["git", "-C", str(SOG_HOME), "-c", "user.useConfigOnly=true"]

    def out(*a) -> str:
        return subprocess.run(g + list(a), text=True, capture_output=True).stdout.strip()

    if not out("remote"):
        die("the sog repo has no git remote yet. Push it somewhere first (e.g. a private GitHub repo).")
    if not shutil.which("gh"):
        die("sog sync opens a PR with the GitHub CLI; install `gh` and run `gh auth login`")
    origin = out("remote", "get-url", "origin")
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", origin)
    if not m:
        die(f"sog sync opens PRs on GitHub, but origin is {origin or 'not set'}")
    repo = m.group(1)  # pin PRs to origin; in a fork gh would otherwise target the parent repo
    if out("branch", "--show-current") != "main":
        die("sog sync only runs on main, so unfinished branch work never lands in its PR. "
            f"In {SOG_HOME}, finish any rebase in progress or run `git switch main` first")
    if not (out("var", "GIT_AUTHOR_IDENT") and out("var", "GIT_COMMITTER_IDENT")):
        die("git has no name or email for your commits. Set them with `git config --global user.name` and `user.email`")
    subprocess.run(g + ["add", "scripts", "AGENTS.md", "skills"], check=False)
    if subprocess.run(g + ["diff", "--cached", "--quiet"]).returncode != 0:
        # no hostname: the repo may be public
        if subprocess.run(g + ["commit", "-q", "-m", "sog sync"]).returncode != 0:
            die("commit failed, nothing was sent")
    if subprocess.run(g + ["pull", "-q", "--rebase", "--autostash", "origin", "main"]).returncode != 0:
        die(f"pull failed — in {SOG_HOME}, resolve any conflicts and run `git rebase --continue`, then `sog sync` again")
    unmerged = out("log", "--format=%s", "origin/main..HEAD").splitlines()
    if not unmerged:
        print("sog: up to date with main. Run `sog install` if skills or AGENTS.md changed.")
        return 0
    if len(unmerged) > 1 and set(unmerged) == {"sog sync"}:
        # One commit has the same patch as a squash merge of the PR, so the next rebase drops it cleanly.
        subprocess.run(g + ["reset", "-q", "--soft",
                            out("commit-tree", "HEAD^{tree}", "-p", "origin/main", "-m", "sog sync")], check=True)
    machine = out("config", "sog.machine")
    if not machine:  # random, not the hostname; per machine so two machines never overwrite each other's PR
        machine = secrets.token_hex(4)
        subprocess.run(g + ["config", "sog.machine", machine], check=True)
    branch = f"sog-sync/{machine}"
    if not out("ls-remote", "origin", f"refs/heads/{branch}"):
        # GitHub deleted the branch after a merge; a leftover tracking ref would make the lease fail
        subprocess.run(g + ["update-ref", "-d", f"refs/remotes/origin/{branch}"], check=False)
    # Rebased commits are not a fast-forward; the lease refuses if someone else changed the PR branch.
    if subprocess.run(g + ["push", "-q", "--force-with-lease", "origin", f"HEAD:refs/heads/{branch}"]).returncode != 0:
        die(f"push to {branch} failed. If its PR was edited on GitHub, merge it, delete the branch, "
            "then run `sog sync` again")

    def gh(*a) -> str:
        r = subprocess.run(["gh", *a, "--repo", repo], cwd=SOG_HOME, text=True, capture_output=True)
        if r.returncode != 0:
            die(f"gh {a[0]} {a[1]} failed: {r.stderr.strip()}")
        return r.stdout.strip()

    url = gh("pr", "list", "--head", branch, "--base", "main", "--state", "open", "--json", "url", "-q", ".[0].url")
    if url:
        print(f"sog: updated {url}")
    else:
        url = gh("pr", "create", "--base", "main", "--head", branch, "--title", "sog sync",
                 "--body", "Scripts, skills and AGENTS.md changes from `sog sync`.")
        print(f"sog: opened {url}")
    print("After it merges, run `sog sync` again, and `sog install` if skills or AGENTS.md changed.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:  # e.g. `sog status | head -1`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)
