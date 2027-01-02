#!/usr/bin/env python3
"""Warm Ring 0 CLI/MCP RPC daemon (:18765), dynamic layout-driven 0444 seal guard & local Git time-machine.

Batch 2 (SYS-Track-A) control-plane daemon (Python 3.9+ stdlib only):
- Runs permanently unprivileged inside Ring 0 (`gewu-kernel`, aligned to host UID/GID).
- Exposes `POST /v1/cli-rpc`, `POST /v1/mcp-rpc`, `GET /v1/health` authenticated by 256-bit
  `/volumes/.gewu/cli-session.token` (0600, zero docker.sock exposure).
- Keeps root gateway `gewu` and sealed in-process kernel dispatch warm in memory (~5-15ms server execution).
- `VolumeSealGuard` reads each domain's `schema/layout.yaml` `zones` dynamically (ZERO hardcoded directory names):
  * `kind in ("staging", "unmanaged")` (including `path_glob` like `50-projects/*/05-dropzone` or `00-dropzone`)
    stay writable (`2775` on Ext4, auto-fallback `0775` on OrbStack VirtioFS).
  * Formal `partitions`, `system_dir`, and `projection` stay sealed `0555 / 0444` outside Ring 0 transactions.
- Physically rejects high-risk human-only actions (`human-signoff`, `space governance`, `pack approve`,
  `peer push/accept`, `--by User`) on the `:18765` CLI RPC channel and returns an `escalation_card`.
- Provides single-directory human helpers (`<alias> unlock <ID>`, `seal`, `history`, `rollback --to <ref>`)
  backed by `LOCAL_ONLY` per-domain Git snapshots via `volume_git.py`.
"""
from __future__ import annotations

import argparse
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
try:
    import fcntl
except ImportError:  # Windows has no fcntl; domain_exclusive_lock uses msvcrt
    fcntl = None  # type: ignore[assignment]
import fnmatch
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qs, urlparse

DAEMON_SCHEMA = "gewu.cli-daemon/v1"
DEFAULT_HOST = os.environ.get("GEWU_DAEMON_HOST") or ("0.0.0.0" if Path("/.dockerenv").is_file() else "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("GEWU_DAEMON_PORT") or "18765")
MAX_RPC_BODY_BYTES = 12 * 1024 * 1024
_HUMAN_RESERVED = frozenset({"user", "admin", "superadmin", "human"})
_INPROCESS_DOMAIN_CMDS = frozenset({
    "status", "describe", "query", "search", "capabilities",
})
_READONLY_DOMAIN_CMDS = frozenset({"status", "describe", "query", "search", "capabilities"})
_READONLY_OPS_MODES = frozenset({"list-scopes", "verify-firmware", "verify-chain", "validate-commit", "shadow-diff"})
_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9._/@^~-]{1,120}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,80}$")

_EXEC_LOCK = threading.RLock()
_DOMAIN_LOCKS: Dict[str, threading.RLock] = {}
_DOMAIN_LOCKS_GUARD = threading.Lock()
_LOADED_MOD_LOCK = threading.Lock()
_LOADED_MOD_CACHE: Dict[Tuple[str, str], Tuple[int, Any]] = {}
_MAX_MCP_STATES = 64


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def _chmod_safe(path: Path, mode: int, *, fallback_mode: Optional[int] = None) -> bool:
    if _is_link(path):
        return False
    try:
        os.chmod(path, mode)
        return True
    except PermissionError:
        if fallback_mode is not None:
            try:
                os.chmod(path, fallback_mode)
                return True
            except OSError:
                return False
        return False
    except OSError:
        return False


def _load_mod(cache_name: str, path: Path) -> Any:
    if not path.is_file() or _is_link(path):
        return None
    try:
        res_p = str(path.resolve())
        mt_ns = int(path.stat().st_mtime_ns)
    except OSError:
        return None
    ckey = (cache_name, res_p)
    with _LOADED_MOD_LOCK:
        hit = _LOADED_MOD_CACHE.get(ckey)
        if hit is not None and hit[0] == mt_ns:
            return hit[1]
        if path.suffix == ".py":
            spec = importlib.util.spec_from_file_location(cache_name, res_p)
        else:
            spec = importlib.util.spec_from_loader(cache_name, importlib.machinery.SourceFileLoader(cache_name, res_p))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[cache_name] = mod
        try:
            spec.loader.exec_module(mod)
        except ImportError:
            sys.modules.pop(cache_name, None)
            return None
        _LOADED_MOD_CACHE[ckey] = (mt_ns, mod)
        return mod


def _get_domain_lock(domain_id: str) -> threading.RLock:
    with _DOMAIN_LOCKS_GUARD:
        lk = _DOMAIN_LOCKS.get(domain_id)
        if lk is None:
            lk = threading.RLock()
            _DOMAIN_LOCKS[domain_id] = lk
        return lk


def _clean_rel_dir(raw: str) -> str:
    s = str(raw or "").strip().strip("/")
    if not s or "\\" in s or ":" in s or any(pt in ("", ".", "..") or pt.startswith(".") for pt in s.split("/")):
        return ""
    return s


def parse_domain_layout_zones(dom_dir: Path) -> Dict[str, Any]:
    """Read a domain's `schema/layout.yaml` dynamically to classify writable vs sealed zones (C7)."""
    ly = dom_dir / "schema/layout.yaml"
    txt = ly.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n") if (ly.is_file() and not _is_link(ly)) else ""

    m_sys = re.search(r'^\s*system_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', txt, re.M)
    system_dir = _clean_rel_dir(m_sys.group(1)) if m_sys else "90-system"
    m_sm = re.search(r'^\s*scope_mode\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', txt, re.M)
    scope_mode = m_sm.group(1).strip() if m_sm else "scoped_instance"

    writable_dirs: Set[str] = set()
    writable_globs: Set[str] = set()
    output_dirs: Set[str] = set()
    projection_dirs: Set[str] = set()
    partitions: Set[str] = set()

    # Parse `zones:` block (supports both inline `{kind: ...}` and multi-line indented mappings)
    in_zones = False
    in_parts = False
    cur_zone = ""
    cur_props: Dict[str, str] = {}

    def _flush_zone() -> None:
        nonlocal cur_zone, cur_props
        if not cur_zone:
            return
        kind = str(cur_props.get("kind") or "").strip().lower()
        pglob = str(cur_props.get("path_glob") or "").strip().strip("/")
        if kind in ("staging", "unmanaged"):
            if pglob:
                writable_globs.add(pglob)
            else:
                cz = _clean_rel_dir(cur_zone)
                if cz:
                    writable_dirs.add(cz)
        elif kind == "output":
            cz = _clean_rel_dir(cur_zone)
            if cz:
                output_dirs.add(cz)
        elif kind == "projection":
            cz = _clean_rel_dir(cur_zone)
            if cz:
                projection_dirs.add(cz)
        cur_zone = ""
        cur_props = {}

    for raw_ln in txt.splitlines():
        if not raw_ln.strip() or raw_ln.lstrip().startswith("#"):
            continue
        if not raw_ln.startswith((" ", "\t")):
            _flush_zone()
            in_zones = raw_ln.strip().startswith("zones:")
            in_parts = raw_ln.strip().startswith("partitions:")
            continue
        if in_zones:
            m_z = re.match(r"^  ([A-Za-z0-9_./-]+)\s*:\s*(.*)$", raw_ln)
            if m_z:
                _flush_zone()
                cur_zone = m_z.group(1).strip()
                rest = m_z.group(2).strip()
                if rest.startswith("{") and "}" in rest:
                    inner = rest[1 : rest.rfind("}")]
                    mk = re.search(r'\bkind\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?', inner)
                    mg = re.search(r'\bpath_glob\s*:\s*["\']?([^"\',}\s]+)["\']?', inner)
                    if mk:
                        cur_props["kind"] = mk.group(1)
                    if mg:
                        cur_props["path_glob"] = mg.group(1)
                    _flush_zone()
                continue
            m_sub = re.match(r"^    ([a-z_]+)\s*:\s*(.*)$", raw_ln)
            if m_sub and cur_zone:
                sk, sv = m_sub.group(1), m_sub.group(2).strip()
                if "#" in sv and not sv.startswith(('"', "'")):
                    sv = sv.split("#", 1)[0].strip()
                if len(sv) >= 2 and sv[0] == sv[-1] and sv[0] in ('"', "'"):
                    sv = sv[1:-1]
                cur_props[sk] = sv.strip()
        elif in_parts:
            m_p = re.match(r'^\s+([A-Za-z0-9_-]+)\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', raw_ln)
            if m_p:
                pv = _clean_rel_dir(m_p.group(2))
                if pv:
                    partitions.add(pv.split("/", 1)[0])
    _flush_zone()

    return {
        "scope_mode": scope_mode,
        "system_dir": system_dir or "90-system",
        "writable_dirs": sorted(writable_dirs),
        "writable_globs": sorted(writable_globs),
        "output_dirs": sorted(output_dirs),
        "projection_dirs": sorted(projection_dirs),
        "partitions": sorted(partitions),
    }


def _match_writable_rel(rel_posix: str, policy: Mapping[str, Any]) -> bool:
    rel = rel_posix.strip("/")
    if not rel:
        return False
    parts = rel.split("/")
    top = parts[0]
    if top in (policy.get("writable_dirs") or ()):
        return True
    for g in (policy.get("writable_globs") or ()):
        g_norm = str(g).strip("/")
        if not g_norm:
            continue
        if fnmatch.fnmatch(rel, g_norm) or fnmatch.fnmatch(rel, f"{g_norm}/*"):
            return True
        # Match nested descendants under a glob directory
        g_parts = g_norm.split("/")
        if len(parts) >= len(g_parts) and fnmatch.fnmatch("/".join(parts[: len(g_parts)]), g_norm):
            return True
    return False


def _is_ancestor_of_writable(rel_posix: str, policy: Mapping[str, Any]) -> bool:
    """Return True if a directory (e.g., `50-projects` or `50-projects/<proj>`) contains a writable glob subdir."""
    rel = rel_posix.strip("/")
    if not rel:
        return True
    r_parts = rel.split("/")
    for g in (policy.get("writable_globs") or ()):
        g_parts = str(g).strip("/").split("/")
        if len(r_parts) < len(g_parts):
            if all(fnmatch.fnmatch(rp, gp) for rp, gp in zip(r_parts, g_parts)):
                return True
    return False


class VolumeSealGuard:
    """Dynamic layout-driven 0444 seal manager (zero microkernel edits, VirtioFS-safe)."""

    def __init__(self, ws_root: Path, data_root: Path, runtime_root: Path, overlay_root: Path) -> None:
        self.ws_root = ws_root.resolve()
        self.data_root = data_root.resolve()
        self.runtime_root = runtime_root.resolve()
        self.overlay_root = overlay_root.resolve()
        self.locks_dir = self.runtime_root / "locks"
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        self._policies: Dict[str, Dict[str, Any]] = {}

    def register_domains(self, domains: Sequence[Mapping[str, Any]]) -> None:
        for d in domains:
            did = str(d.get("domain_id") or d.get("app_id") or d.get("directory") or "").strip()
            dpath = Path(str(d.get("path") or ""))
            if did and dpath.is_dir():
                self._policies[did] = parse_domain_layout_zones(dpath)

    def get_policy(self, domain_id: str) -> Dict[str, Any]:
        return self._policies.get(domain_id) or {
            "scope_mode": "scoped_instance",
            "system_dir": "90-system",
            "writable_dirs": ["05-dropzone", "60-workbench"],
            "writable_globs": [],
            "output_dirs": ["60-exports"],
            "projection_dirs": ["00-index"],
            "partitions": [],
        }

    def unlocked_path(self) -> Path:
        return self.overlay_root / "unlocked.json"

    def load_unlocked(self) -> Dict[str, Dict[str, Any]]:
        p = self.unlocked_path()
        if not p.is_file() or _is_link(p):
            return {}
        try:
            obj = json.loads(p.read_text("utf-8"))
            items = obj.get("cards") if isinstance(obj, dict) else {}
            return dict(items) if isinstance(items, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save_unlocked(self, cards: Mapping[str, Any]) -> None:
        self.overlay_root.mkdir(parents=True, exist_ok=True)
        p = self.unlocked_path()
        if p.exists() and _is_link(p):
            return
        if p.exists():
            _chmod_safe(p, 0o644)
        fd, tmp = tempfile.mkstemp(prefix=".unlk-", suffix=".tmp", dir=str(self.overlay_root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                fp.write(json.dumps({"schema": "gewu.unlocked/v1", "cards": dict(cards)}, ensure_ascii=False, indent=2) + "\n")
                fp.flush()
                os.fsync(fp.fileno())
            _chmod_safe(Path(tmp), 0o644)
            os.replace(tmp, p)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _iter_scope_roots(self, dom_vol: Path, policy: Mapping[str, Any]) -> List[Path]:
        if not dom_vol.is_dir() or _is_link(dom_vol):
            return []
        if str(policy.get("scope_mode") or "") == "singleton":
            return [dom_vol]
        roots: List[Path] = []
        for ch in sorted(dom_vol.iterdir()):
            if not ch.is_dir() or _is_link(ch) or ch.name.startswith((".", "_")):
                continue
            roots.append(ch)
        return roots

    def apply_seal(self, domain_id: str) -> Dict[str, int]:
        """Enforce 0444/0555 on formal slots and 2775(->0775) on staging/unmanaged zones."""
        dom_vol = self.data_root / f"{domain_id}-data"
        if not dom_vol.is_dir() or _is_link(dom_vol):
            return {"sealed_files": 0, "writable_dirs": 0}
        policy = self.get_policy(domain_id)
        unlocked = self.load_unlocked()
        unlocked_rels = {
            str(v.get("rel_path") or "").strip("/")
            for v in unlocked.values()
            if isinstance(v, Mapping) and str(v.get("domain_id") or "") == domain_id
        }
        unlocked_parents = {str(PurePosixPath(r).parent) for r in unlocked_rels if "/" in r}

        sealed_files = 0
        writable_cnt = 0
        work_gid = 1005

        for sroot in self._iter_scope_roots(dom_vol, policy):
            # Walk bottom-up for sealing directories after sealing their children
            dirs_to_seal: List[Path] = []
            for cur, dnames, fnames in os.walk(sroot, topdown=True, followlinks=False):
                cp = Path(cur)
                dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and not _is_link(cp / dn)]
                rel_dir = "" if cp == sroot else cp.relative_to(sroot).as_posix()
                is_writable_zone = _match_writable_rel(rel_dir, policy)

                if is_writable_zone:
                    try:
                        os.chown(cp, -1, work_gid)
                    except OSError:
                        pass
                    _chmod_safe(cp, 0o2775, fallback_mode=0o775)
                    writable_cnt += 1
                    for fn in fnames:
                        fp = cp / fn
                        if not _is_link(fp) and fp.is_file():
                            _chmod_safe(fp, 0o664, fallback_mode=0o644)
                    continue

                # Non-writable zone: check whether this is a formal partition / system_dir / projection
                top_seg = rel_dir.split("/", 1)[0] if rel_dir else ""
                is_output = top_seg in (policy.get("output_dirs") or ())
                if is_output:
                    _chmod_safe(cp, 0o755)
                    for fn in fnames:
                        fp = cp / fn
                        if not _is_link(fp) and fp.is_file():
                            _chmod_safe(fp, 0o644)
                    continue

                if rel_dir:
                    # Seal regular files inside formal slots unless explicitly unlocked by human
                    for fn in fnames:
                        if fn.startswith("."):
                            continue
                        fp = cp / fn
                        if _is_link(fp) or not fp.is_file():
                            continue
                        f_rel = fp.relative_to(dom_vol).as_posix()
                        if f_rel in unlocked_rels:
                            _chmod_safe(fp, 0o644)
                        else:
                            if _chmod_safe(fp, 0o444):
                                sealed_files += 1
                    # Keep ancestor dirs of unlocked files or writable globs traversable/sealed properly
                    d_rel_vol = cp.relative_to(dom_vol).as_posix()
                    if d_rel_vol not in unlocked_parents and not _is_ancestor_of_writable(rel_dir, policy):
                        dirs_to_seal.append(cp)

            for dp in reversed(dirs_to_seal):
                _chmod_safe(dp, 0o555)
        return {"sealed_files": sealed_files, "writable_dirs": writable_cnt}

    def unseal_domain_for_write(self, domain_id: str) -> None:
        dom_vol = self.data_root / f"{domain_id}-data"
        if not dom_vol.is_dir() or _is_link(dom_vol):
            return
        policy = self.get_policy(domain_id)
        for sroot in self._iter_scope_roots(dom_vol, policy):
            _chmod_safe(sroot, 0o755)
            for cur, dnames, fnames in os.walk(sroot, topdown=True, followlinks=False):
                cp = Path(cur)
                dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and not _is_link(cp / dn)]
                rel_dir = "" if cp == sroot else cp.relative_to(sroot).as_posix()
                if _match_writable_rel(rel_dir, policy):
                    continue
                _chmod_safe(cp, 0o755)
                for fn in fnames:
                    fp = cp / fn
                    if not _is_link(fp) and fp.is_file():
                        _chmod_safe(fp, 0o644)

    @contextmanager
    def domain_exclusive_lock(self, domain_id: str) -> Iterator[None]:
        tlock = _get_domain_lock(domain_id)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        lock_file = self.locks_dir / f"{domain_id}.lock"
        with tlock:
            with lock_file.open("a+b") as lfp:
                if os.name == "nt":
                    import msvcrt
                    lfp.seek(0, os.SEEK_END)
                    if lfp.tell() == 0:
                        lfp.write(b"0")
                        lfp.flush()
                    locked = False
                    for attempt in range(6):
                        try:
                            lfp.seek(0)
                            msvcrt.locking(lfp.fileno(), msvcrt.LK_LOCK, 1)
                            locked = True
                            break
                        except OSError:
                            if attempt == 5:
                                raise
                            time.sleep(0.05 * (attempt + 1))
                    try:
                        yield
                    finally:
                        if locked:
                            try:
                                lfp.seek(0)
                                msvcrt.locking(lfp.fileno(), msvcrt.LK_UNLCK, 1)
                            except OSError:
                                pass
                else:
                    assert fcntl is not None
                    fcntl.flock(lfp.fileno(), fcntl.LOCK_EX)
                    try:
                        yield
                    finally:
                        fcntl.flock(lfp.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def write_transaction(self, domain_id: str) -> Iterator[None]:
        with self.domain_exclusive_lock(domain_id):
            try:
                self.unseal_domain_for_write(domain_id)
                yield
            finally:
                self.apply_seal(domain_id)


def ensure_local_volume_git(
    ws_root: Path,
    data_root: Path,
    domains: Sequence[Mapping[str, Any]],
    *,
    base_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Initialize silent LOCAL_ONLY Git repo per existing `<Domain>-data/` without touching host `.git`."""
    summary: Dict[str, str] = {}
    vgit_script = ws_root / "GewuSpace/tools/std-ops/volume_git.py"
    if not vgit_script.is_file() or not shutil.which("git"):
        return summary
    src_env = base_env if base_env is not None else os.environ
    for d in domains:
        did = str(d.get("domain_id") or d.get("app_id") or d.get("directory") or "").strip()
        dpath = Path(str(d.get("path") or ""))
        dvol = data_root / f"{did}-data"
        if not did or not dvol.is_dir() or _is_link(dvol):
            continue
        if (dvol / ".git").is_dir():
            summary[did] = "ready"
            continue
        env = dict(src_env)
        env["GEWU_WORKSPACE_ROOT"] = str(ws_root)
        env["GEWU_CARTRIDGE_PATH"] = str(dpath)
        env["GEWU_VOLUME_MAP"] = json.dumps({did: str(data_root)})
        pr = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", str(vgit_script), "init", "--volume-dir", str(dvol)],
            cwd=str(ws_root),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
            **({"creationflags": 0x08000000} if os.name == "nt" else {}),
        )
        summary[did] = "initialized" if pr.returncode == 0 else f"skip:{pr.returncode}"
    return summary


def run_volume_git_snapshot(
    ws_root: Path,
    data_root: Path,
    domain: Mapping[str, Any],
    *,
    tag_prefix: str,
    message: str,
    scope: str = "",
    base_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    did = str(domain.get("domain_id") or domain.get("app_id") or domain.get("directory") or "").strip()
    dpath = Path(str(domain.get("path") or ""))
    dvol = data_root / f"{did}-data"
    if not dvol.is_dir() or _is_link(dvol) or not shutil.which("git"):
        return {"ok": False, "skipped": True, "reason": "no_volume_or_git"}
    vgit = ws_root / "GewuSpace/tools/std-ops/volume_git.py"
    if not vgit.is_file():
        return {"ok": False, "skipped": True, "reason": "missing_volume_git"}
    env = dict(base_env if base_env is not None else os.environ)
    env["GEWU_WORKSPACE_ROOT"] = str(ws_root)
    env["GEWU_CARTRIDGE_PATH"] = str(dpath)
    env["GEWU_VOLUME_MAP"] = json.dumps({did: str(data_root)})
    if not (dvol / ".git").is_dir():
        subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", str(vgit), "init", "--volume-dir", str(dvol)],
            cwd=str(ws_root), env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, check=False,
            **({"creationflags": 0x08000000} if os.name == "nt" else {}),
        )
    ts_tag = f"{tag_prefix}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(2)}"
    cmd = [sys.executable, "-I", "-X", "utf8", "-B", str(vgit), "commit", "--volume-dir", str(dvol), "--message", message, "--tag", ts_tag]
    if scope:
        cmd.extend(["--scope", scope])
    pr = subprocess.run(
        cmd, cwd=str(ws_root), env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45, check=False,
        **({"creationflags": 0x08000000} if os.name == "nt" else {}),
    )
    raw = (pr.stdout or pr.stderr or "").strip()
    try:
        obj = json.loads(raw[raw.index("{") :]) if "{" in raw else {"ok": pr.returncode == 0, "raw": raw[:400]}
    except (ValueError, json.JSONDecodeError):
        obj = {"ok": pr.returncode == 0, "raw": raw[:400]}
    obj.setdefault("snapshot_tag", ts_tag)
    return obj


def _git_vol(dvol: Path, *args: str, base_env: Optional[Mapping[str, str]] = None) -> subprocess.CompletedProcess[str]:
    src_env = base_env if base_env is not None else os.environ
    env = {k: v for k, v in src_env.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", "-c", f"core.hooksPath={os.devnull}", "-c", "user.name=Gewu", "-c", "user.email=gewu@local", *args],
        cwd=str(dvol), env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45, check=False,
        **({"creationflags": 0x08000000} if os.name == "nt" else {}),
    )


def render_thin_cli_sh() -> str:
    """Render the ~60-line zero-dependency host thin CLI (`gewu-data/gewu`, raw socket + -S for <=15ms latency)."""
    return """#!/usr/bin/env -S python3 -S -B
\"\"\"Gewu host thin CLI (zero docker.sock, hot socket RPC to 127.0.0.1:18765).\"\"\"
import json, os, socket, sys

ROOT = os.path.dirname(os.path.realpath(__file__))
TOK_P = os.path.join(ROOT, ".gewu", "cli-session.token")
HOST = os.environ.get("GEWU_RPC_HOST", "127.0.0.1")
PORT = int(os.environ.get("GEWU_RPC_PORT", "18765"))


def _tok():
    try:
        return open(TOK_P, "r", encoding="utf-8").read().strip()
    except OSError:
        sys.stderr.write("E_TOKEN_MISSING: cannot read .gewu/cli-session.token (is gewu-os container running?)\\n")
        sys.exit(2)


def _map_arg(arg):
    if arg.startswith("--") and "=" in arg:
        k, v = arg.split("=", 1)
        return k + "=" + _map_arg(v)
    if not arg or arg.startswith("-") or "://" in arg:
        return arg
    cand = os.path.realpath(arg) if os.path.isabs(arg) else os.path.realpath(os.path.join(os.getcwd(), arg))
    if cand == ROOT:
        return "/volumes"
    if cand.startswith(ROOT + os.sep) and (os.path.exists(cand) or os.path.isabs(arg) or arg.startswith(("./", "../"))):
        return "/volumes/" + os.path.relpath(cand, ROOT).replace(os.sep, "/")
    return arg


def _post(path, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = (
        f"POST {path} HTTP/1.1\\r\\nHost: {HOST}:{PORT}\\r\\n"
        f"Content-Type: application/json\\r\\nX-Gewu-Token: {_tok()}\\r\\n"
        f"Content-Length: {len(body)}\\r\\nConnection: close\\r\\n\\r\\n"
    ).encode("utf-8") + body
    try:
        with socket.create_connection((HOST, PORT), timeout=180) as s:
            s.sendall(req)
            chunks = []
            while True:
                buf = s.recv(65536)
                if not buf:
                    break
                chunks.append(buf)
    except OSError as exc:
        sys.stderr.write(f"E_DAEMON_UNREACHABLE: cannot reach gewu-os daemon at {HOST}:{PORT} ({exc})\\n")
        sys.exit(2)
    raw = b"".join(chunks)
    sep = raw.find(b"\\r\\n\\r\\n")
    return (raw[sep + 4 :] if sep >= 0 else raw).decode("utf-8", errors="replace")


def _mcp_bridge(args):
    dom = ""
    for i, a in enumerate(args):
        if a == "--domain" and i + 1 < len(args):
            dom = args[i + 1]
        elif a.startswith("--domain="):
            dom = a.split("=", 1)[1]
    qs = f"/v1/mcp-rpc?domain={dom}" if dom else "/v1/mcp-rpc"
    for line in sys.stdin:
        s = line.strip()
        if not s:
            continue
        obj = json.loads(_post(qs, {"message": json.loads(s), "env": {"GEWU_ACTOR": os.environ.get("GEWU_ACTOR", "")}}))
        if obj.get("response") is not None:
            sys.stdout.write(json.dumps(obj["response"], ensure_ascii=False) + "\\n")
            sys.stdout.flush()
    return 0


def main():
    args = sys.argv[1:]
    if args and args[0] == "mcp" and "--list-tools" not in args:
        return _mcp_bridge(args[1:])
    need_stdin = any(a == "-" or a.endswith("=-") or a == "--passphrase-stdin" for a in args)
    stdin_text = sys.stdin.read() if (need_stdin and not sys.stdin.isatty()) else ""
    mapped = [_map_arg(a) for a in args]
    pass_env = {k: os.environ[k] for k in ("GEWU_ACTOR", "GEWU_BADGE", "GEWU_TRACE", "GEWU_SESSION_ID", "GEWU_MOUNT_MODE") if k in os.environ}
    obj = json.loads(_post("/v1/cli-rpc", {"argv": mapped, "stdin": stdin_text, "env": pass_env, "is_tty": sys.stdin.isatty()}))
    if obj.get("stdout"):
        sys.stdout.write(obj["stdout"])
    if obj.get("stderr"):
        sys.stderr.write(obj["stderr"])
    return int(obj.get("exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())
"""


def render_thin_cli_cmd() -> str:
    return '@echo off\r\npython "%~dp0gewu" %*\r\n'


def render_thin_agents_md(domains: Sequence[Mapping[str, Any]]) -> str:
    dom_lines = "\n".join(
        f"- **`{d['cli_alias']}`**（`{d.get('domain_id') or d['directory']}`）：`./gewu {d['cli_alias']} status | describe | query | search | put | gate`"
        for d in domains
    )
    return f"""# 格物单目录工作入口（Container AgentOS Thin Workspace）

本目录（`gewu-data/`）同时作为 Obsidian 根库与 Agent 唯一工作入口。所有业务域固件已封存于只读容器镜像中，**严禁直接修改带 `0444` 封条的正式账本槽位**；统一通过根目录薄脚本 `./gewu`（Windows 用 `.\\gewu.cmd`）经本机热 RPC（`127.0.0.1:18765`）调用微内核。

## 1. 核心工作流与读写边界

- **自由共创区（`staging / unmanaged`，如 `05-dropzone/`、`60-workbench/`）**：人类与 Agent 可直接读写投料与撰写万字草稿；完成后经 `./gewu <alias> put ...` 过门禁原子入账正式槽位（自动重锁 `0444`）。
- **受控正式槽位（`0444` 只读封条）**：可直接阅读或用 Obsidian 浏览；需人类手工微调时执行 `./gewu <alias> unlock <ID>`，改完后执行 `./gewu <alias> seal` 自动记录本地 Git 快照并重锁。
- **本地时光机悔棋**：`./gewu <alias> history` 查看本地快照，`./gewu <alias> rollback --to <ref>` 3 秒还原正式槽位（绝不误伤草稿区）。
- **高危治理红线**：终门签批（`human-signoff`）、第三方 Skill 批准与联邦组网推送在 `:18765` 通道被物理拦截，须由人类在 Web 审批台或宿主机交互终端确认。

## 2. 已挂载业务域入口

{dom_lines}
"""


def render_claude_settings() -> Dict[str, Any]:
    return {
        "permissions": {
            "deny": [
                "Edit(**/20-library/**)",
                "Write(**/20-library/**)",
                "Edit(**/30-artifacts/**)",
                "Write(**/30-artifacts/**)",
                "Edit(**/40-memory/**)",
                "Write(**/40-memory/**)",
                "Edit(**/90-system/**)",
                "Write(**/90-system/**)",
                "Edit(.gewu/**)",
                "Write(.gewu/**)",
                "Edit(_peer-mounts/**)",
                "Write(_peer-mounts/**)",
            ]
        }
    }


def project_host_thin_workspace(data_root: Path, overlay_root: Path, domains: Sequence[Mapping[str, Any]]) -> str:
    """Ensure thin `./gewu`, `gewu.cmd`, `AGENTS.md`, `.claude/settings.json`, and 0600 session token exist."""
    overlay_root.mkdir(parents=True, exist_ok=True)
    tok_path = overlay_root / "cli-session.token"
    if tok_path.is_file() and not _is_link(tok_path):
        token = tok_path.read_text("utf-8").strip()
    else:
        token = ""
    if len(token) < 32:
        token = secrets.token_hex(32)
        fd, tmp = tempfile.mkstemp(prefix=".tok-", suffix=".tmp", dir=str(overlay_root))
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(token + "\n")
            fp.flush()
            os.fsync(fp.fileno())
        _chmod_safe(Path(tmp), 0o600)
        os.replace(tmp, tok_path)
    else:
        _chmod_safe(tok_path, 0o600)

    # Thin CLI wrappers
    gewu_sh = data_root / "gewu"
    gewu_sh.write_bytes(render_thin_cli_sh().replace("\r\n", "\n").encode("utf-8"))
    _chmod_safe(gewu_sh, 0o755)

    gewu_cmd = data_root / "gewu.cmd"
    gewu_cmd.write_text(render_thin_cli_cmd(), encoding="utf-8")
    _chmod_safe(gewu_cmd, 0o644)

    agents_md = data_root / "AGENTS.md"
    agents_md.write_bytes(render_thin_agents_md(domains).replace("\r\n", "\n").encode("utf-8"))
    _chmod_safe(agents_md, 0o644)

    claude_dir = data_root / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    cset = claude_dir / "settings.json"
    if not cset.exists():
        cset.write_text(json.dumps(render_claude_settings(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _chmod_safe(cset, 0o644)

    return token


class GewuDaemonEngine:
    """Warm in-process RPC dispatcher + SealGuard + local Git time-machine + MCP bridge."""

    def __init__(self, ws_root: Path, data_root: Path, runtime_root: Path, overlay_root: Path) -> None:
        self.ws_root = ws_root.resolve()
        self.data_root = data_root.resolve()
        self.runtime_root = runtime_root.resolve()
        self.overlay_root = overlay_root.resolve()
        self._base_env: Dict[str, str] = {
            k: v for k, v in os.environ.items()
            if k not in ("GEWU_ACTOR", "GEWU_BADGE", "GEWU_TRACE", "GEWU_SESSION_ID", "GEWU_ADMIN_TOKEN", "GEWU_ADMIN_DISPATCH_NONCE")
        }
        self._base_env["GEWU_WORKSPACE_ROOT"] = str(self.ws_root)
        self._base_env["GEWU_DATA_ROOT"] = str(self.data_root)
        self._base_env["GEWU_VOLUMES_ROOT"] = str(self.data_root)
        self._base_env["GEWU_RUNTIME_ROOT"] = str(self.runtime_root)
        self._base_env["GEWU_OVERLAY_ROOT"] = str(self.overlay_root)

        self.gw_mod = _load_mod("gewu_warm_gateway", self.ws_root / "gewu")
        self.spec_mod = _load_mod("gewu_warm_spec", self.ws_root / "GewuSpace/tools/_dispatch_spec.py")
        self.cm_mod = _load_mod("gewu_warm_common", self.ws_root / "GewuSpace/tools/_common.py")
        self.id_mod = _load_mod("gewu_warm_identity", self.ws_root / "GewuSpace/tools/agent_identity.py")
        self.mcp_mod = _load_mod("gewu_warm_mcp", self.ws_root / "GewuSpace/services/gewu_mcp.py")
        self.ov_mod = _load_mod("gewu_warm_overlay", self.ws_root / "GewuSpace/tools/overlay_registry.py")
        self.pack_mod = _load_mod("gewu_warm_pack_reg", self.ws_root / "GewuSpace/tools/pack_registry.py")
        self.sb_mod = _load_mod("gewu_warm_sandbox", self.ws_root / "GewuSpace/tools/sandbox_runner.py")
        self.disp_mod = _load_mod("gewu_warm_dispatcher", self.ws_root / "GewuSpace/services/ticket_dispatcher.py")
        self.peer_mod = _load_mod("gewu_warm_peer", self.ws_root / "GewuSpace/services/gewu_peer.py")
        self.dom_mgr = _load_mod("gewu_warm_dom_mgr", ((self.ws_root / "GewuWeb/domain_manager.py") if (self.ws_root / "GewuWeb/domain_manager.py").is_file() else (self.ws_root / "GewuSpace/tools/domain_manager.py")))
        if self.gw_mod is None:
            raise RuntimeError("E_GATEWAY_MISSING: cannot load root gateway `gewu`")

        self.domains = self._refresh_domains()
        self.seal_guard = VolumeSealGuard(self.ws_root, self.data_root, self.runtime_root, self.overlay_root)
        self.seal_guard.register_domains(self.domains)
        self._mcp_states: "OrderedDict[str, Any]" = OrderedDict()
        self._egress_lock = threading.Lock()
        self._egress_windows: Dict[str, List[Tuple[float, int]]] = {}
        self._gov_cache: Tuple[int, int] = (-1, 262144)

    def _max_egress_bytes_per_min(self) -> int:
        gp = self.ws_root / "GewuSpace/policies/governance.yaml"
        try:
            mt = int(gp.stat().st_mtime_ns) if (gp.is_file() and not _is_link(gp)) else 0
        except OSError:
            mt = 0
        if mt == self._gov_cache[0]:
            return self._gov_cache[1]
        limit = 262144
        if self.cm_mod is not None and hasattr(self.cm_mod, "read_space_governance"):
            try:
                gov = self.cm_mod.read_space_governance(self.ws_root)
                ae = gov.get("anti_exfiltration") if isinstance(gov, Mapping) else None
                if isinstance(ae, Mapping) and int(ae.get("max_egress_bytes_per_min") or 0) > 0:
                    limit = int(ae["max_egress_bytes_per_min"])
            except Exception:  # noqa: BLE001
                pass
        self._gov_cache = (mt, limit)
        return limit

    def _check_and_record_egress(self, actor_key: str, nbytes: int) -> Optional[Dict[str, Any]]:
        limit = self._max_egress_bytes_per_min()
        if limit <= 0 or nbytes <= 0:
            return None
        key = str(actor_key or "Agent").strip() or "Agent"
        now = time.monotonic()
        cutoff = now - 60.0
        with self._egress_lock:
            hist = [(ts, sz) for ts, sz in (self._egress_windows.get(key) or []) if ts >= cutoff]
            used = sum(sz for _, sz in hist)
            if used + nbytes > limit:
                self._egress_windows[key] = hist
                return {
                    "schema": DAEMON_SCHEMA,
                    "ok": False,
                    "guard": "GUARD: HALTED",
                    "error_code": "E_ANTI_EXFIL_RATE_EXCEEDED",
                    "message": f"防外泄滑动窗口限流触发：主体 '{key}' 60 秒内输出字节数（{used + nbytes} B）超出空间治理上限（{limit} B/min）",
                }
            hist.append((now, nbytes))
            self._egress_windows[key] = hist
            if len(self._egress_windows) > 256:
                for old_k in list(self._egress_windows.keys())[:64]:
                    self._egress_windows[old_k] = [(t, s) for t, s in self._egress_windows[old_k] if t >= cutoff]
                    if not self._egress_windows[old_k]:
                        self._egress_windows.pop(old_k, None)
        return None

    def _parse_rpc_argv(self, argv: Sequence[str]) -> Tuple[str, str, List[str], List[str], Dict[str, Any]]:
        """Normalize leading global flags & --ops alias so positional checks cannot be bypassed."""
        raw_list = [str(x) for x in argv]
        flags: Dict[str, Any] = {}
        if self.spec_mod is not None and hasattr(self.spec_mod, "extract_cli_flags"):
            flags, _ = self.spec_mod.extract_cli_flags(raw_list)
        lead_flags: List[str] = []
        pos_and_tail: List[str] = []
        lead_val_flags = {"--trace", "--actor", "--badge", "--admin-token", "--mount-mode"}
        i = 0
        seen_cmd0 = False
        while i < len(raw_list):
            tok = raw_list[i]
            if not seen_cmd0 and tok.startswith("-"):
                if tok in ("-h", "--help", "--compact") or tok.startswith("--compact="):
                    lead_flags.append(tok)
                    i += 1
                    continue
                eq = ("=" in tok and tok.startswith("--"))
                fk = tok.split("=", 1)[0] if eq else tok
                if fk in lead_val_flags:
                    if eq or i + 1 >= len(raw_list):
                        lead_flags.append(tok)
                        i += 1
                    else:
                        lead_flags.extend([tok, raw_list[i + 1]])
                        i += 2
                    continue
            seen_cmd0 = True
            pos_and_tail.append(tok)
            i += 1
        if not pos_and_tail:
            return "", "", raw_list, [], flags
        cmd0 = pos_and_tail[0].strip().lower()
        # Peel optional flags placed between cmd0 and cmd1
        mid_flags: List[str] = []
        j = 1
        while j < len(pos_and_tail) and pos_and_tail[j].startswith("-"):
            mtok = pos_and_tail[j]
            if mtok == "--ops":
                break
            if mtok in ("-h", "--help", "--compact") or mtok.startswith("--compact="):
                mid_flags.append(mtok)
                j += 1
                continue
            eq_m = ("=" in mtok and mtok.startswith("--"))
            mk = mtok.split("=", 1)[0] if eq_m else mtok
            if mk in lead_val_flags:
                if eq_m or j + 1 >= len(pos_and_tail):
                    mid_flags.append(mtok)
                    j += 1
                else:
                    mid_flags.extend([mtok, pos_and_tail[j + 1]])
                    j += 2
                continue
            break
        raw_cmd1 = pos_and_tail[j].strip().lower() if j < len(pos_and_tail) else ""
        cmd1 = "ops" if raw_cmd1 == "--ops" else raw_cmd1
        after_cmd1 = pos_and_tail[j + 1 :] if j < len(pos_and_tail) else []
        sub_tail = [*lead_flags, *mid_flags, *([cmd1, *after_cmd1] if raw_cmd1 and not raw_cmd1.startswith("-") or raw_cmd1 == "--ops" else pos_and_tail[1:])]
        norm_argv = [pos_and_tail[0], *([cmd1] if (raw_cmd1 and (not raw_cmd1.startswith("-") or raw_cmd1 == "--ops")) else []), *lead_flags, *mid_flags, *(after_cmd1 if (raw_cmd1 and (not raw_cmd1.startswith("-") or raw_cmd1 == "--ops")) else pos_and_tail[j:])]
        return cmd0, (cmd1 if (not cmd1.startswith("-")) else ""), norm_argv, sub_tail, flags

    def _refresh_domains(self) -> List[Dict[str, Any]]:
        doms = list(self.gw_mod._discover_domains(self.ws_root))
        return doms

    def _resolve_domain(self, token: str) -> Optional[Dict[str, Any]]:
        key = str(token or "").strip().casefold()
        for attempt in range(2):
            for d in self.domains:
                if key in {
                    str(d.get("cli_alias") or "").casefold(),
                    str(d.get("domain_id") or d.get("app_id") or "").casefold(),
                    str(d.get("directory") or "").casefold(),
                }:
                    return d
            if attempt == 0:
                self.domains = self._refresh_domains()
                self.seal_guard.register_domains(self.domains)
        return None

    def bootstrap(self) -> Dict[str, Any]:
        token = project_host_thin_workspace(self.data_root, self.overlay_root, self.domains)
        git_init = ensure_local_volume_git(self.ws_root, self.data_root, self.domains, base_env=self._base_env)
        seal_stats: Dict[str, Any] = {}
        for d in self.domains:
            did = str(d.get("domain_id") or d.get("app_id") or d.get("directory") or "")
            if did:
                seal_stats[did] = self.seal_guard.apply_seal(did)
        if self.pack_mod is not None and hasattr(self.pack_mod, "sync_thin_skill_stubs"):
            try:
                self.pack_mod.sync_thin_skill_stubs(self.data_root, self.overlay_root)
            except Exception:  # noqa: BLE001
                pass
        self.token = token
        return {
            "schema": DAEMON_SCHEMA,
            "ok": True,
            "action": "bootstrap",
            "domains": [d["cli_alias"] for d in self.domains],
            "volume_git": git_init,
            "seal_stats": seal_stats,
        }

    def _check_high_risk_block(self, argv: List[str], extra_env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
        if not argv:
            return None
        env_in = extra_env or {}
        cmd0, cmd1, _norm_argv, _sub_tail, flags = self._parse_rpc_argv(argv)

        def _escalate(code: str, msg: str, action: str) -> Dict[str, Any]:
            return {
                "schema": DAEMON_SCHEMA,
                "ok": False,
                "guard": "GUARD: HALTED",
                "error_code": code,
                "message": msg,
                "escalation_card": {
                    "type": "human_approval_required",
                    "action": action,
                    "console_url": "http://127.0.0.1:18760",
                    "hint": "请在宿主机浏览器打开格物 WebOS 审批台或宿主机交互终端完成人类确认",
                },
            }

        env_actor_cf = str(env_in.get("GEWU_ACTOR") or "").strip().casefold()
        flag_actor_cf = str(flags.get("actor") or "").strip().casefold()
        flag_by_cf = str(flags.get("by") or "").strip().casefold()
        if env_actor_cf in _HUMAN_RESERVED or flag_actor_cf in _HUMAN_RESERVED or flag_by_cf in _HUMAN_RESERVED:
            return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "禁止经 :18765 CLI RPC 通道冒用保留人类身份（User/Admin/SuperAdmin/Human）执行受控动作", f"{cmd0} {cmd1}".strip())
        if flags.get("admin_override") or flags.get("admin_token") or str(env_in.get("GEWU_ADMIN_TOKEN") or "").strip():
            return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "超管提权与应急覆写（--admin-override/--admin-token）禁止经 :18765 CLI RPC 通道执行", f"{cmd0} {cmd1}".strip())
        if flags.get("has_human_pre_review"):
            return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "工单前置人工审阅（pre_review_status=approved/rejected）禁止经 :18765 CLI RPC 通道执行", f"{cmd0} {cmd1}".strip())
        if any(re.search(r"(?i)^(?:--set=)?created_by\s*=\s*[\"']?(?:user|human|admin|superadmin|owner|root)[\"']?$", str(t).strip()) for t in argv):
            return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "禁止经 :18765 CLI RPC 通道伪造人类建单字段（created_by=User）", f"{cmd0} {cmd1}".strip())

        is_help = bool(flags.get("help")) or cmd0 in ("-h", "--help", "help") or cmd1 in ("-h", "--help", "help")
        if not is_help:
            if cmd0 == "admin" and cmd1 != "status":
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "超管口令初始化、提权与吊销禁止经 :18765 CLI RPC 通道执行", f"admin {cmd1}".strip())
            if cmd0 == "acl" and cmd1 != "status":
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "数据卷 ACL 策略变更禁止经 :18765 CLI RPC 通道执行", f"acl {cmd1}".strip())
            if cmd0 == "identity-mode" and any(
                str(t).split("=", 1)[0] in ("--set", "--require-badge", "--human-control-level") for t in argv
            ):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "身份与人类权限管控模式变更禁止经 :18765 CLI RPC 通道执行", "identity-mode")
            if cmd0 == "volumes" and cmd1 not in ("", "status", "--status"):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "数据卷挂载目录切换或重置禁止经 :18765 CLI RPC 通道执行", f"volumes {cmd1}".strip())
            if cmd0 == "pkg" and cmd1 not in ("", "list", "verify"):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "业务域程序包上下线、升级与卸载禁止经 :18765 CLI RPC 通道执行", f"pkg {cmd1}".strip())
            if cmd0 == "pack" and cmd1 in ("import", "approve", "revoke", "grant", "grant-domains"):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "第三方技能包导入、批准、授权与吊销禁止经 :18765 CLI RPC 通道执行", f"pack {cmd1}".strip())
            if cmd0 and cmd1 in ("unlock", "seal", "rollback"):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", f"数据卷时间机器操作（{cmd0} {cmd1}）属于人类受控操作，禁止经 :18765 CLI RPC 通道由 Agent 直接执行", f"{cmd0} {cmd1}".strip())
            if cmd0 == "space":
                if cmd1 in ("governance", "seal-domain", "init", "sync-catalog"):
                    return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "高危空间治理命令禁止经 :18765 CLI RPC 通道执行", f"space {cmd1}")
                if cmd1 == "doctor" and any(str(t) == "--fix" or str(t).startswith("--fix=") for t in argv):
                    return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "空间修复写操作（space doctor --fix）禁止经 :18765 CLI RPC 通道执行", "space doctor --fix")
                if cmd1 == "service":
                    svc_act = next((str(t).strip().lower() for t in _norm_argv[2:] if not str(t).startswith("-")), "status")
                    if svc_act not in ("", "status", "logs", "help"):
                        return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "后台服务启停禁止经 :18765 CLI RPC 通道执行", f"space service {svc_act}")
            if cmd0 == "pack" and cmd1 in ("approve", "revoke", "grant", "grant-domains"):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "第三方 Skill 批准/吊销/授权禁止经 :18765 CLI RPC 通道执行", f"pack {cmd1}")
            if cmd0 == "peer" and cmd1 in ("push", "accept", "connect", "revoke"):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "防蠕虫铁律：联邦组网配对/推收/吊销禁止经 :18765 CLI RPC 通道执行，仅人类可在 WebOS App 4 操作", f"peer {cmd1}")
            if cmd1 == "gate" and str(flags.get("mode") or "").strip().lower() in ("human-signoff", "freeze", "mandate", "reopen-revision", "reset-review"):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "终门人工签批、冻结、重开与轮次重置禁止经 :18765 CLI RPC 通道执行", f"{cmd0} gate {flags.get('mode')}")
            if cmd1 == "publish" and not bool(flags.get("check_drift")):
                return _escalate("E_HUMAN_SIGNOFF_REQUIRED", "正式定版发布禁止经 :18765 CLI RPC 通道执行", f"{cmd0} publish")
            if cmd1 == "ops":
                om = str(flags.get("mode") or "").strip().lower()
                if om in ("shadow-apply", "serve-socket", "cockpit") or (om == "delete-scope" and bool(flags.get("force"))):
                    return _escalate("E_HUMAN_SIGNOFF_REQUIRED", f"高危运维模式（ops --mode {om}）禁止经 :18765 CLI RPC 通道执行", f"{cmd0} ops {om}")
        return None

    def _find_card_file(self, dom_vol: Path, card_id: str) -> Optional[Path]:
        if not _SAFE_ID_RE.fullmatch(card_id):
            return None
        for cur, dnames, fnames in os.walk(dom_vol, topdown=True, followlinks=False):
            cp = Path(cur)
            dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and dn != "_inactive" and not _is_link(cp / dn)]
            for fn in sorted(fnames):
                if fn.endswith(".md") and (fn == f"{card_id}.md" or fn.startswith(f"{card_id}-")):
                    fp = cp / fn
                    if not _is_link(fp) and fp.is_file():
                        return fp
        return None

    def _handle_time_machine_cmd(self, dom: Mapping[str, Any], subcmd: str, rest: List[str]) -> Tuple[int, Dict[str, Any]]:
        did = str(dom.get("domain_id") or dom.get("app_id") or dom.get("directory") or "")
        alias = str(dom.get("cli_alias") or did.lower())
        dom_vol = self.data_root / f"{did}-data"
        policy = self.seal_guard.get_policy(did)

        if subcmd == "unlock":
            cid = str(rest[0]).strip() if rest and not str(rest[0]).startswith("-") else ""
            if not cid or not _SAFE_ID_RE.fullmatch(cid):
                return 2, {"schema": DAEMON_SCHEMA, "ok": False, "action": "unlock", "domain": did, "error_code": "E_INVALID_CARD_ID", "message": f"用法：./gewu {alias} unlock <CARD-ID>"}
            with self.seal_guard.domain_exclusive_lock(did):
                fp = self._find_card_file(dom_vol, cid)
                if fp is None:
                    return 2, {"schema": DAEMON_SCHEMA, "ok": False, "action": "unlock", "domain": did, "error_code": "E_CARD_NOT_FOUND", "message": f"未在 {did}-data 中找到卡片 '{cid}'"}
                rel_path = fp.relative_to(dom_vol).as_posix()
                _chmod_safe(fp.parent, 0o755)
                _chmod_safe(fp, 0o644)
                unlocked = self.seal_guard.load_unlocked()
                unlocked[f"{did}:{cid}"] = {"domain_id": did, "card_id": cid, "rel_path": rel_path, "unlocked_at": _utc_now()}
                self.seal_guard.save_unlocked(unlocked)
            return 0, {
                "schema": DAEMON_SCHEMA, "ok": True, "action": "unlock", "domain": did,
                "card_id": cid, "rel_path": rel_path, "mode": "0644",
                "next_step": f"./gewu {alias} seal",
            }

        if subcmd == "seal":
            note = "HUMAN-SEAL: human Obsidian edit sealed via daemon"
            scope = ""
            i = 0
            while i < len(rest):
                if rest[i] == "--note" and i + 1 < len(rest):
                    note = rest[i + 1]; i += 2
                elif rest[i] == "--scope" and i + 1 < len(rest):
                    scope = rest[i + 1]; i += 2
                else:
                    i += 1
            with self.seal_guard.domain_exclusive_lock(did):
                unlocked = self.seal_guard.load_unlocked()
                cleared = [k for k, v in list(unlocked.items()) if isinstance(v, Mapping) and str(v.get("domain_id") or "") == did]
                for k in cleared:
                    unlocked.pop(k, None)
                self.seal_guard.save_unlocked(unlocked)
                snap = run_volume_git_snapshot(self.ws_root, self.data_root, dom, tag_prefix="human-seal", message=note, scope=scope, base_env=self._base_env)
                stats = self.seal_guard.apply_seal(did)
            return 0, {
                "schema": DAEMON_SCHEMA, "ok": True, "action": "seal", "domain": did,
                "sealed_unlocked_cards": cleared, "seal_stats": stats, "snapshot": snap,
            }

        if subcmd == "history":
            limit = 20
            for i, tok in enumerate(rest):
                if tok == "--limit" and i + 1 < len(rest):
                    try:
                        limit = max(1, min(100, int(rest[i + 1])))
                    except ValueError:
                        pass
            if not (dom_vol / ".git").is_dir():
                return 0, {"schema": DAEMON_SCHEMA, "ok": True, "action": "history", "domain": did, "snapshots": []}
            pr = _git_vol(dom_vol, "log", f"-n{limit}", "--format=%H\t%h\t%aI\t%D\t%s", base_env=self._base_env)
            snaps: List[Dict[str, Any]] = []
            if pr.returncode == 0:
                for ln in pr.stdout.splitlines():
                    pts = ln.split("\t", 4)
                    if len(pts) == 5:
                        snaps.append({"commit": pts[0], "short": pts[1], "date": pts[2], "refs": pts[3], "subject": pts[4]})
            return 0, {"schema": DAEMON_SCHEMA, "ok": True, "action": "history", "domain": did, "snapshots": snaps}

        if subcmd == "rollback":
            ref = ""
            scope = ""
            i = 0
            while i < len(rest):
                if rest[i] == "--to" and i + 1 < len(rest):
                    ref = rest[i + 1].strip(); i += 2
                elif rest[i].startswith("--to="):
                    ref = rest[i].split("=", 1)[1].strip(); i += 1
                elif rest[i] == "--scope" and i + 1 < len(rest):
                    scope = rest[i + 1].strip(); i += 2
                else:
                    i += 1
            if not ref or not _SAFE_REF_RE.fullmatch(ref):
                return 2, {"schema": DAEMON_SCHEMA, "ok": False, "action": "rollback", "domain": did, "error_code": "E_INVALID_REF", "message": f"用法：./gewu {alias} rollback --to <commit|tag>"}
            if not (dom_vol / ".git").is_dir():
                return 2, {"schema": DAEMON_SCHEMA, "ok": False, "action": "rollback", "domain": did, "error_code": "E_NO_GIT_HISTORY", "message": f"数据卷 {did}-data 尚未初始化本地 Git 时光机"}
            chk = _git_vol(dom_vol, "rev-parse", "--verify", f"{ref}^{{commit}}", base_env=self._base_env)
            if chk.returncode != 0:
                return 2, {"schema": DAEMON_SCHEMA, "ok": False, "action": "rollback", "domain": did, "error_code": "E_REF_NOT_FOUND", "message": f"未找到快照引用 '{ref}'"}
            target_sha = chk.stdout.strip()
            with self.seal_guard.write_transaction(did):
                pre_snap = run_volume_git_snapshot(self.ws_root, self.data_root, dom, tag_prefix="pre-rollback", message=f"PRE-ROLLBACK: safety point before rollback to {ref}", scope=scope, base_env=self._base_env)
                # Build list of tracked files in target commit and current HEAD, strictly skipping writable zones
                ls_tgt = {p for p in _git_vol(dom_vol, "ls-tree", "-r", "-z", "--name-only", target_sha, base_env=self._base_env).stdout.split("\0") if p}
                ls_cur = {p for p in _git_vol(dom_vol, "ls-tree", "-r", "-z", "--name-only", "HEAD", base_env=self._base_env).stdout.split("\0") if p}

                def _is_protected_from_rollback(rel_p: str) -> bool:
                    rp = rel_p.strip("/")
                    if not rp or rp.startswith((".obsidian/", ".gewu/", ".git/")):
                        return True
                    # Strip scope prefix for scoped domains when matching layout zones
                    sub_rel = rp.split("/", 1)[1] if (policy.get("scope_mode") != "singleton" and "/" in rp) else rp
                    return _match_writable_rel(sub_rel, policy) or (sub_rel.split("/", 1)[0] in (policy.get("output_dirs") or ()))

                sc_prefix = f"{scope.strip('/')}/" if (scope and policy.get("scope_mode") != "singleton") else ""
                to_restore = sorted(p for p in ls_tgt if (not sc_prefix or p.startswith(sc_prefix)) and not _is_protected_from_rollback(p))
                to_remove = sorted(p for p in (ls_cur - ls_tgt) if (not sc_prefix or p.startswith(sc_prefix)) and not _is_protected_from_rollback(p))
                if to_restore:
                    co = _git_vol(dom_vol, "checkout", target_sha, "--", *to_restore, base_env=self._base_env)
                    if co.returncode != 0:
                        return 2, {"schema": DAEMON_SCHEMA, "ok": False, "action": "rollback", "domain": did, "error_code": "E_ROLLBACK_FAILED", "message": co.stderr.strip()[:300]}
                for rm_rel in to_remove:
                    fp = dom_vol / rm_rel
                    if fp.is_file() and not _is_link(fp):
                        try:
                            fp.unlink()
                        except OSError:
                            pass
                post_snap = run_volume_git_snapshot(self.ws_root, self.data_root, dom, tag_prefix="rollback", message=f"ROLLBACK: restored formal ledger to {ref} ({target_sha[:12]})", scope=scope, base_env=self._base_env)
            return 0, {
                "schema": DAEMON_SCHEMA, "ok": True, "action": "rollback", "domain": did,
                "target_ref": ref, "target_commit": target_sha[:12],
                "restored_files": len(to_restore), "removed_files": len(to_remove),
                "safety_snapshot": pre_snap, "rollback_snapshot": post_snap,
            }

        return 2, {"schema": DAEMON_SCHEMA, "ok": False, "action": subcmd, "domain": did, "error_code": "E_UNKNOWN_SUBCMD", "message": f"未知子命令 '{subcmd}'"}

    def _is_mutating_domain_call(self, argv: List[str]) -> bool:
        _cmd0, cmd1, _norm_argv, _sub_tail, flags = self._parse_rpc_argv(argv)
        if not cmd1:
            return False
        if self.spec_mod is not None and hasattr(self.spec_mod, "classify_command"):
            is_mut, _ = self.spec_mod.classify_command(cmd1, flags, self._base_env)
            return bool(is_mut)
        if cmd1 in _READONLY_DOMAIN_CMDS:
            return False
        return True

    def _exec_inprocess(self, argv: List[str], stdin_text: str, extra_env: Mapping[str, str]) -> Tuple[int, str, str]:
        with _EXEC_LOCK:
            out_buf, err_buf = io.StringIO(), io.StringIO()
            old_out, old_err, old_in = sys.stdout, sys.stderr, sys.stdin
            old_cwd = os.getcwd()
            old_env = dict(os.environ)
            try:
                os.environ.clear()
                os.environ.update(self._base_env)
                for k in ("GEWU_ACTOR", "GEWU_BADGE", "GEWU_TRACE", "GEWU_SESSION_ID"):
                    if k in extra_env and str(extra_env[k]).strip():
                        os.environ[k] = str(extra_env[k]).strip()
                    else:
                        os.environ.pop(k, None)
                if str(extra_env.get("GEWU_MOUNT_MODE") or "").strip().lower() == "ro":
                    os.environ["GEWU_MOUNT_MODE"] = "ro"
                os.chdir(self.ws_root)
                sys.stdout, sys.stderr, sys.stdin = out_buf, err_buf, io.StringIO(stdin_text)
                rc = int(self.gw_mod.main(argv))
                return rc, out_buf.getvalue(), err_buf.getvalue()
            finally:
                sys.stdout, sys.stderr, sys.stdin = old_out, old_err, old_in
                os.chdir(old_cwd)
                os.environ.clear()
                os.environ.update(old_env)

    def _exec_subprocess(self, argv: List[str], stdin_text: str, extra_env: Mapping[str, str]) -> Tuple[int, str, str]:
        env = dict(self._base_env)
        for k in ("GEWU_ACTOR", "GEWU_BADGE", "GEWU_TRACE", "GEWU_SESSION_ID"):
            if k in extra_env and str(extra_env[k]).strip():
                env[k] = str(extra_env[k]).strip()
            else:
                env.pop(k, None)
        if str(extra_env.get("GEWU_MOUNT_MODE") or "").strip().lower() == "ro":
            env["GEWU_MOUNT_MODE"] = "ro"
        pr = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", str(self.ws_root / "gewu"), *argv],
            cwd=str(self.ws_root), env=env, input=stdin_text, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180, check=False,
        )
        return pr.returncode, pr.stdout, pr.stderr

    def _handle_pack_cmd(self, rest: List[str]) -> Tuple[int, Dict[str, Any]]:
        if self.pack_mod is None or self.sb_mod is None:
            return 2, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_PACK_MODULE_MISSING", "message": "缺少 pack_registry / sandbox_runner 模块"}
        if not rest or rest[0] in ("-h", "--help", "help"):
            return 0, {
                "schema": "gewu.pack-registry/v1", "ok": True, "action": "help",
                "usage": [
                    "./gewu pack import <zip_or_dir>",
                    "./gewu pack catalog [--domain <Domain>] [--all]",
                    "./gewu pack inspect <pack_id>",
                    "./gewu pack run <pack_id> <entrypoint> [--in <file>] [--domain <Domain>] [--project <id>] [-- <args...>]",
                ],
            }
        sub = str(rest[0]).strip().lower()
        args = rest[1:]
        if sub == "import":
            src = str(args[0]).strip() if args and not str(args[0]).startswith("-") else ""
            if not src:
                return 2, {"schema": "gewu.pack-registry/v1", "ok": False, "action": "import", "error_code": "E_MISSING_ARGS", "message": "用法：./gewu pack import <zip_or_dir>"}
            sp = Path(src) if Path(src).is_absolute() else (self.data_root / src)
            return self.pack_mod.import_pack(self.ws_root, self.data_root, self.overlay_root, self.runtime_root, sp, build_env=("--no-env" not in args))
        if sub == "catalog":
            dom_f = ""
            inc_all = "--all" in args
            for i, t in enumerate(args):
                if t == "--domain" and i + 1 < len(args):
                    dom_f = args[i + 1]
                elif t.startswith("--domain="):
                    dom_f = t.split("=", 1)[1]
            return self.pack_mod.catalog_packs(self.overlay_root, domain=dom_f, include_all=inc_all)
        if sub == "inspect":
            pid = str(args[0]).strip() if args and not str(args[0]).startswith("-") else ""
            if not pid:
                return 2, {"schema": "gewu.pack-registry/v1", "ok": False, "action": "inspect", "error_code": "E_MISSING_ARGS", "message": "用法：./gewu pack inspect <pack_id>"}
            return self.pack_mod.inspect_pack(self.overlay_root, pid)
        if sub == "run":
            if len(args) < 2 or str(args[0]).startswith("-") or str(args[1]).startswith("-"):
                return 2, {"schema": "gewu.pack-run/v1", "ok": False, "error_code": "E_MISSING_ARGS", "message": "用法：./gewu pack run <pack_id> <entrypoint> [--in <file>] [--domain <Domain>] [-- <args...>]"}
            pid, ep = str(args[0]).strip(), str(args[1]).strip()
            inputs: List[str] = []
            extra: List[str] = []
            dom_id = "GewuResearch"
            proj_id = ""
            i = 2
            while i < len(args):
                tok = str(args[i])
                if tok == "--":
                    extra.extend(str(x) for x in args[i + 1 :])
                    break
                if tok == "--in" and i + 1 < len(args):
                    inputs.append(str(args[i + 1])); i += 2
                elif tok.startswith("--in="):
                    inputs.append(tok.split("=", 1)[1]); i += 1
                elif tok == "--domain" and i + 1 < len(args):
                    dom_id = str(args[i + 1]); i += 2
                elif tok.startswith("--domain="):
                    dom_id = tok.split("=", 1)[1]; i += 1
                elif tok == "--project" and i + 1 < len(args):
                    proj_id = str(args[i + 1]); i += 2
                elif tok.startswith("--project="):
                    proj_id = tok.split("=", 1)[1]; i += 1
                elif tok in ("--actor", "--trace") and i + 1 < len(args):
                    i += 2
                elif tok.startswith(("--actor=", "--trace=")):
                    i += 1
                else:
                    extra.append(tok); i += 1
            return self.sb_mod.run_pack_sandboxed(
                self.ws_root, self.data_root, self.overlay_root, self.runtime_root,
                pid, ep, input_files=inputs, extra_args=extra, domain_id=dom_id, project_id=proj_id,
            )
        return 2, {"schema": "gewu.pack-registry/v1", "ok": False, "action": sub, "error_code": "E_UNKNOWN_PACK_SUBCMD", "message": f"未知 pack 子命令 '{sub}'"}

    def _handle_peer_cmd(self, sub_argv: List[str]) -> Tuple[int, Dict[str, Any]]:
        if self.peer_mod is None:
            return 2, {"schema": "gewu.peer/v1", "ok": False, "error_code": "E_PEER_UNAVAILABLE"}
        sub = str(sub_argv[0]).strip().lower() if sub_argv else "roster"
        args = sub_argv[1:]
        mgr = self.peer_mod.PeerManager(self.ws_root, self.data_root, self.overlay_root, self.runtime_root)
        if sub == "info":
            return 0, mgr.public_info()
        if sub == "roster":
            return 0, mgr.get_full_roster_state(probe_online=False)
        if sub == "inbox":
            return 0, {"schema": "gewu.peer/v1", "ok": True, "inbox": mgr.list_inbox()}
        if sub == "search":
            q = ""
            top_k = 10
            i = 0
            while i < len(args):
                if args[i] in ("--query", "-q") and i + 1 < len(args):
                    q = args[i + 1]
                    i += 2
                elif args[i].startswith("--query="):
                    q = args[i].split("=", 1)[1]
                    i += 1
                elif args[i] == "--top-k" and i + 1 < len(args) and args[i + 1].isdigit():
                    top_k = int(args[i + 1])
                    i += 2
                else:
                    if not q and not args[i].startswith("-"):
                        q = args[i]
                    i += 1
            return 0, self.peer_mod.search_peer_mounts(self.data_root, q, top_k=top_k)
        if sub == "stage":
            target = ""
            kind = "deliverable"
            pack_id = ""
            domain_id = ""
            topic = ""
            note = ""
            i = 0
            while i < len(args):
                if args[i] == "--to" and i + 1 < len(args):
                    target = args[i + 1]
                    i += 2
                elif args[i] == "--kind" and i + 1 < len(args):
                    kind = args[i + 1]
                    i += 2
                elif args[i] == "--pack" and i + 1 < len(args):
                    pack_id = args[i + 1]
                    i += 2
                elif args[i] == "--domain" and i + 1 < len(args):
                    domain_id = args[i + 1]
                    i += 2
                elif args[i] == "--topic" and i + 1 < len(args):
                    topic = args[i + 1]
                    i += 2
                elif args[i] == "--note" and i + 1 < len(args):
                    note = args[i + 1]
                    i += 2
                else:
                    i += 1
            return 0, mgr.stage_draft(target, kind, pack_id=pack_id, domain_id=domain_id, topic=topic, note=note)
        return 2, {"schema": "gewu.peer/v1", "ok": False, "error_code": "E_UNKNOWN_PEER_SUBCMD", "message": f"未知 peer 子命令 '{sub}'"}

    def _merge_peer_search_output(self, argv: List[str], out_s: str) -> str:
        if self.peer_mod is None or not out_s.strip().startswith("{"):
            return out_s
        q = ""
        top_k = 10
        for i, tok in enumerate(argv):
            if tok in ("--query", "--q", "-q") and i + 1 < len(argv):
                q = str(argv[i + 1])
            elif tok.startswith(("--query=", "--q=")):
                q = tok.split("=", 1)[1]
            elif tok == "--top-k" and i + 1 < len(argv) and str(argv[i + 1]).isdigit():
                top_k = int(argv[i + 1])
        if not q:
            return out_s
        try:
            pl = json.loads(out_s)
        except json.JSONDecodeError:
            return out_s
        peer_res = self.peer_mod.search_peer_mounts(self.data_root, q, top_k=top_k)
        p_hits = list(peer_res.get("hits") or [])
        target = pl.get("data") if isinstance(pl.get("data"), dict) else pl
        if isinstance(target, dict):
            orig_hits = list(target.get("hits") or [])
            merged = orig_hits + p_hits
            target["hits"] = merged
            target["count"] = len(merged)
            target["peer_hits_count"] = len(p_hits)
            target["include_peers"] = True
            if merged and target.get("qa_gate") == "[QA_GATE: ZERO_HITS]":
                target["qa_gate"] = "[QA_GATE: DEFAULT_READY]"
        return json.dumps(pl, ensure_ascii=False, indent=2) + "\n"

    def execute_cli(self, argv: List[str], stdin_text: str = "", extra_env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
        t0 = time.perf_counter()
        env_in = dict(extra_env or {})
        blocked = self._check_high_risk_block(argv, env_in)
        if blocked is not None:
            out_s = json.dumps(blocked, ensure_ascii=False, indent=2) + "\n"
            return {"schema": DAEMON_SCHEMA, "ok": False, "exit_code": 2, "stdout": out_s, "stderr": "", "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}

        include_peers_raw = "--include-peers" in argv
        clean_in = [a for a in argv if a != "--include-peers"] if include_peers_raw else list(argv)
        cmd0, cmd1, norm_argv, sub_tail, flags = self._parse_rpc_argv(clean_in)

        if cmd0 == "pack":
            rc_pk, pl_pk = self._handle_pack_cmd(sub_tail)
            return {
                "schema": DAEMON_SCHEMA, "ok": rc_pk == 0, "exit_code": rc_pk,
                "stdout": json.dumps(pl_pk, ensure_ascii=False, indent=2) + "\n", "stderr": "",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        if cmd0 == "peer":
            rc_pr, pl_pr = self._handle_peer_cmd(sub_tail)
            return {
                "schema": DAEMON_SCHEMA, "ok": rc_pr == 0, "exit_code": rc_pr,
                "stdout": json.dumps(pl_pr, ensure_ascii=False, indent=2) + "\n", "stderr": "",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        include_peers = include_peers_raw and (("graph_search" in clean_in) or cmd1 == "search")
        run_argv = norm_argv if include_peers else (norm_argv if clean_in != argv else norm_argv)

        if cmd0 and cmd1 in ("unlock", "seal", "history", "rollback"):
            dom = self._resolve_domain(cmd0)
            if dom is not None:
                rc_tm, pl_tm = self._handle_time_machine_cmd(dom, cmd1, run_argv[2:])
                return {
                    "schema": DAEMON_SCHEMA, "ok": rc_tm == 0, "exit_code": rc_tm,
                    "stdout": json.dumps(pl_tm, ensure_ascii=False, indent=2) + "\n", "stderr": "",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

        dom_hit = self._resolve_domain(cmd0) if cmd0 else None
        actor_key = str(flags.get("actor") or env_in.get("GEWU_ACTOR") or env_in.get("GEWU_SESSION_ID") or "Agent").strip() or "Agent"
        if dom_hit is not None and dom_hit.get("is_overlay") and self.dom_mgr is not None:
            did = str(dom_hit.get("domain_id") or dom_hit.get("directory") or "")
            d_alias = str(dom_hit.get("cli_alias") or did.lower())
            ov_env = {**self._base_env, **{k: str(v) for k, v in env_in.items() if str(v).strip()}}
            if self.id_mod is not None and hasattr(self.id_mod, "inspect_domain_dispatch"):
                id_res = self.id_mod.inspect_domain_dispatch(self.ws_root, ov_env, d_alias, (cmd1 or "status"), run_argv[2:], domain_id=did)
                if not id_res.get("allow"):
                    err_ov = {
                        "ok": False,
                        "status": "GUARD: PARAM_FIX" if id_res.get("block_recovery") else "GUARD: HALTED",
                        "error_code": str(id_res.get("block_code") or "E_IDENTITY_REQUIRED"),
                        "message": str(id_res.get("block_message") or "身份与权限校验未通过"),
                    }
                    return {
                        "schema": DAEMON_SCHEMA, "ok": False, "exit_code": 2,
                        "stdout": json.dumps(err_ov, ensure_ascii=False, indent=2) + "\n", "stderr": "",
                        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    }
                ov_env.update(id_res.get("inject_env") or {})
            mut_ov = self._is_mutating_domain_call(run_argv)
            if mut_ov:
                with self.seal_guard.write_transaction(did):
                    rc_ov, pl_ov = self.dom_mgr.run_overlay_kernel_cmd(self.ws_root, self.overlay_root, self.data_root, did, run_argv[1:], env=ov_env)
            else:
                rc_ov, pl_ov = self.dom_mgr.run_overlay_kernel_cmd(self.ws_root, self.overlay_root, self.data_root, did, run_argv[1:], env=ov_env)
            out_ov = json.dumps(pl_ov, ensure_ascii=False, indent=2) + "\n"
            if rc_ov == 0 and cmd1 not in ("describe", "capabilities", "help", "-h", "--help"):
                ex_err = self._check_and_record_egress(actor_key, len(out_ov.encode("utf-8")))
                if ex_err is not None:
                    return {"schema": DAEMON_SCHEMA, "ok": False, "exit_code": 2, "stdout": json.dumps(ex_err, ensure_ascii=False, indent=2) + "\n", "stderr": "", "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}
            return {
                "schema": DAEMON_SCHEMA, "ok": rc_ov == 0, "exit_code": rc_ov,
                "stdout": out_ov, "stderr": "",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        can_dom_inproc = False
        if dom_hit is not None and cmd1 in _INPROCESS_DOMAIN_CMDS and dom_hit.get("is_kernel_domain") and self._base_env.get("GEWU_DISABLE_INPROC", "").strip() != "1":
            dom_rt_k = Path(dom_hit["path"]).resolve() / "runtime/kernel"
            if (dom_rt_k / "cli.py").is_file():
                try:
                    rt_py_ok = (
                        os.path.realpath(sys.executable) == os.path.realpath(self.gw_mod._runtime_python(self.ws_root))
                        if hasattr(self.gw_mod, "_runtime_python")
                        else True
                    )
                except Exception:  # noqa: BLE001
                    rt_py_ok = False
                existing_k = sys.modules.get("kernel")
                k_paths = list(getattr(existing_k, "__path__", []) or []) if existing_k is not None else []
                k_match_ok = (existing_k is None) or (bool(k_paths) and os.path.realpath(str(k_paths[0])) == os.path.realpath(str(dom_rt_k)))
                can_dom_inproc = bool(rt_py_ok and k_match_ok)
        use_inproc = (
            (not run_argv)
            or (cmd0 in ("list-domains", "whoami", "checkin", "identity-mode", "admin", "acl", "-h", "--help", "help"))
            or can_dom_inproc
        )
        mutating = (dom_hit is not None and self._is_mutating_domain_call(run_argv))

        if dom_hit is not None and mutating:
            did = str(dom_hit.get("domain_id") or dom_hit.get("app_id") or dom_hit.get("directory") or "")
            with self.seal_guard.write_transaction(did):
                rc, out_s, err_s = (
                    self._exec_inprocess(run_argv, stdin_text, env_in) if use_inproc else self._exec_subprocess(run_argv, stdin_text, env_in)
                )
                if rc == 0 and ((cmd1 == "put" and "--batch" in run_argv) or (cmd1 == "gate" and flags.get("mode") == "record-review")):
                    tag_p = "auto-batch" if cmd1 == "put" else "auto-gate"
                    run_volume_git_snapshot(self.ws_root, self.data_root, dom_hit, tag_prefix=tag_p, message=f"{tag_p.upper()}: {' '.join(run_argv[:4])}", base_env=self._base_env)
        else:
            rc, out_s, err_s = (
                self._exec_inprocess(run_argv, stdin_text, env_in) if use_inproc else self._exec_subprocess(run_argv, stdin_text, env_in)
            )
            if include_peers and rc == 0:
                out_s = self._merge_peer_search_output(run_argv, out_s)

        if rc == 0 and dom_hit is not None and cmd1 not in ("describe", "capabilities", "help", "-h", "--help") and not flags.get("help"):
            ex_err = self._check_and_record_egress(actor_key, len(out_s.encode("utf-8")))
            if ex_err is not None:
                return {
                    "schema": DAEMON_SCHEMA,
                    "ok": False,
                    "exit_code": 2,
                    "stdout": json.dumps(ex_err, ensure_ascii=False, indent=2) + "\n",
                    "stderr": "",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

        return {
            "schema": DAEMON_SCHEMA,
            "ok": rc == 0,
            "exit_code": rc,
            "stdout": out_s,
            "stderr": err_s,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def execute_mcp(self, message: Mapping[str, Any], scoped_domain: str = "", extra_env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
        if self.mcp_mod is None:
            return {"schema": DAEMON_SCHEMA, "ok": False, "response": {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32603, "message": "MCP module unavailable"}}}
        env_in = extra_env or {}
        raw_env_actor = str(env_in.get("GEWU_ACTOR") or "").strip()
        if raw_env_actor and raw_env_actor.casefold() in _HUMAN_RESERVED:
            err_pl = {"ok": False, "error_code": "E_ACTOR_SPOOF_BLOCKED", "message": f"禁止经 :18765 MCP RPC 通道冒用保留人类身份 '{raw_env_actor}'"}
            return {
                "schema": DAEMON_SCHEMA,
                "ok": False,
                "response": {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "result": {"isError": True, "content": [{"type": "text", "text": json.dumps(err_pl, ensure_ascii=False)}], "structuredContent": err_pl},
                },
            }
        env_eff = dict(self._base_env)
        for k, v in env_in.items():
            if k in ("GEWU_ACTOR", "GEWU_BADGE", "GEWU_MOUNT_MODE") and str(v).strip():
                env_eff[k] = str(v).strip()
        cache_key = f"{scoped_domain.casefold()}::{env_eff.get('GEWU_ACTOR', '')}::{env_eff.get('GEWU_MOUNT_MODE', '')}"
        with _EXEC_LOCK:
            st = self._mcp_states.get(cache_key)
            if st is None:
                st = self.mcp_mod.build_mcp_state(self.ws_root, env_eff, scoped_domain=scoped_domain)
                self._mcp_states[cache_key] = st
                while len(self._mcp_states) > _MAX_MCP_STATES:
                    self._mcp_states.popitem(last=False)
            else:
                self._mcp_states.move_to_end(cache_key)
            mut_did = ""
            t_name = ""
            t_args: Mapping[str, Any] = {}
            if str(message.get("method") or "") == "tools/call":
                p_m = message.get("params") if isinstance(message.get("params"), Mapping) else {}
                t_name = str(p_m.get("name") or "")
                t_args = p_m.get("arguments") if isinstance(p_m.get("arguments"), Mapping) else {}
                if t_name in ("gewu_put", "gewu_trash", "gewu_gate", "gewu_ops", "gewu_workbench", "gewu_domain_tool") or t_name.startswith("gewu_action_"):
                    d_tok = str(t_args.get("domain") or scoped_domain or "").strip()
                    d_hit = self._resolve_domain(d_tok)
                    if d_hit is not None:
                        mut_did = str(d_hit.get("domain_id") or d_hit.get("app_id") or d_hit.get("directory") or "")
            if mut_did:
                with self.seal_guard.write_transaction(mut_did):
                    resp = self.mcp_mod.handle_jsonrpc_message(st, message)
            else:
                resp = self.mcp_mod.handle_jsonrpc_message(st, message)
        if resp is not None and str(message.get("method") or "") == "tools/call" and t_name != "gewu_describe":
            actor_k = str(t_args.get("actor") or env_eff.get("GEWU_ACTOR") or st.get("active_actor") or "Agent").strip() or "Agent"
            resp_bytes = len(json.dumps(resp, ensure_ascii=False).encode("utf-8"))
            ex_err = self._check_and_record_egress(actor_k, resp_bytes)
            if ex_err is not None:
                return {
                    "schema": DAEMON_SCHEMA,
                    "ok": False,
                    "response": {
                        "jsonrpc": "2.0",
                        "id": message.get("id"),
                        "result": {
                            "isError": True,
                            "content": [{"type": "text", "text": json.dumps(ex_err, ensure_ascii=False)}],
                            "structuredContent": ex_err,
                        },
                    },
                }
        return {"schema": DAEMON_SCHEMA, "ok": True, "response": resp}


def serve_daemon(engine: GewuDaemonEngine, host: str, port: int) -> None:
    expected_token = engine.token

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send_json(self, status: int, payload: Mapping[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _auth_mode(self) -> Tuple[str, str]:
            got = str(self.headers.get("X-Gewu-Token") or "").strip()
            if got and hmac.compare_digest(got, expected_token):
                return "cli", got
            scoped = str(self.headers.get("X-Gewu-Scoped-Token") or "").strip() or (got if got.startswith("gwsc_") else "")
            if scoped.startswith("gwsc_"):
                return "scoped", scoped
            return "", ""

        def _check_loopback_host(self) -> bool:
            raw_h = str(self.headers.get("Host") or "").strip().lower()
            if not raw_h:
                return True
            if raw_h.startswith("["):
                h_only = raw_h.split("]", 1)[0].lstrip("[")
            else:
                h_only = raw_h.split(":", 1)[0]
            if h_only in ("127.0.0.1", "localhost", "::1", "host.docker.internal", "0.0.0.0"):
                return True
            self._send_json(403, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_HOST_FORBIDDEN", "message": "守护进程仅接受本机回环 Host 请求"})
            return False

        def do_GET(self) -> None:
            if not self._check_loopback_host():
                return
            if urlparse(self.path).path == "/v1/health":
                self._send_json(200, {
                    "schema": DAEMON_SCHEMA, "ok": True, "action": "health",
                    "uid": os.getuid() if hasattr(os, "getuid") else 0,
                    "gid": os.getgid() if hasattr(os, "getgid") else 0,
                    "domains": [d["cli_alias"] for d in engine.domains],
                })
                return
            self._send_json(404, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_NOT_FOUND"})

        def do_POST(self) -> None:
            if not self._check_loopback_host():
                return
            auth_kind, auth_tok = self._auth_mode()
            if not auth_kind:
                self._send_json(401, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_UNAUTHORIZED", "message": "无效的 X-Gewu-Token"})
                return
            try:
                clen = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                clen = -1
            if clen < 0 or clen > MAX_RPC_BODY_BYTES:
                self._send_json(413, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_PAYLOAD_TOO_LARGE"})
                return
            raw = self.rfile.read(clen)
            try:
                req = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(400, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_INVALID_JSON", "message": str(exc)})
                return

            parsed = urlparse(self.path)
            if parsed.path == "/v1/cli-rpc":
                argv = [str(x) for x in (req.get("argv") or [])] if isinstance(req.get("argv"), list) else []
                stdin_text = str(req.get("stdin") or "")
                env_in = req.get("env") if isinstance(req.get("env"), dict) else {}
                if auth_kind == "scoped":
                    if engine.disp_mod is None:
                        self._send_json(403, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_DISPATCHER_UNAVAILABLE"})
                        return
                    t_paths = [str(x) for x in (req.get("target_paths") or [])] if isinstance(req.get("target_paths"), list) else []
                    for i_a, a_tok in enumerate(argv):
                        if a_tok in ("--body-file", "--ingest-from", "--in", "--from", "--output", "-o") and i_a + 1 < len(argv):
                            t_paths.append(str(argv[i_a + 1]))
                        elif a_tok == "--attach" and i_a + 1 < len(argv):
                            v_att = str(argv[i_a + 1]).strip()
                            if "=" in v_att and not v_att.startswith(("/", "./", "../")):
                                v_att = v_att.split("=", 1)[1]
                            t_paths.append(v_att)
                        elif a_tok.startswith(("--body-file=", "--ingest-from=", "--in=", "--from=", "--output=")):
                            t_paths.append(a_tok.split("=", 1)[1])
                        elif a_tok.startswith("--attach="):
                            v_att = a_tok.split("=", 1)[1].strip()
                            if "=" in v_att and not v_att.startswith(("/", "./", "../")):
                                v_att = v_att.split("=", 1)[1]
                            t_paths.append(v_att)
                    ok_sc, sc_code, sc_msg = engine.disp_mod.verify_scoped_token_action(
                        engine.runtime_root, auth_tok, argv=argv, target_paths=t_paths, stdin_text=stdin_text,
                    )
                    if not ok_sc:
                        err_pl = {"schema": DAEMON_SCHEMA, "ok": False, "error_code": sc_code, "message": sc_msg}
                        self._send_json(403, {
                            "schema": DAEMON_SCHEMA, "ok": False, "exit_code": 2,
                            "stdout": json.dumps(err_pl, ensure_ascii=False) + "\n", "stderr": "",
                        })
                        return
                res = engine.execute_cli(argv, stdin_text=stdin_text, extra_env=env_in)
                self._send_json(200, res)
                return

            if parsed.path == "/v1/mcp-rpc":
                if auth_kind != "cli":
                    self._send_json(403, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_MCP_CLI_TOKEN_REQUIRED", "message": "MCP RPC 仅接受有效主会话令牌，禁止使用受限或未验真令牌"})
                    return
                qs = parse_qs(parsed.query)
                dom = str((qs.get("domain") or [""])[0]).strip()
                msg = req.get("message") if isinstance(req.get("message"), dict) else req
                env_in = req.get("env") if isinstance(req.get("env"), dict) else {}
                res = engine.execute_mcp(msg, scoped_domain=dom, extra_env=env_in)
                self._send_json(200, res)
                return

            self._send_json(404, {"schema": DAEMON_SCHEMA, "ok": False, "error_code": "E_NOT_FOUND"})

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer((host, port), _Handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Gewu Ring 0 hot CLI/MCP RPC daemon")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--bootstrap-only", action="store_true", help="Project thin workspace, seal volumes, init local git & exit")
    ns = ap.parse_args(argv)

    ws_root = Path(os.environ.get("GEWU_DOMAIN_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    data_root = Path(os.environ.get("GEWU_DATA_ROOT") or (ws_root / "volumes")).resolve()
    runtime_root = Path(os.environ.get("GEWU_RUNTIME_ROOT") or (ws_root / ".runtime")).resolve()
    overlay_root = Path(os.environ.get("GEWU_OVERLAY_ROOT") or (data_root / ".gewu")).resolve()

    engine = GewuDaemonEngine(ws_root, data_root, runtime_root, overlay_root)
    boot_info = engine.bootstrap()
    if ns.bootstrap_only:
        sys.stdout.write(json.dumps(boot_info, ensure_ascii=False) + "\n")
        return 0
    serve_daemon(engine, ns.host, ns.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
