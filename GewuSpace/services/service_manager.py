#!/usr/bin/env python3
"""GewuSpace Unified Resident Daemon & Service Supervisor (`gewud` · `./gewu.command space service ...`).

Implements Option 2A: a single lightweight background Python host process (`gewud`) managing plugin sub-services:
1. `rpc` (`gewu_daemon`): local warm CLI/MCP RPC channel (`127.0.0.1:<rpc_port>`, token in `.runtime/services/cli-session.token`)
2. `harness` (`harness_bridge`): Copilot session pool, OpenCode watcher, Stream Watchdog, Copilot audit ledger
3. `scheduler` (`task_automation`): 15s periodic cron/interval task scheduler, cross-domain ticket relay, 7-day cold archive
   — runs 100% independently in headless mode without requiring `GewuWeb` to be open or even installed!
4. `peer` (`gewu_peer`): optional `:18766` LAN P2P collaboration listener (`--no-peer` disables)

State & observability:
- Service registry: `.runtime/services/gewud.json` & `.runtime/services/web.json` (`0600` atomic)
- Rotating logs: `.runtime/logs/gewud.log` (5 MB max -> `gewud.log.1`)
"""
from __future__ import annotations

import argparse
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import importlib.util
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlparse

SERVICE_SCHEMA = "gewu.space-service/v1"
MAX_LOG_BYTES = 5 * 1024 * 1024


def _utc_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def _load_module(cache_name: str, ws_root: Path, filename: str) -> Any:
    if cache_name in sys.modules:
        return sys.modules[cache_name]
    cands = (
        ws_root / "GewuSpace/services" / filename,
        ws_root / "GewuSpace/tools" / filename,
        ws_root / "GewuWeb" / filename,
    )
    p = next((c for c in cands if c.is_file() and not _is_link(c)), None)
    if p is None:
        return None
    sp = importlib.util.spec_from_file_location(cache_name, str(p))
    if sp is None or sp.loader is None:
        return None
    mod = importlib.util.module_from_spec(sp)
    sys.modules[cache_name] = mod
    sp.loader.exec_module(mod)
    return mod


def _runtime_root(ws_root: Path, env: Mapping[str, str]) -> Path:
    raw = str(env.get("GEWU_RUNTIME_ROOT") or "").strip()
    return Path(raw).resolve() if raw else (ws_root / ".runtime").resolve()


def _services_dir(rt_root: Path) -> Path:
    return rt_root / "services"


def _logs_dir(rt_root: Path) -> Path:
    return rt_root / "logs"


def _atomic_write_text(dst: Path, content: str, mode: int = 0o600) -> bool:
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if _is_link(dst):
            return False
        fd, tmp = tempfile.mkstemp(prefix=f".{dst.stem}-", suffix=".tmp", dir=str(dst.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                fp.write(content)
                fp.flush()
                os.fsync(fp.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, dst)
            return True
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return False
    except OSError:
        return False


def _atomic_write_json(dst: Path, payload: Mapping[str, Any], mode: int = 0o600) -> None:
    _atomic_write_text(dst, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", mode=mode)


def _read_service_json(path: Path) -> Dict[str, Any]:
    if not path.is_file() or _is_link(path):
        return {}
    try:
        obj = json.loads(path.read_text("utf-8"))
        return dict(obj) if isinstance(obj, Mapping) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _probe_tcp_state(host: str, port: int, timeout: float = 0.5) -> str:
    if port <= 0:
        return "refused"
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return "listening"
    except PermissionError:
        return "blocked"
    except (TimeoutError, socket.timeout):
        return "timeout"
    except ConnectionRefusedError:
        return "refused"
    except OSError as exc:
        err_no = getattr(exc, "errno", None)
        if err_no in (errno.EPERM, errno.EACCES):
            return "blocked"
        if err_no in (errno.ETIMEDOUT,):
            return "timeout"
        return "refused"


def is_tcp_alive(host: str, port: int, timeout: float = 0.25) -> bool:
    return _probe_tcp_state(host, port, timeout=timeout) == "listening"


def rotate_log_if_needed(log_path: Path, max_bytes: int = MAX_LOG_BYTES) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if log_path.is_file() and not _is_link(log_path) and log_path.stat().st_size >= max_bytes:
            bak = log_path.with_name(f"{log_path.name}.1")
            if bak.exists() and not _is_link(bak):
                bak.unlink(missing_ok=True)
            os.replace(log_path, bak)
    except OSError:
        pass


def append_daemon_log(rt_root: Path, message: str) -> None:
    lp = _logs_dir(rt_root) / "gewud.log"
    rotate_log_if_needed(lp)
    try:
        is_new = not lp.exists()
        with lp.open("a", encoding="utf-8", newline="\n") as fp:
            fp.write(f"[{_utc_iso()}] {message.rstrip()}\n")
        if is_new:
            os.chmod(lp, 0o600)
    except OSError:
        pass


def register_web_service_state(
    rt_root: Path,
    *,
    port: int,
    desktop_ui: bool,
    startup_token: str = "",
    overwrite_live: bool = False,
) -> bool:
    s_dir = _services_dir(rt_root)
    web_p = s_dir / "web.json"
    tok_p = s_dir / "web-internal.token"
    if _is_link(web_p) or _is_link(tok_p):
        return False
    my_pid = os.getpid()
    eff_port = int(port)
    if not overwrite_live:
        rec = _read_service_json(web_p)
        cur_pid = int(rec.get("pid") or 0)
        cur_port = int(rec.get("port") or 0)
        if cur_pid > 0 and cur_pid != my_pid:
            cur_tcp = _probe_tcp_state("127.0.0.1", cur_port, timeout=0.35) if cur_port > 0 else "refused"
            if is_pid_alive(cur_pid) or cur_tcp in ("listening", "blocked"):
                return False
        elif cur_pid == my_pid and cur_port > 0 and cur_port != eff_port:
            if _probe_tcp_state("127.0.0.1", cur_port, timeout=0.35) in ("listening", "blocked"):
                return False
    _atomic_write_json(
        web_p,
        {
            "service": "web",
            "pid": my_pid,
            "host": "127.0.0.1",
            "port": eff_port,
            "desktop_ui": bool(desktop_ui),
            "started_at": _utc_iso(),
        },
    )
    if not web_p.is_file() or _is_link(web_p):
        return False
    tok_clean = str(startup_token or "").strip()
    if tok_clean:
        if not _atomic_write_text(tok_p, tok_clean + "\n", mode=0o600):
            return False
    elif tok_p.is_file() and not _is_link(tok_p):
        try:
            tok_p.unlink(missing_ok=True)
        except OSError:
            pass
    return True


def unregister_web_service_state(
    rt_root: Path,
    *,
    expected_pid: Optional[int] = None,
    expected_port: Optional[int] = None,
    startup_token: str = "",
) -> bool:
    s_dir = _services_dir(rt_root)
    p = s_dir / "web.json"
    tok_p = s_dir / "web-internal.token"
    owner_pid = os.getpid() if expected_pid is None else int(expected_pid)
    rec = _read_service_json(p)
    reg_pid = int(rec.get("pid") or 0)
    reg_port = int(rec.get("port") or 0)
    removed = False
    if reg_pid == owner_pid and (expected_port is None or reg_port == int(expected_port)):
        try:
            p.unlink(missing_ok=True)
            removed = True
        except OSError:
            pass
        try:
            if not _is_link(tok_p):
                tok_p.unlink(missing_ok=True)
        except OSError:
            pass
        return removed
    tok_clean = str(startup_token or "").strip()
    if not rec and tok_clean and tok_p.is_file() and not _is_link(tok_p):
        try:
            cur_tok = tok_p.read_text("utf-8", errors="ignore").strip()
            if cur_tok and hmac.compare_digest(cur_tok, tok_clean):
                tok_p.unlink(missing_ok=True)
                removed = True
        except OSError:
            pass
    return removed


def get_running_gewud_info(rt_root: Path) -> Optional[Dict[str, Any]]:
    p = _services_dir(rt_root) / "gewud.json"
    rec = _read_service_json(p)
    pid = int(rec.get("pid") or 0)
    rpc_port = int(rec.get("rpc_port") or 0)
    if pid > 0 and is_pid_alive(pid) and (rpc_port <= 0 or _probe_tcp_state("127.0.0.1", rpc_port, timeout=0.5) in ("listening", "blocked")):
        return rec
    return None


def _runtime_python(ws_root: Path) -> str:
    venv = ws_root / ".runtime/install-env/venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if (venv / "pyvenv.cfg").is_file() and py.is_file():
        return str(py)
    return sys.executable


# ---------------------------------------------------------------------------
# Single-Process Unified Resident Daemon Worker (`gewud`)
# ---------------------------------------------------------------------------


def run_gewud_worker(
    ws_root: Path,
    *,
    host: str = "127.0.0.1",
    rpc_port: int = 18765,
    enable_peer: bool = True,
    container_desktop: bool = False,
) -> int:
    env = dict(os.environ)
    cm = _load_module("gewud_common", ws_root, "_common.py")
    data_root = (
        cm.resolve_volumes_root(ws_root, env)
        if (cm is not None and hasattr(cm, "resolve_volumes_root"))
        else (ws_root / "volumes").resolve()
    ).resolve()
    rt_root = _runtime_root(ws_root, env)
    overlay_root = Path(str(env.get("GEWU_OVERLAY_ROOT") or (data_root / ".gewu"))).resolve()
    s_dir = _services_dir(rt_root)
    s_dir.mkdir(parents=True, exist_ok=True)
    _logs_dir(rt_root).mkdir(parents=True, exist_ok=True)

    daemon_mod = _load_module("gewud_rpc", ws_root, "gewu_daemon.py")
    hb_mod = _load_module("gewud_hb", ws_root, "harness_bridge.py")
    ta_mod = _load_module("gewud_ta", ws_root, "task_automation.py")
    peer_mod = _load_module("gewud_peer", ws_root, "gewu_peer.py")

    if daemon_mod is None or hb_mod is None or ta_mod is None:
        append_daemon_log(rt_root, "FATAL: missing core service modules in GewuSpace/services/")
        return 2

    engine = daemon_mod.GewuDaemonEngine(ws_root, data_root, rt_root, overlay_root)
    tok_f = s_dir / "cli-session.token"
    if container_desktop:
        engine.bootstrap()
    else:
        if _is_link(tok_f):
            append_daemon_log(rt_root, "FATAL: cli-session.token is a symlink")
            return 2
        tok = secrets.token_urlsafe(32)
        engine.token = tok

    event_hub = hb_mod.DesktopEventHub()
    harness = hb_mod.HarnessBridge(
        data_root,
        event_hub,
        lambda argv, stdin_text="": engine.execute_cli(argv, stdin_text=stdin_text),
        runtime_root=rt_root,
        ws_root=ws_root,
        enable_bg_watcher=True,
    )
    task_auto = ta_mod.TaskAutomationManager(
        ws_root,
        data_root,
        rt_root,
        harness,
        event_hub,
        overlay_root=overlay_root,
        enable_scheduler=True,
        ticket_runner=(lambda argv: (0, json.loads(engine.execute_cli(argv).get("stdout") or "{}"))),
    )

    peer_mgr = None
    peer_port = 0
    if enable_peer and peer_mod is not None and str(env.get("GEWU_DISABLE_PEER_SERVER") or "").strip().lower() not in ("1", "true", "yes"):
        try:
            peer_mgr = peer_mod.PeerManager(
                ws_root,
                data_root,
                overlay_root,
                rt_root,
                on_event=event_hub.publish,
                ticket_runner=(lambda argv: (0, json.loads(engine.execute_cli(argv).get("stdout") or "{}"))),
            )
            peer_res = peer_mgr.start_server(host="0.0.0.0")
            if isinstance(peer_res, Mapping) and peer_res.get("ok"):
                peer_port = int(peer_res.get("port") or 18766)
        except Exception as exc:  # noqa: BLE001
            append_daemon_log(rt_root, f"WARN: peer plugin skipped ({exc})")

    expected_token = engine.token
    started_at = _utc_iso()
    stop_evt = threading.Event()

    class _GewudHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: Mapping[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _check_auth(self) -> Tuple[str, str]:
            got = str(self.headers.get("X-Gewu-Token") or "").strip()
            if got and hmac.compare_digest(got, expected_token):
                return "cli", got
            scoped = str(self.headers.get("X-Gewu-Scoped-Token") or "").strip() or (got if got.startswith("gwsc_") else "")
            if scoped.startswith("gwsc_"):
                return "scoped", scoped
            return "", ""

        def _check_loopback_host(self) -> bool:
            raw_h = str(self.headers.get("Host") or "").strip().lower()
            if not raw_h:
                return True
            if raw_h.startswith("["):
                h_only = raw_h.split("]", 1)[0].lstrip("[")
            else:
                h_only = raw_h.split(":", 1)[0]
            if h_only in ("127.0.0.1", "localhost", "::1", "host.docker.internal", "0.0.0.0"):
                return True
            self._send_json(403, {"ok": False, "error_code": "E_HOST_FORBIDDEN", "message": "守护进程仅接受本机回环 Host 请求"})
            return False

        def do_GET(self) -> None:
            if not self._check_loopback_host():
                return
            p = urlparse(self.path).path
            if p == "/v1/health":
                runs = task_auto.list_task_runs()
                self._send_json(200, {
                    "schema": SERVICE_SCHEMA,
                    "ok": True,
                    "service": "gewud",
                    "pid": os.getpid(),
                    "started_at": started_at,
                    "plugins": {
                        "rpc": True,
                        "harness": True,
                        "scheduler": True,
                        "peer": bool(peer_port > 0),
                    },
                    "task_counts": runs.get("counts") or {},
                })
                return
            self._send_json(404, {"ok": False, "error_code": "E_NOT_FOUND"})

        def do_POST(self) -> None:
            if not self._check_loopback_host():
                return
            auth_kind, auth_tok = self._check_auth()
            if not auth_kind:
                self._send_json(401, {"ok": False, "error_code": "E_UNAUTHORIZED"})
                return
            try:
                clen = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                clen = -1
            if clen < 0 or clen > (8 * 1024 * 1024):
                self._send_json(413, {"ok": False, "error_code": "E_PAYLOAD_TOO_LARGE"})
                return
            try:
                req = json.loads(self.rfile.read(clen).decode("utf-8")) if clen > 0 else {}
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(400, {"ok": False, "error_code": "E_INVALID_JSON", "message": str(exc)})
                return

            parsed = urlparse(self.path)
            if parsed.path == "/v1/cli-rpc":
                argv = [str(x) for x in (req.get("argv") or [])] if isinstance(req.get("argv"), list) else []
                stdin_text = str(req.get("stdin") or "")
                env_in = req.get("env") if isinstance(req.get("env"), dict) else {}
                if auth_kind == "scoped":
                    if engine.disp_mod is None:
                        self._send_json(403, {"ok": False, "error_code": "E_DISPATCHER_UNAVAILABLE"})
                        return
                    t_paths = [str(x) for x in (req.get("target_paths") or [])] if isinstance(req.get("target_paths"), list) else []
                    for i_a, a_tok in enumerate(argv):
                        if a_tok in ("--body-file", "--ingest-from", "--in", "--from", "--output", "-o") and i_a + 1 < len(argv):
                            t_paths.append(str(argv[i_a + 1]))
                        elif a_tok == "--attach" and i_a + 1 < len(argv):
                            v_att = str(argv[i_a + 1]).strip()
                            if "=" in v_att and not v_att.startswith(("/", "./", "../")):
                                v_att = v_att.split("=", 1)[1]
                            t_paths.append(v_att)
                        elif a_tok.startswith(("--body-file=", "--ingest-from=", "--in=", "--from=", "--output=")):
                            t_paths.append(a_tok.split("=", 1)[1])
                        elif a_tok.startswith("--attach="):
                            v_att = a_tok.split("=", 1)[1].strip()
                            if "=" in v_att and not v_att.startswith(("/", "./", "../")):
                                v_att = v_att.split("=", 1)[1]
                            t_paths.append(v_att)
                    ok_sc, sc_code, sc_msg = engine.disp_mod.verify_scoped_token_action(
                        engine.runtime_root, auth_tok, argv=argv, target_paths=t_paths, stdin_text=stdin_text,
                    )
                    if not ok_sc:
                        err_pl = {"ok": False, "error_code": sc_code, "message": sc_msg}
                        self._send_json(403, {"ok": False, "exit_code": 2, "stdout": json.dumps(err_pl, ensure_ascii=False) + "\n", "stderr": ""})
                        return
                self._send_json(200, engine.execute_cli(argv, stdin_text=stdin_text, extra_env=env_in))
                return

            if parsed.path == "/v1/mcp-rpc":
                if auth_kind != "cli":
                    self._send_json(403, {"ok": False, "error_code": "E_MCP_CLI_TOKEN_REQUIRED", "message": "MCP RPC 仅接受有效主会话令牌，禁止使用受限或未验真令牌"})
                    return
                qs = parse_qs(parsed.query)
                dom = str((qs.get("domain") or [""])[0]).strip()
                msg = req.get("message") if isinstance(req.get("message"), dict) else req
                env_in = req.get("env") if isinstance(req.get("env"), dict) else {}
                self._send_json(200, engine.execute_mcp(msg, scoped_domain=dom, extra_env=env_in))
                return

            if parsed.path == "/v1/harness/copilot-run" and auth_kind == "cli":
                if bool(req.get("list_engines")):
                    self._send_json(200, harness.list_engines())
                    return
                if bool(req.get("list_models")):
                    res_m = harness.resolve_engine_and_model(engine=str(req.get("engine") or ""), model=str(req.get("model") or ""))
                    self._send_json(200 if res_m.get("ok") else 400, res_m)
                    return
                res_cr = harness.copilot_run(
                    prompt=str(req.get("prompt") or ""),
                    engine=str(req.get("engine") or ""),
                    model=str(req.get("model") or ""),
                    thinking=str(req.get("thinking") or ""),
                    domain=str(req.get("domain") or "GewuResearch"),
                    scope=str(req.get("scope") or "default"),
                    permission_mode=str(req.get("permission_mode") or "normal"),
                    title=str(req.get("title") or ""),
                    session_id=str(req.get("session_id") or ""),
                    parent_session_id=str(req.get("parent_session_id") or ""),
                    spawn_source=str(req.get("spawn_source") or "copilot-run"),
                    depth=int(req.get("depth") or 0),
                    max_depth=int(req.get("max_depth") or 3),
                    async_mode=bool(req.get("async")),
                    via="gewud",
                )
                self._send_json(200 if res_cr.get("ok") else 400, res_cr)
                return

            if parsed.path == "/v1/harness/interrupt" and auth_kind == "cli":
                sid_i = str(req.get("session_id") or "").strip()
                res_i = harness.interrupt_session(sid_i)
                self._send_json(200 if res_i.get("ok") else 404, res_i)
                return

            if parsed.path == "/v1/shutdown" and auth_kind == "cli":
                self._send_json(200, {"ok": True, "action": "shutting_down"})
                stop_evt.set()
                threading.Thread(target=httpd.shutdown, daemon=True).start()
                return

            self._send_json(404, {"ok": False, "error_code": "E_NOT_FOUND"})

    try:
        httpd = ThreadingHTTPServer((host, int(rpc_port)), _GewudHandler)
    except OSError:
        # Fallback to OS-assigned free port if default 18765 is occupied
        httpd = ThreadingHTTPServer((host, 0), _GewudHandler)
    httpd.daemon_threads = True
    actual_port = int(httpd.server_address[1])
    reg_file = s_dir / "gewud.json"

    def _write_heartbeat() -> None:
        counts = task_auto.get_task_counts() if hasattr(task_auto, "get_task_counts") else (task_auto.list_task_runs().get("counts") or {})
        _atomic_write_json(reg_file, {
            "schema": SERVICE_SCHEMA,
            "service": "gewud",
            "pid": os.getpid(),
            "host": host,
            "rpc_port": actual_port,
            "peer_port": peer_port,
            "started_at": started_at,
            "heartbeat_at": _utc_iso(),
            "plugins": {
                "rpc": {"online": True, "port": actual_port},
                "harness": {"online": True},
                "scheduler": {"online": True, "counts": counts},
                "peer": {"online": bool(peer_port > 0), "port": peer_port},
            },
            "log_rel": ".runtime/logs/gewud.log",
        })

    _write_heartbeat()
    if not container_desktop:
        if not _atomic_write_text(tok_f, expected_token + "\n", mode=0o600):
            httpd.server_close()
            append_daemon_log(rt_root, "FATAL: failed to persist cli-session.token")
            return 2
    append_daemon_log(rt_root, f"START gewud pid={os.getpid()} rpc_port={actual_port} peer_port={peer_port}")

    def _hb_loop() -> None:
        while not stop_evt.wait(timeout=10.0):
            _write_heartbeat()

    threading.Thread(target=_hb_loop, daemon=True, name="gewud-heartbeat").start()

    def _sig_stop(_signum: int, _frame: object) -> None:
        stop_evt.set()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _sig_stop)
    signal.signal(signal.SIGINT, _sig_stop)

    try:
        httpd.serve_forever()
    finally:
        stop_evt.set()
        if peer_mgr is not None and hasattr(peer_mgr, "stop_server"):
            try:
                peer_mgr.stop_server()
            except Exception:  # noqa: BLE001
                pass
        task_auto.close()
        harness.close()
        httpd.server_close()
        cur_reg = _read_service_json(reg_file)
        if int(cur_reg.get("pid") or 0) == os.getpid():
            try:
                reg_file.unlink(missing_ok=True)
            except OSError:
                pass
            if not container_desktop and not _is_link(tok_f):
                try:
                    tok_f.unlink(missing_ok=True)
                except OSError:
                    pass
        append_daemon_log(rt_root, f"STOP gewud pid={os.getpid()}")
    return 0


# ---------------------------------------------------------------------------
# Supervisor CLI Control Operations (`./gewu.command space service ...`)
# ---------------------------------------------------------------------------


def _sweep_orphan_token_if_stale(tok_p: Path, min_age_sec: float = 5.0) -> None:
    if not tok_p.is_file() or _is_link(tok_p):
        return
    try:
        if (time.time() - tok_p.stat().st_mtime) >= min_age_sec:
            tok_p.unlink(missing_ok=True)
    except OSError:
        pass


def cmd_service_status(ws_root: Path, env: Mapping[str, str]) -> Dict[str, Any]:
    rt_root = _runtime_root(ws_root, env)
    s_dir = _services_dir(rt_root)
    gewud_p = s_dir / "gewud.json"
    gewud_tok_p = s_dir / "cli-session.token"
    web_p = s_dir / "web.json"
    web_tok_p = s_dir / "web-internal.token"

    gewud_raw = _read_service_json(gewud_p)
    g_pid = int(gewud_raw.get("pid") or 0)
    g_port = int(gewud_raw.get("rpc_port") or 0)
    g_pid_alive = (g_pid > 0) and is_pid_alive(g_pid)
    g_tcp = (
        "listening"
        if (g_pid_alive and g_port <= 0)
        else (_probe_tcp_state("127.0.0.1", g_port, timeout=0.5) if g_port > 0 else "refused")
    )
    g_alive = g_pid_alive and (g_port <= 0 or g_tcp in ("listening", "blocked"))
    g_dead = bool(gewud_raw) and ((g_pid <= 0) or ((not g_pid_alive) and (g_port <= 0 or g_tcp == "refused")))
    if g_dead:
        try:
            gewud_p.unlink(missing_ok=True)
        except OSError:
            pass
        if not _is_link(gewud_tok_p):
            try:
                gewud_tok_p.unlink(missing_ok=True)
            except OSError:
                pass
    elif not gewud_raw:
        _sweep_orphan_token_if_stale(gewud_tok_p)

    web_raw = _read_service_json(web_p)
    w_pid = int(web_raw.get("pid") or 0)
    w_port = int(web_raw.get("port") or 0)
    w_pid_alive = (w_pid > 0) and is_pid_alive(w_pid)
    w_tcp = (
        "listening"
        if (w_pid_alive and w_port <= 0)
        else (_probe_tcp_state("127.0.0.1", w_port, timeout=0.5) if w_port > 0 else "refused")
    )
    w_alive = w_pid_alive and (w_port <= 0 or w_tcp in ("listening", "blocked"))
    w_dead = bool(web_raw) and ((w_pid <= 0) or ((not w_pid_alive) and (w_port <= 0 or w_tcp == "refused")))
    if w_dead:
        try:
            web_p.unlink(missing_ok=True)
        except OSError:
            pass
        if not _is_link(web_tok_p):
            try:
                web_tok_p.unlink(missing_ok=True)
            except OSError:
                pass
    elif not web_raw:
        _sweep_orphan_token_if_stale(web_tok_p)

    g_keep_meta = g_alive or (bool(gewud_raw) and not g_dead)
    w_keep_meta = w_alive or (bool(web_raw) and not w_dead)
    web_installed = (ws_root / "GewuWeb/gewu_web.py").is_file() and not _is_link(ws_root / "GewuWeb/gewu_web.py")
    return {
        "schema": SERVICE_SCHEMA,
        "ok": True,
        "action": "space:service:status",
        "gewud": {
            "running": g_alive,
            "pid": g_pid if g_keep_meta else 0,
            "rpc_port": g_port if g_keep_meta else 0,
            "peer_port": int(gewud_raw.get("peer_port") or 0) if g_keep_meta else 0,
            "started_at": str(gewud_raw.get("started_at") or "") if g_keep_meta else "",
            "heartbeat_at": str(gewud_raw.get("heartbeat_at") or "") if g_keep_meta else "",
            "plugins": (gewud_raw.get("plugins") or {}) if g_alive else {},
            "log_file": ".runtime/logs/gewud.log",
            **({"tcp_probe": g_tcp} if g_keep_meta else {}),
            **({"degraded": True} if (g_keep_meta and not g_alive) else {}),
        },
        "web": {
            "installed": web_installed,
            "component_dir": "GewuWeb" if web_installed else "",
            "running": w_alive,
            "pid": w_pid if w_keep_meta else 0,
            "port": w_port if w_keep_meta else 0,
            "started_at": str(web_raw.get("started_at") or "") if w_keep_meta else "",
            **({"tcp_probe": w_tcp} if w_keep_meta else {}),
            **({"degraded": True} if (w_keep_meta and not w_alive) else {}),
        },
    }


def cmd_service_start(
    ws_root: Path,
    env: Mapping[str, str],
    *,
    rpc_port: int = 18765,
    enable_peer: bool = True,
) -> Tuple[int, Dict[str, Any]]:
    st = cmd_service_status(ws_root, env)
    if st["gewud"]["running"]:
        return 0, {
            "schema": SERVICE_SCHEMA,
            "ok": True,
            "action": "space:service:start",
            "already_running": True,
            "gewud": st["gewud"],
        }
    rt_root = _runtime_root(ws_root, env)
    log_p = _logs_dir(rt_root) / "gewud.log"
    rotate_log_if_needed(log_p)
    py_exe = _runtime_python(ws_root)
    worker_script = ws_root / "GewuSpace/services/service_manager.py"
    argv = [
        py_exe, "-I", "-X", "utf8", "-B", str(worker_script),
        "--daemon-worker",
        "--port", str(int(rpc_port)),
        *([] if enable_peer else ["--no-peer"]),
    ]
    child_env = {
        k: v for k, v in env.items()
        if not k.startswith(("PYTHON", "DYLD_", "LD_"))
    }
    child_env["GEWU_WORKSPACE_ROOT"] = str(ws_root)
    child_env["GEWU_RUNTIME_ROOT"] = str(rt_root)

    log_p.parent.mkdir(parents=True, exist_ok=True)
    with log_p.open("a", encoding="utf-8") as lfp:
        popen_kw: Dict[str, Any] = {
            "cwd": str(ws_root),
            "env": child_env,
            "stdin": subprocess.DEVNULL,
            "stdout": lfp,
            "stderr": lfp,
        }
        if os.name == "nt":
            popen_kw["creationflags"] = 0x00000200 | 0x00000008  # CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS
        else:
            popen_kw["start_new_session"] = True
        proc = subprocess.Popen(argv, **popen_kw)

    deadline = time.monotonic() + 4.5
    while time.monotonic() < deadline:
        cur = cmd_service_status(ws_root, env)
        if cur["gewud"]["running"]:
            return 0, {
                "schema": SERVICE_SCHEMA,
                "ok": True,
                "action": "space:service:start",
                "already_running": False,
                "gewud": cur["gewud"],
            }
        if proc.poll() is not None:
            break
        time.sleep(0.08)

    return 2, {
        "schema": SERVICE_SCHEMA,
        "ok": False,
        "error_code": "E_SERVICE_START_TIMEOUT",
        "message": "常驻守护进程 gewud 启动超时或异常退出，请通过 ./gewu.command space service logs 查看日志",
    }


def cmd_service_stop(ws_root: Path, env: Mapping[str, str]) -> Tuple[int, Dict[str, Any]]:
    rt_root = _runtime_root(ws_root, env)
    s_dir = _services_dir(rt_root)
    gewud_p = s_dir / "gewud.json"
    tok_p = s_dir / "cli-session.token"
    rec = _read_service_json(gewud_p)
    pid = int(rec.get("pid") or 0)
    if pid <= 0 or not is_pid_alive(pid):
        try:
            gewud_p.unlink(missing_ok=True)
        except OSError:
            pass
        if not _is_link(tok_p):
            try:
                tok_p.unlink(missing_ok=True)
            except OSError:
                pass
        return 0, {
            "schema": SERVICE_SCHEMA,
            "ok": True,
            "action": "space:service:stop",
            "stopped": False,
            "already_stopped": True,
        }

    # Try clean authenticated HTTP /v1/shutdown first, then SIGTERM fallback
    rpc_port = int(rec.get("rpc_port") or 0)
    if rpc_port > 0 and tok_p.is_file() and not _is_link(tok_p):
        conn_stop = None
        try:
            import http.client
            tok = tok_p.read_text("utf-8", errors="ignore").strip()
            conn_stop = http.client.HTTPConnection("127.0.0.1", rpc_port, timeout=1.5)
            conn_stop.request("POST", "/v1/shutdown", body=b"{}", headers={"Host": f"127.0.0.1:{rpc_port}", "X-Gewu-Token": tok, "Content-Type": "application/json", "Content-Length": "2"})
            conn_stop.getresponse().read()
        except Exception:  # noqa: BLE001
            pass
        finally:
            if conn_stop is not None:
                try:
                    conn_stop.close()
                except Exception:  # noqa: BLE001
                    pass

    if os.name != "nt":
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    else:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if not is_pid_alive(pid):
            break
        time.sleep(0.08)

    if os.name != "nt" and is_pid_alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    try:
        gewud_p.unlink(missing_ok=True)
    except OSError:
        pass
    if not _is_link(tok_p):
        try:
            tok_p.unlink(missing_ok=True)
        except OSError:
            pass
    return 0, {
        "schema": SERVICE_SCHEMA,
        "ok": True,
        "action": "space:service:stop",
        "stopped": True,
        "stopped_pid": pid,
    }


def cmd_service_logs(ws_root: Path, env: Mapping[str, str], *, lines: int = 60) -> Dict[str, Any]:
    rt_root = _runtime_root(ws_root, env)
    lp = _logs_dir(rt_root) / "gewud.log"
    max_n = max(1, min(500, int(lines)))
    if not lp.is_file() or _is_link(lp):
        return {
            "schema": SERVICE_SCHEMA,
            "ok": True,
            "action": "space:service:logs",
            "log_file": ".runtime/logs/gewud.log",
            "lines": [],
        }
    raw_lines = lp.read_text("utf-8", errors="replace").splitlines()[-max_n:]
    return {
        "schema": SERVICE_SCHEMA,
        "ok": True,
        "action": "space:service:logs",
        "log_file": ".runtime/logs/gewud.log",
        "lines": raw_lines,
    }


def dispatch_service_cli(ws_root: Path, args: Sequence[str], env: Mapping[str, str]) -> Tuple[int, Dict[str, Any]]:
    act = str(args[0]).strip().lower() if args else "status"
    rest = list(args[1:]) if args else []
    if act in ("-h", "--help", "help"):
        return 0, {
            "schema": SERVICE_SCHEMA,
            "ok": True,
            "usage": [
                "./gewu.command space service [status]",
                "./gewu.command space service start [--port <rpc_port>] [--no-peer]",
                "./gewu.command space service stop",
                "./gewu.command space service restart [--port <rpc_port>] [--no-peer]",
                "./gewu.command space service logs [--lines <N>]",
            ],
        }
    if act == "status":
        if rest:
            raise RuntimeError(f"E_UNKNOWN_FLAG: space service status 不支持参数 '{rest[0]}'")
        return 0, cmd_service_status(ws_root, env)

    if act in ("start", "restart"):
        rpc_port = 18765
        enable_peer = True
        i = 0
        while i < len(rest):
            tok = str(rest[i])
            if tok == "--no-peer":
                enable_peer = False
                i += 1
                continue
            k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
            if k == "--port" and (eq or i + 1 < len(rest)):
                try:
                    rpc_port = int(v)
                except ValueError as exc:
                    raise RuntimeError(f"E_INVALID_PORT: --port 须为整数，收到 {v!r}") from exc
                if rpc_port < 0 or rpc_port > 65535:
                    raise RuntimeError(f"E_INVALID_PORT: 端口号超出范围：{rpc_port}")
                i += 1 if eq else 2
                continue
            raise RuntimeError(f"E_UNKNOWN_FLAG: space service {act} 不支持参数 '{tok}'")
        if act == "restart":
            cmd_service_stop(ws_root, env)
        rc, pl = cmd_service_start(ws_root, env, rpc_port=rpc_port, enable_peer=enable_peer)
        if act == "restart" and rc == 0:
            pl["action"] = "space:service:restart"
        return rc, pl

    if act == "stop":
        if rest:
            raise RuntimeError(f"E_UNKNOWN_FLAG: space service stop 不支持参数 '{rest[0]}'")
        return cmd_service_stop(ws_root, env)

    if act == "logs":
        n_lines = 60
        i = 0
        while i < len(rest):
            tok = str(rest[i])
            k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(rest[i + 1]) if i + 1 < len(rest) else ""), False)
            if k == "--lines" and (eq or i + 1 < len(rest)):
                try:
                    n_lines = int(v)
                except ValueError as exc:
                    raise RuntimeError(f"E_INVALID_FLAG_VALUE: --lines 须为整数，收到 {v!r}") from exc
                i += 1 if eq else 2
                continue
            raise RuntimeError(f"E_UNKNOWN_FLAG: space service logs 不支持参数 '{tok}'")
        return 0, cmd_service_logs(ws_root, env, lines=n_lines)

    raise RuntimeError(f"E_UNKNOWN_SERVICE_OP: 未知的 space service 操作 '{act}'（可选：status | start | stop | restart | logs）")


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GewuSpace Unified Resident Daemon (gewud)")
    ap.add_argument("--daemon-worker", action="store_true")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18765)
    ap.add_argument("--no-peer", action="store_true")
    ap.add_argument("--container-desktop", action="store_true")
    ns, extra = ap.parse_known_args(argv)
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    if ns.daemon_worker:
        return run_gewud_worker(
            ws_root,
            host=ns.host,
            rpc_port=ns.port,
            enable_peer=not ns.no_peer,
            container_desktop=ns.container_desktop,
        )
    rc, pl = dispatch_service_cli(ws_root, extra, os.environ)
    sys.stdout.write(json.dumps(pl, ensure_ascii=False, indent=2) + "\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
