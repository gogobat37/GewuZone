#!/usr/bin/env python3
"""Zero-dependency Hybrid-10 stdio MCP server (`./gewu.command mcp [--domain <Domain>]`).

Control-plane bridge (Python 3.9+ stdlib only):
- Zero imports from GewuForge, business domains, or sealed runtime/kernel.
- Verify-Before-Expose (E8): verifies domain runtime firmware & seals against GewuSpace/packages/registry.json
  before exposing any write tools; degrades strictly to read-only tools on tamper, ro mount, or planner role.
- Single-domain projection (`--domain <Domain>`): scopes tools, object types, and MCP resources strictly to
  the selected domain so unrelated domain skills do not pollute LLM context.
- Dispatches all executions strictly through `./gewu` gateway (`shell=False`), preserving identity, ACL,
  subagent scope_allowlist, hidden_from_export read isolation, and `--expected-sha` optimistic concurrency.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Any, BinaryIO, Dict, List, Mapping, Optional, Sequence, Tuple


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


def _runtime_python(ws_root: Path) -> str:
    venv = ws_root / ".runtime/install-env/venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if (venv / "pyvenv.cfg").is_file() and py.is_file():
        return str(py)
    return sys.executable


def _discover_online_domains(ws_root: Path) -> List[Dict[str, Any]]:
    sp_mod = _load_sibling("gewu_mcp_spec", "_dispatch_spec.py")
    skip = set(sp_mod.SKIP_SCAN_DIRS) if (sp_mod is not None and hasattr(sp_mod, "SKIP_SCAN_DIRS")) else {"GewuSpace", "volumes", "packages", "packs", "docs"}
    intro = _load_sibling("gewu_mcp_introspect", "domain_introspect.py")
    out: List[Dict[str, Any]] = []
    for child in sorted(ws_root.iterdir()):
        if not child.is_dir() or child.is_symlink() or child.name.startswith((".", "_")) or child.name in skip or child.name == "docs":
            continue
        dmd = child / "DOMAIN.md"
        if not dmd.is_file() or dmd.is_symlink() or not (child / "runtime/kernel/cli.py").is_file():
            continue
        fm, _ = intro._read_frontmatter(dmd) if (intro is not None and hasattr(intro, "_read_frontmatter")) else ({}, "")
        did = str(fm.get("domain_id") or child.name)
        alias = str(fm.get("cli_alias") or child.name.lower())
        out.append({"domain_id": did, "cli_alias": alias, "path": child, "title": str(fm.get("title") or did)})
    return out


def verify_domain_seal_before_expose(ws_root: Path, dom_dir: Path, domain_id: str) -> Tuple[bool, str, str]:
    cm = _load_sibling("gewu_mcp_common", "_common.py")
    reg_p = ws_root / "GewuSpace/packages/registry.json"
    exp_fw = ""
    req_sealed = False
    dfg_mode = "off"
    if cm is not None and hasattr(cm, "read_space_governance"):
        try:
            gov = cm.read_space_governance(ws_root)
            req_sealed = bool(gov.get("require_sealed_releases") is True)
            dfg_mode = str(gov.get("domain_files_guard") or "off").strip().lower()
        except RuntimeError as exc:
            msg = str(exc)
            return False, (msg.split(":", 1)[0].strip() if msg.startswith("E_") else "E_GOVERNANCE_CORRUPT"), msg
    if reg_p.exists():
        if reg_p.is_symlink() or not reg_p.is_file():
            return False, "E_REGISTRY_CORRUPT", "registry.json 非普通文件或为符号链接"
        try:
            reg_obj = json.loads(reg_p.read_text("utf-8-sig"))
            doms_map = reg_obj.get("domains") if isinstance(reg_obj, dict) else None
            if not isinstance(doms_map, dict):
                return False, "E_REGISTRY_CORRUPT", "registry.json 缺少 domains 对象"
            ent = doms_map.get(domain_id) if isinstance(doms_map.get(domain_id), dict) else {}
            exp_fw = str(ent.get("firmware_files_sha16") or "").strip()
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return False, "E_REGISTRY_CORRUPT", f"registry.json 解析失败：{exc}"
    elif req_sealed:
        return False, "E_REGISTRY_CORRUPT", "强制封存策略下缺少 registry.json"

    rt_dir = dom_dir / "runtime"
    mp = rt_dir / "substrate-manifest.json"
    if rt_dir.is_symlink() or mp.is_symlink():
        return False, "E_FIRMWARE_SYMLINK", "runtime 或 substrate-manifest.json 禁止符号链接"
    if not mp.is_file():
        return (False, "E_FIRMWARE_MANIFEST_CORRUPT", "缺少 substrate-manifest.json") if (exp_fw or req_sealed) else (True, "", "")
    try:
        mf = json.loads(mp.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False, "E_FIRMWARE_MANIFEST_CORRUPT", "固件清单损坏"
    fmap = mf.get("files") if isinstance(mf, dict) else None
    if not isinstance(fmap, dict) or not fmap:
        return False, "E_FIRMWARE_TAMPERED", "固件清单 files 为空"
    if str(mf.get("domain_id") or "").strip() not in ("", domain_id):
        return False, "E_FIRMWARE_TAMPERED", "substrate-manifest.json domain_id 不匹配"
    act_fw = hashlib.sha256(json.dumps({k: str(v)[:16] for k, v in fmap.items()}, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    if exp_fw and act_fw != exp_fw:
        return False, "E_FIRMWARE_TAMPERED", "substrate-manifest.json 与注册表基线不一致"
    rt_real = rt_dir.resolve()
    for rel_k, exp_h in fmap.items():
        ks = str(rel_k or "")
        if not ks or "\\" in ks or ks.startswith("/") or ".." in PurePosixPath(ks).parts:
            return False, "E_FIRMWARE_TAMPERED", f"非法固件路径 {ks}"
        fp = rt_dir / ks
        if fp.is_symlink() or not fp.is_file() or rt_real not in fp.resolve().parents:
            return False, "E_FIRMWARE_TAMPERED", f"固件文件缺失或越界 runtime/{ks}"
        if hashlib.sha256(fp.read_bytes()).hexdigest()[:16] != str(exp_h)[:16]:
            return False, "E_FIRMWARE_TAMPERED", f"固件哈希不匹配 runtime/{ks}"
    for entry in sorted(rt_dir.rglob("*")):
        rrel = entry.relative_to(rt_dir)
        if rrel.as_posix() == "substrate-manifest.json":
            continue
        if entry.is_symlink():
            return False, "E_FIRMWARE_SYMLINK", f"runtime/{rrel.as_posix()}"
        if not entry.is_dir() and rrel.as_posix() not in fmap:
            return False, "E_FIRMWARE_TAMPERED", f"未登记固件文件 runtime/{rrel.as_posix()}"
    if dfg_mode == "strict" and cm is not None and hasattr(cm, "verify_domain_controlled_assets"):
        da_err = cm.verify_domain_controlled_assets(ws_root, dom_dir, domain_id)
        if da_err is not None:
            return False, str(da_err[0]), str(da_err[2])
    return True, "", ""


def build_mcp_state(ws_root: Path, env: Mapping[str, str], *, scoped_domain: str = "") -> Dict[str, Any]:
    all_doms = _discover_online_domains(ws_root)
    target_doms = all_doms
    scoped_info: Optional[Dict[str, Any]] = None
    if scoped_domain.strip():
        key = scoped_domain.strip().casefold()
        hit = next((d for d in all_doms if key in {d["domain_id"].casefold(), d["cli_alias"].casefold(), d["path"].name.casefold()}), None)
        if hit is None:
            raise ValueError(f"E_UNKNOWN_DOMAIN: 未找到业务域 '{scoped_domain}'")
        target_doms = [hit]
        scoped_info = hit

    cm = _load_sibling("gewu_mcp_common", "_common.py")
    id_mod = _load_sibling("gewu_mcp_id", "agent_identity.py")
    intro = _load_sibling("gewu_mcp_intro", "domain_introspect.py")

    eff_mm = "rw"
    if cm is not None and hasattr(cm, "resolve_effective_mount_mode"):
        try:
            eff_mm = str(cm.resolve_effective_mount_mode(ws_root, env))
        except RuntimeError:
            eff_mm = "ro"
    actor_role = "main"
    active_actor = str(env.get("GEWU_ACTOR") or "").strip()
    if id_mod is not None and hasattr(id_mod, "whoami"):
        try:
            who = id_mod.whoami(ws_root, env)
            active_actor = str(who.get("actor") or active_actor)
            rec = who.get("record")
            if isinstance(rec, Mapping):
                actor_role = str(rec.get("role") or "main").strip().lower()
        except Exception:  # noqa: BLE001
            pass

    verified_map: Dict[str, Dict[str, Any]] = {}
    tampered: Dict[str, Dict[str, str]] = {}
    for d in target_doms:
        ok_v, err_c, err_m = verify_domain_seal_before_expose(ws_root, d["path"], d["domain_id"])
        verified_map[d["cli_alias"]] = {"ok": ok_v, "domain_id": d["domain_id"], "error_code": err_c, "message": err_m}
        if not ok_v:
            tampered[d["domain_id"]] = {"error_code": err_c, "message": err_m}

    write_allowed = (not tampered) and (eff_mm != "ro") and (actor_role != "planner")
    degrade_reason = ""
    if tampered:
        first_d, first_e = next(iter(tampered.items()))
        degrade_reason = f"{first_e['error_code']}: {first_d} ({first_e['message']})"
    elif eff_mm == "ro":
        degrade_reason = "E_READONLY_MOUNT: workspace mounted read-only (ro)"
    elif actor_role == "planner":
        degrade_reason = f"E_PLANNER_READONLY: active actor '{active_actor}' has role=planner"

    dom_enum = [d["cli_alias"] for d in target_doms]
    dom_prop: Dict[str, Any] = {
        "type": "string",
        "enum": dom_enum,
        "description": f"Target Gewu domain alias ({', '.join(dom_enum)})",
        **({"default": scoped_info["cli_alias"]} if scoped_info else {}),
    }
    dom_req = [] if scoped_info else ["domain"]

    obj_types: List[str] = []
    gate_ids: List[str] = []
    decl_actions: Dict[str, Dict[str, Any]] = {}
    if scoped_info is not None and intro is not None and hasattr(intro, "build_domain_description"):
        rc_d, pl_d = intro.build_domain_description(ws_root, scoped_info["path"])
        if rc_d == 0 and isinstance(pl_d, Mapping):
            obj_types = sorted((pl_d.get("objects") or {}).keys())
            gate_ids = [str(g.get("id")) for g in (pl_d.get("gates") or []) if isinstance(g, Mapping) and g.get("id")]
        rc_a, pl_a = intro.build_domain_description(ws_root, scoped_info["path"], show_actions=True)
        if rc_a == 0 and isinstance(pl_a.get("declarative_actions"), Mapping):
            decl_actions = dict(pl_a["declarative_actions"])

    tools: List[Dict[str, Any]] = [
        {
            "name": "gewu_status",
            "description": "Read-only compass: gate status, devlog tail & active workbenches for a domain scope.",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {"type": "object", "properties": {"domain": dom_prop, "scope": {"type": "string"}}, "required": list(dom_req)},
        },
        {
            "name": "gewu_describe",
            "description": "Read-only contract introspection: objects, fields, transitions, gates, Starlark rules, tools & declarative actions.",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": dom_prop,
                    "object_type": {"type": "string", **({"enum": obj_types} if obj_types else {})},
                    "gate": {"type": "string", **({"enum": gate_ids} if gate_ids else {})},
                    "section": {"type": "string", "enum": ["overview", "rules", "tools", "actions", "views", "contract", "skill"]},
                    "skill_name": {"type": "string", "description": "Optional skill folder name when section='skill'"},
                },
                "required": list(dom_req),
            },
        },
        {
            "name": "gewu_query",
            "description": "Read-only FTS5 & primary-key card query (--id, --type, --status, --q, --brief, --usecase).",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": dom_prop, "scope": {"type": "string"}, "id": {"type": "string"},
                    "object_type": {"type": "string", **({"enum": obj_types} if obj_types else {})},
                    "status": {"type": "string"}, "q": {"type": "string"},
                    "brief": {"type": "boolean"}, "usecase": {"type": "string"}, "limit": {"type": "integer"},
                },
                "required": list(dom_req),
            },
        },
        {
            "name": "gewu_search",
            "description": "Read-only BM25 + causal-graph slice/figure/settled-card search.",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {"domain": dom_prop, "scope": {"type": "string"}, "q": {"type": "string"}, "limit": {"type": "integer"}},
                "required": [*dom_req, "q"],
            },
        },
    ]

    if write_allowed:
        tools.extend([
            {
                "name": "gewu_put",
                "description": "Atomic card create/update via gateway with optimistic lock (expected_sha required on existing cards).",
                "annotations": {"readOnlyHint": False},
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "domain": dom_prop, "scope": {"type": "string"},
                        "object_type": {"type": "string", **({"enum": obj_types} if obj_types else {})},
                        "id": {"type": "string"}, "expected_sha": {"type": "string"},
                        "fields": {"type": "object", "additionalProperties": True},
                        "body": {"type": "string"}, "actor": {"type": "string"},
                    },
                    "required": list(dom_req),
                },
            },
            {
                "name": "gewu_trash",
                "description": "Soft-offline (_inactive/) or retire/restore a card without physical file deletion.",
                "annotations": {"readOnlyHint": False},
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "domain": dom_prop, "scope": {"type": "string"}, "id": {"type": "string"},
                        "mode": {"type": "string", "enum": ["offline", "retire", "restore"]},
                        "note": {"type": "string"}, "actor": {"type": "string"},
                    },
                    "required": [*dom_req, "id"],
                },
            },
            {
                "name": "gewu_gate",
                "description": "Evaluate stage gates, prepare blind review packs, or record blind review verdicts (human signoff is restricted to human console/CLI).",
                "annotations": {"readOnlyHint": False},
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "domain": dom_prop, "scope": {"type": "string"},
                        "gate": {"type": "string", **({"enum": gate_ids} if gate_ids else {})},
                        "mode": {"type": "string", "enum": ["check", "review-pack", "record-review"]},
                        "package": {"type": "string"}, "payload": {"type": "string"},
                        "verdict": {"type": "string"}, "note": {"type": "string"},
                        "by": {"type": "string"}, "expected_sha": {"type": "string"},
                        "pack_digest": {"type": "string"}, "card_id": {"type": "string"},
                        "actor": {"type": "string"},
                    },
                    "required": list(dom_req),
                },
            },
            {
                "name": "gewu_ops",
                "description": "Controlled scope operations (init-scope, list-scopes, verify-firmware, move-subdir, shadow-diff).",
                "annotations": {"readOnlyHint": False},
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "domain": dom_prop, "scope": {"type": "string"},
                        "mode": {"type": "string"}, "title": {"type": "string"}, "actor": {"type": "string"},
                    },
                    "required": [*dom_req, "mode"],
                },
            },
            {
                "name": "gewu_workbench",
                "description": "Manage isolated <system_dir>/tmp/wb-* scratch workbenches and checkpoints inside a scope.",
                "annotations": {"readOnlyHint": False},
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "domain": dom_prop, "scope": {"type": "string"},
                        "subcmd": {"type": "string", "enum": ["open", "list", "get", "close", "discard", "checkpoint", "resume", "init", "status"]},
                        "id": {"type": "string"}, "title": {"type": "string"}, "note": {"type": "string"},
                        "batch": {"type": "string"}, "file": {"type": "string"}, "patch": {"type": "string"},
                        "status": {"type": "string"}, "topic": {"type": "string"}, "step": {"type": "string"},
                        "actor": {"type": "string"},
                    },
                    "required": [*dom_req, "subcmd"],
                },
            },
            {
                "name": "gewu_domain_tool",
                "description": "Invoke a domain-owned tools/<name>.py or shared std-ops/<name>.py utility through the gateway.",
                "annotations": {"readOnlyHint": False},
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "domain": dom_prop, "tool_name": {"type": "string"},
                        "args": {"type": "array", "items": {"type": "string"}}, "actor": {"type": "string"},
                    },
                    "required": [*dom_req, "tool_name"],
                },
            },
        ])
        for aid, aspec in sorted(decl_actions.items()):
            p_props: Dict[str, Any] = {"scope": {"type": "string"}, "actor": {"type": "string"}}
            p_req: List[str] = []
            for pk, pmeta in (aspec.get("params") or {}).items():
                if isinstance(pmeta, Mapping):
                    p_props[str(pk)] = {"type": str(pmeta.get("type") or "string"), "description": str(pmeta.get("description") or "")}
                    if pmeta.get("required", True):
                        p_req.append(str(pk))
                else:
                    p_props[str(pk)] = {"type": "string", "description": str(pmeta)}
                    p_req.append(str(pk))
            tools.append({
                "name": f"gewu_action_{aid}",
                "description": f"[Declarative Action on {scoped_info['domain_id']}] {aspec['summary']}",
                "annotations": {"readOnlyHint": False},
                "inputSchema": {"type": "object", "properties": p_props, "required": p_req},
            })

    resources: List[Dict[str, Any]] = []
    res_paths: Dict[str, Path] = {}
    for d in target_doms:
        did = d["domain_id"]
        dmd = d["path"] / "DOMAIN.md"
        if dmd.is_file() and not dmd.is_symlink():
            uri = f"gewu://{did}/DOMAIN.md"
            resources.append({"uri": uri, "name": f"{did} Contract", "mimeType": "text/markdown", "description": f"{did} domain contract"})
            res_paths[uri] = dmd
        sk_dir = d["path"] / "skills"
        if sk_dir.is_dir() and not sk_dir.is_symlink():
            for sk_md in sorted(sk_dir.glob("*/SKILL.md")):
                if sk_md.is_file() and not sk_md.is_symlink():
                    uri = f"gewu://{did}/skills/{sk_md.parent.name}/SKILL.md"
                    resources.append({"uri": uri, "name": f"{did}:{sk_md.parent.name}", "mimeType": "text/markdown", "description": f"Domain skill {sk_md.parent.name}"})
                    res_paths[uri] = sk_md
        uc_dir = d["path"] / "usecases"
        if uc_dir.is_dir() and not uc_dir.is_symlink():
            for uc_md in sorted(uc_dir.glob("*.md")):
                if uc_md.is_file() and not uc_md.is_symlink():
                    uri = f"gewu://{did}/usecases/{uc_md.name}"
                    resources.append({"uri": uri, "name": f"{did}:{uc_md.stem}", "mimeType": "text/markdown", "description": f"Verified usecase {uc_md.stem}"})
                    res_paths[uri] = uc_md

    prompts: List[Dict[str, Any]] = []
    prompt_map: Dict[str, Dict[str, Any]] = {}
    for d in target_doms:
        p_name = f"gewu-{d['cli_alias']}"
        prompts.append({
            "name": p_name,
            "description": f"加载 {d['domain_id']}（{d['cli_alias']}）编译态契约摘要与 DOMAIN.md 核心红线",
            "arguments": [],
        })
        prompt_map[p_name] = d

    dom_summary = ", ".join(f"{d['cli_alias']}({d['domain_id']})" for d in target_doms)
    l0_instructions = (
        f"GewuSpace MCP Control Plane (active domains: {dom_summary}). "
        "Mandatory protocol: (1) Before creating or updating any card, call `gewu_describe` (use section='contract' to read DOMAIN.md or section='skill' for workflow SOPs) and `gewu_status` to inspect current gates & active_constraints. "
        "(2) All mutations MUST pass through `gewu_put` / `gewu_gate` / `gewu_trash` with `--expected-sha` optimistic lock on existing cards; never bypass sealed 0444 slots or edit `runtime/`. "
        "(3) Keep outputs free of host physical paths and strictly obey stage-gate human signoff boundaries."
    )

    bound_agent_actor = (
        active_actor
        if (active_actor and active_actor.casefold() not in ("agent", "user", "admin", "superadmin", "human"))
        else ""
    )
    return {
        "ws_root": ws_root,
        "env": dict(env),
        "active_actor": bound_agent_actor,
        "scoped_domain": scoped_info["domain_id"] if scoped_info else "",
        "scoped_alias": scoped_info["cli_alias"] if scoped_info else "",
        "domains": {d["cli_alias"]: d for d in target_doms},
        "verify_before_expose": {
            "write_tools_exposed": write_allowed,
            "effective_mount_mode": eff_mm,
            "actor": active_actor,
            "actor_role": actor_role,
            "degrade_reason": degrade_reason,
            "domains": verified_map,
        },
        "instructions": l0_instructions,
        "prompts": prompts,
        "_prompt_map": prompt_map,
        "tools": tools,
        "declarative_actions": decl_actions,
        "resources": resources,
        "_resource_paths": res_paths,
    }


def _run_gateway(state: Mapping[str, Any], gw_args: List[str]) -> Tuple[int, Dict[str, Any]]:
    ws_root = Path(state["ws_root"])
    proc = subprocess.run(
        [_runtime_python(ws_root), "-I", "-X", "utf8", "-B", str(ws_root / "gewu"), *gw_args],
        cwd=str(ws_root),
        env=dict(state["env"]),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=120,
    )
    raw = (proc.stdout or proc.stderr or "").strip()
    try:
        j_pos = raw.index("{") if "{" in raw else -1
        parsed = json.loads(raw[j_pos:]) if j_pos >= 0 else {"ok": proc.returncode == 0}
    except (ValueError, json.JSONDecodeError):
        parsed = {"ok": proc.returncode == 0, "raw_output": raw[:2000]}
    return proc.returncode, parsed


def _render_tpl(val: Any, params: Mapping[str, Any]) -> str:
    s = str(val)
    for k, v in params.items():
        s = s.replace("{" + str(k) + "}", str(v))
    return s


_ALLOWED_ACTION_OPS = frozenset({"put", "gate", "query", "status", "trash"})
_HUMAN_RESERVED_CF = frozenset({"user", "admin", "superadmin", "human"})


def _resolve_mcp_actor(state: Mapping[str, Any], arguments: Mapping[str, Any]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    locked = str(state.get("active_actor") or "").strip()
    if locked and locked.casefold() in ("agent", *_HUMAN_RESERVED_CF):
        locked = ""
    req_actor = str(arguments.get("actor") or "").strip()
    if req_actor.startswith("-"):
        return None, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": "actor 参数禁止以 '-' 开头"}
    if req_actor and req_actor.casefold() in _HUMAN_RESERVED_CF:
        return None, {"ok": False, "error_code": "E_ACTOR_SPOOF_BLOCKED", "message": f"MCP 通道禁止通过 actor 参数冒用保留人类身份 '{req_actor}'"}
    req_by = str(arguments.get("by") or "").strip()
    if req_by and req_by.casefold() in _HUMAN_RESERVED_CF:
        return None, {"ok": False, "error_code": "E_ACTOR_SPOOF_BLOCKED", "message": f"MCP 通道禁止通过 by 参数冒用保留人类身份 '{req_by}'"}
    if locked:
        if req_actor and req_actor != locked:
            return None, {"ok": False, "error_code": "E_ACTOR_SPOOF_BLOCKED", "message": f"当前 MCP 会话已绑定执勤代号 '{locked}'，禁止通过 actor 参数切换或冒充 '{req_actor}'"}
        return locked, None
    return req_actor, None


def _execute_declarative_action(state: Mapping[str, Any], aid: str, arguments: Mapping[str, Any], *, eff_actor: str = "") -> Tuple[bool, Dict[str, Any]]:
    aspec = (state.get("declarative_actions") or {}).get(aid)
    if not isinstance(aspec, Mapping):
        return False, {"ok": False, "error_code": "E_UNKNOWN_ACTION", "message": f"未声明动作 '{aid}'"}
    for pk, pv in arguments.items():
        if pk == "body":
            continue
        if pv is not None and str(pv).strip().startswith("-"):
            return False, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": f"动作参数 '{pk}' 取值禁止以 '-' 开头（防止 CLI Flag 注入）"}
    alias = str(state.get("scoped_alias") or aspec.get("gateway_domain") or "")
    scope = str(arguments.get("scope") or "").strip()
    actor = eff_actor

    for pre in (aspec.get("preconditions") or []):
        if isinstance(pre, Mapping) and pre.get("id_param"):
            cid = str(arguments.get(str(pre["id_param"])) or "").strip()
            if not cid or cid.startswith("-"):
                return False, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": f"前置卡片参数 '{pre['id_param']}' 非法或以 '-' 开头"}
            q_args = [alias, "query", "--id", cid, *(["--scope", scope] if scope else []), *(["--actor", actor] if actor else [])]
            rc_q, pl_q = _run_gateway(state, q_args)
            items = ((pl_q.get("data") or {}).get("items") or []) if isinstance(pl_q, Mapping) else []
            if rc_q != 0 or not items:
                return False, {"ok": False, "error_code": "E_ACTION_PRECONDITION_FAILED", "message": f"前置校验未找到目标卡片 '{cid}'", "detail": pl_q}
            cur_item = items[0]
            want_st = pre.get("status_in")
            if isinstance(want_st, list) and str(cur_item.get("status") or "") not in [str(x) for x in want_st]:
                return False, {"ok": False, "error_code": "E_ACTION_PRECONDITION_FAILED", "message": f"卡片 '{cid}' 当前状态 '{cur_item.get('status')}' 不满足前置要求 {want_st}"}

    step_results: List[Dict[str, Any]] = []
    for st in (aspec.get("steps") or []):
        op = str(st.get("op") or "").strip().lower()
        if op not in _ALLOWED_ACTION_OPS:
            return False, {"ok": False, "error_code": "E_ACTION_OP_FORBIDDEN", "message": f"声明式动作禁止执行非白名单操作 '{op}'"}
        cmd = [alias, op]
        sc_v = _render_tpl(st["scope"], arguments) if st.get("scope") else scope
        if sc_v:
            if sc_v.lstrip().startswith("-"):
                return False, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": "动作渲染后 scope 禁止以 '-' 开头"}
            cmd.extend(["--scope", sc_v])
        if actor:
            cmd.extend(["--actor", actor])
        for fk, flag in (("type", "--type"), ("id", "--id"), ("expected_sha", "--expected-sha"), ("gate", "--id"), ("mode", "--mode"), ("q", "--q"), ("body", "--body")):
            if st.get(fk):
                rv = _render_tpl(st[fk], arguments)
                if fk != "body" and rv.lstrip().startswith("-"):
                    return False, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": f"动作渲染参数 '{fk}' 禁止以 '-' 开头"}
                cmd.extend([flag, rv])
        if st.get("status"):
            st_v = _render_tpl(st["status"], arguments)
            if st_v.lstrip().startswith("-"):
                return False, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": "status 取值禁止以 '-' 开头"}
            cmd.extend(["--set", f"status={st_v}"])
        if isinstance(st.get("set"), Mapping):
            for sk, sv in st["set"].items():
                cmd.extend(["--set", f"{sk}={_render_tpl(sv, arguments)}"])
        rc_s, pl_s = _run_gateway(state, cmd)
        step_results.append({"op": op, "exit_code": rc_s, "result": pl_s})
        if rc_s != 0:
            return False, {"ok": False, "action": aid, "failed_step": op, "steps": step_results}
    return True, {"ok": True, "action": aid, "steps": step_results}


def _call_mcp_tool(state: Mapping[str, Any], name: str, arguments: Mapping[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    exposed_names = {t["name"] for t in state["tools"]}
    vbe = state["verify_before_expose"]
    write_tools = {"gewu_put", "gewu_trash", "gewu_gate", "gewu_ops", "gewu_workbench", "gewu_domain_tool"}
    if name not in exposed_names:
        if (name in write_tools or name.startswith("gewu_action_")) and not vbe["write_tools_exposed"]:
            return False, {"ok": False, "error_code": "E_MCP_WRITE_NOT_EXPOSED", "message": f"写工具 '{name}' 未暴露（先验封条/只读保护：{vbe['degrade_reason']}）"}
        return False, {"ok": False, "error_code": "E_UNKNOWN_MCP_TOOL", "message": f"未知 MCP 工具 '{name}'"}

    actor_resolved, actor_err = _resolve_mcp_actor(state, arguments)
    if actor_err is not None or actor_resolved is None:
        return False, (actor_err or {"ok": False, "error_code": "E_ACTOR_SPOOF_BLOCKED", "message": "actor 校验未通过"})
    actor = actor_resolved

    is_action = name.startswith("gewu_action_")
    aid = name[len("gewu_action_") :] if is_action else ""
    aspec = (state.get("declarative_actions") or {}).get(aid) if is_action else None
    dom_tok = str(
        ((aspec or {}).get("gateway_domain") if is_action else None)
        or arguments.get("domain")
        or state.get("scoped_alias")
        or ""
    ).strip().lower()
    dom_map = state["domains"]
    if dom_tok not in dom_map:
        hit_d = next((al for al, d in dom_map.items() if d["domain_id"].casefold() == dom_tok), "")
        if not hit_d:
            return False, {"ok": False, "error_code": "E_UNKNOWN_DOMAIN", "message": f"域 '{dom_tok}' 不在当前 MCP 会话投影范围内（允许：{sorted(dom_map.keys())}）"}
        dom_tok = hit_d

    is_mut_action = is_action and any(
        str((st or {}).get("op") or "").strip().lower() not in ("query", "status")
        for st in ((aspec or {}).get("steps") or [{}])
    )
    ok_f, err_c, err_m = verify_domain_seal_before_expose(Path(state["ws_root"]), dom_map[dom_tok]["path"], dom_map[dom_tok]["domain_id"])
    if not ok_f and (name in write_tools or is_mut_action or is_action):
        return False, {"ok": False, "error_code": err_c, "message": f"执行前封条复核失败：{err_m}"}

    if is_action:
        return _execute_declarative_action(state, aid, arguments, eff_actor=actor)

    for chk_k in ("scope", "id", "object_type", "gate", "mode", "package", "usecase", "subcmd", "by", "expected_sha"):
        chk_v = arguments.get(chk_k)
        if chk_v is not None and str(chk_v).strip().startswith("-"):
            return False, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": f"参数 '{chk_k}' 取值禁止以 '-' 开头"}

    scope = str(arguments.get("scope") or "").strip()
    common_tail = [*(["--scope", scope] if scope else []), *(["--actor", actor] if actor else [])]

    if name == "gewu_status":
        cmd = [dom_tok, "status", *common_tail]
    elif name == "gewu_describe":
        sec = str(arguments.get("section") or "").strip().lower()
        if sec == "contract":
            dom_entry = dom_map[dom_tok]
            dmd = Path(dom_entry["path"]) / "DOMAIN.md"
            agents_p = Path(dom_entry["path"]) / "AGENTS.md"
            if not dmd.is_file() or dmd.is_symlink():
                return False, {"ok": False, "error_code": "E_CONTRACT_NOT_FOUND", "message": f"未找到域 '{dom_tok}' 的 DOMAIN.md"}
            return True, {
                "schema": "gewu.mcp-contract/v1",
                "ok": True,
                "domain_id": dom_entry["domain_id"],
                "cli_alias": dom_tok,
                "domain_md": dmd.read_text("utf-8", errors="replace"),
                "agents_md": agents_p.read_text("utf-8", errors="replace") if (agents_p.is_file() and not agents_p.is_symlink()) else "",
            }
        if sec == "skill":
            dom_entry = dom_map[dom_tok]
            sk_root = Path(dom_entry["path"]) / "skills"
            want_sk = str(arguments.get("skill_name") or "").strip()
            if want_sk:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", want_sk):
                    return False, {"ok": False, "error_code": "E_INVALID_SKILL_NAME", "message": f"非法技能名 '{want_sk}'"}
                sk_p = sk_root / want_sk / "SKILL.md"
                if not sk_p.is_file() or sk_p.is_symlink():
                    return False, {"ok": False, "error_code": "E_SKILL_NOT_FOUND", "message": f"未找到技能 '{want_sk}'"}
                return True, {
                    "schema": "gewu.mcp-skill/v1",
                    "ok": True,
                    "domain_id": dom_entry["domain_id"],
                    "skill_name": want_sk,
                    "content": sk_p.read_text("utf-8", errors="replace"),
                }
            sk_list = []
            if sk_root.is_dir() and not sk_root.is_symlink():
                for sk_md in sorted(sk_root.glob("*/SKILL.md")):
                    if sk_md.is_file() and not sk_md.is_symlink():
                        sk_list.append({"name": sk_md.parent.name, "uri": f"gewu://{dom_entry['domain_id']}/skills/{sk_md.parent.name}/SKILL.md"})
            return True, {"schema": "gewu.mcp-skill-list/v1", "ok": True, "domain_id": dom_entry["domain_id"], "skills": sk_list}
        cmd = [dom_tok, "describe"]
        if arguments.get("object_type"):
            cmd.extend(["--object", str(arguments["object_type"])])
        elif arguments.get("gate"):
            cmd.extend(["--gate", str(arguments["gate"])])
        elif sec in ("rules", "tools", "actions", "views"):
            cmd.append(f"--{sec}")
    elif name == "gewu_query":
        cmd = [dom_tok, "query", *common_tail]
        for k, fl in (("id", "--id"), ("object_type", "--type"), ("status", "--status"), ("q", "--q"), ("usecase", "--usecase"), ("limit", "--limit")):
            if arguments.get(k) not in (None, ""):
                cmd.extend([fl, str(arguments[k])])
        if arguments.get("brief"):
            cmd.append("--brief")
    elif name == "gewu_search":
        cmd = [dom_tok, "search", "--q", str(arguments.get("q") or ""), *common_tail]
        if arguments.get("limit"):
            cmd.extend(["--limit", str(arguments["limit"])])
    elif name == "gewu_put":
        norm_fields: List[Tuple[str, Any]] = []
        if isinstance(arguments.get("fields"), Mapping):
            for raw_fk, fv in arguments["fields"].items():
                fk_s = str(raw_fk).strip()
                if not fk_s or fk_s.startswith("-"):
                    return False, {"ok": False, "error_code": "E_INVALID_FIELD_NAME", "message": f"非法字段名：{raw_fk!r}"}
                fv_low = str(fv or "").strip().lower()
                if fk_s == "pre_review_status" and fv_low in ("approved", "rejected"):
                    return False, {
                        "ok": False,
                        "error_code": "E_HUMAN_SIGNOFF_REQUIRED",
                        "message": "MCP 通道禁止代办工单前置人工审阅（pre_review_status=approved/rejected），请由人类在审批台或终端确认",
                    }
                if fk_s == "created_by" and fv_low in ("user", "human", "admin", "superadmin", "owner", "root"):
                    return False, {
                        "ok": False,
                        "error_code": "E_HUMAN_SIGNOFF_REQUIRED",
                        "message": "MCP 通道禁止伪造人类建单身份（created_by=User）",
                    }
                norm_fields.append((fk_s, fv))
        cmd = [dom_tok, "put", *common_tail]
        if arguments.get("object_type"):
            cmd.extend(["--type", str(arguments["object_type"])])
        if arguments.get("id"):
            cmd.extend(["--id", str(arguments["id"])])
        if arguments.get("expected_sha"):
            cmd.extend(["--expected-sha", str(arguments["expected_sha"])])
        for fk_s, fv in norm_fields:
            val_s = json.dumps(fv, ensure_ascii=False) if isinstance(fv, (list, dict, bool)) else str(fv)
            cmd.extend(["--set", f"{fk_s}={val_s}"])
        if arguments.get("body") is not None:
            cmd.extend(["--body", str(arguments["body"])])
    elif name == "gewu_trash":
        cmd = [dom_tok, "trash", "--id", str(arguments.get("id") or ""), *common_tail]
        if arguments.get("mode"):
            cmd.extend(["--mode", str(arguments["mode"])])
        if arguments.get("note"):
            cmd.extend(["--note", str(arguments["note"])])
    elif name == "gewu_gate":
        g_mode = str(arguments.get("mode") or "").strip().lower()
        if g_mode in ("human-signoff", "freeze", "mandate", "reopen-revision", "reset-review"):
            return False, {
                "ok": False,
                "error_code": "E_HUMAN_SIGNOFF_REQUIRED",
                "message": f"MCP 通道禁止执行高危门禁人工签批或重置操作（mode={g_mode}），请由人类在 WebOS 审批台或宿主机交互终端确认",
            }
        raw_pl = arguments.get("payload")
        pl_str = json.dumps(raw_pl, ensure_ascii=False) if isinstance(raw_pl, Mapping) else str(raw_pl or "").strip()
        if g_mode == "record-review" and not pl_str:
            verdict_s = str(arguments.get("verdict") or "").strip()
            p_dig = str(arguments.get("pack_digest") or arguments.get("expected_sha") or "").strip()
            c_id = str(arguments.get("card_id") or "").strip()
            if verdict_s and (p_dig or c_id):
                note_s = str(arguments.get("note") or "")
                pl_obj: Dict[str, Any] = {
                    "reviewer": actor or "Reviewer",
                    "verdict": verdict_s,
                    "note": note_s,
                    **({"pack_digest": p_dig} if p_dig else {}),
                    **({"verdicts": {c_id: {"verdict": verdict_s, "note": note_s}}} if c_id else {}),
                }
                pl_str = json.dumps(pl_obj, ensure_ascii=False)
            else:
                return False, {
                    "ok": False,
                    "error_code": "E_MISSING_REVIEW_PAYLOAD",
                    "message": "gewu_gate mode=record-review 须传入 payload（完整盲审 JSON），或同时提供 verdict 与 pack_digest/card_id",
                }
        cmd = [dom_tok, "gate", *common_tail]
        if arguments.get("gate"):
            cmd.extend(["--id", str(arguments["gate"])])
        if g_mode:
            cmd.extend(["--mode", g_mode])
        if arguments.get("package"):
            cmd.extend(["--package", str(arguments["package"])])
        if pl_str:
            cmd.extend(["--payload", pl_str])
        if arguments.get("verdict") and g_mode != "record-review":
            cmd.extend(["--set", f"verdict={arguments['verdict']}"])
        if arguments.get("note"):
            cmd.extend(["--note", str(arguments["note"])])
        if arguments.get("by"):
            cmd.extend(["--by", str(arguments["by"])])
        if arguments.get("expected_sha"):
            cmd.extend(["--expected-sha", str(arguments["expected_sha"])])
    elif name == "gewu_ops":
        ops_mode = str(arguments.get("mode") or "").strip().lower()
        if ops_mode in ("shadow-apply", "delete-scope", "serve-socket", "cockpit"):
            return False, {
                "ok": False,
                "error_code": "E_HUMAN_SIGNOFF_REQUIRED",
                "message": f"MCP 通道禁止执行高危或驻留运维模式（mode={ops_mode}），请由人类在宿主机终端操作",
            }
        cmd = [dom_tok, "ops", "--mode", str(arguments.get("mode") or ""), *common_tail]
        if arguments.get("title"):
            cmd.extend(["--title", str(arguments["title"])])
    elif name == "gewu_workbench":
        raw_sub = str(arguments.get("subcmd") or "list").strip().lower()
        sub = "open" if raw_sub == "init" else ("list" if raw_sub == "status" else raw_sub)
        if sub not in ("open", "list", "get", "close", "discard", "checkpoint", "resume"):
            return False, {"ok": False, "error_code": "E_INVALID_WORKBENCH_SUBCMD", "message": f"未知 workbench 子命令 '{raw_sub}'"}
        for wb_k in ("id", "title", "topic", "batch", "step", "file"):
            wb_v = arguments.get(wb_k)
            if wb_v is not None and str(wb_v).strip().startswith("-"):
                return False, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": f"workbench 参数 '{wb_k}' 取值禁止以 '-' 开头"}
        cmd = [dom_tok, "tool", *(["--actor", actor] if actor else []), "workbench", sub]
        if scope:
            cmd.extend(["--scope", scope])
        if sub == "open":
            wb_title = str(arguments.get("title") or arguments.get("topic") or "MCP Workbench").strip()
            cmd.extend(["--title", wb_title])
            if actor:
                cmd.extend(["--actor", actor])
        elif sub in ("get", "close", "discard"):
            cmd.extend(["--id", str(arguments.get("id") or "").strip()])
        elif sub == "checkpoint":
            cmd.extend([
                "--id", str(arguments.get("id") or "").strip(),
                "--batch", str(arguments.get("batch") or arguments.get("step") or "").strip(),
                "--file", str(arguments.get("file") or "").strip(),
            ])
            if arguments.get("note"):
                cmd.extend(["--pause-reason", str(arguments["note"])])
        elif sub == "resume":
            cmd.extend(["--id", str(arguments.get("id") or "").strip()])
            raw_patch = arguments.get("patch")
            patches = [str(x) for x in raw_patch] if isinstance(raw_patch, list) else ([str(raw_patch)] if raw_patch else [])
            for pt in patches:
                if pt.strip().startswith("-"):
                    return False, {"ok": False, "error_code": "E_CLI_FLAG_INJECTION_BLOCKED", "message": "patch 参数禁止以 '-' 开头"}
                cmd.extend(["--patch", pt])
        rc_wb, pl_wb = _run_gateway(state, cmd)
        if rc_wb == 0 and sub == "list" and arguments.get("status") and isinstance(pl_wb.get("data"), Mapping):
            want_wb_st = str(arguments["status"]).strip()
            wbs = pl_wb["data"].get("workbenches")
            if isinstance(wbs, list):
                pl_wb["data"]["workbenches"] = [w for w in wbs if isinstance(w, Mapping) and str(w.get("status") or "") == want_wb_st]
        return (rc_wb == 0), pl_wb
    elif name == "gewu_domain_tool":
        tname_raw = str(arguments.get("tool_name") or arguments.get("tool") or "").strip()
        if not tname_raw or tname_raw.startswith("-") or not re.fullmatch(r"[a-z][a-z0-9_]{1,47}(?:\.py)?", tname_raw):
            return False, {"ok": False, "error_code": "E_INVALID_TOOL_NAME", "message": f"非法工具名称 '{tname_raw}'（禁止以 '-' 开头或包含路径字符）"}
        raw_args = [str(x) for x in (arguments.get("args") or [])] if isinstance(arguments.get("args"), list) else []
        for rtok in raw_args:
            rkey = rtok.split("=", 1)[0] if ("=" in rtok and rtok.startswith("--")) else rtok
            if rkey in ("--actor", "--by", "--badge", "--admin-token", "--admin-override"):
                return False, {
                    "ok": False,
                    "error_code": "E_ACTOR_SPOOF_BLOCKED" if rkey in ("--actor", "--by") else "E_CLI_FLAG_INJECTION_BLOCKED",
                    "message": f"gewu_domain_tool args 禁止夹带受控鉴权参数 '{rkey}'",
                }
        cmd = [dom_tok, "tool", *(["--actor", actor] if actor else []), tname_raw, *raw_args]
    else:
        return False, {"ok": False, "error_code": "E_UNKNOWN_MCP_TOOL", "message": f"未实现工具 '{name}'"}

    rc, pl = _run_gateway(state, cmd)
    return (rc == 0), pl


def handle_jsonrpc_message(state: Dict[str, Any], msg: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    method = str(msg.get("method") or "")
    has_id = "id" in msg
    req_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), Mapping) else {}

    if not has_id or method.startswith("notifications/"):
        return None
    if method == "initialize":
        req_ver = str(params.get("protocolVersion") or "2024-11-05")
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": req_ver if req_ver in ("2024-11-05", "2025-03-26") else "2024-11-05",
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"listChanged": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": {
                    "name": f"gewu-mcp{('-' + state['scoped_alias']) if state.get('scoped_alias') else ''}",
                    "version": "1.1.0",
                },
                "instructions": state.get("instructions") or "",
                "_meta": {"gewu_verify_before_expose": state["verify_before_expose"]},
                "_gewu_verify_before_expose": state["verify_before_expose"],
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": state.get("prompts") or []}}
    if method == "prompts/get":
        pname = str(params.get("name") or "").strip()
        dom_info = (state.get("_prompt_map") or {}).get(pname)
        if not isinstance(dom_info, Mapping):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Unknown prompt: {pname}"}}
        dmd = Path(dom_info["path"]) / "DOMAIN.md"
        d_txt = dmd.read_text("utf-8", errors="replace") if (dmd.is_file() and not dmd.is_symlink()) else ""
        rc_d, pl_d = _run_gateway(state, [dom_info["cli_alias"], "describe"])
        desc_txt = json.dumps(pl_d, ensure_ascii=False, indent=2) if rc_d == 0 else "{}"
        prompt_text = (
            f"# {dom_info['domain_id']} ({dom_info['cli_alias']}) 契约装载\n\n"
            f"## Compiled Contract Summary\n```json\n{desc_txt}\n```\n\n"
            f"## DOMAIN.md\n{d_txt}"
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "description": f"{dom_info['domain_id']} compiled contract and DOMAIN.md",
                "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": state["tools"]}}
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": state["resources"]}}
    if method == "resources/read":
        uri = str(params.get("uri") or "")
        fp = state["_resource_paths"].get(uri)
        if fp is None or not fp.is_file() or fp.is_symlink():
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Resource not found or out of domain scope: {uri}"}}
        return {"jsonrpc": "2.0", "id": req_id, "result": {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": fp.read_text("utf-8", errors="replace")}]}}
    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") if isinstance(params.get("arguments"), Mapping) else {}
        ok, payload = _call_mcp_tool(state, tname, targs)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "isError": not ok,
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "structuredContent": payload,
            },
        }
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


_MAX_RPC_FRAME_BYTES = 16 * 1024 * 1024


class _RpcFrameError(ValueError):
    def __init__(self, message: str, framing: str, code: int = -32700) -> None:
        super().__init__(message)
        self.framing = framing
        self.code = code


def _read_rpc_frame(stream: BinaryIO) -> Tuple[Any, str]:
    while True:
        line = stream.readline()
        if not line:
            return None, "eof"
        stripped = line.strip()
        if not stripped:
            continue
        low = stripped.lower()
        if low.startswith(b"content-length:"):
            try:
                clen = int(stripped.split(b":", 1)[1].strip())
            except ValueError as exc:
                raise _RpcFrameError(f"Invalid Content-Length header: {exc}", "header", -32700) from exc
            if clen < 0 or clen > _MAX_RPC_FRAME_BYTES:
                raise _RpcFrameError(f"Content-Length out of bounds (0..{_MAX_RPC_FRAME_BYTES}): {clen}", "header", -32600)
            while True:
                hline = stream.readline()
                if not hline or hline in (b"\r\n", b"\n"):
                    break
            body = stream.read(clen) if clen > 0 else b""
            if clen > 0 and not body:
                return None, "eof"
            try:
                return json.loads(body.decode("utf-8")), "header"
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise _RpcFrameError(f"Parse error: {exc}", "header", -32700) from exc
        if len(stripped) > _MAX_RPC_FRAME_BYTES:
            raise _RpcFrameError(f"Line frame exceeds {_MAX_RPC_FRAME_BYTES} bytes", "line", -32600)
        try:
            return json.loads(stripped.decode("utf-8")), "line"
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _RpcFrameError(f"Parse error: {exc}", "line", -32700) from exc


def _write_rpc_frame(stream: BinaryIO, payload: Any, framing: str) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "header":
        stream.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def serve_stdio(state: Dict[str, Any], stdin_buf: Optional[BinaryIO] = None, stdout_buf: Optional[BinaryIO] = None) -> int:
    in_b = stdin_buf if stdin_buf is not None else sys.stdin.buffer
    out_b = stdout_buf if stdout_buf is not None else sys.stdout.buffer
    while True:
        try:
            msg, framing = _read_rpc_frame(in_b)
        except _RpcFrameError as exc:
            _write_rpc_frame(out_b, {"jsonrpc": "2.0", "id": None, "error": {"code": exc.code, "message": str(exc)}}, exc.framing)
            continue
        except (ValueError, json.JSONDecodeError) as exc:
            _write_rpc_frame(out_b, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}, "line")
            continue
        if msg is None:
            return 0
        if isinstance(msg, list):
            if not msg:
                _write_rpc_frame(out_b, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: empty batch"}}, framing)
                continue
            batch_out: List[Dict[str, Any]] = []
            for item in msg:
                if isinstance(item, Mapping):
                    resp_i = handle_jsonrpc_message(state, item)
                    if resp_i is not None:
                        batch_out.append(resp_i)
                else:
                    batch_out.append({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            if batch_out:
                _write_rpc_frame(out_b, batch_out, framing)
        elif isinstance(msg, Mapping):
            resp = handle_jsonrpc_message(state, msg)
            if resp is not None:
                _write_rpc_frame(out_b, resp, framing)
        else:
            _write_rpc_frame(out_b, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, framing)


def dispatch_mcp_cli(ws_root: Path, argv: Sequence[str], env: Optional[Mapping[str, str]] = None) -> int:
    eff_env = dict(os.environ if env is None else env)
    scoped_dom = ""
    list_only = False
    compact = False
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if tok in ("-h", "--help", "help"):
            sys.stdout.write(json.dumps({
                "schema": "gewu.mcp-bridge/v1",
                "ok": True,
                "usage": [
                    "./gewu.command mcp [--domain <Domain>]",
                    "./gewu.command mcp [--domain <Domain>] --list-tools [--compact]",
                ],
            }, ensure_ascii=False, indent=2) + "\n")
            return 0
        if tok in ("--list-tools", "--inspect"):
            list_only = True
            i += 1
            continue
        if tok == "--compact" or tok.startswith("--compact="):
            compact = True
            i += 1
            continue
        eq = ("=" in tok and tok.startswith("--"))
        k, v = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, (str(argv[i + 1]) if i + 1 < len(argv) else ""))
        if k in ("--domain", "--target") and (eq or i + 1 < len(argv)):
            scoped_dom = v
            i += 1 if eq else 2
            continue
        if k in ("--actor", "--badge", "--mount-mode", "--trace") and (eq or i + 1 < len(argv)):
            if k == "--actor":
                eff_env["GEWU_ACTOR"] = v
            elif k == "--badge":
                eff_env["GEWU_BADGE"] = v
            elif k == "--mount-mode":
                eff_env["GEWU_MOUNT_MODE"] = v
            i += 1 if eq else 2
            continue
        sys.stdout.write(json.dumps({"ok": False, "status": "GUARD: PARAM_FIX", "error_code": "E_UNKNOWN_FLAG", "message": f"mcp 不支持参数 '{tok}'"}, ensure_ascii=False) + "\n")
        return 2

    try:
        state = build_mcp_state(ws_root.resolve(), eff_env, scoped_domain=scoped_dom)
    except ValueError as exc:
        msg = str(exc)
        ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") else "E_MCP_INIT_FAILED"
        sys.stdout.write(json.dumps({"ok": False, "status": "GUARD: PARAM_FIX", "error_code": ec, "message": msg}, ensure_ascii=False) + "\n")
        return 2

    if list_only:
        out_pl = {
            "schema": "gewu.mcp-bridge/v1",
            "ok": True,
            "scoped_domain": state["scoped_domain"] or "*",
            "verify_before_expose": state["verify_before_expose"],
            "tool_count": len(state["tools"]),
            "tools": [t["name"] for t in state["tools"]],
            "resource_count": len(state["resources"]),
            "resources": [r["uri"] for r in state["resources"]],
        }
        sys.stdout.write((json.dumps(out_pl, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(out_pl, ensure_ascii=False, indent=2)) + "\n")
        return 0
    return serve_stdio(state)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    return dispatch_mcp_cli(ws_root, list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    raise SystemExit(main())
