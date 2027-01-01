#!/usr/bin/env python3
"""Read-only Gate Hook for interactive HTML prototype DOM, unique IDs, wireframe slots, offline CSP & sidecar entry_html."""
from __future__ import annotations
import argparse, hashlib, html.parser, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

EXT_URL_RE = re.compile(r"^(?:https?:)?//", re.I)
CSS_EXT_RE = re.compile(r"""(?:@import\s+(?:url\s*\(\s*)?["']?|url\s*\(\s*["']?)(?:https?:)?//""", re.I)
JS_EXT_RE = re.compile(r"""\b(?:fetch|WebSocket|EventSource|import|sendBeacon)\s*\(\s*['"`](?:https?:|wss?:)?//|\b(?:new\s+(?:WebSocket|EventSource)|XMLHttpRequest|navigator\.sendBeacon)\b[\s\S]{0,120}(?:https?:|wss?:)?//""", re.I)
FIXED_WIDE_RE = re.compile(r"(?<![a-z-])width\s*:\s*(\d{4,})px", re.I)
URL_TAGS = frozenset({"script", "link", "img", "iframe", "source", "video", "audio", "object", "embed", "track", "form", "base"})
SKIP_PARTS = frozenset({"S10-system", "90-system", "release", "reviews", "tours", "G01-dropzone", "G03-slices", "G04-figures", "M01-decision", "M02-workbench", "10-origin", "20-assets", "30-slices", "40-figures", "_inactive"})
WF_SLOTS = {"list@1": {"title", "filters", "toolbar", "table", "pagination"}, "detail@1": {"title", "actions", "summary", "sections"}, "edit@1": {"title", "fields", "actions"}}
COLD_STATES = frozenset({"offline", "retired", "superseded", "declined"})


class _ProtoDOMInspector(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.anchors, self.doc_ids, self.dup_ids, self.cdn_leaks, self.wide_overflows, self._in_tag = set(), set(), [], [], [], ""

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tl, ad = tag.lower(), {k.lower(): (v or "") for k, v in attrs}
        self._in_tag = tl if tl in ("style", "script") else ""
        if cid := ad.get("id", "").strip().lstrip("#"):
            if cid in self.doc_ids and cid not in self.dup_ids: self.dup_ids.append(cid)
            self.doc_ids.add(cid)
        self.anchors.update(ad[k].strip().lstrip("#") for k in ("id", "data-anchor", "data-slot") if ad.get(k, "").strip().lstrip("#"))
        if tl in URL_TAGS:
            self.cdn_leaks.extend(f"<{tl} {uk}={v[:80]}>" for uk in ("src", "href", "data", "poster", "action") if (v := ad.get(uk, "").strip()) and EXT_URL_RE.match(v))
            self.cdn_leaks.extend(f"<{tl} srcset={c[:80]}>" for c in re.split(r"[\s,]+", ad.get("srcset", "").strip()) if c and EXT_URL_RE.match(c))
        if tl == "meta" and ad.get("http-equiv", "").strip().lower() == "refresh" and re.search(r"url\s*=\s*['\"]?(?:https?:)?//", ad.get("content", ""), re.I): self.cdn_leaks.append("<meta refresh=external-url>")
        self.cdn_leaks.extend(f"<{tl} {uk}={v[:80]}>" for uk in ("xlink:href", "ping") if (v := ad.get(uk, "").strip()) and any(EXT_URL_RE.match(tok) for tok in v.split()))
        if (st := ad.get("style", "")) and CSS_EXT_RE.search(st): self.cdn_leaks.append(f"<{tl} style=external-url>")
        self.wide_overflows.extend(f"{m.group(1)}px" for m in FIXED_WIDE_RE.finditer(st) if int(m.group(1)) > 1440)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == self._in_tag: self._in_tag = ""

    def handle_data(self, data: str) -> None:
        if self._in_tag == "style":
            if CSS_EXT_RE.search(data): self.cdn_leaks.append("<style external-url>")
            self.wide_overflows.extend(f"{m.group(1)}px" for m in FIXED_WIDE_RE.finditer(data) if int(m.group(1)) > 1440)
        elif self._in_tag == "script" and JS_EXT_RE.search(data): self.cdn_leaks.append("<script external-fetch>")


def _detect_sys_prefixes(sroot: Path) -> Tuple[str, ...]:
    out, ly = {"S10-system/", "90-system/"}, Path(__file__).resolve().parents[1] / "schema/layout.yaml"
    if ly.is_file() and not ly.is_symlink() and (m := re.search(r'^\s*system_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', ly.read_text("utf-8", errors="ignore")[:4096], re.M)) and (sd := m.group(1).strip().strip("/")): out.add(f"{sd}/")
    out.update(d.relative_to(sroot).as_posix() + "/" for d in (sorted(sroot.rglob("*")) if sroot.is_dir() else []) if d.is_dir() and not d.is_symlink() and ((d / "scope.json").is_file() or (d / "state/gates.json").is_file() or (d / "state/mandate.json").is_file() or (d / "logs/devlog.jsonl").is_file() or ((d / "state").is_dir() and (d / "logs").is_dir())))
    return tuple(sorted(out))


def _parse_frontmatter(md_text: str) -> Tuple[Dict[str, Any], str]:
    norm = md_text.replace("\r\n", "\n")
    if not norm.startswith("---\n") or (end := norm.find("\n---\n", 4)) == -1: return {}, norm
    meta, cur_k = {}, None
    for ln in norm[4:end].splitlines():
        if not (s := ln.strip()) or s.startswith("#"): continue
        if cur_k and s.startswith("- "): meta[cur_k].append(s[2:].strip().strip("\"'"))
        elif ":" in s:
            k, v = [x.strip() for x in s.split(":", 1)]
            meta[k], cur_k = ([], k) if not v else (([x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()], None) if (v.startswith("[") and v.endswith("]")) else (v.strip("\"'"), None))
    return meta, norm[end + 5 :]


def verify_snapshot(snapshot_root: Path, package_id: str = "") -> Dict[str, Any]:
    sroot = snapshot_root.resolve()
    cards, html_files, sys_px = {}, [], _detect_sys_prefixes(sroot)
    for p in (sorted(sroot.rglob("*")) if sroot.is_dir() else []):
        rel_p = p.relative_to(sroot)
        if p.is_symlink() or not p.is_file() or rel_p.as_posix().startswith(sys_px) or any(x in SKIP_PARTS or x.startswith(".") for x in rel_p.parts): continue
        if p.suffix.lower() == ".html": html_files.append((rel_p.as_posix(), p.read_text("utf-8", errors="ignore")))
        elif p.suffix.lower() == ".md":
            meta, body = _parse_frontmatter(p.read_text("utf-8", errors="ignore"))
            if meta.get("id"): cards[str(meta["id"])] = (meta, body, p)

    m_flt = ({package_id, *(str(x).split("#", 1)[0] for x in (cards[package_id][0].get("member_ids") or [])), *(cid for cid, (cm, _, _) in cards.items() if any(str(u).split("#", 1)[0] == package_id for u in (cm.get("upstream_ids") or [])))} if (package_id and package_id in cards) else None)
    failures, blames, req_anchors, pt_cards, pt_blobs = [], [], {}, [], []
    def _fail(msg: str, bid: str = "") -> None:
        failures.append(msg)
        if bid and bid not in blames: blames.append(bid)

    for cid, (meta, body, _) in cards.items():
        if str(meta.get("status") or "") in COLD_STATES or (m_flt is not None and cid not in m_flt): continue
        if meta.get("object_type") == "page":
            pg_ancs = {ca for anc in (meta.get("anchors") or []) if (ca := str(anc).split("|", 1)[0].strip().lstrip("#"))}
            req_anchors.update({ca: cid for ca in pg_ancs})
            tref = str(meta.get("template_ref") or "").strip()
            if tref and tref not in WF_SLOTS: _fail(f"页面 {cid} template_ref '{tref}' 非法（允许：{sorted(WF_SLOTS)}）", cid)
            elif tref:
                for sl in meta.get("slots") or []:
                    pts = [x.strip() for x in str(sl).split("|")]
                    if len(pts) < 2 or pts[0] not in WF_SLOTS[tref] or pts[1].lstrip("#") not in pg_ancs: _fail(f"页面 {cid} 线框槽位声明非法或未绑定本页锚点：{sl}", cid)
        elif meta.get("object_type") == "prototype":
            pt_cards.append(cid)
            slot_rel = f"G12-prototype/{cid}/prototype.html"
            ep = str(meta.get("entry_html") or "").strip().lstrip("/") or (slot_rel if (sroot / slot_rel).is_file() else "")
            if ep:
                raw_hp, hp = sroot / ep, (sroot / ep).resolve()
                if ep.lower().endswith(".html") and not raw_hp.is_symlink() and hp.is_relative_to(sroot) and hp.is_file():
                    hb, lrev = hp.read_bytes(), str(meta.get("latest_revision") or "").strip()
                    if lrev and lrev != (hsha := hashlib.sha256(hb).hexdigest()[:16]): _fail(f"原型 {cid} latest_revision '{lrev}' 与磁盘 HTML 指纹 '{hsha}' 不一致", cid)
                    pt_blobs.append(hb.decode("utf-8", errors="ignore"))
                else: _fail(f"原型 {cid} 绑定的 HTML '{ep}' 不存在或路径非法", cid)
            elif str(meta.get("title") or "").strip().endswith("prototype 标准试车样例卡"): pt_blobs.extend(m_c.group(1) for m_c in re.finditer(r"```html\s*\n(.*?)```", body, re.S | re.I))
            else: _fail(f"原型 {cid} 未挂载独立 HTML 伴生槽位（请经 proto_replay.py check 后通过 put --attach entry_html=... 入账）", cid)

    sel_global = [txt for rp, txt in html_files if (not package_id or package_id in rp)] or ([] if package_id else [txt for _, txt in html_files])
    html_blobs = pt_blobs if pt_cards else ([] if (m_flt is not None and not sel_global) else sel_global)
    anchors, dup_ids, cdn_leaks, wide_overflows = set(), [], [], []
    for blob in html_blobs:
        insp = _ProtoDOMInspector()
        insp.feed(blob)
        insp.close()
        anchors.update(insp.anchors)
        dup_ids.extend(insp.dup_ids)
        cdn_leaks.extend(insp.cdn_leaks)
        wide_overflows.extend(insp.wide_overflows)

    if not html_blobs and not failures: _fail("未找到交互原型 HTML 文件或代码块", package_id)
    for dup in (dict.fromkeys(dup_ids) if html_blobs else ()): _fail(f"原型 HTML 内存在重复 DOM id '#{dup}'", package_id)
    for anc, owner_pg in (sorted(req_anchors.items()) if html_blobs else ()):
        if anc not in anchors: _fail(f"页面 {owner_pg} 声明的锚点 '#{anc}' 在原型 DOM 中缺失", owner_pg)
    if html_blobs and cdn_leaks: _fail(f"原型离线合规拦截外部 CDN 引用：{cdn_leaks[0]}", package_id)
    if html_blobs and wide_overflows: _fail(f"原型存在超宽固定像素横向溢出隐患：{wide_overflows[0]}", package_id)
    return {"passed": not failures, "failures": failures, "blame_ids": blames}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only HTML prototype DOM, unique ID, wireframe slot & CSP probe")
    ap.add_argument("--snapshot-root", required=True)
    ap.add_argument("--package", default="")
    args = ap.parse_args(argv)
    res = verify_snapshot(Path(args.snapshot_root), args.package)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    return 0 if res["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
