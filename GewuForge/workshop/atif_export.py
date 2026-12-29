#!/usr/bin/env python3
"""Out-of-kernel ATIF v2.0 trajectory exporter & validator (`./gewu.command forge trace-export`).

Read-only consolidator (zero third-party deps, zero kernel bloat) that merges Gewu
domain telemetry (`trace-debug.jsonl`, `devlog.jsonl`, `state/reviews/*.json`,
`logs/diag-feedback.jsonl`, and optional `.runtime/identity/admin-audit.jsonl`)
into portable ATIF v2.0 records (`.atif.jsonl`, JSON object, or `.atif.tar.gz`),
with built-in ATIF v2.0 schema validation (`--validate`) and blind-review model
family diversity telemetry (`blind_diversity`).
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sys as _sys
import tarfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

if not getattr(_sys, "pycache_prefix", None):
    _sys.dont_write_bytecode = True

_FG_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_FG_ROOT / "runtime"), str(_FG_ROOT)):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)

from kernel.cli import _read_trace_entries, _summarize_debug_traces
from kernel.store import KernelError, assert_within_fence, atomic_write_bytes, atomic_write_text, is_link_or_junction

ATIF_SCHEMA_VERSION = "ATIF-v2.0"
_SAFE_SCOPE_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\s]')
_FORBIDDEN_OUT_PREFIXES = (".git/", "GewuSpace/", "packs/", "packages/", "wstools/", ".agents/", ".venv/", ".local/", "GewuForge/runtime/", "GewuForge/substrate/kernel/")
_FORBIDDEN_WS_TOP_DIRS = frozenset({".git", ".agents", ".venv", ".local", "GewuSpace", "GewuWeb", "packs", "packages", "wstools", "vendor"})
_OS_MOUNT_SYMLINK_ROOTS = frozenset({"/var", "/tmp", "/etc", "/private", "/Volumes", "/home", "/data"})
_FORBIDDEN_EXTERNAL_SYS_PREFIXES = ("/etc/", "/bin/", "/sbin/", "/usr/", "/System/", "/Library/")
_ABS_UNIX_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|tmp|opt|etc|Volumes|mnt|data)/[^\s\"'<>|]+")
_ABS_WIN_RE = re.compile(r"(?<![A-Za-z0-9_])(?:[A-Za-z]:(?:\\|/(?!/))|\\\\[^\\/\s]+\\)[^\s\"'<>|]+")
_VALID_STEP_SOURCES = frozenset({"user", "agent", "system"})
_VALID_APPROVAL_DECISIONS = frozenset({"approved", "rejected"})
_VALID_APPROVAL_AUTHORITIES = frozenset({"user", "agent", "policy"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha16(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _load_space_mod(ws_root: Path, name: str, filename: str) -> Optional[Any]:
    cands = (
        ws_root / "GewuSpace/services/copilot_ledger.py" if filename == "harness_bridge.py" else ws_root / "GewuSpace/services" / filename,
        ws_root / "GewuSpace/tools" / filename,
    )
    p = next((c for c in cands if c.is_file() and not is_link_or_junction(c)), None)
    if p is None:
        return None
    sp = importlib.util.spec_from_file_location(name, str(p))
    if not sp or not sp.loader:
        return None
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def _redact(obj: Any, *, ws_root: Path, vbase: Path, domain_id: str, cm_mod: Optional[Any]) -> Any:
    extra = [
        (str(vbase), "vol://"),
        (os.path.realpath(vbase), "vol://"),
        (str(vbase / f"{domain_id}-data"), f"vol://{domain_id}"),
        (os.path.realpath(vbase / f"{domain_id}-data"), f"vol://{domain_id}"),
    ]
    if cm_mod is not None and hasattr(cm_mod, "redact_host_paths"):
        return cm_mod.redact_host_paths(obj, ws_root=ws_root, extra_repls=extra)
    reps = [
        *extra,
        (str(ws_root), "<workspace>"),
        (os.path.realpath(ws_root), "<workspace>"),
    ]
    hm = os.path.expanduser("~")
    if hm and hm != "~":
        reps.extend([(hm, "<host-home>"), (os.path.realpath(hm), "<host-home>")])
    reps.sort(key=lambda x: -len(x[0]))

    def _walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {str(k): _walk(val) for k, val in v.items()}
        if isinstance(v, list):
            return [_walk(x) for x in v]
        if not isinstance(v, str):
            return v
        s = v
        for rp, tk in reps:
            if rp and rp in s:
                s = s.replace(rp, tk)
        return _ABS_WIN_RE.sub("<redacted-path>", _ABS_UNIX_RE.sub("<redacted-path>", s))

    return _walk(obj)


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file() or is_link_or_junction(path):
        return []
    out: List[Dict[str, Any]] = []
    try:
        raw = path.read_text("utf-8", errors="replace")
    except OSError:
        return []
    for ln in raw.splitlines():
        if not ln.strip():
            continue
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                out.append(obj)
        except json.JSONDecodeError:
            pass
    return out


def validate_atif_records(records: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Validate an ATIF-v2.0 record sequence (`[meta, step_1, ..., step_N]`)."""
    errors: List[str] = []
    if not records:
        return {"ok": False, "schema_version": ATIF_SCHEMA_VERSION, "record_count": 0, "step_count": 0, "errors": ["ATIF 记录集为空（至少须包含 1 条 meta 记录）"]}

    meta = records[0]
    if not isinstance(meta, Mapping):
        errors.append("record[0] 须为 JSON 对象")
    else:
        if meta.get("record_type") != "meta":
            errors.append(f"record[0].record_type 须为 'meta'（实际：{meta.get('record_type')!r}）")
        if meta.get("schema_version") != ATIF_SCHEMA_VERSION:
            errors.append(f"meta.schema_version 须为 {ATIF_SCHEMA_VERSION!r}（实际：{meta.get('schema_version')!r}）")
        if meta.get("document_type") != "trajectory":
            errors.append(f"meta.document_type 须为 'trajectory'（实际：{meta.get('document_type')!r}）")
        for req_k in ("trajectory_id", "session_id", "created_at", "exported_at"):
            val = meta.get(req_k)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"meta.{req_k} 须为非空字符串")
        ag = meta.get("agent")
        if not isinstance(ag, Mapping) or not str(ag.get("name") or "").strip() or not str(ag.get("version") or "").strip():
            errors.append("meta.agent 须包含非空 name 与 version")

    for idx, rec in enumerate(records[1:], 1):
        lbl = f"step[{idx}]"
        if not isinstance(rec, Mapping):
            errors.append(f"{lbl} 须为 JSON 对象")
            continue
        if rec.get("record_type") != "step":
            errors.append(f"{lbl}.record_type 须为 'step'（实际：{rec.get('record_type')!r}）")
        if rec.get("step_id") != idx:
            errors.append(f"{lbl}.step_id 须连续递增为 {idx}（实际：{rec.get('step_id')!r}）")
        src = rec.get("source")
        if src not in _VALID_STEP_SOURCES:
            errors.append(f"{lbl}.source 非法：{src!r}（允许：{sorted(_VALID_STEP_SOURCES)}）")
        if not isinstance(rec.get("timestamp"), str):
            errors.append(f"{lbl}.timestamp 须为字符串")
        if not isinstance(rec.get("message"), str):
            errors.append(f"{lbl}.message 须为字符串")
        can = rec.get("canonical")
        if not isinstance(can, Mapping) or not str(can.get("action_type") or "").strip():
            errors.append(f"{lbl}.canonical 须包含非空 action_type")

        call_ids: set[str] = set()
        if "tool_calls" in rec and rec["tool_calls"] is not None:
            tcs = rec["tool_calls"]
            if not isinstance(tcs, list) or not tcs:
                errors.append(f"{lbl}.tool_calls 须为非空列表")
            else:
                for c_idx, tc in enumerate(tcs):
                    if not isinstance(tc, Mapping):
                        errors.append(f"{lbl}.tool_calls[{c_idx}] 须为对象")
                        continue
                    cid = str(tc.get("tool_call_id") or "").strip()
                    fnm = str(tc.get("function_name") or "").strip()
                    if not cid or cid in call_ids:
                        errors.append(f"{lbl}.tool_calls[{c_idx}].tool_call_id 缺失或重复：{cid!r}")
                    else:
                        call_ids.add(cid)
                    if not fnm:
                        errors.append(f"{lbl}.tool_calls[{c_idx}].function_name 不能为空")
                    if not isinstance(tc.get("arguments"), Mapping):
                        errors.append(f"{lbl}.tool_calls[{c_idx}].arguments 须为对象")

        if "observation" in rec and rec["observation"] is not None:
            obs = rec["observation"]
            res_list = obs.get("results") if isinstance(obs, Mapping) else None
            if not isinstance(res_list, list) or not res_list:
                errors.append(f"{lbl}.observation.results 须为非空列表")
            else:
                for r_idx, ob_r in enumerate(res_list):
                    if not isinstance(ob_r, Mapping):
                        errors.append(f"{lbl}.observation.results[{r_idx}] 须为对象")
                        continue
                    scid = str(ob_r.get("source_call_id") or "").strip()
                    if not scid or (call_ids and scid not in call_ids):
                        errors.append(f"{lbl}.observation.results[{r_idx}].source_call_id={scid!r} 未匹配本步 tool_call_id")

        if "approval" in rec and rec["approval"] is not None:
            ap = rec["approval"]
            if not isinstance(ap, Mapping):
                errors.append(f"{lbl}.approval 须为对象")
            else:
                if ap.get("decision") not in _VALID_APPROVAL_DECISIONS:
                    errors.append(f"{lbl}.approval.decision 非法：{ap.get('decision')!r}")
                if ap.get("authority") not in _VALID_APPROVAL_AUTHORITIES:
                    errors.append(f"{lbl}.approval.authority 非法：{ap.get('authority')!r}")
                if not str(ap.get("reviewer") or "").strip():
                    errors.append(f"{lbl}.approval.reviewer 不能为空")

    serialized = json.dumps(list(records), ensure_ascii=False)
    if _ABS_UNIX_RE.search(serialized) or _ABS_WIN_RE.search(serialized):
        errors.append("ATIF 记录集检出未脱敏宿主机物理路径泄露")

    return {
        "ok": not errors,
        "schema_version": ATIF_SCHEMA_VERSION,
        "record_count": len(records),
        "step_count": max(0, len(records) - 1),
        "errors": errors,
    }


def validate_atif_jsonl(text: str) -> Dict[str, Any]:
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return {"ok": False, "schema_version": ATIF_SCHEMA_VERSION, "record_count": 0, "step_count": 0, "errors": ["ATIF JSONL 内容为空"]}
    recs: List[Mapping[str, Any]] = []
    parse_errs: List[str] = []
    for idx, ln in enumerate(lines, 1):
        try:
            obj = json.loads(ln)
            if not isinstance(obj, Mapping):
                parse_errs.append(f"JSONL 第 {idx} 行不是 JSON 对象")
            else:
                recs.append(obj)
        except json.JSONDecodeError as exc:
            parse_errs.append(f"JSONL 第 {idx} 行解析失败：{exc.msg}")
    if parse_errs:
        return {"ok": False, "schema_version": ATIF_SCHEMA_VERSION, "record_count": len(recs), "step_count": max(0, len(recs) - 1), "errors": parse_errs}
    return validate_atif_records(recs)


def validate_atif_file(ws_root: Path, rel_path: str) -> Dict[str, Any]:
    ws = ws_root.resolve()
    raw_p = Path(rel_path)
    target = raw_p.resolve() if raw_p.is_absolute() else assert_within_fence(ws, ws / raw_p, allow_missing_leaf=False)
    if is_link_or_junction(target) or not target.is_file():
        raise KernelError("E_ATIF_FILE_NOT_FOUND", f"未找到待校验 ATIF 文件：{rel_path}")
    if target.name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(target, mode="r:gz") as tf:
            names = tf.getnames()
            if "trajectory.atif.jsonl" not in names:
                return {"ok": False, "schema_version": ATIF_SCHEMA_VERSION, "record_count": 0, "step_count": 0, "errors": ["ATIF 归档包缺少 trajectory.atif.jsonl"]}
            ef = tf.extractfile("trajectory.atif.jsonl")
            raw_txt = ef.read().decode("utf-8") if ef is not None else ""
            return validate_atif_jsonl(raw_txt)
    raw_txt = target.read_text("utf-8")
    st = raw_txt.lstrip()
    if st.startswith("{") and not target.name.endswith(".jsonl"):
        try:
            obj = json.loads(raw_txt)
        except json.JSONDecodeError as exc:
            return {"ok": False, "schema_version": ATIF_SCHEMA_VERSION, "record_count": 0, "step_count": 0, "errors": [f"JSON 解析失败：{exc.msg}"]}
        if isinstance(obj, Mapping) and "meta" in obj and isinstance(obj.get("steps"), list):
            return validate_atif_records([obj["meta"], *obj["steps"]])
    return validate_atif_jsonl(raw_txt)


def _resolve_domain_meta(ws_root: Path, target: str) -> Tuple[str, str, str, str, Path]:
    tgt = str(target or "").strip()
    if not tgt:
        raise KernelError("E_MISSING_TARGET", "缺少 --target <Domain> 参数（如 GewuProduct / GewuResearch / product / research）", recovery=["forge", "trace-export", "--help"])
    for child in sorted(ws_root.iterdir()):
        if not child.is_dir() or is_link_or_junction(child) or child.name.startswith("."):
            continue
        dmd = child / "DOMAIN.md"
        if not dmd.is_file() or is_link_or_junction(dmd):
            continue
        head = dmd.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n")
        if not head.startswith("---\n") or "\n---\n" not in head[4:]:
            continue
        hdr_txt = head[4 : head.find("\n---\n", 4)]
        m_did = re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', hdr_txt, re.M)
        m_al = re.search(r'^(?:cli_alias|domain_alias):\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', hdr_txt, re.M)
        did = m_did.group(1) if m_did else child.name
        alias = m_al.group(1) if m_al else did.lower()
        if tgt.casefold() in (did.casefold(), alias.casefold(), child.name.casefold()):
            ly = child / "schema/layout.yaml"
            ltxt = ly.read_text("utf-8-sig", errors="replace") if (ly.is_file() and not is_link_or_junction(ly)) else ""
            m_sm = re.search(r'^\s*scope_mode:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr_txt + "\n" + ltxt, re.M)
            m_sd = re.search(r'^\s*system_dir:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', ltxt, re.M)
            smode = m_sm.group(1).strip() if m_sm else "scoped_instance"
            sdir = (m_sd.group(1).strip().strip("/") if m_sd else "90-system") or "90-system"
            return did, alias, smode, sdir, child
    raise KernelError("E_UNKNOWN_DOMAIN", f"未找到在线业务域 '{target}'", recovery=["list-domains"])


def _canonical_for_cmd(cmd: str, argv: Sequence[str], domain_id: str) -> Dict[str, Any]:
    c = str(cmd or "").strip().lower()
    mode = ""
    for idx, tok in enumerate(argv):
        if tok == "--mode" and idx + 1 < len(argv):
            mode = str(argv[idx + 1]).strip().lower()
            break
        if str(tok).startswith("--mode="):
            mode = str(tok).split("=", 1)[1].strip().lower()
            break
    if c == "put":
        return {"action_type": "file_write", "file_scope": "workspace", "operation": "put", "target_domain": domain_id}
    if c == "trash":
        return {"action_type": "file_delete", "file_scope": "workspace", "operation": mode or "trash", "target_domain": domain_id}
    if c in ("query", "status", "describe", "capabilities"):
        return {"action_type": "file_read", "file_scope": "workspace", "operation": c, "target_domain": domain_id}
    if c == "search":
        return {"action_type": "search_files", "file_scope": "workspace", "operation": "search", "target_domain": domain_id}
    if c == "gate":
        if mode == "review-pack":
            return {"action_type": "subagent", "subaction": "prepare_blind_review", "target_domain": domain_id}
        if mode == "record-review":
            return {"action_type": "approval", "subaction": "blind_review", "target_domain": domain_id}
        if mode in ("human-signoff", "signoff"):
            return {"action_type": "approval", "subaction": "human_signoff", "target_domain": domain_id}
        return {"action_type": "approval", "subaction": mode or "gate_check", "target_domain": domain_id}
    if c == "tool":
        tname = str(argv[1]) if len(argv) > 1 and not str(argv[1]).startswith("-") else "tool"
        return {"action_type": "shell_command", "operation": f"tool:{tname}", "target_domain": domain_id}
    if c == "ops":
        if mode == "sync-human-changes":
            return {"action_type": "file_write", "file_scope": "workspace", "operation": "sync_human_changes", "target_domain": domain_id}
        return {"action_type": "shell_command", "operation": f"ops:{mode or 'verify-firmware'}", "target_domain": domain_id}
    return {"action_type": "shell_command", "operation": c or "unknown", "target_domain": domain_id}


def _approval_from_trace(cmd: str, argv: Sequence[str], actor: str, ok: bool, ts: str, summary: str) -> Optional[Dict[str, Any]]:
    if str(cmd).lower() != "gate":
        return None
    mode, by = "", ""
    for idx, tok in enumerate(argv):
        if tok == "--mode" and idx + 1 < len(argv):
            mode = str(argv[idx + 1]).strip().lower()
        elif str(tok).startswith("--mode="):
            mode = str(tok).split("=", 1)[1].strip().lower()
        elif tok == "--by" and idx + 1 < len(argv):
            by = str(argv[idx + 1]).strip()
        elif str(tok).startswith("--by="):
            by = str(tok).split("=", 1)[1].strip()
    if mode in ("human-signoff", "signoff"):
        return {"decision": "approved" if ok else "rejected", "authority": "user", "reviewer": by or actor, "reason": summary, "decision_time": ts}
    if mode == "record-review":
        return {"decision": "approved" if ok else "rejected", "authority": "agent", "reviewer": by or actor, "reason": summary, "decision_time": ts}
    return None


def _extract_card_id_from_argv(argv: Sequence[str]) -> str:
    for idx, tok in enumerate(argv):
        if tok == "--id" and idx + 1 < len(argv):
            return str(argv[idx + 1]).strip()
        if str(tok).startswith("--id="):
            return str(tok).split("=", 1)[1].strip()
    return ""


def _read_copilot_ledger_entries(
    ws_root: Path,
    *,
    domain_id: str,
    alias: str,
    scope_filter: str = "",
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Read-only loader & hash-chain verifier for `.runtime/copilot-ledger/*.jsonl`."""
    ldir = ws_root / ".runtime/copilot-ledger"
    entries: List[Dict[str, Any]] = []
    integrity_errors: List[Dict[str, Any]] = []
    if not ldir.is_dir() or is_link_or_junction(ldir):
        return entries, integrity_errors
    dom_match = {domain_id.casefold(), alias.casefold()}
    sc_f = str(scope_filter or "").strip()
    for fp in sorted(ldir.glob("*.jsonl")):
        if not fp.is_file() or is_link_or_junction(fp):
            integrity_errors.append({"file": fp.name, "line": 0, "code": "LEDGER_SYMLINK"})
            continue
        prev_hash = "0" * 16
        exp_seq = 1
        try:
            lines = fp.read_text("utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for idx, raw_ln in enumerate(lines, 1):
            if not raw_ln.strip():
                continue
            try:
                obj = json.loads(raw_ln)
            except json.JSONDecodeError:
                integrity_errors.append({"file": fp.name, "line": idx, "code": "LEDGER_CORRUPT_JSON"})
                prev_hash = _sha16((raw_ln + "\n").encode("utf-8"))
                exp_seq += 1
                continue
            if not isinstance(obj, dict):
                integrity_errors.append({"file": fp.name, "line": idx, "code": "LEDGER_NON_OBJECT"})
                prev_hash = _sha16((raw_ln + "\n").encode("utf-8"))
                exp_seq += 1
                continue
            g_seq = obj.get("seq")
            g_prev = str(obj.get("prev_hash") or "")
            if g_seq != exp_seq or g_prev != prev_hash:
                integrity_errors.append({"file": fp.name, "line": idx, "code": "LEDGER_HASH_CHAIN_BROKEN"})
            prev_hash = _sha16((raw_ln + "\n").encode("utf-8"))
            exp_seq = (int(g_seq) + 1) if isinstance(g_seq, int) else (exp_seq + 1)
            ent_dom = str(obj.get("domain") or "").strip().casefold()
            if ent_dom and ent_dom not in dom_match:
                continue
            ent_sc = str(obj.get("scope") or "default").strip()
            if sc_f and ent_sc != sc_f:
                continue
            entries.append(obj)
    return entries, integrity_errors


def export_domain_atif(
    ws_root: Path,
    *,
    target_domain: str,
    scope: str = "",
    trial_dir: str = "",
    include_devlog: bool = True,
    include_admin_audit: bool = False,
    include_copilot: bool = False,
    limit: int = 0,
    actor: str = "",
) -> Dict[str, Any]:
    ws = ws_root.resolve()
    cm_mod = _load_space_mod(ws, "gw_atif_cm", "_common.py")
    id_mod = _load_space_mod(ws, "gw_atif_id", "agent_identity.py")
    did, alias, smode, sdir, _ = _resolve_domain_meta(ws, target_domain)
    is_single = (smode == "singleton")

    sc_norm = str(scope or "").strip()
    if sc_norm.startswith("vol://"):
        sc_norm = (sc_norm[6:].split("/", 1) + [""])[1].strip("/")
    if sc_norm and (sc_norm.startswith((".", "_")) or ".." in sc_norm or _SAFE_SCOPE_RE.search(sc_norm)):
        raise KernelError("E_INVALID_SCOPE_ID", f"非法 --scope 参数：{scope!r}")

    if trial_dir:
        td = Path(trial_dir)
        if td.is_absolute():
            raise KernelError("E_BOUNDARY_ESCAPE", "--trial-dir 仅允许工作区内相对路径", halt=True)
        vbase = assert_within_fence(ws, ws / td, allow_missing_leaf=False)
    elif cm_mod is not None and hasattr(cm_mod, "resolve_volumes_root"):
        vbase = cm_mod.resolve_volumes_root(ws, os.environ, did)
    else:
        vbase = (ws / "volumes").resolve()
    dvol = vbase / f"{did}-data"

    def _can_read(sc_id: str) -> Tuple[bool, str, str]:
        if trial_dir or id_mod is None or not hasattr(id_mod, "check_target_scope_read_acl"):
            return True, "", ""
        eff_actor = actor or os.environ.get("GEWU_ACTOR") or "Agent"
        return id_mod.check_target_scope_read_acl(ws, os.environ, actor=eff_actor, domain_id=did, domain_alias=alias, target_scope=sc_id)

    scope_dirs: List[Tuple[str, Path]] = []
    skipped_acl: List[str] = []
    if dvol.is_dir() and not is_link_or_junction(dvol):
        if is_single:
            ok_a, ec_a, msg_a = _can_read("default")
            if not ok_a:
                if sc_norm:
                    raise KernelError(ec_a or "E_ACL_DENIED", msg_a or f"无权读取 vol://{did}/default")
                skipped_acl.append("default")
            else:
                scope_dirs.append(("default", dvol))
        elif sc_norm:
            ok_a, ec_a, msg_a = _can_read(sc_norm)
            if not ok_a:
                raise KernelError(ec_a or "E_ACL_DENIED", msg_a or f"无权读取 vol://{did}/{sc_norm}")
            sp = dvol / sc_norm
            if sp.is_dir() and not is_link_or_junction(sp):
                scope_dirs.append((sc_norm, sp))
        else:
            for sp in sorted(dvol.iterdir()):
                if not sp.is_dir() or is_link_or_junction(sp) or sp.name.startswith((".", "_")):
                    continue
                ok_a, _, _ = _can_read(sp.name)
                if not ok_a:
                    skipped_acl.append(sp.name)
                    continue
                scope_dirs.append((sp.name, sp))

    raw_events: List[Tuple[str, int, int, Dict[str, Any]]] = []
    all_traces: List[Dict[str, Any]] = []
    src_counts = {"trace_debug": 0, "devlog": 0, "reviews": 0, "diag_feedback": 0, "admin_audit": 0, "copilot_ledger": 0}
    copilot_summary: Dict[str, Any] = {
        "enabled": bool(include_copilot),
        "turns": 0,
        "interrupted": 0,
        "errors": 0,
        "tools_total": 0,
        "changed_files_total": 0,
        "integrity_errors": 0,
    }
    actors_seen: List[str] = []
    sessions_seen: List[str] = []
    lineage_roots: List[str] = []
    approvals = {"approved": 0, "rejected": 0, "by_authority": {"user": 0, "agent": 0, "policy": 0}}
    blind_div_counts: Dict[str, int] = {"cross_family": 0, "same_family": 0, "unknown": 0}
    trace_keys: set[Tuple[str, str, str, str]] = set()
    card_authors: Dict[Tuple[str, str], str] = {}
    scope_last_writer: Dict[str, str] = {}

    def _note_actor(a: str) -> None:
        s = str(a or "").strip()
        if s and s not in actors_seen:
            actors_seen.append(s)

    def _note_session(sid_v: str) -> None:
        s = str(sid_v or "").strip()
        if s and s not in sessions_seen:
            sessions_seen.append(s)

    def _note_approval(ap: Optional[Dict[str, Any]]) -> None:
        if not ap:
            return
        dec = str(ap.get("decision") or "").lower()
        auth = str(ap.get("authority") or "policy").lower()
        if dec in ("approved", "rejected"):
            approvals[dec] = int(approvals[dec]) + 1
        if auth in approvals["by_authority"]:
            approvals["by_authority"][auth] += 1

    def _attach_blind_diversity(step_obj: Dict[str, Any], *, sc_key: str, reviewer: str, card_id: str = "") -> None:
        if id_mod is None or not hasattr(id_mod, "evaluate_blind_diversity"):
            return
        auth_actor = ""
        if card_id and (sc_key, card_id) in card_authors:
            auth_actor = card_authors[(sc_key, card_id)]
        elif sc_key in scope_last_writer and scope_last_writer[sc_key] != reviewer:
            auth_actor = scope_last_writer[sc_key]
        else:
            auth_actor = next((a for a in reversed(actors_seen) if a and a != reviewer), "")
        bd = id_mod.evaluate_blind_diversity(ws, author=auth_actor, reviewer=reviewer)
        st_bd = str(bd.get("diversity") or "unknown")
        if st_bd not in blind_div_counts:
            st_bd = "unknown"
        blind_div_counts[st_bd] += 1
        gate_ext = step_obj.setdefault("extensions", {}).setdefault("local.gewu.gate", {})
        gate_ext["blind_diversity"] = st_bd
        gate_ext["blind_author"] = str(bd.get("author") or auth_actor)
        gate_ext["blind_author_family"] = str(bd.get("author_family") or "unknown")
        gate_ext["blind_reviewer_family"] = str(bd.get("reviewer_family") or "unknown")
        if isinstance(step_obj.get("approval"), dict):
            step_obj["approval"]["blind_diversity"] = st_bd

    # 1. Domain-root .trace-debug.jsonl (when exporting whole domain or matching scope)
    if not sc_norm and dvol.is_dir():
        dom_tr, _ = _read_trace_entries(dvol / ".trace-debug.jsonl")
        for idx, te in enumerate(dom_tr):
            all_traces.append(te)
            src_counts["trace_debug"] += 1
            ts = str(te.get("ts") or "")
            act = str(te.get("actor") or "Agent")
            cmd = str(te.get("cmd") or "")
            av = list(te.get("argv") or [])
            ok = bool(te.get("ok", True))
            summ = str(te.get("summary") or "")
            _note_actor(act)
            _note_session(str(te.get("session_id") or ""))
            sc_e = str(te.get("scope") or "*")
            if cmd == "put" and ok:
                scope_last_writer[sc_e] = act
                cid_arg = _extract_card_id_from_argv(av)
                if cid_arg:
                    card_authors[(sc_e, cid_arg)] = act
            if te.get("parent_trace") and str(te["parent_trace"]) not in lineage_roots:
                lineage_roots.append(str(te["parent_trace"]))
            ap = _approval_from_trace(cmd, av, act, ok, ts, summ)
            _note_approval(ap)
            trace_keys.add((sc_e, ts, act, cmd))
            step: Dict[str, Any] = {
                "record_type": "step",
                "timestamp": ts,
                "source": "system" if str(te.get("source") or "") == "gateway" else "agent",
                "actor": act,
                "message": summ,
                "tool_calls": [{
                    "tool_call_id": f"gw-dom-{te.get('seq', idx + 1)}",
                    "function_name": f"gewu.{alias}.{cmd or 'gateway'}",
                    "arguments": {"argv": av, "scope": sc_e, "mount_mode": str(te.get("mount_mode") or "rw"), "stdin_meta": te.get("stdin_meta") or {}},
                }],
                "canonical": _canonical_for_cmd(cmd, av, did),
                "observation": {"results": [{"source_call_id": f"gw-dom-{te.get('seq', idx + 1)}", "ok": ok, "exit_code": int(te.get("exit_code") or 0), "duration_ms": float(te.get("duration_ms") or 0.0), "content": summ}]},
                "extensions": {
                    "local.gewu.gate": {
                        "source": str(te.get("source") or "kernel"),
                        "seq": int(te.get("seq") or 0),
                        "domain": did,
                        "scope": sc_e,
                        "trace": str(te.get("trace") or ""),
                        "session_id": str(te.get("session_id") or ""),
                        **({"turn_id": str(te["turn_id"])} if te.get("turn_id") else {}),
                        "guard": str(te.get("guard") or ""),
                        "error_code": str(te.get("error_code") or ""),
                        "failed_rule": str(te.get("failed_rule") or ""),
                        "blame_ids": list(te.get("blame_ids") or []),
                        **({"recovery_argv": list(te["recovery_argv"])} if te.get("recovery_argv") else {}),
                    }
                },
            }
            if te.get("modified_fields"):
                step["modified_fields"] = te["modified_fields"]
            if te.get("parent_trace"):
                step["parent_trajectory_id"] = str(te["parent_trace"])
                step["parent_reason"] = str(te.get("cause") or "subagent")
            if ap:
                step["approval"] = ap
                if step["canonical"].get("subaction") == "blind_review":
                    _attach_blind_diversity(step, sc_key=sc_e, reviewer=str(ap.get("reviewer") or act))
            raw_events.append((ts, 1, int(te.get("seq") or idx), step))

    # 2. Per-scope telemetry: trace-debug.jsonl, devlog.jsonl, state/reviews/*.json, diag-feedback.jsonl
    for sc_name, sr in scope_dirs:
        sc_tr, _ = _read_trace_entries(sr / sdir / "logs/trace-debug.jsonl")
        for idx, te in enumerate(sc_tr):
            all_traces.append(te)
            src_counts["trace_debug"] += 1
            ts = str(te.get("ts") or "")
            act = str(te.get("actor") or "Agent")
            cmd = str(te.get("cmd") or "")
            av = list(te.get("argv") or [])
            ok = bool(te.get("ok", True))
            summ = str(te.get("summary") or "")
            _note_actor(act)
            _note_session(str(te.get("session_id") or ""))
            if cmd == "put" and ok:
                scope_last_writer[sc_name] = act
                cid_arg = _extract_card_id_from_argv(av)
                if cid_arg:
                    card_authors[(sc_name, cid_arg)] = act
            if te.get("parent_trace") and str(te["parent_trace"]) not in lineage_roots:
                lineage_roots.append(str(te["parent_trace"]))
            ap = _approval_from_trace(cmd, av, act, ok, ts, summ)
            _note_approval(ap)
            trace_keys.add((sc_name, ts, act, cmd))
            cid_s = f"gw-{sc_name}-{te.get('seq', idx + 1)}"
            step = {
                "record_type": "step",
                "timestamp": ts,
                "source": "system" if str(te.get("source") or "") == "gateway" else "agent",
                "actor": act,
                "message": summ,
                "tool_calls": [{
                    "tool_call_id": cid_s,
                    "function_name": f"gewu.{alias}.{cmd or 'gateway'}",
                    "arguments": {"argv": av, "scope": sc_name, "mount_mode": str(te.get("mount_mode") or "rw"), "stdin_meta": te.get("stdin_meta") or {}},
                }],
                "canonical": _canonical_for_cmd(cmd, av, did),
                "observation": {"results": [{"source_call_id": cid_s, "ok": ok, "exit_code": int(te.get("exit_code") or 0), "duration_ms": float(te.get("duration_ms") or 0.0), "content": summ}]},
                "extensions": {
                    "local.gewu.gate": {
                        "source": str(te.get("source") or "kernel"),
                        "seq": int(te.get("seq") or 0),
                        "domain": did,
                        "scope": sc_name,
                        "trace": str(te.get("trace") or ""),
                        "session_id": str(te.get("session_id") or ""),
                        **({"turn_id": str(te["turn_id"])} if te.get("turn_id") else {}),
                        "guard": str(te.get("guard") or ""),
                        "error_code": str(te.get("error_code") or ""),
                        "failed_rule": str(te.get("failed_rule") or ""),
                        "blame_ids": list(te.get("blame_ids") or []),
                        **({"recovery_argv": list(te["recovery_argv"])} if te.get("recovery_argv") else {}),
                    }
                },
            }
            if te.get("modified_fields"):
                step["modified_fields"] = te["modified_fields"]
            if te.get("parent_trace"):
                step["parent_trajectory_id"] = str(te["parent_trace"])
                step["parent_reason"] = str(te.get("cause") or "subagent")
            if ap:
                step["approval"] = ap
                if step["canonical"].get("subaction") == "blind_review":
                    _attach_blind_diversity(step, sc_key=sc_name, reviewer=str(ap.get("reviewer") or act))
            raw_events.append((ts, 1, int(te.get("seq") or idx), step))

        if include_devlog:
            for idx, dl in enumerate(_read_jsonl(sr / sdir / "logs/devlog.jsonl")):
                ts = str(dl.get("ts") or "")
                act = str(dl.get("actor") or "Agent")
                action = str(dl.get("action") or "")
                cmd0 = action.split(":", 1)[0]
                if cmd0 == "put":
                    scope_last_writer[sc_name] = act
                    for tid_d in (dl.get("targets") or []):
                        if str(tid_d).strip():
                            card_authors[(sc_name, str(tid_d).strip())] = act
                if (sc_name, ts, act, cmd0) in trace_keys:
                    continue
                src_counts["devlog"] += 1
                _note_actor(act)
                _note_session(str(dl.get("session_id") or ""))
                if dl.get("parent_trace") and str(dl["parent_trace"]) not in lineage_roots:
                    lineage_roots.append(str(dl["parent_trace"]))
                summ = str(dl.get("summary") or "")
                ap_dl: Optional[Dict[str, Any]] = None
                if action.startswith(("gate:human-signoff:", "gate:signoff:")):
                    ap_dl = {"decision": "approved", "authority": "user", "reviewer": act, "reason": summ, "decision_time": ts}
                elif action.startswith("gate:record-review:"):
                    ap_dl = {"decision": "rejected" if "revise" in summ.lower() else "approved", "authority": "agent", "reviewer": act, "reason": summ, "decision_time": ts}
                _note_approval(ap_dl)
                step_dl: Dict[str, Any] = {
                    "record_type": "step",
                    "timestamp": ts,
                    "source": "agent",
                    "actor": act,
                    "message": summ,
                    "canonical": _canonical_for_cmd(cmd0, [cmd0, "--mode", action.split(":", 1)[1]] if ":" in action else [cmd0], did),
                    "extensions": {
                        "local.gewu.gate": {
                            "source": "devlog",
                            "domain": did,
                            "scope": sc_name,
                            "action": action,
                            "trace": str(dl.get("trace") or ""),
                            "session_id": str(dl.get("session_id") or ""),
                        }
                    },
                }
                if dl.get("parent_trace"):
                    step_dl["parent_trajectory_id"] = str(dl["parent_trace"])
                    step_dl["parent_reason"] = "subagent"
                if ap_dl:
                    step_dl["approval"] = ap_dl
                    if action.startswith("gate:record-review:"):
                        _attach_blind_diversity(step_dl, sc_key=sc_name, reviewer=act)
                raw_events.append((ts, 2, idx, step_dl))

        rv_dir = sr / sdir / "state/reviews"
        if rv_dir.is_dir() and not is_link_or_junction(rv_dir):
            for r_idx, rf in enumerate(sorted(rv_dir.glob("*.json"))):
                if is_link_or_junction(rf):
                    continue
                try:
                    robj = json.loads(rf.read_text("utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(robj, dict):
                    continue
                gid_r = str(robj.get("gate_id") or rf.stem.split("-", 1)[0])
                r_ts = str(robj.get("recorded_at") or robj.get("updated_at") or "")
                r_by = str(robj.get("reviewer") or robj.get("actor") or "Reviewer")
                _note_actor(r_by)
                for c_idx, (cid_k, vd) in enumerate(sorted((robj.get("verdicts") or {}).items())):
                    src_counts["reviews"] += 1
                    vst = str((vd.get("verdict") if isinstance(vd, dict) else vd) or "").lower()
                    note = str((vd.get("note") if isinstance(vd, dict) else "") or "")
                    dec = "approved" if vst in ("pass", "approved", "carried_pass") else "rejected"
                    ap_rv = {"decision": dec, "authority": "agent", "reviewer": r_by, "reason": note or vst, "decision_time": r_ts}
                    _note_approval(ap_rv)
                    step_rv: Dict[str, Any] = {
                        "record_type": "step",
                        "timestamp": r_ts,
                        "source": "agent",
                        "actor": r_by,
                        "message": f"Blind review {gid_r} {cid_k}: {vst}" + (f" ({note})" if note else ""),
                        "canonical": {"action_type": "approval", "subaction": "blind_review_verdict", "target_domain": did},
                        "approval": ap_rv,
                        "extensions": {"local.gewu.gate": {"source": "blind_review", "domain": did, "scope": sc_name, "gate_id": gid_r, "card_id": str(cid_k), "verdict": vst}},
                    }
                    _attach_blind_diversity(step_rv, sc_key=sc_name, reviewer=r_by, card_id=str(cid_k))
                    raw_events.append((r_ts, 3, r_idx * 1000 + c_idx, step_rv))

        for fb_idx, fb in enumerate(_read_jsonl(sr / sdir / "logs/diag-feedback.jsonl")):
            src_counts["diag_feedback"] += 1
            ts = str(fb.get("ts") or "")
            by = str(fb.get("by") or "User")
            choice = str(fb.get("choice") or "A").upper()
            note = str(fb.get("note") or fb.get("choice_label") or "")
            _note_actor(by)
            ap_fb = {"decision": "approved" if choice == "A" else "rejected", "authority": "user", "reviewer": by, "reason": note or f"choice={choice}", "decision_time": ts}
            _note_approval(ap_fb)
            raw_events.append((
                ts, 4, fb_idx,
                {
                    "record_type": "step",
                    "timestamp": ts,
                    "source": "user",
                    "actor": by,
                    "message": f"Checkpoint {fb.get('checkpoint', '')} [{choice}] {note}".strip(),
                    "canonical": {"action_type": "elicitation", "subaction": "human_checkpoint_feedback", "target_domain": did},
                    "approval": ap_fb,
                    "extensions": {"local.gewu.gate": {"source": "diag_feedback", "domain": did, "scope": sc_name, "checkpoint": str(fb.get("checkpoint") or ""), "item_id": str(fb.get("item_id") or ""), "choice": choice}},
                },
            ))

    # 3. Optional admin-audit.jsonl
    if include_admin_audit:
        af = ws / ".runtime/identity/admin-audit.jsonl"
        for a_idx, ae in enumerate(_read_jsonl(af)):
            dom_m = str(ae.get("domain") or ae.get("target_domain") or "").casefold()
            if dom_m and dom_m not in (did.casefold(), alias.casefold(), "gewuspace", "*"):
                continue
            src_counts["admin_audit"] += 1
            ts = str(ae.get("ts") or "")
            act = str(ae.get("actor") or ae.get("by") or "User")
            ok_a = bool(ae.get("ok", True))
            mode_a = str(ae.get("mode") or ae.get("control_level") or "delegated")
            auth_a = "user" if mode_a == "human_only" or act.lower() in ("user", "human") else "policy"
            ap_ad = {"decision": "approved" if ok_a else "rejected", "authority": auth_a, "reviewer": act, "reason": str(ae.get("action") or ae.get("summary") or ""), "decision_time": ts}
            _note_approval(ap_ad)
            raw_events.append((
                ts, 5, a_idx,
                {
                    "record_type": "step",
                    "timestamp": ts,
                    "source": "system",
                    "actor": act,
                    "message": str(ae.get("summary") or ae.get("action") or "admin-audit"),
                    "canonical": {"action_type": "approval", "subaction": "admin_governance_audit", "target_domain": did},
                    "approval": ap_ad,
                    "extensions": {"local.gewu.gate": {"source": "admin_audit", "domain": did, "action": str(ae.get("action") or ""), "control_level": mode_a}},
                },
            ))

    # 4. Optional copilot-ledger (`.runtime/copilot-ledger/*.jsonl`)
    if include_copilot:
        cp_entries, cp_int_errs = _read_copilot_ledger_entries(ws, domain_id=did, alias=alias, scope_filter=sc_norm)
        copilot_summary["integrity_errors"] = len(cp_int_errs)
        for cp_idx, ce in enumerate(cp_entries):
            c_sc = str(ce.get("scope") or "default").strip() or "default"
            ok_c, _, _ = _can_read(c_sc)
            if not ok_c:
                if c_sc not in skipped_acl:
                    skipped_acl.append(c_sc)
                continue
            src_counts["copilot_ledger"] += 1
            copilot_summary["turns"] += 1
            c_tid = str(ce.get("turn_id") or f"cp-{cp_idx + 1}")
            c_ts_start = str(ce.get("ts_start") or ce.get("ts") or "")
            c_ts_end = str(ce.get("ts") or c_ts_start)
            c_sid = str(ce.get("gewu_session_id") or ce.get("session_id") or "")
            c_actor = str(ce.get("gewu_actor") or ce.get("engine") or "Copilot").strip()
            c_engine = str(ce.get("engine") or "local-gateway").strip()
            c_model = str(ce.get("model") or c_engine).strip()
            c_perm = str(ce.get("permission_mode") or "normal").strip()
            c_ok = bool(ce.get("ok", True))
            c_int = bool(ce.get("interrupted", False))
            c_err = str(ce.get("error") or "").strip()
            c_changed = list(ce.get("changed_files") or [])
            c_deleted = list(ce.get("deleted_files") or [])
            c_tools = [t for t in (ce.get("tools") or []) if isinstance(t, Mapping)]
            if c_int:
                copilot_summary["interrupted"] += 1
            if c_err or not c_ok:
                copilot_summary["errors"] += 1
            copilot_summary["tools_total"] += len(c_tools)
            copilot_summary["changed_files_total"] += len(c_changed) + len(c_deleted)
            _note_actor(c_actor)
            _note_session(c_sid)

            c_user = str(ce.get("user_prompt") or "").strip()
            if c_user:
                raw_events.append((
                    c_ts_start, 0, cp_idx * 2,
                    {
                        "record_type": "step",
                        "timestamp": c_ts_start,
                        "source": "user",
                        "actor": "User",
                        "message": c_user[:2000],
                        "canonical": {"action_type": "elicitation", "subaction": "copilot_user_prompt", "target_domain": did},
                        "extensions": {
                            "local.gewu.copilot": {
                                "source": "copilot_ledger",
                                "domain": did,
                                "scope": c_sc,
                                "session_id": c_sid,
                                "turn_id": c_tid,
                                "engine": c_engine,
                                "model": c_model,
                                "permission_mode": c_perm,
                                "active_file": str(ce.get("active_file") or ""),
                                "linked_files": list(ce.get("linked_files") or []),
                            }
                        },
                    },
                ))

            at_tcs: List[Dict[str, Any]] = []
            at_obs: List[Dict[str, Any]] = []
            for t_i, tc in enumerate(c_tools, 1):
                cid_tc = f"cp-{c_tid}-{t_i}"
                fn_tc = str(tc.get("tool_name") or tc.get("tool") or "tool").strip() or "tool"
                args_tc: Dict[str, Any] = {}
                if isinstance(tc.get("input"), Mapping):
                    args_tc["input"] = dict(tc["input"])
                elif tc.get("input"):
                    args_tc["input"] = str(tc["input"])
                for k_t in ("command", "target", "path", "argv"):
                    if tc.get(k_t):
                        args_tc[k_t] = tc[k_t]
                at_tcs.append({"tool_call_id": cid_tc, "function_name": f"copilot.{fn_tc}", "arguments": args_tc})
                at_obs.append({
                    "source_call_id": cid_tc,
                    "ok": bool(tc.get("ok", True)),
                    "exit_code": int(tc.get("exit_code") or (0 if tc.get("ok", True) else 1)),
                    "content": str(tc.get("output_preview") or tc.get("status") or ""),
                })

            ag_step: Dict[str, Any] = {
                "record_type": "step",
                "timestamp": c_ts_end,
                "source": "agent",
                "actor": c_actor,
                "message": str(ce.get("assistant_reply") or c_err or ("（已由用户中断）" if c_int else ""))[:2000],
                "canonical": {"action_type": "copilot_turn", "operation": c_engine, "target_domain": did},
                "extensions": {
                    "local.gewu.copilot": {
                        "source": "copilot_ledger",
                        "domain": did,
                        "scope": c_sc,
                        "session_id": c_sid,
                        "turn_id": c_tid,
                        "engine": c_engine,
                        "model": c_model,
                        "permission_mode": c_perm,
                        "duration_ms": int(ce.get("duration_ms") or 0),
                        "reasoning_ms": int(ce.get("reasoning_ms") or 0),
                        "reasoning_summary": str(ce.get("reasoning_summary") or "")[:800],
                        "changed_files": c_changed,
                        "deleted_files": c_deleted,
                        "tokens": dict(ce.get("tokens") or {}) if isinstance(ce.get("tokens"), Mapping) else {},
                        "ok": c_ok,
                        "interrupted": c_int,
                        "error": c_err,
                        **({"escalation": ce["escalation"]} if isinstance(ce.get("escalation"), Mapping) else {}),
                    }
                },
            }
            if at_tcs:
                ag_step["tool_calls"] = at_tcs
                ag_step["observation"] = {"results": at_obs}
            raw_events.append((c_ts_end, 6, cp_idx * 2 + 1, ag_step))

    raw_events.sort(key=lambda x: (x[0] or "9999", x[1], x[2]))
    if limit > 0:
        raw_events = raw_events[-limit:]

    steps: List[Dict[str, Any]] = []
    for s_idx, (_, _, _, st) in enumerate(raw_events, 1):
        steps.append({"step_id": s_idx, **st})

    diag = _summarize_debug_traces(all_traces)
    created_at = next((st["timestamp"] for st in steps if st.get("timestamp")), _utc_now())
    exported_at = _utc_now()
    scope_lbl = sc_norm or ("default" if is_single else "all")
    traj_seed = json.dumps({"domain": did, "scope": scope_lbl, "created_at": created_at, "steps": len(steps)}, sort_keys=True).encode("utf-8")
    meta: Dict[str, Any] = {
        "record_type": "meta",
        "schema_version": ATIF_SCHEMA_VERSION,
        "document_type": "trajectory",
        "trajectory_id": f"gewu-{alias}-{scope_lbl}-{_sha16(traj_seed)}",
        "session_id": sessions_seen[0] if sessions_seen else f"gewu:{did}:{scope_lbl}",
        "agent": {"name": "GewuKernel", "version": "gewu.kernel/v3", "actors": actors_seen},
        "created_at": created_at,
        "exported_at": exported_at,
        "extensions": {
            "local.gewu.export": {
                "domain": did,
                "cli_alias": alias,
                "scopes": [sc for sc, _ in scope_dirs],
                "skipped_acl_scopes": skipped_acl,
                "sources": src_counts,
                "lineage_roots": lineage_roots,
                "approval_summary": approvals,
                "blind_diversity_summary": blind_div_counts,
                "copilot_summary": copilot_summary,
            },
            "local.gewu.friction": diag,
        },
    }
    clean_meta = _redact(meta, ws_root=ws, vbase=vbase, domain_id=did, cm_mod=cm_mod)
    clean_steps = _redact(steps, ws_root=ws, vbase=vbase, domain_id=did, cm_mod=cm_mod)
    return {
        "meta": clean_meta,
        "steps": clean_steps,
        "domain": did,
        "cli_alias": alias,
        "scope": scope_lbl,
        "sources": src_counts,
        "blind_diversity": blind_div_counts,
        "diagnostics": _redact(diag, ws_root=ws, vbase=vbase, domain_id=did, cm_mod=cm_mod),
    }


def _is_online_managed_domain_dir(d: Path) -> bool:
    if not d.exists() or is_link_or_junction(d) or not d.is_dir():
        return False
    return (
        (d / "DOMAIN.md").exists()
        or (d / "domain.yaml").exists()
        or (d / "blueprint.yaml").exists()
        or (d / "runtime").is_dir()
    )


def _assert_no_output_symlink(cand: Path) -> None:
    abs_p = Path(os.path.abspath(str(cand)))
    if abs_p.exists() and is_link_or_junction(abs_p):
        raise KernelError("E_SYMLINK_REFUSED", "--output 目标路径禁止符号链接", halt=True)
    for anc in abs_p.parents:
        if str(anc) in _OS_MOUNT_SYMLINK_ROOTS:
            continue
        if anc.exists() and is_link_or_junction(anc):
            raise KernelError("E_SYMLINK_REFUSED", f"--output 路径父级禁止符号链接：{anc.name}", halt=True)


def write_atif_output(ws_root: Path, rel_out: str, bundle: Dict[str, Any], *, fmt: str = "jsonl") -> Tuple[str, str, int]:
    ws = ws_root.resolve()
    raw_str = str(rel_out or "").strip()
    if not raw_str:
        raise KernelError("E_FORBIDDEN_OUTPUT_PATH", "--output 输出路径不能为空", halt=True)
    raw_p = Path(raw_str)
    cand = raw_p if raw_p.is_absolute() else (ws / raw_p)
    _assert_no_output_symlink(cand)
    dst = cand.resolve()
    if dst == ws or dst in ws.parents:
        raise KernelError("E_FORBIDDEN_OUTPUT_PATH", "禁止将 ATIF 导出件覆盖工作区根目录或祖先目录", halt=True)

    if ws in dst.parents:
        rel_obj = dst.relative_to(ws)
        norm_rel = rel_obj.as_posix()
        top_seg = rel_obj.parts[0] if rel_obj.parts else ""
        top_dir = ws / top_seg if top_seg else ws
        if (
            top_seg in _FORBIDDEN_WS_TOP_DIRS
            or _is_online_managed_domain_dir(top_dir)
            or norm_rel.startswith(".runtime/identity")
            or any(norm_rel.startswith(px) or f"/{px}" in f"/{norm_rel}" for px in _FORBIDDEN_OUT_PREFIXES)
            or "/runtime/" in f"/{norm_rel}"
        ):
            raise KernelError(
                "E_FORBIDDEN_OUTPUT_PATH",
                f"禁止将 ATIF 导出件写入在线受管业务域、packs/ 或受控空间配置目录：{norm_rel}",
                halt=True,
            )
        dst = assert_within_fence(ws, dst, allow_missing_leaf=True)
        display_path = norm_rel
    else:
        dst_posix = dst.as_posix()
        if any(dst_posix.startswith(spx) for spx in _FORBIDDEN_EXTERNAL_SYS_PREFIXES):
            raise KernelError("E_FORBIDDEN_OUTPUT_PATH", "禁止将 ATIF 导出件写入操作系统受保护目录", halt=True)
        cm_mod = _load_space_mod(ws, "gw_atif_out_cm", "_common.py")
        vbase_ext: Optional[Path] = None
        if cm_mod is not None and hasattr(cm_mod, "resolve_volumes_root"):
            try:
                vbase_ext = Path(cm_mod.resolve_volumes_root(ws, os.environ, str(bundle.get("domain") or ""))).resolve()
            except Exception:  # noqa: BLE001
                vbase_ext = None
        if vbase_ext is not None and (dst == vbase_ext or vbase_ext in dst.parents):
            display_path = f"vol://{dst.relative_to(vbase_ext).as_posix()}"
        else:
            display_path = f"<external-export>/{dst.name}"

    if dst.exists() and is_link_or_junction(dst):
        raise KernelError("E_SYMLINK_REFUSED", "--output 目标路径禁止符号链接", halt=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    records = [bundle["meta"], *bundle["steps"]]
    jsonl_txt = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"
    if fmt == "json":
        payload_txt = json.dumps({"meta": bundle["meta"], "steps": bundle["steps"]}, ensure_ascii=False, indent=2) + "\n"
        atomic_write_text(dst, payload_txt)
        raw_b = payload_txt.encode("utf-8")
    elif fmt == "archive":
        buf = io.BytesIO()
        jsonl_b = jsonl_txt.encode("utf-8")
        manifest_b = (json.dumps({
            "schema_version": ATIF_SCHEMA_VERSION,
            "archive_format": "tar.gz",
            "trajectory_id": bundle["meta"]["trajectory_id"],
            "trajectory_file": "trajectory.atif.jsonl",
            "trajectory_sha256_16": _sha16(jsonl_b),
            "step_count": len(bundle["steps"]),
            "exported_at": bundle["meta"]["exported_at"],
        }, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for arcname, data_b in (("manifest.json", manifest_b), ("trajectory.atif.jsonl", jsonl_b)):
                ti = tarfile.TarInfo(name=arcname)
                ti.size = len(data_b)
                ti.mode = 0o644
                tf.addfile(ti, io.BytesIO(data_b))
        raw_b = buf.getvalue()
        atomic_write_bytes(dst, raw_b)
    else:
        atomic_write_text(dst, jsonl_txt)
        raw_b = jsonl_txt.encode("utf-8")
    return display_path, _sha16(raw_b), len(raw_b)


def _parse_argv(argv: Sequence[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "help": False, "target": "", "scope": "", "output": "", "input": "", "format": "jsonl",
        "trial_dir": "", "include_devlog": True, "include_admin_audit": False, "include_copilot": False,
        "validate": False, "limit": 0, "actor": "", "compact": False,
    }
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        eq = "=" in tok and tok.startswith("--")
        k, v = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, (str(argv[i + 1]) if i + 1 < len(argv) else ""))
        if k in ("-h", "--help"):
            out["help"] = True
            i += 1
            continue
        if k == "--compact":
            out["compact"] = True
            i += 1
            continue
        if k == "--validate":
            out["validate"] = (v.lower() not in ("0", "false", "no", "off")) if eq else True
            i += 1
            continue
        if k == "--include-admin-audit":
            out["include_admin_audit"] = (v.lower() not in ("0", "false", "no", "off")) if eq else True
            i += 1
            continue
        if k == "--include-copilot":
            out["include_copilot"] = (v.lower() not in ("0", "false", "no", "off")) if eq else True
            i += 1
            continue
        if k == "--include-devlog":
            out["include_devlog"] = (v.lower() not in ("0", "false", "no", "off")) if eq else True
            i += 1
            continue
        if k in ("--target", "--scope", "--output", "-o", "--input", "--format", "--trial-dir", "--limit", "--actor", "--trace", "--mount-mode"):
            if not eq and i + 1 >= len(argv):
                raise KernelError("E_MISSING_VALUE", f"参数 '{k}' 缺少取值")
            if k == "--target":
                out["target"] = v
            elif k == "--scope":
                out["scope"] = v
            elif k in ("--output", "-o"):
                out["output"] = v
            elif k == "--input":
                out["input"] = v
            elif k == "--format":
                out["format"] = v.strip().lower()
            elif k == "--trial-dir":
                out["trial_dir"] = v
            elif k == "--actor":
                out["actor"] = v
            elif k == "--limit":
                if not re.fullmatch(r"\d+", v.strip()):
                    raise KernelError("E_INVALID_LIMIT", "--limit 须为非负整数")
                out["limit"] = int(v.strip())
            i += 1 if eq else 2
            continue
        raise KernelError("E_UNKNOWN_FLAG", f"forge trace-export 不支持参数 '{tok}'", recovery=["forge", "trace-export", "--help"])
    if out["format"] not in ("jsonl", "json", "archive"):
        raise KernelError("E_INVALID_FORMAT", f"不支持的导出格式 '{out['format']}'（可选：jsonl | json | archive）")
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_argv = list(argv if argv is not None else _sys.argv[1:])
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or _FG_ROOT.parent).resolve()
    try:
        opts = _parse_argv(raw_argv)
        if opts["help"]:
            payload: Dict[str, Any] = {
                "ok": True, "guard": "READ_ONLY", "domain": "GewuForge", "action": "trace-export",
                "usage": "./gewu.command forge trace-export --target <Domain> [--scope <ScopeID>] [--output <rel_path>] [--format jsonl|json|archive] [--validate] [--input <rel_path>] [--include-admin-audit] [--include-copilot] [--limit N]",
                "schema_version": ATIF_SCHEMA_VERSION,
            }
            _sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=None if opts["compact"] else 2) + "\n")
            return 0
        if opts["input"] and not opts["target"]:
            val_res = validate_atif_file(ws_root, opts["input"])
            if not val_res["ok"]:
                raise KernelError("E_ATIF_SCHEMA_INVALID", "ATIF v2.0 轨迹校验未通过：" + "；".join(val_res["errors"][:5]), extra={"validation": val_res})
            res_v = {
                "ok": True, "guard": "READ_ONLY", "domain": "GewuForge", "action": "trace-export",
                "data": {"mode": "validate_file", "input": opts["input"], "validation": val_res},
                "capsule": {"tag": "[READ_ONLY]", "summary": f"ATIF v2.0 文件校验通过（{val_res['step_count']} 步，0 错误）", "orbit_next": []},
            }
            _sys.stdout.write(json.dumps(res_v, ensure_ascii=False, indent=None if opts["compact"] else 2) + "\n")
            return 0
        if opts["output"] and str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() == "ro":
            raise KernelError("E_READONLY_MOUNT", "当前为只读（ro）挂载，拒绝写入 --output 文件；请省略 --output 执行只读预览", halt=True)
        bundle = export_domain_atif(
            ws_root,
            target_domain=opts["target"],
            scope=opts["scope"],
            trial_dir=opts["trial_dir"],
            include_devlog=opts["include_devlog"],
            include_admin_audit=opts["include_admin_audit"],
            include_copilot=opts["include_copilot"],
            limit=opts["limit"],
            actor=opts["actor"],
        )
        val_bundle = validate_atif_records([bundle["meta"], *bundle["steps"]])
        if opts["validate"] and not val_bundle["ok"]:
            raise KernelError("E_ATIF_SCHEMA_INVALID", "导出 ATIF v2.0 轨迹自检未通过：" + "；".join(val_bundle["errors"][:5]), extra={"validation": val_bundle})
        out_info: Optional[Dict[str, Any]] = None
        if opts["output"]:
            rel_p, sha16, nbytes = write_atif_output(ws_root, opts["output"], bundle, fmt=opts["format"])
            out_info = {"path": rel_p, "format": opts["format"], "sha256_16": sha16, "bytes": nbytes}
        gtag = "DELIVERY_GATE" if out_info else "READ_ONLY"
        res: Dict[str, Any] = {
            "ok": True,
            "guard": gtag,
            "domain": "GewuForge",
            "scope": bundle["scope"],
            "action": "trace-export",
            "data": {
                "schema_version": ATIF_SCHEMA_VERSION,
                "target_domain": bundle["domain"],
                "trajectory_id": bundle["meta"]["trajectory_id"],
                "step_count": len(bundle["steps"]),
                "sources": bundle["sources"],
                "blind_diversity": bundle["blind_diversity"],
                "validation": val_bundle,
                "meta": bundle["meta"],
                **({"output": out_info} if out_info else {"preview_steps": bundle["steps"][-10:]}),
            },
            "capsule": {
                "tag": f"[{gtag}]",
                "summary": f"已归并 {bundle['domain']}/{bundle['scope']} ATIF v2.0 轨迹（{len(bundle['steps'])} 步，sources={bundle['sources']}，schema_ok={val_bundle['ok']}）"
                + (f" 并导出至 {out_info['path']}（{out_info['bytes']} B）" if out_info else "（只读预览，传 --output 可落盘）"),
                "orbit_next": [f"./gewu.command {bundle['cli_alias']} ops --mode debug-trace" + ("" if bundle["scope"] == "all" else f" --scope {bundle['scope']}")],
            },
        }
        _sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=None if opts["compact"] else 2) + "\n")
        return 0
    except KernelError as exc:
        err = {
            "ok": False, "guard": "GUARD: HALTED" if exc.halt else "GUARD: PARAM_FIX", "status": "GUARD: HALTED" if exc.halt else "GUARD: PARAM_FIX",
            "domain": "GewuForge", "action": "trace-export", "error_code": exc.code, "message": exc.message,
            **exc.extra,
            **({"recovery_argv": exc.recovery} if exc.recovery else {}),
        }
        _sys.stdout.write(json.dumps(err, ensure_ascii=False, indent=2) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
