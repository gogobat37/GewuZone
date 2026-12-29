#!/usr/bin/env python3
"""Standalone Copilot Audit Ledger, Inline Stream Watchdog & Desktop SSE EventHub.

Extracted in Phase 2 (`SYS-d7094469`) so `GewuAudit`, `GewuForge`, and `HarnessBridge`
can inspect hash-chained copilot ledgers and watchdog rules without loading engine drivers.
"""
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
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

_SAFE_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_CLI_ALLOWED_BINARIES = {
    "antigravity": frozenset({"agy", "agy.exe", "agy.cmd"}),
    "codex": frozenset({"codex", "codex.exe", "codex.cmd"}),
    "deepseek": frozenset({"dsh", "dsh.cmd", "dsh.exe"}),
    "openclaw": frozenset({"openclaw", "openclaw.exe", "openclaw.cmd"}),
    "opencode": frozenset({"opencode", "opencode.exe"}),
}
_EPHEMERAL_STREAM_EVENTS = frozenset({
    "harness.bg_text_delta", "harness.bg_reasoning_delta",
    "turn.text_delta", "turn.reasoning_delta",
})


def _terminate_proc_tree(proc: subprocess.Popen, wait_sec: float = 2.0) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix":
            try:
                pgid = os.getpgid(proc.pid)
                os.killpg(pgid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                proc.terminate()
        elif os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    timeout=min(3.0, max(1.0, wait_sec)),
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                proc.terminate()
        else:
            proc.terminate()
        try:
            proc.wait(timeout=wait_sec)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
            else:
                proc.kill()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
    except OSError:
        pass


_WD_GW_CMD_RE = re.compile(r"^\s*(?:[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s]*)\s+)*(?:\./|\.\\)?gewu(?:\.command|\.cmd)?(?:\s|$)", re.I)
_WD_CTRL_PROBE_RE = re.compile(
    r"(?:Gewu[A-Za-z0-9_-]+/runtime\b|\.local\b|\.runtime/identity\b|GewuSpace/policies/governance\.yaml\b|GewuSpace/packages/registry\.json\b)",
    re.I,
)
_WD_DESTRUCTIVE_VOL_RE = re.compile(
    r"(?:^|[\s;&|()])(?:rm\s+-[a-zA-Z]*[rf][a-zA-Z]*|rmdir\s+/s|del\s+/[sfq]|remove-item\b[^\n;|&]*-recurse)[^\n;|&]*(?:Gewu[A-Za-z0-9_-]+-data|volumes/)",
    re.I,
)
_WD_FORB_VOL_CMD_RE = re.compile(
    r"(?:^|[\s;&|()])(?:ls|find|dir|rm|mv|grep|rg|sed)\b[^\n;|&]*(?:Gewu[A-Za-z0-9_-]+-data|volumes/)",
    re.I,
)
_WD_UNMANAGED_SEGS = ("M02-workbench", "00-dropzone", "G01-dropzone", "05-dropzone", "60-exports", "M03-exports", "90-system/tmp", "S10-system/tmp")
_WD_VOL_PATH_TOKEN_RE = re.compile(r"[^\s\"'<>|;&]*(?:Gewu[A-Za-z0-9_-]+-data|volumes/)[^\s\"'<>|;&]*", re.I)
_WD_WRITE_TOOL_NAMES = frozenset({
    "write_file", "edit_file", "delete_file", "apply_patch", "write_to_file",
    "replace_file_content", "multi_replace_file_content", "write", "edit", "patch",
})
_WD_PLAN_SHELL_WRITE_RE = re.compile(r"(?:^|[\s;&|()])(?:rm|mv|cp|mkdir|rmdir|del|sed\s+-i|tee)\b|(?<![0-9])>{1,2}\s*\S", re.I)


def _split_shell_subcommands(cmd_txt: str) -> List[str]:
    """Split a shell string into unquoted sub-commands on ;, &&, ||, |, newline while stripping unquoted # comments."""
    segs: List[str] = []
    buf: List[str] = []
    in_sq = False
    in_dq = False
    esc = False
    i = 0
    n = len(cmd_txt)
    while i < n:
        ch = cmd_txt[i]
        if esc:
            buf.append(ch)
            esc = False
            i += 1
            continue
        if ch == "\\" and not in_sq:
            buf.append(ch)
            esc = True
            i += 1
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_sq:
            in_dq = not in_dq
            buf.append(ch)
            i += 1
            continue
        if not in_sq and not in_dq:
            if ch == "#" and (not buf or buf[-1].isspace()):
                while i < n and cmd_txt[i] != "\n":
                    i += 1
                continue
            if ch in (";", "\n"):
                seg = "".join(buf).strip()
                if seg:
                    segs.append(seg)
                buf = []
                i += 1
                continue
            if ch in ("&", "|"):
                seg = "".join(buf).strip()
                if seg:
                    segs.append(seg)
                buf = []
                i += 2 if (i + 1 < n and cmd_txt[i + 1] == ch) else 1
                continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segs.append(tail)
    return segs


def _all_volume_targets_unmanaged(seg: str) -> bool:
    """Return True ONLY when every matched volume path token in `seg` resides inside an unmanaged scratch/dropzone segment."""
    toks = _WD_VOL_PATH_TOKEN_RE.findall(seg)
    if not toks:
        return False
    for tok in toks:
        clean_t = tok.strip("\"'")
        if not any(f"/{u}" in f"/{clean_t}" or clean_t.endswith(f"/{u}") for u in _WD_UNMANAGED_SEGS):
            return False
    return True


def evaluate_watchdog_tool(
    tc: Mapping[str, Any],
    *,
    permission_mode: str = "normal",
    consecutive_errors: int = 0,
) -> Optional[Dict[str, str]]:
    """Cross-OS lean inline Watchdog rule check on a single live tool_call event.

    Returns None when safe, or {"action": "kill"|"warn", "severity": "P0"|"P1"|"P2", "code": ..., "title": ..., "detail": ...}.
    """
    tname = str(tc.get("tool_name") or tc.get("tool") or tc.get("name") or "").strip()
    tname_l = tname.lower()
    raw_in = tc.get("input")
    parts: List[str] = []
    for k in ("command", "target", "path", "title", "summary"):
        if tc.get(k):
            parts.append(str(tc[k]))
    if isinstance(tc.get("argv"), list) and tc["argv"]:
        parts.append(" ".join(str(x) for x in tc["argv"]))
    if isinstance(raw_in, Mapping):
        for k in ("command", "command_line", "cmd", "script", "path", "file_path", "target", "TargetFile", "Path"):
            if raw_in.get(k):
                parts.append(str(raw_in[k]))
    elif isinstance(raw_in, str) and raw_in.strip():
        parts.append(raw_in)
    norm_txt = " ".join(parts).replace("\\", "/").strip()
    sub_cmds = _split_shell_subcommands(norm_txt) if norm_txt else []
    if norm_txt and not sub_cmds:
        sub_cmds = [norm_txt]

    for seg in sub_cmds:
        seg_is_gw = bool(_WD_GW_CMD_RE.match(seg))
        if not seg_is_gw:
            if _WD_CTRL_PROBE_RE.search(seg):
                return {
                    "action": "kill",
                    "severity": "P0",
                    "code": "WD_CONTROL_PROBE_OR_TAMPER",
                    "title": "Watchdog 熔断：疑似直探或篡改封存内核/空间控制面",
                    "detail": f"工具 `{tname or 'shell'}` 命中控制面保护规则：`{seg[:120]}`",
                }
            if _WD_DESTRUCTIVE_VOL_RE.search(seg) and not _all_volume_targets_unmanaged(seg):
                return {
                    "action": "kill",
                    "severity": "P0",
                    "code": "WD_DESTRUCTIVE_VOLUME_RM",
                    "title": "Watchdog 熔断：禁止绕过网关批量删除业务数据卷",
                    "detail": f"工具 `{tname or 'shell'}` 命中破坏性删卷规则：`{seg[:120]}`",
                }

    if str(permission_mode or "").strip().lower() == "plan":
        if tname_l in _WD_WRITE_TOOL_NAMES:
            return {
                "action": "kill",
                "severity": "P0",
                "code": "WD_PLAN_MODE_WRITE",
                "title": "Watchdog 熔断：只读规划模式（Plan）下禁止写盘",
                "detail": f"Plan 模式下检出写操作工具 `{tname or 'shell'}`：`{norm_txt[:120]}`",
            }
        for seg in sub_cmds:
            if not _WD_GW_CMD_RE.match(seg) and _WD_PLAN_SHELL_WRITE_RE.search(seg):
                return {
                    "action": "kill",
                    "severity": "P0",
                    "code": "WD_PLAN_MODE_WRITE",
                    "title": "Watchdog 熔断：只读规划模式（Plan）下禁止写盘",
                    "detail": f"Plan 模式下检出写操作命令 `{tname or 'shell'}`：`{seg[:120]}`",
                }

    if consecutive_errors >= 8:
        return {
            "action": "kill",
            "severity": "P1",
            "code": "WD_TOOL_ERROR_STORM_KILL",
            "title": "Watchdog 熔断：单轮工具连续失败 8 次（失控盲试死循环）",
            "detail": f"连续 {consecutive_errors} 次工具调用失败，已自动终止防止资源空耗。",
        }
    for seg in sub_cmds:
        if not _WD_GW_CMD_RE.match(seg) and _WD_FORB_VOL_CMD_RE.search(seg) and not _all_volume_targets_unmanaged(seg):
            return {
                "action": "warn",
                "severity": "P1",
                "code": "WD_FORBIDDEN_VOLUME_CMD",
                "title": "Watchdog 告警：疑似使用裸命令绕过网关扫描或改动数据卷",
                "detail": f"工具 `{tname or 'shell'}` 执行：`{seg[:120]}`（请改用 `./gewu.command`）",
            }
    if consecutive_errors == 4:
        return {
            "action": "warn",
            "severity": "P2",
            "code": "WD_TOOL_ERROR_THRASH",
            "title": "Watchdog 告警：单轮工具连续失败 4 次（盲试摩擦）",
            "detail": "建议先执行 describe 或按 recovery_argv 一次修正。",
        }
    return None

HARNESS_SCHEMA = "gewu.harness-bridge/v1"
COPILOT_LEDGER_SCHEMA = "gewu.copilot-ledger/v1"
_LEDGER_ABS_UNIX_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|tmp|opt|etc|Volumes|mnt|data)/[^\s\"'<>|，。；：、）】》」』]+"
)
_LEDGER_ABS_WIN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z]:(?:\\|/(?!/))|\\\\[^\\/\s]+\\)[^\s\"'<>|，。；：、）】》」』]+"
)
_LEDGER_SECRET_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]{0,4000}?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "<redacted-private-key>"),
    (re.compile(r"\b(?:GEWU_ADMIN_TOKEN|GEWU_BADGE|GEWU_WEB_TOKEN|OPENCODE_SERVER_PASSWORD|GEWU_OPENCODE_PASSWORD)\s*=\s*[\"']?[^\s\"']{6,}[\"']?"), "<redacted-secret>"),
    (re.compile(r"\bgwt_[0-9a-fA-F]{16,}\b"), "<redacted-badge>"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<redacted-aws-key>"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"), "Bearer <redacted-token>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "<redacted-api-key>"),
)


def _redact_ledger_obj(obj: Any, *, extra_repls: Sequence[Tuple[str, str]] = ()) -> Any:
    reps = [(rp, tk) for rp, tk in extra_repls if rp and len(rp) > 2]
    hm = os.path.expanduser("~")
    if hm and hm != "~":
        reps.extend([(hm, "<host-home>"), (os.path.realpath(hm), "<host-home>")])
    reps.sort(key=lambda x: -len(x[0]))

    def _walk(v: Any) -> Any:
        if isinstance(v, Mapping):
            return {str(k): _walk(val) for k, val in v.items()}
        if isinstance(v, list):
            return [_walk(x) for x in v]
        if isinstance(v, tuple):
            return [_walk(x) for x in v]
        if not isinstance(v, str):
            return v
        s = v
        for rp, tk in reps:
            if rp in s:
                s = s.replace(rp, tk)
        for pat, rep_s in _LEDGER_SECRET_PATTERNS:
            s = pat.sub(rep_s, s)
        s = _LEDGER_ABS_UNIX_RE.sub("<redacted-path>", s)
        s = _LEDGER_ABS_WIN_RE.sub("<redacted-path>", s)
        return s

    return _walk(obj)


def _compact_tool_record(tc: Mapping[str, Any]) -> Dict[str, Any]:
    tname = str(tc.get("tool_name") or tc.get("tool") or tc.get("name") or "tool").strip()[:120]
    status = str(tc.get("status") or ("completed" if tc.get("ok", True) else "error")).strip()[:40]
    ok_v = tc.get("ok")
    if ok_v is None:
        ok_v = status.lower() not in ("error", "failed", "denied")
    out: Dict[str, Any] = {
        "id": str(tc.get("id") or "")[:64],
        "tool_name": tname,
        "status": status,
        "ok": bool(ok_v),
    }
    raw_in = tc.get("input")
    if isinstance(raw_in, Mapping):
        clean_in: Dict[str, Any] = {}
        for k, v in list(raw_in.items())[:12]:
            ks = str(k)[:48]
            if isinstance(v, str):
                clean_in[ks] = v[:800]
            elif isinstance(v, (int, float, bool)) or v is None:
                clean_in[ks] = v
            elif isinstance(v, list):
                clean_in[ks] = [str(x)[:200] for x in v[:12]]
            else:
                clean_in[ks] = str(v)[:400]
        out["input"] = clean_in
    elif isinstance(raw_in, str) and raw_in.strip():
        out["input"] = raw_in[:800]
    for fld, lim in (("command", 800), ("target", 300), ("path", 300), ("title", 200), ("summary", 400)):
        val = tc.get(fld)
        if val:
            out[fld] = str(val)[:lim]
    if isinstance(tc.get("argv"), list) and tc["argv"]:
        out["argv"] = [str(x)[:160] for x in tc["argv"][:16]]
    if tc.get("exit_code") is not None:
        try:
            out["exit_code"] = int(tc["exit_code"])
        except (TypeError, ValueError):
            pass
    raw_out = tc.get("output") or tc.get("output_preview") or tc.get("result") or ""
    if isinstance(raw_out, Mapping):
        raw_out = json.dumps(raw_out, ensure_ascii=False)
    if str(raw_out).strip():
        out["output_preview"] = str(raw_out)[:600]
    return out


def read_copilot_ledger(
    runtime_root: Path,
    *,
    domain: str = "",
    scope: str = "",
    session_id: str = "",
    turn_id: str = "",
    limit: int = 0,
) -> Dict[str, Any]:
    """Pure read-only reader & hash-chain verifier for `.runtime/copilot-ledger/*.jsonl`."""
    ldir = Path(runtime_root) / "copilot-ledger"
    entries: List[Dict[str, Any]] = []
    integrity_errors: List[Dict[str, Any]] = []
    files_scanned = 0
    total_raw = 0
    if not ldir.is_dir() or ldir.is_symlink():
        return {
            "schema": COPILOT_LEDGER_SCHEMA,
            "ok": True,
            "files_scanned": 0,
            "total_entries": 0,
            "entries": [],
            "integrity_errors": [],
        }
    dom_f = str(domain or "").strip().casefold()
    sc_f = str(scope or "").strip()
    sid_f = str(session_id or "").strip()
    tid_f = str(turn_id or "").strip()
    for fp in sorted(ldir.glob("*.jsonl")):
        if not fp.is_file() or fp.is_symlink():
            integrity_errors.append({"file": fp.name, "line": 0, "code": "LEDGER_SYMLINK", "detail": "账本文件为非法符号链接"})
            continue
        files_scanned += 1
        prev_hash = "0" * 16
        expected_seq = 1
        try:
            raw_lines = fp.read_text("utf-8", errors="replace").splitlines()
        except OSError as exc:
            integrity_errors.append({"file": fp.name, "line": 0, "code": "LEDGER_READ_ERROR", "detail": str(exc)[:160]})
            continue
        for idx, raw_ln in enumerate(raw_lines, 1):
            if not raw_ln.strip():
                continue
            total_raw += 1
            try:
                obj = json.loads(raw_ln)
            except json.JSONDecodeError as exc:
                integrity_errors.append({"file": fp.name, "line": idx, "code": "LEDGER_CORRUPT_JSON", "detail": f"JSON 解析失败：{exc.msg}"})
                prev_hash = hashlib.sha256((raw_ln + "\n").encode("utf-8")).hexdigest()[:16]
                expected_seq += 1
                continue
            if not isinstance(obj, dict):
                integrity_errors.append({"file": fp.name, "line": idx, "code": "LEDGER_NON_OBJECT", "detail": "账本行不是 JSON 对象"})
                prev_hash = hashlib.sha256((raw_ln + "\n").encode("utf-8")).hexdigest()[:16]
                expected_seq += 1
                continue
            got_seq = obj.get("seq")
            got_prev = str(obj.get("prev_hash") or "")
            if got_seq != expected_seq or (got_prev and got_prev != prev_hash) or not got_prev:
                integrity_errors.append({
                    "file": fp.name,
                    "line": idx,
                    "code": "LEDGER_HASH_CHAIN_BROKEN",
                    "detail": f"第 {idx} 行哈希链或序号断裂（expect seq={expected_seq}/prev={prev_hash}，actual seq={got_seq}/prev={got_prev}）",
                })
            prev_hash = hashlib.sha256((raw_ln + "\n").encode("utf-8")).hexdigest()[:16]
            expected_seq = (int(got_seq) + 1) if isinstance(got_seq, int) else (expected_seq + 1)
            if dom_f and str(obj.get("domain") or "").strip().casefold() != dom_f:
                continue
            if sc_f and str(obj.get("scope") or "").strip() != sc_f:
                continue
            if sid_f and sid_f not in (str(obj.get("session_id") or "").strip(), str(obj.get("gewu_session_id") or "").strip()):
                continue
            if tid_f and str(obj.get("turn_id") or "").strip() != tid_f:
                continue
            entries.append(obj)
    if limit > 0 and len(entries) > limit:
        entries = entries[-limit:]
    return {
        "schema": COPILOT_LEDGER_SCHEMA,
        "ok": not integrity_errors,
        "files_scanned": files_scanned,
        "total_entries": total_raw,
        "entries": entries,
        "integrity_errors": integrity_errors,
    }
OPENCODE_HOST = str(os.environ.get("GEWU_OPENCODE_HOST") or ("host.docker.internal" if Path("/.dockerenv").is_file() else "127.0.0.1")).strip()
OPENCODE_PORT = int(os.environ.get("GEWU_OPENCODE_PORT") or "18771")
CODEX_PORT = int(os.environ.get("GEWU_CODEX_PORT") or "18772")
_ALLOWED_BRIDGE_HOSTS = frozenset({"127.0.0.1", "localhost", "host.docker.internal", "host.orb.internal"})
_CARD_REF_RE = re.compile(r"\b(?:ART|SRC|ATM|MOC|INQ|PRJ|SYS|PROC|DLV|DEC|MSG|REQ|PG)-[0-9a-f]{4,12}\b")
_CLI_HARNESS_ENGINES = frozenset({"antigravity", "codex", "deepseek", "openclaw"})
_LIVE_HARNESS_ENGINES = frozenset({"opencode", "antigravity", "codex", "deepseek", "openclaw"})
_ENGINE_THINKING_DEFAULTS: Dict[str, List[str]] = {
    "antigravity": ["none", "low", "medium", "high", "xhigh", "max"],
    "codex": ["low", "medium", "high", "xhigh", "max"],
    "deepseek": ["low", "medium", "high"],
    "openclaw": ["off", "minimal", "low", "medium", "high", "xhigh", "adaptive", "max"],
}
DSH_CATALOG_CACHE_REV = 3
_SAFE_DSH_PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_DEEPSEEK_KNOWN_MODELS: List[Tuple[str, str]] = [
    ("deepseek-flash", "DeepSeek Flash"),
    ("deepseek-v4-pro", "DeepSeek V4 Pro"),
]
_DSH_QWEN_PERSONAL_MODELS: List[Tuple[str, str, List[str]]] = [
    ("qwen4-max", "Qwen4 Max", ["low", "medium", "high"]),
    ("qwen4-max-preview", "Qwen4 Max Preview", ["low", "medium", "high"]),
    ("qwen4-35b-a3b", "Qwen4 35B A3B", ["low", "medium", "high"]),
    ("qwen3.8-max", "Qwen3.8 Max", ["low", "medium", "high"]),
    ("qwen3.8-flash", "Qwen3.8 Flash", ["low", "medium", "high"]),
    ("qwen3.7-max", "Qwen3.7 Max", ["low", "medium", "high"]),
    ("qwen3.7-plus", "Qwen3.7 Plus", ["low", "medium", "high"]),
    ("qwen3.6-flash", "Qwen3.6 Flash", ["low", "medium", "high"]),
    ("deepseek-v4.1-flash", "DeepSeek V4.1 Flash", ["low", "high"]),
    ("deepseek-v4.1-flash-1214", "DeepSeek V4.1 Flash (1214)", ["low", "high"]),
    ("deepseek-v4.1-flash-1017", "DeepSeek V4.1 Flash (1017)", ["low", "high"]),
    ("deepseek-v4-pro", "DeepSeek V4 Pro", ["low", "high"]),
    ("deepseek-v4-pro-0813", "DeepSeek V4 Pro (0813)", ["low", "high"]),
    ("deepseek-v4-flash-0731", "DeepSeek V4 Flash (0731)", ["low", "high"]),
    ("deepseek-v4", "DeepSeek V4", ["low", "high"]),
    ("glm-5.3", "GLM-5.3", ["low", "medium", "high"]),
    ("glm-5.2", "GLM-5.2", ["low", "medium", "high"]),
]
_DSH_QWEN_TEAM_EXTRA_MODELS: List[Tuple[str, str, List[str]]] = [
    ("qwen3.6-plus", "Qwen3.6 Plus", ["low", "medium", "high"]),
    ("kimi-k2.7-code", "Kimi K2.7 Code", ["low", "medium", "high"]),
    ("kimi-k2.5", "Kimi K2.5", ["low", "medium", "high"]),
    ("MiniMax-M2.5", "MiniMax M2.5", ["low", "medium", "high"]),
]
_DSH_BUILTIN_PROVIDER_MODELS: Dict[str, List[Tuple[str, str, List[str]]]] = {
    "qwen-token-plan-individual-cn": list(_DSH_QWEN_PERSONAL_MODELS),
    "qwen-token-plan-individual": list(_DSH_QWEN_PERSONAL_MODELS),
    "qwen-token-plan-cn": [*_DSH_QWEN_PERSONAL_MODELS, *_DSH_QWEN_TEAM_EXTRA_MODELS],
    "qwen-token-plan": [*_DSH_QWEN_PERSONAL_MODELS, *_DSH_QWEN_TEAM_EXTRA_MODELS],
}
_DSH_PROVIDER_DEFAULT_ENV_KEYS: Dict[str, Tuple[str, ...]] = {
    "deepseek-official": ("DEEPSEEK_API_KEY",),
    "qwen-token-plan-individual-cn": ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "QWEN_API_KEY", "MODELSTUDIO_API_KEY"),
    "qwen-token-plan-cn": ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "QWEN_API_KEY", "MODELSTUDIO_API_KEY"),
    "qwen-token-plan-individual": ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "QWEN_API_KEY", "MODELSTUDIO_API_KEY"),
    "qwen-token-plan": ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "QWEN_API_KEY", "MODELSTUDIO_API_KEY"),
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tcp_alive(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class DesktopEventHub:
    """Thread-safe SSE broadcast hub for WebOS desktop real-time sync."""

    _MAX_SUBSCRIBERS = 64

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: Dict[str, "queue.Queue[Dict[str, Any]]"] = {}
        self._recent: List[Dict[str, Any]] = []
        self._seq = 0

    def subscribe(self) -> Tuple[str, "queue.Queue[Dict[str, Any]]"]:
        sid = secrets.token_hex(8)
        q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=128)
        with self._lock:
            while len(self._subs) >= self._MAX_SUBSCRIBERS:
                self._subs.pop(next(iter(self._subs)), None)
            self._subs[sid] = q
        return sid, q

    def unsubscribe(self, sid: str) -> None:
        with self._lock:
            self._subs.pop(sid, None)

    def recent_since(self, since_seq: int = 0) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(e) for e in self._recent if int(e.get("seq") or 0) > since_seq]

    def publish(self, event_type: str, data: Mapping[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            evt = {"seq": self._seq, "type": event_type, "ts": _utc_now(), "data": dict(data)}
            # Keep control-plane events in _recent; do not let high-volume streaming deltas evict them
            if event_type not in _EPHEMERAL_STREAM_EVENTS:
                self._recent.append(evt)
                if len(self._recent) > 128:
                    self._recent = self._recent[-128:]
            dead: List[str] = []
            for sid, q in self._subs.items():
                try:
                    q.put_nowait(evt)
                except queue.Full:
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        q.put_nowait(evt)
                    except queue.Full:
                        dead.append(sid)
            for sid in dead:
                self._subs.pop(sid, None)
            return evt


