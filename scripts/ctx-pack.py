#!/usr/bin/env python3
# sog: pack files/globs (optionally line ranges) into one markdown bundle with a token estimate
# usage: sog run ctx-pack src/**/*.ts README.md path/file.py:10-80 [-o bundle.md] [--max-tokens 50000]
import glob, sys
from pathlib import Path

args, out, max_tokens = [], None, None
it = iter(sys.argv[1:])
for a in it:
    if a == "-o": out = next(it)
    elif a == "--max-tokens": max_tokens = int(next(it))
    else: args.append(a)
parts, total = [], 0
for spec in args:
    path, rng = (spec.rsplit(":", 1) + [None])[:2] if ":" in spec and not Path(spec).exists() else (spec, None)
    for f in sorted(glob.glob(path, recursive=True)) or [path]:
        p = Path(f)
        if not p.is_file(): continue
        lines = p.read_text(errors="replace").splitlines()
        label = f
        if rng:
            a, _, b = rng.partition("-"); lo, hi = int(a), int(b or a)
            lines, label = lines[lo - 1:hi], f"{f}:{lo}-{hi}"
        body = "\n".join(lines)
        tokens = len(body) // 4
        if max_tokens and total + tokens > max_tokens:
            parts.append(f"<!-- skipped {label}: would exceed {max_tokens} tokens -->"); continue
        total += tokens
        parts.append(f"## {label}\n```{p.suffix.lstrip('.')}\n{body}\n```")
text = "\n\n".join(parts) + "\n"
(Path(out).write_text(text) if out else sys.stdout.write(text))
print(f"ctx-pack: {len(parts)} parts, ~{total} tokens", file=sys.stderr)
