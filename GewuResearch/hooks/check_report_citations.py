#!/usr/bin/env python3
"""G06 read-only gate probe: pruned os.walk verify G06-artifacts ART- slice citations, wikilink integrity, tables & --draft-file precheck."""
from __future__ import annotations
import argparse, json, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

COLD_STS = {"superseded", "offline", "retired", "declined"}
SKIP_DIRS = {"G01-dropzone", "G03-slices", "M02-workbench", "S10-system", "M01-decision", "_inactive", "_shadows", "_rehearsals"}
WIKILINK_FULL_RE, CARD_ID_RE = re.compile(r"(?<!!)\[\[([^\]|\n]+)(?:\|[^\]]*)?\]\]"), re.compile(r"^((?:PRJ|INQ|SRC|ATM|MOC|FIG|SLP|ART)-(?:[0-9]{4,}|[0-9a-f]{6,12}))\b")
SLICE_STEM_RE, SLICE_HASH_RE = re.compile(r"^(SRC-(?:[0-9]{4,}|[0-9a-f]{6,12}))-(S\d{4})$"), re.compile(r"^(SRC-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?:-[^#]+)?#(S\d{4})(?::L\d+(?:-L?\d+)?)?$")
CEREMONY_RE, TABLE_SEP_RE = re.compile(r"(?:架构委员会审批|EAC会签|SAG评审单|十八张矩阵总表)"), re.compile(r"(?m)^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$")
PFX_SUB = {"ART-": ("G06-artifacts", "G07-artifacts"), "SRC-": ("G02-source",), "ATM-": ("G04-atoms", "G05-atoms"), "MOC-": ("G05-moc", "G06-moc"), "FIG-": ("G06-artifacts", "G04-figures"), "SLP-": ("G04-atoms", "G05-atoms")}


def _resolve_pkg_proj(snap: Optional[Path], args: argparse.Namespace) -> Optional[str]:
    pkg = str(args.package or "").strip()
    if snap is None or not pkg or not (proot := snap / "50-projects").is_dir() or proot.is_symlink(): return None
    if (proot / pkg).is_dir() and not (proot / pkg).is_symlink(): return pkg
    subs = PFX_SUB.get(pkg[:4], ())
    for pd in sorted(proot.iterdir()):
        if not pd.is_dir() or pd.is_symlink(): continue
        if any((pd / s).is_dir() and any((pd / s).glob(f"{pkg}-*.md")) for s in subs): return pd.name
        if pkg.startswith("PRJ-") and any(mp.is_file() and re.search(rf'^\s*id\s*:\s*["\']?{re.escape(pkg)}["\']?\s*$', mp.read_text("utf-8", errors="ignore")[:600], re.M) for mp in (*sorted(pd.glob("MANIFEST-*.md")), *sorted(pd.glob("manifest-*.md")))): return pd.name
    return None


def _parse_card(fp: Path, *, allow_headless: bool = False, dflt_fw: str = "general_research") -> Optional[Tuple[Dict[str, Any], str]]:
    raw = fp.read_text("utf-8", errors="replace").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return ({"id": fp.stem, "object_type": "artifact", "report_framework": dflt_fw}, raw.strip()) if allow_headless else None
    ei = raw.find("\n---\n", 4); meta: Dict[str, Any] = {}; ck = ""
    for ln in raw[4:ei].splitlines():
        st = ln.strip()
        if not st or st.startswith("#"): continue
        if ck and ln.startswith("  - "): meta.setdefault(ck, []).append(st[2:].strip().strip("\"'")); continue
        ck = ""
        if ":" not in st: continue
        k, v = (x.strip() for x in st.split(":", 1))
        if not v: meta[k], ck = [], k
        else: meta[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")] if (v.startswith("[") and v.endswith("]")) else v.strip("\"'")
    if allow_headless: meta.setdefault("id", fp.stem); meta.setdefault("object_type", "artifact"); meta.setdefault("report_framework", dflt_fw)
    return (meta, raw[ei + 5:].split("<!-- gewu:auto:start -->", 1)[0].strip()) if meta.get("id") else None


def _load_slice_dir(sd: Path, keys: Set[str]) -> None:
    if not sd.is_dir() or sd.is_symlink(): return
    if (ip := sd / "index.json").is_file() and not ip.is_symlink():
        try:
            obj = json.loads(ip.read_text("utf-8")); cid = str(obj.get("source_id") or sd.name).strip()
            for s in obj.get("slices") or []:
                raw_sid = str((s.get("id") if isinstance(s, dict) else "") or "").strip().lstrip("#")
                sid = raw_sid[len(cid) + 1:] if raw_sid.startswith(f"{cid}-") else (raw_sid.split("#", 1)[1] if "#" in raw_sid else raw_sid)
                if cid and sid: keys.add(f"{cid}#{sid}"); keys.add(f"{cid}-{sid}")
            return
        except (OSError, json.JSONDecodeError): pass
    for fp in sorted(sd.glob("*.md")):
        if m := SLICE_STEM_RE.match(fp.stem): keys.add(f"{m.group(1)}#{m.group(2)}"); keys.add(f"{m.group(1)}-{m.group(2)}")


def _collect_slice_keys(snap: Path, tproj: Optional[str]) -> Set[str]:
    keys: Set[str] = set()
    for sp in (snap / "G03-slices", snap / "G01-文献入库/slices"):
        if sp.is_dir() and not sp.is_symlink():
            for sd in sorted(sp.iterdir()): _load_slice_dir(sd, keys)
    return keys


def _scan_active_cards(snap: Path, tproj: Optional[str]) -> Dict[str, Tuple[Dict[str, Any], str]]:
    cards: Dict[str, Tuple[Dict[str, Any], str]] = {}
    for cur_s, dnames, fnames in os.walk(snap, topdown=True, followlinks=False):
        cur_p = Path(cur_s); rparts = cur_p.relative_to(snap).parts
        dnames[:] = sorted(d for d in dnames if not d.startswith(".") and d not in SKIP_DIRS and (not tproj or rparts != ("50-projects",) or d == tproj))
        for fn in sorted(fnames):
            if fn.endswith(".md") and (parsed := _parse_card(cur_p / fn)): cards[str(parsed[0]["id"])] = parsed
    return cards


def _ensure_cross_ref(snap: Optional[Path], tproj: Optional[str], cid: str, cards: Dict[str, Tuple[Dict[str, Any], str]], slice_keys: Set[str]) -> None:
    if snap is None or not tproj: return
    if cid.startswith("SRC-"):
        for pat in (f"50-projects/*/G01-文献入库/slices/{cid}", f"50-projects/*/G01-文献入库/21-slices/{cid}", f"50-projects/*/40-memory/21-slices/{cid}"):
            for sd in snap.glob(pat): _load_slice_dir(sd, slice_keys)
    elif cid not in cards and (subs := PFX_SUB.get(cid[:4], ())):
        for sub in subs:
            for fp in snap.glob(f"50-projects/*/{sub}/{cid}-*.md"):
                if "_inactive" not in fp.parts and (parsed := _parse_card(fp)): cards[str(parsed[0]["id"])] = parsed


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only G06 citation and framework probe for GewuResearch ART deliverables")
    for flg, dflt in (("--snapshot-root", ""), ("--package", ""), ("--draft-file", ""), ("--report-framework", "general_research"), ("--citations", "")): ap.add_argument(flg, default=dflt)
    args = ap.parse_args(argv)
    if not args.snapshot_root and not args.draft_file: raise SystemExit("--snapshot-root or --draft-file required")
    snap = Path(args.snapshot_root) if args.snapshot_root else None
    tproj = _resolve_pkg_proj(snap, args)
    slice_keys = _collect_slice_keys(snap, tproj) if snap and snap.is_dir() else set()
    cards = _scan_active_cards(snap, tproj) if snap and snap.is_dir() else {}
    failures: List[str] = []; blames: List[str] = []
    if args.draft_file:
        dp = Path(args.draft_file); pd = _parse_card(dp, allow_headless=True, dflt_fw=args.report_framework)
        if not pd: failures.append(f"无法读取草稿：{dp.name}"); targets: List[str] = []
        else:
            if args.citations: pd[0]["source_citations"] = [x.strip() for x in args.citations.split(",") if x.strip()]
            did = str(pd[0]["id"]); cards[did] = pd; targets = [did]
    else:
        targets = [args.package] if args.package else [cid for cid, (m, _) in cards.items() if m.get("object_type") == "artifact" and str(m.get("status") or "") not in COLD_STS]
        if not targets: failures.append("未找到待核验的活跃 ART 交付物")
    for rid in targets:
        if rid not in cards: failures.append(f"指定的 ART 交付物不存在：{rid}"); continue
        meta, body = cards[rid]; fw = str(meta.get("report_framework") or "general_research")
        wl_targets = [t.replace("\\", "").strip() for t in WIKILINK_FULL_RE.findall(body)]
        yaml_cites = [str(x).strip() for k in ("source_citations", "upstream_ids", "member_ids") for x in (meta.get(k) or []) if str(x).strip()]
        if fw == "adopted_note":
            for t in [*wl_targets, *yaml_cites]:
                bt = t.split("#", 1)[0].strip()
                if cards and (m := CARD_ID_RE.match(bt)) and not SLICE_STEM_RE.match(bt) and not bt.endswith("-TOC"):
                    _ensure_cross_ref(snap, tproj, m.group(1), cards, slice_keys)
                    if m.group(1) not in cards or str(cards[m.group(1)][0].get("status") or "") in COLD_STS:
                        failures.append(f"{rid}: 工作台收编笔记引用了不存在或已冷冻的卡片 {m.group(1)}"); blames.append(rid)
            continue
        ref_slices, ref_mocs, raw_src = [], [], []
        for t in [*yaml_cites, *wl_targets]:
            if m_sh := SLICE_HASH_RE.match(t):
                _ensure_cross_ref(snap, tproj, m_sh.group(1), cards, slice_keys); key = f"{m_sh.group(1)}#{m_sh.group(2)}"
                if slice_keys and key not in slice_keys: failures.append(f"{rid}: 引用的切片不存在 {key}"); blames.append(rid)
                else: ref_slices.append(key)
            elif m_st := SLICE_STEM_RE.match(t.split("#", 1)[0].strip()):
                _ensure_cross_ref(snap, tproj, m_st.group(1), cards, slice_keys); key = f"{m_st.group(1)}#{m_st.group(2)}"
                if slice_keys and key not in slice_keys: failures.append(f"{rid}: 引用的切片不存在 {t}"); blames.append(rid)
                else: ref_slices.append(key)
            else:
                bt = t.split("#", 1)[0].strip()
                if bt.startswith("SRC-") and not bt.endswith("-TOC") and t in wl_targets: raw_src.append(bt)
                elif cards and (mc := CARD_ID_RE.match(bt)):
                    cid_r = mc.group(1); _ensure_cross_ref(snap, tproj, cid_r, cards, slice_keys)
                    if cid_r not in cards or str(cards[cid_r][0].get("status") or "") in COLD_STS: failures.append(f"{rid}: 引用了不存在或已冷冻的卡片 {cid_r}"); blames.append(rid)
                    elif cards[cid_r][0].get("object_type") == "moc": ref_mocs.append(cid_r)
        if raw_src: failures.append(f"{rid}: 禁止在正文或双链直接引用原文 SRC 卡片（{', '.join(list(dict.fromkeys(raw_src))[:3])}），请改引切片锚点"); blames.append(rid)
        if fw == "interactive_focus":
            if (slice_keys or snap is not None) and not ref_slices: failures.append(f"{rid}: 互动快速聚焦研报须引用有效来源切片（source_citations 或 [[SRC-...#S0001]]）"); blames.append(rid)
        elif snap is not None:
            if slice_keys and (not ref_slices or not ref_mocs): failures.append(f"{rid}: 自主论证/通用深研交付物须引用有效来源切片（source_citations 或 [[SRC-...#S0001]]）与活跃 MOC"); blames.append(rid)
            elif not slice_keys and not ref_mocs: failures.append(f"{rid}: 自主论证/通用深研交付物须关联至少 1 张活跃 MOC"); blames.append(rid)
        if not TABLE_SEP_RE.search(body): failures.append(f"{rid}: 研究交付物须至少包含 1 张结构化核查或证据对比表"); blames.append(rid)
        if CEREMONY_RE.search(body): failures.append(f"{rid}: 检出被剪枝律禁止的架构委员会审批流或人工交叉大表仪式文本"); blames.append(rid)
    sys.stdout.write(json.dumps({"passed": not failures, "failures": failures, "blame_ids": sorted(dict.fromkeys(blames))}, ensure_ascii=False) + "\n")
    return 0 if not failures else 1


if __name__ == "__main__": raise SystemExit(main())
