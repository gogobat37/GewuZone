#!/usr/bin/env python3
# gewu-budget: heavy
"""无状态工作台工具：1) ingest-ir 思考剥离 + Lite-SAP 防强转生成 put --batch 事务单；2) pack-probes 组装物理剥离分片探针；3) import-research 跨域桥接 GewuResearch 成果为证据源。"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

THINK_RE = re.compile(r"<thinking>.*?</thinking>", re.DOTALL | re.IGNORECASE)
FENCE_RE = re.compile(r"^```(?:json|ts|typescript)?\s*|\s*```$", re.MULTILINE)
TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
NORM_RE = re.compile(r"[\s\u3000`*_>#\-\[\]()（）【】「」『』“”\"'‘’、，。；：！？,.;:!?]+")
HOST_REDACT_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|Volumes|private/var/folders|home|root)/[^\s\"'<>|]+|[A-Za-z]:\\[^\s\"'<>|]+")
COLD_STS = {"superseded", "offline", "retired", "declined"}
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
    obj = json.loads(TRAILING_COMMA_RE.sub(r"\1", body[start : end + 1]))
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
        ups = [str(u).strip() if str(u).strip().startswith(("CLM-", "SRC-", "JOB-", "$")) else f"${str(u).strip()}" for u in raw_ups if str(u).strip()]
        slice_ref = str(item.get("slice_ref") or "").split(":", 1)[0].strip()
        quote = str(item.get("exact_quote") or "").strip()
        if kind == "FACT" and (not slice_ref or "#" not in slice_ref or not quote):
            raise ValueError(f"E_IR_FACT_UNGROUNDED: FACT 节点 {raw_id} 必须同时具备 SRC-xxxx#Sxxxx 切片锚点与 exact_quote")
        wl_lines = [f"- **上游前提**：[[{u.replace('#', '-') if '#' in u else u}|前置论断节点]]" for u in ups]
        if slice_ref:
            wl_lines.extend([f"- **证据切片**：[[{slice_ref.replace('#', '-')}|原文语义切片]]", f"- **原文摘录**：> {quote}"])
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


def _read_md_card(fp: Path) -> tuple[dict, str] | None:
    raw = fp.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return None
    end = raw.find("\n---\n", 4)
    meta: dict = {}
    ck = ""
    for ln in raw[4:end].splitlines():
        st = ln.strip()
        if not st or st.startswith("#"):
            continue
        if ck and ln.startswith("  - "):
            meta.setdefault(ck, []).append(st[2:].strip().strip("\"'"))
            continue
        ck = ""
        if ":" in st:
            k, v = (x.strip() for x in st.split(":", 1))
            if not v:
                meta[k], ck = [], k
            elif v.startswith("[") and v.endswith("]"):
                meta[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")]
            else:
                meta[k] = v.strip("\"'")
    if not meta.get("id") or str(meta.get("status") or "") in COLD_STS:
        return None
    return meta, raw[end + 5 :].split("<!-- gewu:auto:start -->", 1)[0].strip()


def _load_disk_card_meta(scope_root: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for sub in ("C03-claims", "C04-ir"):
        d = scope_root / sub
        if d.is_dir() and not d.is_symlink():
            for fp in sorted(d.glob("*.md")):
                parsed = _read_md_card(fp)
                if parsed:
                    out[str(parsed[0]["id"])] = parsed[0]
    return out


def _slice_window(scope_root: Path, slice_ref: str, quote: str, window: int = 3) -> str:
    if "#" not in slice_ref:
        return ""
    src_id, sl_id = slice_ref.split("#", 1)
    idx_file = scope_root / "S10-system/slices" / src_id.strip() / "index.json"
    if not idx_file.is_file():
        return ""
    idx_obj = json.loads(idx_file.read_text(encoding="utf-8"))
    key, sl_target = _norm(quote)[:12], sl_id.split(":", 1)[0].strip()
    for sl in idx_obj.get("slices") or []:
        raw_sid = str(sl.get("id") or "").lstrip("#")
        norm_sid = raw_sid[len(src_id) + 1 :] if raw_sid.startswith(f"{src_id}-") else raw_sid.split("#")[-1]
        if norm_sid == sl_target:
            lines = str(sl.get("text") or "").splitlines()
            for span in ((1, 2, 3) if key else ()):
                for i in range(max(0, len(lines) - span + 1)):
                    if key in _norm("".join(lines[i : i + span])):
                        return "\n".join(lines[max(0, i - window) : min(len(lines), i + span + window)])
            return "\n".join(lines[: 2 * window + 1])
    return ""


def _parent_assertions(ups: list, cmap: dict[str, dict], disk_meta: dict[str, dict]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for raw_pid in ups:
        pid = str(raw_pid).split("#", 1)[0].strip()
        if pid.startswith("CLM-"):
            c_ent = cmap.get(pid) or {}
            m_ent = (c_ent.get("meta") or {}) or (disk_meta.get(pid) or {})
            if c_ent or m_ent:
                out.append({"id": pid, "assertion": str(m_ent.get("assertion") or c_ent.get("title") or "")})
    return out


def build_isolated_probe_shards(scope_root: Path, review_pack: dict, axiom_header: str, out_dir: Path) -> list[str]:
    rp = review_pack.get("data") if isinstance(review_pack.get("data"), dict) and "cards" in review_pack["data"] else review_pack
    disk_meta = _load_disk_card_meta(scope_root)
    cmap = {str(c["id"]): c for c in (rp.get("cards") or []) if isinstance(c, dict) and c.get("id")}
    shards = rp.get("shards") or [{"shard_index": 1, "shard_count": 1, "card_ids": rp.get("uncarried_card_ids") or [], "payload_template": (rp.get("review_contract") or {}).get("payload_template") or {}}]
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for sh in shards:
        entries = []
        for cid in sh.get("card_ids") or []:
            card = cmap.get(cid)
            if not card:
                continue
            otype = str(card.get("object_type") or "")
            meta = {**(disk_meta.get(cid) or {}), **(card.get("meta") or {})}
            ups = list(card.get("upstream_ids") or meta.get("upstream_ids") or [])
            if otype == "ir_graph":
                entries.append({"card_id": cid, "probe_mode": "IR_SKELETON_CONSISTENCY", "core_thesis": str(meta.get("core_thesis") or card.get("title") or ""), "linked_claims": _parent_assertions(ups, cmap, disk_meta), "assumption_summary": str(meta.get("assumption_summary") or ""), "body_excerpt": str(card.get("body") or "")[:1200]})
            elif otype == "claim":
                kind = str(meta.get("epistemic_kind") or "")
                if kind == "FACT":
                    cites = list(meta.get("source_citations") or []) + [u for u in ups if str(u).startswith("SRC-")]
                    ref = str(cites[0]).split(":", 1)[0].strip() if cites else ""
                    entries.append({"card_id": cid, "probe_mode": "FACT_QUOTE_ENTAILMENT", "slice_ref": ref, "adjacent_source_window": _slice_window(scope_root, ref, str(meta.get("exact_quote") or "")), "exact_quote": meta.get("exact_quote", ""), "target_assertion": meta.get("assertion", "")})
                elif kind in ("DEDUCTION", "COUNTER"):
                    entries.append({"card_id": cid, "probe_mode": "DEDUCTION_MISSING_PREMISE_HUNT", "direct_premises": _parent_assertions(ups, cmap, disk_meta), "target_assertion": meta.get("assertion", "")})
                else:
                    entries.append({"card_id": cid, "probe_mode": "ASSUMPTION_CLARITY", "target_assertion": meta.get("assertion", "")})
        out_p = out_dir / f"probe-shard-{sh['shard_index']}.json"
        out_p.write_text(json.dumps({"domain_axiom_header": axiom_header[:160], "isolation_rule": "各条目彼此物理隔离，严禁跨条目借用前提或脑补未声明背景", "pack_digest": rp.get("pack_digest", ""), "shard_index": sh["shard_index"], "items": entries, "submit_template": sh.get("payload_template") or {}}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(out_p.name)
    return written


def build_research_import_batch(res_root: Path) -> list[dict]:
    if not res_root.is_dir() or res_root.is_symlink():
        raise ValueError("E_RESEARCH_SCOPE_MISSING: 指定的 GewuResearch 作用域目录不存在或为符号链接")
    mocs, atoms = [], []
    for sub, bucket, ok_sts in (("G05-moc", mocs, {"active", "frozen"}), ("G04-atoms", atoms, {"active", "frozen"})):
        d = res_root / sub
        if d.is_dir() and not d.is_symlink():
            for fp in sorted(d.glob("*.md")):
                parsed = _read_md_card(fp)
                if parsed and str(parsed[0].get("status") or "") in ok_sts and parsed[0].get("object_type") in ("moc", "atomic"):
                    bucket.append(parsed)
    if not mocs and not atoms:
        raise ValueError("E_RESEARCH_EMPTY: 未在目标作用域找到 active/frozen 态的 MOC 或 ATM 卡片")
    clean_wl = lambda s: re.sub(r"\[\[(?:[^\]|]+)\\?\|([^\]]+)\]\]", r"\1", re.sub(r"(?<!!)\[\[([^\]|]+)\]\]", r"\1", s))
    secs = [f"# 上游深研证据包（{res_root.name}）", ""]
    for meta, body in [*mocs, *atoms]:
        cid, ttl = str(meta["id"]), str(meta.get("title") or meta["id"])
        quote = str(meta.get("exact_quote") or "").strip()
        secs.extend([f"## {cid} · {ttl}", "", *([f"> 原文摘录：{quote}", ""] if quote else []), clean_wl(body), ""])
    return [{"alias": f"$res_{res_root.name[-8:]}", "type": "source", "set": {"title": f"上游深研成果汇编-{res_root.name}", "source_kind": "upstream_research", "summary": f"自 GewuResearch/{res_root.name} 桥接导入 {len(mocs)} 张 MOC 与 {len(atoms)} 张 ATM"}, "body": "\n".join(secs).strip() + "\n"}]


def main() -> int:
    ap = argparse.ArgumentParser(description="GewuCompile stateless IR ingester, isolated probe packer & GewuResearch importer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("ingest-ir")
    for flg, req, dflt in (("--raw-file", True, None), ("--out-batch", True, None), ("--job-id", False, ""), ("--evidence-mode", False, "grounded")):
        p1.add_argument(flg, required=req, default=dflt)
    p2 = sub.add_parser("pack-probes")
    for flg in ("--scope-root", "--review-pack-file", "--axiom-header", "--out-dir"):
        p2.add_argument(flg, required=True)
    p3 = sub.add_parser("import-research")
    for flg in ("--research-scope-root", "--out-batch"):
        p3.add_argument(flg, required=True)

    args = ap.parse_args()
    try:
        if args.cmd == "ingest-ir":
            batch = build_put_batch(lite_sap_parse(Path(args.raw_file).read_text(encoding="utf-8")), args.job_id.strip(), args.evidence_mode)
            out_b = Path(args.out_batch)
            out_b.parent.mkdir(parents=True, exist_ok=True)
            out_b.write_text(json.dumps(batch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        elif args.cmd == "pack-probes":
            build_isolated_probe_shards(Path(args.scope_root), json.loads(Path(args.review_pack_file).read_text(encoding="utf-8")), args.axiom_header, Path(args.out_dir))
        else:
            batch = build_research_import_batch(Path(args.research_scope_root))
            out_r = Path(args.out_batch)
            out_r.parent.mkdir(parents=True, exist_ok=True)
            out_r.write_text(json.dumps(batch, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = HOST_REDACT_RE.sub("<redacted-path>", str(exc))
        sys.stdout.write(json.dumps({"ok": False, "tool": "ir_ingest", "error": msg}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
