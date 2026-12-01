#!/usr/bin/env bash
# sog: print the repo's base branch (origin/HEAD, else main/master/develop)
# usage: sog run base-branch
set -euo pipefail
if [ -n "${SOG_BASE_BRANCH:-}" ]; then echo "$SOG_BASE_BRANCH"; exit 0; fi
ref=$(git symbolic-ref --quiet refs/remotes/origin/HEAD 2>/dev/null || true)
if [ -n "$ref" ]; then echo "${ref#refs/remotes/}"; exit 0; fi
for b in origin/main origin/master main master origin/develop develop; do
  git rev-parse --verify --quiet "$b" >/dev/null && { echo "$b"; exit 0; }
done
echo HEAD
