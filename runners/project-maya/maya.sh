#!/bin/sh
# strixd project-maya Runner launcher.
#
# Adapted from upstream mw00/project-maya maya.sh (pinned commit
# 51748ca0ee99): the packaged Runner installs the Python server tree
# under /opt/strixd/runners/project-maya/lib/project-maya and must run
# from a read-only /opt as a DynamicUser service, so this launcher runs
# the shipped maya.py with the system Python (3.10+) instead of
# creating a private .venv inside the package directory.
set -eu

script="$0"
case "$script" in
*/*) ;;
*) script="$(command -v "$script" 2>/dev/null || printf '%s' "$0")" ;;
esac
SCRIPT_DIR="$(CDPATH='' cd -- "$(dirname -- "$script")" && pwd)"
LIB_DIR="${PROJECT_MAYA_LIB_DIR:-$SCRIPT_DIR/../lib/project-maya}"
PY="${MAYA_PYTHON:-python3}"

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "ERROR: python3 (3.10+) is required to run project-maya" >&2
  exit 1
fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "ERROR: Python 3.10 or newer is required to run project-maya (found: $("$PY" --version 2>&1))" >&2
  exit 1
fi
if [ ! -f "$LIB_DIR/maya.py" ]; then
  echo "ERROR: shipped project-maya maya.py is missing: $LIB_DIR/maya.py" >&2
  exit 1
fi

# systemd DynamicUser / read-only /opt: give maya.py a writable HOME
# only when the inherited one is missing or not writable. The launcher
# itself never writes to /opt (MAYA_SH also stops maya.py re-execing
# upstream maya.sh to build a .venv).
if [ -z "${HOME:-}" ] || [ ! -w "${HOME:-/nonexistent}" ]; then
  if [ -n "${XDG_STATE_HOME:-}" ]; then
    state_dir="$XDG_STATE_HOME/project-maya"
  elif [ -n "${STATE_DIRECTORY:-}" ]; then
    state_dir="${STATE_DIRECTORY%%:*}/project-maya"
  else
    state_dir="${TMPDIR:-/tmp}/strixd-project-maya-$(id -u)"
  fi
  mkdir -p "$state_dir"
  HOME="$state_dir"
  export HOME
fi

export MAYA_SH=1
export PYTHONDONTWRITEBYTECODE=1
exec "$PY" "$LIB_DIR/maya.py" "$@"
