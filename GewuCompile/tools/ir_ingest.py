#!/usr/bin/env python3
# gewu-budget: heavy
"""无状态工作台工具：1) ingest-ir 思考剥离 + Lite-SAP 防强转生成 put --batch 事务单；2) pack-probes 组装物理剥离分片探针载荷。"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path

THINK_RE = re.compile(r"<thinking>.*?</thinking>", re.DOTALL | re.IGNORECASE)
FENCE_RE = re.compile(r"^```(?:json|ts|typescript)?\s*|\s*```$", re.MULTILINE)
TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
NORM_RE = re.compile(r"[\s\u3000`*_>#\-\[\]()（）【】「」『』“”\"'‘’、，。；：！？,.;:!?]+")
KIND_ALIASES = {
    "FACT": "FACT", "事实": "FACT", "事实卡": "FACT",
    "ASSUMPTION": "ASSUMPTION", "假设": "ASSUMPTION", "假设卡": "ASSUMPTION",
    "AXIOM": "AXIOM", "公理": "AXIOM", "PREMISE": "PREMISE", "设定": "PREMISE",
    "DEDUCTION": "DEDUCTION", "推演": "DEDUCTION", "推演卡": "DEDUCTION",
    "COUNTER": "COUNTER", "反方": "COUNTER", "反方卡": "COUNTER",
}


def lite_sap_parse(raw: str) -> dict:
    body = THINK_RE.sub("", raw)
    if "</thinking>" in body:
        body = body.split("</thinking>", 1)[1]
    body = FENCE_RE.sub("", body.strip())
    start, end = body.find("{"), body.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("E_IR_PARSE: 未定位到合法 JSON 对象边界")
    cleaned = TRAILING_COMMA_RE.sub(r"\1", body[start : end + 1])
    obj = json.loads(cleaned)
    if not isinstance(obj, dict):
        raise ValueError("E_IR_PARSE: 顶层结构必须为 JSON 对象")
    return obj


def build_put_batch(ir_data: dict, expected_job_id: str, evidence_mode: str) -> list[dict]:
    got_job = str(ir_data.get("job_id") or "").strip()
    if expected_job_id and got_job != expected_job_id:
        raise ValueError(f"E_IR_JOB_MISMATCH: 输出 job_id={got_job!r} 与目标作业契约 {expected_job_id!r} 不一致，拒绝强转入库")
    claims = ir_data.get("claims")
    if not isinstance(claims, list) or not claims:
        raise ValueError("E_IR_EMPTY_CLAIMS: claims 列表为空或缺失")

    batch: list[dict] = []
    for idx, item in enumerate(claims):
        if not isinstance(item, dict):
            raise ValueError(f"E_IR_ITEM_TYPE: claims[{idx}] 必须为字典")
        raw_id = str(item.get("id") or "").strip()
        raw_kind = str(item.get("kind") or "").strip().upper()
        facet = str(item.get("facet") or "").strip()
        assertion = str(item.get("assertion") or "").strip()
        if not raw_id or raw_kind not in KIND_ALIASES or not facet or not assertion:
            raise ValueError(f"E_IR_ANTI_COERCION: claims[{idx}] 缺少必填语义字段 (id/kind/facet/assertion)，禁止默认值蒙混")

        kind = KIND_ALIASES[raw_kind]
        alias = raw_id if raw_id.startswith("$") else f"${raw_id}"
        raw_ups = item.get("upstream_ids") or []
        if isinstance(raw_ups, str):
            raw_ups = [x.strip() for x in raw_ups.split(",") if x.strip()]
        ups = [u if u.startswith(("CLM-", "$")) else f"${u}" for u in raw_ups if str(u).strip()]

        slice_ref = str(item.get("slice_ref") or "").strip()
        quote = str(item.get("exact_quote") or "").strip()
        if kind == "FACT" and (not slice_ref or "#" not in slice_ref or not quote):
            raise ValueError(f"E_IR_FACT_UNGROUNDED: FACT 节点 {raw_id} 必须同时具备 SRC-xxxx#Sxxxx 切片锚点与 exact_quote")

        wl_lines = [f"- **上游前提**：[[{u}|前置论断节点]]" for u in ups]
        if slice_ref:
            wl_lines.append(f"- **证据切片**：[[{slice_ref.replace('#', '-')}|原文语义切片]]")
            wl_lines.append(f"- **原文摘录**：> {quote}")

        batch.append({
            "alias": alias,
            "type": "claim",
            "set": {
                "title": f"{kind}-{facet}-{assertion[:20]}",
                "job_id": got_job or expected_job_id,
                "epistemic_kind": kind,
                "facet": facet,
                "assertion": assertion,
                "evidence_mode": evidence_mode,
                "upstream_ids": ups,
                "source_citations": [slice_ref] if slice_ref else [],
                "exact_quote": quote,
            },
            "body": f"# {assertion}\n\n- **分析维度**：{facet}\n" + ("\n".join(wl_lines) + "\n" if wl_lines else ""),
        })
    return batch


def _norm(s: str) -> str:
    return NORM_RE.sub("", unicodedata.normalize("NFKC", s)).lower()


def _slice_window(scope_root: Path, slice_ref: str, quote: str, window: int = 3) -> str:
    if "#" not in slice_ref:
        return ""
    src_id, sl_id = slice_ref.split("#", 1)
    idx_file = scope_root / "S10-system/slices" / src_id.strip() / "index.json"
    if not idx_file.is_file():
        return ""
    idx_obj = json.loads(idx_file.read_text(encoding="utf-8"))
    key = _norm(quote)[:12]
    for sl in idx_obj.get("slices") or []:
        raw_sid = str(sl.get("id") or "").lstrip("#")
        norm_sid = raw_sid[len(src_id) + 1 :] if raw_sid.startswith(f"{src_id}-") else raw_sid.split("#")[-1]
        if norm_sid == sl_id.strip():
            lines = str(sl.get("text") or "").splitlines()
            for i, ln in enumerate(lines):
                if key and key in _norm(ln):
                    return "\n".join(lines[max(0, i - window) : min(len(lines), i + window + 1)])
            return "\n".join(lines[: 2 * window + 1])
    return ""


def build_isolated_probe_shards(scope_root: Path, review_pack: dict, axiom_header: str, out_dir: Path) -> list[str]:
    cmap = {c["id"]: c for c in (review_pack.get("cards") or [])}
    shards = review_pack.get("shards") or [{
        "shard_index": 1,
        "shard_count": 1,
        "card_ids": review_pack.get("uncarried_card_ids") or [],
        "payload_template": (review_pack.get("review_contract") or {}).get("payload_template") or {},
    }]
    written: list[str] = []
    for sh in shards:
        entries = []
        for cid in sh.get("card_ids") or []:
            card = cmap.get(cid)
            if not card or card.get("object_type") != "claim":
                continue
            meta = card.get("meta") or {}
            kind = meta.get("epistemic_kind", "")
            if kind == "FACT":
                cites = list(meta.get("source_citations") or []) + [
                    u for u in (card.get("upstream_ids") or []) if str(u).startswith("SRC-")
                ]
                ref = str(cites[0]) if cites else ""
                entries.append({
                    "card_id": cid,
                    "probe_mode": "FACT_QUOTE_ENTAILMENT",
                    "slice_ref": ref,
                    "adjacent_source_window": _slice_window(scope_root, ref, str(meta.get("exact_quote") or "")),
                    "exact_quote": meta.get("exact_quote", ""),
                    "target_assertion": meta.get("assertion", ""),
                })
            elif kind in ("DEDUCTION", "COUNTER"):
                parents = [
                    {"id": pid, "assertion": (cmap[pid].get("meta") or {}).get("assertion", "")}
                    for pid in (card.get("upstream_ids") or [])
                    if pid in cmap and cmap[pid].get("object_type") == "claim"
                ]
                entries.append({
                    "card_id": cid,
                    "probe_mode": "DEDUCTION_MISSING_PREMISE_HUNT",
                    "direct_premises": parents,
                    "target_assertion": meta.get("assertion", ""),
                })
            else:
                entries.append({"card_id": cid, "probe_mode": "ASSUMPTION_CLARITY", "target_assertion": meta.get("assertion", "")})
        out_p = out_dir / f"probe-shard-{sh['shard_index']}.json"
        out_p.write_text(json.dumps({
            "domain_axiom_header": axiom_header[:160],
            "isolation_rule": "各条目彼此物理隔离，严禁跨条目借用前提或脑补未声明背景",
            "pack_digest": review_pack.get("pack_digest", ""),
            "shard_index": sh["shard_index"],
            "items": entries,
            "submit_template": sh.get("payload_template") or {},
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(out_p.name)
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description="GewuCompile stateless IR Lite-SAP ingester & isolated probe shard packer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("ingest-ir")
    p1.add_argument("--raw-file", required=True)
    p1.add_argument("--out-batch", required=True)
    p1.add_argument("--job-id", default="")
    p1.add_argument("--evidence-mode", choices=["grounded", "pure_gen"], default="grounded")

    p2 = sub.add_parser("pack-probes")
    p2.add_argument("--scope-root", required=True)
    p2.add_argument("--review-pack-file", required=True)
    p2.add_argument("--axiom-header", required=True)
    p2.add_argument("--out-dir", required=True)

    args = ap.parse_args()
    if args.cmd == "ingest-ir":
        ir = lite_sap_parse(Path(args.raw_file).read_text(encoding="utf-8"))
        batch = build_put_batch(ir, args.job_id.strip(), args.evidence_mode)
        Path(args.out_batch).write_text(json.dumps(batch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        rp = json.loads(Path(args.review_pack_file).read_text(encoding="utf-8"))
        build_isolated_probe_shards(Path(args.scope_root), rp, args.axiom_header, Path(args.out_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
