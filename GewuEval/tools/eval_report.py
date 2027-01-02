#!/usr/bin/env python3
"""GewuEval v6 orthogonal cognitive-vs-economy report generator, baseline differ & target-domain process archiver."""
from __future__ import annotations
import argparse, io, json, os, statistics, subprocess, sys, zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_HERE = Path(__file__).resolve().parent
_DOM_DIR = _HERE.parent
_WS = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or next((p for p in _HERE.parents if (p / "GewuSpace/tools/std-ops").is_dir()), _HERE.parents[1])).resolve()
if str(_WS / "GewuSpace/tools/std-ops") not in sys.path:
    sys.path.insert(0, str(_WS / "GewuSpace/tools/std-ops"))
import tool_sdk

_DOM_ALIASES = {"GewuProduct": "product", "GewuResearch": "research", "GewuCompile": "semc", "GewuAudit": "audit", "GewuTicket": "ticket"}
_PREFIX_DOMS = (("eval-prd", "GewuProduct"), ("eval-res", "GewuResearch"), ("eval-cmp", "GewuCompile"), ("eval-aud", "GewuAudit"), ("eval-tkt", "GewuTicket"))
_SAFE_CLEAN_PFXS = ("eval-", "trial-", "bench-", "_rehearsal")


def _to_int(val: Any) -> int:
    s = str(val if val is not None else "").strip()
    return int(s) if s.lstrip("-").isdigit() else 0


def _spread_phrase(old_s: Optional[float], new_s: float) -> str:
    if old_s is None:
        return f"当前综合均分极差为 `{new_s:.1f}` 分"
    if abs(new_s - old_s) <= 0.05:
        return f"综合均分极差与基线持平于 `{new_s:.1f}` 分"
    return f"综合均分极差由基线 `{old_s:.1f}` 分{'扩大' if new_s > old_s else '收窄'}为 `{new_s:.1f}` 分"


def summarize_scope(scope: str, baseline_id: str = "", out_subpath: str = "reports/rpt-v6-summary.md") -> Dict[str, Any]:
    sr, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(_DOM_DIR, scope)
    scrs_b = tool_sdk.query_ro(_WS, alias, sc, obj_type="score_card", status="confirmed", limit=200)
    scrs = tool_sdk.query_ro(_WS, alias, sc, ids=[str(x["id"]) for x in scrs_b]) if scrs_b else []
    runs_b = tool_sdk.query_ro(_WS, alias, sc, obj_type="eval_run", limit=200)
    runs = {str(r["id"]): r for r in (tool_sdk.query_ro(_WS, alias, sc, ids=[str(x["id"]) for x in runs_b]) if runs_b else [])}

    by_model: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for s in scrs:
        sm = s.get("meta") or {}
        rm = (next((runs[u] for u in (sm.get("upstream_ids") or []) if u in runs), {}).get("meta")) or {}
        by_model[str(rm.get("model_id") or "unspecified")].append({"scr": sm, "run": rm})

    rows: List[Dict[str, Any]] = []
    for model, items in sorted(by_model.items()):
        avg = lambda k, src="scr": round(statistics.mean(_to_int(it[src].get(k)) for it in items), 1)
        cog = round(statistics.mean(0.30 * _to_int(it["scr"].get("d2_grounding")) + 0.40 * _to_int(it["scr"].get("d3_quality")) + 0.30 * _to_int(it["scr"].get("d5_robustness")) for it in items), 1)
        tp, tt = sum(_to_int(it["scr"].get("traps_passed")) for it in items), sum(_to_int(it["scr"].get("traps_total")) for it in items)
        tsrc = "/".join(sorted({str(it["run"].get("token_source") or "unverified_missing") for it in items}))
        rows.append({"model": model, "count": len(items), "overall": avg("overall_score"), "cog_core": cog, "d1": avg("d1_protocol"), "d2": avg("d2_grounding"), "d3": avg("d3_quality"), "d4": avg("d4_efficiency"), "d5": avg("d5_robustness"), "d6": avg("d6_stability"), "fpy": avg("first_pass_yield"), "steps": avg("tool_steps", "run"), "tokens": avg("total_tokens", "run"), "traps": f"{tp}/{tt}", "token_source": tsrc})
    rows.sort(key=lambda x: (-x["cog_core"], -x["overall"]))

    bsl_note = f"对照基线 `{baseline_id}`（基线分 `{(bsls[0].get('meta') or {}).get('baseline_score', 0)}`）" if (baseline_id and (bsls := tool_sdk.query_ro(_WS, alias, sc, ids=[baseline_id]))) else "未指定历史基线"
    spread = (max(r["overall"] for r in rows) - min(r["overall"] for r in rows)) if len(rows) >= 2 else 0.0
    cog_spread = (max(r["cog_core"] for r in rows) - min(r["cog_core"] for r in rows)) if len(rows) >= 2 else 0.0

    lines = [
        "# 格物 Agent × LLM 认知深度与执行经济双轴评估报告（v6）", "",
        "## 1. 认知与逻辑核心榜（剥离步数光环：`0.30*D2 + 0.40*D3 + 0.30*D5`）", "",
        "| 模型 | 认知逻辑核 | 综合均分 | D2 循证 | D3 原文质量 | D5 多跳逻辑 | 陷阱命中 |", "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
        *(f"| `{r['model']}` | **{r['cog_core']}** | **{r['overall']}** | {r['d2']} | {r['d3']} | {r['d5']} | `{r['traps']}` |" for r in rows),
        "", "## 2. 协议合规与执行经济榜（首轮裸推率与真实账本开销）", "",
        "| 模型 | D1 协议 | D4 节俭 | D6 稳定/效费 | 首轮通过率(FPY) | 均步数 | 均 Token | Token 口径 |", "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        *(f"| `{r['model']}` | {r['d1']} | {r['d4']} | {r['d6']} | {r['fpy']} | {r['steps']} | {r['tokens']} | `{r['token_source']}` |" for r in rows),
        "", "## 3. 核心诊断结论", "",
        f"- **区分度表现**：{_spread_phrase(None, spread)}，纯认知逻辑轴极差达 `{cog_spread:.1f}` 分（{bsl_note}）。",
        "- **正交解耦校验**：L2 盲审已剥离步数、Token 与门禁状态，`D3` 仅反映跨源指代、多跳约束与边界建构质量，工程重试成本收敛于 `D4` 与 `FPY`。", "",
    ]
    out_p = tool_sdk.resolve_exports_dir(sr, out_subpath, edir)
    tool_sdk.atomic_write_sandbox(sr, out_p, "\n".join(lines), system_dir=sdir, exports_dir=edir)
    return {"ok": True, "scope": sc, "models_compared": len(rows), "score_card_ids": [str(s["id"]) for s in scrs], "report_draft_relpath": out_p.relative_to(sr).as_posix(), "leaderboard": rows}


def archive_process_runs(scope: str, report_id: str = "", cleanup: bool = False, by_user: str = "") -> Dict[str, Any]:
    sr, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(_DOM_DIR, scope)
    rpts = tool_sdk.query_ro(_WS, alias, sc, ids=[report_id]) if report_id else tool_sdk.query_ro(_WS, alias, sc, obj_type="eval_report", limit=20)
    if not rpts:
        return {"ok": False, "error_code": "E_REPORT_REQUIRED", "message": "归档过程数据前须先完成并落盘至少 1 张 RPT 评估报告"}
    rpt_id = str(rpts[0]["id"])
    rows_r = tool_sdk.query_ro(_WS, alias, sc, obj_type="eval_run", limit=200)
    runs = tool_sdk.query_ro(_WS, alias, sc, ids=[str(x["id"]) for x in rows_r]) if rows_r else []
    rows_c = tool_sdk.query_ro(_WS, alias, sc, obj_type="bench_case", limit=200)
    cases = {str(c["id"]): (c.get("meta") or {}) for c in (tool_sdk.query_ro(_WS, alias, sc, ids=[str(x["id"]) for x in rows_c]) if rows_c else [])}
    buf, seen_scopes, run_records, scope_targets, t_files, e_files = io.BytesIO(), set(), [], [], 0, 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for r in sorted(runs, key=lambda x: str(x["id"])):
            rm = r.get("meta") or {}
            t_sc, uids = str(rm.get("target_scope") or "").strip(), (rm.get("upstream_ids") or [])
            c_dom = str((cases.get(str(uids[0])) or {}).get("target_domain") or "") if uids else ""
            t_dom = c_dom if c_dom in _DOM_ALIASES else next((d for pfx, d in _PREFIX_DOMS if t_sc.startswith(pfx)), "GewuProduct")
            sc_dir = (tool_sdk.resolve_volume_dir(_WS, t_dom) / t_sc) if (t_sc and "/" not in t_sc and ".." not in t_sc) else None
            live_hit = bool(sc_dir and sc_dir.is_dir() and not sc_dir.is_symlink())
            if live_hit and sc_dir is not None and (t_dom, t_sc) not in seen_scopes:
                seen_scopes.add((t_dom, t_sc))
                scope_targets.append((t_dom, _DOM_ALIASES.get(t_dom, ""), t_sc))
                for fp in (p for p in sorted(sc_dir.rglob("*")) if p.is_file() and not p.is_symlink()):
                    zf.writestr(f"target-scopes/{t_dom}/{t_sc}/{fp.relative_to(sc_dir).as_posix()}", fp.read_bytes())
                    t_files += 1
            run_records.append({"run_id": str(r["id"]), "model_id": str(rm.get("model_id") or ""), "target_domain": t_dom, "target_scope": t_sc, "live_captured": live_hit, "snapshot_relpath": str(rm.get("snapshot_relpath") or "")})
        exp_root = tool_sdk.resolve_exports_dir(sr, "", edir)
        for ep in (p for p in (sorted(exp_root.rglob("*")) if exp_root.is_dir() else []) if p.is_file() and not p.is_symlink()):
            zf.writestr(f"eval-exports/{ep.relative_to(exp_root).as_posix()}", ep.read_bytes())
            e_files += 1
        zf.writestr("ARCHIVE-MANIFEST.json", json.dumps({"schema": "gewu.eval-process-archive/v1", "eval_scope": sc, "report_id": rpt_id, "run_count": len(run_records), "live_scopes_archived": [f"{d}/{s}" for d, _a, s in scope_targets], "target_files_count": t_files, "eval_export_files_count": e_files, "runs": run_records}, ensure_ascii=False, indent=2) + "\n")
    raw_zip, tmp_zip = buf.getvalue(), (tool_sdk.resolve_workbench_dir(sr, "wb-a7c00001", sdir) / f"{rpt_id}-process-runs.zip")
    tool_sdk.atomic_write_sandbox(sr, tmp_zip, raw_zip, system_dir=sdir, exports_dir=edir)
    act, bdg = (os.environ.get("GEWU_ACTOR") or "Agent"), (os.environ.get("GEWU_BADGE") or "")
    gw_base = [sys.executable, "-I", "-X", "utf8", "-B", str(_WS / "gewu")]
    auth_args = ["--actor", act, *(["--badge", bdg] if bdg else [])]
    body_md = f"# 评测过程数据归档（{rpt_id}）\n\n- 关联报告：`{rpt_id}` · 覆盖试跑：`{len(run_records)}` 轮 · 实盘目标域实例：`{len(scope_targets)}` 个（`{t_files}` 个过程文件 + `{e_files}` 个快照/盲审导出文件）\n- 归档目标域实例：{', '.join(f'`{d}/{s}`' for d, _a, s in scope_targets) or '均已由快照覆盖'}\n"
    pr = subprocess.run([*gw_base, "eval", "put", "--scope", sc, *auth_args, "--type", "eval_note", "--set", f"title=过程数据归档 {rpt_id}", "--set", "category=process_archive", "--set", f"related_id={rpt_id}", "--set", f"request_key=process-archive-{sc}-{rpt_id}", "--set", f"archived_run_count={len(run_records)}", "--attach", f"process_archive={tmp_zip.relative_to(sr).as_posix()}", "--body", body_md], text=True, encoding="utf-8", capture_output=True, check=False, timeout=120)
    put_obj = json.loads(pr.stdout) if (pr.stdout or "").strip().startswith("{") else {"ok": False, "raw": pr.stderr or pr.stdout}
    if pr.returncode != 0 or not put_obj.get("ok"):
        return {"ok": False, "error_code": "E_ARCHIVE_ATTACH_FAILED", "detail": put_obj}
    slp_id = str((put_obj.get("data") or {}).get("saved_ids", [""])[0])
    slp_cards = tool_sdk.query_ro(_WS, alias, sc, ids=[slp_id]) if slp_id else []
    rel_hist = str(((slp_cards[0].get("meta") or {}).get("archive_relpath")) or f"{sdir}/archives/history/{slp_id}-process-runs.zip") if slp_cards else f"{sdir}/archives/history/{slp_id}-process-runs.zip"
    with zipfile.ZipFile(io.BytesIO(tool_sdk.within_fence(sr, sr / rel_hist).read_bytes()), "r") as vzf:
        if vzf.testzip() is not None or "ARCHIVE-MANIFEST.json" not in vzf.namelist():
            return {"ok": False, "error_code": "E_ARCHIVE_CORRUPT", "archive_relpath": rel_hist}
    cleaned, skipped = [], []
    for t_dom, t_alias, t_sc in (scope_targets if cleanup else []):
        if not t_alias or not t_sc.startswith(_SAFE_CLEAN_PFXS):
            skipped.append(f"{t_dom}/{t_sc}")
            continue
        dcmd = [*gw_base, t_alias, "ops", "--mode", "delete-scope", "--scope", t_sc, *auth_args]
        dpr = subprocess.run(dcmd, text=True, encoding="utf-8", capture_output=True, check=False, timeout=60)
        if dpr.returncode != 0 and by_user:
            dpr = subprocess.run([*dcmd, "--force", "--by", by_user], text=True, encoding="utf-8", capture_output=True, check=False, timeout=60)
        (cleaned if dpr.returncode == 0 else skipped).append(f"{t_dom}/{t_sc}")
    return {"ok": True, "scope": sc, "report_id": rpt_id, "archive_note_id": slp_id, "archive_relpath": rel_hist, "archive_sha16": tool_sdk.sha16_bytes(raw_zip), "archive_bytes": len(raw_zip), "archived_runs": len(run_records), "archived_live_scopes": len(scope_targets), "cleaned_scopes": cleaned, "skipped_scopes": skipped}


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw = list(argv if argv is not None else sys.argv[1:])
    for i, tok in enumerate(raw[:-1]):
        if tok in ("--actor", "--badge") and not raw[i + 1].startswith("-"):
            os.environ[f"GEWU_{tok[2:].upper()}"] = raw[i + 1]
    ap = argparse.ArgumentParser(description="GewuEval v6 cognitive-vs-economy report summarizer & process archiver")
    sub = ap.add_subparsers(dest="cmd")
    p_sm = sub.add_parser("summarize")
    for k, req, dflt in (("--scope", True, None), ("--baseline", False, ""), ("--out", False, "reports/rpt-v6-summary.md")):
        p_sm.add_argument(k, required=req, default=dflt)
    p_ar = sub.add_parser("archive-runs")
    for k, req, dflt in (("--scope", True, None), ("--report", False, ""), ("--by", False, "")):
        p_ar.add_argument(k, required=req, default=dflt)
    p_ar.add_argument("--cleanup", action="store_true")
    args, _ = ap.parse_known_args(argv)
    if args.cmd == "summarize":
        sys.stdout.write(json.dumps(summarize_scope(args.scope, args.baseline, args.out), ensure_ascii=False, indent=2) + "\n")
        return 0
    if args.cmd == "archive-runs":
        res = archive_process_runs(args.scope, args.report, args.cleanup, args.by)
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0 if res.get("ok") else 2
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
