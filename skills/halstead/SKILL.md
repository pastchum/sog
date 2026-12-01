---
name: halstead
description: Compute Halstead complexity metrics (volume, difficulty, effort, estimated bugs) for files, directories, or the change between a base and the working tree. Use when the user asks about complexity, code size or maintainability, wants to know if a change made code more complex, or to compare two implementations.
---

# Halstead metrics

```bash
sog halstead src/                     # per-file table, largest volume first
sog halstead a.py b.py --json
sog halstead --diff                   # changed files: volume before (merge-base) vs now (working tree)
sog halstead --diff origin/main --head HEAD   # between two refs
sog halstead --diff --max-delta 500   # exit 1 if total volume grew by more than 500 (CI / pre-push)
```

Supported: Python (stdlib tokenizer), JS/TS, Go, Rust, Java/Kotlin/C#/Swift/Scala/Dart, C/C++/ObjC,
Ruby, PHP, shell (generic lexer).

Reading the numbers:
- **Volume (V)** = N·log2(n): roughly how much a reader has to take in. Compare files with each other,
  or a file with itself over time. Absolute thresholds don't mean much across languages.
- **Difficulty (D)**: rises when the same operands are reused across many operators. Dense logic scores high.
- **Bugs (B = V/3000)**: a classic rough estimate, only useful for comparing.
- For a refactor, a negative ΔV with the same behaviour is a good sign. A large positive ΔV for a small
  feature suggests overengineering.

When you propose two implementations, run it on both and report the numbers.
