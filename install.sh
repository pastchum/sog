#!/usr/bin/env bash
# sog bootstrap. Usage:
#   git clone <your-sog-repo> ~/.sog && ~/.sog/install.sh                 # detected agents
#   ~/.sog/install.sh --hosts claude,codex,opencode,cursor               # explicit
#   ~/.sog/install.sh --uninstall | --dry-run | --allow-subagents
set -euo pipefail
here="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
command -v python3 >/dev/null || { echo "sog needs python3 (3.8+)"; exit 1; }
command -v git >/dev/null || { echo "sog needs git"; exit 1; }
python3 - <<'PY' || { echo "sog needs python 3.8+"; exit 1; }
import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)
PY
command -v gh >/dev/null || echo "note: gh (GitHub CLI) not found — needed for \`sog xray <PR>\`"
SOG_HOME="$here" exec python3 "$here/lib/sog/install.py" "$@"
