#!/usr/bin/env python3
"""G06 read-only gate probe: verify G06-artifacts ART- slice citations, wikilink integrity, tables & --draft-file precheck."""
from __future__ import annotations
import argparse, csv, json, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

COLD_STS = {"superseded", "offline", "retired", "declined"}
SKIP_DIRS = {"G01-dropzone", "G03-slices", "M02-workbench", "S10-system", "M01-decision", "_inactive", "_shadows", "_rehearsals"}
FENCE_RE, INLINE_CODE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$"), re.compile(r"(`+)(?!`)(?:(?!\1).)+?(?<!`)\1")
WIKILINK_FULL_RE, CARD_ID_RE = re.compile(r"(?<!!)\[\[([^\]|\n]+)(?:\|[^\]]*)?\]\]"), re.compile(r"^((?:PRJ|INQ|SRC|ATM|MOC|FIG|ART)-(?:[0-9]{4,}|[0-9a-f]{6,12}))\b")
SLICE_STEM_RE, SLICE_HASH_RE = re.compile(r"^(SRC-(?:[0-9]{4,}|[0-9a-f]{6,12}))-(S\d{4,})$"), re.compile(r"^(SRC-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?:-[^#]+)?#(S\d{4,})(?::L\d+(?:-L?\d+)?)?$")
CEREMONY_RE, TABLE_SEP_RE = re.compile(r"(?:架构委员会审批|EAC会签|SAG评审单|十八张矩阵总表)"), re.compile(r"(?m)^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$")


def _strip_code(body: str) -> str:
    out, fence = [], None
    for raw_ln in body.splitlines():
        if mf := FENCE_RE.match(re.sub(r"^(?: {0,3}>\s?)+", "", raw_ln)):
            mk, tail = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence)
        elif fence is None:
            out.append(INLINE_CODE_RE.sub("`code`", raw_ln))
    return "\n".join(out)


def _parse_card(fp: Path, *, allow_headless: bool = False, dflt_fw: str = "general_research") -> Optional[Tuple[Dict[str, Any], str]]:
    raw = fp.read_text("utf-8", errors="replace").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return ({"id": fp.stem, "object_type": "artifact", "report_framework": dflt_fw}, raw.strip()) if allow_headless else None
    ei, meta, ck = raw.find("\n---\n", 4), {}, ""
    for ln in raw[4:ei].splitlines():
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
        for fk, fv in (("id", fp.stem), ("object_type", "artifact"), ("report_framework", dflt_fw)):
            meta.setdefault(fk, fv)
    return (meta, raw[ei + 5 :].split("<!-- gewu:auto:start -->", 1)[0].strip()) if meta.get("id") else None


def _collect_slice_keys(snap: Path) -> Set[str]:
    keys, sp = set(), snap / "G03-slices"
    for sd in (sorted(sp.iterdir()) if (sp.is_dir() and not sp.is_symlink()) else ()):
        if not sd.is_dir() or sd.is_symlink():
            continue
        ip = sd / "index.json"
        if ip.is_file() and not ip.is_symlink():
            try:
                obj = json.loads(ip.read_text("utf-8"))
                cid = str(obj.get("source_id") or sd.name).strip()
                for s in obj.get("slices") or []:
                    rs = str((s.get("id") if isinstance(s, dict) else "") or "").strip().lstrip("#")
                    sid = rs[len(cid) + 1 :] if rs.startswith(f"{cid}-") else (rs.split("#", 1)[1] if "#" in rs else rs)
                    if cid and sid:
                        keys.update((f"{cid}#{sid}", f"{cid}-{sid}"))
                continue
            except (OSError, json.JSONDecodeError):
                pass
        keys.update(k for fp in sorted(sd.glob("*.md")) if (m := SLICE_STEM_RE.match(fp.stem)) for k in (f"{m.group(1)}#{m.group(2)}", f"{m.group(1)}-{m.group(2)}"))
    return keys


def _scan_active_cards(snap: Path) -> Dict[str, Tuple[Dict[str, Any], str]]:
    cards: Dict[str, Tuple[Dict[str, Any], str]] = {}
    for cur_s, dnames, fnames in os.walk(snap, topdown=True, followlinks=False):
        cur_p = Path(cur_s)
        dnames[:] = sorted(d for d in dnames if not d.startswith(".") and d not in SKIP_DIRS)
        for fn in sorted(fnames):
            if fn.endswith(".md") and (parsed := _parse_card(cur_p / fn)):
                cards[str(parsed[0]["id"])] = parsed
    return cards


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only G06 citation and framework probe for GewuResearch ART deliverables")
    for flg, dflt in (("--snapshot-root", ""), ("--package", ""), ("--draft-file", ""), ("--report-framework", "general_research"), ("--citations", "")):
        ap.add_argument(flg, default=dflt)
    args = ap.parse_args(argv)
    if not args.snapshot_root and not args.draft_file:
        raise SystemExit("--snapshot-root or --draft-file required")
    snap = Path(args.snapshot_root) if args.snapshot_root else None
    slice_keys = _collect_slice_keys(snap) if (snap and snap.is_dir()) else set()
    cards = _scan_active_cards(snap) if (snap and snap.is_dir()) else {}
    failures, blames, targets = [], [], []
    if args.draft_file:
        dp = Path(args.draft_file)
        if not (pd := _parse_card(dp, allow_headless=True, dflt_fw=args.report_framework)):
            failures.append(f"无法读取草稿：{dp.name}")
        else:
            if args.citations:
                pd[0]["source_citations"] = [x.strip() for x in args.citations.split(",") if x.strip()]
            cards[str(pd[0]["id"])] = pd
            targets = [str(pd[0]["id"])]
    else:
        targets = [args.package] if args.package else [cid for cid, (m, _) in cards.items() if m.get("object_type") == "artifact" and str(m.get("status") or "") not in COLD_STS]
        if not targets:
            failures.append("未找到待核验的活跃 ART 交付物")
    for rid in targets:
        if rid not in cards:
            failures.append(f"指定的 ART 交付物不存在：{rid}")
            continue
        meta, body = cards[rid]
        prose_body, fw = _strip_code(body), str(meta.get("report_framework") or "general_research")
        wl_targets = [t.replace("\\", "").strip() for t in WIKILINK_FULL_RE.findall(prose_body)]
        yaml_cites = [str(x).strip() for k in ("source_citations", "upstream_ids", "member_ids") for x in (meta.get(k) or []) if str(x).strip()]
        if fw == "adopted_note":
            bad_ad = [m.group(1) for t in [*wl_targets, *yaml_cites] if cards and (bt := t.split("#", 1)[0].strip()) and (m := CARD_ID_RE.match(bt)) and not SLICE_STEM_RE.match(bt) and not bt.endswith("-TOC") and (m.group(1) not in cards or str(cards[m.group(1)][0].get("status") or "") in COLD_STS)]
            failures.extend(f"{rid}: 工作台收编笔记引用了不存在或已冷冻的卡片 {c}" for c in bad_ad)
            blames.extend([rid] if bad_ad else [])
            continue
        ref_slices, ref_mocs, raw_src, r_errs = [], [], [], []
        for t in [*yaml_cites, *wl_targets]:
            gm = SLICE_HASH_RE.match(t) or SLICE_STEM_RE.match(t.split("#", 1)[0].strip())
            bt = t.split("#", 1)[0].strip()
            if gm:
                key = f"{gm.group(1)}#{gm.group(2)}"
                (r_errs.append(f"{rid}: 引用的切片不存在 {key}") if (slice_keys and key not in slice_keys) else ref_slices.append(key))
            elif bt.startswith("SRC-") and not bt.endswith("-TOC") and t in wl_targets:
                raw_src.append(bt)
            elif cards and (mc := CARD_ID_RE.match(bt)):
                cid_r = mc.group(1)
                if cid_r not in cards or str(cards[cid_r][0].get("status") or "") in COLD_STS:
                    r_errs.append(f"{rid}: 引用了不存在或已冷冻的卡片 {cid_r}")
                elif cards[cid_r][0].get("object_type") == "moc":
                    ref_mocs.append(cid_r)
        if raw_src:
            r_errs.append(f"{rid}: 禁止在正文或双链直接引用原文 SRC 卡片（{', '.join(list(dict.fromkeys(raw_src))[:3])}），请改引切片锚点")
        if fw == "interactive_focus" and (slice_keys or snap is not None) and not ref_slices:
            r_errs.append(f"{rid}: 互动快速聚焦研报须引用有效来源切片（source_citations 或 [[SRC-...#S0001]]）")
        elif fw != "interactive_focus" and snap is not None and ((slice_keys and (not ref_slices or not ref_mocs)) or (not slice_keys and not ref_mocs)):
            r_errs.append(f"{rid}: 自主论证/通用深研交付物须引用有效来源切片与活跃 MOC" if slice_keys else f"{rid}: 自主论证/通用深研交付物须关联至少 1 张活跃 MOC")
        r_errs.extend(([f"{rid}: 研究交付物须至少包含 1 张结构化核查或证据对比表"] if not TABLE_SEP_RE.search(prose_body) else []) + ([f"{rid}: 检出被剪枝律禁止的架构委员会审批流或人工交叉大表仪式文本"] if CEREMONY_RE.search(prose_body) else []))
        if r_errs:
            failures.extend(r_errs)
            blames.append(rid)
    sys.stdout.write(json.dumps({"passed": not failures, "failures": failures, "blame_ids": sorted(dict.fromkeys(blames))}, ensure_ascii=False) + "\n")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
