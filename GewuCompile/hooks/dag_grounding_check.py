#!/usr/bin/env python3
# gewu-budget: heavy
"""只读门禁探针 (G02/G03/G04)：执行三色 DFS 环检测、必填维度覆盖、S10-system/slices 归一化子串核对与 CSP 根因前沿归责。"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

COLD_STS = {"superseded", "offline", "retired", "declined"}
NORM_STRIP_RE = re.compile(r"[\s\u3000`*_>#\-\[\]()（）【】「」『』“”\"'‘’、，。；：！？,.;:!?]+")


def _norm_quote(text: str) -> str:
    return NORM_STRIP_RE.sub("", unicodedata.normalize("NFKC", text)).lower()


def _parse_frontmatter(md_path: Path) -> dict | None:
    raw = md_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return None
    end = raw.find("\n---\n", 4)
    meta: dict = {}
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
    return meta if meta.get("id") and str(meta.get("status") or "") not in COLD_STS else None


def _load_slice_map(snap: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    sroot = snap / "S10-system/slices"
    if not sroot.is_dir():
        return out
    for idx_f in sorted(sroot.glob("*/index.json")):
        try:
            obj = json.loads(idx_f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        src_id = str(obj.get("source_id") or idx_f.parent.name).strip()
        for sl in obj.get("slices") or []:
            raw_sid = str(sl.get("id") or "").lstrip("#")
            sid = raw_sid[len(src_id) + 1 :] if raw_sid.startswith(f"{src_id}-") else raw_sid.split("#")[-1]
            out[f"{src_id}#{sid}"] = str(sl.get("text") or "")
    return out


def _quote_matches(slice_text: str, quote: str) -> bool:
    ns, nq = _norm_quote(slice_text), _norm_quote(quote)
    if not nq:
        return False
    if nq in ns:
        return True
    if len(nq) >= 16:
        m = SequenceMatcher(None, ns, nq, autojunk=False).find_longest_match(0, len(ns), 0, len(nq))
        return (m.size / len(nq)) >= 0.92
    return False


def _claim_slice_refs(meta: dict) -> list[str]:
    cites = [str(x).split(":", 1)[0].strip() for x in (meta.get("source_citations") or []) if str(x).strip()]
    ups = [str(u).split(":", 1)[0].strip() for u in (meta.get("upstream_ids") or []) if str(u).strip().startswith("SRC-")]
    return list(dict.fromkeys([*cites, *ups]))


def evaluate_snapshot(snap: Path) -> tuple[list[str], list[str]]:
    jobs, claims, irs = {}, {}, {}
    for sub, dst in (("C01-specs", jobs), ("C03-claims", claims), ("C04-ir", irs)):
        d = snap / sub
        if d.is_dir():
            for fp in sorted(d.glob("*.md")):
                m = _parse_frontmatter(fp)
                if m:
                    dst[str(m["id"])] = m

    active_jobs = {k: v for k, v in jobs.items() if v.get("object_type") == "compile_job"}
    non_o0_jobs = {k: v for k, v in active_jobs.items() if v.get("compile_tier") != "O0"}
    if not non_o0_jobs:
        return [], []
    if not claims:
        jid = next(iter(sorted(non_o0_jobs)))
        return [f"{jid}: E_EMPTY_CLAIMS O1/O2 编译模式至少须入账 1 张 CLM 论断卡"], [jid]

    slice_map = _load_slice_map(snap)
    raw_errors: dict[str, list[str]] = {}
    up_adj: dict[str, list[str]] = {cid: [] for cid in claims}
    color: dict[str, int] = {cid: 0 for cid in claims}

    for cid, meta in claims.items():
        jref = str(meta.get("job_id") or "").strip()
        jmeta = active_jobs.get(jref) or next(iter(non_o0_jobs.values()))
        exp_em = str(jmeta.get("evidence_mode") or "").strip()
        got_em = str(meta.get("evidence_mode") or "").strip()
        if exp_em and got_em and exp_em != got_em:
            raw_errors.setdefault(cid, []).append(f"{cid}: E_EVIDENCE_MODE_MISMATCH 论断 evidence_mode={got_em!r} 与作业契约 {exp_em!r} 不一致")
        for raw_u in meta.get("upstream_ids") or []:
            uid = str(raw_u).split("#", 1)[0].strip()
            if uid.startswith("CLM-"):
                if uid not in claims:
                    raw_errors.setdefault(cid, []).append(f"{cid}: E_DANGLING_UPSTREAM 引用了不存在或已下线的上游论断卡 {uid}")
                else:
                    up_adj[cid].append(uid)

    path_stk: list[str] = []
    cyc_nodes: set[str] = set()

    def dfs(u: str) -> None:
        color[u] = 1
        path_stk.append(u)
        for p in up_adj[u]:
            if color[p] == 1:
                cyc_nodes.update(path_stk[path_stk.index(p) :])
            elif color[p] == 0:
                dfs(p)
        path_stk.pop()
        color[u] = 2

    for cid in sorted(claims):
        if color[cid] == 0:
            dfs(cid)
    for cid in sorted(cyc_nodes):
        raw_errors.setdefault(cid, []).append(f"{cid}: E_DAG_CYCLE 检测到循环论证环路")

    counters = 0
    facets_seen: set[str] = set()
    for cid, meta in sorted(claims.items()):
        facets_seen.add(str(meta.get("facet") or "").strip())
        kind = str(meta.get("epistemic_kind") or "")
        if kind == "COUNTER":
            counters += 1
        elif kind == "FACT":
            refs = _claim_slice_refs(meta)
            bad_refs = [r for r in refs if r not in slice_map]
            if not refs or bad_refs:
                miss_r = bad_refs[0] if bad_refs else "<empty>"
                raw_errors.setdefault(cid, []).append(f"{cid}: E_MISSING_SLICE 未在 S10-system/slices 中找到切片 {miss_r}")
            elif not any(_quote_matches(slice_map[r], str(meta.get("exact_quote") or "")) for r in refs):
                raw_errors.setdefault(cid, []).append(f"{cid}: E_QUOTE_MISMATCH 切片 {refs[0]} 未匹配到 exact_quote 原文子串")

    dirty_set = set(raw_errors.keys())

    def has_dirty_ancestor(start: str) -> bool:
        seen, stack = set(), list(up_adj.get(start, []))
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            if cur in dirty_set and cur != start:
                return True
            seen.add(cur)
            stack.extend(up_adj.get(cur, []))
        return False

    frontier_ids = [cid for cid in sorted(dirty_set) if not has_dirty_ancestor(cid)] or sorted(dirty_set)
    failures = [msg for cid in frontier_ids for msg in raw_errors[cid]]

    is_o2 = any(v.get("compile_tier") == "O2" for v in non_o0_jobs.values())
    req_facets = {str(x).strip() for jv in non_o0_jobs.values() for x in (jv.get("required_facets") or []) if str(x).strip()}
    missing_f = sorted(req_facets - facets_seen)
    anchor_id = next(iter(sorted(claims)))
    if is_o2 and counters < 1:
        failures.append(f"{anchor_id}: E_NO_COUNTER_CLAIM O2 严苛对抗模式全图至少须包含 1 张 COUNTER 反方局限或边界失效卡")
        frontier_ids.append(anchor_id)
    if missing_f:
        failures.append(f"{anchor_id}: E_MISSING_FACETS 尚未覆盖 JOB 契约必填维度 {missing_f}")
        frontier_ids.append(anchor_id)

    if irs:
        linked_claims = {str(u).split("#", 1)[0].strip() for ir in irs.values() for u in (ir.get("upstream_ids") or [])}
        orphans = sorted(set(claims.keys()) - linked_claims)
        if orphans:
            ir_id = next(iter(sorted(irs)))
            failures.append(f"{ir_id}: E_LINKER_ORPHANS 存在未并入 IR 骨架的孤岛论断卡 {orphans[:5]}")
            frontier_ids.append(ir_id)
        for ir_id, ir_meta in sorted(irs.items()):
            dag_p = snap / "S10-system/ir" / f"{ir_id}-dag.json"
            if ir_meta.get("dag_sha256") and not dag_p.is_file():
                failures.append(f"{ir_id}: E_MISSING_DAG_TOPOLOGY 声明了 dag_sha256 但缺少伴生 S10-system/ir/{ir_id}-dag.json")
                frontier_ids.append(ir_id)
            elif dag_p.is_file():
                try:
                    d_obj = json.loads(dag_p.read_text(encoding="utf-8"))
                    raw_ns = d_obj.get("nodes") if isinstance(d_obj, dict) else []
                    n_ids = [str(n.get("id") if isinstance(n, dict) else n).strip() for n in (raw_ns or [])]
                    bad_ns = [nid for nid in n_ids if nid.startswith("CLM-") and nid not in claims]
                    if bad_ns:
                        failures.append(f"{ir_id}: E_DAG_TOPOLOGY_DRIFT 伴生 dag.json 引用不存在或已下线节点 {bad_ns[:5]}")
                        frontier_ids.append(ir_id)
                except (OSError, json.JSONDecodeError):
                    failures.append(f"{ir_id}: E_DAG_TOPOLOGY_CORRUPT 伴生 S10-system/ir/{ir_id}-dag.json 非合法 JSON")
                    frontier_ids.append(ir_id)

    return failures, sorted(dict.fromkeys(frontier_ids))


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only DAG topology, CSP root-cause frontier & slice substring verifier")
    ap.add_argument("--snapshot-root", required=True)
    ap.add_argument("--package", default="")
    args = ap.parse_args()
    failures, blames = evaluate_snapshot(Path(args.snapshot_root))
    sys.stdout.write(json.dumps({"passed": not failures, "failures": failures, "blame_ids": blames}, ensure_ascii=False) + "\n")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
