#!/usr/bin/env python3
# gewu-budget: heavy
"""Pure read-only two-tier graph search CLI: search | get | grep | brief | unlinked (zero disk writes, ro-safe)."""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional

for _d in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3] / "tool-catalog", Path(__file__).resolve().parents[3] / "tools"):
    if ((_d / "tool_sdk.py").is_file() or (_d / "graph_engine.py").is_file()) and str(_d) not in sys.path:
        sys.path.insert(0, str(_d))
import tool_sdk
from graph_engine import COLD_STS, FENCE_RE, build_terms, expand_terms, extract_passage, graph_details, resolve_link, run_bm25_and_graph, scan_corpus
from moc_weave import discover_unlinked_clusters, weave_moc

_HDR_RE, _REDOS_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$"), re.compile(r"\([^)]*[+*][^)]*\)[+*?{]")


def _extract_outline(body: str) -> List[Dict[str, Any]]:
    lns, hdrs, fence = body.splitlines(), [], None
    for idx, ln in enumerate(lns, 1):
        if mf := FENCE_RE.match(ln.lstrip("> ").strip()):
            mk, tail = mf.group(1), mf.group(2).strip()
            fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence)
            continue
        if fence is None and (hm := _HDR_RE.match(ln)):
            hdrs.append({"level": len(hm.group(1)), "heading": hm.group(2).strip(), "start_line": idx})
    for i, h in enumerate(hdrs):
        h["end_line"] = max(h["start_line"], next((x["start_line"] - 1 for x in hdrs[i + 1 :] if x["level"] <= h["level"]), len(lns)))
    return hdrs


def _is_acc(d: Dict[str, Any], inc_attic: bool, inc_wb: bool, inc_src: bool = False, inc_art: bool = False) -> bool:
    return not ((d["zone"] == "library" and not inc_src) or (d["zone"] == "artifacts" and not inc_art) or (d["zone"] == "workbench" and not inc_wb) or ((d["zone"] == "attic" or d["status"] in COLD_STS) and not inc_attic) or d["private"])


def _cmd_search(sroot: Path, sdir: str, a: argparse.Namespace) -> Dict[str, Any]:
    if not (terms := build_terms(a.query, a.terms)):
        raise ValueError("search 须提供非空 --query 或 --terms")
    eff_mode = "deep" if (a.deep or a.mode == "deep") else ("locate" if a.mode == "locate" else "default")
    skipped: List[Dict[str, str]] = []
    docs, resolver = scan_corpus(sroot, sdir, include_workbench=bool(a.include_workbench), topic_filter=a.topic, skipped_out=skipped)
    acc_fn = lambda d: _is_acc(d, bool(a.include_attic), bool(a.include_workbench), bool(a.include_source or a.zone == "library" or a.doc_type == "source"), bool(a.include_artifacts or a.zone == "artifacts" or a.doc_type == "artifact"))
    scoped = {r: d for r, d in docs.items() if acc_fn(d) and (not a.topic or d["topic"] == a.topic) and (not a.zone or d["zone"] == a.zone.lower()) and (not a.doc_type or d["doc_type"].lower() == a.doc_type.lower())}
    ext_terms = [] if a.no_expand else expand_terms(terms, docs)
    if not scoped:
        return {"mode": eff_mode, "tier": 2 if eff_mode == "deep" else 1, "qa_gate": "[QA_GATE: ZERO_HITS]", "terms": terms, **({"expanded_terms": ext_terms} if ext_terms else {}), "count": 0, "hits": [], **({"unreadable_skipped": skipped} if skipped else {})}
    fused, snorm, in_links = run_bm25_and_graph(docs, resolver, acc_fn, scoped, terms, boost=a.boost, alpha=0.15, beta=0.08, extra_terms=ext_terms)
    if not fused:
        return {"mode": eff_mode, "tier": 2 if eff_mode == "deep" else 1, "qa_gate": "[QA_GATE: ZERO_HITS]", "terms": terms, **({"expanded_terms": ext_terms} if ext_terms else {}), "count": 0, "hits": [], **({"unreadable_skipped": skipped} if skipped else {})}
    eff_hops, hits = (a.hops if a.hops >= 0 else (3 if eff_mode == "deep" else 0)), []
    for ts, bs, rel in fused:
        d = docs[rel]
        base: Dict[str, Any] = {"id": d["id"], "doc_type": d["doc_type"], "zone": d["zone"], "topic": d["topic"], "status": d["status"], "vault_rel": rel, "title": d["title"], "summary": d["summary"], "tags": d["tags"], "score": snorm[rel], "score_raw": round(ts, 4), "bm25_score": round(bs, 4)}
        if a.verbose:
            base["stem"] = d["stem"]
        if eff_mode != "locate":
            eff_cap = a.passage_max_chars if a.passage_max_chars > 0 else (1200 if eff_mode == "deep" else 500)
            psg, sec, tr = extract_passage(d["body"], terms + ext_terms, d["doc_type"], eff_cap)
            base.update({"passage": psg, "passage_truncated": tr, **({"section": sec} if sec else {})})
        if eff_mode == "deep" or eff_hops > 0:
            base.update(graph_details(rel, docs, resolver, in_links, acc_fn, snorm, max(2 if eff_mode == "deep" else 0, eff_hops), verbose=bool(a.verbose)))
        hits.append(base)
        if len(hits) >= max(1, a.top_k):
            break
    return {"mode": eff_mode, "tier": 2 if eff_mode == "deep" else 1, "qa_gate": "[QA_GATE: DEEP_READY]" if eff_mode == "deep" else "[QA_GATE: DEFAULT_READY]", "terms": terms, **({"expanded_terms": ext_terms} if ext_terms else {}), "count": len(hits), "hits": hits, **({"unreadable_skipped": skipped} if skipped else {})}


def _cmd_get(sroot: Path, sdir: str, a: argparse.Namespace) -> Dict[str, Any]:
    skipped: List[Dict[str, str]] = []
    inc_wb = any(w in a.ids for w in ("M02-workbench", "50-workbench", "60-workbench", "K02-workbench"))
    docs, resolver = scan_corpus(sroot, sdir, include_workbench=inc_wb, skipped_out=skipped)
    items, miss = [], []
    for tok in [x.strip() for x in a.ids.split(",") if x.strip()]:
        if not (rel := docs.get(tok, {}).get("rel") or resolve_link(resolver, tok)) or rel not in docs:
            miss.append(tok)
            continue
        d = docs[rel]
        lns, out_l = d["body"].splitlines(), _extract_outline(d["body"])
        ent: Dict[str, Any] = {"id": d["id"], "stem": d["stem"], "vault_rel": rel, "title": d["title"], "summary": d["summary"], "doc_type": d["doc_type"], "topic": d["topic"], "zone": d["zone"], "status": d["status"], "total_lines": len(lns)}
        if a.outline:
            ent["outline"] = out_l
        elif a.section:
            if not (hs := next((h for h in out_l if h["heading"] == a.section.strip().lstrip("#").strip() or a.section.strip() in h["heading"]), None)):
                raise ValueError(f"卡片 {d['id']} 未找到章节 '{a.section}'")
            ent.update({"section": hs["heading"], "start_line": hs["start_line"], "end_line": hs["end_line"], "content": "\n".join(lns[hs["start_line"] - 1 : hs["end_line"]])})
        else:
            s_i, e_i = max(1, a.start_line or 1), min(len(lns), a.end_line or len(lns))
            ent.update({"start_line": s_i, "end_line": e_i, "content": "\n".join(lns[s_i - 1 : e_i])})
        items.append(ent)
    return {"count": len(items), "items": items, "missing": miss, **({"unreadable_skipped": skipped} if skipped else {})}


def _cmd_grep(sroot: Path, sdir: str, a: argparse.Namespace) -> Dict[str, Any]:
    if a.regex and _REDOS_RE.search(a.pattern):
        raise ValueError("拒绝存在回溯风险的嵌套量词正则表达式")
    skipped: List[Dict[str, str]] = []
    pat = re.compile(a.pattern, re.I) if a.regex else None
    docs, _ = scan_corpus(sroot, sdir, include_workbench=bool(a.include_workbench), topic_filter=a.topic, skipped_out=skipped)
    hits = []
    for d in docs.values():
        if not _is_acc(d, bool(a.include_attic), bool(a.include_workbench), bool(a.include_source), bool(a.include_artifacts)) or (a.topic and d["topic"] != a.topic):
            continue
        out_l, blns = _extract_outline(d["body"]), d["body"].splitlines()
        for lno, ln in enumerate(blns, 1):
            if pat.search(ln) if pat else (a.pattern.lower() in ln.lower()):
                sec = next((h for h in reversed(out_l) if h["start_line"] <= lno <= h["end_line"]), None)
                hits.append({"id": d["id"], "title": d["title"], "doc_type": d["doc_type"], "topic": d["topic"], "line": lno, "snippet": ln.strip()[:220], "section": sec["heading"] if sec else ""})
                if len(hits) >= a.top_k:
                    break
        if len(hits) >= a.top_k:
            break
    return {"count": len(hits), "ids": list(dict.fromkeys(h["id"] for h in hits)), "hits": hits, **({"unreadable_skipped": skipped} if skipped else {})}


def _cmd_unlinked(sroot: Path, sdir: str, topic: str, min_sz: int, include_mapped: bool) -> Dict[str, Any]:
    skipped: List[Dict[str, str]] = []
    docs, resolver = scan_corpus(sroot, sdir, include_workbench=False, topic_filter=topic, skipped_out=skipped)
    res = discover_unlinked_clusters(docs, resolver, topic=topic, min_cluster=min_sz, include_mapped=include_mapped)
    if skipped:
        res["unreadable_skipped"] = skipped
    return res


def _cmd_moc_weave(sroot: Path, sdir: str, a: argparse.Namespace) -> Dict[str, Any]:
    skipped: List[Dict[str, str]] = []
    docs, resolver = scan_corpus(sroot, sdir, include_workbench=False, topic_filter=a.topic, skipped_out=skipped)
    res = weave_moc(docs, resolver, title=a.title, moc_id=a.moc_id, topic=a.topic, tags_arg=a.tag, match_all_tags=bool(a.match_all_tags), keyword=a.keyword, ids_arg=a.ids, include_aux=bool(a.include_aux), fold=not bool(a.no_fold), dry_run=bool(a.dry_run))
    if skipped:
        res["unreadable_skipped"] = skipped
    return res


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Pure read-only graph search (BM25 + authority + multi-hop + grep + unlinked clusters + moc-weave)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    specs = {
        "search": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--topic", "--project"), dict(dest="topic", default="")), (("--query",), dict(default="")), (("--terms",), dict(default="")), (("--mode",), dict(choices=["default", "deep", "locate"], default="default")), (("--deep",), dict(action="store_true")), (("--hops",), dict(type=int, default=-1)), (("--boost",), dict(choices=["hybrid", "text"], default="hybrid")), (("--top-k", "--limit"), dict(dest="top_k", type=int, default=10)), (("--zone",), dict(default="")), (("--doc-type",), dict(default="")), (("--include-source",), dict(action="store_true")), (("--include-artifacts",), dict(action="store_true")), (("--include-attic",), dict(action="store_true")), (("--include-workbench",), dict(action="store_true")), (("--passage-max-chars",), dict(type=int, default=0)), (("--verbose",), dict(action="store_true")), (("--no-expand",), dict(action="store_true"))],
        "get": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--ids",), dict(required=True)), (("--outline",), dict(action="store_true")), (("--section",), dict(default="")), (("--start-line",), dict(type=int, default=0)), (("--end-line",), dict(type=int, default=0))],
        "grep": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--topic", "--project"), dict(dest="topic", default="")), (("--pattern",), dict(required=True)), (("--regex",), dict(action="store_true")), (("--include-source",), dict(action="store_true")), (("--include-artifacts",), dict(action="store_true")), (("--include-attic",), dict(action="store_true")), (("--include-workbench",), dict(action="store_true")), (("--top-k", "--limit"), dict(dest="top_k", type=int, default=25))],
        "brief": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--topic", "--project"), dict(dest="topic", default="")), (("--list-workbench",), dict(action="store_true")), (("--verbose",), dict(action="store_true"))],
        "unlinked": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--topic", "--project"), dict(dest="topic", default="")), (("--min-cluster",), dict(type=int, default=3)), (("--re-roam",), dict(action="store_true"))],
        "moc-weave": [(("--domain-dir",), dict(required=True)), (("--scope",), dict(default="default")), (("--title",), dict(default="")), (("--moc-id",), dict(default="")), (("--topic", "--project"), dict(dest="topic", default="")), (("--tag",), dict(default="")), (("--match-all-tags",), dict(action="store_true")), (("--keyword", "--prism"), dict(dest="keyword", default="")), (("--ids",), dict(default="")), (("--include-aux",), dict(action="store_true")), (("--no-fold",), dict(action="store_true")), (("--dry-run",), dict(action="store_true"))],
    }
    for cn, fls in specs.items():
        sp = sub.add_parser(cn)
        for flags, kw in fls:
            sp.add_argument(*flags, **kw)
    a = ap.parse_args(argv)
    dom = Path(a.domain_dir).resolve()
    try:
        sroot, _, _, sdir, _ = tool_sdk.resolve_scope_root(dom, a.scope)
        if a.cmd == "search":
            data: Any = _cmd_search(sroot, sdir, a)
        elif a.cmd == "get":
            data = _cmd_get(sroot, sdir, a)
        elif a.cmd == "grep":
            data = _cmd_grep(sroot, sdir, a)
        elif a.cmd == "unlinked":
            data = _cmd_unlinked(sroot, sdir, a.topic, a.min_cluster, bool(a.re_roam))
        elif a.cmd == "moc-weave":
            data = _cmd_moc_weave(sroot, sdir, a)
        else:
            skipped: List[Dict[str, str]] = []
            docs, resolver = scan_corpus(sroot, sdir, include_workbench=bool(a.list_workbench), topic_filter=a.topic, skipped_out=skipped)
            scoped = [d for d in docs.values() if (not a.topic or d["topic"] == a.topic)]
            by_z: Dict[str, int] = {}
            by_t: Dict[str, Dict[str, int]] = {}
            for d in scoped:
                by_z[d["zone"]] = by_z.get(d["zone"], 0) + 1
                if not a.topic:
                    by_t.setdefault(d["topic"], {})[d["zone"]] = by_t.get(d["topic"], {}).get(d["zone"], 0) + 1
            wb_list = [{"vault_rel": d["rel"], "title": d["title"], "topic": d["topic"], "lines": len(d["raw"].splitlines()), "chars": len(d["raw"])} for d in sorted(scoped, key=lambda x: x["rel"]) if d["zone"] == "workbench"] if a.list_workbench else None
            all_topics = {d["topic"] for d in docs.values()}
            for pbase in ("50-projects", "60-projects"):
                pd = sroot / pbase
                try:
                    if pd.is_dir() and not pd.is_symlink():
                        all_topics.update(c.name for c in pd.iterdir() if c.is_dir() and not c.is_symlink() and not c.name.startswith("."))
                except OSError:
                    pass
            open_gaps = []
            for d in sorted(scoped, key=lambda x: x["id"]):
                if d["zone"] != "moc" or d["status"] in COLD_STS:
                    continue
                gn = (d.get("meta") or {}).get("gap_notes")
                if isinstance(gn, list):
                    gn_s = "; ".join(str(x).strip() for x in gn if str(x).strip())
                else:
                    gn_s = str(gn or "").strip()
                if gn_s:
                    open_gaps.append({"id": d["id"], "title": d["title"], "topic": d["topic"], "gap_notes": gn_s})
            ul_raw = discover_unlinked_clusters(docs, resolver, topic=a.topic, min_cluster=3, include_mapped=False)
            ul_out: Any = ul_raw if a.verbose else {"topic": ul_raw.get("topic"), "candidate_atomic_count": ul_raw.get("candidate_atomic_count", 0), "cluster_count": ul_raw.get("cluster_count", 0), "proto_cluster_count": ul_raw.get("proto_cluster_count", 0), "clusters": [{k: c[k] for k in ("suggested_title", "topic", "size", "hub_id", "hub_title", "epistemic_breakdown") if k in c} for c in (ul_raw.get("clusters") or [])], "hint": "传 --verbose 或改调 unlinked 子命令可查看完整孤岛卡片明细"}
            data = {"topic": a.topic or "*", "topics": sorted(all_topics), "counts_by_zone": by_z, **({"counts_by_topic": {k: by_t[k] for k in sorted(by_t)}} if by_t else {}), **({"open_gaps": open_gaps} if open_gaps else {}), **({"workbench_files": wb_list} if wb_list is not None else {}), "unlinked_summary": ul_out, **({"unreadable_skipped": skipped} if skipped else {})}
        sys.stdout.write(json.dumps({"ok": True, "pack": "graph-search", "action": a.cmd, "data": data}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "pack": "graph-search", "error": tool_sdk.redact_paths(str(exc))}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
