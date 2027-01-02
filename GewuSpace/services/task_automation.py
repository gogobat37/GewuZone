#!/usr/bin/env python3
"""WebOS Task Center runtime: dual-layer task lifecycle state machine, 1:1 session binding,
background turn runner, periodic scheduler, 7-day idle cold-archive & bounded cross-domain ticket relay.

Pure Python 3.9+ stdlib, zero kernel modifications:
- Dual-layer orthogonal state machine:
  1) Lifecycle State (`lifecycle`): `draft` -> `active` <-> `paused` / `completed` -> `archived` -> (`deleted`)
  2) Run State (`run_state`): `idle` | `running_fg` | `running_bg` | `attention`
- Defaults to `task_mode="oneshot"` + `allow_background=False` (foreground execution; client disconnect interrupts).
  `task_mode="standing"` (or enabling schedule/ticket_trigger) automatically enables `allow_background=True`.
- `archived` state force-disables all background/schedule/ticket automation, syncs atomically with
  `<overlay_root>/hidden-tasks.json` (removing archived tasks from Domains live lists & Recent rails without deleting
  any volume data or conversation history), and supports 1-click restore or 7-day idle auto cold-archive for oneshot tasks.
- Persists per-task settings in `<runtime_root>/task-automation.json` (0600, atomic).
- Bounded cross-domain ticket relay (PROC/DLV/MSG only; SYS forever excluded) with source allowlist,
  `max_hops` (1..2) & `trace_root` loop breaker, and per-ticket idempotency.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import queue
import re
import secrets
import tempfile
import threading
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

TASK_AUTOMATION_SCHEMA = "gewu.task-automation/v2"
ALLOWED_AUTO_TICKET_TYPES = frozenset({"PROC", "DLV", "MSG"})
TASK_MODES = frozenset({"oneshot", "standing"})
TASK_LIFECYCLES = frozenset({"draft", "active", "paused", "completed", "archived"})
DEFAULT_IDLE_ARCHIVE_DAYS = 7

_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
_VOL_DOM_RE = re.compile(r"\bvol://(Gewu[A-Za-z0-9_-]+)/")
_SRC_DOM_TAG_RE = re.compile(r"\[source_domain\s*:\s*(Gewu[A-Za-z0-9_-]+)\]", re.I)
_HOP_TAG_RE = re.compile(r"\[hop\s*:\s*(\d+)\]", re.I)
_TRACE_TAG_RE = re.compile(r"\[trace_root\s*:\s*([A-Za-z0-9_:-]{4,64})\]", re.I)
_LEGACY_ATLAS_SKIP = frozenset({
    "90-system", "S10-system", "00-index", "00-dropzone", "10-journal",
    "20-library", "30-artifacts", "40-memory", "50-projects", "60-workbench",
    "70-exports", "K01-decision", "K02-workbench", "M01-decision", "M02-workbench",
})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def _atomic_write_json_0600(dst: Path, payload: Mapping[str, Any]) -> None:
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and _is_link(dst):
            return
        fd, tmp = tempfile.mkstemp(prefix=f".{dst.stem}-", suffix=".tmp", dir=str(dst.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                fp.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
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


def _parse_cron_field(field: str, lo: int, hi: int, *, dow: bool = False) -> Optional[Set[int]]:
    vals: Set[int] = set()
    for part in str(field or "").strip().split(","):
        p = part.strip()
        if not p:
            return None
        step = 1
        if "/" in p:
            p, s_str = p.split("/", 1)
            if not s_str.isdigit() or int(s_str) <= 0:
                return None
            step = int(s_str)
        if p == "*":
            a, b = lo, (6 if dow else hi)
        elif "-" in p:
            a_s, b_s = p.split("-", 1)
            if not (a_s.isdigit() and b_s.isdigit()):
                return None
            a, b = int(a_s), int(b_s)
        elif p.isdigit():
            a = b = int(p)
        else:
            return None
        if dow and a == 7 and b == 7:
            a = b = 0
        if a < lo or b > hi or a > b:
            return None
        for x in range(a, b + 1, step):
            vals.add(0 if (dow and x == 7) else x)
    return vals if vals else None


def parse_cron_expr(expr: str) -> Optional[Tuple[Set[int], Set[int], Set[int], Set[int], Set[int]]]:
    parts = str(expr or "").strip().split()
    if len(parts) != 5:
        return None
    mins = _parse_cron_field(parts[0], 0, 59)
    hrs = _parse_cron_field(parts[1], 0, 23)
    doms = _parse_cron_field(parts[2], 1, 31)
    mons = _parse_cron_field(parts[3], 1, 12)
    dows = _parse_cron_field(parts[4], 0, 7, dow=True)
    if None in (mins, hrs, doms, mons, dows):
        return None
    return mins, hrs, doms, mons, dows  # type: ignore[return-value]


def cron_matches(expr: str, dt: datetime) -> bool:
    parsed = parse_cron_expr(expr)
    if parsed is None:
        return False
    mins, hrs, doms, mons, dows = parsed
    cron_dow = (dt.weekday() + 1) % 7
    return (
        dt.minute in mins
        and dt.hour in hrs
        and dt.day in doms
        and dt.month in mons
        and cron_dow in dows
    )


def compute_next_cron_iso(expr: str, after_dt: Optional[datetime] = None) -> str:
    parsed = parse_cron_expr(expr)
    if parsed is None:
        return ""
    mins, hrs, doms, mons, dows = parsed
    cand = (after_dt or datetime.now().astimezone()).replace(second=0, microsecond=0) + timedelta(minutes=1)
    end_dt = cand + timedelta(days=366 * 4)
    while cand < end_dt:
        if cand.month not in mons:
            ny = cand.year + (1 if cand.month == 12 else 0)
            nm = 1 if cand.month == 12 else (cand.month + 1)
            cand = cand.replace(year=ny, month=nm, day=1, hour=0, minute=0)
            continue
        cron_dow = (cand.weekday() + 1) % 7
        if cand.day not in doms or cron_dow not in dows:
            cand = (cand + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if cand.hour not in hrs:
            cand = (cand + timedelta(hours=1)).replace(minute=0)
            continue
        if cand.minute not in mins:
            cand = cand + timedelta(minutes=1)
            continue
        return cand.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ""


def default_task_config(domain: str, scope: str) -> Dict[str, Any]:
    dom = str(domain or "GewuResearch").strip()
    sc = str(scope or "default").strip() or "default"
    return {
        "task_key": f"{dom}:{sc}",
        "domain": dom,
        "scope": sc,
        "title": "",
        "task_mode": "oneshot",
        "lifecycle": "active",
        "allow_background": False,
        "primary_session_id": "",
        "idle_archive_days": DEFAULT_IDLE_ARCHIVE_DAYS,
        "created_at": "",
        "last_activity_at": "",
        "completed_at": "",
        "archived_at": "",
        "archived_reason": "",
        "schedule": {
            "enabled": False,
            "mode": "interval",
            "interval_min": 60,
            "cron_expr": "0 9 * * *",
            "prompt": "",
            "max_runs_per_day": 12,
            "auto_pause_failures": 3,
            "last_run_at": "",
            "last_run_minute": "",
            "last_run_day": "",
            "runs_today": 0,
            "consecutive_failures": 0,
            "last_status": "",
            "last_error": "",
            "next_run_at": "",
        },
        "ticket_trigger": {
            "enabled": False,
            "allowed_types": ["PROC", "DLV", "MSG"],
            "source_mode": "human_only",
            "allowed_source_domains": [],
            "action_mode": "reply",
            "session_mode": "reuse",
            "max_hops": 1,
            "handled_ticket_ids": [],
            "active_handoffs": {},
            "last_ticket_id": "",
            "last_triggered_at": "",
        },
    }


def _sanitize_task_config(domain: str, scope: str, raw: Mapping[str, Any], prev: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    base = default_task_config(domain, scope)
    if isinstance(prev, Mapping):
        for k_str in ("title", "primary_session_id", "created_at", "last_activity_at", "completed_at", "archived_at", "archived_reason"):
            if prev.get(k_str):
                base[k_str] = str(prev[k_str])
        if prev.get("task_mode") in TASK_MODES:
            base["task_mode"] = str(prev["task_mode"])
        if prev.get("lifecycle") in TASK_LIFECYCLES:
            base["lifecycle"] = str(prev["lifecycle"])
        if "allow_background" in prev:
            base["allow_background"] = bool(prev.get("allow_background"))
        if "idle_archive_days" in prev:
            try:
                base["idle_archive_days"] = max(0, min(365, int(prev["idle_archive_days"])))
            except (TypeError, ValueError):
                pass
        if isinstance(prev.get("schedule"), Mapping):
            base["schedule"].update(prev["schedule"])
        if isinstance(prev.get("ticket_trigger"), Mapping):
            base["ticket_trigger"].update(prev["ticket_trigger"])

    if "title" in raw and str(raw.get("title") or "").strip():
        base["title"] = str(raw["title"]).strip()[:200]
    if "primary_session_id" in raw and str(raw.get("primary_session_id") or "").strip():
        base["primary_session_id"] = str(raw["primary_session_id"]).strip()[:80]
    if "created_at" in raw and str(raw.get("created_at") or "").strip():
        base["created_at"] = str(raw["created_at"]).strip()[:40]
    if "last_activity_at" in raw and str(raw.get("last_activity_at") or "").strip():
        base["last_activity_at"] = str(raw["last_activity_at"]).strip()[:40]
    if "completed_at" in raw:
        base["completed_at"] = str(raw.get("completed_at") or "").strip()[:40]
    if "archived_at" in raw:
        base["archived_at"] = str(raw.get("archived_at") or "").strip()[:40]
    if "archived_reason" in raw:
        base["archived_reason"] = str(raw.get("archived_reason") or "").strip()[:80]
    if "idle_archive_days" in raw:
        try:
            base["idle_archive_days"] = max(0, min(365, int(raw["idle_archive_days"])))
        except (TypeError, ValueError):
            pass

    explicit_mode = str(raw.get("task_mode") or "").strip().lower()
    if explicit_mode in TASK_MODES:
        base["task_mode"] = explicit_mode
    explicit_lc = str(raw.get("lifecycle") or "").strip().lower()
    if explicit_lc in TASK_LIFECYCLES:
        base["lifecycle"] = explicit_lc

    if "allow_background" in raw:
        base["allow_background"] = bool(raw.get("allow_background"))

    raw_sc = raw.get("schedule")
    if isinstance(raw_sc, Mapping):
        sc = base["schedule"]
        if "enabled" in raw_sc:
            sc["enabled"] = bool(raw_sc["enabled"])
            if sc["enabled"]:
                sc["consecutive_failures"] = 0
        if raw_sc.get("mode") in ("interval", "cron"):
            sc["mode"] = str(raw_sc["mode"])
        if "interval_min" in raw_sc:
            try:
                sc["interval_min"] = max(5, min(10080, int(raw_sc["interval_min"])))
            except (TypeError, ValueError):
                pass
        if "cron_expr" in raw_sc:
            ce = str(raw_sc.get("cron_expr") or "").strip()
            if ce and parse_cron_expr(ce) is not None:
                sc["cron_expr"] = ce
        if "prompt" in raw_sc:
            sc["prompt"] = str(raw_sc.get("prompt") or "").strip()[:2000]
        if "max_runs_per_day" in raw_sc:
            try:
                sc["max_runs_per_day"] = max(1, min(96, int(raw_sc["max_runs_per_day"])))
            except (TypeError, ValueError):
                pass
        if "auto_pause_failures" in raw_sc:
            try:
                sc["auto_pause_failures"] = max(1, min(10, int(raw_sc["auto_pause_failures"])))
            except (TypeError, ValueError):
                pass
        if sc["enabled"]:
            if sc["mode"] == "cron":
                sc["next_run_at"] = compute_next_cron_iso(sc["cron_expr"])
            else:
                last_dt = _parse_iso(str(sc.get("last_run_at") or "")) or _utc_now()
                sc["next_run_at"] = _utc_iso(last_dt + timedelta(minutes=int(sc["interval_min"])))
        else:
            sc["next_run_at"] = ""

    raw_tt = raw.get("ticket_trigger")
    if isinstance(raw_tt, Mapping):
        tt = base["ticket_trigger"]
        if "enabled" in raw_tt:
            tt["enabled"] = bool(raw_tt["enabled"])
        if isinstance(raw_tt.get("allowed_types"), list):
            # Iron law: SYS is NEVER permitted in auto-trigger
            clean_t = [str(x).strip().upper() for x in raw_tt["allowed_types"] if str(x).strip().upper() in ALLOWED_AUTO_TICKET_TYPES]
            tt["allowed_types"] = list(dict.fromkeys(clean_t)) or ["PROC", "DLV", "MSG"]
        if raw_tt.get("source_mode") in ("human_only", "allow_domains"):
            tt["source_mode"] = str(raw_tt["source_mode"])
        if isinstance(raw_tt.get("allowed_source_domains"), list):
            tt["allowed_source_domains"] = [
                str(x).strip()
                for x in raw_tt["allowed_source_domains"]
                if re.fullmatch(r"Gewu[A-Za-z0-9_-]{1,48}", str(x).strip()) and str(x).strip() != domain
            ][:20]
        if raw_tt.get("action_mode") in ("reply", "work"):
            tt["action_mode"] = str(raw_tt["action_mode"])
        if raw_tt.get("session_mode") in ("reuse", "fresh_per_ticket"):
            tt["session_mode"] = str(raw_tt["session_mode"])
        if "max_hops" in raw_tt:
            try:
                tt["max_hops"] = max(1, min(2, int(raw_tt["max_hops"])))
            except (TypeError, ValueError):
                pass
        if isinstance(raw_tt.get("active_handoffs"), Mapping):
            clean_ah: Dict[str, Dict[str, Any]] = {}
            for hk, hv in list(raw_tt["active_handoffs"].items())[-50:]:
                if str(hk).strip() and isinstance(hv, Mapping):
                    clean_ah[str(hk).strip()] = dict(hv)
            tt["active_handoffs"] = clean_ah

    # Mode coherence rules:
    # 1) Enabling schedule or ticket_trigger automatically promotes task_mode -> standing & allow_background -> True
    if base["schedule"]["enabled"] or base["ticket_trigger"]["enabled"]:
        if explicit_mode == "oneshot" and not (
            (isinstance(raw_sc, Mapping) and raw_sc.get("enabled"))
            or (isinstance(raw_tt, Mapping) and raw_tt.get("enabled"))
        ):
            # Explicit downgrade to oneshot turns off standing triggers
            base["schedule"]["enabled"] = False
            base["schedule"]["next_run_at"] = ""
            base["ticket_trigger"]["enabled"] = False
        else:
            base["task_mode"] = "standing"
            base["allow_background"] = True
    elif base["task_mode"] == "standing" and "allow_background" not in raw:
        base["allow_background"] = True

    # 2) Archived hard-poweroff invariant: archived tasks NEVER stay background-active, scheduled, or listening
    if base["lifecycle"] == "archived":
        base["allow_background"] = False
        base["schedule"]["enabled"] = False
        base["schedule"]["next_run_at"] = ""
        base["ticket_trigger"]["enabled"] = False
        if not base["archived_at"]:
            base["archived_at"] = _utc_iso()

    if not base["created_at"]:
        base["created_at"] = _utc_iso()
    return base


def _parse_frontmatter_flat(raw_txt: str) -> Tuple[Dict[str, Any], str]:
    norm = raw_txt.lstrip("\ufeff").replace("\r\n", "\n")
    if not norm.startswith("---\n"):
        return {}, norm
    end = norm.find("\n---\n", 4)
    if end < 0:
        return {}, norm
    fm_txt = norm[4:end]
    body = norm[end + 5 :]
    meta: Dict[str, Any] = {}
    for ln in fm_txt.splitlines():
        if ":" not in ln or ln.startswith((" ", "\t", "-")):
            continue
        k, v = ln.split(":", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            continue
        if v.startswith('"') and v.endswith('"'):
            v = v[1:-1]
        elif v.startswith("'") and v.endswith("'"):
            v = v[1:-1]
        elif v.lower() in ("true", "false"):
            meta[k] = (v.lower() == "true")
            continue
        elif v.isdigit():
            meta[k] = int(v)
            continue
        meta[k] = v
    return meta, body


def _read_manifest_title_fast(task_dir: Path, scope: str) -> str:
    if not task_dir.is_dir() or _is_link(task_dir):
        return scope
    candidates: List[Path] = []
    for p in sorted(task_dir.glob("MANIFEST*.md")):
        if p.is_file() and not _is_link(p):
            candidates.append(p)
    for sys_sub in ("90-system", "S10-system"):
        sd = task_dir / sys_sub
        if sd.is_dir() and not _is_link(sd):
            for p in sorted(sd.glob("MANIFEST*.md")):
                if p.is_file() and not _is_link(p):
                    candidates.append(p)
            sf = sd / "scope.json"
            if sf.is_file() and not _is_link(sf):
                try:
                    sobj = json.loads(sf.read_text("utf-8"))
                    if isinstance(sobj, Mapping) and str(sobj.get("title") or "").strip():
                        ttl_s = str(sobj["title"]).strip()
                        if ttl_s != scope:
                            return ttl_s
                except (OSError, json.JSONDecodeError):
                    pass
    for mp in candidates[:2]:
        try:
            fm, _ = _parse_frontmatter_flat(mp.read_text("utf-8-sig", errors="replace")[:4096])
            ttl = str(fm.get("title") or fm.get("short_title") or "").strip()
            if ttl:
                return ttl
        except OSError:
            pass
    return scope


class TaskAutomationManager:
    """Manages dual-layer task lifecycle, 1:1 session binding, background turn execution, schedules & ticket relays."""

    def __init__(
        self,
        ws_root: Path,
        data_root: Path,
        runtime_root: Path,
        harness: Any,
        event_hub: Any,
        *,
        overlay_root: Optional[Path] = None,
        enable_scheduler: bool = False,
        tick_sec: float = 15.0,
        ticket_runner: Optional[Callable[[List[str]], Tuple[int, Dict[str, Any]]]] = None,
    ) -> None:
        self.ws_root = ws_root.resolve()
        self.data_root = data_root.resolve()
        self.runtime_root = runtime_root.resolve()
        self.overlay_root = (overlay_root or (self.data_root / ".gewu")).resolve()
        self.harness = harness
        self.event_hub = event_hub
        self.ticket_runner = ticket_runner
        self.tick_sec = max(1.0, float(tick_sec))
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._configs: Dict[str, Dict[str, Any]] = {}
        self._visited_relays: List[str] = []
        self._active_runs: Dict[str, Dict[str, Any]] = {}
        self._recent_runs: Dict[str, Dict[str, Any]] = {}
        self._sched_thread: Optional[threading.Thread] = None
        self._load_config()
        if enable_scheduler:
            self._start_scheduler()

    def close(self) -> None:
        self._stop_evt.set()

    def _config_path(self) -> Path:
        return self.runtime_root / "task-automation.json"

    def _hidden_tasks_path(self) -> Path:
        return self.overlay_root / "hidden-tasks.json"

    def _load_hidden_tasks_raw(self) -> Dict[str, Dict[str, Any]]:
        p = self._hidden_tasks_path()
        if not p.is_file() or _is_link(p):
            return {}
        try:
            obj = json.loads(p.read_text("utf-8"))
            if isinstance(obj, Mapping):
                out: Dict[str, Dict[str, Any]] = {}
                for k, v in obj.items():
                    ks = str(k or "").strip()
                    if ks and ":" in ks:
                        out[ks] = dict(v) if isinstance(v, Mapping) else {}
                return out
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _sync_hidden_tasks_map(self, archived_entries: Mapping[str, Mapping[str, Any]], *, remove_keys: Sequence[str] = ()) -> None:
        """Keep `<overlay_root>/hidden-tasks.json` synchronized with `archived` lifecycle so Domains & Recent rail stay clean."""
        with self._io_lock:
            cur = self._load_hidden_tasks_raw()
            changed = False
            for rk in remove_keys:
                if rk in cur:
                    cur.pop(rk, None)
                    changed = True
            for tkey, info in archived_entries.items():
                dom, sc = (tkey.split(":", 1) if ":" in tkey else ("", "default"))
                if not dom or sc == "default":
                    continue
                if tkey not in cur or not cur[tkey].get("archived"):
                    cur[tkey] = {
                        "domain_id": dom,
                        "scope": sc,
                        "hidden_at": str(info.get("archived_at") or _utc_iso()),
                        "archived": True,
                        "reason": str(info.get("archived_reason") or "manual"),
                    }
                    changed = True
            if changed:
                _atomic_write_json_0600(self._hidden_tasks_path(), cur)

    def _load_config(self) -> None:
        p = self._config_path()
        if p.is_file() and not _is_link(p):
            try:
                obj = json.loads(p.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                obj = None
            if isinstance(obj, Mapping):
                raw_tasks = obj.get("tasks")
                raw_relays = obj.get("visited_relays")
                with self._lock:
                    if isinstance(raw_tasks, Mapping):
                        for tk, rec in raw_tasks.items():
                            if not isinstance(rec, Mapping):
                                continue
                            dom = str(rec.get("domain") or (str(tk).split(":", 1)[0] if ":" in str(tk) else "")).strip()
                            sc = str(rec.get("scope") or (str(tk).split(":", 1)[1] if ":" in str(tk) else "default")).strip() or "default"
                            if dom:
                                self._configs[f"{dom}:{sc}"] = _sanitize_task_config(dom, sc, rec)
                    if isinstance(raw_relays, list):
                        self._visited_relays = [str(x) for x in raw_relays[-500:] if str(x).strip()]

        # Absorb legacy hidden-tasks.json entries as `archived` tasks so users can view/restore/purge them
        hidden_raw = self._load_hidden_tasks_raw()
        if hidden_raw:
            with self._lock:
                for tk, hinfo in hidden_raw.items():
                    if ":" not in tk:
                        continue
                    dom, sc = tk.split(":", 1)
                    if not dom or not sc:
                        continue
                    prev = self._configs.get(tk)
                    if prev is None or prev.get("lifecycle") != "archived":
                        self._configs[tk] = _sanitize_task_config(
                            dom,
                            sc,
                            {
                                "lifecycle": "archived",
                                "archived_at": str(hinfo.get("hidden_at") or _utc_iso()),
                                "archived_reason": str(hinfo.get("reason") or "legacy_hidden"),
                            },
                            prev=prev,
                        )

    def _save_config(self) -> None:
        with self._io_lock:
            with self._lock:
                payload = {
                    "schema": TASK_AUTOMATION_SCHEMA,
                    "updated_at": _utc_iso(),
                    "tasks": dict(self._configs),
                    "visited_relays": list(self._visited_relays[-500:]),
                }
            _atomic_write_json_0600(self._config_path(), payload)

    def get_task_config(self, domain: str, scope: str) -> Dict[str, Any]:
        dom = str(domain or "GewuResearch").strip()
        sc = str(scope or "default").strip() or "default"
        tkey = f"{dom}:{sc}"
        with self._lock:
            rec = self._configs.get(tkey)
            if rec is not None:
                return json.loads(json.dumps(rec))
        return default_task_config(dom, sc)

    def bind_primary_session(self, domain: str, scope: str, session_id: str, *, title: str = "") -> None:
        dom = str(domain or "").strip()
        sc = str(scope or "default").strip() or "default"
        sid = str(session_id or "").strip()
        if not dom or not sid or not _SAFE_KEY_RE.fullmatch(f"{dom}:{sc}"):
            return
        tkey = f"{dom}:{sc}"
        with self._lock:
            prev = self._configs.get(tkey)
            patch: Dict[str, Any] = {"primary_session_id": sid}
            if title:
                patch["title"] = title
            if prev is None:
                patch["created_at"] = _utc_iso()
            self._configs[tkey] = _sanitize_task_config(dom, sc, patch, prev=prev)
        self._save_config()

    def update_task_config(self, domain: str, scope: str, patch: Mapping[str, Any]) -> Dict[str, Any]:
        dom = str(domain or "").strip()
        sc = str(scope or "default").strip() or "default"
        if not dom or not _SAFE_KEY_RE.fullmatch(f"{dom}:{sc}"):
            return {"ok": False, "error_code": "E_INVALID_TASK_KEY", "message": "非法任务标识"}
        tkey = f"{dom}:{sc}"
        with self._lock:
            prev = self._configs.get(tkey)
            prev_lc = str((prev or {}).get("lifecycle") or "active")
            merged = _sanitize_task_config(dom, sc, patch, prev=prev)
            self._configs[tkey] = merged
        self._save_config()
        if merged["lifecycle"] == "archived":
            self._sync_hidden_tasks_map({tkey: merged})
        elif prev_lc == "archived" and merged["lifecycle"] != "archived":
            self._sync_hidden_tasks_map({}, remove_keys=[tkey])
        if self.event_hub is not None:
            self.event_hub.publish("task.config_updated", {
                "task_key": tkey,
                "domain": dom,
                "scope": sc,
                "lifecycle": merged["lifecycle"],
                "task_mode": merged["task_mode"],
            })
        return {"ok": True, "schema": TASK_AUTOMATION_SCHEMA, "task_key": tkey, "config": json.loads(json.dumps(merged))}

    def transition_task_lifecycle(self, domain: str, scope: str, action: str, *, title: str = "", reason: str = "") -> Dict[str, Any]:
        """Execute validated state machine transitions: complete | archive | restore | pause | resume."""
        dom = str(domain or "").strip()
        sc = str(scope or "default").strip() or "default"
        act = str(action or "").strip().lower()
        if not dom or not _SAFE_KEY_RE.fullmatch(f"{dom}:{sc}"):
            return {"ok": False, "error_code": "E_INVALID_TASK_KEY", "message": "非法任务标识"}
        if act not in ("complete", "archive", "restore", "activate", "pause", "resume"):
            return {"ok": False, "error_code": "E_INVALID_LIFECYCLE_ACTION", "message": f"不支持的状态迁移操作：{act}"}
        tkey = f"{dom}:{sc}"
        now_s = _utc_iso()

        with self._lock:
            is_running = (tkey in self._active_runs)
            if is_running and act in ("archive", "complete", "pause"):
                return {
                    "ok": False,
                    "error_code": "E_TASK_RUNNING",
                    "message": "该任务当前正在执行中，请先停止或等待本轮执行完毕后再操作",
                }
            prev = self._configs.get(tkey)
            patch: Dict[str, Any] = {}
            if title:
                patch["title"] = title
            if act == "complete":
                patch["lifecycle"] = "completed"
                patch["completed_at"] = now_s
                patch["archived_at"] = ""
            elif act == "archive":
                patch["lifecycle"] = "archived"
                patch["archived_at"] = now_s
                patch["archived_reason"] = reason or "manual"
            elif act in ("restore", "activate"):
                patch["lifecycle"] = "active"
                patch["archived_at"] = ""
                patch["archived_reason"] = ""
                patch["completed_at"] = ""
                patch["last_activity_at"] = now_s
                if prev and prev.get("task_mode") == "standing":
                    patch["allow_background"] = True
            elif act == "pause":
                patch["lifecycle"] = "paused"
            elif act == "resume":
                patch["lifecycle"] = "active"
                patch["archived_at"] = ""
                patch["last_activity_at"] = now_s
                if prev and isinstance(prev.get("schedule"), Mapping) and prev["schedule"].get("enabled"):
                    patch["schedule"] = {"enabled": True}
            merged = _sanitize_task_config(dom, sc, patch, prev=prev)
            self._configs[tkey] = merged

        self._save_config()
        if merged["lifecycle"] == "archived":
            self._sync_hidden_tasks_map({tkey: merged})
        else:
            self._sync_hidden_tasks_map({}, remove_keys=[tkey])

        if self.event_hub is not None:
            self.event_hub.publish("task.lifecycle_updated", {
                "task_key": tkey,
                "domain": dom,
                "scope": sc,
                "action": act,
                "lifecycle": merged["lifecycle"],
            })
        return {"ok": True, "task_key": tkey, "action": act, "lifecycle": merged["lifecycle"], "config": json.loads(json.dumps(merged))}

    def batch_archive_completed(self) -> Dict[str, Any]:
        """Archive all non-running tasks currently in `completed` lifecycle."""
        now_s = _utc_iso()
        archived_map: Dict[str, Dict[str, Any]] = {}
        with self._lock:
            for tkey, rec in list(self._configs.items()):
                if tkey in self._active_runs:
                    continue
                if rec.get("lifecycle") == "completed":
                    dom, sc = str(rec["domain"]), str(rec["scope"])
                    merged = _sanitize_task_config(
                        dom,
                        sc,
                        {"lifecycle": "archived", "archived_at": now_s, "archived_reason": "batch_completed"},
                        prev=rec,
                    )
                    self._configs[tkey] = merged
                    archived_map[tkey] = merged
        if archived_map:
            self._save_config()
            self._sync_hidden_tasks_map(archived_map)
            if self.event_hub is not None:
                self.event_hub.publish("task.lifecycle_updated", {
                    "action": "batch_archive_completed",
                    "archived_keys": sorted(archived_map.keys()),
                })
        return {"ok": True, "archived_count": len(archived_map), "archived_keys": sorted(archived_map.keys())}

    def sweep_idle_oneshot_archives(
        self,
        *,
        now_dt: Optional[datetime] = None,
        fallback_mtimes: Optional[Mapping[str, float]] = None,
    ) -> List[str]:
        """Automatically cold-archive idle `oneshot` tasks older than `idle_archive_days` (default 7 days; zero data loss)."""
        now_utc = (now_dt or _utc_now()).astimezone(timezone.utc)
        now_s = _utc_iso(now_utc)
        archived_map: Dict[str, Dict[str, Any]] = {}
        mtimes = fallback_mtimes or {}

        with self._lock:
            # Also seed any discovered oneshot tasks from fallback_mtimes that aren't in _configs yet if already expired
            cand_keys = set(self._configs.keys()) | set(mtimes.keys())
            for tkey in sorted(cand_keys):
                if ":" not in tkey or tkey in self._active_runs:
                    continue
                dom, sc = tkey.split(":", 1)
                if not dom or sc in ("default", "0000-default"):
                    continue
                rec = self._configs.get(tkey)
                if rec is not None:
                    if rec.get("task_mode") != "oneshot" or rec.get("lifecycle") not in ("active", "completed"):
                        continue
                    if (rec.get("schedule") or {}).get("enabled") or (rec.get("ticket_trigger") or {}).get("enabled"):
                        continue
                    ttl_days = int(rec.get("idle_archive_days") if rec.get("idle_archive_days") is not None else DEFAULT_IDLE_ARCHIVE_DAYS)
                    if ttl_days <= 0:
                        continue
                    ref_iso = str(rec.get("last_activity_at") or rec.get("completed_at") or rec.get("created_at") or "")
                    ref_dt = _parse_iso(ref_iso)
                else:
                    ttl_days = DEFAULT_IDLE_ARCHIVE_DAYS
                    ref_dt = None
                if ref_dt is None and tkey in mtimes and mtimes[tkey] > 0:
                    ref_dt = datetime.fromtimestamp(float(mtimes[tkey]), tz=timezone.utc)
                if ref_dt is None:
                    continue
                if (now_utc - ref_dt) >= timedelta(days=ttl_days):
                    merged = _sanitize_task_config(
                        dom,
                        sc,
                        {"lifecycle": "archived", "archived_at": now_s, "archived_reason": f"idle_{ttl_days}d"},
                        prev=rec,
                    )
                    self._configs[tkey] = merged
                    archived_map[tkey] = merged

        if archived_map:
            self._save_config()
            self._sync_hidden_tasks_map(archived_map)
        return sorted(archived_map.keys())

    def remove_task_record(self, domain: str, scope: str) -> Dict[str, Any]:
        """Remove task record upon explicit task deletion (refuses if currently running)."""
        dom = str(domain or "").strip()
        sc = str(scope or "default").strip() or "default"
        tkey = f"{dom}:{sc}"
        with self._lock:
            if tkey in self._active_runs:
                return {"ok": False, "error_code": "E_TASK_RUNNING", "message": "任务正在运行中，请先停止后再删除"}
            self._configs.pop(tkey, None)
            self._recent_runs.pop(tkey, None)
        self._save_config()
        self._sync_hidden_tasks_map({}, remove_keys=[tkey])
        return {"ok": True, "task_key": tkey}

    def is_task_running(self, domain: str, scope: str) -> bool:
        tkey = f"{str(domain or '').strip()}:{str(scope or 'default').strip() or 'default'}"
        with self._lock:
            return tkey in self._active_runs

    def is_background_allowed(self, domain: str, scope: str) -> bool:
        cfg = self.get_task_config(domain, scope)
        if cfg.get("lifecycle") == "archived":
            return False
        if cfg.get("task_mode") == "standing":
            return True
        return bool(cfg.get("allow_background", False))

    def has_active_runs(self) -> bool:
        with self._lock:
            return any(r.get("status") == "running" for r in self._active_runs.values())

    def _publish_run_state(self, run_snap: Mapping[str, Any]) -> None:
        if self.event_hub is not None:
            self.event_hub.publish("task.run_state", {
                "run_id": run_snap.get("run_id", ""),
                "task_key": run_snap.get("task_key", ""),
                "domain": run_snap.get("domain", ""),
                "scope": run_snap.get("scope", ""),
                "session_id": run_snap.get("session_id", ""),
                "status": run_snap.get("status", ""),
                "run_state": run_snap.get("run_state", ""),
                "execution_mode": run_snap.get("execution_mode", "foreground"),
                "trigger_source": run_snap.get("trigger_source", "manual"),
                "trigger_ref": run_snap.get("trigger_ref", ""),
                "turn_id": run_snap.get("turn_id", ""),
                "started_at": run_snap.get("started_at", ""),
                "finished_at": run_snap.get("finished_at", ""),
                "error": run_snap.get("error", ""),
            })

    def start_background_turn(
        self,
        sid: str,
        prompt: str,
        *,
        domain: str = "",
        scope: str = "",
        engine: str = "",
        active_file: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
        trigger_source: str = "manual",
        trigger_ref: str = "",
        preserve_primary_session: bool = False,
        on_finish: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Optional["queue.Queue[Optional[Dict[str, Any]]]"]]:
        """Launch `harness.stream_turn` on a managed worker thread and return (run_rec, sub_queue)."""
        if self.harness is None:
            return None, None
        eff_dom = str(domain or "").strip()
        eff_sc = str(scope or "").strip()
        if not eff_dom or not eff_sc:
            with self.harness._lock:
                s_obj = self.harness._sessions.get(sid) or {}
                eff_dom = eff_dom or str(s_obj.get("domain") or "GewuResearch")
                eff_sc = eff_sc or str(s_obj.get("scope") or "default")
        eff_sc = eff_sc or "default"
        tkey = f"{eff_dom}:{eff_sc}"
        now_s = _utc_iso()

        # Bind 1:1 session, update last_activity_at, and wake up draft/completed/archived task if user initiates turn
        is_unbound_chat = eff_sc in ("default", "0000-default")
        unarchived_now = False
        persist_cfg = False
        with self._lock:
            prev_cfg = self._configs.get(tkey)
            if is_unbound_chat and trigger_source == "manual" and prev_cfg is None:
                allow_bg = False
            else:
                prev_lc = str((prev_cfg or {}).get("lifecycle") or "active")
                patch_run: Dict[str, Any] = {
                    "last_activity_at": now_s,
                }
                if not preserve_primary_session:
                    patch_run["primary_session_id"] = sid
                if trigger_source == "manual" and prev_lc in ("draft", "completed", "archived"):
                    patch_run["lifecycle"] = "active"
                    patch_run["archived_at"] = ""
                    patch_run["archived_reason"] = ""
                    patch_run["completed_at"] = ""
                    unarchived_now = (prev_lc == "archived")
                merged_cfg = _sanitize_task_config(eff_dom, eff_sc, patch_run, prev=prev_cfg)
                self._configs[tkey] = merged_cfg
                allow_bg = bool(merged_cfg.get("allow_background")) or (trigger_source in ("schedule", "ticket"))
                persist_cfg = True

        if persist_cfg:
            self._save_config()
        if unarchived_now:
            self._sync_hidden_tasks_map({}, remove_keys=[tkey])

        exec_mode = "background" if allow_bg else "foreground"
        r_state = "running_bg" if allow_bg else "running_fg"
        sub_q: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue(maxsize=512)
        run_id = f"run-{secrets.token_hex(5)}"
        run_rec: Dict[str, Any] = {
            "run_id": run_id,
            "task_key": tkey,
            "domain": eff_dom,
            "scope": eff_sc,
            "session_id": sid,
            "status": "running",
            "run_state": r_state,
            "execution_mode": exec_mode,
            "trigger_source": trigger_source,
            "trigger_ref": trigger_ref,
            "started_at": now_s,
            "finished_at": "",
            "prompt_preview": str(prompt or "").strip()[:140],
            "turn_id": "",
            "error": "",
            "watchdog_triggered": False,
            "_subs": [sub_q],
        }
        with self._lock:
            self._active_runs[tkey] = run_rec
        self._publish_run_state(run_rec)

        def _broadcast(chunk: Dict[str, Any]) -> None:
            if chunk.get("turn_id"):
                run_rec["turn_id"] = str(chunk["turn_id"])
            with self._lock:
                subs = list(run_rec.get("_subs") or [])
            for sq in subs:
                try:
                    sq.put_nowait(chunk)
                except queue.Full:
                    try:
                        sq.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        sq.put_nowait(chunk)
                    except queue.Full:
                        pass

        def _worker() -> None:
            done_chunk: Dict[str, Any] = {}
            try:
                def _emit_wrap(chunk: Dict[str, Any]) -> None:
                    nonlocal done_chunk
                    if chunk.get("type") == "done":
                        done_chunk = dict(chunk)
                    _broadcast(chunk)

                turn_kw: Dict[str, Any] = {
                    "active_file": active_file,
                    "model": model,
                    "thinking": thinking,
                    "permission_mode": permission_mode,
                    "link_active_file": link_active_file,
                    "selection_text": selection_text,
                    "domain_context": domain_context,
                }
                if engine:
                    turn_kw["engine"] = engine
                try:
                    self.harness.stream_turn(sid, prompt, _emit_wrap, **turn_kw)
                except TypeError:
                    turn_kw.pop("engine", None)
                    self.harness.stream_turn(sid, prompt, _emit_wrap, **turn_kw)
            except Exception as exc:  # noqa: BLE001
                err_c = {"type": "error", "error_code": "E_TURN_WORKER", "message": str(exc)[:300]}
                done_chunk = {"ok": False, "error": str(exc)[:300]}
                _broadcast(err_c)
            finally:
                is_wd = bool(done_chunk.get("watchdog_triggered"))
                is_int = bool(done_chunk.get("interrupted"))
                is_ok = bool(done_chunk.get("ok", True)) and not is_wd and not is_int
                fin_st = "watchdog_halted" if is_wd else ("interrupted" if is_int else ("done" if is_ok else "error"))
                fin_rstate = "attention" if fin_st in ("error", "watchdog_halted") else "idle"
                fin_err = "" if is_ok else str(done_chunk.get("error") or done_chunk.get("reply") or done_chunk.get("message") or "")[:240]
                fin_ts = _utc_iso()
                with self._lock:
                    run_rec["status"] = fin_st
                    run_rec["run_state"] = fin_rstate
                    run_rec["finished_at"] = fin_ts
                    run_rec["error"] = fin_err
                    run_rec["watchdog_triggered"] = is_wd
                    if tkey in self._configs:
                        self._configs[tkey]["last_activity_at"] = fin_ts
                    subs = list(run_rec.get("_subs") or [])
                    run_rec["_subs"] = []
                    snap = {k: v for k, v in run_rec.items() if not k.startswith("_")}
                    if self._active_runs.get(tkey) is run_rec:
                        self._active_runs.pop(tkey, None)
                    self._recent_runs[tkey] = snap
                    if len(self._recent_runs) > 200:
                        oldest_k = min(
                            self._recent_runs.keys(),
                            key=lambda k: str((self._recent_runs.get(k) or {}).get("finished_at") or ""),
                        )
                        if oldest_k != tkey:
                            self._recent_runs.pop(oldest_k, None)
                for sq in subs:
                    try:
                        sq.put_nowait(None)
                    except queue.Full:
                        pass
                self._publish_run_state(snap)
                if on_finish is not None:
                    try:
                        on_finish(snap)
                    except Exception:  # noqa: BLE001
                        pass

        threading.Thread(target=_worker, daemon=True, name=f"task-run-{run_id}").start()
        return run_rec, sub_q

    def detach_subscriber(self, run_rec: Optional[Mapping[str, Any]], sub_q: Optional["queue.Queue[Any]"]) -> None:
        if run_rec is None or sub_q is None:
            return
        with self._lock:
            subs = run_rec.get("_subs")
            if isinstance(subs, list) and sub_q in subs:
                subs.remove(sub_q)

    def stop_task(self, domain: str, scope: str, *, session_id: str = "") -> Dict[str, Any]:
        tkey = f"{domain}:{scope or 'default'}"
        target_sid = str(session_id or "").strip()
        with self._lock:
            r = self._active_runs.get(tkey)
            if r and not target_sid:
                target_sid = str(r.get("session_id") or "")
        if not target_sid:
            return {"ok": False, "error_code": "E_NO_ACTIVE_RUN", "message": f"任务 {tkey} 当前未在运行"}
        res = self.harness.interrupt_session(target_sid) if self.harness is not None else {"ok": False}
        return {"ok": bool(res.get("ok")), "task_key": tkey, "session_id": target_sid, "detail": res}

    def _ensure_session_for_task(self, domain: str, scope: str, *, force_new: bool = False, title: str = "") -> str:
        if self.harness is None:
            return ""
        cfg = self.get_task_config(domain, scope)
        bound_sid = str(cfg.get("primary_session_id") or "").strip()
        if not force_new and bound_sid:
            with self.harness._lock:
                if bound_sid in getattr(self.harness, "_sessions", {}):
                    return bound_sid
        settings = (self.harness.get_settings().get("settings") or {}) if hasattr(self.harness, "get_settings") else {}
        eng = str(settings.get("selected_engine") or "").strip().lower()
        if not eng or eng == "external":
            eng = "local-gateway"
        kw: Dict[str, Any] = {
            "engine": eng,
            "domain": domain,
            "scope": scope,
            "project": (scope if scope not in ("default", "0000-default") else ""),
        }
        if force_new:
            kw["force_new"] = True
        if title:
            kw["title"] = title[:120]
        try:
            res = self.harness.create_session(**kw)
        except TypeError:
            # Compatibility with minimal test stubs that don't accept force_new/title
            res = self.harness.create_session(engine=eng, domain=domain, scope=scope, project=kw["project"])
        sess = res.get("session") if isinstance(res, Mapping) else None
        sid = str((sess or {}).get("session_id") or "")
        if sid and not force_new:
            self.bind_primary_session(domain, scope, sid)
        return sid

    def _run_ticket_cmd(self, argv: List[str]) -> Tuple[int, Dict[str, Any]]:
        if self.ticket_runner is None:
            return 0, {"ok": True, "skipped": "no_ticket_runner"}
        try:
            return self.ticket_runner(argv)
        except Exception as exc:  # noqa: BLE001
            return 2, {"ok": False, "error_code": "E_TICKET_RUNNER_FAILED", "message": str(exc)[:240]}

    def _claim_handoff_ticket(
        self,
        tk: Mapping[str, Any],
        dom: str,
        sc: str,
        sid: str,
        *,
        trace_root: str,
        hop: int,
        max_hops: int,
    ) -> Dict[str, Any]:
        """Claim an authorized DLV/PROC/MSG handoff ticket as `in_progress` (NEVER closing on pickup) and bind downstream session."""
        tid = str(tk.get("id") or "").strip()
        t_scope = str(tk.get("ticket_scope") or "WS-0001").strip() or "WS-0001"
        cat = str(tk.get("category") or "DLV").upper()
        actor = f"AutoRelay-{dom}"
        note = (
            f"\n### 跨舱自动接手锚定（{cat} · {_utc_iso()}）\n\n"
            f"- 状态：`in_progress`（已签收接手并拉起下游对话；**严禁接手即关单**，待下游推进完成后再回填验收回执结单）\n"
            f"- 下游工作舱：`{dom}` / 作用域：`{sc}`\n"
            f"- 下游对话会话：`{sid}`\n"
            f"- 接力链路：`[trace_root:{trace_root}] [hop:{hop}/{max_hops}]`\n"
        )
        rc, pl = self._run_ticket_cmd([
            "ticket", "put", "--scope", t_scope, "--id", tid,
            "--actor", actor,
            "--set", "status=in_progress",
            "--set", f"picked_by={actor}",
            "--append-body", note,
        ])
        rec = {
            "ticket_id": tid,
            "ticket_scope": t_scope,
            "category": cat,
            "title": str(tk.get("title") or "")[:120],
            "downstream_domain": dom,
            "downstream_scope": sc,
            "session_id": sid,
            "trace_root": trace_root,
            "hop": hop,
            "status": "in_progress",
            "claimed_at": _utc_iso(),
            "updated_at": _utc_iso(),
            "claim_synced": bool(rc == 0 and pl.get("ok", True)),
        }
        tkey = f"{dom}:{sc}"
        with self._lock:
            cfg_live = self._configs.get(tkey)
            if cfg_live is not None:
                ah = dict((cfg_live.get("ticket_trigger") or {}).get("active_handoffs") or {})
                ah[tid] = rec
                if len(ah) > 50:
                    for old_k in sorted(ah.keys())[:-50]:
                        ah.pop(old_k, None)
                cfg_live["ticket_trigger"]["active_handoffs"] = ah
        self._save_config()
        if self.event_hub is not None:
            self.event_hub.publish("task.handoff_claimed", rec)
        return rec

    def _record_handoff_turn_outcome(
        self,
        tkey: str,
        tid: str,
        t_scope: str,
        dom: str,
        sc: str,
        sid: str,
        act_mode: str,
        snap: Mapping[str, Any],
    ) -> None:
        """Write non-destructive progress, review, or failure receipt back to the bound DLV/PROC/MSG ticket."""
        st = str(snap.get("status") or "")
        turn_id = str(snap.get("turn_id") or "")
        err = str(snap.get("error") or "")[:240]
        actor = f"AutoRelay-{dom}"
        next_tk_status = ""
        if st in ("error", "watchdog_halted"):
            handoff_st = "attention"
            note = (
                f"\n### 下游推进异常提醒（{_utc_iso()}）\n\n"
                f"- 下游会话：`{sid}` · 轮次：`{turn_id or 'N/A'}` · 状态：`{st}`\n"
                f"- 异常摘要：{err or '下游执行中断，工单保持 in_progress 等待恢复或人工介入'}\n"
            )
        elif act_mode == "reply" and st == "done":
            handoff_st = "in_review"
            next_tk_status = "in_review"
            note = (
                f"\n### 下游研判回执（{_utc_iso()}）\n\n"
                f"- 下游工作舱：`{dom}/{sc}` · 会话：`{sid}` · 轮次：`{turn_id or 'N/A'}`\n"
                f"- 状态：已提交 `in_review` 待审阅。\n"
            )
        else:
            handoff_st = "in_progress"
            note = (
                f"\n### 下游阶段推进心跳（{_utc_iso()}）\n\n"
                f"- 下游工作舱：`{dom}/{sc}` · 会话：`{sid}` · 轮次：`{turn_id or 'N/A'}`（本轮状态：`{st}`）\n"
                f"- 说明：工单保持 `in_progress`，待下游目标工作舱终门交付并通过验收后再正式结单。\n"
            )
        cmd = ["ticket", "put", "--scope", t_scope, "--id", tid, "--actor", actor, "--append-body", note]
        if next_tk_status:
            cmd.extend(["--set", f"status={next_tk_status}"])
        self._run_ticket_cmd(cmd)
        with self._lock:
            cfg_live = self._configs.get(tkey)
            if cfg_live is not None:
                ah = dict((cfg_live.get("ticket_trigger") or {}).get("active_handoffs") or {})
                cur = dict(ah.get(tid) or {"ticket_id": tid, "ticket_scope": t_scope, "session_id": sid})
                cur["status"] = handoff_st
                cur["last_turn_id"] = turn_id
                cur["last_run_status"] = st
                cur["last_error"] = err
                cur["updated_at"] = _utc_iso()
                ah[tid] = cur
                cfg_live["ticket_trigger"]["active_handoffs"] = ah
        self._save_config()
        if self.event_hub is not None:
            self.event_hub.publish("task.handoff_updated", {"task_key": tkey, "ticket_id": tid, "status": handoff_st, "session_id": sid, "turn_id": turn_id})

    def trigger_task_now(
        self,
        domain: str,
        scope: str,
        *,
        prompt: str = "",
        trigger_source: str = "manual",
        trigger_ref: str = "",
        force_new_session: bool = False,
        session_title: str = "",
        on_session_ready: Optional[Callable[[str], None]] = None,
        on_finish_extra: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        dom = str(domain or "").strip()
        sc = str(scope or "default").strip() or "default"
        tkey = f"{dom}:{sc}"
        placeholder: Dict[str, Any] = {"status": "starting", "session_id": "", "task_key": tkey}
        with self._lock:
            if tkey in self._active_runs:
                return {"ok": True, "already_running": True, "task_key": tkey, "session_id": self._active_runs[tkey].get("session_id", "")}
            self._active_runs[tkey] = placeholder
        try:
            cfg = self.get_task_config(dom, sc)
            if cfg.get("lifecycle") == "archived" and trigger_source != "manual":
                with self._lock:
                    if self._active_runs.get(tkey) is placeholder:
                        self._active_runs.pop(tkey, None)
                return {"ok": False, "error_code": "E_TASK_ARCHIVED", "message": "已归档任务不响应后台自动触发"}
            eff_prompt = str(prompt or (cfg.get("schedule") or {}).get("prompt") or "").strip()
            if not eff_prompt:
                eff_prompt = f"请巡检并推进任务 {dom}/{sc} 当前待处理事项，汇报最新状态与下一步建议。"
            sid = self._ensure_session_for_task(dom, sc, force_new=force_new_session, title=session_title)
            if not sid:
                with self._lock:
                    if self._active_runs.get(tkey) is placeholder:
                        self._active_runs.pop(tkey, None)
                return {"ok": False, "error_code": "E_SESSION_BIND_FAILED", "message": "无法为该任务绑定副驾会话"}
            if on_session_ready is not None:
                try:
                    on_session_ready(sid)
                except Exception:  # noqa: BLE001
                    pass
        except Exception:
            with self._lock:
                if self._active_runs.get(tkey) is placeholder:
                    self._active_runs.pop(tkey, None)
            raise

        def _on_done(snap: Dict[str, Any]) -> None:
            if on_finish_extra is not None:
                try:
                    on_finish_extra(snap)
                except Exception:  # noqa: BLE001
                    pass
            if trigger_source != "schedule":
                return
            with self._lock:
                rec = self._configs.setdefault(tkey, default_task_config(dom, sc))
                sch = rec["schedule"]
                st = str(snap.get("status") or "")
                sch["last_status"] = st
                sch["last_error"] = str(snap.get("error") or "")[:200]
                if st == "done":
                    sch["consecutive_failures"] = 0
                else:
                    sch["consecutive_failures"] = int(sch.get("consecutive_failures") or 0) + 1
                    lim_f = int(sch.get("auto_pause_failures") or 3)
                    if sch["consecutive_failures"] >= lim_f:
                        rec["lifecycle"] = "paused"
                        sch["next_run_at"] = ""
                        sch["last_error"] = f"连续失败 {sch['consecutive_failures']} 次已自动熔断暂停：{sch['last_error']}"
            self._save_config()

        run_rec, _ = self.start_background_turn(
            sid,
            eff_prompt,
            domain=dom,
            scope=sc,
            trigger_source=trigger_source,
            trigger_ref=trigger_ref,
            preserve_primary_session=bool(force_new_session),
            on_finish=_on_done,
        )
        return {"ok": run_rec is not None, "task_key": tkey, "session_id": sid, "run_id": (run_rec or {}).get("run_id", "")}

    def _scan_archived_disk_tasks(self, known_keys: Set[str]) -> Dict[str, Dict[str, Any]]:
        """Discover disk task directories that were archived/hidden so their titles & metadata remain inspectable."""
        found: Dict[str, Dict[str, Any]] = {}
        if not self.data_root.is_dir() or _is_link(self.data_root):
            return found
        for ch in sorted(self.data_root.iterdir()):
            if not ch.is_dir() or _is_link(ch) or not ch.name.endswith("-data"):
                continue
            dom = ch.name[:-5]
            for sc_dir in sorted(ch.iterdir()):
                if not sc_dir.is_dir() or _is_link(sc_dir) or sc_dir.name.startswith((".", "_")):
                    continue
                if dom in ("GewuResearch", "GewuAtlas") and sc_dir.name in _LEGACY_ATLAS_SKIP:
                    continue
                tkey = f"{dom}:{sc_dir.name}"
                if tkey in known_keys:
                    continue
                try:
                    mtime = sc_dir.stat().st_mtime
                except OSError:
                    mtime = 0.0
                found[tkey] = {
                    "domain": dom,
                    "scope": sc_dir.name,
                    "title": _read_manifest_title_fast(sc_dir, sc_dir.name),
                    "badge": dom,
                    "mtime": mtime,
                }
        return found

    def get_task_counts(self) -> Dict[str, int]:
        """Lightweight O(N) task count summary for daemon heartbeat (zero deep-copies, zero disk walks)."""
        with self._lock:
            cfgs = list(self._configs.values())
            active_keys = set(self._active_runs.keys())
            recent = dict(self._recent_runs)
        live = [c for c in cfgs if str(c.get("lifecycle") or "active") != "archived"]
        archived_cnt = len(cfgs) - len(live)
        active_cnt = sum(1 for c in live if str(c.get("lifecycle") or "active") == "active")
        standing_cnt = sum(1 for c in live if str(c.get("task_mode") or "oneshot") == "standing")
        sched_cnt = sum(1 for c in live if (c.get("schedule") or {}).get("enabled") and str(c.get("lifecycle") or "active") == "active")
        ticket_cnt = sum(1 for c in live if (c.get("ticket_trigger") or {}).get("enabled") and str(c.get("lifecycle") or "active") == "active")
        completed_cnt = sum(1 for c in live if str(c.get("lifecycle") or "") == "completed")
        paused_cnt = sum(1 for c in live if str(c.get("lifecycle") or "") == "paused")
        attention_cnt = sum(
            1 for c in live
            if str((recent.get(f"{c.get('domain')}:{c.get('scope')}") or {}).get("run_state") or "") == "attention"
        )
        return {
            "total": len(live),
            "all_with_archived": len(cfgs),
            "active": active_cnt,
            "running": len(active_keys),
            "standing": standing_cnt,
            "scheduled": sched_cnt,
            "ticket_listening": ticket_cnt,
            "completed": completed_cnt,
            "paused": paused_cnt,
            "attention": attention_cnt,
            "archived": archived_cnt,
        }

    def list_task_runs(
        self,
        discovered_tasks: Sequence[Mapping[str, Any]] = (),
        *,
        include_archived: bool = True,
        ephemeral_keys: Sequence[str] = (),
    ) -> Dict[str, Any]:
        """Unified Task Center snapshot with dual-layer state machine (Lifecycle × Run State) & 7-day idle cold-archive."""
        eph_set = set(str(k) for k in ephemeral_keys if k)
        mtimes_map: Dict[str, float] = {}
        disc_by_key: Dict[str, Mapping[str, Any]] = {}
        for dt in discovered_tasks:
            dom = str(dt.get("domain") or "").strip()
            sc = str(dt.get("scope") or "default").strip() or "default"
            if not dom or dt.get("kind") == "peer_mount" or sc == "default":
                continue
            tkey = f"{dom}:{sc}"
            disc_by_key[tkey] = dt
            mt = float(dt.get("latest_mtime") or dt.get("mtime") or 0.0)
            if mt <= 0:
                sc_p = self.data_root / f"{dom}-data" / sc
                try:
                    if sc_p.is_dir() and not _is_link(sc_p):
                        mt = sc_p.stat().st_mtime
                except OSError:
                    mt = 0.0
            if mt > 0:
                mtimes_map[tkey] = mt

        # 1) Auto-sweep 7-day idle oneshot tasks into cold `archived` state
        self.sweep_idle_oneshot_archives(fallback_mtimes=mtimes_map)

        # 2) Auto-mark active oneshot tasks whose terminal domain gates all passed as `completed`
        auto_completed_dirty = False
        now_s = _utc_iso()
        with self._lock:
            for tkey, dt in disc_by_key.items():
                if tkey in self._active_runs or tkey in eph_set:
                    continue
                if bool(dt.get("all_gates_passed")) and int(dt.get("total_files") or 0) > 0:
                    prev = self._configs.get(tkey)
                    cur_lc = str((prev or {}).get("lifecycle") or "active")
                    cur_mode = str((prev or {}).get("task_mode") or "oneshot")
                    if cur_mode == "oneshot" and cur_lc == "active":
                        dom, sc = tkey.split(":", 1)
                        self._configs[tkey] = _sanitize_task_config(
                            dom,
                            sc,
                            {"lifecycle": "completed", "completed_at": now_s, "title": str(dt.get("title") or "")},
                            prev=prev,
                        )
                        auto_completed_dirty = True
        if auto_completed_dirty:
            self._save_config()

        sessions_by_task: Dict[str, str] = {}
        if self.harness is not None:
            with self.harness._lock:
                sessions_by_task = dict(getattr(self.harness, "_active_by_task", {}) or {})
                for s_rec in (getattr(self.harness, "_sessions", {}) or {}).values():
                    tk_s = f"{s_rec.get('domain')}:{s_rec.get('scope') or 'default'}"
                    sessions_by_task.setdefault(tk_s, str(s_rec.get("session_id") or ""))

        with self._lock:
            cfgs = {k: json.loads(json.dumps(v)) for k, v in self._configs.items()}
            act_map = {k: {fk: fv for fk, fv in v.items() if not fk.startswith("_")} for k, v in self._active_runs.items()}
            rec_map = {k: dict(v) for k, v in self._recent_runs.items()}

        hidden_raw = self._load_hidden_tasks_raw()
        disk_extra = self._scan_archived_disk_tasks(set(disc_by_key.keys())) if include_archived else {}

        items: List[Dict[str, Any]] = []
        seen: Set[str] = set()

        def _build_item(dom: str, sc: str, meta: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
            tkey = f"{dom}:{sc}"
            if tkey in eph_set and int(meta.get("total_files") or 0) == 0 and tkey not in act_map:
                # Untouched ephemeral draft task — hide from Task Center until first message/file
                return None
            cfg = cfgs.get(tkey) or default_task_config(dom, sc)
            if tkey in hidden_raw and cfg.get("lifecycle") != "archived":
                cfg["lifecycle"] = "archived"
            lifecycle = str(cfg.get("lifecycle") or "active")
            if lifecycle == "archived" and not include_archived:
                return None
            task_mode = str(cfg.get("task_mode") or "oneshot")
            act = act_map.get(tkey)
            rec = rec_map.get(tkey)
            sid = str(
                (act or {}).get("session_id")
                or cfg.get("primary_session_id")
                or sessions_by_task.get(tkey)
                or ""
            )

            # Orthogonal Run State
            if act is not None:
                run_state = str(act.get("run_state") or ("running_bg" if cfg.get("allow_background") else "running_fg"))
            elif rec is not None and rec.get("status") in ("error", "watchdog_halted"):
                run_state = "attention"
            else:
                run_state = "idle"

            # Combined display status (backward-compatible: running tasks still report status="running")
            if act is not None:
                status = "running"
            elif lifecycle == "archived":
                status = "archived"
            elif lifecycle == "paused":
                status = "paused"
            elif run_state == "attention":
                status = str(rec["status"]) if rec else "error"
            elif lifecycle == "completed":
                status = "completed"
            elif (cfg.get("schedule") or {}).get("enabled"):
                status = "scheduled"
            elif (cfg.get("ticket_trigger") or {}).get("enabled"):
                status = "listening"
            else:
                status = "idle"

            disp_title = str(meta.get("title") or "").strip()
            if (not disp_title or disp_title == sc) and cfg.get("title"):
                disp_title = str(cfg["title"])
            if not disp_title:
                disp_title = sc

            return {
                "task_key": tkey,
                "domain": dom,
                "scope": sc,
                "title": disp_title,
                "badge": str(meta.get("badge") or dom),
                "task_mode": task_mode,
                "lifecycle": lifecycle,
                "run_state": run_state,
                "status": status,
                "is_running": (act is not None),
                "session_id": sid,
                "all_gates_passed": bool(meta.get("all_gates_passed")),
                "current_gate": str(meta.get("current_gate") or ""),
                "active_run": act,
                "last_run": rec,
                "config": cfg,
            }

        for tkey, dt in disc_by_key.items():
            dom, sc = tkey.split(":", 1)
            seen.add(tkey)
            built = _build_item(dom, sc, dt)
            if built is not None:
                items.append(built)

        for tkey, dmeta in disk_extra.items():
            if tkey in seen:
                continue
            dom, sc = tkey.split(":", 1)
            seen.add(tkey)
            built = _build_item(dom, sc, dmeta)
            if built is not None:
                items.append(built)

        for tkey in sorted(set(cfgs.keys()) | set(act_map.keys()) | set(rec_map.keys())):
            if tkey in seen or ":" not in tkey:
                continue
            dom, sc = tkey.split(":", 1)
            if sc == "default" and tkey not in act_map and not (cfgs.get(tkey) or {}).get("schedule", {}).get("enabled") and not (cfgs.get(tkey) or {}).get("ticket_trigger", {}).get("enabled"):
                continue
            # Skip deleted task folders unless currently running or explicitly standing-configured
            sc_dir_chk = self.data_root / f"{dom}-data" / sc
            if sc != "default" and not sc_dir_chk.is_dir() and tkey not in act_map:
                cfg_c = cfgs.get(tkey) or {}
                if not (cfg_c.get("schedule") or {}).get("enabled") and not (cfg_c.get("ticket_trigger") or {}).get("enabled"):
                    continue
            seen.add(tkey)
            built = _build_item(dom, sc, {"title": str((cfgs.get(tkey) or {}).get("title") or sc), "badge": dom})
            if built is not None:
                items.append(built)

        ord_rank = {
            "running": 0,
            "watchdog_halted": 1,
            "error": 2,
            "scheduled": 3,
            "listening": 4,
            "idle": 5,
            "completed": 6,
            "paused": 7,
            "archived": 8,
        }
        items.sort(key=lambda x: (
            1 if x["lifecycle"] == "archived" else 0,
            ord_rank.get(x["status"], 9),
            str((x["config"].get("last_activity_at") or x["config"].get("created_at") or "")) == "",
            x["domain"],
            x["scope"],
        ))

        live_items = [x for x in items if x["lifecycle"] != "archived"]
        archived_items = [x for x in items if x["lifecycle"] == "archived"]
        running_cnt = sum(1 for x in live_items if x["is_running"])
        sched_cnt = sum(1 for x in live_items if (x["config"].get("schedule") or {}).get("enabled") and x["lifecycle"] == "active")
        ticket_cnt = sum(1 for x in live_items if (x["config"].get("ticket_trigger") or {}).get("enabled") and x["lifecycle"] == "active")
        standing_cnt = sum(1 for x in live_items if x["task_mode"] == "standing")
        completed_cnt = sum(1 for x in live_items if x["lifecycle"] == "completed")
        paused_cnt = sum(1 for x in live_items if x["lifecycle"] == "paused")
        attention_cnt = sum(1 for x in live_items if x["run_state"] == "attention")

        return {
            "schema": TASK_AUTOMATION_SCHEMA,
            "ok": True,
            "counts": {
                "total": len(live_items),
                "all_with_archived": len(items),
                "active": sum(1 for x in live_items if x["lifecycle"] == "active"),
                "running": running_cnt,
                "standing": standing_cnt,
                "scheduled": sched_cnt,
                "ticket_listening": ticket_cnt,
                "completed": completed_cnt,
                "paused": paused_cnt,
                "attention": attention_cnt,
                "archived": len(archived_items),
            },
            "tasks": items,
        }

    # --- Periodic Scheduler + Bounded Cross-Domain Ticket Relay ---

    def run_scheduler_tick(self, now_dt: Optional[datetime] = None) -> Dict[str, Any]:
        """Single deterministic tick for periodic schedules, bounded ticket relay & 7-day idle cold-archive."""
        now_utc = (now_dt or _utc_now()).astimezone(timezone.utc)
        now_local = now_utc.astimezone()
        today_str = now_utc.strftime("%Y-%m-%d")
        cur_min = now_utc.strftime("%Y-%m-%dT%H:%M")
        fired_sched: List[str] = []

        auto_archived = self.sweep_idle_oneshot_archives(now_dt=now_utc)

        with self._lock:
            snap_keys = list(self._configs.keys())

        for tkey in snap_keys:
            due = False
            dom, sc, prompt_s = "", "", ""
            with self._lock:
                rec = self._configs.get(tkey)
                if not rec or rec.get("lifecycle") != "active":
                    continue
                sch = rec.get("schedule") or {}
                if not sch.get("enabled") or tkey in self._active_runs:
                    continue
                if sch.get("last_run_minute") == cur_min:
                    continue
                if sch.get("last_run_day") != today_str:
                    sch["last_run_day"] = today_str
                    sch["runs_today"] = 0
                if int(sch.get("runs_today") or 0) >= int(sch.get("max_runs_per_day") or 12):
                    continue
                mode = str(sch.get("mode") or "interval")
                if mode == "cron":
                    due = cron_matches(str(sch.get("cron_expr") or ""), now_local)
                else:
                    iv_m = max(5, int(sch.get("interval_min") or 60))
                    last_dt = _parse_iso(str(sch.get("last_run_at") or ""))
                    due = (last_dt is None) or ((now_utc - last_dt).total_seconds() >= iv_m * 60)
                if due:
                    sch["last_run_at"] = _utc_iso(now_utc)
                    sch["last_run_minute"] = cur_min
                    sch["runs_today"] = int(sch.get("runs_today") or 0) + 1
                    sch["next_run_at"] = (
                        compute_next_cron_iso(str(sch.get("cron_expr") or ""), now_local)
                        if mode == "cron"
                        else _utc_iso(now_utc + timedelta(minutes=max(5, int(sch.get("interval_min") or 60))))
                    )
                    dom, sc, prompt_s = str(rec["domain"]), str(rec["scope"]), str(sch.get("prompt") or "")
            if due:
                res = self.trigger_task_now(dom, sc, prompt=prompt_s, trigger_source="schedule", trigger_ref=cur_min)
                if res.get("ok") and not res.get("already_running"):
                    fired_sched.append(tkey)
                else:
                    # Roll back consumed quota if launch failed or was already running
                    with self._lock:
                        rec_rb = self._configs.get(tkey)
                        if rec_rb is not None:
                            rec_rb["schedule"]["runs_today"] = max(0, int(rec_rb["schedule"].get("runs_today") or 1) - 1)
                self._save_config()

        relay_res = self.poll_ticket_triggers()
        return {"ok": True, "fired_schedules": fired_sched, "ticket_relay": relay_res, "auto_archived": auto_archived}

    def _scan_local_active_tickets(self) -> List[Dict[str, Any]]:
        """Read-only fast scan of active PROC/DLV/MSG tickets in GewuTicket-data (SYS strictly excluded)."""
        troot = self.data_root / "GewuTicket-data"
        if not troot.is_dir() or _is_link(troot):
            return []
        tickets: List[Dict[str, Any]] = []
        for sc_dir in sorted(troot.iterdir()):
            if not sc_dir.is_dir() or _is_link(sc_dir) or sc_dir.name.startswith((".", "_")):
                continue
            for cat in ("PROC", "DLV", "MSG"):
                act_dir = sc_dir / cat / "active"
                if not act_dir.is_dir() or _is_link(act_dir):
                    continue
                for fp in sorted(act_dir.glob("*.md")):
                    if not fp.is_file() or _is_link(fp):
                        continue
                    try:
                        raw = fp.read_text("utf-8-sig", errors="replace")
                    except OSError:
                        continue
                    meta, body = _parse_frontmatter_flat(raw)
                    tid = str(meta.get("id") or "").strip()
                    st = str(meta.get("status") or "").strip().lower()
                    if not tid or st in ("done", "cancelled", "archived", "offline", "retired", "frozen", "in_review"):
                        continue
                    tickets.append({
                        "id": tid,
                        "category": str(meta.get("category") or cat).upper(),
                        "ticket_scope": sc_dir.name,
                        "status": st,
                        "title": str(meta.get("title") or ""),
                        "created_by": str(meta.get("created_by") or ""),
                        "updated_by": str(meta.get("updated_by") or ""),
                        "picked_by": str(meta.get("picked_by") or ""),
                        "to_agent": str(meta.get("to_agent") or ""),
                        "pre_review_status": str(meta.get("pre_review_status") or ""),
                        "source_domain": str(meta.get("source_domain") or ""),
                        "trace_root": str(meta.get("trace_root") or ""),
                        "hop_count": meta.get("hop_count"),
                        "body": body[:2000],
                    })
        return tickets

    def _match_ticket_to_task(self, tk: Mapping[str, Any], dom: str, sc: str) -> bool:
        to_a = str(tk.get("to_agent") or "").strip()
        if not to_a:
            return False
        to_l = to_a.casefold()
        dom_l, sc_l = dom.casefold(), sc.casefold()
        exact_targets = {
            f"task:{dom_l}/{sc_l}",
            f"task:{dom_l}:{sc_l}",
            f"{dom_l}/{sc_l}",
            f"{dom_l}:{sc_l}",
            f"domain:{dom_l}",
            dom_l,
        }
        if to_l in exact_targets:
            return True
        if sc_l not in ("default", "0000-default") and re.search(rf"(?:^|[/:\s,]){re.escape(sc_l)}(?:$|[/:\s,])", to_l):
            return True
        return False

    def poll_ticket_triggers(self) -> Dict[str, Any]:
        """Evaluate active local GewuTicket PROC/DLV/MSG tickets against `active` tasks with `ticket_trigger.enabled`."""
        with self._lock:
            listeners = [
                (k, json.loads(json.dumps(v)))
                for k, v in self._configs.items()
                if v.get("lifecycle") == "active" and (v.get("ticket_trigger") or {}).get("enabled")
            ]
        if not listeners:
            return {"triggered": [], "blocked": []}

        tickets = self._scan_local_active_tickets()
        triggered: List[Dict[str, str]] = []
        blocked: List[Dict[str, str]] = []
        dirty = False

        for tkey, cfg in listeners:
            dom, sc = str(cfg["domain"]), str(cfg["scope"])
            tt = cfg["ticket_trigger"]
            allowed_types = {str(x).upper() for x in (tt.get("allowed_types") or [])} & ALLOWED_AUTO_TICKET_TYPES
            src_mode = str(tt.get("source_mode") or "human_only")
            allowed_srcs = {str(x).casefold() for x in (tt.get("allowed_source_domains") or [])}
            max_hops = max(1, min(2, int(tt.get("max_hops") or 1)))
            act_mode = str(tt.get("action_mode") or "reply")
            sess_mode = str(tt.get("session_mode") or "reuse")
            handled = set(str(x) for x in (tt.get("handled_ticket_ids") or []))

            for tk in tickets:
                tid = tk["id"]
                cat = tk["category"]
                if tid in handled or cat == "SYS" or cat not in allowed_types:
                    continue
                if not self._match_ticket_to_task(tk, dom, sc):
                    continue

                cby = str(tk.get("created_by") or "").strip()
                uby = str(tk.get("updated_by") or "").strip().lower()
                pby = str(tk.get("picked_by") or "").strip()
                cby_authentic_human = (cby.lower() in ("user", "human")) and (not uby or uby in ("user", "human", "admin", "superadmin") or bool(pby))
                is_human = cby_authentic_human or (str(tk.get("pre_review_status") or "").lower() == "approved")
                src_dom = str(tk.get("source_domain") or "").strip()
                if not src_dom:
                    m_sd = _SRC_DOM_TAG_RE.search(tk["body"]) or _VOL_DOM_RE.search(tk["body"])
                    if m_sd:
                        src_dom = m_sd.group(1)
                raw_hop = tk.get("hop_count")
                if isinstance(raw_hop, int):
                    hop = raw_hop
                else:
                    m_hp = _HOP_TAG_RE.search(tk["body"])
                    hop = int(m_hp.group(1)) if m_hp else (0 if is_human else 1)
                m_tr = _TRACE_TAG_RE.search(tk["body"])
                trace_root = str(tk.get("trace_root") or (m_tr.group(1) if m_tr else f"tkt:{tid}"))

                if src_mode == "human_only":
                    if not is_human:
                        blocked.append({"task_key": tkey, "ticket_id": tid, "reason": "E_HUMAN_ONLY_TICKET_TRIGGER"})
                        continue
                else:
                    if not is_human and (not src_dom or src_dom.casefold() not in allowed_srcs or src_dom.casefold() == dom.casefold()):
                        blocked.append({"task_key": tkey, "ticket_id": tid, "reason": "E_SOURCE_DOMAIN_NOT_ALLOWED"})
                        continue

                if hop > max_hops and not is_human:
                    blocked.append({"task_key": tkey, "ticket_id": tid, "reason": f"E_MAX_HOPS_EXCEEDED({hop}>{max_hops})"})
                    continue
                relay_key = f"{trace_root}->{tkey}"
                with self._lock:
                    if relay_key in self._visited_relays:
                        blocked.append({"task_key": tkey, "ticket_id": tid, "reason": "E_RELAY_LOOP_BLOCKED"})
                        continue
                    if tkey in self._active_runs:
                        continue
                    rec_live = self._configs.get(tkey)
                    if rec_live is None or rec_live.get("lifecycle") != "active":
                        continue
                    h_list = list((rec_live["ticket_trigger"].get("handled_ticket_ids") or []))
                    if tid in h_list:
                        continue
                    h_list.append(tid)
                    rec_live["ticket_trigger"]["handled_ticket_ids"] = h_list[-200:]
                    rec_live["ticket_trigger"]["last_ticket_id"] = tid
                    rec_live["ticket_trigger"]["last_triggered_at"] = _utc_iso()
                    self._visited_relays.append(relay_key)
                    self._visited_relays = self._visited_relays[-500:]
                    dirty = True

                next_hop = hop + 1
                t_scope = str(tk.get("ticket_scope") or "WS-0001")
                use_fresh = (sess_mode == "fresh_per_ticket")
                mode_hint = (
                    "仅研判分析并拟定回复建议，不直接修改核心卡片；结果请写入工单回复并置为 in_review 待人类审阅。"
                    if act_mode == "reply"
                    else (
                        f"按本工作舱规则接单推进任务（本工单已置为 in_progress 并绑定本会话，**严禁在未交付验收前提前 close/done 工单**；"
                        f"只读引用上游交付物，本舱所有产出仅写入 {dom}-data/{sc}/；若发现上游输入有缺口请置为 returned 退回补料；"
                        f"若需继续派发下游工单请标注 [trace_root:{trace_root}] [hop:{next_hop}] [source_domain:{dom}]；严禁自动批准 SYS 或终门签批）。"
                    )
                )
                prompt_tk = (
                    f"[跨舱工单自动交接 · {cat} {tid}] 标题：{tk['title']}\n"
                    f"工单作用域：{t_scope} · 发起方：{cby or 'unknown'}（来源域：{src_dom or '人类/工作区'}，接力跳数：{hop}/{max_hops}）\n"
                    f"执行模式：{act_mode}（{mode_hint}）\n\n"
                    f"工单摘要与交付要求：\n{tk['body'][:1400]}"
                )
                cb_holder: Dict[str, str] = {"sid": ""}

                def _on_tk_finish(
                    snap: Dict[str, Any],
                    _tk_key: str = tkey,
                    _tid: str = tid,
                    _tsc: str = t_scope,
                    _dom: str = dom,
                    _sc: str = sc,
                    _am: str = act_mode,
                    _holder: Dict[str, str] = cb_holder,
                ) -> None:
                    self._record_handoff_turn_outcome(_tk_key, _tid, _tsc, _dom, _sc, str(snap.get("session_id") or _holder.get("sid") or ""), _am, snap)

                def _on_tk_ready(
                    sid_r: str,
                    _tk: Mapping[str, Any] = tk,
                    _dom: str = dom,
                    _sc: str = sc,
                    _tr: str = trace_root,
                    _hp: int = hop,
                    _mh: int = max_hops,
                    _holder: Dict[str, str] = cb_holder,
                ) -> None:
                    _holder["sid"] = sid_r
                    self._claim_handoff_ticket(_tk, _dom, _sc, sid_r, trace_root=_tr, hop=_hp, max_hops=_mh)

                res_t = self.trigger_task_now(
                    dom,
                    sc,
                    prompt=prompt_tk,
                    trigger_source="ticket",
                    trigger_ref=tid,
                    force_new_session=use_fresh,
                    session_title=(f"[{cat} {tid}] {tk['title']}" if use_fresh else ""),
                    on_session_ready=_on_tk_ready,
                    on_finish_extra=_on_tk_finish,
                )
                if res_t.get("ok") and not res_t.get("already_running"):
                    sid_out = str(res_t.get("session_id") or "")
                    triggered.append({"task_key": tkey, "ticket_id": tid, "run_id": str(res_t.get("run_id") or ""), "session_id": sid_out, "ticket_status": "in_progress"})
                else:
                    # Roll back handled_ticket_ids & visited_relays so failed/busy launches are retried on next tick
                    with self._lock:
                        rec_rb = self._configs.get(tkey)
                        if rec_rb is not None:
                            hl = list(rec_rb["ticket_trigger"].get("handled_ticket_ids") or [])
                            if tid in hl:
                                hl.remove(tid)
                                rec_rb["ticket_trigger"]["handled_ticket_ids"] = hl
                        if relay_key in self._visited_relays:
                            self._visited_relays.remove(relay_key)

        if dirty:
            self._save_config()
        return {"triggered": triggered, "blocked": blocked}

    def _start_scheduler(self) -> None:
        def _loop() -> None:
            while not self._stop_evt.wait(timeout=self.tick_sec):
                try:
                    self.run_scheduler_tick()
                except Exception:  # noqa: BLE001
                    pass

        self._sched_thread = threading.Thread(target=_loop, daemon=True, name="gewu-task-scheduler")
        self._sched_thread.start()
