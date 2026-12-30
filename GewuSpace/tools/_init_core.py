#!/usr/bin/env python3
"""Unified cross-platform initializer core shared by init_mac.sh, init_linux.sh, and init_win.cmd."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from typing import Any, Dict, Iterator, List, Optional, Tuple


@contextmanager
def _safe_temp_dir(prefix: str = "gw-", dir: Optional[str] = None) -> Iterator[str]:
    if _COMMON is not None and hasattr(_COMMON, "safe_temp_dir"):
        with _COMMON.safe_temp_dir(prefix=prefix, dir=dir) as td:
            yield td
        return
    tdir = tempfile.mkdtemp(prefix=prefix, dir=dir)
    try:
        yield tdir
    finally:
        try:
            shutil.rmtree(tdir, ignore_errors=True)
        except OSError:
            pass


def _load_common():
    cp = Path(__file__).resolve().parent / "_common.py"
    if not cp.is_file() or cp.is_symlink():
        return None
    sp = importlib.util.spec_from_file_location("gewu_init_core_common", str(cp))
    if sp is None or sp.loader is None:
        return None
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


_COMMON = _load_common()

SKIP_SCAN_DIRS = frozenset(
    {
        "GewuSpace",
        "GewuTrack",
        "wstools",
        "ObPack",
        "volumes",
        "packages",
        "packs",
        "vendor",
        "demo",
        "build",
        "dist",
        "logs",
        "backups",
        "instances",
        "outputs",
    }
)

_PKG_RE = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
    r"(?:\[[A-Za-z0-9][A-Za-z0-9._-]*(?:\s*,\s*[A-Za-z0-9][A-Za-z0-9._-]*)*\])?"
    r"(?:\s*(?:===|==|!=|<=|>=|~=|<|>)\s*[A-Za-z0-9.*+!_-]+(?:\s*,\s*(?:===|==|!=|<=|>=|~=|<|>)\s*[A-Za-z0-9.*+!_-]+)*)?"
)

MINGIT_VERSION = "2.56.1"
MINGIT_TAG = "v2.56.1.windows.1"
MINGIT_SPECS = {
    "x86_64": ("MinGit-2.56.1-64-bit.zip", "4a92850b6e917da4fd010669b614b55dccf5b0ec333a534cc4be4700dfefdafd"),
    "arm64": ("MinGit-2.56.1-arm64.zip", "96571e442e90523a90e5fd8661b4c4e43bc192910f3c6db938816e6955b4cc8c"),
}
MINGIT_MIRRORS = (
    f"https://repo.huaweicloud.com/git-for-windows/{MINGIT_TAG}",
    f"https://registry.npmmirror.com/-/binary/git-for-windows/{MINGIT_TAG}",
    f"https://github.com/git-for-windows/git/releases/download/{MINGIT_TAG}",
)


def is_link(path: Path) -> bool:
    if _COMMON is not None and hasattr(_COMMON, "is_link_or_junction"):
        return bool(_COMMON.is_link_or_junction(path))
    p = Path(path)
    try:
        if p.is_symlink():
            return True
        return bool(getattr(p.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except (FileNotFoundError, NotADirectoryError, OSError):
        return False


def remove_link(path: Path) -> None:
    if _COMMON is not None and hasattr(_COMMON, "remove_link_or_junction"):
        _COMMON.remove_link_or_junction(path)
        return
    p = Path(path)
    if p.is_symlink() or p.is_file():
        p.unlink()
    else:
        p.rmdir()


def atomic_write(path: Path, text: str) -> None:
    if _COMMON is not None and hasattr(_COMMON, "atomic_write_text"):
        _COMMON.atomic_write_text(path, text)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def redact_payload(obj: Any, ws_root: Path) -> Any:
    if _COMMON is not None and hasattr(_COMMON, "redact_host_paths"):
        return _COMMON.redact_host_paths(obj, ws_root=ws_root, env=os.environ)
    return obj


def notice(msg: str, kind: str = "stage", *, allow_color: bool = True) -> None:
    clean = "".join(c if c.isprintable() else " " for c in str(msg))
    colors = {"title": "1;7", "stage": "1;36", "success": "1;32", "warn": "33", "error": "1;31"}
    colored = allow_color and sys.stderr.isatty() and os.environ.get("TERM") != "dumb" and "NO_COLOR" not in os.environ
    text = (f"\033[{colors.get(kind, '0')}m{clean}\033[0m") if colored else clean
    print(text, file=sys.stderr, flush=True)


def need(ok: bool, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


def pip_env() -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    return env


def parse_version_tuple(ver_str: Any) -> Tuple[int, ...]:
    parts = re.findall(r"\d+", str(ver_str))
    return tuple(int(p) for p in parts[:3]) if parts else (3, 9)


def validate_rel_path(rel: Any) -> PurePosixPath:
    p = PurePosixPath(rel)
    need(
        isinstance(rel, str)
        and rel == str(p)
        and not p.is_absolute()
        and not any(part in ("..", ".", "") for part in p.parts)
        and "\\" not in rel
        and ":" not in rel,
        f"非法相对路径：{rel!r}",
    )
    return p


def _parse_flat_yaml(lines: List[str]) -> Dict[str, Any]:
    if _COMMON is not None and hasattr(_COMMON, "parse_flat_yaml_lines"):
        return dict(_COMMON.parse_flat_yaml_lines(lines))
    dy_hdr: Dict[str, Any] = {}
    cur_list: Optional[str] = None
    for _ln in lines:
        if not _ln.strip() or _ln.lstrip().startswith("#"):
            continue
        _st = _ln.lstrip(" ")
        if cur_list and (_st.startswith("- ") or _st == "-"):
            _it = _st[1:].strip()
            if "#" in _it and not (_it.startswith('"') or _it.startswith("'")):
                _it = _it.split("#", 1)[0].strip()
            _it = _it.strip("\"'")
            if _it:
                dy_hdr[cur_list].append(_it)
            continue
        cur_list = None
        if _ln[0].isspace():
            continue
        _m = re.match(r"^([a-z][a-z0-9_]*)\s*:\s*(.*?)\s*$", _ln)
        if _m:
            _k, _v = _m.group(1), _m.group(2).strip()
            if "#" in _v and not (_v.startswith('"') or _v.startswith("'") or _v.startswith("[")):
                _v = _v.split("#", 1)[0].strip()
            if not _v:
                dy_hdr[_k] = []
                cur_list = _k
            elif _v.startswith("[") and _v.endswith("]"):
                dy_hdr[_k] = [x.strip().strip("\"'") for x in _v[1:-1].split(",") if x.strip().strip("\"'")]
            else:
                if (_v.startswith('"') and _v.endswith('"')) or (_v.startswith("'") and _v.endswith("'")):
                    _v = _v[1:-1]
                dy_hdr[_k] = _v
    return dy_hdr


def _collect_pack_packages(root: Path, pack_ids: List[str]) -> Tuple[List[str], List[str]]:
    pkgs: List[str] = []
    srcs: List[str] = []
    packs_root = root / "packs"
    if not packs_root.is_dir() or is_link(packs_root):
        return pkgs, srcs
    for pid in pack_ids:
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,47}", pid):
            continue
        p_dir = packs_root / pid
        py_f = p_dir / "PACK.yaml"
        if not p_dir.is_dir() or is_link(p_dir) or not py_f.is_file() or is_link(py_f):
            continue
        hdr = _parse_flat_yaml(py_f.read_text("utf-8", errors="ignore").replace("\r\n", "\n").splitlines())
        raw = hdr.get("python_packages")
        if isinstance(raw, str) and raw.strip():
            raw = [raw]
        if isinstance(raw, list):
            found = [str(x).strip() for x in raw if str(x).strip()]
            if found:
                pkgs.extend(found)
                srcs.append(f"packs/{pid}/PACK.yaml")
    return pkgs, srcs


def _has_space_bootstrap_layout(root: Path) -> bool:
    return bool(
        (root / "GewuSpace/SPACE.md").is_file()
        or ((root / "GewuSpace").is_dir() and (root / "gewu").is_file())
        or (root / "GewuSpace/packages/archive").is_dir()
    )


def discover_domains(root: Path, *, allow_empty_space: bool = True) -> List[Dict[str, Any]]:
    """Discover all Gewu domains under workspace root and parse each domain's declarations (including uses_packs)."""
    root = Path(root)
    domains: List[Dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or is_link(child) or child.name.startswith(".") or child.name in SKIP_SCAN_DIRS:
            continue
        app_f = child / "app.json"
        cm_f = child / "contracts/cli-manifest.json"
        dmd_f = child / "DOMAIN.md"
        dy_f = child / "domain.yaml"
        is_v2 = dmd_f.is_file() and not is_link(dmd_f) and (child / "runtime/kernel/cli.py").is_file()
        is_v1 = dy_f.is_file() and not is_link(dy_f) and (
            (child / "runtime/kernel/cli.py").is_file() or (child / "runtime/l1_kernel/facade_cli.py").is_file()
        )
        if not (app_f.is_file() or cm_f.is_file() or is_v2 or is_v1):
            continue

        app_meta = json.loads(app_f.read_text("utf-8")) if app_f.is_file() else {}
        cm_meta = json.loads(cm_f.read_text("utf-8")) if cm_f.is_file() else {}
        uses_packs: List[str] = []
        if (is_v2 or is_v1) and not (app_f.is_file() or cm_f.is_file()):
            hdr_lines: List[str] = []
            if is_v2:
                norm = dmd_f.read_text("utf-8").replace("\r\n", "\n")
                if norm.startswith("---\n") and "\n---\n" in norm[4:]:
                    hdr_lines = norm[4 : norm.find("\n---\n", 4)].split("\n")
            else:
                hdr_lines = dy_f.read_text("utf-8").splitlines()
            dy_hdr = _parse_flat_yaml(hdr_lines)
            if dy_hdr.get("schema_version") not in ("gewu.kernel/v3", "gewu.kernel/v2", "gewu.kernel/v1"):
                continue
            hdr_pkgs = [str(x).strip() for x in (dy_hdr.get("python_packages") or []) if str(x).strip()] if isinstance(dy_hdr.get("python_packages"), list) else []
            hdr_imps = [str(x).strip() for x in (dy_hdr.get("python_imports") or []) if str(x).strip()] if isinstance(dy_hdr.get("python_imports"), list) else []
            hdr_peers = [str(x).strip() for x in (dy_hdr.get("peer_domains") or []) if str(x).strip()] if isinstance(dy_hdr.get("peer_domains"), list) else []
            hdr_sup = [str(x).strip() for x in (dy_hdr.get("supported_platforms") or []) if str(x).strip()] if isinstance(dy_hdr.get("supported_platforms"), list) else []
            hdr_exp = [str(x).strip() for x in (dy_hdr.get("experimental_platforms") or []) if str(x).strip()] if isinstance(dy_hdr.get("experimental_platforms"), list) else []
            if isinstance(dy_hdr.get("uses_packs"), list):
                uses_packs = [str(x).strip() for x in dy_hdr["uses_packs"] if isinstance(x, str) and re.fullmatch(r"[a-z][a-z0-9-]{1,47}", str(x).strip())]
            cm_meta = {
                "directory": child.name,
                "app_id": str(dy_hdr.get("domain_id") or child.name).lower(),
                "cli_alias": str(dy_hdr.get("cli_alias") or child.name.lower()),
                "peer_domains": hdr_peers,
            }
            app_meta = {
                "version": "3.0.0" if dy_hdr.get("schema_version") == "gewu.kernel/v3" else ("2.0.0" if dy_hdr.get("schema_version") == "gewu.kernel/v2" else "1.0.0"),
                "distribution": {
                    "python_minimum": str(dy_hdr.get("python_minimum") or "3.9"),
                    "supported_platforms": hdr_sup,
                    "experimental_platforms": hdr_exp,
                    "imports": hdr_imps,
                    "inline_packages": hdr_pkgs,
                },
            }

        directory = cm_meta.get("directory") or app_meta.get("directory") or child.name
        need(directory == child.name, f"域目录声明不一致：{child.name} != {directory}")

        app_id = str(cm_meta.get("app_id") or app_meta.get("app_id") or child.name.lower())
        cli_alias = str(cm_meta.get("cli_alias") or child.name.lower())
        version = str(app_meta.get("version") or "0.0.0")
        dist_cfg = app_meta.get("distribution") if isinstance(app_meta.get("distribution"), dict) else {}

        supported_platforms = list(dist_cfg.get("supported_platforms") or [])
        experimental_platforms = list(dist_cfg.get("experimental_platforms") or [])
        python_minimum = str(dist_cfg.get("python_minimum") or "3.9")
        imports = list(dist_cfg.get("imports") or [])
        peer_domains = [str(p).strip() for p in (cm_meta.get("peer_domains") or []) if str(p).strip()]

        packages = list(dist_cfg.get("inline_packages") or [])
        req_sources = [f"{child.name}/DOMAIN.md"] if packages else []
        if "requirements" in dist_cfg:
            for item in dist_cfg.get("requirements") or []:
                rel = item["path"]
                validate_rel_path(rel)
                req_path = child / rel
                cur_chk = child
                for part in PurePosixPath(rel).parts:
                    cur_chk = cur_chk / part
                    need(not is_link(cur_chk), f"禁止符号链接依赖文件：{child.name}/{rel}")
                need(req_path.is_file(), f"缺少域依赖声明文件：{child.name}/{rel}")
                fmt = item.get("format")
                raw = req_path.read_text("utf-8")
                if fmt == "json-packages":
                    packages.extend(json.loads(raw).get("packages") or [])
                elif fmt == "pip-requirements":
                    packages.extend(
                        line.split("#", 1)[0].strip()
                        for line in raw.splitlines()
                        if line.split("#", 1)[0].strip()
                    )
                else:
                    raise ValueError(f"不支持的依赖格式 {fmt!r}（{child.name}/{rel}）")
                req_sources.append(f"{child.name}/{rel}")
        else:
            for fallback in ("requirements.txt", "references/requirements.txt"):
                fb = child / fallback
                if fb.is_file() and not is_link(fb):
                    packages.extend(
                        line.split("#", 1)[0].strip()
                        for line in fb.read_text("utf-8").splitlines()
                        if line.split("#", 1)[0].strip()
                    )
                    req_sources.append(f"{child.name}/{fallback} (fallback)")
                    break

        if uses_packs:
            pk_pkgs, pk_srcs = _collect_pack_packages(root, uses_packs)
            packages.extend(pk_pkgs)
            req_sources.extend(pk_srcs)

        for pkg in packages:
            need(
                isinstance(pkg, str)
                and "\n" not in pkg
                and "\r" not in pkg
                and not pkg.startswith("-")
                and bool(_PKG_RE.fullmatch(pkg.strip()))
                and "--" not in pkg
                and not any(x in pkg for x in ("@", "://", "\\", "\x00")),
                f"域 {child.name} 存在不支持的包声明：{pkg!r}",
            )

        domains.append(
            {
                "directory": child.name,
                "app_id": app_id,
                "cli_alias": cli_alias,
                "version": version,
                "python_minimum": python_minimum,
                "supported_platforms": supported_platforms,
                "experimental_platforms": experimental_platforms,
                "packages": sorted(set(packages)),
                "requirement_sources": req_sources,
                "imports": imports,
                "peer_domains": peer_domains,
                "uses_packs": uses_packs,
                "has_skills": (child / "skills").is_dir(),
            }
        )

    if not domains and not (allow_empty_space and _has_space_bootstrap_layout(root)):
        raise ValueError("工作区下未发现任何格物域")

    gw = root / "gewu"
    if gw.is_file() and not is_link(gw):
        probe = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", str(gw), "list-domains"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        need(probe.returncode == 0, f"根网关 gewu list-domains 自检失败：{(probe.stderr or probe.stdout).strip()}")

    chosen_tokens = {d[k].casefold() for d in domains for k in ("app_id", "cli_alias", "directory")}
    for d in domains:
        d["missing_peers"] = [p for p in d["peer_domains"] if p.casefold() not in chosen_tokens]
    return domains


def _current_user_sid() -> str:
    import ctypes
    import ctypes.wintypes as wt

    class _TOKEN_USER(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wt.DWORD)]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    advapi32.OpenProcessToken.restype = wt.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wt.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wt.DWORD,
        ctypes.POINTER(wt.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wt.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wt.BOOL

    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    try:
        needed = wt.DWORD(0)
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
        buf = (ctypes.c_ubyte * needed.value)()
        if not advapi32.GetTokenInformation(token, 1, buf, needed, ctypes.byref(needed)):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation")
        user = _TOKEN_USER.from_buffer(buf)
        sid_str = wt.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(user.Sid, ctypes.byref(sid_str)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW")
        try:
            return str(sid_str.value)
        finally:
            kernel32.LocalFree(sid_str)
    finally:
        kernel32.CloseHandle(token)


def harden_private_dir(path: Path) -> str:
    if os.name != "nt":
        return "posix-0700"
    try:
        sid = _current_user_sid()
        proc = subprocess.run(
            [
                "icacls",
                str(path),
                "/inheritance:r",
                "/grant:r",
                f"*{sid}:(OI)(CI)F",
                "*S-1-5-18:(OI)(CI)F",
                "*S-1-5-32-544:(OI)(CI)F",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        return "hardened-windows-acl" if proc.returncode == 0 else "inherited-windows-acl"
    except (OSError, subprocess.SubprocessError):
        return "inherited-windows-acl"


def inspect_venv(venv_dir: Path, host_arch: str, platform_name: str) -> Tuple[bool, str]:
    is_win = platform_name == "windows"
    py = venv_dir / ("Scripts/python.exe" if is_win else "bin/python")
    cfg = venv_dir / "pyvenv.cfg"
    if not (cfg.is_file() and py.is_file() and (is_win or os.access(py, os.X_OK))):
        return False, "missing"
    probe = subprocess.run(
        [
            str(py),
            "-I",
            "-X",
            "utf8",
            "-B",
            "-c",
            "import json,platform,sys; print(json.dumps({'venv': sys.prefix != sys.base_prefix, 'ver': list(sys.version_info[:3]), 'arch': platform.machine()}))",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    if probe.returncode != 0:
        return False, "broken-python"
    try:
        info = json.loads(probe.stdout)
    except json.JSONDecodeError:
        return False, "broken-output"
    if not info.get("venv"):
        return False, "not-isolated"
    if tuple(info.get("ver", [0, 0])) < (3, 9):
        return False, "python-too-old"
    venv_arch = str(info.get("arch") or "").lower()
    if platform_name == "macos":
        exp_arch = "arm64" if host_arch == "arm64" else "x86_64"
        if venv_arch and venv_arch != exp_arch:
            return False, f"arch-mismatch:{venv_arch}!={exp_arch}"
    elif platform_name == "linux":
        exp_set = {"aarch64", "arm64"} if host_arch in ("aarch64", "arm64") else {"x86_64", "amd64"}
        if venv_arch and venv_arch not in exp_set:
            return False, f"arch-mismatch:{venv_arch}!={host_arch}"
    else:
        exp_set = {"arm64", "aarch64"} if host_arch == "arm64" else {"amd64", "x86_64"}
        if venv_arch and venv_arch not in exp_set:
            return False, f"arch-mismatch:{venv_arch}!={host_arch}"
    pip_chk = subprocess.run(
        [str(py), "-I", "-X", "utf8", "-B", "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=pip_env(),
        timeout=20,
    )
    if pip_chk.returncode != 0:
        return False, "pip-unavailable"
    return True, "ok"


def ensure_venv(
    root: Path,
    base_py: str,
    host_arch: str,
    platform_name: str,
    *,
    check_only: bool,
    reinstall: bool,
) -> Tuple[Path, str, str, str]:
    is_win = platform_name == "windows"
    venv_dir = root / ".runtime/install-env/venv"
    py = venv_dir / ("Scripts/python.exe" if is_win else "bin/python")
    healthy, reason = inspect_venv(venv_dir, host_arch, platform_name)
    if healthy and not reinstall:
        perm_model = "inherited-windows-acl" if is_win else "posix-0700"
        if is_win and not check_only:
            perm_model = harden_private_dir(root / ".runtime")
        return py, "reused", reason, perm_model

    need(not check_only, f"隔离环境未就绪或已损坏（{reason}）；请去掉 --check-only 重新运行")
    if venv_dir.exists() or is_link(venv_dir):
        notice(f"▶ 检测到旧/损坏隔离环境（{reason}），正在重建 .runtime/install-env/venv...", "warn", allow_color=not is_win)
        if is_link(venv_dir):
            remove_link(venv_dir)
        else:
            shutil.rmtree(venv_dir)
    venv_dir.parent.mkdir(parents=True, exist_ok=True)
    if is_win:
        perm_model = harden_private_dir(root / ".runtime")
        harden_private_dir(venv_dir.parent)
    else:
        os.chmod(root / ".runtime", 0o700)
        os.chmod(venv_dir.parent, 0o700)
        perm_model = "posix-0700"
    proc = subprocess.run(
        [base_py, "-I", "-X", "utf8", "-B", "-m", "venv", str(venv_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    need(proc.returncode == 0 and py.is_file(), f"创建隔离 venv 失败：{(proc.stderr or proc.stdout).strip()}")
    ok_after, reason_after = inspect_venv(venv_dir, host_arch, platform_name)
    need(ok_after, f"新建隔离 venv 自检失败：{reason_after}")
    return py, ("rebuilt" if reason != "missing" else "created"), reason, perm_model


def check_domain_deps_and_imports(py: Path, domains: List[Dict[str, Any]]) -> Tuple[bool, str, Dict[str, Any]]:
    chk = subprocess.run(
        [str(py), "-I", "-X", "utf8", "-B", "-m", "pip", "check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=pip_env(),
        timeout=60,
    )
    if chk.returncode != 0:
        return False, "pip check 失败：" + (chk.stdout + chk.stderr).strip(), {}

    all_pkgs = sorted({pkg for d in domains for pkg in d["packages"]})
    if all_pkgs:
        spec_script = r'''
import importlib.metadata as md, json, sys
pkgs = json.loads(sys.argv[1])
try:
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.version import Version
except Exception:
    print(json.dumps({"ok": False, "reason": "packaging helper unavailable"}))
    raise SystemExit(0)

missing = []
for raw in pkgs:
    req = Requirement(raw)
    if req.marker and not req.marker.evaluate():
        continue
    try:
        ver = Version(md.version(req.name))
    except md.PackageNotFoundError:
        missing.append(raw)
        continue
    if req.specifier and not req.specifier.contains(ver, prereleases=True):
        missing.append(f"{raw} (installed {ver})")
print(json.dumps({"ok": not missing, "missing": missing}))
'''
        sp = subprocess.run(
            [str(py), "-I", "-X", "utf8", "-B", "-c", spec_script, json.dumps(all_pkgs)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if sp.returncode != 0:
            return False, "依赖版本核验失败：" + (sp.stderr or sp.stdout).strip(), {}
        res = json.loads(sp.stdout)
        if not res.get("ok"):
            detail = ", ".join(res.get("missing") or []) or res.get("reason", "unknown")
            return False, "缺少或不满足版本的依赖包：" + detail, {}

    per_domain: Dict[str, Any] = {}
    for d in domains:
        mods = d["imports"]
        if mods:
            code = "import importlib,json,sys;[importlib.import_module(n) for n in json.loads(sys.argv[1])]"
            imp = subprocess.run(
                [str(py), "-I", "-X", "utf8", "-B", "-c", code, json.dumps(mods)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if imp.returncode != 0:
                return False, f"域 {d['directory']} 模块导入失败：{(imp.stderr or imp.stdout).strip()}", {}
        per_domain[d["app_id"]] = {
            "directory": d["directory"],
            "version": d["version"],
            "packages_count": len(d["packages"]),
            "imports": mods,
            "import_check": "passed" if mods else "no-third-party-imports-declared",
            "pip_check": "passed",
        }
    return True, "ok", per_domain


def install_domain_deps(
    py: Path,
    root: Path,
    packages: List[str],
    *,
    offline: bool,
    wheels_dir: Optional[Path],
    index_url: str,
    host_arch: str,
    platform_name: str,
) -> Tuple[str, str]:
    is_win = platform_name == "windows"
    if not packages:
        return "no-packages-required", index_url
    req_stage = root / ".runtime/install-env/domain-requirements.txt"
    atomic_write(req_stage, "\n".join(packages) + "\n")
    cmd = [str(py), "-I", "-X", "utf8", "-B", "-m", "pip", "install", "--disable-pip-version-check"]
    if offline:
        cmd += ["--no-index"]
        if wheels_dir:
            cmd += ["--find-links", str(wheels_dir)]
        cmd += ["-r", str(req_stage)]
        notice("▶ 正在安装各域依赖库（离线模式）...", allow_color=not is_win)
        proc = subprocess.run(
            cmd,
            env=pip_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
        )
        need(proc.returncode == 0, "pip install 失败：" + (proc.stderr or proc.stdout)[-2000:])
        return "installed", "offline-wheels"

    mirrors = [index_url]
    if is_win and host_arch == "arm64":
        cmd.append("--only-binary=pymupdf")
    if not os.environ.get("GEWU_PIP_INDEX_URL"):
        fallback = "https://mirrors.aliyun.com/pypi/simple/"
        if fallback not in mirrors:
            mirrors.append(fallback)
        if is_win and host_arch == "arm64" and "https://pypi.org/simple" not in mirrors:
            mirrors.append("https://pypi.org/simple")
    last_err = ""
    for idx_url in mirrors:
        run_cmd = list(cmd) + ["--index-url", idx_url]
        if wheels_dir:
            run_cmd += ["--find-links", str(wheels_dir)]
        run_cmd += ["-r", str(req_stage)]
        notice(f"▶ 正在安装各域依赖库（源：{idx_url}）...", allow_color=not is_win)
        proc = subprocess.run(
            run_cmd,
            env=pip_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
        )
        if proc.returncode == 0:
            return "installed", idx_url
        last_err = (proc.stderr or proc.stdout)[-2000:]
        if idx_url != mirrors[-1]:
            notice(f"  ! 依赖源 {idx_url} 安装失败，自动切换备源重试...", "warn", allow_color=not is_win)
    need(False, "pip install 失败：" + last_err)
    return "installed", index_url


def _create_skill_link(link: Path, rel_target: Path, platform_name: str) -> str:
    if platform_name != "windows" and os.name != "nt":
        link.symlink_to(rel_target, target_is_directory=True)
        return "symlink"
    try:
        link.symlink_to(rel_target, target_is_directory=True)
        return "symlink"
    except OSError as exc:
        abs_target = (link.parent / rel_target).resolve()
        if abs_target.is_dir() and not is_link(abs_target):
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(abs_target)],
                capture_output=True,
                timeout=30,
            )
            if proc.returncode == 0 and is_link(link):
                return "junction"
        raise ValueError(
            "Windows 技能目录链接创建失败；请开启开发者模式或授予符号链接/目录联接 (mklink /J) 权限。"
        ) from exc


def sync_skills(root: Path, domains: List[Dict[str, Any]], check_only: bool, platform_name: str) -> int:
    is_win = platform_name == "windows"
    discovery = root / ".agents/skills"
    if not check_only:
        discovery.mkdir(parents=True, exist_ok=True)
    seen: Dict[str, str] = {}
    wanted_links: List[Tuple[str, Path, Path, str]] = []
    for d in domains:
        skills_dir = root / d["directory"] / "skills"
        if not skills_dir.is_dir() or is_link(skills_dir):
            continue
        for sk_md in sorted(skills_dir.glob("*/SKILL.md")):
            sname = sk_md.parent.name
            rel_target = Path("../..") / d["directory"] / "skills" / sname
            abs_target = (skills_dir / sname).resolve()
            need(sname not in seen, f"技能名称冲突：{sname} 同时存在于 {seen.get(sname)} 与 {d['directory']}")
            seen[sname] = d["directory"]
            wanted_links.append((sname, rel_target, abs_target, d["directory"]))

    # Also synchronize shared pack skills referenced via uses_packs
    packs_root = root / "packs"
    if packs_root.is_dir() and not is_link(packs_root):
        pack_ids = sorted({pid for d in domains for pid in (d.get("uses_packs") or [])})
        for pid in pack_ids:
            if pid in seen:
                continue
            p_dir = packs_root / pid
            if (p_dir / "SKILL.md").is_file() and not is_link(p_dir):
                rel_target = Path("../../packs") / pid
                abs_target = p_dir.resolve()
                seen[pid] = f"packs/{pid}"
                wanted_links.append((pid, rel_target, abs_target, f"packs/{pid}"))

    missing: List[str] = []
    synced = 0
    for sname, rel_target, abs_target, _owner in wanted_links:
        link = discovery / sname
        if is_link(link):
            matches = (link.resolve() == abs_target) if is_win else (os.readlink(link) == str(rel_target))
            if not matches:
                cur_t = str(link.resolve()) if is_win else os.readlink(link)
                need(not check_only, f"技能发现链接指向异常：{sname} -> {cur_t}（期望 {rel_target}）")
                remove_link(link)
                _create_skill_link(link, rel_target, platform_name)
            synced += 1
        elif link.exists():
            is_git_stub = False
            if link.is_file() and link.stat().st_size <= 256:
                try:
                    if link.read_text("utf-8").strip() == rel_target.as_posix():
                        is_git_stub = True
                except (OSError, UnicodeDecodeError):
                    pass
            if is_git_stub and not check_only:
                link.unlink()
                _create_skill_link(link, rel_target, platform_name)
                synced += 1
            else:
                raise ValueError(f".agents/skills/{sname} 被非符号链接文件占用")
        elif check_only:
            missing.append(sname)
        else:
            _create_skill_link(link, rel_target, platform_name)
            synced += 1

    if discovery.is_dir():
        for entry in sorted(discovery.iterdir()):
            if entry.name in seen or not is_link(entry):
                continue
            try:
                target_exists = entry.resolve().exists() if is_win else (discovery / os.readlink(entry)).exists()
            except OSError:
                target_exists = False
            if not target_exists:
                need(not check_only, f"存在指向已移除域的失效技能链接：{entry.name}")
                remove_link(entry)
    need(not missing, "缺少 .agents/skills 链接：" + ", ".join(missing))
    return synced


def ensure_launchers(root: Path, check_only: bool, platform_name: str) -> str:
    gw = root / "gewu"
    need(gw.is_file() and not is_link(gw), "缺少根目录网关脚本 gewu")
    if platform_name == "windows":
        cmd_launcher = root / "gewu.cmd"
        need(not is_link(cmd_launcher), "gewu.cmd 不能是符号链接")
        expected_bytes = (
            "@echo off\r\n"
            "setlocal DisableDelayedExpansion\r\n"
            'if exist "%~dp0.runtime\\install-env\\git\\cmd\\git.exe" set "PATH=%~dp0.runtime\\install-env\\git\\cmd;%PATH%"\r\n'
            'if exist "%~dp0.runtime\\install-env\\venv\\Scripts\\python.exe" goto :use_venv\r\n'
            'python -I -X utf8 -B "%~dp0gewu" %*\r\n'
            "exit /b %ERRORLEVEL%\r\n"
            ":use_venv\r\n"
            '"%~dp0.runtime\\install-env\\venv\\Scripts\\python.exe" -I -X utf8 -B "%~dp0gewu" %*\r\n'
            "exit /b %ERRORLEVEL%\r\n"
        ).encode("ascii")
        if check_only:
            need(cmd_launcher.is_file(), "根目录 gewu.cmd 缺失")
            return "checked"
        if not cmd_launcher.is_file() or cmd_launcher.read_bytes() != expected_bytes:
            cmd_launcher.write_bytes(expected_bytes)
        return "normalized"

    cmd_launcher = root / "gewu.command"
    need(not is_link(cmd_launcher), "gewu.command 不能是符号链接")
    expected_launcher = (
        b"#!/bin/sh\n"
        b"set -eu\n"
        b'ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
        b'if [ -x "$ROOT/.runtime/install-env/venv/bin/python" ]; then\n'
        b'  exec "$ROOT/.runtime/install-env/venv/bin/python" -I -X utf8 -B "$ROOT/gewu" "$@"\n'
        b"fi\n"
        b'exec python3 -I -X utf8 -B "$ROOT/gewu" "$@"\n'
    )
    for path in (gw, cmd_launcher):
        raw = path.read_bytes() if path.is_file() else None
        if check_only:
            need(raw is not None and os.access(path, os.X_OK), f"根目录 {path.name} 缺失或缺少可执行权限")
            need(b"\r\n" not in raw, f"根目录 {path.name} 含有 CRLF 换行，请去掉 --check-only 重新运行")
            continue
        content = raw.replace(b"\r\n", b"\n") if path == gw else expected_launcher
        mode = stat.S_IMODE(path.stat().st_mode) if path == gw and os.access(path, os.X_OK) else 0o755
        if raw != content:
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as handle:
                tmp = Path(handle.name)
                try:
                    handle.write(content)
                    handle.flush()
                    os.fchmod(handle.fileno(), mode)
                    tmp.replace(path)
                finally:
                    tmp.unlink(missing_ok=True)
        elif stat.S_IMODE(path.stat().st_mode) != mode:
            path.chmod(mode)
    st_dir = root / "GewuSpace/tools"
    if not check_only and st_dir.is_dir() and not is_link(st_dir):
        for sp in ("gewu_space.py", "gewu_space.command", "gewu_pkg", "gewu_pkg.command", "set_volumes", "set_volumes.command", "init_mac.sh", "init_linux.sh"):
            fp = st_dir / sp
            if fp.is_file() and not is_link(fp):
                fp.chmod(0o755)
    return "checked" if check_only else "normalized"


def validate_capabilities(py: Path, root: Path, domains: List[Dict[str, Any]]) -> Dict[str, Any]:
    gw = root / "gewu"
    results: Dict[str, Any] = {}
    for d in domains:
        proc = subprocess.run(
            [str(py), "-I", "-X", "utf8", "-B", str(gw), d["cli_alias"], "capabilities"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        need(proc.returncode == 0, f"域 {d['cli_alias']} 能力校验失败：{(proc.stderr or proc.stdout).strip()}")
        cap = json.loads(proc.stdout)
        need(cap.get("ok") is True, f"域 {d['cli_alias']} capabilities 返回异常")
        results[d["cli_alias"]] = {"app_id": d["app_id"], "commands": len(cap.get("commands") or [])}
    return results


def install_portable_mingit(root: Path, host_arch: str) -> str:
    fname, expected_sha = MINGIT_SPECS.get(host_arch, MINGIT_SPECS["x86_64"])
    git_dir = root / ".runtime/install-env/git"
    git_exe = git_dir / "cmd/git.exe"
    notice(f"▶ 未检测到本机 Git，正在从国内镜像下载便携版 MinGit {MINGIT_VERSION} ({host_arch}) 到工作区...", "warn", allow_color=False)
    with _safe_temp_dir(prefix="gewu-git-dl-") as td:
        archive = Path(td) / fname
        downloaded = False
        for base in MINGIT_MIRRORS:
            url = f"{base}/{fname}"
            notice(f"  • 尝试镜像：{url}", allow_color=False)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "gewuspace/1.0"})
                with urllib.request.urlopen(req, timeout=30) as resp, archive.open("wb") as fh:
                    h = hashlib.sha256()
                    while True:
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        fh.write(chunk)
                        h.update(chunk)
                actual_sha = h.hexdigest().lower()
                if actual_sha != expected_sha:
                    notice(f"  ! 镜像文件 SHA-256 不匹配（actual={actual_sha}），切换下一个源...", "warn", allow_color=False)
                    continue
                downloaded = True
                break
            except Exception as exc:  # noqa: BLE001
                notice(f"  ! 镜像下载失败（{exc}），切换下一个源...", "warn", allow_color=False)
        need(downloaded, "下载便携版 MinGit 失败（已尝试华为云、npmmirror 与 GitHub）；可手动安装 Git for Windows 或使用 --skip-git-check")

        install_env = root / ".runtime/install-env"
        install_env.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".git-stage-", dir=str(install_env)))
        try:
            stage_resolved = stage.resolve()
            total_bytes = 0
            max_total = 512 * 1024 * 1024
            with zipfile.ZipFile(archive, "r") as zf:
                for member in zf.infolist():
                    unix_mode = (member.external_attr >> 16) & 0o170000
                    need(unix_mode != 0o120000, f"MinGit 压缩包含非法符号链接：{member.filename}")
                    target = (stage / member.filename).resolve()
                    need(
                        target == stage_resolved or stage_resolved in target.parents,
                        f"MinGit 压缩包路径越界：{member.filename}",
                    )
                    if member.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member, "r") as src_f, target.open("wb") as dst_f:
                        while True:
                            chunk = src_f.read(65536)
                            if not chunk:
                                break
                            total_bytes += len(chunk)
                            need(total_bytes <= max_total, "MinGit 解压总大小超过安全上限")
                            dst_f.write(chunk)
            need((stage / "cmd/git.exe").is_file(), "MinGit 解压后缺少 cmd/git.exe")
            if git_dir.exists() or is_link(git_dir):
                if is_link(git_dir):
                    remove_link(git_dir)
                else:
                    shutil.rmtree(git_dir)
            stage.rename(git_dir)
        except Exception:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
            raise
    return str(git_exe)


def check_git(
    root: Path,
    host_arch: str,
    platform_name: str,
    *,
    offline: bool,
    skip_git_check: bool,
    skip_git_init: bool,
    check_only: bool,
) -> Dict[str, Any]:
    is_win = platform_name == "windows"
    git_bin: Optional[str] = None
    git_ver: Optional[str] = None
    git_source = "local-system"

    if platform_name == "macos":
        xcode_ok = subprocess.run(["xcode-select", "-p"], capture_output=True, text=True, timeout=10).returncode == 0
        candidates: List[str] = []
        which_git = shutil.which("git")
        if which_git:
            candidates.append(which_git)
        for extra in ("/opt/homebrew/bin/git", "/usr/local/bin/git", "/usr/bin/git"):
            if extra not in candidates and os.path.exists(extra):
                candidates.append(extra)
        for cand in candidates:
            if os.path.realpath(cand) == "/usr/bin/git" and not xcode_ok:
                continue
            proc = subprocess.run([cand, "--version"], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0 and proc.stdout.strip():
                git_bin = cand
                git_ver = proc.stdout.strip()
                break
        missing_msg = (
            "未检测到可用的 Git（域变更引擎依赖 git）；请执行 xcode-select --install，"
            "或使用国内镜像通过 Homebrew 安装："
            "HOMEBREW_API_DOMAIN=https://mirrors.tuna.tsinghua.edu.cn/homebrew-bottles/api "
            "HOMEBREW_BOTTLE_DOMAIN=https://mirrors.tuna.tsinghua.edu.cn/homebrew-bottles brew install git"
        )
    elif platform_name == "linux":
        which_git = shutil.which("git")
        if which_git:
            proc = subprocess.run([which_git, "--version"], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0 and proc.stdout.strip():
                git_bin = which_git
                git_ver = proc.stdout.strip()
        missing_msg = (
            "未检测到 Git（域变更引擎依赖 git）；Ubuntu/Debian 请执行 sudo apt-get install -y git，"
            "RHEL/Fedora 请执行 sudo dnf install -y git（可先将系统软件源切至 mirrors.aliyun.com 或 mirrors.tuna.tsinghua.edu.cn 加速）"
        )
    else:
        candidates = []
        which_git = shutil.which("git")
        if which_git:
            candidates.append(which_git)
        portable_git = root / ".runtime/install-env/git/cmd/git.exe"
        if portable_git.is_file() and str(portable_git) not in candidates:
            candidates.append(str(portable_git))
        for cand in candidates:
            proc = subprocess.run([cand, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
            if proc.returncode == 0 and proc.stdout.strip():
                git_bin = cand
                git_ver = proc.stdout.strip()
                git_source = "workspace-portable-mingit" if Path(cand).resolve() == portable_git.resolve() else "local-system"
                break
        if not git_bin and not offline and not check_only and not skip_git_check:
            try:
                git_bin = install_portable_mingit(root, host_arch)
                proc = subprocess.run([git_bin, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
                if proc.returncode == 0 and proc.stdout.strip():
                    git_ver = proc.stdout.strip()
                    git_source = "workspace-portable-mingit"
                else:
                    git_bin = None
            except Exception as exc:  # noqa: BLE001
                notice(f"  ! 自动下载便携版 MinGit 失败：{exc}", "warn", allow_color=False)
                git_bin = None
        missing_msg = (
            "未检测到 Git（域变更引擎依赖 git）；请从国内镜像（https://repo.huaweicloud.com/git-for-windows/ "
            "或 https://registry.npmmirror.com/-/binary/git-for-windows/）安装 Git for Windows 并确保 git 在 PATH 中"
        )

    if not git_bin:
        if skip_git_check:
            notice(f"  ! {missing_msg}（已通过 --skip-git-check 忽略）", "warn", allow_color=not is_win)
            return {
                "available": False,
                "version": None,
                **({"source": None} if is_win else {}),
                "is_git_repo": (root / ".git").exists(),
                "repo_action": "skipped-no-git",
            }
        raise ValueError(missing_msg)

    if is_win and git_source == "workspace-portable-mingit":
        git_cmd_dir = str(Path(git_bin).resolve().parent)
        if git_cmd_dir not in os.environ.get("PATH", ""):
            os.environ["PATH"] = git_cmd_dir + os.pathsep + os.environ.get("PATH", "")

    has_git_dir = (root / ".git").exists()
    repo_action = "already-initialized"
    if not has_git_dir:
        if check_only:
            repo_action = "missing-check-only"
        elif skip_git_init:
            repo_action = "skipped"
        else:
            init_proc = subprocess.run([git_bin, "-C", str(root), "init", "-b", "main"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
            if init_proc.returncode != 0:
                init_proc = subprocess.run([git_bin, "-C", str(root), "init"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
            need(init_proc.returncode == 0 and (root / ".git").exists(), f"git init 失败：{(init_proc.stderr or init_proc.stdout).strip()}")
            has_git_dir = True
            repo_action = "initialized"
            notice("✓ 已执行 git init 初始化工作区仓库", "success", allow_color=not is_win)

    info: Dict[str, Any] = {
        "available": True,
        "version": git_ver,
        "is_git_repo": has_git_dir,
        "repo_action": repo_action,
    }
    if info["is_git_repo"]:
        ac = subprocess.run([git_bin, "-C", str(root), "config", "--get", "core.autocrlf"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if ac.returncode == 0 and ac.stdout.strip().lower() == "true":
            warn_msg = (
                "  ! 检测到仓库 core.autocrlf=true，请确保 .gitattributes 固定 *.sh 为 LF"
                if is_win
                else "  ! 检测到仓库 core.autocrlf=true，建议 macOS/Linux 保持 input 或 false 以免脚本出现 CRLF"
            )
            notice(warn_msg, "warn", allow_color=not is_win)
    return info


def maybe_write_receipt(
    root: Path,
    *,
    platform_name: str,
    host_arch: str,
    py_source: str,
    domains: List[Dict[str, Any]],
    dep_checks: Dict[str, Any],
    deps_action: str,
    venv_action: str,
    perm_model: str,
    index_url: str,
    offline: bool,
    check_only: bool,
    local_tools: Dict[str, Any],
) -> bool:
    receipt_file = root / ".runtime/install-env/INSTALL_RECEIPT.json"
    legacy_receipt = root / "INSTALL_RECEIPT.json"
    if not check_only and legacy_receipt.is_file() and not is_link(legacy_receipt):
        legacy_receipt.unlink()
    if check_only:
        return False
    plat_code = {"macos": "darwin", "linux": "linux", "windows": "win32"}[platform_name]
    via = {"macos": "GewuSpace/tools/init_mac.sh", "linux": "GewuSpace/tools/init_linux.sh", "windows": "GewuSpace/tools/init_win.cmd"}[platform_name]
    space_ver = str(getattr(_COMMON, "SPACE_VERSION", "1.0.1"))
    receipt: Dict[str, Any] = {
        "schema": "forge.workspace-install/1",
        "space_version": space_ver,
        "status": "installed",
        "platform": plat_code,
        "arch": host_arch,
        **({"permission_model": perm_model} if platform_name == "windows" else {}),
        "python_source": py_source,
        "venv_action": venv_action,
        "dependency_source": "offline-wheels" if offline else index_url,
        "dependencies_status": deps_action,
        "dependency_checks": dep_checks,
        "domains": [{"directory": d["directory"], "app_id": d["app_id"], "cli_alias": d["cli_alias"], "packages": d["packages"]} for d in domains],
        "volumes_included": False,
        "keys_migrated": False,
        "volume_initialized": local_tools.get("ticket_volume") in ("initialized", "present"),
        "capabilities": "passed" if domains else "empty-space",
        "business_acceptance": "not_run",
        "initialized_via": via,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    atomic_write(receipt_file, json.dumps(receipt, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    return True


def run_init(
    *,
    platform_name: str,
    ws_root: Path,
    base_py: str,
    py_source: str,
    host_arch: str,
    check_only: bool = False,
    offline: bool = False,
    wheels_dir: Optional[Path] = None,
    reinstall: bool = False,
    with_browser: bool = False,
    skip_skills: bool = False,
    skip_git_check: bool = False,
    skip_git_init: bool = False,
    json_out: bool = False,
    obpack_policy: str = "ask",
) -> int:
    is_win = platform_name == "windows"
    schema_name = {"macos": "gewu.init-mac/1", "linux": "gewu.init-linux/1", "windows": "gewu.init-win/1"}[platform_name]
    machine = json_out or not sys.stdout.isatty()
    ws_root = ws_root.resolve()
    index_url = os.environ.get("GEWU_PIP_INDEX_URL", "https://pypi.tuna.tsinghua.edu.cn/simple")

    try:
        if is_win:
            need(sys.platform == "win32", f"init_win.cmd 仅支持 Windows（当前：{sys.platform}）")
            notice(f"[OK] Base Python ready: {sys.version.split()[0]} ({py_source})", allow_color=False)
        if wheels_dir is not None:
            need(wheels_dir.is_dir(), f"离线 wheels 目录不存在：{wheels_dir}")
        if not check_only and _COMMON is not None and hasattr(_COMMON, "resolve_effective_mount_mode"):
            if _COMMON.resolve_effective_mount_mode(ws_root, os.environ) == "ro":
                raise ValueError("当前工作区处于只读挂载模式（ro），初始化仅允许使用 --check-only 检查")

        git_info = check_git(
            ws_root,
            host_arch,
            platform_name,
            offline=offline,
            skip_git_check=skip_git_check,
            skip_git_init=skip_git_init,
            check_only=check_only,
        )
        if git_info["available"]:
            notice(f"✓ Git 就绪：{git_info['version']}", "success", allow_color=not is_win)

        notice("▶ 阶段 2/6：扫描工作区格物域与依赖要求", allow_color=not is_win)
        domains = discover_domains(ws_root, allow_empty_space=True)
        py_ver_tuple = sys.version_info[:3]
        for d in domains:
            req_min = parse_version_tuple(d["python_minimum"])
            need(
                py_ver_tuple >= req_min,
                f"域 {d['directory']} 要求 Python >= {d['python_minimum']}，当前为 {'.'.join(map(str, py_ver_tuple))}",
            )
            if d["supported_platforms"] and platform_name not in d["supported_platforms"]:
                if platform_name in d["experimental_platforms"]:
                    notice(f"  ! 域 {d['directory']} 仅声明 {platform_name} 为实验性平台", "warn", allow_color=not is_win)
                else:
                    notice(f"  ! 域 {d['directory']} 未在 supported_platforms 声明 {platform_name}", "warn", allow_color=not is_win)
            if d["missing_peers"]:
                notice(f"  ! 域 {d['directory']} 声明了未在当前工作区出现的协作域：{', '.join(d['missing_peers'])}", "warn", allow_color=not is_win)
            notice(
                f"  • 发现域：{d['directory']} (alias={d['cli_alias']}, version={d['version']}, deps={len(d['packages'])}, imports={len(d['imports'])})",
                allow_color=not is_win,
            )

        agg_packages = sorted({pkg for d in domains for pkg in d["packages"]})
        if domains:
            notice(f"  • 汇总唯一依赖包：{len(agg_packages)} 项", allow_color=not is_win)
        else:
            notice("  • 当前为空工作区底座（暂无在线业务域），继续准备隔离环境与启动器", "warn", allow_color=not is_win)

        notice("▶ 阶段 3/6：检测/准备隔离环境 (.runtime/install-env/venv)", allow_color=not is_win)
        venv_py, venv_action, venv_prev, perm_model = ensure_venv(
            ws_root,
            base_py,
            host_arch,
            platform_name,
            check_only=check_only,
            reinstall=reinstall,
        )
        notice(
            f"✓ 隔离环境状态：{venv_action} (previous={venv_prev}" + (f", acl={perm_model})" if is_win else ")"),
            "success",
            allow_color=not is_win,
        )

        notice("▶ 阶段 4/6：核验并按域要求安装依赖库", allow_color=not is_win)
        deps_ok, deps_reason, dep_checks = check_domain_deps_and_imports(venv_py, domains)
        deps_action = "already-satisfied" if domains else "no-packages-required"
        if check_only:
            need(deps_ok, deps_reason)
        elif domains and (reinstall or not deps_ok or venv_action != "reused"):
            if not deps_ok:
                notice(f"  • 需要安装/补齐依赖：{deps_reason}", "warn", allow_color=not is_win)
            deps_action, index_url = install_domain_deps(
                venv_py,
                ws_root,
                agg_packages,
                offline=offline,
                wheels_dir=wheels_dir,
                index_url=index_url,
                host_arch=host_arch,
                platform_name=platform_name,
            )
            deps_ok2, deps_reason2, dep_checks = check_domain_deps_and_imports(venv_py, domains)
            need(deps_ok2, deps_reason2)
        notice(f"✓ 依赖核验通过（{deps_action}）", "success", allow_color=not is_win)

        notice("▶ 阶段 5/6：校准入口权限与 .agents/skills 发现链接", allow_color=not is_win)
        launcher_status = ensure_launchers(ws_root, check_only, platform_name)
        skills_count = 0 if skip_skills else sync_skills(ws_root, domains, check_only, platform_name)

        notice("▶ 阶段 6/6：校验工作区网关与各域能力", allow_color=not is_win)
        cap_results = validate_capabilities(venv_py, ws_root, domains)
        tools_dir = Path(os.environ.get("GEWU_INIT_TOOLS_DIR") or Path(__file__).resolve().parent)
        eff_obpack_policy = obpack_policy
        if not check_only and obpack_policy == "ask":
            wt_path = tools_dir / "workspace_tools.py"
            if wt_path.is_file() and not is_link(wt_path):
                wsp = importlib.util.spec_from_file_location("gewu_init_ws_tools", str(wt_path))
                if wsp is not None and wsp.loader is not None:
                    wmod = importlib.util.module_from_spec(wsp)
                    wsp.loader.exec_module(wmod)
                    ob_info = wmod.inspect_obpack_targets(ws_root)
                    if ob_info.get("has_pack") and ob_info.get("non_empty_targets"):
                        non_empty_list = ", ".join(ob_info["non_empty_targets"])
                        if not machine and sys.stdin.isatty() and sys.stderr.isatty():
                            notice(f"检测到已有非空 .obsidian 目录：{non_empty_list}", "warn", allow_color=not is_win)
                            overwrite_ok = wmod.prompt_obpack_overwrite(ws_root, policy="ask", interactive=True)
                            eff_obpack_policy = "overwrite" if overwrite_ok else "skip-existing"
                        else:
                            notice(
                                f"检测到已有非空 .obsidian 目录（{non_empty_list}），非交互模式默认保留已有配置（如需覆盖请传 --obpack-policy overwrite）",
                                "warn",
                                allow_color=not is_win,
                            )
                            eff_obpack_policy = "skip-existing"
                    else:
                        eff_obpack_policy = "overwrite"
        tools_cmd = [
            str(venv_py),
            "-I",
            "-X",
            "utf8",
            "-B",
            str(tools_dir / "workspace_tools.py"),
            "--workspace",
            str(ws_root),
            "--with-browser" if with_browser else "--skip-browser",
            "--obpack-policy",
            eff_obpack_policy,
        ]
        if check_only:
            tools_cmd.append("--check-only")
        if offline:
            tools_cmd.append("--offline")
        if skip_git_init:
            tools_cmd.append("--skip-git-init")
        tools = subprocess.run(tools_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
        need(tools.returncode == 0, tools.stderr.strip() or "工作区配套工具初始化失败")
        local_tools = json.loads(tools.stdout)
        data_repo = local_tools["volume_git"]
        notice(
            f"数据仓 volumes/  {data_repo['layout']}  {data_repo['action']}  工单卷 {local_tools['ticket_volume']}",
            "warn" if str(data_repo.get("action", "")).startswith("skipped") else "success",
            allow_color=not is_win,
        )
        obp = local_tools.get("obpack") or {}
        obp_doms = obp.get("domain_targets") or []
        obp_dest = f"{obp.get('target', '')}（及 {len(obp_doms)} 个域数据卷 .obsidian）" if obp_doms else str(obp.get("target", ""))
        obp_status = str(obp.get("status", ""))
        obp_skipped = obp.get("skipped_targets") or []
        obp_extra = f"（已保留非空目录：{', '.join(obp_skipped)}）" if obp_skipped else ""
        notice(
            f"Obsidian 配置包  {obp.get('source', '')} → {obp_dest}  {obp_status}{obp_extra}",
            "success" if obp_status in ("deployed", "deployed-empty-only") else ("warn" if obp_status == "skipped-existing" else "stage"),
            allow_color=not is_win,
        )
        receipt_written = maybe_write_receipt(
            ws_root,
            platform_name=platform_name,
            host_arch=host_arch,
            py_source=py_source,
            domains=domains,
            dep_checks=dep_checks,
            deps_action=deps_action,
            venv_action=venv_action,
            perm_model=perm_model,
            index_url=index_url,
            offline=offline,
            check_only=check_only,
            local_tools=local_tools,
        )

        summary: Dict[str, Any] = {
            "workspace_tools": local_tools,
            "schema": schema_name,
            "status": "checked" if check_only else "ready",
            "platform": platform_name,
            "arch": host_arch,
            **({"permission_model": perm_model} if is_win else {}),
            "python_source": py_source,
            "python_version": ".".join(map(str, py_ver_tuple)),
            "git": git_info,
            "venv_action": venv_action,
            "dependencies_status": deps_action,
            "aggregated_packages": agg_packages,
            "empty_space": not bool(domains),
            "domains": [
                {
                    "directory": d["directory"],
                    "app_id": d["app_id"],
                    "cli_alias": d["cli_alias"],
                    "version": d["version"],
                    "requirement_sources": d["requirement_sources"],
                    "packages": d["packages"],
                    "missing_peers": d["missing_peers"],
                }
                for d in domains
            ],
            "dependency_checks": dep_checks,
            "launchers": launcher_status,
            "skills_synced": skills_count,
            "capabilities": cap_results,
            "receipt_updated": receipt_written,
        }
        if domains:
            notice("✓ 工作区初始化完成（" + ", ".join(d["cli_alias"] for d in domains) + "）", "success", allow_color=not is_win)
        else:
            notice("✓ 空工作区底座初始化完成（可执行 ./gewu.command pkg init 自动上线归档业务域）", "success", allow_color=not is_win)
        if machine:
            print(json.dumps(redact_payload(summary, ws_root), ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        clean_err = str(redact_payload(str(exc), ws_root))
        notice(f"✗ 检查/初始化失败：{clean_err}", "error", allow_color=not is_win)
        if machine:
            print(json.dumps({"schema": schema_name, "status": "failed", "reason": clean_err}, ensure_ascii=False))
        return 2


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="_init_core.py")
    p.add_argument("--platform", choices=("macos", "linux", "windows"), required=True)
    p.add_argument("--workspace", default=None)
    p.add_argument("--base-python", default=None)
    p.add_argument("--python-source", default=None)
    p.add_argument("--host-arch", default=None)
    # Also accept pass-through flags from init_win.cmd %*
    p.add_argument("--python", default=None)
    p.add_argument("--force-download-python", action="store_true")
    p.add_argument("--python-url", default=None)
    p.add_argument("--python-tar", default=None)
    p.add_argument("--python-sha256", default=None)
    p.add_argument("--offline", action="store_true")
    p.add_argument("--wheels-dir", type=Path, default=None)
    p.add_argument("--reinstall", action="store_true")
    p.add_argument("--with-browser", dest="with_browser", action="store_true", default=None)
    p.add_argument("--skip-browser", dest="with_browser", action="store_false")
    p.add_argument("--check-only", action="store_true")
    p.add_argument("--skip-skills", action="store_true")
    p.add_argument("--skip-git-check", action="store_true")
    p.add_argument("--skip-git-init", action="store_true")
    p.add_argument("--obpack-policy", choices=("ask", "overwrite", "skip-existing"), default="ask")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)

    ws_root = Path(args.workspace or os.environ.get("GEWU_INIT_WS_ROOT") or ".").resolve()
    base_py = args.base_python or os.environ.get("GEWU_INIT_BASE_PY") or sys.executable
    py_source = args.python_source or os.environ.get("GEWU_INIT_PY_SOURCE") or "local-system"
    host_arch = args.host_arch or os.environ.get("GEWU_INIT_HOST_ARCH") or "x86_64"
    wheels_dir = args.wheels_dir.resolve() if args.wheels_dir else None
    if args.with_browser is not None:
        with_browser = bool(args.with_browser)
    else:
        with_browser = os.environ.get("GEWU_INIT_BROWSER") == "1"

    return run_init(
        platform_name=args.platform,
        ws_root=ws_root,
        base_py=base_py,
        py_source=py_source,
        host_arch=host_arch,
        check_only=bool(args.check_only),
        offline=bool(args.offline),
        wheels_dir=wheels_dir,
        reinstall=bool(args.reinstall),
        with_browser=with_browser,
        skip_skills=bool(args.skip_skills),
        skip_git_check=bool(args.skip_git_check),
        skip_git_init=bool(args.skip_git_init),
        json_out=bool(args.json),
        obpack_policy=str(args.obpack_policy),
    )


if __name__ == "__main__":
    raise SystemExit(main())
