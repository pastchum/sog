"""Director/worker verification.

1. SMART agent (the director) reads the change and writes a short list of small,
   concrete checks that a weak model can carry out mechanically.
2. FAST agents (the workers) each run one check in parallel and report
   pass/fail/unclear with evidence. They may run commands but not edit.
3. SMART agent judges the evidence and writes the verdict.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from agents import run_agent, run_many
from common import (STATE_DIR, c, cfg_int, ensure_dir, extract_json, git, git_root, merge_base,
                    now_ts, repo_slug, truncate)


def test_hints(cwd: str) -> str:
    root = Path(cwd)
    hints = []
    pj = root / "package.json"
    if pj.is_file():
        try:
            scripts = json.loads(pj.read_text()).get("scripts", {})
            hints.append("package.json scripts: " + ", ".join(f"{k}=`{v}`" for k, v in list(scripts.items())[:15]))
        except Exception:
            pass
    for f, h in (("pyproject.toml", "python project (pytest likely)"), ("pytest.ini", "pytest"),
                 ("go.mod", "go test ./..."), ("Cargo.toml", "cargo test"), ("Makefile", "Makefile present"),
                 ("justfile", "justfile present"), ("Gemfile", "ruby (rspec/minitest)"),
                 ("pom.xml", "maven (mvn test)"), ("build.gradle", "gradle test")):
        if (root / f).exists():
            hints.append(h)
    if (root / "Makefile").is_file():
        targets = [l.split(":")[0] for l in (root / "Makefile").read_text(errors="replace").splitlines()
                   if l and l[0].isalpha() and ":" in l and "=" not in l.split(":")[0]]
        hints.append("make targets: " + ", ".join(targets[:20]))
    return "\n".join(hints) or "(no test tooling detected)"


# diffs up to this size go inline; bigger ones are written to a file the director greps
DIFF_INLINE = 30_000


HUNK_RX = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@ ?(.*)$")


def hunk_index(diff: str) -> str:
    """One line per hunk: file, @@ range, enclosing symbol, +/- counts.

    Hunk bodies are consumed by the line counts in their @@ header, so content lines that
    happen to start with '--- ' or '+++ ' (SQL comments, markdown rules) are never taken for headers.
    """
    out, cur, old_left, new_left = [], "", 0, 0
    entry = None
    for line in diff.splitlines():
        if old_left > 0 or new_left > 0:          # inside a hunk body
            tag = line[:1]
            if tag == "+":
                new_left -= 1; entry[2] += 1
            elif tag == "-":
                old_left -= 1; entry[3] += 1
            elif tag == "\\":                     # "\ No newline at end of file"
                pass
            else:
                old_left -= 1; new_left -= 1
            continue
        if line.startswith("diff --git "):
            m = re.match(r"diff --git a/(.+?) b/(.+)$", line)
            cur = m.group(2) if m else line[11:]
        elif line.startswith("+++ ") and line[4:] != "/dev/null":
            cur = line[6:] if line.startswith("+++ b/") else line[4:]
        elif line.startswith("--- ") and line[4:] != "/dev/null" and not cur:
            cur = line[6:] if line.startswith("--- a/") else line[4:]
        elif line.startswith("+++ /dev/null"):
            cur = cur + " (deleted)" if cur and not cur.endswith("(deleted)") else cur
        else:
            m = HUNK_RX.match(line)
            if m:
                old_left = int(m.group(1)) if m.group(1) is not None else 1
                new_left = int(m.group(2)) if m.group(2) is not None else 1
                rng = line.split("@@")[1].strip()
                entry = [cur, f"{rng} {m.group(3).strip()[:60]}".strip(), 0, 0]
                out.append(entry)
    rows = [f"{f}  {h}  (+{p}/-{m})" for f, h, p, m in out]
    return "\n".join(rows[:300]) + (f"\n… {len(rows) - 300} more hunks" if len(rows) > 300 else "")


def diff_section(diff: str, diff_path: str | None) -> str:
    if len(diff) <= DIFF_INLINE or not diff_path:
        return f"Diff:\n```diff\n{truncate(diff, 150_000)}\n```"
    return (f"The diff is {len(diff):,} chars, so it is NOT inline. Full diff: {diff_path}\n"
            f"Do not read that file whole. Use the hunk index below to pick what matters, then grep or read "
            f"only those parts of the diff file (or the changed files themselves) with line ranges.\n\n"
            f"Hunk index (file  @@ range  enclosing symbol  (+added/-removed)):\n{hunk_index(diff)}")


def plan_prompt(diff: str, files: str, task: str, hints: str, n: int, diff_path: str | None = None) -> str:
    return f"""You are the verification director. Another agent made the change below. Your job is NOT
to review style. Design at most {n} small, concrete checks that will catch real breakage. Each check
will be handed to a separate, much weaker model that can run shell commands and read files but cannot
edit, and will follow your instructions literally. So each check must be:
- self-contained (the worker sees only that check, not the diff),
- mechanical: exact commands to run and exactly what output means pass or fail,
- quick (under ~5 minutes), no network, no secrets, no file edits (temp files under /tmp are fine).
Cover, in this order of priority: (1) the change actually does what it claims, (2) regressions in
callers/consumers of changed code (name the call sites), (3) the existing test suite for the touched
area, (4) edge cases the author likely missed. Skip anything a linter would catch.

What the change was supposed to do: {task or '(not stated; infer from the diff)'}

Repo tooling:
{hints}

Changed files:
{files}

{diff_section(diff, diff_path)}

Reply with ONLY JSON:
{{"checks": [{{"id": "c1", "title": "short", "kind": "behaviour|regression|test|edge",
  "steps": "exact numbered instructions", "command": "main command to run, if any",
  "files": ["paths the worker should read"], "pass_if": "observable condition", "fail_if": "observable condition"}}]}}"""


def worker_prompt(check: dict) -> str:
    return f"""You are a verification worker. Carry out this ONE check exactly as written. Do not edit any
files. Do not fix anything. Do not broaden the check. If a command fails to run for an unrelated reason
(missing dependency, wrong path), try once to find the right invocation, then report "unclear".

Check {check.get('id')}: {check.get('title')}
Steps:
{check.get('steps')}
Main command: {check.get('command') or '(none)'}
Files to read: {', '.join(check.get('files') or []) or '(none)'}
PASS if: {check.get('pass_if')}
FAIL if: {check.get('fail_if')}

Reply with ONLY JSON:
{{"id": "{check.get('id')}", "status": "pass|fail|unclear",
  "evidence": "the commands you ran and the key output lines (max 15 lines)",
  "notes": "one sentence"}}"""


def judge_prompt(task: str, plan: list, results: list) -> str:
    return f"""You directed verification of a code change. Workers (weak models) ran your checks.
Judge their evidence critically — a worker may claim pass without real evidence; treat that as unclear.
Change intent: {task or '(not stated)'}

Checks:
{json.dumps(plan, indent=1)[:40_000]}

Worker results:
{json.dumps(results, indent=1)[:60_000]}

Reply with ONLY JSON:
{{"verdict": "pass|fail|needs_attention", "summary": "2-3 sentences",
  "failures": [{{"id": "c1", "why_it_matters": "...", "suggested_fix": "..."}}],
  "unclear": [{{"id": "c2", "what_to_do": "..."}}],
  "gaps": ["important things nobody verified"]}}"""


def run_pipeline(diff: str, files: str, task: str, cwd: str, n: int | None = None,
                 smart: str = "smart", fast: str = "fast", judge: bool = True, log=print,
                 out_dir: Path | None = None) -> dict:
    n = n or cfg_int("SOG_VERIFY_CHECKS", 6)
    out_dir = ensure_dir(out_dir or STATE_DIR / "verify" / f"{repo_slug(cwd)}-{now_ts()}")
    diff_path = out_dir / "change.diff"
    diff_path.write_text(diff)
    big = len(diff) > DIFF_INLINE
    log(c(f"→ director ({smart}) planning up to {n} checks"
          + (f" (diff {len(diff) // 1000}k chars → hunk index + {diff_path.name})" if big else "") + "…", "dim"))
    _, out = run_agent(smart, plan_prompt(diff, files, task, test_hints(cwd), n, str(diff_path)), "readonly", cwd,
                       label="verify-plan", read_dir=str(out_dir) if big else None)
    plan = (extract_json(out) or {}).get("checks") if isinstance(extract_json(out), dict) else None
    if not plan:
        return {"error": "director returned no checks", "raw": out[:4000], "checks": [], "results": []}
    plan = plan[:n]
    log(c(f"→ {len(plan)} workers ({fast}) running checks in parallel…", "dim"))
    jobs = [{"spec": fast, "prompt": worker_prompt(ch), "mode": "exec", "cwd": cwd, "label": f"verify-{ch.get('id')}"}
            for ch in plan]
    results = []
    for ch, (code, text) in zip(plan, run_many(jobs)):
        r = extract_json(text)
        if not isinstance(r, dict) or r.get("status") not in ("pass", "fail", "unclear"):
            r = {"id": ch.get("id"), "status": "unclear", "evidence": truncate(text, 1500, "cut"),
                 "notes": f"worker output was not valid JSON (exit {code})"}
        r["id"] = ch.get("id")
        results.append(r)
        mark = {"pass": c("PASS", "green"), "fail": c("FAIL", "red")}.get(r["status"], c("????", "yellow"))
        log(f"  {mark} {ch.get('id')} {ch.get('title')}")
    verdict = None
    if judge:
        log(c(f"→ director ({smart}) judging evidence…", "dim"))
        _, jout = run_agent(smart, judge_prompt(task, plan, results), "readonly", cwd, label="verify-judge")
        verdict = extract_json(jout) if isinstance(extract_json(jout), dict) else {"verdict": "needs_attention",
                                                                                  "summary": jout[:1500]}
    else:
        st = {r["status"] for r in results}
        verdict = {"verdict": "fail" if "fail" in st else ("needs_attention" if "unclear" in st else "pass"),
                   "summary": "No judge pass (--no-judge)."}
    return {"checks": plan, "results": results, "judgment": verdict}


def to_markdown(rep: dict, title: str) -> str:
    j = rep.get("judgment") or {}
    lines = [f"# Verification: {title}", "", f"**Verdict: {j.get('verdict', 'error')}** — {j.get('summary', rep.get('error', ''))}", ""]
    res = {r["id"]: r for r in rep.get("results", [])}
    lines += ["| id | check | status | evidence |", "|---|---|---|---|"]
    for ch in rep.get("checks", []):
        r = res.get(ch.get("id"), {})
        ev = (r.get("evidence") or "").replace("\n", "<br>").replace("|", "\\|")[:400]
        lines.append(f"| {ch.get('id')} | {ch.get('title')} | {r.get('status', '-')} | {ev} |")
    for key, head in (("failures", "Failures"), ("unclear", "Unclear"), ("gaps", "Not verified")):
        if j.get(key):
            lines += ["", f"## {head}"]
            for it in j[key]:
                lines.append(f"- {json.dumps(it, ensure_ascii=False) if isinstance(it, dict) else it}")
    return "\n".join(lines) + "\n"


def cmd_verify(base: str | None, staged: bool, task: str, n: int | None, smart: str, fast: str,
               judge: bool, as_json: bool) -> int:
    root = git_root()
    if not root:
        raise SystemExit("sog verify: not in a git repo")
    started = int(time.time())
    if staged:
        diff, files, label = git("diff", "--cached"), git("diff", "--cached", "--stat"), "staged changes"
    else:
        mb = merge_base(base)
        diff, files, label = git("diff", mb), git("diff", "--stat", mb), f"changes since {mb[:10]}"
        untracked = git("ls-files", "--others", "--exclude-standard")
        if untracked:
            files += "\nuntracked:\n" + untracked
            for f in untracked.splitlines()[:30]:
                p = Path(root) / f
                if p.is_file() and p.stat().st_size < 50_000:
                    diff += f"\n--- /dev/null\n+++ b/{f}\n" + "\n".join("+" + l for l in p.read_text(errors="replace").splitlines())
    if not diff.strip():
        print("sog verify: no changes to verify.")
        return 0
    log = (lambda *a: print(*a, file=sys.stderr)) if as_json else print
    out = ensure_dir(STATE_DIR / "verify" / f"{repo_slug()}-{now_ts()}")
    rep = run_pipeline(diff, files, task, root, n, smart, fast, judge, log, out_dir=out)
    (out / "report.json").write_text(json.dumps(rep, indent=2))
    md = to_markdown(rep, label)
    (out / "report.md").write_text(md)
    if not rep.get("error"):
        # read by hooks/require-verify.sh; mtime = when the diff was taken, so edits made mid-run don't count
        marker = out / "verified_repo"
        marker.write_text(root + "\n")
        os.utime(marker, (started, started))
    if as_json:
        print(json.dumps(rep, indent=2))
    else:
        print("\n" + md)
        print(c(f"saved: {out}/report.md", "dim"))
    v = (rep.get("judgment") or {}).get("verdict")
    return 0 if v == "pass" else (1 if v == "fail" or rep.get("error") else 3)
