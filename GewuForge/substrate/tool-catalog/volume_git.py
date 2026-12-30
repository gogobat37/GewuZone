#!/usr/bin/env python3
# gewu-budget: std-ops
"""Per-domain volume Git manager (<Domain>/tools/volume_git.py): init | status | commit on volumes/<Domain>-data/."""
from __future__ import annotations
import argparse, contextlib, hashlib, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

FORBIDDEN_EXTS, GIT_FLAGS = (".key", ".pem", ".p12", ".pfx", ".lock", ".pyc", ".tmp", ".zip"), ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "index.lock")
_TAG_RE, _BAD_SC_RE, _DEVLOG_HDR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"), re.compile(r'[\\/:*?"<>|\x00-\x1f\s]'), re.compile(r"^\s*gewu-devlog-head\s*:", re.I)


def _is_link(p: Path) -> bool:
    try: return p.is_symlink() or (os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400))
    except OSError: return False


@contextlib.contextmanager
def _safe_temp_dir(prefix: str = "gw-vgit-") -> Iterator[str]:
    tdir = tempfile.mkdtemp(prefix=prefix)
    try:
        yield tdir
    finally:
        try:
            shutil.rmtree(tdir)
        except OSError:
            with contextlib.suppress(OSError):
                for r_dir, dnames, fnames in os.walk(tdir, followlinks=False):
                    for nm, mode in (*((d, 0o700) for d in dnames), *((f, 0o600) for f in fnames)):
                        fp = os.path.join(r_dir, nm)
                        if not os.path.islink(fp):
                            with contextlib.suppress(OSError):
                                os.chmod(fp, mode)
            with contextlib.suppress(OSError):
                shutil.rmtree(tdir, ignore_errors=True)


def _assert_writable() -> None:
    if os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() == "ro": raise RuntimeError("E_READONLY_MOUNT: 只读挂载模式（ro）禁止初始化或提交数据卷 Git")


def _dom_meta(dom_dir: Optional[Path] = None) -> Tuple[Path, str, str, bool, str]:
    dd = (dom_dir or Path(os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1])).resolve()
    dmd, ly = dd / "DOMAIN.md", dd / "schema/layout.yaml"
    head = dmd.read_text("utf-8", errors="ignore") if (dmd.is_file() and not _is_link(dmd)) else ""
    ltxt = ly.read_text("utf-8", errors="ignore") if (ly.is_file() and not _is_link(ly)) else ""
    did = m1.group(1) if (m1 := re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)) else dd.name
    alias = m2.group(1) if (m2 := re.search(r'^(?:cli_alias|domain_alias):\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', head, re.M)) else did.lower()
    return dd, did, alias, bool(re.search(r'^\s*scope_mode\s*:\s*["\']?singleton["\']?\s*$', head + "\n" + ltxt, re.M)), ltxt


def _clean_rel_dir(raw: str) -> str:
    v = str(raw or "").strip().strip("/")
    return "" if (not v or "\\" in v or ":" in v or any(not p or p in (".", "..") or p.startswith(".") for p in v.split("/"))) else v


def _layout_excl(dom_dir: Optional[Path] = None) -> Tuple[Tuple[str, ...], str]:
    _, _, _, _, txt = _dom_meta(dom_dir)
    pk = lambda k, d: (_clean_rel_dir(m.group(1)) if (m := re.search(rf'^\s*{k}\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', txt, re.M)) else "") or d
    zk = lambda kind, d: list(dict.fromkeys(cz for rx in (rf'^  ([A-Za-z0-9_./-]+):\s*\{{[^}}\n]*\bkind:\s*["\']?{kind}["\']?', rf'^  ([A-Za-z0-9_./-]+):\s*\n(?:    [^\n]*\n)*?    kind:\s*["\']?{kind}["\']?\s*$') for m in re.finditer(rx, txt, re.M) if (cz := _clean_rel_dir(m.group(1))))) or [d]
    sysd = pk("system_dir", "90-system")
    ex = tuple(dict.fromkeys([*(f"{z}/" for z in zk("staging", "00-dropzone")), *(f"{z}/" for z in zk("output", pk("exports_dir", "60-exports"))), "G05-publish/", "50-publish/", f"{sysd}/tmp/", f"{sysd}/logs/", "00-dropzone/", "05-dropzone/", "60-exports/", "90-system/tmp/", "90-system/logs/", "S10-system/tmp/", "S10-system/logs/", "_rehearsals/", "_shadows/"]))
    return ex, "\n".join(["**/.obsidian/", "**/.claudian/", "**/.DS_Store", "**/__pycache__/", *[f"**/{p}" for p in ex], ".scope-lifecycle.jsonl", "**/.sandbox-state.json", ".trace-config.json", ".trace-debug*.jsonl", "*.lock", "*.pyc", "*.key", "*.pem", "*.p12", "*.pfx", "*.tmp", "*.zip", ".env", ".env.*"]) + "\n"


def _check_scope_tag(vdir: Path, scope: Optional[str], tag: Optional[str], dom_dir: Optional[Path] = None) -> Tuple[Optional[str], Optional[str], bool]:
    dd, did, alias, is_single, _ = _dom_meta(dom_dir)
    sc: Optional[str] = None
    alw = {did.casefold(), alias.casefold(), dd.name.casefold()} | ({vdir.name.removesuffix("-data").casefold()} if dom_dir is None and not (dd / "DOMAIN.md").is_file() else set())
    if scope is not None:
        rs = str(scope).strip()
        if rs.startswith("vol://"):
            if not (mv := re.match(r"^vol://([A-Za-z0-9_-]+)/([^/\\?#\s]+)/*$", rs)) or mv.group(1).casefold() not in alw: raise RuntimeError(f"E_INVALID_SCOPE: 非法逻辑卷地址或域前缀不匹配 {scope!r}")
            rs = mv.group(2)
        if not rs or len(rs) > 80 or rs.startswith((".", "_")) or ".." in rs or _BAD_SC_RE.search(rs): raise RuntimeError(f"E_INVALID_SCOPE: 非法 --scope 参数 {scope!r}")
        if is_single and rs != "default": raise RuntimeError(f"E_INVALID_SCOPE: singleton 单例域仅支持默认作用域 'default'（收到 {scope!r}）")
        if not is_single and (_is_link(vdir / rs) or (vdir / rs).resolve().parent != vdir.resolve()): raise RuntimeError(f"E_INVALID_SCOPE: --scope 越出数据卷围墙 {scope!r}")
        sc = None if is_single else rs
    if tag is not None and (not isinstance(tag, str) or tag != tag.strip() or not _TAG_RE.fullmatch(tag) or ".." in tag or "@{" in tag or tag.endswith((".lock", "."))): raise RuntimeError(f"E_INVALID_TAG: 非法 --tag 标签名 {tag!r}")
    return sc, tag, is_single


@contextlib.contextmanager
def _flock(lp: Path) -> Iterator[None]:
    if _is_link(lp) or _is_link(lp.parent): raise RuntimeError("E_SYMLINK_REFUSED: 数据卷锁文件禁止符号链接")
    lp.parent.mkdir(parents=True, exist_ok=True)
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


@contextlib.contextmanager
def _vlock(vdir: Path) -> Iterator[None]:
    with _flock(vdir / ".git/gewu.lock"): yield


def _git(cwd: Path, *args: str, idx: Optional[Path] = None, stdin_b: Optional[bytes] = None, check: bool = True) -> subprocess.CompletedProcess:
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_OPTIONAL_LOCKS": "0", **({"GIT_INDEX_FILE": str(idx)} if idx is not None else {})}
    lit = [] if args[0] in ("check-ignore", "check-ref-format") else ["--literal-pathspecs"]
    p = subprocess.run(["git", *lit, "-c", f"core.hooksPath={os.devnull}", "-c", "user.name=Gewu", "-c", "user.email=gewu@local", "-c", "gc.auto=0", *args], cwd=str(cwd), input=stdin_b, capture_output=True, env=env, timeout=60, check=False)
    if check and p.returncode != 0: raise RuntimeError(f"git {args[0]} 失败: {p.stderr.decode('utf-8', 'replace')[-200:].strip()}")
    return p


def _resolve_vol(dom_dir: Path, override: Optional[str]) -> Path:
    if override: raw_v = Path(override)
    else:
        _, did, _, _, _ = _dom_meta(dom_dir)
        ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_dir.parent).resolve()
        emap, cf, rt, vb = os.environ.get("GEWU_VOLUME_MAP", "").strip(), ws / ".runtime/volumes-config.json", ws / ".runtime", None
        if emap:
            try: vmap = json.loads(emap)
            except json.JSONDecodeError as exc: raise RuntimeError(f"E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 非法 JSON：{exc}") from exc
            if not isinstance(vmap, dict) or ((hk := next((k for k in (did, "*") if k and k in vmap), "")) and (not isinstance(vmap[hk], str) or not vmap[hk].strip())): raise RuntimeError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 结构或路径非法")
            if hk: vb = Path(vmap[hk].strip()) if Path(vmap[hk].strip()).is_absolute() else (ws / vmap[hk].strip())
        if vb is None and ((rt.exists() and _is_link(rt)) or _is_link(cf)): raise RuntimeError("E_SYMLINK_REFUSED: volumes-config.json 禁止符号链接")
        if vb is None and cf.exists():
            try: obj = json.loads(cf.read_text("utf-8")) if cf.is_file() else None
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc: raise RuntimeError(f"E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 损坏：{exc}") from exc
            if not isinstance(obj, dict) or ("volumes_dir" in obj and obj["volumes_dir"] is not None and not isinstance(obj["volumes_dir"], str)): raise RuntimeError("E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 结构非法")
            if vd := str(obj.get("volumes_dir") or "").strip(): vb = Path(vd) if Path(vd).is_absolute() else (ws / vd)
        vb = ws / "volumes" if vb is None else vb
        if vb.exists() and _is_link(vb): raise RuntimeError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
        raw_v = vb.resolve() / f"{did}-data"
        if (ws / ".git").exists() and shutil.which("git") and _git(ws, "ls-files", "--", "volumes", check=False).stdout.strip(): raise RuntimeError("外层代码仓正在跟踪 volumes/，请先确认根 .gitignore 隔离边界")
    if _is_link(raw_v) or (raw_v.exists() and _is_link(raw_v / ".git")): raise RuntimeError("E_SYMLINK_REFUSED: 数据卷目录或 .git 禁止符号链接")
    return raw_v.resolve()


def _trackable(base: Path, sub_root: Path, excl: Tuple[str, ...]) -> List[str]:
    out: List[str] = []
    is_ex = lambda rel, srel: any(rel.startswith(px) or srel.startswith(px) or f"/{px}" in f"/{rel}" for px in excl)
    for dp, dnames, fnames in (os.walk(sub_root, followlinks=False) if sub_root.is_dir() else ()):
        dpath, keep_d = Path(dp), []
        for dn in sorted(dnames):
            cp = dpath / dn
            if dn.startswith(".") or is_ex(cp.relative_to(base).as_posix() + "/", cp.relative_to(sub_root).as_posix() + "/"): continue
            if _is_link(cp): raise RuntimeError(f"E_SYMLINK_REFUSED: 数据卷内禁止符号链接：{dn}")
            keep_d.append(dn)
        dnames[:] = keep_d
        for fn in sorted(fnames):
            fp = dpath / fn
            rel, srel = fp.relative_to(base).as_posix(), fp.relative_to(sub_root).as_posix()
            if (fn.startswith(".") and fn not in (".gitignore", ".gitattributes")) or is_ex(rel, srel): continue
            if _is_link(fp): raise RuntimeError(f"E_SYMLINK_REFUSED: 数据卷内禁止符号链接：{fn}")
            if rel != ".gitignore" and any(rel.lower().endswith(sx) for sx in (".key", ".pem", ".p12", ".pfx")): raise RuntimeError(f"拒绝纳入敏感密钥文件：{fn}")
            if rel == ".gitignore" or not any(rel.lower().endswith(sx) for sx in FORBIDDEN_EXTS): out.append(rel)
    return out


def _filter_ign(vdir: Path, rels: List[str]) -> List[str]:
    if not (cands := [r for r in rels if r != ".gitignore"]) or not (vdir / ".git").is_dir(): return rels
    p = _git(vdir, "check-ignore", "--stdin", "-z", stdin_b=b"".join(os.fsencode(r) + b"\0" for r in cands), check=False)
    ign = {os.fsdecode(x) for x in p.stdout.split(b"\0") if x} if p.returncode in (0, 1) else set()
    return [r for r in rels if r == ".gitignore" or r not in ign]


def _ensure_gitignore(vdir: Path, ig_txt: str) -> None:
    if _is_link(ig := vdir / ".gitignore"): raise RuntimeError("E_SYMLINK_REFUSED: 数据卷 .gitignore 禁止符号链接")
    cur_ig = ig.read_text("utf-8") if ig.is_file() else ""
    miss = [l for l in ig_txt.splitlines() if l.strip() and l.strip() not in {x.strip() for x in cur_ig.splitlines()}]
    if miss or not ig.is_file(): ig.write_text((cur_ig.rstrip() + "\n" + "\n".join(miss) + "\n").lstrip("\n"), "utf-8")


def init_volume(vdir: Path, dom_name: str, *, bare: bool = False, dom_dir: Optional[Path] = None) -> Dict[str, Any]:
    _assert_writable()
    if not shutil.which("git"): return {"initialized": False, "reason": "no_git"}
    _, ig_txt = _layout_excl(dom_dir)
    vdir.mkdir(parents=True, exist_ok=True)
    if not (vdir / ".git").is_dir(): _git(vdir, "init", "-q", "-b", "main")
    _ensure_gitignore(vdir, ig_txt)
    head = _git(vdir, "rev-parse", "--verify", "-q", "HEAD", check=False).stdout.decode().strip()
    if not head and not bare: head = str(commit_volume(vdir, f"chore({dom_name.lower()}): initialize domain data volume", scope=None, tag=None, dom_dir=dom_dir).get("head") or "")
    return {"domain": dom_name, "git_initialized": True, "head": head}


def status_volume(vdir: Path, dom_name: str, scope: Optional[str], *, dom_dir: Optional[Path] = None) -> Dict[str, Any]:
    sc, _, is_single = _check_scope_tag(vdir, scope, None, dom_dir)
    disp_sc, (excl, _) = ("default" if is_single else (sc or "*")), _layout_excl(dom_dir)
    has_g, files = (vdir / ".git").is_dir() and bool(shutil.which("git")), (_filter_ign(vdir, _trackable(vdir, (vdir / sc) if sc else vdir, excl)) if vdir.is_dir() else [])
    if not has_g: return {"domain": dom_name, "scope": disp_sc, "git_initialized": False, "trackable_files": len(files), "clean": False}
    head, tags = _git(vdir, "rev-parse", "--verify", "-q", "HEAD", check=False).stdout.decode().strip(), [l for l in _git(vdir, "tag", "--list", check=False).stdout.decode().splitlines() if l.strip()]
    dirty = [l for l in _git(vdir, "status", "--porcelain=v1", "--untracked-files=all", *(["--", f"{sc}/"] if sc else []), check=False).stdout.decode("utf-8", "replace").splitlines() if l.strip()]
    return {"domain": dom_name, "scope": disp_sc, "git_initialized": True, "head": head, "clean": len(dirty) == 0, "changed_files": len(dirty), "trackable_files": len(files), "tags": len(tags)}


def _collect_devlog_heads(vdir: Path, sc: Optional[str], dom_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    _, _, _, is_single, ltxt = _dom_meta(dom_dir)
    m_sys = re.search(r'^\s*system_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', ltxt, re.M)
    sysd = (_clean_rel_dir(m_sys.group(1)) if m_sys else "") or "90-system"
    targets = [("singleton", vdir)] if is_single else ([(sc, vdir / sc)] if sc else ([(p.name, p) for p in sorted(vdir.iterdir()) if p.is_dir() and not p.name.startswith((".", "_")) and not _is_link(p)] if vdir.is_dir() else []))
    is_ro, heads = os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() == "ro", []
    for slbl, sroot in targets:
        lf = sroot / sysd / "logs/devlog.jsonl"
        if not lf.is_file() or _is_link(sroot / sysd) or _is_link(lf.parent) or _is_link(lf): continue
        with (contextlib.nullcontext() if is_ro else _flock(lf.parent / ".devlog.lock")):
            lines = [ln for ln in lf.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n").split("\n") if ln.strip()]
        picked: Optional[Tuple[int, str, Dict[str, Any]]] = None
        for idx_1, raw_ln in reversed(list(enumerate(lines, 1))):
            with contextlib.suppress(json.JSONDecodeError):
                if isinstance(parsed := json.loads(raw_ln), dict):
                    picked = (idx_1, raw_ln, parsed)
                    break
        if picked is None: continue
        idx_1, valid_raw, obj = picked
        hsha, rseq = hashlib.sha256(valid_raw.encode("utf-8")).hexdigest()[:16], obj.get("seq")
        seq = rseq if (isinstance(rseq, int) and not isinstance(rseq, bool) and rseq > 0) else idx_1
        heads.append({"scope": slbl, "seq": seq, "head_sha16": hsha, "trailer": f"Gewu-Devlog-Head: {slbl}:{seq}:{hsha}"})
    return heads


def commit_volume(vdir: Path, message: str, *, scope: Optional[str], tag: Optional[str], dom_dir: Optional[Path] = None) -> Dict[str, Any]:
    _assert_writable()
    sc, tag, _ = _check_scope_tag(vdir, scope, tag, dom_dir)
    excl, ig_txt = _layout_excl(dom_dir)
    if not shutil.which("git"): return {"committed": False, "reason": "no_git"}
    if not (vdir / ".git").is_dir(): init_volume(vdir, vdir.name.removesuffix("-data"), bare=True, dom_dir=dom_dir)
    with _vlock(vdir):
        gmeta = vdir / ".git"
        _ensure_gitignore(vdir, ig_txt)
        if any((gmeta / f).exists() for f in GIT_FLAGS): raise RuntimeError("本域数据卷存在未完成的合并或变基操作")
        head, br = _git(vdir, "rev-parse", "--verify", "-q", "HEAD", check=False).stdout.decode().strip(), _git(vdir, "symbolic-ref", "-q", "HEAD", check=False).stdout.decode().strip()
        if head and not br: raise RuntimeError("本域数据卷处于 detached HEAD 状态，拒绝匿名推进分支指针")
        br, jrn = (br or "refs/heads/main"), (gmeta / "gewu.pending")
        if jrn.is_file() and head:
            with contextlib.suppress(OSError, json.JSONDecodeError):
                if head == (rc := json.loads(jrn.read_text("utf-8"))).get("new") and _git(vdir, "write-tree", check=False).stdout.decode().strip() == rc.get("old_tree"): _git(vdir, "read-tree", head)
            jrn.unlink(missing_ok=True)
        if head and _git(vdir, "diff", "--cached", "--quiet", "--no-ext-diff", check=False).returncode != 0: raise RuntimeError("本域数据卷存在手工暂存区改动，已保留现场")
        live = set(_filter_ign(vdir, _trackable(vdir, (vdir / sc) if sc else vdir, excl))) | ({".gitignore"} if ((vdir / ".gitignore").is_file() and (not sc or not head)) else set())
        tracked = ([os.fsdecode(x) for x in _git(vdir, "ls-tree", "-r", "-z", "--name-only", head, *(["--", f"{sc}/"] if sc else [])).stdout.split(b"\0") if x] if head else [])
        deleted = [t for t in tracked if t != ".gitignore" and t not in live]
        with _safe_temp_dir(prefix="gw-vgit-") as tmp:
            idx = Path(tmp) / "index"
            if head: _git(vdir, "read-tree", head, idx=idx)
            if live: _git(vdir, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul", idx=idx, stdin_b=b"".join(os.fsencode(f) + b"\0" for f in sorted(live)))
            if deleted: _git(vdir, "rm", "--cached", "--ignore-unmatch", "--pathspec-from-file=-", "--pathspec-file-nul", idx=idx, stdin_b=b"".join(os.fsencode(f) + b"\0" for f in sorted(deleted)))
            ntree = _git(vdir, "write-tree", idx=idx).stdout.decode().strip()
        otree = _git(vdir, "rev-parse", f"{head}^{{tree}}").stdout.decode().strip() if head else ""
        clean_msg = "\n".join(ln for ln in (message or "").replace("\r\n", "\n").split("\n") if not _DEVLOG_HDR_RE.match(ln)).strip() or "chore: commit domain volume"
        will_c = ntree != otree
        dl_heads = _collect_devlog_heads(vdir, sc, dom_dir) if will_c else []
        cmsg = clean_msg + ("\n\n" + "\n".join(h["trailer"] for h in dl_heads) if dl_heads else "")
        ncommit = _git(vdir, "commit-tree", ntree, *(["-p", head] if head else []), "-m", cmsg).stdout.decode().strip() if will_c else head
        tref, tag_st = ((f"refs/tags/{sc}/{tag}" if sc else f"refs/tags/{tag}") if tag else ""), "none"
        if tref:
            _git(vdir, "check-ref-format", tref)
            cur_t = _git(vdir, "rev-parse", "--verify", "-q", f"{tref}^{{commit}}", check=False).stdout.decode().strip() or _git(vdir, "rev-parse", "--verify", "-q", tref, check=False).stdout.decode().strip()
            if cur_t and cur_t != ncommit: raise RuntimeError(f"E_TAG_EXISTS: 标签 '{tag}' 已存在且指向提交 {cur_t[:8]}，拒绝静默保留旧指向")
            tag_st = "unchanged" if (cur_t and cur_t == ncommit) else ("created" if ncommit else "none")
        committed = bool(will_c and ncommit and ncommit != head)
        tx = ([f"update {br} {ncommit} {head}\n" if head else f"update {br} {ncommit}\n"] if committed else []) + ([f"create {tref} {ncommit}\n"] if tag_st == "created" else [])
        if tx:
            jrn.write_text(json.dumps({"new": ncommit, "old_tree": otree}), "utf-8")
            _git(vdir, "update-ref", "--stdin", stdin_b="".join(tx).encode("utf-8"))
            if committed: _git(vdir, "read-tree", ncommit)
            jrn.unlink(missing_ok=True)
        return {"committed": committed, "head": ncommit, "tag": tag, "tag_status": tag_st, "git_clean": True, **({"devlog_heads": dl_heads} if (committed and dl_heads) else {})}


def checkpoint_human(vdir: Path, dom_name: str, *, scope: Optional[str], message: Optional[str] = None, init_if_missing: bool = False, dom_dir: Optional[Path] = None) -> Dict[str, Any]:
    _assert_writable()
    sc, _, is_single = _check_scope_tag(vdir, scope, None, dom_dir)
    _, _, alias, _, _ = _dom_meta(dom_dir)
    disp_sc, (_, ig_txt) = ("default" if is_single else (sc or "*")), _layout_excl(dom_dir)
    if not shutil.which("git") or (not (vdir / ".git").is_dir() and not init_if_missing): return {"domain": dom_name, "scope": disp_sc, "git_initialized": False, "committed": False, "clean": False, "reason": "no_git" if not shutil.which("git") else "git_not_initialized"}
    if not (vdir / ".git").is_dir(): init_volume(vdir, dom_name, bare=True, dom_dir=dom_dir)
    if not sc or not (vdir / ".gitignore").is_file(): _ensure_gitignore(vdir, ig_txt)
    raw_st = [l for l in _git(vdir, "-c", "core.quotePath=false", "status", "--porcelain=v1", "--untracked-files=all", *(["--", f"{sc}/"] if sc else []), check=False).stdout.decode("utf-8", "replace").splitlines() if len(l) >= 4]
    pts = [(l[:2], l[3:].split(" -> ", 1)[-1].strip().strip("\"")) for l in raw_st]
    add, dele, mod = [p for xy, p in pts if xy == "??" or "A" in xy], [p for xy, p in pts if xy != "??" and "A" not in xy and "D" in xy], [p for xy, p in pts if xy != "??" and "A" not in xy and "D" not in xy]
    hc = {"modified": mod[:30], "deleted": dele[:30], "added": add[:30], "modified_count": len(mod), "deleted_count": len(dele), "added_count": len(add)}
    if not raw_st: return {"domain": dom_name, "scope": disp_sc, "git_initialized": True, "committed": False, "head": _git(vdir, "rev-parse", "--verify", "-q", "HEAD", check=False).stdout.decode().strip(), "clean": True, "human_checkpoint": hc}
    msg = (message or "").strip() or f"chore({alias}): checkpoint human changes (edited={len(mod)}, deleted={len(dele)}, added={len(add)})"
    cres, st_after = commit_volume(vdir, msg, scope=sc, tag=None, dom_dir=dom_dir), status_volume(vdir, dom_name, scope, dom_dir=dom_dir)
    return {"domain": dom_name, "scope": disp_sc, "git_initialized": True, "committed": bool(cres.get("committed")), "head": str(cres.get("head") or ""), "clean": bool(st_after.get("clean")), "message": msg, "human_checkpoint": hc, **({"devlog_heads": cres["devlog_heads"]} if cres.get("devlog_heads") else {})}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Per-domain autonomous Git manager for volumes/<Domain>-data/")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").add_argument("--volume-dir")
    ps, pc, ph = sub.add_parser("status"), sub.add_parser("commit"), sub.add_parser("checkpoint-human")
    for p in (ps, pc, ph):
        p.add_argument("--scope")
        p.add_argument("--volume-dir")
    pc.add_argument("-m", "--message", required=True)
    pc.add_argument("--tag")
    ph.add_argument("-m", "--message", default="")
    ph.add_argument("--init", action="store_true")
    args, dom_dir = ap.parse_args(argv), Path(os.environ.get("GEWU_CARTRIDGE_PATH") or Path(__file__).resolve().parents[1]).resolve()
    try:
        vdir = _resolve_vol(dom_dir, args.volume_dir)
        res = init_volume(vdir, dom_dir.name, dom_dir=dom_dir) if args.cmd == "init" else (status_volume(vdir, dom_dir.name, args.scope, dom_dir=dom_dir) if args.cmd == "status" else (checkpoint_human(vdir, dom_dir.name, scope=args.scope, message=args.message, init_if_missing=args.init, dom_dir=dom_dir) if args.cmd == "checkpoint-human" else commit_volume(vdir, args.message, scope=args.scope, tag=args.tag, dom_dir=dom_dir)))
        sys.stdout.write(json.dumps({"ok": True, "data": res}, ensure_ascii=False, indent=2) + "\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = re.sub(r"(?<![A-Za-z0-9_.-])/(?:Users|home|private|var/folders|tmp|Volumes|mnt|data)/[^\s\"'<>|]+|[A-Za-z]:\\[^\s\"'<>|]+", "<redacted-path>", str(exc))
        ec = msg.split(":", 1)[0].strip() if msg.startswith("E_") and ":" in msg else "E_VOLUME_GIT_ERROR"
        sys.stdout.write(json.dumps({"ok": False, "error_code": ec, "error": msg}, ensure_ascii=False) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
