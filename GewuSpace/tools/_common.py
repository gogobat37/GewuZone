"""Shared cross-platform helpers for GewuSpace/tools/ and root gateway (`gewu`)."""
from __future__ import annotations
from contextlib import contextmanager
import copy
from datetime import datetime, timezone
import errno, hashlib, json, os, re, shutil, stat, subprocess, tempfile, threading, time, zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

_PARSE_CACHE_LOCK = threading.Lock()
_SPACE_MANIFEST_CACHE: Dict[str, Tuple[Tuple[int, int], Dict[str, Any]]] = {}
_SPACE_GOVERNANCE_CACHE: Dict[str, Tuple[Tuple[int, int], Dict[str, Any]]] = {}
_MAX_PARSE_CACHE = 64

SPACE_VERSION = "1.1.0"
VALID_HUMAN_CONTROL_LEVELS = ("delegated", "human_only")
DEFAULT_HUMAN_CONTROL_LEVEL = "delegated"
VALID_DOMAIN_FILES_GUARDS = ("off", "warn", "strict")
DOMAIN_FILES_GUARD_RANK = {"off": 0, "warn": 1, "strict": 2}
_DOMAIN_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
SKIP_SCAN_DIRS = frozenset({
    "GewuSpace", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor",
    "instances", "build", "dist", "logs", "backups", "deploy",
})
VOLUMES_CONFIG_REL = ".runtime/volumes-config.json"
_ABS_UNIX_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var|tmp|opt|etc|Volumes|mnt|data|srv|usr|Library)/[^\s\"'<>|，。；：、）】》」』]+"
)
_ABS_WIN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z]:(?:\\|/(?!/))|\\\\[^\\/\s]+\\)[^\s\"'<>|，。；：、）】》」』]+"
)
_PEP503_SEP_RE = re.compile(r"[-_.]+")
_FILE_ATTR_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
VALID_TIER3_ROLES = ("main", "reviewer", "worker", "*")
_DEFAULT_ANTI_EXFIL: Dict[str, int] = {
    "max_cards_per_query": 15,
    "max_lines_per_window": 250,
    "max_egress_bytes_per_min": 262144,
}


_TIER3_CLEAR_SYNONYMS = frozenset({"off", "none", "false", "0", "clear", "default", "no", "[]"})
_TIER3_ALL_SYNONYMS = frozenset({"*", "all", "any", "on", "true", "yes"})


def _parse_tier3_roles(raw: Any) -> List[str]:
    if raw is None:
        return []
    items: List[str] = []
    if isinstance(raw, str):
        s = raw.strip()
        if not s or s.lower() in _TIER3_CLEAR_SYNONYMS:
            return []
        if s.startswith("[") and s.endswith("]"):
            s = s[1:-1].strip()
            if not s:
                return []
        for tok in re.split(r"[,;\s+|]+", s):
            cleaned = _unquote_yaml_scalar(tok).strip()
            if cleaned:
                items.append(cleaned)
    elif isinstance(raw, (list, tuple)):
        for x in raw:
            if not isinstance(x, str):
                raise RuntimeError(f"E_INVALID_GOVERNANCE: anti_exfiltration.tier3_roles 元素须为字符串，收到 {x!r}")
            for tok in re.split(r"[,;\s+|]+", x.strip()):
                cleaned = _unquote_yaml_scalar(tok).strip()
                if cleaned:
                    items.append(cleaned)
    else:
        raise RuntimeError(f"E_INVALID_GOVERNANCE: anti_exfiltration.tier3_roles 须为角色列表，收到 {raw!r}")
    if not items or (len(items) == 1 and items[0].lower() in _TIER3_CLEAR_SYNONYMS):
        return []
    norm: List[str] = []
    for it in items:
        lo = it.lower()
        rl = "*" if lo in _TIER3_ALL_SYNONYMS else lo
        if rl not in VALID_TIER3_ROLES:
            raise RuntimeError(
                f"E_INVALID_GOVERNANCE: anti_exfiltration.tier3_roles 含非法角色 {it!r}（可选：main, reviewer, worker, all/* 或 off/none）"
            )
        if rl not in norm:
            norm.append(rl)
    return ["*"] if "*" in norm else norm


@contextmanager
def safe_temp_dir(prefix: str = "gw-", dir: Optional[str] = None) -> Iterator[str]:
    """Windows sandbox ACL-safe temporary directory: cleanup errors never abort callers."""
    tdir = tempfile.mkdtemp(prefix=prefix, dir=dir)
    try:
        yield tdir
    finally:
        try:
            shutil.rmtree(tdir)
        except OSError:
            try:
                if not os.path.islink(tdir):
                    os.chmod(tdir, 0o700)
            except OSError:
                pass
            try:
                for r_dir, dnames, fnames in os.walk(tdir, followlinks=False):
                    for dn in dnames:
                        dp = os.path.join(r_dir, dn)
                        if not os.path.islink(dp):
                            try:
                                os.chmod(dp, 0o700)
                            except OSError:
                                pass
                    for fn in fnames:
                        fp = os.path.join(r_dir, fn)
                        if not os.path.islink(fp):
                            try:
                                os.chmod(fp, 0o600)
                            except OSError:
                                pass
            except OSError:
                pass
            try:
                shutil.rmtree(tdir, ignore_errors=True)
            except OSError:
                pass


def detect_workspace_root(from_path: Path) -> Path:
    """Detect workspace root whether called from <root>, <root>/GewuSpace/tools, or legacy <root>/wstools."""
    here = from_path.resolve() if from_path.is_dir() else from_path.resolve().parent
    for cand in (here, here.parent, here.parent.parent):
        if (cand / "gewu").is_file() or (cand / "GewuSpace/SPACE.md").is_file():
            return cand.resolve()
    if here.name == "tools" and here.parent.name == "GewuSpace":
        return here.parent.parent.resolve()
    if here.name == "wstools":
        return here.parent.resolve()
    return here


def resolve_space_dir(ws_root: Path) -> Path:
    return ws_root.resolve() / "GewuSpace"


def resolve_tools_dir(ws_root: Path) -> Path:
    ws = ws_root.resolve()
    return (ws / "GewuSpace/tools") if (ws / "GewuSpace/tools").is_dir() else (ws / "wstools")


def resolve_packages_dir(ws_root: Path) -> Path:
    ws = ws_root.resolve()
    return (ws / "GewuSpace/packages") if (ws / "GewuSpace").exists() or (ws / "GewuSpace").is_symlink() else (ws / "packages")


def tools_rel_prefix(ws_root: Path) -> str:
    return "GewuSpace/tools" if (ws_root.resolve() / "GewuSpace/tools").is_dir() else "wstools"


def packages_rel_prefix(ws_root: Path) -> str:
    ws = ws_root.resolve()
    return "GewuSpace/packages" if ((ws / "GewuSpace").exists() or (ws / "GewuSpace").is_symlink()) else "packages"


def normalize_pep503(pkg_spec: str) -> str:
    base = re.split(r"[<>=!~\s\[]", str(pkg_spec or "").strip(), 1)[0].strip()
    return _PEP503_SEP_RE.sub("-", base).lower()


def _unquote_yaml_scalar(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded
        except json.JSONDecodeError:
            pass
        return s[1:-1]
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def parse_flat_yaml_lines(lines: Sequence[str]) -> Dict[str, Any]:
    """Parse flat YAML frontmatter/header supporting both indented and zero-indent list items."""
    fields: Dict[str, Any] = {}
    cur_list: Optional[str] = None
    for raw_line in lines:
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        stripped = raw_line.lstrip(" ")
        if cur_list and (stripped.startswith("- ") or stripped == "-"):
            item = stripped[1:].strip()
            if "#" in item and not (item.startswith('"') or item.startswith("'")):
                item = item.split("#", 1)[0].strip()
            item = _unquote_yaml_scalar(item)
            if item:
                fields[cur_list].append(item)
            continue
        cur_list = None
        if raw_line[0].isspace():
            continue
        m = re.match(r"^([a-z][a-z0-9_]*)\s*:\s*(.*?)\s*$", raw_line)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        if "#" in v and not (v.startswith('"') or v.startswith("'") or v.startswith("[")):
            v = v.split("#", 1)[0].strip()
        if not v:
            fields[k] = []
            cur_list = k
        elif v.startswith("[") and v.endswith("]"):
            try:
                arr = json.loads(v)
                if isinstance(arr, list):
                    fields[k] = [str(x).strip() for x in arr if str(x).strip()]
                    continue
            except json.JSONDecodeError:
                pass
            fields[k] = [_unquote_yaml_scalar(x) for x in v[1:-1].split(",") if _unquote_yaml_scalar(x)]
        else:
            fields[k] = _unquote_yaml_scalar(v)
    return fields


def read_space_manifest(ws_root: Path) -> Dict[str, Any]:
    """Parse GewuSpace/SPACE.md flat YAML header (unified single-space model, fail-closed on corrupt/symlink)."""
    sdir = resolve_space_dir(ws_root)
    if sdir.exists() and is_link_or_junction(sdir):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace 目录禁止为符号链接")
    sp = sdir / "SPACE.md"
    if sp.exists() and is_link_or_junction(sp):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace/SPACE.md 禁止为符号链接")
    if not sp.exists():
        return {}
    if not sp.is_file():
        raise RuntimeError("E_SPACE_MANIFEST_CORRUPT: GewuSpace/SPACE.md 须为普通文件")
    ckey = str(sp)
    try:
        st = sp.stat()
        sig = (int(st.st_mtime_ns), int(st.st_size))
    except OSError as exc:
        raise RuntimeError(f"E_SPACE_MANIFEST_CORRUPT: GewuSpace/SPACE.md 无法读取：{exc}") from exc
    with _PARSE_CACHE_LOCK:
        hit = _SPACE_MANIFEST_CACHE.get(ckey)
        if hit is not None and hit[0] == sig:
            return copy.deepcopy(hit[1])
    try:
        norm = sp.read_text("utf-8-sig").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"E_SPACE_MANIFEST_CORRUPT: GewuSpace/SPACE.md 无法读取：{exc}") from exc
    if not norm.startswith("---\n"):
        raise RuntimeError("E_SPACE_MANIFEST_CORRUPT: GewuSpace/SPACE.md 缺少合法 YAML 头起始标记")
    end = norm.find("\n---\n", 4)
    if end == -1:
        if norm.rstrip("\n").endswith("\n---"):
            end = norm.rfind("\n---")
        else:
            raise RuntimeError("E_SPACE_MANIFEST_CORRUPT: GewuSpace/SPACE.md 缺少合法 YAML 头结束标记")
    parsed = parse_flat_yaml_lines(norm[4:end].split("\n"))
    with _PARSE_CACHE_LOCK:
        if len(_SPACE_MANIFEST_CACHE) >= _MAX_PARSE_CACHE:
            _SPACE_MANIFEST_CACHE.pop(next(iter(_SPACE_MANIFEST_CACHE)), None)
        _SPACE_MANIFEST_CACHE[ckey] = (sig, copy.deepcopy(parsed))
    return parsed


def resolve_space_default_mount_mode(ws_root: Path) -> str:
    hdr = read_space_manifest(ws_root)
    if not hdr:
        return "rw"
    dmm = str(hdr.get("default_mount_mode") or "rw").strip().lower()
    if dmm not in ("ro", "rw"):
        raise RuntimeError(f"E_SPACE_MANIFEST_CORRUPT: SPACE.md default_mount_mode 非法值 {dmm!r}（仅允许 rw 或 ro）")
    return dmm


def resolve_effective_mount_mode(
    ws_root: Path,
    env: Optional[Mapping[str, str]] = None,
    cli_mm: Optional[str] = None,
) -> str:
    """Monotonic mount-mode resolution: SPACE.md default_mount_mode=ro or GEWU_MOUNT_MODE=ro can NEVER be loosened."""
    eff_env = os.environ if env is None else env
    space_dmm = resolve_space_default_mount_mode(ws_root)
    raw_env = str(eff_env.get("GEWU_MOUNT_MODE") or "").strip().lower()
    raw_cli = str(cli_mm or "").strip().lower()
    if space_dmm == "ro":
        if raw_env and raw_env != "ro":
            raise RuntimeError(
                f"E_MOUNT_MODE_ESCALATION: 空间 SPACE.md 已强制只读挂载（default_mount_mode=ro），禁止通过环境变量 GEWU_MOUNT_MODE={raw_env} 覆盖提权"
            )
        if raw_cli and raw_cli != "ro":
            raise RuntimeError(
                f"E_MOUNT_MODE_ESCALATION: 空间 SPACE.md 已强制只读挂载（default_mount_mode=ro），禁止通过 --mount-mode {raw_cli} 覆盖提权"
            )
        return "ro"
    if raw_env == "ro":
        if raw_cli and raw_cli != "ro":
            raise RuntimeError(
                f"E_MOUNT_MODE_ESCALATION: 环境已强制只读挂载（GEWU_MOUNT_MODE=ro），禁止通过 --mount-mode {raw_cli} 覆盖提权"
            )
        return "ro"
    return raw_cli or raw_env or "rw"


def read_space_governance(ws_root: Path) -> Dict[str, Any]:
    """Parse GewuSpace/policies/governance.yaml (fail-closed on symlink, unreadable, or malformed keys)."""
    sdir = resolve_space_dir(ws_root)
    if sdir.exists() and is_link_or_junction(sdir):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace 目录禁止为符号链接")
    pdir = sdir / "policies"
    if pdir.exists() and is_link_or_junction(pdir):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace/policies 目录禁止为符号链接")
    gp = pdir / "governance.yaml"
    if gp.exists() and is_link_or_junction(gp):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace/policies/governance.yaml 禁止为符号链接")
    if not gp.exists():
        return {}
    if not gp.is_file():
        raise RuntimeError("E_GOVERNANCE_CORRUPT: GewuSpace/policies/governance.yaml 须为普通文件")
    gkey = str(gp)
    try:
        gst = gp.stat()
        gsig = (int(gst.st_mtime_ns), int(gst.st_size))
    except OSError as exc:
        raise RuntimeError(f"E_GOVERNANCE_CORRUPT: GewuSpace/policies/governance.yaml 无法读取：{exc}") from exc
    with _PARSE_CACHE_LOCK:
        ghit = _SPACE_GOVERNANCE_CACHE.get(gkey)
        if ghit is not None and ghit[0] == gsig:
            return copy.deepcopy(ghit[1])
    try:
        lines = gp.read_text("utf-8-sig").replace("\r\n", "\n").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"E_GOVERNANCE_CORRUPT: GewuSpace/policies/governance.yaml 无法读取：{exc}") from exc
    out: Dict[str, Any] = {}
    anti: Dict[str, Any] = {}
    dom_hcl: Dict[str, str] = {}
    has_dom_hcl = False
    audit_doms: List[str] = []
    has_audit_doms = False
    in_anti = False
    in_dom_hcl = False
    in_audit_doms = False
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if in_audit_doms and raw[0] in (" ", "\t"):
            st_a = raw.strip()
            if not st_a.startswith("- "):
                raise RuntimeError(f"E_GOVERNANCE_CORRUPT: governance.yaml audit_readonly_domains 存在非法列表项 {raw!r}")
            it_a = _unquote_yaml_scalar(st_a[2:].split("#", 1)[0] if ("#" in st_a[2:] and not st_a[2:].strip().startswith(('"', "'"))) else st_a[2:])
            if it_a:
                audit_doms.append(it_a)
            continue
        in_audit_doms = False
        if in_dom_hcl and raw[0] in (" ", "\t"):
            m_dh = re.match(r"^\s+([A-Za-z][A-Za-z0-9_-]{0,63})\s*:\s*(.*?)\s*$", raw)
            if not m_dh:
                raise RuntimeError(f"E_GOVERNANCE_CORRUPT: governance.yaml domain_human_control_levels 存在非法行 {raw!r}")
            dk_s, dv_raw = m_dh.group(1), m_dh.group(2)
            if "#" in dv_raw and not (dv_raw.startswith('"') or dv_raw.startswith("'")):
                dv_raw = dv_raw.split("#", 1)[0]
            dom_hcl[dk_s] = _unquote_yaml_scalar(dv_raw).strip().lower()
            continue
        in_dom_hcl = False
        if in_anti and raw[0] in (" ", "\t"):
            st_anti = raw.strip()
            if st_anti.startswith("- ") or st_anti == "-":
                if "tier3_roles" not in anti or not isinstance(anti.get("tier3_roles"), list):
                    raise RuntimeError(f"E_GOVERNANCE_CORRUPT: governance.yaml anti_exfiltration 存在非法列表项 {raw!r}")
                it_r = st_anti[1:].strip()
                if "#" in it_r and not (it_r.startswith('"') or it_r.startswith("'")):
                    it_r = it_r.split("#", 1)[0].strip()
                it_c = _unquote_yaml_scalar(it_r)
                if it_c:
                    anti["tier3_roles"].append(it_c)
                continue
            m_sub = re.match(r"^\s+([a-z][a-z0-9_]*)\s*:\s*(.*?)\s*$", raw)
            if not m_sub:
                raise RuntimeError(f"E_GOVERNANCE_CORRUPT: governance.yaml anti_exfiltration 存在非法行 {raw!r}")
            sk = m_sub.group(1)
            sv_raw = m_sub.group(2).strip()
            if "#" in sv_raw and not (sv_raw.startswith('"') or sv_raw.startswith("'") or sv_raw.startswith("[")):
                sv_raw = sv_raw.split("#", 1)[0].strip()
            if sk == "tier3_roles":
                anti[sk] = [] if not sv_raw else _parse_tier3_roles(sv_raw)
                continue
            sv = _unquote_yaml_scalar(sv_raw)
            anti[sk] = int(sv) if re.fullmatch(r"\d+", sv) else sv
            continue
        in_anti = False
        m_top = re.match(r"^([a-z][a-z0-9_]*)\s*:\s*(.*?)\s*$", raw)
        if not m_top:
            raise RuntimeError(f"E_GOVERNANCE_CORRUPT: governance.yaml 存在非法配置行 {raw!r}")
        k, v = m_top.group(1), m_top.group(2).strip()
        if "#" in v and not (v.startswith('"') or v.startswith("'") or v.startswith("{") or v.startswith("[")):
            v = v.split("#", 1)[0].strip()
        if k == "domain_human_control_levels":
            has_dom_hcl = True
            if not v:
                in_dom_hcl = True
                continue
            if v.startswith("{") and v.endswith("}"):
                for pair in v[1:-1].split(","):
                    if not pair.strip():
                        continue
                    if ":" not in pair:
                        raise RuntimeError(f"E_GOVERNANCE_CORRUPT: governance.yaml domain_human_control_levels 内联映射非法：{pair!r}")
                    dk_r, dv_r = pair.split(":", 1)
                    dom_hcl[_unquote_yaml_scalar(dk_r).strip()] = _unquote_yaml_scalar(dv_r).strip().lower()
                continue
            raise RuntimeError(f"E_GOVERNANCE_CORRUPT: domain_human_control_levels 须为映射结构，收到 {v!r}")
        if k == "audit_readonly_domains":
            has_audit_doms = True
            if not v:
                in_audit_doms = True
                continue
            if v.startswith("[") and v.endswith("]"):
                for item in v[1:-1].split(","):
                    ic = _unquote_yaml_scalar(item)
                    if ic:
                        audit_doms.append(ic)
                continue
            raise RuntimeError(f"E_GOVERNANCE_CORRUPT: audit_readonly_domains 须为字符串列表，收到 {v!r}")
        if k == "anti_exfiltration":
            if not v:
                in_anti = True
                continue
            if v.startswith("{") and v.endswith("}"):
                for pair in v[1:-1].split(","):
                    if not pair.strip():
                        continue
                    if ":" not in pair:
                        raise RuntimeError(f"E_GOVERNANCE_CORRUPT: governance.yaml anti_exfiltration 内联映射非法：{pair!r}")
                    sk, sv_r = pair.split(":", 1)
                    sk_c = _unquote_yaml_scalar(sk)
                    sv_c = _unquote_yaml_scalar(sv_r)
                    anti[sk_c] = int(sv_c) if re.fullmatch(r"\d+", sv_c) else sv_c
                continue
            raise RuntimeError(f"E_GOVERNANCE_CORRUPT: anti_exfiltration 须为映射结构，收到 {v!r}")
        v_clean = _unquote_yaml_scalar(v)
        if v_clean.lower() in ("true", "false"):
            out[k] = v_clean.lower() == "true"
        elif re.fullmatch(r"\d+", v_clean):
            out[k] = int(v_clean)
        else:
            out[k] = v_clean
    if anti:
        out["anti_exfiltration"] = anti
    if has_audit_doms:
        for ad in audit_doms:
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", ad):
                raise RuntimeError(f"E_INVALID_GOVERNANCE: audit_readonly_domains 含非法域标识 {ad!r}")
        out["audit_readonly_domains"] = list(dict.fromkeys(audit_doms))
    if "identity_mode" in out and str(out["identity_mode"]).strip().lower() not in ("enforce", "remind", "auto"):
        raise RuntimeError(f"E_INVALID_GOVERNANCE: identity_mode 非法值 {out['identity_mode']!r}")
    if "acl_mode" in out and str(out["acl_mode"]).strip().lower() not in ("off", "isolate", "strict"):
        raise RuntimeError(f"E_INVALID_GOVERNANCE: acl_mode 非法值 {out['acl_mode']!r}")
    if "domain_files_guard" in out:
        dfg_v = str(out["domain_files_guard"]).strip().lower()
        if dfg_v not in VALID_DOMAIN_FILES_GUARDS:
            raise RuntimeError(f"E_INVALID_GOVERNANCE: domain_files_guard 非法值 {out['domain_files_guard']!r}（仅允许 off | warn | strict）")
        out["domain_files_guard"] = dfg_v
    if "human_control_level" in out:
        hcl_v = str(out["human_control_level"]).strip().lower()
        if hcl_v not in VALID_HUMAN_CONTROL_LEVELS:
            raise RuntimeError(f"E_INVALID_GOVERNANCE: human_control_level 非法值 {out['human_control_level']!r}（仅允许 delegated | human_only）")
        out["human_control_level"] = hcl_v
    if has_dom_hcl:
        clean_dh: Dict[str, str] = {}
        for dk, dv in dom_hcl.items():
            if not _DOMAIN_KEY_RE.fullmatch(dk):
                raise RuntimeError(f"E_INVALID_GOVERNANCE: domain_human_control_levels 含非法域标识 {dk!r}")
            if dv not in VALID_HUMAN_CONTROL_LEVELS:
                raise RuntimeError(f"E_INVALID_GOVERNANCE: domain_human_control_levels.{dk} 非法值 {dv!r}（仅允许 delegated | human_only）")
            clean_dh[dk] = dv
        out["domain_human_control_levels"] = clean_dh
    for bk in ("require_badge", "require_sealed_releases"):
        if bk in out and not isinstance(out[bk], bool):
            raise RuntimeError(f"E_INVALID_GOVERNANCE: {bk} 须为布尔值，收到 {out[bk]!r}")
    for ak, aval in list(anti.items()):
        if ak == "tier3_roles":
            t3_clean = _parse_tier3_roles(aval)
            if t3_clean:
                anti["tier3_roles"] = t3_clean
            else:
                anti.pop("tier3_roles", None)
        else:
            _coerce_positive_int(aval, _DEFAULT_ANTI_EXFIL.get(ak, 1), ak)
    with _PARSE_CACHE_LOCK:
        if len(_SPACE_GOVERNANCE_CACHE) >= _MAX_PARSE_CACHE:
            _SPACE_GOVERNANCE_CACHE.pop(next(iter(_SPACE_GOVERNANCE_CACHE)), None)
        _SPACE_GOVERNANCE_CACHE[gkey] = (gsig, copy.deepcopy(out))
    return out


def _coerce_positive_int(raw: Any, default_val: int, field_name: str) -> int:
    if raw is None:
        return default_val
    if isinstance(raw, bool) or not re.fullmatch(r"\d+", str(raw).strip()) or int(str(raw).strip()) < 1:
        raise RuntimeError(f"E_INVALID_GOVERNANCE: anti_exfiltration.{field_name} 须为正整数，收到 {raw!r}")
    return int(str(raw).strip())


def _coerce_strict_bool(raw: Any, field_name: str) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        vl = raw.strip().lower()
        if vl in ("true", "on", "1", "yes"):
            return True
        if vl in ("false", "off", "0", "no"):
            return False
    raise RuntimeError(f"E_INVALID_GOVERNANCE: {field_name} 须为布尔值，收到 {raw!r}")


def write_space_governance(ws_root: Path, updates: Mapping[str, Any]) -> Dict[str, Any]:
    """Atomically and lock-safely update GewuSpace/policies/governance.yaml when GewuSpace/ exists."""
    ws = ws_root.resolve()
    sdir = resolve_space_dir(ws)
    if sdir.exists() and is_link_or_junction(sdir):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace 目录禁止为符号链接")
    if not sdir.is_dir():
        return {}
    pdir = sdir / "policies"
    if pdir.exists() and is_link_or_junction(pdir):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace/policies 目录禁止为符号链接")
    rt = ws / ".runtime"
    if rt.exists() and is_link_or_junction(rt):
        raise RuntimeError("E_SYMLINK_REFUSED: .runtime 目录禁止为符号链接")
    lock_p = rt / "space-governance.lock"
    with file_lock(lock_p):
        cur = read_space_governance(ws)
        raw_cur_anti = cur.get("anti_exfiltration") if isinstance(cur.get("anti_exfiltration"), Mapping) else {}
        anti_merged: Dict[str, Any] = {**_DEFAULT_ANTI_EXFIL, **dict(raw_cur_anti)}
        if isinstance(updates.get("anti_exfiltration"), Mapping):
            anti_merged.update(updates["anti_exfiltration"])
        max_cards = _coerce_positive_int(anti_merged.get("max_cards_per_query"), 15, "max_cards_per_query")
        max_lines = _coerce_positive_int(anti_merged.get("max_lines_per_window"), 250, "max_lines_per_window")
        max_bytes = _coerce_positive_int(anti_merged.get("max_egress_bytes_per_min"), 262144, "max_egress_bytes_per_min")
        t3_roles = _parse_tier3_roles(anti_merged.get("tier3_roles")) if "tier3_roles" in anti_merged else []
        t3_block = ("  tier3_roles: [" + ", ".join(f'"{r}"' for r in t3_roles) + "]\n") if t3_roles else ""
        raw_id_m = updates["identity_mode"] if "identity_mode" in updates else cur.get("identity_mode", "auto")
        id_mode = str(raw_id_m).strip().lower()
        if id_mode not in ("enforce", "remind", "auto"):
            raise RuntimeError(f"E_INVALID_GOVERNANCE: identity_mode 取值须为 enforce | remind | auto，收到 {raw_id_m!r}")
        raw_rb = updates["require_badge"] if "require_badge" in updates else cur.get("require_badge", False)
        req_badge = _coerce_strict_bool(raw_rb, "require_badge")
        raw_acl_m = updates["acl_mode"] if "acl_mode" in updates else cur.get("acl_mode", "off")
        acl_mode = str(raw_acl_m).strip().lower()
        if acl_mode not in ("off", "isolate", "strict"):
            raise RuntimeError(f"E_INVALID_GOVERNANCE: acl_mode 取值须为 off | isolate | strict，收到 {raw_acl_m!r}")
        raw_hcl = updates["human_control_level"] if "human_control_level" in updates else cur.get("human_control_level", DEFAULT_HUMAN_CONTROL_LEVEL)
        hcl = str(raw_hcl).strip().lower()
        if hcl not in VALID_HUMAN_CONTROL_LEVELS:
            raise RuntimeError(f"E_INVALID_GOVERNANCE: human_control_level 取值须为 delegated | human_only，收到 {raw_hcl!r}")
        dom_hcl_merged: Dict[str, str] = dict(cur.get("domain_human_control_levels") or {}) if isinstance(cur.get("domain_human_control_levels"), Mapping) else {}
        if "domain_human_control_levels" in updates:
            upd_dh = updates["domain_human_control_levels"]
            if not isinstance(upd_dh, Mapping):
                raise RuntimeError(f"E_INVALID_GOVERNANCE: domain_human_control_levels 须为映射结构，收到 {upd_dh!r}")
            for dk_raw, dv_raw in upd_dh.items():
                dk = str(dk_raw or "").strip()
                if not _DOMAIN_KEY_RE.fullmatch(dk):
                    raise RuntimeError(f"E_INVALID_GOVERNANCE: domain_human_control_levels 含非法域标识 {dk_raw!r}")
                if dv_raw is None or str(dv_raw).strip().lower() in ("", "inherit", "default", "none"):
                    dom_hcl_merged.pop(dk, None)
                    continue
                dv = str(dv_raw).strip().lower()
                if dv not in VALID_HUMAN_CONTROL_LEVELS:
                    raise RuntimeError(f"E_INVALID_GOVERNANCE: domain_human_control_levels.{dk} 取值须为 delegated | human_only | inherit，收到 {dv_raw!r}")
                dom_hcl_merged[dk] = dv
        if dom_hcl_merged:
            dom_hcl_block = "domain_human_control_levels:\n" + "".join(
                f'  {dk}: "{dom_hcl_merged[dk]}"\n' for dk in sorted(dom_hcl_merged)
            )
        else:
            dom_hcl_block = "domain_human_control_levels: {}\n"
        raw_rs = updates["require_sealed_releases"] if "require_sealed_releases" in updates else cur.get("require_sealed_releases", False)
        req_sealed = _coerce_strict_bool(raw_rs, "require_sealed_releases")
        raw_dfg = updates["domain_files_guard"] if "domain_files_guard" in updates else cur.get("domain_files_guard", "off")
        dfg_val = str(raw_dfg or "off").strip().lower()
        if dfg_val not in VALID_DOMAIN_FILES_GUARDS:
            raise RuntimeError(f"E_INVALID_GOVERNANCE: domain_files_guard 取值须为 off | warn | strict，收到 {raw_dfg!r}")
        dfg_block = f'domain_files_guard: "{dfg_val}"\n' if (dfg_val != "off" or "domain_files_guard" in updates or "domain_files_guard" in cur) else ""
        raw_aud = updates["audit_readonly_domains"] if "audit_readonly_domains" in updates else cur.get("audit_readonly_domains")
        aud_block = ""
        if raw_aud is not None:
            if not isinstance(raw_aud, list) or any(not isinstance(x, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", x.strip()) for x in raw_aud):
                raise RuntimeError(f"E_INVALID_GOVERNANCE: audit_readonly_domains 须为合法域标识列表，收到 {raw_aud!r}")
            aud_clean = list(dict.fromkeys(x.strip() for x in raw_aud if x.strip()))
            aud_block = "audit_readonly_domains: [" + ", ".join(f'"{x}"' for x in aud_clean) + "]\n"
        yaml_txt = (
            'schema: "gewu.governance/v1"\n'
            f'identity_mode: "{id_mode}"\n'
            f"require_badge: {'true' if req_badge else 'false'}\n"
            f'acl_mode: "{acl_mode}"\n'
            f'human_control_level: "{hcl}"\n'
            f"{dom_hcl_block}"
            f"require_sealed_releases: {'true' if req_sealed else 'false'}\n"
            f"{dfg_block}"
            f"{aud_block}\n"
            "anti_exfiltration:\n"
            f"  max_cards_per_query: {max_cards}\n"
            f"  max_lines_per_window: {max_lines}\n"
            f"  max_egress_bytes_per_min: {max_bytes}\n"
            f"{t3_block}"
        )
        gp = pdir / "governance.yaml"
        atomic_write_text(gp, yaml_txt)
        with _PARSE_CACHE_LOCK:
            _SPACE_GOVERNANCE_CACHE.pop(str(gp), None)
        return read_space_governance(ws)


def is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    if os.name == "nt":
        isj = getattr(os.path, "isjunction", None)
        if callable(isj):
            try:
                if isj(path):
                    return True
            except OSError:
                pass
        try:
            st = os.lstat(path)
            if bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTR_REPARSE):
                return True
        except OSError:
            pass
    return False


def _decode_native_bytes(raw: Any) -> str:
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    for enc in ("utf-8", "oem", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def read_link_target(path: Path) -> str:
    try:
        raw = os.readlink(path)
    except OSError:
        return ""
    for pref in ("\\\\?\\", "\\??\\"):
        if raw.startswith(pref):
            raw = raw[len(pref):]
            break
    return raw.replace("\\", "/")


def remove_link_or_junction(path: Path) -> None:
    if os.name == "nt" and is_link_or_junction(path):
        isj = getattr(os.path, "isjunction", None)
        if path.is_dir() or (callable(isj) and isj(path)):
            os.rmdir(path)
            return
        try:
            path.unlink()
            return
        except PermissionError:
            os.rmdir(path)
            return
    path.unlink()


def create_dir_link(link_path: Path, target_rel: Path, target_abs: Path) -> str:
    try:
        link_path.symlink_to(target_rel, target_is_directory=True)
        return "symlink"
    except OSError:
        if os.name != "nt":
            raise
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_abs)],
            capture_output=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not is_link_or_junction(link_path):
            err_msg = _decode_native_bytes(proc.stderr or proc.stdout).strip()
            raise OSError(f"mklink /J 失败：{err_msg}")
        return "junction"


def rename_with_retry(src: Path, dst: Path, *, attempts: int = 10, delay: float = 0.05) -> None:
    for attempt in range(attempts):
        try:
            src.rename(dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt + 1 >= attempts:
                raise
            time.sleep(min(delay * (attempt + 1), 0.5))


def ensure_portable_git_on_path(ws_root: Path, env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    target_env = dict(os.environ if env is None else env)
    if os.name != "nt":
        return target_env
    git_cmd = (ws_root.resolve() / ".runtime/install-env/git/cmd")
    if (git_cmd / "git.exe").is_file() and not is_link_or_junction(git_cmd):
        cur_path = target_env.get("PATH", "")
        git_cmd_s = str(git_cmd)
        parts_cf = {p.strip().casefold() for p in cur_path.split(os.pathsep) if p.strip()}
        if git_cmd_s.casefold() not in parts_cf:
            target_env["PATH"] = git_cmd_s + (os.pathsep + cur_path if cur_path else "")
    return target_env


def fsync_dir_best_effort(dir_path: Path) -> None:
    if os.name == "nt" or not hasattr(os, "O_RDONLY"):
        return
    dfd = -1
    try:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        dfd = os.open(str(dir_path), flags)
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        if dfd >= 0:
            try:
                os.close(dfd)
            except OSError:
                pass


def atomic_write_text(path: Path, content: str, *, mode: int = 0o644) -> None:
    if is_link_or_junction(path):
        raise RuntimeError(f"E_SYMLINK_REFUSED: 拒绝写入符号链接 '{path.name}'")
    eff_mode = mode
    if path.exists():
        try:
            cur_m = stat.S_IMODE(path.lstat().st_mode)
            if cur_m & 0o111:
                eff_mode = cur_m
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gw-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(content)
            fp.flush()
            os.fsync(fp.fileno())
        try:
            os.chmod(tmp, eff_mode)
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
        fsync_dir_best_effort(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def acquire_posix_flock_bounded(fd: int, *, timeout_sec: float = 10.0, lock_name: str = "lock") -> None:
    import fcntl
    deadline = time.monotonic() + max(0.05, float(timeout_sec))
    delay = 0.005
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, getattr(errno, "EWOULDBLOCK", errno.EAGAIN)):
                raise
            if time.monotonic() >= deadline:
                raise RuntimeError(f"E_LOCK_TIMEOUT: 获取文件锁超时 '{lock_name}'") from exc
            time.sleep(delay)
            delay = min(0.05, delay * 1.5)


@contextmanager
def file_lock(lock_path: Path, *, timeout_sec: float = 10.0) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if is_link_or_junction(lock_path):
        raise RuntimeError(f"E_SYMLINK_REFUSED: 锁文件禁止符号链接 '{lock_path.name}'")
    with lock_path.open("a+b") as fp:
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
            acquire_posix_flock_bounded(fp.fileno(), timeout_sec=timeout_sec, lock_name=lock_path.name)
            try:
                yield
            finally:
                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


def zip_limits(env: Optional[Mapping[str, str]] = None) -> Tuple[int, int, int, int]:
    eff_env = os.environ if env is None else env

    def _env_int(name: str, default: int) -> int:
        raw = str(eff_env.get(name) or "").strip()
        try:
            v = int(raw) if raw else default
            return min(default, max(1, v))
        except ValueError:
            return default

    return (
        _env_int("GEWU_ZIP_MAX_FILES", 5000),
        _env_int("GEWU_ZIP_MAX_FILE_BYTES", 64 * 1024 * 1024),
        _env_int("GEWU_ZIP_MAX_TOTAL_BYTES", 512 * 1024 * 1024),
        _env_int("GEWU_ZIP_MAX_RATIO", 100),
    )


def safe_extract_zip(
    zip_path: Path,
    dst_dir: Path,
    *,
    allow_exec_scripts: bool = False,
    label: str = "压缩包",
) -> Tuple[int, Set[str]]:
    max_files, max_file_bytes, max_total_bytes, max_ratio = zip_limits()
    dst_dir.mkdir(parents=True, exist_ok=True)
    if is_link_or_junction(dst_dir):
        raise RuntimeError("E_ZIP_SLIP_BLOCKED: 解压目标目录禁止为符号链接")
    dst_real = dst_dir.resolve()
    members: Set[str] = set()
    file_count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: {label}条目数超出上限（{len(infos)} > {max_files}）")
        seen_paths: Set[str] = set()
        declared_total = 0
        for zi in infos:
            name = zi.filename
            if not name or "\\" in name or ":" in name or "\x00" in name or name.startswith("/"):
                raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 非法压缩包路径 '{name}'")
            pp = PurePosixPath(name)
            parts = pp.parts
            if not parts or any(p in ("..", ".") for p in parts):
                raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 检出 '..' 路径穿越条目 '{name}'")
            norm_rel = pp.as_posix().rstrip("/").casefold()
            if norm_rel in seen_paths:
                raise RuntimeError(f"E_ZIP_DUPLICATE_ENTRY: 压缩包包含重复或大小写冲突条目 '{pp.as_posix()}'")
            seen_paths.add(norm_rel)
            unix_mode = (zi.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 压缩包内禁止包含符号链接条目 '{name}'")
            if unix_mode not in (0, 0o100000, 0o040000):
                raise RuntimeError(f"E_ZIP_SPECIAL_FILE_BLOCKED: 压缩包内禁止包含特殊设备或管道条目 '{name}'（mode={oct(unix_mode)}）")
            if not zi.is_dir() and unix_mode != 0o040000:
                if zi.file_size > max_file_bytes:
                    raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: 条目 '{name}' 声明大小超出单文件上限（{zi.file_size} > {max_file_bytes}）")
                declared_total += zi.file_size
                if declared_total > max_total_bytes:
                    raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: {label}声明总大小超出上限（{declared_total} > {max_total_bytes}）")
                if zi.file_size >= 1024 * 1024 or (zi.compress_size == 0 and zi.file_size > 0):
                    if zi.compress_size <= 0 or (zi.file_size / zi.compress_size) > max_ratio:
                        raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: 条目 '{name}' 压缩比异常超限（>{max_ratio}:1）")

        actual_total = 0
        for zi in infos:
            pp = PurePosixPath(zi.filename)
            parts = pp.parts
            members.add(zi.filename)
            members.add(pp.as_posix())
            cur = dst_dir
            for pt in parts[:-1]:
                cur = cur / pt
                if cur.exists() and is_link_or_junction(cur):
                    raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 解压路径含符号链接 '{zi.filename}'")
            out_p = dst_dir.joinpath(*parts)
            if out_p.exists() and is_link_or_junction(out_p):
                raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 解压目标为符号链接 '{zi.filename}'")
            out_real = out_p.resolve()
            if out_real != dst_real and dst_real not in out_real.parents:
                raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 解压路径越出目标目录 '{zi.filename}'")
            unix_mode = (zi.external_attr >> 16) & 0o170000
            if zi.is_dir() or unix_mode == 0o040000:
                out_p.mkdir(parents=True, exist_ok=True)
                continue
            out_p.parent.mkdir(parents=True, exist_ok=True)
            file_written = 0
            with zf.open(zi, "r") as src_f, out_p.open("wb") as dst_f:
                while True:
                    chunk = src_f.read(65536)
                    if not chunk:
                        break
                    file_written += len(chunk)
                    actual_total += len(chunk)
                    if file_written > max_file_bytes:
                        raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: 条目 '{zi.filename}' 实际解压大小超出单文件上限（{max_file_bytes} 字节）")
                    if actual_total > max_total_bytes:
                        raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: {label}实际解压总大小超出上限（{max_total_bytes} 字节）")
                    dst_f.write(chunk)
            perm = (zi.external_attr >> 16) & 0o777
            is_exec_name = out_p.name in ("gewu", "gewu_pkg", "set_volumes") or out_p.suffix in (".sh", ".command", ".cmd")
            mode_bits = 0o755 if (allow_exec_scripts and (perm & 0o111) and is_exec_name) else 0o644
            try:
                os.chmod(out_p, mode_bits)
            except OSError:
                pass
            file_count += 1
    return file_count, members


def _volumes_cfg_path(ws_root: Path) -> Path:
    rt = ws_root / ".runtime"
    if rt.exists() and is_link_or_junction(rt):
        raise RuntimeError("E_SYMLINK_REFUSED: .runtime 禁止符号链接")
    cf = rt / "volumes-config.json"
    if cf.exists() and is_link_or_junction(cf):
        raise RuntimeError("E_SYMLINK_REFUSED: .runtime/volumes-config.json 禁止符号链接")
    return cf


def read_volumes_config(ws_root: Path) -> Dict[str, Any]:
    cf = _volumes_cfg_path(ws_root)
    if not cf.exists():
        return {}
    if not cf.is_file():
        raise RuntimeError("E_VOLUMES_CONFIG_CORRUPT: .runtime/volumes-config.json 须为普通文件，拒绝回退默认数据卷")
    try:
        obj = json.loads(cf.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"E_VOLUMES_CONFIG_CORRUPT: .runtime/volumes-config.json 损坏或无法解析，拒绝回退默认数据卷：{exc}") from exc
    if not isinstance(obj, dict):
        raise RuntimeError("E_VOLUMES_CONFIG_CORRUPT: .runtime/volumes-config.json 顶层须为 JSON 对象，拒绝回退默认数据卷")
    if "volumes_dir" in obj and obj["volumes_dir"] is not None and not isinstance(obj["volumes_dir"], str):
        raise RuntimeError("E_VOLUMES_CONFIG_CORRUPT: .runtime/volumes-config.json 字段 volumes_dir 须为字符串")
    return obj


_OS_MOUNT_SYMLINKS = frozenset({"/var", "/tmp", "/etc", "/home", "/data", "/Volumes"})


def _assert_no_volume_link_chain(target_path: Path, *, err_label: str) -> None:
    cand_abs = Path(os.path.abspath(str(target_path)))
    if cand_abs.exists() and is_link_or_junction(cand_abs):
        raise RuntimeError(f"E_SYMLINK_REFUSED: {err_label}禁止符号链接")
    for anc in cand_abs.parents:
        if str(anc) in _OS_MOUNT_SYMLINKS:
            continue
        if anc.exists() and is_link_or_junction(anc):
            raise RuntimeError(f"E_SYMLINK_REFUSED: {err_label}路径组件禁止包含符号链接 '{anc.name}'")


_PROTECTED_WS_VOLUME_DIRS = frozenset({"GewuSpace", "GewuWeb", "wstools", "packages", "packs", "vendor", "backups"})


def validate_volume_map_target(
    ws_root: Path,
    cand_path: Path,
    *,
    err_label: str = "GEWU_VOLUME_MAP 数据卷根目录",
) -> Path:
    """Validate that a volume-map target avoids symlinks, workspace root/ancestors, and protected code/control-plane dirs."""
    ws_real = ws_root.resolve()
    _assert_no_volume_link_chain(cand_path, err_label=err_label)
    ep_real = cand_path.resolve()
    is_real_ws = (ws_real / "GewuSpace").exists() or (ws_real / "gewu").is_file() or (ws_real / "AGENTS.md").is_file()
    if ep_real in ws_real.parents or (ep_real == ws_real and is_real_ws):
        raise RuntimeError(f"E_INVALID_VOLUMES_TARGET: {err_label}禁止指向工作区根或其祖先目录")
    if ws_real in ep_real.parents:
        rel_in = ep_real.relative_to(ws_real)
        top_seg = rel_in.parts[0] if rel_in.parts else ""
        top_dir = ws_real / top_seg if top_seg else ws_real
        if (
            not top_seg
            or top_seg.startswith(".")
            or top_seg in _PROTECTED_WS_VOLUME_DIRS
            or (top_dir / "DOMAIN.md").is_file()
            or (top_dir / "domain.yaml").is_file()
            or (top_dir / "runtime").is_dir()
        ):
            raise RuntimeError(
                f"E_INVALID_VOLUMES_TARGET: {err_label}禁止指向工作区受保护控制面或业务域代码目录 '{top_seg}'"
            )
    return ep_real


def _format_volume_display_path(ws_real: Path, vbase_real: Path) -> str:
    if vbase_real == (ws_real / "volumes").resolve():
        return "volumes"
    if ws_real in vbase_real.parents:
        return vbase_real.relative_to(ws_real).as_posix()
    return "vol://"


def resolve_volumes_info(
    ws_root: Path,
    env: Optional[Mapping[str, str]] = None,
    domain_id: str = "",
) -> Tuple[Path, str, str]:
    """Return (resolved_volumes_base, source, display_rel_path)."""
    ws_real = ws_root.resolve()
    eff_env = os.environ if env is None else env
    emap = str(eff_env.get("GEWU_VOLUME_MAP") or "").strip()
    if emap:
        try:
            mp = json.loads(emap)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 不是合法 JSON，拒绝回退默认数据卷：{exc}") from exc
        if not isinstance(mp, dict):
            raise RuntimeError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 须为 JSON 对象映射，拒绝回退默认数据卷")
        if (domain_id and domain_id in mp) or "*" in mp:
            raw_val = mp.get(domain_id) if (domain_id and domain_id in mp) else mp["*"]
            if not isinstance(raw_val, str) or not raw_val.strip():
                raise RuntimeError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 映射值须为非空路径字符串")
            raw_e = raw_val.strip()
            ep = Path(raw_e) if Path(raw_e).is_absolute() else (ws_real / raw_e)
            ep_real = validate_volume_map_target(ws_real, ep, err_label="GEWU_VOLUME_MAP 数据卷根目录")
            return ep_real, "env", _format_volume_display_path(ws_real, ep_real)

    cfg = read_volumes_config(ws_real)
    raw_v = str(cfg.get("volumes_dir") or "").strip()
    if raw_v:
        vp = Path(raw_v) if Path(raw_v).is_absolute() else (ws_real / raw_v)
        _assert_no_volume_link_chain(vp, err_label="配置的数据卷根目录")
        vp_real = vp.resolve()
        return vp_real, "config", _format_volume_display_path(ws_real, vp_real)

    if str(eff_env.get("GEWU_RUNTIME_MODE") or "").strip().lower() == "container":
        raw_c = str(eff_env.get("GEWU_DATA_ROOT") or "").strip()
        if raw_c:
            cp = Path(raw_c) if Path(raw_c).is_absolute() else (ws_real / raw_c)
            cp_real = validate_volume_map_target(ws_real, cp, err_label="容器数据卷根目录")
            return cp_real, "container_env", _format_volume_display_path(ws_real, cp_real)

    def_v = ws_real / "volumes"
    if def_v.exists() and is_link_or_junction(def_v):
        raise RuntimeError("E_SYMLINK_REFUSED: 本地 volumes 目录禁止符号链接")
    return def_v.resolve(), "default", "volumes"


def resolve_volumes_root(
    ws_root: Path,
    env: Optional[Mapping[str, str]] = None,
    domain_id: str = "",
) -> Path:
    vbase, _, _ = resolve_volumes_info(ws_root, env, domain_id)
    return vbase


def build_volume_map_json(ws_root: Path, env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Return GEWU_VOLUME_MAP JSON string when external volumes are configured and env hasn't overridden it."""
    eff_env = os.environ if env is None else env
    if str(eff_env.get("GEWU_VOLUME_MAP") or "").strip():
        return str(eff_env["GEWU_VOLUME_MAP"]).strip()
    vbase, src, _ = resolve_volumes_info(ws_root, eff_env)
    if src == "config":
        return json.dumps({"*": str(vbase)}, ensure_ascii=False)
    return None


def _online_domain_ids(ws_root: Path) -> List[str]:
    out: List[str] = []
    for child in sorted(ws_root.iterdir()):
        if not child.is_dir() or is_link_or_junction(child) or child.name.startswith(".") or child.name in SKIP_SCAN_DIRS:
            continue
        dmd = child / "DOMAIN.md"
        if dmd.is_file() and not is_link_or_junction(dmd):
            m = re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', dmd.read_text("utf-8", errors="ignore")[:2048], re.M)
            out.append(m.group(1) if m else child.name)
        elif (child / "domain.yaml").is_file():
            out.append(child.name)
    return sorted(dict.fromkeys(out))


def get_volumes_status(ws_root: Path, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    ws_real = ws_root.resolve()
    vbase, src, disp = resolve_volumes_info(ws_real, env)
    dom_vols: List[str] = []
    if vbase.is_dir() and not is_link_or_junction(vbase):
        dom_vols = sorted(
            p.name for p in vbase.iterdir()
            if p.is_dir() and not is_link_or_junction(p) and p.name.endswith("-data")
        )
    return {
        "schema": "gewu.volumes-config/1",
        "ok": True,
        "action": "volumes:status",
        "volumes_dir": disp,
        "source": src,
        "is_external": vbase != (ws_real / "volumes").resolve(),
        "exists": vbase.is_dir(),
        "config_file": VOLUMES_CONFIG_REL,
        "domain_volumes": dom_vols,
    }


def set_volumes_root(ws_root: Path, target_arg: str, *, ensure_domain_dirs: bool = True) -> Dict[str, Any]:
    ws_real = ws_root.resolve()
    raw = str(target_arg or "").strip()
    if not raw:
        raise RuntimeError("E_MISSING_VOLUMES_TARGET: 请提供目标数据卷目录路径（例如 ../ws-data）")
    p_in = Path(raw)
    if p_in.is_absolute():
        cand = p_in
    elif Path.cwd().resolve() != ws_real and (Path.cwd() / p_in).exists() and not (ws_real / p_in).exists():
        cand = Path.cwd() / p_in
    else:
        cand = ws_real / p_in

    if cand.exists() and is_link_or_junction(cand):
        raise RuntimeError("E_SYMLINK_REFUSED: 目标数据卷目录禁止为符号链接")
    if cand.exists() and not cand.is_dir():
        raise RuntimeError("E_INVALID_VOLUMES_TARGET: 目标路径已存在但不是目录")

    cand_abs = Path(os.path.abspath(str(cand)))
    _assert_no_volume_link_chain(cand_abs, err_label="目标数据卷目录")

    cand_real = cand_abs.resolve() if cand_abs.exists() else Path(os.path.realpath(str(cand_abs.parent))) / cand_abs.name
    if cand_real == ws_real or ws_real in cand_real.parents:
        if cand_real != (ws_real / "volumes").resolve():
            rel_inside = cand_real.relative_to(ws_real)
            top_seg = rel_inside.parts[0] if rel_inside.parts else "."
            raise RuntimeError(
                f"E_INVALID_VOLUMES_TARGET: 禁止将数据卷目录指向工作区内部非 volumes 目录 '{top_seg}'（请使用外部目录如 ../ws-data 或默认 volumes）"
            )
    if cand_real in ws_real.parents:
        raise RuntimeError("E_INVALID_VOLUMES_TARGET: 禁止将包含当前工作区的祖先目录直接设为数据卷根目录")

    cand_real.mkdir(parents=True, exist_ok=True)
    if ensure_domain_dirs:
        for did in _online_domain_ids(ws_real):
            dv = cand_real / f"{did}-data"
            if dv.exists() and is_link_or_junction(dv):
                raise RuntimeError(f"E_SYMLINK_REFUSED: 数据卷子目录禁止符号链接 '{dv.name}'")
            dv.mkdir(parents=True, exist_ok=True)

    try:
        stored_rel = Path(os.path.relpath(str(cand_real), str(ws_real))).as_posix()
    except ValueError:
        stored_rel = str(cand_real)

    cf = _volumes_cfg_path(ws_real)
    now_s = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if cand_real == (ws_real / "volumes").resolve():
        if cf.is_file():
            cf.unlink()
    else:
        payload = {
            "schema": "gewu.volumes-config/1",
            "volumes_dir": stored_rel,
            "updated_at": now_s,
        }
        atomic_write_text(cf, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    st = get_volumes_status(ws_real, {})
    st["action"] = "volumes:set"
    st["updated_at"] = now_s
    return st


def reset_volumes_root(ws_root: Path) -> Dict[str, Any]:
    ws_real = ws_root.resolve()
    cf = _volumes_cfg_path(ws_real)
    if cf.is_file():
        cf.unlink()
    (ws_real / "volumes").mkdir(parents=True, exist_ok=True)
    st = get_volumes_status(ws_real, {})
    st["action"] = "volumes:reset"
    return st


def dispatch_volumes_cli(
    ws_root: Path,
    args: Sequence[str],
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    eff_env = os.environ if env is None else env
    tpref = tools_rel_prefix(ws_root)
    usage_lines = [
        "./gewu.command volumes [status]",
        "./gewu.command volumes set <target_dir>",
        "./gewu.command volumes reset",
        f"./{tpref}/set_volumes.command <target_dir|--status|--reset>",
    ]
    try:
        if not args or args[0] == "status":
            if len(args) > 1:
                if args[1] in ("-h", "--help"):
                    return 0, {"schema": "gewu.volumes-config/1", "ok": True, "usage": usage_lines}
                raise RuntimeError(f"E_UNKNOWN_FLAG: volumes status 不支持参数 '{args[1]}'")
            return 0, redact_host_paths(get_volumes_status(ws_root, eff_env), ws_root=ws_root)

        if args[0] in ("-h", "--help", "help"):
            return 0, {"schema": "gewu.volumes-config/1", "ok": True, "usage": usage_lines}

        if args[0] == "set":
            no_init_dirs = False
            targets: List[str] = []
            for tok in args[1:]:
                if tok == "--no-domain-dirs":
                    no_init_dirs = True
                elif tok in ("-h", "--help"):
                    return 0, {"schema": "gewu.volumes-config/1", "ok": True, "usage": ["./gewu.command volumes set <target_dir> [--no-domain-dirs]"]}
                elif tok.startswith("-"):
                    raise RuntimeError(f"E_UNKNOWN_FLAG: volumes set 不支持选项 '{tok}'")
                else:
                    targets.append(tok)
            if len(targets) != 1:
                raise RuntimeError("E_MISSING_VOLUMES_TARGET: 用法 ./gewu.command volumes set <target_dir>（例如 ../ws-data）")
            res = set_volumes_root(ws_root, targets[0], ensure_domain_dirs=not no_init_dirs)
            return 0, redact_host_paths(res, ws_root=ws_root)

        if args[0] == "reset":
            if len(args) > 1:
                raise RuntimeError(f"E_UNKNOWN_FLAG: volumes reset 不支持额外参数 '{args[1]}'")
            return 0, redact_host_paths(reset_volumes_root(ws_root), ws_root=ws_root)

        raise RuntimeError(f"E_UNKNOWN_VOLUMES_OP: 未知的 volumes 子命令 '{args[0]}'（可选：status | set | reset）")
    except RuntimeError as exc:
        msg = str(exc)
        ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_VOLUMES_CONFIG_ERROR"
        return 2, redact_host_paths(
            {
                "ok": False,
                "status": "GUARD: PARAM_FIX",
                "terminal": False,
                "error_code": ec,
                "message": msg,
                "exit_code": 2,
                "recovery_argv": ["volumes", "--help"],
            },
            ws_root=ws_root,
        )


def redact_host_paths(
    obj: Any,
    *,
    ws_root: Optional[Path] = None,
    extra_repls: Sequence[Tuple[str, str]] = (),
    env: Optional[Mapping[str, str]] = None,
) -> Any:
    eff_env = os.environ if env is None else env
    reps: List[Tuple[str, str]] = list(extra_repls)

    def _add_repl(raw_p: str, tok: str) -> None:
        if not raw_p or len(raw_p) <= 2:
            return
        variants = [raw_p]
        if os.name == "nt" and len(raw_p) >= 2 and raw_p[1] == ":" and raw_p[0].isalpha():
            flipped = (raw_p[0].lower() if raw_p[0].isupper() else raw_p[0].upper()) + raw_p[1:]
            variants.append(flipped)
        for v in variants:
            reps.append((v, tok))
            posix_v = v.replace("\\", "/")
            if posix_v != v and len(posix_v) > 2:
                reps.append((posix_v, tok))

    if ws_root is not None:
        emap = str(eff_env.get("GEWU_VOLUME_MAP") or "").strip()
        if emap:
            try:
                mp = json.loads(emap)
                if isinstance(mp, dict):
                    for rv in mp.values():
                        if isinstance(rv, str) and rv.strip():
                            ep = Path(rv.strip()) if Path(rv.strip()).is_absolute() else (ws_root.resolve() / rv.strip())
                            for cand in {str(ep), os.path.realpath(ep)}:
                                _add_repl(cand, "vol://")
            except (OSError, json.JSONDecodeError):
                pass
        try:
            vbase = resolve_volumes_root(ws_root, eff_env)
            if vbase != (ws_root.resolve() / "volumes").resolve():
                for cand in {str(vbase), os.path.realpath(vbase)}:
                    _add_repl(cand, "vol://")
        except Exception:  # noqa: BLE001
            pass
        for cand in {str(ws_root), os.path.realpath(ws_root)}:
            _add_repl(cand, "<workspace>")
    hm = os.path.expanduser("~")
    if hm and hm != "~":
        for cand in {hm, os.path.realpath(hm)}:
            _add_repl(cand, "<host-home>")
    ordered = sorted(dict.fromkeys(reps), key=lambda x: -len(x[0]))

    def _clean(o: Any) -> Any:
        if isinstance(o, dict):
            return {str(k): _clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_clean(x) for x in o]
        if not isinstance(o, str):
            return o
        s = o
        for pat, repl in ordered:
            if pat in s:
                if pat.startswith("/") or (len(pat) >= 3 and pat[1] == ":" and pat[2] in ("/", "\\")):
                    s = re.sub(r"(?:(?:\.\.[\\/])+)?" + re.escape(pat), repl, s)
                    if repl == "vol://":
                        s = s.replace("vol:///", "vol://")
                else:
                    s = s.replace(pat, repl)
        return _ABS_WIN_RE.sub("<redacted-path>", _ABS_UNIX_RE.sub("<redacted-path>", s))

    return _clean(obj)


_DOMAIN_ASSET_SKIP_TOP = frozenset({"runtime", "tests", "__pycache__", ".venv", ".local", ".runtime"})


def _is_controlled_domain_rel(rel: PurePosixPath) -> bool:
    parts = rel.parts
    if not parts:
        return False
    if any(p.startswith(".") or p == "__pycache__" for p in parts):
        return False
    if parts[0] in _DOMAIN_ASSET_SKIP_TOP:
        return False
    if parts[0] == "usecases" and rel.suffix.lower() == ".md":
        return False
    if rel.name == ".DS_Store" or rel.suffix.lower() in (".pyc", ".pyo"):
        return False
    return True


def scan_domain_controlled_assets(dom_dir: Path) -> Tuple[Dict[str, str], str]:
    """Hash all controlled non-runtime domain files (excluding runtime/, usecases/*.md, tests/, pycache)."""
    root = dom_dir.resolve()
    fmap: Dict[str, str] = {}
    if not root.is_dir() or is_link_or_junction(dom_dir):
        raise RuntimeError("E_DOMAIN_ASSETS_TAMPERED: 业务域目录缺失或为符号链接")
    for fp in sorted(root.rglob("*")):
        rel = PurePosixPath(fp.relative_to(root).as_posix())
        if not _is_controlled_domain_rel(rel):
            continue
        if is_link_or_junction(fp):
            raise RuntimeError(f"E_DOMAIN_ASSETS_TAMPERED: 受控域目录禁止符号链接：{rel.as_posix()}")
        if fp.is_dir():
            continue
        fmap[rel.as_posix()] = hashlib.sha256(fp.read_bytes()).hexdigest()[:16]
    digest = hashlib.sha256(json.dumps(fmap, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return fmap, digest


def _write_domain_assets_seal_file(ws_root: Path, dom_dir: Path, domain_id: str) -> Dict[str, Any]:
    """Write GewuSpace/packages/seals/<Domain>.json without acquiring .pkg.lock (caller may already hold lock)."""
    ws = ws_root.resolve()
    sdir = resolve_space_dir(ws)
    pdir = sdir / "packages"
    if is_link_or_junction(sdir) or (pdir.exists() and is_link_or_junction(pdir)):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace/packages 禁止符号链接")
    fmap, digest = scan_domain_controlled_assets(dom_dir)
    seals_dir = pdir / "seals"
    if seals_dir.exists() and is_link_or_junction(seals_dir):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace/packages/seals 禁止符号链接")
    seals_dir.mkdir(parents=True, exist_ok=True)
    now_s = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    seal_obj = {
        "schema": "gewu.domain-assets-seal/v1",
        "domain_id": domain_id,
        "assets_files_sha16": digest,
        "file_count": len(fmap),
        "sealed_at": now_s,
        "files": fmap,
    }
    seal_p = seals_dir / f"{domain_id}.json"
    if seal_p.exists() and is_link_or_junction(seal_p):
        raise RuntimeError(f"E_SYMLINK_REFUSED: 封存清单禁止符号链接：{seal_p.name}")
    atomic_write_text(seal_p, json.dumps(seal_obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return {
        "domain_id": domain_id,
        "assets_files_sha16": digest,
        "file_count": len(fmap),
        "sealed_at": now_s,
        "seal_file": f"GewuSpace/packages/seals/{domain_id}.json",
    }


def write_domain_assets_seal(ws_root: Path, dom_dir: Path, domain_id: str) -> Dict[str, Any]:
    """Record controlled domain assets baseline in GewuSpace/packages/seals/<Domain>.json and registry.json."""
    ws = ws_root.resolve()
    pdir = resolve_space_dir(ws) / "packages"
    with file_lock(pdir / ".pkg.lock"):
        res = _write_domain_assets_seal_file(ws, dom_dir, domain_id)
        reg_p = pdir / "registry.json"
        if reg_p.is_file() and not is_link_or_junction(reg_p):
            try:
                reg = json.loads(reg_p.read_text("utf-8-sig"))
                if isinstance(reg, dict) and isinstance(reg.get("domains"), dict):
                    ent = reg["domains"].get(domain_id) or reg["domains"].get(dom_dir.name)
                    if isinstance(ent, dict):
                        ent["assets_files_sha16"] = res["assets_files_sha16"]
                        ent["assets_sealed_at"] = res["sealed_at"]
                        atomic_write_text(reg_p, json.dumps(reg, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
    return res


def _load_domain_assets_baseline(ws_root: Path, domain_id: str, dom_dir_name: str = "") -> Tuple[Optional[Dict[str, str]], str, str]:
    """Return (expected_files_map, expected_sha16, error_detail)."""
    ws = ws_root.resolve()
    pdir = resolve_space_dir(ws) / "packages"
    reg_p = pdir / "registry.json"
    reg_ent: Dict[str, Any] = {}
    if reg_p.is_file() and not is_link_or_junction(reg_p):
        try:
            reg_obj = json.loads(reg_p.read_text("utf-8-sig"))
            doms = reg_obj.get("domains") if isinstance(reg_obj, dict) else {}
            if isinstance(doms, dict):
                cand = doms.get(domain_id) or (doms.get(dom_dir_name) if dom_dir_name else None)
                if isinstance(cand, dict):
                    reg_ent = cand
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None, "", "registry.json 损坏无法解析"
    exp_reg_sha = str(reg_ent.get("assets_files_sha16") or "").strip()
    seal_p = pdir / "seals" / f"{domain_id}.json"
    if seal_p.exists():
        if is_link_or_junction(seal_p) or not seal_p.is_file():
            return None, "", f"seals/{domain_id}.json 非法或为符号链接"
        try:
            sobj = json.loads(seal_p.read_text("utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None, "", f"seals/{domain_id}.json 损坏"
        if not isinstance(sobj, dict) or sobj.get("schema") != "gewu.domain-assets-seal/v1" or sobj.get("domain_id") != domain_id or not isinstance(sobj.get("files"), dict):
            return None, "", f"seals/{domain_id}.json 结构非法"
        fmap = {str(k): str(v)[:16] for k, v in sobj["files"].items()}
        calc_sha = hashlib.sha256(json.dumps(fmap, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        if str(sobj.get("assets_files_sha16") or "") != calc_sha:
            return None, "", f"seals/{domain_id}.json 内部摘要失配"
        if exp_reg_sha and exp_reg_sha != calc_sha:
            return None, "", f"seals/{domain_id}.json 与 registry.json assets_files_sha16 不一致"
        return fmap, calc_sha, ""
    az = str(reg_ent.get("archived_zip") or "").strip()
    if az and not az.startswith(("/", "\\")) and ".." not in Path(az).parts:
        zp = ws / az
        if zp.is_file() and not is_link_or_junction(zp) and zipfile.is_zipfile(zp):
            try:
                with zipfile.ZipFile(zp, "r") as zf:
                    if "RELEASE-MANIFEST.json" in zf.namelist():
                        mf = json.loads(zf.read("RELEASE-MANIFEST.json").decode("utf-8"))
                        if isinstance(mf, dict) and str(mf.get("domain_id") or "") == domain_id and isinstance(mf.get("files"), dict):
                            fmap = {
                                str(k): str(v)[:16]
                                for k, v in mf["files"].items()
                                if _is_controlled_domain_rel(PurePosixPath(str(k)))
                            }
                            calc_sha = hashlib.sha256(json.dumps(fmap, sort_keys=True).encode("utf-8")).hexdigest()[:16]
                            if exp_reg_sha and exp_reg_sha != calc_sha:
                                return None, "", "归档清单与 registry.json assets_files_sha16 不一致"
                            return fmap, calc_sha, ""
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
                pass
    return None, "", f"缺少 {domain_id} 的受控域文件基线清单（请由人类执行 ./gewu.command space seal-domain {domain_id} --by User）"


def verify_domain_controlled_assets(ws_root: Path, dom_dir: Path, domain_id: str) -> Optional[Tuple[str, List[str], str]]:
    """Fail-closed verification of non-runtime controlled domain assets against sealed manifest."""
    exp_map, exp_sha, err = _load_domain_assets_baseline(ws_root, domain_id, dom_dir.name)
    if exp_map is None:
        return ("E_DOMAIN_ASSETS_TAMPERED", [f"{domain_id} (baseline_error)"], f"业务域 {domain_id} 受控资产基线校验失败：{err}")
    try:
        act_map, act_sha = scan_domain_controlled_assets(dom_dir)
    except RuntimeError as exc:
        return ("E_DOMAIN_ASSETS_TAMPERED", [domain_id], str(exc))
    if act_sha == exp_sha and act_map == exp_map:
        return None
    tampered: List[str] = []
    for rel, eh in sorted(exp_map.items()):
        ah = act_map.get(rel)
        if ah is None:
            tampered.append(f"{rel} (deleted)")
        elif ah != eh:
            tampered.append(rel)
    for rel in sorted(act_map):
        if rel not in exp_map:
            tampered.append(f"{rel} (unregistered)")
    sample = ", ".join(tampered[:6]) + (f" 等共 {len(tampered)} 项" if len(tampered) > 6 else "")
    return (
        "E_DOMAIN_ASSETS_TAMPERED",
        tampered,
        f"业务域 {domain_id} 受控文件被未授权修改（{sample}），已按 domain_files_guard=strict 拦截；业务执行中严禁私改域文件，请回滚或由人类验收后执行 ./gewu.command space seal-domain {domain_id} --by User",
    )


def set_domain_assets_readonly(dom_dir: Path, *, readonly: bool) -> int:
    """Toggle POSIX write bits on controlled non-runtime domain files (best-effort on Windows)."""
    root = dom_dir.resolve()
    if not root.is_dir() or is_link_or_junction(dom_dir):
        return 0
    changed = 0
    for fp in sorted(root.rglob("*")):
        rel = PurePosixPath(fp.relative_to(root).as_posix())
        if not _is_controlled_domain_rel(rel) or is_link_or_junction(fp) or fp.is_dir():
            continue
        try:
            cur = stat.S_IMODE(fp.stat().st_mode)
            nxt = (cur & ~0o222) if readonly else (cur | 0o200)
            if nxt != cur:
                os.chmod(fp, nxt)
                changed += 1
        except OSError:
            pass
    return changed
