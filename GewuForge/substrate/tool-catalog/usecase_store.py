#!/usr/bin/env python3
# gewu-budget: std-ops
"""Out-of-box usecase playbook manager (<Domain>/usecases/): list | get | match | upsert | retire | delete | sync | refresh-firmware | audit."""
from __future__ import annotations
from datetime import date
import argparse, contextlib, hashlib, json, os, re, sys, tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

_ID_RE, _VALID_ST, _ALL_SUBS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{1,63}$"), ("candidate", "verified", "obsolete"), ("candidates", "_candidates", "inactive", "_inactive")
_BUCKET_BY_STATUS, _STATUS_BY_BUCKET = {"verified": "", "candidate": "candidates", "obsolete": "inactive"}, {"candidates": "candidate", "_candidates": "candidate", "inactive": "obsolete", "_inactive": "obsolete"}
_IDX_S, _IDX_E = "<!-- forge:usecase-index -->", "<!-- /forge:usecase-index -->"


def _assert_writable() -> None:
    if os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() == "ro": raise ValueError("E_READONLY_MOUNT: 只读挂载模式（ro）禁止修改域路书")


def _dom_id(dom_dir: Path) -> str:
    dmd = dom_dir / "DOMAIN.md"
    m = re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', dmd.read_text("utf-8", errors="ignore")[:1024], re.M) if (dmd.is_file() and not dmd.is_symlink()) else None
    return m.group(1) if m else dom_dir.name


def _cur_fw_meta(dom_dir: Path) -> Tuple[str, str]:
    mf = dom_dir / "runtime/substrate-manifest.json"
    if not mf.is_file() or mf.is_symlink(): return "", ""
    try:
        obj = json.loads(mf.read_text("utf-8-sig")) or {}
        fm, sver = obj.get("files"), str(obj.get("substrate_version") or "").strip()
        sha = hashlib.sha256(json.dumps({str(k): str(v)[:16] for k, v in fm.items()}, sort_keys=True).encode("utf-8")).hexdigest()[:16] if (isinstance(fm, dict) and fm) else ""
        return sha, sver
    except (OSError, json.JSONDecodeError):
        return "", ""


def _cur_fw(dom_dir: Path) -> str: return _cur_fw_meta(dom_dir)[0]
def _maj_ver(ver: str) -> str: return m.group(1) if (m := re.match(r"^v?(\d+)(?:\.\d+)*", str(ver or "").strip())) else ""


@contextlib.contextmanager
def _uc_lock(uc_dir: Path) -> Iterator[None]:
    if uc_dir.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: usecases 目录禁止符号链接")
    uc_dir.mkdir(parents=True, exist_ok=True)
    lp = uc_dir / ".usecase.lock"
    if lp.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: usecases 锁文件禁止符号链接")
    with lp.open("a+b") as fp:
        if os.name == "nt":
            import msvcrt
            if fp.seek(0, os.SEEK_END) == 0:
                fp.write(b"\x00")
                fp.flush()
            lk = lambda a: (fp.seek(0), msvcrt.locking(fp.fileno(), a, 1))
            lk(msvcrt.LK_LOCK)
            rel = lambda: lk(msvcrt.LK_UNLCK)
        else:
            import fcntl
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
            rel = lambda: fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
        try: yield
        finally: rel()


def _atomic_write(p: Path, txt: str) -> None:
    if p.is_symlink() or p.parent.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: 路书目录或文件禁止符号链接")
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".uc-", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(txt)
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError): os.unlink(tmp)
        raise


def _read_body_file(raw_bf: str) -> str:
    if raw_bf == "-": return sys.stdin.read()
    bf = Path(raw_bf)
    bf_abs = bf if bf.is_absolute() else (Path.cwd() / bf)
    if bf.is_symlink() or bf_abs.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: --body-file 禁止使用符号链接")
    if ws_env := os.environ.get("GEWU_WORKSPACE_ROOT", "").strip():
        ws_real, bf_real = Path(os.path.realpath(ws_env)), Path(os.path.realpath(bf_abs))
        alw = {ws_real, Path(os.path.realpath(tempfile.gettempdir()))} | ({Path(os.path.realpath("/tmp"))} if os.path.exists("/tmp") else set())
        if not any(bf_real == r or r in bf_real.parents for r in alw): raise ValueError("E_BOUNDARY_ESCAPE: --body-file 越出工作区或系统临时目录围栏")
        with contextlib.suppress(ValueError):
            cur = Path(ws_env)
            for pt in bf_abs.relative_to(cur).parts:
                cur = cur / pt
                if cur.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: --body-file 路径包含符号链接")
    if not bf_abs.is_file(): raise ValueError(f"E_FILE_NOT_FOUND: 未找到 --body-file 文件：{raw_bf}")
    return bf_abs.read_text("utf-8")


def _prune_empty_buckets(uc_dir: Path) -> None:
    for sub in _ALL_SUBS:
        bd = uc_dir / sub
        if bd.is_dir() and not bd.is_symlink() and not any(bd.iterdir()):
            with contextlib.suppress(OSError): bd.rmdir()


def _norm_md(dom_dir: Path, txt: str) -> str:
    tdir = (dom_dir / "tools") if (dom_dir / "tools/md_style.py").is_file() else Path(__file__).resolve().parent
    if not (tdir / "md_style.py").is_file() or (tdir / "md_style.py").is_symlink(): return txt
    tstr = str(tdir.resolve())
    added = tstr not in sys.path
    if added: sys.path.insert(0, tstr)
    try:
        import md_style  # type: ignore[import-not-found]
        return str(md_style.normalize_text(txt))
    finally:
        if added and tstr in sys.path: sys.path.remove(tstr)


def _redact(txt: str, dom_dir: Path) -> str:
    s = txt
    for c in {str(dom_dir.parent), os.path.realpath(dom_dir.parent), os.path.expanduser("~")}:
        if c and len(c) > 3 and c in s: s = s.replace(c, "<workspace>")
    return re.sub(r"(?<![A-Za-z0-9_.-])/(?:Users|home|private|var/folders|tmp|Volumes|mnt|data)/[^\s\"'<>|]+", "<redacted-path>", s)


def _unq(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        with contextlib.suppress(json.JSONDecodeError): return str(json.loads(s))
    return s.strip("\"'")


def _iter_uc_files(uc_dir: Path) -> List[Path]:
    if not uc_dir.is_dir() or uc_dir.is_symlink(): return []
    roots = [uc_dir, *(uc_dir / s for s in _ALL_SUBS if (uc_dir / s).is_dir() and not (uc_dir / s).is_symlink())]
    return [p for r in roots for p in sorted(r.glob("*.md")) if p.name.lower() != "readme.md" and not p.is_symlink()]


def _target_path_for_status(uc_dir: Path, cid: str, st: str) -> Path:
    bkt = _BUCKET_BY_STATUS.get(st, "")
    return (uc_dir / bkt / f"{cid}.md") if bkt else (uc_dir / f"{cid}.md")


def _parse_uc(path: Path, uc_dir: Path) -> Dict[str, Any]:
    raw = path.read_text("utf-8", errors="replace").replace("\r\n", "\n")
    fm, body = {}, raw
    if raw.startswith("---\n") and "\n---\n" in raw[4:]:
        ei = raw.find("\n---\n", 4)
        htxt, body, ck = raw[4:ei], raw[ei + 5 :], ""
        for ln in htxt.splitlines():
            st_ln = ln.strip()
            if not st_ln or st_ln.startswith("#"): continue
            if ck and st_ln.startswith("- "):
                fm.setdefault(ck, []).append(_unq(st_ln[2:]))
                continue
            ck = ""
            if ":" not in st_ln: continue
            k, v = (x.strip() for x in st_ln.split(":", 1))
            if not v: fm[k], ck = [], k
            elif v.startswith("[") and v.endswith("]"):
                try:
                    arr = json.loads(v)
                    fm[k] = [str(x).strip() for x in arr if str(x).strip()] if isinstance(arr, list) else [_unq(v)]
                except json.JSONDecodeError:
                    fm[k] = [_unq(x) for x in v[1:-1].split(",") if _unq(x)]
            else: fm[k] = _unq(v)
    h1 = next((re.sub(r"^UC-[A-Za-z0-9-]+\s*[·:：-]\s*", "", l.strip()[2:]).strip() for l in body.splitlines() if l.strip().startswith("# ")), "")
    tgs = fm.get("tags") or []
    tgs = [t.strip() for t in re.split(r"[,，;；]+", tgs) if t.strip()] if isinstance(tgs, str) else tgs
    inf_st = _STATUS_BY_BUCKET.get(path.parent.name, "verified")
    st = str(fm.get("status") or inf_st).strip().lower()
    return {"uc_id": str(fm.get("uc_id") or path.stem).strip(), "file_name": path.name, "rel_path": path.relative_to(uc_dir).as_posix(), "title": str(fm.get("title") or h1 or path.stem).strip(), "status": (st if st in _VALID_ST else inf_st), "bound_firmware_sha16": str(fm.get("bound_firmware_sha16") or "").strip()[:16], "bound_substrate_version": str(fm.get("bound_substrate_version") or "").strip(), "strict_firmware_lock": str(fm.get("strict_firmware_lock") or "").strip().lower() in ("true", "1", "yes"), "last_verified_at": str(fm.get("last_verified_at") or fm.get("updated") or "").strip(), "scenarios": str(fm.get("scenarios") or "").strip(), "tags": [str(t) for t in tgs if str(t).strip()], "updated": str(fm.get("updated") or "").strip(), "updated_by": str(fm.get("updated_by") or "Agent").strip(), "body": body.strip()}


def _annotate_fw(c: Dict[str, Any], cur_fw: str, cur_ver: str) -> Dict[str, Any]:
    drifted = bool(cur_fw and c.get("bound_firmware_sha16") and c["bound_firmware_sha16"] != cur_fw)
    bmaj, cmaj = _maj_ver(str(c.get("bound_substrate_version") or "")), _maj_ver(cur_ver)
    return {**c, "firmware_drifted": drifted, "stale_firmware": bool((bmaj and cmaj and bmaj != cmaj) or (drifted and c.get("strict_firmware_lock")))}


def _format_uc_md(c: Dict[str, Any]) -> str:
    jd = lambda v: json.dumps(v, ensure_ascii=False)
    opt = ([f"bound_substrate_version: {jd(c['bound_substrate_version'])}"] if c.get("bound_substrate_version") else []) + (["strict_firmware_lock: true"] if c.get("strict_firmware_lock") else [])
    lns = ["---", 'doc_type: "usecase"', f"uc_id: {jd(c['uc_id'])}", f"title: {jd(c['title'])}", f"status: {jd(c['status'])}", f"bound_firmware_sha16: {jd(c['bound_firmware_sha16'])}", *opt, f"last_verified_at: {jd(c['last_verified_at'])}", f"scenarios: {jd(c['scenarios'])}", f"tags: {jd(c['tags'])}", f"updated: {jd(c['updated'])}", f"updated_by: {jd(c['updated_by'])}", "---", "", c["body"]]
    return "\n".join(lns) + "\n"


def _reconcile_buckets(uc_dir: Path) -> None:
    if not uc_dir.is_dir() or uc_dir.is_symlink(): return
    for p in _iter_uc_files(uc_dir):
        exp_p = _target_path_for_status(uc_dir, p.stem, _parse_uc(p, uc_dir)["status"])
        if exp_p.resolve() != p.resolve():
            if exp_p.is_symlink() or exp_p.parent.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: 路书分桶目录禁止符号链接")
            exp_p.parent.mkdir(parents=True, exist_ok=True)
            p.unlink() if exp_p.is_file() else os.replace(p, exp_p)
    _prune_empty_buckets(uc_dir)


def _scan(uc_dir: Path, cur_fw: str = "", cur_ver: str = "") -> List[Dict[str, Any]]:
    return [_annotate_fw(c, cur_fw, cur_ver) for c in sorted((_parse_uc(p, uc_dir) for p in _iter_uc_files(uc_dir)), key=lambda x: (x["uc_id"], x["rel_path"]))]


def sync_readme(dom_dir: Path, uc_dir: Path, *, _locked: bool = False) -> Dict[str, Any]:
    _assert_writable()
    if uc_dir.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: usecases 目录禁止符号链接")
    if not _locked:
        with _uc_lock(uc_dir): return sync_readme(dom_dir, uc_dir, _locked=True)
    uc_dir.mkdir(parents=True, exist_ok=True)
    _reconcile_buckets(uc_dir)
    cur_fw, cur_ver = _cur_fw_meta(dom_dir)
    cards = _scan(uc_dir, cur_fw, cur_ver)
    rows = [_IDX_S, "| 路书编号 | 标题 | 状态 | 绑定固件 | 适用触发信号 | 标签 | 最近更新 |", "| :--- | :--- | :---: | :---: | :--- | :--- | :--- |"]
    for c in cards:
        ts = ", ".join(f"`{t}`" for t in c["tags"]) if c["tags"] else "-"
        sfx = "(stale)" if c["stale_firmware"] else ("(drifted)" if c["firmware_drifted"] else "")
        fw = f"`{c['bound_firmware_sha16']}`{sfx}" if c["bound_firmware_sha16"] else "-"
        rows.append(f"| `{c['uc_id']}` | [{c['title']}]({c['rel_path']}) | `{c['status']}` | {fw} | {c['scenarios'] or '-'} | {ts} | {c['updated'] or '-'} |")
    rows.append(_IDX_E)
    tbl, rp, did = "\n".join(rows), uc_dir / "README.md", _dom_id(dom_dir)
    if rp.is_file() and not rp.is_symlink() and _IDX_S in rp.read_text("utf-8") and _IDX_E in rp.read_text("utf-8"):
        old_r = rp.read_text("utf-8")
        old_r = old_r.replace("# domain_pkg 实战路书索引", f"# {did} 实战路书索引", 1) if did != "domain_pkg" else old_r
        txt = old_r.split(_IDX_S, 1)[0] + tbl + old_r.split(_IDX_E, 1)[1]
    else:
        txt = f"# {did} 实战路书索引\n\n> [!abstract] 沉淀本域真实任务中的高频踩坑对策与最短命令序列（免 `SYS` 工单持续维护，域升级时自动保留）。\n\n## 1. 路书清单\n\n{tbl}\n"
    _atomic_write(rp, _norm_md(dom_dir, txt))
    return {"count": len(cards), "readme": "usecases/README.md"}


def _resolve(uc_dir: Path, raw_id: str) -> Tuple[str, Path]:
    if uc_dir.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: usecases 目录禁止符号链接")
    cid = re.sub(r"_+", "-", (raw_id or "").strip().removesuffix(".md"))
    if not _ID_RE.fullmatch(cid) or cid.lower() == "readme": raise ValueError("非法的路书编号（须使用字母、数字与连字符 '-'，如 UC-02-topic）")
    for cand in (uc_dir / f"{cid}.md", *(uc_dir / sub / f"{cid}.md" for sub in _ALL_SUBS)):
        if cand.is_symlink(): raise ValueError("E_SYMLINK_REFUSED: 路书路径越界或包含符号链接")
        if cand.is_file(): return cid, cand
    low = cid.lower()
    ms = [p for p in _iter_uc_files(uc_dir) if p.stem.lower() == low or p.stem.lower().startswith(low + "-")]
    return (ms[0].stem, ms[0]) if len(ms) == 1 else (cid, uc_dir / f"{cid}.md")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Domain usecase playbook CRUD & lifecycle sync tool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for sc in ("list", "sync", "audit", "refresh-firmware"):
        ps = sub.add_parser(sc)
        ps.add_argument("--domain-dir")
        if sc == "list": ps.add_argument("--include-obsolete", action="store_true")
        elif sc == "refresh-firmware":
            ps.add_argument("--id", default="")
            ps.add_argument("--by", default="Agent")
    for sc in ("get", "delete", "retire"):
        p = sub.add_parser(sc)
        p.add_argument("--id", required=True)
        p.add_argument("--domain-dir")
        if sc == "retire": p.add_argument("--by", default="Agent")
    pm = sub.add_parser("match")
    for fl, kw in (("--query", dict(required=True)), ("--top-k", dict(type=int, default=3)), ("--include-candidates", dict(action="store_true")), ("--include-obsolete", dict(action="store_true")), ("--domain-dir", {})):
        pm.add_argument(fl, **kw)
    pu = sub.add_parser("upsert")
    for fl, kw in (("--id", dict(required=True)), ("--title", dict(default="")), ("--scenarios", dict(default="")), ("--tags", dict(default="")), ("--status", dict(choices=_VALID_ST, default="")), ("--bound-firmware", dict(default="")), ("--bound-substrate-version", dict(default="")), ("--strict-firmware-lock", dict(action="store_true")), ("--by", dict(default="Agent")), ("--body", {}), ("--body-file", {}), ("--domain-dir", {})):
        pu.add_argument(fl, **kw)

    args = ap.parse_args(argv)
    dom_dir = Path(args.domain_dir or os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1]).resolve()
    uc_dir, (cur_fw, cur_ver) = dom_dir / "usecases", _cur_fw_meta(dom_dir)
    try:
        if args.cmd in ("sync", "upsert", "retire", "delete", "refresh-firmware"): _assert_writable()
        if args.cmd == "sync": res: Any = sync_readme(dom_dir, uc_dir)
        elif args.cmd == "audit":
            ac, seen_num = _scan(uc_dir, cur_fw, cur_ver), {}
            for c in ac:
                if c["status"] != "obsolete" and (m_n := re.match(r"^(UC-\d+)\b", c["uc_id"], re.I)): seen_num.setdefault(m_n.group(1).upper(), []).append(c["uc_id"])
            res = {"current_firmware_sha16": cur_fw, "current_substrate_version": cur_ver, "total": len(ac), "verified": [c["uc_id"] for c in ac if c["status"] == "verified"], "candidates": [c["uc_id"] for c in ac if c["status"] == "candidate"], "obsolete": [c["uc_id"] for c in ac if c["status"] == "obsolete"], "firmware_drifted": [c["uc_id"] for c in ac if c["firmware_drifted"] and c["status"] != "obsolete"], "stale_firmware": [c["uc_id"] for c in ac if c["stale_firmware"] and c["status"] != "obsolete"], "unbound_firmware": [c["uc_id"] for c in ac if not c["bound_firmware_sha16"] and c["status"] != "obsolete"], "duplicate_prefixes": {k: v for k, v in seen_num.items() if len(v) > 1}}
        elif args.cmd == "list":
            ac = _scan(uc_dir, cur_fw, cur_ver)
            vis = ac if getattr(args, "include_obsolete", False) else [c for c in ac if c["status"] != "obsolete"]
            res = {"count": len(vis), "current_firmware_sha16": cur_fw, "current_substrate_version": cur_ver, "hidden_obsolete": len(ac) - len(vis), "usecases": [{k: v for k, v in c.items() if k != "body"} for c in vis]}
        elif args.cmd == "get":
            _, tp = _resolve(uc_dir, args.id)
            if not tp.is_file(): raise ValueError(f"未找到路书：{args.id}")
            res = _annotate_fw(_parse_uc(tp, uc_dir), cur_fw, cur_ver)
        elif args.cmd == "match":
            qs, pool = [t.lower() for t in re.split(r"[\s,;，；/|]+", args.query.strip()) if t.strip()], _scan(uc_dir, cur_fw, cur_ver)
            act = pool if args.include_obsolete else ([c for c in pool if c["status"] != "obsolete" and not c["stale_firmware"]] if args.include_candidates else [c for c in pool if c["status"] == "verified" and not c["stale_firmware"]])
            sc = sorted([(-(sum(5 for q in qs if q in (c["uc_id"] + " " + c["title"] + " " + c["scenarios"] + " " + " ".join(c["tags"])).lower()) + sum(2 for q in qs if q in c["body"].lower()) or (1 if not qs else 0)), c["uc_id"], c) for c in act])
            res = {"query": args.query, "current_firmware_sha16": cur_fw, "current_substrate_version": cur_ver, "filtered_out_count": len(pool) - len(act), "hits": [{**c, "score": -s} for s, _, c in sc if -s > 0][: max(1, args.top_k)]}
        elif args.cmd == "refresh-firmware":
            with _uc_lock(uc_dir):
                _reconcile_buckets(uc_dir)
                td, refreshed, tgt_id = date.today().isoformat(), [], (re.sub(r"_+", "-", args.id.strip().removesuffix(".md")) if args.id.strip() else "")
                for p in _iter_uc_files(uc_dir):
                    c = _parse_uc(p, uc_dir)
                    if (tgt_id and c["uc_id"] != tgt_id) or (not tgt_id and c["status"] != "verified"): continue
                    c.update({"bound_firmware_sha16": cur_fw or c["bound_firmware_sha16"], "bound_substrate_version": cur_ver or c["bound_substrate_version"], "last_verified_at": td})
                    dst_p = _target_path_for_status(uc_dir, c["uc_id"], c["status"])
                    _atomic_write(dst_p, _norm_md(dom_dir, _format_uc_md(c)))
                    if p.is_file() and p.resolve() != dst_p.resolve(): p.unlink()
                    refreshed.append(c["uc_id"])
                _prune_empty_buckets(uc_dir)
                sync_readme(dom_dir, uc_dir, _locked=True)
                res = {"current_firmware_sha16": cur_fw, "current_substrate_version": cur_ver, "count": len(refreshed), "refreshed": sorted(refreshed)}
        elif args.cmd == "retire":
            with _uc_lock(uc_dir):
                cid, old_tp = _resolve(uc_dir, args.id)
                if not old_tp.is_file(): raise ValueError(f"未找到待退役路书：{cid}")
                c = {**_parse_uc(old_tp, uc_dir), "status": "obsolete", "updated": date.today().isoformat(), "updated_by": args.by}
                dst_tp = _target_path_for_status(uc_dir, c["uc_id"], "obsolete")
                _atomic_write(dst_tp, _norm_md(dom_dir, _format_uc_md(c)))
                if old_tp.resolve() != dst_tp.resolve(): old_tp.unlink()
                _prune_empty_buckets(uc_dir)
                sync_readme(dom_dir, uc_dir, _locked=True)
                res = {"uc_id": c["uc_id"], "status": "obsolete", "rel_path": dst_tp.relative_to(uc_dir).as_posix(), "retired": True}
        elif args.cmd == "upsert":
            with _uc_lock(uc_dir):
                cid, old_tp = _resolve(uc_dir, args.id)
                ex, td = (_parse_uc(old_tp, uc_dir) if old_tp.is_file() else {}), date.today().isoformat()
                body = _redact((_read_body_file(args.body_file) if args.body_file else (args.body or ex.get("body") or "")).strip(), dom_dir)
                if not body: raise ValueError("upsert 须通过 --body 或 --body-file 提供非空正文")
                tgs = [t.strip() for t in re.split(r"[,，;；]+", args.tags) if t.strip()] if args.tags else (ex.get("tags") or ["Usecase"])
                co = {"uc_id": cid, "title": (args.title or ex.get("title") or cid).strip(), "status": (args.status or ex.get("status") or "verified").strip().lower(), "bound_firmware_sha16": (args.bound_firmware or cur_fw or ex.get("bound_firmware_sha16") or "").strip()[:16], "bound_substrate_version": (args.bound_substrate_version or cur_ver or ex.get("bound_substrate_version") or "").strip(), "strict_firmware_lock": bool(args.strict_firmware_lock or ex.get("strict_firmware_lock")), "last_verified_at": td, "scenarios": (args.scenarios or ex.get("scenarios") or "通用高频避坑与直通流水线").strip(), "tags": tgs, "updated": td, "updated_by": args.by, "body": body}
                dst_tp = _target_path_for_status(uc_dir, cid, co["status"])
                _atomic_write(dst_tp, _norm_md(dom_dir, _format_uc_md(co)))
                if old_tp.is_file() and old_tp.resolve() != dst_tp.resolve(): old_tp.unlink()
                _prune_empty_buckets(uc_dir)
                sync_readme(dom_dir, uc_dir, _locked=True)
                res = {"uc_id": cid, "file_name": dst_tp.name, "rel_path": dst_tp.relative_to(uc_dir).as_posix(), "status": co["status"], "bound_firmware_sha16": co["bound_firmware_sha16"], "bound_substrate_version": co["bound_substrate_version"], "operation": "updated" if ex else "created", "updated": td}
        else:
            with _uc_lock(uc_dir):
                cid, tp = _resolve(uc_dir, args.id)
                if not tp.is_file(): raise ValueError(f"未找到待删除路书：{cid}")
                tp.unlink()
                _prune_empty_buckets(uc_dir)
                sync_readme(dom_dir, uc_dir, _locked=True)
                res = {"uc_id": cid, "deleted": True}
        sys.stdout.write(json.dumps({"ok": True, "data": res}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = _redact(str(exc), dom_dir)
        ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_USECASE_ERROR"
        sys.stdout.write(json.dumps({"ok": False, "error_code": ec, "error": msg}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
