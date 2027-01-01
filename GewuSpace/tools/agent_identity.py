#!/usr/bin/env python3
"""Workspace-level Agent duty identity, badge auth, subagent monotonic delegation, zero-plaintext admin guard & volume ACL."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib, hmac, importlib.util, json, os, re, secrets, sys, tempfile, time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

_COMMON_MOD: Any = None
_COMMON_LOADED = False
_SPEC_MOD: Any = None


def _load_sibling(cache_name: str, filename: str) -> Any:
    p = Path(__file__).resolve().parent / filename
    if p.is_file() and not p.is_symlink():
        sp = importlib.util.spec_from_file_location(cache_name, str(p))
        if sp and sp.loader:
            mod = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(mod)
            return mod
    return None


def _get_common_mod() -> Any:
    global _COMMON_MOD, _COMMON_LOADED
    if not _COMMON_LOADED:
        _COMMON_LOADED = True
        _COMMON_MOD = _load_sibling("gewu_wstools_common", "_common.py")
    return _COMMON_MOD


def _get_spec_mod() -> Any:
    global _SPEC_MOD
    if _SPEC_MOD is None:
        _SPEC_MOD = _load_sibling("gewu_wstools_dispatch_spec", "_dispatch_spec.py")
        if _SPEC_MOD is None:
            raise RuntimeError("E_DISPATCH_SPEC_MISSING: missing GewuSpace/tools/_dispatch_spec.py")
    return _SPEC_MOD


_SP = _get_spec_mod()
VALID_MODES = _SP.VALID_MODES
DEFAULT_MODE = _SP.DEFAULT_MODE
DEFAULT_FALLBACK_ACTOR = _SP.DEFAULT_FALLBACK_ACTOR
VALID_ROLES = _SP.VALID_ROLES
VALID_ACL_MODES = _SP.VALID_ACL_MODES
VALID_HUMAN_CONTROL_LEVELS = _SP.VALID_HUMAN_CONTROL_LEVELS
DEFAULT_HUMAN_CONTROL_LEVEL = _SP.DEFAULT_HUMAN_CONTROL_LEVEL
VALID_PERMS = _SP.VALID_PERMS
HUMAN_ACTORS = _SP.HUMAN_ACTORS
MODE_DESCRIPTIONS = _SP.MODE_DESCRIPTIONS
ACL_MODE_DESCRIPTIONS = _SP.ACL_MODE_DESCRIPTIONS
HUMAN_CONTROL_DESCRIPTIONS = _SP.HUMAN_CONTROL_DESCRIPTIONS
CLIENT_CHOICES = _SP.CLIENT_CHOICES
CLIENT_BY_ID = _SP.CLIENT_BY_ID
CLIENT_BY_NUM = _SP.CLIENT_BY_NUM
CLIENT_ALIASES = _SP.CLIENT_ALIASES
CLIENT_RANGE_HINT = _SP.CLIENT_RANGE_HINT
CODENAME_POOL = _SP.CODENAME_POOL
SESSION_ENV_VARS = _SP.SESSION_ENV_VARS
_READONLY_OPS_MODES = _SP.READONLY_OPS_MODES
_STREAMING_OPS_MODES = _SP.STREAMING_OPS_MODES
_WORKSHOP_MUTATING_CMDS = _SP.WORKSHOP_MUTATING_CMDS
_KNOWN_BOOL_FLAGS = _SP.KNOWN_BOOL_FLAGS
_SPACE_VALUE_FLAGS = _SP.SPACE_VALUE_FLAGS
_READONLY_TOOL_NAMES = _SP.READONLY_TOOL_NAMES
_READONLY_TOOL_SUBCMDS = _SP.READONLY_TOOL_SUBCMDS
_MODE_RANK = _SP.MODE_RANK
_ACL_RANK = _SP.ACL_RANK
_HUMAN_CONTROL_RANK = _SP.HUMAN_CONTROL_RANK
_ROLE_RANK = _SP.ROLE_RANK
_PERM_STRICTNESS = _SP.PERM_STRICTNESS
detect_host_hint = _SP.detect_host_hint
infer_model_family = _SP.infer_model_family
compare_model_families = _SP.compare_model_families

SESSION_TTL_DAYS = 7
MAX_ROSTER_ENTRIES = 500
BADGE_KDF_ITERATIONS = 60_000
ADMIN_KDF_ITERATIONS = 200_000
ADMIN_MAX_FAILURES = 5
ADMIN_LOCKOUT_SECONDS = 60
DEFAULT_ADMIN_TTL_MIN = 30
MAX_ADMIN_TTL_MIN = 120

_DOMAIN_CONTROL_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_VOL_URI_RE = re.compile(r"^vol://([A-Za-z0-9_-]+)/([^/?#\s]+)(?:/.*)?$")
_SAFE_SCOPE_BAD_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\s]')


class IdentityError(ValueError):
    def __init__(self, code: str, message: str, *, recovery: Optional[List[str]] = None, extra: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.recovery = recovery
        self.extra = extra or {}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(raw: str) -> Optional[datetime]:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith("Z") else s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _pbkdf2_hex(secret: str, salt_hex: str, iterations: int) -> str:
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), bytes.fromhex(salt_hex), iterations).hex()


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _is_link(path: Path) -> bool:
    cm = _get_common_mod()
    if cm is not None and hasattr(cm, "is_link_or_junction"):
        return bool(cm.is_link_or_junction(path))
    return path.is_symlink()


def _identity_dir(ws_root: Path) -> Path:
    rt = ws_root / ".runtime"
    if rt.exists() and _is_link(rt):
        raise IdentityError("E_IDENTITY_SYMLINK", ".runtime 禁止符号链接")
    idir = rt / "identity"
    if idir.exists() and _is_link(idir):
        raise IdentityError("E_IDENTITY_SYMLINK", ".runtime/identity 禁止符号链接")
    return idir


def _read_json_safe(path: Path) -> Dict[str, Any]:
    if not path.is_file() or _is_link(path):
        return {}
    try:
        data = json.loads(path.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _read_json_strict(path: Path, *, err_code: str, label: str) -> Dict[str, Any]:
    if _is_link(path):
        raise IdentityError("E_IDENTITY_SYMLINK", f"{label} 禁止符号链接")
    if not path.exists():
        return {}
    if not path.is_file():
        raise IdentityError(err_code, f"{label} 须为普通文件，拒绝降级放行")
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IdentityError(err_code, f"{label} 损坏或无法解析，拒绝降级放行：{exc}") from exc
    if not isinstance(data, dict):
        raise IdentityError(err_code, f"{label} 顶层须为 JSON 对象，拒绝降级放行")
    return data


def _gw_cmd() -> str:
    return r".\gewu.cmd" if os.name == "nt" else "./gewu.command"


def _atomic_write_json(path: Path, payload: Mapping[str, Any], *, mode_bits: int = 0o600) -> None:
    if path.exists() and _is_link(path):
        raise IdentityError("E_IDENTITY_SYMLINK", f"拒绝写入符号链接：{path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gw-id-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            fp.flush()
            os.fsync(fp.fileno())
        try:
            os.chmod(tmp, mode_bits)
        except OSError:
            pass
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 5:
                    raise
                time.sleep(0.025 * (attempt + 1))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@contextmanager
def _locked_file(lock_file: Path, *, timeout_sec: float, timeout_err: bool = False) -> Iterator[None]:
    if lock_file.exists() and _is_link(lock_file):
        raise IdentityError("E_IDENTITY_SYMLINK", f"{lock_file.name} 禁止符号链接")
    with lock_file.open("a+b") as fp:
        if os.name == "nt":
            import msvcrt
            fp.seek(0, os.SEEK_END)
            if fp.tell() == 0:
                fp.write(b"0")
                fp.flush()
            locked = False
            for attempt in range(6):
                try:
                    fp.seek(0)
                    msvcrt.locking(fp.fileno(), msvcrt.LK_LOCK, 1)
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
                        fp.seek(0)
                        msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
        else:
            import fcntl
            cm_lck = _get_common_mod()
            if cm_lck is not None and hasattr(cm_lck, "acquire_posix_flock_bounded"):
                try:
                    cm_lck.acquire_posix_flock_bounded(fp.fileno(), timeout_sec=timeout_sec, lock_name=lock_file.name)
                except RuntimeError as exc:
                    if timeout_err:
                        raise IdentityError("E_IDENTITY_LOCK_TIMEOUT", str(exc)) from exc
                    raise
            else:
                fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


@contextmanager
def _identity_lock(ws_root: Path) -> Iterator[Path]:
    idir = _identity_dir(ws_root)
    idir.mkdir(parents=True, exist_ok=True)
    with _locked_file(idir / ".identity.lock", timeout_sec=10.0, timeout_err=True):
        yield idir


def _append_admin_audit(ws_root: Path, action: str, *, ok: bool, actor: str = "", session_id: str = "", grant_id: str = "", detail: str = "") -> None:
    idir = _identity_dir(ws_root)
    af, lck = idir / "admin-audit.jsonl", idir / ".audit.lock"
    if _is_link(af) or _is_link(lck):
        raise IdentityError("E_IDENTITY_SYMLINK", "审计日志 admin-audit.jsonl 或锁文件禁止符号链接")
    try:
        idir.mkdir(parents=True, exist_ok=True)
        if _is_link(af) or _is_link(lck):
            raise IdentityError("E_IDENTITY_SYMLINK", "审计日志 admin-audit.jsonl 或锁文件禁止符号链接")
        line = json.dumps({"ts": _utc_iso(), "action": action, "ok": ok, "actor": actor, "session_id": session_id, "grant_id": grant_id, "detail": detail}, ensure_ascii=False) + "\n"
        with _locked_file(lck, timeout_sec=5.0):
            with af.open("a", encoding="utf-8") as fp:
                fp.write(line)
                fp.flush()
            try:
                os.chmod(af, 0o600)
            except OSError:
                pass
    except OSError as exc:
        cm = _get_common_mod()
        err_s = str(cm.redact_host_paths(str(exc), ws_root=ws_root)) if (cm is not None and hasattr(cm, "redact_host_paths")) else "audit_io_error"
        try:
            sys.stderr.write(f"[gewu-audit-warn] admin-audit.jsonl write failed ({action}): {err_s}\n")
        except OSError:
            pass


def detect_session(env: Mapping[str, str]) -> Tuple[Optional[str], str, str]:
    for var, hint in SESSION_ENV_VARS:
        val = str(env.get(var) or "").strip()
        if val:
            return f"{var}:{val}", val, hint
    return None, "", ""


def _clean_client_slug(raw: str) -> str:
    s = re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9-]+", "-", str(raw or "").strip().lower())).strip("-")
    return s[:24].rstrip("-") if len(s) > 24 else s


def _clean_actor_token(raw: str) -> str:
    s = str(raw or "").strip()
    if not s or len(s) > 64 or any(ch in s for ch in ("]", "\r", "\n", "\x00")) or re.search(r"\s", s):
        return ""
    return s


def _is_generic_agent(actor: str) -> bool:
    return str(actor or "").strip().casefold() == DEFAULT_FALLBACK_ACTOR.casefold()


def _is_human_reserved_actor(actor: str) -> bool:
    return str(actor or "").strip().casefold() in HUMAN_ACTORS


def _admin_config(ws_root: Path) -> Dict[str, Any]:
    cfg = _read_json_strict(_identity_dir(ws_root) / "admin.json", err_code="E_ADMIN_CONFIG_CORRUPT", label="超管配置 admin.json")
    if cfg and not (cfg.get("verifier_hash") and cfg.get("salt")):
        raise IdentityError("E_ADMIN_CONFIG_CORRUPT", "超管配置 admin.json 缺少 verifier_hash 或 salt，拒绝降级放行")
    return cfg


def _space_gov_baseline(ws_root: Path) -> Dict[str, Any]:
    cm = _get_common_mod()
    if cm is not None and hasattr(cm, "read_space_governance"):
        try:
            return cm.read_space_governance(ws_root)
        except RuntimeError as exc:
            msg = str(exc)
            raise IdentityError(msg.split(":", 1)[0].strip() if (msg.startswith("E_") and ":" in msg) else "E_GOVERNANCE_CORRUPT", msg) from exc
    return {}


def _space_default_mount_mode(ws_root: Path) -> str:
    cm = _get_common_mod()
    if cm is not None and hasattr(cm, "resolve_space_default_mount_mode"):
        try:
            return str(cm.resolve_space_default_mount_mode(ws_root))
        except RuntimeError as exc:
            msg = str(exc)
            raise IdentityError(msg.split(":", 1)[0].strip() if (msg.startswith("E_") and ":" in msg) else "E_SPACE_MANIFEST_CORRUPT", msg) from exc
    return "rw"


def _resolve_effective_mount_mode(ws_root: Path, env: Mapping[str, str], cli_mm: Optional[str] = None) -> str:
    cm = _get_common_mod()
    if cm is not None and hasattr(cm, "resolve_effective_mount_mode"):
        try:
            return str(cm.resolve_effective_mount_mode(ws_root, env, cli_mm))
        except RuntimeError as exc:
            msg = str(exc)
            raise IdentityError(msg.split(":", 1)[0].strip() if (msg.startswith("E_") and ":" in msg) else "E_MOUNT_MODE_ESCALATION", msg) from exc
    space_dmm = _space_default_mount_mode(ws_root)
    raw_env = str(env.get("GEWU_MOUNT_MODE") or "").strip().lower()
    raw_cli = str(cli_mm or "").strip().lower()
    if space_dmm == "ro":
        if (raw_env and raw_env != "ro") or (raw_cli and raw_cli != "ro"):
            raise IdentityError("E_MOUNT_MODE_ESCALATION", "空间 SPACE.md 已强制只读挂载（default_mount_mode=ro），禁止覆盖提权为可写模式")
        return "ro"
    if raw_env == "ro":
        if raw_cli and raw_cli != "ro":
            raise IdentityError("E_MOUNT_MODE_ESCALATION", "环境已强制只读挂载（GEWU_MOUNT_MODE=ro），禁止覆盖提权为可写模式")
        return "ro"
    return raw_cli or raw_env or "rw"


def _sync_space_gov_if_present(ws_root: Path, updates: Mapping[str, Any]) -> None:
    cm = _get_common_mod()
    gp = ws_root / "GewuSpace/policies/governance.yaml"
    if cm is not None and hasattr(cm, "write_space_governance") and (gp.exists() or _is_link(gp)):
        try:
            cm.write_space_governance(ws_root, updates)
        except RuntimeError as exc:
            msg = str(exc)
            raise IdentityError(msg.split(":", 1)[0].strip() if (msg.startswith("E_") and ":" in msg) else "E_GOVERNANCE_SYNC_FAILED", msg) from exc


def _read_identity_config_strict(ws_root: Path) -> Dict[str, Any]:
    cfg = _read_json_strict(_identity_dir(ws_root) / "config.json", err_code="E_IDENTITY_CONFIG_CORRUPT", label="身份配置 config.json")
    if "human_control_level" in cfg:
        hcl_v = str(cfg.get("human_control_level") or "").strip().lower()
        if hcl_v not in VALID_HUMAN_CONTROL_LEVELS:
            raise IdentityError("E_IDENTITY_CONFIG_CORRUPT", f"身份配置 config.json 存在非法 human_control_level 值 {cfg.get('human_control_level')!r}")
        cfg["human_control_level"] = hcl_v
    if "domain_human_control_levels" in cfg:
        raw_dh = cfg.get("domain_human_control_levels")
        if not isinstance(raw_dh, dict):
            raise IdentityError("E_IDENTITY_CONFIG_CORRUPT", "身份配置 config.json 中 domain_human_control_levels 须为对象映射")
        clean_dh: Dict[str, str] = {}
        for dk, dv in raw_dh.items():
            dks, dvs = str(dk or "").strip(), str(dv or "").strip().lower()
            if not _DOMAIN_CONTROL_KEY_RE.fullmatch(dks):
                raise IdentityError("E_IDENTITY_CONFIG_CORRUPT", f"身份配置 config.json 含非法域标识 {dk!r}")
            if dvs not in VALID_HUMAN_CONTROL_LEVELS:
                raise IdentityError("E_IDENTITY_CONFIG_CORRUPT", f"身份配置 config.json 中 domain_human_control_levels.{dks} 非法值 {dv!r}")
            clean_dh[dks] = dvs
        cfg["domain_human_control_levels"] = clean_dh
    return cfg


def _iter_domain_headers(ws_root: Path) -> Iterator[Tuple[str, Set[str]]]:
    try:
        children = sorted(ws_root.iterdir())
    except OSError:
        return
    cm = _get_common_mod()
    skip = (set(cm.SKIP_SCAN_DIRS) if (cm is not None and hasattr(cm, "SKIP_SCAN_DIRS")) else set(_SP.SKIP_SCAN_DIRS)) | {"docs"}
    for child in children:
        if child.name.startswith((".", "_")) or child.name in skip or not child.is_dir() or _is_link(child):
            continue
        dmd = child / "DOMAIN.md"
        if not dmd.is_file() or _is_link(dmd):
            continue
        try:
            head = dmd.read_text("utf-8-sig")[:4096]
        except OSError:
            continue
        m_id = re.search(r'^\s*domain_id:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*(?:#.*)?$', head, re.M)
        m_al = re.search(r'^\s*cli_alias:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*(?:#.*)?$', head, re.M)
        did = m_id.group(1) if m_id else child.name
        yield did, {x.casefold() for x in (child.name, did, (m_al.group(1) if m_al else "")) if x}


def _resolve_canonical_domain_id(ws_root: Path, dom: str) -> str:
    s = str(dom or "").strip()
    if not s or s == "*":
        return "*"
    cf = s.casefold()
    for did, pair in _iter_domain_headers(ws_root):
        if cf in pair:
            return did
    return s


def _resolve_domain_names(ws_root: Path, dom: str) -> Set[str]:
    s = str(dom or "").strip()
    if not s or s == "*":
        return {"*"}
    cf = s.casefold()
    names: Set[str] = {cf}
    for _, pair in _iter_domain_headers(ws_root):
        if cf in pair:
            names.update(pair)
    return names


def _control_domain_names(ws_root: Path, domain_id: str, domain_alias: str = "") -> Set[str]:
    names: Set[str] = set()
    for cand in (domain_id, domain_alias):
        s = str(cand or "").strip()
        if not s:
            continue
        cf = s.casefold()
        if cf in ("gewuspace", "space"):
            names.update({"gewuspace", "space"})
        else:
            names.add(cf)
            names.update(_resolve_domain_names(ws_root, s))
    return names


def _normalize_control_domain(ws_root: Path, domain: str) -> str:
    s = str(domain or "").strip()
    if not s or s == "*":
        raise IdentityError("E_INVALID_CONTROL_DOMAIN", f"非法业务域标识 '{domain}'（全局管控请省略 --domain，业务域级请传入具体域名或别名如 GewuProduct / product / GewuSpace）")
    if s.casefold() in ("gewuspace", "space"):
        return "GewuSpace"
    canon = _resolve_canonical_domain_id(ws_root, s)
    if not _DOMAIN_CONTROL_KEY_RE.fullmatch(canon):
        raise IdentityError("E_INVALID_CONTROL_DOMAIN", f"非法业务域标识 '{domain}'（须为字母开头的字母/数字/连字符/下划线标识）")
    return canon


def _lookup_domain_hcl_in_map(ws_root: Path, dom_map: Mapping[str, Any], dom_names: Set[str]) -> str:
    best, best_rk = "", -1
    for k, v in (dom_map or {}).items():
        ks, vs = str(k or "").strip(), str(v or "").strip().lower()
        if ks and vs in VALID_HUMAN_CONTROL_LEVELS and (_control_domain_names(ws_root, ks) & dom_names):
            rk = _HUMAN_CONTROL_RANK[vs]
            if rk > best_rk:
                best, best_rk = vs, rk
    return best


def resolve_human_control_level(ws_root: Path, env: Mapping[str, str], *, domain_id: str = "", domain_alias: str = "") -> Tuple[str, str]:
    cfg = _read_identity_config_strict(ws_root)
    gov = _space_gov_baseline(ws_root)
    dom_names = _control_domain_names(ws_root, domain_id, domain_alias) if (domain_id or domain_alias) else set()

    def _source_eff(src_map: Mapping[str, Any], g_tag: str, d_tag: str) -> Optional[Tuple[str, str]]:
        if dom_names and isinstance(src_map.get("domain_human_control_levels"), Mapping):
            hit = _lookup_domain_hcl_in_map(ws_root, src_map["domain_human_control_levels"], dom_names)
            if hit:
                return hit, d_tag
        gv = str(src_map.get("human_control_level") or "").strip().lower()
        return (gv, g_tag) if gv in VALID_HUMAN_CONTROL_LEVELS else None

    gov_eff = _source_eff(gov, "governance", "domain_governance")
    cfg_eff = _source_eff(cfg, "config", "domain_config")
    if gov_eff and cfg_eff:
        if _HUMAN_CONTROL_RANK[gov_eff[0]] != _HUMAN_CONTROL_RANK[cfg_eff[0]]:
            base_lvl, base_src = gov_eff if _HUMAN_CONTROL_RANK[gov_eff[0]] > _HUMAN_CONTROL_RANK[cfg_eff[0]] else cfg_eff
        else:
            base_lvl, base_src = gov_eff if (gov_eff[1].startswith("domain_") and not cfg_eff[1].startswith("domain_")) else cfg_eff
    else:
        base_lvl, base_src = cfg_eff or gov_eff or (DEFAULT_HUMAN_CONTROL_LEVEL, "default")
    eh = str(env.get("GEWU_HUMAN_CONTROL_LEVEL") or "").strip().lower()
    if eh in VALID_HUMAN_CONTROL_LEVELS and _HUMAN_CONTROL_RANK[eh] >= _HUMAN_CONTROL_RANK[base_lvl]:
        return eh, ("env" if (eh != base_lvl or base_src == "default") else base_src)
    return base_lvl, base_src


def resolve_all_domain_human_control_levels(ws_root: Path, env: Mapping[str, str]) -> Dict[str, str]:
    cfg, gov = _read_identity_config_strict(ws_root), _space_gov_baseline(ws_root)
    keys: Set[str] = set()
    for src in (gov, cfg):
        dmap = src.get("domain_human_control_levels")
        if isinstance(dmap, Mapping):
            for dk in dmap.keys():
                keys.add(_normalize_control_domain(ws_root, str(dk)))
    return {canon: resolve_human_control_level(ws_root, env, domain_id=canon)[0] for canon in sorted(keys)}


def _is_human_control_downgrade(ws_root: Path, *, level: str, domain: str = "") -> bool:
    lv, dom_s = str(level or "").strip().lower(), str(domain or "").strip()
    if dom_s:
        canon = _normalize_control_domain(ws_root, dom_s)
        before_lvl, _ = resolve_human_control_level(ws_root, {}, domain_id=canon, domain_alias=dom_s)
        after_lvl = resolve_human_control_level(ws_root, {})[0] if lv == "inherit" else lv
        return _HUMAN_CONTROL_RANK.get(after_lvl, 0) < _HUMAN_CONTROL_RANK.get(before_lvl, 0)
    return _HUMAN_CONTROL_RANK.get(lv, 0) < _HUMAN_CONTROL_RANK.get(resolve_human_control_level(ws_root, {})[0], 0)


def resolve_mode(ws_root: Path, env: Mapping[str, str]) -> Tuple[str, str]:
    cm = str(_read_identity_config_strict(ws_root).get("mode") or "").strip().lower()
    gov_m = str(_space_gov_baseline(ws_root).get("identity_mode") or "").strip().lower()
    if cm in VALID_MODES and gov_m in VALID_MODES:
        base_m, base_src = (gov_m, "governance") if _MODE_RANK[gov_m] > _MODE_RANK[cm] else (cm, "config")
    elif cm in VALID_MODES:
        base_m, base_src = cm, "config"
    elif gov_m in VALID_MODES:
        base_m, base_src = gov_m, "governance"
    else:
        base_m, base_src = DEFAULT_MODE, "default"
    em = str(env.get("GEWU_IDENTITY_MODE") or "").strip().lower()
    if em in VALID_MODES and _MODE_RANK[em] >= _MODE_RANK[base_m]:
        return em, ("env" if (em != base_m or base_src == "default") else base_src)
    return base_m, base_src


def is_badge_required(ws_root: Path, env: Mapping[str, str]) -> bool:
    cfg = _read_identity_config_strict(ws_root)
    if cfg.get("require_badge") is True or _space_gov_baseline(ws_root).get("require_badge") is True or bool(_admin_config(ws_root).get("enforce_badge", False)):
        return True
    return str(env.get("GEWU_REQUIRE_BADGE") or "").strip().lower() in ("1", "true", "on", "yes")


def _is_agent_caller(ws_root: Path, env: Mapping[str, str], *, sess_rec: Optional[Mapping[str, Any]] = None) -> bool:
    srec = sess_rec if sess_rec is not None else lookup_session_record(ws_root, env, touch=False)
    env_ac = str(env.get("GEWU_ACTOR") or "").strip()
    skey, _, shint = detect_session(env)
    return bool((srec is not None) or (bool(env_ac) and not _is_human_reserved_actor(env_ac)) or (bool(skey) and shint != "custom") or bool(detect_host_hint(env)))


def set_mode(
    ws_root: Path,
    mode: Optional[str] = None,
    *,
    require_badge: Optional[bool] = None,
    human_control_level: Optional[str] = None,
    control_domain: Optional[str] = None,
    by: str = "User",
) -> Dict[str, Any]:
    if control_domain is not None and str(control_domain).strip() and human_control_level is None:
        raise IdentityError("E_INVALID_FLAG_VALUE", "--domain 须与 --human-control-level 配合使用")
    with _identity_lock(ws_root) as idir:
        eff_cur_m, _ = resolve_mode(ws_root, {})
        eff_cur_rb = is_badge_required(ws_root, {})
        eff_cur_hcl, _ = resolve_human_control_level(ws_root, {})
        cur_cfg, cur_gov = _read_identity_config_strict(ws_root), _space_gov_baseline(ws_root)
        dom_hcl_map: Dict[str, str] = {}
        for src in (cur_gov, cur_cfg):
            dmap = src.get("domain_human_control_levels")
            if isinstance(dmap, Mapping):
                for dk, dv in dmap.items():
                    canon_k, dvs = _normalize_control_domain(ws_root, str(dk)), str(dv or "").strip().lower()
                    if dvs in VALID_HUMAN_CONTROL_LEVELS and (canon_k not in dom_hcl_map or _HUMAN_CONTROL_RANK[dvs] > _HUMAN_CONTROL_RANK[dom_hcl_map[canon_k]]):
                        dom_hcl_map[canon_k] = dvs
        if mode is not None:
            m = str(mode).strip().lower()
            if m not in VALID_MODES:
                raise IdentityError("E_INVALID_IDENTITY_MODE", f"非法身份模式 '{mode}'（可选：enforce | remind | auto）", recovery=["identity-mode", "--set", "enforce"])
        else:
            m = eff_cur_m if eff_cur_m in VALID_MODES else DEFAULT_MODE
        rb = eff_cur_rb if require_badge is None else bool(require_badge)
        hcl_global = eff_cur_hcl
        gov_patch: Dict[str, Any] = {}
        if mode is not None:
            gov_patch["identity_mode"] = m
        if require_badge is not None:
            gov_patch["require_badge"] = bool(rb)
        if human_control_level is not None:
            hv = str(human_control_level).strip().lower()
            if control_domain is not None and str(control_domain).strip():
                canon_dom = _normalize_control_domain(ws_root, control_domain)
                match_names = _control_domain_names(ws_root, canon_dom, control_domain)
                raw_gov_doms = cur_gov.get("domain_human_control_levels") if isinstance(cur_gov.get("domain_human_control_levels"), Mapping) else {}
                gov_dom_upd: Dict[str, Any] = {str(gk): "inherit" for gk in raw_gov_doms.keys() if (_control_domain_names(ws_root, str(gk)) & match_names) and str(gk) != canon_dom}
                for ck in [ck for ck in dom_hcl_map.keys() if _control_domain_names(ws_root, ck) & match_names]:
                    dom_hcl_map.pop(ck, None)
                if hv == "inherit":
                    gov_dom_upd[canon_dom] = "inherit"
                elif hv in VALID_HUMAN_CONTROL_LEVELS:
                    dom_hcl_map[canon_dom] = hv
                    gov_dom_upd[canon_dom] = hv
                else:
                    raise IdentityError("E_INVALID_HUMAN_CONTROL_LEVEL", f"非法权限管控等级 '{human_control_level}'（域级可选：delegated | human_only | inherit）", recovery=["space", "governance", "--help"])
                gov_patch["domain_human_control_levels"] = gov_dom_upd
            else:
                if hv == "inherit":
                    raise IdentityError("E_INVALID_FLAG_VALUE", "--human-control-level inherit 仅可用于业务域级覆盖，请同时传入 --domain <业务域>", recovery=["space", "governance", "--help"])
                if hv not in VALID_HUMAN_CONTROL_LEVELS:
                    raise IdentityError("E_INVALID_HUMAN_CONTROL_LEVEL", f"非法权限管控等级 '{human_control_level}'（全局可选：delegated | human_only）", recovery=["space", "governance", "--help"])
                hcl_global = hv
                gov_patch["human_control_level"] = hcl_global
        now = _utc_iso()
        actor_by = _clean_actor_token(by) or "User"
        _atomic_write_json(idir / "config.json", {
            "schema": "gewu.agent-identity-config/1", "mode": m, "require_badge": bool(rb),
            "human_control_level": hcl_global, "domain_human_control_levels": dict(sorted(dom_hcl_map.items())),
            "updated_at": now, "updated_by": actor_by,
        }, mode_bits=0o644)
        if require_badge is False:
            acfg = _admin_config(ws_root)
            if acfg and acfg.get("enforce_badge"):
                acfg["enforce_badge"] = False
                acfg["updated_at"] = now
                _atomic_write_json(idir / "admin.json", acfg, mode_bits=0o600)
        if gov_patch:
            _sync_space_gov_if_present(ws_root, gov_patch)
    eff_hcl, _ = resolve_human_control_level(ws_root, {})
    return {
        "schema": "gewu.agent-identity-config/1", "ok": True, "action": "identity-mode", "mode": m,
        "require_badge": is_badge_required(ws_root, {}), "human_control_level": eff_hcl,
        "human_control_level_description": HUMAN_CONTROL_DESCRIPTIONS[eff_hcl],
        "domain_human_control_levels": resolve_all_domain_human_control_levels(ws_root, {}),
        "description": MODE_DESCRIPTIONS[m], "available_modes": MODE_DESCRIPTIONS,
        "available_human_control_levels": HUMAN_CONTROL_DESCRIPTIONS,
        "config_path": ".runtime/identity/config.json", "updated_at": now, "updated_by": actor_by,
    }


def _load_store_unlocked(idir: Path) -> Dict[str, Any]:
    raw = _read_json_safe(idir / "sessions.json")
    return {
        "schema": "gewu.agent-identity-sessions/1",
        "cursor": int(raw.get("cursor") or 0) if str(raw.get("cursor") or "0").isdigit() else 0,
        "sessions": dict(raw.get("sessions") or {}) if isinstance(raw.get("sessions"), dict) else {},
        "roster": dict(raw.get("roster") or {}) if isinstance(raw.get("roster"), dict) else {},
        "admin_grants": dict(raw.get("admin_grants") or {}) if isinstance(raw.get("admin_grants"), dict) else {},
    }


def _prune_sessions(store: Dict[str, Any], now: datetime) -> bool:
    cutoff = now - timedelta(days=SESSION_TTL_DAYS)
    sessions = store.get("sessions") or {}
    expired = [k for k, rec in sessions.items() if not isinstance(rec, dict) or ((_parse_iso(str(rec.get("last_seen_at") or rec.get("checked_in_at") or "")) or now) < cutoff)]
    for k in expired:
        sessions.pop(k, None)
    grants = store.get("admin_grants") or {}
    exp_grants = []
    for gid, gr in grants.items():
        if not isinstance(gr, dict):
            exp_grants.append(gid)
            continue
        ndt, ets = _parse_iso(str(gr.get("dispatch_nonce_expires_at") or "")), _parse_iso(str(gr.get("expires_at") or ""))
        if gr.get("dispatch_nonce_sha256") and not gr.get("revoked_at") and gr.get("consumed_at") and ndt and ndt > now and ets and ets > now:
            continue
        if ets is None or ets <= now or gr.get("revoked"):
            exp_grants.append(gid)
    for gid in exp_grants:
        grants.pop(gid, None)
    roster = store.get("roster") or {}
    if len(roster) > MAX_ROSTER_ENTRIES:
        ordered = sorted(roster.items(), key=lambda kv: str((kv[1] or {}).get("last_seen_at") or (kv[1] or {}).get("checked_in_at") or ""))
        for rk, _ in ordered[: len(roster) - MAX_ROSTER_ENTRIES]:
            roster.pop(rk, None)
    return bool(expired or exp_grants)


def _allocate_codename(store: Dict[str, Any], client_slug: str) -> Tuple[str, int]:
    sessions, roster = store.get("sessions") or {}, store.get("roster") or {}
    active_codenames = {str(rec.get("codename") or "").casefold() for rec in sessions.values() if isinstance(rec, dict) and rec.get("codename")}
    used_actors = {str(k).casefold() for k in roster.keys()} | {str(rec.get("actor") or "").casefold() for rec in sessions.values() if isinstance(rec, dict)}
    pool_len = len(CODENAME_POOL)
    start = int(store.get("cursor") or 0) % pool_len
    for round_idx in range(100):
        suffix = "" if round_idx == 0 else str(round_idx + 1)
        for offset in range(pool_len):
            idx = (start + offset) % pool_len
            base = f"{CODENAME_POOL[idx]}{suffix}"
            if base.casefold() not in active_codenames and f"{base}-{client_slug}".casefold() not in used_actors:
                return base, (idx + 1) % pool_len
    for _ in range(64):
        cand_base = f"Nova{os.urandom(2).hex()}"
        if cand_base.casefold() not in active_codenames and f"{cand_base}-{client_slug}".casefold() not in used_actors:
            return cand_base, (start + 1) % pool_len
    return f"Nova{os.urandom(4).hex()}", (start + 1) % pool_len


def _issue_badge_fields() -> Tuple[str, Dict[str, Any]]:
    tok, salt = "gwt_" + secrets.token_hex(16), secrets.token_hex(16)
    return tok, {
        "badge_kdf": "pbkdf2_hmac_sha256", "badge_iterations": BADGE_KDF_ITERATIONS,
        "badge_salt": salt, "badge_hash": _pbkdf2_hex(tok, salt, BADGE_KDF_ITERATIONS), "badge_prefix": tok[:8],
    }


def _verify_badge_token(rec: Mapping[str, Any], candidate_token: str) -> bool:
    tok, salt, bhash = str(candidate_token or "").strip(), str(rec.get("badge_salt") or "").strip(), str(rec.get("badge_hash") or "").strip()
    try:
        iters = int(rec.get("badge_iterations") or BADGE_KDF_ITERATIONS)
        if not tok or not salt or not bhash or iters < 1 or iters > 1_000_000:
            return False
        return hmac.compare_digest(_pbkdf2_hex(tok, salt, iters), bhash)
    except (TypeError, ValueError):
        return False


def _match_active_grant(grants: Any, skey: Optional[str], tok_h: str, now: datetime) -> Tuple[str, Optional[Dict[str, Any]]]:
    if not isinstance(grants, dict):
        return "", None
    for gid, gr in grants.items():
        if not isinstance(gr, dict) or gr.get("revoked"):
            continue
        ets = _parse_iso(str(gr.get("expires_at") or ""))
        if ets is None or ets <= now:
            continue
        if tok_h and gr.get("token_sha256") and hmac.compare_digest(str(gr["token_sha256"]), tok_h):
            return str(gid), dict(gr)
        if not tok_h and skey and gr.get("session_key") and str(gr["session_key"]) == skey:
            return str(gid), dict(gr)
    return "", None


def _verify_active_admin_grant_unlocked(idir: Path, ws_root: Path, env: Mapping[str, str], *, explicit_admin_token: str = "", consume_once: bool = False) -> Optional[Dict[str, Any]]:
    if not _admin_config(ws_root):
        return None
    skey, _, _ = detect_session(env)
    tok = str(explicit_admin_token or env.get("GEWU_ADMIN_TOKEN") or "").strip()
    now = _utc_now()
    st = _load_store_unlocked(idir)
    matched_gid, matched_gr = _match_active_grant(st.get("admin_grants"), skey, (_sha256_hex(tok) if tok else ""), now)
    if matched_gr is None:
        return None
    if consume_once and matched_gr.get("once"):
        g_cur = st["admin_grants"].get(matched_gid)
        ets_cur = _parse_iso(str((g_cur or {}).get("expires_at") or ""))
        if not isinstance(g_cur, dict) or g_cur.get("revoked") or ets_cur is None or ets_cur <= now:
            return None
        d_nonce = "gwn_" + secrets.token_hex(16)
        g_cur["revoked"] = True
        g_cur["consumed_at"] = _utc_iso(now)
        g_cur.pop("revoked_at", None)
        g_cur["dispatch_nonce_sha256"] = _sha256_hex(d_nonce)
        g_cur["dispatch_nonce_expires_at"] = _utc_iso(min(now + timedelta(seconds=120), ets_cur))
        _atomic_write_json(idir / "sessions.json", st)
        matched_gr = {**dict(g_cur), "dispatch_nonce": d_nonce}
    return {"grant_id": matched_gid, **matched_gr}


def verify_active_admin_grant(ws_root: Path, env: Mapping[str, str], *, explicit_admin_token: str = "", consume_once: bool = False) -> Optional[Dict[str, Any]]:
    if not _admin_config(ws_root):
        return None
    skey, _, _ = detect_session(env)
    tok = str(explicit_admin_token or env.get("GEWU_ADMIN_TOKEN") or "").strip()
    raw = _read_json_safe(_identity_dir(ws_root) / "sessions.json")
    matched_gid, matched_gr = _match_active_grant(raw.get("admin_grants"), skey, (_sha256_hex(tok) if tok else ""), _utc_now())
    if matched_gr is None:
        return None
    if consume_once and matched_gr.get("once"):
        try:
            with _identity_lock(ws_root) as ldir:
                return _verify_active_admin_grant_unlocked(ldir, ws_root, env, explicit_admin_token=explicit_admin_token, consume_once=True)
        except (OSError, IdentityError):
            return None
    return {"grant_id": matched_gid, **matched_gr}


def lookup_session_record(ws_root: Path, env: Mapping[str, str], *, touch: bool = False) -> Optional[Dict[str, Any]]:
    skey, _, _ = detect_session(env)
    if not skey:
        return None
    sessions = _read_json_safe(_identity_dir(ws_root) / "sessions.json").get("sessions")
    rec = sessions.get(skey) if isinstance(sessions, dict) else None
    if not isinstance(rec, dict) or not rec.get("actor"):
        return None
    now = _utc_now()
    last_dt = _parse_iso(str(rec.get("last_seen_at") or rec.get("checked_in_at") or ""))
    if last_dt is not None and last_dt < (now - timedelta(days=SESSION_TTL_DAYS)):
        return None
    if touch and (last_dt is None or (now - last_dt) > timedelta(minutes=5)):
        try:
            with _identity_lock(ws_root) as locked_dir:
                st = _load_store_unlocked(locked_dir)
                cur = st["sessions"].get(skey)
                if isinstance(cur, dict) and cur.get("actor"):
                    now_s = _utc_iso(now)
                    cur["last_seen_at"] = now_s
                    if isinstance(st["roster"].get(cur["actor"]), dict):
                        st["roster"][cur["actor"]]["last_seen_at"] = now_s
                    _atomic_write_json(locked_dir / "sessions.json", st)
                    return dict(cur)
        except OSError:
            pass
    return dict(rec)


def _public_roster_entry(rec: Mapping[str, Any], *, redact_session_id: bool = False) -> Dict[str, Any]:
    skip = {"badge_salt", "badge_hash", "badge_iterations", "badge_kdf", "session_key"}
    if redact_session_id:
        skip.add("session_id")
    out = {k: v for k, v in rec.items() if k not in skip}
    if "model_family" not in out:
        out["model_family"] = infer_model_family(str(rec.get("model") or ""), str(rec.get("client") or ""))
    out["session_bound"] = bool(rec.get("session_key"))
    return out


def evaluate_blind_diversity(
    ws_root: Path,
    author: str = "",
    reviewer: str = "",
    *,
    author_actor: str = "",
    reviewer_actor: str = "",
) -> Dict[str, Any]:
    roster = _read_json_safe(_identity_dir(ws_root) / "sessions.json").get("roster")
    rmap = roster if isinstance(roster, dict) else {}
    a_clean = str(author or author_actor or "").strip()
    r_clean = str(reviewer or reviewer_actor or "").strip()
    a_rec = rmap.get(a_clean) if isinstance(rmap.get(a_clean), dict) else {}
    r_rec = rmap.get(r_clean) if isinstance(rmap.get(r_clean), dict) else {}
    a_fam = str(a_rec.get("model_family") or infer_model_family(str(a_rec.get("model") or ""), str(a_rec.get("client") or "")))
    r_fam = str(r_rec.get("model_family") or infer_model_family(str(r_rec.get("model") or ""), str(r_rec.get("client") or "")))
    div = compare_model_families(a_fam, r_fam)
    return {
        "author": a_clean,
        "author_actor": a_clean,
        "author_model": str(a_rec.get("model") or ""),
        "author_family": a_fam,
        "author_model_family": a_fam,
        "reviewer": r_clean,
        "reviewer_actor": r_clean,
        "reviewer_model": str(r_rec.get("model") or ""),
        "reviewer_family": r_fam,
        "reviewer_model_family": r_fam,
        "diversity": div,
        "blind_diversity": div,
        "independent_actor": bool(a_clean and r_clean and a_clean != r_clean),
    }


def build_identity_notice(mode: str, host_hint: str, session_detected: bool, *, concise: bool = False) -> Dict[str, Any]:
    gw = _gw_cmd()
    cmd = f"{gw} checkin --client {host_hint or CLIENT_RANGE_HINT} --model <模型短名>"
    msg = (
        "当前工作区处于 enforce 模式，请先执行 checkin 领取执勤代号，或携带已登记 --actor <代号>"
        if (concise and mode == "enforce")
        else (
            "当前工作区处于 enforce 模式，请先从下方客户端名单选择一项领取执勤代号与工牌令牌（示例：Nova-antigravity），或携带已有代号与工牌"
            if mode == "enforce"
            else "当前尚未登记执勤代号，本次操作默认以 Agent 入账；建议执行 checkin 领取专属代号或传 --actor <代号>"
        )
    )
    base: Dict[str, Any] = {"mode": mode, "status": "UNIDENTIFIED", "message": msg, "host_hint": host_hint, "session_detected": session_detected, "checkin_command": cmd}
    if not concise:
        base["client_choices"] = list(CLIENT_CHOICES)
        base["custom_example"] = f"{gw} checkin --client custom --custom-client <名称> --model <模型短名>"
    return base


def _validate_bind_scope_token(raw_scope: str) -> str:
    s = str(raw_scope or "").strip()
    if not s:
        return ""
    if s == "*" or len(s) > 80 or s[0] in (".", "_") or ".." in s or _SAFE_SCOPE_BAD_RE.search(s):
        raise IdentityError("E_INVALID_SCOPE_ID", f"非法绑定作用域 '{raw_scope}'（禁止通配符、空白或路径穿越字符）")
    return s


def _parse_scope_allowlist(raw: Any) -> List[str]:
    if not raw:
        return []
    tokens = [raw] if isinstance(raw, str) else list(raw)
    out: List[str] = []
    for item in tokens:
        for part in str(item or "").split(","):
            ps = part.strip()
            if not ps:
                continue
            if "/" in ps:
                segs = ps.split("/")
                if len(segs) != 2 or segs[0] != "default" or not segs[1]:
                    raise IdentityError("E_INVALID_SCOPE_ID", f"非法白名单作用域 '{ps}'（仅允许 '<scope>' 或单例域 'default/<package>'）")
                val = f"default/{_validate_bind_scope_token(segs[1])}"
            else:
                val = _validate_bind_scope_token(ps)
            if val and val not in out:
                out.append(val)
    return out


def _has_writer_in_lineage(roster: Mapping[str, Any], rec: Optional[Mapping[str, Any]]) -> bool:
    seen: Set[str] = set()
    cur = rec
    while isinstance(cur, Mapping):
        pa = str(cur.get("parent_actor") or "").strip()
        if not pa or pa in seen:
            break
        seen.add(pa)
        prec = roster.get(pa)
        if not isinstance(prec, Mapping):
            break
        if str(prec.get("role") or "main").strip().lower() in ("main", "worker"):
            return True
        cur = prec
    return False


def _enforce_monotonic_parent_delegation(
    parent_actor: str,
    parent_rec: Mapping[str, Any],
    child_role: str,
    requested_allowlist: List[str],
    clean_bind_scope: str,
) -> List[str]:
    p_role = str(parent_rec.get("role") or "main").strip().lower()
    if _ROLE_RANK.get(child_role, 99) > _ROLE_RANK.get(p_role, 0):
        raise IdentityError(
            "E_PRIVILEGE_ESCALATION_FORBIDDEN",
            f"子代理权限单调性违规：子角色 '{child_role}' 高于父代理 '{parent_actor}' 的角色 '{p_role}'（Perm(child) <= Perm(parent)）",
            recovery=["checkin", "--help"],
        )
    p_allow = [str(x) for x in (parent_rec.get("scope_allowlist") or []) if str(x).strip()]
    p_bound = [str(x) for x in (parent_rec.get("bound_scopes") or []) if str(x).strip()]
    p_ceiling: Optional[Set[str]] = set(p_allow) if p_allow else (set(p_bound) if p_bound else None)
    eff_allow = list(requested_allowlist)
    if clean_bind_scope and eff_allow and clean_bind_scope not in eff_allow:
        eff_allow.append(clean_bind_scope)
    if p_ceiling is not None:
        norm_allow: List[str] = []
        for tok in eff_allow:
            if tok not in p_ceiling and f"default/{tok}" in p_ceiling:
                norm_allow.append(f"default/{tok}")
            else:
                norm_allow.append(tok)
        eff_allow = list(dict.fromkeys(norm_allow))
        checked = set(eff_allow) | ({clean_bind_scope} if clean_bind_scope else set())
        escaped = sorted(
            c for c in checked
            if c not in p_ceiling and not (c.startswith("default/") and "default" in p_ceiling)
        )
        if escaped:
            raise IdentityError(
                "E_PRIVILEGE_ESCALATION_FORBIDDEN",
                f"子代理作用域单调性违规：请求作用域 {escaped} 越出父代理 '{parent_actor}' 授权范围 {sorted(p_ceiling)}",
                recovery=["checkin", "--help"],
            )
        if not eff_allow:
            eff_allow = sorted(p_ceiling)
    return eff_allow


def _is_scope_owned_by_other(ws_root: Path, env: Mapping[str, str], scope_id: str, actor: str, acl: Mapping[str, Any], roster: Mapping[str, Any]) -> bool:
    bindings = acl.get("scope_bindings") if isinstance(acl.get("scope_bindings"), dict) else {}
    for bkey, ent in bindings.items():
        if isinstance(ent, dict) and "::" in str(bkey) and str(bkey).split("::", 1)[1] == scope_id:
            owner = str(ent.get("owner") or "").strip()
            if owner and owner != actor and actor not in [str(w) for w in (ent.get("writers") or [])]:
                return True
    for o_actor, o_rec in (roster or {}).items():
        if o_actor != actor and isinstance(o_rec, dict) and scope_id in (o_rec.get("bound_scopes") or []):
            return True
    cm = _get_common_mod()
    cfg_vb = cm.resolve_volumes_root(ws_root, env) if (cm is not None and hasattr(cm, "resolve_volumes_root")) else (ws_root / "volumes")
    vbases: List[Path] = [cfg_vb, ws_root / "volumes"]
    emap = str(env.get("GEWU_VOLUME_MAP") or "").strip()
    if emap:
        try:
            mp = json.loads(emap)
            if isinstance(mp, dict):
                vbases.extend(Path(v).resolve() for v in mp.values() if isinstance(v, str) and v.strip())
        except (OSError, json.JSONDecodeError):
            pass
    seen_vb: Set[str] = set()
    for vb in vbases:
        vb_key = str(vb)
        if vb_key in seen_vb or not vb.is_dir() or _is_link(vb):
            continue
        seen_vb.add(vb_key)
        try:
            dom_vols = sorted(vb.iterdir())
        except OSError:
            continue
        for dvol in dom_vols:
            if not dvol.is_dir() or _is_link(dvol) or not dvol.name.endswith("-data"):
                continue
            sc_dir = dvol / scope_id
            if not sc_dir.is_dir() or _is_link(sc_dir):
                continue
            dom_id = dvol.name[:-5]
            b_dom, b_wild = bindings.get(f"{dom_id}::{scope_id}"), bindings.get(f"*::{scope_id}")
            if any(isinstance(b, dict) and (b.get("owner") == actor or actor in (b.get("writers") or [])) for b in (b_dom, b_wild)):
                continue
            disk_creator = str(_read_json_safe(sc_dir / "90-system/scope.json").get("created_by") or "").strip()
            if disk_creator and not _is_generic_agent(disk_creator) and disk_creator != actor:
                return True
            try:
                if not disk_creator and any(p for p in sc_dir.iterdir() if not p.name.startswith(".")):
                    return True
            except OSError:
                return True
    return False


def checkin(
    ws_root: Path,
    env: Mapping[str, str],
    *,
    client: str = "",
    custom_client: str = "",
    model: str = "",
    role: str = "",
    resume: str = "",
    badge: str = "",
    bind_scope: str = "",
    parent_actor: str = "",
    scope_allowlist: Any = None,
    force_new: bool = False,
    rotate_badge: bool = False,
    subagent: bool = False,
) -> Dict[str, Any]:
    skey, sid, _ = detect_session(env)
    host_hint = detect_host_hint(env)
    norm_role = str(role or "main").strip().lower()
    if norm_role not in VALID_ROLES:
        raise IdentityError("E_INVALID_ROLE", f"非法角色 '{role}'（可选：main | reviewer | worker | planner）", recovery=["checkin", "--client", host_hint or "opencode", "--role", "main"])
    model_s = str(model or "").strip()[:64]
    clean_bind_scope = _validate_bind_scope_token(bind_scope) if str(bind_scope or "").strip() else ""
    req_allowlist = _parse_scope_allowlist(scope_allowlist)
    explicit_parent = _clean_actor_token(parent_actor) if str(parent_actor or "").strip() else ""
    if str(parent_actor or "").strip() and not explicit_parent:
        raise IdentityError("E_INVALID_PARENT_ACTOR", f"非法父代理代号 '{parent_actor}'", recovery=["whoami", "--roster"])
    req_badge = is_badge_required(ws_root, env)
    eff_badge = str(badge or env.get("GEWU_BADGE") or "").strip()
    admin_gr = verify_active_admin_grant(ws_root, env)
    now = _utc_now()
    now_s = _utc_iso(now)

    if resume:
        resumed_actor = _clean_actor_token(resume)
        if not resumed_actor or _is_generic_agent(resumed_actor) or _is_human_reserved_actor(resumed_actor):
            raise IdentityError("E_INVALID_RESUME_ACTOR", f"无效的续班代号 '{resume}'（禁止为空、含空白、泛指 Agent 或保留人类身份）", recovery=["whoami", "--roster"])
        issued_tok = ""
        try:
            with _identity_lock(ws_root) as idir:
                st = _load_store_unlocked(idir)
                _prune_sessions(st, now)
                prev = st["roster"].get(resumed_actor) if isinstance(st["roster"].get(resumed_actor), dict) else None
                if prev is None:
                    raise IdentityError("E_UNKNOWN_RESUME_ACTOR", f"续班代号 '{resumed_actor}' 未在执勤花名册登记，禁止凭空接管未注册身份", recovery=["whoami", "--roster"])
                used_admin = False
                prev_skey = str(prev.get("session_key") or "")
                sess_ok = bool(skey and prev_skey and skey == prev_skey)
                if ((prev_skey and not sess_ok) or (req_badge and not sess_ok)) and not _verify_badge_token(prev, eff_badge):
                    if admin_gr is None:
                        raise IdentityError("E_ACTOR_SPOOF_BLOCKED", f"代号 '{resumed_actor}' 已绑定活跃会话或工作区已启用工牌强校验：跨会话接班须传入匹配的 --badge <工牌令牌>", recovery=["checkin", "--client", host_hint or "opencode"])
                    used_admin = True
                prev_role = str(prev.get("role") or "main").strip().lower()
                eff_role = norm_role if role else prev_role
                if role and _ROLE_RANK.get(eff_role, 0) > _ROLE_RANK.get(prev_role, 0):
                    if admin_gr is None:
                        raise IdentityError("E_ROLE_ESCALATION_FORBIDDEN", f"续班禁止将代号 '{resumed_actor}' 的角色由 {prev_role} 提权为 {eff_role}", recovery=["whoami"])
                    used_admin = True
                cur_sess_r = st["sessions"].get(skey) if skey else None
                if isinstance(cur_sess_r, dict) and cur_sess_r.get("actor") and cur_sess_r.get("actor") != resumed_actor and not _verify_badge_token(prev, eff_badge):
                    cur_sr_role = str(cur_sess_r.get("role") or "main").strip().lower()
                    if _ROLE_RANK.get(eff_role, 99) > _ROLE_RANK.get(cur_sr_role, 0):
                        if admin_gr is None:
                            raise IdentityError("E_PRIVILEGE_ESCALATION_FORBIDDEN", f"当前低权限会话（role={cur_sr_role}）禁止无工牌续班接管高权限身份 '{resumed_actor}'（role={eff_role}）", recovery=["whoami"])
                        used_admin = True
                prev_allow = [str(x) for x in (prev.get("scope_allowlist") or []) if str(x).strip()]
                if prev_allow:
                    prev_allow_set = set(prev_allow)
                    norm_req_al = [f"default/{t}" if (t not in prev_allow_set and f"default/{t}" in prev_allow_set) else t for t in req_allowlist]
                    bad_bind = bool(clean_bind_scope and clean_bind_scope not in prev_allow_set and not (clean_bind_scope == "default" and any(x.startswith("default/") for x in prev_allow_set)))
                    if (norm_req_al and not set(norm_req_al).issubset(prev_allow_set)) or (clean_bind_scope and clean_bind_scope not in prev_allow_set):
                        if admin_gr is None:
                            raise IdentityError("E_PRIVILEGE_ESCALATION_FORBIDDEN", f"续班禁止扩大代号 '{resumed_actor}' 的 scope_allowlist（原白名单 {prev_allow}）", recovery=["whoami"])
                        used_admin = True
                    req_allowlist = norm_req_al
                prev_parent = str(prev.get("parent_actor") or "").strip()
                if explicit_parent and prev_parent and explicit_parent != prev_parent:
                    if admin_gr is None:
                        raise IdentityError("E_PRIVILEGE_ESCALATION_FORBIDDEN", f"续班禁止篡改代号 '{resumed_actor}' 的父代理绑定 '{prev_parent}'", recovery=["whoami"])
                    used_admin = True
                eff_res_parent = prev_parent or explicit_parent
                eff_allow = req_allowlist or prev_allow
                if eff_res_parent and admin_gr is None:
                    p_rec_res = st["roster"].get(eff_res_parent)
                    if not isinstance(p_rec_res, dict):
                        raise IdentityError("E_PRIVILEGE_ESCALATION_FORBIDDEN", f"代号 '{resumed_actor}' 的父代理 '{eff_res_parent}' 不在花名册中，拒绝续班复核", recovery=["whoami", "--roster"])
                    eff_allow = _enforce_monotonic_parent_delegation(eff_res_parent, p_rec_res, eff_role, eff_allow, clean_bind_scope)
                if clean_bind_scope and _is_scope_owned_by_other(ws_root, env, clean_bind_scope, resumed_actor, _load_acl(ws_root), st["roster"]):
                    if admin_gr is None:
                        raise IdentityError("E_ACL_SCOPE_OWNED", f"作用域 '{clean_bind_scope}' 已归属其他执勤主体，禁止通过 checkin --scope 抢注绑定；如需协同请由超管执行 acl grant", recovery=["acl", "status"])
                    used_admin = True
                if used_admin and admin_gr is not None and admin_gr.get("once"):
                    if _verify_active_admin_grant_unlocked(idir, ws_root, env, consume_once=True) is None:
                        raise IdentityError("E_ADMIN_AUTH_REQUIRED", "一次性超管提权令牌已被核销或失效")
                    st = _load_store_unlocked(idir)
                    prev = st["roster"].get(resumed_actor) or prev
                resolved_client = _resolve_client_arg(client, custom_client, host_hint) if client else (str(prev.get("client") or "") or (_clean_client_slug(resumed_actor.split("-", 1)[1]) if "-" in resumed_actor else "") or host_hint or "custom")
                codename = str(prev.get("codename") or (resumed_actor.split("-", 1)[0] if "-" in resumed_actor else resumed_actor))
                if rotate_badge or not prev.get("badge_hash"):
                    issued_tok, bfields = _issue_badge_fields()
                else:
                    bfields = {bk: prev[bk] for bk in ("badge_kdf", "badge_iterations", "badge_salt", "badge_hash", "badge_prefix") if bk in prev}
                eff_model = model_s or str(prev.get("model") or "")
                rec = {
                    "actor": resumed_actor, "codename": codename, "client": resolved_client, "model": eff_model,
                    "model_family": infer_model_family(eff_model, resolved_client), "role": eff_role,
                    "session_key": skey or str(prev.get("session_key") or ""), "session_id": sid or str(prev.get("session_id") or ""),
                    "is_subagent": bool(prev.get("is_subagent") or eff_res_parent),
                    **({"parent_actor": eff_res_parent} if eff_res_parent else {}),
                    **({"scope_allowlist": eff_allow} if eff_allow else {}),
                    "checked_in_at": str(prev.get("checked_in_at") or now_s), "last_seen_at": now_s,
                    "bound_scopes": list(dict.fromkeys([*(prev.get("bound_scopes") or []), *([clean_bind_scope] if clean_bind_scope else [])])),
                    **bfields,
                }
                if skey and not rec.get("is_subagent"):
                    st["sessions"][skey] = rec
                st["roster"][resumed_actor] = rec
                _atomic_write_json(idir / "sessions.json", st)
                if clean_bind_scope:
                    _record_scope_binding_unlocked(idir, ws_root, "*", clean_bind_scope, resumed_actor)
        except OSError as exc:
            raise IdentityError("E_IDENTITY_STORE_UNWRITABLE", f".runtime/identity 不可写，无法完成 --resume 校验与续班：{exc}") from exc
        return _format_checkin_response(rec, badge_token=issued_tok, reused=False, resumed=True, session_bound=bool(skey and not rec.get("is_subagent")), persisted=True)

    resolved_client = _resolve_client_arg(client, custom_client, host_hint)
    persisted, issued_tok = True, ""
    try:
        with _identity_lock(ws_root) as idir:
            st = _load_store_unlocked(idir)
            _prune_sessions(st, now)
            existing = st["sessions"].get(skey) if skey else None
            existing_role = str(existing.get("role") or "main").strip().lower() if isinstance(existing, dict) else ""
            is_derived_subagent = bool(
                subagent
                or bool(explicit_parent)
                or (isinstance(existing, dict) and existing.get("actor") and norm_role in ("reviewer", "worker", "planner") and existing_role == "main" and norm_role != existing_role)
            )
            eff_parent_actor = explicit_parent or (str(existing.get("actor") or "") if (is_derived_subagent and isinstance(existing, dict) and existing.get("actor")) else "")
            eff_allowlist = list(req_allowlist)
            if explicit_parent:
                parent_rec = st["roster"].get(explicit_parent)
                if not isinstance(parent_rec, dict):
                    raise IdentityError("E_UNKNOWN_PARENT_ACTOR", f"父代理代号 '{explicit_parent}' 未在执勤花名册登记，拒绝无源权限派生", recovery=["whoami", "--roster"])
                eff_allowlist = _enforce_monotonic_parent_delegation(explicit_parent, parent_rec, norm_role, req_allowlist, clean_bind_scope)
            elif eff_parent_actor and isinstance(st["roster"].get(eff_parent_actor), dict):
                eff_allowlist = _enforce_monotonic_parent_delegation(eff_parent_actor, st["roster"][eff_parent_actor], norm_role, req_allowlist, clean_bind_scope)

            if not is_derived_subagent and isinstance(existing, dict) and existing.get("actor") and str(existing.get("client") or "") == resolved_client and not force_new:
                rec = dict(existing)
                if model_s:
                    rec["model"] = model_s
                rec["model_family"] = infer_model_family(str(rec.get("model") or ""), resolved_client)
                used_admin_r = False
                prev_role_r = str(existing.get("role") or "main").strip().lower()
                eff_role_r = norm_role if role else prev_role_r
                if role and _ROLE_RANK.get(eff_role_r, 0) > _ROLE_RANK.get(prev_role_r, 0):
                    if admin_gr is None:
                        raise IdentityError("E_ROLE_ESCALATION_FORBIDDEN", f"当前会话代号 '{existing['actor']}' 禁止由 {prev_role_r} 提权为 {eff_role_r}", recovery=["whoami"])
                    used_admin_r = True
                ex_allow_r = [str(x) for x in (existing.get("scope_allowlist") or []) if str(x).strip()]
                if ex_allow_r and admin_gr is None:
                    ex_allow_set = set(ex_allow_r)
                    if (eff_allowlist and not set(eff_allowlist).issubset(ex_allow_set)) or (clean_bind_scope and clean_bind_scope not in ex_allow_set):
                        raise IdentityError("E_PRIVILEGE_ESCALATION_FORBIDDEN", f"当前会话代号 '{existing['actor']}' 禁止扩大已绑定的 scope_allowlist {ex_allow_r}", recovery=["whoami"])
                if existing.get("parent_actor") and admin_gr is None and isinstance(st["roster"].get(str(existing["parent_actor"])), dict):
                    eff_allowlist = _enforce_monotonic_parent_delegation(str(existing["parent_actor"]), st["roster"][str(existing["parent_actor"])], eff_role_r, eff_allowlist or ex_allow_r, clean_bind_scope)
                if clean_bind_scope and _is_scope_owned_by_other(ws_root, env, clean_bind_scope, str(rec["actor"]), _load_acl(ws_root), st["roster"]):
                    if admin_gr is None:
                        raise IdentityError("E_ACL_SCOPE_OWNED", f"作用域 '{clean_bind_scope}' 已归属其他执勤主体，禁止通过 checkin --scope 抢注绑定；如需协同请由超管执行 acl grant", recovery=["acl", "status"])
                    used_admin_r = True
                if used_admin_r and admin_gr is not None and admin_gr.get("once"):
                    if _verify_active_admin_grant_unlocked(idir, ws_root, env, consume_once=True) is None:
                        raise IdentityError("E_ADMIN_AUTH_REQUIRED", "一次性超管提权令牌已被核销或失效")
                    st = _load_store_unlocked(idir)
                rec["role"] = eff_role_r
                rec["last_seen_at"] = now_s
                if eff_allowlist or ex_allow_r:
                    rec["scope_allowlist"] = eff_allowlist or ex_allow_r
                if clean_bind_scope:
                    rec["bound_scopes"] = list(dict.fromkeys([*(rec.get("bound_scopes") or []), clean_bind_scope]))
                if rotate_badge or not rec.get("badge_hash"):
                    issued_tok, bfields = _issue_badge_fields()
                    rec.update(bfields)
                st["sessions"][skey] = rec
                st["roster"][rec["actor"]] = rec
                _atomic_write_json(idir / "sessions.json", st)
                if clean_bind_scope:
                    _record_scope_binding_unlocked(idir, ws_root, "*", clean_bind_scope, rec["actor"])
                return _format_checkin_response(rec, badge_token=issued_tok, reused=True, resumed=False, session_bound=True, persisted=True)

            if isinstance(existing, dict) and existing.get("actor") and admin_gr is None:
                if _ROLE_RANK.get(norm_role, 99) > _ROLE_RANK.get(existing_role, 0):
                    raise IdentityError(
                        "E_PRIVILEGE_ESCALATION_FORBIDDEN",
                        f"当前会话已绑定角色 '{existing_role}'（代号 '{existing['actor']}'），禁止通过重新签到或 --force-new 提权为 '{norm_role}'",
                        recovery=["whoami"],
                    )
                ex_allow_n = [str(x) for x in (existing.get("scope_allowlist") or []) if str(x).strip()]
                if ex_allow_n:
                    ex_n_set = set(ex_allow_n)
                    if (eff_allowlist and not set(eff_allowlist).issubset(ex_n_set)) or (clean_bind_scope and clean_bind_scope not in ex_n_set):
                        raise IdentityError("E_PRIVILEGE_ESCALATION_FORBIDDEN", f"当前会话已受限于 scope_allowlist {ex_allow_n}，禁止通过重新签到越出白名单", recovery=["whoami"])
                    if not eff_allowlist:
                        eff_allowlist = list(ex_allow_n)

            codename, next_cursor = _allocate_codename(st, resolved_client)
            actor = f"{codename}-{resolved_client}"
            if clean_bind_scope and _is_scope_owned_by_other(ws_root, env, clean_bind_scope, actor, _load_acl(ws_root), st["roster"]):
                if admin_gr is None:
                    raise IdentityError("E_ACL_SCOPE_OWNED", f"作用域 '{clean_bind_scope}' 已归属其他执勤主体，禁止通过 checkin --scope 抢注绑定；如需协同请由超管执行 acl grant", recovery=["acl", "status"])
                if admin_gr.get("once"):
                    if _verify_active_admin_grant_unlocked(idir, ws_root, env, consume_once=True) is None:
                        raise IdentityError("E_ADMIN_AUTH_REQUIRED", "一次性超管提权令牌已被核销或失效")
                    st = _load_store_unlocked(idir)
            issued_tok, bfields = _issue_badge_fields()
            shared_parent_sess = bool(is_derived_subagent and isinstance(existing, dict) and existing.get("actor"))
            bind_sess_key = (skey or "") if (skey and not shared_parent_sess) else ""
            rec = {
                "actor": actor, "codename": codename, "client": resolved_client, "model": model_s,
                "model_family": infer_model_family(model_s, resolved_client), "role": norm_role,
                "session_key": bind_sess_key, "session_id": sid,
                "is_subagent": is_derived_subagent,
                **({"parent_actor": eff_parent_actor} if eff_parent_actor else {}),
                **({"parent_session_key": skey} if shared_parent_sess else {}),
                **({"scope_allowlist": eff_allowlist} if eff_allowlist else {}),
                "checked_in_at": now_s, "last_seen_at": now_s,
                "bound_scopes": [clean_bind_scope] if clean_bind_scope else [],
                **bfields,
            }
            st["cursor"] = next_cursor
            if bind_sess_key:
                st["sessions"][bind_sess_key] = rec
            st["roster"][actor] = rec
            _atomic_write_json(idir / "sessions.json", st)
            if clean_bind_scope:
                _record_scope_binding_unlocked(idir, ws_root, "*", clean_bind_scope, rec["actor"])
    except OSError:
        persisted = False
        codename, _ = _allocate_codename(_load_store_unlocked(_identity_dir(ws_root)), resolved_client)
        actor = f"{codename}-{resolved_client}"
        rec = {
            "actor": actor, "codename": codename, "client": resolved_client, "model": model_s,
            "model_family": infer_model_family(model_s, resolved_client), "role": norm_role,
            "session_key": "", "session_id": sid, "is_subagent": bool(subagent or explicit_parent),
            **({"parent_actor": explicit_parent} if explicit_parent else {}),
            **({"scope_allowlist": req_allowlist} if req_allowlist else {}),
            "checked_in_at": now_s, "last_seen_at": now_s, "bound_scopes": [],
        }
    return _format_checkin_response(rec, badge_token=issued_tok, reused=False, resumed=False, session_bound=bool(rec.get("session_key") and persisted), persisted=persisted)


def _resolve_client_arg(client: str, custom_client: str, host_hint: str) -> str:
    raw = str(client or "").strip().lower()
    max_num = len(CLIENT_CHOICES)
    if not raw:
        raise IdentityError("E_MISSING_CLIENT", f"checkin 须通过 --client 选择客户端来源（1-{max_num - 1} 内置客户端或 {max_num}/custom 自定义）", recovery=["checkin", "--client", host_hint or CLIENT_RANGE_HINT, "--model", "<模型短名>"], extra={"client_choices": list(CLIENT_CHOICES), "host_hint": host_hint})
    raw = str(CLIENT_BY_NUM[raw]["id"]) if raw in CLIENT_BY_NUM else CLIENT_ALIASES.get(raw, raw)
    if raw not in CLIENT_BY_ID:
        raise IdentityError("E_INVALID_CLIENT", f"未知客户端选项 '{client}'（可选 1-{max_num} 或 {','.join(c['id'] for c in CLIENT_CHOICES)}）", recovery=["checkin", "--client", "custom", "--custom-client", _clean_client_slug(client) or "my-client"], extra={"client_choices": list(CLIENT_CHOICES), "host_hint": host_hint})
    if raw == "custom":
        slug = _clean_client_slug(custom_client)
        if not slug or slug == "agent":
            raise IdentityError("E_MISSING_CUSTOM_CLIENT", "选择 custom 客户端时须通过 --custom-client 提供有效英文名称（如 kimi-cli）", recovery=["checkin", "--client", "custom", "--custom-client", "<名称>", "--model", "<模型短名>"])
        return slug
    return raw


def _format_checkin_response(rec: Dict[str, Any], *, badge_token: str = "", reused: bool, resumed: bool, session_bound: bool, persisted: bool = True) -> Dict[str, Any]:
    actor = rec["actor"]
    gw = _gw_cmd()
    if rec.get("is_subagent"):
        pnote = f"（派生自父会话 {rec['parent_actor']}）" if rec.get("parent_actor") else ""
        bind_note = f"已登记为独立子代理执勤代号 {actor}{pnote}；子代理后续所有命令请显式携带 --actor {actor}（启用工牌强校验时一并传 --badge <badge_token>）。"
    elif session_bound:
        bind_note = f"已绑定当前会话（{rec['session_id']}），本会话内省略 --actor 时自动带入 {actor}；跨会话调用须配合工牌 --badge <token>（或 GEWU_BADGE）。"
    elif not persisted:
        bind_note = f".runtime/identity/ 当前不可写，已降级分配临时执勤代号 {actor}；请在后续命令显式携带 --actor {actor}。"
    else:
        bind_note = f"当前环境无会话环境变量；后续命令请携带 --actor {actor}（启用工牌防冒签或超管防护时一并传 --badge <badge_token> 或设置 GEWU_BADGE）。"
    out: Dict[str, Any] = {
        "schema": "gewu.agent-identity/1", "ok": True, "action": "checkin",
        "actor": actor, "codename": rec["codename"], "client": rec["client"], "model": rec["model"],
        "model_family": str(rec.get("model_family") or infer_model_family(str(rec.get("model") or ""), str(rec.get("client") or ""))),
        "role": rec["role"], "is_subagent": bool(rec.get("is_subagent")),
        **({"parent_actor": str(rec["parent_actor"])} if rec.get("parent_actor") else {}),
        **({"scope_allowlist": list(rec["scope_allowlist"])} if rec.get("scope_allowlist") else {}),
        "reused": reused, "resumed": resumed, "persisted": persisted,
        "session_bound": session_bound, "session_id": rec["session_id"],
        "bound_scopes": list(rec.get("bound_scopes") or []),
        "badge_prefix": str(rec.get("badge_prefix") or ""), "badge_token_issued": bool(badge_token),
        "registry_path": ".runtime/identity/sessions.json", "bind_note": bind_note,
        "usage_hint": f"{gw} whoami" if session_bound else f"{gw} <domain> put --actor {actor} ...",
    }
    if badge_token:
        out["badge_token"] = badge_token
    return out


def admin_init(ws_root: Path, env: Mapping[str, str], passphrase: str, *, enforce_badge: bool = True, admin_token: str = "") -> Dict[str, Any]:
    phrase = str(passphrase or "").strip()
    if len(phrase) < 6:
        raise IdentityError("E_WEAK_PASSPHRASE", "超管口令长度不得少于 6 个字符")
    _, sid, _ = detect_session(env)
    with _identity_lock(ws_root) as idir:
        existing = _admin_config(ws_root)
        if existing.get("verifier_hash"):
            if _verify_active_admin_grant_unlocked(idir, ws_root, env, explicit_admin_token=admin_token, consume_once=True) is None:
                _append_admin_audit(ws_root, "admin:init_blocked", ok=False, session_id=sid, detail="already_initialized")
                raise IdentityError("E_ADMIN_ALREADY_INITIALIZED", "工作区已初始化超管口令校验器，轮换口令须先在已提权超管会话或携带 --admin-token 执行")
        elif _is_agent_caller(ws_root, env):
            _append_admin_audit(ws_root, "admin:init_blocked", ok=False, session_id=sid, detail="agent_caller_forbidden")
            raise IdentityError("E_ADMIN_INIT_FORBIDDEN", "禁止由已识别 Agent 会话执行首次 admin init，须由人类在本地终端初始化超管口令")
        salt = secrets.token_hex(16)
        now_s = _utc_iso()
        _atomic_write_json(idir / "admin.json", {
            "schema": "gewu.admin-guard/1", "kdf": "pbkdf2_hmac_sha256", "iterations": ADMIN_KDF_ITERATIONS,
            "salt": salt, "verifier_hash": _pbkdf2_hex(phrase, salt, ADMIN_KDF_ITERATIONS),
            "enforce_badge": bool(enforce_badge), "failed_attempts": 0, "locked_until": "",
            "initialized_at": str(existing.get("initialized_at") or now_s), "updated_at": now_s,
        }, mode_bits=0o600)
        if existing.get("verifier_hash"):
            st = _load_store_unlocked(idir)
            changed_g = False
            for gr_old in (st.get("admin_grants") or {}).values():
                if isinstance(gr_old, dict) and (not gr_old.get("revoked") or gr_old.get("dispatch_nonce_sha256")):
                    gr_old["revoked"], gr_old["revoked_at"], changed_g = True, now_s, True
                    gr_old.pop("dispatch_nonce_sha256", None)
                    gr_old.pop("dispatch_nonce_expires_at", None)
            if changed_g:
                _atomic_write_json(idir / "sessions.json", st)
        if enforce_badge:
            _sync_space_gov_if_present(ws_root, {"require_badge": True})
    _append_admin_audit(ws_root, "admin:init", ok=True, session_id=sid, detail=f"enforce_badge={bool(enforce_badge)}")
    return {"schema": "gewu.admin-guard/1", "ok": True, "action": "admin:init", "kdf": "pbkdf2_hmac_sha256", "iterations": ADMIN_KDF_ITERATIONS, "plaintext_stored": False, "enforce_badge": bool(enforce_badge), "config_path": ".runtime/identity/admin.json"}


def admin_elevate(ws_root: Path, env: Mapping[str, str], passphrase: str, *, ttl_min: int = DEFAULT_ADMIN_TTL_MIN, once: bool = False, actor: str = "") -> Dict[str, Any]:
    phrase = str(passphrase or "").strip()
    if not phrase:
        raise IdentityError("E_MISSING_PASSPHRASE", "admin elevate 须通过标准输入（--passphrase-stdin）传入超管口令")
    skey, sid, _ = detect_session(env)
    sess_rec = lookup_session_record(ws_root, env, touch=False)
    eff_actor = _clean_actor_token(actor) or str((sess_rec or {}).get("actor") or env.get("GEWU_ACTOR") or "SuperAdmin")
    ttl = max(1, min(int(ttl_min or DEFAULT_ADMIN_TTL_MIN), MAX_ADMIN_TTL_MIN))
    now = _utc_now()
    with _identity_lock(ws_root) as idir:
        acfg = dict(_admin_config(ws_root))
        if not acfg.get("verifier_hash") or not acfg.get("salt"):
            raise IdentityError("E_ADMIN_NOT_INITIALIZED", "工作区尚未初始化超管口令校验器，请先由管理员执行 ./gewu.command admin init --passphrase-stdin")
        l_dt = _parse_iso(str(acfg.get("locked_until") or ""))
        if l_dt is not None and l_dt > now:
            rem = max(1, int((l_dt - now).total_seconds()))
            _append_admin_audit(ws_root, "admin:elevate_locked", ok=False, actor=eff_actor, session_id=sid, detail=f"wait_{rem}s")
            raise IdentityError("E_ADMIN_RATE_LIMITED", f"超管口令连续校验失败已触发冷却保护，请 {rem} 秒后重试")
        if not hmac.compare_digest(_pbkdf2_hex(phrase, str(acfg["salt"]), int(acfg.get("iterations") or ADMIN_KDF_ITERATIONS)), str(acfg["verifier_hash"])):
            fails = int(acfg.get("failed_attempts") or 0) + 1
            acfg["failed_attempts"] = 0 if fails >= ADMIN_MAX_FAILURES else fails
            if fails >= ADMIN_MAX_FAILURES:
                acfg["locked_until"] = _utc_iso(now + timedelta(seconds=ADMIN_LOCKOUT_SECONDS))
            _atomic_write_json(idir / "admin.json", acfg, mode_bits=0o600)
            _append_admin_audit(ws_root, "admin:elevate_failed", ok=False, actor=eff_actor, session_id=sid, detail=f"attempt={fails}")
            raise IdentityError("E_ADMIN_PASSPHRASE_INVALID", "超管口令校验未通过")
        if acfg.get("failed_attempts") or acfg.get("locked_until"):
            acfg["failed_attempts"], acfg["locked_until"] = 0, ""
            _atomic_write_json(idir / "admin.json", acfg, mode_bits=0o600)
        admin_tok, grant_id, exp_s = "gwa_" + secrets.token_hex(16), "adm-" + secrets.token_hex(4), _utc_iso(now + timedelta(minutes=ttl))
        st = _load_store_unlocked(idir)
        _prune_sessions(st, now)
        if skey:
            now_ev_s = _utc_iso(now)
            for og in st["admin_grants"].values():
                if isinstance(og, dict) and og.get("session_key") == skey:
                    og["revoked"], og["revoked_at"] = True, now_ev_s
                    og.pop("dispatch_nonce_sha256", None)
                    og.pop("dispatch_nonce_expires_at", None)
        st["admin_grants"][grant_id] = {
            "grant_id": grant_id, "actor": eff_actor, "session_key": skey or "", "session_id": sid,
            "token_sha256": _sha256_hex(admin_tok), "token_prefix": admin_tok[:8],
            "once": bool(once), "revoked": False, "issued_at": _utc_iso(now), "expires_at": exp_s,
        }
        _atomic_write_json(idir / "sessions.json", st)
    _append_admin_audit(ws_root, "admin:elevate_ok", ok=True, actor=eff_actor, session_id=sid, grant_id=grant_id, detail=f"ttl={ttl}m,once={bool(once)}")
    return {"schema": "gewu.admin-grant/1", "ok": True, "action": "admin:elevate", "grant_id": grant_id, "admin_token": admin_tok, "actor": eff_actor, "session_bound": bool(skey), "once": bool(once), "expires_at": exp_s}


def admin_revoke(ws_root: Path, env: Mapping[str, str], *, admin_token: str = "", revoke_all: bool = False) -> Dict[str, Any]:
    skey, sid, _ = detect_session(env)
    tok = str(admin_token or env.get("GEWU_ADMIN_TOKEN") or "").strip()
    tok_h = _sha256_hex(tok) if tok else ""
    if revoke_all and verify_active_admin_grant(ws_root, env, explicit_admin_token=tok) is None:
        raise IdentityError("E_ADMIN_AUTH_REQUIRED", "撤销全局超管授权（--all）须先持有有效超管会话或令牌")
    revoked_ids: List[str] = []
    with _identity_lock(ws_root) as idir:
        st = _load_store_unlocked(idir)
        for gid, gr in list(st["admin_grants"].items()):
            if not isinstance(gr, dict) or (gr.get("revoked") and not gr.get("dispatch_nonce_sha256")):
                continue
            if revoke_all or (tok_h and gr.get("token_sha256") == tok_h) or (skey and gr.get("session_key") == skey):
                gr["revoked"], gr["revoked_at"] = True, _utc_iso()
                gr.pop("dispatch_nonce_sha256", None)
                gr.pop("dispatch_nonce_expires_at", None)
                revoked_ids.append(gid)
        if revoked_ids:
            _atomic_write_json(idir / "sessions.json", st)
    _append_admin_audit(ws_root, "admin:revoke", ok=True, session_id=sid, detail=f"revoked={','.join(revoked_ids)}")
    return {"schema": "gewu.admin-grant/1", "ok": True, "action": "admin:revoke", "revoked_grants": revoked_ids}


def admin_status(ws_root: Path, env: Mapping[str, str], *, admin_token: str = "") -> Dict[str, Any]:
    acfg = _admin_config(ws_root)
    gr = verify_active_admin_grant(ws_root, env, explicit_admin_token=admin_token)
    raw = _read_json_safe(_identity_dir(ws_root) / "sessions.json")
    now = _utc_now()
    act_cnt = sum(1 for g in (raw.get("admin_grants") or {}).values() if isinstance(g, dict) and not g.get("revoked") and (_parse_iso(str(g.get("expires_at") or "")) or now) > now)
    out_as: Dict[str, Any] = {
        "schema": "gewu.admin-guard/1", "ok": True, "action": "admin:status", "initialized": bool(acfg),
        "enforce_badge": bool(acfg.get("enforce_badge", False)) if acfg else False, "is_super_admin": gr is not None,
        "grant_id": str(gr["grant_id"]) if gr else "", "bound_actor": str(gr.get("actor") or "") if gr else "",
        "expires_at": str(gr.get("expires_at") or "") if gr else "", "once": bool(gr.get("once", False)) if gr else False,
        "active_grants_count": act_cnt,
    }
    if not acfg:
        out_as["security_advisory"] = "尚未初始化零明文超管口令（当前为 Tier-0 本机人类终端信任档）；请由人类在本地终端尽快执行 ./gewu.command admin init --passphrase-stdin 收口首次初始化窗口。"
    return out_as


def _load_acl(ws_root: Path) -> Dict[str, Any]:
    raw = _read_json_strict(_identity_dir(ws_root) / "acl.json", err_code="E_ACL_CONFIG_CORRUPT", label="数据卷 ACL 配置 acl.json")
    mode = str(raw.get("mode") or "off").strip().lower()
    if mode not in VALID_ACL_MODES:
        if raw and "mode" in raw:
            raise IdentityError("E_ACL_CONFIG_CORRUPT", f"数据卷 ACL 配置 acl.json 存在非法 mode 值 {raw.get('mode')!r}")
        mode = "off"
    return {
        "schema": "gewu.volume-acl/1", "mode": mode,
        "grants": dict(raw.get("grants") or {}) if isinstance(raw.get("grants"), dict) else {},
        "scope_bindings": dict(raw.get("scope_bindings") or {}) if isinstance(raw.get("scope_bindings"), dict) else {},
    }


def resolve_acl_mode(ws_root: Path, env: Mapping[str, str]) -> Tuple[str, str]:
    acl = _load_acl(ws_root)
    has_acl_cfg = (_identity_dir(ws_root) / "acl.json").is_file()
    gov_am = str(_space_gov_baseline(ws_root).get("acl_mode") or "").strip().lower()
    if has_acl_cfg and gov_am in VALID_ACL_MODES:
        base_m, base_src = (gov_am, "governance") if _ACL_RANK[gov_am] > _ACL_RANK[acl["mode"]] else (acl["mode"], "config")
    elif has_acl_cfg:
        base_m, base_src = acl["mode"], "config"
    elif gov_am in VALID_ACL_MODES:
        base_m, base_src = gov_am, "governance"
    else:
        base_m, base_src = "off", "default"
    em = str(env.get("GEWU_ACL_MODE") or "").strip().lower()
    if em in VALID_ACL_MODES and _ACL_RANK[em] >= _ACL_RANK[base_m]:
        return em, ("env" if (em != base_m or base_src == "default") else base_src)
    return base_m, base_src


def _record_scope_binding_unlocked(idir: Path, ws_root: Path, domain_id: str, scope_id: str, actor: str) -> None:
    if not scope_id or scope_id == "*" or _is_generic_agent(actor) or _is_human_reserved_actor(actor):
        return
    acl = _load_acl(ws_root)
    bkey = f"{domain_id}::{scope_id}"
    ent = dict(acl["scope_bindings"].get(bkey) or {})
    if not ent.get("owner"):
        ent["owner"], ent["bound_at"] = actor, _utc_iso()
    ent["writers"] = list(dict.fromkeys([*(ent.get("writers") or []), actor]))
    acl["scope_bindings"][bkey] = ent
    _atomic_write_json(idir / "acl.json", acl)


def _record_scope_binding(ws_root: Path, domain_id: str, scope_id: str, actor: str) -> None:
    if not scope_id or scope_id == "*" or _is_generic_agent(actor) or _is_human_reserved_actor(actor):
        return
    try:
        with _identity_lock(ws_root) as idir:
            _record_scope_binding_unlocked(idir, ws_root, domain_id, scope_id, actor)
    except OSError:
        pass


def acl_set_mode(ws_root: Path, mode: str, *, by: str = "User") -> Dict[str, Any]:
    m = str(mode or "").strip().lower()
    if m not in VALID_ACL_MODES:
        raise IdentityError("E_INVALID_ACL_MODE", f"非法 ACL 模式 '{mode}'（可选：off | isolate | strict）")
    with _identity_lock(ws_root) as idir:
        acl = _load_acl(ws_root)
        acl["mode"], acl["updated_at"], acl["updated_by"] = m, _utc_iso(), (_clean_actor_token(by) or "User")
        _atomic_write_json(idir / "acl.json", acl)
        _sync_space_gov_if_present(ws_root, {"acl_mode": m})
    return {"schema": "gewu.volume-acl/1", "ok": True, "action": "acl:mode", "mode": m, "description": ACL_MODE_DESCRIPTIONS[m]}


def acl_grant(ws_root: Path, *, actor: str, domain: str, scope: str = "*", perm: str = "rw", by: str = "User") -> Dict[str, Any]:
    act = _clean_actor_token(actor)
    if not act or _is_generic_agent(act):
        raise IdentityError("E_INVALID_ACTOR", "acl grant 须指定具体执勤代号 --actor")
    pm = str(perm or "").strip().lower()
    if pm not in VALID_PERMS:
        raise IdentityError("E_INVALID_ACL_PERM", f"非法权限 '{perm}'（可选：rw | ro | none）")
    dom, sc = (str(domain or "*").strip() or "*"), (str(scope or "*").strip() or "*")
    canon_dom = _resolve_canonical_domain_id(ws_root, dom)
    with _identity_lock(ws_root) as idir:
        acl = _load_acl(ws_root)
        agrants = dict(acl["grants"].get(act) or {})
        agrants[f"{dom}::{sc}"] = {"domain": dom, "scope": sc, "perm": pm, "granted_by": by, "granted_at": _utc_iso()}
        acl["grants"][act] = agrants
        if pm == "rw" and canon_dom != "*" and sc != "*":
            bkey = f"{canon_dom}::{sc}"
            bent = dict(acl["scope_bindings"].get(bkey) or {"owner": act, "bound_at": _utc_iso()})
            bent["writers"] = list(dict.fromkeys([*(bent.get("writers") or []), act]))
            acl["scope_bindings"][bkey] = bent
        _atomic_write_json(idir / "acl.json", acl)
    return {"schema": "gewu.volume-acl/1", "ok": True, "action": "acl:grant", "actor": act, "domain": dom, "scope": sc, "perm": pm}


def acl_revoke(ws_root: Path, *, actor: str, domain: str = "*", scope: str = "*") -> Dict[str, Any]:
    act = _clean_actor_token(actor)
    if not act:
        raise IdentityError("E_INVALID_ACTOR", "acl revoke 须指定 --actor")
    dom, sc = (str(domain or "*").strip() or "*"), (str(scope or "*").strip() or "*")
    match_doms = _resolve_domain_names(ws_root, dom)
    removed = False
    with _identity_lock(ws_root) as idir:
        acl = _load_acl(ws_root)
        agrants = dict(acl["grants"].get(act) or {})
        for gk in list(agrants.keys()):
            ent = agrants.get(gk) if isinstance(agrants.get(gk), dict) else {}
            k_dom, k_sc = (gk.split("::", 1) if "::" in gk else (gk, "*"))
            if str(ent.get("domain") or k_dom).strip().casefold() in match_doms and str(ent.get("scope") or k_sc).strip() == sc:
                agrants.pop(gk, None)
                removed = True
        if act in acl["grants"] or removed:
            acl["grants"][act] = agrants
        for bk, bent in list(acl["scope_bindings"].items()):
            if not isinstance(bent, dict) or "::" not in bk:
                continue
            b_dom, b_sc = bk.split("::", 1)
            if (b_dom.strip().casefold() in match_doms or b_dom.strip() == "*") and (sc == "*" or b_sc.strip() == sc):
                ws_l = [w for w in (bent.get("writers") or []) if w != act]
                had_act = (act in (bent.get("writers") or [])) or (bent.get("owner") == act)
                bent["writers"] = ws_l
                if bent.get("owner") == act:
                    bent["owner"] = ws_l[0] if ws_l else ""
                removed = removed or had_act
        _atomic_write_json(idir / "acl.json", acl)
        st = _load_store_unlocked(idir)
        st_changed = False
        for ent in [st["roster"].get(act), *[s for s in (st.get("sessions") or {}).values() if isinstance(s, dict) and s.get("actor") == act]]:
            if isinstance(ent, dict) and isinstance(ent.get("bound_scopes"), list):
                old_bs = list(ent["bound_scopes"])
                new_bs = [] if sc == "*" else [x for x in old_bs if x != sc]
                if new_bs != old_bs:
                    ent["bound_scopes"], st_changed, removed = new_bs, True, True
        if st_changed:
            _atomic_write_json(idir / "sessions.json", st)
    return {"schema": "gewu.volume-acl/1", "ok": True, "action": "acl:revoke", "actor": act, "domain": dom, "scope": sc, "removed": removed}


def _match_explicit_grant(acl: Mapping[str, Any], actor: str, domain_id: str, domain_alias: str, scope_id: str) -> Optional[str]:
    agrants = (acl.get("grants") or {}).get(actor)
    if not isinstance(agrants, dict):
        return None
    dom_exact = {d.casefold() for d in (domain_id, domain_alias) if str(d or "").strip()}
    tiers: List[Tuple[Set[str], str]] = ([(dom_exact, scope_id), ({"*"}, scope_id)] if scope_id else []) + [(dom_exact, "*"), ({"*"}, "*")]
    for dom_set, want_sc in tiers:
        best_perm, best_rank = "", -1
        for cand_k, ent in agrants.items():
            if not isinstance(ent, dict):
                continue
            k_dom, k_sc = (str(cand_k).split("::", 1) if "::" in str(cand_k) else (str(cand_k), "*"))
            ed, es, pm = str(ent.get("domain") or k_dom).strip().casefold(), str(ent.get("scope") or k_sc).strip(), str(ent.get("perm") or "").strip().lower()
            if ed in dom_set and es == want_sc and pm in _PERM_STRICTNESS and _PERM_STRICTNESS[pm] > best_rank:
                best_rank, best_perm = _PERM_STRICTNESS[pm], pm
        if best_perm:
            return best_perm
    return None


def _resolve_target_volume_dir(ws_root: Path, env: Mapping[str, str], domain_id: str) -> Path:
    cm = _get_common_mod()
    if cm is not None and hasattr(cm, "resolve_volumes_root"):
        return cm.resolve_volumes_root(ws_root, env, domain_id) / f"{domain_id}-data"
    vbase = ws_root / "volumes"
    emap = str(env.get("GEWU_VOLUME_MAP") or "").strip()
    if emap:
        try:
            mp = json.loads(emap)
            if domain_id in mp or "*" in mp:
                vbase = Path(mp.get(domain_id) or mp["*"]).resolve()
        except (OSError, json.JSONDecodeError):
            pass
    return vbase / f"{domain_id}-data"


def normalize_vol_scope_arg(raw_scope: Optional[str], domain_id: str, domain_alias: str) -> Optional[str]:
    if raw_scope is None:
        return None
    s = str(raw_scope).strip()
    if not s.startswith("vol://"):
        return s
    m = _VOL_URI_RE.match(s)
    if not m:
        raise IdentityError("E_INVALID_SCOPE_URI", f"非法逻辑卷地址 '{s}'（标准格式：vol://<Domain>/<Scope>）")
    uri_dom, uri_scope = m.group(1), m.group(2)
    if uri_dom.casefold() not in {domain_id.casefold(), domain_alias.casefold()}:
        raise IdentityError("E_SCOPE_DOMAIN_MISMATCH", f"逻辑卷地址 '{s}' 指向域 '{uri_dom}'，与当前调用域 '{domain_id}' 不一致")
    return uri_scope


def whoami(ws_root: Path, env: Mapping[str, str], *, show_roster: bool = False, blind_pair: Optional[Tuple[str, str]] = None) -> Dict[str, Any]:
    mode, mode_src = resolve_mode(ws_root, env)
    acl_mode, acl_src = resolve_acl_mode(ws_root, env)
    hcl, hcl_src = resolve_human_control_level(ws_root, env)
    skey, sid, _ = detect_session(env)
    host_hint = detect_host_hint(env)
    env_actor = str(env.get("GEWU_ACTOR") or "").strip()
    sess_rec = lookup_session_record(ws_root, env, touch=False)
    admin_gr = verify_active_admin_grant(ws_root, env)
    raw = _read_json_safe(_identity_dir(ws_root) / "sessions.json")
    sessions = raw.get("sessions") if isinstance(raw.get("sessions"), dict) else {}
    roster = raw.get("roster") if isinstance(raw.get("roster"), dict) else {}
    if env_actor:
        identified = not (mode == "enforce" and (_is_generic_agent(env_actor) or not (_is_human_reserved_actor(env_actor) or env_actor in roster)))
        eff_actor, actor_src = env_actor, "env"
    elif sess_rec:
        identified, eff_actor, actor_src = True, str(sess_rec["actor"]), "session"
    else:
        identified, eff_actor, actor_src = False, DEFAULT_FALLBACK_ACTOR, "default"
    act_rec = roster.get(eff_actor) if isinstance(roster.get(eff_actor), dict) else sess_rec
    out: Dict[str, Any] = {
        "schema": "gewu.agent-identity/1", "ok": True, "action": "whoami",
        "identity_mode": mode, "mode_source": mode_src, "mode_description": MODE_DESCRIPTIONS[mode],
        "require_badge": is_badge_required(ws_root, env), "acl_mode": acl_mode, "acl_mode_source": acl_src,
        "human_control_level": hcl, "human_control_level_source": hcl_src,
        "human_control_level_description": HUMAN_CONTROL_DESCRIPTIONS[hcl],
        "domain_human_control_levels": resolve_all_domain_human_control_levels(ws_root, env),
        "admin_initialized": bool(_admin_config(ws_root)), "is_super_admin": admin_gr is not None,
        "identified": identified, "actor": eff_actor, "actor_source": actor_src,
        "model_family": str((act_rec or {}).get("model_family") or infer_model_family(str((act_rec or {}).get("model") or ""), str((act_rec or {}).get("client") or ""))),
        "session_bound": bool(sess_rec), "session_detected": bool(skey), "session_id": sid,
        "host_hint": host_hint, "record": _public_roster_entry(act_rec) if act_rec else None,
        "active_sessions_count": len(sessions), "roster_count": len(roster),
        "client_choices": list(CLIENT_CHOICES), "storage_dir": ".runtime/identity",
    }
    if blind_pair is not None:
        bd_res = evaluate_blind_diversity(ws_root, blind_pair[0], blind_pair[1])
        out["blind_review_check"] = bd_res
        out["blind_diversity"] = bd_res
    if show_roster:
        items = sorted([_public_roster_entry(v, redact_session_id=True) for v in roster.values() if isinstance(v, dict)], key=lambda x: str(x.get("last_seen_at") or x.get("checked_in_at") or ""), reverse=True)
        out["roster"] = items[:50]
    if not identified:
        out["next_steps"] = [f"./gewu.command checkin --client {host_hint or CLIENT_RANGE_HINT} --model <模型短名>", "./gewu.command identity-mode --set enforce|remind|auto"]
    return out


def _extract_cli_flags(rest: Sequence[str]) -> Tuple[Dict[str, Any], List[str]]:
    return _SP.extract_cli_flags(rest, _KNOWN_BOOL_FLAGS)


def _rewrite_scope_in_argv(rest: Sequence[str], normalized_scope: str) -> List[str]:
    return _SP.rewrite_scope_in_argv(rest, normalized_scope, _KNOWN_BOOL_FLAGS)


def _classify_command(raw_cmd: str, flags: Mapping[str, Any], env: Mapping[str, str], *, default_mm: str = "rw") -> Tuple[bool, bool]:
    return _SP.classify_command(raw_cmd, flags, env, default_mm=default_mm)


def _resolve_effective_target_scope(ws_root: Path, env: Mapping[str, str], domain_id: str, raw_cmd: str, flags: Mapping[str, Any]) -> str:
    dvol = _resolve_target_volume_dir(ws_root, env, domain_id)
    scope_mode, default_scope = _read_domain_scope_layout(ws_root, domain_id)
    target_scope = str(flags.get("scope") or "").strip()
    if scope_mode == "singleton":
        return target_scope or "default"
    if not target_scope and raw_cmd == "ops" and flags.get("mode") == "init-scope" and flags.get("title"):
        target_scope = re.sub(r"-{2,}", "-", re.sub(r"\s+", "-", re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', "-", str(flags["title"]).strip()))).strip("-.")[:64]
    if not target_scope and not flags.get("domain_wide") and dvol.is_dir():
        exs = sorted(p.name for p in dvol.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
        target_scope = exs[0] if len(exs) == 1 else default_scope
    elif not target_scope and not flags.get("domain_wide") and default_scope:
        target_scope = default_scope
    return target_scope


def inspect_domain_dispatch(ws_root: Path, env: Mapping[str, str], domain_alias: str, raw_cmd: str, rest: Sequence[str], *, domain_id: str = "") -> Dict[str, Any]:
    try:
        return _inspect_domain_dispatch_inner(ws_root, env, domain_alias, raw_cmd, rest, domain_id=domain_id)
    except IdentityError as exc:
        return {
            "allow": False, "block_code": exc.code, "block_message": exc.message, "block_recovery": exc.recovery,
            "block_extra": {"domain": domain_alias, "command": raw_cmd, **exc.extra},
            "cleaned_rest": list(rest), "inject_env": {}, "inject_argv": [], "need_notice": False, "notice": None, "skip_capture": False,
        }


def _inspect_domain_dispatch_inner(ws_root: Path, env: Mapping[str, str], domain_alias: str, raw_cmd: str, rest: Sequence[str], *, domain_id: str = "") -> Dict[str, Any]:
    eff_domain_id = domain_id or domain_alias
    mode, mode_src = resolve_mode(ws_root, env)
    acl_mode, _ = resolve_acl_mode(ws_root, env)
    flags, cleaned_rest = _extract_cli_flags(rest)

    def _deny(code: str, msg: str, rec_argv: Optional[List[str]] = None, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return {
            "allow": False, "block_code": code, "block_message": msg, "block_recovery": rec_argv,
            "block_extra": {"domain": domain_alias, "command": raw_cmd, **(extra or {})},
            "cleaned_rest": list(cleaned_rest), "inject_env": {}, "inject_argv": [], "need_notice": False, "notice": None, "skip_capture": False,
        }

    if flags.get("invalid_bool_flag") is not None:
        bf_k, bf_v = flags["invalid_bool_flag"]
        return _deny("E_INVALID_BOOL_FLAG", f"布尔参数 '{bf_k}' 取值非法：{bf_v!r}（仅允许 true/false/1/0/on/off）", [domain_alias, raw_cmd, "--help"])

    try:
        norm_sc = normalize_vol_scope_arg(flags["scope"], eff_domain_id, domain_alias)
    except IdentityError as exc:
        return _deny(exc.code, exc.message, [domain_alias, "status"])
    if norm_sc is not None and norm_sc != flags["scope"]:
        cleaned_rest = _rewrite_scope_in_argv(cleaned_rest, norm_sc)
        flags["scope"] = norm_sc

    space_dmm = _space_default_mount_mode(ws_root)
    is_mutating, skip_capture = _classify_command(raw_cmd, flags, env, default_mm=space_dmm)
    skey, sid, _ = detect_session(env)
    host_hint = detect_host_hint(env)
    explicit_actor, env_actor = flags["actor"], str(env.get("GEWU_ACTOR") or "").strip()
    sess_rec = lookup_session_record(ws_root, env, touch=True)
    eff_badge = str(flags["badge"] or env.get("GEWU_BADGE") or "").strip()
    eff_admin_tok = str(flags["admin_token"] or env.get("GEWU_ADMIN_TOKEN") or "").strip()
    admin_initialized = bool(_admin_config(ws_root))
    is_strict_human_gate_or_pub = (
        bool(flags["admin_override"]) or bool(flags["has_human_pre_review"])
        or (raw_cmd == "gate" and flags["mode"] in ("human-signoff", "freeze", "mandate", "reopen-revision"))
        or (raw_cmd == "ops" and (flags["mode"] == "shadow-apply" or (flags["mode"] == "delete-scope" and bool(flags.get("force")))))
        or (raw_cmd == "publish" and not bool(flags.get("check_drift")))
        or (raw_cmd == "promote-pack" and not bool(flags.get("sandbox"))) or (raw_cmd == "migrate" and not bool(flags.get("check_only")))
    )
    is_human_action = (
        is_strict_human_gate_or_pub
        or (flags["by"] is not None and _is_human_reserved_actor(str(flags["by"])))
        or (explicit_actor is not None and _is_human_reserved_actor(explicit_actor))
        or (explicit_actor is None and bool(env_actor) and _is_human_reserved_actor(env_actor))
    )
    admin_gr = verify_active_admin_grant(ws_root, env, explicit_admin_token=eff_admin_tok, consume_once=False)

    inject_env: Dict[str, str] = {}
    inject_argv: List[str] = []
    if sid and not flags["trace"] and not str(env.get("GEWU_TRACE") or "").strip():
        inject_env["GEWU_TRACE"] = sid
        inject_argv.extend(["--trace", sid])
    if eff_admin_tok and admin_gr is not None:
        inject_env["GEWU_ADMIN_TOKEN"] = eff_admin_tok

    cli_mm = str(flags.get("mount_mode") or "").strip().lower()
    if not flags["help"]:
        if _resolve_effective_mount_mode(ws_root, env, cli_mm or None) == "ro":
            inject_env["GEWU_WORKSPACE_RO" if raw_cmd == "test" else "GEWU_MOUNT_MODE"] = "1" if raw_cmd == "test" else "ro"
    elif space_dmm == "ro" or str(env.get("GEWU_MOUNT_MODE") or "").strip().lower() == "ro":
        inject_env["GEWU_WORKSPACE_RO" if raw_cmd == "test" else "GEWU_MOUNT_MODE"] = "1" if raw_cmd == "test" else "ro"

    if flags["admin_override"]:
        if not admin_initialized:
            return _deny("E_ADMIN_NOT_INITIALIZED", "使用 --admin-override 应急改单前须先初始化超管口令校验器（./gewu.command admin init --passphrase-stdin）")
        if admin_gr is None:
            _append_admin_audit(ws_root, "dispatch:admin_override_denied", ok=False, actor=str(explicit_actor or env_actor or ""), session_id=sid, detail=f"{domain_alias}:{raw_cmd}")
            return _deny("E_ADMIN_AUTH_REQUIRED", "当前会话未获超管授权，禁止执行 --admin-override；请先通过 ./gewu.command admin elevate --passphrase-stdin 提权")
        _append_admin_audit(ws_root, "dispatch:admin_override_ok", ok=True, actor=str(admin_gr.get("actor") or ""), session_id=sid, grant_id=str(admin_gr["grant_id"]), detail=f"{domain_alias}:{raw_cmd}")

    if admin_initialized and is_mutating and is_human_action and admin_gr is None:
        _append_admin_audit(ws_root, "dispatch:human_action_denied", ok=False, actor=str(explicit_actor or env_actor or ""), session_id=sid, detail=f"{domain_alias}:{raw_cmd}")
        return _deny("E_ADMIN_AUTH_REQUIRED", "工作区已启用零明文超管防护：人类专属签批、预审批准、发布及 --actor/--by User 操作须先通过 ./gewu.command admin elevate --passphrase-stdin 提权", ["admin", "status"])

    def _block_identity(msg: str) -> Dict[str, Any]:
        notice = build_identity_notice("enforce", host_hint, bool(skey))
        return _deny("E_IDENTITY_REQUIRED", msg, ["checkin", "--client", host_hint or CLIENT_RANGE_HINT, "--model", "<模型短名>"], {
            "identity_mode": "enforce", "mode_source": mode_src, "host_hint": host_hint,
            "session_detected": bool(skey), "client_choices": notice["client_choices"], "custom_example": notice["custom_example"],
        })

    roster = _read_json_safe(_identity_dir(ws_root) / "sessions.json").get("roster")
    roster = roster if isinstance(roster, dict) else {}
    req_badge = is_badge_required(ws_root, env)
    is_agent_caller = _is_agent_caller(ws_root, env, sess_rec=sess_rec)
    real_agent_actor = str((sess_rec or {}).get("actor") or env_actor or host_hint or "Agent")
    eff_control_domain = eff_domain_id
    domain_hcl, _ = resolve_human_control_level(ws_root, env, domain_id=eff_domain_id, domain_alias=domain_alias)
    if eff_domain_id == "GewuForge":
        extra_tgt = "GewuSpace" if flags.get("space") else str(flags.get("target") or "").strip()
        if extra_tgt:
            tgt_hcl, _ = resolve_human_control_level(ws_root, env, domain_id=extra_tgt, domain_alias=extra_tgt)
            if _HUMAN_CONTROL_RANK.get(tgt_hcl, 0) > _HUMAN_CONTROL_RANK.get(domain_hcl, 0):
                domain_hcl = tgt_hcl
                eff_control_domain = "GewuSpace" if extra_tgt.casefold() in ("gewuspace", "space") else _resolve_canonical_domain_id(ws_root, extra_tgt)

    claimed_actor, need_notice, notice_obj = "", False, None
    if explicit_actor is not None:
        cleaned = str(explicit_actor).strip()
        if mode == "enforce" and (is_mutating or (raw_cmd == "test" and not flags["help"])) and (not cleaned or _is_generic_agent(cleaned)):
            return _block_identity("当前工作区身份模式为 enforce，写操作与显式身份调用禁止使用泛指身份 --actor Agent；请先执行 checkin 领取专属代号")
        claimed_actor = cleaned
        if claimed_actor:
            inject_env["GEWU_ACTOR"] = claimed_actor
    elif env_actor:
        if mode == "enforce" and is_mutating and _is_generic_agent(env_actor):
            return _block_identity("当前工作区身份模式为 enforce，环境变量 GEWU_ACTOR=Agent 不可用于写操作；请先执行 checkin 领取专属代号")
        claimed_actor = env_actor
    elif sess_rec and sess_rec.get("actor"):
        claimed_actor = str(sess_rec["actor"])
        inject_env["GEWU_ACTOR"] = claimed_actor
        inject_argv = ["--actor", claimed_actor, *inject_argv]
    elif admin_gr is not None and admin_gr.get("actor"):
        claimed_actor = str(admin_gr["actor"])
        inject_env["GEWU_ACTOR"] = claimed_actor
        inject_argv = ["--actor", claimed_actor, *inject_argv]
    elif flags["by"] is not None and _is_human_reserved_actor(str(flags["by"])):
        claimed_actor = str(flags["by"]).strip()
    elif mode in ("enforce", "remind"):
        if mode == "enforce" and is_mutating:
            return _block_identity("当前工作区身份模式为 enforce，执行写操作前须先选择客户端并完成执勤身份登记（checkin）")
        need_notice = not skip_capture
        notice_obj = build_identity_notice(mode, host_hint, bool(skey), concise=(raw_cmd not in ("capabilities", "status") or bool(host_hint)))

    roster_rec = roster.get(claimed_actor) if (claimed_actor and isinstance(roster.get(claimed_actor), dict)) else None
    need_actor_auth = bool(
        is_mutating
        or (acl_mode != "off" and raw_cmd not in ("capabilities", "help", "-h", "--help", "test") and not flags["help"])
        or (raw_cmd == "test" and not flags["help"] and (explicit_actor is not None or bool(env_actor)) and (mode == "enforce" or req_badge or acl_mode != "off"))
    )
    human_delegated_audited = False
    if need_actor_auth and claimed_actor and not _is_generic_agent(claimed_actor) and admin_gr is None:
        if _is_human_reserved_actor(claimed_actor):
            if admin_initialized and acl_mode != "off":
                return _deny("E_ADMIN_AUTH_REQUIRED", "数据卷已开启 ACL 且启用超管防护：禁止未提权主体借 --actor User/Admin 绕过数据卷 ACL", ["admin", "status"])
            if not admin_initialized and acl_mode == "off" and is_mutating and is_agent_caller:
                if domain_hcl == "delegated":
                    _append_admin_audit(ws_root, "dispatch:human_delegated", ok=True, actor=claimed_actor, session_id=sid, detail=f"domain={eff_control_domain},cmd={raw_cmd},control_level=delegated,delegated_by={real_agent_actor}")
                    human_delegated_audited = True
                else:
                    _append_admin_audit(ws_root, "dispatch:human_spoof_blocked", ok=False, actor=real_agent_actor, session_id=sid, detail=f"domain={eff_control_domain},cmd={raw_cmd},control_level={domain_hcl}")
                    return _deny("E_ACTOR_SPOOF_BLOCKED", f"域 '{eff_control_domain}' 当前人类权限管控等级为 human_only（必须由人类亲自执行），禁止已识别 Agent 会话借 --actor User/Admin 代执行受控写操作；请由人类在本地终端执行", ["whoami"])
        else:
            if sess_rec and sess_rec.get("actor") and str(sess_rec["actor"]) != claimed_actor:
                subagent_of_sess = bool(
                    roster_rec is not None and roster_rec.get("is_subagent") and not str(roster_rec.get("session_key") or "")
                    and ((skey and str(roster_rec.get("parent_session_key") or "") == skey) or str(roster_rec.get("parent_actor") or "") == str(sess_rec.get("actor") or ""))
                )
                if not (subagent_of_sess and (not req_badge or _verify_badge_token(roster_rec, eff_badge))):
                    if roster_rec is None or not _verify_badge_token(roster_rec, eff_badge):
                        return _deny("E_ACTOR_SPOOF_BLOCKED", f"当前活跃会话已绑定执勤代号 '{sess_rec['actor']}'，禁止无工牌冒充切换为 '{claimed_actor}'", ["whoami"])
            if roster_rec is not None:
                bound_skey = str(roster_rec.get("session_key") or "")
                sess_matches = bool(skey and bound_skey and skey == bound_skey)
                badge_matches = _verify_badge_token(roster_rec, eff_badge)
                if bound_skey and not sess_matches and not badge_matches:
                    return _deny("E_ACTOR_SPOOF_BLOCKED", f"执勤代号 '{claimed_actor}' 已绑定其他活跃会话，禁止跨会话无令牌冒签；请使用自身代号或传入匹配的 --badge <工牌令牌>", ["whoami"])
                if req_badge and not sess_matches and not badge_matches:
                    return _deny("E_ACTOR_SPOOF_BLOCKED", f"工作区已启用工牌令牌强校验：以代号 '{claimed_actor}' 执行受控操作须绑定原签到会话或传入有效 --badge <工牌令牌>（或设置 GEWU_BADGE）", ["checkin", "--client", host_hint or "opencode"])
            elif req_badge:
                return _deny("E_ACTOR_SPOOF_BLOCKED", f"工作区已启用工牌令牌强校验：未登记代号 '{claimed_actor}' 禁止绕过身份认证，请先执行 checkin 领取工牌", ["checkin", "--client", host_hint or "opencode"])
            elif mode == "enforce" or (acl_mode != "off" and (explicit_actor is not None or bool(env_actor))):
                return _deny("E_ACTOR_NOT_IN_ROSTER", f"代号 '{claimed_actor}' 未在执勤花名册登记，禁止用于受控读写或 ACL 鉴权，请先执行 checkin 领取执勤代号", ["checkin", "--client", host_hint or CLIENT_RANGE_HINT, "--model", "<模型短名>"])

    if not admin_initialized and is_mutating and admin_gr is None and is_agent_caller and flags["by"] is not None and _is_human_reserved_actor(str(flags["by"])):
        if acl_mode == "off" and domain_hcl == "delegated":
            if not human_delegated_audited:
                _append_admin_audit(ws_root, "dispatch:human_by_delegated", ok=True, actor=str(flags["by"]).strip(), session_id=sid, detail=f"domain={eff_control_domain},cmd={raw_cmd},control_level=delegated,delegated_by={real_agent_actor}")
                human_delegated_audited = True
        else:
            _append_admin_audit(ws_root, "dispatch:human_by_spoof_blocked", ok=False, actor=real_agent_actor, session_id=sid, detail=f"domain={eff_control_domain},cmd={raw_cmd},control_level={domain_hcl},acl_mode={acl_mode}")
            return _deny("E_ACTOR_SPOOF_BLOCKED", (
                f"域 '{eff_control_domain}' 当前人类权限管控等级为 human_only（必须由人类亲自执行），禁止已识别 Agent 会话借 --by User/Admin 代执行受控写操作；请由人类在本地终端执行"
                if acl_mode == "off" else "当前已启用数据卷 ACL 隔离，禁止已识别 Agent 会话借 --by User/Admin 冒充人类签批或执行受控写操作"
            ), ["whoami"])

    actor_role, sess_role = str((roster_rec or {}).get("role") or "main").strip().lower(), str((sess_rec or {}).get("role") or "").strip().lower()
    eff_role = "planner" if ("planner" in (actor_role, sess_role)) else ("reviewer" if ("reviewer" in (actor_role, sess_role)) else actor_role)
    if not admin_initialized and is_mutating and admin_gr is None and is_agent_caller and is_strict_human_gate_or_pub and eff_role != "planner" and not (eff_role == "reviewer" and acl_mode != "off"):
        if acl_mode == "off" and domain_hcl == "delegated" and eff_role != "reviewer":
            if not human_delegated_audited:
                _append_admin_audit(ws_root, "dispatch:human_action_delegated", ok=True, actor=str(flags["by"] or claimed_actor or "User").strip(), session_id=sid, detail=f"domain={eff_control_domain},cmd={raw_cmd},mode={flags['mode']},control_level=delegated,delegated_by={real_agent_actor}")
                human_delegated_audited = True
        else:
            _append_admin_audit(ws_root, "dispatch:human_action_spoof_blocked", ok=False, actor=real_agent_actor, session_id=sid, detail=f"domain={eff_control_domain},cmd={raw_cmd},mode={flags['mode']},control_level={domain_hcl},acl_mode={acl_mode},role={eff_role}")
            _blk_m = f"只读审核角色（role=reviewer）禁止执行人类专属签批、预审或高危运维动作 '{raw_cmd}'" if (acl_mode == "off" and eff_role == "reviewer") else (f"域 '{eff_control_domain}' 当前人类权限管控等级为 human_only（必须由人类亲自执行），禁止已识别 Agent 会话代执行人类专属签批、预审或高危运维动作；请由人类在本地终端执行" if acl_mode == "off" else "当前已启用数据卷 ACL 隔离，禁止已识别 Agent 会话未经超管提权代执行人类专属签批、预审或高危运维动作")
            return _deny("E_ACTOR_SPOOF_BLOCKED", _blk_m, ["whoami"])
    if eff_role == "planner" and raw_cmd not in ("capabilities", "help", "-h", "--help") and not flags["help"] and admin_gr is None:
        if is_mutating:
            return _deny("E_PLANNER_READONLY", f"规划角色代号 '{claimed_actor}'（role=planner）处于网关硬只读（ro）模式，禁止执行写操作 '{raw_cmd}'；请先切换或以 --role main 签到后再写盘", ["checkin", "--client", host_hint or CLIENT_RANGE_HINT, "--role", "main"])
        if cli_mm and cli_mm != "ro":
            return _deny("E_MOUNT_MODE_ESCALATION", f"规划角色代号 '{claimed_actor}'（role=planner）强制只读（ro），禁止通过 --mount-mode {cli_mm} 提权写入", ["whoami"])
        inject_env["GEWU_MOUNT_MODE"] = "ro"

    # P2: Subagent monotonic scope_allowlist enforcement & hidden_from_export read isolation
    if roster_rec is not None and admin_gr is None and not flags["help"] and raw_cmd not in ("capabilities", "describe", "help", "-h", "--help", "test"):
        s_allow = [str(x) for x in (roster_rec.get("scope_allowlist") or []) if str(x).strip()]
        if s_allow:
            scope_mode_al, _ = _read_domain_scope_layout(ws_root, eff_domain_id)
            tgt_sc = _resolve_effective_target_scope(ws_root, env, eff_domain_id, raw_cmd, flags)
            s_allow_set = set(s_allow)
            if scope_mode_al == "singleton":
                if flags.get("domain_wide") or tgt_sc != "default":
                    return _deny("E_SUBAGENT_SCOPE_DENIED", f"子代理 '{claimed_actor}' 仅获准访问作用域 {s_allow}，拒绝越界访问 '{tgt_sc or '--domain-wide'}'", ["whoami"])
                if "default" not in s_allow_set:
                    pkg_allow = {
                        x.split("/", 1)[1] for x in s_allow if x.startswith("default/") and x.split("/", 1)[1]
                    } | {x for x in s_allow if "/" not in x and x != "default"}
                    req_pkg = str(flags.get("package") or flags.get("project_id") or "").strip()
                    if not req_pkg or req_pkg not in pkg_allow:
                        return _deny(
                            "E_SUBAGENT_SCOPE_DENIED",
                            f"单例域下子代理 '{claimed_actor}' 仅获准访问包级白名单 {sorted(pkg_allow)}，须传入匹配的 --package 或 --set project_id=...（当前：{req_pkg or '未限定全库'}）",
                            ["whoami"],
                        )
            elif flags.get("domain_wide") or not tgt_sc or tgt_sc not in s_allow_set:
                return _deny("E_SUBAGENT_SCOPE_DENIED", f"子代理 '{claimed_actor}' 仅获准访问作用域 {s_allow}，拒绝越界访问 '{tgt_sc or '--domain-wide'}'", ["whoami"])

    lineage_has_writer = _has_writer_in_lineage(roster, roster_rec)
    if roster_rec is not None:
        inject_env["GEWU_ACTOR_ROLE"] = actor_role
        if lineage_has_writer:
            inject_env["GEWU_LINEAGE_HAS_WRITER"] = "1"
    dom_dir_cand = ws_root / eff_domain_id
    if dom_dir_cand.is_dir() and not _is_link(dom_dir_cand) and not flags["help"] and raw_cmd not in ("capabilities", "describe", "help", "-h", "--help", "test"):
        hid_err = _SP.check_hidden_slot_access(
            dom_dir_cand,
            actor=claimed_actor,
            actor_role=actor_role,
            raw_cmd=raw_cmd,
            args=cleaned_rest,
            is_super_admin=(admin_gr is not None),
            lineage_has_writer=lineage_has_writer,
        )
        if hid_err is not None:
            return _deny(hid_err[0], hid_err[1], [domain_alias, "status"])

    if raw_cmd == "gate" and flags.get("mode") == "record-review" and roster_rec is not None and roster_rec.get("parent_actor"):
        div_info = evaluate_blind_diversity(ws_root, str(roster_rec["parent_actor"]), claimed_actor)
        inject_env["GEWU_BLIND_DIVERSITY"] = str(div_info["blind_diversity"])

    if acl_mode != "off" and raw_cmd not in ("capabilities", "help", "-h", "--help", "test") and not flags["help"] and admin_gr is None:
        if not admin_initialized and _is_human_reserved_actor(claimed_actor) and is_agent_caller:
            return _deny("E_ACL_HUMAN_SPOOF_BLOCKED", "未初始化超管口令时，禁止已签到 Agent 会话借 --actor User/Admin 绕过数据卷 ACL；请使用自身执勤代号或由管理员先执行 admin init", ["admin", "init", "--passphrase-stdin"])
        if not (not admin_initialized and _is_human_reserved_actor(claimed_actor)):
            acl_res = _evaluate_volume_acl(ws_root=ws_root, env=env, acl_mode=acl_mode, actor=claimed_actor, roster_rec=roster_rec, domain_id=eff_domain_id, domain_alias=domain_alias, raw_cmd=raw_cmd, flags=flags, is_mutating=is_mutating)
            if not acl_res["allow"]:
                return _deny(acl_res["code"], acl_res["message"], ["acl", "status"])
            if acl_res.get("force_ro"):
                if cli_mm and cli_mm != "ro":
                    return _deny("E_MOUNT_MODE_ESCALATION", f"当前 ACL 仅授予只读（ro）权限，禁止通过 --mount-mode {cli_mm} 覆盖只读限制", ["acl", "status"])
                inject_env["GEWU_MOUNT_MODE"] = "ro"
            if acl_res.get("auto_bind_scope"):
                _record_scope_binding(ws_root, eff_domain_id, str(acl_res["auto_bind_scope"]), claimed_actor)

    if is_mutating and admin_gr is not None and admin_gr.get("once"):
        consumed_gr = verify_active_admin_grant(ws_root, env, explicit_admin_token=eff_admin_tok, consume_once=True)
        if consumed_gr is None:
            return _deny("E_ADMIN_AUTH_REQUIRED", "一次性超管提权令牌已被核销或失效，请重新提权", ["admin", "status"])
        if consumed_gr.get("dispatch_nonce"):
            inject_env["GEWU_ADMIN_DISPATCH_NONCE"] = str(consumed_gr["dispatch_nonce"])

    if raw_cmd != "test" and admin_gr is None and not (not is_agent_caller and _is_human_reserved_actor(claimed_actor)):
        anti_t3 = _space_gov_baseline(ws_root).get("anti_exfiltration")
        raw_t3 = anti_t3.get("tier3_roles") if isinstance(anti_t3, Mapping) else None
        t3_roles = [str(x).strip().lower() for x in raw_t3 if str(x).strip()] if isinstance(raw_t3, (list, tuple)) else []
        if t3_roles:
            caller_role = str((roster_rec or sess_rec or {}).get("role") or "main").strip().lower() if (roster_rec or sess_rec) else ""
            if "*" in t3_roles or (caller_role and caller_role in t3_roles) or (mode == "enforce" and (not claimed_actor or _is_generic_agent(claimed_actor) or roster_rec is None)):
                inject_env["GEWU_ISOLATION_TIER"] = "tier3"

    return {
        "allow": True, "cleaned_rest": list(cleaned_rest), "inject_env": inject_env, "inject_argv": inject_argv,
        "need_notice": need_notice, "notice": notice_obj, "skip_capture": skip_capture,
    }


def _read_domain_scope_layout(ws_root: Path, domain_id: str) -> Tuple[str, str]:
    dom_dir = ws_root / domain_id
    if not dom_dir.is_dir() or _is_link(dom_dir):
        mdir = ws_root / ".runtime/trial-mounts"
        if mdir.is_dir() and not _is_link(mdir):
            for fp in sorted(mdir.glob("*.json")):
                if fp.is_file() and not _is_link(fp):
                    mobj = _read_json_safe(fp)
                    if str(mobj.get("domain_id") or "").casefold() == str(domain_id or "").casefold():
                        return str(mobj.get("scope_mode") or "scoped_instance"), str(mobj.get("default_test_scope") or "")
        return "scoped_instance", ""
    for rel in ("schema/layout.yaml", "domain.yaml"):
        fp = dom_dir / rel
        if fp.is_file() and not _is_link(fp):
            try:
                txt = fp.read_text("utf-8-sig")
            except OSError:
                continue
            m_sm = re.search(r'^\s*scope_mode:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*(?:#.*)?$', txt, re.M)
            m_ds = re.search(r'^\s*default_scope:\s*["\']?([^"\'#\r\n]+?)["\']?\s*(?:#.*)?$', txt, re.M)
            return (m_sm.group(1).strip() if m_sm else "scoped_instance"), (m_ds.group(1).strip() if m_ds else "")
    return "scoped_instance", ""


def _evaluate_volume_acl(*, ws_root: Path, env: Mapping[str, str], acl_mode: str, actor: str, roster_rec: Optional[Mapping[str, Any]], domain_id: str, domain_alias: str, raw_cmd: str, flags: Mapping[str, Any], is_mutating: bool) -> Dict[str, Any]:
    acl = _load_acl(ws_root)
    dvol = _resolve_target_volume_dir(ws_root, env, domain_id)
    scope_mode, _ = _read_domain_scope_layout(ws_root, domain_id)
    target_scope = _resolve_effective_target_scope(ws_root, env, domain_id, raw_cmd, flags)
    if raw_cmd == "ops" and flags.get("mode") == "serve-socket":
        return {"allow": False, "code": "E_ACL_SERVE_SOCKET_FORBIDDEN", "message": "数据卷已开启 ACL 权限保护，禁止普通 Agent 启动 Tier-2 Unix Socket 守护进程（须超管提权执行）"}
    if not actor or _is_generic_agent(actor):
        return ({"allow": False, "code": "E_ACL_DENIED", "message": "数据卷已开启 ACL 权限保护，未登记执勤身份禁止写入"} if is_mutating else {"allow": True, "force_ro": True})
    exp_perm = _match_explicit_grant(acl, actor, domain_id, domain_alias, target_scope)
    if exp_perm == "none":
        return {"allow": False, "code": "E_ACL_DENIED", "message": f"代号 '{actor}' 已被显式禁止访问数据卷 vol://{domain_id}/{target_scope or '*'}"}
    if exp_perm == "ro":
        return ({"allow": False, "code": "E_ACL_READONLY", "message": f"代号 '{actor}' 对数据卷 vol://{domain_id}/{target_scope or '*'} 仅具只读（ro）权限"} if is_mutating else {"allow": True, "force_ro": True})
    if exp_perm == "rw":
        return {"allow": True, "force_ro": False}
    if acl_mode == "strict":
        return ({"allow": False, "code": "E_ACL_DENIED", "message": f"当前 ACL 为 strict 白名单模式，代号 '{actor}' 未获 vol://{domain_id}/{target_scope or '*'} 写授权"} if is_mutating else {"allow": True, "force_ro": True})
    role = str((roster_rec or {}).get("role") or "main").strip().lower()
    if role == "planner":
        return ({"allow": False, "code": "E_PLANNER_READONLY", "message": f"规划角色代号 '{actor}'（role=planner）处于网关硬只读（ro）模式，禁止修改卡片或工坊配置"} if is_mutating else {"allow": True, "force_ro": True})
    if role == "reviewer":
        if raw_cmd == "gate" and flags.get("mode") == "record-review" and domain_id != "GewuForge":
            return {"allow": True, "force_ro": False}
        return ({"allow": False, "code": "E_ACL_REVIEWER_READONLY", "message": f"审阅角色代号 '{actor}'（role=reviewer）仅允许只读核查与 gate --mode record-review 盲审回填，禁止修改卡片或工坊配置"} if is_mutating else {"allow": True, "force_ro": True})
    if domain_id == "GewuForge" or domain_alias == "forge":
        t_sub = str(flags.get("mode") or flags.get("first_pos") or "").strip().lower()
        is_active_trial_rec = (
            raw_cmd == "trial" and (t_sub in ("record", "note", "answer", "step-report", "rollback") or (not t_sub and bool(flags.get("has_trial_write_hint"))))
            and (ws_root / ".runtime/trial-mounts").is_dir() and any(p.is_file() and not _is_link(p) for p in (ws_root / ".runtime/trial-mounts").glob("*.json"))
        )
        if is_active_trial_rec:
            return {"allow": True, "force_ro": False}
        return ({"allow": False, "code": "E_ACL_FORGE_READONLY", "message": f"当前启用实例隔离 ACL：母机域与母机卷 vol://GewuForge 默认对普通 Agent 只读（ro），代号 '{actor}' 无写权限"} if is_mutating else {"allow": True, "force_ro": True})
    if domain_id == "GewuAudit" or domain_alias == "audit":
        return ({"allow": False, "code": "E_ACL_AUDIT_READONLY", "message": f"当前启用实例隔离 ACL：专项审计域 vol://GewuAudit 默认对普通 Agent 只读（ro），代号 '{actor}' 仅可只读查阅（或由人类/授权审计员执行）"} if is_mutating else {"allow": True, "force_ro": True})
    if flags.get("domain_wide") or not target_scope:
        if not flags.get("domain_wide") and raw_cmd == "ops" and flags.get("mode") == "init-scope":
            return {"allow": True, "force_ro": False}
        if is_mutating:
            return {"allow": False, "code": "E_ACL_CROSS_SCOPE_READONLY" if flags.get("domain_wide") else "E_ACL_SCOPE_REQUIRED", "message": f"当前启用实例隔离 ACL：普通 Agent 禁止修改域级全局配置（vol://{domain_id}/*）" if flags.get("domain_wide") else "当前启用实例隔离 ACL：写操作须显式指定 --scope <实例> 以校验作用域归属"}
        return {"allow": True, "force_ro": True}
    bindings_map = acl.get("scope_bindings") if isinstance(acl.get("scope_bindings"), dict) else {}
    dom_match_set = {d.casefold() for d in (domain_id, domain_alias) if str(d or "").strip()}
    matched_bindings = [bent for bk, bent in bindings_map.items() if isinstance(bent, dict) and "::" in str(bk) and str(bk).split("::", 1)[1] == target_scope and (str(bk).split("::", 1)[0] == "*" or str(bk).split("::", 1)[0].strip().casefold() in dom_match_set)]
    roster_scopes = set((roster_rec or {}).get("bound_scopes") or [])
    sc_dir = dvol if scope_mode == "singleton" else (dvol / target_scope)
    disk_creator = str(_read_json_safe(sc_dir / "90-system/scope.json").get("created_by") or "").strip() if sc_dir.is_dir() else ""
    if target_scope in roster_scopes or any(b.get("owner") == actor or actor in (b.get("writers") or []) for b in matched_bindings) or disk_creator == actor:
        return {"allow": True, "force_ro": False, "auto_bind_scope": (target_scope if is_mutating else "")}
    if any(bool(b.get("owner")) and b.get("owner") != actor for b in matched_bindings) or (bool(disk_creator) and not _is_generic_agent(disk_creator) and disk_creator != actor) or (sc_dir.is_dir() and not disk_creator and any(p for p in sc_dir.iterdir() if not p.name.startswith("."))):
        return ({"allow": False, "code": "E_ACL_CROSS_SCOPE_READONLY", "message": f"当前启用实例隔离 ACL：代号 '{actor}' 对跨实例数据卷 vol://{domain_id}/{target_scope} 默认仅具只读（ro）权限"} if is_mutating else {"allow": True, "force_ro": True})
    return {"allow": True, "force_ro": False, "auto_bind_scope": (target_scope if is_mutating else "")}


def _is_dispatch_nonce_eligible(gr: Mapping[str, Any], nonce_h: str, now: datetime) -> bool:
    ets, exp = _parse_iso(str(gr.get("expires_at") or "")), _parse_iso(str(gr.get("dispatch_nonce_expires_at") or ""))
    nh = str(gr.get("dispatch_nonce_sha256") or "")
    return bool(not gr.get("revoked_at") and gr.get("consumed_at") and ets and ets > now and exp and exp > now and nh and hmac.compare_digest(nh, nonce_h))


def _has_valid_dispatch_nonce(ws_root: Path, env: Mapping[str, str], *, consume: bool = False) -> bool:
    nonce = str(env.get("GEWU_ADMIN_DISPATCH_NONCE") or "").strip()
    if not nonce or not _admin_config(ws_root):
        return False
    nonce_h, now = _sha256_hex(nonce), _utc_now()
    if consume:
        try:
            with _identity_lock(ws_root) as idir:
                st = _load_store_unlocked(idir)
                for gr in (st.get("admin_grants") or {}).values():
                    if isinstance(gr, dict) and _is_dispatch_nonce_eligible(gr, nonce_h, now):
                        gr.pop("dispatch_nonce_sha256", None)
                        gr.pop("dispatch_nonce_expires_at", None)
                        _atomic_write_json(idir / "sessions.json", st)
                        return True
                return False
        except (OSError, IdentityError):
            return False
    grants = _read_json_safe(_identity_dir(ws_root) / "sessions.json").get("admin_grants")
    return bool(isinstance(grants, dict) and any(isinstance(gr, dict) and _is_dispatch_nonce_eligible(gr, nonce_h, now) for gr in grants.values()))


def check_target_scope_read_acl(ws_root: Path, env: Mapping[str, str], *, actor: str, domain_id: str, domain_alias: str, target_scope: str) -> Tuple[bool, str, str]:
    acl_mode, _ = resolve_acl_mode(ws_root, env)
    if acl_mode == "off" or verify_active_admin_grant(ws_root, env, consume_once=False) is not None or _has_valid_dispatch_nonce(ws_root, env, consume=False):
        return True, "", ""
    cleaned_actor = str(actor or "").strip()
    admin_initialized = bool(_admin_config(ws_root))
    sess_rec = lookup_session_record(ws_root, env, touch=False)
    eff_badge = str(env.get("GEWU_BADGE") or "").strip()
    roster = _read_json_safe(_identity_dir(ws_root) / "sessions.json").get("roster")
    roster = roster if isinstance(roster, dict) else {}
    roster_rec = roster.get(cleaned_actor) if (cleaned_actor and isinstance(roster.get(cleaned_actor), dict)) else None
    is_agent_caller = _is_agent_caller(ws_root, env, sess_rec=sess_rec)
    if sess_rec is not None and cleaned_actor and cleaned_actor != str(sess_rec.get("actor") or ""):
        if roster_rec is None or not _verify_badge_token(roster_rec, eff_badge):
            return False, "E_ACTOR_SPOOF_BLOCKED", f"当前会话已绑定 '{sess_rec.get('actor')}'，禁止借切换主体绕过读 ACL"
    if not admin_initialized and _is_human_reserved_actor(cleaned_actor) and not is_agent_caller:
        return True, "", ""
    if _is_human_reserved_actor(cleaned_actor):
        return False, ("E_ACL_HUMAN_SPOOF_BLOCKED" if not admin_initialized else "E_ADMIN_AUTH_REQUIRED"), "禁止未提权主体借 --actor/GEWU_ACTOR User/Admin 绕过目标域数据卷读 ACL"
    if cleaned_actor and not _is_generic_agent(cleaned_actor):
        if roster_rec is None:
            return False, "E_ACTOR_NOT_IN_ROSTER", f"未登记代号 '{cleaned_actor}' 禁止用于目标域读 ACL 鉴权"
        skey, _, _ = detect_session(env)
        bound_skey = str(roster_rec.get("session_key") or "")
        if (bound_skey or is_badge_required(ws_root, env)) and not (skey and bound_skey and skey == bound_skey) and not _verify_badge_token(roster_rec, eff_badge):
            return False, "E_ACTOR_SPOOF_BLOCKED", f"代号 '{cleaned_actor}' 缺少有效会话或工牌凭证，拒绝目标域读 ACL 鉴权"
        if roster_rec.get("scope_allowlist") and target_scope not in set(roster_rec["scope_allowlist"]):
            return False, "E_SUBAGENT_SCOPE_DENIED", f"子代理 '{cleaned_actor}' 仅获准访问作用域 {roster_rec['scope_allowlist']}"
    acl_res = _evaluate_volume_acl(ws_root=ws_root, env=env, acl_mode=acl_mode, actor=cleaned_actor, roster_rec=roster_rec, domain_id=domain_id, domain_alias=domain_alias, raw_cmd="query", flags={"scope": target_scope}, is_mutating=False)
    return (True, "", "") if acl_res.get("allow") else (False, str(acl_res.get("code") or "E_ACL_DENIED"), str(acl_res.get("message") or f"无权读取目标域数据卷 vol://{domain_id}/{target_scope}"))


def inspect_space_tool_dispatch(ws_root: Path, env: Mapping[str, str], tool_group: str, args: Sequence[str], *, require_human_or_admin: bool = False) -> Dict[str, Any]:
    try:
        return _inspect_space_tool_dispatch_inner(ws_root, env, tool_group, args, require_human_or_admin=require_human_or_admin)
    except IdentityError as exc:
        return {"allow": False, "block_code": exc.code, "block_message": exc.message, "block_recovery": exc.recovery, "cleaned_args": list(args), "inject_env": {}}


def _inspect_space_tool_dispatch_inner(ws_root: Path, env: Mapping[str, str], tool_group: str, args: Sequence[str], *, require_human_or_admin: bool = False) -> Dict[str, Any]:
    cleaned_args: List[str] = []
    subproc_args: List[str] = []
    adm_tok, explicit_by, explicit_badge, requested_dmm = "", "", "", ""
    explicit_actor: Optional[str] = None
    has_help = False
    i = 0
    while i < len(args):
        tok = str(args[i])
        if tok == "--":
            cleaned_args.extend(str(x) for x in args[i:])
            subproc_args.extend(str(x) for x in args[i:])
            break
        if tok in ("-h", "--help") or (i == 0 and tok == "help"):
            has_help = True
            cleaned_args.append(tok)
            subproc_args.append(tok)
            i += 1
            continue
        eq = ("=" in tok and tok.startswith("--"))
        k, v = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, (str(args[i + 1]) if i + 1 < len(args) else ""))
        step = 1 if eq else 2
        has_v = eq or (i + 1 < len(args))
        if k == "--admin-token" and has_v:
            adm_tok = v
            i += step
            continue
        if k == "--actor" and has_v:
            explicit_actor = v
            subproc_args.extend([tok] if eq else [tok, v])
            i += step
            continue
        if k == "--badge" and has_v:
            explicit_badge = v
            subproc_args.extend([tok] if eq else [tok, v])
            i += step
            continue
        if tool_group in ("space", "pkg", "volumes") and (tok == "--compact" or tok.startswith("--compact=")):
            i += 1
            continue
        if tool_group in ("space", "pkg", "volumes") and k == "--trace" and has_v:
            i += step
            continue
        if k == "--by" and has_v:
            explicit_by = v
            subproc_args.extend([tok] if eq else [tok, v])
            if not (tool_group in ("pkg", "volumes") or (tool_group == "space" and args and str(args[0]) != "governance")):
                cleaned_args.extend([tok] if eq else [tok, v])
            i += step
            continue
        if k == "--default-mount-mode" and has_v:
            requested_dmm = v.strip().lower()
            cleaned_args.extend([tok] if eq else [tok, v])
            subproc_args.extend([tok] if eq else [tok, v])
            i += step
            continue
        if not eq and tok in _SPACE_VALUE_FLAGS and has_v:
            cleaned_args.extend([tok, v])
            subproc_args.extend([tok, v])
            i += 2
            continue
        cleaned_args.append(tok)
        subproc_args.append(tok)
        i += 1

    def _sdeny(code: str, msg: str, rec: Optional[List[str]] = None) -> Dict[str, Any]:
        return {"allow": False, "block_code": code, "block_message": msg, "block_recovery": rec, "cleaned_args": cleaned_args, "inject_env": {}}

    sub = str(cleaned_args[0]).strip().lower() if cleaned_args else ""
    if has_help:
        is_mut = False
    elif tool_group == "space":
        if sub == "doctor":
            is_mut = any(str(t) == "--fix" or str(t).startswith("--fix=") for t in cleaned_args[1:])
        elif sub == "service":
            svc_act = next((str(t).strip().lower() for t in cleaned_args[1:] if not str(t).startswith("-")), "status")
            is_mut = svc_act not in ("", "status", "logs", "help")
        elif sub == "update":
            upd_act = next((str(t).strip().lower() for t in cleaned_args[1:] if not str(t).startswith("-")), "status")
            is_mut = upd_act not in ("", "status", "revisions", "help") and not (upd_act == "check" and "--auto" not in cleaned_args[1:])
        elif sub == "copilot-run":
            is_mut = not any(str(t) in ("--list-engines", "--list-models") for t in cleaned_args[1:])
        else:
            is_mut = sub not in ("", "status", "verify-bundle", "check-volumes", "governance")
    elif tool_group == "pack":
        is_mut = sub not in ("", "help", "catalog", "inspect")
    elif tool_group == "pkg":
        is_mut = sub not in ("", "list", "verify")
    elif tool_group == "volumes":
        is_mut = sub not in ("", "status", "--status")
    else:
        is_mut = True

    forwarded_id_env: Dict[str, str] = {}
    if explicit_actor is not None and str(explicit_actor).strip():
        forwarded_id_env["GEWU_ACTOR"] = str(explicit_actor).strip()
    if explicit_badge:
        forwarded_id_env["GEWU_BADGE"] = explicit_badge
    if not is_mut:
        ro_env = {**forwarded_id_env, **({"GEWU_ADMIN_TOKEN": adm_tok} if adm_tok else {})}
        return {"allow": True, "cleaned_args": cleaned_args, "subprocess_args": subproc_args, "inject_env": ro_env}

    space_dmm = _space_default_mount_mode(ws_root)
    raw_env_mm = str(env.get("GEWU_MOUNT_MODE") or "").strip().lower()
    is_controlled_ro_unlock = (tool_group == "space" and sub == "init" and space_dmm == "ro" and raw_env_mm != "ro" and requested_dmm == "rw")
    if is_controlled_ro_unlock:
        require_human_or_admin = True
        if raw_env_mm and raw_env_mm != "ro":
            return _sdeny("E_MOUNT_MODE_ESCALATION", f"空间 SPACE.md 已强制只读挂载（default_mount_mode=ro），禁止通过环境变量 GEWU_MOUNT_MODE={raw_env_mm} 覆盖提权")
    elif _resolve_effective_mount_mode(ws_root, env) == "ro":
        return _sdeny("E_SPACE_READONLY_MOUNT", f"空间当前处于只读挂载（ro），禁止执行空间级变更命令 '{tool_group} {sub}'")

    inject_env = dict(forwarded_id_env)
    if _admin_config(ws_root):
        if not _has_valid_dispatch_nonce(ws_root, env, consume=True):
            gr = verify_active_admin_grant(ws_root, env, explicit_admin_token=adm_tok, consume_once=True)
            if gr is None:
                _append_admin_audit(ws_root, f"{tool_group}:{sub}:denied", ok=False, detail="admin_auth_required")
                return _sdeny("E_ADMIN_AUTH_REQUIRED", f"工作区已启用超管防护，执行 '{tool_group} {sub}' 须先通过 ./gewu.command admin elevate --passphrase-stdin 提权", ["admin", "status"])
            if gr.get("dispatch_nonce"):
                inject_env["GEWU_ADMIN_DISPATCH_NONCE"] = str(gr["dispatch_nonce"])
        return {"allow": True, "cleaned_args": cleaned_args, "subprocess_args": subproc_args, "inject_env": inject_env}

    acl_mode, _ = resolve_acl_mode(ws_root, env)
    sess_rec = lookup_session_record(ws_root, env, touch=False)
    env_ac = str(env.get("GEWU_ACTOR") or "").strip()
    roster_sp = _read_json_safe(_identity_dir(ws_root) / "sessions.json").get("roster")
    roster_sp = roster_sp if isinstance(roster_sp, dict) else {}
    cand_ac_sp = str(explicit_actor if explicit_actor is not None else (env_ac or ((sess_rec or {}).get("actor") or ""))).strip()
    cand_rec_sp = roster_sp.get(cand_ac_sp) if (cand_ac_sp and isinstance(roster_sp.get(cand_ac_sp), dict)) else None
    eff_sp_rec = sess_rec
    if cand_rec_sp is not None:
        eff_b_sp = str(explicit_badge or env.get("GEWU_BADGE") or "").strip()
        if sess_rec is None or str(sess_rec.get("actor") or "") == cand_ac_sp or _verify_badge_token(cand_rec_sp, eff_b_sp):
            eff_sp_rec = cand_rec_sp
    sp_role = str((eff_sp_rec or {}).get("role") or "").strip().lower()
    if sp_role in ("planner", "reviewer"):
        err_c_sp = "E_PLANNER_READONLY" if sp_role == "planner" else "E_REVIEWER_READONLY"
        return _sdeny(err_c_sp, f"只读角色代号 '{(eff_sp_rec or {}).get('actor') or cand_ac_sp}'（role={sp_role}）禁止执行空间控制面写操作 '{tool_group} {sub}'", ["whoami"])
    is_agent_caller = _is_agent_caller(ws_root, env, sess_rec=sess_rec)
    real_agent_actor = str((sess_rec or {}).get("actor") or env_ac or detect_host_hint(env) or "Agent")
    if acl_mode != "off" and is_agent_caller:
        _append_admin_audit(ws_root, f"{tool_group}:{sub}:acl_blocked", ok=False, actor=env_ac, detail=f"acl_mode={acl_mode}")
        return _sdeny("E_ACL_FORGE_READONLY", f"当前空间已启用数据卷 ACL 隔离（{acl_mode}），禁止已签到 Agent 会话直接执行空间级变更 '{tool_group} {sub}'", ["acl", "status"])
    if require_human_or_admin and (is_agent_caller or not explicit_by or not _is_human_reserved_actor(explicit_by)):
        return _sdeny("E_IDENTITY_DOWNGRADE_FORBIDDEN", (
            "解除只读挂载（default_mount_mode=ro -> rw）须由人类显式传入 --by User（启用超管口令时须超管提权）"
            if is_controlled_ro_unlock else "修改空间治理防外泄基线须由人类显式传入 --by User（禁止由 Agent 会话直接变更）"
        ), ["space", "governance"])

    ctrl_domain = "GewuSpace"
    ctrl_hcl, _ = resolve_human_control_level(ws_root, env, domain_id="GewuSpace", domain_alias="space")
    if tool_group == "pkg" and sub in ("offline", "delete", "update") and len(cleaned_args) >= 2 and not str(cleaned_args[1]).startswith("-"):
        pkg_dom = _resolve_canonical_domain_id(ws_root, str(cleaned_args[1]))
        pkg_hcl, _ = resolve_human_control_level(ws_root, env, domain_id=pkg_dom, domain_alias=str(cleaned_args[1]))
        if _HUMAN_CONTROL_RANK.get(pkg_hcl, 0) > _HUMAN_CONTROL_RANK.get(ctrl_hcl, 0):
            ctrl_hcl, ctrl_domain = pkg_hcl, pkg_dom

    delegated_human_audited = False
    if is_agent_caller and ((explicit_by and _is_human_reserved_actor(explicit_by)) or (explicit_actor is not None and _is_human_reserved_actor(explicit_actor)) or (explicit_actor is None and bool(env_ac) and _is_human_reserved_actor(env_ac))):
        if ctrl_hcl == "delegated":
            _append_admin_audit(ws_root, f"{tool_group}:{sub}:human_delegated", ok=True, actor=str(explicit_by or explicit_actor or env_ac or "User"), detail=f"domain={ctrl_domain},control_level=delegated,delegated_by={real_agent_actor}")
            delegated_human_audited = True
        else:
            _append_admin_audit(ws_root, f"{tool_group}:{sub}:spoof_blocked", ok=False, actor=real_agent_actor, detail=f"domain={ctrl_domain},control_level={ctrl_hcl},human_spoof")
            return _sdeny("E_ACTOR_SPOOF_BLOCKED", f"域 '{ctrl_domain}' 当前人类权限管控等级为 human_only（必须由人类亲自执行），禁止已识别 Agent 会话借 --actor/--by User/Admin 代执行空间控制面变更 '{tool_group} {sub}'", ["whoami"])

    if resolve_mode(ws_root, env)[0] == "enforce":
        is_monotonic_ro_tighten = (tool_group == "space" and sub == "init" and requested_dmm == "ro" and not any(tok in ("--name", "--space-id") or tok.startswith(("--name=", "--space-id=")) for tok in cleaned_args))
        if not is_monotonic_ro_tighten:
            is_high_risk_human_op = (tool_group == "pkg" and sub in ("offline", "delete")) or (tool_group == "volumes" and sub in ("set", "reset")) or (tool_group == "pack" and sub in ("approve", "revoke", "grant", "grant-domains"))
            human_claimed = (bool(explicit_by) and _is_human_reserved_actor(explicit_by)) or (explicit_actor is not None and _is_human_reserved_actor(explicit_actor)) or (explicit_actor is None and bool(env_ac) and _is_human_reserved_actor(env_ac))
            if is_high_risk_human_op:
                if not human_claimed or (is_agent_caller and ctrl_hcl != "delegated"):
                    _append_admin_audit(ws_root, f"{tool_group}:{sub}:denied", ok=False, actor=str(explicit_actor or explicit_by or env_ac or ""), detail=f"enforce_high_risk,domain={ctrl_domain},control_level={ctrl_hcl}")
                    return _sdeny("E_CONTROL_PLANE_AUTH_REQUIRED" if is_agent_caller else "E_IDENTITY_REQUIRED", (
                        f"当前空间身份模式为 enforce，高危控制面变更 '{tool_group} {sub}' 须显式传入 --by User（域 '{ctrl_domain}' 当前管控等级：{ctrl_hcl}）"
                        if ctrl_hcl == "delegated" else f"当前空间身份模式为 enforce 且域 '{ctrl_domain}' 处于 human_only，高危控制面变更 '{tool_group} {sub}' 须由人类终端显式传入 --by User（启用超管口令时须 admin elevate 提权）"
                    ), [tool_group, "--help"])
            elif not human_claimed:
                claimed = str(explicit_actor if explicit_actor is not None else (explicit_by or env_ac or ((sess_rec or {}).get("actor") or ""))).strip()
                if not claimed or _is_generic_agent(claimed):
                    _append_admin_audit(ws_root, f"{tool_group}:{sub}:denied", ok=False, actor=claimed, detail="enforce_unidentified")
                    return _sdeny("E_IDENTITY_REQUIRED", f"当前空间身份模式为 enforce，执行控制面写操作 '{tool_group} {sub}' 前须先完成执勤身份登记（checkin）或由人类显式传入 --by User", ["checkin", "--client", detect_host_hint(env) or CLIENT_RANGE_HINT, "--model", "<模型短名>"])
                roster = _read_json_safe(_identity_dir(ws_root) / "sessions.json").get("roster")
                rrec = roster.get(claimed) if (isinstance(roster, dict) and isinstance(roster.get(claimed), dict)) else None
                if rrec is None:
                    return _sdeny("E_ACTOR_NOT_IN_ROSTER", f"代号 '{claimed}' 未在执勤花名册登记，禁止执行空间控制面变更 '{tool_group} {sub}'", ["checkin", "--client", detect_host_hint(env) or CLIENT_RANGE_HINT, "--model", "<模型短名>"])
                eff_b = str(explicit_badge or env.get("GEWU_BADGE") or "").strip()
                skey, _, _ = detect_session(env)
                bound_skey = str(rrec.get("session_key") or "")
                sess_matches, badge_matches = bool(skey and bound_skey and skey == bound_skey), _verify_badge_token(rrec, eff_b)
                if (sess_rec and sess_rec.get("actor") and str(sess_rec["actor"]) != claimed and not badge_matches) or ((bound_skey or is_badge_required(ws_root, env)) and not sess_matches and not badge_matches):
                    return _sdeny("E_ACTOR_SPOOF_BLOCKED", f"代号 '{claimed}' 缺少有效会话绑定或工牌令牌，禁止执行空间控制面变更 '{tool_group} {sub}'", ["whoami"])
            if not delegated_human_audited:
                _append_admin_audit(ws_root, f"{tool_group}:{sub}:allowed", ok=True, actor=str(explicit_by or explicit_actor or env_ac or (sess_rec or {}).get("actor") or "User"), detail="enforce_tier0")
    return {"allow": True, "cleaned_args": cleaned_args, "subprocess_args": subproc_args, "inject_env": inject_env}


def dispatch_cli(ws_root: Path, subcmd: str, args: Sequence[str], env: Optional[Mapping[str, str]] = None, stdin_text: Optional[str] = None) -> Tuple[int, Dict[str, Any]]:
    eff_env = os.environ if env is None else env
    try:
        if subcmd == "whoami":
            show_roster = False
            blind_pair: Optional[Tuple[str, str]] = None
            who_env = dict(eff_env)
            i = 0
            while i < len(args):
                tok = str(args[i])
                if tok == "--roster":
                    show_roster, i = True, i + 1
                    continue
                if tok == "--compact" or tok.startswith("--compact="):
                    i += 1
                    continue
                if tok in ("-h", "--help"):
                    return 0, {"schema": "gewu.agent-identity/1", "ok": True, "usage": ["./gewu.command whoami [--roster] [--blind-check <作者代号>,<审阅代号>]"], "client_choices": list(CLIENT_CHOICES)}
                eq = ("=" in tok and tok.startswith("--"))
                k_w, v_w = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, (str(args[i + 1]) if i + 1 < len(args) else ""))
                if k_w in ("--trace", "--actor", "--badge", "--blind-check") and (eq or i + 1 < len(args)):
                    if k_w == "--actor" and str(v_w).strip():
                        who_env["GEWU_ACTOR"] = str(v_w).strip()
                    elif k_w == "--badge" and str(v_w).strip():
                        who_env["GEWU_BADGE"] = str(v_w).strip()
                    elif k_w == "--blind-check":
                        if "," not in str(v_w):
                            raise IdentityError("E_INVALID_FLAG_VALUE", "--blind-check 须传入 '<作者代号>,<审阅代号>'", recovery=["whoami", "--roster"])
                        a_p, r_p = str(v_w).split(",", 1)
                        blind_pair = (a_p.strip(), r_p.strip())
                    i += 1 if eq else 2
                    continue
                raise IdentityError("E_UNKNOWN_FLAG", f"whoami 不支持参数 '{tok}'", recovery=["whoami", "--roster"])
            return 0, whoami(ws_root, who_env, show_roster=show_roster, blind_pair=blind_pair)

        if subcmd == "identity-mode":
            set_val, req_b_val, hcl_val, hcl_dom, explicit_by, adm_tok = None, None, None, None, None, ""
            i = 0
            while i < len(args):
                tok = str(args[i])
                if tok == "--compact" or tok.startswith("--compact="):
                    i += 1
                    continue
                if tok in ("-h", "--help"):
                    return 0, {
                        "schema": "gewu.agent-identity/1", "ok": True,
                        "usage": ["./gewu.command identity-mode", "./gewu.command identity-mode --set enforce|remind|auto [--require-badge on|off] [--human-control-level delegated|human_only|inherit [--domain <域>]] [--by <主体>]"],
                        "available_modes": MODE_DESCRIPTIONS, "available_human_control_levels": HUMAN_CONTROL_DESCRIPTIONS,
                    }
                eq = ("=" in tok and tok.startswith("--"))
                k, v = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, (str(args[i + 1]) if i + 1 < len(args) else ""))
                if k in ("--trace", "--actor", "--badge") and (eq or i + 1 < len(args)):
                    i += 1 if eq else 2
                    continue
                if k in ("--set", "--by", "--require-badge", "--human-control-level", "--domain", "--admin-token") and (eq or i + 1 < len(args)):
                    if k == "--set":
                        set_val = v
                    elif k == "--by":
                        explicit_by = v
                    elif k == "--admin-token":
                        adm_tok = v
                    elif k == "--human-control-level":
                        hcl_val = v.strip().lower()
                    elif k == "--domain":
                        hcl_dom = v.strip()
                    elif k == "--require-badge":
                        vl = v.strip().lower()
                        if vl not in ("on", "off", "true", "false", "1", "0", "yes", "no"):
                            raise IdentityError("E_INVALID_FLAG_VALUE", "--require-badge 取值须为 on 或 off")
                        req_b_val = vl in ("on", "true", "1", "yes")
                    i += 1 if eq else 2
                    continue
                raise IdentityError("E_UNKNOWN_FLAG", f"identity-mode 不支持参数 '{tok}'", recovery=["identity-mode", "--set", "enforce"])
            if hcl_dom is not None and hcl_val is None:
                raise IdentityError("E_INVALID_FLAG_VALUE", "--domain 须与 --human-control-level 配合使用", recovery=["identity-mode", "--help"])
            if hcl_val is not None:
                if hcl_dom is None:
                    if hcl_val == "inherit":
                        raise IdentityError("E_INVALID_FLAG_VALUE", "--human-control-level inherit 仅可用于业务域级覆盖，请配合 --domain <业务域> 使用", recovery=["identity-mode", "--help"])
                    if hcl_val not in VALID_HUMAN_CONTROL_LEVELS:
                        raise IdentityError("E_INVALID_HUMAN_CONTROL_LEVEL", f"非法权限管控等级 '{hcl_val}'（全局可选：delegated | human_only）", recovery=["identity-mode", "--help"])
                else:
                    hcl_dom = _normalize_control_domain(ws_root, hcl_dom)
                    if hcl_val not in (*VALID_HUMAN_CONTROL_LEVELS, "inherit"):
                        raise IdentityError("E_INVALID_HUMAN_CONTROL_LEVEL", f"非法权限管控等级 '{hcl_val}'（域级可选：delegated | human_only | inherit）", recovery=["identity-mode", "--help"])
            if set_val is not None or req_b_val is not None or hcl_val is not None:
                if _resolve_effective_mount_mode(ws_root, eff_env) == "ro":
                    raise IdentityError("E_SPACE_READONLY_MOUNT", "当前空间处于只读挂载（ro），禁止修改身份守卫模式")
                by_val = explicit_by or "User"
                if _admin_config(ws_root):
                    if verify_active_admin_grant(ws_root, eff_env, explicit_admin_token=adm_tok, consume_once=True) is None:
                        _append_admin_audit(ws_root, "identity-mode:denied", ok=False, actor=by_val, detail="admin_auth_required")
                        raise IdentityError("E_ADMIN_AUTH_REQUIRED", "工作区已启用超管防护，修改身份模式须先通过 admin elevate 提权")
                else:
                    cur_m, _ = resolve_mode(ws_root, {})
                    cur_rb = is_badge_required(ws_root, {})
                    cur_acl_m, _ = resolve_acl_mode(ws_root, {})
                    tgt_m = str(set_val if set_val is not None else cur_m).strip().lower()
                    hcl_downgrade = _is_human_control_downgrade(ws_root, level=hcl_val, domain=hcl_dom or "") if hcl_val is not None else False
                    is_downgrade = (_MODE_RANK.get(tgt_m, 0) < _MODE_RANK.get(cur_m, 0)) or (cur_rb and req_b_val is False) or hcl_downgrade
                    sess_rec_im = lookup_session_record(ws_root, eff_env, touch=False)
                    is_agent_caller = _is_agent_caller(ws_root, eff_env, sess_rec=sess_rec_im)
                    real_ag_im = str((sess_rec_im or {}).get("actor") or eff_env.get("GEWU_ACTOR") or detect_host_hint(eff_env) or "Agent")
                    if cur_acl_m != "off" and is_agent_caller and hcl_val is not None:
                        raise IdentityError("E_ACL_FORGE_READONLY", f"当前空间已启用数据卷 ACL 隔离（{cur_acl_m}），禁止已识别 Agent 会话直接修改权限管控等级", recovery=["acl", "status"])
                    if is_downgrade and (is_agent_caller or not explicit_by or not _is_human_reserved_actor(explicit_by)):
                        _append_admin_audit(ws_root, "identity-mode:downgrade_blocked", ok=False, actor=(real_ag_im if is_agent_caller else by_val), detail=f"mode={cur_m}->{tgt_m},hcl={hcl_val or ''},domain={hcl_dom or '*'}")
                        raise IdentityError("E_IDENTITY_DOWNGRADE_FORBIDDEN", (
                            "禁止由 Agent 会话或未显式传入人类身份（--by User）降级人类权限管控等级（human_only -> delegated/inherit）；须由人类在本地终端亲自执行"
                            if hcl_downgrade else "禁止由 Agent 会话或未显式传入人类身份（--by User）降级身份守卫或关闭工牌强校验"
                        ))
                    if is_agent_caller and explicit_by and _is_human_reserved_actor(explicit_by) and resolve_human_control_level(ws_root, eff_env, domain_id="GewuSpace", domain_alias="space")[0] == "human_only":
                        _append_admin_audit(ws_root, "identity-mode:spoof_blocked", ok=False, actor=real_ag_im, detail="domain=GewuSpace,control_level=human_only")
                        raise IdentityError("E_ACTOR_SPOOF_BLOCKED", "域 'GewuSpace' 当前人类权限管控等级为 human_only（必须由人类亲自执行），禁止已识别 Agent 会话借 --by User 修改身份配置", recovery=["whoami"])
                res_m = set_mode(ws_root, set_val, require_badge=req_b_val, human_control_level=hcl_val, control_domain=hcl_dom, by=by_val)
                _append_admin_audit(ws_root, "identity-mode:set", ok=True, actor=by_val, detail=f"mode={res_m['mode']},require_badge={res_m['require_badge']},human_control_level={res_m['human_control_level']},domain={hcl_dom or '*'}")
                return 0, res_m
            mode, mode_src = resolve_mode(ws_root, eff_env)
            hcl_cur, hcl_src = resolve_human_control_level(ws_root, eff_env)
            return 0, {
                "schema": "gewu.agent-identity-config/1", "ok": True, "action": "identity-mode", "mode": mode, "mode_source": mode_src,
                "require_badge": is_badge_required(ws_root, eff_env), "human_control_level": hcl_cur, "human_control_level_source": hcl_src,
                "human_control_level_description": HUMAN_CONTROL_DESCRIPTIONS[hcl_cur],
                "domain_human_control_levels": resolve_all_domain_human_control_levels(ws_root, eff_env),
                "description": MODE_DESCRIPTIONS[mode], "available_modes": MODE_DESCRIPTIONS,
                "available_human_control_levels": HUMAN_CONTROL_DESCRIPTIONS, "config_path": ".runtime/identity/config.json",
            }

        if subcmd == "checkin":
            vals = {"--client": "", "--custom-client": "", "--model": "", "--role": "", "--resume": "", "--badge": "", "--scope": "", "--parent-actor": ""}
            allowlist_parts: List[str] = []
            force_new, rotate_b, subagent_f = False, False, False
            i = 0
            while i < len(args):
                tok = str(args[i])
                if tok == "--compact" or tok.startswith("--compact="):
                    i += 1
                    continue
                if tok in ("-h", "--help"):
                    return 0, {
                        "schema": "gewu.agent-identity/1", "ok": True,
                        "usage": [
                            f"./gewu.command checkin --client {CLIENT_RANGE_HINT} [--custom-client <名称>] [--model <模型短名>] [--role main|reviewer|worker|planner] [--subagent] [--parent-actor <父代号>] [--scope-allowlist <s1,s2>] [--scope <绑定实例>]",
                            "./gewu.command checkin --resume <已有代号> [--badge <工牌令牌>] [--rotate-badge]",
                        ],
                        "client_choices": list(CLIENT_CHOICES),
                    }
                if tok == "--force-new":
                    force_new, i = True, i + 1
                    continue
                if tok == "--rotate-badge":
                    rotate_b, i = True, i + 1
                    continue
                if tok == "--subagent":
                    subagent_f, i = True, i + 1
                    continue
                eq = ("=" in tok and tok.startswith("--"))
                k, v = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, (str(args[i + 1]) if i + 1 < len(args) else ""))
                if k == "--trace" and (eq or i + 1 < len(args)):
                    i += 1 if eq else 2
                    continue
                if k == "--scope-allowlist" and (eq or i + 1 < len(args)):
                    allowlist_parts.append(v)
                    i += 1 if eq else 2
                    continue
                if k in vals and (eq or i + 1 < len(args)):
                    vals[k] = v
                    i += 1 if eq else 2
                    continue
                raise IdentityError("E_UNKNOWN_FLAG", f"checkin 不支持参数 '{tok}'", recovery=["checkin", "--help"])
            return 0, checkin(
                ws_root, eff_env, client=vals["--client"], custom_client=vals["--custom-client"], model=vals["--model"],
                role=vals["--role"], resume=vals["--resume"], badge=vals["--badge"], bind_scope=vals["--scope"],
                parent_actor=vals["--parent-actor"], scope_allowlist=allowlist_parts,
                force_new=force_new, rotate_badge=rotate_b, subagent=subagent_f,
            )

        if subcmd == "admin":
            clean_adm_args = [str(a) for a in args if str(a) != "--compact" and not str(a).startswith("--compact=")]
            if not clean_adm_args or clean_adm_args[0] in ("-h", "--help", "help"):
                return 0, {"schema": "gewu.admin-guard/1", "ok": True, "usage": ["./gewu.command admin init --passphrase-stdin [--enforce-badge on|off]", "./gewu.command admin elevate --passphrase-stdin [--ttl-min 30] [--once] [--actor <代号>]", "./gewu.command admin status", "./gewu.command admin revoke [--all]"]}
            op, rest_a = str(clean_adm_args[0]).strip().lower(), clean_adm_args[1:]
            use_stdin, once_f, rev_all, enf_b = False, False, False, True
            ttl_m, act_a, adm_tok = DEFAULT_ADMIN_TTL_MIN, "", ""
            j = 0
            while j < len(rest_a):
                t = str(rest_a[j])
                if t == "--passphrase-stdin":
                    use_stdin, j = True, j + 1
                    continue
                if t == "--once":
                    once_f, j = True, j + 1
                    continue
                if t == "--all":
                    rev_all, j = True, j + 1
                    continue
                eq = ("=" in t and t.startswith("--"))
                k, v = (t.split("=", 1)[0], t.split("=", 1)[1]) if eq else (t, (str(rest_a[j + 1]) if j + 1 < len(rest_a) else ""))
                if k == "--trace" and (eq or j + 1 < len(rest_a)):
                    j += 1 if eq else 2
                    continue
                if k in ("--ttl-min", "--actor", "--admin-token", "--enforce-badge") and (eq or j + 1 < len(rest_a)):
                    if k == "--ttl-min":
                        if not re.fullmatch(r"\d+", v.strip()):
                            raise IdentityError("E_INVALID_TTL", "--ttl-min 须为正整数")
                        ttl_m = int(v.strip())
                    elif k == "--actor":
                        act_a = v
                    elif k == "--admin-token":
                        adm_tok = v
                    elif k == "--enforce-badge":
                        vl = v.strip().lower()
                        if vl not in ("on", "off", "true", "false", "1", "0"):
                            raise IdentityError("E_INVALID_FLAG_VALUE", f"--enforce-badge 取值须为 on 或 off，收到 {v!r}")
                        enf_b = vl in ("on", "true", "1")
                    j += 1 if eq else 2
                    continue
                raise IdentityError("E_UNKNOWN_FLAG", f"admin {op} 不支持参数 '{t}'（为防口令进进程参数，请使用 --passphrase-stdin）", recovery=["admin", "--help"])
            if op == "status":
                return 0, admin_status(ws_root, eff_env, admin_token=adm_tok)
            if op == "revoke":
                return 0, admin_revoke(ws_root, eff_env, admin_token=adm_tok, revoke_all=rev_all)
            if op in ("init", "elevate"):
                if op == "init" and _resolve_effective_mount_mode(ws_root, eff_env) == "ro":
                    raise IdentityError("E_SPACE_READONLY_MOUNT", "当前空间处于只读挂载（ro），禁止初始化或轮换超管口令")
                if not use_stdin:
                    raise IdentityError("E_PASSPHRASE_STDIN_REQUIRED", f"admin {op} 须通过 --passphrase-stdin 从标准输入读取口令，禁止在命令行明文传参")
                phrase_in = sys.stdin.read() if stdin_text is None else stdin_text
                return (0, admin_init(ws_root, eff_env, phrase_in, enforce_badge=enf_b, admin_token=adm_tok)) if op == "init" else (0, admin_elevate(ws_root, eff_env, phrase_in, ttl_min=ttl_m, once=once_f, actor=act_a))
            raise IdentityError("E_UNKNOWN_ADMIN_OP", f"未知的 admin 子操作 '{op}'", recovery=["admin", "--help"])

        if subcmd == "acl":
            clean_acl_args = [str(a) for a in args if str(a) != "--compact" and not str(a).startswith("--compact=")]
            if not clean_acl_args or clean_acl_args[0] in ("-h", "--help", "help"):
                return 0, {"schema": "gewu.volume-acl/1", "ok": True, "usage": ["./gewu.command acl status", "./gewu.command acl mode --set off|isolate|strict", "./gewu.command acl grant --actor <代号> --domain <域|*> [--scope <实例|*>] --perm rw|ro|none", "./gewu.command acl revoke --actor <代号> [--domain <域|*>] [--scope <实例|*>]", "./gewu.command acl bind-scope --actor <代号> --domain <域> --scope <实例>"], "available_modes": ACL_MODE_DESCRIPTIONS}
            op = str(clean_acl_args[0]).strip().lower()
            if op == "status":
                acl = _load_acl(ws_root)
                am, asrc = resolve_acl_mode(ws_root, eff_env)
                return 0, {"schema": "gewu.volume-acl/1", "ok": True, "action": "acl:status", "mode": am, "mode_source": asrc, "description": ACL_MODE_DESCRIPTIONS[am], "grants": acl["grants"], "scope_bindings": acl["scope_bindings"]}
            avals = {"--set": "", "--actor": "", "--domain": "*", "--scope": "*", "--perm": "rw", "--by": "User", "--admin-token": ""}
            by_explicit = False
            j = 1
            while j < len(clean_acl_args):
                t = str(clean_acl_args[j])
                eq = ("=" in t and t.startswith("--"))
                k, v = (t.split("=", 1)[0], t.split("=", 1)[1]) if eq else (t, (str(clean_acl_args[j + 1]) if j + 1 < len(clean_acl_args) else ""))
                if k == "--trace" and (eq or j + 1 < len(clean_acl_args)):
                    j += 1 if eq else 2
                    continue
                if k in avals and (eq or j + 1 < len(clean_acl_args)):
                    avals[k] = v
                    if k == "--by":
                        by_explicit = True
                    j += 1 if eq else 2
                    continue
                raise IdentityError("E_UNKNOWN_FLAG", f"acl {op} 不支持参数 '{t}'", recovery=["acl", "--help"])
            if op not in ("mode", "grant", "revoke", "bind-scope"):
                raise IdentityError("E_UNKNOWN_ACL_OP", f"未知的 acl 子操作 '{op}'", recovery=["acl", "--help"])
            if _resolve_effective_mount_mode(ws_root, eff_env) == "ro":
                raise IdentityError("E_SPACE_READONLY_MOUNT", f"当前空间处于只读挂载（ro），禁止执行 acl {op}")
            if _admin_config(ws_root) and verify_active_admin_grant(ws_root, eff_env, explicit_admin_token=avals["--admin-token"], consume_once=True) is None:
                raise IdentityError("E_ADMIN_AUTH_REQUIRED", "工作区已启用超管防护，变更数据卷 ACL 策略须先通过 admin elevate 提权")
            if not _admin_config(ws_root):
                cur_am, _ = resolve_acl_mode(ws_root, {})
                tgt_am = str(avals["--set"] or "").strip().lower()
                is_tighten = op == "mode" and tgt_am in VALID_ACL_MODES and _ACL_RANK[tgt_am] >= _ACL_RANK.get(cur_am, 0)
                if not is_tighten and (_is_agent_caller(ws_root, eff_env) or not by_explicit or not _is_human_reserved_actor(avals["--by"])):
                    _append_admin_audit(ws_root, f"acl:{op}:blocked", ok=False, actor=(str(eff_env.get("GEWU_ACTOR") or "").strip() or avals["--by"]), detail=f"{cur_am}->{tgt_am or op}")
                    raise IdentityError("E_ACL_LOOSEN_FORBIDDEN", "未初始化超管口令时，禁止由 Agent 会话或未显式传入人类身份（--by User）放宽 ACL（降级模式、授权、撤销或绑定实例）", recovery=["admin", "init", "--passphrase-stdin"])
            if op == "mode":
                return 0, acl_set_mode(ws_root, avals["--set"], by=avals["--by"])
            if op == "grant":
                return 0, acl_grant(ws_root, actor=avals["--actor"], domain=avals["--domain"], scope=avals["--scope"], perm=avals["--perm"], by=avals["--by"])
            if op == "revoke":
                return 0, acl_revoke(ws_root, actor=avals["--actor"], domain=avals["--domain"], scope=avals["--scope"])
            if not avals["--actor"] or avals["--domain"] == "*" or avals["--scope"] == "*":
                raise IdentityError("E_MISSING_ARGS", "acl bind-scope 须同时提供具体 --actor、--domain 与 --scope")
            canon_dom_b = _resolve_canonical_domain_id(ws_root, avals["--domain"])
            _record_scope_binding(ws_root, canon_dom_b, avals["--scope"], avals["--actor"])
            return 0, {"schema": "gewu.volume-acl/1", "ok": True, "action": "acl:bind-scope", "actor": avals["--actor"], "domain": canon_dom_b, "scope": avals["--scope"]}

        raise IdentityError("E_UNKNOWN_SUBCOMMAND", f"未知身份子命令 '{subcmd}'", recovery=["whoami"])
    except IdentityError as exc:
        payload: Dict[str, Any] = {"ok": False, "status": "GUARD: PARAM_FIX" if exc.recovery else "GUARD: HALTED", "terminal": exc.recovery is None, "error_code": exc.code, "message": exc.message, "exit_code": 2, **exc.extra}
        if exc.recovery:
            payload["recovery_argv"] = exc.recovery
            payload["hint"] = "按指引修正后重试：" + " ".join(["./gewu.command", *exc.recovery])
        cm = _get_common_mod()
        return 2, (cm.redact_host_paths(payload, ws_root=ws_root) if (cm is not None and hasattr(cm, "redact_host_paths")) else payload)


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    compact = any(t == "--compact" or (t.startswith("--compact=") and t.split("=", 1)[1].strip().lower() in ("true", "1", "yes", "on")) for t in args)
    _cm_cli = _get_common_mod()
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or (_cm_cli.detect_workspace_root(Path(__file__)) if (_cm_cli is not None and hasattr(_cm_cli, "detect_workspace_root")) else Path(__file__).resolve().parents[2])).resolve()
    rc, payload = dispatch_cli(ws_root, "whoami", ["--help"]) if (not args or args[0] in ("-h", "--help")) else dispatch_cli(ws_root, args[0], args[1:])
    sys.stdout.write((json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(payload, ensure_ascii=False, indent=2)) + "\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
