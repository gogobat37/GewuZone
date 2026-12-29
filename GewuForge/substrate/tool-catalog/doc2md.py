#!/usr/bin/env python3
# gewu-budget: std-ops
"""Read-only 00-dropzone/ document & asset extractor into workbench draft dir (16-hex source_sha256)."""
from __future__ import annotations
import argparse, hashlib, html.parser, http.client, ipaddress, json, re, socket, ssl, sys, time, urllib.parse, xml.etree.ElementTree as ET, zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"}
REMOTE_EXTS = {".md", ".txt", ".json", ".csv", ".xml", ".html", ".htm", ".docx", *IMG_EXTS}
REDIRECT_CODES, MAX_DOCX_BYTES = {301, 302, 303, 307, 308}, 20 * 1024 * 1024
_NET_6TO4, _NET_TEREDO = ipaddress.ip_network("2002::/16"), ipaddress.ip_network("2001:0::/32")

def _check_ip_public(raw_ip: str) -> str:
    ip = ipaddress.ip_address(raw_ip.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and (ip in _NET_6TO4 or ip in _NET_TEREDO):
        raise ValueError(f"SSRF 防护拦截 6to4/Teredo 隧道地址：{raw_ip}")
    cands: List[Any] = [ip]
    v4m, s64, ter = getattr(ip, "ipv4_mapped", None), getattr(ip, "sixtofour", None), getattr(ip, "teredo", None)
    if v4m is not None: cands.append(v4m)
    if s64 is not None: cands.append(s64)
    if isinstance(ter, tuple): cands.extend(x for x in ter if x is not None)
    for c in cands:
        if c.is_loopback or c.is_private or c.is_link_local or c.is_reserved or c.is_multicast or c.is_unspecified or not c.is_global:
            raise ValueError(f"SSRF 防护拦截内网或保留地址：{raw_ip}")
    return str(ip)

def resolve_and_validate_url(url: str) -> Tuple[str, str, int, str, str]:
    if not url or any(ord(ch) < 32 for ch in url): raise ValueError("URL 为空或包含非法控制字符")
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise ValueError(f"仅允许无认证凭据的 http/https 外部链接：{url}")
    host = p.hostname.lower().rstrip(".")
    if host in ("localhost", "ip6-localhost") or host.endswith((".local", ".localhost", ".internal")):
        raise ValueError("禁止访问本地回环或内网域名后缀主机")
    port = p.port or (443 if p.scheme == "https" else 80)
    if port not in (80, 443): raise ValueError(f"SSRF 防护仅允许 80/443 标准端口：{port}")
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos: raise ValueError(f"无法解析目标主机：{host}")
    ips = [_check_ip_public(str(info[4][0])) for info in infos]
    return p.scheme, host, port, (p.path or "/") + (f"?{p.query}" if p.query else ""), ips[0]

def validate_url_no_ssrf(url: str) -> str: return resolve_and_validate_url(url)[4]

def _open_pinned_http(scheme: str, host: str, port: int, path_q: str, pinned_ip: str, max_bytes: int) -> Tuple[int, Dict[str, str], bytes]:
    deadline, sock = time.monotonic() + 30.0, socket.create_connection((pinned_ip, port), timeout=15)
    if scheme == "https":
        try: sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        except BaseException:
            sock.close()
            raise
    conn = http.client.HTTPConnection(host, port, timeout=15)
    conn.sock = sock
    try:
        h_lit = f"[{host}]" if ":" in host else host
        host_hdr = h_lit if port == (443 if scheme == "https" else 80) else f"{h_lit}:{port}"
        conn.request("GET", path_q, headers={"Host": host_hdr, "User-Agent": "GewuDoc2Md/2.0", "Connection": "close"})
        resp = conn.getresponse()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        if resp.status in REDIRECT_CODES: return resp.status, hdrs, b""
        buf, tot = bytearray(), 0
        while tot <= max_bytes:
            if time.monotonic() > deadline: raise ValueError("远程文档读取总耗时超过 30 秒上限")
            chunk = resp.read(min(65536, max_bytes + 1 - tot))
            if not chunk: break
            buf.extend(chunk)
            tot += len(chunk)
        return resp.status, hdrs, bytes(buf)
    finally: conn.close()

def fetch_url_bytes(url: str, *, max_redirects: int = 3, max_bytes: int = 2 * 1024 * 1024, transport_fn: Optional[Callable[..., Tuple[int, Dict[str, str], bytes]]] = None) -> bytes:
    cur_url, send = url, (transport_fn or _open_pinned_http)
    for hop in range(max_redirects + 1):
        scheme, host, port, path_q, pinned_ip = resolve_and_validate_url(cur_url)
        status, hdrs, raw = send(scheme, host, port, path_q, pinned_ip, max_bytes)
        if status in REDIRECT_CODES:
            loc = (hdrs.get("location") or "").strip()
            if not loc or hop >= max_redirects: raise ValueError("HTTP 重定向缺少 Location 或超过最大跳数上限")
            cur_url = urllib.parse.urljoin(cur_url, loc)
            continue
        if status < 200 or status >= 300: raise ValueError(f"远程抓取返回异常 HTTP 状态码：{status}")
        if len(raw) > max_bytes: raise ValueError("远程文档体积超过 2 MiB 安全上限")
        return raw
    raise ValueError("超过最大重定向次数")

class _HTMLStripper(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.chunks: List[str] = []
        self._skip = False
    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style"): self._skip = True
        elif tag in ("p", "br", "li", "h1", "h2", "h3", "tr"): self.chunks.append("\n")
    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"): self._skip = False
    def handle_data(self, data: str) -> None:
        if not self._skip and data.strip(): self.chunks.append(data.strip() + " ")

def _read_zip_bounded(zf: zipfile.ZipFile, name: str, rem: List[int]) -> bytes:
    zi = zf.getinfo(name)
    if zi.file_size > rem[0]: raise ValueError("DOCX 解压体积超过 20 MiB 安全上限")
    with zf.open(zi, "r") as fp: data = fp.read(rem[0] + 1)
    if len(data) > rem[0]: raise ValueError("DOCX 解压体积超过 20 MiB 安全上限")
    rem[0] -= len(data)
    return data

def _extract_docx(src: Path, out_dir: Path) -> Tuple[str, List[Dict[str, str]]]:
    paras: List[str] = []
    assets: List[Dict[str, str]] = []
    rem = [MAX_DOCX_BYTES]
    with zipfile.ZipFile(src, "r") as zf:
        if "word/document.xml" in zf.namelist():
            for p_el in ET.fromstring(_read_zip_bounded(zf, "word/document.xml", rem)).iter():
                if p_el.tag.endswith("}p"):
                    txt = "".join(t.text or "" for t in p_el.iter() if t.tag.endswith("}t")).strip()
                    if txt: paras.append(txt)
        for name in sorted(zf.namelist()):
            ext = Path(name).suffix.lower()
            if name.startswith("word/media/") and ext in IMG_EXTS:
                raw = _read_zip_bounded(zf, name, rem)
                sha16 = hashlib.sha256(raw).hexdigest()[:16]
                fname = f"{sha16}{ext}"
                (out_dir / fname).write_bytes(raw)
                assets.append({"file": fname, "sha256": sha16})
    return "\n\n".join(paras), assets

def _md_outline(md_txt: str) -> Dict[str, Any]:
    lns, bts, hds, fc = md_txt.splitlines(), len(md_txt.encode("utf-8")), [], None
    for i, ln in enumerate(lns, 1):
        m = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", ln)
        if m:
            fc = m.group(1) if fc is None else (None if m.group(1)[0] == fc[0] and len(m.group(1)) >= len(fc) and not m.group(2).strip() else fc)
            continue
        if fc is None and re.match(r"^#{1,6}\s+\S", ln) and len(hds) < 25: hds.append({"line": i, "text": ln.strip()})
    out: Dict[str, Any] = {"total_bytes": bts, "total_lines": len(lns), "headings": hds, "preview_head": lns[:20]}
    if len(lns) > 200 or bts > 16384: out["read_hint"] = "提取稿超过 200 行或 16 KiB，请按 headings 行号分段读取 extracted.md，避免整篇读入上下文"
    return out

def extract_file(src: Path, out_dir: Path) -> Dict[str, Any]:
    if src.is_symlink() or out_dir.is_symlink(): raise ValueError("源文件或输出目录禁止符号链接")
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = src.read_bytes()
    sha16, ext, assets = hashlib.sha256(raw).hexdigest()[:16], src.suffix.lower(), []
    if ext == ".docx": text, assets = _extract_docx(src, out_dir)
    elif ext in (".html", ".htm"):
        st = _HTMLStripper()
        st.feed(raw.decode("utf-8", "replace"))
        text = re.sub(r"\n{3,}", "\n\n", "".join(st.chunks)).strip()
    elif ext in IMG_EXTS:
        fname = f"{sha16}{ext}"
        (out_dir / fname).write_bytes(raw)
        assets.append({"file": fname, "sha256": sha16})
        text = f"![{src.stem}]({fname})"
    else: text = raw.decode("utf-8", "replace").strip()
    md_txt = f"# {src.stem}\n\n{text}\n"
    md_out = out_dir / "extracted.md"
    md_out.write_text(md_txt, "utf-8")
    manifest = {"source_name": src.name, "source_sha256": sha16, "markdown_file": md_out.name, "assets": assets, **_md_outline(md_txt)}
    (out_dir / "extract-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return manifest

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Extract read-only source file into workbench draft directory")
    ap.add_argument("source", help="Source file path or https URL")
    ap.add_argument("-o", "--out-dir", required=True, help="Workbench output directory")
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir)
    if out_dir.is_symlink(): raise ValueError("输出目录禁止符号链接")
    if args.source.startswith(("http://", "https://")):
        raw = fetch_url_bytes(args.source)
        uext = Path(urllib.parse.urlsplit(args.source).path).suffix.lower()
        out_dir.mkdir(parents=True, exist_ok=True)
        tmp_f = out_dir / f"fetched{uext if uext in REMOTE_EXTS else '.html'}"
        tmp_f.write_bytes(raw)
        res = extract_file(tmp_f, out_dir)
    else: res = extract_file(Path(args.source), out_dir)
    sys.stdout.write(json.dumps({"ok": True, "data": res}, ensure_ascii=False, indent=2) + "\n")
    return 0

if __name__ == "__main__": raise SystemExit(main())
