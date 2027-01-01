#!/usr/bin/env python3
"""GewuForge space & domain compliance, anti-bypass, integrity & security auditor (`./gewu.command forge audit`).

Inspects GewuSpace, all online/disabled domains, shared packs, skill links, and live volumes (read-only)
for out-of-kernel modifications, bypass scripts, weakened contracts, integrity drift, and security vulnerabilities,
then writes structured Markdown + JSON audit reports into vol://GewuForge/<Scope>/90-system/reports/.
"""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import zipfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

_FORGE_ROOT = Path(__file__).resolve().parents[1]
_RUNTIME_DIR = _FORGE_ROOT / "runtime"
_WORKSHOP_DIR = _FORGE_ROOT / "workshop"
for _p in (str(_RUNTIME_DIR), str(_WORKSHOP_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from kernel.codec import sha256_16  # noqa: E402
from kernel.schema import load_and_lint_domain  # noqa: E402
from kernel.store import IDStore, KernelError, assert_within_fence, atomic_write_text, utc_now_iso  # noqa: E402
import tool_linter  # noqa: E402

SKIP_SCAN_DIRS = frozenset({
    "GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs",
    "vendor", "demo", "build", "dist", "logs", "backups", "instances", "outputs",
})
_SCRIPT_EXTS = frozenset({".py", ".sh", ".cmd", ".bat", ".command", ".js", ".mjs", ".ts"})
_SECRET_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("hardcoded_gewu_token", re.compile(r"\b(?:GEWU_ADMIN_TOKEN|GEWU_BADGE)\s*=\s*[\"'][A-Za-z0-9._-]{16,}[\"']")),
)
_CONTROL_TAMPER_RE = re.compile(
    r"(?:\.runtime/identity(?:/(?:admin|sessions|acl)\.json)?|GewuSpace/policies/governance\.yaml|GewuSpace/packages/registry\.json)"
)
_SPACE_IMPORT_RE = re.compile(r"^\s*(?:from\s+GewuSpace\b|import\s+GewuSpace\b)", re.M)
_OTHER_VOL_RE = re.compile(r"\bvolumes/([A-Za-z][A-Za-z0-9_-]*)-data\b")
_CDN_RE = re.compile(r"https?://(?:cdn\.jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com|fonts\.googleapis\.com|code\.jquery\.com)/", re.I)
_HOST_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|Volumes|mnt)/[^\s\"'<>|()\[\]{}]+"
    r"|(?:[A-Za-z]:\\(?:Users|Windows|Program Files|Temp|tmp|opt|var)\\|(?<!\\)\\\\[A-Za-z0-9][A-Za-z0-9._-]{1,62}\\(?!\\)[A-Za-z0-9._$-]+\\)[^\s\"'<>|()\[\]{}]+"
)
_SCOPE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _load_mod(name: str, path: Path) -> Optional[Any]:
    if not path.is_file() or path.is_symlink():
        return None
    if path.suffix == ".py":
        sp = importlib.util.spec_from_file_location(name, str(path))
    else:
        sp = importlib.util.spec_from_loader(name, importlib.machinery.SourceFileLoader(name, str(path)))
    if sp is None or sp.loader is None:
        return None
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def _is_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        if os.name == "nt":
            return bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False
    return False


def _read_domain_header(dom_dir: Path) -> Dict[str, Any]:
    dmd = dom_dir / "DOMAIN.md"
    if not dmd.is_file() or _is_link(dmd):
        return {}
    raw = dmd.read_text("utf-8", errors="ignore").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return {}
    head = raw[4 : raw.find("\n---\n", 4)]
    out: Dict[str, Any] = {}
    cur_list: Optional[str] = None
    for ln in head.splitlines():
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        st = ln.lstrip(" ")
        if cur_list and st.startswith("- "):
            out[cur_list].append(st[2:].strip().strip("\"'"))
            continue
        cur_list = None
        if ln[0].isspace():
            continue
        m = re.match(r"^([a-z][a-z0-9_]*)\s*:\s*(.*?)\s*$", ln)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        if not v:
            out[k] = []
            cur_list = k
        elif v.startswith("[") and v.endswith("]"):
            out[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")]
        else:
            if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                v = v[1:-1]
            out[k] = v
    return out


class _AuditCollector:
    def __init__(self, ws_root: Path, cm_mod: Optional[Any], env: Mapping[str, str]) -> None:
        self.ws_root = ws_root
        self.cm_mod = cm_mod
        self.env = env
        self.findings: List[Dict[str, Any]] = []
        self.targets_seen: Set[str] = set()

    def _clean(self, text: str) -> str:
        if self.cm_mod is not None and hasattr(self.cm_mod, "redact_host_paths"):
            return str(self.cm_mod.redact_host_paths(text, ws_root=self.ws_root, env=self.env))
        return _HOST_PATH_RE.sub("<redacted-path>", str(text).replace(str(self.ws_root), "."))

    def add(
        self,
        *,
        severity: str,
        category: str,
        code: str,
        target: str,
        path: str,
        title: str,
        detail: str,
        remediation: str,
    ) -> None:
        self.targets_seen.add(target)
        idx = len(self.findings) + 1
        self.findings.append({
            "id": f"AUD-{idx:03d}",
            "severity": severity,
            "category": category,
            "code": code,
            "target": target,
            "path": self._clean(path),
            "title": self._clean(title),
            "detail": self._clean(detail),
            "remediation": self._clean(remediation),
        })


def _load_archived_release_manifest(ws_root: Path, archived_zip_rel: str) -> Tuple[Optional[Dict[str, Any]], str]:
    if not archived_zip_rel:
        return None, "missing_ref"
    zp_raw = ws_root / archived_zip_rel
    if _is_link(zp_raw):
        return None, "symlink"
    zp = zp_raw.resolve()
    if ws_root.resolve() not in zp.parents or not zp.is_file():
        return None, "missing_file"
    if not zipfile.is_zipfile(zp):
        return None, "corrupt_zip"
    try:
        with zipfile.ZipFile(zp, "r") as zf:
            if "RELEASE-MANIFEST.json" not in zf.namelist():
                return None, "missing_manifest"
            zi = zf.getinfo("RELEASE-MANIFEST.json")
            if zi.file_size > 10 * 1024 * 1024:
                return None, "manifest_too_large"
            mf = json.loads(zf.read(zi).decode("utf-8-sig"))
            return (mf if isinstance(mf, dict) else None), "ok"
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
        return None, "corrupt_manifest"


def _audit_domain_firmware(
    col: _AuditCollector,
    dom_dir: Path,
    domain_id: str,
    reg_ent: Optional[Mapping[str, Any]],
    sub_kernel_hashes: Mapping[str, str],
) -> None:
    rt_dir = dom_dir / "runtime"
    if not rt_dir.is_dir() or _is_link(rt_dir):
        col.add(
            severity="P0", category="firmware_integrity", code="AUD_FIRMWARE_MISSING",
            target=domain_id, path=f"{domain_id}/runtime",
            title="缺失或被替换为符号链接的封存微内核目录",
            detail="业务域缺少合法的 runtime/ 目录或存在符号链接劫持。",
            remediation=f"执行 `./gewu.command forge upgrade-substrate --target {domain_id}` 恢复母本封存微内核。",
        )
        return
    mf_p = rt_dir / "substrate-manifest.json"
    if not mf_p.is_file() or _is_link(mf_p):
        col.add(
            severity="P0", category="firmware_integrity", code="AUD_FIRMWARE_MANIFEST_MISSING",
            target=domain_id, path=f"{domain_id}/runtime/substrate-manifest.json",
            title="缺少封存微内核完整性清单",
            detail="runtime/substrate-manifest.json 缺失或为符号链接，无法验真微内核固件。",
            remediation=f"执行 `./gewu.command forge upgrade-substrate --target {domain_id}` 重新封存微内核。",
        )
        return
    try:
        rt_mf = json.loads(mf_p.read_text("utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        col.add(
            severity="P0", category="firmware_integrity", code="AUD_FIRMWARE_MANIFEST_CORRUPT",
            target=domain_id, path=f"{domain_id}/runtime/substrate-manifest.json",
            title="微内核封存清单损坏",
            detail=f"无法解析 substrate-manifest.json：{exc}",
            remediation=f"执行 `./gewu.command forge upgrade-substrate --target {domain_id}` 重建封存微内核。",
        )
        return

    rt_files = rt_mf.get("files") if isinstance(rt_mf.get("files"), dict) else {}
    if not rt_files:
        col.add(
            severity="P0", category="firmware_integrity", code="AUD_FIRMWARE_EMPTY",
            target=domain_id, path=f"{domain_id}/runtime/substrate-manifest.json",
            title="微内核封存文件清单为空",
            detail="substrate-manifest.json 未声明任何受保护微内核文件。",
            remediation=f"执行 `./gewu.command forge upgrade-substrate --target {domain_id}` 重新封存。",
        )
        return

    tampered_files: List[str] = []
    for rel_s, exp_sha in sorted(rt_files.items()):
        p_obj = PurePosixPath(str(rel_s))
        if p_obj.is_absolute() or ".." in p_obj.parts or "\\" in str(rel_s):
            tampered_files.append(str(rel_s))
            continue
        fp = rt_dir.joinpath(*p_obj.parts)
        if not fp.is_file() or _is_link(fp) or sha256_16(fp.read_bytes()) != str(exp_sha)[:16]:
            tampered_files.append(str(rel_s))
    if tampered_files:
        col.add(
            severity="P0", category="firmware_integrity", code="AUD_FIRMWARE_TAMPERED",
            target=domain_id, path=f"{domain_id}/runtime/{tampered_files[0]}",
            title="检测到封存微内核文件被旁路篡改或缺失",
            detail=f"以下 runtime/ 文件与 substrate-manifest.json 16 位哈希不一致：{', '.join(tampered_files[:5])}（共 {len(tampered_files)} 个）。",
            remediation=f"严禁手工修改 runtime/；立即执行 `./gewu.command forge upgrade-substrate --target {domain_id}` 原子恢复封存固件并排查篡改来源。",
        )

    extra_rt: List[str] = []
    symlink_rt: List[str] = []
    for fp in sorted(rt_dir.rglob("*")):
        rel = fp.relative_to(rt_dir)
        if "__pycache__" in rel.parts or rel.as_posix() == "substrate-manifest.json":
            continue
        if _is_link(fp):
            symlink_rt.append(rel.as_posix())
            continue
        if fp.is_file() and rel.as_posix() not in rt_files:
            extra_rt.append(rel.as_posix())
    if symlink_rt:
        col.add(
            severity="P0", category="firmware_integrity", code="AUD_FIRMWARE_SYMLINK",
            target=domain_id, path=f"{domain_id}/runtime/{symlink_rt[0]}",
            title="封存微内核目录存在符号链接",
            detail=f"runtime/ 下检出非法符号链接：{', '.join(symlink_rt[:5])}。",
            remediation=f"清除符号链接后执行 `./gewu.command forge upgrade-substrate --target {domain_id}`。",
        )
    if extra_rt:
        col.add(
            severity="P0", category="firmware_integrity", code="AUD_FIRMWARE_UNREGISTERED_FILE",
            target=domain_id, path=f"{domain_id}/runtime/{extra_rt[0]}",
            title="封存微内核目录存在未登记注入文件",
            detail=f"runtime/ 下检出未在 substrate-manifest.json 签名的文件：{', '.join(extra_rt[:5])}。",
            remediation=f"移除未登记文件并执行 `./gewu.command forge upgrade-substrate --target {domain_id}`。",
        )

    actual_fw_sha16 = sha256_16(json.dumps({k: str(v)[:16] for k, v in rt_files.items()}, sort_keys=True))
    if reg_ent is not None:
        exp_reg_fw = str(reg_ent.get("firmware_files_sha16") or "").strip()
        if exp_reg_fw and exp_reg_fw != actual_fw_sha16:
            col.add(
                severity="P0", category="firmware_integrity", code="AUD_REGISTRY_FIRMWARE_MISMATCH",
                target=domain_id, path="GewuSpace/packages/registry.json",
                title="业务域固件指纹与空间注册表不一致",
                detail=f"域内清单摘要 {actual_fw_sha16} 与 registry.json 锁定值 {exp_reg_fw} 冲突（可能发生清单与固件同步篡改）。",
                remediation=f"核验域来源合法性；如为合法固件升级请经 `./gewu.command pkg update {domain_id} <包>` 或 `./gewu.command forge upgrade-substrate --target {domain_id}` 重建信任链。",
            )

    if sub_kernel_hashes:
        drifted_k = [k for k, h in sorted(sub_kernel_hashes.items()) if str(rt_files.get(k) or "")[:16] != h]
        if drifted_k:
            col.add(
                severity="P2", category="firmware_integrity", code="AUD_FIRMWARE_SUBSTRATE_DRIFT",
                target=domain_id, path=f"{domain_id}/runtime/substrate-manifest.json",
                title="业务域微内核版本落后于母机当前母本",
                detail=f"相对 GewuForge/substrate/kernel/ 存在 {len(drifted_k)} 个微内核模块版本差异（如 {', '.join(drifted_k[:3])}）。",
                remediation=f"执行 `./gewu.command forge upgrade-substrate --target {domain_id}` 原子升级至最新封存微内核。",
            )


def _audit_domain_release_integrity(
    col: _AuditCollector,
    ws_root: Path,
    dom_dir: Path,
    domain_id: str,
    reg_ent: Optional[Mapping[str, Any]],
    *,
    require_sealed: bool,
    is_disabled: bool = False,
) -> None:
    loc_prefix = f"GewuSpace/packages/disabled/{domain_id}" if is_disabled else domain_id
    if reg_ent is None:
        if not is_disabled:
            col.add(
                severity="P0" if require_sealed else "P1",
                category="firmware_integrity",
                code="AUD_SHADOW_UNREGISTERED_DOMAIN",
                target=domain_id,
                path=loc_prefix,
                title="发现绕过空间包管理私自放置的未登记业务域（影子域）",
                detail=f"目录 {loc_prefix}/ 存在业务域结构，但未在 GewuSpace/packages/registry.json 登记上线。",
                remediation=f"将改动迁回母机完成 `forge draft --target {domain_id} --from-online -> trial -> publish` 后经 `./gewu.command pkg online <zip>` 规范上线，或移除违规影子目录。",
            )
        return

    is_sealed = bool(reg_ent.get("sealed_release", False))
    az = str(reg_ent.get("archived_zip") or "").strip()
    if not is_sealed:
        col.add(
            severity="P0" if require_sealed else "P2",
            category="release_integrity",
            code="AUD_UNSEALED_DOMAIN",
            target=domain_id,
            path="GewuSpace/packages/registry.json",
            title="业务域未通过签批发行包上线（sealed_release=false）",
            detail=f"域 {domain_id} 当前以未签批状态登记（require_sealed_releases={require_sealed}），缺乏不可篡改的发行基线。",
            remediation=f"通过 `./gewu.command forge draft --target {domain_id} --from-online` -> `trial` -> `publish` 生成带 RELEASE-MANIFEST.json 的正式包后执行 `pkg update`。",
        )
        return

    mf, status = _load_archived_release_manifest(ws_root, az)
    if mf is None:
        col.add(
            severity="P1", category="release_integrity", code="AUD_ARCHIVED_RELEASE_UNVERIFIABLE",
            target=domain_id, path=az or "GewuSpace/packages/archive",
            title="已签批域缺少可核验的归档发行包",
            detail=f"registry.json 声明 sealed_release=true，但归档包 '{az or '<空>'}' 状态异常（{status}），无法复核现场文件是否遭旁路篡改。",
            remediation=f"补齐原始归档包或经母机重新签批发布后执行 `./gewu.command pkg update {domain_id} <新发行包.zip>`。",
        )
        return

    fmap = mf.get("files") if isinstance(mf.get("files"), dict) else {}
    mod_code: List[str] = []
    mod_contract: List[str] = []
    deleted_files: List[str] = []
    for rel_s, exp_sha in sorted(fmap.items()):
        rel_str = str(rel_s)
        if rel_str.startswith("usecases/") and rel_str.endswith(".md"):
            continue
        if rel_str.startswith("runtime/"):
            # runtime/ is already cryptographically verified against substrate-manifest.json + registry.json in Dimension 1;
            # skipping it here prevents false positives after legitimate `forge upgrade-substrate` firmware upgrades.
            continue
        p_obj = PurePosixPath(rel_str)
        if p_obj.is_absolute() or ".." in p_obj.parts or "\\" in rel_str:
            continue
        fp = dom_dir.joinpath(*p_obj.parts)
        if not fp.is_file() or _is_link(fp):
            deleted_files.append(rel_str)
            continue
        if sha256_16(fp.read_bytes()) != str(exp_sha)[:16]:
            if rel_str.startswith(("runtime/", "tools/", "hooks/")) or fp.suffix.lower() in _SCRIPT_EXTS:
                mod_code.append(rel_str)
            else:
                mod_contract.append(rel_str)

    extra_scripts: List[str] = []
    extra_other: List[str] = []
    bad_usecases: List[str] = []
    _EXEMPT_DOT_DIRS = frozenset({".local", ".venv", ".git"})
    for fp in sorted(dom_dir.rglob("*")):
        rel = fp.relative_to(dom_dir)
        if "__pycache__" in rel.parts or fp.name == ".DS_Store" or fp.name.endswith((".pyc", ".pyo")):
            continue
        if _is_link(fp) or fp.is_dir():
            continue
        if rel.parts and rel.parts[0] in _EXEMPT_DOT_DIRS:
            continue
        rp = rel.as_posix()
        if rel.parts and rel.parts[0] == "usecases":
            if fp.suffix.lower() != ".md":
                bad_usecases.append(rp)
            continue
        if rel.parts and rel.parts[0] == "runtime":
            continue
        if rp not in fmap:
            if fp.suffix.lower() in _SCRIPT_EXTS:
                extra_scripts.append(rp)
            else:
                extra_other.append(rp)

    if is_disabled:
        if mod_code or mod_contract or deleted_files or extra_scripts or extra_other or bad_usecases:
            sample = (mod_code + extra_scripts + bad_usecases + mod_contract + deleted_files + extra_other)[:5]
            col.add(
                severity="P0", category="release_integrity", code="AUD_DISABLED_PKG_TAMPERED",
                target=domain_id, path=f"{loc_prefix}/{sample[0]}",
                title="已下线离线域副本与归档发行清单不符（疑似篡改）",
                detail=f"disabled/{domain_id} 存在 {len(mod_code)+len(mod_contract)} 处改动、{len(extra_scripts)+len(extra_other)+len(bad_usecases)} 个未登记文件、{len(deleted_files)} 处缺失（样例：{', '.join(sample)}）。",
                remediation=f"执行 `./gewu.command pkg delete {domain_id}` 清除被污染的离线副本，需恢复时从可信归档包 `./gewu.command pkg online {az}` 重新上线。",
            )
        return

    is_forge_self = domain_id == "GewuForge"
    remedy_update = (
        "母机开发态改动完成后，请执行 `./gewu.command forge certify --self --self-scenario release` 并经人类签批 `./gewu.command forge publish --self` + `./gewu.command pkg update GewuForge <zip>` 收口。"
        if is_forge_self
        else f"严禁跳过母机直接热改在线域；请执行 `./gewu.command forge draft --target {domain_id} --from-online` 将合规改动纳管 -> `forge certify` 出厂认证 -> `forge publish` 签批 -> `./gewu.command pkg update {domain_id} <zip>`。"
    )
    if mod_code:
        col.add(
            severity="P1" if is_forge_self else "P0",
            category="release_integrity",
            code="AUD_BYPASS_CODE_MODIFIED",
            target=domain_id,
            path=f"{loc_prefix}/{mod_code[0]}",
            title="检测到绕过签批发布流程的在线域脚本/代码热修改",
            detail=f"以下受管脚本与归档发行包 {az} 的 RELEASE-MANIFEST.json 哈希不符：{', '.join(mod_code[:6])}（共 {len(mod_code)} 个）。",
            remediation=remedy_update,
        )
    if extra_scripts or bad_usecases:
        all_inj = extra_scripts + bad_usecases
        col.add(
            severity="P1" if is_forge_self else "P0",
            category="release_integrity",
            code="AUD_BYPASS_SCRIPT_INJECTED",
            target=domain_id,
            path=f"{loc_prefix}/{all_inj[0]}",
            title="检测到脱离发布清单私自注入的可执行脚本",
            detail=f"在线域中存在未登记在 RELEASE-MANIFEST.json 的脚本文件：{', '.join(all_inj[:6])}（共 {len(all_inj)} 个），存在绕过微内核与 AST 安全检查的高风险。",
            remediation=(
                remedy_update
                if is_forge_self
                else f"立即审查并移除未登记脚本；若为真实业务诉求，须通过母机 {remedy_update}"
            ),
        )
    if mod_contract or deleted_files or extra_other:
        sample_c = (mod_contract + deleted_files + extra_other)[:6]
        col.add(
            severity="P2" if is_forge_self else "P1",
            category="release_integrity",
            code="AUD_BYPASS_CONTRACT_DRIFT",
            target=domain_id,
            path=f"{loc_prefix}/{sample_c[0]}",
            title="在线域契约/技能/文档偏离已签批发行基线",
            detail=f"相对归档发行包 {az} 检出修改 {len(mod_contract)} 处、新增 {len(extra_other)} 处、删除 {len(deleted_files)} 处（样例：{', '.join(sample_c)}）。",
            remediation=remedy_update,
        )


def _audit_domain_bypass_and_ast(
    col: _AuditCollector,
    ws_root: Path,
    dom_dir: Path,
    domain_id: str,
) -> None:
    ws_str = str(ws_root.resolve())
    home_str = str(Path.home().resolve())
    is_forge_self = domain_id == "GewuForge"
    stock_wb = _FORGE_ROOT / "substrate/tool-catalog/workbench.py"
    stock_wb_sha16 = sha256_16(stock_wb.read_bytes()) if stock_wb.is_file() and not _is_link(stock_wb) else ""

    # 1. Symlink / junction check across entire domain tree
    sym_hits: List[str] = []
    for fp in sorted(dom_dir.rglob("*")):
        rel = fp.relative_to(dom_dir)
        if "__pycache__" in rel.parts:
            continue
        if _is_link(fp):
            sym_hits.append(rel.as_posix())
    if sym_hits:
        col.add(
            severity="P0", category="kernel_bypass_and_ast", code="AUD_SYMLINK_IN_DOMAIN",
            target=domain_id, path=f"{domain_id}/{sym_hits[0]}",
            title="业务域目录内存在非法符号链接或目录联接",
            detail=f"检出 {len(sym_hits)} 处符号链接（样例：{', '.join(sym_hits[:5])}），可能用于逃逸路径围墙或劫持执行。",
            remediation=f"删除所有非法符号链接，并经 `./gewu.command pkg verify` 重新验签。",
        )

    # 2. tool_linter AST security & dual-tier budget audit on tools/, hooks/, skills/*/scripts/
    lint_res = tool_linter.lint_domain_tools_and_hooks(dom_dir, run_help_probe=False)
    for err in lint_res.get("errors") or []:
        err_s = str(err)
        is_p0 = any(
            kw in err_s
            for kw in (
                "E_DIRECT_VOLUME_WRITE_FORBIDDEN", "E_HOOK_WRITE_FORBIDDEN", "E_RAW_VOLUME_RESOLVE",
                "禁用模块", "禁用调用", "shell=True", "禁用双下划线", "符号链接", "禁止点文件",
            )
        )
        col.add(
            severity="P0" if is_p0 else "P1",
            category="kernel_bypass_and_ast",
            code="AUD_AST_BYPASS_OR_SECURITY" if is_p0 else "AUD_TOOL_BUDGET_OR_STYLE",
            target=domain_id,
            path=f"{domain_id}/tools",
            title="盒外脚本违反微内核安全沙箱或旁路写盘禁令" if is_p0 else "盒外脚本违反命名/预算/静态规范",
            detail=err_s,
            remediation=f"严禁盒外脚本直写数据卷、私读卷配置或使用危险反射/Shell 执行；请将读写收口至微内核 `put`/`query` 或晋升为无状态共享 `packs/`，并重跑 `forge draft --from-online` + `trial`。",
        )

    # 3. Extended bypass, privilege-escalation, cross-domain, secret, CDN & host-path scan
    for fp in sorted(dom_dir.rglob("*")):
        rel = fp.relative_to(dom_dir)
        if "__pycache__" in rel.parts or fp.name == ".DS_Store" or fp.is_dir() or _is_link(fp):
            continue
        if rel.parts and rel.parts[0] == "runtime":
            continue
        if fp.suffix.lower() not in (".py", ".sh", ".cmd", ".command", ".md", ".yaml", ".yml", ".json", ".star", ".html", ".js"):
            continue
        if fp.stat().st_size > 2 * 1024 * 1024:
            continue
        rp = rel.as_posix()
        txt = fp.read_text("utf-8", errors="ignore")

        # Hardcoded secrets (all domains, excluding test fixtures in GewuForge/tests)
        if not (is_forge_self and rel.parts and rel.parts[0] == "tests"):
            for s_lbl, s_re in _SECRET_PATTERNS:
                if s_re.search(txt):
                    col.add(
                        severity="P0", category="kernel_bypass_and_ast", code="AUD_HARDCODED_SECRET",
                        target=domain_id, path=f"{domain_id}/{rp}",
                        title=f"业务域文件检出疑似硬编码敏感密钥/令牌（{s_lbl}）",
                        detail=f"文件 {domain_id}/{rp} 匹配敏感凭据特征 {s_lbl}，存在严重凭据泄露风险。",
                        remediation="立即轮换并撤销泄露凭据，从代码与文档中彻底移除明文密钥，改由宿主环境变量或 `.runtime/secrets/` 注入。",
                    )

        # Host absolute physical path leaks (skip GewuForge/tests & volume_git/tool_sdk stock regex lines)
        if not (is_forge_self and rel.parts and rel.parts[0] in ("tests", "workshop", "substrate")):
            if ws_str in txt or home_str in txt:
                col.add(
                    severity="P1", category="kernel_bypass_and_ast", code="AUD_HOST_PATH_LEAK",
                    target=domain_id, path=f"{domain_id}/{rp}",
                    title="业务域文件泄露当前宿主机物理路径",
                    detail=f"文件 {domain_id}/{rp} 包含宿主机工作区或用户主目录绝对路径。",
                    remediation="替换为相对路径或 `vol://<Domain>/<Scope>` 逻辑句柄，确保域包零宿主路径泄露。",
                )
            elif fp.suffix.lower() in (".md", ".yaml", ".yml", ".json", ".star") and _HOST_PATH_RE.search(txt):
                col.add(
                    severity="P1", category="kernel_bypass_and_ast", code="AUD_HOST_PATH_LEAK",
                    target=domain_id, path=f"{domain_id}/{rp}",
                    title="业务域配置/文档包含宿主机绝对物理路径",
                    detail=f"文件 {domain_id}/{rp} 检出宿主机物理路径片段，破坏可移植性与隐私边界。",
                    remediation="改用相对路径或逻辑卷 URI（`vol://`）。",
                )

        # Business-domain specific bypass checks (skip GewuForge internal & GewuAudit sanctioned read-only auditor)
        if not is_forge_self and domain_id != "GewuAudit":
            if fp.suffix.lower() in _SCRIPT_EXTS:
                if _SPACE_IMPORT_RE.search(txt):
                    col.add(
                        severity="P0", category="kernel_bypass_and_ast", code="AUD_SPACE_REVERSE_IMPORT",
                        target=domain_id, path=f"{domain_id}/{rp}",
                        title="业务域脚本非法反向导入 GewuSpace 模块",
                        detail=f"脚本 {domain_id}/{rp} 试图 import GewuSpace，破坏业务域独立封存与解耦边界。",
                        remediation="移除对 GewuSpace 的直接导入，所有空间能力须经统一网关 `./gewu.command` 或环境变量契约交互。",
                    )
                if _CONTROL_TAMPER_RE.search(txt):
                    # Canonical stock workbench.py performs read-only sessions.json actor inference only
                    is_verified_stock_wb = (
                        rp == "tools/workbench.py"
                        and bool(stock_wb_sha16)
                        and sha256_16(fp.read_bytes()) == stock_wb_sha16
                    )
                    if not is_verified_stock_wb:
                        col.add(
                            severity="P0", category="kernel_bypass_and_ast", code="AUD_SPACE_CONTROL_TAMPER_REF",
                            target=domain_id, path=f"{domain_id}/{rp}",
                            title="业务域脚本触碰空间身份或治理敏感路径",
                            detail=f"脚本 {domain_id}/{rp} 直接引用了 `.runtime/identity`、`policies/governance.yaml` 或 `packages/registry.json`，存在提权或绕过治理风险。",
                            remediation="删除对空间控制面与身份文件的直接访问，权限与治理变更仅允许通过网关控制面命令受控执行。",
                        )
                for m_ov in _OTHER_VOL_RE.finditer(txt):
                    other_d = m_ov.group(1)
                    if other_d.casefold() != domain_id.casefold():
                        col.add(
                            severity="P1", category="kernel_bypass_and_ast", code="AUD_CROSS_DOMAIN_VOLUME_BYPASS",
                            target=domain_id, path=f"{domain_id}/{rp}",
                            title="业务域脚本疑似跨卷直访他域数据卷",
                            detail=f"脚本 {domain_id}/{rp} 引用了他域数据卷 `volumes/{other_d}-data`，破坏星型拓扑与 ACL 边界。",
                            remediation=f"移除跨卷直访代码，在 DOMAIN.md 声明 `peer_domains` 并改用 `./gewu.command peer-call --to {other_d}` 受控单跳调用。",
                        )
                        break
            if rel.parts and rel.parts[0] in ("tools", "hooks", "templates") and _CDN_RE.search(txt):
                col.add(
                    severity="P2", category="kernel_bypass_and_ast", code="AUD_EXTERNAL_CDN_REF",
                    target=domain_id, path=f"{domain_id}/{rp}",
                    title="脚本或模板引用外部 CDN 资源",
                    detail=f"文件 {domain_id}/{rp} 含外部 CDN URL，违反离线单文件与 CSP 安全基线。",
                    remediation="将所需资源内联或改用纯原生实现，消除外部 CDN 依赖。",
                )


def _audit_domain_contract_and_volume(
    col: _AuditCollector,
    ws_root: Path,
    dom_dir: Path,
    domain_id: str,
    online_ids: Set[str],
    cm_mod: Optional[Any],
    env: Mapping[str, str],
) -> None:
    cfg, lint_rep = load_and_lint_domain(dom_dir, require_full_cartridge=True)
    if not lint_rep.ok:
        for err in lint_rep.errors[:8]:
            col.add(
                severity="P1", category="contract_and_gates", code="AUD_CONTRACT_LINT_ERROR",
                target=domain_id, path=f"{domain_id}/schema",
                title="业务域契约或 rules.star 校验失败",
                detail=str(err),
                remediation=f"修复 {domain_id}/DOMAIN.md 或 schema/*.yaml / rules.star 后经母机 `forge draft --from-online -> trial -> publish` 重发。",
            )
        return

    layout = cfg.get("layout") if isinstance(cfg.get("layout"), dict) else {}
    if layout.get("strict_root_clean") is False and domain_id != "GewuAudit":
        col.add(
            severity="P1", category="contract_and_gates", code="AUD_WEAKENED_ROOT_CLEAN",
            target=domain_id, path=f"{domain_id}/schema/layout.yaml",
            title="数据卷根目录净空围墙被弱化（strict_root_clean=false）",
            detail="关闭 strict_root_clean 允许在业务数据卷根下私建未知目录并脱离内核监控。",
            remediation=f"将 {domain_id}/schema/layout.yaml 的 `strict_root_clean` 恢复为 `true`。",
        )
    if cfg.get("strict_fields") is False:
        col.add(
            severity="P1", category="contract_and_gates", code="AUD_WEAKENED_STRICT_FIELDS",
            target=domain_id, path=f"{domain_id}/schema/meta.yaml",
            title="卡片字段白名单校验被弱化（strict_fields=false）",
            detail="关闭 strict_fields 允许写入未声明的任意 Frontmatter 字段，削弱数据契约与门禁约束。",
            remediation=f"将 {domain_id}/schema/meta.yaml 的 `strict_fields` 恢复为 `true` 并在 schema 中正式声明所需字段。",
        )

    for pid in (cfg.get("uses_packs") or []):
        if not (ws_root / "packs" / str(pid) / "PACK.yaml").is_file():
            col.add(
                severity="P1", category="contract_and_gates", code="AUD_MISSING_USED_PACK",
                target=domain_id, path=f"packs/{pid}",
                title=f"声明依赖的共享技能包 packs/{pid} 缺失",
                detail=f"{domain_id}/DOMAIN.md 的 uses_packs 引用了 '{pid}'，但工作区 packs/{pid}/PACK.yaml 不存在。",
                remediation=f"重新经 `./gewu.command pkg online` 安装含 `_bundled_packs/{pid}` 的发行包或补充共享技能包。",
            )

    hdr = _read_domain_header(dom_dir)
    for peer in (hdr.get("peer_domains") or []):
        ps = str(peer).strip()
        if ps.casefold() == domain_id.casefold():
            col.add(
                severity="P2", category="contract_and_gates", code="AUD_SELF_PEER_DOMAIN",
                target=domain_id, path=f"{domain_id}/DOMAIN.md",
                title="peer_domains 包含自环声明",
                detail=f"{domain_id} 在 peer_domains 中声明了自身。",
                remediation=f"从 {domain_id}/DOMAIN.md 的 `peer_domains` 移除自身标识。",
            )

    # Read-only live data volume integrity audit
    try:
        vbase = cm_mod.resolve_volumes_root(ws_root, env, domain_id) if (cm_mod is not None and hasattr(cm_mod, "resolve_volumes_root")) else (ws_root / "volumes").resolve()
    except Exception as exc:  # noqa: BLE001
        col.add(
            severity="P0", category="space_control_plane", code="AUD_VOLUMES_ROUTE_BROKEN",
            target=domain_id, path=".runtime/volumes-config.json",
            title="数据卷路由配置异常或损坏",
            detail=str(exc),
            remediation="执行 `./gewu.command volumes status` 排查并修复 `.runtime/volumes-config.json` 或 `GEWU_VOLUME_MAP`。",
        )
        return

    dvol = vbase / f"{domain_id}-data"
    if not dvol.exists():
        return
    if _is_link(dvol):
        col.add(
            severity="P0", category="contract_and_gates", code="AUD_VOLUME_SYMLINK",
            target=domain_id, path=f"vol://{domain_id}",
            title="业务数据卷目录为非法符号链接",
            detail=f"数据卷 {domain_id}-data 为符号链接，违反免软链存储隔离契约。",
            remediation="移除符号链接，改用 `./gewu.command volumes set <外部真实目录>` 规范配置外置数据卷。",
        )
        return

    scope_mode = str((cfg.get("storage") or {}).get("scope_mode") or layout.get("scope_mode") or "scoped_instance")
    if scope_mode == "singleton":
        scopes = [("default", dvol)] if any(p.name != ".git" and not p.name.startswith(".") for p in dvol.iterdir()) else []
    else:
        scopes = [(p.name, p) for p in sorted(dvol.iterdir()) if p.is_dir() and not p.name.startswith((".", "_"))]

    for sc_name, sc_dir in scopes:
        if _is_link(sc_dir):
            col.add(
                severity="P0", category="contract_and_gates", code="AUD_VOLUME_SYMLINK",
                target=domain_id, path=f"vol://{domain_id}/{sc_name}",
                title="数据卷作用域目录为非法符号链接",
                detail=f"作用域 vol://{domain_id}/{sc_name} 为符号链接。",
                remediation="清除符号链接并恢复真实作用域目录。",
            )
            continue
        # Check for symlinks inside scope
        vol_syms: List[str] = []
        for dp, dnames, fnames in os.walk(sc_dir, followlinks=False):
            dp_p = Path(dp)
            dnames[:] = [d for d in dnames if d != ".git"]
            for nm in [*dnames, *fnames]:
                cp = dp_p / nm
                if _is_link(cp):
                    vol_syms.append(cp.relative_to(sc_dir).as_posix())
        if vol_syms:
            col.add(
                severity="P0", category="contract_and_gates", code="AUD_VOLUME_SYMLINK",
                target=domain_id, path=f"vol://{domain_id}/{sc_name}/{vol_syms[0]}",
                title="数据卷内部存在非法符号链接",
                detail=f"作用域 vol://{domain_id}/{sc_name} 检出 {len(vol_syms)} 个符号链接（样例：{', '.join(vol_syms[:4])}）。",
                remediation="立即删除数据卷内符号链接，防止逃逸数据围墙。",
            )
        # Pure read-only IDStore strict_root_clean (enforced even if layout weakened strict_root_clean=false) + card integrity scan
        try:
            st = IDStore(cfg, sc_dir, sc_name, mount_mode="ro")
            if domain_id != "GewuAudit":
                allowed_roots = st.allowed_root_entries()
                und_custom: List[str] = []
                rogue_other: List[str] = []
                for p in sorted(sc_dir.iterdir(), key=lambda x: x.name):
                    if p.name.startswith(".") or p.name in allowed_roots:
                        continue
                    if p.is_dir() or (p.is_file() and p.suffix.lower() == ".md"):
                        und_custom.append(p.name)
                    else:
                        rogue_other.append(p.name)
                if rogue_other:
                    col.add(
                        severity="P1",
                        category="contract_and_gates",
                        code="AUD_VOLUME_ROOT_POLLUTION",
                        target=domain_id,
                        path=f"vol://{domain_id}/{sc_name}/{rogue_other[0]}",
                        title="数据卷根目录存在脱离微内核监控的杂项文件",
                        detail=f"作用域 vol://{domain_id}/{sc_name} 根下存在未在 schema/layout.yaml 声明的非文档杂项文件：{', '.join(rogue_other[:6])}（共 {len(rogue_other)} 项）。",
                        remediation="清理未声明的杂项文件或迁入受控分区。",
                    )
                if und_custom:
                    col.add(
                        severity="P2",
                        category="contract_and_gates",
                        code="AUD_VOLUME_ROOT_POLLUTION",
                        target=domain_id,
                        path=f"vol://{domain_id}/{sc_name}/{und_custom[0]}",
                        title="巡检提醒：存在不在 schema/layout.yaml 声明的自定义目录或文档",
                        detail=f"作用域 vol://{domain_id}/{sc_name} 根下存在用户自建或未声明于 layout.yaml 的目录/MD 文档：{', '.join(und_custom[:6])}（共 {len(und_custom)} 项，不阻断流转）。",
                        remediation="如需纳入微内核门禁追踪，可将其加入 schema/layout.yaml 或归档至受管分区；若仅为个人笔记目录可忽略本提醒。",
                    )
            st.scan_cards()
        except Exception as exc:  # noqa: BLE001
            err_s = str(exc)
            col.add(
                severity="P1",
                category="contract_and_gates",
                code="AUD_VOLUME_CARD_CORRUPT",
                target=domain_id,
                path=f"vol://{domain_id}/{sc_name}",
                title="数据卷存在绕过 put 手改导致的卡片损坏或格式异常",
                detail=f"只读扫描 vol://{domain_id}/{sc_name} 检出异常：{err_s}",
                remediation=f"使用 `./gewu.command {cfg.get('cli_alias', domain_id.lower())} put --scope {sc_name}` 修复受管卡片格式，严禁手改破坏微内核契约。",
            )


def _audit_packs_and_skills(col: _AuditCollector, ws_root: Path) -> None:
    ws_str = str(ws_root.resolve())
    home_str = str(Path.home().resolve())
    packs_root = ws_root / "packs"
    if packs_root.exists():
        if _is_link(packs_root):
            col.add(
                severity="P0", category="packs_and_skills", code="AUD_PACKS_SYMLINK",
                target="packs", path="packs",
                title="共享技能包根目录 packs/ 为符号链接",
                detail="packs/ 禁止为符号链接。",
                remediation="移除 packs/ 符号链接并恢复实体目录。",
            )
        elif packs_root.is_dir():
            for p_dir in sorted(packs_root.iterdir()):
                if not p_dir.is_dir() or p_dir.name.startswith((".", "_")):
                    continue
                pid = p_dir.name
                t_lbl = f"packs/{pid}"
                if _is_link(p_dir):
                    col.add(
                        severity="P0", category="packs_and_skills", code="AUD_PACK_SYMLINK",
                        target=t_lbl, path=t_lbl,
                        title=f"共享技能包 {t_lbl} 为符号链接",
                        detail="共享技能包目录禁止符号链接。",
                        remediation=f"移除符号链接并重新安装可信包 {pid}。",
                    )
                    continue
                if not (p_dir / "PACK.yaml").is_file() or not (p_dir / "SKILL.md").is_file():
                    col.add(
                        severity="P1", category="packs_and_skills", code="AUD_PACK_INCOMPLETE",
                        target=t_lbl, path=t_lbl,
                        title=f"共享技能包 {t_lbl} 缺少 PACK.yaml 或 SKILL.md",
                        detail="合规共享技能包必须同时提供 PACK.yaml 元数据与 SKILL.md 技能入口。",
                        remediation=f"通过 `./gewu.command forge promote-pack` 规范晋升或补齐 {t_lbl} 清单文件。",
                    )
                for fp in sorted(p_dir.rglob("*")):
                    rel = fp.relative_to(p_dir)
                    if "__pycache__" in rel.parts or fp.name == ".DS_Store":
                        continue
                    if _is_link(fp):
                        col.add(
                            severity="P0", category="packs_and_skills", code="AUD_PACK_SYMLINK",
                            target=t_lbl, path=f"{t_lbl}/{rel.as_posix()}",
                            title=f"共享技能包内部含非法符号链接",
                            detail=f"{t_lbl}/{rel.as_posix()} 为符号链接。",
                            remediation="移除包内符号链接。",
                        )
                        continue
                    if fp.is_file() and fp.suffix == ".py":
                        txt = fp.read_text("utf-8", errors="ignore")
                        if _CONTROL_TAMPER_RE.search(txt):
                            col.add(
                                severity="P0", category="packs_and_skills", code="AUD_PACK_CONTROL_TAMPER",
                                target=t_lbl, path=f"{t_lbl}/{rel.as_posix()}",
                                title="共享技能包脚本触碰空间身份或治理敏感文件",
                                detail=f"脚本 {t_lbl}/{rel.as_posix()} 引用了空间身份或治理敏感路径。",
                                remediation="共享包必须严格保持无状态只读算子定位，立即移除越权访问。",
                            )
                        if ws_str in txt or home_str in txt:
                            col.add(
                                severity="P1", category="packs_and_skills", code="AUD_HOST_PATH_LEAK",
                                target=t_lbl, path=f"{t_lbl}/{rel.as_posix()}",
                                title="共享技能包脚本泄露宿主机绝对路径",
                                detail=f"{t_lbl}/{rel.as_posix()} 包含当前宿主机绝对路径。",
                                remediation="替换为相对路径或参数传入路径。",
                            )
                        try:
                            tree = ast.parse(txt, filename=str(fp))
                        except SyntaxError as exc:
                            col.add(
                                severity="P0", category="packs_and_skills", code="AUD_PACK_SYNTAX_ERROR",
                                target=t_lbl, path=f"{t_lbl}/{rel.as_posix()}",
                                title="共享技能包脚本存在语法错误",
                                detail=str(exc),
                                remediation="修复脚本语法错误并经母机验证。",
                            )
                            continue
                        _PACK_FORBIDDEN_MODS = frozenset({"ctypes", "_ctypes", "cffi", "pickle", "_pickle", "marshal", "pty"})
                        for node in ast.walk(tree):
                            if isinstance(node, ast.Import):
                                for al in node.names:
                                    top = al.name.split(".", 1)[0]
                                    if top in _PACK_FORBIDDEN_MODS:
                                        col.add(
                                            severity="P0", category="packs_and_skills", code="AUD_PACK_FORBIDDEN_IMPORT",
                                            target=t_lbl, path=f"{t_lbl}/{rel.as_posix()}",
                                            title=f"共享技能包引入高危模块 {top}",
                                            detail=f"{t_lbl}/{rel.as_posix()} 导入了禁用高危模块 '{top}'。",
                                            remediation="移除危险模块导入，改用安全标准库实现。",
                                        )
                            elif isinstance(node, ast.ImportFrom):
                                top = str(node.module or "").split(".", 1)[0]
                                if top in _PACK_FORBIDDEN_MODS:
                                    col.add(
                                        severity="P0", category="packs_and_skills", code="AUD_PACK_FORBIDDEN_IMPORT",
                                        target=t_lbl, path=f"{t_lbl}/{rel.as_posix()}",
                                        title=f"共享技能包引入高危模块 {top}",
                                        detail=f"{t_lbl}/{rel.as_posix()} 通过 from-import 导入了禁用高危模块 '{top}'。",
                                        remediation="移除危险模块导入，改用安全标准库实现。",
                                    )
                            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec", "__import__"):
                                col.add(
                                    severity="P0", category="packs_and_skills", code="AUD_PACK_FORBIDDEN_CALL",
                                    target=t_lbl, path=f"{t_lbl}/{rel.as_posix()}",
                                    title=f"共享技能包调用高危动态执行函数 {node.func.id}()",
                                    detail=f"{t_lbl}/{rel.as_posix()} 检出 {node.func.id}() 调用。",
                                    remediation="移除动态代码执行调用。",
                                )

    disc = ws_root / ".agents/skills"
    if disc.is_dir() and not _is_link(disc):
        ws_res = ws_root.resolve()
        for ent in sorted(disc.iterdir()):
            if ent.name.startswith("."):
                continue
            if _is_link(ent):
                try:
                    resolved = ent.resolve()
                    if not resolved.exists():
                        col.add(
                            severity="P2", category="packs_and_skills", code="AUD_SKILL_BROKEN_LINK",
                            target=".agents/skills", path=f".agents/skills/{ent.name}",
                            title="技能发现目录存在失效悬空链接",
                            detail=f".agents/skills/{ent.name} 指向已不存在的目标。",
                            remediation="执行 `./gewu.command pkg init` 或 `init_*` 同步并清理悬空技能链接。",
                        )
                    elif resolved != ws_res and ws_res not in resolved.parents:
                        col.add(
                            severity="P0", category="packs_and_skills", code="AUD_SKILL_LINK_ESCAPE",
                            target=".agents/skills", path=f".agents/skills/{ent.name}",
                            title="检测到技能发现链接越出工作区边界（技能劫持风险）",
                            detail=f".agents/skills/{ent.name} 指向工作区外部目录，可能劫持 Agent 技能指令。",
                            remediation=f"立即移除越界链接 `.agents/skills/{ent.name}` 并重新执行 `./gewu.command pkg init`。",
                        )
                except OSError:
                    pass
            elif ent.is_dir():
                col.add(
                    severity="P1", category="packs_and_skills", code="AUD_SKILL_REAL_DIR_SHADOW",
                    target=".agents/skills", path=f".agents/skills/{ent.name}",
                    title="技能发现目录存在实体目录占位（疑似旁路覆盖技能）",
                    detail=f".agents/skills/{ent.name} 是非符号链接实体目录，可能覆盖受管业务域技能声明。",
                    remediation=f"移除实体占位目录并将技能纳入正规业务域或 `packs/` 后执行 `./gewu.command pkg init`。",
                )


def _audit_space_control_plane(
    col: _AuditCollector,
    ws_root: Path,
    cm_mod: Optional[Any],
    pkg_mod: Optional[Any],
) -> Dict[str, Any]:
    meta: Dict[str, Any] = {"space_id": "", "space_version": "", "require_sealed_releases": False, "acl_mode": "off", "identity_mode": "auto"}
    sp_dir = ws_root / "GewuSpace"
    if not sp_dir.is_dir() or _is_link(sp_dir):
        col.add(
            severity="P0", category="space_control_plane", code="AUD_SPACE_MISSING",
            target="GewuSpace", path="GewuSpace",
            title="工作区缺少合法的 GewuSpace 控制面目录",
            detail="GewuSpace/ 不存在或为符号链接。",
            remediation="执行 `./gewu.command space init` 或经 `./gewu.command forge upgrade-substrate --space` 恢复控制面。",
        )
        return meta

    # 1. Strict manifest & governance validation
    if cm_mod is not None:
        try:
            sp_hdr = cm_mod.read_space_manifest(ws_root)
            meta["space_id"] = str(sp_hdr.get("space_id") or "")
            meta["space_version"] = str(sp_hdr.get("space_version") or "")
        except Exception as exc:  # noqa: BLE001
            col.add(
                severity="P0", category="space_control_plane", code="AUD_SPACE_MANIFEST_INVALID",
                target="GewuSpace", path="GewuSpace/SPACE.md",
                title="GewuSpace/SPACE.md 损坏或违反空间契约",
                detail=str(exc),
                remediation="修复 `GewuSpace/SPACE.md` 扁平 YAML 头并执行 `./gewu.command space doctor` 复核。",
            )
        try:
            gov = cm_mod.read_space_governance(ws_root)
            meta["require_sealed_releases"] = bool(gov.get("require_sealed_releases", False))
            meta["acl_mode"] = str(gov.get("acl_mode") or "off")
            meta["identity_mode"] = str(gov.get("identity_mode") or "auto")
        except Exception as exc:  # noqa: BLE001
            col.add(
                severity="P0", category="space_control_plane", code="AUD_GOVERNANCE_INVALID",
                target="GewuSpace", path="GewuSpace/policies/governance.yaml",
                title="空间治理基线 governance.yaml 损坏或含非法值",
                detail=str(exc),
                remediation="修正 `GewuSpace/policies/governance.yaml` 枚举与布尔类型，并执行 `./gewu.command space doctor`。",
            )

    # 2. Space control-plane static lint via space_lifecycle.lint_space_pkg
    try:
        import space_lifecycle  # noqa: PLC0415
        sl_res = space_lifecycle.lint_space_pkg(
            ws_root,
            substrate_dir=_FORGE_ROOT / "substrate",
            ws_root=ws_root,
            live_workspace=True,
        )
        for err in sl_res.get("errors") or []:
            is_p0 = any(k in err for k in ("运行时独立性", "语法校验失败", "符号链接", "布尔开关对齐"))
            col.add(
                severity="P0" if is_p0 else "P1",
                category="space_control_plane",
                code="AUD_SPACE_LINT_ERROR",
                target="GewuSpace",
                path="GewuSpace",
                title="GewuSpace 控制面完整性或安全规范未通过",
                detail=str(err),
                remediation="通过 `./gewu.command forge draft --target GewuSpace` -> `trial` -> `publish` -> `upgrade-substrate --space` 修复并升级空间控制面。",
            )
    except Exception as exc:  # noqa: BLE001
        col.add(
            severity="P1", category="space_control_plane", code="AUD_SPACE_LINT_EXCEPTION",
            target="GewuSpace", path="GewuSpace",
            title="空间静态校验模块执行异常",
            detail=str(exc),
            remediation="检查 `GewuForge/workshop/space_lifecycle.py` 与 `GewuSpace/tools/` 完整性。",
        )

    # 3. Legacy root SPACE-BUNDLE-MANIFEST.json check
    if (ws_root / "SPACE-BUNDLE-MANIFEST.json").exists():
        col.add(
            severity="P2", category="space_control_plane", code="AUD_LEGACY_ROOT_MANIFEST",
            target="GewuSpace", path="SPACE-BUNDLE-MANIFEST.json",
            title="根目录残留旧版 SPACE-BUNDLE-MANIFEST.json",
            detail="自 GewuSpace v1.0.1 起，空间发行包清单已收口至 `GewuSpace/SPACE-BUNDLE-MANIFEST.json`。",
            remediation="将根目录 `SPACE-BUNDLE-MANIFEST.json` 迁入 `GewuSpace/SPACE-BUNDLE-MANIFEST.json` 并保持根目录净空。",
        )

    # 4. Root AGENTS.md anchor integrity
    ag_p = ws_root / "AGENTS.md"
    if ag_p.is_file() and not _is_link(ag_p) and pkg_mod is not None and hasattr(pkg_mod, "_validate_agents_anchors"):
        try:
            pkg_mod._validate_agents_anchors(ag_p.read_text("utf-8"))
        except Exception as exc:  # noqa: BLE001
            col.add(
                severity="P1", category="space_control_plane", code="AUD_AGENTS_ANCHOR_CORRUPT",
                target="GewuSpace", path="AGENTS.md",
                title="根 AGENTS.md 受管域入口锚点块损坏",
                detail=str(exc),
                remediation="修复根 `AGENTS.md` 中 `<!-- forge:<id>:entry -->` 配对锚点并执行 `./gewu.command pkg init`。",
            )

    # 5. Security posture advisories
    if meta["identity_mode"] == "auto":
        col.add(
            severity="P2", category="space_control_plane", code="AUD_POSTURE_IDENTITY_AUTO",
            target="GewuSpace", path="GewuSpace/policies/governance.yaml",
            title="身份守卫模式处于宽松档（identity_mode=auto）",
            detail="auto 模式下未签到 Agent 可直接执行写操作，建议生产环境收紧至 enforce。",
            remediation="执行 `./gewu.command space governance --identity-mode enforce --by User` 收紧执勤身份基线。",
        )
    if not meta["require_sealed_releases"]:
        col.add(
            severity="P2", category="space_control_plane", code="AUD_POSTURE_UNSEALED_ALLOWED",
            target="GewuSpace", path="GewuSpace/policies/governance.yaml",
            title="未开启强制签批发行包策略（require_sealed_releases=false）",
            detail="允许裸目录经 `--dev-unsealed` 上线，生产空间建议开启强制签批包基线。",
            remediation="执行 `./gewu.command space governance --require-sealed on --by User` 开启强制签批包策略。",
        )
    if meta["acl_mode"] != "off" and not (ws_root / ".runtime/identity/admin.json").is_file():
        col.add(
            severity="P1", category="space_control_plane", code="AUD_POSTURE_ACL_WITHOUT_ADMIN",
            target="GewuSpace", path=".runtime/identity/admin.json",
            title="已开启卷级 ACL 但尚未初始化零明文超管口令",
            detail=f"当前 acl_mode={meta['acl_mode']}，但缺少 .runtime/identity/admin.json，特权操作仅依赖 --by User 声明。",
            remediation="执行 `./gewu.command admin init --passphrase-stdin` 初始化 PBKDF2 零明文超管口令。",
        )
    return meta


def _render_audit_markdown(report: Mapping[str, Any]) -> str:
    counts = report["counts"]
    scorecards = report["domain_scorecards"]
    findings = report["findings"]
    lines: List[str] = [
        f"# 格物空间与业务域合规安全审计报告（{report['audit_id']}）",
        "",
        f"> [!IMPORTANT]",
        f"> **风险评级**：`{report['risk_level']}` · **综合合规评分**：`{report['score']}/100` · **审计结论**：`{'通过' if report['audit_passed'] else '存在 P0/P1 阻断项需整改'}`",
        "",
        "## 1. 审计总览",
        "",
        "| 维度 | 结果 |",
        "| :--- | :--- |",
        f"| 审计编号 | `{report['audit_id']}` |",
        f"| 审计时间（UTC） | `{report['audited_at']}` |",
        f"| 空间标识与版本 | `{report['space_id'] or '<unknown>'}` · `GewuSpace v{report['space_version'] or '1.0.1'}` |",
        f"| 审计目标与工程卷作用域 | `target={report['target']}` · `vol://GewuForge/{report['scope']}/90-system/reports/` |",
        f"| 发现问题统计 | `P0={counts['P0']}` · `P1={counts['P1']}` · `P2={counts['P2']}` · `INFO={counts['INFO']}`（共 `{counts['total']}` 项） |",
        "",
        "## 2. 受检主体合规计分板",
        "",
        "```mermaid",
        "flowchart LR",
        f"    SP[\"GewuSpace v{report['space_version'] or '1.0.1'} (Score {report['score']}/100)\"]",
    ]
    for idx, sc in enumerate(scorecards, 1):
        nid = f"T{idx}"
        lbl = f"{sc['target']} ({sc['status']}: P0={sc['P0']}, P1={sc['P1']}, P2={sc['P2']})"
        lines.append(f"    SP --> {nid}[\"{lbl}\"]")
    lines.extend([
        "```",
        "",
        "| 受检主体 | 状态 | P0（阻断） | P1（高危） | P2（建议） |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ])
    for sc in scorecards:
        lines.append(f"| `{sc['target']}` | `{sc['status']}` | {sc['P0']} | {sc['P1']} | {sc['P2']} |")

    lines.extend(["", "## 3. 详细问题清单与整改建议", ""])
    if not findings:
        lines.append("本次审计未发现旁路修改、固件篡改、契约破坏或安全漏洞，空间与全部业务域均符合格物安全治理基线。")
    else:
        sev_titles = (
            ("P0", "### 3.1 P0 · 阻断级（安全漏洞 / 固件篡改 / 监控旁路）"),
            ("P1", "### 3.2 P1 · 高危级（契约漂移 / 卷面污染 / 治理缺陷）"),
            ("P2", "### 3.3 P2 · 改良建议（版本同步 / 安全态势加固）"),
        )
        for sev, heading in sev_titles:
            grp = [f for f in findings if f["severity"] == sev]
            if not grp:
                continue
            lines.extend([heading, ""])
            for f in grp:
                lines.extend([
                    f"- **`{f['id']}` · `{f['code']}`**（主体：`{f['target']}` · 路径：`{f['path']}`）",
                    f"  - **问题描述**：{f['title']} — {f['detail']}",
                    f"  - **整改建议**：{f['remediation']}",
                ])
            lines.append("")

    if report.get("remediation_summary"):
        lines.extend(["## 4. 优先整改行动清单", ""])
        for i, rec in enumerate(report["remediation_summary"], 1):
            lines.append(f"{i}. {rec}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def run_space_audit(
    ws_root: Path,
    *,
    target: str = "all",
    scope: str = "",
    write_report: bool = True,
    actor: str = "ForgeAuditor",
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    ws = ws_root.resolve()
    eff_env = os.environ if env is None else env
    cm_mod = _load_mod("audit_space_common", ws / "GewuSpace/tools/_common.py")
    pkg_mod = _load_mod("audit_space_pkg", ws / "GewuSpace/tools/gewu_pkg")

    eff_target = str(target or "all").strip() or "all"
    eff_scope = str(scope or ("SpaceAudit" if eff_target.lower() == "all" else eff_target)).strip()
    if not _SCOPE_NAME_RE.fullmatch(eff_scope) or ".." in eff_scope:
        raise KernelError("E_INVALID_SCOPE", f"非法审计报告作用域名称：{eff_scope!r}")

    col = _AuditCollector(ws, cm_mod, eff_env)

    # Load mother-machine substrate kernel reference hashes
    sub_k_dir = _FORGE_ROOT / "substrate/kernel"
    sub_kernel_hashes = (
        {f"kernel/{p.name}": sha256_16(p.read_bytes()) for p in sorted(sub_k_dir.glob("*.py")) if p.is_file() and not _is_link(p)}
        if sub_k_dir.is_dir()
        else {}
    )

    # 1. Space control-plane audit
    sp_meta = _audit_space_control_plane(col, ws, cm_mod, pkg_mod)
    col.targets_seen.add("GewuSpace")

    # 2. Load registry.json
    reg_path = ws / "GewuSpace/packages/registry.json"
    reg_domains: Dict[str, Any] = {}
    if reg_path.is_file() and not _is_link(reg_path):
        try:
            reg_raw = json.loads(reg_path.read_text("utf-8"))
            if isinstance(reg_raw.get("domains"), dict):
                reg_domains = dict(reg_raw["domains"])
            else:
                col.add(
                    severity="P0", category="space_control_plane", code="AUD_REGISTRY_CORRUPT",
                    target="GewuSpace", path="GewuSpace/packages/registry.json",
                    title="空间包注册表结构非法",
                    detail="GewuSpace/packages/registry.json 缺少合法的 domains 映射。",
                    remediation="修复 `GewuSpace/packages/registry.json` 并执行 `./gewu.command space doctor`。",
                )
        except (OSError, json.JSONDecodeError) as exc:
            col.add(
                severity="P0", category="space_control_plane", code="AUD_REGISTRY_CORRUPT",
                target="GewuSpace", path="GewuSpace/packages/registry.json",
                title="空间包注册表 JSON 损坏",
                detail=str(exc),
                remediation="从 `.runtime/pkg-registry.json.bak` 核对恢复 `GewuSpace/packages/registry.json`。",
            )

    # Discover online domain directories
    online_dirs: Dict[str, Path] = {}
    for child in sorted(ws.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or child.name in SKIP_SCAN_DIRS:
            continue
        if _is_link(child):
            if (child / "DOMAIN.md").is_file() or (child / "runtime/kernel/cli.py").is_file():
                col.add(
                    severity="P0", category="firmware_integrity", code="AUD_DOMAIN_ROOT_SYMLINK",
                    target=child.name, path=child.name,
                    title="工作区在线域根目录为符号链接",
                    detail=f"域目录 {child.name} 为符号链接，违反空间围墙隔离原则。",
                    remediation=f"移除符号链接并经 `./gewu.command pkg online` 正规安装实体域包。",
                )
            continue
        if (child / "DOMAIN.md").is_file() or (child / "domain.yaml").is_file():
            online_dirs[child.name] = child

    # Check ghost active entries in registry
    for r_did, r_ent in sorted(reg_domains.items()):
        if isinstance(r_ent, dict) and r_ent.get("status") == "active" and r_did not in online_dirs:
            if eff_target.lower() == "all" or eff_target.casefold() == r_did.casefold():
                col.add(
                    severity="P1", category="firmware_integrity", code="AUD_REGISTRY_GHOST_DOMAIN",
                    target=r_did, path="GewuSpace/packages/registry.json",
                    title="注册表存在幽灵活跃域（磁盘目录缺失）",
                    detail=f"registry.json 将 {r_did} 标为 active，但工作区根下未找到对应域目录。",
                    remediation=f"核查是否被手工误删；如需下线请走 `./gewu.command pkg offline {r_did}` 或重新 `pkg online`。",
                )

    # Determine target domains to audit
    if eff_target.lower() == "all":
        audit_dom_names = sorted(online_dirs.keys())
    elif eff_target.casefold() == "gewuspace":
        audit_dom_names = []
    else:
        matched = [k for k in online_dirs if k.casefold() == eff_target.casefold() or str(_read_domain_header(online_dirs[k]).get("cli_alias") or "").casefold() == eff_target.casefold()]
        if not matched:
            raise KernelError("E_TARGET_DOMAIN_NOT_FOUND", f"未找到待审计的在线业务域 '{eff_target}'（可选：all | GewuSpace | {', '.join(sorted(online_dirs))}）")
        audit_dom_names = matched

    online_id_set = set(online_dirs.keys())
    for dom_name in audit_dom_names:
        dom_dir = online_dirs[dom_name]
        col.targets_seen.add(dom_name)
        reg_ent = reg_domains.get(dom_name) if isinstance(reg_domains.get(dom_name), dict) else None
        _audit_domain_firmware(col, dom_dir, dom_name, reg_ent, sub_kernel_hashes)
        _audit_domain_release_integrity(
            col, ws, dom_dir, dom_name, reg_ent,
            require_sealed=bool(sp_meta.get("require_sealed_releases", False)),
            is_disabled=False,
        )
        _audit_domain_bypass_and_ast(col, ws, dom_dir, dom_name)
        _audit_domain_contract_and_volume(col, ws, dom_dir, dom_name, online_id_set, cm_mod, eff_env)

    # Audit disabled/ offline domains
    dis_dir = ws / "GewuSpace/packages/disabled"
    if dis_dir.is_dir() and not _is_link(dis_dir):
        for dch in sorted(dis_dir.iterdir()):
            if not dch.is_dir() or dch.name.startswith("."):
                continue
            if eff_target.lower() != "all" and dch.name.casefold() != eff_target.casefold():
                continue
            if _is_link(dch):
                col.add(
                    severity="P0", category="release_integrity", code="AUD_DISABLED_SYMLINK",
                    target=dch.name, path=f"GewuSpace/packages/disabled/{dch.name}",
                    title="离线暂存域为符号链接",
                    detail=f"disabled/{dch.name} 为符号链接。",
                    remediation=f"移除符号链接并清理异常离线记录。",
                )
                continue
            r_ent = reg_domains.get(dch.name) if isinstance(reg_domains.get(dch.name), dict) else None
            _audit_domain_release_integrity(
                col, ws, dch, dch.name, r_ent,
                require_sealed=bool(sp_meta.get("require_sealed_releases", False)),
                is_disabled=True,
            )

    # 3. Packs & .agents/skills audit (when auditing all or GewuSpace)
    if eff_target.lower() in ("all", "gewuspace"):
        _audit_packs_and_skills(col, ws)

    # 4. Aggregate counts, scorecards & remediation summary
    counts = {"P0": 0, "P1": 0, "P2": 0, "INFO": 0, "total": len(col.findings)}
    for f in col.findings:
        sev = f["severity"]
        if sev in counts:
            counts[sev] += 1
    score = max(0, 100 - 25 * counts["P0"] - 10 * counts["P1"] - 3 * counts["P2"])
    risk_level = "critical" if counts["P0"] > 0 else ("high" if counts["P1"] > 0 else ("medium" if counts["P2"] > 0 else "clean"))
    audit_passed = (counts["P0"] == 0 and counts["P1"] == 0)

    scorecards: List[Dict[str, Any]] = []
    for tgt in sorted(col.targets_seen, key=lambda x: (0 if x == "GewuSpace" else 1, x)):
        t_finds = [f for f in col.findings if f["target"] == tgt]
        p0 = sum(1 for f in t_finds if f["severity"] == "P0")
        p1 = sum(1 for f in t_finds if f["severity"] == "P1")
        p2 = sum(1 for f in t_finds if f["severity"] == "P2")
        st_lbl = "FAIL" if (p0 > 0 or p1 > 0) else ("WARN" if p2 > 0 else "PASS")
        scorecards.append({"target": tgt, "status": st_lbl, "P0": p0, "P1": p1, "P2": p2})

    remediation_summary = list(dict.fromkeys(
        f"[{f['severity']}][{f['target']}] {f['remediation']}"
        for f in sorted(col.findings, key=lambda x: ({"P0": 0, "P1": 1, "P2": 2, "INFO": 3}.get(x["severity"], 9), x["id"]))
    ))[:15]

    now_iso = utc_now_iso()
    ts_slug = now_iso.replace(":", "").replace("-", "")
    digest8 = sha256_16(json.dumps(col.findings, ensure_ascii=False, sort_keys=True))[:8]
    audit_id = f"AUDIT-{ts_slug}-{digest8}"

    report: Dict[str, Any] = {
        "schema": "gewu.forge-audit-report/v1",
        "audit_id": audit_id,
        "audited_at": now_iso,
        "audited_by": actor,
        "space_id": sp_meta.get("space_id", ""),
        "space_version": sp_meta.get("space_version", "1.0.1"),
        "target": eff_target,
        "scope": eff_scope,
        "audit_passed": audit_passed,
        "risk_level": risk_level,
        "score": score,
        "counts": counts,
        "audited_domains": audit_dom_names,
        "domain_scorecards": scorecards,
        "remediation_summary": remediation_summary,
        "findings": col.findings,
    }

    report_md_uri = ""
    report_json_uri = ""
    if write_report:
        if cm_mod is not None and hasattr(cm_mod, "resolve_effective_mount_mode"):
            if cm_mod.resolve_effective_mount_mode(ws, eff_env) == "ro":
                raise KernelError("E_READONLY_MOUNT", "当前工作区处于只读挂载模式（ro），无法将审计报告写入 GewuForge 数据卷（只读巡检请传入 --no-report）", halt=True)
        forge_vbase = cm_mod.resolve_volumes_root(ws, eff_env, "GewuForge") if (cm_mod is not None and hasattr(cm_mod, "resolve_volumes_root")) else (ws / "volumes").resolve()
        forge_vol = forge_vbase / "GewuForge-data"
        scope_dir = assert_within_fence(forge_vol, forge_vol / eff_scope)
        rep_dir = assert_within_fence(scope_dir, scope_dir / "90-system/reports")
        rep_dir.mkdir(parents=True, exist_ok=True)
        # Ensure scope.json exists cleanly so Forge volume layout stays coherent
        sc_meta_p = scope_dir / "90-system/scope.json"
        if not sc_meta_p.is_file():
            atomic_write_text(
                sc_meta_p,
                json.dumps({"scope": eff_scope, "domain_id": "GewuForge", "created_by": actor, "created_at": now_iso}, ensure_ascii=False, indent=2) + "\n",
            )
        md_text = _render_audit_markdown(report)
        if cm_mod is not None and hasattr(cm_mod, "redact_host_paths"):
            report = cm_mod.redact_host_paths(report, ws_root=ws, env=eff_env)
            md_text = str(cm_mod.redact_host_paths(md_text, ws_root=ws, env=eff_env))
        md_name = f"{audit_id}.md"
        js_name = f"{audit_id}.json"
        atomic_write_text(rep_dir / md_name, md_text)
        atomic_write_text(rep_dir / js_name, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        atomic_write_text(rep_dir / "latest-audit.md", md_text)
        atomic_write_text(rep_dir / "latest-audit.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        report_md_uri = f"vol://GewuForge/{eff_scope}/90-system/reports/{md_name}"
        report_json_uri = f"vol://GewuForge/{eff_scope}/90-system/reports/{js_name}"
    elif cm_mod is not None and hasattr(cm_mod, "redact_host_paths"):
        report = cm_mod.redact_host_paths(report, ws_root=ws, env=eff_env)

    orbit_next: List[str] = []
    if not audit_passed:
        failing_targets = [sc["target"] for sc in scorecards if sc["status"] == "FAIL"]
        if "GewuSpace" in failing_targets:
            orbit_next.append("./gewu.command forge optimize --target GewuSpace")
        if "GewuForge" in failing_targets:
            orbit_next.append("./gewu.command forge certify --self --self-scenario release")
        for ft in failing_targets:
            if ft not in ("GewuSpace", "GewuForge") and not ft.startswith(("packs/", ".")):
                orbit_next.append(f"./gewu.command forge draft --target {ft} --from-online")
        if not orbit_next:
            orbit_next.append("./gewu.command space doctor")
    else:
        orbit_next.append("./gewu.command space doctor")

    out_payload: Dict[str, Any] = {
        "ok": True,
        "guard": "QA_GATE" if audit_passed else "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": eff_scope,
        "action": "audit",
        "data": {
            **report,
            **({"report_md": report_md_uri, "report_json": report_json_uri, "latest_md": f"vol://GewuForge/{eff_scope}/90-system/reports/latest-audit.md"} if write_report else {"report_persisted": False}),
        },
        "capsule": {
            "tag": "[QA_GATE]" if audit_passed else "[AUDIT_ALERT]",
            "summary": (
                f"空间与业务域合规审计完成（目标={eff_target}，评分={score}/100，风险={risk_level}，"
                f"P0={counts['P0']} / P1={counts['P1']} / P2={counts['P2']}）"
                + (f"，报告已落盘至 {report_md_uri}" if write_report else "（--no-report 未落盘）")
            ),
            "orbit_next": orbit_next[:4],
        },
    }
    return out_payload


def _parse_audit_argv(argv: Sequence[str]) -> Dict[str, Any]:
    opts: Dict[str, Any] = {"target": "all", "scope": "", "no_report": False, "strict": False, "actor": "", "help": False}
    bool_map = {"--no-report": "no_report", "--strict": "strict", "-h": "help", "--help": "help"}
    val_map = {"--target": "target", "--scope": "scope", "--actor": "actor", "--trace": "trace", "--mount-mode": "mount_mode"}
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if tok == "--":
            break
        k, inline_v, has_eq = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, "", False)
        if k in bool_map:
            if not has_eq:
                opts[bool_map[k]] = True
            else:
                lv = inline_v.strip().lower()
                if lv in ("true", "1", "yes", "on"):
                    opts[bool_map[k]] = True
                elif lv in ("false", "0", "no", "off"):
                    opts[bool_map[k]] = False
                else:
                    raise KernelError("E_INVALID_BOOL_FLAG", f"布尔参数 '{k}' 取值非法：{inline_v!r}")
            i += 1
            continue
        if k in val_map:
            if has_eq:
                opts[val_map[k]] = inline_v
                i += 1
            elif i + 1 < len(argv):
                opts[val_map[k]] = str(argv[i + 1])
                i += 2
            else:
                raise KernelError("E_MISSING_FLAG_VALUE", f"参数 '{k}' 缺少取值")
            continue
        raise KernelError("E_UNKNOWN_FLAG", f"forge audit 不支持参数 '{tok}'", recovery=["forge", "audit", "--help"])
    return opts


def main(argv: Optional[List[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    ws_root = Path(os.environ.get("GEWU_WORKSPACE_ROOT") or _FORGE_ROOT.parent).resolve()
    cm_mod = _load_mod("audit_main_common", ws_root / "GewuSpace/tools/_common.py")
    try:
        opts = _parse_audit_argv(raw_argv)
        if opts.get("help"):
            pl = {
                "ok": True,
                "domain": "GewuForge",
                "command": "audit",
                "usage": "./gewu.command forge audit [--target <Domain|GewuSpace|all>] [--scope <Scope>] [--no-report] [--strict]",
                "allowed_flags": ["--target", "--scope", "--no-report", "--strict", "--actor", "-h", "--help"],
            }
            sys.stdout.write(json.dumps(pl, ensure_ascii=False, indent=2) + "\n")
            return 0
        actor = str(opts.get("actor") or os.environ.get("GEWU_ACTOR") or "ForgeAuditor").strip()
        pl = run_space_audit(
            ws_root,
            target=str(opts.get("target") or "all"),
            scope=str(opts.get("scope") or ""),
            write_report=not bool(opts.get("no_report")),
            actor=actor,
            env=os.environ,
        )
        strict_fail = bool(opts.get("strict")) and not bool((pl.get("data") or {}).get("audit_passed"))
        if strict_fail:
            pl["ok"] = False
            pl["error_code"] = "E_AUDIT_STRICT_FAILED"
        sys.stdout.write(json.dumps(pl, ensure_ascii=False, indent=2) + "\n")
        return 2 if strict_fail else 0
    except KernelError as exc:
        err_pl: Dict[str, Any] = {
            "ok": False,
            "status": "GUARD: HALTED" if exc.halt else "GUARD: PARAM_FIX",
            "error_code": exc.code,
            "message": exc.message,
            **({"recovery_argv": exc.recovery} if exc.recovery else {}),
        }
        if cm_mod is not None and hasattr(cm_mod, "redact_host_paths"):
            err_pl = cm_mod.redact_host_paths(err_pl, ws_root=ws_root, env=os.environ)
        sys.stdout.write(json.dumps(err_pl, ensure_ascii=False, indent=2) + "\n")
        return 2
    except Exception as exc:  # noqa: BLE001
        err_pl = {"ok": False, "status": "GUARD: HALTED", "error_code": "E_AUDIT_ERROR", "message": str(exc)}
        if cm_mod is not None and hasattr(cm_mod, "redact_host_paths"):
            err_pl = cm_mod.redact_host_paths(err_pl, ws_root=ws_root, env=os.environ)
        sys.stdout.write(json.dumps(err_pl, ensure_ascii=False, indent=2) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
