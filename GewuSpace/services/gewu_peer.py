#!/usr/bin/env python3
"""Gewu Peer Mesh Daemon (:18766), Same-Image Relay Mailbox (--mode=relay :18767) & Peer Bookshelf Search.

Batch 5 (SYS-Track-D, Python 3.9+ stdlib only):
- Peer P2P daemon (:18766):
  * Zero-PKI Ed25519 identity in `<runtime_root>/node-identity/` (0600, invisible to host `gewu-data`)
  * One-time `invite/connect` mutual trust handshake + department `revoked_nodes` roster sync
  * CAS 4MB chunk delta negotiation (`/v1/peer/cas/have` -> upload only missing chunks)
  * Dual-layer hard-isolated private inbox (`<runtime_root>/inbox/pending/<tx_id>/`):
    ZERO bytes enter host `gewu-data` until human clicks Approve in WebOS App 4!
  * Auto-Relay fallback on 1.5s offline timeout + background Relay Pull & ACK-destroy worker
- Same-image Relay mode (`--mode=relay :18767`):
  * Runs on `gewu-os:core` with ZERO access to any business vault; stores signed CAS chunks &
    per-recipient queues (TTL 7 days) and destroys envelopes upon authenticated ACK.
- Read-only cross-volume search (`search_peer_mounts`):
  * Pure-Python BM25 over `<data_root>/_peer-mounts/*/` tagging hits with `peer_source`.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlparse
import zipfile


@contextmanager
def _safe_temp_dir(prefix: str = "gw-", dir: Optional[str] = None) -> Iterator[str]:
    """Windows sandbox ACL-safe temporary directory: cleanup errors never abort callers."""
    tdir = tempfile.mkdtemp(prefix=prefix, dir=dir)
    try:
        yield tdir
    finally:
        try:
            shutil.rmtree(tdir)
        except OSError:
            try:
                if not os.path.islink(tdir):
                    os.chmod(tdir, 0o700)
            except OSError:
                pass
            try:
                for r_dir, dnames, fnames in os.walk(tdir, followlinks=False):
                    for dn in dnames:
                        dp = os.path.join(r_dir, dn)
                        if not os.path.islink(dp):
                            try:
                                os.chmod(dp, 0o700)
                            except OSError:
                                pass
                    for fn in fnames:
                        fp = os.path.join(r_dir, fn)
                        if not os.path.islink(fp):
                            try:
                                os.chmod(fp, 0o600)
                            except OSError:
                                pass
            except OSError:
                pass
            try:
                shutil.rmtree(tdir, ignore_errors=True)
            except OSError:
                pass

PEER_SCHEMA = "gewu.peer/v1"
RELAY_SCHEMA = "gewu.relay/v1"
DEFAULT_PEER_PORT = int(os.environ.get("GEWU_PEER_PORT") or "18766")
DEFAULT_RELAY_PORT = int(os.environ.get("GEWU_RELAY_PORT") or "18767")
RELAY_TTL_DAYS = 7
P2P_PROBE_TIMEOUT_SEC = 1.5
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")
_TICKET_TYPE_MAP = {
    "MSG": "msg_ticket",
    "PROC": "proc_ticket",
    "DEC": "dec_ticket",
    "DLV": "dlv_ticket",
    "msg_ticket": "msg_ticket",
    "proc_ticket": "proc_ticket",
    "dec_ticket": "dec_ticket",
    "dlv_ticket": "dlv_ticket",
}


def _detect_lan_ip() -> str:
    """Detect primary non-loopback IPv4 LAN address without sending network packets."""
    for target in (("192.0.2.1", 80), ("10.255.255.255", 1), ("8.8.8.8", 80)):
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(0.2)
            sock.connect(target)
            ip = str(sock.getsockname()[0] or "").strip()
            if ip and not ip.startswith("127.") and ip != "0.0.0.0":
                return ip
        except OSError:
            pass
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    try:
        _, _, ips = socket.gethostbyname_ex(socket.gethostname())
        for ip in ips:
            s = str(ip or "").strip()
            if s and not s.startswith("127.") and s != "0.0.0.0":
                return s
    except OSError:
        pass
    return "127.0.0.1"


import ipaddress as _ipaddress

_FORBIDDEN_INTERNAL_PEER_PORTS = frozenset({18760, 18765, 18771, 18789})
_MAX_CAS_HAVE_HASHES = 4096
_PEER_TS_MAX_SKEW_SEC = 300


def normalize_peer_endpoint(raw: str, default_port: int = DEFAULT_PEER_PORT) -> str:
    """Normalize IP / IP:port / http://IP:port into canonical http://host:port with SSRF & internal-port guards."""
    s = str(raw or "").strip()
    if not s:
        raise ValueError("E_EMPTY_ENDPOINT: 请输入对方局域网 IP 地址")
    if "://" not in s:
        s = f"http://{s}"
    u = urlparse(s)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError(f"E_INVALID_ENDPOINT: 无效地址 {raw!r}")
    if u.username or u.password or (u.path and u.path != "/") or u.query or u.fragment:
        raise ValueError(f"E_INVALID_ENDPOINT: 节点端点禁止包含认证凭据、子路径或查询参数 {raw!r}")
    try:
        port = int(u.port) if u.port is not None else int(default_port)
    except ValueError as exc:
        raise ValueError(f"E_INVALID_ENDPOINT: 端口非法 {raw!r}") from exc
    if port < 1024 or port > 65535 or port in _FORBIDDEN_INTERNAL_PEER_PORTS:
        raise ValueError(f"E_FORBIDDEN_INTERNAL_PORT: 禁止指向特权端口或格物内部控制面端口 {port}")
    raw_host = u.hostname.strip().lower()
    try:
        ip_obj = _ipaddress.ip_address(raw_host)
        chk_ip = ip_obj.ipv4_mapped if getattr(ip_obj, "ipv4_mapped", None) is not None else ip_obj
        if chk_ip.is_unspecified or chk_ip.is_multicast or chk_ip.is_link_local:
            raise ValueError(f"E_INVALID_ENDPOINT: 禁止使用链路本地、云元数据或未指定保留地址 {raw_host}")
    except ValueError as exc:
        if str(exc).startswith(("E_INVALID_ENDPOINT", "E_FORBIDDEN_INTERNAL_PORT")):
            raise
        if raw_host in ("metadata.google.internal", "instance-data"):
            raise ValueError(f"E_INVALID_ENDPOINT: 禁止访问云元数据主机 {raw_host}") from exc
    host = raw_host
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{u.scheme}://{host}:{port}"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_ts_fresh(ts_str: str, max_skew_sec: int = _PEER_TS_MAX_SKEW_SEC) -> bool:
    raw_t = str(ts_str or "").strip()
    if not raw_t:
        return False
    try:
        dt = datetime.fromisoformat(raw_t.replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        return False
    return abs((_utc_now() - dt.astimezone(timezone.utc)).total_seconds()) <= float(max_skew_sec)


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def _load_sibling(cache_name: str, filename: str) -> Any:
    if cache_name in sys.modules:
        return sys.modules[cache_name]
    here = Path(__file__).resolve().parent
    ws_r = here.parents[1]
    cands = (
        here / filename,
        ws_r / "GewuSpace/services" / filename,
        ws_r / "GewuSpace/tools" / filename,
        ws_r / "GewuWeb" / filename,
    )
    p = next((c for c in cands if c.is_file() and not c.is_symlink()), None)
    if p is None:
        return None
    sp = importlib.util.spec_from_file_location(cache_name, str(p))
    if sp is None or sp.loader is None:
        return None
    mod = importlib.util.module_from_spec(sp)
    sys.modules[cache_name] = mod
    sp.loader.exec_module(mod)
    return mod


def _atomic_write_json(path: Path, obj: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".peer-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
            fp.flush()
            os.fsync(fp.fileno())
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _http_call(
    base_url: str,
    method: str,
    path: str,
    *,
    body: Optional[bytes] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 10.0,
) -> Tuple[int, Dict[str, str], bytes]:
    u = urlparse(base_url if "://" in base_url else f"http://{base_url}")
    host = u.hostname or "127.0.0.1"
    port = u.port or (443 if u.scheme == "https" else 80)
    conn_cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=timeout)
    try:
        hdrs = dict(headers or {})
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Pure-Python Read-Only Cross-Volume Search over `_peer-mounts/*/`
# ---------------------------------------------------------------------------

def _tokenize_bm25(text: str) -> List[str]:
    low = text.lower()
    raw = _TOKEN_RE.findall(low)
    out: List[str] = []
    cjk_buf: List[str] = []
    for tok in raw:
        if len(tok) == 1 and "\u4e00" <= tok <= "\u9fff":
            cjk_buf.append(tok)
            out.append(tok)
        else:
            if len(cjk_buf) >= 2:
                for i in range(len(cjk_buf) - 1):
                    out.append(cjk_buf[i] + cjk_buf[i + 1])
            cjk_buf = []
            if len(tok) >= 2 or tok.isdigit():
                out.append(tok)
    if len(cjk_buf) >= 2:
        for i in range(len(cjk_buf) - 1):
            out.append(cjk_buf[i] + cjk_buf[i + 1])
    return out


_MAX_PEER_SEARCH_FILES = 2000
_MAX_PEER_SEARCH_FILE_BYTES = 256 * 1024


def search_peer_mounts(data_root: Path, query: str, *, top_k: int = 10) -> Dict[str, Any]:
    """Pure read-only BM25 search across `<data_root>/_peer-mounts/*/` (zero writes, ro-safe)."""
    q_terms = list(dict.fromkeys(_tokenize_bm25(query)))
    mounts_root = data_root.resolve() / "_peer-mounts"
    if not q_terms or not mounts_root.is_dir() or _is_link(mounts_root):
        return {"schema": "gewu.peer-search/v1", "ok": True, "query": query, "count": 0, "hits": []}

    docs: List[Dict[str, Any]] = []
    df: Dict[str, int] = {}
    scanned_files = 0
    for mdir in sorted(mounts_root.iterdir()):
        if scanned_files >= _MAX_PEER_SEARCH_FILES:
            break
        if not mdir.is_dir() or _is_link(mdir) or mdir.name.startswith("."):
            continue
        peer_source = mdir.name
        origin: Dict[str, Any] = {}
        orig_p = mdir / "_PEER_ORIGIN.json"
        if orig_p.is_file() and not _is_link(orig_p):
            try:
                origin = json.loads(orig_p.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                origin = {}

        for cur, dnames, fnames in os.walk(mdir, topdown=True, followlinks=False):
            if scanned_files >= _MAX_PEER_SEARCH_FILES:
                break
            cp = Path(cur)
            dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and not _is_link(cp / dn)]
            for fn in sorted(fnames):
                if scanned_files >= _MAX_PEER_SEARCH_FILES:
                    break
                if not fn.endswith(".md"):
                    continue
                fp = cp / fn
                if _is_link(fp) or not fp.is_file():
                    continue
                scanned_files += 1
                try:
                    with fp.open("rb") as fobj:
                        raw_b = fobj.read(_MAX_PEER_SEARCH_FILE_BYTES)
                    text = raw_b.decode("utf-8-sig", errors="replace")
                except OSError:
                    continue
                rel = fp.relative_to(mdir).as_posix()
                title = fn[:-3]
                for ln in text.splitlines()[:30]:
                    if ln.startswith("# "):
                        title = ln[2:].strip()
                        break
                    if ln.lower().startswith("title:"):
                        t_v = ln.split(":", 1)[1].strip().strip('"').strip("'")
                        if t_v:
                            title = t_v
                            break
                toks = _tokenize_bm25(title + "\n" + text)
                tf: Dict[str, int] = {}
                for t in toks:
                    tf[t] = tf.get(t, 0) + 1
                for t in tf:
                    df[t] = df.get(t, 0) + 1
                docs.append({
                    "peer_source": peer_source,
                    "sender_alias": str(origin.get("sender_alias") or peer_source.split("__", 1)[0]),
                    "topic": str(origin.get("topic") or (peer_source.split("__", 1)[1] if "__" in peer_source else "")),
                    "rel": rel,
                    "vault_rel": f"_peer-mounts/{peer_source}/{rel}",
                    "title": title,
                    "text": text,
                    "tf": tf,
                    "dl": max(1, len(toks)),
                })

    if not docs:
        return {"schema": "gewu.peer-search/v1", "ok": True, "query": query, "count": 0, "hits": []}

    n_docs = len(docs)
    avgdl = sum(d["dl"] for d in docs) / float(n_docs)
    k1, b = 1.5, 0.75
    scored: List[Tuple[float, Dict[str, Any]]] = []
    for d in docs:
        sc = 0.0
        for t in q_terms:
            f = d["tf"].get(t, 0)
            if f <= 0:
                continue
            idf = math.log(1.0 + (n_docs - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))
            sc += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * d["dl"] / avgdl))
        if sc > 0.0:
            scored.append((sc, d))

    scored.sort(key=lambda x: (-x[0], x[1]["vault_rel"]))
    hits: List[Dict[str, Any]] = []
    max_sc = scored[0][0] if scored else 1.0
    for sc, d in scored[: max(1, int(top_k))]:
        # Extract best matching line window
        lines = d["text"].splitlines()
        best_i = 0
        q_low = query.lower()
        for idx, ln in enumerate(lines):
            if q_low in ln.lower() or any(t in ln.lower() for t in q_terms):
                best_i = idx
                break
        passage = "\n".join(lines[max(0, best_i - 1) : min(len(lines), best_i + 5)])[:420]
        hits.append({
            "id": f"PEER:{d['peer_source']}:{Path(d['rel']).stem}",
            "doc_type": "peer_ref",
            "zone": "peer-mount",
            "peer_source": d["peer_source"],
            "sender_alias": d["sender_alias"],
            "topic": d["topic"],
            "status": "readonly_mount",
            "vault_rel": d["vault_rel"],
            "title": d["title"],
            "score": round(sc / max_sc, 4),
            "bm25_score": round(sc, 4),
            "passage": passage,
        })

    return {"schema": "gewu.peer-search/v1", "ok": True, "query": query, "count": len(hits), "hits": hits}


# ---------------------------------------------------------------------------
# Peer Manager (state + CAS delta transfer + Relay fallback + dual-layer inbox)
# ---------------------------------------------------------------------------

class PeerManager:
    """Manages node identity, trusted roster, staged drafts, private inbox & Relay queue sync."""

    def __init__(
        self,
        ws_root: Path,
        data_root: Path,
        overlay_root: Path,
        runtime_root: Path,
        *,
        peer_port: int = DEFAULT_PEER_PORT,
        advertise_url: str = "",
        relay_url: str = "",
        on_event: Optional[Callable[[str, Mapping[str, Any]], None]] = None,
        ticket_runner: Optional[Callable[[List[str]], Tuple[int, Dict[str, Any]]]] = None,
        on_ticket_auto_wake: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.ws_root = ws_root.resolve()
        self.data_root = data_root.resolve()
        self.overlay_root = overlay_root.resolve()
        self.runtime_root = runtime_root.resolve()
        self.peer_port = int(peer_port)
        self.lan_ip = _detect_lan_ip()
        self._explicit_advertise_url = str(advertise_url or "").strip() or str(os.environ.get("GEWU_PEER_ADVERTISE_URL") or "").strip()
        self.advertise_url = self._explicit_advertise_url or f"http://{self.lan_ip}:{self.peer_port}"
        self.default_relay_url = str(relay_url or os.environ.get("GEWU_RELAY_URL") or "").strip()
        self.on_event = on_event
        self.ticket_runner = ticket_runner
        self.on_ticket_auto_wake = on_ticket_auto_wake
        self._lock = threading.RLock()
        self._http_server: Optional[_PeerHTTPServer] = None
        self._http_thread: Optional[threading.Thread] = None
        self.listening = False
        self.listen_host = ""
        self.listen_error = ""

        self.codec = _load_sibling("gewu_peer_codec", "capsule_codec.py")
        if self.codec is None:
            raise RuntimeError("E_CODEC_MISSING: capsule_codec.py not found")
        self.pack_mod = _load_sibling("gewu_peer_pack", "pack_registry.py")
        self.daemon_mod = _load_sibling("gewu_peer_daemon", "gewu_daemon.py")

        self.identity = self.codec.ensure_node_identity(self.runtime_root)
        self.chunks = self.codec.CASChunkStore(self.runtime_root / "cas/chunks")
        self.peer_dir = self.runtime_root / "peer"
        self.inbox_dir = self.runtime_root / "inbox/pending"
        self.conv_dir = self.peer_dir / "conversations"
        self.peer_dir.mkdir(parents=True, exist_ok=True)
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.conv_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.share_inbox_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        self.config_path = self.peer_dir / "config.json"
        self.roster_path = self.peer_dir / "roster.json"
        self.invites_path = self.peer_dir / "invites.json"
        self.staged_path = self.peer_dir / "staged.json"
        self.shares_path = self.peer_dir / "shared-tasks.json"
        self.friend_req_path = self.peer_dir / "friend-requests.json"
        self.remote_tickets_path = self.peer_dir / "remote-tickets.json"
        self.nas_dir = Path(os.environ.get("GEWU_NAS_SHARE_DIR") or (self.data_root / "_nas-shared")).resolve()

        # Respect persisted listen_port unless explicitly overridden by env GEWU_PEER_PORT
        self.configured_port = int(self.peer_port)
        if not str(os.environ.get("GEWU_PEER_PORT") or "").strip():
            cfg = self._load_config()
            saved_port = int(cfg.get("listen_port") or 0)
            if 1024 <= saved_port <= 65535:
                self.peer_port = saved_port
                self.configured_port = saved_port
                if not self._explicit_advertise_url:
                    self.advertise_url = f"http://{self.lan_ip}:{self.peer_port}"

        # Ensure initial roster with relay_url
        with self._lock:
            r = self._load_roster()
            if self.default_relay_url and not r.get("relay_url"):
                r["relay_url"] = self.default_relay_url
                self._save_roster(r)

    def _load_config(self) -> Dict[str, Any]:
        if self.config_path.is_file() and not _is_link(self.config_path):
            try:
                obj = json.loads(self.config_path.read_text("utf-8"))
                if isinstance(obj, dict):
                    return obj
            except (OSError, json.JSONDecodeError):
                pass
        return {}

    def _save_config(self, obj: Mapping[str, Any]) -> None:
        _atomic_write_json(self.config_path, dict(obj), mode=0o600)

    def set_listen_port(self, port: int, *, restart: bool = True) -> Dict[str, Any]:
        """Persist preferred LAN listen port (1024-65535) and hot-rebind embedded Peer server."""
        try:
            new_port = int(port)
        except (TypeError, ValueError):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_PORT", "message": "端口须为 1024–65535 之间的整数"}
        if not (1024 <= new_port <= 65535):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_PORT", "message": "监听端口须在 1024–65535 之间"}

        with self._lock:
            old_port = self.peer_port
            old_host = self.listen_host or "0.0.0.0"
            was_listening = bool(self.listening and self._http_server is not None)

            if was_listening and restart and new_port != old_port:
                # Try binding new server FIRST before tearing down old one to avoid downtime on port conflict
                try:
                    new_srv = _PeerHTTPServer((old_host, new_port), self)
                except OSError as exc:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PORT_IN_USE", "message": f"端口 {new_port} 已被占用或无权限绑定：{exc}"}
                old_srv = self._http_server
                self._http_server = new_srv
                self.peer_port = int(new_srv.server_address[1])
                self.configured_port = self.peer_port
                self.lan_ip = _detect_lan_ip()
                if not self._explicit_advertise_url:
                    self.advertise_url = f"http://{self.lan_ip}:{self.peer_port}"
                self.listening = True
                self.listen_error = ""
                t = threading.Thread(target=new_srv.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True, name=f"gewu-peer-{self.peer_port}")
                t.start()
                self._http_thread = t
                if old_srv is not None:
                    threading.Thread(target=lambda s=old_srv: (s.shutdown(), s.server_close()), daemon=True).start()
            elif not was_listening and restart:
                self.peer_port = new_port
                self.configured_port = new_port
                res_s = self.start_server(host=old_host, port=new_port)
                if not res_s.get("ok"):
                    self.peer_port = old_port
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PORT_IN_USE", "message": f"端口 {new_port} 绑定失败：{res_s.get('message', '')}"}
            else:
                self.peer_port = new_port
                self.configured_port = new_port
                if not self._explicit_advertise_url:
                    self.advertise_url = f"http://{self.lan_ip}:{self.peer_port}"

            cfg = self._load_config()
            cfg["listen_port"] = self.peer_port
            cfg["updated_at"] = _utc_iso()
            self._save_config(cfg)

        self._emit("peer.profile_updated", {"node_id": self.identity["node_id"], "port": self.peer_port, "endpoint": self.advertise_url})
        return {"schema": PEER_SCHEMA, "ok": True, "self": self.public_info()}

    def start_server(self, host: str = "0.0.0.0", port: Optional[int] = None) -> Dict[str, Any]:
        """Start embedded LAN Peer HTTP listener (:18766 by default, auto-fallback +1..+15 on EADDRINUSE)."""
        with self._lock:
            if self._http_server is not None and self.listening:
                return {"ok": True, "already_running": True, "port": self.peer_port, "endpoint": self.advertise_url}
            base_port = int(port if port is not None else self.peer_port)
            explicit_port = bool(port is not None or str(os.environ.get("GEWU_PEER_PORT") or "").strip())
            candidates = [base_port] if explicit_port else [base_port + offset for offset in range(16)]
            last_err = ""
            srv = None
            bound_port = base_port
            for cand in candidates:
                try:
                    srv = _PeerHTTPServer((host, cand), self)
                    bound_port = int(srv.server_address[1])
                    break
                except OSError as exc:
                    last_err = str(exc)
                    srv = None
            if srv is None:
                self.listening = False
                self.listen_error = last_err or "bind failed"
                return {"ok": False, "error_code": "E_PEER_BIND_FAILED", "message": self.listen_error}
            self._http_server = srv
            self.peer_port = bound_port
            self.listen_host = host
            self.lan_ip = _detect_lan_ip()
            if not self._explicit_advertise_url:
                self.advertise_url = f"http://{self.lan_ip}:{self.peer_port}"
            self.listening = True
            self.listen_error = ""
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True, name=f"gewu-peer-{bound_port}")
            t.start()
            self._http_thread = t
            return {"ok": True, "host": host, "port": bound_port, "lan_ip": self.lan_ip, "endpoint": self.advertise_url}

    def stop_server(self) -> None:
        with self._lock:
            srv = self._http_server
            self._http_server = None
            self.listening = False
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass

    def set_self_alias(self, alias: str) -> Dict[str, Any]:
        cleaned = str(alias or "").strip()[:48]
        if not cleaned:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_ALIAS", "message": "昵称不能为空"}
        with self._lock:
            self.identity = self.codec.ensure_node_identity(self.runtime_root, alias=cleaned)
        self._emit("peer.profile_updated", {"node_id": self.identity["node_id"], "alias": cleaned})
        return {"schema": PEER_SCHEMA, "ok": True, "self": self.public_info()}

    def _emit(self, evt_type: str, data: Mapping[str, Any]) -> None:
        if self.on_event is not None:
            try:
                self.on_event(evt_type, data)
            except Exception:  # noqa: BLE001
                pass

    def _load_roster(self) -> Dict[str, Any]:
        if self.roster_path.is_file() and not _is_link(self.roster_path):
            try:
                obj = json.loads(self.roster_path.read_text("utf-8"))
                if isinstance(obj, dict):
                    obj.setdefault("peers", {})
                    obj.setdefault("revoked_nodes", [])
                    obj.setdefault("relay_url", self.default_relay_url)
                    return obj
            except (OSError, json.JSONDecodeError):
                pass
        return {"schema": "gewu.peer-roster/v1", "peers": {}, "revoked_nodes": [], "relay_url": self.default_relay_url}

    def _save_roster(self, obj: Mapping[str, Any]) -> None:
        _atomic_write_json(self.roster_path, dict(obj), mode=0o600)

    def _load_invites(self) -> Dict[str, Any]:
        if self.invites_path.is_file() and not _is_link(self.invites_path):
            try:
                obj = json.loads(self.invites_path.read_text("utf-8"))
                if isinstance(obj, dict):
                    return obj
            except (OSError, json.JSONDecodeError):
                pass
        return {}

    def _save_invites(self, obj: Mapping[str, Any]) -> None:
        now_dt = _utc_now()
        pruned: Dict[str, Any] = {}
        for tok, rec in obj.items():
            if not isinstance(rec, Mapping) or rec.get("used"):
                continue
            try:
                exp_dt = datetime.fromisoformat(str(rec.get("expires_at") or "").replace("Z", "+00:00"))
                if exp_dt > now_dt:
                    pruned[str(tok)] = dict(rec)
            except ValueError:
                continue
        if len(pruned) > 100:
            keep = sorted(pruned.items(), key=lambda kv: str(kv[1].get("expires_at") or ""), reverse=True)[:100]
            pruned = dict(keep)
        _atomic_write_json(self.invites_path, pruned, mode=0o600)

    def _load_staged(self) -> List[Dict[str, Any]]:
        if self.staged_path.is_file() and not _is_link(self.staged_path):
            try:
                obj = json.loads(self.staged_path.read_text("utf-8"))
                if isinstance(obj, list):
                    return obj
            except (OSError, json.JSONDecodeError):
                pass
        return []

    def _save_staged(self, items: Sequence[Mapping[str, Any]]) -> None:
        _atomic_write_json(self.staged_path, [dict(x) for x in items], mode=0o600)

    def public_info(self) -> Dict[str, Any]:
        return {
            "schema": PEER_SCHEMA,
            "ok": True,
            "node_id": self.identity["node_id"],
            "alias": self.identity["alias"],
            "public_key_pem": self.identity["public_key_pem"],
            "endpoint": self.advertise_url,
            "lan_ip": self.lan_ip,
            "port": self.peer_port,
            "configured_port": getattr(self, "configured_port", self.peer_port),
            "listening": self.listening,
            "listen_error": self.listen_error,
            "status": "online",
            "ts": _utc_iso(),
        }

    # --- Friend Requests (LAN IP Add Friend + Mutual Consent) ---

    def _load_friend_requests(self) -> Dict[str, Dict[str, Any]]:
        if self.friend_req_path.is_file() and not _is_link(self.friend_req_path):
            try:
                obj = json.loads(self.friend_req_path.read_text("utf-8"))
                if isinstance(obj, dict):
                    obj.setdefault("incoming", {})
                    obj.setdefault("outgoing", {})
                    return obj
            except (OSError, json.JSONDecodeError):
                pass
        return {"incoming": {}, "outgoing": {}}

    def _save_friend_requests(self, obj: Mapping[str, Any]) -> None:
        _atomic_write_json(self.friend_req_path, dict(obj), mode=0o600)

    def send_friend_request(self, endpoint_or_ip: str, greeting: str = "") -> Dict[str, Any]:
        """Add friend by LAN IP: fetch peer identity, verify fingerprint, and send signed friend request."""
        try:
            ep = normalize_peer_endpoint(endpoint_or_ip, default_port=DEFAULT_PEER_PORT)
        except ValueError as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_ENDPOINT", "message": str(exc)}

        try:
            st_i, _, raw_i = _http_call(ep, "GET", "/v1/peer/info", timeout=4.0)
            info = json.loads(raw_i.decode("utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_UNREACHABLE", "message": f"无法连接 {ep}：{exc}"}

        if st_i != 200 or not info.get("ok"):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_INFO_FAILED", "message": f"对方节点响应异常（HTTP {st_i}）"}

        remote_nid = str(info.get("node_id") or "").strip()
        remote_pub = str(info.get("public_key_pem") or "").strip() + "\n"
        remote_alias = str(info.get("alias") or remote_nid).strip()
        if not remote_nid or remote_nid != "nd-" + hashlib.sha256(remote_pub.encode("utf-8")).hexdigest()[:16]:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_NODE_ID_KEY_MISMATCH", "message": "对方节点身份公钥指纹校验失败"}
        if remote_nid == self.identity["node_id"]:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_SELF_FRIEND_FORBIDDEN", "message": "不能添加本机为好友"}

        ts = _utc_iso()
        sig = self.codec.sign_bytes(
            Path(str(self.identity["private_key_path"])),
            f"friend_req:{self.identity['node_id']}:{remote_nid}:{ts}".encode("utf-8"),
        )
        payload = {
            "from_node_id": self.identity["node_id"],
            "from_alias": self.identity["alias"],
            "from_public_key_pem": self.identity["public_key_pem"].strip(),
            "from_endpoint": self.advertise_url,
            "greeting": str(greeting or "").strip()[:200],
            "ts": ts,
            "sig": sig,
        }
        try:
            st_r, _, raw_r = _http_call(
                ep, "POST", "/v1/peer/friend-request",
                body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=5.0,
            )
            resp = json.loads(raw_r.decode("utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_UNREACHABLE", "message": str(exc)}

        if st_r != 200 or not resp.get("ok"):
            return {"schema": PEER_SCHEMA, "ok": False, "http_status": st_r, **resp}

        # Mutual request or already paired -> immediately add to trusted roster
        if str(resp.get("status") or "") == "paired":
            with self._lock:
                roster = self._load_roster()
                prev = roster["peers"].get(remote_nid) if isinstance(roster["peers"].get(remote_nid), Mapping) else {}
                roster["peers"][remote_nid] = {
                    "node_id": remote_nid,
                    "alias": str(resp.get("alias") or remote_alias),
                    "public_key_pem": remote_pub,
                    "endpoint": ep,
                    "paired_at": str(prev.get("paired_at") or _utc_iso()),
                    "auto_wake_agent": bool(prev.get("auto_wake_agent", False)),
                }
                self._save_roster(roster)
                reqs = self._load_friend_requests()
                reqs["incoming"].pop(remote_nid, None)
                reqs["outgoing"].pop(remote_nid, None)
                self._save_friend_requests(reqs)
            self._emit("peer.paired", {"node_id": remote_nid, "alias": remote_alias})
            return {"schema": PEER_SCHEMA, "ok": True, "status": "paired", "peer": roster["peers"][remote_nid]}

        with self._lock:
            reqs = self._load_friend_requests()
            reqs["outgoing"][remote_nid] = {
                "node_id": remote_nid,
                "alias": remote_alias,
                "public_key_pem": remote_pub,
                "endpoint": ep,
                "greeting": str(greeting or "").strip()[:200],
                "sent_at": ts,
            }
            self._save_friend_requests(reqs)
        self._emit("peer.friend_request_sent", {"node_id": remote_nid, "alias": remote_alias, "endpoint": ep})
        return {"schema": PEER_SCHEMA, "ok": True, "status": "pending", "target_node_id": remote_nid, "target_alias": remote_alias, "endpoint": ep}

    def receive_friend_request(self, payload: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        from_nid = str(payload.get("from_node_id") or "").strip()
        from_alias = str(payload.get("from_alias") or from_nid).strip()[:64]
        from_pub_raw = str(payload.get("from_public_key_pem") or "").strip()
        from_ep_raw = str(payload.get("from_endpoint") or "").strip()
        greeting = str(payload.get("greeting") or "").strip()[:200]
        ts = str(payload.get("ts") or "").strip()
        sig = str(payload.get("sig") or "").strip()
        if not from_nid or not from_pub_raw or not from_ep_raw or not ts or not sig:
            return 400, {"ok": False, "error_code": "E_INVALID_FRIEND_REQUEST", "message": "缺少好友申请必需字段"}
        if not _check_ts_fresh(ts):
            return 403, {"ok": False, "error_code": "E_TIMESTAMP_EXPIRED", "message": "好友申请时间戳已过期或时钟偏移过大"}
        from_pub = from_pub_raw + "\n"
        if from_nid != "nd-" + hashlib.sha256(from_pub.encode("utf-8")).hexdigest()[:16]:
            return 403, {"ok": False, "error_code": "E_NODE_ID_KEY_MISMATCH", "message": "节点 ID 与公钥不匹配"}
        if not self.codec.verify_bytes(from_pub, f"friend_req:{from_nid}:{self.identity['node_id']}:{ts}".encode("utf-8"), sig):
            return 403, {"ok": False, "error_code": "E_BAD_SIGNATURE", "message": "好友申请签名校验失败"}
        try:
            from_ep = normalize_peer_endpoint(from_ep_raw)
        except ValueError as exc:
            return 400, {"ok": False, "error_code": "E_INVALID_ENDPOINT", "message": str(exc)}

        with self._lock:
            roster = self._load_roster()
            if from_nid in (roster.get("revoked_nodes") or []):
                return 403, {"ok": False, "error_code": "E_PEER_REVOKED", "message": "对方节点已被移除/拉黑"}
            reqs = self._load_friend_requests()
            already_peer = from_nid in (roster.get("peers") or {})
            mutual_out = from_nid in (reqs.get("outgoing") or {})
            if already_peer or mutual_out:
                prev = roster["peers"].get(from_nid) if already_peer else {}
                roster["peers"][from_nid] = {
                    "node_id": from_nid,
                    "alias": from_alias,
                    "public_key_pem": from_pub,
                    "endpoint": from_ep,
                    "paired_at": str(prev.get("paired_at") or _utc_iso()),
                    "auto_wake_agent": bool(prev.get("auto_wake_agent", False)),
                }
                self._save_roster(roster)
                reqs["outgoing"].pop(from_nid, None)
                reqs["incoming"].pop(from_nid, None)
                self._save_friend_requests(reqs)
                self._emit("peer.paired", {"node_id": from_nid, "alias": from_alias})
                return 200, {
                    "schema": PEER_SCHEMA,
                    "ok": True,
                    "status": "paired",
                    "node_id": self.identity["node_id"],
                    "alias": self.identity["alias"],
                    "public_key_pem": self.identity["public_key_pem"],
                    "endpoint": self.advertise_url,
                }

            reqs["incoming"][from_nid] = {
                "node_id": from_nid,
                "alias": from_alias,
                "public_key_pem": from_pub,
                "endpoint": from_ep,
                "greeting": greeting,
                "received_at": _utc_iso(),
            }
            self._save_friend_requests(reqs)
        self._emit("peer.friend_request", {"node_id": from_nid, "alias": from_alias, "endpoint": from_ep, "greeting": greeting})
        return 200, {"schema": PEER_SCHEMA, "ok": True, "status": "pending"}

    def accept_friend_request(self, requester_node_id: str) -> Dict[str, Any]:
        nid = str(requester_node_id or "").strip()
        with self._lock:
            reqs = self._load_friend_requests()
            rec = (reqs.get("incoming") or {}).get(nid)
            if not isinstance(rec, Mapping):
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_FRIEND_REQUEST_NOT_FOUND", "message": "未找到该好友申请"}
            rec_copy = dict(rec)
            roster = self._load_roster()
            # Also remove from revoked list if previously revoked
            roster["revoked_nodes"] = [x for x in (roster.get("revoked_nodes") or []) if x != nid]
            roster["peers"][nid] = {
                "node_id": nid,
                "alias": str(rec_copy.get("alias") or nid),
                "public_key_pem": str(rec_copy.get("public_key_pem") or ""),
                "endpoint": str(rec_copy.get("endpoint") or ""),
                "paired_at": _utc_iso(),
                "auto_wake_agent": False,
            }
            self._save_roster(roster)
            reqs["incoming"].pop(nid, None)
            self._save_friend_requests(reqs)

        # Notify requester so their side also adds us automatically
        ts = _utc_iso()
        sig = self.codec.sign_bytes(
            Path(str(self.identity["private_key_path"])),
            f"friend_acc:{self.identity['node_id']}:{nid}:{ts}".encode("utf-8"),
        )
        cb_ok = False
        try:
            st, _, raw = _http_call(
                str(rec_copy["endpoint"]),
                "POST",
                "/v1/peer/friend-accept",
                body=json.dumps({
                    "from_node_id": self.identity["node_id"],
                    "from_alias": self.identity["alias"],
                    "from_public_key_pem": self.identity["public_key_pem"].strip(),
                    "from_endpoint": self.advertise_url,
                    "ts": ts,
                    "sig": sig,
                }, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=4.0,
            )
            cb_ok = st == 200 and bool(json.loads(raw.decode("utf-8", errors="replace")).get("ok"))
        except (OSError, json.JSONDecodeError):
            cb_ok = False

        self._emit("peer.paired", {"node_id": nid, "alias": rec_copy.get("alias")})
        return {"schema": PEER_SCHEMA, "ok": True, "action": "friend_accepted", "peer": roster["peers"][nid], "peer_notified": cb_ok}

    def receive_friend_accept(self, payload: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        from_nid = str(payload.get("from_node_id") or "").strip()
        from_alias = str(payload.get("from_alias") or from_nid).strip()[:64]
        from_pub_raw = str(payload.get("from_public_key_pem") or "").strip()
        from_ep_raw = str(payload.get("from_endpoint") or "").strip()
        ts = str(payload.get("ts") or "").strip()
        sig = str(payload.get("sig") or "").strip()
        if not from_nid or not from_pub_raw or not from_ep_raw or not ts or not sig:
            return 400, {"ok": False, "error_code": "E_INVALID_FRIEND_ACCEPT"}
        if not _check_ts_fresh(ts):
            return 403, {"ok": False, "error_code": "E_TIMESTAMP_EXPIRED", "message": "好友确认时间戳已过期或时钟偏移过大"}
        from_pub = from_pub_raw + "\n"
        if from_nid != "nd-" + hashlib.sha256(from_pub.encode("utf-8")).hexdigest()[:16]:
            return 403, {"ok": False, "error_code": "E_NODE_ID_KEY_MISMATCH"}
        if not self.codec.verify_bytes(from_pub, f"friend_acc:{from_nid}:{self.identity['node_id']}:{ts}".encode("utf-8"), sig):
            return 403, {"ok": False, "error_code": "E_BAD_SIGNATURE"}
        try:
            from_ep = normalize_peer_endpoint(from_ep_raw)
        except ValueError as exc:
            return 400, {"ok": False, "error_code": "E_INVALID_ENDPOINT", "message": str(exc)}

        with self._lock:
            reqs = self._load_friend_requests()
            roster = self._load_roster()
            if from_nid not in (reqs.get("outgoing") or {}) and from_nid not in (roster.get("peers") or {}):
                return 403, {"ok": False, "error_code": "E_UNEXPECTED_FRIEND_ACCEPT", "message": "未找到对应的发出申请"}
            prev = roster["peers"].get(from_nid) if isinstance(roster["peers"].get(from_nid), Mapping) else {}
            roster["peers"][from_nid] = {
                "node_id": from_nid,
                "alias": from_alias,
                "public_key_pem": from_pub,
                "endpoint": from_ep,
                "paired_at": str(prev.get("paired_at") or _utc_iso()),
                "auto_wake_agent": bool(prev.get("auto_wake_agent", False)),
            }
            self._save_roster(roster)
            reqs["outgoing"].pop(from_nid, None)
            reqs["incoming"].pop(from_nid, None)
            self._save_friend_requests(reqs)
        self._emit("peer.paired", {"node_id": from_nid, "alias": from_alias})
        return 200, {"schema": PEER_SCHEMA, "ok": True, "status": "paired"}

    def reject_friend_request(self, requester_node_id: str) -> Dict[str, Any]:
        nid = str(requester_node_id or "").strip()
        with self._lock:
            reqs = self._load_friend_requests()
            existed = reqs["incoming"].pop(nid, None) is not None
            self._save_friend_requests(reqs)
        self._emit("peer.friend_request_updated", {"node_id": nid, "action": "rejected"})
        return {"schema": PEER_SCHEMA, "ok": existed, "action": "friend_rejected", "node_id": nid}

    def update_peer_settings(
        self,
        node_id: str,
        *,
        auto_wake_agent: Optional[bool] = None,
        alias: Optional[str] = None,
        endpoint: Optional[str] = None,
    ) -> Dict[str, Any]:
        nid = str(node_id or "").strip()
        with self._lock:
            roster = self._load_roster()
            p = (roster.get("peers") or {}).get(nid)
            if not isinstance(p, Mapping):
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_NOT_FOUND", "message": "未找到该好友"}
            updated = dict(p)
            if auto_wake_agent is not None:
                updated["auto_wake_agent"] = bool(auto_wake_agent)
            if alias is not None and str(alias).strip():
                updated["alias"] = str(alias).strip()[:64]
            if endpoint is not None and str(endpoint).strip():
                try:
                    updated["endpoint"] = normalize_peer_endpoint(str(endpoint))
                except ValueError as exc:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_ENDPOINT", "message": str(exc)}
            roster["peers"][nid] = updated
            self._save_roster(roster)
        self._emit("peer.updated", {"node_id": nid, "auto_wake_agent": bool(updated.get("auto_wake_agent", False))})
        return {"schema": PEER_SCHEMA, "ok": True, "peer": updated}

    # --- Per-Friend Conversation Timeline & Signed P2P Chat (human vs agent) ---

    @property
    def share_inbox_dir(self) -> Path:
        return (self.data_root / "分享给我" / "_inbox").resolve()

    def _safe_peer_inbox_folder(self, peer_node_id: str, alias_hint: str = "") -> Path:
        peer = self._resolve_peer(peer_node_id)
        raw_alias = str(alias_hint or (peer.get("alias") if peer else "") or peer_node_id).strip()
        clean_a = re.sub(r"[^\w.\-\u4e00-\u9fa5]", "_", raw_alias).strip("._-")[:32] or "peer"
        short_id = re.sub(r"[^a-zA-Z0-9]", "", str(peer_node_id or ""))[-6:] or "node"
        folder = (self.share_inbox_dir / f"{clean_a}-{short_id}").resolve()
        if self.share_inbox_dir not in folder.parents:
            folder = (self.share_inbox_dir / f"peer-{short_id}").resolve()
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _archive_chat_to_share_inbox(self, peer_node_id: str, rec: Mapping[str, Any]) -> None:
        """Append human-readable Markdown chat & transfer record to `<data_root>/分享给我/_inbox/<peer>/chat-history.md` (0444)."""
        try:
            pdir = self._safe_peer_inbox_folder(peer_node_id)
            hist_p = pdir / "chat-history.md"
            ts_s = str(rec.get("ts") or _utc_iso()).replace("T", " ").rstrip("Z")
            dir_lbl = "发出" if rec.get("direction") == "out" else "收到"
            role_lbl = "🤖 Agent" if rec.get("author_kind") == "agent" else "👤 人类"
            author = str(rec.get("author_name") or "").strip() or peer_node_id
            txt = str(rec.get("text") or "").strip()
            meta = rec.get("meta") if isinstance(rec.get("meta"), Mapping) else {}
            inbox_rel = str(meta.get("inbox_rel") or "").strip()
            entry_lines = [f"### [{ts_s}] {dir_lbl} · {role_lbl} · {author}", "", txt]
            if inbox_rel:
                entry_lines.extend(["", f"- 只读附件包：`{inbox_rel}`"])
            entry_lines.extend(["", "---", ""])
            chunk = "\n".join(entry_lines)
            if not hist_p.exists():
                header = f"# 协同聊天记录（{pdir.name}）\n\n> 本文件归档于只读目录 `分享给我/_inbox`，如需整理或提取内容请交给副驾。\n\n---\n\n"
                chunk = header + chunk
            else:
                self.codec._chmod_safe(hist_p, 0o644)
            with hist_p.open("a", encoding="utf-8", newline="\n") as fp:
                fp.write(chunk)
            self.codec._chmod_safe(hist_p, 0o444)
        except OSError:
            pass

    def _conv_path(self, peer_node_id: str) -> Path:
        safe_id = self.codec._safe_slug(peer_node_id, "peer")
        return self.conv_dir / f"{safe_id}.jsonl"

    def _append_conv_event(self, peer_node_id: str, event: Mapping[str, Any]) -> Dict[str, Any]:
        rec = dict(event)
        rec.setdefault("msg_id", "msg-" + secrets.token_hex(8))
        rec.setdefault("ts", _utc_iso())
        rec["peer_node_id"] = peer_node_id
        ak = str(rec.get("author_kind") or "human").strip().lower()
        rec["author_kind"] = "agent" if ak == "agent" else "human"
        p = self._conv_path(peer_node_id)
        with self._lock:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8", newline="\n") as fp:
                fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._archive_chat_to_share_inbox(peer_node_id, rec)
        return rec

    def _read_conv_events(self, peer_node_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        p = self._conv_path(peer_node_id)
        if not p.is_file() or _is_link(p):
            return []
        rows: List[Dict[str, Any]] = []
        try:
            for ln in p.read_text("utf-8", errors="replace").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    obj = json.loads(ln)
                    if isinstance(obj, dict):
                        rows.append(obj)
                except json.JSONDecodeError:
                    continue
        except OSError:
            return []
        return rows[-max(1, int(limit)) :]

    def get_conversation(self, peer_node_id: str, limit: int = 200) -> Dict[str, Any]:
        peer = self._resolve_peer(peer_node_id)
        if peer is None:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_NOT_FOUND", "message": "未找到该好友"}
        nid = str(peer["node_id"])
        msgs = self._read_conv_events(nid, limit=limit)
        tickets = self._load_remote_tickets()
        peer_tickets = {tid: dict(tk) for tid, tk in tickets.items() if str(tk.get("peer_node_id") or "") == nid}
        inbox_map = {str(it.get("tx_id") or ""): dict(it) for it in self.list_inbox() if str(it.get("sender_node_id") or "") == nid}
        return {
            "schema": PEER_SCHEMA,
            "ok": True,
            "peer": {
                "node_id": nid,
                "alias": peer.get("alias"),
                "endpoint": peer.get("endpoint"),
                "auto_wake_agent": bool(peer.get("auto_wake_agent", False)),
                "online": self._probe_peer_online(str(peer.get("endpoint") or "")),
            },
            "messages": msgs,
            "tickets": peer_tickets,
            "inbox_map": inbox_map,
        }

    def send_chat_message(
        self,
        target: str,
        text: str,
        *,
        author_kind: str = "human",
        author_name: str = "",
    ) -> Dict[str, Any]:
        peer = self._resolve_peer(target)
        if peer is None:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_NOT_FOUND", "message": "未找到该好友"}
        clean_txt = str(text or "").strip()
        if not clean_txt:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_EMPTY_MESSAGE", "message": "消息内容不能为空"}
        ak = "agent" if str(author_kind or "").strip().lower() == "agent" else "human"
        aname = str(author_name or "").strip() or (f"{self.identity['alias']} 的 Agent" if ak == "agent" else str(self.identity["alias"]))
        msg_id = "msg-" + secrets.token_hex(8)
        ts = _utc_iso()
        txt_sha = hashlib.sha256(clean_txt.encode("utf-8")).hexdigest()
        sig = self.codec.sign_bytes(
            Path(str(self.identity["private_key_path"])),
            f"chat:{msg_id}:{self.identity['node_id']}:{peer['node_id']}:{ak}:{txt_sha}".encode("utf-8"),
        )
        wire = {
            "msg_id": msg_id,
            "sender_node_id": self.identity["node_id"],
            "sender_alias": self.identity["alias"],
            "author_kind": ak,
            "author_name": aname,
            "text": clean_txt,
            "ts": ts,
            "sig": sig,
        }
        try:
            st, _, raw = _http_call(
                str(peer["endpoint"]),
                "POST",
                "/v1/peer/chat/send",
                body=json.dumps(wire, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Gewu-Sender-Node": self.identity["node_id"]},
                timeout=5.0,
            )
            resp = json.loads(raw.decode("utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_OFFLINE", "message": f"对方客户端当前不在线或无法连接：{exc}"}
        if st != 200 or not resp.get("ok"):
            return {"schema": PEER_SCHEMA, "ok": False, "http_status": st, **resp}

        ev = self._append_conv_event(str(peer["node_id"]), {
            "msg_id": msg_id,
            "ts": ts,
            "direction": "out",
            "kind": "chat",
            "author_kind": ak,
            "author_name": aname,
            "text": clean_txt,
        })
        self._emit("peer.message", {"peer_node_id": peer["node_id"], "event": ev})
        return {"schema": PEER_SCHEMA, "ok": True, "message": ev}

    def receive_chat_message(self, payload: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        sender_nid = str(payload.get("sender_node_id") or "").strip()
        msg_id = str(payload.get("msg_id") or "").strip()
        ak = "agent" if str(payload.get("author_kind") or "").strip().lower() == "agent" else "human"
        aname = str(payload.get("author_name") or payload.get("sender_alias") or sender_nid).strip()[:80]
        text = str(payload.get("text") or "").strip()
        ts = str(payload.get("ts") or "").strip()
        sig = str(payload.get("sig") or "").strip()
        if not sender_nid or not msg_id or not text or not ts or not sig:
            return 400, {"ok": False, "error_code": "E_INVALID_CHAT_PAYLOAD"}
        if not _check_ts_fresh(ts):
            return 403, {"ok": False, "error_code": "E_TIMESTAMP_EXPIRED", "message": "消息时间戳已过期或时钟偏移过大"}

        roster = self._load_roster()
        if sender_nid in (roster.get("revoked_nodes") or []):
            return 403, {"ok": False, "error_code": "E_SENDER_REVOKED"}
        peer = (roster.get("peers") or {}).get(sender_nid)
        if not isinstance(peer, Mapping):
            return 403, {"ok": False, "error_code": "E_SENDER_UNTRUSTED", "message": "未加好友，拒绝接收消息"}

        txt_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if not self.codec.verify_bytes(
            str(peer["public_key_pem"]),
            f"chat:{msg_id}:{sender_nid}:{self.identity['node_id']}:{ak}:{txt_sha}".encode("utf-8"),
            sig,
        ):
            return 403, {"ok": False, "error_code": "E_BAD_SIGNATURE"}

        # Idempotent dedupe
        existing = self._read_conv_events(sender_nid, limit=50)
        if any(x.get("msg_id") == msg_id for x in existing):
            return 200, {"schema": PEER_SCHEMA, "ok": True, "deduped": True, "msg_id": msg_id}

        ev = self._append_conv_event(sender_nid, {
            "msg_id": msg_id,
            "ts": ts,
            "direction": "in",
            "kind": "chat",
            "author_kind": ak,
            "author_name": aname,
            "text": text,
        })
        self._emit("peer.message", {"peer_node_id": sender_nid, "event": ev})
        return 200, {"schema": PEER_SCHEMA, "ok": True, "msg_id": msg_id}

    # --- Cross-Node Ticket Dispatch, Bidirectional Sync & Agent Wake ---

    def _load_remote_tickets(self) -> Dict[str, Dict[str, Any]]:
        if self.remote_tickets_path.is_file() and not _is_link(self.remote_tickets_path):
            try:
                obj = json.loads(self.remote_tickets_path.read_text("utf-8"))
                if isinstance(obj, dict):
                    return {str(k): dict(v) for k, v in obj.items() if isinstance(v, Mapping)}
            except (OSError, json.JSONDecodeError):
                pass
        return {}

    def _save_remote_tickets(self, items: Mapping[str, Any]) -> None:
        data = {str(k): dict(v) for k, v in items.items() if isinstance(v, Mapping)}
        if len(data) > 300:
            open_items = {k: v for k, v in data.items() if str(v.get("status") or "").lower() not in ("done", "cancelled", "closed")}
            closed_items = sorted(
                ((k, v) for k, v in data.items() if k not in open_items),
                key=lambda kv: str(kv[1].get("updated_at") or kv[1].get("created_at") or ""),
                reverse=True,
            )[: max(0, 300 - len(open_items))]
            data = {**open_items, **dict(closed_items)}
        _atomic_write_json(self.remote_tickets_path, data, mode=0o600)

    def _create_local_gewu_ticket(
        self,
        *,
        ticket_type: str,
        title: str,
        body: str,
        created_by: str,
        to_agent: str,
        request_key: str,
        target_domain: str = "",
    ) -> str:
        if self.ticket_runner is None:
            return ""
        ot = _TICKET_TYPE_MAP.get(ticket_type, "proc_ticket")
        # Ensure WS-0001 scope exists
        try:
            self.ticket_runner(["ticket", "ops", "--mode", "init-scope", "--scope", "WS-0001", "--title", "WS-0001", "--actor", "User"])
        except Exception:  # noqa: BLE001
            pass
        eff_body = body
        extra_sets: List[str] = []
        if ot == "dlv_ticket":
            extra_sets.extend(["--set", "member_ids=[]", "--set", f"source_domain={target_domain or 'GewuPeer'}"])
            if "|" not in eff_body:
                eff_body = f"{eff_body}\n\n| 交付项 | 说明 | 状态 |\n| :--- | :--- | :--- |\n| 协同工单交付 | {title} | 待验收 |\n"
        cmd = [
            "ticket", "put", "--scope", "WS-0001", "--type", ot,
            "--set", f"title={title[:120]}",
            "--set", f"created_by={created_by[:48]}",
            "--set", f"to_agent={to_agent[:48]}",
            "--set", f"request_key={request_key[:80]}",
            *extra_sets,
            "--body", eff_body,
            "--actor", "User",
        ]
        try:
            rc, pl = self.ticket_runner(cmd)
            if rc == 0 and isinstance(pl, Mapping):
                data = pl.get("data") if isinstance(pl.get("data"), Mapping) else {}
                saved = list(data.get("saved_ids") or []) + list(data.get("reused_ids") or [])
                items = list(data.get("items") or [])
                cid = str(
                    (saved[0] if saved else "")
                    or ((items[0].get("id") if isinstance(items[0], Mapping) else "") if items else "")
                    or data.get("id")
                    or data.get("card_id")
                    or (data.get("card") or {}).get("id")
                    or ""
                ).strip()
                if cid:
                    return cid
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _append_local_gewu_ticket_reply(self, local_ticket_id: str, reply_md: str, new_status: str = "") -> None:
        if not local_ticket_id or self.ticket_runner is None:
            return
        try:
            cmd = ["ticket", "put", "--scope", "WS-0001", "--id", local_ticket_id, "--append-body", reply_md, "--actor", "User"]
            if new_status in ("in_progress", "in_review", "done", "returned"):
                cmd.extend(["--set", f"status={new_status}"])
            rc, _ = self.ticket_runner(cmd)
            if rc != 0 and new_status:
                # Fallback: append reply body even if status transition was rejected by state machine
                self.ticket_runner(["ticket", "put", "--scope", "WS-0001", "--id", local_ticket_id, "--append-body", reply_md, "--actor", "User"])
        except Exception:  # noqa: BLE001
            pass

    def dispatch_ticket_to_peer(
        self,
        target: str,
        *,
        ticket_type: str = "PROC",
        title: str,
        body: str,
        action_mode: str = "work",
        target_domain: str = "",
        author_kind: str = "human",
        author_name: str = "",
    ) -> Dict[str, Any]:
        peer = self._resolve_peer(target)
        if peer is None:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_NOT_FOUND", "message": "未找到该好友"}
        clean_title = str(title or "").strip()[:120]
        clean_body = str(body or "").strip()
        if not clean_title or not clean_body:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_MISSING_TICKET_FIELDS", "message": "工单标题和说明不能为空"}
        t_code = str(ticket_type or "PROC").strip().upper()
        if t_code not in ("MSG", "PROC", "DEC", "DLV"):
            t_code = "PROC"
        amode = "reply" if str(action_mode or "").strip().lower() == "reply" else "work"
        ak = "agent" if str(author_kind or "").strip().lower() == "agent" else "human"
        aname = str(author_name or "").strip() or (f"{self.identity['alias']} 的 Agent" if ak == "agent" else str(self.identity["alias"]))

        rtk_id = "rtk-" + secrets.token_hex(6)
        ts = _utc_iso()
        digest = hashlib.sha256((clean_title + "\n" + clean_body).encode("utf-8")).hexdigest()
        tdom_s = str(target_domain or "").strip()
        sig = self.codec.sign_bytes(
            Path(str(self.identity["private_key_path"])),
            f"ticket_send:{rtk_id}:{self.identity['node_id']}:{peer['node_id']}:{ak}:{amode}:{t_code}:{tdom_s}:{ts}:{digest}".encode("utf-8"),
        )

        # Create local GewuTicket record
        local_body = (
            f"## 跨节点派发工单（发往 {peer['alias']}）\n\n"
            f"- 协同单号：`{rtk_id}`\n"
            f"- 期望动作：`{'只读回复' if amode == 'reply' else '按指令执行'}`\n"
            + (f"- 建议业务域：`{target_domain}`\n" if target_domain else "")
            + f"\n{clean_body}\n"
        )
        local_tid = self._create_local_gewu_ticket(
            ticket_type=t_code,
            title=clean_title,
            body=local_body,
            created_by=str(self.identity["alias"]),
            to_agent=str(peer["alias"]),
            request_key=f"peer-out-{rtk_id}",
            target_domain=target_domain,
        )

        wire = {
            "remote_ticket_id": rtk_id,
            "ticket_type": t_code,
            "title": clean_title,
            "body": clean_body,
            "action_mode": amode,
            "target_domain": str(target_domain or "").strip(),
            "sender_node_id": self.identity["node_id"],
            "sender_alias": self.identity["alias"],
            "sender_local_ticket_id": local_tid,
            "author_kind": ak,
            "author_name": aname,
            "ts": ts,
            "sig": sig,
        }
        try:
            st, _, raw = _http_call(
                str(peer["endpoint"]),
                "POST",
                "/v1/peer/ticket/receive",
                body=json.dumps(wire, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Gewu-Sender-Node": self.identity["node_id"]},
                timeout=8.0,
            )
            resp = json.loads(raw.decode("utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_OFFLINE", "message": f"对方不在线，派单失败：{exc}"}
        if st != 200 or not resp.get("ok"):
            return {"schema": PEER_SCHEMA, "ok": False, "http_status": st, **resp}

        tk_rec = {
            "remote_ticket_id": rtk_id,
            "direction": "sent",
            "peer_node_id": peer["node_id"],
            "peer_alias": peer["alias"],
            "ticket_type": t_code,
            "title": clean_title,
            "body": clean_body,
            "action_mode": amode,
            "target_domain": str(target_domain or "").strip(),
            "local_ticket_id": local_tid,
            "peer_local_ticket_id": str(resp.get("local_ticket_id") or ""),
            "author_kind": ak,
            "author_name": aname,
            "status": "open",
            "created_at": ts,
            "updated_at": ts,
            "replies": [],
            "agent_session_id": "",
            "agent_status": "idle",
            "auto_woken": False,
        }
        with self._lock:
            all_tk = self._load_remote_tickets()
            all_tk[rtk_id] = tk_rec
            self._save_remote_tickets(all_tk)

        ev = self._append_conv_event(str(peer["node_id"]), {
            "msg_id": f"tk-{rtk_id}",
            "ts": ts,
            "direction": "out",
            "kind": "ticket",
            "author_kind": ak,
            "author_name": aname,
            "text": clean_body,
            "meta": {
                "remote_ticket_id": rtk_id,
                "local_ticket_id": local_tid,
                "ticket_type": t_code,
                "title": clean_title,
                "action_mode": amode,
                "target_domain": str(target_domain or "").strip(),
            },
        })
        self._emit("peer.ticket_updated", {"remote_ticket_id": rtk_id, "peer_node_id": peer["node_id"], "ticket": tk_rec})
        return {"schema": PEER_SCHEMA, "ok": True, "ticket": tk_rec, "event": ev}

    def receive_remote_ticket(self, payload: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        sender_nid = str(payload.get("sender_node_id") or "").strip()
        rtk_id = str(payload.get("remote_ticket_id") or "").strip()
        t_code = str(payload.get("ticket_type") or "PROC").strip().upper()
        title = str(payload.get("title") or "").strip()[:120]
        body = str(payload.get("body") or "").strip()
        amode = "reply" if str(payload.get("action_mode") or "").strip().lower() == "reply" else "work"
        target_domain = str(payload.get("target_domain") or "").strip()
        ak = "agent" if str(payload.get("author_kind") or "").strip().lower() == "agent" else "human"
        aname = str(payload.get("author_name") or payload.get("sender_alias") or sender_nid).strip()[:80]
        ts = str(payload.get("ts") or _utc_iso()).strip()
        sig = str(payload.get("sig") or "").strip()

        if not sender_nid or not rtk_id or not title or not body or not sig:
            return 400, {"ok": False, "error_code": "E_INVALID_TICKET_PAYLOAD"}
        roster = self._load_roster()
        if sender_nid in (roster.get("revoked_nodes") or []):
            return 403, {"ok": False, "error_code": "E_SENDER_REVOKED"}
        peer = (roster.get("peers") or {}).get(sender_nid)
        if not isinstance(peer, Mapping):
            return 403, {"ok": False, "error_code": "E_SENDER_UNTRUSTED", "message": "未互信好友禁止派单"}

        try:
            ts_dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if abs((_utc_now() - ts_dt).total_seconds()) > 300:
                return 403, {"ok": False, "error_code": "E_TIMESTAMP_SKEW", "message": "请求时间戳超出允许窗口"}
        except ValueError:
            return 400, {"ok": False, "error_code": "E_INVALID_TIMESTAMP"}

        digest = hashlib.sha256((title + "\n" + body).encode("utf-8")).hexdigest()
        sig_payload_v2 = f"ticket_send:{rtk_id}:{sender_nid}:{self.identity['node_id']}:{ak}:{amode}:{t_code}:{target_domain}:{ts}:{digest}".encode("utf-8")
        if not self.codec.verify_bytes(str(peer["public_key_pem"]), sig_payload_v2, sig):
            return 403, {"ok": False, "error_code": "E_BAD_SIGNATURE"}

        with self._lock:
            all_tk = self._load_remote_tickets()
            if rtk_id in all_tk:
                return 200, {"schema": PEER_SCHEMA, "ok": True, "deduped": True, "local_ticket_id": all_tk[rtk_id].get("local_ticket_id", "")}

        local_body = (
            f"## 收到好友工单（来自 {peer.get('alias') or sender_nid}）\n\n"
            f"- 协同单号：`{rtk_id}`\n"
            f"- 发起者身份：`{'人类' if ak == 'human' else 'Agent'}`（{aname}）\n"
            f"- 期望方式：`{'只读回复' if amode == 'reply' else '按指令执行'}`\n"
            + (f"- 建议业务域：`{target_domain}`\n" if target_domain else "")
            + f"\n{body}\n"
        )
        local_tid = self._create_local_gewu_ticket(
            ticket_type=t_code,
            title=title,
            body=local_body,
            created_by=f"peer:{sender_nid}:{peer.get('alias') or sender_nid}",
            to_agent=str(self.identity["alias"]),
            request_key=f"peer-in-{rtk_id}",
            target_domain=target_domain,
        )

        tk_rec = {
            "remote_ticket_id": rtk_id,
            "direction": "received",
            "peer_node_id": sender_nid,
            "peer_alias": str(peer.get("alias") or sender_nid),
            "ticket_type": t_code,
            "title": title,
            "body": body,
            "action_mode": amode,
            "target_domain": target_domain,
            "local_ticket_id": local_tid,
            "peer_local_ticket_id": str(payload.get("sender_local_ticket_id") or ""),
            "author_kind": ak,
            "author_name": aname,
            "status": "open",
            "created_at": ts,
            "updated_at": ts,
            "replies": [],
            "agent_session_id": "",
            "agent_status": "idle",
            "auto_woken": False,
        }
        with self._lock:
            all_tk = self._load_remote_tickets()
            all_tk[rtk_id] = tk_rec
            self._save_remote_tickets(all_tk)

        self._append_conv_event(sender_nid, {
            "msg_id": f"tk-{rtk_id}",
            "ts": ts,
            "direction": "in",
            "kind": "ticket",
            "author_kind": ak,
            "author_name": aname,
            "text": body,
            "meta": {
                "remote_ticket_id": rtk_id,
                "local_ticket_id": local_tid,
                "ticket_type": t_code,
                "title": title,
                "action_mode": amode,
                "target_domain": target_domain,
            },
        })
        self._emit("peer.ticket_received", {"remote_ticket_id": rtk_id, "peer_node_id": sender_nid, "ticket": tk_rec})

        # Iron Law + 2A Policy: ONLY auto-wake when friend has auto_wake_agent=True AND author_kind=="human"!
        if bool(peer.get("auto_wake_agent", False)) and ak == "human" and self.on_ticket_auto_wake is not None:
            threading.Thread(
                target=self.on_ticket_auto_wake,
                args=(dict(tk_rec),),
                daemon=True,
                name=f"peer-wake-{rtk_id}",
            ).start()

        return 200, {"schema": PEER_SCHEMA, "ok": True, "remote_ticket_id": rtk_id, "local_ticket_id": local_tid}

    def reply_remote_ticket(
        self,
        remote_ticket_id: str,
        reply_text: str,
        *,
        author_kind: str = "human",
        author_name: str = "",
        new_status: str = "",
        attachment_tx_id: str = "",
    ) -> Dict[str, Any]:
        rtk_id = str(remote_ticket_id or "").strip()
        clean_txt = str(reply_text or "").strip()
        if not rtk_id or not clean_txt:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_MISSING_ARGS", "message": "工单号与回复内容不能为空"}
        ak = "agent" if str(author_kind or "").strip().lower() == "agent" else "human"
        aname = str(author_name or "").strip() or (f"{self.identity['alias']} 的 Agent" if ak == "agent" else str(self.identity["alias"]))
        st_new = str(new_status or "").strip().lower()
        if st_new not in ("", "open", "in_progress", "in_review", "done", "returned"):
            st_new = ""

        with self._lock:
            all_tk = self._load_remote_tickets()
            tk = all_tk.get(rtk_id)
            if not isinstance(tk, Mapping):
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_TICKET_NOT_FOUND", "message": "未找到该协同工单"}
            tk_copy = dict(tk)

        peer = self._resolve_peer(str(tk_copy.get("peer_node_id") or ""))
        reply_id = "rpl-" + secrets.token_hex(6)
        ts = _utc_iso()
        reply_rec = {
            "reply_id": reply_id,
            "ts": ts,
            "sender_node_id": self.identity["node_id"],
            "author_kind": ak,
            "author_name": aname,
            "text": clean_txt,
            "new_status": st_new,
            "attachment_tx_id": str(attachment_tx_id or "").strip(),
        }

        with self._lock:
            all_tk = self._load_remote_tickets()
            if rtk_id in all_tk:
                all_tk[rtk_id].setdefault("replies", []).append(reply_rec)
                if st_new:
                    all_tk[rtk_id]["status"] = st_new
                all_tk[rtk_id]["updated_at"] = ts
                self._save_remote_tickets(all_tk)
                tk_copy = dict(all_tk[rtk_id])

        # Persist to local GewuTicket
        role_tag = "🤖 Agent" if ak == "agent" else "👤 人类"
        self._append_local_gewu_ticket_reply(
            str(tk_copy.get("local_ticket_id") or ""),
            f"\n### 回复（{role_tag} · {aname} · {ts}）\n\n{clean_txt}\n",
            new_status=st_new,
        )

        # Append timeline event
        self._append_conv_event(str(tk_copy["peer_node_id"]), {
            "msg_id": reply_id,
            "ts": ts,
            "direction": "out",
            "kind": "ticket_reply",
            "author_kind": ak,
            "author_name": aname,
            "text": clean_txt,
            "meta": {
                "remote_ticket_id": rtk_id,
                "local_ticket_id": tk_copy.get("local_ticket_id", ""),
                "title": tk_copy.get("title", ""),
                "new_status": st_new or tk_copy.get("status", ""),
                "attachment_tx_id": str(attachment_tx_id or "").strip(),
            },
        })

        # Sync reply back to peer
        synced = False
        sync_error = ""
        if peer is not None:
            att_clean = str(attachment_tx_id or "").strip()
            digest = hashlib.sha256(clean_txt.encode("utf-8")).hexdigest()
            sig = self.codec.sign_bytes(
                Path(str(self.identity["private_key_path"])),
                f"ticket_sync:v2:{rtk_id}:{reply_id}:{self.identity['node_id']}:{peer['node_id']}:{ak}:{st_new}:{att_clean}:{ts}:{digest}".encode("utf-8"),
            )
            try:
                st_c, _, raw_c = _http_call(
                    str(peer["endpoint"]),
                    "POST",
                    "/v1/peer/ticket/sync",
                    body=json.dumps({
                        "remote_ticket_id": rtk_id,
                        "reply_id": reply_id,
                        "sender_node_id": self.identity["node_id"],
                        "author_kind": ak,
                        "author_name": aname,
                        "text": clean_txt,
                        "new_status": st_new,
                        "attachment_tx_id": str(attachment_tx_id or "").strip(),
                        "ts": ts,
                        "sig": sig,
                    }, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Gewu-Sender-Node": self.identity["node_id"]},
                    timeout=6.0,
                )
                synced = st_c == 200 and bool(json.loads(raw_c.decode("utf-8", errors="replace")).get("ok"))
                if not synced:
                    sync_error = f"HTTP {st_c}"
            except (OSError, json.JSONDecodeError) as exc:
                sync_error = str(exc)

        self._emit("peer.ticket_updated", {"remote_ticket_id": rtk_id, "peer_node_id": tk_copy["peer_node_id"], "ticket": tk_copy})
        return {"schema": PEER_SCHEMA, "ok": True, "ticket": tk_copy, "reply": reply_rec, "synced": synced, "sync_error": sync_error}

    def receive_remote_ticket_sync(self, payload: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        sender_nid = str(payload.get("sender_node_id") or "").strip()
        rtk_id = str(payload.get("remote_ticket_id") or "").strip()
        reply_id = str(payload.get("reply_id") or "").strip()
        ak = "agent" if str(payload.get("author_kind") or "").strip().lower() == "agent" else "human"
        aname = str(payload.get("author_name") or sender_nid).strip()[:80]
        text = str(payload.get("text") or "").strip()
        st_new = str(payload.get("new_status") or "").strip().lower()
        att_tx = str(payload.get("attachment_tx_id") or "").strip()
        ts = str(payload.get("ts") or "").strip()
        sig = str(payload.get("sig") or "").strip()

        if not sender_nid or not rtk_id or not reply_id or not text or not ts or not sig:
            return 400, {"ok": False, "error_code": "E_INVALID_TICKET_SYNC"}
        if not _check_ts_fresh(ts):
            return 403, {"ok": False, "error_code": "E_TIMESTAMP_EXPIRED", "message": "协同工单回执时间戳已过期或时钟偏移过大"}
        roster = self._load_roster()
        if sender_nid in (roster.get("revoked_nodes") or []):
            return 403, {"ok": False, "error_code": "E_SENDER_REVOKED"}
        peer = (roster.get("peers") or {}).get(sender_nid)
        if not isinstance(peer, Mapping):
            return 403, {"ok": False, "error_code": "E_SENDER_UNTRUSTED"}

        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        pub_pem_s = str(peer["public_key_pem"])
        v2_ok = self.codec.verify_bytes(
            pub_pem_s,
            f"ticket_sync:v2:{rtk_id}:{reply_id}:{sender_nid}:{self.identity['node_id']}:{ak}:{st_new}:{att_tx}:{ts}:{digest}".encode("utf-8"),
            sig,
        )
        v1_ok = (
            not v2_ok
            and not st_new
            and not att_tx
            and self.codec.verify_bytes(
                pub_pem_s,
                f"ticket_sync:{rtk_id}:{reply_id}:{sender_nid}:{self.identity['node_id']}:{ak}:{digest}".encode("utf-8"),
                sig,
            )
        )
        if not (v2_ok or v1_ok):
            return 403, {"ok": False, "error_code": "E_BAD_SIGNATURE"}

        with self._lock:
            all_tk = self._load_remote_tickets()
            tk = all_tk.get(rtk_id)
            if not isinstance(tk, Mapping):
                return 404, {"ok": False, "error_code": "E_TICKET_NOT_FOUND"}
            replies = list(tk.get("replies") or [])
            if any(r.get("reply_id") == reply_id for r in replies):
                return 200, {"schema": PEER_SCHEMA, "ok": True, "deduped": True}
            replies.append({
                "reply_id": reply_id,
                "ts": ts,
                "sender_node_id": sender_nid,
                "author_kind": ak,
                "author_name": aname,
                "text": text,
                "new_status": st_new,
                "attachment_tx_id": att_tx,
            })
            tk_upd = dict(tk)
            tk_upd["replies"] = replies
            if st_new in ("open", "in_progress", "in_review", "done", "returned"):
                tk_upd["status"] = st_new
            tk_upd["updated_at"] = ts
            all_tk[rtk_id] = tk_upd
            self._save_remote_tickets(all_tk)

        role_tag = "🤖 Agent" if ak == "agent" else "👤 人类"
        self._append_local_gewu_ticket_reply(
            str(tk_upd.get("local_ticket_id") or ""),
            f"\n### 远端回执（{role_tag} · {aname} · {ts}）\n\n{text}\n",
            new_status=st_new,
        )
        self._append_conv_event(sender_nid, {
            "msg_id": reply_id,
            "ts": ts,
            "direction": "in",
            "kind": "ticket_reply",
            "author_kind": ak,
            "author_name": aname,
            "text": text,
            "meta": {
                "remote_ticket_id": rtk_id,
                "local_ticket_id": tk_upd.get("local_ticket_id", ""),
                "title": tk_upd.get("title", ""),
                "new_status": st_new or tk_upd.get("status", ""),
                "attachment_tx_id": att_tx,
            },
        })
        # NEVER trigger auto-wake on ticket sync replies (prevents Agent ping-pong loop!)
        self._emit("peer.ticket_updated", {"remote_ticket_id": rtk_id, "peer_node_id": sender_nid, "ticket": tk_upd})
        return 200, {"schema": PEER_SCHEMA, "ok": True, "remote_ticket_id": rtk_id, "reply_id": reply_id}

    def get_remote_ticket(self, remote_ticket_id: str) -> Optional[Dict[str, Any]]:
        return self._load_remote_tickets().get(str(remote_ticket_id or "").strip())

    def update_remote_ticket_agent_state(
        self,
        remote_ticket_id: str,
        *,
        agent_session_id: Optional[str] = None,
        agent_status: Optional[str] = None,
        agent_error: Optional[str] = None,
        auto_woken: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        rtk_id = str(remote_ticket_id or "").strip()
        with self._lock:
            all_tk = self._load_remote_tickets()
            tk = all_tk.get(rtk_id)
            if not isinstance(tk, Mapping):
                return None
            upd = dict(tk)
            if agent_session_id is not None:
                upd["agent_session_id"] = str(agent_session_id)
            if agent_status is not None:
                upd["agent_status"] = str(agent_status)
            if agent_error is not None:
                upd["agent_error"] = str(agent_error)
            if auto_woken is not None:
                upd["auto_woken"] = bool(auto_woken)
            upd["updated_at"] = _utc_iso()
            all_tk[rtk_id] = upd
            self._save_remote_tickets(all_tk)
        self._emit("peer.ticket_updated", {"remote_ticket_id": rtk_id, "peer_node_id": upd.get("peer_node_id", ""), "ticket": upd})
        return upd

    # --- Pairing & Department Roster ---

    def create_invite(self, ttl_sec: int = 900) -> Dict[str, Any]:
        tok = "gwinv_" + secrets.token_urlsafe(18)
        exp = _utc_iso(_utc_now() + timedelta(seconds=max(60, min(86400, int(ttl_sec)))))
        with self._lock:
            invs = self._load_invites()
            invs[tok] = {"created_at": _utc_iso(), "expires_at": exp, "used": False}
            self._save_invites(invs)
        return {
            "schema": PEER_SCHEMA,
            "ok": True,
            "action": "invite",
            "invite_token": tok,
            "node_id": self.identity["node_id"],
            "alias": self.identity["alias"],
            "endpoint": self.advertise_url,
            "expires_at": exp,
        }

    def accept_connect_request(self, payload: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        tok = str(payload.get("invite_token") or "").strip()
        peer_nid = str(payload.get("node_id") or "").strip()
        peer_alias = str(payload.get("alias") or peer_nid).strip()
        peer_pub = str(payload.get("public_key_pem") or "").strip()
        peer_ep_raw = str(payload.get("endpoint") or "").strip()
        if not tok or not peer_nid or not peer_pub or not peer_ep_raw:
            return 400, {"ok": False, "error_code": "E_INVALID_PAIR_PAYLOAD", "message": "缺少配对必需字段"}
        if peer_nid == self.identity["node_id"]:
            return 400, {"ok": False, "error_code": "E_SELF_CONNECT", "message": "不能与自身节点配对"}
        try:
            peer_ep = normalize_peer_endpoint(peer_ep_raw)
        except ValueError as exc:
            return 400, {"ok": False, "error_code": "E_INVALID_ENDPOINT", "message": str(exc)}
        expected_nid = "nd-" + hashlib.sha256((peer_pub + "\n").encode("utf-8")).hexdigest()[:16]
        if peer_nid != expected_nid:
            return 403, {"ok": False, "error_code": "E_NODE_ID_KEY_MISMATCH", "message": "节点 ID 与公钥指纹不一致"}

        with self._lock:
            invs = self._load_invites()
            rec = invs.get(tok)
            if not isinstance(rec, Mapping) or rec.get("used"):
                return 403, {"ok": False, "error_code": "E_INVALID_INVITE_TOKEN", "message": "一次性配对口令无效或已使用"}
            try:
                if _utc_now() > datetime.fromisoformat(str(rec["expires_at"]).replace("Z", "+00:00")):
                    return 403, {"ok": False, "error_code": "E_INVITE_EXPIRED", "message": "配对口令已过期"}
            except ValueError:
                return 403, {"ok": False, "error_code": "E_INVALID_INVITE_TOKEN"}

            rec_n = dict(rec)
            rec_n["used"] = True
            rec_n["used_by"] = peer_nid
            invs[tok] = rec_n
            self._save_invites(invs)

            roster = self._load_roster()
            if peer_nid in (roster.get("revoked_nodes") or []):
                return 403, {"ok": False, "error_code": "E_PEER_REVOKED", "message": "该节点已被吊销"}
            roster["peers"][peer_nid] = {
                "node_id": peer_nid,
                "alias": peer_alias,
                "public_key_pem": peer_pub + "\n",
                "endpoint": peer_ep,
                "paired_at": _utc_iso(),
            }
            self._save_roster(roster)

        self._emit("peer.paired", {"node_id": peer_nid, "alias": peer_alias})
        return 200, {
            "schema": PEER_SCHEMA,
            "ok": True,
            "action": "paired",
            "node_id": self.identity["node_id"],
            "alias": self.identity["alias"],
            "public_key_pem": self.identity["public_key_pem"],
            "endpoint": self.advertise_url,
        }

    def connect_to_peer(self, endpoint: str, invite_token: str) -> Dict[str, Any]:
        try:
            norm_ep = normalize_peer_endpoint(endpoint)
        except ValueError as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_ENDPOINT", "message": str(exc)}
        body = json.dumps({
            "invite_token": invite_token,
            "node_id": self.identity["node_id"],
            "alias": self.identity["alias"],
            "public_key_pem": self.identity["public_key_pem"].strip(),
            "endpoint": self.advertise_url,
        }, ensure_ascii=False).encode("utf-8")
        try:
            st, _, raw = _http_call(norm_ep, "POST", "/v1/peer/connect", body=body, headers={"Content-Type": "application/json"}, timeout=5.0)
            resp = json.loads(raw.decode("utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_UNREACHABLE", "message": str(exc)}
        if st != 200 or not resp.get("ok"):
            return {"schema": PEER_SCHEMA, "ok": False, "http_status": st, **resp}

        remote_nid = str(resp["node_id"])
        if remote_nid == self.identity["node_id"]:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_SELF_CONNECT", "message": "不能与自身节点配对"}
        remote_pub = str(resp["public_key_pem"]).strip() + "\n"
        if remote_nid != "nd-" + hashlib.sha256(remote_pub.encode("utf-8")).hexdigest()[:16]:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_NODE_ID_KEY_MISMATCH"}
        try:
            remote_ep = normalize_peer_endpoint(str(resp.get("endpoint") or norm_ep))
        except ValueError as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_ENDPOINT", "message": str(exc)}

        with self._lock:
            roster = self._load_roster()
            roster["peers"][remote_nid] = {
                "node_id": remote_nid,
                "alias": str(resp.get("alias") or remote_nid),
                "public_key_pem": remote_pub,
                "endpoint": remote_ep,
                "paired_at": _utc_iso(),
            }
            self._save_roster(roster)
        self._emit("peer.paired", {"node_id": remote_nid, "alias": resp.get("alias")})
        return {"schema": PEER_SCHEMA, "ok": True, "action": "connected", "peer": roster["peers"][remote_nid]}

    def revoke_peer(self, node_id: str) -> Dict[str, Any]:
        with self._lock:
            roster = self._load_roster()
            revs = list(roster.get("revoked_nodes") or [])
            if node_id and node_id not in revs:
                revs.append(node_id)
            roster["revoked_nodes"] = revs
            roster["peers"].pop(node_id, None)
            self._save_roster(roster)
        self._emit("peer.revoked", {"node_id": node_id})
        return {"schema": PEER_SCHEMA, "ok": True, "action": "revoked", "node_id": node_id, "revoked_nodes": revs}

    def _probe_peer_online(self, endpoint: str) -> bool:
        try:
            st, _, raw = _http_call(endpoint, "GET", "/v1/peer/info", timeout=P2P_PROBE_TIMEOUT_SEC)
            return st == 200 and bool(json.loads(raw.decode("utf-8", errors="replace")).get("ok"))
        except Exception:  # noqa: BLE001
            return False

    def _resolve_peer(self, target: str) -> Optional[Dict[str, Any]]:
        roster = self._load_roster()
        key = str(target or "").strip().casefold()
        for nid, p in (roster.get("peers") or {}).items():
            if not isinstance(p, Mapping):
                continue
            al = str(p.get("alias") or "").casefold()
            if key in (nid.casefold(), al, al.split("@")[0]):
                return dict(p)
        return None

    def stage_draft(self, target: str, kind: str, *, pack_id: str = "", domain_id: str = "", topic: str = "", note: str = "") -> Dict[str, Any]:
        """Safe Agent-callable draft staging (Agents can ONLY stage, NEVER push or accept)."""
        sid = "stg-" + secrets.token_hex(6)
        item = {
            "stage_id": sid,
            "target": target,
            "kind": kind,
            "pack_id": pack_id,
            "domain_id": domain_id,
            "topic": topic,
            "note": note,
            "created_at": _utc_iso(),
        }
        with self._lock:
            items = self._load_staged()
            items.append(item)
            self._save_staged(items[-32:])
        self._emit("peer.staged", item)
        return {"schema": PEER_SCHEMA, "ok": True, "action": "staged", "item": item}

    # --- CAS Delta Push (Direct P2P -> 1.5s Fallback to Relay) ---

    def _resolve_capsule_source(self, kind: str, *, domain_id: str = "", pack_id: str = "", topic: str = "", scope: str = "") -> Tuple[Path, str]:
        if kind == "pack":
            p = self.overlay_root / "packs" / pack_id
            return p, pack_id
        if kind == "domain":
            ov_p = self.overlay_root / "domains" / domain_id
            ws_p = self.ws_root / domain_id
            return (ov_p if ov_p.is_dir() else ws_p), domain_id
        if kind == "deliverable":
            did = domain_id or "GewuResearch"
            dvol = self.data_root / f"{did}-data"
            eff = str(scope or topic or "").strip()
            if eff:
                # 1. Modern scope layout: <Domain>-data/<Scope>/
                sp_dir = dvol / eff
                if sp_dir.is_dir() and not _is_link(sp_dir):
                    return sp_dir, eff
                # 2. Legacy Atlas project layout: <Domain>-data/50-projects/<topic>/
                tp_dir = dvol / "50-projects" / eff
                if tp_dir.is_dir() and not _is_link(tp_dir):
                    return tp_dir, eff
                raise FileNotFoundError(f"E_TASK_SOURCE_MISSING: 未找到任务目录 {did}-data/{eff}")
            return dvol, did
        raise ValueError(f"E_INVALID_CAPSULE_KIND: {kind!r}")

    def _sign_peer_headers(self, method_tag: str, detail: str = "") -> Dict[str, str]:
        ts_str = _utc_iso()
        nid = str(self.identity["node_id"])
        sig = self.codec.sign_bytes(
            Path(str(self.identity["private_key_path"])),
            f"peer:{method_tag}:{nid}:{ts_str}:{detail}".encode("utf-8"),
        )
        return {
            "X-Gewu-Sender-Node": nid,
            "X-Gewu-Ts": ts_str,
            "X-Gewu-Sig": sig,
        }

    def _upload_missing_chunks(
        self,
        base_url: str,
        have_path: str,
        chunk_prefix: str,
        chunk_hashes: Sequence[str],
        *,
        extra_headers: Optional[Mapping[str, str]] = None,
        sign_peer: bool = False,
        timeout: float = 15.0,
    ) -> Tuple[int, int, int]:
        """Negotiate CAS diff & upload only missing chunks. Returns (missing_cnt, wire_bytes, reused_cnt)."""
        have_body = json.dumps({"hashes": list(chunk_hashes)}).encode("utf-8")
        have_auth = self._sign_peer_headers("cas_have", hashlib.sha256(have_body).hexdigest()) if sign_peer else {}
        hdrs = {"Content-Type": "application/json", **dict(extra_headers or {}), **have_auth}
        st_h, _, raw_h = _http_call(
            base_url, "POST", have_path,
            body=have_body,
            headers=hdrs, timeout=timeout,
        )
        if st_h != 200:
            raise OSError(f"CAS have failed HTTP {st_h}: {raw_h[:200]!r}")
        missing = list(json.loads(raw_h.decode("utf-8")).get("missing") or [])
        wire_bytes = 0
        for ch_h in missing:
            comp, codec = self.chunks.get_compressed(ch_h)
            ch_auth = self._sign_peer_headers("cas_chunk", f"{ch_h}:{codec}") if sign_peer else {}
            c_hdrs = {"Content-Type": "application/octet-stream", "X-Gewu-Codec": codec, **dict(extra_headers or {}), **ch_auth}
            st_c, _, raw_c = _http_call(base_url, "POST", f"{chunk_prefix}/{ch_h}", body=comp, headers=c_hdrs, timeout=timeout)
            if st_c != 200:
                raise OSError(f"CAS chunk upload failed HTTP {st_c}: {raw_c[:200]!r}")
            wire_bytes += len(comp)
        reused = max(0, len(chunk_hashes) - len(missing))
        return len(missing), wire_bytes, reused

    def push_capsule(
        self,
        target: str,
        kind: str,
        *,
        domain_id: str = "",
        pack_id: str = "",
        topic: str = "",
        scope: str = "",
        title: str = "",
        source_override: Optional[Path] = None,
        extra_meta: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Human-approved signed CAS delta push (Direct P2P with 1.5s automatic Relay fallback)."""
        peer = self._resolve_peer(target)
        if peer is None:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_NOT_FOUND", "message": f"未在互信花名册找到同事 '{target}'"}

        eff_topic = str(scope or topic or "").strip()
        try:
            src_path = source_override if source_override is not None else self._resolve_capsule_source(kind, domain_id=domain_id, pack_id=pack_id, topic=eff_topic, scope=eff_topic)[0]
        except (FileNotFoundError, ValueError) as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_CAPSULE_SOURCE_MISSING", "message": str(exc)}
        manifest, sig_b64, stats = self.codec.pack_capsule(
            kind=kind,
            source_root=src_path,
            identity=self.identity,
            chunk_store=self.chunks,
            title=title or pack_id or eff_topic or domain_id,
            domain_id=domain_id or ("GewuResearch" if kind == "deliverable" else ""),
            pack_id=pack_id,
            topic=eff_topic,
            extra_meta=extra_meta,
        )
        envelope = {"manifest": manifest, "signature_b64": sig_b64}
        env_bytes = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        peer_ep = str(peer["endpoint"])
        chunk_hashes = list(manifest.get("chunk_hashes") or [])

        # Attempt 1: Direct P2P (1.5s online probe)
        if self._probe_peer_online(peer_ep):
            try:
                miss_cnt, wire_b, reused_cnt = self._upload_missing_chunks(
                    peer_ep, "/v1/peer/cas/have", "/v1/peer/cas/chunk", chunk_hashes,
                    sign_peer=True,
                )
                st_d, _, raw_d = _http_call(
                    peer_ep, "POST", "/v1/peer/inbox/deliver",
                    body=env_bytes,
                    headers={"Content-Type": "application/json", "X-Gewu-Sender-Node": self.identity["node_id"]},
                    timeout=15.0,
                )
                resp_d = json.loads(raw_d.decode("utf-8", errors="replace"))
                if st_d == 200 and resp_d.get("ok"):
                    em = manifest.get("extra") if isinstance(manifest.get("extra"), Mapping) else (manifest.get("extra_meta") if isinstance(manifest.get("extra_meta"), Mapping) else {})
                    b_kind = str(em.get("bundle_kind") or "").strip()
                    ev_kind = "zip_bundle" if b_kind else kind
                    kind_cn = {"files": "文件压缩包", "volume": "数据卷压缩包", "workpod": "工作舱压缩包"}.get(
                        b_kind, "交付物" if kind == "deliverable" else ("工作舱" if kind == "domain" else "技能包")
                    )
                    self._append_conv_event(str(peer["node_id"]), {
                        "msg_id": f"cap-{manifest['tx_id']}",
                        "direction": "out",
                        "kind": ev_kind,
                        "author_kind": "human",
                        "author_name": str(self.identity["alias"]),
                        "text": f"已打包并发送{kind_cn}「{em.get('zip_name') or manifest['title']}」（含 {int(em.get('item_count') or stats['file_count'])} 项）",
                        "meta": {
                            "tx_id": manifest["tx_id"],
                            "kind": kind,
                            "bundle_kind": b_kind,
                            "zip_name": str(em.get("zip_name") or ""),
                            "title": manifest["title"],
                            "domain_id": str(em.get("source_domain_id") or manifest.get("domain_id") or ""),
                            "topic": manifest.get("topic", ""),
                            "file_count": int(em.get("item_count") or stats["file_count"]),
                            "total_raw_bytes": stats["total_raw_bytes"],
                        },
                    })
                    self._emit("peer.capsule_sent", {"peer_node_id": peer["node_id"], "tx_id": manifest["tx_id"], "kind": kind})
                    return {
                        "schema": PEER_SCHEMA,
                        "ok": True,
                        "action": "push",
                        "transport": "direct_p2p",
                        "target_node_id": peer["node_id"],
                        "target_alias": peer["alias"],
                        "tx_id": manifest["tx_id"],
                        "kind": kind,
                        "total_raw_bytes": stats["total_raw_bytes"],
                        "chunks_total": len(chunk_hashes),
                        "chunks_uploaded": miss_cnt,
                        "chunks_reused": reused_cnt,
                        "wire_bytes": wire_b + len(env_bytes),
                    }
                return {"schema": PEER_SCHEMA, "ok": False, "transport": "direct_p2p", "http_status": st_d, **resp_d}
            except OSError:
                pass

        # Attempt 2: Target offline -> auto fallback to Relay mailbox
        relay_url = str(self._load_roster().get("relay_url") or self.default_relay_url or "").strip()
        if not relay_url:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_OFFLINE_NO_RELAY", "message": f"对方 '{peer['alias']}' 当前离线且未配置 Relay 邮局"}

        try:
            miss_cnt, wire_b, reused_cnt = self._upload_missing_chunks(
                relay_url, "/v1/relay/cas/have", "/v1/relay/cas/chunk", chunk_hashes,
            )
            enq_body = json.dumps({
                "recipient_node_id": peer["node_id"],
                "sender_node_id": self.identity["node_id"],
                "tx_id": manifest["tx_id"],
                "envelope": envelope,
                "ttl_days": RELAY_TTL_DAYS,
            }, ensure_ascii=False).encode("utf-8")
            st_e, _, raw_e = _http_call(
                relay_url, "POST", "/v1/relay/enqueue",
                body=enq_body, headers={"Content-Type": "application/json"}, timeout=15.0,
            )
            resp_e = json.loads(raw_e.decode("utf-8", errors="replace"))
            if st_e == 200 and resp_e.get("ok"):
                return {
                    "schema": PEER_SCHEMA,
                    "ok": True,
                    "action": "push",
                    "transport": "relay_queued",
                    "relay_url": relay_url,
                    "target_node_id": peer["node_id"],
                    "target_alias": peer["alias"],
                    "tx_id": manifest["tx_id"],
                    "kind": kind,
                    "total_raw_bytes": stats["total_raw_bytes"],
                    "chunks_total": len(chunk_hashes),
                    "chunks_uploaded": miss_cnt,
                    "chunks_reused": reused_cnt,
                    "wire_bytes": wire_b + len(enq_body),
                }
            return {"schema": PEER_SCHEMA, "ok": False, "transport": "relay_queued", "http_status": st_e, **resp_e}
        except (OSError, json.JSONDecodeError) as exc:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_RELAY_UNREACHABLE", "message": str(exc)}

    def push_zip_bundle(
        self,
        target: str,
        bundle_kind: str,
        *,
        rel_paths: Optional[Sequence[str]] = None,
        domain_id: str = "",
        scope: str = "",
        title: str = "",
        dom_mgr: Any = None,
    ) -> Dict[str, Any]:
        """Package files, a data volume/task, or a WorkPod into a `.zip` archive first, then send via signed P2P."""
        bkind = str(bundle_kind or "").strip().lower()
        if bkind not in ("files", "volume", "workpod"):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_BUNDLE_KIND", "message": "bundle_kind 仅支持 files / volume / workpod"}
        ts_slug = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        droot = self.data_root.resolve()
        item_count = 0

        with _safe_temp_dir(prefix="gewu-zip-send-") as td:
            td_p = Path(td)
            if bkind == "workpod":
                did = str(domain_id or "").strip()
                if not did:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_MISSING_DOMAIN_ID", "message": "请选择要打包发送的工作舱"}
                if dom_mgr is None:
                    dom_mgr = _load_sibling("gewu_peer_dm", "domain_manager.py")
                if dom_mgr is None:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_DOMAIN_MGR_UNAVAILABLE"}
                ok_e, _fname, zbytes, meta = dom_mgr.export_workpod_zip(self.ws_root, self.overlay_root, did)
                if not ok_e:
                    return {"schema": PEER_SCHEMA, **meta}
                zip_name = f"{ts_slug}-{self.codec._safe_slug(did, 'workpod')}-workpod.zip"
                (td_p / zip_name).write_bytes(zbytes)
                item_count = int(((meta.get("manifest") or {}).get("file_count")) or 1)
                eff_title = title or f"工作舱 · {did}"
            elif bkind == "volume":
                did = str(domain_id or "").strip()
                sc = str(scope or "").strip()
                if not did:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_MISSING_DOMAIN_ID", "message": "请选择要打包发送的数据卷或任务"}
                src_dir = (droot / f"{did}-data" / sc).resolve() if sc else (droot / f"{did}-data").resolve()
                if (droot != src_dir and droot not in src_dir.parents) or not src_dir.is_dir() or _is_link(src_dir):
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_VOLUME_NOT_FOUND", "message": f"未找到数据卷目录：{did}{('/' + sc) if sc else ''}"}
                slug = self.codec._safe_slug(sc or did, "volume")
                zip_name = f"{ts_slug}-{slug}-volume.zip"
                zip_path = td_p / zip_name
                skip_d = {".git", ".obsidian", "__pycache__", "90-system", "S10-system", "_shadows", "_rehearsals"}
                with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for cur, dnames, fnames in os.walk(src_dir, topdown=True, followlinks=False):
                        cp = Path(cur)
                        dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and dn not in skip_d and not _is_link(cp / dn)]
                        for fn in sorted(fnames):
                            if fn.startswith(".") or fn == ".DS_Store":
                                continue
                            fp = cp / fn
                            if _is_link(fp) or not fp.is_file():
                                continue
                            rel = fp.relative_to(src_dir).as_posix()
                            zf.write(fp, arcname=f"{src_dir.name}/{rel}")
                            item_count += 1
                if item_count == 0:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_EMPTY_BUNDLE", "message": "所选数据卷目录为空，无法打包发送"}
                eff_title = title or (f"任务数据卷 · {sc}" if sc else f"数据卷 · {did}-data")
            else:
                raw_rels = [str(p or "").strip().lstrip("/") for p in (rel_paths or []) if str(p or "").strip()]
                if not raw_rels:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_NO_FILES_SELECTED", "message": "请至少选择一个文件"}
                first_stem = Path(raw_rels[0]).stem if len(raw_rels) == 1 else f"{len(raw_rels)}files"
                zip_name = f"{ts_slug}-{self.codec._safe_slug(first_stem, 'files')}.zip"
                zip_path = td_p / zip_name
                seen_arcs: set = set()
                with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for rp in raw_rels[:200]:
                        if ".." in Path(rp).parts or "\\" in rp or "\x00" in rp:
                            continue
                        fp = (droot / rp).resolve()
                        if droot not in fp.parents or _is_link(fp) or not fp.exists():
                            continue
                        if fp.is_file():
                            arc = rp
                            if arc not in seen_arcs:
                                zf.write(fp, arcname=arc)
                                seen_arcs.add(arc)
                                item_count += 1
                        elif fp.is_dir():
                            for cur, dnames, fnames in os.walk(fp, topdown=True, followlinks=False):
                                cp = Path(cur)
                                dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and dn not in (".git", "90-system", "S10-system") and not _is_link(cp / dn)]
                                for fn in sorted(fnames):
                                    if fn.startswith("."):
                                        continue
                                    cfp = cp / fn
                                    if _is_link(cfp) or not cfp.is_file():
                                        continue
                                    arc = cfp.relative_to(droot).as_posix()
                                    if arc not in seen_arcs:
                                        zf.write(cfp, arcname=arc)
                                        seen_arcs.add(arc)
                                        item_count += 1
                if item_count == 0:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_EMPTY_BUNDLE", "message": "未找到可打包的有效文件"}
                eff_title = title or (Path(raw_rels[0]).name if len(raw_rels) == 1 else f"{len(raw_rels)} 个文件打包")

            res = self.push_capsule(
                target,
                "deliverable",
                domain_id=domain_id or "_share_bundle",
                topic=f"bundle:{bkind}",
                title=eff_title,
                source_override=td_p,
                extra_meta={
                    "bundle_kind": bkind,
                    "zip_name": zip_name,
                    "source_domain_id": domain_id,
                    "source_scope": scope,
                    "item_count": item_count,
                },
            )
            if res.get("ok"):
                res["bundle_kind"] = bkind
                res["zip_name"] = zip_name
                res["item_count"] = item_count
            return res

    # --- Dual-Layer Hard-Isolated Private Inbox ---

    def _run_pack_pre_audit(self, manifest: Mapping[str, Any]) -> Dict[str, Any]:
        if str(manifest.get("kind") or "") != "pack" or self.pack_mod is None:
            return {"scanned": False}
        with _safe_temp_dir(prefix="gewu-inbox-aud-") as td:
            sd = Path(td) / "pack"
            sd.mkdir(parents=True, exist_ok=True)
            for ent in (manifest.get("files") or []):
                rel = self.codec._validate_rel_path(str(ent["rel_path"]))
                self.codec._reassemble_file(ent, self.chunks, sd / rel)
            if hasattr(self.pack_mod, "audit_pack_directory"):
                return {"scanned": True, **self.pack_mod.audit_pack_directory(sd)}
            return {"scanned": False}

    def receive_envelope(self, envelope: Mapping[str, Any], *, via: str = "direct_p2p") -> Tuple[int, Dict[str, Any]]:
        """Verify sender trust + Ed25519 signature + CAS chunks, store strictly in private runtime inbox (0 bytes in /volumes)."""
        manifest = envelope.get("manifest") if isinstance(envelope.get("manifest"), Mapping) else None
        sig_b64 = str(envelope.get("signature_b64") or "").strip()
        if not manifest or not sig_b64:
            return 400, {"ok": False, "error_code": "E_INVALID_ENVELOPE"}

        sender_nid = str(manifest.get("sender_node_id") or "").strip()
        roster = self._load_roster()
        if sender_nid in (roster.get("revoked_nodes") or []):
            return 403, {"ok": False, "error_code": "E_SENDER_REVOKED", "message": "发送方节点已在部门吊销名单中"}
        peer = (roster.get("peers") or {}).get(sender_nid)
        if not isinstance(peer, Mapping):
            return 403, {"ok": False, "error_code": "E_SENDER_UNTRUSTED", "message": f"未互信节点 '{sender_nid}' 禁止投递"}

        ok_v, ec, msg = self.codec.verify_capsule(manifest, sig_b64, str(peer["public_key_pem"]), self.chunks)
        if not ok_v:
            return 403, {"ok": False, "error_code": ec, "message": msg}

        tx_id = str(manifest.get("tx_id") or "").strip()
        if not re.fullmatch(r"cap-[0-9a-f]{16}", tx_id):
            return 400, {"ok": False, "error_code": "E_INVALID_TX_ID", "message": "非法胶囊传输编号 tx_id"}
        audit_res = self._run_pack_pre_audit(manifest)
        rec_dir = (self.inbox_dir / tx_id).resolve()
        if rec_dir.parent != self.inbox_dir.resolve():
            return 400, {"ok": False, "error_code": "E_INVALID_TX_ID", "message": "tx_id 路径越界"}
        rec_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "schema": "gewu.inbox-item/v1",
            "tx_id": tx_id,
            "received_at": _utc_iso(),
            "via": via,
            "status": "pending_human_approval",
            "manifest": dict(manifest),
            "signature_b64": sig_b64,
            "audit_preview": audit_res,
        }
        _atomic_write_json(rec_dir / "envelope.json", record, mode=0o600)
        cap_kind = str(manifest.get("kind") or "deliverable")
        em = manifest.get("extra") if isinstance(manifest.get("extra"), Mapping) else (manifest.get("extra_meta") if isinstance(manifest.get("extra_meta"), Mapping) else {})
        b_kind = str(em.get("bundle_kind") or "").strip().lower()
        inbox_rel = ""
        zip_name = ""
        if b_kind in ("files", "volume", "workpod"):
            # Materialize ONLY the received .zip archive into read-only `<data_root>/分享给我/_inbox/<sender>/` (0444)
            sender_alias_s = str(manifest.get("sender_alias") or peer.get("alias") or sender_nid)
            p_inbox_dir = self._safe_peer_inbox_folder(sender_nid, alias_hint=sender_alias_s)
            for ent in (manifest.get("files") or []):
                raw_rp = str(ent.get("rel_path") or "")
                if not raw_rp.lower().endswith(".zip"):
                    continue
                safe_zn = re.sub(r"[^\w.\-\u4e00-\u9fa5]", "_", Path(raw_rp).name).lstrip(".") or f"{tx_id}.zip"
                dst_zip = (p_inbox_dir / safe_zn).resolve()
                if p_inbox_dir in dst_zip.parents:
                    if dst_zip.exists():
                        self.codec._chmod_safe(dst_zip, 0o644)
                    self.codec._reassemble_file(ent, self.chunks, dst_zip)
                    self.codec._chmod_safe(dst_zip, 0o444)
                    zip_name = safe_zn
                    inbox_rel = dst_zip.relative_to(self.data_root.resolve()).as_posix()
                    break
            kind_cn = {"files": "文件压缩包", "volume": "数据卷压缩包", "workpod": "工作舱压缩包"}.get(b_kind, "压缩包")
            self._append_conv_event(sender_nid, {
                "msg_id": f"cap-{tx_id}",
                "direction": "in",
                "kind": "zip_bundle",
                "author_kind": "human",
                "author_name": sender_alias_s,
                "text": f"发来{kind_cn}「{zip_name or manifest.get('title') or tx_id}」（含 {int(em.get('item_count') or manifest.get('file_count') or 1)} 项），已只读归档至 `分享给我/_inbox`，请选择如何处理：",
                "meta": {
                    "tx_id": tx_id,
                    "kind": cap_kind,
                    "bundle_kind": b_kind,
                    "zip_name": zip_name,
                    "inbox_rel": inbox_rel,
                    "title": manifest.get("title") or zip_name or tx_id,
                    "domain_id": str(em.get("source_domain_id") or manifest.get("domain_id") or ""),
                    "topic": manifest.get("topic") or "",
                    "file_count": int(em.get("item_count") or manifest.get("file_count") or 1),
                    "total_raw_bytes": manifest.get("total_raw_bytes") or 0,
                },
            })
            if inbox_rel:
                self._emit("workbench.file_changed", {"rel_path": inbox_rel, "source": "peer_share_inbox"})
            self._emit("peer.inbox_received", {"tx_id": tx_id, "kind": "zip_bundle", "bundle_kind": b_kind, "inbox_rel": inbox_rel, "sender_node_id": sender_nid, "sender_alias": sender_alias_s, "title": manifest.get("title"), "via": via})
            return 200, {"schema": PEER_SCHEMA, "ok": True, "tx_id": tx_id, "status": "archived_share_inbox", "inbox_rel": inbox_rel}

        self._append_conv_event(sender_nid, {
            "msg_id": f"cap-{tx_id}",
            "direction": "in",
            "kind": cap_kind,
            "author_kind": "human",
            "author_name": str(manifest.get("sender_alias") or peer.get("alias") or sender_nid),
            "text": f"发来{'交付物' if cap_kind == 'deliverable' else ('业务域' if cap_kind == 'domain' else '技能包')}「{manifest.get('title') or tx_id}」（{manifest.get('file_count') or 0} 个文件）",
            "meta": {
                "tx_id": tx_id,
                "kind": cap_kind,
                "title": manifest.get("title") or tx_id,
                "domain_id": manifest.get("domain_id") or "",
                "topic": manifest.get("topic") or "",
                "file_count": manifest.get("file_count") or 0,
                "total_raw_bytes": manifest.get("total_raw_bytes") or 0,
            },
        })
        self._emit("peer.inbox_received", {"tx_id": tx_id, "kind": manifest.get("kind"), "sender_node_id": sender_nid, "sender_alias": manifest.get("sender_alias"), "title": manifest.get("title"), "via": via})
        return 200, {"schema": PEER_SCHEMA, "ok": True, "tx_id": tx_id, "status": "pending_human_approval", "host_volume_bytes_written": 0}

    def pull_from_relay(self) -> Dict[str, Any]:
        """Pull queued capsules from Relay, fetch missing chunks, verify into private inbox, and ACK-destroy on Relay."""
        relay_url = str(self._load_roster().get("relay_url") or self.default_relay_url or "").strip()
        if not relay_url:
            return {"ok": True, "pulled": 0, "reason": "no_relay_configured"}
        ts_str = _utc_iso()
        auth_sig = self.codec.sign_bytes(
            Path(str(self.identity["private_key_path"])),
            f"pull:{self.identity['node_id']}:{ts_str}".encode("utf-8"),
        )
        hdrs = {
            "X-Gewu-Node-Id": self.identity["node_id"],
            "X-Gewu-PubKey": base64.b64encode(self.identity["public_key_pem"].encode("utf-8")).decode("ascii"),
            "X-Gewu-Ts": ts_str,
            "X-Gewu-Sig": auth_sig,
        }
        try:
            st, _, raw = _http_call(relay_url, "GET", f"/v1/relay/pull?node_id={self.identity['node_id']}", headers=hdrs, timeout=8.0)
            if st != 200:
                return {"ok": False, "http_status": st}
            items = list(json.loads(raw.decode("utf-8")).get("items") or [])
        except (OSError, json.JSONDecodeError) as exc:
            return {"ok": False, "error": str(exc)}

        pulled_ids: List[str] = []
        for it in items:
            tx_id = str(it.get("tx_id") or "")
            env = it.get("envelope") if isinstance(it.get("envelope"), Mapping) else {}
            man = env.get("manifest") if isinstance(env.get("manifest"), Mapping) else {}
            # Fetch any missing chunks from Relay before verifying
            chunks_ok = True
            for ch_h in (man.get("chunk_hashes") or []):
                ch_s = str(ch_h)
                if self.chunks.has(ch_s):
                    continue
                try:
                    st_c, hdr_c, raw_c = _http_call(relay_url, "GET", f"/v1/relay/cas/chunk/{ch_s}", timeout=15.0)
                    codec_c = hdr_c.get("X-Gewu-Codec") or hdr_c.get("x-gewu-codec") or "zstd"
                    if st_c != 200:
                        chunks_ok = False
                        break
                    ok_s, _ = self.chunks.put_compressed(ch_s, raw_c, codec_c)
                    if not ok_s:
                        chunks_ok = False
                        break
                except OSError:
                    chunks_ok = False
                    break
            if not chunks_ok:
                continue

            rc_r, _ = self.receive_envelope(env, via="relay_pull")
            if rc_r == 200:
                pulled_ids.append(tx_id)
                ack_sig = self.codec.sign_bytes(
                    Path(str(self.identity["private_key_path"])),
                    f"ack:{self.identity['node_id']}:{tx_id}".encode("utf-8"),
                )
                try:
                    _http_call(
                        relay_url, "POST", "/v1/relay/ack",
                        body=json.dumps({"node_id": self.identity["node_id"], "tx_id": tx_id, "sig": ack_sig}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Gewu-PubKey": hdrs["X-Gewu-PubKey"]},
                        timeout=5.0,
                    )
                except OSError:
                    pass
        return {"ok": True, "pulled": len(pulled_ids), "tx_ids": pulled_ids}

    def list_inbox(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not self.inbox_dir.is_dir():
            return out
        for td in sorted(self.inbox_dir.iterdir()):
            ef = td / "envelope.json"
            if not ef.is_file() or _is_link(ef):
                continue
            try:
                rec = json.loads(ef.read_text("utf-8"))
                man = rec.get("manifest") or {}
                out.append({
                    "tx_id": rec.get("tx_id"),
                    "kind": man.get("kind"),
                    "title": man.get("title"),
                    "domain_id": man.get("domain_id"),
                    "pack_id": man.get("pack_id"),
                    "topic": man.get("topic"),
                    "sender_node_id": man.get("sender_node_id"),
                    "sender_alias": man.get("sender_alias"),
                    "file_count": man.get("file_count"),
                    "total_raw_bytes": man.get("total_raw_bytes"),
                    "received_at": rec.get("received_at"),
                    "via": rec.get("via"),
                    "status": rec.get("status"),
                    "audit_preview": rec.get("audit_preview"),
                })
            except (OSError, json.JSONDecodeError):
                continue
        return out

    def list_peer_mounts(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        mr = self.data_root / "_peer-mounts"
        if not mr.is_dir() or _is_link(mr):
            return out
        for ch in sorted(mr.iterdir()):
            if not ch.is_dir() or _is_link(ch) or ch.name.startswith("."):
                continue
            op = ch / "_PEER_ORIGIN.json"
            meta: Dict[str, Any] = {"mount_name": ch.name, "mount_rel": f"_peer-mounts/{ch.name}"}
            if op.is_file() and not _is_link(op):
                try:
                    meta.update(json.loads(op.read_text("utf-8")))
                except (OSError, json.JSONDecodeError):
                    pass
            out.append(meta)
        return out

    def get_full_roster_state(self, *, probe_online: bool = True) -> Dict[str, Any]:
        roster = self._load_roster()
        reqs = self._load_friend_requests()
        inbox_items = self.list_inbox()
        all_tickets = self._load_remote_tickets()
        peers_list: List[Dict[str, Any]] = []
        for nid, p in sorted((roster.get("peers") or {}).items()):
            if not isinstance(p, Mapping):
                continue
            online = self._probe_peer_online(str(p.get("endpoint") or "")) if probe_online else False
            pending_in = sum(1 for x in inbox_items if x.get("sender_node_id") == nid and x.get("status") == "pending_human_approval")
            open_tk = sum(1 for t in all_tickets.values() if t.get("peer_node_id") == nid and t.get("direction") == "received" and t.get("status") in ("open", "in_progress"))
            peers_list.append({
                "node_id": nid,
                "alias": p.get("alias"),
                "endpoint": p.get("endpoint"),
                "paired_at": p.get("paired_at"),
                "auto_wake_agent": bool(p.get("auto_wake_agent", False)),
                "online": online,
                "status_dot": "online" if online else "offline",
                "pending_inbox_count": pending_in,
                "open_tickets_count": open_tk,
            })
        incoming_reqs = list((reqs.get("incoming") or {}).values())
        outgoing_reqs = list((reqs.get("outgoing") or {}).values())
        pending_total = (
            len(incoming_reqs)
            + sum(1 for x in inbox_items if x.get("status") == "pending_human_approval")
            + sum(1 for t in all_tickets.values() if t.get("direction") == "received" and t.get("status") == "open")
        )
        return {
            "schema": PEER_SCHEMA,
            "ok": True,
            "self": self.public_info(),
            "relay_url": roster.get("relay_url") or "",
            "revoked_nodes": list(roster.get("revoked_nodes") or []),
            "peers": peers_list,
            "friend_requests": incoming_reqs,
            "outgoing_requests": outgoing_reqs,
            "inbox": inbox_items,
            "tickets": list(all_tickets.values()),
            "pending_total": pending_total,
            "staged": self._load_staged(),
            "peer_mounts": self.list_peer_mounts(),
        }

    def accept_inbox_item(
        self,
        tx_id: str,
        *,
        mode: str = "mount",
        domains: Optional[Sequence[str]] = None,
        build_env: bool = True,
        seal_guard: Any = None,
    ) -> Dict[str, Any]:
        """Human-approved consumption of a verified private inbox item."""
        clean_tx = str(tx_id or "").strip()
        if not re.fullmatch(r"cap-[0-9a-f]{16}", clean_tx):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_TX_ID"}
        inbox_item_dir = (self.inbox_dir / clean_tx).resolve()
        if inbox_item_dir.parent != self.inbox_dir.resolve():
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_TX_ID"}
        ef = inbox_item_dir / "envelope.json"
        if not ef.is_file() or _is_link(ef):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INBOX_ITEM_NOT_FOUND"}
        rec = json.loads(ef.read_text("utf-8"))
        manifest = rec["manifest"]
        sig_b64 = rec["signature_b64"]
        sender_nid = str(manifest.get("sender_node_id") or "")
        roster = self._load_roster()
        peer = (roster.get("peers") or {}).get(sender_nid)
        if not isinstance(peer, Mapping) or sender_nid in (roster.get("revoked_nodes") or []):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_SENDER_UNTRUSTED"}

        ok_v, ec, msg = self.codec.verify_capsule(manifest, sig_b64, str(peer["public_key_pem"]), self.chunks)
        if not ok_v:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": ec, "message": msg}

        kind = str(manifest["kind"])
        if kind == "domain":
            res = self.codec.apply_domain_capsule(self.overlay_root, manifest, self.chunks)
        elif kind == "pack":
            if self.pack_mod is None:
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PACK_UNAVAILABLE"}
            res = self.codec.apply_pack_capsule(
                self.ws_root, self.data_root, self.overlay_root, self.runtime_root,
                manifest, self.chunks, self.pack_mod, domains=domains, build_env=build_env,
            )
        elif kind == "deliverable":
            if mode == "clone":
                res = self.codec.apply_deliverable_clone(self.data_root, manifest, self.chunks)
            elif mode == "ingraft":
                if self.daemon_mod is None:
                    return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_DAEMON_MOD_UNAVAILABLE"}
                sg = seal_guard
                dom_info: Dict[str, Any] = {"domain_id": manifest.get("domain_id") or "GewuResearch", "directory": manifest.get("domain_id") or "GewuResearch", "cli_alias": "research"}
                gw_m = self.daemon_mod._load_mod("gewu_peer_gw", self.ws_root / "gewu")
                doms = list(gw_m._discover_domains(self.ws_root)) if gw_m is not None else []
                if sg is None:
                    sg = self.daemon_mod.VolumeSealGuard(self.ws_root, self.data_root, self.runtime_root, self.overlay_root)
                    sg.register_domains(doms)
                for d in doms:
                    if str(d.get("domain_id") or d.get("directory") or "").casefold() == str(manifest.get("domain_id") or "GewuResearch").casefold():
                        dom_info = dict(d)
                        break
                res = self.codec.apply_deliverable_ingraft(
                    self.ws_root, self.data_root, manifest, self.chunks, self.daemon_mod, sg, dom_info
                )
            else:
                res = self.codec.apply_deliverable_mount(self.data_root, manifest, self.chunks)
        else:
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_CAPSULE_KIND"}

        if res.get("ok"):
            if mode in ("ingraft", "clone") or kind in ("pack", "domain"):
                shutil.rmtree(inbox_item_dir, ignore_errors=True)
            else:
                rec["status"] = "mounted_readonly"
                _atomic_write_json(ef, rec, mode=0o600)
            self._emit("peer.accepted", {"tx_id": clean_tx, "kind": kind, "mode": mode, "result": res})
        return {"schema": PEER_SCHEMA, **res}

    def reject_inbox_item(self, tx_id: str) -> Dict[str, Any]:
        clean_tx = str(tx_id or "").strip()
        if not re.fullmatch(r"cap-[0-9a-f]{16}", clean_tx):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_TX_ID"}
        target = (self.inbox_dir / clean_tx).resolve()
        if target.parent != self.inbox_dir.resolve() or not target.is_dir() or _is_link(target):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INBOX_ITEM_NOT_FOUND"}
        shutil.rmtree(target, ignore_errors=True)
        self._emit("peer.rejected", {"tx_id": clean_tx})
        return {"schema": PEER_SCHEMA, "ok": True, "action": "rejected", "tx_id": clean_tx}

    # --- Single-Task Sharing & Discovery Plaza (Online Peers + NAS Shared Library) ---

    def _load_shares(self) -> List[Dict[str, Any]]:
        if self.shares_path.is_file() and not _is_link(self.shares_path):
            try:
                obj = json.loads(self.shares_path.read_text("utf-8"))
                if isinstance(obj, list):
                    return [dict(x) for x in obj if isinstance(x, Mapping)]
            except (OSError, json.JSONDecodeError):
                pass
        return []

    def _save_shares(self, items: Sequence[Mapping[str, Any]]) -> None:
        _atomic_write_json(self.shares_path, [dict(x) for x in items], mode=0o600)

    def list_my_shares(self, *, only_online: bool = False) -> List[Dict[str, Any]]:
        items = self._load_shares()
        if only_online:
            return [x for x in items if str(x.get("share_mode") or "online") in ("online", "both")]
        return items

    def share_task(
        self,
        *,
        domain_id: str,
        topic: str = "",
        scope: str = "",
        title: str = "",
        share_mode: str = "online",
    ) -> Dict[str, Any]:
        eff_dom = str(domain_id or "GewuResearch").strip()
        eff_topic = str(topic or scope or "").strip()
        eff_title = str(title or eff_topic or eff_dom).strip()
        mode = str(share_mode or "online").strip().lower()
        if mode not in ("online", "nas", "both"):
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_SHARE_MODE"}

        src_path, _ = self._resolve_capsule_source("deliverable", domain_id=eff_dom, topic=eff_topic)
        if not src_path.is_dir():
            return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_TASK_SOURCE_MISSING", "message": f"未找到任务目录：{eff_dom}/{eff_topic}"}

        share_id = "shr-" + hashlib.sha256(f"{self.identity['node_id']}:{eff_dom}:{eff_topic}".encode("utf-8")).hexdigest()[:12]
        nas_entry = ""
        file_count = 0

        if mode in ("nas", "both"):
            manifest, sig_b64, stats = self.codec.pack_capsule(
                kind="deliverable",
                source_root=src_path,
                identity=self.identity,
                chunk_store=self.chunks,
                title=eff_title,
                domain_id=eff_dom,
                topic=eff_topic or eff_dom,
            )
            file_count = int(stats.get("file_count") or 0)
            sender_slug = self.codec._safe_slug(str(self.identity["alias"]).split("@")[0], "peer")
            topic_slug = self.codec._safe_slug(eff_topic or eff_dom, "task")
            nas_entry = f"{sender_slug}__{topic_slug}"
            self.nas_dir.mkdir(parents=True, exist_ok=True)
            dst_dir = (self.nas_dir / nas_entry).resolve()
            if self.nas_dir not in dst_dir.parents:
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_NAS_PATH_INVALID"}
            if dst_dir.exists():
                for cur, _, fns in os.walk(dst_dir):
                    self.codec._chmod_safe(Path(cur), 0o755)
                    for fn in fns:
                        self.codec._chmod_safe(Path(cur) / fn, 0o644)
                shutil.rmtree(dst_dir)
            dst_dir.mkdir(parents=True, exist_ok=True)
            for ent in (manifest.get("files") or []):
                rel = self.codec._validate_rel_path(str(ent["rel_path"]))
                self.codec._reassemble_file(ent, self.chunks, dst_dir / rel)
            cat_meta = {
                "schema": "gewu.nas-share/v1",
                "share_id": share_id,
                "nas_entry": nas_entry,
                "title": eff_title,
                "domain_id": eff_dom,
                "topic": eff_topic or eff_dom,
                "sender_node_id": self.identity["node_id"],
                "sender_alias": self.identity["alias"],
                "tx_id": manifest["tx_id"],
                "file_count": file_count,
                "total_raw_bytes": stats.get("total_raw_bytes", 0),
                "signature_b64": sig_b64,
                "shared_at": _utc_iso(),
            }
            _atomic_write_json(dst_dir / "_NAS_CATALOG.json", cat_meta, mode=0o444)
            for cur, _, fns in os.walk(dst_dir):
                for fn in fns:
                    self.codec._chmod_safe(Path(cur) / fn, 0o444)

        rec = {
            "share_id": share_id,
            "domain_id": eff_dom,
            "topic": eff_topic,
            "title": eff_title,
            "share_mode": mode,
            "nas_entry": nas_entry,
            "sender_node_id": self.identity["node_id"],
            "sender_alias": self.identity["alias"],
            "file_count": file_count,
            "shared_at": _utc_iso(),
        }
        with self._lock:
            items = [x for x in self._load_shares() if x.get("share_id") != share_id]
            items.append(rec)
            self._save_shares(items)
        self._emit("peer.shared", rec)
        return {"schema": PEER_SCHEMA, "ok": True, "action": "shared", "item": rec}

    def unshare_task(self, share_id: str) -> Dict[str, Any]:
        removed = None
        with self._lock:
            items = self._load_shares()
            kept = []
            for x in items:
                if x.get("share_id") == share_id:
                    removed = x
                else:
                    kept.append(x)
            self._save_shares(kept)
        if removed and removed.get("nas_entry"):
            nd = (self.nas_dir / str(removed["nas_entry"])).resolve()
            if self.nas_dir in nd.parents and nd.is_dir():
                for cur, _, fns in os.walk(nd):
                    self.codec._chmod_safe(Path(cur), 0o755)
                    for fn in fns:
                        self.codec._chmod_safe(Path(cur) / fn, 0o644)
                shutil.rmtree(nd, ignore_errors=True)
        return {"schema": PEER_SCHEMA, "ok": removed is not None, "action": "unshared", "share_id": share_id}

    def list_discovery_plaza(self) -> Dict[str, Any]:
        """Aggregate Discovery Plaza: (1) Online peers' live shared tasks + (2) NAS shared library."""
        roster = self._load_roster()
        online_tasks: List[Dict[str, Any]] = []
        for nid, p in sorted((roster.get("peers") or {}).items()):
            if not isinstance(p, Mapping):
                continue
            ep = str(p.get("endpoint") or "")
            if not ep:
                continue
            try:
                st, _, raw = _http_call(
                    ep, "GET", "/v1/peer/catalog",
                    headers=self._sign_peer_headers("catalog"),
                    timeout=P2P_PROBE_TIMEOUT_SEC,
                )
                if st == 200:
                    cat = json.loads(raw.decode("utf-8", errors="replace"))
                    for it in (cat.get("items") or []):
                        if isinstance(it, Mapping):
                            online_tasks.append({
                                **dict(it),
                                "source_type": "online",
                                "peer_node_id": nid,
                                "peer_alias": p.get("alias") or nid,
                                "peer_endpoint": ep,
                            })
            except Exception:  # noqa: BLE001
                continue

        nas_tasks: List[Dict[str, Any]] = []
        if self.nas_dir.is_dir() and not _is_link(self.nas_dir):
            for ch in sorted(self.nas_dir.iterdir()):
                cf = ch / "_NAS_CATALOG.json"
                if not ch.is_dir() or _is_link(ch) or not cf.is_file() or _is_link(cf):
                    continue
                try:
                    meta = json.loads(cf.read_text("utf-8"))
                    if isinstance(meta, Mapping):
                        nas_tasks.append({**dict(meta), "source_type": "nas", "nas_entry": ch.name})
                except (OSError, json.JSONDecodeError):
                    continue

        return {
            "schema": "gewu.peer-plaza/v1",
            "ok": True,
            "online_tasks": online_tasks,
            "nas_tasks": nas_tasks,
            "my_shares": self.list_my_shares(),
        }

    def pull_shared_task(
        self,
        *,
        source_type: str,
        peer_node_id: str = "",
        share_id: str = "",
        nas_entry: str = "",
    ) -> Dict[str, Any]:
        if source_type == "nas":
            ne = str(nas_entry or "").strip().strip("/")
            if not ne or "/" in ne or ".." in ne:
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_NAS_ENTRY"}
            raw_src = self.nas_dir / ne
            if _is_link(raw_src):
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_NAS_SYMLINK_FORBIDDEN", "message": "禁止挂载含符号链接的共享目录"}
            src = raw_src.resolve()
            if self.nas_dir.resolve() not in src.parents or not src.is_dir():
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_NAS_ENTRY_NOT_FOUND"}
            for cur_s, d_s, f_s in os.walk(src, topdown=True, followlinks=False):
                cp_s = Path(cur_s)
                for dn_s in d_s:
                    if _is_link(cp_s / dn_s):
                        return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_NAS_SYMLINK_FORBIDDEN", "message": f"共享目录内禁止符号链接子目录：{dn_s}"}
                for fn_s in f_s:
                    if _is_link(cp_s / fn_s):
                        return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_NAS_SYMLINK_FORBIDDEN", "message": f"共享目录内禁止符号链接文件：{fn_s}"}
            mounts_root = (self.data_root / "_peer-mounts").resolve()
            mounts_root.mkdir(parents=True, exist_ok=True)
            dst = (mounts_root / ne).resolve()
            if mounts_root not in dst.parents:
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_MOUNT_TRAVERSAL"}
            if dst.exists():
                for cur, _, fns in os.walk(dst):
                    self.codec._chmod_safe(Path(cur), 0o755)
                    for fn in fns:
                        self.codec._chmod_safe(Path(cur) / fn, 0o644)
                shutil.rmtree(dst)
            shutil.copytree(src, dst, symlinks=False)
            cf = dst / "_NAS_CATALOG.json"
            orig = json.loads(cf.read_text("utf-8")) if cf.is_file() else {}
            _atomic_write_json(dst / "_PEER_ORIGIN.json", {
                "schema": "gewu.peer-mount-origin/v1",
                "sender_alias": orig.get("sender_alias") or ne.split("__")[0],
                "topic": orig.get("topic") or ne,
                "title": orig.get("title") or ne,
                "via": "nas_shared",
                "mounted_at": _utc_iso(),
                "file_count": orig.get("file_count", 0),
                "readonly_mode": "0444",
            }, mode=0o444)
            dirs_s: List[Path] = []
            for cur, _, fns in os.walk(dst, topdown=True):
                cp = Path(cur)
                for fn in fns:
                    self.codec._chmod_safe(cp / fn, 0o444)
                dirs_s.append(cp)
            for dp in reversed(dirs_s):
                self.codec._chmod_safe(dp, 0o555)
            self._emit("peer.accepted", {"source": "nas", "mount_rel": f"_peer-mounts/{ne}"})
            return {"schema": PEER_SCHEMA, "ok": True, "action": "mount_nas", "mount_rel": f"_peer-mounts/{ne}"}

        if source_type == "online":
            peer = self._resolve_peer(peer_node_id)
            if peer is None:
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_NOT_FOUND"}
            body = json.dumps({"share_id": share_id, "requester_node_id": self.identity["node_id"]}).encode("utf-8")
            try:
                st, _, raw = _http_call(
                    str(peer["endpoint"]), "POST", "/v1/peer/catalog/request",
                    body=body,
                    headers={"Content-Type": "application/json", **self._sign_peer_headers("catalog_request", hashlib.sha256(body).hexdigest())},
                    timeout=15.0,
                )
                return json.loads(raw.decode("utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError) as exc:
                return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_PEER_UNREACHABLE", "message": str(exc)}

        return {"schema": PEER_SCHEMA, "ok": False, "error_code": "E_INVALID_SOURCE_TYPE"}


# ---------------------------------------------------------------------------
# P2P Node HTTP Server (:18766)
# ---------------------------------------------------------------------------

class _PeerHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr: Tuple[str, int], mgr: PeerManager) -> None:
        self.mgr = mgr
        super().__init__(addr, _PeerHandler)


class _PeerHandler(BaseHTTPRequestHandler):
    server: _PeerHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, obj: Mapping[str, Any]) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _verify_signed_peer(self, method_tag: str, detail: str = "") -> Optional[str]:
        sender = str(self.headers.get("X-Gewu-Sender-Node") or "").strip()
        ts_str = str(self.headers.get("X-Gewu-Ts") or "").strip()
        sig_s = str(self.headers.get("X-Gewu-Sig") or "").strip()
        roster = self.server.mgr._load_roster()
        peer = (roster.get("peers") or {}).get(sender)
        if not isinstance(peer, Mapping) or sender in (roster.get("revoked_nodes") or []):
            self._send_json(403, {"ok": False, "error_code": "E_SENDER_UNTRUSTED"})
            return None
        if not ts_str or not sig_s:
            self._send_json(403, {"ok": False, "error_code": "E_PEER_SIGNATURE_REQUIRED"})
            return None
        try:
            ts_dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            if abs((_utc_now() - ts_dt).total_seconds()) > 300:
                self._send_json(403, {"ok": False, "error_code": "E_TIMESTAMP_SKEW"})
                return None
        except ValueError:
            self._send_json(403, {"ok": False, "error_code": "E_INVALID_TIMESTAMP"})
            return None
        if not self.server.mgr.codec.verify_bytes(
            str(peer["public_key_pem"]),
            f"peer:{method_tag}:{sender}:{ts_str}:{detail}".encode("utf-8"),
            sig_s,
        ):
            self._send_json(403, {"ok": False, "error_code": "E_BAD_SIGNATURE"})
            return None
        return sender

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path in ("/v1/peer/info", "/healthz"):
            self._send_json(200, self.server.mgr.public_info())
            return
        if parsed.path == "/v1/peer/catalog":
            if not self._verify_signed_peer("catalog"):
                return
            self._send_json(200, {"schema": PEER_SCHEMA, "ok": True, "node_id": self.server.mgr.identity["node_id"], "alias": self.server.mgr.identity["alias"], "items": self.server.mgr.list_my_shares(only_online=True)})
            return
        self._send_json(404, {"ok": False, "error_code": "E_NOT_FOUND"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            clen = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send_json(400, {"ok": False, "error_code": "E_INVALID_CONTENT_LENGTH"})
            return
        if clen < 0 or clen > 32 * 1024 * 1024:
            self._send_json(413, {"ok": False, "error_code": "E_BODY_TOO_LARGE"})
            return
        raw = self.rfile.read(clen) if clen > 0 else b""

        if parsed.path == "/v1/peer/connect":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            st, pl = self.server.mgr.accept_connect_request(body)
            self._send_json(st, pl)
            return

        if parsed.path == "/v1/peer/friend-request":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            st, pl = self.server.mgr.receive_friend_request(body)
            self._send_json(st, pl)
            return

        if parsed.path == "/v1/peer/friend-accept":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            st, pl = self.server.mgr.receive_friend_accept(body)
            self._send_json(st, pl)
            return

        if parsed.path == "/v1/peer/chat/send":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            st, pl = self.server.mgr.receive_chat_message(body)
            self._send_json(st, pl)
            return

        if parsed.path == "/v1/peer/ticket/receive":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            st, pl = self.server.mgr.receive_remote_ticket(body)
            self._send_json(st, pl)
            return

        if parsed.path == "/v1/peer/ticket/sync":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            st, pl = self.server.mgr.receive_remote_ticket_sync(body)
            self._send_json(st, pl)
            return

        if parsed.path == "/v1/peer/cas/have":
            if not self._verify_signed_peer("cas_have", hashlib.sha256(raw).hexdigest()):
                return
            try:
                hashes = list((json.loads(raw.decode("utf-8")) or {}).get("hashes") or [])
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            if len(hashes) > _MAX_CAS_HAVE_HASHES:
                self._send_json(400, {"ok": False, "error_code": "E_TOO_MANY_HASHES", "message": f"单次协商分块数超出上限 {_MAX_CAS_HAVE_HASHES}"})
                return
            missing = [str(h) for h in hashes if not self.server.mgr.chunks.has(str(h))]
            self._send_json(200, {"ok": True, "missing": missing})
            return

        if parsed.path.startswith("/v1/peer/cas/chunk/"):
            ch_h = parsed.path.rsplit("/", 1)[-1].strip()
            codec = str(self.headers.get("X-Gewu-Codec") or "zstd").strip().lower()
            if not self._verify_signed_peer("cas_chunk", f"{ch_h}:{codec}"):
                return
            ok_c, msg_c = self.server.mgr.chunks.put_compressed(ch_h, raw, codec)
            self._send_json(200 if ok_c else 400, {"ok": ok_c, "hash": ch_h, "detail": msg_c})
            return

        if parsed.path == "/v1/peer/inbox/deliver":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            st, pl = self.server.mgr.receive_envelope(body, via="direct_p2p")
            self._send_json(st, pl)
            return

        if parsed.path == "/v1/peer/catalog/request":
            sender = self._verify_signed_peer("catalog_request", hashlib.sha256(raw).hexdigest())
            if not sender:
                return
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            sid = str(body.get("share_id") or "").strip()
            item = next((x for x in self.server.mgr.list_my_shares(only_online=True) if x.get("share_id") == sid), None)
            if item is None:
                self._send_json(404, {"ok": False, "error_code": "E_SHARE_NOT_FOUND"})
                return
            res = self.server.mgr.push_capsule(
                sender, "deliverable",
                domain_id=str(item.get("domain_id") or "GewuResearch"),
                topic=str(item.get("topic") or ""),
                title=str(item.get("title") or ""),
            )
            self._send_json(200 if res.get("ok") else 400, res)
            return

        self._send_json(404, {"ok": False, "error_code": "E_NOT_FOUND"})


# ---------------------------------------------------------------------------
# Same-Image Lightweight Relay Mailbox Server (--mode=relay :18767)
# ---------------------------------------------------------------------------

class RelayStore:
    """Stateless-to-vaults store-and-forward mailbox (CAS chunks + 7-day TTL queues)."""

    def __init__(self, store_root: Path) -> None:
        self.store_root = store_root.resolve()
        self.codec = _load_sibling("gewu_relay_codec", "capsule_codec.py")
        if self.codec is None:
            raise RuntimeError("E_CODEC_MISSING")
        self.chunks = self.codec.CASChunkStore(self.store_root / "chunks")
        self.queues_dir = self.store_root / "queues"
        self.queues_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    @staticmethod
    def _is_valid_node_id(node_id: str) -> bool:
        return bool(re.fullmatch(r"nd-[0-9a-f]{16}", str(node_id or "").strip()))

    @staticmethod
    def _is_valid_tx_id(tx_id: str) -> bool:
        return bool(re.fullmatch(r"cap-[0-9a-f]{16}", str(tx_id or "").strip()))

    _MAX_QUEUE_PER_NODE = 256

    def enqueue(self, payload: Mapping[str, Any]) -> Dict[str, Any]:
        rcpt = str(payload.get("recipient_node_id") or "").strip()
        tx_id = str(payload.get("tx_id") or "").strip()
        env = payload.get("envelope")
        ttl_days = max(1, min(30, int(payload.get("ttl_days") or RELAY_TTL_DAYS)))
        if not self._is_valid_node_id(rcpt) or not self._is_valid_tx_id(tx_id) or not isinstance(env, Mapping):
            return {"ok": False, "error_code": "E_INVALID_ENQUEUE"}
        now_dt = _utc_now()
        exp = _utc_iso(now_dt + timedelta(days=ttl_days))
        qdir = (self.queues_dir / rcpt).resolve()
        if qdir.parent != self.queues_dir.resolve():
            return {"ok": False, "error_code": "E_INVALID_ENQUEUE"}
        qdir.mkdir(parents=True, exist_ok=True)
        dst_fp = (qdir / f"{tx_id}.json").resolve()
        if dst_fp.parent != qdir:
            return {"ok": False, "error_code": "E_INVALID_ENQUEUE"}
        rec = {
            "tx_id": tx_id,
            "recipient_node_id": rcpt,
            "sender_node_id": str(payload.get("sender_node_id") or ""),
            "queued_at": _utc_iso(now_dt),
            "expires_at": exp,
            "envelope": dict(env),
        }
        with self._lock:
            live_files: List[Path] = []
            for fp in sorted(qdir.glob("*.json")):
                if fp == dst_fp:
                    continue
                try:
                    ex_rec = json.loads(fp.read_text("utf-8"))
                    ex_dt = datetime.fromisoformat(str(ex_rec.get("expires_at") or "").replace("Z", "+00:00"))
                    if now_dt > ex_dt:
                        fp.unlink(missing_ok=True)
                        continue
                except (OSError, json.JSONDecodeError, ValueError):
                    fp.unlink(missing_ok=True)
                    continue
                live_files.append(fp)
            if len(live_files) >= self._MAX_QUEUE_PER_NODE:
                return {"ok": False, "error_code": "E_RELAY_QUEUE_FULL", "message": f"目标节点待拉取队列已满（>={self._MAX_QUEUE_PER_NODE}）"}
            _atomic_write_json(dst_fp, rec, mode=0o600)
        return {"schema": RELAY_SCHEMA, "ok": True, "action": "enqueued", "tx_id": tx_id, "recipient_node_id": rcpt, "expires_at": exp}

    def pull(self, node_id: str) -> List[Dict[str, Any]]:
        if not self._is_valid_node_id(node_id):
            return []
        qdir = (self.queues_dir / node_id).resolve()
        if qdir.parent != self.queues_dir.resolve() or not qdir.is_dir():
            return []
        now = _utc_now()
        items: List[Dict[str, Any]] = []
        with self._lock:
            for fp in sorted(qdir.glob("*.json")):
                try:
                    rec = json.loads(fp.read_text("utf-8"))
                    exp = datetime.fromisoformat(str(rec.get("expires_at") or "").replace("Z", "+00:00"))
                    if now > exp:
                        fp.unlink(missing_ok=True)
                        continue
                    items.append(rec)
                except (OSError, json.JSONDecodeError, ValueError):
                    continue
        return items

    def ack(self, node_id: str, tx_id: str) -> bool:
        if not self._is_valid_node_id(node_id) or not self._is_valid_tx_id(tx_id):
            return False
        qdir = (self.queues_dir / node_id).resolve()
        if qdir.parent != self.queues_dir.resolve():
            return False
        fp = (qdir / f"{tx_id}.json").resolve()
        if fp.parent != qdir:
            return False
        with self._lock:
            if fp.is_file() and not _is_link(fp):
                fp.unlink(missing_ok=True)
                return True
        return False


class _RelayHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr: Tuple[str, int], store: RelayStore) -> None:
        self.store = store
        super().__init__(addr, _RelayHandler)


class _RelayHandler(BaseHTTPRequestHandler):
    server: _RelayHTTPServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, obj: Mapping[str, Any]) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            self._send_json(200, {"schema": RELAY_SCHEMA, "ok": True, "mode": "relay", "uid": os.getuid() if hasattr(os, "getuid") else 0, "ts": _utc_iso()})
            return

        if parsed.path.startswith("/v1/relay/cas/chunk/"):
            ch_h = parsed.path.rsplit("/", 1)[-1].strip()
            try:
                comp, codec = self.server.store.chunks.get_compressed(ch_h)
            except FileNotFoundError:
                self._send_json(404, {"ok": False, "error_code": "E_CHUNK_MISSING"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("X-Gewu-Codec", codec)
            self.send_header("Content-Length", str(len(comp)))
            self.end_headers()
            self.wfile.write(comp)
            return

        if parsed.path == "/v1/relay/pull":
            qs = parse_qs(parsed.query)
            nid = str((qs.get("node_id") or [""])[0]).strip()
            pub_b64 = str(self.headers.get("X-Gewu-PubKey") or "").strip()
            ts_str = str(self.headers.get("X-Gewu-Ts") or "").strip()
            sig_s = str(self.headers.get("X-Gewu-Sig") or "").strip()
            if not nid or not pub_b64 or not ts_str or not sig_s:
                self._send_json(403, {"ok": False, "error_code": "E_RELAY_AUTH_REQUIRED"})
                return
            if not _check_ts_fresh(ts_str):
                self._send_json(403, {"ok": False, "error_code": "E_TIMESTAMP_EXPIRED", "message": "中继拉取请求时间戳已过期"})
                return
            try:
                pub_pem = base64.b64decode(pub_b64, validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                self._send_json(403, {"ok": False, "error_code": "E_INVALID_PUBKEY"})
                return
            if nid != "nd-" + hashlib.sha256((pub_pem.strip() + "\n").encode("utf-8")).hexdigest()[:16]:
                self._send_json(403, {"ok": False, "error_code": "E_NODE_ID_KEY_MISMATCH"})
                return
            if not self.server.store.codec.verify_bytes(pub_pem, f"pull:{nid}:{ts_str}".encode("utf-8"), sig_s):
                self._send_json(403, {"ok": False, "error_code": "E_RELAY_BAD_SIG"})
                return
            items = self.server.store.pull(nid)
            self._send_json(200, {"schema": RELAY_SCHEMA, "ok": True, "node_id": nid, "count": len(items), "items": items})
            return

        self._send_json(404, {"ok": False, "error_code": "E_NOT_FOUND"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            clen = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send_json(400, {"ok": False, "error_code": "E_INVALID_CONTENT_LENGTH"})
            return
        if clen < 0 or clen > 32 * 1024 * 1024:
            self._send_json(413, {"ok": False, "error_code": "E_BODY_TOO_LARGE"})
            return
        raw = self.rfile.read(clen) if clen > 0 else b""

        if parsed.path == "/v1/relay/cas/have":
            try:
                hashes = list((json.loads(raw.decode("utf-8")) or {}).get("hashes") or [])
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            if len(hashes) > _MAX_CAS_HAVE_HASHES:
                self._send_json(400, {"ok": False, "error_code": "E_TOO_MANY_HASHES", "message": f"单次协商分块数超出上限 {_MAX_CAS_HAVE_HASHES}"})
                return
            missing = [str(h) for h in hashes if not self.server.store.chunks.has(str(h))]
            self._send_json(200, {"ok": True, "missing": missing})
            return

        if parsed.path.startswith("/v1/relay/cas/chunk/"):
            ch_h = parsed.path.rsplit("/", 1)[-1].strip()
            codec = str(self.headers.get("X-Gewu-Codec") or "zstd").strip().lower()
            ok_c, msg_c = self.server.store.chunks.put_compressed(ch_h, raw, codec)
            self._send_json(200 if ok_c else 400, {"ok": ok_c, "hash": ch_h, "detail": msg_c})
            return

        if parsed.path == "/v1/relay/enqueue":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            pl = self.server.store.enqueue(body)
            self._send_json(200 if pl.get("ok") else 400, pl)
            return

        if parsed.path == "/v1/relay/ack":
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON"})
                return
            nid = str(body.get("node_id") or "").strip()
            tx_id = str(body.get("tx_id") or "").strip()
            sig_s = str(body.get("sig") or "").strip()
            pub_b64 = str(self.headers.get("X-Gewu-PubKey") or "").strip()
            if not RelayStore._is_valid_node_id(nid) or not RelayStore._is_valid_tx_id(tx_id) or not sig_s or not pub_b64:
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_ACK"})
                return
            try:
                pub_pem = base64.b64decode(pub_b64, validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                self._send_json(403, {"ok": False, "error_code": "E_INVALID_PUBKEY"})
                return
            if nid != "nd-" + hashlib.sha256((pub_pem.strip() + "\n").encode("utf-8")).hexdigest()[:16]:
                self._send_json(403, {"ok": False, "error_code": "E_NODE_ID_KEY_MISMATCH"})
                return
            if not self.server.store.codec.verify_bytes(pub_pem, f"ack:{nid}:{tx_id}".encode("utf-8"), sig_s):
                self._send_json(403, {"ok": False, "error_code": "E_RELAY_BAD_SIG"})
                return
            removed = self.server.store.ack(nid, tx_id)
            self._send_json(200, {"schema": RELAY_SCHEMA, "ok": True, "acked": removed, "tx_id": tx_id})
            return

        self._send_json(404, {"ok": False, "error_code": "E_NOT_FOUND"})


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    mode = "peer"
    host = "0.0.0.0"
    port = 0
    store_dir = Path(os.environ.get("GEWU_RELAY_STORE") or "/relay-store")
    i = 0
    while i < len(args):
        tok = args[i]
        if tok.startswith("--mode="):
            mode = tok.split("=", 1)[1].strip().lower()
            i += 1
        elif tok == "--mode" and i + 1 < len(args):
            mode = args[i + 1].strip().lower()
            i += 2
        elif tok == "--host" and i + 1 < len(args):
            host = args[i + 1].strip()
            i += 2
        elif tok == "--port" and i + 1 < len(args):
            port = int(args[i + 1])
            i += 2
        elif tok == "--store" and i + 1 < len(args):
            store_dir = Path(args[i + 1])
            i += 2
        else:
            i += 1

    if mode == "relay":
        eff_port = port or DEFAULT_RELAY_PORT
        store = RelayStore(store_dir)
        srv = _RelayHTTPServer((host, eff_port), store)
        sys.stderr.write(json.dumps({"schema": RELAY_SCHEMA, "event": "listening", "mode": "relay", "host": host, "port": eff_port, "store": str(store.store_root)}, ensure_ascii=False) + "\n")
        sys.stderr.flush()
        try:
            srv.serve_forever(poll_interval=0.25)
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0

    eff_port = port or DEFAULT_PEER_PORT
    ws_root = Path(os.environ.get("GEWU_DOMAIN_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    in_container = Path("/.dockerenv").is_file()
    data_root = Path(os.environ.get("GEWU_DATA_ROOT") or ("/volumes" if in_container else str(ws_root / "volumes"))).resolve()
    overlay_root = Path(os.environ.get("GEWU_OVERLAY_ROOT") or (data_root / ".gewu")).resolve()
    runtime_root = Path(os.environ.get("GEWU_RUNTIME_ROOT") or ("/opt/gewu/runtime" if in_container else str(ws_root / ".runtime"))).resolve()

    mgr = PeerManager(ws_root, data_root, overlay_root, runtime_root, peer_port=eff_port)
    stop_evt = threading.Event()

    def _relay_poller() -> None:
        while not stop_evt.wait(2.0):
            try:
                mgr.pull_from_relay()
            except Exception:  # noqa: BLE001
                pass

    poller = threading.Thread(target=_relay_poller, daemon=True)
    poller.start()

    srv = _PeerHTTPServer((host, eff_port), mgr)
    sys.stderr.write(json.dumps({"schema": PEER_SCHEMA, "event": "listening", "mode": "peer", "host": host, "port": eff_port, "node_id": mgr.identity["node_id"], "alias": mgr.identity["alias"]}, ensure_ascii=False) + "\n")
    sys.stderr.flush()
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        stop_evt.set()
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
