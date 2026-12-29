#!/usr/bin/env python3
# gewu-budget: heavy
"""Stateless multimodal converter (PDF/DOCX/PPTX/XLSX/CSV/HTML/RTF/diagrams), Markdown normalizer, window refiner & layered SVG validator."""
from __future__ import annotations
import argparse, csv, hashlib, html.parser, io, ipaddress, json, os, posixpath, re, socket, sys, urllib.parse, urllib.request, xml.etree.ElementTree as ET, zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

for _d in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3] / "tool-catalog", Path(__file__).resolve().parents[3] / "tools"):
    if ((_d / "tool_sdk.py").is_file() or (_d / "fmt_pdf.py").is_file()) and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk
from fmt_batch import detect_domain_source_meta, find_existing_duplicate, run_convert_batch
from fmt_pdf import extract_pdf
from fmt_sanitize import _code_mask, normalize_md

IMG_EXTS, _SKIP_TAGS = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".bmp"}, {"script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "iframe", "button"}
_TITLE_NOISE_RE, _STEM_RE = re.compile(r"\s*[-_|—]\s*(?:知乎|掘金|微信公众平台|CSDN.*|简书|博客园|Medium|GitHub|InfoQ|36氪|少数派).*$", re.I), re.compile(r"[^A-Za-z0-9._\u4e00-\u9fff-]+")
_FORBIDDEN_VOL_SEG_RE, _ASSETS_PATH_RE = re.compile(r"(?:^|/)(?:00-index|(?:10|20|30|40|50|70|80)-[A-Za-z0-9_-]+|90-system/(?:state|fixtures|assets|decisions|reports|archives|attachments|slices))(?:/|$)"), re.compile(r'assets_dir:\s*(?:\{[^\n]*?\bpath:\s*|\n\s+path:\s*)"([^"]+)"')
_sha16, _ltag = (lambda b: hashlib.sha256(b).hexdigest()[:16]), (lambda el: el.tag.split("}", 1)[-1].lower())
_slug = lambda t: (re.sub(r"-{2,}", "-", re.sub(r"\s+", "-", re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', "-", str(t or "").strip()))).strip("-.")[:36].rstrip("-.") or "untitled")


def _write_0644(dst: Path, raw: bytes) -> None:
    dst.write_bytes(raw)
    os.chmod(dst, 0o644)


def _guard_out_path(target: Path, scope_root: Optional[Path] = None, system_dir: str = "90-system", exports_dir: str = "60-exports") -> Path:
    tool_sdk.assert_writable()
    if scope_root is not None:
        for r in (tool_sdk.within_fence(scope_root, scope_root / system_dir / "tmp"), tool_sdk.within_fence(scope_root, scope_root / exports_dir)):
            try: return tool_sdk.within_fence(r, target)
            except ValueError: continue
        raise ValueError("E_DIRECT_VOLUME_WRITE_FORBIDDEN: fmt-convert 仅允许写入 <system_dir>/tmp/wb-* 工作台")
    if _FORBIDDEN_VOL_SEG_RE.search(target.as_posix()): raise ValueError("E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止向正式受控数据卷分区直接写出转换文件")
    return target


def _validate_url(url: str) -> None:
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.hostname.lower() in ("localhost", "ip6-localhost") or p.hostname.lower().endswith(".local"): raise ValueError(f"仅允许无凭据非回环 http/https 链接：{url}")
    if any(not ipaddress.ip_address(info[4][0]).is_global for info in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))): raise ValueError("SSRF 防护拦截非公网地址")


class _HTMLRich(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out, self.skip, self.in_pre, self.in_title, self.title, self.og_title, self.href, self.link_buf, self.in_tbl, self.rows, self.cell = [], 0, False, False, "", "", "", [], False, [], None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t, ad = tag.lower(), {k.lower(): (v or "") for k, v in attrs}
        if t == "meta" and ad.get("property", "").lower() in ("og:title", "twitter:title") and ad.get("content"): self.og_title = ad["content"].strip()
        if t in _SKIP_TAGS or self.skip:
            self.skip += 1 if t in _SKIP_TAGS else 0
            return
        tok_map = {"h1": "\n\n# ", "h2": "\n\n## ", "h3": "\n\n### ", "h4": "\n\n#### ", "h5": "\n\n##### ", "h6": "\n\n###### ", "p": "\n\n", "div": "\n\n", "section": "\n\n", "article": "\n\n", "blockquote": "\n\n> ", "br": "\n", "li": "\n- "}
        if t == "title": self.in_title = True
        elif t in tok_map: self.out.append(tok_map[t])
        elif t == "pre": self.out.append("\n\n```text\n")
        elif t == "code" and not self.in_pre: self.out.append("`")
        elif t == "a" and ad.get("href"): self.href, self.link_buf = ad["href"].strip().replace("\\", "/"), []
        elif t == "img":
            src = next((u for k in ("data-src", "data-original", "data-actualsrc", "data-lazy-src", "src") if (u := ad.get(k, "").strip().replace("\\", "/")) and not u.startswith("data:") and not re.search(r"(?:^|/)(?:spacer|blank|pixel|placeholder|1x1)\.(?:gif|png|jpg)$", u, re.I)), "") or (ad["srcset"].split(",")[0].strip().split()[0].replace("\\", "/") if ad.get("srcset") else "")
            if src and not src.startswith("data:"):
                alt = re.sub(r"[\[\]\r\n]+", " ", ad.get("alt") or "image").strip() or "image"
                (self.cell if self.cell is not None else self.out).append(f"\n\n![{alt}]({src})\n\n" if self.cell is None else f"![{alt}]({src})")
        elif t == "table": self.in_tbl, self.rows = True, []
        elif t == "tr" and self.in_tbl: self.rows.append([])
        elif t in ("td", "th") and self.in_tbl: self.cell = []
        if t == "pre": self.in_pre = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS and self.skip: self.skip -= 1
        elif self.skip: return
        elif t == "title": self.in_title = False
        elif t == "pre":
            self.in_pre = False
            self.out.append("\n```\n\n")
        elif t == "code" and not self.in_pre: self.out.append("`")
        elif t == "a" and self.href:
            if txt := "".join(self.link_buf).strip(): (self.cell if self.cell is not None else self.out).append(f"[{txt}]({self.href}) ")
            self.href, self.link_buf = "", []
        elif t in ("td", "th") and self.in_tbl and self.cell is not None:
            if self.rows: self.rows[-1].append(re.sub(r"\s+", " ", "".join(self.cell)).replace("|", "\\|").strip())
            self.cell = None
        elif t == "table" and self.in_tbl:
            self.in_tbl = False
            if tbl := _md_table([r for r in self.rows if any(r)]): self.out.append(f"\n\n{tbl}\n\n")

    def handle_data(self, data: str) -> None:
        if self.skip: return
        if self.in_title: self.title += data
        elif self.in_pre: self.out.append(data)
        elif (s := re.sub(r"[ \t\r\n]+", " ", data)).strip(): (self.link_buf if self.href else (self.cell if self.cell is not None else self.out)).append(s)


def _md_table(rows: List[List[str]]) -> str:
    return "" if not rows else "\n".join(["| " + " | ".join(rows[0] + [""] * ((w := max(len(r) for r in rows)) - len(rows[0]))) + " |", "| " + " | ".join([":---"] * w) + " |", *("| " + " | ".join(r + [""] * (w - len(r))) + " |" for r in rows[1:])])


def _save_zip_entry(zf: zipfile.ZipFile, entry: str, wb_out: Path, assets: List[Dict[str, str]], seen: Dict[str, str]) -> str:
    ext = Path(entry).suffix.lower()
    if entry not in zf.namelist() or ext not in IMG_EXTS: return ""
    raw = zf.read(entry)
    fn = seen.get(s := _sha16(raw)) or f"{s}{ext}"
    if s not in seen:
        _write_0644(wb_out / fn, raw)
        seen[s] = fn
        assets.append({"file": fn, "sha256": s, "source_entry": entry})
    return fn


def _rels_map(zf: zipfile.ZipFile, rels_path: str, base_dir: str) -> Dict[str, str]:
    return {} if rels_path not in zf.namelist() else {rel.attrib["Id"]: posixpath.normpath(posixpath.join(base_dir, rel.attrib["Target"].lstrip("/")) if not rel.attrib["Target"].startswith("/") else rel.attrib["Target"].lstrip("/")) for rel in ET.fromstring(zf.read(rels_path)) if rel.attrib.get("Id") and rel.attrib.get("Target") and not rel.attrib["Target"].startswith(("http://", "https://"))}


def _extract_docx(src: Path, wb_out: Path) -> Tuple[str, List[Dict[str, str]]]:
    assets, seen, blocks, used = [], {}, [], set()
    with zipfile.ZipFile(src) as zf:
        rmap = _rels_map(zf, "word/_rels/document.xml.rels", "word")
        body = next((el for el in ET.fromstring(zf.read("word/document.xml")) if el.tag.endswith("}body")), None) if "word/document.xml" in zf.namelist() else None
        for ch in (list(body) if body is not None else []):
            if ch.tag.endswith("}p"):
                hlv, is_li, parts = 0, False, []
                for el in ch.iter():
                    if el.tag.endswith("}pStyle") and (m := re.match(r"^(?:Heading|标题)\s*([1-6])$", el.attrib.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", ""), re.I)): hlv = int(m.group(1))
                    elif el.tag.endswith("}numPr"): is_li = True
                    elif el.tag.endswith("}t") and el.text: parts.append(el.text)
                    elif el.tag.endswith(("}blip", "}imagedata")) and (ent := rmap.get(next((v for k, v in el.attrib.items() if k.endswith(("}embed", "}id"))), ""), "")) and (fn := _save_zip_entry(zf, ent, wb_out, assets, seen)):
                        _ = (used.add(ent), parts.append(f"\n\n![image]({fn})\n\n"))
                if txt := "".join(parts).strip(): blocks.append(f"{'#' * hlv} {txt}" if hlv else (f"- {txt}" if is_li and not txt.startswith("![") else txt))
            elif ch.tag.endswith("}tbl") and (tbl := _md_table([r for r in [[" ".join("".join(t.text or "" for t in tc.iter() if t.tag.endswith("}t")).split()).replace("|", "\\|") for tc in tr if tc.tag.endswith("}tc")] for tr in ch if tr.tag.endswith("}tr")] if any(r)])):
                blocks.append(tbl)
        blocks.extend(f"![media]({fn})" for n in sorted(zf.namelist()) if n.startswith("word/media/") and n not in used and (fn := _save_zip_entry(zf, n, wb_out, assets, seen)))
    return "\n\n".join(blocks), assets


def _extract_pptx(src: Path, wb_out: Path) -> Tuple[str, List[Dict[str, str]]]:
    assets, seen, slides, used = [], {}, [], set()
    with zipfile.ZipFile(src) as zf:
        for idx, sn in enumerate(sorted((n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda s: int(re.findall(r"\d+", s)[-1])), 1):
            rmap, root = _rels_map(zf, f"ppt/slides/_rels/{Path(sn).name}.rels", "ppt/slides"), ET.fromstring(zf.read(sn))
            paras = [x for x in ("".join(t.text or "" for t in p.iter() if p.tag.endswith("}t")).strip() for p in root.iter() if p.tag.endswith("}p")) if x]
            imgs = [f"![slide-{idx}]({fn})" for el in root.iter() if el.tag.endswith("}blip") and (ent := rmap.get(next((v for k, v in el.attrib.items() if k.endswith("}embed")), ""), "")) and (fn := _save_zip_entry(zf, ent, wb_out, assets, seen)) and (used.add(ent) or True)]
            ttl, body = (paras[0][:60] if paras else f"Slide {idx}"), ("\n".join([*(f"- {p}" for p in paras[1:]), *imgs]) or (paras[0] if paras else ""))
            if ttl or body: slides.append(f"## Slide {idx} · {ttl}\n\n{body}".strip())
        slides.extend(f"![ppt-media]({fn})" for n in sorted(zf.namelist()) if n.startswith("ppt/media/") and n not in used and (fn := _save_zip_entry(zf, n, wb_out, assets, seen)))
    return "\n\n".join(slides), assets


def _bundle_local_imgs(body: str, base_dir: Path, wb_out: Path) -> Tuple[str, List[Dict[str, str]]]:
    assets, seen, used_fn, broot = [], {}, set(), base_dir.resolve()
    for om in list(re.finditer(r"!\[\[([^\]|#\n]+)(?:#[^\]|\n]*)?(?:\|([^\]\n]*))?\]\]", body)):
        oc = (base_dir / urllib.parse.unquote(om.group(1).strip())).resolve()
        if oc.is_file() and not oc.is_symlink() and oc.suffix.lower() in IMG_EXTS and (oc.parent == broot or broot in oc.parents):
            body = body.replace(om.group(0), f"![{(om.group(2) or oc.stem).strip()}]({om.group(1).strip()})")
    for ref in list(dict.fromkeys(m.group(1) for m in re.finditer(r"!\[[^\]]*\]\(([^)\s]+)\)", body))):
        if not ref.startswith(("http://", "https://", "data:")) and "90-system/" not in ref and (cand := (base_dir / urllib.parse.unquote(ref)).resolve()).is_file() and not cand.is_symlink() and cand.suffix.lower() in IMG_EXTS and (cand.parent == broot or broot in cand.parents):
            rb, ext, st = cand.read_bytes(), cand.suffix.lower(), _STEM_RE.sub("-", cand.stem).strip("-.")[:48]
            fn = seen.get(s := _sha16(rb)) or (f"{st}{ext}" if (st and f"{st}{ext}" not in used_fn) else (f"{st}-{s[:8]}{ext}" if st else f"{s}{ext}"))
            if s not in seen:
                _ = (_write_0644(wb_out / fn, rb), seen.__setitem__(s, fn), used_fn.add(fn), assets.append({"file": fn, "sha256": s}))
            body = body.replace(f"({ref})", f"({fn})")
    return body, assets


def _extract_body(src: Path, wb_out: Path) -> Tuple[str, List[Dict[str, str]], str]:
    raw, ext = src.read_bytes(), src.suffix.lower()
    if ext == ".pdf": return extract_pdf(src, wb_out)
    if ext in (".docx", ".pptx"): return (*(_extract_docx(src, wb_out) if ext == ".docx" else _extract_pptx(src, wb_out)), src.stem)
    if ext == ".csv": return (_md_table([[c.replace("|", "\\|").strip() for c in r] for r in csv.reader(io.StringIO(raw.decode("utf-8", "replace"))) if any(r)]), [], src.stem)
    if ext == ".xlsx":
        assets, seen, out = [], {}, []
        with zipfile.ZipFile(src) as zf:
            sh = ["".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")) for si in ET.fromstring(zf.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in zf.namelist() else []
            for sn in sorted(n for n in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)):
                if rows := [r for r in [[((sh[int(v)] if c.attrib.get("t") == "s" and v.isdigit() and int(v) < len(sh) else v).replace("|", "\\|").strip()) for c in r for v in [next((ch.text or "" for ch in c if ch.tag.endswith("}v")), "")]] for r in ET.fromstring(zf.read(sn)).iter() if r.tag.endswith("}row")] if any(r)]:
                    out.append(f"## {Path(sn).stem}\n\n" + _md_table(rows))
            out.extend(f"![sheet-media]({fn})" for n in sorted(zf.namelist()) if n.startswith("xl/media/") and (fn := _save_zip_entry(zf, n, wb_out, assets, seen)))
        return "\n\n".join(out), assets, src.stem
    if ext in (".html", ".htm"):
        enc_m = re.search(rb'charset=["\']?([A-Za-z0-9._-]+)', raw[:4096], re.I)
        try: html_s = raw.decode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else (enc_m.group(1).decode("ascii", "ignore") if enc_m else "utf-8"))
        except (LookupError, UnicodeDecodeError): html_s = raw.decode("utf-8", "replace")
        hp = _HTMLRich()
        hp.feed(html_s)
        ttl, body = _TITLE_NOISE_RE.sub("", (hp.og_title or hp.title or "").strip()).strip(), re.sub(r"\n{3,}", "\n\n", "".join(hp.out)).strip()
        return (*_bundle_local_imgs(f"# {ttl}\n\n{body}" if (ttl and not re.match(r"^#\s+", body)) else body, src.parent, wb_out), (ttl or src.stem))
    if ext == ".rtf": return re.sub(r"\\[a-z]+\d*\s?|[{}]", "", raw.decode("utf-8", "replace")).strip(), [], src.stem
    if ext in (".drawio", ".excalidraw") or src.name.lower().endswith((".drawio.svg", ".excalidraw.json")):
        labels = re.findall(r'(?:value|"text")\s*[:=]\s*"([^"\n]{2,120})"', raw.decode("utf-8", "replace"))
        return f"## 工程图节点抽取（{src.name}）\n\n" + ("\n".join(f"- {l}" for l in dict.fromkeys(labels)) or "（无文本节点）"), [], src.stem
    if ext in IMG_EXTS:
        fn = f"{_STEM_RE.sub('-', src.stem).strip('-.')[:48] or _sha16(raw)}{ext}"
        _write_0644(wb_out / fn, raw)
        return f"![{src.stem}]({fn})", [{"file": fn, "sha256": _sha16(raw)}], src.stem
    ts = raw.decode("utf-8", "replace").strip()
    fm_t = re.search(r"(?m)^title\s*:\s*[\"']?([^\"'\n]+)[\"']?\s*$", ts[:2000]) if ts.lstrip("\ufeff").startswith("---") else None
    return (*_bundle_local_imgs(ts, src.parent, wb_out), ((fm_t.group(1).strip() if fm_t else "") or src.stem))


def validate_layered_svg(raw_bytes: bytes, w: int = 1440, h: int = 810, no_gradient: bool = True) -> List[str]:
    root = ET.fromstring(raw_bytes.decode("utf-8-sig"))
    if _ltag(root) != "svg": raise ValueError("SVG 根节点必须为 <svg>")
    if [int(float(x)) for x in re.split(r"[\s,]+", (root.attrib.get("viewBox") or "").strip()) if x] != [0, 0, w, h]: raise ValueError(f"SVG viewBox 须为 '0 0 {w} {h}'")
    if len(layers := [str(el.attrib["id"]).strip() for el in root.iter() if _ltag(el) == "g" and str(el.attrib.get("id") or "").strip()]) < 2: raise ValueError("分层可编辑 SVG 至少须包含 2 个带语义 id 的 <g> 图层组")
    if not any(_ltag(el) == "text" and "".join(el.itertext()).strip() for el in root.iter()): raise ValueError("可编辑 SVG 须包含非空 <text> 节点")
    if any(_ltag(el) == "image" for el in root.iter()): raise ValueError("禁止在分层 SVG 中封装位图 <image> 节点")
    if no_gradient and any(_ltag(el) in ("lineargradient", "radialgradient") for el in root.iter()): raise ValueError("禁止使用渐变（linearGradient/radialGradient）")
    return layers


def get_window(body: str, offset: int, budget: int) -> Dict[str, Any]:
    if not (0 <= offset <= len(body)) or not (500 <= budget <= 12000): raise ValueError("offset 或 budget（500..12000）无效")
    sub = body[offset:]
    end = len(body) if len(sub) <= budget + 400 else offset + (sub.rfind("\n## ", 0, budget) if sub.rfind("\n## ", 0, budget) >= budget // 2 else (sub.rfind("\n\n", 0, budget) if sub.rfind("\n\n", 0, budget) > 0 else budget))
    return {"offset": offset, "end_offset": end, "next_offset": end, "total_chars": len(body), "body_sha16": _sha16(body.encode("utf-8")), "content": body[offset:end], "prev_context": body[max(0, offset - 300):offset], "next_preview": body[end:end + 300], "done": not body[end:].strip()}


def _convert_local_file(src: Path, wb_out: Path, dom_p: Optional[Path], sroot: Optional[Path], project_id: str = "") -> Dict[str, Any]:
    txt, assets, doc_ttl = _extract_body(src, wb_out)
    extra_ast: Dict[str, Any] = {}
    if (m_ad := _ASSETS_PATH_RE.search(mtxt := ((dom_p / "schema/meta.yaml").read_text("utf-8", errors="ignore") if (dom_p and assets and (dom_p / "schema/meta.yaml").is_file()) else ""))) and ("{id}" in (ad_p := m_ad.group(1)) or ad_p.startswith(("90-system/assets/", "S10-system/assets/"))):
        sys_ast = "S10-system/assets/" if ad_p.startswith("S10-system/assets/") else "90-system/assets/"
        ad_sub, up, is_a = wb_out / "assets", "../", (ad_p.startswith(("90-system/assets/", "S10-system/assets/")) and ("slices/" in mtxt or "21-slices/" in mtxt))
        ad_sub.mkdir(parents=True, exist_ok=True)
        wiki_p = f"{sys_ast}{{{{id}}}}-{_slug(doc_ttl)}/" if "{slug}" in ad_p else f"{sys_ast}{{{{id}}}}/"
        link_p = f"{up}{wiki_p}" if ad_p.startswith(("90-system/assets/", "S10-system/assets/")) else "./20-assets/{{id}}/"
        for a_it in assets:
            if (afn := str(a_it.get("file") or "")) and (wb_out / afn).is_file():
                _write_0644(ad_sub / afn, (wb_out / afn).read_bytes())
                txt = re.sub(r"!\[[^\]]*\]\(" + re.escape(afn) + r"\)", lambda _m, wp=wiki_p, n=afn: f"![[{wp}{n}]]", txt) if (is_a and Path(afn).suffix.lower() in IMG_EXTS) else re.sub(r"(!\[[^\]]*\]\()" + re.escape(afn) + r"(\))", lambda m, lp=link_p, n=afn: f"{m.group(1)}{lp}{n}{m.group(2)}", txt)
        extra_ast = {"assets_dir": (ad_sub.relative_to(sroot).as_posix() if sroot else str(ad_sub)), "asset_count": len(assets)}
    norm, stats = normalize_md(txt, for_source=True, is_html=src.suffix.lower() in (".html", ".htm"), kept_asset_fns=tuple(str(it.get("file") or "") for it in assets if it.get("file")))
    (wb_out / "extracted.md").write_text(norm, "utf-8")
    lns, bts = norm.splitlines(), len(norm.encode("utf-8"))
    hds = [{"line": i, "text": ln.strip()} for i, (ln, ic) in enumerate(zip(lns, _code_mask(lns)), 1) if not ic and re.match(r"^#{1,6}\s+\S", ln)][:25]
    hint = {"read_hint": "提取稿超过 200 行或 16 KiB，请用 fmt_convert.py window <extracted.md> --offset 0 --budget 3000 分窗读取"} if (len(lns) > 200 or bts > 16384) else {}
    raw_sha, b_sha = _sha16(src.read_bytes()), _sha16(((norm.strip() + "\n") if norm.strip() else "").encode("utf-8"))
    data: Dict[str, Any] = {"source_name": src.name, "detected_title": doc_ttl, "source_sha256": raw_sha, "body_sha256": b_sha, "request_key": f"sha256:{raw_sha}", "backend": ("pymupdf" if src.suffix.lower() == ".pdf" else "stdlib"), "markdown_file": "extracted.md", "assets": assets, "normalize_stats": stats, "total_bytes": bts, "total_lines": len(lns), "headings": hds, "preview_head": lns[:20], **extra_ast, **hint}
    (wb_out / "extract-manifest.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return data


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Stateless multimodal fmt-convert, Markdown normalizer, window refiner & SVG validator")
    sub = ap.add_subparsers(dest="cmd", required=True)
    specs = {"convert": [(("source",), {}), (("-o", "--out-dir"), dict(default="")), (("--domain-dir",), dict(default="")), (("--scope",), dict(default="")), (("--workbench",), dict(default="")), (("--project-id",), dict(default="")), (("--no-dedup",), dict(action="store_true")), (("--actor",), dict(default=""))], "convert-batch": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--workbench",), dict(required=True)), (("--dir",), dict(dest="dirs", action="append", default=[])), (("--files",), dict(default="")), (("--project-id",), dict(default="")), (("--source-type",), dict(default="")), (("--authority-tier",), dict(default="")), (("--parallel-threshold",), dict(type=int, default=2)), (("--max-workers",), dict(type=int, default=0)), (("--max-batch-bytes",), dict(type=int, default=1_500_000)), (("--no-dedup",), dict(action="store_true")), (("--actor",), dict(default=""))], "check": [(("file",), {})], "normalize": [(("file",), {}), (("--in-place",), dict(action="store_true")), (("--for-source",), dict(action="store_true"))], "window": [(("file",), {}), (("--offset",), dict(type=int, default=0)), (("--budget",), dict(type=int, default=3000))], "apply-window": [(("file",), {}), (("--offset",), dict(type=int, required=True)), (("--end-offset",), dict(type=int, required=True)), (("--expected-sha",), dict(required=True)), (("--body",), dict(default="")), (("--body-file",), dict(default=""))], "validate-svg": [(("file",), {}), (("--width",), dict(type=int, default=1440)), (("--height",), dict(type=int, default=810)), (("--allow-gradient",), dict(action="store_true"))]}
    for cn, fls in specs.items():
        sp = sub.add_parser(cn)
        for flags, kw in fls: sp.add_argument(*flags, **kw)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "convert":
            dom_p = Path(a.domain_dir).resolve() if a.domain_dir else None
            sroot, sc_id, alias, sdir, edir = tool_sdk.resolve_scope_root(dom_p, a.scope) if (dom_p and a.scope) else (None, "", "", "90-system", "60-exports")
            if a.workbench and sroot is None: raise ValueError("指定 --workbench 时须同时提供 --domain-dir 与 --scope")
            if not a.workbench and not a.out_dir: raise ValueError("须通过 -o/--out-dir 或 --workbench 指定输出工作台目录")
            raw_out = Path(a.out_dir) if a.out_dir else Path(".")
            raw_out = (sroot / raw_out) if (a.out_dir and sroot is not None and not raw_out.is_absolute() and raw_out.as_posix().startswith((f"{sdir}/tmp/", f"{edir}/"))) else raw_out
            wb_out = tool_sdk.resolve_workbench_dir(sroot, a.workbench, sdir) if (a.workbench and sroot is not None) else _guard_out_path(raw_out, sroot, sdir, edir)
            wb_out.mkdir(parents=True, exist_ok=True)
            if src_url := (a.source if a.source.startswith(("http://", "https://")) else ""):
                _validate_url(src_url)
                (wb_out / "fetched.html").write_bytes(urllib.request.urlopen(src_url, timeout=15).read(2 * 1024 * 1024))
                src = wb_out / "fetched.html"
            else: src = Path(a.source)
            dmeta, ws_r = (detect_domain_source_meta(dom_p) if (dom_p and a.scope and not a.no_dedup) else {}), (Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_p.parent).resolve() if dom_p else None)
            if hit := (find_existing_duplicate(ws_r, alias, sc_id, dmeta, source_sha256=_sha16(src.read_bytes()), source_url=src_url, actor=a.actor) if (ws_r and dmeta.get("object_type")) else None):
                data: Any = {"source_name": src.name, "source_sha256": _sha16(src.read_bytes()), "duplicate": True, "reused_ids": [hit["reused_id"]], **hit}
            else:
                data = _convert_local_file(src, wb_out, dom_p, sroot, a.project_id)
                bhit = find_existing_duplicate(ws_r, alias, sc_id, dmeta, body_sha256=data["body_sha256"], actor=a.actor) if (ws_r and dmeta.get("object_type")) else None
                data.update({"duplicate": True, "reused_ids": [bhit["reused_id"]], **bhit} if bhit else {"duplicate": False})
        elif a.cmd == "convert-batch":
            data = run_convert_batch(Path(a.domain_dir).resolve(), a.scope, a.workbench, dirs=a.dirs, files=([x.strip() for x in a.files.split(",") if x.strip()] if a.files else []), project_id=a.project_id, source_type=a.source_type, authority_tier=a.authority_tier, parallel_threshold=a.parallel_threshold, max_workers=a.max_workers, max_batch_bytes=a.max_batch_bytes, dedup=not a.no_dedup, actor=a.actor, convert_fn=_convert_local_file, fmt_script=Path(__file__).resolve())
        elif a.cmd in ("check", "normalize"):
            fp, raw = Path(a.file), Path(a.file).read_text("utf-8")
            norm, stats = normalize_md(raw, for_source=bool(a.cmd == "normalize" and a.for_source))
            if a.cmd == "normalize" and a.in_place and _guard_out_path(fp): fp.write_text(norm, "utf-8")
            data = {"clean": raw == norm and stats["heading_skips"] == 0, **stats, "body_sha16": _sha16(norm.encode("utf-8"))}
        elif a.cmd == "window": data = get_window(Path(a.file).read_text("utf-8"), a.offset, a.budget)
        elif a.cmd == "validate-svg": data = {"valid": True, "sha256": _sha16(rb := Path(a.file).read_bytes()), "spec": f"{a.width}x{a.height}", "layers": validate_layered_svg(rb, a.width, a.height, not bool(a.allow_gradient))}
        else:
            fp, raw = _guard_out_path(Path(a.file)), _guard_out_path(Path(a.file)).read_text("utf-8")
            if _sha16(raw.encode("utf-8")) != a.expected_sha[:16]: raise ValueError("expected_sha 不匹配，原文已变化")
            rep = sys.stdin.read() if a.body_file == "-" else (Path(a.body_file).read_text("utf-8") if a.body_file else a.body)
            new_txt, stats = normalize_md(raw[:a.offset] + rep + raw[a.end_offset:])
            fp.write_text(new_txt, "utf-8")
            data = {"applied": True, "new_sha16": _sha16(new_txt.encode("utf-8")), **stats}
        sys.stdout.write(json.dumps({"ok": True, "pack": "fmt-convert", "action": a.cmd, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "pack": "fmt-convert", "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
