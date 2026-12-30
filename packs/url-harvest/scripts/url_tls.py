#!/usr/bin/env python3
"""Strict TLS CA context builder and fetch error classifier for packs/url-harvest."""
from __future__ import annotations
import argparse
import json
import os
import socket
import ssl
import sys
import urllib.error
from pathlib import Path
from typing import Dict, Optional, Sequence


def build_ssl_context() -> ssl.SSLContext:
    """Build a strict TLS-verifying SSLContext preferring explicit CA, OS trust store, then certifi."""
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


def is_ssl_cert_error(exc: BaseException) -> bool:
    cur: Optional[BaseException] = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(cur):
            return True
        nxt = getattr(cur, "reason", None)
        cur = nxt if isinstance(nxt, BaseException) else (cur.__cause__ or cur.__context__)
    return False


def classify_fetch_error(exc: BaseException) -> Dict[str, str]:
    """Classify URL fetch failures into actionable categories without weakening TLS/SSRF checks."""
    msg = str(exc)
    reason_obj = getattr(exc, "reason", None)
    if is_ssl_cert_error(exc):
        return {
            "error_code": "E_SSL_CERT_VERIFY_FAILED",
            "error_category": "ssl_cert",
            "hint": "环境缺少可信 CA 证书或根证书链校验失败（已保持 TLS 强校验）；可设置 GEWU_SSL_CERT_FILE / SSL_CERT_FILE 指向可信 CA PEM，或改用宿主 web_fetch 获取完整原文落入 M02-workbench/ 再经 fmt_convert 归档入库",
        }
    reset_toks = ("eof occurred in violation of protocol", "connection reset", "winerror 10054", "tls", "handshake")
    if isinstance(exc, (ssl.SSLError, ConnectionResetError)) or isinstance(reason_obj, (ssl.SSLError, ConnectionResetError)) or any(t in msg.lower() for t in reset_toks):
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
        return {"error_code": "E_POLICY_OR_FORMAT_REJECTED", "error_category": "policy_or_format", "hint": ""}
    return {"error_code": "E_FETCH_FAILED", "error_category": "other", "hint": ""}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="TLS CA context and fetch error classifier for url-harvest")
    ap.add_argument("--info", action="store_true")
    ap.parse_args(argv)
    sys.stdout.write(json.dumps({"ok": True, "pack": "url-harvest", "helper": "url_tls"}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
