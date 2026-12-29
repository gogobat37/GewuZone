#!/usr/bin/env python3
"""PDF layout analyzer: paragraph reflow, table stitching, header/footer stripping & inline figure extraction into workbench."""
from __future__ import annotations
import argparse, collections, hashlib, json, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

for _d in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3] / "tool-catalog", Path(__file__).resolve().parents[3] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk

_sha16, _is_cjk, _hf_key = (lambda b: hashlib.sha256(b).hexdigest()[:16]), (lambda c: "\u4e00" <= c <= "\u9fff"), (lambda txt: re.sub(r"\d+", "#", re.sub(r"\s+", "", txt)))
_BULLET_RE = re.compile(r"^(?:[•·▪●◦‣⁃\uf0b7\uf0a7\uf076\uf0d8]|(?:\d{1,2}|[a-zA-Z])[.)]|[-*+]\s)\s*(.*)$")
_BARE_BULLET_RE = re.compile(r"^(?:[•·▪●◦‣⁃\uf0b7\uf0a7\uf076\uf0d8]|(?:\d{1,2}|[a-zA-Z])[.)])$")
_NUM_HEAD_RE = re.compile(r"^(?:(\d+(?:\.\d+){0,4})\.?|第[一二三四五六七八九十百\d]+[章节篇部]|[一二三四五六七八九十]+[、.])\s+\S")
_SEC_KW_RE = re.compile(r"^(?:ABSTRACT|INTRODUCTION|BACKGROUND|METHODS?|METHODOLOGY|RESULTS?|DISCUSSION|CONCLUSIONS?|REFERENCES|APPENDIX|摘\s*要|引\s*言|总\s*结|结\s*论|参考文献)$", re.I)
_MATH_HEAD_RE, _SENT_END = re.compile(r"[=α-ωΑ-Ω∑∏∈∉≤≥≈≠∀∃→↦∣]"), (".", "!", "?", ":", ";", "。", "！", "？", "：", "；", "”", '"', ")")
_FORBIDDEN_VOL_SEG_RE = re.compile(r"(?:^|/)(?:00-index|(?:10|20|30|40|50|70|80)-[A-Za-z0-9_-]+|90-system/(?:state|fixtures|assets|decisions|reports|archives|attachments|slices))(?:/|$)")
_is_mono_line = lambda ln: (lambda ts: bool(ts and sum(n for m, n in ts if m) * 2 >= sum(n for _, n in ts)))([(bool((int(s.get("flags", 0)) & 8) or any(k in str(s.get("font", "")).lower() for k in ("mono", "cour", "consolas", "menlo"))), len(st)) for s in ln.get("spans", []) if (st := s.get("text", "").strip())])


def _assert_safe_out(out_dir: Path) -> None:
    tool_sdk.assert_writable()
    if _FORBIDDEN_VOL_SEG_RE.search(out_dir.as_posix()): raise ValueError("E_DIRECT_VOLUME_WRITE_FORBIDDEN: PDF 提取仅允许写入临时工作台目录")


def _join_text(a: str, b: str) -> str:
    a, b = a.rstrip(), b.lstrip()
    if not a or not b: return a or b
    if a.endswith("-") and len(a) >= 2 and a[-2].isalpha() and b[0].islower(): return a[:-1] + b
    return a + b if (_is_cjk(a[-1]) or _is_cjk(b[0]) or a[-1] in ("“", "（", "(", "「", "《", "/")) else f"{a} {b}"


def _repeat_headers(doc: Any) -> Set[Tuple[str, int, str]]:
    if len(doc) < 4: return set()
    need, cnts = max(4, int(len(doc) * 0.4)), {}
    for pno, pg in enumerate(doc):
        ph = pg.rect.height
        for b in (x for x in pg.get_text("dict").get("blocks", []) if x.get("type") == 0 and x.get("lines")):
            y0, y1 = b["bbox"][1], b["bbox"][3]; reg = "T" if y0 < ph * 0.16 else ("B" if y1 > ph * 0.86 else "")
            if reg and (txt := _hf_key("".join(s.get("text", "") for l in b["lines"] for s in l.get("spans", [])))): cnts.setdefault((txt, round(y0 / 12.0), reg), set()).add(pno)
    return {k for k, ps in cnts.items() if len(ps) >= need}


def _md_table(rows: List[List[Any]]) -> str:
    if not (clean := [r for r in ([re.sub(r"\s+", " ", str(c or "")).replace("|", "\\|").strip() for c in r] for r in rows) if any(r)]): return ""
    w = max(len(r) for r in clean); pad = [r + [""] * (w - len(r)) for r in clean]
    for ci in range(min(2, w)):
        last = ""
        for r in pad[1:]:
            if r[ci]: last = r[ci]
            elif last: r[ci] = last
    return "\n".join(["| " + " | ".join(pad[0]) + " |", "| " + " | ".join([":---"] * w) + " |", *("| " + " | ".join(r) + " |" for r in pad[1:])])


def _extract_tables(doc: Any) -> Tuple[Dict[int, List[Tuple[float, float, str]]], Dict[int, List[Tuple[float, float, float, float]]]]:
    raw_t: Dict[int, List[Dict[str, Any]]] = {}; out: Dict[int, List[Tuple[float, float, str]]] = {}; boxes: Dict[int, List[Tuple[float, float, float, float]]] = {}
    for pi, pg in enumerate(doc):
        raw_t[pi], boxes[pi] = [], []
        try:
            for t in pg.find_tables().tables: raw_t[pi].append({"bbox": t.bbox, "cols": t.col_count, "rows": [list(r) for r in t.extract()]}); boxes[pi].append(t.bbox)
        except Exception: pass
    skip: Set[Tuple[int, int]] = set()
    for pi in range(len(doc)):
        out[pi] = []
        for ti, info in enumerate(raw_t[pi]):
            if (pi, ti) in skip: continue
            rows = list(info["rows"])
            if pi + 1 < len(doc) and info["bbox"][3] > doc[pi].rect.height - 110 and raw_t.get(pi + 1):
                nxt = raw_t[pi + 1][0]
                if nxt["bbox"][1] < 110 and nxt["cols"] == info["cols"] and nxt["rows"]:
                    rows.extend(nxt["rows"][1:] if nxt["rows"][0] == rows[0] else nxt["rows"]); skip.add((pi + 1, 0))
            if (tbl_md := _md_table(rows)): out[pi].append((info["bbox"][1], info["bbox"][0], tbl_md))
    return out, boxes


def _extract_page_images(doc: Any, page: Any, pno: int, wb_out: Path, seen_hashes: Dict[str, str], assets: List[Dict[str, str]]) -> List[Tuple[float, float, str]]:
    import fitz  # type: ignore[import-not-found]
    elems: List[Tuple[float, float, str]] = []; seen_xrefs: Set[int] = set(); page_seen_h: Set[str] = set(); page_boxes: List[Any] = []
    for im in page.get_images(full=True):
        if (xref := int(im[0])) in seen_xrefs: continue
        seen_xrefs.add(xref); rects = [c for r in (page.get_image_rects(xref) or []) for c in [r & page.rect] if not c.is_empty and c.width >= 48 and c.height >= 48]
        if not rects: continue
        rect = max(rects, key=lambda r: r.width * r.height)
        if any(((rect & ob).get_area() / max(1.0, min(rect.get_area(), ob.get_area()))) > 0.75 for ob in page_boxes): continue
        try: pix = page.get_pixmap(clip=rect, dpi=180); pix = fitz.Pixmap(fitz.csRGB, pix) if pix.alpha else pix; raw_b, ext, pw_px, ph_px = pix.tobytes("png"), "png", pix.width, pix.height
        except Exception: ex = doc.extract_image(xref); raw_b, ext, pw_px, ph_px = ex.get("image", b""), str(ex.get("ext") or "png").lower(), int(ex.get("width") or 0), int(ex.get("height") or 0)
        if not raw_b or len(raw_b) < 2048 or (pw_px and pw_px < 120) or (ph_px and ph_px < 120) or (s := _sha16(raw_b)) in page_seen_h: continue
        page_seen_h.add(s); page_boxes.append(rect); fn = seen_hashes.get(s) or f"{s}.{ext}"
        if s not in seen_hashes: (wb_out / fn).write_bytes(raw_b); os.chmod(wb_out / fn, 0o644); seen_hashes[s] = fn; assets.append({"file": fn, "sha256": s, "page": str(pno)})
        elems.append((float(rect.y0), float(rect.x0), f"![Figure p{pno}]({fn})"))
    return elems


def _heading_level(txt: str, sz: float, bold: bool, body_sz: float, toc_map: Dict[Tuple[str, int], int], pno: int) -> int:
    if (re.sub(r"\s+", " ", txt).strip().casefold(), pno) in toc_map: return max(1, min(6, toc_map[(re.sub(r"\s+", " ", txt).strip().casefold(), pno)]))
    if len(txt) > 90 or txt.endswith(("。", "；", "，", ",", ";")) or _MATH_HEAD_RE.search(txt): return 0
    if _SEC_KW_RE.match(txt.strip()): return 2
    if (m := _NUM_HEAD_RE.match(txt)) and (bold or sz >= body_sz + 0.4 or txt.isupper()): return min(6, (m.group(1).count(".") if m.group(1) else 0) + 2)
    return (1 if sz >= body_sz + 5.5 else 2) if sz >= body_sz + 3.0 else (3 if (sz >= body_sz + 1.3 and bold) else 0)


def extract_pdf(src: Path, wb_out: Path) -> Tuple[str, List[Dict[str, str]], str]:
    _assert_safe_out(wb_out)
    try: import fitz  # type: ignore[import-not-found]
    except ImportError as exc: raise ValueError("解析 PDF 需要安装 pymupdf（pip install pymupdf）") from exc
    doc = fitz.open(str(src)); wb_out.mkdir(parents=True, exist_ok=True)
    sizes = collections.Counter(round(s.get("size", 11.0), 1) for p in doc for b in p.get_text("dict").get("blocks", []) if b.get("type") == 0 for l in b.get("lines", []) for s in l.get("spans", []) if s.get("text", "").strip())
    body_sz, toc_map = (sizes.most_common(1)[0][0] if sizes else 11.0), {(re.sub(r"\s+", " ", str(t)).strip().casefold(), int(tp)): int(lv) for lv, t, tp in (doc.get_toc() or []) if str(t).strip()}
    hf_set, (tbl_map, tbl_boxes) = _repeat_headers(doc), _extract_tables(doc)
    assets: List[Dict[str, str]] = []; seen_h: Dict[str, str] = {}; stream: List[Tuple[str, Any]] = []; cover_best = (0.0, "")
    for pi, pg in enumerate(doc):
        pno, ph, pw = pi + 1, float(pg.rect.height), float(pg.rect.width)
        items: List[Tuple[float, float, str, Any]] = [(y, x, "md", t) for y, x, t in tbl_map.get(pi, [])] + [(y, x, "md", im_md) for y, x, im_md in _extract_page_images(doc, pg, pno, wb_out, seen_h, assets)]
        for b in pg.get_text("dict").get("blocks", []):
            if b.get("type") != 0 or not b.get("lines"): continue
            bx0, by0, bx1, by1 = b["bbox"]; cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
            if any(tb[0] <= cx <= tb[2] and tb[1] <= cy <= tb[3] for tb in tbl_boxes.get(pi, [])): continue
            btxt = "".join(s.get("text", "") for l in b["lines"] for s in l.get("spans", [])).strip()
            if not btxt or ((by0 < 56 or by1 > ph - 58) and re.fullmatch(r"(?:[-—~]\s*)?\d{1,4}(?:\s*[-—~])?|第\s*\d+\s*页|Page\s+\d+", btxt, re.I)): continue
            reg = "T" if by0 < ph * 0.16 else ("B" if by1 > ph * 0.86 else "")
            if reg and (_hf_key(btxt), round(by0 / 12.0), reg) in hf_set: continue
            runs: List[Tuple[bool, List[Dict[str, Any]]]] = []
            for ln in b["lines"]:
                if not any(s.get("text", "").strip() for s in ln.get("spans", [])): continue
                ism = _is_mono_line(ln); (runs[-1][1].append(ln) if (runs and runs[-1][0] == ism) else runs.append((ism, [ln])))
            for ism, rlns in runs:
                ry0, rx0 = float(rlns[0]["bbox"][1]), float(rlns[0]["bbox"][0])
                if ism:
                    if (code_s := "\n".join("".join(s.get("text", "") for s in l.get("spans", [])).rstrip() for l in rlns).strip()): items.append((ry0, rx0, "code", code_s))
                else:
                    sp0 = next((s for l in rlns for s in l.get("spans", []) if s.get("text", "").strip()), {}); fn, flg, sz = str(sp0.get("font", "")).lower(), int(sp0.get("flags", 0)), float(sp0.get("size", body_sz)); bold = bool(flg & 16) or "bold" in fn or "black" in fn
                    lrows = [r for r in ((l["bbox"], "".join(s.get("text", "") for s in l.get("spans", [])).strip(), sz, bold) for l in rlns) if r[1]]; rtxt = " ".join(r[1] for r in lrows)
                    if pno <= 3 and sz > cover_best[0] and sz >= body_sz + 1.5 and 4 <= len(rtxt) <= 140: cover_best = (sz, re.sub(r"\s+", " ", rtxt).strip())
                    items.append((ry0, rx0, "md", f"{'#' * max(2, hlv)} {rtxt}") if (len(lrows) <= 3 and (hlv := _heading_level(rtxt, sz, bold, body_sz, toc_map, pno))) else (ry0, rx0, "lines", (pw, lrows)))
        stream.extend((kind, payload) for _, _, kind, payload in sorted(items, key=lambda x: (x[0], x[1])))
    meta_ttl = str((doc.metadata or {}).get("title") or "").strip(); doc.close()
    doc_title = (cover_best[1] or src.stem) if (len(meta_ttl) < 5 or meta_ttl.lower().startswith(("untitled", "microsoft word", "powerpoint", "slide "))) else meta_ttl
    blocks: List[str] = [f"# {doc_title}"]; cur_p = cur_kind = ""; prev_box: Optional[Tuple[float, float, float, float]] = None; col_x0, pend_bullet, last_code = 72.0, False, False
    def _flush() -> None:
        nonlocal cur_p, cur_kind
        if cur_p.strip(): blocks.append(f"- {cur_p.strip()}" if cur_kind == "li" else cur_p.strip())
        cur_p = cur_kind = ""
    for kind, payload in stream:
        if kind == "code":
            _flush(); pend_bullet = False; prev_box = None
            if last_code and blocks and blocks[-1].startswith("```text\n"): blocks[-1] = f"{blocks[-1][:-4]}\n{payload}\n```"
            else: blocks.append(f"```text\n{payload}\n```")
            last_code = True; continue
        last_code = False
        if kind == "md": _flush(); pend_bullet = False; blocks.append(str(payload)); prev_box = None; continue
        pw, lrows = payload; col_x0 = min([col_x0, *(r[0][0] for r in lrows if r[0][0] > 20)])
        for lbox, ltxt, lsz, _ in lrows:
            if _BARE_BULLET_RE.match(ltxt): _flush(); pend_bullet = True; prev_box = lbox; continue
            if pend_bullet or _BULLET_RE.match(ltxt): _flush(); bm2 = _BULLET_RE.match(ltxt); cur_kind, cur_p, pend_bullet, prev_box = "li", (bm2.group(1).strip() if bm2 else ltxt), False, lbox; continue
            if cur_p and prev_box is not None:
                lh, dy = max(8.0, prev_box[3] - prev_box[1]), lbox[1] - prev_box[3]
                if (dy >= -40.0 and dy > lh * 0.85) or ((lbox[0] - col_x0) >= max(14.0, lsz * 1.25) and (lbox[0] - prev_box[0]) >= lsz * 0.8) or (prev_box[2] < (pw - col_x0) * 0.76 and cur_p.rstrip().endswith(_SENT_END)): _flush(); cur_kind, cur_p = "p", ltxt
                else: cur_p = _join_text(cur_p, ltxt)
            else: cur_kind, cur_p = "p", ltxt
            prev_box = lbox
    _flush(); return "\n\n".join(blocks).strip() + "\n", assets, doc_title


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Reflow PDF paragraphs and extract inline figures into workbench dir"); ap.add_argument("pdf"); ap.add_argument("-o", "--out-dir", required=True)
    a = ap.parse_args(argv); wb_out = Path(a.out_dir); _assert_safe_out(wb_out); md, assets, ttl = extract_pdf(Path(a.pdf), wb_out)
    (wb_out / "extracted.md").write_text(md, "utf-8"); sys.stdout.write(json.dumps({"ok": True, "pack": "fmt-convert", "helper": "fmt_pdf", "title": ttl, "assets": assets, "chars": len(md)}, ensure_ascii=False) + "\n"); return 0


if __name__ == "__main__": raise SystemExit(main())
