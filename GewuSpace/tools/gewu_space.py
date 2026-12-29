#!/usr/bin/env python3
"""Unified GewuSpace management engine (`./gewu.command space <status|init|sync-catalog|doctor|governance>`).

Single-space model (no domain-space vs data-space split, zero cross-space RPC):
- Manages `GewuSpace/SPACE.md`, `GewuSpace/policies/governance.yaml`, `GewuSpace/packages/registry.json`,
  and `GewuSpace/catalog/{volumes-registry.json,sources.yaml}`.
- Enforces zero host physical paths, zero private scope-name leakage into Git-tracked catalog,
  zero firmware-tamper laundering, and zero symlinks inside `GewuSpace/`.
"""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib, importlib.machinery, importlib.util, json, math, os, re, secrets, stat, subprocess, sys, zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

_HERE = Path(__file__).resolve().parent


def _load_mod(name: str, filename: str) -> Any:
    p = _HERE / filename
    if not p.is_file() or p.is_symlink():
        raise RuntimeError(f"E_SPACE_TOOL_MISSING: 缺少 GewuSpace/tools/{filename}")
    cached = sys.modules.get(name)
    if cached is not None and getattr(cached, "__file__", "") == str(p):
        return cached
    sp = importlib.util.spec_from_file_location(name, str(p))
    if sp is None or sp.loader is None:
        # Extension-less sibling tools (e.g. gewu_pkg) need an explicit source loader.
        loader = importlib.machinery.SourceFileLoader(name, str(p))
        sp = importlib.util.spec_from_loader(name, loader)
    if sp is None or sp.loader is None:
        raise RuntimeError(f"E_SPACE_TOOL_LOAD_FAILED: 无法加载 GewuSpace/tools/{filename}")
    mod = importlib.util.module_from_spec(sp)
    sys.modules[name] = mod
    sp.loader.exec_module(mod)
    return mod


_CM = _load_mod("gewu_space_common", "_common.py")
SPACE_VERSION = str(getattr(_CM, "SPACE_VERSION", "1.0.2"))
HEX16_RE = re.compile(r"^[0-9a-f]{16}$")
SPACE_ID_RE = re.compile(r"^sp-[a-z0-9][a-z0-9-]{1,36}-[0-9a-f]{8}$")
_ALLOWED_ROOT_DIRS = frozenset({"GewuSpace", "GewuWeb", "packs", "volumes", "vendor", "docs", "deploy"})
_BUNDLE_MANIFEST_CANDIDATES = ("GewuSpace/SPACE-BUNDLE-MANIFEST.json", "SPACE-BUNDLE-MANIFEST.json")


def _sha16_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        while True:
            chunk = fp.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]


def _runtime_python(ws_root: Path) -> str:
    venv = ws_root / ".runtime/install-env/venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if (venv / "pyvenv.cfg").is_file() and py.is_file():
        return str(py)
    return sys.executable


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _pycache_args(ws_root: Path) -> List[str]:
    """Bytecode cache outside source trees (keeps sealed runtime/ free of __pycache__); fall back to -B if unwritable."""
    cache = ws_root / ".runtime" / "pycache"
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ["-B"]
    return ["-X", f"pycache_prefix={cache}"]


def _read_domain_scope_mode(dom_dir: Path) -> str:
    for rel in ("schema/layout.yaml", "domain.yaml"):
        fp = dom_dir / rel
        if fp.is_file() and not _CM.is_link_or_junction(fp):
            try:
                txt = fp.read_text("utf-8-sig", errors="replace")
            except OSError:
                continue
            m = re.search(r'^\s*scope_mode:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*(?:#.*)?$', txt, re.M)
            if m:
                return m.group(1).strip()
    return "scoped_instance"


def _discover_online_domains(ws_root: Path) -> List[Dict[str, Any]]:
    domains: List[Dict[str, Any]] = []
    for child in sorted(ws_root.iterdir()):
        if not child.is_dir() or _CM.is_link_or_junction(child) or child.name.startswith(".") or child.name in _CM.SKIP_SCAN_DIRS:
            continue
        dmd = child / "DOMAIN.md"
        dy = child / "domain.yaml"
        hdr: Dict[str, Any] = {}
        if dmd.is_file() and not _CM.is_link_or_junction(dmd):
            norm = dmd.read_text("utf-8", errors="replace").replace("\r\n", "\n")
            if not norm.startswith("---\n") or "\n---\n" not in norm[4:]:
                continue
            hdr = _CM.parse_flat_yaml_lines(norm[4 : norm.find("\n---\n", 4)].split("\n"))
        elif dy.is_file() and not _CM.is_link_or_junction(dy):
            hdr = _CM.parse_flat_yaml_lines(dy.read_text("utf-8", errors="replace").splitlines())
        else:
            continue
        if hdr.get("schema_version") not in ("gewu.kernel/v3", "gewu.kernel/v2", "gewu.kernel/v1", None, ""):
            if not (child / "runtime/kernel/cli.py").is_file():
                continue
        did = str(hdr.get("domain_id") or child.name)
        alias = str(hdr.get("cli_alias") or child.name.lower())
        title = str(hdr.get("title") or did)
        kver = str(hdr.get("schema_version") or "gewu.kernel/v3")
        scope_mode = _read_domain_scope_mode(child)
        rt_dir = child / "runtime"
        mp = rt_dir / "substrate-manifest.json"
        fw_sha16 = ""
        fw_ok = False
        if rt_dir.is_dir() and not _CM.is_link_or_junction(rt_dir) and mp.is_file() and not _CM.is_link_or_junction(mp):
            try:
                mf = json.loads(mp.read_text("utf-8-sig"))
                fmap = mf.get("files") if isinstance(mf.get("files"), dict) else {}
                if fmap:
                    fw_sha16 = _sha16(json.dumps({k: str(v)[:16] for k, v in fmap.items()}, sort_keys=True).encode("utf-8"))
                    files_match = all(
                        bool(k)
                        and not str(k).startswith(("/", "\\"))
                        and ".." not in Path(str(k)).parts
                        and (rt_dir / k).is_file()
                        and not _CM.is_link_or_junction(rt_dir / k)
                        and _sha16((rt_dir / k).read_bytes()) == str(v)[:16]
                        for k, v in fmap.items()
                    )
                    no_unregistered = True
                    for entry in sorted(rt_dir.rglob("*")):
                        rrel = entry.relative_to(rt_dir)
                        if "__pycache__" in rrel.parts or rrel.as_posix() == "substrate-manifest.json":
                            continue
                        if _CM.is_link_or_junction(entry):
                            no_unregistered = False
                            break
                        if entry.is_file() and rrel.as_posix() not in fmap:
                            no_unregistered = False
                            break
                    fw_ok = files_match and no_unregistered
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                fw_ok = False
        domains.append({
            "directory": child.name,
            "domain_id": did,
            "cli_alias": alias,
            "title": title,
            "kernel_schema": kver,
            "scope_mode": scope_mode,
            "firmware_files_sha16": fw_sha16,
            "firmware_verified": fw_ok,
        })
    return domains


def _load_checked_registry(reg_p: Path) -> Dict[str, Any]:
    if _CM.is_link_or_junction(reg_p):
        raise RuntimeError("E_REGISTRY_CORRUPT: GewuSpace/packages/registry.json 禁止为符号链接")
    if not reg_p.exists():
        return {"schema": "gewu.pkg-registry/v2", "domains": {}}
    if not reg_p.is_file():
        raise RuntimeError("E_REGISTRY_CORRUPT: GewuSpace/packages/registry.json 须为普通文件")
    try:
        loaded = json.loads(reg_p.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"E_REGISTRY_CORRUPT: GewuSpace/packages/registry.json 损坏或无法解析，拒绝覆写：{exc}") from exc
    if not isinstance(loaded, dict) or not isinstance(loaded.get("domains"), dict):
        raise RuntimeError("E_REGISTRY_CORRUPT: GewuSpace/packages/registry.json 结构非法（缺少 domains 对象）")
    return {"schema": str(loaded.get("schema") or "gewu.pkg-registry/v2"), "domains": dict(loaded["domains"])}


def _resolve_caller_actor(ws_root: Path, id_mod: Any, eff_env: Mapping[str, str]) -> str:
    env_actor = str(eff_env.get("GEWU_ACTOR") or "").strip()
    sess_actor = ""
    if hasattr(id_mod, "lookup_session_record"):
        rec = id_mod.lookup_session_record(ws_root, eff_env, touch=False)
        if isinstance(rec, dict) and rec.get("actor"):
            sess_actor = str(rec["actor"])
    if env_actor:
        return env_actor
    if sess_actor:
        return sess_actor
    return "Agent"


def _filter_visible_scopes(
    ws_root: Path,
    id_mod: Any,
    eff_env: Mapping[str, str],
    acl_mode: str,
    caller_actor: str,
    domain_id: str,
    cli_alias: str,
    raw_scopes: Sequence[str],
) -> List[str]:
    if acl_mode == "off" or not hasattr(id_mod, "check_target_scope_read_acl"):
        return list(raw_scopes)
    visible: List[str] = []
    for sc in raw_scopes:
        ok_s, _, _ = id_mod.check_target_scope_read_acl(
            ws_root,
            eff_env,
            actor=caller_actor,
            domain_id=domain_id,
            domain_alias=cli_alias or domain_id.lower(),
            target_scope=sc,
        )
        if ok_s:
            visible.append(sc)
    return visible


def _scan_volume_scopes(dvol: Path, scope_mode: str) -> List[str]:
    if not dvol.is_dir() or _CM.is_link_or_junction(dvol):
        return []
    if scope_mode == "singleton":
        has_init = (dvol / "90-system").is_dir() or (dvol / "00-index").is_dir()
        return ["default"] if has_init else []
    return sorted(
        p.name for p in dvol.iterdir()
        if p.is_dir() and not _CM.is_link_or_junction(p) and not p.name.startswith((".", "_"))
    )


def _infer_offline_volume_scope_mode(dvol: Path) -> str:
    if (dvol / "90-system").is_dir() or (dvol / "00-index").is_dir():
        return "singleton"
    return "scoped_instance"


def _collect_live_volumes(
    ws_root: Path,
    online: Sequence[Dict[str, Any]],
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], str, str]:
    eff_env = os.environ if env is None else env
    vbase, vsrc, vdisp = _CM.resolve_volumes_info(ws_root, eff_env)
    id_mod = _load_mod("gewu_space_identity", "agent_identity.py")
    acl_mode, _ = id_mod.resolve_acl_mode(ws_root, eff_env)
    caller_actor = _resolve_caller_actor(ws_root, id_mod, eff_env)

    vol_entries: List[Dict[str, Any]] = []
    seen_vol_names = set()
    for d in online:
        did = d["domain_id"]
        vname = f"{did}-data"
        seen_vol_names.add(vname)
        dvol = vbase / vname
        smode = str(d.get("scope_mode") or "scoped_instance")
        raw_scopes = _scan_volume_scopes(dvol, smode)
        scopes = _filter_visible_scopes(ws_root, id_mod, eff_env, acl_mode, caller_actor, did, d["cli_alias"], raw_scopes)
        vol_entries.append({
            "domain_id": did,
            "cli_alias": d["cli_alias"],
            "volume_name": vname,
            "logical_uri": f"vol://{did}",
            "scope_mode": smode,
            "status": "online",
            "exists": dvol.is_dir() and not _CM.is_link_or_junction(dvol),
            "scopes": scopes,
            "scope_count": len(scopes),
            "volume_git_initialized": (dvol / ".git").is_dir() if (dvol.is_dir() and not _CM.is_link_or_junction(dvol)) else False,
        })

    if vbase.is_dir() and not _CM.is_link_or_junction(vbase):
        for extra in sorted(vbase.iterdir()):
            if not extra.is_dir() or _CM.is_link_or_junction(extra) or not extra.name.endswith("-data") or extra.name in seen_vol_names:
                continue
            edid = extra.name[:-5]
            smode_e = _infer_offline_volume_scope_mode(extra)
            raw_scopes_e = _scan_volume_scopes(extra, smode_e)
            scopes_e = _filter_visible_scopes(ws_root, id_mod, eff_env, acl_mode, caller_actor, edid, "", raw_scopes_e)
            vol_entries.append({
                "domain_id": edid,
                "cli_alias": "",
                "volume_name": extra.name,
                "logical_uri": f"vol://{edid}",
                "scope_mode": smode_e,
                "status": "retained_offline",
                "exists": True,
                "scopes": scopes_e,
                "scope_count": len(scopes_e),
                "volume_git_initialized": (extra / ".git").is_dir(),
            })
    return vol_entries, vsrc, vdisp


def sync_catalog(ws_root: Path, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    ws = ws_root.resolve()
    sdir = _CM.resolve_space_dir(ws)
    for chk_p, lbl in ((sdir, "GewuSpace"), (sdir / "catalog", "GewuSpace/catalog"), (sdir / "packages", "GewuSpace/packages")):
        if chk_p.exists() and _CM.is_link_or_junction(chk_p):
            raise RuntimeError(f"E_SYMLINK_REFUSED: {lbl} 目录禁止为符号链接")
    (sdir / "catalog").mkdir(parents=True, exist_ok=True)
    (sdir / "packages/archive").mkdir(parents=True, exist_ok=True)
    (sdir / "packages/disabled").mkdir(parents=True, exist_ok=True)

    online = _discover_online_domains(ws)
    reg_p = sdir / "packages/registry.json"

    # 1. Locked, fail-closed, non-laundering sync of GewuSpace/packages/registry.json
    gov_sync = _CM.read_space_governance(ws)
    req_sealed_sync = bool(gov_sync.get("require_sealed_releases") is True)
    with _CM.file_lock(sdir / "packages/.pkg.lock"):
        reg_obj = _load_checked_registry(reg_p)
        old_reg_txt = reg_p.read_text("utf-8-sig") if reg_p.is_file() else ""
        now_s = _utc_now()
        for d in online:
            did = d["domain_id"]
            if not d["firmware_verified"] or not d["firmware_files_sha16"]:
                raise RuntimeError(f"E_FIRMWARE_TAMPERED: 在线域 '{did}' 封存固件自检未通过，拒绝写入或刷新注册表")
            existing_ent = reg_obj["domains"].get(did)
            ent = dict(existing_ent) if isinstance(existing_ent, dict) else {}
            exp_fw = str(ent.get("firmware_files_sha16") or "").strip()
            if exp_fw and exp_fw != d["firmware_files_sha16"]:
                raise RuntimeError(
                    f"E_FIRMWARE_TAMPERED: 在线域 '{did}' 固件清单（{d['firmware_files_sha16']}）与注册表锁定基线（{exp_fw}）不一致，拒绝通过 sync-catalog 洗白"
                )
            if req_sealed_sync and not existing_ent:
                raise RuntimeError(
                    f"E_UNSEALED_RELEASE_FORBIDDEN: 空间已开启强制签批策略（require_sealed_releases=true），禁止通过 sync-catalog 补登未签批在线域 '{did}'"
                )
            ent.setdefault("domain_id", did)
            ent["cli_alias"] = d["cli_alias"]
            ent["status"] = "active"
            ent.setdefault("version", "v2")
            if not existing_ent:
                ent.setdefault("online_at", now_s)
            if not exp_fw:
                ent["firmware_files_sha16"] = d["firmware_files_sha16"]
            reg_obj["domains"][did] = ent
        new_reg_txt = json.dumps(reg_obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        if new_reg_txt != old_reg_txt:
            _CM.atomic_write_text(reg_p, new_reg_txt)

    # 2. Persist zero-host-path, zero-private-scope logical domain-volume catalog (no timestamp churn)
    live_vols, vsrc, vdisp = _collect_live_volumes(ws, online, env)
    sp_hdr = _CM.read_space_manifest(ws)
    persisted_vols = [
        {
            "domain_id": d["domain_id"],
            "cli_alias": d["cli_alias"],
            "volume_name": f"{d['domain_id']}-data",
            "logical_uri": f"vol://{d['domain_id']}",
            "scope_mode": d["scope_mode"],
            "status": "online",
        }
        for d in online
    ]
    cat_payload = {
        "schema": "gewu.volumes-registry/v1",
        "space_id": str(sp_hdr.get("space_id") or ""),
        "volumes": persisted_vols,
    }
    cat_p = sdir / "catalog/volumes-registry.json"
    if cat_p.exists() and _CM.is_link_or_junction(cat_p):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace/catalog/volumes-registry.json 禁止为符号链接")
    new_cat_txt = json.dumps(cat_payload, ensure_ascii=False, indent=2) + "\n"
    old_cat_txt = cat_p.read_text("utf-8") if cat_p.is_file() else ""
    if new_cat_txt != old_cat_txt:
        _CM.atomic_write_text(cat_p, new_cat_txt)

    return {
        "schema": "gewu.space-catalog/1",
        "ok": True,
        "action": "space:sync-catalog",
        "space_id": str(sp_hdr.get("space_id") or ""),
        "volumes_source": vsrc,
        "volumes_dir": vdisp,
        "online_domains_count": len(online),
        "volumes_count": len(live_vols),
        "volumes": live_vols,
    }


def _sanitize_space_name(raw_name: str) -> str:
    s = str(raw_name or "").strip()
    if not s or any(ch in s for ch in ("\r", "\n", "\x00")) or "---" in s or len(s) > 80:
        raise RuntimeError(f"E_INVALID_SPACE_NAME: 非法空间名称 {raw_name!r}（禁止为空、超过 80 字符、含换行或 '---'）")
    return s


def cmd_init(
    ws_root: Path,
    *,
    space_name: str = "",
    space_id: str = "",
    default_mount_mode: str = "",
) -> Dict[str, Any]:
    ws = ws_root.resolve()
    sdir = _CM.resolve_space_dir(ws)
    if sdir.exists() and _CM.is_link_or_junction(sdir):
        raise RuntimeError("E_SYMLINK_REFUSED: GewuSpace 目录禁止为符号链接")
    for sub in ("policies", "packages/archive", "packages/disabled", "catalog", "tools"):
        (sdir / sub).mkdir(parents=True, exist_ok=True)

    sp_md = sdir / "SPACE.md"
    existing = _CM.read_space_manifest(ws) if sp_md.exists() else {}
    prev_sname = str(existing.get("space_name") or "")
    sname = _sanitize_space_name(space_name.strip() or prev_sname or ws.name)
    raw_slug = re.sub(r"[^a-z0-9]+", "", sname.lower())[:8]
    if not raw_slug:
        slug = "space"
    elif len(raw_slug) == 1:
        slug = f"s{raw_slug}"
    else:
        slug = raw_slug
    renaming_clone = bool(space_name.strip() and existing and space_name.strip() != prev_sname and not space_id.strip())
    fp16 = str(existing.get("space_fingerprint") or "")
    if renaming_clone or not HEX16_RE.fullmatch(fp16):
        fp16 = _sha16(f"{sname}:{_utc_now()}:{secrets.token_hex(4)}".encode("utf-8"))
    if space_id.strip():
        sid = space_id.strip()
    elif existing.get("space_id") and not space_name.strip():
        sid = str(existing["space_id"])
    else:
        sid = f"sp-{slug}-{fp16[:8]}"
    if not SPACE_ID_RE.fullmatch(sid):
        raise RuntimeError(
            f"E_INVALID_SPACE_ID: 非法空间标识 '{sid}'（须匹配 ^sp-[a-z0-9][a-z0-9-]{{1,36}}-[0-9a-f]{{8}}$）"
        )
    dmm = (default_mount_mode.strip() or str(existing.get("default_mount_mode") or "rw")).strip().lower()
    if dmm not in ("rw", "ro"):
        raise RuntimeError(f"E_INVALID_MOUNT_MODE: default_mount_mode 取值须为 rw 或 ro，收到 {dmm!r}")
    sver = str(existing.get("space_version") or SPACE_VERSION).strip() or SPACE_VERSION

    if not sp_md.is_file() or space_name.strip() or space_id.strip() or default_mount_mode.strip() or not existing.get("space_version"):
        sname_json = json.dumps(sname, ensure_ascii=False)
        md_txt = (
            "---\n"
            'schema_version: "gewu.space/v1"\n'
            f'space_version: "{sver}"\n'
            f'space_id: "{sid}"\n'
            f"space_name: {sname_json}\n"
            f'space_fingerprint: "{fp16}"\n'
            f'default_mount_mode: "{dmm}"\n'
            "---\n\n"
            f"# {sname} · 格物统一工作空间\n\n"
            "本空间采用单一同构 `GewuSpace` 骨架（不区分域空间与数据空间），由 `GewuSpace/` 统一收口空间身份总纲、治理策略（`policies/governance.yaml`）、业务域程序包台账（`packages/`）、数据卷与数据源目录（`catalog/`）及空间级运维工具（`tools/`）。\n"
        )
        _CM.atomic_write_text(sp_md, md_txt)

    if not (sdir / "policies/governance.yaml").is_file():
        _CM.write_space_governance(ws, {})
    if not (sdir / "catalog/sources.yaml").is_file():
        _CM.atomic_write_text(sdir / "catalog/sources.yaml", 'schema: "gewu.sources/v1"\nsources: []\n')

    cat = sync_catalog(ws)
    return {
        "schema": "gewu.space-init/1",
        "ok": True,
        "action": "space:init",
        "space_version": sver,
        "space_id": sid,
        "space_name": sname,
        "space_fingerprint": fp16,
        "default_mount_mode": dmm,
        "catalog": cat,
    }


def cmd_status(ws_root: Path, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    ws = ws_root.resolve()
    eff_env = os.environ if env is None else env
    sp_hdr = _CM.read_space_manifest(ws)
    gov = _CM.read_space_governance(ws)
    id_mod = _load_mod("gewu_space_identity", "agent_identity.py")
    eff_mode, mode_src = id_mod.resolve_mode(ws, eff_env)
    eff_acl, acl_src = id_mod.resolve_acl_mode(ws, eff_env)
    eff_hcl, hcl_src = id_mod.resolve_human_control_level(ws, eff_env)
    dom_hcl_overrides = id_mod.resolve_all_domain_human_control_levels(ws, eff_env)
    req_badge = id_mod.is_badge_required(ws, eff_env)
    vol_st = _CM.get_volumes_status(ws, eff_env)
    online = _discover_online_domains(ws)
    live_vols, _, _ = _collect_live_volumes(ws, online, eff_env)
    eff_dom_hcls: Dict[str, str] = {}
    for dk in sorted({"GewuSpace", *(d["domain_id"] for d in online), *dom_hcl_overrides.keys()}):
        dlvl, _ = id_mod.resolve_human_control_level(ws, eff_env, domain_id=dk)
        eff_dom_hcls[dk] = dlvl

    sdir = _CM.resolve_space_dir(ws)
    disabled_dir = sdir / "packages/disabled"
    disabled = sorted(p.name for p in disabled_dir.iterdir() if p.is_dir() and not _CM.is_link_or_junction(p)) if disabled_dir.is_dir() else []
    cat_p = sdir / "catalog/volumes-registry.json"
    cat_vols: List[Dict[str, Any]] = []
    if cat_p.is_file() and not _CM.is_link_or_junction(cat_p):
        try:
            loaded_cat = json.loads(cat_p.read_text("utf-8"))
            if isinstance(loaded_cat.get("volumes"), list):
                cat_vols = list(loaded_cat["volumes"])
        except (OSError, json.JSONDecodeError):
            cat_vols = []

    return {
        "schema": "gewu.space-status/1",
        "ok": True,
        "action": "space:status",
        "space": {
            "schema_version": str(sp_hdr.get("schema_version") or "gewu.space/v1"),
            "space_version": str(sp_hdr.get("space_version") or SPACE_VERSION),
            "space_id": str(sp_hdr.get("space_id") or ""),
            "space_name": str(sp_hdr.get("space_name") or ws.name),
            "space_fingerprint": str(sp_hdr.get("space_fingerprint") or ""),
            "default_mount_mode": str(sp_hdr.get("default_mount_mode") or "rw"),
            "model": "unified_single_space",
        },
        "governance": {
            "identity_mode": eff_mode,
            "identity_mode_source": mode_src,
            "require_badge": req_badge,
            "acl_mode": eff_acl,
            "acl_mode_source": acl_src,
            "human_control_level": eff_hcl,
            "human_control_level_source": hcl_src,
            "human_control_level_description": id_mod.HUMAN_CONTROL_DESCRIPTIONS[eff_hcl],
            "domain_human_control_levels": dom_hcl_overrides,
            "effective_domain_human_control_levels": eff_dom_hcls,
            "require_sealed_releases": bool(gov.get("require_sealed_releases", False)),
            "domain_files_guard": str(gov.get("domain_files_guard") or "off"),
            "anti_exfiltration": gov.get("anti_exfiltration") or dict(_CM._DEFAULT_ANTI_EXFIL),
            "policy_file": "GewuSpace/policies/governance.yaml",
        },
        "volumes": {
            "volumes_dir": vol_st["volumes_dir"],
            "source": vol_st["source"],
            "is_external": vol_st["is_external"],
            "exists": vol_st["exists"],
            "domain_volumes": vol_st["domain_volumes"],
            "live_volumes": live_vols,
        },
        "domains": {
            "online_count": len(online),
            "online": [
                {
                    "domain_id": d["domain_id"],
                    "cli_alias": d["cli_alias"],
                    "directory": d["directory"],
                    "scope_mode": d["scope_mode"],
                    "firmware_verified": d["firmware_verified"],
                    "firmware_files_sha16": d["firmware_files_sha16"],
                }
                for d in online
            ],
            "disabled": disabled,
            "registry_file": "GewuSpace/packages/registry.json",
        },
        "catalog": {
            "volumes_registry_file": "GewuSpace/catalog/volumes-registry.json",
            "sources_file": "GewuSpace/catalog/sources.yaml",
            "registered_volumes": len(cat_vols),
        },
    }


def cmd_doctor(ws_root: Path, env: Optional[Mapping[str, str]] = None, *, fix: bool = False) -> Tuple[int, Dict[str, Any]]:
    ws = ws_root.resolve()
    sdir = _CM.resolve_space_dir(ws)
    checks: List[Dict[str, Any]] = []
    errors: List[str] = []

    def _rec(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})
        if not ok:
            errors.append(f"{name}: {detail}")

    # 1. Clean workspace root (no legacy wstools/, packages/, ObPack/, or GewuSpace/ObPack/)
    legacy = [n for n in ("wstools", "packages", "ObPack") if (ws / n).exists() or _CM.is_link_or_junction(ws / n)]
    if (sdir / "ObPack").exists() or _CM.is_link_or_junction(sdir / "ObPack"):
        legacy.append("GewuSpace/ObPack")
    online = _discover_online_domains(ws)
    online_dirs = {d["directory"] for d in online}
    rogue_dirs = sorted(
        child.name
        for child in ws.iterdir()
        if (child.is_dir() or _CM.is_link_or_junction(child))
        and not child.name.startswith(".")
        and child.name not in _ALLOWED_ROOT_DIRS
        and child.name not in online_dirs
        and child.name not in legacy
    )
    clutter = [*legacy, *rogue_dirs]
    _rec(
        "clean_space_root",
        not clutter,
        "工作区根目录已全部收口至 GewuSpace/（零 wstools/packages/ObPack 残留）" if not clutter else f"根目录或空间目录存在未收口/未知目录：{clutter}",
    )

    # 2. Zero symlinks inside GewuSpace/
    sym_hits: List[str] = []
    if not sdir.is_dir() or _CM.is_link_or_junction(sdir):
        _rec("gewuspace_no_symlinks", False, "GewuSpace 目录缺失或为符号链接")
    else:
        for cur, dnames, fnames in os.walk(sdir, followlinks=False):
            cp = Path(cur)
            for nm in [*dnames, *fnames]:
                if _CM.is_link_or_junction(cp / nm):
                    sym_hits.append(str((cp / nm).relative_to(ws).as_posix()))
        _rec("gewuspace_no_symlinks", not sym_hits, "GewuSpace/ 内部零符号链接" if not sym_hits else f"检出符号链接：{sym_hits}")

    # 3. SPACE.md contract & zero domain/data role split
    try:
        sp_hdr = _CM.read_space_manifest(ws)
    except RuntimeError:
        sp_hdr = {}
    has_role_split = "role" in sp_hdr or (sdir / "policies/bindings.yaml").exists() or (sdir / "stubs").exists()
    dmm_val = str(sp_hdr.get("default_mount_mode") or "rw").strip().lower()
    sp_valid = (
        sp_hdr.get("schema_version") == "gewu.space/v1"
        and bool(SPACE_ID_RE.fullmatch(str(sp_hdr.get("space_id") or "")))
        and bool(HEX16_RE.fullmatch(str(sp_hdr.get("space_fingerprint") or "")))
        and dmm_val in ("rw", "ro")
        and not has_role_split
    )
    _rec(
        "space_manifest_unified",
        sp_valid,
        f"SPACE.md 合法且采用单一空间模型（space_id={sp_hdr.get('space_id', '')}, default_mount_mode={dmm_val}）"
        if sp_valid
        else "SPACE.md 字段缺失、格式非法或残留域空间/数据空间拆分配置",
    )

    # 4. Zero host physical paths & valid schema across GewuSpace config/docs/catalog/registry
    leak_files: List[str] = []
    schema_bad: List[str] = []
    ws_real_s = os.path.realpath(ws)
    home_s = os.path.expanduser("~")
    home_real_s = os.path.realpath(home_s) if (home_s and home_s != "~") else ""
    leak_needles = [n for n in {str(ws), ws_real_s, home_s, home_real_s} if n and n != "~" and len(n) > 2]
    scan_rel_files: List[str] = ["SPACE.md", "README.md", "release-note.md", "SPACE-BUNDLE-MANIFEST.json", "policies/governance.yaml", "catalog/sources.yaml", "catalog/volumes-registry.json", "packages/registry.json"]
    refs_d = sdir / "references"
    if refs_d.is_dir() and not _CM.is_link_or_junction(refs_d):
        for rfp in sorted(refs_d.glob("*.md")):
            if rfp.is_file() and not _CM.is_link_or_junction(rfp):
                scan_rel_files.append(f"references/{rfp.name}")
    for sub_rel in scan_rel_files:
        fp = sdir / sub_rel
        if fp.is_file() and not _CM.is_link_or_junction(fp):
            txt = fp.read_text("utf-8", errors="replace")
            if _CM._ABS_UNIX_RE.search(txt) or _CM._ABS_WIN_RE.search(txt) or any(nd in txt for nd in leak_needles):
                leak_files.append(f"GewuSpace/{sub_rel}")
            if sub_rel == "catalog/volumes-registry.json":
                try:
                    cobj = json.loads(txt)
                    if not isinstance(cobj, dict) or not isinstance(cobj.get("volumes"), list) or any("scopes" in v for v in cobj["volumes"] if isinstance(v, dict)):
                        schema_bad.append("GewuSpace/catalog/volumes-registry.json")
                except json.JSONDecodeError:
                    schema_bad.append("GewuSpace/catalog/volumes-registry.json")
            elif sub_rel == "catalog/sources.yaml":
                shdr = _CM.parse_flat_yaml_lines(txt.replace("\r\n", "\n").splitlines())
                if shdr.get("schema") != "gewu.sources/v1" or "sources" not in shdr:
                    schema_bad.append("GewuSpace/catalog/sources.yaml")
    try:
        gov_doc = _CM.read_space_governance(ws)
    except RuntimeError as exc_g:
        gov_doc = {}
        schema_bad.append(f"GewuSpace/policies/governance.yaml({exc_g})")
    _rec(
        "gewuspace_zero_host_paths",
        not leak_files and not schema_bad,
        "GewuSpace 配置文件 100% 零宿主机物理路径且零业务实例名落盘"
        if (not leak_files and not schema_bad)
        else f"检出路径泄露或台账结构违规：leaks={leak_files}, schema_errors={schema_bad}",
    )

    # 5. Online domains 64-bit firmware + GewuSpace/packages/registry.json fail-closed match (+ sealed release gate)
    reg_p = sdir / "packages/registry.json"
    req_sealed_doc = bool(gov_doc.get("require_sealed_releases", False))
    fw_bad: List[str] = []
    try:
        reg_doms = _load_checked_registry(reg_p)["domains"] if reg_p.exists() or _CM.is_link_or_junction(reg_p) else {}
        if not reg_p.is_file():
            fw_bad.append("registry.json(missing)")
    except RuntimeError as exc:
        reg_doms = {}
        fw_bad.append(f"registry.json({exc})")
    online_id_set = {d["domain_id"] for d in online}
    for r_did, r_ent in sorted(reg_doms.items()):
        if isinstance(r_ent, dict) and r_ent.get("status") == "active" and r_did not in online_id_set:
            fw_bad.append(f"{r_did}(missing_on_disk)")
    def _read_archived_release_fw_sha16(arch_rel_s: str, expected_did: str) -> str:
        if not arch_rel_s or arch_rel_s.startswith(("/", "\\")) or ".." in Path(arch_rel_s).parts:
            return ""
        ap = ws / arch_rel_s
        if not ap.is_file() or _CM.is_link_or_junction(ap) or not zipfile.is_zipfile(ap):
            return ""
        try:
            with zipfile.ZipFile(ap, "r") as azf:
                if "RELEASE-MANIFEST.json" not in azf.namelist():
                    return ""
                amf = json.loads(azf.read("RELEASE-MANIFEST.json").decode("utf-8"))
                if not isinstance(amf, dict) or str(amf.get("domain_id") or "") != expected_did:
                    return ""
                afiles = amf.get("files") if isinstance(amf.get("files"), dict) else {}
                rt_map = {
                    str(k)[len("runtime/"):]: str(v)[:16]
                    for k, v in afiles.items()
                    if isinstance(k, str) and k.startswith("runtime/") and k != "runtime/substrate-manifest.json"
                }
                if not rt_map:
                    return ""
                return _sha16(json.dumps(rt_map, sort_keys=True).encode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
            return ""

    verified_forge_fw_sha16 = ""
    if req_sealed_doc:
        fg_online = next((x for x in online if x["domain_id"] == "GewuForge"), None)
        fg_rent = reg_doms.get("GewuForge") if isinstance(reg_doms.get("GewuForge"), dict) else {}
        if (
            fg_online is not None
            and fg_online["firmware_verified"]
            and fg_online["firmware_files_sha16"]
            and fg_rent.get("sealed_release") is True
            and fg_rent.get("firmware_files_sha16") == fg_online["firmware_files_sha16"]
        ):
            fg_arch_fw = _read_archived_release_fw_sha16(str(fg_rent.get("archived_zip") or "").strip(), "GewuForge")
            if fg_arch_fw and fg_arch_fw == fg_online["firmware_files_sha16"]:
                verified_forge_fw_sha16 = fg_arch_fw

    for d in online:
        did = d["domain_id"]
        rent = reg_doms.get(did) if isinstance(reg_doms.get(did), dict) else {}
        if not d["firmware_verified"] or not d["firmware_files_sha16"] or rent.get("firmware_files_sha16") != d["firmware_files_sha16"]:
            fw_bad.append(did)
            continue
        if req_sealed_doc:
            arch_fw_sha16 = _read_archived_release_fw_sha16(str(rent.get("archived_zip") or "").strip(), did)
            if rent.get("sealed_release") is not True or not arch_fw_sha16:
                fw_bad.append(f"{did}(unsealed)")
                continue
            cur_fw_sha16 = d["firmware_files_sha16"]
            upgraded_ok = (
                bool(rent.get("substrate_upgraded_at"))
                and str(rent.get("base_release_firmware_sha16") or "").strip() == arch_fw_sha16
                and (not verified_forge_fw_sha16 or cur_fw_sha16 == verified_forge_fw_sha16)
            )
            if (
                cur_fw_sha16 != arch_fw_sha16
                and not (verified_forge_fw_sha16 and cur_fw_sha16 == verified_forge_fw_sha16)
                and not upgraded_ok
            ):
                fw_bad.append(f"{did}(archive_firmware_mismatch)")
                continue
        if str(gov_doc.get("domain_files_guard") or "off").strip().lower() == "strict" and hasattr(_CM, "verify_domain_controlled_assets"):
            da_doc = _CM.verify_domain_controlled_assets(ws, ws / d["directory"], did)
            if da_doc is not None:
                fw_bad.append(f"{did}(assets_tampered:{','.join(da_doc[1][:3])})")
    _rec(
        "online_domains_firmware",
        not fw_bad,
        (f"{len(online)} 个在线域 16 位封存固件与注册表全部一致" + ("（强制签批发行包已生效）" if req_sealed_doc else "") + ("（受控域文件防热改守卫已生效）" if str(gov_doc.get("domain_files_guard") or "off") == "strict" else "") if online else "空空间（无在线域，无固件需校验）")
        if not fw_bad
        else f"固件或受控域资产异常：{fw_bad}",
    )

    # 6. Volumes directory health & zero symlinks (allows lazy creation for default ./volumes on fresh clone)
    try:
        vbase, vsrc, vdisp = _CM.resolve_volumes_info(ws, env)
        if _CM.is_link_or_junction(vbase):
            _rec("volumes_directory", False, "数据卷根目录禁止为符号链接")
        elif vbase.exists() and not vbase.is_dir():
            _rec("volumes_directory", False, "数据卷根路径已被非目录文件占用")
        elif vsrc == "default" and not vbase.exists():
            _rec("volumes_directory", True, f"默认数据卷根目录就绪（source={vsrc}, dir={vdisp}, 支持首次写入懒创建且非符号链接）")
        elif vbase.is_dir():
            _rec("volumes_directory", True, f"数据卷根目录就绪（source={vsrc}, dir={vdisp}, 非符号链接）")
        else:
            _rec("volumes_directory", False, f"外部数据卷根目录尚未创建（source={vsrc}, dir={vdisp}）")
    except RuntimeError as exc:
        _rec("volumes_directory", False, str(exc))

    # 7. Entrypoint executable bits & business file permissions inside data volumes
    perm_issues: List[Dict[str, str]] = []
    perm_fixed: List[Dict[str, str]] = []
    if os.name == "nt":
        _rec("volumes_file_permissions", True, "Windows 宿主机跳过 POSIX 文件权限位巡检")
    else:
        for ep_rel in ("gewu", "gewu.command", "GewuSpace/tools/gewu_pkg"):
            ep_p = ws / ep_rel
            if not ep_p.exists() or _CM.is_link_or_junction(ep_p):
                continue
            try:
                ep_st = ep_p.lstat()
            except OSError as exc_ep:
                perm_issues.append({"uri": f"<workspace>/{ep_rel}", "mode": "unstatable", "error": type(exc_ep).__name__})
                continue
            if not stat.S_ISREG(ep_st.st_mode):
                continue
            ep_bits = stat.S_IMODE(ep_st.st_mode)
            if (ep_bits & 0o111) == 0 or (ep_bits & 0o400) == 0:
                if fix:
                    try:
                        os.chmod(ep_p, 0o755)
                        perm_fixed.append({"uri": f"<workspace>/{ep_rel}", "from_mode": f"{ep_bits:04o}", "to_mode": "0755"})
                        continue
                    except OSError as exc_ch_ep:
                        perm_issues.append({"uri": f"<workspace>/{ep_rel}", "mode": f"{ep_bits:04o}", "error": type(exc_ch_ep).__name__})
                        continue
                perm_issues.append({"uri": f"<workspace>/{ep_rel}", "mode": f"{ep_bits:04o}"})
        try:
            vbase_p, _, _ = _CM.resolve_volumes_info(ws, env)
        except RuntimeError:
            vbase_p = None
        if vbase_p is not None and not _CM.is_link_or_junction(vbase_p) and vbase_p.is_dir():
            skip_perm_dirs = {"90-system", "_shadows", "_rehearsals"}
            for dvol in sorted(vbase_p.iterdir()):
                if not dvol.name.endswith("-data") or _CM.is_link_or_junction(dvol) or not dvol.is_dir():
                    continue
                dom_label = dvol.name[: -len("-data")]
                for cur, dnames, fnames in os.walk(dvol, topdown=True, followlinks=False):
                    cp = Path(cur)
                    dnames[:] = [
                        dn for dn in sorted(dnames)
                        if not dn.startswith(".") and dn not in skip_perm_dirs and not _CM.is_link_or_junction(cp / dn)
                    ]
                    for fn in sorted(fnames):
                        if fn.startswith(".") or fn.endswith((".key", ".pem")):
                            continue
                        fp = cp / fn
                        if _CM.is_link_or_junction(fp):
                            continue
                        try:
                            st = fp.lstat()
                        except OSError as exc_st:
                            vrel = f"vol://{dom_label}/{fp.relative_to(dvol).as_posix()}"
                            perm_issues.append({"uri": vrel, "mode": "unstatable", "error": type(exc_st).__name__})
                            continue
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        mode_bits = stat.S_IMODE(st.st_mode)
                        if (mode_bits & 0o400) == 0 or (mode_bits & 0o044) == 0:
                            vrel = f"vol://{dom_label}/{fp.relative_to(dvol).as_posix()}"
                            if fix:
                                target_mode = (mode_bits | 0o755) if (mode_bits & 0o100) else (mode_bits | 0o644)
                                try:
                                    os.chmod(fp, target_mode)
                                    perm_fixed.append({"uri": vrel, "from_mode": f"{mode_bits:04o}", "to_mode": f"{target_mode:04o}"})
                                    continue
                                except OSError as exc_ch:
                                    perm_issues.append({"uri": vrel, "mode": f"{mode_bits:04o}", "error": type(exc_ch).__name__})
                                    continue
                            perm_issues.append({"uri": vrel, "mode": f"{mode_bits:04o}"})
        if not perm_issues:
            detail_perm = (
                f"已自动修复 {len(perm_fixed)} 个权限异常的入口脚本或业务文件为 0644/0755"
                if perm_fixed
                else (
                    "空间入口可执行位（0755）正常；数据卷目录尚未初始化，无需检查业务文件权限"
                    if (vbase_p is None or _CM.is_link_or_junction(vbase_p) or not vbase_p.is_dir())
                    else "空间入口可执行位（0755）与数据卷业务目录文件权限正常（无不可读或 0600 异常文件）"
                )
            )
            _rec("volumes_file_permissions", True, detail_perm)
        else:
            sample_p = ", ".join(f"{it['uri']}({it['mode']})" for it in perm_issues[:3])
            more_p = f" 等共 {len(perm_issues)} 个" if len(perm_issues) > 3 else ""
            _rec(
                "volumes_file_permissions",
                False,
                f"检出 {len(perm_issues)} 个入口脚本缺少可执行位或权限过严/不可读的业务文件（{sample_p}{more_p}），请运行 ./gewu.command space doctor --fix 修复为 0755/0644",
            )

    ok_all = not errors
    return (0 if ok_all else 2), {
        "schema": "gewu.space-doctor/1",
        "ok": ok_all,
        "action": "space:doctor",
        "space_version": str(sp_hdr.get("space_version") or SPACE_VERSION),
        "space_id": str(sp_hdr.get("space_id") or ""),
        "checks_total": len(checks),
        "checks_passed": sum(1 for c in checks if c["ok"]),
        "checks": checks,
        "errors": errors,
        **({"permission_issues": perm_issues} if perm_issues else {}),
        **({"fixed_permission_files": perm_fixed} if perm_fixed else {}),
    }


def cmd_governance(ws_root: Path, args: Sequence[str], env: Optional[Mapping[str, str]] = None) -> Tuple[int, Dict[str, Any]]:
    ws = ws_root.resolve()
    eff_env = os.environ if env is None else env
    id_mod = _load_mod("gewu_space_identity", "agent_identity.py")
    if not args:
        st = cmd_status(ws, eff_env)
        return 0, {"schema": "gewu.space-governance/1", "ok": True, "action": "space:governance", "governance": st["governance"]}
    if any(str(tok) in ("-h", "--help") for tok in args) and not any(str(tok) == "--" for tok in args):
        # Verify --help is not a value to a value-taking flag
        j_h = 0
        is_help = False
        while j_h < len(args):
            tk = str(args[j_h])
            if tk in ("-h", "--help"):
                is_help = True
                break
            if tk.startswith("--") and "=" not in tk and j_h + 1 < len(args):
                j_h += 2
                continue
            j_h += 1
        if is_help:
            return 0, {
                "schema": "gewu.space-governance/1",
                "ok": True,
                "usage": [
                    "./gewu.command space governance",
                    "./gewu.command space governance [--identity-mode enforce|remind|auto] [--require-badge on|off] [--acl-mode off|isolate|strict] [--human-control-level delegated|human_only|inherit [--domain <域>]] [--require-sealed on|off] [--domain-files-guard off|warn|strict] [--max-cards <N>] [--max-lines <N>] [--max-egress-bytes <N>] [--tier3-roles <main,reviewer,worker|all|off>] [--by User]",
                ],
                "available_human_control_levels": id_mod.HUMAN_CONTROL_DESCRIPTIONS,
            }

    id_mode: Optional[str] = None
    req_badge_opt: Optional[bool] = None
    acl_mode: Optional[str] = None
    hcl_val: Optional[str] = None
    hcl_dom: Optional[str] = None
    req_sealed_opt: Optional[bool] = None
    dfg_opt: Optional[str] = None
    explicit_by: Optional[str] = None
    explicit_actor_g: Optional[str] = None
    explicit_badge_g = ""
    adm_tok = ""
    anti_updates: Dict[str, int] = {}
    tier3_roles_opt: List[str] = []
    tier3_roles_set = False
    i = 0
    while i < len(args):
        t = str(args[i])
        k, v, eq = (t.split("=", 1)[0], t.split("=", 1)[1], True) if ("=" in t and t.startswith("--")) else (t, (str(args[i + 1]) if i + 1 < len(args) else ""), False)
        if k == "--compact" or (t.startswith("--compact=") and k == "--compact"):
            i += 1
            continue
        if k == "--trace" and (eq or i + 1 < len(args)):
            i += 1 if eq else 2
            continue
        if k in ("--identity-mode", "--require-badge", "--acl-mode", "--human-control-level", "--domain", "--require-sealed", "--domain-files-guard", "--by", "--actor", "--badge", "--admin-token", "--max-cards", "--max-lines", "--max-egress-bytes", "--tier3-roles") and (eq or i + 1 < len(args)):
            if k == "--identity-mode":
                im_v = str(v).strip().lower()
                if im_v not in id_mod.VALID_MODES:
                    raise RuntimeError(f"E_INVALID_IDENTITY_MODE: 非法身份模式 '{v}'（可选：enforce | remind | auto）")
                id_mode = im_v
            elif k == "--require-badge":
                vl = str(v).strip().lower()
                if vl not in ("on", "off", "true", "false", "1", "0", "yes", "no"):
                    raise RuntimeError(f"E_INVALID_FLAG_VALUE: --require-badge 取值须为 on 或 off，收到 {v!r}")
                req_badge_opt = vl in ("on", "true", "1", "yes")
            elif k == "--acl-mode":
                am_v = str(v).strip().lower()
                if am_v not in id_mod.VALID_ACL_MODES:
                    raise RuntimeError(f"E_INVALID_ACL_MODE: 非法 ACL 模式 '{v}'（可选：off | isolate | strict）")
                acl_mode = am_v
            elif k == "--human-control-level":
                hcl_val = str(v).strip().lower()
            elif k == "--domain":
                hcl_dom = str(v).strip()
            elif k == "--require-sealed":
                vl = str(v).strip().lower()
                if vl in ("on", "true", "1", "yes"):
                    req_sealed_opt = True
                elif vl in ("off", "false", "0", "no"):
                    req_sealed_opt = False
                else:
                    raise RuntimeError(f"E_INVALID_FLAG_VALUE: --require-sealed 取值须为 on 或 off，收到 {v!r}")
            elif k == "--domain-files-guard":
                dfg_v = str(v).strip().lower()
                if dfg_v not in _CM.VALID_DOMAIN_FILES_GUARDS:
                    raise RuntimeError(f"E_INVALID_FLAG_VALUE: --domain-files-guard 取值须为 off | warn | strict，收到 {v!r}")
                dfg_opt = dfg_v
            elif k == "--by":
                explicit_by = v
            elif k == "--actor":
                explicit_actor_g = str(v).strip()
            elif k == "--badge":
                explicit_badge_g = str(v).strip()
            elif k == "--admin-token":
                adm_tok = v
            elif k == "--max-cards":
                anti_updates["max_cards_per_query"] = _CM._coerce_positive_int(v, 15, "max_cards_per_query")
            elif k == "--max-lines":
                anti_updates["max_lines_per_window"] = _CM._coerce_positive_int(v, 250, "max_lines_per_window")
            elif k == "--max-egress-bytes":
                anti_updates["max_egress_bytes_per_min"] = _CM._coerce_positive_int(v, 262144, "max_egress_bytes_per_min")
            elif k == "--tier3-roles":
                tier3_roles_opt = _CM._parse_tier3_roles(v)
                tier3_roles_set = True
            i += 1 if eq else 2
            continue
        raise RuntimeError(f"E_UNKNOWN_FLAG: space governance 不支持参数 '{t}'")

    if explicit_actor_g or explicit_badge_g or adm_tok:
        eff_env = {
            **dict(eff_env),
            **({"GEWU_ACTOR": explicit_actor_g} if explicit_actor_g else {}),
            **({"GEWU_BADGE": explicit_badge_g} if explicit_badge_g else {}),
            **({"GEWU_ADMIN_TOKEN": adm_tok} if adm_tok else {}),
        }

    if hcl_dom is not None and hcl_val is None:
        raise RuntimeError("E_INVALID_FLAG_VALUE: --domain 须与 --human-control-level 配合使用")
    if hcl_val is not None:
        if hcl_dom is None:
            if hcl_val == "inherit":
                raise RuntimeError("E_INVALID_FLAG_VALUE: --human-control-level inherit 仅可用于业务域级覆盖，请配合 --domain <业务域> 使用")
            if hcl_val not in id_mod.VALID_HUMAN_CONTROL_LEVELS:
                raise RuntimeError(f"E_INVALID_HUMAN_CONTROL_LEVEL: 非法权限管控等级 '{hcl_val}'（全局可选：delegated | human_only）")
        else:
            hcl_dom = id_mod._normalize_control_domain(ws, hcl_dom)
            if hcl_val not in (*id_mod.VALID_HUMAN_CONTROL_LEVELS, "inherit"):
                raise RuntimeError(f"E_INVALID_HUMAN_CONTROL_LEVEL: 非法权限管控等级 '{hcl_val}'（域级可选：delegated | human_only | inherit）")

    if id_mode is None and req_badge_opt is None and acl_mode is None and hcl_val is None and req_sealed_opt is None and dfg_opt is None and not anti_updates and not tier3_roles_set:
        st0 = cmd_status(ws, eff_env)
        return 0, {"schema": "gewu.space-governance/1", "ok": True, "action": "space:governance", "governance": st0["governance"]}

    if _CM.resolve_effective_mount_mode(ws, eff_env) == "ro":
        raise RuntimeError("E_SPACE_READONLY_MOUNT: 当前空间处于只读挂载（ro），拒绝修改治理策略")

    # Single unified authorization gate BEFORE mutating any config file (atomic with --once grants!)
    cur_gov = _CM.read_space_governance(ws)
    cur_id_m, _ = id_mod.resolve_mode(ws, {})
    cur_rb = id_mod.is_badge_required(ws, {})
    cur_acl_m, _ = id_mod.resolve_acl_mode(ws, {})
    cur_anti = {**_CM._DEFAULT_ANTI_EXFIL, **(cur_gov.get("anti_exfiltration") if isinstance(cur_gov.get("anti_exfiltration"), Mapping) else {})}
    cur_t3_set = set(_CM._parse_tier3_roles(cur_anti.get("tier3_roles")))
    cur_t3_exp = {"main", "reviewer", "worker", "*"} if "*" in cur_t3_set else cur_t3_set
    new_t3_set = set(tier3_roles_opt)
    new_t3_exp = {"main", "reviewer", "worker", "*"} if "*" in new_t3_set else new_t3_set
    t3_downgrade = bool(tier3_roles_set and not (new_t3_exp >= cur_t3_exp))
    by_val = explicit_by or "User"
    admin_initialized = bool(id_mod._admin_config(ws))
    delegated_by_tag = ""
    if admin_initialized:
        gr = id_mod.verify_active_admin_grant(ws, eff_env, explicit_admin_token=adm_tok, consume_once=True)
        if gr is None:
            id_mod._append_admin_audit(ws, "space:governance:denied", ok=False, actor=by_val, detail="admin_auth_required")
            return 2, {
                "ok": False,
                "status": "GUARD: PARAM_FIX",
                "terminal": False,
                "error_code": "E_ADMIN_AUTH_REQUIRED",
                "message": "工作区已启用超管防护，修改空间治理策略须先通过 ./gewu.command admin elevate --passphrase-stdin 提权",
                "exit_code": 2,
                "recovery_argv": ["admin", "status"],
            }
    else:
        env_ac = str(eff_env.get("GEWU_ACTOR") or "").strip()
        sess_rec_g = id_mod.lookup_session_record(ws, eff_env, touch=False)
        is_agent_caller = id_mod._is_agent_caller(ws, eff_env, sess_rec=sess_rec_g) if hasattr(id_mod, "_is_agent_caller") else (
            (sess_rec_g is not None) or (bool(env_ac) and not id_mod._is_human_reserved_actor(env_ac))
        )
        real_ag_g = str((sess_rec_g or {}).get("actor") or env_ac or id_mod.detect_host_hint(eff_env) or "Agent")
        space_hcl, _ = id_mod.resolve_human_control_level(ws, eff_env, domain_id="GewuSpace", domain_alias="space")

        id_downgrade = (id_mode is not None and id_mod._MODE_RANK[id_mode] < id_mod._MODE_RANK[cur_id_m]) or (cur_rb and req_badge_opt is False)
        acl_downgrade = acl_mode is not None and id_mod._ACL_RANK[acl_mode] < id_mod._ACL_RANK[cur_acl_m]
        sealed_downgrade = req_sealed_opt is False and bool(cur_gov.get("require_sealed_releases", False))
        cur_dfg_m = str(cur_gov.get("domain_files_guard") or "off").strip().lower()
        dfg_downgrade = dfg_opt is not None and _CM.DOMAIN_FILES_GUARD_RANK[dfg_opt] < _CM.DOMAIN_FILES_GUARD_RANK.get(cur_dfg_m, 0)
        hcl_downgrade = id_mod._is_human_control_downgrade(ws, level=hcl_val, domain=hcl_dom or "") if hcl_val is not None else False
        anti_downgrade = any(int(v) > int(cur_anti.get(k, v)) for k, v in anti_updates.items()) or t3_downgrade
        any_downgrade = bool(id_downgrade or acl_downgrade or sealed_downgrade or dfg_downgrade or hcl_downgrade or anti_downgrade)
        need_human = bool(anti_updates or tier3_roles_set or req_sealed_opt is not None or dfg_opt is not None)

        if cur_acl_m != "off" and is_agent_caller and (anti_updates or tier3_roles_set or req_sealed_opt is not None or dfg_opt is not None or hcl_val is not None):
            return 2, {
                "ok": False,
                "status": "GUARD: PARAM_FIX",
                "terminal": False,
                "error_code": "E_ACL_FORGE_READONLY",
                "message": f"当前空间已启用数据卷 ACL 隔离（{cur_acl_m}），禁止已签到 Agent 会话直接变更空间治理基线",
                "exit_code": 2,
                "recovery_argv": ["acl", "status"],
            }
        if any_downgrade and (is_agent_caller or not explicit_by or not id_mod._is_human_reserved_actor(explicit_by)):
            id_mod._append_admin_audit(ws, "space:governance:downgrade_blocked", ok=False, actor=(real_ag_g if is_agent_caller else by_val), detail=f"hcl_downgrade={hcl_downgrade},id_downgrade={id_downgrade},acl_downgrade={acl_downgrade},sealed_downgrade={sealed_downgrade},dfg_downgrade={dfg_downgrade},anti_downgrade={anti_downgrade}")
            if hcl_downgrade:
                raise RuntimeError("E_GOVERNANCE_DOWNGRADE_FORBIDDEN: 降级或放宽人类权限管控等级（human_only -> delegated/inherit）须由人类在本地非 Agent 终端显式传入 --by User，禁止 Agent 自行降级")
            if sealed_downgrade:
                raise RuntimeError("E_GOVERNANCE_DOWNGRADE_FORBIDDEN: 关闭 require_sealed_releases 须由人类显式传入 --by User（禁止由 Agent 会话直接变更）")
            if dfg_downgrade:
                raise RuntimeError("E_GOVERNANCE_DOWNGRADE_FORBIDDEN: 降级或关闭 domain_files_guard 须由人类显式传入 --by User（禁止由 Agent 会话自行放宽域文件保护）")
            if acl_downgrade:
                return 2, {
                    "ok": False,
                    "status": "GUARD: PARAM_FIX",
                    "terminal": False,
                    "error_code": "E_ACL_LOOSEN_FORBIDDEN",
                    "message": "未初始化超管口令时，禁止由 Agent 会话或未显式传入人类身份（--by User）降级数据卷 ACL",
                    "exit_code": 2,
                    "recovery_argv": ["admin", "init", "--passphrase-stdin"],
                }
            return 2, {
                "ok": False,
                "status": "GUARD: PARAM_FIX",
                "terminal": False,
                "error_code": "E_IDENTITY_DOWNGRADE_FORBIDDEN",
                "message": "修改空间治理防外泄基线或降级身份守卫须由人类显式传入 --by User（禁止由 Agent 会话直接变更）",
                "exit_code": 2,
                "recovery_argv": ["space", "governance"],
            }
        if is_agent_caller and explicit_by and id_mod._is_human_reserved_actor(explicit_by):
            if space_hcl == "human_only":
                id_mod._append_admin_audit(ws, "space:governance:spoof_blocked", ok=False, actor=real_ag_g, detail="domain=GewuSpace,control_level=human_only")
                return 2, {
                    "ok": False,
                    "status": "GUARD: PARAM_FIX",
                    "terminal": False,
                    "error_code": "E_ACTOR_SPOOF_BLOCKED",
                    "message": "域 'GewuSpace' 当前人类权限管控等级为 human_only（必须由人类亲自执行），禁止已识别 Agent 会话借 --by User/Admin 修改空间治理策略",
                    "exit_code": 2,
                    "recovery_argv": ["whoami"],
                }
            delegated_by_tag = real_ag_g
        if need_human and (not explicit_by or not id_mod._is_human_reserved_actor(explicit_by) or (is_agent_caller and space_hcl != "delegated")):
            return 2, {
                "ok": False,
                "status": "GUARD: PARAM_FIX",
                "terminal": False,
                "error_code": "E_IDENTITY_DOWNGRADE_FORBIDDEN",
                "message": "修改空间治理防外泄基线或签批策略须显式传入 --by User（域 'GewuSpace' 处于 human_only 时须由人类终端亲自执行）",
                "exit_code": 2,
                "recovery_argv": ["space", "governance"],
            }

    # Apply all validated updates cleanly without double-consuming --once tokens
    if id_mode is not None or req_badge_opt is not None or hcl_val is not None:
        id_mod.set_mode(ws, id_mode, require_badge=req_badge_opt, human_control_level=hcl_val, control_domain=hcl_dom, by=by_val)
    if acl_mode is not None:
        id_mod.acl_set_mode(ws, acl_mode, by=by_val)
    gov_patch: Dict[str, Any] = {}
    if id_mode is not None:
        gov_patch["identity_mode"] = id_mode
    if req_badge_opt is not None:
        gov_patch["require_badge"] = req_badge_opt
    if acl_mode is not None:
        gov_patch["acl_mode"] = acl_mode
    if hcl_val is not None:
        if hcl_dom is not None:
            gov_patch["domain_human_control_levels"] = {hcl_dom: hcl_val}
        else:
            gov_patch["human_control_level"] = hcl_val
    if req_sealed_opt is not None:
        gov_patch["require_sealed_releases"] = req_sealed_opt
    if dfg_opt is not None:
        gov_patch["domain_files_guard"] = dfg_opt
    if anti_updates or tier3_roles_set:
        anti_patch: Dict[str, Any] = dict(anti_updates)
        if tier3_roles_set:
            anti_patch["tier3_roles"] = tier3_roles_opt
        gov_patch["anti_exfiltration"] = anti_patch
    if gov_patch:
        _CM.write_space_governance(ws, gov_patch)
    audit_detail = json.dumps(
        {**gov_patch, **({"delegated_by": delegated_by_tag} if delegated_by_tag else {})},
        ensure_ascii=False,
        sort_keys=True,
    )
    id_mod._append_admin_audit(ws, "space:governance:set", ok=True, actor=by_val, detail=audit_detail)
    st2 = cmd_status(ws, eff_env)
    return 0, {"schema": "gewu.space-governance/1", "ok": True, "action": "space:governance", "governance": st2["governance"]}


def _authorize_space_domain_guard_op(
    ws: Path,
    eff_env: Mapping[str, str],
    *,
    action: str,
    explicit_by: Optional[str],
    adm_tok: str,
) -> Tuple[Optional[Tuple[int, Dict[str, Any]]], str, str]:
    id_mod = _load_mod("gewu_space_identity", "agent_identity.py")
    by_val = explicit_by or "User"
    delegated_by_tag = ""
    if id_mod._admin_config(ws):
        gr = id_mod.verify_active_admin_grant(ws, eff_env, explicit_admin_token=adm_tok, consume_once=True)
        if gr is None:
            id_mod._append_admin_audit(ws, f"{action}:denied", ok=False, actor=by_val, detail="admin_auth_required")
            return (
                (2, {"ok": False, "status": "GUARD: PARAM_FIX", "terminal": False, "error_code": "E_ADMIN_AUTH_REQUIRED", "message": "工作区已启用超管防护，封存或解锁域文件须先通过 ./gewu.command admin elevate --passphrase-stdin 提权", "exit_code": 2, "recovery_argv": ["admin", "status"]}),
                by_val,
                delegated_by_tag,
            )
        return None, by_val, delegated_by_tag
    cur_acl_m, _ = id_mod.resolve_acl_mode(ws, {})
    env_ac = str(eff_env.get("GEWU_ACTOR") or "").strip()
    sess_rec = id_mod.lookup_session_record(ws, eff_env, touch=False)
    is_agent = id_mod._is_agent_caller(ws, eff_env, sess_rec=sess_rec) if hasattr(id_mod, "_is_agent_caller") else (
        (sess_rec is not None) or (bool(env_ac) and not id_mod._is_human_reserved_actor(env_ac))
    )
    real_ag = str((sess_rec or {}).get("actor") or env_ac or id_mod.detect_host_hint(eff_env) or "Agent")
    space_hcl, _ = id_mod.resolve_human_control_level(ws, eff_env, domain_id="GewuSpace", domain_alias="space")
    if cur_acl_m != "off" and is_agent:
        return (
            (2, {"ok": False, "status": "GUARD: PARAM_FIX", "terminal": False, "error_code": "E_ACL_FORGE_READONLY", "message": f"当前空间已启用数据卷 ACL 隔离（{cur_acl_m}），禁止已签到 Agent 会话封存或解锁受控域文件", "exit_code": 2, "recovery_argv": ["acl", "status"]}),
            by_val,
            delegated_by_tag,
        )
    if is_agent and explicit_by and id_mod._is_human_reserved_actor(explicit_by):
        if space_hcl == "human_only":
            id_mod._append_admin_audit(ws, f"{action}:spoof_blocked", ok=False, actor=real_ag, detail="domain=GewuSpace,control_level=human_only")
            return (
                (2, {"ok": False, "status": "GUARD: PARAM_FIX", "terminal": False, "error_code": "E_ACTOR_SPOOF_BLOCKED", "message": "域 'GewuSpace' 当前人类权限管控等级为 human_only，禁止 Agent 会话代为封存或解锁受控域文件", "exit_code": 2, "recovery_argv": ["whoami"]}),
                by_val,
                delegated_by_tag,
            )
        delegated_by_tag = real_ag
    if not explicit_by or not id_mod._is_human_reserved_actor(explicit_by) or (is_agent and space_hcl != "delegated"):
        return (
            (2, {"ok": False, "status": "GUARD: PARAM_FIX", "terminal": False, "error_code": "E_IDENTITY_DOWNGRADE_FORBIDDEN", "message": "封存或解锁受控域文件基线须显式传入人类身份 --by User（且 GewuSpace 处于 human_only 时须由人类本地终端亲自执行）", "exit_code": 2, "recovery_argv": ["space", "status"]}),
            by_val,
            delegated_by_tag,
        )
    return None, by_val, delegated_by_tag


def cmd_domain_assets_guard(ws_root: Path, mode: str, args: Sequence[str], env: Optional[Mapping[str, str]] = None) -> Tuple[int, Dict[str, Any]]:
    """Human/admin-gated `space seal-domain <Domain|all> [--lock]` and `space unlock-domain <Domain|all>`."""
    ws = ws_root.resolve()
    eff_env = os.environ if env is None else env
    if _CM.resolve_effective_mount_mode(ws, eff_env) == "ro":
        raise RuntimeError("E_SPACE_READONLY_MOUNT: 当前空间处于只读挂载（ro），拒绝变更域资产封存状态")
    targets: List[str] = []
    lock_ro = False
    explicit_by: Optional[str] = None
    explicit_actor: Optional[str] = None
    explicit_badge = ""
    adm_tok = ""
    i = 0
    while i < len(args):
        t = str(args[i])
        k, v, eq = (t.split("=", 1)[0], t.split("=", 1)[1], True) if ("=" in t and t.startswith("--")) else (t, (str(args[i + 1]) if i + 1 < len(args) else ""), False)
        if k in ("-h", "--help"):
            return 0, {"schema": "gewu.space-domain-seal/1", "ok": True, "usage": [f"./gewu.command space {mode} <Domain|all>" + (" [--lock]" if mode == "seal-domain" else "") + " --by User"]}
        if k == "--lock" and mode == "seal-domain":
            lock_ro = True
            i += 1
            continue
        if k in ("--compact",) or t.startswith("--compact="):
            i += 1
            continue
        if k == "--trace" and (eq or i + 1 < len(args)):
            i += 1 if eq else 2
            continue
        if k in ("--by", "--actor", "--badge", "--admin-token") and (eq or i + 1 < len(args)):
            if k == "--by":
                explicit_by = v
            elif k == "--actor":
                explicit_actor = str(v).strip()
            elif k == "--badge":
                explicit_badge = str(v).strip()
            elif k == "--admin-token":
                adm_tok = v
            i += 1 if eq else 2
            continue
        if not t.startswith("-"):
            targets.append(t)
            i += 1
            continue
        raise RuntimeError(f"E_UNKNOWN_FLAG: space {mode} 不支持参数 '{t}'")
    if len(targets) != 1:
        raise RuntimeError(f"E_MISSING_DOMAIN_TARGET: 用法 ./gewu.command space {mode} <Domain|all> --by User")
    if explicit_actor or explicit_badge or adm_tok:
        eff_env = {**dict(eff_env), **({"GEWU_ACTOR": explicit_actor} if explicit_actor else {}), **({"GEWU_BADGE": explicit_badge} if explicit_badge else {}), **({"GEWU_ADMIN_TOKEN": adm_tok} if adm_tok else {})}
    blocked, by_val, delegated_by_tag = _authorize_space_domain_guard_op(ws, eff_env, action=f"space:{mode}", explicit_by=explicit_by, adm_tok=adm_tok)
    if blocked is not None:
        return blocked
    online = _discover_online_domains(ws)
    raw_t = targets[0].strip()
    if raw_t.lower() == "all":
        chosen = list(online)
    else:
        chosen = [d for d in online if raw_t.casefold() in (d["domain_id"].casefold(), d["cli_alias"].casefold(), d["directory"].casefold())]
    if not chosen:
        raise RuntimeError(f"E_DOMAIN_NOT_FOUND: 未找到在线业务域 '{raw_t}'")
    results: List[Dict[str, Any]] = []
    for d in chosen:
        dom_dir = ws / d["directory"]
        if mode == "seal-domain":
            sres = _CM.write_domain_assets_seal(ws, dom_dir, d["domain_id"])
            ro_cnt = _CM.set_domain_assets_readonly(dom_dir, readonly=True) if lock_ro else 0
            results.append({**sres, "readonly_locked": lock_ro, "chmod_files": ro_cnt})
        else:
            rw_cnt = _CM.set_domain_assets_readonly(dom_dir, readonly=False)
            results.append({"domain_id": d["domain_id"], "readonly_locked": False, "chmod_files": rw_cnt})
    id_mod = _load_mod("gewu_space_identity", "agent_identity.py")
    id_mod._append_admin_audit(ws, f"space:{mode}", ok=True, actor=by_val, detail=json.dumps({"target": raw_t, "lock": lock_ro, "domains": [r["domain_id"] for r in results], **({"delegated_by": delegated_by_tag} if delegated_by_tag else {})}, ensure_ascii=False, sort_keys=True))
    return 0, {"schema": "gewu.space-domain-seal/1", "ok": True, "action": f"space:{mode}", "count": len(results), "domains": results}


def _collect_packs_inventory(ws: Path, online: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    packs_dir = ws / "packs"
    if not packs_dir.is_dir() or _CM.is_link_or_junction(packs_dir):
        return []
    used_by_map: Dict[str, List[str]] = {}
    for d in online:
        dmd = ws / d["directory"] / "DOMAIN.md"
        if not dmd.is_file() or _CM.is_link_or_junction(dmd):
            continue
        norm = dmd.read_text("utf-8", errors="replace").replace("\r\n", "\n")
        if norm.startswith("---\n") and "\n---\n" in norm[4:]:
            hdr = _CM.parse_flat_yaml_lines(norm[4 : norm.find("\n---\n", 4)].split("\n"))
            for up in (hdr.get("uses_packs") or []):
                pid = str(up).strip()
                if pid:
                    used_by_map.setdefault(pid, []).append(d["domain_id"])
    items: List[Dict[str, Any]] = []
    for child in sorted(packs_dir.iterdir()):
        if not child.is_dir() or _CM.is_link_or_junction(child) or child.name.startswith("."):
            continue
        py_f = child / "PACK.yaml"
        ver = "1.0.0"
        if py_f.is_file() and not _CM.is_link_or_junction(py_f):
            hdr_p = _CM.parse_flat_yaml_lines(py_f.read_text("utf-8", errors="replace").splitlines())
            ver = str(hdr_p.get("version") or "1.0.0")
        users = sorted(dict.fromkeys(used_by_map.get(child.name, [])))
        items.append({
            "pack_id": child.name,
            "version": ver,
            "has_skill": (child / "SKILL.md").is_file(),
            "used_by_domains": users,
            "ref_count": len(users),
        })
    return items


def cmd_check_volumes(ws_root: Path, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    ws = ws_root.resolve()
    eff_env = os.environ if env is None else env
    online = _discover_online_domains(ws)
    live_vols, vsrc, vdisp = _collect_live_volumes(ws, online, eff_env)
    vol_git_reports: Dict[str, Any] = {}
    dirty_domains: List[str] = []
    error_domains: List[str] = []
    clean_env = {k: v for k, v in eff_env.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
    if hasattr(_CM, "ensure_portable_git_on_path"):
        clean_env = _CM.ensure_portable_git_on_path(ws, clean_env)
    vmap_json = _CM.build_volume_map_json(ws, eff_env)
    if vmap_json:
        clean_env["GEWU_VOLUME_MAP"] = vmap_json
    py_bin = _runtime_python(ws)
    for d in online:
        vgit = ws / d["directory"] / "tools/volume_git.py"
        if not vgit.is_file() or _CM.is_link_or_junction(vgit):
            vol_git_reports[d["domain_id"]] = {"status": "no_volume_git_tool"}
            continue
        try:
            proc = subprocess.run([py_bin, "-I", "-X", "utf8", *_pycache_args(ws), str(vgit), "status"], cwd=str(ws), env=clean_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
        except subprocess.TimeoutExpired:
            vol_git_reports[d["domain_id"]] = {"status": "timeout"}
            error_domains.append(d["domain_id"])
            continue
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                data = json.loads(proc.stdout).get("data") or {}
                vol_git_reports[d["domain_id"]] = data
                if data.get("git_initialized") and (not data.get("clean", True) or data.get("dirty") or data.get("changed_files", 0)):
                    dirty_domains.append(d["domain_id"])
            except json.JSONDecodeError:
                vol_git_reports[d["domain_id"]] = {"status": "parse_error"}
                error_domains.append(d["domain_id"])
        else:
            vol_git_reports[d["domain_id"]] = {"status": "not_initialized_or_error"}
            error_domains.append(d["domain_id"])
    packs_inv = _collect_packs_inventory(ws, online)
    return {
        "schema": "gewu.space-volumes-check/1",
        "ok": True,
        "action": "space:check-volumes",
        "volumes_source": vsrc,
        "volumes_dir": vdisp,
        "dirty_domains": dirty_domains,
        "error_domains": error_domains,
        "all_volumes_clean": not dirty_domains and not error_domains,
        "volumes": live_vols,
        "volume_git": vol_git_reports,
        "shared_packs": packs_inv,
    }


def _prune_orphan_pycache(ws: Path) -> Tuple[int, int]:
    pyc_root = ws / ".runtime/pycache"
    if not pyc_root.is_dir() or _CM.is_link_or_junction(pyc_root):
        return 0, 0
    removed_files = 0
    reclaimed_bytes = 0
    pyc_real = pyc_root.resolve()
    for cur_s, dnames, fnames in os.walk(pyc_root, topdown=False, followlinks=False):
        cur_p = Path(cur_s)
        if _CM.is_link_or_junction(cur_p):
            continue
        if cur_p != pyc_root:
            try:
                rel_dir = cur_p.relative_to(pyc_root)
            except ValueError:
                continue
            orig_dir: Optional[Path] = None
            if os.name == "nt":
                if rel_dir.parts and len(rel_dir.parts[0]) == 1 and rel_dir.parts[0].isalpha():
                    orig_dir = Path(f"{rel_dir.parts[0]}:\\").joinpath(*rel_dir.parts[1:])
            else:
                orig_dir = Path("/").joinpath(*rel_dir.parts)
            dir_missing = False
            if orig_dir is not None:
                try:
                    dir_missing = not orig_dir.exists()
                except OSError:
                    dir_missing = False
            for fn in fnames:
                if not fn.endswith((".pyc", ".pyo")):
                    continue
                fp = cur_p / fn
                if _CM.is_link_or_junction(fp):
                    continue
                src_missing = dir_missing
                if not src_missing and orig_dir is not None and ".cpython-" in fn:
                    mod_stem = fn.split(".cpython-", 1)[0]
                    if mod_stem:
                        try:
                            src_missing = not (orig_dir / f"{mod_stem}.py").exists() and not (orig_dir / mod_stem).exists()
                        except OSError:
                            src_missing = False
                if src_missing:
                    try:
                        sz = fp.stat().st_size
                        fp.unlink()
                        removed_files += 1
                        reclaimed_bytes += sz
                    except OSError:
                        pass
            try:
                if cur_p.resolve() != pyc_real and not any(cur_p.iterdir()):
                    cur_p.rmdir()
            except OSError:
                pass
    return removed_files, reclaimed_bytes


def cmd_gc(ws_root: Path, *, spill_ttl_hours: float = 24.0, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    import time as _time

    ws = ws_root.resolve()
    eff_env = os.environ if env is None else env
    if not math.isfinite(float(spill_ttl_hours)) or float(spill_ttl_hours) < 0.0:
        raise RuntimeError(f"E_INVALID_FLAG_VALUE: --spill-ttl-hours 须为有限非负数字，收到 {spill_ttl_hours!r}")
    id_mod = _load_mod("gewu_space_identity", "agent_identity.py")
    pruned_sessions = False
    idir = ws / ".runtime/identity"
    if (idir / "sessions.json").is_file() and not _CM.is_link_or_junction(idir / "sessions.json"):
        with id_mod._identity_lock(ws) as locked_dir:
            st = id_mod._load_store_unlocked(locked_dir)
            if id_mod._prune_sessions(st, id_mod._utc_now()):
                id_mod._atomic_write_json(locked_dir / "sessions.json", st)
                pruned_sessions = True

    cutoff = _time.time() - float(spill_ttl_hours) * 3600.0
    removed_spills = 0
    spill_dirs: List[Path] = [ws / ".runtime/_spills"]
    # Scan actual microkernel spill directory: .runtime/workbenches/<alias>/<scope>/_spills/
    wb_root = ws / ".runtime/workbenches"
    if wb_root.is_dir() and not _CM.is_link_or_junction(wb_root):
        for alias_d in sorted(wb_root.iterdir()):
            if not alias_d.is_dir() or _CM.is_link_or_junction(alias_d) or alias_d.name.startswith("."):
                continue
            for sc_d in sorted(alias_d.iterdir()):
                if not sc_d.is_dir() or _CM.is_link_or_junction(sc_d) or sc_d.name.startswith("."):
                    continue
                sp_d = sc_d / "_spills"
                if sp_d.is_dir() and not _CM.is_link_or_junction(sp_d):
                    spill_dirs.append(sp_d)
    try:
        vbase = _CM.resolve_volumes_root(ws, eff_env)
        if vbase.is_dir() and not _CM.is_link_or_junction(vbase):
            for dvol in sorted(vbase.iterdir()):
                if not dvol.is_dir() or _CM.is_link_or_junction(dvol) or not dvol.name.endswith("-data"):
                    continue
                if (dvol / "90-system/tmp/_spills").is_dir():
                    spill_dirs.append(dvol / "90-system/tmp/_spills")
                for sc in sorted(dvol.iterdir()):
                    if sc.is_dir() and not _CM.is_link_or_junction(sc) and not sc.name.startswith((".", "_")) and (sc / "90-system/tmp/_spills").is_dir():
                        spill_dirs.append(sc / "90-system/tmp/_spills")
    except RuntimeError:
        pass
    for s_dir in spill_dirs:
        if not s_dir.is_dir() or _CM.is_link_or_junction(s_dir):
            continue
        for fp in sorted(s_dir.iterdir()):
            if fp.is_file() and not _CM.is_link_or_junction(fp):
                try:
                    if fp.stat().st_mtime <= cutoff:
                        fp.unlink()
                        removed_spills += 1
                except OSError:
                    pass
    removed_pyc, reclaimed_pyc_bytes = _prune_orphan_pycache(ws)
    return {
        "schema": "gewu.space-gc/1",
        "ok": True,
        "action": "space:gc",
        "spill_ttl_hours": float(spill_ttl_hours),
        "sessions_pruned": pruned_sessions,
        "removed_spill_files": removed_spills,
        "removed_orphan_pyc_files": removed_pyc,
        "reclaimed_pycache_bytes": reclaimed_pyc_bytes,
    }


def _read_zip_entry_bounded(zf: zipfile.ZipFile, zi: zipfile.ZipInfo, max_bytes: int) -> bytes:
    buf = bytearray()
    with zf.open(zi, "r") as ef:
        while True:
            chunk = ef.read(65536)
            if not chunk:
                break
            if len(buf) + len(chunk) > max_bytes:
                raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: 条目 '{zi.filename}' 实际解压大小超出上限")
            buf.extend(chunk)
    return bytes(buf)


def cmd_verify_bundle(ws_root: Path, zip_arg: str) -> Dict[str, Any]:
    """Read-only integrity verification of a workspace bundle against GewuSpace/SPACE-BUNDLE-MANIFEST.json (or legacy root manifest)."""
    raw = str(zip_arg or "").strip()
    if not raw:
        raise RuntimeError("E_MISSING_BUNDLE_PATH: space verify-bundle 须指定空间包 .zip 路径")
    zp = Path(raw).expanduser()
    if not zp.is_absolute():
        zp = Path.cwd() / zp
    if _CM.is_link_or_junction(zp):
        raise RuntimeError("E_SYMLINK_REFUSED: 空间包路径禁止符号链接")
    zp = zp.resolve()
    if not zp.is_file():
        raise RuntimeError(f"E_BUNDLE_NOT_FOUND: 未找到空间包文件 '{zp.name}'")
    if not zipfile.is_zipfile(zp):
        raise RuntimeError("E_BUNDLE_INVALID: 输入文件不是合法的 .zip 空间包")
    pkg_mod = _load_mod("gewu_space_pkg_verify", "gewu_pkg")
    max_files, max_file_bytes, max_total_bytes, max_ratio = pkg_mod._zip_limits()
    with zipfile.ZipFile(zp, "r") as zf:
        all_infos = zf.infolist()
        if len(all_infos) > max_files:
            raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: 压缩包条目数超出上限（{len(all_infos)} > {max_files}）")
        seen_paths_cf: Set[str] = set()
        declared_total = 0
        infos: List[zipfile.ZipInfo] = []
        for zi in all_infos:
            nm = zi.filename
            if not nm or "\\" in nm or ":" in nm or "\x00" in nm or nm.startswith("/"):
                raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 非法压缩包路径 '{nm}'")
            pp = PurePosixPath(nm)
            if not pp.parts or any(pt in ("..", ".") for pt in pp.parts):
                raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 检出 '..' 路径穿越条目 '{nm}'")
            norm_rel_cf = pp.as_posix().rstrip("/").casefold()
            if norm_rel_cf in seen_paths_cf:
                raise RuntimeError(f"E_ZIP_DUPLICATE_ENTRY: 压缩包包含重复或仅大小写不同的条目 '{nm}'")
            seen_paths_cf.add(norm_rel_cf)
            unix_mode = (zi.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise RuntimeError(f"E_ZIP_SLIP_BLOCKED: 压缩包内禁止包含符号链接条目 '{nm}'")
            if unix_mode not in (0, 0o100000, 0o040000):
                raise RuntimeError(f"E_ZIP_SPECIAL_FILE_BLOCKED: 压缩包内禁止包含特殊设备或管道条目 '{nm}'")
            if zi.is_dir() or unix_mode == 0o040000:
                continue
            if zi.file_size > max_file_bytes:
                raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: 条目 '{nm}' 声明大小超出单文件上限")
            declared_total += zi.file_size
            if declared_total > max_total_bytes:
                raise RuntimeError("E_ZIP_LIMIT_EXCEEDED: 压缩包声明总大小超出上限")
            if zi.file_size >= 1024 * 1024 or (zi.compress_size == 0 and zi.file_size > 0):
                if zi.compress_size <= 0 or (zi.file_size / zi.compress_size) > max_ratio:
                    raise RuntimeError(f"E_ZIP_LIMIT_EXCEEDED: 条目 '{nm}' 压缩比异常超限（>{max_ratio}:1）")
            infos.append(zi)

        info_by_name = {zi.filename: zi for zi in infos}
        names = list(info_by_name.keys())
        present_mfs = [c for c in _BUNDLE_MANIFEST_CANDIDATES if c in info_by_name]
        if not present_mfs:
            raise RuntimeError("E_SPACE_MANIFEST_MISSING: 空间包缺少 GewuSpace/SPACE-BUNDLE-MANIFEST.json 完整性清单")
        if len(present_mfs) > 1:
            raise RuntimeError("E_SPACE_MANIFEST_TAMPERED: 空间包同时包含多个 SPACE-BUNDLE-MANIFEST.json 歧义清单")
        mf_entry = present_mfs[0]
        try:
            mf_bytes = _read_zip_entry_bounded(zf, info_by_name[mf_entry], min(max_file_bytes, 16 * 1024 * 1024))
            mf = json.loads(mf_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"E_SPACE_MANIFEST_CORRUPT: {mf_entry} 损坏：{exc}") from exc
        if not isinstance(mf, dict) or str(mf.get("schema") or "") != "gewu.space-bundle-manifest/v1":
            raise RuntimeError("E_SPACE_MANIFEST_CORRUPT: 清单 schema 须为 gewu.space-bundle-manifest/v1")
        fmap = mf.get("files")
        if not isinstance(fmap, dict) or not fmap:
            raise RuntimeError("E_SPACE_MANIFEST_CORRUPT: 清单 files 文件哈希表为空或结构非法")
        if str(mf.get("file_count") or "") != str(len(fmap)):
            raise RuntimeError("E_SPACE_MANIFEST_TAMPERED: 清单 file_count 与 files 条目数不一致")
        covered = set(fmap.keys())
        actual = set(names) - {mf_entry}
        unregistered = sorted(actual - covered)
        missing = sorted(covered - actual)
        if unregistered:
            raise RuntimeError(f"E_SPACE_MANIFEST_TAMPERED: 检出未登记的额外条目 '{unregistered[0]}'（共 {len(unregistered)} 项）")
        if missing:
            raise RuntimeError(f"E_SPACE_MANIFEST_TAMPERED: 清单登记条目缺失 '{missing[0]}'（共 {len(missing)} 项）")
        mismatched: List[str] = []
        actual_total = len(mf_bytes)
        for zi in infos:
            if zi.filename == mf_entry:
                continue
            h_b = hashlib.sha256()
            read_n = 0
            with zf.open(zi, "r") as ef:
                while True:
                    chunk = ef.read(65536)
                    if not chunk:
                        break
                    read_n += len(chunk)
                    actual_total += len(chunk)
                    if read_n > max_file_bytes or actual_total > max_total_bytes:
                        raise RuntimeError("E_ZIP_LIMIT_EXCEEDED: 条目实际解压大小超出上限")
                    h_b.update(chunk)
            if h_b.hexdigest()[:16] != str(fmap[zi.filename])[:16]:
                mismatched.append(zi.filename)
        if mismatched:
            raise RuntimeError(f"E_SPACE_MANIFEST_TAMPERED: 条目 '{mismatched[0]}' 16 位哈希校验失败（共 {len(mismatched)} 项）")
        pre = mf.get("prebundled_domains") or []
        if not isinstance(pre, list):
            raise RuntimeError("E_SPACE_MANIFEST_CORRUPT: prebundled_domains 须为数组")
        arch_prefixes = ("GewuSpace/packages/archive/", "packages/archive/")
        for p_b in pre:
            if not isinstance(p_b, dict):
                raise RuntimeError("E_SPACE_MANIFEST_CORRUPT: prebundled_domains 条目结构非法")
            zn_b = str(p_b.get("zip_name") or "")
            if not zn_b or not any(f"{px}{zn_b}" in covered for px in arch_prefixes):
                raise RuntimeError(f"E_SPACE_MANIFEST_TAMPERED: 预置域包 '{zn_b}' 未在清单归档条目中登记")
    return {
        "schema": "gewu.space-bundle-verify/1",
        "ok": True,
        "action": "space:verify-bundle",
        "zip_name": zp.name,
        "zip_sha256_16": _sha16_file(zp),
        "manifest_path": mf_entry,
        "bundle_version": str(mf.get("version") or ""),
        "space_id": str(mf.get("space_id") or ""),
        "signed_by": str(mf.get("signed_by") or ""),
        "manifest_integrity": True,
        "verification_mode": "manifest_sha256_16",
        "provenance_signed": False,
        "verified_files": len(fmap),
        "prebundled_domains": [str(p_b.get("domain_id") or "") for p_b in pre],
    }


def cmd_manifest_sync(
    ws_root: Path,
    args: Sequence[str],
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Atomic gateway command to sync task MANIFEST-*.md metadata and live gate statuses."""
    eff_env = os.environ if env is None else env
    usage = [
        "./gewu.command space manifest-sync --domain <Domain|alias> --scope <Scope> [--title <标题>] [--short-title <短标题>] [--summary <摘要>] [--tags <标签1,标签2>] [--tag <标签>] [--sync-gates]",
    ]
    if any(str(a) in ("-h", "--help", "help") for a in args):
        return 0, {"schema": "gewu.space-manifest-sync/1", "ok": True, "usage": usage}

    id_mod = _load_mod("gewu_space_identity", "agent_identity.py")
    if hasattr(id_mod, "_resolve_effective_mount_mode") and id_mod._resolve_effective_mount_mode(ws_root, eff_env) == "ro":
        raise RuntimeError("E_SPACE_READONLY_MOUNT: 空间当前处于只读挂载（ro），禁止写入任务清单")

    domain_tok = ""
    scope_id = ""
    title_val: Optional[str] = None
    short_title_val: Optional[str] = None
    summary_val: Optional[str] = None
    tags_raw: List[str] = []
    tags_provided = False
    sync_gates = True
    actor_arg = ""

    i = 0
    while i < len(args):
        tok = str(args[i])
        eq = ("=" in tok and tok.startswith("--"))
        k, v = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, (str(args[i + 1]) if i + 1 < len(args) else ""))
        has_v = eq or (i + 1 < len(args))
        step = 1 if eq else 2
        if k == "--sync-gates":
            sync_gates = True
            i += 1
            continue
        if k == "--domain" and has_v:
            domain_tok = v.strip()
            i += step
            continue
        if k == "--scope" and has_v:
            scope_id = v.strip()
            i += step
            continue
        if k == "--title" and has_v:
            title_val = v.strip()
            i += step
            continue
        if k == "--short-title" and has_v:
            short_title_val = v.strip()
            i += step
            continue
        if k == "--summary" and has_v:
            summary_val = v.strip()
            i += step
            continue
        if k == "--tags" and has_v:
            tags_provided = True
            raw_s = v.strip()
            if raw_s.startswith("["):
                try:
                    arr = json.loads(raw_s)
                    if isinstance(arr, list):
                        tags_raw.extend(str(x).strip() for x in arr if str(x).strip())
                except json.JSONDecodeError:
                    tags_raw.extend(t.strip() for t in re.split(r"[,，]+", raw_s) if t.strip())
            else:
                tags_raw.extend(t.strip() for t in re.split(r"[,，]+", raw_s) if t.strip())
            i += step
            continue
        if k == "--tag" and has_v:
            tags_provided = True
            if v.strip():
                tags_raw.append(v.strip())
            i += step
            continue
        if k in ("--actor", "--badge", "--trace") and has_v:
            if k == "--actor":
                actor_arg = v.strip()
            i += step
            continue
        if k == "--compact":
            i += 1
            continue
        raise RuntimeError(f"E_UNKNOWN_FLAG: space manifest-sync 不支持参数 '{tok}'")

    if not domain_tok:
        raise RuntimeError("E_MISSING_DOMAIN: space manifest-sync 须指定 --domain <Domain|alias>")
    if not scope_id:
        raise RuntimeError("E_MISSING_SCOPE: space manifest-sync 须指定 --scope <任务目录ID>")
    if scope_id in (".", "..") or "/" in scope_id or "\\" in scope_id or ".." in scope_id:
        raise RuntimeError(f"E_INVALID_SCOPE: 非法任务作用域 '{scope_id}'")

    # Identity check: respect enforce mode & block read-only roles (planner/reviewer)
    if hasattr(id_mod, "resolve_mode"):
        id_mode, _ = id_mod.resolve_mode(ws_root, eff_env)
        sess_rec = id_mod.lookup_session_record(ws_root, eff_env, touch=False) if hasattr(id_mod, "lookup_session_record") else None
        eff_actor = actor_arg or str(eff_env.get("GEWU_ACTOR") or "").strip() or str((sess_rec or {}).get("actor") or "").strip()
        if id_mode == "enforce" and not eff_actor:
            host_h = id_mod.detect_host_hint(eff_env) if hasattr(id_mod, "detect_host_hint") else ""
            return 2, {
                "ok": False,
                "status": "GUARD: PARAM_FIX",
                "error_code": "E_IDENTITY_REQUIRED",
                "message": "当前工作区处于 enforce 模式，执行 space manifest-sync 须先 checkin 或传入已登记 --actor <代号>",
                "recovery_argv": ["checkin", "--client", host_h or "opencode", "--model", "<模型短名>"],
                "exit_code": 2,
            }
        sp_role = str((sess_rec or {}).get("role") or "").strip().lower()
        if sp_role in ("planner", "reviewer"):
            raise RuntimeError(f"E_READONLY_ROLE: 只读角色（role={sp_role}）禁止修改任务清单")

    dm = _load_mod("gewu_space_domain_mgr", "domain_manager.py")
    overlay_root = ws_root / ".runtime" / "overlay"
    data_root = _CM.resolve_volumes_root(ws_root, eff_env)
    doms = dm.discover_all_domains(ws_root, overlay_root, eff_env)
    dom = dm._find_domain(doms, domain_tok)
    if dom is None:
        raise RuntimeError(f"E_DOMAIN_NOT_FOUND: 未找到业务域 '{domain_tok}'")
    dom_id = str(dom["domain_id"])
    cli_alias = str(dom.get("cli_alias") or "")
    dom_dir = Path(dom["path"])
    sch = dm._load_domain_schemas(dom_dir, domain_id=dom_id)
    strict_rc = bool((sch.get("layout") or {}).get("strict_root_clean", not dom.get("is_overlay")))
    t_dir = (data_root / f"{dom_id}-data") if str(sch.get("scope_mode") or "") == "singleton" else (data_root / f"{dom_id}-data" / scope_id)
    if not t_dir.is_dir() or t_dir.is_symlink():
        raise RuntimeError(f"E_SCOPE_NOT_FOUND: 未找到任务目录 '{dom_id}-data/{scope_id}'")

    cur = dm.read_task_manifest(t_dir, dom_id, scope_id, strict_root_clean=strict_rc)
    merged: Dict[str, Any] = dict(cur)
    merged["domain_title"] = str(dom.get("title") or dom_id)
    merged["cli_alias"] = cli_alias
    if title_val is not None:
        merged["title"] = title_val
    if short_title_val is not None:
        merged["short_title"] = short_title_val
    if summary_val is not None:
        merged["summary"] = summary_val
    if tags_provided:
        seen_t: List[str] = []
        for t in tags_raw:
            ct = t.lstrip("#").strip()
            if ct and ct not in seen_t:
                seen_t.append(ct)
        merged["tags"] = seen_t[:16]

    gates_synced = 0
    if sync_gates:
        gw_py = ws_root / "gewu"
        def _gw_runner(argv_cmd: List[str]) -> Tuple[int, Dict[str, Any]]:
            cmd = [sys.executable, "-I", "-X", "utf8", "-B", str(gw_py), *argv_cmd]
            try:
                cp = subprocess.run(cmd, cwd=str(ws_root), env=dict(eff_env), capture_output=True, text=True, timeout=20)
                txt = (cp.stdout or "").strip()
                pl = json.loads(txt) if txt.startswith("{") else {}
                return cp.returncode, pl if isinstance(pl, dict) else {}
            except Exception:
                return 1, {}
        dom_copy = dict(dom)
        dom_copy["scope_mode"] = sch["scope_mode"]
        live_tasks, _ = dm.collect_domain_live_tasks(dom_copy, data_root, _gw_runner, sch=sch, overlay_root=overlay_root)
        match_t = next((t for t in live_tasks if str(t.get("scope") or "") == scope_id), None)
        if match_t is not None:
            merged["current_gate"] = str(match_t.get("current_gate") or merged.get("current_gate") or "")
            g_list = [
                {
                    "id": str(g.get("id") or ""),
                    "name": str(g.get("name") or ""),
                    "status": str(g.get("status") or "PENDING"),
                    "pass_count": int(g.get("pass_count") or 0),
                }
                for g in (match_t.get("gate_states") or [])
                if isinstance(g, Mapping)
            ]
            if g_list:
                merged["gates"] = g_list
                gates_synced = len(g_list)

    mp = dm.write_task_manifest(t_dir, dom_id, scope_id, merged, strict_root_clean=strict_rc)
    return 0, {
        "schema": "gewu.space-manifest-sync/1",
        "ok": True,
        "action": "space:manifest-sync",
        "domain_id": dom_id,
        "scope": scope_id,
        "manifest_file": mp.name,
        "title": str(merged.get("title") or ""),
        "short_title": str(merged.get("short_title") or ""),
        "summary": str(merged.get("summary") or ""),
        "tags": list(merged.get("tags") or []),
        "current_gate": str(merged.get("current_gate") or ""),
        "gates_synced": gates_synced,
    }


def _http_post_local_json(
    host: str,
    port: int,
    path: str,
    payload: Mapping[str, Any],
    *,
    headers: Mapping[str, str],
    timeout: float = 610.0,
) -> Tuple[int, Optional[Dict[str, Any]]]:
    import http.client
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPConnection(host, int(port), timeout=timeout)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs = {"Content-Type": "application/json", "Accept": "application/json", **dict(headers)}
        conn.request("POST", path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(raw) if raw.strip().startswith("{") else None
        return resp.status, (dict(obj) if isinstance(obj, Mapping) else None)
    except (OSError, http.client.HTTPException, json.JSONDecodeError):
        return 0, None
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def cmd_copilot_run(ws_root: Path, rest: Sequence[str], env: Mapping[str, str]) -> Tuple[int, Dict[str, Any]]:
    """Run a managed Copilot/subagent turn via WebOS -> gewud -> local HarnessBridge with full monitoring & model resolution."""
    engine = ""
    model = ""
    thinking = ""
    domain = "GewuResearch"
    scope = "default"
    permission = "normal"
    title = ""
    session_id = ""
    parent_session = str(env.get("GEWU_COPILOT_SESSION_ID") or "").strip()
    prompt = ""
    prompt_set = False
    spawn_source = "copilot-run"
    async_mode = False
    list_engines = False
    list_models = False
    max_depth = 3
    env_max_d = str(env.get("GEWU_COPILOT_MAX_DEPTH") or "").strip()
    if env_max_d.isdigit():
        max_depth = max(1, min(5, int(env_max_d)))

    i = 0
    while i < len(rest):
        tok = str(rest[i])
        if tok in ("-h", "--help"):
            return 0, {
                "schema": "gewu.space-copilot-run/1",
                "ok": True,
                "usage": (
                    "./gewu.command space copilot-run [--engine <opencode|antigravity|codex|deepseek|openclaw|local-gateway>] "
                    "[--model <model_id>] [--thinking <level>] [--domain <Domain>] [--scope <Scope>] "
                    "[--permission plan|normal|auto] [--title <标题>] [--session-id <sid>] [--parent-session <sid>] "
                    "[--spawn-source <tag>] [--async] [--max-depth <1-5>] --prompt <内容|->\n"
                    "./gewu.command space copilot-run --list-engines\n"
                    "./gewu.command space copilot-run --list-models [--engine <engine>]"
                ),
            }
        if tok == "--async":
            async_mode = True
            i += 1
            continue
        if tok == "--list-engines":
            list_engines = True
            i += 1
            continue
        if tok == "--list-models":
            list_models = True
            i += 1
            continue
        k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
        if k in ("--engine", "--model", "--thinking", "--domain", "--scope", "--permission", "--title", "--session-id", "--parent-session", "--prompt", "--spawn-source", "--max-depth") and (eq or i + 1 < len(rest)):
            if k == "--engine":
                engine = v.strip().lower()
            elif k == "--model":
                model = v.strip()
            elif k == "--thinking":
                thinking = v.strip().lower()
            elif k == "--domain":
                domain = v.strip()
            elif k == "--scope":
                scope = v.strip()
            elif k == "--permission":
                permission = v.strip().lower()
            elif k == "--title":
                title = v.strip()
            elif k == "--session-id":
                session_id = v.strip()
            elif k == "--parent-session":
                parent_session = v.strip()
            elif k == "--prompt":
                prompt = v
                prompt_set = True
            elif k == "--spawn-source":
                spawn_source = v.strip() or "copilot-run"
            elif k == "--max-depth":
                if not re.fullmatch(r"\d+", v.strip()):
                    raise RuntimeError("E_INVALID_FLAG_VALUE: --max-depth 须为 1..5 的整数")
                max_depth = max(1, min(5, int(v.strip())))
            i += 1 if eq else 2
            continue
        raise RuntimeError(f"E_UNKNOWN_FLAG: space copilot-run 不支持参数 '{tok}'")

    if not list_engines and not list_models:
        if prompt == "-" or (not prompt_set and not sys.stdin.isatty()):
            prompt = sys.stdin.read()
        prompt = str(prompt or "").strip()
        if not prompt:
            raise RuntimeError("E_EMPTY_PROMPT: 请通过 --prompt \"<任务指令>\" 或 stdin 传入内容（也可先用 --list-engines / --list-models 查询可用引擎与默认模型）")

    cur_depth = 0
    raw_d = str(env.get("GEWU_COPILOT_DEPTH") or "").strip()
    if raw_d.isdigit():
        cur_depth = int(raw_d)

    payload: Dict[str, Any] = {
        "prompt": prompt,
        "engine": engine,
        "model": model,
        "thinking": thinking,
        "domain": domain,
        "scope": scope,
        "permission_mode": permission,
        "title": title,
        "session_id": session_id,
        "parent_session_id": parent_session,
        "spawn_source": spawn_source,
        "depth": cur_depth,
        "max_depth": max_depth,
        "async": async_mode,
        "list_engines": list_engines,
        "list_models": list_models,
    }

    rt_root = Path(str(env.get("GEWU_RUNTIME_ROOT") or "")).resolve() if str(env.get("GEWU_RUNTIME_ROOT") or "").strip() else (ws_root / ".runtime").resolve()
    svc_dir = rt_root / "services"

    # 1. Prefer live WebOS server so the conversation streams immediately into the desktop "实时任务" UI
    web_reg_p = svc_dir / "web.json"
    web_tok_p = svc_dir / "web-internal.token"
    if web_reg_p.is_file() and not web_reg_p.is_symlink() and web_tok_p.is_file() and not web_tok_p.is_symlink():
        try:
            w_reg = json.loads(web_reg_p.read_text("utf-8"))
            w_pid = int(w_reg.get("pid") or 0)
            w_port = int(w_reg.get("port") or 0)
            w_tok = web_tok_p.read_text("utf-8").strip()
            if _pid_is_alive(w_pid) and w_port > 0 and w_tok:
                st, obj = _http_post_local_json(
                    "127.0.0.1",
                    w_port,
                    "/api/harness/copilot-run",
                    payload,
                    headers={"Authorization": f"Bearer {w_tok}", "X-Gewu-CSRF": w_tok},
                    timeout=30.0 if (list_engines or list_models or async_mode) else 610.0,
                )
                if st > 0 and isinstance(obj, Mapping):
                    return (0 if obj.get("ok") else 2), dict(obj)
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    # 2. Fallback to resident gewud daemon (still runs inside shared HarnessBridge + ledger)
    gw_reg_p = svc_dir / "gewud.json"
    gw_tok_p = svc_dir / "cli-session.token"
    if gw_reg_p.is_file() and not gw_reg_p.is_symlink() and gw_tok_p.is_file() and not gw_tok_p.is_symlink():
        try:
            g_reg = json.loads(gw_reg_p.read_text("utf-8"))
            g_pid = int(g_reg.get("pid") or 0)
            g_port = int(g_reg.get("rpc_port") or 0)
            g_tok = gw_tok_p.read_text("utf-8").strip()
            if _pid_is_alive(g_pid) and g_port > 0 and g_tok:
                st, obj = _http_post_local_json(
                    "127.0.0.1",
                    g_port,
                    "/v1/harness/copilot-run",
                    payload,
                    headers={"X-Gewu-Token": g_tok},
                    timeout=30.0 if (list_engines or list_models or async_mode) else 610.0,
                )
                if st > 0 and isinstance(obj, Mapping):
                    return (0 if obj.get("ok") else 2), dict(obj)
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    # 3. Direct in-process HarnessBridge fallback (always monitored, Watchdog + ledger persisted to .runtime/)
    hb_p = ws_root / "GewuSpace/services/harness_bridge.py"
    if not hb_p.is_file() or hb_p.is_symlink():
        raise RuntimeError("E_HARNESS_UNAVAILABLE: 缺少 GewuSpace/services/harness_bridge.py")
    sp_hb = importlib.util.spec_from_file_location("gewu_space_hb_cli", str(hb_p))
    if sp_hb is None or sp_hb.loader is None:
        raise RuntimeError("E_HARNESS_LOAD_FAILED: 无法加载 HarnessBridge")
    hb_mod = importlib.util.module_from_spec(sp_hb)
    sp_hb.loader.exec_module(hb_mod)
    data_root = _CM.resolve_volumes_root(ws_root, env)

    def _local_rpc(argv_in: List[str], stdin_txt: str = "") -> Dict[str, Any]:
        p_gw = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-B", str(ws_root / "gewu"), *argv_in],
            input=stdin_txt, cwd=str(ws_root), env=dict(env),
            capture_output=True, text=True, timeout=60, check=False,
        )
        return {"ok": p_gw.returncode == 0, "exit_code": p_gw.returncode, "stdout": p_gw.stdout or "", "stderr": p_gw.stderr or ""}

    hb = hb_mod.HarnessBridge(
        data_root,
        hb_mod.DesktopEventHub(),
        _local_rpc,
        runtime_root=rt_root,
        ws_root=ws_root,
        enable_bg_watcher=False,
    )
    try:
        if list_engines:
            return 0, hb.list_engines()
        if list_models:
            res_m = hb.resolve_engine_and_model(engine=engine, model=model)
            return (0 if res_m.get("ok") else 2), res_m
        res_cr = hb.copilot_run(
            prompt=prompt,
            engine=engine,
            model=model,
            thinking=thinking,
            domain=domain,
            scope=scope,
            permission_mode=permission,
            title=title,
            session_id=session_id,
            parent_session_id=parent_session,
            spawn_source=spawn_source,
            depth=cur_depth,
            max_depth=max_depth,
            async_mode=False,  # In-process CLI must complete before process exit
            via="local_harness",
        )
        return (0 if res_cr.get("ok") else 2), res_cr
    finally:
        hb.close()


def dispatch_space_cli(
    ws_root: Path,
    args: Sequence[str],
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    eff_env = os.environ if env is None else env
    try:
        sub = args[0] if args else "status"
        rest = list(args[1:]) if args else []
        if sub in ("-h", "--help", "help"):
            return 0, {
                "schema": "gewu.space-cli/1",
                "ok": True,
                "usage": [
                    "./gewu.command space [status]",
                    "./gewu.command space init [--name <space_name>] [--space-id <id>] [--default-mount-mode rw|ro]",
                    "./gewu.command space sync-catalog",
                    "./gewu.command space doctor [--fix]",
                    "./gewu.command space verify-bundle <workspace-bundle.zip>",
                    "./gewu.command space check-volumes",
                    "./gewu.command space manifest-sync --domain <Domain|alias> --scope <Scope> [--title <标题>] [--short-title <短标题>] [--summary <摘要>] [--tags <标签1,标签2>] [--sync-gates]",
                    "./gewu.command space gc [--spill-ttl-hours <hours>]",
                    "./gewu.command space copilot-run [--engine <engine>] [--model <model>] [--thinking <level>] [--domain <Domain>] [--scope <Scope>] [--permission plan|normal|auto] [--title <标题>] [--session-id <sid>] [--parent-session <sid>] [--async] --prompt <内容|-> | --list-engines | --list-models [--engine <engine>]",
                    "./gewu.command space service [status | start [--port <N>] [--no-peer] | stop | restart | logs [--lines <N>]]",
                    "./gewu.command space update [status | config [--url <url>] [--branch <br>] [--check-mode manual|scheduled] [--interval <min>] [--apply-mode ask|auto] | check [--auto] | revisions [--module <id>] | apply --modules <m1,m2|all> | downgrade --module <id> --ref <ref> | rollback --backup-id <id>]",
                    "./gewu.command space governance [--identity-mode enforce|remind|auto] [--require-badge on|off] [--acl-mode off|isolate|strict] [--human-control-level delegated|human_only|inherit [--domain <域>]] [--require-sealed on|off] [--max-cards <N>] [--max-lines <N>] [--max-egress-bytes <N>] [--tier3-roles <main,reviewer,worker|all|off>] [--by User]",
                ],
            }
        if sub in ("status", "doctor", "check-volumes", "verify-bundle", "init", "sync-catalog", "gc", "service", "copilot-run", "manifest-sync", "update"):
            id_mod = _load_mod("gewu_space_identity", "agent_identity.py")
            if hasattr(id_mod, "inspect_space_tool_dispatch"):
                dec = id_mod.inspect_space_tool_dispatch(ws_root, eff_env, "space", [sub, *rest])
                if not dec.get("allow", True):
                    return 2, _CM.redact_host_paths(
                        {
                            "ok": False,
                            "status": "GUARD: PARAM_FIX" if dec.get("block_recovery") else "GUARD: HALTED",
                            "terminal": not bool(dec.get("block_recovery")),
                            "error_code": str(dec.get("block_code") or "E_SPACE_GUARD_BLOCKED"),
                            "message": str(dec.get("block_message") or "空间写操作被守卫拦截"),
                            "exit_code": 2,
                            **({"recovery_argv": dec["block_recovery"]} if dec.get("block_recovery") else {}),
                        },
                        ws_root=ws_root,
                    )
                rest = list(dec["cleaned_args"][1:]) if dec.get("cleaned_args") else rest
                if dec.get("inject_env"):
                    eff_env = {**dict(eff_env), **dict(dec["inject_env"])}
        if sub == "status":
            if rest:
                raise RuntimeError(f"E_UNKNOWN_FLAG: space status 不支持参数 '{rest[0]}'")
            return 0, _CM.redact_host_paths(cmd_status(ws_root, eff_env), ws_root=ws_root)
        if sub == "check-volumes":
            if rest:
                raise RuntimeError(f"E_UNKNOWN_FLAG: space check-volumes 不支持参数 '{rest[0]}'")
            return 0, _CM.redact_host_paths(cmd_check_volumes(ws_root, eff_env), ws_root=ws_root)
        if sub == "verify-bundle":
            if len(rest) != 1 or str(rest[0]).startswith("-"):
                raise RuntimeError("E_UNKNOWN_FLAG: space verify-bundle 须且仅须指定一个空间包 .zip 路径")
            return 0, _CM.redact_host_paths(cmd_verify_bundle(ws_root, str(rest[0])), ws_root=ws_root)
        if sub == "gc":
            ttl_h = 24.0
            i = 0
            while i < len(rest):
                tok = str(rest[i])
                k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
                if k == "--spill-ttl-hours" and (eq or i + 1 < len(rest)):
                    try:
                        ttl_h = float(v)
                    except ValueError as exc:
                        raise RuntimeError(f"E_INVALID_FLAG_VALUE: --spill-ttl-hours 须为有限非负数字，收到 {v!r}") from exc
                    if not math.isfinite(ttl_h) or ttl_h < 0:
                        raise RuntimeError("E_INVALID_FLAG_VALUE: --spill-ttl-hours 须为有限非负数字")
                    i += 1 if eq else 2
                    continue
                raise RuntimeError(f"E_UNKNOWN_FLAG: space gc 不支持参数 '{tok}'")
            return 0, _CM.redact_host_paths(cmd_gc(ws_root, spill_ttl_hours=ttl_h, env=eff_env), ws_root=ws_root)
        if sub == "sync-catalog":
            if rest:
                raise RuntimeError(f"E_UNKNOWN_FLAG: space sync-catalog 不支持参数 '{rest[0]}'")
            return 0, _CM.redact_host_paths(sync_catalog(ws_root, eff_env), ws_root=ws_root)
        if sub == "doctor":
            fix_mode = False
            for tok in rest:
                if str(tok) == "--fix":
                    fix_mode = True
                else:
                    raise RuntimeError(f"E_UNKNOWN_FLAG: space doctor 不支持参数 '{tok}'（可选：--fix）")
            rc_d, pl_d = cmd_doctor(ws_root, eff_env, fix=fix_mode)
            return rc_d, _CM.redact_host_paths(pl_d, ws_root=ws_root)
        if sub == "init":
            sname, sid, dmm = "", "", ""
            i = 0
            while i < len(rest):
                tok = str(rest[i])
                k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
                if k in ("--name", "--space-id", "--default-mount-mode") and (eq or i + 1 < len(rest)):
                    if k == "--name":
                        sname = v
                    elif k == "--space-id":
                        sid = v
                    elif k == "--default-mount-mode":
                        dmm = v
                    i += 1 if eq else 2
                    continue
                raise RuntimeError(f"E_UNKNOWN_FLAG: space init 不支持参数 '{rest[i]}'")
            return 0, _CM.redact_host_paths(cmd_init(ws_root, space_name=sname, space_id=sid, default_mount_mode=dmm), ws_root=ws_root)
        if sub == "governance":
            rc_g, pl_g = cmd_governance(ws_root, rest, eff_env)
            return rc_g, _CM.redact_host_paths(pl_g, ws_root=ws_root)
        if sub == "manifest-sync":
            rc_ms, pl_ms = cmd_manifest_sync(ws_root, rest, eff_env)
            return rc_ms, _CM.redact_host_paths(pl_ms, ws_root=ws_root)
        if sub == "copilot-run":
            rc_cr, pl_cr = cmd_copilot_run(ws_root, rest, eff_env)
            return rc_cr, _CM.redact_host_paths(pl_cr, ws_root=ws_root)
        if sub in ("seal-domain", "unlock-domain"):
            rc_sd, pl_sd = cmd_domain_assets_guard(ws_root, sub, rest, eff_env)
            return rc_sd, _CM.redact_host_paths(pl_sd, ws_root=ws_root)
        if sub == "service":
            svc_p = ws_root / "GewuSpace/services/service_manager.py"
            if not svc_p.is_file() or svc_p.is_symlink():
                raise RuntimeError("E_SERVICE_MANAGER_MISSING: 缺少 GewuSpace/services/service_manager.py 常驻服务管理模块")
            sp_svc = importlib.util.spec_from_file_location("gewu_space_svc_mgr", str(svc_p))
            if sp_svc is None or sp_svc.loader is None:
                raise RuntimeError("E_SERVICE_MANAGER_LOAD_FAILED: 无法加载常驻服务管理模块")
            svc_mod = importlib.util.module_from_spec(sp_svc)
            sp_svc.loader.exec_module(svc_mod)
            rc_sv, pl_sv = svc_mod.dispatch_service_cli(ws_root, rest, eff_env)
            return rc_sv, _CM.redact_host_paths(pl_sv, ws_root=ws_root)
        if sub == "update":
            upd_p = ws_root / "GewuSpace/services/update_service.py"
            if not upd_p.is_file() or upd_p.is_symlink():
                raise RuntimeError("E_UPDATE_SERVICE_MISSING: 缺少 GewuSpace/services/update_service.py 升级服务模块")
            sp_upd = importlib.util.spec_from_file_location("gewu_space_upd_svc", str(upd_p))
            if sp_upd is None or sp_upd.loader is None:
                raise RuntimeError("E_UPDATE_SERVICE_LOAD_FAILED: 无法加载升级服务模块")
            upd_mod = importlib.util.module_from_spec(sp_upd)
            sp_upd.loader.exec_module(upd_mod)
            rc_up, pl_up = upd_mod.dispatch_update_cli(ws_root, rest, eff_env)
            return rc_up, _CM.redact_host_paths(pl_up, ws_root=ws_root)
        raise RuntimeError(f"E_UNKNOWN_SPACE_OP: 未知的 space 子命令 '{sub}'（可选：status | service | update | copilot-run | init | sync-catalog | doctor | verify-bundle | check-volumes | manifest-sync | gc | governance | seal-domain | unlock-domain）")
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        ec = getattr(exc, "code", "")
        msg = str(exc)
        if not ec:
            ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_SPACE_OP_FAILED"
        is_halt = ec in (
            "E_FIRMWARE_TAMPERED", "E_REGISTRY_CORRUPT", "E_SYMLINK_REFUSED", "E_SPACE_READONLY_MOUNT",
            "E_MOUNT_MODE_ESCALATION", "E_GOVERNANCE_CORRUPT", "E_SPACE_MANIFEST_CORRUPT",
            "E_ADMIN_CONFIG_CORRUPT", "E_ACL_CONFIG_CORRUPT", "E_IDENTITY_CONFIG_CORRUPT",
        )
        return 2, _CM.redact_host_paths(
            {
                "ok": False,
                "status": "GUARD: HALTED" if is_halt else "GUARD: PARAM_FIX",
                "terminal": is_halt,
                "error_code": ec,
                "message": msg,
                "exit_code": 2,
                **({} if is_halt else {"recovery_argv": ["space", "--help"]}),
            },
            ws_root=ws_root,
            env=eff_env,
        )


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    compact = any(t == "--compact" or (t.startswith("--compact=") and t.split("=", 1)[1].strip().lower() in ("true", "1", "yes", "on")) for t in raw_args)
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or _CM.detect_workspace_root(_HERE)).resolve()
    rc, pl = dispatch_space_cli(ws_root, raw_args)
    txt = json.dumps(pl, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(pl, ensure_ascii=False, indent=2)
    sys.stdout.write(txt + "\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
