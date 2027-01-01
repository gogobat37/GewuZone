#!/usr/bin/env python3
# gewu-budget: heavy
"""Export-only pack: self-contained R&D handoff bundle/archive (filtering hidden_from_export), 3-view spec docs, A4 report, offline tour & backup into 60-exports/."""
from __future__ import annotations
import argparse, datetime, hashlib, json, re, sys, zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path: sys.path.insert(0, str(_HERE))
for _d in (_HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import emit_exporter, handoff_archive, handoff_contracts, tool_sdk, tour_player

COLD_STS = frozenset({"offline", "retired", "superseded", "declined"})
SKIP_SEG = {"release", "reviews", "_inactive", "G01-dropzone", "G03-slices", "G04-figures", "M01-decision", "M02-workbench", "50-workbench", "60-workbench", "K02-workbench", "S10-system", "K01-decision", "G01a-dropzone", "10-origin", "20-assets", "slices", "30-slices", "35-slice-tags", "40-figures", "45-figure-tags", "21-slices", "97-attic", "evidence"}
VIEW_LABELS = {"scenario": "场景主线（SPEC/THM/CMP → SCN → REQ → PG/DAT）", "requirement": "需求主线（SPEC/THM/CMP → REQ → PG/DAT → SCN）", "page": "页面主线（SPEC/THM/CMP → GRP/PG → DAT → REQ → SCN 全景）"}
WIKILINK_ID_RE, _LABEL_RE = re.compile(r"\[\[([A-Z]{2,6}-(?:[0-9]{4,}|[0-9a-f]{6,12}))[^\]]*\]\]"), re.compile(r"^[A-Za-z0-9\u4e00-\u9fff._-]{1,40}$")
_sha16, _now_ts, _md_to_html = (lambda b: hashlib.sha256(b).hexdigest()[:16]), (lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")), handoff_archive.md_to_html


def _clean_label(raw: str) -> str:
    s = str(raw or "").strip()
    if s and (".." in s or "/" in s or "\\" in s or not _LABEL_RE.fullmatch(s)):
        raise ValueError(f"E_BOUNDARY_ESCAPE: 非法导出标签 {raw!r}")
    return s


def _scan_cards(sroot: Path, sdir: str, edir: str) -> Dict[str, Dict[str, Any]]:
    skip_top = {sdir.split("/")[0], edir.split("/")[0], "00-index", "G01-dropzone", "G03-slices", "G04-figures", "M01-decision", "M02-workbench", "00-dropzone", "05-dropzone", "10-journal", "50-workbench", "60-workbench", "K02-workbench", "_shadows", "_rehearsals"}
    cards: Dict[str, Dict[str, Any]] = {}
    for p in (sorted(sroot.rglob("*.md")) if sroot.is_dir() else ()):
        if not p.is_file() or p.is_symlink(): continue
        pts = p.relative_to(sroot).parts
        if not pts or pts[0] in skip_top or any(x.startswith(".") or x in SKIP_SEG for x in pts): continue
        meta, body, _ = tool_sdk.parse_card_frontmatter(p.read_text("utf-8-sig", errors="replace"))
        if cid := str(meta.get("id") or "").strip():
            cards[cid] = {"id": cid, "type": str(meta.get("object_type") or ""), "status": str(meta.get("status") or "active"), "title": str(meta.get("title") or cid), "meta": meta, "body": body, "rel": p.relative_to(sroot).as_posix()}
    return cards


def _find_release_manifest(sroot: Path, pkg_card: Dict[str, Any], sdir: str) -> Optional[Path]:
    pkg_id, pdir = pkg_card["id"], Path(pkg_card["rel"]).parent
    cands, gp, rdig = [sroot / pdir.parts[0] / pkg_id / "release", sroot / pdir / pkg_id / "release"], sroot / sdir / "state/gates.json", ""
    if gp.is_file() and not gp.is_symlink():
        for rk, rec in ((json.loads(gp.read_text("utf-8")).get("records") or {}).items()):
            if rk.endswith(f"::{pkg_id}") and isinstance(rec, dict) and rec.get("signoff_pack_digest"): rdig = str(rec["signoff_pack_digest"])
    for rdir in cands:
        if not rdir.is_dir() or rdir.is_symlink(): continue
        if rdig and (rdir / rdig / "manifest.json").is_file(): return rdir / rdig / "manifest.json"
        if mfs := sorted(rdir.glob("*/manifest.json")): return mfs[-1]
    return None


def _render_member_summary(pkg: Dict[str, Any], cards: Dict[str, Dict[str, Any]]) -> List[str]:
    mids = list(dict.fromkeys(str(x).split("#", 1)[0].strip() for x in (pkg["meta"].get("member_ids") or []) if str(x).strip()))
    rids = list(dict.fromkeys(str(x).split("#", 1)[0].strip() for x in (pkg["meta"].get("requirement_ids") or []) if str(x).strip()))
    if not mids and not rids: return []
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for cid in mids:
        if cid in cards: buckets.setdefault(cards[cid]["type"] or "member", []).append(cards[cid])
    req_cards = [cards[r] for r in rids if r in cards]
    _fmt_st = lambda grp: "、".join(f"`{k}`×{sum(1 for c in grp if c['status'] == k)}" for k in sorted({c["status"] for c in grp}))
    lns = ["## 权威成员构成（自动由 frontmatter 生成）", "", "| 类别 | 数量 | 状态分布 | 编号清单 |", "| :--- | :---: | :--- | :--- |"]
    for t_name in ("theme", "component", "group", "page", "data_rule", "prototype", *[k for k in sorted(buckets) if k not in ("theme", "component", "group", "page", "data_rule", "prototype")]):
        if not (grp := buckets.get(t_name)): continue
        id_s = "、".join(f"`{c['id']}`" for c in grp[:12]) + (f" 等 {len(grp)} 张" if len(grp) > 12 else "")
        lns.append(f"| `{t_name}` | {len(grp)} | {_fmt_st(grp)} | {id_s} |")
    if req_cards: lns.append(f"| `requirement` | {len(req_cards)} | {_fmt_st(req_cards)} | 共 {len(req_cards)} 条关联需求 |")
    return [*lns, ""]


def cmd_bundle(sroot: Path, sdir: str, edir: str, pkg_id: str, *, require_frozen: bool = False, build_archive: bool = True) -> Dict[str, Any]:
    tool_sdk.assert_writable()
    cards = _scan_cards(sroot, sdir, edir)
    if pkg_id not in cards: raise ValueError(f"未找到交付包卡片：{pkg_id}")
    pkg = cards[pkg_id]
    ext_ids = [c["id"] for c in cards.values() if c["id"] != pkg_id and c["status"] not in COLD_STS and any(str(u).split("#", 1)[0] == pkg_id for u in (c["meta"].get("upstream_ids") or []))]
    q, picked = [pkg_id, *(str(x).split("#", 1)[0] for x in (pkg["meta"].get("member_ids") or [])), *(str(x).split("#", 1)[0] for x in (pkg["meta"].get("requirement_ids") or [])), *ext_ids], {}
    while q:
        cid = q.pop(0)
        if cid in picked or cid not in cards: continue
        picked[cid] = cards[cid]
        for fk in ("upstream_ids", "constraint_ids", "source_citations"):
            for u in (cards[cid]["meta"].get(fk) or []):
                if (uid := str(u).split("#", 1)[0].strip()) in cards and uid not in picked: q.append(uid)
    mfp, rel_dig, exported_sidecars, dev_fixtures = _find_release_manifest(sroot, pkg, sdir), "", [], {}
    frozen_ok = bool(mfp is not None and pkg["status"] in ("frozen", "handed_off"))
    if require_frozen and not frozen_ok:
        raise ValueError(f"E_PACKAGE_NOT_FROZEN: 交付包 {pkg_id} 尚未通过 G13 签批冻结（当前状态：{pkg['status']}），禁止导出正式冻结交接包")
    if mfp is not None:
        mf = json.loads(mfp.read_text("utf-8"))
        rel_dig = str(mf.get("pack_digest") or mfp.parent.name)
        for art in mf.get("artifacts") or []:
            if not isinstance(art, dict) or not art.get("path"): continue
            arel, esha = str(art["path"]), str(art["sha256"])
            ap = tool_sdk.within_fence(sroot, sroot / arel)
            if not ap.is_file() or _sha16(ap.read_bytes()) != esha:
                raise ValueError(f"E_FROZEN_ARTIFACT_DRIFT: 冻结基线伴生制品 '{arel}' 缺失或哈希被篡改")
            if art.get("hidden_from_export") or arel.endswith("acceptance.json"): continue
            exported_sidecars.append({"path": arel, "sha256": esha, "source_card": art.get("source_card", ""), "slot": art.get("slot", "")})
            if arel.endswith("development.json") or art.get("slot") == "dev_fixture":
                dev_fixtures[str(art.get("source_card") or Path(arel).parent.name)] = {"sha256": esha, "development": json.loads(ap.read_text("utf-8"))}
    for cid, c in sorted(picked.items()):
        if cid not in dev_fixtures and c["type"] == "data_rule":
            cand_fx = sroot / sdir / f"fixtures/{cid}/development.json"
            if cand_fx.is_file() and not cand_fx.is_symlink():
                dev_fixtures[cid] = {"sha256": _sha16(cand_fx.read_bytes()), "development": json.loads(cand_fx.read_text("utf-8"))}
    matrix = handoff_archive.build_route_role_matrix(pkg_id, picked)
    tmap = {cid: handoff_contracts.derive_theme_tokens(sroot, c) for cid, c in sorted(picked.items()) if c["type"] == "theme"}
    smap, err_obj = handoff_contracts.collect_dat_contracts(sroot, sdir, picked, dev_fixtures)
    diff_obj = handoff_contracts.build_baseline_diff(sroot, pkg, rel_dig, picked, smap, dev_fixtures, sdir=sdir)
    bundle: Dict[str, Any] = {"schema": "gewu.dev-handoff-bundle/v2", "scope": sroot.name, "package_id": pkg_id, "spec_id": pkg_id, "package_status": pkg["status"], "frozen_verified": frozen_ok, "draft_preview": not frozen_ok, "release_pack_digest": rel_dig, "acceptance_answers_excluded": True, "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "route_role_anchor_matrix": matrix, "contract_schemas": smap, "error_codes": err_obj, "design_tokens": {k: {fk: fv for fk, fv in v.items() if fk != "tokens_css"} for k, v in tmap.items()}, **({"baseline_diff": {k: v for k, v in diff_obj.items() if k != "changelog_md"}} if diff_obj else {}), "cards": {k: {"type": v["type"], "status": v["status"], "title": v["title"], "rel": v["rel"], "meta": v["meta"], "body": v["body"]} for k, v in sorted(picked.items())}, "exported_sidecars": exported_sidecars, "development_fixtures": dev_fixtures}
    b_sha = _sha16(json.dumps(bundle, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    bundle["bundle_sha16"] = b_sha
    exp_dir = tool_sdk.resolve_exports_dir(sroot, "", edir)
    out_j = tool_sdk.atomic_write_sandbox(sroot, exp_dir / f"{pkg_id}-handoff-bundle.json", json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    mode_lbl = "已冻结正式交接基线" if frozen_ok else "草稿预览（未冻结）"
    md_lns = [f"# {pkg_id} · 研发自包含交接包（指纹 `{b_sha}`）", "", f"- 作用域：`{sroot.name}`", f"- 状态：`{pkg['status']}`（{mode_lbl}）", *([f"- 冻结基线摘要：`{rel_dig}`"] if rel_dig else []), "- 隐藏验收集隔离：已自动过滤全部 `hidden_from_export: true` 答案槽位，仅导出脱敏输入骨架", "", *([diff_obj["changelog_md"].strip(), ""] if diff_obj else []), *_render_member_summary(pkg, cards), "## 纳入对象清单", "", "| 编号 | 类型 | 状态 | 标题 |", "| :--- | :--- | :--- | :--- |", *(f"| `{cid}` | `{c['type']}` | `{c['status']}` | {c['title']} |" for cid, c in sorted(picked.items()))]
    md_txt = "\n".join(md_lns) + "\n"
    out_m = tool_sdk.atomic_write_sandbox(sroot, exp_dir / f"{pkg_id}-handoff-bundle.md", md_txt, system_dir=sdir, exports_dir=edir)
    arch_info = handoff_archive.build_self_contained_archive(sroot, sdir, edir, pkg_id, bundle, picked, cards, md_txt, tokens_map=tmap, schemas=smap, error_codes=err_obj, diff_obj=diff_obj) if build_archive else {}
    return {"package_id": pkg_id, "spec_id": pkg_id, "frozen_verified": frozen_ok, "draft_preview": not frozen_ok, "release_pack_digest": rel_dig, "bundle_sha16": b_sha, "cards_count": len(picked), "exported_sidecars_count": len(exported_sidecars), "dev_fixtures_count": len(dev_fixtures), "contract_schemas_count": len(smap), "design_tokens_count": len(tmap), "has_baseline_changelog": bool(diff_obj), "json_file": out_j.relative_to(sroot).as_posix(), "md_file": out_m.relative_to(sroot).as_posix(), **arch_info}


def cmd_spec_doc(sroot: Path, sdir: str, edir: str, pkgs_raw: str, view: str, label: str) -> Dict[str, Any]:
    tool_sdk.assert_writable()
    clean_lbl, cards = _clean_label(label), _scan_cards(sroot, sdir, edir)
    spec_ids = [s.strip() for s in pkgs_raw.split(",") if s.strip()] or [c["id"] for c in cards.values() if c["type"] == "spec" and c["status"] in ("frozen", "handed_off")]
    if not spec_ids: raise ValueError("未指定或未找到已冻结 SPEC")
    picked: Set[str] = set()
    for sid in spec_ids:
        if sid not in cards: raise ValueError(f"未找到 SPEC：{sid}")
        sm = cards[sid]["meta"]
        q = [sid, *(str(x).split("#", 1)[0] for x in (sm.get("member_ids") or [])), *(str(x).split("#", 1)[0] for x in (sm.get("requirement_ids") or []))]
        while q:
            cur = q.pop(0)
            if cur in picked or cur not in cards: continue
            picked.add(cur)
            for u in (cards[cur]["meta"].get("upstream_ids") or []):
                if (ui := str(u).split("#", 1)[0]) in cards and cards[ui]["type"] in ("requirement", "scenario", "data_rule", "component", "theme", "group", "page"): q.append(ui)
    by_t = lambda tp: [cards[i] for i in sorted(picked) if cards[i]["type"] == tp]
    thms, cmps, grps, pgs, dats, reqs, scns = (by_t(t) for t in ("theme", "component", "group", "page", "data_rule", "requirement", "scenario"))
    secs, emitted = [f"# {sroot.name} · 研发交付规格书（{'+'.join(spec_ids)}）", "", f"- 叙事视角：{VIEW_LABELS[view]}", ""], set()
    def _emit(c: Dict[str, Any], lvl: str = "##") -> None:
        if c["id"] in emitted: return
        emitted.add(c["id"])
        secs.extend([f"{lvl} {c['id']} · {c['title']}", "", re.sub(r"^#\s+[^\n]+\n*", "", c["body"]).strip(), ""])
    for sid in spec_ids:
        _emit(cards[sid])
        secs.extend(_render_member_summary(cards[sid], cards))
    for c in [*thms, *cmps]: _emit(c)
    ups_of = lambda c: {str(u).split("#", 1)[0].strip() for u in (c["meta"].get("upstream_ids") or [])}
    if view == "scenario":
        for sc_c in scns:
            _emit(sc_c)
            for rq in [r for r in reqs if sc_c["id"] in ups_of(r)]:
                _emit(rq, "###")
                for sub_c in [x for x in [*pgs, *dats] if rq["id"] in ups_of(x)]: _emit(sub_c, "###")
    elif view == "requirement":
        for rq in reqs:
            _emit(rq)
            for sub_c in [x for x in [*pgs, *dats] if rq["id"] in ups_of(x)]: _emit(sub_c, "###")
            for sc_c in [s for s in scns if s["id"] in ups_of(rq)]: _emit(sc_c, "###")
    for rem in [*grps, *pgs, *dats, *reqs, *scns]: _emit(rem)
    ts = _now_ts()
    folder, md_out = tool_sdk.resolve_exports_dir(sroot, f"{ts}-{'_'.join(spec_ids)}-{view}" + (f"-{clean_lbl}" if clean_lbl else ""), edir), "\n".join(secs).strip() + "\n"
    tool_sdk.atomic_write_sandbox(sroot, folder / "spec-export.md", md_out, system_dir=sdir, exports_dir=edir)
    tool_sdk.atomic_write_sandbox(sroot, folder / "spec-export.html", _md_to_html(md_out, f"{sroot.name} - {view}"), system_dir=sdir, exports_dir=edir)
    mf = {"specs": spec_ids, "view": view, "exported_at": ts, "md_sha16": _sha16(md_out.encode("utf-8")), "files": ["spec-export.md", "spec-export.html"]}
    tool_sdk.atomic_write_sandbox(sroot, folder / "export-manifest.json", json.dumps(mf, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    return {"export_dir": folder.relative_to(sroot).as_posix(), **mf}


def cmd_report(sroot: Path, sdir: str, edir: str, ids_raw: str, topic: str, include_app: bool, label: str) -> Dict[str, Any]:
    tool_sdk.assert_writable()
    clean_lbl, cards = _clean_label(label), _scan_cards(sroot, sdir, edir)
    art_ids = [s.strip() for s in ids_raw.split(",") if s.strip()] or [c["id"] for c in cards.values() if c["type"] in ("artifact", "deliverable") and c["status"] not in COLD_STS and (not topic or topic in (str(c["meta"].get("topic") or ""), str(c["meta"].get("project_id") or "")))]
    if not art_ids: raise ValueError("未指定或未找到可导出的交付报告卡片")
    picked, secs = set(), []
    def _meta_refs(c: Dict[str, Any], flds: tuple[str, ...]) -> List[str]:
        out: List[str] = []
        for fk in flds:
            vals = c["meta"].get(fk) or []
            for raw_v in (vals if isinstance(vals, list) else [vals]):
                tok = re.sub(r"-(?:S\d{4,}|TOC)$", "", str(raw_v).split("#", 1)[0].strip())
                if tok in cards: out.append(tok)
        return out
    for rid in art_ids:
        if rid not in cards: raise ValueError(f"未找到交付物：{rid}")
        rc = cards[rid]
        secs.extend([f"# {rc['id']} · {rc['title']}", "", re.sub(r"^#\s+[^\n]+\n*", "", rc["body"]).strip(), ""])
        q = [s for s in (_meta_refs(rc, ("member_ids", "upstream_ids", "source_citations")) + WIKILINK_ID_RE.findall(rc["body"])) if s in cards and s != rid]
        while q:
            if (cid := q.pop(0)) in picked: continue
            picked.add(cid)
            if cards[cid]["type"] in ("moc", "atomic"):
                nxt_all = _meta_refs(cards[cid], ("upstream_ids", "source_citations")) + WIKILINK_ID_RE.findall(cards[cid]["body"])
                q.extend(nxt for nxt in nxt_all if nxt in cards and nxt not in picked and cards[nxt]["type"] in ("atomic", "source"))
    if include_app and picked:
        for hdr, ot in (("# 附录 A · 主题概念地图（MOC）", "moc"), ("# 附录 B · 原子命题（ATM）", "atomic"), ("# 附录 C · 来源文献清单（SRC）", "source")):
            if grp := [cards[i] for i in sorted(picked) if cards[i]["type"] == ot]:
                secs.extend([hdr, ""])
                for c in grp: secs.append(f"- `{c['id']}` **{c['title']}**") if ot == "source" else secs.extend([f"## {c['id']} · {c['title']}", "", c["body"], ""])
                secs.append("")
    ts = _now_ts()
    folder, md_out = tool_sdk.resolve_exports_dir(sroot, f"{ts}-{'_'.join(art_ids)}" + (f"-{clean_lbl}" if clean_lbl else ""), edir), "\n".join(secs).strip() + "\n"
    tool_sdk.atomic_write_sandbox(sroot, folder / "artifact-export.md", md_out, system_dir=sdir, exports_dir=edir)
    tool_sdk.atomic_write_sandbox(sroot, folder / "artifact-export.html", _md_to_html(md_out, "+".join(art_ids)), system_dir=sdir, exports_dir=edir)
    mf = {"artifacts": art_ids, "exported_at": ts, "include_appendix": include_app, "md_sha16": _sha16(md_out.encode("utf-8")), "files": ["artifact-export.md", "artifact-export.html"]}
    tool_sdk.atomic_write_sandbox(sroot, folder / "export-manifest.json", json.dumps(mf, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    return {"export_dir": folder.relative_to(sroot).as_posix(), **mf}


def _hidden_export_res(dom_dir: Path) -> List[re.Pattern[str]]:
    mp = dom_dir / "schema/meta.yaml"
    mtxt = mp.read_text("utf-8", errors="ignore") if (mp.is_file() and not mp.is_symlink()) else ""
    return [re.compile(r"(?:^|/)acceptance\.json$", re.I), *(re.compile("^" + re.sub(r"\\\{[^}]+\\\}", r"[^/]+", re.escape(rp)) + "$") for m in re.finditer(r'path:\s*"([^"]+)"[^\n]*hidden_from_export:\s*true|hidden_from_export:\s*true[^\n]*path:\s*"([^"]+)"', mtxt) if (rp := (m.group(1) or m.group(2) or "").strip().lstrip("/")))]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Export-only bundle/emit/spec-doc/report/tour/backup generator into 60-exports/")
    sub = ap.add_subparsers(dest="cmd", required=True)
    specs = {
        "bundle": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--package", "--spec"), dict(dest="package", required=True)), (("--require-frozen",), dict(action="store_true")), (("--archive",), dict(action="store_true")), (("--no-archive",), dict(action="store_true"))],
        "emit": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--package", "--ids"), dict(dest="package", default="")), (("--no-provenance",), dict(action="store_true")), (("--label",), dict(default=""))],
        "spec-doc": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(required=True)), (("--packages", "--specs"), dict(dest="packages", default="")), (("--view",), dict(choices=["scenario", "requirement", "page"], default="requirement")), (("--label",), dict(default=""))],
        "report": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--ids", "--artifacts"), dict(dest="ids", default="")), (("--topic", "--project"), dict(dest="topic", default="")), (("--no-appendix",), dict(action="store_true")), (("--label",), dict(default=""))],
        "tour": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(required=True)), (("--package", "--spec"), dict(dest="package", default=""))],
        "list": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default"))],
        "backup": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--name",), dict(default=""))],
        "verify-backup": [(("--archive",), dict(required=True))],
    }
    for cn, fls in specs.items():
        sp = sub.add_parser(cn)
        for flags, kw in fls: sp.add_argument(*flags, **kw)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "verify-backup":
            arch, zb = Path(a.archive).resolve(), [0]
            with zipfile.ZipFile(arch, "r") as zf:
                mf = json.loads(tool_sdk.safe_zip_read(zf, "BACKUP-MANIFEST.json", max_file_bytes=16 * 1024 * 1024, max_total_bytes=256 * 1024 * 1024, budget=zb).decode("utf-8"))
                sc = str(mf["scope"])
                for rel, exp in sorted((mf.get("files") or {}).items()):
                    if _sha16(tool_sdk.safe_zip_read(zf, f"{sc}/{rel}", max_file_bytes=64 * 1024 * 1024, max_total_bytes=256 * 1024 * 1024, budget=zb)) != exp: raise ValueError(f"备份文件哈希不一致：{rel}")
            data: Any = {"scope": sc, "verified_files": len(mf.get("files") or {}), "archive_sha16": _sha16(arch.read_bytes())}
        else:
            sroot, sc, _, sdir, edir = tool_sdk.resolve_scope_root(Path(a.domain_dir).resolve(), a.scope)
            if a.cmd == "bundle": data = cmd_bundle(sroot, sdir, edir, a.package, require_frozen=bool(a.require_frozen), build_archive=not bool(a.no_archive))
            elif a.cmd == "emit": data = emit_exporter.build_emit(sroot, sdir, edir, a.package, _clean_label(a.label), not bool(a.no_provenance), _scan_cards(sroot, sdir, edir))
            elif a.cmd == "spec-doc": data = cmd_spec_doc(sroot, sdir, edir, a.packages, a.view, a.label)
            elif a.cmd == "report": data = cmd_report(sroot, sdir, edir, a.ids, a.topic, not bool(a.no_appendix), a.label)
            elif a.cmd == "tour": data = tour_player.build_tour(sroot, sdir, edir, a.package, _scan_cards(sroot, sdir, edir))
            elif a.cmd == "list":
                ed = sroot / edir
                items = [{**json.loads(p.read_text("utf-8")), "dir": p.parent.relative_to(sroot).as_posix()} for p in (sorted(ed.glob("*/export-manifest.json")) if ed.is_dir() else ())]
                data = {"count": len(items), "exports": items}
            else:
                tool_sdk.assert_writable()
                bdir = tool_sdk.resolve_exports_dir(sroot, "backups", edir)
                bdir.mkdir(parents=True, exist_ok=True)
                hid_res, hid_skip = _hidden_export_res(Path(a.domain_dir).resolve()), 0
                zp, files = tool_sdk.within_fence(bdir, bdir / ((_clean_label(a.name) if a.name else f"{sc}-{_now_ts()}") + ".zip")), {}
                with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for p in sorted(sroot.rglob("*")):
                        if not p.is_file() or p.is_symlink(): continue
                        rel = p.relative_to(sroot).as_posix()
                        if any(seg in (".git", ".DS_Store", "__pycache__") for seg in p.relative_to(sroot).parts) or rel.startswith((f"{sdir}/tmp/", f"{sdir}/logs/", f"{edir}/")): continue
                        if any(hr.search(rel) for hr in hid_res): hid_skip += 1; continue
                        files[rel] = _sha16(p.read_bytes())
                        zf.write(p, f"{sc}/{rel}")
                    zf.writestr("BACKUP-MANIFEST.json", json.dumps({"schema": "gewu.scope-backup/v2", "scope": sc, "created_at": _now_ts(), "hidden_excluded_count": hid_skip, "files": files}, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
                data = {"scope": sc, "files_count": len(files), "hidden_excluded_count": hid_skip, "backup_file": zp.relative_to(sroot).as_posix(), "zip_sha16": _sha16(zp.read_bytes())}
        sys.stdout.write(json.dumps({"ok": True, "pack": "bundle-export", "action": a.cmd, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "pack": "bundle-export", "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
