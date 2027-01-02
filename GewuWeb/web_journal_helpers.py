#!/usr/bin/env python3
"""GewuWeb Work Journal (Logseq-Style Outliner) Backend Helpers, Assets & Empty-File Auto-Cleanup Monitor."""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple


def _load_web_submod(cache_name: str, filename: str) -> Any:
    if cache_name in sys.modules:
        return sys.modules[cache_name]
    p = Path(__file__).resolve().parent / filename
    sp = importlib.util.spec_from_file_location(cache_name, str(p))
    if sp is None or sp.loader is None:
        raise ImportError(f"cannot load {filename}")
    m = importlib.util.module_from_spec(sp)
    sys.modules[cache_name] = m
    sp.loader.exec_module(m)
    return m


_APP_BASE = _load_web_submod("_gewu_web_approvals", "web_approvals.py")
globals().update({k: v for k, v in _APP_BASE.__dict__.items() if not k.startswith("__")})


JOURNAL_ROOT_DIR = "工作日志"
JOURNAL_DAILY_SUBDIR = "journals"
JOURNAL_PAGES_SUBDIR = "pages"
JOURNAL_ASSETS_SUBDIR = "assets"

_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"})
_ALLOWED_ASSET_EXTS = _IMAGE_EXTS | frozenset({
    ".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".tsv",
    ".txt", ".md", ".json", ".yaml", ".yml", ".html", ".htm", ".zip",
})

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EMPTY_OUTLINE_LINE_RE = re.compile(
    r"^\s*(?:(?:[-*+]|\d+\.)\s*(?:\[[ xX/\-><?!*i]\])?\s*|#+\s*)$"
)
_TODO_LINE_RE = re.compile(
    r"^(\s*)(?:[-*+]|\d+\.)\s+\[([ xX/\-><?!*i])\]\s*(.*)$"
)
_LIST_ITEM_RE = re.compile(r"^(\s*)(?:[-*+]|\d+\.)(?:\s+(.*))?$")
_WIKILINK_RE = re.compile(r"\[\[([^\[\]\n]+?)\]\]")
_HASHTAG_RE = re.compile(r"(?:^|[\s，。；：、（(])#([A-Za-z0-9_\-\u4e00-\u9fa5]{1,36})")

_WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def local_today_str() -> str:
    return beijing_now_dt().strftime("%Y-%m-%d")


def format_weekday_cn(date_str: str) -> str:
    try:
        dt = _dt.date.fromisoformat(date_str)
        return _WEEKDAY_CN[dt.weekday()]
    except ValueError:
        return ""


def is_journal_markdown_empty(raw_text: str) -> bool:
    """Return True when a journal/page Markdown file has no meaningful text content.

    Treats 0-byte files, whitespace-only files, empty frontmatter, bare headings (`# `),
    and empty outline bullets/checkboxes (`- `, `  - `, `- [ ] `, `- [/] `) as empty.
    """
    if not raw_text:
        return True
    norm = raw_text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
    if not norm.strip():
        return True

    body = norm
    norm_chk = norm if norm.endswith("\n") else (norm + "\n")
    if norm_chk.startswith("---\n"):
        end_idx = norm_chk.find("\n---\n", 4)
        if end_idx >= 0:
            fm_text = norm_chk[4:end_idx]
            body = norm_chk[end_idx + 5 :]
            has_meaningful_fm = False
            for ln in fm_text.splitlines():
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                if ":" in s:
                    k, v = (x.strip() for x in s.split(":", 1))
                    v_clean = v.strip("\"'[] ")
                    if k.lower() not in ("title", "date", "tags", "aliases", "created_at", "updated_at") and v_clean:
                        has_meaningful_fm = True
                        break
                    if k.lower() in ("tags", "aliases") and v_clean:
                        has_meaningful_fm = True
                        break
                elif s.startswith("-") and s[1:].strip().strip("\"'"):
                    has_meaningful_fm = True
                    break
            if (has_meaningful_fm):
                return False

    for ln in body.splitlines():
        s = ln.strip()
        if not s:
            continue
        if _EMPTY_OUTLINE_LINE_RE.match(ln):
            continue
        return False
    return True


def sanitize_page_name(raw_name: str) -> str:
    """Validate and normalize a journal date or topic page name (forbids path traversal, hidden files & slashes)."""
    nm = str(raw_name or "").strip()
    if nm.lower().endswith(".md"):
        nm = nm[:-3].strip()
    nm = re.sub(r"[\r\n\t\x00]+", " ", nm).strip()
    nm = nm.replace("\\", "·").replace("/", "·").strip(". ")
    if not nm or ".." in nm or nm.startswith("."):
        return ""
    return nm[:120]


def _rmdir_if_effectively_empty(dp: Path) -> None:
    if not dp.is_dir() or dp.is_symlink():
        return
    try:
        entries = list(dp.iterdir())
        if len(entries) == 1 and entries[0].name == ".DS_Store" and entries[0].is_file() and not entries[0].is_symlink():
            entries[0].unlink(missing_ok=True)
            entries = []
        if not entries:
            dp.rmdir()
    except OSError:
        pass


def _prune_empty_journal_dirs(droot: Path) -> None:
    jroot = droot / JOURNAL_ROOT_DIR
    if not jroot.exists() or jroot.is_symlink() or not jroot.is_dir():
        return
    adir = jroot / JOURNAL_ASSETS_SUBDIR
    if adir.is_dir() and not adir.is_symlink():
        try:
            for sub_a in list(adir.iterdir()):
                if sub_a.is_dir() and not sub_a.is_symlink():
                    _rmdir_if_effectively_empty(sub_a)
        except OSError:
            pass
        _rmdir_if_effectively_empty(adir)
    for sub in (jroot / JOURNAL_DAILY_SUBDIR, jroot / JOURNAL_PAGES_SUBDIR):
        _rmdir_if_effectively_empty(sub)
    _rmdir_if_effectively_empty(jroot)


_JOURNAL_IO_LOCK = threading.RLock()
_JOURNAL_SWEEP_SEEN: Dict[str, Tuple[int, int]] = {}


def sweep_empty_journal_files(server: Any) -> List[str]:
    """Scan `<data_root>/工作日志` (excluding non-md assets) and auto-delete semantically empty `.md` log files."""
    droot = getattr(server, "data_root", None)
    if not isinstance(droot, Path):
        return []
    droot_res = droot.resolve()
    jroot = droot_res / JOURNAL_ROOT_DIR
    if not jroot.exists() or jroot.is_symlink() or not jroot.is_dir():
        return []
    if droot_res not in jroot.resolve().parents:
        return []

    assets_dir = (jroot / JOURNAL_ASSETS_SUBDIR).resolve()
    deleted_rels: List[str] = []
    seen_now: Set[str] = set()
    with _JOURNAL_IO_LOCK:
        for cur, dnames, fnames in os.walk(jroot, topdown=False, followlinks=False):
            cp = Path(cur)
            if cp.is_symlink():
                continue
            try:
                cp_res = cp.resolve()
            except OSError:
                continue
            # Never auto-delete user-uploaded `.md` attachments placed inside `工作日志/assets/<文档名>/`
            if cp_res == assets_dir or assets_dir in cp_res.parents:
                _rmdir_if_effectively_empty(cp)
                continue
            dnames[:] = [dn for dn in dnames if not dn.startswith(".") and dn != JOURNAL_ASSETS_SUBDIR]
            for fn in fnames:
                if fn.startswith(".") or not fn.lower().endswith(".md"):
                    continue
                fp = cp / fn
                if fp.is_symlink() or not fp.is_file():
                    continue
                try:
                    resolved_fp = fp.resolve()
                    if droot_res not in resolved_fp.parents:
                        continue
                    st = resolved_fp.stat()
                    if st.st_size > 256 * 1024:
                        continue
                    fp_key = str(resolved_fp)
                    fp_sig = (int(st.st_mtime_ns), int(st.st_size))
                    seen_now.add(fp_key)
                    if _JOURNAL_SWEEP_SEEN.get(fp_key) == fp_sig:
                        continue
                    txt = resolved_fp.read_text("utf-8", errors="replace")
                    if is_journal_markdown_empty(txt):
                        rel_p = resolved_fp.relative_to(droot_res).as_posix()
                        resolved_fp.unlink(missing_ok=True)
                        _JOURNAL_SWEEP_SEEN.pop(fp_key, None)
                        deleted_rels.append(rel_p)
                    else:
                        if len(_JOURNAL_SWEEP_SEEN) >= 2048:
                            _JOURNAL_SWEEP_SEEN.clear()
                        _JOURNAL_SWEEP_SEEN[fp_key] = fp_sig
                except OSError:
                    continue
            if cp != jroot:
                _rmdir_if_effectively_empty(cp)

        for old_k in list(_JOURNAL_SWEEP_SEEN.keys()):
            if old_k not in seen_now:
                _JOURNAL_SWEEP_SEEN.pop(old_k, None)
        _prune_empty_journal_dirs(droot_res)

    if deleted_rels and getattr(server, "event_hub", None) is not None:
        for rp in deleted_rels:
            server.event_hub.publish("workbench.file_changed", {"rel_path": rp, "source": "journal_empty_auto_delete", "deleted": True})
        server.event_hub.publish("journal.changed", {"action": "auto_deleted_empty", "deleted_paths": deleted_rels})
    return deleted_rels


def start_journal_empty_watcher(server: Any, interval_sec: float = 15.0) -> Optional[threading.Thread]:
    """Background daemon monitor that auto-deletes emptied journal `.md` files (e.g. from external editors)."""
    stop_evt = getattr(server, "_stop_evt", None)
    if stop_evt is None:
        return None

    def _loop() -> None:
        while not stop_evt.wait(interval_sec):
            try:
                sweep_empty_journal_files(server)
            except Exception:  # noqa: BLE001
                pass

    t = threading.Thread(target=_loop, daemon=True, name="gewu-journal-empty-watcher")
    t.start()
    return t


def _parse_journal_blocks_meta(text: str, source_kind: str, source_name: str, rel_path: str) -> Dict[str, Any]:
    """Extract todo items, [[wikilinks]], #tags, and block count from a journal/page Markdown string."""
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    norm_c = norm if norm.endswith("\n") else (norm + "\n")
    body = norm
    fm_offset = 0
    if norm_c.startswith("---\n"):
        end_fm = norm_c.find("\n---\n", 4)
        if end_fm >= 0:
            body = norm_c[end_fm + 5 :]
            fm_offset = norm_c[: end_fm + 5].count("\n")

    todos: List[Dict[str, Any]] = []
    links: Set[str] = set()
    tags: Set[str] = set()
    block_count = 0
    done_count = 0
    in_fence = False

    lines = body.splitlines()
    for idx, ln in enumerate(lines):
        stripped = ln.strip()
        if stripped.startswith(("```", "~~~")):
            if not in_fence:
                block_count += 1
            in_fence = not in_fence
            continue
        if in_fence or not stripped:
            continue
        block_count += 1

        for m_wl in _WIKILINK_RE.finditer(ln):
            raw_target = m_wl.group(1).split("|", 1)[0].split("#", 1)[0].strip()
            if raw_target:
                links.add(raw_target)
        for m_tg in _HASHTAG_RE.finditer(ln):
            tg = m_tg.group(1).strip()
            if tg and not tg.isdigit():
                tags.add(tg)

        m_td = _TODO_LINE_RE.match(ln)
        if m_td:
            indent_s, marker, rest_txt = m_td.group(1), m_td.group(2), m_td.group(3).strip()
            m_low = marker.lower()
            if m_low == "x":
                done_count += 1
            elif m_low == "-":
                continue
            else:
                state_lbl = "DOING" if marker == "/" else ("WAITING" if marker in ("?", "<") else ("IMPORTANT" if marker == "!" else "TODO"))
                todos.append({
                    "source_kind": source_kind,
                    "source_name": source_name,
                    "rel_path": rel_path,
                    "line_index": fm_offset + idx,
                    "indent": len(indent_s.expandtabs(2)),
                    "marker": marker,
                    "state": state_lbl,
                    "text": rest_txt[:240],
                })

    todos.sort(key=lambda x: (0 if x["state"] == "DOING" else (1 if x["state"] == "IMPORTANT" else 2), x["line_index"]))
    return {
        "todos": todos,
        "todo_open_count": len(todos),
        "todo_doing_count": sum(1 for t in todos if t["state"] == "DOING"),
        "todo_done_count": done_count,
        "links": sorted(links),
        "tags": sorted(tags),
        "block_count": max(1, block_count) if body.strip() else 0,
    }


class WebJournalMixin:
    """HTTP GET/POST handlers, `assets/<文档名>/文件` storage & workspace footprints for Gewu Work Journal."""

    def _is_journal_markdown_empty(self, text: str) -> bool:
        return is_journal_markdown_empty(text)

    def _sweep_empty_journal_files(self) -> List[str]:
        return sweep_empty_journal_files(self.server)

    def _resolve_journal_target(self, kind: str, name: str) -> Tuple[Optional[Path], str, str, str]:
        """Return (resolved_path_or_None, rel_path, clean_kind, clean_name)."""
        droot = self.server.data_root.resolve()
        k = str(kind or "journal").strip().lower()
        if k not in ("journal", "page"):
            return None, "", k, ""
        if k == "journal":
            nm = str(name or "").strip()
            if nm.lower().endswith(".md"):
                nm = nm[:-3]
            if not _DATE_RE.fullmatch(nm):
                return None, "", k, ""
            try:
                _dt.date.fromisoformat(nm)
            except ValueError:
                return None, "", k, ""
            rel_p = f"{JOURNAL_ROOT_DIR}/{JOURNAL_DAILY_SUBDIR}/{nm}.md"
        else:
            nm = sanitize_page_name(name)
            if not nm:
                return None, "", k, ""
            rel_p = f"{JOURNAL_ROOT_DIR}/{JOURNAL_PAGES_SUBDIR}/{nm}.md"

        cur_chk = droot
        for part in Path(rel_p).parts:
            cur_chk = cur_chk / part
            if cur_chk.is_symlink():
                return None, "", k, ""
        resolved = _safe_resolve_under(droot, rel_p, forbid_hidden=True)
        if resolved is None:
            return None, "", k, ""
        return resolved, rel_p, k, nm

    def _list_doc_assets(self, doc_name: str) -> List[Dict[str, Any]]:
        """List attachments & images under `工作日志/assets/<文档名>/`."""
        clean_doc = sanitize_page_name(doc_name)
        if not clean_doc:
            return []
        droot = self.server.data_root.resolve()
        rel_dir = f"{JOURNAL_ROOT_DIR}/{JOURNAL_ASSETS_SUBDIR}/{clean_doc}"
        adir = _safe_resolve_under(droot, rel_dir, forbid_hidden=True)
        if adir is None or not adir.is_dir() or adir.is_symlink():
            return []
        items: List[Dict[str, Any]] = []
        try:
            entries = sorted(adir.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            return []
        for fp in entries:
            if fp.name.startswith(".") or fp.is_symlink() or not fp.is_file():
                continue
            try:
                st = fp.stat()
                rel_p = fp.relative_to(droot).as_posix()
            except (OSError, ValueError):
                continue
            ext = fp.suffix.lower()
            is_img = ext in _IMAGE_EXTS
            rel_from_doc = f"../{JOURNAL_ASSETS_SUBDIR}/{clean_doc}/{fp.name}"
            md_embed = f"![{fp.stem}]({rel_from_doc})" if is_img else f"[📎 {fp.name}]({rel_from_doc})"
            a_mt, _a_mt_ms, _a_ct_ms = extract_file_times(st)
            items.append({
                "name": fp.name,
                "doc_name": clean_doc,
                "rel_path": rel_p,
                "relative_from_doc": rel_from_doc,
                "ext": ext,
                "is_image": is_img,
                "size_bytes": int(st.st_size),
                "mtime": a_mt,
                "mtime_iso": to_beijing_iso(a_mt),
                "markdown": md_embed,
            })
        return items

    def _upload_journal_asset(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """POST /api/journal/upload-asset — save image/attachment to `工作日志/assets/<文档名>/<文件>`."""
        raw_doc = str(body.get("doc_name") or body.get("name") or body.get("date") or "").strip()
        clean_doc = sanitize_page_name(raw_doc)
        fname = str(body.get("filename") or "").strip()
        b64 = str(body.get("content_base64") or "").strip()
        if not clean_doc or not fname or not b64:
            return 400, {"ok": False, "error_code": "E_INVALID_PARAM", "message": "缺少文档名或上传文件参数"}

        safe_name = re.sub(r"[^\w.\-\u4e00-\u9fa5]", "_", Path(fname).name).lstrip(".")
        ext = Path(safe_name).suffix.lower()
        if not safe_name or not ext or ext not in _ALLOWED_ASSET_EXTS:
            return 400, {"ok": False, "error_code": "E_FORBIDDEN_EXT", "message": f"不支持的附件类型：{ext or safe_name}"}

        try:
            raw = base64.b64decode(b64, validate=True)
        except ValueError:
            return 400, {"ok": False, "error_code": "E_INVALID_BASE64", "message": "文件内容 Base64 解码失败"}
        if len(raw) == 0:
            return 400, {"ok": False, "error_code": "E_EMPTY_FILE", "message": "禁止上传 0 字节空附件"}
        if len(raw) > 10 * 1024 * 1024:
            return 413, {"ok": False, "error_code": "E_FILE_TOO_LARGE", "message": "单个附件大小上限为 10MB"}

        droot = self.server.data_root.resolve()
        rel_dir = f"{JOURNAL_ROOT_DIR}/{JOURNAL_ASSETS_SUBDIR}/{clean_doc}"
        # Refuse symlinked ancestors
        cur_chk = droot
        for part in Path(rel_dir).parts:
            cur_chk = cur_chk / part
            if cur_chk.is_symlink():
                return 403, {"ok": False, "error_code": "E_PATH_TRAVERSAL", "message": "拒绝写入符号链接目录"}
        target_dir = (droot / rel_dir).resolve()
        if droot not in target_dir.parents:
            return 403, {"ok": False, "error_code": "E_PATH_TRAVERSAL"}

        incoming_sha = hashlib.sha256(raw).hexdigest()
        stem = Path(safe_name).stem or "asset"
        with _JOURNAL_IO_LOCK:
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                return 500, {"ok": False, "error_code": "E_MKDIR_FAILED", "message": f"创建附件目录失败：{exc}"}

            final_name = safe_name
            seq = 2
            while True:
                cand = target_dir / final_name
                if cand.is_symlink():
                    return 403, {"ok": False, "error_code": "E_PATH_TRAVERSAL"}
                if not cand.exists():
                    dst = cand.resolve()
                    break
                # If exact same content already uploaded under this name, reuse cleanly without duplicating
                try:
                    if cand.is_file() and hashlib.sha256(cand.read_bytes()).hexdigest() == incoming_sha:
                        dst = cand.resolve()
                        break
                except OSError:
                    pass
                final_name = f"{stem}-{seq}{ext}"
                seq += 1
                if seq > 999:
                    final_name = f"{stem}-{incoming_sha[:8]}{ext}"
                    dst = (target_dir / final_name).resolve()
                    break

            if target_dir not in dst.parents:
                return 403, {"ok": False, "error_code": "E_PATH_TRAVERSAL"}

            try:
                fd_a, tmp_a = tempfile.mkstemp(prefix=".asset-", suffix=".tmp", dir=str(target_dir))
                try:
                    with os.fdopen(fd_a, "wb") as afp:
                        afp.write(raw)
                        afp.flush()
                        os.fsync(afp.fileno())
                    os.chmod(tmp_a, 0o644)
                    os.replace(tmp_a, dst)
                except OSError:
                    try:
                        os.unlink(tmp_a)
                    except OSError:
                        pass
                    raise
            except OSError as exc:
                return 500, {"ok": False, "error_code": "E_WRITE_FAILED", "message": f"保存附件失败：{exc}"}

        rel_p = dst.relative_to(droot).as_posix()
        rel_from_doc = f"../{JOURNAL_ASSETS_SUBDIR}/{clean_doc}/{final_name}"
        is_img = ext in _IMAGE_EXTS
        md_embed = f"![{Path(final_name).stem}]({rel_from_doc})" if is_img else f"[📎 {final_name}]({rel_from_doc})"

        if self.server.event_hub is not None:
            self.server.event_hub.publish("workbench.file_changed", {"rel_path": rel_p, "source": "journal_asset_upload"})
            self.server.event_hub.publish("journal.changed", {"action": "asset_uploaded", "doc_name": clean_doc, "rel_path": rel_p})

        return 200, {
            "ok": True,
            "doc_name": clean_doc,
            "filename": final_name,
            "rel_path": rel_p,
            "relative_from_doc": rel_from_doc,
            "is_image": is_img,
            "bytes": len(raw),
            "markdown": md_embed,
            "assets": self._list_doc_assets(clean_doc),
        }

    def _delete_journal_asset(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """POST /api/journal/delete-asset — remove one or unused attachments from `工作日志/assets/<文档名>/` and prune empty dir."""
        raw_doc = str(body.get("doc_name") or "").strip()
        clean_doc = sanitize_page_name(raw_doc)
        cleanup_unused = bool(body.get("cleanup_unused"))
        fname = str(body.get("filename") or "").strip()
        if not clean_doc:
            return 400, {"ok": False, "error_code": "E_INVALID_PARAM", "message": "缺少合法文档名"}

        droot = self.server.data_root.resolve()
        if cleanup_unused:
            doc_kind = "journal" if _DATE_RE.fullmatch(clean_doc) else "page"
            doc_fp, _, _, _ = self._resolve_journal_target(doc_kind, clean_doc)
            doc_txt = doc_fp.read_text("utf-8", errors="replace") if (doc_fp is not None and doc_fp.is_file() and not doc_fp.is_symlink()) else ""
            deleted_list: List[str] = []
            for item in self._list_doc_assets(clean_doc):
                nm = str(item.get("name") or "")
                if nm and nm not in doc_txt:
                    fp_u = _safe_resolve_under(droot, str(item.get("rel_path") or ""), forbid_hidden=True)
                    if fp_u is not None and fp_u.is_file() and not fp_u.is_symlink():
                        try:
                            fp_u.unlink(missing_ok=True)
                            deleted_list.append(str(item["rel_path"]))
                        except OSError:
                            pass
            _prune_empty_journal_dirs(droot)
            if deleted_list and self.server.event_hub is not None:
                self.server.event_hub.publish("journal.changed", {"action": "assets_cleaned", "doc_name": clean_doc, "deleted_paths": deleted_list})
            return 200, {"ok": True, "doc_name": clean_doc, "deleted_paths": deleted_list, "assets": self._list_doc_assets(clean_doc)}

        if not fname or "/" in fname or "\\" in fname or ".." in fname or fname.startswith("."):
            return 400, {"ok": False, "error_code": "E_INVALID_PARAM", "message": "非法的附件路径参数"}

        rel_p = f"{JOURNAL_ROOT_DIR}/{JOURNAL_ASSETS_SUBDIR}/{clean_doc}/{fname}"
        fp = _safe_resolve_under(droot, rel_p, forbid_hidden=True)
        if fp is None or not fp.is_file() or fp.is_symlink():
            return 404, {"ok": False, "error_code": "E_FILE_NOT_FOUND", "message": "未找到该附件文件"}

        try:
            fp.unlink(missing_ok=True)
            _prune_empty_journal_dirs(droot)
        except OSError as exc:
            return 500, {"ok": False, "error_code": "E_DELETE_FAILED", "message": str(exc)}

        if self.server.event_hub is not None:
            self.server.event_hub.publish("workbench.file_changed", {"rel_path": rel_p, "source": "journal_asset_delete", "deleted": True})
            self.server.event_hub.publish("journal.changed", {"action": "asset_deleted", "doc_name": clean_doc, "rel_path": rel_p})

        return 200, {
            "ok": True,
            "doc_name": clean_doc,
            "deleted_rel_path": rel_p,
            "assets": self._list_doc_assets(clean_doc),
        }

    def _iter_existing_journal_files(self) -> Tuple[List[Tuple[str, Path]], List[Tuple[str, Path]]]:
        """Return (daily_files_desc [(YYYY-MM-DD, Path)], page_files_sorted [(title, Path)])."""
        droot = self.server.data_root.resolve()
        jdir = droot / JOURNAL_ROOT_DIR / JOURNAL_DAILY_SUBDIR
        pdir = droot / JOURNAL_ROOT_DIR / JOURNAL_PAGES_SUBDIR
        daily: List[Tuple[str, Path]] = []
        pages: List[Tuple[str, Path]] = []

        if jdir.is_dir() and not jdir.is_symlink():
            for fp in jdir.iterdir():
                if fp.is_symlink() or not fp.is_file() or fp.name.startswith(".") or not fp.name.lower().endswith(".md"):
                    continue
                stem = fp.stem
                if _DATE_RE.fullmatch(stem):
                    daily.append((stem, fp))
        daily.sort(key=lambda x: x[0], reverse=True)

        if pdir.is_dir() and not pdir.is_symlink():
            for fp in pdir.iterdir():
                if fp.is_symlink() or not fp.is_file() or fp.name.startswith(".") or not fp.name.lower().endswith(".md"):
                    continue
                pages.append((fp.stem, fp))
        pages.sort(key=lambda x: x[0].casefold())
        return daily, pages

    def _collect_footprints_by_dates(self, target_dates: Set[str]) -> Dict[str, List[Dict[str, Any]]]:
        """4A: Read-only aggregation of same-day Gewu workspace footprints (gates, deliverables/tasks, Copilot turns)."""
        out: Dict[str, List[Dict[str, Any]]] = {d: [] for d in target_dates}
        if not target_dates:
            return out

        def _iso_to_local_date_hm(iso_str: str) -> Tuple[str, str]:
            s = str(iso_str or "").strip()
            if not s:
                return "", ""
            try:
                if s.endswith(("Z", "z")):
                    dt_utc = _dt.datetime.fromisoformat(s[:-1]).replace(tzinfo=_dt.timezone.utc)
                    dt_loc = dt_utc.astimezone(BEIJING_TZ)
                else:
                    dt_parsed = _dt.datetime.fromisoformat(s)
                    dt_loc = dt_parsed.astimezone(BEIJING_TZ) if dt_parsed.tzinfo else dt_parsed.replace(tzinfo=BEIJING_TZ)
                return dt_loc.strftime("%Y-%m-%d"), dt_loc.strftime("%H:%M")
            except ValueError:
                if len(s) >= 10 and _DATE_RE.fullmatch(s[:10]):
                    hm = s[11:16] if len(s) >= 16 else ""
                    return s[:10], hm
                return "", ""

        # 1. Gate pass history (.gewu/gate-pass-history.json)
        gp_path = self.server.overlay_root / "gate-pass-history.json"
        if gp_path.is_file() and not gp_path.is_symlink():
            try:
                gp_obj = json.loads(gp_path.read_text("utf-8", errors="replace"))
                scopes_map = (gp_obj.get("tasks") or gp_obj.get("scopes")) if isinstance(gp_obj, Mapping) else {}
                if isinstance(scopes_map, Mapping):
                    for sc_key, gates_dict in scopes_map.items():
                        if not isinstance(gates_dict, Mapping):
                            continue
                        dom_part, sc_part = (str(sc_key).split(":", 1) + [""])[:2]
                        for gid, rec in gates_dict.items():
                            if not isinstance(rec, Mapping):
                                continue
                            ts_s = str(rec.get("last_passed_at") or "")
                            d_str, hm_str = _iso_to_local_date_hm(ts_s)
                            if d_str in out:
                                p_cnt = int(rec.get("pass_count") or 1)
                                out[d_str].append({
                                    "kind": "gate",
                                    "time": hm_str or "当日",
                                    "icon": "✓",
                                    "domain": dom_part,
                                    "scope": sc_part,
                                    "gate": str(gid),
                                    "title": f"{dom_part} / {sc_part} · 门禁 {gid} 通过" + (f" (×{p_cnt})" if p_cnt > 1 else ""),
                                    "cite_markdown": f"- {hm_str + ' ' if hm_str else ''}门禁通关 [[{sc_part}]] · `{dom_part}` **{gid}** ✓",
                                })
            except (OSError, json.JSONDecodeError):
                pass

        # 2. Tasks & Deliverables modified on target_dates
        try:
            tree = self._collect_tasks_tree()
            for tk in (tree.get("tasks") or []):
                if tk.get("kind") == "peer_mount":
                    continue
                dom_id = str(tk.get("domain") or "")
                sc_id = str(tk.get("scope") or "")
                tk_title = str(tk.get("title") or sc_id)
                for bkt in ("deliverables", "drafts"):
                    for f in ((tk.get("groups") or {}).get(bkt) or []):
                        mt = float(f.get("mtime") or 0.0)
                        if mt <= 0:
                            continue
                        dt_f = epoch_to_beijing_dt(mt)
                        if dt_f is None:
                            continue
                        d_str = dt_f.strftime("%Y-%m-%d")
                        if d_str not in out:
                            continue
                        hm_str = dt_f.strftime("%H:%M")
                        disp_nm = str(f.get("card_title") or f.get("display_name") or "")
                        cid = str(f.get("card_id") or "")
                        ref_tok = f"[[{cid}|{disp_nm}]]" if (cid and disp_nm and disp_nm != cid) else f"[[{cid or disp_nm}]]"
                        out[d_str].append({
                            "kind": "deliverable" if bkt == "deliverables" else "draft",
                            "time": hm_str,
                            "icon": "📦" if bkt == "deliverables" else "✏️",
                            "domain": dom_id,
                            "scope": sc_id,
                            "rel_path": str(f.get("rel_path") or ""),
                            "title": f"{tk_title} · {disp_nm}",
                            "cite_markdown": f"- {hm_str} {'产出交付物' if bkt == 'deliverables' else '更新草稿'} {ref_tok}（任务：{tk_title}）",
                        })
        except Exception:  # noqa: BLE001
            pass

        # 3. Copilot Ledger turns on target_dates
        if getattr(self.server, "harness", None) is not None and hasattr(self.server.harness, "get_copilot_ledger"):
            try:
                led = self.server.harness.get_copilot_ledger(limit=80)
                for ent in (led.get("entries") or []):
                    if not isinstance(ent, Mapping):
                        continue
                    d_str, hm_str = _iso_to_local_date_hm(str(ent.get("ts") or ent.get("ts_start") or ""))
                    if d_str not in out:
                        continue
                    prompt_s = re.sub(r"\s+", " ", str(ent.get("user_prompt") or "")).strip()[:64]
                    tid = str(ent.get("turn_id") or "").strip()
                    dom_e = str(ent.get("domain") or "")
                    sc_e = str(ent.get("scope") or "")
                    if not prompt_s:
                        continue
                    sc_note = f"（{dom_e}/{sc_e}）" if (sc_e and sc_e not in ("default", "0000-default")) else ""
                    out[d_str].append({
                        "kind": "copilot",
                        "time": hm_str or "对话",
                        "icon": "✨",
                        "domain": dom_e,
                        "scope": sc_e,
                        "turn_id": tid,
                        "title": f"副驾协作{sc_note}：{prompt_s}",
                        "cite_markdown": f"- {hm_str + ' ' if hm_str else ''}副驾协作：{prompt_s}" + (f" (`{tid}`)" if tid else ""),
                    })
            except Exception:  # noqa: BLE001
                pass

        for d_key in out:
            items = out[d_key]
            items.sort(key=lambda x: str(x.get("time") or ""), reverse=True)
            out[d_key] = items[:24]
        return out

    def _collect_backlinks_for_targets(self, target_names: Set[str], *, exclude_rel: str = "") -> Dict[str, List[Dict[str, Any]]]:
        """Scan `工作日志/` and `*-data/` Markdown files for `[[target]]` references."""
        out: Dict[str, List[Dict[str, Any]]] = {t: [] for t in target_names}
        if not target_names:
            return out
        lower_to_canon = {t.casefold(): t for t in target_names if t}
        droot = self.server.data_root.resolve()
        if not droot.is_dir():
            return out

        scan_roots: List[Path] = []
        jroot = droot / JOURNAL_ROOT_DIR
        if jroot.is_dir() and not jroot.is_symlink():
            scan_roots.append(jroot)
        for ch in sorted(droot.iterdir()):
            if ch.is_dir() and not ch.is_symlink() and ch.name.endswith("-data"):
                scan_roots.append(ch)

        skip_dirs = {JOURNAL_ASSETS_SUBDIR, "90-system", "S10-system", ".git", ".obsidian", "_inactive", "G03-slices", "21-slices", "30-slices"}
        files_checked = 0
        for base in scan_roots:
            for cur, dnames, fnames in os.walk(base, topdown=True, followlinks=False):
                cp = Path(cur)
                dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and dn not in skip_dirs and not (cp / dn).is_symlink()]
                for fn in sorted(fnames):
                    if fn.startswith(".") or not fn.lower().endswith(".md"):
                        continue
                    fp = cp / fn
                    if fp.is_symlink() or not fp.is_file():
                        continue
                    files_checked += 1
                    if files_checked > 1200:
                        return out
                    try:
                        rel_p = fp.relative_to(droot).as_posix()
                        if rel_p == exclude_rel:
                            continue
                        if fp.stat().st_size > 512 * 1024:
                            continue
                        raw = fp.read_text("utf-8", errors="replace")
                    except OSError:
                        continue
                    if "[[" not in raw:
                        continue
                    for ln in raw.splitlines():
                        if "[[" not in ln:
                            continue
                        matched_keys: Set[str] = set()
                        for m_wl in _WIKILINK_RE.finditer(ln):
                            tok = m_wl.group(1).split("|", 1)[0].split("#", 1)[0].strip()
                            tok_stem = Path(tok).stem if ("/" in tok or tok.lower().endswith(".md")) else tok
                            for cand_k in (tok.casefold(), tok_stem.casefold()):
                                canon = lower_to_canon.get(cand_k)
                                if canon:
                                    matched_keys.add(canon)
                        if matched_keys:
                            is_jrn = rel_p.startswith(f"{JOURNAL_ROOT_DIR}/{JOURNAL_DAILY_SUBDIR}/")
                            is_pg = rel_p.startswith(f"{JOURNAL_ROOT_DIR}/{JOURNAL_PAGES_SUBDIR}/")
                            src_kind = "journal" if is_jrn else ("page" if is_pg else "workpod")
                            src_label = fp.stem
                            snippet = ln.strip()
                            snippet = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", snippet)[:220]
                            for mk in matched_keys:
                                if len(out[mk]) < 30:
                                    out[mk].append({
                                        "source_kind": src_kind,
                                        "source_label": src_label,
                                        "rel_path": rel_p,
                                        "snippet": snippet,
                                    })
        return out

    def _get_journal_stream(self, qs: Mapping[str, List[str]]) -> Dict[str, Any]:
        """GET /api/journal/stream: continuous reverse-chronological stream + calendar/todo/tag index + 4A footprints + assets."""
        today_q = str((qs.get("today") or [""])[0]).strip()
        today_s = today_q if (_DATE_RE.fullmatch(today_q)) else local_today_str()
        before_q = str((qs.get("before") or [""])[0]).strip()
        focus_date = str((qs.get("focus_date") or [""])[0]).strip()
        lim_raw = str((qs.get("limit") or ["7"])[0]).strip()
        limit = max(1, min(30, int(lim_raw))) if lim_raw.isdigit() else 7

        daily_files, page_files = self._iter_existing_journal_files()
        droot = self.server.data_root.resolve()
        daily_map: Dict[str, Path] = {dt_s: fp for dt_s, fp in daily_files}

        dates_with_entries: List[str] = [dt_s for dt_s, _ in daily_files]
        dates_with_todos: List[str] = []
        all_todos: List[Dict[str, Any]] = []
        tag_counts: Dict[str, int] = {}
        parsed_by_date: Dict[str, Tuple[str, str, Dict[str, Any]]] = {}

        for dt_s, fp in daily_files:
            try:
                txt = fp.read_text("utf-8", errors="replace")
            except OSError:
                continue
            rel_p = fp.relative_to(droot).as_posix()
            sha16 = hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16]
            meta = _parse_journal_blocks_meta(txt, "journal", dt_s, rel_p)
            parsed_by_date[dt_s] = (txt, sha16, meta)
            if meta["todo_open_count"] > 0:
                dates_with_todos.append(dt_s)
                all_todos.extend(meta["todos"])
            for tg in meta["tags"]:
                tag_counts[tg] = tag_counts.get(tg, 0) + 1

        pages_index: List[Dict[str, Any]] = []
        for pg_name, fp in page_files:
            try:
                txt = fp.read_text("utf-8", errors="replace")
            except OSError:
                continue
            rel_p = fp.relative_to(droot).as_posix()
            meta = _parse_journal_blocks_meta(txt, "page", pg_name, rel_p)
            if meta["todo_open_count"] > 0:
                all_todos.extend(meta["todos"])
            for tg in meta["tags"]:
                tag_counts[tg] = tag_counts.get(tg, 0) + 1
            pages_index.append({
                "name": pg_name,
                "rel_path": rel_p,
                "block_count": meta["block_count"],
                "todo_open_count": meta["todo_open_count"],
            })

        candidate_dates: List[str] = []
        if not before_q:
            candidate_dates.append(today_s)
            if focus_date and _DATE_RE.fullmatch(focus_date) and focus_date not in candidate_dates:
                candidate_dates.append(focus_date)
            for dt_s in dates_with_entries:
                if dt_s not in candidate_dates:
                    candidate_dates.append(dt_s)
            candidate_dates.sort(reverse=True)
            sliced_dates = candidate_dates[: max(limit, 2 if focus_date else 1)]
            if focus_date and _DATE_RE.fullmatch(focus_date) and focus_date not in sliced_dates:
                sliced_dates.append(focus_date)
                sliced_dates.sort(reverse=True)
            has_more = len(candidate_dates) > len(sliced_dates)
        else:
            older = [dt_s for dt_s in dates_with_entries if dt_s < before_q]
            sliced_dates = older[:limit]
            has_more = len(older) > len(sliced_dates)

        inc_ctx = str((qs.get("include_context") or ["0"])[0]).strip().lower() in ("1", "true", "yes")
        footprints_map = self._collect_footprints_by_dates(set(sliced_dates)) if inc_ctx else {}
        backlinks_map = self._collect_backlinks_for_targets(set(sliced_dates)) if inc_ctx else {}

        days_out: List[Dict[str, Any]] = []
        for dt_s in sliced_dates:
            rel_p = f"{JOURNAL_ROOT_DIR}/{JOURNAL_DAILY_SUBDIR}/{dt_s}.md"
            if dt_s in parsed_by_date:
                txt, sha16, meta = parsed_by_date[dt_s]
                exists = True
            else:
                txt, sha16 = "", ""
                meta = {"todo_open_count": 0, "todo_doing_count": 0, "todo_done_count": 0, "tags": [], "links": [], "block_count": 0}
                exists = dt_s in daily_map
            days_out.append({
                "date": dt_s,
                "weekday": format_weekday_cn(dt_s),
                "is_today": dt_s == today_s,
                "exists": exists,
                "rel_path": rel_p,
                "sha16": sha16,
                "content": txt,
                "todo_open_count": meta["todo_open_count"],
                "todo_doing_count": meta["todo_doing_count"],
                "todo_done_count": meta["todo_done_count"],
                "tags": meta["tags"],
                "assets": self._list_doc_assets(dt_s),
                "backlinks": [b for b in backlinks_map.get(dt_s, []) if b.get("rel_path") != rel_p],
                "footprints": footprints_map.get(dt_s, []),
            })

        all_todos.sort(key=lambda t: (
            0 if t["state"] == "DOING" else (1 if t["state"] == "IMPORTANT" else 2),
            0 if t["source_name"] == today_s else 1,
            t["source_name"],
            t["line_index"],
        ))
        tags_index = [{"tag": k, "count": v} for k, v in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:40]]

        return {
            "schema": "gewu.work-journal-stream/v1",
            "ok": True,
            "today": today_s,
            "days": days_out,
            "has_more": has_more,
            "next_before": days_out[-1]["date"] if (has_more and days_out) else "",
            "calendar": {
                "dates_with_entries": dates_with_entries,
                "dates_with_todos": dates_with_todos,
            },
            "todos": all_todos[:80],
            "todo_counts": {
                "total_open": len(all_todos),
                "doing": sum(1 for t in all_todos if t["state"] == "DOING"),
                "today_open": sum(1 for t in all_todos if t["source_kind"] == "journal" and t["source_name"] == today_s),
                "overdue_open": sum(1 for t in all_todos if t["source_kind"] == "journal" and t["source_name"] < today_s),
            },
            "pages": pages_index,
            "tags": tags_index,
        }

    def _get_journal_page(self, qs: Mapping[str, List[str]]) -> Tuple[int, Dict[str, Any]]:
        """GET /api/journal/page?kind=page|journal&name=... (never creates or deletes file on read)."""
        kind = str((qs.get("kind") or ["page"])[0]).strip().lower()
        raw_name = str((qs.get("name") or [""])[0]).strip()
        fp, rel_p, clean_kind, clean_name = self._resolve_journal_target(kind, raw_name)
        if fp is None or not clean_name:
            return 400, {"ok": False, "error_code": "E_INVALID_JOURNAL_TARGET", "message": "非法的日志日期或主题页名称"}

        exists = fp.is_file() and not fp.is_symlink()
        content = ""
        sha16 = ""
        if exists:
            try:
                content = fp.read_text("utf-8", errors="replace")
                if is_journal_markdown_empty(content):
                    exists = False
                    content = ""
                else:
                    sha16 = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
            except OSError as exc:
                return 500, {"ok": False, "error_code": "E_READ_FAILED", "message": str(exc)}

        meta = _parse_journal_blocks_meta(content, clean_kind, clean_name, rel_p) if content else {
            "todo_open_count": 0, "todo_doing_count": 0, "todo_done_count": 0, "tags": [], "links": [], "block_count": 0,
        }
        backlinks = self._collect_backlinks_for_targets({clean_name}, exclude_rel=rel_p).get(clean_name, [])
        footprints = self._collect_footprints_by_dates({clean_name}).get(clean_name, []) if clean_kind == "journal" else []

        return 200, {
            "schema": "gewu.work-journal-page/v1",
            "ok": True,
            "kind": clean_kind,
            "name": clean_name,
            "weekday": format_weekday_cn(clean_name) if clean_kind == "journal" else "",
            "is_today": (clean_kind == "journal" and clean_name == local_today_str()),
            "exists": exists,
            "rel_path": rel_p,
            "sha16": sha16,
            "content": content,
            "todo_open_count": meta["todo_open_count"],
            "todo_doing_count": meta["todo_doing_count"],
            "todo_done_count": meta["todo_done_count"],
            "tags": meta["tags"],
            "assets": self._list_doc_assets(clean_name),
            "backlinks": backlinks,
            "footprints": footprints,
        }

    def _search_journal(self, qs: Mapping[str, List[str]]) -> Dict[str, Any]:
        """GET /api/journal/search?q=... — search blocks & topic pages across `工作日志/`."""
        q_raw = str((qs.get("q") or [""])[0]).strip()
        if not q_raw:
            return {"ok": True, "query": "", "results": []}
        q_low = q_raw.casefold()
        q_tag_strip = q_low.lstrip("#")
        daily_files, page_files = self._iter_existing_journal_files()
        droot = self.server.data_root.resolve()
        results: List[Dict[str, Any]] = []

        all_sources: List[Tuple[str, str, Path]] = [
            *[("journal", dt_s, fp) for dt_s, fp in daily_files],
            *[("page", pg_s, fp) for pg_s, fp in page_files],
        ]
        for kind, name, fp in all_sources:
            try:
                txt = fp.read_text("utf-8", errors="replace")
            except OSError:
                continue
            rel_p = fp.relative_to(droot).as_posix()
            name_hit = q_low in name.casefold()
            matched_lines: List[str] = []
            for ln in txt.splitlines():
                s = ln.strip()
                if not s:
                    continue
                if q_low in s.casefold() or (q_raw.startswith("#") and f"#{q_tag_strip}" in s.casefold()):
                    clean_ln = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", s)[:200]
                    matched_lines.append(clean_ln)
                    if len(matched_lines) >= 4:
                        break
            if name_hit or matched_lines:
                results.append({
                    "kind": kind,
                    "name": name,
                    "weekday": format_weekday_cn(name) if kind == "journal" else "",
                    "rel_path": rel_p,
                    "snippets": matched_lines or ["（标题匹配）"],
                })
            if len(results) >= 40:
                break
        return {"ok": True, "query": q_raw, "results": results}

    def _get_journal_suggest(self, qs: Mapping[str, List[str]]) -> Dict[str, Any]:
        """GET /api/journal/suggest?q=... — fast `[[` autocomplete across topic pages, dates, WorkPod tasks & cards."""
        q_raw = str((qs.get("q") or [""])[0]).strip()
        q_low = q_raw.casefold()
        daily_files, page_files = self._iter_existing_journal_files()
        items: List[Dict[str, Any]] = []
        seen_keys: Set[str] = set()

        def _add(kind: str, insert_target: str, display: str, sub: str, icon: str) -> None:
            k = f"{kind}:{insert_target}"
            if k in seen_keys:
                return
            seen_keys.add(k)
            items.append({
                "kind": kind,
                "target": insert_target,
                "display": display,
                "sub": sub,
                "icon": icon,
            })

        for pg_name, _ in page_files:
            if not q_low or q_low in pg_name.casefold():
                _add("page", pg_name, pg_name, "日志主题页", "📄")
                if len(items) >= 18:
                    break

        for dt_s, _ in daily_files[:14]:
            if not q_low or q_low in dt_s:
                _add("journal", dt_s, f"{dt_s} ({format_weekday_cn(dt_s)})", "工作日志", "📅")
                if len(items) >= 24:
                    break

        try:
            tree = self._collect_tasks_tree()
            for tk in (tree.get("tasks") or []):
                sc = str(tk.get("scope") or "")
                ttl = str(tk.get("title") or sc)
                dom = str(tk.get("domain") or "")
                if sc and sc != "default" and (not q_low or q_low in ttl.casefold() or q_low in sc.casefold()):
                    ins = f"{sc}|{ttl}" if (ttl and ttl != sc) else sc
                    _add("task", ins, ttl, f"{dom} 任务", "📋")
                for bkt in ("deliverables", "drafts"):
                    for f in ((tk.get("groups") or {}).get(bkt) or []):
                        cid = str(f.get("card_id") or "")
                        disp = str(f.get("card_title") or f.get("display_name") or "")
                        tgt = cid or disp
                        if not tgt:
                            continue
                        if not q_low or q_low in tgt.casefold() or q_low in disp.casefold():
                            ins_f = f"{cid}|{disp}" if (cid and disp and disp != cid) else tgt
                            _add("card", ins_f, disp or tgt, f"{dom} · {cid or '文档'}", "📦" if bkt == "deliverables" else "📝")
                        if len(items) >= 32:
                            break
                if len(items) >= 32:
                    break
        except Exception:  # noqa: BLE001
            pass

        safe_new = sanitize_page_name(q_raw)
        if safe_new and not any(it["target"].split("|", 1)[0].casefold() == safe_new.casefold() for it in items):
            items.insert(0, {
                "kind": "new_page",
                "target": safe_new,
                "display": f"引用 / 新建主题「{safe_new}」",
                "sub": "点击双链时打开主题页",
                "icon": "✨",
            })

        return {"ok": True, "query": q_raw, "items": items[:16]}

    def _atomic_write_or_delete_journal(self, fp: Path, rel_p: str, content: str) -> Tuple[bool, str]:
        """Write non-empty journal Markdown atomically, OR unlink file immediately if content is semantically empty!"""
        droot = self.server.data_root.resolve()
        norm = content.replace("\r\n", "\n").replace("\r", "\n")
        if is_journal_markdown_empty(norm):
            with _JOURNAL_IO_LOCK:
                was_present = fp.exists() and not fp.is_symlink()
                if was_present:
                    fp.unlink(missing_ok=True)
                _JOURNAL_SWEEP_SEEN.pop(str(fp.resolve()), None)
                _prune_empty_journal_dirs(droot)
            if was_present and self.server.event_hub is not None:
                self.server.event_hub.publish("workbench.file_changed", {"rel_path": rel_p, "source": "journal_empty_auto_delete", "deleted": True})
                self.server.event_hub.publish("journal.changed", {"action": "deleted_empty", "rel_path": rel_p})
            return False, ""

        if not norm.endswith("\n"):
            norm += "\n"
        raw_bytes = norm.encode("utf-8")
        with _JOURNAL_IO_LOCK:
            fp.parent.mkdir(parents=True, exist_ok=True)
            if fp.is_symlink():
                raise OSError("refusing symlink target")
            if fp.exists():
                try:
                    os.chmod(fp, 0o644)
                except OSError:
                    pass
            fd_w, tmp_w = tempfile.mkstemp(prefix=".jrn-", suffix=".tmp", dir=str(fp.parent))
            try:
                with os.fdopen(fd_w, "wb") as tfp:
                    tfp.write(raw_bytes)
                    tfp.flush()
                    os.fsync(tfp.fileno())
                os.chmod(tmp_w, 0o644)
                os.replace(tmp_w, fp)
                try:
                    st_w = fp.stat()
                    _JOURNAL_SWEEP_SEEN[str(fp.resolve())] = (int(st_w.st_mtime_ns), int(st_w.st_size))
                except OSError:
                    pass
            except OSError:
                try:
                    os.unlink(tmp_w)
                except OSError:
                    pass
                raise

        sha16 = hashlib.sha256(raw_bytes).hexdigest()[:16]
        if self.server.event_hub is not None:
            self.server.event_hub.publish("workbench.file_changed", {"rel_path": rel_p, "source": "work_journal"})
            self.server.event_hub.publish("journal.changed", {"action": "saved", "rel_path": rel_p, "sha16": sha16})
        return True, sha16

    def _save_journal_entry(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """POST /api/journal/save — atomic save with automatic empty-file deletion."""
        kind = str(body.get("kind") or "journal").strip().lower()
        raw_name = str(body.get("name") or body.get("date") or "").strip()
        content = str(body.get("content") if body.get("content") is not None else "")

        fp, rel_p, clean_kind, clean_name = self._resolve_journal_target(kind, raw_name)
        if fp is None or not clean_name:
            return 400, {"ok": False, "error_code": "E_INVALID_JOURNAL_TARGET", "message": "非法的日志日期或主题页名称"}

        try:
            exists, sha16 = self._atomic_write_or_delete_journal(fp, rel_p, content)
        except OSError as exc:
            return 500, {"ok": False, "error_code": "E_WRITE_FAILED", "message": f"保存工作日志失败：{exc}"}

        meta = _parse_journal_blocks_meta(content, clean_kind, clean_name, rel_p) if exists else {
            "todo_open_count": 0, "todo_doing_count": 0, "todo_done_count": 0, "tags": [],
        }
        return 200, {
            "ok": True,
            "kind": clean_kind,
            "name": clean_name,
            "rel_path": rel_p,
            "exists": exists,
            "deleted_empty": not exists,
            "sha16": sha16,
            "todo_open_count": meta["todo_open_count"],
            "todo_doing_count": meta["todo_doing_count"],
            "todo_done_count": meta["todo_done_count"],
            "tags": meta["tags"],
        }

    def _handle_journal_todo_action(self, body: Mapping[str, Any]) -> Tuple[int, Dict[str, Any]]:
        """POST /api/journal/todo-action — toggle DONE or move overdue todo subtree into Today's journal."""
        action = str(body.get("action") or "toggle").strip().lower()
        src_kind = str(body.get("source_kind") or "journal").strip().lower()
        src_name = str(body.get("source_name") or "").strip()
        raw_li = body.get("line_index")
        line_idx = int(str(raw_li).strip()) if (raw_li is not None and not isinstance(raw_li, bool) and str(raw_li).strip().isdigit()) else -1
        today_s = str(body.get("today") or "").strip()
        if not _DATE_RE.fullmatch(today_s):
            today_s = local_today_str()

        if action not in ("toggle", "move_to_today") or line_idx < 0:
            return 400, {"ok": False, "error_code": "E_INVALID_PARAM", "message": "无效的待办操作参数"}

        src_fp, src_rel, clean_kind, clean_name = self._resolve_journal_target(src_kind, src_name)
        with _JOURNAL_IO_LOCK:
            if src_fp is None or not src_fp.is_file() or src_fp.is_symlink():
                return 404, {"ok": False, "error_code": "E_FILE_NOT_FOUND", "message": "未找到原日志文件"}

            try:
                raw_src = src_fp.read_text("utf-8", errors="replace").replace("\r\n", "\n")
            except OSError as exc:
                return 500, {"ok": False, "error_code": "E_READ_FAILED", "message": str(exc)}

            lines = raw_src.splitlines()
            if line_idx >= len(lines):
                return 400, {"ok": False, "error_code": "E_LINE_OUT_OF_RANGE", "message": "待办行号已变化，请刷新重试"}

            target_ln = lines[line_idx]
            m_td = _TODO_LINE_RE.match(target_ln)
            if not m_td:
                return 400, {"ok": False, "error_code": "E_NOT_A_TODO", "message": "目标行不再是待办项，请刷新重试"}

            if action == "toggle":
                cur_mk = m_td.group(2)
                new_mk = " " if cur_mk.lower() == "x" else "x"
                lines[line_idx] = re.sub(r"^(\s*(?:[-*+]|\d+\.)\s+\[)[ xX/\-><?!*i](\])", rf"\g<1>{new_mk}\g<2>", target_ln, count=1)
                try:
                    exists_s, sha_s = self._atomic_write_or_delete_journal(src_fp, src_rel, "\n".join(lines))
                except OSError as exc:
                    return 500, {"ok": False, "error_code": "E_WRITE_FAILED", "message": str(exc)}
                return 200, {"ok": True, "action": "toggle", "rel_path": src_rel, "exists": exists_s, "sha16": sha_s, "new_marker": new_mk}

            if clean_kind == "journal" and clean_name == today_s:
                return 200, {"ok": True, "action": "noop", "message": "该待办已在今天日志中"}

            base_indent = len(m_td.group(1).expandtabs(2))
            end_idx = line_idx + 1
            while end_idx < len(lines):
                nxt = lines[end_idx]
                if not nxt.strip():
                    break
                nxt_indent = len(nxt.expandtabs(2)) - len(nxt.expandtabs(2).lstrip(" "))
                if nxt_indent <= base_indent:
                    break
                end_idx += 1

            subtree_lines = lines[line_idx:end_idx]
            norm_subtree: List[str] = []
            for idx_s, sln in enumerate(subtree_lines):
                exp = sln.expandtabs(2)
                dedented = exp[base_indent:] if len(exp) >= base_indent and exp[:base_indent].strip() == "" else exp.lstrip(" ")
                if idx_s == 0 and f"[[{clean_name}]]" not in dedented:
                    dedented = f"{dedented.rstrip()} （源自 [[{clean_name}]]）"
                norm_subtree.append(dedented)

            dst_fp, dst_rel, _, _ = self._resolve_journal_target("journal", today_s)
            if dst_fp is None:
                return 500, {"ok": False, "error_code": "E_TODAY_RESOLVE_FAILED"}

            dst_existing = ""
            if dst_fp.is_file() and not dst_fp.is_symlink():
                try:
                    dst_existing = dst_fp.read_text("utf-8", errors="replace").replace("\r\n", "\n").rstrip("\n")
                except OSError:
                    dst_existing = ""
            new_dst_content = (dst_existing + "\n" if dst_existing.strip() else "") + "\n".join(norm_subtree) + "\n"
            remaining_src = "\n".join([*lines[:line_idx], *lines[end_idx:]])

            try:
                _, dst_sha = self._atomic_write_or_delete_journal(dst_fp, dst_rel, new_dst_content)
                src_exists, src_sha = self._atomic_write_or_delete_journal(src_fp, src_rel, remaining_src)
            except OSError as exc:
                return 500, {"ok": False, "error_code": "E_WRITE_FAILED", "message": str(exc)}

            return 200, {
                "ok": True,
                "action": "move_to_today",
                "today": today_s,
                "today_rel_path": dst_rel,
                "today_sha16": dst_sha,
                "source_rel_path": src_rel,
                "source_deleted_empty": not src_exists,
                "source_sha16": src_sha,
            }
