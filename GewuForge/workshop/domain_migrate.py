#!/usr/bin/env python3
"""Schema & field evolution migrator for online domain volumes (`./gewu.command forge migrate`).

Provides zero-kernel-bloat card schema evolution across domain data volumes:
- Supports `--rename old:new`, `--set-default key=val`, `--map-status old:new`, `--drop-unknown`,
  and declarative `migrations:` blocks inside `<Domain>/blueprint.yaml`.
- `--dry-run` / `--check` produces a pure read-only migration plan and post-migration schema preview.
- Live apply acquires `scope_write_lock`, writes a full pre-migration rollback backup, updates cards
  and status-bucket paths atomically, verifies post-apply contract compliance, and auto-rolls back
  100% of files on any verification error.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys as _sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

if not getattr(_sys, "pycache_prefix", None):
    _sys.dont_write_bytecode = True

_FG_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_FG_ROOT / "runtime"), str(_FG_ROOT)):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

from kernel.cli import verify_kernel_admin_if_initialized
from kernel.codec import COMMON_TRACE_ORDER, KERNEL_MANAGED_ORDER, parse_card_markdown, serialize_card_markdown, sha256_16
from kernel.schema import load_and_lint_domain
from kernel.store import (
    IDStore,
    KernelError,
    _recal_assets,
    append_devlog_record,
    assert_within_fence,
    atomic_write_bytes,
    atomic_write_text,
    is_link_or_junction,
    scope_write_lock,
)
from workshop.blueprint_compiler import parse_blueprint_yaml

_PROTECTED_SYSTEM_FIELDS = frozenset({*KERNEL_MANAGED_ORDER, *COMMON_TRACE_ORDER, "id", "object_type", "schema_version"})
_SAFE_SCOPE_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\s]')


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_space_common(ws_root: Path) -> Optional[Any]:
    p = ws_root / "GewuSpace/tools/_common.py"
    if not p.is_file() or is_link_or_junction(p):
        return None
    sp = importlib.util.spec_from_file_location("gw_mig_common", str(p))
    if not sp or not sp.loader:
        return None
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def _resolve_domain_dir(ws_root: Path, target: str) -> Path:
    tgt = str(target or "").strip()
    if not tgt:
        raise KernelError("E_MISSING_TARGET", "缺少 --target <Domain> 参数", recovery=["forge", "migrate", "--help"])
    skip = {"GewuSpace", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "instances", "build", "dist", "logs", "backups"}
    for ch in sorted(ws_root.iterdir()):
        if not ch.is_dir() or is_link_or_junction(ch) or ch.name.startswith(".") or ch.name in skip:
            continue
        dmd = ch / "DOMAIN.md"
        if not dmd.is_file() or is_link_or_junction(dmd):
            continue
        head = dmd.read_text("utf-8", errors="ignore")[:2048]
        m_did = re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)
        m_al = re.search(r'^cli_alias:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)
        did = m_did.group(1) if m_did else ch.name
        al = m_al.group(1) if m_al else ch.name.lower()
        if tgt.casefold() in {ch.name.casefold(), did.casefold(), al.casefold()}:
            return ch
    cand = Path(tgt)
    cand = cand.resolve() if cand.is_absolute() else (ws_root / cand).resolve()
    if cand.is_dir() and (cand / "DOMAIN.md").is_file() and not is_link_or_junction(cand):
        return cand
    raise KernelError("E_UNKNOWN_DOMAIN", f"未找到目标业务域 '{target}'", recovery=["list-domains"])


def _parse_default_value(raw: str) -> Any:
    s = raw.strip()
    if not s:
        return ""
    if s in ("true", "false"):
        return s == "true"
    if s in ("null", "~"):
        return None
    if re.fullmatch(r"-?(?:0|[1-9]\d*)", s):
        return int(s)
    if re.fullmatch(r"-?(?:0|[1-9]\d*)\.\d+", s):
        return float(s)
    if (s.startswith("[") and s.endswith("]")) or (s.startswith("{") and s.endswith("}")) or (s.startswith('"') and s.endswith('"')):
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return s
    return s


def _load_blueprint_migrations(dom_dir: Path, migration_id: str = "") -> List[Dict[str, Any]]:
    bp_p = dom_dir / "blueprint.yaml"
    if not bp_p.is_file() or is_link_or_junction(bp_p):
        return []
    bp = parse_blueprint_yaml(bp_p.read_text("utf-8-sig"))
    raw_migs = bp.get("migrations")
    if not isinstance(raw_migs, list):
        return []
    rules: List[Dict[str, Any]] = []
    for item in raw_migs:
        if not isinstance(item, Mapping):
            continue
        mid = str(item.get("id") or "").strip()
        if migration_id and mid != migration_id:
            continue
        ot = str(item.get("object_type") or "").strip()
        rules.append({
            "id": mid or "blueprint",
            "types": {ot} if ot else set(),
            "renames": {str(k): str(v) for k, v in (item.get("rename_fields") or {}).items()},
            "defaults": dict(item.get("set_defaults") or {}),
            "status_map": {str(k): str(v) for k, v in (item.get("map_statuses") or {}).items()},
            "drop_unknown": bool(item.get("drop_unknown", False)),
        })
    return rules


def _allowed_fields_for_spec(spec: Mapping[str, Any]) -> Set[str]:
    req = [str(x) for x in (spec.get("required") or spec.get("required_fields") or [])]
    opt = [str(x) for x in (spec.get("optional") or spec.get("optional_fields") or [])]
    mng = [str(x) for x in (spec.get("managed_fields") or [])]
    trn = [str(x) for x in (spec.get("transient_fields") or [])]
    enm = [str(k) for k in (spec.get("enums") or {}).keys()] if isinstance(spec.get("enums"), Mapping) else []
    tps = [str(k) for k in (spec.get("types") or {}).keys()] if isinstance(spec.get("types"), Mapping) else []
    emp = [str(x) for x in (spec.get("allow_empty") or [])]
    att_fields: List[str] = []
    if spec.get("citation_field"):
        att_fields.append(str(spec["citation_field"]))
    slots = spec.get("attachments")
    if isinstance(slots, Mapping):
        for scfg in slots.values():
            if isinstance(scfg, Mapping):
                for fk in ("path_field", "name_field", "sha_field"):
                    if scfg.get(fk):
                        att_fields.append(str(scfg[fk]))
    return set(_PROTECTED_SYSTEM_FIELDS) | {"status", "title", *req, *opt, *mng, *trn, *enm, *tps, *emp, *att_fields}


def _compute_target_rel_path(store: IDStore, spec: Mapping[str, Any], card_id: str, meta: Mapping[str, Any], cur_rel: str) -> str:
    if cur_rel.startswith(f"{store.cold_dir_name}/") or f"/{store.cold_dir_name}/" in cur_rel:
        return cur_rel
    return store._layout_path(
        spec,
        card_id,
        str(meta.get("title") or card_id),
        str(meta.get("status") or "active"),
        cur_rel,
        None,
        meta=meta,
    )


def _collect_companion_dir_moves(
    store: IDStore,
    spec: Mapping[str, Any],
    cid: str,
    old_meta: Mapping[str, Any],
    new_meta: Mapping[str, Any],
    old_rel: str,
    new_rel: str,
) -> List[Tuple[str, str, str]]:
    """Return list of (kind, src_rel, dst_rel) for companion directories/files moving with a relocated card."""
    if old_rel == new_rel:
        return []
    sc_root = store.scope_root
    moves: List[Tuple[str, str, str]] = []
    seen_srcs: Set[str] = set()

    old_pkg_dir = store._pkg_card_dir(spec, cid, old_rel)
    if old_pkg_dir is not None and old_pkg_dir.is_dir() and not is_link_or_junction(old_pkg_dir):
        old_pkg_rel = old_pkg_dir.relative_to(sc_root).as_posix()
        new_pkg_rel = PurePosixPath(new_rel).parent.as_posix()
        if old_pkg_rel != new_pkg_rel:
            for sub_f in sorted(old_pkg_dir.rglob("*")):
                if is_link_or_junction(sub_f) or not sub_f.is_file():
                    continue
                s_rel = sub_f.relative_to(sc_root).as_posix()
                if s_rel == old_rel or s_rel in seen_srcs:
                    continue
                tail_rel = sub_f.relative_to(old_pkg_dir).as_posix()
                moves.append(("file", s_rel, f"{new_pkg_rel}/{tail_rel}"))
                seen_srcs.add(s_rel)

    slots = spec.get("attachments")
    if isinstance(slots, Mapping):
        for scfg in slots.values():
            if not isinstance(scfg, Mapping) or not scfg.get("path"):
                continue
            old_s_rel, old_s_p = store._expand_slot(spec, scfg, cid, old_meta, card_rel=old_rel)
            new_s_rel, _ = store._expand_slot(spec, scfg, cid, new_meta, card_rel=new_rel)
            if not old_s_rel or not new_s_rel or old_s_rel == new_s_rel or old_s_rel in seen_srcs or old_s_p is None:
                continue
            if old_s_p.exists() and not is_link_or_junction(old_s_p):
                mk = "dir" if old_s_p.is_dir() else "file"
                moves.append((mk, old_s_rel, new_s_rel))
                seen_srcs.add(old_s_rel)

    old_par = PurePosixPath(old_rel).parent
    new_par = PurePosixPath(new_rel).parent
    if old_par != new_par:
        old_stem_rel = PurePosixPath(old_rel).with_suffix("").as_posix()
        new_stem_rel = PurePosixPath(new_rel).with_suffix("").as_posix()
        old_stem_dir = sc_root / old_stem_rel
        if old_stem_rel not in seen_srcs and old_stem_dir.is_dir() and not is_link_or_junction(old_stem_dir):
            moves.append(("dir", old_stem_rel, new_stem_rel))
            seen_srcs.add(old_stem_rel)
        old_id_rel = (old_par / cid).as_posix()
        new_id_rel = (new_par / cid).as_posix()
        old_id_dir = sc_root / old_id_rel
        if old_id_rel not in seen_srcs and old_id_rel != old_stem_rel and old_id_dir.is_dir() and not is_link_or_junction(old_id_dir):
            moves.append(("dir", old_id_rel, new_id_rel))
            seen_srcs.add(old_id_rel)
    return moves


def _apply_rules_to_card(
    store: IDStore,
    card_path: Path,
    rel_path: str,
    rules: Sequence[Mapping[str, Any]],
) -> Optional[Dict[str, Any]]:
    raw_txt = card_path.read_text("utf-8")
    meta_in, body, footer = parse_card_markdown(raw_txt)
    ot = str(meta_in.get("object_type") or "").strip()
    cid = str(meta_in.get("id") or "").strip()
    if not ot or not cid or ot not in store.objects:
        return None
    spec = store.objects[ot]
    meta = copy.deepcopy(dict(meta_in))
    changes: List[str] = []

    for rule in rules:
        r_types = rule.get("types") or set()
        if r_types and ot not in r_types:
            continue
        for old_k, new_k in (rule.get("renames") or {}).items():
            if old_k in _PROTECTED_SYSTEM_FIELDS or new_k in _PROTECTED_SYSTEM_FIELDS:
                raise KernelError("E_MIGRATE_PROTECTED_FIELD", f"禁止重命名微内核受管字段：{old_k} -> {new_k}")
            if old_k in meta:
                val_old = meta.pop(old_k)
                if new_k not in meta or meta[new_k] in (None, "", []):
                    meta[new_k] = val_old
                    changes.append(f"rename:{old_k}->{new_k}")
                else:
                    changes.append(f"drop_shadowed:{old_k}")
        for def_k, def_v in (rule.get("defaults") or {}).items():
            if def_k in _PROTECTED_SYSTEM_FIELDS:
                raise KernelError("E_MIGRATE_PROTECTED_FIELD", f"禁止覆写微内核受管字段默认值：{def_k}")
            if def_k not in meta or meta[def_k] in (None, ""):
                meta[def_k] = copy.deepcopy(def_v)
                changes.append(f"default:{def_k}={json.dumps(def_v, ensure_ascii=False)}")
        s_map = rule.get("status_map") or {}
        cur_st = str(meta.get("status") or "")
        if cur_st in s_map and s_map[cur_st] != cur_st:
            new_st = str(s_map[cur_st])
            meta["status"] = new_st
            changes.append(f"status:{cur_st}->{new_st}")
        if rule.get("drop_unknown"):
            allowed = _allowed_fields_for_spec(spec)
            for k_cur in list(meta.keys()):
                if k_cur not in allowed:
                    meta.pop(k_cur, None)
                    changes.append(f"drop_unknown:{k_cur}")

    if not changes:
        return None

    meta["updated_at"] = _utc_now()
    req_order = [str(x) for x in (spec.get("required") or spec.get("required_fields") or [])]
    opt_order = [str(x) for x in (spec.get("optional") or spec.get("optional_fields") or [])]
    extra_order = tuple([*req_order, *opt_order])
    new_rel = _compute_target_rel_path(store, spec, cid, meta, rel_path)
    new_body = body
    companion_moves: List[Tuple[str, str, str]] = []
    if new_rel != rel_path:
        changes.append(f"relocate:{rel_path}->{new_rel}")
        recal_body = _recal_assets(body, new_rel, store.system_dir_name)
        if recal_body != body:
            new_body = recal_body
            changes.append("recal_assets")
            if "body_sha256" in meta:
                meta["body_sha256"] = sha256_16(new_body.strip())
        store._sync_moved_card_path_fields(spec, cid, meta, new_rel)
        companion_moves = _collect_companion_dir_moves(store, spec, cid, meta_in, meta, rel_path, new_rel)
        for m_kind, m_src, m_dst in companion_moves:
            changes.append(f"companion_{m_kind}:{m_src}->{m_dst}")
    rendered = serialize_card_markdown(meta, new_body, auto_footer=footer, extra_field_order=extra_order)
    return {
        "id": cid,
        "object_type": ot,
        "old_rel_path": rel_path,
        "new_rel_path": new_rel,
        "companion_moves": companion_moves,
        "changes": changes,
        "rendered": rendered,
        "new_meta": meta,
    }


_LIST_TYPED_SYSTEM_FIELDS = frozenset({
    "upstream_ids", "constraint_ids", "member_ids", "requirement_ids",
    "anchors", "tags", "aliases", "decisions", "open_questions",
})


def _check_field_type(val: Any, expected_type: str) -> bool:
    et = expected_type.strip().lower()
    if et in ("str", "string", "text"):
        return isinstance(val, str)
    if et in ("int", "integer"):
        return isinstance(val, int) and not isinstance(val, bool)
    if et in ("float", "number"):
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    if et in ("bool", "boolean"):
        return isinstance(val, bool)
    if et in ("list", "array", "list[str]", "str_list"):
        return isinstance(val, list)
    if et in ("dict", "map", "mapping", "object"):
        return isinstance(val, Mapping)
    return True


def _validate_card_meta_against_spec(cfg: Mapping[str, Any], objects: Mapping[str, Any], cid: str, ot: str, meta: Mapping[str, Any]) -> List[str]:
    errs: List[str] = []
    if ot not in objects:
        return [f"{cid}: 未知对象类型 '{ot}'"]
    sp = objects[ot]
    allowed_sts = [str(s) for s in (sp.get("statuses") or ["active"])]
    cur_st = str(meta.get("status") or "")
    if cur_st not in allowed_sts:
        errs.append(f"{cid}: 状态 '{cur_st}' 不在允许集合 {allowed_sts} 内")
    req_list = [str(rf) for rf in (sp.get("required") or sp.get("required_fields") or [])]
    req_set = set(req_list)
    allow_empty_set = {str(x) for x in (sp.get("allow_empty") or [])}
    for rfs in req_list:
        if rfs not in meta or meta[rfs] is None or (meta[rfs] == "" and rfs not in allow_empty_set):
            errs.append(f"{cid}: 缺少必填字段 '{rfs}'")
    enums_map = sp.get("enums")
    if isinstance(enums_map, Mapping):
        for ek, evals in enums_map.items():
            eks = str(ek)
            if eks not in meta or meta[eks] is None or not isinstance(evals, list) or not evals:
                continue
            allow_ev = [str(x) for x in evals]
            v_cur = meta[eks]
            if v_cur == "" and "" not in allow_ev and eks not in req_set:
                continue
            if isinstance(v_cur, list):
                bad_ev = [str(x) for x in v_cur if str(x) not in allow_ev]
                if bad_ev:
                    errs.append(f"{cid}: 字段 '{eks}' 枚举值 {bad_ev} 不在允许集合 {allow_ev} 内")
            elif str(v_cur) not in allow_ev:
                errs.append(f"{cid}: 字段 '{eks}' 取值 '{v_cur}' 不在允许枚举 {allow_ev} 内")
    types_map = sp.get("types")
    if isinstance(types_map, Mapping):
        for tk, tspec in types_map.items():
            tks = str(tk)
            if tks not in meta or meta[tks] is None:
                continue
            exp_t = str(tspec.get("type") if isinstance(tspec, Mapping) else tspec)
            if exp_t and not _check_field_type(meta[tks], exp_t):
                errs.append(f"{cid}: 字段 '{tks}' 类型与声明 '{exp_t}' 不符")
    for lfk in _LIST_TYPED_SYSTEM_FIELDS:
        if lfk in meta and meta[lfk] is not None and not isinstance(meta[lfk], list):
            if not (isinstance(types_map, Mapping) and lfk in types_map):
                errs.append(f"{cid}: 关联列表字段 '{lfk}' 须为列表类型")
    strict = bool(((cfg.get("meta") or {}).get("strict_fields", True)))
    if strict:
        allowed_f = _allowed_fields_for_spec(sp)
        unk = sorted(k for k in meta.keys() if k not in allowed_f)
        if unk:
            errs.append(f"{cid}: 存在未声明字段 {unk}（可附加 --drop-unknown 清理）")
    return errs


def run_domain_migration(
    ws_root: Path,
    *,
    target_domain: str,
    scope: str = "",
    types: Sequence[str] = (),
    renames: Mapping[str, str] = {},
    defaults: Mapping[str, Any] = {},
    status_map: Mapping[str, str] = {},
    drop_unknown: bool = False,
    migration_id: str = "",
    dry_run: bool = False,
    actor: str = "User",
) -> Dict[str, Any]:
    ws = ws_root.resolve()
    dom_dir = _resolve_domain_dir(ws, target_domain)
    cfg, lint_rep = load_and_lint_domain(dom_dir, require_full_cartridge=True)
    if lint_rep.errors:
        raise KernelError("E_SCHEMA_LINT_FAILED", f"{dom_dir.name} 当前契约静态校验未通过：" + "；".join(lint_rep.errors[:3]))

    did = str(cfg.get("domain_id") or dom_dir.name)
    alias = str(cfg.get("cli_alias") or did.lower())
    smode = str(((cfg.get("storage") or {}).get("scope_mode")) or "scoped_instance")
    is_single = (smode == "singleton")

    rules: List[Dict[str, Any]] = []
    has_cli_rule = bool(renames or defaults or status_map or drop_unknown)
    bp_rules = _load_blueprint_migrations(dom_dir, migration_id=migration_id)
    if migration_id and not bp_rules:
        raise KernelError("E_MIGRATION_ID_NOT_FOUND", f"{dom_dir.name}/blueprint.yaml 未找到 migrations.id={migration_id!r}")
    if bp_rules and (migration_id or not has_cli_rule):
        rules.extend(bp_rules)
    if has_cli_rule:
        rules.append({
            "id": "cli",
            "types": {t.strip() for t in types if t.strip()},
            "renames": dict(renames),
            "defaults": dict(defaults),
            "status_map": dict(status_map),
            "drop_unknown": bool(drop_unknown),
        })

    cm = _load_space_common(ws)
    vbase = cm.resolve_volumes_root(ws, os.environ, did) if (cm is not None and hasattr(cm, "resolve_volumes_root")) else (ws / "volumes").resolve()
    dvol = Path(vbase) / f"{did}-data"

    sc_norm = str(scope or "").strip()
    if sc_norm and (sc_norm.startswith((".", "_")) or ".." in sc_norm or _SAFE_SCOPE_RE.search(sc_norm)):
        raise KernelError("E_INVALID_SCOPE_ID", f"非法 --scope 参数：{scope!r}")

    scope_targets: List[Tuple[str, Path]] = []
    if dvol.is_dir() and not is_link_or_junction(dvol):
        if is_single:
            scope_targets.append(("default", dvol))
        elif sc_norm:
            sp = dvol / sc_norm
            if not sp.is_dir() or is_link_or_junction(sp):
                raise KernelError("E_SCOPE_NOT_FOUND", f"未找到实例卷 vol://{did}/{sc_norm}")
            scope_targets.append((sc_norm, sp))
        else:
            for sp in sorted(dvol.iterdir()):
                if sp.is_dir() and not is_link_or_junction(sp) and not sp.name.startswith((".", "_")):
                    scope_targets.append((sp.name, sp))

    scope_reports: List[Dict[str, Any]] = []
    total_scanned = 0
    total_migrated = 0
    all_remaining_issues: List[str] = []

    for sc_id, sc_root in scope_targets:
        ro_store = IDStore(cfg, sc_root, sc_id, mount_mode="ro")
        sys_dir = ro_store.system_dir_name
        card_files: List[Tuple[str, Path]] = []
        for fp in sorted(sc_root.rglob("*.md")):
            if is_link_or_junction(fp) or not fp.is_file():
                continue
            rel = fp.relative_to(sc_root).as_posix()
            top = rel.split("/", 1)[0]
            if top == sys_dir or top.startswith(".") or top in ("00-index", "60-workbench") or fp.name in ("INDEX.md", "README.md"):
                continue
            raw_head = fp.read_text("utf-8", errors="ignore")[:512]
            if not raw_head.startswith("---\n") or "object_type:" not in raw_head or "id:" not in raw_head:
                continue
            card_files.append((rel, fp))

        planned: List[Dict[str, Any]] = []
        post_issues: List[str] = []
        for rel_p, fp in card_files:
            total_scanned += 1
            plan_item = _apply_rules_to_card(ro_store, fp, rel_p, rules) if rules else None
            if plan_item is not None:
                planned.append(plan_item)
                eff_meta = plan_item["new_meta"]
                eff_ot = plan_item["object_type"]
                eff_cid = plan_item["id"]
            else:
                m_cur, _, _ = parse_card_markdown(fp.read_text("utf-8"))
                eff_meta = m_cur
                eff_ot = str(m_cur.get("object_type") or "")
                eff_cid = str(m_cur.get("id") or rel_p)
            if eff_ot:
                for iss in _validate_card_meta_against_spec(cfg, ro_store.objects, eff_cid, eff_ot, eff_meta):
                    post_issues.append(f"{sc_id}/{iss}")

        all_remaining_issues.extend(post_issues)
        backup_rel = ""
        if not dry_run and planned:
            if post_issues:
                raise KernelError(
                    "E_MIGRATE_SCHEMA_INCOMPLETE",
                    f"迁移预检未通过（迁移后仍存在 {len(post_issues)} 项契约冲突，首项：{post_issues[0]}），已中止写入",
                    extra={"remaining_issues": post_issues[:20]},
                )
            with scope_write_lock(sc_root, sys_dir):
                originals: Dict[str, bytes] = {}
                created_rels: List[str] = []
                moved_companion_pairs: List[Tuple[str, Path, Path]] = []
                stems_p = sc_root / sys_dir / "state/card-stems.json"
                orig_stems_bytes: Optional[bytes] = (
                    stems_p.read_bytes() if (stems_p.is_file() and not is_link_or_junction(stems_p)) else None
                )
                for item in planned:
                    old_f = assert_within_fence(sc_root, sc_root / item["old_rel_path"], allow_missing_leaf=False)
                    originals[item["old_rel_path"]] = old_f.read_bytes()
                    if item["new_rel_path"] != item["old_rel_path"]:
                        new_f = assert_within_fence(sc_root, sc_root / item["new_rel_path"], allow_missing_leaf=True)
                        if new_f.exists():
                            raise KernelError("E_MIGRATE_PATH_COLLISION", f"迁移目标路径已存在：{item['new_rel_path']}")
                        created_rels.append(item["new_rel_path"])
                    for m_kind, m_src_rel, m_dst_rel in (item.get("companion_moves") or []):
                        src_cp = assert_within_fence(sc_root, sc_root / m_src_rel, allow_missing_leaf=False)
                        dst_cp = assert_within_fence(sc_root, sc_root / m_dst_rel, allow_missing_leaf=True)
                        if dst_cp.exists():
                            raise KernelError("E_MIGRATE_PATH_COLLISION", f"伴生目录/附件迁移目标已存在：{m_dst_rel}")
                        moved_companion_pairs.append((m_kind, src_cp, dst_cp))

                ts_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                bkp_dir = sc_root / sys_dir / "tmp"
                bkp_dir.mkdir(parents=True, exist_ok=True)
                bkp_file = bkp_dir / f"migrate-backup-{ts_tag}.json"
                bkp_payload = {
                    "schema": "gewu.migrate-backup/v1",
                    "domain": did,
                    "scope": sc_id,
                    "actor": actor,
                    "created_at": _utc_now(),
                    "cards": {k: v.decode("utf-8", errors="replace") for k, v in originals.items()},
                }
                atomic_write_text(bkp_file, json.dumps(bkp_payload, ensure_ascii=False, indent=2) + "\n")
                backup_rel = f"vol://{did}/{sc_id}/{sys_dir}/tmp/{bkp_file.name}"

                applied_companions: List[Tuple[str, Path, Path]] = []
                try:
                    for m_kind, src_cp, dst_cp in moved_companion_pairs:
                        dst_cp.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(src_cp), str(dst_cp))
                        applied_companions.append((m_kind, src_cp, dst_cp))
                    for item in planned:
                        dst_f = assert_within_fence(sc_root, sc_root / item["new_rel_path"], allow_missing_leaf=True)
                        dst_f.parent.mkdir(parents=True, exist_ok=True)
                        atomic_write_text(dst_f, item["rendered"])
                        if item["new_rel_path"] != item["old_rel_path"]:
                            old_f = assert_within_fence(sc_root, sc_root / item["old_rel_path"], allow_missing_leaf=False)
                            old_f.unlink(missing_ok=True)
                            old_pkg = ro_store._pkg_card_dir(ro_store.objects[item["object_type"]], item["id"], item["old_rel_path"])
                            if old_pkg is not None and old_pkg.is_dir() and not any(old_pkg.iterdir()):
                                old_pkg.rmdir()
                    chk_store = IDStore(cfg, sc_root, sc_id, mount_mode="ro")
                    scanned = chk_store.scan_cards()
                    verify_errs: List[str] = []
                    for cid_s, c_obj in sorted(scanned.items()):
                        verify_errs.extend(_validate_card_meta_against_spec(cfg, chk_store.objects, cid_s, c_obj.object_type, c_obj.meta))
                    if verify_errs:
                        raise RuntimeError("；".join(verify_errs[:5]))
                    if orig_stems_bytes is not None:
                        try:
                            prev_stems = json.loads(orig_stems_bytes.decode("utf-8-sig"))
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            prev_stems = {}
                        if isinstance(prev_stems, dict):
                            uses_rel_paths = any(isinstance(v, str) and "/" in v for v in prev_stems.values())
                            new_stems = {
                                str(c_obj.meta.get("uid") or cid_s): (
                                    c_obj.rel_path if uses_rel_paths else PurePosixPath(c_obj.rel_path).stem
                                )
                                for cid_s, c_obj in sorted(scanned.items())
                            }
                            atomic_write_text(stems_p, json.dumps(new_stems, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
                except BaseException as exc:
                    for crel in created_rels:
                        try:
                            (sc_root / crel).unlink(missing_ok=True)
                        except OSError:
                            pass
                    for _, src_cp, dst_cp in reversed(applied_companions):
                        try:
                            if dst_cp.exists():
                                src_cp.parent.mkdir(parents=True, exist_ok=True)
                                shutil.move(str(dst_cp), str(src_cp))
                        except OSError:
                            pass
                    for orel, obytes in originals.items():
                        ofp = sc_root / orel
                        ofp.parent.mkdir(parents=True, exist_ok=True)
                        atomic_write_bytes(ofp, obytes)
                    if orig_stems_bytes is not None:
                        try:
                            atomic_write_bytes(stems_p, orig_stems_bytes)
                        except OSError:
                            pass
                    raise KernelError(
                        "E_MIGRATE_POSTCHECK_ROLLED_BACK",
                        f"迁移后全卷核验未通过并已 100% 自动回滚：{exc}",
                        halt=True,
                        extra={"rolled_back": True, "backup": backup_rel},
                    ) from exc

                relocated_ids = [it["id"] for it in planned if it["new_rel_path"] != it["old_rel_path"]]
                append_devlog_record(
                    sc_root,
                    sys_dir,
                    {
                        "ts": _utc_now(),
                        "actor": actor,
                        "action": "migrate",
                        "targets": [it["id"] for it in planned],
                        "relocated_ids": relocated_ids,
                        "summary": f"migrated {len(planned)} card(s) ({len(relocated_ids)} relocated) in {did}/{sc_id}",
                    },
                )

        total_migrated += len(planned)
        scope_reports.append({
            "scope": sc_id,
            "scanned_cards": len(card_files),
            "migrated_cards": len(planned),
            "cards": [
                {
                    "id": it["id"],
                    "object_type": it["object_type"],
                    "old_rel_path": it["old_rel_path"],
                    "new_rel_path": it["new_rel_path"],
                    "changes": it["changes"],
                    "rendered_sha16": sha256_16(it["rendered"].encode("utf-8")),
                }
                for it in planned
            ],
            "remaining_schema_issues": post_issues,
            **({"backup": backup_rel} if backup_rel else {}),
        })

    mode_lbl = "dry_run" if dry_run else "apply"
    gtag = "READ_ONLY" if dry_run else "DELIVERY_GATE"
    return {
        "ok": True,
        "guard": gtag,
        "domain": "GewuForge",
        "action": "migrate",
        "data": {
            "schema": "gewu.domain-migrate/v1",
            "mode": mode_lbl,
            "target_domain": did,
            "cli_alias": alias,
            "rules_applied": len(rules),
            "scanned_cards": total_scanned,
            "migrated_cards": total_migrated,
            "schema_clean_after": len(all_remaining_issues) == 0,
            "remaining_schema_issues": all_remaining_issues,
            "scopes": scope_reports,
        },
        "capsule": {
            "tag": f"[{gtag}]",
            "summary": (
                f"[干跑预演] {did} 扫描 {total_scanned} 张卡片，预计迁移 {total_migrated} 张（迁移后契约冲突={len(all_remaining_issues)}）"
                if dry_run
                else f"已原子迁移 {did} 共 {total_migrated}/{total_scanned} 张卡片并通过契约回读核验"
            ),
            "orbit_next": [f"./gewu.command {alias} status"],
        },
    }


def _parse_argv(argv: Sequence[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "help": False, "target": "", "scope": "", "types": [], "renames": {},
        "defaults": {}, "status_map": {}, "drop_unknown": False, "migration_id": "",
        "dry_run": False, "actor": "User", "compact": False,
    }
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        eq = "=" in tok and tok.startswith("--")
        k, v = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, (str(argv[i + 1]) if i + 1 < len(argv) else ""))
        if k in ("-h", "--help"):
            out["help"] = True
            i += 1
            continue
        if k == "--compact":
            out["compact"] = True
            i += 1
            continue
        if k in ("--dry-run", "--check"):
            out["dry_run"] = (v.lower() not in ("0", "false", "no", "off")) if eq else True
            i += 1
            continue
        if k == "--drop-unknown":
            out["drop_unknown"] = (v.lower() not in ("0", "false", "no", "off")) if eq else True
            i += 1
            continue
        if k in ("--target", "--scope", "--type", "--rename", "--set-default", "--map-status", "--migration-id", "--actor", "--trace", "--mount-mode"):
            if not eq and i + 1 >= len(argv):
                raise KernelError("E_MISSING_VALUE", f"参数 '{k}' 缺少取值")
            if k == "--target":
                out["target"] = v.strip()
            elif k == "--scope":
                out["scope"] = v.strip()
            elif k == "--type":
                out["types"].extend([x.strip() for x in v.split(",") if x.strip()])
            elif k == "--rename":
                if ":" not in v:
                    raise KernelError("E_INVALID_RENAME", f"--rename 格式须为 <old_field>:<new_field>（收到 {v!r}）")
                ok_f, nk_f = v.split(":", 1)
                out["renames"][ok_f.strip()] = nk_f.strip()
            elif k == "--set-default":
                if "=" not in v:
                    raise KernelError("E_INVALID_DEFAULT", f"--set-default 格式须为 <field>=<value>（收到 {v!r}）")
                dk, dv = v.split("=", 1)
                out["defaults"][dk.strip()] = _parse_default_value(dv)
            elif k == "--map-status":
                if ":" not in v:
                    raise KernelError("E_INVALID_STATUS_MAP", f"--map-status 格式须为 <old_status>:<new_status>（收到 {v!r}）")
                os_s, ns_s = v.split(":", 1)
                out["status_map"][os_s.strip()] = ns_s.strip()
            elif k == "--migration-id":
                out["migration_id"] = v.strip()
            elif k == "--actor":
                out["actor"] = v.strip() or "User"
            i += 1 if eq else 2
            continue
        raise KernelError("E_UNKNOWN_FLAG", f"forge migrate 不支持参数 '{tok}'", recovery=["forge", "migrate", "--help"])
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_argv = list(argv if argv is not None else _sys.argv[1:])
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or _FG_ROOT.parent).resolve()
    try:
        opts = _parse_argv(raw_argv)
        if opts["help"]:
            pl = {
                "ok": True,
                "guard": "READ_ONLY",
                "domain": "GewuForge",
                "action": "migrate",
                "usage": "./gewu.command forge migrate --target <Domain> [--scope <ScopeID>] [--type <obj>] [--rename old:new] [--set-default k=v] [--map-status old:new] [--drop-unknown] [--migration-id <id>] [--dry-run]",
            }
            _sys.stdout.write(json.dumps(pl, ensure_ascii=False, indent=None if opts["compact"] else 2) + "\n")
            return 0
        if not opts["dry_run"] and (
            str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() == "ro"
            or str(os.environ.get("GEWU_AUDIT_READONLY") or "").strip() == "1"
        ):
            raise KernelError("E_READONLY_MOUNT", "当前为只读（ro）挂载或审计只读态，拒绝执行数据卷迁移写入；请添加 --dry-run 执行只读预演", halt=True)
        if not opts["dry_run"]:
            verify_kernel_admin_if_initialized(ws_root, domain_root=_FG_ROOT)
        res = run_domain_migration(
            ws_root,
            target_domain=opts["target"],
            scope=opts["scope"],
            types=opts["types"],
            renames=opts["renames"],
            defaults=opts["defaults"],
            status_map=opts["status_map"],
            drop_unknown=opts["drop_unknown"],
            migration_id=opts["migration_id"],
            dry_run=opts["dry_run"],
            actor=opts["actor"],
        )
        _sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=None if opts["compact"] else 2) + "\n")
        return 0
    except KernelError as exc:
        err = {
            "ok": False,
            "guard": "GUARD: HALTED" if exc.halt else "GUARD: PARAM_FIX",
            "status": "GUARD: HALTED" if exc.halt else "GUARD: PARAM_FIX",
            "domain": "GewuForge",
            "action": "migrate",
            "error_code": exc.code,
            "message": exc.message,
            **exc.extra,
            **({"recovery_argv": exc.recovery} if exc.recovery else {}),
        }
        _sys.stdout.write(json.dumps(err, ensure_ascii=False, indent=2) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
