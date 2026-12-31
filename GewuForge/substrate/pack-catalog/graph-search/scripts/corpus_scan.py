#!/usr/bin/env python3
"""Pure read-only corpus walker & scanner with directory pruning and PermissionError resilience."""
from __future__ import annotations
import argparse, json, os, re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple

COLD_STS = frozenset({"superseded", "offline", "retired", "declined", "archived"})
FENCE_RE, CODE_OR_WL_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$"), re.compile(r"(`+[^`\n]+`+)|(?<!!)\[\[([^\]\n]+)\]\]")
_ABSTRACT_RE = re.compile(r"(?m)^>\s*\[!abstract\]-?\s*(.+)$")
_SKIP_DIRS = frozenset({"00-index", "C00-dropzone", "G01-dropzone", "00-dropzone", "05-dropzone", "G01a-dropzone", "S10-system", "M01-decision", "K01-decision", "M03-exports", "60-exports", "70-exports", "_shadows", "_rehearsals", "release", "20-assets"})
_WB_DIRS = frozenset({"M02-workbench", "50-workbench", "60-workbench", "K02-workbench"})


def parse_fm_md(raw: str) -> Tuple[Dict[str, Any], str]:
    norm = raw.lstrip("\ufeff").replace("\r\n", "\n")
    if not norm.startswith("---\n") or "\n---\n" not in norm[4:]: return {}, norm.strip()
    ei = norm.find("\n---\n", 4); meta: Dict[str, Any] = {}; ck = ""
    for ln in norm[4:ei].splitlines():
        if not (st := ln.strip()) or st.startswith("#"): continue
        if ck and ln.startswith("  - "): meta.setdefault(ck, []).append(st[2:].strip().strip("\"'")); continue
        ck = ""
        if ":" in st:
            k, v = (x.strip() for x in st.split(":", 1))
            meta[k], ck = ([], k) if not v else (([x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")] if (v.startswith("[") and v.endswith("]")) else v.strip("\"'")), "")
    return meta, norm[ei + 5 :].split("<!-- gewu:auto:start -->", 1)[0].strip()


def _zone_and_topic(rel: str, m: Dict[str, Any]) -> Tuple[str, str, str]:
    pts, dt = PurePosixPath(rel).parts, str(m.get("object_type") or m.get("doc_type") or "")
    zmap = {"slices": ("slices", dt or "source_slice"), "21-slices": ("slices", dt or "source_slice"), "30-slices": ("slices", dt or "source_slice"), "22-atomics": ("atomics", "atomic"), "23-moc": ("moc", "moc"), "24-figures": ("figures", "figure"), "40-figures": ("figures", "figure"), "25-slips": ("slips", "slip"), "97-attic": ("attic", dt or "atomic")}
    top_z = {"10-inquiry": "inquiry", "20-library": "library", "30-artifacts": "artifacts", "50-workbench": "workbench", "60-workbench": "workbench", "K02-workbench": "workbench", "10-journal": "journal", "G04-交付物": "artifacts"}
    tpc0 = str(m.get("project_id") or m.get("topic") or "0000-default")
    g_map = {"G03-slices": ("slices", "source_slice"), "G04-figures": ("figures", "figure"), "G05-moc": ("moc", "moc"), "G06-moc": ("moc", "moc")}
    if pts[0] in g_map: return g_map[pts[0]][0], (dt or g_map[pts[0]][1]), tpc0
    if pts[0] == "G02-source": return ("inquiry", "inquiry", tpc0) if (dt == "inquiry" or pts[-1].startswith("INQ-")) else ("library", dt or "source", tpc0)
    if pts[0] in ("G04-atoms", "G05-atoms"): return ("slips", "slip", tpc0) if (dt == "slip" or pts[-1].startswith("SLP-")) else ("atomics", dt or "atomic", tpc0)
    if pts[0] in ("G06-artifacts", "G07-artifacts"): return ("figures", "figure", tpc0) if (dt == "figure" or pts[-1].startswith("FIG-")) else ("artifacts", dt or "artifact", tpc0)
    if pts[0] == "G01-文献入库":
        tpc = str(m.get("project_id") or m.get("topic") or "0000-default")
        if len(pts) >= 2 and pts[1] == "slices": return "slices", (dt or "source_slice"), tpc
        return ("inquiry", "inquiry", tpc) if (dt == "inquiry" or pts[-1].startswith("INQ-")) else ("library", dt or "source", tpc)
    if pts[0] == "G02-认识论四分法":
        tpc = str(m.get("project_id") or m.get("topic") or "0000-default")
        return ("slips", "slip", tpc) if (dt == "slip" or pts[-1].startswith("SLP-")) else ("atomics", dt or "atomic", tpc)
    if pts[0] == "G03-主题概念地图":
        tpc = str(m.get("project_id") or m.get("topic") or "0000-default")
        return ("figures", "figure", tpc) if (dt == "figure" or pts[-1].startswith("FIG-")) else ("moc", dt or "moc", tpc)
    if pts[0] in ("50-projects", "60-projects") and len(pts) >= 2:
        tpc, sub = str(m.get("project_id") or m.get("topic") or pts[1]), (pts[2] if len(pts) >= 3 else "")
        if not sub: return "project", (dt or "project"), tpc
        if sub == "_inactive" or "_inactive" in pts: return "attic", (dt or "atomic"), tpc
        if sub == "G01-文献入库":
            if len(pts) >= 4 and pts[3] in ("slices", "21-slices"): return "slices", (dt or "source_slice"), tpc
            return ("inquiry", "inquiry", tpc) if (dt == "inquiry" or pts[-1].startswith("INQ-")) else ("library", dt or "source", tpc)
        if sub == "G02-认识论四分法":
            return ("slips", "slip", tpc) if (dt == "slip" or pts[-1].startswith("SLP-")) else ("atomics", dt or "atomic", tpc)
        if sub == "G03-主题概念地图":
            return ("figures", "figure", tpc) if (dt == "figure" or pts[-1].startswith("FIG-")) else ("moc", dt or "moc", tpc)
        if sub in top_z: return top_z[sub], (dt or top_z[sub].rstrip("s")), tpc
        return (*zmap[pts[3]], tpc) if (sub == "40-memory" and len(pts) >= 4 and pts[3] in zmap) else ("cards", dt or "card", tpc)
    tpc = str(m.get("project_id") or m.get("topic") or (pts[1] if len(pts) >= 3 and pts[0] in ("20-library", "30-artifacts", "40-memory") and pts[1] not in ("_inactive", *zmap) else "0000-default"))
    if pts[0] in top_z: return top_z[pts[0]], (dt or top_z[pts[0]].rstrip("s")), tpc
    if pts[0] == "40-memory" and len(pts) >= 2: return ("attic", dt or "atomic", tpc) if pts[1] == "_inactive" else ((*zmap[pts[1]], tpc) if pts[1] in zmap else ((*zmap[pts[2]], tpc) if len(pts) >= 3 and pts[2] in zmap else ("cards", dt or "card", tpc)))
    return next(((*zmap[pt], tpc) for pt in pts if pt in zmap), ("cards", dt or "card", tpc))


def _rec_skip(skipped_out: Optional[List[Dict[str, str]]], sroot: Path, fp: Path, exc: BaseException) -> None:
    if skipped_out is None: return
    try: rel = fp.relative_to(sroot).as_posix()
    except ValueError: rel = fp.name
    skipped_out.append({"vault_rel": rel, "error": type(exc).__name__})


def _walk_md(sroot: Path, skip_dirs: Set[str], tfilter: str, skipped_out: Optional[List[Dict[str, str]]]) -> List[Path]:
    md_files: List[Path] = []
    if not sroot.is_dir(): return md_files
    _on_err = lambda e: _rec_skip(skipped_out, sroot, Path(getattr(e, "filename", "") or "."), e) if getattr(e, "filename", None) else None
    for cur, dnames, fnames in os.walk(sroot, topdown=True, followlinks=False, onerror=_on_err):
        cp = Path(cur)
        try: rdp = cp.relative_to(sroot).parts
        except ValueError: dnames[:] = []; continue
        kept: List[str] = []
        for dn in sorted(dnames):
            if dn.startswith(".") or dn in skip_dirs or (tfilter and tfilter != "0000-default" and len(rdp) == 1 and rdp[0] in ("50-projects", "60-projects") and dn != tfilter): continue
            try:
                if (cp / dn).is_symlink(): continue
            except OSError as exc: _rec_skip(skipped_out, sroot, cp / dn, exc); continue
            kept.append(dn)
        dnames[:] = kept
        md_files.extend(cp / fn for fn in sorted(fnames) if not fn.startswith(".") and fn.endswith(".md"))
    return md_files


def scan_corpus(
    sroot: Path,
    sdir: str = "90-system",
    *,
    include_workbench: bool = False,
    topic_filter: str = "",
    skipped_out: Optional[List[Dict[str, str]]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    docs: Dict[str, Dict[str, Any]] = {}; resolver: Dict[str, str] = {}; dup: Set[str] = set(); seen_slice_ids: Set[str] = set()
    sdir_top, tfilter = sdir.split("/")[0], topic_filter.strip()
    skip_dirs = set(_SKIP_DIRS) | ({sdir_top} if sdir_top else set()) | (set() if include_workbench else set(_WB_DIRS))
    for fp in _walk_md(sroot, skip_dirs, tfilter, skipped_out):
        try:
            if not fp.is_file() or fp.is_symlink(): continue
        except OSError as exc: _rec_skip(skipped_out, sroot, fp, exc); continue
        rparts = fp.relative_to(sroot).parts
        if any(p.startswith(".") or p in skip_dirs for p in rparts): continue
        rel = fp.relative_to(sroot).as_posix(); pzone, _, ptpc = _zone_and_topic(rel, {})
        if (pzone == "workbench" and not include_workbench) or (tfilter and len(rparts) >= 2 and rparts[0] in ("50-projects", "60-projects") and ptpc != tfilter): continue
        try: raw = fp.read_text("utf-8", errors="replace")
        except (PermissionError, OSError) as exc: _rec_skip(skipped_out, sroot, fp, exc); continue
        m, body = parse_fm_md(raw); zone, dtype, tpc = _zone_and_topic(rel, m)
        if zone == "workbench" and not include_workbench: continue
        sm = str(m.get("summary") or "") or (am.group(1).strip() if (am := _ABSTRACT_RE.search(body)) else "")
        st = "archived" if (zone == "attic" or "_inactive" in rparts) else str(m.get("status") or "active")
        cid = str(m.get("id") or fp.stem); outs: List[str] = []; fence = None
        for ln in body.splitlines():
            if mf := FENCE_RE.match(ln.lstrip("> ").strip()):
                mk, tail = mf.group(1), mf.group(2).strip(); fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence); continue
            if fence is None: outs.extend(tk for wm in CODE_OR_WL_RE.finditer(ln) if not wm.group(1) and wm.group(2) and (tk := wm.group(2).replace("\\|", "|").split("|", 1)[0].split("#", 1)[0].strip()))
        for yk in ("source", "toc", "upstream_ids", "source_citations", "member_ids"):
            yv = m.get(yk); outs.extend(s.split("|", 1)[0].replace("#", "-") if "#S" in s else s.split("|", 1)[0].split("#", 1)[0].strip() for it in (yv if isinstance(yv, list) else ([yv] if yv else [])) if (s := str(it).strip().strip("[]").split(":", 1)[0]))
        if zone == "slices": seen_slice_ids.add(cid)
        docs[rel] = {"rel": rel, "id": cid, "stem": fp.stem, "title": str(m.get("title") or fp.stem), "summary": sm, "zone": zone, "doc_type": dtype, "epistemic_type": str(m.get("epistemic_type") or m.get("report_framework") or ""), "status": st, "topic": tpc, "private": bool(m.get("private") is True or zone == "journal"), "ingested": bool(m.get("ingested") is True), "tags": [str(t) for t in (m.get("tags") or []) if str(t).strip()], "aliases": [str(a) for a in (m.get("aliases") or []) if str(a).strip()], "updated": str(m.get("updated_at") or ""), "out_links": list(dict.fromkeys(outs)), "body": body, "raw": raw, "meta": m}
    src_by_id, sliced_src_ids = {d["id"]: d for d in docs.values() if d["zone"] in ("library", "cards")}, set()
    pglob_new = f"{tfilter}/G01-文献入库/slices/*/index.json" if (tfilter and tfilter != "0000-default") else "*/G01-文献入库/slices/*/index.json"
    pglob = f"{tfilter}/40-memory/21-slices/*/index.json" if (tfilter and tfilter != "0000-default") else "*/40-memory/21-slices/*/index.json"
    for r, g in ((sroot / "G03-slices", "*/index.json"), (sroot / "G01-文献入库/slices", "*/index.json"), (sroot / "50-projects", pglob_new), (sroot / "40-memory/21-slices", "*/index.json"), (sroot / "10-discovery/sources", "*/*/30-slices/index.json"), (sroot / sdir / "slices", "*/index.json")):
        try:
            if not r.is_dir() or r.is_symlink(): continue
            idx_paths = sorted(r.glob(g))
        except OSError as exc: _rec_skip(skipped_out, sroot, r, exc); continue
        for ip in idx_paths:
            try:
                if not ip.is_file() or ip.is_symlink(): continue
                idx_obj = json.loads(ip.read_text("utf-8"))
            except (PermissionError, OSError, json.JSONDecodeError) as exc: _rec_skip(skipped_out, sroot, ip, exc); continue
            scid, rel_pts = str(idx_obj.get("source_id") or ip.parent.name), ip.relative_to(sroot).parts
            if idx_obj.get("slices"): sliced_src_ids.add(scid)
            sd, base_rel = (src_by_id.get(scid) or {"topic": (rel_pts[1] if rel_pts[0] in ("50-projects", "60-projects") else "0000-default"), "status": "active", "updated": ""}), ip.parent.relative_to(sroot).as_posix()
            for s in idx_obj.get("slices") or []:
                raw_sid = str(s.get("id") or "").lstrip("#"); full_id = raw_sid if raw_sid.startswith(f"{scid}-") else f"{scid}-{raw_sid}"
                if full_id in seen_slice_ids:
                    if f"{base_rel}/{full_id}.md" in docs: docs[f"{base_rel}/{full_id}.md"]["aliases"].append(f"{scid}#{raw_sid}")
                    continue
                seen_slice_ids.add(full_id); vrel = f"{base_rel}/{full_id}.md"
                docs[vrel] = {"rel": vrel, "id": full_id, "stem": full_id, "title": f"{full_id} · {s.get('chapter', scid)}", "summary": str(s.get("summary") or ""), "zone": "slices", "doc_type": "source_slice", "epistemic_type": "", "status": sd["status"], "topic": sd["topic"], "private": False, "ingested": False, "tags": [], "aliases": [f"{scid}#{raw_sid}"], "updated": sd["updated"], "out_links": [scid], "body": str(s.get("text") or ""), "raw": str(s.get("text") or ""), "meta": {"id": full_id, "source": scid}}
    for r_k, d_k in list(docs.items()):
        if d_k["id"].endswith("-TOC"): docs.pop(r_k, None)
        elif d_k["id"] in sliced_src_ids and d_k["zone"] == "cards": d_k["zone"] = "library"
    def _add(k: str, r: str) -> None:
        if k: dup.add(k) if (k in resolver and resolver[k] != r) else resolver.setdefault(k, r)
    for rel, d in docs.items():
        _add(d["id"], rel); _add(d["stem"], rel)
        if d["zone"] not in ("attic", "workbench") and d["status"] not in COLD_STS: _add(d["title"], rel); [_add(al, rel) for al in d["aliases"]]
    for k in dup - {d["id"] for d in docs.values()}: resolver.pop(k, None)
    return docs, resolver


if __name__ == "__main__":
    argparse.ArgumentParser(description="Pure read-only graph-search corpus scanner").parse_args()
