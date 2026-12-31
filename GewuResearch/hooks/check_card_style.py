#!/usr/bin/env python3
"""Read-only gate probe: pure-text partition enforcement, research-style formatting, natural wikilink aliases, slice provenance, MOC closure & --draft-file precheck."""
from __future__ import annotations
import argparse, json, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

COLD_STS, TEXT_PARTS, TEXT_EXTS, WB_DIRS = {"superseded", "offline", "retired", "declined"}, {"G02-source", "G04-atoms", "G05-moc", "G06-artifacts", "G04-figures", "G05-atoms", "G06-moc", "G07-artifacts"}, {".md", ".json", ".canvas"}, {"M02-workbench", "K02-workbench"}
PRUNE_DIRS = {"G01-dropzone", "S10-system", "M01-decision", "K01-decision", "_shadows", "_rehearsals"}
ALLOWED_COMMENTS = ("gewu:auto:start", "gewu:auto:end", "forge:", "/forge:", "atlas:moc-index:start", "atlas:moc-index:end", "research:moc-index:start", "research:moc-index:end")
PFX_SUB = {"ART-": ("G06-artifacts", "G07-artifacts"), "SRC-": ("G02-source",), "ATM-": ("G04-atoms", "G05-atoms"), "MOC-": ("G05-moc", "G06-moc"), "FIG-": ("G06-artifacts", "G04-figures"), "SLP-": ("G04-atoms", "G05-atoms")}
FENCE_RE, HEADING_RE, INLINE_CODE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$"), re.compile(r"^(#{1,6})\s+(.+?)\s*$"), re.compile(r"(`+)(?!`)(?:(?!\1).)+?(?<!`)\1")
RAW_HTML_RE, COMMENT_RE, WIKILINK_RE = re.compile(r"</?(?:br|div|span|font|center|script|table|tr|td|th)\b[^>]*>", re.I), re.compile(r"<!--(.*?)-->", re.S), re.compile(r"(!?)\[\[([^\]\n]+)\]\]")
BOLD_SPAN_RE, FULLWIDTH_PUNCT_RE, LEG_20_ASSETS_RE = re.compile(r"(?:\*\*|~~)([^*\n~]+)(?:\*\*|~~)"), re.compile(r"[“”‘’「」『』（）《》，。、；：！？]"), re.compile(r"\]\(\s*(?:\.\./|\./)*(?:20-assets|90-system/assets)/[^)\s\"'`]+")
QUANTIFIER_RE, ANTI_AI_RE = re.compile(r"(?:[一二三四五六七八九十百双两](?:大|维)|五步走|八大核心|三大原则|四大支柱)"), re.compile(r"(?:不是[^，。\n]{1,20}而是|与其说[^，。\n]{1,20}不如说|底层逻辑|深度赋能|体验丝滑|丝滑体验|合理展示|酌情处理|综上所述|总而言之|非常荣幸|未来可期)")
HOST_PATH_RE, SLICE_MD_IMG_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders)/[^\s\"'<>|]+|(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\s\"'<>|]+"), re.compile(r"(?<!`)!\[[^\]]*\]\(\s*(?:\./|\.\./)*S10-system/assets/[^)\s\"']+\.(?:png|jpe?g|webp|svg|gif|bmp|avif)\b", re.I)
CARD_ID_PREFIX_RE, RAW_ID_ONLY_RE = re.compile(r"^((?:PRJ|INQ|SRC|ATM|MOC|FIG|SLP|ART)-(?:[0-9]{4,}|[0-9a-f]{6,12}))\b"), re.compile(r"^(?:PRJ|INQ|SRC|ATM|MOC|FIG|SLP|ART)-(?:[0-9]{4,}|[0-9a-f]{6,12})(?:#[A-Za-z0-9_:-]+)?$")


def _resolve_pkg_proj(snap: Path, args: argparse.Namespace) -> Optional[str]:
    pkg, proot = str(args.package or "").strip(), snap / "50-projects"
    if not pkg or not proot.is_dir() or proot.is_symlink(): return None
    if (proot / pkg).is_dir() and not (proot / pkg).is_symlink(): return pkg
    subs, id_rx = PFX_SUB.get(pkg[:4], ()), re.compile(rf'^\s*id\s*:\s*["\']?{re.escape(pkg)}["\']?\s*$', re.M)
    for pd in (d for d in sorted(proot.iterdir()) if d.is_dir() and not d.is_symlink()):
        if any((pd / s).is_dir() and any((pd / s).glob(f"{pkg}-*.md")) for s in subs): return pd.name
        if pkg.startswith("PRJ-") and any(mp.is_file() and id_rx.search(mp.read_text("utf-8", errors="ignore")[:600]) for mp in (*sorted(pd.glob("MANIFEST-*.md")), *sorted(pd.glob("manifest-*.md")))): return pd.name
        if pkg.startswith("INQ-") and any((id_d := pd / s).is_dir() and any(id_rx.search(fp.read_text("utf-8", errors="ignore")[:600]) for fp in id_d.glob("*.md")) for s in ("G01-文献入库", "10-inquiry")): return pd.name
    return None


def _parse_card(fp: Path, *, allow_headless: bool = False, dflt_type: str = "artifact", dflt_fw: str = "general_research") -> Optional[Tuple[Dict[str, Any], List[str], str]]:
    raw = fp.read_text("utf-8", errors="replace").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]: return ({"id": fp.stem, "object_type": dflt_type, "report_framework": dflt_fw}, [], raw.strip()) if allow_headless else None
    ei = raw.find("\n---\n", 4); fm_lines, meta, ck = raw[4:ei].splitlines(), {}, ""
    for ln in fm_lines:
        if not (st := ln.strip()) or st.startswith("#"): continue
        if ck and ln.startswith("  - "): meta.setdefault(ck, []).append(st[2:].strip().strip("\"'")); continue
        ck = ""
        if ":" in st:
            k, v = (x.strip() for x in st.split(":", 1))
            if not v: meta[k], ck = [], k
            else: meta[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")] if (v.startswith("[") and v.endswith("]")) else v.strip("\"'")
    if allow_headless: meta.setdefault("id", fp.stem); meta.setdefault("object_type", dflt_type); meta.setdefault("report_framework", dflt_fw)
    return (meta, fm_lines, raw[ei + 5:].split("<!-- gewu:auto:start -->", 1)[0].strip()) if meta.get("id") else None


def _check_card(cid: str, otype: str, meta: Dict[str, Any], fm_lines: List[str], body: str, cold_ids: Dict[str, str]) -> List[str]:
    errs, is_adopted, sup_old = [], (otype == "artifact" and str(meta.get("report_framework") or "") == "adopted_note"), str(meta.get("supersedes") or "")
    if any(HOST_PATH_RE.search(fl) for fl in fm_lines): errs.append(f"{cid}: YAML 头部检出宿主机绝对物理路径")
    fence, channels, prev_lvl, non_fence, in_moc_idx, in_ref_sec = None, set(), 0, [], False, False
    for idx, line in enumerate(body.splitlines(), 1):
        if "forge:moc-index" in line or "atlas:moc-index:start" in line or "research:moc-index:start" in line: in_moc_idx = ("/forge:moc-index" not in line)
        if "/forge:moc-index" in line or "atlas:moc-index:end" in line or "research:moc-index:end" in line: in_moc_idx = False; continue
        if mf := FENCE_RE.match(line.lstrip("> ").strip()):
            mk, tail = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence); continue
        if fence is not None:
            if HOST_PATH_RE.search(line): errs.append(f"{cid} L{idx}: 代码围栏内检出宿主机绝对物理路径")
            continue
        if (hm := HEADING_RE.match(line)) and not is_adopted:
            lvl, htxt = len(hm.group(1)), hm.group(2).strip()
            if lvl <= 2: in_ref_sec = ("参考来源" in htxt)
            if prev_lvl and lvl > prev_lvl + 1: errs.append(f"{cid} L{idx}: 标题跨级跳跃（H{prev_lvl} -> H{lvl}）")
            prev_lvl = lvl
            if htxt and htxt[-1] in "。，：；！": errs.append(f"{cid} L{idx}: 标题行末禁止带标点符号")
            if re.match(r"^\d+(\.\d+)*[\s.、]", htxt): channels.add("west")
            elif re.match(r"^[一二三四五六七八九十]+[、.]|^（[一二三四五六七八九十]+）", htxt): channels.add("cn")
        scrub = INLINE_CODE_RE.sub("`code`", line); non_fence.append(scrub)
        if HOST_PATH_RE.search(line): errs.append(f"{cid} L{idx}: 正文检出宿主机绝对物理路径")
        if LEG_20_ASSETS_RE.search(scrub): errs.append(f"{cid} L{idx}: 禁止引用旧附件目录，附件图片须置于 S10-system/assets/{{id}}-{{slug}}/")
        if not is_adopted:
            if otype != "artifact" and RAW_HTML_RE.search(scrub): errs.append(f"{cid} L{idx}: Tier 2 卡片禁止使用内联 HTML 标签")
            if re.search(r"`\[\[[A-Z][A-Z0-9]*-(?:\d{3,}|[0-9a-f]{6,12})[^`]*\]\]`", line): errs.append(f"{cid} L{idx}: 正文引用双链禁止外包反引号")
            for mb in BOLD_SPAN_RE.finditer(scrub):
                inner = mb.group(1)
                if FULLWIDTH_PUNCT_RE.match(inner[:1]) or FULLWIDTH_PUNCT_RE.match(inner[-1:]): errs.append(f"{cid} L{idx}: 加粗/删除线内侧紧贴全角标点（须标点外置）")
                elif len(FULLWIDTH_PUNCT_RE.findall(inner)) > 2: errs.append(f"{cid} L{idx}: 加粗跨度内含超过 2 个全角标点")
            if QUANTIFIER_RE.search(scrub): errs.append(f"{cid} L{idx}: 检出数词修辞定语（须遵循 research-style 去套话）")
            if ANTI_AI_RE.search(scrub): errs.append(f"{cid} L{idx}: 检出机械套话或二元对立句式")
        for wm in WIKILINK_RE.finditer(scrub):
            if wm.group(1) == "!": continue
            tgt, sep, alias = wm.group(2).replace("\\|", "|").partition("|")
            tok, _, frag = tgt.strip().partition("#"); tok, frag = tok.strip(), frag.strip(); m_id = CARD_ID_PREFIX_RE.match(tok)
            if (tcid := cold_ids.get(tok) or (m_id.group(1) if (m_id and m_id.group(1) in cold_ids) else "")) and tcid != sup_old:
                errs.append(f"{cid} L{idx}: 在线卡片禁止引用已冷冻卡或 K02-workbench/60-workbench 未收编草稿 {tcid}")
            if otype in ("atomic", "moc", "artifact") and not is_adopted and tok.startswith("SRC-") and not (re.search(r"-(?:S\d{4}|TOC)$", tok) or re.match(r"^(?:S\d{4}|TOC)\b", frag)):
                errs.append(f"{cid} L{idx}: 禁止直接引用原文 SRC 卡片 {wm.group(0)}，请改用 source_citations 或切片锚点（SRC-...#S0001）")
            if otype in ("moc", "artifact") and not is_adopted and not in_moc_idx and not in_ref_sec and (m_id or tok.startswith("FIG-")) and (not sep or not (al := alias.strip()) or RAW_ID_ONLY_RE.match(al) or al.startswith("FIG-")):
                errs.append(f"{cid} L{idx}: 正文引用须使用自然语义别名 [[全名|句中自然短语]]，禁止裸露编号 {wm.group(0)}")
    if fence is not None: errs.append(f"{cid}: 存在未闭合的代码围栏")
    if len(channels) > 1: errs.append(f"{cid}: 混用了西式数字与中式汉字标题序号通道")
    for cm in COMMENT_RE.finditer("\n".join(non_fence)):
        if not any((c_txt := cm.group(1).strip()).startswith(p) for p in ALLOWED_COMMENTS): errs.append(f"{cid}: 残留未清理注释 <!-- {c_txt[:20]} -->")
    has_cite = bool(meta.get("source_citations") or meta.get("upstream_ids"))
    if otype == "atomic" and str(meta.get("status") or "") != "pending" and not has_cite and ("## 参考来源" not in body or not re.search(r"\[\[SRC-(?:[0-9]{4,}|[0-9a-f]{6,12})(?:-S\d{4}|#S\d{4})\b", body)):
        errs.append(f"{cid}: ATM 原子卡须声明 source_citations（如 SRC-...#S0001）或在文末 `## 参考来源与知识库索引` 锚定切片")
    if otype == "moc" and (not has_cite or re.search(r"\[\[ATM-(?:[0-9]{4,}|[0-9a-f]{6,12})", body)) and "## 逻辑闭环评估与扩展研究建议" not in body:
        errs.append(f"{cid}: MOC 卡片须包含 `## 逻辑闭环评估与扩展研究建议` 章节交代闭环自检与扩展研究建议")
    return errs[:5]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only research-style, pure-text partition & cold-link gate probe")
    for flg, dflt in (("--snapshot-root", ""), ("--package", ""), ("--draft-file", ""), ("--object-type", "artifact"), ("--report-framework", "general_research")): ap.add_argument(flg, default=dflt)
    args = ap.parse_args(argv)
    if args.draft_file:
        dp = Path(args.draft_file); pd = _parse_card(dp, allow_headless=True, dflt_type=args.object_type, dflt_fw=args.report_framework)
        de = _check_card(str(pd[0]["id"]), str(pd[0].get("object_type") or args.object_type), pd[0], pd[1], pd[2], {}) if pd else [f"无法读取草稿：{dp.name}"]
        sys.stdout.write(json.dumps({"passed": not de, "failures": de, "blame_ids": [dp.stem] if de else []}, ensure_ascii=False) + "\n"); return 0 if not de else 1
    if not args.snapshot_root: raise SystemExit("--snapshot-root or --draft-file required")
    snap, failures, blames, active_map, cold_ids, canvas_files = Path(args.snapshot_root), [], [], {}, {}, []
    tproj = _resolve_pkg_proj(snap, args)
    for cur_s, dnames, fnames in os.walk(snap, topdown=True, followlinks=False):
        cur_p = Path(cur_s); rparts = cur_p.relative_to(snap).parts
        dnames[:] = sorted(d for d in dnames if not d.startswith(".") and d not in PRUNE_DIRS and (not tproj or rparts != ("50-projects",) or d == tproj))
        in_txt_p = bool(rparts and (rparts[0] in TEXT_PARTS or (len(rparts) >= 3 and rparts[0] == "50-projects" and rparts[2] in TEXT_PARTS)))
        if in_txt_p and "20-assets" in rparts:
            failures.append(f"{cur_p.relative_to(snap).as_posix()}: 业务分区禁止保留 20-assets 附件目录（请迁入 S10-system/assets/{{id}}-{{slug}}/）"); continue
        if "G03-slices" in rparts or "slices" in rparts:
            for fn in (f for f in sorted(fnames) if not f.startswith(".")):
                fp = cur_p / fn
                if fp.suffix.lower() not in TEXT_EXTS: failures.append(f"{fp.relative_to(snap).as_posix()}: slices 切片目录仅允许纯文本文件")
                elif fn.endswith(".md") and "_inactive" not in rparts and SLICE_MD_IMG_RE.search(fp.read_text("utf-8", errors="ignore")): failures.append(f"{fp.relative_to(snap).as_posix()}: slices 归档图片须使用 ![[S10-system/assets/{{id}}-{{slug}}/{{file}}]] 双链嵌入")
            continue
        in_wb, in_cold_dir = any(w in rparts for w in WB_DIRS), ("_inactive" in rparts)
        for fn in (f for f in sorted(fnames) if not f.startswith(".")):
            fp = cur_p / fn
            if in_txt_p and not in_wb and (fp.suffix.lower() not in TEXT_EXTS or b"\x00" in fp.read_bytes()[:4096]):
                failures.append(f"{fp.relative_to(snap).as_posix()}: 业务分区（G01-G06）仅允许纯文本文件，禁止二进制附件"); continue
            if fn.endswith(".canvas") and not in_wb: canvas_files.append(fp)
            elif fn.endswith(".md"):
                if in_wb: cold_ids[fp.stem] = fp.relative_to(snap).as_posix(); continue
                if not (parsed := _parse_card(fp)): continue
                meta, fm_lines, body = parsed; cid, st = str(meta["id"]), str(meta.get("status") or "")
                if st in COLD_STS or in_cold_dir:
                    cold_ids[cid] = cold_ids[fp.stem] = cid
                    for al in (meta.get("aliases") or [] if isinstance(meta.get("aliases"), list) else []): cold_ids[str(al)] = cid
                else: active_map[cid] = (str(meta.get("object_type") or ""), meta, fm_lines, body)
    scoped_ids: Optional[Set[str]] = None
    if args.package:
        pv = str(active_map[args.package][1].get("project_id") or "").strip() if (args.package in active_map and active_map[args.package][0] == "project") else (args.package if args.package not in active_map else "")
        if q := [k for k, (_, m, _, _) in active_map.items() if k == args.package or (pv and str(m.get("project_id") or "").strip() == pv)]:
            scoped_ids = set()
            while q:
                if (cur := q.pop(0)) in scoped_ids or cur not in active_map: continue
                scoped_ids.add(cur); _, cm, _, cb = active_map[cur]
                refs = [*(str(x).split("#", 1)[0].strip() for fn in ("member_ids", "upstream_ids", "source_citations") for x in (cm.get(fn) or [])), *(m.group(1) for _, wl in WIKILINK_RE.findall(cb) if (m := CARD_ID_PREFIX_RE.match(wl.split("|", 1)[0].split("#", 1)[0].strip())))]
                q.extend(r for r in refs if r in active_map and r not in scoped_ids)
    for cid, (otype, meta, fm_lines, body) in sorted(active_map.items()):
        if otype in ("atomic", "moc", "figure", "slip", "artifact") and (scoped_ids is None or cid in scoped_ids) and (ce := _check_card(cid, otype, meta, fm_lines, body, cold_ids)):
            failures.extend(ce); blames.append(cid)
    for cfp in canvas_files:
        try: nodes = json.loads(cfp.read_text("utf-8")).get("nodes") or []
        except (OSError, json.JSONDecodeError): continue
        for frel in (str(n.get("file") or "") for n in nodes if n.get("type") == "file" and (not (snap / str(n.get("file") or "")).is_file() or any(seg in str(n.get("file") or "") for seg in ("/97-attic/", "/50-workbench/", "/60-workbench/", "/K02-workbench/", "/_inactive/")))):
            failures.append(f"{cfp.relative_to(snap).as_posix()}: 白板节点指向缺失、未收编草稿或已冷冻的文件 {frel}")
    sys.stdout.write(json.dumps({"passed": not failures, "failures": failures, "blame_ids": sorted(dict.fromkeys(blames))}, ensure_ascii=False) + "\n")
    return 0 if not failures else 1


if __name__ == "__main__": raise SystemExit(main())
