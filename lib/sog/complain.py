"""Complaints about agent decisions: catch, store, review, and turn into rules.

Storage: $SOG_HOME/data/complaints/<hostname>.jsonl  (one file per machine so
`sog sync` across machines never conflicts). Append-only; amendments are extra
lines with the same id.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from collections import Counter
from pathlib import Path

from common import (DATA_DIR, HOSTNAME, SOG_HOME, c, config, ensure_dir, git, git_branch,
                    git_root, iso_now, truncate)

COMPLAINT_DIR = DATA_DIR / "complaints"
EXPLICIT = re.compile(r"^\s*(/complain\b|complain\s*:|#complain\b)", re.I)
# (pattern, weight) — weight >= 2 total counts as a confident complaint
SIGNALS = [
    (r"\bwhy (did|would|are|do|have) you\b", 1),
    (r"\bi (told|asked|said to) you\b", 2),
    (r"\b(i|we) (never|didn'?t) (ask|want|say)", 2),
    (r"\bnot what i (asked|wanted|said|meant)\b", 2),
    (r"\byou keep\b", 2),
    (r"\b(again|for the \w+ time)\s*[?!.]*\s*$", 1),
    (r"\b(stop|quit) (\w+ing)\b", 1),
    (r"\b(don'?t|do not|never) (ever )?(do|use|add|touch|change|delete|create|write|run|make|rewrite) ", 1),
    (r"\b(stupid|dumb|idiotic|useless|lazy|ridiculous|nonsense|garbage|terrible|awful)\b", 2),
    (r"\b(wtf|ffs|smh|omfg)\b", 2),
    (r"\bwho (told|asked) you\b", 2),
    (r"\b(undo|revert|roll ?back) (that|this|it|your)\b", 1),
    (r"\bthat'?s (wrong|not right|broken|incorrect)\b", 1),
    (r"\byou (broke|ignored|deleted|removed|forgot|hallucinated|made up)\b", 2),
    (r"\b(over-?engineer|overkill|over-?complicat)", 1),
    (r"\?{2,}|!{2,}", 1),
]


def score(prompt: str) -> tuple[int, list[str]]:
    total, hits = 0, []
    low = prompt.lower()
    for rx, w in SIGNALS:
        m = re.search(rx, low)
        if m:
            total += w
            hits.append(m.group(0).strip())
    return total, hits


def _files() -> list[Path]:
    return sorted(COMPLAINT_DIR.glob("*.jsonl")) if COMPLAINT_DIR.is_dir() else []


def _append(rec: dict):
    ensure_dir(COMPLAINT_DIR)
    with (COMPLAINT_DIR / f"{HOSTNAME}.jsonl").open("a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load_all() -> list[dict]:
    by_id: dict[str, dict] = {}
    order = []
    for f in _files():
        for line in f.read_text().splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            if "amend" in r:
                if r["id"] in by_id:
                    by_id[r["id"]].update(r["amend"])
                continue
            by_id[r["id"]] = r
            order.append(r["id"])
    return [by_id[i] for i in order if not by_id[i].get("deleted")]


def _last_actions(transcript_path: str | None, limit: int = 6) -> list[str]:
    """Best-effort: last tool calls from a Claude/Codex/Cursor JSONL transcript."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return []
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 400_000))
            tail = f.read().decode("utf-8", "replace").splitlines()[1:]
    except Exception:
        return []
    actions = []

    def walk(o):
        if isinstance(o, dict):
            name = o.get("name")
            args = o.get("input", o.get("arguments"))
            if isinstance(name, str) and args is not None and o.get("type") in (None, "tool_use", "function_call"):
                s = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
                actions.append(f"{name}: {truncate(s, 300, 'cut')}")
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for line in tail[-300:]:
        try:
            walk(json.loads(line))
        except Exception:
            continue
    return actions[-limit:]


def record(prompt: str, host: str, trigger: str, matches: list[str], payload: dict | None = None,
           what: str | None = None, cwd: str | None = None) -> dict:
    payload = payload or {}
    cwd = cwd or payload.get("cwd") or os.getcwd()
    root = git_root(cwd)
    rec = {
        "id": uuid.uuid4().hex[:8],
        "ts": iso_now(),
        "machine": HOSTNAME,
        "agent": host,
        "trigger": trigger,
        "matches": matches,
        "prompt": truncate(EXPLICIT.sub("", prompt).strip(), 4000),
        "what": what,
        "repo": Path(root).name if root else None,
        "branch": git_branch(cwd) if root else None,
        "commit": git("rev-parse", "--short", "HEAD", cwd=cwd) if root else None,
        "cwd": cwd,
        "session_id": payload.get("session_id") or payload.get("conversation_id"),
        "transcript": payload.get("transcript_path"),
        "last_actions": _last_actions(payload.get("transcript_path")),
    }
    _append(rec)
    return rec


def maybe_log_from_hook(host: str, payload: dict, prompt: str) -> str | None:
    """Called from the prompt hook. Returns extra context for the agent, or None."""
    if EXPLICIT.search(prompt):
        rec = record(prompt, host, "explicit", [], payload)
        return (f"[sog] The user filed complaint {rec['id']} about a decision you made. "
                f"1) In one sentence, say which decision of yours caused it — no excuses, no apology essay. "
                f"2) Record it: sog complain --amend {rec['id']} --what \"<that sentence>\" "
                f"3) Fix it, then continue.")
    if config().get("SOG_COMPLAIN_DETECT", "1") != "1":
        return None
    s, hits = score(prompt)
    if s >= 2:
        rec = record(prompt, host, "detected", hits, payload)
        return (f"[sog] This message reads as a complaint (logged as {rec['id']}). If it is one, "
                f"say in one sentence which decision of yours caused it and record it with: "
                f"sog complain --amend {rec['id']} --what \"<sentence>\". Then fix it.")
    return None


# ---------------------------------------------------------------- CLI

def cmd_complain(text: str, what: str | None, amend: str | None, agent: str | None):
    if amend:
        _append({"id": amend, "amend": {"what": what or text, "amended_at": iso_now()}})
        print(f"sog: complaint {amend} updated.")
        return
    if not text:
        raise SystemExit("usage: sog complain \"what went wrong\" [--what \"the decision the agent made\"]")
    rec = record(text, agent or os.environ.get("SOG_AGENT", "manual"), "manual", [], what=what)
    print(f"sog: complaint {rec['id']} logged.")


def _since(spec: str | None) -> float:
    if not spec:
        return 0
    from common import parse_duration
    return time.time() - parse_duration(spec)


def _ts(rec) -> float:
    try:
        return time.mktime(time.strptime(rec["ts"][:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return 0


def cmd_list(since: str | None, repo: str | None, as_json: bool, limit: int):
    recs = [r for r in load_all() if _ts(r) >= _since(since) and (not repo or r.get("repo") == repo)]
    recs = recs[-limit:]
    if as_json:
        print(json.dumps(recs, indent=2, ensure_ascii=False))
        return
    if not recs:
        print("No complaints logged yet. Use /complain in any agent, or `sog complain \"...\"`.")
        return
    for r in recs:
        tag = {"explicit": "!", "detected": "?", "manual": "+"}.get(r.get("trigger"), " ")
        print(c(f"[{r['id']}] {r['ts'][:16]} {tag} {r.get('agent')} {r.get('repo') or ''}", "dim"))
        print(f"  {truncate(r['prompt'], 300, 'cut')}")
        if r.get("what"):
            print(c(f"  ↳ decision: {r['what']}", "yellow"))


def cmd_stats():
    recs = load_all()
    print(f"{len(recs)} complaints across {len({r.get('machine') for r in recs})} machine(s)")
    for label, key in (("by agent", "agent"), ("by repo", "repo"), ("by trigger", "trigger")):
        cnt = Counter(r.get(key) or "-" for r in recs)
        print(f"\n{label}:")
        for k, v in cnt.most_common(10):
            print(f"  {v:4d}  {k}")
    words = Counter(m for r in recs for m in r.get("matches", []))
    if words:
        print("\ncommon phrases:")
        for k, v in words.most_common(10):
            print(f"  {v:4d}  {k}")


LEARNED_BEGIN = "<!-- sog:learned:begin -->"
LEARNED_END = "<!-- sog:learned:end -->"


def cmd_distill(apply: bool, since: str | None):
    from agents import run_agent
    recs = [r for r in load_all() if _ts(r) >= _since(since)]
    if not recs:
        print("No complaints to distill.")
        return
    agents_md = SOG_HOME / "AGENTS.md"
    current = agents_md.read_text()
    existing = current.split(LEARNED_BEGIN, 1)[-1].split(LEARNED_END, 1)[0].strip() if LEARNED_BEGIN in current else ""
    lines = []
    for r in recs[-200:]:
        lines.append(f"- [{r['id']}] ({r.get('agent')}, {r.get('repo')}) user said: {truncate(r['prompt'], 500, 'cut')}"
                     + (f"\n  agent's own account of the decision: {r['what']}" if r.get("what") else "")
                     + (f"\n  last actions: {'; '.join(r.get('last_actions') or [])[:600]}" if r.get("last_actions") else ""))
    prompt = f"""You maintain the "Learned rules" section of a global AGENTS.md that every coding agent reads.
Below are complaints the user made about decisions coding agents made. Turn recurring or severe
patterns into short, imperative, testable rules ("Never X", "Before Y, do Z"). Merge with the existing
rules: keep ones still valid, sharpen vague ones, drop duplicates. One line per rule, max 25 rules,
most important first. Do not include complaint ids. Ignore complaints that are one-off typos or not
about agent behaviour.

## Existing learned rules
{existing or '(none)'}

## Complaints
{chr(10).join(lines)}

Reply with ONLY the new markdown bullet list, nothing else."""
    code, out = run_agent("smart", prompt, mode="readonly", label="distill")
    rules = "\n".join(l for l in out.splitlines() if l.strip().startswith(("-", "*"))).strip()
    if not rules:
        raise SystemExit(f"sog: distill got no rules back:\n{out}")
    print(rules)
    if not apply:
        print(c("\n(dry run) re-run with --apply to write these into AGENTS.md", "dim"))
        return
    write_learned(rules)
    return


def write_learned(rules: str):
    agents_md = SOG_HOME / "AGENTS.md"
    current = agents_md.read_text()
    block = f"{LEARNED_BEGIN}\n{rules}\n{LEARNED_END}"
    if LEARNED_BEGIN in current:
        pre, rest = current.split(LEARNED_BEGIN, 1)
        post = rest.split(LEARNED_END, 1)[1] if LEARNED_END in rest else ""
        current = pre + block + post
    else:
        current = current.rstrip() + "\n\n## Learned rules (from your complaints)\n" + block + "\n"
    agents_md.write_text(current)
    print(c(f"\nWrote {agents_md}. Run `sog install` to refresh copies, `sog sync` to share.", "green"))
