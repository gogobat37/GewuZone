#!/usr/bin/env python3
"""Zero-kernel on-demand domain contract, object, gate, rule & tool introspection (`./gewu <alias> describe`).

Runtime-independent control-plane tool (GewuSpace/tools/domain_introspect.py):
- Zero imports from GewuForge, business domains, or sealed runtime/kernel.
- Eliminates cold-start multi-file reading (~15-30 KB across DOMAIN.md, AGENTS.md, schema/*.yaml, rules.star)
  by returning compact, structured JSON views in <15ms.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

def _load_common(ws_root: Path) -> Any:
    cp = ws_root / "GewuSpace/tools/_common.py"
    if not cp.is_file() or cp.is_symlink():
        return None
    cached = sys.modules.get("gewu_introspect_common")
    if cached is not None and getattr(cached, "__file__", "") == str(cp):
        return cached
    spec = importlib.util.spec_from_file_location("gewu_introspect_common", str(cp))
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["gewu_introspect_common"] = mod
    spec.loader.exec_module(mod)
    return mod


def _strip_yml_comment(line: str) -> str:
    in_s = in_d = esc = False
    for idx, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_d:
            esc = True
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == "#" and not in_s and not in_d and (idx == 0 or line[idx - 1].isspace()):
            return line[:idx].rstrip()
    return line.rstrip()


def _split_yml_kv(text: str) -> Optional[Tuple[str, str]]:
    in_s = in_d = esc = False
    dep_b = dep_m = 0
    for idx, ch in enumerate(text):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_d:
            esc = True
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif not in_s and not in_d:
            if ch == "[":
                dep_b += 1
            elif ch == "]":
                dep_b -= 1
            elif ch == "{":
                dep_m += 1
            elif ch == "}":
                dep_m -= 1
            elif ch == ":" and dep_b == 0 and dep_m == 0 and (idx + 1 == len(text) or text[idx + 1].isspace()):
                key = text[:idx].strip()
                if len(key) >= 2 and key[0] == key[-1] and key[0] in ('"', "'"):
                    key = key[1:-1]
                return key, text[idx + 1 :].strip()
    return None


def _split_yml_flow(inner: str) -> List[str]:
    out: List[str] = []
    cur: List[str] = []
    in_s = in_d = esc = False
    dep_b = dep_m = 0
    for ch in inner:
        if esc:
            cur.append(ch)
            esc = False
            continue
        if ch == "\\" and in_d:
            cur.append(ch)
            esc = True
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
            cur.append(ch)
        elif ch == '"' and not in_s:
            in_d = not in_d
            cur.append(ch)
        elif not in_s and not in_d:
            if ch == "[":
                dep_b += 1
                cur.append(ch)
            elif ch == "]":
                dep_b -= 1
                cur.append(ch)
            elif ch == "{":
                dep_m += 1
                cur.append(ch)
            elif ch == "}":
                dep_m -= 1
                cur.append(ch)
            elif ch == "," and dep_b == 0 and dep_m == 0:
                pt = "".join(cur).strip()
                if pt:
                    out.append(pt)
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
    tl = "".join(cur).strip()
    if tl:
        out.append(tl)
    return out


def _parse_yml_scalar(raw: str) -> Any:
    tok = raw.strip()
    if not tok:
        return ""
    if tok.startswith("[") and tok.endswith("]"):
        inner = tok[1:-1].strip()
        return [_parse_yml_scalar(p) for p in _split_yml_flow(inner)] if inner else []
    if tok.startswith("{") and tok.endswith("}"):
        inner = tok[1:-1].strip()
        if not inner:
            return {}
        mp: Dict[str, Any] = {}
        for it in _split_yml_flow(inner):
            kv = _split_yml_kv(it)
            if kv:
                mp[kv[0]] = _parse_yml_scalar(kv[1])
        return mp
    if tok.startswith('"') and tok.endswith('"') and len(tok) >= 2:
        try:
            return json.loads(tok)
        except json.JSONDecodeError:
            return tok[1:-1]
    if tok.startswith("'") and tok.endswith("'") and len(tok) >= 2:
        return tok[1:-1].replace("''", "'")
    low = tok.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "~"):
        return None
    if re.fullmatch(r"-?(?:0|[1-9]\d*)", tok):
        return int(tok)
    if re.fullmatch(r"-?(?:0|[1-9]\d*)\.\d+", tok):
        return float(tok)
    return tok


def _parse_yaml_safe(raw: str) -> Dict[str, Any]:
    """Pure Python stdlib recursive YAML parser (supports nested dicts/lists, flow syntax & | block scalars)."""
    lines = raw.replace("\r\n", "\n").split("\n")
    n = len(lines)
    tokens: List[Tuple[int, str]] = []
    idx = 0
    while idx < n:
        raw_ln = lines[idx]
        cleaned = _strip_yml_comment(raw_ln)
        st = cleaned.strip()
        if not st or st == "---":
            idx += 1
            continue
        ind = len(cleaned) - len(cleaned.lstrip(" "))
        kv_chk = _split_yml_kv(st[2:].strip() if st.startswith("- ") else st)
        if kv_chk and kv_chk[1] in ("|", "|-", "|+", ">", ">-"):
            bmode = kv_chk[1]
            idx += 1
            blk_lines: List[str] = []
            blk_ind: Optional[int] = None
            while idx < n:
                bl = lines[idx]
                if not bl.strip():
                    blk_lines.append("")
                    idx += 1
                    continue
                bind = len(bl) - len(bl.lstrip(" "))
                if bind <= ind:
                    break
                if blk_ind is None:
                    blk_ind = bind
                blk_lines.append(bl[min(bind, blk_ind):])
                idx += 1
            joined = ("\n" if bmode.startswith("|") else " ").join(blk_lines)
            if not bmode.endswith("-"):
                joined = joined.rstrip("\n") + ("\n" if joined else "")
            else:
                joined = joined.rstrip("\n")
            prefix = "- " if st.startswith("- ") else ""
            tokens.append((ind, f"{prefix}{json.dumps(kv_chk[0])}: {json.dumps(joined)}"))
            continue
        tokens.append((ind, st))
        idx += 1

    if not tokens:
        return {}

    def p_blk(i: int, min_ind: int) -> Tuple[Any, int]:
        if i >= len(tokens) or tokens[i][0] < min_ind:
            return {}, i
        if tokens[i][1].startswith("- ") or tokens[i][1] == "-":
            return p_lst(i, tokens[i][0])
        return p_map(i, tokens[i][0])

    def p_map(i: int, min_ind: int) -> Tuple[Dict[str, Any], int]:
        mp: Dict[str, Any] = {}
        while i < len(tokens):
            ind, cnt = tokens[i]
            if ind < min_ind or ind > min_ind or cnt.startswith("- ") or cnt == "-":
                break
            kv = _split_yml_kv(cnt)
            if kv is None:
                i += 1
                continue
            k, vs = kv
            i += 1
            has_child = i < len(tokens) and (
                tokens[i][0] > min_ind or (tokens[i][0] == min_ind and (tokens[i][1].startswith("- ") or tokens[i][1] == "-"))
            )
            if vs == "":
                mp[k], i = p_blk(i, tokens[i][0]) if has_child else ({}, i)
            else:
                mp[k] = _parse_yml_scalar(vs)
        return mp, i

    def p_lst(i: int, list_ind: int) -> Tuple[List[Any], int]:
        arr: List[Any] = []
        while i < len(tokens):
            ind, cnt = tokens[i]
            if ind != list_ind or not (cnt.startswith("- ") or cnt == "-"):
                break
            rest = cnt[2:].strip() if cnt.startswith("- ") else ""
            i += 1
            if not rest:
                if i < len(tokens) and tokens[i][0] > list_ind:
                    ch, i = p_blk(i, tokens[i][0])
                else:
                    ch = None
                arr.append(ch)
                continue
            kv = None if rest.startswith(('"', "'", "[", "{")) else _split_yml_kv(rest)
            if kv:
                k, v = kv
                d: Dict[str, Any] = {}
                if v == "":
                    if i < len(tokens) and tokens[i][0] > list_ind + 2:
                        d[k], i = p_blk(i, tokens[i][0])
                    else:
                        d[k] = {}
                else:
                    d[k] = _parse_yml_scalar(v)
                if i < len(tokens) and tokens[i][0] > list_ind:
                    extra, i = p_map(i, tokens[i][0])
                    d.update(extra)
                arr.append(d)
            else:
                arr.append(_parse_yml_scalar(rest))
        return arr, i

    res, _ = p_map(0, tokens[0][0])
    return res if isinstance(res, dict) else {}


def _read_frontmatter(md_path: Path) -> Tuple[Dict[str, Any], str]:
    if not md_path.is_file() or md_path.is_symlink():
        return {}, ""
    norm = md_path.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n")
    if not norm.startswith("---\n"):
        return {}, norm
    end = norm.find("\n---\n", 4)
    if end == -1:
        return {}, norm
    return _parse_yaml_safe(norm[4:end]), norm[end + 5 :]


def _first_docstring_line(py_path: Path) -> str:
    if not py_path.is_file() or py_path.is_symlink():
        return ""
    try:
        tree = ast.parse(py_path.read_text("utf-8", errors="replace"))
        doc = ast.get_docstring(tree) or ""
        return doc.strip().splitlines()[0].strip() if doc.strip() else ""
    except SyntaxError:
        return ""


def _parse_starlark_rules(star_path: Path) -> List[Dict[str, Any]]:
    if not star_path.is_file() or star_path.is_symlink():
        return []
    src = star_path.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n")
    rules: List[Dict[str, Any]] = []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return [{"name": "<syntax_error>", "params": [], "kind": "error"}]
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            params = [a.arg for a in node.args.args]
            nm = node.name
            if nm.startswith("invariant_"):
                kind = "invariant"
            elif nm.startswith("guard_"):
                kind = "transition_guard"
            elif nm.startswith("before_put"):
                kind = "before_put"
            elif nm.startswith("gate_"):
                kind = "gate_rule"
            elif nm.startswith("_"):
                kind = "helper"
            else:
                kind = "rule"
            doc = ast.get_docstring(node) or ""
            ent: Dict[str, Any] = {"name": nm, "params": params, "kind": kind}
            if doc.strip():
                ent["summary"] = doc.strip().splitlines()[0].strip()
            rules.append(ent)
    return rules


def _collect_tools_info(ws_root: Path, dom_dir: Path, alias: str) -> Dict[str, Any]:
    dom_tools: List[Dict[str, str]] = []
    tdir = dom_dir / "tools"
    if tdir.is_dir() and not tdir.is_symlink():
        for p in sorted(tdir.glob("*.py")):
            if p.is_file() and not p.is_symlink() and p.name != "__init__.py":
                dom_tools.append({
                    "name": p.stem,
                    "source": "domain",
                    "summary": _first_docstring_line(p),
                    "command": f"./gewu.command {alias} tool {p.stem}",
                })
    hooks: List[Dict[str, str]] = []
    hdir = dom_dir / "hooks"
    if hdir.is_dir() and not hdir.is_symlink():
        for p in sorted(hdir.glob("*.py")):
            if p.is_file() and not p.is_symlink() and p.name != "__init__.py":
                hooks.append({"name": p.name, "summary": _first_docstring_line(p)})

    std_ops: List[Dict[str, str]] = []
    seen_dom = {t["name"] for t in dom_tools}
    for sdir in (dom_dir / "_bundled_std_ops", ws_root / "GewuSpace/tools/std-ops"):
        if sdir.is_dir() and not sdir.is_symlink():
            src_lbl = "bundled_std_ops" if sdir.name == "_bundled_std_ops" else "space_std_ops"
            for p in sorted(sdir.glob("*.py")):
                if p.is_file() and not p.is_symlink() and p.name != "__init__.py" and p.stem not in seen_dom:
                    seen_dom.add(p.stem)
                    std_ops.append({
                        "name": p.stem,
                        "source": src_lbl,
                        "summary": _first_docstring_line(p),
                        "command": f"./gewu.command {alias} tool {p.stem}",
                    })
    return {
        "invoke_syntax": f"./gewu.command {alias} tool <tool_name> [args...]",
        "domain_tools": dom_tools,
        "domain_hooks": hooks,
        "shared_std_ops": [t["name"] for t in std_ops],
        "shared_std_ops_details": std_ops,
    }


def _collect_skills_and_packs(ws_root: Path, dom_dir: Path, hdr: Mapping[str, Any]) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    skills: List[Dict[str, str]] = []
    sk_root = dom_dir / "skills"
    if sk_root.is_dir() and not sk_root.is_symlink():
        for sk_md in sorted(sk_root.glob("*/SKILL.md")):
            if sk_md.is_file() and not sk_md.is_symlink():
                fm, _ = _read_frontmatter(sk_md)
                skills.append({
                    "name": sk_md.parent.name,
                    "description": str(fm.get("description") or "").strip(),
                    "path": f"{dom_dir.name}/skills/{sk_md.parent.name}/SKILL.md",
                })
    packs: List[Dict[str, str]] = []
    declared_packs = hdr.get("uses_packs") if isinstance(hdr.get("uses_packs"), list) else []
    pk_root = ws_root / "packs"
    if pk_root.is_dir() and not pk_root.is_symlink():
        cands = [str(x).strip() for x in declared_packs if str(x).strip()] or [
            p.name for p in sorted(pk_root.iterdir()) if p.is_dir() and not p.name.startswith(".")
        ]
        for pid in cands:
            py = pk_root / pid / "PACK.yaml"
            if py.is_file() and not py.is_symlink():
                pm = _parse_yaml_safe(py.read_text("utf-8", errors="replace"))
                packs.append({
                    "pack_id": pid,
                    "io_mode": str(pm.get("io_mode") or ""),
                    "summary": str(pm.get("summary") or pm.get("title") or ""),
                })
    return skills, packs


_ALLOWED_DECLARATIVE_OPS = frozenset({"put", "gate", "query", "status", "trash"})


def _extract_declarative_actions(
    bp_doc: Mapping[str, Any],
    alias: str,
    *,
    dom_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    raw_act = bp_doc.get("actions")
    if not isinstance(raw_act, Mapping) or not raw_act:
        return {}
    if dom_dir is not None:
        meta_p = dom_dir / "schema/meta.yaml"
        bp_p = dom_dir / "blueprint.yaml"
        if meta_p.is_file() and not meta_p.is_symlink():
            try:
                meta_head = meta_p.read_text("utf-8-sig", errors="ignore")[:512]
            except OSError:
                return {}
            m_bp = re.search(r"\bbp_sha16=([0-9a-f]{16})\b", meta_head)
            if m_bp:
                if not bp_p.is_file() or bp_p.is_symlink():
                    return {}
                try:
                    bp_raw = bp_p.read_bytes()
                except OSError:
                    return {}
                bp_shas = {
                    hashlib.sha256(bp_raw).hexdigest()[:16],
                    hashlib.sha256(bp_raw.replace(b"\r\n", b"\n")).hexdigest()[:16],
                }
                if m_bp.group(1) not in bp_shas:
                    return {}
    forbidden = {"script", "python", "exec", "eval", "shell", "command_line", "callback", "code"}

    def _has_forbidden(node: Any) -> bool:
        if isinstance(node, Mapping):
            return any(str(k).strip().lower() in forbidden or _has_forbidden(v) for k, v in node.items())
        if isinstance(node, list):
            return any(_has_forbidden(x) for x in node)
        return False

    out: Dict[str, Any] = {}
    for aid, spec in raw_act.items():
        a_str = str(aid or "").strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,47}", a_str) or not isinstance(spec, Mapping) or _has_forbidden(spec):
            continue
        raw_steps = spec.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            continue
        if any(
            not isinstance(st, Mapping) or str(st.get("op") or "").strip().lower() not in _ALLOWED_DECLARATIVE_OPS
            for st in raw_steps
        ):
            continue
        out[a_str] = {
            "summary": str(spec.get("summary") or "").strip(),
            **({"object_type": str(spec["object_type"])} if spec.get("object_type") else {}),
            "params": dict(spec.get("params") or {}) if isinstance(spec.get("params"), Mapping) else {},
            "preconditions": list(spec.get("preconditions") or []) if isinstance(spec.get("preconditions"), list) else [],
            "steps": list(raw_steps),
            "mcp_tool": f"gewu_action_{a_str}",
            "gateway_domain": alias,
        }
    return out


def build_domain_description(
    ws_root: Path,
    dom_dir: Path,
    *,
    obj_filter: str = "",
    gate_filter: str = "",
    show_rules: bool = False,
    show_tools: bool = False,
    show_views: bool = False,
    show_actions: bool = False,
) -> Tuple[int, Dict[str, Any]]:
    hdr, _ = _read_frontmatter(dom_dir / "DOMAIN.md")
    did = str(hdr.get("domain_id") or dom_dir.name)
    alias = str(hdr.get("cli_alias") or dom_dir.name.lower())
    tier = str(hdr.get("domain_tier") or "declarative")
    bp_path = dom_dir / "blueprint.yaml"
    bp_doc = _parse_yaml_safe(bp_path.read_text("utf-8-sig")) if (bp_path.is_file() and not bp_path.is_symlink()) else {}

    sdir = dom_dir / "schema"
    rd_s = lambda fn: _parse_yaml_safe((sdir / fn).read_text("utf-8-sig")) if ((sdir / fn).is_file() and not (sdir / fn).is_symlink()) else {}
    lay = rd_s("layout.yaml")
    meta = rd_s("meta.yaml")
    lc = rd_s("lifecycle.yaml")
    gdoc = rd_s("gates.yaml")
    vdoc = rd_s("views.yaml")
    star_rules = _parse_starlark_rules(sdir / "rules.star")
    decl_actions = _extract_declarative_actions(bp_doc, alias, dom_dir=dom_dir)

    parts = lay.get("partitions") if isinstance(lay.get("partitions"), dict) else {}
    meta_objs = meta.get("objects") if isinstance(meta.get("objects"), dict) else {}
    lc_objs = lc.get("objects") if isinstance(lc.get("objects"), dict) else {}
    bp_objs = bp_doc.get("objects") if isinstance(bp_doc.get("objects"), dict) else {}
    domain_traits = bp_doc.get("traits") if isinstance(bp_doc.get("traits"), list) else []

    merged_objs: Dict[str, Dict[str, Any]] = {}
    for ot, osp in meta_objs.items():
        if not isinstance(osp, dict):
            continue
        lsp = lc_objs.get(ot) if isinstance(lc_objs.get(ot), dict) else {}
        bsp = bp_objs.get(ot) if isinstance(bp_objs.get(ot), dict) else {}
        m = {**osp, **lsp}
        pk = str(m.get("partition") or "")
        odir = str(m.get("dir") or (parts.get(pk) if pk in parts else ""))
        req = list(dict.fromkeys([*(m.get("required") or []), *(m.get("required_fields") or [])]))
        opt = list(dict.fromkeys([*(m.get("optional") or []), *(m.get("optional_fields") or [])]))
        sts = list(m.get("statuses") or ["active"])
        merged_objs[ot] = {
            "prefix": str(m.get("prefix") or ""),
            "dir": odir,
            **({"partition": pk} if pk else {}),
            **({"role": str(m["role"])} if m.get("role") else {}),
            "initial_status": sts[0] if sts else "active",
            "statuses": sts,
            **({"settled_statuses": list(m["settled_statuses"])} if m.get("settled_statuses") else {}),
            "required_fields": req,
            "optional_fields": opt,
            **({"enums": dict(m["enums"])} if m.get("enums") else {}),
            **({"types": dict(m["types"])} if m.get("types") else {}),
            **({"defaults": dict(m["defaults"])} if m.get("defaults") else {}),
            **({"transitions": dict(m["transitions"])} if m.get("transitions") else {}),
            **({"upstream_types": list(m["upstream_types"])} if m.get("upstream_types") else {}),
            **({"traits": list(bsp["traits"])} if isinstance(bsp.get("traits"), list) and bsp["traits"] else {}),
            "_raw": m,
        }

    gates_list = [g for g in (gdoc.get("gates") or []) if isinstance(g, dict)]
    tools_info = _collect_tools_info(ws_root, dom_dir, alias)

    if obj_filter:
        key = obj_filter.strip()
        hit_ot = key if key in merged_objs else next(
            (ot for ot, sp in merged_objs.items() if sp["prefix"].casefold() == key.casefold()),
            "",
        )
        if not hit_ot:
            return 2, {
                "ok": False,
                "status": "GUARD: PARAM_FIX",
                "terminal": False,
                "error_code": "E_UNKNOWN_OBJECT_TYPE",
                "message": f"域 '{did}' 未声明对象类型 '{obj_filter}'",
                "available_objects": list(merged_objs.keys()),
                "recovery_argv": [alias, "describe"],
            }
        sp = dict(merged_objs[hit_ot])
        raw_m = sp.pop("_raw", {})
        rel_rules = [
            r for r in star_rules
            if r["name"] in ("before_put", f"before_put_{hit_ot}", f"invariant_{hit_ot}")
            or r["name"].startswith(f"guard_{hit_ot}_to_")
        ]
        for k_ex in ("attachments", "subitem_index", "package_policy", "status_buckets", "path_template", "invariants", "transition_guards", "require_mermaid"):
            if k_ex in raw_m:
                sp[k_ex] = raw_m[k_ex]
        return 0, {
            "schema": "gewu.domain-describe/v1",
            "ok": True,
            "domain_id": did,
            "cli_alias": alias,
            "mode": "object",
            "object_type": hit_ot,
            "spec": sp,
            "matched_starlark_rules": rel_rules,
            "put_template_command": f"./gewu.command {alias} put --type {hit_ot} --template",
        }

    if gate_filter:
        gid_q = gate_filter.strip()
        hit_g = next((g for g in gates_list if str(g.get("id") or "").casefold() == gid_q.casefold()), None)
        if hit_g is None:
            return 2, {
                "ok": False,
                "status": "GUARD: PARAM_FIX",
                "terminal": False,
                "error_code": "E_UNKNOWN_GATE_ID",
                "message": f"域 '{did}' 未声明门禁 '{gate_filter}'",
                "available_gates": [str(g.get("id") or "") for g in gates_list],
                "recovery_argv": [alias, "describe"],
            }
        gid_real = str(hit_g.get("id") or "")
        rub_rel = str(hit_g.get("rubric") or "").strip()
        rub_txt = ""
        if rub_rel and (dom_dir / rub_rel).is_file() and not (dom_dir / rub_rel).is_symlink():
            rub_txt = (dom_dir / rub_rel).read_text("utf-8", errors="replace").strip()
        rel_grules = [r for r in star_rules if r["name"].lower() == f"gate_{gid_real.lower()}"]
        return 0, {
            "schema": "gewu.domain-describe/v1",
            "ok": True,
            "domain_id": did,
            "cli_alias": alias,
            "mode": "gate",
            "gate": hit_g,
            **({"rubric_markdown": rub_txt} if rub_txt else {}),
            "matched_starlark_rules": rel_grules,
        }

    if show_actions:
        return 0, {
            "schema": "gewu.domain-describe/v1",
            "ok": True,
            "domain_id": did,
            "cli_alias": alias,
            "mode": "actions",
            "declarative_actions": decl_actions,
        }

    if show_tools:
        return 0, {
            "schema": "gewu.domain-describe/v1",
            "ok": True,
            "domain_id": did,
            "cli_alias": alias,
            "mode": "tools",
            **tools_info,
            **({"declarative_actions": decl_actions} if decl_actions else {}),
        }

    if show_rules:
        dict_files = sorted(
            p.stem for p in sdir.glob("*.yaml")
            if p.is_file() and p.name not in ("layout.yaml", "meta.yaml", "lifecycle.yaml", "gates.yaml", "views.yaml")
        ) if sdir.is_dir() else []
        return 0, {
            "schema": "gewu.domain-describe/v1",
            "ok": True,
            "domain_id": did,
            "cli_alias": alias,
            "mode": "rules",
            "blueprint_present": bp_path.is_file(),
            "domain_traits": domain_traits,
            "object_traits": {ot: sp["traits"] for ot, sp in merged_objs.items() if sp.get("traits")},
            "methodology_dicts": dict_files,
            "starlark_functions": [r for r in star_rules if r["kind"] != "helper"],
        }

    if show_views:
        return 0, {
            "schema": "gewu.domain-describe/v1",
            "ok": True,
            "domain_id": did,
            "cli_alias": alias,
            "mode": "views",
            "views": vdoc,
        }

    skills, packs = _collect_skills_and_packs(ws_root, dom_dir, hdr)
    compact_objs = {ot: {k: v for k, v in sp.items() if k not in ("_raw", "defaults", "types")} for ot, sp in merged_objs.items()}
    compact_gates = [
        {
            "id": g.get("id"),
            "name": g.get("name", ""),
            **({"depends_on": g["depends_on"]} if g.get("depends_on") else {}),
            **({"required_objects": g["required_objects"]} if g.get("required_objects") else {}),
            **({"status_in": g["status_in"]} if g.get("status_in") else {}),
            "blind_review": bool(g.get("rubric")),
            "human_signoff_required": bool(g.get("human_signoff_required")),
            **({"hooks": g["hooks"]} if g.get("hooks") else {}),
        }
        for g in gates_list
    ]
    return 0, {
        "schema": "gewu.domain-describe/v1",
        "ok": True,
        "domain_id": did,
        "cli_alias": alias,
        "title": str(hdr.get("title") or did),
        "domain_tier": tier,
        "blueprint_present": bp_path.is_file(),
        "workflow_topology": str(hdr.get("workflow_topology") or "stage_gate"),
        "storage": {
            "scope_mode": str(lay.get("scope_mode") or "scoped_instance"),
            "id_mode": str(lay.get("id_mode") or "compact_hash"),
            "system_dir": str(lay.get("system_dir") or "90-system"),
            "zones": {zk: (zv.get("kind") if isinstance(zv, dict) else zv) for zk, zv in (lay.get("zones") or {}).items()} if isinstance(lay.get("zones"), dict) else {},
            "partitions": parts,
        },
        "objects": compact_objs,
        "gates": compact_gates,
        **({"declarative_actions": {k: v["summary"] for k, v in decl_actions.items()}} if decl_actions else {}),
        "rules_summary": {
            "domain_traits": domain_traits,
            "starlark_rules": [r["name"] for r in star_rules if r["kind"] != "helper"],
        },
        "tools": {
            "invoke_syntax": tools_info["invoke_syntax"],
            "domain_tools": [t["name"] for t in tools_info["domain_tools"]],
            "domain_hooks": [h["name"] for h in tools_info["domain_hooks"]],
            "shared_std_ops": tools_info["shared_std_ops"],
        },
        "skills": skills,
        **({"shared_packs": packs} if packs else {}),
        "drilldown_hints": [
            f"./gewu.command {alias} describe --object <type>",
            f"./gewu.command {alias} describe --gate <G1>",
            f"./gewu.command {alias} describe --rules",
            f"./gewu.command {alias} describe --tools",
            *([f"./gewu.command {alias} describe --actions"] if decl_actions else []),
        ],
    }


def dispatch_describe_cli(ws_root: Path, dom_dir: Path, argv: Sequence[str]) -> Tuple[int, Dict[str, Any]]:
    obj_f, gate_f = "", ""
    show_rules = show_tools = show_views = show_actions = False
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if tok in ("-h", "--help", "help"):
            hdr, _ = _read_frontmatter(dom_dir / "DOMAIN.md")
            al = str(hdr.get("cli_alias") or dom_dir.name.lower())
            return 0, {
                "schema": "gewu.domain-describe/v1",
                "ok": True,
                "usage": [
                    f"./gewu.command {al} describe [--compact]",
                    f"./gewu.command {al} describe --object <object_type|PREFIX>",
                    f"./gewu.command {al} describe --gate <gate_id>",
                    f"./gewu.command {al} describe --rules",
                    f"./gewu.command {al} describe --tools",
                    f"./gewu.command {al} describe --actions",
                    f"./gewu.command {al} describe --views",
                ],
            }
        if tok == "--compact" or tok.startswith("--compact="):
            i += 1
            continue
        if tok == "--rules":
            show_rules = True
            i += 1
            continue
        if tok == "--tools":
            show_tools = True
            i += 1
            continue
        if tok == "--actions":
            show_actions = True
            i += 1
            continue
        if tok == "--views":
            show_views = True
            i += 1
            continue
        k, v, eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, (str(argv[i + 1]) if i + 1 < len(argv) else ""), False)
        if k in ("--actor", "--trace", "--mount-mode", "--scope") and (eq or i + 1 < len(argv)):
            i += 1 if eq else 2
            continue
        if k in ("--object", "--type") and (eq or i + 1 < len(argv)):
            obj_f = v
            i += 1 if eq else 2
            continue
        if k == "--gate" and (eq or i + 1 < len(argv)):
            gate_f = v
            i += 1 if eq else 2
            continue
        return 2, {
            "ok": False,
            "status": "GUARD: PARAM_FIX",
            "terminal": False,
            "error_code": "E_UNKNOWN_FLAG",
            "message": f"describe 不支持参数 '{tok}'",
            "recovery_argv": [dom_dir.name.lower(), "describe", "--help"],
        }

    rc, payload = build_domain_description(
        ws_root,
        dom_dir,
        obj_filter=obj_f,
        gate_filter=gate_f,
        show_rules=show_rules,
        show_tools=show_tools,
        show_views=show_views,
        show_actions=show_actions,
    )
    cm = _load_common(ws_root)
    if cm is not None and hasattr(cm, "redact_host_paths"):
        payload = cm.redact_host_paths(payload, ws_root=ws_root)
    return rc, payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    dom_arg = ""
    rest: List[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--domain-dir" and i + 1 < len(args):
            dom_arg = args[i + 1]
            i += 2
            continue
        if args[i].startswith("--domain-dir="):
            dom_arg = args[i].split("=", 1)[1]
            i += 1
            continue
        rest.append(args[i])
        i += 1
    compact = any(t == "--compact" or t.startswith("--compact=true") for t in rest)
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    raw_dom = dom_arg or os.environ.get("GEWU_CARTRIDGE_PATH") or ""
    if not raw_dom and any(t in ("-h", "--help") for t in rest):
        sys.stdout.write(json.dumps({"schema": "gewu.domain-describe/v1", "ok": True, "usage": ["./gewu.command <alias> describe [--object <type>] [--gate <id>] [--rules] [--tools] [--actions]"]}, ensure_ascii=False) + "\n")
        return 0
    dom_dir = Path(raw_dom).resolve() if raw_dom else ws_root
    rc, payload = dispatch_describe_cli(ws_root, dom_dir, rest)
    txt = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if compact else json.dumps(payload, ensure_ascii=False, indent=2)
    sys.stdout.write(txt + "\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

