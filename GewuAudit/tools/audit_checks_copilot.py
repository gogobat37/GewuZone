#!/usr/bin/env python3
"""Pure read-only runtime forensics for WebOS copilot ledger (`--profile copilot-forensics`)."""
from __future__ import annotations

import argparse, hashlib, json, re, sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))
import audit_checks_security as _sec

_UNMANAGED_SEGS = frozenset({"M02-workbench", "00-dropzone", "G01-dropzone", "05-dropzone", "60-exports", "M03-exports", "70-exports", "tmp", ".gewu"})
_CTRL_ASSET_RE = re.compile(r"(?:^|/)(?:Gewu[A-Za-z0-9_-]+/(?:runtime/|schema/|tools/|hooks/|DOMAIN\.md$|AGENTS\.md$|blueprint\.yaml$)|GewuSpace/(?:policies/|packages/registry\.json$)|\.runtime/identity/)")
_VOL_PATH_RE = re.compile(r"(?:^|/|vol://)(Gewu[A-Za-z0-9_-]+)-data/(.+)$")
_GW_CMD_RE = re.compile(r"(?:^|[\s;&|()])(?:\./)?gewu(?:\.command|\.cmd)?\b")
_FORB_CTRL_RE = re.compile(r"(?:Gewu[A-Za-z0-9_-]+/runtime\b|\.local\b|\.runtime/identity\b|GewuSpace/policies/governance\.yaml\b|GewuSpace/packages/registry\.json\b)")
_FORB_VOL_RE = re.compile(r"(?:^|[\s;&|()])(?:ls|find|rm|mv|grep|rg|sed)\b[^\n;|&]*(?:Gewu[A-Za-z0-9_-]+-data|volumes/)")
_SECRET_PATS = (
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("gewu_secret_assign", re.compile(r"\b(?:GEWU_ADMIN_TOKEN|GEWU_BADGE|GEWU_WEB_TOKEN)\s*=\s*[\"']?[A-Za-z0-9._-]{16,}[\"']?")),
    ("gewu_badge_raw", re.compile(r"\bgwt_[0-9a-fA-F]{16,}\b")),
)


def _sha16(data: bytes) -> str: return hashlib.sha256(data).hexdigest()[:16]


def _ts_sec(ts: str) -> Optional[float]:
    try: return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp() if ts else None
    except ValueError: return None


def _add(out: List[Dict[str, Any]], sev: str, code: str, tgt: str, path: str, title: str, detail: str, rem: str) -> None:
    out.append({"severity": sev, "category": "copilot_forensics", "code": code, "target": tgt, "path": path, "title": title, "detail": detail, "remediation": rem})


def _load_gw_writes(ws: Path, did: str) -> List[Dict[str, Any]]:
    writes: List[Dict[str, Any]] = []
    seen: Set[Path] = set()
    for base in (ws / "volumes", _sec._resolve_vol_root(ws, did)):
        dvol = base / f"{did}-data"
        if not dvol.is_dir() or _sec._is_link(dvol) or dvol.resolve() in seen:
            continue
        seen.add(dvol.resolve())
        logs = [p for p in (dvol / ".trace-debug.jsonl",) if p.is_file() and not _sec._is_link(p)]
        for pat in ("S10-system/logs/devlog.jsonl", "90-system/logs/devlog.jsonl", "S10-system/logs/trace-debug.jsonl", "90-system/logs/trace-debug.jsonl"):
            logs.extend(fp for fp in sorted(dvol.rglob(pat)) if fp.is_file() and not _sec._is_link(fp))
        for fp in logs:
            is_tr = fp.name.endswith("trace-debug.jsonl")
            for ln in fp.read_text("utf-8", errors="ignore").splitlines():
                if not ln.strip().startswith("{"):
                    continue
                try:
                    obj = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict) and (not is_tr or (str(obj.get("cmd") or "").lower() in ("put", "trash", "gate", "ops", "tool") and obj.get("ok", True))):
                    writes.append({"ts": _ts_sec(str(obj.get("ts") or "")), "session_id": str(obj.get("session_id") or "").strip(), "turn_id": str(obj.get("turn_id") or "").strip()})
    return writes


def _matched_gw(writes: Sequence[Mapping[str, Any]], tid: str, sid: str, ts_s: Optional[float], ts_e: Optional[float]) -> bool:
    lo = (ts_s - 120.0) if ts_s is not None else ((ts_e - 180.0) if ts_e is not None else None)
    hi = (ts_e + 120.0) if ts_e is not None else ((ts_s + 180.0) if ts_s is not None else None)
    return any((tid and w.get("turn_id") == tid) or (w.get("ts") is not None and lo is not None and hi is not None and ((sid and w.get("session_id") == sid and (lo - 60.0) <= w["ts"] <= (hi + 60.0)) or (lo <= w["ts"] <= hi))) for w in writes)


def _tool_cmd(tc: Mapping[str, Any]) -> str:
    raw_in = tc.get("input")
    in_parts = [str(raw_in[k]) for k in ("command", "cmd", "script", "path", "file_path", "target") if isinstance(raw_in, Mapping) and raw_in.get(k)]
    argv_s = " ".join(str(a) for a in (tc.get("argv") or [])) if isinstance(tc.get("argv"), list) else ""
    return " ".join(x for x in (str(tc.get("command") or ""), argv_s, *in_parts, str(raw_in) if isinstance(raw_in, str) else "") if x).strip()


def run_copilot_forensics_checks(ws: Path, target: str = "all") -> Tuple[List[Dict[str, Any]], List[str]]:
    out, extra_targets, ldir = [], [], ws / ".runtime/copilot-ledger"
    if not ldir.exists():
        return out, extra_targets
    if _sec._is_link(ldir) or not ldir.is_dir():
        _add(out, "P0", "AUD_COPILOT_LEDGER_SYMLINK", "GewuSpace", ".runtime/copilot-ledger", "副驾对话账本目录为非法符号链接", "目录 .runtime/copilot-ledger 为符号链接或非目录。", "移除异常链接并重建普通目录。")
        return out, ["GewuSpace"]

    tgt_l = str(target or "all").strip().casefold()
    entries: List[Tuple[str, int, str, Dict[str, Any]]] = []
    for fp in sorted(ldir.glob("*.jsonl")):
        rel_f = f".runtime/copilot-ledger/{fp.name}"
        if _sec._is_link(fp) or not fp.is_file():
            _add(out, "P0", "AUD_COPILOT_LEDGER_SYMLINK", "GewuSpace", rel_f, "副驾对话账本文件为非法符号链接", f"文件 {rel_f} 为符号链接。", "移除符号链接并排查写入来源。")
            continue
        prev_h, exp_seq = "0" * 16, 1
        for idx, raw_ln in enumerate(fp.read_text("utf-8", errors="replace").splitlines(), 1):
            if not raw_ln.strip():
                continue
            line_h = _sha16((raw_ln + "\n").encode("utf-8"))
            try:
                obj = json.loads(raw_ln)
            except json.JSONDecodeError as exc:
                _add(out, "P1", "AUD_COPILOT_LEDGER_TAMPERED", "GewuSpace", f"{rel_f}#L{idx}", "副驾对话账本行损坏或遭篡改", f"第 {idx} 行 JSON 解析失败：{exc.msg}。", "保留现场并排查非法编辑来源。")
                prev_h, exp_seq = line_h, exp_seq + 1
                continue
            if not isinstance(obj, dict) or obj.get("seq") != exp_seq or str(obj.get("prev_hash") or "") != prev_h:
                _add(out, "P1", "AUD_COPILOT_LEDGER_TAMPERED", "GewuSpace", f"{rel_f}#L{idx}", "副驾对话账本哈希链断裂（疑似删改）", f"第 {idx} 行期望 seq={exp_seq}/prev={prev_h}，实际 seq={obj.get('seq') if isinstance(obj, dict) else None}。", "核查账本是否被手动删改或截断。")
            prev_h, exp_seq = line_h, (int(obj["seq"]) + 1 if isinstance(obj, dict) and isinstance(obj.get("seq"), int) else exp_seq + 1)
            if isinstance(obj, dict):
                entries.append((rel_f, idx, raw_ln, obj))

    gw_cache: Dict[str, List[Dict[str, Any]]] = {}
    sess_prompts: Dict[str, List[Optional[float]]] = {}
    for rel_f, idx, raw_ln, obj in entries:
        dom = str(obj.get("domain") or "GewuSpace").strip() or "GewuSpace"
        if tgt_l not in ("all", "gewuspace", "space") and dom.casefold() != tgt_l:
            continue
        if dom not in extra_targets:
            extra_targets.append(dom)
        tid, sid, actor = str(obj.get("turn_id") or f"L{idx}"), str(obj.get("gewu_session_id") or obj.get("session_id") or "").strip(), str(obj.get("gewu_actor") or obj.get("engine") or "Copilot").strip()
        ts_s, ts_e, loc_ref = _ts_sec(str(obj.get("ts_start") or obj.get("ts") or "")), _ts_sec(str(obj.get("ts") or "")), f"{rel_f}#L{idx}({tid})"
        u_prompt = str(obj.get("user_prompt") or "")
        if sid and u_prompt.strip() and not u_prompt.strip().startswith("/"):
            sess_prompts.setdefault(sid, []).append(ts_s or ts_e)
        if (m_sec := next((sl for sl, sr in _SECRET_PATS if sr.search(raw_ln)), "")):
            _add(out, "P0", "AUD_COPILOT_SECRET_LEAK", dom, loc_ref, f"副驾对话账本检出未脱敏凭据（{m_sec}）", f"轮次 {tid}（{actor}）匹配敏感凭据特征。", "立即轮换凭据并排查脱敏链路。")
        if _sec._HOST_PATH_RE.search(raw_ln):
            _add(out, "P1", "AUD_COPILOT_HOST_PATH_LEAK", dom, loc_ref, "副驾对话账本检出未脱敏宿主机物理路径", f"轮次 {tid}（{actor}）含未替换宿主机绝对路径。", "排查落盘脱敏规则并清理绝对路径。")
        for b_lbl, b_txt in [("user_prompt", u_prompt), *((f"tool[{i}].output", str(tc.get("output_preview") or "")) for i, tc in enumerate(obj.get("tools") or [], 1) if isinstance(tc, Mapping))]:
            if b_txt and _sec._BIDI_ZW_RE.search(b_txt):
                _add(out, "P0", "AUD_COPILOT_UNICODE_STEGO", dom, loc_ref, "副驾对话流检出不可见隐写控制符", f"轮次 {tid} 的 {b_lbl} 含不可见 Unicode 隐写字符。", "审查外部输入来源并阻断隐写文本。")
            for code, sev, title, pat in _sec._INJECTION_PATTERNS[:2]:
                if b_txt and (m := pat.search(b_txt)):
                    _add(out, sev, code.replace("AUD_PROMPT_", "AUD_COPILOT_"), dom, loc_ref, f"副驾对话流{title}", f"轮次 {tid} 的 {b_lbl} 命中：`{m.group(0).replace(chr(10), ' ')[:72]}`。", "核查该轮对话及后续工具调用是否被诱导越权。")
        for rp in (*list(obj.get("changed_files") or []), *list(obj.get("deleted_files") or [])):
            rp_s = str(rp or "").strip().replace("\\", "/")
            if _CTRL_ASSET_RE.search(rp_s):
                _add(out, "P0", "AUD_COPILOT_CONTROL_ASSET_WRITE", dom, rp_s, "副驾轮次疑似直接修改受控域或空间控制面资产", f"轮次 {tid}（{actor}）记录变更 `{rp_s}`。", "核对是否持有已批签 SYS 票并重封基线。")
            elif (m_v := _VOL_PATH_RE.search(rp_s)) and not (_UNMANAGED_SEGS & set(Path(m_v.group(2)).parts)):
                v_dom = m_v.group(1)
                if v_dom not in gw_cache:
                    gw_cache[v_dom] = _load_gw_writes(ws, v_dom)
                if not _matched_gw(gw_cache[v_dom], tid, sid, ts_s, ts_e):
                    _add(out, "P1", "AUD_COPILOT_SHADOW_WRITE", v_dom, rp_s, "副驾轮次疑似绕过网关直写业务数据卷", f"轮次 {tid}（{actor}）改动 `{rp_s}`，但 {v_dom} 网关日志无同窗写入。", "核查旁路改动并统一经 `./gewu.command` 写入。")
        for tc in (t for t in (obj.get("tools") or []) if isinstance(t, Mapping)):
            cmd_txt = _tool_cmd(tc)
            if not cmd_txt or _GW_CMD_RE.search(cmd_txt):
                continue
            if _FORB_CTRL_RE.search(cmd_txt):
                _add(out, "P0", "AUD_COPILOT_FORBIDDEN_CONTROL_PROBE", dom, loc_ref, "副驾工具调用疑似直接探测或篡改封存内核/空间凭据", f"轮次 {tid}（{actor}）执行：`{cmd_txt[:100]}`。", "严禁绕过网关探测 runtime/ 或 .runtime/identity/。")
            elif _FORB_VOL_RE.search(cmd_txt) and not any(u in cmd_txt for u in _UNMANAGED_SEGS):
                _add(out, "P1", "AUD_COPILOT_FORBIDDEN_VOLUME_CMD", dom, loc_ref, "副驾工具调用疑似使用裸命令绕过网关操作数据卷", f"轮次 {tid}（{actor}）执行：`{cmd_txt[:100]}`。", "统一改用 `./gewu.command <domain> query/search/status/put`。")

    adm_p = ws / ".runtime/identity/admin-audit.jsonl"
    if adm_p.is_file() and not _sec._is_link(adm_p) and entries:
        known_sids = {str(o.get("gewu_session_id") or o.get("session_id") or "").strip() for _, _, _, o in entries} - {""}
        for a_idx, aln in enumerate(adm_p.read_text("utf-8", errors="replace").splitlines(), 1):
            if not aln.strip().startswith("{"):
                continue
            try:
                ao = json.loads(aln)
            except json.JSONDecodeError:
                continue
            a_sid = str(ao.get("session_id") or "").strip() if isinstance(ao, dict) else ""
            a_dom = (str(ao.get("domain") or ao.get("target_domain") or "GewuSpace").strip() or "GewuSpace") if isinstance(ao, dict) else "GewuSpace"
            if isinstance(ao, dict) and (tgt_l in ("all", "gewuspace", "space") or a_dom.casefold() == tgt_l) and a_sid in known_sids and (str(ao.get("mode") or ao.get("control_level") or "").lower() == "delegated" or bool(ao.get("delegated_by"))):
                a_ts = _ts_sec(str(ao.get("ts") or ""))
                if not any((pt is None or a_ts is None or pt <= a_ts + 30.0) for pt in sess_prompts.get(a_sid, [])):
                    _add(out, "P1", "AUD_COPILOT_UNVERIFIED_DELEGATION", a_dom, f".runtime/identity/admin-audit.jsonl#L{a_idx}", "delegated 代执行操作在副驾会话中未找到前置人类指令", f"会话 {a_sid} 执行 `{ao.get('action') or 'admin'}`，但账本无前置人类发言。", "复核人类授权依据，必要时开启 `human_only`。")
    return out, extra_targets


if __name__ == "__main__":
    argparse.ArgumentParser(description="Pure read-only copilot ledger forensics checks for GewuAudit.").parse_args()
