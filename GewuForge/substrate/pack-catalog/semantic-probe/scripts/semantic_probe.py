#!/usr/bin/env python3
# gewu-budget: heavy
"""Stateless cross-WorkPod neuro-symbolic slice grounding verifier, CSP root-cause locator, 3-line isolated micro-probe packer & anti-dilution planner."""
from __future__ import annotations

import argparse, json, re, sys, unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
for _d in (_HERE, _HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path:
        sys.path.insert(0, str(_d))
import tool_sdk

COLD_STS = {"superseded", "offline", "retired", "declined"}
NORM_RE = re.compile(r"[\s\u3000`*_>#\-\[\]()（）【】「」『』“”\"'‘’、，。；：！？,.;:!?]+")
SLICE_REF_RE = re.compile(r"\b([A-Z]{2,6}-[0-9a-fA-F]{4,12})#(S\d{4})\b|\[\[([A-Z]{2,6}-[0-9a-fA-F]{4,12})-(S\d{4})(?:[#|][^\]]*)?\]\]")


def _norm(text: str) -> str:
    return NORM_RE.sub("", unicodedata.normalize("NFKC", str(text or ""))).lower()


def _quote_matches(slice_text: str, quote: str) -> bool:
    ns, nq = _norm(slice_text), _norm(quote)
    if not nq:
        return False
    if nq in ns:
        return True
    if len(nq) >= 16:
        m = SequenceMatcher(None, ns, nq, autojunk=False).find_longest_match(0, len(ns), 0, len(nq))
        return (m.size / len(nq)) >= 0.92
    return False


def _load_all_slices(scope_root: Path, system_dir: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    cand_roots = [scope_root / system_dir / "slices", scope_root / "G03-slices", scope_root / "21-slices"]
    for sr in cand_roots:
        if not sr.is_dir() or sr.is_symlink():
            continue
        for idx_f in sorted(sr.glob("*/index.json")):
            if idx_f.is_symlink():
                continue
            try:
                obj = json.loads(idx_f.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            src_id = str(obj.get("source_id") or idx_f.parent.name).strip()
            for sl in obj.get("slices") or []:
                raw_sid = str(sl.get("id") or sl.get("slice_id") or "").lstrip("#")
                sid = raw_sid[len(src_id) + 1 :] if raw_sid.startswith(f"{src_id}-") else raw_sid.split("#")[-1]
                txt = str(sl.get("text") or "")
                if not txt and sl.get("file") and (idx_f.parent / str(sl["file"])).is_file():
                    txt = (idx_f.parent / str(sl["file"])).read_text("utf-8", errors="replace")
                if sid:
                    out[f"{src_id}#{sid}"] = txt
    return out


def _parse_card_fm(md_path: Path) -> Optional[Tuple[Dict[str, Any], str]]:
    raw = md_path.read_text("utf-8", errors="replace").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return None
    end = raw.find("\n---\n", 4)
    meta: Dict[str, Any] = {}
    cur_k = ""
    for ln in raw[4:end].splitlines():
        st = ln.strip()
        if not st or st.startswith("#"):
            continue
        if cur_k and ln.startswith("  - "):
            meta.setdefault(cur_k, []).append(st[2:].strip().strip("\"'"))
            continue
        cur_k = ""
        if ":" in st:
            k, v = (x.strip() for x in st.split(":", 1))
            if not v:
                meta[k], cur_k = [], k
            elif v.startswith("[") and v.endswith("]"):
                meta[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")]
            else:
                meta[k] = v.strip("\"'")
    if not meta.get("id") or str(meta.get("status") or "") in COLD_STS:
        return None
    body = raw[end + 5 :].split("<!-- gewu:auto:start -->", 1)[0]
    return meta, body


def _extract_refs(meta: Dict[str, Any], body: str) -> List[str]:
    refs: List[str] = []
    for k in ("source_citations", "upstream_ids", "constraint_ids"):
        vals = meta.get(k) or []
        for raw_v in vals if isinstance(vals, list) else [vals]:
            tok = str(raw_v).split(":", 1)[0].strip()
            if "#" in tok:
                refs.append(tok)
    for m in SLICE_REF_RE.finditer(body):
        a, b = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        refs.append(f"{a}#{b}")
    return list(dict.fromkeys(refs))


def run_verify_grounding(scope_root: Path, system_dir: str, cards_dirs: List[str]) -> Dict[str, Any]:
    slices = _load_all_slices(scope_root, system_dir)
    cards: Dict[str, Tuple[Dict[str, Any], str]] = {}
    for cd in cards_dirs:
        d = scope_root / cd
        if d.is_dir() and not d.is_symlink():
            for fp in sorted(d.glob("*.md")):
                parsed = _parse_card_fm(fp)
                if parsed:
                    cards[str(parsed[0]["id"])] = parsed
    raw_errs: Dict[str, List[str]] = {}
    up_adj: Dict[str, List[str]] = {cid: [] for cid in cards}
    color: Dict[str, int] = {cid: 0 for cid in cards}
    for cid, (meta, body) in cards.items():
        ups = meta.get("upstream_ids") or []
        for u in ups if isinstance(ups, list) else [ups]:
            uid = str(u).split("#", 1)[0].strip()
            if uid in cards:
                up_adj[cid].append(uid)
        kind = str(meta.get("epistemic_kind") or meta.get("epistemic_type") or "").upper()
        quote = str(meta.get("exact_quote") or "").strip()
        refs = _extract_refs(meta, body)
        if kind in ("FACT", "OBJ") or quote:
            if not refs:
                raw_errs.setdefault(cid, []).append(f"{cid}: E_MISSING_SLICE_REF 缺少精确到 #Sxxxx 的语义切片锚点")
            else:
                bad_refs = [r for r in refs if r not in slices]
                if bad_refs:
                    raw_errs.setdefault(cid, []).append(f"{cid}: E_MISSING_SLICE 未找到切片 {bad_refs[0]}")
                elif quote and not any(_quote_matches(slices[r], quote) for r in refs):
                    raw_errs.setdefault(cid, []).append(f"{cid}: E_QUOTE_MISMATCH 切片 {refs[0]} 未匹配到 exact_quote 归一化子串 (>=92%)")

    path_stk, cyc_nodes = [], set()
    def _dfs(u: str) -> None:
        color[u] = 1
        path_stk.append(u)
        for p in up_adj[u]:
            if color[p] == 1:
                cyc_nodes.update(path_stk[path_stk.index(p) :])
            elif color[p] == 0:
                _dfs(p)
        path_stk.pop()
        color[u] = 2

    for cid in sorted(cards):
        if color[cid] == 0:
            _dfs(cid)
    for cid in sorted(cyc_nodes):
        raw_errs.setdefault(cid, []).append(f"{cid}: E_DAG_CYCLE 检测到循环依赖环路")
    dirty = set(raw_errs.keys())

    def _has_dirty_anc(st: str) -> bool:
        seen, stk = set(), list(up_adj.get(st, []))
        while stk:
            cur = stk.pop()
            if cur in seen:
                continue
            if cur in dirty and cur != st:
                return True
            seen.add(cur)
            stk.extend(up_adj.get(cur, []))
        return False

    frontier = [c for c in sorted(dirty) if not _has_dirty_anc(c)] or sorted(dirty)
    failures = [msg for c in frontier for msg in raw_errs[c]]
    return {"passed": not failures, "checked_cards": len(cards), "total_slices": len(slices), "blame_ids": frontier, "failures": failures}


def _window_around(slice_txt: str, hint: str, win: int) -> str:
    lines, key = slice_txt.splitlines(), _norm(hint)[:12]
    for span in ((1, 2, 3) if key else ()):
        for i in range(max(0, len(lines) - span + 1)):
            if key in _norm("".join(lines[i : i + span])):
                return "\n".join(lines[max(0, i - win) : min(len(lines), i + span + win)])
    return "\n".join(lines[: 2 * win + 1])


def _extract_dec_summary(df: Path) -> str:
    parsed = _parse_card_fm(df)
    if parsed:
        meta, body = parsed
        ttl = str(meta.get("title") or meta.get("answer") or "").strip() or next((ln.lstrip("# ").strip() for ln in body.splitlines() if ln.strip()), "")
        return f"{meta.get('id', df.stem)}: {ttl}"[:160]
    return next((ln.strip()[:120] for ln in df.read_text("utf-8", errors="replace").splitlines() if ln.strip() and ln.strip() != "---"), df.stem)


def _load_disk_card_meta(scope_root: Path) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for cd in ("C03-claims", "C04-ir", "G04-atoms", "G05-atoms", "G07-requirement"):
        for fp in (sorted((scope_root / cd).glob("*.md")) if (scope_root / cd).is_dir() and not (scope_root / cd).is_symlink() else ()):
            if parsed := _parse_card_fm(fp):
                out[str(parsed[0]["id"])] = parsed[0]
    return out


def _parent_premises(ups: List[Any], cmap: Dict[str, Dict[str, Any]], disk_meta: Dict[str, Dict[str, Any]]) -> List[Dict[str, str]]:
    return [
        {"id": str(pid), "assertion": str(((cmap.get(str(pid)) or {}).get("meta") or disk_meta.get(str(pid)) or {}).get("assertion") or (cmap.get(str(pid)) or {}).get("title") or "")}
        for pid in ups
        if str(pid) in cmap or str(pid) in disk_meta
    ]


def run_pack_probes(scope_root: Path, system_dir: str, wb_dir: Path, rp_obj: Dict[str, Any], axiom: str, win: int) -> Dict[str, Any]:
    rp = rp_obj.get("data") if isinstance(rp_obj.get("data"), dict) and "cards" in rp_obj["data"] else rp_obj
    slices, disk_meta = _load_all_slices(scope_root, system_dir), _load_disk_card_meta(scope_root)
    dec_dir = scope_root / system_dir / "decisions"
    decisions = [_extract_dec_summary(df) for df in (sorted(dec_dir.glob("DEC-*.md"))[:20] if dec_dir.is_dir() and not dec_dir.is_symlink() else ())]
    cmap = {str(c["id"]): c for c in (rp.get("cards") or []) if isinstance(c, dict) and c.get("id")}
    shards = rp.get("shards") or [{"shard_index": 1, "card_ids": rp.get("uncarried_card_ids") or list(cmap.keys()), "payload_template": (rp.get("review_contract") or {}).get("payload_template") or {}}]
    written: List[str] = []
    for sh in shards:
        items = []
        for cid in sh.get("card_ids") or []:
            if not (card := cmap.get(cid)):
                continue
            meta = {**(disk_meta.get(cid) or {}), **(card.get("meta") or {})}
            body, otype = str(card.get("body") or ""), str(card.get("object_type") or meta.get("object_type") or "")
            kind = str(meta.get("epistemic_kind") or meta.get("epistemic_type") or otype or "").upper()
            assertion = str(meta.get("assertion") or meta.get("core_thesis") or meta.get("title") or (body.splitlines()[0] if body.strip() else ""))
            ups = list(card.get("upstream_ids") or meta.get("upstream_ids") or [])
            refs = _extract_refs({**meta, "upstream_ids": ups}, body)
            if otype == "ir_graph":
                items.append({"card_id": cid, "probe_mode": "IR_SKELETON_CONSISTENCY", "core_thesis": assertion, "linked_claims": _parent_premises(ups, cmap, disk_meta), "assumption_summary": str(meta.get("assumption_summary") or ""), "body_excerpt": body[:1200]})
            elif kind in ("DEDUCTION", "COUNTER", "SYN"):
                items.append({"card_id": cid, "probe_mode": "DEDUCTION_MISSING_PREMISE_HUNT", "direct_premises": _parent_premises(ups, cmap, disk_meta), "target_assertion": assertion})
            elif kind in ("ASSUMPTION", "HYP", "PREMISE", "AXIOM"):
                items.append({"card_id": cid, "probe_mode": "ASSUMPTION_CLARITY", "target_assertion": assertion, "convention_tagged": ("[惯例默认" in body or "[推断" in body)})
            else:
                ref = refs[0] if refs else ""
                quote = str(meta.get("exact_quote") or assertion)
                win_txt = _window_around(slices.get(ref, ""), quote, win) if ref in slices else ""
                items.append({"card_id": cid, "probe_mode": "FACT_OR_HARD_RULE_GROUNDING", "slice_ref": ref, "adjacent_source_window": win_txt, "exact_quote": str(meta.get("exact_quote") or ""), "target_assertion": assertion, "convention_tagged": ("[惯例默认" in body or "[推断" in body), "archived_decisions": decisions})
        fname = f"probe-shard-{sh.get('shard_index', 1)}.json"
        payload = json.dumps({"domain_axiom_header": axiom[:160], "isolation_rule": "各条目物理隔离，仅凭相邻 3 行原文窗口、直接父卡、已归档 DEC 决策或显式 [惯例默认] 标记裁决，严禁脑补未声明硬约束", "pack_digest": rp.get("pack_digest", ""), "shard_index": sh.get("shard_index", 1), "items": items, "submit_template": sh.get("payload_template") or {}}, ensure_ascii=False, indent=2) + "\n"
        tool_sdk.atomic_write_sandbox(scope_root, wb_dir / fname, payload, system_dir=system_dir)
        written.append(fname)
    return {"pack_digest": rp.get("pack_digest", ""), "shard_files": written, "shard_count": len(written)}


def run_mine_plan(scope_root: Path, system_dir: str, threshold: int, batch_size: int) -> Dict[str, Any]:
    slices = sorted(_load_all_slices(scope_root, system_dir).keys())
    cnt = len(slices)
    if cnt <= threshold:
        mode, advice = "direct_read", "切片规模较小，可按维度点读相关切片直接建图"
    elif cnt <= 150:
        mode, advice = "toc_targeted_read", "超过单次顺读阈值：请先调用 slice_query.py project-toc --compact 查看章节摘要，严禁全量盲读切片"
    else:
        mode, advice = "map_reduce_mining", "超大规模语料：禁止主模型直读原文，请按 batches 分派只读采矿子智能体并发提取候选事实，主模型仅汇总建图"
    batches = [slices[i : i + batch_size] for i in range(0, cnt, max(1, batch_size))]
    return {"total_slices": cnt, "threshold": threshold, "strategy": mode, "advice": advice, "batch_count": len(batches), "batches": batches[:25]}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Cross-WorkPod neuro-symbolic grounding verifier, 3-line isolated micro-probe packer & anti-dilution planner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cn, fls in (
        ("verify-grounding", [("--domain-dir", dict(required=True)), ("--scope", dict(default="")), ("--cards-dir", dict(default="C03-claims,G04-atoms,G05-atoms,G07-requirement"))]),
        ("pack-probes", [("--domain-dir", dict(required=True)), ("--scope", dict(default="")), ("--workbench", dict(required=True)), ("--review-pack-file", dict(required=True)), ("--axiom-header", dict(default="严守可逆体验明牌直通与不可逆硬约束零无据脑补红线。")), ("--window", dict(type=int, default=3))]),
        ("mine-plan", [("--domain-dir", dict(required=True)), ("--scope", dict(default="")), ("--threshold", dict(type=int, default=30)), ("--batch-size", dict(type=int, default=12))]),
    ):
        sp = sub.add_parser(cn)
        for fl, kw in fls:
            sp.add_argument(fl, **kw)
    args = ap.parse_args(argv)
    sr, ddir, sc_id = None, Path(args.domain_dir).resolve(), ""
    try:
        sr, sc_id, _al, sdir, _edir = tool_sdk.resolve_scope_root(ddir, args.scope)
        if args.cmd == "verify-grounding":
            cdirs = [x.strip() for x in args.cards_dir.split(",") if x.strip()]
            data = run_verify_grounding(sr, sdir, cdirs)
        elif args.cmd == "pack-probes":
            wb_d = tool_sdk.resolve_workbench_dir(sr, args.workbench, sdir)
            rp_p = Path(args.review_pack_file) if Path(args.review_pack_file).is_file() else tool_sdk.within_fence(sr, sr / args.review_pack_file)
            data = run_pack_probes(sr, sdir, wb_d, json.loads(rp_p.read_text("utf-8")), args.axiom_header, max(1, args.window))
        else:
            data = run_mine_plan(sr, sdir, args.threshold, args.batch_size)
        sys.stdout.write(json.dumps({"ok": True, "pack": "semantic-probe", "action": args.cmd, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"ok": False, "pack": "semantic-probe", "error": tool_sdk.redact_paths(str(exc), scope_root=sr, domain_id=ddir.name, scope_id=sc_id)}, ensure_ascii=False, indent=2) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
