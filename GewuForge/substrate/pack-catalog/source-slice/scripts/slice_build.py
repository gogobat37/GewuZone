#!/usr/bin/env python3
# gewu-budget: heavy
"""Stateless adaptive Markdown slicer (forge-11 full features + greedy >800-char floor + --preserve-ids & pinned evidence.json)."""
from __future__ import annotations
import argparse, datetime, hashlib, json, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_HERE = Path(__file__).resolve().parent
for _d in (_HERE, _HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
if str(_HERE) not in sys.path: sys.path.insert(0, str(_HERE))
import tool_sdk
from slice_batch import run_build_batch
from slice_blocks import chunk_paragraphs, extract_paragraphs, extract_title_from_text, generate_summary, get_code_interval_for_line, linked_figures, scan_code_fence_intervals, split_clauses

HEADING_RE, APPENDIX_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.+)$"), re.compile(r"^(?:附录\s*[A-Za-z]|[A-Za-z]\.\d+)")
_sha16, _now = (lambda b: hashlib.sha256(b).hexdigest()[:16]), (lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))


def _merge_card(prev: Dict[str, Any], nxt: Dict[str, Any], c_subs: List[str]) -> None:
    subs = list(prev["sub_titles"]) + c_subs
    prev.update({"end": nxt["end"], "is_bundle": True, "has_code": bool(prev.get("has_code") or nxt.get("has_code")), "sub_titles": subs, "title": f"{subs[0]} 至 {subs[-1]}", "display_title": f"{subs[0]} 至 {subs[-1]}"})


def _coalesce_greedy(lines: List[str], cards: List[Dict[str, Any]], min_c: int, max_c: int) -> List[Dict[str, Any]]:
    if len(cards) <= 1: return cards
    merged, ch_len = [], (lambda a, b: len("".join(lines[a:b]).strip()))
    for c in cards:
        c_subs = list(c.get("sub_titles") or [c.get("display_title") or c["title"]])
        if not merged: merged.append({**c, "sub_titles": c_subs})
        else:
            p_ch, c_ch = ch_len(merged[-1]["start"], merged[-1]["end"]), ch_len(c["start"], c["end"])
            _merge_card(merged[-1], c, c_subs) if (p_ch <= min_c or (c_ch <= min_c and p_ch + c_ch <= max_c)) else merged.append({**c, "sub_titles": c_subs})
    while len(merged) >= 2 and ch_len(merged[-1]["start"], merged[-1]["end"]) <= min_c and ch_len(merged[-2]["start"], merged[-2]["end"]) + ch_len(merged[-1]["start"], merged[-1]["end"]) <= max_c:
        tail = merged.pop()
        _merge_card(merged[-1], tail, list(tail["sub_titles"]))
    return merged


def plan_adaptive(content: str, doc_id: str, min_c: int = 800, target_c: int = 2000, max_c: int = 4000, split_lvl: int = 0) -> Dict[str, Any]:
    lines = content.replace("\r\n", "\n").splitlines(keepends=True)
    ivs, headings, stk, roots, cards, bundles = scan_code_fence_intervals(lines), [], [], [], [], []
    for idx, ln in enumerate(lines):
        if not get_code_interval_for_line(idx, ivs) and (m := HEADING_RE.match(ln.rstrip("\r\n"))):
            lvl, ttl = len(m.group(1)), m.group(2).strip()
            headings.append({"idx": len(headings), "start": idx, "level": (1 if (APPENDIX_RE.match(ttl) and lvl > 1) else lvl), "title": ttl, "children": [], "parent": None, "end": len(lines)})
    for i, h in enumerate(headings): h["end"] = next((headings[j]["start"] for j in range(i + 1, len(headings)) if headings[j]["level"] <= h["level"]), len(lines))
    for h in headings:
        while stk and stk[-1]["level"] >= h["level"]: stk.pop()
        if stk: _ = (h.__setitem__("parent", stk[-1]["idx"]), stk[-1]["children"].append(h["idx"]))
        else: roots.append(h["idx"])
        stk.append(h)
    for h in headings:
        fc = headings[h["children"][0]]["start"] if h["children"] else h["end"]
        lt, pns, cur = "".join(lines[h["start"] + 1 : fc]).strip(), [], h
        while cur is not None:
            pns.append(cur["title"])
            cur = headings[cur["parent"]] if cur["parent"] is not None else None
        h.update({"total_chars": len("".join(lines[h["start"]:h["end"]]).strip()), "has_code": any(s < h["end"] and e >= h["start"] for s, e in ivs), "lead_text": lt, "lead_chars": len(lt), "chapter_path": " > ".join(reversed(pns))})
    if split_lvl > 0:
        bmap = {0: doc_id, **{h["start"]: h["chapter_path"] for h in headings if h["level"] <= split_lvl}}
        sts = sorted(bmap)
        cards = [{"start": s0, "end": e0, "title": bmap[s0], "display_title": bmap[s0], "chapter_path": bmap[s0], "is_bundle": False, "has_code": False} for s0, e0 in zip(sts, sts[1:] + [len(lines)]) if "".join(lines[s0:e0]).strip()]
    elif not headings:
        if paras := extract_paragraphs(lines, (0, len(lines)), ivs):
            cards = [{"start": chk["start"], "end": chk["end"], "title": t, "display_title": t, "chapter_path": f"{doc_id} > {t}", "has_code": chk["has_code"], "is_bundle": False} for i, chk in enumerate(chunk_paragraphs(paras, min_c, target_c, max_c), 1) for t in [extract_title_from_text(lines, chk["start"], chk["end"], fallback=f"{doc_id}_第{i}节")]]
    else:
        if headings[0]["start"] > 0:
            pp = extract_paragraphs(lines, (0, headings[0]["start"]), ivs)
            if sum(p["chars"] for p in pp) >= 100 or any(s < headings[0]["start"] for s, _ in ivs):
                pcs = chunk_paragraphs(pp, min_c, target_c, max_c)
                cards.extend({"start": chk["start"], "end": chk["end"], "title": t, "display_title": t, "chapter_path": f"{doc_id} > {t}", "has_code": chk["has_code"], "is_bundle": False} for i, chk in enumerate(pcs, 1) for t in [extract_title_from_text(lines, chk["start"], chk["end"], fallback="前言与背景" if len(pcs) == 1 else f"前言与背景_第{i}节")])
        ns: Dict[int, str] = {}
        def _proc(sibs: List[int]) -> None:
            batch: List[int] = []
            def _flush() -> None:
                nonlocal batch
                packs, cp, cc = [], [], 0
                for ix in batch:
                    tc = headings[ix]["total_chars"]
                    if not cp: cp, cc = [ix], tc
                    elif cc <= min_c or (cc + tc <= max_c and (cc < target_c or tc <= min_c)): cp, cc = [*cp, ix], cc + tc
                    else: _, cp, cc = packs.append(cp), [ix], tc
                if cp: packs[-1].extend(cp) if (packs and (cc <= min_c or sum(headings[x]["total_chars"] for x in packs[-1]) + cc <= max_c)) else packs.append(cp)
                for p in packs:
                    if len(p) == 1: ns[p[0]] = "slice"
                    else:
                        fh, lh = headings[p[0]], headings[p[-1]]
                        bundles.append({"start": fh["start"], "end": lh["end"], "title": f"{fh['title']} 至 {lh['title']}", "display_title": f"{fh['title']} 至 {lh['title']}", "sub_titles": [headings[x]["title"] for x in p], "chapter_path": fh["chapter_path"], "has_code": any(headings[x]["has_code"] for x in p)})
                        ns[p[0]] = "bundle_head"
                batch = []
            for ix in sibs:
                if headings[ix]["total_chars"] > max_c and headings[ix]["children"]: _ = (_flush(), ns.__setitem__(ix, "split"), _proc(headings[ix]["children"]))
                elif headings[ix]["total_chars"] > max_c: _ = (_flush(), ns.__setitem__(ix, "leaf_split"))
                else: batch.append(ix)
            _flush()
        _proc(roots)
        for ix, st in ns.items():
            h = headings[ix]
            if st == "slice": cards.append({"start": h["start"], "end": h["end"], "title": h["title"], "display_title": h["title"], "chapter_path": h["chapter_path"], "has_code": h["has_code"], "is_bundle": False})
            elif st == "split" and h["children"] and h["lead_chars"] > 0 and (h["lead_chars"] >= 100 or "|" in h["lead_text"] or (hc := any(s < (fc := headings[h["children"][0]]["start"]) and e >= h["start"] for s, e in ivs))):
                fc = headings[h["children"][0]]["start"]
                cards.append({"start": h["start"], "end": fc, "title": f"{h['title']} 概述", "display_title": f"{h['title']} 概述", "chapter_path": f"{h['chapter_path']} > 概述", "has_code": any(s < fc and e >= h["start"] for s, e in ivs), "is_bundle": False})
            elif st == "leaf_split":
                lp = extract_paragraphs(lines, (h["start"], h["end"]), ivs)
                if len(lp) > 1 and all(not ln.strip() or HEADING_RE.match(ln) for ln in lp[0]["text"].splitlines()):
                    ntxt = "".join(lines[lp[0]["start"]:lp[1]["end"]]).strip("\r\n")
                    lp = [{**lp[1], "start": lp[0]["start"], "text": ntxt, "chars": len(ntxt), "has_code": lp[0]["has_code"] or lp[1]["has_code"]}, *lp[2:]]
                cards.extend({"start": chk["start"], "end": chk["end"], "title": (h["title"] if ci == 1 else f"{h['title']} 第{ci}节"), "display_title": (h["title"] if ci == 1 else f"{h['title']} 第{ci}节"), "chapter_path": (h["chapter_path"] if ci == 1 else f"{h['chapter_path']} > 第{ci}节"), "has_code": chk["has_code"], "is_bundle": False} for ci, chk in enumerate(chunk_paragraphs(lp, min_c, target_c, max_c), 1))
        cards.extend({"start": b["start"], "end": b["end"], "title": b["title"], "display_title": b["display_title"], "chapter_path": b["chapter_path"], "has_code": b["has_code"], "is_bundle": True, "sub_titles": b["sub_titles"]} for b in bundles)
    if not cards and "".join(lines).strip(): cards.append({"start": 0, "end": len(lines), "title": doc_id, "display_title": doc_id, "chapter_path": doc_id, "has_code": bool(ivs), "is_bundle": False})
    if not cards: return {"slices": [], "bundles": 0}
    cards.sort(key=lambda x: x["start"])
    for idx_c, c in enumerate(cards): c["start"] = 0 if idx_c == 0 else cards[idx_c - 1]["end"]
    cards[-1]["end"] = len(lines)
    cards = _coalesce_greedy(lines, cards, min_c, max_c) if split_lvl == 0 else cards
    nxt, out_slices = 0, []
    for i, c in enumerate(cards, 1):
        s0, e0, sid, fid = nxt, c["end"], f"S{i:04d}", f"{doc_id}-S{i:04d}"
        nxt, txt = e0, "".join(lines[s0:e0])
        row = {"id": sid, "anchor": sid, "full_id": fid, "index": i, "chapter": c["chapter_path"], "first": s0 + 1, "last": e0, "chars": len(txt), "budget_exceeded": len(txt.strip("\r\n")) > max_c, "is_bundle": bool(c.get("is_bundle")), "has_code": bool(c.get("has_code")), "sha16": _sha16(txt.encode("utf-8")), "summary": generate_summary(c.get("display_title", c["title"]), txt, c.get("sub_titles") if c.get("is_bundle") else None), "text": txt}
        out_slices.append({**row, "clause_count": len(split_clauses(row, fid))})
    return {"slices": out_slices, "bundles": sum(1 for c in cards if c.get("is_bundle"))}


def _find_prev_index(sroot: Path, sdir: str, cid: str) -> Optional[Dict[str, Any]]:
    skip_top, skip_seg, sys_sl = {sdir.split("/")[0], "00-index", "00-dropzone", "05-dropzone", "60-exports", "70-exports", "60-workbench", "K02-workbench", "_shadows", "_rehearsals"}, {"tmp", "history", "release", "reviews", "50-workbench", "60-workbench", "K02-workbench", "S10-system", "_inactive"}, (*Path(sdir).parts, "slices")
    cands = [sroot / f"G03-slices/{cid}/index.json", sroot / f"G01-文献入库/slices/{cid}/index.json", *(sorted(sroot.glob(f"50-projects/*/G01-文献入库/slices/{cid}/index.json")) if sroot.is_dir() else ()), sroot / f"40-memory/21-slices/{cid}/index.json", sroot / sdir / f"slices/{cid}/index.json", *(sorted(sroot.rglob("30-slices/index.json")) if sroot.is_dir() else ())]
    for ip in cands:
        if ip.is_file() and not ip.is_symlink() and not ((pts := ip.relative_to(sroot).parts)[0] in skip_top and pts[: len(sys_sl)] != sys_sl and ip.parent.name != cid) and not any(p.startswith(".") or p in skip_seg for p in (pts[len(sys_sl) :] if pts[: len(sys_sl)] == sys_sl else pts)) and str((obj := json.loads(ip.read_text("utf-8"))).get("source_id") or "").strip() == cid:
            return obj
    return None


def _preserve_ids(cid: str, slices: List[Dict[str, Any]], prev_idx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not prev_idx: return {"enabled": True, "baseline_found": False, "preserved": 0, "updated": 0, "added": len(slices), "updated_ids": [], "added_ids": [f"{cid}#{s['id']}" for s in slices], "removed_ids": [], "tombstones": []}
    old_sl, prev_ts = [x for x in (prev_idx.get("slices") or []) if isinstance(x, dict) and x.get("id")], [x for x in (prev_idx.get("tombstones") or []) if isinstance(x, dict) and x.get("id")]
    max_n, used, assigned = max([int(m.group(1)) for x in [*old_sl, *prev_ts] if (m := re.match(r"^S(\d+)$", str(x.get("id") or "")))] or [0]), set(), {}
    for ni, ns in enumerate(slices):
        if cands := [(0 if os_.get("chapter") == ns["chapter"] else 1, abs(oi - ni), oi) for oi, os_ in enumerate(old_sl) if oi not in used and os_.get("sha16") == ns["sha16"]]:
            _, assigned[ni] = used.add(oi := min(cands)[2]), (str(old_sl[oi]["id"]), "preserved")
    for ni, ns in enumerate(slices):
        if ni not in assigned and str(ns.get("chapter") or "").strip() and (cands := [(abs(oi - ni), oi) for oi, os_ in enumerate(old_sl) if oi not in used and str(os_.get("chapter") or "").strip() == str(ns["chapter"]).strip()]):
            _, assigned[ni] = used.add(oi := min(cands)[1]), (str(old_sl[oi]["id"]), "updated")
    for ni, ns in enumerate(slices):
        if ni not in assigned and (cands := [(abs(oi - ni), oi) for oi, os_ in enumerate(old_sl) if oi not in used and not (int(os_.get("last") or 0) < ns["first"] - 10 or int(os_.get("first") or 0) > ns["last"] + 10)]):
            _, assigned[ni] = used.add(oi := min(cands)[1]), (str(old_sl[oi]["id"]), "updated")
    for ni, ns in enumerate(slices):
        if ni not in assigned: max_n, assigned[ni] = max_n + 1, (f"S{max_n + 1:04d}", "added")
        ns.update({"id": (sid := assigned[ni][0]), "anchor": sid, "full_id": f"{cid}-{sid}"})
    ts_map = {**{str(t["id"]): t for t in prev_ts}, **{str(os_["id"]): {"id": str(os_["id"]), "chapter": str(os_.get("chapter") or ""), "last_sha16": str(os_.get("sha16") or "")} for oi, os_ in enumerate(old_sl) if oi not in used}}
    rem_ids, active_sids, modes = [f"{cid}#{os_['id']}" for oi, os_ in enumerate(old_sl) if oi not in used], {s["id"] for s in slices}, [m for _, m in assigned.values()]
    return {"enabled": True, "baseline_found": True, "preserved": modes.count("preserved"), "updated": modes.count("updated"), "added": modes.count("added"), "updated_ids": [f"{cid}#{assigned[i][0]}" for i, (_, m) in sorted(assigned.items()) if m == "updated"], "added_ids": [f"{cid}#{assigned[i][0]}" for i, (_, m) in sorted(assigned.items()) if m == "added"], "removed_ids": rem_ids, "tombstones": [v for k, v in sorted(ts_map.items()) if k not in active_sids]}


def _verify_slices_integrity(body: str, slices: List[Dict[str, Any]], *, expected_lines: int = 0) -> Tuple[int, int, int]:
    norm = body.replace("\r\n", "\n")
    tot_lines = len(norm.splitlines())
    if expected_lines > 0 and tot_lines != expected_lines: raise ValueError(f"E_SLICE_SOURCE_TRUNCATED: 正文行数不完整（got={tot_lines}, expected={expected_lines}）")
    if tot_lines == 0: return 0, 0, 0
    if not slices: raise ValueError(f"E_SLICE_INCOMPLETE: 非空正文（{tot_lines} 行）未产出任何切片")
    cur_ln, tot_chars = 1, 0
    for s in slices:
        f_ln, l_ln = int(s.get("first") or 0), int(s.get("last") or 0)
        if f_ln != cur_ln or l_ln < f_ln: raise ValueError(f"E_SLICE_INCOMPLETE: 切片 {s.get('id')} 行号存在缺口或重叠（expected_first={cur_ln}, got={f_ln}..{l_ln}）")
        cur_ln, tot_chars = l_ln + 1, tot_chars + int(s.get("chars") or 0)
    if (covered := cur_ln - 1) != tot_lines: raise ValueError(f"E_SLICE_INCOMPLETE: 切片覆盖行号不完整（covered=1..{covered}, expected=1..{tot_lines}）")
    if tot_chars != len(norm): raise ValueError(f"E_SLICE_INCOMPLETE: 切片字数合计与正文长度不一致（slices={tot_chars}, body={len(norm)}）")
    return tot_lines, covered, tot_chars


def _render_slice_bundle(sroot: Path, out_dir: Path, cid: str, idx_obj: Dict[str, Any], sdir: str, edir: str, meta: Optional[Dict[str, Any]] = None, *, is_atlas_slices: bool = False) -> List[str]:
    sls, pins, m_src = idx_obj["slices"], {}, (meta or {})
    w_sb = lambda fn, txt: tool_sdk.atomic_write_sandbox(sroot, out_dir / fn, txt, system_dir=sdir, exports_dir=edir).relative_to(sroot).as_posix()
    written = [w_sb("index.json", json.dumps(idx_obj, ensure_ascii=False, indent=2) + "\n")]
    role, in_prj = ("reference" if cid.startswith("REF-") else ("source" if cid.startswith("SRC-") else "requirement")), bool(str(m_src.get("project_id") or "").strip() not in ("", "0000-default"))
    toc_hdr = f"---\ndoc_type: \"source_toc\"\nid: \"{cid}-TOC\"\nsource_id: \"{cid}\"\nsource_title: {json.dumps(str(m_src.get('title') or cid), ensure_ascii=False)}\nsource_role: \"{role}\"\nedition_sha16: \"{idx_obj['edition_sha16']}\"\nslice_count: {len(sls)}\ntotal_clauses: {idx_obj.get('total_clauses', 0)}\nupdated_at: \"{_now()}\"\n---\n# {cid} 语义切片目录\n\n> 共 `{len(sls)}` 片（行号 `L1-L{idx_obj['total_lines']}`，条款 `{idx_obj.get('total_clauses', 0)}` 条），下游引用请直接指向对应切片双链。\n\n"
    h_lines, above = ["## 章节层级导航"], []
    for s in sls:
        parts = str(s.get("chapter") or cid).split(" > ")
        common = sum(1 for k in range(min(len(above), len(parts))) if above[: k + 1] == parts[: k + 1])
        for lvl, ttl in enumerate(parts[common:], common + 3): h_lines.extend(["", "#" * min(lvl, 6) + " " + ttl])
        above = parts
        h_lines.append(f"- [[{cid}-{s['id']}]] · L{s['first']}–L{s['last']} · {s['chars']} 字 · {s.get('summary', '')}")
    toc_rows = [f"| [[{cid}-{s['id']}]] | {str(s.get('chapter') or '').replace('|', '/')} | L{s['first']}-L{s['last']} | {s['chars']} | {str(s.get('summary') or '').replace('|', '/')} |" for s in sls]
    toc_md = toc_hdr + "\n".join(h_lines) + "\n\n## 切片总表\n\n| 切片 | 章节路径 | 行号 | 字数 | 摘要 |\n| :--- | :--- | :---: | :---: | :--- |\n" + "\n".join(toc_rows) + "\n"
    written.append(w_sb(f"{cid}-TOC.md", toc_md))
    for i, s in enumerate(sls):
        sid, fid, prev_id, next_id = s["id"], f"{cid}-{s['id']}", (f"{cid}-{sls[i - 1]['id']}" if i > 0 else ""), (f"{cid}-{sls[i + 1]['id']}" if i + 1 < len(sls) else "")
        nav = f"> [[{cid}-TOC|目录]]" + (f" · [[{prev_id}|上一片]]" if prev_id else "") + (f" · [[{next_id}|下一片]]" if next_id else "")
        body = str(s.get("text") or "").replace("[[./40-figures/", "[[../40-figures/").replace("(./40-figures/", "(../40-figures/")
        ast_pref = f"{sdir}/assets/"
        body = (re.sub(r"\((?:\.\./)+(?:S10|90)-system/assets/", f"(../../../{ast_pref}", re.sub(r"`?!\[[^\]]*\]\(\s*(?:\./|\.\./)*(?:S10|90)-system/assets/([^)\s\"']+\.(?:png|jpe?g|webp|svg|gif|bmp|avif))(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)`?", rf"![[{ast_pref}\1]]", body, flags=re.I)) if is_atlas_slices else body.replace("(./20-assets/", "(../20-assets/")).rstrip()
        s_clean, rch = " ".join(str(s.get("summary") or "").split())[:160], str(s.get("chapter") or "")
        s_md = f"---\ndoc_type: \"source_slice\"\nid: \"{fid}\"\ntitle: {json.dumps(f'{fid} · {rch}', ensure_ascii=False)}\nsource_id: \"{cid}\"\nslice_id: \"{sid}\"\ntoc: \"[[{cid}-TOC]]\"\nslice_index: {i + 1}\nslice_count: {len(sls)}\nchapter: {json.dumps(rch, ensure_ascii=False)}\nlines: \"L{s['first']}-L{s['last']}\"\nfirst_line: {s['first']}\nlast_line: {s['last']}\nline_count: {max(0, int(s['last']) - int(s['first']) + 1)}\nchar_count: {s['chars']}\nbudget_exceeded: {'true' if s.get('budget_exceeded') else 'false'}\nsha16: \"{s['sha16']}\"\nsummary: {json.dumps(s_clean, ensure_ascii=False)}\nprev_slice: \"{f'[[{prev_id}]]' if prev_id else ''}\"\nnext_slice: \"{f'[[{next_id}]]' if next_id else ''}\"\n---\n{nav}\n\n{body}\n"
        written.append(w_sb(f"{fid}.md", s_md))
        pins[fid] = {"sha256": _sha16(s_md.encode("utf-8")), "text_sha16": s["sha16"], "budget_exceeded": bool(s.get("budget_exceeded")), "first": s["first"], "last": s["last"]}
    ev = {"schema": "gewu.slice-evidence/v2", "meta": {"id": cid, "title": str(m_src.get("title") or cid), "body_sha256": idx_obj["edition_sha16"], "source_sha256": str(m_src.get("source_sha256") or "")}, "slice_budget": idx_obj["slice_budget"], "toc_sha256": _sha16(toc_md.encode("utf-8")), "cards": pins, "figure_links": idx_obj.get("figure_links") or {}}
    written.append(w_sb(f"{cid}-evidence.json", json.dumps(ev, ensure_ascii=False, indent=2) + "\n"))
    return written


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Stateless adaptive Markdown slicer writing slices into workbench")
    sub = ap.add_subparsers(dest="cmd", required=True)
    bgt_fls = [("--min-chars", dict(type=int, default=800)), ("--target-chars", dict(type=int, default=2000)), ("--max-chars", dict(type=int, default=4000)), ("--split-level", dict(type=int, default=0))]
    specs = {"build": [("--domain-dir", dict(required=True)), ("--scope", dict(default="default")), ("--id", dict(required=True)), ("--workbench", dict(required=True)), ("--source-file", dict(default="")), *bgt_fls, ("--render-md", dict(action="store_true")), ("--preserve-ids", dict(action="store_true")), ("--allow-boundary-shift", dict(action="store_true"))], "build-batch": [("--domain-dir", dict(required=True)), ("--scope", dict(default="default")), ("--workbench", dict(required=True)), ("--ids", dict(default="")), ("--from-put-result", dict(default="")), ("--batch-manifest", dict(default="")), *bgt_fls, ("--render-md", dict(action="store_true")), ("--preserve-ids", dict(action="store_true")), ("--allow-boundary-shift", dict(action="store_true")), ("--parallel-threshold", dict(type=int, default=2)), ("--max-workers", dict(type=int, default=0)), ("--force", dict(action="store_true")), ("--actor", dict(default=""))], "plan": [("file", {}), ("--id", dict(default="DOC-0001")), *bgt_fls]}
    for cn, fls in specs.items():
        sp = sub.add_parser(cn)
        for fl, kw in fls: sp.add_argument(fl, **kw)
    a = ap.parse_args(argv)
    try:
        if not (50 <= a.min_chars <= a.target_chars <= a.max_chars): raise ValueError("切片预算须满足 50 <= min_chars <= target_chars <= max_chars")
        if a.cmd == "build-batch":
            bdata = run_build_batch(Path(a.domain_dir).resolve(), a.scope, a.workbench, ids_arg=a.ids, from_put_result=a.from_put_result, batch_manifest=a.batch_manifest, min_chars=a.min_chars, target_chars=a.target_chars, max_chars=a.max_chars, split_level=a.split_level, render_md=a.render_md, preserve_ids=a.preserve_ids, allow_boundary_shift=a.allow_boundary_shift, parallel_threshold=a.parallel_threshold, max_workers=a.max_workers, force=a.force, actor=a.actor, helpers={"find_prev": _find_prev_index, "plan": plan_adaptive, "preserve": _preserve_ids, "verify": _verify_slices_integrity, "render": _render_slice_bundle, "figs": linked_figures})
            sys.stdout.write(json.dumps({"ok": True, "pack": "source-slice", "action": a.cmd, "data": bdata}, ensure_ascii=False, indent=2) + "\n")
            return 0
        if a.cmd == "plan":
            raw_p = Path(a.file).read_text("utf-8-sig").replace("\r\n", "\n")
            res = plan_adaptive(raw_p, a.id, a.min_chars, a.target_chars, a.max_chars, a.split_level)
            tot_l, cov_l, tot_c = _verify_slices_integrity(raw_p, res["slices"])
            sys.stdout.write(json.dumps({"ok": True, "pack": "source-slice", "action": a.cmd, "data": {"slice_count": len(res["slices"]), "bundles": res["bundles"], "total_lines": tot_l, "covered_lines": cov_l, "total_chars": tot_c, "total_clauses": sum(int(s.get("clause_count") or 0) for s in res["slices"]), "figure_links": linked_figures(res["slices"]), "truncated": False, "slices": [{k: s[k] for k in ("id", "chapter", "first", "last", "chars", "clause_count", "budget_exceeded", "sha16", "summary")} for s in res["slices"]]}}, ensure_ascii=False, indent=2) + "\n")
            return 0
        dom = Path(a.domain_dir).resolve()
        ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom.parent).resolve()
        sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom, a.scope)
        wdir, exp_lines, src_meta = tool_sdk.resolve_workbench_dir(sroot, a.workbench, sdir), 0, {"id": a.id, "title": a.id}
        if a.source_file:
            raw_s = Path(a.source_file).read_text("utf-8-sig").replace("\r\n", "\n").strip()
            body = (raw_s + "\n") if raw_s else ""
            sha = _sha16(body.encode("utf-8"))
        else:
            if not (items := tool_sdk.query_ro(ws, alias, sc, ids=[a.id])): raise ValueError(f"未找到来源卡片：{a.id}")
            it0 = items[0]
            src_meta, body, sha, exp_lines = dict(it0.get("meta") or it0), str(it0.get("body") or "").replace("\r\n", "\n"), str(it0.get("body_sha256") or ""), int(it0.get("total_lines") or 0)
            if it0.get("body_spilled"): raise ValueError(f"E_SLICE_SOURCE_TRUNCATED: 来源卡片 {a.id} 返回溢写截断正文，拒绝构建残缺切片")
            if sha and (act_sha := _sha16(body.encode("utf-8"))) != sha:
                if _sha16((body + "\n").encode("utf-8")) != sha: raise ValueError(f"E_SLICE_SHA_MISMATCH: 来源卡片 {a.id} 正文摘要与 body_sha256 不一致（got={act_sha}, expected={sha}）")
                body = body + "\n"
        res = plan_adaptive(body, a.id, a.min_chars, a.target_chars, a.max_chars, a.split_level)
        prev_idx = _find_prev_index(sroot, sdir, a.id) if a.preserve_ids else None
        pres = _preserve_ids(a.id, res["slices"], prev_idx) if a.preserve_ids else None
        if pres and pres.get("baseline_found") and not a.allow_boundary_shift:
            old_n, rem_n = len((prev_idx or {}).get("slices") or []), len(pres.get("removed_ids") or [])
            if old_n >= 2 and ((rem_n >= 2 and rem_n * 5 >= old_n * 2) or (pres["preserved"] == 0 and rem_n >= 1 and len(res["slices"]) >= 2)):
                raise ValueError(f"E_SLICE_BOUNDARY_SHIFT: 保号重切导致已有切片边界连锁漂移（old={old_n}, preserved={pres['preserved']}, removed={pres['removed_ids']}），极易引发下游大面积断链雪崩；推荐新建伴生 PRD/REF 增量入账，若确需强制覆盖重切请显式传入 --allow-boundary-shift")
        tot_l, cov_l, tot_c = _verify_slices_integrity(body, res["slices"], expected_lines=exp_lines)
        figs, tot_cl = linked_figures(res["slices"]), sum(int(s.get("clause_count") or 0) for s in res["slices"])
        idx_obj: Dict[str, Any] = {"schema": "gewu.source-slices/v2", "source_id": a.id, "edition_sha16": sha, "total_lines": tot_l, "covered_lines": cov_l, "total_chars": tot_c, "total_clauses": tot_cl, "truncated": False, "slice_budget": {"min_chars": a.min_chars, "target_chars": a.target_chars, "max_chars": a.max_chars, "split_level": a.split_level}, "slice_count": len(res["slices"]), "bundles": res["bundles"], "over_budget_count": sum(1 for s in res["slices"] if s["budget_exceeded"]), "figure_links": figs, **({"tombstones": pres["tombstones"], "id_preservation": {k: v for k, v in pres.items() if k != "tombstones"}} if pres else {}), "slices": res["slices"]}
        mtxt = (dom / "schema/meta.yaml").read_text("utf-8", errors="ignore") if (dom / "schema/meta.yaml").is_file() else ""
        auto_dir = bool(re.search(r"^\s+slices_dir\s*:", mtxt, re.M) and not re.search(r"^\s+slices_index\s*:", mtxt, re.M))
        is_atlas_sl = bool(re.search(r'\b"?ingested"?\b', mtxt)) or ("G03-slices/" in mtxt) or ("21-slices/" in mtxt) or ("G01-文献入库/slices/" in mtxt)
        base_d: Dict[str, Any] = {"source_id": a.id, "edition_sha16": sha, "total_lines": tot_l, "covered_lines": cov_l, "total_chars": tot_c, "total_clauses": tot_cl, "truncated": False, "slice_count": len(res["slices"]), "bundles": res["bundles"], "over_budget_count": idx_obj["over_budget_count"], "figure_links": figs, **({"id_preservation": pres} if pres else {})}
        if a.render_md or auto_dir:
            out_dir, ing_flag = wdir / f"{a.id}-slices", (" --set ingested=true" if is_atlas_sl else "")
            rendered, rel_dir = _render_slice_bundle(sroot, out_dir, a.id, idx_obj, sdir, edir, src_meta, is_atlas_slices=is_atlas_sl), out_dir.relative_to(sroot).as_posix()
            data = {**base_d, "slices_dir": rel_dir, "slices_file": f"{rel_dir}/index.json", "evidence_file": f"{rel_dir}/{a.id}-evidence.json", "rendered_files": rendered, "next_put_command": f"./gewu.command {alias} put --scope \"{sc}\" --id {a.id}{ing_flag} --set slice_count={len(res['slices'])} --attach slices_dir={rel_dir}"}
        else:
            rel_out = tool_sdk.atomic_write_sandbox(sroot, wdir / f"{a.id}-slices.json", json.dumps(idx_obj, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir).relative_to(sroot).as_posix()
            data = {**base_d, "slices_file": rel_out, "next_put_command": f"./gewu.command {alias} put --scope \"{sc}\" --id {a.id} --attach slices_index={rel_out}"}
        sys.stdout.write(json.dumps({"ok": True, "pack": "source-slice", "action": a.cmd, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "pack": "source-slice", "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
