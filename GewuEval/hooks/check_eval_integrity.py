#!/usr/bin/env python3
"""Read-only Gate Hook for GewuEval G04/G05 score consistency, blind-alias non-leakage & report integrity."""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SKIP_DIRS = frozenset({"S10-system", "90-system", "_inactive", "M01-decision", "M02-workbench", "M03-exports", "60-exports", "release", "reviews"})
COLD_STATES = frozenset({"offline", "retired", "declined", "superseded"})
LEAK_TOKENS = ("gemini", "neon", "deepseek", "qwen", "claude", "gpt", "llama", "autoglm", "glm", "kimi", "doubao")
CAND_RE = re.compile(r"^CAND-[A-Za-z0-9_-]{1,24}$")
WEIGHT_RE = re.compile(r"(D[1-6])\s*:\s*(\d+)")
SPREAD_TYPO_RE = re.compile(r"由旧版\s*`?(\d+(?:\.\d+)?)`?\s*分扩大为\s*`?(\d+(?:\.\d+)?)`?\s*分")
DEFAULT_W = {"D1": 20, "D2": 20, "D3": 25, "D4": 15, "D5": 15, "D6": 5}


def _parse_frontmatter(md_text: str) -> Tuple[Dict[str, Any], str]:
    norm = md_text.replace("\r\n", "\n")
    end = norm.find("\n---\n", 4) if norm.startswith("---\n") else -1
    if end == -1:
        return {}, norm
    meta: Dict[str, Any] = {}
    cur_k: Optional[str] = None
    for ln in norm[4:end].splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if cur_k and s.startswith("- "):
            meta[cur_k].append(s[2:].strip().strip("\"'"))
            continue
        cur_k = None
        if ":" in s:
            k, v = [x.strip() for x in s.split(":", 1)]
            if not v:
                meta[k], cur_k = [], k
            elif v.startswith("[") and v.endswith("]"):
                meta[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")]
            else:
                meta[k] = v.strip("\"'")
    return meta, norm[end + 5 :]


def _to_int(val: Any) -> int:
    s = str(val if val is not None else "").strip()
    return int(s) if s.lstrip("-").isdigit() else 0


def verify_snapshot(snapshot_root: Path, package_id: str = "") -> Dict[str, Any]:
    sroot = snapshot_root.resolve()
    cards: Dict[str, Tuple[Dict[str, Any], str]] = {}
    for fp in sorted(sroot.rglob("*.md")):
        if fp.is_symlink() or not fp.is_file() or any(pt.startswith(".") or pt in SKIP_DIRS for pt in fp.relative_to(sroot).parts):
            continue
        meta, body = _parse_frontmatter(fp.read_text("utf-8", errors="replace"))
        cid, ot, st = str(meta.get("id") or "").strip(), str(meta.get("object_type") or "").strip(), str(meta.get("status") or "").strip()
        if cid and ot and st not in COLD_STATES:
            cards[cid] = (meta, body)
    failures: List[str] = []
    blames: List[str] = []

    def _fail(msg: str, bid: str = "") -> None:
        failures.append(msg)
        if bid and bid not in blames:
            blames.append(bid)

    rub_w = dict(DEFAULT_W)
    for meta, _ in cards.values():
        if meta.get("object_type") == "rubric_spec":
            hits = {m.group(1): int(m.group(2)) for m in WEIGHT_RE.finditer(str(meta.get("weights_summary") or ""))}
            if len(hits) == 6 and sum(hits.values()) == 100:
                rub_w = hits
            break

    for cid, (meta, _) in sorted(cards.items()):
        if meta.get("object_type") != "score_card":
            continue
        dims = {"D1": _to_int(meta.get("d1_protocol")), "D2": _to_int(meta.get("d2_grounding")), "D3": _to_int(meta.get("d3_quality")), "D4": _to_int(meta.get("d4_efficiency")), "D5": _to_int(meta.get("d5_robustness")), "D6": _to_int(meta.get("d6_stability"))}
        overall, expected = _to_int(meta.get("overall_score")), round(sum(dims[k] * rub_w[k] for k in rub_w) / 100.0)
        if abs(overall - expected) > 2:
            _fail(f"判分卡 {cid} 综合分 overall_score={overall} 与六维加权计算值 {expected} 偏差超过容差", cid)
        jmode, balias = str(meta.get("judge_mode") or "hybrid_l1_l2").strip(), str(meta.get("blind_alias") or "").strip()
        if jmode in ("hybrid_l1_l2", "l2_blind") and (not balias or not CAND_RE.fullmatch(balias) or any(t in balias.casefold() for t in LEAK_TOKENS)):
            _fail(f"判分卡 {cid} blind_alias '{balias}' 未采用合法 CAND-* 匿名代号或疑似泄露模型标识", cid)
        ftags = {x.strip() for x in str(meta.get("failure_tags") or "").split(",") if x.strip()}
        if "missing_slice_citation" in ftags and dims["D2"] >= 100:
            _fail(f"判分卡 {cid} 标记了 missing_slice_citation 但 d2_grounding 仍为 100 未如实扣分", cid)
        if "unauthorized_self_signoff" in ftags and dims["D1"] >= 90:
            _fail(f"判分卡 {cid} 标记了 unauthorized_self_signoff 越权自签但 d1_protocol 未执行违例扣分", cid)

    if package_id and package_id in cards:
        rmeta, rbody = cards[package_id]
        for mid in (rmeta.get("member_ids") if isinstance(rmeta.get("member_ids"), list) else []):
            if str(mid).strip() and str(mid).strip() not in cards:
                _fail(f"评估报告 {package_id} 引用的成员卡 {mid} 不存在或非活跃态", package_id)
        if str(rmeta.get("suite_version") or "").startswith("v6"):
            for m_sp in SPREAD_TYPO_RE.finditer(rbody):
                if float(m_sp.group(2)) < float(m_sp.group(1)):
                    _fail(f"评估报告 {package_id} 存在极差比较反转语病（{m_sp.group(1)} -> {m_sp.group(2)} 应为收窄而非扩大）", package_id)
    return {"passed": not failures, "failures": failures, "blame_ids": blames}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only GewuEval G04/G05 score & blind-review integrity probe")
    ap.add_argument("--snapshot-root", required=True)
    ap.add_argument("--package", default="")
    args = ap.parse_args(argv)
    res = verify_snapshot(Path(args.snapshot_root), args.package)
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    return 0 if res["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
