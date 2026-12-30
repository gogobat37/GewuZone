#!/usr/bin/env python3
"""Stateless global-dedup & parallel batch conversion helper for packs/fmt-convert."""
from __future__ import annotations
import argparse, hashlib, json, os, queue, re, subprocess, sys, threading, urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
for _d in (_HERE, _HERE.parents[1], _HERE.parents[2] / "tool-catalog", _HERE.parents[2] / "tools"):
    if (_d / "tool_sdk.py").is_file() and str(_d) not in sys.path: sys.path.insert(0, str(_d))
import tool_sdk

_sha16 = lambda b: hashlib.sha256(b).hexdigest()[:16]
_MAX_CARD_BODY_BYTES = 500_000


def norm_url(url: str) -> str:
    s = str(url or "").strip(); p = urllib.parse.urlsplit(s)
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", p.query, "")) if (p.scheme and p.netloc) else s


def detect_domain_source_meta(dom_dir: Optional[Path]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"object_type": "", "valid_object_types": [], "object_blocks": {}, "has_source_sha": False, "has_source_url": False, "has_project_id": False, "has_request_key": False, "has_assets_dir": False}
    if not dom_dir or not (dom_dir / "schema/meta.yaml").is_file(): return out
    txt = (dom_dir / "schema/meta.yaml").read_text("utf-8", errors="ignore")
    out["has_assets_dir"] = bool(re.search(r'assets_dir:\s*(?:\{[^\n]*?\bpath:\s*|\n\s+path:\s*)"[^\"]*\{id\}', txt))
    cur_ot, blocks = "", {}
    for ln in txt.splitlines():
        if m := re.match(r"^  ([a-z][a-z0-9_]*):\s*$", ln): cur_ot = m.group(1); blocks[cur_ot] = []
        elif cur_ot: blocks[cur_ot].append(ln)
    out["valid_object_types"] = list(blocks.keys())
    out["object_blocks"] = {k: "\n".join(v) for k, v in blocks.items()}
    for ot, bl in blocks.items():
        bt = "\n".join(bl)
        if "source_sha256" in bt or "origin_file:" in bt:
            out.update({"object_type": ot, "has_source_sha": "source_sha256" in bt, "has_source_url": "source_url" in bt, "has_project_id": "project_id" in bt, "has_request_key": "request_key" in bt}); break
    return out


def load_body_sha_index(ws: Path, alias: str, sc: str, obj_type: str, actor: str = "") -> Dict[str, Dict[str, Any]]:
    if not obj_type or not (ws / "gewu").is_file(): return {}
    try: hits = tool_sdk.query_ro(ws, alias, sc, obj_type=obj_type, status="active,frozen", limit=5000, actor=actor)
    except Exception: return {}
    return {str(h["body_sha256"]).lower(): h for h in hits if h.get("body_sha256")}


def _q_where(ws: Path, alias: str, sc: str, ot: str, where: str, actor: str) -> Optional[Dict[str, Any]]:
    try: hs = tool_sdk.query_ro(ws, alias, sc, obj_type=ot, status="active,frozen", where=where, limit=5, actor=actor); return hs[0] if hs else None
    except Exception: return None


def find_existing_duplicate(ws: Path, alias: str, sc: str, dmeta: Dict[str, Any], *, source_sha256: str = "", source_url: str = "", body_sha256: str = "", body_idx: Optional[Dict[str, Dict[str, Any]]] = None, actor: str = "") -> Optional[Dict[str, Any]]:
    ot = str(dmeta.get("object_type") or "")
    if not ot or not (ws / "gewu").is_file(): return None
    if source_sha256 and dmeta.get("has_source_sha") and (h := _q_where(ws, alias, sc, ot, f"source_sha256={source_sha256}", actor)):
        return {"reused_id": h["id"], "status": h.get("status", ""), "title": h.get("title", ""), "reason": "source_sha256"}
    if source_url and dmeta.get("has_source_url"):
        for cu in dict.fromkeys(x for x in (source_url.strip(), norm_url(source_url)) if x):
            if h := _q_where(ws, alias, sc, ot, f"source_url={cu}", actor):
                return {"reused_id": h["id"], "status": h.get("status", ""), "title": h.get("title", ""), "reason": "source_url"}
    if body_sha256:
        bmap = body_idx if body_idx is not None else load_body_sha_index(ws, alias, sc, ot, actor=actor)
        if h := bmap.get(body_sha256.lower()):
            return {"reused_id": h["id"], "status": h.get("status", ""), "title": h.get("title", ""), "reason": "body_sha256"}
    return None


def _infer_project_id(rel_posix: str, override: str) -> str:
    if override: return override
    pts = Path(rel_posix).parts
    if len(pts) >= 4 and pts[0] == "50-projects" and pts[2] in ("G01-dropzone", "00-dropzone", "05-dropzone"): return pts[1]
    return pts[1] if (len(pts) >= 3 and pts[0] in ("G01-dropzone", "00-dropzone", "05-dropzone")) else ""


def _collect_inputs(sroot: Path, dirs_arg: Sequence[str], files_arg: Sequence[str], project_id: str) -> List[Tuple[Path, str]]:
    found: List[Path] = []
    if files_arg:
        for raw in files_arg:
            p = Path(raw) if Path(raw).is_absolute() else (sroot / raw.lstrip("/"))
            if p.is_file() and not p.is_symlink(): found.append(p.resolve())
    else:
        if dirs_arg: scan_dirs = [dp for d in dirs_arg for dp in [Path(d) if Path(d).is_absolute() else (sroot / d.lstrip("/"))] if dp.is_dir() and not dp.is_symlink()]
        elif project_id: scan_dirs = [sroot / rel for dz in ("G01-dropzone", "00-dropzone", "05-dropzone") for rel in (f"50-projects/{project_id}/{dz}", f"{dz}/{project_id}", dz) if (sroot / rel).is_dir() and not (sroot / rel).is_symlink()]
        else: scan_dirs = [*(sroot / dz for dz in ("G01-dropzone", "00-dropzone", "05-dropzone") if (sroot / dz).is_dir() and not (sroot / dz).is_symlink()), *(pd / dz for pd in (sorted((sroot / "50-projects").iterdir()) if (sroot / "50-projects").is_dir() else ()) for dz in ("G01-dropzone", "00-dropzone", "05-dropzone") if pd.is_dir() and not pd.is_symlink() and (pd / dz).is_dir() and not (pd / dz).is_symlink())]
        for sd in scan_dirs:
            found.extend(fp.resolve() for fp in sorted(sd.rglob("*")) if fp.is_file() and not fp.is_symlink() and not any(pt.startswith(".") for pt in fp.relative_to(sd).parts))
    seen, out, sreal = set(), [], sroot.resolve()
    for fp in found:
        if fp not in seen: seen.add(fp); out.append((fp, fp.relative_to(sreal).as_posix() if (sreal in fp.parents) else fp.name))
    return out


def _pack_chunks(ops: List[Dict[str, Any]], max_bytes: int) -> List[List[Dict[str, Any]]]:
    chunks, cur, cur_b = [], [], 2
    for op in ops:
        ob = len(json.dumps(op, ensure_ascii=False).encode("utf-8")) + 2
        if cur and cur_b + ob > max_bytes: chunks.append(cur); cur, cur_b = [op], 2 + ob
        else: cur.append(op); cur_b += ob
    return [*chunks, cur] if cur else chunks


def _runtime_py(ws: Path) -> str:
    py = ws / ".runtime/install-env/venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(py) if ((ws / ".runtime/install-env/venv/pyvenv.cfg").is_file() and py.is_file()) else sys.executable


def run_convert_batch(dom_p: Path, sc: str, wb_id: str, *, dirs: Sequence[str] = (), files: Sequence[str] = (), project_id: str = "", source_type: str = "", authority_tier: str = "", parallel_threshold: int = 2, max_workers: int = 0, max_batch_bytes: int = 1_500_000, dedup: bool = True, actor: str = "", convert_fn: Optional[Callable[..., Dict[str, Any]]] = None, fmt_script: Optional[Path] = None) -> Dict[str, Any]:
    dmeta = detect_domain_source_meta(dom_p)
    valid_ots = list(dmeta.get("valid_object_types") or [])
    if source_type and valid_ots and source_type not in valid_ots:
        rec_ot = dmeta.get("object_type") or valid_ots[0]
        raise ValueError(f"E_UNKNOWN_OBJECT_TYPE: --source-type '{source_type}' 不是域 '{dom_p.name}' 的合法对象类型（可选：{', '.join(valid_ots)}；提示：--source-type 应传 schema 对象类型如 '{rec_ot}'，而非 source_kind）")
    ot = source_type or dmeta["object_type"] or "source"
    if source_type:
        bt = str((dmeta.get("object_blocks") or {}).get(ot) or "")
        dmeta = {**dmeta, "object_type": ot, **({"has_source_sha": "source_sha256" in bt, "has_source_url": "source_url" in bt, "has_project_id": "project_id" in bt, "has_request_key": "request_key" in bt} if bt else {})}
    sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom_p, sc); ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_p.parent).resolve()
    wdir = tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir); wdir.mkdir(parents=True, exist_ok=True)
    inputs = _collect_inputs(sroot, dirs, files, project_id)
    body_idx = load_body_sha_index(ws, alias, sc, ot, actor=actor) if dedup else {}
    reused_ids, duplicates, batch_dups, oversized, errors, to_conv, seen_sha = [], [], [], [], [], [], {}
    for idx, (fp, rel) in enumerate(inputs, 1):
        sha = _sha16(fp.read_bytes())
        if dedup and (hit := find_existing_duplicate(ws, alias, sc, dmeta, source_sha256=sha, body_idx=body_idx, actor=actor)):
            reused_ids.append(hit["reused_id"]); duplicates.append({"file": rel, "source_sha256": sha, **hit}); continue
        if dedup and sha in seen_sha:
            batch_dups.append({"file": rel, "source_sha256": sha, "duplicate_of": seen_sha[sha], "reason": "batch_source_sha256"}); continue
        seen_sha[sha] = rel; to_conv.append((idx, fp, rel, sha, _infer_project_id(rel, project_id)))
    parallel_used = len(to_conv) > max(0, int(parallel_threshold))
    workers = min(max(2, max_workers or min(4, os.cpu_count() or 4)), len(to_conv)) if parallel_used else 1
    results: Dict[int, Tuple[Optional[Dict[str, Any]], Optional[str]]] = {}

    def _run_one(it: Tuple[int, Path, str, str, str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        idx_i, fp_i, rel_i, sha_i, pid_i = it; sub_out = wdir / f"item-{idx_i:04d}-{sha_i[:8]}"; sub_out.mkdir(parents=True, exist_ok=True)
        try:
            if parallel_used and fp_i.suffix.lower() == ".pdf" and fmt_script is not None:
                pr = subprocess.run([_runtime_py(ws), "-I", "-X", "utf8", "-B", str(fmt_script), "convert", str(fp_i), "-o", str(sub_out), "--domain-dir", str(dom_p), "--scope", sc, *(["--project-id", pid_i] if pid_i else []), "--no-dedup"], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False)
                if pr.returncode != 0 or not pr.stdout.strip().startswith("{"): raise RuntimeError(pr.stdout or pr.stderr or "pdf convert failed")
                c_res = json.loads(pr.stdout)
                if not c_res.get("ok"): raise RuntimeError(str(c_res.get("error") or "pdf convert failed"))
                meta_d = dict(c_res["data"])
            else: assert convert_fn is not None; meta_d = convert_fn(fp_i, sub_out, dom_p, sroot, pid_i)
            return {"idx": idx_i, "fp": fp_i, "rel": rel_i, "sha": sha_i, "pid": pid_i, "sub_out": sub_out, "meta": meta_d}, None
        except Exception as exc: return None, tool_sdk.redact_paths(str(exc), ws_root=ws, scope_root=sroot, domain_id=dom_p.name, scope_id=sc)

    if parallel_used:
        q_in: "queue.Queue[Optional[Tuple[int, Path, str, str, str]]]" = queue.Queue()
        for it in to_conv: q_in.put(it)
        for _ in range(workers): q_in.put(None)
        def _w() -> None:
            while (it := q_in.get()) is not None: results[it[0]] = _run_one(it); q_in.task_done()
        ths = [threading.Thread(target=_w, daemon=True) for _ in range(workers)]
        for t in ths: t.start()
        for t in ths: t.join()
    else:
        for it in to_conv: results[it[0]] = _run_one(it)

    ops, manifest_items, seen_body, sreal = [], [], {}, sroot.resolve()
    for it in to_conv:
        res_d, err_s = results[it[0]]
        if err_s or res_d is None: errors.append({"file": it[2], "error": err_s or "unknown"}); continue
        sub_out, meta_d, fp_i, rel_i, sha_i, pid_i = res_d["sub_out"], res_d["meta"], res_d["fp"], res_d["rel"], res_d["sha"], res_d["pid"]
        md_p = sub_out / str(meta_d.get("markdown_file") or "extracted.md"); body_txt = md_p.read_text("utf-8")
        b_norm = (body_txt.strip() + "\n") if body_txt.strip() else ""; b_sha = _sha16(b_norm.encode("utf-8"))
        if len(b_norm.encode("utf-8")) > _MAX_CARD_BODY_BYTES: oversized.append({"file": rel_i, "bytes": len(b_norm.encode("utf-8")), "limit": _MAX_CARD_BODY_BYTES}); continue
        if dedup and (hit := (find_existing_duplicate(ws, alias, sc, dmeta, body_sha256=b_sha, body_idx=body_idx, actor=actor) or find_existing_duplicate(ws, alias, sc, dmeta, body_sha256=_sha16(body_txt.encode("utf-8")), body_idx=body_idx, actor=actor))):
            reused_ids.append(hit["reused_id"]); duplicates.append({"file": rel_i, "source_sha256": sha_i, "body_sha256": b_sha, **hit}); continue
        if dedup and b_sha in seen_body:
            batch_dups.append({"file": rel_i, "source_sha256": sha_i, "body_sha256": b_sha, "duplicate_of": seen_body[b_sha], "reason": "batch_body_sha256"}); continue
        seen_body[b_sha] = rel_i
        if sreal in fp_i.parents and (rel_i.startswith(("G01-dropzone/", "00-dropzone/", "05-dropzone/")) or "/G01-dropzone/" in rel_i or "/00-dropzone/" in rel_i or "/05-dropzone/" in rel_i or rel_i.startswith(f"{sdir}/tmp/")): orig_attach = rel_i
        else: orig_attach = tool_sdk.atomic_write_sandbox(sroot, sub_out / f"origin-{fp_i.name}", fp_i.read_bytes(), system_dir=sdir, exports_dir=edir).relative_to(sreal).as_posix()
        set_d: Dict[str, Any] = {"title": str(meta_d.get("detected_title") or fp_i.stem)[:120], "source_kind": "file", "source_name": fp_i.name, **({"request_key": f"sha256:{sha_i}"} if dmeta.get("has_request_key") else {}), **({"project_id": pid_i, "topic": pid_i} if (pid_i and dmeta.get("has_project_id")) else {}), **({"authority_tier": authority_tier} if authority_tier else {})}
        att_d: Dict[str, str] = {"origin_file": orig_attach}
        if meta_d.get("assets_dir"): att_d["assets_dir"] = str(meta_d["assets_dir"]); set_d["asset_count"] = int(meta_d.get("asset_count") or 0)
        ops.append({"type": ot, "set": set_d, "body": b_norm, "attach": att_d})
        manifest_items.append({"file": rel_i, "title": set_d["title"], "source_sha256": sha_i, "body_sha256": b_sha, "request_key": set_d.get("request_key", ""), "project_id": pid_i, "extracted_file": md_p.relative_to(sreal).as_posix()})

    chunks = _pack_chunks(ops, max(4_096, min(1_800_000, int(max_batch_bytes))))
    bfiles = [tool_sdk.atomic_write_sandbox(sroot, wdir / f"batch-put-{ci:02d}.json", json.dumps(ch, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir).relative_to(sreal).as_posix() for ci, ch in enumerate(chunks, 1)]
    if len(chunks) == 1: tool_sdk.atomic_write_sandbox(sroot, wdir / "batch-put.json", json.dumps(chunks[0], ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    mf_p = tool_sdk.atomic_write_sandbox(sroot, wdir / "batch-manifest.json", json.dumps({"items": manifest_items, "reused_ids": list(dict.fromkeys(reused_ids)), "duplicates": duplicates, "batch_files": bfiles}, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
    next_cmds = [f'./gewu.command {alias} put --scope "{sc}" --batch {bf}' for bf in bfiles]
    summary = f"已转译 {len(ops)}/{len(inputs)} 篇（去重复用 {len(duplicates)}，批内去重 {len(batch_dups)}，超限 {len(oversized)}，失败 {len(errors)}），生成 {len(bfiles)} 个入库批次"
    return {"total_inputs": len(inputs), "converted_count": len(ops), "duplicate_count": len(duplicates), "batch_duplicate_count": len(batch_dups), "oversized_count": len(oversized), "error_count": len(errors), "parallel_used": parallel_used, "workers": workers, "parallel_threshold": parallel_threshold, "reused_ids": list(dict.fromkeys(reused_ids)), "duplicates": duplicates, "batch_duplicates": batch_dups, "oversized_files": oversized, "errors": errors, "batch_files": bfiles, "batch_file": (bfiles[0] if bfiles else ""), "manifest_file": mf_p.relative_to(sreal).as_posix(), "next_put_command": (next_cmds[0] if next_cmds else ""), "next_put_commands": next_cmds, "summary": summary}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Batch converter helper (invoke via fmt_convert.py convert-batch)"); ap.add_argument("--info", action="store_true"); ap.parse_args(argv)
    sys.stdout.write(json.dumps({"ok": True, "pack": "fmt-convert", "helper": "fmt_batch"}, ensure_ascii=False) + "\n"); return 0


if __name__ == "__main__": raise SystemExit(main())
