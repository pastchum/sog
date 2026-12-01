#!/usr/bin/env bash
# sog: one-screen map of the repo (languages, top dirs, entrypoints, hot files) cached per commit
# usage: sog run repo-map [--refresh]
set -euo pipefail
root=$(git rev-parse --show-toplevel); cd "$root"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/sog/repo-map/$(basename "$root")-$(git rev-parse --short HEAD).txt"
if [ "${1:-}" != "--refresh" ] && [ -f "$cache" ]; then cat "$cache"; exit 0; fi
mkdir -p "$(dirname "$cache")"
{
  echo "# $(basename "$root") @ $(git rev-parse --short HEAD) ($(git rev-parse --abbrev-ref HEAD))"
  echo; echo "## languages (files)"
  git ls-files | sed -n 's/.*\.\([A-Za-z0-9]*\)$/\1/p' | sort | uniq -c | sort -rn | head -12
  echo; echo "## top-level"
  git ls-files | cut -d/ -f1 | sort | uniq -c | sort -rn | head -20
  echo; echo "## manifests / entrypoints"
  git ls-files | grep -E '(^|/)(package\.json|pyproject\.toml|go\.mod|Cargo\.toml|Makefile|Dockerfile|docker-compose\.ya?ml|main\.(go|py|ts|rs)|index\.(ts|js)|app\.(py|ts))$' | head -30
  echo; echo "## most-changed files (last 200 commits)"
  git log -200 --name-only --format= | grep -v '^$' | sort | uniq -c | sort -rn | head -15
} | tee "$cache"
