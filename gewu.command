#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -x "$ROOT/.runtime/install-env/venv/bin/python" ]; then
  exec "$ROOT/.runtime/install-env/venv/bin/python" -I -X utf8 -B "$ROOT/gewu" "$@"
fi
exec python3 -I -X utf8 -B "$ROOT/gewu" "$@"
