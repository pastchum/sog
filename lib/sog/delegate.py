"""Launch other agents as plain CLI processes instead of built-in subagents.

The caller decides exactly what context the worker gets (files, line ranges,
diff), which model runs it, and whether it may write. Only the worker's final
answer comes back, so the caller's context stays small.
"""
from __future__ import annotations

import glob
import os
import sys
from pathlib import Path

from agents import run_agent, run_many
from common import c, die, git, git_root, merge_base, truncate

WORKER_RULES = {
    "readonly": "Do NOT modify any files. Read, search and run read-only commands only.",
    "exec": "You may run commands (tests, builds, scripts) but do NOT edit any files.",
    "write": "You may edit files, but only what the task needs. List every file you changed at the end.",
}

EXPLORE_STYLE = ("Answer the question by exploring the repository. Be concrete: cite file paths with line "
                 "numbers (path:line). Lead with the direct answer, then the evidence. Max ~300 words. "
                 "No preamble, no suggestions beyond what was asked.")


def _read_ctx(spec: str) -> list[tuple[str, str]]:
    """'path', 'path:10-80', or a glob -> [(label, text)]"""
    path, rng = spec, None
    if ":" in spec and not os.path.exists(spec):
        path, rng = spec.rsplit(":", 1)
    files = sorted(glob.glob(path, recursive=True)) or [path]
    out = []
    for f in files:
        p = Path(f)
        if not p.is_file():
            die(f"context file not found: {f}")
        lines = p.read_text(errors="replace").splitlines()
        if rng:
            a, _, b = rng.partition("-")
            lo, hi = max(1, int(a)), int(b or a)
            lines, label = lines[lo - 1:hi], f"{f}:{lo}-{hi}"
            start = lo
        else:
            label, start = f, 1
        numbered = "\n".join(f"{i:>5}  {l}" for i, l in enumerate(lines, start))
        out.append((label, numbered))
    return out


def build_brief(task: str, mode: str, ctx: list[str], with_diff: bool, base: str | None,
                style: str | None = None, extra: str | None = None) -> str:
    parts = ["# Task", task.strip(), "", "# Rules",
             "- You are a worker launched by another coding agent. Your final message is returned verbatim to it.",
             f"- {WORKER_RULES[mode]}",
             "- Do not spawn subagents or other agents.",
             "- If something blocks you, say exactly what and stop; don't guess.",
             "- Check `sog scripts` for an existing helper before writing a throwaway script."]
    if style:
        parts += ["", "# Answer format", style]
    root = git_root()
    if root:
        parts += ["", "# Repo", f"root: {root}  branch: {git('rev-parse', '--abbrev-ref', 'HEAD')}  "
                                f"head: {git('rev-parse', '--short', 'HEAD')}"]
    if ctx:
        parts += ["", "# Context files (provided by the caller — trust these over guesses)"]
        for spec in ctx:
            for label, text in _read_ctx(spec):
                parts += [f"## {label}", "```", truncate(text, 80_000), "```"]
    if with_diff and root:
        mb = merge_base(base)
        diff = git("diff", mb)
        untracked = git("ls-files", "--others", "--exclude-standard")
        parts += ["", f"# Current changes (git diff {mb[:10]}…working tree)", "```diff", truncate(diff, 120_000), "```"]
        if untracked:
            parts += ["Untracked files:", untracked]
    if extra:
        parts += ["", extra]
    return "\n".join(parts) + "\n"


def cmd_agent(task: str, role: str, mode: str, ctx: list[str], diff: bool, base: str | None,
              out: str | None) -> int:
    if task == "-":
        task = sys.stdin.read()
    brief = build_brief(task, mode, ctx, diff, base)
    code, text = run_agent(role, brief, mode=mode, label=role.replace(":", "_"))
    if out:
        Path(out).write_text(text + "\n")
        print(f"sog: wrote {out}")
    else:
        print(text)
    return code


def cmd_explore(question: str, role: str, ctx: list[str], diff: bool) -> int:
    brief = build_brief(question, "readonly", ctx, diff, None, style=EXPLORE_STYLE)
    code, text = run_agent(role, brief, mode="readonly", label="explore")
    print(text)
    return code


def cmd_fanout(questions: list[str], role: str, ctx: list[str], mode: str) -> int:
    if len(questions) == 1 and questions[0] == "-":
        questions = [q.strip() for q in sys.stdin.read().split("\n---\n") if q.strip()]
    jobs = [{"spec": role, "mode": mode, "label": f"fanout{i}",
             "prompt": build_brief(q, mode, ctx, False, None, style=EXPLORE_STYLE if mode == "readonly" else None)}
            for i, q in enumerate(questions, 1)]
    results = run_many(jobs)
    worst = 0
    for i, (q, (code, text)) in enumerate(zip(questions, results), 1):
        print(c(f"\n=== [{i}/{len(questions)}] {truncate(q, 120, 'cut').strip()}", "bold"))
        print(text)
        worst = max(worst, code)
    return worst
