#!/usr/bin/env python3
"""Thin compatibility delegate -> `GewuSpace/services/ticket_dispatcher.py` (Phase 1 architectural separation)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

_WS_ROOT = Path(__file__).resolve().parents[2]
_TARGET = _WS_ROOT / "GewuSpace/services/ticket_dispatcher.py"
if not _TARGET.is_file() or _TARGET.is_symlink():
    raise ImportError(f"E_COMPONENT_NOT_INSTALLED: missing {_TARGET.relative_to(_WS_ROOT).as_posix()}")

_CACHE_KEY = "_gewu_relocated_" + "ticket_dispatcher"
_MOD = sys.modules.get(_CACHE_KEY)
if _MOD is None:
    _SPEC = importlib.util.spec_from_file_location(_CACHE_KEY, str(_TARGET))
    if _SPEC is None or _SPEC.loader is None:
        raise ImportError(f"E_LOAD_FAILED: cannot load {_TARGET.name}")
    _MOD = importlib.util.module_from_spec(_SPEC)
    sys.modules[_CACHE_KEY] = _MOD
    _SPEC.loader.exec_module(_MOD)

globals().update({k: v for k, v in _MOD.__dict__.items() if k not in ("__name__", "__file__", "__spec__", "__loader__")})

if __name__ == "__main__":
    _main = getattr(_MOD, "main", None)
    raise SystemExit(int(_main()) if callable(_main) else 0)
