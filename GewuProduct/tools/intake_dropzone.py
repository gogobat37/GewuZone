#!/usr/bin/env python3
# gewu-budget: heavy
"""Stateless GewuProduct dropzone intake orchestrator: list | ingest (pre-convert->assets->slice->atomic-commit) | figures."""
from __future__ import annotations
import argparse, json, os, re, subprocess, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path[:0] = [str(p) for _d in (Path(__file__).resolve().parent,) for p in (_d, _d.parents[1] / "packs", _d.parents[1] / "GewuSpace/tools/std-ops", _d.parents[1] / "GewuForge/substrate/tool-catalog") if p.is_dir()]
import tool_sdk

_SRC_ID_RE = re.compile(r"^(?:PRD|REF)-(?:[0-9]{4,}|[0-9a-f]{6,12})$")
_TITLE_SEQ_RE = re.compile(r"^([0-9]{2,})-(\S)")
_ASSET_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"})
_ORIGIN_EXTS = frozenset({".md", ".markdown", ".txt", ".docx", ".pptx", ".xlsx", ".csv", ".pdf", ".html", ".htm", ".rtf", ".json", ".yaml", ".yml", ".xml", *_ASSET_EXTS})
_MAX_ASSET_BYTES = 2 * 1024 * 1024
_SAFE_FN_RE = re.compile(r"^[A-Za-z0-9\u4e00-\u9fff._-]{1,120}$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_INLINE_CODE_RE = re.compile(r"(`+[^`\n]*`+)")
_MD_IMG_RE = re.compile(r"!\[([^\]]*)\]\(\s*(?:<([^>\n]+)>|([^)\s\"']+))(\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
_WIKI_IMG_RE = re.compile(r"!\[\[([^\]|#\n]+)(?:\|([^\]\n]*))?\]\]")
_VOL_URI_PREFIX_RE = re.compile(r"^vol://[^/]+/[^/]+/")
_COLD_STS = frozenset({"offline", "superseded", "declined", "retired", "archived"})


def _clean_env(ws: Path) -> Dict[str, str]:
    return {**{k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}, "GEWU_WORKSPACE_ROOT": str(ws), "GEWU_CARTRIDGE_PATH": str(Path(__file__).resolve().parents[1])}


def _run_json(cmd: List[str], ws: Path, *, stdin_text: Optional[str] = None) -> Dict[str, Any]:
    pr = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ws), env=_clean_env(ws), timeout=180, check=False)
    out = (pr.stdout or "").strip()
    if out.startswith("{"):
        obj = json.loads(out)
        if pr.returncode == 0 and obj.get("ok") is not False: return obj
        raise ValueError(f"{obj.get('error_code') or 'E_SUBCMD_FAILED'}: {obj.get('message') or obj.get('error') or out}")
    raise ValueError(f"E_SUBCMD_FAILED: {(pr.stderr or out or f'exit={pr.returncode}').strip()}")


def _gw(ws: Path, alias: str, actor: str, args: List[str]) -> Dict[str, Any]:
    bdg = os.environ.get("GEWU_BADGE", "").strip()
    return _run_json([sys.executable, "-I", "-X", "utf8", "-B", str(ws / "gewu"), alias, *args, *(["--actor", actor] if actor and "--actor" not in args else []), *(["--badge", bdg] if bdg and "--badge" not in args else [])], ws)


def _list_dropzone(sroot: Path) -> List[Dict[str, Any]]:
    dz = next((sroot / d for d in ("G01-dropzone", "00-dropzone", "05-dropzone") if (sroot / d).is_dir()), sroot / "G01-dropzone")
    out = []
    if not dz.is_dir() or dz.is_symlink(): return out
    for fp in sorted(dz.rglob("*")):
        if not fp.is_file() or fp.is_symlink() or any(p.startswith(".") for p in fp.relative_to(dz).parts): continue
        rel_pts, raw = fp.relative_to(dz).parts, fp.read_bytes()
        out.append({"rel": fp.relative_to(sroot).as_posix(), "name": fp.name, "inferred_type": ("ref" if len(rel_pts) >= 2 and rel_pts[0] == "doc-ref" else "prd"), "size_bytes": len(raw), "sha256": tool_sdk.sha16_bytes(raw)})
    return out


def _open_wb(dom: Path, ws: Path, sc: str, title: str, actor: str) -> str:
    return str((_run_json([sys.executable, "-I", "-X", "utf8", "-B", next(str(p) for p in (dom / "tools/workbench.py", ws / "GewuSpace/tools/std-ops/workbench.py", ws / "GewuForge/substrate/tool-catalog/workbench.py") if p.is_file()), "open", "--scope", sc, "--title", title, *(["--actor", actor] if actor else [])], ws).get("data") or {}).get("id") or "")


def _close_wb(dom: Path, ws: Path, sc: str, wb_id: str) -> None:
    if wb_id: subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", next(str(p) for p in (dom / "tools/workbench.py", ws / "GewuSpace/tools/std-ops/workbench.py", ws / "GewuForge/substrate/tool-catalog/workbench.py") if p.is_file()), "close", "--scope", sc, "--id", wb_id], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ws), env=_clean_env(ws), check=False)


def _existing_state(ws: Path, alias: str, sc: str, actor: str) -> Tuple[Dict[str, Tuple[str, bool]], Dict[str, Tuple[Set[int], int]]]:
    found: Dict[str, Tuple[str, bool]] = {}; seqs: Dict[str, Tuple[Set[int], int]] = {}
    for ot in ("prd", "ref"):
        hits = [h for h in tool_sdk.query_ro(ws, alias, sc, obj_type=ot, limit=100000, actor=actor) if h.get("id") and str(h.get("status") or "").strip().lower() not in _COLD_STS]
        used = {int(m.group(1)) for h in hits if (m := _TITLE_SEQ_RE.match(str(h.get("title") or "").strip()))}
        seqs[ot] = (used, max([0, len(hits), *used]))
        for it in (tool_sdk.query_ro(ws, alias, sc, ids=[str(h["id"]) for h in hits], actor=actor) if hits else []):
            if str(it.get("status") or "").strip().lower() in _COLD_STS: continue
            meta = it.get("meta") or {}; sha = str(meta.get("source_sha256") or "").strip().lower()
            rkey = str(meta.get("request_key") or "").strip()
            if not sha and rkey.startswith("dropzone:") and len(rkey.split(":")) == 3: sha = rkey.split(":")[2].strip().lower()
            if not sha: continue
            shas = [str(s) for s in (meta.get("sidecar_shas") or [])]
            done = any(s.startswith("origin_file=") for s in shas) and any(s.startswith("slices_dir=") for s in shas)
            if sha not in found or (done and not found[sha][1]): found[sha] = (str(it.get("id") or ""), done)
    return found, seqs


def _card_dir_rel(q_item: Dict[str, Any]) -> str:
    uri = str(q_item.get("uri") or "")
    if m := _VOL_URI_PREFIX_RE.match(uri): return Path(uri[m.end():]).parent.as_posix()
    orig = str((q_item.get("meta") or {}).get("original_path") or "")
    return Path(orig).parent.parent.as_posix() if orig else ""


def _rewrite_md_assets(md_text: str, asset_map: Dict[str, str]) -> str:
    if not asset_map: return md_text
    def _lookup(raw_t: str) -> str:
        t = raw_t.strip().replace("\\", "/")
        if not t or t.startswith(("http://", "https://", "data:")): return ""
        while t.startswith("./"): t = t[2:]
        return asset_map.get(t) or asset_map.get(Path(t).name) or ""
    out_lines: List[str] = []; fence = ""
    for ln in md_text.splitlines(keepends=True):
        mf = _FENCE_RE.match(ln)
        if mf:
            tok = mf.group(1)
            if not fence: fence = tok; out_lines.append(ln); continue
            if tok[0] == fence[0] and len(tok) >= len(fence) and not ln[mf.end():].strip(): fence = ""; out_lines.append(ln); continue
        if fence: out_lines.append(ln); continue
        segs = _INLINE_CODE_RE.split(ln)
        for idx in range(0, len(segs), 2):
            segs[idx] = _MD_IMG_RE.sub(lambda m: f"![{m.group(1)}]({_lookup(m.group(2) or m.group(3) or '')}{m.group(4) or ''})" if _lookup(m.group(2) or m.group(3) or "") else m.group(0), segs[idx])
            segs[idx] = _WIKI_IMG_RE.sub(lambda m: f"![{(m.group(2) or Path(m.group(1).strip()).stem).strip()}]({_lookup(m.group(1))})" if _lookup(m.group(1)) else m.group(0), segs[idx])
        out_lines.append("".join(segs))
    return "".join(out_lines)


def _img_context(md_text: str, fname: str) -> str:
    lns = md_text.splitlines()
    return next(("\n".join(lns[max(0, i - 2) : min(len(lns), i + 3)])[:320] for i, ln in enumerate(lns) if fname in ln), "")


def _rollback_new_card(ws: Path, alias: str, sc: str, cid: str, actor: str) -> None:
    for mode in ("offline", "delete"):
        try: _gw(ws, alias, actor, ["trash", "--scope", sc, "--id", cid, "--mode", mode])
        except Exception: pass  # noqa: BLE001


def _next_title(ot: str, raw_title: str, seqs: Dict[str, Tuple[Set[int], int]]) -> str:
    used_s, cur_max = seqs.setdefault(ot, (set(), 0)); t = str(raw_title or "").strip() or ot.upper()
    if (m := _TITLE_SEQ_RE.match(t)) and (n := int(m.group(1))) not in used_s:
        used_s.add(n); seqs[ot] = (used_s, max(cur_max, n)); return t
    nxt = next(i for i in range(cur_max + 1, cur_max + len(used_s) + 2) if i not in used_s)
    used_s.add(nxt); seqs[ot] = (used_s, nxt); return f"{nxt:02d}-{t}"


def cmd_ingest(dom: Path, ws: Path, sroot: Path, sc: str, alias: str, sdir: str, edir: str, file_arg: str, type_arg: str, actor: str, update_id: str = "", allow_shift: bool = False) -> Dict[str, Any]:
    tool_sdk.assert_writable(); all_dz = _list_dropzone(sroot)
    if file_arg:
        dz_root = next((sroot / d for d in ("G01-dropzone", "00-dropzone", "05-dropzone") if (sroot / d).is_dir()), sroot / "G01-dropzone")
        cand = tool_sdk.within_fence(dz_root, sroot / file_arg if not Path(file_arg).is_absolute() else Path(file_arg))
        targets = [x for x in all_dz if x["rel"] == cand.relative_to(sroot).as_posix()]
        if not targets: raise ValueError(f"E_TARGET_MISSING: 投递区未找到文件 {file_arg!r}")
    else: targets = all_dz
    if not targets: return {"scope": sc, "ingested": [], "skipped_duplicates": [], "pending_figures": [], "message": "G01-dropzone/ 当前无待入库文件"}
    upd_ot = ""
    if update_id:
        if not _SRC_ID_RE.fullmatch(update_id): raise ValueError(f"E_INVALID_ID: 非法更新目标卡号 {update_id!r}")
        if len(targets) != 1: raise ValueError("E_AMBIGUOUS_UPDATE_TARGET: 使用 --update-id 时须通过 --file 指定单个投递文件")
        uq = tool_sdk.query_ro(ws, alias, sc, ids=[update_id], actor=actor)
        if not uq or uq[0].get("purged") or str(uq[0].get("status") or "").lower() in _COLD_STS: raise ValueError(f"E_CARD_NOT_FOUND: 未找到活跃来源卡片 {update_id}")
        upd_ot = str(uq[0].get("object_type") or "")
    seen_shas, seq_state = _existing_state(ws, alias, sc, actor); had_prior = bool(seen_shas)
    wb_id = _open_wb(dom, ws, sc, "dropzone-intake", actor); ingested, skipped, pending_figs = [], [], []
    fmt_py, slb_py = str(ws / "packs/fmt-convert/scripts/fmt_convert.py"), str(ws / "packs/source-slice/scripts/slice_build.py")
    try:
        wb_dir = tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir)
        for idx, item in enumerate(targets, 1):
            sha = item["sha256"]
            if not update_id and sha in seen_shas and seen_shas[sha][1]: skipped.append({"rel": item["rel"], "existing_id": seen_shas[sha][0], "sha256": sha}); continue
            reuse_cid = update_id or (seen_shas[sha][0] if sha in seen_shas else ""); ext_o = Path(item["name"]).suffix.lower()
            if ext_o not in _ORIGIN_EXTS: raise ValueError(f"E_INVALID_ORIGIN_EXT: 投递文件 {item['name']!r} 扩展名 {ext_o!r} 不受支持")
            ot = upd_ot or type_arg or item["inferred_type"]; stem = Path(item["name"]).stem
            conv_dir = wb_dir / f"conv-{idx}"
            r_fc = _run_json([sys.executable, "-I", "-X", "utf8", "-B", fmt_py, "convert", str(sroot / item["rel"]), "--domain-dir", str(dom), "--scope", sc, "-o", str(conv_dir)], ws)
            fc_data = r_fc.get("data") or {}; raw_md = (conv_dir / "extracted.md").read_text("utf-8")
            raw_assets = [a for a in (fc_data.get("assets") or []) if isinstance(a, dict) and a.get("file")]
            attach_args: List[str] = []; staged_fns: List[str] = []; asset_map: Dict[str, str] = {}
            if raw_assets:
                ast_dir = wb_dir / f"assets-{idx}"; used_names: Set[str] = set()
                for a_idx, a_it in enumerate(raw_assets, 1):
                    rel_a = str(a_it["file"]).strip().replace("\\", "/")
                    while rel_a.startswith("./"): rel_a = rel_a[2:]
                    src_img = tool_sdk.within_fence(conv_dir, conv_dir / rel_a)
                    if not src_img.is_file() or src_img.is_symlink(): raise ValueError(f"E_MISSING_EXTRACTED_ASSET: 转译提取配图缺失 {rel_a!r}")
                    fext, fn = src_img.suffix.lower(), src_img.name
                    if fext not in _ASSET_EXTS or not _SAFE_FN_RE.fullmatch(fn): raise ValueError(f"E_UNSUPPORTED_EXTRACTED_ASSET: 提取配图 {fn!r} 格式不受支持（仅支持 {sorted(_ASSET_EXTS)}）")
                    if fn in used_names: fn = f"{src_img.stem}-{a_idx}{fext}"
                    img_b = src_img.read_bytes()
                    if not img_b or len(img_b) > _MAX_ASSET_BYTES: raise ValueError(f"E_EXTRACTED_ASSET_TOO_LARGE: 提取配图 {fn!r} 大小非法（{len(img_b)} > {_MAX_ASSET_BYTES} 字节）")
                    tool_sdk.atomic_write_sandbox(sroot, ast_dir / fn, img_b, system_dir=sdir, exports_dir=edir)
                    used_names.add(fn); staged_fns.append(fn); asset_map[rel_a] = f"../{sdir}/assets/{{{{id}}}}/{fn}"; asset_map.setdefault(src_img.name, f"../{sdir}/assets/{{{{id}}}}/{fn}")
                raw_md = _rewrite_md_assets(raw_md, asset_map); attach_args = ["--attach", f"assets_dir={ast_dir.relative_to(sroot).as_posix()}"]
            body_p = tool_sdk.atomic_write_sandbox(sroot, wb_dir / f"body-{idx}.md", raw_md, system_dir=sdir, exports_dir=edir)
            if update_id and not allow_shift: _run_json([sys.executable, "-I", "-X", "utf8", "-B", slb_py, "build", "--domain-dir", str(dom), "--scope", sc, "--id", update_id, "--workbench", wb_id, "--source-file", str(body_p), "--preserve-ids"], ws)
            elif not reuse_cid: _run_json([sys.executable, "-I", "-X", "utf8", "-B", slb_py, "plan", str(body_p)], ws)
            cid, created_new = reuse_cid, False
            base_sets = ["--set", "source_kind=file", "--set", f"source_name={item['name']}", "--set", f"request_key=dropzone:{ot}:{sha}", "--set", f"asset_count={len(staged_fns)}"]
            try:
                if cid:
                    raw_md = raw_md.replace("{{id}}", cid)
                    body_p = tool_sdk.atomic_write_sandbox(sroot, wb_dir / f"body-{idx}.md", raw_md, system_dir=sdir, exports_dir=edir)
                    r_sl = _run_json([sys.executable, "-I", "-X", "utf8", "-B", slb_py, "build", "--domain-dir", str(dom), "--scope", sc, "--id", cid, "--workbench", wb_id, "--source-file", str(body_p), "--render-md", *(["--preserve-ids"] if update_id else []), *(["--allow-boundary-shift"] if allow_shift else [])], ws)
                    sl_data = r_sl.get("data") or {}; sl_dir_rel = str(sl_data.get("slices_dir") or ""); sl_cnt = int(sl_data.get("slice_count") or 0)
                    _gw(ws, alias, actor, ["put", "--scope", sc, "--id", cid, *base_sets, "--set", f"slice_count={sl_cnt}", "--body-file", body_p.relative_to(sroot).as_posix(), *attach_args, "--attach", f"origin_file={item['rel']}", "--attach", f"slices_dir={sl_dir_rel}"])
                else:
                    r1 = _gw(ws, alias, actor, ["put", "--scope", sc, "--type", ot, "--set", f"title={_next_title(ot, stem, seq_state)}", *base_sets, "--body-file", body_p.relative_to(sroot).as_posix(), *attach_args])
                    cid = str((r1.get("data") or {}).get("saved_ids", [""])[0]); created_new = bool(cid)
                    r_sl = _run_json([sys.executable, "-I", "-X", "utf8", "-B", slb_py, "build", "--domain-dir", str(dom), "--scope", sc, "--id", cid, "--workbench", wb_id, "--render-md"], ws)
                    sl_data = r_sl.get("data") or {}; sl_dir_rel = str(sl_data.get("slices_dir") or ""); sl_cnt = int(sl_data.get("slice_count") or 0)
                    _gw(ws, alias, actor, ["put", "--scope", sc, "--id", cid, "--set", f"slice_count={sl_cnt}", "--attach", f"origin_file={item['rel']}", "--attach", f"slices_dir={sl_dir_rel}"])
            except Exception:
                if created_new and cid: _rollback_new_card(ws, alias, sc, cid, actor)
                raise
            q1 = tool_sdk.query_ro(ws, alias, sc, ids=[cid], actor=actor)[0]
            orig_rel, card_dir_rel = str((q1.get("meta") or {}).get("original_path") or ""), _card_dir_rel(q1); seen_shas[sha] = (cid, True)
            for fn in staged_fns: pending_figs.append({"source_id": cid, "asset": fn, "asset_rel": f"S10-system/assets/{cid}/{fn}", "context": _img_context(raw_md, fn)})
            ingested.append({"id": cid, "type": ot, "mode": "updated" if update_id else "created", "source_name": item["name"], "origin_path": orig_rel, "card_dir": card_dir_rel, "assets_count": len(staged_fns), "slice_count": sl_cnt, "toc_path": f"G03-slices/{cid}/{cid}-TOC.md", **({"id_preservation": sl_data["id_preservation"]} if sl_data.get("id_preservation") else {})})
    finally: _close_wb(dom, ws, sc, wb_id)
    nxt = ([f"python3 GewuProduct/tools/intake_dropzone.py figures --scope \"{sc}\" --id {pending_figs[0]['source_id']} --payload -"] if pending_figs else [f"./gewu.command {alias} gate --scope \"{sc}\" --id G01 --mode check", f"./gewu.command {alias} gate --scope \"{sc}\" --id G02 --mode check", f"./gewu.command {alias} gate --scope \"{sc}\" --id G03 --mode check"])
    if had_prior and ingested and not pending_figs: nxt.append(f"python3 packs/source-slice/scripts/slice_query.py reassess --domain-dir GewuProduct --scope \"{sc}\" --sources {','.join(x['id'] for x in ingested)}")
    return {"scope": sc, "ingested": ingested, "skipped_duplicates": skipped, "pending_figures": pending_figs, "next_commands": nxt}


def cmd_figures(dom: Path, ws: Path, sroot: Path, sc: str, alias: str, sdir: str, edir: str, cid: str, payload_arg: str, actor: str) -> Dict[str, Any]:
    tool_sdk.assert_writable()
    if not _SRC_ID_RE.fullmatch(cid): raise ValueError(f"E_INVALID_ID: 非法来源卡号 {cid!r}")
    raw_in = sys.stdin.read() if payload_arg == "-" else tool_sdk.within_fence(sroot, Path(payload_arg) if Path(payload_arg).is_absolute() else (sroot / payload_arg.lstrip("/"))).read_text("utf-8")
    obj = json.loads(raw_in); figs = obj.get("figures") if isinstance(obj, dict) else obj
    if not isinstance(figs, list) or not figs: raise ValueError("E_INVALID_FIGURES: 须提供非空 figures 列表")
    q_items = tool_sdk.query_ro(ws, alias, sc, ids=[cid], actor=actor)
    if not q_items or q_items[0].get("purged"): raise ValueError(f"E_CARD_NOT_FOUND: 未找到活跃来源卡片 {cid}")
    q_meta, cdir_rel = (q_items[0].get("meta") or {}), _card_dir_rel(q_items[0])
    adir = next((p for p in sorted((sroot / sdir / "assets").glob(f"{cid}*")) if p.is_dir() and not p.is_symlink()), None) if (sroot / sdir / "assets").is_dir() else (tool_sdk.within_fence(sroot, sroot / cdir_rel / "20-assets") if cdir_rel else None)
    actual_assets = {p.name for p in adir.iterdir() if p.is_file() and not p.is_symlink() and not p.name.startswith(".")} if (adir and adir.is_dir()) else set()
    if (int(q_meta.get("asset_count") or 0) > 0 or any(str(s).startswith("assets_dir=") for s in (q_meta.get("sidecar_shas") or []))) and not actual_assets:
        raise ValueError(f"E_MISSING_ASSETS_DIR: {cid} 声明了配图但未找到 {sdir}/assets/ 实存图片")
    seen_assets: Set[str] = set()
    for it in figs:
        if not isinstance(it, dict): raise ValueError("E_INVALID_FIGURES: 每条图解须为对象")
        asset = str(it.get("asset") or "").strip()
        if not _SAFE_FN_RE.fullmatch(asset) or Path(asset).suffix.lower() not in _ASSET_EXTS: raise ValueError(f"E_INVALID_ASSET_NAME: 非法配图文件名 {asset!r}")
        if asset in seen_assets: raise ValueError(f"E_DUPLICATE_FIGURE_ASSET: 配图 {asset!r} 存在重复图解条目")
        seen_assets.add(asset)
    if actual_assets:
        if extra_a := sorted(seen_assets - actual_assets): raise ValueError(f"E_UNKNOWN_FIGURE_ASSET: {cid} 的 {sdir}/assets/ 不存在配图 {extra_a}")
        if miss_a := sorted(actual_assets - seen_assets): raise ValueError(f"E_INCOMPLETE_FIGURES: {cid} 尚有配图未覆盖图解 {miss_a}（须 1:1 全覆盖）")
    wb_id = _open_wb(dom, ws, sc, f"figures-{cid}", actor)
    try:
        fdir, entries, used_stems = tool_sdk.resolve_workbench_dir(sroot, wb_id, sdir) / f"{cid}-figures", [], set()
        for idx, it in enumerate(figs, 1):
            asset, ttl, stem = str(it["asset"]).strip(), str(it.get("title") or f"配图 {idx}").strip(), Path(str(it["asset"]).strip()).stem
            if stem in used_stems: stem = f"{stem}-{Path(asset).suffix.lstrip('.').lower()}"
            used_stems.add(stem); fn, summary, details = f"FIG-{cid}-{stem}.md", str(it.get("summary") or "").strip(), str(it.get("details") or "").strip()
            md = f"---\nid: \"FIG-{cid}-{stem}\"\nsource_id: \"{cid}\"\nasset: \"{asset}\"\ntitle: \"{ttl.replace(chr(34), chr(39))}\"\n---\n# {ttl}\n\n![{ttl}](../../{sdir}/assets/{cid}/{asset})\n\n" + (f"## 图像摘要\n\n{summary}\n\n" if summary else "") + (f"## 关键细节\n\n{details}\n" if details else "")
            tool_sdk.atomic_write_sandbox(sroot, fdir / fn, md, system_dir=sdir, exports_dir=edir)
            entries.append({"id": f"FIG-{cid}-{stem}", "file": fn, "asset": asset, "title": ttl, "summary": summary})
        tool_sdk.atomic_write_sandbox(sroot, fdir / "index.json", json.dumps({"schema": "gewu.source-figures/v1", "source_id": cid, "figure_count": len(entries), "figures": entries}, ensure_ascii=False, indent=2) + "\n", system_dir=sdir, exports_dir=edir)
        _gw(ws, alias, actor, ["put", "--scope", sc, "--id", cid, "--set", f"figure_count={len(entries)}", "--attach", f"figures_dir={fdir.relative_to(sroot).as_posix()}"])
    finally: _close_wb(dom, ws, sc, wb_id)
    return {"source_id": cid, "figure_count": len(entries), "figures": entries}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GewuProduct dropzone intake orchestrator (list | ingest | figures)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("list"); pl.add_argument("--scope", required=True)
    pi = sub.add_parser("ingest"); pi.add_argument("--scope", required=True); pi.add_argument("--file", default=""); pi.add_argument("--type", choices=["prd", "ref", ""], default=""); pi.add_argument("--update-id", default=""); pi.add_argument("--allow-boundary-shift", action="store_true"); pi.add_argument("--actor", default="")
    pf = sub.add_parser("figures"); pf.add_argument("--scope", required=True); pf.add_argument("--id", required=True); pf.add_argument("--payload", required=True); pf.add_argument("--actor", default="")
    a = ap.parse_args(argv); dom = Path(__file__).resolve().parents[1]; ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom.parent).resolve(); sroot: Optional[Path] = None
    try:
        sroot, sc, alias, sdir, edir = tool_sdk.resolve_scope_root(dom, a.scope)
        if a.cmd == "list": files = _list_dropzone(sroot); data: Any = {"scope": sc, "count": len(files), "files": files}
        elif a.cmd == "ingest": data = cmd_ingest(dom, ws, sroot, sc, alias, sdir, edir, a.file, a.type, a.actor, a.update_id, bool(a.allow_boundary_shift))
        else: data = cmd_figures(dom, ws, sroot, sc, alias, sdir, edir, a.id, a.payload, a.actor)
        sys.stdout.write(json.dumps({"ok": True, "data": data}, ensure_ascii=False, indent=2) + "\n"); return 0
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ok": False, "error": tool_sdk.redact_paths(str(exc), ws_root=ws, scope_root=sroot, domain_id=dom.name, scope_id=a.scope)}, ensure_ascii=False) + "\n"); return 2


if __name__ == "__main__": raise SystemExit(main())
