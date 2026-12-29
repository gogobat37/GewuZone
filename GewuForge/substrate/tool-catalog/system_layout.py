#!/usr/bin/env python3
# gewu-budget: std-ops
"""Out-of-box template-based system directory & decision_archive config/volume tool for business domains."""
from __future__ import annotations
import argparse, json, os, re, sys, tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tool_sdk  # type: ignore
_IDX_KEY, _SYS_KEY = "-".join(("00", "index")), "-".join(("90", "system"))
_PFX_RE, _DT_RE = re.compile(r"^[A-Z][A-Z0-9]{1,7}$"), re.compile(r"^[a-z][a-z0-9_]{1,47}$")
TEMPLATES: Dict[str, Dict[str, Any]] = {
    "standard": {
        "system_dir": _SYS_KEY, "cold_dir": "_inactive",
        "system_subdirs": ["assets", "decisions", "history/retired", "logs", "state", "tmp"],
        "snapshot_ignore_dirs": ["archives", "tmp"],
        "decision_archive": {"subdir": "decisions", "prefix": "DEC", "doc_type": "decision"},
        "zones": {_IDX_KEY: {"kind": "projection"}, "00-dropzone": {"kind": "staging", "on_ingest": "move", "report_in_status": True}, "60-exports": {"kind": "output"}},
    },
    "minimal": {
        "system_dir": _SYS_KEY, "cold_dir": "_inactive",
        "system_subdirs": ["decisions", "history/retired", "logs", "state", "tmp"],
        "snapshot_ignore_dirs": ["archives", "tmp"],
        "decision_archive": {"subdir": "decisions", "prefix": "DEC", "doc_type": "decision"},
        "zones": {_IDX_KEY: {"kind": "projection"}, "60-exports": {"kind": "output"}},
    },
}
def _safe_rel(raw: str, lbl: str = "path") -> str:
    s = str(raw or "").strip().strip("/")
    pp = PurePosixPath(s)
    if not s or "\\" in str(raw) or ":" in str(raw) or "\x00" in str(raw) or pp.is_absolute() or any(p in ("", ".", "..") or p.startswith(".") for p in pp.parts):
        raise ValueError(f"E_BOUNDARY_ESCAPE: 非法相对目录 ({lbl}): {raw!r}")
    return s
def _awrite_file(dst: Path, txt: str) -> None:
    if dst.is_symlink() or dst.parent.is_symlink(): raise ValueError(f"E_SYMLINK_REFUSED: 拒绝写入符号链接 {dst.name}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gw-sl-", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(txt.encode("utf-8"))
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    except BaseException:
        (os.unlink(tmp) if os.path.exists(tmp) else None)
        raise
def _meta_used(dom_dir: Path) -> Tuple[Set[str], Set[str]]:
    mp = dom_dir / "schema/meta.yaml"
    if mp.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: meta.yaml 禁止符号链接")
    if not mp.is_file(): return set(), set()
    mt = mp.read_text("utf-8")
    return ({m.group(1).upper() for m in re.finditer(r'^\s*prefix\s*:\s*["\']?([A-Za-z0-9]+)["\']?\s*$', mt, re.M)},
            {m.group(1) for m in re.finditer(r"^  ([a-z][a-z0-9_]*):\s*$", mt, re.M)})
def _build_spec(tpl_name: str, dom_dir: Optional[Path], sys_dir: str = "", cold_dir: str = "", subdirs: str = "", dec_pfx: str = "", dec_dt: str = "", dec_sub: str = "") -> Dict[str, Any]:
    if tpl_name not in TEMPLATES: raise ValueError(f"E_UNKNOWN_TEMPLATE: 未知系统目录模版 {tpl_name!r}（可选：{', '.join(sorted(TEMPLATES))}）")
    base = json.loads(json.dumps(TEMPLATES[tpl_name]))
    da = base["decision_archive"]
    if sys_dir.strip(): base["system_dir"] = _safe_rel(sys_dir, "system_dir")
    if cold_dir.strip(): base["cold_dir"] = _safe_rel(cold_dir, "cold_dir")
    if subdirs.strip(): base["system_subdirs"] = [_safe_rel(x, "system_subdirs") for x in subdirs.split(",") if x.strip()]
    used_pfxs, used_ots = _meta_used(dom_dir) if dom_dir is not None else (set(), set())
    if dec_sub.strip(): da["subdir"] = _safe_rel(dec_sub, "decision_archive.subdir")
    if dec_pfx.strip():
        p_up = dec_pfx.strip().upper()
        if not _PFX_RE.fullmatch(p_up): raise ValueError(f"E_INVALID_DECISION_PREFIX: 非法消疑前缀 {dec_pfx!r}")
        if p_up in used_pfxs: raise ValueError(f"E_DECISION_PREFIX_CONFLICT: 消疑前缀 {p_up!r} 与 meta.yaml 业务对象 prefix 冲突")
        da["prefix"] = p_up
    elif da["prefix"] in used_pfxs: da["prefix"] = "RSLV" if "RSLV" not in used_pfxs else "QRES"
    if dec_dt.strip():
        dt_s = dec_dt.strip()
        if not _DT_RE.fullmatch(dt_s): raise ValueError(f"E_INVALID_DECISION_DOCTYPE: 非法消疑 doc_type {dec_dt!r}")
        if dt_s in used_ots: raise ValueError(f"E_DECISION_DOCTYPE_CONFLICT: 消疑 doc_type {dt_s!r} 与 meta.yaml 业务对象重名")
        da["doc_type"] = dt_s
    elif da["doc_type"] in used_ots or (not dec_pfx.strip() and da["prefix"] != "DEC"):
        da["doc_type"] = "question_resolution" if "question_resolution" not in used_ots else "resolution_record"
    if da["subdir"] not in base["system_subdirs"]: base["system_subdirs"].append(da["subdir"])
    return base
def _fmt_da(da: Dict[str, str]) -> str:
    return f'{{subdir: "{da["subdir"]}", prefix: "{da["prefix"]}", doc_type: "{da["doc_type"]}"}}'
def render_config_yaml(spec: Dict[str, Any], *, with_zones: bool = False) -> str:
    subs = ", ".join(json.dumps(x, ensure_ascii=False) for x in spec["system_subdirs"])
    igns = ", ".join(json.dumps(x, ensure_ascii=False) for x in spec["snapshot_ignore_dirs"])
    lines = [f'system_dir: "{spec["system_dir"]}"', f'cold_dir: "{spec["cold_dir"]}"', f"system_subdirs: [{subs}]", f"snapshot_ignore_dirs: [{igns}]", f'decision_archive: {_fmt_da(spec["decision_archive"])}']
    if with_zones and spec.get("zones"):
        lines.append("zones:")
        for zk, zv in spec["zones"].items():
            lines.append(f"  {zk}:")
            for fk, fv in zv.items(): lines.append(f"    {fk}: {json.dumps(fv, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"
def _parse_layout_fields(ltxt: str) -> Dict[str, Any]:
    pk = lambda k, src=ltxt: m.group(1).strip() if (m := re.search(rf'^\s*{k}\s*:\s*["\']?([^"\'#\r\n{{]+)["\']?\s*$', src, re.M)) else ""
    pl = lambda k: [x.strip().strip("\"'") for x in m.group(1).split(",") if x.strip().strip("\"'")] if (m := re.search(rf'^\s*{k}\s*:\s*\[([^\]]*)\]', ltxt, re.M)) else []
    da: Dict[str, str] = {}
    if mi := re.search(r"^\s*decision_archive\s*:\s*\{([^}\n]*)\}", ltxt, re.M):
        for kv in mi.group(1).split(","):
            if ":" in kv:
                k, v = kv.split(":", 1)
                da[k.strip()] = v.strip().strip("\"'")
    elif mb := re.search(r"^decision_archive\s*:\s*\n((?:  [^\n]*\n)+)", ltxt, re.M):
        for k in ("subdir", "prefix", "doc_type"):
            if v := pk(k, mb.group(1)): da[k] = v
    zmap: Dict[str, str] = {}
    for m in re.finditer(r"^  ([A-Za-z0-9_./-]+):\s*\{([^}\n]*)\}", ltxt, re.M):
        if "path_glob" not in m.group(2) and (mk := re.search(r'kind\s*:\s*["\']?([A-Za-z_]+)["\']?', m.group(2))): zmap[m.group(1).strip()] = mk.group(1)
    for m in re.finditer(r"^  ([A-Za-z0-9_./-]+):\s*\n((?:    [^\n]*\n)+)", ltxt, re.M):
        if "path_glob:" not in m.group(2) and (mk := re.search(r'^\s*kind\s*:\s*["\']?([A-Za-z_]+)["\']?\s*$', m.group(2), re.M)): zmap[m.group(1).strip()] = mk.group(1)
    return {"system_dir": pk("system_dir"), "cold_dir": pk("cold_dir"), "system_subdirs": pl("system_subdirs"), "snapshot_ignore_dirs": pl("snapshot_ignore_dirs"), "decision_archive": da, "zones": zmap}
def apply_layout_config(dom_dir: Path, spec: Dict[str, Any], *, with_zones: bool = False, overwrite: bool = False) -> Dict[str, Any]:
    tool_sdk.assert_writable()
    ly = dom_dir / "schema/layout.yaml"
    if ly.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: layout.yaml 禁止符号链接")
    txt = ly.read_text("utf-8").replace("\r\n", "\n") if ly.is_file() else 'id_mode: "compact_hash"\nscope_mode: "scoped_instance"\nstrict_root_clean: true\n'
    subs_s = "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in spec["system_subdirs"]) + "]"
    igns_s = "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in spec["snapshot_ignore_dirs"]) + "]"
    kvs = [("system_dir", f'"{spec["system_dir"]}"'), ("cold_dir", f'"{spec["cold_dir"]}"'), ("system_subdirs", subs_s), ("snapshot_ignore_dirs", igns_s), ("decision_archive", _fmt_da(spec["decision_archive"]))]
    updated: List[str] = []
    for k, val_s in kvs:
        pat = re.compile(rf"^{k}\s*:(?:\s*\n(?:  [^\n]*\n)*|.*)$", re.M) if k == "decision_archive" else re.compile(rf"^{k}\s*:.*$", re.M)
        if pat.search(txt):
            if overwrite:
                txt = pat.sub(f"{k}: {val_s}" + ("\n" if k == "decision_archive" and pat.search(txt).group(0).endswith("\n") else ""), txt, count=1)
                updated.append(k)
        else:
            anc = list(re.finditer(r"^(?:decision_archive|snapshot_ignore_dirs|system_subdirs|cold_dir|system_dir|strict_root_clean|scope_mode)\s*:.*$", txt, re.M))
            txt = (txt[:anc[-1].end()] + f"\n{k}: {val_s}" + txt[anc[-1].end():]) if anc else (f"{k}: {val_s}\n" + txt)
            updated.append(k)
    if with_zones and "zones:" not in txt and spec.get("zones"):
        txt = txt.rstrip() + "\n\n" + "\n".join(render_config_yaml(spec, with_zones=True).splitlines()[5:]) + "\n"
        updated.append("zones")
    _awrite_file(ly, txt.rstrip() + "\n")
    return {"updated_keys": updated, "decision_archive": spec["decision_archive"], "file": "schema/layout.yaml"}
def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Template-based system directory & decision_archive config/volume initializer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list-templates")
    for nm in ("render-config", "apply-config", "init-volume", "check"):
        p = sub.add_parser(nm)
        p.add_argument("--domain-dir", default="")
        p.add_argument("--template", default="standard")
        p.add_argument("--system-dir", default="")
        p.add_argument("--cold-dir", default="")
        p.add_argument("--subdirs", default="")
        p.add_argument("--decision-prefix", default="")
        p.add_argument("--decision-type", default="")
        p.add_argument("--decision-subdir", default="")
        if nm in ("render-config", "apply-config"): p.add_argument("--with-zones", action="store_true")
        if nm == "apply-config": p.add_argument("--overwrite", action="store_true")
        if nm in ("init-volume", "check"):
            p.add_argument("--scope", default="")
            p.add_argument("--scope-root", default="")
    args = ap.parse_args(argv)
    _dd = getattr(args, "domain_dir", "") or os.environ.get("GEWU_CARTRIDGE_PATH") or ""
    dom_dir = Path(_dd).resolve() if _dd else Path(__file__).resolve().parents[1]
    try:
        if args.cmd == "list-templates":
            sys.stdout.write(json.dumps({"ok": True, "templates": TEMPLATES}, ensure_ascii=False) + "\n")
            return 0
        spec = _build_spec(args.template, (dom_dir if getattr(args, "domain_dir", "") or args.cmd != "render-config" else None), args.system_dir, args.cold_dir, args.subdirs, args.decision_prefix, args.decision_type, args.decision_subdir)
        if args.cmd == "render-config":
            sys.stdout.write(json.dumps({"ok": True, "template": args.template, "spec": spec, "yaml": render_config_yaml(spec, with_zones=args.with_zones)}, ensure_ascii=False) + "\n")
            return 0
        if args.cmd == "apply-config":
            sys.stdout.write(json.dumps({"ok": True, "action": "apply-config", **apply_layout_config(dom_dir, spec, with_zones=args.with_zones, overwrite=args.overwrite)}, ensure_ascii=False) + "\n")
            return 0
        ly = dom_dir / "schema/layout.yaml"
        if ly.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: layout.yaml 禁止符号链接")
        lf = _parse_layout_fields(ly.read_text("utf-8") if ly.is_file() else "")
        used_pfxs, used_ots = _meta_used(dom_dir)
        da = lf["decision_archive"]
        if da.get("prefix") and da["prefix"] in used_pfxs: raise ValueError(f"E_DECISION_PREFIX_CONFLICT: decision_archive.prefix {da['prefix']!r} 与业务对象冲突")
        if da.get("doc_type") and da["doc_type"] in used_ots: raise ValueError(f"E_DECISION_DOCTYPE_CONFLICT: decision_archive.doc_type {da['doc_type']!r} 与业务对象冲突")
        sdir = _safe_rel(args.system_dir or lf["system_dir"] or spec["system_dir"], "system_dir")
        subs = [_safe_rel(x, "system_subdirs") for x in ((args.subdirs.split(",") if args.subdirs.strip() else lf["system_subdirs"]) or spec["system_subdirs"]) if str(x).strip()]
        miss_k = [k for k in ("system_dir", "cold_dir", "system_subdirs", "snapshot_ignore_dirs", "decision_archive") if not lf.get(k)]
        if args.cmd == "check" and not (args.scope or args.scope_root):
            sys.stdout.write(json.dumps({"ok": True, "action": "check", "config_complete": not miss_k, "missing_keys": miss_k, "layout": lf}, ensure_ascii=False) + "\n")
            return 0
        sr, sc = ((Path(args.scope_root).resolve(), Path(args.scope_root).name) if args.scope_root and not Path(args.scope_root).is_symlink() else (tool_sdk.resolve_scope_root(dom_dir, args.scope)[:2] if not args.scope_root else (_ for _ in ()).throw(ValueError("E_SYMLINK_REFUSED: scope_root 禁止符号链接"))))
        if args.cmd == "init-volume":
            tool_sdk.assert_writable()
            sr.mkdir(parents=True, exist_ok=True)
            created = [d for d in dict.fromkeys([sdir, *(f"{sdir}/{s}" for s in subs), *([f"{sdir}/{_safe_rel(da['subdir'])}" ] if da.get("subdir") else []), *(zk for zk, zk_kind in lf["zones"].items() if zk_kind in ("projection", "staging", "unmanaged"))]) if not tool_sdk.within_fence(sr, sr / _safe_rel(d)).mkdir(parents=True, exist_ok=True)]
            sys.stdout.write(json.dumps({"ok": True, "action": "init-volume", "scope": sc, "system_dir": sdir, "created": created}, ensure_ascii=False) + "\n")
            return 0
        miss_d = [f"{sdir}/{s}" for s in subs if not (sr / sdir / s).is_dir()]
        sys.stdout.write(json.dumps({"ok": True, "action": "check", "scope": sc, "config_complete": not miss_k, "missing_keys": miss_k, "volume_ready": not miss_d, "missing_dirs": miss_d}, ensure_ascii=False) + "\n")
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        msg = tool_sdk.redact_paths(str(exc), domain_id=dom_dir.name)
        ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_SYSTEM_LAYOUT_ERROR"
        sys.stdout.write(json.dumps({"ok": False, "error_code": ec, "error": msg}, ensure_ascii=False) + "\n")
        return 2
if __name__ == "__main__": raise SystemExit(main())
