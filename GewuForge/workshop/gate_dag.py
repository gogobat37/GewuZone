#!/usr/bin/env python3
"""Single-source pure-stdlib Gate DAG topology analyzer & Split-Join static safety checker.

Owned by GewuForge workshop (`GewuForge/workshop/gate_dag.py`) and shared by
`fast_check.py`, `blueprint_compiler.py`, L3 tests, and `GewuWeb/domain_manager.py`
to eliminate reverse imports from GewuForge into GewuWeb.
"""
from __future__ import annotations

import ast
from collections import deque
from pathlib import Path
import re
import sys as _sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

_KERNEL_EXPR_CACHE: Optional[Tuple[Any, Any, Any, Any]] = None


def _get_kernel_expr() -> Tuple[Any, Any, Any, Any]:
    global _KERNEL_EXPR_CACHE
    if _KERNEL_EXPR_CACHE is not None:
        return _KERNEL_EXPR_CACHE
    rt_dir = str(Path(__file__).resolve().parents[1] / "runtime")
    if rt_dir not in _sys.path:
        _sys.path.insert(0, rt_dir)
    from kernel.codec import AttrDict
    from kernel.expr import ExprError, compile_and_check_expr, eval_expr
    _KERNEL_EXPR_CACHE = (AttrDict, ExprError, compile_and_check_expr, eval_expr)
    return _KERNEL_EXPR_CACHE

_SAFE_GATE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
_SAFE_RUBRIC_RE = re.compile(r"^rubrics/[A-Za-z0-9][A-Za-z0-9._-]{0,79}\.md$")
_MODE_EQ_RE = re.compile(r"""\b([A-Za-z_][A-Za-z0-9_]*)\s*==\s*(?:"([^"\\]+)"|'([^'\\]+)')""")


def validate_gates_spec(
    gates: Sequence[Mapping[str, Any]],
    objects: Optional[Mapping[str, Any]] = None,
) -> Tuple[bool, str, str]:
    """Validate gate definitions, object references, loopback targets, and DAG acyclicity."""
    if not gates:
        return False, "E_GATES_EMPTY", "域至少须包含 1 个门禁节点"
    if len(gates) > 24:
        return False, "E_GATES_LIMIT", "单域门禁节点数上限为 24 个"
    seen: Set[str] = set()
    by_id: Dict[str, Mapping[str, Any]] = {}
    obj_keys = set(objects.keys()) if isinstance(objects, Mapping) else set()
    for g in gates:
        if not isinstance(g, Mapping):
            return False, "E_INVALID_GATE", "门禁条目须为映射字典"
        gid = str(g.get("id") or "").strip()
        if not _SAFE_GATE_ID_RE.fullmatch(gid):
            return False, "E_INVALID_GATE_ID", f"门禁编号 '{gid}' 非法（须字母开头，仅含字母/数字/_/-）"
        if gid in seen:
            return False, "E_DUPLICATE_GATE_ID", f"门禁编号 '{gid}' 重复"
        if not str(g.get("name") or "").strip():
            return False, "E_EMPTY_GATE_NAME", f"门禁 '{gid}' 缺少名称"
        gs = str(g.get("gate_scope") or "instance").strip().lower()
        if gs not in ("instance", "package"):
            return False, "E_INVALID_GATE_SCOPE", f"门禁 '{gid}' gate_scope 仅支持 instance 或 package"
        rub = str(g.get("rubric") or "").strip()
        if rub and not _SAFE_RUBRIC_RE.fullmatch(rub):
            return False, "E_INVALID_RUBRIC_PATH", f"门禁 '{gid}' rubric 路径须为 rubrics/<名称>.md：{rub}"
        if obj_keys:
            for ro in (g.get("required_objects") or []):
                if str(ro) not in obj_keys:
                    return False, "E_UNKNOWN_OBJECT_REF", f"门禁 '{gid}' 引用了未定义对象 '{ro}'"
            for tt in (g.get("target_types") or []):
                if str(tt) not in obj_keys:
                    return False, "E_UNKNOWN_OBJECT_REF", f"门禁 '{gid}' target_types 引用了未定义对象 '{tt}'"
            for sk in ((g.get("status_in") or {}).keys() if isinstance(g.get("status_in"), Mapping) else []):
                if str(sk) not in obj_keys:
                    return False, "E_UNKNOWN_OBJECT_REF", f"门禁 '{gid}' status_in 引用了未定义对象 '{sk}'"
        for cc in (g.get("conditional_checks") or []):
            if isinstance(cc, Mapping):
                crub = str(cc.get("rubric") or "").strip()
                if crub and not _SAFE_RUBRIC_RE.fullmatch(crub):
                    return False, "E_INVALID_RUBRIC_PATH", f"门禁 '{gid}' 条件支干 rubric 路径非法：{crub}"
                if obj_keys:
                    for ro in (cc.get("required_objects") or []):
                        if str(ro) not in obj_keys:
                            return False, "E_UNKNOWN_OBJECT_REF", f"门禁 '{gid}' conditional_checks 引用了未定义对象 '{ro}'"
        seen.add(gid)
        by_id[gid] = g

    in_deg: Dict[str, int] = {gid: 0 for gid in seen}
    adj: Dict[str, List[str]] = {gid: [] for gid in seen}
    for gid, g in by_id.items():
        for dep in (g.get("depends_on") or []):
            d = str(dep).strip()
            if d == gid:
                return False, "E_GATE_SELF_LOOP", f"门禁 '{gid}' 不能依赖自身"
            if d not in seen:
                return False, "E_UNKNOWN_DEPENDS_ON", f"门禁 '{gid}' 依赖的前置门禁 '{d}' 不存在"
            adj[d].append(gid)
            in_deg[gid] += 1
        for lb in (g.get("loopbacks") or []):
            if isinstance(lb, Mapping):
                tgt = str(lb.get("to") or "").strip()
                if not tgt or tgt == gid or tgt not in seen:
                    return False, "E_GATE_LOOPBACK_INVALID", f"门禁 '{gid}' 回跳目标 '{tgt}' 非法或不存在"

    q = deque([gid for gid, deg in in_deg.items() if deg == 0])
    visited = 0
    while q:
        cur = q.popleft()
        visited += 1
        for nxt in adj[cur]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                q.append(nxt)
    if visited != len(seen):
        cyc = sorted(gid for gid, deg in in_deg.items() if deg > 0)
        return False, "E_GATE_CYCLE", f"门禁依赖存在环路（{', '.join(cyc)}），必须保持有向无环图（DAG）"
    return True, "", "ok"


def analyze_gate_dag(gates: Sequence[Mapping[str, Any]], domain_id: str = "") -> Dict[str, Any]:
    """Compute layered DAG layout, mainline path, parallel branches, split/join roles, conditional branches & loopbacks."""
    order = [str(g.get("id") or "") for g in gates if isinstance(g, Mapping) and str(g.get("id") or "")]
    by_id = {str(g.get("id") or ""): g for g in gates if isinstance(g, Mapping) and str(g.get("id") or "")}
    parents: Dict[str, List[str]] = {gid: [str(d) for d in (by_id[gid].get("depends_on") or []) if str(d) in by_id] for gid in order}
    children: Dict[str, List[str]] = {gid: [] for gid in order}
    for gid, ps in parents.items():
        for p in ps:
            children[p].append(gid)

    in_deg = {gid: len(parents[gid]) for gid in order}
    q = deque([gid for gid in order if in_deg[gid] == 0])
    topo: List[str] = []
    depth: Dict[str, int] = {gid: 0 for gid in order}
    pred_longest: Dict[str, str] = {}
    while q:
        u = q.popleft()
        topo.append(u)
        for v in children[u]:
            if depth[u] + 1 > depth[v]:
                depth[v] = depth[u] + 1
                pred_longest[v] = u
            in_deg[v] -= 1
            if in_deg[v] == 0:
                q.append(v)

    has_cycle = len(topo) != len(order)
    for gid in order:
        if gid not in topo:
            topo.append(gid)

    mainline_set: Set[str] = set()
    mainline_path: List[str] = []
    if topo:
        max_d = max(depth.values(), default=0)
        deepest = [gid for gid in order if depth.get(gid, 0) == max_d]
        cur = deepest[-1] if deepest else topo[-1]
        guard = 0
        while cur and guard < len(order) + 2:
            mainline_path.append(cur)
            mainline_set.add(cur)
            cur = pred_longest.get(cur, "")
            guard += 1
        mainline_path.reverse()

    layers_map: Dict[int, List[str]] = {}
    for gid in order:
        layers_map.setdefault(depth.get(gid, 0), []).append(gid)

    layers: List[List[str]] = []
    for lv in sorted(layers_map.keys()):
        nodes = layers_map[lv]
        nodes.sort(key=lambda x: (0 if x in mainline_set else 1, order.index(x)))
        layers.append(nodes)

    branch_ids = [gid for gid in order if gid not in mainline_set]
    split_ids = [gid for gid in order if len(children[gid]) > 1]
    join_ids = [gid for gid in order if len(parents[gid]) > 1]

    edges: List[Dict[str, Any]] = []
    for gid in order:
        ps = parents[gid]
        for p in ps:
            if p in mainline_set and gid in mainline_set and len(ps) == 1:
                kind = "mainline"
            elif len(ps) > 1:
                kind = "join"
            else:
                kind = "branch"
            edges.append({"from": p, "to": gid, "kind": kind})

    cond_branches: List[Dict[str, Any]] = []
    for gid in order:
        for idx, cc in enumerate(by_id[gid].get("conditional_checks") or []):
            if isinstance(cc, Mapping):
                cond_branches.append({
                    "parent_gate": gid,
                    "index": idx,
                    "when": str(cc.get("when") or ""),
                    "required_objects": list(cc.get("required_objects") or []),
                    "rubric": str(cc.get("rubric") or ""),
                })

    node_roles: Dict[str, str] = {}
    for gid in order:
        if len(parents[gid]) > 1:
            node_roles[gid] = "join"
        elif gid not in mainline_set or len(layers_map.get(depth.get(gid, 0), [])) > 1:
            node_roles[gid] = (
                "mainline"
                if (gid in mainline_set and len(layers_map.get(depth.get(gid, 0), [])) == 1)
                else ("parallel_main" if gid in mainline_set else "branch")
            )
        else:
            node_roles[gid] = "mainline"

    loopbacks: List[Dict[str, str]] = []
    seen_lb: Set[Tuple[str, str]] = set()
    for gid in order:
        for lb in (by_id[gid].get("loopbacks") or []):
            if isinstance(lb, Mapping):
                tgt = str(lb.get("to") or "").strip()
                if tgt in by_id and tgt != gid and (gid, tgt) not in seen_lb:
                    seen_lb.add((gid, tgt))
                    loopbacks.append({"from": gid, "to": tgt, "label": str(lb.get("label") or f"退回 {tgt}").strip()})

    if not loopbacks:
        did_cf = str(domain_id or "").strip().casefold()
        builtin_lbs: List[Tuple[str, str, str]] = []
        if did_cf == "gewuproduct":
            builtin_lbs = [
                ("G07", "G06", "漏场景退回 G06"),
                ("G12", "G10", "原型不达标退 G10"),
                ("G13", "G12", "终审打回重验"),
            ]
        for fr, to, lbl in builtin_lbs:
            if fr in by_id and to in by_id and (fr, to) not in seen_lb:
                seen_lb.add((fr, to))
                loopbacks.append({"from": fr, "to": to, "label": lbl})

    return {
        "order": order,
        "layers": layers,
        "depth": depth,
        "mainline_ids": mainline_path,
        "branch_ids": branch_ids,
        "split_ids": split_ids,
        "join_ids": join_ids,
        "node_roles": node_roles,
        "edges": edges,
        "conditional_branches": cond_branches,
        "loopbacks": loopbacks,
        "has_cycle": has_cycle,
        "branch_count": len(branch_ids) + len(cond_branches),
        "loopback_count": len(loopbacks),
    }


class _EvalObj:
    def __init__(self, data: Mapping[str, Any]) -> None:
        self._d = dict(data)

    def __getattr__(self, key: str) -> Any:
        return self._d.get(key, "")


class _EvalCards:
    def __init__(self, by_type: Mapping[str, List[_EvalObj]]) -> None:
        self._by = dict(by_type)

    def __getattr__(self, key: str) -> List[_EvalObj]:
        return self._by.get(key, [])


def _safe_eval_when(expr: str, cards_map: Mapping[str, List[_EvalObj]], pkg_obj: Optional[_EvalObj] = None) -> Optional[bool]:
    """Safely evaluate a gate conditional_checks `when` expression over synthetic cards via kernel AST whitelist."""
    AttrDict, ExprError, _, eval_expr = _get_kernel_expr()
    cards_attr = AttrDict({
        str(k): [AttrDict(item._d) for item in (v or ())]
        for k, v in cards_map.items()
    })
    pkg_attr = AttrDict(pkg_obj._d) if pkg_obj is not None else AttrDict()
    try:
        return bool(eval_expr(expr, {"cards": cards_attr, "pkg": pkg_attr}, auto_blame=False).passed)
    except (ExprError, Exception):
        return None


def _ancestors_of(gid: str, parents: Mapping[str, Sequence[str]]) -> Set[str]:
    vis: Set[str] = set()
    stk = list(parents.get(gid) or ())
    while stk:
        u = stk.pop()
        if u not in vis:
            vis.add(u)
            stk.extend(parents.get(u) or ())
    return vis


def check_gate_dag_safety(domain_id: str, cfg: Mapping[str, Any]) -> List[str]:
    """Static Gate DAG validation: topology acyclicity, `when` syntax & Split-Join anti-deadlock reachability."""
    gates_raw = cfg.get("gates") if isinstance(cfg.get("gates"), list) else []
    objs = cfg.get("objects") if isinstance(cfg.get("objects"), Mapping) else {}
    if not gates_raw:
        return []

    errs: List[str] = []
    ok, code, msg = validate_gates_spec(gates_raw, objs)
    if not ok:
        errs.append(f"{domain_id}/gates: {code}: {msg}")
        return errs

    by_id: Dict[str, Mapping[str, Any]] = {str(g.get("id") or ""): g for g in gates_raw if isinstance(g, Mapping) and str(g.get("id") or "")}
    parents: Dict[str, List[str]] = {gid: [str(d) for d in (g.get("depends_on") or []) if str(d) in by_id] for gid, g in by_id.items()}

    # 1. AST whitelist & syntax check on all conditional_checks `when` expressions
    _, ExprError, compile_and_check_expr, _ = _get_kernel_expr()
    for gid, g in by_id.items():
        for idx, cc in enumerate(g.get("conditional_checks") or []):
            if not isinstance(cc, Mapping):
                continue
            wexpr = str(cc.get("when") or "").strip()
            if not wexpr:
                errs.append(f"{domain_id}/gates/{gid}: E_GATE_COND_EMPTY: conditional_checks[{idx}] 缺少 when 条件表达式")
                continue
            try:
                compile_and_check_expr(wexpr)
            except ExprError as exc:
                errs.append(f"{domain_id}/gates/{gid}: E_GATE_COND_SYNTAX: conditional_checks[{idx}] when 表达式非法（{exc.code}）：{exc.message}")

    if errs:
        return errs

    dag = analyze_gate_dag(gates_raw, domain_id=domain_id)
    join_ids: List[str] = list(dag.get("join_ids") or [])
    if not join_ids:
        return errs

    # Collect enum fields per object type for bounded mode truth-table checks
    obj_enums: Dict[str, Dict[str, List[str]]] = {}
    for oname, osp in objs.items():
        if isinstance(osp, Mapping) and isinstance(osp.get("enums"), Mapping):
            obj_enums[str(oname)] = {
                str(k): [str(x) for x in v]
                for k, v in osp["enums"].items()
                if isinstance(v, list)
            }

    # 2. Split-Join anti-deadlock reachability analysis
    for jid in join_ids:
        jgate = by_id[jid]
        jparents = parents[jid]
        if len(jparents) < 2:
            continue
        p_ancs: Dict[str, Set[str]] = {p: (_ancestors_of(p, parents) | {p}) for p in jparents}
        common_anc = set.intersection(*p_ancs.values()) if p_ancs else set()
        arms: Dict[str, Set[str]] = {p: (p_ancs[p] - common_anc) for p in jparents}
        all_arm_gates = set().union(*arms.values()) if arms else set()
        if not all_arm_gates:
            continue

        is_conditional_split_join = bool(jgate.get("conditional_checks")) or any(
            bool(by_id[bg].get("conditional_checks")) for bg in all_arm_gates
        )
        if not is_conditional_split_join:
            continue

        common_req: Set[str] = {
            str(ro)
            for cg in common_anc
            for ro in (by_id[cg].get("required_objects") or [])
        }
        join_req: Set[str] = {str(ro) for ro in (jgate.get("required_objects") or [])}

        # Rule A: Unconditional required_objects on an arm gate of a conditional Split-Join deadlocks sibling tracks
        for p, arm_nodes in arms.items():
            for bg in sorted(arm_nodes):
                bg_spec = by_id[bg]
                for ro in (bg_spec.get("required_objects") or []):
                    ros = str(ro)
                    if ros not in common_req and ros not in join_req:
                        errs.append(
                            f"{domain_id}/gates/{bg}: E_GATE_SPLIT_JOIN_DEADLOCK: "
                            f"汇合门 {jid} 上游分叉门 {bg} 声明了无条件 required_objects=['{ros}']，"
                            f"在异侧轨道模式下会因缺少 '{ros}' 永久阻塞汇合门 {jid}；请改用 active_when 或 conditional_checks"
                        )

        # Rule B: Bounded mode truth-table check across all mode values referenced in Split-Join `when` expressions
        mode_vals: Dict[str, Set[str]] = {}
        for gid_m in (jid, *sorted(all_arm_gates)):
            for cc in (by_id[gid_m].get("conditional_checks") or []):
                if not isinstance(cc, Mapping):
                    continue
                for m_eq in _MODE_EQ_RE.finditer(str(cc.get("when") or "")):
                    fld = m_eq.group(1)
                    val = m_eq.group(2) if m_eq.group(2) is not None else m_eq.group(3)
                    mode_vals.setdefault(fld, set()).add(val)
        for fld in list(mode_vals.keys()):
            for emap in obj_enums.values():
                if fld in emap:
                    mode_vals[fld].update(emap[fld])

        # Determine package object type (if join gate is package-scoped)
        pkg_types = [
            str(oname)
            for oname, osp in objs.items()
            if isinstance(osp, Mapping) and str(osp.get("role") or "") == "package"
        ]
        # Candidate mode scenarios: (field_name, value)
        for fld, vals in sorted(mode_vals.items()):
            for val in sorted(vals):
                # Build synthetic scenario: common_req objects + objects carrying this mode enum set to `val`
                # plus objects explicitly required by join's conditional_checks matching this mode
                present_types: Set[str] = set(common_req) | set(join_req)
                probe_pkg = _EvalObj({fld: val})

                # Also collect object types whose enum contains (fld, val)
                mode_holders: Set[str] = set()
                for oname, emap in obj_enums.items():
                    if fld in emap and val in emap[fld]:
                        mode_holders.add(oname)
                # Populate join conditional requirements for this mode
                base_cards: Dict[str, List[_EvalObj]] = {}
                for ot in present_types | mode_holders:
                    if ot in pkg_types:
                        base_cards[ot] = [probe_pkg]
                    else:
                        base_cards[ot] = [_EvalObj({fld: val})]

                for cc in (jgate.get("conditional_checks") or []):
                    if not isinstance(cc, Mapping):
                        continue
                    w_res = _safe_eval_when(str(cc.get("when") or ""), base_cards, probe_pkg)
                    if w_res is True:
                        for ro in (cc.get("required_objects") or []):
                            present_types.add(str(ro))

                # Also include objects required by any arm gate whose `when` explicitly matches `fld == val`
                for bg in sorted(all_arm_gates):
                    for cc in (by_id[bg].get("conditional_checks") or []):
                        if not isinstance(cc, Mapping):
                            continue
                        wtxt = str(cc.get("when") or "")
                        if any((m.group(1) == fld and (m.group(2) or m.group(3)) == val) for m in _MODE_EQ_RE.finditer(wtxt)):
                            for ro in (cc.get("required_objects") or []):
                                present_types.add(str(ro))

                # Now simulate both with and without package card for non-package modes, checking no arm gate fires an unsatisfied requirement
                sim_cards: Dict[str, List[_EvalObj]] = {}
                for ot in present_types:
                    sim_cards[ot] = [probe_pkg if ot in pkg_types else _EvalObj({fld: val})]
                # Also allow mode holders that are non-package (e.g. project) if they hold this mode enum
                for ot in mode_holders:
                    if ot not in sim_cards and ot not in pkg_types:
                        sim_cards[ot] = [_EvalObj({fld: val})]

                for bg in sorted(all_arm_gates):
                    for cc in (by_id[bg].get("conditional_checks") or []):
                        if not isinstance(cc, Mapping):
                            continue
                        wtxt = str(cc.get("when") or "")
                        if _safe_eval_when(wtxt, sim_cards, probe_pkg) is True:
                            missing_ro = [str(ro) for ro in (cc.get("required_objects") or []) if str(ro) not in present_types]
                            if missing_ro:
                                errs.append(
                                    f"{domain_id}/gates/{bg}: E_GATE_SPLIT_JOIN_DEADLOCK: "
                                    f"在模式 {fld}=='{val}' 下，分叉门 {bg} 条件 '{wtxt}' 仍误触发且要求缺失对象 {missing_ro}，"
                                    f"将导致汇合门 {jid} 死锁"
                                )

    return list(dict.fromkeys(errs))
