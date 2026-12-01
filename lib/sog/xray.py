"""PR xray: why / how / who / diagrams / pictures / regressions / tests / impact,
rendered to one self-contained local HTML page, plus a 2-line TL;DR in the terminal.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

from agents import resolve, run_agent
from common import (SOG_HOME, STATE_DIR, c, config, die, ensure_dir, extract_json, git, git_root, iso_now,
                    merge_base, now_ts, repo_slug, run, truncate, which)

PR_FIELDS = ("number,title,body,author,url,state,isDraft,baseRefName,headRefName,headRefOid,additions,deletions,"
             "changedFiles,files,commits,labels,closingIssuesReferences,createdAt,reviewDecision")


def _gh(args: list[str], repo: str | None) -> str:
    if not which("gh"):
        return ""
    p = run(["gh", *args, *(["-R", repo] if repo else [])])
    return p.stdout if p.returncode == 0 else ""


def gather_pr(pr: str | None, repo: str | None) -> dict | None:
    out = _gh(["pr", "view", *([pr] if pr else []), "--json", PR_FIELDS], repo)
    if not out:
        return None
    meta = json.loads(out)
    meta["author"] = (meta.get("author") or {}).get("login")
    meta["labels"] = [l.get("name") for l in meta.get("labels") or []]
    meta["repo"] = repo or _gh(["repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"], None).strip() or repo_slug()
    meta["diff"] = _gh(["pr", "diff", str(meta["number"])], repo)
    disc = _gh(["pr", "view", str(meta["number"]), "--json", "comments,reviews"], repo)
    meta["discussion"] = json.loads(disc) if disc else {}
    meta["mode"] = "pr"
    return meta


def gather_local(base: str | None) -> dict:
    mb = merge_base(base)
    head = git("rev-parse", "HEAD")
    log = git("log", "--format=%s%n%b", f"{mb}..HEAD")
    stat = git("diff", "--shortstat", mb, "HEAD")
    nums = [int(x) for x in re.findall(r"(\d+) (?:insertion|deletion)", stat)] + [0, 0]
    files = git("diff", "--name-only", mb, "HEAD").splitlines()
    return {"mode": "local", "number": None, "title": git("log", "-1", "--format=%s") or "local changes",
            "body": log, "author": git("log", "-1", "--format=%an"), "url": None, "state": "LOCAL",
            "baseRefName": base or "", "headRefName": git("rev-parse", "--abbrev-ref", "HEAD"),
            "headRefOid": head, "additions": nums[0], "deletions": nums[1], "changedFiles": len(files),
            "files": [{"path": f} for f in files], "labels": [], "repo": repo_slug(),
            "diff": git("diff", mb, "HEAD"), "discussion": {}, "base_sha": mb}


def linked_issues(meta: dict, repo: str | None) -> list[dict]:
    out = []
    for ref in (meta.get("closingIssuesReferences") or [])[:5]:
        n = ref.get("number")
        data = _gh(["issue", "view", str(n), "--json", "number,title,body,url"],
                   repo or (ref.get("repository") or {}).get("nameWithOwner"))
        if data:
            out.append(json.loads(data))
    return out


def find_images(meta: dict) -> list[str]:
    texts = [meta.get("body") or ""]
    d = meta.get("discussion") or {}
    texts += [x.get("body") or "" for x in (d.get("comments") or []) + (d.get("reviews") or [])]
    imgs = []
    for t in texts:
        imgs += re.findall(r"!\[[^\]]*\]\((https?://[^)\s]+)\)", t)
        imgs += re.findall(r"<img[^>]+src=[\"'](https?://[^\"']+)", t)
    seen, out = set(), []
    for u in imgs:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out[:12]


def screenshots(urls: list[str], outdir: Path) -> list[dict]:
    shots = []
    if not urls:
        return shots
    if not which("npx"):
        print(c("sog xray: npx not found; skipping screenshots", "yellow"), file=sys.stderr)
        return shots
    for i, u in enumerate(urls, 1):
        f = outdir / f"shot-{i}.png"
        p = subprocess.run(["npx", "--yes", "playwright", "screenshot", "--full-page", "--wait-for-timeout", "1500",
                            u, str(f)], text=True, capture_output=True, timeout=180)
        if p.returncode == 0 and f.is_file():
            shots.append({"url": u, "data": "data:image/png;base64," + base64.b64encode(f.read_bytes()).decode()})
        else:
            print(c(f"sog xray: screenshot of {u} failed (first time? run: npx playwright install chromium)\n"
                    f"{p.stderr[-400:]}", "yellow"), file=sys.stderr)
    return shots


def prepare_checkout(meta: dict, root: str) -> tuple[str | None, str | None, str | None]:
    """-> (worktree_path, base_sha, head_sha). Fetches the PR head without touching your checkout."""
    if meta["mode"] == "local":
        return None, meta.get("base_sha"), meta.get("headRefOid")
    n = meta["number"]
    if run(["git", "fetch", "--quiet", "origin", f"pull/{n}/head"], cwd=root).returncode != 0:
        return None, None, None
    head = git("rev-parse", "FETCH_HEAD", cwd=root)
    base_ref = meta.get("baseRefName") or "main"
    run(["git", "fetch", "--quiet", "origin", base_ref], cwd=root)
    base = git("merge-base", f"origin/{base_ref}", head, cwd=root) or git("merge-base", "FETCH_HEAD", head, cwd=root)
    wt = ensure_dir(STATE_DIR / "xray" / "worktrees") / f"{repo_slug(root)}-pr{n}-{os.getpid()}"
    if run(["git", "worktree", "add", "--quiet", "--detach", str(wt), head], cwd=root).returncode != 0:
        return None, base, head
    return str(wt), base, head


def analysis_prompt(meta: dict, issues: list, hal: dict | None, ver: dict | None) -> str:
    disc = meta.get("discussion") or {}
    talk = "\n".join(f"- {(x.get('author') or {}).get('login', '?')}: {truncate(x.get('body') or '', 600, 'cut')}"
                     for x in (disc.get("comments") or []) + (disc.get("reviews") or []) if x.get("body"))
    commits = "\n".join(f"- {(cm.get('messageHeadline') or '')}" for cm in (meta.get("commits") or [])[:40])
    hal_txt = json.dumps({"summary": hal.get("summary"), "top": hal.get("files", [])[:12]}) if hal else "(not computed)"
    ver_txt = "(verification skipped)"
    if ver and ver.get("checks"):
        res = {r["id"]: r for r in ver.get("results", [])}
        ver_txt = "\n".join(f"- {ch['id']} [{res.get(ch['id'], {}).get('status', '?')}] {ch.get('title')} :: "
                            f"{truncate(res.get(ch['id'], {}).get('evidence') or '', 300, 'cut')}"
                            for ch in ver["checks"])
        ver_txt += f"\nJudge: {json.dumps(ver.get('judgment'))[:1500]}"
    return f"""You are producing a "PR xray" so a reviewer understands this pull request in two minutes.
You are running inside a checkout of the PR head; read any file you need to understand callers and
context. Be concrete and specific to THIS change (name functions, files, endpoints). No filler.

# PR
title: {meta.get('title')}
author: {meta.get('author')}   labels: {', '.join(meta.get('labels') or []) or '-'}
branch: {meta.get('headRefName')} -> {meta.get('baseRefName')}
+{meta.get('additions')} -{meta.get('deletions')} in {meta.get('changedFiles')} files

## description
{truncate(meta.get('body') or '(empty)', 6000)}

## linked issues
{chr(10).join(f"#{i['number']} {i['title']}: {truncate(i.get('body') or '', 1500, 'cut')}" for i in issues) or '(none)'}

## commits
{commits or '(n/a)'}

## discussion
{truncate(talk, 6000) or '(none)'}

## complexity (Halstead volume per file, before/after)
{hal_txt}

## verification already run by worker agents
{ver_txt}

## diff
```diff
{truncate(meta.get('diff') or '', 150_000)}
```

# Output
Reply with ONLY JSON matching this shape:
{{
 "tldr": ["line 1: what this PR does, plain words, <= 20 words", "line 2: why it matters / main risk, <= 20 words"],
 "why": "the motivation: what problem or request led to this PR",
 "problem": "what was wrong or missing before (optional)",
 "how": [{{"step": "how one part of the change works", "files": ["path"]}}],
 "who_needs_it": [{{"who": "user group / team / system", "why": "what they get"}}],
 "impact": {{"summary": "...", "risk": "low|medium|high", "risk_reason": "...",
            "areas": [{{"area": "...", "effect": "..."}}], "breaking_changes": ["..."]}},
 "diagrams": [{{"title": "...", "mermaid": "valid mermaid source"}}],
 "regressions": [{{"area": "...", "concern": "what could break", "checked_how": "which verification check/test covers it, or what should be run", "status": "pass|fail|unclear|not_checked"}}],
 "verification_tests": [{{"name": "test the reviewer should run or that exists", "command": "...", "status": "pass|fail|unclear|not_checked", "evidence": "..."}}],
 "review_focus": [{{"file": "path", "reason": "why look here"}}],
 "open_questions": ["..."]
}}
Diagrams: 1-3. Prefer a flowchart (flowchart LR) of the components touched and how data moves, and a
sequenceDiagram of the main new/changed flow. Wrap node labels in double quotes; no parentheses or
semicolons inside unquoted labels. Regressions: base statuses on the worker evidence above; anything
not covered is "not_checked". Do not invent test results."""


def render(report: dict, out_dir: Path) -> Path:
    tpl = (SOG_HOME / "templates" / "xray.html").read_text()
    data = json.dumps(report, ensure_ascii=False).replace("</", "<\\/")
    local = SOG_HOME / "vendor" / "mermaid.min.js"
    html = tpl.replace("/*__DATA__*/", data).replace("__MERMAID_LOCAL__", local.as_uri() if local.is_file() else "")
    ensure_dir(out_dir)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    path = out_dir / "index.html"
    path.write_text(html)
    return path


def open_file(path: Path):
    for opener in (["open"], ["xdg-open"], ["wslview"]):
        if which(opener[0]):
            subprocess.Popen([*opener, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
    webbrowser.open(path.as_uri())


def cmd_xray(pr: str | None, repo: str | None, base: str | None, do_verify: bool, shots: list[str],
             out: str | None, do_open: bool, from_json: str | None, smart: str, fast: str) -> int:
    if from_json:
        report = json.loads(Path(from_json).read_text())
        path = render(report, Path(out) if out else Path(from_json).parent)
        print(path)
        if do_open:
            open_file(path)
        return 0

    root = git_root()
    meta = gather_pr(pr, repo) if (pr or which("gh")) else None
    if not meta:
        if pr:
            die(f"couldn't load PR {pr} with gh (is `gh auth status` ok?)")
        if not root:
            die("not in a git repo and no PR given")
        print(c("sog xray: no PR found for this branch — xraying local commits vs base instead", "yellow"))
        meta = gather_local(base)
    meta["repo"] = meta.get("repo") or repo_slug()
    label = f"pr{meta['number']}" if meta.get("number") else "local"
    out_dir = Path(out) if out else STATE_DIR / "xray" / f"{repo_slug()}-{label}-{now_ts()}"
    ensure_dir(out_dir)
    log = lambda *a: print(*a, file=sys.stderr)

    same_repo = bool(root) and (not repo or repo.split("/")[-1].lower() == Path(root).name.lower())
    wt = base_sha = head_sha = None
    if same_repo:
        log(c("→ fetching PR head into a temporary worktree…", "dim"))
        wt, base_sha, head_sha = prepare_checkout(meta, root)
    try:
        hal = None
        if same_repo and base_sha and head_sha:
            from halstead import diff_metrics
            rows = diff_metrics(base_sha, head_sha, cwd=root)
            tb, ta = sum(r["volume_before"] for r in rows), sum(r["volume_after"] for r in rows)
            hal = {"summary": {"volume_before": round(tb, 1), "volume_after": round(ta, 1),
                               "volume_delta": round(ta - tb, 1),
                               "volume_delta_pct": round(100 * (ta - tb) / tb, 1) if tb else None},
                   "files": rows}
        issues = linked_issues(meta, repo) if meta["mode"] == "pr" else []
        ver = None
        work_cwd = wt or root or os.getcwd()
        if do_verify:
            from verify import run_pipeline
            files = "\n".join(f.get("path", "") for f in meta.get("files") or [])
            ver = run_pipeline(meta.get("diff") or "", files, f"{meta.get('title')}\n\n{meta.get('body') or ''}",
                               work_cwd, smart=smart, fast=fast, log=log)
        log(c(f"→ analysing with {smart}…", "dim"))
        _, text = run_agent(smart, analysis_prompt(meta, issues, hal, ver), "readonly", work_cwd, label="xray")
        analysis = extract_json(text)
        if not isinstance(analysis, dict):
            analysis = {"tldr": ["Analysis agent did not return structured output.", "See raw report."],
                        "why": truncate(text, 4000)}
        shot_data = screenshots(shots, out_dir)
    finally:
        if wt:
            run(["git", "worktree", "remove", "--force", wt], cwd=root)

    report = {
        "generated_at": iso_now(),
        "models": {"smart": config().get("SOG_SMART") if smart == "smart" else smart,
                   "fast": config().get("SOG_FAST") if fast == "fast" else fast},
        "meta": {**{k: meta.get(k) for k in ("mode", "repo", "number", "title", "url", "author", "state", "isDraft",
                                              "baseRefName", "headRefName", "additions", "deletions", "changedFiles",
                                              "labels", "createdAt")},
                 "files": [f.get("path") for f in meta.get("files") or []]},
        "issues": [{"number": i["number"], "title": i["title"], "url": i.get("url")} for i in issues],
        "analysis": analysis, "verify": ver, "halstead": hal,
        "images": find_images(meta), "shots": shot_data,
    }
    path = render(report, out_dir)
    tl = analysis.get("tldr") or []
    tl = tl if isinstance(tl, list) else [tl]
    print()
    print(c(f"{meta.get('title')}" + (f"  (#{meta['number']})" if meta.get("number") else ""), "bold"))
    for line in tl[:2]:
        print(f"  {line}")
    risk = (analysis.get("impact") or {}).get("risk")
    v = ((ver or {}).get("judgment") or {}).get("verdict")
    print(c(f"  risk: {risk or '?'}   verification: {v or 'skipped'}", "dim"))
    print(f"\n{path}")
    if do_open:
        open_file(path)
    return 0
