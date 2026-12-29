#!/usr/bin/env python3
# gewu-budget: std-ops
"""Out-of-box Obsidian Bases (.base) default kanban generator & validator from domain schema."""
from __future__ import annotations
import argparse, json, os, sys, tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Sequence, Tuple
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tool_sdk  # type: ignore
VALID_OPS, VALID_VIEWS = frozenset({"and", "or", "not"}), frozenset({"table", "cards", "list", "map", "kanban"})

def _strip_cmt(s: str) -> str:
    in_s = in_d = esc = False
    for i, ch in enumerate(s):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_d:
            esc = True
            continue
        if ch == "'" and not in_d: in_s = not in_s
        elif ch == '"' and not in_s: in_d = not in_d
        elif ch == "#" and not in_s and not in_d and (i == 0 or s[i - 1].isspace()): return s[:i].rstrip()
    return s.rstrip()
def _split_top(s: str, sep: str = ",") -> List[str]:
    out, cur, in_s, in_d, esc, depth = [], [], False, False, False, 0
    for ch in s:
        if esc:
            cur.append(ch)
            esc = False
            continue
        if ch == "\\" and in_d:
            cur.append(ch)
            esc = True
            continue
        if ch == "'" and not in_d: in_s = not in_s
        elif ch == '"' and not in_s: in_d = not in_d
        elif not in_s and not in_d:
            if ch in "[{": depth += 1
            elif ch in "]}": depth = max(0, depth - 1)
            elif ch == sep and depth == 0:
                out.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    if "".join(cur).strip(): out.append("".join(cur).strip())
    return out
def _split_kv(s: str) -> Optional[Tuple[str, str]]:
    in_s = in_d = esc = False
    for i, ch in enumerate(s):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_d:
            esc = True
            continue
        if ch == "'" and not in_d: in_s = not in_s
        elif ch == '"' and not in_s: in_d = not in_d
        elif ch == ":" and not in_s and not in_d and (i + 1 == len(s) or s[i + 1].isspace()):
            return s[:i].strip().strip("\"'"), s[i + 1:].strip()
    return None
def _pval(v: str) -> Any:
    if not v: return ""
    if v.startswith("[") and v.endswith("]"): return [_pval(x) for x in _split_top(v[1:-1])] if v[1:-1].strip() else []
    if v.startswith("{") and v.endswith("}"): return {kv[0]: _pval(kv[1]) for it in _split_top(v[1:-1]) if (kv := _split_kv(it))}
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")): return v[1:-1]
    return True if v == "true" else (False if v == "false" else (None if v in ("null", "~") else v))
def _parse_yaml(raw: str) -> Dict[str, Any]:
    rows = [(len(c) - len(c.lstrip(" ")), c.lstrip(" ")) for ln in raw.replace("\r\n", "\n").splitlines() if (c := _strip_cmt(ln)).strip() and not c.lstrip().startswith("#")]
    root: Dict[str, Any] = {}
    stk: List[Tuple[int, Any]] = [(-1, root)]
    for idx, (ind, s) in enumerate(rows):
        while len(stk) > 1 and ind <= stk[-1][0]: stk.pop()
        cur, nxt = stk[-1][1], (rows[idx + 1] if idx + 1 < len(rows) else (-1, ""))
        if isinstance(cur, list) and (s == "-" or s.startswith("- ")):
            rest = s[1:].strip()
            if kv := _split_kv(rest):
                d: Dict[str, Any] = {}
                cur.append(d)
                stk.append((ind + 1, d))
                if kv[1]: d[kv[0]] = _pval(kv[1])
                elif nxt[0] > ind:
                    sub: Any = [] if nxt[1].startswith("-") else {}
                    d[kv[0]] = sub
                    stk.append((ind + 1, sub))
            elif rest: cur.append(_pval(rest))
        elif isinstance(cur, dict) and (kv := _split_kv(s)):
            if kv[1]: cur[kv[0]] = _pval(kv[1])
            elif nxt[0] > ind or (nxt[0] == ind and nxt[1].startswith("-")):
                sub = [] if nxt[1].startswith("-") else {}
                cur[kv[0]] = sub
                stk.append((ind - 1 if nxt[0] == ind else ind, sub))
            else: cur[kv[0]] = ""
    return root
def _awrite(root: Path, rel: str, txt: str) -> str:
    s = str(rel or "").strip().strip("/")
    pp = PurePosixPath(s)
    if not s or "\\" in rel or ":" in rel or pp.is_absolute() or any(p in ("", ".", "..") for p in pp.parts): raise ValueError(f"E_BOUNDARY_ESCAPE: 非法路径 {rel!r}")
    dst = tool_sdk.within_fence(root, root / s)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.parent.is_symlink(): raise ValueError(f"E_SYMLINK_REFUSED: 拒绝写入符号链接 {rel!r}")
    fd, tmp = tempfile.mkstemp(prefix=".gw-kb-", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(txt.encode("utf-8"))
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
        return dst.relative_to(root).as_posix()
    except BaseException:
        (os.unlink(tmp) if os.path.exists(tmp) else None)
        raise
def validate_base_spec(doc: Dict[str, Any], lbl: str = ".base") -> None:
    def _cf(n: Any, c: str) -> None:
        if isinstance(n, str) and n.strip(): return
        if not isinstance(n, dict) or not n or not (set(n) <= VALID_OPS): raise ValueError(f"E_INVALID_BASE_SPEC: {c} 非法")
        for op, ch in n.items():
            if not isinstance(ch, list) or not ch: raise ValueError(f"E_INVALID_BASE_SPEC: {c}.{op} 须为非空列表")
            for it in ch: _cf(it, f"{c}.{op}")
    if "filters" in doc: _cf(doc["filters"], f"{lbl}.filters")
    fms, vws = doc.get("formulas") or {}, doc.get("views")
    if not isinstance(vws, list) or not vws: raise ValueError(f"E_INVALID_BASE_SPEC: {lbl}.views 不能为空")
    for vw in vws:
        if vw.get("type") not in VALID_VIEWS or not str(vw.get("name") or "").strip(): raise ValueError(f"E_INVALID_BASE_SPEC: {lbl} 视图非法")
        if "filters" in vw: _cf(vw["filters"], f"{lbl}.view.filters")
        if (gb := vw.get("groupBy")) and (gb.get("direction") not in ("ASC", "DESC") or (str(gb.get("property", "")).startswith("formula.") and gb["property"][8:] not in fms)): raise ValueError(f"E_INVALID_BASE_SPEC: {lbl}.groupBy 非法")

def build_kanban_plan(scope_root: Path, scope_id: str, dcfg: Dict[str, Any], lcfg: Dict[str, Any], mcfg: Dict[str, Any], proj_override: str = "") -> List[Tuple[str, Dict[str, Any]]]:
    zones = {str(k).strip("/"): dict(v) for k, v in (lcfg.get("zones") or {}).items() if isinstance(v, dict) and str(k).strip("/")}
    pdir = proj_override.strip("/") or next((k for k, v in zones.items() if v.get("kind") == "projection" and not v.get("path_glob")), "")
    if not pdir: return []
    did, sdir = str(dcfg.get("domain_id") or "Domain"), str(lcfg.get("system_dir") or "").strip("/")
    is_sng = scope_root.name == f"{did}-data"
    prefs = [f"{did}-data"] if is_sng else [scope_id, f"{did}-data/{scope_id}"]
    pf_in = lambda sub="": (f'file.path.startsWith("{prefs[0]}/{sub}")' if sub else f'file.path.startsWith("{prefs[0]}/")') if is_sng else {"or": [f'file.path.startsWith("{p}/{sub}")' if sub else f'file.path.startsWith("{p}/")' for p in prefs]}
    zex = [f'!file.path.startsWith("{p}/{sdir}/")' for p in (prefs if sdir else ())] + ([f'!file.path.startsWith("{sdir}/")'] if (is_sng and sdir) else [])
    for zk, zv in zones.items():
        pg = str(zv.get("path_glob") or "").strip("/")
        zex.extend([f'!file.path.contains("/{PurePosixPath(pg).name}/")'] if (pg and "*" not in PurePosixPath(pg).name) else ([*(f'!file.path.startsWith("{p}/{zk}/")' for p in prefs), *([f'!file.path.startsWith("{zk}/")'] if is_sng else [])]))
    sks = {"release", "reviews", *(str(x).strip("/") for x in (lcfg.get("scan_skip_dirs") or []) if str(x).strip("/"))}
    sk_ex, zex = [f'!file.path.contains("/{sd}/")' for sd in sorted(sks) if sd not in ("_shadows", "_rehearsals", ".git", ".obsidian")], list(dict.fromkeys(zex))
    pmap = {str(k): str(v).strip("/") for k, v in (lcfg.get("partitions") or {}).items() if str(v).strip("/")}
    objs = {str(k): dict(v) for k, v in (mcfg.get("objects") or {}).items() if isinstance(v, dict)}
    dgrp: Dict[str, List[str]] = {}
    for ot, sp in objs.items():
        for d in dict.fromkeys([pmap.get(str(sp.get("partition") or ot), str(sp.get("dir") or "")).strip("/"), *(str(x).strip("/") for x in (sp.get("scan_dirs") or []))]):
            if d: dgrp.setdefault(d, []).append(ot)
    shared, done_p, plan = {k: v for k, v in dgrp.items() if len(v) > 1}, set(), []
    base_props = {"note.id": {"displayName": "编号"}, "note.title": {"displayName": "标题"}, "note.object_type": {"displayName": "类型"}, "note.status": {"displayName": "状态"}, "note.updated_at": {"displayName": "更新时间"}}
    for i, (ot, sp) in enumerate(objs.items(), 1):
        rd = pmap.get(str(sp.get("partition") or ot), str(sp.get("dir") or "")).strip("/")
        if not rd: continue
        ic = dict(sp.get("index_columns") or {}) if isinstance(sp.get("index_columns"), dict) else {}
        r_flt: Any = ({"or": [f'file.path.startsWith("{rd}/")', pf_in(f"{rd}/")]} if is_sng else pf_in(f"{rd}/"))
        s_flt: Any = ('file.ext == "md"' if is_sng else pf_in())
        flt = [s_flt, *zex, *sk_ex, f'object_type == "{ot}"', 'status != "retired"'] if sp.get("scan_dirs") else [r_flt, *sk_ex, f'object_type == "{ot}"', 'status != "retired"']
        bdoc = {"filters": {"and": flt}, "properties": {**{k: v for k, v in base_props.items() if k != "note.object_type"}, **{f"note.{k}": {"displayName": str(v)} for k, v in ic.items()}}, "views": [{"type": "table", "name": str(sp.get("index_view_name") or f"{ot} 按状态分组"), "groupBy": {"property": "note.status", "direction": "ASC"}, "order": ["file.name", "note.title", *(f"note.{k}" for k in ic), "note.status", "note.updated_at"]}]}
        if rd not in done_p:
            done_p.add(rd)
            plan.append((f"{rd}/_index.base", {"filters": {"and": [r_flt, *sk_ex, {"or": [f'object_type == "{x}"' for x in shared[rd]]}, 'status != "retired"']}, "properties": base_props, "views": [{"type": "table", "name": f"{rd} 按类型分组", "groupBy": {"property": "note.object_type", "direction": "ASC"}, "order": ["file.name", "note.title", "note.object_type", "note.status", "note.updated_at"]}]} if rd in shared else bdoc))
        plan.append((f"{pdir}/{10 + i:02d}-{ot}.base", bdoc))
    nav_fn, nav_in = "00-工作台导航.base", ({"or": [f'file.inFolder("{pdir}")', f'file.inFolder("{prefs[0]}/{pdir}")']} if is_sng else {"or": [f'file.inFolder("{p}/{pdir}")' for p in prefs]})
    all_in = ([*zex, *sk_ex, 'file.ext == "md"', 'status != "retired"'] if is_sng else [pf_in(), *zex, *sk_ex, 'file.ext == "md"', 'status != "retired"'])
    plan.extend([(f"{pdir}/{nav_fn}", {"filters": {"and": [nav_in, 'file.ext == "base"', f'file.name != "{nav_fn}"']}, "formulas": {"入口": "link(file.path, file.basename)"}, "views": [{"type": "table", "name": "工作台导航", "order": ["formula.入口"], "sort": [{"property": "file.name", "direction": "ASC"}]}]}), (f"{pdir}/01-总索引.base", {"filters": {"and": all_in}, "properties": base_props, "views": [{"type": "table", "name": f"{scope_id} 总览", "groupBy": {"property": "note.object_type", "direction": "ASC"}, "order": ["file.name", "note.title", "note.object_type", "note.status", "note.updated_at"]}]})])
    return plan

def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Out-of-box Obsidian Bases (.base) default kanban generator & checker")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for nm in ("sync", "check"):
        p = sub.add_parser(nm)
        p.add_argument("--domain-dir", default="")
        p.add_argument("--scope", default="")
        p.add_argument("--scope-root", default="")
        p.add_argument("--projection-dir", default="")
        (p.add_argument("--only-missing", action="store_true") if nm == "sync" else None)
    args = ap.parse_args(argv)
    dom_dir = Path(args.domain_dir or os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1]).resolve()
    try:
        dmd, ly, my = dom_dir / "DOMAIN.md", dom_dir / "schema/layout.yaml", dom_dir / "schema/meta.yaml"
        if any(p.is_symlink() for p in (dmd, ly, my)): raise ValueError("E_SYMLINK_REFUSED: 契约禁止符号链接")
        rd = dmd.read_text("utf-8", errors="ignore").replace("\r\n", "\n") if dmd.is_file() else ""
        dcfg, lcfg, mcfg = {"domain_id": dom_dir.name, **(_parse_yaml(rd[4:rd.find("\n---\n", 4)]) if (rd.startswith("---\n") and "\n---\n" in rd[4:]) else {})}, (_parse_yaml(ly.read_text("utf-8")) if ly.is_file() else {}), (_parse_yaml(my.read_text("utf-8")) if my.is_file() else {})
        sr, sc = ((Path(args.scope_root).resolve(), ("default" if str(lcfg.get("scope_mode") or "") == "singleton" else Path(args.scope_root).name)) if (args.scope_root and not (Path(args.scope_root).is_symlink() and (_ for _ in ()).throw(ValueError("E_SYMLINK_REFUSED: scope_root 禁止符号链接")))) else tool_sdk.resolve_scope_root(dom_dir, args.scope)[:2])
        plan = build_kanban_plan(sr, sc, dcfg, lcfg, mcfg, args.projection_dir)
        [validate_base_spec(sp, r) for r, sp in plan]
        if args.cmd == "sync":
            tool_sdk.assert_writable()
            wr = [_awrite(sr, r, json.dumps(sp, ensure_ascii=False, indent=2) + "\n") for r, sp in plan if not (args.only_missing and tool_sdk.within_fence(sr, sr / r).exists())]
            sys.stdout.write(json.dumps({"ok": True, "action": "sync", "scope": sc, "count": len(wr), "written": wr}, ensure_ascii=False) + "\n")
            return 0
        chk = [bp.relative_to(sr).as_posix() for bp in (sorted(sr.rglob("*.base")) if sr.is_dir() else ()) if not (bp.is_symlink() and (_ for _ in ()).throw(ValueError("E_SYMLINK_REFUSED: 看板禁止符号链接"))) and validate_base_spec(json.loads(bp.read_text("utf-8")), bp.name) is None]
        sys.stdout.write(json.dumps({"ok": True, "action": "check", "scope": sc, "valid": True, "checked": chk, "missing_defaults": [r for r, _ in plan if not (sr / r).is_file()]}, ensure_ascii=False) + "\n")
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        msg = tool_sdk.redact_paths(str(exc), domain_id=dom_dir.name)
        sys.stdout.write(json.dumps({"ok": False, "error_code": (msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_BASE_KANBAN_ERROR"), "error": msg}, ensure_ascii=False) + "\n")
        return 2
if __name__ == "__main__": raise SystemExit(main())
