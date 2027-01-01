"""Single-layer pure-file IDStore: strict_root_clean, strict_fields, transitions, uid_ordered, assets & layouts."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import fnmatch, json, math, os, re, stat, subprocess, tempfile, time
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple
import xml.etree.ElementTree as ET

from .codec import (
    _LIST_HINT_KEYS, AUTO_END, AUTO_START, COMMON_TRACE_ORDER, KERNEL_MANAGED_ORDER,
    AttrDict, CodecError, TableCollection, WikilinkRef, compute_anchor_hashes,
    extract_tables, extract_wikilinks, iter_markdown_lines, parse_card_markdown,
    serialize_card_markdown, sha256_16, split_auto_footer, strip_inline_code,
    strip_template_comments, validate_mermaid_blocks,
)
from .expr import ExprError, compile_and_check_starlark, eval_expr, eval_star_rule
from .graph import (
    COLD_STATUSES, CausalGraph, _append_sec_re, core_body_for_freshness, extract_subitem_hashes,
    package_member_fields, parse_citation_ref, select_attachment_tmpl, validate_citation_ref,
)

TERMINAL_REUSE_STATUSES = COLD_STATUSES | frozenset({"done", "completed", "closed", "cancelled", "archived", "frozen"})
_BASE_FORBIDDEN_INIT_STS = TERMINAL_REUSE_STATUSES | frozenset({"approved", "released"})
_FM_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_ALIAS_RE = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_-]{0,47}$")
CARD_ID_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]{0,15})-([0-9]{4,}|[0-9a-f]{6,12})$")
CARD_STEM_PREFIX_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]{0,15}-(?:[0-9]{4,}|[0-9a-f]{6,12}))(?=$|[^0-9A-Za-z])")
UID_STEM_RE = re.compile(r"^([a-z][a-z0-9_]*)-([0-9]{4,}|[0-9a-f]{6,12})-(.+)$")
_BT_WL_TARGET_RE = re.compile(
    r"^(?:[A-Z][A-Za-z0-9_]*\d{2,}\b|[A-Za-z][A-Za-z0-9_]{0,15}-(?:[0-9]{4,}|[0-9a-f]{6,12})\b|[A-Z]{2,11}-[A-Z0-9\u4e00-\u9fff])"
)
_SPILL_MARKER_RE = re.compile(r"\[\.\.\.\s*(?:已自动溢写|已按总输出预算溢写|正文已自动溢写|rubric\s*其余)[^\n\]]*(?:_spills/|分段读取)[^\n\]]*\.\.\.\]")
MEDIA_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"})
MAX_ASSET_BYTES = 2 * 1024 * 1024
MAX_CARD_BODY_BYTES = 512 * 1024
MAX_APPEND_BODY_BYTES = 128 * 1024
BASE_SCAN_SKIP_DIRS = frozenset({"release", "reviews"})
_AUX_SKIP_DIRS = frozenset({"_shadows", "_rehearsals", "__pycache__"})
_RESERVED_STATE_FILES = frozenset({"gates.json", "mandate.json", "card-stems.json", "purged-receipts.json", "view-shas.json", "human-deleted.json"})

_SVG_FORBIDDEN_TAGS = frozenset({
    "script", "foreignobject", "iframe", "embed", "object", "applet", "animate",
    "animatemotion", "animatetransform", "set", "handler", "listener", "base", "link", "meta",
})
_SVG_URI_ATTRS = frozenset({"href", "src", "action", "formaction", "data", "poster"})
_SVG_SAFE_DATA_IMG_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|gif|webp);base64,[a-z0-9+/=]+$", re.I)
_SVG_DANGER_VAL_RE = re.compile(r"javascript:|vbscript:|data:text/html|data:image/svg|expression\s*\(|@import\b|url\s*\(\s*['\"]?\s*(?:https?:|//|javascript:|vbscript:|data:text/html|data:image/svg|file:)",
    re.I)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400


def is_link_or_junction(path: Path) -> bool:
    """Return True if path is a POSIX symlink or Windows symlink/NTFS junction."""
    try:
        if path.is_symlink(): return True
    except OSError: return True
    if os.name == "nt":
        isj = getattr(os.path, "isjunction", None)
        if callable(isj):
            try:
                if isj(path): return True
            except OSError: return True
        try:
            if getattr(path.lstat(), "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT: return True
        except OSError: pass
    return False


def _safe_samefile(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def _read_json_obj(path: Path) -> Dict[str, Any]:
    if not path.is_file() or is_link_or_junction(path): return {}
    try:
        data = json.loads(path.read_text("utf-8-sig"))
        return dict(data) if isinstance(data, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _read_state_json(path: Path) -> Dict[str, Any]:
    if is_link_or_junction(path): raise KernelError("E_SYMLINK_REFUSED", f"状态文件禁止符号链接：{path.name}", halt=True)
    if not path.exists(): return {}
    try:
        data = json.loads(path.read_text("utf-8-sig"))
        if isinstance(data, dict): return dict(data)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KernelError("E_STATE_FILE_CORRUPT", f"状态文件损坏（state/{path.name}）：{exc}", halt=True) from exc
    raise KernelError("E_STATE_FILE_CORRUPT", f"状态文件结构非法（state/{path.name}）", halt=True)


def _map_non_fenced_lines(body: str, fn: Callable[[str, bool], str]) -> str:
    clean, footer = split_auto_footer(body)
    if not clean: return (footer + "\n") if footer else ""
    out: List[str] = []
    for _, line, is_delim, in_fence, _ in iter_markdown_lines(clean.rstrip("\n")):
        if is_delim or in_fence:
            out.append(line)
        else:
            out.append(fn(line, line.lstrip().startswith("|")))
    res = "\n".join(out).strip() + "\n"
    return (res.rstrip() + "\n\n" + footer + "\n") if footer else res


def normalize_obsidian_tags(raw: Any) -> List[str]:
    if not isinstance(raw, (list, tuple)): return []
    out: List[str] = []
    for t in raw:
        s = re.sub(r"-{2,}", "-", re.sub(r"[^\w\u4e00-\u9fff/-]+", "-", str(t).strip().lstrip("#"))).strip("-/")
        if s:
            out.append(f"tag-{s}" if s.isdigit() else s)
    return list(dict.fromkeys(out))


def expand_and_audit_markdown(body: str, *, cid: str, title: str, expand: bool = True) -> str:
    """Expand {{id}}/{{title}} placeholders and reject backticked wikilinks or leftover placeholders."""
    clean, _ = split_auto_footer(body)
    out: List[str] = []
    for idx, line, is_delim, in_fence, _ in iter_markdown_lines(clean):
        if is_delim or in_fence:
            out.append(line)
            continue
        cur = line
        if expand and ("{{id}}" in cur or "{{title}}" in cur):
            cur = cur.replace("{{id}}", cid).replace("{{title}}", title)
        for bm in re.finditer(r"`\[\[([^`\[\]\n]+)\]\]`", cur):
            bt = bm.group(1).split("|", 1)[0].rstrip("\\").split("#", 1)[0].strip()
            if "/" in bt or bt.lower().endswith(".md") or _BT_WL_TARGET_RE.match(bt):
                raise KernelError("E_BACKTICK_WIKILINK",
                    f"卡片 {cid} 第 {idx} 行禁止用反引号包裹双链 `[[{bm.group(1)}]]`（会导致 Obsidian 双链失效），请改写为 [[{PurePosixPath(bt).stem}]]", blame_ids=[cid])
        stripped_cur = strip_inline_code(cur)
        if re.search(r"\{\{[^{}\n]+\}\}", stripped_cur):
            raise KernelError("E_UNRESOLVED_PLACEHOLDER", f"卡片 {cid} 第 {idx} 行残留未替换模板占位符 '{{{{...}}}}'", blame_ids=[cid])
        if _SPILL_MARKER_RE.search(stripped_cur):
            raise KernelError("E_SPILL_PLACEHOLDER_IN_BODY", f"卡片 {cid} 第 {idx} 行包含微内核查询溢写占位符，禁止将截断后的 query 预览正文回写覆盖原卡；请用 query --lines 分段读全或改用 --replace-span / --replace-section", blame_ids=[cid])
        out.append(cur)
    res = "\n".join(out).strip()
    return (res + "\n") if res else ""


class KernelError(RuntimeError):
    """Structured microkernel error carrying guard classification, blame_ids, and recovery argv."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        halt: bool = False,
        input_required: bool = False,
        blame_ids: Optional[List[str]] = None,
        recovery: Optional[List[str]] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.halt = halt
        self.input_required = input_required
        self.blame_ids = blame_ids or []
        self.recovery = recovery or []
        self.extra = extra or {}


def _wrap_attr(val: Any) -> Any:
    if isinstance(val, Mapping): return AttrDict({str(k): _wrap_attr(v) for k, v in val.items()})
    if isinstance(val, list): return [_wrap_attr(x) for x in val]
    return val


@dataclass
class CardRecord:
    id: str
    object_type: str
    scope: str
    status: str
    title: str
    meta: Dict[str, Any]
    body: str
    auto_footer: str
    rel_path: str
    body_sha256: str
    stored_body_sha256: str
    anchor_hashes: Dict[str, str] = field(default_factory=dict)
    tables: TableCollection = field(default_factory=lambda: TableCollection([], []))
    wikilinks: List[WikilinkRef] = field(default_factory=list)
    sidecars: Dict[str, Any] = field(default_factory=dict)

    def to_eval_proxy(self) -> AttrDict:
        proxy = AttrDict(self.meta)
        att_proxy = _wrap_attr(self.sidecars)
        proxy.update(
            {
                "id": self.id,
                "object_type": self.object_type,
                "scope": self.scope,
                "status": self.status,
                "title": self.title,
                "body": self.body,
                "tables": self.tables,
                "anchors": list(self.meta.get("anchors") or list(self.anchor_hashes.keys())),
                "attachments": att_proxy,
                "wikilink_targets": [w.target_token for w in self.wikilinks],
                "upstream_card_ids": [str(u).split("#", 1)[0].strip() for u in (self.meta.get("upstream_ids") or []) if str(u).strip()],
            }
        )
        for key in _LIST_HINT_KEYS:
            if key != "anchors":
                val = self.meta.get(key)
                if isinstance(val, (list, tuple)):
                    proxy[key] = list(val)
                elif val not in (None, ""):
                    proxy[key] = [str(val)]
                else:
                    proxy[key] = []
        for k, v in self.meta.items():
            if isinstance(v, (list, tuple)) and k not in proxy:
                proxy[k] = list(v)
        return proxy

    def clone(self) -> CardRecord:
        return CardRecord(
            id=self.id, object_type=self.object_type, scope=self.scope, status=self.status,
            title=self.title, meta=dict(self.meta), body=self.body, auto_footer=self.auto_footer,
            rel_path=self.rel_path, body_sha256=self.body_sha256, stored_body_sha256=self.stored_body_sha256,
            anchor_hashes=dict(self.anchor_hashes), tables=self.tables, wikilinks=list(self.wikilinks),
            sidecars=dict(self.sidecars),
        )


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sanitize_title_slug(title: str, max_len: int = 36) -> str:
    cleaned = re.sub(
        r"-{2,}",
        "-",
        re.sub(r"\s+", "-", re.sub(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+', "-", str(title or "").strip())),
    ).strip("-.")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("-.")
    return cleaned or "untitled"


def verify_substrate_manifest(domain_root: Path) -> Dict[str, Any]:
    """Verify sealed runtime/ firmware against substrate-manifest.json and workspace package registry."""
    rt_dir = domain_root / "runtime"
    mp = domain_root / "runtime/substrate-manifest.json"
    if is_link_or_junction(rt_dir) or is_link_or_junction(mp):
        raise KernelError("E_FIRMWARE_SYMLINK", "runtime/ 或 substrate-manifest.json 禁止符号链接", halt=True)
    if not mp.is_file():
        raise KernelError("E_FIRMWARE_MANIFEST_MISSING", "缺少封存固件清单 runtime/substrate-manifest.json", halt=True)
    try:
        manifest = json.loads(mp.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KernelError("E_FIRMWARE_MANIFEST_CORRUPT", "固件清单损坏", halt=True) from exc

    fmap = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    tampered: List[str] = [] if fmap else ["files (empty)"]
    rt_real = Path(os.path.realpath(rt_dir))
    for rel_s, exp_sha in sorted(fmap.items()):
        if not rel_s or rel_s.startswith(("/", "\\")) or ".." in PurePosixPath(rel_s).parts:
            tampered.append(f"{rel_s} (invalid_path)"); continue
        fp = rt_dir / rel_s
        if not fp.is_file() or is_link_or_junction(fp) or rt_real not in Path(os.path.realpath(fp)).parents:
            tampered.append(f"{rel_s} (missing)"); continue
        act16, exp_str = sha256_16(fp.read_bytes()), str(exp_sha)
        if (len(exp_str) == 16 and act16 != exp_str) or (len(exp_str) != 16 and not exp_str.startswith(act16)):
            tampered.append(f"{rel_s} (sha_mismatch)")

    for entry in sorted(rt_dir.rglob("*")):
        rrel = entry.relative_to(rt_dir)
        if rrel.as_posix() == "substrate-manifest.json": continue
        if is_link_or_junction(entry):
            tampered.append(f"{rrel.as_posix()} (symlink)"); continue
        if entry.is_dir(): continue
        if "__pycache__" in rrel.parts or entry.suffix in (".pyc", ".pyo"):
            tampered.append(f"{rrel.as_posix()} (unregistered_pycache)"); continue
        if rrel.as_posix() not in fmap:
            tampered.append(f"{rrel.as_posix()} (unregistered)")

    sdir_p = domain_root.parent / "GewuSpace"
    if is_link_or_junction(sdir_p): raise KernelError("E_REGISTRY_CORRUPT", "GewuSpace 目录禁止符号链接", halt=True)
    if sdir_p.is_dir():
        if is_link_or_junction(sdir_p / "packages"):
            raise KernelError("E_REGISTRY_CORRUPT", "GewuSpace/packages 目录禁止符号链接", halt=True)
        reg_p = sdir_p / "packages/registry.json"
        reg_lbl = "GewuSpace/packages/registry.json"
    else:
        reg_p = domain_root.parent / "packages/registry.json"
        reg_lbl = "packages/registry.json"

    if is_link_or_junction(reg_p): raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 禁止符号链接", halt=True)
    reg_entries: List[Dict[str, Any]] = []
    if reg_p.exists():
        if not reg_p.is_file(): raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 须为普通文件", halt=True)
        try:
            reg_obj = json.loads(reg_p.read_text("utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 损坏或无法解析：{exc}", halt=True) from exc
        if not isinstance(reg_obj, dict) or not isinstance(reg_obj.get("domains"), dict):
            raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 结构非法（缺少 domains 对象）", halt=True)
        # Prefer directory identity first, and also check manifest domain_id if distinct to prevent spoofing.
        dom_map = reg_obj["domains"]
        for key_cand in dict.fromkeys((domain_root.name, str(manifest.get("domain_id") or "").strip())):
            if key_cand and isinstance(dom_map.get(key_cand), dict):
                reg_entries.append(dom_map[key_cand])

    if fmap and reg_entries:
        live_fw_sha = sha256_16(json.dumps({k: str(v)[:16] for k, v in fmap.items()}, sort_keys=True))
        for reg_ent in reg_entries:
            exp_fw = reg_ent.get("firmware_files_sha16")
            if exp_fw and live_fw_sha != str(exp_fw):
                tampered.append("substrate-manifest.json (registry_mismatch)")
                break

    if tampered:
        raise KernelError("E_FIRMWARE_TAMPERED", "封存 runtime/ 固件哈希校验失败：" + ", ".join(tampered[:5]), halt=True, extra={"tampered_files": tampered})
    return {"checked": True, "status": "verified", "version": manifest.get("substrate_version", "2.0.0"), "hash_bits": 64}


_FENCE_REAL_CACHE: Dict[str, Tuple[int, int, Path]] = {}
_EPHEM_ROOT_CACHE: Dict[str, Tuple[str, bool]] = {}


def _lstat_link_and_exists(path: Path) -> Tuple[bool, bool, Any]:
    """Single-syscall symlink/junction, existence & stat check (fail-closed on non-ENOENT OSError)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False, False, None
    except OSError:
        return True, False, None
    if stat.S_ISLNK(st.st_mode):
        return True, True, st
    if os.name == "nt":
        if getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT:
            return True, True, st
        isj = getattr(os.path, "isjunction", None)
        if callable(isj):
            try:
                if isj(path): return True, True, st
            except OSError:
                return True, False, None
    return False, True, st


def assert_within_fence(fence_root: Path, candidate: Path, *, allow_missing_leaf: bool = True) -> Path:
    """Ensure candidate resides strictly inside fence_root with zero symlink or NTFS junction segments."""
    f_link, f_exists, fst = _lstat_link_and_exists(fence_root)
    if f_link: raise KernelError("E_SYMLINK_REFUSED", "受控围墙根目录禁止符号链接", halt=True)
    f_key = str(fence_root)
    if f_exists and fst is not None:
        cached_f = _FENCE_REAL_CACHE.get(f_key)
        if cached_f is not None and cached_f[0] == fst.st_dev and cached_f[1] == fst.st_ino:
            freal = cached_f[2]
        else:
            freal = Path(os.path.realpath(fence_root))
            if len(_FENCE_REAL_CACHE) >= 256: _FENCE_REAL_CACHE.clear()
            _FENCE_REAL_CACHE[f_key] = (fst.st_dev, fst.st_ino, freal)
    else:
        freal = Path(os.path.realpath(fence_root))
    base_probe = fence_root
    lexical_child = True
    try:
        rparts = list(candidate.relative_to(fence_root).parts)
    except ValueError:
        lexical_child = False
        creal = Path(os.path.realpath(candidate))
        if creal != freal and freal not in creal.parents:
            raise KernelError("E_BOUNDARY_ESCAPE", "路径越出受控围墙", halt=True)
        if is_link_or_junction(candidate): raise KernelError("E_SYMLINK_REFUSED", "受控数据卷内禁止符号链接", halt=True)
        rparts = list(creal.relative_to(freal).parts)
        base_probe = freal

    probe = base_probe
    last_i = len(rparts) - 1
    for i, part in enumerate(rparts):
        if part in ("..", ".", "") or ":" in part or "\\" in part or "/" in part or "\x00" in part:
            raise KernelError("E_BOUNDARY_ESCAPE", "检出非法路径穿越段", halt=True)
        probe = probe / part
        p_link, p_exists, _ = _lstat_link_and_exists(probe)
        if p_link: raise KernelError("E_SYMLINK_REFUSED", "受控数据卷内禁止符号链接", halt=True)
        if not p_exists and not allow_missing_leaf and i == last_i:
            raise KernelError("E_TARGET_MISSING", "目标文件不存在")
    if not lexical_child:
        res = Path(os.path.realpath(probe))
        if res != freal and freal not in res.parents: raise KernelError("E_BOUNDARY_ESCAPE", "真实物理路径越出围墙", halt=True)
    return probe


_TEMP_ROOT_NC = os.path.normcase(os.path.realpath(tempfile.gettempdir()))


def _should_fsync(path: Path) -> bool:
    eraw = os.environ.get("GEWU_EPHEMERAL_ROOT", "").strip()
    if not eraw or not os.path.isabs(eraw): return True
    try:
        cached_e = _EPHEM_ROOT_CACHE.get(eraw)
        if cached_e is None:
            eroot = os.path.realpath(eraw)
            enc = os.path.normcase(eroot)
            eligible = len(Path(eroot).parts) >= 3 and (Path(eroot).name == "trial_data" or os.path.commonpath([_TEMP_ROOT_NC, enc]) == _TEMP_ROOT_NC)
            if len(_EPHEM_ROOT_CACHE) >= 64: _EPHEM_ROOT_CACHE.clear()
            cached_e = (enc, eligible)
            _EPHEM_ROOT_CACHE[eraw] = cached_e
        enc, eligible = cached_e
        if not eligible: return True
        pnc = os.path.normcase(os.path.abspath(str(path.parent)))
        if pnc == enc or pnc.startswith(enc + os.sep):
            return False
        pnc_real = os.path.normcase(os.path.realpath(path.parent))
        return os.path.commonpath([enc, pnc_real]) != enc
    except (OSError, ValueError):
        return True


def atomic_write_bytes(path: Path, data: bytes, *, mode: int = 0o644) -> None:
    """Atomically write bytes with fsync, chmod, and Windows PermissionError replace retries."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".gw-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
            fp.flush()
            if _should_fsync(path): os.fsync(fp.fileno())
        os.chmod(tmp, mode)
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 5: raise
                time.sleep(0.02 * (attempt + 1))
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def atomic_write_text(path: Path, content: str, *, mode: int = 0o644) -> None:
    atomic_write_bytes(path, content.replace("\r\n", "\n").encode("utf-8"), mode=mode)


def _atomic_write_card_with_case_rename(
    old_path: Optional[Path],
    new_path: Path,
    content: str,
    *,
    cleanup_stop_root: Optional[Path] = None,
    keep_dir_names: Set[str] = frozenset(),
) -> None:
    """Safely write a card file and remove old_path without losing data on case-insensitive filesystems."""
    if old_path is not None and _safe_samefile(old_path, new_path):
        if old_path.name == new_path.name:
            atomic_write_text(new_path, content)
            return
        # Case-only rename on APFS/NTFS: stage new content, move old aside, place new name, then unlink old backup.
        new_path.parent.mkdir(parents=True, exist_ok=True)
        fd_new, tmp_new = tempfile.mkstemp(prefix=".gw-case-", suffix=".tmp", dir=str(new_path.parent))
        tmp_bak = new_path.parent / f".gw-case-bak-{os.urandom(4).hex()}.tmp"
        moved_old = False
        try:
            with os.fdopen(fd_new, "wb") as fp:
                fp.write(content.replace("\r\n", "\n").encode("utf-8"))
                fp.flush()
                if _should_fsync(new_path): os.fsync(fp.fileno())
            os.chmod(tmp_new, 0o644)
            os.replace(old_path, tmp_bak)
            moved_old = True
            os.replace(tmp_new, new_path)
            try:
                os.unlink(tmp_bak)
            except OSError:
                pass
            return
        except BaseException:
            if moved_old and tmp_bak.exists() and not old_path.exists():
                try:
                    os.replace(tmp_bak, old_path)
                except OSError:
                    pass
            try:
                if os.path.exists(tmp_new):
                    os.unlink(tmp_new)
            except OSError:
                pass
            raise

    atomic_write_text(new_path, content)
    if old_path is not None and old_path.is_file() and not _safe_samefile(old_path, new_path):
        old_path.unlink()
        if cleanup_stop_root is not None:
            _cleanup_empty_parents(old_path.parent, cleanup_stop_root, keep_dir_names)


@contextmanager
def file_lock(lf: Path) -> Iterator[None]:
    """Cross-platform exclusive advisory file lock with Windows 1-byte placeholder and retry."""
    lf.parent.mkdir(parents=True, exist_ok=True)
    if is_link_or_junction(lf): raise KernelError("E_LOCK_SYMLINK", "锁文件禁止符号链接", halt=True)
    with lf.open("a+b") as fp:
        if os.name == "nt":
            import msvcrt

            fp.seek(0, os.SEEK_END)
            if fp.tell() == 0:
                fp.write(b"\x00")
                fp.flush()
            locked = False
            for attempt in range(50):
                try:
                    fp.seek(0)
                    msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if attempt == 49:
                        fp.seek(0)
                        msvcrt.locking(fp.fileno(), msvcrt.LK_LOCK, 1)
                        locked = True
                        break
                    time.sleep(0.02)
            try:
                yield
            finally:
                if locked:
                    fp.seek(0)
                    msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


def _validate_rel_subpath(raw: str, label: str) -> str:
    s = str(raw or "").strip()
    if not s or s.startswith(("/", "\\", "~")) or s.endswith("/") or ":" in s or "\\" in s or "\x00" in s:
        raise KernelError("E_BOUNDARY_ESCAPE", f"非法受控目录路径 {label}={raw!r}", halt=True)
    parts = s.split("/")
    if any((not p) or p in (".", "..") or p.startswith(".") or any(ord(c) < 32 for c in p) for p in parts):
        raise KernelError("E_BOUNDARY_ESCAPE", f"非法受控目录路径段 {label}={raw!r}", halt=True)
    return s


def parse_sidecar_shas(raw: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in raw if isinstance(raw, (list, tuple)) else ():
        s = str(item or "").strip()
        if "=" in s:
            k, v = s.split("=", 1)
            if k.strip() and len(v.strip()) == 16:
                out[k.strip()] = v.strip()
    return out


def expand_attachment_path(
    scope_root: Path,
    path_tmpl: str,
    cid: str,
    meta: Mapping[str, Any],
    *,
    card_rel: str = "",
    partition_dir: str = "",
    status_bucket: str = "",
    slug: str = "",
    strict: bool = True,
) -> Tuple[str, Optional[Path]]:
    miss: List[str] = []
    cdir = PurePosixPath(card_rel).parent.as_posix() if card_rel else ""
    if cdir == ".":
        cdir = ""
    pdir = partition_dir.strip("/")
    eff_slug = slug or sanitize_title_slug(str(meta.get("title") or cid))

    def _rep(match: re.Match[str]) -> str:
        vn = match.group(1)
        if vn == "id": return cid
        if vn == "slug": return eff_slug
        if vn == "card_dir":
            if not cdir:
                miss.append(vn)
                return ""
            return _validate_rel_subpath(cdir, "card_dir")
        if vn == "partition":
            if not pdir:
                miss.append(vn)
                return ""
            return _validate_rel_subpath(pdir, "partition")
        if vn == "status_bucket":
            if not status_bucket:
                miss.append(vn)
                return ""
            return _validate_rel_subpath(status_bucket, "status_bucket")
        rv = meta.get(vn)
        vs = str(rv).strip() if isinstance(rv, (str, int)) and not isinstance(rv, bool) else ""
        if not vs:
            miss.append(vn)
            return ""
        if any(c in vs for c in ("/", "\\", ":", "\x00")) or ".." in vs:
            raise KernelError("E_BOUNDARY_ESCAPE", f"卡片 {cid} 伴生路径变量 '{vn}' 含非法路径穿越字符", halt=True, blame_ids=[cid])
        return vs

    exp = re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", _rep, str(path_tmpl or "").strip()).strip()
    while exp.startswith("./"):
        exp = exp[2:]
    if miss or not exp:
        if strict:
            raise KernelError("E_SIDECAR_PATH_VAR_MISSING", f"卡片 {cid} 伴生路径模板缺少变量：{', '.join(miss) or path_tmpl}", blame_ids=[cid])
        return "", None
    rel = _validate_rel_subpath(exp, "attachment_path")
    return rel, assert_within_fence(scope_root, scope_root / rel)


def _dir_tree_sha16(files_map: Mapping[str, bytes]) -> str:
    manifest = "\n".join(f"{k}:{sha256_16(v)}" for k, v in sorted(files_map.items()))
    return sha256_16(manifest)


def _parse_attach_arg(raw: Any, cid: str) -> Dict[str, str]:
    if raw in (None, "", [], {}): return {}
    out: Dict[str, str] = {}
    if isinstance(raw, Mapping):
        for k, v in raw.items():
            ks, vs = str(k or "").strip(), str(v or "").strip()
            if not ks or not vs:
                raise KernelError("E_INVALID_ATTACH_SYNTAX", f"卡片 {cid} attach 槽位名与源路径均不能为空", blame_ids=[cid])
            out[ks] = vs
        return out
    items = [raw] if isinstance(raw, str) else (list(raw) if isinstance(raw, (list, tuple)) else None)
    if items is None:
        raise KernelError("E_INVALID_ATTACH_SYNTAX", f"卡片 {cid} attach 须为字典或 'slot=path' 列表", blame_ids=[cid])
    for it in items:
        s = str(it or "").strip()
        if "=" not in s:
            raise KernelError("E_INVALID_ATTACH_SYNTAX", f"卡片 {cid} --attach '{s}' 须为 'slot=rel_path'", blame_ids=[cid])
        ks, vs = s.split("=", 1)
        if not ks.strip() or not vs.strip():
            raise KernelError("E_INVALID_ATTACH_SYNTAX", f"卡片 {cid} --attach '{s}' 槽位名与路径不能为空", blame_ids=[cid])
        out[ks.strip()] = vs.strip()
    return out


@contextmanager
def scope_write_lock(scope_root: Path, system_dir_name: str) -> Iterator[None]:
    sdir = _validate_rel_subpath(system_dir_name, "system_dir")
    lf = assert_within_fence(scope_root, scope_root / sdir / "tmp/.kernel.lock")
    with file_lock(lf):
        yield


def _cleanup_empty_parents(leaf_parent: Path, stop_root: Path, keep_names: Set[str] = frozenset()) -> None:
    cur = leaf_parent
    sr = stop_root.resolve()
    while cur.exists() and cur.resolve() != sr and sr in cur.resolve().parents:
        if cur.name in keep_names or any(p.name != ".DS_Store" for p in cur.iterdir()): break
        if (cur / ".DS_Store").is_file():
            (cur / ".DS_Store").unlink()
        try:
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def _cleanup_empty_tree(root_dir: Path, stop_root: Path, keep_names: Set[str] = frozenset()) -> None:
    if root_dir.is_dir() and not is_link_or_junction(root_dir):
        for sub in sorted(root_dir.rglob("*"), reverse=True):
            if sub.is_dir() and not is_link_or_junction(sub):
                _cleanup_empty_parents(sub, root_dir, keep_names)
    _cleanup_empty_parents(root_dir, stop_root, keep_names)


def _tx_move_companion_files(moves: Sequence[Tuple[Path, Path, bytes]], commit_fn: Callable[[], None], *, extra_unlinks: Sequence[Path] = (), src_cleanup_roots: Sequence[Tuple[Path, Path, Set[str]]] = (), dst_rollback_root: Optional[Path] = None) -> None:
    written: List[Path] = []
    try:
        for _, dst_f, raw_b in moves:
            atomic_write_bytes(dst_f, raw_b); written.append(dst_f)
        commit_fn()
    except BaseException:
        for wf in reversed(written):
            try:
                if wf.is_file() and not is_link_or_junction(wf):
                    wf.unlink()
                    if dst_rollback_root is not None: _cleanup_empty_parents(wf.parent, dst_rollback_root)
            except OSError: pass
        raise
    for src_f, dst_f, _ in moves:
        try:
            if src_f.is_file() and not is_link_or_junction(src_f) and not _safe_samefile(src_f, dst_f): src_f.unlink()
        except OSError: pass
    for ef in extra_unlinks:
        try:
            if ef.is_file() and not is_link_or_junction(ef): ef.unlink()
        except OSError: pass
    for c_dir, stop_r, keep_n in src_cleanup_roots:
        if c_dir.is_dir(): _cleanup_empty_tree(c_dir, stop_r, keep_n)


def _rewrite_companions_on_reassign(old_pdir: Path, new_pdir: Path, card_mp: Path, sp: Mapping[str, Any], cid: str, nid: str, old_sha: str, ncb: str, nsha: str) -> List[Tuple[Path, Path, bytes]]:
    si_cfg = sp.get("subitem_index") if isinstance(sp.get("subitem_index"), Mapping) else {}
    id_k, sha_k, txt_k = str(si_cfg.get("id_key") or "id"), str(si_cfg.get("sha_key") or "sha16"), str(si_cfg.get("text_key") if si_cfg.get("text_key") is not None else "text")
    ncb_lns = ncb.replace("\r\n", "\n").splitlines(keepends=True)
    sub_map: Dict[str, Tuple[str, str]] = {}; moves: List[Tuple[Path, Path, bytes]] = []
    id_tok_re = re.compile(rf"(^|-)({re.escape(cid)})(?=-|\.|$)")
    for comp_f in sorted(old_pdir.rglob("*"), key=lambda p: (0 if p.suffix.lower() == ".json" else 1, p.as_posix())):
        if not comp_f.is_file() or is_link_or_junction(comp_f) or _safe_samefile(comp_f, card_mp): continue
        c_parts = list(comp_f.relative_to(old_pdir).parts); c_parts[-1] = id_tok_re.sub(rf"\g<1>{nid}", c_parts[-1])
        dst_cf = assert_within_fence(new_pdir, new_pdir / PurePosixPath(*c_parts).as_posix())
        raw_cb, ext_l = comp_f.read_bytes(), comp_f.suffix.lower()
        if ext_l == ".json":
            try:
                obj = json.loads(raw_cb.decode("utf-8"))
                if isinstance(obj, dict):
                    for ok, ov in list(obj.items()):
                        if isinstance(ov, str):
                            if ov == cid: obj[ok] = nid
                            elif ov == old_sha and ok.endswith(("sha16", "sha256")): obj[ok] = nsha
                        elif isinstance(ov, list):
                            ch_c = False
                            for ent in (e for e in ov if isinstance(e, dict)):
                                if txt_k and isinstance(ent.get(txt_k), str) and isinstance(ent.get("first"), int) and isinstance(ent.get("last"), int):
                                    f_ln, l_ln = int(ent["first"]), int(ent["last"])
                                    ntxt = "".join(ncb_lns[f_ln - 1 : l_ln]) if (1 <= f_ln <= l_ln <= len(ncb_lns)) else re.sub(rf"^(#\s+){re.escape(cid)} ", rf"\1{nid} ", ent[txt_k], count=1, flags=re.M)
                                    n_ssha = sha256_16(ntxt); ent[txt_k] = ntxt
                                    if isinstance(ent.get("chars"), int): ent["chars"] = len(ntxt); ch_c = True
                                    if sha_k in ent: ent[sha_k] = n_ssha
                                    if str(ent.get(id_k) or "").strip(): sub_map[str(ent[id_k]).strip()] = (n_ssha, ntxt)
                                for ek in ("id", "full_id", "file", "source_id", id_k):
                                    if isinstance(ent.get(ek), str): ent[ek] = nid if ent[ek] == cid else id_tok_re.sub(rf"\g<1>{nid}", ent[ek])
                            if ch_c and isinstance(obj.get("total_chars"), int):
                                obj["total_chars"] = sum(int(x.get("chars") or 0) for x in ov if isinstance(x, dict))
                    raw_cb = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            except (UnicodeDecodeError, json.JSONDecodeError): pass
        elif ext_l == ".md":
            try:
                fm, b_md, ft_md = parse_card_markdown(raw_cb.decode("utf-8"))
                for fk, fv in list(fm.items()):
                    if isinstance(fv, str):
                        if fv == cid: fm[fk] = nid
                        elif fv == old_sha and fk.endswith(("sha16", "sha256")): fm[fk] = nsha
                        elif fk == "id": fm[fk] = id_tok_re.sub(rf"\g<1>{nid}", fv)
                fid_s = str(fm.get("id") or "")
                hit_sub = next((v for k, v in sub_map.items() if fid_s == f"{nid}-{k}"), None)
                if hit_sub is not None:
                    n_ssha, n_stxt = hit_sub
                    for fk, fv in list(fm.items()):
                        if isinstance(fv, str) and fk.endswith(("sha16", "sha256")) and fv != nsha: fm[fk] = n_ssha
                    b_md = f"{b_md.split(chr(10)*2, 1)[0].replace(f'[[{cid}-', f'[[{nid}-')}\n\n{n_stxt.rstrip()}\n" if (b_md.lstrip().startswith(">") and "\n\n" in b_md) else f"{n_stxt.rstrip()}\n"
                else:
                    b_md = re.sub(rf"\[\[(?P<pre>[A-Z]+-)?{re.escape(cid)}(?=-|\]|\|)", rf"[[\g<pre>{nid}", re.sub(rf"^(#\s+){re.escape(cid)}(?=\s|$)", rf"\1{nid}", b_md, count=1, flags=re.M))
                raw_cb = serialize_card_markdown(fm, b_md, auto_footer=ft_md).encode("utf-8")
            except (UnicodeDecodeError, CodecError): pass
        moves.append((comp_f, dst_cf, raw_cb))
    return moves


def _map_outside_inline_code(line: str, fn: Callable[[str], str]) -> str:
    """Apply fn only to text segments outside CommonMark inline backtick code spans."""
    if "`" not in line: return fn(line)
    out: List[str] = []; n, i, plain_start = len(line), 0, 0
    while i < n:
        if line[i] != "`": i += 1; continue
        run_end = i
        while run_end < n and line[run_end] == "`": run_end += 1
        ticks, j, close_at = run_end - i, run_end, -1
        while j < n:
            if line[j] == "`":
                ce = j
                while ce < n and line[ce] == "`": ce += 1
                if ce - j == ticks: close_at = ce; break
                j = ce
            else: j += 1
        if close_at != -1:
            if i > plain_start: out.append(fn(line[plain_start:i]))
            out.append(line[i:close_at]); i = plain_start = close_at
        else: i = run_end
    if plain_start < n: out.append(fn(line[plain_start:]))
    return "".join(out)


def _recal_assets(body: str, card_rel: str, sdir: str) -> str:
    pref = ("../" * len(PurePosixPath(card_rel).parent.parts)) + f"{sdir}/assets/"
    pat = re.compile(r"(?:\.\./)*" + re.escape(f"{sdir}/assets/") + r"([0-9a-f]{16}\.[a-z0-9]+)")
    return _map_non_fenced_lines(body, lambda ln, _in_tbl: _map_outside_inline_code(ln, lambda seg: pat.sub(lambda m: pref + m.group(1), seg)))


def _split_quoted_csv(raw: str) -> List[str]:
    """Split a comma-separated string while respecting single/double quotes."""
    items: List[str] = []
    cur: List[str] = []
    in_s = False
    in_d = False
    esc = False
    for ch in raw:
        if esc:
            cur.append(ch)
            esc = False
            continue
        if ch == "\\" and in_d:
            cur.append(ch)
            esc = True
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
            continue
        if ch == '"' and not in_s:
            in_d = not in_d
            continue
        if ch == "," and not in_s and not in_d:
            part = "".join(cur).strip()
            if part:
                items.append(part)
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        items.append(tail)
    return items


def _audit_svg_document(stxt: str, name: str, cid: str) -> None:
    """Strictly parse and audit an SVG XML document for scripts, entities, handlers, and unsafe URIs."""
    if "\x00" in stxt or not re.search(r"<svg[\s>]", stxt, re.I) or "</svg>" not in stxt.lower():
        raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图缺少有效闭合 <svg> 根元素：{name}", blame_ids=[cid])
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", stxt, re.I):
        raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图包含禁用 DTD 或外部实体声明：{name}", blame_ids=[cid], halt=True)
    try:
        root = ET.fromstring(stxt)
    except ET.ParseError as exc:
        raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图 XML 语法非法：{name}（{exc}）", blame_ids=[cid]) from exc
    root_tag = root.tag.rsplit("}", 1)[-1].lower()
    if root_tag != "svg": raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图根元素须为 <svg>：{name}", blame_ids=[cid])

    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1].lower() if isinstance(elem.tag, str) else ""
        if tag in _SVG_FORBIDDEN_TAGS:
            raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图包含禁用脚本、动画或嵌入元素 <{tag}>：{name}", blame_ids=[cid], halt=True)
        if tag == "style" and elem.text:
            style_norm = re.sub(r"[\s\x00-\x1f]+", "", elem.text)
            if _SVG_DANGER_VAL_RE.search(elem.text) or _SVG_DANGER_VAL_RE.search(style_norm):
                raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图 <style> 包含禁用外链或脚本表达式：{name}", blame_ids=[cid], halt=True)
        for ak, av in elem.attrib.items():
            al = ak.rsplit("}", 1)[-1].lower()
            if al.startswith("on"):
                raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图包含禁用事件属性 '{al}'：{name}", blame_ids=[cid], halt=True)
            av_str = str(av or "")
            av_compact = re.sub(r"[\s\x00-\x1f]+", "", av_str)
            if _SVG_DANGER_VAL_RE.search(av_str) or _SVG_DANGER_VAL_RE.search(av_compact):
                raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图属性 '{al}' 包含禁用脚本或危险协议：{name}", blame_ids=[cid], halt=True)
            if al in _SVG_URI_ATTRS or al.endswith("href"):
                if av_compact and not av_compact.startswith("#") and not _SVG_SAFE_DATA_IMG_RE.match(av_compact):
                    raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图属性 '{al}' 禁止外链或非安全图片 URI：{name}", blame_ids=[cid], halt=True)


class IDStore:
    """Single-layer pure-file card repository, transactional batch writer, and declarative view projector."""

    def __init__(
        self,
        domain_cfg: Dict[str, Any],
        scope_root: Path,
        scope_id: str,
        *,
        mount_mode: str = "rw",
        domain_root: Optional[Path] = None,
        volumes_root: Optional[Path] = None,
        ipc_mode: bool = False,
    ) -> None:
        self.cfg = domain_cfg
        self.scope_root = scope_root
        self.scope_id = scope_id
        self.mount_mode = mount_mode
        self.ipc_mode = bool(ipc_mode)
        cfg_dr = Path(str(domain_cfg["_domain_root"])) if domain_cfg.get("_domain_root") else None
        self.domain_root = (
            domain_root.resolve()
            if domain_root is not None
            else (cfg_dr.resolve() if (cfg_dr and cfg_dr.is_dir()) else Path(__file__).resolve().parents[2])
        )
        st = domain_cfg.get("storage") or {}
        lay = domain_cfg.get("layout") or {}
        self.scope_mode = str(st.get("scope_mode") or "scoped_instance")
        if volumes_root is not None:
            self.volumes_root = volumes_root.resolve()
        else:
            self.volumes_root = (self.scope_root.parent.resolve() if self.scope_mode == "singleton" else self.scope_root.parent.parent.resolve())

        raw_sdir = str(st.get("system_dir") or "").strip()
        if not raw_sdir: raise KernelError("E_MISSING_SYSTEM_DIR", "schema/layout.yaml 缺少必选字段 system_dir", halt=True)
        self.system_dir_name = _validate_rel_subpath(raw_sdir, "system_dir")
        self.cold_dir_name = (_validate_rel_subpath(str(lay["cold_dir"]), "cold_dir") if str(lay.get("cold_dir") or "").strip() else "")
        self.system_subdirs = [_validate_rel_subpath(str(x), "system_subdirs") for x in (lay.get("system_subdirs") or []) if str(x).strip()]
        self.snapshot_ignore_dirs = [
            _validate_rel_subpath(str(x), "snapshot_ignore_dirs")
            for x in (lay.get("snapshot_ignore_dirs") or [])
            if str(x).strip()
        ]
        da_raw = lay.get("decision_archive") if isinstance(lay.get("decision_archive"), Mapping) else {}
        self.decision_archive: Dict[str, str] = (
            {
                "subdir": _validate_rel_subpath(str(da_raw["subdir"]), "decision_archive.subdir"),
                "prefix": str(da_raw["prefix"]).strip().upper(),
                "doc_type": str(da_raw["doc_type"]).strip(),
                "title_suffix": str(da_raw.get("title_suffix") or "消疑裁决记录").strip(),
            }
            if (da_raw and da_raw.get("subdir") and da_raw.get("prefix") and da_raw.get("doc_type"))
            else {}
        )
        self.init_dirs = [_validate_rel_subpath(str(x), "init_dirs") for x in (lay.get("init_dirs") or [])]
        self.zones: Dict[str, Dict[str, Any]] = {str(zk).strip(): dict(zv) for zk,
            zv in (lay.get("zones") or {}).items() if isinstance(zv, Mapping) and str(zk).strip()}
        self.projection_dir_name = next((_validate_rel_subpath(zk, "zones.projection") for zk, zv in self.zones.items() if zv.get("kind") == "projection" and not zv.get("path_glob")),
            "")
        self.staging_zones: Dict[str, Dict[str, Any]] = {zk: zv for zk, zv in self.zones.items() if zv.get("kind") == "staging"}
        self.unmanaged_zones: Dict[str, Dict[str, Any]] = {zk: zv for zk, zv in self.zones.items() if zv.get("kind") == "unmanaged"}
        self.output_zones: Dict[str, Dict[str, Any]] = {zk: zv for zk, zv in self.zones.items() if zv.get("kind") == "output"}
        self.external_mount_zones: Dict[str, Dict[str, Any]] = {zk: zv for zk, zv in self.zones.items() if zv.get("kind") == "external_mount"}
        for fd in (
            self.system_dir_name,
            *([self.projection_dir_name] if self.projection_dir_name else ()),
            *(zk for zk, zv in self.zones.items() if not zv.get("path_glob")),
            *self.init_dirs,
        ):
            assert_within_fence(self.scope_root, self.scope_root / _validate_rel_subpath(fd, "zone_dir"))

        self.id_mode = str(lay.get("id_mode") or "compact_hash").strip()
        self.strict_root_clean = bool(lay.get("strict_root_clean", False))
        self.require_question_sha = bool(lay.get("require_expected_sha_on_question", False))
        self.scan_skip_dirs = BASE_SCAN_SKIP_DIRS | {str(x).strip() for x in (lay.get("scan_skip_dirs") or []) if str(x).strip()}
        v_ri = (domain_cfg.get("views") or {}).get("root_index") if isinstance(domain_cfg.get("views"), Mapping) else None
        ri_file = str(v_ri.get("file") or "INDEX.md").strip() if isinstance(v_ri, Mapping) else ""
        self.allowed_root_files = {str(x) for x in (lay.get("root_files") or [])} | ({ri_file} if ri_file else set())
        self.strict_fields = bool(domain_cfg.get("strict_fields", False))
        self.objects = dict(domain_cfg.get("objects") or {})
        self.dicts = domain_cfg.get("dicts") or AttrDict()
        self.star_prog = compile_and_check_starlark(str(domain_cfg.get("star_rules_src") or ""))
        self.prefix_to_type = {str(sp["prefix"]): ot for ot, sp in self.objects.items()}
        self.alias_to_type = {**{str(sp["prefix"]).lower(): ot for ot, sp in self.objects.items()}, **{ot.lower(): ot for ot in self.objects}}
        dgrp: Dict[str, List[str]] = {}
        for ot, sp in self.objects.items():
            for rd in dict.fromkeys([str(sp.get("dir") or "").strip("/"), *(str(x).strip("/") for x in (sp.get("scan_dirs") or []))]):
                if rd:
                    dgrp.setdefault(rd, []).append(ot)
        self.shared_dir_ots: Dict[str, List[str]] = {k: v for k, v in dgrp.items() if len(v) > 1}

    def _read_md(self, mp: Path) -> str:
        try:
            return mp.read_text("utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise KernelError("E_CORRUPT_CARD_FILE", f"卡片文件读取失败（{mp.relative_to(self.scope_root).as_posix()}）：{exc}", halt=True) from exc

    def _parse_md(self, mp: Path, raw: str) -> Tuple[Dict[str, Any], str, str]:
        try:
            return parse_card_markdown(raw)
        except CodecError as exc:
            raise KernelError(exc.code, f"卡片 {mp.relative_to(self.scope_root).as_posix()} 解析失败：{exc.message}", halt=True) from exc

    def resolve_object_type(self, raw: str, *, for_new: bool = False) -> str:
        ot = self.alias_to_type.get(str(raw or "").strip().lower(), "")
        if ot in self.objects: return ot
        alw = ", ".join(f"{k}[{str(v['prefix']).lower()}]" if str(v["prefix"]).lower() != k else k for k, v in self.objects.items())
        msg = (f"新建卡片须指定合法 --type（可选：{alw}）" if (for_new and not str(raw or "").strip()) else f"未知对象类型 '{raw}'（可选：{alw}）")
        raise KernelError("E_UNKNOWN_OBJECT_TYPE", msg, recovery=[self.cfg["cli_alias"], "capabilities"])

    def assert_writable(self) -> None:
        if self.mount_mode == "ro": raise KernelError("E_READONLY_MOUNT", "当前数据卷为只读（ro）挂载，拒绝写入", halt=True)

    def _match_zone(self, rel_path: str, kinds: Optional[Set[str]] = None) -> Tuple[str, Optional[Dict[str, Any]]]:
        rel = rel_path.strip("/")
        if not rel: return "", None
        for zk, zv in self.zones.items():
            if kinds is not None and str(zv.get("kind") or "") not in kinds: continue
            pg = str(zv.get("path_glob") or "").strip("/")
            if pg:
                if fnmatch.fnmatchcase(rel, pg) or fnmatch.fnmatchcase(rel, f"{pg}/*"): return zk, zv
            else:
                zpre = zk.strip("/")
                if rel == zpre or rel.startswith(f"{zpre}/"): return zk, zv
        return "", None

    def _status_bucket(self, sp: Mapping[str, Any], status: str) -> str:
        sb = sp.get("status_buckets")
        if not isinstance(sb, Mapping) or not sb: return ""
        return str(sb.get(status, sb.get("_default", "")) or "").strip("/")

    def _expand_slot(
        self, sp: Mapping[str, Any], scfg: Mapping[str, Any], cid: str, meta: Mapping[str, Any],
        *, card_rel: str, status: Optional[str] = None, slug: str = "", strict: bool = False,
    ) -> Tuple[str, Optional[Path]]:
        st_val = str(meta.get("status") or "") if status is None else status
        return expand_attachment_path(self.scope_root, select_attachment_tmpl(scfg, meta, self.dicts), cid, meta, card_rel=card_rel,
            partition_dir=str(sp.get("dir") or ""), status_bucket=self._status_bucket(sp, st_val), slug=slug, strict=strict)

    def _make_card_record(
        self, cid: str, ot: str, status: str, title: str, meta: Dict[str, Any], body: str,
        footer: str, rel_path: str, bsha: str, ssha: str, *,
        staged_files: Optional[Mapping[str, bytes]] = None, fallback_rel: str = "",
        staged_dirs: Optional[Mapping[str, Mapping[str, bytes]]] = None,
    ) -> CardRecord:
        return CardRecord(
            id=cid, object_type=ot, scope=str(meta.get("scope") or self.scope_id), status=status,
            title=title, meta=meta, body=body, auto_footer=footer, rel_path=rel_path,
            body_sha256=bsha, stored_body_sha256=ssha, anchor_hashes=compute_anchor_hashes(body, meta),
            tables=extract_tables(body), wikilinks=extract_wikilinks(body),
            sidecars=self._load_json_sidecars(
                ot, cid, meta, staged_files, card_rel=rel_path,
                fallback_card_rel=fallback_rel, staged_dirs=staged_dirs,
            ),
        )

    def _card_fence(self, sp: Mapping[str, Any], rel_path: str) -> Path:
        bdir = str(sp["dir"]).strip("/")
        if rel_path.startswith(f"{bdir}/") or rel_path == bdir: return self.scope_root / bdir
        for sd in sp.get("scan_dirs") or ():
            sds = str(sd).strip("/")
            if sds and (rel_path.startswith(f"{sds}/") or rel_path == sds): return self.scope_root / sds
        top = PurePosixPath(rel_path).parts[0] if PurePosixPath(rel_path).parts else bdir.split("/", 1)[0]
        return self.scope_root / top

    def _ensure_card_init_subdirs(self, sp: Mapping[str, Any], card_rel: str) -> None:
        isubs = sp.get("init_subdirs") or ()
        if not isubs: return
        cbase = assert_within_fence(self.scope_root, (self.scope_root / card_rel).parent)
        cbase.mkdir(parents=True, exist_ok=True)
        for isub in isubs:
            sub_s = _validate_rel_subpath(str(isub), "object.init_subdirs")
            assert_within_fence(cbase, cbase / sub_s).mkdir(parents=True, exist_ok=True)

    def is_allowed_staging_source(self, rel_path: str) -> bool:
        """Return True if rel_path is inside system_dir/tmp/ or any declared staging/unmanaged zone."""
        rel = rel_path.strip("/")
        if rel.startswith(f"{self.system_dir_name}/tmp/"): return True
        _, zv = self._match_zone(rel, {"staging", "unmanaged"})
        return zv is not None

    def is_protected_read_relpath(self, rel_path: str, cards: Optional[Mapping[str, CardRecord]] = None) -> bool:
        """Return True if rel_path points to internal kernel system_dir state/logs/history or hidden_from_export attachments."""
        rel = rel_path.strip("/")
        prot_prefixes = (f"{self.system_dir_name}/state/", f"{self.system_dir_name}/logs/", f"{self.system_dir_name}/history/",
            *([f"{self.system_dir_name}/{self.decision_archive['subdir']}/"] if self.decision_archive else ()))
        if rel.startswith(prot_prefixes) or rel == f"{self.system_dir_name}/scope.json": return True
        for ot, sp in self.objects.items():
            slots = sp.get("attachments")
            if not isinstance(slots, Mapping): continue
            for scfg in slots.values():
                if not isinstance(scfg, Mapping) or not scfg.get("hidden_from_export"): continue
                if cards is not None:
                    for c in cards.values():
                        if c.object_type != ot: continue
                        r_s, _ = self._expand_slot(sp, scfg, c.id, c.meta, card_rel=c.rel_path, status=c.status)
                        if r_s and (r_s.casefold() == rel.casefold() or rel.casefold().startswith(f"{r_s.casefold()}/")):
                            return True
                tmpls = [str(scfg.get("path") or "").strip(), *(str(w.get("path") or "").strip() for w in (scfg.get("when_paths") or []) if isinstance(w, Mapping))]
                for tmpl in tmpls:
                    if not tmpl: continue
                    while tmpl.startswith("./"):
                        tmpl = tmpl[2:]
                    pat = "^" + re.sub(r"\\\{[A-Za-z_][A-Za-z0-9_]*\\\}", r"[^/]+", re.sub(r"\\\{card_dir\\\}", r".+", re.escape(tmpl))) + "(?:/.*)?$"
                    if re.fullmatch(pat, rel, re.I): return True
        return False

    def allowed_root_entries(self) -> Set[str]:
        roots = {self.system_dir_name.split("/", 1)[0], *(zk.split("/", 1)[0] for zk, zv in self.zones.items() if not zv.get("path_glob")),
            *(d.split("/", 1)[0] for d in self.init_dirs), *self.allowed_root_files}
        if self.scope_mode == "singleton":
            roots.update(("_shadows", "_rehearsals"))
        for d in [
            *(sp.get("dir", "") for sp in self.objects.values()),
            *(sd for sp in self.objects.values() for sd in (sp.get("scan_dirs") or ())),
            *(((self.cfg.get("layout") or {}).get("partitions") or {}).values()),
        ]:
            if str(d).strip("/"):
                roots.add(str(d).strip("/").split("/", 1)[0])
        return {r for r in roots if r}

    @staticmethod
    def _object_root_templates(sp: Mapping[str, Any]) -> List[str]:
        raws = (sp.get("path_template"), sp.get("cold_path_template"), *(w.get("path_template") for k in ("when_path_templates", "when_cold_path_templates") for w in (sp.get(k) or ()) if isinstance(w, Mapping)))
        return [ts for r in raws if (ts := re.sub(r"^(?:\./)+", "", str(r or "").strip()).strip("/")) and "/" not in ts and ts.endswith(".md")]

    def _is_allowed_root_entry(self, name: str, allowed: Set[str]) -> bool:
        if name in allowed: return True
        for zv in self.external_mount_zones.values():
            pg = str(zv.get("path_glob") or "").strip("/")
            if pg and "/" not in pg and fnmatch.fnmatchcase(name, pg) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", name): return True
        return any(re.fullmatch("^" + re.sub(r"\\\{[A-Za-z_][A-Za-z0-9_]*\\\}", r"[^/]+", re.escape(t)) + "$", name) for sp in self.objects.values() for t in self._object_root_templates(sp))

    def undeclared_root_entries(self) -> Tuple[List[str], List[str]]:
        if not self.strict_root_clean or not self.scope_root.is_dir(): return [], []
        allowed, custom, rogue = self.allowed_root_entries(), [], []
        for p in sorted(self.scope_root.iterdir(), key=lambda x: x.name):
            if p.name.startswith(".") or self._is_allowed_root_entry(p.name, allowed): continue
            if is_link_or_junction(p): raise KernelError("E_SYMLINK_REFUSED", f"作用域根目录禁止符号链接：{p.name}", halt=True)
            (custom if (p.is_dir() or (p.is_file() and p.suffix.lower() == ".md")) else rogue).append(p.name)
        return custom, rogue

    def undeclared_root_dirs(self) -> List[str]:
        return self.undeclared_root_entries()[0]

    def check_strict_root_clean(self) -> None:
        rogue = self.undeclared_root_entries()[1]
        if rogue:
            raise KernelError("E_ROGUE_ROOT_ENTRY", f"作用域根目录存在未在 schema/layout.yaml 声明的杂项文件：{', '.join(rogue)}", halt=False)

    def ensure_scope_dirs(self) -> None:
        self.assert_writable()
        self.check_strict_root_clean()
        self.scope_root.mkdir(parents=True, exist_ok=True)
        for zk, zv in self.zones.items():
            if zv.get("path_glob") or zv.get("kind") in ("output", "external_mount"): continue
            zdir = assert_within_fence(self.scope_root, self.scope_root / _validate_rel_subpath(zk, "zones"))
            zdir.mkdir(parents=True, exist_ok=True)
            for zsub in zv.get("subdirs") or ():
                sub_s = _validate_rel_subpath(str(zsub), "zones.subdirs")
                assert_within_fence(zdir, zdir / sub_s).mkdir(parents=True, exist_ok=True)
        for d in self.init_dirs:
            assert_within_fence(self.scope_root, self.scope_root / d).mkdir(parents=True, exist_ok=True)
        assert_within_fence(self.scope_root, self.scope_root / self.system_dir_name).mkdir(parents=True, exist_ok=True)
        for s in self.system_subdirs:
            assert_within_fence(self.scope_root, self.scope_root / self.system_dir_name / s).mkdir(parents=True, exist_ok=True)
        if self.decision_archive:
            assert_within_fence(
                self.scope_root, self.scope_root / self.system_dir_name / self.decision_archive["subdir"]
            ).mkdir(parents=True, exist_ok=True)
        for sp in self.objects.values():
            pdir_s = _validate_rel_subpath(str(sp["dir"]), "partition")
            pd = assert_within_fence(self.scope_root, self.scope_root / pdir_s)
            pd.mkdir(parents=True, exist_ok=True)
            sb = sp.get("status_buckets")
            if isinstance(sb, Mapping):
                for b in dict.fromkeys(str(v).strip("/") for v in sb.values() if str(v).strip("/")):
                    assert_within_fence(pd, pd / _validate_rel_subpath(b, "status_buckets")).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _declared_bucket_names(sp: Mapping[str, Any]) -> Set[str]:
        sb = sp.get("status_buckets")
        if not isinstance(sb, Mapping): return set()
        return {str(v).strip("/") for v in sb.values() if str(v).strip("/")}

    def _pkg_card_dir(self, sp: Mapping[str, Any], cid: str, card_rel: str) -> Optional[Path]:
        act_t = str(sp.get("path_template") or "")
        if "{id}" not in PurePosixPath(act_t).parent.name: return None
        par = PurePosixPath(card_rel).parent
        if par.name == cid or par.name.startswith(f"{cid}-"):
            return assert_within_fence(self._card_fence(sp, card_rel), self.scope_root / par.as_posix())
        return None

    def _sync_moved_card_path_fields(
        self,
        sp: Mapping[str, Any],
        cid: str,
        meta: Dict[str, Any],
        new_card_rel: str,
        *,
        old_cid: str = "",
    ) -> None:
        slots = sp.get("attachments")
        if not isinstance(slots, Mapping) or not slots: return
        sh_map = parse_sidecar_shas(meta.get("sidecar_shas"))
        for sname, scfg in slots.items():
            if not isinstance(scfg, Mapping) or str(sname) not in sh_map: continue
            pf_k = str(scfg.get("path_field") or "").strip()
            name_k = str(scfg.get("name_field") or "").strip()
            if old_cid and old_cid != cid and name_k and str(meta.get(name_k) or "").startswith(f"{old_cid}-"):
                meta[name_k] = f"{cid}-{str(meta[name_k])[len(old_cid) + 1 :]}"
            if pf_k:
                rel_s, _ = self._expand_slot(sp, scfg, cid, meta, card_rel=new_card_rel)
                if rel_s:
                    meta[pf_k] = rel_s

    def _load_json_sidecars(
        self,
        ot: str,
        cid: str,
        meta: Mapping[str, Any],
        staged_files: Optional[Mapping[str, bytes]] = None,
        *,
        card_rel: str = "",
        fallback_card_rel: str = "",
        staged_dirs: Optional[Mapping[str, Mapping[str, bytes]]] = None,
    ) -> Dict[str, Any]:
        sp = self.objects.get(ot) or {}
        slots = sp.get("attachments") or {}
        if not isinstance(slots, Mapping) or not slots: return {}
        out: Dict[str, Any] = {}
        si = sp.get("subitem_index") if isinstance(sp.get("subitem_index"), Mapping) else {}
        for sname, scfg in slots.items():
            if not isinstance(scfg, Mapping) or not scfg.get("path"): continue
            kind = str(scfg.get("kind") or "file").strip()
            fmt = str(scfg.get("format") or "raw").strip()
            idx_f = str(scfg.get("json_index_file") or (si.get("index_file") if si.get("slot") == sname else "") or "").strip()
            if kind == "file" and fmt != "json": continue
            if kind == "dir" and not idx_f: continue
            rel_s, fp = self._expand_slot(sp, scfg, cid, meta, card_rel=card_rel)
            raw_b: Optional[bytes] = None
            if rel_s:
                if kind == "file":
                    if staged_files and rel_s in staged_files:
                        raw_b = staged_files[rel_s]
                    elif fp is not None and fp.is_file() and not is_link_or_junction(fp):
                        raw_b = fp.read_bytes()
                else:
                    if staged_dirs and rel_s in staged_dirs and idx_f in staged_dirs[rel_s]:
                        raw_b = staged_dirs[rel_s][idx_f]
                    elif fp is not None and (fp / idx_f).is_file() and not is_link_or_junction(fp / idx_f):
                        raw_b = (fp / idx_f).read_bytes()
            if raw_b is None and fallback_card_rel and fallback_card_rel != card_rel:
                _, fbp = self._expand_slot(sp, scfg, cid, meta, card_rel=fallback_card_rel)
                if fbp is not None:
                    if kind == "file" and fbp.is_file() and not is_link_or_junction(fbp):
                        raw_b = fbp.read_bytes()
                    elif kind == "dir" and (fbp / idx_f).is_file() and not is_link_or_junction(fbp / idx_f):
                        raw_b = (fbp / idx_f).read_bytes()
            if raw_b is not None:
                try:
                    out[str(sname)] = json.loads(raw_b.decode("utf-8-sig"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass
        return out

    def scan_cards(self) -> Dict[str, CardRecord]:
        cards: Dict[str, CardRecord] = {}
        uid_seen: Dict[str, str] = {}
        if not self.scope_root.is_dir(): return cards
        pst = _read_json_obj(self.scope_root / self.system_dir_name / "state/card-stems.json")
        dir_cache: Dict[str, List[Tuple[Path, str, Dict[str, Any], str, str]]] = {}
        skip_zk = {"unmanaged", "staging", "output", "projection", "external_mount"}
        for ot, sp in self.objects.items():
            rdir = str(sp["dir"]).strip("/")
            scan_dirs = list(dict.fromkeys([rdir, *(str(x).strip("/") for x in (sp.get("scan_dirs") or ()) if str(x).strip("/")), *(("",) if self._object_root_templates(sp) else ())]))
            for sdir_rel in scan_dirs:
                is_root_scan = (sdir_rel == "")
                proot = self.scope_root if is_root_scan else (self.scope_root / sdir_rel)
                if not proot.is_dir(): continue
                assert_within_fence(self.scope_root, proot)
                is_uid, s_ots = (sp.get("addressing") == "uid_ordered"), self.shared_dir_ots.get(sdir_rel)
                if sdir_rel not in dir_cache:
                    parsed_list: List[Tuple[Path, str, Dict[str, Any], str, str]] = []
                    cand_mps: List[Path] = []
                    if is_root_scan:
                        cand_mps = [p for p in sorted(proot.iterdir(), key=lambda x: x.name) if not p.name.startswith(".") and p.name not in self.allowed_root_files and not is_link_or_junction(p) and p.is_file() and p.suffix == ".md"]
                    else:
                        for cur_s, dnames, fnames in os.walk(proot, topdown=True, followlinks=False):
                            cur_p, keep_d = Path(cur_s), []
                            for d in sorted(dnames):
                                if d.startswith(".") or d in self.scan_skip_dirs: continue
                                dp = cur_p / d
                                if self._match_zone(dp.relative_to(self.scope_root).as_posix(), skip_zk)[1] is not None: continue
                                if is_link_or_junction(dp) and any(x.suffix == ".md" and not x.name.startswith(".") for x in dp.rglob("*")):
                                    assert_within_fence(proot, dp, allow_missing_leaf=False)
                                keep_d.append(d)
                            dnames[:] = keep_d
                            cand_mps.extend(cur_p / fn for fn in fnames if fn.endswith(".md") and not fn.startswith("."))
                    for mp in sorted(cand_mps):
                        rel_full = mp.relative_to(self.scope_root).as_posix()
                        if self._match_zone(rel_full, skip_zk)[1] is not None: continue
                        assert_within_fence(proot, mp, allow_missing_leaf=False)
                        raw = self._read_md(mp)
                        if not raw.lstrip().startswith("---"): continue
                        meta_r, cb, ft = self._parse_md(mp, raw)
                        parsed_list.append((mp, rel_full, meta_r, cb, ft))
                    dir_cache[sdir_rel] = parsed_list
                for mp, rel_full, raw_meta, cb, ft in dir_cache[sdir_rel]:
                    stem = mp.stem
                    if is_root_scan:
                        if (str(raw_meta.get("object_type") or "").strip() or self.prefix_to_type.get(stem.split("-", 1)[0], "")) != ot: continue
                    elif s_ots and not is_uid:
                        mot = str(raw_meta.get("object_type") or "").strip()
                        pot = self.prefix_to_type.get(stem.split("-", 1)[0], "")
                        if (mot if mot in s_ots else (pot if pot in s_ots else s_ots[0])) != ot: continue
                    meta = {k: (list(v) if isinstance(v, list) else v) for k, v in raw_meta.items()}
                    if is_uid:
                        um = UID_STEM_RE.match(stem)
                        uid = str(meta.get("uid") or sha256_16(f"{ot}:{rel_full}"))
                        meta["uid"] = uid
                        cid = f"{um.group(1)}-{um.group(2)}" if um else str(meta.get("id") or stem)
                        if meta.get("id") and str(meta["id"]) != cid and str(meta["id"]) not in (meta.get("aliases") or []):
                            meta["aliases"] = [*(meta.get("aliases") or []), str(meta["id"])]
                        meta["id"] = cid
                        if uid in uid_seen: raise KernelError("E_DUPLICATE_UID", f"内部 uid '{uid}' 重复", halt=True)
                        uid_seen[uid] = cid
                    else:
                        pm_stem = CARD_STEM_PREFIX_RE.match(stem)
                        cid = str(meta.get("id") or "").strip() or (pm_stem.group(1) if pm_stem else "")
                        if not cid: continue
                        meta["id"] = cid
                    os_t = pst.get(str(meta.get("uid") or cid)) or pst.get(cid)
                    if os_t and os_t != stem and os_t not in (meta.get("aliases") or []):
                        meta["aliases"] = [*(meta.get("aliases") or []), os_t]
                    if cid in cards:
                        raise KernelError(
                            "E_DUPLICATE_PRIMARY_KEY", f"主键 ID 冲突：'{cid}'（可执行 ops --mode resolve-id-conflict 自动换号并修复下游引用）",
                            halt=True, blame_ids=[cid], recovery=[str(self.cfg.get("cli_alias") or "domain"), "ops", "--scope", self.scope_id, "--mode", "resolve-id-conflict"],
                        )
                    lsha, ssha = sha256_16(cb), str(meta.get("body_sha256") or "")
                    meta["body_sha256"] = lsha
                    meta.setdefault("object_type", ot); meta.setdefault("scope", self.scope_id)
                    st = str(meta.get("status") or (sp.get("statuses") or ["active"])[0])
                    meta["status"] = st
                    cards[cid] = self._make_card_record(cid, str(meta["object_type"]), st, str(meta.get("title") or cid), meta, cb, ft, rel_full, lsha, ssha)
        return cards

    def _human_deleted_map(self) -> Dict[str, Dict[str, Any]]:
        raw = _read_json_obj(self.scope_root / self.system_dir_name / "state/human-deleted.json")
        return {str(k): dict(v) for k, v in raw.items() if isinstance(v, Mapping)}

    def _vanished_card_stems(self, cards: Mapping[str, CardRecord]) -> List[Dict[str, str]]:
        pst = _read_json_obj(self.scope_root / self.system_dir_name / "state/card-stems.json")
        if not pst: return []
        pmap = self.load_purged_receipts()
        live_keys = {c.id for c in cards.values()} | {str(c.meta.get("uid")) for c in cards.values() if c.meta.get("uid")}
        out: List[Dict[str, str]] = []
        seen: Set[str] = set()
        for k, prev_stem in sorted(pst.items()):
            ks, ps = str(k), str(prev_stem)
            pm = CARD_STEM_PREFIX_RE.match(ps)
            dcid = pm.group(1) if pm else ks
            if ks in live_keys or dcid in live_keys or ks in pmap or dcid in pmap or dcid in seen:
                continue
            seen.add(dcid)
            out.append({"id": dcid, "key": ks, "last_stem": ps, "policy": "do_not_investigate_or_restore"})
        return out

    def scan_human_changes(self, cards: Optional[Mapping[str, CardRecord]] = None) -> Dict[str, Any]:
        cmap = cards if cards is not None else self.scan_cards()
        h_edited: List[Dict[str, str]] = []
        for cid, c in sorted(cmap.items()):
            if c.stored_body_sha256 and c.body_sha256 != c.stored_body_sha256:
                h_edited.append({
                    "id": cid, "object_type": c.object_type, "status": c.status, "title": c.title,
                    "rel_path": c.rel_path, "stored_body_sha256": c.stored_body_sha256,
                    "live_body_sha256": c.body_sha256, "approval_sha256": self.approval_sha_for_card(c),
                })
        h_deleted = self._vanished_card_stems(cmap)
        owned_rels = {c.rel_path for c in cmap.values()}
        skip_parts = set(self.scan_skip_dirs) | set(_AUX_SKIP_DIRS) | ({self.cold_dir_name} if self.cold_dir_name else set()) | {self.system_dir_name}
        h_added: List[Dict[str, str]] = []
        seen_dirs: Set[str] = set()
        for sp in self.objects.values():
            for sdir_rel in [str(sp["dir"]).strip("/"), *(str(x).strip("/") for x in (sp.get("scan_dirs") or ()) if str(x).strip("/"))]:
                if not sdir_rel or sdir_rel in seen_dirs: continue
                seen_dirs.add(sdir_rel)
                proot = self.scope_root / sdir_rel
                if not proot.is_dir() or is_link_or_junction(proot): continue
                for mp in sorted(proot.rglob("*.md")):
                    rel_full = mp.relative_to(self.scope_root).as_posix()
                    if rel_full in owned_rels or mp.name.startswith("."): continue
                    if any(pt.startswith(".") or pt in skip_parts for pt in mp.relative_to(proot).parts): continue
                    if self._match_zone(rel_full, {"unmanaged", "staging", "output", "projection", "external_mount"})[1] is not None: continue
                    if mp.name in ("INDEX.md", "Homepage.md", "README.md"): continue
                    try:
                        raw = self._read_md(mp)
                        hm = re.search(r"^#\s+(.+?)\s*$", raw, re.M)
                        h_added.append({"rel_path": rel_full, "title": (hm.group(1).strip() if hm else mp.stem), "policy": "preserve_handwritten"})
                    except (KernelError, OSError):
                        continue
        vshas = _read_json_obj(self.scope_root / self.system_dir_name / "state/view-shas.json")
        h_views: List[Dict[str, str]] = []
        for rel_v, exp_v in sorted(vshas.items()):
            vp = self.scope_root / str(rel_v)
            if exp_v and vp.is_file() and not is_link_or_junction(vp):
                try:
                    live_v = sha256_16(vp.read_text("utf-8-sig"))
                    if live_v != str(exp_v):
                        h_views.append({"rel_path": str(rel_v), "stored_sha16": str(exp_v), "live_sha16": live_v, "policy": "skip_auto_overwrite"})
                except (OSError, UnicodeDecodeError):
                    pass
        return {
            "has_changes": bool(h_edited or h_deleted or h_added or h_views),
            "human_edited": h_edited,
            "human_deleted": h_deleted,
            "human_added_unmanaged": h_added,
            "human_edited_views": h_views,
            "policy": "preserve_human_edits_and_never_restore_deleted",
        }

    def sync_human_changes(self, *, actor: str = "Agent") -> Dict[str, Any]:
        self.assert_writable()
        self.ensure_scope_dirs()
        with scope_write_lock(self.scope_root, self.system_dir_name):
            cards = self.scan_cards()
            hc = self.scan_human_changes(cards)
            synced_edited: List[str] = []
            for it in hc["human_edited"]:
                c = cards[it["id"]]
                c.meta["body_sha256"] = c.body_sha256
                c.stored_body_sha256 = c.body_sha256
                atomic_write_text(assert_within_fence(self.scope_root, self.scope_root / c.rel_path),
                    serialize_card_markdown(c.meta, c.body, auto_footer=c.auto_footer, extra_field_order=self._field_order(c.object_type)))
                synced_edited.append(c.id)
            pruned_deleted: List[str] = []
            if hc["human_deleted"]:
                hd_f = self.scope_root / self.system_dir_name / "state/human-deleted.json"
                hd_map = self._human_deleted_map()
                now_iso = utc_now_iso()
                for dit in hc["human_deleted"]:
                    hd_map[dit["id"]] = {"last_stem": dit["last_stem"], "detected_at": now_iso, "policy": "do_not_investigate_or_restore"}
                    pruned_deleted.append(dit["id"])
                atomic_write_text(hd_f, json.dumps(hd_map, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
                cst = {str(c.meta.get("uid") or cid): PurePosixPath(c.rel_path).stem for cid, c in cards.items()}
                atomic_write_text(self.scope_root / self.system_dir_name / "state/card-stems.json", json.dumps(cst, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            return {
                "mode": "sync-human-changes",
                "actor": actor,
                "synced_edited_ids": synced_edited,
                "pruned_deleted_ids": pruned_deleted,
                "preserved_unmanaged_files": [x["rel_path"] for x in hc["human_added_unmanaged"]],
                "preserved_human_views": [x["rel_path"] for x in hc["human_edited_views"]],
                "policy": "preserve_human_edits_and_never_restore_deleted",
            }

    def _field_order(self, obj_type: str) -> Tuple[str, ...]:
        """Unified deterministic Frontmatter field order merging `required` and legacy `required_fields`."""
        sp = self.objects.get(obj_type) or {}
        return tuple(dict.fromkeys(str(f) for f in [*(sp.get("required") or []), *(sp.get("required_fields") or [])]))

    def approval_sha_for_card(self, card: CardRecord) -> str:
        return sha256_16(serialize_card_markdown(card.meta, card.body, extra_field_order=self._field_order(card.object_type)))

    def _purged_receipt_keys(self) -> Tuple[str, str]:
        apol = (self.cfg.get("layout") or {}).get("archive_policy") or {}
        rk = str(apol.get("receipts_key") or "items").strip() or "items"
        lk = str(apol.get("legacy_receipts_key") or "").strip()
        return rk, lk

    def load_purged_receipts(self) -> Dict[str, Dict[str, Any]]:
        raw_p = _read_state_json(self.scope_root / self.system_dir_name / "state/purged-receipts.json")
        rk, lk = self._purged_receipt_keys()
        ent = raw_p.get(rk)
        if not isinstance(ent, dict) and lk:
            ent = raw_p.get(lk)
        return dict(ent) if isinstance(ent, dict) else {}

    def _new_hash_suffix(self, mode: str) -> str:
        now = datetime.now(timezone.utc)
        if mode == "yymm_hash": return f"{now.strftime('%y%m')}{os.urandom(3).hex()}"
        day_byte = ((max(0, int(now.timestamp()) - 1735689600)) // 86400) & 0xFF
        return f"{day_byte:02x}{os.urandom(3).hex()}"

    def allocate_next_id(self, obj_type: str, existing_ids: Set[str], prefix_hint: Optional[str] = None) -> str:
        sp = self.objects.get(obj_type)
        if not sp:
            raise KernelError("E_UNKNOWN_OBJECT_TYPE", f"未知对象类型 '{obj_type}'", recovery=[self.cfg["cli_alias"], "status"])
        emode = str(sp.get("id_mode") or self.id_mode)
        rdir = self.scope_root / self.system_dir_name / "history/retired"
        pool = (set(existing_ids) | set(self.load_purged_receipts().keys()) | ({p.stem for p in rdir.glob("*.json")} if rdir.is_dir() else set()))
        if sp.get("addressing") == "uid_ordered":
            cat = re.sub(r"[^a-z0-9_]", "", (prefix_hint or str(sp["prefix"])).lower()) or "item"
            cre = rf"^{re.escape(cat)}-(\d{{4,}})$"
            if emode == "sequential":
                nums = [int(m.group(1)) for cid in pool for m in [re.match(cre, cid)] if m]
                return f"{cat}-{(max(nums) if nums else 0) + 1:04d}"
            pref_out = cat
        else:
            pref_out = str(sp["prefix"])
            if emode == "sequential":
                nums = [int(m.group(2)) for cid in pool for m in [CARD_ID_RE.match(cid)] if m and m.group(1) == pref_out and m.group(2).isdigit()]
                return f"{pref_out}-{(max(nums) if nums else 0) + 1:04d}"
        while True:
            cand = f"{pref_out}-{self._new_hash_suffix(emode)}"
            if cand not in pool: return cand

    def _layout_path(
        self,
        sp: Mapping[str, Any],
        cid: str,
        title: str,
        status: str,
        cur_rel: Optional[str],
        subdir: Optional[str],
        meta: Optional[Mapping[str, Any]] = None,
    ) -> str:
        """Unified OSS path-key evaluator: resolves path_template / when_path_templates / cold_path_template."""
        bdir = str(sp["dir"]).strip("/")
        slug = sanitize_title_slug(title)
        sbkt = self._status_bucket(sp, status)
        m_all: Dict[str, Any] = {**(sp.get("defaults") or {}), **(meta or {})}
        m_all.setdefault("status", status)
        proxy = AttrDict(m_all)
        ctx = {"card": proxy, "dicts": self.dicts}

        def _expand_path_tmpl(tmpl: str) -> str:
            def _frep(match: re.Match[str]) -> str:
                k = match.group(1)
                if k == "id": return cid
                if k == "slug": return slug
                if k == "partition": return bdir
                if k == "status_bucket": return sbkt or "active"
                return sanitize_title_slug(str(m_all.get(k) or cid), 64)

            raw_p = re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", _frep, tmpl.strip()).strip("/")
            if not raw_p.endswith(".md"):
                raw_p += ".md"
            return _validate_rel_subpath(raw_p, "path_template")

        tmpl = ""
        if status in COLD_STATUSES:
            for wc in sp.get("when_cold_path_templates") or ():
                if isinstance(wc, Mapping) and wc.get("when") and wc.get("path"):
                    try:
                        if eval_expr(str(wc["when"]), ctx, auto_blame=False).passed:
                            tmpl = str(wc["path"])
                            break
                    except ExprError:
                        continue
            if not tmpl:
                if sp.get("cold_path_template"):
                    tmpl = str(sp["cold_path_template"])
                elif sbkt:
                    tmpl = str(sp.get("path_template") or "{partition}/{status_bucket}/{id}-{slug}.md")
                elif self.cold_dir_name:
                    act_t = str(sp.get("path_template") or "{partition}/{id}-{slug}.md")
                    act_pp = PurePosixPath(act_t)
                    if "{id}" in act_pp.parent.name:
                        tmpl = f"{{partition}}/{self.cold_dir_name}/{act_pp.parent.name}/{act_pp.name}"
                    else:
                        tmpl = f"{{partition}}/{self.cold_dir_name}/{{id}}-{{slug}}.md"
                else:
                    tmpl = str(sp.get("path_template") or "{partition}/{id}-{slug}.md")
        else:
            for wp in sp.get("when_path_templates") or ():
                if isinstance(wp, Mapping) and wp.get("when") and wp.get("path"):
                    try:
                        if eval_expr(str(wp["when"]), ctx, auto_blame=False).passed:
                            tmpl = str(wp["path"])
                            break
                    except ExprError:
                        continue
            if not tmpl:
                if sp.get("path_template"):
                    tmpl = str(sp["path_template"])
                elif sbkt:
                    tmpl = "{partition}/{status_bucket}/{id}-{slug}.md"
                else:
                    tmpl = "{partition}/{id}-{slug}.md"

        resolved = _expand_path_tmpl(tmpl)
        if sp.get("addressing") == "uid_ordered" or status in COLD_STATUSES or sbkt: return resolved
        base_parent = PurePosixPath(resolved).parent.as_posix()
        fname = PurePosixPath(resolved).name
        if subdir is not None:
            cl = "/".join(
                sanitize_title_slug(s, 40)
                for s in PurePosixPath(subdir.strip("/")).parts
                if s not in ("", ".", "..") and (not self.cold_dir_name or s != self.cold_dir_name)
            )
            return f"{base_parent}/{cl}/{fname}" if cl else f"{base_parent}/{fname}"
        if cur_rel:
            cur_par = PurePosixPath(cur_rel).parent.as_posix()
            if "{id}" in PurePosixPath(tmpl).parent.as_posix():
                if (
                    PurePosixPath(cur_par).parent.as_posix() == PurePosixPath(base_parent).parent.as_posix()
                    and PurePosixPath(cur_par).name.startswith(f"{cid}-")
                ):
                    return f"{cur_par}/{fname}"
            elif cur_par.startswith(f"{base_parent}/"):
                sub = cur_par[len(base_parent) + 1 :].strip("/")
                if sub and (not self.cold_dir_name or not sub.startswith(self.cold_dir_name)):
                    return f"{base_parent}/{sub}/{fname}"
        return resolved

    def generate_template(self, obj_type: str) -> Dict[str, Any]:
        obj_type = self.resolve_object_type(obj_type)
        sp = self.objects[obj_type]
        tdecl = {str(k): str(v).strip() for k, v in (sp.get("types") or {}).items()}
        pref = str(sp["prefix"])
        sts = sp.get("statuses") or ["active"]
        enums = sp.get("enums") or {}
        reqs = list(dict.fromkeys(str(f) for f in [*(sp.get("required") or []), *(sp.get("required_fields") or [])]))
        opts = list(dict.fromkeys(str(f) for f in [*(sp.get("optional") or []), *(sp.get("optional_fields") or [])] if str(f) not in reqs))
        eff_idm = str(sp.get("id_mode") or self.id_mode)
        sfx = "0001" if eff_idm == "sequential" else ("2612a1b2c3" if eff_idm == "yymm_hash" else "01a2b3c4")
        cid = f"{pref.lower()}-{sfx}" if sp.get("addressing") == "uid_ordered" else f"{pref}-{sfx}"
        meta: Dict[str, Any] = {"id": cid, "object_type": obj_type, "scope": self.scope_id, "status": str(sts[0]), "title": f"示例 {obj_type} 标题"}
        cfield = str(sp.get("citation_field") or "")
        for rf in reqs:
            if rf not in meta:
                rt = tdecl.get(rf, "")
                if rf in enums and enums[rf]:
                    meta[rf] = str(enums[rf][0])
                elif rt == "int":
                    meta[rf] = 0
                elif rt == "float":
                    meta[rf] = 0.0
                elif rt == "bool":
                    meta[rf] = False
                elif rt in ("list[str]", "non_empty_list[str]") or rf.endswith("_ids") or rf in _LIST_HINT_KEYS or rf == cfield:
                    meta[rf] = []
                else:
                    meta[rf] = ""
        meta.setdefault("open_questions", [])
        meta.setdefault("decisions", [])
        if sp.get("body_template"):
            body_tpl_txt = str(sp["body_template"]).replace("{title}", str(meta["title"])).replace("{id}", cid).strip() + "\n"
        else:
            secs = [f"# {meta['title']}\n\n> [!abstract] 简明概括本卡生效结论与适用范围。\n\n## 1. 核心结论与依据\n\n撰写生效结论与溯源双链。"]
            if sp.get("require_mermaid"):
                secs.append(
                    "## 2. 状态与流程拓扑\n\n```mermaid\nstateDiagram-v2\n    [*] --> pending\n    pending --> confirmed : 核验通过\n    confirmed --> [*]\n```"
                )
            if not any("tables" in str(iv.get("expr", "")) and "== 0" in str(iv.get("expr", "")) for iv in (sp.get("invariants") or [])):
                secs.append(
                    "## 3. 结构化核对项\n\n| 编号 | 核对维度 | 处置与判定口径 |\n| :--- | :--- | :--- |\n| ITEM-01 | 标准输入条件 | 填写通过口径 |\n| ITEM-02 | 边界与异常条件 | 填写拦截或修订口径 |"
                )
            body_tpl_txt = "\n\n".join(secs) + "\n"
        bex = {"type": obj_type, "alias": f"${pref.lower()}_1",
            "set": {k: v for k, v in meta.items() if k not in ("id", "object_type", "scope", "open_questions", "decisions")}, "body": body_tpl_txt}
        out: Dict[str, Any] = {
            "object_type": obj_type,
            "prefix": pref,
            "statuses": sts,
            "upstream_types": list(sp.get("upstream_types") or []),
            "required_fields": reqs,
            "optional_fields": opts,
            "enums": enums,
            "types": tdecl,
            "require_mermaid": bool(sp.get("require_mermaid")),
            "batch_item_example": bex,
            "template_markdown": serialize_card_markdown(meta, bex["body"], extra_field_order=tuple(reqs)),
        }
        if sp.get("attachments"):
            out["attachments"] = dict(sp["attachments"])
        return out

    @staticmethod
    def _validate_asset_bytes(ext: str, rb: bytes, name: str, cid: str) -> None:
        if not rb: raise KernelError("E_INVALID_ASSET_CONTENT", f"配图内容不能为空（0 字节）：{name}", blame_ids=[cid])
        if ext == ".png" and not rb.startswith(b"\x89PNG\r\n\x1a\n"):
            raise KernelError("E_INVALID_ASSET_CONTENT", f"PNG 配图文件头签名非法：{name}", blame_ids=[cid])
        elif ext in (".jpg", ".jpeg") and not rb.startswith(b"\xff\xd8\xff"):
            raise KernelError("E_INVALID_ASSET_CONTENT", f"JPEG 配图文件头签名非法：{name}", blame_ids=[cid])
        elif ext == ".gif" and not rb.startswith((b"GIF87a", b"GIF89a")):
            raise KernelError("E_INVALID_ASSET_CONTENT", f"GIF 配图文件头签名非法：{name}", blame_ids=[cid])
        elif ext == ".webp" and not (len(rb) >= 12 and rb[:4] == b"RIFF" and rb[8:12] == b"WEBP"):
            raise KernelError("E_INVALID_ASSET_CONTENT", f"WebP 配图文件头签名非法：{name}", blame_ids=[cid])
        elif ext == ".svg":
            try:
                stxt = rb.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise KernelError("E_INVALID_ASSET_CONTENT", f"SVG 配图须为 UTF-8 编码文本：{name}", blame_ids=[cid]) from exc
            _audit_svg_document(stxt, name, cid)

    def _stage_assets(
        self,
        assets: Sequence[str],
        card_rel: str,
        body: str,
        open_qs: Sequence[str],
        cid: str,
        *,
        staged_assets: Dict[Path, bytes],
    ) -> str:
        """Validate & stage assets in memory (zero disk writes during pre-commit) and rewrite body links."""
        if not assets: return body
        adir = assert_within_fence(self.scope_root, self.scope_root / self.system_dir_name / "assets")
        rpref = ("../" * len(PurePosixPath(card_rel).parent.parts)) + f"{self.system_dir_name}/assets/"
        upd = body
        for ap in assets:
            src = assert_within_fence(self.scope_root, self.scope_root / str(ap).strip().lstrip("/"), allow_missing_leaf=False)
            if not src.is_file(): raise KernelError("E_ASSET_MISSING", f"待收编配图不存在：{ap}", blame_ids=[cid])
            src_rel = src.relative_to(self.scope_root).as_posix()
            if self.is_protected_read_relpath(src_rel):
                raise KernelError("E_INVALID_ASSET_SOURCE", f"配图源路径禁止指向内部受保护目录：{src_rel}", blame_ids=[cid])
            ext = src.suffix.lower()
            if ext not in MEDIA_EXTS:
                raise KernelError("E_ASSET_FORBIDDEN_EXT", f"配图后缀 '{ext}' 非法", blame_ids=[cid], halt=True)
            if src.stat().st_size > MAX_ASSET_BYTES:
                raise KernelError("E_ASSET_TOO_LARGE", f"配图超过 2 MB 上限：{src.name}", blame_ids=[cid])
            rb = src.read_bytes()
            if len(rb) > MAX_ASSET_BYTES:
                raise KernelError("E_ASSET_TOO_LARGE", f"配图超过 2 MB 上限：{src.name}", blame_ids=[cid])
            self._validate_asset_bytes(ext, rb, src.name, cid)
            fn = f"{sha256_16(rb)}{ext}"
            dst = assert_within_fence(adir, adir / fn)
            staged_assets[dst] = rb
            tlink = f"{rpref}{fn}"
            ap_norm = str(ap).strip().lstrip("/").replace("\\", "/")
            hit_ref = [False]

            def _sub_img_seg(seg: str) -> str:
                def _rmd(m: re.Match[str]) -> str:
                    tgt = m.group(2).replace("\\", "/")
                    t_clean = tgt
                    while t_clean.startswith("./"):
                        t_clean = t_clean[2:]
                    if (
                        tgt != tlink
                        and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", tgt)
                        and (tgt == ap_norm or t_clean == ap_norm or PurePosixPath(tgt).name == src.name)
                    ):
                        hit_ref[0] = True
                        return f"![{m.group(1)}]({tlink}{m.group(3) or ''})"
                    return m.group(0)

                seg = re.sub(r'!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(\s+"[^"]*"|\s+\'[^\']*\')?\s*\)', _rmd, seg)

                def _robs(m: re.Match[str]) -> str:
                    tgt = m.group(1).strip().replace("\\", "/")
                    t_clean = tgt
                    while t_clean.startswith("./"):
                        t_clean = t_clean[2:]
                    if tgt == ap_norm or t_clean == ap_norm or PurePosixPath(tgt).name == src.name:
                        hit_ref[0] = True
                        return f"![{(m.group(2) or src.stem).strip()}]({tlink})"
                    return m.group(0)

                return re.sub(r"!\[\[([^\]|]+)(?:\|([^\]]*))?\]\]", _robs, seg)

            upd = _map_non_fenced_lines(upd, lambda ln, _t: _map_outside_inline_code(ln, _sub_img_seg))
            if not hit_ref[0] and fn not in upd:
                upd = upd.rstrip() + f"\n\n![{src.stem}]({tlink})\n"
        if len(re.sub(r"!\[[^\]]*\]\([^)]+\)", "", upd).strip()) < 12 and not list(open_qs):
            raise KernelError("E_ASSET_CAPTION_REQUIRED", f"卡片 {cid} 收编配图须附结构化文字图解或登记 open_questions", blame_ids=[cid])
        return upd

    def resolve_id_conflicts(self, *, actor: str = "Agent") -> Dict[str, Any]:
        self.assert_writable()
        if not self.scope_root.is_dir(): return {"conflicts_found": 0, "reassigned": []}
        with scope_write_lock(self.scope_root, self.system_dir_name):
            entries: List[Dict[str, Any]] = []
            by_id: Dict[str, List[Dict[str, Any]]] = {}
            for ot, sp in self.objects.items():
                rdir = str(sp["dir"]).strip("/")
                sdirs = list(dict.fromkeys([rdir, *(str(x).strip("/") for x in (sp.get("scan_dirs") or ()) if str(x).strip("/"))]))
                for sdir_rel in sdirs:
                    proot = self.scope_root / sdir_rel
                    if not proot.is_dir(): continue
                    assert_within_fence(self.scope_root, proot)
                    is_uid = sp.get("addressing") == "uid_ordered"
                    s_ots = self.shared_dir_ots.get(sdir_rel)
                    for mp in sorted(proot.rglob("*.md")):
                        rel_full = mp.relative_to(self.scope_root).as_posix()
                        rpts = mp.relative_to(proot).parts
                        if (
                            mp.name.startswith(".")
                            or any(p.startswith(".") for p in rpts)
                            or any(x in rpts for x in self.scan_skip_dirs)
                            or self._match_zone(rel_full, {"unmanaged", "staging", "output", "projection", "external_mount"})[1] is not None
                        ):
                            continue
                        assert_within_fence(proot, mp, allow_missing_leaf=False)
                        raw = self._read_md(mp)
                        if not raw.lstrip().startswith("---"): continue
                        meta, cb, ft = self._parse_md(mp, raw)
                        stem = mp.stem
                        if s_ots and not is_uid:
                            mot = str(meta.get("object_type") or "").strip()
                            pot = self.prefix_to_type.get(stem.split("-", 1)[0], "")
                            if (mot if mot in s_ots else (pot if pot in s_ots else s_ots[0])) != ot: continue
                        if is_uid:
                            um = UID_STEM_RE.match(stem)
                            cid = f"{um.group(1)}-{um.group(2)}" if um else str(meta.get("id") or stem)
                        else:
                            pm_s = CARD_STEM_PREFIX_RE.match(stem)
                            cid = str(meta.get("id") or "").strip() or (pm_s.group(1) if pm_s else "")
                            if not cid: continue
                        ent = {"cid": cid, "ot": ot, "mp": mp, "rel": mp.relative_to(self.scope_root).as_posix(), "stem": stem,
                            "meta": meta, "cb": cb, "ft": ft, "lsha": sha256_16(cb), "ancs": compute_anchor_hashes(cb, meta)}
                        entries.append(ent)
                        by_id.setdefault(cid, []).append(ent)

            dups_map = {k: v for k, v in sorted(by_id.items()) if len(v) > 1}
            if not dups_map: return {"conflicts_found": 0, "reassigned": []}
            used_ids = set(by_id.keys())
            reassigned: List[Dict[str, Any]] = []
            for cid, grp in dups_map.items():
                is_rem = all(
                    (e["lsha"] == grp[0]["lsha"] and str(e["meta"].get("title") or "") == str(grp[0]["meta"].get("title") or ""))
                    or (e["meta"].get("uid") and e["meta"].get("uid") == grp[0]["meta"].get("uid"))
                    or e["stem"] in (grp[0]["meta"].get("aliases") or [])
                    or grp[0]["stem"] in (e["meta"].get("aliases") or [])
                    for e in grp[1:]
                )
                if is_rem:
                    grp.sort(key=lambda e: (1 if e["meta"].get("frozen_by_package") else 0, str(e["meta"].get("updated_at") or e["meta"].get("created_at") or ""), e["rel"]),
                        reverse=True)
                    keep = grp[0]
                    for dup in grp[1:]:
                        if dup["meta"].get("frozen_by_package"):
                            raise KernelError("E_FROZEN_ID_CONFLICT", f"冻结卡片 '{cid}' 存在残余同号副本，须先解冻再清理", input_required=True, blame_ids=[cid])
                        if not keep["meta"].get("frozen_by_package") and dup["stem"] != keep["stem"] and dup["stem"] not in (keep["meta"].get("aliases") or []):
                            keep["meta"]["aliases"] = [*(keep["meta"].get("aliases") or []), dup["stem"]]
                            ksp = self.objects[keep["ot"]]
                            kro = self._field_order(keep["ot"])
                            atomic_write_text(assert_within_fence(self._card_fence(ksp, keep["rel"]), keep["mp"]),
                                serialize_card_markdown(keep["meta"], keep["cb"], auto_footer=keep["ft"], extra_field_order=kro))
                        if dup["mp"].is_file() and not _safe_samefile(dup["mp"], keep["mp"]):
                            dup_sp = self.objects[dup["ot"]]
                            dup_pdir = self._pkg_card_dir(dup_sp, cid, dup["rel"])
                            keep_pdir = self._pkg_card_dir(self.objects[keep["ot"]], cid, keep["rel"])
                            dup["mp"].unlink()
                            if dup_pdir is not None and dup_pdir.is_dir() and (keep_pdir is None or dup_pdir.resolve() != keep_pdir.resolve()):
                                for dfp in sorted(dup_pdir.rglob("*"), reverse=True):
                                    if dfp.is_file() and not is_link_or_junction(dfp):
                                        dfp.unlink()
                                _cleanup_empty_tree(dup_pdir, self._card_fence(dup_sp, dup["rel"]), self._declared_bucket_names(dup_sp))
                            else:
                                _cleanup_empty_parents(dup["mp"].parent, self._card_fence(dup_sp, dup["rel"]), self._declared_bucket_names(dup_sp))
                        reassigned.append(
                            {
                                "old_id": cid,
                                "new_id": cid,
                                "old_path": dup["rel"],
                                "new_path": keep["rel"],
                                "deduped_remnant": True,
                                "rewritten_downstream": [],
                            }
                        )
                    continue

                grp.sort(
                    key=lambda e: (
                        0 if e["meta"].get("frozen_by_package") else 1,
                        str(e["meta"].get("created_at") or e["meta"].get("updated_at") or ""),
                        e["rel"],
                    )
                )
                keep = grp[0]
                for dup in grp[1:]:
                    if dup["meta"].get("frozen_by_package"):
                        raise KernelError("E_FROZEN_ID_CONFLICT", f"冻结卡片 '{cid}' 存在同号冲突，需人工解冻后处理", input_required=True, blame_ids=[cid])
                    sp = self.objects[dup["ot"]]
                    ipf_dup = str(sp.get("id_prefix_field") or "").strip()
                    nid = self.allocate_next_id(dup["ot"], used_ids, prefix_hint=str(dup["meta"].get(ipf_dup) or "") if ipf_dup else "")
                    used_ids.add(nid)
                    old_rel, old_stem, old_sha, old_ancs = dup["rel"], dup["stem"], dup["lsha"], dup["ancs"]
                    old_pdir = self._pkg_card_dir(sp, cid, old_rel)
                    dup["meta"]["id"] = nid
                    dup["meta"]["updated_at"] = utc_now_iso()
                    if sp.get("addressing") == "uid_ordered":
                        dup["meta"]["uid"] = sha256_16(f"{nid}:{os.urandom(8).hex()}")
                    ncb = re.sub(rf"^(#\s+){re.escape(cid)} ", rf"\1{nid} ", dup["cb"], count=1, flags=re.M)
                    nrel = self._layout_path(sp, nid, str(dup["meta"].get("title") or nid),
                        str(dup["meta"].get("status") or (sp.get("statuses") or ["active"])[0]), dup["rel"], None, dup["meta"])
                    self._sync_moved_card_path_fields(sp, nid, dup["meta"], nrel, old_cid=cid)
                    ncb = _recal_assets(ncb, nrel, self.system_dir_name)
                    nsha = dup["meta"]["body_sha256"] = sha256_16(ncb)
                    nancs = compute_anchor_hashes(ncb, dup["meta"])
                    nstem = PurePosixPath(nrel).stem
                    ro = self._field_order(dup["ot"])
                    new_dst = assert_within_fence(self._card_fence(sp, nrel), self.scope_root / nrel)
                    keep_bkts_r = self._declared_bucket_names(sp)
                    new_pdir = self._pkg_card_dir(sp, nid, nrel)
                    has_pdir_mv = old_pdir is not None and new_pdir is not None and old_pdir.is_dir() and old_pdir.resolve() != new_pdir.resolve()
                    comp_mvs = _rewrite_companions_on_reassign(old_pdir, new_pdir, dup["mp"], sp, cid, nid, old_sha, ncb, nsha) if has_pdir_mv else []

                    def _commit_reassigned() -> None:
                        if has_pdir_mv:
                            sh_dup = parse_sidecar_shas(dup["meta"].get("sidecar_shas"))
                            for sn_d, sc_d in (sp.get("attachments") or {}).items():
                                if not isinstance(sc_d, Mapping) or str(sn_d) not in sh_dup: continue
                                _, dp_d = expand_attachment_path(self.scope_root, select_attachment_tmpl(sc_d, dup["meta"], self.dicts), nid, dup["meta"], card_rel=nrel, partition_dir=str(sp.get("dir") or ""), status_bucket=self._status_bucket(sp, str(dup["meta"].get("status") or "")), strict=False)
                                if dp_d is not None:
                                    if str(sc_d.get("kind") or "file") == "dir" and dp_d.is_dir():
                                        dmap_n = {f_i.relative_to(dp_d).as_posix(): f_i.read_bytes() for f_i in sorted(dp_d.rglob("*")) if f_i.is_file() and not any(pt.startswith(".") for pt in f_i.relative_to(dp_d).parts)}
                                        sh_dup[str(sn_d)] = _dir_tree_sha16(dmap_n)
                                    elif dp_d.is_file():
                                        sh_dup[str(sn_d)] = sha256_16(dp_d.read_bytes())
                                    sf_d = str(sc_d.get("sha_field") or "").strip()
                                    if sf_d and sf_d in dup["meta"]:
                                        dup["meta"][sf_d] = sh_dup[str(sn_d)]
                            if sh_dup:
                                dup["meta"]["sidecar_shas"] = [f"{k}={sh_dup[k]}" for k in sorted(sh_dup)]
                        _atomic_write_card_with_case_rename(dup["mp"] if nrel != dup["rel"] else None, new_dst, serialize_card_markdown(dup["meta"], ncb, auto_footer=dup["ft"], extra_field_order=ro), cleanup_stop_root=self._card_fence(sp, dup["rel"]), keep_dir_names=keep_bkts_r)

                    _tx_move_companion_files(
                        comp_mvs,
                        _commit_reassigned,
                        src_cleanup_roots=((old_pdir, self._card_fence(sp, old_rel), keep_bkts_r),) if has_pdir_mv and old_pdir is not None else (),
                        dst_rollback_root=self._card_fence(sp, nrel),
                    )
                    dup.update({"cid": nid, "mp": self.scope_root / nrel, "rel": nrel, "stem": nstem, "cb": ncb, "lsha": nsha, "ancs": nancs})
                    rewritten: List[str] = []
                    ambiguous_pkg: List[Dict[str, str]] = []
                    for oth in entries:
                        if oth is dup or oth is keep or oth["meta"].get("frozen_by_package"): continue
                        snaps = [str(x) for x in (oth["meta"].get("upstream_snapshots") or [])]
                        hit_snap = (old_sha != keep["lsha"] and f"{cid}@{old_sha}" in snaps) or any(
                            s.startswith(f"{cid}#")
                            and "@" in s
                            and old_ancs.get(s.split("#", 1)[1].rsplit("@", 1)[0]) == s.rsplit("@", 1)[1] != keep["ancs"].get(s.split("#", 1)[1].rsplit("@", 1)[0])
                            for s in snaps
                        )
                        hit_stem = old_stem != keep["stem"] and f"[[{old_stem}" in oth["cb"]
                        if not (hit_snap or hit_stem):
                            keep_stem_hit = f"[[{keep['stem']}" in oth["cb"]
                            if not keep_stem_hit:
                                for pf_k in package_member_fields(self.objects.get(oth["ot"])):
                                    if any(str(x).strip() == cid for x in (oth["meta"].get(pf_k) or [])):
                                        ambiguous_pkg.append({"package_id": oth["cid"], "field": pf_k, "conflict_id": cid, "reassigned_id": nid})
                            continue
                        osp_oth = self.objects.get(oth["ot"]) or {}
                        ocf = str(osp_oth.get("citation_field") or "").strip()
                        for fn in dict.fromkeys(("upstream_ids", "constraint_ids", *([ocf] if ocf else ()))) :
                            if oth["meta"].get(fn):
                                oth["meta"][fn] = [re.sub(rf"^{re.escape(cid)}(?=$|#)", nid, str(u)) for u in oth["meta"][fn]]
                        for pf_k in package_member_fields(osp_oth):
                            if oth["meta"].get(pf_k):
                                oth["meta"][pf_k] = [(nid if str(m) == cid else str(m)) for m in oth["meta"][pf_k]]
                        if snaps:
                            oth["meta"]["upstream_snapshots"] = [
                                (
                                    f"{nid}@{nsha}"
                                    if s == f"{cid}@{old_sha}"
                                    else (
                                        f"{nid}#{s.split('#', 1)[1].rsplit('@', 1)[0]}@{nancs.get(s.split('#', 1)[1].rsplit('@', 1)[0], s.rsplit('@', 1)[1])}"
                                        if (s.startswith(f"{cid}#") and "@" in s)
                                        else s
                                    )
                                )
                                for s in snaps
                            ]
                        ocb = re.sub(r"\[\[" + re.escape(old_stem) + r"((?:#[^\]|\\]+)?(?:\\?\|[^\]]+)?)?\]\]",
                            lambda m: f"[[{nstem}{m.group(1) or ''}]]", oth["cb"])
                        ocb = re.sub(
                            r"\[\[" + re.escape(cid) + r"((?:-[A-Z][A-Za-z0-9_]*\d{2,})?(?:#[^\]|\\]+)?(?:\\?\|[^\]]+)?)?\]\]",
                            lambda m: f"[[{nid}{m.group(1) or ''}]]",
                            ocb,
                        )
                        oth["cb"] = ocb
                        oth["lsha"] = sha256_16(ocb)
                        oth["meta"]["body_sha256"] = oth["lsha"]
                        oth["meta"]["updated_at"] = utc_now_iso()
                        osp = self.objects[oth["ot"]]
                        oro = self._field_order(oth["ot"])
                        atomic_write_text(assert_within_fence(self._card_fence(osp, oth["rel"]), self.scope_root / oth["rel"]),
                            serialize_card_markdown(oth["meta"], oth["cb"], auto_footer=oth["ft"], extra_field_order=oro))
                        rewritten.append(oth["cid"])
                    reassigned.append(
                        {
                            "old_id": cid,
                            "new_id": nid,
                            "old_path": old_rel,
                            "new_path": nrel,
                            "rewritten_downstream": sorted(dict.fromkeys(rewritten)),
                            **({"ambiguous_package_refs": ambiguous_pkg} if ambiguous_pkg else {}),
                        }
                    )
            if reassigned:
                gpath = self.scope_root / self.system_dir_name / "state/gates.json"
                if gpath.exists() or is_link_or_junction(gpath):
                    gst_c = _read_state_json(gpath)
                    recs_c = gst_c.get("records")
                    if isinstance(recs_c, dict):
                        stale_ids = {str(r["old_id"]) for r in reassigned if r.get("old_id") and not r.get("deduped_remnant")}
                        stale_ids.update(cid_r for r in reassigned for cid_r in (r.get("rewritten_downstream") or []))
                        changed_g = False
                        for ent_g in recs_c.values():
                            if not isinstance(ent_g, dict): continue
                            for fmap_k in ("passed_card_fingerprints", "signed_card_fingerprints", "card_rounds"):
                                fobj = ent_g.get(fmap_k)
                                if isinstance(fobj, dict):
                                    for sid_g in list(fobj.keys()):
                                        if sid_g in stale_ids:
                                            fobj.pop(sid_g, None)
                                            changed_g = True
                            if isinstance(ent_g.get("carried_pass_ids"), list):
                                ncp = [x for x in ent_g["carried_pass_ids"] if str(x) not in stale_ids]
                                if len(ncp) != len(ent_g["carried_pass_ids"]):
                                    ent_g["carried_pass_ids"] = ncp
                                    changed_g = True
                        if changed_g:
                            atomic_write_text(gpath, json.dumps(gst_c, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            cards = self.scan_cards()
            self._project_views("resolve_id_conflict", {"reassigned": len(reassigned), "actor": actor}, cards)
            amb_all = [item for r in reassigned for item in (r.get("ambiguous_package_refs") or [])]
            return {"conflicts_found": len(reassigned), "reassigned": reassigned, **({"ambiguous_package_refs": amb_all} if amb_all else {})}

    def move_subdir(self, partition_key: str, old_sub: str, new_sub: str, *, actor: str = "Agent") -> Dict[str, Any]:
        self.assert_writable()
        self.ensure_scope_dirs()
        pmap = dict((self.cfg.get("layout") or {}).get("partitions") or {})
        rpart = pmap.get(partition_key) or (self.objects[partition_key].get("dir") if partition_key in self.objects else None)
        if not rpart: raise KernelError("E_UNKNOWN_PARTITION", f"未知业务分区 '{partition_key}'")
        if ".." in PurePosixPath(str(old_sub or "")).parts or ".." in PurePosixPath(str(new_sub or "")).parts:
            raise KernelError("E_BOUNDARY_ESCAPE", "子目录参数禁止包含 '..' 路径段", halt=True)
        proot = assert_within_fence(self.scope_root, self.scope_root / str(rpart).strip("/"))
        co = "/".join(p for p in PurePosixPath(old_sub.strip("/")).parts if p not in ("", ".", ".."))
        cn = "/".join(p for p in PurePosixPath(new_sub.strip("/")).parts if p not in ("", ".", ".."))
        if not co: raise KernelError("E_INVALID_SUBDIR", "源子目录不能为空")
        sdir = assert_within_fence(proot, proot / co, allow_missing_leaf=False)
        if not sdir.is_dir(): raise KernelError("E_SUBDIR_NOT_FOUND", f"源子目录不存在：{co}")
        ddir = assert_within_fence(proot, proot / cn) if cn else proot
        sreal, dreal = sdir.resolve(), ddir.resolve()
        if co == cn or sreal == dreal or sreal in dreal.parents:
            raise KernelError("E_INVALID_SUBDIR_MOVE", f"源子目录 '{co}' 与目标子目录 '{cn or '.'}' 相同或目标位于源子目录内部")
        mids: List[str] = []
        with scope_write_lock(self.scope_root, self.system_dir_name):
            card_rels = {c.rel_path: c for c in self.scan_cards().values()}
            plan: List[Tuple[Path, Path, Optional[CardRecord]]] = []
            for fp in sorted(sdir.rglob("*")):
                assert_within_fence(sdir, fp, allow_missing_leaf=False)
                if fp.is_dir(): continue
                tp = assert_within_fence(proot, ddir / fp.relative_to(sdir))
                if tp.exists() or is_link_or_junction(tp) or _safe_samefile(tp, fp):
                    raise KernelError("E_SUBDIR_TARGET_CONFLICT", f"目标路径已存在同名文件冲突：{tp.relative_to(self.scope_root).as_posix()}")
                crec = card_rels.get(fp.relative_to(self.scope_root).as_posix())
                if crec is not None and crec.meta.get("frozen_by_package"):
                    raise KernelError("E_CARD_FROZEN", f"子目录含已冻结卡片 '{crec.id}'，禁止迁移", blame_ids=[crec.id])
                if crec is None and fp.suffix.lower() == ".md":
                    raw_chk = self._read_md(fp)
                    if raw_chk.lstrip().startswith("---"):
                        m_chk, _, _ = self._parse_md(fp, raw_chk)
                        if m_chk.get("frozen_by_package"):
                            raise KernelError("E_CARD_FROZEN", f"子目录含已冻结卡片 '{m_chk.get('id') or fp.stem}'，禁止迁移", blame_ids=[str(m_chk.get("id") or "")])
                plan.append((fp, tp, crec))
            ddir.mkdir(parents=True, exist_ok=True)
            for fp, tp, crec in plan:
                if crec is not None:
                    m, b, ft = self._parse_md(fp, self._read_md(fp))
                    nrel, ot_m = tp.relative_to(self.scope_root).as_posix(), str(m.get("object_type") or crec.object_type)
                    if ot_m in self.objects:
                        self._sync_moved_card_path_fields(self.objects[ot_m], crec.id, m, nrel)
                    rb = _recal_assets(b, nrel, self.system_dir_name)
                    m["body_sha256"], m["updated_at"] = sha256_16(rb), utc_now_iso()
                    atomic_write_text(tp, serialize_card_markdown(m, rb, auto_footer=ft, extra_field_order=self._field_order(ot_m)))
                    mids.append(crec.id)
                else:
                    atomic_write_bytes(tp, fp.read_bytes())
                if not _safe_samefile(fp, tp):
                    fp.unlink()
            _cleanup_empty_parents(sdir, proot)
            self._project_views("move_subdir", {"moved_ids": mids, "actor": actor}, self.scan_cards())
        return {"partition": partition_key, "from": co, "to": cn, "moved_ids": mids}

    @staticmethod
    def _invoke_admin_check(admin_check: Optional[Callable[..., None]], *, consume_once: bool) -> None:
        if admin_check is not None:
            admin_check(consume_once=consume_once)

    @staticmethod
    def _coerce_typed_cli_val(key: str, val: Any, raw_s: Optional[str], ftype: str, is_list_fld: bool, cid: str) -> Any:
        """Apply schema-aware parsing to values supplied via CLI --set (raw_s != None)."""
        if raw_s is None: return val
        if ftype == "str" or key in ("title", "note", "offline_note", "summary", "description"): return raw_s
        if is_list_fld or ftype in ("list[str]", "non_empty_list[str]"):
            s = raw_s.strip()
            if s == "": return []
            if s.startswith("[") and s.endswith("]"):
                try:
                    parsed = json.loads(s, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
                    if isinstance(parsed, list): return parsed
                except json.JSONDecodeError:
                    return _split_quoted_csv(s[1:-1])
                except ValueError as exc:
                    raise KernelError("E_FIELD_TYPE", f"卡片 {cid} 字段 '{key}' JSON 列表含非法常量：{exc}", blame_ids=[cid]) from exc
            return val
        if ftype == "bool":
            low = raw_s.strip().lower()
            if low in ("true", "false"): return low == "true"
            return raw_s
        if ftype == "int":
            if re.fullmatch(r"-?(?:0|[1-9]\d*)", raw_s.strip()): return int(raw_s.strip())
            return raw_s
        if ftype == "float":
            if re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", raw_s.strip()): return float(raw_s.strip())
            return raw_s
        return val

    def _check_admin_gated_values(
        self,
        sp: Mapping[str, Any],
        ex: Optional[CardRecord],
        meta: Mapping[str, Any],
        skv: Mapping[str, Any],
    ) -> bool:
        """Return True if any admin_gated_values trigger fires for either a new or updated card."""
        for ag_k, ag_vs in (sp.get("admin_gated_values") or {}).items():
            ag_set = {str(x) for x in (ag_vs or [])}
            if not ag_set: continue
            ov = str(ex.meta.get(str(ag_k)) or "") if ex is not None else ""
            nv = str(meta.get(str(ag_k)) or "")
            if (nv != ov and nv in ag_set) or (str(skv.get(str(ag_k)) or "") in ag_set and nv in ag_set): return True
        return False

    def _existing_sidecar_owners(self, staged: Mapping[str, CardRecord], exclude_cid: str = "") -> Dict[str, str]:
        """Map case-folded attachment relative paths to owning card IDs across staged cards."""
        owners: Dict[str, str] = {}
        for c_id, c_rec in staged.items():
            if c_id == exclude_cid: continue
            sp = self.objects.get(c_rec.object_type) or {}
            slots = sp.get("attachments") or {}
            if not isinstance(slots, Mapping) or not slots: continue
            rec_shas = parse_sidecar_shas(c_rec.meta.get("sidecar_shas"))
            for sname, scfg in slots.items():
                if not isinstance(scfg, Mapping) or not scfg.get("path"): continue
                if str(sname) not in rec_shas: continue
                rel_s, _ = self._expand_slot(sp, scfg, c_id, c_rec.meta, card_rel=c_rec.rel_path, status=c_rec.status)
                if rel_s:
                    owners[rel_s.casefold()] = c_id
        return owners

    def put_batch(
        self,
        operations: List[Dict[str, Any]],
        *,
        actor: str = "Agent",
        default_type: str = "",
        admin_override: bool = False,
        admin_check: Optional[Callable[..., None]] = None,
    ) -> Dict[str, Any]:
        """Atomically validate, snapshot, and persist one or more card create/update operations."""
        self.assert_writable()
        self.ensure_scope_dirs()
        if not operations: raise KernelError("E_EMPTY_BATCH", "put 操作列表不能为空")
        _OPK = frozenset({
            "id", "type", "object_type", "alias", "set", "set_raw", "append_list", "subdir", "assets", "attach", "ingest_from",
            "keep_draft", "raw_markdown", "body", "replace_section", "section_content", "replace_span",
            "append_body", "expected_sha", "resolve_question", "answer", "by", "touch_fresh",
        })
        _SKIP_M = frozenset({
            "id", "uid", "object_type", "scope", "body_sha256",
            "upstream_snapshots", "sidecar_shas", "frozen_by_package", "review_round",
        })

        with scope_write_lock(self.scope_root, self.system_dir_name):
            self.check_strict_root_clean()
            cards = self.scan_cards()
            kids = set(cards.keys())
            is_multi = len(operations) > 1
            uid_map = {str(c.meta["uid"]): cid for cid, c in cards.items() if c.meta.get("uid")}
            amap: Dict[str, str] = {}
            rids: List[str] = []
            prep: List[Tuple[str, str, Dict[str, Any]]] = []
            bloc: Dict[str, str] = {}
            rign: Dict[str, List[str]] = {}
            batch_rkeys: Dict[Tuple[str, str], Tuple[str, str, Dict[str, List[str]]]] = {}
            seen_explicit_ids: Set[str] = set()

            def _nl(v: Any) -> List[str]:
                if v in (None, ""): return []
                if isinstance(v, list): return [str(x).strip() for x in v if str(x).strip()]
                s = str(v).strip()
                if s.startswith("[") and s.endswith("]"):
                    try:
                        p = json.loads(s)
                        if isinstance(p, list): return [str(x).strip() for x in p if str(x).strip()]
                    except json.JSONDecodeError:
                        pass
                return [x.strip() for x in s.split(",") if x.strip()]

            def _rk_flds(sp_r: Mapping[str, Any]) -> Set[str]:
                req_s = {str(x) for x in [*(sp_r.get("required") or []), *(sp_r.get("required_fields") or [])]}
                imm_s = {str(x) for x in (sp_r.get("immutable_fields") or [])}
                return (req_s & imm_s) - {"title", "created_by", "request_key"}

            def _tag_err(exc: KernelError, idx: int, lbl: str) -> KernelError:
                if is_multi and "batch[" not in exc.message:
                    loc = next((bloc[b] for b in (exc.blame_ids or []) if b in bloc), f"batch[{idx}]" + (f" ({lbl})" if lbl else ""))
                    exc.message = f"{loc}: {exc.message}"
                    exc.args = (exc.message,)
                return exc

            # Phase 1: Resolve targets, aliases, request_key idempotency, and ID allocation.
            for idx, rop in enumerate(operations):
                if not isinstance(rop, dict): raise KernelError("E_INVALID_BATCH_JSON", f"batch[{idx}] 须为 JSON 对象")
                op = dict(rop)
                opset = {**{k: v for k, v in op.items() if k not in _OPK}, **dict(op.get("set") or {})}
                op["set"] = opset
                rid = uid_map.get(str(op.get("id") or "").strip(), str(op.get("id") or "").strip())
                al = str(op.get("alias") or "").strip()
                al = ("$" + al) if (al and not al.startswith("$")) else al
                lbl = al or str(opset.get("title") or rid or "").strip()[:24]
                rt_raw = str(op.get("type") or op.get("object_type") or (default_type if not rid else "")).strip()
                try:
                    if al:
                        if not _ALIAS_RE.fullmatch(al):
                            raise KernelError("E_INVALID_ALIAS", f"批次别名 '{al}' 语法非法（须匹配 ^\\$[A-Za-z_][A-Za-z0-9_-]{{0,47}}$）")
                        if al in amap: raise KernelError("E_DUPLICATE_BATCH_ALIAS", f"同一批次内别名 '{al}' 重复声明")
                    if rid:
                        if rid in seen_explicit_ids:
                            raise KernelError("E_DUPLICATE_BATCH_TARGET", f"同一批次内重复改写同一卡片 '{rid}'，请合并为单条操作", blame_ids=[rid])
                        seen_explicit_ids.add(rid)
                    rt = self.resolve_object_type(rt_raw) if rt_raw else ""
                    if rid and rid in cards:
                        ex = cards[rid]
                        ot = rt or ex.object_type
                        if ot != ex.object_type: raise KernelError("E_TYPE_IMMUTABLE", f"卡片 {rid} 对象类型不可更改")
                        if ex.meta.get("frozen_by_package"):
                            att_pre = _parse_attach_arg(op.get("attach"), rid) if op.get("attach") else {}
                            s_pre = dict((self.objects.get(ot) or {}).get("attachments") or {})
                            b_mut = (
                                op.get("body") is not None
                                or op.get("append_body") is not None
                                or op.get("replace_section") is not None
                                or op.get("replace_span") is not None
                                or op.get("resolve_question") is not None
                                or op.get("subdir") is not None
                                or bool(op.get("raw_markdown"))
                                or bool(op.get("ingest_from"))
                                or bool(op.get("assets"))
                                or bool(op.get("touch_fresh"))
                            )
                            bad_st = "status" in opset and str(opset["status"]).strip() in (
                                COLD_STATUSES
                                | {
                                    "deferred",
                                    "revising",
                                    "returned",
                                    "rejected",
                                    "changes_requested",
                                    "deprecated",
                                    "archived",
                                    "cancelled",
                                    "paused",
                                    "draft",
                                    "open",
                                    "pending",
                                }
                            )
                            if (
                                not att_pre
                                or b_mut
                                or (set(opset.keys()) - {"status"})
                                or bad_st
                                or any(sn not in s_pre or not bool((s_pre[sn] or {}).get("allow_on_frozen")) for sn in att_pre)
                            ):
                                raise KernelError("E_CARD_FROZEN", f"卡片 {rid} 已被冻结，须先 reopen-revision", blame_ids=[rid])
                        cid = rid
                    elif rid:
                        if rid in self.load_purged_receipts():
                            raise KernelError("E_CARD_PURGED", f"卡片 {rid} 已超期清理，禁止改写", blame_ids=[rid])
                        rdir_chk = self.scope_root / self.system_dir_name / "history/retired"
                        rfile_chk = rdir_chk / f"{rid}.json"
                        if (
                            is_link_or_junction(rfile_chk)
                            or rfile_chk.exists()
                            or (
                                rdir_chk.is_dir()
                                and any(str((_read_json_obj(rp).get("meta") or {}).get("uid") or "") == rid for rp in rdir_chk.glob("*.json"))
                            )
                        ):
                            raise KernelError("E_CARD_RETIRED", f"卡片 {rid} 已退役归档，禁止显式同号重建；如需恢复请执行 trash --id {rid} --mode restore", blame_ids=[rid])
                        if rt in self.objects and self.objects[rt].get("addressing") == "uid_ordered":
                            if not re.fullmatch(r"[a-z][a-z0-9_]*-(?:[0-9]{4,}|[0-9a-f]{6,12})", rid):
                                raise KernelError("E_INVALID_CARD_ID", f"非法 uid_ordered 编号 '{rid}'")
                            ot, cid = rt, rid
                        else:
                            m = CARD_ID_RE.match(rid)
                            if not m or m.group(1) not in self.prefix_to_type:
                                raise KernelError("E_INVALID_CARD_ID", f"非法主键 ID '{rid}'")
                            inf = self.prefix_to_type[m.group(1)]
                            ot = rt or inf
                            if ot != inf: raise KernelError("E_ID_PREFIX_MISMATCH", f"ID '{rid}' 与类型 '{ot}' 不匹配")
                            cid = rid
                        kids.add(cid)
                    else:
                        ot = rt or self.resolve_object_type("", for_new=True)
                        rkey = str(opset.get("request_key") or "").strip()
                        sp_ot = self.objects[ot]
                        rkf = _rk_flds(sp_ot)
                        if rkey:
                            inf_c = [
                                c
                                for c in cards.values()
                                if c.object_type == ot
                                and c.status not in TERMINAL_REUSE_STATUSES
                                and str(c.meta.get("request_key") or "").strip() == rkey
                            ]
                            if len(inf_c) > 1: raise KernelError("E_KEY_CONFLICT", f"request_key '{rkey}' 命中多张在途卡")
                            if len(inf_c) == 1:
                                pr = inf_c[0]
                                rttl = str(opset.get("title") or "").strip()
                                if (rttl and rttl != pr.title) or any(fk in opset and _nl(opset.get(fk)) != _nl(pr.meta.get(fk)) for fk in rkf):
                                    raise KernelError("E_KEY_CONFLICT", f"request_key '{rkey}' 已绑定 {pr.id} 且标题或关键不可变字段冲突", blame_ids=[pr.id])
                                if al:
                                    amap[al] = pr.id
                                sp_idemp = self.objects.get(ot) or {}
                                idemp_ig = {str(x) for x in (sp_idemp.get("idempotency_ignore_fields") or ()) if str(x)}
                                skip_ig = {"title", "request_key", "created_by", *idemp_ig, *rkf}
                                ign = sorted(
                                    {
                                        k
                                        for k, v in opset.items()
                                        if k not in skip_ig
                                        and (_nl(v) if isinstance(pr.meta.get(k), list) else str(v).strip().lower())
                                        != (_nl(pr.meta.get(k)) if isinstance(pr.meta.get(k), list) else str(pr.meta.get(k, "")).strip().lower())
                                    }
                                    | {
                                        k
                                        for k in ("body", "append_body", "replace_section", "raw_markdown", "resolve_question", "assets")
                                        if op.get(k) and not (k == "body" and str(op[k]).strip() in pr.body)
                                    }
                                )
                                if ign:
                                    rign[pr.id] = ign
                                rids.append(pr.id)
                                continue
                            bkey = (ot, rkey)
                            if bkey in batch_rkeys:
                                bcid, bttl, b_rkmap = batch_rkeys[bkey]
                                rttl = str(opset.get("title") or "").strip()
                                if (rttl and bttl and rttl != bttl) or any(fk in opset and _nl(opset.get(fk)) != b_rkmap.get(fk, []) for fk in rkf):
                                    raise KernelError("E_KEY_CONFLICT", f"同一批次内 request_key '{rkey}' 重复且标题或关键字段冲突", blame_ids=[bcid])
                                if al:
                                    amap[al] = bcid
                                rids.append(bcid)
                                continue
                        sp_alloc = self.objects.get(ot) or {}
                        ipf_alloc = str(sp_alloc.get("id_prefix_field") or "").strip()
                        cid = self.allocate_next_id(ot, kids, prefix_hint=str(opset.get(ipf_alloc) or "") if ipf_alloc else "")
                        kids.add(cid)
                        if rkey:
                            batch_rkeys[(ot, rkey)] = (cid, str(opset.get("title") or "").strip(), {fk: _nl(opset.get(fk)) for fk in rkf})
                except KernelError as exc:
                    raise _tag_err(exc, idx, lbl) from exc
                if al:
                    amap[al] = cid
                bloc[cid] = f"batch[{idx}]" + (f" ({lbl})" if lbl else "")
                op["_bidx"] = idx
                op["_blbl"] = lbl
                prep.append((cid, ot, op))

            if not prep and rids:
                return {"saved_ids": list(dict.fromkeys(rids)), "reused_ids": list(dict.fromkeys(rids)),
                    "alias_map": amap, "cards": cards, "reuse_ignored": rign}

            al_re = (re.compile("(?:" + "|".join(re.escape(a) for a in sorted(amap, key=len, reverse=True)) + r")(?![A-Za-z0-9_])") if amap else None)

            def _sub(text: str) -> str:
                return al_re.sub(lambda m: amap[m.group(0)], text) if al_re is not None else text

            def _clean_val(fk_c: str, fv_c: Any, cid_c: str, list_keys_c: Set[str]) -> Any:
                if isinstance(fv_c, float) and not math.isfinite(fv_c):
                    raise KernelError("E_FIELD_TYPE", f"卡片 {cid_c} 字段 '{fk_c}' 禁止非有限浮点数", blame_ids=[cid_c])
                if isinstance(fv_c, dict): return fv_c
                if isinstance(fv_c, str):
                    if "\x00" in fv_c:
                        raise KernelError("E_FIELD_TYPE", f"卡片 {cid_c} 字段 '{fk_c}' 禁止包含 NUL 空字节", blame_ids=[cid_c])
                    s_v = _sub(fv_c)
                    if fk_c in list_keys_c:
                        if s_v.strip() == "": return []
                        raise KernelError("E_FIELD_TYPE", f"卡片 {cid_c} 字段 '{fk_c}' 须为字符串列表", blame_ids=[cid_c])
                    return s_v
                if isinstance(fv_c, (list, tuple)):
                    out_l: List[str] = []
                    for it_c in fv_c:
                        if it_c is None or isinstance(it_c, (dict, list, tuple)) or (isinstance(it_c, float) and not math.isfinite(it_c)):
                            raise KernelError("E_FIELD_TYPE", f"卡片 {cid_c} 列表字段 '{fk_c}' 禁止空值、嵌套结构或 NaN/Infinity", blame_ids=[cid_c])
                        s_it = _sub(str(it_c))
                        if "\x00" in s_it:
                            raise KernelError("E_FIELD_TYPE", f"卡片 {cid_c} 列表字段 '{fk_c}' 禁止包含 NUL 空字节", blame_ids=[cid_c])
                        out_l.append(s_it)
                    return out_l
                if fk_c in list_keys_c:
                    if fv_c is None: return []
                    raise KernelError("E_FIELD_TYPE", f"卡片 {cid_c} 字段 '{fk_c}' 须为字符串列表", blame_ids=[cid_c])
                return fv_c

            # Phase 2: Pure in-memory staging, schema validation, transitions, hooks (ZERO disk writes!).
            staged: Dict[str, CardRecord] = dict(cards)
            decs_out: List[Tuple[Path, str]] = []
            sids: List[str] = []
            used_uids: Dict[str, str] = dict(uid_map)
            staged_assets: Dict[Path, bytes] = {}
            refresh_snaps: Set[str] = set()
            staged_sidecars: Dict[str, bytes] = {}
            staged_dir_attachments: Dict[str, Dict[str, bytes]] = {}
            staged_sidecar_owner: Dict[str, Tuple[str, str]] = {}
            staged_subitem_hashes: Dict[str, Dict[str, str]] = {}
            consumed_drafts: List[Path] = []
            tg_hooks: List[Tuple[str, str, str]] = []
            need_admin_commit = False
            cur_op: Dict[str, Any] = {}

            try:
                for cid, ot, op in prep:
                    cur_op = op
                    sp = self.objects[ot]
                    ex = staged.get(cid)
                    esha = str(op.get("expected_sha") or "").strip().lower()
                    slot_cfgs = {str(k): dict(v) for k, v in (sp.get("attachments") or {}).items() if isinstance(v, Mapping)}
                    si_cfg = sp.get("subitem_index") if isinstance(sp.get("subitem_index"), Mapping) else None
                    subitem_slot = str(si_cfg.get("slot") or "").strip() if si_cfg else ""
                    ingest_slot = next((k for k, v in slot_cfgs.items() if bool(v.get("ingest_attach"))), "")
                    att_map = _parse_attach_arg(op.get("attach"), cid) if op.get("attach") else {}
                    managed_shas = {str(sc["sha_field"]).strip() for sc in slot_cfgs.values() if str(sc.get("sha_field") or "").strip()}
                    attaching_shas = {
                        str(slot_cfgs[sn]["sha_field"]).strip()
                        for sn in att_map
                        if sn in slot_cfgs and str(slot_cfgs[sn].get("sha_field") or "").strip()
                    }
                    cfield = str(sp.get("citation_field") or "").strip()
                    mfields_ot = package_member_fields(sp)
                    tdecl_p = {str(k): str(v).strip() for k, v in (sp.get("types") or {}).items()}
                    list_flds = (
                        set(_LIST_HINT_KEYS)
                        | ({cfield} if cfield else set())
                        | set(mfields_ot)
                        | {tk for tk, tv in tdecl_p.items() if tv in ("list[str]", "non_empty_list[str]")}
                        | {
                            str(x)
                            for x in [
                                *(sp.get("required") or []),
                                *(sp.get("required_fields") or []),
                                *(sp.get("optional") or []),
                                *(sp.get("optional_fields") or []),
                            ]
                            if str(x).endswith("_ids")
                        }
                    )
                    is_human_edited_card = bool(ex is not None and ex.stored_body_sha256 and ex.body_sha256 != ex.stored_body_sha256)
                    if esha:
                        if ex is None:
                            raise KernelError("E_CARD_NOT_FOUND", f"--expected-sha 目标 '{cid}' 不存在", blame_ids=[cid])
                        if len(esha) != 16 or esha != self.approval_sha_for_card(ex):
                            hint_h = "（检测到人类手工正文修改，请先 query --id 实读并融合保留人类手写内容）" if is_human_edited_card else ""
                            raise KernelError("E_VERSION_MISMATCH", f"卡片 {cid} 16 位审批摘要不匹配{hint_h}", input_required=True, blame_ids=[cid])
                    elif is_human_edited_card and not admin_override and any(op.get(k) is not None for k in ("body", "raw_markdown", "replace_section", "ingest_from")):
                        cur_asha = self.approval_sha_for_card(ex)
                        raise KernelError(
                            "E_HUMAN_EDIT_CONFLICT",
                            f"检测到卡片 {cid} 存在人类手工正文修改（stored={ex.stored_body_sha256} != live={ex.body_sha256}），禁止静默覆盖人类手写内容；请先 query --id {cid} 实读并融合保留后再携带最新 --expected-sha {cur_asha}（或改用 --replace-span / --append-body 局部写入）",
                            input_required=True,
                            blame_ids=[cid],
                            recovery=[self.cfg["cli_alias"], "query", "--scope", self.scope_id, "--id", cid],
                        )

                    meta: Dict[str, Any] = dict(ex.meta) if ex else {}
                    body = ex.body if ex else ""
                    ft = ex.auto_footer if ex else ""
                    pm: Dict[str, Any] = {}
                    if op.get("raw_markdown"):
                        pm, pb, pf = parse_card_markdown(_sub(str(op["raw_markdown"])))
                        for k, v in pm.items():
                            if k not in _SKIP_M and k not in managed_shas:
                                meta[k] = _clean_val(str(k), v, cid, list_flds)
                        body = pb
                        ft = pf or ft

                    raw_set_map: Dict[str, str] = dict(op.get("set_raw") or {})
                    skv: Dict[str, Any] = {}
                    for k, v in (op.get("set") or {}).items():
                        if k in ("_bidx", "_blbl"): continue
                        ks = str(k)
                        skv[ks] = self._coerce_typed_cli_val(ks, v, raw_set_map.get(ks), tdecl_p.get(ks, ""), ks in list_flds, cid)
                    for ak, av in (op.get("append_list") or {}).items():
                        aks = str(ak); add_vs = [str(x).strip() for x in (av if isinstance(av, list) else [av]) if str(x).strip()]
                        cur_v = skv.get(aks, meta.get(aks))
                        if cur_v is None or cur_v == "": cur_l: List[str] = []
                        elif isinstance(cur_v, list): cur_l = [str(x) for x in cur_v]
                        else: raise KernelError("E_FIELD_TYPE", f"卡片 {cid} 字段 '{aks}' 非列表类型，禁止 --append-list", blame_ids=[cid])
                        skv[aks] = list(dict.fromkeys([*cur_l, *add_vs]))

                    bad_k = next((str(k) for k in (*skv.keys(), *pm.keys()) if not _FM_KEY_RE.match(str(k))), None)
                    if bad_k is not None:
                        raise KernelError("E_INVALID_FIELD_NAME", f"卡片 {cid} 字段键名 {bad_k!r} 非法", blame_ids=[cid])
                    for fk_sha in ("sidecar_shas", *sorted(managed_shas)):
                        if fk_sha == "sidecar_shas" or fk_sha not in attaching_shas:
                            if fk_sha in skv or (fk_sha in pm and (ex is None or pm.get(fk_sha) != ex.meta.get(fk_sha))):
                                raise KernelError("E_FORGED_SIDECAR_SHA", f"卡片 {cid} 伴生制品哈希字段 '{fk_sha}' 禁止手工传入或伪造，须通过 --attach 自动回填", blame_ids=[cid])
                    if "review_round" in skv and not admin_override:
                        raise KernelError("E_IMMUTABLE_FIELD", f"卡片 {cid} 受管字段 'review_round' 禁止通过 --set 重置", blame_ids=[cid])
                    if ex is not None and not admin_override and str(ex.meta.get("created_by") or "").strip():
                        if any(
                            "created_by" in sm_c and str(sm_c.get("created_by") or "").strip() != str(ex.meta.get("created_by") or "").strip()
                            for sm_c in (skv, pm)
                        ):
                            raise KernelError("E_IMMUTABLE_FIELD", f"卡片 {cid} 创建方字段 'created_by' 禁止篡改", blame_ids=[cid])
                    mg_flds = [str(x) for x in (sp.get("managed_fields") or []) if str(x)]
                    if ex is not None and mg_flds:
                        if not admin_override and any(
                            mfk in skv and str(skv[mfk] if skv[mfk] is not None else "").strip() != str(ex.meta.get(mfk) or "").strip()
                            for mfk in mg_flds
                        ):
                            raise KernelError("E_IMMUTABLE_FIELD", f"卡片 {cid} 状态机托管字段禁止通过 --set 手工篡改", blame_ids=[cid])
                        for mfk in mg_flds:
                            if mfk in ex.meta:
                                meta[mfk] = ex.meta[mfk]
                            elif not admin_override:
                                meta.pop(mfk, None)

                    tr_k = {str(x) for x in (sp.get("transient_fields") or []) if str(x)}
                    leg = (
                        set(KERNEL_MANAGED_ORDER)
                        | set(COMMON_TRACE_ORDER)
                        | {str(x) for x in (sp.get("required") or [])}
                        | {str(x) for x in (sp.get("required_fields") or [])}
                        | {str(x) for x in (sp.get("optional") or [])}
                        | {str(x) for x in (sp.get("optional_fields") or [])}
                        | {str(x) for x in (sp.get("allow_empty") or [])}
                        | set(mg_flds)
                        | set((sp.get("enums") or {}).keys())
                        | set((sp.get("types") or {}).keys())
                        | managed_shas
                        | {str(sc["path_field"]).strip() for sc in slot_cfgs.values() if str(sc.get("path_field") or "").strip()}
                        | {str(sc["name_field"]).strip() for sc in slot_cfgs.values() if str(sc.get("name_field") or "").strip()}
                        | {
                            str(sfk).strip()
                            for sc in slot_cfgs.values()
                            for sfk in ((sc.get("set_fields") or {}).keys() if isinstance(sc.get("set_fields"), Mapping) else ())
                            if str(sfk).strip() and str(sfk).strip() not in KERNEL_MANAGED_ORDER
                        }
                        | set(mfields_ot)
                        | ({cfield} if cfield else set())
                        | tr_k
                    )

                    if op.get("ingest_from"):
                        if op.get("body") is not None or op.get("raw_markdown"):
                            raise KernelError("E_CONFLICTING_BODY_FLAGS", f"卡片 {cid} --ingest-from 禁止与 --body 或 --body-file 同时使用", blame_ids=[cid])
                        ing_s = _sub(str(op["ingest_from"])).strip()
                        cand_ing = Path(ing_s) if Path(ing_s).is_absolute() else (self.scope_root / ing_s.lstrip("/"))
                        ing_p = assert_within_fence(self.scope_root, cand_ing, allow_missing_leaf=False)
                        if not ing_p.is_file():
                            raise KernelError("E_INGEST_SOURCE_MISSING", f"待收编草稿文件不存在：{ing_s}", blame_ids=[cid])
                        ing_rel = ing_p.relative_to(self.scope_root).as_posix()
                        _, ing_zone = self._match_zone(ing_rel, {"staging", "unmanaged"})
                        if ing_zone is None:
                            raise KernelError("E_INVALID_INGEST_SOURCE", f"--ingest-from 仅允许从已声明的 staging/unmanaged 区域收编，拒绝读取 '{ing_rel}'", blame_ids=[cid])
                        raw_ing = self._read_md(ing_p).lstrip("\ufeff").replace("\r\n", "\n")
                        if raw_ing.startswith("---\n"):
                            imeta, ibody, ift = self._parse_md(ing_p, raw_ing)
                            for ik, iv in imeta.items():
                                if ik not in _SKIP_M and ik not in managed_shas and (not self.strict_fields or ik in leg):
                                    meta[ik] = _clean_val(str(ik), iv, cid, list_flds)
                            body = _sub(ibody)
                            ft = ift or ft
                        else:
                            if "\x00" in raw_ing:
                                raise KernelError("E_CORRUPT_CARD_FILE", f"草稿文件 {ing_rel} 含非法 NUL 空字节", halt=True)
                            body = _sub(raw_ing)
                        if not str(skv.get("title") or meta.get("title") or "").strip():
                            hm_i = re.search(r"^#\s+(.+?)\s*$", body, re.M)
                            meta["title"] = hm_i.group(1).strip() if hm_i else ing_p.stem
                        zkind = str(ing_zone.get("kind") or "")
                        zon_ing = str(ing_zone.get("on_ingest") or ("move" if zkind == "unmanaged" else "keep")).strip()
                        if zkind == "staging":
                            if ingest_slot and ingest_slot in slot_cfgs and ingest_slot not in att_map:
                                att_map[ingest_slot] = ing_rel
                            elif zon_ing == "move" and not bool(op.get("keep_draft")):
                                consumed_drafts.append(ing_p)
                        elif zon_ing == "move" and not bool(op.get("keep_draft")):
                            consumed_drafts.append(ing_p)

                    if self.strict_fields:
                        unk = sorted(k for k in ((set(skv.keys()) | set(meta.keys())) - set(ex.meta.keys() if ex else ())) if k not in leg)
                        if unk:
                            raise KernelError("E_UNKNOWN_FIELD", f"对象 '{ot}' 拒绝未在 schema/meta.yaml 白名单声明的字段 {unk}",
                                blame_ids=[cid], recovery=[self.cfg["cli_alias"], "put", "--type", ot, "--template"])

                    for k, v in skv.items():
                        if k not in _SKIP_M or (k == "review_round" and admin_override):
                            meta[k] = _clean_val(str(k), v, cid, list_flds)

                    tr_vals: Dict[str, Any] = {}
                    for tk_tr in tr_k:
                        if tk_tr in skv:
                            tr_vals[tk_tr] = meta.get(tk_tr, skv[tk_tr])
                        elif tk_tr in pm:
                            tr_vals[tk_tr] = meta.get(tk_tr, pm[tk_tr])
                        elif tk_tr in meta and (ex is None or tk_tr not in ex.meta):
                            tr_vals[tk_tr] = meta[tk_tr]
                        if ex is None or tk_tr not in ex.meta:
                            meta.pop(tk_tr, None)
                        else:
                            meta[tk_tr] = ex.meta[tk_tr]

                    is_ao = bool(
                        ex is not None
                        and not admin_override
                        and ex.status in (sp.get("append_only_statuses") or ())
                        and str(meta.get("status") or ex.status) == ex.status
                    )
                    if is_ao and ex is not None:
                        for lk in sp.get("immutable_fields") or ():
                            lks = str(lk)
                            is_lst = isinstance(ex.meta.get(lks), list) or isinstance(meta.get(lks), list) or lks in list_flds
                            if is_lst:
                                chg = _nl(meta.get(lks)) != _nl(ex.meta.get(lks))
                            else:
                                chg = str(meta.get(lks) if meta.get(lks) is not None else "").strip() != str(
                                    ex.meta.get(lks) if ex.meta.get(lks) is not None else ""
                                ).strip()
                            if chg:
                                raise KernelError("E_IMMUTABLE_FIELD", f"卡片 {cid} 当前处于 '{ex.status}' 锁定态，禁止原地修改受保护字段 '{lks}'", blame_ids=[cid])
                        if (
                            op.get("body") is not None
                            or op.get("raw_markdown")
                            or op.get("replace_section") is not None
                            or op.get("replace_span") is not None
                            or op.get("ingest_from")
                        ):
                            raise KernelError("E_IMMUTABLE_BODY", f"卡片 {cid} 当前处于 '{ex.status}' 只读追加态，核心正文已锁定，仅允许通过 --append-body 追加记录", blame_ids=[cid])

                    nb = _sub(str(op["body"])) if op.get("body") is not None else body
                    rs_v = op.get("replace_section")
                    if rs_v is not None:
                        if isinstance(rs_v, (list, tuple)) and len(rs_v) == 2:
                            rh, rc = str(rs_v[0]), str(rs_v[1])
                        elif isinstance(rs_v, dict) and "heading" in rs_v:
                            rh, rc = str(rs_v["heading"]), str(rs_v.get("content") or "")
                        elif isinstance(rs_v, str) and ("section_content" in op or op.get("body") is not None):
                            rh = rs_v
                            rc = str(op["section_content"] if op.get("section_content") is not None else op.get("body"))
                            nb = body
                        else:
                            raise KernelError("E_INVALID_REPLACE_SECTION", f"卡片 {cid} replace_section 须传 [标题, 新内容] 或配合 section_content 传标题字符串", blame_ids=[cid])
                        nb = _replace_section(nb, rh, _sub(rc))

                    if op.get("replace_span") is not None:
                        if ex is None:
                            raise KernelError("E_CARD_NOT_FOUND", f"卡片 {cid} 不存在，无法执行 --replace-span", blame_ids=[cid])
                        if not esha:
                            raise KernelError("E_EXPECTED_SHA_REQUIRED", f"卡片 {cid} 执行 --replace-span 须提供 16 位 --expected-sha", input_required=True, blame_ids=[cid])
                        if sp.get("immutable_body"):
                            raise KernelError("E_IMMUTABLE_BODY", f"对象 '{ot}'（{cid}）开启了 immutable_body，禁止修改正文原文", blame_ids=[cid])
                        r_sp = op["replace_span"]
                        spans = list(r_sp) if isinstance(r_sp, (list, tuple)) else [r_sp]
                        if not spans:
                            raise KernelError("E_INVALID_REPLACE_SPAN", f"卡片 {cid} replace_span 不能为空", blame_ids=[cid])
                        cb_sp, ft_sp = split_auto_footer(nb)
                        for sit in spans:
                            if not isinstance(sit, Mapping) or not isinstance(sit.get("old"), str) or not sit["old"] or not isinstance(sit.get("new"), str):
                                raise KernelError("E_INVALID_REPLACE_SPAN", f"卡片 {cid} replace_span 元素须含非空字符串 old 与字符串 new", blame_ids=[cid])
                            occ = 0 if sit.get("occurrence") is None else sit.get("occurrence")
                            if not isinstance(occ, int) or isinstance(occ, bool) or occ < 0:
                                raise KernelError("E_INVALID_REPLACE_SPAN", f"卡片 {cid} replace_span.occurrence 须为非负整数", blame_ids=[cid])
                            old_t, new_t = _sub(sit["old"]), _sub(sit["new"])
                            mpos: List[int] = []
                            cur_p = 0
                            while True:
                                hp = cb_sp.find(old_t, cur_p)
                                if hp == -1: break
                                mpos.append(hp)
                                cur_p = hp + len(old_t)
                            if not mpos or occ > len(mpos):
                                raise KernelError("E_SPAN_NOT_FOUND", f"卡片 {cid} 正文未匹配待替换片段（命中 {len(mpos)} 处，occurrence={occ}）：{old_t[:48]!r}", blame_ids=[cid])
                            if occ == 0 and len(mpos) > 1:
                                raise KernelError("E_AMBIGUOUS_SPAN", f"卡片 {cid} 待替换片段命中 {len(mpos)} 处，存在歧义，请指定 occurrence（1..{len(mpos)}）", blame_ids=[cid])
                            tp_i = mpos[(occ - 1) if occ > 0 else 0]
                            cb_sp = cb_sp[:tp_i] + new_t + cb_sp[tp_i + len(old_t) :]
                        nb = (cb_sp.rstrip() + "\n\n" + ft_sp + "\n") if ft_sp else cb_sp

                    if op.get("append_body") is not None:
                        if len(str(op["append_body"]).encode("utf-8")) > MAX_APPEND_BODY_BYTES:
                            raise KernelError("E_PAYLOAD_TOO_LARGE", f"卡片 {cid} 单次 --append-body 超过 128 KiB 上限，请将大体积产物拆分至伴生附件或输出区后引用摘要", blame_ids=[cid])
                        ad = _sub(str(op["append_body"])).strip()
                        asec = str(sp.get("append_section") or "").strip()
                        sre = _append_sec_re(asec) if (is_ao and asec and ad) else None
                        if sre is not None and not sre.search(nb) and not sre.search(ad):
                            ad = f"{asec}\n\n{ad}"
                        nb = (nb.rstrip() + "\n\n" + ad + "\n") if nb.strip() else (ad + "\n")

                    cb, _ = split_auto_footer(strip_template_comments(nb))
                    if "\x00" in cb:
                        raise KernelError("E_FRONTMATTER_SYNTAX", f"卡片 {cid} 正文禁止包含 NUL 空字节", blame_ids=[cid])
                    if len(cb.encode("utf-8")) > MAX_CARD_BODY_BYTES:
                        raise KernelError("E_PAYLOAD_TOO_LARGE", f"卡片 {cid} 正文超过 512 KiB 上限，请拆分卡片或将大产物拆分至伴生附件/输出区", blame_ids=[cid])
                    if ex is not None and sp.get("immutable_body") and sha256_16(cb) != ex.body_sha256:
                        raise KernelError("E_IMMUTABLE_BODY", f"对象 '{ot}'（{cid}）开启了 immutable_body，禁止修改正文原文", blame_ids=[cid])

                    if op.get("resolve_question") is not None:
                        if self.require_question_sha and ex is not None and not esha and not admin_override:
                            raise KernelError("E_EXPECTED_SHA_REQUIRED", f"卡片 {cid} 执行 --resolve-question 须传 16 位 --expected-sha 防并发串位", input_required=True, blame_ids=[cid])
                        rq = op["resolve_question"]
                        if isinstance(rq, bool) or not re.fullmatch(r"-?\d+", str(rq).strip()):
                            raise KernelError("E_INVALID_QUESTION_INDEX", f"卡片 {cid} --resolve-question 须为非负整数索引", blame_ids=[cid])
                        qi = int(str(rq).strip())
                        ans = str(op.get("answer") or "").strip()
                        bw = str(op.get("by") or actor).strip()
                        if not ans: raise KernelError("E_EMPTY_ANSWER", "--resolve-question 须提供非空 --answer")
                        if "\x00" in ans or "\x00" in bw or "\n" in bw or "\r" in bw or "|" in bw:
                            raise KernelError("E_INVALID_FLAG_VALUE", "--answer / --by 包含非法控制字符或管道分隔符", blame_ids=[cid])
                        oqs = list(meta.get("open_questions") or [])
                        if qi < 0 or qi >= len(oqs):
                            raise KernelError("E_QUESTION_INDEX", f"卡片 {cid} open_questions 索引越界", blame_ids=[cid])
                        cstem = (
                            PurePosixPath(ex.rel_path).stem
                            if (ex and str(meta.get("title") or ex.title) == ex.title)
                            else f"{cid}-{sanitize_title_slug(str(meta.get('title') or cid))}"
                        )
                        did_d, dp_d, dmd_d = self._build_dec(cid, str(oqs.pop(qi)), ans, bw, len(decs_out), card_stem=cstem)
                        decs_out.append((dp_d, dmd_d))
                        meta["open_questions"] = oqs
                        ans_1l = re.sub(r"\s+", " ", ans.replace("|", "/")).strip()
                        meta["decisions"] = [*(meta.get("decisions") or []), f"{did_d} | {ans_1l} | by={bw} @ {utc_now_iso()[:10]}"]

                    sts = [str(s) for s in (sp.get("statuses") or ["active"])]
                    now_ts = utc_now_iso()
                    meta["id"] = cid
                    meta["object_type"] = ot
                    meta["scope"] = self.scope_id
                    meta["updated_at"] = now_ts
                    if sp.get("addressing") == "uid_ordered":
                        cuid = str((ex.meta.get("uid") if ex else None) or meta.get("uid") or "")
                        if cuid and used_uids.get(cuid) not in (None, cid):
                            raise KernelError("E_DUPLICATE_UID", f"卡片 {cid} uid '{cuid}' 冲突", blame_ids=[cid])
                        while not cuid or (cuid in used_uids and used_uids[cuid] != cid):
                            cuid = sha256_16(f"{cid}:{meta['updated_at']}:{os.urandom(8).hex()}")
                        meta["uid"] = cuid
                        used_uids[cuid] = cid
                    meta.setdefault("status", sts[0])
                    meta.setdefault("frozen_by_package", ex.meta.get("frozen_by_package", "") if ex else "")
                    if ex is None:
                        meta.setdefault("created_by", actor or "Agent")
                    else:
                        if str(ex.meta.get("created_by") or "").strip() and not admin_override:
                            meta["created_by"] = ex.meta["created_by"]
                        if actor:
                            meta["updated_by"] = actor
                    meta.setdefault("review_round", int(ex.meta.get("review_round", 0)) if ex else 0)
                    meta.setdefault("open_questions", [])
                    meta.setdefault("decisions", [])
                    for dk, dv in (sp.get("defaults") or {}).items():
                        meta.setdefault(str(dk), dv)
                    if "tags" in meta and isinstance(meta["tags"], list):
                        meta["tags"] = normalize_obsidian_tags(meta["tags"])
                    ttl = str(meta.get("title") or "").strip()
                    if not ttl: raise KernelError("E_MISSING_FIELD", f"卡片 {cid} 缺少必填字段 'title'", blame_ids=[cid])
                    cb = expand_and_audit_markdown(cb, cid=cid, title=ttl, expand=not bool(ex is not None and sp.get("immutable_body")))
                    if ex is not None and not admin_override and not esha and op.get("replace_section") is None and op.get("replace_span") is None and any(op.get(k) is not None for k in ("body", "raw_markdown", "ingest_from")):
                        ob_len, ol_cnt, nb_len, nl_cnt = len(ex.body.encode("utf-8")), len(ex.body.splitlines()), len(cb.encode("utf-8")), len(cb.splitlines())
                        if ob_len >= 2048 and ol_cnt >= 40 and nb_len < ob_len // 2 and (ob_len - nb_len) >= 1500:
                            cur_asha = self.approval_sha_for_card(ex)
                            raise KernelError("E_BODY_SHRINK_GUARD", f"卡片 {cid} 正文将从 {ob_len} 字节/{ol_cnt} 行骤减至 {nb_len} 字节/{nl_cnt} 行（疑似将 query 溢写预览或残缺草稿全量覆盖写回）；局部修改请改用 --replace-span / --replace-section，确需大幅精简请先 query --lines 核对全文并携带 --expected-sha {cur_asha}", input_required=True, blame_ids=[cid], recovery=[self.cfg["cli_alias"], "query", "--scope", self.scope_id, "--id", cid, "--lines", "1:120"])

                    # Pre-check admin_gated_values (both new and existing cards) WITHOUT consuming --once grant yet!
                    if not admin_override and admin_check is not None and self._check_admin_gated_values(sp, ex, meta, skv):
                        if esha or ex is None:
                            self._invoke_admin_check(admin_check, consume_once=False)
                        need_admin_commit = True

                    bpr_fn = str(sp.get("before_put_rule") or "").strip() or (
                        f"before_put_{ot}"
                        if f"before_put_{ot}" in self.star_prog.functions
                        else ("before_put" if "before_put" in self.star_prog.functions else "")
                    )
                    if bpr_fn:
                        decl_bkts_bp = self._declared_bucket_names(sp)
                        old_bkt = (
                            PurePosixPath(ex.rel_path).parts[1]
                            if (ex and len(PurePosixPath(ex.rel_path).parts) >= 2 and PurePosixPath(ex.rel_path).parts[1] in decl_bkts_bp)
                            else (self._status_bucket(sp, ex.status) if ex else "active")
                        )
                        op_ctx = AttrDict(
                            {
                                "is_new": ex is None,
                                "now": now_ts,
                                "admin_override": bool(admin_override),
                                "expected_sha": esha,
                                "has_expected_sha": bool(esha),
                                "is_append_only": is_ao,
                                "old_bucket": old_bkt,
                                "append_body": str(op.get("append_body") or ""),
                                "has_append_body": op.get("append_body") is not None and bool(str(op.get("append_body") or "").strip()),
                                "raw_set": _wrap_attr(skv),
                                "raw_frontmatter": _wrap_attr(pm),
                                "transient": _wrap_attr(tr_vals),
                            }
                        )
                        card_ctx = AttrDict(
                            {
                                **_wrap_attr(meta),
                                "id": cid,
                                "object_type": ot,
                                "prefix": str(sp.get("prefix") or ""),
                                "scope": self.scope_id,
                                "status": str(meta.get("status") or sts[0]),
                                "title": ttl,
                                "body": cb,
                            }
                        )
                        try:
                            sr_bp = eval_star_rule(self.star_prog, bpr_fn, {"old": (ex.to_eval_proxy() if ex is not None else None), "card": card_ctx, "actor": actor, "op": op_ctx, "dicts": self.dicts},
                                default_blame=[cid], allow_empty_mapping=True)
                        except ExprError as exc:
                            raise KernelError(exc.code, f"卡片 {cid} before_put 规则异常：{exc.message}", blame_ids=[cid]) from exc
                        if not sr_bp.passed:
                            raise KernelError(sr_bp.error_code or "E_CARD_INVARIANT_FAILED", sr_bp.message,
                                input_required=sr_bp.input_required, blame_ids=(sr_bp.blame_ids or [cid]))
                        if isinstance(sr_bp.value, Mapping):
                            bad_pk = set(sr_bp.value.keys()) - {"set", "unset", "body"}
                            if bad_pk:
                                raise KernelError("E_STAR_INVALID_PATCH", f"before_put 返回未知补丁键：{sorted(bad_pk)}", blame_ids=[cid])
                            for uk in sr_bp.value.get("unset") or ():
                                uks = str(uk)
                                if uks in ("id", "uid", "object_type", "scope", "title", "status") or uks in _SKIP_M or uks in managed_shas:
                                    raise KernelError("E_STAR_INVALID_PATCH", f"before_put 禁止移除受控内核字段 '{uks}'", blame_ids=[cid])
                                meta.pop(uks, None)
                            if isinstance(sr_bp.value.get("set"), Mapping):
                                for pk_s, pv_s in sr_bp.value["set"].items():
                                    pks = str(pk_s)
                                    if not _FM_KEY_RE.match(pks) or pks in _SKIP_M or pks in managed_shas or pks in tr_k:
                                        raise KernelError("E_STAR_INVALID_PATCH", f"before_put 禁止改写受控或瞬态字段 '{pks}'", blame_ids=[cid])
                                    if self.strict_fields and pks not in leg:
                                        raise KernelError("E_UNKNOWN_FIELD", f"before_put 写入未声明字段 '{pks}'", blame_ids=[cid])
                                    meta[pks] = _clean_val(pks, list(pv_s) if isinstance(pv_s, tuple) else pv_s, cid, list_flds)
                            if "body" in sr_bp.value and sr_bp.value["body"] is not None:
                                if not isinstance(sr_bp.value["body"], str) or "\x00" in sr_bp.value["body"]:
                                    raise KernelError("E_STAR_INVALID_PATCH", "before_put 返回 body 非法", blame_ids=[cid])
                                cb_p, _ = split_auto_footer(strip_template_comments(sr_bp.value["body"]))
                                if len(cb_p.encode("utf-8")) > MAX_CARD_BODY_BYTES:
                                    raise KernelError("E_PAYLOAD_TOO_LARGE", f"卡片 {cid} 正文超过 512 KiB 上限", blame_ids=[cid])
                                cb = expand_and_audit_markdown(cb_p, cid=cid, title=str(meta.get("title") or ttl), expand=False)
                            ttl = str(meta.get("title") or "").strip()
                            if not ttl:
                                raise KernelError("E_MISSING_FIELD", f"卡片 {cid} 缺少必填字段 'title'", blame_ids=[cid])

                    if not admin_override and admin_check is not None and self._check_admin_gated_values(sp, ex, meta, skv):
                        self._invoke_admin_check(admin_check, consume_once=False)
                        need_admin_commit = True

                    crel = ex.rel_path if ex else None
                    trel = self._layout_path(sp, cid, ttl, str(meta["status"]), crel, op.get("subdir"), meta)
                    assert_within_fence(self._card_fence(sp, trel), self.scope_root / trel)
                    if ex is not None and crel and crel != trel:
                        self._sync_moved_card_path_fields(sp, cid, meta, trel)
                    if op.get("assets"):
                        cb = self._stage_assets(list(op["assets"]), trel, cb, meta.get("open_questions") or [], cid, staged_assets=staged_assets)
                    elif crel and crel != trel:
                        cb = _recal_assets(cb, trel, self.system_dir_name)

                    if att_map:
                        sh_map = parse_sidecar_shas(ex.meta.get("sidecar_shas") if ex else [])
                        card_p_set = {(self.scope_root / trel).resolve(), *((self.scope_root / cr_o.rel_path).resolve() for cr_o in staged.values())}
                        existing_sc_owners = self._existing_sidecar_owners(staged, exclude_cid=cid)
                        for sname, sraw in att_map.items():
                            if sname not in slot_cfgs:
                                raise KernelError("E_UNKNOWN_SIDECAR_SLOT", f"对象 '{ot}' 未在 schema/meta.yaml 声明伴生槽位 '{sname}'", blame_ids=[cid])
                            scfg = slot_cfgs[sname]
                            akind = str(scfg.get("kind") or "file").strip()
                            fmt = str(scfg.get("format") or "raw").strip()
                            san = str(scfg.get("sanitize") or "none").strip()
                            alw_exts = {str(e).strip().lower() for e in (scfg.get("allowed_exts") or ()) if str(e).strip()}
                            s_sub = _sub(sraw).strip()
                            cand_s = Path(s_sub) if Path(s_sub).is_absolute() else (self.scope_root / s_sub.lstrip("/"))
                            src_p = assert_within_fence(self.scope_root, cand_s, allow_missing_leaf=False)
                            src_rel = src_p.relative_to(self.scope_root).as_posix()
                            if not self.is_allowed_staging_source(src_rel) or self.is_protected_read_relpath(src_rel, staged):
                                raise KernelError("E_INVALID_ATTACH_SOURCE",
                                    f"--attach 源路径仅允许位于 {self.system_dir_name}/tmp/ 或已声明的 staging/unmanaged 区域，拒绝读取 '{src_rel}'", blame_ids=[cid])
                            name_fld = str(scfg.get("name_field") or "").strip()
                            if akind == "file":
                                if not src_p.is_file():
                                    raise KernelError("E_SIDECAR_SOURCE_MISSING", f"待挂载伴生制品不存在或非普通文件：{s_sub}", blame_ids=[cid])
                                if name_fld and name_fld in leg and not str(meta.get(name_fld) or "").strip():
                                    meta[name_fld] = src_p.name
                            else:
                                if not src_p.is_dir():
                                    raise KernelError("E_SIDECAR_SOURCE_MISSING", f"待挂载目录伴生槽位 '{sname}' 源路径不存在或非目录：{s_sub}", blame_ids=[cid])
                            rel_dst, dst_p = self._expand_slot(sp, scfg, cid, meta, card_rel=trel, slug=sanitize_title_slug(ttl), strict=True)
                            assert dst_p is not None
                            prot_sys = (
                                f"{self.system_dir_name}/logs/",
                                f"{self.system_dir_name}/history/",
                                f"{self.system_dir_name}/tmp/",
                                f"{self.system_dir_name}/state/reviews/",
                                *([f"{self.system_dir_name}/{self.decision_archive['subdir']}/"] if self.decision_archive else ()),
                            )
                            dst_zone_k, dst_zone_v = self._match_zone(rel_dst, {"staging", "projection"})
                            if (
                                dst_p.resolve() in card_p_set
                                or "/" not in rel_dst
                                or rel_dst in self.allowed_root_files
                                or dst_zone_v is not None
                                or rel_dst.startswith(prot_sys)
                                or rel_dst == f"{self.system_dir_name}/scope.json"
                                or rel_dst in {f"{self.system_dir_name}/state/{fn}" for fn in _RESERVED_STATE_FILES}
                            ):
                                raise KernelError("E_INVALID_SIDECAR_PATH", f"伴生槽位 '{sname}' 目标路径 '{rel_dst}' 禁止覆盖正式卡片或受保护区域", blame_ids=[cid])
                            dst_cf = rel_dst.casefold()
                            if dst_cf in staged_sidecar_owner:
                                prev_cid, prev_slot = staged_sidecar_owner[dst_cf]
                                raise KernelError("E_PATH_CONFLICT", f"卡片 {cid} 伴生槽位 '{sname}' 目标路径 '{rel_dst}' 与同批 {prev_cid}.{prev_slot} 冲突", blame_ids=[prev_cid, cid])
                            if dst_cf in existing_sc_owners:
                                owner_cid = existing_sc_owners[dst_cf]
                                raise KernelError("E_PATH_CONFLICT", f"卡片 {cid} 伴生槽位 '{sname}' 目标路径 '{rel_dst}' 与已有卡片 {owner_cid} 伴生制品冲突", blame_ids=[owner_cid, cid])
                            if akind == "file":
                                fext = src_p.suffix.lower()
                                if alw_exts and fext not in alw_exts:
                                    raise KernelError("E_INVALID_SIDECAR_EXT", f"伴生槽位 '{sname}' 拒绝扩展名 '{fext}'（允许：{sorted(alw_exts)}）", blame_ids=[cid])
                                cap_b = int(scfg.get("max_bytes") or (50 * 1024 * 1024 if fmt == "raw" else 10 * 1024 * 1024))
                                if src_p.stat().st_size > cap_b:
                                    raise KernelError("E_SIDECAR_TOO_LARGE", f"伴生槽位 '{sname}' 文件超过上限（{src_p.stat().st_size} > {cap_b} 字节）", blame_ids=[cid])
                                raw_b = src_p.read_bytes()
                                if len(raw_b) > cap_b:
                                    raise KernelError("E_SIDECAR_TOO_LARGE", f"伴生槽位 '{sname}' 文件超过上限（{len(raw_b)} > {cap_b} 字节）", blame_ids=[cid])
                                if fext == ".svg" and san != "media": self._validate_asset_bytes(fext, raw_b, src_p.name, cid)
                                if san == "media":
                                    if fext not in MEDIA_EXTS:
                                        raise KernelError("E_ASSET_FORBIDDEN_EXT", f"伴生槽位 '{sname}' 媒体扩展名 '{fext}' 非法", blame_ids=[cid], halt=True)
                                    self._validate_asset_bytes(fext, raw_b, src_p.name, cid)
                                elif fmt in ("text", "json", "markdown") or san == "utf8":
                                    try:
                                        txt_s = raw_b.decode("utf-8-sig")
                                    except UnicodeDecodeError as exc:
                                        raise KernelError("E_INVALID_SIDECAR_FORMAT", f"伴生槽位 '{sname}' 须为合法 UTF-8 文本", blame_ids=[cid]) from exc
                                    if "\x00" in txt_s:
                                        raise KernelError("E_INVALID_SIDECAR_FORMAT", f"伴生槽位 '{sname}' 文本禁止包含 NUL 空字节", blame_ids=[cid])
                                    if fmt == "json":
                                        try:
                                            json.loads(txt_s, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
                                        except (json.JSONDecodeError, ValueError) as exc:
                                            raise KernelError("E_INVALID_SIDECAR_JSON", f"伴生槽位 '{sname}' JSON 解析失败：{exc}", blame_ids=[cid]) from exc
                                sha16 = sha256_16(raw_b)
                                staged_sidecars[rel_dst] = raw_b
                                if si_cfg and sname == subitem_slot:
                                    staged_subitem_hashes[cid] = extract_subitem_hashes(
                                        raw_b,
                                        cid,
                                        items_key=str(si_cfg.get("items_key") or "items"),
                                        id_key=str(si_cfg.get("id_key") or "id"),
                                        sha_key=str(si_cfg.get("sha_key") or "sha16"),
                                        text_key=str(si_cfg.get("text_key") if si_cfg.get("text_key") is not None else "text"),
                                    )
                            else:
                                cap_tot = int(scfg.get("max_bytes") or (50 * 1024 * 1024))
                                cap_one = int(scfg.get("max_file_bytes") or (MAX_ASSET_BYTES if san == "media" else 10 * 1024 * 1024))
                                dfiles: Dict[str, bytes] = {}
                                tot_b = 0
                                for fp in sorted(src_p.rglob("*")):
                                    r_sub = fp.relative_to(src_p)
                                    if any(pt.startswith(".") for pt in r_sub.parts): continue
                                    if is_link_or_junction(fp):
                                        raise KernelError("E_SYMLINK_REFUSED", f"伴生目录 '{sname}' 禁止符号链接：{r_sub.as_posix()}", halt=True, blame_ids=[cid])
                                    if not fp.is_file(): continue
                                    sub_rel = _validate_rel_subpath(r_sub.as_posix(), f"attachments.{sname}")
                                    fext = fp.suffix.lower()
                                    if alw_exts and fext not in alw_exts:
                                        raise KernelError("E_INVALID_SIDECAR_EXT", f"伴生目录 '{sname}' 文件 '{sub_rel}' 拒绝扩展名 '{fext}'（允许：{sorted(alw_exts)}）", blame_ids=[cid])
                                    fb = fp.read_bytes()
                                    if len(fb) > cap_one:
                                        raise KernelError("E_SIDECAR_TOO_LARGE", f"伴生目录 '{sname}' 文件 '{sub_rel}' 超过单文件上限（{len(fb)} > {cap_one} 字节）", blame_ids=[cid])
                                    tot_b += len(fb)
                                    if tot_b > cap_tot:
                                        raise KernelError("E_SIDECAR_TOO_LARGE", f"伴生目录 '{sname}' 总大小超过上限（{tot_b} > {cap_tot} 字节）", blame_ids=[cid])
                                    if fext == ".svg" and san != "media": self._validate_asset_bytes(fext, fb, sub_rel, cid)
                                    if san == "media":
                                        if fext not in MEDIA_EXTS:
                                            raise KernelError("E_ASSET_FORBIDDEN_EXT", f"伴生目录 '{sname}' 媒体扩展名 '{fext}' 非法：{sub_rel}", blame_ids=[cid], halt=True)
                                        self._validate_asset_bytes(fext, fb, sub_rel, cid)
                                    elif san == "utf8" or fext in (".json", ".md", ".txt"):
                                        try:
                                            ts_f = fb.decode("utf-8-sig")
                                        except UnicodeDecodeError as exc:
                                            raise KernelError("E_INVALID_SIDECAR_FORMAT", f"伴生目录 '{sname}' 文本 '{sub_rel}' 非合法 UTF-8", blame_ids=[cid]) from exc
                                        if "\x00" in ts_f:
                                            raise KernelError("E_INVALID_SIDECAR_FORMAT", f"伴生目录 '{sname}' 文本 '{sub_rel}' 禁止含 NUL 空字节", blame_ids=[cid])
                                        if fext == ".json":
                                            try:
                                                json.loads(ts_f, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
                                            except (json.JSONDecodeError, ValueError) as exc:
                                                raise KernelError("E_INVALID_SIDECAR_JSON", f"伴生目录 '{sname}' JSON '{sub_rel}' 解析失败：{exc}", blame_ids=[cid]) from exc
                                    dfiles[sub_rel] = fb
                                sha16 = _dir_tree_sha16(dfiles)
                                staged_dir_attachments[rel_dst] = dfiles
                                if si_cfg and sname == subitem_slot:
                                    idx_f = str(si_cfg.get("index_file") or scfg.get("json_index_file") or "index.json").strip()
                                    if idx_f in dfiles:
                                        staged_subitem_hashes[cid] = extract_subitem_hashes(
                                            dfiles[idx_f],
                                            cid,
                                            items_key=str(si_cfg.get("items_key") or "items"),
                                            id_key=str(si_cfg.get("id_key") or "id"),
                                            sha_key=str(si_cfg.get("sha_key") or "sha16"),
                                            text_key=str(si_cfg.get("text_key") if si_cfg.get("text_key") is not None else "text"),
                                        )
                            sh_map[sname] = sha16
                            staged_sidecar_owner[dst_cf] = (cid, sname)
                            sf_k = str(scfg.get("sha_field") or "").strip()
                            if sf_k:
                                req_sha = str(skv.get(sf_k) or "").strip().lower()
                                if req_sha and req_sha != sha16:
                                    raise KernelError("E_ATTACHMENT_SHA_MISMATCH", f"卡片 {cid} 传入 {sf_k}（{req_sha}）与伴生槽位 {sname} 实测哈希（{sha16}）不一致", blame_ids=[cid])
                                meta[sf_k] = sha16
                            pf_k = str(scfg.get("path_field") or "").strip()
                            if pf_k and pf_k in leg:
                                meta[pf_k] = rel_dst
                            for sf_dk, sf_dv in (scfg.get("set_fields") or {}).items():
                                if str(sf_dk) in leg and str(sf_dk) not in skv and not str(meta.get(str(sf_dk)) or "").strip():
                                    meta[str(sf_dk)] = sf_dv
                            if akind == "file" and not bool(op.get("keep_draft")):
                                _, src_z = self._match_zone(src_rel, {"staging", "unmanaged"})
                                if src_z is not None:
                                    zon_i = str(src_z.get("on_ingest") or ("move" if src_z.get("kind") == "unmanaged" else "keep")).strip()
                                    if zon_i == "move" or (bool(scfg.get("consume_source")) and zon_i != "keep"):
                                        consumed_drafts.append(src_p)
                        meta["sidecar_shas"] = [f"{k}={sh_map[k]}" for k in sorted(sh_map)]
                    elif ex is not None and "sidecar_shas" in ex.meta:
                        meta["sidecar_shas"] = list(ex.meta["sidecar_shas"])

                    cur_sh = parse_sidecar_shas(meta.get("sidecar_shas"))
                    for sname_chk, scfg_chk in slot_cfgs.items():
                        sf_chk = str(scfg_chk.get("sha_field") or "").strip()
                        if sf_chk and sname_chk in cur_sh and str(meta.get(sf_chk) or "").strip():
                            if str(meta[sf_chk]).strip().lower() != cur_sh[sname_chk]:
                                raise KernelError("E_ATTACHMENT_SHA_MISMATCH", f"卡片 {cid} 的 {sf_chk} 与已归档伴生槽位 {sname_chk} 实测哈希（{cur_sh[sname_chk]}）不一致", blame_ids=[cid])

                    lsha = meta["body_sha256"] = sha256_16(cb)
                    body_changed = (ex is None) or (lsha != ex.body_sha256)
                    bare_touch = (
                        (ex is not None)
                        and (not skv)
                        and (not pm)
                        and (op.get("body") is None)
                        and (not op.get("append_body"))
                        and (not op.get("replace_section"))
                        and (op.get("replace_span") is None)
                        and (not op.get("ingest_from"))
                        and (op.get("resolve_question") is None)
                        and (not op.get("assets"))
                        and (not att_map)
                    )
                    if not (ex is not None and ex.meta.get("frozen_by_package")) and (
                        ex is None
                        or bool(op.get("touch_fresh"))
                        or bare_touch
                        or body_changed
                        or any(fk_u in skv or fk_u in pm for fk_u in ("upstream_ids", "constraint_ids", *([cfield] if cfield else ())))
                    ):
                        refresh_snaps.add(cid)

                    srec = self._make_card_record(cid, ot, str(meta["status"]), ttl, meta, cb, ft, trel, lsha, lsha,
                        staged_files=staged_sidecars, fallback_rel=(ex.rel_path if ex else ""), staged_dirs=staged_dir_attachments)
                    trs = sp.get("transitions") or {}
                    tgs = sp.get("transition_guards") or {}
                    if ex is None and not admin_override and srec.status != sts[0]:
                        forb_init = _BASE_FORBIDDEN_INIT_STS | {str(x) for x in (sp.get("forbidden_initial_statuses") or ())}
                        if srec.status in forb_init:
                            raise KernelError("E_ILLEGAL_INITIAL_STATUS", f"新建卡片 {cid} 禁止直接设为已签批或终态 '{srec.status}'", blame_ids=[cid])
                        if trs:
                            alw_i = [str(x) for x in (trs.get(sts[0]) or [])]
                            if srec.status not in alw_i:
                                raise KernelError("E_ILLEGAL_INITIAL_STATUS", f"新建卡片 {cid} 初始状态 '{srec.status}' 非法（须从 '{sts[0]}' 演进）", blame_ids=[cid])
                        if trs or tgs or self.star_prog.functions:
                            init_old = AttrDict({**srec.to_eval_proxy(), "status": sts[0]})
                            self._run_transition_guards(ot, init_old, srec.to_eval_proxy(), cid, actor,
                                (f"{sts[0]}->{srec.status}", f"{sts[0]}->*", f"*->{srec.status}", "*->*"), tgs, tg_hooks)
                    elif ex is not None:
                        if trs and ex.status != srec.status:
                            alw_n = [str(x) for x in (trs.get(ex.status) or [])]
                            if srec.status not in alw_n:
                                raise KernelError("E_ILLEGAL_TRANSITION", f"卡片 {cid} 非法状态跃迁 '{ex.status} -> {srec.status}'（允许：{alw_n}）", blame_ids=[cid])
                        if tgs or (self.star_prog.functions and ex.status != srec.status):
                            gks = (
                                (f"{ex.status}->{srec.status}", "*->*")
                                if ex.status == srec.status
                                else (f"{ex.status}->{srec.status}", f"{ex.status}->*", f"*->{srec.status}", "*->*")
                            )
                            self._run_transition_guards(ot, ex.to_eval_proxy(), srec.to_eval_proxy(), cid, actor, gks, tgs, tg_hooks)
                    staged[cid] = srec
                    sids.append(cid)

                # Case-insensitive path collision detection across all staged cards (protects custom filename_template).
                path_owners: Dict[str, str] = {}
                for c_id, c_rec in staged.items():
                    key_cf = c_rec.rel_path.casefold()
                    prev_owner = path_owners.get(key_cf)
                    if prev_owner is not None and prev_owner != c_id:
                        raise KernelError("E_PATH_CONFLICT", f"卡片 {c_id} 目标路径 '{c_rec.rel_path}' 与已有卡片 {prev_owner} 冲突（不区分大小写）", blame_ids=[prev_owner, c_id])
                    path_owners[key_cf] = c_id
                for sc_rel, (sc_cid, sc_slot) in staged_sidecar_owner.items():
                    if sc_rel in path_owners:
                        raise KernelError("E_PATH_CONFLICT", f"卡片 {sc_cid} 伴生槽位 '{sc_slot}' 目标路径与正式卡片 {path_owners[sc_rel]} 冲突",
                            blame_ids=[path_owners[sc_rel], sc_cid])

                pre_aux_md = self._validate_and_snapshot(staged, sids, actor, refresh_snaps=refresh_snaps, staged_subitem_hashes=staged_subitem_hashes,
                    staged_dir_attachments=staged_dir_attachments, old_cards=cards, admin_override=admin_override)
                if tg_hooks:
                    from .gates import GateEngine

                    ge_t = GateEngine(self.domain_root, self)
                    seen_hk: Dict[str, Dict[str, Any]] = {}
                    for h_cid, h_rel, h_msg in tg_hooks:
                        if h_rel not in seen_hk:
                            seen_hk[h_rel] = ge_t._run_ro_hook(h_rel, 30, None, staged_overrides=(cards, staged, sids),
                                staged_files=staged_sidecars, staged_dirs=staged_dir_attachments)
                        hr = seen_hk[h_rel]
                        if hr.get("passed") is not True:
                            raise KernelError("E_TRANSITION_GUARD_FAILED", str((hr.get("failures") or [h_msg])[0]), blame_ids=list(hr.get("blame_ids") or [h_cid]))
                # Consume --once admin grant ONLY after all validation & transition hooks succeeded!
                if need_admin_commit and not admin_override and admin_check is not None:
                    self._invoke_admin_check(admin_check, consume_once=True)
            except BaseException as exc:
                if isinstance(exc, KernelError):
                    raise _tag_err(exc, int(cur_op.get("_bidx", 0)), str(cur_op.get("_blbl", ""))) from exc
                raise

            # Phase 3: Atomic commit with full rollback support (using atomic_write_bytes on rollback).
            undo: Dict[Path, Optional[bytes]] = {}
            written_ps: Set[Path] = set()

            def _snap_p(p: Path) -> Path:
                if p not in undo:
                    undo[p] = p.read_bytes() if p.is_file() else None
                return p

            case_renames: List[Tuple[Path, Path]] = []
            try:
                for ap_dst, abytes in staged_assets.items():
                    dst_a = _snap_p(assert_within_fence(self.scope_root / self.system_dir_name / "assets", ap_dst))
                    if not dst_a.exists():
                        atomic_write_bytes(dst_a, abytes, mode=0o644)
                    else:
                        os.chmod(dst_a, 0o644)
                    written_ps.add(dst_a.resolve())
                for dp, dmd in decs_out:
                    dec_fence = self.scope_root / self.system_dir_name / (self.decision_archive["subdir"] if self.decision_archive else "")
                    dst_d = _snap_p(assert_within_fence(dec_fence, dp))
                    atomic_write_text(dst_d, dmd)
                    written_ps.add(dst_d.resolve())
                for srel, sbytes in staged_sidecars.items():
                    dst_s = _snap_p(assert_within_fence(self.scope_root, self.scope_root / srel))
                    atomic_write_bytes(dst_s, sbytes)
                    written_ps.add(dst_s.resolve())
                for drel, dfiles in staged_dir_attachments.items():
                    dst_dir = assert_within_fence(self.scope_root, self.scope_root / drel)
                    dst_dir.mkdir(parents=True, exist_ok=True)
                    keep_rels = set(dfiles.keys())
                    for old_f in sorted(dst_dir.rglob("*")):
                        if old_f.is_file() and not is_link_or_junction(old_f):
                            old_sub = old_f.relative_to(dst_dir).as_posix()
                            if old_sub not in keep_rels:
                                _snap_p(old_f)
                                old_f.unlink()
                    for sub_rel, fb in sorted(dfiles.items()):
                        dst_f = _snap_p(assert_within_fence(dst_dir, dst_dir / sub_rel))
                        atomic_write_bytes(dst_f, fb, mode=0o644)
                        written_ps.add(dst_f.resolve())
                for cid in sids:
                    c = staged[cid]
                    sp = self.objects[c.object_type]
                    ro = self._field_order(c.object_type)
                    if c.status not in COLD_STATUSES:
                        self._ensure_card_init_subdirs(sp, c.rel_path)
                    tp_raw = assert_within_fence(self._card_fence(sp, c.rel_path), self.scope_root / c.rel_path)
                    oc = cards.get(cid)
                    old_pdir_c = self._pkg_card_dir(sp, cid, oc.rel_path) if oc is not None else None
                    new_pdir_c = self._pkg_card_dir(sp, cid, c.rel_path)
                    if (
                        oc is not None
                        and old_pdir_c is not None
                        and new_pdir_c is not None
                        and old_pdir_c.is_dir()
                        and old_pdir_c.resolve() != new_pdir_c.resolve()
                    ):
                        old_card_p = (self.scope_root / oc.rel_path).resolve()
                        for comp_f in sorted(old_pdir_c.rglob("*")):
                            if not comp_f.is_file() or is_link_or_junction(comp_f) or comp_f.resolve() == old_card_p:
                                continue
                            rel_comp = comp_f.relative_to(old_pdir_c).as_posix()
                            dst_comp = assert_within_fence(new_pdir_c, new_pdir_c / rel_comp)
                            if dst_comp.resolve() not in written_ps:
                                raw_comp = comp_f.read_bytes()
                                _snap_p(dst_comp)
                                atomic_write_bytes(dst_comp, raw_comp)
                                written_ps.add(dst_comp.resolve())
                            _snap_p(comp_f)
                            comp_f.unlink()
                    op_old_raw = ((self.scope_root / oc.rel_path) if (oc and oc.rel_path != c.rel_path and (self.scope_root / oc.rel_path).is_file()) else None)
                    if op_old_raw is not None:
                        op_old = _snap_p(op_old_raw)
                        if _safe_samefile(op_old, tp_raw):
                            tp = tp_raw
                            case_renames.append((op_old, tp))
                        else:
                            tp = _snap_p(tp_raw)
                    else:
                        op_old = None
                        tp = _snap_p(tp_raw)
                    serialized = serialize_card_markdown(c.meta, c.body, auto_footer=c.auto_footer, extra_field_order=ro)
                    keep_bkts = self._declared_bucket_names(sp)
                    _atomic_write_card_with_case_rename(op_old, tp, serialized,
                        cleanup_stop_root=self._card_fence(sp, oc.rel_path) if oc is not None else None, keep_dir_names=keep_bkts)
                    if (
                        oc is not None
                        and old_pdir_c is not None
                        and old_pdir_c.is_dir()
                        and (new_pdir_c is None or old_pdir_c.resolve() != new_pdir_c.resolve())
                    ):
                        _cleanup_empty_tree(old_pdir_c, self._card_fence(sp, oc.rel_path), keep_bkts)
                    written_ps.add(tp.resolve())
                for cdp in dict.fromkeys(consumed_drafts):
                    if cdp.is_file() and cdp.resolve() not in written_ps:
                        _snap_p(cdp)
                        cdp.unlink()
            except BaseException as exc:
                rb_failed: List[str] = []

                def _rb_rel(p_obj: Path) -> str:
                    try:
                        return p_obj.resolve().relative_to(self.scope_root.resolve()).as_posix()
                    except (OSError, ValueError):
                        return p_obj.name

                for old_p, new_p in reversed(case_renames):
                    try:
                        if new_p.is_file() and _safe_samefile(old_p, new_p):
                            tmp_rb = new_p.parent / f".gw-case-rb-{os.urandom(4).hex()}.tmp"
                            os.replace(new_p, tmp_rb)
                            os.replace(tmp_rb, old_p)
                    except OSError as rb_exc:
                        rb_failed.append(f"{_rb_rel(old_p)}({type(rb_exc).__name__})")
                for up, ob in reversed(list(undo.items())):
                    try:
                        if ob is None:
                            if up.is_file():
                                up.unlink()
                        else:
                            atomic_write_bytes(up, ob)
                    except OSError as rb_exc:
                        rb_failed.append(f"{_rb_rel(up)}({type(rb_exc).__name__})")
                if rb_failed:
                    failed_s = ", ".join(rb_failed[:8])
                    raise KernelError("E_BATCH_IO_ROLLBACK_INCOMPLETE", f"批量写盘异常（{type(exc).__name__}），且事务回滚存在未恢复文件（{failed_s}），请先核查数据卷一致性", halt=True) from exc
                if isinstance(exc, OSError):
                    raise KernelError("E_BATCH_IO_ROLLED_BACK", f"批量写盘异常，已事务回滚全部文件：{exc}", halt=True) from exc
                raise

            aout = list(dict.fromkeys([*rids, *sids]))
            self._project_views("put", {"saved_ids": aout, "actor": actor}, staged, aux_md=(pre_aux_md if not staged_dir_attachments and not consumed_drafts else None))
            return {"saved_ids": aout, "reused_ids": list(dict.fromkeys(rids)), "alias_map": amap, "cards": staged, "reuse_ignored": rign}

    def aux_markdown_stems(self, active_cards: Optional[Mapping[str, CardRecord]] = None) -> Dict[str, Path]:
        if not self.scope_root.is_dir(): return {}
        skp = (f"{self.system_dir_name}/tmp/", f"{self.system_dir_name}/logs/",
            f"{self.system_dir_name}/history/", f"{self.system_dir_name}/state/")
        aux_sk = _AUX_SKIP_DIRS | BASE_SCAN_SKIP_DIRS | ({self.cold_dir_name} if self.cold_dir_name else set())
        cold_ids: Set[str] = set()
        cold_pkg_prefixes: Tuple[str, ...] = ()
        if active_cards is not None:
            cold_ids = {cid for cid, cr in active_cards.items() if cr.status in COLD_STATUSES}
            cold_pkg_prefixes = tuple(
                f"{PurePosixPath(cr.rel_path).parent.as_posix()}/"
                for cr in active_cards.values()
                if cr.status in COLD_STATUSES
                and self._pkg_card_dir(self.objects.get(cr.object_type) or {}, cr.id, cr.rel_path) is not None
            )
        out: Dict[str, Path] = {}
        for mp in sorted(self.scope_root.rglob("*.md")):
            rrel = mp.relative_to(self.scope_root)
            rpos = rrel.as_posix()
            if (
                rpos.startswith(skp)
                or (cold_pkg_prefixes and rpos.startswith(cold_pkg_prefixes))
                or any(p.startswith(".") or p in aux_sk for p in rrel.parts)
                or self._match_zone(rpos, {"staging", "unmanaged", "output", "projection", "external_mount"})[1] is not None
            ):
                continue
            if cold_ids:
                pm_aux = CARD_STEM_PREFIX_RE.match(mp.stem)
                if pm_aux and pm_aux.group(1) in cold_ids: continue
            out[mp.stem] = mp
        return out

    def _card_subitem_hashes(self, uc: CardRecord, cache: Optional[Dict[str, Dict[str, str]]] = None) -> Dict[str, str]:
        if cache is not None and uc.id in cache: return cache[uc.id]
        res: Dict[str, str] = {}
        sp = self.objects.get(uc.object_type) or {}
        si = sp.get("subitem_index")
        if isinstance(si, Mapping) and si.get("slot") and self.scope_root.is_dir():
            scfg = (sp.get("attachments") or {}).get(str(si["slot"]))
            if isinstance(scfg, Mapping) and scfg.get("path"):
                _, sfp = self._expand_slot(sp, scfg, uc.id, uc.meta, card_rel=uc.rel_path, status=uc.status)
                tfp: Optional[Path] = None
                if sfp is not None:
                    if str(scfg.get("kind") or "file").strip() == "dir":
                        idx_f = str(si.get("index_file") or scfg.get("json_index_file") or "index.json").strip()
                        tfp = sfp / idx_f if idx_f else None
                    else:
                        tfp = sfp
                if tfp is not None and tfp.is_file() and not is_link_or_junction(tfp):
                    res = extract_subitem_hashes(
                        tfp.read_bytes(),
                        uc.id,
                        items_key=str(si.get("items_key") or "items"),
                        id_key=str(si.get("id_key") or "id"),
                        sha_key=str(si.get("sha_key") or "sha16"),
                        text_key=str(si.get("text_key") if si.get("text_key") is not None else "text"),
                    )
        if cache is not None:
            cache[uc.id] = res
        return res

    def verify_card_hygiene(
        self,
        c: CardRecord,
        all_cards: Mapping[str, CardRecord],
        tmap: Mapping[str, str],
        aux_md: Mapping[str, Path],
        *,
        purged_ids: Optional[Set[str]] = None,
        slice_cache: Optional[Dict[str, Dict[str, str]]] = None,
        staged_aux_stems: Optional[Set[str]] = None,
    ) -> None:
        if any(":" in str(t) or str(t).strip().startswith("#") or re.search(r"\s", str(t)) for t in (c.meta.get("tags") or [])):
            raise KernelError("E_INVALID_OBSIDIAN_TAG", f"卡片 {c.id} YAML tags 含非法字符（禁止 ':'、'#' 或空格，会导致 Obsidian 删除线）", blame_ids=[c.id])
        expand_and_audit_markdown(c.body, cid=c.id, title=c.title, expand=False)
        pids = purged_ids if purged_ids is not None else set(self.load_purged_receipts())
        aux_pdirs = tuple(f"{str(v).strip('/')}/" for k,
            v in (((self.cfg.get("layout") or {}).get("partitions") or {}).items()) if k not in self.objects and str(v).strip("/"))
        pw_prefs = tuple(
            dict.fromkeys([*(str(x) for x in ((self.objects.get(c.object_type) or {}).get("path_wikilink_prefixes") or []) if str(x)), *aux_pdirs])
        )
        for wl in c.wikilinks:
            if pw_prefs and wl.target_token.startswith(pw_prefs):
                if ".." in PurePosixPath(wl.target_token).parts or "\\" in wl.target_token:
                    raise KernelError("E_BOUNDARY_ESCAPE", f"卡片 {c.id} 双链 [[{wl.raw}]] 禁止路径穿越", blame_ids=[c.id], halt=True)
                p_md = assert_within_fence(self.scope_root, self.scope_root / f"{wl.target_token}.md")
                p_raw = assert_within_fence(self.scope_root, self.scope_root / wl.target_token)
                if p_md.is_file() or p_raw.is_file(): continue
            if "/" in wl.target_token or wl.target_token.lower().endswith(".md"):
                raise KernelError("E_BROKEN_WIKILINK",
                    f"卡片 {c.id} 双链 [[{wl.raw}]] 禁止带目录路径或 .md 后缀，请直接写最短文件名 [[{PurePosixPath(wl.target_token).stem}]]", blame_ids=[c.id])
            tid = tmap.get(wl.target_token)
            if not tid and wl.target_token in aux_md:
                if wl.anchor.startswith("^") and wl.anchor not in aux_md[wl.target_token].read_text("utf-8", errors="ignore"):
                    raise KernelError("E_BROKEN_WIKILINK_ANCHOR", f"双链块锚点 '#{wl.anchor}' 不存在", blame_ids=[c.id])
                continue
            if not tid and staged_aux_stems and wl.target_token in staged_aux_stems: continue
            wm = CARD_STEM_PREFIX_RE.match(wl.target_token)
            if not tid and (wl.target_token in pids or (wm and wm.group(1) in pids)): continue
            if (
                not tid
                and wm
                and wm.group(1) in all_cards
                and c.status not in COLD_STATUSES
                and all_cards[wm.group(1)].status in COLD_STATUSES
                and re.fullmatch(rf"{re.escape(wm.group(1))}-(?:TOC|[A-Z][A-Za-z0-9_]*\d{{2,}})", wl.target_token)
            ):
                raise KernelError("E_BROKEN_WIKILINK", f"卡片 {c.id} 双链 [[{wl.raw}]] 引用了已下线卡片的切片文件", blame_ids=[c.id])
            tid = tid or (wm.group(1) if (wm and wm.group(1) in all_cards) else None)
            if not tid or tid not in all_cards:
                raise KernelError("E_BROKEN_WIKILINK", f"卡片 {c.id} 双链 [[{wl.raw}]] 目标不存在", blame_ids=[c.id])
            if wl.anchor and wl.anchor not in all_cards[tid].anchor_hashes and wl.anchor not in self._card_subitem_hashes(all_cards[tid], slice_cache):
                raise KernelError("E_BROKEN_WIKILINK_ANCHOR", f"双链子锚点 '#{wl.anchor}' 不存在", blame_ids=[c.id])

    def _validate_and_snapshot(
        self,
        all_cards: Dict[str, CardRecord],
        touched: List[str],
        actor: str,
        *,
        refresh_snaps: Optional[Set[str]] = None,
        staged_subitem_hashes: Optional[Mapping[str, Mapping[str, str]]] = None,
        staged_dir_attachments: Optional[Mapping[str, Mapping[str, bytes]]] = None,
        old_cards: Optional[Mapping[str, CardRecord]] = None,
        admin_override: bool = False,
    ) -> Dict[str, Path]:
        uown: Dict[str, str] = {}
        tmap: Dict[str, str] = {}
        aux_md = self.aux_markdown_stems(all_cards)
        staged_aux_stems: Set[str] = {
            PurePosixPath(sub_r).stem
            for dfiles in (staged_dir_attachments or {}).values()
            for sub_r in dfiles
            if sub_r.lower().endswith(".md")
        }
        slice_cache: Dict[str, Dict[str, str]] = {str(k): dict(v) for k, v in (staged_subitem_hashes or {}).items()}
        pmap = self.load_purged_receipts()
        pids = set(pmap)

        for c in all_cards.values():
            tmap[c.id] = c.id
        for c in all_cards.values():
            tmap.setdefault(PurePosixPath(c.rel_path).stem, c.id)
            if c.meta.get("uid"):
                tmap.setdefault(str(c.meta["uid"]), c.id)
        for c in all_cards.values():
            for al in c.meta.get("aliases") or []:
                tmap.setdefault(str(al), c.id)
            if (self.objects.get(c.object_type) or {}).get("unique_anchors") and c.status not in COLD_STATUSES:
                for anc in c.meta.get("anchors") or []:
                    a_s = str(anc).split("|", 1)[0].strip().lstrip("#")
                    if a_s and uown.get(a_s) and uown[a_s] != c.id:
                        raise KernelError("E_DUPLICATE_ANCHOR", f"全局唯一锚点 '{a_s}' 冲突", blame_ids=[uown[a_s], c.id])
                    if a_s:
                        uown[a_s] = c.id

        id_st = {cr.id: PurePosixPath(cr.rel_path).stem for cr in all_cards.values()}
        for cid in touched:
            c = all_cards[cid]
            sp = self.objects[c.object_type]
            if not sp.get("immutable_body"):
                wls = [w for w in c.wikilinks if w.target_token in id_st and id_st[w.target_token] != w.target_token]
                if wls:
                    def _hwl(ln: str, in_t: bool) -> str:
                        sep = "\\|" if in_t else "|"
                        for w in wls:
                            anc = f"#{w.anchor}" if w.anchor else ""
                            al = f"{sep}{w.alias}" if w.alias else f"{sep}{w.target_token}{anc}"
                            ln = ln.replace(f"[[{w.raw}]]", f"[[{id_st[w.target_token]}{anc}{al}]]")
                        return ln

                    nb = _map_non_fenced_lines(c.body, _hwl)
                    if nb != c.body:
                        c.body = nb
                        c.body_sha256 = c.meta["body_sha256"] = sha256_16(nb)
                        c.anchor_hashes = compute_anchor_hashes(nb, c.meta)
                        c.tables = extract_tables(nb)
                        c.wikilinks = extract_wikilinks(nb)

        for cid in touched:
            c = all_cards[cid]
            sp = self.objects[c.object_type]
            if c.status not in [str(s) for s in (sp.get("statuses") or ["active"])]:
                raise KernelError("E_INVALID_STATUS", f"卡片 {cid} 状态 '{c.status}' 非法", blame_ids=[cid])
            tdecl = {str(k): str(v).strip() for k, v in (sp.get("types") or {}).items()}
            alw_emp = {str(x) for x in (sp.get("allow_empty") or [])}
            req_list = list(dict.fromkeys(str(x) for x in [*(sp.get("required") or []), *(sp.get("required_fields") or [])]))
            for mk_chk, mv_chk in c.meta.items():
                if isinstance(mv_chk, dict):
                    ec = "E_MISSING_FIELD" if (not mv_chk and mk_chk in req_list) else "E_FIELD_TYPE"
                    raise KernelError(ec, f"卡片 {cid} 字段 '{mk_chk}' 不支持字典映射结构", blame_ids=[cid])
            for rf in req_list:
                if rf not in c.meta or c.meta[rf] is None:
                    raise KernelError("E_MISSING_FIELD", f"卡片 {cid} 缺少必填字段 '{rf}'", blame_ids=[cid])
                rv = c.meta[rf]
                if isinstance(rv, str) and not rv.strip() and rf not in alw_emp:
                    raise KernelError("E_MISSING_FIELD", f"卡片 {cid} 必填字段 '{rf}' 不能为空或纯空白字符串", blame_ids=[cid])
                if isinstance(rv, list) and len(rv) == 0 and rf not in alw_emp:
                    raise KernelError("E_MISSING_FIELD", f"卡片 {cid} 必填字段 '{rf}' 不能为空列表", blame_ids=[cid])

            for tk, tv in tdecl.items():
                if tk not in c.meta or c.meta[tk] is None: continue
                val = c.meta[tk]
                if tv == "str" and not isinstance(val, str):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{tk}' 须为字符串（str）", blame_ids=[cid])
                if tv == "int" and (not isinstance(val, int) or isinstance(val, bool)):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{tk}' 须为整数（int），禁止布尔或非整数类型混淆", blame_ids=[cid])
                if tv == "float" and (not isinstance(val, (int, float)) or isinstance(val, bool)):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{tk}' 须为数值（float），禁止布尔或非数值类型混淆", blame_ids=[cid])
                if tv == "bool" and not isinstance(val, bool):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{tk}' 须为布尔值（bool）", blame_ids=[cid])
                if tv == "list[str]" and (not isinstance(val, list) or any(not isinstance(x, str) or not x.strip() for x in val)):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{tk}' 须为非空字符串元素列表（list[str]）", blame_ids=[cid])
                if tv == "non_empty_list[str]" and (not isinstance(val, list) or not val or any(not isinstance(x, str) or not x.strip() for x in val)):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{tk}' 须为至少含 1 项的非空字符串列表（non_empty_list[str]）", blame_ids=[cid])

            for ef, avs in (sp.get("enums") or {}).items():
                if ef in c.meta and c.meta[ef] != "" and str(c.meta[ef]) not in [str(v) for v in avs]:
                    raise KernelError("E_INVALID_ENUM", f"字段 '{ef}' 枚举值非法", blame_ids=[cid])
            me = validate_mermaid_blocks(c.body, require_mermaid=bool(sp.get("require_mermaid")), allow_exempt=bool(sp.get("allow_mermaid_exempt")))
            if me: raise KernelError("E_MERMAID_INVALID", f"卡片 {cid} 图示校验未通过：{me[0]}", blame_ids=[cid])

            aups = {str(t) for t in (sp.get("upstream_types") or [])}
            snaps: List[str] = []
            seen_skeys: Set[str] = set()
            old_snaps = {s.rsplit("@", 1)[0].strip(): s for s in (str(x).strip() for x in (c.meta.get("upstream_snapshots") or [])) if "@" in s}
            do_ref = (refresh_snaps is None) or (cid in refresh_snaps)
            cfield = str(sp.get("citation_field") or "").strip()
            for lfk in _LIST_HINT_KEYS:
                if lfk in c.meta and c.meta[lfk] not in (None, "") and not isinstance(c.meta[lfk], list):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{lfk}' 须为字符串列表", blame_ids=[cid])

            for fn in dict.fromkeys(("upstream_ids", "constraint_ids", *([cfield] if cfield else ()))):
                if fn in c.meta and c.meta[fn] not in (None, "") and not isinstance(c.meta[fn], list):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{fn}' 须为字符串列表（如 [{fn} 列表]）", blame_ids=[cid])
                is_cite = bool(cfield and fn == cfield)
                raw_refs = c.meta.get(fn) or []
                norm_refs: List[str] = []
                for raw in raw_refs:
                    rs = str(raw).strip()
                    if not rs: continue
                    ut, ua, span_err = validate_citation_ref(rs)
                    if span_err:
                        raise KernelError("E_INVALID_CITATION_SPAN", f"卡片 {cid} 引文 '{rs}' 非法：{span_err}", blame_ids=[cid])
                    uid = tmap.get(ut)
                    if uid == cid:
                        raise KernelError("E_SELF_REFERENCE", f"卡片 {cid} 字段 '{fn}' 禁止自引用自身", blame_ids=[cid])
                    if not uid or uid not in all_cards:
                        pm_m = CARD_STEM_PREFIX_RE.match(ut)
                        pid = ut if ut in pmap else (pm_m.group(1) if (pm_m and pm_m.group(1) in pmap) else "")
                        if pid:
                            pot = str(pmap[pid].get("object_type") or "")
                            if fn == "upstream_ids" and aups and pot and pot not in aups:
                                raise KernelError("E_UPSTREAM_TYPE_FORBIDDEN", f"卡片 {cid} 禁止引用类型 {pot}", blame_ids=[cid])
                            skey_p = f"{pid}#{ua}" if ua else pid
                            if skey_p not in seen_skeys:
                                seen_skeys.add(skey_p)
                                snaps.append(old_snaps.get(skey_p) or f"{skey_p}@purged")
                            norm_refs.append(rs)
                            continue
                        pst_chk = _read_json_obj(self.scope_root / self.system_dir_name / "state/card-stems.json")
                        hd_chk = self._human_deleted_map()
                        pst_ids = set(pst_chk.keys()) | set(hd_chk.keys()) | {m.group(1) for v in pst_chk.values() if (m := CARD_STEM_PREFIX_RE.match(str(v)))}
                        if ut in pst_ids or (pm_m and pm_m.group(1) in pst_ids):
                            raise KernelError("E_BROKEN_CITATION" if is_cite else "E_BROKEN_UPSTREAM",
                                f"卡片 {cid} 引用了已被人类直接删除的上游 '{rs}'；严禁追查删档原因或从 Git/归档恢复重建，请直接清理或降级引用方卡片 {cid} 中的失效引用", blame_ids=[cid])
                        raise KernelError("E_BROKEN_CITATION" if is_cite else "E_BROKEN_UPSTREAM", f"卡片 {cid} 引用不存在上游 '{rs}'", blame_ids=[cid])
                    uc = all_cards[uid]
                    if fn == "upstream_ids" and aups and uc.object_type not in aups:
                        raise KernelError("E_UPSTREAM_TYPE_FORBIDDEN", f"卡片 {cid} 禁止引用类型 {uc.object_type}", blame_ids=[cid])
                    ah = (self._card_subitem_hashes(uc, slice_cache).get(ua) or uc.anchor_hashes.get(ua)) if ua else ""
                    if ua and not ah:
                        raise KernelError("E_BROKEN_CITATION" if is_cite else "E_BROKEN_ANCHOR", f"子锚点或切片 '{uid}#{ua}' 不存在", blame_ids=[cid])
                    # Canonicalize non-uid_ordered stem/alias tokens to canonical card ID while preserving #anchor:Lspan suffix.
                    uc_sp = self.objects.get(uc.object_type) or {}
                    keep_uid = uc_sp.get("addressing") == "uid_ordered" and str(uc.meta.get("uid") or "") == ut
                    if not keep_uid and ut != uid:
                        suffix = rs[rs.find("#") :] if "#" in rs else ""
                        norm_refs.append(f"{uid}{suffix}")
                    else:
                        norm_refs.append(rs)
                    skey = f"{uid}#{ua}" if ua else uid
                    if skey in seen_skeys: continue
                    seen_skeys.add(skey)
                    if not do_ref and skey in old_snaps:
                        snaps.append(old_snaps[skey])
                    elif ua:
                        snaps.append(f"{uid}#{ua}@{ah}")
                    else:
                        append_sec = str((self.objects.get(uc.object_type) or {}).get("append_section") or "")
                        snaps.append(f"{uid}@{sha256_16(core_body_for_freshness(uc.body, append_sec))}")
                if fn in c.meta and isinstance(c.meta[fn], list):
                    c.meta[fn] = norm_refs
            c.meta["upstream_snapshots"] = snaps

            for mfn in dict.fromkeys((*package_member_fields(sp), *(["member_ids"] if "member_ids" in c.meta else []))):
                if mfn in c.meta and c.meta[mfn] not in (None, "") and not isinstance(c.meta[mfn], list):
                    raise KernelError("E_FIELD_TYPE", f"字段 '{mfn}' 须为字符串列表", blame_ids=[cid])
                if mfn in c.meta and isinstance(c.meta[mfn], list):
                    norm_m: List[str] = []
                    for mid_raw in c.meta[mfn]:
                        rs_m = str(mid_raw).strip()
                        if not rs_m: continue
                        mtok = parse_citation_ref(rs_m)[0].strip()
                        mid_r = tmap.get(mtok) or (mtok if (mtok in all_cards or mtok in pids) else "")
                        if not mid_r:
                            raise KernelError("E_BROKEN_MEMBER", f"{mfn} 引用不存在卡片 '{mid_raw}'", blame_ids=[cid])
                        if mid_r == cid:
                            raise KernelError("E_SELF_REFERENCE", f"卡片 {cid} 字段 '{mfn}' 禁止将自身纳为成员", blame_ids=[cid])
                        suffix = rs_m[rs_m.find("#") :] if "#" in rs_m else ""
                        norm_m.append(f"{mid_r}{suffix}")
                    c.meta[mfn] = norm_m

            self.verify_card_hygiene(c, all_cards, tmap, aux_md, purged_ids=pids, slice_cache=slice_cache, staged_aux_stems=staged_aux_stems)
            px = c.to_eval_proxy()
            try:
                inv_fail = self.check_card_invariants(px, c.object_type, cid, actor=actor)
            except ExprError as exc:
                raise KernelError(exc.code, f"卡片 {cid} 断言异常：{exc.message}", blame_ids=[cid]) from exc
            if inv_fail is not None:
                raise KernelError("E_CARD_INVARIANT_FAILED", f"卡片 {cid} 违反不变量：{inv_fail[0]}", blame_ids=inv_fail[1])
            if not admin_override and old_cards is not None:
                prev_st = old_cards[cid].status if cid in old_cards else ""
                alw_tr = [str(x) for x in ((sp.get("transitions") or {}).get(prev_st) or [])] if prev_st else []
                if c.status == "retired" and prev_st != "retired" and "retired" not in alw_tr:
                    raise KernelError("E_ILLEGAL_TRANSITION", f"卡片 {cid} 禁止通过 put 直接写入 'retired' 退役态，请执行 trash --mode delete", blame_ids=[cid])
                if (c.status == "frozen" and prev_st != "frozen" and not str(c.meta.get("frozen_by_package") or "").strip() and "frozen" not in alw_tr):
                    raise KernelError("E_ILLEGAL_TRANSITION", f"卡片 {cid} 禁止通过 put 直接伪造 'frozen' 冻结态，须经 gate --mode human-signoff 签批冻结", blame_ids=[cid])
        return aux_md

    def eval_rule_item(
        self, item: Mapping[str, Any], ctx: Mapping[str, Any], *, auto_blame: bool = False, default_blame: Optional[Sequence[str]] = None, max_steps: int = 0, max_wall_ms: int = 0
    ) -> Tuple[bool, str, List[str]]:
        fb = [str(x) for x in (default_blame or ()) if str(x)]
        if item.get("rule"):
            fn = str(item["rule"]).strip()
            sr = eval_star_rule(self.star_prog, fn, ctx, default_msg=str(item.get("msg") or fn), default_blame=fb, max_steps=max_steps, max_wall_ms=max_wall_ms)
            return sr.passed, ("" if sr.passed else str(sr.message or item.get("msg") or fn)), (sr.blame_ids or fb)
        ev = eval_expr(str(item["expr"]), ctx, auto_blame=auto_blame)
        return ev.passed, ("" if ev.passed else str(item.get("msg") or item["expr"])), (ev.blame_ids or fb)

    def check_card_invariants(
        self, card_proxy: Mapping[str, Any], object_type: str, cid: str, *, actor: str = "Agent"
    ) -> Optional[Tuple[str, List[str]]]:
        sp = self.objects.get(object_type) or {}
        ctx = {"card": card_proxy, "actor": actor, "dicts": self.dicts}
        seen: Set[str] = set()
        for inv in sp.get("invariants") or []:
            if inv.get("rule"):
                seen.add(str(inv["rule"]).strip())
            ok, msg, blm = self.eval_rule_item(inv, ctx, auto_blame=False, default_blame=[cid])
            if not ok: return msg, (blm or [cid])
        conv_fn = f"invariant_{object_type}"
        if conv_fn in self.star_prog.functions and conv_fn not in seen:
            sr = eval_star_rule(self.star_prog, conv_fn, ctx, default_blame=[cid])
            if not sr.passed: return sr.message, (sr.blame_ids or [cid])
        return None

    def _run_transition_guards(
        self,
        ot: str,
        old_px: Mapping[str, Any],
        new_px: Mapping[str, Any],
        cid: str,
        actor: str,
        gks: Iterable[str],
        tgs: Mapping[str, Any],
        tg_hooks: List[Tuple[str, str, str]],
    ) -> None:
        ctx = {"old": old_px, "card": new_px, "actor": actor, "dicts": self.dicts}
        seen: Set[str] = set()
        for gk in dict.fromkeys(gks):
            for tg in tgs.get(gk) or []:
                if tg.get("rule"):
                    seen.add(str(tg["rule"]).strip())
                try:
                    ok, msg, blm = self.eval_rule_item(tg, ctx, auto_blame=False, default_blame=[cid])
                except ExprError as exc:
                    raise KernelError(exc.code, f"卡片 {cid} 状态守卫异常：{exc.message}", blame_ids=[cid]) from exc
                if not ok: raise KernelError("E_TRANSITION_GUARD_FAILED", msg, blame_ids=(blm or [cid]))
                if tg.get("hook"):
                    tg_hooks.append((cid, str(tg["hook"]).strip(), str(tg.get("msg") or tg.get("rule") or tg.get("expr") or "")))
        # Convention guard_<ot>_to_<status> fires only on actual status transitions.
        old_st = str(old_px.get("status") or "")
        new_st = str(new_px.get("status") or "")
        conv_fn = f"guard_{ot}_to_{new_st}"
        if old_st != new_st and conv_fn in self.star_prog.functions and conv_fn not in seen:
            try:
                sr = eval_star_rule(self.star_prog, conv_fn, ctx, default_blame=[cid])
            except ExprError as exc:
                raise KernelError(exc.code, f"卡片 {cid} 状态守卫异常：{exc.message}", blame_ids=[cid]) from exc
            if not sr.passed:
                raise KernelError("E_TRANSITION_GUARD_FAILED", sr.message, blame_ids=(sr.blame_ids or [cid]))

    def _build_dec(self, cid: str, q: str, ans: str, bw: str, off: int, *, card_stem: str = "") -> Tuple[str, Path, str]:
        if not self.decision_archive:
            raise KernelError("E_DECISION_ARCHIVE_UNCONFIGURED",
                "当前业务域未在 schema/layout.yaml 声明 decision_archive（subdir / prefix / doc_type），无法生成消疑归档文档", blame_ids=[cid])
        d_sub = self.decision_archive["subdir"]
        d_pfx = self.decision_archive["prefix"]
        d_dt = self.decision_archive["doc_type"]
        d_tsuf = self.decision_archive["title_suffix"]
        dd = assert_within_fence(self.scope_root, self.scope_root / self.system_dir_name / d_sub)
        dd.mkdir(parents=True, exist_ok=True)
        if self.id_mode == "sequential":
            pat_seq = re.compile(rf"^{re.escape(d_pfx)}-(\d{{4,}})\.md$")
            nums = [int(m.group(1)) for p in dd.glob(f"{d_pfx}-*.md") for m in [pat_seq.match(p.name)] if m]
            did = f"{d_pfx}-{(max(nums) if nums else 0) + 1 + off:04d}"
        else:
            while True:
                did = f"{d_pfx}-{self._new_hash_suffix(self.id_mode)}"
                if not (dd / f"{did}.md").exists(): break
        now = utc_now_iso()
        clink = f"[[{card_stem}|{cid}]]" if (card_stem and card_stem != cid) else f"[[{cid}]]"
        ans_1l = re.sub(r"\s+", " ", ans.replace("|", "/")).strip()
        q_cl = q.replace("\r", "")
        meta = {"id": did, "object_type": d_dt, "scope": self.scope_id, "status": "resolved",
            "title": f"{cid} {d_tsuf}", "source_card": cid, "decided_by": bw, "updated_at": now}
        body = (
            f"# {did} · {cid} {d_tsuf}\n\n"
            f"> [!abstract] {ans_1l}\n\n"
            f"## 1. 原始待决问题\n\n{q_cl}\n\n"
            f"## 2. 裁决定案\n\n- 结论：{ans_1l}\n- 裁决人：`{bw}`\n- 关联卡片：{clink}\n- 时间：`{now}`\n"
        )
        return did, dd / f"{did}.md", serialize_card_markdown(meta, body)

    def trash_card(self, card_id: str, mode: str, *, note: str = "", actor: str = "Agent") -> Dict[str, Any]:
        self.assert_writable()
        self.ensure_scope_dirs()
        if mode not in ("offline", "delete", "restore"):
            raise KernelError("E_INVALID_TRASH_MODE", f"不支持的 trash 模式 '{mode}'")
        with scope_write_lock(self.scope_root, self.system_dir_name):
            cards = self.scan_cards()
            rdir = self.scope_root / self.system_dir_name / "history/retired"
            if mode == "restore":
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}-(?:[0-9]{4,}|[0-9a-f]{6,12})", card_id):
                    raise KernelError("E_INVALID_CARD_ID", f"非法卡片编号 '{card_id}'")
                af = assert_within_fence(assert_within_fence(self.scope_root, rdir), rdir / f"{card_id}.json", allow_missing_leaf=False)
                if not af.is_file(): raise KernelError("E_RETIRED_NOT_FOUND", f"回收区不存在 '{card_id}'")
                if card_id in cards: raise KernelError("E_CARD_ALREADY_ACTIVE", f"卡片 '{card_id}' 已在线")
                pl = _read_json_obj(af)
                if not pl or str(pl.get("object_type") or "") not in self.objects:
                    raise KernelError("E_CORRUPT_CARD_FILE", f"回收归档文件损坏：{card_id}.json", halt=True)
                ot = str(pl["object_type"])
                sp = self.objects[ot]
                meta = dict(pl["meta"])
                if bool(pl.get("permanent_retirement")) or bool(sp.get("permanent_retirement")):
                    raise KernelError("E_PERMANENT_RETIREMENT", f"卡片 '{card_id}' 属永久退役类型，禁止恢复", blame_ids=[card_id])
                # Verify restored card does not collide on uid, unique_anchors, or target rel_path.
                if meta.get("uid"):
                    for oc in cards.values():
                        if str(oc.meta.get("uid") or "") == str(meta["uid"]):
                            raise KernelError("E_DUPLICATE_UID", f"恢复卡片 '{card_id}' 的 uid '{meta['uid']}' 与在线卡片 {oc.id} 冲突", blame_ids=[oc.id, card_id])
                if sp.get("unique_anchors"):
                    live_ancs = {
                        str(a).split("|", 1)[0].strip().lstrip("#"): oc.id
                        for oc in cards.values()
                        if oc.status not in COLD_STATUSES and (self.objects.get(oc.object_type) or {}).get("unique_anchors")
                        for a in (oc.meta.get("anchors") or [])
                    }
                    for anc in meta.get("anchors") or []:
                        a_s = str(anc).split("|", 1)[0].strip().lstrip("#")
                        if a_s and a_s in live_ancs:
                            raise KernelError("E_DUPLICATE_ANCHOR", f"恢复卡片 '{card_id}' 唯一锚点 '{a_s}' 与在线卡片 {live_ancs[a_s]} 冲突", blame_ids=[live_ancs[a_s], card_id])
                rst = str(pl.get("prior_active_status") or (sp.get("statuses") or ["active"])[0])
                if rst in COLD_STATUSES:
                    rst = str((sp.get("statuses") or ["active"])[0])
                meta["status"] = rst
                meta["updated_at"] = utc_now_iso()
                trel = self._layout_path(sp, card_id, str(meta.get("title") or card_id), rst, None, None, meta)
                for oc in cards.values():
                    if oc.rel_path.casefold() == trel.casefold():
                        raise KernelError("E_PATH_CONFLICT", f"恢复卡片 '{card_id}' 目标路径 '{trel}' 与在线卡片 {oc.id} 冲突", blame_ids=[oc.id, card_id])
                self._sync_moved_card_path_fields(sp, card_id, meta, trel)
                self._ensure_card_init_subdirs(sp, trel)
                ret_cdir = assert_within_fence(rdir, rdir / f"{card_id}.dir")
                dst_pdir = self._pkg_card_dir(sp, card_id, trel) or assert_within_fence(self._card_fence(sp, trel), (self.scope_root / trel).parent)
                rest_mvs = [
                    (rfp, assert_within_fence(dst_pdir, dst_pdir / rfp.relative_to(ret_cdir).as_posix()), rfp.read_bytes())
                    for rfp in (sorted(ret_cdir.rglob("*")) if (ret_cdir.is_dir() and not is_link_or_junction(ret_cdir)) else ())
                    if rfp.is_file() and not is_link_or_junction(rfp)
                ]
                body = _recal_assets(str(pl["body"]), trel, self.system_dir_name)
                bsha = meta["body_sha256"] = sha256_16(body)
                ro_r = self._field_order(ot)
                aft_r = str(pl.get("auto_footer") or "")
                dst_rest = assert_within_fence(self._card_fence(sp, trel), self.scope_root / trel)
                _tx_move_companion_files(
                    rest_mvs,
                    lambda: atomic_write_text(dst_rest, serialize_card_markdown(meta, body, auto_footer=aft_r, extra_field_order=ro_r)),
                    extra_unlinks=(af,),
                    src_cleanup_roots=((ret_cdir, rdir, set()),) if rest_mvs else (),
                    dst_rollback_root=self._card_fence(sp, trel),
                )
                cards[card_id] = self._make_card_record(card_id, ot, rst, str(meta.get("title") or card_id), meta, body, aft_r, trel, bsha, bsha)
                self._project_views("restore", {"id": card_id, "actor": actor}, cards)
                return {"id": card_id, "mode": "restore", "status": rst, "rel_path": trel}

            if card_id not in cards: raise KernelError("E_CARD_NOT_FOUND", f"未找到卡片 '{card_id}'")
            c = cards[card_id]
            sp = self.objects[c.object_type]
            if c.meta.get("frozen_by_package"):
                raise KernelError("E_CARD_FROZEN", f"卡片 {card_id} 已被冻结", blame_ids=[card_id])
            mtoks = {card_id, PurePosixPath(c.rel_path).stem, *([str(c.meta["uid"])] if c.meta.get("uid") else ()),
                *(str(a) for a in (c.meta.get("aliases") or []))}
            deps = [
                o.id
                for o in cards.values()
                if o.id != card_id
                and o.status not in COLD_STATUSES
                and (
                    any(
                        parse_citation_ref(r)[0] in mtoks
                        for fn in dict.fromkeys(
                            (
                                "upstream_ids",
                                "constraint_ids",
                                "member_ids",
                                *package_member_fields(self.objects.get(o.object_type)),
                                *(
                                    [str((self.objects.get(o.object_type) or {}).get("citation_field") or "").strip()]
                                    if str((self.objects.get(o.object_type) or {}).get("citation_field") or "").strip()
                                    else ()
                                ),
                            )
                        )
                        for r in (o.meta.get(fn) or [])
                    )
                    or (mode == "delete" and any(w.target_token in mtoks or w.target_token.startswith(card_id + "-") for w in o.wikilinks))
                )
            ]
            if deps:
                raise KernelError("E_HAS_ACTIVE_DEPENDENTS", f"卡片 {card_id} 仍被在线下游引用（{', '.join(deps)}）", blame_ids=deps)
            forb_sts = {str(x) for x in (sp.get("trash_forbidden_statuses") or [])}
            if c.status in forb_sts:
                raise KernelError(str(sp.get("trash_forbidden_error") or "E_ILLEGAL_TRANSITION").strip(),
                    f"卡片 {card_id}（{c.status}）当前处于禁止直接 trash --mode {mode} 的在途或受控状态", blame_ids=[card_id])
            for pk_f, pv_l in (sp.get("trash_protected_field_values") or {}).items():
                if isinstance(pv_l, list) and str(c.meta.get(str(pk_f)) or "") in {str(x) for x in pv_l}:
                    raise KernelError("E_POST_REVIEW_PROTECTED",
                        f"卡片 {card_id} 处于未闭环保护态（{pk_f}={c.meta.get(str(pk_f))}），禁止经 trash --mode {mode} 清理或下线", blame_ids=[card_id])
            del_alw = {str(x) for x in (sp.get("delete_allowed_statuses") or [])}
            if mode == "delete" and del_alw and c.status not in del_alw:
                raise KernelError("E_DELETE_FORBIDDEN", f"卡片 {card_id}（{c.status}）承载正式交付基线，仅允许在 {sorted(del_alw)} 状态下物理 delete", blame_ids=[card_id])

            if mode == "offline":
                asts = [str(s) for s in (sp.get("statuses") or [])]
                if not asts or "offline" in asts:
                    nst = "offline"
                else:
                    nst = next((cs for cs in ("declined", "superseded", "retired") if cs in asts), "")
                if not nst:
                    raise KernelError("E_OFFLINE_STATUS_UNSUPPORTED", f"对象 '{c.object_type}' 未在 schema/meta.yaml 声明冷态（offline/declined/superseded/retired），拒绝下线", blame_ids=[card_id])
                # Preserve original active status if card is already in a cold state.
                if c.status not in COLD_STATUSES:
                    c.meta["prior_active_status"] = c.status
                elif not c.meta.get("prior_active_status"):
                    c.meta["prior_active_status"] = str((sp.get("statuses") or ["active"])[0])
                c.meta["status"] = nst
                c.meta["updated_at"] = utc_now_iso()
                if note:
                    c.meta["offline_note"] = note
                old_rel_off = c.rel_path
                old_pdir_off = self._pkg_card_dir(sp, card_id, old_rel_off)
                trel = self._layout_path(sp, card_id, c.title, nst, old_rel_off, None, c.meta)
                self._sync_moved_card_path_fields(sp, card_id, c.meta, trel)
                body = _recal_assets(c.body, trel, self.system_dir_name)
                bsha_o = c.meta["body_sha256"] = sha256_16(body)
                ro = self._field_order(c.object_type)
                dst_off = assert_within_fence(self._card_fence(sp, trel), self.scope_root / trel)
                new_pdir_off = self._pkg_card_dir(sp, card_id, trel)
                keep_bkts_o = self._declared_bucket_names(sp)
                has_off_mv = old_pdir_off is not None and new_pdir_off is not None and old_pdir_off.is_dir() and old_pdir_off.resolve() != new_pdir_off.resolve()
                old_card_f = (self.scope_root / old_rel_off).resolve()
                off_mvs = [
                    (cf, assert_within_fence(new_pdir_off, new_pdir_off / cf.relative_to(old_pdir_off).as_posix()), cf.read_bytes())
                    for cf in (sorted(old_pdir_off.rglob("*")) if has_off_mv and old_pdir_off is not None else ())
                    if cf.is_file() and not is_link_or_junction(cf) and cf.resolve() != old_card_f
                ]
                _tx_move_companion_files(
                    off_mvs,
                    lambda: _atomic_write_card_with_case_rename((self.scope_root / old_rel_off) if trel != old_rel_off else None, dst_off, serialize_card_markdown(c.meta, body, auto_footer=c.auto_footer, extra_field_order=ro), cleanup_stop_root=self._card_fence(sp, old_rel_off), keep_dir_names=keep_bkts_o),
                    src_cleanup_roots=((old_pdir_off, self._card_fence(sp, old_rel_off), keep_bkts_o),) if (old_pdir_off is not None and old_pdir_off.is_dir() and (new_pdir_off is None or old_pdir_off.resolve() != new_pdir_off.resolve())) else (),
                    dst_rollback_root=self._card_fence(sp, trel),
                )
                c.status = nst
                c.rel_path = trel
                c.body = body
                c.body_sha256 = c.stored_body_sha256 = bsha_o
                c.anchor_hashes = compute_anchor_hashes(body, c.meta)
                c.tables = extract_tables(body)
                c.wikilinks = extract_wikilinks(body)
                self._project_views("offline", {"id": card_id, "actor": actor}, cards)
                return {"id": card_id, "mode": "offline", "status": nst, "rel_path": trel}

            if sp.get("allow_delete") is False:
                raise KernelError("E_DELETE_FORBIDDEN", f"对象 '{c.object_type}' 禁止删除", blame_ids=[card_id])
            if sp.get("lifecycle_protection") == "offline_before_delete" and c.status not in COLD_STATUSES:
                raise KernelError("E_OFFLINE_REQUIRED_FIRST", f"卡片 {card_id} 须先 offline 下线后再 delete", blame_ids=[card_id])
            retired_payload = {
                "id": card_id,
                "object_type": c.object_type,
                "scope": self.scope_id,
                "retired_at": utc_now_iso(),
                "retired_by": actor,
                "note": note,
                "permanent_retirement": bool(sp.get("permanent_retirement")),
                "prior_active_status": c.meta.get("prior_active_status") or c.status,
                "original_rel_path": c.rel_path,
                "meta": c.meta,
                "body": c.body,
                "auto_footer": c.auto_footer,
            }
            old_pdir_del = self._pkg_card_dir(sp, card_id, c.rel_path)
            card_fp_del = self.scope_root / c.rel_path
            ret_cdir_d = assert_within_fence(rdir, rdir / f"{card_id}.dir")
            if old_pdir_del is not None and old_pdir_del.is_dir() and ret_cdir_d.is_dir():
                for stale_rf in sorted(ret_cdir_d.rglob("*"), reverse=True):
                    if stale_rf.is_file() and not is_link_or_junction(stale_rf):
                        stale_rf.unlink()
                _cleanup_empty_tree(ret_cdir_d, rdir)
            del_mvs = [
                (cf, assert_within_fence(ret_cdir_d, ret_cdir_d / cf.relative_to(old_pdir_del).as_posix()), cf.read_bytes())
                for cf in (sorted(old_pdir_del.rglob("*")) if (old_pdir_del is not None and old_pdir_del.is_dir()) else ())
                if cf.is_file() and not is_link_or_junction(cf) and not (card_fp_del.is_file() and _safe_samefile(cf, card_fp_del))
            ]
            keep_bkts_d = self._declared_bucket_names(sp)
            ret_json_p = assert_within_fence(rdir, rdir / f"{card_id}.json")
            _tx_move_companion_files(
                del_mvs,
                lambda: atomic_write_text(ret_json_p, json.dumps(retired_payload, ensure_ascii=False, indent=2) + "\n"),
                extra_unlinks=(card_fp_del,),
                src_cleanup_roots=((old_pdir_del, self._card_fence(sp, c.rel_path), keep_bkts_d),) if (old_pdir_del is not None and old_pdir_del.is_dir()) else (),
                dst_rollback_root=rdir,
            )
            if not (old_pdir_del is not None and old_pdir_del.is_dir()):
                _cleanup_empty_parents(card_fp_del.parent, self._card_fence(sp, c.rel_path), keep_bkts_d)
            cards.pop(card_id, None)
            self._project_views("delete", {"id": card_id, "actor": actor}, cards)
            return {"id": card_id, "mode": "delete", "status": "retired", "archived": True}

    def recover_dirty_projection(self) -> Optional[Dict[str, CardRecord]]:
        """Idempotently heal an interrupted _project_views on writable mounts when .projection-dirty exists."""
        if self.mount_mode == "ro": return None
        dirty_p = self.scope_root / self.system_dir_name / "tmp/.projection-dirty"
        if not dirty_p.is_file() or is_link_or_junction(dirty_p): return None
        with scope_write_lock(self.scope_root, self.system_dir_name):
            if not dirty_p.is_file() or is_link_or_junction(dirty_p): return None
            cards = self.scan_cards()
            self._project_views("recover_dirty", {}, cards)
            return cards

    def _project_views(self, event_kind: str, summary: Mapping[str, Any], cards: Dict[str, CardRecord], *, aux_md: Optional[Dict[str, Path]] = None) -> Dict[str, Any]:
        dirty_f = self.scope_root / self.system_dir_name / "tmp/.projection-dirty"
        atomic_write_text(dirty_f, f"{event_kind}:{utc_now_iso()}\n")
        sp_f = self.scope_root / self.system_dir_name / "state/card-stems.json"
        pst: Dict[str, str] = {str(k): str(v) for k, v in _read_json_obj(sp_f).items()}
        ren: Dict[str, str] = {}
        cst: Dict[str, str] = {}
        for cid, c in cards.items():
            k = str(c.meta.get("uid") or cid)
            st = PurePosixPath(c.rel_path).stem
            cst[k] = st
            os_t = pst.get(k) or pst.get(cid)
            if os_t and os_t != st:
                ren[os_t] = st
                om = CARD_STEM_PREFIX_RE.match(os_t)
                if om and om.group(1) != cid:
                    ren[om.group(1)] = cid
                if os_t not in (c.meta.get("aliases") or []):
                    c.meta["aliases"] = [*(c.meta.get("aliases") or []), os_t]

        if aux_md is None:
            aux_md = self.aux_markdown_stems(cards)
        id_st = {k_id: PurePosixPath(cr.rel_path).stem for k_id, cr in cards.items()}
        saved_set = set(str(x) for x in (summary.get("saved_ids") or []))

        def _fmt_ref_link(raw_ref: Any) -> str:
            rs = str(raw_ref or "").strip()
            if not rs: return ""
            u0, ua, err = validate_citation_ref(rs)
            if not u0: return ""
            lspan = ""
            if not err and "#" in rs:
                raw_anc = rs.split("#", 1)[1].strip()
                if ua and raw_anc.startswith(ua) and len(raw_anc) > len(ua):
                    lspan = raw_anc[len(ua) :]
            if ua and u0 in cards:
                tsp = self.objects.get(cards[u0].object_type) or {}
                tsi = tsp.get("subitem_index")
                if isinstance(tsi, Mapping) and tsi.get("target_stem_template"):
                    sub_stem = str(tsi["target_stem_template"]).replace("{card_id}", u0).replace("{sub_id}", ua)
                    if sub_stem in aux_md:
                        return f"[[{sub_stem}|{u0}#{ua}{lspan}]]" if lspan else f"[[{sub_stem}]]"
                stem_t = id_st.get(u0, u0)
                if stem_t != u0:
                    return f"[[{stem_t}#{ua}|{u0}#{ua}{lspan}]]"
                return f"[[{u0}#{ua}|{u0}#{ua}{lspan}]]" if lspan else f"[[{u0}#{ua}]]"
            if u0 in id_st and id_st[u0] != u0: return f"[[{id_st[u0]}|{u0}]]"
            return f"[[{u0}]]"

        healed_sha_changes: Dict[str, Tuple[str, str]] = {}
        healed_cards_before: Dict[str, CardRecord] = {}
        healed_only_ids: Set[str] = set()

        for cid, c in cards.items():
            if c.meta.get("frozen_by_package"): continue
            b = c.body
            hl = False
            if isinstance(c.meta.get("tags"), list) and normalize_obsidian_tags(c.meta["tags"]) != c.meta["tags"]:
                c.meta["tags"] = normalize_obsidian_tags(c.meta["tags"])
                hl = True
            if ren and not (self.objects.get(c.object_type) or {}).get("immutable_body"):
                def _rfn(ln: str, in_t: bool) -> str:
                    for ok, nk in ren.items():
                        ln = re.sub(
                            r"\[\[" + re.escape(ok) + r"((?:#[^\]|\\]+)?(?:\\?\|[^\]]+)?)?\]\]",
                            lambda m, n=nk, t=in_t: "[["
                            + n
                            + (
                                (m.group(1) or "").replace("|", "\\|", 1)
                                if (t and "|" in (m.group(1) or "") and "\\|" not in (m.group(1) or ""))
                                else (m.group(1) or "")
                            )
                            + "]]",
                            ln,
                        )
                    return ln

                nb = _map_non_fenced_lines(b, _rfn)
                if nb != b:
                    if cid not in saved_set:
                        healed_cards_before[cid] = c.clone()
                        healed_only_ids.add(cid)
                        healed_sha_changes[cid] = (c.body_sha256, sha256_16(nb))
                    b = nb
                    hl = True

            csp_f = self.objects.get(c.object_type) or {}
            cfield_f = str(csp_f.get("citation_field") or "").strip()
            ups_raw = [str(u).strip() for u in (c.meta.get("upstream_ids") or []) if str(u).strip()]
            cons_raw = [str(u).strip() for u in (c.meta.get("constraint_ids") or []) if str(u).strip()]
            cites_raw = [str(u).strip() for u in (c.meta.get(cfield_f) or []) if str(u).strip()] if cfield_f else []
            sub_cov: Set[str] = set()
            for r_s in (*ups_raw, *cons_raw, *cites_raw):
                ru0, rua = parse_citation_ref(r_s)
                if rua and ru0 in cards and isinstance((self.objects.get(cards[ru0].object_type) or {}).get("subitem_index"), Mapping):
                    sub_cov.add(ru0)
            pref_sub = bool(csp_f.get("prefer_subitem_links")) or bool(sub_cov)
            ups = [lnk for u in ups_raw if not (pref_sub and "#" not in u and u in sub_cov) for lnk in [_fmt_ref_link(u)] if lnk]
            cons = [lnk for u in cons_raw if not (pref_sub and "#" not in u and u in sub_cov) for lnk in [_fmt_ref_link(u)] if lnk]
            cites = [lnk for u in cites_raw for lnk in [_fmt_ref_link(u)] if lnk]
            nav = [*([f"上游溯源：{' '.join(dict.fromkeys(ups))}"] if ups else []),
                *([f"常驻约束：{' '.join(dict.fromkeys(cons))}"] if cons else []), *([f"引用溯源：{' '.join(dict.fromkeys(cites))}"] if cites else [])]
            nf = (f"{AUTO_START}\n- " + " | ".join(nav) + f"\n{AUTO_END}") if nav else ""
            k = str(c.meta.get("uid") or cid)
            if hl or (pst.get(k) and pst.get(k) != cst[k]) or c.auto_footer.strip() != nf.strip():
                c.body = b
                c.auto_footer = nf
                c.body_sha256 = c.meta["body_sha256"] = sha256_16(b)
                c.anchor_hashes = compute_anchor_hashes(b, c.meta)
                c.wikilinks = extract_wikilinks(b)
                ro = self._field_order(c.object_type)
                atomic_write_text(assert_within_fence(self.scope_root, self.scope_root / c.rel_path),
                    serialize_card_markdown(c.meta, c.body, auto_footer=nf, extra_field_order=ro))

        # Prevent cascading false STALE & blind-review invalidation for innocent wikilink-healed cards.
        if healed_only_ids:
            snap_mutated: Set[str] = set(healed_only_ids)
            for cid, c in cards.items():
                if c.meta.get("frozen_by_package"): continue
                old_snaps = list(c.meta.get("upstream_snapshots") or [])
                if not old_snaps: continue
                new_snaps: List[str] = []
                changed_sn = False
                for sn in old_snaps:
                    s_str = str(sn).strip()
                    if "@" in s_str:
                        lhs, rhs = s_str.rsplit("@", 1)
                        if lhs in healed_sha_changes and rhs == healed_sha_changes[lhs][0]:
                            new_snaps.append(f"{lhs}@{healed_sha_changes[lhs][1]}")
                            changed_sn = True
                            continue
                        if "#" in lhs:
                            up_id, anc = lhs.split("#", 1)
                            if up_id in healed_sha_changes and up_id in cards:
                                live_ah = cards[up_id].anchor_hashes.get(anc)
                                old_ah = healed_cards_before[up_id].anchor_hashes.get(anc)
                                if live_ah and old_ah == rhs and live_ah != rhs:
                                    new_snaps.append(f"{lhs}@{live_ah}")
                                    changed_sn = True
                                    continue
                    new_snaps.append(s_str)
                if changed_sn:
                    if cid not in healed_cards_before:
                        healed_cards_before[cid] = c.clone()
                    c.meta["upstream_snapshots"] = new_snaps
                    ro = self._field_order(c.object_type)
                    atomic_write_text(assert_within_fence(self.scope_root, self.scope_root / c.rel_path),
                        serialize_card_markdown(c.meta, c.body, auto_footer=c.auto_footer, extra_field_order=ro))
                    snap_mutated.add(cid)
            try:
                from .gates import GateEngine

                ge_h = GateEngine(self.domain_root, self)
                gst_h = ge_h.load_gates_state()
                if gst_h.get("records"):
                    old_view = {**cards, **healed_cards_before}
                    ge_h._sync_gate_digests(gst_h, cards, None, mutated_ids=snap_mutated, old_cards=old_view)
                    ptypes_h = {ot for ot, sp in self.objects.items() if sp.get("role") == "package"}
                    for pc in cards.values():
                        if pc.object_type in ptypes_h:
                            ge_h._sync_gate_digests(gst_h, cards, pc.id, mutated_ids=snap_mutated, old_cards=old_view)
                    ge_h._save_gates_state(gst_h)
            except (KernelError, ExprError, OSError):
                pass

        if event_kind not in ("delete", "archive_sweep") and pst:
            vanished = self._vanished_card_stems(cards)
            if vanished:
                hd_f = self.scope_root / self.system_dir_name / "state/human-deleted.json"
                hd_map = self._human_deleted_map()
                now_hd = utc_now_iso()
                for vit in vanished:
                    hd_map[vit["id"]] = {"last_stem": vit["last_stem"], "detected_at": now_hd, "policy": "do_not_investigate_or_restore"}
                for cid_live in cards:
                    hd_map.pop(cid_live, None)
                atomic_write_text(hd_f, json.dumps(hd_map, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        atomic_write_text(sp_f, json.dumps(cst, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        tp_info: Dict[str, Any] = {}
        has_buckets = any(isinstance(sp.get("status_buckets"), Mapping) and sp["status_buckets"] for sp in self.objects.values())
        apol = (self.cfg.get("layout") or {}).get("archive_policy") or {}
        if (
            has_buckets
            and apol
            and event_kind == "put"
            and any((cards.get(x) and cards[x].status in ("done", "cancelled", "completed", "closed")) for x in (summary.get("saved_ids") or []))
        ):
            sw = self.sweep_state_archives(archive_after_days=int(apol.get("archive_after_days", 7)),
                purge_archive_after_days=int(apol.get("purge_after_days", 30)), cards=cards)
            for mid in sw["moved_to_archive"]:
                if mid in cards and mid in sw["archived_updates"]:
                    m_u, nb_u, nsha_u, nrel_u = sw["archived_updates"][mid]
                    cards[mid].status = "archived"
                    cards[mid].meta = m_u
                    cards[mid].body = nb_u
                    cards[mid].body_sha256 = nsha_u
                    cards[mid].rel_path = nrel_u
            for pid in sw["purged_from_archive"]:
                cards.pop(pid, None)
        if has_buckets or (self.cfg.get("views") or {}):
            tp_info = self._write_declarative_views(cards)
        if not (os.environ.get("GEWU_DEFER_COCKPIT_STAGE") == "1" and not _should_fsync(self.scope_root / self.system_dir_name)):
            self._project_cockpit_stage(event_kind, cards)
        try:
            if dirty_f.is_file():
                dirty_f.unlink()
        except OSError:
            pass
        return tp_info

    def _project_cockpit_stage(
        self,
        event_kind: str,
        cards: Dict[str, CardRecord],
        *,
        graph: Optional[CausalGraph] = None,
        stale_map: Optional[Dict[str, List[str]]] = None,
    ) -> None:
        """Pure-kernel JSON projection of stage-delta.json (never imports or execs domain tools)."""
        from .gates import GateEngine

        g_obj = graph if graph is not None else CausalGraph(
            self.cfg, cards, purged_receipts=self.load_purged_receipts(), scope_root=self.scope_root
        )
        s_map = stale_map if stale_map is not None else g_obj.all_stale_cards()
        ge = GateEngine(self.domain_root, self)
        memo: Dict[str, Any] = {"__gstate__": ge.load_gates_state(), "__stale_inst__": s_map}
        ptypes = {ot for ot, sp in self.objects.items() if sp.get("role") == "package"}
        pcards = [c for _, c in sorted(cards.items()) if c.object_type in ptypes and c.status not in COLD_STATUSES]
        gates_out: List[Dict[str, Any]] = []
        for g in self.cfg.get("gates") or []:
            if not isinstance(g, Mapping): continue
            gid = str(g["id"])
            try:
                if str(g.get("gate_scope") or "instance") == "package":
                    passed = bool(pcards) and all(
                        bool(ge.check_gate_full(gid, cards, g_obj, package_id=pc.id, run_hooks=False, _memo=memo)["passed"])
                        for pc in pcards
                    )
                else:
                    passed = bool(ge.check_gate_full(gid, cards, g_obj, package_id=None, run_hooks=False, _memo=memo)["passed"])
            except (KernelError, ExprError):
                passed = False
            gates_out.append({"id": gid, "name": str(g.get("name") or gid), "passed": passed})

        cards_out = [
            {
                "id": cid,
                "object_type": c.object_type,
                "title": c.title,
                "status": c.status,
                "open_questions": len(c.meta.get("open_questions") or []),
                "stale": cid in s_map,
                "frozen": str(c.meta.get("frozen_by_package") or ""),
            }
            for cid, c in sorted(cards.items())
        ]
        edges_out = [{"from": uid, "to": cid} for cid in sorted(cards) for uid in sorted(g_obj.upstream_edges.get(cid) or set())]
        delta = {
            "schema": "gewu.stage-delta/v2",
            "domain": str(self.cfg.get("domain_id") or ""),
            "domain_title": str(self.cfg.get("title") or self.cfg.get("domain_id") or ""),
            "scope": self.scope_id,
            "last_event": event_kind,
            "updated_at": utc_now_iso(),
            "object_order": list((self.cfg.get("objects") or {}).keys()),
            "gates": gates_out,
            "cards": cards_out,
            "edges": edges_out,
        }
        atomic_write_text(self.scope_root / self.system_dir_name / "tmp/stage-delta.json", json.dumps(delta, ensure_ascii=False, indent=2) + "\n")

    def _render_view_base_json(self, spec: Mapping[str, Any]) -> str:
        esc_sc = json.dumps(self.scope_id, ensure_ascii=False)[1:-1]

        def _sub_sc(v: Any) -> Any:
            if isinstance(v, Mapping): return {str(k): _sub_sc(val) for k, val in v.items()}
            if isinstance(v, list): return [_sub_sc(x) for x in v]
            return v.replace("{scope}", esc_sc) if isinstance(v, str) else v

        return json.dumps(_sub_sc(spec), ensure_ascii=False, indent=2) + "\n"

    def _render_root_index(self, ri: Mapping[str, Any], cards: Mapping[str, CardRecord]) -> str:
        ex_bkts = {str(x) for x in (ri.get("exclude_buckets") or ["archive"])}
        ex_sts = {str(x) for x in (ri.get("exclude_statuses") or ["archived", "retired"])}
        elig: List[Tuple[str, CardRecord, str]] = []
        for cid in sorted(cards):
            c = cards[cid]
            pts = PurePosixPath(c.rel_path).parts
            osp_r = self.objects.get(c.object_type) or {}
            decl_bkts_r = self._declared_bucket_names(osp_r)
            bkt = self._status_bucket(osp_r, c.status) or (pts[1] if len(pts) >= 2 and pts[1] in decl_bkts_r else "active")
            if bkt in ex_bkts or c.status in ex_sts: continue
            elig.append((cid, c, bkt))

        def _fmt_cell(tmpl: str, c: CardRecord, bkt: str) -> str:
            stem = PurePosixPath(c.rel_path).stem
            wl = f"[[{stem}\\|{c.id}]]" if stem != c.id else f"[[{c.id}]]"
            sp_map = {"id": c.id, "id_prefix": c.id.split("-", 1)[0], "status": c.status, "title": c.title,
                "scope": self.scope_id, "bucket": bkt, "updated_at": str(c.meta.get("updated_at") or "")}

            def _rt(match: re.Match[str]) -> str:
                rs = match.group(1)
                if ":" in rs and rs.rsplit(":", 1)[1].isdigit():
                    ep, cap_n = rs.rsplit(":", 1)[0], int(rs.rsplit(":", 1)[1])
                else:
                    ep, cap_n = rs, 0
                if ep == "wikilink": return wl
                cands = [x.strip() for x in ep.split("|")]
                vs = ""
                for idx_c, ck in enumerate(cands):
                    is_last = idx_c == len(cands) - 1
                    if ck in sp_map and (sp_map[ck] or is_last):
                        vs = sp_map[ck]
                        break
                    if ck in c.meta:
                        mv = c.meta[ck]
                        if mv not in (None, "", [], 0, False):
                            vs = str(mv)
                            break
                        if is_last:
                            vs = ""
                            break
                    elif is_last and len(cands) > 1:
                        vs = ck
                        break
                vs = vs.replace("\r", " ").replace("\n", " ").replace("|", "/")
                return vs[:cap_n] if (cap_n > 0 and len(vs) > cap_n) else vs

            return re.sub(r"\{([^{}\n]+)\}", _rt, tmpl)

        matched_ids: Set[str] = set()
        out_secs: List[str] = [f"# {str(ri['title']).replace('{scope}', self.scope_id)}\n\n"]
        secs = list(ri.get("sections") or [])
        for s_idx, sec in enumerate(secs):
            cols = [str(x) for x in sec["columns"]]
            r_lines: List[str] = []
            for cid, c, bkt in elig:
                ctx_r = {"card": c.to_eval_proxy(), "bucket": bkt, "matched": (cid in matched_ids), "dicts": self.dicts}
                for rw in sec["rows"]:
                    if eval_expr(str(rw["when"]), ctx_r, auto_blame=False).passed:
                        r_lines.append("| " + " | ".join(_fmt_cell(str(cl), c, bkt) for cl in rw["cells"]) + " |")
                        matched_ids.add(cid)
                        break
            is_last = s_idx == len(secs) - 1
            hdr = f"## {sec['heading']}\n\n| " + " | ".join(cols) + " |\n| " + " | ".join(":---" for _ in cols) + " |\n"
            out_secs.append(hdr + ("\n".join(r_lines) + ("\n" if is_last else "\n\n") if r_lines else ("" if is_last else "\n")))
        return "".join(out_secs)

    def _sibling_layout_dirs(self, volume_suffix: str, sib_cfg: Mapping[str, Any]) -> Tuple[str, str]:
        """Look up sibling domain's projection zone dir and system_dir from sibling layout.yaml or explicit sib_cfg."""
        dom_name = volume_suffix[:-5] if volume_suffix.endswith("-data") else volume_suffix
        lay_p = self.domain_root.parent / dom_name / "schema/layout.yaml"
        idx_d = (_validate_rel_subpath(str(sib_cfg["projection_dir"]).strip(), "sibling_projection_dir") if sib_cfg.get("projection_dir") else "")
        sys_d = (_validate_rel_subpath(str(sib_cfg["system_dir"]).strip(), "sibling_system_dir") if sib_cfg.get("system_dir") else "")
        if lay_p.is_file() and not is_link_or_junction(lay_p):
            try:
                from .schema import parse_yaml_text

                ld = parse_yaml_text(lay_p.read_text("utf-8-sig"))
                if isinstance(ld, Mapping):
                    if ld.get("system_dir"):
                        sys_d = _validate_rel_subpath(str(ld["system_dir"]).strip(), "sibling_system_dir")
                    if isinstance(ld.get("zones"), Mapping):
                        for zk, zv in ld["zones"].items():
                            if isinstance(zv, Mapping) and zv.get("kind") == "projection" and not zv.get("path_glob"):
                                idx_d = _validate_rel_subpath(str(zk).strip(), "sibling_projection_dir")
                                break
            except (OSError, KernelError, ValueError):
                pass
        return idx_d, sys_d

    def _write_declarative_views(self, cards: Mapping[str, CardRecord]) -> Dict[str, Any]:
        for sp in self.objects.values():
            sb = sp.get("status_buckets")
            if isinstance(sb, Mapping) and str(sp.get("dir") or "").strip("/"):
                for b in dict.fromkeys(str(v).strip("/") for v in sb.values() if str(v).strip("/")):
                    (self.scope_root / str(sp["dir"]).strip("/") / b).mkdir(parents=True, exist_ok=True)
        vcfg = self.cfg.get("views") if isinstance(self.cfg.get("views"), Mapping) else {}
        info: Dict[str, Any] = {}
        vsha_f = self.scope_root / self.system_dir_name / "state/view-shas.json"
        vshas: Dict[str, str] = {str(k): str(v) for k, v in _read_json_obj(vsha_f).items()}
        vshas_dirty = False
        skipped_views: List[str] = []

        def _write_view_safe(vrel: str, content: str) -> bool:
            nonlocal vshas_dirty
            vp = assert_within_fence(self.scope_root, self.scope_root / vrel)
            out_txt = content
            if vp.is_file() and vrel in vshas:
                live_txt = vp.read_text("utf-8-sig")
                if sha256_16(live_txt) != vshas[vrel]:
                    ms, me = "<!-- gewu:managed:start -->", "<!-- gewu:managed:end -->"
                    if vrel.endswith(".md") and ms in live_txt and me in live_txt and live_txt.find(ms) < live_txt.find(me):
                        i0, i1 = live_txt.find(ms) + len(ms), live_txt.find(me)
                        out_txt = f"{live_txt[:i0]}\n{content.strip()}\n{live_txt[i1:]}"
                    elif vrel.endswith(".base"):
                        try:
                            lo, no = json.loads(live_txt), json.loads(content)
                            if isinstance(lo, dict) and isinstance(no, dict) and lo.get("filters") == no.get("filters"):
                                out_txt = json.dumps({**no, **{k: lo[k] for k in ("properties", "views", "formulas") if k in lo}}, ensure_ascii=False, indent=2) + "\n"
                            else: skipped_views.append(vrel); return False
                        except (ValueError, TypeError): skipped_views.append(vrel); return False
                    else: skipped_views.append(vrel); return False
            atomic_write_text(vp, out_txt)
            nvs = sha256_16(out_txt)
            if vshas.get(vrel) != nvs:
                vshas[vrel] = nvs
                vshas_dirty = True
            return True

        if isinstance(vcfg.get("root_index"), Mapping):
            ri = vcfg["root_index"]
            rfile = str(ri.get("file") or "INDEX.md").strip()
            if _write_view_safe(rfile, self._render_root_index(ri, cards)):
                info["index_updated"] = True
        for b_it in vcfg.get("bases") or []:
            if not isinstance(b_it, Mapping) or not b_it.get("file") or not isinstance(b_it.get("spec"), Mapping):
                continue
            bfn = str(b_it["file"]).strip()
            kb = self._render_view_base_json(b_it["spec"])
            if self.projection_dir_name:
                if _write_view_safe(f"{self.projection_dir_name}/{bfn}", kb):
                    info["kanban_updated"] = True
            for sib in b_it.get("sync_to_sibling_volumes") or []:
                if not isinstance(sib, Mapping): continue
                rkey_s = str(sib.get("report_key") or "sibling_synced")
                vsuf = str(sib.get("volume_suffix") or "").strip()
                synced = False
                if (
                    vsuf
                    and "/" not in vsuf
                    and "\\" not in vsuf
                    and ".." not in vsuf
                    and not self.ipc_mode
                    and self.mount_mode == "rw"
                    and os.environ.get("GEWU_ISOLATION_TIER", "").strip().lower() not in ("tier2", "tier3")
                    and "_rehearsals" not in self.scope_root.parts
                    and "_shadows" not in self.scope_root.parts
                ):
                    pvol = self.volumes_root / vsuf
                    if pvol.is_dir() and not is_link_or_junction(pvol):
                        try:
                            pp = assert_within_fence(pvol, pvol / self.scope_id)
                            if pp.is_dir() and os.access(pp, os.W_OK):
                                sib_idx, sib_sys = self._sibling_layout_dirs(vsuf, sib)
                                if sib_idx and sib_sys:
                                    with scope_write_lock(pp, sib_sys):
                                        atomic_write_text(assert_within_fence(pp, pp / f"{sib_idx}/{bfn}"), kb)
                                    synced = True
                        except (KernelError, OSError):
                            pass
                info[rkey_s] = synced
        if vshas_dirty:
            atomic_write_text(vsha_f, json.dumps(vshas, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        if skipped_views:
            info["skipped_human_views"] = skipped_views
        return info

    def search_corpus(
        self, query: str = "", *, terms_arg: str = "", mode: str = "default", target_id: str = "",
        obj_type: str = "", zone: str = "", statuses: Optional[Set[str]] = None,
        where_kv: Optional[Mapping[str, Any]] = None, include_drafts: bool = False,
        include_source: bool = False, top_k: int = 8, offset: int = 0,
        cards: Optional[Mapping[str, CardRecord]] = None,
    ) -> Dict[str, Any]:
        md = str(mode or "default").strip().lower()
        if md not in ("default", "locate", "deep", "get", "grep"):
            raise KernelError("E_INVALID_SEARCH_MODE", f"不支持的 search 模式 '{md}'（可选：default | locate | deep | get | grep）")
        live = cards if cards is not None else self.scan_cards()
        did = str(self.cfg["domain_id"])
        entries: Dict[str, Dict[str, Any]] = {}
        resolver: Dict[str, str] = {}
        indexed_parents: List[str] = []
        skipped_drafts = 0

        def _reg(key: str, ek: str) -> None:
            ks = str(key or "").strip()
            if ks and ks not in resolver: resolver[ks] = ek

        for cid in sorted(live):
            c = live[cid]
            sp = self.objects.get(c.object_type) or {}
            si = sp.get("subitem_index") if isinstance(sp.get("subitem_index"), Mapping) else None
            att_map = sp.get("attachments") if isinstance(sp.get("attachments"), Mapping) else {}
            att_idx = self._load_json_sidecars(c.object_type, c.id, c.meta, card_rel=c.rel_path) if (si or att_map) else {}
            sl_slot = str(si.get("slot") or "").strip() if si else ""
            idx_obj = att_idx.get(sl_slot) if sl_slot else None
            items_k = str((si or {}).get("items_key") or "items")
            sub_list = idx_obj.get(items_k) if isinstance(idx_obj, Mapping) else None
            has_subitems = isinstance(sub_list, list) and len(sub_list) > 0
            if has_subitems:
                indexed_parents.append(c.id)
                if c.status not in COLD_STATUSES or (statuses is not None and c.status in statuses):
                    id_k, sha_k, txt_k = str((si or {}).get("id_key") or "id"), str((si or {}).get("sha_key") or "sha16"), str((si or {}).get("text_key") or "text")
                    ttl_k, sum_k = str((si or {}).get("title_key") or "title"), str((si or {}).get("summary_key") or "summary")
                    stem_tmpl = str((si or {}).get("target_stem_template") or "{card_id}-{sub_id}")
                    scfg = att_map.get(sl_slot) if isinstance(att_map, Mapping) else None
                    szone = str((si or {}).get("search_zone") or (scfg.get("search_zone") if isinstance(scfg, Mapping) else "") or sl_slot.split("_", 1)[0] or "subitems").strip().lower()
                    rel_sl = ""
                    if isinstance(scfg, Mapping) and scfg.get("path"):
                        rel_sl, _ = expand_attachment_path(self.scope_root, select_attachment_tmpl(scfg, c.meta, self.dicts), c.id, c.meta, card_rel=c.rel_path, partition_dir=str(sp.get("dir") or ""), status_bucket=self._status_bucket(sp, c.status), strict=False)
                    for s_it in sub_list:
                        if not isinstance(s_it, Mapping): continue
                        sub_id = str(s_it.get(id_k) or "").strip().lstrip("#")
                        if not sub_id: continue
                        fid = f"{c.id}#{sub_id}"
                        st_id = stem_tmpl.replace("{card_id}", c.id).replace("{sub_id}", sub_id)
                        sttl = str(s_it.get(ttl_k) or s_it.get("title") or "").strip()
                        vrel = f"{rel_sl}/{st_id}.md" if (rel_sl and (self.scope_root / rel_sl / f"{st_id}.md").is_file()) else (f"{rel_sl}#{sub_id}" if rel_sl else f"{c.rel_path}#{sub_id}")
                        ek = f"sub:{fid}"
                        entries[ek] = {
                            "id": fid, "stem": st_id, "source_id": c.id, "zone": szone, "entry_kind": "subitem",
                            "object_type": c.object_type, "status": c.status, "title": f"{fid} · {sttl}" if sttl else f"{fid} · {c.title}",
                            "summary": str(s_it.get(sum_k) or "").strip(), "sha16": str(s_it.get(sha_k) or ""),
                            "first_line": s_it.get("first"), "last_line": s_it.get("last"), "rel_path": vrel,
                            "uri": f"vol://{did}/{self.scope_id}/{vrel}", "tags": [str(t) for t in (c.meta.get("tags") or []) if str(t).strip()],
                            "aliases": [st_id, sub_id], "out_links": [c.id], "body": str(s_it.get(txt_k) or ""), "meta": c.meta,
                        }
                        _reg(fid, ek); _reg(st_id, ek)
            if isinstance(att_map, Mapping) and (c.status not in COLD_STATUSES or (statuses is not None and c.status in statuses)):
                for sname, scfg in att_map.items():
                    if sname == sl_slot or not isinstance(scfg, Mapping) or str(scfg.get("kind") or "") != "dir" or not scfg.get("path"): continue
                    aexts = {str(x).lower() for x in (scfg.get("allowed_exts") or ())}
                    if not scfg.get("search_zone") and aexts and ".md" not in aexts: continue
                    fzone = str(scfg.get("search_zone") or sname.split("_", 1)[0] or "companions").strip().lower()
                    _, fp_d = expand_attachment_path(self.scope_root, select_attachment_tmpl(scfg, c.meta, self.dicts), c.id, c.meta, card_rel=c.rel_path, partition_dir=str(sp.get("dir") or ""), status_bucket=self._status_bucket(sp, c.status), strict=False)
                    if fp_d is None or not fp_d.is_dir() or is_link_or_junction(fp_d): continue
                    nf_k = str(scfg.get("name_field") or "name").strip()
                    for md_p in sorted(fp_d.glob("*.md")):
                        if not md_p.is_file() or is_link_or_junction(md_p) or md_p.name.startswith("."): continue
                        raw_f = md_p.read_text("utf-8", errors="replace")
                        try: fm_f, bd_f, _ = parse_card_markdown(raw_f) if raw_f.lstrip().startswith("---\n") else ({}, raw_f, "")
                        except CodecError: fm_f, bd_f = {}, raw_f
                        comp_id = str(fm_f.get("id") or f"{c.id}#{md_p.stem}").strip()
                        frel = md_p.relative_to(self.scope_root).as_posix()
                        ek_f = f"comp:{frel}"
                        entries[ek_f] = {
                            "id": comp_id, "stem": md_p.stem, "source_id": c.id, "zone": fzone, "entry_kind": "companion",
                            "object_type": c.object_type, "status": c.status, "title": str(fm_f.get("title") or md_p.stem),
                            "summary": str(fm_f.get("summary") or ""), "sha16": sha256_16(bd_f), "rel_path": frel,
                            "uri": f"vol://{did}/{self.scope_id}/{frel}", "tags": [str(t) for t in (fm_f.get("tags") or []) if str(t).strip()],
                            "aliases": [x for x in (md_p.stem, str(fm_f.get(nf_k) or "")) if x], "out_links": [c.id], "body": bd_f.strip(),
                            "meta": {**c.meta, **fm_f},
                        }
                        _reg(comp_id, ek_f); _reg(md_p.stem, ek_f)
            if has_subitems and not include_source: continue
            if statuses is not None:
                if c.status not in statuses: continue
            else:
                if c.status in COLD_STATUSES: continue
                if (not has_subitems) and (not include_drafts):
                    decl_settled = [str(x) for x in (sp.get("settled_statuses") or ()) if str(x) and str(x) not in COLD_STATUSES]
                    act_sts = [str(x) for x in (sp.get("statuses") or ()) if str(x) and str(x) not in COLD_STATUSES]
                    settled_set = set(decl_settled) if decl_settled else (set(act_sts[1:]) if (len(act_sts) >= 2 and sp.get("transitions")) else set(act_sts))
                    if settled_set and c.status not in settled_set:
                        skipped_drafts += 1; continue
            m_abs = re.search(r"(?m)^>\s*\[![A-Za-z]+\]-?\s*(.+)$", c.body)
            csum = str(c.meta.get("summary") or (m_abs.group(1).strip() if m_abs else ""))
            outs = [str(u).strip() for u in (c.meta.get("upstream_ids") or []) if str(u).strip()] + [w.target_token for w in c.wikilinks if w.target_token]
            ek_c = f"card:{c.id}"
            entries[ek_c] = {
                "id": c.id, "stem": PurePosixPath(c.rel_path).stem, "source_id": "", "zone": "cards", "entry_kind": "card",
                "object_type": c.object_type, "status": c.status, "title": c.title, "summary": csum, "sha16": c.body_sha256,
                "rel_path": c.rel_path, "uri": f"vol://{did}/{self.scope_id}/{c.rel_path}",
                "tags": [str(t) for t in (c.meta.get("tags") or []) if str(t).strip()],
                "aliases": [PurePosixPath(c.rel_path).stem], "out_links": list(dict.fromkeys(outs)), "body": c.body, "meta": c.meta,
            }
            _reg(c.id, ek_c); _reg(PurePosixPath(c.rel_path).stem, ek_c)

        parent_set = set(indexed_parents)
        if md == "get":
            toks = [x.strip() for x in str(target_id or query or "").split(",") if x.strip()]
            if not toks: raise KernelError("E_MISSING_ID", "search --mode get 须通过 --id 指定目标子项或卡片编号")
            got, miss = [], []
            for tk in toks:
                ek_hit = resolver.get(tk)
                if not ek_hit and tk in parent_set and not include_source:
                    raise KernelError("E_SUBITEM_PARENT_EXCLUDED", f"对象 {tk} 已挂载子项索引，默认检索仅面向子项与已定案卡片；请指定子项编号或显式传 --include-source")
                if not ek_hit or ek_hit not in entries: miss.append(tk); continue
                d = entries[ek_hit]
                got.append({k: d[k] for k in ("id", "zone", "entry_kind", "object_type", "status", "title", "summary", "sha16", "uri", "source_id", "body") if k in d and (d[k] != "" or k in ("body", "status"))} | ({k: d[k] for k in ("first_line", "last_line") if d.get(k) is not None}))
            if miss and not got: raise KernelError("E_CARD_NOT_FOUND", f"未找到匹配记录：{', '.join(miss)}")
            return {"mode": "get", "items": got, "missing": miss, "excluded_indexed_parents": indexed_parents, "skipped_draft_cards": skipped_drafts}

        avail_zones = {d["zone"] for d in entries.values()}
        want_zones = {z.strip().lower() for z in str(zone or "").split(",") if z.strip()}
        want_types: Set[str] = set()
        for rt in (t.strip() for t in str(obj_type or "").split(",") if t.strip()):
            rtl = rt.lower()
            if rtl not in self.alias_to_type and rtl in avail_zones: want_zones.add(rtl)
            else: want_types.add(self.alias_to_type.get(rtl, rtl))

        def _match_entry(d: Mapping[str, Any]) -> bool:
            if want_zones and d["zone"] not in want_zones: return False
            if want_types and d["object_type"] not in want_types and d["entry_kind"] not in want_types: return False
            if statuses is not None and d["status"] not in statuses: return False
            if where_kv:
                m = d.get("meta") or {}
                for wk, wv in where_kv.items():
                    mv = d.get(wk, m.get(wk))
                    if isinstance(mv, list):
                        if str(wv) not in [str(x) for x in mv]: return False
                    elif isinstance(mv, bool):
                        if (str(wv).lower() in ("true", "1")) != mv: return False
                    elif str(mv if mv is not None else "") != str(wv): return False
            return True

        scoped = {ek: d for ek, d in entries.items() if _match_entry(d)}
        off, lim = max(0, int(offset)), max(1, int(top_k))
        if md == "grep":
            pat = str(query or terms_arg or "").strip()
            if not pat: raise KernelError("E_MISSING_SEARCH_QUERY", "search --mode grep 须提供 --q <匹配词>")
            pl, ghits = pat.lower(), []
            for ek in sorted(scoped):
                d = scoped[ek]
                mlns = [{"line": idx_l, "text": ln[:240]} for idx_l, ln in enumerate(d["body"].splitlines(), 1) if pl in ln.lower()]
                if mlns or pl in d["title"].lower() or pl in d["summary"].lower():
                    ghits.append({"id": d["id"], "zone": d["zone"], "object_type": d["object_type"], "status": d["status"], "title": d["title"], "uri": d["uri"], **({"source_id": d["source_id"]} if d["source_id"] else {}), "match_count": len(mlns), "matched_lines": mlns[:6]})
            page = ghits[off : off + lim]
            return {"mode": "grep", "hits": page, "count": len(page), "offset": off, "total_matches": len(ghits), "truncated": len(ghits) > off + len(page), "excluded_indexed_parents": indexed_parents, "skipped_draft_cards": skipped_drafts}

        raw_q = f"{terms_arg} {query}".strip() if terms_arg.strip() else str(query or "").strip()
        if not raw_q:
            if not (want_zones or want_types or where_kv or statuses):
                raise KernelError("E_MISSING_SEARCH_QUERY", "search 须提供 --q <检索词>（或配合 --zone / --type 浏览）")
            bhits = [{"id": d["id"], "zone": d["zone"], "object_type": d["object_type"], "status": d["status"], "title": d["title"], "summary": d["summary"][:200], "sha16": d["sha16"], "uri": d["uri"], **({"source_id": d["source_id"]} if d["source_id"] else {})} for _, d in sorted(scoped.items(), key=lambda kv: (kv[1]["zone"], kv[1]["id"]))]
            page = bhits[off : off + lim]
            return {"mode": md, "hits": page, "count": len(page), "offset": off, "total_matches": len(bhits), "truncated": len(bhits) > off + len(page), "excluded_indexed_parents": indexed_parents, "skipped_draft_cards": skipped_drafts}

        phrases: List[str] = []
        rest_q = re.sub(r'"([^"]+)"', lambda m: (phrases.append(m.group(1).strip()) or " ") if any(ch.isalnum() for ch in m.group(1)) else " ", raw_q)
        base_terms = phrases + [t.strip() for t in re.split(r"[,;\s，；、]+", rest_q) if t.strip() and any(ch.isalnum() for ch in t)]
        tweights: Dict[str, float] = {}
        for bt in base_terms:
            btl = bt.lower(); tweights[btl] = max(tweights.get(btl, 0.0), 1.0)
            for cjk in re.findall(r"[\u4e00-\u9fff]{3,}", btl):
                for gi in range(len(cjk) - 1): tweights.setdefault(cjk[gi : gi + 2], 0.35)

        in_links: Dict[str, Set[str]] = {ek: set() for ek in entries}
        for ek, d in entries.items():
            for lk in d["out_links"]:
                tgt = resolver.get(lk) or resolver.get(lk.split("#", 1)[0].strip())
                if tgt and tgt != ek and tgt in in_links: in_links[tgt].add(ek)

        fweights, kboost = {"title": 8.0, "id": 6.0, "summary": 3.0, "tags": 2.0, "body": 1.0}, {"card": 1.12, "subitem": 1.06, "companion": 0.98}
        fmap, lens, df, tf_m = {}, {}, {t: 0 for t in tweights}, {}
        for ek, d in scoped.items():
            fm = {"title": d["title"].lower(), "id": f"{d['id']} {' '.join(d['aliases'])}".lower(), "summary": d["summary"].lower(), "tags": " ".join(d["tags"]).lower(), "body": d["body"].lower()}
            fmap[ek], lens[ek] = fm, max(1, sum(len(v) for v in fm.values()))
            tf = {t: fr for t, tw in tweights.items() if (fr := tw * sum(w * fm[fk].count(t) for fk, w in fweights.items() if fm[fk])) > 0}
            for t in tf: df[t] += 1
            if tf: tf_m[ek] = tf

        n_docs, avgdl = max(1, len(scoped)), ((sum(lens.values()) / max(1, len(scoped))) if lens else 1.0)
        scored: List[Tuple[float, str]] = []
        for ek, tf in tf_m.items():
            bm = sum(math.log(1.0 + (n_docs - df[t] + 0.5) / (df[t] + 0.5)) * (f * 2.2) / (f + 1.2 * (0.25 + 0.75 * lens[ek] / avgdl)) for t, f in tf.items())
            if bm > 0:
                scored.append((bm * kboost.get(scoped[ek]["entry_kind"], 1.0) * (1.0 + 0.18 * math.log(1.0 + len(in_links.get(ek, set())))), ek))
        scored.sort(key=lambda x: (-x[0], scoped[x[1]]["id"]))
        mx, p_cap = (scored[0][0] if scored else 1.0), (0 if md == "locate" else (1400 if md == "deep" else 600))
        q_terms = [t for t, w in tweights.items() if w >= 1.0] or list(tweights.keys())
        hits_out: List[Dict[str, Any]] = []
        for sc_val, ek in scored[off : off + lim]:
            d = scoped[ek]
            item: Dict[str, Any] = {
                "id": d["id"], "zone": d["zone"], "entry_kind": d["entry_kind"], "object_type": d["object_type"],
                "status": d["status"], "title": d["title"], "score": round((sc_val / mx) * 100.0, 2), "sha16": d["sha16"],
                "uri": d["uri"], **({"source_id": d["source_id"]} if d["source_id"] else {}),
                **({"first_line": d["first_line"], "last_line": d["last_line"]} if d.get("first_line") is not None else {}),
            }
            if d["summary"]: item["summary"] = d["summary"][:240]
            if p_cap > 0 and d["body"].strip():
                paras = [p.strip() for p in re.split(r"\n\s*\n", d["body"]) if p.strip()] or [d["body"].strip()]
                best_p = d["body"].strip() if d["entry_kind"] == "subitem" and len(d["body"]) <= p_cap else max(paras, key=lambda p: sum((3 if w >= 1.0 else 1) * p.lower().count(t) for t, w in tweights.items()))
                item["snippet"] = best_p if len(best_p) <= p_cap else (best_p[:p_cap].rstrip() + "…")
                item["snippet_truncated"] = len(best_p) > p_cap
            if md == "deep":
                item["in_links"] = [entries[nb]["id"] for nb in sorted(in_links.get(ek, set())) if nb in entries][:6]
                item["out_links"] = list(d["out_links"])[:6]
            hits_out.append(item)
        return {"mode": md, "query": raw_q, "terms": q_terms, "hits": hits_out, "count": len(hits_out), "offset": off, "total_matches": len(scored), "truncated": len(scored) > off + len(hits_out), "excluded_indexed_parents": indexed_parents, "skipped_draft_cards": skipped_drafts}

    def sweep_state_archives(
        self,
        *,
        archive_after_days: int = 7,
        purge_archive_after_days: int = 30,
        now_dt: Optional[datetime] = None,
        cards: Optional[Mapping[str, CardRecord]] = None,
    ) -> Dict[str, Any]:
        nv = now_dt or datetime.now(timezone.utc)
        moved: List[str] = []
        held: List[str] = []
        held_ref: List[str] = []
        purged: List[str] = []
        upds: Dict[str, Tuple[Dict[str, Any], str, str, str]] = {}
        dirty = False
        apol = (self.cfg.get("layout") or {}).get("archive_policy") or {}
        hold_fv: Dict[str, Set[str]] = {str(k): {str(x) for x in v} for k,
            v in (apol.get("hold_field_values") or {}).items() if isinstance(v, list)}
        src_bkt = _validate_rel_subpath(str(apol.get("source_bucket") or "closed").strip(), "archive_policy.source_bucket")
        tgt_bkt = _validate_rel_subpath(str(apol.get("target_bucket") or "archive").strip(), "archive_policy.target_bucket")
        rk, lk = self._purged_receipt_keys()
        pp = assert_within_fence(self.scope_root, self.scope_root / self.system_dir_name / "state/purged-receipts.json")
        plg: Dict[str, Any] = _read_state_json(pp) or {"schema": "gewu.purged-receipts/v2", rk: {}}
        if not isinstance(plg.get(rk), dict):
            plg[rk] = dict(plg[lk]) if (lk and isinstance(plg.get(lk), dict)) else {}
        if lk and lk != rk and lk in plg:
            plg.pop(lk, None)

        live_cards = cards if cards is not None else self.scan_cards()
        ref_ids: Set[str] = set()
        for o in live_cards.values():
            osp = self.objects.get(o.object_type) or {}
            if o.status not in TERMINAL_REUSE_STATUSES or (osp.get("role") == "package" and o.status not in (COLD_STATUSES | {"cancelled"})):
                ocf = str(osp.get("citation_field") or "").strip()
                for fn in dict.fromkeys(("upstream_ids", "constraint_ids", "member_ids", *package_member_fields(osp), *([ocf] if ocf else ()))):
                    for r in o.meta.get(fn) or []:
                        rt = str(r).split("#", 1)[0].strip()
                        ref_ids.add(rt)
                        rm = CARD_STEM_PREFIX_RE.match(rt)
                        if rm:
                            ref_ids.add(rm.group(1))
                for wl in o.wikilinks:
                    ref_ids.add(wl.target_token)
                    wm = CARD_STEM_PREFIX_RE.match(wl.target_token)
                    if wm:
                        ref_ids.add(wm.group(1))

        for ot, sp in self.objects.items():
            rd = str(sp.get("dir") or "").strip("/")
            sb_vals = {str(v).strip("/") for v in ((sp.get("status_buckets") or {}).values())}
            if not rd or src_bkt not in sb_vals or tgt_bkt not in sb_vals: continue
            cr = assert_within_fence(self.scope_root, self.scope_root / rd)
            cd, ad = cr / src_bkt, cr / tgt_bkt
            ad.mkdir(parents=True, exist_ok=True)
            ro = self._field_order(ot)
            asec = str(sp.get("append_section") or "").strip()

            for mp in sorted(cd.glob("*.md")) if cd.is_dir() else []:
                if mp.name.startswith(".") or is_link_or_junction(mp): continue
                m, cb, ft = self._parse_md(mp, self._read_md(mp))
                pm_c = CARD_STEM_PREFIX_RE.match(mp.stem)
                cid = str(m.get("id") or (pm_c.group(1) if pm_c else mp.stem))
                cdt = _p_iso(str(m.get("closed_at") or m.get("updated_at") or ""))
                if m.get("frozen_by_package") or cdt is None or (nv - cdt) <= timedelta(days=archive_after_days):
                    continue
                if any(str(m.get(hk) or "") in hvs for hk, hvs in hold_fv.items()):
                    held.append(cid)
                    continue
                ns = nv.strftime("%Y-%m-%dT%H:%M:%SZ")
                m.update({"final_status": str(m.get("status") or "done"), "status": "archived", "archived": True, "archived_at": ns, "updated_at": ns})
                nb = _append_sec_entry(cb, asec, "ArchiveSweeper", f"{archive_after_days}天冷归档", f"迁入 `{rd}/{tgt_bkt}/`。", ns) if asec else cb
                nsha = m["body_sha256"] = sha256_16(nb)
                atomic_write_text(assert_within_fence(ad, ad / mp.name), serialize_card_markdown(m, nb, auto_footer=ft, extra_field_order=ro))
                mp.unlink()
                moved.append(cid)
                upds[cid] = (m, nb, nsha, f"{rd}/{tgt_bkt}/{mp.name}")

            for mp in sorted(ad.glob("*.md")) if ad.is_dir() else []:
                if mp.name.startswith(".") or is_link_or_junction(mp): continue
                m, _, _ = self._parse_md(mp, self._read_md(mp))
                pm_a = CARD_STEM_PREFIX_RE.match(mp.stem)
                cid = str(m.get("id") or (pm_a.group(1) if pm_a else mp.stem))
                cdt = _p_iso(str(m.get("closed_at") or m.get("archived_at") or m.get("updated_at") or ""))
                if m.get("frozen_by_package") or cdt is None or (nv - cdt) <= timedelta(days=purge_archive_after_days):
                    continue
                if any(str(m.get(hk) or "") in hvs for hk, hvs in hold_fv.items()):
                    if cid not in held:
                        held.append(cid)
                    continue
                # Check references by ID, stem, uid, and all aliases to avoid purging referenced archived cards.
                cand_toks = {cid, mp.stem, *([str(m["uid"])] if m.get("uid") else ()), *(str(al) for al in (m.get("aliases") or []) if str(al))}
                if sp.get("role") == "package" or bool(sp.get("permanent_retirement")) or bool(cand_toks & ref_ids):
                    held_ref.append(cid)
                    continue
                skip_keys = {"body_sha256", "upstream_snapshots", "sidecar_shas", "frozen_by_package", "review_round", "updated_at", "final_status", "archived"}
                plg[rk][cid] = {
                    **{rk_m: rv for rk_m, rv in m.items() if rk_m not in skip_keys and not isinstance(rv, (list, dict))},
                    "id": cid, "object_type": str(m.get("object_type") or ot), "scope": self.scope_id,
                    "status": str(m.get("final_status") or "done"), "bucket": "purged", "purged": True,
                    "title": str(m.get("title") or ""), "created_by": str(m.get("created_by") or ""),
                    "purged_at": nv.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                dirty = True
                purged.append((cid, mp))  # type: ignore[arg-type]

        if dirty:
            atomic_write_text(pp, json.dumps(plg, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        done_purged: List[str] = []
        for cid_p, mp_p in purged:  # type: ignore[misc]
            mp_p.unlink()
            done_purged.append(cid_p)
        return {"moved_to_archive": moved, "held_unreviewed": held, "held_referenced": held_ref, "purged_from_archive": done_purged, "archived_updates": upds}


def _p_iso(raw: str) -> Optional[datetime]:
    s = str(raw or "").strip()
    if not s: return None
    try:
        dt = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith("Z") else s)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except ValueError:
        return None


def _append_sec_entry(body: str, append_section: str, actor: str, tag: str, detail: str, now: str) -> str:
    ent = f"### {now} · {actor} · {tag}\n\n{detail.strip() or tag}\n"
    sre = _append_sec_re(append_section)
    has_sec = (sre is not None and bool(sre.search(body))) or (append_section in body)
    if has_sec: return f"{body.rstrip()}\n\n{ent}"
    sep = "\n\n" if body.rstrip() else ""
    return f"{body.rstrip()}{sep}{append_section}\n\n{ent}"


def _replace_section(body: str, hq: str, nsb: str) -> str:
    """Replace a Markdown section body outside fenced code blocks; respect explicit heading level if given."""
    clean, footer = split_auto_footer(body)
    lines = clean.split("\n")
    tgt = hq.strip()
    hm0 = re.match(r"^(#{1,6})\s+(.+)$", tgt)
    want_lvl = len(hm0.group(1)) if hm0 else 0
    qt = hm0.group(2).strip() if hm0 else tgt

    hdrs: List[Tuple[int, int, str]] = []
    for lno, line, is_delim, in_fence, _ in iter_markdown_lines(clean):
        if is_delim or in_fence: continue
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if m:
            hdrs.append((lno - 1, len(m.group(1)), m.group(2).strip()))

    hit = None
    for pos, (line_i, lvl, text) in enumerate(hdrs):
        if want_lvl > 0:
            if lines[line_i].strip() == tgt or (lvl == want_lvl and text == qt):
                hit = (pos, (line_i, lvl))
                break
        elif lines[line_i].strip() == tgt or text == qt:
            hit = (pos, (line_i, lvl))
            break
    if hit is None: raise KernelError("E_SECTION_NOT_FOUND", f"未找到章节标题 '{hq}'")
    hp, (sidx, tlvl) = hit
    eidx = next((ni for ni, nlv, _ in hdrs[hp + 1 :] if nlv <= tlvl), len(lines))
    if nsb.lstrip().startswith("#"):
        rep = [nsb.strip()]
    elif nsb.strip():
        rep = [lines[sidx], "", nsb.strip()]
    else:
        rep = [lines[sidx]]
    reb = "\n".join([*lines[:sidx], *rep, "", *lines[eidx:]]).strip() + "\n"
    return (reb.rstrip() + "\n\n" + footer + "\n") if footer else reb
GENESIS_PREV_HASH = "0" * 16
_DEVLOG_TRAILER_RE = re.compile(r"^Gewu-Devlog-Head:\s*([^:\s]+):(\d+):([0-9a-f]{16})\s*$")


def _read_devlog_raw_lines(lf: Path) -> List[str]:
    if is_link_or_junction(lf):
        raise KernelError("E_SYMLINK_REFUSED", "devlog.jsonl 禁止符号链接", halt=True)
    if not lf.is_file():
        return []
    return [ln for ln in lf.read_text("utf-8-sig").replace("\r\n", "\n").split("\n") if ln.strip()]


def read_devlog_head(sroot: Path, sdir: str) -> Dict[str, Any]:
    """Return current devlog chain head summary (seq, head_sha16, prev_hash) for manifest/Git anchoring."""
    lines = _read_devlog_raw_lines(sroot / sdir / "logs/devlog.jsonl")
    if not lines:
        return {"entries": 0, "seq": 0, "head_sha16": GENESIS_PREV_HASH, "prev_hash": GENESIS_PREV_HASH}
    last_raw = lines[-1]
    head_sha = sha256_16(last_raw)
    try:
        obj = json.loads(last_raw)
    except json.JSONDecodeError:
        obj = {}
    if not isinstance(obj, dict):
        obj = {}
    raw_seq = obj.get("seq")
    seq = raw_seq if (isinstance(raw_seq, int) and not isinstance(raw_seq, bool) and raw_seq > 0) else len(lines)
    prev_h = str(obj.get("prev_hash") or (GENESIS_PREV_HASH if len(lines) == 1 else sha256_16(lines[-2])))
    return {"entries": len(lines), "seq": seq, "head_sha16": head_sha, "prev_hash": prev_h}


def append_devlog_record(sroot: Path, sdir: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Atomically append a hash-chained JSONL entry with 1-indexed seq and prev_hash."""
    ld = sroot / sdir / "logs"
    if is_link_or_junction(ld):
        raise KernelError("E_SYMLINK_REFUSED", "日志目录禁止符号链接", halt=True)
    ld.mkdir(parents=True, exist_ok=True)
    lf = ld / "devlog.jsonl"
    if is_link_or_junction(lf):
        raise KernelError("E_SYMLINK_REFUSED", "devlog.jsonl 禁止符号链接", halt=True)
    with file_lock(ld / ".devlog.lock"):
        lines = _read_devlog_raw_lines(lf)
        needs_nl = False
        if lf.is_file() and lf.stat().st_size > 0:
            with lf.open("rb") as rfp:
                rfp.seek(-1, os.SEEK_END)
                needs_nl = rfp.read(1) != b"\n"
        if not lines:
            seq, prev_h = 1, GENESIS_PREV_HASH
        else:
            prev_h = sha256_16(lines[-1])
            seq = len(lines) + 1
        rec = {k: v for k, v in payload.items() if k not in ("seq", "prev_hash")}
        rec["seq"] = seq
        rec["prev_hash"] = prev_h
        raw_line = json.dumps(rec, ensure_ascii=False)
        with lf.open("a", encoding="utf-8") as fp:
            if needs_nl:
                fp.write("\n")
            fp.write(raw_line + "\n")
            fp.flush()
    return {"seq": seq, "prev_hash": prev_h, "entry_sha16": sha256_16(raw_line)}


def verify_devlog_chain(sroot: Path, sdir: str, *, scope_id: str = "", volume_root: Optional[Path] = None) -> Dict[str, Any]:
    """Verify devlog prev_hash/seq continuity and cross-check release manifest + volume Git anchors."""
    lf = sroot / sdir / "logs/devlog.jsonl"
    lines = _read_devlog_raw_lines(lf)
    line_hashes: Dict[int, str] = {}
    chained_cnt = 0
    legacy_cnt = 0
    chain_started = False
    for idx, raw_ln in enumerate(lines, 1):
        try:
            obj = json.loads(raw_ln)
        except json.JSONDecodeError as exc:
            raise KernelError("E_DEVLOG_CHAIN_BROKEN", f"devlog 第 {idx} 行 JSON 损坏：{exc}", halt=True) from exc
        if not isinstance(obj, dict):
            raise KernelError("E_DEVLOG_CHAIN_BROKEN", f"devlog 第 {idx} 行须为 JSON 对象", halt=True)
        has_chain = ("prev_hash" in obj) or ("seq" in obj)
        if chain_started and not ("prev_hash" in obj and "seq" in obj):
            raise KernelError("E_DEVLOG_CHAIN_BROKEN", f"devlog 第 {idx} 行缺失 seq 或 prev_hash 字段", halt=True)
        if has_chain:
            chain_started = True
            chained_cnt += 1
            if "prev_hash" not in obj or "seq" not in obj:
                raise KernelError("E_DEVLOG_CHAIN_BROKEN", f"devlog 第 {idx} 行链式字段不完整", halt=True)
            exp_prev = GENESIS_PREV_HASH if idx == 1 else line_hashes[idx - 1]
            if obj.get("prev_hash") != exp_prev:
                raise KernelError("E_DEVLOG_CHAIN_BROKEN", f"devlog 第 {idx} 行哈希链断裂：期望 prev_hash={exp_prev}，实际={obj.get('prev_hash')!r}", halt=True)
            sv = obj.get("seq")
            if not isinstance(sv, int) or isinstance(sv, bool) or sv != idx:
                raise KernelError("E_DEVLOG_CHAIN_BROKEN", f"devlog 第 {idx} 行序号不连续：期望 seq={idx}，实际={sv!r}", halt=True)
        else:
            legacy_cnt += 1
        line_hashes[idx] = sha256_16(raw_ln)

    manifest_checked = 0
    max_anchored_seq = 0
    if sroot.is_dir() and not is_link_or_junction(sroot):
        mpaths: List[Path] = []
        for pat in (f"{sdir}/releases/*/*/manifest.json", f"{sdir}/release/*/manifest.json", "*/*/release/*/manifest.json", "*/*/*/release/*/manifest.json"):
            mpaths.extend(p for p in sorted(sroot.glob(pat)) if p.is_file() and not is_link_or_junction(p))
        for mp in list(dict.fromkeys(mpaths)):
            mobj = _read_json_obj(mp)
            dh = mobj.get("devlog_head")
            if isinstance(dh, Mapping):
                a_seq = int(dh.get("seq") or dh.get("entries") or 0)
                a_sha = str(dh.get("head_sha16") or "").strip()
                if a_seq > 0 and a_sha:
                    manifest_checked, max_anchored_seq = manifest_checked + 1, max(max_anchored_seq, a_seq)
                    if line_hashes.get(a_seq) != a_sha:
                        raise KernelError("E_DEVLOG_ANCHOR_MISMATCH", f"devlog 与冻结清单锚点不一致（{mp.relative_to(sroot).as_posix()}: seq={a_seq} 期望 {a_sha}，实际 {line_hashes.get(a_seq, 'MISSING')}）", halt=True)

    git_checked = 0
    cand_roots = [volume_root] if volume_root is not None else [sroot, sroot.parent]
    groot = next((r for r in cand_roots if r is not None and (r / ".git").exists() and not is_link_or_junction(r / ".git")), None)
    if groot is not None:
        eff_scopes = sorted({s for s in (scope_id, sroot.name, "singleton" if sroot.resolve() == groot.resolve() else "") if s})
        seen_ga: Set[Tuple[str, int, str]] = set()
        for esc in eff_scopes:
            try:
                proc = subprocess.run(["git", "-C", str(groot), "log", f"--grep=^Gewu-Devlog-Head: {esc}:", "--format=%B%x00", "-n", "50"], capture_output=True, text=True, timeout=5, check=False)
                if proc.returncode == 0 and proc.stdout:
                    for blk in proc.stdout.split("\x00"):
                        for gln in blk.splitlines():
                            m = _DEVLOG_TRAILER_RE.match(gln.strip())
                            if not m or m.group(1) != esc:
                                continue
                            a_seq, a_sha = int(m.group(2)), m.group(3)
                            ak = (m.group(1), a_seq, a_sha)
                            if a_seq > 0 and ak not in seen_ga:
                                seen_ga.add(ak)
                                git_checked, max_anchored_seq = git_checked + 1, max(max_anchored_seq, a_seq)
                                if line_hashes.get(a_seq) != a_sha:
                                    raise KernelError("E_DEVLOG_ANCHOR_MISMATCH", f"devlog 与数据卷 Git 提交锚点不一致（scope={m.group(1)} seq={a_seq} 期望 {a_sha}，实际 {line_hashes.get(a_seq, 'MISSING')}）", halt=True)
            except (OSError, subprocess.SubprocessError):
                pass
    if (manifest_checked > 0 or git_checked > 0) and lines and chained_cnt == 0:
        raise KernelError("E_DEVLOG_CHAIN_BROKEN", "检测到存在外部锚点但 devlog 哈希链字段被全部剥离（疑似降级篡改）", halt=True)
    head = read_devlog_head(sroot, sdir)
    c_status = "empty" if not lines else ("chained_verified" if chained_cnt > 0 else "legacy_unverified")
    return {"chain_valid": True, "chain_status": c_status, "entries": len(lines), "chained_entries": chained_cnt, "legacy_entries": legacy_cnt, "seq": head["seq"], "head_sha16": head["head_sha16"], "manifest_anchors_checked": manifest_checked, "git_anchors_checked": git_checked, "unanchored_tail_entries": max(0, len(lines) - max_anchored_seq)}
