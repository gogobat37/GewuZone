#!/usr/bin/env python3
"""CommonMark block-code classifier, greedy paragraph chunker, clause splitter, figure scanner & summary helper."""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CODE_FENCE_RE = re.compile(r"^(```+|~~~+)")
SENTENCE_RE = re.compile(r".+?(?:[。！？；!?;]+[”’」』）)]*|(?<!\d)\.(?=\s|$)|$)")
TITLE_NUM_RE = re.compile(r"^(?:章节：|\d+(?:\.\d+)*\s*|[一二三四五六七八九十]+[、.]\s*)")
_FIG_REF_RE = re.compile(r"\[\[(?:\./|\.\./)?(?:G04-figures|40-figures)/([^#|\]\n]+)|\]\((?:\./|\.\./)?(?:G04-figures|40-figures)/([^)\s]+)\)")
_AST_REF_RE = re.compile(r"(?:\]\((?:\./|\.\./)*(?:(?:20-library/)?20-assets|(?:S10|90)-system/assets)/(?:[^/\s\"')]+/)?([^)\s\"']+)|!\[\[(?:\./|\.\./)*(?:S10|90)-system/assets/(?:[^/\]|#\n]+/)?([^\]|#\n]+))")


def code_line_mask(text: str) -> List[bool]:
    mask: List[bool] = []; fence: Optional[Tuple[str, int]] = None
    fence_base = fence_quote = quote_depth = 0; indented = paragraph = False; list_indents: List[int] = []; after_blank = True
    lines = text.splitlines(keepends=True)
    for original in lines:
        line = original.expandtabs(4).rstrip("\r\n")
        if fence is not None:
            content, in_c = line, True
            for _ in range(fence_quote):
                c = re.match(r"^ {0,3}> ?", content)
                if not c: in_c = False; break
                content = content[c.end():]
            if in_c and (not content.strip() or len(content) - len(content.lstrip(" ")) >= fence_base):
                rel, (ch, ln) = content[fence_base:], fence; mask.append(True)
                if re.match(r"^ {0,3}" + re.escape(ch) + "{" + str(ln) + r",}[ \t]*$", rel): fence, paragraph = None, False
                after_blank = not content.strip(); continue
            fence, paragraph = None, False
        depth = 0
        while q := re.match(r"^ {0,3}> ?", line): depth += 1; line = line[q.end():]
        if depth != quote_depth: fence, indented, paragraph, list_indents, after_blank, quote_depth = None, False, False, [], True, depth
        blank, indent = not line.strip(), len(line) - len(line.lstrip(" "))
        if not blank:
            while list_indents and indent < list_indents[-1]:
                if not after_blank and paragraph and indent < list_indents[0]: break
                list_indents.pop()
        base = list_indents[-1] if list_indents and indent >= list_indents[-1] else 0; rel = line[base:]
        mk = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", rel)
        if mk and (mk.group(1)[0] != "`" or "`" not in mk.group(2)):
            fence, fence_base, fence_quote, indented, paragraph, after_blank = (mk.group(1)[0], len(mk.group(1))), base, depth, False, False, False
            mask.append(True); continue
        if indented and not blank and len(rel) - len(rel.lstrip(" ")) < 4: indented = False
        lm = re.match(r"^( {0,3})(?:[-+*]|[0-9]{1,9}[.)])([ ]+|$)(.*)$", rel)
        if lm and not indented:
            pad, cs = len(lm.group(2)), lm.start(3)
            nb = base + (cs - (pad - 1) if pad > 4 else cs); list_indents.append(nb); rel = line[nb:]; paragraph = indented = False
            mk = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", rel)
            if mk and (mk.group(1)[0] != "`" or "`" not in mk.group(2)):
                fence, fence_base, fence_quote, after_blank = (mk.group(1)[0], len(mk.group(1))), nb, depth, False
                mask.append(True); continue
        if blank: mask.append(False); paragraph, after_blank = False, True; continue
        if len(rel) - len(rel.lstrip(" ")) >= 4 and (indented or not paragraph):
            if indented:
                j = len(mask) - 1
                while j >= 0 and not lines[j].strip(): mask[j] = True; j -= 1
            mask.append(True); indented, after_blank = True, False; continue
        indented = False; mask.append(False)
        paragraph = not bool(re.match(r"^ {0,3}(?:#{1,6}(?:\s|$)|(?:-{3,}|_{3,}|\*{3,})\s*$|(?:=+|-+)\s*$)", rel)); after_blank = False
    return mask


def scan_code_fence_intervals(lines: List[str]) -> List[Tuple[int, int]]:
    ivs: List[Tuple[int, int]] = []; start: Optional[int] = None
    for idx, prot in enumerate(code_line_mask("".join(lines))):
        if prot and start is None: start = idx
        elif not prot and start is not None: ivs.append((start, idx - 1)); start = None
    if start is not None: ivs.append((start, len(lines) - 1))
    return ivs


def get_code_interval_for_line(idx: int, intervals: List[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    return next(((s, e) for s, e in intervals if s <= idx <= e), None)


def extract_paragraphs(lines: List[str], line_range: Tuple[int, int], intervals: List[Tuple[int, int]]) -> List[Dict[str, Any]]:
    s_idx, e_idx = line_range; paras: List[Dict[str, Any]] = []; cs: Optional[int] = None; ce: Optional[int] = None; hc = False; i = s_idx
    while i < e_idx:
        if ci := get_code_interval_for_line(i, intervals):
            cs, hc, ce = (i if cs is None else cs), True, min(ci[1] + 1, e_idx); i = ce; continue
        if not lines[i].strip():
            if cs is not None and (txt := "".join(lines[cs:i]).strip("\r\n")): paras.append({"start": cs, "end": i, "text": txt, "chars": len(txt), "has_code": hc})
            cs, hc = None, False; i += 1
        else: cs = i if cs is None else cs; i += 1; ce = i
    if cs is not None and ce is not None and (txt := "".join(lines[cs:ce]).strip("\r\n")): paras.append({"start": cs, "end": ce, "text": txt, "chars": len(txt), "has_code": hc})
    return paras


def chunk_paragraphs(paras: List[Dict[str, Any]], min_c: int = 800, target_c: int = 2000, max_c: int = 4000) -> List[Dict[str, Any]]:
    if not paras: return []
    chunks: List[Dict[str, Any]] = []; cur = [paras[0]]; cc = paras[0]["chars"]
    for p in paras[1:]:
        if cc <= min_c or (cc < target_c and cc + p["chars"] <= max_c): cur.append(p); cc += p["chars"]
        else: chunks.append({"start": cur[0]["start"], "end": cur[-1]["end"], "chars": cc, "has_code": any(x["has_code"] for x in cur)}); cur, cc = [p], p["chars"]
    chunks.append({"start": cur[0]["start"], "end": cur[-1]["end"], "chars": cc, "has_code": any(x["has_code"] for x in cur)})
    while len(chunks) >= 2 and chunks[-1]["chars"] <= min_c and chunks[-2]["chars"] + chunks[-1]["chars"] <= max_c:
        tail = chunks.pop(); chunks[-1]["end"] = tail["end"]; chunks[-1]["chars"] += tail["chars"]; chunks[-1]["has_code"] = chunks[-1]["has_code"] or tail["has_code"]
    return chunks


def extract_title_from_text(lines: List[str], start_line: int, end_line: int, fallback: str = "正文片段") -> str:
    for idx in range(start_line, end_line):
        ln = lines[idx].strip()
        if not ln or CODE_FENCE_RE.match(ln): continue
        if cleaned := re.sub(r"^[>\-\*\+\d\.\s#`]+", "", ln).strip():
            if len(cand := re.sub(r"\s+", "_", re.sub(r"""[\\/*?:"<>|#`\[\]',{}%]""", "", re.split(r"[。！？；\n]", cleaned)[0].strip() or cleaned).strip())[:30]) >= 2: return cand
    return fallback


def generate_summary(display_title: str, text: str, subs: Optional[List[str]] = None, max_c: int = 80) -> str:
    paras: List[str] = []; in_c = False
    for ln in text.strip().splitlines():
        s = ln.strip()
        if s.startswith(("```", "~~~")): in_c = not in_c; continue
        if in_c or not s or s.startswith(("#", "|", "---", "![", "> 导航：", "导航：", "> 导读说明：")): continue
        if s.startswith(">"): s = re.sub(r"^>\s*(\[![\w-]+\])?\s*", "", s).strip()
        c = re.sub(r"[*_`~]", "", re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", re.sub(r"\[\[([^|\]]+)(?:\|[^\]]+)?\]\]", r"\1", re.sub(r"^(?:[-*+]|\d+[.)、])\s*", "", s)))).strip()
        if len(c) >= 6 and "http" not in c and "www." not in c and "...." not in c:
            paras.append(c)
            if len("".join(paras)) >= 120: break
    lead = ""
    if paras and (pts := [p.strip() for p in re.split(r"[。！？!?；;\n]", " ".join(paras)) if p.strip()]):
        cand = f"{pts[0]}，{pts[1]}" if (len(pts[0]) < 15 and len(pts) > 1 and len(pts[0]) + len(pts[1]) <= max_c) else pts[0]
        if 10 <= len(cand) <= max_c and not cand.startswith(("表", "图")): lead = cand if cand.endswith(("。", "…")) else cand + "。"
    if subs and (cl_s := [x for x in dict.fromkeys(re.sub(r"（[^）]+）|\([^\)]+\)", "", TITLE_NUM_RE.sub("", t)).strip() for t in subs) if x]):
        ss = "、".join(cl_s[:4]) + (f" 等 {len(cl_s)} 个小节" if len(cl_s) > 4 else "")
        return f"涵盖{ss}。{lead}" if (lead and len(f"涵盖{ss}。{lead}") <= max_c) else f"涵盖{ss}等相关规范与说明。"
    return lead or f"{TITLE_NUM_RE.sub('', display_title).strip() or display_title}相关规范与正文说明。"


def split_clauses(s: Dict[str, Any], full_id: str = "") -> List[Dict[str, Any]]:
    raw_txt, base, sid = str(s.get("text") or ""), int(s.get("first") or 1), full_id or str(s.get("full_id") or s.get("id") or "")
    lines, mask, out = raw_txt.splitlines(), code_line_mask(raw_txt), []
    for off, (raw, ic) in enumerate(zip(lines, mask)):
        st, lno = raw.strip(), base + off
        if ic or not st or st.startswith("---") or re.fullmatch(r"\|[\s:|-]+\|", st): continue
        parts = [raw] if (st.startswith("|") and st.endswith("|") and st.count("|") >= 2) else SENTENCE_RE.findall(raw)
        out.extend({"clause": f"{sid}:L{lno}:{j}", "slice": sid, "line": lno, "sentence_index": j, "quote": q} for j, q in enumerate((v.strip() for v in parts if v.strip()), 1))
    return out


def linked_figures(slices: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    figs: Dict[str, List[str]] = {}
    for s in slices:
        txt = str(s.get("text") or ""); sid = str(s.get("full_id") or s.get("id") or "")
        if "G04-figures/" not in txt and "40-figures/" not in txt and "20-assets/" not in txt and "S10-system/assets/" not in txt and "90-system/assets/" not in txt: continue
        for ln, ic in zip(txt.splitlines(), code_line_mask(txt)):
            if ic: continue
            for m in _FIG_REF_RE.finditer(ln):
                if fid := Path((m.group(1) or m.group(2) or "").strip()).stem:
                    if sid not in figs.setdefault(fid, []): figs[fid].append(sid)
            for m in _AST_REF_RE.finditer(ln):
                if aid := Path((m.group(1) or m.group(2) or "").strip()).name:
                    if sid not in figs.setdefault(f"asset:{aid}", []): figs[f"asset:{aid}"].append(sid)
    return figs


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="CommonMark block-code classifier & greedy paragraph chunker helper")
    ap.add_argument("file"); ap.add_argument("--min-chars", type=int, default=800); ap.add_argument("--target-chars", type=int, default=2000); ap.add_argument("--max-chars", type=int, default=4000)
    a = ap.parse_args(argv); lns = Path(a.file).read_text("utf-8-sig").replace("\r\n", "\n").splitlines(keepends=True)
    ivs = scan_code_fence_intervals(lns); paras = extract_paragraphs(lns, (0, len(lns)), ivs)
    sys.stdout.write(json.dumps({"ok": True, "data": {"lines": len(lns), "code_intervals": ivs, "paragraphs": len(paras), "chunks": len(chunk_paragraphs(paras, a.min_chars, a.target_chars, a.max_chars))}}, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__": raise SystemExit(main())
