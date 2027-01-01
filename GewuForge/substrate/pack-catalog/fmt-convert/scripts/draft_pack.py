#!/usr/bin/env python3
"""Workbench long-draft chunk/Base64 writer, pre-put style & slice-citation linter/fixer, and batch-put JSON packer."""
from __future__ import annotations
import argparse, base64, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

_HERE = Path(__file__).resolve().parent
for _d in (_HERE, _HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk

FENCE_RE, HEADING_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$"), re.compile(r"^(#{1,6})\s+(.+?)\s*$")
ICODE_RE, BOLD_RE = re.compile(r"(`+)(?!`)(?:(?!\1).)+?(?<!`)\1"), re.compile(r"(\*\*|~~)([^*\n~]+)(\1)")
FW_PUNCT = "，。、；：！？"
FW_RE, QUANT_RE = re.compile(f"[{FW_PUNCT}]"), re.compile(r"(?:[三四五六七八九十百]大(?:核心|支柱|抓手|赋能|底座|矩阵|引擎|法则|铁律)|五步走|八大核心|三大原则|四大支柱)")
WRAP_PAIRS, PAIR_CHARS = {("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ("（", "）")}, (("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』"), ("（", "）"), ("《", "》"))
ANTI_AI_RE = re.compile(r"(?:不是[^，。\n]{1,20}而是|与其说[^，。\n]{1,20}不如说|底层逻辑|深度赋能|体验丝滑|丝滑体验|合理展示|酌情处理|综上所述|总而言之|非常荣幸|未来可期)")
CEREMONY_RE = re.compile(r"(?:架构委员会审批|EAC会签|SAG评审单|十八张矩阵总表)")
HOST_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders)/[^\s\"'<>|]+|(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\s\"'<>|]+")
SPILL_MARKER_RE = re.compile(r"\[\.\.\.\s*(?:已自动溢写|已按总输出预算溢写|正文已自动溢写|rubric\s*其余)[^\n\]]*(?:_spills/|分段读取)[^\n\]]*\.\.\.\]")
WIKILINK_RE, TABLE_SEP_RE = re.compile(r"(!?)\[\[([^\]\n]+)\]\]"), re.compile(r"(?m)^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$")
CARD_ID_PFX_RE, RAW_ID_ONLY_RE = re.compile(r"^((?:PRJ|INQ|SRC|ATM|MOC|FIG|SLP|ART)-(?:[0-9]{4,}|[0-9a-f]{6,12}))\b"), re.compile(r"^(?:PRJ|INQ|SRC|ATM|MOC|FIG|SLP|ART)-(?:[0-9]{4,}|[0-9a-f]{6,12})(?:[#-][A-Za-z0-9_:-]+)?$")
SLICE_STEM_RE, SLICE_HASH_RE = re.compile(r"^(SRC-(?:[0-9]{4,}|[0-9a-f]{6,12}))-(S\d{4,})$"), re.compile(r"^(SRC-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?:-[^#]+)?#(S\d{4,})(?::L\d+(?:-L?\d+)?)?$")
PROSE_SLICE_RE = re.compile(r"\b(SRC-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?:#|-)(S\d{4,})\b")


def _collect_live_slices(sroot: Path) -> Set[str]:
    keys: Set[str] = set()
    for base_d, pat in ((sroot / "G03-slices", "*/index.json"), (sroot / "S10-system/slices", "*/index.json"), (sroot / "G01-文献入库/slices", "*/index.json"), (sroot / "50-projects", "*/G01-文献入库/slices/*/index.json"), (sroot / "40-memory/21-slices", "*/index.json")):
        if not base_d.is_dir() or base_d.is_symlink(): continue
        for ip in sorted(base_d.glob(pat)):
            if not ip.is_file() or ip.is_symlink(): continue
            try: obj = json.loads(ip.read_text("utf-8"))
            except Exception: continue
            cid = str(obj.get("source_id") or ip.parent.name).strip()
            for s in obj.get("slices") or []:
                rs = str((s.get("id") if isinstance(s, dict) else "") or "").strip().lstrip("#")
                sid = rs[len(cid) + 1:] if rs.startswith(f"{cid}-") else (rs.split("#", 1)[1] if "#" in rs else rs)
                if cid and sid: keys.add(f"{cid}#{sid}")
    return keys


def _unwrap_fw(mk: str, inner: str) -> str:
    pre, suf = "", ""
    while inner and inner[0] in FW_PUNCT: pre, inner = pre + inner[0], inner[1:]
    while inner and inner[-1] in FW_PUNCT: suf, inner = inner[-1] + suf, inner[:-1]
    while len(inner) >= 2 and (inner[0], inner[-1]) in WRAP_PAIRS: pre, suf, inner = pre + inner[0], inner[-1] + suf, inner[1:-1]
    if not inner.strip(): return pre + suf
    if len(FW_RE.findall(inner)) <= 2: return f"{pre}{mk}{inner}{mk}{suf}"
    hd, sep_c, tl = inner.partition("：")
    return f"{pre}{mk}{hd}{mk}：{tl}{suf}" if (sep_c and hd.strip() and not FW_RE.findall(hd)) else f"{pre}{inner}{suf}"


def _fix_bold_line(line: str) -> str:
    ics: List[str] = []
    masked = ICODE_RE.sub(lambda m: (ics.append(m.group(0)) or f"\x00IC{len(ics) - 1}\x00"), line)
    return re.sub(r"\x00IC(\d+)\x00", lambda m: ics[int(m.group(1))], BOLD_RE.sub(lambda bm: _unwrap_fw(bm.group(1), bm.group(2)), masked))


def lint_draft(text: str, *, otype: str, fw: str, cites: List[str], slice_keys: Set[str], fix: bool, mode: str = "card") -> Dict[str, Any]:
    out_lns, errs, fence, channels, prev_lvl, in_ref, fixed_n, seen_prose_sl = [], [], None, set(), 0, False, 0, set()
    for idx, ln in enumerate(text.replace("\r\n", "\n").splitlines(), 1):
        if mf := FENCE_RE.match(ln.lstrip("> ").strip()):
            mk, tail = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence)
            out_lns.append(ln)
            continue
        if fence is not None:
            if HOST_PATH_RE.search(ln): errs.append(f"L{idx}: 代码围栏内检出宿主机绝对物理路径")
            out_lns.append(ln)
            continue
        if fix and (nl := _fix_bold_line(ln)) != ln:
            fixed_n, ln = fixed_n + 1, nl
        out_lns.append(ln)
        if (hm := HEADING_RE.match(ln)) and fw != "adopted_note":
            lvl, htxt = len(hm.group(1)), hm.group(2).strip()
            in_ref = ("参考来源" in htxt) if lvl <= 2 else in_ref
            if prev_lvl and lvl > prev_lvl + 1: errs.append(f"L{idx}: 标题跨级跳跃（H{prev_lvl} -> H{lvl}）")
            prev_lvl = lvl
            if htxt and htxt[-1] in "。，：；！": errs.append(f"L{idx}: 标题行末禁止带标点符号")
            if re.match(r"^\d+(\.\d+)*[\s.、]", htxt): channels.add("west")
            elif re.match(r"^[一二三四五六七八九十]+[、.]|^（[一二三四五六七八九十]+）", htxt): channels.add("cn")
        scrub = ICODE_RE.sub("`code`", ln)
        if HOST_PATH_RE.search(ln): errs.append(f"L{idx}: 正文检出宿主机绝对物理路径")
        if SPILL_MARKER_RE.search(scrub): errs.append(f"L{idx}: 正文残留微内核查询溢写占位符，禁止将截断预览回写覆盖原卡")
        if fw != "adopted_note":
            is_q = ln.lstrip().startswith(">")
            for mb in BOLD_RE.finditer(scrub):
                inn = mb.group(2)
                if FW_RE.match(inn[:1]) or FW_RE.match(inn[-1:]) or (inn[:1], inn[-1:]) in WRAP_PAIRS or inn[:1] in "”’」』）》" or inn[-1:] in "“‘「『（《" or any(inn.count(o) != inn.count(c) for o, c in PAIR_CHARS): errs.append(f"L{idx}: 加粗/删除线内侧紧贴或未闭合全角标点：{mb.group(0)}")
                elif len(FW_RE.findall(inn)) > 2: errs.append(f"L{idx}: 加粗跨度内含超过 2 个全角标点：{mb.group(0)}")
            if not is_q and (m_q := QUANT_RE.search(scrub)): errs.append(f"L{idx}: 检出禁用数词修辞定语 '{m_q.group(0)}'")
            if not is_q and (m_a := ANTI_AI_RE.search(scrub)): errs.append(f"L{idx}: 检出禁用套话或二元对立句式 '{m_a.group(0)}'")
            if m_c := CEREMONY_RE.search(scrub): errs.append(f"L{idx}: 检出禁用审批仪式词汇 '{m_c.group(0)}'")
            if mode != "workbench" and re.search(r"`\[\[[A-Z][A-Z0-9]*-(?:\d{3,}|[0-9a-f]{6,12})[^`]*\]\]`", ln): errs.append(f"L{idx}: 正文双链禁止外包反引号")
        line_bad_sl: Set[str] = set()
        for pm in (PROSE_SLICE_RE.finditer(ln) if slice_keys else ()):
            seen_prose_sl.add(psk := f"{pm.group(1)}#{pm.group(2)}")
            if psk not in slice_keys and psk not in line_bad_sl:
                line_bad_sl.add(psk)
                errs.append(f"L{idx}: 正文引用的切片锚点不存在 {psk}")
        if mode != "workbench":
            for wm in (m for m in WIKILINK_RE.finditer(scrub) if m.group(1) != "!"):
                tgt, sep, al = wm.group(2).replace("\\|", "|").partition("|")
                tok, _, frag = tgt.strip().partition("#")
                is_sl = bool(re.search(r"-(?:S\d{4,}|TOC)$", tok) or re.match(r"^(?:S\d{4,}|TOC)\b", frag))
                if otype in ("atomic", "moc", "artifact") and fw != "adopted_note" and tok.startswith("SRC-") and not is_sl: errs.append(f"L{idx}: 禁止直接双链原文 SRC 卡 {wm.group(0)}，请改引切片")
                if otype in ("moc", "artifact") and fw != "adopted_note" and not in_ref and (CARD_ID_PFX_RE.match(tok) or tok.startswith("FIG-")) and (not sep or not al.strip() or RAW_ID_ONLY_RE.match(al.strip()) or al.strip().startswith("FIG-")): errs.append(f"L{idx}: 双链须带自然语义别名 [[目标|自然短语]]：{wm.group(0)}")
                if slice_keys and (sk := f"{m_sh.group(1)}#{m_sh.group(2)}" if (m_sh := SLICE_HASH_RE.match(tgt.strip())) else (f"{m_st.group(1)}#{m_st.group(2)}" if (m_st := SLICE_STEM_RE.match(tok)) else "")):
                    seen_prose_sl.add(sk)
                    if sk not in slice_keys and sk not in line_bad_sl:
                        line_bad_sl.add(sk)
                        errs.append(f"L{idx}: 引用的切片不存在 {sk}")
    if fence is not None: errs.append("存在未闭合的代码围栏")
    if len(channels) > 1: errs.append("混用了西式数字与中式汉字标题序号通道")
    new_txt = "\n".join(out_lns) + ("\n" if out_lns else "")
    if otype == "artifact" and fw != "adopted_note" and not TABLE_SEP_RE.search(new_txt): errs.append("研究交付物须至少包含 1 张 Markdown 对比或核查表")
    errs.extend(f"source_citations 切片不存在：{c}" for c in cites if (ms := SLICE_HASH_RE.match(c)) and slice_keys and f"{ms.group(1)}#{ms.group(2)}" not in slice_keys)
    return {"passed": not errs, "mode": mode, "cited_slices_checked": len(seen_prose_sl), "fixed_lines": fixed_n, "error_count": len(errs), "errors": errs[:30], "text": new_txt}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Workbench draft Base64/chunk writer, research-style pre-put linter & batch-put JSON packer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    specs = {"write": [("--domain-dir", dict(required=True)), ("--scope", dict(default="default")), ("--workbench", dict(default="")), ("--to-project-workbench", dict(default="")), ("--name", dict(required=True)), ("--b64", dict(default="")), ("--b64-stdin", dict(action="store_true")), ("--append", dict(action="store_true")), ("--fix", dict(action="store_true"))], "lint": [("--domain-dir", dict(required=True)), ("--scope", dict(default="default")), ("--file", dict(required=True)), ("--mode", dict(choices=["card", "workbench"], default="card")), ("--object-type", dict(default="artifact")), ("--report-framework", dict(default="general_research")), ("--citations", dict(default="")), ("--fix", dict(action="store_true"))], "pack-batch": [("--domain-dir", dict(required=True)), ("--scope", dict(default="default")), ("--workbench", dict(required=True)), ("--spec", dict(default="-")), ("--out", dict(default="batch-drafts-put.json"))]}
    for cn, fls in specs.items():
        sp = sub.add_parser(cn)
        for fl, kw in fls: sp.add_argument(fl, **kw)
    a, dom = (a0 := ap.parse_args(argv)), Path(a0.domain_dir).resolve()
    try:
        sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom, a.scope)
        if a.cmd == "write":
            proj_wb = str(a.to_project_workbench or "").strip()
            if not proj_wb and not a.workbench: raise ValueError("write 须提供 --workbench 或 --to-project-workbench")
            dst = tool_sdk.resolve_workbench_dir(sroot, a.workbench, sdir, project_wb=proj_wb) / Path(a.name).name
            raw_in = base64.b64decode(a.b64 or sys.stdin.read()).decode("utf-8") if (a.b64 or a.b64_stdin) else sys.stdin.read()
            body_out = (dst.read_text("utf-8") if (a.append and dst.is_file() and not dst.is_symlink()) else "") + raw_in
            lint_rep = lint_draft(body_out, otype="artifact", fw="general_research", cites=[], slice_keys=_collect_live_slices(sroot), fix=True, mode="workbench" if proj_wb else "card") if a.fix else None
            body_out = lint_rep["text"] if lint_rep is not None else body_out
            fp = tool_sdk.atomic_write_sandbox(sroot, dst, body_out, system_dir=sdir, exports_dir=edir, allow_workbench=bool(proj_wb))
            data: Any = {"file": fp.relative_to(sroot).as_posix(), "chars": len(body_out), "sha16": tool_sdk.sha16_bytes(fp.read_bytes()), **({"lint": {k: v for k, v in lint_rep.items() if k != "text"}} if lint_rep is not None else {})}
        elif a.cmd == "lint":
            fp = tool_sdk.within_fence(sroot, Path(a.file) if Path(a.file).is_absolute() else (sroot / a.file.lstrip("/")))
            rep = lint_draft(fp.read_text("utf-8"), otype=a.object_type, fw=a.report_framework, cites=[x.strip() for x in a.citations.split(",") if x.strip()], slice_keys=_collect_live_slices(sroot), fix=bool(a.fix), mode=a.mode)
            if a.fix and rep["fixed_lines"] > 0:
                try: tool_sdk.atomic_write_sandbox(sroot, fp, rep["text"], system_dir=sdir, exports_dir=edir, allow_workbench=(a.mode == "workbench"))
                except ValueError: rep["sandbox_fix_skipped"] = True
            data = {k: v for k, v in rep.items() if k != "text"}
        else:
            wdir = tool_sdk.resolve_workbench_dir(sroot, a.workbench, sdir)
            raw_sp = sys.stdin.read() if a.spec == "-" else tool_sdk.within_fence(sroot, Path(a.spec) if Path(a.spec).is_absolute() else (sroot / a.spec.lstrip("/"))).read_text("utf-8")
            parsed_sp = json.loads(raw_sp)
            items = [parsed_sp] if isinstance(parsed_sp, dict) else list(parsed_sp)
            ops = [{**{k: v for k, v in it.items() if k != "body_file"}, **({"body": tool_sdk.within_fence(sroot / sdir / "tmp", Path(bf) if Path(bf).is_absolute() else (sroot / bf.lstrip("/"))).read_text("utf-8")} if (bf := str(it.get("body_file") or "").strip()) else {})} for it in items]
            out_p = tool_sdk.atomic_write_sandbox(sroot, wdir / Path(a.out).name, json.dumps(ops, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
            data = {"count": len(ops), "batch_file": (rel_o := out_p.relative_to(sroot).as_posix()), "next_put_command": f'./gewu.command {alias} put --scope "{sc}" --batch {rel_o}'}
        sys.stdout.write(json.dumps({"ok": True, "pack": "fmt-convert", "action": a.cmd, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0 if (a.cmd != "lint" or data.get("passed")) else 1
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "pack": "fmt-convert", "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
