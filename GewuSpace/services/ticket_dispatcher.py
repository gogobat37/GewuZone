#!/usr/bin/env python3
"""Declarative GewuTicket Async Dispatcher Slot (Hermes / OpenClaw integration, disabled by default).

Batch 4 (SYS-Track-C) pre-wired slot (Python 3.9+ stdlib only, Calibration C6 compliant):
- Reads `<overlay_root>/dispatchers.yaml` (default `enabled: false`).
- Aligns strictly with live GewuTicket object types: `PROC` (`proc_ticket`) & `DLV` (`dlv_ticket`).
- Enforces three anti-runaway iron laws:
  1. Human-Ignited Dispatch: ONLY fires when human approves `pre_review_status == "approved"` via WebOS App 2.
  2. Minimal `write_scope` Scoped CLI Token: issues a time-bounded random token stored in
     `<runtime_root>/scoped-tokens.json` (0600) bound strictly to the ticket's `write_scope`
     (checked at `:18765` daemon; out-of-scope writes return `E_TOKEN_SCOPE_DENIED`).
  3. No Self-Spawning Loop: scoped tokens can NEVER call `approve-ticket` or auto-approve child tickets.
- Loopback/host-gateway SSRF guard: webhook endpoints must target `127.0.0.1`, `localhost`, or `host.docker.internal`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse

DISPATCHER_SCHEMA = "gewu.dispatcher/v1"
ALLOWED_TICKET_TYPES = frozenset({"proc_ticket", "dlv_ticket", "PROC", "DLV"})
_ALLOWED_WEBHOOK_HOSTS = frozenset({"127.0.0.1", "localhost", "host.docker.internal"})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def parse_dispatchers_yaml(text: str) -> Dict[str, Any]:
    """Minimal stdlib YAML parser for `.gewu/dispatchers.yaml`."""
    enabled = False
    workers: List[Dict[str, Any]] = []
    cur_w: Optional[Dict[str, Any]] = None
    in_trig = False

    for raw in text.replace("\r\n", "\n").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        line = raw
        if "#" in line and not ('"' in line or "'" in line):
            line = line.split("#", 1)[0].rstrip()
        indent = len(line) - len(line.lstrip(" "))
        st = line.strip()

        if indent == 0:
            in_trig = False
            if st.startswith("enabled:"):
                enabled = st.split(":", 1)[1].strip().lower() in ("true", "1", "yes", "on")
            continue

        if st.startswith("- ") and indent <= 4:
            cur_w = {"trigger_on": {}}
            workers.append(cur_w)
            in_trig = False
            rest = st[2:].strip()
            if ":" in rest:
                k, v = rest.split(":", 1)
                cur_w[k.strip()] = v.strip().strip('"').strip("'")
            continue

        if cur_w is not None and ":" in st:
            k, v = st.split(":", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k == "trigger_on" and not v:
                in_trig = True
                continue
            if in_trig and indent >= 6:
                cur_w["trigger_on"][k] = v
            else:
                in_trig = False
                if k == "timeout_sec" and v.isdigit():
                    cur_w[k] = int(v)
                else:
                    cur_w[k] = v

    return {"schema_version": DISPATCHER_SCHEMA, "enabled": enabled, "workers": workers}


def load_dispatchers_config(overlay_root: Path) -> Dict[str, Any]:
    p = overlay_root / "dispatchers.yaml"
    if not p.is_file() or _is_link(p):
        return {"schema_version": DISPATCHER_SCHEMA, "enabled": False, "workers": []}
    try:
        return parse_dispatchers_yaml(p.read_text("utf-8-sig", errors="replace"))
    except OSError:
        return {"schema_version": DISPATCHER_SCHEMA, "enabled": False, "workers": []}


def _scoped_tokens_path(runtime_root: Path) -> Path:
    return runtime_root / "scoped-tokens.json"


def _load_tokens(runtime_root: Path) -> Dict[str, Dict[str, Any]]:
    p = _scoped_tokens_path(runtime_root)
    if not p.is_file() or _is_link(p):
        return {}
    try:
        obj = json.loads(p.read_text("utf-8"))
        toks = obj.get("tokens") if isinstance(obj, dict) else {}
        return dict(toks) if isinstance(toks, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_tokens(runtime_root: Path, tokens: Mapping[str, Any]) -> None:
    runtime_root.mkdir(parents=True, exist_ok=True)
    p = _scoped_tokens_path(runtime_root)
    if p.exists() and _is_link(p):
        return
    now_dt = _utc_now()
    live_tokens: Dict[str, Any] = {}
    for k, rec in tokens.items():
        if not isinstance(rec, Mapping):
            continue
        try:
            exp_dt = datetime.fromisoformat(str(rec.get("expires_at") or "").replace("Z", "+00:00"))
            if exp_dt > now_dt:
                live_tokens[str(k)] = dict(rec)
        except ValueError:
            continue
    fd, tmp = tempfile.mkstemp(prefix=".stok-", suffix=".tmp", dir=str(runtime_root))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(json.dumps({"schema": "gewu.scoped-tokens/v1", "tokens": live_tokens}, ensure_ascii=False, indent=2) + "\n")
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


import posixpath
import re
import threading

_TOKENS_LOCK = threading.Lock()

_FORBIDDEN_SCOPED_ROOT_CMDS = frozenset({
    "space", "pkg", "admin", "acl", "identity-mode", "volumes",
    "web", "mcp", "daemon", "pack", "peer", "service",
    "checkin", "checkout", "roster",
})
_READONLY_SCOPED_SUBCMDS = frozenset({
    "status", "describe", "query", "search", "capabilities",
    "list", "get", "show", "whoami", "list-domains", "help", "-h", "--help",
})
_DOMAIN_ALIAS_TO_VOL = {
    "research": "GewuResearch-data",
    "gewuresearch": "GewuResearch-data",
    "atlas": "GewuResearch-data",
    "gewuatlas": "GewuResearch-data",
    "product": "GewuProduct-data",
    "gewuproduct": "GewuProduct-data",
    "ticket": "GewuTicket-data",
    "gewuticket": "GewuTicket-data",
    "audit": "GewuAudit-data",
    "gewuaudit": "GewuAudit-data",
    "forge": "GewuForge-data",
    "gewuforge": "GewuForge-data",
    "semc": "GewuCompile-data",
    "gewucompile": "GewuCompile-data",
}
_APPROVE_STDIN_OR_ARG_RE = re.compile(
    r"pre_review_status[\"']?\s*(?:=|:)\s*[\"']?(?:approved|rejected)\b",
    re.IGNORECASE,
)
_RESERVED_HUMAN_ACTOR_RE = re.compile(
    r"(?:--actor|--by)(?:\s+|=)[\"']?(?:user|human|admin|owner|root)\b",
    re.IGNORECASE,
)
_FORGED_CREATED_BY_RE = re.compile(
    r"created_by[\"']?\s*(?:=|:)\s*[\"']?(?:user|human|admin|superadmin|owner|root)\b",
    re.IGNORECASE,
)


def _extract_attach_path(raw_val: str) -> str:
    val = str(raw_val or "").strip()
    if "=" in val and not val.startswith(("/", "./", "../")):
        left, right = val.split("=", 1)
        if left and "/" not in left and "\\" not in left:
            return right.strip()
    return val


def issue_scoped_token(
    runtime_root: Path,
    *,
    ticket_id: str,
    worker_id: str,
    write_scope: Sequence[str],
    ttl_sec: int = 3600,
) -> Dict[str, Any]:
    tok = "gwsc_" + secrets.token_hex(24)
    exp = _utc_now() + timedelta(seconds=max(60, min(86400, int(ttl_sec))))
    # Always allow writing the ticket's own workbench dir + explicit declared write_scope
    norm_scopes = sorted({
        str(s).strip().strip("/")
        for s in [*write_scope, f"60-workbench/wb-{ticket_id}"]
        if str(s).strip()
    })
    rec = {
        "ticket_id": ticket_id,
        "worker_id": worker_id,
        "write_scope": norm_scopes,
        "issued_at": _utc_iso(),
        "expires_at": _utc_iso(exp),
        "allow_approve_ticket": False,
    }
    with _TOKENS_LOCK:
        toks = _load_tokens(runtime_root)
        toks[tok] = rec
        _save_tokens(runtime_root, toks)
    return {"token": tok, **rec}


def verify_scoped_token_action(
    runtime_root: Path,
    token: str,
    *,
    argv: Sequence[str],
    target_paths: Sequence[str] = (),
    stdin_text: str = "",
) -> Tuple[bool, str, str]:
    """Validate scoped worker token on `:18765` daemon: enforce TTL, no self-approve & write_scope fence."""
    raw = str(token or "").strip()
    if not raw.startswith("gwsc_"):
        return False, "E_INVALID_SCOPED_TOKEN", "非法的受限工单令牌"
    toks = _load_tokens(runtime_root)
    rec: Optional[Dict[str, Any]] = None
    for k, v in toks.items():
        if hmac.compare_digest(k, raw):
            rec = v
            break
    if rec is None:
        return False, "E_INVALID_SCOPED_TOKEN", "受限工单令牌不存在或已吊销"
    try:
        exp_dt = datetime.fromisoformat(str(rec.get("expires_at") or "").replace("Z", "+00:00"))
        if _utc_now() > exp_dt:
            return False, "E_SCOPED_TOKEN_EXPIRED", "受限工单令牌已过期"
    except ValueError:
        return False, "E_INVALID_SCOPED_TOKEN", "受限工单令牌过期时间损坏"

    str_argv = [str(a) for a in argv]
    clean_args = [a.strip() for a in str_argv if a.strip()]
    pos_args = [a for a in clean_args if not a.startswith("-")]
    if pos_args and pos_args[0].lower() in _FORBIDDEN_SCOPED_ROOT_CMDS:
        return False, "E_TOKEN_SCOPE_DENIED", f"受限工单令牌禁止调用高权控制面指令：{pos_args[0]}"

    # Iron law 3: never allow approving tickets, signing gates, or spoofing human actors via argv or stdin
    joined_raw = " ".join(str_argv)
    joined_low = joined_raw.lower()
    combined_payload = f"{joined_raw}\n{stdin_text or ''}"
    if (
        "approve-ticket" in joined_low
        or "human-signoff" in joined_low
        or "--admin-override" in joined_low
        or "--admin-token" in joined_low
        or _APPROVE_STDIN_OR_ARG_RE.search(combined_payload)
        or _FORGED_CREATED_BY_RE.search(combined_payload)
        or _RESERVED_HUMAN_ACTOR_RE.search(joined_raw)
        or (len(pos_args) >= 3 and pos_args[1].lower() == "gate" and pos_args[2].lower() in ("signoff", "approve", "human-signoff"))
    ):
        return False, "E_SCOPED_TOKEN_APPROVE_FORBIDDEN", "后台自治 Agent 临时令牌禁止审批工单、签批门禁或冒用人类超管身份（防自我裂变铁律）"

    raw_allowed = [posixpath.normpath(str(s).strip().replace("\\", "/")).strip("/") for s in (rec.get("write_scope") or []) if str(s).strip()]
    allowed = [(sc[len("volumes/"):] if sc.startswith("volumes/") else sc) for sc in raw_allowed]

    collected_targets: List[str] = [str(tp) for tp in target_paths]
    scope_vals: List[str] = []
    for idx_a, a_tok in enumerate(str_argv):
        if a_tok in ("--body-file", "--ingest-from", "--in", "--from", "--output", "-o") and idx_a + 1 < len(str_argv):
            collected_targets.append(str_argv[idx_a + 1])
        elif a_tok == "--attach" and idx_a + 1 < len(str_argv):
            collected_targets.append(_extract_attach_path(str_argv[idx_a + 1]))
        elif a_tok == "--batch" and idx_a + 1 < len(str_argv) and str_argv[idx_a + 1].strip() != "-":
            collected_targets.append(str_argv[idx_a + 1])
        elif a_tok in ("--scope", "--project") and idx_a + 1 < len(str_argv):
            scope_vals.append(str_argv[idx_a + 1].strip())
        elif a_tok.startswith(("--body-file=", "--ingest-from=", "--in=", "--from=", "--output=")):
            collected_targets.append(a_tok.split("=", 1)[1])
        elif a_tok.startswith("--attach="):
            collected_targets.append(_extract_attach_path(a_tok.split("=", 1)[1]))
        elif a_tok.startswith("--batch="):
            b_val = a_tok.split("=", 1)[1].strip()
            if b_val and b_val != "-":
                collected_targets.append(b_val)
        elif a_tok.startswith(("--scope=", "--project=")):
            scope_vals.append(a_tok.split("=", 1)[1].strip())

    checked_nonempty_target = False
    for tp in collected_targets:
        raw_tp = str(tp or "").strip().replace("\\", "/")
        if not raw_tp:
            continue
        checked_nonempty_target = True
        if raw_tp.startswith("/") or ".." in raw_tp.split("/"):
            return False, "E_TOKEN_SCOPE_DENIED", f"目标路径禁止绝对路径或父级遍历：{raw_tp}"
        clean_tp = posixpath.normpath(raw_tp).strip("/")
        if clean_tp in ("", ".") or clean_tp.startswith(".."):
            return False, "E_TOKEN_SCOPE_DENIED", f"目标路径非法：{raw_tp}"
        if clean_tp.startswith("volumes/"):
            clean_tp = clean_tp[len("volumes/"):]
        if not any(clean_tp == sc or clean_tp.startswith(sc + "/") for sc in allowed):
            return False, "E_TOKEN_SCOPE_DENIED", f"越出工单 {rec.get('ticket_id')} 授权 write_scope（允许：{allowed}，目标：{clean_tp}）"

    # Enforce write_scope on mutating domain commands even when no file path flag was supplied
    if pos_args:
        if len(pos_args) >= 2 and pos_args[0].lower() not in _READONLY_SCOPED_SUBCMDS:
            dom_key = pos_args[0].lower()
            sub_cmd = pos_args[1].lower()
        else:
            dom_key = ""
            sub_cmd = pos_args[0].lower()
        if sub_cmd not in _READONLY_SCOPED_SUBCMDS:
            dom_vol = _DOMAIN_ALIAS_TO_VOL.get(dom_key, "")
            if not dom_vol and dom_key:
                dom_vol = f"{pos_args[0]}-data" if not pos_args[0].endswith("-data") else pos_args[0]
            eff_scopes = [s for s in scope_vals if s] or ["default"]
            for sc_raw in eff_scopes:
                sc_norm = sc_raw.replace("\\", "/").strip("/")
                if not sc_norm or ".." in sc_norm.split("/"):
                    return False, "E_TOKEN_SCOPE_DENIED", f"非法任务作用域：{sc_raw}"
                cands = [sc_norm]
                if dom_vol:
                    cands.extend([
                        f"{dom_vol}/{sc_norm}",
                        f"{dom_vol}/50-projects/{sc_norm}",
                        f"{dom_vol}/10-inbox/{sc_norm}",
                    ])
                explicit_allowed = [
                    al for al in allowed
                    if not al.startswith("60-workbench/wb-") or sc_norm == al or sc_norm.startswith(al + "/")
                ]
                matched_scope = False
                for al in explicit_allowed:
                    al_low = al.lower()
                    if dom_vol and al_low == dom_vol.lower():
                        matched_scope = True
                        break
                    for cand in cands:
                        c_low = cand.lower()
                        if c_low == al_low or c_low.startswith(al_low + "/"):
                            matched_scope = True
                            break
                    if matched_scope:
                        break
                if not matched_scope:
                    return False, "E_TOKEN_SCOPE_DENIED", f"写操作作用域 '{dom_vol or dom_key}:{sc_norm}' 越出工单 {rec.get('ticket_id')} 授权 write_scope（允许：{allowed}）"

    return True, "", str(rec.get("worker_id") or "")


def maybe_dispatch_on_human_approval(
    overlay_root: Path,
    runtime_root: Path,
    ticket_meta: Mapping[str, Any],
    *,
    ticket_body: str = "",
) -> Dict[str, Any]:
    """Called strictly after human clicks `[批准前置审阅]` in WebOS App 2."""
    cfg = load_dispatchers_config(overlay_root)
    if not cfg.get("enabled"):
        return {"schema": DISPATCHER_SCHEMA, "dispatched": False, "reason": "dispatcher_disabled"}

    tid = str(ticket_meta.get("id") or "").strip()
    ot = str(ticket_meta.get("object_type") or ticket_meta.get("category") or "").strip()
    pre_st = str(ticket_meta.get("pre_review_status") or "").strip().lower()
    assignee = str(ticket_meta.get("to_agent") or "").strip()

    # Iron law 1: ONLY fire when pre_review_status == approved AND object_type in PROC/DLV
    if pre_st != "approved":
        return {"schema": DISPATCHER_SCHEMA, "dispatched": False, "reason": "pre_review_not_approved"}
    if ot not in ALLOWED_TICKET_TYPES:
        return {"schema": DISPATCHER_SCHEMA, "dispatched": False, "reason": f"unsupported_object_type:{ot}"}

    matched = None
    for w in (cfg.get("workers") or []):
        if not isinstance(w, Mapping):
            continue
        wid = str(w.get("worker_id") or "").strip()
        if wid and wid.casefold() == assignee.casefold():
            trig = w.get("trigger_on") if isinstance(w.get("trigger_on"), Mapping) else {}
            want_ot = str(trig.get("object_type") or "").strip()
            if want_ot and want_ot.casefold() not in (ot.casefold(), f"{ot.lower()}_ticket"):
                if not (want_ot.upper() == "PROC" and ot == "proc_ticket") and not (want_ot.upper() == "DLV" and ot == "dlv_ticket"):
                    continue
            matched = w
            break

    if matched is None:
        return {"schema": DISPATCHER_SCHEMA, "dispatched": False, "reason": f"no_worker_for_assignee:{assignee}"}

    raw_ep = str(matched.get("endpoint") or "").strip()
    if not raw_ep:
        return {"schema": DISPATCHER_SCHEMA, "dispatched": False, "reason": "empty_endpoint"}
    url_s = raw_ep if "://" in raw_ep else f"http://{raw_ep}"
    parsed = urlparse(url_s)
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme not in ("http", "https") or host not in _ALLOWED_WEBHOOK_HOSTS:
        return {"schema": DISPATCHER_SCHEMA, "dispatched": False, "error_code": "E_DISPATCHER_ENDPOINT_FORBIDDEN", "reason": f"endpoint host '{host}' not in loopback/host-gateway allowlist"}

    w_scope = ticket_meta.get("write_scope")
    scopes_list = [str(x) for x in w_scope] if isinstance(w_scope, list) else ([str(w_scope)] if w_scope else [])
    ttl = int(matched.get("timeout_sec") or 3600)
    scoped = issue_scoped_token(runtime_root, ticket_id=tid, worker_id=str(matched["worker_id"]), write_scope=scopes_list, ttl_sec=ttl)

    rpc_port = 18765
    try:
        gewud_reg = runtime_root / "services" / "gewud.json"
        if gewud_reg.is_file() and not _is_link(gewud_reg):
            reg_obj = json.loads(gewud_reg.read_text(encoding="utf-8"))
            cand_port = int(reg_obj.get("rpc_port") or 0)
            if 1 <= cand_port <= 65535:
                rpc_port = cand_port
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass

    envelope = {
        "schema": DISPATCHER_SCHEMA,
        "event": "ticket.dispatched",
        "ticket_id": tid,
        "object_type": ot,
        "worker_id": str(matched["worker_id"]),
        "write_scope": scoped["write_scope"],
        "scoped_cli_token": scoped["token"],
        "expires_at": scoped["expires_at"],
        "rpc_endpoint": f"http://127.0.0.1:{rpc_port}/v1/cli-rpc",
        "body_preview": ticket_body[:2000],
    }

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    body_b = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
    conn: Optional[http.client.HTTPConnection] = None
    try:
        conn = http.client.HTTPSConnection(host, port, timeout=5) if parsed.scheme == "https" else http.client.HTTPConnection(host, port, timeout=5)
        conn.request("POST", path, body=body_b, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        resp_body = resp.read().decode("utf-8", errors="replace")[:400]
        return {
            "schema": DISPATCHER_SCHEMA,
            "dispatched": 200 <= resp.status < 300,
            "http_status": resp.status,
            "worker_id": str(matched["worker_id"]),
            "ticket_id": tid,
            "write_scope": scoped["write_scope"],
            "token_prefix": scoped["token"][:12],
            "response_preview": resp_body,
        }
    except (OSError, http.client.HTTPException) as exc:
        return {
            "schema": DISPATCHER_SCHEMA,
            "dispatched": False,
            "error_code": "E_DISPATCHER_UNREACHABLE",
            "worker_id": str(matched["worker_id"]),
            "ticket_id": tid,
            "message": str(exc),
        }
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
