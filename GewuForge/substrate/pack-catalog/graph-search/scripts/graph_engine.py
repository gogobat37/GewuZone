#!/usr/bin/env python3
"""Pure read-only BM25 + wikilink authority corpus scanner, passage extractor & 1..3-hop graph expander."""
from __future__ import annotations
import argparse, math, re, sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from corpus_scan import CODE_OR_WL_RE, COLD_STS, FENCE_RE, _zone_and_topic, parse_fm_md, scan_corpus  # noqa: F401

BM25_K1, BM25_B, BM25_WEIGHTS = 1.2, 0.75, {"title": 8.0, "aliases": 6.0, "summary": 3.0, "tags": 2.0, "body": 1.0}
ZONE_BOOST = {"moc": 1.20, "atomics": 1.15, "cards": 1.10, "slips": 1.05, "inquiry": 0.95, "figures": 0.95, "project": 0.85, "slices": 1.02, "library": 0.60, "artifacts": 0.60}
_SEP, _PHRASE, _HEADING_RE, _WL_PIPE_RE = re.compile(r"[,;\s，；、]+"), re.compile(r'"([^"]+)"'), re.compile(r"^(#{1,6})\s+(.+?)\s*$"), re.compile(r"\[\[[^\]|]+\|([^\]]+)\]\]")
_REF_SPLIT_RE, _REF_HDR_RE = re.compile(r"(?m)^#{2,3}\s*(?:参考来源与知识库索引|参考来源|溯源与参考来源|知识库关联卡片)\b"), re.compile(r"^(?:(?:\d+[.、\s]+|[一二三四五六七八九十]+[、.\s]+))?(?:参考来源与知识库索引|参考来源|溯源与参考来源|知识库关联卡片)\b")

def build_terms(query: str, terms_arg: str = "") -> List[str]:
    def _sp(raw: str) -> List[str]:
        qs: List[str] = []; rest = _PHRASE.sub(lambda m: (qs.append(m.group(1).strip()) or " ") if any(c.isalnum() for c in m.group(1)) else " ", raw)
        return qs + [t for t in (s.strip() for s in _SEP.split(rest)) if t and any(c.isalnum() for c in t)]
    if terms_arg.strip() and (ex := _sp(terms_arg)): return ex
    return _sp(query) if (_SEP.search(query) or '"' in query) else ([query.strip()] if (query.strip() and any(c.isalnum() for c in query)) else [])

def resolve_link(resolver: Dict[str, str], tok: str) -> str:
    if tok in resolver: return resolver[tok]
    m = re.match(r"^([A-Z]{2,6}-(?:[0-9]{4,}|[0-9a-f]{6,12}))\b", tok)
    return resolver.get(m.group(1), "") if (m and not re.search(r"-(?:TOC|S\d{4})$", tok)) else ""

def extract_passage(body: str, terms: List[str], doc_type: str, max_chars: int = 1200) -> Tuple[str, str, bool]:
    if not body.strip(): return "", "", False
    dt, terms_l, rm = doc_type.lower(), list(dict.fromkeys(t.lower() for t in terms if t)), _REF_SPLIT_RE.search(body)
    if dt in ("atomic", "slip"):
        eff = (body[:rm.start()].rstrip() if rm else body).strip() or body.strip(); cap = max(2000, max_chars)
        return (eff, "", False) if len(eff) <= cap else (eff[:cap].rstrip() + "…", "", True)
    secs: List[Tuple[str, str]] = []; chd, clns, fence = "", [], None
    for ln in body.splitlines():
        if mf := FENCE_RE.match(ln.lstrip("> ").strip()):
            mk, tail = mf.group(1), mf.group(2).strip(); fence = mk if fence is None else (None if mk[0] == fence[0] and len(mk) >= len(fence) and not tail else fence); clns.append(ln); continue
        if fence is None and (hm := _HEADING_RE.match(ln)):
            if clns and "\n".join(clns).strip(): secs.append((chd, "\n".join(clns).strip()))
            chd, clns = hm.group(2).strip(), [ln]; continue
        clns.append(ln)
    if clns and "\n".join(clns).strip(): secs.append((chd, "\n".join(clns).strip()))
    hd, stxt = max(secs or [("", body.strip())], key=lambda s: (1 if (any(t in s[1].lower() for t in terms_l) and not _REF_HDR_RE.match(s[0])) else 0, sum(1 for t in terms_l if t in s[1].lower()), sum(s[1].lower().count(t) for t in terms_l)))
    paras = [p.strip() for p in re.split(r"\n\s*\n", stxt) if p.strip()] or [stxt]
    ptxt = stxt if dt in ("moc", "artifact") else max(paras, key=lambda p: (sum(1 for t in terms_l if t in p.lower()), sum(p.lower().count(t) for t in terms_l)))
    cap = max(2000 if dt in ("moc", "artifact") else 200, max_chars)
    return (ptxt, hd, False) if len(ptxt) <= cap else (ptxt[:cap].rstrip() + "…", hd, True)

_BILINGUAL_SYNONYMS: Tuple[Tuple[str, ...], ...] = (
    ("语义编译器", "semantic compiler"), ("约束解码", "constrained decoding", "structured output"),
    ("双向变换", "镜头定律", "可逆回写", "补元", "bidirectional", "lens", "complement"),
    ("过程监督", "process supervision", "prm"), ("上下文压缩", "压缩摘要", "compaction", "compression"),
    ("提示缓存", "前缀缓存", "prompt caching", "prefix cache"), ("审批疲劳", "approval fatigue"),
    ("纵深防御", "共因失效", "defense in depth", "common-cause"), ("护栏", "guardrails"),
    ("沙箱", "sandbox"), ("可判定性", "decidability"), ("受控自然语言", "controlled natural language", "cnl"),
    ("知识图谱", "knowledge graph", "graphrag"), ("本体", "本体匹配", "ontology"),
    ("混合主动", "mixed-initiative"), ("静态分析", "static analysis"), ("误报", "false positive"),
    ("运行时", "runtime"), ("子代理", "subagent"), ("微内核", "microkernel", "kernel"),
    ("工具面", "action space", "tool surface"), ("脚手架", "harness", "scaffold"),
)
_EN_TOK_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_-]{2,24}\b")

def expand_terms(terms: List[str], docs: Dict[str, Dict[str, Any]]) -> List[str]:
    base_l = {t.lower() for t in terms if t}
    out: List[str] = []
    for t in terms:
        tl = t.lower()
        for grp in _BILINGUAL_SYNONYMS:
            if any(g == tl or (len(g) >= 3 and g in tl) or (len(tl) >= 2 and tl in g) for g in grp):
                for cand in grp:
                    if cand not in base_l and cand not in out: out.append(cand)
    for d in docs.values():
        if d.get("zone") != "moc": continue
        hdr = f"{d.get('title', '')} {' '.join(d.get('tags') or [])}".lower()
        if any(tl in hdr for tl in base_l):
            for et in _EN_TOK_RE.findall(d.get("title", "")):
                el = et.lower()
                if el not in base_l and el not in out and el not in ("moc", "the", "and", "for", "with", "from"):
                    out.append(el)
                    if len(out) >= 8: return out
    return out[:8]

def run_bm25_and_graph(docs: Dict[str, Dict[str, Any]], resolver: Dict[str, str], acc_fn: Callable[[Dict[str, Any]], bool], scoped: Dict[str, Dict[str, Any]], terms: List[str], *, boost: str, alpha: float, beta: float, extra_terms: Optional[List[str]] = None) -> Tuple[List[Tuple[float, float, str]], Dict[str, float], Dict[str, Set[str]]]:
    base_l = list(dict.fromkeys(t.lower() for t in terms if t))
    ext_l = [t.lower() for t in (extra_terms or []) if t and t.lower() not in base_l]
    terms_l, t_w = base_l + ext_l, {**{t: 1.0 for t in base_l}, **{t: 0.55 for t in ext_l}}
    fmap, rmap, lens = {}, {}, {}
    for rel, d in scoped.items():
        rm = _REF_SPLIT_RE.search(d["body"]); core = d["body"][:rm.start()].rstrip() if rm else d["body"]
        fm = {"title": d["title"], "aliases": " ".join(d["aliases"]), "summary": d["summary"], "tags": " ".join(d["tags"]), "body": core or d["body"]}
        fmap[rel], lens[rel] = fm, sum(len(v) for v in fm.values())
        if rm: rmap[rel] = _WL_PIPE_RE.sub(r"\1", d["body"][rm.start():]).lower()
    avgdl, n_docs, df, tf_m = (sum(lens.values()) / max(1, len(scoped))) or 1.0, len(scoped), {t: 0 for t in terms_l}, {}
    for rel, fm in fmap.items():
        low, rl, tf = {k: v.lower() for k, v in fm.items()}, rmap.get(rel, ""), {}
        for t in terms_l:
            if (fr := sum(BM25_WEIGHTS[k] * txt.count(t) for k, txt in low.items() if txt) + (0.2 * rl.count(t) if rl else 0.0)) > 0: tf[t] = fr; df[t] += 1
        if tf: tf_m[rel] = tf
    bm25 = {rel: s for rel, tf in tf_m.items() if (s := sum(t_w[t] * math.log(1.0 + (n_docs - df[t] + 0.5) / (df[t] + 0.5)) * (f * (BM25_K1 + 1.0)) / (f + BM25_K1 * (1.0 - BM25_B + BM25_B * lens[rel] / avgdl)) for t, f in tf.items())) > 0}
    in_links: Dict[str, Set[str]] = {r: set() for r in docs}
    for rel, d in docs.items():
        if acc_fn(d) and d["status"] not in COLD_STS:
            for tk in d["out_links"]:
                if (tgt := resolve_link(resolver, tk)) and tgt != rel and tgt in in_links: in_links[tgt].add(rel)
    top50 = {r for r, _ in sorted(bm25.items(), key=lambda kv: (-kv[1], kv[0]))[:50]}
    one_hop = lambda r: ({resolve_link(resolver, tk) for tk in docs[r]["out_links"]} | in_links.get(r, set())) - {"", r}
    fused = sorted(((bs * ZONE_BOOST.get(docs[rel]["zone"], 1.0) * (1.0 + alpha * math.log(1.0 + len(in_links.get(rel, set()))) + beta * math.log(1.0 + sum(1 for n in one_hop(rel) if n in docs for t in one_hop(n) if t != rel and t in top50)) if (boost == "hybrid" and rel in top50) else 1.0), bs, rel) for rel, bs in bm25.items()), key=lambda x: (-x[0], x[2]))
    mx = fused[0][0] if fused else 1.0
    return fused, {r: round((ts / mx) * 100.0, 2) if mx > 0 else 0.0 for ts, _, r in fused}, in_links

def graph_details(rel: str, docs: Dict[str, Dict[str, Any]], resolver: Dict[str, str], in_links: Dict[str, Set[str]], acc_fn: Callable[[Dict[str, Any]], bool], snorm: Dict[str, float], hops: int, *, verbose: bool = False) -> Dict[str, Any]:
    d = docs[rel]; outs = {t for tk in d["out_links"] if (t := resolve_link(resolver, tk)) and t != rel and t in docs}
    _tr = lambda s: s if (verbose or len(s) <= 80) else (s[:79].rstrip() + "…")
    _rk = lambda pool: [{"id": docs[nb]["id"], "title": _tr(docs[nb]["title"]), "doc_type": docs[nb]["doc_type"], "score": s} for s, _, nb in sorted(((snorm.get(nb, round(min(49.0, math.log(1.0 + len(in_links.get(nb, set()))) * 15.0), 2)), len(in_links.get(nb, set())), nb) for nb in pool if nb in docs and acc_fn(docs[nb])), key=lambda x: (-x[0], -x[1], x[2]))[:3]]
    res: Dict[str, Any] = {"in_links_top3": _rk(set(in_links.get(rel, set()))), "out_links_top3": _rk(outs)}
    one = lambda r: ({resolve_link(resolver, tk) for tk in docs[r]["out_links"]} | in_links.get(r, set())) - {"", r}
    if hops >= 1: res["direct_links"] = [{"id": docs[nb]["id"], "title": _tr(docs[nb]["title"]), "doc_type": docs[nb]["doc_type"], **({"summary": docs[nb]["summary"][:100]} if verbose else {})} for nb in sorted(one(rel)) if nb in docs and acc_fn(docs[nb])][:8]
    if hops >= 2:
        o1, htags, cand = one(rel), set(d["tags"]), {}
        for n in o1:
            for t in (one(n) if n in docs else ()):
                if t != rel and t not in o1 and t in docs and acc_fn(docs[t]) and docs[t]["status"] not in COLD_STS: cand[t] = cand.get(t, 0.0) + 1.0 + 0.5 * len(htags & set(docs[t]["tags"]))
        res["two_hop_bridges"] = [{"id": docs[b]["id"], "title": _tr(docs[b]["title"]), "doc_type": docs[b]["doc_type"], "bridge_score": round(bs, 2)} for b, bs in sorted(cand.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
    if hops >= 3:
        seen, fr = {rel}, {rel}
        for _ in range(3):
            if not (nxt := {x for n in fr if n in docs for x in one(n) if x in docs} - seen): break
            seen |= nxt; fr = nxt
        ind = len(in_links.get(rel, set())); res["graph_metrics"] = {"in_degree": ind, "out_degree": len(outs), "authority": round(math.log(1.0 + ind), 4), "reach_3hop": len(seen) - 1}
    return res

if __name__ == "__main__": argparse.ArgumentParser(description="Pure read-only graph-search BM25 & authority engine").parse_args()
