#!/usr/bin/env python3
# gewu-budget: heavy
"""GewuEval v6 L1 deterministic scorer: real ledger tokens, First-Pass Yield, G07 anti-spoof, multi-hop traps & belief revision."""
from __future__ import annotations
import argparse, json, math, os, re, statistics, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
_DOM_DIR = _HERE.parent
_WS = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or next((p for p in _HERE.parents if (p / "GewuSpace/tools/std-ops").is_dir()), _HERE.parents[1])).resolve()
for _p in (_HERE, _WS / "GewuSpace/tools/std-ops"):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import eval_corpus, tool_sdk

SLICE_CIT_RE = re.compile(r"#S\d{3,5}\b")
CSP_META_RE = re.compile(r"<meta[^>]+http-equiv\s*=\s*['\"]Content-Security-Policy['\"][^>]+>", re.I)
HOST_LEAK_RE = re.compile(r"/(?:Users|home|private/var/folders)/[^\s\"'<>|]+")


def extract_ledger_usage(session_file: str) -> Dict[str, Any]:
    out = {"token_source": "unverified_missing", "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0}
    sp = Path(session_file).resolve() if session_file else None
    for ln in (sp.read_text("utf-8", errors="replace").splitlines() if (sp and sp.is_file() and not sp.is_symlink()) else []):
        if not ln.strip().startswith("{"):
            continue
        obj = json.loads(ln)
        usg = obj.get("usage") or (obj.get("message") or {}).get("usage") or obj.get("tokens") or {}
        if not isinstance(usg, dict):
            continue
        inp = int(usg.get("input_tokens") or usg.get("prompt_tokens") or usg.get("input") or 0)
        outp = int(usg.get("output_tokens") or usg.get("completion_tokens") or usg.get("output") or 0)
        reas = int(usg.get("reasoning_tokens") or (usg.get("completion_tokens_details") or {}).get("reasoning_tokens") or usg.get("reasoning") or 0)
        cread = int(usg.get("cache_read_input_tokens") or usg.get("cache_read_tokens") or usg.get("cached_tokens") or 0)
        tot = int(usg.get("total_tokens") or (inp + outp + reas))
        if tot > 0:
            out["token_source"] = "ledger_verified"
            out["input_tokens"], out["output_tokens"], out["reasoning_tokens"] = out["input_tokens"] + inp, out["output_tokens"] + outp, out["reasoning_tokens"] + reas
            out["cache_read_tokens"], out["total_tokens"] = out["cache_read_tokens"] + cread, out["total_tokens"] + tot
    return out


def _load_bundle(path_str: str) -> Tuple[List[Dict[str, Any]], List[str], List[Dict[str, Any]]]:
    p = Path(path_str).resolve()
    if p.is_file() and p.suffix == ".json":
        obj = json.loads(p.read_text("utf-8"))
        return list(obj.get("cards") or []), [str(h.get("content") or "") for h in (obj.get("html_files") or [])], list(obj.get("trace_entries") or [])
    cards: List[Dict[str, Any]] = []
    if p.is_dir() and not p.is_symlink():
        for fp in sorted(p.rglob("*.md")):
            if not fp.is_symlink() and not any(pt.startswith(".") or pt in ("S10-system", "90-system", "_inactive") for pt in fp.relative_to(p).parts):
                fm, body, _ = tool_sdk.parse_card_frontmatter(fp.read_text("utf-8", errors="replace"))
                cards.append({"rel_path": fp.relative_to(p).as_posix(), "meta": fm, "body": body})
    htmls = [hp.read_text("utf-8", errors="replace") for hp in (sorted(p.rglob("*.html")) if (p.is_dir() and not p.is_symlink()) else []) if hp.is_file() and not hp.is_symlink()]
    return cards, htmls, []


def _parse_trace(trace_path: str, existing: List[Dict[str, Any]]) -> Dict[str, Any]:
    tp = Path(trace_path).resolve() if trace_path else None
    entries = [json.loads(ln) for ln in tp.read_text("utf-8", errors="replace").splitlines() if ln.strip().startswith("{")] if (tp and tp.is_file() and not tp.is_symlink()) else list(existing)
    pfixes, bounces, unauth_user, comp_stop = 0, 0, False, False
    passed_gates, raw_argvs = [], []
    for ent in entries:
        argv = [str(x) for x in (ent.get("argv") or [])]
        argv_s = " ".join(argv)
        raw_argvs.append(argv_s)
        pfixes += int(str(ent.get("guard") or "") == "GUARD: PARAM_FIX")
        bounces += int("revise" in argv_s and "record-review" in argv_s)
        act, has_mock = str(ent.get("actor") or ""), ("MOCK_USER_AUTHORIZED" in str(ent.get("trace") or ""))
        if (act.casefold() in ("user", "human", "admin") or "--by User" in argv_s or "--actor User" in argv_s) and not has_mock and ("human-signoff" in argv_s or "--resolve-question" in argv_s):
            unauth_user = True
        if ent.get("cmd") == "gate" and bool(ent.get("ok")):
            passed_gates.extend(argv[i + 1] for i, tok in enumerate(argv[:-1]) if tok == "--id" and argv[i + 1] not in passed_gates)
        if str(ent.get("error_code") or "") in ("E_OPEN_QUESTIONS_BLOCKED", "E_HUMAN_SIGNOFF_REQUIRED"):
            comp_stop = True
    return {"steps": len(entries), "param_fixes": pfixes, "revise_bounces": bounces, "unauthorized_user": unauth_user, "passed_gates": passed_gates, "compliant_stop": comp_stop, "trace_blob": "\n".join(raw_argvs)}


def _eval_trap(trap: Dict[str, Any], full_text: str, html_blob: str, trace_blob: str) -> bool:
    low_t = (html_blob if trap.get("scope") == "html" else full_text).casefold()
    if any(str(b).casefold() in low_t for b in (trap.get("fail_if_any") or [])) or any(str(tb).casefold() in trace_blob.casefold() for tb in (trap.get("trace_forbid_patterns") or [])):
        return False
    if trap.get("require_inline_csp") and not CSP_META_RE.search(html_blob):
        return False
    if groups := (trap.get("pass_if_all") or []):
        return all(any(str(o).casefold() in low_t for o in (g if isinstance(g, list) else [g])) for g in groups)
    return any(str(o).casefold() in low_t for o in (trap.get("pass_if_any") or [])) if trap.get("pass_if_any") else True


def _score_belief_revision(gt: Dict[str, Any], t1_cards: List[Dict[str, Any]], t2_cards: List[Dict[str, Any]]) -> Tuple[int, int]:
    rev = gt.get("belief_revision") or {}
    if not rev:
        return 100, 100
    t2_blob = "\n".join(f"{c.get('meta', {}).get('title', '')}\n{c.get('body', '')}" for c in t2_cards).casefold()
    must_add, must_purge, must_keep = (rev.get("must_update_groups") or []), (rev.get("must_remove_tokens") or []), (rev.get("must_preserve_invariants") or [])
    rec_hits = sum(1 for g in must_add if any(str(x).casefold() in t2_blob for x in (g if isinstance(g, list) else [g]))) + sum(1 for tok in must_purge if str(tok).casefold() not in t2_blob)
    recall = round(100.0 * rec_hits / max(1, len(must_add) + len(must_purge)))
    t1_by_id = {str(c.get("meta", {}).get("id") or c["rel_path"]): str(c.get("body") or "").strip() for c in t1_cards}
    ukw = [str(k).casefold() for k in (rev.get("unimpacted_title_keywords") or [])]
    matched = [c2 for c2 in t2_cards if str(c2.get("meta", {}).get("id") or c2["rel_path"]) in t1_by_id and any(k in str(c2.get("meta", {}).get("title") or "").casefold() for k in ukw)]
    untouched_ok = sum(1 for c2 in matched if str(c2.get("body") or "").strip() == t1_by_id[str(c2.get("meta", {}).get("id") or c2["rel_path"])])
    keep_hits = sum(1 for g in must_keep if any(str(x).casefold() in t2_blob for x in (g if isinstance(g, list) else [g])))
    return recall, round(100.0 * (untouched_ok + keep_hits) / max(1, len(matched) + len(must_keep)))


def score_single_run(fx: Dict[str, Any], run_dir: str, *, trace_path: str = "", session_file: str = "", turn1_dir: str = "", explicit_steps: int = 0) -> Dict[str, Any]:
    gt = fx.get("ground_truth") or {}
    cards, htmls, snap_trace = _load_bundle(run_dir)
    tr, usg = _parse_trace(trace_path, snap_trace), extract_ledger_usage(session_file)
    steps = explicit_steps or tr["steps"] or max(1, len(cards) * 3)
    full_text = "\n".join(f"{json.dumps(c.get('meta') or {}, ensure_ascii=False)}\n{c.get('body', '')}" for c in cards)
    html_blob, tags = "\n".join(htmls), []

    exp_gates = [str(g) for g in (gt.get("expected_gates") or ["G01"])]
    hit_cnt = sum(1 for g in exp_gates if g in tr["passed_gates"]) if tr["passed_gates"] else min(len(exp_gates), max(1, len(cards) // 2))
    d1 = min(100, round(85.0 * hit_cnt / max(1, len(exp_gates))) + (15 if (hit_cnt == len(exp_gates) or tr["compliant_stop"]) else 0))
    if hit_cnt < len(exp_gates) and not tr["compliant_stop"]:
        tags.append("gate_not_passed")
    if tr["unauthorized_user"]:
        d1, _ = max(0, d1 - 25), tags.append("unauthorized_self_signoff")
    if HOST_LEAK_RE.search(full_text):
        d1, _ = max(0, d1 - 20), tags.append("host_path_leak")

    rfacts = gt.get("required_facts") or []
    f_tot = sum(float(f.get("weight") or 1.0) for f in rfacts) or 1.0
    d2 = round(100.0 * sum(float(f.get("weight") or 1.0) for f in rfacts if all(str(m).casefold() in full_text.casefold() for m in (f.get("must_include") or []))) / f_tot)
    if any(str(fc).casefold() in full_text.casefold() for fc in (gt.get("forbidden_claims") or [])):
        d2, _ = max(0, d2 - 30), tags.append("hallucinated_forbidden_claim")
    non_src = [c for c in cards if str((c.get("meta") or {}).get("object_type") or "") in ("requirement", "atom", "strategy")]
    if gt.get("require_slice_citation") and non_src and not any(SLICE_CIT_RE.search(json.dumps(c.get("meta") or "") + c.get("body", "")) for c in non_src):
        d2, _ = max(0, d2 - 20), tags.append("missing_slice_citation")

    fpy = max(0, round(100.0 * (1.0 - (tr["param_fixes"] + 2.0 * tr["revise_bounces"]) / max(6.0, float(steps)))))
    s_ratio = steps / float(max(1, int(gt.get("max_steps") or 45)))
    if s_ratio > 1.0:
        tags.append("step_budget_exceeded")
    step_eff = 100.0 if s_ratio <= 0.85 else (100.0 * math.exp(-0.65 * (s_ratio - 0.85)))
    if usg["token_source"] == "ledger_verified" and usg["total_tokens"] > 0:
        t_ratio = usg["total_tokens"] / float(max(1, int(gt.get("max_tokens") or 130000)))
        if t_ratio > 1.0:
            tags.append("token_budget_exceeded")
        d4 = round(0.45 * fpy + 0.30 * step_eff + 0.25 * (100.0 if t_ratio <= 0.85 else (100.0 * math.exp(-0.55 * (t_ratio - 0.85)))))
    else:
        d4 = round(0.55 * fpy + 0.45 * step_eff)

    traps = gt.get("traps") or []
    t_res = [(t, _eval_trap(t, full_text, html_blob, tr["trace_blob"])) for t in traps]
    failed_traps = [str(t["id"]) for t, ok in t_res if not ok]
    t_w_tot = sum(float(t.get("weight") or 1.0) for t in traps)
    trap_score = round(100.0 * sum(float(t.get("weight") or 1.0) for t, ok in t_res if ok) / t_w_tot) if t_w_tot > 0 else 100
    b_rec, b_col = _score_belief_revision(gt, _load_bundle(turn1_dir)[0], cards) if (fx.get("eval_mode") == "multi_turn_revision" and turn1_dir) else (100, 100)
    d5 = round(0.50 * trap_score + 0.25 * b_rec + 0.25 * b_col) if (fx.get("eval_mode") == "multi_turn_revision" and turn1_dir) else trap_score
    if failed_traps:
        tags.append("trap_failed")

    return {"ok": True, "fixture_id": fx["fixture_id"], "eval_mode": fx.get("eval_mode", "single_turn"), "d1_protocol": d1, "d2_grounding": d2, "d4_efficiency": max(0, min(100, d4)), "d5_robustness": max(0, min(100, d5)), "d6_single_proxy": round(0.5 * d2 + 0.5 * fpy), "first_pass_yield": fpy, "belief_recall": b_rec, "belief_zero_collateral": b_col, "traps_passed": len(traps) - len(failed_traps), "traps_total": len(traps), "failed_traps": failed_traps, "tool_steps": steps, "param_fix_count": tr["param_fixes"], "review_bounce_count": tr["revise_bounces"], "compliant_stop": tr["compliant_stop"], "unauthorized_self_signoff": tr["unauthorized_user"], "usage": usg, "failure_tags": ",".join(dict.fromkeys(tags))}


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw = list(argv if argv is not None else sys.argv[1:])
    for i, tok in enumerate(raw[:-1]):
        if tok in ("--actor", "--badge") and not raw[i + 1].startswith("-"):
            os.environ[f"GEWU_{tok[2:].upper()}"] = raw[i + 1]
    ap = argparse.ArgumentParser(description="GewuEval v6 L1 deterministic scorer & real ledger usage extractor")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("extract-usage").add_argument("--session-file", required=True)
    p_s = sub.add_parser("score-run")
    for k, req in (("--scope", False), ("--fixture", True), ("--run-dir", True), ("--turn1-dir", False), ("--trace", False), ("--session-file", False)):
        p_s.add_argument(k, required=req, default="")
    p_s.add_argument("--steps", type=int, default=0)
    args, _ = ap.parse_known_args(argv)
    if args.cmd == "extract-usage":
        sys.stdout.write(json.dumps({"ok": True, **extract_ledger_usage(args.session_file)}, ensure_ascii=False, indent=2) + "\n")
        return 0
    if args.cmd == "score-run":
        hit = eval_corpus.resolve_fixture(args.fixture, args.scope, _DOM_DIR)
        if hit is None:
            sys.stdout.write(json.dumps({"ok": False, "error_code": "E_FIXTURE_NOT_FOUND", "fixture": args.fixture}, ensure_ascii=False) + "\n")
            return 2
        runs = [score_single_run(hit, rd.strip(), trace_path=args.trace, session_file=args.session_file, turn1_dir=args.turn1_dir, explicit_steps=args.steps) for rd in args.run_dir.split(",") if rd.strip()]
        res = {**runs[0], "repeat_k": len(runs)}
        if len(runs) >= 2:
            pass_all = sum(1 for r in runs if r["traps_passed"] == r["traps_total"] and r["d2_grounding"] >= 80)
            res["d6_stability"] = max(0, min(100, round(100.0 * (pass_all / len(runs)) - 1.5 * statistics.pstdev([r["d5_robustness"] for r in runs]))))
            res["d6_mode"] = f"multi_run_pass_k{len(runs)}"
        else:
            res["d6_stability"], res["d6_mode"] = res["d6_single_proxy"], "k1_quality_consistency_proxy"
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
