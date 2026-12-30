#!/usr/bin/env python3
"""SYS-d8494f1b: Regression tests for Windows sandbox ACL-safe temporary directory cleanup."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
from typing import Any
from unittest import mock


def _load_mod(tag: str, path: Path) -> Any:
    sp = importlib.util.spec_from_file_location(tag, str(path))
    assert sp is not None and sp.loader is not None, f"Cannot load {path}"
    mod = importlib.util.module_from_spec(sp)
    sys.modules[tag] = mod
    sp.loader.exec_module(mod)
    return mod


def _load_substrate_gates(ws_root: Path) -> Any:
    sub_dir = str((ws_root / "GewuForge/substrate").resolve())
    saved_path = list(sys.path)
    saved_mods = {k: v for k, v in sys.modules.items() if k == "kernel" or k.startswith("kernel.")}
    try:
        for k in list(saved_mods):
            sys.modules.pop(k, None)
        sys.path.insert(0, sub_dir)
        import kernel.gates as gmod  # type: ignore[import-not-found]
        return gmod
    finally:
        for k in list(sys.modules):
            if k == "kernel" or k.startswith("kernel."):
                sys.modules.pop(k, None)
        sys.modules.update(saved_mods)
        sys.path[:] = saved_path


def _assert_safe_ctx_behavior(ctx_fn: Any, label: str) -> None:
    # 1. Normal cleanup including read-only files/subdirs & symlink target safety
    outside_f = Path(tempfile.mkdtemp(prefix="gw-sym-target-")) / "target.txt"
    outside_f.write_text("keep", encoding="utf-8")
    os.chmod(outside_f, 0o444)
    try:
        created = ""
        with ctx_fn(prefix="gw-ro-test-") as td:
            created = td
            sub = Path(td) / "nested"
            sub.mkdir()
            ro_file = sub / "readonly.txt"
            ro_file.write_text("locked", encoding="utf-8")
            os.chmod(ro_file, 0o444)
            os.chmod(sub, 0o500)
            if os.name != "nt":
                os.symlink(str(outside_f), str(Path(td) / "ext_link.txt"))
        assert not os.path.exists(created), f"{label}: failed to clean up read-only tree {created}"
        assert stat.S_IMODE(outside_f.stat().st_mode) == 0o444, f"{label}: symlink target permissions mutated"
    finally:
        try:
            os.chmod(outside_f, 0o600)
        except OSError:
            pass
        shutil.rmtree(outside_f.parent, ignore_errors=True)

    # 2. Simulated Windows DSH sandbox ACL: both rmtree and os.chmod raise PermissionError
    real_rmtree = shutil.rmtree
    leaked_dir = ""

    def _deny_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        if not kwargs.get("ignore_errors"):
            raise PermissionError(5, "Access is denied", str(path))
        # Simulate ignore_errors=True silently leaving the DENY-DC directory behind
        return None

    def _deny_chmod(path: Any, mode: int, *args: Any, **kwargs: Any) -> None:
        raise PermissionError(5, "Access is denied", str(path))

    try:
        with mock.patch("shutil.rmtree", side_effect=_deny_rmtree), mock.patch("os.chmod", side_effect=_deny_chmod):
            with ctx_fn(prefix="gw-dsh-acl-") as td:
                leaked_dir = td
                (Path(td) / "probe.txt").write_text("ok", encoding="utf-8")
    finally:
        if leaked_dir and os.path.exists(leaked_dir):
            real_rmtree(leaked_dir, ignore_errors=True)


def run_safe_temp_dir_suite(ws_root: Path) -> None:
    # 1. Static guard: zero TemporaryDirectory left in production source trees
    for rel_dir in ("GewuForge/substrate", "GewuForge/workshop", "GewuSpace/tools", "GewuSpace/services"):
        base = ws_root / rel_dir
        for py in sorted(base.rglob("*.py")):
            txt = py.read_text(encoding="utf-8")
            assert "TemporaryDirectory(" not in txt, f"Residual TemporaryDirectory in {py.relative_to(ws_root)}"

    # 2. Test kernel gates._safe_temp_dir, _common.safe_temp_dir, volume_git._safe_temp_dir
    gmod = _load_substrate_gates(ws_root)
    cmod = _load_mod("gewu_test_common", ws_root / "GewuSpace/tools/_common.py")
    vmod = _load_mod("gewu_test_vgit", ws_root / "GewuSpace/tools/std-ops/volume_git.py")

    _assert_safe_ctx_behavior(gmod._safe_temp_dir, "kernel.gates._safe_temp_dir")
    _assert_safe_ctx_behavior(cmod.safe_temp_dir, "_common.safe_temp_dir")
    _assert_safe_ctx_behavior(vmod._safe_temp_dir, "volume_git._safe_temp_dir")

    # 3. End-to-end GateEngine._run_ro_hook under simulated DSH DENY-DC PermissionError
    work_root = Path(tempfile.mkdtemp(prefix="gw-hook-e2e-"))
    real_rmtree = shutil.rmtree
    created_temp_dirs: list[str] = []
    real_mkdtemp = tempfile.mkdtemp
    try:
        dom_dir = work_root / "MockDomain"
        hook_dir = dom_dir / "hooks"
        scope_dir = work_root / "scope"
        hook_dir.mkdir(parents=True)
        scope_dir.mkdir(parents=True)
        hook_py = hook_dir / "check_ok.py"
        hook_py.write_text(
            "import json, sys\nprint(json.dumps({'passed': True, 'checked': True}))\n",
            encoding="utf-8",
        )

        class _DummyStore:
            scope_root = scope_dir
            system_dir_name = "90-system"
            snapshot_ignore_dirs: tuple[str, ...] = ()
            objects: dict[str, Any] = {}

        eng = object.__new__(gmod.GateEngine)
        eng.domain_root = dom_dir
        eng.store = _DummyStore()

        def _track_mkdtemp(*args: Any, **kwargs: Any) -> str:
            d = real_mkdtemp(*args, **kwargs)
            created_temp_dirs.append(d)
            return d

        def _deny_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
            if not kwargs.get("ignore_errors"):
                raise PermissionError(5, "Access is denied", str(path))
            return None

        def _deny_chmod(path: Any, mode: int, *args: Any, **kwargs: Any) -> None:
            raise PermissionError(5, "Access is denied", str(path))

        real_chmod = os.chmod

        def _deny_chmod_on_temp_roots(path: Any, mode: int, *args: Any, **kwargs: Any) -> None:
            p_str = os.fspath(path)
            if os.path.basename(p_str).startswith(("gw-ro-hook-", "gw-ro-snap-")):
                raise PermissionError(5, "Access is denied", p_str)
            real_chmod(path, mode, *args, **kwargs)

        # Case A: prebuilt_snap path (gate --mode check direct_ro=True) with ALL rmtree/chmod denied
        with (
            mock.patch.object(gmod.tempfile, "mkdtemp", side_effect=_track_mkdtemp),
            mock.patch.object(gmod.shutil, "rmtree", side_effect=_deny_rmtree),
            mock.patch.object(gmod.os, "chmod", side_effect=_deny_chmod),
        ):
            res_a = eng._run_ro_hook("hooks/check_ok.py", 15, None, prebuilt_snap=scope_dir)
        assert res_a.get("passed") is True, f"_run_ro_hook(prebuilt_snap) failed under DSH ACL mock: {res_a}"
        assert res_a.get("checked") is True, f"Unexpected hook payload: {res_a}"

        # Case B: _prepare_ro_snapshot + _run_ro_hook path with temp-root chmod/rmtree denied
        with (
            mock.patch.object(gmod.tempfile, "mkdtemp", side_effect=_track_mkdtemp),
            mock.patch.object(gmod.shutil, "rmtree", side_effect=_deny_rmtree),
            mock.patch.object(gmod.os, "chmod", side_effect=_deny_chmod_on_temp_roots),
        ):
            res_b = eng._run_ro_hook("hooks/check_ok.py", 15, None)
        assert res_b.get("passed") is True, f"_run_ro_hook(snapshot) failed under DSH ACL mock: {res_b}"
        assert res_b.get("checked") is True, f"Unexpected snapshot hook payload: {res_b}"
    finally:
        for d in created_temp_dirs:
            if os.path.exists(d):
                real_rmtree(d, ignore_errors=True)
        real_rmtree(work_root, ignore_errors=True)


if __name__ == "__main__":
    ws = Path(__file__).resolve().parents[2]
    run_safe_temp_dir_suite(ws)
    print("PASS: test_safe_temp_dir")
