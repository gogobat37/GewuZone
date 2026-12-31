#!/usr/bin/env python3
# gewu-budget: std-ops
"""Markdown formatting tier checker, bilingual prose rhythm/cliche probe, Pangu/table normalizer & card renderer."""
from __future__ import annotations
import argparse, json, re, statistics, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
INLINE_CODE_RE = re.compile(r"(`+)(?!`)(?:(?!\1).)+?(?<!`)\1")
PROTECTED_SPAN_RE = re.compile(r"(`+)(?!`)(?:(?!\1).)+?(?<!`)\1|<!--.*?-->|(?<!\\)(?:\$\$[^$\n]+\$\$|\$(?!\s)[^$\n]+?(?<!\s)(?<!\\)\$)|!?\[\[[^\]\n]+\]\]|(?<=\])\([^)\n]+\)|https?://[^\s<>)\]]+")
RAW_HTML_RE = re.compile(r"</?(?:br|div|span|font|center|script|table|tr|td|th)\b[^>]*>", re.I)
COMMENT_RE = re.compile(r"<!--(.*?)-->", re.S)
ALLOWED_COMMENTS = ("gewu:auto:start", "gewu:auto:end", "forge:", "/forge:")
BOLD_SPAN_RE = re.compile(r"(?:\*\*|~~)([^*\n~]+)(?:\*\*|~~)")
FULLWIDTH_PUNCT_RE = re.compile(r"[，。、；：！？]")
QUANTIFIER_RE = re.compile(r"(?:[三四五六七八九十百]大(?:核心|支柱|抓手|赋能|底座|矩阵|引擎|法则|铁律)|五步走|八大核心|三大原则|四大支柱)")
ANTI_AI_RE = re.compile(r"(?:不是[^，。\n]{1,20}而是|与其说[^，。\n]{1,20}不如说|底层逻辑|深度赋能|体验丝滑|丝滑体验|合理展示|酌情处理|综上所述|总而言之|非常荣幸|未来可期)")
HOST_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders)/[^\s\"'<>|]+|(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\s\"'<>|]+")
WIKILINK_RE = re.compile(r"\[\[(?:[^\]|]+\|)?([^\]]+)\]\]")
EN_ABBR_RE = re.compile(r"\b(?:e\.g|i\.e|vs|etc|fig|dr|mr|mrs|ms|no|vol)\.", re.I)
ZH_PROSE_CLICHES = ("赋能", "抓手", "颗粒度", "组合拳", "闭环生态", "致力于", "旨在", "无独有偶", "显而易见")
EN_PROSE_CLICHES = ("delve into", "testament to", "rich tapestry", "it is important to note", "in conclusion", "game-changer")
HTML_TAGS = {"br", "hr", "img", "a", "b", "i", "u", "s", "p", "div", "span", "code", "pre", "table", "tr", "td", "th", "details", "summary", "kbd", "sup", "sub", "mark", "del", "ins", "small", "strong", "em"}
_QUOTE_PAIRS = {"“": "”", "「": "」", "（": "）"}
_PAIR_CHARS = (("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ("（", "）"), ("《", "》"))


def _bad_bold(inner: str) -> Optional[str]:
    if not inner:
        return None
    if FULLWIDTH_PUNCT_RE.match(inner[:1]) or FULLWIDTH_PUNCT_RE.match(inner[-1:]) or (inner[0], inner[-1]) in {("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ("（", "）")} or inner[0] in "”’」』）》" or inner[-1] in "“‘「『（《":
        return f"修饰符内侧紧贴全角标点（须标点外置）：{inner}"
    if any(inner.count(op) != inner.count(cl) for op, cl in _PAIR_CHARS):
        return f"修饰符内含未闭合全角括号或引号：{inner}"
    if len(FULLWIDTH_PUNCT_RE.findall(inner)) > 2:
        return "加粗跨度内含超过 2 个全角标点（须取消整段加粗）"
    return None


def split_frontmatter(lines: List[str]) -> Tuple[List[str], List[str]]:
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return lines[: i + 1], lines[i + 1 :]
    return [], lines


def pangu_line(seg: str) -> str:
    seg = re.sub(r"([\u4e00-\u9fff])([A-Za-z0-9])", r"\1 \2", seg)
    seg = re.sub(r"([A-Za-z0-9])([\u4e00-\u9fff])", r"\1 \2", seg)
    seg = re.sub(r"(?<![A-Za-z0-9_.-])(\d+)(px|ms|MB|KB|GB)(?![A-Za-z0-9_.-])", r"\1 \2", seg)
    return re.sub(
        r"\*\*([“「（《])([^“”「」（）《》*\n]+)([”」）》])\*\*",
        lambda m: f"{m.group(1)}**{m.group(2)}**{m.group(3)}" if _QUOTE_PAIRS.get(m.group(1)) == m.group(3) else m.group(0),
        seg,
    )


def extract_pure_prose(text: str) -> str:
    _fm, body_lines = split_frontmatter(text.replace("\r\n", "\n").split("<!-- gewu:auto:start -->", 1)[0].split("\n"))
    out: List[str] = []
    fence: Optional[str] = None
    for raw_ln in body_lines:
        mf = FENCE_RE.match(raw_ln)
        if mf:
            mk, tail = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence)
            continue
        if fence is not None:
            continue
        ln = raw_ln.strip()
        if not ln or ln.startswith(("#", "|", ">", "-", "*", "+", "!", "<!--")) or re.match(r"^\d+[.)、]\s", ln):
            continue
        out.append(WIKILINK_RE.sub(r"\1", INLINE_CODE_RE.sub("code", ln)))
    return "\n".join(out)


def _split_en_sents(prose: str) -> List[str]:
    norm = EN_ABBR_RE.sub(lambda m: m.group(0).replace(".", ""), re.sub(r"(?<=\d)\.(?=\d)", "_", prose))
    return [s.strip() for s in re.split(r"[.!?\n]+", norm) if len(s.split()) >= 4]


def check_prose_rhythm(text: str, *, lang: str = "auto", min_zh_stdev: float = 5.5, min_en_stdev: float = 4.0) -> Tuple[List[str], Dict[str, Any]]:
    prose = extract_pure_prose(text)
    eff_lang = lang if lang in ("zh", "en") else ("zh" if len(re.findall(r"[\u4e00-\u9fff]", prose)) >= 12 else "en")
    errs: List[str] = []
    if eff_lang == "en":
        low = prose.lower()
        hits = [w for w in EN_PROSE_CLICHES if w in low]
        if hits:
            errs.append(f"E_EN_CLICHE: 英文正文散文命中高频 AI 套话 {hits}")
        sents = _split_en_sents(prose)
        sd = round(statistics.pstdev(len(s.split()) for s in sents), 2) if len(sents) >= 4 else 0.0
        if len(sents) >= 4 and sd < min_en_stdev:
            errs.append(f"E_EN_MONOTONY: 英文散文词数标准差过低 ({sd:.1f} < {min_en_stdev})，请穿插长短句改善节奏")
    else:
        hits = [w for w in ZH_PROSE_CLICHES if w in prose]
        if hits:
            errs.append(f"E_ZH_CLICHE: 中文正文散文命中禁用黑话套话 {hits}")
        sents = [s.strip() for s in re.split(r"[。！？!?；;\n]+", prose) if len(s.strip()) >= 5]
        sd = round(statistics.pstdev(len(s) for s in sents), 2) if len(sents) >= 4 else 0.0
        if len(sents) >= 4 and sd < min_zh_stdev:
            errs.append(f"E_ZH_MONOTONY: 中文散文句长标准差过低 ({sd:.1f} < {min_zh_stdev})，存在机械整齐排比句")
    return errs, {"lang": eff_lang, "sentences": len(sents), "stdev": sd}


def check_text(text: str, *, tier: int = 1, no_table: bool = False, check_prose: bool = False, lang: str = "auto", min_zh_stdev: float = 5.5, min_en_stdev: float = 4.0) -> List[str]:
    issues, fence, channels, prev_lvl, non_fence = [], None, set(), 0, []
    fm_lines, body_lines = split_frontmatter(text.replace("\r\n", "\n").split("\n"))
    for fi, fl in enumerate(fm_lines, 1):
        if HOST_PATH_RE.search(fl):
            issues.append(f"FM L{fi}: 检出宿主机绝对物理路径")
    for idx, line in enumerate(body_lines, 1):
        mf = FENCE_RE.match(line)
        if mf:
            mk, tail = mf.group(1), mf.group(2).strip()
            if fence is None:
                fence = mk
                if tier == 1 and not tail:
                    issues.append(f"L{idx}: Tier 1 代码围栏须显式标注语言标签")
            elif mk[0] == fence[0] and len(mk) >= len(fence) and not tail:
                fence = None
            continue
        if fence is not None:
            if HOST_PATH_RE.search(line):
                issues.append(f"L{idx}: 代码围栏内检出宿主机绝对物理路径")
            continue
        scrub = INLINE_CODE_RE.sub("`code`", line)
        non_fence.append(scrub)
        if tier in (1, 2) and RAW_HTML_RE.search(scrub):
            issues.append(f"L{idx}: 禁止使用内联 HTML 装饰或表格标签")
        if tier == 2 and re.search(r"`\[\[[A-Z][A-Z0-9]*-(?:\d{3,}|[0-9a-f]{6,12})[^`]*\]\]`", line):
            issues.append(f"L{idx}: 正文引用对象双链禁止外包反引号")
        if no_table and line.lstrip().startswith("|") and "|" in line.lstrip()[1:]:
            issues.append(f"L{idx}: 当前策略文档禁用表格")
        for mb in BOLD_SPAN_RE.finditer(scrub):
            b_err = _bad_bold(mb.group(1))
            if b_err:
                issues.append(f"L{idx}: {b_err}")
        hm = HEADING_RE.match(line)
        if hm:
            lvl, htxt = len(hm.group(1)), hm.group(2).strip()
            if prev_lvl and lvl > prev_lvl + 1:
                issues.append(f"L{idx}: 标题跨级跳跃（H{prev_lvl} -> H{lvl}）")
            prev_lvl = lvl
            if htxt and htxt[-1] in "。，：；！":
                issues.append(f"L{idx}: 标题行末禁止带标点符号：{htxt}")
            if re.match(r"^\d+(\.\d+)*[\s.、]", htxt):
                channels.add("west")
            elif re.match(r"^[一二三四五六七八九十]+[、.]|^（[一二三四五六七八九十]+）", htxt):
                channels.add("cn")
        is_quote = line.lstrip().startswith(">")
        if not is_quote and QUANTIFIER_RE.search(scrub):
            issues.append(f"L{idx}: 检出数词修辞定语")
        if not is_quote and ANTI_AI_RE.search(scrub):
            issues.append(f"L{idx}: 检出机械套话或不可测试模糊词")
        if HOST_PATH_RE.search(line):
            issues.append(f"L{idx}: 检出宿主机绝对物理路径")
    if fence is not None:
        issues.append("存在未闭合的代码围栏")
    if len(channels) > 1:
        issues.append("单篇文档混用了西式数字与中式汉字标题序号通道")
    for cm in COMMENT_RE.finditer("\n".join(non_fence)):
        c_txt = cm.group(1).strip()
        if not any(c_txt.startswith(p) for p in ALLOWED_COMMENTS):
            issues.append(f"残留写作提示注释：<!-- {c_txt[:24]} -->")
    if check_prose:
        p_errs, _m = check_prose_rhythm(text, lang=lang, min_zh_stdev=min_zh_stdev, min_en_stdev=min_en_stdev)
        issues.extend(p_errs)
    return issues


def _protect_plain(seg: str) -> str:
    seg = pangu_line(seg)
    seg = re.sub(r"(?<!`)<([A-Za-z0-9_.-]{1,24})>(?!`)", lambda m: m.group(0) if m.group(1).lower() in HTML_TAGS else f"`<{m.group(1)}>`", seg)
    return re.sub(r"(?<![\w`])\*\.([A-Za-z0-9]{1,6})(?![\w`])", r"`*.\1`", seg)


def normalize_text(text: str) -> str:
    fm, body = split_frontmatter(text.replace("\r\n", "\n").split("\n"))
    out, fence, i = [], None, 0
    while i < len(body):
        line = body[i]
        mf = FENCE_RE.match(line)
        if mf:
            mk, tail = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence)
            out.append(line)
            i += 1
            continue
        if fence is not None:
            out.append(line)
            i += 1
            continue
        if not line.strip():
            if out and out[-1].strip():
                out.append("")
            i += 1
            continue
        if re.match(r"^\+(?:[-=]+\+)+$", line.strip()):
            seg, ncol = [], line.strip().count("+") - 1
            while i < len(body) and (re.match(r"^\+(?:[-=]+\+)+$", body[i].strip()) or body[i].strip().startswith("|")):
                seg.append(body[i])
                i += 1
            rows, cur = [], []
            for ln in seg:
                if ln.strip().startswith("+"):
                    if cur:
                        rows.append(cur)
                        cur = []
                else:
                    cur.append([c.strip() for c in ln.strip().strip("|").split("|")])
            if rows and all(all(len(r) == ncol for r in g) for g in rows):
                merged = [[" ".join(r[c] for r in g).strip() for c in range(ncol)] for g in rows]
                if out and out[-1].strip():
                    out.append("")
                out.extend(["| " + " | ".join(merged[0]) + " |", "| " + " | ".join([":---"] * ncol) + " |", *("| " + " | ".join(r) + " |" for r in merged[1:]), ""])
                continue
            out.extend(seg)
            continue
        line = re.sub(r"^([ \t]*)[*+]\s+", r"\1- ", line.rstrip())
        hm = HEADING_RE.match(line)
        if hm:
            if out and out[-1].strip():
                out.append("")
            line = f"{hm.group(1)} {hm.group(2).strip().rstrip('。，：；！')}"
        parts, pos = [], 0
        for mc in PROTECTED_SPAN_RE.finditer(line):
            parts.extend([_protect_plain(line[pos : mc.start()]), mc.group(0)])
            pos = mc.end()
        out.append("".join(parts) + _protect_plain(line[pos:]))
        i += 1
    return "\n".join(fm + out).strip() + "\n"


def render_card(cid: str, title: str, abstract: str, body: str) -> str:
    head = title if title.startswith(f"{cid} · ") else f"{cid} · {title}"
    return normalize_text(f"# {head}\n\n> [!abstract] {abstract.strip()}\n\n{body.strip()}\n")


def _resolve_f(f: str, sc: str = "") -> Path:
    if Path(f).is_file():
        return Path(f)
    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    import tool_sdk  # type: ignore
    return tool_sdk.resolve_data_file(f, sc)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Markdown style checker, bilingual prose rhythm probe, normalizer & card renderer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_c = sub.add_parser("check")
    p_c.add_argument("files", nargs="+")
    p_c.add_argument("--tier", type=int, default=1)
    p_c.add_argument("--no-table", action="store_true")
    p_c.add_argument("--check-prose", action="store_true")
    p_c.add_argument("--lang", choices=["auto", "zh", "en"], default="auto")
    p_c.add_argument("--min-zh-stdev", type=float, default=5.5)
    p_c.add_argument("--min-en-stdev", type=float, default=4.0)
    p_c.add_argument("--scope", default="")
    p_p = sub.add_parser("check-prose")
    p_p.add_argument("files", nargs="+")
    p_p.add_argument("--lang", choices=["auto", "zh", "en"], default="auto")
    p_p.add_argument("--min-zh-stdev", type=float, default=5.5)
    p_p.add_argument("--min-en-stdev", type=float, default=4.0)
    p_p.add_argument("--scope", default="")
    p_n = sub.add_parser("normalize")
    p_n.add_argument("files", nargs="+")
    p_n.add_argument("--in-place", action="store_true")
    p_n.add_argument("--scope", default="")
    p_r = sub.add_parser("render-card")
    p_r.add_argument("--id", required=True)
    p_r.add_argument("--title", required=True)
    p_r.add_argument("--abstract", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "render-card":
        sys.stdout.write(render_card(args.id, args.title, args.abstract, sys.stdin.read()))
        return 0
    if args.cmd == "normalize":
        for f in args.files:
            p = _resolve_f(f, args.scope)
            res = normalize_text(p.read_text("utf-8"))
            if args.in_place:
                p.write_text(res, "utf-8")
            else:
                sys.stdout.write(res)
        return 0
    if args.cmd == "check-prose":
        rep_p: Dict[str, List[str]] = {}
        mets: Dict[str, Any] = {}
        for f in args.files:
            errs, m = check_prose_rhythm(_resolve_f(f, args.scope).read_text("utf-8"), lang=args.lang, min_zh_stdev=args.min_zh_stdev, min_en_stdev=args.min_en_stdev)
            rep_p[f], mets[f] = errs, m
        ok_p = all(not v for v in rep_p.values())
        sys.stdout.write(json.dumps({"ok": ok_p, "issues": rep_p, "metrics": mets}, ensure_ascii=False, indent=2) + "\n")
        return 0 if ok_p else 2
    rep: Dict[str, Any] = {
        f: check_text(
            _resolve_f(f, args.scope).read_text("utf-8"),
            tier=args.tier,
            no_table=args.no_table,
            check_prose=args.check_prose,
            lang=args.lang,
            min_zh_stdev=args.min_zh_stdev,
            min_en_stdev=args.min_en_stdev,
        )
        for f in args.files
    }
    ok = all(not v for v in rep.values())
    sys.stdout.write(json.dumps({"ok": ok, "issues": rep}, ensure_ascii=False, indent=2) + "\n")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
