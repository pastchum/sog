"""Model-agnostic launcher for headless coding agents.

Every agent CLI is described in config/agents.json; roles (smart/fast/explore)
map to `agent[:model]` specs in config. Nothing else in sog knows CLI flags.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from common import SOG_HOME, STATE_DIR, config, cfg_int, die, ensure_dir, eprint, now_ts, which

ROLE_KEYS = {"smart": "SOG_SMART", "fast": "SOG_FAST", "explore": "SOG_EXPLORE"}
# prompts above this size are written to a file and the agent is told to read it
INLINE_LIMIT = 60_000
# first line of every worker prompt, so session reviews can tell worker transcripts from yours
WORKER_TAG = "[sog-worker]"


def adapters() -> dict:
    data = json.loads((SOG_HOME / "config" / "agents.json").read_text())
    local = Path.home() / ".config" / "sog" / "agents.json"
    if local.is_file():  # per-machine overrides, merged per agent
        for k, v in json.loads(local.read_text()).items():
            data.setdefault(k, {}).update(v)
    return {k: v for k, v in data.items() if not k.startswith("_")}


def resolve(spec_or_role: str) -> tuple[str, str]:
    """'smart' -> ('claude','opus'); 'codex:gpt-5' -> ('codex','gpt-5'); 'claude' -> ('claude','')."""
    spec = spec_or_role
    if spec in ROLE_KEYS:
        spec = config().get(ROLE_KEYS[spec], "")
        if not spec:
            die(f"role '{spec_or_role}' has no agent configured ({ROLE_KEYS[spec_or_role]})")
    agent, _, model = spec.partition(":")
    if agent not in adapters():
        die(f"unknown agent '{agent}'. Known: {', '.join(adapters())} (edit config/agents.json)")
    return agent, model


def find_bin(agent: str) -> str:
    for b in adapters()[agent]["bin"]:
        p = which(b)
        if p:
            return p
    die(f"{agent} CLI not found on PATH (tried: {', '.join(adapters()[agent]['bin'])})")


def build_cmd(agent: str, model: str, mode: str, prompt: str, read_dirs: list[str] | None = None) -> list[str]:
    a = adapters()[agent]
    cmd = [find_bin(agent), *a.get("headless", [])]
    for d in read_dirs or []:  # files the worker needs live outside its cwd; let it read there
        cmd += [x.replace("{dir}", d) for x in a.get("read_dir_args", [])]
    if model:
        cmd += [x.replace("{model}", model) for x in a.get("model_args", [])]
    cmd += a.get("modes", {}).get(mode, [])
    # e.g. claude's --disallowedTools takes a variable number of values and would swallow
    # a trailing prompt; "--" ends option parsing so the prompt stays a prompt
    cmd += a.get("prompt_prefix", [])
    cmd.append(prompt)
    return cmd


def run_agent(spec: str, prompt: str, mode: str = "readonly", cwd: str | None = None,
              timeout: int | None = None, label: str = "agent", read_dir: str | None = None) -> tuple[int, str]:
    """Run one headless agent and return (exit_code, stdout). Logs brief+output to state/runs."""
    agent, model = resolve(spec)
    timeout = timeout or cfg_int("SOG_AGENT_TIMEOUT", 900)
    runs = ensure_dir(STATE_DIR / "runs")
    stamp = f"{now_ts()}-{label}-{os.getpid()}-{int(time.time() * 1000) % 100000}"
    brief_path = runs / f"{stamp}.brief.md"
    prompt = f"{WORKER_TAG} {label}\n{prompt}"
    brief_path.write_text(prompt)
    read_dirs = [read_dir] if read_dir else []

    if len(prompt) > INLINE_LIMIT:
        read_dirs.append(str(runs))
        prompt = (f"{WORKER_TAG} {label}\nYour full brief is in the file {brief_path} ({len(prompt)} chars). "
                  f"Read the whole file first, then do exactly what it asks. "
                  f"Your final message is returned verbatim to the caller.")

    env = dict(os.environ)
    env["SOG_CHILD"] = "1"          # hooks: don't log the child's prompt as a complaint
    env["SOG_ROLE"] = label
    cmd = build_cmd(agent, model, mode, prompt, read_dirs)
    started = time.time()
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
        code, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as e:
        code, out, err = 124, (e.stdout or "") if isinstance(e.stdout, str) else "", f"timeout after {timeout}s"
    (runs / f"{stamp}.out.md").write_text(
        f"<!-- {agent}:{model or 'default'} mode={mode} exit={code} "
        f"secs={time.time() - started:.1f} -->\n{out}\n\n<!-- stderr -->\n{err}")
    if code != 0 and not out.strip():
        out = f"[sog] {agent} exited {code}: {err.strip()[-2000:]}"
    return code, out.strip()


def run_many(jobs: list[dict], parallel: int | None = None) -> list[tuple[int, str]]:
    """jobs: [{spec, prompt, mode, cwd, label}] -> results in the same order."""
    from concurrent.futures import ThreadPoolExecutor
    parallel = parallel or cfg_int("SOG_PARALLEL", 4)
    with ThreadPoolExecutor(max_workers=max(1, parallel)) as ex:
        futs = [ex.submit(run_agent, j["spec"], j["prompt"], j.get("mode", "readonly"),
                          j.get("cwd"), None, j.get("label", "agent")) for j in jobs]
        return [f.result() for f in futs]


def yolo(agent: str, args: list[str]):
    """Interactive session with permission prompts off. Guard hooks still run."""
    if agent not in adapters():
        die(f"unknown agent '{agent}'. Known: {', '.join(adapters())}")
    a = adapters()[agent]
    env = dict(os.environ)
    env.update(a.get("yolo_env", {}))
    env["SOG_YOLO"] = "1"
    cmd = [find_bin(agent), *a.get("yolo", []), *args]
    eprint(f"sog: {agent} in yolo mode — no permission prompts. "
           f"Risky commands are still blocked by the guard; run `sog unlock` in another terminal to allow them.")
    os.execvpe(cmd[0], cmd, env)
