#!/usr/bin/env python3
"""Read-only gate probe: pure-text partition enforcement, research-style formatting, natural wikilink aliases, slice provenance, MOC closure & --draft-file precheck."""
from __future__ import annotations
import argparse, csv, json, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

COLD_STS, TEXT_PARTS, TEXT_EXTS = {"superseded", "offline", "retired", "declined"}, {"G02-source", "G04-atoms", "G05-moc", "G06-artifacts"}, {".md", ".json", ".canvas"}
PRUNE_DIRS, ALLOWED_COMMENTS = {"G01-dropzone", "S10-system", "M01-decision", "_shadows", "_rehearsals"}, ("gewu:auto:", "forge:", "/forge:", "atlas:moc-index:", "research:moc-index:")
FENCE_RE, HEADING_RE, INLINE_CODE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$"), re.compile(r"^(#{1,6})\s+(.+?)\s*$"), re.compile(r"(`+)(?!`)(?:(?!\1).)+?(?<!`)\1")
RAW_HTML_RE, COMMENT_RE, WIKILINK_RE = re.compile(r"</?(?:br|div|span|font|center|script|table|tr|td|th)\b[^>]*>", re.I), re.compile(r"<!--(.*?)-->", re.S), re.compile(r"(!?)\[\[([^\]\n]+)\]\]")
BOLD_SPAN_RE, CLAUSE_PUNCT_RE = re.compile(r"(?:\*\*|~~)([^*\n~]+)(?:\*\*|~~)"), re.compile(r"[，。、；：！？]")
LEG_ASSETS_RE = re.compile(r"\]\(\s*(?:\.\./|\./)*(?:20-assets|90-system/assets)/[^)\s\"'`]+")
QUANTIFIER_RE = re.compile(r"(?:[三四五六七八九十百]大(?:核心|支柱|抓手|赋能|底座|矩阵|引擎|法则|铁律)|五步走|八大核心|三大原则|四大支柱)")
ANTI_AI_RE = re.compile(r"(?:不是[^，。\n]{1,20}而是|与其说[^，。\n]{1,20}不如说|底层逻辑|深度赋能|体验丝滑|丝滑体验|合理展示|酌情处理|综上所述|总而言之|非常荣幸|未来可期)")
HOST_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders)/[^\s\"'<>|]+|(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\s\"'<>|]+")
SLICE_MD_IMG_RE = re.compile(r"(?<!`)!\[[^\]]*\]\(\s*(?:\./|\.\./)*S10-system/assets/[^)\s\"']+\.(?:png|jpe?g|webp|svg|gif|bmp|avif)\b", re.I)
CARD_ID_PREFIX_RE, RAW_ID_ONLY_RE = re.compile(r"^((?:PRJ|INQ|SRC|ATM|MOC|FIG|ART)-(?:[0-9]{4,}|[0-9a-f]{6,12}))\b"), re.compile(r"^(?:PRJ|INQ|SRC|ATM|MOC|FIG|ART)-(?:[0-9]{4,}|[0-9a-f]{6,12})(?:[#-][A-Za-z0-9_:-]+)?$")
WRAP_PAIRS, PAIR_CHARS = {("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ("（", "）")}, (("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ("（", "）"), ("《", "》"))


def _bad_bold(inner: str) -> str:
    if not inner:
        return ""
    if CLAUSE_PUNCT_RE.match(inner[:1]) or CLAUSE_PUNCT_RE.match(inner[-1:]) or (inner[0], inner[-1]) in WRAP_PAIRS or inner[0] in "”’」』）》" or inner[-1] in "“‘「『（《":
        return "加粗/删除线内侧紧贴全角标点（须标点外置）"
    if any(inner.count(op) != inner.count(cl) for op, cl in PAIR_CHARS):
        return "加粗/删除线内含未闭合全角括号或引号"
    return "加粗跨度内含超过 2 个全角句读标点" if len(CLAUSE_PUNCT_RE.findall(inner)) > 2 else ""


def _parse_card(fp: Path, *, allow_headless: bool = False, dflt_type: str = "artifact", dflt_fw: str = "general_research") -> Optional[Tuple[Dict[str, Any], List[str], str]]:
    raw = fp.read_text("utf-8", errors="replace").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return ({"id": fp.stem, "object_type": dflt_type, "report_framework": dflt_fw}, [], raw.strip()) if allow_headless else None
    ei = raw.find("\n---\n", 4)
    fm_lines, meta, ck = raw[4:ei].splitlines(), {}, ""
    for ln in fm_lines:
        st = ln.strip()
        if not st or st.startswith("#"):
            continue
        if ck and re.match(r"^\s*-\s+", ln):
            meta.setdefault(ck, []).append(st[2:].strip().strip("\"'"))
        elif ":" in st:
            k, v = (x.strip() for x in st.split(":", 1))
            ck = k if not v else ""
            meta[k] = [] if not v else ([x.strip().strip("\"'") for x in next(csv.reader([v[1:-1].strip()], skipinitialspace=True), []) if x.strip().strip("\"'")] if (v.startswith("[") and v.endswith("]") and v[1:-1].strip()) else ([] if v == "[]" else v.strip("\"'")))
        else:
            ck = ""
    if allow_headless:
        for fk, fv in (("id", fp.stem), ("object_type", dflt_type), ("report_framework", dflt_fw)):
            meta.setdefault(fk, fv)
    return (meta, fm_lines, raw[ei + 5 :].split("<!-- gewu:auto:start -->", 1)[0].strip()) if meta.get("id") else None


def _check_card(cid: str, otype: str, meta: Dict[str, Any], fm_lines: List[str], body: str, cold_ids: Dict[str, str]) -> List[str]:
    is_adopted, sup_old = (otype == "artifact" and str(meta.get("report_framework") or "") == "adopted_note"), str(meta.get("supersedes") or "")
    errs = [f"{cid}: YAML 头部检出宿主机绝对物理路径"] if any(HOST_PATH_RE.search(fl) for fl in fm_lines) else []
    fence, channels, prev_lvl, non_fence, in_moc_idx, in_ref_sec = None, set(), 0, [], False, False
    for idx, line in enumerate(body.splitlines(), 1):
        if any(k in line for k in ("forge:moc-index", "atlas:moc-index:", "research:moc-index:")):
            in_moc_idx = not any(k in line for k in ("/forge:moc-index", ":end"))
            continue
        if mf := FENCE_RE.match(re.sub(r"^(?: {0,3}>\s?)+", "", line)):
            mk, tail = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence)
            continue
        if fence is not None:
            errs.extend([f"{cid} L{idx}: 代码围栏内检出宿主机绝对物理路径"] if HOST_PATH_RE.search(line) else [])
            continue
        if (hm := HEADING_RE.match(line)) and not is_adopted:
            lvl, htxt = len(hm.group(1)), hm.group(2).strip()
            in_ref_sec = ("参考来源" in htxt) if lvl <= 2 else in_ref_sec
            errs.extend(([f"{cid} L{idx}: 标题跨级跳跃（H{prev_lvl} -> H{lvl}）"] if (prev_lvl and lvl > prev_lvl + 1) else []) + ([f"{cid} L{idx}: 标题行末禁止带标点符号"] if (htxt and htxt[-1] in "。，：；！") else []))
            prev_lvl = lvl
            channels.update((["west"] if re.match(r"^\d+(\.\d+)*[\s.、]", htxt) else []) + (["cn"] if re.match(r"^[一二三四五六七八九十]+[、.]|^（[一二三四五六七八九十]+）", htxt) else []))
        scrub, is_quote = INLINE_CODE_RE.sub("`code`", line), line.lstrip().startswith(">")
        non_fence.append(scrub)
        errs.extend(([f"{cid} L{idx}: 正文检出宿主机绝对物理路径"] if HOST_PATH_RE.search(line) else []) + ([f"{cid} L{idx}: 禁止引用旧附件目录，附件图片须置于 S10-system/assets/{{id}}/"] if LEG_ASSETS_RE.search(scrub) else []))
        if not is_adopted:
            errs.extend(([f"{cid} L{idx}: Tier 2 卡片禁止使用内联 HTML 标签"] if (otype != "artifact" and RAW_HTML_RE.search(scrub)) else []) + ([f"{cid} L{idx}: 正文引用双链禁止外包反引号"] if re.search(r"`\[\[[A-Z][A-Z0-9]*-(?:\d{3,}|[0-9a-f]{6,12})[^`]*\]\]`", line) else []) + [f"{cid} L{idx}: {be}" for mb in BOLD_SPAN_RE.finditer(scrub) if (be := _bad_bold(mb.group(1)))] + ([f"{cid} L{idx}: 检出数词修辞定语（须遵循 research-style 去套话）"] if (not is_quote and QUANTIFIER_RE.search(scrub)) else []) + ([f"{cid} L{idx}: 检出机械套话或二元对立句式"] if (not is_quote and ANTI_AI_RE.search(scrub)) else []))
        for wm in (m for m in WIKILINK_RE.finditer(scrub) if m.group(1) != "!"):
            tgt, sep, alias = wm.group(2).replace("\\|", "|").partition("|")
            tok, _, frag = (x.strip() for x in tgt.strip().partition("#"))
            m_id = CARD_ID_PREFIX_RE.match(tok)
            tcid = cold_ids.get(tok) or (m_id.group(1) if (m_id and m_id.group(1) in cold_ids) else "")
            errs.extend(([f"{cid} L{idx}: 在线卡片禁止引用已冷冻卡或 M02-workbench 未收编草稿 {tcid}"] if (tcid and tcid != sup_old) else []) + ([f"{cid} L{idx}: 禁止直接引用原文 SRC 卡片 {wm.group(0)}，请改用 source_citations 或切片锚点（SRC-...#S0001）"] if (otype in ("atomic", "moc", "artifact") and not is_adopted and tok.startswith("SRC-") and not (re.search(r"-(?:S\d{4,}|TOC)$", tok) or re.match(r"^(?:S\d{4,}|TOC)\b", frag))) else []) + ([f"{cid} L{idx}: 正文引用须使用自然语义别名 [[全名|句中自然短语]]，禁止裸露编号 {wm.group(0)}"] if (otype in ("moc", "artifact") and not is_adopted and not in_moc_idx and not in_ref_sec and (m_id or tok.startswith("FIG-")) and (not sep or not alias.strip() or RAW_ID_ONLY_RE.match(alias.strip()))) else []))
    has_cite, st = bool(meta.get("source_citations") or meta.get("upstream_ids")), str(meta.get("status") or "")
    errs.extend(([f"{cid}: 存在未闭合的代码围栏"] if fence is not None else []) + ([f"{cid}: 混用了西式数字与中式汉字标题序号通道"] if len(channels) > 1 else []) + [f"{cid}: 残留未清理注释 <!-- {c_txt[:20]} -->" for cm in COMMENT_RE.finditer("\n".join(non_fence)) if not any((c_txt := cm.group(1).strip()).startswith(p) for p in ALLOWED_COMMENTS)] + ([f"{cid}: ATM 原子卡须声明 source_citations（如 SRC-...#S0001）或在文末 `## 参考来源与知识库索引` 锚定切片"] if (otype == "atomic" and st != "pending" and not has_cite and ("## 参考来源" not in body or not re.search(r"\[\[SRC-(?:[0-9]{4,}|[0-9a-f]{6,12})(?:-S\d{4,}|#S\d{4,})\b", body))) else []) + ([f"{cid}: MOC 卡片须包含 `## 逻辑闭环评估与扩展研究建议` 章节交代闭环自检与扩展研究建议"] if (otype == "moc" and st != "draft" and "## 逻辑闭环评估与扩展研究建议" not in body) else []))
    return errs[:20]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only research-style, pure-text partition & cold-link gate probe")
    for flg, dflt in (("--snapshot-root", ""), ("--package", ""), ("--draft-file", ""), ("--object-type", "artifact"), ("--report-framework", "general_research")):
        ap.add_argument(flg, default=dflt)
    args = ap.parse_args(argv)
    if args.draft_file:
        dp = Path(args.draft_file)
        pd = _parse_card(dp, allow_headless=True, dflt_type=args.object_type, dflt_fw=args.report_framework)
        de = _check_card(str(pd[0]["id"]), str(pd[0].get("object_type") or args.object_type), pd[0], pd[1], pd[2], {}) if pd else [f"无法读取草稿：{dp.name}"]
        sys.stdout.write(json.dumps({"passed": not de, "failures": de, "blame_ids": [dp.stem] if de else []}, ensure_ascii=False) + "\n")
        return 0 if not de else 1
    if not args.snapshot_root:
        raise SystemExit("--snapshot-root or --draft-file required")
    snap, failures, blames, active_map, cold_ids = Path(args.snapshot_root), [], [], {}, {}
    for cur_s, dnames, fnames in os.walk(snap, topdown=True, followlinks=False):
        cur_p = Path(cur_s)
        rparts = cur_p.relative_to(snap).parts
        dnames[:] = sorted(d for d in dnames if not d.startswith(".") and d not in PRUNE_DIRS)
        if "G03-slices" in rparts:
            for fp in (cur_p / f for f in sorted(fnames) if not f.startswith(".")):
                failures.extend(([f"{fp.relative_to(snap).as_posix()}: G03-slices 切片目录仅允许纯文本文件"] if fp.suffix.lower() not in TEXT_EXTS else []) + ([f"{fp.relative_to(snap).as_posix()}: slices 归档图片须使用 ![[S10-system/assets/{{id}}/{{file}}]] 双链嵌入"] if (fp.name.endswith(".md") and "_inactive" not in rparts and SLICE_MD_IMG_RE.search(fp.read_text("utf-8", errors="ignore"))) else []))
            continue
        in_txt_p, in_wb, in_cold = bool(rparts and rparts[0] in TEXT_PARTS), ("M02-workbench" in rparts), ("_inactive" in rparts)
        for fp in (cur_p / f for f in sorted(fnames) if not f.startswith(".")):
            if in_txt_p and not in_wb and (fp.suffix.lower() not in TEXT_EXTS or b"\x00" in fp.read_bytes()[:4096]):
                failures.append(f"{fp.relative_to(snap).as_posix()}: 业务分区（G02-G06）仅允许纯文本文件，禁止二进制附件")
            elif fp.name.endswith(".md") and in_wb:
                cold_ids[fp.stem] = fp.relative_to(snap).as_posix()
            elif fp.name.endswith(".md") and (parsed := _parse_card(fp)):
                meta, fm_lines, body = parsed
                cid, st = str(meta["id"]), str(meta.get("status") or "")
                if st in COLD_STS or in_cold:
                    cold_ids[cid] = cold_ids[fp.stem] = cid
                else:
                    active_map[cid] = (str(meta.get("object_type") or ""), meta, fm_lines, body)
    scoped_ids: Optional[Set[str]] = None
    if args.package and args.package in active_map:
        scoped_ids, q = set(), [args.package]
        while q:
            if (cur := q.pop(0)) not in scoped_ids and cur in active_map:
                scoped_ids.add(cur)
                _, cm, _, cb = active_map[cur]
                refs = [*(str(x).split("#", 1)[0].strip() for fn in ("member_ids", "upstream_ids", "source_citations") for x in (cm.get(fn) or [])), *(m.group(1) for _, wl in WIKILINK_RE.findall(cb) if (m := CARD_ID_PREFIX_RE.match(wl.split("|", 1)[0].split("#", 1)[0].strip())))]
                q.extend(r for r in refs if r in active_map and r not in scoped_ids)
    for cid, (otype, meta, fm_lines, body) in sorted(active_map.items()):
        st = str(meta.get("status") or "")
        skip_draft = scoped_ids is None and ((otype == "artifact" and st in ("framing", "drafting")) or (otype == "moc" and st == "draft") or (otype == "atomic" and st == "pending") or (otype == "inquiry" and st in ("draft", "awaiting_feedback")))
        if otype in ("inquiry", "atomic", "moc", "figure", "artifact") and not skip_draft and (scoped_ids is None or cid in scoped_ids) and (ce := _check_card(cid, otype, meta, fm_lines, body, cold_ids)):
            failures.extend(ce)
            blames.append(cid)
    sys.stdout.write(json.dumps({"passed": not failures, "failures": failures, "blame_ids": sorted(dict.fromkeys(blames))}, ensure_ascii=False) + "\n")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
