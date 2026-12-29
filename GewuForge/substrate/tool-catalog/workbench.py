#!/usr/bin/env python3
# gewu-budget: std-ops
"""Isolated temporary draft workbench manager in <system_dir>/tmp/ (with checkpoint/resume)."""
from __future__ import annotations
import argparse, contextlib, datetime, hashlib, json, os, re, secrets, shutil, sys, tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

_DOM_RE, _WB_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$"), re.compile(r"^wb-[0-9a-f]{8,16}$")
_BAD_SC_RE, _VOL_URI_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\s]'), re.compile(r"^vol://([A-Za-z0-9_-]+)/([^/\\?#\s]+)/*$")


def _utc_now() -> str: return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_link(p: Path) -> bool:
    try: return p.is_symlink() or (os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400))
    except OSError: return False


def _safe_rel(raw: str, dflt: str) -> str:
    s = str(raw or dflt).strip().strip("/")
    if not s or "\\" in s or ":" in s or any(not p or p in (".", "..") or p.startswith(".") for p in s.split("/")): raise ValueError(f"E_BOUNDARY_ESCAPE: 非法相对目录配置 {raw!r}")
    return s


@contextlib.contextmanager
def _wb_lock(wb_dir: Path) -> Iterator[None]:
    if _is_link(wb_dir): raise ValueError("E_SYMLINK_REFUSED: 工作台目录禁止符号链接")
    wb_dir.mkdir(parents=True, exist_ok=True)
    if _is_link(lp := wb_dir / ".wb.lock"): raise ValueError("E_SYMLINK_REFUSED: 工作台锁文件禁止符号链接")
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


def _atomic_write_json(p: Path, payload: Dict[str, Any]) -> None:
    if _is_link(p) or _is_link(p.parent): raise ValueError("E_SYMLINK_REFUSED: 工作台元数据或检查点禁止符号链接")
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".wb-", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError): os.unlink(tmp)
        raise


def _read_dom_meta(dom_dir: Path) -> Tuple[str, str, bool, str]:
    did, alias, is_single, sdir, dmd, ly = dom_dir.name, "", False, "90-system", dom_dir / "DOMAIN.md", dom_dir / "schema/layout.yaml"
    if dmd.is_file() and not _is_link(dmd):
        head = dmd.read_text("utf-8", errors="ignore")
        did = m1.group(1) if (m1 := re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)) else did
        alias = m2.group(1) if (m2 := re.search(r'^(?:cli_alias|domain_alias):\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)) else alias
        is_single = bool(re.search(r'^\s*scope_mode\s*:\s*["\']?singleton["\']?\s*$', head, re.M))
    if ly.is_file() and not _is_link(ly):
        ltxt = ly.read_text("utf-8", errors="ignore")
        is_single = is_single or bool(re.search(r'^\s*scope_mode\s*:\s*["\']?singleton["\']?\s*$', ltxt, re.M))
        sdir = _safe_rel(ms.group(1), "90-system") if (ms := re.search(r'^\s*system_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', ltxt, re.M)) else sdir
    return did, (alias or did.lower()), is_single, sdir


def _resolve_vbase(ws_root: Path, dom: str) -> Path:
    emap, cf, rt = os.environ.get("GEWU_VOLUME_MAP", "").strip(), ws_root / ".runtime/volumes-config.json", ws_root / ".runtime"
    if emap:
        try: mp = json.loads(emap)
        except json.JSONDecodeError as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 非法 JSON：{exc}") from exc
        if not isinstance(mp, dict): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 须为 JSON 对象")
        if dom in mp or "*" in mp:
            rv = mp.get(dom) if dom in mp else mp["*"]
            if not isinstance(rv, str) or not rv.strip(): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 路径不能为空")
            ep = Path(rv.strip()) if Path(rv.strip()).is_absolute() else (ws_root / rv.strip())
            if ep.exists() and _is_link(ep): raise ValueError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
            return ep.resolve()
    if (rt.exists() and _is_link(rt)) or _is_link(cf): raise ValueError("E_SYMLINK_REFUSED: volumes-config.json 禁止符号链接")
    if cf.exists():
        if not cf.is_file(): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 须为普通文件")
        try: obj = json.loads(cf.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 损坏：{exc}") from exc
        if not isinstance(obj, dict) or ("volumes_dir" in obj and obj["volumes_dir"] is not None and not isinstance(obj["volumes_dir"], str)): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 结构非法")
        if vd := str(obj.get("volumes_dir") or "").strip():
            vp = Path(vd) if Path(vd).is_absolute() else (ws_root / vd)
            if vp.exists() and _is_link(vp): raise ValueError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
            return vp.resolve()
    dv = ws_root / "volumes"
    if dv.exists() and _is_link(dv): raise ValueError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
    return dv.resolve()


def _resolve_tmp_root(raw_scope: str, domain_id: Optional[str] = None) -> Tuple[Path, str, str, str]:
    dom_dir = Path(os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1]).resolve()
    canon_dom, alias, is_single, sdir = _read_dom_meta(dom_dir)
    dom = (domain_id or canon_dom).strip()
    if not _DOM_RE.fullmatch(dom) or dom.casefold() != canon_dom.casefold(): raise ValueError(f"E_INVALID_DOMAIN: 非法或跨业务域标识 {dom!r}（本域={canon_dom}）")
    dom, sc = canon_dom, str(raw_scope or "").strip()
    if sc.startswith("vol://"):
        if not (m := _VOL_URI_RE.match(sc)): raise ValueError(f"E_INVALID_SCOPE: 非法逻辑卷地址 {sc!r}")
        if m.group(1).casefold() not in ({dom.casefold(), dom_dir.name.casefold()} | ({alias.casefold()} if alias else set())): raise ValueError(f"E_INVALID_SCOPE: 逻辑卷域前缀不匹配 {sc!r}")
        sc = m.group(2)
    sc = "default" if (is_single and not sc) else sc
    if not sc or len(sc) > 80 or sc.startswith((".", "_")) or ".." in sc or _BAD_SC_RE.search(sc): raise ValueError(f"E_INVALID_SCOPE: 非法作用域标识 {raw_scope!r}")
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_dir.parent).resolve()
    dvol = _resolve_vbase(ws_root, dom) / f"{dom}-data"
    if _is_link(dvol): raise ValueError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
    sc_dir = dvol if is_single else (dvol / sc)
    if not is_single and (_is_link(sc_dir) or sc_dir.resolve().parent != dvol.resolve()): raise ValueError(f"E_BOUNDARY_ESCAPE: 作用域路径越出本域数据卷围墙 {sc!r}")
    cur = sc_dir
    for pt in [*sdir.split("/"), "tmp"]:
        cur = cur / pt
        if _is_link(cur): raise ValueError("E_SYMLINK_REFUSED: 系统临时目录禁止符号链接")
    return cur, sc, alias, sdir


def _resolve_wb_dir(tmp_root: Path, wb_id: str) -> Path:
    wid = str(wb_id or "").strip()
    if not _WB_ID_RE.fullmatch(wid): raise FileNotFoundError(f"E_INVALID_WORKBENCH_ID: 非法工作台编号 {wb_id!r}")
    wb_dir = tmp_root / wid
    if _is_link(wb_dir) or (tmp_root.exists() and wb_dir.resolve().parent != tmp_root.resolve()): raise ValueError(f"E_BOUNDARY_ESCAPE: 工作台路径越界或包含符号链接 {wid!r}")
    return wb_dir


def _assert_writable() -> None:
    if os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() == "ro": raise ValueError("E_READONLY_MOUNT: 只读挂载模式（ro）禁止创建或关闭临时工作台")


def open_wb(tmp_root: Path, scope: str, title: str, actor: str, sdir: str = "90-system") -> Dict[str, Any]:
    _assert_writable()
    tmp_root.mkdir(parents=True, exist_ok=True)
    wb_id = "wb-" + hashlib.sha256(f"{scope}:{title}:{actor}:{_utc_now()}:{os.getpid()}:{secrets.token_hex(4)}".encode("utf-8")).hexdigest()[:8]
    wb_dir = _resolve_wb_dir(tmp_root, wb_id)
    meta = {"id": wb_id, "scope": scope, "title": title, "actor": actor, "status": "open", "created_at": _utc_now()}
    with _wb_lock(wb_dir): _atomic_write_json(wb_dir / "workbench.json", meta)
    return {**meta, "rel_dir": f"{sdir}/tmp/{wb_id}"}


def list_wbs(tmp_root: Path, sdir: str = "90-system") -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for meta_p in (sorted(tmp_root.glob("wb-*/workbench.json")) if tmp_root.is_dir() else []):
        if _is_link(meta_p) or _is_link(meta_p.parent) or not _WB_ID_RE.fullmatch(meta_p.parent.name): continue
        with contextlib.suppress(OSError, json.JSONDecodeError):
            vis = sorted(p.name for p in meta_p.parent.iterdir() if p.is_file() and not _is_link(p) and p.name != "workbench.json" and not p.name.startswith("."))
            items.append({**json.loads(meta_p.read_text("utf-8")), "files": vis, "rel_dir": f"{sdir}/tmp/{meta_p.parent.name}"})
    return items


def _wb_alerts(tmp_root: Path, ws_root: Path, alias: str, sc: str, wbs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    tot, oldest, now = 0, 0.0, datetime.datetime.now(datetime.timezone.utc)
    for bd in (tmp_root, ws_root / ".runtime/workbenches" / alias / sc):
        if bd.is_dir() and not _is_link(bd): tot += sum(fp.stat().st_size for fp in bd.rglob("*") if fp.is_file() and not _is_link(fp))
    for w in wbs:
        with contextlib.suppress(ValueError): oldest = max(oldest, max(0.0, (now - datetime.datetime.fromisoformat(str(w.get("created_at") or "").replace("Z", "+00:00"))).total_seconds() / 3600.0))
    return [] if (len(wbs) < 3 and tot <= 10485760 and oldest < 24.0) else [{"code": "WORKBENCH_ACCUMULATED", "level": "warn", "metric": {"active_workbenches": len(wbs), "total_bytes": tot, "oldest_hours": round(oldest, 1)}, "message": f"草稿台积压（{len(wbs)} 个，{tot} 字节）"}]


def get_wb(tmp_root: Path, wb_id: str, sdir: str = "90-system") -> Dict[str, Any]:
    wb_dir = _resolve_wb_dir(tmp_root, wb_id)
    if not (meta_p := wb_dir / "workbench.json").is_file() or _is_link(meta_p): raise FileNotFoundError(f"E_WORKBENCH_NOT_FOUND: 未找到在途工作台 {wb_id}")
    vis = sorted(p.name for p in wb_dir.iterdir() if p.is_file() and not _is_link(p) and p.name != "workbench.json" and not p.name.startswith("."))
    return {**json.loads(meta_p.read_text("utf-8")), "files": vis, "rel_dir": f"{sdir}/tmp/{wb_id}"}


def close_wb(tmp_root: Path, wb_id: str) -> Dict[str, Any]:
    _assert_writable()
    wb_dir = _resolve_wb_dir(tmp_root, wb_id)
    if not wb_dir.is_dir(): raise FileNotFoundError(f"E_WORKBENCH_NOT_FOUND: 无效或不存在的工作台编号 {wb_id}")
    shutil.rmtree(wb_dir)
    return {"closed": wb_id}


def checkpoint_wb(tmp_root: Path, wb_id: str, batch_id: str, rel_file: str, pause_reason: str = "") -> Dict[str, Any]:
    _assert_writable()
    wb_dir, bid = _resolve_wb_dir(tmp_root, wb_id), str(batch_id or "").strip()
    if not (wb_dir / "workbench.json").is_file() or _is_link(wb_dir / "workbench.json"): raise FileNotFoundError(f"E_WORKBENCH_NOT_FOUND: 未找到在途工作台 {wb_id}")
    if not bid or _BAD_SC_RE.search(bid): raise ValueError(f"E_INVALID_BATCH_ID: 非法批次编号 {batch_id!r}")
    rf = _safe_rel(rel_file, "")
    fp = (wb_dir / rf).resolve()
    if _is_link(wb_dir / rf) or _is_link(fp) or wb_dir.resolve() not in fp.parents or not fp.is_file(): raise FileNotFoundError(f"E_CHECKPOINT_FILE_MISSING: 批次产物不存在或越界 {rel_file!r}")
    if _is_link(cp_p := wb_dir / "checkpoint.json"): raise ValueError("E_SYMLINK_REFUSED: checkpoint.json 禁止符号链接")
    with _wb_lock(wb_dir):
        cp = json.loads(cp_p.read_text("utf-8")) if cp_p.is_file() else {"schema": "gewu.workbench-checkpoint/v1", "wb_id": wb_id, "sealed_batches": {}, "patches": []}
        dig = hashlib.sha256(fp.read_bytes()).hexdigest()
        cp.setdefault("sealed_batches", {})[bid] = {"file": rf, "sha256": dig, "bytes": fp.stat().st_size, "sealed_at": _utc_now()}
        if pause_reason: cp["pause_reason"] = str(pause_reason).strip()
        _atomic_write_json(cp_p, cp)
    return {"wb_id": wb_id, "batch_id": bid, "file": rf, "sha256_16": dig[:16], "sealed_count": len(cp["sealed_batches"])}


def _parse_patches(patches: Optional[List[str]]) -> Tuple[List[Any], Set[str], Dict[str, str], Set[str]]:
    items, rehash_ids, rehash_files, drop_ids = [], set(), {}, set()
    to_list = lambda v: [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else ([x.strip() for x in v.split(",") if x.strip()] if isinstance(v, str) else [])
    for raw in patches or []:
        if not (s := str(raw or "").strip()): continue
        if s.startswith("{"):
            try: obj = json.loads(s)
            except json.JSONDecodeError as exc: raise ValueError(f"E_INVALID_PATCH_JSON: --patch JSON 解析失败：{exc}") from exc
            if isinstance(obj, dict):
                items.append(obj)
                for rk in ("rehash_batches", "update_batches", "rehash"):
                    rv = obj.get(rk)
                    if isinstance(rv, dict):
                        rehash_ids.update(str(k).strip() for k in rv if str(k).strip())
                        rehash_files.update({str(k).strip(): _safe_rel(str(v), "") for k, v in rv.items() if str(k).strip() and v})
                    else: rehash_ids.update(to_list(rv))
                for dk in ("drop_batches", "remove_batches", "evict_batches", "delete_batches", "drop"): drop_ids.update(to_list(obj.get(dk)))
                continue
        items.append(s)
    return items, rehash_ids, rehash_files, drop_ids


def resume_wb(tmp_root: Path, wb_id: str, patches: Optional[List[str]] = None) -> Dict[str, Any]:
    wb_dir = _resolve_wb_dir(tmp_root, wb_id)
    if _is_link(cp_p := wb_dir / "checkpoint.json"): raise ValueError("E_SYMLINK_REFUSED: checkpoint.json 禁止符号链接")
    if not cp_p.is_file(): raise FileNotFoundError(f"E_CHECKPOINT_NOT_FOUND: 工作台 {wb_id} 尚无 checkpoint.json")
    p_items, rehash_ids, rehash_files, drop_ids = _parse_patches(patches)
    mut = bool(p_items or rehash_ids or drop_ids)
    if mut: _assert_writable()
    with (_wb_lock(wb_dir) if mut else contextlib.nullcontext()):
        cp = json.loads(cp_p.read_text("utf-8"))
        sealed = dict(cp.get("sealed_batches") or {})
        dropped = sorted(b for b in drop_ids if b in sealed)
        for b in dropped: sealed.pop(b, None)
        verified, drifted, rehashed = [], [], []
        for bid, rec in sorted(sealed.items()):
            rf = rehash_files.get(bid) or str(rec.get("file") or "")
            fp = (wb_dir / rf).resolve() if rf else wb_dir
            ok_f = bool(rf and not _is_link(wb_dir / rf) and not _is_link(fp) and wb_dir.resolve() in fp.parents and fp.is_file())
            if bid in rehash_ids:
                if not ok_f: raise FileNotFoundError(f"E_CHECKPOINT_FILE_MISSING: 待重算批次 {bid} 产物不存在或越界 {rf!r}")
                act = hashlib.sha256(fp.read_bytes()).hexdigest()
                sealed[bid] = {"file": _safe_rel(rf, ""), "sha256": act, "bytes": fp.stat().st_size, "sealed_at": _utc_now()}
                verified.append({"batch_id": bid, "file": sealed[bid]["file"], "sha256_16": act[:16]})
                rehashed.append(bid)
            elif not ok_f: drifted.append({"batch_id": bid, "reason": "missing"})
            else:
                act = hashlib.sha256(fp.read_bytes()).hexdigest()
                (verified if act == str(rec.get("sha256") or "") else drifted).append({"batch_id": bid, "file": rec["file"], "sha256_16": act[:16]})
        if drifted: raise ValueError(f"E_CHECKPOINT_DRIFT: 已锚定批次产物哈希漂移，拒绝静默续跑：{json.dumps(drifted, ensure_ascii=False)}")
        if mut:
            cp["sealed_batches"] = sealed
            cp.setdefault("patches", []).append({"applied_at": _utc_now(), "items": p_items, **({"rehashed_batches": rehashed} if rehashed else {}), **({"dropped_batches": dropped} if dropped else {})})
            _atomic_write_json(cp_p, cp)
    return {"wb_id": wb_id, "verified_batches": verified, "verified_count": len(verified), **({"rehashed_batches": rehashed} if rehashed else {}), **({"dropped_batches": dropped} if dropped else {}), "patches": cp.get("patches") or [], "pause_reason": cp.get("pause_reason", "")}


def _resolve_actor(ws_root: Path, explicit: str) -> str:
    if explicit or os.environ.get("GEWU_ACTOR", "").strip(): return explicit or os.environ["GEWU_ACTOR"].strip()
    sp = ws_root / ".runtime/identity/sessions.json"
    if sp.is_file() and not _is_link(sp):
        with contextlib.suppress(OSError, json.JSONDecodeError):
            obj = json.loads(sp.read_text("utf-8")) if sp.is_file() else {}
            match_sk = lambda sk: (":" in sk and bool((ev := sk.split(":", 1))[1]) and os.environ.get(ev[0], "").strip() == ev[1]) or (bool(sk) and ":" not in sk and os.environ.get("GEWU_SESSION_ID", "").strip() == sk)
            for tbl in ("sessions", "session_bindings"):
                for sk, rec in ((obj.get(tbl) if isinstance(obj, dict) else None) or {}).items():
                    act = str(rec.get("actor") or "").strip() if isinstance(rec, dict) else (str(rec).strip() if isinstance(rec, str) else "")
                    if act and match_sk(str(sk)): return act
            sids = {v.strip() for k, v in os.environ.items() if v.strip() and k.endswith(("_SESSION_ID", "_THREAD_ID", "_TRACE_ID", "_TASK_ID"))}
            for rk, rec in ((obj.get("roster") if isinstance(obj, dict) else None) or {}).items():
                if isinstance(rec, dict) and (act := str(rec.get("actor") or rk).strip()) and (match_sk(str(rec.get("session_key") or "")) or str(rec.get("session_id") or "").strip() in sids): return act
    return "Agent"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Manage isolated draft workbenches in <system_dir>/tmp/")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_o, p_l, p_ck, p_rs = sub.add_parser("open"), sub.add_parser("list"), sub.add_parser("checkpoint"), sub.add_parser("resume")
    for p in (p_o, p_l, p_ck, p_rs):
        p.add_argument("--scope", default="")
        p.add_argument("--domain")
    p_o.add_argument("--title", required=True)
    p_o.add_argument("--actor", default="")
    for cn in ("get", "close", "discard"):
        pc = sub.add_parser(cn)
        pc.add_argument("--scope", default="")
        pc.add_argument("--id", required=True)
        pc.add_argument("--domain")
    for fl, kw in (("--id", dict(required=True)), ("--batch", dict(required=True)), ("--file", dict(required=True)), ("--pause-reason", dict(default=""))): p_ck.add_argument(fl, **kw)
    p_rs.add_argument("--id", required=True)
    p_rs.add_argument("--patch", action="append", default=[])
    args = ap.parse_args(argv)
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or Path(os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1]).resolve().parent).resolve()
    try:
        tmp_root, sc, alias, sdir = _resolve_tmp_root(args.scope, args.domain)
        res: Any = open_wb(tmp_root, sc, args.title, _resolve_actor(ws_root, args.actor), sdir) if args.cmd == "open" else ({"workbenches": list_wbs(tmp_root, sdir)} if args.cmd == "list" else (get_wb(tmp_root, args.id, sdir) if args.cmd == "get" else (checkpoint_wb(tmp_root, args.id, args.batch, args.file, args.pause_reason) if args.cmd == "checkpoint" else (resume_wb(tmp_root, args.id, args.patch) if args.cmd == "resume" else close_wb(tmp_root, args.id)))))
        if args.cmd in ("open", "list") and (als := _wb_alerts(tmp_root, ws_root, alias, sc, res["workbenches"] if args.cmd == "list" else list_wbs(tmp_root, sdir))): res["alerts"] = als
        sys.stdout.write(json.dumps({"ok": True, "data": res}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except (ValueError, FileNotFoundError, OSError) as exc:
        msg = re.sub(r"(?<![A-Za-z0-9_.-])/(?:Users|home|private|var/folders|tmp|Volumes|mnt|data)/[^\s\"'<>|]+|[A-Za-z]:\\[^\s\"'<>|]+", "<redacted-path>", str(exc))
        sys.stdout.write(json.dumps({"ok": False, "error_code": (msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_WORKBENCH_ERROR"), "error": msg}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
