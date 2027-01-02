#!/usr/bin/env python3
"""GewuSpace Modular Update Service (GitHub/Git channel check, scheduled monitor, atomic partial upgrade, auto-rollback & manual downgrade).

Zero third-party dependencies (pure Python 3.9+ stdlib + host/bundled git).
Runtime state is stored strictly under <runtime_root>/update-service/ (0600 config, mirror cache, tar.gz backups, history).
Never modifies user data volumes (volumes/) or local space identity (GewuSpace/SPACE.md, policies/governance.yaml).
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple


DEFAULT_REPO_URL = "https://github.com/gogobat37/GewuZone"
DEFAULT_BRANCH = "main"
CONFIG_SCHEMA = "gewu.update-config/v1"
STATE_SCHEMA = "gewu.update-state/v1"
MAX_HISTORY_ITEMS = 60
MAX_BACKUP_FILES = 30

_SAFE_MOD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@-]{0,127}$")
_SAFE_URL_PREFIXES = ("https://", "http://", "ssh://", "git@", "file://")

_SKIP_NAMES = frozenset({
    ".DS_Store",
    "__pycache__",
    ".pkg.lock",
    "INSTALL_RECEIPT.json",
    "INSTALL_FAILURE.json",
    ".git",
})
_SKIP_SUFFIXES = frozenset({".pyc", ".pyo"})

# Files under GewuSpace/ that are local identity/runtime config and MUST NOT be overwritten during GewuSpace upgrade
_PRESERVED_SPACE_REL = frozenset({
    "GewuSpace/SPACE.md",
    "GewuSpace/policies/governance.yaml",
    "GewuSpace/packages/registry.json",
    "GewuSpace/catalog/volumes-registry.json",
    "GewuSpace/catalog/sources.yaml",
})
_PRESERVED_SPACE_PREFIXES = (
    "GewuSpace/packages/archive/",
    "GewuSpace/packages/disabled/",
    "GewuSpace/packages/seals/",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, data: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp.write_bytes(raw)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file() or path.is_symlink():
        return default
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _validate_repo_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return DEFAULT_REPO_URL
    if any(ch in u for ch in ("\n", "\r", "\x00", ";", "|", "`", "$")):
        raise ValueError("E_INVALID_UPDATE_URL: 升级服务器 URL 包含非法控制字符")
    if u.startswith("-"):
        raise ValueError("E_INVALID_UPDATE_URL: 升级服务器 URL 不可为选项参数")
    if u.startswith("http://") and not u.startswith(("http://127.0.0.1", "http://localhost")):
        raise ValueError("E_INSECURE_UPDATE_URL: 远端升级源禁止明文 http://，请使用 https:// / ssh:// / git@")
    if u.startswith(_SAFE_URL_PREFIXES):
        return u
    # Allow explicit existing local directory path for offline/air-gapped git mirror
    lp = Path(u)
    if lp.is_dir() and (lp / ".git").exists():
        return str(lp.resolve())
    raise ValueError("E_INVALID_UPDATE_URL: 升级服务器 URL 须为 https:// / http:// / ssh:// / git@ / file:// 或本地有效 Git 仓库目录")


def _validate_ref(ref: str, *, default: str = DEFAULT_BRANCH) -> str:
    r = str(ref or "").strip() or default
    if r.startswith("-") or ".." in r or not _SAFE_REF_RE.fullmatch(r):
        raise ValueError(f"E_INVALID_GIT_REF: 非法的 Git 分支/标签/提交标识：{r!r}")
    return r


def _parse_ver_tuple(ver: str) -> Tuple[int, ...]:
    nums = re.findall(r"\d+", str(ver or ""))
    return tuple(int(x) for x in nums) if nums else (0,)


def _version_cmp(local_ver: str, remote_ver: str) -> int:
    """Return 1 if remote > local, -1 if remote < local, 0 if equal."""
    lt, rt = _parse_ver_tuple(local_ver), _parse_ver_tuple(remote_ver)
    mx = max(len(lt), len(rt))
    lt = lt + (0,) * (mx - len(lt))
    rt = rt + (0,) * (mx - len(rt))
    if rt > lt:
        return 1
    if rt < lt:
        return -1
    return 0


def _dir_sha16(base: Path, *, exclude_prefixes: Sequence[str] = (), exclude_exact: Sequence[str] = (), rel_root: Optional[Path] = None) -> Tuple[str, int]:
    if not base.exists() or base.is_symlink():
        return "", 0
    root_ref = rel_root or base
    h = hashlib.sha256()
    count = 0
    if base.is_file():
        rel = base.relative_to(root_ref).as_posix()
        data = base.read_bytes()
        h.update(rel.encode("utf-8") + b"\x00" + hashlib.sha256(data).digest())
        return h.hexdigest()[:16], 1
    for cur_s, dnames, fnames in os.walk(base, followlinks=False):
        cur = Path(cur_s)
        dnames[:] = [d for d in sorted(dnames) if d not in _SKIP_NAMES and not (cur / d).is_symlink()]
        for fn in sorted(fnames):
            if fn in _SKIP_NAMES or Path(fn).suffix in _SKIP_SUFFIXES:
                continue
            fp = cur / fn
            if fp.is_symlink() or not fp.is_file():
                continue
            rel = fp.relative_to(root_ref).as_posix()
            if rel in exclude_exact or any(rel.startswith(p) for p in exclude_prefixes):
                continue
            data = fp.read_bytes()
            h.update(rel.encode("utf-8") + b"\x00" + hashlib.sha256(data).digest())
            count += 1
    return (h.hexdigest()[:16] if count else ""), count


def _read_space_version(root: Path) -> str:
    sp = root / "GewuSpace/SPACE.md"
    if not sp.is_file() or sp.is_symlink():
        return "0.0.0"
    m = re.search(r'^\s*space_version\s*:\s*["\']?([^"\'\n]+)', sp.read_text("utf-8", errors="ignore")[:1000], re.M)
    return m.group(1).strip() if m else "0.0.0"


def _read_pack_version(pack_dir: Path) -> str:
    py = pack_dir / "PACK.yaml"
    if not py.is_file() or py.is_symlink():
        return "0.0.0"
    m = re.search(r'^\s*version\s*:\s*["\']?([^"\'\n]+)', py.read_text("utf-8", errors="ignore")[:1000], re.M)
    return m.group(1).strip() if m else "0.0.0"


def _read_docs_version(docs_dir: Path) -> str:
    if not docs_dir.is_dir():
        return "0.0"
    p00 = docs_dir / "格物白皮书-00-格物空间与多域工程体系综述.md"
    p09 = docs_dir / "格物白皮书-09-格物App桌面与多模式协同工作台.md"
    series = "v3.1"
    rev00, rev09 = "", ""
    if p00.is_file():
        head = p00.read_text("utf-8", errors="ignore")[:1200]
        ms = re.search(r"系列版本\*\*\s*`([^`]+)`", head)
        mr = re.search(r"分册修订\*\*\s*`([^`]+)`", head)
        if ms:
            series = ms.group(1).strip()
        if mr:
            rev00 = mr.group(1).strip()
    if p09.is_file():
        head = p09.read_text("utf-8", errors="ignore")[:1200]
        mr = re.search(r"分册修订\*\*\s*`([^`]+)`", head)
        if mr:
            rev09 = mr.group(1).strip()
    parts = [series]
    if rev00:
        parts.append(f"00:{rev00}")
    if rev09:
        parts.append(f"09:{rev09}")
    return " · ".join(parts)


def _read_domain_info(root: Path, dom_dir: Path, reg_domains: Mapping[str, Any]) -> Dict[str, Any]:
    did = dom_dir.name
    dmd = dom_dir / "DOMAIN.md"
    title = did
    alias = did.lower().replace("gewu", "")
    if dmd.is_file() and not dmd.is_symlink():
        head = dmd.read_text("utf-8", errors="ignore")[:1200]
        mt = re.search(r'^\s*title\s*:\s*["\']?([^"\'\n]+)', head, re.M)
        ma = re.search(r'^\s*cli_alias\s*:\s*["\']?([^"\'\n]+)', head, re.M)
        md = re.search(r'^\s*domain_id\s*:\s*["\']?([^"\'\n]+)', head, re.M)
        if md:
            did = md.group(1).strip()
        if mt:
            title = mt.group(1).strip()
        if ma:
            alias = ma.group(1).strip()
    rinfo = reg_domains.get(did) if isinstance(reg_domains.get(did), Mapping) else {}
    ver = str(rinfo.get("version") or "v1")
    kver = str(rinfo.get("substrate_version") or "3.0.0")
    sha16, fcnt = _dir_sha16(dom_dir, exclude_prefixes=(f"{dom_dir.name}/usecases/",), rel_root=root)
    return {
        "module_id": did,
        "kind": "domain",
        "title": title,
        "cli_alias": alias,
        "version": ver,
        "kernel_version": kver,
        "sha16": sha16,
        "file_count": fcnt,
        "paths": [did],
        "is_core": False,
    }


def scan_workspace_modules(root: Path) -> Dict[str, Dict[str, Any]]:
    """Inventory all upgradeable modules in a workspace/repo checkout."""
    mods: Dict[str, Dict[str, Any]] = {}
    reg = _read_json(root / "GewuSpace/packages/registry.json", {})
    reg_domains = reg.get("domains") if isinstance(reg, Mapping) and isinstance(reg.get("domains"), Mapping) else {}

    # 1. GewuSpace (core control plane + root gateway)
    if (root / "GewuSpace/SPACE.md").is_file():
        sp_ver = _read_space_version(root)
        h = hashlib.sha256()
        fcnt = 0
        for rel_f in ("gewu", "gewu.command", "gewu.cmd"):
            fp = root / rel_f
            if fp.is_file() and not fp.is_symlink():
                h.update(rel_f.encode("utf-8") + b"\x00" + hashlib.sha256(fp.read_bytes()).digest())
                fcnt += 1
        sp_sha, sp_cnt = _dir_sha16(
            root / "GewuSpace",
            exclude_prefixes=_PRESERVED_SPACE_PREFIXES,
            exclude_exact=tuple(_PRESERVED_SPACE_REL),
            rel_root=root,
        )
        h.update(sp_sha.encode("utf-8"))
        mods["GewuSpace"] = {
            "module_id": "GewuSpace",
            "kind": "space",
            "title": "格物空间控制面与统一网关",
            "version": sp_ver,
            "sha16": h.hexdigest()[:16],
            "file_count": fcnt + sp_cnt,
            "paths": ["GewuSpace", "gewu", "gewu.command", "gewu.cmd"],
            "is_core": True,
        }

    # 2. GewuWeb (WebOS UI + local server)
    if (root / "GewuWeb").is_dir():
        w_sha, w_cnt = _dir_sha16(root / "GewuWeb", rel_root=root)
        mods["GewuWeb"] = {
            "module_id": "GewuWeb",
            "kind": "webos",
            "title": "格物 WebOS 桌面工作台",
            "version": _read_space_version(root),
            "sha16": w_sha,
            "file_count": w_cnt,
            "paths": ["GewuWeb"],
            "is_core": False,
        }

    # 3. Managed Domains (Pods / Blueprints)
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.is_symlink() or child.name.startswith("."):
            continue
        if child.name in ("GewuSpace", "GewuWeb", "packs", "docs", "volumes"):
            continue
        if (child / "DOMAIN.md").is_file() and (child / "runtime/kernel/cli.py").is_file():
            info = _read_domain_info(root, child, reg_domains)
            mods[info["module_id"]] = info

    # 4. Shared Packs (packs/*)
    packs_dir = root / "packs"
    if packs_dir.is_dir():
        for pdir in sorted(packs_dir.iterdir()):
            if pdir.is_dir() and not pdir.is_symlink() and (pdir / "PACK.yaml").is_file():
                pid = pdir.name
                psha, pcnt = _dir_sha16(pdir, rel_root=root)
                mods[f"pack:{pid}"] = {
                    "module_id": f"pack:{pid}",
                    "kind": "pack",
                    "title": f"共享技能包 {pid}",
                    "pack_id": pid,
                    "version": _read_pack_version(pdir),
                    "sha16": psha,
                    "file_count": pcnt,
                    "paths": [f"packs/{pid}"],
                    "is_core": False,
                }

    # 5. Whitepapers (docs/)
    if (root / "docs").is_dir():
        d_sha, d_cnt = _dir_sha16(root / "docs", rel_root=root)
        mods["docs"] = {
            "module_id": "docs",
            "kind": "docs",
            "title": "格物白皮书与参考文档",
            "version": _read_docs_version(root / "docs"),
            "sha16": d_sha,
            "file_count": d_cnt,
            "paths": ["docs"],
            "is_core": False,
        }

    return mods


class UpdateService:
    """Space-level modular update manager supporting manual/scheduled checks, auto/ask apply, rollback & downgrade."""

    def __init__(
        self,
        ws_root: Path,
        runtime_root: Optional[Path] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        on_event: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_after_apply: Optional[Callable[[List[str]], None]] = None,
        enable_scheduler: bool = False,
    ) -> None:
        self.ws_root = ws_root.resolve()
        self.runtime_root = (runtime_root or (self.ws_root / ".runtime")).resolve()
        self.env = dict(os.environ if env is None else env)
        self.on_event = on_event
        self.on_after_apply = on_after_apply

        self.base_dir = self.runtime_root / "update-service"
        self.config_path = self.base_dir / "config.json"
        self.state_path = self.base_dir / "state.json"
        self.history_path = self.base_dir / "history.json"
        self.hot_stamp_path = self.base_dir / "hot-upgraded.json"
        self.mirror_dir = self.base_dir / "mirror"
        self.backups_dir = self.base_dir / "backups"
        self.staging_dir = self.base_dir / "staging"

        self._lock = threading.Lock()
        self._op_lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._bg_thread: Optional[threading.Thread] = None

        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)

        if enable_scheduler:
            self.start_scheduler()

    # ---------- Config & State ----------

    def default_config(self) -> Dict[str, Any]:
        return {
            "schema": CONFIG_SCHEMA,
            "repo_url": DEFAULT_REPO_URL,
            "branch": DEFAULT_BRANCH,
            "check_mode": "manual",        # manual | scheduled
            "interval_minutes": 360,       # 5..10080
            "apply_mode": "ask",           # ask | auto
            "auto_include_core": False,    # whether auto mode upgrades GewuSpace core
            "updated_at": "",
        }

    def get_config(self) -> Dict[str, Any]:
        cfg = self.default_config()
        saved = _read_json(self.config_path, {})
        if isinstance(saved, Mapping):
            for k in ("repo_url", "branch", "check_mode", "interval_minutes", "apply_mode", "auto_include_core", "updated_at"):
                if k in saved:
                    cfg[k] = saved[k]
        cfg["check_mode"] = "scheduled" if str(cfg.get("check_mode") or "").lower() == "scheduled" else "manual"
        cfg["apply_mode"] = "auto" if str(cfg.get("apply_mode") or "").lower() == "auto" else "ask"
        try:
            iv = int(cfg.get("interval_minutes") or 360)
        except (TypeError, ValueError):
            iv = 360
        cfg["interval_minutes"] = max(5, min(10080, iv))
        cfg["auto_include_core"] = bool(cfg.get("auto_include_core"))
        cfg["repo_url"] = str(cfg.get("repo_url") or DEFAULT_REPO_URL).strip() or DEFAULT_REPO_URL
        cfg["branch"] = str(cfg.get("branch") or DEFAULT_BRANCH).strip() or DEFAULT_BRANCH
        return cfg

    def update_config(self, patch: Mapping[str, Any]) -> Dict[str, Any]:
        with self._lock:
            cfg = self.get_config()
            if "repo_url" in patch and patch["repo_url"] is not None:
                cfg["repo_url"] = _validate_repo_url(str(patch["repo_url"]))
            if "branch" in patch and patch["branch"] is not None:
                cfg["branch"] = _validate_ref(str(patch["branch"]), default=DEFAULT_BRANCH)
            if "check_mode" in patch and patch["check_mode"] is not None:
                cm = str(patch["check_mode"]).strip().lower()
                if cm not in ("manual", "scheduled"):
                    raise ValueError("E_INVALID_CHECK_MODE: check_mode 须为 manual 或 scheduled")
                cfg["check_mode"] = cm
            if "interval_minutes" in patch and patch["interval_minutes"] is not None:
                try:
                    iv = int(patch["interval_minutes"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("E_INVALID_INTERVAL: interval_minutes 须为 5..10080 的整数") from exc
                cfg["interval_minutes"] = max(5, min(10080, iv))
            if "apply_mode" in patch and patch["apply_mode"] is not None:
                am = str(patch["apply_mode"]).strip().lower()
                if am not in ("ask", "auto"):
                    raise ValueError("E_INVALID_APPLY_MODE: apply_mode 须为 ask 或 auto")
                cfg["apply_mode"] = am
            if "auto_include_core" in patch and patch["auto_include_core"] is not None:
                cfg["auto_include_core"] = bool(patch["auto_include_core"])
            cfg["updated_at"] = _utc_now()
            _atomic_write_json(self.config_path, cfg, mode=0o600)
        self._wake_evt.set()
        self._emit("update.config_changed", {"config": cfg})
        return {"ok": True, "config": cfg}

    def get_state(self) -> Dict[str, Any]:
        st = _read_json(self.state_path, {})
        if not isinstance(st, dict):
            st = {}
        return {
            "schema": STATE_SCHEMA,
            "last_checked_at": str(st.get("last_checked_at") or ""),
            "last_check_ok": bool(st.get("last_check_ok", False)),
            "last_error": str(st.get("last_error") or ""),
            "remote_commit": str(st.get("remote_commit") or ""),
            "remote_commit_short": str(st.get("remote_commit_short") or ""),
            "remote_commit_date": str(st.get("remote_commit_date") or ""),
            "remote_commit_subject": str(st.get("remote_commit_subject") or ""),
            "updates_available": int(st.get("updates_available") or 0),
            "modules": st.get("modules") if isinstance(st.get("modules"), list) else [],
            "revisions": st.get("revisions") if isinstance(st.get("revisions"), list) else [],
        }

    def get_history(self) -> List[Dict[str, Any]]:
        raw = _read_json(self.history_path, [])
        return raw if isinstance(raw, list) else []

    def _append_history(self, rec: Dict[str, Any]) -> None:
        hist = self.get_history()
        hist.insert(0, rec)
        hist = hist[:MAX_HISTORY_ITEMS]
        _atomic_write_json(self.history_path, hist, mode=0o600)
        # Prune oldest backup files beyond retention limit
        keep_ids = {str(h.get("backup_id") or "") for h in hist[:MAX_BACKUP_FILES] if h.get("backup_id")}
        for bp in sorted(self.backups_dir.glob("*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True)[MAX_BACKUP_FILES:]:
            bid = bp.name[:-7]
            if bid not in keep_ids:
                try:
                    bp.unlink()
                except OSError:
                    pass

    def _record_hot_upgrade(self, module_ids: Sequence[str], commit: str) -> None:
        cur = _read_json(self.hot_stamp_path, {})
        if not isinstance(cur, dict):
            cur = {}
        mods = cur.get("modules") if isinstance(cur.get("modules"), dict) else {}
        now = _utc_now()
        for mid in module_ids:
            mods[mid] = {"commit": commit[:12], "updated_at": now}
        cur["schema"] = "gewu.hot-upgraded/v1"
        cur["updated_at"] = now
        cur["modules"] = mods
        _atomic_write_json(self.hot_stamp_path, cur, mode=0o600)

    def _emit(self, event: str, payload: Dict[str, Any]) -> None:
        if self.on_event is not None:
            try:
                self.on_event(event, payload)
            except Exception:  # noqa: BLE001
                pass

    def get_status(self) -> Dict[str, Any]:
        cfg = self.get_config()
        st = self.get_state()
        local_mods = scan_workspace_modules(self.ws_root)
        # Refresh local versions onto cached module comparison if present
        merged: List[Dict[str, Any]] = []
        cached_by_id = {str(m.get("module_id") or ""): m for m in st.get("modules", []) if isinstance(m, Mapping)}
        all_ids = sorted(set(local_mods.keys()) | set(cached_by_id.keys()), key=self._mod_sort_key)
        upd_cnt = 0
        for mid in all_ids:
            lm = local_mods.get(mid)
            cm = cached_by_id.get(mid)
            l_ver = str(lm.get("version") or "") if lm else ""
            l_sha = str(lm.get("sha16") or "") if lm else ""
            r_ver = str(cm.get("remote_version") or "") if cm else ""
            r_sha = str(cm.get("remote_sha16") or "") if cm else ""
            has_upd = False
            status_tag = "local_only"
            if cm and r_sha:
                if not lm:
                    has_upd = True
                    status_tag = "new_module"
                elif l_sha == r_sha:
                    status_tag = "up_to_date"
                else:
                    cmp_v = _version_cmp(l_ver, r_ver)
                    if cmp_v > 0:
                        has_upd = True
                        status_tag = "update_available"
                    elif cmp_v < 0:
                        status_tag = "local_newer"
                    else:
                        has_upd = True
                        status_tag = "content_changed"
            if has_upd:
                upd_cnt += 1
            merged.append({
                "module_id": mid,
                "kind": str((lm or cm or {}).get("kind") or "module"),
                "title": str((lm or cm or {}).get("title") or mid),
                "is_core": bool((lm or cm or {}).get("is_core")),
                "local_version": l_ver,
                "local_sha16": l_sha,
                "remote_version": r_ver,
                "remote_sha16": r_sha,
                "has_update": has_upd,
                "status": status_tag,
            })
        hist = self.get_history()
        backups = [
            {
                "backup_id": h.get("backup_id"),
                "ts": h.get("ts"),
                "action": h.get("action"),
                "modules": h.get("modules") or [],
                "target_ref": h.get("target_ref") or "",
                "status": h.get("status") or "",
                "available": bool(h.get("backup_id") and (self.backups_dir / f"{h['backup_id']}.tar.gz").is_file()),
            }
            for h in hist[:20]
        ]
        return {
            "ok": True,
            "config": cfg,
            "state": {**st, "updates_available": upd_cnt, "modules": merged},
            "backups": backups,
            "history": hist[:25],
            "scheduler_running": bool(self._bg_thread and self._bg_thread.is_alive()),
        }

    @staticmethod
    def _mod_sort_key(mid: str) -> Tuple[int, str]:
        if mid == "GewuSpace":
            return (0, mid)
        if mid == "GewuWeb":
            return (1, mid)
        if mid.startswith("Gewu"):
            return (2, mid)
        if mid.startswith("pack:"):
            return (3, mid)
        if mid == "docs":
            return (4, mid)
        return (5, mid)

    # ---------- Git Mirror Operations ----------

    def _run_git(self, argv: Sequence[str], *, cwd: Optional[Path] = None, timeout: int = 120) -> subprocess.CompletedProcess:
        git_bin = shutil.which("git", path=self.env.get("PATH")) or "git"
        env = dict(self.env)
        env["GIT_TERMINAL_PROMPT"] = "0"
        return subprocess.run(
            [git_bin, *argv],
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def _sync_mirror(self, repo_url: str, branch: str, *, depth: int = 30) -> Dict[str, str]:
        url = _validate_repo_url(repo_url)
        br = _validate_ref(branch, default=DEFAULT_BRANCH)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        need_clone = not (self.mirror_dir / ".git").exists()
        if not need_clone:
            p_url = self._run_git(["remote", "get-url", "origin"], cwd=self.mirror_dir, timeout=15)
            cur_url = (p_url.stdout or "").strip()
            if p_url.returncode != 0 or cur_url != url:
                shutil.rmtree(self.mirror_dir, ignore_errors=True)
                need_clone = True
        if need_clone:
            shutil.rmtree(self.mirror_dir, ignore_errors=True)
            p = self._run_git(["clone", "--depth", str(depth), "--branch", br, "--", url, str(self.mirror_dir)], timeout=180)
            if p.returncode != 0:
                err = (p.stderr or p.stdout or "git clone 失败").strip()[:400]
                raise RuntimeError(f"E_UPDATE_FETCH_FAILED: 无法连接升级服务器 {url}（分支 {br}）：{err}")
        else:
            p_f = self._run_git(["fetch", "--depth", str(depth), "--tags", "origin", br], cwd=self.mirror_dir, timeout=120)
            if p_f.returncode != 0:
                err = (p_f.stderr or p_f.stdout or "git fetch 失败").strip()[:400]
                raise RuntimeError(f"E_UPDATE_FETCH_FAILED: 拉取远端更新失败：{err}")
            p_co = self._run_git(["checkout", "-B", br, "FETCH_HEAD"], cwd=self.mirror_dir, timeout=60)
            if p_co.returncode != 0:
                err = (p_co.stderr or p_co.stdout or "git checkout 失败").strip()[:400]
                raise RuntimeError(f"E_UPDATE_FETCH_FAILED: 切换远端分支失败：{err}")

        p_log = self._run_git(["log", "-n", "1", "--format=%H%n%h%n%cI%n%s"], cwd=self.mirror_dir, timeout=15)
        lns = (p_log.stdout or "").splitlines()
        return {
            "commit": lns[0].strip() if len(lns) > 0 else "",
            "short": lns[1].strip() if len(lns) > 1 else "",
            "date": lns[2].strip() if len(lns) > 2 else "",
            "subject": lns[3].strip() if len(lns) > 3 else "",
        }

    def list_revisions(self, *, limit: int = 20, module_id: str = "") -> Dict[str, Any]:
        """List recent Git commits & tags available in the mirror for manual downgrade or targeted upgrade."""
        with self._op_lock:
            cfg = self.get_config()
            if not (self.mirror_dir / ".git").exists():
                self._sync_mirror(cfg["repo_url"], cfg["branch"], depth=max(30, limit))
            path_args: List[str] = []
            if module_id:
                mid = str(module_id).strip()
                if not _SAFE_MOD_ID_RE.fullmatch(mid):
                    raise ValueError(f"E_INVALID_MODULE_ID: 非法模块标识 {mid!r}")
                if mid.startswith("pack:"):
                    path_args = ["--", f"packs/{mid[5:]}"]
                elif mid == "docs":
                    path_args = ["--", "docs"]
                elif mid == "GewuSpace":
                    path_args = ["--", "GewuSpace", "gewu"]
                else:
                    path_args = ["--", mid]
            p = self._run_git(
                ["log", f"-n{max(1, min(50, int(limit)))}", "--format=%H\t%h\t%cI\t%D\t%s", *path_args],
                cwd=self.mirror_dir,
                timeout=30,
            )
            revs: List[Dict[str, str]] = []
            for ln in (p.stdout or "").splitlines():
                parts = ln.split("\t", 4)
                if len(parts) >= 5:
                    revs.append({
                        "commit": parts[0].strip(),
                        "short": parts[1].strip(),
                        "date": parts[2].strip(),
                        "refs": parts[3].strip(),
                        "subject": parts[4].strip(),
                    })
            return {"ok": True, "module_id": module_id, "revisions": revs}

    # ---------- Check for Updates ----------

    def check_updates(self, *, trigger: str = "manual", allow_auto_apply: bool = False) -> Dict[str, Any]:
        with self._op_lock:
            cfg = self.get_config()
            now = _utc_now()
            try:
                head_info = self._sync_mirror(cfg["repo_url"], cfg["branch"], depth=30)
                local_mods = scan_workspace_modules(self.ws_root)
                remote_mods = scan_workspace_modules(self.mirror_dir)
                revs_p = self._run_git(["log", "-n15", "--format=%H\t%h\t%cI\t%D\t%s"], cwd=self.mirror_dir, timeout=20)
                revs: List[Dict[str, str]] = []
                for ln in (revs_p.stdout or "").splitlines():
                    pts = ln.split("\t", 4)
                    if len(pts) >= 5:
                        revs.append({"commit": pts[0], "short": pts[1], "date": pts[2], "refs": pts[3], "subject": pts[4]})

                comp: List[Dict[str, Any]] = []
                upd_ids: List[str] = []
                all_ids = sorted(set(local_mods.keys()) | set(remote_mods.keys()), key=self._mod_sort_key)
                for mid in all_ids:
                    lm = local_mods.get(mid)
                    rm = remote_mods.get(mid)
                    l_ver = str(lm.get("version") or "") if lm else ""
                    l_sha = str(lm.get("sha16") or "") if lm else ""
                    r_ver = str(rm.get("version") or "") if rm else ""
                    r_sha = str(rm.get("sha16") or "") if rm else ""
                    has_upd = False
                    status_tag = "local_only"
                    if rm:
                        if not lm:
                            has_upd = True
                            status_tag = "new_module"
                        elif l_sha == r_sha:
                            status_tag = "up_to_date"
                        else:
                            cv = _version_cmp(l_ver, r_ver)
                            if cv > 0:
                                has_upd = True
                                status_tag = "update_available"
                            elif cv < 0:
                                status_tag = "local_newer"
                            else:
                                has_upd = True
                                status_tag = "content_changed"
                    if has_upd:
                        upd_ids.append(mid)
                    comp.append({
                        "module_id": mid,
                        "kind": str((rm or lm or {}).get("kind") or "module"),
                        "title": str((rm or lm or {}).get("title") or mid),
                        "is_core": bool((rm or lm or {}).get("is_core")),
                        "local_version": l_ver,
                        "local_sha16": l_sha,
                        "remote_version": r_ver,
                        "remote_sha16": r_sha,
                        "has_update": has_upd,
                        "status": status_tag,
                    })

                st_obj = {
                    "schema": STATE_SCHEMA,
                    "last_checked_at": now,
                    "last_check_ok": True,
                    "last_error": "",
                    "remote_commit": head_info["commit"],
                    "remote_commit_short": head_info["short"],
                    "remote_commit_date": head_info["date"],
                    "remote_commit_subject": head_info["subject"],
                    "updates_available": len(upd_ids),
                    "modules": comp,
                    "revisions": revs,
                }
                _atomic_write_json(self.state_path, st_obj, mode=0o600)
            except Exception as exc:  # noqa: BLE001
                prev = self.get_state()
                prev["last_checked_at"] = now
                prev["last_check_ok"] = False
                prev["last_error"] = str(exc)[:400]
                _atomic_write_json(self.state_path, prev, mode=0o600)
                return {"ok": False, "error_code": "E_UPDATE_CHECK_FAILED", "message": str(exc)[:400], "state": prev}

        if upd_ids:
            self._emit("update.available", {
                "trigger": trigger,
                "updates_available": len(upd_ids),
                "module_ids": upd_ids,
                "remote_commit_short": head_info["short"],
                "apply_mode": cfg["apply_mode"],
            })

        auto_result: Optional[Dict[str, Any]] = None
        if allow_auto_apply and cfg["apply_mode"] == "auto" and upd_ids:
            eligible = [
                mid for mid in upd_ids
                if cfg.get("auto_include_core") or mid != "GewuSpace"
            ]
            if eligible:
                auto_result = self.apply_modules(eligible, target_ref=head_info["commit"], action="auto_upgrade")

        return {
            "ok": True,
            "trigger": trigger,
            "updates_available": len(upd_ids),
            "updatable_modules": upd_ids,
            "state": st_obj,
            **({"auto_upgrade": auto_result} if auto_result is not None else {}),
        }

    # ---------- Backup, Apply, Verify & Auto-Rollback ----------

    def _module_file_paths(self, root: Path, module_id: str) -> List[Path]:
        """Collect all files belonging to a module under root (respecting preserved files)."""
        out: List[Path] = []
        if module_id == "GewuSpace":
            for rel in ("gewu", "gewu.command", "gewu.cmd"):
                fp = root / rel
                if fp.is_file() and not fp.is_symlink():
                    out.append(fp)
            sp_dir = root / "GewuSpace"
            if sp_dir.is_dir():
                for cur_s, dnames, fnames in os.walk(sp_dir, followlinks=False):
                    cur = Path(cur_s)
                    dnames[:] = [d for d in sorted(dnames) if d not in _SKIP_NAMES and not (cur / d).is_symlink()]
                    for fn in sorted(fnames):
                        if fn in _SKIP_NAMES or Path(fn).suffix in _SKIP_SUFFIXES:
                            continue
                        fp = cur / fn
                        if fp.is_symlink() or not fp.is_file():
                            continue
                        rel = fp.relative_to(root).as_posix()
                        if rel in _PRESERVED_SPACE_REL or any(rel.startswith(p) for p in _PRESERVED_SPACE_PREFIXES):
                            continue
                        out.append(fp)
            return out

        if module_id.startswith("pack:"):
            base = root / "packs" / module_id[5:]
            excl_pfx: Tuple[str, ...] = ()
        elif module_id in ("GewuWeb", "docs"):
            base = root / module_id
            excl_pfx = ()
        else:
            base = root / module_id
            # Always preserve local domain usecases/ during upgrade/downgrade
            excl_pfx = (f"{module_id}/usecases/",)

        if not base.is_dir() or base.is_symlink():
            return out
        for cur_s, dnames, fnames in os.walk(base, followlinks=False):
            cur = Path(cur_s)
            dnames[:] = [d for d in sorted(dnames) if d not in _SKIP_NAMES and not (cur / d).is_symlink()]
            for fn in sorted(fnames):
                if fn in _SKIP_NAMES or Path(fn).suffix in _SKIP_SUFFIXES:
                    continue
                fp = cur / fn
                if fp.is_symlink() or not fp.is_file():
                    continue
                rel = fp.relative_to(root).as_posix()
                if any(rel.startswith(p) for p in excl_pfx):
                    continue
                out.append(fp)
        return out

    def _create_backup(self, module_ids: Sequence[str], *, meta: Dict[str, Any]) -> Tuple[str, Path]:
        bid = f"bkp-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
        bpath = self.backups_dir / f"{bid}.tar.gz"
        tmp = bpath.with_name(f".{bpath.name}.tmp")
        rel_set: Dict[str, Path] = {}
        for mid in module_ids:
            for fp in self._module_file_paths(self.ws_root, mid):
                rel_set[fp.relative_to(self.ws_root).as_posix()] = fp
        # Always include registry, seals, catalog & AGENTS.md for exact state restoration
        for extra in (
            "AGENTS.md",
            "GewuSpace/packages/registry.json",
            "GewuSpace/catalog/volumes-registry.json",
        ):
            ep = self.ws_root / extra
            if ep.is_file() and not ep.is_symlink():
                rel_set[extra] = ep
        seals_d = self.ws_root / "GewuSpace/packages/seals"
        if seals_d.is_dir():
            for sf in sorted(seals_d.glob("*.json")):
                if sf.is_file() and not sf.is_symlink():
                    rel_set[sf.relative_to(self.ws_root).as_posix()] = sf

        manifest = {
            "backup_id": bid,
            "created_at": _utc_now(),
            "modules": list(module_ids),
            "meta": meta,
            "files": sorted(rel_set.keys()),
        }
        with tarfile.open(tmp, "w:gz") as tf:
            mb = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            ti = tarfile.TarInfo("__backup_manifest__.json")
            ti.size = len(mb)
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(mb))
            for rel in sorted(rel_set.keys()):
                tf.add(rel_set[rel], arcname=rel, recursive=False)
        os.replace(tmp, bpath)
        return bid, bpath

    def _restore_backup_archive(self, bpath: Path) -> Dict[str, Any]:
        if not bpath.is_file() or bpath.is_symlink():
            raise RuntimeError(f"E_BACKUP_NOT_FOUND: 备份包不存在：{bpath.name}")
        with tarfile.open(bpath, "r:gz") as tf:
            m_mem = tf.getmember("__backup_manifest__.json")
            mf = json.loads(tf.extractfile(m_mem).read().decode("utf-8"))
            mods = list(mf.get("modules") or [])
            # Clear current files for backed-up modules first (preserving usecases/ & preserved space files)
            for mid in mods:
                for cur_fp in self._module_file_paths(self.ws_root, mid):
                    try:
                        cur_fp.unlink()
                    except OSError:
                        pass
            for mem in tf.getmembers():
                if mem.name == "__backup_manifest__.json" or not mem.isfile():
                    continue
                rel_p = Path(mem.name)
                if rel_p.is_absolute() or ".." in rel_p.parts:
                    raise RuntimeError(f"E_UNSAFE_BACKUP_PATH: 备份路径越界 {mem.name}")
                dst = (self.ws_root / rel_p).resolve()
                if self.ws_root not in dst.parents and dst != self.ws_root:
                    raise RuntimeError(f"E_UNSAFE_BACKUP_PATH: 备份路径越界 {mem.name}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                data = tf.extractfile(mem).read()
                tmp = dst.with_name(f".{dst.name}.rst.tmp")
                tmp.write_bytes(data)
                try:
                    os.chmod(tmp, 0o755 if (mem.mode & 0o111) else 0o644)
                except OSError:
                    pass
                os.replace(tmp, dst)
        self._sync_skills_symlinks()
        return mf

    def _checkout_source_tree(self, target_ref: str) -> Tuple[Path, str]:
        """Export target_ref (branch, tag, or commit) from mirror into an isolated clean staging dir."""
        ref = _validate_ref(target_ref, default=DEFAULT_BRANCH)
        if not (self.mirror_dir / ".git").exists():
            cfg = self.get_config()
            self._sync_mirror(cfg["repo_url"], cfg["branch"], depth=30)
        p_rev = self._run_git(["rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=self.mirror_dir, timeout=15)
        if p_rev.returncode != 0:
            # Try fetching deeper history/tags if targeting an older commit or tag
            cfg = self.get_config()
            self._run_git(["fetch", "--unshallow", "origin"], cwd=self.mirror_dir, timeout=120)
            self._run_git(["fetch", "--tags", "origin"], cwd=self.mirror_dir, timeout=60)
            p_rev = self._run_git(["rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=self.mirror_dir, timeout=15)
        if p_rev.returncode != 0:
            raise RuntimeError(f"E_GIT_REF_NOT_FOUND: 远端仓库中未找到目标版本/提交 '{ref}'")
        commit_sha = (p_rev.stdout or "").strip()

        stage = self.staging_dir / f"stg-{commit_sha[:12]}-{secrets.token_hex(4)}"
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True, exist_ok=True)
        git_bin = shutil.which("git", path=self.env.get("PATH")) or "git"
        p_raw = subprocess.run(
            [git_bin, "archive", "--format=tar", commit_sha],
            cwd=str(self.mirror_dir),
            capture_output=True,
            timeout=60,
            check=False,
        )
        if p_raw.returncode != 0:
            raise RuntimeError(f"E_GIT_ARCHIVE_FAILED: 导出提交 {commit_sha[:12]} 失败")
        with tarfile.open(fileobj=io.BytesIO(p_raw.stdout), mode="r:") as tf:
            for mem in tf.getmembers():
                rp = Path(mem.name)
                if rp.is_absolute() or ".." in rp.parts or mem.issym() or mem.islnk():
                    continue
                dst = (stage / rp).resolve()
                if stage not in dst.parents and dst != stage:
                    continue
                if mem.isdir():
                    dst.mkdir(parents=True, exist_ok=True)
                elif mem.isfile():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(tf.extractfile(mem).read())
                    try:
                        os.chmod(dst, 0o755 if (mem.mode & 0o111) else 0o644)
                    except OSError:
                        pass
        return stage, commit_sha

    def _copy_module_from_stage(self, stage: Path, module_id: str) -> None:
        src_files = self._module_file_paths(stage, module_id)
        if not src_files:
            raise RuntimeError(f"E_MODULE_MISSING_IN_REF: 目标版本中不存在模块 '{module_id}'")
        # Remove obsolete files in local module (preserving usecases/ & preserved space files)
        new_rels = {fp.relative_to(stage).as_posix() for fp in src_files}
        for old_fp in self._module_file_paths(self.ws_root, module_id):
            rel = old_fp.relative_to(self.ws_root).as_posix()
            if rel not in new_rels:
                try:
                    old_fp.unlink()
                except OSError:
                    pass
        # Write new files atomically
        for sfp in src_files:
            rel = sfp.relative_to(stage).as_posix()
            dst = (self.ws_root / rel).resolve()
            if self.ws_root not in dst.parents and dst != self.ws_root:
                raise RuntimeError(f"E_PATH_TRAVERSAL: 非法目标路径 {rel}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(f".{dst.name}.upd.tmp")
            tmp.write_bytes(sfp.read_bytes())
            st_m = sfp.stat().st_mode
            try:
                os.chmod(tmp, 0o755 if (st_m & 0o111) else 0o644)
            except OSError:
                pass
            os.replace(tmp, dst)

        # If domain module, update registry.json & seals/<Domain>.json from stage + compute exact hashes
        if not module_id.startswith("pack:") and module_id not in ("GewuSpace", "GewuWeb", "docs"):
            self._sync_domain_registration(stage, module_id)

    def _sync_domain_registration(self, stage: Path, dom_id: str) -> None:
        reg_p = self.ws_root / "GewuSpace/packages/registry.json"
        stg_reg = _read_json(stage / "GewuSpace/packages/registry.json", {})
        loc_reg = _read_json(reg_p, {"schema": "gewu.pkg-registry/v2", "domains": {}})
        if not isinstance(loc_reg.get("domains"), dict):
            loc_reg["domains"] = {}

        stg_entry = (stg_reg.get("domains") or {}).get(dom_id) if isinstance(stg_reg, Mapping) else None
        cur_entry = loc_reg["domains"].get(dom_id) or {}
        merged = dict(cur_entry)
        if isinstance(stg_entry, Mapping):
            merged.update(stg_entry)
        merged["domain_id"] = dom_id
        merged["status"] = "active"
        # Recompute exact 16-bit firmware hash from runtime/substrate-manifest.json (matching gewu_space.py)
        rt_dir = self.ws_root / dom_id / "runtime"
        mf_p = rt_dir / "substrate-manifest.json"
        fw_sha = ""
        if mf_p.is_file() and not mf_p.is_symlink():
            mf = _read_json(mf_p, {})
            if isinstance(mf, Mapping):
                if mf.get("substrate_version"):
                    merged["substrate_version"] = str(mf["substrate_version"])
                fmap = mf.get("files") if isinstance(mf.get("files"), Mapping) else {}
                if fmap:
                    fw_sha = hashlib.sha256(
                        json.dumps({k: str(v)[:16] for k, v in fmap.items()}, sort_keys=True).encode("utf-8")
                    ).hexdigest()[:16]
        # Refresh domain controlled-assets seal via GewuSpace _common if available
        try:
            import importlib.util as _ilu
            cp = self.ws_root / "GewuSpace/tools/_common.py"
            sp = _ilu.spec_from_file_location("_upd_common", str(cp))
            if sp and sp.loader:
                cm = _ilu.module_from_spec(sp)
                sp.loader.exec_module(cm)
                if hasattr(cm, "write_domain_assets_seal"):
                    seal_res = cm.write_domain_assets_seal(self.ws_root, self.ws_root / dom_id, dom_id)
                    if isinstance(seal_res, Mapping) and seal_res.get("assets_files_sha16"):
                        merged["assets_files_sha16"] = str(seal_res["assets_files_sha16"])
                        merged["assets_sealed_at"] = str(seal_res.get("sealed_at") or _utc_now())
        except Exception:  # noqa: BLE001
            pass
        if fw_sha:
            merged["firmware_files_sha16"] = fw_sha
        loc_reg["domains"][dom_id] = merged
        _atomic_write_json(reg_p, loc_reg, mode=0o644)

    def _sync_skills_symlinks(self) -> None:
        """Refresh .agents/skills/ links so newly added/renamed domain or pack skills are discovered immediately."""
        ag_dir = self.ws_root / ".agents/skills"
        if not ag_dir.exists():
            return
        # Remove broken symlinks
        for ent in list(ag_dir.iterdir()):
            if ent.is_symlink() and not ent.exists():
                try:
                    ent.unlink()
                except OSError:
                    pass
        # Link all online domain skills and packs
        for child in sorted(self.ws_root.iterdir()):
            if child.is_dir() and not child.is_symlink() and (child / "DOMAIN.md").is_file() and (child / "skills").is_dir():
                for sk in sorted((child / "skills").iterdir()):
                    if sk.is_dir() and (sk / "SKILL.md").is_file():
                        dst = ag_dir / sk.name
                        if not dst.exists() and not dst.is_symlink():
                            try:
                                os.symlink(os.path.relpath(sk, ag_dir), dst)
                            except OSError:
                                pass
        packs_d = self.ws_root / "packs"
        if packs_d.is_dir():
            for pk in sorted(packs_d.iterdir()):
                if pk.is_dir() and (pk / "SKILL.md").is_file():
                    dst = ag_dir / pk.name
                    if not dst.exists() and not dst.is_symlink():
                        try:
                            os.symlink(os.path.relpath(pk, ag_dir), dst)
                        except OSError:
                            pass

    def _verify_after_apply(self, module_ids: Sequence[str]) -> Tuple[bool, str]:
        """Run space doctor + targeted module smoke checks after apply; failure triggers automatic rollback."""
        py = sys.executable or "python3"
        gw = self.ws_root / "gewu"
        env = dict(self.env)
        env["GEWU_WORKSPACE_ROOT"] = str(self.ws_root)
        p_doc = subprocess.run(
            [py, "-I", "-X", "utf8", "-B", str(gw), "space", "doctor"],
            cwd=str(self.ws_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        try:
            doc_obj = json.loads(p_doc.stdout or "{}")
        except json.JSONDecodeError:
            doc_obj = {}
        if p_doc.returncode != 0 or not doc_obj.get("ok"):
            errs = doc_obj.get("errors") or [p_doc.stderr.strip() or "space doctor 校验未通过"]
            return False, f"space doctor 失败：{'; '.join(str(e) for e in errs[:3])}"

        # Smoke test any upgraded domain via capabilities
        for mid in module_ids:
            if mid in ("GewuSpace", "GewuWeb", "docs") or mid.startswith("pack:"):
                continue
            p_cap = subprocess.run(
                [py, "-I", "-X", "utf8", "-B", str(gw), mid, "capabilities"],
                cwd=str(self.ws_root),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if p_cap.returncode != 0:
                return False, f"域 {mid} 升级后 capabilities 冒烟失败：{(p_cap.stderr or p_cap.stdout)[:200]}"
        return True, "ok"

    def apply_modules(
        self,
        module_ids: Sequence[str],
        *,
        target_ref: str = "",
        action: str = "upgrade",
        simulate_fail: bool = False,
    ) -> Dict[str, Any]:
        """Atomically upgrade or downgrade selected modules with pre-backup, verification & auto-rollback."""
        clean_ids: List[str] = []
        for raw_m in module_ids:
            mid = str(raw_m or "").strip()
            if not mid:
                continue
            if not _SAFE_MOD_ID_RE.fullmatch(mid):
                raise ValueError(f"E_INVALID_MODULE_ID: 非法模块标识 {mid!r}")
            if mid not in clean_ids:
                clean_ids.append(mid)
        if not clean_ids:
            raise ValueError("E_NO_MODULES_SELECTED: 请至少指定一个待升级或降级的模块")

        with self._op_lock:
            cfg = self.get_config()
            ref = str(target_ref or cfg["branch"] or DEFAULT_BRANCH).strip()
            before_mods = scan_workspace_modules(self.ws_root)
            stage: Optional[Path] = None
            backup_id = ""
            backup_path: Optional[Path] = None
            try:
                stage, commit_sha = self._checkout_source_tree(ref)
                stage_mods = scan_workspace_modules(stage)
                missing = [m for m in clean_ids if m not in stage_mods]
                if missing:
                    raise RuntimeError(f"E_MODULE_MISSING_IN_REF: 目标版本 {commit_sha[:12]} 中缺少模块：{', '.join(missing)}")

                # 1. Backup current state before any mutation
                backup_id, backup_path = self._create_backup(
                    clean_ids,
                    meta={
                        "action": action,
                        "target_ref": ref,
                        "target_commit": commit_sha[:12],
                        "before": {
                            m: {"version": (before_mods.get(m) or {}).get("version", ""), "sha16": (before_mods.get(m) or {}).get("sha16", "")}
                            for m in clean_ids
                        },
                    },
                )

                # 2. Apply each module from staging tree
                for mid in clean_ids:
                    self._copy_module_from_stage(stage, mid)
                self._sync_skills_symlinks()

                # 3. Post-apply verification (or fault-injection for tests)
                if simulate_fail:
                    ok_v, v_msg = False, "模拟升级验收失败（触发自动回滚）"
                else:
                    ok_v, v_msg = self._verify_after_apply(clean_ids)
                if not ok_v:
                    raise RuntimeError(f"E_POST_UPGRADE_VERIFY_FAILED: {v_msg}")

                after_mods = scan_workspace_modules(self.ws_root)
                self._record_hot_upgrade(clean_ids, commit_sha)
                rec = {
                    "ts": _utc_now(),
                    "action": action,
                    "status": "success",
                    "backup_id": backup_id,
                    "target_ref": ref,
                    "target_commit": commit_sha[:12],
                    "modules": [
                        {
                            "module_id": m,
                            "from_version": str((before_mods.get(m) or {}).get("version") or ""),
                            "to_version": str((after_mods.get(m) or {}).get("version") or ""),
                            "from_sha16": str((before_mods.get(m) or {}).get("sha16") or ""),
                            "to_sha16": str((after_mods.get(m) or {}).get("sha16") or ""),
                        }
                        for m in clean_ids
                    ],
                    "needs_restart": any(m in ("GewuSpace", "GewuWeb") for m in clean_ids),
                    "message": f"成功{('降级' if action == 'downgrade' else '升级')} {len(clean_ids)} 个模块至 {commit_sha[:12]}",
                }
                self._append_history(rec)
                if self.on_after_apply is not None:
                    try:
                        self.on_after_apply(clean_ids)
                    except Exception:  # noqa: BLE001
                        pass
                self._emit("update.applied", rec)
                return {"ok": True, **rec}
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)
                rolled_back = False
                rb_err = ""
                if backup_path is not None and backup_path.is_file():
                    try:
                        self._restore_backup_archive(backup_path)
                        rolled_back = True
                    except Exception as rbe:  # noqa: BLE001
                        rb_err = str(rbe)
                rec_f = {
                    "ts": _utc_now(),
                    "action": action,
                    "status": "rolled_back" if rolled_back else "failed",
                    "backup_id": backup_id,
                    "target_ref": ref,
                    "modules": [{"module_id": m} for m in clean_ids],
                    "rolled_back": rolled_back,
                    "error": err_msg[:400],
                    **({"rollback_error": rb_err[:200]} if rb_err else {}),
                }
                self._append_history(rec_f)
                self._emit("update.failed", rec_f)
                return {
                    "ok": False,
                    "error_code": "E_UPDATE_ROLLED_BACK" if rolled_back else "E_UPDATE_FAILED",
                    "message": f"升级失败并已自动回滚至升级前快照（{backup_id}）：{err_msg}" if rolled_back else f"升级失败：{err_msg}",
                    **rec_f,
                }
            finally:
                if stage is not None and stage.exists():
                    shutil.rmtree(stage, ignore_errors=True)

    def rollback(self, backup_id: str) -> Dict[str, Any]:
        """Manually restore a saved pre-upgrade backup snapshot."""
        bid = str(backup_id or "").strip()
        if not bid or not re.fullmatch(r"bkp-[A-Za-z0-9_-]{8,48}", bid):
            raise ValueError(f"E_INVALID_BACKUP_ID: 非法备份编号 {bid!r}")
        bpath = self.backups_dir / f"{bid}.tar.gz"
        with self._op_lock:
            mf = self._restore_backup_archive(bpath)
            mods = list(mf.get("modules") or [])
            ok_v, v_msg = self._verify_after_apply(mods)
            rec = {
                "ts": _utc_now(),
                "action": "manual_rollback",
                "status": "success" if ok_v else "warning",
                "backup_id": bid,
                "modules": [{"module_id": m} for m in mods],
                "verify_ok": ok_v,
                "message": f"已手工回滚至备份 {bid}（涉及 {len(mods)} 个模块）" + ("" if ok_v else f" · 提示：{v_msg}"),
                "needs_restart": any(m in ("GewuSpace", "GewuWeb") for m in mods),
            }
            self._append_history(rec)
            if self.on_after_apply is not None:
                try:
                    self.on_after_apply(mods)
                except Exception:  # noqa: BLE001
                    pass
            self._emit("update.rolled_back", rec)
            return {"ok": True, **rec}

    # ---------- Periodic Background Monitor ----------

    def start_scheduler(self) -> None:
        if self._bg_thread is not None and self._bg_thread.is_alive():
            return
        self._stop_evt.clear()
        self._bg_thread = threading.Thread(target=self._scheduler_loop, name="gewu-update-monitor", daemon=True)
        self._bg_thread.start()

    def stop_scheduler(self) -> None:
        self._stop_evt.set()
        self._wake_evt.set()
        if self._bg_thread is not None and self._bg_thread.is_alive():
            self._bg_thread.join(timeout=2.0)

    def _scheduler_loop(self) -> None:
        # Small startup delay so boot stays fast
        self._wake_evt.wait(timeout=8.0)
        while not self._stop_evt.is_set():
            self._wake_evt.clear()
            cfg = self.get_config()
            if cfg.get("check_mode") != "scheduled":
                self._wake_evt.wait(timeout=30.0)
                continue
            iv_sec = max(300, int(cfg.get("interval_minutes") or 360) * 60)
            st = self.get_state()
            due = True
            last_ts = str(st.get("last_checked_at") or "").strip()
            if last_ts:
                try:
                    dt = datetime.strptime(last_ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    elapsed = (datetime.now(timezone.utc) - dt).total_seconds()
                    if elapsed < iv_sec:
                        due = False
                        wait_s = min(60.0, max(5.0, iv_sec - elapsed))
                        self._wake_evt.wait(timeout=wait_s)
                        continue
                except ValueError:
                    due = True
            if due and not self._stop_evt.is_set():
                try:
                    self.check_updates(trigger="scheduled", allow_auto_apply=True)
                except Exception:  # noqa: BLE001
                    pass
                self._wake_evt.wait(timeout=min(60.0, float(iv_sec)))


# ---------- CLI Entrypoint (invoked via ./gewu.command space update ...) ----------

def dispatch_update_cli(
    ws_root: Path,
    args: Sequence[str],
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    eff_env = os.environ if env is None else env
    rt_root = Path(str(eff_env.get("GEWU_RUNTIME_ROOT") or "")).resolve() if str(eff_env.get("GEWU_RUNTIME_ROOT") or "").strip() else (ws_root / ".runtime").resolve()
    svc = UpdateService(ws_root, rt_root, env=eff_env, enable_scheduler=False)

    sub = str(args[0]).strip().lower() if args else "status"
    rest = list(args[1:]) if args else []

    if sub in ("-h", "--help", "help"):
        return 0, {
            "schema": "gewu.update-cli/v1",
            "ok": True,
            "usage": [
                "./gewu.command space update status",
                "./gewu.command space update config [--url <git-repo-url>] [--branch <branch>] [--check-mode manual|scheduled] [--interval <minutes>] [--apply-mode ask|auto] [--auto-include-core on|off]",
                "./gewu.command space update check [--auto]",
                "./gewu.command space update revisions [--module <module_id>] [--limit <N>]",
                "./gewu.command space update apply --modules <m1,m2|all> [--ref <commit|tag|branch>]",
                "./gewu.command space update downgrade --module <module_id> --ref <commit|tag>",
                "./gewu.command space update rollback --backup-id <bkp-...>",
            ],
        }
    if sub == "status":
        return 0, svc.get_status()
    if sub == "config":
        patch: Dict[str, Any] = {}
        i = 0
        while i < len(rest):
            tok = str(rest[i])
            k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
            if k == "--url":
                patch["repo_url"] = v
            elif k == "--branch":
                patch["branch"] = v
            elif k == "--check-mode":
                patch["check_mode"] = v
            elif k == "--interval":
                patch["interval_minutes"] = int(v)
            elif k == "--apply-mode":
                patch["apply_mode"] = v
            elif k == "--auto-include-core":
                patch["auto_include_core"] = v.strip().lower() in ("1", "true", "yes", "on")
            else:
                raise RuntimeError(f"E_UNKNOWN_FLAG: space update config 不支持参数 '{tok}'")
            i += 1 if eq else 2
        res = svc.update_config(patch) if patch else {"ok": True, "config": svc.get_config()}
        return 0, res
    if sub == "check":
        allow_auto = "--auto" in rest
        res = svc.check_updates(trigger="manual", allow_auto_apply=allow_auto)
        return (0 if res.get("ok") else 2), res
    if sub == "revisions":
        mod, lim = "", 20
        i = 0
        while i < len(rest):
            tok = str(rest[i])
            k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
            if k == "--module":
                mod = v
            elif k == "--limit":
                lim = int(v)
            else:
                raise RuntimeError(f"E_UNKNOWN_FLAG: space update revisions 不支持参数 '{tok}'")
            i += 1 if eq else 2
        return 0, svc.list_revisions(limit=lim, module_id=mod)
    if sub in ("apply", "upgrade", "downgrade"):
        mods_raw, ref = "", ""
        i = 0
        while i < len(rest):
            tok = str(rest[i])
            k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
            if k in ("--modules", "--module"):
                mods_raw = v
            elif k == "--ref":
                ref = v
            else:
                raise RuntimeError(f"E_UNKNOWN_FLAG: space update {sub} 不支持参数 '{tok}'")
            i += 1 if eq else 2
        if sub == "downgrade" and not ref:
            raise RuntimeError("E_MISSING_REF: 手工降级须通过 --ref 指定目标 commit 或 tag（可先执行 space update revisions 查看）")
        if mods_raw.strip().lower() == "all":
            st = svc.get_status()["state"]
            m_list = [m["module_id"] for m in st.get("modules", []) if m.get("has_update")]
        else:
            m_list = [x.strip() for x in mods_raw.split(",") if x.strip()]
        res = svc.apply_modules(m_list, target_ref=ref, action=("downgrade" if sub == "downgrade" else "upgrade"))
        return (0 if res.get("ok") else 2), res
    if sub == "rollback":
        bid = ""
        i = 0
        while i < len(rest):
            tok = str(rest[i])
            k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
            if k == "--backup-id":
                bid = v
            else:
                raise RuntimeError(f"E_UNKNOWN_FLAG: space update rollback 不支持参数 '{tok}'")
            i += 1 if eq else 2
        res = svc.rollback(bid)
        return (0 if res.get("ok") else 2), res
    raise RuntimeError(f"E_UNKNOWN_UPDATE_OP: 未知的 space update 子命令 '{sub}'（可选：status | config | check | revisions | apply | downgrade | rollback）")
