#!/usr/bin/env python3
"""Unified Ring 1 Headless Harness Stream Bridge (Core Session Store, Settings & Turn Dispatcher)."""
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

_CLI_MOD = _load_svc_mod("_gewu_svc_harness_cli", "harness_cli_drivers.py")
_OC_MOD = _load_svc_mod("_gewu_svc_harness_oc", "harness_opencode.py")


class HarnessBridge(_CLI_MOD.HarnessCliDriversMixin, _OC_MOD.HarnessOpencodeMixin):
    """Unified Ring 1 chat engine adapter (OpenCode / Codex / Local-Gateway / External)."""

    _MAX_IN_MEMORY_SESSIONS = 80
    _MAX_TURNS_PER_SESSION = 24
    _MAX_TURN_EVENTS_PER_SESSION = 300
    _MAX_DELETED_OC_SESSIONS = 200
    _MAX_CHILD_SUBAGENTS = 100
    _MAX_SCHEMA_ANCHOR_CACHE = 128

    def __init__(
        self,
        data_root: Path,
        event_hub: DesktopEventHub,
        rpc_caller: Callable[[List[str], str], Dict[str, Any]],
        *,
        runtime_root: Optional[Path] = None,
        ws_root: Optional[Path] = None,
        enable_bg_watcher: bool = False,
    ) -> None:
        self.data_root = data_root.resolve()
        self.event_hub = event_hub
        self.rpc_caller = rpc_caller
        default_rt = (ws_root / ".runtime") if ws_root is not None else Path(os.environ.get("GEWU_RUNTIME_ROOT") or "/opt/gewu/runtime")
        self.runtime_root = (runtime_root or default_rt).resolve()
        self.ws_root = ws_root.resolve() if ws_root is not None else None
        self.host_data_root = str(os.environ.get("GEWU_HOST_DATA_ROOT") or "").strip().rstrip("/")
        self.host_ws_root = str(os.environ.get("GEWU_HOST_WS_ROOT") or "").strip().rstrip("/")
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._active_by_task: Dict[str, str] = {}
        self._turn_events: Dict[str, List[Dict[str, Any]]] = {}
        self._turn_event_offsets: Dict[str, int] = {}
        self._child_subagents: Dict[str, Dict[str, Any]] = {}
        self._busy_oc_sessions: set = set()
        self._fg_streaming_oc: set = set()
        self._deleted_oc_sessions: set = set()
        self._active_procs: Dict[str, subprocess.Popen] = {}
        self._active_turns: set = set()
        self._interrupted_sids: set = set()
        self._cli_catalog_cache: Dict[str, Tuple[float, List[Dict[str, Any]], str]] = {}
        self._cli_disk_loaded = False
        self._cli_refreshing: set = set()
        self._openclaw_ws_agents: Dict[str, str] = {}
        self._openclaw_catalog_fp: str = ""
        self._oc_fail_until: float = 0.0
        self._oc_catalog_cache: Optional[Tuple[float, Dict[str, Any]]] = None
        self._schema_anchor_cache: Dict[str, Tuple[float, str]] = {}
        self._oc_online_state: Optional[bool] = None
        self._stop_evt = threading.Event()
        self._bg_thread: Optional[threading.Thread] = None
        self._load_persisted_sessions()
        self._init_opencode_runtime(enable_bg_watcher=enable_bg_watcher)

    def close(self) -> None:
        self._stop_evt.set()
        self._stop_managed_opencode()
        with self._lock:
            procs = list(self._active_procs.values())
            self._active_procs.clear()
        for p in procs:
            _terminate_proc_tree(p, wait_sec=1.5)

    def _effective_workspace_dir(self, mode: str = "ring1_local") -> str:
        """Resolve the Gewu workspace root where AGENTS.md & .agents/skills/ reside so all engines anchor inside Gewu."""
        if mode == "host_bridge" and self.host_ws_root:
            return self.host_ws_root
        if self.ws_root is not None:
            return str(self.ws_root)
        if mode == "host_bridge" and self.host_data_root:
            return self.host_data_root
        return str(self.data_root)

    def _external_data_root_if_disjoint(self) -> str:
        """Return data_root when external volumes sit outside ws_root so CLIs can stay rooted at ws_root via --add-dir."""
        if self.ws_root is None:
            return ""
        try:
            ws_r = self.ws_root.resolve()
            dr_r = self.data_root.resolve()
            if dr_r == ws_r or ws_r in dr_r.parents:
                return ""
            return str(dr_r)
        except OSError:
            return ""

    def _sessions_store_path(self) -> Path:
        return self.runtime_root / "harness-sessions.json"

    def _copilot_ledger_dir(self) -> Path:
        return self.runtime_root / "copilot-ledger"

    def _append_copilot_ledger(
        self,
        sess: Mapping[str, Any],
        *,
        turn_id: str,
        ts_start: str,
        duration_ms: int = 0,
        engine: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        active_file: str = "",
        linked_files: Sequence[str] = (),
        user_prompt: str = "",
        assistant_reply: str = "",
        reasoning: str = "",
        reasoning_ms: int = 0,
        tools: Sequence[Mapping[str, Any]] = (),
        changed_files: Sequence[str] = (),
        deleted_files: Sequence[str] = (),
        tokens: Optional[Mapping[str, Any]] = None,
        ok: bool = True,
        interrupted: bool = False,
        error: str = "",
        escalation: Optional[Mapping[str, Any]] = None,
        watchdog: Optional[Mapping[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Append one redacted, hash-chained turn record to `.runtime/copilot-ledger/<YYYYMM>.jsonl`."""
        ts_end = _utc_now()
        ym = ts_end[:7].replace("-", "") or datetime.now(timezone.utc).strftime("%Y%m")
        ldir = self._copilot_ledger_dir()
        sid = str(sess.get("session_id") or "").strip()
        gw_sid = str(sess.get("gewu_session_id") or (f"webos-{sid}" if sid else "")).strip()
        gw_actor = str(sess.get("gewu_actor") or "").strip()
        eng = str(engine or sess.get("engine") or "local-gateway").strip()
        remote_sid = str(
            sess.get("opencode_session_id")
            or sess.get("agy_conversation_id")
            or sess.get("codex_thread_id")
            or sess.get("dsh_session_id")
            or sess.get("openclaw_session_id")
            or ""
        ).strip()
        clean_tools = [_compact_tool_record(t) for t in (tools or []) if isinstance(t, Mapping)][:64]
        clean_tokens: Dict[str, int] = {}
        if isinstance(tokens, Mapping):
            for tk, tv in tokens.items():
                try:
                    clean_tokens[str(tk)[:32]] = int(tv or 0)
                except (TypeError, ValueError):
                    pass
        extra_repls: List[Tuple[str, str]] = [
            (str(self.data_root), "vol://"),
            (os.path.realpath(self.data_root), "vol://"),
        ]
        if self.host_data_root:
            extra_repls.append((self.host_data_root, "vol://"))
        if self.ws_root is not None:
            extra_repls.extend([
                (str(self.ws_root), "<workspace>"),
                (os.path.realpath(self.ws_root), "<workspace>"),
            ])
        raw_entry: Dict[str, Any] = {
            "schema": COPILOT_LEDGER_SCHEMA,
            "seq": 1,
            "prev_hash": "0" * 16,
            "turn_id": str(turn_id or f"trn-{secrets.token_hex(6)}")[:64],
            "ts": ts_end,
            "ts_start": str(ts_start or ts_end),
            "duration_ms": max(0, int(duration_ms or 0)),
            "session_id": sid,
            "gewu_session_id": gw_sid,
            "gewu_actor": gw_actor,
            "engine": eng,
            "model": str(model or sess.get("last_oc_model") or eng)[:128],
            "thinking": str(thinking or sess.get("last_oc_thinking") or "default")[:32],
            "permission_mode": str(permission_mode or sess.get("last_oc_perm") or "normal")[:32],
            "domain": str(sess.get("domain") or "GewuResearch").strip(),
            "scope": str(sess.get("scope") or sess.get("project") or "default").strip(),
            "active_file": str(active_file or "")[:300],
            "linked_files": [str(x)[:300] for x in (linked_files or [])][:24],
            "user_prompt": str(user_prompt or "")[:8000],
            "assistant_reply": str(assistant_reply or "")[:12000],
            "reasoning_summary": str(reasoning or "")[:4000],
            "reasoning_ms": max(0, int(reasoning_ms or 0)),
            "tools": clean_tools,
            "changed_files": [str(x)[:300] for x in (changed_files or [])][:100],
            "deleted_files": [str(x)[:300] for x in (deleted_files or [])][:100],
            "tokens": clean_tokens,
            "ok": bool(ok),
            "interrupted": bool(interrupted),
            "error": str(error or "")[:1000],
            "escalation": dict(escalation) if isinstance(escalation, Mapping) else None,
            "watchdog": dict(watchdog) if isinstance(watchdog, Mapping) else None,
            "remote_session_id": remote_sid[:128],
        }
        redacted_entry = _redact_ledger_obj(raw_entry, extra_repls=extra_repls)
        with self._io_lock:
            try:
                if ldir.is_symlink():
                    return None
                ldir.mkdir(parents=True, exist_ok=True)
                try:
                    os.chmod(ldir, 0o700)
                except OSError:
                    pass
                lfile = ldir / f"{ym}.jsonl"
                lck_p = ldir / ".ledger.lock"
                if lfile.is_symlink() or lck_p.is_symlink():
                    return None
                with lck_p.open("a+b") as lfp:
                    try:
                        os.chmod(lck_p, 0o600)
                    except OSError:
                        pass
                    if os.name == "nt":
                        import msvcrt
                        lfp.seek(0, os.SEEK_END)
                        if lfp.tell() == 0:
                            lfp.write(b"0")
                            lfp.flush()
                        lfp.seek(0)
                        msvcrt.locking(lfp.fileno(), msvcrt.LK_LOCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(lfp.fileno(), fcntl.LOCK_EX)
                    try:
                        next_seq = 1
                        prev_hash = "0" * 16
                        if lfile.is_file():
                            last_raw = ""
                            line_cnt_fallback = 0
                            with lfile.open("rb") as rfp:
                                rfp.seek(0, os.SEEK_END)
                                fsz = rfp.tell()
                                tail_sz = min(fsz, 65536)
                                if tail_sz > 0:
                                    rfp.seek(fsz - tail_sz)
                                    tail_lines = [ln for ln in rfp.read(tail_sz).decode("utf-8", errors="replace").splitlines() if ln.strip()]
                                    if tail_lines and (tail_sz == fsz or len(tail_lines) >= 2):
                                        last_raw = tail_lines[-1]
                                        line_cnt_fallback = len(tail_lines)
                            if not last_raw and fsz > 0:
                                lines_ex = [ln for ln in lfile.read_text("utf-8", errors="replace").splitlines() if ln.strip()]
                                if lines_ex:
                                    last_raw = lines_ex[-1]
                                    line_cnt_fallback = len(lines_ex)
                            if last_raw:
                                prev_hash = hashlib.sha256((last_raw + "\n").encode("utf-8")).hexdigest()[:16]
                                try:
                                    last_obj = json.loads(last_raw)
                                    next_seq = int(last_obj.get("seq") or line_cnt_fallback) + 1
                                except (json.JSONDecodeError, ValueError, TypeError):
                                    next_seq = max(1, line_cnt_fallback) + 1
                        redacted_entry["seq"] = next_seq
                        redacted_entry["prev_hash"] = prev_hash
                        line_out = json.dumps(redacted_entry, ensure_ascii=False) + "\n"
                        with lfile.open("a", encoding="utf-8", newline="\n") as fp:
                            fp.write(line_out)
                            fp.flush()
                            os.fsync(fp.fileno())
                        try:
                            os.chmod(lfile, 0o600)
                        except OSError:
                            pass
                    finally:
                        if os.name == "nt":
                            import msvcrt
                            lfp.seek(0)
                            msvcrt.locking(lfp.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(lfp.fileno(), fcntl.LOCK_UN)
                return redacted_entry
            except OSError:
                return None

    def get_copilot_ledger(self, *, domain: str = "", scope: str = "", session_id: str = "", turn_id: str = "", limit: int = 100) -> Dict[str, Any]:
        return read_copilot_ledger(self.runtime_root, domain=domain, scope=scope, session_id=session_id, turn_id=turn_id, limit=limit)

    def _load_persisted_sessions(self) -> None:
        p = self._sessions_store_path()
        if not p.is_file() or p.is_symlink():
            return
        try:
            obj = json.loads(p.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(obj, Mapping):
            return
        raw_sess = obj.get("sessions")
        raw_act = obj.get("active_by_task")
        raw_del = obj.get("deleted_opencode_sessions")
        with self._lock:
            if isinstance(raw_del, list):
                for oc_id in raw_del:
                    s_oc = str(oc_id or "").strip()
                    if s_oc:
                        self._deleted_oc_sessions.add(s_oc)
            if isinstance(raw_sess, Mapping):
                for sid, rec in raw_sess.items():
                    if isinstance(rec, Mapping) and str(rec.get("session_id") or sid).strip():
                        s_copy = dict(rec)
                        s_copy["session_id"] = str(rec.get("session_id") or sid).strip()
                        s_copy.setdefault("turns", [])
                        self._sessions[s_copy["session_id"]] = s_copy
                        self._turn_events.setdefault(s_copy["session_id"], [])
            if isinstance(raw_act, Mapping):
                for tk, sid in raw_act.items():
                    if str(tk).strip() and str(sid).strip() in self._sessions:
                        self._active_by_task[str(tk).strip()] = str(sid).strip()

    def _save_persisted_sessions(self) -> None:
        with self._io_lock:
            with self._lock:
                compact_sessions: Dict[str, Any] = {}
                # Keep up to _MAX_IN_MEMORY_SESSIONS sessions (pinned first, then most recently updated)
                ordered = sorted(
                    self._sessions.values(),
                    key=lambda s: (1 if s.get("pinned") else 0, str(s.get("pinned_at") or ""), str(s.get("updated_at") or s.get("created_at") or "")),
                    reverse=True,
                )[: self._MAX_IN_MEMORY_SESSIONS]
                keep_ids = {str(s["session_id"]) for s in ordered if s.get("session_id")}
                keep_live_ids = keep_ids | set(self._active_turns) | set(self._active_procs.keys())
                for s in ordered:
                    sid = str(s["session_id"])
                    trimmed_turns = list(s.get("turns") or [])[-self._MAX_TURNS_PER_SESSION :]
                    s["turns"] = trimmed_turns
                    compact_sessions[sid] = {
                        "session_id": sid,
                        "opencode_session_id": str(s.get("opencode_session_id") or ""),
                        "agy_conversation_id": str(s.get("agy_conversation_id") or ""),
                        "codex_thread_id": str(s.get("codex_thread_id") or ""),
                        "dsh_session_id": str(s.get("dsh_session_id") or ""),
                        "openclaw_session_id": str(s.get("openclaw_session_id") or ""),
                        "openclaw_agent_id": str(s.get("openclaw_agent_id") or ""),
                        "parent_session_id": str(s.get("parent_session_id") or ""),
                        "spawn_source": str(s.get("spawn_source") or ""),
                        "copilot_depth": int(s.get("copilot_depth") or 0),
                        "requested_model": str(s.get("requested_model") or ""),
                        "engine": str(s.get("engine") or "local-gateway"),
                        "domain": str(s.get("domain") or "GewuResearch"),
                        "scope": str(s.get("scope") or "default"),
                        "project": str(s.get("project") or ""),
                        "title": str(s.get("title") or ""),
                        "pinned": bool(s.get("pinned")),
                        "pinned_at": str(s.get("pinned_at") or ""),
                        "created_at": str(s.get("created_at") or ""),
                        "updated_at": str(s.get("updated_at") or s.get("created_at") or ""),
                        "last_oc_model": str(s.get("last_oc_model") or ""),
                        "last_oc_thinking": str(s.get("last_oc_thinking") or ""),
                        "last_oc_perm": str(s.get("last_oc_perm") or ""),
                        "gewu_actor": str(s.get("gewu_actor") or ""),
                        "gewu_session_id": str(s.get("gewu_session_id") or ""),
                        "cli_usage_tokens": dict(s.get("cli_usage_tokens") or {}) if isinstance(s.get("cli_usage_tokens"), Mapping) else {},
                        "compaction_count": int(s.get("compaction_count") or 0),
                        "compact_summary": str(s.get("compact_summary") or "")[:3000],
                        "turns": trimmed_turns,
                    }
                act_clean = {k: v for k, v in self._active_by_task.items() if v in keep_ids}
                del_oc_clean = sorted(self._deleted_oc_sessions)[-self._MAX_DELETED_OC_SESSIONS :]
                # Evict stale sessions & auxiliary state in-memory so long-running daemons stay bounded
                stale_sids = [sid for sid in list(self._sessions.keys()) if sid not in keep_live_ids]
                for stale_sid in stale_sids:
                    self._sessions.pop(stale_sid, None)
                    self._turn_events.pop(stale_sid, None)
                    self._turn_event_offsets.pop(stale_sid, None)
                self._active_by_task = {k: v for k, v in self._active_by_task.items() if v in keep_live_ids}
                if len(self._deleted_oc_sessions) > self._MAX_DELETED_OC_SESSIONS:
                    self._deleted_oc_sessions = set(del_oc_clean)
                if len(self._child_subagents) > self._MAX_CHILD_SUBAGENTS:
                    kept_oc_parents = {
                        str(s.get("opencode_session_id") or "")
                        for s in self._sessions.values()
                        if s.get("opencode_session_id")
                    }
                    sub_items = sorted(
                        self._child_subagents.items(),
                        key=lambda kv: (
                            1 if str(kv[1].get("status") or "").lower() in ("running", "busy", "active") else 0,
                            1 if str(kv[1].get("parent_oc_id") or "") in kept_oc_parents else 0,
                            str(kv[1].get("updated_at") or kv[1].get("created_at") or ""),
                        ),
                        reverse=True,
                    )[: self._MAX_CHILD_SUBAGENTS]
                    self._child_subagents = dict(sub_items)
            try:
                self.runtime_root.mkdir(parents=True, exist_ok=True)
                dst = self._sessions_store_path()
                fd, tmp = tempfile.mkstemp(prefix=".hss-", suffix=".tmp", dir=str(self.runtime_root))
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                        fp.write(json.dumps({
                            "schema": "gewu.harness-sessions/v1",
                            "updated_at": _utc_now(),
                            "active_by_task": act_clean,
                            "deleted_opencode_sessions": del_oc_clean,
                            "sessions": compact_sessions,
                        }, ensure_ascii=False, indent=2) + "\n")
                        fp.flush()
                        os.fsync(fp.fileno())
                    os.chmod(tmp, 0o600)
                    os.replace(tmp, dst)
                except Exception:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
            except OSError:
                pass

    _LEGACY_NON_TASK_DIRS = frozenset({
        "90-system", "S10-system", "00-index", "00-dropzone", "10-journal",
        "20-library", "30-artifacts", "40-memory", "50-projects", "60-workbench",
        "70-exports", "K01-decision", "K02-workbench", "M01-decision", "M02-workbench",
    })

    def _load_hidden_task_keys(self) -> set:
        p = self.data_root / ".gewu" / "hidden-tasks.json"
        if not p.is_file() or p.is_symlink():
            return set()
        try:
            raw = json.loads(p.read_text("utf-8"))
            if isinstance(raw, Mapping):
                return {str(k).strip() for k in raw.keys() if str(k).strip()}
            if isinstance(raw, list):
                return {str(x).strip() for x in raw if str(x).strip()}
        except (OSError, json.JSONDecodeError):
            pass
        return set()

    def _resolve_effective_scope(self, domain: str, scope: str) -> str:
        sc = str(scope or "").strip()
        if not sc or sc in ("default", "0000-default"):
            # Keep unbound free-chat sessions on "default" instead of hijacking an existing task directory.
            return "default"
        return sc

    def _settings_path(self) -> Path:
        return self.runtime_root / "webos-settings.json"

    _CODENAME_POOL = ("Atlas", "Orion", "Nova", "Vega", "Lyra", "Cyrus", "Kestrel", "Mira", "Solis", "Helios", "Sora", "Taro")

    def _generate_default_codename(self) -> str:
        import secrets as _sec
        base = self._CODENAME_POOL[_sec.randbelow(len(self._CODENAME_POOL))]
        return f"{base}-{_sec.token_hex(2)}"

    def _default_settings(self) -> Dict[str, Any]:
        return {
            "user_codename": "",
            "volumes_path": "volumes",
            "selected_engine": "",
            "visible_models": [],
            "visible_models_by_engine": {},
            "selected_model": "",
            "selected_model_by_engine": {},
            "thinking_by_model": {},
            "permission_mode": "normal",
            "system_prompt": "",
            "auto_link_active_file": True,
            "chat_font_scale": 100,
            "send_on_ctrl_enter": False,
            "auto_scroll": True,
        }

    def _read_space_identity(self) -> Tuple[str, str]:
        eff_ws = self.ws_root or Path(__file__).resolve().parents[2]
        sp_md = eff_ws / "GewuSpace" / "SPACE.md"
        sname, sid = "", ""
        if sp_md.is_file() and not sp_md.is_symlink():
            try:
                txt = sp_md.read_text("utf-8", errors="replace")
                m_fm = re.match(r"^---\s*\n(.*?)\n---", txt, re.S)
                if m_fm:
                    for ln in m_fm.group(1).splitlines():
                        if ":" not in ln:
                            continue
                        k, v = ln.split(":", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        if k == "space_name" and v:
                            sname = v
                        elif k == "space_id" and v:
                            sid = v
            except OSError:
                pass
        return sname, sid

    def get_settings(self) -> Dict[str, Any]:
        base = self._default_settings()
        p = self._settings_path()
        loaded_ok = False
        if p.is_file() and not p.is_symlink():
            try:
                obj = json.loads(p.read_text("utf-8"))
                if isinstance(obj, Mapping):
                    loaded_ok = True
                    for k in base:
                        if k in obj:
                            base[k] = obj[k]
            except (OSError, json.JSONDecodeError):
                pass
        # Ensure user always has a stable default codename (<常用代号>-<4hex>)
        if not str(base.get("user_codename") or "").strip():
            base["user_codename"] = self._generate_default_codename()
            try:
                self._persist_settings_dict(base)
            except OSError:
                pass
        if not str(base.get("volumes_path") or "").strip():
            base["volumes_path"] = "volumes"
        if str(base.get("selected_engine") or "").strip().lower() not in ("", "opencode", "antigravity", "codex", "deepseek", "openclaw", "local-gateway", "external"):
            base["selected_engine"] = ""
        vis_m = [str(x).strip() for x in (base.get("visible_models") or []) if str(x).strip()]
        base["visible_models"] = vis_m
        sel_m = str(base.get("selected_model") or "").strip()
        if vis_m and (not sel_m or sel_m not in vis_m):
            base["selected_model"] = vis_m[0]
            try:
                self._persist_settings_dict(base)
            except OSError:
                pass
        _ = loaded_ok
        eff_vol = self.host_data_root or str(self.data_root)
        sp_name, sp_id = self._read_space_identity()
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "settings",
            "settings": base,
            "workspace_info": {
                "space_name": sp_name,
                "space_id": sp_id,
                "workspace_root": str(self.ws_root),
                "effective_volumes_path": eff_vol,
                "runtime_mode": "container" if (os.environ.get("GEWU_RUNTIME_MODE") == "container" and Path("/.dockerenv").is_file()) else "host",
                "default_volumes_path": "volumes",
            },
        }

    def _persist_settings_dict(self, cur: Mapping[str, Any]) -> None:
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        cfg_p = self._settings_path()
        fd, tmp = tempfile.mkstemp(prefix=".wos-", suffix=".tmp", dir=str(self.runtime_root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                fp.write(json.dumps(dict(cur), ensure_ascii=False, indent=2) + "\n")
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

    def update_settings(self, patch: Mapping[str, Any]) -> Dict[str, Any]:
        cur = dict(self.get_settings()["settings"])
        if not isinstance(patch, Mapping):
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_INVALID_SETTINGS"}
        if "selected_engine" in patch:
            se = str(patch["selected_engine"] or "").strip().lower()[:32]
            if se in ("", "opencode", "antigravity", "codex", "deepseek", "openclaw", "local-gateway", "external"):
                cur["selected_engine"] = se
        if "visible_models" in patch and isinstance(patch["visible_models"], list):
            seen: List[str] = []
            for item in patch["visible_models"]:
                s = str(item or "").strip()
                if s and s not in seen and len(seen) < 50:
                    seen.append(s)
            cur["visible_models"] = seen
            if seen and (not str(cur.get("selected_model") or "").strip() or cur.get("selected_model") not in seen):
                cur["selected_model"] = seen[0]
        if "visible_models_by_engine" in patch and isinstance(patch["visible_models_by_engine"], Mapping):
            vmap: Dict[str, List[str]] = dict(cur.get("visible_models_by_engine") or {})
            for ek, arr in patch["visible_models_by_engine"].items():
                eks = str(ek or "").strip().lower()[:32]
                if not eks or not isinstance(arr, list):
                    continue
                clean_arr: List[str] = []
                for it in arr:
                    sv = str(it or "").strip()
                    if sv and sv not in clean_arr and len(clean_arr) < 50:
                        clean_arr.append(sv)
                vmap[eks] = clean_arr
            cur["visible_models_by_engine"] = vmap
        if "selected_model" in patch:
            cur["selected_model"] = str(patch["selected_model"] or "").strip()[:160]
        if "selected_model_by_engine" in patch and isinstance(patch["selected_model_by_engine"], Mapping):
            smap: Dict[str, str] = dict(cur.get("selected_model_by_engine") or {})
            for ek, mv in patch["selected_model_by_engine"].items():
                eks = str(ek or "").strip().lower()[:32]
                mvs = str(mv or "").strip()[:160]
                if eks:
                    smap[eks] = mvs
            cur["selected_model_by_engine"] = smap
        if cur.get("visible_models") and (not cur.get("selected_model") or cur["selected_model"] not in cur["visible_models"]):
            cur["selected_model"] = cur["visible_models"][0]
        if "thinking_by_model" in patch and isinstance(patch["thinking_by_model"], Mapping):
            tmap: Dict[str, str] = {}
            for k, v in patch["thinking_by_model"].items():
                ks = str(k or "").strip()[:160]
                vs = str(v or "").strip().lower()[:32]
                if ks and vs:
                    tmap[ks] = vs
            cur["thinking_by_model"] = tmap
        if "permission_mode" in patch:
            pm = str(patch["permission_mode"] or "normal").strip().lower()
            if pm in ("plan", "normal", "auto"):
                cur["permission_mode"] = pm
        if "system_prompt" in patch:
            cur["system_prompt"] = str(patch["system_prompt"] or "")[:4000]
        if "auto_link_active_file" in patch:
            cur["auto_link_active_file"] = bool(patch["auto_link_active_file"])
        if "chat_font_scale" in patch:
            try:
                sc = int(patch["chat_font_scale"])
                cur["chat_font_scale"] = max(80, min(130, sc))
            except (TypeError, ValueError):
                pass
        if "user_codename" in patch:
            cn = re.sub(r"[^\w\u4e00-\u9fa5-]", "", str(patch["user_codename"] or "").strip())[:32]
            cur["user_codename"] = cn or self._generate_default_codename()
        if "volumes_path" in patch:
            vp = str(patch["volumes_path"] or "").strip()[:260]
            cur["volumes_path"] = vp or "volumes"
        if "send_on_ctrl_enter" in patch:
            cur["send_on_ctrl_enter"] = bool(patch["send_on_ctrl_enter"])
        if "auto_scroll" in patch:
            cur["auto_scroll"] = bool(patch["auto_scroll"])

        self._persist_settings_dict(cur)
        self.event_hub.publish("settings.updated", {"settings": cur})
        return {"schema": HARNESS_SCHEMA, "ok": True, "action": "settings_updated", "settings": cur}

    def _discover_workspace_skills(self) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        if self.ws_root is None:
            return out
        sdir = self.ws_root / ".agents" / "skills"
        if not sdir.is_dir():
            return out
        for ch in sorted(sdir.iterdir()):
            sm = ch / "SKILL.md"
            if not ch.is_dir() or ch.is_symlink() or not sm.is_file() or sm.is_symlink():
                continue
            desc = ""
            try:
                head = sm.read_text("utf-8", errors="replace")[:900]
                m_d = re.search(r"^description:\s*(.+)$", head, re.M)
                if m_d:
                    desc = m_d.group(1).strip().strip("\"'")[:160]
            except OSError:
                pass
            out.append({"id": ch.name, "name": ch.name, "description": desc, "source": "gewu"})
            if len(out) >= 80:
                break
        return out

    def get_catalog(self) -> Dict[str, Any]:
        """Sanitized OpenCode v2.5+ live catalog (models/variants, agents, MCP, skills, commands) + WebOS settings."""
        now_m = time.monotonic()
        cached_oc = self._oc_catalog_cache
        if cached_oc is not None and (now_m - cached_oc[0]) < 12.0:
            oc_data = cached_oc[1]
            st_m = int(oc_data["st_m"])
            models = list(oc_data["models"])
            default_model = str(oc_data["default_model"])
            agents = list(oc_data["agents"])
            mcps = list(oc_data["mcps"])
            skills = list(oc_data["skills"])
            oc_commands = list(oc_data["oc_commands"])
        else:
            st_m, d_m = self._fetch_opencode_models()
            if st_m == 200:
                st_def, d_def = self._opencode_json("GET", "/api/model/default", timeout=1.2)
                st_ag, d_ag = self._opencode_json("GET", "/api/agent", timeout=1.2)
                st_mcp, d_mcp = self._opencode_json("GET", "/api/mcp", timeout=1.2)
                st_sk, d_sk = self._opencode_json("GET", "/api/skill", timeout=1.2)
                st_cmd, d_cmd = self._opencode_json("GET", "/api/command", timeout=1.2)
            else:
                st_def, d_def = 0, None
                st_ag, d_ag = 0, None
                st_mcp, d_mcp = 0, None
                st_sk, d_sk = 0, None
                st_cmd, d_cmd = 0, None

            models = []
            if st_m == 200 and isinstance(d_m, Mapping):
                for item in (d_m.get("data") or []):
                    if not isinstance(item, Mapping):
                        continue
                    pid = str(item.get("providerID") or "").strip()
                    mid = str(item.get("id") or item.get("modelID") or "").strip()
                    if not pid or not mid:
                        continue
                    variants = [
                        str(v.get("id")).strip()
                        for v in (item.get("variants") or [])
                        if isinstance(v, Mapping) and str(v.get("id") or "").strip()
                    ]
                    models.append({
                        "raw_id": f"{pid}/{mid}",
                        "provider_id": pid,
                        "model_id": mid,
                        "name": str(item.get("name") or mid),
                        "family": str(item.get("family") or ""),
                        "variants": variants,
                    })

            default_model = ""
            if st_def == 200 and isinstance(d_def, Mapping):
                dd = d_def.get("data") if isinstance(d_def.get("data"), Mapping) else d_def
                if isinstance(dd, Mapping):
                    pid = str(dd.get("providerID") or "").strip()
                    mid = str(dd.get("id") or dd.get("modelID") or "").strip()
                    if pid and mid:
                        default_model = f"{pid}/{mid}"

            agents = []
            if st_ag == 200 and isinstance(d_ag, Mapping):
                for a in (d_ag.get("data") or []):
                    if isinstance(a, Mapping) and not a.get("hidden"):
                        agents.append({
                            "id": str(a.get("id") or ""),
                            "name": str(a.get("name") or a.get("id") or ""),
                            "mode": str(a.get("mode") or ""),
                            "description": str(a.get("description") or "")[:160],
                        })

            mcps = []
            if st_mcp == 200 and isinstance(d_mcp, Mapping):
                raw_mcps = d_mcp.get("data")
                if isinstance(raw_mcps, list):
                    for m in raw_mcps:
                        if isinstance(m, Mapping):
                            mcps.append({
                                "name": str(m.get("name") or m.get("id") or ""),
                                "status": str(m.get("status") or "unknown"),
                                "type": str(m.get("type") or ""),
                            })
                elif isinstance(raw_mcps, Mapping):
                    for k, v in raw_mcps.items():
                        st_v = v.get("status") if isinstance(v, Mapping) else str(v)
                        mcps.append({"name": str(k), "status": str(st_v or "unknown"), "type": ""})

            skills = []
            if st_sk == 200 and isinstance(d_sk, Mapping):
                for s in (d_sk.get("data") or []):
                    if isinstance(s, Mapping):
                        skills.append({
                            "id": str(s.get("id") or s.get("name") or ""),
                            "name": str(s.get("name") or s.get("id") or ""),
                            "description": str(s.get("description") or "")[:160],
                            "source": "opencode",
                        })
            skills.extend(self._discover_workspace_skills())

            oc_commands = []
            if st_cmd == 200 and isinstance(d_cmd, Mapping):
                for c in (d_cmd.get("data") or []):
                    if isinstance(c, Mapping) and c.get("name"):
                        oc_commands.append({
                            "name": str(c.get("name")),
                            "description": str(c.get("description") or "")[:140],
                            "source": "opencode",
                        })
            self._oc_catalog_cache = (now_m, {
                "st_m": st_m, "models": models, "default_model": default_model,
                "agents": agents, "mcps": mcps, "skills": skills, "oc_commands": oc_commands,
            }) if (st_m != 200 or models) else None

        commands: List[Dict[str, str]] = [
            {"name": "compact", "description": "压缩当前对话上下文，释放 Token 窗口（全引擎支持）", "source": "webos"},
            {"name": "clear", "description": "重置当前对话流并开启新会话", "source": "webos"},
            {"name": "plan", "description": "切至只读规划模式（Plan Agent）", "source": "webos"},
            {"name": "draft", "description": "将正文实时写入当前任务 M02-workbench 草稿", "source": "webos"},
            {"name": "domain", "description": "交互式新建域、拆出并行/条件支干或修改门禁设置", "source": "webos"},
            {"name": "gewu", "description": "经 Ring 0 热通道执行受控 ./gewu 网关指令", "source": "webos"},
            *oc_commands,
        ]

        # Multi-harness catalogs (antigravity, codex, deepseek, openclaw) — cached for snappy UI
        models_by_engine: Dict[str, List[Dict[str, Any]]] = {"opencode": models}
        default_model_by_engine: Dict[str, str] = {"opencode": default_model}
        for cli_eng in ("antigravity", "codex", "deepseek", "openclaw"):
            e_models, e_def = self._get_cli_engine_catalog(cli_eng)
            models_by_engine[cli_eng] = e_models
            default_model_by_engine[cli_eng] = e_def

        eng_list = self.list_engines().get("engines") or []
        eng_by_id = {str(e.get("id") or ""): e for e in eng_list}
        capabilities_by_engine: Dict[str, Dict[str, Any]] = {}
        for eid in ("opencode", "antigravity", "codex", "deepseek", "openclaw", "local-gateway", "external"):
            info_e = eng_by_id.get(eid) or {}
            em = models_by_engine.get(eid) or []
            has_vars = any(bool(x.get("variants")) for x in em)
            capabilities_by_engine[eid] = {
                "online": bool(info_e.get("online")),
                "status": str(info_e.get("status") or "offline"),
                "supports_model": (eid in _LIVE_HARNESS_ENGINES) and bool(em),
                "supports_thinking": (eid in _LIVE_HARNESS_ENGINES) and (has_vars or eid in _ENGINE_THINKING_DEFAULTS),
                "supports_interrupt": eid in _LIVE_HARNESS_ENGINES,
                "supports_compact": eid in _LIVE_HARNESS_ENGINES,
                "thinking_levels": list(_ENGINE_THINKING_DEFAULTS.get(eid) or []),
            }

        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "catalog",
            "opencode_online": (st_m == 200),
            "default_model": default_model,
            "models": models,
            "models_by_engine": models_by_engine,
            "default_model_by_engine": default_model_by_engine,
            "capabilities_by_engine": capabilities_by_engine,
            "agents": agents,
            "mcps": mcps,
            "skills": skills,
            "commands": commands,
            "settings": self.get_settings()["settings"],
        }

    def _estimate_cli_context_limit(self, engine: str, model: str = "") -> int:
        m = str(model or "").lower()
        if "gemini" in m or engine == "antigravity":
            return 1_000_000
        if "qwen" in m or engine == "openclaw":
            return 1_000_000
        if "deepseek" in m or engine == "deepseek":
            return 128_000
        return 200_000

    def get_session_usage(self, sid: str) -> Dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(sid)
        if sess is None:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
        oc_sid = str(sess.get("opencode_session_id") or "")
        if not oc_sid:
            cli_u = sess.get("cli_usage_tokens") if isinstance(sess.get("cli_usage_tokens"), Mapping) else {}
            used_cli = int(cli_u.get("input") or 0) + int(cli_u.get("output") or 0) + int(cli_u.get("reasoning") or 0)
            limit_cli = self._estimate_cli_context_limit(str(sess.get("engine") or ""), str(sess.get("last_oc_model") or ""))
            pct_cli = round((used_cli / limit_cli) * 100.0, 1) if (limit_cli > 0 and used_cli > 0) else 0.0
            return {
                "schema": HARNESS_SCHEMA,
                "ok": True,
                "session_id": sid,
                "used_tokens": used_cli,
                "limit_tokens": limit_cli,
                "percent": min(100.0, pct_cli),
                "compaction_count": int(sess.get("compaction_count") or 0),
                "breakdown": dict(cli_u),
            }
        st, data = self._opencode_json("GET", f"/api/experimental/session/{oc_sid}/context/usage", timeout=4.0)
        if st != 200 or not isinstance(data, Mapping):
            return {"schema": HARNESS_SCHEMA, "ok": True, "session_id": sid, "used_tokens": 0, "limit_tokens": 0, "percent": 0.0, "compaction_count": 0}
        info = data.get("data") if isinstance(data.get("data"), Mapping) else data
        used = int(info.get("estimatedTotal") or 0)
        win = info.get("window") if isinstance(info.get("window"), Mapping) else {}
        limit = int(win.get("limit") or win.get("context") or win.get("total") or win.get("max") or win.get("usable") or 0)
        pct = round((used / limit) * 100.0, 1) if (limit > 0 and used >= 0) else 0.0
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "session_id": sid,
            "opencode_session_id": oc_sid,
            "used_tokens": used,
            "limit_tokens": limit,
            "percent": min(100.0, pct),
            "compaction_count": int(info.get("compactionCount") or 0),
        }

    def interrupt_session(self, sid: str) -> Dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(sid)
            proc = self._active_procs.get(sid)
            if proc is not None and proc.poll() is None:
                self._interrupted_sids.add(sid)
        if sess is None:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
        if proc is not None and proc.poll() is None:
            _terminate_proc_tree(proc, wait_sec=2.0)
            eng_name = str(sess.get("engine") or "cli")
            self._emit(sid, "turn.tool_activity", {"tool": f"{eng_name}_interrupt", "ok": True})
            return {"schema": HARNESS_SCHEMA, "ok": True, "interrupted": True, "engine": eng_name}
        oc_sid = str(sess.get("opencode_session_id") or "")
        if not oc_sid:
            return {"schema": HARNESS_SCHEMA, "ok": True, "interrupted": False, "message": "当前暂无正在生成的回合"}
        st, data = self._opencode_json("POST", f"/api/session/{oc_sid}/interrupt?resume=false", body={}, timeout=5.0)
        interrupted = bool(isinstance(data, Mapping) and data.get("interrupted"))
        self._emit(sid, "turn.tool_activity", {"tool": "opencode_interrupt", "ok": (st == 200)})
        return {"schema": HARNESS_SCHEMA, "ok": (st == 200), "interrupted": interrupted, "opencode_session_id": oc_sid}

    def compact_session(self, sid: str) -> Dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(sid)
        if sess is None:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
        oc_sid = str(sess.get("opencode_session_id") or "")
        if not oc_sid:
            with self._lock:
                turns = list(sess.get("turns") or [])
                if not turns:
                    return {"schema": HARNESS_SCHEMA, "ok": True, "compacted": False, "message": "当前会话尚无历史对话，无需压缩"}
                lines = ["[前期对话压缩摘要]"]
                for t in turns[-8:]:
                    u_s = str(t.get("user") or "").strip().replace("\n", " ")[:180]
                    a_s = str(t.get("assistant") or "").strip().replace("\n", " ")[:260]
                    lines.append(f"- 用户：{u_s}\n  结论：{a_s}")
                sess["compact_summary"] = "\n".join(lines)[:2800]
                for k in ("agy_conversation_id", "codex_thread_id", "dsh_session_id", "openclaw_session_id", "last_anchored_scope"):
                    sess.pop(k, None)
                sess["cli_usage_tokens"] = {}
                sess["compaction_count"] = int(sess.get("compaction_count") or 0) + 1
            self._save_persisted_sessions()
            usage = self.get_session_usage(sid)
            self._emit(sid, "turn.tool_activity", {"tool": "cli_compact", "ok": True})
            return {"schema": HARNESS_SCHEMA, "ok": True, "compacted": True, "usage": usage}
        st, _ = self._opencode_json("POST", f"/api/session/{oc_sid}/compact", body={}, timeout=30.0)
        if st in (200, 201, 202, 204):
            self._opencode_json("POST", f"/api/experimental/session/{oc_sid}/wait", body={}, timeout=60.0)
            usage = self.get_session_usage(sid)
            self._emit(sid, "turn.tool_activity", {"tool": "opencode_compact", "ok": True})
            return {"schema": HARNESS_SCHEMA, "ok": True, "compacted": True, "usage": usage}
        return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": f"E_COMPACT_HTTP_{st}", "message": f"上下文压缩失败（HTTP {st}）"}

    def clear_session(self, sid: str) -> Dict[str, Any]:
        sid_clean = str(sid or "").strip()
        with self._lock:
            sess = self._sessions.get(sid_clean)
            if sess is None:
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
            snap_sess = dict(sess)
            old_oc = str(sess.get("opencode_session_id") or "").strip()
            if old_oc:
                self._deleted_oc_sessions.add(old_oc)
                self._busy_oc_sessions.discard(old_oc)
                self._fg_streaming_oc.discard(old_oc)
            for k in (
                "opencode_session_id", "agy_conversation_id", "codex_thread_id",
                "dsh_session_id", "openclaw_session_id", "openclaw_agent_id", "last_oc_file", "last_oc_file_sha", "last_oc_model",
                "last_oc_thinking", "last_oc_perm", "last_cli_file", "last_cli_file_sha",
                "last_anchored_scope", "last_anchored_perm", "gewu_actor", "gewu_session_id",
                "gewu_badge", "cli_usage_tokens", "compact_summary", "compaction_count",
            ):
                sess.pop(k, None)
            sess["turns"] = []
            sess["updated_at"] = _utc_now()
            self._turn_events[sid_clean] = []
            dom = str(sess.get("domain") or "GewuResearch")
            sc = str(sess.get("scope") or "default")
        self._save_persisted_sessions()
        self._append_copilot_ledger(
            snap_sess,
            turn_id=f"trn-{secrets.token_hex(6)}",
            ts_start=_utc_now(),
            engine=str(snap_sess.get("engine") or "local-gateway"),
            user_prompt="/clear",
            assistant_reply="已清空当前对话上下文，下一轮将开启全新会话。",
            tools=[{"id": "ctrl-clear", "tool_name": "session_clear", "status": "completed", "ok": True}],
            ok=True,
        )
        self._emit(sid_clean, "turn.tool_activity", {"tool": "session_clear", "ok": True})
        self.event_hub.publish("session.cleared", {"session_id": sid_clean, "domain": dom, "scope": sc})
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "cleared": True,
            "session_id": sid_clean,
            "domain": dom,
            "scope": sc,
            "message": "已清空当前对话上下文，下一轮将开启全新会话。",
        }

    def _file_sha16(self, rel_path: str) -> str:
        rp = str(rel_path or "").strip().lstrip("/")
        if not rp or ".." in Path(rp).parts or "\\" in rp:
            return ""
        target = (self.data_root / rp).resolve()
        if self.data_root not in target.parents or not target.is_file() or target.is_symlink():
            return ""
        try:
            if target.stat().st_size > 2 * 1024 * 1024:
                st = target.stat()
                return f"sz{st.st_size}-{st.st_mtime_ns % 100000000}"
            return hashlib.sha256(target.read_bytes()).hexdigest()[:16]
        except OSError:
            return ""

    def _snapshot_writable_hashes(self, active_file: str, domain: str, project: str) -> Dict[str, str]:
        """Fast stat-first snapshot `(mtime_ns:size)` avoiding full SHA256 disk reads across 160+ files per turn."""
        snaps: Dict[str, str] = {}

        def _stat_sig(fp: Path) -> str:
            try:
                st = fp.stat()
                return f"{st.st_mtime_ns}:{st.st_size}"
            except OSError:
                return ""

        if active_file:
            rp_a = active_file.lstrip("/")
            if rp_a and ".." not in Path(rp_a).parts and "\\" not in rp_a:
                fp_a = (self.data_root / rp_a).resolve()
                if self.data_root in fp_a.parents and fp_a.is_file() and not fp_a.is_symlink():
                    sig_a = _stat_sig(fp_a)
                    if sig_a:
                        snaps[rp_a] = sig_a
        dom_vol = self.data_root / f"{domain}-data"
        scan_roots: List[Path] = []
        if dom_vol.is_dir() and not dom_vol.is_symlink():
            eff_sc = str(project or "").strip()
            if eff_sc and eff_sc not in ("default", "0000-default") and (dom_vol / eff_sc).is_dir():
                tbase = dom_vol / eff_sc
                for mf in tbase.glob("MANIFEST-*.md"):
                    if mf.is_file() and not mf.is_symlink():
                        rp = mf.relative_to(self.data_root).as_posix()
                        sig = _stat_sig(mf)
                        if sig:
                            snaps[rp] = sig
                for sub in sorted(tbase.iterdir()):
                    if sub.is_dir() and not sub.is_symlink() and not sub.name.startswith((".", "_")) and sub.name not in ("S10-system", "90-system", "G03-slices"):
                        scan_roots.append(sub)
            elif project and (dom_vol / "50-projects" / project).is_dir():
                pbase = dom_vol / "50-projects" / project
                scan_roots.extend([pbase / "G01-dropzone", pbase / "M02-workbench", pbase / "K02-workbench", pbase / "60-workbench"])
            scan_roots.extend([dom_vol / "G01-dropzone", dom_vol / "00-dropzone", dom_vol / "M02-workbench", dom_vol / "K02-workbench", dom_vol / "60-workbench"])
        exts = (".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".html", ".svg", ".css", ".js")
        for sr in scan_roots:
            if not sr.is_dir() or sr.is_symlink():
                continue
            for cur, dnames, fnames in os.walk(sr, topdown=True, followlinks=False):
                cp = Path(cur)
                dnames[:] = [d for d in dnames if not d.startswith(".") and d not in ("S10-system", "90-system", "G03-slices") and not (cp / d).is_symlink()]
                for fn in fnames:
                    if fn.startswith(".") or not fn.endswith(exts):
                        continue
                    fp = cp / fn
                    if fp.is_symlink() or not fp.is_file():
                        continue
                    rp = fp.relative_to(self.data_root).as_posix()
                    if rp not in snaps:
                        sig = _stat_sig(fp)
                        if sig:
                            snaps[rp] = sig
                    if len(snaps) >= 400:
                        return snaps
        return snaps

    def _read_linked_excerpt(self, rel_path: str, max_chars: int = 3200) -> str:
        rp = str(rel_path or "").strip().lstrip("/")
        if not rp or ".." in Path(rp).parts or "\\" in rp:
            return ""
        target = (self.data_root / rp).resolve()
        if self.data_root not in target.parents or not target.is_file() or target.is_symlink():
            return ""
        try:
            raw = target.read_text("utf-8", errors="replace")
            if len(raw) > max_chars:
                return raw[:max_chars] + "\n...[内容已截断]"
            return raw
        except OSError:
            return ""

    def list_engines(self) -> Dict[str, Any]:
        cli_cfgs = self._load_cli_bridges_cfg()
        oc_bin_p = self._find_cli_binary("opencode")
        agy_bin_p = self._find_cli_binary("antigravity")
        cx_bin_p = self._find_cli_binary("codex")
        dsh_bin_p = self._find_cli_binary("deepseek")
        oclaw_bin_p = self._find_cli_binary("openclaw")

        oc_host, oc_port, oc_pw, oc_mode = self._resolve_opencode_target()
        oc_probe = self._probe_opencode(oc_host, oc_port, oc_pw)
        oc_up = bool(oc_probe["reachable"] and oc_probe["auth_ok"])
        oc_status = "online" if oc_up else ("auth_required" if oc_probe["reachable"] else ("installed_idle" if oc_bin_p else "host_bridge_standby"))

        # Antigravity (agy) — never run `agy --version` (blocks); check binary + config dir
        agy_ready = bool(agy_bin_p)
        agy_status = "ready" if agy_ready else "not_installed"

        # Codex CLI — instant version & auth check via ~/.codex/
        cx_app_up = _tcp_alive("127.0.0.1", CODEX_PORT)
        cx_ver = ""
        try:
            cx_vp = Path.home() / ".codex/version.json"
            if cx_vp.is_file():
                cx_ver = str(json.loads(cx_vp.read_text("utf-8", errors="replace")).get("latest_version") or "")
        except (OSError, json.JSONDecodeError):
            pass
        try:
            cx_auth = (Path.home() / ".codex/auth.json").is_file() or bool(os.environ.get("OPENAI_API_KEY"))
        except OSError:
            cx_auth = bool(os.environ.get("OPENAI_API_KEY"))
        cx_ready = bool(cx_bin_p and cx_auth) or cx_app_up
        cx_status = "online" if cx_app_up else ("ready" if cx_ready else ("auth_required" if cx_bin_p else "not_installed"))

        # DeepSeek Harness (dsh) — multi-provider ($DSH_HOME + Qwen Token Plan) & credential check
        dsh_info = self._inspect_deepseek_harness(dsh_bin_p)
        dsh_route = str(dsh_info.get("effective_route") or "deepseek-account")
        dsh_auth = bool(dsh_info.get("auth_ready"))
        dsh_def = str(dsh_info.get("default_model") or "deepseek-account/deepseek-flash")
        dsh_avail_routes = list(dsh_info.get("available_routes") or ["auto", "deepseek-account", "deepseek-official"])
        dsh_providers = list(dsh_info.get("providers_detected") or [])
        dsh_ready = bool(dsh_bin_p and dsh_auth)
        dsh_status = "ready" if dsh_ready else ("auth_required" if dsh_bin_p else "not_installed")

        # OpenClaw — instant local config + gateway TCP check (workspace agent anchored to ws_root)
        oclaw_info = self._probe_openclaw_status(oclaw_bin_p)
        oclaw_gw_up = bool(oclaw_info.get("gateway_online"))
        oclaw_auth = bool(oclaw_info.get("auth_ready"))
        oclaw_ready = bool(oclaw_bin_p and (oclaw_gw_up or oclaw_auth))
        oclaw_status = "online" if (oclaw_bin_p and oclaw_gw_up) else ("ready" if oclaw_ready else ("auth_required" if oclaw_bin_p else "not_installed"))

        engines = [
            {
                "id": "opencode",
                "label": f"OpenCode ({self._opencode_mode_label(oc_mode)})" + (f" · v{oc_probe['version']}" if oc_probe.get("version") else ""),
                "transport": "http_sse",
                "host": oc_host,
                "port": oc_port,
                "bridge_mode": oc_mode,
                "password_configured": bool(oc_pw),
                "version": oc_probe.get("version") or "",
                "default_model": oc_probe.get("default_model") or "",
                "cli_display_path": self._sanitize_display_path(oc_bin_p),
                "binary_present": bool(oc_bin_p) or (oc_mode == "host_bridge" and oc_probe["reachable"]),
                "online": oc_up,
                "status": oc_status,
            },
            {
                "id": "antigravity",
                "label": "Antigravity (agy CLI)",
                "transport": "cli_stream_json",
                "cli_display_path": self._sanitize_display_path(agy_bin_p),
                "custom_cli_path": self._sanitize_display_path(str((cli_cfgs.get("antigravity") or {}).get("cli_path") or "")),
                "version": "",
                "default_model": "",
                "binary_present": bool(agy_bin_p),
                "online": agy_ready,
                "status": agy_status,
            },
            {
                "id": "codex",
                "label": "Codex CLI" + (f" · v{cx_ver}" if cx_ver else ""),
                "transport": "cli_stream_json",
                "host": "127.0.0.1",
                "port": CODEX_PORT,
                "cli_display_path": self._sanitize_display_path(cx_bin_p),
                "custom_cli_path": self._sanitize_display_path(str((cli_cfgs.get("codex") or {}).get("cli_path") or "")),
                "version": cx_ver,
                "auth_ready": cx_auth,
                "binary_present": bool(cx_bin_p),
                "online": cx_ready,
                "status": cx_status,
            },
            {
                "id": "deepseek",
                "label": f"DeepSeek Harness (dsh · {dsh_route})",
                "transport": "cli_stream_json",
                "cli_display_path": self._sanitize_display_path(dsh_bin_p),
                "custom_cli_path": self._sanitize_display_path(str((cli_cfgs.get("deepseek") or {}).get("cli_path") or "")),
                "route": str((cli_cfgs.get("deepseek") or {}).get("route") or "auto"),
                "effective_route": dsh_route,
                "available_routes": dsh_avail_routes,
                "providers_detected": dsh_providers,
                "default_model": dsh_def,
                "auth_ready": dsh_auth,
                "binary_present": bool(dsh_bin_p),
                "online": dsh_ready,
                "status": dsh_status,
            },
            {
                "id": "openclaw",
                "label": f"OpenClaw ({'本地网关' if oclaw_gw_up else '本地嵌入'})" + (f" · {oclaw_info.get('ws_agent_id')}" if oclaw_info.get("ws_agent_id") else ""),
                "transport": "cli_json",
                "cli_display_path": self._sanitize_display_path(oclaw_bin_p),
                "custom_cli_path": self._sanitize_display_path(str((cli_cfgs.get("openclaw") or {}).get("cli_path") or "")),
                "ws_agent_id": str(oclaw_info.get("ws_agent_id") or ""),
                "gateway_online": oclaw_gw_up,
                "default_model": str(oclaw_info.get("default_model") or ""),
                "auth_ready": oclaw_auth,
                "binary_present": bool(oclaw_bin_p),
                "online": oclaw_ready,
                "status": oclaw_status,
            },
            {
                "id": "local-gateway",
                "label": "Gewu Local Bridge (零配置即时共创)",
                "transport": "local_rpc",
                "host": "127.0.0.1",
                "port": 18765,
                "binary_present": True,
                "online": True,
                "status": "online",
            },
            {
                "id": "external",
                "label": "External Host Mode (宿主机外部 CLI)",
                "transport": "external",
                "host": "127.0.0.1",
                "port": 18765,
                "binary_present": True,
                "online": True,
                "status": "online",
            },
        ]

        saved_eng = str(self.get_settings()["settings"].get("selected_engine") or "").strip().lower()
        eng_online_map = {e["id"]: bool(e.get("online")) for e in engines}
        if saved_eng and eng_online_map.get(saved_eng):
            default_engine = saved_eng
        else:
            default_engine = next(
                (eid for eid in ("opencode", "antigravity", "codex", "deepseek", "openclaw") if eng_online_map.get(eid)),
                "local-gateway",
            )
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "engines",
            "default_engine": default_engine,
            "auth_vault_isolated": True,
            "engines": engines,
        }

    def create_session(
        self,
        *,
        engine: str = "local-gateway",
        domain: str = "GewuResearch",
        scope: str = "default",
        project: str = "",
        force_new: bool = False,
        title: str = "",
        parent_session_id: str = "",
        spawn_source: str = "",
        copilot_depth: int = 0,
    ) -> Dict[str, Any]:
        eng = str(engine or "local-gateway").strip().lower()
        dom = str(domain or "GewuResearch").strip()
        raw_sc = str(scope or "").strip()
        proj = str(project or "").strip()
        if (not raw_sc or raw_sc in ("default", "0000-default")) and proj and proj not in ("default", "0000-default"):
            raw_sc = proj
        eff_sc = self._resolve_effective_scope(dom, raw_sc or "default")
        eff_proj = eff_sc if eff_sc not in ("default", "0000-default") else proj
        tkey = f"{dom}:{eff_sc}"

        if eng == "opencode":
            self._sync_opencode_sessions(dom, eff_sc)

        if not force_new:
            with self._lock:
                cand_sid = self._active_by_task.get(tkey) or ""
                cand = self._sessions.get(cand_sid) if cand_sid else None
                if cand is None:
                    matching = [
                        s for s in self._sessions.values()
                        if s.get("domain") == dom and s.get("scope") == eff_sc
                    ]
                    if matching:
                        matching.sort(key=lambda s: (1 if s.get("opencode_session_id") else 0, str(s.get("updated_at") or s.get("created_at") or "")), reverse=True)
                        cand = matching[0]
                if cand is not None:
                    has_remote = bool(
                        cand.get("opencode_session_id")
                        or cand.get("agy_conversation_id")
                        or cand.get("codex_thread_id")
                        or cand.get("dsh_session_id")
                        or cand.get("openclaw_session_id")
                    )
                    if cand.get("engine") != eng and not has_remote and not cand.get("turns"):
                        cand["engine"] = eng
                    if cand.get("engine") == eng:
                        self._active_by_task[tkey] = str(cand["session_id"])
                        resumed_sess = dict(cand)
                    else:
                        same_eng = [
                            s for s in self._sessions.values()
                            if s.get("domain") == dom and s.get("scope") == eff_sc and s.get("engine") == eng
                        ]
                        if same_eng:
                            same_eng.sort(key=lambda s: str(s.get("updated_at") or s.get("created_at") or ""), reverse=True)
                            self._active_by_task[tkey] = str(same_eng[0]["session_id"])
                            resumed_sess = dict(same_eng[0])
                        else:
                            resumed_sess = None
                else:
                    resumed_sess = None
            if resumed_sess is not None:
                self._save_persisted_sessions()
                return {
                    "schema": HARNESS_SCHEMA,
                    "ok": True,
                    "action": "session_resumed",
                    "resumed": True,
                    "effective_scope": eff_sc,
                    "session": resumed_sess,
                }

        now = _utc_now()
        sid = f"hs-{secrets.token_hex(6)}"
        with self._lock:
            idx_num = sum(1 for s in self._sessions.values() if s.get("domain") == dom and s.get("scope") == eff_sc) + 1
        sess_title = str(title or "").strip() or (f"对话 #{idx_num}" if idx_num > 1 else f"{eff_sc}")
        sess = {
            "session_id": sid,
            "engine": eng,
            "domain": dom,
            "scope": eff_sc,
            "project": eff_proj,
            "title": sess_title,
            "parent_session_id": str(parent_session_id or "").strip()[:64],
            "spawn_source": str(spawn_source or "").strip()[:48],
            "copilot_depth": max(0, int(copilot_depth or 0)),
            "created_at": now,
            "updated_at": now,
            "turns": [],
        }
        with self._lock:
            self._sessions[sid] = sess
            self._active_by_task[tkey] = sid
            self._turn_events[sid] = []
        self._save_persisted_sessions()
        self.event_hub.publish("session.created", {
            "session_id": sid,
            "engine": sess["engine"],
            "domain": sess["domain"],
            "scope": sess["scope"],
            "title": sess["title"],
            "parent_session_id": sess["parent_session_id"],
            "spawn_source": sess["spawn_source"],
        })
        self._emit(sid, "session.context_bind", {
            "session_id": sid, "engine": sess["engine"],
            "domain": sess["domain"], "scope": sess["scope"], "project": sess["project"],
        })
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "session_created",
            "resumed": False,
            "effective_scope": eff_sc,
            "session": sess,
        }

    def select_session(self, sid: str) -> Dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is None:
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
            tkey = f"{sess.get('domain')}:{sess.get('scope')}"
            self._active_by_task[tkey] = sid
            out = dict(sess)
        self._save_persisted_sessions()
        return {"schema": HARNESS_SCHEMA, "ok": True, "action": "session_selected", "session": out}

    def update_session(
        self,
        sid: str,
        *,
        title: Optional[str] = None,
        pinned: Optional[bool] = None,
        engine: Optional[str] = None,
    ) -> Dict[str, Any]:
        sid_clean = str(sid or "").strip()
        if engine is not None:
            eng_res = self._switch_session_engine(sid_clean, engine)
            if not eng_res.get("ok") or (title is None and pinned is None):
                return eng_res
        with self._lock:
            sess = self._sessions.get(sid_clean)
            if sess is None:
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
            if title is not None:
                sess["title"] = str(title).strip()[:80]
            if pinned is not None:
                is_pin = bool(pinned)
                sess["pinned"] = is_pin
                sess["pinned_at"] = _utc_now() if is_pin else ""
            out = dict(sess)
        self._save_persisted_sessions()
        self.event_hub.publish("session.updated", {
            "session_id": sid_clean, "engine": str(out.get("engine") or ""),
            "title": str(out.get("title") or ""), "pinned": bool(out.get("pinned")),
            "domain": str(out.get("domain") or ""), "scope": str(out.get("scope") or ""),
        })
        return {"schema": HARNESS_SCHEMA, "ok": True, "action": "session_updated", "session": out}

    def delete_session(self, sid: str) -> Dict[str, Any]:
        sid_clean = str(sid or "").strip()
        proc: Optional[subprocess.Popen] = None
        oc_sid = ""
        with self._lock:
            sess = self._sessions.pop(sid_clean, None)
            if sess is None:
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND"}
            self._turn_events.pop(sid_clean, None)
            proc = self._active_procs.pop(sid_clean, None)
            dom = str(sess.get("domain") or "GewuResearch")
            sc = str(sess.get("scope") or "default")
            oc_sid = str(sess.get("opencode_session_id") or "").strip()
            if oc_sid:
                self._deleted_oc_sessions.add(oc_sid)
                self._busy_oc_sessions.discard(oc_sid)
                self._fg_streaming_oc.discard(oc_sid)
                for cid in [k for k, v in self._child_subagents.items() if v.get("parent_oc_sid") == oc_sid]:
                    self._child_subagents.pop(cid, None)
            tkey = f"{dom}:{sc}"
            remaining = [
                dict(s) for s in self._sessions.values()
                if s.get("domain") == dom and s.get("scope") == sc
            ]
            remaining.sort(key=lambda s: str(s.get("updated_at") or s.get("created_at") or ""), reverse=True)
            next_sess = remaining[0] if remaining else None
            if next_sess is not None:
                if self._active_by_task.get(tkey) in (None, "", sid_clean):
                    self._active_by_task[tkey] = str(next_sess["session_id"])
            else:
                self._active_by_task.pop(tkey, None)
        if proc is not None:
            _terminate_proc_tree(proc, wait_sec=1.5)
        if oc_sid:
            st_del, _ = self._opencode_json("DELETE", f"/api/session/{oc_sid}", timeout=4.0)
            if st_del not in (200, 204):
                self._opencode_json("DELETE", f"/session/{oc_sid}", timeout=3.0)
        self._save_persisted_sessions()
        self.event_hub.publish("session.deleted", {
            "session_id": sid_clean,
            "domain": dom,
            "scope": sc,
            "next_session_id": str(next_sess["session_id"]) if next_sess else "",
        })
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "session_deleted",
            "deleted_session_id": sid_clean,
            "domain": dom,
            "scope": sc,
            "next_session": next_sess,
            "remaining_count": len(remaining),
        }

    def delete_sessions_for_task(self, domain: str, scope: str) -> int:
        dom = str(domain or "").strip()
        sc = str(scope or "").strip()
        if not dom or not sc or sc in ("default", "0000-default"):
            return 0
        with self._lock:
            sids = [
                str(sid)
                for sid, rec in self._sessions.items()
                if rec.get("domain") == dom and rec.get("scope") == sc
            ]
        cnt = 0
        for sid in sids:
            if self.delete_session(sid).get("ok"):
                cnt += 1
        return cnt

    def list_sessions(self, *, domain: str = "", scope: str = "", all_sessions: bool = False) -> Dict[str, Any]:
        dom = str(domain or "").strip()
        raw_sc = str(scope or "").strip()
        eff_sc = self._resolve_effective_scope(dom, raw_sc) if (dom and not all_sessions) else raw_sc
        oc_online = self._sync_opencode_sessions(dom, eff_sc)
        with self._lock:
            raw_items = [
                dict(s) for s in self._sessions.values()
                if all_sessions or ((not dom or s.get("domain") == dom) and (not eff_sc or s.get("scope") == eff_sc))
            ]
            raw_items.sort(
                key=lambda s: (1 if s.get("pinned") else 0, str(s.get("pinned_at") or ""), str(s.get("updated_at") or s.get("created_at") or "")),
                reverse=True,
            )
            act_sid = self._active_by_task.get(f"{dom}:{eff_sc}") if (dom and eff_sc and not all_sessions) else ""
            if not act_sid and raw_items:
                act_sid = str(raw_items[0]["session_id"])
            act_sess = self._sessions.get(act_sid or "")
            act_oc = str((act_sess or {}).get("opencode_session_id") or "")
            subagents = [
                dict(c) for c in self._child_subagents.values()
                if act_oc and c.get("parent_oc_sid") == act_oc
            ]
            busy = bool((act_sid and act_sid in self._active_turns) or (act_oc and act_oc in self._busy_oc_sessions))
            items: List[Dict[str, Any]] = []
            running_count = 0
            for s in raw_items[: (60 if all_sessions else 24)]:
                s_id = str(s.get("session_id") or "")
                s_oc = str(s.get("opencode_session_id") or "")
                s_busy = bool((s_id in self._active_turns) or (s_oc and s_oc in self._busy_oc_sessions))
                if s_busy:
                    running_count += 1
                turns = s.get("turns") if isinstance(s.get("turns"), list) else []
                last_t = turns[-1] if turns and isinstance(turns[-1], Mapping) else {}
                s_out = dict(s)
                if all_sessions:
                    s_out.pop("turns", None)
                s_out["is_busy"] = s_busy
                s_out["pinned"] = bool(s.get("pinned"))
                s_out["pinned_at"] = str(s.get("pinned_at") or "")
                s_out["turn_count"] = len(turns)
                s_out["last_prompt"] = str(last_t.get("user") or "")[:180]
                s_out["last_reply_preview"] = str(last_t.get("assistant") or "")[:220]
                s_out["model"] = str(s.get("last_oc_model") or s.get("requested_model") or last_t.get("model") or "")
                items.append(s_out)
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "sessions_list",
            "all_sessions": bool(all_sessions),
            "domain": dom,
            "scope": eff_sc,
            "active_session_id": act_sid or "",
            "opencode_online": oc_online,
            "session_busy": busy,
            "running_sessions_count": running_count,
            "total_sessions": len(raw_items),
            "sessions": items,
            "subagents": subagents,
        }

    def list_task_files(self, domain: str, scope: str, query: str = "") -> Dict[str, Any]:
        """Fast file search inside current task directory for `@` mention autocomplete."""
        dom = str(domain or "GewuResearch").strip()
        eff_sc = self._resolve_effective_scope(dom, scope)
        t_dir = (self.data_root / f"{dom}-data" / eff_sc).resolve()
        if self.data_root not in t_dir.parents or not t_dir.is_dir() or t_dir.is_symlink():
            return {"schema": HARNESS_SCHEMA, "ok": True, "domain": dom, "scope": eff_sc, "files": []}
        q_l = str(query or "").strip().lower()
        out: List[Dict[str, str]] = []
        skip_dirs = {".git", "_inactive", "tmp", "log", "history", "archives"}
        for cur, dnames, fnames in os.walk(t_dir, topdown=True, followlinks=False):
            cp = Path(cur)
            dnames[:] = [d for d in sorted(dnames) if not d.startswith(".") and d not in skip_dirs and not (cp / d).is_symlink()]
            for fn in sorted(fnames):
                if fn.startswith(".") or not fn.endswith((".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".html")):
                    continue
                fp = cp / fn
                if fp.is_symlink() or not fp.is_file():
                    continue
                short_p = fp.relative_to(t_dir).as_posix()
                rel_p = fp.relative_to(self.data_root).as_posix()
                if q_l and q_l not in short_p.lower() and q_l not in fn.lower():
                    continue
                m_cid = re.match(r"^([A-Za-z]{2,8}-[0-9a-zA-Z]{4,16})(?:[-.]|$)", fn)
                out.append({
                    "rel_path": rel_p,
                    "short_path": short_p,
                    "name": fn,
                    "card_id": m_cid.group(1) if m_cid else "",
                })
                if len(out) >= 40:
                    return {"schema": HARNESS_SCHEMA, "ok": True, "domain": dom, "scope": eff_sc, "files": out}
        return {"schema": HARNESS_SCHEMA, "ok": True, "domain": dom, "scope": eff_sc, "files": out}

    def _emit(self, sid: str, etype: str, data: Mapping[str, Any]) -> Dict[str, Any]:
        ev = {"type": etype, "ts": _utc_now(), "session_id": sid, "data": dict(data)}
        with self._lock:
            evs = self._turn_events.setdefault(sid, [])
            evs.append(ev)
            if len(evs) > self._MAX_TURN_EVENTS_PER_SESSION:
                drop = len(evs) - self._MAX_TURN_EVENTS_PER_SESSION
                del evs[:drop]
                self._turn_event_offsets[sid] = int(self._turn_event_offsets.get(sid) or 0) + drop
        self.event_hub.publish(f"harness.{etype}", {"session_id": sid, **dict(data)})
        return ev

    def get_session_events(self, sid: str, after_index: int = 0) -> List[Dict[str, Any]]:
        with self._lock:
            evs = list(self._turn_events.get(sid) or [])
            base = int(self._turn_event_offsets.get(sid) or 0)
        return evs[max(0, int(after_index) - base) :]

    def _resolve_dynamic_domain_gates_line(self, cur_dom: str) -> str:
        """Read schema/gates.yaml dynamically (mtime-cached) so custom/ticket/audit/forge domains get real gate maps."""
        candidates: List[Path] = []
        if self.ws_root is not None:
            candidates.append(self.ws_root / cur_dom / "schema" / "gates.yaml")
        candidates.append(self.data_root / ".gewu" / "domains" / cur_dom / "schema" / "gates.yaml")
        for gp in candidates:
            if not gp.is_file() or gp.is_symlink():
                continue
            try:
                mt = gp.stat().st_mtime
                ck = str(gp)
                cached = self._schema_anchor_cache.get(ck)
                if cached is not None and cached[0] == mt:
                    return cached[1]
                txt = gp.read_text("utf-8", errors="replace")
                gids = re.findall(r"^\s*-\s*id:\s*[\"']?([A-Za-z0-9_-]+)[\"']?", txt, re.M)
                if not gids:
                    gids = re.findall(r"^\s*id:\s*[\"']?(G\d+[a-z]?)[\"']?", txt, re.M)
                line = " → ".join(dict.fromkeys(gids[:16])) if gids else ""
                if line:
                    if len(self._schema_anchor_cache) >= self._MAX_SCHEMA_ANCHOR_CACHE and ck not in self._schema_anchor_cache:
                        self._schema_anchor_cache.pop(next(iter(self._schema_anchor_cache)), None)
                    self._schema_anchor_cache[ck] = (mt, line)
                    return line
            except OSError:
                pass
        return "按域 schema 目录与受控网关运行"

    def _build_fast_anchor_context(self, sess: Dict[str, Any], *, eff_perm: str, mode: str, is_first: bool) -> str:
        """Compact, zero-bloat task anchor providing exact physical paths & 1-line skill map so Agent never searches blind."""
        cur_dom = str(sess.get("domain") or "GewuResearch").strip()
        raw_sc = str(sess.get("scope") or sess.get("project") or "default").strip()
        eff_sc = self._resolve_effective_scope(cur_dom, raw_sc)
        if eff_sc != raw_sc:
            sess["scope"] = eff_sc
            if eff_sc not in ("default", "0000-default"):
                sess["project"] = eff_sc
        alias_map = {"gewuresearch": "research", "gewuatlas": "research", "gewuproduct": "product", "gewuticket": "ticket", "gewuaudit": "audit", "gewuforge": "forge"}
        alias = alias_map.get(cur_dom.casefold(), cur_dom.lower())
        eff_droot = Path(self.host_data_root) if (self.host_data_root and mode == "host_bridge") else self.data_root
        eff_ws_dir = self._effective_workspace_dir(mode)
        eff_tdir = (eff_droot / f"{cur_dom}-data" / eff_sc) if eff_sc not in ("default", "0000-default") else (eff_droot / f"{cur_dom}-data")
        is_win = os.name == "nt"
        gw_cmd = ".\\gewu.cmd" if is_win else "./gewu.command"
        py_cmd = "python" if is_win else "python3"
        m_hex = re.search(r"(\d{4}-[0-9a-fA-F]{8})$", eff_sc)
        mf_name = f"MANIFEST-{m_hex.group(1)}.md" if m_hex else f"MANIFEST-{eff_sc}.md"
        perm_short = {
            "plan": "Plan只读规划（仅检索推演，禁写盘）",
            "normal": f"Normal共创（草稿直写 M02-workbench/，正式卡走 {gw_cmd} {alias} put --scope {eff_sc}）",
            "auto": f"Auto自主（正式卡走 {gw_cmd} {alias} put --scope {eff_sc}，0444封存与门禁签批不变）",
        }[eff_perm]

        if eff_sc in ("", "default", "0000-default"):
            if not is_first:
                scope_changed = sess.get("last_anchored_scope") != "default"
                perm_changed = sess.get("last_anchored_perm") != eff_perm
                if not scope_changed and not perm_changed:
                    return ""
                sess["last_anchored_scope"] = "default"
                sess["last_anchored_perm"] = eff_perm
                return f"[锚定更新] 当前为 WebOS 自由随手对话模式（未绑定具体任务作用域），permission={eff_perm}"
            sess["last_anchored_scope"] = "default"
            sess["last_anchored_perm"] = eff_perm
            actor_hint = str(sess.get("gewu_actor") or "").strip()
            actor_line = f"- 执勤身份（已自动签到）：`{actor_hint}`\n" if actor_hint else ""
            compact_block = f"\n{str(sess.pop('compact_summary', ''))}\n" if sess.get("compact_summary") else ""
            return (
                f"[格物 WebOS 自由随手对话模式] scope=default permission={eff_perm}\n"
                f"- 格物工作区根目录：`{eff_ws_dir}`（网关入口：`{gw_cmd}` · Python：`{py_cmd}`；可直接识别 `AGENTS.md` 与 `.agents/skills/` 技能）\n"
                f"- 当前为普通交互聊天，**未绑定任何具体业务任务**；请直接、简洁地回应用户的问题或闲聊。\n"
                f"- **禁止擅自创建新任务目录、初始化作用域或写入业务卡片**；仅当用户明确要求立项、建卡或处理某具体任务时再写入。若自由对话为已有研究课题补全了外部证据或可复用检索路径，可先征得用户确认，再以 `{gw_cmd} research put --scope <已有课题> --type slip` 轻量沉淀 1 张 `SLP` 书签卡（不走完整 G01–G06 流程）。\n"
                f"{actor_line}{compact_block}"
            )

        if not is_first:
            scope_changed = sess.get("last_anchored_scope") != eff_sc
            perm_changed = sess.get("last_anchored_perm") != eff_perm
            if not scope_changed and not perm_changed:
                return ""
            sess["last_anchored_scope"] = eff_sc
            sess["last_anchored_perm"] = eff_perm
            return f"[锚定更新] domain={cur_dom} alias={alias} scope={eff_sc} task_dir={eff_tdir} permission={eff_perm}（{perm_short}）"

        sess["last_anchored_scope"] = eff_sc
        sess["last_anchored_perm"] = eff_perm
        if cur_dom in ("GewuResearch", "GewuAtlas"):
            dir_line = "G01-dropzone → G02-source(SRC/INQ) → G03-slices → {慢轨: G04-atoms(ATM/SLP) → G05-moc(MOC) | 快轨: G04F(INQ聚焦)} → G06-artifacts(ART/FIG) + M01-decision + M02-workbench + S10-system"
            sk_line = "立项/问询→research-inquiry | 投递入库→research-intake | URL抓取→research-url-ingest | 切片→research-slice | 并行原子/MOC织网→research-distill | 交付报告→research-report | 查库问答→research-qa"
        elif cur_dom == "GewuProduct":
            dir_line = "G01-dropzone → G02-source → G03-slices → G04-figures → G05-strategy → G06-scenario → G07-requirement → G08-group → G09-components → G10-pages → G11-data-rule → G12-prototype → G13-spec + M01-decision + M02-workbench + S10-system"
            sk_line = "总控→product-playbook | 对话共创→product-brief | 入库→product-intake | 切片→product-slice | 策略/场景→product-discovery | 需求→product-requirement | 建模→product-modeling | 原型→product-prototype | 终审→product-review-freeze"
        else:
            dir_line = self._resolve_dynamic_domain_gates_line(cur_dom)
            sk_line = f"按需加载 {alias}-* 对应技能即刻执行"
        actor_hint = str(sess.get("gewu_actor") or "").strip()
        eng_low = str(sess.get("engine") or "").strip().lower()
        is_resident_eng = eng_low in ("opencode", "openclaw")
        sid_cur = str(sess.get("session_id") or "").strip()
        next_dep = int(sess.get("copilot_depth") or 0) + 1
        sub_hint = f"；若派生子代理请传 `--parent-session {sid_cur} --depth {next_dep}`" if (is_resident_eng and sid_cur) else ""
        actor_line = (
            (
                f"- 执勤身份（已自动签到）：`{actor_hint}`（执行 `{gw_cmd}` 写操作请显式携带 `--actor {actor_hint}`，无需重复 `checkin`{sub_hint}）\n"
                if is_resident_eng else
                f"- 执勤身份（已自动签到）：`{actor_hint}`（环境变量 `GEWU_ACTOR` 已注入，直接调 `{gw_cmd}` 或附 `--actor {actor_hint}` 即可，无需重复 `checkin`）\n"
            )
            if actor_hint else ""
        )
        compact_block = ""
        if sess.get("compact_summary"):
            compact_block = f"\n{str(sess.pop('compact_summary', ''))}\n"
        return (
            f"[格物 WebOS 当前锚定上下文] domain={cur_dom} alias={alias} scope={eff_sc} permission={eff_perm}\n"
            f"- 精确物理路径：workspace=`{eff_ws_dir}` · data_root=`{eff_droot}` · task_dir=`{eff_tdir}` · 清单=`{mf_name}`（文档固定 ID 不移动，仅 `put --id <ID> --set status=<状态>`）\n"
            f"- 清单同步命令（严禁手写脚本硬改 `{mf_name}`）：`{gw_cmd} space manifest-sync --domain {cur_dom} --scope {eff_sc} --title \"<标题>\" --short-title \"<短标题>\" --summary \"<摘要>\" --tags \"<标签1,标签2>\" --sync-gates`\n"
            f"{actor_line}"
            f"- 门禁与目录（1:1）：{dir_line}\n"
            f"- 技能直达（网关 `{gw_cmd}` · Python `{py_cmd}`）：{sk_line}\n"
            f"- 极速守则（{perm_short}）：已给出精确 `task_dir` 与 `--scope {eff_sc}`，**严禁**执行 ls/find 盲搜 `volumes`、`50-projects`、`volumes-config.json` 或阅读 `GewuSpace/tools` 源码；起手简短主题先在 1 轮内用 ≤200 字给 A/B/C 明文方向确认。{compact_block}"
        )

    def _format_domain_context_block(
        self,
        domain_context: Optional[Mapping[str, Any]],
        *,
        sess: Optional[Dict[str, Any]] = None,
        is_first: bool = True,
    ) -> str:
        if not isinstance(domain_context, Mapping) or not domain_context:
            return ""
        is_draft = bool(domain_context.get("is_draft"))
        editable = bool(domain_context.get("editable"))
        sel_gate = str(domain_context.get("selected_gate") or "").strip()
        need_full_schema = is_draft or (editable and bool(sel_gate))
        raw_objs = domain_context.get("objects") if isinstance(domain_context.get("objects"), Mapping) else {}
        raw_gates = domain_context.get("gates") if isinstance(domain_context.get("gates"), list) else []

        if need_full_schema:
            obj_k = ("prefix", "partition", "role", "required", "statuses", "path_template")
            gate_k = ("id", "name", "depends_on", "required_objects", "gate_scope", "human_signoff_required", "freeze_on_signoff", "loopbacks", "conditional_checks")
            compact_ctx: Dict[str, Any] = {
                "mode": "draft_preview" if is_draft else "live_domain_edit",
                "domain_id": domain_context.get("domain_id"), "cli_alias": domain_context.get("cli_alias"),
                "title": domain_context.get("title"), "editable": editable, "selected_gate": sel_gate,
                "objects": {str(ok): ({k: v for k, v in ov.items() if k in obj_k} if isinstance(ov, Mapping) else ov) for ok, ov in raw_objs.items()},
                "gates": [{k: v for k, v in g.items() if k in gate_k} if isinstance(g, Mapping) else g for g in raw_gates],
            }
        else:
            compact_ctx = {
                "mode": "live_domain_summary",
                "domain_id": domain_context.get("domain_id"), "cli_alias": domain_context.get("cli_alias"),
                "title": domain_context.get("title"), "editable": editable,
                **({"selected_gate": sel_gate} if sel_gate else {}),
                "objects": [f"{ok}({ov.get('prefix')})" if (isinstance(ov, Mapping) and ov.get("prefix")) else str(ok) for ok, ov in raw_objs.items()],
                "gates": [{"id": g.get("id"), "name": g.get("name"), **({"depends_on": g.get("depends_on")} if g.get("depends_on") else {}), **({"required_objects": g.get("required_objects")} if g.get("required_objects") else {}), **({"human_signoff": True} if g.get("human_signoff_required") else {})} for g in raw_gates if isinstance(g, Mapping)],
                "hint": "完整 schema 请按需调用 describe，严禁臆造字段",
            }

        ctx_json = json.dumps(compact_ctx, ensure_ascii=False)
        if sess is not None:
            sig = hashlib.sha256(ctx_json.encode("utf-8")).hexdigest()[:16]
            if not is_first and not is_draft and sess.get("last_dom_ctx_sig") == sig:
                return ""
            sess["last_dom_ctx_sig"] = sig

        draft_note = (
            "[当前处于两阶段新建域草稿态] 尚未写入 DOMAIN.md 与 schema/*.yaml。请根据用户想法先返回包含完整门禁主干、分叉、回跳环（loopbacks）与盲审标准的 "
            "```gewu-domain-patch 代码块（action 设为 \"create_domain\"），用户会在主画布中实时预览草稿并可继续对话微调，最终由用户点击确认按钮落盘。\n"
            if is_draft
            else ""
        )
        patch_proto = (
            "[域与门禁交互修改协议] 当用户要求创建新域、生成门禁主干/支干/回跳流程或修改当前域门禁设置时，"
            "请在回复中输出一个合法的 ```gewu-domain-patch 代码块（纯 JSON，无注释），前端将自动渲染白话预览卡供人类一键应用：\n"
            "- 新建或更新草稿域：`{\"action\":\"create_domain\",\"domain_id\":\"GewuDemo\",\"cli_alias\":\"demo\",\"title\":\"演示域\",\"story_summary\":\"一句话说明...\",\"template\":\"parallel_branches\",\"objects\":{...},\"gates\":[{\"id\":\"G1\",\"name\":\"...\",\"required_objects\":[...]},{\"id\":\"G2a\",\"name\":\"...\",\"depends_on\":[\"G1\"]},{\"id\":\"G2b\",\"name\":\"...\",\"depends_on\":[\"G1\"]},{\"id\":\"G3\",\"name\":\"...\",\"depends_on\":[\"G2a\",\"G2b\"],\"gate_scope\":\"package\",\"human_signoff_required\":true,\"freeze_on_signoff\":true,\"loopbacks\":[{\"to\":\"G2a\",\"label\":\"技术复核不通过退回\"}]}],\"rubrics\":{\"rubrics/g2a.md\":\"# ...\"}}`\n"
            "- 修改已有自定义域门禁：`{\"action\":\"replace_gates\",\"domain_id\":\"...\",\"gates\":[...],\"rubrics\":{...}}` 或 `{\"action\":\"upsert_gate\",\"domain_id\":\"...\",\"gates\":[...]}` 或 `{\"action\":\"delete_gate\",\"domain_id\":\"...\",\"gate_id\":\"...\"}`\n"
            "- 若当前域 editable=false（出厂核心域），请使用 `{\"action\":\"clone_and_update\",\"source_domain\":\"...\",\"new_domain_id\":\"...\",\"new_alias\":\"...\",\"title\":\"...\",\"gates\":[...]}` 派生为可编辑自定义域。\n"
            "- 条件支干写在对应门禁的 `conditional_checks: [{\"when\":\"pkg.mode == \\\"fast\\\"\",\"required_objects\":[...],\"rubric\":\"rubrics/...\"}]`；允许退回重做的回跳环写在 `loopbacks: [{\"to\":\"G2\",\"label\":\"退回重审\"}]`。"
            if (is_draft or editable or bool(sel_gate))
            else ""
        )
        return (
            "<domain_blueprint_context>\n"
            f"{ctx_json}\n"
            "</domain_blueprint_context>\n"
            f"{draft_note}{patch_proto}"
        )

    def stream_turn(
        self,
        sid: str,
        prompt: str,
        emit_chunk: Callable[[Dict[str, Any]], None],
        *,
        engine: str = "",
        active_file: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
    ) -> None:
        """Real-time SSE streaming turn: relays OpenCode or CLI harnesses (Antigravity/Codex/Pi/DeepSeek), or local gateway."""
        with self._lock:
            sess = self._sessions.get(sid)
        if sess is None:
            emit_chunk({"type": "error", "error_code": "E_SESSION_NOT_FOUND", "message": f"未知会话 '{sid}'"})
            return

        text = str(prompt or "").strip()
        if not text:
            emit_chunk({"type": "error", "error_code": "E_EMPTY_PROMPT", "message": "消息不能为空"})
            return

        req_eng = str(engine or "").strip().lower()
        if req_eng and req_eng in self._VALID_ENGINES and req_eng != str(sess.get("engine") or "").strip().lower():
            sw = self._switch_session_engine(sid, req_eng)
            if not sw.get("ok"):
                emit_chunk({"type": "error", "error_code": str(sw.get("error_code") or "E_SWITCH_ENGINE"), "message": str(sw.get("message") or "切换会话引擎失败")})
                return
            with self._lock:
                sess = self._sessions.get(sid)
            if sess is None:
                emit_chunk({"type": "error", "error_code": "E_SESSION_NOT_FOUND", "message": f"未知会话 '{sid}'"})
                return

        engine = sess["engine"]
        is_builtin_slash = (
            text.lower() in ("/compact", "/clear", "/plan")
            or text.startswith(("/draft ", "@draft ", "/gewu ", "./gewu ", "/domain ", "/domain"))
        )
        # Built-in slash commands or local-gateway/external use fast synchronous path
        if is_builtin_slash or engine not in _LIVE_HARNESS_ENGINES:
            res = self.run_turn(
                sid, text, active_file=active_file, model=model, thinking=thinking,
                permission_mode=permission_mode, link_active_file=link_active_file,
                selection_text=selection_text, domain_context=domain_context,
            )
            for ev in (res.get("events") or []):
                et = str(ev.get("type") or "")
                ed = ev.get("data") or {}
                if et == "turn.reasoning_delta":
                    emit_chunk({"type": "reasoning_delta", "delta": str(ed.get("delta") or "")})
                elif et == "turn.tool_activity":
                    emit_chunk({"type": "tool_activity", "tool": str(ed.get("tool") or ""), "ok": bool(ed.get("ok", True))})
                elif et == "turn.escalation_card":
                    emit_chunk({"type": "escalation_card", "data": ed})
            emit_chunk({"type": "done", **res})
            return

        if engine in _CLI_HARNESS_ENGINES:
            self._stream_cli_turn(
                sid, sess, text, emit_chunk,
                active_file=active_file, model=model, thinking=thinking,
                permission_mode=permission_mode, link_active_file=link_active_file,
                selection_text=selection_text, domain_context=domain_context,
            )
            return

        self._stream_opencode_turn(
            sid, sess, text, emit_chunk,
            active_file=active_file, model=model, thinking=thinking,
            permission_mode=permission_mode, link_active_file=link_active_file,
            selection_text=selection_text, domain_context=domain_context,
        )

    def _safe_wb_write(self, rel_path: str, content: str, *, append: bool = False) -> Tuple[bool, str]:
        rp = str(rel_path or "").strip().lstrip("/")
        if not rp or ".." in Path(rp).parts or "\\" in rp:
            return False, "E_INVALID_WORKBENCH_PATH"
        parts = Path(rp).parts
        if any(p.startswith(".") for p in parts):
            return False, "E_INVALID_WORKBENCH_PATH"
        allowed_slots = ("M02-workbench", "K02-workbench", "60-workbench", "G01-dropzone", "G01a-dropzone", "05-dropzone", "00-dropzone")
        if not any(p in parts for p in allowed_slots):
            return False, "E_SEALED_SLOT_PROTECTED: 对话流仅允许直接写入 M02-workbench / 60-workbench 或 G01-dropzone 投递区，正式槽位必须经 ./gewu put 过门禁"
        droot = self.data_root.resolve()
        cur = droot
        for seg in parts:
            cur = cur / seg
            try:
                if cur.is_symlink():
                    return False, "E_SYMLINK_FORBIDDEN"
            except OSError:
                return False, "E_PATH_TRAVERSAL"
        target = cur.resolve()
        if droot not in target.parents:
            return False, "E_PATH_TRAVERSAL"
        rel_resolved = target.relative_to(droot).parts
        if not any(p in rel_resolved for p in allowed_slots):
            return False, "E_SEALED_SLOT_PROTECTED"
        target.parent.mkdir(parents=True, exist_ok=True)
        if append and target.is_file():
            existing = target.read_text("utf-8", errors="replace")
            content = existing.rstrip("\n") + "\n\n" + content.lstrip("\n")
        raw_bytes = content.replace("\r\n", "\n").encode("utf-8")
        fd_w, tmp_w = tempfile.mkstemp(prefix=".wb-", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd_w, "wb") as tfp:
                tfp.write(raw_bytes)
                tfp.flush()
            os.chmod(tmp_w, 0o664)
            os.replace(tmp_w, target)
        except OSError as exc:
            try:
                os.unlink(tmp_w)
            except OSError:
                pass
            return False, f"E_WRITE_FAILED: {exc}"
        self.event_hub.publish("workbench.file_changed", {"rel_path": rp, "bytes": len(raw_bytes), "source": "harness"})
        return True, rp

    def run_turn(
        self,
        sid: str,
        prompt: str,
        *,
        engine: str = "",
        active_file: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
        _skip_remote_proxy: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(sid)
        if sess is None:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND", "message": f"未知会话 '{sid}'"}

        text = str(prompt or "").strip()
        if not text:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_EMPTY_PROMPT", "message": "消息不能为空"}

        req_eng = str(engine or "").strip().lower()
        if req_eng and req_eng in self._VALID_ENGINES and req_eng != str(sess.get("engine") or "").strip().lower():
            sw = self._switch_session_engine(sid, req_eng)
            if not sw.get("ok"):
                return sw
            with self._lock:
                sess = self._sessions.get(sid)
            if sess is None:
                return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND", "message": f"未知会话 '{sid}'"}

        # Built-in Claudian-style slash commands (/compact, /clear, /plan)
        if text.lower() == "/compact":
            c_res = self.compact_session(sid)
            u = c_res.get("usage") or {}
            msg = f"上下文已压缩完成（当前占用 {u.get('percent', 0)}%，累计压缩 {u.get('compaction_count', 0)} 次）。" if c_res.get("compacted") else str(c_res.get("message") or "未执行压缩")
            return {"schema": HARNESS_SCHEMA, "ok": bool(c_res.get("ok")), "action": "turn_done", "session_id": sid, "engine": sess["engine"], "reply": msg, "usage": u, "events": []}
        if text.lower() == "/clear":
            c_res = self.clear_session(sid)
            if not c_res.get("ok"):
                return c_res
            return {"schema": HARNESS_SCHEMA, "ok": True, "action": "turn_done", "session_id": sid, "engine": sess["engine"], "reply": c_res["message"], "cleared": True, "events": []}
        if text.lower() == "/plan":
            self.update_settings({"permission_mode": "plan"})
            self._append_copilot_ledger(
                sess,
                turn_id=f"trn-{secrets.token_hex(6)}",
                ts_start=_utc_now(),
                engine=str(sess.get("engine") or "local-gateway"),
                permission_mode="plan",
                user_prompt="/plan",
                assistant_reply="已切换至「只读规划模式（Plan）」，仅分析推演、不修改文件。",
                tools=[{"id": "ctrl-plan", "tool_name": "permission_mode_plan", "status": "completed", "ok": True}],
                ok=True,
            )
            return {"schema": HARNESS_SCHEMA, "ok": True, "action": "turn_done", "session_id": sid, "engine": sess["engine"], "reply": "已切换至「只读规划模式（Plan）」，仅分析推演、不修改文件。", "permission_mode": "plan", "events": []}

        events_out: List[Dict[str, Any]] = []
        engine = sess["engine"]
        domain = sess["domain"]
        alias_map = {"gewuresearch": "research", "gewuatlas": "research", "gewuproduct": "product", "gewuticket": "ticket", "gewuaudit": "audit", "gewuforge": "forge"}
        alias = alias_map.get(domain.casefold(), domain.lower())
        scope = sess["scope"]

        # 1. Try OpenCode v2.5+ live proxy (Ring 1 local or Mac host bridge) for natural language turns
        if engine == "opencode" and not _skip_remote_proxy and not text.startswith(("/draft ", "@draft ", "/gewu ", "./gewu ", "/domain ", "/domain")):
            turn_id_oc = f"trn-{secrets.token_hex(6)}"
            ts_start_oc = _utc_now()
            t_oc_start = time.monotonic()
            oc_res = self._proxy_opencode(
                sid,
                text,
                sess,
                active_file=active_file,
                model=model,
                thinking=thinking,
                permission_mode=permission_mode,
                link_active_file=link_active_file,
                selection_text=selection_text,
                domain_context=domain_context,
            )
            if oc_res is not None:
                with self._lock:
                    sess["updated_at"] = _utc_now()
                    sess["turns"].append({
                        "ts": _utc_now(),
                        "turn_id": turn_id_oc,
                        "user": text,
                        "assistant": oc_res["reply"],
                        "tools": list(oc_res.get("tools") or []),
                        "changed_files": list(oc_res.get("changed_files") or []),
                        "model": oc_res.get("model", ""),
                    })
                self._save_persisted_sessions()
                self._append_copilot_ledger(
                    sess,
                    turn_id=turn_id_oc,
                    ts_start=ts_start_oc,
                    duration_ms=int((time.monotonic() - t_oc_start) * 1000),
                    engine="opencode",
                    model=oc_res.get("model", ""),
                    thinking=oc_res.get("thinking", "default"),
                    permission_mode=oc_res.get("permission_mode", "normal"),
                    active_file=active_file,
                    user_prompt=text,
                    assistant_reply=oc_res["reply"],
                    tools=oc_res.get("tools") or [],
                    changed_files=oc_res.get("changed_files") or [],
                    ok=not bool(oc_res.get("error")),
                    error=str(oc_res.get("error") or ""),
                )
                return {
                    "schema": HARNESS_SCHEMA,
                    "ok": not bool(oc_res.get("error")),
                    "action": "turn_done",
                    "session_id": sid,
                    "turn_id": turn_id_oc,
                    "engine": "opencode",
                    "model": oc_res.get("model", ""),
                    "thinking": oc_res.get("thinking", "default"),
                    "permission_mode": oc_res.get("permission_mode", "normal"),
                    "opencode_session_id": oc_res.get("opencode_session_id", ""),
                    "usage": oc_res.get("usage") or {},
                    "changed_files": oc_res.get("changed_files") or [],
                    "reply": oc_res["reply"],
                    "events": oc_res.get("events") or [],
                }

        # 1b. CLI Harnesses (Antigravity / Codex / Pi / DeepSeek) synchronous wrapper
        if engine in _CLI_HARNESS_ENGINES and not text.startswith(("/draft ", "@draft ", "/gewu ", "./gewu ", "/domain ", "/domain")):
            done_res = self._stream_cli_turn(
                sid, sess, text, lambda _c: None,
                active_file=active_file, model=model, thinking=thinking,
                permission_mode=permission_mode, link_active_file=link_active_file,
                selection_text=selection_text, domain_context=domain_context,
            )
            return {**done_res, "events": []}

        # 2. Local-Gateway / Direct Structured Co-Creation Bridge (always available, zero LLM lock-in)
        turn_id_loc = f"trn-{secrets.token_hex(6)}"
        ts_start_loc = _utc_now()
        t_loc_start = time.monotonic()
        events_out.append(self._emit(sid, "turn.reasoning_delta", {"delta": f"已锚定上下文：{domain} / {scope}" + (f" · 当前打开文件：{active_file}" if active_file else "")}))
        reply_parts: List[str] = []
        escalation: Optional[Dict[str, Any]] = None

        eff_perm_local = str(permission_mode or self.get_settings()["settings"].get("permission_mode") or "normal").strip().lower()
        if text.startswith("/domain"):
            reply_parts.append(self._handle_domain_slash(text, domain, domain_context))
            events_out.append(self._emit(sid, "turn.tool_activity", {"tool": "domain_patch_builder", "ok": True}))
        elif text.startswith("/draft ") or text.startswith("@draft "):
            if eff_perm_local == "plan":
                reply_parts.append("当前处于「规划（Plan）」只读模式，已拦截 `/draft` 写盘操作；请切换至「共创」或「自主」模式后再试。")
                events_out.append(self._emit(sid, "turn.tool_activity", {"tool": "workbench_edit", "ok": False}))
            else:
                # Format: /draft <rel_path_or_current> :: <markdown_text>
                rest = text.split(" ", 1)[1].strip()
                if "::" in rest:
                    rel_p, body_txt = [x.strip() for x in rest.split("::", 1)]
                else:
                    eff_sc_wb = self._resolve_effective_scope(domain, str(sess.get("scope") or sess.get("project") or "default").strip())
                    rel_p = active_file or (
                        f"{domain}-data/{eff_sc_wb}/M02-workbench/webos-coedit.md"
                        if (eff_sc_wb and eff_sc_wb not in ("default", "0000-default"))
                        else f"{domain}-data/M02-workbench/webos-coedit.md"
                    )
                    body_txt = rest
                ok_w, res_w = self._safe_wb_write(rel_p, body_txt, append=True)
                events_out.append(self._emit(sid, "turn.tool_activity", {"tool": "workbench_edit", "target": rel_p, "ok": ok_w}))
                if ok_w:
                    reply_parts.append(f"已将内容同步写入草稿 `{res_w}`，中央文档共创器已通过 SSE 实时热更新。")
                else:
                    reply_parts.append(f"写入被安全守卫拦截：`{res_w}`。")
        elif text.startswith("/gewu ") or text.startswith("./gewu "):
            import shlex
            try:
                argv = shlex.split(text)[1:]
            except ValueError as exc:
                reply_parts.append(f"命令语法错误（引号未闭合）：`{exc}`")
                argv = []
            if argv and eff_perm_local == "plan" and any(t in ("put", "trash", "gate", "ops", "tool", "seal", "unlock", "rollback") for t in argv[:3]):
                reply_parts.append("当前处于「规划（Plan）」只读模式，仅允许只读查询（`status`/`query`/`search`/`describe`），已拦截写操作。")
                events_out.append(self._emit(sid, "turn.tool_activity", {"tool": "gewu_rpc", "argv": argv[:4], "ok": False}))
            elif argv:
                rpc_res = self.rpc_caller(argv, "")
                events_out.append(self._emit(sid, "turn.tool_activity", {"tool": "gewu_rpc", "argv": argv[:4], "ok": rpc_res.get("ok")}))
                raw_out = str(rpc_res.get("stdout") or rpc_res.get("stderr") or "")
                try:
                    parsed = json.loads(raw_out) if raw_out.strip().startswith("{") else {}
                except json.JSONDecodeError:
                    parsed = {}
                if isinstance(parsed, Mapping) and (parsed.get("error_code") == "E_HUMAN_SIGNOFF_REQUIRED" or parsed.get("escalation_card")):
                    escalation = dict(parsed.get("escalation_card") or {"type": "human_approval_required", "action": " ".join(argv[:3]), "target_app": "gates"})
                    escalation.setdefault("target_app", "gates")
                    events_out.append(self._emit(sid, "turn.escalation_card", escalation))
                    reply_parts.append(f"该高危操作已按三环边界自动升级为桌面人工签批卡片：`{parsed.get('message') or '请点击下方按钮打开签批窗'}`。")
                else:
                    refs = sorted(set(_CARD_REF_RE.findall(raw_out)))
                    preview = raw_out[:1200] + ("..." if len(raw_out) > 1200 else "")
                    reply_parts.append(f"命令执行完成（`rc={rpc_res.get('exit_code')}`）：\n```json\n{preview}\n```")
                    if refs:
                        reply_parts.append("识别到可点击内链卡片：" + " ".join(f"`{r}`" for r in refs[:8]))
        elif any(k in text for k in ("签批", "终门", "signoff", "冻结")):
            escalation = {
                "type": "human_approval_required",
                "action": f"{alias} gate human-signoff",
                "target_app": "gates",
                "title": f"待人工签批终门（{domain}）",
                "button_label": "在桌面打开门禁签批窗",
            }
            events_out.append(self._emit(sid, "turn.escalation_card", escalation))
            reply_parts.append(f"已检测到终门签批诉求。`Ring 1` 对话流无权直接代签，已为你生成桌面联动签批卡片，请点击直接聚焦「🚦 门禁与时光机」盖章。")
        else:
            # Default: query domain status via :18765 warm RPC and summarize
            rpc_res = self.rpc_caller([alias, "status", "--scope", scope], "")
            events_out.append(self._emit(sid, "turn.tool_activity", {"tool": f"gewu {alias} status", "ok": rpc_res.get("ok")}))
            summary = ""
            try:
                st_obj = json.loads(str(rpc_res.get("stdout") or "{}"))
                summary = str((st_obj.get("capsule") or {}).get("summary") or "")
            except json.JSONDecodeError:
                summary = ""
            reply_parts.append(
                f"已通过 Ring 0 热通道查验 `{domain}/{scope}` 当前态势：{summary or '就绪'}。\n"
                f"快捷指令：\n- `/draft <路径> :: <正文>` 实时写入草稿并热刷新中央编辑器\n"
                f"- `/gewu <子命令>` 执行受控网关或 `./gewu pack run` 沙箱技能\n"
                f"- 输入“终门签批”可触发桌面门禁签批联动卡"
            )

        final_reply = "\n\n".join(reply_parts)
        events_out.append(self._emit(sid, "turn.text_delta", {"delta": final_reply}))
        loc_tools = [
            dict(ev.get("data") or {})
            for ev in events_out
            if str(ev.get("type") or "") == "turn.tool_activity" and isinstance(ev.get("data"), Mapping)
        ]
        loc_changed = [
            str(t["target"])
            for t in loc_tools
            if t.get("tool") == "workbench_edit" and t.get("ok") and t.get("target")
        ]
        with self._lock:
            sess["updated_at"] = _utc_now()
            sess["turns"].append({
                "ts": _utc_now(),
                "turn_id": turn_id_loc,
                "user": text,
                "assistant": final_reply,
                "tools": loc_tools,
                "changed_files": loc_changed,
                "escalation": escalation,
            })
        self._save_persisted_sessions()
        self._append_copilot_ledger(
            sess,
            turn_id=turn_id_loc,
            ts_start=ts_start_loc,
            duration_ms=int((time.monotonic() - t_loc_start) * 1000),
            engine=engine,
            model="local-gateway",
            permission_mode=eff_perm_local,
            active_file=active_file,
            user_prompt=text,
            assistant_reply=final_reply,
            tools=loc_tools,
            changed_files=loc_changed,
            ok=True,
            escalation=escalation,
        )
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "turn_done",
            "session_id": sid,
            "turn_id": turn_id_loc,
            "engine": engine,
            "reply": final_reply,
            "escalation": escalation,
            "events": events_out,
        }

    def _handle_domain_slash(self, text: str, active_domain: str, domain_context: Optional[Mapping[str, Any]]) -> str:
        """Built-in `/domain` interactive command generator outputting `gewu-domain-patch` cards."""
        import shlex
        try:
            parts = shlex.split(text)
        except ValueError:
            parts = text.split()
        sub = str(parts[1]).strip().lower() if len(parts) >= 2 else "help"
        ctx_dom = str((domain_context or {}).get("domain_id") or active_domain or "").strip()
        ctx_editable = bool((domain_context or {}).get("editable")) if isinstance(domain_context, Mapping) else False

        def _wrap_patch(summary: str, patch_obj: Dict[str, Any]) -> str:
            return f"{summary}\n\n```gewu-domain-patch\n{json.dumps(patch_obj, ensure_ascii=False, indent=2)}\n```"

        if sub == "create" and len(parts) >= 4:
            did = parts[2]
            alias = parts[3].lower()
            title = parts[4] if len(parts) >= 5 else did
            tpl_raw = (parts[5] if len(parts) >= 6 else "parallel_branches").lower()
            tpl_map = {
                "linear": "linear_mainline", "linear_mainline": "linear_mainline",
                "parallel": "parallel_branches", "parallel_branches": "parallel_branches",
                "conditional": "conditional_dispatch", "conditional_dispatch": "conditional_dispatch",
                "blank": "blank_custom", "blank_custom": "blank_custom",
            }
            tpl = tpl_map.get(tpl_raw, "parallel_branches")
            return _wrap_patch(
                f"已为你生成新域 **{did}**（别名 `{alias}`，模板 `{tpl}`）的创建提案，点击下方按钮一键建域：",
                {"action": "create_domain", "domain_id": did, "cli_alias": alias, "title": title, "template": tpl},
            )

        if sub == "branch" and len(parts) >= 5:
            parent_g = parts[2]
            b1_id, b1_name = (parts[3].split(":", 1) + [parts[3]])[:2]
            b2_id, b2_name = (parts[4].split(":", 1) + [parts[4]])[:2]
            join_g = parts[5] if len(parts) >= 6 else ""
            gates_patch: List[Dict[str, Any]] = [
                {"id": b1_id, "name": b1_name, "depends_on": [parent_g], "question_policy": "D->" + (join_g or b1_id)},
                {"id": b2_id, "name": b2_name, "depends_on": [parent_g], "question_policy": "D->" + (join_g or b2_id)},
            ]
            if join_g:
                gates_patch.append({"id": join_g, "name": f"{join_g} 支干汇合终审", "depends_on": [b1_id, b2_id], "human_signoff_required": True})
            patch_obj: Dict[str, Any] = {"action": "upsert_gate", "domain_id": ctx_dom, "gates": gates_patch}
            if not ctx_editable and ctx_dom:
                patch_obj = {"action": "clone_and_update", "source_domain": ctx_dom, "new_domain_id": f"{ctx_dom}Custom", "new_alias": re.sub(r"[^a-z0-9]", "", ctx_dom.lower())[:12] + "x", "gates": list((domain_context or {}).get("gates") or []) + gates_patch}
            return _wrap_patch(f"已生成从 `{parent_g}` 拆出并行支干 `{b1_id}` ∥ `{b2_id}` 的流程提案：", patch_obj)

        if sub == "add-gate" and len(parts) >= 4:
            gid = parts[2]
            gname = parts[3]
            deps = []
            signoff = False
            for tok in parts[4:]:
                if tok.startswith("after="):
                    deps.extend([x.strip() for x in tok.split("=", 1)[1].split(",") if x.strip()])
                elif tok in ("signoff", "--signoff"):
                    signoff = True
            g_obj: Dict[str, Any] = {"id": gid, "name": gname}
            if deps:
                g_obj["depends_on"] = deps
            if signoff:
                g_obj["human_signoff_required"] = True
                g_obj["freeze_on_signoff"] = True
            return _wrap_patch(f"已生成新增门禁 `{gid}`（{gname}）提案：", {"action": "upsert_gate", "domain_id": ctx_dom, "gates": [g_obj]})

        if sub == "signoff" and len(parts) >= 3:
            gid = parts[2]
            on = (parts[3].lower() not in ("off", "false", "0")) if len(parts) >= 4 else True
            return _wrap_patch(
                f"已生成门禁 `{gid}` 人类签批切换为 `{on}` 的提案：",
                {"action": "upsert_gate", "domain_id": ctx_dom, "gates": [{"id": gid, "human_signoff_required": on, "freeze_on_signoff": on}]},
            )

        return (
            "### 域与门禁交互快捷指令（`/domain`）\n"
            "- `/domain create <域名> <别名> <中文名> [linear|parallel|conditional|blank]`：生成带主干/支干的新域提案\n"
            "- `/domain branch <父门禁> <支干A:名称> <支干B:名称> [汇合门禁]`：从指定门禁拆出并行双轨支干\n"
            "- `/domain add-gate <门禁ID> <名称> [after=G1,G2] [signoff]`：新增门禁节点并连线\n"
            "- `/domain signoff <门禁ID> [on|off]`：切换门禁的人类签批与冻结守卫\n"
            "- 使用 OpenCode 引擎时，直接用自然语言描述即可自动生成可一键应用的 `gewu-domain-patch` 提案卡。"
        )

