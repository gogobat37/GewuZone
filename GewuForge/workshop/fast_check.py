"""Sub-second in-process hot validation loop (`./gewu.command forge check`).

Validates domain blueprint sync, sealed kernel contract, AST & anti-bloat budgets,
naming clarity, Tier-1 Markdown/Mermaid hygiene, and read-only live-volume compatibility
in a single Python process without spawning heavy sandbox certification sub-processes.
"""
from __future__ import annotations

import ast, hashlib, importlib.util, json, re, zipfile
from collections import deque
from itertools import product
from pathlib import Path
import sys as _sys
_FG_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_FG_ROOT / 'runtime'), str(_FG_ROOT)):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from kernel.codec import AttrDict, COMMON_TRACE_ORDER, KERNEL_MANAGED_ORDER
from kernel.expr import ExprError, compile_and_check_expr, eval_expr
from kernel.schema import load_and_lint_domain
from kernel.store import IDStore, KernelError, assert_within_fence

from workshop import blueprint_compiler, efficiency_check, gate_dag, naming_linter, planted_bug_proof, tool_linter

_SKIP_TOP = frozenset({
    "GewuSpace", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs",
    "vendor", "demo", "build", "dist", "logs", "backups", "instances", "outputs",
})


def _load_std_mod(ws_root: Path, forge_root: Path, stem: str) -> Optional[Any]:
    for cand in (
        ws_root / "GewuSpace/tools/std-ops" / f"{stem}.py",
        forge_root / "substrate/tool-catalog" / f"{stem}.py",
    ):
        if cand.is_file() and not cand.is_symlink():
            sp = importlib.util.spec_from_file_location(f"gw_fast_{stem}", str(cand))
            if sp and sp.loader:
                mod = importlib.util.module_from_spec(sp)
                sp.loader.exec_module(mod)
                return mod
    return None


def _discover_online_domains(ws_root: Path) -> Dict[str, Path]:
    out: Dict[str, Path] = {}
    for ch in sorted(ws_root.iterdir()):
        if not ch.is_dir() or ch.is_symlink() or ch.name.startswith(".") or ch.name in _SKIP_TOP:
            continue
        if (ch / "DOMAIN.md").is_file() or (ch / "domain.yaml").is_file():
            out[ch.name] = ch
    return out


def _resolve_volumes_base(ws_root: Path) -> Path:
    cm_p = ws_root / "GewuSpace/tools/_common.py"
    if cm_p.is_file() and not cm_p.is_symlink():
        sp = importlib.util.spec_from_file_location("gw_fast_cm", str(cm_p))
        if sp and sp.loader:
            mod = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(mod)
            return mod.resolve_volumes_root(ws_root)
    return ws_root / "volumes"


def _check_markdown_and_mermaid(dom_dir: Path, style_mod: Any, mm_mod: Any) -> Tuple[List[str], List[str]]:
    errs: List[str] = []
    warns: List[str] = []
    md_targets: List[Path] = []
    for top_md in ("DOMAIN.md", "AGENTS.md"):
        p = dom_dir / top_md
        if p.is_file() and not p.is_symlink():
            md_targets.append(p)
    for sub in ("rubrics", "rules"):
        sd = dom_dir / sub
        if sd.is_dir() and not sd.is_symlink():
            md_targets.extend(sorted(p for p in sd.glob("*.md") if p.is_file() and not p.is_symlink()))
    skd = dom_dir / "skills"
    if skd.is_dir() and not skd.is_symlink():
        md_targets.extend(sorted(p for p in skd.glob("*/SKILL.md") if p.is_file() and not p.is_symlink()))

    for mp in md_targets:
        rel = mp.relative_to(dom_dir).as_posix()
        raw = mp.read_text("utf-8", errors="replace")
        if style_mod is not None:
            if hasattr(style_mod, "check_text"):
                raw_issues = style_mod.check_text(raw, tier=1) or []
                for issue in list(raw_issues)[:5]:
                    msg = issue.get("message") if isinstance(issue, dict) else str(issue)
                    if "加粗跨度内含超过 2 个全角标点" in msg:
                        warns.append(f"{rel}: W_MD_STYLE: {msg}")
                    else:
                        errs.append(f"{rel}: E_MD_STYLE: {msg}")
            else:
                _fn = getattr(style_mod, "check_markdown_text", None) or getattr(style_mod, "lint_markdown_text", None) or getattr(style_mod, "lint_text", None)
                rep = _fn(raw, tier=1) if _fn is not None else {}
                for issue in (rep.get("errors") or [])[:3]:
                    msg = issue.get("message") if isinstance(issue, dict) else str(issue)
                    errs.append(f"{rel}: E_MD_STYLE: {msg}")
        if mm_mod is not None and "```mermaid" in raw and hasattr(mm_mod, "lint_markdown_text"):
            mrep = mm_mod.lint_markdown_text(raw, source=rel)
            if isinstance(mrep, dict) and not mrep.get("ok", True):
                for me in (mrep.get("errors") or [])[:3]:
                    msg = me.get("message") if isinstance(me, dict) else str(me)
                    errs.append(f"{rel}: E_MERMAID_SYNTAX: {msg}")
    return errs, warns


def _check_ro_volume_compat(ws_root: Path, domain_id: str, cfg: Mapping[str, Any]) -> Tuple[List[str], List[str], int]:
    vbase = _resolve_volumes_base(ws_root)
    vol_dir = vbase / f"{domain_id}-data"
    if not vol_dir.is_dir() or vol_dir.is_symlink():
        return [], [], 0
    errs: List[str] = []
    warns: List[str] = []
    scanned = 0
    is_single = (cfg.get("storage") or {}).get("scope_mode") == "singleton"
    scopes = [vol_dir] if is_single else [
        p for p in sorted(vol_dir.iterdir())
        if p.is_dir() and not p.is_symlink() and not p.name.startswith((".", "_"))
    ]
    for sc in scopes:
        st = IDStore(dict(cfg), sc, sc.name, mount_mode="ro")
        try:
            st.check_strict_root_clean()
            und = st.undeclared_root_dirs() if hasattr(st, "undeclared_root_dirs") else []
            if und:
                warns.append(f"vol://{domain_id}/{sc.name}: W_UNDECLARED_LAYOUT_DIR: 存在不在 layout.yaml 内的自定义目录/文档：{', '.join(und[:6])}")
            cards = st.scan_cards()
        except Exception as exc:  # noqa: BLE001
            errs.append(f"vol://{domain_id}/{sc.name}: {exc}")
            continue
        for cid, c in sorted(cards.items()):
            scanned += 1
            if c.object_type not in st.objects:
                errs.append(f"vol://{domain_id}/{sc.name}/{cid}: 对象类型 '{c.object_type}' 未在契约声明")
                continue
            sp = st.objects[c.object_type]
            allowed_st = [str(s) for s in (sp.get("statuses") or ["active"])]
            if c.status not in allowed_st:
                errs.append(f"vol://{domain_id}/{sc.name}/{cid}: 状态 '{c.status}' 不在允许集合 {allowed_st}")
            for rf in (sp.get("required_fields") or []):
                val = c.meta.get(str(rf))
                if val in (None, "") or (isinstance(val, str) and not val.strip()):
                    errs.append(f"vol://{domain_id}/{sc.name}/{cid}: 缺少必填字段 '{rf}'")
            if st.strict_fields:
                sf_s = {
                    str(sl.get("sha_field"))
                    for sl in (sp.get("sidecar_slots") or {}).values()
                    if isinstance(sl, dict) and sl.get("sha_field")
                }
                cf_s = {str(sp["citation_field"])} if sp.get("citation_field") else set()
                leg = (
                    set(KERNEL_MANAGED_ORDER)
                    | set(COMMON_TRACE_ORDER)
                    | {str(x) for x in (sp.get("required") or [])}
                    | {str(x) for x in (sp.get("required_fields") or [])}
                    | {str(x) for x in (sp.get("optional") or [])}
                    | {str(x) for x in (sp.get("optional_fields") or [])}
                    | {str(x) for x in (sp.get("allow_empty") or [])}
                    | set((sp.get("enums") or {}).keys())
                    | set((sp.get("types") or {}).keys())
                    | sf_s
                    | cf_s
                )
                unk = sorted(k for k in c.meta if k not in leg)
                if unk:
                    errs.append(f"vol://{domain_id}/{sc.name}/{cid}: 存量卡片字段 {unk} 未在契约声明")
    return errs, warns, scanned


_FSM_TERMINAL_HINTS = frozenset({"retired", "archived", "cancelled", "superseded", "done", "closed"})


def _extract_guard_literals(exprs: Sequence[str]) -> Tuple[List[str], Dict[str, List[Any]]]:
    """Parse expressions via AST to extract card.<field> names & comparison literal hints safely."""
    fields: List[str] = []
    seen_f: set[str] = set()
    hints: Dict[str, List[Any]] = {}

    def _add_field(fn: str) -> None:
        if fn and fn not in seen_f:
            seen_f.add(fn)
            fields.append(fn)

    def _add_hint(fn: str, val: Any) -> None:
        lst = hints.setdefault(fn, [])
        if not any(type(x) is type(val) and x == val for x in lst):
            lst.append(val)

    def _card_attr(node: ast.AST) -> Optional[str]:
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "card":
            return node.attr
        return None

    def _const_vals(node: ast.AST) -> List[Any]:
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float, bool, type(None))):
            return [node.value]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)):
            return [-node.operand.value]
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            out: List[Any] = []
            for elt in node.elts:
                out.extend(_const_vals(elt))
            return out
        return []

    for e in exprs:
        tree = compile_and_check_expr(e)
        for node in ast.walk(tree):
            fn = _card_attr(node)
            if fn:
                _add_field(fn)
            if isinstance(node, ast.Compare):
                lhs = node.left
                for op, rhs in zip(node.ops, node.comparators):
                    lf, rf = _card_attr(lhs), _card_attr(rhs)
                    if lf and not rf:
                        for cv in _const_vals(rhs):
                            _add_hint(lf, cv)
                            if isinstance(cv, int) and not isinstance(cv, bool) and isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                                _add_hint(lf, cv - 1)
                                _add_hint(lf, cv + 1)
                    elif rf and not lf:
                        for cv in _const_vals(lhs):
                            _add_hint(rf, cv)
                            if isinstance(cv, int) and not isinstance(cv, bool) and isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                                _add_hint(rf, cv - 1)
                                _add_hint(rf, cv + 1)
                    lhs = rhs
    return sorted(fields), hints


def _fsm_guard_sat(exprs: Sequence[str], enums_map: Optional[Mapping[str, Sequence[Any]]] = None) -> List[Dict[str, Any]]:
    # Strictly validate AST whitelist for every guard expression first (blocks arbitrary code execution)
    vs_all, hints = _extract_guard_literals(exprs)
    if any(any(fn in e for fn in ("matches(", "len(", "in dicts.")) for e in exprs):
        return [{}]
    if len(vs_all) > 5:
        return [{}]
    if not vs_all:
        try:
            return [{}] if all(eval_expr(e, {}, auto_blame=False).passed for e in exprs) else []
        except ExprError:
            return [{}]
    doms: List[List[Any]] = []
    for v in vs_all:
        cands: List[Any] = []
        if isinstance(enums_map, Mapping) and isinstance(enums_map.get(v), (list, tuple)):
            for ev in enums_map[v]:
                if not any(type(x) is type(ev) and x == ev for x in cands):
                    cands.append(ev)
        for hv in hints.get(v) or []:
            if not any(type(x) is type(hv) and x == hv for x in cands):
                cands.append(hv)
        if not cands:
            cands = [0, 1] if any(t in v for t in ("count", "num", "retry", "age")) else [False, True]
        elif all(isinstance(x, str) for x in cands):
            if "" not in cands:
                cands.append("")
            if "__other__" not in cands:
                cands.append("__other__")
        elif all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in cands):
            for dv in (0, 1):
                if not any(type(x) is int and x == dv for x in cands):
                    cands.append(dv)
        doms.append(cands[:8])
    total_combos = 1
    for d in doms:
        total_combos *= max(1, len(d))
    if total_combos > 512:
        return [{}]
    sat: List[Dict[str, Any]] = []
    for vals in product(*doms):
        env = dict(zip(vs_all, vals))
        try:
            if all(eval_expr(e, {"card": AttrDict(env)}, auto_blame=False).passed for e in exprs):
                sat.append(env)
        except ExprError:
            sat.append(env)
    return sat


def _check_blueprint_fsm(did: str, cfg: Mapping[str, Any]) -> List[str]:
    """Bounded pure-stdlib FSM checker (reachability, non-terminal dead-end w/ freeze_rules, livelock SCC, guard asymmetry)."""
    objs = cfg.get("objects") if isinstance(cfg.get("objects"), dict) else {}
    freeze_targets: Dict[str, bool] = {}
    for sp in objs.values():
        if not isinstance(sp, dict): continue
        pp = sp.get("package_policy") if isinstance(sp.get("package_policy"), dict) else {}
        for fr in (pp.get("freeze_rules") or sp.get("freeze_rules") or []):
            if isinstance(fr, dict):
                lk = bool(fr.get("lock", True))
                for t in (fr.get("types") or []):
                    freeze_targets[str(t)] = freeze_targets.get(str(t), False) or lk
    errs: List[str] = []
    for oname, sp in sorted(objs.items()):
        if not isinstance(sp, dict): continue
        sts = [str(s) for s in (sp.get("statuses") or []) if str(s)]
        trans = sp.get("transitions") if isinstance(sp.get("transitions"), dict) else {}
        if not sts or not trans: continue
        settled = {str(s) for s in (sp.get("settled_statuses") or []) if str(s)}
        tguards = sp.get("transition_guards") if isinstance(sp.get("transition_guards"), dict) else {}
        adj: Dict[str, List[str]] = {s: [] for s in sts}
        if oname in freeze_targets and "confirmed" in sts and "frozen" in sts:
            adj["confirmed"].append("frozen")
        edge_sat: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        edge_exprs: Dict[Tuple[str, str], List[str]] = {}
        for src, dsts in trans.items():
            for dst in (dsts or []):
                glist = [str(g.get("expr") or "") for g in (tguards.get(f"{src}->{dst}") or []) if isinstance(g, dict) and g.get("expr")]
                if glist:
                    try:
                        sat = _fsm_guard_sat(glist, enums_map=sp.get("enums") if isinstance(sp.get("enums"), Mapping) else None)
                    except ExprError as exc:
                        errs.append(f"{did}/{oname}: E_FSM_INVALID_GUARD: 边 {src}->{dst} 守卫表达式非法（{exc.code}: {exc.message}）")
                        continue
                    edge_sat[(str(src), str(dst))], edge_exprs[(str(src), str(dst))] = sat, glist
                    if not sat:
                        errs.append(f"{did}/{oname}: E_FSM_UNSATISFIABLE_GUARD: 边 {src}->{dst} 守卫永假")
                        continue
                adj.setdefault(str(src), []).append(str(dst))
        init = sts[0]
        reach = {init}; q = deque([init])
        while q:
            u = q.popleft()
            for v in adj.get(u, []):
                if v not in reach: reach.add(v); q.append(v)
        for st in sts:
            if st not in reach: errs.append(f"{did}/{oname}: E_FSM_UNREACHABLE_STATE: 状态 '{st}' 从 '{init}' 不可达")
        locked_term = {"frozen"} if (freeze_targets.get(oname) and "frozen" in settled) else set()
        for st in sts:
            if st in reach and st not in (_FSM_TERMINAL_HINTS | locked_term) and not adj.get(st):
                errs.append(f"{did}/{oname}: E_FSM_NON_TERMINAL_DEAD_END: 可达非终态 '{st}' 出度为 0")
        goals = settled | (set(sts) & _FSM_TERMINAL_HINTS)
        rev: Dict[str, List[str]] = {s: [] for s in sts}
        for u, vs in adj.items():
            for v in vs: rev.setdefault(v, []).append(u)
        conv = set(goals); rq = deque(goals)
        while rq:
            u = rq.popleft()
            for p in rev.get(u, []):
                if p not in conv: conv.add(p); rq.append(p)
        idx_c, stk, low, idx_m, on_s, sccs = [0], [], {}, {}, set(), []
        def _tarjan(v: str) -> None:
            idx_m[v] = low[v] = idx_c[0]; idx_c[0] += 1; stk.append(v); on_s.add(v)
            for w in adj.get(v, []):
                if w not in idx_m: _tarjan(w); low[v] = min(low[v], low[w])
                elif w in on_s: low[v] = min(low[v], idx_m[w])
            if low[v] == idx_m[v]:
                comp = []
                while True:
                    w = stk.pop(); on_s.remove(w); comp.append(w)
                    if w == v: break
                sccs.append(comp)
        for n in sts:
            if n not in idx_m: _tarjan(n)
        for comp in sccs:
            if len(comp) >= 2 and any(s in reach for s in comp) and not any(s in conv for s in comp):
                errs.append(f"{did}/{oname}: E_FSM_NON_CONVERGING_CYCLE: 环路 {sorted(comp)} 无法收敛至终态/定稿态")
        seen_p = set()
        for (a, b), sat_ab in edge_sat.items():
            pk = tuple(sorted((a, b)))
            if pk in seen_p or (b, a) not in edge_sat or not sat_ab or not edge_sat[(b, a)]: continue
            va = {v for e in edge_exprs[(a, b)] for v in re.findall(r"\bcard\.([A-Za-z_][A-Za-z0-9_]*)\b", e)}
            vb = {v for e in edge_exprs[(b, a)] for v in re.findall(r"\bcard\.([A-Za-z_][A-Za-z0-9_]*)\b", e)}
            if (va & vb) and not _fsm_guard_sat([*edge_exprs[(a, b)], *edge_exprs[(b, a)]]):
                seen_p.add(pk); errs.append(f"{did}/{oname}: E_FSM_GUARD_ASYMMETRY_DEADLOCK: 互逆边 {a}<->{b} 守卫互斥死锁")
    return errs


_SCRIPT_EXTS_REL = frozenset({".py", ".sh", ".cmd", ".bat", ".command", ".js", ".mjs", ".ts"})


def _sha16_b(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _check_release_and_preset_sync(ws_root: Path, dom_dir: Path, domain_id: str) -> List[str]:
    """Read-only fast check of live domain vs seals/<Domain>.json, registry archive RELEASE-MANIFEST, and presets-manifest."""
    findings: List[str] = []
    pkg_dir = ws_root / "GewuSpace/packages"
    if not pkg_dir.is_dir() or pkg_dir.is_symlink():
        return findings

    # 1. Seal vs live controlled assets
    seal_p = pkg_dir / "seals" / f"{domain_id}.json"
    if seal_p.is_file() and not seal_p.is_symlink():
        cm_p = ws_root / "GewuSpace/tools/_common.py"
        if cm_p.is_file() and not cm_p.is_symlink():
            try:
                sp = importlib.util.spec_from_file_location("gw_fast_cm", str(cm_p))
                if sp and sp.loader:
                    cm = importlib.util.module_from_spec(sp)
                    sp.loader.exec_module(cm)
                    if hasattr(cm, "scan_domain_controlled_assets"):
                        s_doc = json.loads(seal_p.read_text("utf-8-sig"))
                        exp_sha = str(s_doc.get("assets_files_sha16") or "").strip()
                        _, act_sha = cm.scan_domain_controlled_assets(dom_dir)
                        if exp_sha and act_sha != exp_sha:
                            findings.append(
                                f"GewuSpace/packages/seals/{domain_id}.json: W_SEAL_DRIFT: "
                                f"受控资产指纹与封条不一致（live={act_sha} != seal={exp_sha}）"
                            )
            except Exception:  # noqa: BLE001
                pass

    # 2. Live domain vs registry archived_zip RELEASE-MANIFEST.json
    reg_p = pkg_dir / "registry.json"
    reg_ent: Optional[Dict[str, Any]] = None
    if reg_p.is_file() and not reg_p.is_symlink():
        try:
            reg = json.loads(reg_p.read_text("utf-8-sig"))
            doms = reg.get("domains") if isinstance(reg, dict) else None
            if isinstance(doms, dict) and isinstance(doms.get(domain_id), dict):
                reg_ent = doms[domain_id]
        except (OSError, json.JSONDecodeError):
            reg_ent = None

    arch_zp: Optional[Path] = None
    if reg_ent and reg_ent.get("sealed_release"):
        az = str(reg_ent.get("archived_zip") or "").strip()
        zp = (ws_root / az) if az else Path("")
        if not az or not zp.is_file() or zp.is_symlink() or not zipfile.is_zipfile(zp):
            findings.append(f"{az or 'GewuSpace/packages/archive'}: W_RELEASE_DRIFT: 已登记归档发行包缺失或损坏")
        else:
            arch_zp = zp
            try:
                with zipfile.ZipFile(zp, "r") as zf:
                    mf = json.loads(zf.read("RELEASE-MANIFEST.json").decode("utf-8"))
                fmap = mf.get("files") if isinstance(mf.get("files"), dict) else {}
                drifted: List[str] = []
                for rk, eh in sorted(fmap.items()):
                    rs = str(rk)
                    if rs.startswith(("runtime/", "usecases/")):
                        continue
                    fp = dom_dir / rs
                    if not fp.is_file() or fp.is_symlink() or _sha16_b(fp.read_bytes()) != str(eh)[:16]:
                        drifted.append(rs)
                for fp in sorted(dom_dir.rglob("*")):
                    rel = fp.relative_to(dom_dir)
                    if "__pycache__" in rel.parts or fp.is_dir() or fp.is_symlink() or any(pt.startswith(".") for pt in rel.parts):
                        continue
                    if rel.parts[0] == "runtime" or (rel.parts[0] == "usecases" and fp.suffix.lower() == ".md"):
                        continue
                    if rel.as_posix() not in fmap and fp.suffix.lower() in _SCRIPT_EXTS_REL:
                        drifted.append(f"+{rel.as_posix()}")
                if drifted:
                    findings.append(
                        f"{az}: W_RELEASE_DRIFT: 在线域相对归档发行包漂移 {len(drifted)} 处（{', '.join(drifted[:4])}）；"
                        f"正式收口请走 forge certify -> publish -> pkg update"
                    )
            except (OSError, KeyError, json.JSONDecodeError, zipfile.BadZipFile):
                findings.append(f"{az}: W_RELEASE_DRIFT: 归档发行包缺少合法 RELEASE-MANIFEST.json")

    # 3. Presets manifest vs registry version & zip hash
    p_dir = pkg_dir / "presets"
    pmf_p = p_dir / "presets-manifest.json"
    if pmf_p.is_file() and not pmf_p.is_symlink():
        try:
            pmf = json.loads(pmf_p.read_text("utf-8-sig"))
            p_ent = next(
                (it for it in (pmf.get("presets") or []) if isinstance(it, dict) and str(it.get("domain_id") or "") == domain_id),
                None,
            )
            if p_ent is not None:
                p_ver = str(p_ent.get("version") or "").strip()
                p_zip_name = str(p_ent.get("zip_file") or f"{domain_id}.zip")
                p_zip = p_dir / p_zip_name
                p_sha = str(p_ent.get("sha256_16") or "").strip()
                r_ver = str((reg_ent or {}).get("version") or "").strip()
                if not p_zip.is_file() or p_zip.is_symlink():
                    findings.append(f"GewuSpace/packages/presets/{p_zip_name}: W_PRESET_STALE: 预置包文件缺失")
                else:
                    act_psha = _sha16_b(p_zip.read_bytes())
                    if p_sha and act_psha != p_sha:
                        findings.append(
                            f"GewuSpace/packages/presets/{p_zip_name}: W_PRESET_STALE: "
                            f"预置包哈希与 presets-manifest.json 不一致（{act_psha} != {p_sha}）"
                        )
                    elif r_ver and p_ver and p_ver != r_ver:
                        findings.append(
                            f"GewuSpace/packages/presets/{p_zip_name}: W_PRESET_STALE: "
                            f"预置包版本 {p_ver} 落后于现网注册版本 {r_ver}；请经 pkg update 同步预置包"
                        )
                    elif arch_zp is not None and act_psha != _sha16_b(arch_zp.read_bytes()):
                        findings.append(
                            f"GewuSpace/packages/presets/{p_zip_name}: W_PRESET_STALE: "
                            f"预置包内容与归档发行包 {arch_zp.name} 哈希不一致；请经 pkg update 同步预置包"
                        )
        except (OSError, json.JSONDecodeError):
            pass

    return findings


def check_single_domain(
    dom_dir: Path,
    *,
    ws_root: Path,
    style_mod: Any,
    mm_mod: Any,
    probe_help: bool = False,
    check_live_volume: bool = True,
    check_efficiency: bool = False,
    strict_efficiency: bool = False,
    strict_release: bool = False,
    strict_proofs: bool = False,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    errs: List[str] = []
    warnings: List[str] = []

    # 1. Sealed kernel contract load & lint (never touches runtime/kernel/*)
    cfg: Dict[str, Any] = {}
    gate_order: List[str] = []
    try:
        cfg, rep = load_and_lint_domain(dom_dir, require_full_cartridge=True)
        gate_order = list(rep.gate_order)
        if not rep.ok:
            errs.extend(rep.errors)
        warnings.extend(rep.warnings)
    except Exception as exc:  # noqa: BLE001
        errs.append(f"E_SCHEMA_LOAD_FAILED: {exc}")

    did = str(cfg.get("domain_id") or dom_dir.name)
    alias = str(cfg.get("cli_alias") or "")

    # 2. Tool/hook AST, blueprint sync & anti-bloat budgets (includes verify_blueprint_sync)
    tlint = tool_linter.lint_domain_tools_and_hooks(dom_dir, run_help_probe=probe_help, enforce_blueprint=True)
    if not tlint["ok"]:
        errs.extend(tlint["errors"])

    # 3. Naming clarity linter
    nlint = naming_linter.lint_domain_naming(dom_dir)
    if not nlint.get("ok", True):
        errs.extend(str(e) for e in (nlint.get("errors") or []))

    # 4. Markdown Tier-1 & Mermaid syntax
    md_errs, md_warns = _check_markdown_and_mermaid(dom_dir, style_mod, mm_mod)
    errs.extend(md_errs)
    warnings.extend(md_warns)

    # 4.5 Bounded FSM model check (E9-a) & Gate DAG Split-Join static safety check (OPT-02)
    proof_rep: Dict[str, Any] = {"ok": True, "universal_passed": 0, "custom_passed": 0, "custom_total": 0, "errors": [], "warnings": []}
    if cfg:
        errs.extend(_check_blueprint_fsm(did, cfg))
        errs.extend(gate_dag.check_gate_dag_safety(did, cfg))
        # 4.55 Deterministic hard-gate Planted-Bug Proof (universal mutators + custom rule_proofs)
        proof_rep = planted_bug_proof.run_domain_rule_proofs(dom_dir, did, cfg, strict_proofs=strict_proofs)
        errs.extend(proof_rep.get("errors") or [])
        warnings.extend(proof_rep.get("warnings") or [])

    # 4.6 Release / Seal / Preset 16-hex consistency check (OPT-01, online domains only)
    release_findings: List[str] = []
    if check_live_volume and dom_dir.resolve().parent == ws_root.resolve():
        release_findings = _check_release_and_preset_sync(ws_root, dom_dir, did)
        if strict_release:
            errs.extend(f.replace("W_RELEASE_DRIFT:", "E_RELEASE_DRIFT:").replace("W_PRESET_STALE:", "E_PRESET_STALE:").replace("W_SEAL_DRIFT:", "E_SEAL_DRIFT:") for f in release_findings)
        else:
            warnings.extend(release_findings)

    # 5. Read-only live-volume card compatibility
    scanned_cards = 0
    if check_live_volume and cfg:
        vol_errs, vol_warns, scanned_cards = _check_ro_volume_compat(ws_root, did, cfg)
        errs.extend(vol_errs)
        warnings.extend(vol_warns)

    # 6. Call-chain & volume hygiene efficiency checks (static always as warnings; full volume/trace when --efficiency)
    eff_findings: List[Dict[str, Any]] = []
    if check_efficiency:
        vbase = _resolve_volumes_base(ws_root)
        eff_findings = efficiency_check.run_domain_efficiency_checks(
            dom_dir,
            did,
            vol_dir=(vbase / f"{did}-data"),
            include_volume=check_live_volume,
            ws_root=ws_root,
        )
        for ef in eff_findings:
            msg = f"{ef['path']}: {ef['code']} [{ef['severity']}]: {ef['title']}"
            if strict_efficiency and ef.get("severity") in ("P0", "P1"):
                errs.append(msg)
            else:
                warnings.append(msg)
    else:
        static_eff, _, _, _ = efficiency_check.check_domain_static_efficiency(dom_dir, did)
        for ef in static_eff:
            warnings.append(f"{ef['path']}: {ef['code']} [{ef['severity']}]: {ef['title']}")

    dedup_errs = list(dict.fromkeys(errs))
    ms = round((time.perf_counter() - t0) * 1000.0, 2)
    res_obj: Dict[str, Any] = {
        "domain_id": did,
        "cli_alias": alias,
        "ok": not dedup_errs,
        "elapsed_ms": ms,
        "objects_count": len(cfg.get("objects") or {}),
        "gates": gate_order,
        "live_cards_checked": scanned_cards,
        "budget": tlint.get("budget") or {},
        "rule_proofs": {
            "universal_passed": int(proof_rep.get("universal_passed") or 0),
            "custom_passed": int(proof_rep.get("custom_passed") or 0),
            "custom_total": int(proof_rep.get("custom_total") or 0),
        },
        "release_drift_count": len(release_findings),
        "errors": dedup_errs,
        "warnings": warnings,
    }
    if check_efficiency:
        res_obj["efficiency_findings"] = eff_findings
    return res_obj


def cmd_check(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    del stdin_text
    t_all = time.perf_counter()
    ws_root = runtime.workspace_root.resolve()
    forge_root = runtime.domain_root.resolve()

    target = "all"
    scope_arg = ""
    sandbox_arg = ""
    probe_help = False
    check_efficiency = False
    strict_efficiency = False
    strict_release = False
    strict_proofs = False
    i = 0
    args = list(argv)
    while i < len(args):
        tok = args[i]
        if tok in ("-h", "--help"):
            return {
                "ok": True,
                "command": "check",
                "usage": "./gewu.command forge check [--target <Domain|all>] [--scope <ForgeScope> [--sandbox <NN>]] [--probe-help] [--efficiency] [--strict-efficiency] [--strict-release] [--strict-proofs]",
            }
        if tok == "--probe-help":
            probe_help = True
            i += 1
        elif tok == "--efficiency":
            check_efficiency = True
            i += 1
        elif tok == "--strict-efficiency":
            check_efficiency = True
            strict_efficiency = True
            i += 1
        elif tok == "--strict-release":
            strict_release = True
            i += 1
        elif tok == "--strict-proofs":
            strict_proofs = True
            i += 1
        elif tok in ("--target", "--scope", "--sandbox") and i + 1 < len(args):
            val = args[i + 1].strip()
            if tok == "--target":
                target = val or "all"
            elif tok == "--scope":
                scope_arg = val
            elif tok == "--sandbox":
                sandbox_arg = val
            i += 2
        elif tok.startswith("--target="):
            target = tok.split("=", 1)[1].strip() or "all"
            i += 1
        elif tok.startswith("--scope="):
            scope_arg = tok.split("=", 1)[1].strip()
            i += 1
        elif tok.startswith("--sandbox="):
            sandbox_arg = tok.split("=", 1)[1].strip()
            i += 1
        elif tok in ("--actor", "--by") and i + 1 < len(args):
            i += 2
        elif tok.startswith(("--actor=", "--by=")):
            i += 1
        elif not tok.startswith("-") and target == "all":
            target = tok.strip() or "all"
            i += 1
        else:
            raise KernelError("E_UNKNOWN_FLAG", f"forge check 不支持参数 '{tok}'")

    style_mod = _load_std_mod(ws_root, forge_root, "md_style")
    mm_mod = _load_std_mod(ws_root, forge_root, "mermaid_lint")

    targets_to_run: List[Tuple[Path, bool]] = []
    if scope_arg:
        vbase = _resolve_volumes_base(ws_root)
        sc_root = assert_within_fence(vbase / "GewuForge-data", vbase / "GewuForge-data" / scope_arg)
        sb_root = (sc_root / "G03-sandbox") if (sc_root / "G03-sandbox").is_dir() else (sc_root / "30-sandbox")
        if not sb_root.is_dir():
            raise KernelError("E_SANDBOX_NOT_FOUND", f"未找到母机沙盘目录 vol://GewuForge/{scope_arg}/G03-sandbox")
        if sandbox_arg:
            sb_id = sandbox_arg.zfill(2) if sandbox_arg.isdigit() and len(sandbox_arg) == 1 else sandbox_arg
            pkg_d = assert_within_fence(sb_root, sb_root / sb_id / "domain_pkg")
        else:
            cands = sorted(p for p in sb_root.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / "domain_pkg").is_dir())
            if not cands:
                raise KernelError("E_SANDBOX_NOT_FOUND", f"作用域 {scope_arg} 下无可用 domain_pkg 沙盘")
            pkg_d = cands[-1] / "domain_pkg"
        if not pkg_d.is_dir():
            raise KernelError("E_SANDBOX_NOT_FOUND", f"未找到候选域沙盘：{scope_arg}")
        targets_to_run.append((pkg_d, True))
    else:
        online = _discover_online_domains(ws_root)
        if target.lower() == "all":
            targets_to_run = [(p, True) for _, p in sorted(online.items())]
        else:
            matched: Optional[Path] = None
            tlo = target.casefold()
            for did, dp in sorted(online.items()):
                _, _, _, al = tool_linter._read_domain_tier_meta(dp)
                if tlo in (did.casefold(), al.casefold()):
                    matched = dp
                    break
            if matched is None:
                raise KernelError("E_TARGET_DOMAIN_NOT_FOUND", f"未找到在线受管域 '{target}'")
            targets_to_run.append((matched, True))

    results: List[Dict[str, Any]] = []
    failed_domains: List[str] = []
    for dom_p, chk_vol in targets_to_run:
        res = check_single_domain(
            dom_p,
            ws_root=ws_root,
            style_mod=style_mod,
            mm_mod=mm_mod,
            probe_help=probe_help,
            check_live_volume=chk_vol,
            check_efficiency=check_efficiency,
            strict_efficiency=strict_efficiency,
            strict_release=strict_release,
            strict_proofs=strict_proofs,
        )
        results.append(res)
        if not res["ok"]:
            failed_domains.append(res["domain_id"])

    if not scope_arg and target.lower() == "all":
        cat_chk = blueprint_compiler.sync_workspace_catalogs(ws_root, forge_root, check_only=True)
        if not cat_chk.get("ok", True):
            drifts = [*cat_chk.get("synced_tools", []), *cat_chk.get("synced_packs", []), *cat_chk.get("synced_hooks", [])]
            for r in results:
                if r["domain_id"] == "GewuForge":
                    r["ok"] = False
                    r["errors"].append(f"E_SUBSTRATE_MIRROR_DRIFT: 母本与空间镜像不一致（{', '.join(drifts[:4])}）；请执行 ./gewu.command forge sync-substrate")
                    if "GewuForge" not in failed_domains:
                        failed_domains.append("GewuForge")

    total_ms = round((time.perf_counter() - t_all) * 1000.0, 2)
    if failed_domains:
        first_err = next((r["errors"][0] for r in results if r["errors"]), "静态热检未通过")
        raise KernelError(
            "E_FAST_CHECK_FAILED",
            f"亚秒级热检发现 {len(failed_domains)} 个域未通过（{', '.join(failed_domains)}）：{first_err}",
            extra={"elapsed_ms": total_ms, "domains": results},
        )

    eff_all: List[Dict[str, Any]] = []
    if check_efficiency:
        for r in results:
            eff_all.extend(r.get("efficiency_findings") or [])
    eff_counts = {
        "P0": sum(1 for x in eff_all if x.get("severity") == "P0"),
        "P1": sum(1 for x in eff_all if x.get("severity") == "P1"),
        "P2": sum(1 for x in eff_all if x.get("severity") == "P2"),
        "total": len(eff_all),
    }
    data_out: Dict[str, Any] = {
        "checked_count": len(results),
        "elapsed_ms": total_ms,
        "domains": results,
    }
    if check_efficiency:
        data_out["efficiency_summary"] = eff_counts
        data_out["efficiency_findings"] = eff_all
    eff_hint = (
        f"，效能诊断 P1={eff_counts['P1']} / P2={eff_counts['P2']}（共 {eff_counts['total']} 项）"
        if check_efficiency
        else ""
    )
    proof_u_total = sum(int((r.get("rule_proofs") or {}).get("universal_passed") or 0) for r in results)
    proof_c_total = sum(int((r.get("rule_proofs") or {}).get("custom_passed") or 0) for r in results)
    proof_hint = f"，硬门禁植毒必红校验通过 {proof_u_total + proof_c_total} 项（通用 {proof_u_total} + 自定义 {proof_c_total}）" if (proof_u_total + proof_c_total) else ""
    rel_drifts_total = sum(int(r.get("release_drift_count") or 0) for r in results)
    rel_hint = f"，发行/预置包漂移提醒 {rel_drifts_total} 项（加 --strict-release 可强拦截）" if rel_drifts_total else ""
    return {
        "ok": True,
        "guard": "READ_ONLY",
        "domain": "GewuForge",
        "action": "check",
        "data": data_out,
        "capsule": {
            "tag": "[FAST_CHECK]",
            "summary": f"亚秒级契约+蓝图+防膨胀+存量卷兼容热检全通（{len(results)}/{len(results)} 域，总耗时 {total_ms} ms{proof_hint}{eff_hint}{rel_hint}）",
            "orbit_next": ["./gewu.command audit run --profile all --target all --no-report"],
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    import json as _json
    import os as _os
    import types as _types
    raw_args = list(_sys.argv[1:] if argv is None else argv)
    compact = False
    cleaned: List[str] = []
    for tok in raw_args:
        if tok == "--compact":
            compact = True
        elif tok.startswith("--compact="):
            compact = tok.split("=", 1)[1].strip().lower() in ("1", "true", "yes", "on")
        elif tok in ("--trace", "--mount-mode"):
            cleaned.append(tok)
        else:
            cleaned.append(tok)
    # Strip gateway-injected --trace / --mount-mode pairs
    filt: List[str] = []
    idx = 0
    while idx < len(cleaned):
        if cleaned[idx] in ("--trace", "--mount-mode") and idx + 1 < len(cleaned):
            idx += 2
        elif cleaned[idx].startswith(("--trace=", "--mount-mode=")):
            idx += 1
        else:
            filt.append(cleaned[idx])
            idx += 1
    ws_root = Path(_os.environ.get("GEWU_WORKSPACE_ROOT") or Path(__file__).resolve().parents[2]).resolve()
    dom_root = Path(_os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1]).resolve()
    rt = _types.SimpleNamespace(workspace_root=ws_root, domain_root=dom_root)
    try:
        pl = cmd_check(runtime=rt, argv=filt)
        out = _json.dumps(pl, ensure_ascii=False, separators=(",", ":")) if compact else _json.dumps(pl, ensure_ascii=False, indent=2)
        _sys.stdout.write(out + "\n")
        return 0
    except KernelError as exc:
        err_pl = {
            "ok": False,
            "status": "DELIVERY_GATE",
            "error_code": exc.code,
            "message": exc.message,
            **(exc.extra if isinstance(getattr(exc, "extra", None), dict) else {}),
        }
        out = _json.dumps(err_pl, ensure_ascii=False, separators=(",", ":")) if compact else _json.dumps(err_pl, ensure_ascii=False, indent=2)
        _sys.stdout.write(out + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


def run_fast_check(*, workspace_root: Path, target: str = 'all') -> Dict[str, Any]:
    class _DummyRT:
        def __init__(self, ws_r: Path) -> None:
            self.workspace_root = ws_r
            self.domain_root = ws_r / 'GewuForge'
    return cmd_check(runtime=_DummyRT(workspace_root), argv=['--target', target])
