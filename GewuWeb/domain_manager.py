#!/usr/bin/env python3
"""WebOS Domain & Gate-Flow Manager (zero-kernel control-plane module).

Provides runtime-independent (Python 3.9+ stdlib only) domain management for WebOS:
- Lists built-in factory domains (read-only sealed) and user-created overlay declarative domains.
- Computes Gate DAG topology (mainline path, parallel fork/join branches, conditional_checks branches).
- Aggregates live task/scope execution states anchored to each gate node.
- Creates new overlay declarative domains from mainline/branch templates or custom specs,
  clones built-in domains to editable overlay domains, updates gates/objects/rubrics atomically,
  and applies structured Agent `gewu-domain-patch` proposals.
- Exports/imports custom overlay domains as self-contained verified `.zip` bundles (zero runtime/,
  zero symlinks, zero host paths) and integrates with Peer Mesh sharing.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple
import zipfile

_DM_CACHE_LOCK = threading.Lock()
_GATE_LEDGER_LOCK = threading.Lock()
_GATE_SIGNOFF_LOCK = threading.Lock()
_DISCOVER_DOMAINS_CACHE: Dict[Tuple[str, str], Tuple[Tuple[Any, ...], Tuple[Tuple[str, int], ...], List[Dict[str, Any]]]] = {}
_DOMAIN_SCHEMA_CACHE: Dict[Tuple[str, str], Tuple[Tuple[Any, ...], Dict[str, Any]]] = {}
_SCOPE_LIST_CACHE: Dict[Tuple[str, str], Tuple[Tuple[Any, ...], Tuple[int, Dict[str, Any]]]] = {}
_SCOPE_STATUS_CACHE: Dict[Tuple[str, str, str], Tuple[Tuple[Any, ...], Tuple[int, Dict[str, Any]]]] = {}
_SCOPE_TREC_CACHE: Dict[Tuple[str, str, str], Tuple[Tuple[Any, ...], Dict[str, Any]]] = {}
_OVERVIEW_TTL_CACHE: Dict[Tuple[str, str, str], Tuple[float, Dict[str, Any]]] = {}
_MAX_DM_CACHE = 256
_SCOPE_SIG_SKIP_DIRS = frozenset({
    ".git", "__pycache__", "G03-slices", "21-slices", "30-slices", "slices",
    "_shadows", "_rehearsals", "00-index",
})


def clear_caches() -> None:
    """Flush all in-memory domain/schema/scope caches (e.g. after volumes switch)."""
    with _DM_CACHE_LOCK:
        _DISCOVER_DOMAINS_CACHE.clear()
        _DOMAIN_SCHEMA_CACHE.clear()
        _SCOPE_LIST_CACHE.clear()
        _SCOPE_STATUS_CACHE.clear()
        _SCOPE_TREC_CACHE.clear()
        _OVERVIEW_TTL_CACHE.clear()


def _stat_mt(path: Optional[Path]) -> int:
    if path is None:
        return 0
    try:
        return int(path.stat().st_mtime_ns)
    except OSError:
        return 0


def _scopes_dir_sig(dom_data_dir: Path) -> Tuple[Any, ...]:
    parent_mt = _stat_mt(dom_data_dir.parent)
    if not dom_data_dir.is_dir() or _is_link(dom_data_dir):
        return (parent_mt, 0, ())
    try:
        root_mt = int(dom_data_dir.stat().st_mtime_ns)
    except OSError:
        return (parent_mt, 0, ())
    subs: List[Tuple[str, int]] = []
    try:
        with os.scandir(dom_data_dir) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        subs.append((e.name, int(e.stat(follow_symlinks=False).st_mtime_ns)))
                except OSError:
                    continue
    except OSError:
        return (parent_mt, root_mt, ())
    subs.sort()
    return (parent_mt, root_mt, tuple(subs))


def _scope_tree_sig(sc_dir: Path, dom_dir: Optional[Path] = None) -> Tuple[Any, ...]:
    if not sc_dir.is_dir() or _is_link(sc_dir):
        return (0, 0, 0, ())
    max_mt = 0
    file_cnt = 0
    total_sz = 0
    try:
        max_mt = int(sc_dir.stat().st_mtime_ns)
    except OSError:
        return (0, 0, 0, ())
    for cur, dnames, fnames in os.walk(sc_dir, topdown=True, followlinks=False):
        cp = Path(cur)
        dnames[:] = [
            dn for dn in dnames
            if not dn.startswith(".") and dn not in _SCOPE_SIG_SKIP_DIRS and not _is_link(cp / dn)
        ]
        try:
            dmt = int(cp.stat().st_mtime_ns)
            if dmt > max_mt:
                max_mt = dmt
        except OSError:
            pass
        for fn in fnames:
            if fn.startswith("."):
                continue
            fp = cp / fn
            try:
                st = fp.lstat()
                file_cnt += 1
                total_sz += int(st.st_size)
                fmt = int(st.st_mtime_ns)
                if fmt > max_mt:
                    max_mt = fmt
            except OSError:
                continue
    sch_sig: Tuple[int, ...] = ()
    if dom_dir is not None:
        sdir = dom_dir / "schema"
        sch_sig = (
            _stat_mt(dom_dir / "DOMAIN.md"),
            _stat_mt(sdir / "layout.yaml"),
            _stat_mt(sdir / "meta.yaml"),
            _stat_mt(sdir / "gates.yaml"),
        )
    return (max_mt, file_cnt, total_sz, sch_sig)

DOMAIN_MGR_SCHEMA = "gewu.domain-manager/v1"
DOMAIN_BUNDLE_SCHEMA = "gewu.domain-bundle/v1"

_SAFE_DOMAIN_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,48}$")
_SAFE_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_-]{1,24}$")
_SAFE_GATE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,23}$")
_SAFE_OBJ_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_SAFE_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{1,7}$")
_SAFE_STATUS_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
_SAFE_RUBRIC_RE = re.compile(r"^rubrics/[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.md$")

_ALLOWED_IMPORT_EXTS = frozenset({".md", ".yaml", ".yml", ".json", ".txt", ".base"})
_MAX_IMPORT_ZIP_BYTES = 10 * 1024 * 1024
_MAX_IMPORT_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
_MAX_IMPORT_FILES = 200

_CORE_BUILTIN_DOMAINS = frozenset({"gewuresearch", "gewuatlas", "gewuproduct", "gewuticket", "gewuaudit", "gewuforge", "gewucompile", "gewuspace"})


_BEIJING_TZ = timezone(timedelta(hours=8), name="CST")


def _utc_iso() -> str:
    return datetime.now(_BEIJING_TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _to_beijing_iso(val: Any) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    try:
        iso_norm = (s[:-1] + "+00:00") if s.endswith(("Z", "z")) else s
        if " " in iso_norm and "T" not in iso_norm:
            iso_norm = iso_norm.replace(" ", "T", 1)
        dt = datetime.fromisoformat(iso_norm)
        dt = dt.replace(tzinfo=_BEIJING_TZ) if dt.tzinfo is None else dt.astimezone(_BEIJING_TZ)
        return dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    except ValueError:
        return s


def _sha16(raw: bytes | str) -> str:
    b = raw if isinstance(raw, bytes) else raw.encode("utf-8")
    return hashlib.sha256(b).hexdigest()[:16]


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def _load_sibling(cache_name: str, filename: str) -> Any:
    if cache_name in sys.modules:
        return sys.modules[cache_name]
    here = Path(__file__).resolve().parent
    ws_r = here.parent
    cands = (
        here / filename,
        ws_r / "GewuWeb" / filename,
        ws_r / "GewuSpace/services" / filename,
        ws_r / "GewuSpace/tools" / filename,
    )
    p = next((c for c in cands if c.is_file() and not c.is_symlink()), None)
    if p is None:
        return None
    sp = importlib.util.spec_from_file_location(cache_name, str(p))
    if sp is None or sp.loader is None:
        return None
    mod = importlib.util.module_from_spec(sp)
    sys.modules[cache_name] = mod
    sp.loader.exec_module(mod)
    return mod


def _parse_yaml(raw: str) -> Dict[str, Any]:
    di = _load_sibling("gewu_dm_introspect", "domain_introspect.py")
    if di is not None and hasattr(di, "_parse_yaml_safe"):
        res = di._parse_yaml_safe(raw)
        return res if isinstance(res, dict) else {}
    return {}


def _read_frontmatter(md_path: Path) -> Tuple[Dict[str, Any], str]:
    di = _load_sibling("gewu_dm_introspect", "domain_introspect.py")
    if di is not None and hasattr(di, "_read_frontmatter"):
        return di._read_frontmatter(md_path)
    return {}, ""


def _yaml_scalar(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    return json.dumps(str(val), ensure_ascii=False)


def _yaml_inline(val: Any) -> str:
    if isinstance(val, list):
        return "[" + ", ".join(_yaml_inline(x) for x in val) + "]"
    if isinstance(val, dict):
        parts = [f"{k}: {_yaml_inline(v)}" for k, v in val.items()]
        return "{" + ", ".join(parts) + "}"
    return _yaml_scalar(val)


def _is_simple_inline(val: Any, max_len: int = 96) -> bool:
    if isinstance(val, (str, int, float, bool)) or val is None:
        return True
    if isinstance(val, list):
        if len(val) > 8:
            return False
        if any(isinstance(x, (dict, list)) for x in val):
            return False
        return len(_yaml_inline(val)) <= max_len
    if isinstance(val, dict):
        if len(val) > 4:
            return False
        if any(isinstance(v, dict) for v in val.values()):
            return False
        return len(_yaml_inline(val)) <= max_len
    return False


def dump_yaml(data: Any, indent: int = 0) -> str:
    """Pure stdlib YAML serializer producing compact, kernel-compatible YAML within line budgets."""
    sp = "  " * indent
    if isinstance(data, Mapping):
        lines: List[str] = []
        for k, v in data.items():
            if v is None:
                continue
            if _is_simple_inline(v):
                lines.append(f"{sp}{k}: {_yaml_inline(v)}")
            elif isinstance(v, list):
                if not v:
                    lines.append(f"{sp}{k}: []")
                else:
                    lines.append(f"{sp}{k}:")
                    for item in v:
                        if isinstance(item, Mapping):
                            it_items = [(ik, iv) for ik, iv in item.items() if iv is not None]
                            if not it_items:
                                lines.append(f"{sp}  - {{}}")
                                continue
                            first_k, first_v = it_items[0]
                            if _is_simple_inline(first_v):
                                lines.append(f"{sp}  - {first_k}: {_yaml_inline(first_v)}")
                            else:
                                lines.append(f"{sp}  - {first_k}:")
                                lines.append(dump_yaml(first_v, indent + 3))
                            for ik, iv in it_items[1:]:
                                if _is_simple_inline(iv):
                                    lines.append(f"{sp}    {ik}: {_yaml_inline(iv)}")
                                else:
                                    lines.append(f"{sp}    {ik}:")
                                    lines.append(dump_yaml(iv, indent + 3))
                        elif _is_simple_inline(item):
                            lines.append(f"{sp}  - {_yaml_inline(item)}")
                        else:
                            lines.append(f"{sp}  -")
                            lines.append(dump_yaml(item, indent + 2))
            elif isinstance(v, Mapping):
                if not v:
                    lines.append(f"{sp}{k}: {{}}")
                else:
                    lines.append(f"{sp}{k}:")
                    lines.append(dump_yaml(v, indent + 1))
            else:
                lines.append(f"{sp}{k}: {_yaml_scalar(v)}")
        return "\n".join(lines)
    if isinstance(data, list):
        return "\n".join(f"{sp}- {_yaml_inline(x)}" for x in data)
    return f"{sp}{_yaml_scalar(data)}"


def _atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    if _is_link(path) or (path.parent.exists() and _is_link(path.parent)):
        raise ValueError(f"E_SYMLINK_REFUSED: {path.name}")
    restores: List[Tuple[Path, int]] = []
    cur_d = path.parent
    for _ in range(4):
        if cur_d.exists() and not _is_link(cur_d):
            try:
                dm = cur_d.stat().st_mode & 0o777
                if (dm & 0o200) == 0:
                    os.chmod(cur_d, dm | 0o200)
                    restores.append((cur_d, dm))
            except OSError:
                pass
        if cur_d.parent == cur_d:
            break
        cur_d = cur_d.parent
    parent_was_sealed = any(d == path.parent for d, _ in restores)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            try:
                os.chmod(path, 0o644)
            except OSError:
                pass
        fd, tmp = tempfile.mkstemp(prefix=".gw-dm-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "wb") as fp:
                fp.write(text.replace("\r\n", "\n").encode("utf-8"))
                fp.flush()
                os.fsync(fp.fileno())
            eff_mode = (mode & ~0o222) if parent_was_sealed else mode
            os.chmod(tmp, eff_mode)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    finally:
        for d_p, orig_m in reversed(restores):
            try:
                os.chmod(d_p, orig_m)
            except OSError:
                pass


def _unseal_tree(root: Path) -> None:
    if not root.exists() or _is_link(root):
        return
    for cur, dnames, fnames in os.walk(root, topdown=True, followlinks=False):
        cp = Path(cur)
        try:
            os.chmod(cp, 0o755)
        except OSError:
            pass
        for fn in fnames:
            fp = cp / fn
            if not _is_link(fp):
                try:
                    os.chmod(fp, 0o644)
                except OSError:
                    pass


# ---------------------------------------------------------------------------
# Built-in Starter Templates (Mainline + Parallel Branches + Conditional Branches)
# ---------------------------------------------------------------------------

DOMAIN_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "linear_mainline": {
        "id": "linear_mainline",
        "label": "标准三段主干 (G01 → G02 → G03)",
        "summary": "经典三段式主干流转：素材入库 → 分析加工盲审 → 成果终审签批冻结。",
        "workflow_topology": "stage_gate",
        "scope_mode": "scoped_instance",
        "objects": {
            "source": {
                "prefix": "SRC",
                "partition": "source",
                "dir": "10-sources",
                "statuses": ["draft", "active", "archived", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "tags"],
            },
            "analysis": {
                "prefix": "ANA",
                "partition": "analysis",
                "dir": "20-analysis",
                "upstream_types": ["source"],
                "statuses": ["draft", "in_review", "confirmed", "revising", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "upstream_ids", "tags"],
            },
            "deliverable": {
                "prefix": "DLV",
                "partition": "deliverable",
                "dir": "30-deliverables",
                "role": "package",
                "upstream_types": ["analysis", "source"],
                "package_policy": {"member_fields": ["member_ids"], "freeze_rules": [{"types": ["analysis"], "lock": True}]},
                "statuses": ["draft", "in_review", "approved", "frozen", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "member_ids", "upstream_ids", "tags"],
            },
        },
        "review_policy": {
            "enable_carried_pass": True,
            "max_rounds_before_escalate": 3,
            "forbid_self_review": False,
            "require_verdict_note": True,
        },
        "gates": [
            {
                "id": "G01",
                "name": "资料入库",
                "required_objects": ["source"],
                "status_in": {"source": ["active", "archived"]},
                "question_policy": "D->G03",
            },
            {
                "id": "G02",
                "name": "分析盲审",
                "depends_on": ["G01"],
                "required_objects": ["analysis"],
                "status_in": {"analysis": ["confirmed", "in_review"]},
                "enforce_upstream_freshness": True,
                "question_policy": "D->G03",
                "rubric": "rubrics/g02-analysis-review.md",
            },
            {
                "id": "G03",
                "name": "终审签批",
                "gate_scope": "package",
                "depends_on": ["G02"],
                "required_objects": ["deliverable"],
                "target_types": ["deliverable", "analysis"],
                "status_in": {"deliverable": ["in_review", "approved", "frozen"]},
                "enforce_upstream_freshness": True,
                "question_policy": "H",
                "human_signoff_required": True,
                "freeze_on_signoff": True,
                "rubric": "rubrics/g03-final-signoff.md",
                "loopbacks": [{"to": "G02", "label": "终审退回 G02"}],
            },
        ],
        "rubrics": {
            "rubrics/g02-analysis-review.md": "# G02 分析盲审准则\n\n- 核查结论是否有明确的上游 `SRC` 证据支撑。\n- 核查是否存在未解决的逻辑矛盾或占位符。\n",
            "rubrics/g03-final-signoff.md": "# G03 终审签批准则\n\n- 确认全部必清疑问已清零且核心成员卡均已定稿。\n- 人工确认交付边界与质量达标后签批冻结。\n",
        },
    },
    "parallel_branches": {
        "id": "parallel_branches",
        "label": "并行双轨支干 (G01 → G02a ∥ G02b → G03)",
        "summary": "从主干 G01 分叉出技术复核（G02a）与合规评估（G02b）两条并行支干，汇合至 G03 签批。",
        "workflow_topology": "stage_gate",
        "scope_mode": "scoped_instance",
        "objects": {
            "intake": {
                "prefix": "INT",
                "partition": "intake",
                "dir": "10-intake",
                "statuses": ["draft", "active", "archived", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "tags"],
            },
            "tech_review": {
                "prefix": "TRV",
                "partition": "tech_review",
                "dir": "20-tech-review",
                "upstream_types": ["intake"],
                "statuses": ["draft", "in_review", "confirmed", "revising", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "risk_level", "upstream_ids"],
            },
            "biz_review": {
                "prefix": "BRV",
                "partition": "biz_review",
                "dir": "25-biz-review",
                "upstream_types": ["intake"],
                "statuses": ["draft", "in_review", "confirmed", "revising", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "compliance_status", "upstream_ids"],
            },
            "release": {
                "prefix": "REL",
                "partition": "release",
                "dir": "30-releases",
                "role": "package",
                "upstream_types": ["tech_review", "biz_review"],
                "package_policy": {"member_fields": ["member_ids"], "freeze_rules": [{"types": ["tech_review", "biz_review"], "lock": True}]},
                "statuses": ["draft", "in_review", "approved", "frozen", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "member_ids", "upstream_ids"],
            },
        },
        "review_policy": {
            "enable_carried_pass": True,
            "max_rounds_before_escalate": 3,
            "forbid_self_review": False,
            "require_verdict_note": True,
        },
        "gates": [
            {
                "id": "G01",
                "name": "立项受理",
                "required_objects": ["intake"],
                "status_in": {"intake": ["active"]},
                "question_policy": "D->G03",
            },
            {
                "id": "G02a",
                "name": "技术风控",
                "depends_on": ["G01"],
                "required_objects": ["tech_review"],
                "status_in": {"tech_review": ["confirmed", "in_review"]},
                "enforce_upstream_freshness": True,
                "question_policy": "D->G03",
                "rubric": "rubrics/g02a-tech-review.md",
            },
            {
                "id": "G02b",
                "name": "商务合规",
                "depends_on": ["G01"],
                "required_objects": ["biz_review"],
                "status_in": {"biz_review": ["confirmed", "in_review"]},
                "enforce_upstream_freshness": True,
                "question_policy": "D->G03",
                "rubric": "rubrics/g02b-biz-review.md",
            },
            {
                "id": "G03",
                "name": "汇合终审",
                "gate_scope": "package",
                "depends_on": ["G02a", "G02b"],
                "required_objects": ["release"],
                "target_types": ["release", "tech_review", "biz_review"],
                "status_in": {"release": ["in_review", "approved", "frozen"]},
                "enforce_upstream_freshness": True,
                "question_policy": "H",
                "human_signoff_required": True,
                "freeze_on_signoff": True,
                "rubric": "rubrics/g03-merge-signoff.md",
                "loopbacks": [
                    {"to": "G02a", "label": "技术复核退 G02a"},
                    {"to": "G02b", "label": "合规审查退 G02b"},
                ],
            },
        ],
        "rubrics": {
            "rubrics/g02a-tech-review.md": "# G02a 技术风控复核准则\n\n- 核查技术方案可行性、关键依赖与回滚路径。\n",
            "rubrics/g02b-biz-review.md": "# G02b 商务合规评审准则\n\n- 核查合规红线、收益边界与干系人影响。\n",
            "rubrics/g03-merge-signoff.md": "# G03 汇合终审准则\n\n- 确认技术支干与商务合规结论一致且疑问清零。\n",
        },
    },
    "conditional_dispatch": {
        "id": "conditional_dispatch",
        "label": "条件分流支干 (G01 → G02 → G03[标准/加急])",
        "summary": "终审门禁按交付包 track 自动走标准深度审核或加急快速通道。",
        "workflow_topology": "stage_gate",
        "scope_mode": "scoped_instance",
        "objects": {
            "brief": {
                "prefix": "BRF",
                "partition": "brief",
                "dir": "10-brief",
                "statuses": ["draft", "confirmed", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "tags"],
            },
            "work": {
                "prefix": "WRK",
                "partition": "work",
                "dir": "20-work",
                "upstream_types": ["brief"],
                "statuses": ["draft", "in_review", "confirmed", "revising", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "upstream_ids"],
            },
            "package": {
                "prefix": "PKG",
                "partition": "package",
                "dir": "30-packages",
                "role": "package",
                "upstream_types": ["work", "brief"],
                "package_policy": {"member_fields": ["member_ids"], "freeze_rules": [{"types": ["work"], "lock": True}]},
                "statuses": ["draft", "in_review", "approved", "frozen", "offline", "retired"],
                "required": ["title", "track"],
                "optional": ["summary", "member_ids", "upstream_ids"],
                "enums": {"track": ["standard", "expedited"]},
                "defaults": {"track": "standard"},
            },
        },
        "review_policy": {
            "enable_carried_pass": True,
            "max_rounds_before_escalate": 3,
            "forbid_self_review": False,
            "require_verdict_note": True,
        },
        "gates": [
            {
                "id": "G01",
                "name": "需求受理",
                "required_objects": ["brief"],
                "status_in": {"brief": ["confirmed"]},
                "question_policy": "D->G03",
            },
            {
                "id": "G02",
                "name": "执行校验",
                "depends_on": ["G01"],
                "required_objects": ["work"],
                "status_in": {"work": ["confirmed", "in_review"]},
                "enforce_upstream_freshness": True,
                "question_policy": "D->G03",
                "rubric": "rubrics/g02-work-check.md",
            },
            {
                "id": "G03",
                "name": "条件终审",
                "gate_scope": "package",
                "depends_on": ["G02"],
                "required_objects": ["package"],
                "target_types": ["package", "work"],
                "status_in": {"package": ["in_review", "approved", "frozen"]},
                "enforce_upstream_freshness": True,
                "question_policy": "H",
                "human_signoff_required": True,
                "freeze_on_signoff": True,
                "conditional_checks": [
                    {"when": 'pkg.track == "standard"', "required_objects": ["work", "package"], "rubric": "rubrics/g03-standard.md"},
                    {"when": 'pkg.track == "expedited"', "required_objects": ["package"], "rubric": "rubrics/g03-expedited.md"},
                ],
                "loopbacks": [{"to": "G02", "label": "终审退回 G02"}],
            },
        ],
        "rubrics": {
            "rubrics/g02-work-check.md": "# G02 执行校验准则\n\n- 核查产出完整性与上游 `BRF` 需求对齐度。\n",
            "rubrics/g03-standard.md": "# G03 标准轨全量终审准则\n\n- 逐项核对完整工作卡、风险边界与验收证据。\n",
            "rubrics/g03-expedited.md": "# G03 加急轨快速放行准则\n\n- 核查核心变更与止损回滚预案，确认风险可控后签批。\n",
        },
    },
    "blank_custom": {
        "id": "blank_custom",
        "label": "极简骨架 (G01 → G02)",
        "summary": "最小双门禁起点，适合按需对话扩展主干与支干。",
        "workflow_topology": "stage_gate",
        "scope_mode": "scoped_instance",
        "objects": {
            "item": {
                "prefix": "ITM",
                "partition": "item",
                "dir": "10-items",
                "statuses": ["draft", "active", "confirmed", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "tags"],
            },
            "output": {
                "prefix": "OUT",
                "partition": "output",
                "dir": "20-outputs",
                "role": "package",
                "upstream_types": ["item"],
                "package_policy": {"member_fields": ["member_ids"], "freeze_rules": [{"types": ["item"], "lock": True}]},
                "statuses": ["draft", "in_review", "approved", "frozen", "offline", "retired"],
                "required": ["title"],
                "optional": ["summary", "member_ids", "upstream_ids"],
            },
        },
        "review_policy": {
            "enable_carried_pass": True,
            "max_rounds_before_escalate": 3,
            "forbid_self_review": False,
        },
        "gates": [
            {
                "id": "G01",
                "name": "输入建卡",
                "required_objects": ["item"],
                "status_in": {"item": ["active", "confirmed"]},
                "question_policy": "D->G02",
            },
            {
                "id": "G02",
                "name": "审定签批",
                "gate_scope": "package",
                "depends_on": ["G01"],
                "required_objects": ["output"],
                "status_in": {"output": ["in_review", "approved", "frozen"]},
                "question_policy": "H",
                "human_signoff_required": True,
                "freeze_on_signoff": True,
            },
        ],
        "rubrics": {},
    },
}


SYSTEM_SUBDIRS_V2 = ["assets", "templates", "archives", "logs", "history", "state", "tmp"]
SPECIAL_DECISION_DIR = "M01-decision"
SPECIAL_SYSTEM_DIR = "S10-system"
SPECIAL_WORKBENCH_DIR = "M02-workbench"
_MANIFEST_NAME_RE = re.compile(r"^MAI?NIFEST-.*\.md$", re.IGNORECASE)
FLAT_TASK_ID_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)-(\d{4})-([0-9a-f]{8})$")
EPHEMERAL_TASK_ID_RE = re.compile(r"^(\d{4})-([A-Za-z][A-Za-z0-9_-]*)-([0-9a-f]{8})$")
LEGACY_EPHEMERAL_TASK_ID_RE = re.compile(r"^(\d{4})-([0-9a-f]{8})$")
_FALLBACK_FIXED_DIRS: Dict[str, List[str]] = {
    "GewuResearch": ["G01-dropzone", "G02-source", "G03-slices", "G04-atoms", "G05-moc", "G06-artifacts"],
    "GewuProduct": [
        "G01-dropzone", "G01-dropzone/doc-prd", "G01-dropzone/doc-ref", "G02-source", "G03-slices", "G04-figures",
        "G05-strategy", "G06-scenario", "G07-requirement", "G08-group", "G09-components", "G10-pages",
        "G11-data-rule", "G12-prototype", "G13-spec", "M03-exports",
    ],
}


def _extract_blueprint_legacy_partitions(dom_dir: Path) -> List[str]:
    """Read optional layout.legacy_partitions from blueprint.yaml (stripped from schema/layout.yaml for sealed kernel compat)."""
    bp = dom_dir / "blueprint.yaml"
    if not bp.is_file() or _is_link(bp):
        return []
    try:
        doc = _parse_yaml(bp.read_text("utf-8-sig", errors="replace"))
        lay = doc.get("layout") if isinstance(doc, Mapping) and isinstance(doc.get("layout"), Mapping) else {}
        raw = lay.get("legacy_partitions")
        if isinstance(raw, list):
            return [str(x).strip().strip("/") for x in raw if isinstance(x, str) and x.strip().strip("/")]
    except Exception:  # noqa: BLE001
        pass
    return []


def _resolve_domain_layout_dirs(
    domain_id: str,
    *,
    dom_dir: Optional[Path] = None,
    ws_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Dynamically resolve partition/zone/system dirs from <Domain>/schema/layout.yaml (+ blueprint.yaml legacy_partitions)."""
    dpath = dom_dir
    if dpath is None:
        ws = ws_root.resolve() if ws_root is not None else Path(__file__).resolve().parents[1]
        cand = ws / domain_id
        if cand.is_dir() and not _is_link(cand):
            dpath = cand
    lay: Dict[str, Any] = {}
    legacy_parts: List[str] = []
    if dpath is not None:
        lp = dpath / "schema/layout.yaml"
        if lp.is_file() and not _is_link(lp):
            try:
                parsed = _parse_yaml(lp.read_text("utf-8-sig", errors="replace"))
                if isinstance(parsed, Mapping):
                    lay = dict(parsed)
            except Exception:  # noqa: BLE001
                lay = {}
        legacy_parts = _extract_blueprint_legacy_partitions(dpath)

    if not lay:
        fb = list(_FALLBACK_FIXED_DIRS.get(domain_id) or [])
        return {
            "fixed_dirs": fb,
            "partitions": {},
            "zones": {},
            "legacy_partitions": legacy_parts,
            "system_dir": SPECIAL_SYSTEM_DIR,
            "system_subdirs": list(SYSTEM_SUBDIRS_V2),
            "staging_dir": "G01-dropzone" if fb else "",
            "from_schema": False,
        }

    sdir = str(lay.get("system_dir") or SPECIAL_SYSTEM_DIR).strip("/") or SPECIAL_SYSTEM_DIR
    ssubs = [str(s).strip("/") for s in (lay.get("system_subdirs") or SYSTEM_SUBDIRS_V2) if str(s).strip("/")]
    zones = lay.get("zones") if isinstance(lay.get("zones"), Mapping) else {}
    parts = lay.get("partitions") if isinstance(lay.get("partitions"), Mapping) else {}
    init_dirs = [str(d).strip("/") for d in (lay.get("init_dirs") or []) if str(d).strip("/")]
    skip_common = {sdir, SPECIAL_DECISION_DIR, SPECIAL_WORKBENCH_DIR}

    ordered: List[str] = []
    staging_dir = ""
    # 1. Staging zones (+ declared subdirs)
    for zk, zv in zones.items():
        zname = str(zk).strip("/")
        if not zname or not isinstance(zv, Mapping):
            continue
        if str(zv.get("kind") or "") == "staging":
            if not staging_dir:
                staging_dir = zname
            if zname not in ordered:
                ordered.append(zname)
            for sub in (zv.get("subdirs") or []):
                sp = f"{zname}/{str(sub).strip('/')}"
                if sp not in ordered:
                    ordered.append(sp)
    # 2. Partitions and init_dirs sorted naturally by prefix (G02.., G03.., G04..)
    stage_candidates: List[str] = []
    for v in parts.values():
        pv = str(v).strip("/")
        if pv and pv not in skip_common and pv not in stage_candidates:
            stage_candidates.append(pv)
    for idir in init_dirs:
        if idir and idir not in skip_common and idir not in stage_candidates:
            stage_candidates.append(idir)
    stage_candidates.sort(key=lambda s: (0 if re.match(r"^G\d+", s) else 1, s))
    for sc in stage_candidates:
        if sc not in ordered:
            ordered.append(sc)
    # 3. Output zones (e.g. M03-exports)
    for zk, zv in zones.items():
        zname = str(zk).strip("/")
        if zname and isinstance(zv, Mapping) and str(zv.get("kind") or "") == "output" and zname not in skip_common:
            if zname not in ordered:
                ordered.append(zname)

    return {
        "fixed_dirs": ordered,
        "partitions": {str(k): str(v).strip("/") for k, v in parts.items() if str(v).strip("/")},
        "zones": dict(zones),
        "legacy_partitions": legacy_parts,
        "system_dir": sdir,
        "system_subdirs": ssubs,
        "staging_dir": staging_dir,
        "from_schema": True,
    }


def _build_atlas_prj_dataviewjs(domain_id: str = "GewuResearch", *, dom_dir: Optional[Path] = None) -> str:
    """Dynamically build MANIFEST dataviewjs block from <Domain>/schema/layout.yaml partitions & legacy_partitions."""
    linfo = _resolve_domain_layout_dirs(domain_id, dom_dir=dom_dir)
    parts = linfo.get("partitions") or {}
    sdir = str(linfo.get("system_dir") or SPECIAL_SYSTEM_DIR)
    zones = linfo.get("zones") or {}
    staging = str(linfo.get("staging_dir") or "G01-dropzone")
    skip_dirs = [f"/{sdir}/", "/_inactive/"]
    if staging:
        skip_dirs.append(f"/{staging}/")
    for fd in linfo.get("fixed_dirs") or []:
        if "slice" in fd.lower() and f"/{fd}/" not in skip_dirs:
            skip_dirs.append(f"/{fd}/")
    if "/G03-slices/" not in skip_dirs:
        skip_dirs.append("/G03-slices/")
    where_clause = " && ".join(f'!p.file.path.includes("{sd}")' for sd in skip_dirs)

    src_dir = parts.get("source") or "G02-source"
    atm_dir = parts.get("atomic") or "G04-atoms"
    moc_dir = parts.get("moc") or "G05-moc"
    art_dir = parts.get("artifact") or "G06-artifacts"
    sec_lines = [
        f'  ["{src_dir}（来源与问询）", "{src_dir}", ["编号", "文档", "类型", "状态", "审批/已读", "更新时间"], p => [p.id ?? "", docLink(p), p.object_type ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byName],',
        f'  ["{atm_dir}（原子与书签）", "{atm_dir}", ["编号", "文档", "认识论", "状态", "审批/已读", "更新时间"], p => [p.id ?? "", docLink(p), p.epistemic_type ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byName],',
        f'  ["{moc_dir}（概念地图）", "{moc_dir}", ["编号", "文档", "覆盖领域", "状态", "审批/已读", "更新时间"], p => [p.id ?? "", docLink(p), p.coverage_domain ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byName],',
        f'  ["{art_dir}（成果物与图解）", "{art_dir}", ["编号", "文档", "框架/类型", "状态", "审批/已读", "更新时间"], p => [p.id ?? "", docLink(p), p.report_framework ?? p.figure_kind ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byRound],',
    ]
    seen_subs = {src_dir, atm_dir, moc_dir, art_dir}
    for lp_dir in (linfo.get("legacy_partitions") or []):
        if lp_dir not in seen_subs:
            seen_subs.add(lp_dir)
            sec_lines.append(
                f'  ["{lp_dir}（历史兼容分区）", "{lp_dir}", ["编号", "文档", "类型", "状态", "更新时间"], p => [p.id ?? "", docLink(p), p.object_type ?? "", p.status ?? "", fmtDate(p)], byName],'
            )
    dec_dir = SPECIAL_DECISION_DIR if SPECIAL_DECISION_DIR in zones or not zones else SPECIAL_DECISION_DIR
    wb_dir = SPECIAL_WORKBENCH_DIR if SPECIAL_WORKBENCH_DIR in zones or not zones else SPECIAL_WORKBENCH_DIR
    sec_lines.append(
        f'  ["{dec_dir}（冲突裁决）", "{dec_dir}", ["文档", "状态", "更新时间"], p => [docLink(p), p.status ?? "", fmtDate(p)], byName],'
    )
    sec_lines.append(
        f'  ["{wb_dir}（人类工作台）", "{wb_dir}", ["文档", "子目录", "修改时间"], p => [docLink(p), p.file.folder === base + "/{wb_dir}" ? "-" : p.file.folder.slice((base + "/{wb_dir}/").length), p.file.mtime.toFormat("yyyy-MM-dd HH:mm")], (a, b) => a.file.path.localeCompare(b.file.path)],'
    )
    secs_body = "\n".join(sec_lines)
    return (
        "```dataviewjs\n"
        "const base = dv.current().file.folder;\n"
        f"const pages = dv.pages('\"' + base + '\"').where(p => {where_clause} && p.status !== \"retired\").array();\n"
        'const inDir = (p, sub) => p.file.folder === base + "/" + sub || p.file.folder.startsWith(base + "/" + sub + "/");\n'
        "const docLink = p => p.title ? dv.fileLink(p.file.path, false, String(p.title)) : p.file.link;\n"
        "const fmtDate = p => {\n"
        '  const d = p.updated_at ? (typeof p.updated_at.toFormat === "function" ? p.updated_at : dv.date(String(p.updated_at))) : null;\n'
        '  return d ? d.toFormat("yyyy-MM-dd") : p.file.mtime.toFormat("yyyy-MM-dd");\n'
        "};\n"
        'const byRound = (a, b) => String(a.round ?? "").localeCompare(String(b.round ?? "")) || a.file.name.localeCompare(b.file.name);\n'
        "const byName = (a, b) => a.file.name.localeCompare(b.file.name);\n"
        "const secs = [\n"
        f"{secs_body}\n"
        "];\n"
        "for (const [title, sub, cols, rowFn, cmp] of secs) {\n"
        "  const rows = pages.filter(p => inDir(p, sub)).sort(cmp);\n"
        "  if (!rows.length) continue;\n"
        "  dv.header(3, title);\n"
        "  dv.table(cols, rows.map(rowFn));\n"
        "}\n"
        "```"
    )
_GENERIC_FILLER_TITLES = frozenset({
    "继续", "开始", "你好", "您好", "测试", "随便", "看看", "帮我", "好的", "确定", "确认",
    "hi", "hello", "test", "ok", "yes", "no", "continue", "start",
})


def is_ephemeral_task_id(scope: str) -> bool:
    s = str(scope or "").strip()
    return bool(FLAT_TASK_ID_RE.fullmatch(s) or EPHEMERAL_TASK_ID_RE.fullmatch(s) or LEGACY_EPHEMERAL_TASK_ID_RE.fullmatch(s))


def extract_yymm_hex(task_id: str) -> str:
    s = str(task_id or "").strip()
    m1 = FLAT_TASK_ID_RE.fullmatch(s)
    if m1:
        return f"{m1.group(2)}-{m1.group(3)}"
    m2 = EPHEMERAL_TASK_ID_RE.fullmatch(s)
    if m2:
        return f"{m2.group(1)}-{m2.group(3)}"
    m3 = LEGACY_EPHEMERAL_TASK_ID_RE.fullmatch(s)
    if m3:
        return f"{m3.group(1)}-{m3.group(2)}"
    return ""


def sanitize_short_title(raw: str) -> str:
    """Build a crisp, filesystem-safe short title for YYMM-<Domain>-<short_title> folder naming."""
    s = str(raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"^【[^】]+】\s*", "", s).strip()
    s = re.sub(r"^(?:我要|我想|请帮我|帮我|请|开始|需要|打算|准备)(?:做|研究|调研|分析|梳理|设计|写|写一篇|整理|排查|查看|探讨|学习|了解)?(?:一下|一个|一份)?[：:\s]*", "", s).strip()
    s = re.sub(r"^(?:关于|针对|围绕|如何|怎样|怎么)[：:\s]*", "", s).strip()
    s = re.split(r"[。！？!?；;\n，,]", s, maxsplit=1)[0].strip()
    # Replace unsafe filesystem chars & whitespace with single hyphen
    s = re.sub(r'[\\/:*?"<>|#^\[\](){}《》「」『』“”‘’`~]+', " ", s)
    s = re.sub(r"\s+", "-", s).strip("-._ ")
    s = re.sub(r"-{2,}", "-", s)
    if not s or s.casefold() in _GENERIC_FILLER_TITLES:
        return ""
    if is_ephemeral_task_id(s):
        return ""
    # Allow up to 18 chars; if mixed ASCII+CJK, prefer clean word boundary instead of mid-word chop
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", s))
    max_len = 16 if has_cjk else 20
    if len(s) > max_len:
        cut = s[:max_len]
        # Avoid chopping an ASCII word in half when there is a clean hyphen boundary
        if re.match(r"^[A-Za-z0-9]$", s[max_len:max_len + 1]) and "-" in cut and cut.rfind("-") >= 4:
            cut = cut[:cut.rfind("-")]
        s = cut.rstrip("-._ ")
    if len(s) < 2 or s.casefold() in _GENERIC_FILLER_TITLES:
        return ""
    return s

_ATLAS_PRJ_DATAVIEWJS = _build_atlas_prj_dataviewjs("GewuResearch")


def format_gate_code(raw_id: str) -> str:
    """Normalize gate display code: G1 -> G01, G2a -> G02a, G10 -> G10."""
    s = str(raw_id or "").strip()
    m = re.fullmatch(r"([A-Za-z])(\d)(?!\d)([a-zA-Z_-]*)", s)
    if m:
        return f"{m.group(1).upper()}0{m.group(2)}{m.group(3)}"
    return s


def format_gate_dir_name(raw_id: str, gate_name: str = "") -> str:
    """Build standardized gate secondary directory name: e.g. G01-资料入库, G02a-技术风控."""
    code = format_gate_code(raw_id) or "G01"
    cleaned = re.sub(r"^(?:主干起点|支干\s*[A-Z0-9]*|主干汇合终门)[：:]\s*", "", str(gate_name or "").strip())
    # Keep first crisp phrase before enumeration/parentheses so folder names stay clean
    cleaned = re.split(r"[、，,（(\s及与]", cleaned, maxsplit=1)[0].strip()
    cleaned = re.sub(r"[^\w\u4e00-\u9fa5-]+", "", cleaned)[:16]
    if not cleaned or cleaned.casefold() in (code.casefold(), str(raw_id or "").casefold()):
        return code
    return f"{code}-{cleaned}"


def manifest_filename(domain_id: str, task_id: str, *, origin_task_id: str = "", manifest_stem: str = "") -> str:
    safe_stem = re.sub(r"[^\w\u4e00-\u9fa5-]+", "-", str(manifest_stem or "").strip()).strip("-")
    if safe_stem:
        return f"MANIFEST-{safe_stem}.md"
    yymm_hex = extract_yymm_hex(task_id) or extract_yymm_hex(origin_task_id)
    if yymm_hex:
        return f"MANIFEST-{yymm_hex}.md"
    safe_dom = re.sub(r"[^\w\u4e00-\u9fa5-]+", "-", str(domain_id or "Domain").strip()).strip("-") or "Domain"
    safe_tid = re.sub(r"[^\w\u4e00-\u9fa5-]+", "-", str(task_id or "default").strip()).strip("-") or "default"
    return f"MANIFEST-{safe_tid}.md" if safe_tid.startswith(safe_dom + "-") else f"MANIFEST-{safe_dom}-{safe_tid}.md"


def resolve_task_manifest_path(
    task_dir: Path,
    domain_id: str,
    task_id: str,
    *,
    strict_root_clean: bool = False,
    origin_task_id: str = "",
    manifest_stem: str = "",
) -> Path:
    """Resolve MANIFEST-*.md safely without polluting strict_root_clean scope roots."""
    fname = manifest_filename(domain_id, task_id, origin_task_id=origin_task_id, manifest_stem=manifest_stem)
    if not strict_root_clean:
        if task_dir.is_dir() and not _is_link(task_dir):
            for cand in (task_dir / fname, task_dir / fname.replace("MANIFEST-", "MAINIFEST-", 1)):
                if cand.is_file() and not _is_link(cand):
                    return cand
            for p in sorted(task_dir.iterdir()):
                if p.is_file() and not _is_link(p) and _MANIFEST_NAME_RE.match(p.name):
                    return p
        return task_dir / fname
    # strict_root_clean=True: NEVER place or return a root-level MANIFEST-*.md or create undeclared root dirs
    for sub_d in (
        task_dir / SPECIAL_SYSTEM_DIR / "state",
        task_dir / "90-system" / "state",
        task_dir / SPECIAL_WORKBENCH_DIR,
        task_dir / "60-workbench",
    ):
        if sub_d.is_dir() and not _is_link(sub_d):
            cand_exact = sub_d / fname
            if cand_exact.is_file() and not _is_link(cand_exact):
                return cand_exact
            for p in sorted(sub_d.iterdir()):
                if p.is_file() and not _is_link(p) and _MANIFEST_NAME_RE.match(p.name):
                    return p
    if (task_dir / SPECIAL_SYSTEM_DIR).is_dir() and not _is_link(task_dir / SPECIAL_SYSTEM_DIR):
        return task_dir / SPECIAL_SYSTEM_DIR / "state" / fname
    if (task_dir / "90-system").is_dir() and not _is_link(task_dir / "90-system"):
        return task_dir / "90-system" / "state" / fname
    for wb_cand in (task_dir / SPECIAL_WORKBENCH_DIR, task_dir / "60-workbench"):
        if wb_cand.is_dir() and not _is_link(wb_cand):
            return wb_cand / fname
    return task_dir / "90-system" / "state" / fname


def _parse_json_or_val(raw: Any, default: Any) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith(("{", "[")):
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                pass
    return default


def read_task_manifest(
    task_dir: Path,
    domain_id: str,
    task_id: str,
    *,
    strict_root_clean: bool = False,
) -> Dict[str, Any]:
    mp = resolve_task_manifest_path(task_dir, domain_id, task_id, strict_root_clean=strict_root_clean)
    if not mp.is_file() or _is_link(mp):
        f_def = manifest_filename(domain_id, task_id)
        fallbacks = [
            task_dir / SPECIAL_SYSTEM_DIR / "state" / f_def,
            task_dir / "90-system" / "state" / f_def,
            task_dir / SPECIAL_WORKBENCH_DIR / f_def,
            task_dir / "60-workbench" / f_def,
            task_dir / f_def,
        ]
        found_alt: Optional[Path] = next((a for a in fallbacks if a.is_file() and not _is_link(a)), None)
        if found_alt is None and task_dir.is_dir() and not _is_link(task_dir):
            found_alt = next((p for p in sorted(task_dir.iterdir()) if p.is_file() and not _is_link(p) and _MANIFEST_NAME_RE.match(p.name)), None)
        if found_alt is None:
            return {}
        mp = found_alt
    fm, _body = _read_frontmatter(mp)
    tags_raw = _parse_json_or_val(fm.get("tags"), [])
    if isinstance(tags_raw, str):
        tags = [t.strip() for t in re.split(r"[,，\s]+", tags_raw) if t.strip()]
    elif isinstance(tags_raw, list):
        tags = [str(t).strip() for t in tags_raw if str(t).strip()]
    else:
        tags = []
    gates_meta = _parse_json_or_val(fm.get("gates_json") or fm.get("gates"), [])
    if not isinstance(gates_meta, list):
        gates_meta = []
    signed_delivs = _parse_json_or_val(fm.get("signed_deliverables_json") or fm.get("signed_deliverables"), {})
    if not isinstance(signed_delivs, dict):
        signed_delivs = {}
    gate_signoffs = _parse_json_or_val(fm.get("gate_signoffs_json") or fm.get("gate_signoffs"), {})
    if not isinstance(gate_signoffs, dict):
        gate_signoffs = {}
    return {
        "path": str(mp),
        "filename": mp.name,
        "domain_id": str(fm.get("domain_id") or domain_id),
        "task_id": str(fm.get("task_id") or task_id),
        "origin_task_id": str(fm.get("origin_task_id") or "").strip(),
        "manifest_stem": str(fm.get("manifest_stem") or "").strip(),
        "title": str(fm.get("title") or "").strip(),
        "short_title": str(fm.get("short_title") or "").strip(),
        "summary": str(fm.get("summary") or "").strip(),
        "tags": tags[:16],
        "current_gate": str(fm.get("current_gate") or "").strip(),
        "gates": gates_meta,
        "signed_deliverables": signed_delivs,
        "gate_signoffs": gate_signoffs,
        "updated_at": str(fm.get("updated_at") or "").strip(),
    }


def write_task_manifest(
    task_dir: Path,
    domain_id: str,
    task_id: str,
    data: Mapping[str, Any],
    *,
    strict_root_clean: bool = False,
) -> Path:
    origin_hint = str(data.get("origin_task_id") or "").strip()
    stem_hint = str(data.get("manifest_stem") or "").strip() or extract_yymm_hex(task_id)
    mp = resolve_task_manifest_path(task_dir, domain_id, task_id, strict_root_clean=strict_root_clean, origin_task_id=origin_hint, manifest_stem=stem_hint)
    prev_fm, _ = _read_frontmatter(mp) if (mp.is_file() and not _is_link(mp)) else ({}, "")
    manifest_stem = stem_hint or str(prev_fm.get("manifest_stem") or "").strip()
    domain_title = str(data.get("domain_title") or prev_fm.get("domain_title") or domain_id).strip()
    cli_alias = str(data.get("cli_alias") or prev_fm.get("cli_alias") or "").strip()
    title = str(data.get("title") or prev_fm.get("title") or task_id).strip() or task_id
    short_title = str(data.get("short_title") if "short_title" in data else (prev_fm.get("short_title") or "")).strip()
    summary = str(data.get("summary") if "summary" in data else (prev_fm.get("summary") or "")).strip()
    tags = [str(t).strip().lstrip("#") for t in (data.get("tags") or []) if str(t).strip()][:16]
    cur_gate = str(data.get("current_gate") or prev_fm.get("current_gate") or "").strip()
    gates_meta = list(data.get("gates") or [])
    signed_delivs = dict(data.get("signed_deliverables") or {})
    gate_signoffs = dict(data.get("gate_signoffs") or {})
    now = _utc_iso()
    raw_created = str(data.get("created_at") or prev_fm.get("created_at") or now).strip() or now
    created_at = _to_beijing_iso(raw_created) or now

    gate_rows = "\n".join(
        f"- **{format_gate_code(str(g.get('id') or g.get('raw_id') or ''))}** {g.get('name') or ''} · 状态：`{g.get('status') or 'PENDING'}`"
        for g in gates_meta
        if isinstance(g, Mapping)
    )
    linfo = _resolve_domain_layout_dirs(domain_id)
    fixed_dirs = linfo.get("fixed_dirs") or []
    dir_rows = "\n".join(f"- `{d}/`" for d in fixed_dirs if "/" not in d)
    signed_rows = "\n".join(
        f"- `{rp}` · 门禁 `{info.get('gate_id', '')}` · 签批人 `{info.get('signed_by', 'User')}` ({info.get('signed_at', '')})"
        for rp, info in sorted(signed_delivs.items())
        if isinstance(info, Mapping)
    )
    tag_line = " ".join(f"`#{t}`" for t in tags) if tags else "（待 Agent 结合任务交互生成）"

    is_atlas_prj = (domain_id in ("GewuResearch", "GewuAtlas") and task_id != "default")
    atlas_fm = ""
    atlas_dv_sec = ""
    if is_atlas_prj:
        prj_id = str(prev_fm.get("id") or "").strip()
        if not prj_id.startswith("PRJ-"):
            prj_id = f"PRJ-{hashlib.sha256(f'GewuResearch:{task_id}'.encode('utf-8')).hexdigest()[:8]}"
        rmode = str(prev_fm.get("research_mode") or "interactive_focus").strip() or "interactive_focus"
        cround = str(prev_fm.get("current_round") or "01").strip() or "01"
        pst = str(prev_fm.get("status") or "active").strip() or "active"
        atlas_fm = (
            f"id: {json.dumps(prj_id, ensure_ascii=False)}\n"
            'object_type: "project"\n'
            f"project_id: {json.dumps(task_id, ensure_ascii=False)}\n"
            f"research_mode: {json.dumps(rmode, ensure_ascii=False)}\n"
            f"current_round: {json.dumps(cround, ensure_ascii=False)}\n"
            f"status: {json.dumps(pst, ensure_ascii=False)}\n"
        )
        atlas_dv_sec = f"\n## 课题文档索引\n\n{_build_atlas_prj_dataviewjs(domain_id)}\n"

    extra_meta_fm = ""
    if manifest_stem:
        extra_meta_fm += f"manifest_stem: {json.dumps(manifest_stem, ensure_ascii=False)}\n"
    if short_title:
        extra_meta_fm += f"short_title: {json.dumps(short_title, ensure_ascii=False)}\n"

    md = (
        "---\n"
        f"{atlas_fm}"
        'schema: "gewu.task-manifest/v1"\n'
        f"domain_id: {json.dumps(domain_id, ensure_ascii=False)}\n"
        f"domain_title: {json.dumps(domain_title, ensure_ascii=False)}\n"
        f"cli_alias: {json.dumps(cli_alias, ensure_ascii=False)}\n"
        f"task_id: {json.dumps(task_id, ensure_ascii=False)}\n"
        f"{extra_meta_fm}"
        f"title: {json.dumps(title, ensure_ascii=False)}\n"
        f"summary: {json.dumps(summary, ensure_ascii=False)}\n"
        f"tags: {json.dumps(tags, ensure_ascii=False)}\n"
        f"current_gate: {json.dumps(cur_gate, ensure_ascii=False)}\n"
        f"gates_json: {json.dumps(json.dumps(gates_meta, ensure_ascii=False), ensure_ascii=False)}\n"
        f"signed_deliverables_json: {json.dumps(json.dumps(signed_delivs, ensure_ascii=False), ensure_ascii=False)}\n"
        f"gate_signoffs_json: {json.dumps(json.dumps(gate_signoffs, ensure_ascii=False), ensure_ascii=False)}\n"
        f"created_at: {json.dumps(created_at, ensure_ascii=False)}\n"
        f"updated_at: {json.dumps(now, ensure_ascii=False)}\n"
        "---\n"
        f"# {title}\n\n"
        f"## 域与任务信息\n\n"
        f"| 字段 | 值 |\n"
        f"| :--- | :--- |\n"
        f"| 所属域 | `{domain_id}`（{domain_title}） |\n"
        f"| 任务目录 ID（固定） | `{task_id}` |\n"
        f"| 短标题 | {short_title or '（待生成）'} |\n"
        f"| 当前门禁 | `{format_gate_code(cur_gate) if cur_gate else 'G01'}` |\n"
        f"| 创建时间 | `{created_at}` |\n"
        f"| 更新时间 | `{now}` |\n\n"
        f"## 摘要\n\n"
        f"{summary or '（待 Agent 根据上传文档或对话交互自动生成）'}\n\n"
        f"## 标签\n\n"
        f"{tag_line}\n\n"
        f"## 流程门禁与固定目录\n\n"
        f"{gate_rows or '- （按域门禁定义同步）'}\n\n"
        + (f"### 阶段固定目录（文档固定 ID，除 dropzone/archives/软删除外不移动，只改状态机）\n\n{dir_rows}\n\n" if dir_rows else "")
        + f"### 公共目录\n\n"
        f"- `{SPECIAL_DECISION_DIR}/`：冲突裁决归档\n"
        f"- `{SPECIAL_WORKBENCH_DIR}/`：人类工作台（草稿豁免检查）\n"
        f"- `{SPECIAL_SYSTEM_DIR}/`：`assets`、`templates`、`archives`、`log`、`history`、`state`、`tmp`\n"
        + (f"\n## 已签批交付物\n\n{signed_rows}\n" if signed_rows else "")
        + atlas_dv_sec
    )
    _atomic_write_text(mp, md, mode=0o644)
    return mp


def ensure_task_scaffold(
    task_dir: Path,
    domain_id: str,
    task_id: str,
    gates: Sequence[Mapping[str, Any]],
    *,
    strict_root_clean: bool = False,
    title: str = "",
    summary: str = "",
    tags: Optional[Sequence[str]] = None,
    domain_title: str = "",
    cli_alias: str = "",
) -> Dict[str, Any]:
    """Create standardized flat task layout (G01-dropzone.., M01-decision, M02-workbench, S10-system/*, MANIFEST-YYMM-8hex.md)."""
    task_dir.mkdir(parents=True, exist_ok=True)
    gate_entries: List[Dict[str, Any]] = []
    first_gate_dir = "G01-dropzone"
    linfo = _resolve_domain_layout_dirs(domain_id)
    fixed_dirs = linfo.get("fixed_dirs") or []
    staging_dir = str(linfo.get("staging_dir") or "G01-dropzone")
    for idx, g in enumerate(gates):
        raw_id = str(g.get("id") or f"G{idx + 1}").strip()
        code = format_gate_code(raw_id)
        gname = str(g.get("name") or code).strip()
        gdir = staging_dir if (idx == 0 and staging_dir and fixed_dirs) else format_gate_dir_name(raw_id, gname)
        if idx == 0:
            first_gate_dir = gdir
        gate_entries.append({
            "id": code,
            "raw_id": raw_id,
            "name": gname,
            "dir": gdir,
            "status": "PENDING",
        })

    if not strict_root_clean:
        sdir_eff = str(linfo.get("system_dir") or SPECIAL_SYSTEM_DIR)
        ssubs_eff = list(linfo.get("system_subdirs") or SYSTEM_SUBDIRS_V2)
        (task_dir / SPECIAL_DECISION_DIR).mkdir(parents=True, exist_ok=True)
        (task_dir / SPECIAL_WORKBENCH_DIR).mkdir(parents=True, exist_ok=True)
        for sub in ssubs_eff:
            (task_dir / sdir_eff / sub).mkdir(parents=True, exist_ok=True)
        if fixed_dirs:
            for fd in fixed_dirs:
                (task_dir / fd).mkdir(parents=True, exist_ok=True)
        else:
            for ge in gate_entries:
                (task_dir / ge["dir"]).mkdir(parents=True, exist_ok=True)
            (task_dir / staging_dir).mkdir(parents=True, exist_ok=True)

    existing = read_task_manifest(task_dir, domain_id, task_id, strict_root_clean=strict_root_clean)
    merged = {
        "domain_title": domain_title or existing.get("domain_title") or domain_id,
        "cli_alias": cli_alias or existing.get("cli_alias") or "",
        "manifest_stem": existing.get("manifest_stem") or extract_yymm_hex(task_id),
        "title": title or existing.get("title") or task_id,
        "short_title": existing.get("short_title") or "",
        "summary": summary or existing.get("summary") or "",
        "tags": list(tags) if tags is not None else list(existing.get("tags") or []),
        "current_gate": existing.get("current_gate") or (gate_entries[0]["raw_id"] if gate_entries else "G01"),
        "gates": existing.get("gates") or gate_entries,
        "signed_deliverables": existing.get("signed_deliverables") or {},
        "gate_signoffs": existing.get("gate_signoffs") or {},
    }
    mp = write_task_manifest(task_dir, domain_id, task_id, merged, strict_root_clean=strict_root_clean)
    return {
        "manifest_path": mp,
        "first_gate_dir": first_gate_dir,
        "manifest": merged,
    }


def extract_metadata_from_text(text: str, *, filename: str = "", fallback_title: str = "") -> Dict[str, Any]:
    """Deterministically extract crisp title, summary, and tags from a document or chat prompt."""
    raw = str(text or "").replace("\r\n", "\n").strip()
    title = ""
    summary = ""
    tags: List[str] = []

    body = raw
    if raw.startswith("---\n"):
        end = raw.find("\n---\n", 4)
        if end > 0:
            fm_txt = raw[4:end]
            body = raw[end + 5:]
            for ln in fm_txt.splitlines():
                m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", ln)
                if not m:
                    continue
                k = m.group(1).strip().lower()
                v = m.group(2).strip().strip("\"'")
                if k == "title" and v and not title:
                    title = v[:48]
                elif k in ("summary", "description", "intro") and v and not summary:
                    summary = v[:160]
                elif k == "tags" and v:
                    parsed = _parse_json_or_val(v, None)
                    if isinstance(parsed, list):
                        tags.extend(str(x).strip().lstrip("#") for x in parsed if str(x).strip())
                    else:
                        tags.extend(t.strip().lstrip("#") for t in re.split(r"[,，\s]+", v) if t.strip())

    # Strip chat prompt wrappers like 【G01b 交互 · ...】我想做：
    clean_body = re.sub(r"^【[^】]+】\s*", "", body.strip())
    clean_body = re.sub(r"^(?:我要|我想|请帮我|帮我|请|开始|需要|打算|准备)(?:做|研究|调研|分析|梳理|设计|写|写一篇|整理|排查|查看|探讨|学习|了解)?(?:一下|一个|一份)?[：:\s]*", "", clean_body).strip()

    # Extract explicit hashtags #标签
    for m_ht in re.finditer(r"(?:^|\s)#([\w\u4e00-\u9fa5-]{2,18})", clean_body):
        tags.append(m_ht.group(1).strip())

    # Extract title from first Markdown heading or first short sentence
    prose_lines: List[str] = []
    for ln in clean_body.splitlines():
        s = ln.strip()
        if not s or s.startswith("---") or s.startswith("```"):
            continue
        if s.startswith("#"):
            h = s.lstrip("#").strip()
            if h and not title:
                title = h[:48]
            continue
        s_plain = re.sub(r"[*`>\[\]]+", "", s).strip()
        if s_plain and not s_plain.startswith("来源：http"):
            prose_lines.append(s_plain)

    if not title and prose_lines:
        first_seg = re.split(r"[。！？!?；;\n]", prose_lines[0], maxsplit=1)[0].strip()
        if len(first_seg) > 28 and re.search(r"[，,]", first_seg):
            clause = re.split(r"[，,]", first_seg, maxsplit=1)[0].strip()
            if len(clause) >= 4:
                first_seg = clause
        title = first_seg[:36]
    if not title and filename:
        stem = Path(filename).stem
        stem = re.sub(r"^(?:web-|brief-|doc-)", "", stem, flags=re.I)
        stem = re.sub(r"-[0-9a-f]{4,8}$", "", stem)
        title = stem.replace("_", " ").replace("-", " ").strip()[:40]
    if not title:
        title = fallback_title

    if not summary and prose_lines:
        joined = " ".join(prose_lines)
        summary = re.sub(r"\s+", " ", joined).strip()[:160]

    explicit_tags_raw = list(tags)

    # Auto-derive crisp tags from title/summary ONLY when no explicit tags were provided
    if not tags:
        stop_words = {
            "我们", "需要", "一个", "进行", "以及", "关于", "研究", "分析", "设计", "系统", "方案", "文档", "报告",
            "任务", "流程", "项目", "内容", "主要", "如何", "支持", "可以", "通过", "基于", "相关", "探讨", "实现",
            "继续", "执行", "开始", "停止", "重试", "确认", "好的", "收到", "谢谢", "看看", "状态", "什么状态", "什么状态了",
            "问题描述", "描述一下", "这个问题", "优化了", "进展", "目前", "现在", "一下", "这里", "这个", "那个",
            "the", "and", "for", "with", "this", "that", "ok", "yes", "continue",
        }
        cand_src = title or summary
        # Split on punctuation and common Chinese particles/conjunctions so phrases stay intact
        parts = re.split(r"[\s,，。、；;：:（）()【】\[\]/|]+|(?:如何|基于|关于|实现|探讨|研究|分析|与|和|及|的|在|对|中|为)", cand_src)
        for p in parts:
            tl = p.strip()
            if not tl or tl.lower() in stop_words or tl in tags or len(tl) < 2 or len(tl) > 12:
                continue
            tags.append(tl)
            if len(tags) >= 4:
                break

    dedup_explicit: List[str] = []
    for t in explicit_tags_raw:
        ts = t.strip().lstrip("#")[:18]
        if ts and ts not in dedup_explicit:
            dedup_explicit.append(ts)

    dedup_tags: List[str] = []
    for t in tags:
        ts = t.strip().lstrip("#")[:18]
        if ts and ts not in dedup_tags:
            dedup_tags.append(ts)
    short_title = sanitize_short_title(title if title != fallback_title else "")
    if not short_title and dedup_tags:
        short_title = sanitize_short_title("-".join(dedup_tags[:2]))
    return {
        "title": title,
        "short_title": short_title,
        "summary": summary,
        "tags": dedup_tags[:6],
        "explicit_tags": dedup_explicit[:8],
    }


def match_file_to_gate(
    short_path: str,
    display_name: str,
    card_id: str,
    object_type: str,
    bucket: str,
    gates: Sequence[Mapping[str, Any]],
    objects: Mapping[str, Mapping[str, Any]],
) -> str:
    """Deterministically map a task file to its owning gate raw ID."""
    if not gates:
        return ""
    sp = str(short_path or "").strip().lstrip("/")
    sp_l = sp.lower()
    cid_u = str(card_id or "").upper()
    dn_u = str(display_name or "").upper()
    first_part = sp.split("/", 1)[0] if sp else ""

    # 1. Exact gate secondary directory match: G01-xxx/... or G02a-xxx/...
    m_gdir = re.match(r"^(G\d+[a-zA-Z]?)(?:[-_]|$)", first_part, re.I)
    if m_gdir:
        g_code = format_gate_code(m_gdir.group(1))
        for g in gates:
            gid = str(g.get("id") or "")
            if format_gate_code(gid).casefold() == g_code.casefold():
                return gid

    # 2. G01 dropzone files always belong to the first gate
    if "g01a-dropzone" in sp_l or "00-dropzone" in sp_l or "dropzone" in sp_l:
        return str(gates[0].get("id") or "")

    # 3. Match by gate required_objects / target_types / status_in -> object_type, dir, or prefix
    for g in gates:
        gid = str(g.get("id") or "")
        obj_keys: Set[str] = set()
        for k in (g.get("required_objects") or []):
            obj_keys.add(str(k))
        for k in (g.get("target_types") or []):
            obj_keys.add(str(k))
        st_in = g.get("status_in")
        if isinstance(st_in, Mapping):
            for k in st_in.keys():
                obj_keys.add(str(k))
        if object_type and object_type in obj_keys:
            return gid
        for ok in obj_keys:
            osp = objects.get(ok) if isinstance(objects, Mapping) else None
            if not isinstance(osp, Mapping):
                continue
            odir = str(osp.get("dir") or "").strip("/").lower()
            opfx = str(osp.get("prefix") or "").strip().upper()
            if odir and (sp_l == odir or sp_l.startswith(odir + "/") or ("/" + odir + "/") in ("/" + sp_l)):
                return gid
            if opfx and (cid_u.startswith(opfx + "-") or dn_u.startswith(opfx + "-")):
                return gid

    if bucket == "deliverables":
        return str(gates[-1].get("id") or "")
    return str(gates[0].get("id") or "")


def compute_task_deliverable_signoffs(
    task_dir: Path,
    domain_id: str,
    gates: Sequence[Mapping[str, Any]],
    objects: Mapping[str, Mapping[str, Any]],
    manifest: Mapping[str, Any],
    data_root: Path,
) -> Dict[str, Dict[str, Any]]:
    """Compute per-gate deliverable counts & signed counts for a task directory."""
    signed_map = manifest.get("signed_deliverables") if isinstance(manifest.get("signed_deliverables"), Mapping) else {}
    gate_signoffs = manifest.get("gate_signoffs") if isinstance(manifest.get("gate_signoffs"), Mapping) else {}
    stats: Dict[str, Dict[str, Any]] = {
        str(g.get("id") or ""): {"total": 0, "signed": 0, "all_signed": False, "files": []}
        for g in gates if str(g.get("id") or "")
    }
    skip = {"90-system", SPECIAL_SYSTEM_DIR, "_inactive", "00-index", "G03-slices", "slices", "21-slices", "30-slices", "20-assets", "10-origin", SPECIAL_WORKBENCH_DIR, "K02-workbench", "60-workbench"}
    if task_dir.is_dir() and not _is_link(task_dir):
        for cur, dnames, fnames in os.walk(task_dir, topdown=True, followlinks=False):
            cp = Path(cur)
            rel_cur = "" if cp == task_dir else cp.relative_to(task_dir).as_posix()
            dnames[:] = [
                dn for dn in sorted(dnames)
                if not dn.startswith(".") and dn not in skip and not _is_link(cp / dn)
                and not (domain_id in ("GewuResearch", "GewuAtlas") and rel_cur == "" and dn == "50-projects")
            ]
            for fn in sorted(fnames):
                if fn.startswith(".") or fn == "_PEER_ORIGIN.json" or fn.endswith(".base") or _MANIFEST_NAME_RE.match(fn):
                    continue
                if not fn.endswith((".md", ".txt", ".json", ".yaml", ".csv")):
                    continue
                fp = cp / fn
                if _is_link(fp) or not fp.is_file():
                    continue
                short_p = fp.relative_to(task_dir).as_posix()
                try:
                    rel_p = fp.relative_to(data_root.resolve()).as_posix()
                except ValueError:
                    rel_p = short_p
                m_cid = re.match(r"^([A-Za-z]{2,8}-[0-9a-zA-Z]{4,16})(?:[-.]|$)", fn)
                cid = m_cid.group(1) if m_cid else ""
                fm, _ = _read_frontmatter(fp) if fn.endswith(".md") else ({}, "")
                otype = str(fm.get("object_type") or "").strip()
                bucket = "deliverables" if any(p in short_p.lower() for p in ("30-artifacts", "30-deliverables", "30-releases", "30-packages", "20-outputs", "50-specs", "sys/", "proc/", "dlv/", "dec/", "msg/")) else "drafts"
                gid = match_file_to_gate(short_p, fn[:-3] if fn.endswith(".md") else fn, cid, otype, bucket, gates, objects)
                if gid in stats:
                    is_signed = (rel_p in signed_map) or (short_p in signed_map)
                    stats[gid]["total"] += 1
                    if is_signed:
                        stats[gid]["signed"] += 1
                    stats[gid]["files"].append({"rel_path": rel_p, "short_path": short_p, "signed": is_signed})
    for gid, st in stats.items():
        if (st["total"] > 0 and st["signed"] >= st["total"]) or bool(gate_signoffs.get(gid)) or bool(gate_signoffs.get(format_gate_code(gid))):
            st["all_signed"] = True
    return stats


def _normalize_gate_status(raw_status: Any) -> str:
    st = str(raw_status or "PENDING").strip().upper()
    if st in ("PASS", "PASSED", "WARN_PASS"):
        return "PASSED"
    return st or "PENDING"


def _is_gate_passed_status(raw_status: Any) -> bool:
    return _normalize_gate_status(raw_status) == "PASSED"


def apply_deliverable_signoffs_to_gates(
    gate_states: List[Dict[str, Any]],
    gates: Sequence[Mapping[str, Any]],
    signoff_stats: Mapping[str, Mapping[str, Any]],
) -> Tuple[List[Dict[str, Any]], str, List[str], List[str], bool]:
    """Rule: If kernel passed (PASS/PASSED/WARN_PASS) or all deliverables under a gate are signed off, that gate is PASSED."""
    by_id = {str(g.get("id") or ""): dict(g) for g in gate_states if str(g.get("id") or "")}
    merged: List[Dict[str, Any]] = []
    passed_ids: List[str] = []
    awaiting_ids: List[str] = []
    for g in gates:
        gid = str(g.get("id") or "")
        st = dict(by_id.get(gid) or {
            "id": gid,
            "name": str(g.get("name") or gid),
            "status": "PENDING",
            "reason": "",
            "error_code": "",
            "human_signoff_required": bool(g.get("human_signoff_required")),
            "human_signoff": False,
            "pack_digest": "",
        })
        st["status"] = _normalize_gate_status(st.get("status"))
        ss = signoff_stats.get(gid) or {}
        st["deliverable_total"] = int(ss.get("total") or 0)
        st["deliverable_signed"] = int(ss.get("signed") or 0)
        if ss.get("all_signed"):
            st["status"] = "PASSED"
            st["human_signoff"] = True
            st["passed_by_deliverables"] = True
            st.pop("vacuous_bypass", None)
        if _is_gate_passed_status(st["status"]):
            passed_ids.append(gid)
        elif st["status"] in ("AWAITING_HUMAN_SIGNOFF", "PENDING_SIGNOFF", "READY_FOR_SIGNOFF"):
            awaiting_ids.append(gid)
        merged.append(st)

    active_gates = [st for st in merged if not st.get("vacuous_bypass")]
    all_passed = bool(active_gates) and all(_is_gate_passed_status(st["status"]) for st in active_gates)
    cur_gate = ""
    if all_passed:
        cur_gate = active_gates[-1]["id"]
    else:
        for st in active_gates:
            if not _is_gate_passed_status(st["status"]):
                cur_gate = st["id"]
                break
        if not cur_gate and merged:
            cur_gate = merged[0]["id"]
    return merged, cur_gate, passed_ids, awaiting_ids, all_passed


# ---------------------------------------------------------------------------
# Gate DAG Validation & Mainline / Branch Topology Analysis
# ---------------------------------------------------------------------------

def normalize_gate(raw: Mapping[str, Any]) -> Dict[str, Any]:
    gid = str(raw.get("id") or "").strip()
    g: Dict[str, Any] = {
        "id": gid,
        "name": str(raw.get("name") or gid).strip(),
    }
    gs = str(raw.get("gate_scope") or "").strip().lower()
    if gs == "package":
        g["gate_scope"] = "package"
    deps = [str(x).strip() for x in (raw.get("depends_on") or []) if str(x).strip()]
    if deps:
        g["depends_on"] = list(dict.fromkeys(deps))
    req_objs = [str(x).strip() for x in (raw.get("required_objects") or []) if str(x).strip()]
    if req_objs:
        g["required_objects"] = list(dict.fromkeys(req_objs))
    tgt_types = [str(x).strip() for x in (raw.get("target_types") or []) if str(x).strip()]
    if tgt_types:
        g["target_types"] = list(dict.fromkeys(tgt_types))
    inh = [str(x).strip() for x in (raw.get("inherit_pass_from") or []) if str(x).strip()]
    if inh:
        g["inherit_pass_from"] = list(dict.fromkeys(inh))
    st_in_raw = raw.get("status_in")
    if isinstance(st_in_raw, Mapping):
        st_in: Dict[str, List[str]] = {}
        for k, v in st_in_raw.items():
            ks = str(k or "").strip()
            if ks and isinstance(v, list):
                vals = [str(x).strip() for x in v if str(x).strip()]
                if vals:
                    st_in[ks] = list(dict.fromkeys(vals))
        if st_in:
            g["status_in"] = st_in
    if raw.get("enforce_upstream_freshness") is True:
        g["enforce_upstream_freshness"] = True
    qp = str(raw.get("question_policy") or "").strip()
    if qp:
        g["question_policy"] = qp
    if raw.get("human_signoff_required") is True:
        g["human_signoff_required"] = True
    elif raw.get("human_signoff_required") is False:
        g["human_signoff_required"] = False
    if raw.get("freeze_on_signoff") is True:
        g["freeze_on_signoff"] = True
    elif raw.get("freeze_on_signoff") is False:
        g["freeze_on_signoff"] = False
    rub = str(raw.get("rubric") or "").strip()
    if rub:
        g["rubric"] = rub
    # Preserve optional loopback / rollback return arcs (non-DAG return paths for visual & human governance)
    lbs_raw = raw.get("loopbacks")
    if isinstance(lbs_raw, list) and lbs_raw:
        lbs: List[Dict[str, str]] = []
        for lb in lbs_raw:
            if isinstance(lb, Mapping):
                to_id = str(lb.get("to") or "").strip()
                if to_id and _SAFE_GATE_ID_RE.fullmatch(to_id):
                    lbs.append({"to": to_id, "label": str(lb.get("label") or f"退回 {to_id} 返修").strip()[:48]})
            elif isinstance(lb, str) and _SAFE_GATE_ID_RE.fullmatch(lb.strip()):
                to_id = lb.strip()
                lbs.append({"to": to_id, "label": f"退回 {to_id} 返修"})
        if lbs:
            g["loopbacks"] = lbs
    # Preserve hooks/asserts/covered_by if present on existing specs
    if isinstance(raw.get("hooks"), list) and raw["hooks"]:
        g["hooks"] = [str(x).strip() for x in raw["hooks"] if str(x).strip()]
    if isinstance(raw.get("asserts"), list) and raw["asserts"]:
        g["asserts"] = list(raw["asserts"])
    if isinstance(raw.get("covered_by"), list) and raw["covered_by"]:
        g["covered_by"] = list(raw["covered_by"])
    cc_raw = raw.get("conditional_checks")
    if isinstance(cc_raw, list) and cc_raw:
        ccs: List[Dict[str, Any]] = []
        for c in cc_raw:
            if not isinstance(c, Mapping):
                continue
            wh = str(c.get("when") or "").strip()
            if not wh:
                continue
            item: Dict[str, Any] = {"when": wh}
            c_req = [str(x).strip() for x in (c.get("required_objects") or []) if str(x).strip()]
            if c_req:
                item["required_objects"] = list(dict.fromkeys(c_req))
            c_rub = str(c.get("rubric") or "").strip()
            if c_rub:
                item["rubric"] = c_rub
            if isinstance(c.get("hooks"), list) and c["hooks"]:
                item["hooks"] = [str(x).strip() for x in c["hooks"] if str(x).strip()]
            if isinstance(c.get("asserts"), list) and c["asserts"]:
                item["asserts"] = list(c["asserts"])
            ccs.append(item)
        if ccs:
            g["conditional_checks"] = ccs
    return g


_FORGE_GATE_DAG_MOD: Any = None


def _load_forge_gate_dag_mod() -> Optional[Any]:
    global _FORGE_GATE_DAG_MOD
    if _FORGE_GATE_DAG_MOD is not None:
        return _FORGE_GATE_DAG_MOD
    ws_r = Path(__file__).resolve().parents[1]
    gd_p = ws_r / "GewuForge/workshop/gate_dag.py"
    if not gd_p.is_file() or gd_p.is_symlink():
        return None
    try:
        sp = importlib.util.spec_from_file_location("_gewu_forge_gate_dag", str(gd_p))
        if sp and sp.loader:
            mod = importlib.util.module_from_spec(sp)
            sp.loader.exec_module(mod)
            _FORGE_GATE_DAG_MOD = mod
            return mod
    except Exception:  # noqa: BLE001
        return None
    return None


def validate_gates_spec(gates: Sequence[Mapping[str, Any]], objects: Optional[Mapping[str, Any]] = None) -> Tuple[bool, str, str]:
    gd_mod = _load_forge_gate_dag_mod()
    if gd_mod is not None and hasattr(gd_mod, "validate_gates_spec"):
        return gd_mod.validate_gates_spec(gates, objects)
    if not gates:
        return False, "E_GATES_EMPTY", "域至少须包含 1 个门禁节点"
    if len(gates) > 24:
        return False, "E_GATES_LIMIT", "单域门禁节点数上限为 24 个"
    seen: Set[str] = set()
    by_id: Dict[str, Mapping[str, Any]] = {}
    obj_keys = set(objects.keys()) if isinstance(objects, Mapping) else set()
    for g in gates:
        gid = str(g.get("id") or "").strip()
        if not _SAFE_GATE_ID_RE.fullmatch(gid):
            return False, "E_INVALID_GATE_ID", f"门禁编号 '{gid}' 非法（须字母开头，仅含字母/数字/_/-）"
        if gid in seen:
            return False, "E_DUPLICATE_GATE_ID", f"门禁编号 '{gid}' 重复"
        if not str(g.get("name") or "").strip():
            return False, "E_EMPTY_GATE_NAME", f"门禁 '{gid}' 缺少名称"
        gs = str(g.get("gate_scope") or "instance").strip().lower()
        if gs not in ("instance", "package"):
            return False, "E_INVALID_GATE_SCOPE", f"门禁 '{gid}' gate_scope 仅支持 instance 或 package"
        rub = str(g.get("rubric") or "").strip()
        if rub and not _SAFE_RUBRIC_RE.fullmatch(rub):
            return False, "E_INVALID_RUBRIC_PATH", f"门禁 '{gid}' rubric 路径须为 rubrics/<名称>.md：{rub}"
        if obj_keys:
            for ro in (g.get("required_objects") or []):
                if str(ro) not in obj_keys:
                    return False, "E_UNKNOWN_OBJECT_REF", f"门禁 '{gid}' 引用了未定义对象 '{ro}'"
            for tt in (g.get("target_types") or []):
                if str(tt) not in obj_keys:
                    return False, "E_UNKNOWN_OBJECT_REF", f"门禁 '{gid}' target_types 引用了未定义对象 '{tt}'"
            for sk in (g.get("status_in") or {}).keys() if isinstance(g.get("status_in"), Mapping) else []:
                if str(sk) not in obj_keys:
                    return False, "E_UNKNOWN_OBJECT_REF", f"门禁 '{gid}' status_in 引用了未定义对象 '{sk}'"
        for cc in (g.get("conditional_checks") or []):
            if isinstance(cc, Mapping):
                crub = str(cc.get("rubric") or "").strip()
                if crub and not _SAFE_RUBRIC_RE.fullmatch(crub):
                    return False, "E_INVALID_RUBRIC_PATH", f"门禁 '{gid}' 条件支干 rubric 路径非法：{crub}"
        seen.add(gid)
        by_id[gid] = g

    in_deg: Dict[str, int] = {gid: 0 for gid in seen}
    adj: Dict[str, List[str]] = {gid: [] for gid in seen}
    for gid, g in by_id.items():
        for dep in (g.get("depends_on") or []):
            d = str(dep).strip()
            if d == gid:
                return False, "E_GATE_SELF_LOOP", f"门禁 '{gid}' 不能依赖自身"
            if d not in seen:
                return False, "E_UNKNOWN_DEPENDS_ON", f"门禁 '{gid}' 依赖的前置门禁 '{d}' 不存在"
            adj[d].append(gid)
            in_deg[gid] += 1

    q = deque([gid for gid, deg in in_deg.items() if deg == 0])
    visited = 0
    while q:
        cur = q.popleft()
        visited += 1
        for nxt in adj[cur]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                q.append(nxt)
    if visited != len(seen):
        cyc = sorted(gid for gid, deg in in_deg.items() if deg > 0)
        return False, "E_GATE_CYCLE", f"门禁依赖存在环路（{', '.join(cyc)}），必须保持有向无环图（DAG）"
    return True, "", "ok"


def analyze_gate_dag(gates: Sequence[Mapping[str, Any]], domain_id: str = "") -> Dict[str, Any]:
    """Compute layered DAG layout, mainline path, parallel branches, conditional branches & loopback arcs."""
    gd_mod = _load_forge_gate_dag_mod()
    if gd_mod is not None and hasattr(gd_mod, "analyze_gate_dag"):
        return gd_mod.analyze_gate_dag(gates, domain_id=domain_id)
    order = [str(g.get("id") or "") for g in gates if str(g.get("id") or "")]
    by_id = {str(g.get("id") or ""): g for g in gates if str(g.get("id") or "")}
    parents: Dict[str, List[str]] = {gid: [d for d in (by_id[gid].get("depends_on") or []) if d in by_id] for gid in order}
    children: Dict[str, List[str]] = {gid: [] for gid in order}
    for gid, ps in parents.items():
        for p in ps:
            children[p].append(gid)

    # Topological order & longest-path layer assignment
    in_deg = {gid: len(parents[gid]) for gid in order}
    q = deque([gid for gid in order if in_deg[gid] == 0])
    topo: List[str] = []
    depth: Dict[str, int] = {gid: 0 for gid in order}
    pred_longest: Dict[str, str] = {}
    while q:
        u = q.popleft()
        topo.append(u)
        for v in children[u]:
            if depth[u] + 1 > depth[v]:
                depth[v] = depth[u] + 1
                pred_longest[v] = u
            in_deg[v] -= 1
            if in_deg[v] == 0:
                q.append(v)

    has_cycle = len(topo) != len(order)
    for gid in order:
        if gid not in topo:
            topo.append(gid)

    # Identify mainline: backtrack from deepest node (preferring last in declared order on tie)
    mainline_set: Set[str] = set()
    mainline_path: List[str] = []
    if topo:
        max_d = max(depth.values(), default=0)
        deepest = [gid for gid in order if depth.get(gid, 0) == max_d]
        cur = deepest[-1] if deepest else topo[-1]
        guard = 0
        while cur and guard < len(order) + 2:
            mainline_path.append(cur)
            mainline_set.add(cur)
            cur = pred_longest.get(cur, "")
            guard += 1
        mainline_path.reverse()

    # Nodes that share a layer with another node are parallel branches unless on mainline
    layers_map: Dict[int, List[str]] = {}
    for gid in order:
        layers_map.setdefault(depth.get(gid, 0), []).append(gid)

    # Ensure mainline node sits at lane 0 in its layer
    layers: List[List[str]] = []
    for lv in sorted(layers_map.keys()):
        nodes = layers_map[lv]
        nodes.sort(key=lambda x: (0 if x in mainline_set else 1, order.index(x)))
        layers.append(nodes)

    branch_ids = [gid for gid in order if gid not in mainline_set]
    edges: List[Dict[str, Any]] = []
    for gid in order:
        ps = parents[gid]
        for p in ps:
            if p in mainline_set and gid in mainline_set and len(ps) == 1:
                kind = "mainline"
            elif len(ps) > 1:
                kind = "join"
            else:
                kind = "branch"
            edges.append({"from": p, "to": gid, "kind": kind})

    cond_branches: List[Dict[str, Any]] = []
    for gid in order:
        for idx, cc in enumerate(by_id[gid].get("conditional_checks") or []):
            if isinstance(cc, Mapping):
                cond_branches.append({
                    "parent_gate": gid,
                    "index": idx,
                    "when": str(cc.get("when") or ""),
                    "required_objects": list(cc.get("required_objects") or []),
                    "rubric": str(cc.get("rubric") or ""),
                })

    node_roles: Dict[str, str] = {}
    for gid in order:
        if len(parents[gid]) > 1:
            node_roles[gid] = "join"
        elif gid not in mainline_set or len(layers_map.get(depth.get(gid, 0), [])) > 1:
            node_roles[gid] = "mainline" if (gid in mainline_set and len(layers_map.get(depth.get(gid, 0), [])) == 1) else ("parallel_main" if gid in mainline_set else "branch")
        else:
            node_roles[gid] = "mainline"

    loopbacks: List[Dict[str, str]] = []
    seen_lb: Set[Tuple[str, str]] = set()
    for gid in order:
        for lb in (by_id[gid].get("loopbacks") or []):
            if isinstance(lb, Mapping):
                tgt = str(lb.get("to") or "").strip()
                if tgt in by_id and tgt != gid and (gid, tgt) not in seen_lb:
                    seen_lb.add((gid, tgt))
                    loopbacks.append({"from": gid, "to": tgt, "label": str(lb.get("label") or f"退回 {tgt}").strip()})

    # Known built-in governance rollback arcs when not explicitly serialized in YAML
    if not loopbacks:
        did_cf = str(domain_id or "").strip().casefold()
        builtin_lbs: List[Tuple[str, str, str]] = []
        if did_cf == "gewuproduct":
            builtin_lbs = [
                ("G07", "G06", "漏场景退回 G06"),
                ("G12", "G10", "原型不达标退 G10"),
                ("G13", "G12", "终审打回重验"),
            ]
        for fr, to, lbl in builtin_lbs:
            if fr in by_id and to in by_id and (fr, to) not in seen_lb:
                seen_lb.add((fr, to))
                loopbacks.append({"from": fr, "to": to, "label": lbl})

    return {
        "order": order,
        "layers": layers,
        "depth": depth,
        "mainline_ids": mainline_path,
        "branch_ids": branch_ids,
        "node_roles": node_roles,
        "edges": edges,
        "conditional_branches": cond_branches,
        "loopbacks": loopbacks,
        "has_cycle": has_cycle,
        "branch_count": len(branch_ids) + len(cond_branches),
        "loopback_count": len(loopbacks),
    }


# ---------------------------------------------------------------------------
# Domain Discovery & Live Task Flow Aggregation
# ---------------------------------------------------------------------------

def discover_all_domains(ws_root: Path, overlay_root: Optional[Path], env: Optional[Mapping[str, str]] = None) -> List[Dict[str, Any]]:
    """Discover both factory built-in domains and approved overlay declarative domains."""
    ws_res = ws_root.resolve()
    ov_res = overlay_root.resolve() if overlay_root is not None else None
    ckey = (str(ws_res), str(ov_res) if ov_res is not None else "")
    dir_sig = (
        _stat_mt(ws_res),
        _stat_mt(ws_res / "GewuSpace/packages/registry.json"),
        _stat_mt(ov_res),
        _stat_mt(ov_res / "domains") if ov_res is not None else 0,
        _stat_mt(ov_res / "registry.json") if ov_res is not None else 0,
    )
    with _DM_CACHE_LOCK:
        hit = _DISCOVER_DOMAINS_CACHE.get(ckey)
    if hit is not None and hit[0] == dir_sig:
        if all(_stat_mt(Path(p_s) / "DOMAIN.md") == mt for p_s, mt in hit[1]):
            return [dict(d) for d in hit[2]]

    gw_p = ws_root / "gewu"
    eff_env = dict(os.environ if env is None else env)
    if ov_res is not None:
        eff_env["GEWU_OVERLAY_ROOT"] = str(ov_res)

    # Discover built-in domains cleanly via DOMAIN.md + runtime/kernel/cli.py
    domains: List[Dict[str, Any]] = []
    skip_dirs = {"GewuSpace", "GewuWeb", "volumes", "packs", "deploy", "docs", "tests", ".git", ".runtime", ".agents", ".local"}
    if ws_root.is_dir():
        for ch in sorted(ws_root.iterdir()):
            if not ch.is_dir() or _is_link(ch) or ch.name.startswith(".") or ch.name in skip_dirs:
                continue
            dmd = ch / "DOMAIN.md"
            if dmd.is_file() and not _is_link(dmd) and (ch / "runtime/kernel/cli.py").is_file():
                fm, _ = _read_frontmatter(dmd)
                did = str(fm.get("domain_id") or ch.name).strip()
                alias = str(fm.get("cli_alias") or ch.name.lower()).strip().lower()
                domains.append({
                    "domain_id": did,
                    "directory": ch.name,
                    "cli_alias": alias,
                    "title": str(fm.get("title") or did),
                    "workflow_topology": str(fm.get("workflow_topology") or "stage_gate"),
                    "domain_tier": str(fm.get("domain_tier") or "assisted"),
                    "path": ch.resolve(),
                    "is_overlay": False,
                    "editable": False,
                    "is_core": did.casefold() in _CORE_BUILTIN_DOMAINS,
                    "is_preset": did.casefold() in _CORE_BUILTIN_DOMAINS,
                })

    ov_mod = _load_sibling("gewu_dm_ov", "overlay_registry.py")
    if ov_mod is not None and overlay_root is not None:
        base_descs = [{"domain_id": d["domain_id"], "cli_alias": d["cli_alias"], "path": str(d["path"])} for d in domains]
        ov_list, _ = ov_mod.discover_overlay_domains(ws_root, base_descs, eff_env)
        for ov_d in ov_list:
            p = Path(str(ov_d["path"])).resolve()
            fm, _ = _read_frontmatter(p / "DOMAIN.md")
            domains.append({
                "domain_id": str(ov_d["domain_id"]),
                "directory": str(ov_d["directory"]),
                "cli_alias": str(ov_d["cli_alias"]),
                "title": str(fm.get("title") or ov_d.get("title") or ov_d["domain_id"]),
                "workflow_topology": str(fm.get("workflow_topology") or "stage_gate"),
                "domain_tier": "declarative",
                "path": p,
                "is_overlay": True,
                "editable": True,
                "is_core": False,
            })
    _ = gw_p
    dom_mtimes = tuple((str(d["path"]), _stat_mt(Path(d["path"]) / "DOMAIN.md")) for d in domains)
    with _DM_CACHE_LOCK:
        if len(_DISCOVER_DOMAINS_CACHE) >= _MAX_DM_CACHE:
            _DISCOVER_DOMAINS_CACHE.pop(next(iter(_DISCOVER_DOMAINS_CACHE)), None)
        _DISCOVER_DOMAINS_CACHE[ckey] = (dir_sig, dom_mtimes, [dict(d) for d in domains])
    return domains


def _find_domain(domains: Sequence[Mapping[str, Any]], token: str) -> Optional[Dict[str, Any]]:
    key = str(token or "").strip().casefold()
    if not key:
        return None
    for d in domains:
        if key in {
            str(d.get("domain_id") or "").casefold(),
            str(d.get("cli_alias") or "").casefold(),
            str(d.get("directory") or "").casefold(),
        }:
            return dict(d)
    return None


_SAFE_ENTRY_SUBDIR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
_ENTRY_SUBDIR_LABELS: Dict[str, Tuple[str, str, str]] = {
    "doc-prd": ("PRD 需求原件", "📄", "打开本地文件夹 G01-dropzone/doc-prd，直接放入需求原件"),
    "doc-ref": ("REF 参考资料", "📚", "打开本地文件夹 G01-dropzone/doc-ref，直接放入参考资料"),
    "prd": ("PRD 需求原件", "📄", "打开本地 PRD 投递目录"),
    "ref": ("REF 参考资料", "📚", "打开本地 REF 投递目录"),
}


def _normalize_domain_entry(raw: Mapping[str, Any], idx: int, first_gate_code: str) -> Optional[Dict[str, Any]]:
    kind = str(raw.get("kind") or "").strip().lower()
    if kind == "open_dir":
        kind = "upload"
    if kind not in ("upload", "chat", "web_fetch"):
        return None
    suffix = chr(97 + (idx % 26))
    eid = str(raw.get("id") or f"{first_gate_code}{suffix}").strip()
    def_icons = {"upload": "📂", "chat": "💬", "web_fetch": "🌐"}
    def_labels = {"upload": "打开投递目录", "chat": "交互立项", "web_fetch": "Web 下载"}
    subdir = str(raw.get("subdir") or "").strip()
    if subdir and not _SAFE_ENTRY_SUBDIR_RE.fullmatch(subdir):
        subdir = ""
    cmds_out: List[Dict[str, str]] = []
    for c in (raw.get("commands") or []):
        if isinstance(c, Mapping):
            clbl = str(c.get("label") or "").strip()
            ccmd = str(c.get("cmd") or c.get("prompt") or "").strip()
            if clbl and ccmd:
                cmds_out.append({
                    "label": clbl[:32],
                    "cmd": ccmd[:400],
                    "desc": str(c.get("desc") or "").strip()[:100],
                })
    return {
        "id": eid,
        "kind": kind,
        "label": str(raw.get("label") or def_labels[kind]).strip()[:36],
        "icon": str(raw.get("icon") or def_icons[kind]).strip()[:8],
        "hint": str(raw.get("hint") or "").strip()[:160],
        "subdir": subdir,
        "accept": str(raw.get("accept") or "").strip()[:120],
        "prompt": str(raw.get("prompt") or "").strip()[:300],
        "commands": cmds_out,
    }


def resolve_domain_entries(
    layout: Mapping[str, Any],
    gates: Sequence[Mapping[str, Any]],
    domain_id: str = "",
) -> List[Dict[str, Any]]:
    """Resolve declarative domain entry points (upload / chat / web_fetch) from layout.yaml or auto-infer from zones."""
    first_raw = str(gates[0].get("id") or "G01") if gates else "G01"
    first_code = format_gate_code(first_raw)

    # 1. Explicit declarative `entries:` in schema/layout.yaml
    raw_entries = layout.get("entries")
    if isinstance(raw_entries, list) and raw_entries:
        parsed: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_entries[:8]):
            if isinstance(item, Mapping):
                norm = _normalize_domain_entry(item, idx, first_code)
                if norm is not None:
                    parsed.append(norm)
        if parsed:
            return parsed

    # 2. Automatic smart inference from existing layout.yaml `zones` (zero mutation of sealed domains)
    did_cf = str(domain_id or "").strip().casefold()
    zones = layout.get("zones") if isinstance(layout.get("zones"), Mapping) else {}
    staging_zone_name = ""
    staging_zone_cfg: Mapping[str, Any] = {}
    for zname, zcfg in zones.items():
        if isinstance(zcfg, Mapping) and str(zcfg.get("kind") or "").strip().lower() == "staging":
            staging_zone_name = str(zname)
            staging_zone_cfg = zcfg
            break

    if staging_zone_name:
        subdirs = [str(s).strip() for s in (staging_zone_cfg.get("subdirs") or []) if str(s).strip() and _SAFE_ENTRY_SUBDIR_RE.fullmatch(str(s).strip())]
        entries: List[Dict[str, Any]] = []
        if subdirs:
            # e.g. GewuProduct: G01a PRD (doc-prd) + G01b REF (doc-ref) + G01c 交互共创
            for idx, sd in enumerate(subdirs[:4]):
                lbl, ico, hint = _ENTRY_SUBDIR_LABELS.get(sd.lower(), (f"{sd} 上传", "📁", f"上传文件至 {staging_zone_name}/{sd}"))
                entries.append({
                    "id": f"{first_code}{chr(97 + idx)}",
                    "kind": "upload",
                    "label": lbl,
                    "icon": ico,
                    "hint": hint,
                    "subdir": sd,
                    "accept": "",
                    "prompt": "",
                    "commands": [],
                })
            chat_idx = len(entries)
            chat_prompt = "我想设计的产品需求是：" if did_cf == "gewuproduct" else "我想推进的任务是："
            entries.append({
                "id": f"{first_code}{chr(97 + chat_idx)}",
                "kind": "chat",
                "label": "对话共创" if did_cf == "gewuproduct" else "交互立项",
                "icon": "💬",
                "hint": "直接与右侧副驾对话口述需求，无需先准备文件",
                "subdir": "",
                "accept": "",
                "prompt": chat_prompt,
                "commands": [],
            })
            return entries

        # Single staging zone without subdirs (e.g. GewuResearch): Open Folder + Chat + Web Fetch
        entries.append({
            "id": f"{first_code}a",
            "kind": "upload",
            "label": "打开投递目录",
            "icon": "📂",
            "hint": f"在访达 / 文件资源管理器中打开 {staging_zone_name}，直接拖入原件",
            "subdir": "",
            "accept": "",
            "prompt": "",
            "commands": [],
        })
        entries.append({
            "id": f"{first_code}b",
            "kind": "chat",
            "label": "交互立项",
            "icon": "💬",
            "hint": "带着任务上下文连到右侧副驾，先快速对齐研究方向",
            "subdir": "",
            "accept": "",
            "prompt": "我想研究：",
            "commands": [],
        })
        empty_hint = str(staging_zone_cfg.get("empty_hint") or "")
        if did_cf in ("gewuresearch", "gewuatlas") or any(k in empty_hint for k in ("网页", "链接", "URL", "url", "web")):
            entries.append({
                "id": f"{first_code}c",
                "kind": "web_fetch",
                "label": "Web 下载",
                "icon": "🌐",
                "hint": f"粘贴 https:// 网页链接，安全下载正文至 {staging_zone_name}",
                "subdir": "",
                "accept": "",
                "prompt": "",
                "commands": [],
            })
        return entries

    # 3. No staging zone -> Pure interactive / command-driven domains (GewuAudit, GewuTicket, GewuForge, etc.)
    if did_cf == "gewuaudit":
        return [{
            "id": first_code,
            "kind": "chat",
            "label": "交互与审计指令",
            "icon": "🛡️",
            "hint": "本域无文件投递区，直接点击下方快捷指令或通过右侧副驾发起专项审计",
            "subdir": "",
            "accept": "",
            "prompt": "请按 audit-run 技能执行审计：",
            "commands": [
                {"label": "全量安全合规审计", "cmd": "请按 audit-run 技能对当前工作区执行 all 全量安全合规基线审计，并输出报告", "desc": "space-compliance + 全量基线"},
                {"label": "提示词注入排查", "cmd": "请按 audit-injection 技能扫描域总纲、技能与投递区的隐藏注入风险", "desc": "audit-injection"},
                {"label": "命名防混淆审计", "cmd": "请按 audit-naming 技能扫描全空间域名、技能名、门禁名冲突", "desc": "audit-naming"},
            ],
        }]
    if did_cf == "gewuticket":
        return [{
            "id": first_code,
            "kind": "chat",
            "label": "交互与工单指令",
            "icon": "🎫",
            "hint": "通过右侧副驾直接建单、分诊或触发门禁审阅",
            "subdir": "",
            "accept": "",
            "prompt": "请按 ticket-create 技能创建工单：",
            "commands": [
                {"label": "新建 SYS 系统变更单", "cmd": "请按 ticket-create 技能创建一张 SYS 系统变更工单：", "desc": "系统/代码变更立项"},
                {"label": "新建 PROC 协同执行单", "cmd": "请按 ticket-create 技能创建一张 PROC 协同执行工单：", "desc": "跨主体任务派发"},
                {"label": "查看开启中工单", "cmd": "/gewu ticket query --status open", "desc": "只读队列分诊"},
            ],
        }]
    if did_cf == "gewuforge":
        return [{
            "id": first_code,
            "kind": "chat",
            "label": "交互与造域指令",
            "icon": "⚒️",
            "hint": "通过伴游录制或契约草拟构建新业务域",
            "subdir": "",
            "accept": "",
            "prompt": "请帮我构思并草拟一个新的格物业务域：",
            "commands": [
                {"label": "伴游实操录制", "cmd": "请按 forge-companion 技能开启伴游录制，带跑真实业务后自动凝结新域：", "desc": "forge-companion"},
                {"label": "草拟域契约", "cmd": "请按 forge-draft 技能草拟新业务域的 DOMAIN.md 与 schema/*.yaml：", "desc": "forge-draft"},
                {"label": "调用链与效能热检", "cmd": "/gewu forge check --target all --efficiency", "desc": "forge check --efficiency"},
                {"label": "出厂量化认证", "cmd": "请按 forge-certify 技能运行出厂量化认证回归", "desc": "forge-certify"},
            ],
        }]
    return [{
        "id": first_code,
        "kind": "chat",
        "label": "交互启动",
        "icon": "💬",
        "hint": "带着任务上下文连到右侧副驾直接开始",
        "subdir": "",
        "accept": "",
        "prompt": "我想开始处理：",
        "commands": [],
    }]


def _load_domain_schemas(dom_dir: Path, domain_id: str = "") -> Dict[str, Any]:
    sdir = dom_dir / "schema"
    rdir = dom_dir / "rubrics"
    rub_sig: Tuple[Tuple[str, int], ...] = ()
    if rdir.is_dir() and not _is_link(rdir):
        rub_sig = tuple(
            (rp.name, _stat_mt(rp))
            for rp in sorted(rdir.glob("*.md"))
            if rp.is_file() and not _is_link(rp)
        )
    sch_sig = (
        _stat_mt(sdir / "layout.yaml"),
        _stat_mt(sdir / "meta.yaml"),
        _stat_mt(sdir / "lifecycle.yaml"),
        _stat_mt(sdir / "gates.yaml"),
        _stat_mt(rdir),
        rub_sig,
    )
    ckey = (str(dom_dir.resolve()), str(domain_id or dom_dir.name))
    with _DM_CACHE_LOCK:
        hit = _DOMAIN_SCHEMA_CACHE.get(ckey)
        if hit is not None and hit[0] == sch_sig:
            return copy.deepcopy(hit[1])

    rd = lambda fn: _parse_yaml((sdir / fn).read_text("utf-8-sig", errors="replace")) if ((sdir / fn).is_file() and not _is_link(sdir / fn)) else {}
    lay = rd("layout.yaml")
    leg_parts = _extract_blueprint_legacy_partitions(dom_dir)
    if leg_parts and isinstance(lay, dict):
        lay = {**lay, "legacy_partitions": leg_parts}
    meta = rd("meta.yaml")
    lc = rd("lifecycle.yaml")
    gdoc = rd("gates.yaml")
    parts = lay.get("partitions") if isinstance(lay.get("partitions"), dict) else {}
    meta_objs = meta.get("objects") if isinstance(meta.get("objects"), dict) else {}
    lc_objs = lc.get("objects") if isinstance(lc.get("objects"), dict) else {}

    objects: Dict[str, Dict[str, Any]] = {}
    for ot, osp in meta_objs.items():
        if not isinstance(osp, dict):
            continue
        lsp = lc_objs.get(ot) if isinstance(lc_objs.get(ot), dict) else {}
        m = {**osp, **lsp}
        pk = str(m.get("partition") or ot)
        objects[ot] = {
            "prefix": str(m.get("prefix") or ot[:3].upper()),
            "partition": pk,
            "dir": str(m.get("dir") or parts.get(pk) or f"{ot}s"),
            **({"role": str(m["role"])} if m.get("role") else {}),
            "statuses": list(m.get("statuses") or ["draft", "active"]),
            "required": list(dict.fromkeys([*(m.get("required") or []), *(m.get("required_fields") or [])])),
            "optional": list(dict.fromkeys([*(m.get("optional") or []), *(m.get("optional_fields") or [])])),
            **({"upstream_types": list(m["upstream_types"])} if m.get("upstream_types") else {}),
            **({"enums": dict(m["enums"])} if isinstance(m.get("enums"), dict) else {}),
            **({"defaults": dict(m["defaults"])} if isinstance(m.get("defaults"), dict) else {}),
            **({"package_policy": dict(m["package_policy"])} if isinstance(m.get("package_policy"), dict) else {}),
        }

    raw_gates = [normalize_gate(g) for g in (gdoc.get("gates") or []) if isinstance(g, Mapping) and str(g.get("id") or "").strip()]
    review_policy = {k: v for k, v in gdoc.items() if k != "gates"}

    rubrics: Dict[str, str] = {}
    if rdir.is_dir() and not _is_link(rdir):
        for rp in sorted(rdir.glob("*.md")):
            if rp.is_file() and not _is_link(rp):
                rubrics[f"rubrics/{rp.name}"] = rp.read_text("utf-8", errors="replace")

    eff_dom_id = domain_id or dom_dir.name
    res = {
        "layout": lay,
        "scope_mode": str(lay.get("scope_mode") or "scoped_instance"),
        "objects": objects,
        "gates": raw_gates,
        "entries": resolve_domain_entries(lay, raw_gates, domain_id=eff_dom_id),
        "review_policy": review_policy,
        "rubrics": rubrics,
        "dag": analyze_gate_dag(raw_gates, domain_id=eff_dom_id),
    }
    with _DM_CACHE_LOCK:
        if len(_DOMAIN_SCHEMA_CACHE) >= _MAX_DM_CACHE:
            _DOMAIN_SCHEMA_CACHE.pop(next(iter(_DOMAIN_SCHEMA_CACHE)), None)
        _DOMAIN_SCHEMA_CACHE[ckey] = (sch_sig, copy.deepcopy(res))
    return res


_ATLAS_LEGACY_SKIP_DIRS = frozenset({"90-system", "S10-system", "00-index", "00-dropzone", "10-journal", "20-library", "30-artifacts", "40-memory", "50-projects", "60-workbench", "70-exports", "K01-decision", "K02-workbench"})


def _load_hidden_task_keys(overlay_root: Optional[Path]) -> Set[str]:
    if overlay_root is None:
        return set()
    p = overlay_root / "hidden-tasks.json"
    if not p.is_file() or _is_link(p):
        return set()
    try:
        raw = json.loads(p.read_text("utf-8"))
        if isinstance(raw, list):
            return {str(x).strip() for x in raw if str(x).strip()}
        if isinstance(raw, Mapping):
            return {str(k).strip() for k in raw.keys() if str(k).strip()}
    except (OSError, json.JSONDecodeError):
        pass
    return set()


def _gate_history_ledger_path(overlay_root: Optional[Path]) -> Optional[Path]:
    if overlay_root is None:
        return None
    return overlay_root / "gate-pass-history.json"


def _load_gate_history_ledger(overlay_root: Optional[Path]) -> Dict[str, Dict[str, Any]]:
    p = _gate_history_ledger_path(overlay_root)
    if p is None or not p.is_file() or _is_link(p):
        return {}
    try:
        raw = json.loads(p.read_text("utf-8"))
        tasks_map = raw.get("tasks") if isinstance(raw, Mapping) else None
        if isinstance(tasks_map, Mapping):
            return {str(k): dict(v) for k, v in tasks_map.items() if isinstance(v, Mapping)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_gate_history_ledger(overlay_root: Optional[Path], tasks_map: Mapping[str, Any]) -> None:
    p = _gate_history_ledger_path(overlay_root)
    if p is None:
        return
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({
            "schema": "gewu.gate-pass-history/v1",
            "updated_at": _utc_iso(),
            "tasks": dict(tasks_map),
        }, ensure_ascii=False, indent=2) + "\n"
        tmp = p.parent / f".gph-{os.getpid()}-{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:8]}.tmp"
        tmp.write_text(payload, encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)
    except OSError:
        pass


def _collect_ticket_gate_passes(sc_dir: Path) -> Tuple[Dict[str, int], Dict[str, str], Dict[str, Dict[str, Any]]]:
    """Compute per-gate rolling-queue metrics for GewuTicket (excluding MSG).

    - MSG tickets are lightweight notifications and excluded from workflow gate counts.
    - Same-agent open/done tickets never enter 'review/recheck' state; only cross-agent `in_review`
      or SYS `pre_review_status == pending` surfaces as awaiting confirmation/pre-review.
    - G1: SYS pre-review (`pre_review_status == approved` passes; `pending` -> awaiting pre-review).
    - G2: SYS/PROC/DEC execution closeout (`done`/`frozen`/archived passes; active -> in-progress or cross-agent review).
    - G3: DLV delivery signoff (`done`/`frozen`/archived passes; active -> awaiting signoff).
    """
    passes: Dict[str, int] = {"G1": 0, "G2": 0, "G3": 0}
    last_ts: Dict[str, str] = {}
    g1_pending_pre = 0
    g2_active = 0
    g2_cross_review = 0
    g3_active = 0

    def _bump(gid: str, ts_val: str) -> None:
        passes[gid] = passes.get(gid, 0) + 1
        if ts_val and ts_val > last_ts.get(gid, ""):
            last_ts[gid] = ts_val

    def _read_fm(fp: Path) -> Dict[str, str]:
        fm: Dict[str, str] = {}
        try:
            with fp.open("r", encoding="utf-8", errors="replace") as fh:
                first = fh.readline()
                if first.strip() != "---":
                    return fm
                for _ in range(80):
                    ln = fh.readline()
                    if not ln or ln.strip() == "---":
                        break
                    if ":" not in ln or ln.startswith((" ", "\t", "-")):
                        continue
                    k, v = ln.split(":", 1)
                    ks = k.strip()
                    vs = v.strip().strip('"').strip("'")
                    if ks in ("status", "pre_review_status", "review_status", "created_by", "picked_by", "to_agent", "updated_at", "created_at", "object_type"):
                        fm[ks] = vs
        except OSError:
            return {}
        return fm

    buckets = ("active", "closed", "archive")
    for kind in ("SYS", "PROC", "DEC", "DLV"):
        kdir = sc_dir / kind
        if not kdir.is_dir() or _is_link(kdir):
            continue
        for bkt in buckets:
            bdir = kdir / bkt
            if not bdir.is_dir() or _is_link(bdir):
                continue
            for fp in sorted(bdir.glob("*.md")):
                if _is_link(fp) or not fp.is_file():
                    continue
                fm = _read_fm(fp)
                if not fm:
                    continue
                st = str(fm.get("status") or "").strip().lower()
                pr = str(fm.get("pre_review_status") or "").strip().lower()
                ts_val = str(fm.get("updated_at") or fm.get("created_at") or "").strip()
                if st in ("cancelled", "offline", "retired"):
                    continue
                is_done = st in ("done", "frozen") or (bkt == "archive" and st == "archived")
                is_active = bkt == "active" and st in ("open", "in_progress", "in_review", "returned")

                cby = str(fm.get("created_by") or "").strip().casefold()
                doer = str(fm.get("picked_by") or fm.get("to_agent") or "").strip().casefold()
                is_cross_review = bool(
                    is_active
                    and st == "in_review"
                    and doer
                    and doer != "all"
                    and cby
                    and doer != cby
                )

                if kind == "SYS":
                    if pr == "approved":
                        _bump("G1", ts_val)
                    elif is_active and pr == "pending":
                        g1_pending_pre += 1
                    if is_done:
                        _bump("G2", ts_val)
                    elif is_active and pr != "pending":
                        g2_active += 1
                        if is_cross_review:
                            g2_cross_review += 1
                elif kind in ("PROC", "DEC"):
                    if is_done:
                        _bump("G2", ts_val)
                    elif is_active:
                        g2_active += 1
                        if is_cross_review:
                            g2_cross_review += 1
                elif kind == "DLV":
                    if is_done:
                        _bump("G3", ts_val)
                    elif is_active:
                        g3_active += 1

    meta: Dict[str, Dict[str, Any]] = {}
    if g1_pending_pre > 0:
        meta["G1"] = {
            "pill_state": "signoff",
            "pill_label": f"🔔 {g1_pending_pre} 待预审",
            "pill_hint": f"当前有 {g1_pending_pre} 张 SYS 系统变更单待人类预审（历史累计通过 {passes['G1']} 次）",
        }
    elif passes["G1"] > 0:
        meta["G1"] = {
            "pill_state": "passed",
            "pill_label": "✓ 无待预审",
            "pill_hint": f"在途 SYS 单均已完成预审（历史累计通过 {passes['G1']} 次）",
        }
    else:
        meta["G1"] = {
            "pill_state": "pending",
            "pill_label": "○ 暂无变更单",
            "pill_hint": "当前暂无待预审的 SYS 系统变更单",
        }

    if g2_cross_review > 0:
        other_act = max(0, g2_active - g2_cross_review)
        meta["G2"] = {
            "pill_state": "signoff",
            "pill_label": f"🔔 {g2_cross_review} 待确认",
            "pill_hint": f"当前有 {g2_cross_review} 张跨主体工单待对方确认" + (f"（另有 {other_act} 张进行中）" if other_act else "") + "；同主体自开自结无需复核，MSG 不计入",
        }
    elif g2_active > 0:
        meta["G2"] = {
            "pill_state": "current",
            "pill_label": f"● {g2_active} 进行中",
            "pill_hint": f"当前有 {g2_active} 张 SYS/PROC/DEC 工单执行中（同主体自开自结无需复核，MSG 不计入；累计结单 {passes['G2']} 次）",
        }
    elif passes["G2"] > 0:
        meta["G2"] = {
            "pill_state": "passed",
            "pill_label": "✓ 队列清空",
            "pill_hint": f"SYS/PROC/DEC 执行队列已清空（累计结单 {passes['G2']} 次，MSG 不计入）",
        }
    else:
        meta["G2"] = {
            "pill_state": "pending",
            "pill_label": "○ 暂无执行单",
            "pill_hint": "当前暂无在途 SYS/PROC/DEC 执行工单（MSG 不计入）",
        }

    if g3_active > 0:
        meta["G3"] = {
            "pill_state": "current",
            "pill_label": f"● {g3_active} 待签收",
            "pill_hint": f"当前有 {g3_active} 个 DLV 交付包待签收归档（累计签收 {passes['G3']} 次）",
        }
    elif passes["G3"] > 0:
        meta["G3"] = {
            "pill_state": "passed",
            "pill_label": "✓ 已签收",
            "pill_hint": f"在途 DLV 交付包均已签收（累计签收 {passes['G3']} 次）",
        }
    else:
        meta["G3"] = {
            "pill_state": "pending",
            "pill_label": "○ 暂无交付",
            "pill_hint": "当前暂无 DLV 成果交付包",
        }

    return passes, last_ts, meta


def _enrich_gate_pass_telemetry(
    sc_dir: Path,
    did: str,
    sid: str,
    gate_states: List[Dict[str, Any]],
    signoff_stats: Mapping[str, Mapping[str, Any]],
    overlay_root: Optional[Path],
    *,
    awaiting_initial_gates: Optional[Set[str]] = None,
) -> Tuple[int, int, List[str]]:
    """Compute per-gate pass counts (×N) and needs_recheck automatically from volume receipts, devlog & transition ledger."""
    # 1. Scan S10-system/state/reviews & 90-system/state/reviews for distinct PASS receipts per gate
    review_passes: Dict[str, int] = {}
    review_last_ts: Dict[str, str] = {}
    review_seen: Dict[str, Set[Tuple[str, str]]] = {}
    ticket_passes: Dict[str, int] = {}
    ticket_last_ts: Dict[str, str] = {}
    ticket_meta: Dict[str, Dict[str, Any]] = {}
    is_rolling_ticket = str(did or "").strip().casefold() == "gewuticket"
    if is_rolling_ticket and sc_dir.is_dir():
        ticket_passes, ticket_last_ts, ticket_meta = _collect_ticket_gate_passes(sc_dir)
    sys_dirs = [sc_dir / SPECIAL_SYSTEM_DIR, sc_dir / "90-system"]
    for sdir in sys_dirs:
        rdir = sdir / "state" / "reviews"
        if rdir.is_dir() and not _is_link(rdir):
            for fp in sorted(rdir.glob("*.json")):
                if _is_link(fp) or not fp.is_file():
                    continue
                try:
                    ro = json.loads(fp.read_text("utf-8", errors="replace"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(ro, Mapping):
                    continue
                gid = str(ro.get("gate_id") or "").strip()
                if not gid:
                    m_g = re.match(r"^([A-Za-z][A-Za-z0-9_-]*?)(?:__|-)", fp.name)
                    gid = m_g.group(1) if m_g else ""
                if not gid:
                    continue
                rst = str(ro.get("review_status") or ro.get("status") or "").strip().upper()
                if rst not in ("PASS", "PASSED", "WARN_PASS"):
                    continue
                dig = str(ro.get("pack_digest") or fp.stem)
                rec_at = str(ro.get("recorded_at") or "")
                key_t = (dig, rec_at)
                seen_set = review_seen.setdefault(gid, set())
                if key_t not in seen_set:
                    seen_set.add(key_t)
                    review_passes[gid] = review_passes.get(gid, 0) + 1
                if rec_at and rec_at > review_last_ts.get(gid, ""):
                    review_last_ts[gid] = rec_at

    # 2. Scan S10-system/logs/devlog.jsonl & 90-system/logs/devlog.jsonl for gate pass/signoff actions
    devlog_passes: Dict[str, int] = {}
    devlog_last_ts: Dict[str, str] = {}
    for sdir in sys_dirs:
        dl = sdir / "logs" / "devlog.jsonl"
        if dl.is_file() and not _is_link(dl):
            try:
                for raw_ln in dl.read_text("utf-8", errors="replace").splitlines():
                    ln = raw_ln.strip()
                    if not ln.startswith("{"):
                        continue
                    try:
                        ev = json.loads(ln)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(ev, Mapping):
                        continue
                    act = str(ev.get("action") or "")
                    m_act = re.match(r"^gate:(?:record-review|human-signoff|pass):([A-Za-z][A-Za-z0-9_-]*)$", act)
                    if not m_act:
                        continue
                    gid = m_act.group(1)
                    summ = str(ev.get("summary") or "").upper()
                    if "FAIL" in summ or "REJECT" in summ or "BLOCK" in summ:
                        continue
                    if act.startswith("gate:record-review:") and "PASS" not in summ:
                        continue
                    devlog_passes[gid] = devlog_passes.get(gid, 0) + 1
                    ts = str(ev.get("ts") or "")
                    if ts and ts > devlog_last_ts.get(gid, ""):
                        devlog_last_ts[gid] = ts
            except OSError:
                pass

    # 3. Read state/gates.json per-gate pack digests / passed card fingerprints for content-change detection
    gates_json_fp: Dict[str, str] = {}
    for sdir in sys_dirs:
        gj = sdir / "state" / "gates.json"
        if gj.is_file() and not _is_link(gj):
            try:
                gobj = json.loads(gj.read_text("utf-8", errors="replace"))
                recs = gobj.get("records") if isinstance(gobj, Mapping) else None
                if isinstance(recs, Mapping):
                    for rk, rv in recs.items():
                        if not isinstance(rv, Mapping):
                            continue
                        gid = str(rk).split("::", 1)[0].strip()
                        raw_fp = json.dumps({
                            "d": rv.get("reviewed_pack_digest") or rv.get("active_pack_digest") or "",
                            "f": sorted((rv.get("passed_card_fingerprints") or {}).items()) if isinstance(rv.get("passed_card_fingerprints"), Mapping) else [],
                        }, sort_keys=True)
                        gates_json_fp[gid] = gates_json_fp.get(gid, "") + "|" + raw_fp
            except (OSError, json.JSONDecodeError):
                pass

    # 4. Reconcile with lightweight runtime transition ledger (.runtime/overlay/gate-pass-history.json)
    with _GATE_LEDGER_LOCK:
        ledger = _load_gate_history_ledger(overlay_root)
        tkey = f"{did}:{sid}"
        prev_task = dict(ledger.get(tkey) or {}) if isinstance(ledger.get(tkey), Mapping) else {}
        next_task: Dict[str, Any] = dict(prev_task)
        ledger_dirty = False
        now_iso = _utc_iso()

        total_passes = 0
        max_passes = 0
        recheck_gates: List[str] = []

        for st in gate_states:
            gid = str(st.get("id") or "")
            if not gid:
                continue
            is_passed = _is_gate_passed_status(st.get("status"))
            ss = signoff_stats.get(gid) or {}
            files_sig = sorted(str(f.get("short_path") or "") for f in (ss.get("files") or []) if isinstance(f, Mapping))
            fp_src = f"{gates_json_fp.get(gid, '')}|{','.join(files_sig)}|{st.get('pack_digest') or ''}"
            fp_hex = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:12] if fp_src.strip("|") else ""

            prev = prev_task.get(gid) if isinstance(prev_task.get(gid), Mapping) else None
            prev_cnt = int((prev or {}).get("pass_count") or 0)
            vol_floor = max(
                review_passes.get(gid, 0),
                devlog_passes.get(gid, 0),
                ticket_passes.get(gid, 0),
                1 if is_passed else 0,
            )
            if awaiting_initial_gates and gid in awaiting_initial_gates and vol_floor == 0:
                # Self-heal vacuous G01 pass recorded before any document/card existed
                prev_cnt = 0
            cnt = max(prev_cnt, vol_floor)
            last_ts = "" if (cnt == 0) else max(
                str((prev or {}).get("last_passed_at") or ""),
                review_last_ts.get(gid, ""),
                devlog_last_ts.get(gid, ""),
                ticket_last_ts.get(gid, ""),
            )

            if is_passed:
                if prev is not None:
                    prev_st = str(prev.get("last_status") or "")
                    prev_fp = str(prev.get("last_passed_fp") or "")
                    if prev_st and prev_st != "PASSED" and cnt == prev_cnt:
                        cnt += 1
                        last_ts = now_iso
                    elif prev_st == "PASSED" and prev_fp and fp_hex and fp_hex != prev_fp and cnt == prev_cnt:
                        cnt += 1
                        last_ts = now_iso
                if not last_ts:
                    last_ts = now_iso

            ever_passed = cnt >= 1
            needs_recheck = (False if is_rolling_ticket else (ever_passed and (not is_passed)))
            st["pass_count"] = cnt
            st["ever_passed"] = ever_passed
            st["needs_recheck"] = needs_recheck
            st["last_passed_at"] = last_ts
            if is_rolling_ticket:
                st["rolling_queue"] = True
                tm = ticket_meta.get(gid) or {}
                if tm:
                    st["queue_pill_state"] = str(tm.get("pill_state") or "pending")
                    st["queue_pill_label"] = str(tm.get("pill_label") or "")
                    st["queue_pill_hint"] = str(tm.get("pill_hint") or "")

            total_passes += cnt
            if cnt > max_passes:
                max_passes = cnt
            if needs_recheck:
                recheck_gates.append(gid)

            new_rec = {
                "pass_count": cnt,
                "last_status": str(st.get("status") or "PENDING"),
                "last_passed_fp": fp_hex if is_passed else str((prev or {}).get("last_passed_fp") or ""),
                "last_passed_at": last_ts,
            }
            if prev != new_rec:
                next_task[gid] = new_rec
                ledger_dirty = True

        if ledger_dirty and overlay_root is not None:
            ledger[tkey] = next_task
            _save_gate_history_ledger(overlay_root, ledger)

    return total_passes, max_passes, recheck_gates


def collect_domain_live_tasks(
    dom: Mapping[str, Any],
    data_root: Path,
    gw_runner: Callable[[List[str]], Tuple[int, Dict[str, Any]]],
    sch: Optional[Mapping[str, Any]] = None,
    *,
    hidden_keys: Optional[Set[str]] = None,
    overlay_root: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]:
    """Query all active scopes/tasks in a domain and map each task onto its current gate node."""
    alias = str(dom["cli_alias"])
    did = str(dom["domain_id"])
    dom_gates = list((sch or {}).get("gates") or [])
    dom_objs = dict((sch or {}).get("objects") or {})
    strict_rc = bool(((sch or {}).get("layout") or {}).get("strict_root_clean", not dom.get("is_overlay")))
    h_keys = hidden_keys or set()
    tasks: List[Dict[str, Any]] = []
    tasks_by_gate: Dict[str, List[Dict[str, Any]]] = {}

    dom_data_dir = data_root / f"{did}-data"
    sl_key = (str(dom_data_dir.resolve()) if dom_data_dir.exists() else str(dom_data_dir), did)
    sl_sig = _scopes_dir_sig(dom_data_dir)
    rc_sc = -1
    sc_pl: Dict[str, Any] = {}
    with _DM_CACHE_LOCK:
        sl_hit = _SCOPE_LIST_CACHE.get(sl_key)
        if sl_hit is not None and sl_hit[0] == sl_sig:
            rc_sc, sc_pl = sl_hit[1][0], copy.deepcopy(sl_hit[1][1])
    if rc_sc < 0:
        rc_sc, sc_pl = gw_runner([alias, "ops", "--mode", "list-scopes", "--mount-mode", "ro"])
        if rc_sc == 0 and isinstance(sc_pl, Mapping):
            with _DM_CACHE_LOCK:
                if len(_SCOPE_LIST_CACHE) >= _MAX_DM_CACHE:
                    _SCOPE_LIST_CACHE.pop(next(iter(_SCOPE_LIST_CACHE)), None)
                _SCOPE_LIST_CACHE[sl_key] = (sl_sig, (rc_sc, copy.deepcopy(dict(sc_pl))))

    scopes_raw = ((sc_pl.get("data") or {}).get("scopes") or []) if (rc_sc == 0 and isinstance(sc_pl, Mapping)) else []
    scope_entries: List[Tuple[str, str]] = []
    for s in scopes_raw[:48]:
        if isinstance(s, Mapping):
            sid = str(s.get("scope_id") or s.get("scope") or "").strip()
            ttl = str(s.get("title") or sid).strip()
        else:
            sid = str(s or "").strip()
            ttl = sid
        if not sid:
            continue
        if did in ("GewuResearch", "GewuAtlas") and sid in _ATLAS_LEGACY_SKIP_DIRS:
            continue
        if f"{did}:{sid}" in h_keys:
            continue
        scope_entries.append((sid, ttl))

    if not scope_entries and str(dom.get("scope_mode") or "") == "singleton":
        scope_entries = [("default", "默认主仓")]

    dom_dir_p = Path(dom["path"]) if dom.get("path") else None

    def _collect_one_scope(entry: Tuple[str, str]) -> Optional[Dict[str, Any]]:
        sid, ttl = entry
        sc_dir = (data_root / f"{did}-data") if str(dom.get("scope_mode") or "") == "singleton" else (data_root / f"{did}-data" / sid)
        st_key = (str(sc_dir.resolve()) if sc_dir.exists() else str(sc_dir), did, sid)
        rc_st = -1
        st_pl: Dict[str, Any] = {}
        sc_sig: Optional[Tuple[Any, ...]] = None
        trec_sig: Optional[Tuple[Any, ...]] = None
        if sc_dir.is_dir():
            sc_sig = _scope_tree_sig(sc_dir, dom_dir_p)
            trec_sig = (sc_sig, _stat_mt(_gate_history_ledger_path(overlay_root)), ttl)
            with _DM_CACHE_LOCK:
                tr_hit = _SCOPE_TREC_CACHE.get(st_key)
                if tr_hit is not None and tr_hit[0] == trec_sig:
                    return copy.deepcopy(tr_hit[1])
                st_hit = _SCOPE_STATUS_CACHE.get(st_key)
                if st_hit is not None and st_hit[0] == sc_sig:
                    rc_st, st_pl = st_hit[1][0], copy.deepcopy(st_hit[1][1])
        if rc_st < 0:
            rc_st, st_pl = gw_runner([alias, "status", "--scope", sid, "--mount-mode", "ro"])
            if rc_st == 0 and isinstance(st_pl, Mapping) and isinstance(st_pl.get("data"), Mapping) and sc_sig is not None:
                with _DM_CACHE_LOCK:
                    if len(_SCOPE_STATUS_CACHE) >= _MAX_DM_CACHE:
                        _SCOPE_STATUS_CACHE.pop(next(iter(_SCOPE_STATUS_CACHE)), None)
                    _SCOPE_STATUS_CACHE[st_key] = (sc_sig, (rc_st, copy.deepcopy(dict(st_pl))))
        if rc_st != 0 or not isinstance(st_pl, Mapping) or not isinstance(st_pl.get("data"), Mapping):
            return None
        sdata = st_pl["data"]
        pos = st_pl.get("position") if isinstance(st_pl.get("position"), Mapping) else {}
        cur_gate = str(sdata.get("current_gate") or pos.get("current_gate") or "").strip()
        all_passed = bool(sdata.get("all_gates_passed") or pos.get("all_gates_passed"))
        gate_states: List[Dict[str, Any]] = []
        passed_gates: List[str] = []
        awaiting_signoff: List[str] = []
        blocker_reason = ""
        for g in (sdata.get("gates") or []):
            if not isinstance(g, Mapping):
                continue
            gid = str(g.get("id") or "")
            raw_gst = str(g.get("status") or "PENDING").strip().upper()
            gst = _normalize_gate_status(raw_gst)
            grsn = str(g.get("reason") or "")
            gec = str(g.get("error_code") or "")
            rev_mode = str(g.get("review_mode") or "").strip()
            gate_states.append({
                "id": gid,
                "name": str(g.get("name") or gid),
                "status": gst,
                "raw_status": raw_gst,
                "review_mode": rev_mode,
                "soft_warned": bool(g.get("soft_warned")),
                "reason": grsn,
                "error_code": gec,
                "human_signoff_required": bool(g.get("human_signoff_required")),
                "human_signoff": bool(g.get("human_signoff")),
                "pack_digest": str(g.get("pack_digest") or ""),
            })
            if _is_gate_passed_status(gst):
                passed_gates.append(gid)
            if gst in ("AWAITING_HUMAN_SIGNOFF", "PENDING_SIGNOFF", "READY_FOR_SIGNOFF"):
                awaiting_signoff.append(gid)
            if gid == cur_gate and not blocker_reason:
                blocker_reason = grsn

        # Reconcile staging/dropzone entry gate (e.g. G01-dropzone) against vacuous PASS:
        # 1) Brand-new task (awaiting_staging_input=True, 0 active cards, 0 dropzone files) -> G01 is PENDING, NOT PASSED.
        # 2) Dropzone has unprocessed files (staging_files_count > 0) -> G01 is PENDING (or needs_recheck if passed before).
        staging_zones = list(sdata.get("staging_zones") or []) if isinstance(sdata.get("staging_zones"), list) else []
        staging_files_count = int(sdata.get("staging_files_count") or pos.get("staging_files_count") or 0)
        total_active_cards = int(sdata.get("total_active_cards") or 0)
        card_counts = sdata.get("card_counts") if isinstance(sdata.get("card_counts"), Mapping) else {}
        non_framing_cards = (
            sum(int(v or 0) for k, v in card_counts.items() if str(k).strip().lower() not in ("project", "inquiry"))
            if card_counts else total_active_cards
        )
        awaiting_staging_input = bool(
            sdata.get("awaiting_staging_input")
            or pos.get("awaiting_staging_input")
            or (bool(staging_zones) and non_framing_cards == 0 and staging_files_count == 0)
        )
        awaiting_initial_gates: Set[str] = set()
        if staging_zones and gate_states and (awaiting_staging_input or staging_files_count > 0):
            zone_prefixes: Set[str] = set()
            for z in staging_zones:
                if not isinstance(z, Mapping):
                    continue
                zname = str(z.get("zone") or "").strip()
                m_zp = re.match(r"^([A-Za-z]\d+[A-Za-z0-9_-]*?)(?:-|$)", zname)
                if m_zp:
                    zone_prefixes.add(format_gate_code(m_zp.group(1)).upper())
            matched_staging_gids: Set[str] = set()
            for gs in gate_states:
                gid = str(gs.get("id") or "")
                if gid and format_gate_code(gid).upper() in zone_prefixes:
                    matched_staging_gids.add(gid)
            if not matched_staging_gids:
                first_gs = gate_states[0]
                first_name = str(first_gs.get("name") or "")
                if any(k in first_name.lower() for k in ("dropzone", "投递", "暂存")):
                    matched_staging_gids.add(str(first_gs.get("id") or ""))
            for gs in gate_states:
                gid = str(gs.get("id") or "")
                if gid not in matched_staging_gids:
                    continue
                if awaiting_staging_input:
                    gs["status"] = "PENDING"
                    gs["raw_status"] = "PENDING"
                    gs["error_code"] = "E_AWAITING_STAGING_INPUT"
                    gs["reason"] = "等待投递原件到投递目录或通过交互立项启动（当前无原件与活跃卡片）"
                    awaiting_initial_gates.add(gid)
                elif staging_files_count > 0:
                    gs["status"] = "PENDING"
                    gs["raw_status"] = "PENDING"
                    gs["error_code"] = "E_STAGING_NOT_EMPTY"
                    gs["reason"] = f"投递区尚有 {staging_files_count} 个待受理原件，待转译入库并清空投递区"
            passed_gates = [str(gs["id"]) for gs in gate_states if _is_gate_passed_status(gs.get("status"))]

        # Read task MANIFEST-*.md and merge deliverable-complete signoffs!
        mf = read_task_manifest(sc_dir, did, sid, strict_root_clean=strict_rc)
        eff_gates = dom_gates or gate_states
        if eff_gates:
            s_stats = compute_task_deliverable_signoffs(sc_dir, did, eff_gates, dom_objs, mf, data_root)
            # Reconcile unexecuted conditional branch gates (e.g. G04/G05 when fast-track G04F is taken,
            # or G02/G03 in GewuCompile O0) so vacuous kernel PASS displays as initial PENDING state.
            dom_gates_by_id = {str(g.get("id") or ""): g for g in dom_gates if isinstance(g, Mapping) and str(g.get("id") or "")}
            for gs in gate_states:
                gid = str(gs.get("id") or "")
                if not gid or not _is_gate_passed_status(gs.get("status")):
                    continue
                g_spec = dom_gates_by_id.get(gid)
                if not isinstance(g_spec, Mapping):
                    continue
                if g_spec.get("required_objects") or not g_spec.get("conditional_checks"):
                    continue
                cond_obj_types: Set[str] = set()
                for ot in (g_spec.get("target_types") or []):
                    ots = str(ot or "").strip()
                    if ots:
                        cond_obj_types.add(ots)
                for cc in (g_spec.get("conditional_checks") or []):
                    if isinstance(cc, Mapping):
                        for ot in (cc.get("required_objects") or []):
                            ots = str(ot or "").strip()
                            if ots:
                                cond_obj_types.add(ots)
                if not cond_obj_types:
                    continue
                has_cond_cards = any(int(card_counts.get(ot) or 0) > 0 for ot in cond_obj_types)
                ss_g = s_stats.get(gid) or {}
                has_cond_signoff = bool(ss_g.get("all_signed")) or int(ss_g.get("signed") or 0) > 0
                if not has_cond_cards and not has_cond_signoff:
                    gs["status"] = "PENDING"
                    gs["raw_status"] = "PENDING"
                    gs["vacuous_bypass"] = True
                    gs["reason"] = "未走该条件分支（当前路径未启用此门禁，保持初始未完成状态）"
                    awaiting_initial_gates.add(gid)
            gate_states, anchor_gate, passed_gates, awaiting_signoff, all_passed = apply_deliverable_signoffs_to_gates(gate_states, eff_gates, s_stats)
        else:
            s_stats = {}
            anchor_gate = cur_gate or (gate_states[-1]["id"] if (gate_states and all_passed) else (gate_states[0]["id"] if gate_states else ""))

        if anchor_gate:
            anchor_st = next((gs for gs in gate_states if str(gs.get("id") or "") == anchor_gate), None)
            if anchor_st and str(anchor_st.get("reason") or "").strip():
                blocker_reason = str(anchor_st.get("reason") or "").strip()

        total_gate_passes, max_gate_passes, recheck_gates = _enrich_gate_pass_telemetry(
            sc_dir, did, sid, gate_states, s_stats, overlay_root, awaiting_initial_gates=awaiting_initial_gates
        )
        if str(did or "").strip().casefold() == "gewuticket":
            awaiting_signoff = [
                str(gs["id"]) for gs in gate_states
                if str(gs.get("queue_pill_state") or "") == "signoff"
            ]

        disp_title = mf.get("short_title") or mf.get("title") or ttl
        if mf.get("title") and mf.get("title") != sid:
            disp_title = mf["title"]
        deliv_total, deliv_passed = _count_scope_deliverables(sc_dir, total_active_cards, len(passed_gates), all_passed, signed_map=mf.get("signed_deliverables"))

        t_rec_out = {
            "task_key": f"{alias}:{sid}",
            "domain_id": did,
            "cli_alias": alias,
            "scope": sid,
            "origin_task_id": mf.get("origin_task_id") or "",
            "title": disp_title,
            "short_title": mf.get("short_title") or "",
            "summary": mf.get("summary") or "",
            "tags": list(mf.get("tags") or []),
            "manifest_file": mf.get("filename") or "",
            "current_gate": anchor_gate,
            "current_gate_code": format_gate_code(anchor_gate),
            "all_gates_passed": all_passed,
            "awaiting_staging_input": awaiting_staging_input,
            "staging_files_count": staging_files_count,
            "passed_gates": passed_gates,
            "awaiting_signoff": awaiting_signoff,
            "recheck_gates": recheck_gates,
            "total_gate_passes": total_gate_passes,
            "max_gate_passes": max_gate_passes,
            "blocker_reason": blocker_reason,
            "total_active_cards": total_active_cards,
            "deliverable_total": deliv_total,
            "deliverable_passed": deliv_passed,
            "card_counts": dict(sdata.get("card_counts") or {}) if isinstance(sdata.get("card_counts"), Mapping) else {},
            "stale_count": int(pos.get("stale_count") or len(sdata.get("stale_objects") or {})),
            "hard_questions_count": int(pos.get("hard_questions_count") or len(sdata.get("open_questions_hard") or [])),
            "gate_states": gate_states,
            "signed_deliverables": dict(mf.get("signed_deliverables") or {}),
        }
        if sc_sig is not None:
            post_sig = (sc_sig, _stat_mt(_gate_history_ledger_path(overlay_root)), ttl)
            with _DM_CACHE_LOCK:
                if len(_SCOPE_TREC_CACHE) >= _MAX_DM_CACHE:
                    _SCOPE_TREC_CACHE.pop(next(iter(_SCOPE_TREC_CACHE)), None)
                _SCOPE_TREC_CACHE[st_key] = (post_sig, copy.deepcopy(t_rec_out))
        return t_rec_out

    if len(scope_entries) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(scope_entries))) as pool:
            collected = list(pool.map(_collect_one_scope, scope_entries))
    else:
        collected = [_collect_one_scope(e) for e in scope_entries]

    for t_rec in collected:
        if t_rec is None:
            continue
        tasks.append(t_rec)
        anchor_gate = t_rec["current_gate"]
        if anchor_gate:
            tasks_by_gate.setdefault(anchor_gate, []).append({
                "task_key": t_rec["task_key"],
                "scope": t_rec["scope"],
                "title": t_rec["title"],
                "all_gates_passed": t_rec["all_gates_passed"],
                "awaiting_signoff": bool(t_rec["awaiting_signoff"]),
                "blocker_reason": t_rec["blocker_reason"],
                "total_active_cards": t_rec["total_active_cards"],
            })

    return tasks, tasks_by_gate


def _count_scope_deliverables(
    sc_dir: Path,
    active_cards: int,
    passed_gate_cnt: int,
    all_passed: bool,
    *,
    signed_map: Optional[Mapping[str, Any]] = None,
) -> Tuple[int, int]:
    """Count total generated deliverables/cards and passed/signed ones (excluding MANIFEST & S10-system)."""
    total = 0
    passed = 0
    signed_keys = set(signed_map.keys()) if isinstance(signed_map, Mapping) else set()
    passed_statuses = {"confirmed", "approved", "frozen", "done", "verified", "published", "active", "archived"}
    skip = {"90-system", SPECIAL_SYSTEM_DIR, "_inactive", "00-index", "G03-slices", "slices", "21-slices", "30-slices", "20-assets", "10-origin", SPECIAL_WORKBENCH_DIR, "K02-workbench", "60-workbench"}
    if sc_dir.is_dir() and not _is_link(sc_dir):
        for cur, dnames, fnames in os.walk(sc_dir, topdown=True, followlinks=False):
            cp = Path(cur)
            dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and dn not in skip and not _is_link(cp / dn)]
            for fn in fnames:
                if fn.startswith(".") or not fn.endswith(".md") or _MANIFEST_NAME_RE.match(fn):
                    continue
                fp = cp / fn
                if _is_link(fp) or not fp.is_file():
                    continue
                total += 1
                short_p = fp.relative_to(sc_dir).as_posix()
                fm, _ = _read_frontmatter(fp)
                st = str(fm.get("status") or "").strip().lower()
                is_signed = short_p in signed_keys or any(k.endswith("/" + short_p) for k in signed_keys)
                if is_signed or st in passed_statuses or (all_passed and st != "draft"):
                    passed += 1
    total = max(total, active_cards)
    if all_passed:
        passed = total
    elif passed == 0 and passed_gate_cnt > 0 and total > 0:
        passed = min(total, passed_gate_cnt)
    return total, passed


def list_domains_overview(
    ws_root: Path,
    overlay_root: Path,
    data_root: Path,
    gw_runner: Callable[[List[str]], Tuple[int, Dict[str, Any]]],
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    ov_key = (str(ws_root.resolve()), str(overlay_root.resolve()), str(data_root.resolve()))
    now_m = time.monotonic()
    with _DM_CACHE_LOCK:
        hit_ov = _OVERVIEW_TTL_CACHE.get(ov_key)
        if hit_ov is not None and (now_m - hit_ov[0]) < 2.0:
            return hit_ov[1]
    doms = discover_all_domains(ws_root, overlay_root, env)
    h_keys = _load_hidden_task_keys(overlay_root)

    def _build_one(d: Dict[str, Any]) -> Dict[str, Any]:
        dom_dir = Path(d["path"])
        sch = _load_domain_schemas(dom_dir, domain_id=d["domain_id"])
        d_copy = dict(d)
        d_copy["scope_mode"] = sch["scope_mode"]
        live_tasks, _tbg = collect_domain_live_tasks(d_copy, data_root, gw_runner, sch=sch, hidden_keys=h_keys, overlay_root=overlay_root)
        story = _build_story_summary(dom_dir, d_copy, sch)
        pending_sign_cnt = sum(1 for t in live_tasks if t.get("awaiting_signoff"))
        return {
            "domain_id": d["domain_id"],
            "cli_alias": d["cli_alias"],
            "title": d["title"],
            "story_summary": story,
            "is_overlay": d["is_overlay"],
            "editable": d["editable"],
            "is_core": d["is_core"],
            "workflow_topology": d["workflow_topology"],
            "scope_mode": sch["scope_mode"],
            "gate_count": len(sch["gates"]),
            "object_count": len(sch["objects"]),
            "branch_count": sch["dag"]["branch_count"],
            "loopback_count": sch["dag"].get("loopback_count", 0),
            "active_task_count": len(live_tasks),
            "pending_signoff_count": pending_sign_cnt,
            "gates_summary": [{"id": g["id"], "display_code": format_gate_code(g["id"]), "name": g["name"], "dir": format_gate_dir_name(g["id"], g["name"]), "depends_on": g.get("depends_on") or []} for g in sch["gates"]],
            "tasks_preview": [
                {
                    "task_key": t["task_key"],
                    "scope": t["scope"],
                    "title": t["title"],
                    "short_title": t.get("short_title") or "",
                    "summary": t.get("summary") or "",
                    "tags": list(t.get("tags") or []),
                    "current_gate": t["current_gate"],
                    "current_gate_code": t.get("current_gate_code") or format_gate_code(t["current_gate"]),
                    "all_gates_passed": t["all_gates_passed"],
                    "awaiting_signoff": t["awaiting_signoff"],
                    "recheck_gates": list(t.get("recheck_gates") or []),
                    "total_gate_passes": int(t.get("total_gate_passes") or 0),
                    "max_gate_passes": int(t.get("max_gate_passes") or 0),
                    "blocker_reason": t["blocker_reason"],
                    "total_active_cards": t["total_active_cards"],
                    "deliverable_total": t.get("deliverable_total", t["total_active_cards"]),
                    "deliverable_passed": t.get("deliverable_passed", 0),
                }
                for t in live_tasks[:8]
            ],
        }

    if len(doms) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(doms))) as pool:
            out = list(pool.map(_build_one, doms))
    else:
        out = [_build_one(d) for d in doms]
    res_ov = {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": True,
        "action": "overview",
        "count": len(out),
        "domains": out,
        "templates": [
            {"id": k, "label": v["label"], "summary": v["summary"], "gate_count": len(v["gates"])}
            for k, v in DOMAIN_TEMPLATES.items()
        ],
    }
    with _DM_CACHE_LOCK:
        if len(_OVERVIEW_TTL_CACHE) >= 16:
            _OVERVIEW_TTL_CACHE.clear()
        _OVERVIEW_TTL_CACHE[ov_key] = (time.monotonic(), res_ov)
    return res_ov


def _build_story_summary(dom_dir: Path, dom: Mapping[str, Any], sch: Mapping[str, Any]) -> str:
    """Build a crisp 1-2 sentence human story summary from DOMAIN.md or auto-synthesize from gates."""
    fm, body = _read_frontmatter(dom_dir / "DOMAIN.md")
    explicit = str(fm.get("story_summary") or "").strip()
    if explicit:
        return explicit
    # Extract first clean prose paragraph from DOMAIN.md if it's meaningful (not boilerplate)
    for para in re.split(r"\n\s*\n", body):
        clean = re.sub(r"[`*_]", "", para).strip()
        if not clean or clean.startswith(("#", "-", "*", "|", "```", ">")):
            continue
        if "由格物 WebOS 域与门禁流程中心创建" in clean:
            continue
        # Strip inline markdown links [text](url) -> text
        clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", clean)
        clean = re.sub(r"\s+", " ", clean).strip()
        if len(clean) >= 18:
            return clean[:180] + ("…" if len(clean) > 180 else "")

    # Auto-synthesize plain-language story from title + layered gate flow
    title = str(dom.get("title") or dom.get("domain_id") or "")
    gates = list(sch.get("gates") or [])
    by_id = {g["id"]: g for g in gates}
    layers = list((sch.get("dag") or {}).get("layers") or [])
    if not layers:
        return f"「{title}」自定义业务流程域。"
    segs: List[str] = []
    for idx, col in enumerate(layers):
        names = [re.sub(r"^(?:主干起点|支干\s*[A-Z0-9]*|主干汇合终门)[：:]\s*", "", str(by_id.get(gid, {}).get("name") or gid)) for gid in col]
        if len(names) > 1:
            segs.append("并行完成「" + " / ".join(names) + "」")
        elif idx == 0:
            segs.append(f"先完成「{names[0]}」")
        elif idx == len(layers) - 1:
            last_g = by_id.get(col[0], {})
            sfx = "（由你盖章定稿）" if last_g.get("human_signoff_required") else ""
            segs.append(f"最后「{names[0]}」{sfx}")
        else:
            segs.append(f"接着「{names[0]}」")
    return f"这个流程用于「{title}」：" + " → ".join(segs) + "。"


def _compute_object_relay(objects: Mapping[str, Mapping[str, Any]], gates: Sequence[Mapping[str, Any]]) -> List[List[str]]:
    """Order domain objects into left-to-right relay stages based on upstream_types, gate order & package role."""
    keys = list(objects.keys())
    if not keys:
        return []
    # Build first-seen gate depth for fallback ordering
    gate_first_pos: Dict[str, int] = {}
    for g_idx, g in enumerate(gates):
        for ro in (g.get("required_objects") or []):
            gate_first_pos.setdefault(str(ro), g_idx)
        for tt in (g.get("target_types") or []):
            gate_first_pos.setdefault(str(tt), g_idx)

    # Topological depth from upstream_types
    depth: Dict[str, int] = {k: 0 for k in keys}
    for _ in range(len(keys)):
        changed = False
        for k in keys:
            ups = [u for u in (objects[k].get("upstream_types") or []) if u in objects and u != k]
            if ups:
                nd = max(depth[u] for u in ups) + 1
                if nd > depth[k]:
                    depth[k] = nd
                    changed = True
        if not changed:
            break

    # Push role=package to the rightmost stage if it tied with non-packages
    max_non_pkg = max((depth[k] for k in keys if objects[k].get("role") != "package"), default=0)
    for k in keys:
        if objects[k].get("role") == "package" and depth[k] <= max_non_pkg and len(keys) > 1:
            depth[k] = max_non_pkg + 1

    # If everything stayed at depth 0 (no upstream_types declared), group by gate_first_pos
    if len(set(depth.values())) == 1 and gate_first_pos:
        for k in keys:
            depth[k] = gate_first_pos.get(k, len(gates))

    buckets: Dict[int, List[str]] = {}
    for k in keys:
        buckets.setdefault(depth[k], []).append(k)
    return [buckets[lv] for lv in sorted(buckets.keys())]


def get_domain_detail(
    ws_root: Path,
    overlay_root: Path,
    data_root: Path,
    gw_runner: Callable[[List[str]], Tuple[int, Dict[str, Any]]],
    domain_token: str,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    doms = discover_all_domains(ws_root, overlay_root, env)
    dom = _find_domain(doms, domain_token)
    if dom is None:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_DOMAIN_NOT_FOUND", "message": f"未找到业务域 '{domain_token}'"}
    dom_dir = Path(dom["path"])
    sch = _load_domain_schemas(dom_dir, domain_id=dom["domain_id"])
    dom["scope_mode"] = sch["scope_mode"]
    h_keys = _load_hidden_task_keys(overlay_root)
    live_tasks, tasks_by_gate = collect_domain_live_tasks(dom, data_root, gw_runner, sch=sch, hidden_keys=h_keys, overlay_root=overlay_root)
    story = _build_story_summary(dom_dir, dom, sch)
    relay = _compute_object_relay(sch["objects"], sch["gates"])
    return {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": True,
        "action": "detail",
        "domain": {
            "domain_id": dom["domain_id"],
            "cli_alias": dom["cli_alias"],
            "title": dom["title"],
            "story_summary": story,
            "is_overlay": dom["is_overlay"],
            "editable": dom["editable"],
            "is_core": dom["is_core"],
            "workflow_topology": dom["workflow_topology"],
            "scope_mode": sch["scope_mode"],
        },
        "objects": sch["objects"],
        "object_relay": relay,
        "gates": sch["gates"],
        "entries": sch.get("entries") or [],
        "review_policy": sch["review_policy"],
        "rubrics": sch["rubrics"],
        "dag": sch["dag"],
        "live_tasks": live_tasks,
        "tasks_by_gate": tasks_by_gate,
    }


def preview_domain_draft(spec: Mapping[str, Any]) -> Dict[str, Any]:
    """Pure in-memory Stage-1 draft blueprint preview (writes zero files to disk)."""
    tpl_id = str(spec.get("template") or "parallel_branches").strip()
    tpl = DOMAIN_TEMPLATES.get(tpl_id) or DOMAIN_TEMPLATES["parallel_branches"]
    did = str(spec.get("domain_id") or "GewuDraft").strip()
    if not _SAFE_DOMAIN_ID_RE.fullmatch(did):
        did = "GewuDraft"
    alias = str(spec.get("cli_alias") or re.sub(r"[^a-z0-9]", "", did.lower())[:14] or "draft").strip().lower()
    if not _SAFE_ALIAS_RE.fullmatch(alias):
        alias = "draft"
    title = str(spec.get("title") or "未命名新业务域").strip() or "未命名新业务域"
    scope_mode = str(spec.get("scope_mode") or tpl.get("scope_mode") or "scoped_instance").strip()
    wf_topo = str(spec.get("workflow_topology") or tpl.get("workflow_topology") or "stage_gate").strip()

    raw_objs = spec.get("objects") if (isinstance(spec.get("objects"), Mapping) and spec["objects"]) else tpl["objects"]
    objects = _normalize_objects_spec(raw_objs)
    raw_gates = spec.get("gates") if (isinstance(spec.get("gates"), list) and spec["gates"]) else tpl["gates"]
    gates = [normalize_gate(g) for g in raw_gates if isinstance(g, Mapping) and str(g.get("id") or "").strip()]
    ok_g, ec_g, msg_g = validate_gates_spec(gates, objects)
    if not ok_g:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": ec_g, "message": msg_g}

    rubrics: Dict[str, str] = dict(tpl.get("rubrics") or {})
    if isinstance(spec.get("rubrics"), Mapping):
        for rk, rv in spec["rubrics"].items():
            if _SAFE_RUBRIC_RE.fullmatch(str(rk or "").strip()):
                rubrics[str(rk).strip()] = str(rv or "")

    dag = analyze_gate_dag(gates, domain_id=did)
    relay = _compute_object_relay(objects, gates)
    story = str(spec.get("story_summary") or "").strip()
    if not story:
        by_id = {g["id"]: g for g in gates}
        segs: List[str] = []
        for idx, col in enumerate(dag.get("layers") or []):
            names = [re.sub(r"^(?:主干起点|支干\s*[A-Z0-9]*|主干汇合终门)[：:]\s*", "", str(by_id.get(gid, {}).get("name") or gid)) for gid in col]
            if len(names) > 1:
                segs.append("并行完成「" + " / ".join(names) + "」")
            elif idx == 0:
                segs.append(f"先完成「{names[0]}」")
            else:
                segs.append(f"再推进「{names[0]}」")
        story = f"这个工作流用于「{title}」：" + (" → ".join(segs) if segs else "按门禁顺序流转") + "。"

    return {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": True,
        "action": "draft_preview",
        "is_draft": True,
        "domain": {
            "domain_id": did,
            "cli_alias": alias,
            "title": title,
            "story_summary": story,
            "is_overlay": True,
            "editable": True,
            "is_core": False,
            "workflow_topology": wf_topo,
            "scope_mode": scope_mode,
            "template": tpl_id,
        },
        "objects": objects,
        "object_relay": relay,
        "gates": gates,
        "rubrics": rubrics,
        "dag": dag,
        "live_tasks": [],
        "tasks_by_gate": {},
    }


# ---------------------------------------------------------------------------
# Overlay Domain Synthesis, Compilation & Persistence
# ---------------------------------------------------------------------------

def _render_domain_md(
    domain_id: str,
    cli_alias: str,
    title: str,
    workflow_topology: str,
    gates: Sequence[Mapping[str, Any]],
    *,
    story_summary: str = "",
) -> str:
    gate_lines = "\n".join(f"- **{g['id']}**：{g.get('name', g['id'])}" for g in gates)
    story_fm = f'story_summary: {json.dumps(story_summary.strip(), ensure_ascii=False)}\n' if story_summary.strip() else ""
    intro = story_summary.strip() or "本域由格物 WebOS 域与门禁流程中心创建（纯声明式 Overlay 域，绑定出厂封存微内核固件）。"
    return (
        f"---\n"
        f'schema_version: "gewu.kernel/v3"\n'
        f'domain_id: "{domain_id}"\n'
        f'cli_alias: "{cli_alias}"\n'
        f'title: "{title}"\n'
        f"{story_fm}"
        f'workflow_topology: "{workflow_topology}"\n'
        f'domain_tier: "declarative"\n'
        f'default_authority: "interactive"\n'
        f"---\n"
        f"# {domain_id} · {title}\n\n"
        f"{intro}\n\n"
        f"## 门禁主干与支干节点\n\n"
        f"{gate_lines}\n"
    )


def _normalize_objects_spec(raw_objects: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    used_prefixes: Set[str] = set()
    idx = 1
    for ot_raw, spec in raw_objects.items():
        ot = str(ot_raw or "").strip().lower()
        if not _SAFE_OBJ_TYPE_RE.fullmatch(ot) or not isinstance(spec, Mapping):
            continue
        pfx = str(spec.get("prefix") or ot[:3]).strip().upper()
        pfx = re.sub(r"[^A-Z0-9]", "", pfx)[:6] or f"O{idx:02d}"
        if not _SAFE_PREFIX_RE.fullmatch(pfx) or pfx in used_prefixes:
            pfx = f"O{idx:02d}"
        used_prefixes.add(pfx)
        part = str(spec.get("partition") or ot).strip()
        odir = str(spec.get("dir") or f"{idx * 10:02d}-{ot}s").strip().strip("/")
        sts = [str(s).strip() for s in (spec.get("statuses") or ["draft", "active", "confirmed", "offline", "retired"]) if _SAFE_STATUS_RE.fullmatch(str(s).strip())]
        if not sts:
            sts = ["draft", "active", "confirmed", "offline", "retired"]
        req = [str(x).strip() for x in (spec.get("required") or ["title"]) if str(x).strip()]
        if "title" not in req:
            req = ["title", *req]
        opt = [str(x).strip() for x in (spec.get("optional") or ["summary", "tags"]) if str(x).strip() and str(x).strip() not in req]
        ent: Dict[str, Any] = {
            "prefix": pfx,
            "partition": part,
            "dir": odir,
            "statuses": list(dict.fromkeys(sts)),
            "required": list(dict.fromkeys(req)),
            "optional": list(dict.fromkeys(opt)),
        }
        if str(spec.get("role") or "").strip().lower() == "package":
            ent["role"] = "package"
            pp = spec.get("package_policy")
            ent["package_policy"] = dict(pp) if isinstance(pp, Mapping) else {"member_fields": ["member_ids"]}
            if "member_ids" not in ent["optional"] and "member_ids" not in ent["required"]:
                ent["optional"].append("member_ids")
        if isinstance(spec.get("upstream_types"), list) and spec["upstream_types"]:
            ent["upstream_types"] = [str(x).strip() for x in spec["upstream_types"] if str(x).strip()]
            if "upstream_ids" not in ent["optional"] and "upstream_ids" not in ent["required"]:
                ent["optional"].append("upstream_ids")
        if isinstance(spec.get("enums"), Mapping) and spec["enums"]:
            ent["enums"] = {str(k): [str(v) for v in vs] for k, vs in spec["enums"].items() if isinstance(vs, list) and vs}
        if isinstance(spec.get("defaults"), Mapping) and spec["defaults"]:
            ent["defaults"] = dict(spec["defaults"])
        out[ot] = ent
        idx += 1
    return out


def _write_overlay_domain_files(
    dom_dir: Path,
    *,
    domain_id: str,
    cli_alias: str,
    title: str,
    workflow_topology: str,
    scope_mode: str,
    objects: Mapping[str, Mapping[str, Any]],
    gates: Sequence[Mapping[str, Any]],
    review_policy: Mapping[str, Any],
    rubrics: Mapping[str, str],
    story_summary: str = "",
) -> None:
    _unseal_tree(dom_dir)
    dom_dir.mkdir(parents=True, exist_ok=True)
    (dom_dir / "schema").mkdir(parents=True, exist_ok=True)
    (dom_dir / "rubrics").mkdir(parents=True, exist_ok=True)

    # Map each object partition cleanly to its owning gate secondary directory (G01-<门禁名称>)
    obj_gate_dir: Dict[str, str] = {}
    for idx, g in enumerate(gates):
        gdir = format_gate_dir_name(str(g.get("id") or f"G{idx + 1}"), str(g.get("name") or ""))
        for ok in [*(g.get("required_objects") or []), *(g.get("target_types") or [])]:
            obj_gate_dir.setdefault(str(ok), gdir)
    partitions = {
        str(sp.get("partition") or ot): obj_gate_dir.get(ot) or str(sp.get("dir") or f"{ot}s")
        for ot, sp in objects.items()
    }
    first_gdir = format_gate_dir_name(str(gates[0].get("id") or "G01"), str(gates[0].get("name") or "资料入库")) if gates else "G01-资料入库"
    scope_pfx = re.sub(r"[^A-Z0-9]", "", cli_alias.upper())[:4] or "TASK"
    layout_doc: Dict[str, Any] = {
        "system_dir": SPECIAL_SYSTEM_DIR,
        "cold_dir": "_inactive",
        "system_subdirs": list(SYSTEM_SUBDIRS_V2),
        "snapshot_ignore_dirs": ["archives", "tmp"],
        "decision_archive": {"subdir": SPECIAL_DECISION_DIR, "prefix": "DEC", "doc_type": "decision"},
        "id_mode": "compact_hash",
        "scope_mode": scope_mode if scope_mode in ("scoped_instance", "singleton") else "scoped_instance",
        "scope_id_mode": "yymm_time_hash",
        "scope_prefix": scope_pfx,
        "strict_root_clean": False,
        "zones": {
            "00-index": {"kind": "projection"},
            SPECIAL_DECISION_DIR: {"kind": "unmanaged", "on_ingest": "keep"},
            f"{first_gdir}/G01a-dropzone": {"kind": "staging", "on_ingest": "move", "report_in_status": True},
            "G01a-dropzone": {"kind": "staging", "on_ingest": "move", "report_in_status": True},
            "00-dropzone": {"kind": "staging", "on_ingest": "move", "report_in_status": True},
            "60-workbench": {"kind": "unmanaged", "on_ingest": "move"},
            "60-exports": {"kind": "output"},
        },
        "partitions": partitions,
    }

    meta_objs: Dict[str, Any] = {}
    for ot, sp in objects.items():
        m_ent = {k: v for k, v in sp.items() if k != "dir"}
        meta_objs[ot] = m_ent
    meta_doc = {"strict_fields": True, "objects": meta_objs}

    rp_clean = {
        "enable_carried_pass": bool(review_policy.get("enable_carried_pass", True)),
        "max_rounds_before_escalate": int(review_policy.get("max_rounds_before_escalate") or 3),
        "forbid_self_review": bool(review_policy.get("forbid_self_review", False)),
        "require_verdict_note": bool(review_policy.get("require_verdict_note", True)),
    }
    gates_doc: Dict[str, Any] = {**rp_clean, "gates": [normalize_gate(g) for g in gates]}

    bp_doc: Dict[str, Any] = {
        "schema": "gewu.blueprint/v1",
        "layout": layout_doc,
        "objects": dict(objects),
        "review_policy": rp_clean,
        "gates": gates_doc["gates"],
    }

    _atomic_write_text(dom_dir / "DOMAIN.md", _render_domain_md(domain_id, cli_alias, title, workflow_topology, gates_doc["gates"], story_summary=story_summary))
    _atomic_write_text(dom_dir / "blueprint.yaml", dump_yaml(bp_doc) + "\n")
    _atomic_write_text(dom_dir / "schema/layout.yaml", dump_yaml(layout_doc) + "\n")
    _atomic_write_text(dom_dir / "schema/meta.yaml", dump_yaml(meta_doc) + "\n")
    _atomic_write_text(dom_dir / "schema/gates.yaml", dump_yaml(gates_doc) + "\n")

    # Write rubrics & auto-create stub rubrics for referenced rubric paths that do not exist yet
    all_rubrics = dict(rubrics)
    for g in gates_doc["gates"]:
        r = str(g.get("rubric") or "").strip()
        if r and _SAFE_RUBRIC_RE.fullmatch(r) and r not in all_rubrics and not (dom_dir / r).is_file():
            all_rubrics[r] = f"# {g['id']} · {g['name']} 盲审准则\n\n- 核查本门禁对应交付卡内容完整性与上下游溯源一致性。\n"
        for cc in (g.get("conditional_checks") or []):
            cr = str(cc.get("rubric") or "").strip() if isinstance(cc, Mapping) else ""
            if cr and _SAFE_RUBRIC_RE.fullmatch(cr) and cr not in all_rubrics and not (dom_dir / cr).is_file():
                all_rubrics[cr] = f"# {g['id']} 条件支干（{cc.get('when', '')}）评审准则\n\n- 核查该分支场景必备条件与风险边界。\n"

    for r_rel, r_txt in all_rubrics.items():
        if _SAFE_RUBRIC_RE.fullmatch(r_rel):
            _atomic_write_text(dom_dir / r_rel, str(r_txt).rstrip("\n") + "\n")


def register_overlay_domain_from_disk(
    overlay_root: Path,
    domain_id: str,
    *,
    source: str = "webos_studio",
    template: str = "",
) -> Dict[str, Any]:
    ov_mod = _load_sibling("gewu_dm_ov_reg", "overlay_registry.py")
    if ov_mod is None:
        return {"ok": False, "error_code": "E_OVERLAY_MOD_MISSING"}
    dom_dir = overlay_root.resolve() / "domains" / domain_id
    fm, _ = _read_frontmatter(dom_dir / "DOMAIN.md")
    reg = ov_mod.load_overlay_registry(overlay_root)
    now = _utc_iso()
    prev = reg["domains"].get(domain_id) if isinstance(reg["domains"].get(domain_id), Mapping) else {}
    reg["domains"][domain_id] = {
        "domain_id": str(fm.get("domain_id") or domain_id),
        "cli_alias": str(fm.get("cli_alias") or domain_id.lower()).lower(),
        "title": str(fm.get("title") or domain_id),
        "status": "approved",
        "source": str(prev.get("source") or source),
        "template": str(prev.get("template") or template),
        "created_at": str(prev.get("created_at") or now),
        "updated_at": now,
    }
    ov_mod.save_overlay_registry(overlay_root, reg, seal_readonly=False)
    return {"ok": True, "domain_id": domain_id, "entry": reg["domains"][domain_id]}


def _check_name_and_alias_available(
    ws_root: Path,
    overlay_root: Path,
    domain_id: str,
    cli_alias: str,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[bool, str, str]:
    ov_mod = _load_sibling("gewu_dm_ov_chk", "overlay_registry.py")
    if not _SAFE_DOMAIN_ID_RE.fullmatch(domain_id):
        return False, "E_INVALID_DOMAIN_ID", "域名须为字母开头、2-49 位字母/数字/_/-（例如 GewuContract）"
    if not _SAFE_ALIAS_RE.fullmatch(cli_alias):
        return False, "E_INVALID_ALIAS", "短别名须为小写字母开头、2-25 位小写字母/数字/_/-（例如 contract）"
    if ov_mod is not None:
        if domain_id.casefold() in ov_mod.CORE_PROTECTED_DOMAINS:
            return False, "E_CORE_DOMAIN_PROTECTED", f"域名 '{domain_id}' 为系统核心保留名，禁止覆盖"
        if cli_alias.casefold() in ov_mod.CORE_PROTECTED_ALIASES:
            return False, "E_CORE_ALIAS_PROTECTED", f"别名 '{cli_alias}' 为系统保留指令，请更换别名"
    existing = discover_all_domains(ws_root, overlay_root, env)
    for d in existing:
        if str(d["domain_id"]).casefold() == domain_id.casefold():
            return False, "E_DOMAIN_EXISTS", f"域 '{domain_id}' 已存在，请换一个域名"
        if str(d["cli_alias"]).casefold() == cli_alias.casefold():
            return False, "E_ALIAS_EXISTS", f"短别名 '{cli_alias}' 已被域 '{d['domain_id']}' 占用"
    return True, "", "ok"


def create_overlay_domain(
    ws_root: Path,
    overlay_root: Path,
    data_root: Path,
    payload: Mapping[str, Any],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    domain_id = str(payload.get("domain_id") or "").strip()
    cli_alias = str(payload.get("cli_alias") or "").strip().lower()
    title = str(payload.get("title") or domain_id).strip()
    tpl_id = str(payload.get("template") or "linear_mainline").strip()
    tpl = DOMAIN_TEMPLATES.get(tpl_id) or DOMAIN_TEMPLATES["linear_mainline"]

    ok_n, ec_n, msg_n = _check_name_and_alias_available(ws_root, overlay_root, domain_id, cli_alias, env)
    if not ok_n:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": ec_n, "message": msg_n}

    scope_mode = str(payload.get("scope_mode") or tpl.get("scope_mode") or "scoped_instance").strip()
    wf_topo = str(payload.get("workflow_topology") or tpl.get("workflow_topology") or "stage_gate").strip()

    raw_objs = payload.get("objects") if isinstance(payload.get("objects"), Mapping) and payload["objects"] else tpl["objects"]
    objects = _normalize_objects_spec(raw_objs)
    if not objects:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_OBJECTS_EMPTY", "message": "域至少须定义 1 种合法对象类型"}

    raw_gates = payload.get("gates") if isinstance(payload.get("gates"), list) and payload["gates"] else tpl["gates"]
    gates = [normalize_gate(g) for g in raw_gates if isinstance(g, Mapping)]
    ok_g, ec_g, msg_g = validate_gates_spec(gates, objects)
    if not ok_g:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": ec_g, "message": msg_g}

    review_policy = dict(payload.get("review_policy") or tpl.get("review_policy") or {})
    rubrics = dict(tpl.get("rubrics") or {})
    if isinstance(payload.get("rubrics"), Mapping):
        for rk, rv in payload["rubrics"].items():
            if _SAFE_RUBRIC_RE.fullmatch(str(rk)):
                rubrics[str(rk)] = str(rv)

    dom_dir = overlay_root.resolve() / "domains" / domain_id
    if overlay_root.resolve() not in dom_dir.parents:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_PATH_TRAVERSAL"}

    _write_overlay_domain_files(
        dom_dir,
        domain_id=domain_id,
        cli_alias=cli_alias,
        title=title,
        workflow_topology=wf_topo,
        scope_mode=scope_mode,
        objects=objects,
        gates=gates,
        review_policy=review_policy,
        rubrics=rubrics,
        story_summary=str(payload.get("story_summary") or "").strip(),
    )
    register_overlay_domain_from_disk(overlay_root, domain_id, source=str(payload.get("source") or "webos_studio"), template=tpl_id)
    (data_root / f"{domain_id}-data").mkdir(parents=True, exist_ok=True)
    return {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": True,
        "action": "created",
        "domain_id": domain_id,
        "cli_alias": cli_alias,
        "title": title,
        "gate_count": len(gates),
        "dag": analyze_gate_dag(gates),
    }


def clone_domain_to_overlay(
    ws_root: Path,
    overlay_root: Path,
    data_root: Path,
    *,
    source_domain: str,
    new_domain_id: str,
    new_alias: str,
    new_title: str = "",
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    doms = discover_all_domains(ws_root, overlay_root, env)
    src = _find_domain(doms, source_domain)
    if src is None:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_DOMAIN_NOT_FOUND", "message": f"未找到源域 '{source_domain}'"}
    ok_n, ec_n, msg_n = _check_name_and_alias_available(ws_root, overlay_root, new_domain_id, new_alias.lower(), env)
    if not ok_n:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": ec_n, "message": msg_n}

    sch = _load_domain_schemas(Path(src["path"]))
    # Strip domain-private python hooks & asserts referencing starlark rules when cloning to pure declarative overlay
    clean_gates: List[Dict[str, Any]] = []
    for g in sch["gates"]:
        ng = dict(g)
        ng.pop("hooks", None)
        ng.pop("asserts", None)
        if isinstance(ng.get("conditional_checks"), list):
            new_ccs = []
            for cc in ng["conditional_checks"]:
                if isinstance(cc, Mapping):
                    c2 = {k: v for k, v in cc.items() if k not in ("hooks", "asserts")}
                    new_ccs.append(c2)
            ng["conditional_checks"] = new_ccs
        clean_gates.append(ng)

    title = str(new_title or f"{src['title']}（自定义派生）").strip()
    return create_overlay_domain(
        ws_root,
        overlay_root,
        data_root,
        {
            "domain_id": new_domain_id,
            "cli_alias": new_alias.lower(),
            "title": title,
            "scope_mode": sch["scope_mode"],
            "workflow_topology": src["workflow_topology"],
            "objects": sch["objects"],
            "gates": clean_gates,
            "review_policy": sch["review_policy"],
            "rubrics": sch["rubrics"],
            "source": f"clone:{src['domain_id']}",
        },
        env=env,
    )


def _update_workspace_preset_domain_files(
    dom_dir: Path,
    *,
    domain_id: str,
    cli_alias: str,
    title: str,
    objects: Optional[Mapping[str, Any]],
    gates: Optional[Sequence[Mapping[str, Any]]],
    review_policy: Optional[Mapping[str, Any]],
    rubrics: Optional[Mapping[str, str]],
    story_summary: Optional[str] = None,
) -> None:
    """Update mutable specification files of an installed workspace WorkPod without touching runtime/."""
    dmd_p = dom_dir / "DOMAIN.md"
    next_md: Optional[str] = None
    if dmd_p.is_file():
        raw_md = dmd_p.read_text("utf-8-sig")
        next_md = _rewrite_domain_md_identity(raw_md, domain_id=domain_id, cli_alias=cli_alias, title=title)
        if story_summary is not None and next_md.startswith("---\n") and "\n---\n" in next_md[4:]:
            end = next_md.find("\n---\n", 4)
            head_l = next_md[4:end].split("\n")
            body = next_md[end + 5:]
            out_l: List[str] = []
            seen_ss = False
            for ln in head_l:
                if re.match(r"^story_summary\s*:", ln):
                    out_l.append(f"story_summary: {json.dumps(story_summary, ensure_ascii=False)}")
                    seen_ss = True
                else:
                    out_l.append(ln)
            if not seen_ss and story_summary:
                out_l.append(f"story_summary: {json.dumps(story_summary, ensure_ascii=False)}")
            next_md = "---\n" + "\n".join(out_l) + "\n---\n" + body
    # Stage & parse existing schema files BEFORE mutating DOMAIN.md to avoid partial writes on error
    staged_meta_p: Optional[Path] = None
    staged_meta_txt = ""
    if objects is not None:
        meta_p = dom_dir / "schema/meta.yaml"
        existing_meta = _parse_yaml(meta_p.read_text("utf-8-sig", errors="replace")) if meta_p.is_file() else {}
        if not isinstance(existing_meta, dict):
            existing_meta = {}
        meta_objs: Dict[str, Any] = {}
        for ot, sp in objects.items():
            if isinstance(sp, Mapping):
                meta_objs[str(ot)] = {k: v for k, v in sp.items() if k != "dir"}
        existing_meta["objects"] = meta_objs
        staged_meta_p = meta_p
        staged_meta_txt = dump_yaml(existing_meta) + "\n"

    staged_gates_p: Optional[Path] = None
    staged_gates_txt = ""
    if gates is not None or review_policy is not None:
        gates_p = dom_dir / "schema/gates.yaml"
        existing_gates = _parse_yaml(gates_p.read_text("utf-8-sig", errors="replace")) if gates_p.is_file() else {}
        if not isinstance(existing_gates, dict):
            existing_gates = {}
        if review_policy is not None:
            for rk in ("enable_carried_pass", "max_rounds_before_escalate", "forbid_self_review", "require_verdict_note"):
                if rk in review_policy:
                    existing_gates[rk] = review_policy[rk]
        if gates is not None:
            existing_gates["gates"] = [normalize_gate(g) for g in gates]
        staged_gates_p = gates_p
        staged_gates_txt = dump_yaml(existing_gates) + "\n"

    if next_md is not None:
        _atomic_write_text(dmd_p, next_md)
    if staged_meta_p is not None:
        _atomic_write_text(staged_meta_p, staged_meta_txt)
    if staged_gates_p is not None:
        _atomic_write_text(staged_gates_p, staged_gates_txt)

    if rubrics:
        for r_rel, r_txt in rubrics.items():
            if _SAFE_RUBRIC_RE.fullmatch(str(r_rel)):
                _atomic_write_text(dom_dir / str(r_rel), str(r_txt).rstrip("\n") + "\n")


def update_overlay_domain(
    ws_root: Path,
    overlay_root: Path,
    domain_token: str,
    patch: Mapping[str, Any],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    doms = discover_all_domains(ws_root, overlay_root, env)
    dom = _find_domain(doms, domain_token)
    if dom is None:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_DOMAIN_NOT_FOUND", "message": f"未找到业务域 '{domain_token}'"}

    dom_dir = Path(dom["path"]).resolve()
    sch = _load_domain_schemas(dom_dir)
    title = str(patch.get("title") or dom["title"]).strip()
    scope_mode = str(patch.get("scope_mode") or sch["scope_mode"]).strip()
    has_objs = isinstance(patch.get("objects"), Mapping) and bool(patch["objects"])
    has_gates = isinstance(patch.get("gates"), list)
    has_rp = isinstance(patch.get("review_policy"), Mapping)
    objects = _normalize_objects_spec(patch["objects"]) if has_objs else sch["objects"]
    gates = [normalize_gate(g) for g in patch["gates"] if isinstance(g, Mapping)] if has_gates else sch["gates"]
    ok_g, ec_g, msg_g = validate_gates_spec(gates, objects)
    if not ok_g:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": ec_g, "message": msg_g}

    review_policy = {**sch["review_policy"], **(dict(patch["review_policy"]) if has_rp else {})}
    rubrics = dict(sch["rubrics"])
    patched_rubrics: Dict[str, str] = {}
    if isinstance(patch.get("rubrics"), Mapping):
        for rk, rv in patch["rubrics"].items():
            if _SAFE_RUBRIC_RE.fullmatch(str(rk)):
                rubrics[str(rk)] = str(rv)
                patched_rubrics[str(rk)] = str(rv)

    cur_fm, _ = _read_frontmatter(dom_dir / "DOMAIN.md")
    story_sum = str(patch.get("story_summary") if patch.get("story_summary") is not None else (cur_fm.get("story_summary") or "")).strip()
    if dom.get("is_overlay"):
        _write_overlay_domain_files(
            dom_dir,
            domain_id=dom["domain_id"],
            cli_alias=dom["cli_alias"],
            title=title,
            workflow_topology=dom["workflow_topology"],
            scope_mode=scope_mode,
            objects=objects,
            gates=gates,
            review_policy=review_policy,
            rubrics=rubrics,
            story_summary=story_sum,
        )
        register_overlay_domain_from_disk(overlay_root, dom["domain_id"])
    else:
        return {
            "schema": DOMAIN_MGR_SCHEMA,
            "ok": False,
            "error_code": "E_BUILTIN_DOMAIN_SEALED",
            "message": f"出厂受控工作舱 '{dom['domain_id']}' 契约受封存保护，禁止直接原位覆写；请先点击「克隆为自定义工作舱」后再自由调整门禁与字段",
        }
    clear_caches()
    return {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": True,
        "action": "updated",
        "domain_id": dom["domain_id"],
        "cli_alias": dom["cli_alias"],
        "title": title,
        "gate_count": len(gates),
        "dag": analyze_gate_dag(gates),
    }


def apply_agent_domain_patch(
    ws_root: Path,
    overlay_root: Path,
    data_root: Path,
    patch: Mapping[str, Any],
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Apply a structured `gewu-domain-patch` proposal produced by an Agent turn."""
    action = str(patch.get("action") or "").strip().lower()
    if action == "create_domain":
        return create_overlay_domain(ws_root, overlay_root, data_root, {**dict(patch), "source": "agent_coedit"}, env=env)

    target_dom = str(patch.get("domain_id") or patch.get("domain") or "").strip()
    if action == "clone_and_update":
        src_dom = str(patch.get("source_domain") or target_dom).strip()
        new_id = str(patch.get("new_domain_id") or f"{src_dom}Custom").strip()
        new_al = str(patch.get("new_alias") or re.sub(r"[^a-z0-9]", "", new_id.lower())[:16]).strip()
        res_c = clone_domain_to_overlay(
            ws_root, overlay_root, data_root,
            source_domain=src_dom, new_domain_id=new_id, new_alias=new_al,
            new_title=str(patch.get("title") or ""), env=env,
        )
        if not res_c.get("ok"):
            return res_c
        target_dom = new_id
        action = "replace_gates" if isinstance(patch.get("gates"), list) else "upsert_gate"

    if not target_dom:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_MISSING_DOMAIN_ID", "message": "提案缺少目标 domain_id"}

    doms = discover_all_domains(ws_root, overlay_root, env)
    dom = _find_domain(doms, target_dom)
    if dom is None:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_DOMAIN_NOT_FOUND", "message": f"未找到目标域 '{target_dom}'"}

    sch = _load_domain_schemas(Path(dom["path"]))
    cur_gates = list(sch["gates"])
    cur_objs = dict(sch["objects"])
    cur_rubs = dict(sch["rubrics"])
    if isinstance(patch.get("objects"), Mapping) and patch["objects"]:
        cur_objs.update(_normalize_objects_spec(patch["objects"]))
    if isinstance(patch.get("rubrics"), Mapping):
        for rk, rv in patch["rubrics"].items():
            if _SAFE_RUBRIC_RE.fullmatch(str(rk)):
                cur_rubs[str(rk)] = str(rv)

    if action in ("replace_gates", "update_gates"):
        if not isinstance(patch.get("gates"), list):
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_INVALID_GATES", "message": "缺少 gates 列表"}
        next_gates = [normalize_gate(g) for g in patch["gates"] if isinstance(g, Mapping)]
    elif action in ("upsert_gate", "upsert_gates", "add_gate", "update_gate"):
        incoming = patch.get("gates") if isinstance(patch.get("gates"), list) else ([patch["gate"]] if isinstance(patch.get("gate"), Mapping) else [])
        if not incoming:
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_INVALID_GATES", "message": "提案缺少 gate / gates 定义"}
        by_id = {g["id"]: g for g in cur_gates}
        order = [g["id"] for g in cur_gates]
        for raw_g in incoming:
            if not isinstance(raw_g, Mapping):
                continue
            gid = str(raw_g.get("id") or "").strip()
            if not gid:
                continue
            merged = {**by_id.get(gid, {}), **dict(raw_g)}
            by_id[gid] = normalize_gate(merged)
            if gid not in order:
                order.append(gid)
        next_gates = [by_id[gid] for gid in order]
    elif action == "delete_gate":
        del_ids = {str(x).strip() for x in (patch.get("gate_ids") or ([patch.get("gate_id")] if patch.get("gate_id") else [])) if str(x).strip()}
        if not del_ids:
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_MISSING_GATE_ID"}
        # Rewire children of deleted gates to deleted gate's parents cleanly
        parents_of = {g["id"]: list(g.get("depends_on") or []) for g in cur_gates}
        next_gates = []
        for g in cur_gates:
            if g["id"] in del_ids:
                continue
            ng = dict(g)
            if ng.get("depends_on"):
                new_deps: List[str] = []
                for d in ng["depends_on"]:
                    if d in del_ids:
                        new_deps.extend(p for p in parents_of.get(d, []) if p not in del_ids)
                    else:
                        new_deps.append(d)
                ng["depends_on"] = list(dict.fromkeys(new_deps))
            next_gates.append(normalize_gate(ng))
    else:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_UNKNOWN_PATCH_ACTION", "message": f"不支持的提案动作 '{action}'"}

    return update_overlay_domain(
        ws_root,
        overlay_root,
        dom["domain_id"],
        {
            "title": patch.get("title") or dom["title"],
            "objects": cur_objs,
            "gates": next_gates,
            "review_policy": patch.get("review_policy") if isinstance(patch.get("review_policy"), Mapping) else sch["review_policy"],
            "rubrics": cur_rubs,
        },
        env=env,
    )


def delete_overlay_domain(overlay_root: Path, domain_id: str) -> Dict[str, Any]:
    ov_mod = _load_sibling("gewu_dm_ov_del", "overlay_registry.py")
    if not _SAFE_DOMAIN_ID_RE.fullmatch(domain_id) or domain_id.casefold() in _CORE_BUILTIN_DOMAINS:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_CORE_DOMAIN_PROTECTED", "message": "核心出厂域禁止删除"}
    dom_dir = (overlay_root.resolve() / "domains" / domain_id).resolve()
    if overlay_root.resolve() not in dom_dir.parents or not dom_dir.is_dir():
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_DOMAIN_NOT_FOUND", "message": f"未找到自定义域 '{domain_id}'"}
    _unseal_tree(dom_dir)
    shutil.rmtree(dom_dir)
    if ov_mod is not None:
        reg = ov_mod.load_overlay_registry(overlay_root)
        reg["domains"].pop(domain_id, None)
        ov_mod.save_overlay_registry(overlay_root, reg, seal_readonly=False)
    return {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": True,
        "action": "deleted",
        "domain_id": domain_id,
        "note": f"已卸载自定义域 '{domain_id}'（对应业务数据卷 {domain_id}-data 已安全保留）",
    }


# ---------------------------------------------------------------------------
# Preset WorkPod Catalog, Safe Deletion & Copilot Restoration (GewuSpace/packages/presets)
# ---------------------------------------------------------------------------

_PRESET_CN_SYNONYMS: Dict[str, str] = {
    "深度研究": "GewuResearch", "深研": "GewuResearch", "研究": "GewuResearch", "research": "GewuResearch",
    "产品设计": "GewuProduct", "产品": "GewuProduct", "product": "GewuProduct",
    "安全审计": "GewuAudit", "审计": "GewuAudit", "合规": "GewuAudit", "audit": "GewuAudit",
    "协同工单": "GewuTicket", "工单": "GewuTicket", "ticket": "GewuTicket",
    "造域母机": "GewuForge", "造域": "GewuForge", "母机": "GewuForge", "forge": "GewuForge",
    "语义编译": "GewuCompile", "编译": "GewuCompile", "compile": "GewuCompile", "semc": "GewuCompile",
}


def _presets_dir(ws_root: Path) -> Path:
    return (ws_root.resolve() / "GewuSpace/packages/presets").resolve()


def list_preset_workpods(ws_root: Path) -> Dict[str, Any]:
    """List preset WorkPod packages archived in GewuSpace/packages/presets/ and their install status."""
    ws_res = ws_root.resolve()
    pdir = _presets_dir(ws_res)
    mf_path = pdir / "presets-manifest.json"
    entries: List[Dict[str, Any]] = []
    if mf_path.is_file():
        try:
            raw = json.loads(mf_path.read_text("utf-8-sig"))
            if isinstance(raw, Mapping) and isinstance(raw.get("presets"), list):
                for it in raw["presets"]:
                    if isinstance(it, Mapping) and str(it.get("domain_id") or "").strip():
                        entries.append(dict(it))
        except (OSError, json.JSONDecodeError):
            entries = []
    if not entries and pdir.is_dir():
        for zp in sorted(pdir.glob("*.zip")):
            did = zp.stem
            if _SAFE_DOMAIN_ID_RE.fullmatch(did):
                entries.append({
                    "domain_id": did,
                    "cli_alias": did.replace("Gewu", "").lower() or did.lower(),
                    "title": did,
                    "zip_file": zp.name,
                    "sha256_16": _sha16(zp.read_bytes()),
                    "bytes": zp.stat().st_size,
                })
    out: List[Dict[str, Any]] = []
    for it in entries:
        did = str(it["domain_id"]).strip()
        zname = str(it.get("zip_file") or f"{did}.zip").strip()
        zp = (pdir / zname).resolve()
        installed = (ws_res / did / "DOMAIN.md").is_file()
        out.append({
            **it,
            "domain_id": did,
            "zip_file": zname,
            "zip_exists": bool(pdir in zp.parents and zp.is_file()),
            "installed": installed,
        })
    return {
        "schema": "gewu.presets/v1",
        "ok": True,
        "presets_dir": "GewuSpace/packages/presets",
        "presets": out,
        "missing": [x["domain_id"] for x in out if not x["installed"]],
    }


def _sync_space_registry_domain(ws_root: Path, domain_id: str, *, remove: bool = False, entry: Optional[Mapping[str, Any]] = None) -> None:
    reg_p = ws_root.resolve() / "GewuSpace/packages/registry.json"
    if not reg_p.is_file():
        return
    try:
        reg = json.loads(reg_p.read_text("utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(reg, dict):
        return
    doms = reg.get("domains")
    if not isinstance(doms, dict):
        doms = {}
        reg["domains"] = doms
    if remove:
        doms.pop(domain_id, None)
    elif entry is not None:
        doms[domain_id] = dict(entry)
    try:
        os.chmod(reg_p, 0o644)
    except OSError:
        pass
    _atomic_write_text(reg_p, json.dumps(reg, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _cleanup_domain_skill_links(ws_root: Path, domain_id: str) -> int:
    skills_root = ws_root.resolve() / ".agents/skills"
    if not skills_root.is_dir():
        return 0
    removed = 0
    dom_res = (ws_root.resolve() / domain_id).resolve()
    for ch in list(skills_root.iterdir()):
        try:
            if ch.is_symlink():
                raw_t = os.readlink(ch)
                tgt = (ch.parent / raw_t).resolve()
                if tgt == dom_res or dom_res in tgt.parents or f"/{domain_id}/" in raw_t.replace("\\", "/"):
                    ch.unlink()
                    removed += 1
        except OSError:
            continue
    return removed


def _link_domain_skills(ws_root: Path, domain_id: str) -> int:
    skills_src = ws_root.resolve() / domain_id / "skills"
    if not skills_src.is_dir():
        return 0
    skills_dst = ws_root.resolve() / ".agents/skills"
    skills_dst.mkdir(parents=True, exist_ok=True)
    linked = 0
    for sk in sorted(skills_src.iterdir()):
        if not sk.is_dir() or not (sk / "SKILL.md").is_file():
            continue
        link_p = skills_dst / sk.name
        try:
            if link_p.is_symlink() or link_p.exists():
                if link_p.is_symlink():
                    link_p.unlink()
                else:
                    continue
            rel_t = os.path.relpath(sk, skills_dst)
            os.symlink(rel_t, link_p)
            linked += 1
        except OSError:
            continue
    return linked


def delete_workpod_domain(
    ws_root: Path,
    overlay_root: Path,
    domain_id: str,
    *,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Delete either a custom overlay WorkPod or an installed workspace preset WorkPod (preserving <Domain>-data)."""
    _ = env
    did = str(domain_id or "").strip()
    if not _SAFE_DOMAIN_ID_RE.fullmatch(did):
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_INVALID_DOMAIN_ID", "message": f"非法工作舱标识 '{did}'"}
    ov_dir = (overlay_root.resolve() / "domains" / did).resolve()
    if overlay_root.resolve() in ov_dir.parents and ov_dir.is_dir():
        res = delete_overlay_domain(overlay_root, did)
        clear_caches()
        return res

    ws_res = ws_root.resolve()
    _PROTECTED_CONTROL_DOMAINS = {"gewuticket", "gewuforge", "gewuspace", "gewuaudit"}
    if did.casefold() in _PROTECTED_CONTROL_DOMAINS:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_CORE_CONTROL_DOMAIN_PROTECTED", "message": f"核心控制面工作舱 '{did}' 受系统保护，禁止在 WebOS 中物理删除"}
    dom_dir = (ws_res / did).resolve()
    if ws_res not in dom_dir.parents or not dom_dir.is_dir() or not (dom_dir / "DOMAIN.md").is_file():
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_DOMAIN_NOT_FOUND", "message": f"未找到工作舱 '{did}'"}

    presets_info = list_preset_workpods(ws_res)
    has_preset = any(p["domain_id"] == did and p.get("zip_exists") for p in presets_info.get("presets", []))
    _unseal_tree(dom_dir)
    shutil.rmtree(dom_dir)
    _cleanup_domain_skill_links(ws_res, did)
    _sync_space_registry_domain(ws_res, did, remove=True)
    clear_caches()
    restore_hint = f"/restore-pod {did}" if has_preset else ""
    note = (
        f"已删除工作舱 '{did}'（数据卷 {did}-data 已完整保留"
        + (f"；随时在副驾输入 `{restore_hint}` 即可从 GewuSpace 预置包一键恢复" if has_preset else "")
        + "）"
    )
    return {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": True,
        "action": "deleted",
        "domain_id": did,
        "is_preset": has_preset,
        "restore_hint": restore_hint,
        "note": note,
    }


def restore_preset_workpod(
    ws_root: Path,
    overlay_root: Path,
    data_root: Path,
    target: str = "all",
    *,
    force: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Restore one or all preset WorkPods from GewuSpace/packages/presets/<Domain>.zip."""
    _ = (overlay_root, data_root, env)
    ws_res = ws_root.resolve()
    pdir = _presets_dir(ws_res)
    cat = list_preset_workpods(ws_res)
    presets = cat.get("presets") or []
    if not presets:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_PRESETS_NOT_FOUND", "message": "未在 GewuSpace/packages/presets/ 找到预置工作舱包"}

    tok = str(target or "all").strip()
    tok_l = tok.casefold()
    is_all = tok_l in ("", "all", "全部", "所有", "*")
    chosen: List[Dict[str, Any]] = []
    if is_all:
        chosen = [p for p in presets if force or not p.get("installed")]
        if not chosen:
            return {
                "schema": DOMAIN_MGR_SCHEMA,
                "ok": True,
                "action": "noop",
                "restored": [],
                "skipped": [p["domain_id"] for p in presets],
                "message": f"全部 {len(presets)} 个预置工作舱均已安装（如需强制重置为出厂版，请使用 `/restore-pod <名称>` 或 `/restore-pod all --force`）。",
            }
    else:
        mapped = _PRESET_CN_SYNONYMS.get(tok_l, tok)
        for p in presets:
            if mapped.casefold() in {
                str(p["domain_id"]).casefold(),
                str(p.get("cli_alias") or "").casefold(),
                str(p.get("title") or "").casefold(),
            } or tok_l in str(p.get("title") or "").casefold():
                chosen = [p]
                break
        if not chosen:
            avail = "、".join(f"{p['domain_id']}({p.get('cli_alias', '')})" for p in presets)
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_PRESET_NOT_FOUND", "message": f"未找到预置工作舱 '{tok}'；可恢复列表：{avail}"}

    restored: List[Dict[str, Any]] = []
    errors: List[str] = []
    for p in chosen:
        did = str(p["domain_id"])
        zp = (pdir / str(p.get("zip_file") or f"{did}.zip")).resolve()
        if pdir not in zp.parents or not zp.is_file():
            errors.append(f"{did}: 缺少预置包 {zp.name}")
            continue
        zbytes = zp.read_bytes()
        exp_sha = str(p.get("sha256_16") or "").strip().lower()
        act_sha = _sha16(zbytes)
        if exp_sha and act_sha != exp_sha:
            errors.append(f"{did}: 预置包哈希校验失败（期望 {exp_sha}，实际 {act_sha}）")
            continue
        dom_dir = (ws_res / did).resolve()
        if ws_res not in dom_dir.parents:
            errors.append(f"{did}: 非法目标路径")
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
                members = zf.infolist()
                has_prefixed = any(m.filename.startswith(f"{did}/") for m in members)
                extracted = 0
                if dom_dir.exists():
                    _unseal_tree(dom_dir)
                    shutil.rmtree(dom_dir)
                dom_dir.mkdir(parents=True, exist_ok=True)
                for zi in members:
                    raw_name = zi.filename.replace("\\", "/")
                    if not raw_name or raw_name.endswith("/"):
                        continue
                    mode = (zi.external_attr >> 16) & 0o170000
                    if mode == stat.S_IFLNK:
                        continue
                    if has_prefixed:
                        if not raw_name.startswith(f"{did}/"):
                            continue
                        rel = raw_name[len(did) + 1:]
                    else:
                        rel = raw_name
                    pp = PurePosixPath(rel)
                    if pp.is_absolute() or ".." in pp.parts or any(pt == "" for pt in pp.parts):
                        continue
                    dst = (dom_dir / Path(*pp.parts)).resolve()
                    if dom_dir not in dst.parents:
                        continue
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(zf.read(zi))
                    perm = (zi.external_attr >> 16) & 0o777
                    try:
                        os.chmod(dst, 0o755 if (perm & 0o111) or dst.name == "gewu" else 0o644)
                    except OSError:
                        pass
                    extracted += 1
            linked = _link_domain_skills(ws_res, did)
            fm, _ = _read_frontmatter(dom_dir / "DOMAIN.md")
            fw_sha = ""
            mf_p = dom_dir / "runtime/substrate-manifest.json"
            if mf_p.is_file() and not mf_p.is_symlink():
                try:
                    mf_obj = json.loads(mf_p.read_text("utf-8-sig"))
                    fmap = mf_obj.get("files") if isinstance(mf_obj, Mapping) else None
                    if isinstance(fmap, Mapping) and fmap:
                        fw_sha = _sha16(json.dumps({k: str(v)[:16] for k, v in fmap.items()}, sort_keys=True))
                except (OSError, json.JSONDecodeError):
                    fw_sha = ""
            _sync_space_registry_domain(ws_res, did, entry={
                "domain_id": did,
                "cli_alias": str(fm.get("cli_alias") or p.get("cli_alias") or did.lower()),
                "version": str(p.get("version") or "v1"),
                "status": "active",
                "archived_zip": f"GewuSpace/packages/presets/{zp.name}",
                "restored_from": f"GewuSpace/packages/presets/{zp.name}",
                "pack_sha256_16": act_sha,
                **({"firmware_files_sha16": fw_sha, "sealed_release": True} if fw_sha else {}),
                "restored_at": _utc_iso(),
                "substrate_version": "3.0.0",
            })
            restored.append({"domain_id": did, "cli_alias": str(p.get("cli_alias") or ""), "title": str(fm.get("title") or p.get("title") or did), "files": extracted, "skills_linked": linked})
        except (OSError, zipfile.BadZipFile) as exc:
            errors.append(f"{did}: 解压恢复失败（{exc}）")

    clear_caches()
    ok_all = bool(restored) and not errors
    names = "、".join(f"{r['title']}({r['domain_id']})" for r in restored)
    msg = f"已从 GewuSpace 预置包恢复工作舱：{names}" if restored else "未恢复任何工作舱"
    if errors:
        msg += f"；部分失败：{'; '.join(errors)}"
    return {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": ok_all,
        "action": "restored",
        "restored": restored,
        "errors": errors,
        "message": msg,
    }


# ---------------------------------------------------------------------------
# Export & Import Verified Declarative Domain ZIP Bundles
# ---------------------------------------------------------------------------

def _pack_domain_dir_zip(dom_dir: Path, domain_id: str) -> Tuple[bool, str, bytes, Dict[str, Any]]:
    fm, _ = _read_frontmatter(dom_dir / "DOMAIN.md")
    did = str(fm.get("domain_id") or domain_id).strip()
    alias = str(fm.get("cli_alias") or did.lower()).strip().lower()
    title = str(fm.get("title") or did).strip()

    files_map: Dict[str, str] = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for cur, dnames, fnames in os.walk(dom_dir, topdown=True, followlinks=False):
            cp = Path(cur)
            dnames[:] = [
                dn for dn in sorted(dnames)
                if not dn.startswith(".") and dn not in ("runtime", "__pycache__", ".venv", ".git") and not _is_link(cp / dn)
            ]
            for fn in sorted(fnames):
                if fn.startswith(".") or fn == "domain-manifest.json":
                    continue
                fp = cp / fn
                if _is_link(fp) or not fp.is_file():
                    continue
                if fp.suffix.lower() not in _ALLOWED_IMPORT_EXTS:
                    continue
                rel = fp.relative_to(dom_dir).as_posix()
                raw = fp.read_bytes()
                files_map[rel] = _sha16(raw)
                zi = zipfile.ZipInfo(filename=f"{did}/{rel}", date_time=(2026, 1, 1, 0, 0, 0))
                zi.external_attr = (0o100644 & 0xFFFF) << 16
                zf.writestr(zi, raw)

        bundle_sha = _sha16(json.dumps(files_map, sort_keys=True, ensure_ascii=False))
        manifest = {
            "schema": DOMAIN_BUNDLE_SCHEMA,
            "domain_id": did,
            "cli_alias": alias,
            "title": title,
            "domain_tier": "declarative",
            "exported_at": _utc_iso(),
            "file_count": len(files_map),
            "bundle_sha16": bundle_sha,
            "files": files_map,
        }
        zi_m = zipfile.ZipInfo(filename=f"{did}/domain-manifest.json", date_time=(2026, 1, 1, 0, 0, 0))
        zi_m.external_attr = (0o100644 & 0xFFFF) << 16
        zf.writestr(zi_m, (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    return True, f"{did}-domain.zip", buf.getvalue(), {"schema": DOMAIN_MGR_SCHEMA, "ok": True, "manifest": manifest}


def export_overlay_domain_zip(overlay_root: Path, domain_id: str) -> Tuple[bool, str, bytes, Dict[str, Any]]:
    """Package a user-created overlay domain into a portable, verified `.zip` bundle (zero runtime/symlinks)."""
    if not _SAFE_DOMAIN_ID_RE.fullmatch(domain_id):
        return False, "E_INVALID_DOMAIN_ID", b"", {"ok": False, "error_code": "E_INVALID_DOMAIN_ID", "message": "非法域名"}
    dom_dir = (overlay_root.resolve() / "domains" / domain_id).resolve()
    if overlay_root.resolve() not in dom_dir.parents or not dom_dir.is_dir() or _is_link(dom_dir):
        return False, "E_OVERLAY_DOMAIN_NOT_FOUND", b"", {
            "ok": False,
            "error_code": "E_OVERLAY_DOMAIN_NOT_FOUND",
            "message": f"未找到自定义域 '{domain_id}'",
        }
    return _pack_domain_dir_zip(dom_dir, domain_id)


def export_workpod_zip(ws_root: Path, overlay_root: Path, domain_id: str) -> Tuple[bool, str, bytes, Dict[str, Any]]:
    """Package any installed WorkPod (overlay or preset workspace domain) into a portable `.zip` bundle."""
    if not _SAFE_DOMAIN_ID_RE.fullmatch(domain_id):
        return False, "E_INVALID_DOMAIN_ID", b"", {"ok": False, "error_code": "E_INVALID_DOMAIN_ID", "message": "非法工作舱标识"}
    ov_dir = (overlay_root.resolve() / "domains" / domain_id).resolve()
    if overlay_root.resolve() in ov_dir.parents and ov_dir.is_dir() and not _is_link(ov_dir):
        return _pack_domain_dir_zip(ov_dir, domain_id)
    ws_dir = (ws_root.resolve() / domain_id).resolve()
    if ws_root.resolve() in ws_dir.parents and ws_dir.is_dir() and not _is_link(ws_dir) and (ws_dir / "DOMAIN.md").is_file():
        return _pack_domain_dir_zip(ws_dir, domain_id)
    return False, "E_DOMAIN_NOT_FOUND", b"", {"ok": False, "error_code": "E_DOMAIN_NOT_FOUND", "message": f"未找到工作舱 '{domain_id}'"}


def _rewrite_domain_md_identity(raw_md: str, *, domain_id: str, cli_alias: str, title: str) -> str:
    txt = raw_md.replace("\r\n", "\n")
    if not txt.startswith("---\n") or "\n---\n" not in txt[4:]:
        return txt
    end = txt.find("\n---\n", 4)
    head_lines = txt[4:end].split("\n")
    body = txt[end + 5 :]
    out_lines: List[str] = []
    seen: Set[str] = set()
    repl = {"domain_id": domain_id, "cli_alias": cli_alias, "title": title}
    for ln in head_lines:
        m = re.match(r"^([a-z][a-z0-9_]*)\s*:", ln)
        if m and m.group(1) in repl:
            k = m.group(1)
            out_lines.append(f'{k}: {json.dumps(repl[k], ensure_ascii=False)}')
            seen.add(k)
        else:
            out_lines.append(ln)
    for k, v in repl.items():
        if k not in seen:
            out_lines.append(f'{k}: {json.dumps(v, ensure_ascii=False)}')
    return "---\n" + "\n".join(out_lines) + "\n---\n" + body


def import_overlay_domain_zip(
    ws_root: Path,
    overlay_root: Path,
    data_root: Path,
    zip_bytes: bytes,
    *,
    override_domain_id: str = "",
    override_alias: str = "",
    override_title: str = "",
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Validate and install an exported/shared declarative domain `.zip` bundle into overlay."""
    if not zip_bytes or len(zip_bytes) > _MAX_IMPORT_ZIP_BYTES:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_ZIP_SIZE_INVALID", "message": "域包大小非法（上限 10MB）"}
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_BAD_ZIP", "message": "上传文件不是合法 ZIP 压缩包"}

    extracted: Dict[str, bytes] = {}
    total_size = 0
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos or len(infos) > _MAX_IMPORT_FILES:
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_ZIP_FILE_COUNT", "message": f"压缩包文件数异常（须在 1..{_MAX_IMPORT_FILES} 之间）"}
        # Determine optional common top-level directory prefix
        raw_names = [i.filename.replace("\\", "/").lstrip("/") for i in infos]
        top_dirs = {n.split("/", 1)[0] for n in raw_names if "/" in n}
        strip_prefix = (next(iter(top_dirs)) + "/") if (len(top_dirs) == 1 and all("/" in n for n in raw_names)) else ""

        for info in infos:
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_ZIP_SYMLINK_FORBIDDEN", "message": f"安全拦截：域包禁止包含符号链接 ({info.filename})"}
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or "\x00" in name or ".." in PurePosixPath(name).parts:
                return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_ZIP_PATH_TRAVERSAL", "message": f"安全拦截：非法路径 ({info.filename})"}
            rel = name[len(strip_prefix):] if (strip_prefix and name.startswith(strip_prefix)) else name
            rel = rel.strip("/")
            parts = PurePosixPath(rel).parts
            if not parts or any(pt.startswith(".") for pt in parts):
                continue
            lower_parts = {pt.lower() for pt in parts}
            if lower_parts & {"runtime", "hooks", "tools", ".git"}:
                return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_DECLARATIVE_ONLY", "message": f"安全拦截：导入域须为纯声明式，禁止携带代码/固件目录 ({rel})"}
            ext = Path(rel).suffix.lower()
            if ext not in _ALLOWED_IMPORT_EXTS:
                return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_FORBIDDEN_FILE_TYPE", "message": f"安全拦截：声明式域包禁止包含 '{ext}' 文件 ({rel})"}
            rem_budget = _MAX_IMPORT_UNCOMPRESSED_BYTES - total_size
            if info.file_size > rem_budget:
                return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_ZIP_BOMB", "message": "解压体积超过 20MB 安全上限"}
            with zf.open(info, "r") as zfp:
                data = zfp.read(rem_budget + 1)
            if len(data) > rem_budget:
                return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_ZIP_BOMB", "message": "解压体积超过 20MB 安全上限"}
            total_size += len(data)
            extracted[rel] = data

    if "DOMAIN.md" not in extracted or "schema/gates.yaml" not in extracted or "schema/meta.yaml" not in extracted:
        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_DOMAIN_BUNDLE_INCOMPLETE", "message": "域包缺少必要契约文件（须含 DOMAIN.md、schema/meta.yaml、schema/gates.yaml）"}

    # Verify manifest checksums if included
    if "domain-manifest.json" in extracted:
        try:
            man = json.loads(extracted["domain-manifest.json"].decode("utf-8"))
            if isinstance(man, Mapping) and isinstance(man.get("files"), Mapping):
                for m_rel, m_sha in man["files"].items():
                    if m_rel not in extracted or _sha16(extracted[m_rel]) != str(m_sha)[:16]:
                        return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_MANIFEST_HASH_MISMATCH", "message": f"域包校验失败：文件 '{m_rel}' 哈希不匹配"}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_MANIFEST_CORRUPT", "message": "domain-manifest.json 解析失败"}

    # Parse identity & validate gates DAG before writing anything to disk
    tmp_dir = Path(tempfile.mkdtemp(prefix="gewu-dom-imp-"))
    try:
        for rel, data in extracted.items():
            dst = (tmp_dir / rel).resolve()
            if tmp_dir.resolve() not in dst.parents:
                return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_ZIP_PATH_TRAVERSAL"}
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)

        fm, _ = _read_frontmatter(tmp_dir / "DOMAIN.md")
        did = str(override_domain_id or fm.get("domain_id") or "").strip()
        alias = str(override_alias or fm.get("cli_alias") or did.lower()).strip().lower()
        title = str(override_title or fm.get("title") or did).strip()
        ok_n, ec_n, msg_n = _check_name_and_alias_available(ws_root, overlay_root, did, alias, env)
        if not ok_n:
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": ec_n, "message": f"{msg_n}（可在导入表单填写新域名/别名以重命名导入）"}

        sch = _load_domain_schemas(tmp_dir)
        ok_g, ec_g, msg_g = validate_gates_spec(sch["gates"], sch["objects"])
        if not ok_g:
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": ec_g, "message": msg_g}

        # Rewrite DOMAIN.md if overridden
        if override_domain_id or override_alias or override_title:
            new_dmd = _rewrite_domain_md_identity(
                (tmp_dir / "DOMAIN.md").read_text("utf-8", errors="replace"),
                domain_id=did, cli_alias=alias, title=title,
            )
            _atomic_write_text(tmp_dir / "DOMAIN.md", new_dmd)

        target_dir = (overlay_root.resolve() / "domains" / did).resolve()
        if overlay_root.resolve() not in target_dir.parents:
            return {"schema": DOMAIN_MGR_SCHEMA, "ok": False, "error_code": "E_PATH_TRAVERSAL"}
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        if target_dir.exists():
            _unseal_tree(target_dir)
            shutil.rmtree(target_dir)
        shutil.copytree(tmp_dir, target_dir)
        for cur, _dns, fns in os.walk(target_dir):
            os.chmod(cur, 0o755)
            for fn in fns:
                os.chmod(Path(cur) / fn, 0o644)
        (target_dir / "domain-manifest.json").unlink(missing_ok=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    register_overlay_domain_from_disk(overlay_root, did, source="imported_zip")
    (data_root / f"{did}-data").mkdir(parents=True, exist_ok=True)
    return {
        "schema": DOMAIN_MGR_SCHEMA,
        "ok": True,
        "action": "imported",
        "domain_id": did,
        "cli_alias": alias,
        "title": title,
        "gate_count": len(sch["gates"]),
        "dag": sch["dag"],
    }


def _parse_flag(args: Sequence[str], flag: str, default: str = "") -> str:
    for i, tok in enumerate(args):
        if tok == flag and i + 1 < len(args):
            return str(args[i + 1]).strip()
        if tok.startswith(flag + "="):
            return tok.split("=", 1)[1].strip()
    return default


def _scan_scope_cards(scope_dir: Path, sch: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    cards: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    if not scope_dir.is_dir() or _is_link(scope_dir):
        return cards, counts
    skip = {"90-system", "S10-system", "_inactive", "00-index", "00-dropzone", "60-workbench", "M02-workbench", "60-exports", "M03-exports"}
    for cur, dnames, fnames in os.walk(scope_dir, topdown=True, followlinks=False):
        cp = Path(cur)
        rel_d = "" if cp == scope_dir else cp.relative_to(scope_dir).as_posix()
        dnames[:] = [dn for dn in sorted(dnames) if not dn.startswith(".") and dn not in skip and not _is_link(cp / dn)]
        if rel_d.split("/")[0] in skip:
            continue
        for fn in sorted(fnames):
            if not fn.endswith(".md") or fn.startswith("."):
                continue
            fp = cp / fn
            if _is_link(fp) or not fp.is_file():
                continue
            fm, _ = _read_frontmatter(fp)
            ot = str(fm.get("object_type") or "").strip()
            st = str(fm.get("status") or "active").strip()
            if not ot or st in ("retired", "offline"):
                continue
            cid = str(fm.get("id") or fp.stem).strip()
            oqs = fm.get("open_questions") if isinstance(fm.get("open_questions"), list) else []
            cards.append({
                "id": cid,
                "object_type": ot,
                "status": st,
                "title": str(fm.get("title") or cid),
                "open_questions": oqs,
                "rel_path": fp.relative_to(scope_dir).as_posix(),
            })
            counts[ot] = counts.get(ot, 0) + 1
    _ = sch
    return cards, counts


def _evaluate_overlay_gates(scope_dir: Path, sch: Mapping[str, Any]) -> Dict[str, Any]:
    cards, counts = _scan_scope_cards(scope_dir, sch)
    lay_sys = str(((sch.get("layout") or {}).get("system_dir")) or "90-system").strip() or "90-system"
    signoff_cands = [scope_dir / lay_sys / "state/gate-signoffs.json", scope_dir / "90-system/state/gate-signoffs.json", scope_dir / "S10-system/state/gate-signoffs.json"]
    signoffs_p = next((p for p in signoff_cands if p.is_file() and not _is_link(p)), signoff_cands[0])
    signoffs: Dict[str, Any] = {}
    if signoffs_p.is_file() and not _is_link(signoffs_p):
        try:
            signoffs = json.loads(signoffs_p.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            signoffs = {}

    gates = list(sch.get("gates") or [])
    results_by_id: Dict[str, Dict[str, Any]] = {}
    gate_rows: List[Dict[str, Any]] = []
    hard_q_cnt = sum(len(c.get("open_questions") or []) for c in cards)

    for g in gates:
        gid = str(g.get("id") or "")
        gname = str(g.get("name") or gid)
        gscope = str(g.get("gate_scope") or "instance")
        need_sign = bool(g.get("human_signoff_required"))
        signed = bool(signoffs.get(gid))
        deps = [str(d) for d in (g.get("depends_on") or [])]

        unpassed_deps = [d for d in deps if results_by_id.get(d, {}).get("status") != "PASSED"]
        status = "PASSED"
        err_code = ""
        reason = ""

        if unpassed_deps:
            dep_r = results_by_id.get(unpassed_deps[0], {}).get("reason") or "未通过"
            status = "PENDING"
            err_code = "E_PREDECESSOR_GATE_UNPASSED"
            reason = f"前置门禁 {', '.join(unpassed_deps)} 未通过（{dep_r}）"
        else:
            req_objs = [str(x) for x in (g.get("required_objects") or [])]
            missing_objs = [ro for ro in req_objs if counts.get(ro, 0) == 0]
            if missing_objs:
                status = "PENDING"
                err_code = "E_REQUIRED_OBJECT_MISSING"
                reason = f"门禁 {gid} 缺少有效 '{missing_objs[0]}' 卡片"
            else:
                st_in = g.get("status_in") if isinstance(g.get("status_in"), Mapping) else {}
                bad_st = ""
                for ot_k, allowed in st_in.items():
                    if not isinstance(allowed, list) or not allowed:
                        continue
                    for c in cards:
                        if c["object_type"] == ot_k and c["status"] not in allowed:
                            bad_st = f"卡片 {c['id']} 状态 '{c['status']}' 不在放行白名单 {allowed} 内"
                            break
                    if bad_st:
                        break
                if bad_st:
                    status = "PENDING"
                    err_code = "E_STATUS_NOT_ALLOWED"
                    reason = bad_st
                elif str(g.get("question_policy") or "").upper() == "H" and hard_q_cnt > 0:
                    status = "PENDING"
                    err_code = "E_OPEN_QUESTIONS_REMAINING"
                    reason = f"门禁 {gid} 仍有 {hard_q_cnt} 项必清疑问未裁决"
                elif need_sign and not signed:
                    status = "AWAITING_HUMAN_SIGNOFF"
                    err_code = "E_HUMAN_SIGNOFF_REQUIRED"
                    reason = f"门禁 {gid} 条件已就绪，等待人工签批放行"

        row = {
            "id": gid,
            "name": gname,
            "gate_scope": gscope,
            "enforcement": "enforce",
            "status": status,
            "human_signoff_required": need_sign,
            "human_signoff": signed,
            "error_code": err_code,
            "reason": reason,
            "pack_digest": _sha16(json.dumps({"gid": gid, "counts": counts}, sort_keys=True)),
        }
        results_by_id[gid] = row
        gate_rows.append(row)

    cur_gate = next((r["id"] for r in gate_rows if r["status"] != "PASSED"), (gate_rows[-1]["id"] if gate_rows else ""))
    all_passed = bool(gate_rows) and all(r["status"] == "PASSED" for r in gate_rows)
    return {
        "current_gate": cur_gate,
        "all_gates_passed": all_passed,
        "gates": gate_rows,
        "card_counts": counts,
        "total_active_cards": len(cards),
        "hard_questions_count": hard_q_cnt,
    }


def run_overlay_kernel_cmd(
    ws_root: Path,
    overlay_root: Path,
    data_root: Path,
    domain_token: str,
    cmd_args: Sequence[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    python_exe: str = "",
) -> Tuple[int, Dict[str, Any]]:
    """Execute standard status/ops/gate/describe commands for an approved declarative overlay domain."""
    _ = python_exe
    doms = discover_all_domains(ws_root, overlay_root, env)
    dom = _find_domain(doms, domain_token)
    if dom is None or not dom.get("is_overlay"):
        return 2, {"ok": False, "error_code": "E_OVERLAY_DOMAIN_NOT_FOUND", "message": f"未找到已批准的自定义域 '{domain_token}'"}
    dom_dir = Path(dom["path"]).resolve()
    if (dom_dir / "runtime").exists() or _is_link(dom_dir / "runtime"):
        return 2, {"ok": False, "error_code": "E_OVERLAY_RUNTIME_FORBIDDEN", "message": "自定义域禁止携带私有 runtime/"}

    sub = str(cmd_args[0]).strip().lower() if cmd_args else "status"
    rest = list(cmd_args[1:])
    did = str(dom["domain_id"])
    alias = str(dom["cli_alias"])
    sch = _load_domain_schemas(dom_dir)
    lay = sch["layout"]
    scope_mode = sch["scope_mode"]
    dom_vol = (data_root.resolve() / f"{did}-data").resolve()

    if sub == "describe":
        di = _load_sibling("gewu_dm_desc", "domain_introspect.py")
        if di is not None and hasattr(di, "dispatch_describe_cli"):
            return di.dispatch_describe_cli(ws_root, dom_dir, rest)

    if sub == "ops":
        mode = _parse_flag(rest, "--mode", "list-scopes").lower()
        if mode == "list-scopes":
            scopes: List[Dict[str, Any]] = []
            if scope_mode == "singleton":
                scopes.append({"scope_id": "default", "title": dom["title"], "uri": f"vol://{did}/default", "status": "active"})
            elif dom_vol.is_dir() and not _is_link(dom_vol):
                for ch in sorted(dom_vol.iterdir()):
                    if not ch.is_dir() or _is_link(ch) or ch.name.startswith((".", "_")):
                        continue
                    meta_p = ch / "90-system/state/scope-meta.json"
                    meta = {}
                    if meta_p.is_file() and not _is_link(meta_p):
                        try:
                            meta = json.loads(meta_p.read_text("utf-8"))
                        except (OSError, json.JSONDecodeError):
                            meta = {}
                    scopes.append({
                        "scope_id": ch.name,
                        "title": str(meta.get("title") or ch.name),
                        "uri": f"vol://{did}/{ch.name}",
                        "status": "active",
                        "created_at": str(meta.get("created_at") or ""),
                    })
            return 0, {"ok": True, "domain": did, "action": "ops", "data": {"mode": "list-scopes", "count": len(scopes), "scopes": scopes}}

        if mode == "init-scope":
            title = _parse_flag(rest, "--title", "新任务")
            yymm = datetime.now(_BEIJING_TZ).strftime("%y%m")
            sid = _parse_flag(rest, "--scope", "") or f"{yymm}-{_sha16(title + _utc_iso() + os.urandom(6).hex())[:8]}"
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{1,47}", sid):
                return 2, {"ok": False, "error_code": "E_INVALID_SCOPE_ID", "message": f"非法作用域 ID '{sid}'"}
            sc_dir = dom_vol if scope_mode == "singleton" else (dom_vol / sid)
            sc_dir.mkdir(parents=True, exist_ok=True)
            for sub_d in ("G01a-dropzone", "00-dropzone", "60-workbench", "60-exports", "90-system/state", "90-system/decisions", "90-system/logs"):
                (sc_dir / sub_d).mkdir(parents=True, exist_ok=True)
            for p_dir in (lay.get("partitions") or {}).values():
                if isinstance(p_dir, str) and p_dir.strip() and ".." not in p_dir and "\\" not in p_dir:
                    cand_p = (sc_dir / p_dir.strip("/")).resolve()
                    if sc_dir.resolve() in cand_p.parents:
                        cand_p.mkdir(parents=True, exist_ok=True)
            _atomic_write_text(
                sc_dir / "90-system/state/scope-meta.json",
                json.dumps({"scope_id": sid, "title": title, "domain_id": did, "created_at": _utc_iso()}, ensure_ascii=False, indent=2) + "\n",
            )
            return 0, {
                "ok": True, "domain": did, "scope": sid, "action": "ops",
                "data": {"mode": "init-scope", "scope_id": sid, "title": title, "uri": f"vol://{did}/{sid}"},
                "capsule": {"tag": "[QA_GATE]", "summary": f"已初始化 {did} 任务作用域 {sid}（{title}）"},
            }
        return 2, {"ok": False, "error_code": "E_UNSUPPORTED_OPS_MODE", "message": f"自定义域暂不支持 ops --mode {mode}"}

    def _resolve_overlay_scope_dir(sc_raw: str) -> Tuple[Optional[Path], str]:
        if scope_mode == "singleton" or not sc_raw:
            return dom_vol, ""
        if not re.fullmatch(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff._-]{0,63}", sc_raw) or ".." in sc_raw or "/" in sc_raw or "\\" in sc_raw or sc_raw.startswith("."):
            return None, f"非法作用域标识 '{sc_raw}'"
        cand = (dom_vol / sc_raw)
        if _is_link(cand):
            return None, f"作用域目录禁止符号链接 '{sc_raw}'"
        cand_r = cand.resolve()
        if cand_r.parent != dom_vol.resolve():
            return None, f"作用域路径越出数据卷边界 '{sc_raw}'"
        return cand_r, ""

    if sub == "status":
        sc = _parse_flag(rest, "--scope", "default" if scope_mode == "singleton" else "")
        sc_dir, sc_err = _resolve_overlay_scope_dir(sc)
        if sc_dir is None:
            return 2, {"ok": False, "error_code": "E_INVALID_SCOPE_ID", "message": sc_err}
        ev = _evaluate_overlay_gates(sc_dir, sch)
        return 0, {
            "ok": True, "domain": did, "scope": sc or "default", "action": "status",
            "data": {
                **ev,
                "stale_objects": {},
                "open_questions_hard": [],
                "open_questions_deferred": [],
            },
            "position": {
                "current_gate": ev["current_gate"],
                "all_gates_passed": ev["all_gates_passed"],
                "stale_count": 0,
                "hard_questions_count": ev["hard_questions_count"],
            },
            "capsule": {"tag": "[QA_GATE]", "summary": f"作用域 {sc or 'default'} 当前门禁：{ev['current_gate']}（活跃卡 {ev['total_active_cards']} 张）"},
        }

    if sub == "gate":
        sc = _parse_flag(rest, "--scope", "default" if scope_mode == "singleton" else "")
        gid = _parse_flag(rest, "--id", "")
        mode = _parse_flag(rest, "--mode", "check").lower()
        sc_dir, sc_err = _resolve_overlay_scope_dir(sc)
        if sc_dir is None:
            return 2, {"ok": False, "error_code": "E_INVALID_SCOPE_ID", "message": sc_err}
        ev = _evaluate_overlay_gates(sc_dir, sch)
        hit_g = next((g for g in ev["gates"] if g["id"].casefold() == gid.casefold()), None)
        if hit_g is None:
            return 2, {"ok": False, "error_code": "E_UNKNOWN_GATE_ID", "message": f"未找到门禁 '{gid}'"}
        if mode in ("human-signoff", "freeze"):
            eff_env = dict(os.environ if env is None else env)
            req_actor = _parse_flag(rest, "--actor", str(eff_env.get("GEWU_ACTOR") or "")).strip()
            req_by = _parse_flag(rest, "--by", "").strip()
            req_adm = _parse_flag(rest, "--admin-token", str(eff_env.get("GEWU_ADMIN_TOKEN") or "")).strip()
            exp_sha = _parse_flag(rest, "--expected-sha", "").strip()
            id_mod = _load_sibling("gewu_dm_id_guard", "agent_identity.py")
            if id_mod is not None:
                admin_init = bool(id_mod._admin_config(ws_root))
                admin_gr = id_mod.verify_active_admin_grant(ws_root, eff_env, explicit_admin_token=req_adm, consume_once=True)
                has_nonce = bool(hasattr(id_mod, "_has_valid_dispatch_nonce") and id_mod._has_valid_dispatch_nonce(ws_root, eff_env, consume=True))
                if admin_init and admin_gr is None and not has_nonce:
                    return 2, {"ok": False, "error_code": "E_ADMIN_AUTH_REQUIRED", "message": "工作区已启用零明文超管防护：自定义域门禁人工签批须先通过 admin elevate 提权"}
                if admin_gr is None and not has_nonce:
                    is_ag = bool(id_mod._is_agent_caller(ws_root, eff_env))
                    hcl, _ = id_mod.resolve_human_control_level(ws_root, eff_env, domain_id=did, domain_alias=alias)
                    acl_m, _ = id_mod.resolve_acl_mode(ws_root, eff_env)
                    actor_is_human = bool(req_actor and id_mod._is_human_reserved_actor(req_actor))
                    by_is_human = bool(req_by and id_mod._is_human_reserved_actor(req_by))
                    if (is_ag or (req_actor and not actor_is_human)) and (hcl == "human_only" or acl_m != "off" or not (actor_is_human or by_is_human)):
                        return 2, {
                            "ok": False,
                            "error_code": "E_ACTOR_SPOOF_BLOCKED",
                            "message": f"自定义域 '{did}' 门禁人工签批须由人类授权执行（当前管控等级：{hcl}，ACL：{acl_m}），禁止未授权 Agent 主体直接签批",
                        }
            if hit_g["status"] not in ("AWAITING_HUMAN_SIGNOFF", "PASSED"):
                return 2, {
                    "ok": False,
                    "error_code": hit_g["error_code"] or "E_GATE_NOT_READY",
                    "message": hit_g["reason"] or f"门禁 {hit_g['id']} 前置条件未满足，无法执行人工签批",
                }
            if exp_sha and exp_sha != hit_g["pack_digest"]:
                return 2, {
                    "ok": False,
                    "error_code": "E_EXPECTED_SHA_MISMATCH",
                    "message": f"门禁签批摘要不匹配：期望 {hit_g['pack_digest']}，收到 {exp_sha}",
                }
            sp = sc_dir / "90-system/state/gate-signoffs.json"
            with _GATE_SIGNOFF_LOCK:
                cur_s: Dict[str, Any] = {}
                if sp.is_file() and not _is_link(sp):
                    try:
                        cur_s = json.loads(sp.read_text("utf-8"))
                    except (OSError, json.JSONDecodeError):
                        cur_s = {}
                cur_s[hit_g["id"]] = {
                    "by": req_by or (req_actor if req_actor else "User"),
                    "note": _parse_flag(rest, "--note", ""),
                    "pack_digest": hit_g["pack_digest"],
                    "ts": _utc_iso(),
                }
                _atomic_write_text(sp, json.dumps(cur_s, ensure_ascii=False, indent=2) + "\n")
            return 0, {"ok": True, "domain": did, "scope": sc or "default", "gate": hit_g["id"], "status": "PASSED", "pack_digest": hit_g["pack_digest"], "capsule": {"summary": f"门禁 {hit_g['id']} 已完成人工签批"}}
        passed = hit_g["status"] == "PASSED"
        return (0 if passed else 2), {
            "ok": passed, "domain": did, "scope": sc or "default", "gate": hit_g["id"],
            "status": hit_g["status"], "error_code": hit_g["error_code"],
            "message": hit_g["reason"] or f"门禁 {hit_g['id']} 校验通过",
            "capsule": {"tag": "[QA_GATE]", "summary": hit_g["reason"] or f"门禁 {hit_g['id']} 校验通过"},
        }

    if sub == "query":
        sc = _parse_flag(rest, "--scope", "default" if scope_mode == "singleton" else "")
        sc_dir, sc_err = _resolve_overlay_scope_dir(sc)
        if sc_dir is None:
            return 2, {"ok": False, "error_code": "E_INVALID_SCOPE_ID", "message": sc_err}
        q_id = _parse_flag(rest, "--id", "").strip()
        q_type = _parse_flag(rest, "--type", "").strip()
        q_status = _parse_flag(rest, "--status", "").strip()
        q_kw = _parse_flag(rest, "--q", "").strip().casefold()
        is_brief = "--brief" in rest
        raw_lim = _parse_flag(rest, "--limit", "15")
        lim = max(1, min(50, int(raw_lim))) if raw_lim.isdigit() else 15
        cards_q, _ = _scan_scope_cards(sc_dir, sch)
        id_set = {x.strip() for x in q_id.split(",") if x.strip()} if q_id else set()
        st_set = {x.strip() for x in q_status.split(",") if x.strip()} if q_status else set()
        tp_set = {x.strip() for x in q_type.split(",") if x.strip()} if q_type else set()
        items_q: List[Dict[str, Any]] = []
        for c in cards_q:
            if id_set and c["id"] not in id_set:
                continue
            if tp_set and c["object_type"] not in tp_set:
                continue
            if st_set and c["status"] not in st_set:
                continue
            fp = sc_dir / c["rel_path"]
            fm_c, body_c = _read_frontmatter(fp)
            if q_kw and q_kw not in c["title"].casefold() and q_kw not in body_c.casefold() and q_kw not in c["id"].casefold():
                continue
            ent_q: Dict[str, Any] = {
                "id": c["id"],
                "object_type": c["object_type"],
                "status": c["status"],
                "title": c["title"],
                "uri": f"vol://{did}/{sc or 'default'}/{c['rel_path']}",
            }
            if not is_brief:
                ent_q["meta"] = fm_c
                ent_q["body"] = body_c
            items_q.append(ent_q)
            if len(items_q) >= lim:
                break
        return 0, {
            "ok": True, "domain": did, "scope": sc or "default", "action": "query",
            "data": {"items": items_q, "count": len(items_q)},
            "capsule": {"tag": "[QA_GATE]", "summary": f"查询命中 {len(items_q)} 张卡片"},
        }

    return 2, {"ok": False, "error_code": "E_UNSUPPORTED_CMD", "message": f"自定义域命令 '{sub}' 暂不支持"}


