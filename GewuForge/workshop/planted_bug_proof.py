"""Deterministic hard-gate Planted-Bug Proof engine for `forge check`.

Verifies that deterministic hard gates (`rules.star`, `gates.yaml`/`lifecycle.yaml`
declarative expressions, and read-only `hooks/*.py`) actually reject violated inputs
("baseline green -> planted mutant red -> restored baseline green") rather than silently
passing due to regex typos, empty-set vacuously-true `all(...)`, or always-green hooks.

Strictly scoped to deterministic hard gates; never invokes LLMs or soft Rubric reviews.
"""
from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from kernel.codec import AttrDict
from kernel.expr import (
    ExprError,
    StarProgram,
    compile_and_check_expr,
    compile_and_check_starlark,
    eval_expr,
    eval_star_rule,
)
from workshop.blueprint_compiler import parse_blueprint_yaml


def _deep_merge(base: Any, patch: Any) -> Any:
    if isinstance(base, Mapping) and isinstance(patch, Mapping):
        out = {k: copy.deepcopy(v) for k, v in base.items()}
        for k, v in patch.items():
            out[k] = _deep_merge(out[k], v) if (k in out and isinstance(out[k], Mapping) and isinstance(v, Mapping)) else copy.deepcopy(v)
        return out
    return copy.deepcopy(patch)


def _wrap_attr(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return AttrDict({str(k): _wrap_attr(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return [_wrap_attr(x) for x in obj]
    return obj


def _make_cards_ns(cfg: Mapping[str, Any], raw_cards: Optional[Mapping[str, Any]] = None) -> AttrDict:
    ns: Dict[str, Any] = {str(ot): [] for ot in (cfg.get("objects") or {}).keys()}
    if isinstance(raw_cards, Mapping):
        for k, v in raw_cards.items():
            ns[str(k)] = _wrap_attr(v if isinstance(v, list) else [])
    return AttrDict(ns)


def _make_dicts_ns(cfg: Mapping[str, Any], override: Optional[Mapping[str, Any]] = None) -> AttrDict:
    base = copy.deepcopy(cfg.get("dicts") or {})
    if isinstance(override, Mapping):
        base = _deep_merge(base, override)
    return _wrap_attr(base)


def _check_expr_refs(did: str, loc: str, expr_src: str, cfg: Mapping[str, Any]) -> List[str]:
    """Static AST ref-check catching typos like `cards.nonexistent` or `dicts.methodology.typo`."""
    errs: List[str] = []
    try:
        tree = ast.parse(expr_src, mode="eval")
    except SyntaxError as exc:
        return [f"{did}/{loc}: E_PROOF_EXPR_SYNTAX: 表达式语法错误：{exc.msg}"]

    declared_objs = set((cfg.get("objects") or {}).keys())
    declared_dicts = cfg.get("dicts") or {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "cards" and node.attr not in declared_objs and node.attr not in ("all", "by_id"):
                errs.append(
                    f"{did}/{loc}: E_DEAD_RULE_REF: 表达式引用未声明对象集合 'cards.{node.attr}'（空集合会导致 all(...) 恒真静默放行）"
                )
            elif node.value.id == "dicts" and isinstance(declared_dicts, Mapping) and node.attr not in declared_dicts:
                errs.append(f"{did}/{loc}: E_DEAD_RULE_REF: 表达式引用未声明词典命名空间 'dicts.{node.attr}'")
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Attribute)
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == "dicts"
        ):
            ns_name = node.value.attr
            ns_map = declared_dicts.get(ns_name) if isinstance(declared_dicts, Mapping) else None
            if isinstance(ns_map, Mapping) and node.attr not in ns_map:
                errs.append(
                    f"{did}/{loc}: E_DEAD_RULE_REF: 表达式引用未声明词典键 'dicts.{ns_name}.{node.attr}'（可能导致正则/集合判据静默失效）"
                )
    return errs


def _check_hook_tautology(dom_dir: Path, did: str, hook_rel: str) -> List[str]:
    """Static AST guard ensuring read-only gate hooks can actually report failure (not always-green dummies)."""
    hp = (dom_dir / hook_rel).resolve()
    if not hp.is_file() or hp.is_symlink():
        return [f"{did}/{hook_rel}: E_HOOK_MISSING: 门禁声明的只读探针脚本不存在"]
    try:
        src = hp.read_text("utf-8", errors="replace")
        tree = ast.parse(src, filename=hook_rel)
    except (OSError, SyntaxError) as exc:
        return [f"{did}/{hook_rel}: E_HOOK_SYNTAX: 探针脚本解析失败：{exc}"]

    has_fail_signal = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise):
            has_fail_signal = True
            break
        if isinstance(node, ast.Constant) and node.value is False:
            has_fail_signal = True
            break
        if isinstance(node, ast.Name) and node.id in ("failures", "errors", "errs", "blame_ids", "blames"):
            has_fail_signal = True
            break
        if isinstance(node, ast.Attribute) and node.attr in ("append", "extend", "add"):
            has_fail_signal = True
            break
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            has_fail_signal = True
            break
    if not has_fail_signal:
        return [f"{did}/{hook_rel}: E_HOOK_ALWAYS_PASS: 只读探针未检测到任何失败判据分支，疑似恒真水词门禁"]
    return []


def _base_card(cid: str, otype: str, **extra: Any) -> Dict[str, Any]:
    card: Dict[str, Any] = {
        "id": cid,
        "object_type": otype,
        "title": "01-基线测试卡片",
        "status": "active",
        "body": "# 01-基线测试卡片\n\n> [!abstract] 合法基线正文内容，满足最小结构要求。\n",
        "body_sha256": "0123456789abcdef",
        "sidecar_shas": [],
        "upstream_ids": [],
        "upstream_card_ids": [],
        "constraint_ids": [],
        "source_citations": [],
        "wikilink_targets": [],
        "tags": [],
        "tables": [],
        "attachments": {},
        "open_questions": [],
        "decisions": [],
        "created_by": "Author-a",
    }
    card.update(extra)
    return card


def _run_star_pair(
    prog: StarProgram,
    fn_name: str,
    baseline_env: Mapping[str, Any],
    mutant_env: Mapping[str, Any],
    *,
    expect_substr: str = "",
    label: str = "",
) -> Tuple[bool, Optional[str]]:
    """Run baseline (must pass) -> mutant (must fail) -> baseline re-check (must pass)."""
    r_base = eval_star_rule(prog, fn_name, dict(baseline_env))
    if not r_base.passed:
        return False, f"{label}: E_PROOF_BASELINE_FAILED: 基线合法样本未通过 '{fn_name}'（{r_base.message}）"
    r_mut = eval_star_rule(prog, fn_name, dict(mutant_env))
    if r_mut.passed:
        return False, f"{label}: E_PROOF_MUTANT_SURVIVED: 规则 '{fn_name}' 未拦住植入缺陷样本（疑似静默失效/水词门禁）"
    if expect_substr and expect_substr not in str(r_mut.message or ""):
        return False, (
            f"{label}: E_PROOF_WRONG_ERROR: 规则 '{fn_name}' 虽拦截但报错未命中期望片段 "
            f"'{expect_substr}'（实际：{r_mut.message}）"
        )
    r_restore = eval_star_rule(prog, fn_name, dict(baseline_env))
    if not r_restore.passed:
        return False, f"{label}: E_PROOF_RESTORE_FAILED: 恢复正常基线后 '{fn_name}' 未转绿（疑似副作用）"
    return True, None


def _run_universal_checks(
    dom_dir: Path,
    did: str,
    cfg: Mapping[str, Any],
    prog: Optional[StarProgram],
) -> Tuple[List[str], int, Set[str]]:
    """Zero-config universal hard-gate checks across expressions, Starlark invariants, and hooks."""
    errs: List[str] = []
    passed_cnt = 0
    proven_rules: Set[str] = set()
    dicts_ns = _make_dicts_ns(cfg)
    fn_names = set(prog.functions.keys()) if prog is not None else set()

    # 1. Static reference & tautology audit on all declarative gate/lifecycle expressions
    seen_hooks: Set[str] = set()
    for g in (cfg.get("gates") or []):
        if not isinstance(g, Mapping):
            continue
        gid = str(g.get("id") or "?")
        for idx, a in enumerate(g.get("asserts") or []):
            if isinstance(a, Mapping) and a.get("expr"):
                e_list = _check_expr_refs(did, f"gate:{gid}.asserts[{idx}]", str(a["expr"]), cfg)
                if e_list:
                    errs.extend(e_list)
                else:
                    passed_cnt += 1
        for hk in (g.get("hooks") or []):
            if isinstance(hk, str) and hk.strip():
                seen_hooks.add(hk.strip())
        for cidx, cc in enumerate(g.get("conditional_checks") or []):
            if not isinstance(cc, Mapping):
                continue
            if cc.get("when"):
                e_list = _check_expr_refs(did, f"gate:{gid}.cond[{cidx}].when", str(cc["when"]), cfg)
                if e_list:
                    errs.extend(e_list)
                else:
                    passed_cnt += 1
            for aidx, a in enumerate(cc.get("asserts") or []):
                if isinstance(a, Mapping) and a.get("expr"):
                    e_list = _check_expr_refs(did, f"gate:{gid}.cond[{cidx}].asserts[{aidx}]", str(a["expr"]), cfg)
                    if e_list:
                        errs.extend(e_list)
                    else:
                        passed_cnt += 1
            for hk in (cc.get("hooks") or []):
                if isinstance(hk, str) and hk.strip():
                    seen_hooks.add(hk.strip())

    # 2. Read-only gate hook tautology audit
    for hk in sorted(seen_hooks):
        h_errs = _check_hook_tautology(dom_dir, did, hk)
        if h_errs:
            errs.extend(h_errs)
        else:
            passed_cnt += 1

    if prog is None:
        return errs, passed_cnt, proven_rules

    star_src = str(cfg.get("star_rules_src") or "")

    # 3. Universal Starlark planted-bug mutators (auto-activated when domain defines matching rules)
    # 3a. invariant_figure: must reject active FIG with asset_path missing body image embed
    if "invariant_figure" in fn_names and "has_fig_img" in fn_names:
        ap = "S10-system/assets/FIG-0001/arch.svg"
        c_ok = _wrap_attr(_base_card("FIG-0001", "figure", title="架构图", asset_path=ap, body=f"# 架构图\n\n![[{ap}|架构图]]\n"))
        c_bad = _wrap_attr(_base_card("FIG-0001", "figure", title="架构图", asset_path=ap, body="# 架构图\n\n正文漏写图片嵌入。\n"))
        ok, emsg = _run_star_pair(
            prog,
            "invariant_figure",
            {"card": c_ok, "dicts": dicts_ns},
            {"card": c_bad, "dicts": dicts_ns},
            label=f"{did}/universal:invariant_figure",
        )
        if ok:
            passed_cnt += 1
            proven_rules.add("invariant_figure")
        elif emsg:
            errs.append(emsg)

    # 3b. invariant_source: must reject unarchived local image / host path leak
    if "invariant_source" in fn_names and "RAW_IMG_RE" in star_src:
        c_ok = _wrap_attr(_base_card("SRC-0001", "source", body="# 来源\n\n合法无泄露正文。\n"))
        c_bad = _wrap_attr(_base_card("SRC-0001", "source", body="# 来源\n\n![pic](local/unarchived.png)\n"))
        ok, emsg = _run_star_pair(
            prog,
            "invariant_source",
            {"card": c_ok, "dicts": dicts_ns},
            {"card": c_bad, "dicts": dicts_ns},
            label=f"{did}/universal:invariant_source",
        )
        if ok:
            passed_cnt += 1
            proven_rules.add("invariant_source")
        elif emsg:
            errs.append(emsg)

    # 3c. invariant_artifact: must reject placeholder body
    if "invariant_artifact" in fn_names and "placeholder_regex" in star_src:
        fws = ((cfg.get("dicts") or {}).get("methodology") or {}).get("report_frameworks") or ["general_research"]
        fw0 = str(fws[0]) if isinstance(fws, list) and fws else "general_research"
        c_ok = _wrap_attr(_base_card("ART-0001", "artifact", report_framework=fw0, body="# 研究报告\n\n本报告基于九份来源切片与核心证据系统对比架构差异与验证边界。\n"))
        c_bad = _wrap_attr(_base_card("ART-0001", "artifact", report_framework=fw0, body="# 研究报告\n\n待补充\n"))
        ok, emsg = _run_star_pair(
            prog,
            "invariant_artifact",
            {"card": c_ok, "dicts": dicts_ns},
            {"card": c_bad, "dicts": dicts_ns},
            label=f"{did}/universal:invariant_artifact",
        )
        if ok:
            passed_cnt += 1
            proven_rules.add("invariant_artifact")
        elif emsg:
            errs.append(emsg)

    # 3d. check_title_seq_prefix: must reject title missing 2-digit prefix
    if "check_title_seq_prefix" in fn_names:
        c_ok = _wrap_attr(_base_card("REQ-0001", "requirement", title="01-合法前缀标题"))
        c_bad = _wrap_attr(_base_card("REQ-0001", "requirement", title="无序号前缀标题"))
        op_new = _wrap_attr({"is_new": True})
        ok, emsg = _run_star_pair(
            prog,
            "check_title_seq_prefix",
            {"old": None, "card": c_ok, "op": op_new},
            {"old": None, "card": c_bad, "op": op_new},
            label=f"{did}/universal:check_title_seq_prefix",
        )
        if ok:
            passed_cnt += 1
            proven_rules.add("check_title_seq_prefix")
        elif emsg:
            errs.append(emsg)

    # 3e. check_source_body_g02: must reject host absolute path leak
    if "check_source_body_g02" in fn_names and "HOST_ABS_PATH_RE" in star_src:
        c_ok = _wrap_attr(_base_card("PRD-0001", "prd", source_kind="interactive", source_name="", source_sha256="", request_key="req-01", body="# 01-需求\n\n正文无路径泄露。\n"))
        c_bad = _wrap_attr(_base_card("PRD-0001", "prd", source_kind="interactive", source_name="", source_sha256="", request_key="req-01", body="# 01-需求\n\n参考 /Users/demo/secret.md 原文。\n"))
        ok, emsg = _run_star_pair(
            prog,
            "check_source_body_g02",
            {"card": c_ok, "dicts": dicts_ns},
            {"card": c_bad, "dicts": dicts_ns},
            label=f"{did}/universal:check_source_body_g02",
        )
        if ok:
            passed_cnt += 1
            proven_rules.add("check_source_body_g02")
        elif emsg:
            errs.append(emsg)

    # 3f. gate_g13 epistemic noise check: must reject [推断] residue before freeze
    if "gate_g13" in fn_names and "EPISTEMIC_NOISE_RE" in star_src:
        c_ns = _make_cards_ns(cfg)
        pkg_ok = _wrap_attr(_base_card("SPEC-0001", "spec", status="in_review", body="# 01-规格包\n\n范围与边界已确认。\n", all_members=[]))
        pkg_bad = _wrap_attr(_base_card("SPEC-0001", "spec", status="in_review", body="# 01-规格包\n\n此处仍残留 [推断：待核实] 标签。\n", all_members=[]))
        ok, emsg = _run_star_pair(
            prog,
            "gate_g13",
            {"cards": c_ns, "pkg": pkg_ok},
            {"cards": c_ns, "pkg": pkg_bad},
            label=f"{did}/universal:gate_g13",
        )
        if ok:
            passed_cnt += 1
            proven_rules.add("gate_g13")
        elif emsg:
            errs.append(emsg)

    return errs, passed_cnt, proven_rules


def _load_custom_proofs(dom_dir: Path, did: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    proofs: List[Dict[str, Any]] = []
    errs: List[str] = []
    bp_p = dom_dir / "blueprint.yaml"
    if bp_p.is_file() and not bp_p.is_symlink():
        try:
            bp = parse_blueprint_yaml(bp_p.read_text("utf-8-sig"))
            if isinstance(bp, Mapping) and isinstance(bp.get("rule_proofs"), list):
                proofs.extend(p for p in bp["rule_proofs"] if isinstance(p, Mapping))
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{did}/blueprint.yaml: E_PROOF_PARSE: 解析 rule_proofs 失败：{exc}")
    rp_p = dom_dir / "schema/rule-proofs.yaml"
    if rp_p.is_file() and not rp_p.is_symlink():
        try:
            doc = parse_blueprint_yaml(rp_p.read_text("utf-8-sig"))
            items = doc.get("rule_proofs") if isinstance(doc, Mapping) else (doc if isinstance(doc, list) else [])
            if isinstance(items, list):
                proofs.extend(p for p in items if isinstance(p, Mapping))
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{did}/schema/rule-proofs.yaml: E_PROOF_PARSE: 解析 rule-proofs.yaml 失败：{exc}")
    return [dict(p) for p in proofs], errs


def _build_eval_env(cfg: Mapping[str, Any], raw_env: Mapping[str, Any]) -> Dict[str, Any]:
    env: Dict[str, Any] = {}
    if "cards" in raw_env:
        env["cards"] = _make_cards_ns(cfg, raw_env.get("cards"))
    else:
        env["cards"] = _make_cards_ns(cfg)
    env["dicts"] = _make_dicts_ns(cfg, raw_env.get("dicts") if isinstance(raw_env.get("dicts"), Mapping) else None)
    for k, v in raw_env.items():
        if k in ("cards", "dicts"):
            continue
        env[str(k)] = _wrap_attr(v)
    return env


def _run_hook_probe(dom_dir: Path, hook_rel: str, files_map: Mapping[str, Any], extra_args: Sequence[str]) -> Tuple[bool, str]:
    hp = (dom_dir / hook_rel).resolve()
    if not hp.is_file() or hp.is_symlink():
        return False, f"hook 不存在：{hook_rel}"
    with tempfile.TemporaryDirectory(prefix="gewu-proof-") as td:
        root = Path(td)
        for rel, content in files_map.items():
            rel_s = str(rel).lstrip("/")
            if ".." in Path(rel_s).parts:
                return False, f"非法 proof 夹具路径：{rel_s}"
            dst = root / rel_s
            dst.parent.mkdir(parents=True, exist_ok=True)
            txt = json.dumps(content, ensure_ascii=False, indent=2) + "\n" if isinstance(content, (dict, list)) else str(content)
            dst.write_text(txt, encoding="utf-8")
        cmd = [sys.executable, "-I", "-X", "utf8", "-B", str(hp), "--snapshot-root", str(root), *[str(a) for a in extra_args]]
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        stdout_s = (cp.stdout or "").strip()
        pl: Dict[str, Any] = {}
        if stdout_s.startswith("{"):
            try:
                pl = json.loads(stdout_s)
            except json.JSONDecodeError:
                pl = {}
        passed = (cp.returncode == 0) and bool(pl.get("passed", True))
        msg = "; ".join(str(x) for x in (pl.get("failures") or [])) or (cp.stderr or "").strip() or stdout_s
        return passed, msg


def run_domain_rule_proofs(
    dom_dir: Path,
    did: str,
    cfg: Mapping[str, Any],
    *,
    strict_proofs: bool = False,
) -> Dict[str, Any]:
    """Execute universal + custom Planted-Bug Proofs for a single domain's deterministic hard gates."""
    errs: List[str] = []
    warnings: List[str] = []
    prog: Optional[StarProgram] = None
    star_src = str(cfg.get("star_rules_src") or "").strip()
    if star_src:
        try:
            prog = compile_and_check_starlark(star_src)
        except ExprError as exc:
            return {
                "ok": False,
                "universal_passed": 0,
                "custom_passed": 0,
                "custom_total": 0,
                "errors": [f"{did}/rules.star: E_STARLARK_COMPILE: {exc}"],
                "warnings": [],
            }

    u_errs, u_passed, proven_rules = _run_universal_checks(dom_dir, did, cfg, prog)
    errs.extend(u_errs)

    custom_proofs, cp_errs = _load_custom_proofs(dom_dir, did)
    errs.extend(cp_errs)
    c_passed = 0
    for idx, pf in enumerate(custom_proofs):
        pid = str(pf.get("id") or f"proof-{idx + 1}")
        label = f"{did}/rule_proofs[{pid}]"
        expect_sub = str(pf.get("expect_error_contains") or "").strip()

        if pf.get("rule"):
            rname = str(pf["rule"]).strip()
            if prog is None or rname not in prog.functions:
                errs.append(f"{label}: E_PROOF_RULE_NOT_FOUND: rules.star 中未找到函数 '{rname}'")
                continue
            base_raw = pf.get("baseline") if isinstance(pf.get("baseline"), Mapping) else {}
            mut_patch = pf.get("mutant") if isinstance(pf.get("mutant"), Mapping) else {}
            mut_raw = _deep_merge(base_raw, mut_patch)
            ok, emsg = _run_star_pair(
                prog,
                rname,
                _build_eval_env(cfg, base_raw),
                _build_eval_env(cfg, mut_raw),
                expect_substr=expect_sub,
                label=label,
            )
            if ok:
                c_passed += 1
                proven_rules.add(rname)
            elif emsg:
                errs.append(emsg)
        elif pf.get("expr"):
            esrc = str(pf["expr"]).strip()
            try:
                compile_and_check_expr(esrc)
            except ExprError as exc:
                errs.append(f"{label}: E_PROOF_EXPR_INVALID: {exc}")
                continue
            base_raw = pf.get("baseline") if isinstance(pf.get("baseline"), Mapping) else {}
            mut_patch = pf.get("mutant") if isinstance(pf.get("mutant"), Mapping) else {}
            mut_raw = _deep_merge(base_raw, mut_patch)
            try:
                b_res = eval_expr(esrc, _build_eval_env(cfg, base_raw))
                m_res = eval_expr(esrc, _build_eval_env(cfg, mut_raw))
                r_res = eval_expr(esrc, _build_eval_env(cfg, base_raw))
                b_ok = bool(getattr(b_res, "passed", b_res))
                m_ok = bool(getattr(m_res, "passed", m_res))
                r_ok = bool(getattr(r_res, "passed", r_res))
            except ExprError as exc:
                errs.append(f"{label}: E_PROOF_EXPR_EVAL: {exc}")
                continue
            if not b_ok:
                errs.append(f"{label}: E_PROOF_BASELINE_FAILED: 声明式表达式在基线合法样本上返回 False")
            elif m_ok:
                errs.append(f"{label}: E_PROOF_MUTANT_SURVIVED: 声明式表达式未拦住植入缺陷样本（返回 True）")
            elif not r_ok:
                errs.append(f"{label}: E_PROOF_RESTORE_FAILED: 恢复基线后表达式未返回 True")
            else:
                c_passed += 1
        elif pf.get("hook"):
            hk = str(pf["hook"]).strip()
            b_files = pf.get("baseline_files") if isinstance(pf.get("baseline_files"), Mapping) else {}
            m_files = pf.get("mutant_files") if isinstance(pf.get("mutant_files"), Mapping) else {}
            extra_args = pf.get("args") if isinstance(pf.get("args"), list) else []
            b_ok, b_msg = _run_hook_probe(dom_dir, hk, b_files, extra_args)
            if not b_ok:
                errs.append(f"{label}: E_PROOF_BASELINE_FAILED: 探针 '{hk}' 在基线合法夹具上失败（{b_msg}）")
                continue
            m_ok, m_msg = _run_hook_probe(dom_dir, hk, m_files, extra_args)
            if m_ok:
                errs.append(f"{label}: E_PROOF_MUTANT_SURVIVED: 探针 '{hk}' 未拦住植入缺陷夹具（恒绿失效）")
                continue
            if expect_sub and expect_sub not in m_msg:
                errs.append(f"{label}: E_PROOF_WRONG_ERROR: 探针 '{hk}' 拦截信息未含 '{expect_sub}'（实际：{m_msg}）")
                continue
            c_passed += 1
            proven_rules.add(hk)
        else:
            errs.append(f"{label}: E_PROOF_INVALID_SPEC: 每条 rule_proofs 须声明 rule / expr / hook 之一")

    if strict_proofs and prog is not None:
        guard_fns = sorted(
            fn for fn in prog.functions.keys()
            if fn.startswith(("invariant_", "gate_"))
        )
        unproven = [fn for fn in guard_fns if fn not in proven_rules]
        if unproven:
            errs.append(
                f"{did}/rule_proofs: E_UNPROVEN_RULES: 严格植毒模式下以下确定性硬规则尚未绑定负样本证明：{', '.join(unproven[:8])}"
            )

    return {
        "ok": not errs,
        "universal_passed": u_passed,
        "custom_passed": c_passed,
        "custom_total": len(custom_proofs),
        "proven_rules": sorted(proven_rules),
        "errors": errs,
        "warnings": warnings,
    }
