#!/usr/bin/env python3
# gewu-budget: heavy
"""Stateless BM25 wave search, concurrent SSRF-safe URL fetch + fmt-convert + attachment caps & batch-put emitter inside 90-system/tmp/wb-*/."""
from __future__ import annotations
import argparse, contextlib, datetime, hashlib, json, math, os, queue, re, subprocess, sys, threading, time, urllib.parse, urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

for _d in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3] / "tool-catalog", Path(__file__).resolve().parents[3] / "tools"):
    if ((_d / "tool_sdk.py").is_file() or (_d / "url_helper.py").is_file()) and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk
from url_helper import DEFAULT_MIN_IMG_BYTES, DEFAULT_MIN_IMG_PX, _build_ssl_context, check_url, classify_downloaded_content, classify_fetch_error, download_doc_attachment, download_image_asset, download_url_with_final, is_doc_attachment_url, is_small_image, normalize_web_url, parse_url_request

_TOKEN_RE, _MD_IMG_RE = re.compile(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]"), re.compile(r"!\[([^\]]*)\]\(\s*(?:<([^>\n]+)>|([^)\s\"']+))(\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
_MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(\s*(?:<([^>\n]+)>|([^)\s\"']+))(\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
_sha16, _now = (lambda b: hashlib.sha256(b).hexdigest()[:16]), (lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
_slug = lambda t: (re.sub(r"-{2,}", "-", re.sub(r"\s+", "-", re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', "-", str(t or "").strip()))).strip("-.")[:36].rstrip("-.") or "untitled")
MAX_URL_CRAWL_DEPTH, MAX_PAGE_IMAGES, MAX_PAGE_ATTACHMENTS, _DFLT_TAVILY_URL, _DFLT_FIRECRAWL_URL = 3, 40, 10, "https://api.tavily.com/search", "https://api.firecrawl.dev/v1/search"


def _runtime_py(ws_root: Path) -> str:
    py = ws_root / ".runtime/install-env/venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(py) if ((ws_root / ".runtime/install-env/venv/pyvenv.cfg").is_file() and py.is_file()) else sys.executable


def _load_provider_cfg(dom_dir: Path, ws_root: Path) -> Dict[str, str]:
    fc: Dict[str, Any] = {}
    for cp in (dom_dir / ".local/harvest-providers.json", ws_root / ".local/harvest-providers.json"):
        if cp.is_file() and not cp.is_symlink():
            with contextlib.suppress(Exception): fc = {**json.loads(cp.read_text("utf-8")), **fc}
    env_g = lambda ek, fk, df="": os.environ.get(ek, "").strip() or str(fc.get(fk) or "").strip() or df
    tk, fk = env_g("TAVILY_API_KEY", "tavily_key"), env_g("FIRECRAWL_API_KEY", "firecrawl_key")
    return {"tavily_key": tk, "tavily_url": env_g("TAVILY_API_URL", "tavily_url", _DFLT_TAVILY_URL if tk else ""), "firecrawl_key": fk, "firecrawl_url": env_g("FIRECRAWL_SEARCH_URL", "firecrawl_url", _DFLT_FIRECRAWL_URL if fk else ""), "searxng_url": env_g("SEARXNG_URL", "searxng_url")}


def _detect_asset_link_prefix(dom_dir: Path) -> Tuple[str, bool, bool]:
    mp = dom_dir / "schema/meta.yaml"
    txt = mp.read_text("utf-8", errors="ignore") if (mp.is_file() and not mp.is_symlink()) else ""
    if m := re.search(r'assets_dir:\s*(?:\{[^\n]*?\bpath:\s*|\n\s+path:\s*)"([^"]+)"', txt):
        ap = m.group(1)
        is_wiki = ("21-slices/" in txt) or ("G03-slices/" in txt and bool(re.search(r'\b"?ingested"?\b', txt)))
        return ("../" + ap.replace("{id}", "{{id}}").rstrip("/") + "/", True, is_wiki) if ap.startswith(("90-system/assets/", "S10-system/assets/")) else (("./" + "20-assets/{{id}}/", True, False) if "{id}" in ap else (("./" + "20-assets/", True, False) if ap.startswith("{card_dir}/") else ("", False, False)))
    return "", False, False


def _fetch_json(sroot: Path, endpoint: str, payload: Optional[Dict[str, Any]], headers: Dict[str, str]) -> Dict[str, Any]:
    check_url(sroot, endpoint)
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = {"Accept": "application/json", "User-Agent": "GewuPack-Harvest/1", **headers, **({"Content-Type": "application/json"} if body is not None else {})}
    with urllib.request.urlopen(urllib.request.Request(endpoint, data=body, headers=hdrs, method="POST" if body is not None else "GET"), timeout=20, context=_build_ssl_context()) as resp:
        return json.loads(resp.read(4 * 1024 * 1024).decode("utf-8", "replace"))


def _search_candidates(dom_dir: Path, ws_root: Path, sroot: Path, query: str, max_res: int, seeds: List[str]) -> Tuple[str, List[Dict[str, str]]]:
    pcfg = _load_provider_cfg(dom_dir, ws_root)
    if pcfg["tavily_key"] and pcfg["tavily_url"]:
        with contextlib.suppress(Exception):
            res = _fetch_json(sroot, pcfg["tavily_url"], {"api_key": pcfg["tavily_key"], "query": query, "max_results": max_res, "include_raw_content": True}, {})
            if hits := [{"url": str(r["url"]), "title": str(r.get("title") or ""), "snippet": str(r.get("raw_content") or r.get("content") or "")[:4000]} for r in (res.get("results") or []) if r.get("url")]: return "tavily", hits[:max_res]
    if pcfg["firecrawl_key"] and pcfg["firecrawl_url"]:
        with contextlib.suppress(Exception):
            res = _fetch_json(sroot, pcfg["firecrawl_url"], {"query": query, "limit": max_res}, {"Authorization": f"Bearer {pcfg['firecrawl_key']}"})
            if hits := [{"url": str(r["url"]), "title": str(r.get("title") or ""), "snippet": str(r.get("markdown") or r.get("description") or "")[:4000]} for r in (res.get("data") or []) if r.get("url")]: return "firecrawl", hits[:max_res]
    if pcfg["searxng_url"]:
        with contextlib.suppress(Exception):
            res = _fetch_json(sroot, pcfg["searxng_url"].rstrip("/") + "/search?" + urllib.parse.urlencode({"q": query, "format": "json"}), None, {})
            if hits := [{"url": str(x["url"]), "title": str(x.get("title") or ""), "snippet": str(x.get("content") or "")} for x in (res.get("results") or []) if x.get("url")]: return "searxng_http", hits[:max_res]
    return "seed_urls", [{"url": u, "title": u, "snippet": query} for u in seeds[:max_res]]


def _bm25_rank(query: str, docs: List[Dict[str, str]], top_k: int) -> List[Dict[str, Any]]:
    if not docs: return []
    qtoks = [t.lower() for t in _TOKEN_RE.findall(query)]
    dtoks = [[t.lower() for t in _TOKEN_RE.findall(f"{d.get('title', '')} {d.get('snippet', '')}")] or [""] for d in docs]
    avgdl, n_docs = sum(len(x) for x in dtoks) / max(1, len(dtoks)), len(dtoks)
    df = {qt: sum(1 for dt in dtoks if qt in dt) for qt in set(qtoks)}
    return sorted(({**d, "bm25_score": round(sum(math.log(1.0 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5)) * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * len(dt) / max(1.0, avgdl))) for qt in qtoks if (tf := dt.count(qt))), 4)} for d, dt in zip(docs, dtoks)), key=lambda x: (-x["bm25_score"], x.get("url", "")))[:top_k]


def _norm_dedup_url(url: str) -> str:
    p = urllib.parse.urlsplit(str(url or "").strip())
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", p.query, "")) if (p.scheme and p.netloc) else str(url or "").strip()


def _load_existing_sources(ws: Path, dom: Path, alias: str, sc: str, actor: str = "") -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], str]:
    if not (ws / "gewu").is_file() or not (dom / "schema/meta.yaml").is_file(): return {}, {}, ""
    mtxt = (dom / "schema/meta.yaml").read_text("utf-8", errors="ignore")
    if "source_url" not in mtxt and "source_sha256" not in mtxt: return {}, {}, ""
    hits, warn = [], ""
    try: hits = tool_sdk.query_ro(ws, alias, sc, obj_type="source", status="active,frozen", limit=5000, actor=actor)
    except Exception as exc: warn = f"dedup_query_failed: {tool_sdk.redact_paths(str(exc))}"
    umap, smap = {}, {}
    for h in hits:
        meta = h.get("meta") if isinstance(h.get("meta"), dict) else h
        if su := str(meta.get("source_url") or h.get("source_url") or "").strip(): umap[su] = umap[_norm_dedup_url(su)] = h
        if ss := str(meta.get("source_sha256") or h.get("source_sha256") or "").strip().lower(): smap[ss] = h
    return umap, smap, warn


def _match_dup(umap: Dict[str, Dict[str, Any]], smap: Dict[str, Dict[str, Any]], *, url: str = "", sha: str = "") -> Optional[Dict[str, Any]]:
    for cu in (url.strip(), _norm_dedup_url(url)) if url else ():
        if cu and (h := umap.get(cu)): return {"status": "duplicate_reused", "url": url, "reused_id": h["id"], "duplicate_status": h.get("status", ""), "reason": "source_url"}
    return {"status": "duplicate_reused", "url": url, "source_sha256": sha, "reused_id": smap[sha.lower()]["id"], "duplicate_status": smap[sha.lower()].get("status", ""), "reason": "source_sha256"} if (sha and sha.lower() in smap) else None


def _stage_file_content(sroot: Path, ws_root: Path, ex_dir: Path, dl_file: Path, orig_url: str, final_url: str, sdir: str, edir: str, depth: int, min_chars: int, *, link_prefix: str, has_assets_dir: bool, wiki_img: bool = False, alias: str, sc: str, card_id_override: str = "", project_id: str = "", fetch_imgs: bool = True, fetch_atts: bool = True, max_att_bytes: int = 10 * 1024 * 1024, min_img_px: int = DEFAULT_MIN_IMG_PX, min_img_bytes: int = DEFAULT_MIN_IMG_BYTES) -> Dict[str, Any]:
    fmt_py = Path(__file__).resolve().parents[2] / "fmt-convert/scripts/fmt_convert.py"
    if fmt_py.is_file():
        pr = subprocess.run([_runtime_py(ws_root), "-I", "-X", "utf8", "-B", str(fmt_py), "convert", str(dl_file), "-o", str(ex_dir), "--no-dedup"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, check=False)
        if pr.returncode != 0: raise RuntimeError(f"转译下载内容失败：{pr.stdout or pr.stderr}")
        mf = json.loads(pr.stdout)["data"]
        raw_md, conv_assets = (ex_dir / mf["markdown_file"]).read_text("utf-8"), list(mf.get("assets") or [])
    else: raw_md, conv_assets, mf = dl_file.read_text("utf-8", errors="replace"), [], {"detected_title": orig_url, "source_sha256": _sha16(dl_file.read_bytes()), "headings": []}
    cls = classify_downloaded_content(raw_md, final_url, min_chars)
    if min_chars > 0 and cls["status"] in ("nav_index", "thin_with_links", "discarded_invalid"):
        return {"url": orig_url, "depth": depth, "next_depth": depth + 1 if depth < MAX_URL_CRAWL_DEPTH else None, **cls}
    h1 = (str(mf.get("detected_title") or "").strip() or urllib.parse.urlsplit(final_url).netloc)[:56]
    eff_prefix = (link_prefix.replace("{{id}}", card_id_override) if card_id_override else link_prefix).replace("{slug}", _slug(h1))
    wiki_prefix = re.sub(r"^(?:\./|\.\./)+", "", eff_prefix)
    eff_prefix = ("../../" + eff_prefix) if (project_id and project_id != "0000-default" and eff_prefix.startswith("../90-system/assets/")) else eff_prefix
    ast_out, staged_imgs, staged_docs, local_map, small_loc, small_cnt = ex_dir / "assets", [], [], {}, set(), 0
    for ca in conv_assets:
        fn, fp_c = str(ca.get("file") or ""), ex_dir / str(ca.get("file") or "")
        if fn and fp_c.is_file():
            if fp_c.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".bmp"} and is_small_image(fp_c.read_bytes(), fp_c.suffix, min_img_px, min_img_bytes):
                small_loc.add(fn)
                small_cnt += 1
            else:
                ast_out.mkdir(parents=True, exist_ok=True)
                (ast_out / fn).write_bytes(fp_c.read_bytes())
                os.chmod(ast_out / fn, 0o644)
                local_map[fn] = fn
                staged_imgs.append({"file": fn, "sha256": str(ca.get("sha256") or "")})
    seen_img, seen_doc, img_dl_cnt, doc_dl_cnt, self_norm = {}, {}, 0, 0, final_url.rstrip("/").lower()

    def _sub_img(m: re.Match[str]) -> str:
        nonlocal img_dl_cnt, small_cnt
        alt, raw_t, title_s = m.group(1), (m.group(2) or m.group(3) or "").strip(), (m.group(4) or "")
        if raw_t in small_loc: return ""
        if raw_t in local_map: return f"![[{wiki_prefix}{local_map[raw_t]}]]" if wiki_img else f"![{alt}]({eff_prefix}{local_map[raw_t]}{title_s})"
        if not (abs_u := normalize_web_url(raw_t, final_url)): return m.group(0)
        if not fetch_imgs: return f"![{alt}]({abs_u}{title_s})"
        if abs_u not in seen_img:
            rec = None
            if img_dl_cnt < MAX_PAGE_IMAGES:
                with contextlib.suppress(Exception): rec = download_image_asset(sroot, abs_u, final_url, ast_out, min_px=min_img_px, min_bytes=min_img_bytes)
            if rec and rec.get("skipped_small"):
                small_cnt, seen_img[abs_u] = small_cnt + 1, "__SMALL__"
            elif rec and rec.get("file"):
                img_dl_cnt, seen_img[abs_u] = img_dl_cnt + 1, str(rec["file"])
                if all(a.get("file") != rec["file"] for a in staged_imgs): staged_imgs.append(rec)
            else: seen_img[abs_u] = ""
        return "" if seen_img[abs_u] == "__SMALL__" else ((f"![[{wiki_prefix}{seen_img[abs_u]}]]" if wiki_img else f"![{alt}]({eff_prefix}{seen_img[abs_u]}{title_s})") if seen_img[abs_u] else f"![{alt}]({abs_u}{title_s})")

    def _sub_doc(m: re.Match[str]) -> str:
        nonlocal doc_dl_cnt
        lbl, raw_h, title_s = m.group(1), (m.group(2) or m.group(3) or "").strip(), (m.group(4) or "")
        abs_u = normalize_web_url(raw_h, final_url)
        if not abs_u or abs_u.rstrip("/").lower() == self_norm or not is_doc_attachment_url(abs_u): return m.group(0)
        if not fetch_atts or max_att_bytes <= 0: return f"[{lbl}]({abs_u}{title_s})"
        if abs_u not in seen_doc:
            rec = None
            if doc_dl_cnt < MAX_PAGE_ATTACHMENTS:
                with contextlib.suppress(Exception): rec = download_doc_attachment(sroot, abs_u, final_url, ast_out, max_bytes=max_att_bytes)
            if rec:
                doc_dl_cnt, seen_doc[abs_u] = doc_dl_cnt + 1, rec["file"]
                if all(d.get("file") != rec["file"] for d in staged_docs): staged_docs.append({**rec, "label": lbl})
            else: seen_doc[abs_u] = ""
        return f"[{lbl}]({eff_prefix}{seen_doc[abs_u]}{title_s})" if seen_doc[abs_u] else f"[{lbl}]({abs_u}{title_s})"

    md_text = re.sub(r"\n{3,}", "\n\n", _MD_LINK_RE.sub(_sub_doc, re.sub(r"(?<!!)\[\s*\]\([^)\n]*\)", "", _MD_IMG_RE.sub(_sub_img, raw_md))))
    b_norm = (md_text.strip() + "\n") if md_text.strip() else ""
    b_sha, bf = _sha16(b_norm.encode("utf-8")), tool_sdk.atomic_write_sandbox(sroot, ex_dir / "body.md", b_norm, system_dir=sdir, exports_dir=edir)
    ast_files = [a for a in sorted(ast_out.iterdir()) if a.is_file()] if ast_out.is_dir() else []
    ast_dir_rel, orig_rel, body_rel = (ast_out.relative_to(sroot).as_posix() if ast_files else ""), (dl_file.relative_to(sroot).as_posix() if sroot in dl_file.resolve().parents else ""), bf.relative_to(sroot).as_posix()
    att_flag = f" --set asset_count={len(ast_files)} --attach assets_dir={ast_dir_rel}" if (ast_dir_rel and has_assets_dir) else ("".join(f" --asset {p.relative_to(sroot).as_posix()}" for p in ast_files[:20]) if ast_files else "")
    nxt_cmd = f'./gewu.command {alias} put --scope "{sc}" --type source --set "title={h1}" --set source_kind=url --set "source_url={orig_url}" --set request_key=sha256:{mf["source_sha256"]} --body-file {body_rel}' + (f" --attach origin_file={orig_rel}" if orig_rel else "") + att_flag
    return {"status": "ok", "url": orig_url, "final_url": final_url, "title": h1, "source_sha256": mf["source_sha256"], "body_sha256": b_sha, "prose_chars": cls["prose_chars"], "body_file": body_rel, "origin_file": orig_rel, "assets_dir": ast_dir_rel, "asset_count": len(ast_files), "skipped_small_images": small_cnt, "assets": [(ast_out / a["file"]).relative_to(sroot).as_posix() for a in staged_imgs if (ast_out / a["file"]).is_file()], "doc_attachments": [{**d, "path": (ast_out / d["file"]).relative_to(sroot).as_posix()} for d in staged_docs if (ast_out / d["file"]).is_file()], "next_put_command": nxt_cmd, "depth": depth}


def _emit_url_batch(sroot: Path, wdir: Path, sdir: str, edir: str, ok_l: List[Dict[str, Any]], *, has_ad: bool, alias: str, sc: str, project_id: str, authority_tier: str) -> Tuple[str, str]:
    ops, mf_items = [], []
    for r in ok_l:
        btxt = (sroot / r["body_file"]).read_text("utf-8")
        if len(btxt.encode("utf-8")) > 500_000: continue
        oname = Path(r["origin_file"]).name if r.get("origin_file") else "origin.html"
        set_d: Dict[str, Any] = {"title": r["title"], "source_kind": "url", "source_url": r["url"], "source_name": oname, "request_key": f"sha256:{r['source_sha256']}", **({"project_id": project_id, "topic": project_id} if project_id else {}), **({"authority_tier": authority_tier} if authority_tier else {}), **({"asset_count": r["asset_count"]} if (r.get("assets_dir") and has_ad) else {})}
        att_d = {**({"origin_file": r["origin_file"]} if r.get("origin_file") else {}), **({"assets_dir": r["assets_dir"]} if (r.get("assets_dir") and has_ad) else {})}
        ops.append({"type": "source", "set": set_d, "body": btxt, **({"attach": att_d} if att_d else {})})
        mf_items.append({"url": r["url"], "title": r["title"], "source_sha256": r["source_sha256"], "body_sha256": r.get("body_sha256", ""), "project_id": project_id, "extracted_file": r["body_file"]})
    if not ops: return "", ""
    bf = tool_sdk.atomic_write_sandbox(sroot, wdir / "batch-url-put.json", json.dumps(ops, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir).relative_to(sroot).as_posix()
    mf = tool_sdk.atomic_write_sandbox(sroot, wdir / "batch-url-manifest.json", json.dumps({"items": mf_items, "batch_file": bf}, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir).relative_to(sroot).as_posix()
    return bf, mf


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Stateless BM25 wave search, concurrent SSRF-safe URL fetch, attachment caps & batch-put staging")
    sub = ap.add_subparsers(dest="cmd", required=True)
    fetch_fls = [("--urls", dict(default="")), ("--dropzone", dict(action="store_true")), ("--depth", dict(type=int, default=1)), ("--min-chars", dict(type=int, default=300)), ("--no-dedup", dict(action="store_true")), ("--actor", dict(default="")), ("--no-attachments", dict(action="store_true")), ("--no-images", dict(action="store_true")), ("--max-attachment-mb", dict(type=float, default=10.0)), ("--min-image-px", dict(type=int, default=DEFAULT_MIN_IMG_PX)), ("--min-image-bytes", dict(type=int, default=DEFAULT_MIN_IMG_BYTES)), ("--workers", dict(type=int, default=4)), ("--project-id", dict(default="")), ("--authority-tier", dict(default="")), ("--no-batch", dict(action="store_true"))]
    loc_fls = [("--file", dict(required=True)), ("--base-url", dict(required=True)), ("--card-id", dict(default="")), ("--no-attachments", dict(action="store_true")), ("--no-images", dict(action="store_true")), ("--max-attachment-mb", dict(type=float, default=10.0)), ("--min-image-px", dict(type=int, default=DEFAULT_MIN_IMG_PX)), ("--min-image-bytes", dict(type=int, default=DEFAULT_MIN_IMG_BYTES))]
    for cname in ("harvest", "fetch", "status", "resume", "localize"):
        p = sub.add_parser(cname)
        for fl, kw in (("--domain-dir", dict(required=True)), ("--scope", dict(default="default")), ("--workbench", dict(required=True)), *((("--query", dict(required=True)), ("--seed-urls", dict(default="")), ("--top-k", dict(type=int, default=8))) if cname == "harvest" else (fetch_fls if cname in ("fetch", "resume") else (loc_fls if cname == "localize" else ())))): p.add_argument(fl, **kw)
    a = ap.parse_args(argv)
    dom = Path(a.domain_dir).resolve()
    ws_r = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom.parent).resolve()
    try:
        sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom, a.scope)
        wdir = tool_sdk.resolve_workbench_dir(sroot, a.workbench, sdir)
        ckpt = wdir / "harvest-ckpt.jsonl"
        if a.cmd == "status":
            waves = [json.loads(x) for x in ckpt.read_text("utf-8").splitlines() if x.strip()] if ckpt.is_file() else []
            data: Any = {"workbench": a.workbench, "waves": len(waves), "pending_urls": [u for w in waves for u in (w.get("pending_urls") or [])], "records": waves}
        elif a.cmd == "localize":
            tool_sdk.assert_writable()
            src_f = tool_sdk.within_fence(sroot, Path(a.file) if Path(a.file).is_absolute() else (sroot / a.file.lstrip("/")))
            uh, (lpfx, has_ad, w_img) = _sha16(f"{a.base_url}:{src_f.name}".encode("utf-8"))[:10], _detect_asset_link_prefix(dom)
            data = _stage_file_content(sroot, ws_r, wdir / "loc" / uh, src_f, a.base_url, a.base_url, sdir, edir, 1, 0, link_prefix=lpfx, has_assets_dir=has_ad, wiki_img=w_img, alias=alias, sc=sc, card_id_override=a.card_id, fetch_imgs=not a.no_images, fetch_atts=not a.no_attachments, max_att_bytes=int(max(0.0, a.max_attachment_mb) * 1048576), min_img_px=a.min_image_px, min_img_bytes=a.min_image_bytes)
        elif a.cmd == "harvest":
            tool_sdk.assert_writable()
            engine, raw_hits = _search_candidates(dom, ws_r, sroot, a.query, max(a.top_k * 2, 10), [u.strip() for u in re.split(r"[\r\n,]+", a.seed_urls) if u.strip()])
            ranked = _bm25_rank(a.query, raw_hits, a.top_k)
            for r in ranked:
                if r.get("snippet"): tool_sdk.atomic_write_sandbox(sroot, wdir / "pages" / f"{_sha16(r['url'].encode('utf-8'))}.md", f"# {r.get('title', '')}\n\nURL: {r['url']}\n\n{r['snippet']}\n", system_dir=sdir, exports_dir=edir)
            pend, prev = [r["url"] for r in ranked if r.get("url")], (ckpt.read_text("utf-8") if ckpt.is_file() else "")
            tool_sdk.atomic_write_sandbox(sroot, ckpt, prev + json.dumps({"at": _now(), "scope": sc, "query": a.query, "engine": engine, "candidates": ranked, "pending_urls": pend}, ensure_ascii=False) + "\n", system_dir=sdir, exports_dir=edir)
            data = {"workbench": a.workbench, "engine": engine, "candidate_count": len(ranked), "candidates": ranked, "pending_urls": pend}
        else:
            tool_sdk.assert_writable()
            if not (1 <= a.depth <= MAX_URL_CRAWL_DEPTH): raise ValueError(f"--depth 须在 1..{MAX_URL_CRAWL_DEPTH} 之间")
            waves = [json.loads(x) for x in ckpt.read_text("utf-8").splitlines() if x.strip()] if ckpt.is_file() else []
            urls = list(dict.fromkeys(u for w in waves for u in (w.get("pending_urls") or []))) if a.cmd == "resume" else [u.strip() for u in re.split(r"[\r\n,]+", a.urls) if u.strip().startswith(("http://", "https://"))]
            if getattr(a, "dropzone", False):
                dz_roots = [*(sroot / dz for dz in ("C00-dropzone", "G01-dropzone", "00-dropzone", "05-dropzone") if (sroot / dz).is_dir() and not (sroot / dz).is_symlink()), *(p / dz for p in (sorted((sroot / "50-projects").iterdir()) if (sroot / "50-projects").is_dir() else ()) for dz in ("C00-dropzone", "G01-dropzone", "00-dropzone", "05-dropzone") if p.is_dir() and not p.is_symlink() and (p / dz).is_dir() and not (p / dz).is_symlink())]
                for fp in (f for dz_r in dz_roots for f in sorted(dz_r.rglob("*")) if f.is_file() and not f.is_symlink() and f.suffix.lower() in (".url", ".urls", ".txt", ".md")):
                    raw_u = fp.read_text("utf-8-sig", errors="ignore")
                    pr = parse_url_request(raw_u)
                    urls.extend(u for u in (pr[0] if pr else re.findall(r"https?://[^\s\)\"'<>]+", raw_u)) if u not in urls)
            umap, smap, dedup_warn = ({}, {}, "") if a.no_dedup else _load_existing_sources(ws_r, dom, alias, sc, actor=a.actor)
            (lpfx, has_ad, w_img), max_att_b, ok_l, crawl_l, disc_l, dup_l, err_l, todo = _detect_asset_link_prefix(dom), int(max(0.0, a.max_attachment_mb) * 1048576), [], [], [], [], [], []
            for idx, u in enumerate(urls):
                dup_l.append(du) if (not a.no_dedup and (du := _match_dup(umap, smap, url=u))) else todo.append((idx, u))
            t_all, res_map = time.monotonic(), {}
            def _fetch_one(it: Tuple[int, str]) -> None:
                i0, u0 = it
                uh, t0 = _sha16(u0.encode("utf-8"))[:10], time.monotonic()
                try:
                    dl_f, fin_u = download_url_with_final(sroot, u0, wdir / "dl" / uh)
                    t1 = time.monotonic()
                    r0 = _stage_file_content(sroot, ws_r, wdir / "ex" / uh, dl_f, u0, fin_u, sdir, edir, a.depth, a.min_chars, link_prefix=lpfx, has_assets_dir=has_ad, wiki_img=w_img, alias=alias, sc=sc, project_id=a.project_id, fetch_imgs=not a.no_images, fetch_atts=not a.no_attachments, max_att_bytes=max_att_b, min_img_px=a.min_image_px, min_img_bytes=a.min_image_bytes)
                    res_map[i0] = (u0, {**r0, "timing_ms": {"fetch_ms": int((t1 - t0) * 1000), "convert_ms": int((time.monotonic() - t1) * 1000)}}, None)
                except Exception as exc:
                    ec_info = classify_fetch_error(exc)
                    res_map[i0] = (u0, None, {"url": u0, "error_type": type(exc).__name__, "error_code": ec_info["error_code"], "error_category": ec_info["error_category"], "reason": tool_sdk.redact_paths(str(exc), scope_root=sroot, domain_id=dom.name, scope_id=sc), **({"hint": ec_info["hint"]} if ec_info.get("hint") else {}), "fetch_ms": int((time.monotonic() - t0) * 1000)})
            nw = min(max(1, int(a.workers)), max(1, len(todo)))
            if nw > 1 and len(todo) > 1:
                q_u: "queue.Queue[Optional[Tuple[int, str]]]" = queue.Queue()
                for it in [*todo, *([None] * nw)]: q_u.put(it)
                def _wk() -> None:
                    while (it := q_u.get()) is not None: _ = (_fetch_one(it), q_u.task_done())
                ths = [threading.Thread(target=_wk, daemon=True) for _ in range(nw)]
                for t in ths: t.start()
                for t in ths: t.join()
            else:
                for it in todo: _fetch_one(it)
            seen_bsha: set[str] = set()
            for i0, u0 in todo:
                _, r, err_d = res_map[i0]
                if err_d or r is None:
                    err_l.append(err_d or {"url": u0, "error_type": "UnknownError", "reason": "unknown"})
                elif r["status"] == "ok" and not a.no_dedup and (ds := (_match_dup(umap, smap, url=str(r.get("final_url") or u0), sha=(ssha := str(r.get("source_sha256") or ""))) or ({"status": "duplicate_reused", "url": u0, "source_sha256": ssha, "reused_id": "", "reason": "batch_source_sha256"} if (ssha and ssha in seen_bsha) else None))):
                    dup_l.append(ds)
                else:
                    if r["status"] == "ok" and r.get("source_sha256"): seen_bsha.add(str(r["source_sha256"]))
                    (crawl_l if r["status"] in ("nav_index", "thin_with_links") else (disc_l if r["status"] == "discarded_invalid" else ok_l)).append(r)
            if a.cmd == "resume" and waves and not err_l:
                tool_sdk.atomic_write_sandbox(sroot, ckpt, "\n".join(json.dumps({**w, "pending_urls": []}, ensure_ascii=False) for w in waves) + "\n", system_dir=sdir, exports_dir=edir)
            b_file, m_file = ("", "") if a.no_batch else _emit_url_batch(sroot, wdir, sdir, edir, ok_l, has_ad=has_ad, alias=alias, sc=sc, project_id=a.project_id, authority_tier=a.authority_tier)
            rep = {"at": _now(), "elapsed_ms": int((time.monotonic() - t_all) * 1000), "ok_count": len(ok_l), "error_count": len(err_l), "errors": err_l, "timings": [{"url": r["url"], "status": r["status"], **(r.get("timing_ms") or {})} for r in [*ok_l, *crawl_l, *disc_l]]}
            rep_f = tool_sdk.atomic_write_sandbox(sroot, wdir / "harvest-report.json", json.dumps(rep, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir).relative_to(sroot).as_posix()
            data = {"workbench": a.workbench, "depth": a.depth, "workers": nw, "elapsed_ms": rep["elapsed_ms"], "report_file": rep_f, "staged_ok": ok_l, "batch_file": b_file, "manifest_file": m_file, "next_batch_put_command": (f'./gewu.command {alias} put --scope "{sc}" --batch {b_file}' if b_file else ""), "duplicates": dup_l, "reused_ids": list(dict.fromkeys(d["reused_id"] for d in dup_l if d.get("reused_id"))), "crawl_candidates": crawl_l, "discarded": disc_l, "errors": err_l, **({"dedup_warning": dedup_warn} if dedup_warn else {})}
        sys.stdout.write(json.dumps({"ok": True, "pack": "url-harvest", "action": a.cmd, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "pack": "url-harvest", "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
