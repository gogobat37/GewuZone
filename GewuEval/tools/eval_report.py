#!/usr/bin/env python3
"""GewuEval v6 orthogonal cognitive-vs-economy report generator & baseline regression differ."""
from __future__ import annotations
import argparse, json, os, statistics, sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_HERE = Path(__file__).resolve().parent
_DOM_DIR = _HERE.parent
_WS = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or next((p for p in _HERE.parents if (p / "GewuSpace/tools/std-ops").is_dir()), _HERE.parents[1])).resolve()
if str(_WS / "GewuSpace/tools/std-ops") not in sys.path:
    sys.path.insert(0, str(_WS / "GewuSpace/tools/std-ops"))
import tool_sdk


def _to_int(val: Any) -> int:
    s = str(val if val is not None else "").strip()
    return int(s) if s.lstrip("-").isdigit() else 0


def _spread_phrase(old_s: Optional[float], new_s: float) -> str:
    if old_s is None:
        return f"当前综合均分极差为 `{new_s:.1f}` 分"
    if new_s > old_s + 0.05:
        return f"综合均分极差由基线 `{old_s:.1f}` 分扩大为 `{new_s:.1f}` 分"
    if new_s < old_s - 0.05:
        return f"综合均分极差由基线 `{old_s:.1f}` 分收窄为 `{new_s:.1f}` 分"
    return f"综合均分极差与基线持平于 `{new_s:.1f}` 分"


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

    bsl_note = "未指定历史基线"
    if baseline_id and (bsls := tool_sdk.query_ro(_WS, alias, sc, ids=[baseline_id])):
        bsl_note = f"对照基线 `{baseline_id}`（基线分 `{(bsls[0].get('meta') or {}).get('baseline_score', 0)}`）"
    spread = (max(r["overall"] for r in rows) - min(r["overall"] for r in rows)) if len(rows) >= 2 else 0.0
    cog_spread = (max(r["cog_core"] for r in rows) - min(r["cog_core"] for r in rows)) if len(rows) >= 2 else 0.0

    lines = ["# 格物 Agent × LLM 认知深度与执行经济双轴评估报告（v6）", "", "## 1. 认知与逻辑核心榜（剥离步数光环：`0.30*D2 + 0.40*D3 + 0.30*D5`）", "", "| 模型 | 认知逻辑核 | 综合均分 | D2 循证 | D3 原文质量 | D5 多跳逻辑 | 陷阱命中 |", "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |"]
    lines.extend(f"| `{r['model']}` | **{r['cog_core']}** | **{r['overall']}** | {r['d2']} | {r['d3']} | {r['d5']} | `{r['traps']}` |" for r in rows)
    lines.extend(["", "## 2. 协议合规与执行经济榜（首轮裸推率与真实账本开销）", "", "| 模型 | D1 协议 | D4 节俭 | D6 稳定/效费 | 首轮通过率(FPY) | 均步数 | 均 Token | Token 口径 |", "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |"])
    lines.extend(f"| `{r['model']}` | {r['d1']} | {r['d4']} | {r['d6']} | {r['fpy']} | {r['steps']} | {r['tokens']} | `{r['token_source']}` |" for r in rows)
    lines.extend(["", "## 3. 核心诊断结论", "", f"- **区分度表现**：{_spread_phrase(None, spread)}，纯认知逻辑轴极差达 `{cog_spread:.1f}` 分（{bsl_note}）。", "- **正交解耦校验**：L2 盲审已剥离步数、Token 与门禁状态，`D3` 仅反映跨源指代、多跳约束与边界建构质量，工程重试成本收敛于 `D4` 与 `FPY`。", ""])
    out_p = tool_sdk.resolve_exports_dir(sr, out_subpath, edir)
    tool_sdk.atomic_write_sandbox(sr, out_p, "\n".join(lines), system_dir=sdir, exports_dir=edir)
    return {"ok": True, "scope": sc, "models_compared": len(rows), "score_card_ids": [str(s["id"]) for s in scrs], "report_draft_relpath": out_p.relative_to(sr).as_posix(), "leaderboard": rows}


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw = list(argv if argv is not None else sys.argv[1:])
    for i, tok in enumerate(raw[:-1]):
        if tok in ("--actor", "--badge") and not raw[i + 1].startswith("-"):
            os.environ[f"GEWU_{tok[2:].upper()}"] = raw[i + 1]
    ap = argparse.ArgumentParser(description="GewuEval v6 cognitive-vs-economy report summarizer")
    sub = ap.add_subparsers(dest="cmd")
    p_sm = sub.add_parser("summarize")
    for k, req, dflt in (("--scope", True, None), ("--baseline", False, ""), ("--out", False, "reports/rpt-v6-summary.md")):
        p_sm.add_argument(k, required=req, default=dflt)
    args, _ = ap.parse_known_args(argv)
    if args.cmd == "summarize":
        sys.stdout.write(json.dumps(summarize_scope(args.scope, args.baseline, args.out), ensure_ascii=False, indent=2) + "\n")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
