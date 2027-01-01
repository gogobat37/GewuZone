#!/usr/bin/env python3
"""Stateless parallel batch semantic slicer helper for packs/source-slice."""
from __future__ import annotations
import argparse, hashlib, json, os, queue, re, sys, threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
for _d in (_HERE, _HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk

_sha16 = lambda b: hashlib.sha256(b).hexdigest()[:16]


def _load_put_result(raw_arg: str, sroot: Path) -> Tuple[List[str], Dict[str, Dict[str, Any]]]:
    if not raw_arg: return [], {}
    txt = sys.stdin.read() if raw_arg == "-" else (Path(raw_arg) if Path(raw_arg).is_absolute() else (sroot / raw_arg.lstrip("/"))).read_text("utf-8-sig")
    obj = json.loads(txt)
    data = obj.get("data") if isinstance(obj, dict) and isinstance(obj.get("data"), dict) else (obj if isinstance(obj, dict) else {})
    items_map: Dict[str, Dict[str, Any]] = {}
    for it in data.get("items") or []:
        if isinstance(it, dict) and it.get("id"): items_map[str(it["id"]).strip()] = dict(it)
    ids = [str(x).strip() for x in (data.get("saved_ids") or list(items_map.keys())) if str(x).strip()]
    return ids, items_map


def _load_local_body_map(manifest_arg: str, sroot: Path, sdir: str) -> Dict[str, Tuple[Path, Dict[str, Any]]]:
    if not manifest_arg: return {}
    mp = Path(manifest_arg) if Path(manifest_arg).is_absolute() else (sroot / manifest_arg.lstrip("/"))
    if not mp.is_file() or mp.is_symlink(): return {}
    obj = json.loads(mp.read_text("utf-8-sig"))
    tmp_root = tool_sdk.within_fence(sroot, sroot / sdir / "tmp")
    out: Dict[str, Tuple[Path, Dict[str, Any]]] = {}
    for it in obj.get("items") or []:
        if not isinstance(it, dict): continue
        bsha, ef = str(it.get("body_sha256") or "").strip().lower(), str(it.get("extracted_file") or "").strip()
        if not bsha or not ef: continue
        try:
            fp = tool_sdk.within_fence(tmp_root, sroot / ef)
            if fp.is_file(): out[bsha] = (fp, dict(it))
        except ValueError: continue
    return out


def _is_already_sliced(prev_idx: Optional[Dict[str, Any]], body_sha: str) -> bool:
    if not isinstance(prev_idx, dict): return False
    if prev_idx.get("truncated") or int(prev_idx.get("slice_count") or 0) < 1: return False
    ed = str(prev_idx.get("edition_sha16") or "").strip().lower()
    return bool(ed and (not body_sha or ed == body_sha.lower()))


def run_build_batch(dom: Path, sc: str, wb_id: str, *, ids_arg: str = "", from_put_result: str = "", batch_manifest: str = "", min_chars: int = 800, target_chars: int = 2000, max_chars: int = 4000, split_level: int = 0, render_md: bool = False, preserve_ids: bool = False, allow_boundary_shift: bool = False, parallel_threshold: int = 2, max_workers: int = 0, force: bool = False, actor: str = "", helpers: Dict[str, Callable[..., Any]]) -> Dict[str, Any]:
    ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom.parent).resolve()
    sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom, sc)
    wdir = tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir); wdir.mkdir(parents=True, exist_ok=True)
    put_ids, put_items = _load_put_result(from_put_result, sroot)
    cli_ids = [x.strip() for x in str(ids_arg or "").split(",") if x.strip()]
    all_ids = list(dict.fromkeys([*cli_ids, *put_ids]))
    if not all_ids: raise ValueError("build-batch 须通过 --ids 或 --from-put-result 提供至少 1 个来源卡片 ID")
    local_map = _load_local_body_map(batch_manifest, sroot, sdir)
    mtxt = (dom / "schema/meta.yaml").read_text("utf-8", errors="ignore") if (dom / "schema/meta.yaml").is_file() else ""
    auto_dir = bool(re.search(r"^\s+slices_dir\s*:", mtxt, re.M) and not re.search(r"^\s+slices_index\s*:", mtxt, re.M))
    has_ing = bool(re.search(r'\b"?ingested"?\b', mtxt))
    is_atlas_sl = has_ing or ("G03-slices/" in mtxt) or ("21-slices/" in mtxt) or ("G01-文献入库/slices/" in mtxt)
    use_render = bool(render_md or auto_dir)

    find_prev, plan_fn, pres_fn, verify_fn, render_fn, figs_fn = helpers["find_prev"], helpers["plan"], helpers["preserve"], helpers["verify"], helpers["render"], helpers["figs"]
    skipped_ids: List[str] = []
    need_fetch: List[str] = []
    ready_docs: Dict[str, Dict[str, Any]] = {}
    for cid in all_ids:
        p_it = put_items.get(cid) or {}
        p_sha = str(p_it.get("body_sha256") or "").strip().lower()
        prev = find_prev(sroot, sdir, cid)
        if not force and p_sha and _is_already_sliced(prev, p_sha):
            skipped_ids.append(cid); continue
        if p_sha and p_sha in local_map:
            lfp, lmeta = local_map[p_sha]
            txt = lfp.read_text("utf-8").replace("\r\n", "\n")
            if _sha16(txt.encode("utf-8")) == p_sha or _sha16((txt.strip() + "\n").encode("utf-8")) == p_sha:
                body_use = txt if _sha16(txt.encode("utf-8")) == p_sha else (txt.strip() + "\n")
                ready_docs[cid] = {"id": cid, "body": body_use, "sha": p_sha, "exp_lines": len(body_use.splitlines()), "meta": {"id": cid, "title": str(p_it.get("title") or lmeta.get("title") or cid), "project_id": str(lmeta.get("project_id") or ""), "source_sha256": str(lmeta.get("source_sha256") or "")}, "prev": prev}
                continue
        need_fetch.append(cid)

    errors: List[Dict[str, str]] = []
    if need_fetch:
        fetched = tool_sdk.query_ro(ws, alias, sc, ids=need_fetch, actor=actor)
        fmap = {str(it.get("id") or ""): it for it in fetched if it.get("id")}
        for cid in need_fetch:
            it0 = fmap.get(cid)
            if not it0: errors.append({"id": cid, "error": f"未找到来源卡片：{cid}"}); continue
            if it0.get("body_spilled"): errors.append({"id": cid, "error": f"E_SLICE_SOURCE_TRUNCATED: {cid} 正文截断"}); continue
            body, sha, exp_l = str(it0.get("body") or "").replace("\r\n", "\n"), str(it0.get("body_sha256") or ""), int(it0.get("total_lines") or 0)
            if sha and _sha16(body.encode("utf-8")) != sha and _sha16((body + "\n").encode("utf-8")) == sha: body += "\n"
            prev = find_prev(sroot, sdir, cid)
            if not force and _is_already_sliced(prev, sha):
                skipped_ids.append(cid); continue
            ready_docs[cid] = {"id": cid, "body": body, "sha": sha, "exp_lines": exp_l, "meta": dict(it0.get("meta") or it0), "prev": prev}

    pending = [cid for cid in all_ids if cid in ready_docs]
    parallel_used = len(pending) > max(0, int(parallel_threshold))
    workers = min(max(2, max_workers or min(4, os.cpu_count() or 4)), len(pending)) if parallel_used else 1
    out_map: Dict[str, Tuple[Optional[Dict[str, Any]], Optional[str]]] = {}

    def _slice_one(cid: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        d = ready_docs[cid]
        try:
            body, sha, exp_l, src_meta, prev_idx = d["body"], d["sha"], d["exp_lines"], d["meta"], (d["prev"] if preserve_ids else None)
            if sha and _sha16(body.encode("utf-8")) != sha: raise ValueError(f"E_SLICE_SHA_MISMATCH: {cid} 正文摘要不一致")
            res = plan_fn(body, cid, min_chars, target_chars, max_chars, split_level)
            pres = pres_fn(cid, res["slices"], prev_idx) if preserve_ids else None
            if pres and pres.get("baseline_found") and not allow_boundary_shift:
                old_n, rem_n = len((prev_idx or {}).get("slices") or []), len(pres.get("removed_ids") or [])
                if old_n >= 2 and ((rem_n >= 2 and rem_n * 5 >= old_n * 2) or (pres["preserved"] == 0 and rem_n >= 1 and len(res["slices"]) >= 2)):
                    raise ValueError(f"E_SLICE_BOUNDARY_SHIFT: {cid} 保号重切边界漂移")
            tot_l, cov_l, tot_c = verify_fn(body, res["slices"], expected_lines=exp_l); figs = figs_fn(res["slices"]); tot_cl = sum(int(s.get("clause_count") or 0) for s in res["slices"])
            idx_obj: Dict[str, Any] = {"schema": "gewu.source-slices/v2", "source_id": cid, "edition_sha16": sha or _sha16(body.encode("utf-8")), "total_lines": tot_l, "covered_lines": cov_l, "total_chars": tot_c, "total_clauses": tot_cl, "truncated": False, "slice_budget": {"min_chars": min_chars, "target_chars": target_chars, "max_chars": max_chars, "split_level": split_level}, "slice_count": len(res["slices"]), "bundles": res["bundles"], "over_budget_count": sum(1 for s in res["slices"] if s["budget_exceeded"]), "figure_links": figs, **({"tombstones": pres["tombstones"], "id_preservation": {k: v for k, v in pres.items() if k != "tombstones"}} if pres else {}), "slices": res["slices"]}
            if use_render:
                out_dir = wdir / f"{cid}-slices"; render_fn(sroot, out_dir, cid, idx_obj, sdir, edir, src_meta, is_atlas_slices=is_atlas_sl)
                rel_dir = out_dir.relative_to(sroot).as_posix()
                set_d: Dict[str, Any] = {"slice_count": len(res["slices"]), **({"ingested": True} if has_ing else {})}
                return {"id": cid, "slice_count": len(res["slices"]), "op": {"id": cid, "set": set_d, "attach": {"slices_dir": rel_dir}}, "slices_dir": rel_dir}, None
            out_p = tool_sdk.atomic_write_sandbox(sroot, wdir / f"{cid}-slices.json", json.dumps(idx_obj, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
            rel_f = out_p.relative_to(sroot).as_posix()
            return {"id": cid, "slice_count": len(res["slices"]), "op": {"id": cid, "attach": {"slices_index": rel_f}}, "slices_file": rel_f}, None
        except Exception as exc: return None, tool_sdk.redact_paths(str(exc), ws_root=ws, scope_root=sroot, domain_id=dom.name, scope_id=sc)

    if parallel_used:
        q_in: "queue.Queue[Optional[str]]" = queue.Queue()
        for cid in pending: q_in.put(cid)
        for _ in range(workers): q_in.put(None)
        def _w() -> None:
            while (cid := q_in.get()) is not None:
                out_map[cid] = _slice_one(cid); q_in.task_done()
        ths = [threading.Thread(target=_w, daemon=True) for _ in range(workers)]
        for t in ths: t.start()
        for t in ths: t.join()
    else:
        for cid in pending: out_map[cid] = _slice_one(cid)

    ops, sliced_ids, items_out = [], [], []
    for cid in pending:
        r_d, e_s = out_map[cid]
        if e_s or r_d is None: errors.append({"id": cid, "error": e_s or "unknown"}); continue
        ops.append(r_d["op"]); sliced_ids.append(cid); items_out.append({k: v for k, v in r_d.items() if k != "op"})
    bfile = ""
    if ops:
        bp = tool_sdk.atomic_write_sandbox(sroot, wdir / "batch-slices-put.json", json.dumps(ops, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
        bfile = bp.relative_to(sroot).as_posix()
    return {"total_ids": len(all_ids), "sliced_count": len(sliced_ids), "skipped_count": len(skipped_ids), "error_count": len(errors), "parallel_used": parallel_used, "workers": workers, "parallel_threshold": parallel_threshold, "sliced_ids": sliced_ids, "skipped_ids": skipped_ids, "items": items_out, "errors": errors, "batch_file": bfile, "next_put_command": (f'./gewu.command {alias} put --scope "{sc}" --batch {bfile}' if bfile else "")}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Batch slicer helper (invoke via slice_build.py build-batch)")
    ap.add_argument("--info", action="store_true"); ap.parse_args(argv)
    sys.stdout.write(json.dumps({"ok": True, "pack": "source-slice", "helper": "slice_batch"}, ensure_ascii=False) + "\n"); return 0


if __name__ == "__main__": raise SystemExit(main())
