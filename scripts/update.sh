#!/usr/bin/env bash
# Seamless kit updater.
#
# kit is installed as an EDITABLE uv tool, so the installed `kit` imports straight
# from this working tree. That means: code edits are LIVE immediately — no reinstall
# needed, and reinstalling would needlessly rebuild the venv (and could disrupt a
# script that is calling `kit` right now).
#
# A reinstall is only required when:
#   1. the install is NOT editable (fresh machine, or installed from git), or
#   2. dependencies in pyproject.toml changed since the last install.
#
# This script reinstalls ONLY in those cases. Otherwise it's a no-op.
#
# Flags:
#   --force   reinstall regardless (use after manual venv breakage)
#   --check   report state and exit without changing anything
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MARKER="${REPO_DIR}/.kit-deps.hash"
FORCE=0
CHECK=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --check) CHECK=1 ;;
  esac
done

# Hash only the dependency-relevant parts of pyproject.toml (deps + optional-deps + uv.sources).
deps_hash() {
  python3 - "$REPO_DIR/pyproject.toml" <<'PY'
import sys, tomllib, hashlib
data = tomllib.load(open(sys.argv[1], "rb"))
proj = data.get("project", {})
relevant = {
    "dependencies": proj.get("dependencies", []),
    "optional-dependencies": proj.get("optional-dependencies", {}),
    "uv-sources": data.get("tool", {}).get("uv", {}).get("sources", {}),
}
print(hashlib.sha256(repr(relevant).encode()).hexdigest())
PY
}

# Is the installed `kit` editable and pointing at THIS repo?
is_editable() {
  local mod
  mod="$(cd /tmp && kit_python -c 'import assistant_tools, sys; sys.stdout.write(assistant_tools.__file__)' 2>/dev/null || true)"
  [[ "$mod" == "$REPO_DIR/"* ]]
}

# Python interpreter behind the installed `kit`.
kit_python() {
  "${KIT_PYTHON:-/home/iter/.local/share/uv/tools/assistant-tools/bin/python3}" "$@"
}

CUR_HASH="$(deps_hash)"
OLD_HASH="$(cat "$MARKER" 2>/dev/null || echo "")"

editable="no"
if is_editable; then editable="yes"; fi

if [[ "$CHECK" == "1" ]]; then
  echo "repo:       $REPO_DIR"
  echo "editable:   $editable"
  echo "deps hash:  $CUR_HASH"
  echo "saved hash: ${OLD_HASH:-<none>}"
  if [[ "$editable" == "yes" && "$CUR_HASH" == "$OLD_HASH" ]]; then
    echo "verdict:    up-to-date (code edits are live, deps unchanged)"
  else
    echo "verdict:    reinstall recommended"
  fi
  exit 0
fi

need_install=0
if [[ "$FORCE" == "1" ]]; then
  need_install=1
  reason="--force"
elif [[ "$editable" != "yes" ]]; then
  need_install=1
  reason="install is not editable"
elif [[ "$CUR_HASH" != "$OLD_HASH" ]]; then
  need_install=1
  reason="dependencies changed"
fi

if [[ "$need_install" == "0" ]]; then
  echo "kit up-to-date: editable install, deps unchanged. Code edits are already live."
  exit 0
fi

echo "Reinstalling kit (reason: $reason)..."
uv tool install --force --editable "$REPO_DIR"
deps_hash > "$MARKER"
echo "Done. kit now editable from $REPO_DIR — future code edits are live without reinstall."
