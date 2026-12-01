#!/usr/bin/env bash
# sog: run the tests related to changed files (pytest / vitest / jest / go / cargo), falling back to the full suite
# usage: sog run test-changed [BASE] [-- extra runner args]
set -o pipefail   # no -u: empty arrays break under bash 3.2
here="$(dirname "$0")"
base="${1:-}"; [ "$base" = "--" ] && base=""
extra=(); seen=0; for a in "$@"; do [ $seen = 1 ] && extra+=("$a"); [ "$a" = "--" ] && seen=1; done
files=(); while IFS= read -r f; do files+=("$f"); done < <(bash "$here/changed-files.sh" $base)  # bash 3.2-safe (macOS)
[ ${#files[@]} -eq 0 ] && { echo "no changed files"; exit 0; }
has() { command -v "$1" >/dev/null 2>&1; }
if [ -f go.mod ]; then
  pkgs=$(printf '%s\n' "${files[@]}" | grep '\.go$' | while read -r f; do dirname "$f"; done | sort -u | sed 's#^#./#')
  [ -n "$pkgs" ] && exec go test $pkgs "${extra[@]}"
fi
if [ -f Cargo.toml ]; then exec cargo test "${extra[@]}"; fi
if [ -f package.json ]; then
  js=$(printf '%s\n' "${files[@]}" | grep -E '\.(t|j)sx?$' || true)
  if grep -q '"vitest"' package.json; then exec npx vitest related --run $js "${extra[@]}"; fi
  if grep -q '"jest"' package.json; then exec npx jest --findRelatedTests $js --passWithNoTests "${extra[@]}"; fi
  exec npm test -- "${extra[@]}"
fi
if [ -f pyproject.toml ] || [ -f pytest.ini ] || [ -f setup.cfg ] || ls tests 2>/dev/null | grep -q py; then
  tests=()
  for f in "${files[@]}"; do
    case "$f" in
      *test_*.py|*_test.py) tests+=("$f");;
      *.py) b=$(basename "$f" .py); while read -r t; do tests+=("$t"); done < <(git ls-files "*test_${b}.py" "*${b}_test.py");;
    esac
  done
  if [ ${#tests[@]} -gt 0 ]; then exec python3 -m pytest -q "${tests[@]}" "${extra[@]}"; fi
  exec python3 -m pytest -q "${extra[@]}"
fi
if [ -f Makefile ] && grep -qE '^test:' Makefile; then exec make test; fi
echo "test-changed: couldn't detect a test runner" >&2; exit 2
