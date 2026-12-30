"""GewuForge lifecycle management for GewuSpace (draft / trial / optimize / publish / upgrade-substrate --space).

GewuSpace runs 100% independently at runtime (zero dependency on GewuForge or business domains),
while its engineering evolution is governed by GewuForge inside vol://GewuForge/GewuSpace/.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import py_compile
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from kernel.codec import sha256_16
from kernel.gates import GateEngine
from kernel.store import IDStore, KernelError, assert_within_fence, atomic_write_text, utc_now_iso


@contextmanager
def _safe_temp_dir(prefix: str = "gw-", dir: Optional[str] = None) -> Iterator[str]:
    """Windows sandbox ACL-safe temporary directory: cleanup errors never abort callers."""
    tdir = tempfile.mkdtemp(prefix=prefix, dir=dir)
    try:
        yield tdir
    finally:
        try:
            shutil.rmtree(tdir)
        except OSError:
            try:
                if not os.path.islink(tdir):
                    os.chmod(tdir, 0o700)
            except OSError:
                pass
            try:
                for r_dir, dnames, fnames in os.walk(tdir, followlinks=False):
                    for dn in dnames:
                        dp = os.path.join(r_dir, dn)
                        if not os.path.islink(dp):
                            try:
                                os.chmod(dp, 0o700)
                            except OSError:
                                pass
                    for fn in fnames:
                        fp = os.path.join(r_dir, fn)
                        if not os.path.islink(fp):
                            try:
                                os.chmod(fp, 0o600)
                            except OSError:
                                pass
            except OSError:
                pass
            try:
                shutil.rmtree(tdir, ignore_errors=True)
            except OSError:
                pass

SPACE_TARGET_ID = "GewuSpace"
_SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9]+)*$")
_HOST_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|Volumes|mnt)/[^\s\"'<>|()\[\]{}]+"
    r"|(?:[A-Za-z]:\\(?:Users|Windows|Program Files|Temp|tmp|opt|var)\\|(?<!\\)\\\\[A-Za-z0-9][A-Za-z0-9._-]{1,62}\\(?!\\)[A-Za-z0-9._$-]+\\)[^\s\"'<>|()\[\]{}]+"
)
_FORBIDDEN_SPACE_IMPORT_RE = re.compile(
    r"^\s*(?:from\s+(?:GewuForge|GewuTicket|GewuProduct|GewuResearch|kernel)\b|import\s+(?:GewuForge|GewuTicket|GewuProduct|GewuResearch|kernel)\b)",
    re.M,
)

_SPACE_ROOT_FILES = ("gewu", "gewu.command", "gewu.cmd", ".gitattributes", ".gitignore")
_SPACE_UPGRADE_ROOT_FILES = ("gewu", "gewu.command", "gewu.cmd", ".gitattributes")
_SPACE_REQUIRED_FILES = (
    "gewu",
    "gewu.command",
    "gewu.cmd",
    "GewuSpace/SPACE.md",
    "GewuSpace/README.md",
    "GewuSpace/release-note.md",
    "GewuSpace/policies/governance.yaml",
    "GewuSpace/catalog/sources.yaml",
    "GewuSpace/tools/_common.py",
    "GewuSpace/tools/_init_core.py",
    "GewuSpace/tools/agent_identity.py",
    "GewuSpace/tools/gewu_space.py",
    "GewuSpace/tools/gewu_pkg",
    "GewuSpace/tools/set_volumes",
    "GewuSpace/tools/workspace_tools.py",
    "GewuSpace/tools/domain_introspect.py",
    "GewuSpace/tools/init_mac.sh",
    "GewuSpace/tools/init_linux.sh",
    "GewuSpace/tools/init_win.cmd",
    "GewuSpace/references/space-01-architecture-and-governance-boundary.md",
)
_POSIX_EXEC_RELS = frozenset({
    "gewu",
    "gewu.command",
    "GewuSpace/tools/gewu_space.py",
    "GewuSpace/tools/gewu_space.command",
    "GewuSpace/tools/gewu_pkg",
    "GewuSpace/tools/gewu_pkg.command",
    "GewuSpace/tools/set_volumes",
    "GewuSpace/tools/set_volumes.command",
    "GewuSpace/tools/init_mac.sh",
    "GewuSpace/tools/init_linux.sh",
})
_PY_CHECK_RELS = (
    "gewu",
    "GewuSpace/tools/_common.py",
    "GewuSpace/tools/_dispatch_spec.py",
    "GewuSpace/tools/_init_core.py",
    "GewuSpace/tools/agent_identity.py",
    "GewuSpace/tools/gewu_space.py",
    "GewuSpace/tools/gewu_pkg",
    "GewuSpace/tools/set_volumes",
    "GewuSpace/tools/workspace_tools.py",
    "GewuSpace/tools/domain_introspect.py",
    "GewuSpace/services/service_manager.py",
)


def _is_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        if os.name == "nt":
            return bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False
    return False


_SH_SYNTAX_OK_KEYS: Set[str] = set()
_SH_SYNTAX_CACHE_LOADED = False


def _sp_pycache_args(ws_root: Optional[Path]) -> List[str]:
    if ws_root is None:
        return ["-B"]
    cache = ws_root / ".runtime" / "pycache"
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ["-B"]
    return ["-X", f"pycache_prefix={cache}"]


def _sh_syntax_cache_file(ws_root: Optional[Path]) -> Path:
    base = ws_root if ws_root is not None else Path(__file__).resolve().parents[2]
    return base / ".runtime" / "pycache" / "sh-syntax-v1.json"


def _load_sh_syntax_cache(ws_root: Optional[Path]) -> None:
    global _SH_SYNTAX_CACHE_LOADED
    if _SH_SYNTAX_CACHE_LOADED:
        return
    _SH_SYNTAX_CACHE_LOADED = True
    cf = _sh_syntax_cache_file(ws_root)
    if not cf.is_file() or _is_link(cf):
        return
    try:
        obj = json.loads(cf.read_text("utf-8"))
        if isinstance(obj, dict) and obj.get("schema") == "gewu.sh-syntax-cache/v1":
            for k in (obj.get("ok_keys") or []):
                if isinstance(k, str) and ":" in k:
                    _SH_SYNTAX_OK_KEYS.add(k)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass


def _record_sh_syntax_ok(ws_root: Optional[Path], key: str) -> None:
    _SH_SYNTAX_OK_KEYS.add(key)
    if str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() not in ("", "rw"):
        return
    cf = _sh_syntax_cache_file(ws_root)
    if not cf.parent.is_dir() or _is_link(cf.parent):
        return
    try:
        tmp_f = cf.parent / f".{cf.name}.{os.getpid()}.tmp"
        tmp_f.write_text(
            json.dumps({"schema": "gewu.sh-syntax-cache/v1", "ok_keys": sorted(_SH_SYNTAX_OK_KEYS)[-256:]}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_f, cf)
    except OSError:
        pass


def _read_space_version(space_md: Path, fallback: str = "1.0.1") -> str:
    if not space_md.is_file() or _is_link(space_md):
        return fallback
    txt = space_md.read_text("utf-8", errors="ignore")[:2048]
    m = re.search(r'^\s*space_version\s*:\s*["\']?([0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9]+)*)["\']?\s*$', txt, re.M)
    return m.group(1).strip() if m else fallback


def _patch_space_md_version(space_md_text: str, new_version: str) -> str:
    norm = space_md_text.replace("\r\n", "\n")
    if not norm.startswith("---\n") or "\n---\n" not in norm[4:]:
        raise KernelError("E_SPACE_MANIFEST_CORRUPT", "目标空间 SPACE.md 缺少合法 YAML 头")
    end_idx = norm.find("\n---\n", 4)
    head = norm[4:end_idx]
    rest = norm[end_idx:]
    if re.search(r"^\s*space_version\s*:", head, re.M):
        new_head = re.sub(r'^(\s*space_version\s*:\s*).*$', rf'\1"{new_version}"', head, count=1, flags=re.M)
    elif re.search(r"^\s*schema_version\s*:", head, re.M):
        new_head = re.sub(r'^(\s*schema_version\s*:.*)$', rf'\1\nspace_version: "{new_version}"', head, count=1, flags=re.M)
    else:
        new_head = f'space_version: "{new_version}"\n' + head
    return "---\n" + new_head + rest


def _collect_pkg_file_hashes(pkg_dir: Path, *, live_workspace: bool = False) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not live_workspace:
        for fp in sorted(pkg_dir.rglob("*")):
            rel = fp.relative_to(pkg_dir)
            if "__pycache__" in rel.parts or fp.name == ".DS_Store" or fp.name.endswith((".pyc", ".pyo")):
                continue
            if _is_link(fp):
                raise KernelError("E_SYMLINK_REFUSED", f"GewuSpace 候选包内禁止包含符号链接 '{rel.as_posix()}'", halt=True)
            if fp.is_file():
                out[rel.as_posix()] = sha256_16(fp.read_bytes())
        return out

    for rf in _SPACE_ROOT_FILES:
        fp = pkg_dir / rf
        if _is_link(fp):
            raise KernelError("E_SYMLINK_REFUSED", f"GewuSpace 控制面根入口禁止符号链接 '{rf}'", halt=True)
        if fp.is_file():
            out[rf] = sha256_16(fp.read_bytes())

    sp_dir = pkg_dir / "GewuSpace"
    if _is_link(sp_dir):
        raise KernelError("E_SYMLINK_REFUSED", "GewuSpace 目录禁止符号链接", halt=True)
    if sp_dir.is_dir():
        for fp in sorted(sp_dir.rglob("*")):
            rel = fp.relative_to(pkg_dir)
            if "__pycache__" in rel.parts or fp.name == ".DS_Store" or fp.name.endswith((".pyc", ".pyo")):
                continue
            # Disabled domains live under GewuSpace/packages/disabled and are audited per-domain
            if len(rel.parts) >= 3 and rel.parts[0] == "GewuSpace" and rel.parts[1] == "packages" and rel.parts[2] == "disabled":
                continue
            if _is_link(fp):
                raise KernelError("E_SYMLINK_REFUSED", f"GewuSpace 控制面目录禁止包含符号链接 '{rel.as_posix()}'", halt=True)
            if fp.is_file():
                if len(rel.parts) >= 3 and rel.parts[1] == "packages" and rel.parts[2] == "archive" and fp.suffix.lower() == ".zip":
                    continue
                out[rel.as_posix()] = sha256_16(fp.read_bytes())
    return out


def _stage_space_pkg(
    src_ws: Path,
    dst_pkg: Path,
    *,
    space_version: str = "",
    space_name: str = "",
) -> Dict[str, Any]:
    src_sp = src_ws / "GewuSpace"
    if not src_sp.is_dir() or _is_link(src_sp):
        raise KernelError("E_SPACE_MISSING", "当前工作区缺少合法的 GewuSpace/ 控制面目录")
    dst_pkg.mkdir(parents=True, exist_ok=True)
    for sub in ("GewuSpace/policies", "GewuSpace/catalog", "GewuSpace/packages/archive", "GewuSpace/packages/disabled", "GewuSpace/tools", "GewuSpace/services", "GewuSpace/references"):
        (dst_pkg / sub).mkdir(parents=True, exist_ok=True)

    for rf in _SPACE_ROOT_FILES:
        sf = src_ws / rf
        if sf.is_file() and not _is_link(sf):
            shutil.copy2(sf, dst_pkg / rf)
            if rf in _POSIX_EXEC_RELS:
                os.chmod(dst_pkg / rf, 0o755)

    for sfile in ("SPACE.md", "README.md", "release-note.md", "policies/governance.yaml", "catalog/sources.yaml"):
        sf = src_sp / sfile
        if sf.is_file() and not _is_link(sf):
            df = dst_pkg / "GewuSpace" / sfile
            df.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sf, df)

    for sub_tree in ("tools", "services", "references"):
        s_dir = src_sp / sub_tree
        if s_dir.is_dir() and not _is_link(s_dir):
            for fp in sorted(s_dir.rglob("*")):
                rel = fp.relative_to(s_dir)
                if "__pycache__" in rel.parts or fp.name == ".DS_Store" or fp.name.endswith((".pyc", ".pyo")):
                    continue
                if any(pt.startswith(".") for pt in rel.parts[:-1]):
                    continue
                if fp.name.startswith(".") and fp.name != ".gitattributes":
                    continue
                if _is_link(fp):
                    raise KernelError("E_SYMLINK_REFUSED", f"GewuSpace/{sub_tree}/{rel.as_posix()} 禁止符号链接", halt=True)
                if fp.is_file():
                    df = dst_pkg / "GewuSpace" / sub_tree / rel
                    df.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(fp, df)
                    rel_full = f"GewuSpace/{sub_tree}/{rel.as_posix()}"
                    if rel_full in _POSIX_EXEC_RELS:
                        os.chmod(df, 0o755)

    cur_ver = _read_space_version(dst_pkg / "GewuSpace/SPACE.md", fallback="1.0.1")
    eff_ver = space_version.strip() if space_version.strip() else cur_ver
    if not _SEMVER_RE.fullmatch(eff_ver):
        raise KernelError("E_INVALID_SPACE_VERSION", f"非法空间版本号 {eff_ver!r}（须符合 X.Y.Z 语义化版本）")

    sp_md_dst = dst_pkg / "GewuSpace/SPACE.md"
    if space_name.strip():
        sn = space_name.strip()
        if any(ch in sn for ch in ("\r", "\n", "\x00")) or "---" in sn or len(sn) > 80:
            raise KernelError("E_INVALID_SPACE_NAME", f"非法空间名称 {sn!r}")
        raw_slug = re.sub(r"[^a-z0-9]+", "", sn.lower())[:8]
        slug = "space" if not raw_slug else (f"s{raw_slug}" if len(raw_slug) == 1 else raw_slug)
        fp16 = sha256_16(f"{sn}:{eff_ver}:{utc_now_iso()}:{secrets.token_hex(4)}")
        sid = f"sp-{slug}-{fp16[:8]}"
        sname_json = json.dumps(sn, ensure_ascii=False)
        atomic_write_text(
            sp_md_dst,
            "---\n"
            'schema_version: "gewu.space/v1"\n'
            f'space_version: "{eff_ver}"\n'
            f'space_id: "{sid}"\n'
            f"space_name: {sname_json}\n"
            f'space_fingerprint: "{fp16}"\n'
            'default_mount_mode: "rw"\n'
            "---\n\n"
            f"# {sn} · 格物统一工作空间\n\n"
            "本空间采用单一同构 `GewuSpace` 骨架（不区分域空间与数据空间），由 `GewuSpace/` 统一收口空间身份总纲、治理策略（`policies/governance.yaml`）、业务域程序包台账（`packages/`）、数据卷与数据源目录（`catalog/`）、架构规范（`references/`）及空间级运维工具（`tools/`）。\n",
        )
    elif eff_ver != cur_ver and sp_md_dst.is_file():
        atomic_write_text(sp_md_dst, _patch_space_md_version(sp_md_dst.read_text("utf-8"), eff_ver))

    if eff_ver != cur_ver:
        cm_dst = dst_pkg / "GewuSpace/tools/_common.py"
        if cm_dst.is_file():
            cm_txt = cm_dst.read_text("utf-8")
            cm_txt2 = re.sub(r'^SPACE_VERSION\s*=\s*["\'][^"\']+["\']', f'SPACE_VERSION = "{eff_ver}"', cm_txt, count=1, flags=re.M)
            atomic_write_text(cm_dst, cm_txt2)

    sid_match = re.search(r'^\s*space_id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', sp_md_dst.read_text("utf-8"), re.M) if sp_md_dst.is_file() else None
    sid_val = sid_match.group(1) if sid_match else "sp-space-00000000"
    atomic_write_text(
        dst_pkg / "GewuSpace/packages/registry.json",
        json.dumps({"schema": "gewu.pkg-registry/v2", "domains": {}}, ensure_ascii=False, indent=2) + "\n",
    )
    atomic_write_text(
        dst_pkg / "GewuSpace/catalog/volumes-registry.json",
        json.dumps({"schema": "gewu.volumes-registry/v1", "space_id": sid_val, "volumes": []}, ensure_ascii=False, indent=2) + "\n",
    )
    return {"space_version": eff_ver, "space_id": sid_val}


def lint_space_pkg(
    space_pkg: Path,
    *,
    substrate_dir: Optional[Path] = None,
    ws_root: Optional[Path] = None,
    live_workspace: bool = False,
) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []
    for req in _SPACE_REQUIRED_FILES:
        rp = space_pkg / req
        if not rp.is_file() or _is_link(rp):
            errors.append(f"缺少必需空间控制面文件：{req}")

    try:
        file_hashes = _collect_pkg_file_hashes(space_pkg, live_workspace=live_workspace)
    except KernelError as exc:
        errors.append(exc.message)
        file_hashes = {}

    with _safe_temp_dir(prefix="gw-pyc-") as _pyc_td:
        std_ops_rels = tuple(sorted(p.relative_to(space_pkg).as_posix() for p in (space_pkg / "GewuSpace/tools/std-ops").glob("*.py"))) if (space_pkg / "GewuSpace/tools/std-ops").is_dir() else ()
        for py_rel in (*_PY_CHECK_RELS, *std_ops_rels):
            pf = space_pkg / py_rel
            if pf.is_file() and not _is_link(pf):
                try:
                    py_compile.compile(str(pf), cfile=str(Path(_pyc_td) / "chk.pyc"), doraise=True)
                except py_compile.PyCompileError as exc:
                    errors.append(f"Python 语法校验失败 ({py_rel})：{exc.msg}")
                txt = pf.read_text("utf-8", errors="ignore")
                if _FORBIDDEN_SPACE_IMPORT_RE.search(txt):
                    errors.append(f"运行时独立性违规 ({py_rel})：GewuSpace 禁止反向依赖 GewuForge/业务域或 runtime/kernel")

    if os.name != "nt":
        _load_sh_syntax_cache(ws_root)
        for sh_rel in ("gewu.command", "GewuSpace/tools/init_mac.sh", "GewuSpace/tools/init_linux.sh", "GewuSpace/tools/gewu_space.command", "GewuSpace/tools/gewu_pkg.command", "GewuSpace/tools/set_volumes.command"):
            sf = space_pkg / sh_rel
            if sf.is_file():
                sh_key = f"{sh_rel}:{file_hashes.get(sh_rel) or sha256_16(sf.read_bytes())}"
                if sh_key in _SH_SYNTAX_OK_KEYS:
                    continue
                p_sh = subprocess.run(["sh", "-n", str(sf)], capture_output=True, text=True, timeout=15, check=False)
                if p_sh.returncode != 0:
                    errors.append(f"Shell 语法校验失败 ({sh_rel})：{(p_sh.stderr or p_sh.stdout).strip()}")
                else:
                    _record_sh_syntax_ok(ws_root, sh_key)

    for cmd_rel in ("gewu.cmd", "GewuSpace/tools/gewu_space.cmd", "GewuSpace/tools/gewu_pkg.cmd", "GewuSpace/tools/set_volumes.cmd", "GewuSpace/tools/init_win.cmd"):
        cf = space_pkg / cmd_rel
        if cf.is_file():
            raw = cf.read_bytes()
            crlf_c = raw.count(b"\r\n")
            if crlf_c == 0 or (raw.count(b"\n") - crlf_c) != 0:
                errors.append(f"Windows 脚本换行契约违规 ({cmd_rel})：必须为纯 CRLF")
            txt_c = raw.decode("utf-8", errors="ignore")
            if "%%%2B" in txt_c:
                errors.append(f"Windows 脚本语法缺陷 ({cmd_rel})：禁止使用歧义转义 %%%2B")
            if "  exit /b %ERRORLEVEL%" in txt_c:
                errors.append(f"Windows 脚本语法缺陷 ({cmd_rel})：复合块内禁止使用延迟展开失效的 exit /b %ERRORLEVEL%")

    std_lf_rels = tuple(sorted(p.relative_to(space_pkg).as_posix() for p in (space_pkg / "GewuSpace/tools/std-ops").glob("*.py"))) if (space_pkg / "GewuSpace/tools/std-ops").is_dir() else ()
    for lf_rel in (*_POSIX_EXEC_RELS, "GewuSpace/tools/_common.py", "GewuSpace/tools/_dispatch_spec.py", "GewuSpace/tools/_init_core.py", "GewuSpace/tools/agent_identity.py", "GewuSpace/tools/gewu_mcp.py", "GewuSpace/tools/gewu_web.py", "GewuSpace/tools/workspace_tools.py", "GewuSpace/tools/domain_introspect.py", *std_lf_rels):
        lf = space_pkg / lf_rel
        if lf.is_file() and b"\r\n" in lf.read_bytes():
            errors.append(f"POSIX/Python 脚本换行契约违规 ({lf_rel})：包含 CRLF")

    if os.name != "nt":
        for ex_rel in _POSIX_EXEC_RELS:
            if ex_rel == "GewuSpace/tools/gewu_space.py":
                continue
            ef = space_pkg / ex_rel
            if ef.is_file() and not ef.is_symlink():
                if (ef.stat().st_mode & 0o111) == 0:
                    errors.append(f"POSIX 可执行位缺失 ({ex_rel})：入口脚本必须具备 +x 可执行权限")

    ws_str = str(ws_root.resolve()) if ws_root is not None else ""
    home_str = str(Path.home().resolve())
    _text_exts = frozenset({".md", ".yaml", ".yml", ".json", ".py", ".sh", ".cmd", ".command", ".txt", ""})
    for rel_s in sorted(file_hashes):
        if not rel_s.startswith("GewuSpace/"):
            continue
        fp = space_pkg / rel_s
        if fp.suffix.lower() not in _text_exts:
            continue
        txt = fp.read_text("utf-8", errors="ignore")
        if (ws_str and ws_str in txt) or (home_str and home_str in txt):
            errors.append(f"检测到宿主机绝对路径泄露：{rel_s}")
        elif not rel_s.startswith("GewuSpace/tools/") and _HOST_PATH_RE.search(txt):
            errors.append(f"检测到配置/文档宿主机物理路径泄露：{rel_s}")

    # Parity check: agent_identity._KNOWN_BOOL_FLAGS covers kernel BOOL_FLAGS
    id_p = space_pkg / "GewuSpace/tools/agent_identity.py"
    k_cli_p = (substrate_dir / "kernel/cli.py") if substrate_dir is not None else None
    if id_p.is_file() and k_cli_p is not None and k_cli_p.is_file():
        try:
            sp_i = importlib.util.spec_from_file_location("sp_lint_id", str(id_p))
            sp_k = importlib.util.spec_from_file_location("sp_lint_kcli", str(k_cli_p))
            if sp_i and sp_i.loader and sp_k and sp_k.loader:
                m_i = importlib.util.module_from_spec(sp_i)
                sp_i.loader.exec_module(m_i)
                m_k = importlib.util.module_from_spec(sp_k)
                sp_k.loader.exec_module(m_k)
                miss = sorted(set(getattr(m_k, "BOOL_FLAGS", ())) - set(getattr(m_i, "_KNOWN_BOOL_FLAGS", ())))
                if miss:
                    errors.append(f"agent_identity._KNOWN_BOOL_FLAGS 缺少微内核布尔标志：{', '.join(miss)}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"布尔开关对齐校验异常：{exc}")

    # Verify SPACE.md and governance.yaml strict parsing via candidate's own _common.py
    cm_p = space_pkg / "GewuSpace/tools/_common.py"
    sver = _read_space_version(space_pkg / "GewuSpace/SPACE.md", fallback="1.0.1")
    if cm_p.is_file():
        try:
            sp_c = importlib.util.spec_from_file_location("sp_lint_common", str(cm_p))
            if sp_c and sp_c.loader:
                m_c = importlib.util.module_from_spec(sp_c)
                sp_c.loader.exec_module(m_c)
                m_c.read_space_manifest(space_pkg)
                m_c.read_space_governance(space_pkg)
                cm_ver = str(getattr(m_c, "SPACE_VERSION", ""))
                if cm_ver and cm_ver != sver:
                    errors.append(f"版本不一致：SPACE.md space_version={sver} 与 _common.py SPACE_VERSION={cm_ver} 不一致")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"空间清单或治理策略严格校验失败：{exc}")

    pkg_sha16 = sha256_16(json.dumps(file_hashes, sort_keys=True)) if file_hashes else ""
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "file_count": len(file_hashes),
        "files": file_hashes,
        "pkg_sha16": pkg_sha16,
        "space_version": sver,
    }


def _upsert_space_cards(
    *,
    store: IDStore,
    style_mod: Any,
    engine_mod: Any,
    scope_root: Path,
    actor: str,
    sb_id: str,
    space_version: str,
    mof_status: str,
    note_line: str = "",
    latest_release: str = "",
) -> Tuple[str, str]:
    cards = store.scan_cards()
    disc_card = next(
        (
            c for c in cards.values()
            if c.object_type == "discussion"
            and str(c.meta.get("target_domain") or "") == SPACE_TARGET_ID
            and not c.meta.get("frozen_by_package")
            and c.status not in ("offline", "retired")
        ),
        None,
    )
    disc_body = (
        f"## 1. 空间控制面演进定位\n\n"
        f"`GewuSpace` v{space_version} 采用零微内核薄控制面形态，运行时完全独立于 `GewuForge` 与所有业务域，工程期由 `GewuForge` 统一管理草拟、沙盘认证、审计优化、签批发布与原子无损升级。\n"
    )
    if note_line:
        disc_body += f"\n## 2. 本轮演进记录\n\n- {note_line}\n"
    disc_op: Dict[str, Any] = {
        "type": "discussion",
        "set": {
            "title": f"GewuSpace 控制面架构演进（v{space_version}）",
            "category": "architecture",
            "target_domain": SPACE_TARGET_ID,
            "status": "converged",
        },
        "body": engine_mod._format_and_assert_markdown(style_mod, disc_body, "GewuSpace/discussion"),
    }
    if disc_card is not None:
        disc_op["id"] = disc_card.id
    disc_res = store.put_batch([disc_op], actor=actor)
    disc_id = str((disc_res.get("results") or [{}])[0].get("id") or (disc_card.id if disc_card else ""))

    mof_card_raw = engine_mod._pick_active_mof(cards, SPACE_TARGET_ID)
    mof_card = (
        mof_card_raw
        if (mof_card_raw is not None and not mof_card_raw.meta.get("frozen_by_package") and mof_card_raw.status not in ("released", "frozen", "offline", "retired"))
        else None
    )
    mof_meta: Dict[str, Any] = {
        "title": f"GewuSpace 空间控制面特性议案（v{space_version}）",
        "target_domain": SPACE_TARGET_ID,
        "target_alias": "space",
        "template_family": "gewuspace-control-plane",
        "upstream_ids": [disc_id],
        "active_sandbox": sb_id,
        "status": mof_status,
    }
    if latest_release:
        mof_meta["latest_release"] = latest_release
    if mof_status in ("certified", "released", "frozen"):
        mof_meta.update({
            "zero_deadlock_rate": 100,
            "param_fix_rate": 0,
            "zero_path_leak_rate": 100,
            "blind_review_rounds": 0,
        })
    mof_body = (
        f"## 1. 空间控制面沙盘拓扑\n\n"
        f"```mermaid\nflowchart LR\n"
        f"    D[\"draft G03-sandbox/{sb_id}\"] --> T[\"trial 独立空工作区认证\"]\n"
        f"    T --> P[\"publish GewuSpace 发行包\"]\n"
        f"    P --> U[\"upgrade-substrate --space 无损升级\"]\n"
        f"```\n\n"
        f"## 2. 独立性与兼容不变量\n\n"
        f"- 空间控制面运行时零依赖 `GewuForge` 与业务域微内核，可独立冷启动与体检。\n"
        f"- 升级仅替换控制面脚本、规范文档与版本号，100% 保留目标空间的 `space_id`、`governance.yaml`、`packages/`、`catalog/` 与 `volumes/`。\n"
    )
    mof_op: Dict[str, Any] = {
        "type": "mof",
        "set": mof_meta,
        "body": engine_mod._format_and_assert_markdown(style_mod, mof_body, "GewuSpace/mof"),
    }
    if mof_card is not None:
        mof_op["id"] = mof_card.id
    mof_res = store.put_batch([mof_op], actor=actor)
    mof_id = str((mof_res.get("results") or [{}])[0].get("id") or (mof_card.id if mof_card else ""))
    engine_mod._refresh_forge_index(style_mod, scope_root, SPACE_TARGET_ID, store)
    return disc_id, mof_id


def _space_trial_seal(scope_root: Path, engine_mod: Any, sb_id: str, cand_sha16: str, sver: str) -> str:
    skey = engine_mod._get_or_create_sandbox_seal_key(scope_root)
    return hmac.new(skey.encode("utf-8"), f"space-trial:{sb_id}:{cand_sha16}:{sver}".encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def draft_space(*, runtime: Any, engine_mod: Any, opts: Dict[str, Any], stdin_text: str = "") -> Dict[str, Any]:
    del stdin_text
    forge_scope = engine_mod._forge_scope_for_target(SPACE_TARGET_ID, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    actor = str(opts.get("actor") or "ForgeSpaceDrafter")
    style_mod = engine_mod._style_module(runtime.domain_root)
    store, geng, scope_root = engine_mod._open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
    with engine_mod._workshop_lock(scope_root):
        sb_id, sb_dir, work_sb_dir, is_overwrite = engine_mod._reserve_sandbox_dir(
            scope_root, opts.get("sandbox"), overwrite=bool(opts.get("overwrite")), target_domain=SPACE_TARGET_ID
        )
        try:
            sp_pkg = work_sb_dir / "space_pkg"
            staged = _stage_space_pkg(
                runtime.workspace_root,
                sp_pkg,
                space_version=str(opts.get("space_version") or ""),
                space_name=str(opts.get("space_name") or ""),
            )
            lint_res = lint_space_pkg(sp_pkg, substrate_dir=runtime.domain_root / "substrate", ws_root=runtime.workspace_root)
            if not lint_res["ok"]:
                raise KernelError(
                    "E_SPACE_LINT_FAILED",
                    "GewuSpace 候选沙盘静态核验未通过：" + "；".join(lint_res["errors"][:5]),
                    extra={"errors": lint_res["errors"]},
                )
            (work_sb_dir / "trial_data").mkdir(parents=True, exist_ok=True)
            sb_readme = (
                f"# GewuSpace 沙盘 {sb_id}\n\n"
                f"- 目标控制面：`GewuSpace` v{staged['space_version']}\n"
                f"- 候选指纹：`{lint_res['pkg_sha16']}`（共 `{lint_res['file_count']}` 个受管文件）\n"
                f"- 目录边界：`space_pkg/` 为净室控制面候选树，`trial_data/` 为隔离试车认证产物。\n"
            )
            atomic_write_text(work_sb_dir / "README.md", engine_mod._format_and_assert_markdown(style_mod, sb_readme, f"G03-sandbox/{sb_id}/README.md"))
            if is_overwrite:
                if sb_dir.exists():
                    shutil.rmtree(sb_dir)
                work_sb_dir.rename(sb_dir)
            engine_mod._write_sandbox_state(sb_dir, "ready", target_domain=SPACE_TARGET_ID)
        except BaseException as exc:
            engine_mod._cleanup_failed_sandbox(sb_dir, work_sb_dir, is_overwrite=is_overwrite, target_domain=SPACE_TARGET_ID, reason=str(exc))
            raise

        disc_id, mof_id = _upsert_space_cards(
            store=store, style_mod=style_mod, engine_mod=engine_mod, scope_root=scope_root,
            actor=actor, sb_id=sb_id, space_version=staged["space_version"], mof_status="linted",
            note_line=f"从当前工作区装配 GewuSpace v{staged['space_version']} 至 G03-sandbox/{sb_id}/space_pkg（通过全部静态与独立性校验）。",
        )
        engine_mod._sync_workshop_gate(geng, store, "G01", actor=actor)
        engine_mod._sync_workshop_gate(geng, store, "G02", actor=actor)
        engine_mod._forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, title=f"GewuSpace v{staged['space_version']} 控制面演进",
            target_domain=SPACE_TARGET_ID, target_kind="space", project_status="drafting",
            latest_sandbox=sb_id, actor=actor, rehearsal=opts.get("rehearsal"),
        )

    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "draft",
        "data": {
            "target": SPACE_TARGET_ID,
            "space_version": staged["space_version"],
            "sandbox_id": sb_id,
            "sandbox_path": f"vol://GewuForge/{forge_scope}/G03-sandbox/{sb_id}/space_pkg",
            "candidate_sha16": lint_res["pkg_sha16"],
            "file_count": lint_res["file_count"],
            "discussion_id": disc_id,
            "mof_id": mof_id,
            "runtime_independent": True,
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已装配 GewuSpace v{staged['space_version']} 沙盘 G03-sandbox/{sb_id}（{lint_res['file_count']} 个文件，静态与独立性核验全通）",
            "orbit_next": [f"./gewu.command forge certify --target GewuSpace --scope {forge_scope} --sandbox {sb_id}"],
        },
    }


def trial_space(*, runtime: Any, engine_mod: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    forge_scope = engine_mod._forge_scope_for_target(SPACE_TARGET_ID, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    actor = str(opts.get("actor") or "ForgeSpaceTrial")
    style_mod = engine_mod._style_module(runtime.domain_root)
    store, geng, scope_root = engine_mod._open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))

    with engine_mod._workshop_lock(scope_root):
        sb_id = engine_mod._latest_sandbox_id(scope_root, opts.get("sandbox"))
        sb_dir = engine_mod._resolve_sandbox_dir(scope_root, sb_id)
        sp_pkg = sb_dir / "space_pkg"
        if not (sp_pkg / "GewuSpace/SPACE.md").is_file():
            raise KernelError(
                "E_DRAFT_NOT_FOUND",
                f"沙盘 G03-sandbox/{sb_id}/space_pkg 未找到 GewuSpace 候选树，请先执行 forge draft --target GewuSpace",
                recovery=["forge", "draft", "--target", "GewuSpace"],
            )
        engine_mod._verify_sandbox_provenance(scope_root, sb_dir, sb_id, SPACE_TARGET_ID)
        lint_res = lint_space_pkg(sp_pkg, substrate_dir=runtime.domain_root / "substrate", ws_root=runtime.workspace_root)
        if not lint_res["ok"]:
            raise KernelError("E_SPACE_LINT_FAILED", "沙盘静态复核失败：" + "；".join(lint_res["errors"][:5]), extra={"errors": lint_res["errors"]})

        clean_env_base = {
            k: v for k, v in os.environ.items()
            if k not in ("OPENCODE", "CLAUDECODE", "AI_AGENT", "AGENT", "GEMINI_CLI")
            and not k.startswith(("GEWU_", "PYTHON", "DYLD_", "LD_", "OPENCODE_", "CLAUDE_", "CODEX_", "CURSOR_", "ANTIGRAVITY_", "WINDSURF_", "TRAE_", "CLINE_", "ROO_CODE_", "GEMINI_CLI_", "COPILOT_AGENT_", "GH_COPILOT_", "AIDER_", "OPENHANDS_", "QODER_", "LINGMA_", "QWEN_CODE_", "CODEBUDDY_", "COMATE_", "KIMI_CLI_", "KIMI_CODE_", "KIMI_AGENT", "DEEPSEEK_CLI_", "DEEPSEEK_AGENT", "CODEGEEX_", "AUTOGLM_", "CODEARTS_", "CATPAW_", "IFLYCODE_"))
        }
        probes: List[Dict[str, Any]] = []
        with _safe_temp_dir(prefix="gw-space-trial-") as td:
            tws = Path(td).resolve()
            shutil.copytree(sp_pkg, tws, dirs_exist_ok=True, symlinks=False)
            atomic_write_text(tws / "AGENTS.md", "# GewuSpace Standalone Trial\n\n独立运行时试车空间。\n")
            (tws / "volumes").mkdir(exist_ok=True)
            (tws / ".agents/skills").mkdir(parents=True, exist_ok=True)
            tenv = {**clean_env_base, "GEWU_WORKSPACE_ROOT": str(tws), "GEWU_EPHEMERAL_ROOT": str(tws)}

            sp_pc = _sp_pycache_args(runtime.workspace_root)

            def _run_gw(argv_c: List[str], extra_env: Optional[Dict[str, str]] = None) -> Tuple[int, Dict[str, Any]]:
                e_use = {**tenv, **(extra_env or {})}
                p = subprocess.run(
                    [sys.executable, "-I", "-X", "utf8", *sp_pc, str(tws / "gewu"), *argv_c],
                    cwd=str(tws), env=e_use, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
                )
                raw = (p.stdout or "").strip()
                try:
                    pl = json.loads(raw) if raw else {"stderr": p.stderr}
                except json.JSONDecodeError:
                    pl = {"raw_stdout": raw, "stderr": p.stderr}
                return p.returncode, pl

            # Probe 1: space status (with ZERO GewuForge / business domains -> proves runtime independence)
            rc1, pl1 = _run_gw(["space", "status"])
            ok1 = rc1 == 0 and bool(pl1.get("ok")) and (pl1.get("space") or {}).get("space_version") == lint_res["space_version"]
            probes.append({"probe": "standalone_space_status", "ok": ok1, "space_version": (pl1.get("space") or {}).get("space_version")})
            if not ok1:
                raise KernelError("E_SPACE_TRIAL_FAILED", f"独立空工作区 space status 失败：{pl1}")

            # Probe 2: space doctor 6/6
            rc2, pl2 = _run_gw(["space", "doctor"])
            ok2 = rc2 == 0 and bool(pl2.get("ok")) and int(pl2.get("checks_passed") or 0) == int(pl2.get("checks_total") or -1)
            probes.append({"probe": "standalone_space_doctor", "ok": ok2, "passed": pl2.get("checks_passed"), "total": pl2.get("checks_total")})
            if not ok2:
                raise KernelError("E_SPACE_TRIAL_FAILED", f"独立空工作区 space doctor 未全通：{pl2.get('errors')}")

            # Probe 3: pkg list & volumes status
            rc3a, pl3a = _run_gw(["pkg", "list"])
            rc3b, pl3b = _run_gw(["volumes", "status"])
            ok3 = rc3a == 0 and bool(pl3a.get("ok")) and rc3b == 0 and bool(pl3b.get("ok"))
            probes.append({"probe": "pkg_and_volumes_cli", "ok": ok3})
            if not ok3:
                raise KernelError("E_SPACE_TRIAL_FAILED", f"pkg/volumes 基础命令冒烟失败：{pl3a} / {pl3b}")

            # Probe 4: Monotonic ro mount guard & controlled unlock
            rc4a, _ = _run_gw(["space", "init", "--default-mount-mode", "ro"])
            rc4b, pl4b = _run_gw(["space", "sync-catalog"], {"GEWU_MOUNT_MODE": "rw"})
            rc4c, pl4c = _run_gw(["space", "init", "--default-mount-mode", "rw", "--by", "User"])
            ok4 = (rc4a == 0) and (rc4b == 2 and pl4b.get("error_code") == "E_MOUNT_MODE_ESCALATION") and (rc4c == 0 and pl4c.get("default_mount_mode") == "rw")
            probes.append({"probe": "monotonic_ro_guard", "ok": ok4})
            if not ok4:
                raise KernelError("E_SPACE_TRIAL_FAILED", f"只读挂载单调性试车失败：{pl4b} / {pl4c}")

            # Probe 5: Empty-space _init_core bootstrap
            ic_sp = importlib.util.spec_from_file_location("sp_trial_init_core", str(tws / "GewuSpace/tools/_init_core.py"))
            ok5 = False
            if ic_sp and ic_sp.loader:
                ic_m = importlib.util.module_from_spec(ic_sp)
                ic_sp.loader.exec_module(ic_m)
                ok5 = ic_m.discover_domains(tws, allow_empty_space=True) == []
            probes.append({"probe": "empty_space_init_core_bootstrap", "ok": ok5})
            if not ok5:
                raise KernelError("E_SPACE_TRIAL_FAILED", "空工作区 _init_core 自举校验失败")

        cand_sha16 = lint_res["pkg_sha16"]
        sver = lint_res["space_version"]
        seal = _space_trial_seal(scope_root, engine_mod, sb_id, cand_sha16, sver)
        trial_dir = sb_dir / "trial_data"
        trial_dir.mkdir(parents=True, exist_ok=True)
        trial_report = {
            "schema": "gewu.space-trial-report/v1",
            "target": SPACE_TARGET_ID,
            "sandbox_id": sb_id,
            "space_version": sver,
            "candidate_sha16": cand_sha16,
            "file_count": lint_res["file_count"],
            "certified": True,
            "runtime_independent": True,
            "probes": probes,
            "trial_seal": seal,
            "tested_at": utc_now_iso(),
        }
        atomic_write_text(trial_dir / "trial-report.json", json.dumps(trial_report, ensure_ascii=False, indent=2) + "\n")

        disc_id, mof_id = _upsert_space_cards(
            store=store, style_mod=style_mod, engine_mod=engine_mod, scope_root=scope_root,
            actor=actor, sb_id=sb_id, space_version=sver, mof_status="certified",
            note_line=f"G03-sandbox/{sb_id} 独立空工作区试车认证通过（{len(probes)}/{len(probes)} 探针全通，指纹 `{cand_sha16}`）。",
        )
        engine_mod._sync_workshop_gate(geng, store, "G03", actor=actor)
        engine_mod._forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, target_domain=SPACE_TARGET_ID, target_kind="space",
            project_status="certified", latest_sandbox=sb_id, actor=actor, rehearsal=opts.get("rehearsal"),
        )

    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "trial",
        "data": {
            "target": SPACE_TARGET_ID,
            "sandbox_id": sb_id,
            "space_version": sver,
            "candidate_sha16": cand_sha16,
            "certified": True,
            "runtime_independent": True,
            "probes": probes,
            "discussion_id": disc_id,
            "mof_id": mof_id,
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"GewuSpace v{sver} 沙盘 {sb_id} 独立试车认证通过（{len(probes)}/{len(probes)}，候选指纹={cand_sha16}）",
            "orbit_next": [f"./gewu.command forge publish --target GewuSpace --scope {forge_scope} --sandbox {sb_id} --expected-sha {cand_sha16} --by <签批人> --note \"签批发布 GewuSpace v{sver}\""],
        },
    }


def optimize_space(*, runtime: Any, engine_mod: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    forge_scope = engine_mod._forge_scope_for_target(SPACE_TARGET_ID, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    actor = str(opts.get("actor") or "ForgeSpaceOptimizer")
    style_mod = engine_mod._style_module(runtime.domain_root)
    audit_scope = str(opts.get("source_scope") or "").strip()
    store, geng, scope_root = engine_mod._open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))

    loaded_aud, audit_src_rel = engine_mod._forge_objects_module(runtime.domain_root).load_audit_handoff_report(
        runtime.workspace_root,
        from_audit_ref=str(opts.get("from_audit") or ""),
        target_domain=SPACE_TARGET_ID,
        legacy_audit_scope=audit_scope,
    )
    audit_findings: List[Dict[str, Any]] = list(loaded_aud.get("findings") or []) if isinstance(loaded_aud, dict) else []

    space_findings = [f for f in audit_findings if f.get("target") == SPACE_TARGET_ID or f.get("category") in ("space_control_plane", "packs_and_skills")]
    recommendations = list(dict.fromkeys(str(f.get("remediation") or "").strip() for f in space_findings if str(f.get("remediation") or "").strip()))

    with engine_mod._workshop_lock(scope_root):
        base_sb_id = ""
        try:
            base_sb_id = engine_mod._latest_sandbox_id(scope_root, opts.get("from_sandbox"))
        except KernelError:
            base_sb_id = ""
        next_sb_id, sb_dir, work_sb_dir, is_overwrite = engine_mod._reserve_sandbox_dir(
            scope_root, opts.get("sandbox"), overwrite=bool(opts.get("overwrite")), min_after=base_sb_id, target_domain=SPACE_TARGET_ID
        )
        try:
            sp_pkg = work_sb_dir / "space_pkg"
            staged = _stage_space_pkg(
                runtime.workspace_root,
                sp_pkg,
                space_version=str(opts.get("space_version") or ""),
            )
            lint_res = lint_space_pkg(sp_pkg, substrate_dir=runtime.domain_root / "substrate", ws_root=runtime.workspace_root)
            if not lint_res["ok"]:
                raise KernelError("E_SPACE_LINT_FAILED", "优化后沙盘静态核验失败：" + "；".join(lint_res["errors"][:5]), extra={"errors": lint_res["errors"]})
            (work_sb_dir / "trial_data").mkdir(parents=True, exist_ok=True)
            opt_rep = {
                "schema": "gewu.space-optimization-report/v1",
                "target": SPACE_TARGET_ID,
                "base_sandbox_id": base_sb_id,
                "sandbox_id": next_sb_id,
                "space_version": staged["space_version"],
                "candidate_sha16": lint_res["pkg_sha16"],
                "audit_source": audit_src_rel,
                "total_audit_findings": len(audit_findings),
                "space_findings_count": len(space_findings),
                "recommendations": recommendations,
                "note": str(opts.get("note") or "").strip(),
                "generated_at": utc_now_iso(),
            }
            atomic_write_text(work_sb_dir / "trial_data/optimization-report.json", json.dumps(opt_rep, ensure_ascii=False, indent=2) + "\n")
            sb_readme = (
                f"# GewuSpace 优化沙盘 {next_sb_id}\n\n"
                f"- 基线沙盘：`{base_sb_id or 'online-workspace'}` -> 新沙盘：`{next_sb_id}`（v{staged['space_version']}）\n"
                f"- 审计输入：`{audit_src_rel or '无历史审计报告（按现网控制面直接收敛）'}`（空间相关发现 `{len(space_findings)}` 条）\n"
            )
            atomic_write_text(work_sb_dir / "README.md", engine_mod._format_and_assert_markdown(style_mod, sb_readme, f"G03-sandbox/{next_sb_id}/README.md"))
            if is_overwrite:
                if sb_dir.exists():
                    shutil.rmtree(sb_dir)
                work_sb_dir.rename(sb_dir)
            engine_mod._write_sandbox_state(sb_dir, "ready", target_domain=SPACE_TARGET_ID)
        except BaseException as exc:
            engine_mod._cleanup_failed_sandbox(sb_dir, work_sb_dir, is_overwrite=is_overwrite, target_domain=SPACE_TARGET_ID, reason=str(exc))
            raise

        disc_id, mof_id = _upsert_space_cards(
            store=store, style_mod=style_mod, engine_mod=engine_mod, scope_root=scope_root,
            actor=actor, sb_id=next_sb_id, space_version=staged["space_version"], mof_status="linted",
            note_line=f"基于审计报告（{len(space_findings)} 条空间相关发现）派生优化沙盘 G03-sandbox/{next_sb_id}。",
        )
        engine_mod._sync_workshop_gate(geng, store, "G01", actor=actor)
        engine_mod._sync_workshop_gate(geng, store, "G02", actor=actor)
        engine_mod._forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, title=f"GewuSpace v{staged['space_version']} 控制面演进",
            target_domain=SPACE_TARGET_ID, target_kind="space", project_status="drafting",
            latest_sandbox=next_sb_id, actor=actor, rehearsal=opts.get("rehearsal"),
        )

    trial_mode = str(opts.get("trial") or ("certify" if (opts.get("run_certify") or opts.get("run_trial")) else "none")).strip().lower()
    trial_out: Optional[Dict[str, Any]] = None
    if trial_mode != "none":
        trial_out = trial_space(
            runtime=runtime,
            engine_mod=engine_mod,
            opts={"target": SPACE_TARGET_ID, "scope": forge_scope, "sandbox": next_sb_id, "actor": actor, "rehearsal": opts.get("rehearsal")},
        )

    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "optimize",
        "data": {
            "target": SPACE_TARGET_ID,
            "base_sandbox_id": base_sb_id,
            "sandbox_id": next_sb_id,
            "space_version": staged["space_version"],
            "candidate_sha16": lint_res["pkg_sha16"],
            "audit_source": audit_src_rel,
            "space_findings_count": len(space_findings),
            "recommendations": recommendations,
            "discussion_id": disc_id,
            "mof_id": mof_id,
            **({"trial": trial_out["data"]} if trial_out else {}),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已派生 GewuSpace 优化沙盘 G03-sandbox/{next_sb_id}（纳入 {len(space_findings)} 条空间审计信号{'，联动试车通过' if trial_out else ''}）",
            "orbit_next": (
                list((trial_out.get("capsule") or {}).get("orbit_next") or [])
                if trial_out
                else [f"./gewu.command forge certify --target GewuSpace --scope {forge_scope} --sandbox {next_sb_id}"]
            ),
        },
    }


def publish_space(*, runtime: Any, engine_mod: Any, opts: Dict[str, Any], signer: str, note: str) -> Dict[str, Any]:
    forge_scope = engine_mod._forge_scope_for_target(SPACE_TARGET_ID, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    style_mod = engine_mod._style_module(runtime.domain_root)
    store, geng, scope_root = engine_mod._open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))

    with engine_mod._workshop_lock(scope_root):
        sb_id = engine_mod._latest_sandbox_id(scope_root, opts.get("sandbox"))
        sb_dir = engine_mod._resolve_sandbox_dir(scope_root, sb_id)
        sp_pkg = sb_dir / "space_pkg"
        tr_file = sb_dir / "trial_data/trial-report.json"
        if not (sp_pkg / "GewuSpace/SPACE.md").is_file() or not tr_file.is_file():
            raise KernelError(
                "E_TRIAL_REQUIRED",
                f"发布 GewuSpace 前须先通过试车认证（缺少 G03-sandbox/{sb_id}/trial_data/trial-report.json）",
                recovery=["forge", "certify", "--target", "GewuSpace", "--sandbox", sb_id],
            )
        engine_mod._verify_sandbox_provenance(scope_root, sb_dir, sb_id, SPACE_TARGET_ID)
        try:
            tr = json.loads(tr_file.read_text("utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise KernelError("E_TRIAL_CORRUPT", f"试车报告损坏：{exc}") from exc
        if not tr.get("certified"):
            raise KernelError("E_TRIAL_NOT_CERTIFIED", "GewuSpace 沙盘试车未通过认证，禁止发布")

        lint_res = lint_space_pkg(sp_pkg, substrate_dir=runtime.domain_root / "substrate", ws_root=runtime.workspace_root)
        if not lint_res["ok"]:
            raise KernelError("E_SPACE_LINT_FAILED", "发布前复核失败：" + "；".join(lint_res["errors"][:5]))
        live_sha = lint_res["pkg_sha16"]
        sver = lint_res["space_version"]
        exp_seal = _space_trial_seal(scope_root, engine_mod, sb_id, live_sha, sver)
        if str(tr.get("candidate_sha16") or "") != live_sha or not hmac.compare_digest(str(tr.get("trial_seal") or ""), exp_seal):
            raise KernelError("E_TRIAL_STALE_OR_FORGED", "沙盘在出厂认证后已被修改或印章不匹配，请重新执行 forge certify --target GewuSpace", halt=True)

        exp_sha_arg = str(opts.get("expected_sha") or "").strip()
        if not exp_sha_arg or exp_sha_arg != live_sha:
            raise KernelError(
                "E_EXPECTED_SHA_MISMATCH",
                f"人类签批须精确核对 --expected-sha {live_sha}（收到 {exp_sha_arg or '<空>'}）",
                input_required=True,
            )

        rel_ver = engine_mod._next_release_ver(scope_root, SPACE_TARGET_ID)
        rel_dir = assert_within_fence(scope_root, scope_root / "G04-releases" / rel_ver)
        pub_dir = assert_within_fence(scope_root, scope_root / "G05-publish")
        pub_dir.mkdir(parents=True, exist_ok=True)
        if rel_dir.exists():
            raise KernelError("E_RELEASE_EXISTS", f"定版目录 G04-releases/{rel_ver} 已存在，拒绝覆盖")

        tmp_rel = Path(tempfile.mkdtemp(prefix=f".rel-sp-{rel_ver}-", dir=str(rel_dir.parent)))
        manifest: Dict[str, Any] = {
            "schema": "gewu.space-release-manifest/v1",
            "target": SPACE_TARGET_ID,
            "release_version": rel_ver,
            "space_version": sver,
            "sandbox_id": sb_id,
            "candidate_sha16": live_sha,
            "signed_by": signer,
            "note": note,
            "created_at": utc_now_iso(),
            "file_count": lint_res["file_count"],
            "files": lint_res["files"],
        }
        try:
            shutil.copytree(sp_pkg, tmp_rel, dirs_exist_ok=True, symlinks=False)
            atomic_write_text(tmp_rel / "SPACE-RELEASE-MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            tmp_rel.rename(rel_dir)
        finally:
            if tmp_rel.exists():
                shutil.rmtree(tmp_rel, ignore_errors=True)

        zip_name = f"GewuSpace-{rel_ver}.zip"
        zip_path = pub_dir / zip_name
        fd_z, tmp_z_str = tempfile.mkstemp(prefix=".sp-pub-", suffix=".tmp", dir=str(pub_dir))
        os.close(fd_z)
        tmp_z = Path(tmp_z_str)
        try:
            with zipfile.ZipFile(tmp_z, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for rel_f in sorted(lint_res["files"]):
                    zf.write(rel_dir / rel_f, rel_f)
                zf.write(rel_dir / "SPACE-RELEASE-MANIFEST.json", "SPACE-RELEASE-MANIFEST.json")
            engine_mod._place_file_no_overwrite(tmp_z, zip_path)
        finally:
            if tmp_z.exists():
                tmp_z.unlink(missing_ok=True)

        zsha = sha256_16(zip_path.read_bytes())
        disc_id, mof_id = _upsert_space_cards(
            store=store, style_mod=style_mod, engine_mod=engine_mod, scope_root=scope_root,
            actor=signer, sb_id=sb_id, space_version=sver, mof_status="released", latest_release=rel_ver,
            note_line=f"人类签批定版发布 GewuSpace {rel_ver}（v{sver}，zip={zip_name}，sha={zsha}）。",
        )
        engine_mod._sync_workshop_gate(geng, store, "G04", actor=signer, signoff=True, note=note)
        engine_mod._sync_workshop_gate(geng, store, "G05", actor=signer)
        engine_mod._forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, target_domain=SPACE_TARGET_ID, target_kind="space",
            project_status="released", latest_sandbox=sb_id, latest_release=rel_ver, actor=signer, rehearsal=opts.get("rehearsal"),
        )

    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "publish",
        "data": {
            "target": SPACE_TARGET_ID,
            "release_version": rel_ver,
            "space_version": sver,
            "candidate_sha16": live_sha,
            "zip_name": zip_name,
            "zip_file": f"vol://GewuForge/{forge_scope}/G05-publish/{zip_name}",
            "zip_sha256_16": zsha,
            "release_manifest": f"vol://GewuForge/{forge_scope}/G04-releases/{rel_ver}/SPACE-RELEASE-MANIFEST.json",
            "signed_by": signer,
            "note": note,
            "discussion_id": disc_id,
            "mof_id": mof_id,
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已签批定版发布 GewuSpace 空间控制面 {rel_ver}（v{sver}，归档 {zip_name}，16 位指纹 {zsha}）",
            "orbit_next": [f"./gewu.command forge upgrade-substrate --space --from vol://GewuForge/{forge_scope}/G05-publish/{zip_name}"],
        },
    }


def _resolve_space_upgrade_source(runtime: Any, engine_mod: Any, from_arg: str) -> Tuple[Path, bool]:
    """Return (path_to_zip_or_dir, is_zip)."""
    if from_arg:
        raw = from_arg.strip()
        if raw.startswith("vol://GewuForge/"):
            rel_v = raw[len("vol://GewuForge/"):].lstrip("/")
            fvol = engine_mod._resolve_configured_vbase(runtime.workspace_root, "GewuForge") / "GewuForge-data"
            cand = assert_within_fence(fvol, fvol / rel_v)
        else:
            p = Path(raw)
            cand = p.resolve() if p.is_absolute() else (runtime.workspace_root / p).resolve()
        if _is_link(cand) or not cand.exists():
            raise KernelError("E_SOURCE_NOT_FOUND", f"未找到指定的 GewuSpace 升级源：{from_arg}")
        return cand, cand.is_file()

    # Auto-pick highest sealed GewuSpace-v*.zip across <YYMM>-<8hex> & legacy scopes
    fvol = engine_mod._resolve_configured_vbase(runtime.workspace_root, "GewuForge") / "GewuForge-data"
    _, formal_zips = engine_mod._forge_objects_module(runtime.domain_root).find_domain_publish_zips(fvol, SPACE_TARGET_ID)
    if formal_zips:
        return formal_zips[-1], True
    return runtime.workspace_root, False


def _parse_semver_tuple(ver: str) -> Tuple[int, int, int, int, str]:
    s = str(ver or "").strip()
    if s[:1] in ("v", "V"):
        s = s[1:].strip()
    base, sep, tail = s.partition("-")
    base = base.split("+", 1)[0]
    nums: List[int] = []
    for pt in base.split(".")[:3]:
        m = re.match(r"^(\d+)", pt.strip())
        nums.append(int(m.group(1)) if m else 0)
    while len(nums) < 3:
        nums.append(0)
    pre = tail.split("+", 1)[0].strip() if sep else ""
    return (nums[0], nums[1], nums[2], (0 if pre else 1), pre)


def _verify_space_release_dir(extracted_dir: Path, *, require_manifest: bool) -> Dict[str, Any]:
    mf_p = extracted_dir / "SPACE-RELEASE-MANIFEST.json"
    if not mf_p.is_file() or _is_link(mf_p):
        if require_manifest:
            raise KernelError("E_SPACE_RELEASE_MANIFEST_MISSING", "空间升级源缺少 SPACE-RELEASE-MANIFEST.json 完整性清单", halt=True)
        return {}
    try:
        mf = json.loads(mf_p.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise KernelError("E_SPACE_RELEASE_TAMPERED", f"SPACE-RELEASE-MANIFEST.json 损坏：{exc}", halt=True) from exc
    if mf.get("schema") != "gewu.space-release-manifest/v1" or mf.get("target") != SPACE_TARGET_ID:
        raise KernelError("E_SPACE_RELEASE_TAMPERED", "SPACE-RELEASE-MANIFEST.json schema 或 target 非法", halt=True)
    fmap = mf.get("files")
    if not isinstance(fmap, dict) or not fmap:
        raise KernelError("E_SPACE_RELEASE_TAMPERED", "SPACE-RELEASE-MANIFEST.json 文件清单为空", halt=True)
    for rel_s, exp_sha in sorted(fmap.items()):
        p_obj = PurePosixPath(str(rel_s))
        if p_obj.is_absolute() or ".." in p_obj.parts or "\\" in str(rel_s):
            raise KernelError("E_SPACE_RELEASE_TAMPERED", f"清单含非法路径：{rel_s}", halt=True)
        fp = extracted_dir.joinpath(*p_obj.parts)
        if not fp.is_file() or _is_link(fp) or sha256_16(fp.read_bytes()) != str(exp_sha)[:16]:
            raise KernelError("E_SPACE_RELEASE_TAMPERED", f"空间升级包文件 '{rel_s}' 缺失或哈希校验失败", halt=True)
    for fp in sorted(extracted_dir.rglob("*")):
        rel = fp.relative_to(extracted_dir)
        if "__pycache__" in rel.parts or fp.name == ".DS_Store" or fp.is_dir():
            continue
        rp = rel.as_posix()
        if rp == "SPACE-RELEASE-MANIFEST.json":
            continue
        if _is_link(fp) or rp not in fmap:
            raise KernelError("E_SPACE_RELEASE_TAMPERED", f"空间升级包检出未登记文件或符号链接 '{rp}'", halt=True)
    return mf


def upgrade_space(*, runtime: Any, engine_mod: Any, opts: Dict[str, Any]) -> Dict[str, Any]:
    target_ws_raw = str(opts.get("target_workspace") or opts.get("output_dir") or "").strip()
    if target_ws_raw:
        p_t = Path(target_ws_raw).expanduser()
        target_ws = p_t.resolve() if p_t.is_absolute() else (runtime.workspace_root / p_t).resolve()
    else:
        target_ws = runtime.workspace_root.resolve()
    if _is_link(target_ws) or not (target_ws / "GewuSpace/SPACE.md").is_file():
        raise KernelError("E_TARGET_SPACE_NOT_FOUND", "目标目录不是合法的 GewuSpace 工作区（缺少 GewuSpace/SPACE.md）")

    from_raw = str(opts.get("from") or "").strip()
    src_path, is_zip = _resolve_space_upgrade_source(runtime, engine_mod, from_raw)
    pkg_script = next(
        (p for p in (runtime.workspace_root / "GewuSpace/tools/gewu_pkg", target_ws / "GewuSpace/tools/gewu_pkg") if p.is_file() and not _is_link(p)),
        None,
    )
    if pkg_script is None:
        raise KernelError("E_PKG_TOOL_MISSING", "缺少 GewuSpace/tools/gewu_pkg 安全解压模块", halt=True)
    pkg_mod = engine_mod._load_local_module("forge_sp_upg_pkg", pkg_script)

    target_req_sealed = False
    cm_script = next(
        (p for p in (target_ws / "GewuSpace/tools/_common.py", runtime.workspace_root / "GewuSpace/tools/_common.py") if p.is_file() and not _is_link(p)),
        None,
    )
    if cm_script is not None:
        try:
            cm_mod = engine_mod._load_local_module("forge_sp_upg_cm", cm_script)
            target_req_sealed = bool(cm_mod.read_space_governance(target_ws).get("require_sealed_releases") is True)
        except Exception as exc:  # noqa: BLE001
            raise KernelError("E_GOVERNANCE_CORRUPT", f"读取目标空间 governance.yaml 失败：{exc}", halt=True) from exc

    with _safe_temp_dir(prefix="gw-sp-upg-") as td:
        tdir = Path(td)
        if is_zip:
            pkg_mod._safe_extract_zip(src_path, tdir)
            _verify_space_release_dir(tdir, require_manifest=True)
            cand_dir = tdir
        elif from_raw or (src_path / "SPACE-RELEASE-MANIFEST.json").exists() or _is_link(src_path / "SPACE-RELEASE-MANIFEST.json"):
            mf_checked = _verify_space_release_dir(src_path, require_manifest=True)
            cand_dir = tdir / "staged"
            cand_dir.mkdir(parents=True, exist_ok=True)
            for rel_s in sorted((mf_checked.get("files") or {}).keys()):
                p_obj = PurePosixPath(str(rel_s))
                sf = src_path.joinpath(*p_obj.parts)
                df = cand_dir.joinpath(*p_obj.parts)
                df.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sf, df)
        elif target_req_sealed:
            raise KernelError(
                "E_UNSEALED_RELEASE_FORBIDDEN",
                "目标空间已开启强制签批策略（require_sealed_releases=true），禁止从无签批清单的现场目录升级 GewuSpace 控制面；请先执行 forge publish --target GewuSpace 或通过 --from 指定已签批发行包",
                halt=True,
            )
        else:
            cand_dir = tdir / "staged"
            _stage_space_pkg(src_path, cand_dir)

        lint_res = lint_space_pkg(cand_dir, substrate_dir=runtime.domain_root / "substrate")
        if not lint_res["ok"]:
            raise KernelError("E_SPACE_LINT_FAILED", "待升级 GewuSpace 包静态校验未通过：" + "；".join(lint_res["errors"][:5]), extra={"errors": lint_res["errors"]})
        new_ver = lint_res["space_version"]
        old_ver = _read_space_version(target_ws / "GewuSpace/SPACE.md", fallback="1.0.0")
        if _parse_semver_tuple(new_ver) < _parse_semver_tuple(old_ver):
            raise KernelError(
                "E_SPACE_DOWNGRADE_FORBIDDEN",
                f"拒绝将 GewuSpace 控制面从 v{old_ver} 降级至旧版本 v{new_ver}",
                halt=True,
            )

        # Snapshot preserved target identity & governance before touching anything
        sp_md_t = target_ws / "GewuSpace/SPACE.md"
        gov_t = target_ws / "GewuSpace/policies/governance.yaml"
        orig_sp_md = sp_md_t.read_text("utf-8")
        orig_gov_sha = sha256_16(gov_t.read_bytes()) if gov_t.is_file() else ""
        m_sid = re.search(r'^\s*space_id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', orig_sp_md, re.M)
        m_fp = re.search(r'^\s*space_fingerprint\s*:\s*["\']?([0-9a-f]{16})["\']?\s*$', orig_sp_md, re.M)
        orig_sid = m_sid.group(1) if m_sid else ""
        orig_fp = m_fp.group(1) if m_fp else ""

        # Collect backup of all control-plane files to be updated
        backup_dir = Path(td) / "rollback_backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        managed_rels: Set[str] = set(_SPACE_UPGRADE_ROOT_FILES) | {"GewuSpace/README.md", "GewuSpace/release-note.md", "GewuSpace/SPACE.md"}
        for sub_t in ("GewuSpace/tools", "GewuSpace/services", "GewuSpace/references"):
            for base_d in (target_ws, cand_dir):
                sd = base_d / sub_t
                if sd.is_dir() and not _is_link(sd):
                    for fp in sorted(sd.rglob("*")):
                        if fp.is_file() and not _is_link(fp) and "__pycache__" not in fp.parts and fp.name != ".DS_Store" and not fp.name.endswith((".pyc", ".pyo")):
                            managed_rels.add(fp.relative_to(base_d).as_posix())

        existed_before: Dict[str, bytes] = {}
        for rel_m in sorted(managed_rels):
            tp = target_ws / rel_m
            if tp.is_file() and not _is_link(tp):
                existed_before[rel_m] = tp.read_bytes()
                bp = backup_dir / rel_m
                bp.parent.mkdir(parents=True, exist_ok=True)
                bp.write_bytes(existed_before[rel_m])

        # Write archive backup zip inside target_ws/GewuSpace/packages/archive/
        bkp_rel = ""
        arch_dir = target_ws / "GewuSpace/packages/archive"
        if arch_dir.is_dir() and not _is_link(arch_dir):
            ts = utc_now_iso().replace(":", "").replace("-", "")
            bkp_zip = arch_dir / f"GewuSpace-backup-{ts}-{secrets.token_hex(3)}.zip"
            with zipfile.ZipFile(bkp_zip, "w", compression=zipfile.ZIP_DEFLATED) as bzf:
                for rel_b, data_b in sorted(existed_before.items()):
                    bzf.writestr(rel_b, data_b)
            bkp_rel = f"GewuSpace/packages/archive/{bkp_zip.name}"

        updated_files: List[str] = []
        created_files: List[str] = []
        try:
            # 1. Update root gateway/attributes + GewuSpace/README.md + release-note.md + tools/ + references/
            incoming_rels: Set[str] = set()
            for rf in _SPACE_UPGRADE_ROOT_FILES:
                if (cand_dir / rf).is_file():
                    incoming_rels.add(rf)
            for sfile in ("GewuSpace/README.md", "GewuSpace/release-note.md"):
                if (cand_dir / sfile).is_file():
                    incoming_rels.add(sfile)
            for sub_t in ("GewuSpace/tools", "GewuSpace/services", "GewuSpace/references"):
                sd = cand_dir / sub_t
                if sd.is_dir():
                    for fp in sorted(sd.rglob("*")):
                        if fp.is_file() and not _is_link(fp) and "__pycache__" not in fp.parts and fp.name != ".DS_Store" and not fp.name.endswith((".pyc", ".pyo")):
                            incoming_rels.add(fp.relative_to(cand_dir).as_posix())

            for rel_in in sorted(incoming_rels):
                src_f = cand_dir / rel_in
                dst_f = target_ws / rel_in
                if _is_link(dst_f):
                    raise RuntimeError(f"目标控制面文件 '{rel_in}' 为符号链接，拒绝覆盖")
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                data_in = src_f.read_bytes()
                if rel_in not in existed_before:
                    created_files.append(rel_in)
                if existed_before.get(rel_in) != data_in:
                    tmp_f = dst_f.parent / f".{dst_f.name}.upg.tmp"
                    tmp_f.write_bytes(data_in)
                    if rel_in in _POSIX_EXEC_RELS:
                        os.chmod(tmp_f, 0o755)
                    os.replace(tmp_f, dst_f)
                    updated_files.append(rel_in)
                elif rel_in in _POSIX_EXEC_RELS:
                    os.chmod(dst_f, 0o755)

            # 2. Patch ONLY space_version inside target SPACE.md (100% preserving space_id, space_name, fingerprint, default_mount_mode)
            new_sp_md = _patch_space_md_version(orig_sp_md, new_ver)
            if new_sp_md != orig_sp_md:
                atomic_write_text(sp_md_t, new_sp_md)
                updated_files.append("GewuSpace/SPACE.md")

            # 3. Verify governance.yaml was untouched
            if orig_gov_sha and (not gov_t.is_file() or sha256_16(gov_t.read_bytes()) != orig_gov_sha):
                raise RuntimeError("升级过程异常改动了目标空间的 policies/governance.yaml")

            # 4. Post-upgrade smoke: space doctor (6/6) + space status (preserved space_id + new version)
            clean_env = {k: v for k, v in os.environ.items() if not k.startswith(("GEWU_", "PYTHON", "DYLD_", "LD_"))}
            clean_env["GEWU_WORKSPACE_ROOT"] = str(target_ws)
            upg_pc = _sp_pycache_args(runtime.workspace_root)
            p_doc = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", *upg_pc, str(target_ws / "gewu"), "space", "doctor"],
                cwd=str(target_ws), env=clean_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False,
            )
            doc_pl = json.loads(p_doc.stdout) if (p_doc.stdout or "").strip().startswith("{") else {}
            if p_doc.returncode != 0 or not doc_pl.get("ok") or int(doc_pl.get("checks_passed") or 0) != int(doc_pl.get("checks_total") or -1):
                raise RuntimeError(f"升级后 space doctor 冒烟未通过：{doc_pl.get('errors') or p_doc.stderr or p_doc.stdout}")

            p_st = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", *upg_pc, str(target_ws / "gewu"), "space", "status"],
                cwd=str(target_ws), env=clean_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False,
            )
            st_pl = json.loads(p_st.stdout) if (p_st.stdout or "").strip().startswith("{") else {}
            st_sp = st_pl.get("space") if isinstance(st_pl.get("space"), dict) else {}
            if p_st.returncode != 0 or st_sp.get("space_version") != new_ver or (orig_sid and st_sp.get("space_id") != orig_sid) or (orig_fp and st_sp.get("space_fingerprint") != orig_fp):
                raise RuntimeError(f"升级后空间身份或版本核验异常：{st_sp}")
        except BaseException as exc:
            # Full atomic rollback of every modified & newly created control-plane file
            for rel_c in reversed(created_files):
                try:
                    (target_ws / rel_c).unlink(missing_ok=True)
                except OSError:
                    pass
            for rel_b, data_b in existed_before.items():
                try:
                    tp = target_ws / rel_b
                    tp.parent.mkdir(parents=True, exist_ok=True)
                    tp.write_bytes(data_b)
                    if rel_b in _POSIX_EXEC_RELS:
                        os.chmod(tp, 0o755)
                except OSError:
                    pass
            raise KernelError(
                "E_SPACE_UPGRADE_ROLLED_BACK",
                f"GewuSpace 空间控制面升级失败并已自动完整回滚：{exc}",
                halt=True,
                extra={"rolled_back": True, **({"backup_zip": bkp_rel} if bkp_rel else {})},
            ) from exc

    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": SPACE_TARGET_ID,
        "action": "upgrade-substrate",
        "data": {
            "target": SPACE_TARGET_ID,
            "previous_version": old_ver,
            "new_version": new_ver,
            "space_id": orig_sid,
            "identity_and_governance_preserved": True,
            "updated_files_count": len(updated_files),
            "updated_files": sorted(set(updated_files)),
            "doctor_checks": f"{doc_pl.get('checks_passed')}/{doc_pl.get('checks_total')}",
            **({"backup_zip": bkp_rel} if bkp_rel else {}),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已原子升级 GewuSpace 控制面（v{old_ver} -> v{new_ver}，更新 {len(set(updated_files))} 个文件，空间身份/治理基线/数据卷 100% 保留，space doctor 全通）",
            "orbit_next": ["./gewu.command space status", "./gewu.command forge audit"],
        },
    }
