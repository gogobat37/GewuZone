#!/usr/bin/env python3
"""Overlay registry reader/writer for container single-directory `gewu-data/.gewu/` persistence.

Security invariants (Python 3.9+ stdlib only):
- Zero symlinks allowed anywhere along `<overlay_root>` or its registered domain/pack paths.
- Overlay domains are strictly declarative (`DOMAIN.md`, `schema/`, `skills/`, `usecases/`).
- Overlay domains are FORBIDDEN from shadowing core system domains (`GewuSpace`, `GewuForge`,
  `GewuAudit`, `GewuTicket`) or carrying a private `runtime/` directory (they always bind the
  sealed read-only firmware from the container image).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

OVERLAY_SCHEMA = "gewu.overlay-registry/v1"
CORE_PROTECTED_DOMAINS = frozenset({"gewuspace", "gewuforge", "gewuaudit", "gewuticket"})
CORE_PROTECTED_ALIASES = frozenset({
    "space", "forge", "audit", "ticket", "pkg", "volumes", "mcp", "web",
    "whoami", "checkin", "admin", "acl", "identity-mode", "list-domains", "peer-call",
    "pack", "peer", "unlock", "seal", "history", "rollback", "help",
})
_SAFE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def resolve_overlay_root(ws_root: Path, env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    eff_env = os.environ if env is None else env
    raw = str(eff_env.get("GEWU_OVERLAY_ROOT") or "").strip()
    if not raw:
        if str(eff_env.get("GEWU_RUNTIME_MODE") or "").strip().lower() == "container":
            data_root = str(eff_env.get("GEWU_DATA_ROOT") or "/volumes").strip()
            raw = str(Path(data_root) / ".gewu")
        else:
            return None
    ov = Path(raw)
    if not ov.is_absolute():
        ov = (ws_root / ov).resolve()
    if _is_link(ov) or (ov.parent.exists() and _is_link(ov.parent)):
        raise RuntimeError("E_OVERLAY_SYMLINK: .gewu Overlay 目录禁止符号链接")
    return ov


def empty_overlay_registry() -> Dict[str, Any]:
    return {"schema": OVERLAY_SCHEMA, "domains": {}, "packs": {}}


def load_overlay_registry(overlay_root: Optional[Path]) -> Dict[str, Any]:
    if overlay_root is None or not overlay_root.exists():
        return empty_overlay_registry()
    if _is_link(overlay_root) or not overlay_root.is_dir():
        raise RuntimeError("E_OVERLAY_CORRUPT: .gewu Overlay 根目录非法或为符号链接")
    reg_p = overlay_root / "registry-overlay.json"
    if not reg_p.exists():
        return empty_overlay_registry()
    if _is_link(reg_p) or not reg_p.is_file():
        raise RuntimeError("E_OVERLAY_CORRUPT: registry-overlay.json 非普通文件或为符号链接")
    try:
        obj = json.loads(reg_p.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"E_OVERLAY_CORRUPT: registry-overlay.json 解析失败：{exc}") from exc
    if not isinstance(obj, dict):
        raise RuntimeError("E_OVERLAY_CORRUPT: registry-overlay.json 顶层须为 JSON 对象")
    doms = obj.get("domains")
    packs = obj.get("packs")
    if doms is not None and not isinstance(doms, dict):
        raise RuntimeError("E_OVERLAY_CORRUPT: registry-overlay.json domains 字段非法")
    if packs is not None and not isinstance(packs, dict):
        raise RuntimeError("E_OVERLAY_CORRUPT: registry-overlay.json packs 字段非法")
    return {
        "schema": str(obj.get("schema") or OVERLAY_SCHEMA),
        "domains": dict(doms or {}),
        "packs": dict(packs or {}),
    }


def save_overlay_registry(overlay_root: Path, registry: Mapping[str, Any], *, seal_readonly: bool = True) -> Path:
    if _is_link(overlay_root):
        raise RuntimeError("E_OVERLAY_SYMLINK: .gewu Overlay 目录禁止符号链接")
    overlay_root.mkdir(parents=True, exist_ok=True)
    reg_p = overlay_root / "registry-overlay.json"
    if reg_p.exists() and _is_link(reg_p):
        raise RuntimeError("E_OVERLAY_SYMLINK: registry-overlay.json 禁止符号链接")
    payload = {
        "schema": OVERLAY_SCHEMA,
        "domains": dict(registry.get("domains") or {}),
        "packs": dict(registry.get("packs") or {}),
    }
    if reg_p.exists():
        try:
            os.chmod(reg_p, 0o644)
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(prefix=".reg-ov-", suffix=".tmp", dir=str(overlay_root))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
            fp.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            fp.flush()
            os.fsync(fp.fileno())
        os.chmod(tmp, 0o444 if seal_readonly else 0o644)
        os.replace(tmp, reg_p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return reg_p


def _parse_domain_frontmatter(dmd: Path) -> Dict[str, str]:
    try:
        raw = dmd.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n")
    except OSError:
        return {}
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return {}
    block = raw[4 : raw.find("\n---\n", 4)]
    out: Dict[str, str] = {}
    for ln in block.splitlines():
        m = re.match(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*:\s*(.*?)\s*$", ln)
        if not m:
            continue
        k, v = m.group(1), m.group(2)
        if "#" in v and not v.startswith(('"', "'")):
            v = v.split("#", 1)[0].strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        out[k] = v.strip()
    return out


def discover_overlay_domains(
    ws_root: Path,
    base_domains: Optional[List[Dict[str, Any]]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Discover approved overlay domains under `<overlay_root>/domains/` safely.

    Returns (overlay_domain_descriptors, warnings).
    """
    warnings: List[str] = []
    try:
        ov_root = resolve_overlay_root(ws_root, env)
    except RuntimeError as exc:
        return [], [str(exc)]
    if ov_root is None or not ov_root.is_dir():
        return [], []
    try:
        reg = load_overlay_registry(ov_root)
    except RuntimeError as exc:
        return [], [str(exc)]
    dom_entries = reg.get("domains") or {}
    if not dom_entries:
        return [], []

    doms_dir = ov_root / "domains"
    if not doms_dir.is_dir() or _is_link(doms_dir):
        return [], []

    # Locate sealed read-only runtime template inside the container image
    base_list = list(base_domains or [])
    existing_ids: Set[str] = {str(d.get("domain_id") or d.get("app_id") or "").casefold() for d in base_list}
    existing_aliases: Set[str] = {str(d.get("cli_alias") or "").casefold() for d in base_list}
    sealed_rt_dir: Optional[Path] = None
    for b in base_list:
        cand_rt = Path(str(b.get("path") or "")) / "runtime"
        if (cand_rt / "kernel/cli.py").is_file() and not _is_link(cand_rt):
            sealed_rt_dir = cand_rt.resolve()
            break
    if sealed_rt_dir is None:
        for cand_name in ("GewuResearch", "GewuTicket", "GewuProduct"):
            cand_rt = ws_root / cand_name / "runtime"
            if (cand_rt / "kernel/cli.py").is_file() and not _is_link(cand_rt):
                sealed_rt_dir = cand_rt.resolve()
                break

    found: List[Dict[str, Any]] = []
    ov_doms_real = doms_dir.resolve()
    for did_key, meta in sorted(dom_entries.items()):
        if not isinstance(meta, Mapping):
            continue
        if str(meta.get("status") or "").strip().lower() != "approved":
            continue
        if not _SAFE_NAME_RE.fullmatch(str(did_key)):
            warnings.append(f"E_OVERLAY_DOMAIN_NAME: 跳过非法 Overlay 域名 '{did_key}'")
            continue
        if did_key.casefold() in CORE_PROTECTED_DOMAINS or did_key.casefold() in existing_ids:
            warnings.append(f"E_OVERLAY_SHADOW_FORBIDDEN: Overlay 域 '{did_key}' 禁止覆盖核心或已存在出厂域")
            continue
        ddir = doms_dir / did_key
        if _is_link(ddir) or not ddir.is_dir() or ddir.resolve().parent != ov_doms_real:
            warnings.append(f"E_OVERLAY_DOMAIN_MISSING: Overlay 域目录缺失或非法 '{did_key}'")
            continue
        if (ddir / "runtime").exists() or _is_link(ddir / "runtime"):
            warnings.append(f"E_OVERLAY_RUNTIME_FORBIDDEN: Overlay 域 '{did_key}' 禁止携带私有 runtime/ 目录（须绑定只读封存固件）")
            continue
        dmd = ddir / "DOMAIN.md"
        if not dmd.is_file() or _is_link(dmd):
            warnings.append(f"E_OVERLAY_DOMAIN_INVALID: Overlay 域 '{did_key}' 缺少 DOMAIN.md")
            continue
        fm = _parse_domain_frontmatter(dmd)
        did = str(fm.get("domain_id") or did_key).strip()
        alias = str(fm.get("cli_alias") or did.lower()).strip().lower()
        if not _SAFE_NAME_RE.fullmatch(alias) or alias in CORE_PROTECTED_ALIASES or alias in existing_aliases:
            warnings.append(f"E_OVERLAY_ALIAS_CONFLICT: Overlay 域 '{did}' 别名 '{alias}' 与系统保留或既有域冲突")
            continue
        if sealed_rt_dir is None:
            warnings.append(f"E_OVERLAY_NO_SEALED_RUNTIME: 缺少只读出厂封存固件模板，无法挂载 Overlay 域 '{did}'")
            continue
        found.append({
            "kind": "v3",
            "directory": did_key,
            "domain_id": did,
            "app_id": did,
            "cli_alias": alias,
            "title": str(fm.get("title") or did),
            "path": str(ddir.resolve()),
            "runtime_path": str(sealed_rt_dir),
            "security_tier": "overlay_declarative",
            "backup_supported": False,
            "is_overlay": True,
        })
        existing_ids.add(did.casefold())
        existing_aliases.add(alias.casefold())
    return found, warnings
