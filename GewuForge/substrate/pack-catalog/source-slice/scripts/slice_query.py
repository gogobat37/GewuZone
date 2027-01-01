#!/usr/bin/env python3
# gewu-budget: heavy
"""Read-only slice TOC/reader, clause segments, pinned evidence verifier, search, route-plan, coverage & impact cone analyzer."""
from __future__ import annotations
import argparse, hashlib, json, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_HERE = Path(__file__).resolve().parent
for _d in (_HERE, _HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
if str(_HERE) not in sys.path: sys.path.insert(0, str(_HERE))
import tool_sdk
from slice_blocks import linked_figures, split_clauses
from slice_impact import cmd_impact, cmd_reassess

COLD_STS = frozenset({"offline", "retired", "superseded", "declined"})
_SLICE_REF_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]{0,11}-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?:#|-)(S\d{4,})\b")
_MD_IMG_STRIP_RE = re.compile(r"(?m)^\s*!\[[^\]]*\]\([^)\n]+\)\s*$")
_SEL_RE = re.compile(r"^([A-Z][A-Za-z0-9_]{0,11}-(?:[0-9]{4,}|[0-9a-f]{6,12}))[:#-](S\d{4,})(?:\.\.(S\d{4,}))?$")
_sha16 = lambda b: hashlib.sha256(b).hexdigest()[:16]


def _norm_sid(raw_id: str, cid: str) -> str:
    s = str(raw_id or "").strip().lstrip("#")
    return s[len(cid) + 1 :] if s.startswith(f"{cid}-") else (s.split("#", 1)[1] if "#" in s else s)


def _read_cold_dir(dom: Path) -> str:
    ly = dom / "schema/layout.yaml"
    if ly.is_file() and not ly.is_symlink() and (m := re.search(r'^\s*cold_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', ly.read_text("utf-8", errors="ignore"), re.M)):
        return m.group(1).strip().strip("/")
    return "_inactive"


def _find_slice_indices(sroot: Path, sdir: str = "90-system", *, active_ids: Optional[Set[str]] = None, cold_dir: str = "_inactive") -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Path]]:
    out, dirs, sys_sl = {}, {}, (*Path(sdir).parts, "slices")
    skip_top = {sdir.split("/")[0], "00-index", "00-dropzone", "05-dropzone", "60-exports", "70-exports", "60-workbench", "K02-workbench", "_shadows", "_rehearsals"}
    skip_seg = {"tmp", "history", "release", "reviews", "50-workbench", "60-workbench", "K02-workbench", "S10-system", "K01-decision", "G01a-dropzone", *({cold_dir} if cold_dir else set())}
    def _ingest(ip: Path) -> None:
        if not ip.is_file() or ip.is_symlink(): return
        pts = ip.relative_to(sroot).parts
        if any(p.startswith(".") or p in skip_seg for p in (pts[len(sys_sl) :] if pts[: len(sys_sl)] == sys_sl else pts)): return
        if (cid := str((obj := json.loads(ip.read_text("utf-8"))).get("source_id") or ip.parent.name).strip()) and cid not in out and (active_ids is None or cid in active_ids): out[cid], dirs[cid] = obj, ip.parent
    for pat_root, glob_pat in ((sroot / "G03-slices", "*/index.json"), (sroot / "G01-文献入库/slices", "*/index.json"), (sroot / "50-projects", "*/G01-文献入库/slices/*/index.json"), (sroot / "40-memory/21-slices", "*/index.json"), (sroot / sdir / "slices", "*/index.json")):
        if pat_root.is_dir() and not pat_root.is_symlink():
            for ip in sorted(pat_root.glob(glob_pat)): _ingest(ip)
    for ip in (sorted(sroot.rglob("30-slices/index.json")) if sroot.is_dir() else ()):
        if (rpts := ip.relative_to(sroot).parts) and rpts[0] not in skip_top: _ingest(ip)
    return out, dirs


def _match_text(text: str, q: str, mode: str, is_regex: bool) -> bool:
    if not q: return True
    if is_regex: return bool(re.search(q, text, re.I))
    tl = text.lower()
    if mode == "phrase": return q.lower() in tl
    toks = [t.lower() for t in q.split() if t.strip()]
    return all(t in tl for t in toks) if mode == "all" else any(t in tl for t in toks)


def _load_gate_cfg(dom: Path) -> Optional[Tuple[Dict[str, str], Dict[str, int], str]]:
    gp = dom / "schema/gates.yaml"
    if not gp.is_file() or gp.is_symlink(): return None
    tgate, grank, frz_g, cur_g, idx = {}, {}, "", "", 0
    for ln in gp.read_text("utf-8", errors="ignore").splitlines():
        if mg := re.match(r'^\s*-\s+id:\s*["\']?([A-Za-z0-9_-]+)["\']?', ln): cur_g, idx = mg.group(1), idx + 1; grank[cur_g] = idx
        elif cur_g and re.search(r"^\s+freeze_on_signoff:\s*true\b", ln): frz_g = cur_g
        elif cur_g and (m_arr := re.search(r"^\s+(?:required_objects|target_types):\s*\[([^\]]+)\]", ln)): [tgate.setdefault(ot, cur_g) for ot in (x.strip().strip("\"'") for x in m_arr.group(1).split(",") if x.strip().strip("\"'"))]
        elif cur_g and (m_st := re.match(r"^\s+([a-z][a-z0-9_]*):\s*\[[^\]]+\]", ln)) and m_st.group(1) not in ("depends_on", "hooks", "inherit_pass_from", "required_objects", "target_types"): tgate.setdefault(m_st.group(1), cur_g)
    if "prd" in tgate and "ref" not in tgate: tgate["ref"] = tgate["prd"]
    return (tgate, grank, frz_g or cur_g) if grank else None


def _parse_cards_ro(sroot: Path, sdir: str, edir: str, cold_dir: str = "_inactive") -> Dict[str, Dict[str, Any]]:
    skip_top = {sdir.split("/")[0], edir.split("/")[0], "00-index", "00-dropzone", "05-dropzone", "G01-dropzone", "G03-slices", "G04-figures", "M01-decision", "M02-workbench", "10-journal", "50-workbench", "60-workbench", "K02-workbench", "_shadows", "_rehearsals"}
    skip_seg = {"release", "reviews", "50-workbench", "60-workbench", "K02-workbench", "M01-decision", "M02-workbench", "S10-system", "K01-decision", "G01-dropzone", "G01a-dropzone", "G03-slices", "G04-figures", "10-origin", "20-assets", "slices", "30-slices", "35-slice-tags", "40-figures", "45-figure-tags", "21-slices", "97-attic", "evidence", *({cold_dir} if cold_dir else set())}
    cards: Dict[str, Dict[str, Any]] = {}
    for fp in (sorted(sroot.rglob("*.md")) if sroot.is_dir() else ()):
        if not fp.is_file() or fp.is_symlink(): continue
        pts = fp.relative_to(sroot).parts
        if not pts or pts[0] in skip_top or any(p.startswith(".") or p in skip_seg for p in pts): continue
        meta, body, _ = tool_sdk.parse_card_frontmatter(fp.read_text("utf-8-sig", errors="replace"))
        if (cid := str(meta.get("id") or "").strip()) and str(meta.get("status") or "active") not in COLD_STS:
            cards[cid] = {"id": cid, "type": str(meta.get("object_type") or ""), "status": str(meta.get("status") or "active"), "title": str(meta.get("title") or cid), "meta": meta, "body": body}
    return cards


def cmd_toc(indices: Dict[str, Dict[str, Any]], cid: str, offset: int, top_k: int) -> Dict[str, Any]:
    if cid not in indices: raise ValueError(f"未找到 {cid} 的切片索引，请先执行 slice_build.py build 并经 put --attach 挂载切片槽位")
    idx = indices[cid]
    sls = idx.get("slices") or []
    ck = sls[offset : offset + top_k]
    return {"source_id": cid, "edition_sha16": idx.get("edition_sha16", ""), "slice_count": len(sls), "total_clauses": idx.get("total_clauses", 0), "over_budget_count": idx.get("over_budget_count", 0), "figure_links": idx.get("figure_links") or {}, "offset": offset, "next_offset": (offset + len(ck)) if (offset + len(ck) < len(sls)) else None, "entries": [{"id": _norm_sid(s["id"], cid), "full_id": f"{cid}-{_norm_sid(s['id'], cid)}", "chapter": s.get("chapter", ""), "first": s.get("first", 1), "last": s.get("last", 1), "chars": s.get("chars", len(s.get("text", ""))), "clause_count": s.get("clause_count", 0), "budget_exceeded": bool(s.get("budget_exceeded")), "sha16": s.get("sha16", ""), "summary": s.get("summary", "")} for s in ck]}


def _match_project(c: Dict[str, Any], project_id: str) -> bool:
    p = project_id.strip()
    return (not p) or str(c["meta"].get("project_id") or c["meta"].get("topic") or "").strip() == p


def cmd_project_toc(sroot: Path, sdir: str, edir: str, cards: Dict[str, Dict[str, Any]], indices: Dict[str, Dict[str, Any]], project_id: str, wb_id: str, out_name: str, *, compact: bool = False, kw_filter: str = "", full_stdout: bool = False) -> Dict[str, Any]:
    srcs, kw = [c for c in sorted(cards.values(), key=lambda x: x["id"]) if c["type"] in ("prd", "ref", "source", "source_doc") and _match_project(c, project_id)], kw_filter.strip().lower()
    sources_out, summaries, rows, crows, tot_sl = [], [], ["| 来源卡 | 切片引文 (`source_citations`) | 正文双链目标 | 行号 | 字数 | 章节与摘要 |", "| :--- | :--- | :--- | :---: | :---: | :--- |"], ["| 来源卡 | 标题 | 切片范围 | 片数 | 章节概览 |", "| :--- | :--- | :--- | :---: | :--- |"], 0
    for c in srcs:
        cid, sls = c["id"], (indices.get(c["id"]) or {}).get("slices") or []
        all_ents = [{"slice": _norm_sid(s["id"], cid), "citation": f"{cid}#{_norm_sid(s['id'], cid)}", "wikilink": f"{cid}-{_norm_sid(s['id'], cid)}", "chapter": s.get("chapter", ""), "lines": f"L{s.get('first', 1)}-L{s.get('last', 1)}", "chars": s.get("chars", 0), "summary": str(s.get("summary", ""))[:120]} for s in sls]
        ents = [e for e in all_ents if not kw or kw in cid.lower() or kw in c["title"].lower() or kw in str(e["chapter"]).lower() or kw in str(e["summary"]).lower()]
        if kw and not ents and kw not in cid.lower() and kw not in c["title"].lower(): continue
        tot_sl += len(ents)
        rng = f"{cid}#{ents[0]['slice']}..{ents[-1]['slice']}" if len(ents) > 1 else (ents[0]["citation"] if ents else "-")
        ch_prev = " / ".join(dict.fromkeys(str(e["chapter"]).split(">")[-1].strip() for e in ents[:3] if e["chapter"]))[:90]
        summaries.append({"source_id": cid, "title": c["title"], "slice_range": rng, "slice_count": len(ents), "chapters_preview": ch_prev})
        sources_out.append({"source_id": cid, "title": c["title"], "project_id": str(c["meta"].get("project_id") or ""), "slice_count": len(ents), "slices": ents})
        crows.append(f"| `{cid}` | {c['title'][:42].replace('|', '/')} | `{rng}` | {len(ents)} | {ch_prev.replace('|', '/') or '-'} |")
        rows.extend(f"| `{cid}` {c['title'][:28].replace('|', '/')} | `{e['citation']}` | `{e['wikilink']}` | {e['lines']} | {e['chars']} | {(str(e['chapter']) + ' — ' + str(e['summary'])).replace('|', '/').strip(' —')[:110]} |" for e in ents)
    hdr = f"# 切片锚点速查总表（{project_id or '全库'} · {len(summaries)} 篇 / {tot_sl} 片）\n\n"
    full_md, cmp_md = hdr + "\n".join(rows) + "\n", hdr + "\n".join(crows) + "\n"
    saved_rel = tool_sdk.atomic_write_sandbox(sroot, tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir) / Path(out_name or "project-slices-toc.md").name, (cmp_md if compact else full_md), system_dir=sdir, exports_dir=edir).relative_to(sroot).as_posix() if wb_id else ""
    if compact or (wb_id and not full_stdout):
        return {"project_id": project_id, "filter": kw_filter, "compact": True, "source_count": len(summaries), "total_slices": tot_sl, "saved_file": saved_rel, "source_summaries": summaries, **({"markdown": cmp_md} if compact else {"omitted_stdout_full_table": True})}
    return {"project_id": project_id, "source_count": len(summaries), "total_slices": tot_sl, "saved_file": saved_rel, "sources": sources_out, "markdown": full_md}


def _format_slice_content(s: Dict[str, Any], *, skim: bool, strip_lineno: bool, no_images: bool, char_offset: int, max_chars: int) -> Tuple[str, int, Optional[int], bool]:
    raw_t = re.sub(r"\n{3,}", "\n\n", _MD_IMG_STRIP_RE.sub("", str(s.get("text") or ""))).strip("\n") if no_images else str(s.get("text") or "")
    body = raw_t[:240] if skim else (raw_t if strip_lineno else "\n".join(f"L{int(s.get('first', 1)) + j}: {ln}" for j, ln in enumerate(raw_t.splitlines())))
    tot, off = len(body), max(0, min(char_offset, len(body)))
    end = min(tot, off + max_chars) if (max_chars > 0 and off < tot) else tot
    return body[off:end], tot, (end if end < tot else None), (end < tot)


def cmd_read(indices: Dict[str, Dict[str, Any]], dirs: Dict[str, Path], cid: str, sl_arg: str, end_sl: str, line_no: int, skim: bool, *, ids_arg: str = "", strip_lineno: bool = False, no_images: bool = False, char_offset: int = 0, max_chars: int = 0) -> Dict[str, Any]:
    reqs: List[Tuple[str, str, str, int]] = []
    if ids_arg.strip():
        for tok in (x.strip() for x in ids_arg.split(",") if x.strip()):
            if not (m := _SEL_RE.match(tok)): raise ValueError(f"非法切片选择器 '{tok}'（示例：SRC-xxxx#S0001 或 SRC-xxxx:S0001..S0003）")
            reqs.append((m.group(1), m.group(2), m.group(3) or "", 0))
    elif cid: reqs.append((cid, sl_arg, end_sl, line_no))
    else: raise ValueError("read 须提供 --id 或 --ids")
    ev_cache, out_slices = {}, []
    for r_cid, r_sl, r_end, r_ln in reqs:
        if r_cid not in indices: raise ValueError(f"未找到 {r_cid} 的切片索引")
        sls = indices[r_cid].get("slices") or []
        nids = [_norm_sid(s["id"], r_cid) for s in sls]
        if r_ln > 0: hits = [s for s in sls if int(s.get("first", 0)) <= r_ln <= int(s.get("last", 0))]
        elif r_sl:
            if (t1 := _norm_sid(r_sl, r_cid)) not in nids: raise ValueError(f"{r_cid} 不存在切片 '{r_sl}'")
            si = nids.index(t1)
            hits = sls[si : (nids.index(_norm_sid(r_end, r_cid)) if r_end else si) + 1]
        else: hits = sls[:1]
        sdir_p = dirs.get(r_cid)
        ev_p = (sdir_p / f"{r_cid}-evidence.json") if sdir_p else None
        ev = ev_cache.setdefault(r_cid, json.loads(ev_p.read_text("utf-8")) if (ev_p and ev_p.is_file() and not ev_p.is_symlink()) else {})
        for s in hits:
            sid = _norm_sid(s["id"], r_cid)
            fid = f"{r_cid}-{sid}"
            pin, fp = ((ev.get("cards") or {}).get(fid) or {}).get("sha256"), ((sdir_p / f"{fid}.md") if sdir_p else None)
            if pin and fp and fp.is_file() and _sha16(fp.read_bytes()) != pin: raise ValueError(f"E_SLICE_PIN_DRIFT: {fid}.md 发布摘要不符，请重新构建并挂载 slices_dir")
            txt, tot_c, nxt_off, trunc = _format_slice_content(s, skim=skim, strip_lineno=strip_lineno, no_images=no_images, char_offset=char_offset, max_chars=max_chars)
            out_slices.append({"source_id": r_cid, "id": sid, "citation": f"{r_cid}#{sid}", "chapter": s.get("chapter", ""), "first": s.get("first", 1), "last": s.get("last", 1), "budget_exceeded": bool(s.get("budget_exceeded")), "total_chars": tot_c, **({"char_offset": char_offset, "next_char_offset": nxt_off, "truncated": trunc} if (char_offset or max_chars) else {}), "content": txt})
    return {"source_id": (reqs[0][0] if len({r[0] for r in reqs}) == 1 else "multi"), "skim": skim, "slices": out_slices}


def cmd_segments(indices: Dict[str, Dict[str, Any]], cid: str, sl_arg: str) -> Dict[str, Any]:
    if cid not in indices: raise ValueError(f"未找到 {cid} 的切片索引")
    sls, tgt = indices[cid].get("slices") or [], (_norm_sid(sl_arg, cid) if sl_arg else "")
    sel = [s for s in sls if not tgt or _norm_sid(s["id"], cid) == tgt]
    if tgt and not sel: raise ValueError(f"{cid} 不存在切片 '{sl_arg}'")
    clauses = [cl for s in sel for cl in split_clauses(s, f"{cid}-{_norm_sid(s['id'], cid)}")]
    return {"source_id": cid, "slice_filter": tgt, "total_clauses": len(clauses), "clauses": clauses}


def cmd_verify(ws: Path, alias: str, sc: str, indices: Dict[str, Dict[str, Any]], dirs: Dict[str, Path], cid: str) -> Dict[str, Any]:
    if cid not in indices: raise ValueError(f"未找到 {cid} 的切片索引，请先构建并挂载")
    idx, sdir_p, issues = indices[cid], dirs[cid], []
    sls, ev_p, toc_p = idx.get("slices") or [], sdir_p / f"{cid}-evidence.json", sdir_p / f"{cid}-TOC.md"
    ev = json.loads(ev_p.read_text("utf-8")) if (ev_p.is_file() and not ev_p.is_symlink()) else {}
    if ev and toc_p.is_file() and _sha16(toc_p.read_bytes()) != ev.get("toc_sha256"): issues.append("TOC.md 摘要与 evidence.json 不符")
    rec_lines, prev_end = [], 0
    for s in sls:
        fid, txt = f"{cid}-{_norm_sid(s['id'], cid)}", str(s.get("text") or "")
        if s.get("sha16") and _sha16(txt.encode("utf-8")) != s.get("sha16"): issues.append(f"{fid} 正文 sha16 与 index.json 不一致")
        if int(s.get("first") or 0) <= prev_end: issues.append(f"{fid} 行号与前片重叠")
        if ev:
            fp, pin = sdir_p / f"{fid}.md", ((ev.get("cards") or {}).get(fid) or {}).get("sha256")
            if not fp.is_file(): issues.append(f"缺少切片文件 {fid}.md")
            elif pin and _sha16(fp.read_bytes()) != pin: issues.append(f"{fid}.md 内容摘要漂移")
        rec_lines.extend(["\n"] * max(0, int(s.get("first") or 1) - len(rec_lines) - 1))
        rec_lines.extend(txt.splitlines(keepends=True))
        prev_end = int(s.get("last") or prev_end)
    q_items = tool_sdk.query_ro(ws, alias, sc, ids=[cid])
    if q_items and not q_items[0].get("body_spilled"):
        src_body = str(q_items[0].get("body") or "").replace("\r\n", "\n")
        if "".join(rec_lines).strip("\n") != src_body.strip("\n"): issues.append("切片拼接正文与来源卡正文不一致")
        if (bsha := str(q_items[0].get("body_sha256") or "")) and idx.get("edition_sha16") and bsha != idx.get("edition_sha16"): issues.append("index.json edition_sha16 与来源卡 body_sha256 不一致")
    return {"source_id": cid, "verified": not issues, "has_evidence_pins": bool(ev), "slice_count": len(sls), "over_budget_count": idx.get("over_budget_count", 0), "figure_links": ev.get("figure_links") or idx.get("figure_links") or linked_figures(sls), "issues": issues}


def cmd_search(cards: Dict[str, Dict[str, Any]], indices: Dict[str, Dict[str, Any]], pfx: str, q: str, mode: str, is_regex: bool, top_k: int, project_id: str = "") -> Dict[str, Any]:
    hits: List[Dict[str, Any]] = []
    for cid, idx in sorted(indices.items()):
        if (pfx and not cid.upper().startswith(pfx.upper())) or (project_id and (cid not in cards or not _match_project(cards[cid], project_id))): continue
        for s in idx.get("slices") or []:
            sid = _norm_sid(s["id"], cid)
            for off, ln in enumerate(str(s.get("text") or "").splitlines()):
                if ln.strip() and _match_text(ln, q, mode, is_regex):
                    hits.append({"source": cid, "slice": sid, "citation": f"{cid}#{sid}:L{int(s.get('first', 1)) + off}", "chapter": s.get("chapter", ""), "line": int(s.get("first", 1)) + off, "snippet": ln.strip()[:180]})
    return {"project_id": project_id, "total_hits": len(hits), "truncated": len(hits) > top_k, "hits": hits[:top_k]}


def cmd_route_plan(sroot: Path, sdir: str, edir: str, cards: Dict[str, Dict[str, Any]], indices: Dict[str, Dict[str, Any]], batch_size: int, wb_id: str, out_name: str, project_id: str = "") -> Dict[str, Any]:
    if batch_size <= 0: raise ValueError("batch_size 须大于 0")
    srcs = [c for c in sorted(cards.values(), key=lambda x: x["id"]) if c["type"] in ("prd", "ref", "source", "source_doc") and _match_project(c, project_id)]
    if not srcs: raise ValueError(f"课题 '{project_id}' 尚无活跃来源卡片，请先完成入账" if project_id else "尚无活跃来源卡片，请先完成入账")
    batches, idx_lines = [], []
    for c in srcs:
        cid = c["id"]
        sls = indices.get(cid, {}).get("slices") or [{"id": "S0001", "chapter": c["title"]}]
        idx_lines.append(f"- `{cid}`（{c['title']}）· 共 {len(sls)} 片")
        for st in range(0, len(sls), batch_size):
            grp = sls[st : st + batch_size]
            s_f, s_l = _norm_sid(grp[0]["id"], cid), _norm_sid(grp[-1]["id"], cid)
            batches.append({"batch": f"Batch-{len(batches) + 1:02d}", "source": cid, "first": f"{cid}#{s_f}", "last": f"{cid}#{s_l}", "count": len(grp), "chapter": grp[0].get("chapter", c["title"]), "status": "pending"})
    lines = ["> [!abstract] 长文档分批深读与拆解路线图草案。", "", "## 来源与切片索引", "", *idx_lines, "", "## 分批整理计划", ""]
    for b in batches: lines.extend([f"### {b['batch']} · {b['chapter']}（pending）", f"- 切片引文范围：`{b['first']}` 至 `{b['last']}`（{b['count']} 片）", "- 关联约束与风险边界：待深读核对", ""])
    md = "\n".join(lines).strip() + "\n"
    saved_rel = tool_sdk.atomic_write_sandbox(sroot, tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir) / (out_name or "route-plan.md"), md, system_dir=sdir, exports_dir=edir).relative_to(sroot).as_posix() if wb_id else ""
    return {"project_id": project_id, "upstream_ids": [c["id"] for c in srcs], "batch_count": len(batches), "batches": batches, "saved_draft": saved_rel, "markdown": md}


def cmd_coverage(cards: Dict[str, Dict[str, Any]], indices: Dict[str, Dict[str, Any]], src_types: Set[str], project_id: str = "") -> Dict[str, Any]:
    cited_pairs, card_level_cited = set(), set()
    for c in cards.values():
        if c["type"] in src_types or c["type"] == "ref": continue
        for fk in ("source_citations", "upstream_ids", "constraint_ids"):
            for raw in c["meta"].get(fk) or []:
                rs = str(raw).strip()
                if "#" in rs:
                    u0, a0 = rs.split("#", 1)
                    cited_pairs.add((u0.strip(), _norm_sid(a0.split(":", 1)[0].strip(), u0.strip())))
                elif rs: card_level_cited.add(rs)
        cited_pairs.update((m.group(1), m.group(2)) for m in _SLICE_REF_RE.finditer(c["body"]))
        card_level_cited.update(em.group(1) for em in re.finditer(r"EVD-([A-Z]+-(?:[0-9]{4,}|[0-9a-f]{6,12}))-", c["body"]))
    uncited_slices, uncovered_sources, total_sl, cited_sl, total_src, cov_src = [], [], 0, 0, 0, 0
    for c in sorted(cards.values(), key=lambda x: x["id"]):
        if c["type"] not in src_types or not _match_project(c, project_id): continue
        cid, sls = c["id"], (indices.get(c["id"]) or {}).get("slices") or []
        total_src, src_hit = total_src + 1, (cid in card_level_cited)
        for s in sls:
            total_sl, sid = total_sl + 1, _norm_sid(s["id"], cid)
            if (cid, sid) in cited_pairs or (cid in card_level_cited and not any(p[0] == cid for p in cited_pairs)):
                cited_sl, src_hit = cited_sl + 1, True
            else: uncited_slices.append({"source_id": cid, "slice": sid, "citation": f"{cid}#{sid}", "chapter": str(s.get("chapter") or ""), "summary": str(s.get("summary") or "")})
        cov_src += 1 if src_hit else 0
        if not src_hit: uncovered_sources.append(cid)
    reqs = [c for c in cards.values() if c["type"] == "requirement" and _match_project(c, project_id) and c["status"] not in ("declined", "deferred") and str(c["meta"].get("decision") or "") != "declined"]
    scns = [c for c in cards.values() if c["type"] == "scenario" and _match_project(c, project_id) and c["status"] == "confirmed"]
    refs = [c for c in cards.values() if c["type"] == "ref" and _match_project(c, project_id)]
    req_up = {str(u).split("#", 1)[0].strip() for r in reqs if r["status"] in ("confirmed", "in_review", "accepted", "designed", "ready_for_dev", "completed") for fn in ("upstream_ids", "source_citations") for u in (r["meta"].get(fn) or [])}
    uncov_scns = [s["id"] for s in scns if s["id"] not in req_up]
    ref_lns = [str(x).strip() for r in reqs for fn in ("constraint_ids", "skip_refs") for x in (r["meta"].get(fn) or []) if str(x).strip()]
    unref_refs = [rf["id"] for rf in refs if not any(re.match(rf"^{re.escape(rf['id'])}\b", ln) for ln in ref_lns)]
    return {"project_id": project_id, "total_sources": total_src, "covered_sources": cov_src, "uncovered_sources": uncovered_sources, "total_slices": total_sl, "cited_slices": cited_sl, "uncited_slice_count": len(uncited_slices), "uncited_slices": uncited_slices, "uncovered_scns": uncov_scns, "unreferenced_active_refs": unref_refs, "soft_navigation_clean": not uncited_slices and not uncov_scns and not unref_refs}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only slice TOC/reader, segments, verifier, search, route-plan, coverage, impact & reassess analyzer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    prj_fl = (("--project", "--project-id", "--topic"), dict(dest="project_id", default=""))
    specs = {"toc": [(("--id",), dict(required=True)), (("--offset",), dict(type=int, default=0)), (("--top-k",), dict(type=int, default=20))], "project-toc": [prj_fl, (("--workbench",), dict(default="")), (("--out-name",), dict(default="project-slices-toc.md")), (("--compact",), dict(action="store_true")), (("--filter",), dict(default="")), (("--full-stdout",), dict(action="store_true"))], "read": [(("--id",), dict(default="")), (("--ids",), dict(default="")), (("--slice",), dict(default="")), (("--end-slice",), dict(default="")), (("--line",), dict(type=int, default=0)), (("--skim",), dict(action="store_true")), (("--strip-lineno",), dict(action="store_true")), (("--no-images",), dict(action="store_true")), (("--raw",), dict(action="store_true")), (("--char-offset",), dict(type=int, default=0)), (("--max-chars",), dict(type=int, default=0))], "segments": [(("--id",), dict(required=True)), (("--slice",), dict(default=""))], "verify": [(("--id",), dict(required=True))], "search": [prj_fl, (("--source-prefix",), dict(default="")), (("--query",), dict(default="")), (("--match-mode",), dict(choices=["phrase", "all", "any"], default="all")), (("--regex",), dict(action="store_true")), (("--top-k",), dict(type=int, default=20))], "route-plan": [prj_fl, (("--batch-size",), dict(type=int, default=8)), (("--workbench",), dict(default="")), (("--out-name",), dict(default="route-plan.md"))], "coverage": [prj_fl, (("--source-types",), dict(default="prd,source,source_doc"))], "impact": [(("--ids",), dict(required=True)), (("--action",), dict(choices=["modify", "delete"], default="modify"))], "reassess": [(("--sources",), dict(default="")), (("--query",), dict(default="")), (("--top-k",), dict(type=int, default=10))]}
    for cn, fls in specs.items():
        sp = sub.add_parser(cn)
        for flags, kw in ((("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), *fls): sp.add_argument(*flags, **kw)
    a, dom = (a0 := ap.parse_args(argv)), Path(a0.domain_dir).resolve()
    ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom.parent).resolve()
    try:
        sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom, a.scope)
        cards = _parse_cards_ro(sroot, sdir, edir, (cdir := _read_cold_dir(dom)))
        indices, dirs = _find_slice_indices(sroot, sdir, active_ids=set(cards.keys()), cold_dir=cdir)
        if a.cmd == "read":
            data: Any = cmd_read(indices, dirs, a.id, a.slice, a.end_slice, a.line, bool(a.skim), ids_arg=a.ids, strip_lineno=bool(a.strip_lineno), no_images=bool(a.no_images), char_offset=a.char_offset, max_chars=a.max_chars)
            if a.raw:
                sys.stdout.write("\n\n".join(f"=== {s['citation']} | {s['chapter']} (L{s['first']}-L{s['last']}) ===\n{s['content']}" for s in data["slices"]) + "\n")
                return 0
        else:
            gcfg = _load_gate_cfg(dom)
            handlers = {"toc": lambda: cmd_toc(indices, a.id, a.offset, a.top_k), "project-toc": lambda: cmd_project_toc(sroot, sdir, edir, cards, indices, a.project_id, a.workbench, a.out_name, compact=bool(a.compact), kw_filter=a.filter, full_stdout=bool(a.full_stdout)), "segments": lambda: cmd_segments(indices, a.id, a.slice), "verify": lambda: cmd_verify(ws, alias, sc, indices, dirs, a.id), "search": lambda: cmd_search(cards, indices, a.source_prefix, a.query, a.match_mode, bool(a.regex), a.top_k, a.project_id), "route-plan": lambda: cmd_route_plan(sroot, sdir, edir, cards, indices, a.batch_size, a.workbench, a.out_name, a.project_id), "impact": lambda: cmd_impact(cards, a.ids, a.action, gate_cfg=gcfg), "reassess": lambda: cmd_reassess(cards, indices, a.sources, a.query, a.top_k, gate_cfg=gcfg)}
            data = handlers.get(a.cmd, lambda: cmd_coverage(cards, indices, {x.strip() for x in a.source_types.split(",") if x.strip()}, a.project_id))()
        sys.stdout.write(json.dumps({"ok": True, "pack": "source-slice", "action": a.cmd, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "pack": "source-slice", "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
