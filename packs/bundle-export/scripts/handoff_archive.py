#!/usr/bin/env python3
# gewu-budget: heavy
"""Self-contained R&D handoff archive builder, GFM table HTML renderer & route-role-anchor contract generator (export_only)."""
from __future__ import annotations
import argparse, hashlib, html, io, json, re, sys, zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path: sys.path.insert(0, str(_HERE))
for _d in (_HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import handoff_contracts, tool_sdk, tour_player

_SLICE_CITE_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]{0,11}-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?:#|-)(S\d{4,})\b")
_TBL_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_sha16 = lambda b: hashlib.sha256(b).hexdigest()[:16]


def _fmt_inline(text: str) -> str:
    esc = html.escape(text)
    esc = _INLINE_CODE_RE.sub(r"<code>\1</code>", esc)
    return _BOLD_RE.sub(r"<strong>\1</strong>", esc)


def _split_row(ln: str) -> List[str]:
    s = ln.strip()
    if s.startswith("|"): s = s[1:]
    if s.endswith("|"): s = s[:-1]
    return [c.strip() for c in s.split("|")]


def md_to_html(md_text: str, title: str) -> str:
    clean_md = re.sub(r"\[\[([^\]]+)\]\]", r"\1", re.sub(r"\[\[(?:[^\]|]+)\\?\|([^\]]+)\]\]", r"\1", md_text))
    lns = clean_md.splitlines(); out: List[str] = []; in_code = False; in_ul = False; i = 0
    while i < len(lns):
        ln = lns[i]
        if ln.strip().startswith("```"):
            if in_ul: out.append("</ul>"); in_ul = False
            out.append("</code></pre>" if in_code else "<pre><code>"); in_code = not in_code; i += 1; continue
        if in_code: out.append(html.escape(ln)); i += 1; continue
        if "|" in ln and i + 1 < len(lns) and _TBL_SEP_RE.match(lns[i + 1]):
            if in_ul: out.append("</ul>"); in_ul = False
            hdrs = _split_row(ln); i += 2; rows: List[List[str]] = []
            while i < len(lns) and "|" in lns[i] and lns[i].strip() and not lns[i].strip().startswith("#"):
                rows.append(_split_row(lns[i])); i += 1
            th_html = "".join(f"<th>{_fmt_inline(h)}</th>" for h in hdrs)
            tb_html = "".join("<tr>" + "".join(f"<td>{_fmt_inline(c)}</td>" for c in (r + [""] * max(0, len(hdrs) - len(r)))[: len(hdrs)]) + "</tr>" for r in rows)
            out.append(f"<table><thead><tr>{th_html}</tr></thead><tbody>{tb_html}</tbody></table>"); continue
        if ln.startswith(("- ", "* ")):
            if not in_ul: out.append("<ul>"); in_ul = True
            out.append(f"<li>{_fmt_inline(ln[2:])}</li>"); i += 1; continue
        if in_ul: out.append("</ul>"); in_ul = False
        if m := re.match(r"^(#{1,4})\s+(.+)$", ln): out.append(f"<h{len(m.group(1))}>{_fmt_inline(m.group(2))}</h{len(m.group(1))}>")
        elif ln.startswith(">"): out.append(f"<blockquote>{_fmt_inline(ln.lstrip('> ').strip())}</blockquote>")
        elif ln.strip(): out.append(f"<p>{_fmt_inline(ln)}</p>")
        i += 1
    if in_ul: out.append("</ul>")
    if in_code: out.append("</code></pre>")
    css = "@page{size:A4;margin:16mm}body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;max-width:960px;margin:24px auto;padding:0 16px;line-height:1.68;color:#0f172a}h1{border-bottom:2px solid #cbd5e1;padding-bottom:6px;margin-top:28px}h2{margin-top:22px;color:#1e293b}pre{background:#f8fafc;border:1px solid #e2e8f0;padding:12px;border-radius:6px;overflow-x:auto}code{background:#f1f5f9;padding:1px 5px;border-radius:4px;font-size:0.92em}pre code{background:transparent;padding:0}table{width:100%;border-collapse:collapse;margin:12px 0;font-size:13px}th,td{border:1px solid #cbd5e1;padding:7px 10px;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{background:#f8fafc;font-weight:600}blockquote{margin:10px 0;padding:6px 12px;border-left:4px solid #94a3b8;background:#f8fafc;color:#334155}"
    return f"<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>{html.escape(title)}</title><style>{css}</style></head><body>\n" + "\n".join(out) + "\n</body></html>\n"


def _as_list(val: Any) -> List[str]:
    if isinstance(val, list): return [str(x).strip() for x in val if str(x).strip()]
    return [x.strip() for x in str(val or "").split(",") if x.strip()]


def build_route_role_matrix(pkg_id: str, picked: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    pages = [c for _, c in sorted(picked.items()) if c["type"] == "page"]
    dats = [c for _, c in sorted(picked.items()) if c["type"] == "data_rule"]
    cmps = [c for _, c in sorted(picked.items()) if c["type"] == "component"]
    thms = [c for _, c in sorted(picked.items()) if c["type"] == "theme"]
    rows: List[Dict[str, Any]] = []
    for pg in pages:
        pm = pg["meta"]; ups = [u.split("#", 1)[0].strip() for u in _as_list(pm.get("upstream_ids"))]
        p_reqs = [u for u in ups if u.startswith("REQ-")]
        p_grps = [u for u in ups if u.startswith("GRP-")] or ([str(pm["group_id"])] if pm.get("group_id") else [])
        p_cmps = sorted({u for u in [*ups, *_as_list(pm.get("uses_components"))] if u.startswith("CMP-")} | {c["id"] for c in cmps if c["id"] in pg["body"]})
        p_dats = sorted({u for u in _as_list(pm.get("uses_data")) if u.startswith("DAT-")} | {d["id"] for d in dats if pg["id"] in [u.split("#", 1)[0].strip() for u in _as_list(d["meta"].get("upstream_ids"))] or (set(p_reqs) & {u.split("#", 1)[0].strip() for u in _as_list(d["meta"].get("upstream_ids"))})})
        ancs = [str(a).split("|", 1)[0].strip().lstrip("#") for a in _as_list(pm.get("anchors")) if str(a).strip()]
        rows.append({"page_id": pg["id"], "title": pg["title"], "surface_kind": str(pm.get("surface_kind") or "page"), "group_ids": p_grps, "route": str(pm.get("route_path") or pm.get("route") or pm.get("path") or f"#{pg['id']}"), "roles": _as_list(pm.get("roles") or pm.get("actors")), "anchors": ancs, "slots": _as_list(pm.get("slots")), "requirement_ids": p_reqs, "component_ids": p_cmps, "data_rule_ids": p_dats})
    return {"schema": "gewu.route-role-anchor-matrix/v1", "spec_id": pkg_id, "theme_ids": [t["id"] for t in thms], "shared_component_ids": [c["id"] for c in cmps], "data_rule_ids": [d["id"] for d in dats], "page_count": len(rows), "routes": rows}


def _load_masked_acc_inputs(sroot: Path, sdir: str, dat_id: str) -> Optional[Dict[str, Any]]:
    froot = sroot / sdir / "fixtures" / dat_id
    cand = froot / "acceptance.json"
    if not (cand.is_file() and not cand.is_symlink()) and (froot / "index.json").is_file():
        rev = str(json.loads((froot / "index.json").read_text("utf-8")).get("latest") or "")
        if rev: cand = froot / rev / "acceptance.json"
    if not (cand.is_file() and not cand.is_symlink()): return None
    acc = json.loads(tool_sdk.within_fence(sroot, cand).read_text("utf-8"))
    cases = [{"id": str(c.get("id") or ""), "kind": str(c.get("kind") or "case"), "input": c.get("input")} for c in (acc.get("cases") or [])]
    return {"schema": "gewu.acceptance-inputs/v1", "dat_id": dat_id, "masked": True, "expected_answers_excluded": True, "case_count": len(cases), "cases": cases}


def _collect_cited_slices(sroot: Path, picked: Dict[str, Dict[str, Any]]) -> Dict[str, bytes]:
    cited: Dict[str, Set[str]] = {}
    for c in picked.values():
        if c["type"] in ("prd", "ref"): continue
        for fk in ("upstream_ids", "constraint_ids", "source_citations"):
            for raw in _as_list(c["meta"].get(fk)):
                if "#" in raw:
                    b0, s0 = raw.split("#", 1); sc = s0.split(":", 1)[0].strip()
                    if sc.startswith("S"): cited.setdefault(b0.strip(), set()).add(sc)
        for m in _SLICE_CITE_RE.finditer(c["body"]): cited.setdefault(m.group(1), set()).add(m.group(2))
    if not cited: return {}
    out: Dict[str, bytes] = {}
    idx_paths: List[Path] = []
    if sroot.is_dir():
        seen_ip: Set[Path] = set()
        for pat in ("G03-slices/*/index.json", "S10-system/slices/*/index.json", "**/30-slices/index.json"):
            for ip in sorted(sroot.glob(pat)):
                if ip not in seen_ip:
                    seen_ip.add(ip)
                    idx_paths.append(ip)
    for ip in idx_paths:
        if not ip.is_file() or ip.is_symlink() or any(seg in ("tmp", "release", "reviews", "_inactive") for seg in ip.relative_to(sroot).parts): continue
        idx = json.loads(ip.read_text("utf-8")); sid = str(idx.get("source_id") or "").strip()
        if sid not in cited: continue
        want = cited[sid]
        for s in (idx.get("slices") or []):
            sl_id = str(s.get("id") or "").strip()
            if sl_id in want:
                ch_s = str(s.get("chapter") or "").replace('"', "'")
                md = f"---\nsource_id: \"{sid}\"\nslice_id: \"{sl_id}\"\nchapter: \"{ch_s}\"\nlines: \"L{s.get('first', 1)}-L{s.get('last', 1)}\"\nsha16: \"{s.get('sha16', '')}\"\n---\n{str(s.get('text') or '').rstrip()}\n"
                out[f"evidence/slices/{sid}-{sl_id}.md"] = md.encode("utf-8")
    return out


def build_self_contained_archive(sroot: Path, sdir: str, edir: str, pkg_id: str, bundle: Dict[str, Any], picked: Dict[str, Dict[str, Any]], all_cards: Dict[str, Dict[str, Any]], bundle_md: str, *, tokens_map: Optional[Dict[str, Any]] = None, schemas: Optional[Dict[str, Any]] = None, error_codes: Optional[Dict[str, Any]] = None, diff_obj: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    arc: Dict[str, bytes] = {"handoff-bundle.json": (json.dumps(bundle, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), "handoff-bundle.md": bundle_md.encode("utf-8")}
    matrix = build_route_role_matrix(pkg_id, picked)
    tmap = tokens_map if tokens_map is not None else {cid: handoff_contracts.derive_theme_tokens(sroot, c) for cid, c in sorted(picked.items()) if c["type"] == "theme"}
    smap, err_obj = (schemas, error_codes) if (schemas is not None and error_codes is not None) else handoff_contracts.collect_dat_contracts(sroot, sdir, picked, bundle.get("development_fixtures") or {})
    arc["contracts/route-role-anchor-matrix.json"] = (json.dumps(matrix, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    arc["contracts/error-codes.json"] = (json.dumps(err_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    arc["README-HANDOFF.md"] = handoff_contracts.render_readme_handoff(pkg_id, bundle, matrix, tmap, smap, diff_obj).encode("utf-8")
    if diff_obj and diff_obj.get("changelog_md"): arc["CHANGELOG.md"] = str(diff_obj["changelog_md"]).encode("utf-8")
    primary_thm = str((picked.get(pkg_id) or {}).get("meta", {}).get("theme_id") or "") or (sorted(tmap)[0] if tmap else "")
    for tid, tinfo in sorted(tmap.items()):
        arc[f"design/{tid}-tokens.css"] = str(tinfo["tokens_css"]).encode("utf-8")
        arc[f"design/{tid}-tokens.json"] = (json.dumps(tinfo["tokens_json"], ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if tid == primary_thm:
            arc["design/tokens.css"] = arc[f"design/{tid}-tokens.css"]; arc["design/tokens.json"] = arc[f"design/{tid}-tokens.json"]
    for did, sinfo in sorted(smap.items()):
        arc[f"contracts/schemas/{did}.schema.json"] = (json.dumps(sinfo["schema"], ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    chained_secs = [bundle_md.strip(), ""]
    for cid, c in sorted(picked.items()):
        fm_lines = ["---", f'id: "{cid}"', f'object_type: "{c["type"]}"', f'status: "{c["status"]}"', f'title: "{c["title"].replace(chr(34), chr(39))}"', "---", "", c["body"].strip(), ""]
        arc[f"cards/{cid}.md"] = "\n".join(fm_lines).encode("utf-8")
        if c["type"] not in ("prd", "ref"):
            chained_secs.extend([f"## {cid} · {c['title']}（`{c['type']}`）", "", c["body"].strip(), ""])
        if c["type"] == "theme":
            d_rel = str(c["meta"].get("design_md") or "").strip()
            dp = tool_sdk.within_fence(sroot, sroot / d_rel) if d_rel else (handoff_contracts.resolve_theme_dir(sroot, c) / "DESIGN.md")
            arc[f"design/{cid}-DESIGN.md"] = dp.read_bytes() if (dp and dp.is_file() and not dp.is_symlink()) else (c["body"].strip() + "\n").encode("utf-8")
        elif c["type"] == "prototype":
            _ep, hp = tour_player.resolve_proto_entry(sroot, c)
            if hp.is_file() and not hp.is_symlink():
                arc[f"prototypes/{cid}/prototype.html"] = hp.read_bytes()
                sp = tool_sdk.within_fence(sroot, hp.parent / "scenarios.json")
                if sp.is_file() and not sp.is_symlink(): arc[f"prototypes/{cid}/scenarios.json"] = sp.read_bytes()
        elif c["type"] == "data_rule":
            if cid in (bundle.get("development_fixtures") or {}):
                arc[f"fixtures/{cid}/development.json"] = (json.dumps(bundle["development_fixtures"][cid]["development"], ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            if masked := _load_masked_acc_inputs(sroot, sdir, cid):
                arc[f"fixtures/{cid}/acceptance-inputs.json"] = (json.dumps(masked, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    for sc_item in (bundle.get("exported_sidecars") or []):
        srel = str(sc_item.get("path") or "").strip()
        if not srel or srel.endswith("acceptance.json"): continue
        sp_f = tool_sdk.within_fence(sroot, sroot / srel)
        if sp_f.is_file() and not sp_f.is_symlink() and f"sidecars/{srel}" not in arc:
            arc[f"sidecars/{srel}"] = sp_f.read_bytes()
    arc.update(_collect_cited_slices(sroot, picked))
    full_md = "\n".join(chained_secs).strip() + "\n"
    arc["spec-full.md"] = full_md.encode("utf-8")
    arc["spec-full.html"] = md_to_html(full_md, f"{pkg_id} · 研发自包含交付规格书").encode("utf-8")
    if any(k.startswith("prototypes/") and k.endswith("/prototype.html") for k in arc):
        tr = tour_player.build_tour(sroot, sdir, edir, pkg_id, all_cards)
        tp = tool_sdk.within_fence(sroot, sroot / tr["tour_file"])
        if tp.is_file(): arc[f"tours/{pkg_id}-tour.html"] = tp.read_bytes()
    if any("acceptance.json" in k and not k.endswith("acceptance-inputs.json") for k in arc):
        raise ValueError("E_BLIND_FIXTURE_LEAK: 自包含归档检出隐藏验收集 acceptance.json，已熔断阻断导出")
    mf_obj = {"schema": "gewu.dev-handoff-archive/v1", "package_id": pkg_id, "package_status": bundle["package_status"], "frozen_verified": bundle.get("frozen_verified", False), "draft_preview": bundle.get("draft_preview", True), "release_pack_digest": bundle["release_pack_digest"], "bundle_sha16": bundle["bundle_sha16"], "acceptance_answers_excluded": True, "file_count": len(arc), "files": {k: _sha16(v) for k, v in sorted(arc.items())}}
    arc["manifest.json"] = (json.dumps(mf_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_k, raw_b in sorted(arc.items()): zf.writestr(f"{pkg_id}-handoff/{rel_k}", raw_b)
    zbytes = zbuf.getvalue()
    exp_root = tool_sdk.resolve_exports_dir(sroot, "", edir)
    zp = tool_sdk.atomic_write_sandbox(sroot, exp_root / f"{pkg_id}-handoff-archive.zip", zbytes, system_dir=sdir, exports_dir=edir)
    return {"archive_zip": zp.relative_to(sroot).as_posix(), "archive_root_prefix": f"{pkg_id}-handoff/", "archive_sha16": _sha16(zbytes), "archive_files_count": len(arc), "contract_schemas_count": len(smap), "design_tokens_count": len(tmap), "has_baseline_changelog": bool(diff_obj)}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Self-contained R&D handoff archive helper (invoked via bundle_export.py bundle)")
    ap.parse_args(argv)
    sys.stdout.write(json.dumps({"ok": True, "pack": "bundle-export", "helper": "handoff_archive"}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__": raise SystemExit(main())
