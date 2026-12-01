"""Halstead metrics for source files and for diffs.

  n1 distinct operators, n2 distinct operands, N1/N2 total occurrences
  vocabulary n = n1+n2, length N = N1+N2
  volume V = N * log2(n)       -- "how much information is in this code"
  difficulty D = n1/2 * N2/n2  -- "how hard to write/understand"
  effort E = D * V, time T = E/18 s, bugs B = V/3000

Operators: keywords, punctuation, operator symbols (bracket pairs count once).
Operands: identifiers, numbers, strings. Python uses the stdlib tokenizer;
other languages use a generic C-family/script lexer. Good enough to compare
files and to see whether a change grew or shrank complexity.
"""
from __future__ import annotations

import io
import json
import math
import re
import tokenize
from collections import Counter
from pathlib import Path

KEYWORDS = {
    "c": "auto break case char const continue default do double else enum extern float for goto if inline int long "
         "register restrict return short signed sizeof static struct switch typedef union unsigned void volatile while "
         "bool true false nullptr class public private protected virtual override template typename namespace using "
         "new delete try catch throw this operator friend constexpr noexcept static_cast dynamic_cast reinterpret_cast",
    "js": "break case catch class const continue debugger default delete do else export extends finally for function "
          "if import in instanceof let new return super switch this throw try typeof var void while with yield async "
          "await of static get set null undefined true false interface type implements enum declare readonly as "
          "keyof namespace abstract private public protected satisfies",
    "go": "break case chan const continue default defer else fallthrough for func go goto if import interface map "
          "package range return select struct switch type var nil true false",
    "rust": "as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod "
            "move mut pub ref return self Self static struct super trait true type unsafe use where while",
    "java": "abstract assert boolean break byte case catch char class const continue default do double else enum "
            "extends final finally float for goto if implements import instanceof int interface long native new "
            "package private protected public return short static strictfp super switch synchronized this throw "
            "throws transient try void volatile while var record yield null true false fun val when object is",
    "ruby": "alias and begin break case class def defined? do else elsif end ensure false for if in module next nil "
            "not or redo rescue retry return self super then true undef unless until when while yield",
    "sh": "if then else elif fi case esac for select while until do done in function time local export return",
    "php": "abstract and array as break callable case catch class clone const continue declare default do echo else "
           "elseif empty enddeclare endfor endforeach endif endswitch endwhile extends final finally fn for foreach "
           "function global goto if implements include instanceof insteadof interface isset list match namespace new "
           "or print private protected public readonly require return static switch throw trait try unset use var "
           "while xor yield null true false",
}
LANG_BY_EXT = {
    ".c": "c", ".h": "c", ".cc": "c", ".cpp": "c", ".cxx": "c", ".hpp": "c", ".hh": "c", ".m": "c", ".mm": "c",
    ".cs": "java", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "js", ".tsx": "js", ".vue": "js",
    ".svelte": "js", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "java", ".kts": "java", ".scala": "java",
    ".swift": "java", ".dart": "java", ".rb": "ruby", ".sh": "sh", ".bash": "sh", ".zsh": "sh", ".php": "php",
    ".py": "py", ".pyi": "py",
}
HASH_COMMENT = {"ruby", "sh", "py"}

TOKEN_RX = re.compile(r"""
    (?P<str>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)
  | (?P<num>0[xXbBoO][0-9a-fA-F_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[a-zA-Z]*|\.\d+)
  | (?P<id>[A-Za-z_$][A-Za-z0-9_$]*[?!]?)
  | (?P<op>>>>=|<<=|>>=|\*\*=|\.\.\.|\?\?=|===|!==|<=>|::|->|=>|\+\+|--|&&|\|\||\?\?|\?\.|\*\*|
           ==|!=|<=|>=|<<|>>|\+=|-=|\*=|/=|%=|&=|\|=|\^=|:=|[-+*/%=&|^~!<>?:.,;@#\\(\[{])
  | (?P<close>[)\]}])
""", re.X)


def _strip_comments(src: str, lang: str) -> str:
    # keep strings intact while removing comments
    out, i, n = [], 0, len(src)
    hash_c = lang in HASH_COMMENT
    slash_c = lang not in ("ruby", "sh", "py")
    while i < n:
        ch = src[i]
        if ch in "\"'`":
            m = TOKEN_RX.match(src, i)
            if m and m.lastgroup == "str":
                out.append(m.group(0))
                i = m.end()
                continue
        if slash_c and src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j == -1 else j
            continue
        if slash_c and src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        if hash_c and ch == "#" and not (lang == "sh" and i > 0 and src[i - 1] in "${"):
            j = src.find("\n", i)
            i = n if j == -1 else j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _tokens_python(src: str):
    import keyword
    ops, opnds = Counter(), Counter()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            t, s = tok.type, tok.string
            if t == tokenize.NAME:
                (ops if keyword.iskeyword(s) or getattr(keyword, "issoftkeyword", lambda _: False)(s) else opnds)[s] += 1
            elif t in (tokenize.NUMBER, tokenize.STRING):
                opnds[s] += 1
            elif t == tokenize.OP and s not in (")", "]", "}"):
                ops[s] += 1
            elif hasattr(tokenize, "FSTRING_START") and t == tokenize.FSTRING_START:
                opnds["<fstring>"] += 1
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return _tokens_generic(src, "py")
    return ops, opnds


def _tokens_generic(src: str, lang: str):
    kws = set(KEYWORDS.get(lang, KEYWORDS["c"]).split()) if lang != "py" else set(__import__("keyword").kwlist)
    src = _strip_comments(src, lang)
    ops, opnds = Counter(), Counter()
    for m in TOKEN_RX.finditer(src):
        g, s = m.lastgroup, m.group(0)
        if g == "id":
            (ops if s in kws else opnds)[s] += 1
        elif g in ("str", "num"):
            opnds[s] += 1
        elif g == "op":
            ops[s] += 1
    return ops, opnds


def metrics_for_source(src: str, lang: str) -> dict:
    ops, opnds = _tokens_python(src) if lang == "py" else _tokens_generic(src, lang)
    n1, n2, N1, N2 = len(ops), len(opnds), sum(ops.values()), sum(opnds.values())
    n, N = n1 + n2, N1 + N2
    V = N * math.log2(n) if n > 1 else 0.0
    D = (n1 / 2) * (N2 / n2) if n2 else 0.0
    E = D * V
    return {"n1": n1, "n2": n2, "N1": N1, "N2": N2, "vocabulary": n, "length": N,
            "volume": round(V, 1), "difficulty": round(D, 2), "effort": round(E, 1),
            "time_s": round(E / 18, 1), "bugs": round(V / 3000, 3)}


def lang_for(path: str) -> str | None:
    p = Path(path)
    if p.suffix.lower() in LANG_BY_EXT:
        return LANG_BY_EXT[p.suffix.lower()]
    return None


def metrics_for_file(path: str) -> dict | None:
    lang = lang_for(path)
    if not lang:
        return None
    try:
        src = Path(path).read_text(errors="replace")
    except Exception:
        return None
    return {"file": path, "lang": lang, **metrics_for_source(src, lang)}


# ---------------------------------------------------------------- diff mode

def diff_metrics(base: str, head: str | None = None, cwd: str | None = None) -> list[dict]:
    """Per changed file: volume before (at base) and after (at head, or working tree)."""
    from common import git
    names = git("diff", "--name-status", base, *( [head] if head else [] ), cwd=cwd)
    rows = []
    for line in names.splitlines():
        parts = line.split("\t")
        status, path = parts[0][0], parts[-1]
        old_path = parts[1] if status == "R" and len(parts) > 2 else path
        lang = lang_for(path)
        if not lang:
            continue
        before_src = git("show", f"{base}:{old_path}", cwd=cwd) if status != "A" else ""
        if status == "D":
            after_src = ""
        elif head:
            after_src = git("show", f"{head}:{path}", cwd=cwd)
        else:
            root = git("rev-parse", "--show-toplevel", cwd=cwd)
            fp = Path(root) / path
            after_src = fp.read_text(errors="replace") if fp.is_file() else ""
        b = metrics_for_source(before_src, lang) if before_src else None
        a = metrics_for_source(after_src, lang) if after_src else None
        vb, va = (b or {}).get("volume", 0.0), (a or {}).get("volume", 0.0)
        rows.append({"file": path, "status": status, "lang": lang, "volume_before": vb, "volume_after": va,
                     "volume_delta": round(va - vb, 1),
                     "difficulty_before": (b or {}).get("difficulty", 0), "difficulty_after": (a or {}).get("difficulty", 0),
                     "bugs_delta": round((a or {}).get("bugs", 0) - (b or {}).get("bugs", 0), 3)})
    rows.sort(key=lambda r: -abs(r["volume_delta"]))
    return rows


# ---------------------------------------------------------------- CLI

def _fmt_table(rows: list[dict], cols: list[tuple[str, str]]) -> str:
    if not rows:
        return "(no supported source files)"
    widths = [max(len(h), *(len(str(r.get(k, ""))) for r in rows)) for k, h in cols]
    out = ["  ".join(h.ljust(w) if i == 0 else h.rjust(w) for i, ((k, h), w) in enumerate(zip(cols, widths)))]
    for r in rows:
        out.append("  ".join(str(r.get(k, "")).ljust(w) if i == 0 else str(r.get(k, "")).rjust(w)
                             for i, ((k, _), w) in enumerate(zip(cols, widths))))
    return "\n".join(out)


def cmd_halstead(paths: list[str], diff: str | None, head: str | None, as_json: bool, top: int,
                 max_delta: float | None) -> int:
    from common import merge_base
    if diff is not None:
        base = merge_base(diff or None)
        rows = diff_metrics(base, head)
        total_b = sum(r["volume_before"] for r in rows)
        total_a = sum(r["volume_after"] for r in rows)
        summary = {"base": base, "files": len(rows), "volume_before": round(total_b, 1),
                   "volume_after": round(total_a, 1), "volume_delta": round(total_a - total_b, 1),
                   "volume_delta_pct": round(100 * (total_a - total_b) / total_b, 1) if total_b else None}
        if as_json:
            print(json.dumps({"summary": summary, "files": rows}, indent=2))
        else:
            print(_fmt_table(rows[:top], [("file", "file"), ("status", "st"), ("volume_before", "V before"),
                                          ("volume_after", "V after"), ("volume_delta", "ΔV"),
                                          ("difficulty_after", "D after"), ("bugs_delta", "Δbugs")]))
            pct = f" ({summary['volume_delta_pct']:+}%)" if summary["volume_delta_pct"] is not None else ""
            print(f"\nTotal volume {summary['volume_before']} → {summary['volume_after']}  "
                  f"Δ {summary['volume_delta']:+}{pct}  across {len(rows)} files vs {base[:10]}")
        if max_delta is not None and summary["volume_delta"] > max_delta:
            print(f"sog halstead: volume grew by {summary['volume_delta']} > --max-delta {max_delta}")
            return 1
        return 0

    files: list[str] = []
    for p in paths or ["."]:
        pp = Path(p)
        if pp.is_dir():
            from common import git
            tracked = git("ls-files", cwd=str(pp))
            cand = [str(pp / f) for f in tracked.splitlines()] if tracked else [str(f) for f in pp.rglob("*") if f.is_file()]
            files += [f for f in cand if lang_for(f) and "node_modules" not in f and "/vendor/" not in f]
        else:
            files.append(p)
    rows = [m for m in (metrics_for_file(f) for f in files) if m]
    rows.sort(key=lambda r: -r["volume"])
    if as_json:
        print(json.dumps(rows, indent=2))
    else:
        print(_fmt_table(rows[:top], [("file", "file"), ("volume", "volume"), ("difficulty", "difficulty"),
                                      ("effort", "effort"), ("bugs", "bugs"), ("vocabulary", "n"), ("length", "N")]))
        if len(rows) > top:
            print(f"... {len(rows) - top} more (use --top)")
        print(f"\n{len(rows)} files, total volume {round(sum(r['volume'] for r in rows), 1)}")
    return 0
