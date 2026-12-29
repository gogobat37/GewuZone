"""GewuForge sandbox live-trial subsystem (`./gewu.command forge trial`).

Lifecycle for testing a sandbox domain (`vol://GewuForge/<scope>/G03-sandbox/<sb>/domain_pkg`) directly inside the workspace:
1. `start` (default with `--target`): sets up isolated `G03-sandbox/<sb>/trial_data/<Domain>-data/` with `debug-trace` ON,
   initializes Companion episode recording, exposes sandbox `AGENTS.md` block to root `AGENTS.md` and `skills/*` to
   `.agents/skills/`, and registers `.runtime/trial-mounts/<alias>.json` so workspace Agents can run `./gewu.command <alias> ...`.
2. Automatic + Instructed Recording (`record` / `status` / `step-report` / `rollback`): automatically harvests CLI/gate
   frictions (`GUARD: PARAM_FIX`, `DELIVERY_GATE` blocks, blind-review `revise`) from `trace-debug.jsonl` & review logs,
   and records user/Agent issues, corrections, checkpoints, artifacts & suggestions into both Companion and `diag-feedback.jsonl`.
3. `teardown` (`stop` / `unmount` / `finish`): cleanly removes the exposed `AGENTS.md` block, skill links (restoring any
   shadowed online domain links), and `.runtime/trial-mounts/` routing state while preserving recorded signals for `forge optimize`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from kernel.cli import _read_trace_entries, _summarize_debug_traces
from kernel.codec import sha256_16
from kernel.schema import load_and_lint_domain
from kernel.store import COLD_STATUSES, IDStore, KernelError, assert_within_fence, atomic_write_text, is_link_or_junction, utc_now_iso

_TRIAL_MOUNT_SCHEMA = "gewu.trial-mount/v1"
_NON_SHADOWABLE_ALIASES = frozenset({
    "forge", "audit", "space", "pkg", "volumes", "whoami", "checkin", "admin", "acl", "identity-mode",
    "list-domains", "peer-call", "status", "put", "query", "search", "trash", "gate", "ops", "capabilities", "help",
})
_TRIAL_SUBMODES = frozenset({
    "start", "mount", "setup",
    "record", "note", "answer",
    "status",
    "step-report",
    "rollback",
    "teardown", "stop", "unmount", "finish", "clean",
    "diagnose", "interactive",
})
_TRIAL_BOOL_FLAGS = frozenset({
    "--from-online", "--reset-data", "--purge-trial-data", "--all", "--allow-shadow", "--force", "--compact",
    "--signoff", "--accepted", "--diagnose", "--self", "-h", "--help",
})
_FEEDBACK_TARGETS = frozenset({
    "skills_and_rubric_terminal",
    "upstream_schema_and_gate",
    "rubric_and_hook",
    "simplify_transitions_and_gates",
    "schema_meta_and_skill",
    "gates_and_dicts",
    "custom_mof",
})
_VALID_EVAL_BUCKETS = frozenset({"induction", "validation", "adversarial", "long_tail"})
_STEP_CONTROLS: Tuple[Dict[str, str], ...] = (
    {"key": "A", "action": "continue", "label": "继续下一步"},
    {"key": "B", "action": "record_suggestion", "label": "记录问题或优化建议后继续"},
    {"key": "C", "action": "rollback_step", "label": "回退到指定检查点重跑"},
    {"key": "D", "action": "teardown_and_optimize", "label": "结束试车拆除环境并移交 forge optimize"},
)


def _mounts_dir(ws_root: Path) -> Path:
    rt = ws_root.resolve() / ".runtime"
    if rt.exists() and is_link_or_junction(rt):
        raise KernelError("E_SYMLINK_REFUSED", ".runtime 目录禁止为符号链接", halt=True)
    mdir = rt / "trial-mounts"
    if mdir.exists() and is_link_or_junction(mdir):
        raise KernelError("E_SYMLINK_REFUSED", ".runtime/trial-mounts 目录禁止为符号链接", halt=True)
    return mdir


def is_trial_readonly_argv(argv: Sequence[str]) -> bool:
    sub = ""
    has_target = False
    has_write_hint = False
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if tok == "--":
            break
        if tok in ("-h", "--help"):
            return True
        if tok in _TRIAL_BOOL_FLAGS:
            if tok in ("--all", "--reset-data", "--purge-trial-data", "--diagnose"):
                has_write_hint = True
            i += 1
            continue
        eq = "=" in tok and tok.startswith("--")
        flag = tok.split("=", 1)[0] if eq else tok
        val = tok.split("=", 1)[1] if eq else (str(argv[i + 1]) if i + 1 < len(argv) else "")
        if flag == "--mode":
            sub = val.strip().lower()
        elif flag == "--target" and val.strip():
            has_target = True
        elif flag in ("--note", "--summary", "--answer", "--rollback", "--to", "--segment", "--paths", "--checkpoints"):
            has_write_hint = True
        if tok.startswith("--"):
            i += 1 if eq else 2
            continue
        if not sub:
            sub = tok.strip().lower()
        i += 1
    if sub:
        return sub == "status"
    return (not has_target) and (not has_write_hint)


def _parse_trial_argv(argv: Sequence[str]) -> Tuple[str, Dict[str, Any]]:
    allowed = {
        "--mode", "--target", "--alias", "--scope", "--sandbox", "--test-scope", "--rehearsal", "--mount-mode", "--actor", "--trace",
        "--from-online", "--reset-data", "--purge-trial-data", "--all", "--allow-shadow", "--force", "--compact",
        "--note", "--summary", "--kind", "--bucket", "--checkpoint", "--choice", "--feedback-target", "--answer", "--item-id",
        "--episode", "--stage", "--modalities", "--source-file", "--object-hint", "--role", "--fields",
        "--rule-kind", "--must-contain", "--forbid-words", "--signoff", "--accepted", "--body-file",
        "--tool-hint", "--io-mode", "--batch", "--by",
        "--step-id", "--to", "--rollback",
        "--self", "--self-scenario", "--diagnose", "--paths", "--segment", "--checkpoints", "--restore-sandbox",
        "-h", "--help",
    }
    opts: Dict[str, Any] = {}
    pos: List[str] = []
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if not tok.startswith("-"):
            pos.append(tok)
            i += 1
            continue
        eq = "=" in tok and tok.startswith("--")
        flag, val = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, "")
        if flag not in allowed:
            raise KernelError("E_UNKNOWN_FLAG", f"未知沙盘试车参数 '{flag}'", recovery=["forge", "trial", "--help"])
        key = flag.lstrip("-").replace("-", "_")
        if flag in _TRIAL_BOOL_FLAGS:
            opts[key] = (val.strip().lower() not in ("0", "false", "no", "off")) if eq else True
            i += 1
            continue
        if eq:
            opts[key] = val
            i += 1
        else:
            if i + 1 >= len(argv):
                raise KernelError("E_MISSING_FLAG_VALUE", f"参数 '{flag}' 缺少取值")
            opts[key] = str(argv[i + 1])
            i += 2

    if opts.get("help") or opts.get("h"):
        return "help", {"allowed_flags": sorted(allowed)}

    raw_mode = str(opts.get("mode") or "").strip().lower()
    pos_sub = pos[0].strip().lower() if pos else ""
    if pos_sub and raw_mode and pos_sub != raw_mode:
        raise KernelError("E_CONFLICTING_MODE", f"位置子命令 '{pos[0]}' 与 --mode '{opts['mode']}' 冲突")
    if len(pos) > (0 if raw_mode else 1):
        extra_p = pos[0] if raw_mode else pos[1]
        raise KernelError("E_UNEXPECTED_ARG", f"未知试车位置参数 '{extra_p}'", recovery=["forge", "trial", "--help"])

    sub = raw_mode or pos_sub
    if sub in ("standard", "full", "certify"):
        tgt = str(opts.get("target") or "<Domain>").strip()
        raise KernelError(
            "E_USE_CERTIFY",
            f"机器出厂量化认证已独立为 ./gewu.command forge certify --target {tgt}；forge trial 专用于沙盘环境挂载试车、问题记录与环境拆除",
            recovery=["forge", "certify", "--target", tgt],
        )
    if not sub:
        if opts.get("diagnose") or opts.get("segment") or opts.get("paths") or opts.get("checkpoints") or opts.get("restore_sandbox"):
            sub = "diagnose"
        elif opts.get("rollback"):
            sub = "rollback"
        elif opts.get("answer") or opts.get("note") or opts.get("summary") or opts.get("kind") or opts.get("batch"):
            sub = "record"
        elif opts.get("all"):
            sub = "teardown"
        elif opts.get("target"):
            sub = "start"
        else:
            sub = "status"

    if sub not in _TRIAL_SUBMODES:
        raise KernelError(
            "E_INVALID_TRIAL_MODE",
            f"未知沙盘试车子命令 '{sub}'（可选：start | record | status | step-report | rollback | teardown；出厂认证请用 forge certify）",
            recovery=["forge", "trial", "status"],
        )
    canon = {
        "mount": "start",
        "setup": "start",
        "note": "record",
        "answer": "record",
        "stop": "teardown",
        "unmount": "teardown",
        "finish": "teardown",
        "clean": "teardown",
        "interactive": "diagnose",
    }.get(sub, sub)
    return canon, opts


def list_active_trial_mounts(ws_root: Path) -> List[Dict[str, Any]]:
    ws_res = ws_root.resolve()
    rt_dir = ws_res / ".runtime"
    mdir = rt_dir / "trial-mounts"
    if not mdir.is_dir() or is_link_or_junction(rt_dir) or is_link_or_junction(mdir):
        return []
    key_p = rt_dir / "forge-seal.key"
    if not key_p.is_file() or is_link_or_junction(key_p):
        return []
    try:
        seal_key = key_p.read_text("utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return []
    if len(seal_key) < 32:
        return []
    out: List[Dict[str, Any]] = []
    for fp in sorted(mdir.glob("*.json")):
        if not fp.is_file() or is_link_or_junction(fp):
            continue
        try:
            obj = json.loads(fp.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(obj, dict) or obj.get("schema") != _TRIAL_MOUNT_SCHEMA:
            continue
        did = str(obj.get("domain_id") or "").strip()
        al = str(obj.get("cli_alias") or "").strip().lower()
        fsc = str(obj.get("forge_scope") or "").strip()
        sb = str(obj.get("sandbox_id") or "").strip()
        fw = str(obj.get("firmware_files_sha16") or "").strip()
        shadow = bool(obj.get("shadowing_online") is True)
        mseal = str(obj.get("mount_seal") or "").strip().lower()
        if not (did and al and fsc and sb and fw and re.fullmatch(r"[0-9a-f]{64}", mseal)):
            continue
        exp_mseal = hmac.new(
            seal_key.encode("utf-8"),
            f"trial-mount/v1:{did}:{al}:{fsc}:{sb}:{fw}:{'1' if shadow else '0'}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(mseal, exp_mseal):
            continue
        out.append(obj)
    return out


def _find_mount(ws_root: Path, selector: str) -> Optional[Dict[str, Any]]:
    key = str(selector or "").strip().casefold()
    if not key:
        return None
    for m in list_active_trial_mounts(ws_root):
        if key in {str(m.get("domain_id") or "").casefold(), str(m.get("cli_alias") or "").casefold(), str(m.get("forge_scope") or "").casefold()}:
            return m
    return None


def _resolve_target_domain_name(ws_root: Path, engine_mod: Any, raw_target: str) -> str:
    tok = str(raw_target or "").strip()
    if not tok:
        return ""
    m = _find_mount(ws_root, tok)
    if m:
        return str(m["domain_id"])
    lo = tok.casefold()
    if ws_root.is_dir():
        for ch in sorted(ws_root.iterdir()):
            if not ch.is_dir() or ch.name.startswith(".") or is_link_or_junction(ch):
                continue
            dmd = ch / "DOMAIN.md"
            if not dmd.is_file() or is_link_or_junction(dmd):
                continue
            hdr = dmd.read_text("utf-8", errors="ignore")[:1500]
            m_id = re.search(r'^\s*domain_id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)
            m_al = re.search(r'^\s*cli_alias\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)
            did = m_id.group(1).strip() if m_id else ch.name
            al = m_al.group(1).strip() if m_al else ch.name.lower()
            if lo in (ch.name.casefold(), did.casefold(), al.casefold()):
                return did
    forge_vol = engine_mod._resolve_configured_vbase(ws_root, "GewuForge") / "GewuForge-data"
    if forge_vol.is_dir() and not is_link_or_junction(forge_vol):
        for sc_d in sorted(forge_vol.iterdir(), key=lambda p: p.name, reverse=True):
            if not sc_d.is_dir() or sc_d.name.startswith((".", "_")) or is_link_or_junction(sc_d):
                continue
            sf = (sc_d / "S10-system/scope.json") if (sc_d / "S10-system/scope.json").is_file() else (sc_d / "90-system/scope.json")
            if not sf.is_file() or is_link_or_junction(sf):
                continue
            try:
                sm = json.loads(sf.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            td = str(sm.get("target_domain") or "").strip()
            al = str(sm.get("cli_alias") or "").strip()
            if td and lo in (td.casefold(), al.casefold(), sc_d.name.casefold()):
                return td
    return tok


def _anchor_tag_for_alias(cli_alias: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", str(cli_alias or "").strip().lower()).strip("-") or "domain"
    return f"trial-{slug}"


def _upsert_agents_trial_block(ws_root: Path, anchor_tag: str, block_inner: str) -> None:
    ag_p = ws_root / "AGENTS.md"
    if ag_p.exists() and is_link_or_junction(ag_p):
        raise KernelError("E_SYMLINK_REFUSED", "根 AGENTS.md 禁止为符号链接", halt=True)
    start_m = f"<!-- forge:{anchor_tag}:entry -->"
    end_m = f"<!-- /forge:{anchor_tag}:entry -->"
    full_block = f"{start_m}\n{block_inner.strip()}\n{end_m}"
    raw = ag_p.read_text("utf-8").replace("\r\n", "\n") if ag_p.is_file() else "# 格物工作区入口（GewuSpace + 受管业务域）\n"
    pat = re.compile(rf"\n*{re.escape(start_m)}.*?{re.escape(end_m)}\n*", re.S)
    if pat.search(raw):
        updated = pat.sub(f"\n\n{full_block}\n", raw, count=1)
    else:
        updated = raw.rstrip() + f"\n\n{full_block}\n"
    updated = re.sub(r"\n{3,}", "\n\n", updated).rstrip() + "\n"
    pkg_p = ws_root / "GewuSpace/tools/gewu_pkg"
    if pkg_p.is_file() and not is_link_or_junction(pkg_p):
        import importlib.machinery, importlib.util
        sp = importlib.util.spec_from_loader("trial_pkg_anchor_chk", importlib.machinery.SourceFileLoader("trial_pkg_anchor_chk", str(pkg_p)))
        if sp and sp.loader:
            pmod = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(pmod)
            if hasattr(pmod, "_validate_agents_anchors"):
                pmod._validate_agents_anchors(updated)
    atomic_write_text(ag_p, updated)


def _remove_agents_trial_block(ws_root: Path, anchor_tag: str) -> bool:
    ag_p = ws_root / "AGENTS.md"
    if not ag_p.is_file() or is_link_or_junction(ag_p) or not anchor_tag:
        return False
    start_m = f"<!-- forge:{anchor_tag}:entry -->"
    end_m = f"<!-- /forge:{anchor_tag}:entry -->"
    raw = ag_p.read_text("utf-8").replace("\r\n", "\n")
    if start_m not in raw:
        return False
    pat = re.compile(rf"\n*{re.escape(start_m)}.*?{re.escape(end_m)}\n*", re.S)
    cleaned = re.sub(r"\n{3,}", "\n\n", pat.sub("\n\n", raw)).rstrip() + "\n"
    atomic_write_text(ag_p, cleaned)
    return True


def _ensure_companion_trial_episode(
    *,
    scope_root: Path,
    target_domain: str,
    cli_alias: str,
    domain_title: str,
    scope_prefix: str,
    id_mode: str,
    sandbox_id: str,
    actor: str,
    requested_episode: str = "",
) -> Tuple[Path, str]:
    comp_dir = scope_root / "S10-system/companion"
    comp_dir.mkdir(parents=True, exist_ok=True)
    sess_p = comp_dir / "session.json"
    ep_id = requested_episode.strip() if requested_episode.strip() else f"EP-TRIAL-{sandbox_id}"
    if not re.fullmatch(r"EP-[A-Za-z0-9_-]{1,24}", ep_id):
        ep_id = f"EP-TRIAL-{sandbox_id}"
    now = utc_now_iso()
    sess: Dict[str, Any] = {}
    if sess_p.is_file() and not is_link_or_junction(sess_p):
        try:
            loaded = json.loads(sess_p.read_text("utf-8"))
            if isinstance(loaded, dict):
                sess = loaded
        except (OSError, json.JSONDecodeError):
            sess = {}
    ep_order = list(sess.get("episodes_order") or [])
    if ep_id not in ep_order:
        ep_order.append(ep_id)
    sess.update({
        "schema": "gewu.companion-session/v1",
        "target_domain": target_domain,
        "cli_alias": cli_alias,
        "title": str(sess.get("title") or domain_title or f"{target_domain} 业务域"),
        "scope_prefix": str(sess.get("scope_prefix") or scope_prefix or "CASE"),
        "id_mode": str(sess.get("id_mode") or id_mode or "compact_hash"),
        "active_episode": ep_id,
        "episodes_order": ep_order,
        "updated_at": now,
    })
    if not sess.get("created_at"):
        sess["created_at"] = now
    atomic_write_text(sess_p, json.dumps(sess, ensure_ascii=False, indent=2) + "\n")
    ep_dir = comp_dir / "episodes" / ep_id
    ep_dir.mkdir(parents=True, exist_ok=True)
    meta_p = ep_dir / "meta.json"
    if not meta_p.is_file():
        atomic_write_text(
            meta_p,
            json.dumps({
                "episode_id": ep_id,
                "branch": f"sandbox_{sandbox_id}",
                "title": f"{target_domain} 沙盘 {sandbox_id} 实境试车",
                "created_at": now,
                "created_by": actor,
            }, ensure_ascii=False, indent=2) + "\n",
        )
    ev_p = ep_dir / "events.jsonl"
    if not ev_p.exists():
        atomic_write_text(ev_p, "")
    return comp_dir, ep_id


def _append_jsonl_safe(path: Path, entry: Mapping[str, Any]) -> None:
    if path.exists() and is_link_or_junction(path):
        raise KernelError("E_SYMLINK_REFUSED", f"日志文件禁止符号链接：{path.name}", halt=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    prev = path.read_text("utf-8") if path.is_file() else ""
    if prev and not prev.endswith("\n"):
        prev += "\n"
    atomic_write_text(path, prev + json.dumps(dict(entry), ensure_ascii=False) + "\n")


def _read_jsonl_safe(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file() or is_link_or_junction(path):
        return []
    out: List[Dict[str, Any]] = []
    for ln in path.read_text("utf-8", errors="ignore").splitlines():
        if ln.strip():
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                continue
    return out


def _sync_auto_captured_signals(
    *,
    ws_root: Path,
    scope_root: Path,
    forge_scope: str,
    sandbox_id: str,
    target_domain: str,
    target_cfg: Mapping[str, Any],
    trial_dir: Path,
    comp_mod: Any,
    engine_mod: Any,
    ep_id: str,
) -> Dict[str, Any]:
    """Harvest CLI/gateway errors & blind-review revisions from trial_data and mirror new ones into Companion + feedback-summary.json."""
    st_cfg = target_cfg.get("storage") or {}
    is_singleton = str(st_cfg.get("scope_mode") or "scoped_instance") == "singleton"
    sys_dir = str(st_cfg.get("system_dir") or "90-system").strip("/")
    gate_order = [str(g["id"]) for g in (target_cfg.get("gates") or []) if isinstance(g, dict) and g.get("id")] or ["G1"]
    term_gate = gate_order[-1]
    dvol = trial_dir / f"{target_domain}-data"

    scope_roots: List[Tuple[str, Path]] = []
    if dvol.is_dir() and not is_link_or_junction(dvol):
        if is_singleton:
            scope_roots.append(("default", dvol))
        else:
            for sp in sorted(dvol.iterdir()):
                if sp.is_dir() and not sp.name.startswith((".", "_")) and not is_link_or_junction(sp):
                    scope_roots.append((sp.name, sp))

    all_traces: List[Dict[str, Any]] = []
    auto_candidates: List[Tuple[str, Dict[str, Any]]] = []
    user_feedbacks: List[Dict[str, Any]] = []

    if dvol.is_dir() and not is_link_or_junction(dvol):
        dom_es, _ = _read_trace_entries(dvol / ".trace-debug.jsonl")
        for idx, te in enumerate(dom_es):
            all_traces.append(te)
            if not te.get("ok", True) or int(te.get("exit_code") or 0) != 0:
                seq_k = f"dom:{te.get('seq') or idx}:{te.get('error_code') or ''}"
                auto_candidates.append((seq_k, {
                    "source": str(te.get("source") or "cli"),
                    "scope": str(te.get("scope") or "*"),
                    "cmd": str(te.get("cmd") or ""),
                    "guard": str(te.get("guard") or ""),
                    "error_code": str(te.get("error_code") or "E_COMMAND_FAILED"),
                    "summary": comp_mod._scrub_text(te.get("summary") or te.get("failed_rule") or "", (ws_root, scope_root, trial_dir), 160),
                    "blame_ids": list(te.get("blame_ids") or []),
                    "ts": str(te.get("ts") or utc_now_iso()),
                }))

    for sc_name, sr in scope_roots:
        es, _ = _read_trace_entries(sr / sys_dir / "logs/trace-debug.jsonl")
        for idx, te in enumerate(es):
            all_traces.append(te)
            if not te.get("ok", True) or int(te.get("exit_code") or 0) != 0:
                seq_k = f"trace:{sc_name}:{te.get('seq') or idx}:{te.get('error_code') or ''}"
                auto_candidates.append((seq_k, {
                    "source": str(te.get("source") or "kernel"),
                    "scope": sc_name,
                    "cmd": str(te.get("cmd") or ""),
                    "guard": str(te.get("guard") or ""),
                    "error_code": str(te.get("error_code") or "E_COMMAND_FAILED"),
                    "summary": comp_mod._scrub_text(te.get("summary") or te.get("failed_rule") or "", (ws_root, scope_root, trial_dir), 160),
                    "blame_ids": list(te.get("blame_ids") or []),
                    "ts": str(te.get("ts") or utc_now_iso()),
                }))
        rv_dir = sr / sys_dir / "state/reviews"
        if rv_dir.is_dir() and not is_link_or_junction(rv_dir):
            for rf in sorted(rv_dir.glob("*.json")):
                if is_link_or_junction(rf):
                    continue
                gid_r = rf.stem.split("-", 1)[0]
                try:
                    robj = json.loads(rf.read_text("utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                for cid, vd in ((robj.get("verdicts") or {}).items()):
                    vst = vd.get("verdict") if isinstance(vd, dict) else vd
                    if str(vst or "").lower() == "revise":
                        nt = comp_mod._scrub_text((vd.get("note") if isinstance(vd, dict) else "") or "盲审要求补充边界", (ws_root, scope_root, trial_dir), 160)
                        rev_k = f"rev:{sc_name}:{rf.stem}:{cid}"
                        auto_candidates.append((rev_k, {
                            "source": "blind_review",
                            "scope": sc_name,
                            "cmd": "gate",
                            "guard": "DELIVERY_GATE",
                            "error_code": "E_BLIND_REVIEW_REVISE",
                            "gate_id": gid_r,
                            "summary": f"{gid_r} 盲审打回 {cid}：{nt}",
                            "blame_ids": [str(cid)],
                            "ts": str(robj.get("reviewed_at") or utc_now_iso()),
                        }))
        for fb_item in _read_jsonl_safe(sr / sys_dir / "logs/diag-feedback.jsonl"):
            user_feedbacks.append(fb_item)

    synced_p = trial_dir / ".auto-synced.json"
    synced_keys: Set[str] = set()
    if synced_p.is_file() and not is_link_or_junction(synced_p):
        try:
            sobj = json.loads(synced_p.read_text("utf-8"))
            if isinstance(sobj.get("keys"), list):
                synced_keys = {str(x) for x in sobj["keys"]}
        except (OSError, json.JSONDecodeError):
            synced_keys = set()

    comp_ev_p = scope_root / "S10-system/companion/episodes" / ep_id / "events.jsonl"
    auto_log_p = trial_dir / "auto-issues.jsonl"
    newly_synced = 0
    for skey, item in auto_candidates:
        if skey in synced_keys:
            continue
        synced_keys.add(skey)
        newly_synced += 1
        _append_jsonl_safe(auto_log_p, {"sync_key": skey, **item})
        if comp_ev_p.parent.is_dir():
            _append_jsonl_safe(comp_ev_p, {
                "seq": len(_read_jsonl_safe(comp_ev_p)) + 1,
                "ts": item["ts"],
                "actor": "TrialAutoRecorder",
                "auto_captured": True,
                "kind": "correction",
                "stage": str(item.get("gate_id") or term_gate),
                "rule_kind": "style_rubric",
                "summary": f"[自动捕获 {item['error_code']}] {item['summary']}"[:180],
                "error_code": item["error_code"],
                "cmd": item["cmd"],
                "scope": item["scope"],
            })

    if newly_synced and trial_dir.is_dir():
        atomic_write_text(synced_p, json.dumps({"keys": sorted(synced_keys), "updated_at": utc_now_iso()}, ensure_ascii=False, indent=2) + "\n")

    tdiag = _summarize_debug_traces(all_traces)
    auto_items = _read_jsonl_safe(auto_log_p)
    manual_records = _read_jsonl_safe(trial_dir / "trial-records.jsonl")
    comp_events = _read_jsonl_safe(comp_ev_p)
    recs: List[str] = []
    for mr in manual_records:
        nt = str(mr.get("note") or mr.get("summary") or "").strip()
        if nt and nt not in recs:
            recs.append(nt)
    for ai in auto_items:
        s_ai = f"{ai.get('error_code')}: {ai.get('summary')}"[:120]
        if s_ai and s_ai not in recs:
            recs.append(s_ai)

    summary_obj = {
        "schema": "gewu.trial-feedback/v1",
        "target_domain": target_domain,
        "forge_scope": forge_scope,
        "sandbox_id": sandbox_id,
        "episode_id": ep_id,
        "tested_scopes": [s for s, _ in scope_roots],
        "sampled_commands": tdiag["sampled_entries"],
        "param_fix_count": tdiag["param_fix_count"],
        "param_fix_rate": tdiag["param_fix_rate"],
        "error_codes": tdiag["error_codes"],
        "auto_captured_count": len(auto_items),
        "user_recorded_count": len(manual_records),
        "diag_feedback_count": len(user_feedbacks),
        "companion_events_count": len(comp_events),
        "newly_synced_auto_issues": newly_synced,
        "summary": f"{target_domain} 沙盘 {sandbox_id} 实境试车累计执行 {tdiag['sampled_entries']} 条命令，自动捕获摩擦 {len(auto_items)} 条，指令记录问题与建议 {len(manual_records)} 条",
        "recommendations": recs[:15],
        "items": user_feedbacks[-30:],
        "auto_issues": auto_items[-30:],
        "updated_at": utc_now_iso(),
    }
    if trial_dir.is_dir():
        atomic_write_text(trial_dir / "feedback-summary.json", json.dumps(summary_obj, ensure_ascii=False, indent=2) + "\n")
    return summary_obj


def _save_trial_savepoint(trial_dir: Path, target_domain: str, sp_id: str) -> str:
    clean_sp = re.sub(r"[^A-Za-z0-9._-]+", "-", str(sp_id or "STEP-0").strip()).strip("-") or "STEP-0"
    dvol = trial_dir / f"{target_domain}-data"
    sp_root = trial_dir / ".trial-savepoints"
    sp_dst = assert_within_fence(sp_root, sp_root / clean_sp)
    sp_root.mkdir(parents=True, exist_ok=True)
    if sp_dst.exists():
        shutil.rmtree(sp_dst)
    if dvol.is_dir():
        shutil.copytree(dvol, sp_dst, symlinks=False)
    else:
        sp_dst.mkdir(parents=True, exist_ok=True)
    return clean_sp


def _restore_trial_savepoint(trial_dir: Path, target_domain: str, sp_id: str) -> str:
    clean_sp = re.sub(r"[^A-Za-z0-9._-]+", "-", str(sp_id or "STEP-0").strip()).strip("-") or "STEP-0"
    sp_root = trial_dir / ".trial-savepoints"
    sp_src = assert_within_fence(sp_root, sp_root / clean_sp)
    if not sp_src.is_dir() or is_link_or_junction(sp_src):
        avail = sorted(p.name for p in sp_root.iterdir() if p.is_dir()) if sp_root.is_dir() else []
        raise KernelError("E_SAVEPOINT_NOT_FOUND", f"未找到试车检查点 '{clean_sp}'（可用：{', '.join(avail) or '无'}）")
    dvol = trial_dir / f"{target_domain}-data"
    if dvol.exists():
        shutil.rmtree(dvol)
    shutil.copytree(sp_src, dvol, symlinks=False)
    return clean_sp


def _export_forge_trial_bundle(
    *,
    scope_root: Path,
    forge_scope: str,
    target_domain: str,
    target_cfg: Mapping[str, Any],
    trial_dir: Path,
    feedback_summary: Mapping[str, Any],
) -> str:
    """Persist single-direction verified 60-exports/trial-bundle/ inside vol://GewuForge/<forge_scope>/."""
    bdir = scope_root / "60-exports/trial-bundle"
    bdir.mkdir(parents=True, exist_ok=True)
    bp_bytes = (json.dumps({
        "schema": "gewu.trial-blueprint/v1",
        "target_domain": target_domain,
        "cli_alias": str(target_cfg.get("cli_alias") or target_domain.lower()),
        "title": str(target_cfg.get("title") or target_domain),
        "template": "general-stage-gate",
    }, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    gp = trial_dir / "golden_replay/golden-manifest.json"
    if gp.is_file() and not is_link_or_junction(gp):
        gm_bytes = gp.read_bytes()
    else:
        gm_bytes = (json.dumps({"schema": "gewu.golden-manifest/v1", "positives": [], "negatives": []}, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fb_bytes = (json.dumps(dict(feedback_summary), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    atomic_write_text(bdir / "blueprint.json", bp_bytes.decode("utf-8"))
    atomic_write_text(bdir / "golden-manifest.json", gm_bytes.decode("utf-8"))
    atomic_write_text(bdir / "feedback.json", fb_bytes.decode("utf-8"))
    tmf = {
        "schema": "gewu.trial-bundle/v1",
        "trial_id": forge_scope,
        "session_kind": "sandbox_trial",
        "target_domain": target_domain,
        "files": {
            "blueprint.json": sha256_16(bp_bytes),
            "golden-manifest.json": sha256_16(gm_bytes),
            "feedback.json": sha256_16(fb_bytes),
        },
        "exported_at": utc_now_iso(),
    }
    atomic_write_text(bdir / "trial-manifest.json", json.dumps(tmf, ensure_ascii=False, indent=2) + "\n")
    return f"vol://GewuForge/{forge_scope}/60-exports/trial-bundle"


def _unexpose_mount_from_workspace(ws_root: Path, engine_mod: Any, mount_obj: Mapping[str, Any]) -> Dict[str, Any]:
    alias = str(mount_obj.get("cli_alias") or "").strip().lower()
    anchor_tag = str(mount_obj.get("anchor_tag") or _anchor_tag_for_alias(alias))
    removed_anchor = _remove_agents_trial_block(ws_root, anchor_tag)
    disc = ws_root / ".agents/skills"
    removed_skills: List[str] = []
    restored_skills: List[str] = []
    prev_links = dict(mount_obj.get("prev_skill_links") or {})
    if disc.is_dir() and not is_link_or_junction(disc):
        for sname in list(mount_obj.get("exposed_skills") or []):
            lp = disc / str(sname)
            if engine_mod._is_dir_link(lp):
                try:
                    engine_mod._remove_dir_link(lp)
                    removed_skills.append(str(sname))
                except OSError:
                    pass
            prev_t = str(prev_links.get(sname) or "").strip()
            if prev_t and not lp.exists() and not engine_mod._is_dir_link(lp):
                cand_abs = (Path(prev_t) if Path(prev_t).is_absolute() else (disc / prev_t)).resolve()
                ws_res = ws_root.resolve()
                if cand_abs.is_dir() and (cand_abs == ws_res or ws_res in cand_abs.parents):
                    rel_t = Path(os.path.relpath(cand_abs, disc))
                    engine_mod._create_dir_link(lp, rel_t, cand_abs)
                    restored_skills.append(str(sname))
        for pk_name in list(mount_obj.get("created_pack_links") or []):
            pk_lp = disc / str(pk_name)
            if engine_mod._is_dir_link(pk_lp):
                try:
                    engine_mod._remove_dir_link(pk_lp)
                except OSError:
                    pass

    mdir = ws_root / ".runtime/trial-mounts"
    if alias and mdir.is_dir() and not is_link_or_junction(mdir):
        mf = mdir / f"{alias}.json"
        if mf.is_file() and not is_link_or_junction(mf):
            mf.unlink(missing_ok=True)
        exp_d = mdir / alias
        if exp_d.is_dir() and not is_link_or_junction(exp_d):
            shutil.rmtree(exp_d, ignore_errors=True)
        try:
            if not any(mdir.iterdir()):
                mdir.rmdir()
        except OSError:
            pass
    return {
        "removed_agents_anchor": removed_anchor,
        "removed_skills": removed_skills,
        "restored_skills": restored_skills,
    }


def teardown_domain_if_mounted(ws_root: Path, engine_mod: Any, target_domain_or_alias: str) -> Optional[Dict[str, Any]]:
    """Cleanly tear down an active trial mount if present (used before formal `forge publish` deploy)."""
    m = _find_mount(ws_root, target_domain_or_alias)
    if m is None:
        return None
    return _unexpose_mount_from_workspace(ws_root, engine_mod, m)


def _cmd_trial_start(
    *,
    runtime: Any,
    engine_mod: Any,
    comp_mod: Any,
    opts: Dict[str, Any],
) -> Dict[str, Any]:
    ws_root = runtime.workspace_root.resolve()
    raw_t = str(opts.get("target") or "").strip()
    if opts.get("self") or raw_t == "GewuForge":
        raise KernelError("E_USE_CERTIFY", "母机 GewuForge L3 自举出厂认证请使用 ./gewu.command forge certify --self", recovery=["forge", "certify", "--self"])
    if raw_t == "GewuSpace":
        raise KernelError("E_USE_CERTIFY", "空间控制面出厂认证请使用 ./gewu.command forge certify --target GewuSpace", recovery=["forge", "certify", "--target", "GewuSpace"])
    if not raw_t:
        raise KernelError("E_MISSING_TARGET", "开启沙盘试车须通过 --target <Domain> 指定待试车的新业务域或演进沙盘域")

    target_domain = _resolve_target_domain_name(ws_root, engine_mod, raw_t)
    actor = str(opts.get("actor") or "ForgeTrialGuide")
    reh = opts.get("rehearsal")

    if opts.get("from_online"):
        dr_argv = ["--target", target_domain, "--from-online", "--actor", actor]
        if opts.get("scope"):
            dr_argv.extend(["--scope", str(opts["scope"])])
        if opts.get("sandbox"):
            dr_argv.extend(["--sandbox", str(opts["sandbox"]), "--overwrite"])
        if reh:
            dr_argv.extend(["--rehearsal", str(reh)])
        engine_mod.cmd_draft(runtime=runtime, argv=dr_argv)

    forge_scope = engine_mod._forge_scope_for_target(target_domain, opts.get("scope"), runtime=runtime, rehearsal=reh)
    store, _, scope_root = engine_mod._open_forge_volume(runtime, forge_scope, reh)
    style_mod = engine_mod._style_module(runtime.domain_root)
    linter_mod = engine_mod._tool_linter_module(runtime.domain_root)
    substrate_dir = runtime.domain_root / "substrate"

    with engine_mod._workshop_lock(scope_root):
        try:
            sb_id = engine_mod._latest_sandbox_id(scope_root, opts.get("sandbox"))
        except KernelError as exc:
            if exc.code == "E_DRAFT_NOT_FOUND":
                rec = ["forge", "draft", "--target", target_domain, "--from-online"] if (ws_root / target_domain / "DOMAIN.md").is_file() else ["forge", "draft", "--target", target_domain]
                raise KernelError("E_DRAFT_NOT_FOUND", f"工程卷 vol://GewuForge/{forge_scope} 尚未生成 G03-sandbox 草案，请先执行 forge draft（或传入 --from-online）", recovery=rec) from exc
            raise
        engine_mod._assert_scope_single_target(store, scope_root, target_domain, skip_sandbox=sb_id)
        sb_dir = engine_mod._resolve_sandbox_dir(scope_root, sb_id)
        pkg_dir = sb_dir / "domain_pkg"
        trial_dir = sb_dir / "trial_data"
        if not (pkg_dir / "DOMAIN.md").is_file() and not (pkg_dir / "domain.yaml").is_file():
            raise KernelError("E_DRAFT_NOT_FOUND", f"沙盘 G03-sandbox/{sb_id}/domain_pkg 未找到契约文件，请先执行 forge draft", recovery=["forge", "draft", "--target", target_domain])
        engine_mod._assert_no_symlinks_in_tree(pkg_dir, f"沙盘 G03-sandbox/{sb_id}/domain_pkg")
        engine_mod._verify_sandbox_provenance(scope_root, sb_dir, sb_id, target_domain)

        target_cfg, lint_report = load_and_lint_domain(pkg_dir, require_full_cartridge=True)
        if not lint_report.ok:
            raise KernelError("E_TRIAL_LINT_FAILED", "沙盘试车前契约体检未通过：" + "; ".join(lint_report.errors))
        pre_cards = store.scan_cards()
        pre_mof = engine_mod._pick_active_mof(pre_cards, target_domain, sandbox_id=sb_id)
        engine_mod._assert_target_binding(target_domain, target_cfg, explicit_alias=opts.get("alias"), mof_card=pre_mof, context=f"试车沙盘 G03-sandbox/{sb_id}")
        tlint = linter_mod.lint_domain_tools_and_hooks(pkg_dir, run_help_probe=True)
        if not tlint["ok"]:
            raise KernelError("E_TOOL_LINT_FAILED", "沙盘盒外工具 AST 体检未通过：" + "; ".join(tlint["errors"]))
        engine_mod._assert_naming_clarity(runtime, pkg_dir, context=f"沙盘 G03-sandbox/{sb_id}")

        cli_alias = str(target_cfg["cli_alias"]).strip().lower()
        if cli_alias in _NON_SHADOWABLE_ALIASES:
            raise KernelError("E_RESERVED_TRIAL_ALIAS", f"沙盘域别名 '{cli_alias}' 属于空间核心保留命令，禁止挂载覆盖")

        for ch in sorted(ws_root.iterdir()):
            if not ch.is_dir() or ch.name.startswith(".") or is_link_or_junction(ch) or not (ch / "DOMAIN.md").is_file():
                continue
            hdr = (ch / "DOMAIN.md").read_text("utf-8", errors="ignore")[:1500]
            m_id = re.search(r'^\s*domain_id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)
            m_al = re.search(r'^\s*cli_alias\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)
            o_did = m_id.group(1).strip() if m_id else ch.name
            o_al = (m_al.group(1).strip() if m_al else ch.name).lower()
            if o_al == cli_alias and o_did != target_domain:
                raise KernelError("E_ALIAS_CONFLICT", f"沙盘域 '{target_domain}' 的别名 '{cli_alias}' 已被另一在线域 '{o_did}' 占用，请调整别名后再挂载试车")

        shadowing_online = (ws_root / target_domain / "DOMAIN.md").is_file()
        if shadowing_online:
            explicit_shadow_ok = bool(opts.get("allow_shadow") or opts.get("from_online") or opts.get("force"))
            prov_shadow_ok = (sb_dir / "trial_data/optimization-report.json").is_file()
            if not explicit_shadow_ok and not prov_shadow_ok:
                rm_p = sb_dir / "README.md"
                if rm_p.is_file() and not is_link_or_junction(rm_p):
                    rm_txt = rm_p.read_text("utf-8", errors="ignore")[:4096]
                    prov_shadow_ok = any(tok in rm_txt for tok in ("--from-online", "在线域受管导入", "优化沙盘"))
            if not explicit_shadow_ok and not prov_shadow_ok:
                raise KernelError(
                    "E_SHADOW_ONLINE_FORBIDDEN",
                    f"目标域 '{target_domain}' 当前已在工作区在线运行，新建模板沙盘默认禁止静默劫持在线域命令路由；若确认覆盖试车请显式传入 --allow-shadow（或通过 --from-online 基于在线域演进）",
                    recovery=["forge", "trial", "start", "--target", target_domain, "--allow-shadow"],
                )

        rt_mf = engine_mod.inject_sealed_runtime(substrate_dir, pkg_dir, target_cfg)
        launcher = pkg_dir / "gewu"
        atomic_write_text(launcher, engine_mod.DOMAIN_LAUNCHER_STUB)
        os.chmod(launcher, 0o755)
        fw_sha16 = sha256_16(json.dumps({k: str(v)[:16] for k, v in (rt_mf.get("files") or {}).items()}, sort_keys=True))
        cand_sha16, sub_ver, _ = engine_mod._compute_candidate_sha16(pkg_dir, substrate_dir)

        st_cfg = target_cfg.get("storage") or {}
        is_singleton = str(st_cfg.get("scope_mode") or "scoped_instance") == "singleton"
        sys_dir = str(st_cfg.get("system_dir") or "90-system").strip("/")
        scope_prefix = str(st_cfg.get("scope_prefix") or "TRIAL").strip() or "TRIAL"
        id_mode = str(st_cfg.get("id_mode") or "compact_hash").strip()
        default_test_scope = "default" if is_singleton else str(opts.get("test_scope") or f"{scope_prefix}-TRIAL-01").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", default_test_scope) or ".." in default_test_scope:
            raise KernelError("E_INVALID_SCOPE_ID", f"非法试车测试作用域名称：{default_test_scope!r}")

        dvol = trial_dir / f"{target_domain}-data"
        if opts.get("reset_data") and trial_dir.exists():
            gp_b = (trial_dir / "golden_replay/golden-manifest.json").read_bytes() if (trial_dir / "golden_replay/golden-manifest.json").is_file() else None
            shutil.rmtree(trial_dir)
            trial_dir.mkdir(parents=True, exist_ok=True)
            if gp_b is not None:
                (trial_dir / "golden_replay").mkdir(parents=True, exist_ok=True)
                (trial_dir / "golden_replay/golden-manifest.json").write_bytes(gp_b)
        dvol.mkdir(parents=True, exist_ok=True)
        test_sroot = dvol if is_singleton else (dvol / default_test_scope)
        t_store = IDStore(target_cfg, test_sroot, default_test_scope, mount_mode="rw")
        t_store.ensure_scope_dirs()
        lay_cfg = target_cfg.get("layout") or {}
        for z_dir in (lay_cfg.get("zones") or {}).keys():
            (test_sroot / str(z_dir)).mkdir(parents=True, exist_ok=True)
        for p_dir in (lay_cfg.get("partitions") or {}).values():
            (test_sroot / str(p_dir)).mkdir(parents=True, exist_ok=True)

        now_iso = utc_now_iso()
        trace_cfg_txt = json.dumps({"level": "debug", "max_entries": 2000, "updated_at": now_iso, "updated_by": actor}, ensure_ascii=False, indent=2) + "\n"
        atomic_write_text(dvol / ".trace-config.json", trace_cfg_txt)
        (test_sroot / sys_dir / "logs").mkdir(parents=True, exist_ok=True)
        atomic_write_text(test_sroot / sys_dir / "logs/trace-config.json", trace_cfg_txt)

        if not (trial_dir / ".trial-savepoints/STEP-0").is_dir():
            _save_trial_savepoint(trial_dir, target_domain, "STEP-0")

        _, ep_id = _ensure_companion_trial_episode(
            scope_root=scope_root,
            target_domain=target_domain,
            cli_alias=cli_alias,
            domain_title=str(target_cfg.get("title") or target_domain),
            scope_prefix=scope_prefix,
            id_mode=id_mode,
            sandbox_id=sb_id,
            actor=actor,
            requested_episode=str(opts.get("episode") or ""),
        )

        exposed_skills: List[str] = []
        created_pack_links: List[str] = []
        prev_skill_links: Dict[str, str] = {}
        anchor_tag = _anchor_tag_for_alias(cli_alias)

        if not reh:
            prev_mount = _find_mount(ws_root, cli_alias) or _find_mount(ws_root, target_domain)
            if prev_mount is not None:
                prev_skill_links.update(dict(prev_mount.get("prev_skill_links") or {}))
                _unexpose_mount_from_workspace(ws_root, engine_mod, prev_mount)

            mdir = _mounts_dir(ws_root)
            mdir.mkdir(parents=True, exist_ok=True)
            pkg_real = pkg_dir.resolve()
            if ws_root in pkg_real.parents:
                exposed_base = pkg_real
                exposed_rel = pkg_real.relative_to(ws_root).as_posix()
            else:
                exp_dir = mdir / cli_alias / "exposed"
                if exp_dir.exists():
                    shutil.rmtree(exp_dir)
                exp_dir.mkdir(parents=True, exist_ok=True)
                for fn in ("AGENTS.md", "DOMAIN.md"):
                    if (pkg_dir / fn).is_file():
                        shutil.copy2(pkg_dir / fn, exp_dir / fn)
                if (pkg_dir / "skills").is_dir():
                    shutil.copytree(pkg_dir / "skills", exp_dir / "skills", symlinks=False)
                exposed_base = exp_dir.resolve()
                exposed_rel = f".runtime/trial-mounts/{cli_alias}/exposed"

            disc = ws_root / ".agents/skills"
            disc.mkdir(parents=True, exist_ok=True)
            if is_link_or_junction(disc):
                raise KernelError("E_SYMLINK_REFUSED", ".agents/skills 禁止为符号链接", halt=True)
            sk_src_root = exposed_base / "skills"
            if sk_src_root.is_dir():
                for sk_md in sorted(sk_src_root.glob("*/SKILL.md")):
                    sname = sk_md.parent.name
                    lp = disc / sname
                    if engine_mod._is_dir_link(lp):
                        cur_t = engine_mod._read_dir_link(lp)
                        if sname not in prev_skill_links:
                            prev_skill_links[sname] = cur_t
                        engine_mod._remove_dir_link(lp)
                    elif lp.exists():
                        raise KernelError("E_SKILL_CONFLICT", f"技能路径 '.agents/skills/{sname}' 已被非链接实体目录占用，拒绝覆盖")
                    rel_link = Path(os.path.relpath((sk_src_root / sname).resolve(), disc.resolve()))
                    engine_mod._create_dir_link(lp, rel_link, (sk_src_root / sname).resolve())
                    exposed_skills.append(sname)

            for pid in (target_cfg.get("uses_packs") or []):
                pid_s = str(pid).strip()
                pk_dir = ws_root / "packs" / pid_s
                pk_lp = disc / pid_s
                if pk_dir.is_dir() and not is_link_or_junction(pk_dir) and (pk_dir / "SKILL.md").is_file():
                    if not pk_lp.exists() and not engine_mod._is_dir_link(pk_lp):
                        rel_pk = Path(os.path.relpath(pk_dir.resolve(), disc.resolve()))
                        engine_mod._create_dir_link(pk_lp, rel_pk, pk_dir.resolve())
                        created_pack_links.append(pid_s)

            dom_title = str(target_cfg.get("title") or target_domain).strip()
            ag_link = f"[{target_domain}/AGENTS.md]({exposed_rel}/AGENTS.md)" if (exposed_base / "AGENTS.md").is_file() else f"`{target_domain}/AGENTS.md`"
            dm_link = f"[{target_domain}/DOMAIN.md]({exposed_rel}/DOMAIN.md)"
            block_md = (
                f"## {target_domain} 沙盘试车入口（{dom_title} · 隔离沙盘 G03-sandbox/{sb_id}）\n\n"
                f"- **沙盘域入口与总纲**：{ag_link} · {dm_link}\n"
                f"- **试车命令与问题记录**：`./gewu.command {cli_alias} status | put | query | search | trash | gate | ops` · "
                f"记录问题与建议：`./gewu.command forge trial record --target {target_domain} --note \"<问题或建议>\"` · "
                f"拆除试车环境：`./gewu.command forge trial teardown --target {target_domain}`"
            )
            _upsert_agents_trial_block(ws_root, anchor_tag, style_mod.normalize_text(block_md).strip())

            skey_m = engine_mod.get_or_create_workspace_seal_key(ws_root)
            mount_seal = engine_mod.compute_trial_mount_seal(
                skey_m,
                domain_id=target_domain,
                cli_alias=cli_alias,
                forge_scope=forge_scope,
                sandbox_id=sb_id,
                firmware_files_sha16=fw_sha16,
                shadowing_online=shadowing_online,
            )
            mount_payload = {
                "schema": _TRIAL_MOUNT_SCHEMA,
                "domain_id": target_domain,
                "cli_alias": cli_alias,
                "title": dom_title,
                "forge_scope": forge_scope,
                "sandbox_id": sb_id,
                "candidate_sha16": cand_sha16,
                "substrate_version": sub_ver,
                "firmware_files_sha16": fw_sha16,
                "default_test_scope": default_test_scope,
                "scope_mode": "singleton" if is_singleton else "scoped_instance",
                "companion_episode": ep_id,
                "anchor_tag": anchor_tag,
                "exposed_rel": exposed_rel,
                "exposed_skills": exposed_skills,
                "prev_skill_links": prev_skill_links,
                "created_pack_links": created_pack_links,
                "shadowing_online": shadowing_online,
                "mount_seal": mount_seal,
                "started_at": now_iso,
                "started_by": actor,
            }
            atomic_write_text(mdir / f"{cli_alias}.json", json.dumps(mount_payload, ensure_ascii=False, indent=2) + "\n")

        engine_mod._forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, target_domain=target_domain, cli_alias=cli_alias,
            target_kind="domain", project_status="trialing", latest_sandbox=sb_id,
            actor=actor, rehearsal=reh,
        )

    sc_arg = "" if is_singleton else f" --scope {default_test_scope}"
    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "trial:start",
        "data": {
            "mode": "start",
            "target_domain": target_domain,
            "cli_alias": cli_alias,
            "forge_scope": forge_scope,
            "sandbox_id": sb_id,
            "candidate_sha16": cand_sha16,
            "substrate_version": sub_ver,
            "firmware_files_sha16": fw_sha16,
            "default_test_scope": default_test_scope,
            "companion_episode": ep_id,
            "trial_volume_uri": f"vol://GewuForge/{forge_scope}/G03-sandbox/{sb_id}/trial_data/{target_domain}-data",
            "sandbox_pkg_uri": f"vol://GewuForge/{forge_scope}/G03-sandbox/{sb_id}/domain_pkg",
            "agents_anchor": f"forge:{anchor_tag}:entry",
            "exposed_skills": exposed_skills,
            "auto_trace_recording": True,
            "shadowing_online": shadowing_online,
            "step_controls": list(_STEP_CONTROLS),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已在沙盘 G03-sandbox/{sb_id} 搭建 {target_domain}（别名 {cli_alias}）隔离试车环境，并将 AGENTS.md 与 {len(exposed_skills)} 项技能暴露至工作区（自动轨迹与错误捕获已开启）",
            "orbit_next": [
                f"./gewu.command {cli_alias} status{sc_arg}",
                f"./gewu.command forge trial record --target {target_domain} --note \"<测试发现的问题或建议>\"",
                f"./gewu.command forge trial teardown --target {target_domain}",
            ],
        },
    }


def _resolve_trial_context(
    *,
    runtime: Any,
    engine_mod: Any,
    opts: Mapping[str, Any],
    require_target: bool = True,
) -> Tuple[str, str, str, Path, Path, Path, Dict[str, Any], Optional[Dict[str, Any]]]:
    ws_root = runtime.workspace_root.resolve()
    raw_t = str(opts.get("target") or "").strip()
    active_mounts = list_active_trial_mounts(ws_root)
    mount_obj: Optional[Dict[str, Any]] = None
    if raw_t:
        mount_obj = _find_mount(ws_root, raw_t)
        target_domain = str(mount_obj["domain_id"]) if mount_obj else _resolve_target_domain_name(ws_root, engine_mod, raw_t)
    elif len(active_mounts) == 1:
        mount_obj = active_mounts[0]
        target_domain = str(mount_obj["domain_id"])
    else:
        if require_target:
            hint = f"（当前活跃试车域：{', '.join(m['domain_id'] for m in active_mounts)}）" if active_mounts else ""
            raise KernelError("E_MISSING_TARGET", f"请通过 --target <Domain> 指定目标试车业务域{hint}", recovery=["forge", "trial", "status"])
        return "", "", "", Path(), Path(), Path(), {}, None

    reh = opts.get("rehearsal")
    eff_fscope = str(opts.get("scope") or (mount_obj.get("forge_scope") if mount_obj else "") or "").strip()
    forge_scope = engine_mod._forge_scope_for_target(target_domain, eff_fscope or None, runtime=runtime, rehearsal=reh)
    _, _, scope_root = engine_mod._open_forge_volume(runtime, forge_scope, reh)
    eff_sbid = str(opts.get("sandbox") or (mount_obj.get("sandbox_id") if mount_obj else "") or "").strip()
    sb_id = engine_mod._latest_sandbox_id(scope_root, eff_sbid or None)
    sb_dir = engine_mod._resolve_sandbox_dir(scope_root, sb_id)
    pkg_dir = sb_dir / "domain_pkg"
    trial_dir = sb_dir / "trial_data"
    target_cfg, lint_rep = load_and_lint_domain(pkg_dir, require_full_cartridge=True)
    if not lint_rep.ok:
        raise KernelError("E_TRIAL_LINT_FAILED", "沙盘契约校验失败：" + "; ".join(lint_rep.errors))
    return target_domain, forge_scope, sb_id, scope_root, pkg_dir, trial_dir, target_cfg, mount_obj


def _cmd_trial_record(
    *,
    runtime: Any,
    engine_mod: Any,
    comp_mod: Any,
    opts: Dict[str, Any],
    stdin_text: str,
) -> Dict[str, Any]:
    ws_root = runtime.workspace_root.resolve()
    actor = str(opts.get("actor") or opts.get("by") or "User")
    target_domain, forge_scope, sb_id, scope_root, _, trial_dir, target_cfg, mount_obj = _resolve_trial_context(
        runtime=runtime, engine_mod=engine_mod, opts=opts, require_target=True,
    )
    cli_alias = str(target_cfg["cli_alias"]).strip().lower()
    st_cfg = target_cfg.get("storage") or {}
    is_singleton = str(st_cfg.get("scope_mode") or "scoped_instance") == "singleton"
    sys_dir = str(st_cfg.get("system_dir") or "90-system").strip("/")
    scope_prefix = str(st_cfg.get("scope_prefix") or "TRIAL").strip() or "TRIAL"
    id_mode = str(st_cfg.get("id_mode") or "compact_hash").strip()
    gate_order = [str(g["id"]) for g in (target_cfg.get("gates") or []) if isinstance(g, dict) and g.get("id")] or ["G1"]

    raw_note = str(opts.get("note") or opts.get("summary") or "").strip()
    raw_kind = str(opts.get("kind") or "").strip().lower()
    if not raw_kind:
        if opts.get("must_contain") or opts.get("forbid_words") or opts.get("fields") or opts.get("rule_kind"):
            raw_kind = "correction"
        elif opts.get("signoff"):
            raw_kind = "checkpoint"
        elif opts.get("accepted") or opts.get("body_file"):
            raw_kind = "artifact"
        elif opts.get("tool_hint"):
            raw_kind = "capability_gap"
        elif opts.get("modalities"):
            raw_kind = "input"
        else:
            raw_kind = "suggestion"
    valid_record_kinds = {"issue", "suggestion", "correction", "checkpoint", "artifact", "capability_gap", "input", "step"}
    if raw_kind not in valid_record_kinds:
        raise KernelError("E_INVALID_RECORD_KIND", f"非法记录类型 '{raw_kind}'（可选：{', '.join(sorted(valid_record_kinds))}）")
    raw_bucket = str(opts.get("bucket") or "").strip().lower()
    if raw_bucket and raw_bucket not in _VALID_EVAL_BUCKETS:
        raise KernelError("E_INVALID_EVAL_BUCKET", f"非法评测隔离分桶 '{raw_bucket}'（可选：induction | validation | adversarial | long_tail）")

    if not raw_note and not opts.get("batch") and raw_kind not in ("artifact", "checkpoint") and not opts.get("choice"):
        raise KernelError("E_MISSING_NOTE", "请通过 --note \"<测试发现的问题或改进建议>\"（或 --summary）提供记录内容")

    with engine_mod._workshop_lock(scope_root):
        trial_dir.mkdir(parents=True, exist_ok=True)
        _, ep_id = _ensure_companion_trial_episode(
            scope_root=scope_root,
            target_domain=target_domain,
            cli_alias=cli_alias,
            domain_title=str(target_cfg.get("title") or target_domain),
            scope_prefix=scope_prefix,
            id_mode=id_mode,
            sandbox_id=sb_id,
            actor=actor,
            requested_episode=str(opts.get("episode") or (mount_obj.get("companion_episode") if mount_obj else "") or ""),
        )

    clean_note = comp_mod._scrub_text(raw_note or f"{raw_kind} 记录", (ws_root, scope_root, trial_dir), 240)
    ckpt = str(opts.get("checkpoint") or opts.get("stage") or gate_order[-1]).strip()
    if ckpt not in gate_order:
        ckpt = gate_order[-1]
    choice = str(opts.get("choice") or ("B" if raw_kind in ("issue", "correction") else "E")).strip().upper()
    if choice not in ("A", "B", "C", "D", "E"):
        raise KernelError("E_INVALID_CHOICE", f"非法选项编码 '{choice}'（须为 A..E）")

    fb_target = str(opts.get("feedback_target") or "").strip()
    if not fb_target:
        if raw_kind in ("issue", "correction") or opts.get("must_contain") or opts.get("forbid_words"):
            fb_target = "rubric_and_hook"
        elif opts.get("fields") or choice == "C":
            fb_target = "upstream_schema_and_gate"
        elif choice == "D":
            fb_target = "simplify_transitions_and_gates"
        else:
            fb_target = "skills_and_rubric_terminal"
    if fb_target not in _FEEDBACK_TARGETS:
        raise KernelError("E_INVALID_FEEDBACK_TARGET", f"未知归因目标 '{fb_target}'（可选：{', '.join(sorted(_FEEDBACK_TARGETS))}）")

    # 1. Record Companion semantic event outside _workshop_lock (cmd_companion acquires _workshop_lock internally)
    comp_kind = {"issue": "correction", "suggestion": "correction"}.get(raw_kind, raw_kind)
    comp_argv: List[str] = [
        "record", "--target", target_domain, "--scope", forge_scope, "--episode", ep_id,
        "--kind", comp_kind, "--summary", clean_note, "--actor", actor,
    ]
    if opts.get("rehearsal"):
        comp_argv.extend(["--rehearsal", str(opts["rehearsal"])])
    for opt_k, flag_s in (
        ("stage", "--stage"), ("modalities", "--modalities"), ("source_file", "--source-file"),
        ("object_hint", "--object-hint"), ("role", "--role"), ("fields", "--fields"),
        ("rule_kind", "--rule-kind"), ("must_contain", "--must-contain"), ("forbid_words", "--forbid-words"),
        ("body_file", "--body-file"), ("tool_hint", "--tool-hint"), ("io_mode", "--io-mode"), ("batch", "--batch"),
    ):
        if opts.get(opt_k):
            comp_argv.extend([flag_s, str(opts[opt_k])])
    if not opts.get("stage") and ckpt:
        comp_argv.extend(["--stage", ckpt])
    for b_k, b_flag in (("signoff", "--signoff"), ("accepted", "--accepted")):
        if opts.get(b_k):
            comp_argv.append(b_flag)
    comp_res = comp_mod.cmd_companion(runtime=runtime, engine_mod=engine_mod, argv=comp_argv, stdin_text=stdin_text)

    with engine_mod._workshop_lock(scope_root):
        # 2. Record optimization feedback into trial_data/<Domain>-data/<test_scope>/90-system/logs/diag-feedback.jsonl
        dvol = trial_dir / f"{target_domain}-data"
        dvol.mkdir(parents=True, exist_ok=True)
        eff_tscope = "default" if is_singleton else str(
            opts.get("test_scope")
            or (mount_obj.get("default_test_scope") if mount_obj else "")
            or next((p.name for p in sorted(dvol.iterdir()) if p.is_dir() and not p.name.startswith((".", "_"))), f"{scope_prefix}-TRIAL-01")
        )
        t_sroot = dvol if is_singleton else (dvol / eff_tscope)
        fb_log = t_sroot / sys_dir / "logs/diag-feedback.jsonl"
        existing_records = _read_jsonl_safe(trial_dir / "trial-records.jsonl")
        rec_seq = len(existing_records) + 1
        item_id = str(opts.get("answer") or opts.get("item_id") or f"TRIAL-{rec_seq:03d}").strip()
        now_iso = utc_now_iso()
        diag_entry = {
            "ts": now_iso,
            "scope": eff_tscope,
            "volume_kind": "trial",
            "path_id": f"sandbox-{sb_id}",
            "item_id": item_id,
            "kind": raw_kind,
            "checkpoint": ckpt,
            "choice": choice,
            "choice_label": f"沙盘试车{raw_kind}",
            "target": fb_target,
            "object_type": str(opts.get("object_hint") or ""),
            **({"bucket": raw_bucket} if raw_bucket else {}),
            "note": clean_note,
            "by": actor,
        }
        _append_jsonl_safe(fb_log, diag_entry)
        _append_jsonl_safe(trial_dir / "trial-records.jsonl", {"seq": rec_seq, **diag_entry, "companion_episode": ep_id})
        if raw_bucket:
            b_sha = sha256_16(f"{raw_kind}:{clean_note}")
            _append_jsonl_safe(
                trial_dir / "eval_buckets" / f"{raw_bucket}.jsonl",
                {"seq": rec_seq, "bucket": raw_bucket, "sample_sha16": b_sha, "certify_scoring_forbidden": (raw_bucket == "induction"), **diag_entry},
            )

        fb_sum = _sync_auto_captured_signals(
            ws_root=ws_root, scope_root=scope_root, forge_scope=forge_scope, sandbox_id=sb_id,
            target_domain=target_domain, target_cfg=target_cfg, trial_dir=trial_dir,
            comp_mod=comp_mod, engine_mod=engine_mod, ep_id=ep_id,
        )

    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "trial:record",
        "data": {
            "target_domain": target_domain,
            "forge_scope": forge_scope,
            "sandbox_id": sb_id,
            "test_scope": eff_tscope,
            "companion_episode": ep_id,
            "recorded": diag_entry,
            "companion_recorded_count": (comp_res.get("data") or {}).get("recorded_count", 1),
            "auto_captured_count": fb_sum["auto_captured_count"],
            "user_recorded_count": fb_sum["user_recorded_count"],
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已记录 {target_domain} 沙盘 {sb_id} 试车反馈 #{rec_seq}（kind={raw_kind}，checkpoint={ckpt}，归因={fb_target}），并同步写入 Companion 与诊断账本",
            "orbit_next": [
                f"./gewu.command forge trial status --target {target_domain}",
                f"./gewu.command forge trial teardown --target {target_domain}",
            ],
        },
    }


def _cmd_trial_status(
    *,
    runtime: Any,
    engine_mod: Any,
    comp_mod: Any,
    opts: Dict[str, Any],
) -> Dict[str, Any]:
    ws_root = runtime.workspace_root.resolve()
    mounts = list_active_trial_mounts(ws_root)
    raw_t = str(opts.get("target") or "").strip()
    mm_ro = str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() == "ro"

    if not raw_t and len(mounts) != 1:
        items_out: List[Dict[str, Any]] = []
        for m in mounts:
            items_out.append({
                "domain_id": m.get("domain_id"),
                "cli_alias": m.get("cli_alias"),
                "forge_scope": m.get("forge_scope"),
                "sandbox_id": m.get("sandbox_id"),
                "default_test_scope": m.get("default_test_scope"),
                "exposed_skills": m.get("exposed_skills") or [],
                "started_at": m.get("started_at"),
            })
        return {
            "ok": True,
            "guard": "QA_GATE",
            "domain": "GewuForge",
            "scope": "workshop",
            "action": "trial:status",
            "data": {
                "active_mounts_count": len(items_out),
                "active_mounts": items_out,
            },
            "capsule": {
                "tag": "[QA_GATE]",
                "summary": f"当前工作区活跃沙盘试车挂载：{len(items_out)} 个" + (f"（{', '.join(str(x['domain_id']) for x in items_out)}）" if items_out else "（可执行 forge trial start --target <Domain> 挂载新域试车）"),
                "orbit_next": (
                    [f"./gewu.command forge trial status --target {items_out[0]['domain_id']}"]
                    if items_out
                    else ["./gewu.command forge ops --mode list-scopes"]
                ),
            },
        }

    target_domain, forge_scope, sb_id, scope_root, _, trial_dir, target_cfg, mount_obj = _resolve_trial_context(
        runtime=runtime, engine_mod=engine_mod, opts=opts, require_target=True,
    )
    ep_id = str((mount_obj or {}).get("companion_episode") or f"EP-TRIAL-{sb_id}")
    if not mm_ro and trial_dir.is_dir():
        fb_sum = _sync_auto_captured_signals(
            ws_root=ws_root, scope_root=scope_root, forge_scope=forge_scope, sandbox_id=sb_id,
            target_domain=target_domain, target_cfg=target_cfg, trial_dir=trial_dir,
            comp_mod=comp_mod, engine_mod=engine_mod, ep_id=ep_id,
        )
    else:
        fb_p = trial_dir / "feedback-summary.json"
        fb_sum = json.loads(fb_p.read_text("utf-8")) if (fb_p.is_file() and not is_link_or_junction(fb_p)) else {
            "sampled_commands": 0, "auto_captured_count": 0, "user_recorded_count": 0, "error_codes": {}, "recommendations": [],
        }

    is_mounted = mount_obj is not None
    cli_alias = str(target_cfg["cli_alias"]).strip().lower()
    return {
        "ok": True,
        "guard": "QA_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "trial:status",
        "data": {
            "target_domain": target_domain,
            "cli_alias": cli_alias,
            "forge_scope": forge_scope,
            "sandbox_id": sb_id,
            "mounted": is_mounted,
            "agents_anchor": f"forge:{mount_obj['anchor_tag']}:entry" if mount_obj else None,
            "exposed_skills": list(mount_obj.get("exposed_skills") or []) if mount_obj else [],
            "companion_episode": ep_id,
            "trial_volume_uri": f"vol://GewuForge/{forge_scope}/G03-sandbox/{sb_id}/trial_data/{target_domain}-data",
            "telemetry": fb_sum,
        },
        "capsule": {
            "tag": "[QA_GATE]",
            "summary": f"{target_domain} 沙盘 {sb_id} 试车状态：{'已挂载至工作区' if is_mounted else '未挂载'}（累计命令={fb_sum.get('sampled_commands', 0)}，自动捕获问题={fb_sum.get('auto_captured_count', 0)}，指令记录建议={fb_sum.get('user_recorded_count', 0)}）",
            "orbit_next": (
                [
                    f"./gewu.command {cli_alias} status",
                    f"./gewu.command forge trial record --target {target_domain} --note \"<问题或建议>\"",
                    f"./gewu.command forge trial teardown --target {target_domain}",
                ]
                if is_mounted
                else [
                    f"./gewu.command forge optimize --target {target_domain} --scope {forge_scope} --from-sandbox {sb_id}",
                    f"./gewu.command forge certify --target {target_domain} --scope {forge_scope} --sandbox {sb_id}",
                ]
            ),
        },
    }


def _cmd_trial_step_report(
    *,
    runtime: Any,
    engine_mod: Any,
    comp_mod: Any,
    opts: Dict[str, Any],
) -> Dict[str, Any]:
    ws_root = runtime.workspace_root.resolve()
    target_domain, forge_scope, sb_id, scope_root, _, trial_dir, target_cfg, mount_obj = _resolve_trial_context(
        runtime=runtime, engine_mod=engine_mod, opts=opts, require_target=True,
    )
    step_id = str(opts.get("step_id") or "STEP-01").strip()
    st_cfg = target_cfg.get("storage") or {}
    is_singleton = str(st_cfg.get("scope_mode") or "scoped_instance") == "singleton"
    dvol = trial_dir / f"{target_domain}-data"
    deliverables: List[Dict[str, Any]] = []
    if dvol.is_dir() and not is_link_or_junction(dvol):
        sroots = [("default", dvol)] if is_singleton else [
            (p.name, p) for p in sorted(dvol.iterdir()) if p.is_dir() and not p.name.startswith((".", "_")) and not is_link_or_junction(p)
        ]
        for sc_n, sr in sroots:
            try:
                st_r = IDStore(target_cfg, sr, sc_n, mount_mode="ro")
                for cid, cr in sorted(st_r.scan_cards().items()):
                    if cr.status in COLD_STATUSES:
                        continue
                    deliverables.append({
                        "scope": sc_n,
                        "id": cid,
                        "object_type": cr.object_type,
                        "status": cr.status,
                        "title": cr.title,
                        "uri": f"vol://GewuForge/{forge_scope}/G03-sandbox/{sb_id}/trial_data/{target_domain}-data/" + (cr.rel_path if is_singleton else f"{sc_n}/{cr.rel_path}"),
                        "excerpt": comp_mod._scrub_text(cr.body.strip(), (ws_root, scope_root, trial_dir), 120),
                    })
            except Exception:  # noqa: BLE001
                continue

    saved_sp = _save_trial_savepoint(trial_dir, target_domain, step_id)
    ep_id = str((mount_obj or {}).get("companion_episode") or f"EP-TRIAL-{sb_id}")
    fb_sum = _sync_auto_captured_signals(
        ws_root=ws_root, scope_root=scope_root, forge_scope=forge_scope, sandbox_id=sb_id,
        target_domain=target_domain, target_cfg=target_cfg, trial_dir=trial_dir,
        comp_mod=comp_mod, engine_mod=engine_mod, ep_id=ep_id,
    )
    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "trial:step-report",
        "data": {
            "target_domain": target_domain,
            "forge_scope": forge_scope,
            "sandbox_id": sb_id,
            "savepoint_saved": saved_sp,
            "deliverables": deliverables,
            "auto_captured_count": fb_sum["auto_captured_count"],
            "user_recorded_count": fb_sum["user_recorded_count"],
            "step_controls": list(_STEP_CONTROLS),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已保存 {target_domain} 试车检查点 {saved_sp}（当前沙盘产物 {len(deliverables)} 项，自动捕获摩擦 {fb_sum['auto_captured_count']} 条）",
            "orbit_next": [
                f"./gewu.command forge trial record --target {target_domain} --note \"<步骤建议>\"",
                f"./gewu.command forge trial rollback --target {target_domain} --to STEP-0",
            ],
        },
    }


def _cmd_trial_rollback(
    *,
    runtime: Any,
    engine_mod: Any,
    comp_mod: Any,
    opts: Dict[str, Any],
) -> Dict[str, Any]:
    ws_root = runtime.workspace_root.resolve()
    actor = str(opts.get("actor") or "User")
    target_domain, forge_scope, sb_id, scope_root, _, trial_dir, target_cfg, mount_obj = _resolve_trial_context(
        runtime=runtime, engine_mod=engine_mod, opts=opts, require_target=True,
    )
    sp_target = str(opts.get("to") or opts.get("rollback") or "STEP-0").strip()
    restored = _restore_trial_savepoint(trial_dir, target_domain, sp_target)
    if opts.get("note"):
        ep_id = str((mount_obj or {}).get("companion_episode") or f"EP-TRIAL-{sb_id}")
        comp_ev_p = scope_root / "S10-system/companion/episodes" / ep_id / "events.jsonl"
        if comp_ev_p.parent.is_dir():
            _append_jsonl_safe(comp_ev_p, {
                "seq": len(_read_jsonl_safe(comp_ev_p)) + 1,
                "ts": utc_now_iso(),
                "actor": actor,
                "kind": "step",
                "summary": f"[回滚至 {restored}] " + comp_mod._scrub_text(opts["note"], (ws_root, scope_root, trial_dir), 160),
            })
    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "trial:rollback",
        "data": {
            "target_domain": target_domain,
            "forge_scope": forge_scope,
            "sandbox_id": sb_id,
            "restored_savepoint": restored,
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已将 {target_domain} 沙盘 {sb_id} 试车数据回滚至检查点 {restored}",
            "orbit_next": [f"./gewu.command {target_cfg['cli_alias']} status"],
        },
    }


def _cmd_trial_teardown(
    *,
    runtime: Any,
    engine_mod: Any,
    comp_mod: Any,
    opts: Dict[str, Any],
) -> Dict[str, Any]:
    ws_root = runtime.workspace_root.resolve()
    actor = str(opts.get("actor") or "User")
    mounts = list_active_trial_mounts(ws_root)
    raw_t = str(opts.get("target") or "").strip()

    if opts.get("all"):
        target_mounts = list(mounts)
    elif raw_t:
        m_hit = _find_mount(ws_root, raw_t)
        target_mounts = [m_hit] if m_hit is not None else []
    elif len(mounts) == 1:
        target_mounts = [mounts[0]]
    else:
        if not mounts:
            return {
                "ok": True,
                "guard": "DELIVERY_GATE",
                "domain": "GewuForge",
                "scope": "workshop",
                "action": "trial:teardown",
                "data": {"torn_down_count": 0, "torn_down": []},
                "capsule": {
                    "tag": "[DELIVERY_GATE]",
                    "summary": "当前工作区无活跃沙盘试车挂载，环境已处于净空状态",
                    "orbit_next": ["./gewu.command space doctor"],
                },
            }
        raise KernelError(
            "E_AMBIGUOUS_TRIAL_MOUNT",
            f"当前存在 {len(mounts)} 个活跃试车挂载（{', '.join(m['domain_id'] for m in mounts)}），请通过 --target <Domain> 或 --all 指定待拆除环境",
            recovery=["forge", "trial", "status"],
        )

    if not target_mounts and raw_t:
        # Even if already unmounted, finalize feedback summary for the specified sandbox if it exists
        target_domain, forge_scope, sb_id, scope_root, _, trial_dir, target_cfg, _ = _resolve_trial_context(
            runtime=runtime, engine_mod=engine_mod, opts=opts, require_target=True,
        )
        ep_id = f"EP-TRIAL-{sb_id}"
        fb_sum = _sync_auto_captured_signals(
            ws_root=ws_root, scope_root=scope_root, forge_scope=forge_scope, sandbox_id=sb_id,
            target_domain=target_domain, target_cfg=target_cfg, trial_dir=trial_dir,
            comp_mod=comp_mod, engine_mod=engine_mod, ep_id=ep_id,
        )
        bundle_uri = _export_forge_trial_bundle(
            scope_root=scope_root, forge_scope=forge_scope, target_domain=target_domain,
            target_cfg=target_cfg, trial_dir=trial_dir, feedback_summary=fb_sum,
        )
        return {
            "ok": True,
            "guard": "DELIVERY_GATE",
            "domain": "GewuForge",
            "scope": forge_scope,
            "action": "trial:teardown",
            "data": {
                "torn_down_count": 0,
                "target_domain": target_domain,
                "forge_scope": forge_scope,
                "sandbox_id": sb_id,
                "already_unmounted": True,
                "trial_bundle_uri": bundle_uri,
                "telemetry": fb_sum,
            },
            "capsule": {
                "tag": "[DELIVERY_GATE]",
                "summary": f"{target_domain} 试车挂载此前已拆除，已完成轨迹与建议汇总归档（自动捕获={fb_sum['auto_captured_count']}，指令记录={fb_sum['user_recorded_count']}）",
                "orbit_next": [
                    f"./gewu.command forge optimize --target {target_domain} --scope {forge_scope} --from-sandbox {sb_id}",
                    f"./gewu.command forge certify --target {target_domain} --scope {forge_scope} --sandbox {sb_id}",
                ],
            },
        }

    torn_results: List[Dict[str, Any]] = []
    last_scope = "workshop"
    orbit_cmds: List[str] = []
    for m in target_mounts:
        td = str(m["domain_id"])
        fsc = str(m["forge_scope"])
        sbid = str(m["sandbox_id"])
        ep_id = str(m.get("companion_episode") or f"EP-TRIAL-{sbid}")
        last_scope = fsc
        fb_sum: Dict[str, Any] = {"sampled_commands": 0, "auto_captured_count": 0, "user_recorded_count": 0}
        bundle_uri = ""
        try:
            _, _, sc_root = engine_mod._open_forge_volume(runtime, fsc, opts.get("rehearsal"))
            sb_d = engine_mod._resolve_sandbox_dir(sc_root, sbid)
            pkg_d = sb_d / "domain_pkg"
            tr_d = sb_d / "trial_data"
            if (pkg_d / "DOMAIN.md").is_file():
                tcfg, _ = load_and_lint_domain(pkg_d, require_full_cartridge=True)
                fb_sum = _sync_auto_captured_signals(
                    ws_root=ws_root, scope_root=sc_root, forge_scope=fsc, sandbox_id=sbid,
                    target_domain=td, target_cfg=tcfg, trial_dir=tr_d,
                    comp_mod=comp_mod, engine_mod=engine_mod, ep_id=ep_id,
                )
                bundle_uri = _export_forge_trial_bundle(
                    scope_root=sc_root, forge_scope=fsc, target_domain=td,
                    target_cfg=tcfg, trial_dir=tr_d, feedback_summary=fb_sum,
                )
                if opts.get("purge_trial_data") and (tr_d / f"{td}-data").is_dir():
                    shutil.rmtree(tr_d / f"{td}-data", ignore_errors=True)
                    shutil.rmtree(tr_d / ".trial-savepoints", ignore_errors=True)
            engine_mod._forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
                sc_root, fsc, target_domain=td, project_status="drafting",
                latest_sandbox=sbid, actor=actor, rehearsal=opts.get("rehearsal"),
            )
        except Exception:  # noqa: BLE001
            pass

        unexp = _unexpose_mount_from_workspace(ws_root, engine_mod, m)
        torn_results.append({
            "target_domain": td,
            "cli_alias": m.get("cli_alias"),
            "forge_scope": fsc,
            "sandbox_id": sbid,
            "companion_episode": ep_id,
            "trial_bundle_uri": bundle_uri,
            "sampled_commands": fb_sum.get("sampled_commands", 0),
            "auto_captured_count": fb_sum.get("auto_captured_count", 0),
            "user_recorded_count": fb_sum.get("user_recorded_count", 0),
            **unexp,
        })
        orbit_cmds.append(f"./gewu.command forge optimize --target {td} --scope {fsc} --from-sandbox {sbid}")
        orbit_cmds.append(f"./gewu.command forge certify --target {td} --scope {fsc} --sandbox {sbid}")

    first = torn_results[0]
    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": last_scope if len(torn_results) == 1 else "workshop",
        "action": "trial:teardown",
        "data": {
            "torn_down_count": len(torn_results),
            "torn_down": torn_results,
            **(first if len(torn_results) == 1 else {}),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": (
                f"已拆除 {first['target_domain']} 沙盘 {first['sandbox_id']} 试车暴露环境（清理 AGENTS.md 入口与 {len(first['removed_skills'])} 项技能链接，恢复存量链接 {len(first['restored_skills'])} 项；自动捕获摩擦={first['auto_captured_count']}，指令记录建议={first['user_recorded_count']}）"
                if len(torn_results) == 1
                else f"已拆除全部 {len(torn_results)} 个沙盘试车暴露环境并归档轨迹与建议"
            ),
            "orbit_next": orbit_cmds[:4] or ["./gewu.command space doctor"],
        },
    }


def cmd_trial(*, runtime: Any, engine_mod: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    sub, opts = _parse_trial_argv(argv)
    if sub == "help":
        return {
            "ok": True,
            "command": "trial",
            "subcommands": ["start", "record", "status", "step-report", "rollback", "teardown", "diagnose"],
            "allowed_flags": opts["allowed_flags"],
        }
    comp_mod = engine_mod._companion_module(runtime.domain_root)
    if sub == "diagnose":
        if opts.get("self"):
            raise KernelError("E_USE_CERTIFY", "母机 L3 自举出厂认证请使用 ./gewu.command forge certify --self", recovery=["forge", "certify", "--self"])
        target_domain = str(opts.get("target") or "").strip()
        if target_domain == "GewuSpace":
            raise KernelError("E_USE_CERTIFY", "空间控制面出厂认证请使用 ./gewu.command forge certify --target GewuSpace", recovery=["forge", "certify", "--target", "GewuSpace"])
        if not target_domain:
            raise KernelError("E_MISSING_TARGET", "diagnose 试车须通过 --target 指定业务域名")
        if target_domain == "GewuForge":
            raise KernelError("E_FORBIDDEN_TARGET", "母机 GewuForge 请使用 ./gewu.command forge certify --self", recovery=["forge", "certify", "--self"])
        style_mod = engine_mod._style_module(runtime.domain_root)
        linter_mod = engine_mod._tool_linter_module(runtime.domain_root)
        actor = str(opts.get("actor") or "ForgeTrialGuide")
        forge_scope = engine_mod._forge_scope_for_target(target_domain, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
        store, geng, scope_root = engine_mod._open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
        with engine_mod._workshop_lock(scope_root):
            res_tr = engine_mod._trial_in_lock(
                runtime=runtime, opts=opts, target_domain=target_domain, tmode="interactive",
                forge_scope=forge_scope, actor=actor, style_mod=style_mod, linter_mod=linter_mod,
                store=store, geng=geng, scope_root=scope_root,
            )
            tr_d = res_tr.get("data") or {}
            engine_mod._forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
                scope_root, forge_scope, target_domain=target_domain, target_kind="domain",
                project_status="drafting", latest_sandbox=str(tr_d.get("sandbox_id") or ""),
                actor=actor, rehearsal=opts.get("rehearsal"),
            )
            return res_tr
    if sub == "start":
        return _cmd_trial_start(runtime=runtime, engine_mod=engine_mod, comp_mod=comp_mod, opts=opts)
    if sub == "record":
        return _cmd_trial_record(runtime=runtime, engine_mod=engine_mod, comp_mod=comp_mod, opts=opts, stdin_text=stdin_text)
    if sub == "status":
        return _cmd_trial_status(runtime=runtime, engine_mod=engine_mod, comp_mod=comp_mod, opts=opts)
    if sub == "step-report":
        return _cmd_trial_step_report(runtime=runtime, engine_mod=engine_mod, comp_mod=comp_mod, opts=opts)
    if sub == "rollback":
        return _cmd_trial_rollback(runtime=runtime, engine_mod=engine_mod, comp_mod=comp_mod, opts=opts)
    if sub == "teardown":
        return _cmd_trial_teardown(runtime=runtime, engine_mod=engine_mod, comp_mod=comp_mod, opts=opts)
    raise KernelError("E_INVALID_TRIAL_MODE", f"未知试车子命令 '{sub}'")
