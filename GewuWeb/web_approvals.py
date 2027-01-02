#!/usr/bin/env python3
"""GewuWeb shared pure-stdlib utilities & zero-subprocess mtime-cached pending approvals engine."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qs, urlparse


_SAFE_SEG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_DOM_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,63}$")

# Fixed UTC+8 Beijing timezone (Asia/Shanghai has no DST; avoids missing tzdata on Windows)
BEIJING_TZ = timezone(timedelta(hours=8), name="CST")
_MAX_SAFE_EPOCH_SEC = 32503680000.0  # year 3000-01-01 UTC; avoids Windows OSError/OverflowError


def beijing_now_dt() -> datetime:
    return datetime.now(BEIJING_TZ)


def beijing_now_iso() -> str:
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def epoch_to_beijing_dt(sec: float) -> Optional[datetime]:
    """Convert POSIX epoch seconds (or ms if >= 1e12) safely to Beijing datetime across macOS/Linux/Windows."""
    try:
        v = float(sec)
    except (TypeError, ValueError):
        return None
    if v >= 1e12:
        v = v / 1000.0
    if not (0.0 < v <= _MAX_SAFE_EPOCH_SEC):
        return None
    try:
        return datetime.fromtimestamp(v, tz=BEIJING_TZ)
    except (OSError, OverflowError, ValueError):
        return None


def to_beijing_iso(val: Any) -> str:
    """Normalize ISO-8601 string (Z / offset / naive) or POSIX epoch into Beijing ISO-8601 (+08:00)."""
    if val is None or val == "":
        return ""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        dt = epoch_to_beijing_dt(float(val))
        return dt.strftime("%Y-%m-%dT%H:%M:%S+08:00") if dt is not None else ""
    s = str(val).strip()
    if not s:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    try:
        iso_norm = (s[:-1] + "+00:00") if s.endswith(("Z", "z")) else s
        if " " in iso_norm and "T" not in iso_norm:
            iso_norm = iso_norm.replace(" ", "T", 1)
        dt = datetime.fromisoformat(iso_norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=BEIJING_TZ)
        else:
            dt = dt.astimezone(BEIJING_TZ)
        return dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    except ValueError:
        return s


def extract_file_times(st_or_path: Any, *, platform_name: Optional[str] = None, os_name: Optional[str] = None) -> Tuple[float, int, int]:
    """Cross-platform (macOS/Linux/Windows) file timestamp extractor returning (mtime_sec, mtime_ms, ctime_ms).

    - Uses integer `st_mtime_ns` to avoid float drift across APFS/ext4/NTFS and guards <=0 edge values on Windows.
    - Creation time (`ctime_ms`):
      * macOS (`darwin`): prefers `st_birthtime_ns` / `st_birthtime` (true birth time, not inode change `st_ctime`).
      * Windows (`nt`): prefers `st_birthtime_ns`/`st_birthtime` (Py 3.12+) then `st_ctime_ns`/`st_ctime` (NTFS creation time).
      * Linux / other POSIX: prefers `st_birthtime_ns`/`st_birthtime` if exposed, else `min(mtime_ns, st_ctime_ns)` so chmod/chown never makes ctime newer than mtime.
    """
    st = st_or_path
    if isinstance(st_or_path, (str, Path)):
        try:
            st = Path(st_or_path).stat()
        except OSError:
            return 0.0, 0, 0
    if st is None:
        return 0.0, 0, 0

    def _ns_attr(obj: Any, ns_name: str, sec_name: str) -> int:
        raw_ns = getattr(obj, ns_name, None)
        if isinstance(raw_ns, (int, float)) and raw_ns > 0:
            return int(raw_ns)
        raw_sec = getattr(obj, sec_name, None)
        if isinstance(raw_sec, (int, float)) and raw_sec > 0:
            return int(raw_sec * 1_000_000_000)
        return 0

    mt_ns = _ns_attr(st, "st_mtime_ns", "st_mtime")
    if mt_ns <= 0:
        return 0.0, 0, 0
    if (mt_ns / 1_000_000_000.0) > _MAX_SAFE_EPOCH_SEC:
        return 0.0, 0, 0

    plat = (platform_name or sys.platform).lower()
    oname = (os_name or os.name).lower()
    birth_ns = _ns_attr(st, "st_birthtime_ns", "st_birthtime")
    ct_raw_ns = _ns_attr(st, "st_ctime_ns", "st_ctime")

    if birth_ns > 0:
        ct_ns = birth_ns
    elif oname == "nt" or plat.startswith("win"):
        ct_ns = ct_raw_ns if ct_raw_ns > 0 else mt_ns
    elif plat == "darwin":
        ct_ns = min(mt_ns, ct_raw_ns) if ct_raw_ns > 0 else mt_ns
    else:
        ct_ns = min(mt_ns, ct_raw_ns) if ct_raw_ns > 0 else mt_ns

    return (mt_ns / 1_000_000_000.0), (mt_ns // 1_000_000), (ct_ns // 1_000_000)


def _atomic_write_json(path: Path, data: Mapping[str, Any], *, mode: int = 0o600) -> None:
    if path.is_symlink() or (path.parent.exists() and path.parent.is_symlink()):
        raise ValueError(f"E_SYMLINK_REFUSED: {path.name}")
    restores: List[Tuple[Path, int]] = []
    cur_d = path.parent
    for _ in range(4):
        if cur_d.exists() and not cur_d.is_symlink():
            try:
                dm = cur_d.stat().st_mode & 0o777
                if (dm & 0o200) == 0:
                    os.chmod(cur_d, dm | 0o200)
                    restores.append((cur_d, dm))
            except OSError:
                pass
        if cur_d.parent == cur_d:
            break
        cur_d = cur_d.parent
    parent_was_sealed = any(d == path.parent for d, _ in restores)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                fm = path.stat().st_mode & 0o777
                if (fm & 0o200) == 0:
                    os.chmod(path, fm | 0o200)
            except OSError:
                pass
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as tfp:
                tfp.write(json.dumps(dict(data), ensure_ascii=False, indent=2) + "\n")
                tfp.flush()
            eff_mode = (mode & ~0o222) if parent_was_sealed else mode
            os.chmod(tmp, eff_mode)
            os.replace(tmp, path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    finally:
        for d_p, orig_m in reversed(restores):
            try:
                os.chmod(d_p, orig_m)
            except OSError:
                pass


def _safe_resolve_under(root: Path, rel_path: str, *, forbid_hidden: bool = True) -> Optional[Path]:
    """Validate rel_path has no traversal, dot-prefixed segments, NUL bytes, or pre-resolve symlinks, and stays under root."""
    rp = str(rel_path or "").strip().lstrip("/")
    if not rp or "\\" in rp or "\x00" in rp:
        return None
    parts = Path(rp).parts
    if not parts:
        return None
    for seg in parts:
        if seg in ("", ".", ".."):
            return None
        if forbid_hidden and seg.startswith("."):
            return None
    root_r = root.resolve()
    cur = root_r
    for seg in parts:
        cur = cur / seg
        try:
            if cur.is_symlink():
                return None
        except (OSError, ValueError):
            return None
    try:
        resolved = cur.resolve()
    except (OSError, ValueError):
        return None
    if root_r not in resolved.parents:
        return None
    return resolved


_IMPORT_LOCK = threading.Lock()


def _load_sibling(cache_name: str, filename: str) -> Any:
    if cache_name in sys.modules:
        return sys.modules[cache_name]
    with _IMPORT_LOCK:
        if cache_name in sys.modules:
            return sys.modules[cache_name]
        here = Path(__file__).resolve().parent
        ws_r = here.parent
        cands = (
            here / filename,
            ws_r / "GewuWeb" / filename,
            ws_r / "GewuSpace/services" / filename,
            ws_r / "GewuSpace/tools" / filename,
        )
        p = next((c for c in cands if c.is_file() and not c.is_symlink()), None)
        if p is None:
            return None
        sp = importlib.util.spec_from_file_location(cache_name, str(p))
        if sp is None or sp.loader is None:
            return None
        mod = importlib.util.module_from_spec(sp)
        try:
            sys.modules[cache_name] = mod
            sp.loader.exec_module(mod)
        except Exception:
            sys.modules.pop(cache_name, None)
            raise
        return mod


def _runtime_python(ws_root: Path) -> str:
    venv = ws_root / ".runtime/install-env/venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if (venv / "pyvenv.cfg").is_file() and py.is_file():
        return str(py)
    return sys.executable


_MAX_WEB_SESSIONS = 64
_MAX_SCAN_SCOPES = 64
_MAX_SCAN_TICKETS = 200
_MAX_SCAN_CARDS = 200


def _run_gw_json(ws_root: Path, env: Mapping[str, str], args: List[str], *, admin_token: str = "") -> Tuple[int, Dict[str, Any]]:
    call_env = dict(env)
    if admin_token.strip():
        call_env["GEWU_ADMIN_TOKEN"] = admin_token.strip()
    run_kw: Dict[str, Any] = {
        "cwd": str(ws_root),
        "env": call_env,
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "check": False,
        "timeout": 60,
    }
    if os.name == "nt":
        run_kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        proc = subprocess.run(
            [_runtime_python(ws_root), "-I", "-X", "utf8", "-B", str(ws_root / "gewu"), *args],
            **run_kw,
        )
    except subprocess.TimeoutExpired:
        return 124, {"ok": False, "error_code": "E_CMD_TIMEOUT", "message": "本地网关命令执行超时（60s）"}
    except OSError as exc:
        return 127, {"ok": False, "error_code": "E_CMD_EXEC_FAILED", "message": f"本地网关命令启动失败：{exc}"}
    raw = (proc.stdout or proc.stderr or "").strip()
    try:
        j_pos = raw.index("{") if "{" in raw else -1
        obj = json.loads(raw[j_pos:]) if j_pos >= 0 else {"ok": proc.returncode == 0}
    except (ValueError, json.JSONDecodeError):
        obj = {"ok": proc.returncode == 0, "raw_output": raw[:1500]}
    if proc.returncode != 0 and isinstance(obj, dict) and obj.get("error_code") == "E_ADMIN_AUTH_REQUIRED":
        obj.setdefault("hint", "工作区已启用超管防护：请先在终端执行 ./gewu.command admin elevate --passphrase-stdin 获取提权令牌，并填入审批台顶部 Admin Token 输入框")
    return proc.returncode, obj


_PENDING_CACHE_LOCK = threading.Lock()
_PENDING_SCOPE_CACHE: Dict[Tuple[str, str, str], Tuple[Tuple[int, int], Dict[str, Any]]] = {}
_PENDING_DOM_META_CACHE: Dict[Tuple[str, str], Tuple[Tuple[int, int, int], Dict[str, Any]]] = {}
_MAX_PENDING_SCOPE_CACHE = 512
_MAX_PENDING_DOM_META_CACHE = 128


def clear_pending_caches() -> None:
    """Clear pending approval scope & domain metadata caches (e.g. on volumes reload)."""
    with _PENDING_CACHE_LOCK:
        _PENDING_SCOPE_CACHE.clear()
        _PENDING_DOM_META_CACHE.clear()
_PENDING_CLOSED_STATUSES = frozenset({"done", "cancelled", "archived", "offline", "retired", "frozen"})
_PENDING_SKIP_DIRS = frozenset({
    "90-system", "S10-system", "_inactive", "G03-slices", "21-slices", "30-slices", "slices",
    "M02-workbench", "K02-workbench", "60-workbench", "00-dropzone", "G01-dropzone", "G01a-dropzone",
    "05-dropzone", "60-exports", "M03-exports", "70-exports", "closed", "archive", "archives",
    "00-index", "G03-sandbox", "30-sandbox", "_shadows", "_rehearsals", "__pycache__",
})
_PENDING_SKIP_ROOT_DIRS = frozenset({
    "GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor",
    "instances", "build", "dist", "logs", "backups", "deploy", "docs",
})
_KERNEL_CODEC_CACHE: Optional[Tuple[Any, Any]] = None


def _get_inproc_kernel_codec(ws_root: Path) -> Tuple[Any, Any]:
    """Load read-only codec + schema via importlib without static kernel dependency."""
    global _KERNEL_CODEC_CACHE
    if _KERNEL_CODEC_CACHE is not None:
        return _KERNEL_CODEC_CACHE
    with _IMPORT_LOCK:
        if _KERNEL_CODEC_CACHE is not None:
            return _KERNEL_CODEC_CACHE
        cands: List[Path] = [ws_root / "GewuForge/runtime", Path(__file__).resolve().parents[1] / "GewuForge/runtime"]
        if ws_root.is_dir():
            for ch in sorted(ws_root.iterdir()):
                if ch.is_dir() and not ch.is_symlink() and (ch / "runtime/kernel/codec.py").is_file():
                    cands.append(ch / "runtime")
                    break
        rt_dir = next((c for c in cands if (c / "kernel/codec.py").is_file()), None)
        if rt_dir is None:
            return None, None
        try:
            pkg_name = "_gewu_ro_rt_pkg"
            k_dir = rt_dir / "kernel"
            if pkg_name not in sys.modules:
                p_sp = importlib.util.spec_from_file_location(pkg_name, str(k_dir / "__init__.py"), submodule_search_locations=[str(k_dir)])
                if p_sp and p_sp.loader:
                    p_mod = importlib.util.module_from_spec(p_sp)
                    sys.modules[pkg_name] = p_mod
                    p_sp.loader.exec_module(p_mod)
            def _ld_sub(sub: str) -> Any:
                full = f"{pkg_name}.{sub}"
                if full in sys.modules:
                    return sys.modules[full]
                sp = importlib.util.spec_from_file_location(full, str(k_dir / f"{sub}.py"))
                if sp is None or sp.loader is None:
                    return None
                m = importlib.util.module_from_spec(sp)
                sys.modules[full] = m
                sp.loader.exec_module(m)
                return m
            _kcodec = _ld_sub("codec")
            _ld_sub("expr")
            _kschema = _ld_sub("schema")
            _KERNEL_CODEC_CACHE = (_kcodec, _kschema)
            return _KERNEL_CODEC_CACHE
        except Exception:  # noqa: BLE001
            return None, None


def _discover_domains_fast(ws_root: Path, env: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    """Zero-subprocess online domain discovery from `<Domain>/DOMAIN.md` + `schema/` (including approved Overlays)."""
    out: List[Dict[str, Any]] = []
    if not ws_root.is_dir():
        return out
    ws_s = str(ws_root.resolve())
    seen_dom_keys: Set[Tuple[str, str]] = set()

    def _read_dom_rec(cache_ns: str, ch: Path, *, is_overlay: bool = False) -> Optional[Dict[str, Any]]:
        dmd = ch / "DOMAIN.md"
        if not dmd.is_file() or dmd.is_symlink():
            return None
        lay_p = ch / "schema/layout.yaml"
        gates_p = ch / "schema/gates.yaml"
        meta_p = ch / "schema/meta.yaml"
        try:
            sig = (
                int(dmd.stat().st_mtime_ns),
                int(lay_p.stat().st_mtime_ns) if lay_p.is_file() else 0,
                int(gates_p.stat().st_mtime_ns) if gates_p.is_file() else 0,
            )
        except OSError:
            return None
        ckey = (cache_ns, ch.name)
        seen_dom_keys.add(ckey)
        with _PENDING_CACHE_LOCK:
            cached = _PENDING_DOM_META_CACHE.get(ckey)
        if cached is not None and cached[0] == sig:
            return cached[1]
        head = dmd.read_text("utf-8-sig", errors="replace")[:1600].replace("\r\n", "\n")
        m_did = re.search(r'^\s*domain_id\s*:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)
        m_al = re.search(r'^\s*(?:cli_alias|domain_alias)\s*:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)
        did = m_did.group(1) if m_did else ch.name
        alias = m_al.group(1) if m_al else did.lower()
        ltxt = lay_p.read_text("utf-8-sig", errors="replace") if (lay_p.is_file() and not lay_p.is_symlink()) else ""
        m_sm = re.search(r'^\s*scope_mode\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', head + "\n" + ltxt, re.M)
        m_sd = re.search(r'^\s*system_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', ltxt, re.M)
        smode = m_sm.group(1).strip() if m_sm else "scoped_instance"
        sdir = (m_sd.group(1).strip().strip("/") if m_sd else "90-system") or "90-system"
        signoff_gates: Set[str] = set()
        if gates_p.is_file() and not gates_p.is_symlink():
            gtxt = gates_p.read_text("utf-8-sig", errors="replace")
            cur_gid = ""
            for ln in gtxt.splitlines():
                mg = re.match(r'^\s*-\s*id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', ln)
                if mg:
                    cur_gid = mg.group(1)
                elif cur_gid and re.match(r'^\s*human_signoff_required\s*:\s*true\s*$', ln, re.I):
                    signoff_gates.add(cur_gid)
        field_orders: Dict[str, Tuple[str, ...]] = {}
        kcodec, kschema = _get_inproc_kernel_codec(ws_root)
        if kschema is not None and meta_p.is_file() and not meta_p.is_symlink():
            try:
                mcfg = kschema.parse_yaml_text(meta_p.read_text("utf-8-sig", errors="replace"))
                objs = mcfg.get("objects") if isinstance(mcfg, Mapping) else {}
                if isinstance(objs, Mapping):
                    for ot, osp in objs.items():
                        if isinstance(osp, Mapping):
                            field_orders[str(ot)] = tuple(dict.fromkeys(str(f) for f in [*(osp.get("required") or []), *(osp.get("required_fields") or [])]))
            except Exception:  # noqa: BLE001
                pass
        rec = {
            "directory": ch.name,
            "domain_id": did,
            "cli_alias": alias,
            "scope_mode": smode,
            "system_dir": sdir,
            "signoff_gates": signoff_gates,
            "field_orders": field_orders,
            "path": str(ch.resolve()),
            "is_overlay": is_overlay,
        }
        with _PENDING_CACHE_LOCK:
            _PENDING_DOM_META_CACHE[ckey] = (sig, rec)
        return rec

    for ch in sorted(ws_root.iterdir(), key=lambda p: p.name.casefold()):
        if not ch.is_dir() or ch.is_symlink() or ch.name.startswith(".") or ch.name in _PENDING_SKIP_ROOT_DIRS:
            continue
        rec = _read_dom_rec(ws_s, ch, is_overlay=False)
        if rec is not None:
            out.append(rec)

    ov_mod = _load_sibling("gewu_wa_ov", "overlay_registry.py")
    if ov_mod is not None and hasattr(ov_mod, "discover_overlay_domains"):
        eff_env = dict(os.environ if env is None else env)
        base_descs = [
            {"domain_id": r["domain_id"], "cli_alias": r["cli_alias"], "path": str(r.get("path") or (ws_root / r["directory"]))}
            for r in out
        ]
        try:
            ov_list, _ = ov_mod.discover_overlay_domains(ws_root, base_descs, eff_env)
        except Exception:  # noqa: BLE001
            ov_list = []
        ov_ns = f"{ws_s}::ov"
        for ov_d in ov_list:
            ov_p_raw = str(ov_d.get("path") or "").strip()
            if not ov_p_raw:
                continue
            ov_p = Path(ov_p_raw)
            if ov_p.is_dir() and not ov_p.is_symlink():
                rec_ov = _read_dom_rec(ov_ns, ov_p.resolve(), is_overlay=True)
                if rec_ov is not None:
                    out.append(rec_ov)

    ov_ns_prefix = f"{ws_s}::ov"
    with _PENDING_CACHE_LOCK:
        for k in [k for k in _PENDING_DOM_META_CACHE if k[0] in (ws_s, ov_ns_prefix) and k not in seen_dom_keys]:
            _PENDING_DOM_META_CACHE.pop(k, None)
        while len(_PENDING_DOM_META_CACHE) > _MAX_PENDING_DOM_META_CACHE:
            _PENDING_DOM_META_CACHE.pop(next(iter(_PENDING_DOM_META_CACHE)), None)
    return out


def _scope_mtime_sig(scope_root: Path, sdir: str) -> Tuple[int, int]:
    """Fast directory/file mtime_ns + count fingerprint across active card folders & state/."""
    max_mt = 0
    cnt = 0
    try:
        st_r = scope_root.stat()
        max_mt = int(st_r.st_mtime_ns)
    except OSError:
        return (0, 0)
    for cur, dnames, fnames in os.walk(scope_root, topdown=True, followlinks=False):
        cp = Path(cur)
        rel_parts = cp.relative_to(scope_root).parts if cp != scope_root else ()
        if not rel_parts:
            dnames[:] = [d for d in dnames if not d.startswith(".") and d not in _PENDING_SKIP_DIRS and not (cp / d).is_symlink()]
        else:
            dnames[:] = [d for d in dnames if not d.startswith(".") and d not in _PENDING_SKIP_DIRS and not (cp / d).is_symlink()]
        try:
            dm = int(cp.stat().st_mtime_ns)
            if dm > max_mt:
                max_mt = dm
        except OSError:
            pass
        for fn in fnames:
            if not fn.endswith(".md") or fn.startswith("."):
                continue
            cnt += 1
            try:
                fm = int((cp / fn).stat().st_mtime_ns)
                if fm > max_mt:
                    max_mt = fm
            except OSError:
                pass
    for sp_rel in dict.fromkeys((
        f"{sdir}/state/gates.json",
        "90-system/state/gates.json",
        "S10-system/state/gates.json",
        f"{sdir}/state/gate-signoffs.json",
        "90-system/state/gate-signoffs.json",
    )):
        gp = scope_root / sp_rel
        if gp.is_file() and not gp.is_symlink():
            try:
                gm = int(gp.stat().st_mtime_ns)
                if gm > max_mt:
                    max_mt = gm
                cnt += 1
            except OSError:
                pass
    return (max_mt, cnt)


def _scan_scope_pending_inproc(
    ws_root: Path,
    dom_info: Mapping[str, Any],
    scope_id: str,
    scope_root: Path,
) -> Dict[str, Any]:
    """Zero-subprocess in-process scan of one scope for pending tickets, gates, and questions."""
    did = str(dom_info["domain_id"])
    alias = str(dom_info["cli_alias"])
    sdir = str(dom_info["system_dir"])
    signoff_gates: Set[str] = set(dom_info.get("signoff_gates") or ())
    field_orders: Mapping[str, Tuple[str, ...]] = dom_info.get("field_orders") or {}
    kcodec, _ = _get_inproc_kernel_codec(ws_root)

    p_tickets: List[Dict[str, Any]] = []
    p_gates: List[Dict[str, Any]] = []
    p_questions: List[Dict[str, Any]] = []
    truncated = False

    # 1. Pending human signoff gates from state/gates.json (microkernel `records` + legacy `gates`) & Overlay evaluation
    if signoff_gates:
        for sp_rel in dict.fromkeys((f"{sdir}/state/gates.json", "S10-system/state/gates.json", "90-system/state/gates.json")):
            gp = scope_root / sp_rel
            if not gp.is_file() or gp.is_symlink():
                continue
            try:
                gstate = json.loads(gp.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                gstate = {}
            gmap: Dict[str, Any] = {}
            if isinstance(gstate, Mapping):
                if isinstance(gstate.get("records"), Mapping) or isinstance(gstate.get("gates"), Mapping):
                    if isinstance(gstate.get("gates"), Mapping):
                        gmap.update(gstate["gates"])
                    if isinstance(gstate.get("records"), Mapping):
                        gmap.update(gstate["records"])
                else:
                    gmap.update(gstate)
            for gid, grec in sorted(gmap.items()):
                if not isinstance(grec, Mapping):
                    continue
                raw_k, key_pkg = (str(gid).split("::", 1) if "::" in str(gid) else (str(gid), ""))
                pkg_id = str(grec.get("package_id") or grec.get("package") or key_pkg or "").strip()
                base_gid = str(grec.get("gate_id") or raw_k).split("@", 1)[0].split("::", 1)[0].strip()
                if base_gid not in signoff_gates or bool(grec.get("human_signoff")):
                    continue
                gst = str(grec.get("status") or grec.get("gate_status") or "").strip()
                rev_st = str(grec.get("review_status") or "").strip().upper()
                is_legacy_await = gst in ("AWAITING_HUMAN_SIGNOFF", "PENDING_SIGNOFF", "READY_FOR_SIGNOFF")
                is_kernel_await = rev_st in ("PASS", "WARN_PASS") and gst.upper() not in (
                    "PASSED", "FROZEN", "DONE", "FAILED", "REJECTED"
                )
                if is_legacy_await or is_kernel_await:
                    pack_digest = str(
                        grec.get("reviewed_pack_digest")
                        or grec.get("pack_digest")
                        or grec.get("signoff_pack_digest")
                        or grec.get("active_pack_digest")
                        or ""
                    ).strip()
                    g_item: Dict[str, Any] = {
                        "domain": did,
                        "alias": alias,
                        "cli_alias": alias,
                        "scope": scope_id,
                        "gate": base_gid,
                        "status": gst if is_legacy_await else "AWAITING_HUMAN_SIGNOFF",
                        "pack_digest": pack_digest,
                    }
                    if pkg_id:
                        g_item["package"] = pkg_id
                    p_gates.append(g_item)
            break
        if dom_info.get("is_overlay") and not p_gates:
            dm = _load_sibling("gewu_wa_dm", "domain_manager.py")
            dom_path_s = str(dom_info.get("path") or "").strip()
            if dm is not None and dom_path_s and hasattr(dm, "_load_domain_schemas") and hasattr(dm, "_evaluate_overlay_gates"):
                try:
                    sch = dm._load_domain_schemas(Path(dom_path_s), domain_id=did)
                    ev = dm._evaluate_overlay_gates(scope_root, sch)
                    for grow in (ev.get("gates") or []):
                        if not isinstance(grow, Mapping):
                            continue
                        gid_ov = str(grow.get("id") or "").strip()
                        if gid_ov in signoff_gates and not grow.get("human_signoff") and str(grow.get("status") or "") == "AWAITING_HUMAN_SIGNOFF":
                            p_gates.append({
                                "domain": did,
                                "alias": alias,
                                "cli_alias": alias,
                                "scope": scope_id,
                                "gate": gid_ov,
                                "status": "AWAITING_HUMAN_SIGNOFF",
                                "pack_digest": str(grow.get("pack_digest") or ""),
                            })
                except Exception:  # noqa: BLE001
                    pass

    # 2. Active cards scan (tickets + open_questions/provisional)
    scanned_cards = 0
    for cur, dnames, fnames in os.walk(scope_root, topdown=True, followlinks=False):
        cp = Path(cur)
        dnames[:] = sorted(d for d in dnames if not d.startswith(".") and d not in _PENDING_SKIP_DIRS and not (cp / d).is_symlink())
        for fn in sorted(fnames):
            if not fn.endswith(".md") or fn.startswith(".") or fn in ("INDEX.md", "README.md") or fn.startswith("MANIFEST-"):
                continue
            fp = cp / fn
            if fp.is_symlink() or not fp.is_file():
                continue
            scanned_cards += 1
            if scanned_cards > _MAX_SCAN_CARDS and alias != "ticket":
                truncated = True
                break
            try:
                with fp.open("rb") as fobj:
                    head_b = fobj.read(65536)
            except OSError:
                continue
            if not head_b.startswith((b"---\n", b"---\r\n", b"\xef\xbb\xbf---\n", b"\xef\xbb\xbf---\r\n")):
                continue
            head_txt = head_b.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
            end_fm = head_txt.find("\n---\n", 4)
            fm_txt = head_txt[4:end_fm] if end_fm > 0 else head_txt[4:]
            is_ticket_cand = (alias == "ticket") and ("pre_review_status" in fm_txt or "need_human" in fm_txt or "escalate_human" in fm_txt)
            is_q_cand = ("provisional" in fm_txt) or ("open_questions:" in fm_txt and "open_questions: []" not in fm_txt)
            if not is_ticket_cand and not is_q_cand:
                continue
            try:
                full_txt = fp.read_text("utf-8-sig", errors="replace")
            except OSError:
                continue
            if kcodec is not None:
                try:
                    meta, body, _ = kcodec.parse_card_markdown(full_txt)
                except Exception:  # noqa: BLE001
                    continue
            else:
                continue
            if not isinstance(meta, Mapping):
                continue
            cid = str(meta.get("id") or "").strip()
            obj_t = str(meta.get("object_type") or "").strip()
            st_c = str(meta.get("status") or "").strip()
            if not cid or not obj_t:
                continue
            exp_sha = ""
            if kcodec is not None:
                try:
                    exp_sha = str(kcodec.sha256_16(kcodec.serialize_card_markdown(dict(meta), body, extra_field_order=field_orders.get(obj_t, ()))))
                except Exception:  # noqa: BLE001
                    exp_sha = str(kcodec.sha256_16(body.strip()))
            if is_ticket_cand and st_c not in _PENDING_CLOSED_STATUSES:
                if str(meta.get("pre_review_status") or "") == "pending" or meta.get("need_human") is True or meta.get("escalate_human") is True:
                    p_tickets.append({
                        "domain": did,
                        "alias": alias,
                        "cli_alias": alias,
                        "scope": scope_id,
                        "id": cid,
                        "object_type": obj_t,
                        "title": str(meta.get("title") or ""),
                        "status": st_c,
                        "pre_review_status": str(meta.get("pre_review_status") or ""),
                        "write_scope": list(meta.get("write_scope") or []) if isinstance(meta.get("write_scope"), list) else [],
                        "expected_sha": exp_sha,
                        "approval_sha256": exp_sha,
                    })
            if is_q_cand and st_c not in _PENDING_CLOSED_STATUSES:
                raw_oqs = meta.get("open_questions") if isinstance(meta.get("open_questions"), list) else []
                q_texts = [str(q_el.get("question") if isinstance(q_el, Mapping) else q_el) for q_el in raw_oqs if q_el]
                if q_texts or st_c == "provisional":
                    p_questions.append({
                        "domain": did,
                        "alias": alias,
                        "cli_alias": alias,
                        "scope": scope_id,
                        "id": cid,
                        "object_type": obj_t,
                        "title": str(meta.get("title") or ""),
                        "status": st_c,
                        "open_questions": len(q_texts),
                        "questions": q_texts,
                        "expected_sha": exp_sha,
                        "approval_sha256": exp_sha,
                    })
        if truncated:
            break

    return {
        "pending_tickets": p_tickets,
        "pending_gates": p_gates,
        "pending_questions": p_questions,
        "truncated": truncated,
    }


def collect_pending_approvals(ws_root: Path, env: Mapping[str, str], *, domain_filter: str = "") -> Dict[str, Any]:
    """Zero-subprocess mtime-cached pending approvals collector (scales to dozens of domains & large volumes)."""
    pending_tickets: List[Dict[str, Any]] = []
    pending_gates: List[Dict[str, Any]] = []
    pending_questions: List[Dict[str, Any]] = []
    truncated = False

    ws_res = ws_root.resolve()
    ws_s = str(ws_res)
    cm = _load_sibling("gewu_web_common", "_common.py")
    domains = _discover_domains_fast(ws_res, env)
    if domain_filter.strip():
        df = domain_filter.strip().casefold()
        domains = [d for d in domains if df in {str(d.get("cli_alias") or "").casefold(), str(d.get("directory") or "").casefold(), str(d.get("domain_id") or "").casefold()}]

    seen_scope_keys: Set[Tuple[str, str, str]] = set()
    for d in domains:
        did = str(d["domain_id"])
        smode = str(d["scope_mode"])
        sdir = str(d["system_dir"])
        vbase = (
            Path(str(env.get("GEWU_DATA_ROOT") or "")).resolve()
            if str(env.get("GEWU_DATA_ROOT") or "").strip()
            else (cm.resolve_volumes_root(ws_res, env, did) if (cm is not None and hasattr(cm, "resolve_volumes_root")) else (ws_res / "volumes").resolve())
        )
        dvol = vbase / f"{did}-data"
        if not dvol.is_dir() or dvol.is_symlink():
            continue
        scope_pairs: List[Tuple[str, Path]] = []
        if smode == "singleton":
            scope_pairs.append(("default", dvol))
        else:
            try:
                all_sc = [
                    ch for ch in sorted(dvol.iterdir(), key=lambda p: p.name)
                    if ch.is_dir() and not ch.is_symlink() and not ch.name.startswith((".", "_")) and ch.name not in _PENDING_SKIP_DIRS
                ]
            except OSError:
                all_sc = []
            if len(all_sc) > _MAX_SCAN_SCOPES:
                truncated = True
            for ch in all_sc[:_MAX_SCAN_SCOPES]:
                scope_pairs.append((ch.name, ch))

        for sc, sc_root in scope_pairs:
            sig = _scope_mtime_sig(sc_root, sdir)
            ckey = (ws_s, did, sc)
            seen_scope_keys.add(ckey)
            with _PENDING_CACHE_LOCK:
                hit = _PENDING_SCOPE_CACHE.get(ckey)
            if hit is not None and hit[0] == sig:
                sc_res = hit[1]
            else:
                sc_res = _scan_scope_pending_inproc(ws_res, d, sc, sc_root)
                with _PENDING_CACHE_LOCK:
                    _PENDING_SCOPE_CACHE[ckey] = (sig, sc_res)
            pending_tickets.extend(sc_res["pending_tickets"])
            pending_gates.extend(sc_res["pending_gates"])
            pending_questions.extend(sc_res["pending_questions"])
            if sc_res.get("truncated"):
                truncated = True

    with _PENDING_CACHE_LOCK:
        if not domain_filter.strip():
            for k in [k for k in _PENDING_SCOPE_CACHE if k[0] == ws_s and k not in seen_scope_keys]:
                _PENDING_SCOPE_CACHE.pop(k, None)
        while len(_PENDING_SCOPE_CACHE) > _MAX_PENDING_SCOPE_CACHE:
            _PENDING_SCOPE_CACHE.pop(next(iter(_PENDING_SCOPE_CACHE)), None)

    return {
        "schema": "gewu.web-approvals/v1",
        "ok": True,
        "truncated": truncated,
        "counts": {
            "tickets": len(pending_tickets),
            "gates": len(pending_gates),
            "questions_or_provisional": len(pending_questions),
            "total": len(pending_tickets) + len(pending_gates) + len(pending_questions),
        },
        "pending_tickets": pending_tickets,
        "pending_gates": pending_gates,
        "pending_questions": pending_questions,
    }


def _render_console_html(csrf_token: str) -> str:
    safe_csrf_js = json.dumps(csrf_token).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>格物本地审批台 (127.0.0.1)</title>
<link rel="icon" type="image/svg+xml" href="/webos/assets/vi/favicon.svg">
<link rel="icon" type="image/x-icon" href="/favicon.ico">
<link rel="apple-touch-icon" sizes="180x180" href="/webos/assets/vi/apple-touch-icon.png">
<style>
* {{ box-sizing: border-box; }}
body {{ font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Segoe UI", sans-serif; margin: 0; padding: 36px 24px 64px; color: #111827; background: #f6f7f9; font-size: 15px; line-height: 1.6; -webkit-font-smoothing: antialiased; }}
.shell {{ max-width: 1020px; margin: 0 auto; background: #ffffff; border: 1px solid rgba(15, 23, 42, 0.08); border-radius: 20px; padding: 32px 36px; box-shadow: 0 4px 20px rgba(15, 23, 42, 0.04); }}
h1 {{ font-size: 32px; font-weight: 400; letter-spacing: -0.02em; margin: 0 0 8px 0; }}
h2 {{ font-size: 18px; font-weight: 600; margin: 26px 0 12px; color: #111827; }}
.sub {{ color: #6b7280; font-size: 14px; margin-bottom: 20px; }}
.bar {{ display: flex; gap: 12px; align-items: center; background: #f3f4f6; border: 1px solid rgba(15, 23, 42, 0.08); border-radius: 14px; padding: 12px 16px; margin-bottom: 18px; flex-wrap: wrap; }}
.bar label {{ font-size: 14px; font-weight: 600; white-space: nowrap; color: #374151; }}
input.txt {{ flex: 1; min-width: 240px; border: 1px solid rgba(15, 23, 42, 0.14); border-radius: 999px; padding: 9px 16px; font-size: 14.5px; background: #ffffff; color: #111827; outline: none; }}
input.txt:focus {{ border-color: #6256f9; box-shadow: 0 0 0 3px rgba(98, 86, 249, 0.12); }}
.card {{ background: #f6f7f9; border: 1px solid rgba(15, 23, 42, 0.08); border-radius: 16px; padding: 18px 20px; margin-bottom: 14px; }}
.badge {{ display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12.5px; font-weight: 550; background: rgba(98, 86, 249, 0.10); color: #4f46e5; margin-right: 8px; }}
.warn {{ background: #fffbeb; border: 1px solid #fcd34d; color: #b45309; padding: 12px 16px; border-radius: 12px; font-size: 14px; margin-bottom: 16px; }}
.qrow {{ display: flex; gap: 10px; align-items: center; margin-top: 12px; flex-wrap: wrap; }}
button {{ cursor: pointer; border: 1px solid rgba(15, 23, 42, 0.14); border-radius: 999px; height: 38px; padding: 0 18px; font-size: 14px; font-weight: 500; background: #ffffff; color: #111827; margin-right: 8px; transition: background 0.14s, border-color 0.14s; }}
button:hover {{ background: #eaecf0; }}
button.primary {{ background: #6256f9; color: #ffffff; border-color: #6256f9; font-weight: 550; }}
button.primary:hover {{ background: #5245e8; border-color: #5245e8; }}
pre {{ background: #ffffff; border: 1px solid rgba(15, 23, 42, 0.08); padding: 12px 14px; border-radius: 12px; font-size: 13px; overflow-x: auto; color: #374151; margin: 12px 0; }}
#status {{ font-size: 15px; font-weight: 550; color: #374151; margin-bottom: 14px; }}
</style>
</head>
<body>
<div class="shell">
<h1>格物空间本地审批台</h1>
<div class="sub">仅绑定 127.0.0.1 · 256-bit 会话鉴权 · 乐观锁 (--expected-sha) 网关直通 · 30 分钟空闲自动退出 · <a href="/?ui=webos" style="color:#6256f9;text-decoration:none;font-weight:600">进入完整 WebOS 工作台 →</a></div>
<div class="bar">
  <label for="admin-token">超管口令 (Admin Token)：</label>
  <input id="admin-token" class="txt" type="password" autocomplete="off" placeholder="可选：粘贴 admin elevate 产出的 gwa_... 提权令牌（X-Gewu-Admin-Token）">
</div>
<div id="trunc-warn" class="warn" style="display:none"></div>
<div id="status">加载待批签队列...</div>
<div id="list"></div>
</div>
<script>
const CSRF = {safe_csrf_js};
function postHeaders() {{
  const h = {{'Content-Type': 'application/json', 'X-Gewu-CSRF': CSRF}};
  const adm = (document.getElementById('admin-token').value || '').trim();
  if (adm) h['X-Gewu-Admin-Token'] = adm;
  return h;
}}
async function postJson(url, payload) {{
  const res = await fetch(url, {{method: 'POST', credentials: 'same-origin', headers: postHeaders(), body: JSON.stringify(payload)}});
  const data = await res.json();
  alert(JSON.stringify(data));
  await loadQueue();
}}
function mkHeader(domain, scope, idStr, titleStr) {{
  const top = document.createElement('div');
  const bg = document.createElement('span');
  bg.className = 'badge';
  bg.textContent = domain + '/' + scope;
  const st = document.createElement('strong');
  st.textContent = idStr + ' ';
  const tt = document.createElement('span');
  tt.textContent = titleStr || '';
  top.appendChild(bg);
  top.appendChild(st);
  top.appendChild(tt);
  return top;
}}
async function loadQueue() {{
  const r = await fetch('/api/pending', {{credentials: 'same-origin'}});
  const d = await r.json();
  const tw = document.getElementById('trunc-warn');
  if (d.truncated) {{
    tw.style.display = 'block';
    tw.textContent = '提示：当前待审扫描触及单页保护上限（truncated=true），处理部分条目后刷新即可继续加载其余项。';
  }} else {{
    tw.style.display = 'none';
  }}
  document.getElementById('status').textContent = `待处理合计：${{d.counts.total}} 项（工单 ${{d.counts.tickets}} / 门禁 ${{d.counts.gates}} / 待裁决与降精度 ${{d.counts.questions_or_provisional}}）`;
  const box = document.getElementById('list');
  box.innerHTML = '';

  if ((d.pending_tickets || []).length) {{
    const h2 = document.createElement('h2');
    h2.textContent = '1. 待前置审阅 / 人工协同工单';
    box.appendChild(h2);
    for (const t of d.pending_tickets) {{
      const el = document.createElement('div');
      el.className = 'card';
      el.appendChild(mkHeader(t.domain, t.scope, t.id, t.title));
      const pre = document.createElement('pre');
      pre.textContent = `status=${{t.status}} | pre_review=${{t.pre_review_status}} | sha=${{t.expected_sha}} | write_scope=${{JSON.stringify(t.write_scope)}}`;
      el.appendChild(pre);
      for (const dec of ['approved', 'rejected']) {{
        const b = document.createElement('button');
        b.className = dec === 'approved' ? 'primary' : '';
        b.textContent = dec === 'approved' ? '批准前置审阅' : '驳回';
        b.onclick = () => postJson('/api/approve-ticket', {{scope: t.scope, id: t.id, expected_sha: t.expected_sha, decision: dec}});
        el.appendChild(b);
      }}
      box.appendChild(el);
    }}
  }}

  if ((d.pending_gates || []).length) {{
    const h2 = document.createElement('h2');
    h2.textContent = '2. 待人类签批门禁 (human-signoff)';
    box.appendChild(h2);
    for (const g of d.pending_gates) {{
      const el = document.createElement('div');
      el.className = 'card';
      el.appendChild(mkHeader(g.domain, g.scope, g.gate, g.status));
      const pre = document.createElement('pre');
      pre.textContent = `gate=${{g.gate}}${{g.package ? ' (' + g.package + ')' : ''}} | status=${{g.status}} | pack_digest=${{g.pack_digest}}`;
      el.appendChild(pre);
      const row = document.createElement('div');
      row.className = 'qrow';
      const inp = document.createElement('input');
      inp.className = 'txt';
      inp.placeholder = '签批备注（默认：Approved via local web approval console）';
      const btn = document.createElement('button');
      btn.className = 'primary';
      btn.textContent = '人工签批放行';
      btn.onclick = () => postJson('/api/signoff-gate', {{
        domain: g.alias, scope: g.scope, gate: g.gate,
        ...(g.package ? {{package: g.package}} : {{}}),
        expected_sha: g.pack_digest, note: inp.value.trim() || 'Approved via local web approval console'
      }});
      row.appendChild(inp);
      row.appendChild(btn);
      el.appendChild(row);
      box.appendChild(el);
    }}
  }}

  if ((d.pending_questions || []).length) {{
    const h2 = document.createElement('h2');
    h2.textContent = '3. 待裁决疑问 (open_questions) 与降精度卡片 (provisional)';
    box.appendChild(h2);
    for (const q of d.pending_questions) {{
      const el = document.createElement('div');
      el.className = 'card';
      el.appendChild(mkHeader(q.domain, q.scope, q.id, q.title));
      const pre = document.createElement('pre');
      pre.textContent = `status=${{q.status}} | open_questions=${{q.open_questions}} | sha=${{q.expected_sha}}`;
      el.appendChild(pre);
      const qs = Array.isArray(q.questions) ? q.questions : [];
      if (qs.length > 0) {{
        qs.forEach((qTxt, idx) => {{
          const row = document.createElement('div');
          row.className = 'qrow';
          const lbl = document.createElement('div');
          lbl.style.width = '100%';
          lbl.style.fontSize = '13px';
          lbl.textContent = `[Q#${{idx}}] ${{qTxt}}`;
          const inp = document.createElement('input');
          inp.className = 'txt';
          inp.placeholder = `输入 Q#${{idx}} 裁决答复...`;
          const btn = document.createElement('button');
          btn.className = 'primary';
          btn.textContent = '裁决回写';
          btn.onclick = () => {{
            const ans = inp.value.trim();
            if (!ans) {{ alert('请先输入裁决答复'); return; }}
            postJson('/api/resolve-question', {{
              domain: q.alias, scope: q.scope, id: q.id,
              question_index: idx, expected_sha: q.expected_sha, answer: ans
            }});
          }};
          row.appendChild(lbl);
          row.appendChild(inp);
          row.appendChild(btn);
          el.appendChild(row);
        }});
      }} else if (q.status === 'provisional') {{
        const row = document.createElement('div');
        row.className = 'qrow';
        const inp = document.createElement('input');
        inp.className = 'txt';
        inp.value = 'confirmed';
        inp.placeholder = '目标转正状态（如 confirmed / active）';
        const bOk = document.createElement('button');
        bOk.className = 'primary';
        bOk.textContent = '转正';
        bOk.onclick = () => postJson('/api/resolve-question', {{
          domain: q.alias, scope: q.scope, id: q.id,
          expected_sha: q.expected_sha, target_status: inp.value.trim() || 'confirmed'
        }});
        const bRev = document.createElement('button');
        bRev.textContent = '打回修订 (revising)';
        bRev.onclick = () => postJson('/api/resolve-question', {{
          domain: q.alias, scope: q.scope, id: q.id,
          expected_sha: q.expected_sha, target_status: 'revising'
        }});
        row.appendChild(inp);
        row.appendChild(bOk);
        row.appendChild(bRev);
        el.appendChild(row);
      }}
      box.appendChild(el);
    }}
  }}
}}
loadQueue();
</script>
</body>
</html>
"""


