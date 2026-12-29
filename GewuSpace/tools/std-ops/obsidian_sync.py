#!/usr/bin/env python3
# gewu-budget: std-ops
"""Obsidian Bases (.base), JSON Canvas (.canvas) & inline tag utilities (ported from product-obsidian)."""
from __future__ import annotations
import argparse, hashlib, json, os, re, sys, tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional
from unicodedata import east_asian_width
VALID_FILTER_OPS, VALID_VIEW_TYPES = frozenset({"and", "or", "not"}), frozenset({"table", "cards", "list", "map", "kanban"})
HEX16_RE, OTYPE_RE = re.compile(r"^[0-9a-f]{16}$"), re.compile(r"^[A-Za-z0-9_-]{1,48}$")
_EDGE_KEYS = frozenset({"upstream_ids", "constraint_ids", "member_ids", "requirement_ids", "depends_on", "parent_id", "related_ids", "theme_id"})
_ID_VAL_RE, _hex16 = re.compile(r'["\']?([A-Za-z][A-Za-z0-9_]*-(?:[0-9]{3,}|[0-9a-f]{6,12}))(?:#[^"\',\s\]]*)?["\']?'), (lambda seed: hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16])
def _assert_writable() -> None:
    if os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() == "ro": raise ValueError("E_READONLY_MOUNT: 只读挂载模式（ro）禁止写入 Obsidian 视图或画布")
def _safe_subpath(scope_root: Path, rel_str: str) -> Path:
    if scope_root.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: scope_root 禁止为符号链接")
    s, pp = str(rel_str or "").strip().strip("/"), PurePosixPath(str(rel_str or "").strip().strip("/"))
    if not s or "\\" in rel_str or ":" in rel_str or pp.is_absolute() or any(pt in ("..", ".", "") for pt in pp.parts): raise ValueError(f"E_BOUNDARY_ESCAPE: 非法相对路径 {rel_str!r}")
    sreal, cur = scope_root.resolve(), scope_root
    for pt in pp.parts:
        if (cur := cur / pt).is_symlink(): raise ValueError(f"E_SYMLINK_REFUSED: 路径禁止包含符号链接 {rel_str!r}")
    if cur.resolve() == sreal or sreal not in cur.resolve().parents: raise ValueError(f"E_BOUNDARY_ESCAPE: 路径越出作用域围墙 {rel_str!r}")
    return cur
def _awrite_fenced(scope_root: Path, rel_str: str, txt: str) -> str:
    dst = _safe_subpath(scope_root, rel_str)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.parent.is_symlink(): raise ValueError(f"E_SYMLINK_REFUSED: 拒绝写入符号链接 {rel_str!r}")
    fd, tmp = tempfile.mkstemp(prefix=".gw-obs-", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(txt.encode("utf-8"))
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o644)
        if dst.is_symlink(): raise ValueError(f"E_SYMLINK_REFUSED: 拒绝覆盖符号链接 {rel_str!r}")
        os.replace(tmp, dst)
        return dst.relative_to(scope_root).as_posix()
    except BaseException:
        (os.unlink(tmp) if os.path.exists(tmp) else None)
        raise
def _read_fixed_dirs(dom_dir: Optional[Path]) -> Dict[str, Any]:
    dd = dom_dir or Path(os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1])
    ly = dd / "schema/layout.yaml"
    txt = ly.read_text("utf-8", errors="ignore") if (ly.is_file() and not ly.is_symlink()) else ""
    pk = lambda k, d: d if ("\\" in (v := ((m.group(1).strip().strip("/") if (m := re.search(rf'^\s*{k}\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', txt, re.M)) else d) or d)) or ":" in v or any(not p or p in (".", "..") or p.startswith(".") for p in v.split("/"))) else v
    zk = lambda kind, d: m.group(1).strip().strip("/") if (m := (re.search(rf'^  ([A-Za-z0-9_./-]+):\s*\{{[^}}\n]*\bkind:\s*["\']?{kind}["\']?', txt, re.M) or re.search(rf'^  ([A-Za-z0-9_./-]+):\s*\n(?:    [^\n]*\n)*?    kind:\s*["\']?{kind}["\']?\s*$', txt, re.M))) else d
    ms = re.search(r'^\s*scan_skip_dirs\s*:\s*\[([^\]]*)\]', txt, re.M)
    sks = [x.strip().strip("\"'") for x in (ms.group(1).split(",") if ms else ()) if x.strip().strip("\"'")]
    return {"index_dir": zk("projection", pk("index_dir", "00-index")), "staging_dir": zk("staging", "00-dropzone"), "exports_dir": zk("output", pk("exports_dir", "60-exports")), "system_dir": pk("system_dir", "90-system"), "scan_skip_dirs": sks}
def validate_base_spec(doc: Dict[str, Any], label: str = ".base") -> None:
    def _chk(node: Any, ctx: str) -> None:
        if isinstance(node, str) and node.strip(): return
        if not isinstance(node, dict) or not node or not (set(node) <= VALID_FILTER_OPS): raise ValueError(f"{ctx}: filters 须为非空字符串或 and/or/not 字典")
        for op, ch in node.items():
            if not isinstance(ch, list) or not ch: raise ValueError(f"{ctx}.{op}: 须为非空列表")
            for i, it in enumerate(ch): _chk(it, f"{ctx}.{op}[{i}]")
    if "filters" in doc: _chk(doc["filters"], f"{label}.filters")
    formulas, views = doc.get("formulas") or {}, doc.get("views")
    if not isinstance(views, list) or not views: raise ValueError(f"{label}.views 须为非空列表")
    for i, vw in enumerate(views):
        if vw.get("type") not in VALID_VIEW_TYPES or not str(vw.get("name") or "").strip(): raise ValueError(f"{label}.views[{i}] type 或 name 无效")
        if "filters" in vw: _chk(vw["filters"], f"{label}.views[{i}].filters")
        if (gb := vw.get("groupBy")) and (gb.get("direction") not in ("ASC", "DESC") or (str(gb.get("property", "")).startswith("formula.") and gb["property"][8:] not in formulas)): raise ValueError(f"{label}.views[{i}].groupBy 无效或引用未定义公式")
        if any(str(col).startswith("formula.") and str(col)[8:] not in formulas for col in (vw.get("order") or [])): raise ValueError(f"{label}.views[{i}] 引用未定义公式")
def validate_canvas_spec(doc: Dict[str, Any]) -> None:
    nodes, edges = doc.get("nodes"), doc.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list): raise ValueError("canvas 须包含 nodes 与 edges 数组")
    nids, eids = set(), set()
    for n in nodes:
        if not HEX16_RE.fullmatch(nid := str(n.get("id") or "")) or nid in nids or n.get("type") not in ("text", "file", "link", "group"): raise ValueError(f"非法或重复的 canvas 节点：{nid}")
        nids.add(nid)
    for e in edges:
        if not HEX16_RE.fullmatch(eid := str(e.get("id") or "")) or eid in eids or e.get("fromNode") not in nids or e.get("toNode") not in nids: raise ValueError(f"非法或悬空的 canvas 连线：{eid}")
        eids.add(eid)
def sync_bases(scope_root: Path, partitions: Dict[str, str], domain_title: str = "域工作台", fixed_dirs: Optional[Dict[str, Any]] = None) -> List[str]:
    _assert_writable()
    fd = fixed_dirs or {}
    idx_rel, sys_rel, ibx_rel, exp_rel = str(fd.get("index_dir") or "00-index").strip("/"), str(fd.get("system_dir") or "90-system").strip("/"), str(fd.get("staging_dir") or "00-dropzone").strip("/"), str(fd.get("exports_dir") or "60-exports").strip("/")
    sk_ex = [f'!file.path.contains("/{sd}/")' for sd in (fd.get("scan_skip_dirs") or ())]
    _safe_subpath(scope_root, idx_rel)
    sr, pending = scope_root.resolve(), []
    try: vault_prefix = sr.relative_to(sr.parents[1]).as_posix() if len(sr.parents) >= 2 else sr.name
    except (ValueError, IndexError): vault_prefix = sr.name
    prefs = list(dict.fromkeys([sr.name, vault_prefix])) if not sr.name.endswith("-data") else [vault_prefix]
    for idx, (otype, rel_dir) in enumerate(partitions.items(), 1):
        if not OTYPE_RE.fullmatch(str(otype)): raise ValueError(f"E_INVALID_OBJECT_TYPE: 非法对象类型名 {otype!r}")
        _safe_subpath(scope_root, rel_dir)
        rclean = str(rel_dir).strip().strip("/")
        p_flt: Any = {"or": [f'file.path.startsWith("{p}/{rclean}/")' for p in prefs]} if len(prefs) > 1 else f'file.path.startsWith("{prefs[0]}/{rclean}/")'
        doc = {"filters": {"and": [p_flt, *sk_ex, 'status != "retired"']}, "properties": {"note.id": {"displayName": "编号"}, "note.title": {"displayName": "标题"}, "note.status": {"displayName": "状态"}, "note.updated_at": {"displayName": "更新时间"}}, "views": [{"type": "table", "name": f"{otype} 按状态分组", "groupBy": {"property": "note.status", "direction": "ASC"}, "order": ["file.name", "note.title", "note.status", "note.updated_at"]}]}
        validate_base_spec(doc, otype)
        raw = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
        for rdst in (f"{rclean}/_index.base", f"{idx_rel}/{10 + idx:02d}-{otype}.base"):
            _safe_subpath(scope_root, rdst)
            pending.append((rdst, raw))
    m_in, m_ex = ({"or": [f'file.path.startsWith("{p}/")' for p in prefs]} if len(prefs) > 1 else f'file.path.startsWith("{prefs[0]}/")'), [f'!file.path.startsWith("{p}/{d}/")' for p in prefs for d in (sys_rel, ibx_rel, exp_rel)]
    master = {"filters": {"and": [m_in, *m_ex, *sk_ex, 'file.ext == "md"', 'status != "retired"']}, "views": [{"type": "table", "name": f"{domain_title}总览", "groupBy": {"property": "note.object_type", "direction": "ASC"}, "order": ["file.name", "note.title", "note.object_type", "note.status", "note.updated_at"]}]}
    h_in: Any = {"or": [f'file.inFolder("{p}/{idx_rel}")' for p in prefs]} if len(prefs) > 1 else f'file.inFolder("{prefs[0]}/{idx_rel}")'
    hub = {"filters": {"and": [h_in, 'file.ext == "base"', 'file.name != "00-工作台导航.base"']}, "formulas": {"入口": "link(file.path, file.basename)"}, "views": [{"type": "table", "name": "工作台导航", "order": ["formula.入口"]}]}
    for name, spec in (("01-总索引.base", master), ("00-工作台导航.base", hub)):
        validate_base_spec(spec, name)
        rdst = f"{idx_rel}/{name}"
        _safe_subpath(scope_root, rdst)
        pending.append((rdst, json.dumps(spec, ensure_ascii=False, indent=2) + "\n"))
    return [_awrite_fenced(scope_root, rdst, raw) for rdst, raw in pending]
def _extract_edge_ids(fm: str) -> List[str]:
    out, cur_k = [], ""
    for ln in fm.splitlines():
        if not (st := ln.strip()) or st.startswith("#"): continue
        if cur_k and ln.startswith((" ", "\t")) and st.startswith("- "):
            out.extend(_ID_VAL_RE.findall(st[2:]))
            continue
        cur_k = ""
        if ":" in st and not ln.startswith((" ", "\t")) and (kv := st.split(":", 1))[0].strip() in _EDGE_KEYS:
            cur_k = kv[0].strip()
            out.extend(_ID_VAL_RE.findall(kv[1]))
    return list(dict.fromkeys(out))
def build_canvas(scope_root: Path, out_rel: str = "", fixed_dirs: Optional[Dict[str, Any]] = None) -> str:
    _assert_writable()
    fd = fixed_dirs or {}
    idx_rel, sys_rel, ibx_rel, exp_rel = str(fd.get("index_dir") or "00-index").strip("/"), str(fd.get("system_dir") or "90-system").strip("/"), str(fd.get("staging_dir") or "00-dropzone").strip("/"), str(fd.get("exports_dir") or "60-exports").strip("/")
    sk_dirs = {"release", "10-origin", "20-assets", "30-slices", "40-figures", *(str(x) for x in (fd.get("scan_skip_dirs") or ()))}
    eff_out = out_rel.strip() if out_rel and out_rel.strip() else f"{idx_rel}/topology.canvas"
    _safe_subpath(scope_root, eff_out)
    nodes, edges, id_to_nid, col_x, row_y = [], [], {}, {}, {}
    for md in sorted(scope_root.rglob("*.md")):
        if md.is_symlink() or (rel := md.relative_to(scope_root).as_posix()).startswith((f"{ibx_rel}/", f"{sys_rel}/", f"{exp_rel}/", "00-dropzone/", "05-dropzone/", "90-system/", "60-exports/")) or any(p in sk_dirs for p in md.relative_to(scope_root).parts): continue
        txt = md.read_text("utf-8", errors="ignore").replace("\r\n", "\n")
        if not txt.startswith("---\n") or "\n---\n" not in txt[4:] or not (m_id := re.search(r'^id:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', (fm := txt[4:].split("\n---\n", 1)[0]), re.M)): continue
        cid, otype = m_id.group(1), (m_tp.group(1) if (m_tp := re.search(r'^object_type:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', fm, re.M)) else "card")
        x, y = col_x.setdefault(otype, len(col_x) * 380), row_y.get(otype, 0)
        row_y[otype] = y + 180
        nid = _hex16(f"node:{cid}")
        id_to_nid[cid] = (nid, fm)
        nodes.append({"id": nid, "type": "file", "file": rel, "x": x, "y": y, "width": 320, "height": 140})
    for cid, (nid, fm) in id_to_nid.items():
        for up in _extract_edge_ids(fm):
            if up in id_to_nid and up != cid: edges.append({"id": _hex16(f"edge:{up}->{cid}"), "fromNode": id_to_nid[up][0], "fromSide": "right", "toNode": nid, "toSide": "left", "toEnd": "arrow"})
    canvas = {"nodes": nodes, "edges": edges}
    validate_canvas_spec(canvas)
    return _awrite_fenced(scope_root, eff_out, json.dumps(canvas, ensure_ascii=False, indent=2) + "\n")
def encode_tag(term: str) -> str:
    wc = lambda c: (c.isalpha() or c.isdecimal()) and east_asian_width(c) != "F"
    esc = lambda s: "".join(c if wc(c) or c == "-" else f"_{ord(c):x}_" for c in s)
    if m := re.fullmatch(r"(STG|SCN|REQ):([\w-]{1,48})", term): return f"#候选-{m.group(1)}-{esc(m.group(2))}"
    return f"#{term}" if term and not term.isnumeric() and all(wc(c) or c in "_-" for c in term) else f"#关键词-{esc(term)}"
def _resolve_sroot_arg(raw_sr: str, dom_dir: Path) -> Path:
    ws, s, emap = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_dir.parent).resolve(), str(raw_sr or "").strip(), os.environ.get("GEWU_VOLUME_MAP", "").strip()
    cf, rt, vb = ws / ".runtime/volumes-config.json", ws / ".runtime", None
    dmd, ly = dom_dir / "DOMAIN.md", dom_dir / "schema/layout.yaml"
    head = dmd.read_text("utf-8", errors="ignore") if (dmd.is_file() and not dmd.is_symlink()) else ""
    ltxt = ly.read_text("utf-8", errors="ignore") if (ly.is_file() and not ly.is_symlink()) else ""
    did = m1.group(1) if (m1 := re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)) else dom_dir.name
    alias = m2.group(1) if (m2 := re.search(r'^(?:cli_alias|domain_alias):\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)) else did.lower()
    is_single = bool(re.search(r'^\s*scope_mode\s*:\s*["\']?singleton["\']?\s*$', head + "\n" + ltxt, re.M))
    if emap:
        try: mp = json.loads(emap)
        except json.JSONDecodeError as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 非法 JSON：{exc}") from exc
        if not isinstance(mp, dict) or ((hk := next((k for k in (did, "*") if k and k in mp), "")) and (not isinstance(mp[hk], str) or not mp[hk].strip())): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 结构或路径非法")
        if hk: vb = Path(mp[hk].strip()) if Path(mp[hk].strip()).is_absolute() else (ws / mp[hk].strip())
    if vb is None and ((rt.exists() and rt.is_symlink()) or cf.is_symlink()): raise ValueError("E_SYMLINK_REFUSED: volumes-config.json 禁止符号链接")
    if vb is None and cf.exists():
        try: obj = json.loads(cf.read_text("utf-8")) if cf.is_file() else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 损坏：{exc}") from exc
        if not isinstance(obj, dict) or ("volumes_dir" in obj and obj["volumes_dir"] is not None and not isinstance(obj["volumes_dir"], str)): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 结构非法")
        if vd := str(obj.get("volumes_dir") or "").strip(): vb = Path(vd) if Path(vd).is_absolute() else (ws / vd)
    vroot = vb if vb is not None else (ws / "volumes")
    if vroot.exists() and vroot.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
    if s.startswith("vol://"):
        if not (mv := re.match(r"^vol://([A-Za-z0-9_-]+)/([^/\\?#\s]+)/*$", s)) or len(sc := mv.group(2)) > 80 or sc[0] in (".", "_") or ".." in sc or re.search(r'[\\/:*?"<>|\x00-\x1f\s]', sc): raise ValueError(f"E_INVALID_SCOPE: 非法逻辑卷地址 {s!r}")
        if mv.group(1).casefold() not in {did.casefold(), alias.casefold(), dom_dir.name.casefold()}: raise ValueError(f"E_INVALID_SCOPE: 逻辑卷域不匹配 {s!r}")
        dvol = vroot.resolve() / f"{did}-data"
        out = dvol if is_single else (dvol / sc)
        if dvol.is_symlink() or out.is_symlink() or (not is_single and out.resolve().parent != dvol.resolve()): raise ValueError(f"E_BOUNDARY_ESCAPE: 逻辑卷作用域越界或含符号链接 {s!r}")
        return out.resolve()
    if not s or (out := (vroot.resolve().joinpath(*Path(s).parts[1:]) if (vb is not None and not Path(s).is_absolute() and Path(s).parts and Path(s).parts[0] == "volumes") else Path(s))).is_symlink(): raise ValueError("E_SYMLINK_REFUSED: scope_root 为空或禁止符号链接")
    return out.resolve()
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Obsidian Bases, JSON Canvas & tag helper")
    ap.add_argument("--domain-dir", default="")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_b = sub.add_parser("sync-bases")
    p_b.add_argument("--domain-dir", dest="sub_domain_dir", default="")
    p_b.add_argument("--scope-root", required=True)
    p_b.add_argument("--partitions-json", default="{}")
    p_c = sub.add_parser("build-canvas")
    p_c.add_argument("--domain-dir", dest="sub_domain_dir", default="")
    p_c.add_argument("--scope-root", required=True)
    p_c.add_argument("--out", default="")
    p_v = sub.add_parser("check-canvas")
    p_v.add_argument("file")
    p_t = sub.add_parser("tags")
    p_t.add_argument("terms", nargs="+")
    args = ap.parse_args(argv)
    dd = getattr(args, "sub_domain_dir", "") or args.domain_dir or os.environ.get("GEWU_CARTRIDGE_PATH") or ""
    dom_dir = Path(dd).resolve() if dd else Path(__file__).resolve().parents[1]
    try:
        fdirs = _read_fixed_dirs(dom_dir)
        if args.cmd == "sync-bases": res: Any = {"bases": sync_bases(_resolve_sroot_arg(args.scope_root, dom_dir), json.loads(args.partitions_json), fixed_dirs=fdirs)}
        elif args.cmd == "build-canvas": res = {"canvas": build_canvas(_resolve_sroot_arg(args.scope_root, dom_dir), args.out, fixed_dirs=fdirs)}
        elif args.cmd == "check-canvas":
            validate_canvas_spec(json.loads(Path(args.file).read_text("utf-8")))
            res = {"valid": True}
        else: res = {"tag_line": "标签: " + ", ".join(encode_tag(t) for t in args.terms)}
        sys.stdout.write(json.dumps({"ok": True, **res}, ensure_ascii=False) + "\n")
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        msg = re.sub(r"(?<![A-Za-z0-9_.-])/(?:Users|home|private|var/folders|tmp|Volumes|mnt|data)/[^\s\"'<>|]+|[A-Za-z]:\\[^\s\"'<>|]+", "<redacted-path>", str(exc))
        ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_OBSIDIAN_SYNC_ERROR"
        sys.stdout.write(json.dumps({"ok": False, "error_code": ec, "error": msg}, ensure_ascii=False) + "\n")
        return 2
if __name__ == "__main__": raise SystemExit(main())
