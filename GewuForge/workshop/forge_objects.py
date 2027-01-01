"""GewuForge object-scope (<YYMM>-<8hex>) manager, bidirectional target lookup & Sandbox Trial / Audit handoff loaders."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from kernel.cli import _refresh_domain_volume_index, generate_yymm_time_hash
from kernel.codec import sha256_16
from kernel.store import KernelError, _read_json_obj, assert_within_fence, atomic_write_text, file_lock, utc_now_iso

_YYMM_HASH_RE = re.compile(r"^[0-9]{4}-[0-9a-f]{8}$")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


def _is_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        if os.name == "nt":
            return bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False
    return False


def _resolve_vbase(ws_root: Path, domain_id: str) -> Path:
    emap = os.environ.get("GEWU_VOLUME_MAP", "").strip()
    if emap:
        try:
            mp = json.loads(emap)
        except json.JSONDecodeError as exc:
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", f"GEWU_VOLUME_MAP 非法 JSON：{exc}", halt=True) from exc
        if isinstance(mp, dict) and (domain_id in mp or "*" in mp):
            raw = str(mp.get(domain_id) or mp.get("*") or "").strip()
            if raw:
                p = Path(raw) if Path(raw).is_absolute() else (ws_root / raw)
                return p.resolve()
    cf = ws_root / ".runtime/volumes-config.json"
    if cf.exists() or _is_link(cf):
        if _is_link(cf) or not cf.is_file():
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", ".runtime/volumes-config.json 禁止符号链接或非常规文件", halt=True)
        try:
            obj = json.loads(cf.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", f".runtime/volumes-config.json 损坏或无法解析：{exc}", halt=True) from exc
        if not isinstance(obj, dict):
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", ".runtime/volumes-config.json 顶层须为 JSON 对象", halt=True)
        vd = str(obj.get("volumes_dir") or "").strip()
        if vd:
            p = Path(vd) if Path(vd).is_absolute() else (ws_root / vd)
            return p.resolve()
    return (ws_root / "volumes").resolve()


def _strip_vol_prefix(raw: str, domain_id: str, alias: str) -> str:
    s = str(raw or "").strip()
    if s.startswith("vol://"):
        body = s[6:].strip("/")
        parts = body.split("/", 1)
        if len(parts) == 2 and parts[0].casefold() in (domain_id.casefold(), alias.casefold()):
            return parts[1].strip("/")
    return s


def _all_existing_scope_names(forge_vol: Path) -> Set[str]:
    names: Set[str] = set()
    if forge_vol.is_dir() and not _is_link(forge_vol):
        for p in forge_vol.iterdir():
            if p.is_dir() and not p.name.startswith((".", "_")):
                names.add(p.name)
    reh_root = forge_vol / "_rehearsals"
    if reh_root.is_dir() and not _is_link(reh_root):
        for p in reh_root.iterdir():
            if p.is_dir() and "__" in p.name:
                names.add(p.name.split("__", 1)[0])
    return names


def resolve_forge_scope_id(
    runtime: Any,
    target_domain: str,
    explicit_scope: Optional[str] = None,
    *,
    rehearsal: Optional[str] = None,
    create_if_missing: bool = True,
) -> str:
    """Resolve GewuForge object scope ID (2612-<8hex> by default) from explicit --scope or target_domain."""
    if explicit_scope and str(explicit_scope).strip():
        return _strip_vol_prefix(str(explicit_scope), "GewuForge", "forge")

    ws_root = runtime.workspace_root
    forge_vol = _resolve_vbase(ws_root, "GewuForge") / "GewuForge-data"
    sid_mode = str((runtime.cfg.get("storage") or {}).get("scope_id_mode") or "default").strip()
    td_key = str(target_domain or "").strip()
    reh_tok = str(rehearsal or "").strip()

    def _resolve_inner() -> str:
        # 1. Rehearsal-scoped lookup first when --rehearsal is active
        if reh_tok:
            reh_root = forge_vol / "_rehearsals"
            if reh_root.is_dir() and not _is_link(reh_root):
                reh_hash_matches: List[str] = []
                reh_legacy: str = ""
                suffix = f"__{reh_tok}"
                for p in sorted(reh_root.iterdir(), key=lambda x: x.name, reverse=True):
                    if not p.is_dir() or _is_link(p) or not p.name.endswith(suffix):
                        continue
                    base_sid = p.name[: -len(suffix)]
                    sm = _read_json_obj(p / "S10-system/scope.json") or _read_json_obj(p / "90-system/scope.json")
                    st_v = str(sm.get("project_status") or sm.get("status") or "active").strip().lower()
                    if st_v in ("archived", "abandoned"):
                        continue
                    if td_key and str(sm.get("target_domain") or "").strip() == td_key:
                        if _YYMM_HASH_RE.fullmatch(base_sid):
                            reh_hash_matches.append(base_sid)
                        elif not reh_legacy:
                            reh_legacy = base_sid
                    elif td_key and base_sid == td_key and not reh_legacy:
                        reh_legacy = base_sid
                if len(reh_hash_matches) == 1:
                    return reh_hash_matches[0]
                if len(reh_hash_matches) > 1:
                    raise KernelError(
                        "E_AMBIGUOUS_FORGE_SCOPE",
                        f"演练 '{reh_tok}' 中存在多个绑定 '{td_key}' 的工程卷（{', '.join(reh_hash_matches)}），请通过 --scope 指定",
                    )
                if reh_legacy:
                    return reh_legacy

        # 2. Formal volume lookup: prefer active <YYMM>-<8hex> bound to target_domain, fallback to legacy <TargetDomain>
        hash_matches: List[str] = []
        legacy_match: str = ""
        if td_key and forge_vol.is_dir() and not _is_link(forge_vol):
            for p in sorted(forge_vol.iterdir(), key=lambda x: x.name, reverse=True):
                if not p.is_dir() or _is_link(p) or p.name.startswith((".", "_")):
                    continue
                sm = _read_json_obj(p / "S10-system/scope.json") or _read_json_obj(p / "90-system/scope.json")
                st_v = str(sm.get("project_status") or sm.get("status") or "active").strip().lower()
                if st_v in ("archived", "abandoned"):
                    continue
                bound_td = str(sm.get("target_domain") or "").strip()
                if bound_td == td_key:
                    if _YYMM_HASH_RE.fullmatch(p.name):
                        hash_matches.append(p.name)
                    elif not legacy_match:
                        legacy_match = p.name
                elif p.name == td_key and not bound_td and not legacy_match:
                    legacy_match = p.name

        if len(hash_matches) == 1:
            return hash_matches[0]
        if len(hash_matches) > 1:
            raise KernelError(
                "E_AMBIGUOUS_FORGE_SCOPE",
                f"存在多个绑定到 '{td_key}' 的造域工程卷（{', '.join(hash_matches)}），请通过 --scope 指定具体对象 ID",
                recovery=["forge", "ops", "--mode", "list-scopes", "--target", td_key],
            )
        if legacy_match:
            return legacy_match

        # 3. Allocate fresh time-ordered <YYMM>-<8hex> object scope (and seed scope.json atomically inside lock)
        new_sid = generate_yymm_time_hash(_all_existing_scope_names(forge_vol)) if sid_mode == "yymm_time_hash" else (td_key or generate_yymm_time_hash(_all_existing_scope_names(forge_vol)))
        if create_if_missing and td_key and os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() != "ro":
            sc_dst = (forge_vol / "_rehearsals" / f"{new_sid}__{reh_tok}") if reh_tok else (forge_vol / new_sid)
            sf_p = sc_dst / "S10-system/scope.json"
            if not sf_p.exists():
                now = utc_now_iso()
                sf_p.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(
                    sf_p,
                    json.dumps(
                        {
                            "schema": "gewu.forge-project/v1",
                            "scope_id": new_sid,
                            "domain_id": "GewuForge",
                            "title": f"{td_key} 造域工程",
                            "target_domain": td_key,
                            "project_status": "exploring",
                            "status": "exploring",
                            "created_at": now,
                            "updated_at": now,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                )
        return new_sid

    if create_if_missing and os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() != "ro":
        forge_vol.mkdir(parents=True, exist_ok=True)
        with file_lock(forge_vol / ".forge-scope-alloc.lock"):
            return _resolve_inner()
    return _resolve_inner()


def sync_forge_scope_meta(
    scope_root: Path,
    scope_id: str,
    *,
    title: str = "",
    target_domain: str = "",
    cli_alias: str = "",
    target_kind: str = "",
    project_status: str = "",
    source_trial_id: str = "",
    source_audit_id: str = "",
    latest_sandbox: str = "",
    latest_release: str = "",
    actor: str = "Agent",
    rehearsal: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist structured project metadata into S10-system/scope.json and refresh GewuForge-data/INDEX.md."""
    sf = scope_root / "S10-system/scope.json"
    sf.parent.mkdir(parents=True, exist_ok=True)
    cur = _read_json_obj(sf) or _read_json_obj(scope_root / "90-system/scope.json")
    now = utc_now_iso()
    merged: Dict[str, Any] = {
        **cur,
        "schema": "gewu.forge-project/v1",
        "scope_id": scope_id,
        "domain_id": "GewuForge",
        "created_at": str(cur.get("created_at") or now),
        "updated_at": now,
        "created_by": str(cur.get("created_by") or actor),
        "updated_by": actor,
    }
    if title:
        merged["title"] = title
    elif not merged.get("title"):
        merged["title"] = f"{target_domain} 造域工程" if target_domain else scope_id
    if target_domain:
        merged["target_domain"] = target_domain
    if cli_alias:
        merged["cli_alias"] = cli_alias
    if target_kind:
        merged["target_kind"] = target_kind
    if project_status:
        merged["project_status"] = project_status
        merged["status"] = project_status
    elif not merged.get("status"):
        merged["project_status"] = "exploring"
        merged["status"] = "exploring"
    if source_trial_id:
        merged["source_trial_id"] = source_trial_id
    if source_audit_id:
        merged["source_audit_id"] = source_audit_id
    if latest_sandbox:
        merged["latest_sandbox"] = latest_sandbox
    if latest_release:
        merged["latest_release"] = latest_release
    atomic_write_text(sf, json.dumps(merged, ensure_ascii=False, indent=2) + "\n")
    if not rehearsal and scope_root.parent.name == "GewuForge-data":
        _refresh_domain_volume_index(scope_root.parent, "GewuForge", "S10-system")
    return merged


def find_domain_publish_zips(
    forge_vol: Path,
    target_domain: str,
    *,
    rehearsal: Optional[str] = None,
) -> Tuple[List[Path], List[Path]]:
    """Return (rehearsal_zips, formal_zips) for target_domain across both 2612-<8hex> and legacy scopes."""
    ver_re = re.compile(rf"^{re.escape(target_domain)}-v(\d+)\.zip$")

    def _ver_key(p: Path) -> Tuple[int, str]:
        m = ver_re.fullmatch(p.name)
        return (int(m.group(1)) if m else -1, p.parent.parent.name)

    reh_zips: List[Path] = []
    formal_zips: List[Path] = []
    reh_tok = str(rehearsal or "").strip()

    if reh_tok:
        reh_root = forge_vol / "_rehearsals"
        if reh_root.is_dir() and not _is_link(reh_root):
            sfx = f"__{reh_tok}"
            for sc_d in sorted(reh_root.iterdir()):
                if not sc_d.is_dir() or _is_link(sc_d) or not sc_d.name.endswith(sfx):
                    continue
                base_sid = sc_d.name[: -len(sfx)]
                sm = _read_json_obj(sc_d / "S10-system/scope.json") or _read_json_obj(sc_d / "90-system/scope.json")
                if str(sm.get("target_domain") or "").strip() != target_domain and base_sid != target_domain:
                    continue
                pub_d = (sc_d / "G05-publish") if (sc_d / "G05-publish").is_dir() else (sc_d / "50-publish")
                if pub_d.is_dir() and not _is_link(pub_d):
                    for zp in pub_d.glob(f"{target_domain}-v*.zip"):
                        if zp.is_file() and not _is_link(zp) and _ver_key(zp)[0] >= 1:
                            reh_zips.append(zp)

    if forge_vol.is_dir() and not _is_link(forge_vol):
        for sc_d in sorted(forge_vol.iterdir()):
            if not sc_d.is_dir() or _is_link(sc_d) or sc_d.name.startswith((".", "_")):
                continue
            sm = _read_json_obj(sc_d / "S10-system/scope.json") or _read_json_obj(sc_d / "90-system/scope.json")
            if str(sm.get("target_domain") or "").strip() != target_domain and sc_d.name != target_domain:
                continue
            pub_d = (sc_d / "G05-publish") if (sc_d / "G05-publish").is_dir() else (sc_d / "50-publish")
            if pub_d.is_dir() and not _is_link(pub_d):
                for zp in pub_d.glob(f"{target_domain}-v*.zip"):
                    if zp.is_file() and not _is_link(zp) and _ver_key(zp)[0] >= 1:
                        formal_zips.append(zp)

    reh_zips.sort(key=_ver_key)
    formal_zips.sort(key=_ver_key)
    return reh_zips, formal_zips


def load_trial_handoff_bundle(ws_root: Path, from_trial_ref: str, *, allow_live_run: bool = False) -> Dict[str, Any]:
    """Read-only verified loader for GewuForge 60-exports/trial-bundle/ or 30-sandbox/<sb>/trial_data/ packages."""
    raw = str(from_trial_ref or "").strip()
    if not raw:
        raise KernelError("E_INVALID_TRIAL_REF", "--from-trial 参数不能为空")
    tid = _strip_vol_prefix(raw, "GewuForge", "forge")
    if tid.endswith("/60-exports/trial-bundle"):
        tid = tid[: -len("/60-exports/trial-bundle")].strip("/")
    if not _SAFE_TOKEN_RE.fullmatch(tid) or ".." in tid:
        raise KernelError("E_INVALID_TRIAL_REF", f"非法 --from-trial 标识：{from_trial_ref!r}")

    forge_vol = _resolve_vbase(ws_root, "GewuForge") / "GewuForge-data"
    if _is_link(forge_vol) or not forge_vol.is_dir():
        raise KernelError("E_TRIAL_VOLUME_MISSING", "工作区尚未存在 GewuForge-data 工程数据卷")
    sc_dir = assert_within_fence(forge_vol, forge_vol / tid)
    bundle_dir = assert_within_fence(sc_dir, sc_dir / "60-exports/trial-bundle")
    sb_root = (sc_dir / "G03-sandbox") if (sc_dir / "G03-sandbox").is_dir() else (sc_dir / "30-sandbox")
    latest_trial_data: Optional[Path] = None
    if sb_root.is_dir() and not _is_link(sb_root):
        sb_dirs = sorted(
            (p for p in sb_root.iterdir() if p.is_dir() and not _is_link(p) and re.fullmatch(r"\d{2,3}", p.name)),
            key=lambda p: (int(p.name), p.name),
        )
        for sbd in reversed(sb_dirs):
            td_cand = sbd / "trial_data"
            if td_cand.is_dir() and not _is_link(td_cand):
                latest_trial_data = td_cand
                break
    has_flat_vol = bool(
        sc_dir.is_dir() and not _is_link(sc_dir)
        and any(p.is_dir() and not _is_link(p) and p.name.endswith("-data") for p in sc_dir.iterdir())
    )
    eff_runs_dir = latest_trial_data if latest_trial_data is not None else (sc_dir if has_flat_vol else None)
    if _is_link(sc_dir) or _is_link(bundle_dir) or not bundle_dir.is_dir():
        if allow_live_run and eff_runs_dir is not None:
            fb_live: Dict[str, Any] = {}
            for fb_p in (eff_runs_dir / "feedback-summary.json", sc_dir / "S10-system/tmp/feedback-summary.json", sc_dir / "90-system/tmp/feedback-summary.json"):
                if fb_p.is_file() and not _is_link(fb_p):
                    try:
                        loaded = json.loads(fb_p.read_text("utf-8"))
                        if isinstance(loaded, dict):
                            fb_live = loaded
                            break
                    except (OSError, json.JSONDecodeError):
                        pass
            return {
                "trial_id": tid,
                "session_kind": "sandbox_trial",
                "manifest": {},
                "blueprint": {},
                "golden_manifest": {},
                "feedback": fb_live,
                "bundle_dir": eff_runs_dir,
                "trial_runs_dir": eff_runs_dir,
                "uri": f"vol://GewuForge/{tid}",
            }
        raise KernelError(
            "E_TRIAL_BUNDLE_MISSING",
            f"未找到沙盘试车归档包 vol://GewuForge/{tid}/60-exports/trial-bundle/（请先完成 forge trial teardown）",
        )

    mf_p = bundle_dir / "trial-manifest.json"
    if _is_link(mf_p) or not mf_p.is_file():
        raise KernelError("E_TRIAL_MANIFEST_MISSING", f"交接包缺少 trial-manifest.json：vol://GewuForge/{tid}/60-exports/trial-bundle/")
    try:
        mf = json.loads(mf_p.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KernelError("E_TRIAL_MANIFEST_CORRUPT", f"trial-manifest.json 损坏：{exc}", halt=True) from exc
    if not isinstance(mf, dict) or mf.get("schema") != "gewu.trial-bundle/v1":
        raise KernelError("E_TRIAL_MANIFEST_CORRUPT", "trial-manifest.json schema 非法（须为 gewu.trial-bundle/v1）", halt=True)

    fmap = mf.get("files") if isinstance(mf.get("files"), dict) else {}
    for rel_k, exp_sha in sorted(fmap.items()):
        rel_s = str(rel_k)
        p_obj = PurePosixPath(rel_s)
        if p_obj.is_absolute() or ".." in p_obj.parts or "\\" in rel_s:
            raise KernelError("E_TRIAL_MANIFEST_CORRUPT", f"交接包清单含非法路径：{rel_s!r}", halt=True)
        fp = assert_within_fence(bundle_dir, bundle_dir.joinpath(*p_obj.parts))
        if _is_link(fp) or not fp.is_file():
            raise KernelError("E_TRIAL_BUNDLE_TAMPERED", f"交接包文件缺失或为符号链接：{rel_s}", halt=True)
        if sha256_16(fp.read_bytes()) != str(exp_sha)[:16]:
            raise KernelError("E_TRIAL_BUNDLE_TAMPERED", f"交接包文件哈希不一致：{rel_s}", halt=True)

    def _rd_opt(name: str) -> Dict[str, Any]:
        p = bundle_dir / name
        if p.is_file() and not _is_link(p):
            try:
                obj = json.loads(p.read_text("utf-8"))
                return obj if isinstance(obj, dict) else {}
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                return {}
        return {}

    return {
        "trial_id": tid,
        "session_kind": str(mf.get("session_kind") or "sandbox_trial"),
        "manifest": mf,
        "blueprint": _rd_opt("blueprint.json"),
        "golden_manifest": _rd_opt("golden-manifest.json"),
        "feedback": _rd_opt("feedback.json"),
        "bundle_dir": bundle_dir,
        **({"trial_runs_dir": eff_runs_dir} if eff_runs_dir is not None else {}),
        "uri": f"vol://GewuForge/{tid}/60-exports/trial-bundle",
    }


def load_audit_handoff_report(
    ws_root: Path,
    *,
    from_audit_ref: str = "",
    target_domain: str = "",
    legacy_audit_scope: str = "",
) -> Tuple[Dict[str, Any], str]:
    """Read-only loader for GewuAudit-data/2612-<8hex>/G02-reports/audit-report.json (with legacy fallback)."""
    aud_vol = _resolve_vbase(ws_root, "GewuAudit") / "GewuAudit-data"
    if from_audit_ref and from_audit_ref.strip():
        aid = _strip_vol_prefix(from_audit_ref.strip(), "GewuAudit", "audit")
        if not _SAFE_TOKEN_RE.fullmatch(aid) or ".." in aid:
            raise KernelError("E_INVALID_AUDIT_REF", f"非法 --from-audit 标识：{from_audit_ref!r}")
        if aud_vol.is_dir() and not _is_link(aud_vol):
            sc_d = assert_within_fence(aud_vol, aud_vol / aid)
            for rel_c in ("G02-reports/audit-report.json", "reports/audit-report.json", "audit-report.json", "60-exports/audit-report.json"):
                fp = sc_d / rel_c
                if fp.is_file() and not _is_link(fp):
                    return json.loads(fp.read_text("utf-8")), f"vol://GewuAudit/{aid}/{rel_c}"
        raise KernelError("E_AUDIT_REPORT_NOT_FOUND", f"未找到审计报告 vol://GewuAudit/{aid}/G02-reports/audit-report.json")

    if aud_vol.is_dir() and not _is_link(aud_vol):
        for sc_d in sorted(aud_vol.iterdir(), key=lambda x: x.name, reverse=True):
            if not sc_d.is_dir() or _is_link(sc_d) or sc_d.name.startswith((".", "_")):
                continue
            sm = _read_json_obj(sc_d / "S10-system/scope.json") or _read_json_obj(sc_d / "90-system/scope.json")
            st_v = str(sm.get("status") or "open").strip().lower()
            if st_v in ("archived", "abandoned"):
                continue
            for rel_c in ("G02-reports/audit-report.json", "reports/audit-report.json", "audit-report.json"):
                fp = sc_d / rel_c
                if not fp.is_file() or _is_link(fp):
                    continue
                try:
                    rep = json.loads(fp.read_text("utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if not isinstance(rep, dict):
                    continue
                rtgt = str(rep.get("target") or "").strip()
                rdoms = [str(x) for x in (rep.get("audited_domains") or [])]
                if not target_domain or rtgt in ("all", target_domain) or target_domain in rdoms or target_domain == "GewuSpace":
                    return rep, f"vol://GewuAudit/{sc_d.name}/{rel_c}"

    # Fallback to legacy GewuForge-data/<Scope>/90-system/reports/latest-audit.json
    forge_vol = _resolve_vbase(ws_root, "GewuForge") / "GewuForge-data"
    cands = [legacy_audit_scope] if legacy_audit_scope else ([target_domain, "SpaceAudit"] if target_domain else ["SpaceAudit"])
    for csc in cands:
        if not csc:
            continue
        for sys_cand in ("S10-system", "90-system"):
            lp = forge_vol / csc / f"{sys_cand}/reports/latest-audit.json"
            if lp.is_file() and not _is_link(lp):
                try:
                    return json.loads(lp.read_text("utf-8")), f"vol://GewuForge/{csc}/{sys_cand}/reports/latest-audit.json"
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    continue
    return {}, ""
