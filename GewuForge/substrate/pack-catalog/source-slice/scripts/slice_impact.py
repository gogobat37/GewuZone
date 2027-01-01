#!/usr/bin/env python3
# gewu-budget: standard
"""Read-only change impact cone, bottom-up delete planner & STG/SCN/REQ reassessment helper for source-slice."""
from __future__ import annotations
import argparse, re, sys
from typing import Any, Dict, List, Optional, Set, Tuple

_SLICE_REF_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]{0,11}-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?:#|-)(S\d{4,})\b")
_CARD_WL_RE = re.compile(r"\[\[([A-Z][A-Za-z0-9_]{0,11}-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?=[|\]#])")
_TOK_RE = re.compile(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}")
_TYPE_GATE = {"prd": "G1", "ref": "G1", "source": "G1", "project": "G1", "inquiry": "G1", "atomic": "G2", "figure": "G2", "slip": "G2", "moc": "G3", "artifact": "G4", "strategy": "G3", "scenario": "G4", "requirement": "G5", "spec": "G6", "group": "G6", "theme": "G6", "page": "G7", "data_rule": "G7", "component": "G7", "prototype": "G7"}
_GATE_RANK = {f"G{i}": i for i in range(1, 9)}
_DEL_RANK = {"spec": 9, "artifact": 9, "prototype": 8, "page": 7, "data_rule": 7, "component": 7, "moc": 7, "group": 6, "theme": 6, "requirement": 5, "atomic": 5, "figure": 5, "slip": 5, "scenario": 4, "strategy": 3, "inquiry": 3, "project": 2, "prd": 1, "ref": 1, "source": 1}
_DEL_POL = {"prd": "offline_only", "source": "offline_only", "project": "offline_only", "requirement": "offline_before_delete", "atomic": "offline_before_delete", "moc": "offline_before_delete", "group": "offline_before_delete", "component": "offline_before_delete", "page": "offline_before_delete", "data_rule": "offline_before_delete", "prototype": "permanent_retirement", "spec": "permanent_retirement", "artifact": "permanent_retirement"}
_LIST_REF_KEYS = ("upstream_ids", "constraint_ids", "source_citations", "member_ids", "requirement_ids", "upstream_snapshots", "uses_components", "uses_data", "related_reqs")
_SCALAR_REF_KEYS = ("theme_id", "derived_from")
_DISC_TYPES = ("strategy", "scenario", "requirement")


def _norm_sid(raw_id: str, cid: str) -> str:
    s = str(raw_id or "").strip().lstrip("#")
    return s[len(cid) + 1 :] if s.startswith(f"{cid}-") else (s.split("#", 1)[1] if "#" in s else s)


def _tok_set(text: str) -> Set[str]:
    return {t[i : i + 2] for m in _TOK_RE.finditer(text or "") for t in (m.group(0),) if "\u4e00" <= t[0] <= "\u9fff" for i in range(len(t) - 1)} | {m.group(0).lower() for m in _TOK_RE.finditer(text or "") if not ("\u4e00" <= m.group(0)[0] <= "\u9fff")}


def _parse_seed_tokens(raw_ids: str) -> List[Tuple[str, str, str, str]]:
    seeds: List[Tuple[str, str, str, str]] = []
    for t in (x.strip() for x in (raw_ids or "").split(",") if x.strip()):
        if m := _SLICE_REF_RE.fullmatch(t.split(":", 1)[0]): seeds.append(("slice", m.group(1), m.group(2), f"{m.group(1)}#{m.group(2)}"))
        elif "#" in t: b, sub = t.split("#", 1); ns = _norm_sid(sub.split(":", 1)[0], b.strip()); seeds.append(("slice", b.strip(), ns, f"{b.strip()}#{ns}"))
        else: seeds.append(("card", t, "", t))
    return seeds


def _extract_refs(cards: Dict[str, Dict[str, Any]]) -> Tuple[Dict[str, Set[Tuple[str, str]]], Dict[str, Dict[str, Set[str]]]]:
    refs: Dict[str, Set[Tuple[str, str]]] = {}; fhits: Dict[str, Dict[str, Set[str]]] = {}
    for cid, c in cards.items():
        rs: Set[Tuple[str, str]] = set(); fm: Dict[str, Set[str]] = {}
        for fk in _LIST_REF_KEYS:
            raw_v = c["meta"].get(fk) or []
            for v in (raw_v if isinstance(raw_v, list) else [raw_v]):
                if not (sv := str(v).split("@", 1)[0].strip()): continue
                b0, a0 = (sv.split("#", 1)[0].strip(), _norm_sid(sv.split("#", 1)[1].split(":", 1)[0], sv.split("#", 1)[0].strip())) if "#" in sv else (sv, "")
                rs.add((b0, a0))
                if fk != "upstream_snapshots" and b0 != cid: fm.setdefault(b0, set()).add(fk)
        for fk in _SCALAR_REF_KEYS:
            if (sv := str(c["meta"].get(fk) or "").strip()) and sv != cid: rs.add((sv, "")); fm.setdefault(sv, set()).add(fk)
        for sm in _SLICE_REF_RE.finditer(c["body"]):
            rs.add((sm.group(1), sm.group(2)))
            if sm.group(1) != cid: fm.setdefault(sm.group(1), set()).add("wikilink")
        for wm in _CARD_WL_RE.finditer(c["body"]):
            if wm.group(1) in cards and wm.group(1) != cid: rs.add((wm.group(1), "")); fm.setdefault(wm.group(1), set()).add("wikilink")
        rs.discard((cid, "")); refs[cid] = rs; fhits[cid] = fm
    return refs, fhits


_is_frozen = lambda c: c["status"] == "frozen" or bool(str(c["meta"].get("frozen_by_package") or "").strip())


def cmd_impact(cards: Dict[str, Dict[str, Any]], raw_ids: str, action: str = "modify", gate_cfg: Optional[Tuple[Dict[str, str], Dict[str, int], str]] = None) -> Dict[str, Any]:
    tgate, grank, frz_gate = gate_cfg if gate_cfg else (_TYPE_GATE, _GATE_RANK, "G8"); _gr = lambda ot, dft=99: grank.get(tgate.get(ot, ""), dft); dflt_g = tgate.get("requirement") or (next(iter(grank)) if grank else "G5"); seeds = _parse_seed_tokens(raw_ids)
    if not seeds: raise ValueError("须通过 --ids 指定至少 1 个卡片编号或切片锚点（如 PRD-0001#S0002,SCN-0001）")
    refs, fhits = _extract_refs(cards); seed_cards = {b for _, b, _, _ in seeds}; direct: Dict[str, str] = {}
    for cid, rs in sorted(refs.items()):
        if cid in seed_cards and all(k == "card" for k, b, _, _ in seeds if b == cid): continue
        for kind, b, sub, lbl in seeds:
            if (kind == "slice" and ((b, sub) in rs or (b, "") in rs)) or (kind == "card" and any(rb == b for rb, _ in rs)): direct[cid] = lbl; break
    cone: Dict[str, Dict[str, Any]] = {cid: {"id": cid, "type": cards[cid]["type"], "status": cards[cid]["status"], "depth": 1, "triggered_by": via} for cid, via in direct.items()}; q = list(direct.keys())
    while q:
        cur = q.pop(0); nxt_d = cone[cur]["depth"] + 1
        for cid, rs in sorted(refs.items()):
            if cid not in cone and cid not in seed_cards and any(rb == cur for rb, _ in rs): cone[cid] = {"id": cid, "type": cards[cid]["type"], "status": cards[cid]["status"], "depth": nxt_d, "triggered_by": cur}; q.append(cid)
    gates: Set[str] = set(); frozen_specs: Set[str] = set()
    for kind, b, _, _ in seeds:
        if b in cards:
            bt = cards[b]["type"]
            gates.update((tgate.get(bt, "G02" if "G02" in grank else "G1"), "G03" if "G03" in grank else ("G2" if "G2" in grank else tgate.get(bt, "G2")))) if (kind == "slice" and bt in ("prd", "ref", "source")) else (gates.add(tgate[bt]) if bt in tgate else None)
            frozen_specs.update(x.strip() for x in str(cards[b]["meta"].get("frozen_by_package") or "").split(",") if x.strip())
    for cid, info in cone.items():
        if g := tgate.get(info["type"]): gates.add(g)
        if info["type"] == "spec" and info["status"] in ("frozen", "handed_off"): frozen_specs.add(cid); gates.add(frz_gate)
        for fp in (x.strip() for x in str(cards[cid]["meta"].get("frozen_by_package") or "").split(",") if x.strip()): frozen_specs.add(fp); gates.add(frz_gate)
    ord_gates = sorted(gates, key=lambda g: grank.get(g, 99)); unaff = sorted(cid for cid in cards if cid not in cone and cid not in seed_cards); ratio = round(len(cone) / max(1, len(cards)), 4)
    upd_ord = [{"id": cid, "type": cone[cid]["type"], "title": cards[cid]["title"], "status": cone[cid]["status"], "depth": cone[cid]["depth"], "gate": tgate.get(cone[cid]["type"], dflt_g), "triggered_by": cone[cid]["triggered_by"], "needs_revising_first": cone[cid]["status"] == "confirmed", "is_frozen": _is_frozen(cards[cid])} for cid in sorted(cone, key=lambda x: (_gr(cone[x]["type"]), cone[x]["depth"], x))]
    cone_all = set(cone) | seed_cards
    del_ord = [{"id": cid, "type": cone[cid]["type"], "title": cards[cid]["title"], "status": cone[cid]["status"], "depth": cone[cid]["depth"], "gate": tgate.get(cone[cid]["type"], dflt_g), "role": "dependent", "blocking_fields": sorted({f for t in cone_all for f in fhits.get(cid, {}).get(t, ())}), "needs_revising_first": cone[cid]["status"] == "confirmed", "is_frozen": _is_frozen(cards[cid]), "action_hint": ("reopen->revising->detach_or_offline" if _is_frozen(cards[cid]) else ("revising->detach_or_offline" if cone[cid]["status"] == "confirmed" else "detach_or_offline"))} for cid in sorted(cone, key=lambda x: (-_DEL_RANK.get(cone[x]["type"], _gr(cone[x]["type"], 0)), -cone[x]["depth"], x))]
    for b in sorted((b for k, b, _, _ in seeds if k == "card" and b in cards), key=lambda x: (-_DEL_RANK.get(cards[x]["type"], _gr(cards[x]["type"], 0)), x)):
        pol = _DEL_POL.get(cards[b]["type"], "offline_or_delete")
        del_ord.append({"id": b, "type": cards[b]["type"], "title": cards[b]["title"], "status": cards[b]["status"], "depth": 0, "gate": tgate.get(cards[b]["type"], dflt_g), "role": "target", "delete_policy": pol, "is_frozen": _is_frozen(cards[b]), "action_hint": "trash --mode offline" + (" (allow_delete=false)" if pol == "offline_only" else (" (then optional --mode delete)" if pol == "offline_before_delete" else " (or --mode delete)"))})
    return {"action": action, "targets": [lbl for _, _, _, lbl in seeds], "direct_hits": sorted(direct), "transitive_cone": [cone[k] for k in sorted(cone)], "update_order": upd_ord, "delete_order": del_ord, "affected_count": len(cone), "unaffected_count": len(unaff), "unaffected_ids": unaff, "active_card_count": len(cards), "blast_ratio": ratio, "avalanche_warning": bool(ratio > 0.4 and len(cone) >= 4), "touched_frozen_specs": sorted(frozen_specs), "requires_reopen": bool(frozen_specs), "affected_gates": ord_gates, "recommended_target_gate": ord_gates[0] if ord_gates else dflt_g, "max_backjump_depth": 1}


def _check_stale_ro(cards: Dict[str, Dict[str, Any]], indices: Dict[str, Dict[str, Any]]) -> Dict[str, List[str]]:
    live: Dict[str, str] = {cid: str(c["meta"].get("body_sha256") or "").strip().lower() for cid, c in cards.items()}
    for cid, idx in indices.items():
        for s in idx.get("slices") or []: live[f"{cid}#{_norm_sid(s['id'], cid)}"] = str(s.get("sha16") or "").strip().lower()
    direct_up: Dict[str, List[str]] = {}; stale: Dict[str, List[str]] = {}
    for cid, c in sorted(cards.items()):
        smap = {s.rsplit("@", 1)[0].strip(): s.rsplit("@", 1)[1].strip().lower() for s in (str(x).strip() for x in (c["meta"].get("upstream_snapshots") or [])) if "@" in s}
        rsns: List[str] = []; ups: List[str] = []
        for fk in ("upstream_ids", "constraint_ids", "source_citations"):
            for raw in c["meta"].get(fk) or []:
                if not (rs := str(raw).strip()): continue
                uid, anc = (rs.split("#", 1)[0].strip(), _norm_sid(rs.split("#", 1)[1].split(":", 1)[0].strip(), rs.split("#", 1)[0].strip())) if "#" in rs else (rs, "")
                if uid not in cards: rsns.append(f"引用上游缺失或已下线：{uid}"); continue
                ups.append(uid); key = f"{uid}#{anc}" if anc else uid; rec = smap.get(key) or smap.get(rs) or ""
                if anc and key in live and rec != live[key]: rsns.append(f"上游切片已变更：{key}（{rec or '缺失'} -> {live[key]}）")
                elif anc and uid in indices and key not in live: rsns.append(f"上游切片已消失：{key}")
                elif not anc and live.get(uid) and rec != live[uid]: rsns.append(f"上游正文已变更：{uid}（{rec or '缺失'} -> {live[uid]}）")
        direct_up[cid] = ups
        if rsns: stale[cid] = list(dict.fromkeys(rsns))
    changed = True
    while changed:
        changed = False
        for cid, ups in direct_up.items():
            if cid not in stale and (bad := [u for u in ups if u in stale]): stale[cid] = [f"传递上游待复核：{bad[0]}（{stale[bad[0]][0]}）"]; changed = True
    return stale


def cmd_reassess(cards: Dict[str, Dict[str, Any]], indices: Dict[str, Dict[str, Any]], raw_sources: str = "", query_text: str = "", top_k: int = 10, gate_cfg: Optional[Tuple[Dict[str, str], Dict[str, int], str]] = None) -> Dict[str, Any]:
    tgate, grank, frz_gate = gate_cfg if gate_cfg else (_TYPE_GATE, _GATE_RANK, "G8"); dflt_g = tgate.get("requirement") or (next(iter(grank)) if grank else "G5")
    seeds = _parse_seed_tokens(raw_sources) if raw_sources.strip() else []; cited: Set[Tuple[str, str]] = set()
    for c in cards.values():
        if c["type"] in ("prd", "ref", "source", "source_doc"): continue
        for fk in ("source_citations", "upstream_ids", "constraint_ids"):
            for raw in c["meta"].get(fk) or []:
                if "#" in str(raw): u0, a0 = str(raw).split("#", 1); cited.add((u0.strip(), _norm_sid(a0.split(":", 1)[0].strip(), u0.strip())))
        for m in _SLICE_REF_RE.finditer(c["body"]): cited.add((m.group(1), m.group(2)))
    src_scope = {b for _, b, _, _ in seeds} if seeds else {cid for cid, c in cards.items() if c["type"] in ("prd", "ref", "source", "source_doc")}
    whole_cards = {b for k, b, _, _ in seeds if k == "card"}; sl_filter = {(b, s) for k, b, s, _ in seeds if k == "slice"}
    uncited: List[Dict[str, Any]] = []; seed_txt: List[str] = [query_text] if query_text.strip() else []
    for cid in sorted(src_scope):
        for s in (indices.get(cid) or {}).get("slices") or []:
            sid = _norm_sid(s["id"], cid)
            if sl_filter and cid not in whole_cards and (cid, sid) not in sl_filter: continue
            if (cid, sid) not in cited: uncited.append({"source_id": cid, "slice": sid, "citation": f"{cid}#{sid}", "chapter": str(s.get("chapter") or ""), "chars": int(s.get("chars") or 0), "summary": str(s.get("summary") or "")})
            if seeds or (not query_text.strip() and (cid, sid) not in cited): seed_txt.append(f"{s.get('chapter', '')} {s.get('summary', '')} {str(s.get('text') or '')[:1200]}")
    stale_map = _check_stale_ro(cards, indices); src_imp = cmd_impact(cards, raw_sources, gate_cfg=gate_cfg) if seeds else None
    struct_hits = set(src_imp["direct_hits"]) | {x["id"] for x in src_imp["transitive_cone"]} if src_imp else set()
    non_src = [(cid, c, _tok_set(c["title"]), _tok_set(c["body"])) for cid, c in sorted(cards.items()) if c["type"] not in ("prd", "ref", "source", "source_doc")]
    df: Dict[str, int] = {}; q_toks = _tok_set("\n".join(seed_txt)); n_ns = len(non_src)
    for _, _, tt, bt in non_src:
        for t in (tt | bt): df[t] = df.get(t, 0) + 1
    rare_q = {t for t in q_toks if n_ns < 4 or df.get(t, 0) * 2 <= n_ns}
    must_rev, lex_cands = ({k: [] for k in ("strategy", "scenario", "requirement", "downstream")} for _ in range(2))
    for cid, c, tt, bt in non_src:
        t_hits, b_hits = rare_q & tt, (rare_q & bt) - tt; is_sh, is_st = cid in struct_hits, cid in stale_map; lscore = 2 * len(t_hits) + min(12, len(b_hits))
        grp = c["type"] if c["type"] in _DISC_TYPES else "downstream"
        if is_sh or is_st: must_rev[grp].append({"id": cid, "type": c["type"], "title": c["title"], "status": c["status"], "score": (6 if is_sh else 0) + (5 if is_st else 0) + lscore, "structural_hit": is_sh, "is_stale": is_st, "matched_terms": sorted(t_hits | b_hits)[:8]})
        elif lscore >= 3 or t_hits: lex_cands[grp].append({"id": cid, "type": c["type"], "title": c["title"], "status": c["status"], "score": lscore, "advisory_only": True, "matched_terms": sorted(t_hits | b_hits)[:8]})
    for g in must_rev: must_rev[g].sort(key=lambda x: (-x["score"], x["id"])); lex_cands[g] = sorted(lex_cands[g], key=lambda x: (-x["score"], x["id"]))[: max(1, top_k)]
    stgs = [c for c in cards.values() if c["type"] == "strategy"]; scns = [c for c in cards.values() if c["type"] == "scenario" and c["status"] == "confirmed"]; reqs = [c for c in cards.values() if c["type"] == "requirement" and str(c["meta"].get("decision") or "") != "declined"]; refs = [c for c in cards.values() if c["type"] == "ref"]
    scn_up = {str(u).split("#", 1)[0].strip() for s in cards.values() if s["type"] == "scenario" for u in (s["meta"].get("upstream_ids") or [])}
    req_up = {str(u).split("#", 1)[0].strip() for r in reqs if r["status"] in ("confirmed", "in_review") for fn in ("upstream_ids", "source_citations") for u in (r["meta"].get(fn) or [])}
    ref_lns = [str(x).strip() for r in reqs for fn in ("constraint_ids", "skip_refs") for x in (r["meta"].get(fn) or []) if str(x).strip()]
    cov_gaps = {"uncovered_stgs": [s["id"] for s in stgs if s["id"] not in scn_up], "uncovered_scns": [s["id"] for s in scns if s["id"] not in req_up], "unreferenced_active_refs": [rf["id"] for rf in refs if not any(re.match(rf"^{re.escape(rf['id'])}\b", ln) for ln in ref_lns)]}
    imp_seeds = sorted({*(cid for cid in (struct_hits | set(stale_map)) if cid in cards and cards[cid]["type"] in _DISC_TYPES), *(lbl for _, b, _, lbl in seeds if b in cards)})
    dn_imp = cmd_impact(cards, ",".join(imp_seeds), gate_cfg=gate_cfg) if imp_seeds else None
    stale_ord = [{"id": cid, "type": cards[cid]["type"], "title": cards[cid]["title"], "status": cards[cid]["status"], "gate": tgate.get(cards[cid]["type"], dflt_g), "reasons": stale_map[cid]} for cid in sorted(stale_map, key=lambda x: (grank.get(tgate.get(cards[x]["type"], ""), 99), x))]
    g_src, g_stg, g_scn, g_req, g_mod = (tgate.get(k, d) for k, d in (("prd", "G02"), ("strategy", "G05"), ("scenario", "G06"), ("requirement", "G07"), ("group", "G08")))
    steps = [f"1. 新增信息优先新建伴生 PRD/REF 避免切片边界偏移（原位 --preserve-ids 仅限独立章节局部修订），过 {g_src} 与切片门禁核验", "2. 必审项先处理 must_review（structural_hit/is_stale）与 uncited_new_slices；lexical_candidates 仅作语义提示默认不动", "3. 尽量新增独立 batch_strategy STG；拟删卡先跑 impact --action delete 按 delete_order 自底向上解绑（冻结包先 reopen-revision）再 trash --mode offline", f"4. 逐层推进 {g_stg}(STG) -> {g_scn}(SCN) -> {g_req}(REQ)：改文先置 revising 修订后置 in_review 聚焦盲审再置 confirmed，无契约变动脏卡用 --touch-fresh 阻尼", f"5. 按 update_order 修正或 --touch-fresh 下游设计/原型/规格卡，并顺流完成 {g_mod}..{frz_gate} 聚焦复核与冻结"]
    return {"sources_checked": sorted(src_scope), "query": query_text, "uncited_new_slice_count": len(uncited), "uncited_new_slices": uncited, "stale_count": len(stale_ord), "stale_cards": stale_ord, "must_review": must_rev, "lexical_candidates": lex_cands, "df_filtered_terms": sorted(q_toks - rare_q)[:12], "coverage_gaps": cov_gaps, "downstream_impact": dn_imp, "reassessment_steps": steps}


def main(argv: Optional[List[str]] = None) -> int:
    argparse.ArgumentParser(description="Internal read-only change impact & reassessment helper for slice_query.py").parse_args(argv)
    return 0


if __name__ == "__main__": raise SystemExit(main())
