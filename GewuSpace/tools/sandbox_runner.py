#!/usr/bin/env python3
"""Dual-layer pack execution sandbox: L2 Ring 3 `bwrap --unshare-all` (container) + L1 `addaudithook` (bare-metal).

Batch 3 (SYS-Track-B) isolation runner (Python 3.9+ stdlib only):
- Container mode (L2 hardware sandbox, fail-closed):
  * Runs unprivileged `bwrap --unshare-all --die-with-parent --uid 1001 --gid 1001 --clearenv`.
  * Physical network removal (ENETUNREACH), `/volumes` and `/opt/gewu/harness-home` completely absent
    from mount namespace, read-only pack & shared `uv` virtualenv (`--ro-bind`), writable `/work/out`.
  * Enforces `RLIMIT_AS` (memory), `RLIMIT_NPROC` (anti-fork-bomb), `RLIMIT_FSIZE`, and hard timeout
    with process-group cleanup (`os.killpg`).
- Output verification & recovery:
  * Rejects ANY symlink or special file created inside `/work/out` (`E_SANDBOX_ARTIFACT_SYMLINK`)
    and aborts recovery atomically.
  * Strips executable bits (`0664`) before moving outputs to target domain's `60-workbench/wb-<run_id>/`.
  * Enforces `<= 4096 Bytes` inline stdout cap and offloads full logs to `wb-<run_id>/logs/stdout.log`.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

SANDBOX_SCHEMA = "gewu.pack-run/v1"
_MAX_ARTIFACT_FILES = 256
_MAX_ARTIFACT_TOTAL_BYTES = 128 * 1024 * 1024


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def _load_sibling(cache_name: str, filename: str) -> Any:
    p = Path(__file__).resolve().parent / filename
    if not p.is_file() or _is_link(p):
        return None
    cached = sys.modules.get(cache_name)
    if cached is not None and getattr(cached, "__file__", "") == str(p):
        return cached
    sp = importlib.util.spec_from_file_location(cache_name, str(p))
    if sp is None or sp.loader is None:
        return None
    mod = importlib.util.module_from_spec(sp)
    sys.modules[cache_name] = mod
    sp.loader.exec_module(mod)
    return mod


def _scrub_env(has_venv: bool) -> Dict[str, str]:
    """Return a clean minimal environment with ALL host/container credentials stripped."""
    return {
        "PATH": ("/opt/pack-env/bin:/usr/bin:/bin" if has_venv else "/usr/bin:/bin"),
        "HOME": "/tmp",
        "TMPDIR": "/tmp",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "GEWU_SANDBOX_IN": "/work/in",
        "GEWU_SANDBOX_OUT": "/work/out",
        "GEWU_SANDBOX_MODE": "ring3_bwrap",
    }


def _safe_path_under(base_dir: Path, raw_path: str, *, label: str) -> Path:
    s = str(raw_path or "").strip()
    if not s or "\x00" in s:
        raise ValueError(f"E_INVALID_PATH: {label} 不能为空或包含空字节")
    base_real = base_dir.resolve()
    p = Path(s) if Path(s).is_absolute() else (base_real / s)
    if ".." in Path(s).parts:
        raise ValueError(f"E_PATH_TRAVERSAL: {label} 禁止包含父级遍历 '..'")
    # Check ancestor symlinks from base_real down to p
    try:
        rel_parts = p.relative_to(base_real).parts
    except ValueError:
        try:
            rel_parts = p.resolve().relative_to(base_real).parts
        except ValueError as exc:
            raise ValueError(f"E_PATH_TRAVERSAL: {label} 必须位于当前数据卷根目录内") from exc
    cur = base_real
    for pt in rel_parts:
        if pt in ("", ".", ".."):
            raise ValueError(f"E_PATH_TRAVERSAL: {label} 包含非法路径段")
        cur = cur / pt
        if _is_link(cur):
            raise ValueError(f"E_SYMLINK_REFUSED: {label} 禁止包含符号链接 '{pt}'")
    resolved = cur.resolve()
    if resolved != base_real and base_real not in resolved.parents:
        raise ValueError(f"E_PATH_TRAVERSAL: {label} 越出当前数据卷边界")
    return resolved


def _resolve_target_workbench(data_root: Path, domain_id: str, project_id: str, run_id: str) -> Path:
    dom_s = str(domain_id or "").strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", dom_s):
        raise ValueError(f"E_INVALID_DOMAIN_ID: 非法业务域标识 '{dom_s}'")
    proj_s = str(project_id or "").strip()
    if proj_s:
        if "/" in proj_s or "\\" in proj_s or ".." in proj_s or "\x00" in proj_s or proj_s.startswith("."):
            raise ValueError(f"E_INVALID_PROJECT_ID: 非法项目标识 '{proj_s}'")
        if not re.fullmatch(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff._-]{0,127}", proj_s):
            raise ValueError(f"E_INVALID_PROJECT_ID: 非法项目标识 '{proj_s}'")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", str(run_id or "")):
        raise ValueError("E_INVALID_RUN_ID: 非法运行标识")
    droot_real = data_root.resolve()
    dvol = droot_real / f"{dom_s}-data"
    if _is_link(dvol):
        raise ValueError(f"E_SYMLINK_REFUSED: 数据卷目录禁止符号链接 '{dom_s}-data'")
    if proj_s:
        wb_base = dvol / "50-projects" / proj_s / ("K02-workbench" if dom_s == "GewuResearch" else "60-workbench")
    else:
        wb_base = dvol / "60-workbench"
    for anc in (dvol, wb_base.parent, wb_base):
        if anc.exists() and _is_link(anc):
            raise ValueError(f"E_SYMLINK_REFUSED: 工作台路径禁止符号链接 '{anc.name}'")
    if not wb_base.is_dir():
        wb_base.mkdir(parents=True, exist_ok=True)
    out_dir = wb_base / f"wb-{run_id}"
    if out_dir.exists() and _is_link(out_dir):
        raise ValueError("E_SYMLINK_REFUSED: 输出工作台禁止符号链接")
    out_dir.mkdir(parents=True, exist_ok=True)
    if droot_real not in out_dir.resolve().parents:
        raise ValueError("E_PATH_TRAVERSAL: 输出工作台越出数据卷根目录")
    return out_dir


def _validate_and_collect_outputs(out_dir: Path) -> Tuple[bool, str, List[Path]]:
    """Fail-closed validation of sandbox outputs: zero symlinks, zero special files, bounded size."""
    files: List[Path] = []
    total_bytes = 0
    out_real = out_dir.resolve()
    for cur, dnames, fnames in os.walk(out_dir, topdown=True, followlinks=False):
        cp = Path(cur)
        for dn in list(dnames):
            dp = cp / dn
            if _is_link(dp):
                return False, f"E_SANDBOX_ARTIFACT_SYMLINK: 沙箱产物含非法符号链接目录 '{dp.relative_to(out_dir).as_posix()}'", []
        for fn in sorted(fnames):
            fp = cp / fn
            rel = fp.relative_to(out_dir).as_posix()
            if _is_link(fp):
                return False, f"E_SANDBOX_ARTIFACT_SYMLINK: 沙箱产物含非法符号链接文件 '{rel}'", []
            try:
                st = fp.lstat()
            except OSError as exc:
                return False, f"E_SANDBOX_ARTIFACT_STAT: 无法读取产物属性 '{rel}' ({exc})", []
            if not stat.S_ISREG(st.st_mode):
                return False, f"E_SANDBOX_ARTIFACT_SPECIAL: 沙箱产物含非法特殊文件 '{rel}'", []
            if out_real not in fp.resolve().parents:
                return False, f"E_SANDBOX_ARTIFACT_TRAVERSAL: 产物路径越出沙箱输出目录 '{rel}'", []
            files.append(fp)
            total_bytes += int(st.st_size)
            if len(files) > _MAX_ARTIFACT_FILES:
                return False, f"E_SANDBOX_ARTIFACT_LIMIT: 沙箱产物数量超出上限（>{_MAX_ARTIFACT_FILES}）", []
            if total_bytes > _MAX_ARTIFACT_TOTAL_BYTES:
                return False, f"E_SANDBOX_ARTIFACT_LIMIT: 沙箱产物总大小超出上限（>{_MAX_ARTIFACT_TOTAL_BYTES} 字节）", []
    return True, "", files


def _build_bwrap_cmd(
    pack_dir: Path,
    env_dir: Optional[Path],
    in_dir: Path,
    out_dir: Path,
    entry_cmd: Sequence[str],
    extra_args: Sequence[str],
    *,
    max_memory_mb: int,
    max_nproc: int,
) -> List[str]:
    bwrap = shutil.which("bwrap") or "/usr/bin/bwrap"
    prlimit = shutil.which("prlimit") or "/usr/bin/prlimit"
    if not Path(bwrap).is_file():
        raise RuntimeError("E_SANDBOX_UNAVAILABLE: 容器缺少 bubblewrap (bwrap)，拒绝降级裸跑")

    cmd: List[str] = [
        bwrap,
        "--unshare-all",
        "--die-with-parent",
        "--uid", "1001",
        "--gid", "1001",
        "--clearenv",
        "--ro-bind", "/usr", "/usr",
        "--ro-bind", "/lib", "/lib",
        "--symlink", "usr/lib", "/lib64",
        "--symlink", "usr/bin", "/bin",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--ro-bind", str(pack_dir.resolve()), "/opt/pack",
        "--ro-bind", str(in_dir.resolve()), "/work/in",
        "--bind", str(out_dir.resolve()), "/work/out",
        "--chdir", "/opt/pack",
    ]
    if env_dir is not None and env_dir.is_dir():
        cmd.extend(["--ro-bind", str(env_dir.resolve()), "/opt/pack-env"])

    for k, v in _scrub_env(env_dir is not None and env_dir.is_dir()).items():
        cmd.extend(["--setenv", k, v])

    # Rewrite python executable to isolated pack-env python when a venv is attached
    exec_cmd = list(entry_cmd)
    if env_dir is not None and env_dir.is_dir() and exec_cmd and Path(exec_cmd[0]).name.startswith("python"):
        exec_cmd[0] = "/opt/pack-env/bin/python"

    # Enforce hard memory, file-size and anti-fork-bomb limits inside sandbox
    if Path(prlimit).is_file():
        as_bytes = max_memory_mb * 1024 * 1024
        fsize_bytes = 64 * 1024 * 1024
        cmd.extend([
            "--",
            "/usr/bin/prlimit",
            f"--as={as_bytes}",
            f"--fsize={fsize_bytes}",
            f"--nproc={max_nproc}",
            "--",
            *exec_cmd,
            *extra_args,
        ])
    else:
        cmd.extend(["--", *exec_cmd, *extra_args])
    return cmd


def _build_l1_python_cmd(
    pack_dir: Path,
    in_dir: Path,
    out_dir: Path,
    entry_cmd: Sequence[str],
    extra_args: Sequence[str],
) -> Tuple[List[str], Dict[str, str]]:
    """Bare-metal L1 process baseline with CPython sys.addaudithook network/subprocess guard."""
    if not entry_cmd or not Path(entry_cmd[0]).name.startswith("python") or len(entry_cmd) < 2:
        raise RuntimeError("E_L1_PYTHON_ONLY: 裸机 L1 沙箱仅支持 Python 入口脚本，非 Python 包须在 Docker L2 沙箱中运行")
    raw_script = str(entry_cmd[1] or "").strip().replace("\\", "/")
    if not raw_script or raw_script.startswith("/") or ".." in raw_script.split("/"):
        raise RuntimeError(f"E_PACK_ENTRYPOINT_ESCAPE: 禁止包外入口脚本路径 '{entry_cmd[1]}'")
    pack_real = pack_dir.resolve()
    cur_chk = pack_dir
    for seg in [s for s in raw_script.split("/") if s and s != "."]:
        cur_chk = cur_chk / seg
        if _is_link(cur_chk):
            raise RuntimeError(f"E_PACK_ENTRYPOINT_ESCAPE: 入口脚本路径含符号链接 '{entry_cmd[1]}'")
    script_p = cur_chk.resolve()
    if pack_real not in script_p.parents or not script_p.is_file():
        raise RuntimeError(f"E_PACK_ENTRYPOINT_ESCAPE: 入口脚本不存在或越出包目录 '{entry_cmd[1]}'")
    bootstrap = (
        "import runpy, sys\n"
        "_BLOCKED = {"
        "'socket.connect', 'socket.bind', 'socket.sendto', 'socket.sendmsg', "
        "'subprocess.Popen', 'os.system', 'os.popen', 'os.posix_spawn', 'os.posix_spawnp', "
        "'os.fork', 'os.forkpty', 'os.exec', 'os.spawn', 'ctypes.dlopen'"
        "}\n"
        "def _h(ev, args):\n"
        "    if ev in _BLOCKED:\n"
        "        raise PermissionError(f'E_L1_SANDBOX_BLOCKED: {ev}')\n"
        "sys.addaudithook(_h)\n"
        "sys.argv = sys.argv[1:]\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(out_dir),
        "TMPDIR": str(out_dir),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "GEWU_SANDBOX_IN": str(in_dir.resolve()),
        "GEWU_SANDBOX_OUT": str(out_dir.resolve()),
        "GEWU_SANDBOX_MODE": "l1_audithook",
    }
    return [sys.executable, "-I", "-X", "utf8", "-B", "-c", bootstrap, str(script_p), *entry_cmd[2:], *extra_args], env


def run_pack_sandboxed(
    ws_root: Path,
    data_root: Path,
    overlay_root: Path,
    runtime_root: Path,
    pack_id: str,
    entrypoint: str,
    *,
    input_files: Sequence[str] = (),
    extra_args: Sequence[str] = (),
    domain_id: str = "GewuResearch",
    project_id: str = "",
) -> Tuple[int, Dict[str, Any]]:
    t0 = time.perf_counter()
    ov = _load_sibling("gewu_sb_ov", "overlay_registry.py")
    reg = ov.load_overlay_registry(overlay_root) if ov is not None else {"packs": {}}
    ent = (reg.get("packs") or {}).get(pack_id)
    if not isinstance(ent, Mapping):
        return 2, {"schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "error_code": "E_PACK_NOT_FOUND", "message": f"未找到技能包 '{pack_id}'"}
    st = str(ent.get("status") or "draft").strip().lower()
    if st != "approved":
        return 2, {"schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "error_code": "E_PACK_NOT_APPROVED", "message": f"技能包 '{pack_id}' 状态为 '{st}'，未批准前禁止执行"}

    granted = [str(g).strip() for g in (ent.get("granted_domains") or []) if str(g).strip()]
    if not granted or ("*" not in granted and domain_id.casefold() not in {g.casefold() for g in granted}):
        return 2, {"schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "error_code": "E_PACK_DOMAIN_DENIED", "message": f"技能包 '{pack_id}' 未授权给业务域 '{domain_id}'"}

    eps = ent.get("entrypoints") if isinstance(ent.get("entrypoints"), Mapping) else {}
    ep_cfg = eps.get(entrypoint)
    if not isinstance(ep_cfg, Mapping):
        return 2, {"schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "error_code": "E_PACK_ENTRYPOINT_NOT_FOUND", "message": f"技能包 '{pack_id}' 无入口 '{entrypoint}'（可选：{sorted(eps.keys())}）"}

    pack_dir = (overlay_root / "packs" / pack_id).resolve()
    if not pack_dir.is_dir() or _is_link(pack_dir):
        return 2, {"schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "error_code": "E_PACK_DIR_MISSING", "message": f"技能包目录缺失：{pack_id}"}

    sb_pol = ent.get("sandbox_policy") if isinstance(ent.get("sandbox_policy"), Mapping) else {}
    max_mem_mb = int(sb_pol.get("max_memory_mb") or 1024)
    max_inline = int(sb_pol.get("max_stdout_inline_bytes") or 4096)
    max_nproc = int(sb_pol.get("max_nproc") or 48)
    timeout_sec = int(ep_cfg.get("timeout_sec") or 120)

    env_sha = str(ent.get("env_sha16") or "").strip()
    env_dir = (runtime_root / "pack-envs" / env_sha) if env_sha else None
    if env_dir is not None and not env_dir.is_dir():
        env_dir = None

    run_id = f"{pack_id[:16]}-{secrets.token_hex(4)}"
    is_container = str(os.environ.get("GEWU_RUNTIME_MODE") or "").strip().lower() == "container" or Path("/.dockerenv").is_file()
    sandbox_mode = "ring3_bwrap" if is_container else "l1_audithook"

    wb_tmp = Path(tempfile.mkdtemp(prefix=f"gewu-wb-{run_id}-", dir="/tmp"))
    in_dir = wb_tmp / "in"
    out_dir = wb_tmp / "out"
    in_dir.mkdir(mode=0o755)
    out_dir.mkdir(mode=0o755)

    try:
        copied_inputs: List[str] = []
        for raw_in in input_files:
            s_in = str(raw_in).strip()
            if not s_in:
                continue
            try:
                p_in = _safe_path_under(data_root, s_in, label="沙箱输入文件")
            except ValueError as exc:
                msg = str(exc)
                ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") else "E_INPUT_PATH_DENIED"
                return 2, {"schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "error_code": ec, "message": msg}
            if _is_link(p_in) or not p_in.is_file():
                return 2, {"schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "error_code": "E_INPUT_NOT_FOUND", "message": f"输入文件不存在或为符号链接：{Path(s_in).name}"}
            # Copy ONLY the named input file into isolated /work/in
            dst_in = in_dir / p_in.name
            shutil.copy2(p_in, dst_in)
            copied_inputs.append(p_in.name)

        try:
            if is_container:
                cmd = _build_bwrap_cmd(
                    pack_dir, env_dir, in_dir, out_dir,
                    ep_cfg["command"], extra_args,
                    max_memory_mb=max_mem_mb, max_nproc=max_nproc,
                )
                run_env: Optional[Dict[str, str]] = {}
                cwd_p = str(pack_dir)
            else:
                cmd, run_env = _build_l1_python_cmd(pack_dir, in_dir, out_dir, ep_cfg["command"], extra_args)
                cwd_p = str(pack_dir)
        except RuntimeError as exc:
            err_s = str(exc)
            err_c = err_s.split(":", 1)[0].strip() if ":" in err_s else "E_SANDBOX_BUILD_FAILED"
            return 2, {
                "schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "entrypoint": entrypoint,
                "sandbox_mode": sandbox_mode, "error_code": err_c,
                "message": err_s, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        timed_out = False
        proc = subprocess.Popen(
            cmd,
            cwd=cwd_p,
            env=run_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            raw_out, raw_err = proc.communicate(timeout=timeout_sec)
            rc = int(proc.returncode or 0)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                proc.kill()
            raw_out, raw_err = proc.communicate()
            rc = 124

        stdout_s = raw_out.decode("utf-8", errors="replace")
        stderr_s = raw_err.decode("utf-8", errors="replace")

        # Validate outputs before touching gewu-data workbench
        ok_out, out_err, valid_files = _validate_and_collect_outputs(out_dir)
        if not ok_out:
            return 2, {
                "schema": SANDBOX_SCHEMA, "ok": False, "pack_id": pack_id, "entrypoint": entrypoint,
                "sandbox_mode": sandbox_mode, "error_code": out_err.split(":", 1)[0],
                "message": out_err, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        droot_res = data_root.resolve()
        target_wb = _resolve_target_workbench(droot_res, domain_id, project_id, run_id)
        recovered_rels: List[str] = []
        for src_f in valid_files:
            rel_f = src_f.relative_to(out_dir)
            dst_f = target_wb / rel_f
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)
            # Strip executable bits strictly (0664)
            try:
                os.chmod(dst_f, 0o664)
            except OSError:
                pass
            recovered_rels.append(dst_f.relative_to(droot_res).as_posix())

        stdout_bytes = stdout_s.encode("utf-8")
        offloaded = len(stdout_bytes) > max_inline
        stdout_log_rel = ""
        if offloaded:
            logs_d = target_wb / "logs"
            logs_d.mkdir(parents=True, exist_ok=True)
            log_p = logs_d / "stdout.log"
            log_p.write_text(stdout_s, encoding="utf-8")
            try:
                os.chmod(log_p, 0o664)
            except OSError:
                pass
            stdout_log_rel = log_p.relative_to(droot_res).as_posix()
            inline_stdout = stdout_bytes[:max_inline].decode("utf-8", errors="ignore")
        else:
            inline_stdout = stdout_s

        stderr_bytes = stderr_s.encode("utf-8")
        inline_stderr = stderr_bytes[:2048].decode("utf-8", errors="ignore")

        return (0 if (rc == 0 and not timed_out) else 2), {
            "schema": SANDBOX_SCHEMA,
            "ok": (rc == 0 and not timed_out),
            "pack_id": pack_id,
            "entrypoint": entrypoint,
            "sandbox_mode": sandbox_mode,
            "exit_code": rc,
            "timed_out": timed_out,
            "inputs": copied_inputs,
            "artifacts": recovered_rels,
            "workbench_rel": target_wb.relative_to(droot_res).as_posix(),
            "stdout": inline_stdout,
            "stdout_offloaded": offloaded,
            "stdout_total_bytes": len(stdout_bytes),
            **({"stdout_log_rel": stdout_log_rel} if stdout_log_rel else {}),
            **({"stderr": inline_stderr} if inline_stderr else {}),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    finally:
        try:
            for cur_d, d_names, f_names in os.walk(wb_tmp, topdown=True, followlinks=False):
                cp_d = Path(cur_d)
                if not _is_link(cp_d):
                    try:
                        os.chmod(cp_d, 0o700)
                    except OSError:
                        pass
                for dn_i in d_names:
                    dp_i = cp_d / dn_i
                    if not _is_link(dp_i):
                        try:
                            os.chmod(dp_i, 0o700)
                        except OSError:
                            pass
                for fn_i in f_names:
                    fp_i = cp_d / fn_i
                    if not _is_link(fp_i):
                        try:
                            os.chmod(fp_i, 0o600)
                        except OSError:
                            pass
        except OSError:
            pass
        shutil.rmtree(wb_tmp, ignore_errors=True)
