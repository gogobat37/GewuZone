#!/usr/bin/env python3
"""Stateless tour compiler helper: 4-track demo steps (REQ/SCN/PG/Script), offline card drawer & non-invasive spotlight player."""
from __future__ import annotations
import argparse, hashlib, html, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

for _d in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3] / "tool-catalog", Path(__file__).resolve().parents[3] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk

COLD_STS = frozenset({"offline", "retired", "superseded", "declined"})
_sha16 = lambda b: hashlib.sha256(b).hexdigest()[:16]


def fmt_step_summary(st: Dict[str, Any], idx: int) -> str:
    parts: List[str] = []
    if st.get("fill"): parts.append(f"输入 {st['fill']}={str(st.get('value', ''))[:20]}")
    if st.get("select"): parts.append(f"选择 {st['select']}={str(st.get('value', ''))[:20]}")
    if st.get("click"): parts.append(f"点击 {st['click']}")
    if st.get("press"): parts.append(f"按键 {st.get('key') or st['press']}")
    if st.get("expect"): parts.append(f"验证 {st['expect']} ({st.get('state', 'visible')})" + (f" 含 '{str(st['text'])[:16]}'" if st.get("text") is not None else ""))
    return f"#{idx} " + (" → ".join(parts) if parts else json.dumps(st, ensure_ascii=False)[:48])


def _safe_script_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _build_tracks(sroot: Path, cards: Dict[str, Dict[str, Any]], pkg_id: str, items: List[Dict[str, Any]]) -> Tuple[Dict[str, List[Dict[str, Any]]], str, Dict[str, Dict[str, Any]]]:
    sids: Optional[Set[str]] = None
    if pkg_id and pkg_id in cards:
        pm = cards[pkg_id]["meta"]
        sids = {pkg_id, *(str(x).split("#", 1)[0].strip() for x in (pm.get("member_ids") or [])), *(str(x).split("#", 1)[0].strip() for x in (pm.get("requirement_ids") or []))}
        for rid in list(sids):
            if rid in cards and cards[rid]["type"] == "requirement":
                sids.update(str(u).split("#", 1)[0].strip() for u in (cards[rid]["meta"].get("upstream_ids") or []) if str(u).startswith("SCN-"))
    in_s = lambda cid: sids is None or cid in sids
    def_doc = items[0]["id"] if items else "empty"
    pg_doc = {str(u).split("#", 1)[0].strip(): it["id"] for it in items for u in (cards[it["id"]]["meta"].get("upstream_ids") or []) if str(u).startswith("PG-")}
    pages = sorted((c for c in cards.values() if c["type"] == "page" and c["status"] not in COLD_STS and in_s(c["id"])), key=lambda x: x["id"])
    reqs = sorted((c for c in cards.values() if c["type"] == "requirement" and c["status"] not in COLD_STS and in_s(c["id"])), key=lambda x: x["id"])
    scns = sorted((c for c in cards.values() if c["type"] == "scenario" and c["status"] not in COLD_STS and in_s(c["id"])), key=lambda x: x["id"])
    pg_ancs = lambda pg: [str(a).split("|", 1)[0].strip().lstrip("#") for a in (pg["meta"].get("anchors") or ["main"]) if str(a).strip()] or ["main"]
    mk_st = lambda dk, anc, c, ttl, sm, rid="": {"page_key": dk, "doc": dk, "anchor": anc, "selector": f"#{anc}", "badge": c["id"], "card_id": c["id"], "title": ttl, "source": c["rel"], "card_href": "", "card_label": f"{c['id']} 卡片", "summary": sm, **({"req_id": rid} if rid else {})}
    feat_t, req_t, scn_t, scr_t, cov_rows, req_pgs = [], [], [], [], [], {}
    for pg in pages:
        dk, ancs = pg_doc.get(pg["id"], def_doc), pg_ancs(pg)
        feat_t.append({"id": pg["id"], "title": pg["title"], "page_key": dk, "card_href": "", "meta_label": f"{len(ancs)} 个锚点", "steps": [mk_st(dk, a, pg, f"{pg['title']} · #{a}", f"页面 {pg['id']} 锚点 #{a}（状态：{pg['status']}）") for a in ancs]})
    for r in reqs:
        rel_pgs = [p for p in pages if any(str(u).split("#", 1)[0].strip() == r["id"] for u in (p["meta"].get("upstream_ids") or []))] or pages[:1]
        req_pgs[r["id"]] = rel_pgs
        steps = [mk_st(pg_doc.get(p["id"], def_doc), a, r, f"{p['title']} · #{a}", f"{r['title']}（承接页面 {p['id']}）", r["id"]) for p in rel_pgs for a in pg_ancs(p)] or [mk_st(def_doc, "main", r, r["title"], r["title"], r["id"])]
        rel_scns = [str(u).split("#", 1)[0].strip() for u in (r["meta"].get("upstream_ids") or []) if str(u).startswith("SCN-")]
        req_t.append({"id": r["id"], "title": r["title"], "page_key": steps[0]["page_key"], "change_badge": str(r["meta"].get("change_kind") or ""), "card_href": "", "meta_label": f"{len(rel_pgs)} 页 · {len(steps)} 步", "steps": steps})
        cov_rows.append(f"<tr><td><code>{html.escape(r['id'])}</code></td><td>{html.escape(', '.join(rel_scns) or '-')}</td><td>{html.escape(', '.join(p['id'] for p in rel_pgs) or '-')}</td><td>{html.escape(r['title'])}</td><td>{html.escape(r['status'])}</td><td>{len(steps)}</td><td><code>{html.escape(r['rel'])}</code></td></tr>")
    for s in scns:
        s_reqs = [r["id"] for r in reqs if any(str(u).split("#", 1)[0].strip() == s["id"] for u in (r["meta"].get("upstream_ids") or []))]
        s_pgs = list({p["id"]: p for rid in s_reqs for p in (req_pgs.get(rid) or [])}.values()) or pages[:1]
        steps = [mk_st(pg_doc.get(p["id"], def_doc), pg_ancs(p)[0], s, f"{s['title']} → {p['title']}", f"场景 {s['id']} 经过页面 {p['id']}（#{pg_ancs(p)[0]}）") for p in s_pgs] or [mk_st(def_doc, "main", s, s["title"], s["title"])]
        scn_t.append({"id": s["id"], "title": s["title"], "page_key": steps[0]["page_key"], "card_href": "", "meta_label": f"{len(s_reqs)} 条需求 · {len(steps)} 步", "steps": steps})
    for it in items:
        if not it.get("raw_steps"): continue
        s_steps = []
        for idx, st in enumerate(it["raw_steps"], 1):
            exp_s, act_s = str(st.get("expect") or "").strip(), str(st.get("click") or st.get("fill") or st.get("select") or "").strip()
            sel = exp_s or act_s or "#main"; anc = sel[1:] if sel.startswith("#") else ""
            s_steps.append({"page_key": it["id"], "doc": it["id"], "anchor": anc, "selector": sel, "fallback_selector": act_s, "expect_state": str(st.get("state") or ""), "action": st, "badge": it["id"], "card_id": it["id"], "title": fmt_step_summary(st, idx), "source": it["entry_rel"], "card_href": "", "card_label": f"{it['id']} 卡片", "summary": f"自动执行交互并聚光灯定位目标（{sel}）"})
        scr_t.append({"id": it["id"], "title": f"{it['title']}（交互剧本）", "page_key": it["id"], "card_href": "", "meta_label": f"HTML {it['prototype_sha16']} · 剧本 {it['scenarios_sha16'] or '-'}", "steps": s_steps})
    cmap = {c["id"]: {"id": c["id"], "type": c["type"], "status": c["status"], "title": c["title"], "rel": c["rel"], "upstream_ids": [str(u) for u in (c["meta"].get("upstream_ids") or [])], "body": c["body"]} for c in sorted(cards.values(), key=lambda x: x["id"]) if c["status"] not in COLD_STS and (in_s(c["id"]) or c["id"] in {it["id"] for it in items})}
    return {"req": req_t, "scn": scn_t, "feature": feat_t, "script": scr_t}, "".join(cov_rows), cmap


def resolve_proto_entry(sroot: Path, pt: Dict[str, Any]) -> Tuple[str, Path]:
    pid = str(pt["id"]).strip()
    explicit = str((pt.get("meta") or {}).get("entry_html") or "").strip()
    if explicit:
        return explicit, tool_sdk.within_fence(sroot, sroot / explicit)
    cands: List[str] = []
    rel_s = str(pt.get("rel") or "").strip()
    if rel_s:
        parent_s = Path(rel_s).parent.as_posix()
        if parent_s and parent_s != ".":
            cands.append(f"{parent_s}/{pid}/prototype.html")
    for c in (f"G12-prototype/{pid}/prototype.html", f"40-prototypes/{pid}/prototype.html"):
        if c not in cands:
            cands.append(c)
    for ep in cands:
        hp = tool_sdk.within_fence(sroot, sroot / ep)
        if hp.is_file() and not hp.is_symlink():
            return ep, hp
    default_ep = cands[0]
    return default_ep, tool_sdk.within_fence(sroot, sroot / default_ep)


def build_tour(sroot: Path, sdir: str, edir: str, pkg_id: str, cards: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    tool_sdk.assert_writable()
    pkg_mems = {str(x).split("#", 1)[0].strip() for x in ((cards.get(pkg_id) or {}).get("meta") or {}).get("member_ids") or []} if pkg_id else set()
    pts = [c for c in sorted(cards.values(), key=lambda x: x["id"]) if c["type"] == "prototype" and c["status"] not in COLD_STS and (not pkg_id or c["id"] in pkg_mems or pkg_id in [str(u).split("#", 1)[0] for u in (c["meta"].get("upstream_ids") or [])])]
    tdir = tool_sdk.resolve_exports_dir(sroot, "tours", edir); items: List[Dict[str, Any]] = []
    for pt in pts:
        ep, hp = resolve_proto_entry(sroot, pt)
        if not hp.is_file(): raise ValueError(f"E_TOUR_PROTOTYPE_MISSING: 原型卡 {pt['id']} 缺少入口文件 '{ep}'")
        hbytes = hp.read_bytes(); htxt = hbytes.decode("utf-8", errors="replace"); psha = _sha16(hbytes); sp_cand = tool_sdk.within_fence(sroot, hp.parent / "scenarios.json"); ssha, vps, raw_steps = "", [], []
        if sp_cand.is_file() and not sp_cand.is_symlink():
            sbytes = sp_cand.read_bytes(); ssha = _sha16(sbytes)
            try:
                sobj = json.loads(sbytes.decode("utf-8-sig"))
                vps = [f"{v.get('width')}x{v.get('height')}" for v in (sobj.get("viewports") or []) if isinstance(v, dict)]
                raw_steps = [st for st in (sobj.get("steps") or []) if isinstance(st, dict)]
            except (UnicodeDecodeError, json.JSONDecodeError): raw_steps = []
        items.append({"id": pt["id"], "title": pt["title"], "entry_rel": ep, "prototype_sha16": psha, "scenarios_sha16": ssha, "viewports": vps, "raw_steps": raw_steps, "step_count": len(raw_steps), "html_bytes": len(hbytes), "html": htxt})
    if pts and not items: raise ValueError("E_TOUR_EMPTY_STUB: 未加载到任何可内嵌交互原型，拒绝产出空壳导览")
    docs = {it["id"]: it["html"] for it in items} or {"empty": "<!doctype html><html lang='zh-CN'><body style='font-family:sans-serif;padding:24px;color:#475569'><main id='main'>暂无可展示交互原型</main></body></html>"}
    tracks, cov_rows, cmap = _build_tracks(sroot, cards, pkg_id, items)
    def_tab = next((k for k in ("req", "feature", "scn", "script") if tracks[k]), "req")
    proto_rows = "".join(f"<tr><td><code>{html.escape(it['id'])}</code></td><td>{html.escape(it['title'])}</td><td><code>{it['prototype_sha16']}</code></td><td><code>{it['scenarios_sha16'] or '-'}</code></td><td>{it['step_count']}</td><td>{html.escape(', '.join(it['viewports']) or '1440x900, 1280x600')}</td><td><code>{html.escape(it['entry_rel'])}</code></td></tr>" for it in items) or "<tr><td colspan='7'>暂无内嵌原型</td></tr>"
    tpl = (Path(__file__).resolve().parents[1] / "templates/tour-player.html").read_text("utf-8")
    pkg_lbl = pkg_id or "all"; fp_hint = f"HTML {items[0]['prototype_sha16']}" + (f" · 剧本 {items[0]['scenarios_sha16']} ({items[0]['step_count']}步)" if items[0].get("scenarios_sha16") else "") if items else ""
    rep = {"__TOUR_TITLE__": html.escape(f"{sroot.name} · {pkg_lbl} 交互原型导览"), "__MODE_BADGE__": "原型导览", "__TOUR_BRAND__": html.escape(f"{sroot.name} · {pkg_lbl}"), "__PROTO_ROWS__": proto_rows, "__COVERAGE_ROWS__": cov_rows or "<tr><td colspan='7'>当前范围暂无需求覆盖记录</td></tr>", "__META_JSON__": _safe_script_json({"package_id": pkg_lbl, "default_tab": def_tab, "fingerprint_hint": fp_hint, "empty_hint": "请切换其他视角或确认规格包已关联页面与原型"}), "__TRACKS_JSON__": _safe_script_json(tracks), "__DOCS_JSON__": _safe_script_json(docs), "__CARDS_JSON__": _safe_script_json(cmap)}
    out_h = re.sub("|".join(map(re.escape, rep)), lambda m: rep[m.group(0)], tpl)
    out_bytes = out_h.encode("utf-8")
    if items and ("<iframe" not in out_h or "gewu:spotlight" not in out_h or len(out_bytes) < items[0]["html_bytes"]):
        raise ValueError("E_TOUR_EMPTY_STUB: 生成的原型导览未完整内嵌原型 HTML 或聚光灯播放器，自检未通过")
    dst = tool_sdk.atomic_write_sandbox(sroot, tdir / f"{pkg_lbl}-tour.html", out_h, system_dir=sdir, exports_dir=edir)
    return {"tour_file": dst.relative_to(sroot).as_posix(), "tour_sha16": _sha16(out_bytes), "tour_bytes": len(out_bytes), "prototype_count": len(items), "embedded_card_count": len(cmap), "has_spotlight": True, "track_counts": {k: len(v) for k, v in tracks.items()}, "prototypes": [{k: it[k] for k in ("id", "title", "entry_rel", "prototype_sha16", "scenarios_sha16", "viewports", "step_count", "html_bytes")} for it in items]}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Tour player compiler library (invoked via bundle_export.py tour)")
    ap.parse_args(argv)
    sys.stdout.write(json.dumps({"ok": True, "pack": "bundle-export", "helper": "tour_player"}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__": raise SystemExit(main())
