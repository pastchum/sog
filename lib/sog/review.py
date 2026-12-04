"""Session reviews: after a session ends, measure how it went and have a reviewer
model say what would have made it cheaper and better.

    sog review [SESSION] [--host claude|codex] [--last] [--no-llm] [--force]
    sog review --hook claude          (SessionEnd hook: reviews in the background)
    sog reviews [list|stats|distill [--apply]] [--since 7d] [--sessions]

Two layers:
1. Metrics, computed from the transcript with no model call: tokens, cache hit
   rate, peak context, compactions, oversized tool output, repeated reads,
   failed and retried calls, serial vs parallel tool calls, delegation,
   built-in subagents, verify, script registry use, user corrections.
2. A reviewer model (SOG_REVIEWER, default: smart role) gets the metrics, the
   flags and a compressed timeline, never the raw transcript, and returns
   concrete findings with a "do this instead" and candidate AGENTS.md rules.

Full reviews: $STATE/reviews/<host>-<id>.{json,md} (local).
One summary line per review: $SOG_HOME/data/reviews/<machine>.jsonl (synced).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from common import (DATA_DIR, HOSTNAME, STATE_DIR, c, cfg_int, config, die, ensure_dir, eprint,
                    extract_json, iso_now, truncate)

HOME = Path.home()
REVIEW_DIR = STATE_DIR / "reviews"
SUMMARY_DIR = DATA_DIR / "reviews"

BIG_OUTPUT = 20_000          # chars of tool output that count as "oversized"
DIGEST_LIMIT = 55_000        # keep the reviewer brief under agents.INLINE_LIMIT
READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead", "WebFetch", "WebSearch", "ToolSearch"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"}
SUBAGENT_TOOLS = {"Task", "Agent"}
SHELL_TOOLS = {"Bash", "shell", "exec_command", "exec", "local_shell", "container.exec", "run_terminal_cmd"}

# how a transcript started by sog itself (a worker, reviewer, verify planner…) begins. Newer sog tags every
# worker prompt with agents.WORKER_TAG; the phrases catch transcripts from before the tag existed.
WORKER_MARKERS = ("[sog-worker]", "You are a worker launched by another coding agent",
                  "Your full brief is in the file", "You are the verification director",
                  "You are a verification worker", "You directed verification of a code change",
                  "You are reviewing one finished coding-agent session",
                  'You maintain the "Learned rules" section', "You turn many coding-agent session reviews")

SYSTEM_PREFIXES = ("<system-reminder>", "<command-", "<local-command", "<environment_context>",
                   "<system_instruction>", "<user_instructions>", "<permissions", "# AGENTS.md",
                   "[Request interrupted", "Caveat:", "<task-notification>", "<turn_aborted>")


# ================================================================ finding sessions

def claude_sessions() -> list[Path]:
    root = HOME / ".claude" / "projects"
    if not root.is_dir():
        return []
    return [p for p in root.glob("*/*.jsonl")]


def codex_sessions() -> list[Path]:
    root = Path(os.environ.get("CODEX_HOME") or HOME / ".codex") / "sessions"
    return list(root.glob("**/rollout-*.jsonl")) if root.is_dir() else []


def all_sessions(host: str | None = None) -> list[tuple[str, Path]]:
    out = []
    if host in (None, "claude"):
        out += [("claude", p) for p in claude_sessions()]
    if host in (None, "codex"):
        out += [("codex", p) for p in codex_sessions()]
    return sorted(out, key=lambda hp: hp[1].stat().st_mtime, reverse=True)


def find_session(spec: str | None, host: str | None) -> tuple[str, Path]:
    if spec and Path(spec).expanduser().is_file():
        p = Path(spec).expanduser()
        return ("codex" if "rollout-" in p.name or "/.codex/" in str(p) else "claude"), p
    sessions = all_sessions(host)
    if not sessions:
        die("no session transcripts found (looked in ~/.claude/projects and ~/.codex/sessions)")
    if not spec:
        # most recent session other than the one we are being run from
        me = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("CODEX_SESSION_ID") or ""
        for h, p in sessions:
            if me and me in p.name:
                continue
            try:
                if is_worker(parse(h, p)):
                    continue
            except Exception:
                continue
            return h, p
        die("no non-worker session found")
    for h, p in sessions:
        if spec in p.name:
            return h, p
    die(f"no session matching '{spec}'")


# ================================================================ parsing

def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict):
                parts.append(b.get("text") or b.get("content") if isinstance(b.get("text") or b.get("content"), str)
                             else _text_of(b.get("content")) if b.get("content") else "")
            elif isinstance(b, str):
                parts.append(b)
        return "\n".join(p for p in parts if p)
    return ""


def _clean_prompt(text: str) -> str:
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S).strip()
    if not text or text.startswith(SYSTEM_PREFIXES):
        return ""
    return text


def _short(obj, n=240) -> str:
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    s = re.sub(r"\s+", " ", s)
    return s[:n] + ("…" if len(s) > n else "")


class Session:
    def __init__(self, host: str, path: Path):
        self.host, self.path = host, path
        self.id = path.stem.replace("rollout-", "")
        self.cwd = self.branch = ""
        self.models: Counter = Counter()
        self.start = self.end = ""
        self.prompts: list[dict] = []      # {i, text}
        self.calls: list[dict] = []        # {i, name, input, cmd, target, kind, out_chars, error, batch, step}
        self.steps: list[dict] = []        # timeline: {kind: prompt|say|call, ...}
        self.usage: list[dict] = []        # per model call: input, cache_read, cache_write, output
        self.compactions = 0
        self.sidechain_msgs = 0
        self.subagent_files = 0
        self.lines = 0


def is_worker(s: "Session") -> bool:
    """True when sog launched this session as a worker; those are reviewed as part of their parent, not alone."""
    first = s.prompts[0]["text"][:400] if s.prompts else ""
    return any(m in first for m in WORKER_MARKERS)


def parse(host: str, path: Path) -> Session:
    s = Session(host, path)
    (_parse_claude if host == "claude" else _parse_codex)(s)
    for call in s.calls:
        _classify(call)
    return s


def _parse_claude(s: Session):
    usage_by_msg: dict[str, dict] = {}
    by_tool_id: dict[str, dict] = {}
    batch_of_msg: dict[str, int] = {}
    with s.path.open(errors="replace") as f:
        for line in f:
            s.lines += 1
            try:
                r = json.loads(line)
            except Exception:
                continue
            ts = r.get("timestamp") or ""
            if ts:
                s.start = s.start or ts
                s.end = ts
            s.cwd = s.cwd or r.get("cwd") or ""
            s.branch = r.get("gitBranch") or s.branch
            if r.get("type") == "system" and "compact" in str(r.get("subtype", "")):
                s.compactions += 1
            if r.get("isCompactSummary"):
                s.compactions += 1
            msg = r.get("message")
            if not isinstance(msg, dict):
                continue
            if r.get("isSidechain"):
                s.sidechain_msgs += 1
                continue
            content = msg.get("content")
            if r.get("type") == "user":
                if isinstance(content, list):
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            call = by_tool_id.get(b.get("tool_use_id"))
                            if call is not None:
                                out = _text_of(b.get("content"))
                                call["out_chars"] = len(out)
                                call["error"] = bool(b.get("is_error")) or out.startswith(("Error", "<tool_use_error>"))
                                call["out_head"] = _short(out, 200)
                if r.get("isMeta"):
                    continue
                text = _clean_prompt(_text_of([b for b in content if isinstance(b, dict) and b.get("type") == "text"])
                                     if isinstance(content, list) else _text_of(content))
                if text:
                    p = {"i": len(s.prompts) + 1, "text": text}
                    s.prompts.append(p)
                    s.steps.append({"kind": "prompt", **p})
            elif r.get("type") == "assistant":
                mid = msg.get("id") or r.get("requestId") or r.get("uuid")
                if msg.get("model") and msg["model"] != "<synthetic>":
                    s.models[msg["model"]] += 0  # counted below per unique message
                u = msg.get("usage") or {}
                if u:
                    usage_by_msg[mid] = {"input": u.get("input_tokens", 0) or 0,
                                         "cache_read": u.get("cache_read_input_tokens", 0) or 0,
                                         "cache_write": u.get("cache_creation_input_tokens", 0) or 0,
                                         "output": u.get("output_tokens", 0) or 0,
                                         "model": msg.get("model", "")}
                if mid not in batch_of_msg:
                    batch_of_msg[mid] = len(batch_of_msg) + 1
                for b in content if isinstance(content, list) else []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text" and b.get("text", "").strip():
                        s.steps.append({"kind": "say", "text": b["text"]})
                    elif b.get("type") == "tool_use":
                        call = {"i": len(s.calls) + 1, "name": b.get("name", "?"), "input": b.get("input") or {},
                                "batch": batch_of_msg[mid], "out_chars": 0, "error": False}
                        by_tool_id[b.get("id")] = call
                        s.calls.append(call)
                        s.steps.append({"kind": "call", "call": call})
    s.usage = list(usage_by_msg.values())
    for u in s.usage:
        if u["model"] and u["model"] != "<synthetic>":
            s.models[u["model"]] += 1
    sub = s.path.with_suffix("") / "subagents"
    s.subagent_files = len(list(sub.glob("*.jsonl"))) if sub.is_dir() else 0


def _parse_codex(s: Session):
    by_call: dict[str, dict] = {}
    last_total = None
    batch = 0
    last_kind = None
    with s.path.open(errors="replace") as f:
        for line in f:
            s.lines += 1
            try:
                r = json.loads(line)
            except Exception:
                continue
            ts = r.get("timestamp") or ""
            if ts:
                s.start = s.start or ts
                s.end = ts
            t, p = r.get("type"), r.get("payload") if isinstance(r.get("payload"), dict) else {}
            if t == "session_meta":
                s.cwd = p.get("cwd") or s.cwd
                s.id = p.get("id") or s.id
                s.branch = (p.get("git") or {}).get("branch") or s.branch
            elif t == "turn_context":
                s.cwd = p.get("cwd") or s.cwd
                if p.get("model"):
                    s.models[p["model"]] += 0
            elif t == "compacted":
                s.compactions += 1
            elif t == "event_msg" and p.get("type") == "token_count":
                info = p.get("info") or {}
                last = info.get("last_token_usage") or {}
                if last:
                    cached = last.get("cached_input_tokens", 0) or 0
                    s.usage.append({"input": max(0, (last.get("input_tokens", 0) or 0) - cached),
                                    "cache_read": cached,
                                    "cache_write": last.get("cache_write_input_tokens", 0) or 0,
                                    "output": last.get("output_tokens", 0) or 0, "model": ""})
                last_total = info.get("total_token_usage") or last_total
            elif t == "response_item":
                pt = p.get("type")
                if pt == "message" and p.get("role") == "user":
                    text = _clean_prompt(_text_of(p.get("content")))
                    if text:
                        pr = {"i": len(s.prompts) + 1, "text": text}
                        s.prompts.append(pr)
                        s.steps.append({"kind": "prompt", **pr})
                    last_kind = "prompt"
                elif pt == "message" and p.get("role") == "assistant":
                    text = _text_of(p.get("content"))
                    if text.strip():
                        s.steps.append({"kind": "say", "text": text})
                    last_kind = "say"
                elif pt in ("function_call", "custom_tool_call", "local_shell_call"):
                    if last_kind != "call":
                        batch += 1
                    last_kind = "call"
                    raw = p.get("arguments") or p.get("input") or p.get("action") or {}
                    try:
                        inp = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("{") else raw
                    except Exception:
                        inp = raw
                    call = {"i": len(s.calls) + 1, "name": p.get("name") or pt, "input": inp,
                            "batch": batch, "out_chars": 0, "error": False}
                    by_call[p.get("call_id")] = call
                    s.calls.append(call)
                    s.steps.append({"kind": "call", "call": call})
                elif pt in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
                    call = by_call.get(p.get("call_id"))
                    if call is not None:
                        out = p.get("output")
                        out = _text_of(out) if not isinstance(out, str) else out
                        call["out_chars"] = len(out)
                        call["error"] = bool(re.search(r"(exit code|Exit code|exited with code)[:\s]+[1-9]|"
                                                       r"Process exited with code [1-9]|\berror\b:", out[:600]))
                        call["out_head"] = _short(out, 200)
                elif pt == "reasoning":
                    last_kind = "reasoning" if last_kind != "call" else last_kind
    # codex token_count is per model call; if absent, fall back to the running total
    if not s.usage and last_total:
        cached = last_total.get("cached_input_tokens", 0) or 0
        s.usage = [{"input": (last_total.get("input_tokens", 0) or 0) - cached, "cache_read": cached,
                    "cache_write": 0, "output": last_total.get("output_tokens", 0) or 0, "model": ""}]
    for m in list(s.models):
        s.models[m] = len(s.usage)


# ================================================================ classifying calls

READ_CMD = re.compile(r"^\s*(cat|bat|head|tail|less|nl|sed\s+-n\s+\S+|awk\s+'[^']*')\s+(?:-\S+\s+)*([^\s|;&<>]+)")
SEARCH_CMD = re.compile(r"^\s*(grep|rg|ag|find|fd|ls|tree|git\s+(grep|log|show|ls-files))\b")
# inline programs fed to an interpreter (python3 - <<EOF, python -c, node -e)
ADHOC_SCRIPT = re.compile(r"\b(python3?|node|ruby|perl|bun|deno)\s+(-\w+\s+)*(-\s*<<|-[ce]\s)")
FILE_WRITE = re.compile(r"write_text\(|open\([^)]*['\"][wa]['\"]|writeFileSync|\bcat\s*>>?\s*[\w./~-]+\s*<<")


def _shell_cmd(call: dict) -> str:
    inp = call["input"]
    if isinstance(inp, dict):
        cmd = inp.get("command") or inp.get("cmd")
        if isinstance(cmd, list):
            cmd = cmd[2] if len(cmd) >= 3 and cmd[1] in ("-c", "-lc") else " ".join(map(str, cmd))
        if isinstance(cmd, str):
            return cmd
    if isinstance(inp, str) and call["name"] == "exec":     # codex code-mode: JS calling tools.exec_command
        cmds = re.findall(r"cmd\s*:\s*(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|`[^`]*`)", inp)
        return " ;; ".join(x[1:-1] for x in cmds) if cmds else inp
    return ""


def _classify(call: dict):
    name, inp = call["name"], call["input"]
    call["target"] = ""
    if isinstance(inp, dict):
        for k in ("file_path", "path", "notebook_path", "pattern", "url", "query"):
            if isinstance(inp.get(k), str):
                call["target"] = inp[k]
                break
    cmd = _shell_cmd(call) if name in SHELL_TOOLS or name == "exec" else ""
    call["cmd"] = cmd
    if name in SUBAGENT_TOOLS:
        kind = "subagent"
    elif name in EDIT_TOOLS:
        kind = "edit"
    elif name in READ_TOOLS:
        kind = "read" if name in ("Read", "NotebookRead") else "search"
    elif cmd:
        first = cmd.strip()
        if re.search(r"(^|[;&|]\s*)(\S*/)?sog\s+(explore|fanout|agent)\b", first):
            kind = "delegate"
        elif re.search(r"(^|[;&|]\s*)(\S*/)?sog\s+verify\b", first):
            kind = "verify"
        elif re.search(r"(^|[;&|]\s*)(\S*/)?sog\s+(scripts|ls|run)\b", first):
            kind = "registry"
        elif FILE_WRITE.search(first):
            kind = "edit"
        elif ADHOC_SCRIPT.search(first):
            kind = "adhoc-script"
        elif READ_CMD.match(first) and "|" not in first.split("\n")[0][:200].replace("||", ""):
            kind = "read"
            call["target"] = READ_CMD.match(first).group(2)
        elif SEARCH_CMD.match(first):
            kind = "search"
        elif re.search(r"\b(apply_patch|sed\s+-i|perl\s+-pi)\b|>\s*[\w./-]+\.(py|ts|tsx|js|go|rs|md|json)\b", first):
            kind = "edit"
        elif re.search(r"\b(pytest|jest|vitest|go\s+test|cargo\s+test|npm\s+(run\s+)?test|pnpm\s+test|bun\s+test|"
                       r"tsc|eslint|ruff|mypy|make\s+test)\b", first):
            kind = "test"
        else:
            kind = "shell"
    else:
        kind = "other"
    call["kind"] = kind


# ================================================================ metrics + flags

def metrics(s: Session) -> dict:
    u = s.usage
    tot = {k: sum(x[k] for x in u) for k in ("input", "cache_read", "cache_write", "output")}
    prompt_side = tot["input"] + tot["cache_read"] + tot["cache_write"]
    peak = max((x["input"] + x["cache_read"] + x["cache_write"] for x in u), default=0)
    kinds = Counter(c["kind"] for c in s.calls)
    names = Counter(c["name"] for c in s.calls)
    batches = Counter(c["batch"] for c in s.calls)
    parallel_batches = sum(1 for n in batches.values() if n > 1)
    big = [c for c in s.calls if c["out_chars"] >= BIG_OUTPUT]
    reads = Counter(_norm_path(c["target"], s.cwd) for c in s.calls if c["kind"] == "read" and c["target"])
    rereads = {p: n for p, n in reads.items() if n >= 3}
    errors = [c for c in s.calls if c["error"]]
    retries = _retries(s.calls)
    serial = _serial_runs(s.calls)
    from complain import score
    corrections = [p for p in s.prompts if score(p["text"])[0] >= 2]
    dur = _secs(s.start, s.end)
    return {
        "host": s.host, "session": s.id, "cwd": s.cwd, "branch": s.branch,
        "models": dict(s.models), "start": s.start, "end": s.end, "duration_min": round(dur / 60, 1) if dur else None,
        "prompts": len(s.prompts), "model_calls": len(u), "tool_calls": len(s.calls),
        "tokens": {**tot, "prompt_side": prompt_side,
                   # input-token equivalents at Anthropic-style cache pricing (write 1.25x, read 0.1x)
                   "billable_equiv_input": round(tot["input"] + 1.25 * tot["cache_write"] + 0.1 * tot["cache_read"])},
        "cache_hit_rate": round(tot["cache_read"] / prompt_side, 3) if prompt_side else None,
        "peak_context": peak, "avg_context": round(prompt_side / len(u)) if u else 0,
        "compactions": s.compactions,
        "tool_output_chars": sum(c["out_chars"] for c in s.calls),
        "big_outputs": [{"call": c["i"], "name": c["name"], "chars": c["out_chars"],
                         "what": _short(c["cmd"] or c["target"] or c["input"], 120)} for c in big],
        "rereads": rereads,
        "errors": len(errors), "error_rate": round(len(errors) / len(s.calls), 3) if s.calls else 0,
        "retry_chains": retries,
        "parallel_batches": parallel_batches,
        "serial_readonly_runs": serial,
        "kinds": dict(kinds), "tools": dict(names.most_common(15)),
        "builtin_subagents": kinds.get("subagent", 0), "sidechain_msgs": s.sidechain_msgs,
        "subagent_transcripts": s.subagent_files,
        "sog_delegations": kinds.get("delegate", 0), "sog_verify": kinds.get("verify", 0),
        "registry_checks": kinds.get("registry", 0), "adhoc_scripts": kinds.get("adhoc-script", 0),
        "edits": kinds.get("edit", 0), "tests": kinds.get("test", 0),
        "corrections": [{"prompt": p["i"], "text": _short(p["text"], 200)} for p in corrections],
        "transcript_lines": s.lines, "sog_worker": is_worker(s),
    }


def _norm_path(p: str, cwd: str) -> str:
    p = p.strip("'\"")
    if cwd and p.startswith(cwd.rstrip("/") + "/"):
        return p[len(cwd.rstrip("/")) + 1:]
    return p


def _secs(a: str, b: str) -> float:
    from datetime import datetime
    try:
        f = lambda x: datetime.fromisoformat(x.replace("Z", "+00:00"))  # noqa: E731
        return (f(b) - f(a)).total_seconds()
    except Exception:
        return 0


def _sig(c: dict) -> str:
    return c["name"] + "|" + (c["cmd"] or json.dumps(c["input"], sort_keys=True, default=str))[:400]


def _retries(calls: list[dict]) -> list[dict]:
    """A failed call followed (within 3 calls) by a near-identical call."""
    out = []
    for i, c in enumerate(calls):
        if not c["error"]:
            continue
        head = (c["cmd"] or c["name"] + str(c["target"]))[:60]
        n = 1
        for d in calls[i + 1:i + 4]:
            if (d["cmd"] or d["name"] + str(d["target"]))[:60] == head:
                n += 1
        if n >= 2:
            out.append({"call": c["i"], "times": n, "what": _short(c["cmd"] or c["target"] or c["name"], 120),
                        "error": c.get("out_head", "")[:160]})
    return out[:15]


def _serial_runs(calls: list[dict]) -> list[dict]:
    """Runs of >=4 read/search calls each in its own model turn: could have been one parallel batch."""
    runs, cur = [], []
    by_batch: dict[int, list] = {}
    for c in calls:
        by_batch.setdefault(c["batch"], []).append(c)
    for b in sorted(by_batch):
        group = by_batch[b]
        if len(group) == 1 and group[0]["kind"] in ("read", "search"):
            cur.append(group[0]["i"])
        else:
            if len(cur) >= 4:
                runs.append({"from": cur[0], "to": cur[-1], "calls": len(cur)})
            cur = []
    if len(cur) >= 4:
        runs.append({"from": cur[0], "to": cur[-1], "calls": len(cur)})
    return runs


def flags(m: dict) -> list[dict]:
    """Deterministic findings. The reviewer model confirms, explains and adds to these."""
    f = []

    def add(cat, sev, msg):
        f.append({"category": cat, "severity": sev, "finding": msg})

    if m["cache_hit_rate"] is not None and m["model_calls"] >= 10 and m["cache_hit_rate"] < 0.7:
        add("tokens", "high", f"cache hit rate {m['cache_hit_rate']:.0%}: the prompt prefix kept changing "
                              f"(edited instructions/tools mid-session, long idle gaps, or model switches)")
    if m["peak_context"] >= 150_000:
        add("tokens", "medium", f"peak context {m['peak_context']:,} tokens; every later call re-sent that much")
    if m["compactions"]:
        add("tokens", "medium", f"{m['compactions']} compaction(s): the session outgrew its context window")
    if m["big_outputs"]:
        tot = sum(b["chars"] for b in m["big_outputs"])
        add("tokens", "high" if tot > 150_000 else "medium",
            f"{len(m['big_outputs'])} tool outputs ≥{BIG_OUTPUT // 1000}k chars ({tot:,} chars total) entered context")
    if m["rereads"]:
        top = sorted(m["rereads"].items(), key=lambda kv: -kv[1])[:5]
        add("tokens", "medium", "same file read ≥3 times: " + ", ".join(f"{p} ×{n}" for p, n in top))
    if m["serial_readonly_runs"]:
        n = sum(r["calls"] for r in m["serial_readonly_runs"])
        add("tooling", "low", f"{n} read/search calls made one per turn in {len(m['serial_readonly_runs'])} run(s); "
                              f"independent calls can go in one parallel batch")
    if m["retry_chains"]:
        add("tooling", "medium", f"{len(m['retry_chains'])} failed call(s) retried near-verbatim")
    if m["tool_calls"] >= 20 and m["error_rate"] >= 0.15:
        add("tooling", "medium", f"{m['error_rate']:.0%} of tool calls failed")
    if m["builtin_subagents"]:
        add("delegation", "medium", f"{m['builtin_subagents']} built-in subagent call(s) despite the sog rule "
                                    f"(use sog explore/fanout with -c context)")
    if m["edits"] >= 3 and not m["sog_verify"]:
        add("verification", "high", f"{m['edits']} edits and no `sog verify` run")
    if m["adhoc_scripts"] >= 3 and not m["registry_checks"]:
        add("tooling", "low", f"{m['adhoc_scripts']} ad-hoc script(s) written without checking `sog scripts`")
    if m["tool_calls"] >= 60 and not m["sog_delegations"] and not m["builtin_subagents"] and \
            m["kinds"].get("read", 0) + m["kinds"].get("search", 0) >= 40:
        add("delegation", "medium", f"{m['kinds'].get('read', 0) + m['kinds'].get('search', 0)} reads/searches in the "
                                    f"main context; a `sog explore` worker could have returned just the answer")
    if m["corrections"]:
        add("prompting", "high" if len(m["corrections"]) >= 2 else "medium",
            f"user corrected the agent {len(m['corrections'])} time(s)")
    return f


# ================================================================ digest for the reviewer

def digest(s: Session, m: dict, fl: list[dict]) -> str:
    lines = []
    for st in s.steps:
        if st["kind"] == "prompt":
            lines.append(f"\n[USER #{st['i']}] {truncate(st['text'], 1500, 'cut').strip()}")
        elif st["kind"] == "say":
            lines.append(f"[AGENT] {_short(st['text'], 300)}")
        else:
            c_ = st["call"]
            what = c_["cmd"] or c_["target"] or c_["input"]
            tag = " ERROR" if c_["error"] else ""
            big = " BIG" if c_["out_chars"] >= BIG_OUTPUT else ""
            lines.append(f"  #{c_['i']} b{c_['batch']} {c_['name']}[{c_['kind']}] {_short(what, 220)} "
                         f"→ {c_['out_chars']:,}c{tag}{big}"
                         + (f" «{c_.get('out_head', '')[:140]}»" if c_["error"] else ""))
    timeline = "\n".join(lines)
    budget = DIGEST_LIMIT - 6000
    if len(timeline) > budget:   # keep the start and the end, where intent and outcome live
        head, tail = timeline[: budget // 3], timeline[-(budget * 2 // 3):]
        timeline = head + f"\n\n… [{len(timeline) - budget:,} chars of the middle cut] …\n\n" + tail
    mm = {k: v for k, v in m.items() if k not in ("corrections",)}
    return (f"## Metrics\n```json\n{json.dumps(mm, indent=1, default=str)}\n```\n\n"
            f"## Automatic flags\n" + ("\n".join(f"- [{x['category']}/{x['severity']}] {x['finding']}" for x in fl)
                                       or "(none)") +
            f"\n\n## Timeline\nLegend: #N = tool call number, bN = model turn (calls sharing a bN ran in parallel), "
            f"→ size of tool output in chars.\n{timeline}\n")


REVIEW_PROMPT = """You are reviewing one finished coding-agent session to make the NEXT sessions cheaper and better.
You get metrics, automatic flags and a compressed timeline (not the raw transcript). The raw transcript is
at {path}; grep it only if something in the digest is ambiguous. Do not read it whole.

The user's global agent rules (sog):
- check `sog scripts` before writing helpers; `sog save` reusable ones
- no built-in subagents; delegate via `sog explore`/`sog fanout`/`sog agent` with only the -c context needed
- run `sog verify -m "..."` after non-trivial changes; report verdicts honestly
- the guard blocks risky commands; stop and ask when blocked

Judge across these dimensions, and only report what the evidence shows:
1. tokens: context bloat (huge outputs, whole-file reads, re-reads, logs), cache misses, compactions,
   using a big model where a cheap worker would do.
2. delegation: when sog workers or parallel calls would have saved main-context tokens or wall time; when
   delegation was wasteful (vague briefs, too much -c context, duplicated work the parent then redid).
3. prompting: (a) the user's prompts: missing info that caused detours or questions, ambiguity that caused
   corrections, things worth putting in CLAUDE.md/AGENTS.md instead of retyping; (b) the agent's own
   prompts to workers/subagents.
4. quality/process: did it verify, did it read before editing, did it loop on failures, did it stop short,
   over-reach, or claim success without evidence.
5. tooling: failed/retried commands, missing helper scripts worth saving to the registry, missing skills.

Rules for your answer:
- Every finding cites evidence: tool call numbers (#12), prompt numbers (USER #2) or a metric.
- "better" is a concrete instruction someone could follow next time, not "be more efficient".
- Estimate savings where you can (tokens or turns), else null.
- Disagree with an automatic flag if the timeline shows it was justified; say so in "flag_notes".
- Proposed rules must be general (would apply to other sessions), imperative, one line, testable.
- No praise, no filler. If the session was fine, say so and return few findings.

Return ONLY this JSON:
{{
 "summary": "2 sentences: what the session did, and the single biggest improvement",
 "scores": {{"efficiency": 1-10, "quality": 1-10}},
 "findings": [{{"category": "tokens|delegation|prompting|quality|tooling", "severity": "high|medium|low",
               "evidence": "...", "what_happened": "...", "better": "...", "est_savings": "... or null"}}],
 "user_prompt_tips": ["concrete tips for how the user could have prompted this session"],
 "proposed_rules": ["rules for AGENTS.md"],
 "scripts_to_save": [{{"name": "kebab-name", "does": "..."}}],
 "flag_notes": "..."
}}

{digest}"""


# ================================================================ running a review

def _out_paths(s_host: str, sid: str) -> tuple[Path, Path]:
    d = ensure_dir(REVIEW_DIR)
    return d / f"{s_host}-{sid}.json", d / f"{s_host}-{sid}.md"


def review(host: str, path: Path, use_llm: bool = True, force: bool = False, reviewer: str | None = None,
           quiet: bool = False) -> dict | None:
    s = parse(host, path)
    jpath, mpath = _out_paths(host, s.id)
    if jpath.exists() and not force:
        prev = json.loads(jpath.read_text())
        # re-review a resumed session once it has grown by half
        has_llm = bool((prev.get("review") or {}).get("findings") is not None and not (prev.get("review") or {}).get("error"))
        if (has_llm or not use_llm) and s.lines < prev.get("metrics", {}).get("transcript_lines", 0) * 1.5:
            if not quiet:
                print(mpath.read_text() if mpath.exists() else json.dumps(prev, indent=1))
            return prev
    m = metrics(s)
    fl = flags(m)
    rec = {"reviewed_at": iso_now(), "path": str(path), "metrics": m, "flags": fl, "review": None}
    if use_llm:
        from agents import run_agent
        spec = reviewer or config().get("SOG_REVIEWER") or "smart"
        brief = REVIEW_PROMPT.format(path=path, digest=digest(s, m, fl))
        code, out = run_agent(spec, brief, mode="readonly", label="review", cwd=s.cwd if os.path.isdir(s.cwd) else None)
        rv = extract_json(out)
        rec["review"] = rv if isinstance(rv, dict) else {"error": f"reviewer exit {code}", "raw": out[-3000:]}
        rec["reviewer"] = spec
    jpath.write_text(json.dumps(rec, indent=1, default=str))
    mpath.write_text(render_md(rec))
    _append_summary(rec)
    if not quiet:
        print(mpath.read_text())
        print(c(f"saved {mpath}", "dim"))
    if os.environ.get("SOG_REVIEW_BG"):
        maybe_rebuild_todo()
    return rec


def _append_summary(rec: dict):
    m, rv = rec["metrics"], rec.get("review") or {}
    line = {"at": rec["reviewed_at"], "machine": HOSTNAME, "host": m["host"], "session": m["session"],
            "repo": Path(m["cwd"]).name if m["cwd"] else "", "models": m["models"], "prompts": m["prompts"],
            "tool_calls": m["tool_calls"], "tokens": m["tokens"], "cache_hit_rate": m["cache_hit_rate"],
            "peak_context": m["peak_context"], "compactions": m["compactions"], "errors": m["errors"],
            "edits": m["edits"], "sog_verify": m["sog_verify"], "sog_delegations": m["sog_delegations"],
            "builtin_subagents": m["builtin_subagents"], "sog_worker": m.get("sog_worker", False), "flags": [f["finding"] for f in rec["flags"]],
            "scores": rv.get("scores"), "summary": rv.get("summary"),
            "findings": [{k: f.get(k) for k in ("category", "severity", "better")} for f in rv.get("findings", [])],
            "proposed_rules": rv.get("proposed_rules", []), "user_prompt_tips": rv.get("user_prompt_tips", [])}
    ensure_dir(SUMMARY_DIR)
    with (SUMMARY_DIR / f"{HOSTNAME}.jsonl").open("a") as f:
        f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


def _k(n) -> str:
    n = n or 0
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def render_md(rec: dict) -> str:
    m, rv, t = rec["metrics"], rec.get("review") or {}, rec["metrics"]["tokens"]
    out = [f"# Session review: {m['host']} {m['session'][:13]}",
           f"{Path(m['cwd']).name if m['cwd'] else '?'} · {m['branch'] or '-'} · "
           f"{', '.join(m['models']) or '?'} · {m['duration_min'] or '?'} min · {m['prompts']} prompts · "
           f"{m['tool_calls']} tool calls", ""]
    if rv.get("summary"):
        sc = rv.get("scores") or {}
        out += [f"**{rv['summary']}**", f"efficiency {sc.get('efficiency', '?')}/10 · quality {sc.get('quality', '?')}/10", ""]
    out += ["## Numbers",
            f"- tokens: input {_k(t['input'])} · cache read {_k(t['cache_read'])} · cache write {_k(t['cache_write'])} · "
            f"output {_k(t['output'])} · ≈{_k(t['billable_equiv_input'])} billable input-equivalent",
            f"- cache hit {'?' if m['cache_hit_rate'] is None else format(m['cache_hit_rate'], '.0%')} · "
            f"peak context {_k(m['peak_context'])} · compactions {m['compactions']}",
            f"- tool output {_k(m['tool_output_chars'])} chars · errors {m['errors']} · parallel batches "
            f"{m['parallel_batches']} · edits {m['edits']} · verify {m['sog_verify']} · sog workers "
            f"{m['sog_delegations']} · built-in subagents {m['builtin_subagents']}", ""]
    if rec["flags"]:
        out += ["## Automatic flags"] + [f"- **{f['category']}/{f['severity']}**: {f['finding']}" for f in rec["flags"]] + [""]
    if rv.get("findings"):
        out.append("## Findings")
        order = {"high": 0, "medium": 1, "low": 2}
        for f in sorted(rv["findings"], key=lambda f: order.get(f.get("severity"), 3)):
            out += [f"### [{f.get('severity')}] {f.get('category')}: {f.get('what_happened')}",
                    f"- evidence: {f.get('evidence')}", f"- better: {f.get('better')}"]
            if f.get("est_savings"):
                out.append(f"- saves: {f['est_savings']}")
        out.append("")
    for key, title in (("user_prompt_tips", "Prompting tips"), ("proposed_rules", "Proposed rules")):
        if rv.get(key):
            out += [f"## {title}"] + [f"- {x}" for x in rv[key]] + [""]
    if rv.get("scripts_to_save"):
        out += ["## Scripts worth saving"] + [f"- `{x.get('name')}`: {x.get('does')}" for x in rv["scripts_to_save"]] + [""]
    if rv.get("flag_notes"):
        out += ["## Notes on flags", rv["flag_notes"], ""]
    if rv.get("error"):
        out += ["## Reviewer error", rv["error"], "```", rv.get("raw", "")[-1500:], "```"]
    return "\n".join(out)


# ================================================================ CLI entry points

def cmd_review(spec: str | None, host: str | None, use_llm: bool, force: bool, reviewer: str | None,
               as_json: bool) -> int:
    h, p = find_session(spec, host)
    rec = review(h, p, use_llm, force, reviewer, quiet=as_json)
    if as_json and rec:
        print(json.dumps(rec, indent=1, default=str))
    return 0


def cmd_hook(host: str) -> int:
    """SessionEnd hook: decide quickly, then review in a detached process."""
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    if os.environ.get("SOG_CHILD") or config().get("SOG_REVIEW_AUTO", "1") == "0":
        return 0
    tp = payload.get("transcript_path") or ""
    if not tp or not Path(tp).is_file():
        return 0
    try:   # cheap size gate before spawning anything
        s = parse(host, Path(tp))
    except Exception:
        return 0
    if len(s.calls) < cfg_int("SOG_REVIEW_MIN_CALLS", 15) or is_worker(s):
        return 0
    log = ensure_dir(REVIEW_DIR) / "hook.log"
    with log.open("a") as lf:
        lf.write(f"{iso_now()} review {host} {tp}\n")
        subprocess.Popen([sys.executable, str(Path(__file__).with_name("cli.py")), "review", tp, "--quiet"],
                         stdin=subprocess.DEVNULL, stdout=lf, stderr=lf, start_new_session=True,
                         env={**os.environ, "SOG_REVIEW_BG": "1"})
    return 0


def cmd_batch(host: str | None, since: str | None, limit: int, use_llm: bool, min_calls: int) -> int:
    from complain import _since
    cutoff = _since(since)
    done = 0
    for h, p in all_sessions(host):
        if p.stat().st_mtime < cutoff or done >= limit:
            continue
        try:
            s = parse(h, p)
        except Exception as e:
            eprint(f"skip {p}: {e}")
            continue
        if len(s.calls) < min_calls or is_worker(s):
            continue
        rec = review(h, p, use_llm, force=False, quiet=True)
        m = rec["metrics"]
        print(f"{h:6} {m['session'][:13]} {Path(m['cwd']).name[:22]:22} calls {m['tool_calls']:>4} "
              f"cache {m['cache_hit_rate'] or 0:.0%} peak {_k(m['peak_context']):>5} flags {len(rec['flags'])}")
        done += 1
    print(c(f"{done} session(s) reviewed → {REVIEW_DIR}", "dim"))
    return 0


def load_reviews(since: str | None = None) -> list[dict]:
    from complain import _since
    cutoff = _since(since)
    latest: dict[str, dict] = {}
    for f in sorted(SUMMARY_DIR.glob("*.jsonl")) if SUMMARY_DIR.is_dir() else []:
        for line in f.read_text().splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            latest[f"{r.get('host')}-{r.get('session')}"] = r   # last review of a session wins
    latest = {k: r for k, r in latest.items() if not r.get("sog_worker")}
    out = []
    for r in latest.values():
        try:
            ts = time.mktime(time.strptime(r["at"][:19], "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            ts = 0
        if ts >= cutoff:
            out.append(r)
    return sorted(out, key=lambda r: r.get("at", ""))


def cmd_list(since: str | None, limit: int) -> int:
    rs = load_reviews(since)[-limit:]
    if not rs:
        print("No reviews yet. Run `sog review` (latest session) or `sog review --batch --since 7d`.")
        return 0
    for r in rs:
        sc = r.get("scores") or {}
        print(f"{r['at'][:16]} {r['host']:6} {r['session'][:13]} {r.get('repo', '')[:20]:20} "
              f"eff {sc.get('efficiency', '-'):>2} q {sc.get('quality', '-'):>2} "
              f"cache {(r.get('cache_hit_rate') or 0):.0%} flags {len(r.get('flags') or [])}  "
              f"{truncate(r.get('summary') or '', 90, 'cut').strip()}")
    return 0


def cmd_stats(since: str | None) -> int:
    rs = load_reviews(since)
    if not rs:
        print("No reviews yet.")
        return 0
    n = len(rs)
    tok = lambda k: sum((r.get("tokens") or {}).get(k, 0) for r in rs)  # noqa: E731
    hits = [r["cache_hit_rate"] for r in rs if r.get("cache_hit_rate") is not None]
    edits = [r for r in rs if (r.get("edits") or 0) >= 3]
    flag_kinds = Counter()
    for r in rs:
        for fl in r.get("flags") or []:
            flag_kinds[re.sub(r"[\d,.%]+", "N", fl.split(":")[0])[:70]] += 1
    cats = Counter(f.get("category") for r in rs for f in r.get("findings") or [])
    print(f"{n} reviewed sessions\n"
          f"tokens       input {_k(tok('input'))} · cache read {_k(tok('cache_read'))} · write {_k(tok('cache_write'))} · "
          f"output {_k(tok('output'))} · ≈{_k(tok('billable_equiv_input'))} billable-equiv\n"
          + (f"cache hit    median {sorted(hits)[len(hits) // 2]:.0%} · {sum(h < .7 for h in hits)} sessions < 70%\n"
             if hits else "cache hit    n/a (no token usage recorded)\n") +
          f"peak context median {_k(sorted(r.get('peak_context', 0) for r in rs)[n // 2])} · "
          f"compacted {sum(1 for r in rs if r.get('compactions'))}\n"
          f"verify       {sum(1 for r in edits if r.get('sog_verify'))}/{len(edits)} editing sessions ran sog verify\n"
          f"delegation   sog workers in {sum(1 for r in rs if r.get('sog_delegations'))} · "
          f"built-in subagents in {sum(1 for r in rs if r.get('builtin_subagents'))}")
    if flag_kinds:
        print("\nmost common flags")
        for k, v in flag_kinds.most_common(10):
            print(f"  {v:>3}  {k}")
    if cats:
        print("\nreviewer findings by category: " + ", ".join(f"{k} {v}" for k, v in cats.most_common()))
    return 0


def cmd_distill(since: str | None, apply: bool) -> int:
    from agents import run_agent
    from complain import LEARNED_BEGIN, LEARNED_END, write_learned
    from common import SOG_HOME
    rs = [r for r in load_reviews(since) if r.get("findings") or r.get("proposed_rules")]
    if not rs:
        print("No model-reviewed sessions to distill. Run `sog review` without --no-llm first.")
        return 0
    current = (SOG_HOME / "AGENTS.md").read_text()
    existing = current.split(LEARNED_BEGIN, 1)[-1].split(LEARNED_END, 1)[0].strip() if LEARNED_BEGIN in current else ""
    body = []
    for r in rs[-80:]:
        body.append(f"- session {r['session'][:8]} ({r.get('repo')}): {r.get('summary') or ''}\n"
                    + "".join(f"  * [{f.get('category')}/{f.get('severity')}] {f.get('better')}\n" for f in r.get("findings") or [])
                    + "".join(f"  * proposed rule: {x}\n" for x in r.get("proposed_rules") or []))
    prompt = f"""You maintain the "Learned rules" section of a global AGENTS.md that every coding agent reads.
Below are reviews of past agent sessions with concrete improvements. Turn patterns that RECUR across
sessions (or are severe) into short, imperative, testable rules about token use, delegation, prompting
workers, verification and tooling. Merge with the existing rules: keep valid ones, sharpen vague ones,
drop duplicates. One line per rule, max 25 rules, most important first. Skip one-off observations.

## Existing learned rules
{existing or '(none)'}

## Session reviews
{chr(10).join(body)}

Reply with ONLY the new markdown bullet list, nothing else."""
    _, out = run_agent("smart", prompt, mode="readonly", label="review-distill")
    rules = "\n".join(l for l in out.splitlines() if l.strip().startswith(("-", "*"))).strip()
    if not rules:
        die(f"distill got no rules back:\n{out}")
    print(rules)
    if apply:
        write_learned(rules)
    else:
        print(c("\n(dry run) re-run with --apply to write these into AGENTS.md", "dim"))
    return 0


# ================================================================ todo: one ranked list of what to change

TODO_FILE = REVIEW_DIR / "todo.json"

TODO_PROMPT = """You turn many coding-agent session reviews into ONE short to-do list for the human who runs
these agents, so their next sessions are cheaper and better. Rank by (how often it recurs) x (cost or
quality impact). Merge duplicates. Drop one-offs unless severe. Max 10 items.

Each item must be something the human can do in under 15 minutes, with the exact artifact:
- a rule line to add to AGENTS.md/CLAUDE.md (give the line),
- a habit in how they prompt (give a before/after example prompt),
- a helper to save with `sog save` (name + what it does),
- a config change (exact key=value, e.g. in ~/.config/sog/config.env or settings.json),
- a skill or hook to add (what it triggers on and does).

Already-done items (don't repeat them): {done}

Return ONLY JSON: {{"items": [{{"title": "imperative, <= 10 words", "type": "rule|prompting|script|config|skill",
"why": "evidence: N sessions, metric", "do": "the exact line/command/example", "impact": "high|medium|low"}}]}}

## Aggregate stats
{stats}

## Reviews
{reviews}"""


def _todo_state() -> dict:
    try:
        return json.loads(TODO_FILE.read_text())
    except Exception:
        return {"items": [], "built_from": [], "done": [], "shown_gen": 0, "gen": 0}


def _save_todo(st: dict):
    ensure_dir(REVIEW_DIR)
    TODO_FILE.write_text(json.dumps(st, indent=1, ensure_ascii=False))


def _stats_text(rs: list[dict]) -> str:
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cmd_stats(None) if rs else None
    return buf.getvalue()


def _fallback_items(rs: list[dict]) -> list[dict]:
    """No model: rank automatic flags by how many sessions hit them."""
    cnt = Counter()
    for r in rs:
        for f in r.get("flags") or []:
            cnt[re.sub(r"[\d,.%×]+", "N", f.split(":")[0])[:90]] += 1
    return [{"title": k, "type": "rule", "why": f"{v} sessions", "do": "see `sog reviews` for examples",
             "impact": "medium"} for k, v in cnt.most_common(8)]


def build_todo(since: str | None = "30d", use_llm: bool = True) -> dict:
    st = _todo_state()
    rs = load_reviews(since)
    if not rs:
        return st
    ids = sorted(f"{r['host']}-{r['session']}-{r['at']}" for r in rs)
    items = None
    if use_llm and any(r.get("findings") for r in rs):
        from agents import run_agent
        body = []
        for r in rs[-60:]:
            body.append(f"- {r['session'][:8]} ({r.get('repo')}, {r.get('tool_calls')} calls, cache "
                        f"{(r.get('cache_hit_rate') or 0):.0%}): {r.get('summary') or ''}\n"
                        + "".join(f"  * flag: {x}\n" for x in (r.get("flags") or [])[:6])
                        + "".join(f"  * [{f.get('category')}/{f.get('severity')}] {f.get('better')}\n"
                                  for f in (r.get("findings") or [])[:6])
                        + "".join(f"  * prompt tip: {x}\n" for x in (r.get("user_prompt_tips") or [])[:3]))
        done = "; ".join(d["title"] for d in st.get("done", [])) or "(none)"
        _, out = run_agent(config().get("SOG_REVIEWER") or "smart",
                           TODO_PROMPT.format(done=done, stats=_stats_text(rs), reviews="\n".join(body)),
                           mode="readonly", label="todo")
        j = extract_json(out)
        items = j.get("items") if isinstance(j, dict) else None
    st.update({"items": items or _fallback_items(rs), "built_from": ids, "built_at": iso_now(),
               "sessions": len(rs), "gen": st.get("gen", 0) + 1})
    _save_todo(st)
    return st


def maybe_rebuild_todo():
    """After a background review: rebuild the list once enough new reviews piled up."""
    st = _todo_state()
    rs = load_reviews("30d")
    new = len({f"{r['host']}-{r['session']}" for r in rs}) - len({i.rsplit('-', 1)[0] for i in st.get("built_from", [])})
    if st.get("gen") and new < cfg_int("SOG_TODO_EVERY", 3):
        return
    st = build_todo("30d")
    if config().get("SOG_REVIEW_NOTIFY", "0") == "1" and sys.platform == "darwin" and st.get("items"):
        top = st["items"][0]["title"].replace('"', "'")
        subprocess.run(["osascript", "-e", f'display notification "{top}" with title '
                        f'"sog: {len(st["items"])} workflow improvements" subtitle "run: sog todo"'],
                       capture_output=True)


def render_todo(st: dict) -> str:
    if not st.get("items"):
        return "No to-do yet. It builds itself after a few reviewed sessions, or run `sog todo --refresh`."
    out = [f"sog todo · from {st.get('sessions')} reviewed sessions · built {st.get('built_at', '')[:16]}", ""]
    for n, it in enumerate(st["items"], 1):
        out += [f"{n:>2}. [{it.get('impact', '?')}/{it.get('type', '?')}] {c(it.get('title', ''), 'bold')}",
                f"    why: {it.get('why', '')}", f"    do:  {it.get('do', '')}", ""]
    out.append(c("mark done: sog todo done <n>   rebuild now: sog todo --refresh   details: sog reviews", "dim"))
    return "\n".join(out)


def cmd_todo(args: list[str], refresh: bool, since: str | None, no_llm: bool) -> int:
    if args[:1] == ["done"]:
        st = _todo_state()
        try:
            nums = {int(x) for x in args[1:]}
        except ValueError:
            die("usage: sog todo done N [N...]  (N = item number from `sog todo`)")
        bad = [n for n in nums if not 1 <= n <= len(st["items"])]
        if bad or not nums:
            die(f"no such item: {', '.join(map(str, bad)) or '(none given)'}; the list has {len(st['items'])}")
        for n in sorted(nums, reverse=True):
            if 1 <= n <= len(st["items"]):
                st.setdefault("done", []).append({**st["items"].pop(n - 1), "done_at": iso_now()})
        _save_todo(st)
        print(render_todo(st))
        return 0
    st = build_todo(since or "30d", not no_llm) if refresh else _todo_state()
    st["shown_gen"] = st.get("gen", 0)
    _save_todo(st)
    print(render_todo(st))
    return 0


def cmd_todo_hook(host: str) -> int:
    """SessionStart hook: tell the human (not the model) once per new list. Costs no model tokens."""
    if os.environ.get("SOG_CHILD"):
        return 0
    sys.stdin.read() if not sys.stdin.isatty() else None
    st = _todo_state()
    if not st.get("items") or st.get("shown_gen", 0) >= st.get("gen", 0):
        return 0
    msg = (f"sog: {len(st['items'])} workflow improvements from your last {st.get('sessions')} sessions. "
           f"Top: {st['items'][0].get('title')}. Run `sog todo`.")
    st["shown_gen"] = st["gen"]
    _save_todo(st)
    if host == "claude":
        print(json.dumps({"systemMessage": msg, "suppressOutput": True}))
    else:
        print(msg, file=sys.stderr)
    return 0
