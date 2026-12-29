#!/usr/bin/env python3
"""Pure read-only MOC epistemic weaver & autonomous roaming clusterer for packs/graph-search (zero disk writes)."""
from __future__ import annotations
import argparse, re, sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple
if str(Path(__file__).resolve().parent) not in sys.path: sys.path.insert(0, str(Path(__file__).resolve().parent))
from graph_engine import COLD_STS, resolve_link

MOC_START, MOC_END = "<!-- research:moc-index:start -->", "<!-- research:moc-index:end -->"
GENERIC_ROAM_TAGS = frozenset({"atom", "atomic", "project", "note", "moc", "obj", "sub", "syn", "hyp", "workbench", "library"})
EPISTEMIC_LAYERS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (("Layer 1 核心拓扑与理论基石", ("OBJ",)), ("Layer 2 工程实现与战术优化", ("SUB", "SYN")), ("Layer 3 前沿假说与演进探索", ("HYP",)))
AUX_ZONE_ORDER, AUX_ZONE_LABELS = ("slips", "figures", "artifacts"), {"slips": "阅读批注", "figures": "图解配图", "artifacts": "成果研报"}
MERMAID_INIT = '%%{init: {"flowchart": {"curve": "basis", "nodeSpacing": 40, "rankSpacing": 48}}}%%'
AUTHORING_INSTRUCTION = "实读来源与原子卡，在受管折叠索引前围绕具体问题写成连贯专题文章（选 1–2 个思维模型展开机制、对比、权衡与 L1–L5 认知阶梯，用 [[目标全名|句中自然短语]] 嵌入论证）；末章 ## 逻辑闭环评估与扩展研究建议 回到开篇问题，结合 closure_signals（卡片数仅供盘点）交代已有证据、待证推断与 2–4 条可执行扩展研究建议；编辑正文时保留 <!-- research:moc-index:start --> ... <!-- research:moc-index:end -->。"
_ID_PREFIX_RE = re.compile(r"^(?:ATM|MOC|ART|SLP|FIG|SRC|Atom|Art|Slip)-(?:[A-Za-z0-9]+-)?[0-9a-f]{4,12}-", re.I)

def _ep_of(doc: Mapping[str, Any]) -> str:
    ep = str(doc.get("epistemic_type") or (doc.get("meta") or {}).get("epistemic_type") or (doc.get("meta") or {}).get("type") or "").strip().upper()
    return ep if ep in ("OBJ", "SUB", "SYN", "HYP") else "SYN"

def _short_label(title: str, stem: str, *, hyp: bool = False) -> str:
    clean = re.sub(r"[\r\n\t]+", " ", _ID_PREFIX_RE.sub("", str(title or stem).strip().strip("\"'") or stem) or stem).replace('"', "'").replace("<", "‹").replace(">", "›")
    if hyp: clean = "[待验证] " + clean
    cap = 15 if hyp else 16
    return (clean[: cap - 1] + "…") if len(clean) > cap else clean

def _moc_covered_ids(docs: Mapping[str, Dict[str, Any]], resolver: Dict[str, str], topic: str, *, exclude_id: str = "") -> Set[str]:
    cov: Set[str] = set()
    for d in docs.values():
        if d["doc_type"] != "moc" or d["status"] in COLD_STS or d["private"] or (exclude_id and d["id"] == exclude_id) or (topic and d["topic"] != topic): continue
        for tok in d["out_links"]:
            rel = resolve_link(resolver, tok)
            cov.update((docs[rel]["id"], docs[rel]["stem"]) if (rel and rel in docs) else (tok,))
    return cov

def discover_unlinked_clusters(docs: Mapping[str, Dict[str, Any]], resolver: Dict[str, str], *, topic: str = "", min_cluster: int = 3, include_mapped: bool = False) -> Dict[str, Any]:
    atms = [d for d in docs.values() if d["doc_type"] == "atomic" and not d["private"] and d["status"] not in COLD_STS and d["status"] != "pending" and (not topic or d["topic"] == topic)]
    covered = _moc_covered_ids(docs, resolver, topic)
    pool = list(atms) if include_mapped else [a for a in atms if a["id"] not in covered and a["stem"] not in covered]
    by_id, adj, by_tag = {a["id"]: a for a in pool}, {a["id"]: set() for a in pool}, {}
    for a in pool:
        for t in a["tags"]:
            if (tl := t.strip().lower()) and tl not in GENERIC_ROAM_TAGS: by_tag.setdefault(tl, []).append(a["id"])
        for tok in a["out_links"]:
            rel = resolve_link(resolver, tok)
            cand = docs[rel]["id"] if (rel and rel in docs) else ("-".join(tok.split("-", 2)[:2]) if tok.count("-") >= 1 else tok)
            if cand in by_id and cand != a["id"]: adj[a["id"]].add(cand); adj[cand].add(a["id"])
    for ids in by_tag.values():
        for i, x in enumerate(ids):
            for y in ids[i + 1 :]: adj[x].add(y); adj[y].add(x)
    vis, eff_min, clusters, protos = set(), max(1, int(min_cluster or 3)), [], []
    for cid in sorted(by_id):
        if cid in vis: continue
        comp, stk = [], [cid]; vis.add(cid)
        while stk:
            cur = stk.pop(); comp.append(cur)
            for nb in sorted(adj[cur]):
                if nb not in vis: vis.add(nb); stk.append(nb)
        if len(comp) < min(2, eff_min): continue
        comp.sort(key=lambda x: (-len(adj[x]), x)); hub = by_id[comp[0]]
        ep_c: Dict[str, int] = {"OBJ": 0, "SUB": 0, "SYN": 0, "HYP": 0}; tf: Dict[str, int] = {}
        for mid in comp:
            m = by_id[mid]; ep_c[_ep_of(m)] = ep_c.get(_ep_of(m), 0) + 1
            for t in m["tags"]:
                if (ts := t.strip()) and ts.lower() not in GENERIC_ROAM_TAGS: tf[ts] = tf.get(ts, 0) + 1
        top_tag = max(tf.items(), key=lambda kv: (kv[1], kv[0]))[0] if tf else ""
        s_topic = f"{top_tag}主题地图" if top_tag else f"{hub['title']}主题地图"
        ent = {"suggested_title": s_topic, "suggested_topic": s_topic, "suggested_tag": top_tag or None, "topic": hub["topic"], "size": len(comp), "hub_id": hub["id"], "hub_title": hub["title"], "epistemic_breakdown": ep_c, "member_ids": comp, "members": [{"id": by_id[mid]["id"], "stem": by_id[mid]["stem"], "title": by_id[mid]["title"], "epistemic_type": _ep_of(by_id[mid]), "summary": by_id[mid]["summary"][:120], "tags": by_id[mid]["tags"]} for mid in comp]}
        (clusters if len(comp) >= eff_min else protos).append(ent)
    clusters.sort(key=lambda c: (-int(c["size"]), str(c["suggested_topic"]))); protos.sort(key=lambda c: (-int(c["size"]), str(c["suggested_topic"])))
    return {"topic": topic or "*", "min_cluster": eff_min, "unlinked_atomic_ids": [a["id"] for a in pool], "candidate_atomic_count": len(pool), "cluster_count": len(clusters), "clusters": clusters, "candidate_clusters": clusters, "proto_cluster_count": len(protos), "proto_clusters": protos}

def weave_moc(docs: Mapping[str, Dict[str, Any]], resolver: Dict[str, str], *, title: str = "", moc_id: str = "", topic: str = "", tags_arg: str = "", match_all_tags: bool = False, keyword: str = "", ids_arg: str = "", include_aux: bool = False, fold: bool = True, dry_run: bool = False) -> Dict[str, Any]:
    ex_moc: Optional[Dict[str, Any]] = None
    if moc_id.strip():
        rel_m = docs.get(moc_id.strip(), {}).get("rel") or resolve_link(resolver, moc_id.strip())
        if not rel_m or rel_m not in docs: raise ValueError(f"未找到待刷新 MOC 卡片：{moc_id}")
        ex_moc = docs[rel_m]
        if ex_moc["doc_type"] != "moc": raise ValueError(f"卡片 {ex_moc['id']} 不是 MOC 类型（实际：{ex_moc['doc_type']}）")
        if ex_moc["status"] in COLD_STS: raise ValueError(f"已归档或冷冻的 MOC（{ex_moc['id']}）禁止重新织网")
    eff_topic, want_tags, kw = (topic.strip() or (ex_moc["topic"] if ex_moc else "")), [t.strip() for t in tags_arg.split(",") if t.strip()], keyword.strip()
    want_cf, kw_cf = [t.casefold() for t in want_tags], kw.casefold()
    exp_ids = [x.strip() for x in ids_arg.split(",") if x.strip()]
    exp_set = {docs[r]["id"] if ((r := docs.get(tok, {}).get("rel") or resolve_link(resolver, tok)) and r in docs) else tok for tok in exp_ids}
    exp_title = title.strip()
    if ex_moc is not None: resolved_title = exp_title or ex_moc["title"]
    else:
        seed = kw or (want_tags[0] if want_tags else "")
        if not exp_title and not seed and not exp_set: raise ValueError("新建 MOC 须显式提供 --title 或筛选条件（--tag / --keyword / --ids）；课题仅作容器，不做课题名兜底")
        resolved_title = exp_title or (f"{seed}主题地图" if seed else "精选原子主题地图")
    warnings: List[str] = []; conflict_id = ""
    if ex_moc is None:
        for d in docs.values():
            if d["doc_type"] == "moc" and d["status"] not in COLD_STS and (not eff_topic or d["topic"] == eff_topic) and d["title"].strip().casefold() == resolved_title.casefold():
                conflict_id = d["id"]; warnings.append(f"同名活跃 MOC 已存在（{d['id']}）：建议改传 --moc-id {d['id']} 仅刷新受管索引并无损保留已有散文。"); break
    all_atms, m_atms, m_aux = [], [], {z: [] for z in AUX_ZONE_ORDER}
    for d in docs.values():
        if (ex_moc and d["id"] == ex_moc["id"]) or d["private"] or d["status"] in COLD_STS or d["status"] == "pending" or (eff_topic and d["topic"] != eff_topic): continue
        if d["doc_type"] == "atomic": all_atms.append(d)
        elif not (include_aux or (exp_set and d["id"] in exp_set)) or d["zone"] not in AUX_ZONE_ORDER: continue
        if exp_set and d["id"] not in exp_set: continue
        if want_cf:
            dtags = {t.strip().casefold() for t in d["tags"] if t.strip()}
            if not (all(w in dtags for w in want_cf) if match_all_tags else any(w in dtags for w in want_cf)): continue
        if kw_cf and kw_cf not in " ".join([d["title"], d["summary"], d["stem"], d["body"], *d["tags"], *d["aliases"]]).casefold(): continue
        (m_atms if d["doc_type"] == "atomic" else m_aux[d["zone"]]).append(d)
    if exp_title and not want_cf and not kw_cf and not exp_set: warnings.append(f"未设 --tag/--keyword/--ids 筛选，本次索引收录当前范围全部 {len(m_atms)} 张活跃原子卡，建议用交叉标签精选 3–5 张高密度卡。")
    m_atms.sort(key=lambda d: (d["title"], d["id"])); buckets: List[List[Dict[str, Any]]] = [[], [], []]
    for a in m_atms: buckets[0 if _ep_of(a) == "OBJ" else (2 if _ep_of(a) == "HYP" else 1)].append(a)
    scnt = Counter(d["stem"].casefold() for d in docs.values())
    idx_lk = lambda d: f"[[{t}|{d['title']}]]" if (t := (d["rel"][:-3] if scnt[d["stem"].casefold()] > 1 and d["rel"].endswith(".md") else d["stem"])) != d["title"] else f"[[{t}]]"
    fparts = [*([f"主题关键词={kw}"] if kw else []), *([f"标签={','.join(want_tags)}"] if want_tags else []), *([f"精选卡片={len(m_atms)} 张"] if exp_ids else [])]
    lines: List[str] = [f"## 自动索引（更新日期：{datetime.now(timezone.utc).strftime('%Y-%m-%d')}）", *(["", f"> [!NOTE] 筛选条件：{' | '.join(fparts)}"] if fparts else [])]
    nodes: List[Tuple[str, str, int]] = []
    if m_atms:
        for gi, (lt, _) in enumerate(EPISTEMIC_LAYERS):
            lines.extend(["", f"### {lt}", ""])
            if not buckets[gi]: lines.append("*(暂无)*"); continue
            for a in buckets[gi]: lines.append(f"- {idx_lk(a)}"); nodes.append((f"n{len(nodes)}", _short_label(a["title"], a["stem"], hyp=(gi == 2)), gi))
        lines.extend(["", "### Layer 4 全景逻辑流向脑图", "", "```mermaid", MERMAID_INIT, "flowchart LR", f'    ROOT["{_short_label(resolved_title, resolved_title)}"]'])
        for gi, (lt, _) in enumerate(EPISTEMIC_LAYERS):
            if mems := [(nid, nlbl) for nid, nlbl, li in nodes if li == gi]:
                lines.append(f'    subgraph L{gi}["{lt.split(" ", 2)[-1]}"]'); lines.extend(f'        {nid}["{nlbl}"]' for nid, nlbl in mems); lines.append("    end")
        lines.extend([*(f"    ROOT --> {nid}" for nid, _, _ in nodes), "```"])
    else: lines.extend(["", "### Layer 4 全景逻辑流向脑图", "", "*(暂无符合条件的活跃原子卡)*"])
    aux_counts: Dict[str, int] = {}
    for z in AUX_ZONE_ORDER:
        if ents := sorted(m_aux[z], key=lambda d: (d["title"], d["id"])):
            aux_counts[z] = len(ents); lines.extend(["", f"### {AUX_ZONE_LABELS[z]}", "", *(f"- {idx_lk(d)}" for d in ents)])
    body_lns = ["> [!info]- 资料索引与关系图", *("> " + ln if ln else ">" for ln in lines)] if fold else lines
    managed_block = "\n".join([MOC_START, *body_lns, MOC_END])
    inc_ids = [a["id"] for a in m_atms] + [d["id"] for z in AUX_ZONE_ORDER for d in m_aux[z]]
    inc_set = set(inc_ids) | {a["stem"] for a in m_atms}
    oth_cov = _moc_covered_ids(docs, resolver, eff_topic, exclude_id=ex_moc["id"] if ex_moc else "")
    unmapped_c = sum(1 for a in all_atms if a["id"] not in inc_set and a["stem"] not in inc_set and a["id"] not in oth_cov and a["stem"] not in oth_cov)
    obj_c, ss_c, hyp_c = len(buckets[0]), len(buckets[1]), len(buckets[2])
    gaps = [*(["缺少 OBJ 客观事实/实证基准卡，建议补充一手基准数据或协议规范以夯实逻辑底座"] if obj_c == 0 else []), *(["缺少 SUB/SYN 机制权衡或综合演进卡，建议补充架构对比与适用边界分析"] if ss_c == 0 else []), *([f"存在 {hyp_c} 张待证假说（HYP）尚未实证闭环，建议设计验证实验或补充反例证据"] if hyp_c > 0 else []), *([f"同范围尚有 {unmapped_c} 张未归属任何 MOC 的孤岛原子卡，可运行 graph_search.py unlinked 检视是否应纳入或另建图谱"] if unmapped_c > 0 else [])]
    closure_signals = {"obj_count": obj_c, "sub_syn_count": ss_c, "hyp_count": hyp_c, "unmapped_atomic_count": unmapped_c, "gaps_hint": gaps}
    preserved = 0
    if ex_moc is not None:
        ob = ex_moc["body"]
        if MOC_START in ob and MOC_END in ob:
            pre, post = ob.split(MOC_START, 1)[0].rstrip(), ob.split(MOC_END, 1)[1].strip()
            prose = (pre + "\n\n" + post) if (pre and post) else (pre or post)
        else: prose = ob.rstrip()
        preserved, rendered_body = len(prose), ((prose + "\n\n" + managed_block + "\n") if prose else f"# {resolved_title}\n\n{managed_block}\n")
    else: rendered_body = f"# {resolved_title}\n\n{managed_block}\n"
    out: Dict[str, Any] = {"mode": "refresh" if ex_moc else "create", "dry_run": dry_run, "processing_stage": "dry_run_preview" if dry_run else "index_rendered", "title": resolved_title, "topic": eff_topic or "0000-default", **({"moc_id": ex_moc["id"], "preserved_prose_chars": preserved} if ex_moc else {}), **({"existing_conflict_id": conflict_id} if conflict_id else {}), "matched_count": len(inc_ids), "included_ids": inc_ids, "upstream_ids": [a["id"] for a in m_atms], "epistemic_breakdown": {"OBJ": obj_c, "SUB": sum(1 for a in buckets[1] if _ep_of(a) == "SUB"), "SYN": sum(1 for a in buckets[1] if _ep_of(a) == "SYN"), "HYP": hyp_c}, "section_counts": {"atomics": len(m_atms), **aux_counts}, "closure_signals": closure_signals, "authoring_instruction": AUTHORING_INSTRUCTION, "warnings": warnings}
    if not dry_run:
        out["managed_block"], out["rendered_body"] = managed_block, rendered_body
        out["put_hint"] = f"刷新已有 MOC 请先用 research query --id {ex_moc['id']} 获取最新 approval_sha256，再带 --expected-sha 提交以保护人类手写内容" if ex_moc else "在受管折叠块前围绕核心问题补写宏观综述（自然别名双链）与末章 ## 逻辑闭环评估与扩展研究建议后，经 research put --type moc 入账"
    return out

if __name__ == "__main__": argparse.ArgumentParser(description="Pure read-only MOC epistemic weaver & roaming clusterer (library for graph_search.py)").parse_args()
