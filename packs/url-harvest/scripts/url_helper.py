#!/usr/bin/env python3
# gewu-budget: heavy
"""SSRF/DNS-rebinding safe URL downloader, image & document attachment localizer, URL list parser & 4-state content classifier."""
from __future__ import annotations
import argparse, hashlib, ipaddress, json, os, re, socket, ssl, struct, sys, time, urllib.error, urllib.parse, urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

for _d in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3] / "tool-catalog", Path(__file__).resolve().parents[3] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk

_PUBLIC_DNS_CACHE: Dict[str, Tuple[float, List[ipaddress._BaseAddress]]] = {}
MAX_URL_DOWNLOAD_BYTES, MAX_IMG_DOWNLOAD_BYTES, MAX_DOC_ATTACHMENT_BYTES, MIN_IMG_BYTES = 50 * 1024 * 1024, 15 * 1024 * 1024, 30 * 1024 * 1024, 256
DEFAULT_MIN_IMG_PX, DEFAULT_MIN_IMG_BYTES = 120, 2048
_IMG_MIME_MAP = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/webp": ".webp", "image/gif": ".gif", "image/svg+xml": ".svg", "image/bmp": ".bmp"}
_DOC_MIME_MAP = {"application/pdf": ".pdf", "application/msword": ".doc", "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx", "application/vnd.ms-powerpoint": ".ppt", "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx", "application/vnd.ms-excel": ".xls", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx", "text/csv": ".csv", "application/csv": ".csv", "application/rtf": ".rtf", "text/rtf": ".rtf", "application/zip": ".zip", "application/x-zip-compressed": ".zip"}
DOC_ATTACHMENT_EXTS = frozenset({".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".csv", ".rtf", ".zip"})
_MIME_EXT_MAP = {"text/html": ".html", "application/xhtml+xml": ".html", "text/plain": ".txt", "text/markdown": ".txt", "text/x-markdown": ".txt", **_DOC_MIME_MAP, **_IMG_MIME_MAP}
_BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
_MD_IMG_RE, _MD_LINK_PAIR_RE, _BARE_URL_RE = re.compile(r"!\[[^\]]*\]\([^)\s]+\)"), re.compile(r"(?<!!)\[([^\]]*)\]\((https?://[^\s\)]+)\)"), re.compile(r"https?://[^\s<>\"'\)\]]+")
_FORBIDDEN_VOL_SEG_RE = re.compile(r"(?:^|/)(?:00-index|(?:10|20|30|40|50|70|80)-[A-Za-z0-9_-]+|90-system/(?:state|fixtures|assets|decisions|reports|archives|attachments|slices))(?:/|$)")


def _assert_wb_target(out_dir: Path) -> None:
    tool_sdk.assert_writable()
    if _FORBIDDEN_VOL_SEG_RE.search(out_dir.as_posix()):
        raise ValueError("E_DIRECT_VOLUME_WRITE_FORBIDDEN: url-harvest 下载目标仅限临时工作台")


def normalize_web_url(raw_url: str, base_url: str = "") -> str:
    s = str(raw_url or "").strip().strip("<>").replace("\\", "/")
    if not s or s.startswith(("#", "data:", "mailto:", "javascript:", "tel:")): return ""
    if s.startswith(("http://", "https://")): return s
    if base_url:
        joined = urllib.parse.urljoin(base_url, s)
        return joined if joined.startswith(("http://", "https://")) else ""
    return ""


def is_doc_attachment_url(url: str) -> str:
    if not url or not url.startswith(("http://", "https://")): return ""
    sp = urllib.parse.urlsplit(url)
    ext = Path(urllib.parse.unquote(sp.path)).suffix.lower()
    if ext in DOC_ATTACHMENT_EXTS: return ext
    qs = urllib.parse.parse_qs(sp.query)
    for k in ("filename", "file", "name", "download", "attachment", "doc"):
        for v in qs.get(k) or ():
            qext = Path(urllib.parse.unquote(v)).suffix.lower()
            if qext in DOC_ATTACHMENT_EXTS: return qext
    return ""


def classify_downloaded_content(md_text: str, base_url: str = "", min_chars: int = 300, max_links: int = 30) -> Dict[str, Any]:
    norm = re.sub(r"(!?\[[^\]]*\]\(\s*)([^)\s]+)", lambda m: m.group(0) if (not m.group(2) or m.group(2).startswith("#") or (re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", m.group(2)) and not m.group(2).startswith(("http://", "https://")))) else f"{m.group(1)}{urllib.parse.urljoin(base_url, m.group(2).replace(chr(92), '/'))}", md_text or "") if base_url else (md_text or "")
    no_img, snorm, links, seen = _MD_IMG_RE.sub("", norm), base_url.strip().rstrip("/").lower(), [], set()
    for u_raw in [u for _, u in _MD_LINK_PAIR_RE.findall(no_img)] + _BARE_URL_RE.findall(_MD_LINK_PAIR_RE.sub("", no_img)):
        u = u_raw.rstrip(".,;:!?)\"]"); un = u.rstrip("/").lower()
        if u and un != snorm and un not in seen and len(links) < max_links: seen.add(un); links.append(u)
    prose_c = len(re.sub(r"[\s#*`>|\-_]+", "", _BARE_URL_RE.sub("", _MD_LINK_PAIR_RE.sub(lambda m: m.group(1), no_img))))
    non_link_c = len(re.sub(r"[\s#*`>|\-_]+", "", _BARE_URL_RE.sub("", _MD_LINK_PAIR_RE.sub("", no_img))))
    c_lns = [ln.strip() for ln in no_img.splitlines() if ln.strip() and not ln.strip().startswith("#") and not re.fullmatch(r"[|\s:\-]+", ln.strip())]
    l_lns = sum(1 for st in c_lns if (_MD_LINK_PAIR_RE.search(st) or _BARE_URL_RE.search(st)) and len(re.sub(r"[\s\-*+0-9.)>|`]+", "", _BARE_URL_RE.sub("", _MD_LINK_PAIR_RE.sub("", st)))) <= 16)
    is_nav = bool(len(links) >= 4 and ((l_lns / max(1, len(c_lns))) >= 0.45 or non_link_c < max(min_chars, len(links) * 30) or prose_c < len(links) * 40))
    base = {"prose_chars": prose_c, "non_link_prose_chars": non_link_c, "min_chars": min_chars, "link_count": len(links), "extracted_links": links, "is_nav_index": is_nav, "preview": norm.strip()[:800]}
    if is_nav: return {**base, "status": "nav_index", "agent_decision_required": True, "discarded": False, "reason": "检测到目录导航页，暂不入库，交由 Agent 判断是否采集下一级链接"}
    if min_chars > 0 and prose_c < min_chars:
        return {**base, "status": "thin_with_links" if links else "discarded_invalid", "agent_decision_required": bool(links), "discarded": not links, "reason": f"正文不足 {min_chars} 字（实测 {prose_c} 字）" + (f"但含 {len(links)} 条链接，交由 Agent 判断是否下钻" if links else "且无链接，判为无效内容舍弃")}
    return {**base, "status": "ok", "agent_decision_required": False, "discarded": False, "reason": "正文达标且非纯目录导航页，允许入账"}


def parse_url_request(text: str) -> Optional[Tuple[List[str], str, Dict[str, str]]]:
    if text.lstrip("\ufeff").startswith("---"): return None
    urls, global_lines, notes, current, fence = [], [], {}, None, ""
    for line in text.splitlines():
        st = line.strip(); marker = re.match(r"^(`{3,}|~{3,})", st)
        if marker: fence = marker.group(1)[0] if not fence else ("" if marker.group(1)[0] == fence else fence)
        cand = re.sub(r"^(?:[-*+] |\d+[.)] )", "", st); m = re.fullmatch(r"\[[^\]\n]*\]\((https?://[^\s]+)\)", cand)
        val = m.group(1) if m else cand.strip("<>")
        if not fence and not marker and re.fullmatch(r'https?://[^\s<>`"|]+', val):
            parsed = urllib.parse.urlsplit(val)
            if not parsed.hostname or parsed.username or parsed.password: return None
            if val not in urls: urls.append(val); notes[val] = []
            current = val
        else: (global_lines if current is None else notes[current]).append(line)
    return (urls, "\n".join(global_lines).strip(), {u: "\n".join(lns).strip() for u, lns in notes.items()}) if urls else None


def _is_test_fixture_root(root: Path) -> bool:
    try: return (m := root / ".gewu-url-test-root").is_file() and m.read_text("utf-8").strip() == root.name
    except OSError: return False


def _verify_connected_peer_ip(root: Path, response: object) -> None:
    fp = getattr(response, "fp", None); raw = getattr(fp, "raw", None) if fp is not None else None
    sock_obj = next((c for c in (getattr(raw, "_sock", None) if raw is not None else None, getattr(fp, "_sock", None) if fp is not None else None, getattr(response, "_sock", None)) if c is not None and getattr(c, "getpeername", None) is not None), None)
    if sock_obj is None: return
    try: peer = sock_obj.getpeername(); addr = ipaddress.ip_address(peer[0]) if (isinstance(peer, tuple) and peer and isinstance(peer[0], str)) else None
    except Exception: return
    if addr and not ((_is_test_fixture_root(root) and addr.is_loopback) or (addr.version == 4 and addr in ipaddress.ip_network("198.18.0.0/15"))) and not addr.is_global:
        raise ValueError("检测到 DNS 重绑定非公网连接，已阻断")


def _build_ssl_context() -> ssl.SSLContext:
    """Build a strict TLS-verifying SSLContext preferring explicit CA bundle, OS trust store, then certifi."""
    for env_k in ("GEWU_SSL_CERT_FILE", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        ca_v = os.environ.get(env_k, "").strip()
        if ca_v and Path(ca_v).is_file():
            ctx = ssl.create_default_context(cafile=ca_v)
            ctx.check_hostname = True
            ctx.verify_mode = ssl.CERT_REQUIRED
            return ctx
    try:
        import truststore  # type: ignore[import-not-found]
        ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx
    except Exception:
        pass
    try:
        import certifi  # type: ignore[import-not-found]
        ca_p = certifi.where()
        if ca_p and Path(ca_p).is_file():
            ctx = ssl.create_default_context(cafile=ca_p)
            ctx.check_hostname = True
            ctx.verify_mode = ssl.CERT_REQUIRED
            return ctx
    except Exception:
        pass
    ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def _is_ssl_cert_error(exc: BaseException) -> bool:
    cur: Optional[BaseException] = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ssl.SSLCertVerificationError):
            return True
        if "CERTIFICATE_VERIFY_FAILED" in str(cur):
            return True
        nxt = getattr(cur, "reason", None)
        cur = nxt if isinstance(nxt, BaseException) else (cur.__cause__ or cur.__context__)
    return False


def classify_fetch_error(exc: BaseException) -> Dict[str, str]:
    """Classify URL fetch failures into actionable categories without weakening TLS/SSRF checks."""
    msg = str(exc)
    reason_obj = getattr(exc, "reason", None)
    if _is_ssl_cert_error(exc):
        return {
            "error_code": "E_SSL_CERT_VERIFY_FAILED",
            "error_category": "ssl_cert",
            "hint": "环境缺少可信 CA 证书或根证书链校验失败（已保持 TLS 强校验）；可设置 GEWU_SSL_CERT_FILE / SSL_CERT_FILE 指向可信 CA PEM，或改用宿主 web_fetch 获取完整原文落入 M02-workbench/ 再经 fmt_convert 归档入库",
        }
    if isinstance(exc, (ssl.SSLError, ConnectionResetError)) or isinstance(reason_obj, (ssl.SSLError, ConnectionResetError)) or any(tok in msg.lower() for tok in ("eof occurred in violation of protocol", "connection reset", "winerror 10054", "tls", "handshake")):
        return {
            "error_code": "E_TLS_OR_PROXY_RESET",
            "error_category": "tls_or_proxy",
            "hint": "TLS 握手异常或连接被网络代理/防火墙重置（url-harvest 为防 SSRF 默认直连不走未校验代理）；如当前沙箱直连受限，请改用宿主 web_fetch 获取完整原文落入 M02-workbench/ 再经 fmt_convert 归档入库",
        }
    if isinstance(exc, urllib.error.HTTPError):
        return {
            "error_code": f"E_HTTP_{exc.code}",
            "error_category": "http_status",
            "hint": f"目标站点返回 HTTP {exc.code}（可能为反爬/鉴权/404）；如页面公开可读，请改用宿主 web_fetch 获取完整原文或人工下载原件至 G01-dropzone/",
        }
    if isinstance(exc, (socket.gaierror, TimeoutError, socket.timeout)) or isinstance(reason_obj, (socket.gaierror, TimeoutError, socket.timeout)) or "timed out" in msg.lower() or "未解析到地址" in msg:
        return {
            "error_code": "E_TARGET_UNREACHABLE",
            "error_category": "network_unreachable",
            "hint": "目标域名解析失败或连接超时，请核对 URL 可达性或网络连通性",
        }
    if isinstance(exc, ValueError):
        return {
            "error_code": "E_POLICY_OR_FORMAT_REJECTED",
            "error_category": "policy_or_format",
            "hint": "",
        }
    return {
        "error_code": "E_FETCH_FAILED",
        "error_category": "other",
        "hint": "",
    }


def public_dns_addresses(host: str) -> List[ipaddress._BaseAddress]:
    if (cached := _PUBLIC_DNS_CACHE.get(host)) and cached[0] > time.monotonic(): return cached[1]
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req: object, fp: object, code: int, msg: str, headers: object, newurl: str) -> None: raise ValueError("公共DNS核验不接受重定向")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=_build_ssl_context()), NoRedirect())
    addresses: List[ipaddress._BaseAddress] = []; ttl, doh_host = 60, os.environ.get("GEWU_DOH_HOST", "cloudflare-dns.com").strip()
    for kind in ("A", "AAAA"):
        req = urllib.request.Request(f"https://{doh_host}/dns-query?" + urllib.parse.urlencode({"name": host, "type": kind}), headers={"User-Agent": "Mozilla/5.0", "Accept": "application/dns-json"})
        with opener.open(req, timeout=20) as resp: payload = resp.read(1048577)
        if len(payload) > 1048576 or not isinstance(data := json.loads(payload), dict) or data.get("Status") != 0: raise OSError("公共DNS核验失败")
        for ans in (data.get("Answer") or []):
            if isinstance(ans, dict) and ans.get("type") in (1, 28):
                addr = ipaddress.ip_address(str(ans["data"])); addresses.append(addr); ttl = min(ttl, max(0, int(ans.get("TTL", 0))))
    if not addresses or any(not a.is_global for a in addresses): raise ValueError("公共DNS未确认目标为公网地址")
    if ttl: _PUBLIC_DNS_CACHE[host] = (time.monotonic() + ttl, addresses)
    return addresses


def check_url(root: Path, url: str, *, resolve_dns: bool = True) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password: raise ValueError("仅允许不携带凭据的 HTTP(S) URL")
    fixture, synthetic = _is_test_fixture_root(root), False
    try: literal = ipaddress.ip_address(parsed.hostname)
    except ValueError: literal = None
    if literal is not None and not literal.is_global and not (fixture and literal.is_loopback): raise ValueError("禁止访问私网/环回/保留地址")
    if not resolve_dns: return
    if not (results := socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))): raise OSError("目标域名未解析到地址")
    for item in results:
        addr = ipaddress.ip_address(item[4][0])
        if fixture and addr.is_loopback: continue
        if not addr.is_global:
            if literal is None and addr.version == 4 and addr in ipaddress.ip_network("198.18.0.0/15"): synthetic = True
            else: raise ValueError("禁止访问私网/环回/保留地址")
    if synthetic: public_dns_addresses(parsed.hostname)


def _build_safe_opener(root: Path) -> urllib.request.OpenerDirector:
    class SafeRedirect(urllib.request.HTTPRedirectHandler):
        http_error_308 = urllib.request.HTTPRedirectHandler.http_error_302
        def redirect_request(self, req: urllib.request.Request, fp: object, code: int, msg: str, headers: object, newurl: str) -> Optional[urllib.request.Request]:
            check_url(root, newurl); return super().redirect_request(req, fp, 307 if code == 308 else code, msg, headers, newurl)  # type: ignore[arg-type]
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=_build_ssl_context()), SafeRedirect())


def download_url_with_final(root: Path, url: str, wb_stage: Path) -> Tuple[Path, str]:
    _assert_wb_target(wb_stage); check_url(root, url); opener = _build_safe_opener(root)
    req = urllib.request.Request(url, headers={"User-Agent": _BROWSER_UA, "Accept": "text/html,application/xhtml+xml,application/pdf,*/*;q=0.8"}); response = None
    for attempt in range(3):
        try: response = opener.open(req, timeout=30); break
        except urllib.error.HTTPError: raise
        except (OSError, HTTPException) as exc:
            if _is_ssl_cert_error(exc) or attempt == 2: raise
            time.sleep(0.5 * (attempt + 1)); check_url(root, url)
    assert response is not None
    with response:
        final_url = response.geturl(); check_url(root, final_url); _verify_connected_peer_ip(root, response); expected = response.headers.get("Content-Length")
        if expected is not None and (not expected.strip().isdigit() or int(expected) > MAX_URL_DOWNLOAD_BYTES): raise ValueError("HTTP Content-Length 无效或超过上限")
        first = response.read(65536); is_pdf = first.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-"); mime = response.headers.get_content_type()
        suffix = _MIME_EXT_MAP.get(mime) or (Path(response.headers.get_filename() or "").suffix.lower() or Path(urllib.parse.unquote(urllib.parse.urlsplit(final_url).path)).suffix.lower())
        suffix = ".pdf" if is_pdf else (".txt" if suffix in {".md", ".markdown"} else suffix)
        if suffix not in {".html", ".htm", ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".csv", ".txt", ".rtf", ".zip", *_IMG_MIME_MAP.values()}: raise ValueError("下载格式暂无转译支持: " + mime)
        for part in (wb_stage, *wb_stage.parents):
            if part == root: break
            if part.is_symlink(): raise ValueError("下载临时路径不能包含软链")
        wb_stage.mkdir(parents=True, exist_ok=True); wb_file = wb_stage / ("URL-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:20] + suffix)
        if wb_file.is_symlink(): raise ValueError("下载临时文件不能为软链")
        tot = len(first)
        with wb_file.open("wb") as handle:
            handle.write(first)
            while (data := response.read(65536)):
                tot += len(data)
                if tot > MAX_URL_DOWNLOAD_BYTES: handle.close(); wb_file.unlink(missing_ok=True); raise ValueError("下载内容超过最大体积上限")
                handle.write(data)
        if not wb_file.stat().st_size or (expected is not None and wb_file.stat().st_size != int(expected)): raise ValueError("下载内容为空或长度与 HTTP 声明不一致")
        return wb_file, final_url


def download_url(root: Path, url: str, wb_stage: Path) -> Path:
    return download_url_with_final(root, url, wb_stage)[0]


def image_dimensions(b: bytes, ext: str = "") -> Optional[Tuple[int, int]]:
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24: return struct.unpack(">II", b[16:24])
    if b[:6] in (b"GIF87a", b"GIF89a") and len(b) >= 10: return struct.unpack("<HH", b[6:10])
    if b[:2] == b"BM" and len(b) >= 26: w, h = struct.unpack("<ii", b[18:26]); return abs(w), abs(h)
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP" and len(b) >= 30:
        ck = b[12:16]
        if ck == b"VP8 ": w, h = struct.unpack("<HH", b[26:30]); return w & 0x3FFF, h & 0x3FFF
        if ck == b"VP8L": a, c, d, e = b[21:25]; return 1 + (((c & 0x3F) << 8) | a), 1 + (((e & 0xF) << 10) | (d << 2) | ((c & 0xC0) >> 6))
        if ck == b"VP8X": return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
    if b"ftypavif" in b[:32] and (ix := b.find(b"ispe")) != -1 and ix + 16 <= len(b): return struct.unpack(">II", b[ix + 8:ix + 16])
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(b):
            if b[i] != 0xFF: i += 1; continue
            while i < len(b) and b[i] == 0xFF: i += 1
            if i + 2 >= len(b): break
            m, i = b[i], i + 1
            if m in (0xD8, 0xD9) or 0xD0 <= m <= 0xD7: continue
            sl = struct.unpack(">H", b[i:i + 2])[0]
            if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and i + 7 <= len(b): h, w = struct.unpack(">HH", b[i + 3:i + 7]); return w, h
            i += sl
    if ext.lower() == ".svg" or b"<svg" in b[:1024].lower():
        t = b[:4096].decode("utf-8", errors="ignore"); mw, mh, mv = re.search(r'\bwidth\s*=\s*["\']([\d.]+)(?:px)?["\']', t, re.I), re.search(r'\bheight\s*=\s*["\']([\d.]+)(?:px)?["\']', t, re.I), re.search(r'viewBox\s*=\s*["\'][-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)', t, re.I)
        if mw and mh: return int(float(mw.group(1))), int(float(mh.group(1)))
        if mv: return int(float(mv.group(1))), int(float(mv.group(2)))
    return None


def is_small_image(b: bytes, ext: str = "", min_px: int = DEFAULT_MIN_IMG_PX, min_bytes: int = DEFAULT_MIN_IMG_BYTES) -> bool:
    e = ext.lower(); dm = image_dimensions(b, e)
    if min_px > 0 and dm and (dm[0] < min_px or dm[1] < min_px): return True
    return bool(min_bytes > 0 and ((len(b) < min_bytes and "<text" not in b[:8192].decode("utf-8", errors="ignore").lower()) if e == ".svg" else len(b) < min_bytes))


def download_image_asset(root: Path, img_url: str, referer_url: str, wb_out: Path, *, min_px: int = DEFAULT_MIN_IMG_PX, min_bytes: int = DEFAULT_MIN_IMG_BYTES) -> Optional[Dict[str, Any]]:
    _assert_wb_target(wb_out); clean_u = normalize_web_url(img_url, referer_url)
    if not clean_u: return None
    check_url(root, clean_u); opener = _build_safe_opener(root)
    hdrs = {"User-Agent": _BROWSER_UA, "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"}
    if referer_url and (pb := urllib.parse.urlsplit(referer_url)).scheme and pb.netloc: hdrs["Referer"] = f"{pb.scheme}://{pb.netloc}/"
    with opener.open(urllib.request.Request(clean_u, headers=hdrs), timeout=15) as resp:
        check_url(root, resp.geturl()); _verify_connected_peer_ip(root, resp)
        if (mime := resp.headers.get_content_type().lower()).startswith("text/html"): return None
        raw = resp.read(MAX_IMG_DOWNLOAD_BYTES + 1)
    if not raw or len(raw) > MAX_IMG_DOWNLOAD_BYTES: return None
    ext = _IMG_MIME_MAP.get(mime) or Path(urllib.parse.unquote(urllib.parse.urlsplit(clean_u).path)).suffix.lower()
    if ext not in _IMG_MIME_MAP.values(): ext = ".png" if ("wx_fmt=png" in clean_u or raw.startswith(b"\x89PNG")) else (".gif" if raw.startswith(b"GIF8") else (".webp" if b"WEBP" in raw[:16] else (".svg" if b"<svg" in raw[:512].lower() else ".jpg")))
    if ext == ".svg":
        stxt = raw.decode("utf-8", errors="ignore").lower()
        if "<svg" not in stxt or "<script" in stxt: return None
    if len(raw) < MIN_IMG_BYTES or is_small_image(raw, ext, min_px=min_px, min_bytes=min_bytes): return {"skipped_small": True, "url": clean_u}
    sha16 = hashlib.sha256(raw).hexdigest()[:16]; fname = f"{sha16}{ext}"; wb_out.mkdir(parents=True, exist_ok=True); dst = wb_out / fname
    dst.write_bytes(raw); os.chmod(dst, 0o644)
    return {"file": fname, "sha256": sha16, "url": clean_u}


def download_doc_attachment(root: Path, doc_url: str, referer_url: str, wb_out: Path, *, max_bytes: int = MAX_DOC_ATTACHMENT_BYTES) -> Optional[Dict[str, Any]]:
    _assert_wb_target(wb_out); clean_u = normalize_web_url(doc_url, referer_url)
    if not clean_u: return None
    check_url(root, clean_u); opener = _build_safe_opener(root)
    hdrs = {"User-Agent": _BROWSER_UA, "Accept": "application/pdf,application/octet-stream,*/*;q=0.8"}
    if referer_url and (pb := urllib.parse.urlsplit(referer_url)).scheme and pb.netloc: hdrs["Referer"] = f"{pb.scheme}://{pb.netloc}/"
    with opener.open(urllib.request.Request(clean_u, headers=hdrs), timeout=25) as resp:
        final_u = resp.geturl(); check_url(root, final_u); _verify_connected_peer_ip(root, resp)
        mime = resp.headers.get_content_type().lower()
        if mime in ("text/html", "application/xhtml+xml"): return None
        exp = resp.headers.get("Content-Length")
        if exp is not None and (not exp.strip().isdigit() or int(exp) > max_bytes): return None
        chunks: List[bytes] = []; tot = 0
        while (blk := resp.read(65536)):
            tot += len(blk)
            if tot > max_bytes: return None
            chunks.append(blk)
        raw = b"".join(chunks)
        cd_fn = str(resp.headers.get_filename() or "").strip()
    if not raw or raw.lstrip(b"\xef\xbb\xbf \t\r\n")[:15].lower().startswith((b"<!doctype html", b"<html")): return None
    is_pdf = raw.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-")
    url_fn = Path(urllib.parse.unquote(urllib.parse.urlsplit(final_u).path)).name
    ext = ".pdf" if is_pdf else (_DOC_MIME_MAP.get(mime) or Path(cd_fn).suffix.lower() or Path(url_fn).suffix.lower() or is_doc_attachment_url(clean_u))
    if ext not in DOC_ATTACHMENT_EXTS: return None
    raw_stem = Path(cd_fn or url_fn or "attachment").stem
    safe_stem = re.sub(r"-{2,}", "-", re.sub(r"[^A-Za-z0-9\u4e00-\u9fff._-]+", "-", raw_stem)).strip("-.")[:48] or "attachment"
    sha16 = hashlib.sha256(raw).hexdigest()[:16]; fname = f"{safe_stem}-{sha16[:8]}{ext}"
    wb_out.mkdir(parents=True, exist_ok=True); dst = wb_out / fname; dst.write_bytes(raw); os.chmod(dst, 0o644)
    return {"file": fname, "sha256": sha16, "ext": ext, "bytes": len(raw), "url": clean_u}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="SSRF-safe URL downloader, image/doc attachment localizer & nav/300-char classifier")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pc = sub.add_parser("check"); pc.add_argument("url"); pc.add_argument("--no-dns", action="store_true")
    sub.add_parser("parse-list").add_argument("file")
    pk = sub.add_parser("classify"); pk.add_argument("file"); pk.add_argument("--base-url", default=""); pk.add_argument("--min-chars", type=int, default=300)
    pd = sub.add_parser("download"); pd.add_argument("url"); pd.add_argument("-o", "--out-dir", required=True)
    pi = sub.add_parser("download-image"); pi.add_argument("url"); pi.add_argument("-o", "--out-dir", required=True); pi.add_argument("--referer", default=""); pi.add_argument("--min-px", type=int, default=DEFAULT_MIN_IMG_PX); pi.add_argument("--min-bytes", type=int, default=DEFAULT_MIN_IMG_BYTES)
    pa = sub.add_parser("download-attachment"); pa.add_argument("url"); pa.add_argument("-o", "--out-dir", required=True); pa.add_argument("--referer", default="")
    a = ap.parse_args(argv); root = Path.cwd()
    try:
        if a.cmd == "check": check_url(root, a.url, resolve_dns=not bool(a.no_dns)); out: Any = {"ok": True, "url": a.url}
        elif a.cmd == "parse-list": pr = parse_url_request(Path(a.file).read_text("utf-8-sig", errors="replace")); out = {"ok": bool(pr), "urls": pr[0] if pr else []}
        elif a.cmd == "classify": out = {"ok": True, "data": classify_downloaded_content(Path(a.file).read_text("utf-8-sig", errors="replace"), a.base_url, a.min_chars)}
        elif a.cmd == "download-image": res = download_image_asset(root, a.url, a.referer, Path(a.out_dir), min_px=a.min_px, min_bytes=a.min_bytes); out = {"ok": bool(res and res.get("file")), "asset": res}
        elif a.cmd == "download-attachment": res = download_doc_attachment(root, a.url, a.referer, Path(a.out_dir)); out = {"ok": bool(res), "attachment": res}
        else: p = download_url(root, a.url, Path(a.out_dir)); out = {"ok": True, "file": str(p.name), "bytes": p.stat().st_size}
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n"); return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n"); return 2


if __name__ == "__main__": raise SystemExit(main())
