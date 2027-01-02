#!/usr/bin/env python3
# gewu-budget: std-ops
"""Stateless sandbox fence, path redactor & Tier-3 chunked RO query SDK for domain tools and packs."""
from __future__ import annotations
import argparse, contextlib, csv, hashlib, ipaddress, json, os, re, shutil, socket, subprocess, sys, tempfile, urllib.parse, urllib.request, xml.etree.ElementTree as ET, zipfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple, Union

_WB_ID_RE = re.compile(r"^wb-[0-9a-f]{8,16}$")
_BAD_SC_RE, _VOL_URI_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\s]'), re.compile(r"^vol://([A-Za-z0-9_-]+)/([^/\\?#\s]+)(?:/.*)?$")
_ABS_HOST_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|tmp|opt|etc|Volumes|mnt|data)/[^\s\"'<>|]+|(?<![A-Za-z0-9_])(?:[A-Za-z]:(?:\\|/(?!/))|\\\\[^\\/\s]+\\)[^\s\"'<>|]+")
_XML_DTD_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.I)
_SVG_BAD_TAGS = frozenset({"script", "foreignobject", "iframe", "object", "embed", "applet", "animate", "animatemotion", "animatetransform", "set", "handler", "listener"})


def validate_public_url(u: str) -> None:
    p = urllib.parse.urlparse(u)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.hostname.lower() in ("localhost", "ip6-localhost") or p.hostname.lower().endswith(".local"): raise ValueError(f"SSRF 防护拦截非法链接：{u}")
    if any(not ipaddress.ip_address(info[4][0]).is_global for info in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))): raise ValueError("SSRF 防护拦截非公网地址")


def safe_http_fetch_bytes(url: str, *, max_bytes: int = 2_097_152, timeout: int = 15) -> bytes:
    validate_public_url(url)
    class _Redir(urllib.request.HTTPRedirectHandler):
        http_error_308 = urllib.request.HTTPRedirectHandler.http_error_302
        def redirect_request(self, req: urllib.request.Request, fp: object, code: int, msg: str, headers: object, newurl: str) -> Optional[urllib.request.Request]:
            validate_public_url(newurl)
            return super().redirect_request(req, fp, 307 if code == 308 else code, msg, headers, newurl)  # type: ignore[arg-type]
    with urllib.request.build_opener(urllib.request.ProxyHandler({}), _Redir()).open(urllib.request.Request(url, headers={"User-Agent": "GewuPack-Fetch/1"}), timeout=timeout) as resp:
        validate_public_url(resp.geturl())
        sk = next((c for c in (getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None), getattr(getattr(resp, "fp", None), "_sock", None), getattr(resp, "_sock", None)) if c is not None and getattr(c, "getpeername", None)), None)
        if sk is not None and isinstance((peer := sk.getpeername()), tuple) and peer and not ipaddress.ip_address(str(peer[0])).is_global: raise ValueError("SSRF 防护拦截非公网连接")
        return resp.read(max_bytes)


def safe_zip_read(zf: zipfile.ZipFile, name: str, *, max_file_bytes: int = 33_554_432, max_total_bytes: int = 67_108_864, budget: Optional[List[int]] = None) -> bytes:
    info = zf.getinfo(name)
    if info.file_size > max_file_bytes: raise ValueError(f"E_ZIP_BOMB_REFUSED: 压缩包单条目体积超限：{name}")
    with zf.open(info, "r") as fp: data = fp.read(max_file_bytes + 1)
    if len(data) > max_file_bytes: raise ValueError(f"E_ZIP_BOMB_REFUSED: 压缩包条目实际解压体积超限：{name}")
    if budget is not None:
        budget[0] = (budget[0] if budget else 0) + len(data)
        if budget[0] > max_total_bytes: raise ValueError(f"E_ZIP_BOMB_REFUSED: 压缩包累计解压体积超过上限（{max_total_bytes} B）")
    return data


def safe_xml_fromstring(raw: Union[bytes, str]) -> ET.Element:
    txt = raw.decode("utf-8-sig", "replace") if isinstance(raw, bytes) else str(raw).lstrip("\ufeff")
    if _XML_DTD_RE.search(txt): raise ValueError("E_XML_XXE_REFUSED: 拒绝包含 DOCTYPE 或 ENTITY 声明的 XML 文档")
    return ET.fromstring(txt)


def audit_svg_bytes(raw: bytes) -> ET.Element:
    root = safe_xml_fromstring(raw)
    if root.tag.split("}", 1)[-1].lower() != "svg": raise ValueError("E_SVG_UNSAFE: SVG 根节点必须为 <svg>")
    for el in root.iter():
        if (lt := el.tag.split("}", 1)[-1].lower()) in _SVG_BAD_TAGS: raise ValueError(f"E_SVG_UNSAFE: SVG 禁止包含高危节点 <{lt}>")
        if lt == "style" and re.search(r"javascript:|expression\s*\(|@import\b|url\s*\(\s*['\"]?\s*(?:https?:)?//", "".join(el.itertext()), re.I): raise ValueError("E_SVG_UNSAFE: SVG <style> 禁止外链或脚本表达式")
        for ak, av in el.attrib.items():
            an, nv = ak.split("}", 1)[-1].lower(), re.sub(r"[\x00-\x20]+", "", str(av or "")).lower()
            if an.startswith("on") or any(s in nv for s in ("javascript:", "vbscript:", "data:text/html")): raise ValueError(f"E_SVG_UNSAFE: SVG 禁止脚本事件或危险 URI 属性 {an}")
            if an in ("href", "src") and nv and not nv.startswith("#"): raise ValueError(f"E_SVG_UNSAFE: SVG 禁止外链或内联数据引用 {an}={av!r}")
    return root


def validate_safe_regex(pat: str, max_len: int = 256) -> re.Pattern[str]:
    if len(pat) > max_len: raise ValueError(f"E_UNSAFE_REGEX: 正则超过 {max_len} 字符上限")
    s, prev = re.sub(r"[^\s()|+*?{}]\s*(?:[+*]|\{\d*,\d*\})\??", "q", re.sub(r"\[(?:\\.|[^\]\\])*\]", "x", re.sub(r"\\.", "x", pat))), None
    while "(" in s and prev != s:
        prev, s = s, re.sub(r"\((?:\?:)?([^()]*)\)(\s*(?:[+*]|\{\d*,\d*\})\??)?", lambda m: "!" if ("!" in m.group(1) or (bool(m.group(2)) and ("q" in m.group(1) or (len(alts := [a.strip() for a in m.group(1).split("|")]) > 1 and len(set(alts)) < len(alts))))) else ("q" if (m.group(2) or "q" in m.group(1)) else ("x" if m.group(1) else "")), s)
    if "!" in s or re.search(r"q\s*(?:[+*]|\{\d*,\d*\})", s): raise ValueError(f"E_UNSAFE_REGEX: 拒绝含嵌套量词或重叠分支的高危正则 {pat[:48]!r}")
    return re.compile(pat)


def parse_card_frontmatter(raw: str) -> Tuple[Dict[str, Any], str, List[str]]:
    norm = str(raw or "").lstrip("\ufeff").replace("\r\n", "\n")
    if not norm.startswith("---\n") or "\n---\n" not in norm[4:]: return {}, norm.strip(), []
    ei = norm.find("\n---\n", 4)
    fm_lines, meta, ck = norm[4:ei].splitlines(), {}, ""
    for ln in fm_lines:
        if not (st := ln.strip()) or st.startswith("#"): continue
        if ck and re.match(r"^\s*-\s+", ln):
            meta.setdefault(ck, []).append(st[2:].strip().strip("\"'"))
            continue
        ck = ""
        if ":" in st:
            k, v = (x.strip() for x in st.split(":", 1))
            meta[k], ck = ([], k) if not v else (([x.strip().strip("\"'") for x in next(csv.reader([v[1:-1].strip()], skipinitialspace=True), []) if x.strip().strip("\"'")] if (v.startswith("[") and v.endswith("]") and v[1:-1].strip()) else ([] if v == "[]" else v.strip("\"'"))), "")
    return meta, norm[ei + 5 :].split("<!-- gewu:auto:start -->", 1)[0].strip(), fm_lines


def sha16_bytes(data: Union[bytes, str]) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else str(data).encode("utf-8")).hexdigest()[:16]


@contextlib.contextmanager
def safe_temp_dir(prefix: str = "gw-tmp-", dir: Optional[Union[str, Path]] = None) -> Iterator[str]:
    """ACL-safe temporary directory avoiding CPython TemporaryDirectory._resetperms PermissionError on Windows sandboxes."""
    tdir = tempfile.mkdtemp(prefix=prefix, dir=(str(dir) if dir is not None else None))
    try:
        yield tdir
    finally:
        for cur, _dns, fns in os.walk(tdir, topdown=False, followlinks=False):
            for fp in (os.path.join(cur, fn) for fn in fns):
                if not os.path.islink(fp):
                    with contextlib.suppress(OSError): os.chmod(fp, 0o644)
            if not os.path.islink(cur):
                with contextlib.suppress(OSError): os.chmod(cur, 0o700)
        shutil.rmtree(tdir, ignore_errors=True)


def assert_writable() -> None:
    if os.environ.get("GEWU_MOUNT_MODE", "").strip().lower() == "ro":
        raise ValueError("E_READONLY_MOUNT: 当前数据卷为只读（ro）挂载，拒绝写入草稿台或导出区")


def redact_paths(text: str, *, ws_root: Optional[Path] = None, scope_root: Optional[Path] = None, domain_id: str = "", scope_id: str = "") -> str:
    out, reps = str(text or ""), [
        *([(p, f"vol://{domain_id or 'Domain'}/{scope_id or 'default'}") for p in {str(scope_root), os.path.realpath(scope_root)}] if scope_root is not None else []),
        *([(p, "<workspace>") for p in {str(ws_root), os.path.realpath(ws_root)}] if ws_root is not None else []),
    ]
    if (hm := os.path.expanduser("~")) and hm != "~":
        reps.append((hm, "<host-home>"))
    for rp, tok in sorted(reps, key=lambda kv: -len(kv[0])):
        out = out.replace(rp, tok) if (rp and rp in out) else out
    return _ABS_HOST_RE.sub("<redacted-path>", out)


def _safe_rel(raw: str, dflt: str = "") -> str:
    s = str(raw or dflt).strip().strip("/")
    if not s or "\\" in s or ":" in s or "\x00" in s or any((not p) or p in (".", "..") or p.startswith(".") for p in s.split("/")):
        raise ValueError(f"E_BOUNDARY_ESCAPE: 非法受控相对路径 {raw!r}")
    return s


def within_fence(fence_root: Path, candidate: Path) -> Path:
    if fence_root.is_symlink():
        raise ValueError("E_SYMLINK_REFUSED: 受控围墙根目录禁止符号链接")
    freal = Path(os.path.realpath(fence_root))
    try:
        rparts, probe = list(candidate.relative_to(fence_root).parts), fence_root
    except ValueError:
        if candidate.is_symlink():
            raise ValueError("E_SYMLINK_REFUSED: 目标路径禁止符号链接")
        creal = Path(os.path.realpath(candidate))
        if creal != freal and freal not in creal.parents:
            raise ValueError("E_BOUNDARY_ESCAPE: 路径越出受控围墙")
        rparts, probe = list(creal.relative_to(freal).parts), freal
    for pt in rparts:
        if pt in ("", "..") or ":" in pt or "\\" in pt:
            raise ValueError("E_BOUNDARY_ESCAPE: 检出非法路径穿越段")
        if (probe := probe / pt).is_symlink():
            raise ValueError("E_SYMLINK_REFUSED: 受控数据卷内禁止符号链接")
    if (res := Path(os.path.realpath(probe))) != freal and freal not in res.parents:
        raise ValueError("E_BOUNDARY_ESCAPE: 真实物理路径越出受控围墙")
    return probe


def _read_dom_meta(dom_dir: Path) -> Tuple[str, str, bool, str, str]:
    did, alias, is_single, sdir, edir, dmd, ly = dom_dir.name, "", False, "90-system", "60-exports", dom_dir / "DOMAIN.md", dom_dir / "schema/layout.yaml"
    if dmd.is_file() and not dmd.is_symlink():
        hd = dmd.read_text("utf-8", errors="ignore")
        is_single = bool(re.search(r'^\s*scope_mode\s*:\s*["\']?singleton["\']?\s*$', hd, re.M))
        if m1 := re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', hd, re.M):
            did = m1.group(1)
        if m2 := re.search(r'^(?:cli_alias|domain_alias):\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', hd, re.M):
            alias = m2.group(1)
    if ly.is_file() and not ly.is_symlink():
        lt = ly.read_text("utf-8", errors="ignore")
        is_single = is_single or bool(re.search(r'^\s*scope_mode\s*:\s*["\']?singleton["\']?\s*$', lt, re.M))
        if ms := re.search(r'^\s*system_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', lt, re.M):
            sdir = _safe_rel(ms.group(1), "90-system")
        if me := (
            re.search(r'^  ([A-Za-z0-9_./-]+):\s*\{[^}\n]*\bkind:\s*["\']?output["\']?', lt, re.M)
            or re.search(r'^  ([A-Za-z0-9_./-]+):\s*\n(?:    [^\n]*\n)*?    kind:\s*["\']?output["\']?\s*$', lt, re.M)
            or re.search(r'^\s*exports_dir\s*:\s*["\']?([^"\'#\r\n]+)["\']?\s*$', lt, re.M)
        ):
            edir = _safe_rel(me.group(1), "60-exports")
    return did, (alias or did.lower()), is_single, sdir, edir


def _lookup_volumes_registry(ws_root: Path, dom: str) -> Tuple[Optional[Path], str]:
    vreg_p, vname = ws_root / "GewuSpace/catalog/volumes-registry.json", f"{dom}-data"
    if not vreg_p.exists() and not vreg_p.is_symlink(): return None, vname
    if vreg_p.is_symlink() or not vreg_p.is_file(): raise ValueError("E_SYMLINK_REFUSED: volumes-registry.json 禁止符号链接或非普通文件")
    try: obj = json.loads(vreg_p.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc: raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: volumes-registry.json 损坏：{exc}") from exc
    if not isinstance(obj, dict): raise ValueError("E_VOLUMES_CONFIG_CORRUPT: volumes-registry.json 顶层须为 JSON 对象")
    vbase_s = str(obj.get("volumes_dir") or "").strip() if isinstance(obj.get("volumes_dir"), str) else ""
    vols = obj.get("volumes")
    entries = list(vols.values()) if isinstance(vols, dict) else (vols if isinstance(vols, list) else [])
    for ent in (e for e in entries if isinstance(e, dict) and dom.casefold() in {str(e.get(k) or "").strip().casefold() for k in ("domain_id", "cli_alias") if e.get(k)}):
        if (vn := str(ent.get("volume_name") or "").strip()) and "/" not in vn and "\\" not in vn and ".." not in vn and not vn.startswith("."): vname = vn
        for pk in ("volumes_dir", "volume_dir", "path"):
            if pv := str(ent.get(pk) or "").strip():
                cand = Path(pv) if Path(pv).is_absolute() else (ws_root / pv)
                return (cand.parent if (pk in ("volume_dir", "path") and cand.name == vname) else cand), vname
        break
    return ((Path(vbase_s) if Path(vbase_s).is_absolute() else (ws_root / vbase_s)) if vbase_s else None), vname


def _resolve_vbase_and_name(ws_root: Path, dom: str) -> Tuple[Path, str]:
    emap, cf, rt = os.environ.get("GEWU_VOLUME_MAP", "").strip(), ws_root / ".runtime/volumes-config.json", ws_root / ".runtime"
    reg_base, vname = _lookup_volumes_registry(ws_root, dom)
    if emap:
        try:
            mp = json.loads(emap)
        except json.JSONDecodeError as exc:
            raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 非法 JSON：{exc}") from exc
        if not isinstance(mp, dict):
            raise ValueError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 须为 JSON 对象")
        if dom in mp or "*" in mp:
            raw_v = mp.get(dom) if dom in mp else mp["*"]
            if not isinstance(raw_v, str) or not raw_v.strip():
                raise ValueError("E_VOLUMES_CONFIG_CORRUPT: GEWU_VOLUME_MAP 路径不能为空")
            ep = Path(raw_v.strip()) if Path(raw_v.strip()).is_absolute() else (ws_root / raw_v.strip())
            if ep.exists() and ep.is_symlink():
                raise ValueError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
            return ep.resolve(), f"{dom}-data"
    if (rt.exists() and rt.is_symlink()) or cf.is_symlink():
        raise ValueError("E_SYMLINK_REFUSED: volumes-config.json 禁止符号链接")
    vd = ""
    if cf.exists():
        if not cf.is_file():
            raise ValueError("E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 须为普通文件")
        try:
            cfg_obj = json.loads(cf.read_text("utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 损坏：{exc}") from exc
        if not isinstance(cfg_obj, dict) or ("volumes_dir" in cfg_obj and cfg_obj["volumes_dir"] is not None and not isinstance(cfg_obj["volumes_dir"], str)):
            raise ValueError("E_VOLUMES_CONFIG_CORRUPT: volumes-config.json 结构非法")
        vd = str(cfg_obj.get("volumes_dir") or "").strip()
    dv = (Path(vd) if Path(vd).is_absolute() else (ws_root / vd)) if vd else (reg_base or (ws_root / "volumes"))
    if dv.exists() and dv.is_symlink():
        raise ValueError("E_SYMLINK_REFUSED: 数据卷目录禁止符号链接")
    return dv.resolve(), vname


def _resolve_vbase(ws_root: Path, dom: str) -> Path:
    return _resolve_vbase_and_name(ws_root, dom)[0]


def resolve_volume_dir(ws_root: Path, domain_id: str) -> Path:
    vbase, vname = _resolve_vbase_and_name(ws_root.resolve(), domain_id)
    dvol = vbase / vname
    if dvol.exists() and dvol.is_symlink():
        raise ValueError("E_SYMLINK_REFUSED: 域数据卷根目录禁止符号链接")
    return dvol


def resolve_scope_root(dom_dir: Path, raw_scope: str = "") -> Tuple[Path, str, str, str, str]:
    did, alias, is_single, sdir, edir = _read_dom_meta(dom_dir.resolve())
    dvol = resolve_volume_dir(Path(os.environ.get("GEWU_WORKSPACE_ROOT") or dom_dir.resolve().parent).resolve(), did)
    sc = str(raw_scope or "").strip()
    if sc.startswith("vol://"):
        if not (m := _VOL_URI_RE.match(sc)) or ".." in sc:
            raise ValueError(f"E_INVALID_SCOPE: 非法逻辑卷地址 {sc!r}")
        if m.group(1).casefold() not in {did.casefold(), dom_dir.name.casefold(), alias.casefold()}:
            raise ValueError(f"E_SCOPE_DOMAIN_MISMATCH: 逻辑卷域前缀不匹配 {sc!r}")
        sc = m.group(2)
    if is_single:
        return dvol, (sc or "default"), alias, sdir, edir
    if not sc or len(sc) > 80 or sc.startswith((".", "_")) or ".." in sc or _BAD_SC_RE.search(sc):
        raise ValueError(f"E_INVALID_SCOPE: 非法作用域标识 {raw_scope!r}")
    return within_fence(dvol, dvol / sc), sc, alias, sdir, edir


def resolve_workbench_dir(scope_root: Path, wb_id: str, system_dir: str = "90-system", *, project_wb: str = "") -> Path:
    if pw := str(project_wb or "").strip():
        if pw == "default":
            return within_fence(scope_root, scope_root / "60-workbench")
        proj_p = scope_root / "50-projects" / _safe_rel(pw)
        wb_name = "K02-workbench" if ((proj_p / "K02-workbench").is_dir() or not (proj_p / "60-workbench").is_dir()) else "60-workbench"
        return within_fence(scope_root, proj_p / wb_name)
    if not _WB_ID_RE.fullmatch(wid := str(wb_id or "").strip()):
        raise ValueError(f"E_INVALID_WORKBENCH_ID: 非法工作台编号 {wb_id!r}")
    return within_fence(scope_root, scope_root / _safe_rel(system_dir, "90-system") / "tmp" / wid)


def resolve_exports_dir(scope_root: Path, subpath: str = "", exports_dir: str = "60-exports") -> Path:
    ed = within_fence(scope_root, scope_root / _safe_rel(exports_dir, "60-exports"))
    return within_fence(ed, ed / _safe_rel(subpath)) if str(subpath or "").strip() else ed


def atomic_write_sandbox(scope_root: Path, target_path: Path, content: Union[str, bytes], *, system_dir: str = "90-system", exports_dir: str = "60-exports", allow_workbench: bool = False) -> Path:
    assert_writable()
    alw = [within_fence(scope_root, scope_root / _safe_rel(system_dir, "90-system") / "tmp"), within_fence(scope_root, scope_root / _safe_rel(exports_dir, "60-exports"))]
    if allow_workbench:
        alw.append(within_fence(scope_root, scope_root / "60-workbench"))
        try:
            rp = target_path.relative_to(scope_root).parts
            if len(rp) >= 4 and rp[0] in ("50-projects", "60-projects") and rp[2] in ("60-workbench", "K02-workbench"):
                alw.append(within_fence(scope_root, scope_root / rp[0] / _safe_rel(rp[1]) / rp[2]))
        except ValueError:
            pass
    dst = next((p for r in alw for p in ([within_fence(r, target_path)] if str(os.path.realpath(target_path)).startswith(str(os.path.realpath(r)) + os.sep) else [])), None)
    if dst is None or dst in alw:
        raise ValueError("E_DIRECT_VOLUME_WRITE_FORBIDDEN: 盒外脚本仅允许写入 <system_dir>/tmp/ 草稿台或 <exports_dir>/ 导出区")
    raw = content if isinstance(content, bytes) else str(content).replace("\r\n", "\n").encode("utf-8")
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gws-", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(raw)
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
        return dst
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def resolve_data_file(raw: str, scope: str = "") -> Path:
    if (p := Path(raw)).is_file() or (p.is_absolute() and not raw.startswith("vol://")):
        return p
    dd = os.environ.get("GEWU_CARTRIDGE_PATH", "").strip()
    ws = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or (Path(dd).resolve().parent if dd else Path(__file__).resolve().parents[3])).resolve()
    if raw.startswith("vol://") and len(pts := [x for x in raw[6:].split("/") if x]) >= 2:
        dom = next((d for d in ws.iterdir() if d.is_dir() and (d / "DOMAIN.md").is_file() and pts[0].casefold() in {d.name.casefold(), _read_dom_meta(d)[0].casefold(), _read_dom_meta(d)[1].casefold()}), None)
        if dom is not None:
            sc, rel = ("default", "/".join(pts[2:] if pts[1] == "default" else pts[1:])) if _read_dom_meta(dom)[2] else (pts[1], "/".join(pts[2:]))
            sr = resolve_scope_root(dom, sc)[0]
            return within_fence(sr, sr / _safe_rel(rel))
    if dd:
        try:
            sr = resolve_scope_root(Path(dd), scope or "default")[0]
            return within_fence(sr, sr / _safe_rel(raw))
        except ValueError:
            pass
    return p


def query_ro(ws_root: Path, cli_alias: str, scope: str = "", *, ids: Sequence[str] = (), obj_type: str = "", status: str = "", where: str = "", q: str = "", limit: int = 50, actor: str = "", badge: str = "") -> List[Dict[str, Any]]:
    gw, act, bdg, is_t3 = str((ws_root / "gewu").resolve()), (actor or os.environ.get("GEWU_ACTOR") or "Agent"), str(badge or os.environ.get("GEWU_BADGE") or "").strip(), (os.environ.get("GEWU_ISOLATION_TIER", "").strip().lower() == "tier3")
    base = [sys.executable, "-I", "-X", "utf8", "-B", gw, cli_alias, "query", "--mount-mode", "ro", "--actor", act, *(["--badge", bdg] if bdg else []), *(["--scope", scope] if scope else [])]
    def _call(extra: List[str]) -> Dict[str, Any]:
        pr = subprocess.run([*base, *extra], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
        return json.loads(pr.stdout) if pr.stdout.strip().startswith("{") else {"ok": False, "error_code": "E_QUERY_FAILED", "message": pr.stderr or pr.stdout}
    def _must_ok(res: Dict[str, Any]) -> Dict[str, Any]:
        if not res.get("ok"):
            raise ValueError(f"{res.get('error_code')}: {res.get('message')}")
        return res
    def _fetch_full(cid: str) -> Dict[str, Any]:
        it = dict(((_must_ok(_call(["--id", cid, "--lines", "1:200"])).get("data") or {}).get("items") or [{}])[0])
        tot = int(it.get("total_lines") or 0)
        parts = [str(it.get("body") or ""), *(str((((_must_ok(_call(["--id", cid, "--lines", f"{s}:{min(tot, s + 199)}"])).get("data") or {}).get("items") or [{}])[0]).get("body") or "") for s in range(201, tot + 1, 200))]
        joined, exp = "\n".join(parts), str(it.get("body_sha256") or "")
        if exp and sha16_bytes(joined) != exp and sha16_bytes(joined + "\n") == exp:
            joined += "\n"
        if (exp and sha16_bytes(joined) != exp) or (tot > 0 and len(joined.splitlines()) != tot):
            raise ValueError(f"E_TRUNCATED_BODY_DETECTED: {cid} 分页拼装正文不完整或摘要不一致（expected={exp or tot}）")
        for dk in ("body_spilled", "spilled_line_range", "line_range", "has_prev", "has_next"):
            it.pop(dk, None)
        it["body"] = joined
        return it
    def _ensure_full(raw_it: Dict[str, Any]) -> Dict[str, Any]:
        it = dict(raw_it)
        cid, bt, tot, exp = str(it.get("id") or ""), str(it.get("body") or ""), int(it.get("total_lines") or 0), str(it.get("body_sha256") or "")
        if cid and (it.get("body_spilled") or (tot > 0 and len(bt.splitlines()) < tot) or (exp and sha16_bytes(bt) != exp and sha16_bytes(bt + "\n") != exp)):
            return _fetch_full(cid)
        if exp and sha16_bytes(bt) != exp and sha16_bytes(bt + "\n") == exp:
            it["body"] = bt + "\n"
        return it
    if ids:
        out, clist, step = [], [str(x).strip() for x in ids if str(x).strip()], (12 if is_t3 else 50)
        for i in range(0, len(clist), step):
            chunk = clist[i : i + step]
            res = _call(["--id", ",".join(chunk)])
            if res.get("ok"):
                out.extend(_ensure_full(x) for x in ((res.get("data") or {}).get("items") or []))
                continue
            if res.get("error_code") != "E_ANTI_EXFIL_LINE_CAP":
                _must_ok(res)
            out.extend(_fetch_full(cid) for cid in chunk)
        return out
    out, tgt, cap, flt = [], max(1, int(limit)), (15 if is_t3 else 500), [*(["--type", obj_type] if obj_type else []), *(["--status", status] if status else []), *(["--where", where] if where else []), *(["--q", q] if q else [])]
    while len(out) < tgt:
        d = _must_ok(_call(["--limit", str(min(tgt - len(out), cap)), *(["--offset", str(len(out))] if out else []), *flt])).get("data") or {}
        hs = list(d.get("hits") or [])
        out.extend(hs)
        if not hs or not d.get("truncated"):
            break
    return out[:tgt]


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Stateless sandbox fence, path redactor & Tier-3 chunked RO query SDK")
    for fl in ("--domain-dir", "--scope", "--redact"): ap.add_argument(fl, default="")
    args = ap.parse_args(argv)
    if args.redact:
        sys.stdout.write(json.dumps({"ok": True, "redacted": redact_paths(args.redact)}, ensure_ascii=False) + "\n")
        return 0
    ddir = Path(args.domain_dir or os.environ.get("GEWU_CARTRIDGE_PATH") or "").resolve() if (args.domain_dir or os.environ.get("GEWU_CARTRIDGE_PATH")) else Path(__file__).resolve().parents[1]
    sr, sc, alias, sdir, edir = resolve_scope_root(ddir, args.scope or "DEMO-0001")
    sys.stdout.write(json.dumps({"ok": True, "scope": sc, "alias": alias, "system_dir": sdir, "exports_dir": edir, "uri": redact_paths(str(sr), scope_root=sr, domain_id=ddir.name, scope_id=sc)}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
