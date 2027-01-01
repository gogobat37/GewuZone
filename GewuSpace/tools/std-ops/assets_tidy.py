#!/usr/bin/env python3
# gewu-budget: std-ops
"""Audit & tidy volume attachments: migrate partition binaries to 90-system/assets/<doc>/, normalize dirs, prune small images & orphans."""
from __future__ import annotations
import argparse, json, os, re, shutil, struct, subprocess, sys, urllib.parse
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tool_sdk  # type: ignore
TEXT_PARTS, TEXT_EXTS, UNMANAGED = frozenset({"20-library", "30-artifacts", "40-memory", "G02-source", "G04-atoms", "G05-moc", "G06-artifacts", "G04-figures", "G05-atoms", "G06-moc", "G07-artifacts"}), frozenset({".md", ".json", ".canvas"}), frozenset({"00-dropzone", "05-dropzone", "G01-dropzone", "10-journal", "50-workbench", "60-workbench", "M01-decision", "M02-workbench"})
SLICE_DIRS_DEFAULT = frozenset({"slices", "21-slices", "30-slices", "G03-slices"})
def _load_layout_sets(dom_dir: Optional[Path]) -> Tuple[Set[str], Set[str], Set[str]]:
    tp, um, sl = set(TEXT_PARTS), set(UNMANAGED), set(SLICE_DIRS_DEFAULT)
    if dom_dir is None or not dom_dir.is_dir(): return tp, um, sl
    lp, bp = dom_dir / "schema/layout.yaml", dom_dir / "blueprint.yaml"
    if lp.is_file() and not lp.is_symlink():
        ltxt = lp.read_text("utf-8", errors="ignore")
        if m_p := re.search(r"(?m)^partitions:\s*\n((?:  [^\n]+\n)+)", ltxt):
            tp.update(v.strip().strip("\"'").split("/", 1)[0] for v in re.findall(r":\s*([^\s#]+)", m_p.group(1)) if v.strip().strip("\"'"))
        for m_z in re.finditer(r'(?m)^  ([A-Za-z0-9._-]+):\s*(?:\{[^}\n]*kind:\s*["\']?(?:staging|unmanaged)["\']?|\n(?:    [^\n]+\n)*?    kind:\s*["\']?(?:staging|unmanaged)["\']?)', ltxt): um.add(m_z.group(1))
        for d in re.findall(r'["\']([A-Za-z0-9._/-]*slice[A-Za-z0-9._/-]*)["\']', ltxt, re.I): sl.add(d.strip("/").split("/", 1)[0])
    if bp.is_file() and not bp.is_symlink():
        btxt = bp.read_text("utf-8", errors="ignore")
        if m_lp := re.search(r"(?m)^\s+legacy_partitions:\s*\[([^\]]*)\]", btxt):
            tp.update(x.strip().strip("\"'").split("/", 1)[0] for x in m_lp.group(1).split(",") if x.strip().strip("\"'"))
    return tp, um, sl
IMG_EXTS, CARD_ID_RE = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".bmp", ".avif"}), re.compile(r"^((?:PRJ|INQ|SRC|ATM|MOC|FIG|SLP|ART|PRD|REF|STG|SCN|REQ|GRP|PG|DAT|CMP|THM|DLV)-(?:[0-9]{3,}|[0-9a-f]{6,12}))\b")
FENCE_RE, OBS_EMB_RE, MD_LNK_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$"), re.compile(r"!\[\[([^\]|#\n]+)(?:#[^\]|\n]*)?(?:\|([^\]\n]*))?\]\]"), re.compile(r"(!?\[[^\]]*\]\(\s*)([^)\s\"']+)(\s+(?:\"[^\"]*\"|'[^']*'))?(\s*\))")
_safe_fn, _safe_stem, _mentions = (lambda s: re.sub(r"[()\s\"'<>[\]#?]+", "-", s).strip("-") or s), (lambda s: re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", s.strip()).strip("-.")[:80] or "unassigned"), (lambda txt, fn: (fn in txt) or ((q := urllib.parse.quote(fn)) != fn and q in txt))
def _img_dims(b: bytes, ext: str) -> Optional[Tuple[int, int]]:
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24: return struct.unpack(">II", b[16:24])
    if b[:6] in (b"GIF87a", b"GIF89a") and len(b) >= 10: return struct.unpack("<HH", b[6:10])
    if b[:2] == b"BM" and len(b) >= 26:
        w, h = struct.unpack("<ii", b[18:26])
        return abs(w), abs(h)
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP" and len(b) >= 30:
        ck, (a, c, d, e), (w0, h0) = b[12:16], b[21:25], struct.unpack("<HH", b[26:30])
        return (w0 & 0x3FFF, h0 & 0x3FFF) if ck == b"VP8 " else ((1 + (((c & 0x3F) << 8) | a), 1 + (((e & 0xF) << 10) | (d << 2) | ((c & 0xC0) >> 6))) if ck == b"VP8L" else ((1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")) if ck == b"VP8X" else None))
    if b"ftypavif" in b[:32] and (ix := b.find(b"ispe")) != -1 and ix + 16 <= len(b): return struct.unpack(">II", b[ix + 8:ix + 16])
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(b):
            while i < len(b) and b[i] != 0xFF: i += 1
            while i < len(b) and b[i] == 0xFF: i += 1
            if i + 3 >= len(b): break
            if (m := b[i]) in (0xD8, 0xD9) or 0xD0 <= m <= 0xD7:
                i += 1
                continue
            if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and i + 8 <= len(b): return struct.unpack(">HH", b[i + 4:i + 8])[::-1]
            i += 1 + struct.unpack(">H", b[i + 1:i + 3])[0]
    if ext == ".svg" or b"<svg" in b[:1024].lower():
        t = b[:4096].decode("utf-8", errors="ignore")
        mw, mh, mv = re.search(r'\bwidth\s*=\s*["\']([\d.]+)(?:px)?["\']', t, re.I), re.search(r'\bheight\s*=\s*["\']([\d.]+)(?:px)?["\']', t, re.I), re.search(r'viewBox\s*=\s*["\'][-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)', t, re.I)
        return (int(float(mw.group(1))), int(float(mh.group(1)))) if (mw and mh) else ((int(float(mv.group(1))), int(float(mv.group(2)))) if mv else None)
    return None
def _is_small(fp: Path, min_px: int, min_b: int) -> bool:
    if (ext := fp.suffix.lower()) not in IMG_EXTS or (min_px <= 0 and min_b <= 0): return False
    b = fp.read_bytes()
    dm = _img_dims(b, ext)
    return True if (min_px > 0 and dm and (dm[0] < min_px or dm[1] < min_px)) else bool(min_b > 0 and ((len(b) < min_b and "<text" not in b[:8192].decode("utf-8", errors="ignore").lower()) if ext == ".svg" else len(b) < min_b))
def _scan_volume(sroot: Path, sdir: str, edir: str, text_parts: Optional[Set[str]] = None, unm_dirs: Optional[Set[str]] = None, slice_dirs: Optional[Set[str]] = None, use_id_dir: bool = False) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], List[Path], List[Path]]:
    tp_s, um_s, sl_s = (text_parts or TEXT_PARTS), (unm_dirs or UNMANAGED), (slice_dirs or SLICE_DIRS_DEFAULT)
    cards, udocs, part_bins, a20_dirs, skip_top = {}, {}, [], [], {sdir, edir, "00-index", "_shadows", "_rehearsals"}
    for cur_s, dnames, fnames in os.walk(sroot, topdown=True, followlinks=False):
        dnames[:] = sorted(d for d in dnames if not d.startswith("."))
        cur_p = Path(cur_s)
        rparts = cur_p.relative_to(sroot).parts
        if rparts and rparts[0] in skip_top:
            dnames[:] = []
            continue
        in_unm = any(u in rparts for u in um_s)
        in_txt = bool(rparts and (rparts[0] in tp_s or (len(rparts) >= 3 and rparts[0] in ("50-projects", "60-projects") and rparts[2] in tp_s))) and not in_unm
        if in_txt and cur_p.name == "20-assets": a20_dirs.append(cur_p)
        for fn in (f for f in sorted(fnames) if not f.startswith(".")):
            fp, rel, ext = cur_p / fn, (cur_p / fn).relative_to(sroot).as_posix(), Path(fn).suffix.lower()
            if in_unm or ext == ".canvas":
                if (in_unm and ext in (".md", ".canvas", ".html", ".htm")) or (not in_unm and ext == ".canvas"): udocs[rel] = {"stem": _safe_stem(fp.stem), "fp": fp, "txt": fp.read_text("utf-8", errors="ignore")}
            elif in_txt and ("20-assets" in rparts or ext not in TEXT_EXTS): part_bins.append(fp)
            elif ext == ".md" and not any(sd in rparts for sd in sl_s):
                raw = fp.read_text("utf-8", errors="ignore").replace("\r\n", "\n")
                if not raw.startswith("---\n") or "\n---\n" not in raw[4:] or not (m_id := re.search(r'^id:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', (fm := raw[4:(ei := raw.find("\n---\n", 4))]), re.M)): continue
                cid, m_ot, m_pj = m_id.group(1), re.search(r'^object_type:\s*["\']?([a-z0-9_]+)["\']?\s*$', fm, re.M), re.search(r'^project_id:\s*["\']?([^"\'\r\n]+)["\']?\s*$', fm, re.M)
                has_sl, is_frz = ("slices_dir=" in fm or any((sroot / f"{sd}/{cid}/index.json").is_file() for sd in sl_s) or (sroot / f"40-memory/21-slices/{cid}/index.json").is_file() or any(sroot.glob(f"50-projects/*/G01-文献入库/slices/{cid}/index.json")) or any(sroot.glob(f"50-projects/*/G01-文献入库/21-slices/{cid}/index.json")) or any(sroot.glob(f"50-projects/*/40-memory/21-slices/{cid}/index.json"))), bool(re.search(r'^(?:status:\s*["\']?frozen["\']?|frozen_by_package:\s*["\']?[A-Za-z])', fm, re.M))
                cards[cid] = {"id": cid, "stem": fp.stem, "ast_dir": (cid if use_id_dir else fp.stem), "rel": rel, "fp": fp, "otype": (m_ot.group(1) if m_ot else ""), "pid": (m_pj.group(1).strip() if m_pj else ""), "has_ad": ("assets_dir=" in fm), "frozen": is_frz, "body": raw[ei + 5:].split("\n<!-- gewu:auto:start -->", 1)[0], "has_slices": has_sl}
    return cards, udocs, part_bins, a20_dirs
def _rewrite_body(body: str, rel_up: str, sdir: str, stem: str, fmap: Dict[str, str], drops: Set[str], keep_obs: bool = False, wiki_img: bool = False) -> str:
    out, fence = [], None
    def _rl(m: re.Match[str]) -> str:
        t = m.group(2).strip()
        bn = Path(urllib.parse.unquote(t)).name if not t.startswith(("http://", "https://", "data:", "#", "mailto:")) else ""
        if bn in drops and m.group(1).startswith("!"): return ""
        if bn in fmap and ("20-assets/" in t or f"{sdir}/assets/" in t or "/" not in t):
            if wiki_img and m.group(1).startswith("!") and Path(fmap[bn]).suffix.lower() in IMG_EXTS: return f"![[{sdir}/assets/{stem}/{fmap[bn]}]]"
            return f"{m.group(1)}{rel_up}{sdir}/assets/{stem}/{fmap[bn]}{m.group(3) or ''}{m.group(4)}"
        return m.group(0)
    for ln in body.splitlines():
        if mf := FENCE_RE.match(ln.lstrip("> ").strip()):
            mk, tl = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tl else fence)
            out.append(ln)
            continue
        if fence is not None:
            out.append(ln)
            continue
        ln = OBS_EMB_RE.sub(lambda m: "" if (fn := Path(urllib.parse.unquote(m.group(1).strip())).name) in drops else (f"![[{sdir}/assets/{stem}/{fmap[fn]}]]" if (wiki_img and fn in fmap and Path(fmap[fn]).suffix.lower() in IMG_EXTS) else (f"![{(m.group(2) or Path(fn).stem).strip()}]({rel_up}{sdir}/assets/{stem}/{fmap[fn]})" if (not keep_obs and fn in fmap) else m.group(0))), ln)
        out.append(re.sub(r"(?<!!)\[\s*\]\([^)\n]*\)", "", MD_LNK_RE.sub(_rl, ln)))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"
def build_plan(sroot: Path, sdir: str, edir: str, ast_ots: Set[str], min_px: int, min_b: int, *, dom_dir: Optional[Path] = None, use_id_dir: bool = False) -> Dict[str, Any]:
    tp_s, um_s, sl_s = _load_layout_sets(dom_dir)
    cards, udocs, part_bins, a20_dirs = _scan_volume(sroot, sdir, edir, tp_s, um_s, sl_s, use_id_dir=use_id_dir)
    ast_root = sroot / sdir / "assets"
    cstage: Dict[str, Dict[str, Path]] = {}
    fmap: Dict[str, Dict[str, str]] = {}
    cdrops: Dict[str, Set[str]] = {}
    udrops: Dict[str, Set[str]] = {}
    umoves: List[Tuple[Path, str, List[str]]] = []
    part_rm, part_orph, stale_dirs, sys_orph, loose_rm, small_imgs, handled = [], [], [], [], [], [], set()
    def _stg(cid: str, fp: Path) -> None:
        sfn = _safe_fn(fp.name)
        cstage.setdefault(cid, {})[sfn] = fp
        fmap.setdefault(cid, {})[fp.name] = sfn
        fmap[cid][sfn] = sfn
    _drop = lambda fp: (small_imgs.append(fp), [cdrops.setdefault(c["id"], set()).add(fp.name) for c in cards.values() if _mentions(c["body"], fp.name)], [udrops.setdefault(r, set()).add(fp.name) for r, u in udocs.items() if _mentions(u["txt"], fp.name)])
    _pick_u = lambda rels: sorted(rels, key=lambda r: (1 if Path(r).name.startswith("slides-") else 0, len(Path(r).stem), r))[0]
    for fp in part_bins:
        if _is_small(fp, min_px, min_b):
            _drop(fp)
            continue
        rpts = fp.relative_to(sroot).parts
        ocids = [p for p in rpts if p in cards and cards[p]["otype"] in ast_ots] or ([m0.group(1)] if ((m0 := CARD_ID_RE.match(fp.name)) and m0.group(1) in cards and cards[m0.group(1)]["otype"] in ast_ots) else [])
        if not ocids:
            pj, hs = (rpts[1] if (len(rpts) >= 3 and rpts[0] == "50-projects") else ""), [c["id"] for c in cards.values() if c["otype"] in ast_ots and _mentions(c["body"], fp.name)]
            ocids = [cid for cid in hs if pj and f"/{pj}/" in f"/{cards[cid]['rel']}"] or hs
        if ocids:
            [_stg(cid, fp) for cid in ocids]
            part_rm.append(fp)
        elif uhs := [r for r, u in udocs.items() if _mentions(u["txt"], fp.name)]:
            umoves.append((fp, f"{sdir}/assets/{udocs[_pick_u(uhs)]['stem']}/{fp.name}", uhs))
            part_rm.append(fp)
        else: part_orph.append(fp)
    if ast_root.is_dir() and not ast_root.is_symlink():
        for sub in (s for s in sorted(ast_root.iterdir()) if not s.name.startswith(".") and s.is_dir() and not s.is_symlink()):
            if (mc := CARD_ID_RE.match(sub.name)) and (cid := mc.group(1)) in cards and cards[cid]["otype"] in ast_ots and cards[cid]["ast_dir"] != sub.name:
                for fp in (f for f in sorted(sub.rglob("*")) if f.is_file() and not f.name.startswith(".")):
                    (_drop(fp) if _is_small(fp, min_px, min_b) else _stg(cid, fp))
                    handled.add(fp)
                stale_dirs.append(sub)
        for fp in (f for f in sorted(ast_root.rglob("*")) if f.is_file() and not f.name.startswith(".") and f not in handled):
            if _is_small(fp, min_px, min_b):
                _drop(fp)
                continue
            ar, chs, uhs = fp.relative_to(ast_root).parts, [c["id"] for c in cards.values() if c["otype"] in ast_ots and _mentions(c["body"], fp.name)], [r for r, u in udocs.items() if _mentions(u["txt"], fp.name)]
            if len(ar) == 2 and any(c["ast_dir"] == ar[0] for c in cards.values()):
                if not _mentions(next(c for c in cards.values() if c["ast_dir"] == ar[0])["body"], fp.name) and not chs and not uhs: sys_orph.append(fp)
            elif len(ar) == 2 and not CARD_ID_RE.match(ar[0]) and ar[0] in {udocs[r]["stem"] for r in uhs}: continue
            elif chs:
                [_stg(cid, fp) for cid in chs]
                loose_rm.append(fp)
            elif uhs: (umoves.append((fp, dst_r, uhs)), loose_rm.append(fp)) if fp.relative_to(sroot).as_posix() != (dst_r := f"{sdir}/assets/{udocs[_pick_u(uhs)]['stem']}/{fp.name}") else None
            else: sys_orph.append(fp)
    bad_set = {*small_imgs, *sys_orph}
    for cid in {*cstage, *cdrops}:
        cstage.setdefault(cid, {})
        fmap.setdefault(cid, {})
        cdir = ast_root / cards[cid]["ast_dir"]
        [_stg(cid, ef) for ef in (sorted(cdir.iterdir()) if cdir.is_dir() else ()) if ef.is_file() and not ef.name.startswith(".") and ef not in bad_set and _safe_fn(ef.name) not in cstage[cid]]
    return {"cards": cards, "udocs": udocs, "cstage": cstage, "fmap": fmap, "cdrops": cdrops, "udrops": udrops, "umoves": umoves, "part_rm": part_rm, "part_orph": part_orph, "stale_dirs": stale_dirs, "loose_rm": loose_rm, "sys_orph": sys_orph, "small_imgs": small_imgs, "a20_dirs": a20_dirs}
def _run_gw(argv: List[str], err_lbl: str = "") -> Dict[str, Any]:
    pr = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    (None if (not err_lbl or pr.returncode == 0) else (_ for _ in ()).throw(RuntimeError(f"{err_lbl}：{pr.stdout or pr.stderr}")))
    return json.loads(pr.stdout) if pr.stdout.strip().startswith("{") else {}
def execute_plan(ws: Path, dom_dir: Path, sroot: Path, sc: str, alias: str, sdir: str, actor: str, pl: Dict[str, Any], ast_ots: Set[str]) -> Dict[str, Any]:
    tool_sdk.assert_writable()
    wb_id = f"wb-{os.urandom(5).hex()}"
    wb_dir = tool_sdk.within_fence(sroot, sroot / sdir / "tmp" / wb_id)
    gw, act, ops, reslice_ids = [sys.executable, "-I", "-X", "utf8", "-B", str((ws / "gewu").resolve()), alias], (actor or os.environ.get("GEWU_ACTOR") or "Agent"), [], []
    _qst = lambda: set(((_run_gw([*gw, "query", "--scope", sc, "--stale-only", "--limit", "500", "--actor", act]).get("data") or {}).get("stale_cards") or {}).keys())
    pre_st = _qst()
    is_atlas = ("G03-slices/" in m_raw or "21-slices/" in m_raw or "G01-文献入库/slices/" in m_raw) if (m_raw := ((dom_dir / "schema/meta.yaml").read_text("utf-8", errors="ignore") if (dom_dir / "schema/meta.yaml").is_file() else "")) else False
    try:
        if pl["cstage"]:
            wb_dir.mkdir(parents=True, exist_ok=True)
            put_items = []
            for cid, fdict in sorted(pl["cstage"].items()):
                c, ad = pl["cards"][cid], wb_dir / f"ast-{cid}"
                ad.mkdir(parents=True, exist_ok=True)
                [((ad / sfn).write_bytes(sfp.read_bytes()), os.chmod(ad / sfn, 0o644)) for sfn, sfp in sorted(fdict.items())]
                nbody = _rewrite_body(c["body"], "../" * (len(PurePosixPath(c["rel"]).parts) - 1), sdir, c["ast_dir"], pl["fmap"].get(cid, {}), pl["cdrops"].get(cid, set()), wiki_img=(is_atlas and c["otype"] == "source"))
                use_ad = c["otype"] in ast_ots and (bool(fdict) or c["has_ad"])
                ops.append({"id": cid, "body": nbody, **({"set": {"asset_count": len(fdict)}, "attach": {"assets_dir": f"{sdir}/tmp/{wb_id}/ast-{cid}"}} if use_ad else {})})
                if c["otype"] == "source" and c["has_slices"]: reslice_ids.append(cid)
            for ci in range(0, len(ops), 25):
                bf = wb_dir / f"batch-{ci:04d}.json"
                bf.write_text(json.dumps(ops[ci:ci + 25], ensure_ascii=False) + "\n", "utf-8")
                put_items.extend((_run_gw([*gw, "put", "--scope", sc, "--actor", act, "--batch", bf.relative_to(sroot).as_posix()], "put --batch 失败").get("data") or {}).get("items") or [])
            if reslice_ids and (sl_py := ws / "packs/source-slice/scripts/slice_build.py").is_file():
                pmap, mf_its = {str(it["id"]): it for it in put_items if it.get("id")}, []
                for cid in reslice_ids:
                    c, bsha = pl["cards"][cid], str((pmap.get(cid) or {}).get("body_sha256") or "")
                    db = c["fp"].read_text("utf-8").replace("\r\n", "\n").split("\n---\n", 1)[-1].split("<!-- gewu:auto:start -->", 1)[0].strip() + "\n"
                    (wb_dir / f"b-{cid}.md").write_text(db, "utf-8")
                    mf_its.append({"body_sha256": bsha or tool_sdk.sha16_bytes(db), "extracted_file": f"{sdir}/tmp/{wb_id}/b-{cid}.md", "project_id": c["pid"], "title": c["stem"]})
                (wb_dir / "put-res.json").write_text(json.dumps({"items": [pmap[i] for i in reslice_ids if i in pmap]}, ensure_ascii=False), "utf-8")
                (wb_dir / "slice-mf.json").write_text(json.dumps({"items": mf_its}, ensure_ascii=False), "utf-8")
                sd = _run_gw([sys.executable, "-I", "-X", "utf8", "-B", str(sl_py), "build-batch", "--domain-dir", str(dom_dir), "--scope", sc, "--workbench", wb_id, "--ids", ",".join(reslice_ids), "--from-put-result", f"{sdir}/tmp/{wb_id}/put-res.json", "--batch-manifest", f"{sdir}/tmp/{wb_id}/slice-mf.json", "--preserve-ids", "--allow-boundary-shift", "--render-md", "--force", "--actor", act], "重切 21-slices 失败")
                if sbf := (sd.get("data") or {}).get("batch_file"):
                    sops = json.loads((sroot / sbf).read_text("utf-8"))
                    for si in range(0, len(sops), 20):
                        sck = wb_dir / f"sl-{si:04d}.json"
                        sck.write_text(json.dumps(sops[si:si + 20], ensure_ascii=False) + "\n", "utf-8")
                        _run_gw([*gw, "put", "--scope", sc, "--actor", act, "--batch", sck.relative_to(sroot).as_posix()], "挂载 21-slices 失败")
            if (_qst() - pre_st) and not _run_gw([*gw, "ops", "--scope", sc, "--actor", act, "--mode", "cascade-refresh"]).get("ok"):
                for _ in range(2):
                    if not (nst := [i for i in sorted(_qst() - pre_st, key=lambda i: (0 if i.startswith(("SLP-", "FIG-")) else (1 if i.startswith("ATM-") else (2 if i.startswith("MOC-") else 3)), i)) if not (pl["cards"].get(i) or {}).get("frozen")]): break
                    [_run_gw([*gw, "put", "--scope", sc, "--actor", act, "--id", i, "--touch-fresh"]) for i in nst]
        for ur, drs in pl["udrops"].items():
            ufp = pl["udocs"][ur]["fp"]
            ufp.write_text(_rewrite_body(ufp.read_text("utf-8", errors="ignore"), "../" * (len(PurePosixPath(ur).parts) - 1), sdir, pl["udocs"][ur]["stem"], {}, drs, keep_obs=True), "utf-8")
        for sfp, dst_rel, urels in pl["umoves"]:
            dst = tool_sdk.within_fence(sroot, sroot / dst_rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            ((dst.write_bytes(sfp.read_bytes()), os.chmod(dst, 0o644)) if (sfp.is_file() and sfp.resolve() != dst.resolve()) else None)
            old_r = sfp.relative_to(sroot).as_posix()
            [(ufp := pl["udocs"][ur]["fp"], ut := ufp.read_text("utf-8", errors="ignore"), (ufp.write_text(ut.replace(old_r, dst_rel), "utf-8") if old_r in ut else None)) for ur in urels]
        for rfp in [*pl["part_rm"], *pl["part_orph"], *pl["loose_rm"], *pl["sys_orph"], *pl["small_imgs"]]: (tool_sdk.within_fence(sroot, rfp).unlink() if (rfp.is_file() and not rfp.is_symlink()) else None)
        for sd_p in [*pl["stale_dirs"], *pl["a20_dirs"]]: (shutil.rmtree(tool_sdk.within_fence(sroot, sd_p), ignore_errors=True) if (sd_p.is_dir() and not sd_p.is_symlink()) else None)
        keep_st = {c["ast_dir"] for c in pl["cards"].values() if c["has_ad"] or c["id"] in pl["cstage"]}
        for d in (sorted((sroot / sdir / "assets").rglob("*"), reverse=True) if (sroot / sdir / "assets").is_dir() else ()): (d.rmdir() if (d.is_dir() and not d.is_symlink() and d.name not in keep_st and not any(d.iterdir())) else None)
    finally: (shutil.rmtree(wb_dir, ignore_errors=True) if wb_dir.exists() else None)
    return {"updated_cards": sorted(pl["cstage"]), "resliced_sources": reslice_ids}
def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Audit & tidy partition attachments, 90-system/assets/<doc>/ layout, small images & orphans")
    [ap.add_argument(*x[0], **x[1]) for x in ((("cmd",), {"choices": ["audit", "apply"]}), (("--scope",), {"default": "default"}), (("--domain-dir",), {"default": ""}), (("--dry-run",), {"action": "store_true"}), (("--actor",), {"default": ""}), (("--min-image-px",), {"type": int, "default": 120}), (("--min-image-bytes",), {"type": int, "default": 2048}))]
    a = ap.parse_args(argv)
    dd = Path(a.domain_dir or os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1]).resolve()
    ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or (Path(__file__).resolve().parents[3] if (Path(__file__).resolve().parents[3] / "gewu").is_file() else dd.parent)).resolve()
    try:
        sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dd, a.scope)
        mtxt = (dd / "schema/meta.yaml").read_text("utf-8", errors="ignore") if (dd / "schema/meta.yaml").is_file() else ""
        ast_ots = {m.group(1) for m in re.finditer(r"^  ([a-z][a-z0-9_]*):\s*\n((?:    [^\n]*\n)+)", mtxt, re.M) if "assets_dir:" in m.group(2)} or {"source", "figure", "slip", "artifact"}
        use_id_dir = bool((m_ad := re.search(r'assets_dir:\s*(?:\{[^\n]*?\bpath:\s*|\n\s+path:\s*)"([^"]+)"', mtxt)) and "{id}" in m_ad.group(1) and "{slug}" not in m_ad.group(1))
        pl = build_plan(sroot, sdir, edir, ast_ots, a.min_image_px, a.min_image_bytes, dom_dir=dd, use_id_dir=use_id_dir)
        dry = (a.cmd == "audit") or bool(a.dry_run)
        rel = lambda p: p.relative_to(sroot).as_posix()
        ex = {"updated_cards": sorted(pl["cstage"]), "resliced_sources": [c for c in sorted(pl["cstage"]) if pl["cards"][c]["otype"] == "source" and pl["cards"][c]["has_slices"]]} if dry else execute_plan(ws, dd, sroot, sc, alias, sdir, a.actor, pl, ast_ots)
        sys.stdout.write(json.dumps({"ok": True, "mode": a.cmd, "dry_run": dry, "scope": sc, "partition_attachments_to_migrate": len(pl["part_rm"]), "nonconforming_system_assets": len(pl["loose_rm"]) + len(pl["stale_dirs"]), "small_images_to_clean": len(pl["small_imgs"]), "orphans_to_clean": len(pl["part_orph"]) + len(pl["sys_orph"]), "legacy_20_assets_dirs": [rel(d) for d in pl["a20_dirs"]], "unmanaged_doc_moves": [{"from": rel(s), "to": d} for s, d, _ in pl["umoves"]], "small_image_files": [rel(p) for p in pl["small_imgs"]], "orphan_files": [rel(p) for p in [*pl["part_orph"], *pl["sys_orph"]]], **ex}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "error": tool_sdk.redact_paths(str(exc), ws_root=ws, domain_id=dd.name, scope_id=a.scope)}, ensure_ascii=False) + "\n")
        return 2
if __name__ == "__main__": raise SystemExit(main())
