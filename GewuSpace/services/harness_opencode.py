#!/usr/bin/env python3
"""OpenCode Server Harness Driver Mixin (circuit-breaker HTTP client, background SSE watcher & turn stream)."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse


def _load_svc_mod(cache_name: str, filename: str) -> Any:
    if cache_name in sys.modules:
        return sys.modules[cache_name]
    p = Path(__file__).resolve().parent / filename
    sp = importlib.util.spec_from_file_location(cache_name, str(p))
    if sp is None or sp.loader is None:
        raise ImportError(f"cannot load {filename}")
    m = importlib.util.module_from_spec(sp)
    sys.modules[cache_name] = m
    sp.loader.exec_module(m)
    return m


_LEDGER_MOD = _load_svc_mod("_gewu_svc_copilot_ledger", "copilot_ledger.py")
globals().update({k: v for k, v in _LEDGER_MOD.__dict__.items() if not k.startswith("__")})


class HarnessOpencodeMixin:
    """OpenCode engine driver & SSE stream relay."""

    def _opencode_json(
        self,
        method: str,
        path: str,
        *,
        body: Optional[Mapping[str, Any]] = None,
        timeout: float = 8.0,
    ) -> Tuple[int, Any]:
        meth_u = method.upper()
        now_m = time.monotonic()
        if meth_u == "GET" and now_m < self._oc_fail_until:
            return 0, None
        host, port, pw, _mode = self._resolve_opencode_target()
        if meth_u == "GET" and not _tcp_alive(host, port, timeout=0.15):
            self._oc_fail_until = time.monotonic() + 8.0
            return 0, None
        hdrs = self._opencode_headers(pw)
        raw_b = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        conn: Optional[http.client.HTTPConnection] = None
        try:
            eff_to = min(timeout, 1.5) if meth_u == "GET" else timeout
            conn = http.client.HTTPConnection(host, port, timeout=eff_to)
            conn.request(meth_u, path, body=raw_b, headers=hdrs)
            resp = conn.getresponse()
            txt = resp.read().decode("utf-8", errors="replace")
            st = resp.status
            if st < 500:
                self._oc_fail_until = 0.0
            if txt.strip().startswith(("{", "[")):
                return st, json.loads(txt)
            return st, txt
        except (OSError, http.client.HTTPException, json.JSONDecodeError):
            self._oc_fail_until = time.monotonic() + 10.0
            return 0, None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass

    def _bridge_cfg_path(self) -> Path:
        return self.runtime_root / "opencode-bridge.json"

    def _load_opencode_cfg(self) -> Dict[str, Any]:
        cfg: Dict[str, Any] = {
            "host": OPENCODE_HOST,
            "port": OPENCODE_PORT,
            "password": str(os.environ.get("GEWU_OPENCODE_PASSWORD") or os.environ.get("OPENCODE_SERVER_PASSWORD") or "").strip(),
        }
        p = self._bridge_cfg_path()
        if p.is_file() and not p.is_symlink():
            try:
                obj = json.loads(p.read_text("utf-8"))
                if isinstance(obj, Mapping):
                    if obj.get("host"):
                        cfg["host"] = str(obj["host"]).strip()
                    if obj.get("port"):
                        cfg["port"] = int(obj["port"])
                    if obj.get("password"):
                        cfg["password"] = str(obj["password"]).strip()
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        return cfg

    def _init_opencode_runtime(self, *, enable_bg_watcher: bool = False) -> None:
        self._managed_oc_proc: Optional[subprocess.Popen] = None
        self._managed_oc_target: Optional[Tuple[str, int, str]] = None
        self._managed_oc_lock = threading.Lock()
        if enable_bg_watcher:
            self._maybe_start_managed_opencode_bg()
            self._start_bg_event_watcher()

    @staticmethod
    def _opencode_mode_label(oc_mode: str) -> str:
        if oc_mode == "host_bridge":
            return "本机桥接"
        if oc_mode == "opencode_service":
            return "本机后台服务"
        if oc_mode == "managed_local":
            return "本地托管服务"
        return "本地服务"

    def _fetch_opencode_models(self) -> Tuple[int, Any]:
        st_m, d_m = self._opencode_json("GET", "/api/model", timeout=1.5)
        if st_m == 200 and isinstance(d_m, Mapping) and not (d_m.get("data") or []):
            st_all, d_all = self._opencode_json("GET", "/api/model?all=true", timeout=2.0)
            if st_all == 200 and isinstance(d_all, Mapping) and (d_all.get("data") or []):
                return st_all, d_all
        return st_m, d_m

    def _discover_opencode_service_state(self) -> Optional[Tuple[str, int, str]]:
        """Discover a live OpenCode v2.5+ local background service (`opencode serve --service`) via service.json."""
        if Path("/.dockerenv").is_file():
            return None
        candidates: List[Path] = []
        xdg_state = str(os.environ.get("XDG_STATE_HOME") or "").strip()
        if xdg_state:
            candidates.append(Path(xdg_state).expanduser() / "opencode" / "service.json")
        home = Path.home()
        if os.name == "nt":
            local_app = str(os.environ.get("LOCALAPPDATA") or "").strip()
            if local_app:
                candidates.append(Path(local_app) / "opencode" / "service.json")
            candidates.append(home / ".local" / "state" / "opencode" / "service.json")
        else:
            candidates.append(home / ".local" / "state" / "opencode" / "service.json")
            if sys.platform == "darwin":
                candidates.append(home / "Library" / "Application Support" / "opencode" / "service.json")
        seen: set = set()
        for p in candidates:
            key = str(p)
            if key in seen:
                continue
            seen.add(key)
            try:
                if not p.is_file() or p.is_symlink():
                    continue
                obj = json.loads(p.read_text("utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError, ValueError):
                continue
            if not isinstance(obj, Mapping):
                continue
            url_s = str(obj.get("url") or "").strip()
            if not url_s:
                continue
            parsed = urlparse(url_s)
            if parsed.scheme != "http":
                continue
            h_s = str(parsed.hostname or "").strip().lower()
            p_i = int(parsed.port or 0)
            if h_s not in ("127.0.0.1", "localhost") or p_i < 1 or p_i > 65535:
                continue
            pw_s = str(obj.get("password") or "").strip()
            if _tcp_alive(h_s, p_i, timeout=0.2):
                return h_s, p_i, pw_s
        return None

    def _stop_managed_opencode(self) -> None:
        lock = getattr(self, "_managed_oc_lock", None)
        proc: Optional[subprocess.Popen] = None
        if lock is not None:
            with lock:
                proc = getattr(self, "_managed_oc_proc", None)
                self._managed_oc_proc = None
                self._managed_oc_target = None
        else:
            proc = getattr(self, "_managed_oc_proc", None)
            self._managed_oc_proc = None
            self._managed_oc_target = None
        if proc is not None:
            try:
                _terminate_proc_tree(proc, wait_sec=1.5)
            except Exception:  # noqa: BLE001
                pass

    def _save_opencode_bridge_cfg(self, host: str, port: int, password: str) -> None:
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        cfg_p = self._bridge_cfg_path()
        fd, tmp = tempfile.mkstemp(prefix=".ocb-", suffix=".tmp", dir=str(self.runtime_root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                fp.write(
                    json.dumps(
                        {"host": host, "port": int(port), "password": password, "updated_at": _utc_now()},
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n"
                )
                fp.flush()
                os.fsync(fp.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, cfg_p)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _start_managed_opencode(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 18771,
        password: str = "",
        wait_sec: float = 6.0,
        persist_cfg: bool = False,
    ) -> Tuple[bool, Dict[str, Any]]:
        """Spawn a WebOS-managed local `opencode serve` process on loopback when none is listening."""
        h_clean = str(host or "127.0.0.1").strip().lower()
        if h_clean not in ("127.0.0.1", "localhost"):
            return False, {"error_code": "E_OPENCODE_NON_LOOPBACK", "message": "仅支持自动拉起本机回环 OpenCode 服务"}
        oc_bin = self._find_cli_binary("opencode")
        if not oc_bin:
            return False, {"error_code": "E_OPENCODE_NOT_INSTALLED", "message": "未检测到本机 opencode 可执行文件"}
        p_int = int(port or OPENCODE_PORT)
        if p_int < 1 or p_int > 65535:
            p_int = OPENCODE_PORT
        eff_pw = str(password or "").strip()
        if not eff_pw:
            eff_pw = secrets.token_urlsafe(32)
            persist_cfg = True
        if persist_cfg:
            try:
                self._save_opencode_bridge_cfg("127.0.0.1", p_int, eff_pw)
            except OSError:
                pass

        # If target port is already listening and healthy, reuse it without spawning a duplicate.
        if _tcp_alive("127.0.0.1", p_int, timeout=0.25):
            existing = self._probe_opencode("127.0.0.1", p_int, eff_pw)
            if existing.get("reachable") and existing.get("auth_ok"):
                self._oc_fail_until = 0.0
                self._oc_catalog_cache = None
                return True, {"host": "127.0.0.1", "port": p_int, "password": eff_pw, "managed_started": False, "probe": existing}
            return False, {
                "error_code": "E_OPENCODE_PORT_IN_USE",
                "message": f"本机端口 {p_int} 已被占用或口令不匹配，请核对 OPENCODE_SERVER_PASSWORD 或更换端口",
                "probe": existing,
            }

        lock = getattr(self, "_managed_oc_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._managed_oc_lock = lock
        with lock:
            old_proc = getattr(self, "_managed_oc_proc", None)
            if old_proc is not None:
                try:
                    _terminate_proc_tree(old_proc, wait_sec=1.0)
                except Exception:  # noqa: BLE001
                    pass
                self._managed_oc_proc = None
                self._managed_oc_target = None

            env = dict(os.environ)
            env["OPENCODE_SERVER_PASSWORD"] = eff_pw
            env.pop("OPENCODE_SESSION_ID", None)
            cwd_p = str(self.ws_root or self.data_root)
            popen_kw: Dict[str, Any] = {
                "cwd": cwd_p,
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if os.name == "nt":
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            else:
                popen_kw["start_new_session"] = True
            try:
                proc = subprocess.Popen(
                    [oc_bin, "serve", "--hostname", "127.0.0.1", "--port", str(p_int)],
                    **popen_kw,
                )
            except OSError as exc:
                return False, {"error_code": "E_OPENCODE_SPAWN_FAILED", "message": f"启动本地 OpenCode 服务失败：{exc}"}
            self._managed_oc_proc = proc
            self._managed_oc_target = ("127.0.0.1", p_int, eff_pw)

        deadline = time.monotonic() + max(1.0, float(wait_sec))
        last_probe: Dict[str, Any] = {"reachable": False, "auth_ok": False, "version": "", "default_model": ""}
        while time.monotonic() < deadline and not self._stop_evt.is_set():
            if proc.poll() is not None:
                self._stop_managed_opencode()
                return False, {"error_code": "E_OPENCODE_EXITED", "message": f"本地 OpenCode 服务提前退出（exit={proc.returncode}）"}
            if _tcp_alive("127.0.0.1", p_int, timeout=0.2):
                last_probe = self._probe_opencode("127.0.0.1", p_int, eff_pw)
                if last_probe.get("reachable") and last_probe.get("auth_ok"):
                    self._oc_fail_until = 0.0
                    self._oc_catalog_cache = None
                    return True, {
                        "host": "127.0.0.1",
                        "port": p_int,
                        "password": eff_pw,
                        "managed_started": True,
                        "probe": last_probe,
                    }
            time.sleep(0.25)

        return False, {
            "error_code": "E_OPENCODE_START_TIMEOUT",
            "message": f"本地 OpenCode 服务启动中，暂未在 {wait_sec:.0f}s 内完成就绪响应（可稍后重试）",
            "probe": last_probe,
        }

    def _maybe_start_managed_opencode_bg(self) -> None:
        """Non-blocking startup helper for standalone `gewu web --desktop` when neither configured port nor OpenCode service is up."""
        if Path("/.dockerenv").is_file():
            return

        def _worker() -> None:
            try:
                cfg = self._load_opencode_cfg()
                host = str(cfg.get("host") or OPENCODE_HOST).strip().lower()
                if host not in ("127.0.0.1", "localhost"):
                    return
                port = int(cfg.get("port") or OPENCODE_PORT)
                if _tcp_alive("127.0.0.1", port, timeout=0.2):
                    return
                if port == OPENCODE_PORT and self._discover_opencode_service_state() is not None:
                    return
                if not self._find_cli_binary("opencode"):
                    return
                pw = str(cfg.get("password") or "").strip()
                ok, _res = self._start_managed_opencode(
                    host="127.0.0.1",
                    port=port,
                    password=pw,
                    wait_sec=8.0,
                    persist_cfg=(not pw),
                )
                if ok:
                    self._oc_fail_until = 0.0
                    self._oc_catalog_cache = None
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_worker, name="gewu-oc-autostart", daemon=True).start()

    def _resolve_opencode_target(self) -> Tuple[str, int, str, str]:
        cfg = self._load_opencode_cfg()
        port = int(cfg.get("port") or OPENCODE_PORT)
        pw = str(cfg.get("password") or "").strip()
        # 1. Prefer container-local / configured loopback Ring 1 (127.0.0.1:<port>) if running.
        if _tcp_alive("127.0.0.1", port, timeout=0.2):
            return "127.0.0.1", port, pw, "ring1_local"
        host = str(cfg.get("host") or OPENCODE_HOST).strip().lower()
        if host not in _ALLOWED_BRIDGE_HOSTS:
            host = OPENCODE_HOST
        if host not in ("127.0.0.1", "localhost"):
            return host, port, pw, "host_bridge"
        # 2. Check WebOS-managed local opencode child if active.
        managed = getattr(self, "_managed_oc_target", None)
        if managed and len(managed) == 3:
            m_host, m_port, m_pw = managed
            if _tcp_alive(m_host, int(m_port), timeout=0.2):
                return str(m_host), int(m_port), str(m_pw), "managed_local"
        # 3. Auto-discover running OpenCode v2.5+ background service (`opencode serve --service`) when using default local port.
        if port == OPENCODE_PORT:
            svc = self._discover_opencode_service_state()
            if svc is not None:
                return svc[0], svc[1], svc[2], "opencode_service"
        return host, port, pw, "ring1_local"

    def _opencode_headers(self, pw: str) -> Dict[str, str]:
        hdrs = {"Accept": "application/json", "Content-Type": "application/json"}
        if pw:
            hdrs["Authorization"] = "Basic " + base64.b64encode(f"opencode:{pw}".encode("utf-8")).decode("ascii")
        return hdrs

    def _probe_opencode(self, host: str, port: int, pw: str) -> Dict[str, Any]:
        if not _tcp_alive(host, port, timeout=0.4):
            return {"reachable": False, "auth_ok": False, "version": "", "default_model": ""}
        conn: Optional[http.client.HTTPConnection] = None
        try:
            conn = http.client.HTTPConnection(host, port, timeout=3.0)
            hdrs = self._opencode_headers(pw)
            conn.request("GET", "/api/info", headers=hdrs)
            r1 = conn.getresponse()
            b1 = r1.read().decode("utf-8", errors="replace")
            info = json.loads(b1) if (r1.status == 200 and b1.strip().startswith("{")) else {}
            conn.request("GET", "/api/model/default", headers=hdrs)
            r2 = conn.getresponse()
            b2 = r2.read().decode("utf-8", errors="replace")
            auth_ok = (r2.status == 200)
            model_s = ""
            if auth_ok and b2.strip().startswith("{"):
                m_obj = json.loads(b2)
                d_m = m_obj.get("data") if isinstance(m_obj.get("data"), Mapping) else m_obj
                if isinstance(d_m, Mapping):
                    pid = str(d_m.get("providerID") or "")
                    mid = str(d_m.get("id") or d_m.get("modelID") or "")
                    model_s = f"{pid}/{mid}".strip("/") if (pid or mid) else ""
            return {
                "reachable": True,
                "auth_ok": auth_ok,
                "version": str(info.get("version") or (info.get("data") or {}).get("version") or ""),
                "default_model": model_s,
            }
        except (OSError, http.client.HTTPException, json.JSONDecodeError):
            return {"reachable": False, "auth_ok": False, "version": "", "default_model": ""}
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass

    def configure_bridge(
        self,
        *,
        engine: str = "opencode",
        host: str = "",
        port: int = 18771,
        password: str = "",
        cli_path: Optional[str] = None,
        route: str = "",
    ) -> Dict[str, Any]:
        eng = str(engine or "opencode").strip().lower()
        if eng in _CLI_HARNESS_ENGINES:
            all_cfg = self._load_cli_bridges_cfg()
            rec = dict(all_cfg.get(eng) or {})
            if cli_path is not None:
                cp = str(cli_path).strip()
                if cp:
                    cand = Path(cp).expanduser()
                    if not cand.exists() or cand.is_symlink():
                        return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_CLI_PATH_NOT_FOUND", "message": f"未找到指定路径或禁止符号链接：{self._sanitize_display_path(cp)}"}
                    allowed_bins = _CLI_ALLOWED_BINARIES.get(eng, frozenset())
                    is_dsh_app = (eng == "deepseek" and cand.is_dir() and cand.name.lower().endswith(".app"))
                    if not is_dsh_app and cand.name.lower() not in allowed_bins:
                        return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_CLI_BINARY_FORBIDDEN", "message": f"安全限制：{eng} 仅允许配置白名单可执行文件（{sorted(allowed_bins)}）"}
                    rec["cli_path"] = str(cand)
                elif "cli_path" in rec:
                    rec.pop("cli_path", None)
            r_raw = str(route or "").strip()
            if eng == "deepseek" and r_raw:
                if r_raw.lower() == "auto":
                    rec["route"] = "auto"
                elif _SAFE_DSH_PROVIDER_RE.fullmatch(r_raw):
                    rec["route"] = r_raw
                else:
                    return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_INVALID_ROUTE", "message": f"非法 Provider 通道标识：{r_raw[:64]}"}
            rec["updated_at"] = _utc_now()
            all_cfg[eng] = rec
            self._save_cli_bridges_cfg(all_cfg)
            self._cli_catalog_cache.pop(eng, None)
            self._oc_catalog_cache = None
            resolved = self._find_cli_binary(eng)
            models, def_m = self._get_cli_engine_catalog(eng, force_refresh=True)
            return {
                "schema": HARNESS_SCHEMA,
                "ok": True,
                "action": "bridge_configured",
                "engine": eng,
                "reachable": bool(resolved),
                "auth_ok": bool(resolved),
                "cli_display_path": self._sanitize_display_path(resolved),
                "models_count": len(models),
                "default_model": def_m,
            }
        if eng != "opencode":
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_UNSUPPORTED_ENGINE"}
        h_clean = str(host or OPENCODE_HOST).strip().lower()
        if h_clean not in _ALLOWED_BRIDGE_HOSTS:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_BRIDGE_HOST_FORBIDDEN", "message": f"安全限制：桥接地址仅允许回环或宿主网关（{sorted(_ALLOWED_BRIDGE_HOSTS)}）"}
        p_int = int(port or OPENCODE_PORT)
        if p_int < 1 or p_int > 65535:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_INVALID_PORT"}
        cur = self._load_opencode_cfg()
        pw_input = str(password or "").strip()
        eff_pw = pw_input if pw_input else str(cur.get("password") or "")
        svc_live = self._discover_opencode_service_state() if h_clean in ("127.0.0.1", "localhost") else None
        # If the user left password blank and clicked save on the auto-discovered OpenCode service endpoint,
        # keep using that live service's credential rather than overwriting it with a stale password.
        if not pw_input and svc_live is not None and h_clean == svc_live[0] and p_int == svc_live[1]:
            eff_pw = svc_live[2]
        self._save_opencode_bridge_cfg(h_clean, p_int, eff_pw)
        self._oc_fail_until = 0.0
        self._oc_catalog_cache = None

        probe = self._probe_opencode(h_clean, p_int, eff_pw)
        managed_started = False
        bridge_mode = "ring1_local" if h_clean in ("127.0.0.1", "localhost") else "host_bridge"
        eff_host, eff_port = h_clean, p_int
        extra_msg = ""

        if not probe["reachable"] and h_clean in ("127.0.0.1", "localhost"):
            # If user kept default port without entering a new password and OpenCode v2.5+ background service is already running, reuse it directly.
            if p_int == OPENCODE_PORT and not pw_input and svc_live is not None:
                svc_probe = self._probe_opencode(svc_live[0], svc_live[1], svc_live[2])
                if svc_probe.get("reachable") and svc_probe.get("auth_ok"):
                    probe = svc_probe
                    eff_host, eff_port = svc_live[0], svc_live[1]
                    bridge_mode = "opencode_service"
            if not probe["reachable"] and self._find_cli_binary("opencode"):
                started, s_info = self._start_managed_opencode(
                    host="127.0.0.1",
                    port=p_int,
                    password=eff_pw,
                    wait_sec=6.0,
                    persist_cfg=(not eff_pw),
                )
                if started:
                    probe = s_info.get("probe") or self._probe_opencode("127.0.0.1", p_int, str(s_info.get("password") or eff_pw))
                    eff_pw = str(s_info.get("password") or eff_pw)
                    managed_started = bool(s_info.get("managed_started"))
                    bridge_mode = "managed_local" if managed_started else "ring1_local"
                elif s_info.get("message"):
                    extra_msg = str(s_info["message"])

        res_out: Dict[str, Any] = {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "bridge_configured",
            "engine": "opencode",
            "host": eff_host,
            "port": eff_port,
            "bridge_mode": bridge_mode,
            "managed_started": managed_started,
            "password_configured": bool(eff_pw),
            **probe,
        }
        if extra_msg and not (probe.get("reachable") and probe.get("auth_ok")):
            res_out["message"] = extra_msg
        return res_out

    @staticmethod
    def _extract_oc_session_dir(item: Mapping[str, Any]) -> str:
        loc = item.get("location")
        if isinstance(loc, Mapping):
            d = str(loc.get("directory") or "").strip()
            if d:
                return d
        for k in ("directory", "cwd", "workdir"):
            d = str(item.get(k) or "").strip()
            if d:
                return d
        return ""

    @staticmethod
    def _norm_ws_dir_key(path_str: str) -> str:
        raw = str(path_str or "").strip()
        if not raw:
            return ""
        if os.name != "nt" and (re.match(r"^[A-Za-z]:[\\/]", raw) or raw.startswith("\\\\")):
            return raw.replace("\\", "/").rstrip("/").casefold()
        try:
            norm = str(Path(raw).expanduser().resolve())
        except OSError:
            norm = os.path.normpath(raw)
        norm = norm.rstrip("/\\")
        return norm.casefold() if os.name == "nt" else norm

    def _oc_session_matches_workspace(self, item: Mapping[str, Any], mode: str = "") -> bool:
        eff_mode = str(mode or "").strip()
        if not eff_mode:
            _, _, _, eff_mode = self._resolve_opencode_target()
        exp_key = self._norm_ws_dir_key(self._effective_workspace_dir(eff_mode))
        sess_dir = self._extract_oc_session_dir(item)
        if not exp_key or not sess_dir:
            return True
        return self._norm_ws_dir_key(sess_dir) == exp_key

    def _sync_opencode_sessions(self, domain: str = "", scope: str = "") -> bool:
        """Discover existing OpenCode top-level & child subagent sessions scoped to this workspace."""
        _, _, _, oc_mode = self._resolve_opencode_target()
        exp_ws_key = self._norm_ws_dir_key(self._effective_workspace_dir(oc_mode))
        st, data = self._opencode_json("GET", "/api/session", timeout=2.0)
        if st != 200 or not isinstance(data, Mapping):
            return False
        items = data.get("data") if isinstance(data.get("data"), list) else []
        changed = False
        dom_s = str(domain or "").strip()
        sc_s = str(scope or "").strip()
        foreign_oc_ids: set = set()
        with self._lock:
            known_oc = {str(s.get("opencode_session_id") or ""): sid for sid, s in self._sessions.items() if s.get("opencode_session_id")}
            for it in items:
                if not isinstance(it, Mapping):
                    continue
                oc_id = str(it.get("id") or "").strip()
                if not oc_id or oc_id in self._deleted_oc_sessions:
                    continue
                if not self._oc_session_matches_workspace(it, oc_mode):
                    foreign_oc_ids.add(oc_id)
                    if oc_id in known_oc:
                        bad_sid = known_oc.pop(oc_id)
                        if bad_sid.startswith("hs-oc-"):
                            self._sessions.pop(bad_sid, None)
                            self._turn_events.pop(bad_sid, None)
                            for tk in [k for k, v in self._active_by_task.items() if v == bad_sid]:
                                self._active_by_task.pop(tk, None)
                        else:
                            bad_s = self._sessions.get(bad_sid)
                            if bad_s is not None:
                                bad_s["opencode_session_id"] = ""
                                bad_s.pop("opencode_verified_ws_dir", None)
                                bad_s.pop("last_oc_model", None)
                                bad_s.pop("last_oc_thinking", None)
                                bad_s.pop("last_oc_perm", None)
                        changed = True
                    continue
                parent_id = str(it.get("parentID") or "").strip()
                if parent_id and (parent_id in self._deleted_oc_sessions or parent_id in foreign_oc_ids):
                    continue
                ttl = str(it.get("title") or "").strip()
                t_obj = it.get("time") if isinstance(it.get("time"), Mapping) else {}
                c_ms = t_obj.get("created")
                u_ms = t_obj.get("updated") or c_ms
                c_iso = datetime.fromtimestamp(float(c_ms) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(c_ms, (int, float)) and c_ms > 0 else _utc_now()
                u_iso = datetime.fromtimestamp(float(u_ms) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(u_ms, (int, float)) and u_ms > 0 else c_iso
                if parent_id:
                    rec = self._child_subagents.setdefault(oc_id, {
                        "child_session_id": oc_id,
                        "parent_oc_sid": parent_id,
                        "title": ttl or "子代理任务",
                        "status": "completed",
                        "created_at": c_iso,
                    })
                    rec["parent_oc_sid"] = parent_id
                    if ttl:
                        rec["title"] = ttl
                    rec["updated_at"] = u_iso
                    continue
                # Top-level OpenCode session: match "Gewu WebOS · <Domain>/<Scope>" or exact scope token
                if oc_id in known_oc:
                    s_existing = self._sessions.get(known_oc[oc_id])
                    if s_existing is not None:
                        if exp_ws_key and self._extract_oc_session_dir(it):
                            s_existing["opencode_verified_ws_dir"] = exp_ws_key
                        if u_iso > str(s_existing.get("updated_at") or ""):
                            s_existing["updated_at"] = u_iso
                    continue
                m_gw = re.match(r"^Gewu WebOS\s*·\s*([A-Za-z0-9_-]+)/([^\s·]+)", ttl)
                s_dom = ""
                s_sc = ""
                if m_gw:
                    s_dom, s_sc = m_gw.group(1), m_gw.group(2)
                elif dom_s and sc_s and sc_s not in ("default", "0000-default") and sc_s in ttl:
                    s_dom, s_sc = dom_s, sc_s
                if not s_dom or not s_sc:
                    continue
                new_sid = f"hs-oc-{hashlib.sha256(oc_id.encode('utf-8')).hexdigest()[:8]}"
                if new_sid in self._sessions:
                    continue
                self._sessions[new_sid] = {
                    "session_id": new_sid,
                    "opencode_session_id": oc_id,
                    "opencode_verified_ws_dir": exp_ws_key if self._extract_oc_session_dir(it) else "",
                    "engine": "opencode",
                    "domain": s_dom,
                    "scope": s_sc,
                    "project": s_sc if s_sc not in ("default", "0000-default") else "",
                    "title": ttl or f"{s_dom}/{s_sc}",
                    "created_at": c_iso,
                    "updated_at": u_iso,
                    "turns": [],
                }
                self._turn_events.setdefault(new_sid, [])
                known_oc[oc_id] = new_sid
                tkey = f"{s_dom}:{s_sc}"
                cur_act = self._active_by_task.get(tkey)
                cur_sess = self._sessions.get(cur_act or "")
                if not cur_sess or (not cur_sess.get("opencode_session_id") and not cur_sess.get("turns")) or u_iso > str(cur_sess.get("updated_at") or ""):
                    self._active_by_task[tkey] = new_sid
                changed = True
            if foreign_oc_ids:
                for cid in [
                    k for k, v in self._child_subagents.items()
                    if k in foreign_oc_ids or str(v.get("parent_oc_sid") or "") in foreign_oc_ids
                ]:
                    self._child_subagents.pop(cid, None)
                    changed = True
        if changed:
            self._save_persisted_sessions()
        return True

    @staticmethod
    def _clean_user_prompt_display(raw_text: str) -> Tuple[str, List[str]]:
        txt = str(raw_text or "")
        linked_files: List[str] = []
        for m in re.finditer(r'<linked_content\s+path="([^"]+)"', txt):
            fp = m.group(1).strip()
            if fp and fp not in linked_files:
                linked_files.append(fp)
        cut_patterns = (
            r"\n\n<user_instructions>[\s\S]*$",
            r"\n\n\[格物 WebOS 当前锚定上下文\][\s\S]*$",
            r"\n\n\[锚定任务\][\s\S]*$",
            r"\n\n<linked_content[\s\S]*$",
            r"\n\n<editor_selection[\s\S]*$",
            r"\n\n<domain_blueprint_context>[\s\S]*$",
        )
        for pat in cut_patterns:
            txt = re.sub(pat, "", txt)
        return txt.strip(), linked_files

    @staticmethod
    def _normalize_oc_tool_part(pt: Mapping[str, Any], completed_children: Optional[set] = None) -> Dict[str, Any]:
        tid = str(pt.get("id") or pt.get("callID") or "")
        name = str(pt.get("name") or pt.get("toolName") or pt.get("tool") or "tool").strip()
        name_l = name.lower()
        st_obj = pt.get("state") if isinstance(pt.get("state"), Mapping) else {}
        inp = st_obj.get("input") if isinstance(st_obj.get("input"), Mapping) else (pt.get("input") if isinstance(pt.get("input"), Mapping) else {})
        meta = st_obj.get("metadata") if isinstance(st_obj.get("metadata"), Mapping) else (pt.get("metadata") if isinstance(pt.get("metadata"), Mapping) else {})
        status = str(st_obj.get("status") or meta.get("status") or "completed").strip().lower()
        content_raw = st_obj.get("content")
        out_chunks: List[str] = []
        if isinstance(content_raw, list):
            for c in content_raw:
                if isinstance(c, Mapping) and c.get("text"):
                    out_chunks.append(str(c["text"]))
                elif isinstance(c, str):
                    out_chunks.append(c)
        elif isinstance(content_raw, str) and content_raw:
            out_chunks.append(content_raw)
        elif st_obj.get("output"):
            out_chunks.append(str(st_obj.get("output")))
        out_txt = "\n".join(out_chunks).strip()
        if len(out_txt) > 8000:
            out_txt = out_txt[:8000] + "\n...[输出已截断]"

        if name_l in ("shell", "bash", "exec", "terminal"):
            cmd = str(inp.get("command") or meta.get("command") or "").strip()
            desc = str(inp.get("description") or "").strip()
            exit_code = meta.get("exit") if isinstance(meta.get("exit"), int) else (meta.get("exitCode") if isinstance(meta.get("exitCode"), int) else None)
            if exit_code is not None and exit_code != 0 and status == "completed":
                status = "error"
            return {
                "id": tid, "kind": "shell", "tool_name": name, "status": status,
                "command": cmd, "description": desc, "exit_code": exit_code, "output": out_txt,
            }
        if name_l in ("subagent", "task", "delegate", "invoke_subagent"):
            ag = str(inp.get("agent") or meta.get("agent") or inp.get("subagent_type") or "general").strip()
            desc = str(inp.get("description") or inp.get("role") or "子代理任务").strip()
            prm = str(inp.get("prompt") or "").strip()
            child_id = str(meta.get("sessionID") or meta.get("childID") or "").strip()
            sub_st = str(meta.get("status") or status or "running").strip().lower()
            if completed_children and child_id and child_id in completed_children:
                sub_st = "completed"
            return {
                "id": tid, "kind": "subagent", "tool_name": name, "status": sub_st,
                "agent": ag, "description": desc, "prompt": prm[:4000],
                "child_session_id": child_id, "output": out_txt,
            }
        if name_l == "skill":
            sk_id = str(inp.get("id") or inp.get("name") or meta.get("name") or "").strip()
            return {"id": tid, "kind": "skill", "tool_name": name, "status": status, "skill_id": sk_id, "output": ""}
        if name_l in ("read", "read_file", "view"):
            p_val = str(inp.get("path") or inp.get("filePath") or inp.get("file_path") or "").strip()
            return {"id": tid, "kind": "read", "tool_name": name, "status": status, "path": p_val, "output": out_txt[:1500]}
        if name_l in ("write", "write_file"):
            p_val = str(inp.get("path") or inp.get("filePath") or inp.get("file_path") or "").strip()
            return {"id": tid, "kind": "write", "tool_name": name, "status": status, "path": p_val, "output": out_txt[:1200]}
        if name_l in ("edit", "multiedit", "edit_file", "patch"):
            p_val = str(inp.get("path") or inp.get("filePath") or inp.get("file_path") or "").strip()
            return {"id": tid, "kind": "edit", "tool_name": name, "status": status, "path": p_val, "output": out_txt[:1500]}
        if name_l in ("grep", "glob", "find", "list"):
            pat = str(inp.get("pattern") or inp.get("query") or "").strip()
            p_val = str(inp.get("path") or "").strip()
            return {"id": tid, "kind": "search", "tool_name": name, "status": status, "pattern": pat, "path": p_val, "output": out_txt[:1800]}
        if name_l in ("webfetch", "websearch", "fetch", "search_web"):
            tgt = str(inp.get("url") or inp.get("query") or "").strip()
            return {"id": tid, "kind": "web", "tool_name": name, "status": status, "target": tgt, "output": out_txt[:1800]}
        if name_l in ("todowrite", "todoread", "todo"):
            todos = inp.get("todos") if isinstance(inp.get("todos"), list) else []
            return {"id": tid, "kind": "todo", "tool_name": name, "status": status, "todos": todos[:24], "output": out_txt[:1200]}
        return {
            "id": tid, "kind": "other", "tool_name": name, "status": status,
            "summary": json.dumps(inp, ensure_ascii=False)[:260] if inp else "",
            "output": out_txt[:2400],
        }

    def get_session_history(self, sid: str = "", *, oc_session_id: str = "") -> Dict[str, Any]:
        """Fetch full structured Claudian conversation history (or child subagent trace) from OpenCode / local turns."""
        sess: Optional[Dict[str, Any]] = None
        if sid:
            with self._lock:
                sess = dict(self._sessions[sid]) if sid in self._sessions else None
        sess_eng = str((sess or {}).get("engine") or "").strip().lower()
        target_oc = str(oc_session_id or ((sess or {}).get("opencode_session_id") if (not sess or sess_eng in ("", "opencode")) else "") or "").strip()
        if not target_oc:
            local_msgs: List[Dict[str, Any]] = []
            for idx, t in enumerate((sess or {}).get("turns") or []):
                if not isinstance(t, Mapping):
                    continue
                if t.get("user"):
                    local_msgs.append({
                        "role": "user", "id": f"u-{idx}", "turn_id": str(t.get("turn_id") or ""), "text": str(t["user"]),
                        "linked_files": list(t.get("linked_files") or []), "ts": str(t.get("ts") or ""),
                    })
                if t.get("assistant") or t.get("reasoning") or t.get("tools"):
                    local_msgs.append({
                        "role": "assistant", "id": f"a-{idx}", "turn_id": str(t.get("turn_id") or ""),
                        "reasoning": str(t.get("reasoning") or ""),
                        "reasoning_ms": int(t.get("reasoning_ms") or 0),
                        "tools": list(t.get("tools") or []),
                        "text": str(t.get("assistant") or ""),
                        "model": str(t.get("model") or ""),
                        "tokens": dict(t.get("tokens") or {}) if isinstance(t.get("tokens"), Mapping) else {},
                        "completed": True, "escalation": t.get("escalation"), "watchdog": t.get("watchdog"),
                    })
            with self._lock:
                cli_busy = bool(sid and sid in self._active_procs and self._active_procs[sid].poll() is None)
            return {
                "schema": HARNESS_SCHEMA,
                "ok": True,
                "action": "history",
                "session_id": sid,
                "opencode_session_id": "",
                "session_busy": cli_busy,
                "running_subagents": [],
                "messages": local_msgs,
            }

        st, data = self._opencode_json("GET", f"/api/session/{target_oc}/message?order=desc&limit=120", timeout=8.0)
        if st != 200 or not isinstance(data, Mapping):
            # Fallback to locally persisted turns when OpenCode is temporarily offline
            if sess is not None and sess.get("turns"):
                local_fb: List[Dict[str, Any]] = []
                for idx_t, t in enumerate(sess.get("turns") or []):
                    u_t = str(t.get("user") or "").strip()
                    a_t = str(t.get("assistant") or "").strip()
                    if u_t:
                        local_fb.append({"role": "user", "id": f"loc-u-{idx_t}", "text": u_t, "ts": str(t.get("ts") or ""), "linked_files": list(t.get("linked_files") or [])})
                    if a_t:
                        local_fb.append({"role": "assistant", "id": f"loc-a-{idx_t}", "text": a_t, "reasoning": str(t.get("reasoning") or ""), "reasoning_ms": int(t.get("reasoning_ms") or 0), "tools": list(t.get("tools") or []), "tokens": dict(t.get("tokens") or {}), "model": str(t.get("model") or ""), "ts": str(t.get("ts") or "")})
                return {
                    "schema": HARNESS_SCHEMA,
                    "ok": True,
                    "action": "history",
                    "offline_cached": True,
                    "session_id": sid,
                    "opencode_session_id": target_oc,
                    "session_busy": False,
                    "running_subagents": [],
                    "messages": local_fb,
                }
            return {
                "schema": HARNESS_SCHEMA,
                "ok": False,
                "error_code": f"E_HISTORY_HTTP_{st}",
                "session_id": sid,
                "opencode_session_id": target_oc,
                "messages": [],
            }
        raw_list = list(data.get("data") or []) if isinstance(data.get("data"), list) else []
        raw_list.reverse()
        completed_children: set = set()
        for raw_m in raw_list:
            if not isinstance(raw_m, Mapping):
                continue
            if str(raw_m.get("type") or "") == "synthetic":
                mm = raw_m.get("metadata") if isinstance(raw_m.get("metadata"), Mapping) else {}
                cid = str(mm.get("childID") or "").strip()
                if cid and str(mm.get("state") or "completed") in ("completed", "failed", "interrupted"):
                    completed_children.add(cid)
                m_bg = re.search(r'<background-result[^>]*sessionID="([^"]+)"[^>]*state="([^"]+)"', str(raw_m.get("text") or ""))
                if m_bg and m_bg.group(2) in ("completed", "failed", "interrupted"):
                    completed_children.add(m_bg.group(1))

        messages: List[Dict[str, Any]] = []
        running_subagents: List[Dict[str, Any]] = []
        for raw_m in raw_list:
            if not isinstance(raw_m, Mapping):
                continue
            mtype = str(raw_m.get("type") or "").strip().lower()
            mid = str(raw_m.get("id") or "")
            t_obj = raw_m.get("time") if isinstance(raw_m.get("time"), Mapping) else {}
            c_ms = t_obj.get("created")
            ts_iso = datetime.fromtimestamp(float(c_ms) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(c_ms, (int, float)) and c_ms > 0 else ""

            if mtype == "user":
                clean_u, l_files = self._clean_user_prompt_display(str(raw_m.get("text") or ""))
                if clean_u or l_files:
                    messages.append({
                        "role": "user",
                        "id": mid,
                        "text": clean_u,
                        "linked_files": l_files,
                        "ts": ts_iso,
                    })
            elif mtype == "synthetic":
                mm = raw_m.get("metadata") if isinstance(raw_m.get("metadata"), Mapping) else {}
                raw_syn = str(raw_m.get("text") or "")
                child_id = str(mm.get("childID") or "").strip()
                ag = str(mm.get("agent") or "Subagent").strip()
                st_s = str(mm.get("state") or "completed").strip()
                desc = ""
                body_s = raw_syn
                m_tag = re.match(r'^<background-result([^>]*)>([\s\S]*?)</background-result>\s*$', raw_syn.strip())
                if m_tag:
                    attrs_s, body_s = m_tag.group(1), m_tag.group(2).strip()
                    m_sid = re.search(r'sessionID="([^"]+)"', attrs_s)
                    m_st = re.search(r'state="([^"]+)"', attrs_s)
                    m_ds = re.search(r'description="([^"]+)"', attrs_s)
                    if m_sid and not child_id:
                        child_id = m_sid.group(1)
                    if m_st:
                        st_s = m_st.group(1)
                    if m_ds:
                        desc = m_ds.group(1)
                messages.append({
                    "role": "subagent_wakeup",
                    "id": mid,
                    "child_session_id": child_id,
                    "agent": ag,
                    "description": desc or f"子代理 {ag} 后台回调",
                    "state": st_s,
                    "output": body_s[:6000],
                    "ts": ts_iso,
                })
            elif mtype == "assistant":
                parts = raw_m.get("content") if isinstance(raw_m.get("content"), list) else (raw_m.get("parts") if isinstance(raw_m.get("parts"), list) else [])
                r_chunks: List[str] = []
                r_ms = 0
                t_chunks: List[str] = []
                tools_out: List[Dict[str, Any]] = []
                for pt in parts:
                    if not isinstance(pt, Mapping):
                        continue
                    pt_type = str(pt.get("type") or "").strip().lower()
                    if pt_type == "reasoning":
                        rt = str(pt.get("text") or "").strip()
                        if rt:
                            r_chunks.append(rt)
                        pt_t = pt.get("time") if isinstance(pt.get("time"), Mapping) else {}
                        if isinstance(pt_t.get("created"), (int, float)) and isinstance(pt_t.get("completed"), (int, float)):
                            r_ms += max(0, int(pt_t["completed"] - pt_t["created"]))
                    elif pt_type == "text":
                        tt = str(pt.get("text") or "")
                        if tt:
                            t_chunks.append(tt)
                    elif "tool" in pt_type:
                        norm_t = self._normalize_oc_tool_part(pt, completed_children=completed_children)
                        tools_out.append(norm_t)
                        if norm_t["kind"] == "subagent" and norm_t.get("child_session_id") and norm_t.get("status") == "running":
                            running_subagents.append({
                                "child_session_id": norm_t["child_session_id"],
                                "agent": norm_t.get("agent") or "general",
                                "description": norm_t.get("description") or "子代理任务",
                                "status": "running",
                            })
                m_info = raw_m.get("model") if isinstance(raw_m.get("model"), Mapping) else {}
                m_lbl = f"{m_info.get('providerID', '')}/{m_info.get('id', '')}".strip("/")
                tok_obj = raw_m.get("tokens") if isinstance(raw_m.get("tokens"), Mapping) else {}
                cache_obj = tok_obj.get("cache") if isinstance(tok_obj.get("cache"), Mapping) else {}
                tokens_norm = {
                    "input": int(tok_obj.get("input") or 0),
                    "output": int(tok_obj.get("output") or 0),
                    "reasoning": int(tok_obj.get("reasoning") or 0),
                    "cache_read": int(cache_obj.get("read") or 0),
                }
                is_done = bool(t_obj.get("completed"))
                if r_chunks or tools_out or t_chunks:
                    messages.append({
                        "role": "assistant",
                        "id": mid,
                        "reasoning": "\n\n".join(r_chunks).strip(),
                        "reasoning_ms": r_ms,
                        "tools": tools_out,
                        "text": "\n\n".join(t_chunks).strip(),
                        "model": m_lbl,
                        "tokens": tokens_norm,
                        "completed": is_done,
                        "ts": ts_iso,
                    })

        with self._lock:
            is_busy = (target_oc in self._busy_oc_sessions) or bool(messages and messages[-1].get("role") == "assistant" and not messages[-1].get("completed"))
        usage = self.get_session_usage(sid) if sid else {}
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "history",
            "session_id": sid,
            "opencode_session_id": target_oc,
            "session_busy": is_busy,
            "running_subagents": running_subagents,
            "usage": usage if usage.get("ok") else {},
            "messages": messages,
        }

    def _start_bg_event_watcher(self) -> None:
        if self._bg_thread is not None and self._bg_thread.is_alive():
            return
        self._bg_thread = threading.Thread(target=self._bg_watch_opencode_events, name="gewu-oc-sse-watcher", daemon=True)
        self._bg_thread.start()

    def _find_sid_by_oc(self, oc_sid: str) -> Optional[str]:
        if not oc_sid:
            return None
        with self._lock:
            for sid, s in self._sessions.items():
                if str(s.get("opencode_session_id") or "") == oc_sid:
                    return sid
        return None

    def _bg_watch_opencode_events(self) -> None:
        """Always-on background daemon watching OpenCode `/api/event` for subagent completions & autonomous wakeups."""
        backoff = 1.0
        while not self._stop_evt.is_set():
            host, port, pw, _mode = self._resolve_opencode_target()
            if not _tcp_alive(host, port, timeout=0.4):
                if self._oc_online_state is not False:
                    self._oc_online_state = False
                    self.event_hub.publish("harness.connection", {"opencode_online": False})
                self._stop_evt.wait(min(backoff, 4.0))
                backoff = min(backoff * 1.5, 4.0)
                continue

            conn: Optional[http.client.HTTPConnection] = None
            try:
                hdrs = self._opencode_headers(pw)
                hdrs["Accept"] = "text/event-stream"
                hdrs.pop("Content-Type", None)
                conn = http.client.HTTPConnection(host, port, timeout=25)
                conn.request("GET", "/api/event", headers=hdrs)
                resp = conn.getresponse()
                if resp.status != 200:
                    conn.close()
                    self._stop_evt.wait(2.5)
                    continue
                backoff = 1.0
                if self._oc_online_state is not True:
                    self._oc_online_state = True
                    self._oc_fail_until = 0.0
                    self._oc_catalog_cache = None
                    self.event_hub.publish("harness.connection", {"opencode_online": True})

                while not self._stop_evt.is_set():
                    try:
                        raw_ln = resp.readline()
                    except socket.timeout:
                        continue
                    if not raw_ln:
                        break
                    ln = raw_ln.decode("utf-8", errors="replace").strip()
                    if not ln.startswith("data:"):
                        continue
                    pl_s = ln[5:].strip()
                    if not pl_s.startswith("{"):
                        continue
                    try:
                        ev = json.loads(pl_s)
                    except json.JSONDecodeError:
                        continue
                    self._handle_bg_oc_event(ev)
            except (OSError, http.client.HTTPException, Exception):  # noqa: BLE001
                self._oc_catalog_cache = None
                if self._oc_online_state is not False:
                    self._oc_online_state = False
                    self.event_hub.publish("harness.connection", {"opencode_online": False})
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except OSError:
                        pass
            self._stop_evt.wait(min(backoff, 4.0))
            backoff = min(backoff * 1.5, 4.0)

    def _handle_bg_oc_event(self, ev: Mapping[str, Any]) -> None:
        et = str(ev.get("type") or "")
        ed = ev.get("data") if isinstance(ev.get("data"), Mapping) else {}
        info = ed.get("info") if isinstance(ed.get("info"), Mapping) else {}
        oc_sid = str(ed.get("sessionID") or info.get("sessionID") or info.get("id") or "").strip()
        if not oc_sid:
            return

        # 1. Track child subagent session creation & lifecycle!
        if et == "session.created":
            parent_oc = str(ed.get("parentID") or info.get("parentID") or "").strip()
            ttl = str(ed.get("title") or info.get("title") or "子代理任务").strip()
            if parent_oc:
                with self._lock:
                    self._child_subagents[oc_sid] = {
                        "child_session_id": oc_sid,
                        "parent_oc_sid": parent_oc,
                        "title": ttl,
                        "status": "running",
                        "created_at": _utc_now(),
                        "updated_at": _utc_now(),
                    }
                    self._busy_oc_sessions.add(oc_sid)
                p_sid = self._find_sid_by_oc(parent_oc) or ""
                self.event_hub.publish("harness.bg_event", {
                    "kind": "subagent_status",
                    "session_id": p_sid,
                    "parent_oc_sid": parent_oc,
                    "child_session_id": oc_sid,
                    "title": ttl,
                    "status": "running",
                })
            return

        with self._lock:
            child_rec = self._child_subagents.get(oc_sid)
            is_fg = oc_sid in self._fg_streaming_oc

        if child_rec is not None:
            parent_oc = str(child_rec.get("parent_oc_sid") or "")
            p_sid = self._find_sid_by_oc(parent_oc) or ""
            if et in ("session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"):
                new_st = "completed" if et.endswith("succeeded") else ("error" if et.endswith("failed") else "interrupted")
                with self._lock:
                    child_rec["status"] = new_st
                    child_rec["updated_at"] = _utc_now()
                    self._busy_oc_sessions.discard(oc_sid)
                self.event_hub.publish("harness.bg_event", {
                    "kind": "subagent_status",
                    "session_id": p_sid,
                    "parent_oc_sid": parent_oc,
                    "child_session_id": oc_sid,
                    "title": str(child_rec.get("title") or ""),
                    "status": new_st,
                })
            return

        # 2. Top-level parent session events: track busy state & relay autonomous background turns!
        p_sid = self._find_sid_by_oc(oc_sid) or ""
        if et == "session.step.started":
            with self._lock:
                self._busy_oc_sessions.add(oc_sid)
            if not is_fg and p_sid:
                self.event_hub.publish("harness.bg_event", {
                    "kind": "bg_turn_started",
                    "session_id": p_sid,
                    "opencode_session_id": oc_sid,
                })
        elif et == "session.reasoning.delta" and not is_fg and p_sid:
            dlt = str(ed.get("delta") or "")
            if dlt:
                self.event_hub.publish("harness.bg_event", {
                    "kind": "bg_reasoning_delta",
                    "session_id": p_sid,
                    "opencode_session_id": oc_sid,
                    "delta": dlt,
                })
        elif et == "session.text.delta" and not is_fg and p_sid:
            dlt = str(ed.get("delta") or "")
            if dlt:
                self.event_hub.publish("harness.bg_event", {
                    "kind": "bg_text_delta",
                    "session_id": p_sid,
                    "opencode_session_id": oc_sid,
                    "delta": dlt,
                })
        elif et in ("session.tool.called", "session.tool.completed", "session.tool.error", "shell.created") and not is_fg and p_sid:
            tool_ev = self._parse_live_oc_tool_event(et, ed, info)
            if tool_ev:
                self.event_hub.publish("harness.bg_event", {
                    "kind": "bg_tool_call",
                    "session_id": p_sid,
                    "opencode_session_id": oc_sid,
                    "tool": tool_ev,
                })
        elif et in ("session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"):
            with self._lock:
                self._busy_oc_sessions.discard(oc_sid)
                if p_sid and p_sid in self._sessions:
                    self._sessions[p_sid]["updated_at"] = _utc_now()
            if not is_fg:
                self._save_persisted_sessions()
                if p_sid:
                    self.event_hub.publish("harness.bg_event", {
                        "kind": "bg_turn_done",
                        "session_id": p_sid,
                        "opencode_session_id": oc_sid,
                        "outcome": et.rsplit(".", 1)[-1],
                    })
                self.event_hub.publish("domains.updated", {"action": "opencode_bg_turn_done", "opencode_session_id": oc_sid})

    def _parse_live_oc_tool_event(self, et: str, ed: Mapping[str, Any], info: Mapping[str, Any], tool_inputs: Optional[Dict[str, Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
        if et == "shell.created":
            cid = str(info.get("id") or ed.get("id") or "")
            cmd = str(info.get("command") or ed.get("command") or "").strip()
            if not cmd:
                return None
            return {
                "id": cid or f"sh-{secrets.token_hex(3)}",
                "kind": "shell",
                "tool_name": "shell",
                "status": str(info.get("status") or "running"),
                "command": cmd,
                "exit_code": None,
                "output": "",
            }
        tid = str(ed.get("id") or ed.get("callID") or "")
        tname = str(ed.get("name") or ed.get("toolName") or ed.get("tool") or "").strip()
        inp = ed.get("input") if isinstance(ed.get("input"), Mapping) else {}
        if not inp and tool_inputs and tid in tool_inputs:
            inp = tool_inputs[tid]
        meta = ed.get("metadata") if isinstance(ed.get("metadata"), Mapping) else {}
        if not tname and tool_inputs and tid in tool_inputs:
            tname = str(tool_inputs[tid].get("_tool_name") or "tool")
        if not tname:
            tname = "tool"
        st = "error" if et.endswith("error") else ("completed" if et.endswith("completed") else "running")
        synth_pt = {
            "id": tid,
            "name": tname,
            "state": {
                "status": st,
                "input": inp,
                "metadata": meta,
                "output": ed.get("output") or "",
            },
        }
        return self._normalize_oc_tool_part(synth_pt)

    def _proxy_opencode(
        self,
        sid: str,
        prompt: str,
        sess: Dict[str, Any],
        *,
        active_file: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        prep, err_obj = self._prepare_opencode_turn(
            sess,
            prompt,
            active_file=active_file,
            model=model,
            thinking=thinking,
            permission_mode=permission_mode,
            link_active_file=link_active_file,
            selection_text=selection_text,
            domain_context=domain_context,
        )
        if err_obj is not None:
            return err_obj
        if prep is None:
            return None
        host, port, hdrs, oc_sid = prep["host"], prep["port"], prep["hdrs"], prep["oc_sid"]
        eff_model, eff_think, eff_perm = prep["eff_model"], prep["eff_think"], prep["eff_perm"]
        before_snap = prep["before_snap"]

        try:
            conn = http.client.HTTPConnection(host, port, timeout=30)
            try:
                conn.request("POST", f"/api/session/{oc_sid}/prompt", body=json.dumps({"text": prep["eff_text"]}, ensure_ascii=False).encode("utf-8"), headers=hdrs)
                r2 = conn.getresponse()
                raw2 = r2.read().decode("utf-8", errors="replace")
            finally:
                conn.close()
            if r2.status not in (200, 201, 202):
                return {"error": f"HTTP_{r2.status}", "reply": f"OpenCode 请求失败（HTTP {r2.status}）：{raw2[:300]}"}

            conn_w = http.client.HTTPConnection(host, port, timeout=180)
            try:
                conn_w.request("POST", f"/api/experimental/session/{oc_sid}/wait", body=b"{}", headers=hdrs)
                rw = conn_w.getresponse()
                rw.read()
            finally:
                conn_w.close()

            after_snap = self._snapshot_writable_hashes(active_file, str(sess.get("domain") or ""), str(sess.get("scope") or sess.get("project") or ""))
            changed_files = sorted(rp for rp, h in after_snap.items() if before_snap.get(rp) != h)
            if active_file and active_file.lstrip("/") in after_snap:
                sess["last_oc_file_sha"] = after_snap[active_file.lstrip("/")]

            conn_m = http.client.HTTPConnection(host, port, timeout=15)
            try:
                conn_m.request("GET", f"/api/session/{oc_sid}/message?limit=3&type=assistant&order=desc", headers=hdrs)
                rm = conn_m.getresponse()
                rawm = rm.read().decode("utf-8", errors="replace")
            finally:
                conn_m.close()
            if rm.status != 200:
                return None
            msgs = list((json.loads(rawm) or {}).get("data") or [])
            if not msgs:
                return None

            latest = msgs[0]
            content = latest.get("content") if isinstance(latest, Mapping) else []
            model_info = latest.get("model") if isinstance(latest.get("model"), Mapping) else {}
            model_label = f"{model_info.get('providerID', '')}/{model_info.get('id', '')}".strip("/")
            texts: List[str] = []
            tools_out: List[Dict[str, Any]] = []
            turn_evts: List[Dict[str, Any]] = []
            for rp in changed_files:
                self.event_hub.publish("workbench.file_changed", {"rel_path": rp, "sha16": after_snap.get(rp, ""), "source": "opencode"})
                turn_evts.append(self._emit(sid, "turn.tool_activity", {"tool": f"热同步编辑区: {rp.split('/')[-1]}", "ok": True}))
            for pt in (content or []):
                if not isinstance(pt, Mapping):
                    continue
                ptype = str(pt.get("type") or "").lower()
                if ptype == "reasoning":
                    r_txt = str(pt.get("text") or "").strip()
                    if r_txt:
                        turn_evts.append(self._emit(sid, "turn.reasoning_delta", {"delta": r_txt[:800]}))
                elif "tool" in ptype:
                    t_name = str(pt.get("toolName") or pt.get("name") or pt.get("tool") or ptype)
                    tools_out.append(self._normalize_oc_tool_part(pt))
                    turn_evts.append(self._emit(sid, "turn.tool_activity", {"tool": t_name, "ok": True}))
                elif ptype == "text":
                    t_txt = str(pt.get("text") or "")
                    if t_txt:
                        texts.append(t_txt)
                        turn_evts.append(self._emit(sid, "turn.text_delta", {"delta": t_txt}))

            final_txt = "\n\n".join(texts).strip()
            if not final_txt:
                return None
            sess["updated_at"] = _utc_now()
            self._save_persisted_sessions()
            usage = self.get_session_usage(sid)
            return {
                "reply": final_txt,
                "tools": tools_out,
                "events": turn_evts,
                "opencode_session_id": oc_sid,
                "model": model_label or eff_model,
                "thinking": eff_think or "default",
                "permission_mode": eff_perm,
                "usage": usage,
                "changed_files": changed_files,
            }
        except (OSError, http.client.HTTPException, json.JSONDecodeError):
            return None

    def _prepare_opencode_turn(
        self,
        sess: Dict[str, Any],
        prompt: str,
        *,
        active_file: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Ensure OpenCode session exists, apply model/variant/agent, and build structured prompt context."""
        host, port, pw, _mode = self._resolve_opencode_target()
        if not _tcp_alive(host, port, timeout=0.5):
            return None, None
        hdrs = self._opencode_headers(pw)
        saved = self.get_settings()["settings"]
        vis_models = [str(x).strip() for x in (saved.get("visible_models") or []) if str(x).strip()]
        explicit_m = str(model or "").strip()
        eff_model = str(explicit_m or saved.get("selected_model") or (vis_models[0] if vis_models else "") or "").strip()
        if not explicit_m and vis_models and eff_model not in vis_models:
            eff_model = vis_models[0]
        eff_think = str(thinking or (saved.get("thinking_by_model") or {}).get(eff_model) or "").strip().lower()
        eff_perm = str(permission_mode or saved.get("permission_mode") or "normal").strip().lower()
        if eff_perm not in ("plan", "normal", "auto"):
            eff_perm = "normal"

        cur_dom = str(sess.get("domain") or "GewuResearch").strip()
        eff_sc = self._resolve_effective_scope(cur_dom, str(sess.get("scope") or sess.get("project") or "default").strip())
        sess["scope"] = eff_sc
        if eff_sc not in ("default", "0000-default"):
            sess["project"] = eff_sc

        eff_ws_dir = self._effective_workspace_dir(_mode)
        exp_ws_key = self._norm_ws_dir_key(eff_ws_dir)
        oc_sid = str(sess.get("opencode_session_id") or "")
        if oc_sid and exp_ws_key and str(sess.get("opencode_verified_ws_dir") or "") != exp_ws_key:
            st_chk, d_chk = self._opencode_json("GET", f"/api/session/{oc_sid}", timeout=3.0)
            if st_chk == 200 and isinstance(d_chk, Mapping):
                inner_chk = d_chk.get("data") if isinstance(d_chk.get("data"), Mapping) else d_chk
                if isinstance(inner_chk, Mapping) and not self._oc_session_matches_workspace(inner_chk, _mode):
                    oc_sid = ""
                    sess["opencode_session_id"] = ""
                    sess.pop("opencode_verified_ws_dir", None)
                    sess.pop("last_oc_model", None)
                    sess.pop("last_oc_thinking", None)
                    sess.pop("last_oc_perm", None)
                    self._save_persisted_sessions()
                else:
                    sess["opencode_verified_ws_dir"] = exp_ws_key
            elif st_chk == 404:
                oc_sid = ""
                sess["opencode_session_id"] = ""
                sess.pop("opencode_verified_ws_dir", None)
                sess.pop("last_oc_model", None)
                sess.pop("last_oc_thinking", None)
                sess.pop("last_oc_perm", None)
                self._save_persisted_sessions()
        is_first = not oc_sid
        if not oc_sid:
            conn = http.client.HTTPConnection(host, port, timeout=15)
            title = f"Gewu WebOS · {cur_dom}/{eff_sc}"
            create_body: Dict[str, Any] = {"title": title}
            if eff_ws_dir:
                create_body["location"] = {"directory": eff_ws_dir}
            try:
                conn.request("POST", "/api/session", body=json.dumps(create_body, ensure_ascii=False).encode("utf-8"), headers=hdrs)
                r1 = conn.getresponse()
                raw1 = r1.read().decode("utf-8", errors="replace")
            except (OSError, http.client.HTTPException):
                return None, None
            finally:
                conn.close()
            if r1.status == 401:
                return None, {"error": "E_OPENCODE_AUTH_REQUIRED", "reply": "OpenCode 服务端要求口令认证，请在「⚙️ 设置与引擎」填入启动时的 `OPENCODE_SERVER_PASSWORD`。"}
            if r1.status not in (200, 201):
                return None, None
            s_obj = json.loads(raw1 or "{}")
            data1 = s_obj.get("data") if isinstance(s_obj.get("data"), Mapping) else s_obj
            oc_sid = str(data1.get("id") or "")
            if not oc_sid:
                return None, None
            sess["opencode_session_id"] = oc_sid
            sess["opencode_verified_ws_dir"] = exp_ws_key
            sess["updated_at"] = _utc_now()
            self._save_persisted_sessions()

        if eff_model and "/" in eff_model and (eff_model != sess.get("last_oc_model") or eff_think != sess.get("last_oc_thinking")):
            pid, mid = eff_model.split("/", 1)
            m_ref: Dict[str, str] = {"providerID": pid, "id": mid}
            if eff_think and eff_think != "default":
                m_ref["variant"] = eff_think
            st_sm, _ = self._opencode_json("POST", f"/api/session/{oc_sid}/model", body={"model": m_ref}, timeout=6.0)
            if st_sm in (200, 201, 204):
                sess["last_oc_model"] = eff_model
                sess["last_oc_thinking"] = eff_think

        if eff_perm != sess.get("last_oc_perm"):
            target_agent = "plan" if eff_perm == "plan" else "build"
            st_sa, _ = self._opencode_json("POST", f"/api/session/{oc_sid}/agent", body={"agent": target_agent}, timeout=6.0)
            if st_sa in (200, 201, 204):
                sess["last_oc_perm"] = eff_perm

        ctx_blocks: List[str] = []
        if is_first:
            sys_p = str(saved.get("system_prompt") or "").strip()
            if sys_p:
                ctx_blocks.append(f"<user_instructions>\n{sys_p}\n</user_instructions>")
            prior_blk = self._build_prior_turns_context(sess) if hasattr(self, "_build_prior_turns_context") else ""
            if prior_blk:
                ctx_blocks.append(prior_blk)
        self._ensure_session_actor(sess, "opencode", eff_model)
        anchor_blk = self._build_fast_anchor_context(sess, eff_perm=eff_perm, mode=_mode, is_first=is_first)
        if anchor_blk:
            ctx_blocks.append(anchor_blk)

        if link_active_file and active_file:
            cur_sha = self._file_sha16(active_file)
            host_attr = f' host_path="{self.host_data_root}/{active_file}"' if (self.host_data_root and _mode == "host_bridge") else ""
            if is_first or active_file != sess.get("last_oc_file") or cur_sha != sess.get("last_oc_file_sha"):
                excerpt = self._read_linked_excerpt(active_file, max_chars=3200)
                if excerpt:
                    ctx_blocks.append(f'<linked_content path="{active_file}"{host_attr}>\n{excerpt}\n</linked_content>')
                else:
                    ctx_blocks.append(f'<linked_content path="{active_file}"{host_attr} />')
                sess["last_oc_file"] = active_file
                sess["last_oc_file_sha"] = cur_sha
            else:
                ctx_blocks.append(f'<linked_content path="{active_file}"{host_attr} />')

        sel_clean = str(selection_text or "").strip()
        if sel_clean:
            ctx_blocks.append(f'<editor_selection path="{active_file or "current"}">\n{sel_clean[:2500]}\n</editor_selection>')

        d_blk = self._format_domain_context_block(domain_context, sess=sess, is_first=is_first)
        if d_blk:
            ctx_blocks.append(d_blk)

        eff_text = (prompt + "\n\n" + "\n\n".join(ctx_blocks)) if ctx_blocks else prompt
        before_snap = self._snapshot_writable_hashes(active_file, cur_dom, eff_sc)
        return {
            "host": host, "port": port, "hdrs": hdrs, "oc_sid": oc_sid,
            "eff_model": eff_model, "eff_think": eff_think, "eff_perm": eff_perm,
            "eff_text": eff_text, "before_snap": before_snap,
        }, None

    def _stream_opencode_turn(
        self,
        sid: str,
        sess: Dict[str, Any],
        text: str,
        emit_chunk: Callable[[Dict[str, Any]], None],
        *,
        active_file: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
    ) -> None:
        try:
            prep, err_obj = self._prepare_opencode_turn(
                sess, text, active_file=active_file, model=model, thinking=thinking,
                permission_mode=permission_mode, link_active_file=link_active_file,
                selection_text=selection_text, domain_context=domain_context,
            )
        except (OSError, json.JSONDecodeError) as exc:
            err_msg = f"OpenCode 连接异常：{exc}"
            emit_chunk({"type": "error", "error_code": "E_OPENCODE_PREP", "message": err_msg})
            emit_chunk({
                "type": "done",
                "schema": HARNESS_SCHEMA,
                "ok": False,
                "action": "turn_done",
                "session_id": sid,
                "engine": "opencode",
                "error_code": "E_OPENCODE_PREP",
                "reply": err_msg,
                "message": err_msg,
            })
            return

        if err_obj is not None:
            emit_chunk({"type": "done", "ok": False, "session_id": sid, "engine": "opencode", **err_obj})
            return
        if prep is None:
            # OpenCode unreachable -> fall back cleanly to local gateway while preserving permission_mode & context
            res = self.run_turn(
                sid,
                text,
                active_file=active_file,
                model=model,
                thinking=thinking,
                permission_mode=permission_mode,
                link_active_file=link_active_file,
                selection_text=selection_text,
                domain_context=domain_context,
                _skip_remote_proxy=True,
            )
            for ev in (res.get("events") or []):
                if isinstance(ev, Mapping) and ev.get("type"):
                    emit_chunk(dict(ev))
            emit_chunk({"type": "done", **res})
            return

        host, port, hdrs, oc_sid = prep["host"], prep["port"], prep["hdrs"], prep["oc_sid"]
        eff_model, eff_think, eff_perm = prep["eff_model"], prep["eff_think"], prep["eff_perm"]
        before_snap = prep["before_snap"]
        with self._lock:
            if sid in self._active_turns:
                emit_chunk({"type": "done", "ok": False, "session_id": sid, "engine": "opencode", "error": "E_TURN_ALREADY_ACTIVE", "reply": "当前会话正在生成回复，请等待本轮完成或先停止后再发送。"})
                return
            self._active_turns.add(sid)
            self._fg_streaming_oc.add(oc_sid)
            self._busy_oc_sessions.add(oc_sid)

        # 1) Open OpenCode /api/event SSE stream BEFORE submitting prompt so zero early deltas are missed
        sse_conn = http.client.HTTPConnection(host, port, timeout=20)
        sse_hdrs = dict(hdrs)
        sse_hdrs["Accept"] = "text/event-stream"
        sse_hdrs.pop("Content-Type", None)
        reasoning_parts: List[str] = []
        text_parts: List[str] = []
        live_model = eff_model
        seen_tools: set = set()
        tool_inputs: Dict[str, Dict[str, Any]] = {}
        turn_id = f"trn-{secrets.token_hex(6)}"
        ts_start = _utc_now()
        turn_err = ""
        was_interrupted = False
        oc_wd_consec_errs = 0
        oc_wd_kill: Optional[Dict[str, str]] = None
        oc_wd_warnings: List[Dict[str, str]] = []
        oc_wd_escalation: Optional[Dict[str, Any]] = None
        t_start = time.monotonic()
        t_reason_start = 0.0
        t_reason_end = 0.0

        try:
            sse_conn.request("GET", "/api/event", headers=sse_hdrs)
            sse_resp = sse_conn.getresponse()
            if sse_resp.status != 200:
                raise OSError(f"SSE status {sse_resp.status}")
            pending_sse_lines: List[bytes] = []
            first_line = sse_resp.readline()
            if first_line:
                pending_sse_lines.append(first_line)

            # 2) Submit prompt asynchronously on separate connection
            p_conn = http.client.HTTPConnection(host, port, timeout=30)
            try:
                p_conn.request("POST", f"/api/session/{oc_sid}/prompt", body=json.dumps({"text": prep["eff_text"]}, ensure_ascii=False).encode("utf-8"), headers=hdrs)
                r2 = p_conn.getresponse()
                raw2 = r2.read().decode("utf-8", errors="replace")
            finally:
                p_conn.close()
            if r2.status not in (200, 201, 202):
                err_msg = f"OpenCode 请求失败（HTTP {r2.status}）：{raw2[:300]}"
                self._append_copilot_ledger(
                    sess,
                    turn_id=turn_id,
                    ts_start=ts_start,
                    duration_ms=int((time.monotonic() - t_start) * 1000),
                    engine="opencode",
                    model=live_model or eff_model,
                    thinking=eff_think or "default",
                    permission_mode=eff_perm,
                    active_file=active_file,
                    user_prompt=text,
                    assistant_reply=err_msg,
                    ok=False,
                    error=err_msg,
                )
                emit_chunk({"type": "done", "ok": False, "session_id": sid, "turn_id": turn_id, "engine": "opencode", "reply": err_msg})
                return

            emit_chunk({
                "type": "meta", "session_id": sid, "turn_id": turn_id, "opencode_session_id": oc_sid,
                "scope": sess.get("scope") or "", "model": live_model,
                "thinking": eff_think or "default", "permission_mode": eff_perm,
            })

            # 3) Relay real-time SSE chunks until execution terminates (including rich shell & subagent cards!)
            deadline = time.monotonic() + 300.0
            finished_cleanly = False
            while time.monotonic() < deadline:
                try:
                    raw_ln = pending_sse_lines.pop(0) if pending_sse_lines else sse_resp.readline()
                except socket.timeout:
                    emit_chunk({"type": "ping"})
                    continue
                if not raw_ln:
                    break
                ln = raw_ln.decode("utf-8", errors="replace").strip()
                if not ln.startswith("data:"):
                    continue
                payload_s = ln[5:].strip()
                if not payload_s.startswith("{"):
                    continue
                try:
                    ev = json.loads(payload_s)
                except json.JSONDecodeError:
                    continue
                et = str(ev.get("type") or "")
                ed = ev.get("data") if isinstance(ev.get("data"), Mapping) else {}
                info = ed.get("info") if isinstance(ed.get("info"), Mapping) else {}

                # Child subagent session spawned by this parent session!
                if et == "session.created":
                    parent_oc = str(ed.get("parentID") or info.get("parentID") or "").strip()
                    child_oc = str(ed.get("sessionID") or info.get("id") or "").strip()
                    ttl_c = str(ed.get("title") or info.get("title") or "子代理任务").strip()
                    if parent_oc == oc_sid and child_oc:
                        emit_chunk({
                            "type": "subagent_status",
                            "session_id": sid,
                            "child_session_id": child_oc,
                            "title": ttl_c,
                            "status": "running",
                        })
                    continue

                ev_oc = str(ed.get("sessionID") or info.get("sessionID") or "").strip()
                if ev_oc != oc_sid:
                    continue

                if et == "session.step.started":
                    m_obj = ed.get("model") if isinstance(ed.get("model"), Mapping) else {}
                    if m_obj.get("providerID") and m_obj.get("id"):
                        live_model = f"{m_obj['providerID']}/{m_obj['id']}"
                        emit_chunk({"type": "meta", "model": live_model, "thinking": eff_think or "default", "permission_mode": eff_perm})
                elif et == "session.reasoning.delta":
                    dlt = str(ed.get("delta") or "")
                    if dlt:
                        if not t_reason_start:
                            t_reason_start = time.monotonic()
                        t_reason_end = time.monotonic()
                        reasoning_parts.append(dlt)
                        emit_chunk({"type": "reasoning_delta", "delta": dlt})
                elif et == "session.reasoning.ended":
                    if t_reason_start:
                        t_reason_end = time.monotonic()
                elif et == "session.text.delta":
                    dlt = str(ed.get("delta") or "")
                    if dlt:
                        text_parts.append(dlt)
                        emit_chunk({"type": "text_delta", "delta": dlt})
                elif et == "session.tool.input.ended":
                    tid = str(ed.get("id") or "")
                    raw_in = str(ed.get("text") or "").strip()
                    if tid and raw_in.startswith("{"):
                        try:
                            parsed_in = json.loads(raw_in)
                            if isinstance(parsed_in, dict):
                                tool_inputs[tid] = parsed_in
                        except json.JSONDecodeError:
                            pass
                elif et in ("session.tool.called", "session.tool.started", "session.tool.running", "session.tool.progress", "session.tool.completed", "session.tool.error", "shell.created"):
                    tool_card = self._parse_live_oc_tool_event(et, ed, info, tool_inputs=tool_inputs)
                    if tool_card is not None:
                        emit_chunk({"type": "tool_call", "tool": tool_card})
                        tname = str(tool_card.get("tool_name") or "tool")
                        key = f"{et}:{tool_card.get('id')}:{tname}"
                        if key not in seen_tools and et in ("session.tool.called", "session.tool.started", "session.tool.completed", "session.tool.error", "shell.created"):
                            seen_tools.add(key)
                            emit_chunk({"type": "tool_activity", "tool": tname, "status": str(tool_card.get("status") or ""), "ok": (et != "session.tool.error")})
                            if et == "session.tool.error":
                                oc_wd_consec_errs += 1
                            elif et == "session.tool.completed":
                                oc_wd_consec_errs = 0
                            oc_hit = evaluate_watchdog_tool(tool_card, permission_mode=eff_perm, consecutive_errors=oc_wd_consec_errs)
                            if oc_hit is not None:
                                if oc_hit["action"] == "kill":
                                    oc_wd_kill = dict(oc_hit)
                                    oc_wd_escalation = {
                                        "type": "watchdog_halt", "severity": oc_hit["severity"], "code": oc_hit["code"],
                                        "title": oc_hit["title"], "detail": oc_hit["detail"], "turn_id": turn_id, "session_id": sid,
                                    }
                                    emit_chunk({"type": "escalation_card", "data": oc_wd_escalation})
                                    self._emit(sid, "turn.escalation_card", oc_wd_escalation)
                                    self._opencode_json("POST", f"/api/session/{oc_sid}/interrupt?resume=false", body={}, timeout=3.0)
                                    turn_err = f"[{oc_hit['code']}] {oc_hit['title']}：{oc_hit['detail']}"
                                    finished_cleanly = True
                                    break
                                elif len(oc_wd_warnings) < 8:
                                    oc_wd_warnings.append(dict(oc_hit))
                                    emit_chunk({"type": "tool_activity", "tool": f"Watchdog[{oc_hit['code']}]: {oc_hit['title']}", "status": "warn", "ok": False})
                elif et in ("session.execution.succeeded", "session.execution.interrupted"):
                    finished_cleanly = True
                    if et == "session.execution.interrupted":
                        was_interrupted = True
                    break
                elif et in ("session.execution.failed", "session.error"):
                    finished_cleanly = True
                    err_info = ed.get("error")
                    turn_err = str((err_info.get("message") if isinstance(err_info, Mapping) else err_info) or "OpenCode 执行失败")
                    break
            if not finished_cleanly and not turn_err and time.monotonic() >= deadline:
                turn_err = "OpenCode 流式等待超过 300s（后台可能仍在执行，可稍后刷新会话查看结果）"
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
            turn_err = f"流式通道中断：{exc}"
        finally:
            with self._lock:
                self._active_turns.discard(sid)
                self._fg_streaming_oc.discard(oc_sid)
                self._busy_oc_sessions.discard(oc_sid)
            try:
                sse_conn.close()
            except OSError:
                pass

        final_txt = "".join(text_parts).strip()
        final_reasoning = "".join(reasoning_parts).strip()
        reasoning_ms = int((t_reason_end - t_reason_start) * 1000) if (t_reason_start and t_reason_end >= t_reason_start) else 0
        final_tools: List[Dict[str, Any]] = []
        tokens_norm: Dict[str, int] = {}

        # Fetch authoritative final assistant message(s) so shell exit codes/outputs & subagent child IDs are 100% complete!
        st_m, dm = self._opencode_json("GET", f"/api/session/{oc_sid}/message?limit=4&type=assistant&order=desc", timeout=10.0)
        if st_m == 200 and isinstance(dm, Mapping):
            msgs = list(dm.get("data") or [])
            if msgs and isinstance(msgs[0], Mapping):
                m0 = msgs[0]
                fallback_parts: List[str] = []
                for pt in (m0.get("content") or []):
                    if not isinstance(pt, Mapping):
                        continue
                    pty = str(pt.get("type") or "").lower()
                    if pty == "text" and pt.get("text") and not text_parts:
                        fallback_parts.append(str(pt["text"]))
                    elif "tool" in pty:
                        final_tools.append(self._normalize_oc_tool_part(pt))
                if fallback_parts and not text_parts:
                    final_txt = "\n\n".join(fallback_parts).strip()
                tok_obj = m0.get("tokens") if isinstance(m0.get("tokens"), Mapping) else {}
                cache_obj = tok_obj.get("cache") if isinstance(tok_obj.get("cache"), Mapping) else {}
                tokens_norm = {
                    "input": int(tok_obj.get("input") or 0),
                    "output": int(tok_obj.get("output") or 0),
                    "reasoning": int(tok_obj.get("reasoning") or 0),
                    "cache_read": int(cache_obj.get("read") or 0),
                }
                if final_txt and not text_parts:
                    emit_chunk({"type": "text_delta", "delta": final_txt})

        for tc in final_tools:
            emit_chunk({"type": "tool_call", "tool": tc})

        # Post-turn disk diff watch -> hot-sync WebOS Studio editor!
        after_snap = self._snapshot_writable_hashes(active_file, str(sess.get("domain") or ""), str(sess.get("scope") or sess.get("project") or ""))
        changed_files = sorted(rp for rp, h in after_snap.items() if before_snap.get(rp) != h)
        deleted_files = sorted(rp for rp in before_snap if rp not in after_snap)
        if active_file and active_file.lstrip("/") in after_snap:
            sess["last_oc_file_sha"] = self._file_sha16(active_file) or after_snap[active_file.lstrip("/")]
        for rp in changed_files:
            sha_c = self._file_sha16(rp)
            self.event_hub.publish("workbench.file_changed", {"rel_path": rp, "sha16": sha_c, "source": "opencode"})
            emit_chunk({"type": "tool_activity", "tool": f"热同步编辑区: {rp.split('/')[-1]}", "status": "synced", "ok": True})
        for rp in deleted_files:
            self.event_hub.publish("workbench.file_deleted", {"rel_path": rp, "source": "opencode"})

        oc_wd_record: Optional[Dict[str, Any]] = None
        if oc_wd_kill is not None or oc_wd_warnings:
            oc_wd_record = {
                "triggered": oc_wd_kill is not None,
                "action": "kill" if oc_wd_kill is not None else "warn",
                **({"code": oc_wd_kill["code"], "severity": oc_wd_kill["severity"], "detail": oc_wd_kill["detail"]} if oc_wd_kill else {}),
                **({"warnings": oc_wd_warnings} if oc_wd_warnings else {}),
            }

        usage = self.get_session_usage(sid)
        with self._lock:
            sess["updated_at"] = _utc_now()
            if final_txt or turn_err or was_interrupted or final_tools or changed_files or deleted_files:
                sess["turns"].append({
                    "ts": _utc_now(),
                    "turn_id": turn_id,
                    "user": text,
                    "assistant": final_txt or turn_err or ("（已由用户中断）" if was_interrupted else ""),
                    "reasoning": final_reasoning,
                    "reasoning_ms": reasoning_ms,
                    "tools": final_tools,
                    "changed_files": changed_files,
                    "deleted_files": deleted_files,
                    "tokens": tokens_norm,
                    "model": live_model or eff_model,
                    "interrupted": was_interrupted,
                    "error": turn_err,
                    "escalation": oc_wd_escalation,
                    "watchdog": oc_wd_record,
                })
        self._save_persisted_sessions()
        self._append_copilot_ledger(
            sess,
            turn_id=turn_id,
            ts_start=ts_start,
            duration_ms=int((time.monotonic() - t_start) * 1000),
            engine="opencode",
            model=live_model or eff_model,
            thinking=eff_think or "default",
            permission_mode=eff_perm,
            active_file=active_file,
            user_prompt=text,
            assistant_reply=final_txt or turn_err or ("（已由用户中断）" if was_interrupted else ""),
            reasoning=final_reasoning,
            reasoning_ms=reasoning_ms,
            tools=final_tools,
            changed_files=changed_files,
            deleted_files=deleted_files,
            tokens=tokens_norm,
            ok=(not bool(turn_err)) and (not was_interrupted) and (oc_wd_kill is None),
            interrupted=was_interrupted,
            error=turn_err,
            escalation=oc_wd_escalation,
            watchdog=oc_wd_record,
        )

        emit_chunk({
            "type": "done",
            "schema": HARNESS_SCHEMA,
            "ok": (not bool(turn_err)) and (not was_interrupted) and (oc_wd_kill is None),
            "interrupted": was_interrupted,
            "watchdog_triggered": oc_wd_kill is not None,
            **({"watchdog": oc_wd_record} if oc_wd_record else {}),
            **({"escalation": oc_wd_escalation} if oc_wd_escalation else {}),
            "action": "turn_done",
            "session_id": sid,
            "turn_id": turn_id,
            "engine": "opencode",
            "model": live_model or eff_model,
            "thinking": eff_think or "default",
            "permission_mode": eff_perm,
            "opencode_session_id": oc_sid,
            "usage": usage,
            "tokens": tokens_norm,
            "tools": final_tools,
            "reasoning_ms": reasoning_ms,
            "changed_files": changed_files,
            "reply": final_txt or turn_err or "（无正文输出）",
            "reasoning": final_reasoning,
            "message": turn_err,
        })

    _VALID_ENGINES = ("opencode", "antigravity", "codex", "deepseek", "openclaw", "local-gateway", "external")

    def _build_prior_turns_context(self, sess: Mapping[str, Any], *, max_turns: int = 6, max_chars: int = 3600) -> str:
        """Compact recap of prior local turns so a newly switched engine inherits conversation context."""
        raw_turns = sess.get("turns") if isinstance(sess.get("turns"), list) else []
        if not raw_turns:
            return ""
        chunks: List[str] = []
        used = 0
        for t in raw_turns[-max_turns:]:
            if not isinstance(t, Mapping):
                continue
            u_txt = str(t.get("user") or "").strip()
            a_txt = str(t.get("assistant") or "").strip()
            if not u_txt and not a_txt:
                continue
            if len(u_txt) > 500:
                u_txt = u_txt[:500] + "…"
            if len(a_txt) > 800:
                a_txt = a_txt[:800] + "…"
            part = f"User: {u_txt}\nAssistant: {a_txt}"
            if used + len(part) > max_chars and chunks:
                break
            chunks.append(part)
            used += len(part)
        if not chunks:
            return ""
        return (
            "<prior_conversation_history>\n"
            "以下为本会话切换执行引擎前的历史对话摘录，请在此上下文基础上继续协同：\n"
            + "\n---\n".join(chunks)
            + "\n</prior_conversation_history>"
        )

    def _snapshot_opencode_turns_if_empty(self, oc_sid: str) -> List[Dict[str, Any]]:
        """Best-effort snapshot of OpenCode remote turns into local turns before detaching OpenCode."""
        if not oc_sid or not hasattr(self, "get_session_history"):
            return []
        try:
            hist = self.get_session_history("", oc_session_id=oc_sid)
        except Exception:  # noqa: BLE001
            return []
        if not isinstance(hist, Mapping) or not hist.get("ok"):
            return []
        msgs = hist.get("messages") if isinstance(hist.get("messages"), list) else []
        turns_out: List[Dict[str, Any]] = []
        cur_u: Optional[Dict[str, Any]] = None
        for m in msgs:
            if not isinstance(m, Mapping):
                continue
            role = str(m.get("role") or "")
            if role == "user":
                if cur_u is not None:
                    turns_out.append(cur_u)
                cur_u = {
                    "ts": str(m.get("ts") or _utc_now()),
                    "turn_id": str(m.get("turn_id") or ""),
                    "user": str(m.get("text") or ""),
                    "assistant": "",
                    "reasoning": "",
                    "tools": [],
                    "model": "",
                    "linked_files": list(m.get("linked_files") or []),
                }
            elif role == "assistant":
                if cur_u is None:
                    cur_u = {
                        "ts": str(m.get("ts") or _utc_now()),
                        "turn_id": str(m.get("turn_id") or ""),
                        "user": "",
                        "assistant": "",
                        "reasoning": "",
                        "tools": [],
                        "model": "",
                        "linked_files": [],
                    }
                if m.get("text"):
                    cur_u["assistant"] = (cur_u["assistant"] + "\n\n" + str(m["text"])).strip() if cur_u["assistant"] else str(m["text"])
                if m.get("reasoning"):
                    cur_u["reasoning"] = str(m["reasoning"])
                if m.get("tools"):
                    cur_u["tools"] = list(m["tools"])
                if m.get("model"):
                    cur_u["model"] = str(m["model"])
                if m.get("tokens"):
                    cur_u["tokens"] = dict(m["tokens"]) if isinstance(m["tokens"], Mapping) else {}
                turns_out.append(cur_u)
                cur_u = None
        if cur_u is not None:
            turns_out.append(cur_u)
        return turns_out[-self._MAX_TURNS_PER_SESSION :]

    def _switch_session_engine(self, sid: str, new_engine: str) -> Dict[str, Any]:
        """Switch an existing session's execution engine in-place while preserving local conversation history."""
        sid_clean = str(sid or "").strip()
        eng = str(new_engine or "").strip().lower()[:32]
        if eng not in self._VALID_ENGINES:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_INVALID_ENGINE", "message": f"不支持的引擎 '{eng}'"}

        need_oc_snapshot = ""
        with self._lock:
            sess = self._sessions.get(sid_clean)
            if sess is None:
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
            prev_eng = str(sess.get("engine") or "local-gateway").strip().lower()
            if prev_eng == eng:
                return {"schema": HARNESS_SCHEMA, "ok": True, "action": "session_updated", "changed": False, "session": dict(sess)}
            if sid_clean in self._active_turns or (sid_clean in self._active_procs and self._active_procs[sid_clean].poll() is None):
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_BUSY", "message": "当前会话正在生成中，请先停止后再切换引擎"}
            old_oc = str(sess.get("opencode_session_id") or "").strip()
            if prev_eng == "opencode" and old_oc and not (sess.get("turns") or []):
                need_oc_snapshot = old_oc

        snap_turns = self._snapshot_opencode_turns_if_empty(need_oc_snapshot) if need_oc_snapshot else []

        with self._lock:
            sess = self._sessions.get(sid_clean)
            if sess is None:
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
            if sid_clean in self._active_turns or (sid_clean in self._active_procs and self._active_procs[sid_clean].poll() is None):
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_BUSY", "message": "当前会话正在生成中，请先停止后再切换引擎"}
            if snap_turns and not (sess.get("turns") or []):
                sess["turns"] = snap_turns
            old_oc = str(sess.get("opencode_session_id") or "").strip()
            if old_oc:
                self._deleted_oc_sessions.add(old_oc)
                self._busy_oc_sessions.discard(old_oc)
                self._fg_streaming_oc.discard(old_oc)
            for k in (
                "opencode_session_id", "agy_conversation_id", "codex_thread_id",
                "dsh_session_id", "openclaw_session_id", "openclaw_agent_id",
                "last_oc_file", "last_oc_file_sha", "last_oc_model",
                "last_oc_thinking", "last_oc_perm", "requested_model",
                "last_cli_file", "last_cli_file_sha",
                "last_anchored_scope", "last_anchored_perm",
                "gewu_actor", "gewu_session_id", "gewu_badge",
            ):
                sess.pop(k, None)
            sess["engine"] = eng
            sess["updated_at"] = _utc_now()
            out = dict(sess)
        self._save_persisted_sessions()
        self.event_hub.publish("session.updated", {
            "session_id": sid_clean,
            "engine": str(out.get("engine") or ""),
            "title": str(out.get("title") or ""),
            "pinned": bool(out.get("pinned")),
            "domain": str(out.get("domain") or ""),
            "scope": str(out.get("scope") or ""),
        })
        return {"schema": HARNESS_SCHEMA, "ok": True, "action": "session_updated", "changed": True, "session": out}

