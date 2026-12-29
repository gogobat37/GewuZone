#!/bin/sh
set -eu
DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
if [ -f "$DIR/../../gewu" ]; then
  ROOT="$(CDPATH= cd -- "$DIR/../.." && pwd)"
else
  ROOT="$(CDPATH= cd -- "$DIR/.." && pwd)"
fi
if [ -x "$ROOT/.runtime/install-env/venv/bin/python" ]; then
  exec "$ROOT/.runtime/install-env/venv/bin/python" -I -X utf8 -B "$DIR/gewu_space.py" "$@"
fi
exec python3 -I -X utf8 -B "$DIR/gewu_space.py" "$@"
