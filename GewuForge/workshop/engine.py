"""GewuForge workshop engine: draft | trial | publish | upgrade-substrate (kernel-04 §2-§3).

Resides ONLY in GewuForge/workshop/engine.py (never in substrate/kernel/), ensuring domain-forging
privileges never leak into forged business domains. All generated Markdown is normalized and verified
via md_style.py (Tier 1).
"""
from __future__ import annotations
from contextlib import nullcontext
from dataclasses import replace as dc_replace
from datetime import datetime, timezone
import hashlib, importlib.util, json, os, re, secrets, shutil, stat, subprocess, sys, tempfile, threading, time, types, zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

if not getattr(sys, "pycache_prefix", None):
    sys.dont_write_bytecode = True

from kernel.codec import sha256_16
from kernel.cli import KernelRuntime, _check_vbase_path, resolve_volume_and_scope, sanitize_paths, verify_kernel_admin_if_initialized
from kernel.gates import GateEngine
from kernel.graph import COLD_STATUSES, CausalGraph
from kernel.schema import load_and_lint_domain as _rt_load_and_lint_domain
from kernel.store import IDStore, KernelError, assert_within_fence, atomic_write_text, file_lock, is_link_or_junction, scope_write_lock, utc_now_iso, verify_substrate_manifest


def _resolve_substrate_load_and_lint() -> Any:
    sub_k = Path(__file__).resolve().parents[1] / "substrate/kernel"
    if not (sub_k / "schema.py").is_file() or sub_k.is_symlink():
        return _rt_load_and_lint_domain
    pkg_n = "_gewu_substrate_kernel"
    if f"{pkg_n}.schema" in sys.modules:
        return sys.modules[f"{pkg_n}.schema"].load_and_lint_domain
    isp = importlib.util.spec_from_file_location(pkg_n, str(sub_k / "__init__.py"), submodule_search_locations=[str(sub_k)])
    if not (isp and isp.loader):
        return _rt_load_and_lint_domain
    pmod = importlib.util.module_from_spec(isp)
    sys.modules[pkg_n] = pmod
    isp.loader.exec_module(pmod)
    for mn in ("codec", "expr", "schema"):
        msp = importlib.util.spec_from_file_location(f"{pkg_n}.{mn}", str(sub_k / f"{mn}.py"))
        if not (msp and msp.loader):
            return _rt_load_and_lint_domain
        m = importlib.util.module_from_spec(msp)
        sys.modules[f"{pkg_n}.{mn}"] = m
        msp.loader.exec_module(m)
    return sys.modules[f"{pkg_n}.schema"].load_and_lint_domain


load_and_lint_domain = _resolve_substrate_load_and_lint()

_DOMAIN_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
_RESERVED_ALIASES = frozenset({
    "forge", "space", "pkg", "gewuspace", "list-domains", "peer-call", "checkin", "whoami", "identity-mode",
    "admin", "acl", "volumes", "help", "capabilities", "ops", "gewu",
    "status", "put", "query", "search", "trash", "gate", "companion", "draft", "optimize",
    "publish", "upgrade-substrate", "promote-pack", "test", "packages", "packs", "wstools", "vendor",
    "obpack", "gewutrack", "instances", "build", "dist", "logs", "backups", "app_core",
})
_FILE_ATTR_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_CERT_INPROC_LOCK = threading.Lock()
_BASELINE_CATALOG_SHAS: Dict[str, Set[str]] = {
    "base_kanban.py": {"05d6ca94e9f2e1e8"},
    "check_proto_dom.py": {"259963ca991a74f7", "9c2aec1fcf1e517d", "610c2f598aa11951"},
    "check_ticket_vol.py": {"0261e8a76c09ba51", "788f861144df4dac", "2125147136bedfca"},
    "cockpit_stage.py": {"347c14664f7ebf54", "551049e44ddedd00", "57ea0c9547350633"},
    "diag_drive.py": {"60103d644a57662f", "0a0254d9d1fe8f7a"},
    "trial_drive.py": {"c79f9220461e5ba5"},
    "doc2md.py": {"781d3a9ba2936752"},
    "md_style.py": {"8bd026c95dc254b5"},
    "mermaid_lint.py": {"4c989b69ebe77bfd"},
    "obsidian_sync.py": {"bd9fd4db47a0e893", "631917da85518bc9"},
    "sys_git_verify.py": {"d0f393faab775382"},
    "system_layout.py": {"937aba2ff5ed4074"},
    "tool_sdk.py": {"59eb658d83893280", "1f72e9be2cc4303e"},
    "usecase_store.py": {"0ccfcab08b6723c9"},
    "volume_git.py": {"7e4c5a863ab3305a", "0c4e415a6c5290d4", "1501a0afb52a75e1"},
    "workbench.py": {"f65a9365fab55924", "3bdbb38aeb124a7d"},
}


def _is_dir_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    if os.name == "nt":
        isj = getattr(os.path, "isjunction", None)
        if callable(isj):
            try:
                if isj(path):
                    return True
            except OSError:
                pass
        try:
            if bool(getattr(os.lstat(path), "st_file_attributes", 0) & _FILE_ATTR_REPARSE):
                return True
        except OSError:
            pass
    return False


def _decode_native_bytes(raw: Any) -> str:
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    for enc in ("utf-8", "oem", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _read_dir_link(path: Path) -> str:
    try:
        raw = os.readlink(path)
    except OSError:
        return ""
    for pref in ("\\\\?\\", "\\??\\"):
        if raw.startswith(pref):
            raw = raw[len(pref):]
            break
    return raw.replace("\\", "/")


def _remove_dir_link(path: Path) -> None:
    if os.name == "nt" and _is_dir_link(path):
        isj = getattr(os.path, "isjunction", None)
        if path.is_dir() or (callable(isj) and isj(path)):
            os.rmdir(path)
            return
        try:
            path.unlink()
            return
        except PermissionError:
            os.rmdir(path)
            return
    path.unlink()


def _rename_with_retry(src: Path, dst: Path, *, attempts: int = 12, delay: float = 0.05) -> None:
    for attempt in range(attempts):
        try:
            src.rename(dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt + 1 >= attempts:
                raise
            time.sleep(min(delay * (attempt + 1), 0.5))


def _create_dir_link(link_path: Path, target_rel: Path, target_abs: Path) -> str:
    try:
        link_path.symlink_to(target_rel, target_is_directory=True)
        return "symlink"
    except OSError:
        if os.name != "nt":
            raise
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link_path), str(target_abs)], capture_output=True, timeout=15, check=False)
        if proc.returncode != 0 or not _is_dir_link(link_path):
            raise OSError(f"mklink /J 失败：{_decode_native_bytes(proc.stderr or proc.stdout).strip()}")
        return "junction"


def _collect_stock_catalog_shas(substrate_dir: Path, ws_root: Path) -> Dict[str, Set[str]]:
    out: Dict[str, Set[str]] = {k: set(v) for k, v in _BASELINE_CATALOG_SHAS.items()}
    cat_dir = substrate_dir / "tool-catalog"
    if cat_dir.is_dir():
        for fp in sorted(cat_dir.glob("*.py")):
            if fp.is_file() and not fp.is_symlink():
                out.setdefault(fp.name, set()).add(sha256_16(fp.read_bytes()))
    arch_dir = (ws_root / "GewuSpace/packages/archive") if (ws_root / "GewuSpace").is_dir() else (ws_root / "packages/archive")
    if arch_dir.is_dir() and not arch_dir.is_symlink():
        for zp in sorted(arch_dir.glob("GewuForge-v*.zip")):
            if not zp.is_file() or zp.is_symlink() or not zipfile.is_zipfile(zp):
                continue
            try:
                with zipfile.ZipFile(zp, "r") as zf:
                    if "RELEASE-MANIFEST.json" in zf.namelist():
                        files = json.loads(zf.read("RELEASE-MANIFEST.json").decode("utf-8")).get("files") or {}
                        if isinstance(files, dict):
                            for rk, rv in files.items():
                                if isinstance(rk, str) and rk.startswith("substrate/tool-catalog/") and rk.endswith(".py") and isinstance(rv, str) and len(rv) >= 16:
                                    out.setdefault(PurePosixPath(rk).name, set()).add(rv[:16])
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
                continue
    return out


def _resolve_configured_vbase(ws_dir: Path, domain_id: str = "") -> Path:
    emap = os.environ.get("GEWU_VOLUME_MAP", "").strip()
    if emap:
        try:
            mp = json.loads(emap)
        except json.JSONDecodeError as exc:
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", f"GEWU_VOLUME_MAP 不是合法 JSON，拒绝回退默认卷：{exc}", halt=True) from exc
        if not isinstance(mp, dict):
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", "GEWU_VOLUME_MAP 须为 JSON 对象，拒绝回退默认卷", halt=True)
        if (domain_id and domain_id in mp) or "*" in mp:
            rv = mp.get(domain_id) if (domain_id and domain_id in mp) else mp["*"]
            if not isinstance(rv, str) or not rv.strip():
                raise KernelError("E_VOLUMES_CONFIG_CORRUPT", "GEWU_VOLUME_MAP 映射路径不能为空", halt=True)
            ep = Path(rv.strip()) if Path(rv.strip()).is_absolute() else (ws_dir / rv.strip())
            return _check_vbase_path(ws_dir, ep, "GEWU_VOLUME_MAP 数据卷根目录")
    cf = ws_dir / ".runtime/volumes-config.json"
    if cf.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", ".runtime/volumes-config.json 禁止符号链接", halt=True)
    if cf.exists():
        if not cf.is_file():
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", ".runtime/volumes-config.json 须为普通文件", halt=True)
        try:
            cfg_v = json.loads(cf.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", f".runtime/volumes-config.json 损坏，拒绝回退默认卷：{exc}", halt=True) from exc
        if not isinstance(cfg_v, dict):
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", ".runtime/volumes-config.json 顶层须为 JSON 对象", halt=True)
        raw_vd = cfg_v.get("volumes_dir")
        if raw_vd is not None and not isinstance(raw_vd, str):
            raise KernelError("E_VOLUMES_CONFIG_CORRUPT", ".runtime/volumes-config.json 字段 volumes_dir 须为字符串", halt=True)
        vd = str(raw_vd or "").strip()
        if vd:
            vp = Path(vd) if Path(vd).is_absolute() else (ws_dir / vd)
            return _check_vbase_path(ws_dir, vp, "配置的数据卷根目录")
    return ws_dir / "volumes"
_DICT_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_SCRIPT_STEM_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}(?:\.py)?$")
_SCOPE_PREFIX_RE = re.compile(r"^[A-Z][A-Za-z0-9_-]{0,15}$")
_VALID_ID_MODES = frozenset({"compact_hash", "yymm_hash", "sequential"})
_CLEANROOM_SKIP_NAMES = frozenset({"__pycache__", ".DS_Store", ".venv", ".local", ".runtime", ".git", ".obsidian", ".env", "trial_data"})

DOMAIN_LAUNCHER_STUB = """#!/usr/bin/env python3
import os, subprocess, sys
from pathlib import Path

here = Path(__file__).resolve().parent
ws = here.parent
gw = ws / "gewu"
if gw.is_file():
    raise SystemExit(subprocess.call([sys.executable, "-I", "-X", "utf8", "-B", str(gw), here.name, *sys.argv[1:]]))
cli = here / "runtime/kernel/cli.py"
env = dict(os.environ, GEWU_CARTRIDGE_PATH=str(here), GEWU_WORKSPACE_ROOT=str(ws))
raise SystemExit(subprocess.call([sys.executable, "-I", "-X", "utf8", "-B", str(cli), *sys.argv[1:]], env=env))
"""


def _load_local_module(mod_name: str, py_path: Path) -> Any:
    import importlib.machinery

    spec = importlib.util.spec_from_file_location(mod_name, str(py_path))
    if spec is None or spec.loader is None:
        loader = importlib.machinery.SourceFileLoader(mod_name, str(py_path))
        spec = importlib.util.spec_from_loader(mod_name, loader)
    if spec is None or spec.loader is None:
        raise KernelError("E_MODULE_LOAD_FAILED", f"无法加载模块：{py_path.name}", halt=True)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pycache_args(cache_dir: Path) -> List[str]:
    """Bytecode cache outside source trees (keeps sealed runtime/ & cleanroom stages free of __pycache__)."""
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ["-B"]
    return ["-X", f"pycache_prefix={cache_dir}"]


def _style_module(forge_root: Path) -> Any:
    cand = forge_root / "tools/md_style.py"
    if not cand.is_file():
        cand = forge_root / "substrate/tool-catalog/md_style.py"
    return _load_local_module("forge_md_style", cand)


def _tool_linter_module(forge_root: Path) -> Any:
    return _load_local_module("forge_tool_linter", forge_root / "workshop/tool_linter.py")


def _naming_linter_module(forge_root: Path) -> Any:
    return _load_local_module("forge_naming_linter", forge_root / "workshop/naming_linter.py")


def _std_skill_name(cli_alias: str, sk_key: str) -> str:
    al = str(cli_alias or "").strip().lower()
    sk = str(sk_key or "").strip().lower()
    if sk == "trial" and al == "trial":
        return f"{al}-walkthrough"
    return f"{al}-{sk}"


def _assert_naming_clarity(runtime: Any, pkg_dir: Path, *, context: str) -> Dict[str, Any]:
    nmod = _naming_linter_module(runtime.domain_root)
    nrep = nmod.lint_domain_naming(pkg_dir, workspace_root=runtime.workspace_root)
    if not nrep["ok"]:
        raise KernelError(
            "E_NAMING_CLARITY_FAILED",
            f"{context} 命名防混淆校验未通过：" + "; ".join(nrep["errors"][:5]),
            extra={"naming_errors": nrep["errors"], "naming_findings": nrep["findings"]},
        )
    return nrep


def _format_and_assert_markdown(style_mod: Any, text: str, label: str) -> str:
    norm = style_mod.normalize_text(text)
    issues = style_mod.check_text(norm, tier=1)
    if issues:
        raise KernelError(
            "E_STYLE_LINT_FAILED",
            f"生成文档 '{label}' 未通过 style 排版与去套话校验：{issues[0]}",
            extra={"file": label, "style_issues": issues},
        )
    return norm


def _assert_no_symlinks_in_tree(root_dir: Path, label: str) -> None:
    if root_dir.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", f"{label} 根目录禁止为符号链接", halt=True)
    if not root_dir.is_dir():
        return
    for cur, dirnames, filenames in os.walk(root_dir, followlinks=False):
        cur_p = Path(cur)
        for name in [*dirnames, *filenames]:
            cand = cur_p / name
            if cand.is_symlink():
                rel = cand.relative_to(root_dir).as_posix()
                raise KernelError("E_SYMLINK_REFUSED", f"{label} 内禁止包含符号链接：'{rel}'", halt=True)


def _ignore_cleanroom(_d: str, names: List[str]) -> Set[str]:
    return {
        n for n in names
        if n in _CLEANROOM_SKIP_NAMES or n.startswith(".") or n.endswith((".pyc", ".pyo"))
    }


def _write_stage_text(path: Path, content: str, *, mode: int = 0o644) -> None:
    """Fast write inside an uncommitted staging tree (committed atomically via final state/rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.replace("\r\n", "\n").encode("utf-8"))
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _is_sealed_runtime_current(substrate_dir: Path, target_domain_dir: Path, domain_id: str) -> bool:
    """Return True iff target_domain_dir/runtime already matches substrate/kernel hashes with zero drift or symlinks."""
    rt_dir = target_domain_dir / "runtime"
    src_kernel = substrate_dir / "kernel"
    mp = rt_dir / "substrate-manifest.json"
    if (
        not src_kernel.is_dir()
        or not rt_dir.is_dir()
        or not mp.is_file()
        or target_domain_dir.is_symlink()
        or rt_dir.is_symlink()
        or mp.is_symlink()
    ):
        return False
    ver_file = substrate_dir / "VERSION"
    expected_ver = ver_file.read_text("utf-8").strip() if ver_file.is_file() else "2.0.0"
    try:
        mf = json.loads(mp.read_text("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(mf, dict):
        return False
    if str(mf.get("substrate_version") or "") != expected_ver or str(mf.get("domain_id") or "") != domain_id:
        return False
    fmap = mf.get("files")
    if not isinstance(fmap, dict) or not fmap:
        return False
    expected_files: Dict[str, str] = {}
    for py_f in sorted(src_kernel.glob("*.py")):
        if py_f.is_symlink() or not py_f.is_file():
            return False
        expected_files[f"kernel/{py_f.name}"] = sha256_16(py_f.read_bytes())
    if set(fmap.keys()) != set(expected_files.keys()):
        return False
    for rel_k, exp_h in expected_files.items():
        if str(fmap.get(rel_k) or "")[:16] != exp_h:
            return False
        dst_f = rt_dir / rel_k
        if not dst_f.is_file() or dst_f.is_symlink():
            return False
        try:
            if sha256_16(dst_f.read_bytes()) != exp_h:
                return False
        except OSError:
            return False
    for entry in rt_dir.rglob("*"):
        rrel = entry.relative_to(rt_dir)
        if rrel.as_posix() == "substrate-manifest.json":
            continue
        if entry.is_symlink():
            return False
        if entry.is_dir():
            continue
        if "__pycache__" in rrel.parts or entry.suffix in (".pyc", ".pyo"):
            return False
        if rrel.as_posix() not in expected_files:
            return False
    return True


def inject_sealed_runtime(
    substrate_dir: Path,
    target_domain_dir: Path,
    domain_cfg: Mapping[str, Any],
    *,
    post_swap_verify: Optional[Callable[[], None]] = None,
) -> Dict[str, Any]:
    ver_file = substrate_dir / "VERSION"
    substrate_version = ver_file.read_text("utf-8").strip() if ver_file.is_file() else "2.0.0"
    src_kernel = substrate_dir / "kernel"
    if not src_kernel.is_dir():
        raise KernelError("E_SUBSTRATE_INCOMPLETE", "GewuForge/substrate/ 缺少单层 kernel 母本目录", halt=True)
    if target_domain_dir.is_symlink() or (target_domain_dir / "runtime").is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", "目标域或 runtime 目录禁止为符号链接", halt=True)

    target_domain_dir.mkdir(parents=True, exist_ok=True)
    stage_rt = Path(tempfile.mkdtemp(prefix=".rt-stage-", dir=str(target_domain_dir)))
    try:
        dst_kernel = stage_rt / "kernel"
        dst_kernel.mkdir(parents=True, exist_ok=True)
        files_sha16: Dict[str, str] = {}
        for py_f in sorted(src_kernel.glob("*.py")):
            dst_f = dst_kernel / py_f.name
            shutil.copy2(py_f, dst_f)
            os.chmod(dst_f, 0o644)
            rel = dst_f.relative_to(stage_rt).as_posix()
            files_sha16[rel] = sha256_16(dst_f.read_bytes())

        did_str = str(domain_cfg.get("domain_id") or target_domain_dir.name)
        fw_files_sha16 = sha256_16(json.dumps(files_sha16, sort_keys=True))
        inj_ts = utc_now_iso()
        for old_mf_p in (
            target_domain_dir / "runtime/substrate-manifest.json",
            substrate_dir.parent.parent / did_str / "runtime/substrate-manifest.json",
        ):
            if old_mf_p.is_file() and not old_mf_p.is_symlink():
                try:
                    old_mf = json.loads(old_mf_p.read_text("utf-8-sig"))
                    if (
                        isinstance(old_mf, dict)
                        and str(old_mf.get("substrate_version") or "") == substrate_version
                        and str(old_mf.get("domain_id") or "") == did_str
                        and old_mf.get("files") == files_sha16
                        and str(old_mf.get("injected_at") or "").strip()
                    ):
                        inj_ts = str(old_mf["injected_at"]).strip()
                        break
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    pass
        manifest = {
            "schema": "gewu.substrate-manifest/v2",
            "substrate_version": substrate_version,
            "domain_id": did_str,
            "hash_bits": 64,
            "injected_at": inj_ts,
            "files": files_sha16,
        }
        mp = stage_rt / "substrate-manifest.json"
        mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(mp, 0o644)

        ws_parent = target_domain_dir.parent
        sdir_up = ws_parent / "GewuSpace"
        if sdir_up.is_symlink():
            raise KernelError("E_REGISTRY_CORRUPT", "GewuSpace 目录禁止为符号链接", halt=True)
        if sdir_up.is_dir():
            if (sdir_up / "packages").is_symlink():
                raise KernelError("E_REGISTRY_CORRUPT", "GewuSpace/packages 目录禁止为符号链接", halt=True)
            reg_path, reg_lbl = sdir_up / "packages/registry.json", "GewuSpace/packages/registry.json"
        else:
            reg_path, reg_lbl = ws_parent / "packages/registry.json", "packages/registry.json"
        pkg_lock_p = reg_path.parent / ".pkg.lock"
        has_ws_reg = reg_path.exists() or reg_path.is_symlink()
        dom_lock_ctx = file_lock(ws_parent / ".runtime/locks" / f"upgrade-{did_str}.lock") if has_ws_reg else nullcontext()

        def _read_checked_registry() -> Dict[str, Any]:
            if reg_path.is_symlink():
                raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 禁止为符号链接", halt=True)
            if not reg_path.is_file():
                raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 须为普通文件", halt=True)
            try:
                parsed_r = json.loads(reg_path.read_text("utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 损坏或无法解析，已拒绝升级：{exc}", halt=True) from exc
            if not isinstance(parsed_r, dict) or not isinstance(parsed_r.get("domains"), dict):
                raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 结构非法（缺少 domains 对象）", halt=True)
            return parsed_r

        with dom_lock_ctx:
            if has_ws_reg:
                with file_lock(pkg_lock_p):
                    _read_checked_registry()
            final_rt = target_domain_dir / "runtime"
            leftover_swaps = sorted(
                p.name
                for p in target_domain_dir.iterdir()
                if p.name == ".runtime-old-swap" or p.name.startswith(".runtime-old-swap-")
            )
            if leftover_swaps:
                raise KernelError(
                    "E_UPGRADE_RECOVERY_REQUIRED",
                    f"检测到未清理的遗留固件回滚备份（{', '.join(leftover_swaps[:3])}），为避免覆盖唯一旧版副本已中止升级，请先人工核对并恢复",
                    halt=True,
                    extra={"preserved_swap_dirs": leftover_swaps},
                )
            old_backup: Optional[Path] = None
            if final_rt.exists():
                ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(3)
                old_backup = target_domain_dir / f".runtime-old-swap-{ts_tag}"
                _rename_with_retry(final_rt, old_backup)
            can_remove_backup = False
            prev_dom_entry: Optional[Dict[str, Any]] = None
            reg_mutated = False
            try:
                _rename_with_retry(stage_rt, final_rt)
                if reg_path.exists():
                    with file_lock(pkg_lock_p):
                        live_reg = _read_checked_registry()
                        if did_str in live_reg["domains"] and isinstance(live_reg["domains"][did_str], dict):
                            raw_before = reg_path.read_text("utf-8")
                            prev_dom_entry = json.loads(json.dumps(live_reg["domains"][did_str]))
                            bak_reg = ws_parent / ".runtime/pkg-registry.json.bak"
                            if not bak_reg.is_symlink() and not bak_reg.parent.is_symlink():
                                atomic_write_text(bak_reg, raw_before)
                            prev_fw_reg = str(live_reg["domains"][did_str].get("firmware_files_sha16") or "").strip()
                            live_reg["domains"][did_str]["substrate_version"] = substrate_version
                            live_reg["domains"][did_str]["firmware_files_sha16"] = fw_files_sha16
                            if prev_fw_reg and prev_fw_reg != fw_files_sha16:
                                live_reg["domains"][did_str].setdefault("base_release_firmware_sha16", prev_fw_reg)
                                live_reg["domains"][did_str]["substrate_upgraded_at"] = utc_now_iso()
                            atomic_write_text(reg_path, json.dumps(live_reg, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
                            reg_mutated = True
                            ver_reg = _read_checked_registry()
                            ver_ent = ver_reg["domains"].get(did_str) or {}
                            if ver_ent.get("firmware_files_sha16") != fw_files_sha16 or ver_ent.get("substrate_version") != substrate_version:
                                raise KernelError("E_REGISTRY_CORRUPT", f"{reg_lbl} 写入后回读校验不一致（domain={did_str}）", halt=True)
                if post_swap_verify is not None:
                    post_swap_verify()
                can_remove_backup = True
            except BaseException as exc:
                if reg_mutated and prev_dom_entry is not None and reg_path.exists() and not reg_path.is_symlink():
                    try:
                        with file_lock(pkg_lock_p):
                            rb_reg = _read_checked_registry()
                            rb_reg["domains"][did_str] = prev_dom_entry
                            atomic_write_text(reg_path, json.dumps(rb_reg, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
                    except BaseException:
                        pass
                if old_backup is not None and old_backup.exists():
                    if final_rt.exists():
                        shutil.rmtree(final_rt, ignore_errors=True)
                    if not final_rt.exists():
                        try:
                            _rename_with_retry(old_backup, final_rt)
                        except BaseException as rb_exc:
                            raise KernelError(
                                "E_UPGRADE_ROLLBACK_FAILED",
                                f"固件切换失败（{exc}）且自动回滚重命名异常（{rb_exc}）；唯一旧版备份已完整保留于 {old_backup.name}",
                                halt=True,
                                extra={"preserved_swap_dir": old_backup.name},
                            ) from rb_exc
                raise
            finally:
                if can_remove_backup and old_backup and old_backup.exists():
                    shutil.rmtree(old_backup, ignore_errors=True)
            return manifest
    finally:
        if stage_rt.exists():
            shutil.rmtree(stage_rt, ignore_errors=True)


def _parse_opts(argv: Sequence[str], allowed: Set[str], cmd_name: str) -> Dict[str, Any]:
    opts: Dict[str, Any] = {}
    bool_flags = {"--compact", "--pack-only", "--diagnose", "--run-trial", "--run-certify", "--overwrite", "--overwrite-content", "--sync-catalog-tools", "--keep-domain-skill", "--from-online", "--reset-data", "--purge-trial-data", "--all", "--all-domains", "--allow-shadow", "--self", "--space", "--require-sealed", "--adopt-online", "--use-release", "--check-drift", "-h", "--help"}
    i = 0
    while i < len(argv):
        tok = argv[i]
        flag, val, has_val = (tok.split("=", 1)[0], tok.split("=", 1)[1], True) if ("=" in tok and tok.startswith("--")) else (tok, "", False)
        if flag not in allowed:
            raise KernelError("E_UNKNOWN_FLAG", f"未知工坊参数 '{flag}'", recovery=["forge", cmd_name, "--help"])
        if flag in bool_flags:
            opts[flag.lstrip("-").replace("-", "_")] = (val.strip().lower() not in ("0", "false", "no", "off")) if has_val else True
            i += 1
            continue
        if has_val:
            opts[flag.lstrip("-").replace("-", "_")] = val
            i += 1
        else:
            if i + 1 >= len(argv):
                raise KernelError("E_MISSING_FLAG_VALUE", f"参数 '{flag}' 缺少取值")
            opts[flag.lstrip("-").replace("-", "_")] = argv[i + 1]
            i += 2
    return opts


def _derive_alias(target_domain: str, explicit_alias: Optional[str]) -> str:
    if explicit_alias:
        return explicit_alias.strip().lower()
    if target_domain.startswith("Gewu") and len(target_domain) > 4:
        return target_domain[4:].lower()
    return re.sub(r"[^a-z0-9_-]", "-", target_domain.lower()).strip("-")


def _forge_objects_module(domain_root: Path) -> Any:
    return _load_local_module("forge_objects_mod", domain_root / "workshop/forge_objects.py")


def _forge_scope_for_target(
    target_domain: str,
    explicit_scope: Optional[str],
    *,
    runtime: Any = None,
    rehearsal: Optional[str] = None,
) -> str:
    if runtime is not None:
        return _forge_objects_module(runtime.domain_root).resolve_forge_scope_id(
            runtime, target_domain, explicit_scope, rehearsal=rehearsal
        )
    return explicit_scope.strip() if explicit_scope else target_domain


def _hash_domain_owned_files(domain_dir: Path) -> Dict[str, str]:
    digests: Dict[str, str] = {}
    for p in sorted(domain_dir.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(domain_dir).as_posix()
        if rel.startswith("runtime/") or rel.startswith(".") or "__pycache__" in rel:
            continue
        digests[rel] = sha256_16(p.read_bytes())
    return digests


def _compute_candidate_sha16(pkg_dir: Path, substrate_dir: Path) -> Tuple[str, str, Dict[str, str]]:
    ver_f = substrate_dir / "VERSION"
    sub_ver = ver_f.read_text("utf-8").strip() if ver_f.is_file() else "2.0.0"
    owned: Dict[str, str] = {}
    for p in sorted(pkg_dir.rglob("*")):
        rparts = p.relative_to(pkg_dir).parts
        rel = p.relative_to(pkg_dir).as_posix()
        if not rparts or rel == "gewu" or rel.startswith(("runtime/", "trial_data/")) or "__pycache__" in rparts or any(pt.startswith(".") for pt in rparts):
            continue
        if p.is_symlink():
            owned[rel] = "symlink:" + sha256_16(os.readlink(p))
        elif p.is_file():
            owned[rel] = sha256_16(p.read_bytes())
    kernel_map: Dict[str, str] = {}
    for p in sorted((substrate_dir / "kernel").rglob("*")):
        rrel = p.relative_to(substrate_dir / "kernel")
        if "__pycache__" in rrel.parts or p.is_dir():
            continue
        if p.is_symlink() or p.suffix != ".py":
            raise KernelError("E_FIRMWARE_TAMPERED", f"substrate/kernel/ 禁止符号链接或非 .py 文件：{rrel.as_posix()}", halt=True)
        kernel_map[rrel.as_posix()] = sha256_16(p.read_bytes())
    cand_sha16 = sha256_16(json.dumps({"substrate_version": sub_ver, "kernel": kernel_map, "domain_owned": owned}, ensure_ascii=False, sort_keys=True))
    return cand_sha16, sub_ver, owned


_SCOPE_WS_ROOTS: Dict[str, Path] = {}
_WORKSPACE_SEAL_KEY_REL = ".runtime/forge-seal.key"


def _open_forge_volume(runtime: Any, forge_scope: str, rehearsal: Optional[str]) -> Tuple[IDStore, GateEngine, Path]:
    _, scope_root, scope_id, _ = resolve_volume_and_scope(runtime.workspace_root, runtime.cfg, forge_scope, rehearsal=rehearsal, mount_mode="rw")
    store = IDStore(runtime.cfg, scope_root, scope_id, mount_mode="rw")
    store.ensure_scope_dirs()
    for pdir in ("00-index", "G01-discussion", "G02-mof", "G03-sandbox", "G04-releases", "G05-publish", "M01-decision", "M02-workbench"):
        (scope_root / pdir).mkdir(parents=True, exist_ok=True)
    _SCOPE_WS_ROOTS[str(scope_root.resolve())] = Path(runtime.workspace_root).resolve()
    return store, GateEngine(runtime.domain_root, store), scope_root


def _validate_sandbox_id(raw: Any) -> str:
    s = str(raw if raw is not None else "").strip()
    if not re.fullmatch(r"\d{2,3}", s):
        raise KernelError("E_INVALID_SANDBOX_ID", f"沙盘轮次编号须为 2~3 位数字（如 01、02，当前：{s!r}）")
    return s


def _resolve_sandbox_dir(scope_root: Path, sb_id: str) -> Path:
    sid = _validate_sandbox_id(sb_id)
    sb_root = scope_root / "G03-sandbox"
    sb_root.mkdir(parents=True, exist_ok=True)
    cand = sb_root / sid
    if cand.is_symlink() or cand.resolve().parent != sb_root.resolve():
        raise KernelError("E_INVALID_SANDBOX_ID", f"沙盘路径越界或禁止符号链接：{sid!r}", halt=True)
    return cand


def _next_sandbox_id(scope_root: Path, requested: Optional[str]) -> str:
    sb_root = scope_root / "G03-sandbox"
    if requested is not None:
        return _validate_sandbox_id(requested)
    nums = [int(p.name) for p in sb_root.iterdir() if p.is_dir() and re.fullmatch(r"\d{2,3}", p.name)] if sb_root.is_dir() else []
    return f"{(max(nums) if nums else 0) + 1:02d}"


_SANDBOX_STATE_FILE = ".sandbox-state.json"
_SANDBOX_SEAL_KEY_REL = "S10-system/tmp/.sb-seal.key"


def _extract_sb_id_for_seal(sb_dir: Path) -> str:
    nm = sb_dir.name
    if re.fullmatch(r"\d{2,3}", nm):
        return nm
    m_st = re.match(r"^\.sb-stage-(\d{2,3})-", nm)
    return m_st.group(1) if m_st else ""


def _resolve_ws_root_for_scope(scope_root: Path) -> Optional[Path]:
    sr_res = scope_root.resolve()
    mapped = _SCOPE_WS_ROOTS.get(str(sr_res))
    if mapped is not None:
        return mapped
    if sr_res.parent.name == "GewuForge-data" and sr_res.parent.parent.name == "volumes":
        return sr_res.parent.parent.parent.resolve()
    if sr_res.parent.name == "_rehearsals" and sr_res.parent.parent.name == "GewuForge-data" and sr_res.parent.parent.parent.name == "volumes":
        return sr_res.parent.parent.parent.parent.resolve()
    env_ws = str(os.environ.get("GEWU_WORKSPACE_ROOT") or "").strip()
    if env_ws:
        return Path(env_ws).resolve()
    return None


def get_or_create_workspace_seal_key(ws_root: Path) -> str:
    ws = ws_root.resolve()
    rt_dir = ws / ".runtime"
    if rt_dir.exists() and is_link_or_junction(rt_dir):
        raise KernelError("E_SYMLINK_REFUSED", ".runtime 目录禁止为符号链接", halt=True)
    rt_dir.mkdir(parents=True, exist_ok=True)
    key_p = ws / _WORKSPACE_SEAL_KEY_REL
    if key_p.exists() and is_link_or_junction(key_p):
        raise KernelError("E_SYMLINK_REFUSED", "工作区防伪密钥文件 .runtime/forge-seal.key 禁止为符号链接", halt=True)
    if key_p.is_file():
        existing_k = key_p.read_text("utf-8", errors="ignore").strip()
        if re.fullmatch(r"[0-9a-f]{32,64}", existing_k):
            return existing_k
    fresh_k = secrets.token_hex(32)
    atomic_write_text(key_p, fresh_k + "\n", mode=0o600)
    try:
        os.chmod(key_p, 0o600)
    except OSError:
        pass
    return fresh_k


def compute_trial_mount_seal(
    seal_key: str,
    *,
    domain_id: str,
    cli_alias: str,
    forge_scope: str,
    sandbox_id: str,
    firmware_files_sha16: str,
    shadowing_online: bool,
) -> str:
    import hmac as _hmac
    msg = f"trial-mount/v1:{domain_id}:{cli_alias.lower()}:{forge_scope}:{sandbox_id}:{firmware_files_sha16}:{'1' if shadowing_online else '0'}"
    return _hmac.new(seal_key.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()


def _get_or_create_sandbox_seal_key(scope_root: Path, *, ws_root: Optional[Path] = None) -> str:
    ws = ws_root.resolve() if ws_root is not None else _resolve_ws_root_for_scope(scope_root)
    if ws is not None:
        return get_or_create_workspace_seal_key(ws)
    key_p = scope_root / _SANDBOX_SEAL_KEY_REL
    key_p.parent.mkdir(parents=True, exist_ok=True)
    if is_link_or_junction(key_p):
        raise KernelError("E_SYMLINK_REFUSED", "沙盘防伪密钥文件禁止为符号链接", halt=True)
    if key_p.is_file():
        existing_k = key_p.read_text("utf-8", errors="ignore").strip()
        if re.fullmatch(r"[0-9a-f]{32,64}", existing_k):
            return existing_k
    fresh_k = secrets.token_hex(32)
    atomic_write_text(key_p, fresh_k + "\n", mode=0o600)
    try:
        os.chmod(key_p, 0o600)
    except OSError:
        pass
    return fresh_k


def _candidate_seal_keys_for_scope(scope_root: Path, *, ws_root: Optional[Path] = None) -> List[str]:
    keys: List[str] = []
    ws = ws_root.resolve() if ws_root is not None else _resolve_ws_root_for_scope(scope_root)
    if ws is not None:
        rt_dir = ws / ".runtime"
        ws_kp = ws / _WORKSPACE_SEAL_KEY_REL
        if (rt_dir.exists() and is_link_or_junction(rt_dir)) or (ws_kp.exists() and is_link_or_junction(ws_kp)):
            raise KernelError("E_SYMLINK_REFUSED", "工作区防伪密钥路径禁止符号链接", halt=True)
        if ws_kp.is_file():
            wk = ws_kp.read_text("utf-8", errors="ignore").strip()
            if re.fullmatch(r"[0-9a-f]{32,64}", wk):
                keys.append(wk)
    leg_kp = scope_root / _SANDBOX_SEAL_KEY_REL
    if leg_kp.exists() and is_link_or_junction(leg_kp):
        raise KernelError("E_SYMLINK_REFUSED", "沙盘防伪密钥路径禁止符号链接", halt=True)
    if leg_kp.is_file():
        lk = leg_kp.read_text("utf-8", errors="ignore").strip()
        if re.fullmatch(r"[0-9a-f]{32,64}", lk) and lk not in keys:
            keys.append(lk)
    return keys


def _write_sandbox_state(sb_dir: Path, state: str, *, target_domain: str = "", reason: str = "") -> None:
    payload: Dict[str, Any] = {"state": state, "updated_at": utc_now_iso()}
    if target_domain:
        payload["target_domain"] = target_domain
    if reason:
        payload["reason"] = reason[:200]
    sb_id = _extract_sb_id_for_seal(sb_dir)
    if sb_id and sb_dir.parent.name in ("G03-sandbox", "30-sandbox"):
        nonce = secrets.token_hex(8)
        skey = _get_or_create_sandbox_seal_key(sb_dir.parent.parent)
        payload["sandbox_id"] = sb_id
        payload["nonce"] = nonce
        payload["assembly_token"] = sha256_16(f"{skey}:{sb_id}:{state}:{target_domain}:{nonce}")
    atomic_write_text(sb_dir / _SANDBOX_STATE_FILE, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _verify_sandbox_provenance(scope_root: Path, sb_dir: Path, sb_id: str, target_domain: str) -> None:
    sf = sb_dir / _SANDBOX_STATE_FILE
    if is_link_or_junction(sf):
        raise KernelError("E_SYMLINK_REFUSED", f"沙盘 G03-sandbox/{sb_id} 状态文件禁止符号链接", halt=True)
    cand_keys = _candidate_seal_keys_for_scope(scope_root)
    ok_prov = False
    if sf.is_file() and cand_keys:
        try:
            obj = json.loads(sf.read_text("utf-8"))
            if isinstance(obj, dict) and str(obj.get("state") or "") == "ready":
                nonce = str(obj.get("nonce") or "").strip()
                tok = str(obj.get("assembly_token") or "").strip()
                td = str(obj.get("target_domain") or "").strip()
                if nonce and re.fullmatch(r"[0-9a-f]{16}", tok) and (not td or td == target_domain):
                    ok_prov = any(tok == sha256_16(f"{skey}:{sb_id}:ready:{td}:{nonce}") for skey in cand_keys)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            ok_prov = False
    if not ok_prov:
        raise KernelError(
            "E_FORGED_SANDBOX_STATE",
            f"沙盘 G03-sandbox/{sb_id} 缺少受管工坊签发的装配防伪令牌或状态文件被手改伪造，拒绝试车或定版；请通过 forge draft（含 --from-online）或 forge optimize 生成受管沙盘",
            recovery=["forge", "draft", "--target", target_domain, "--from-online"],
        )


def _sandbox_state(sb_dir: Path) -> str:
    if not sb_dir.is_dir() or sb_dir.is_symlink():
        return "missing"
    sf = sb_dir / _SANDBOX_STATE_FILE
    if sf.is_symlink():
        return "failed"
    if sf.is_file():
        try:
            obj = json.loads(sf.read_text("utf-8"))
            st = str(obj.get("state") or "").strip().lower() if isinstance(obj, dict) else ""
            if st in ("assembling", "ready", "failed"):
                return st
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return "failed"
        return "failed"
    # Backward compatibility for pre-existing sandboxes without state file: require complete README + domain contract
    pkg = sb_dir / "domain_pkg"
    if (sb_dir / "README.md").is_file() and ((pkg / "DOMAIN.md").is_file() or (pkg / "domain.yaml").is_file()):
        return "ready"
    return "incomplete"


def _read_sandbox_domain_id(pkg_dir: Path) -> str:
    dmd = pkg_dir / "DOMAIN.md"
    if dmd.is_file() and not dmd.is_symlink():
        m = re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', dmd.read_text("utf-8", errors="ignore")[:2048], re.M)
        if m:
            return m.group(1)
    dy = pkg_dir / "domain.yaml"
    if dy.is_file() and not dy.is_symlink():
        m = re.search(r'^domain_id:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*$', dy.read_text("utf-8", errors="ignore")[:2048], re.M)
        if m:
            return m.group(1)
    return ""


def _assert_scope_single_target(store: IDStore, scope_root: Path, target_domain: str, *, skip_sandbox: str = "") -> None:
    """Enforce kernel-04 §2.1: one Forge engineering scope binds strictly to one target domain."""
    cards = store.scan_cards()
    for c in sorted(cards.values(), key=lambda x: x.id):
        if c.status in COLD_STATUSES:
            continue
        td = str(c.meta.get("target_domain") or "").strip()
        if td and td != target_domain:
            raise KernelError(
                "E_SCOPE_TARGET_CONFLICT",
                f"造域工程卷作用域 '{store.scope_id}' 已绑定活跃目标域 '{td}'（卡片 {c.id}），禁止与 '{target_domain}' 共用同一作用域；请为 '{target_domain}' 使用独立 --scope",
                blame_ids=[c.id],
                extra={"scope": store.scope_id, "existing_target": td, "requested_target": target_domain},
            )
    sb_root = scope_root / "G03-sandbox"
    if sb_root.is_dir():
        for p in sorted(sb_root.iterdir()):
            if p.name == skip_sandbox:
                continue
            if p.is_dir() and not p.is_symlink() and re.fullmatch(r"\d{2,3}", p.name) and _sandbox_state(p) == "ready":
                sd = _read_sandbox_domain_id(p / "domain_pkg")
                if sd and sd != target_domain:
                    raise KernelError(
                        "E_SCOPE_TARGET_CONFLICT",
                        f"造域工程卷作用域 '{store.scope_id}' 的就绪沙盘 G03-sandbox/{p.name} 归属目标域 '{sd}'，禁止与 '{target_domain}' 混用同一作用域",
                        extra={"scope": store.scope_id, "sandbox_id": p.name, "existing_target": sd, "requested_target": target_domain},
                    )


def _assert_target_binding(
    target_domain: str,
    target_cfg: Mapping[str, Any],
    *,
    explicit_alias: Optional[str] = None,
    mof_card: Any = None,
    context: str = "",
) -> None:
    actual_did = str(target_cfg.get("domain_id") or "").strip()
    actual_alias = str(target_cfg.get("cli_alias") or "").strip()
    lbl = f"{context} " if context else ""
    if actual_did != target_domain:
        raise KernelError(
            "E_TARGET_SANDBOX_MISMATCH",
            f"{lbl}目标域名与域包内部 DOMAIN.md 不匹配（期望 target='{target_domain}'，实际 domain_id='{actual_did}'）",
            extra={"expected_target": target_domain, "actual_domain_id": actual_did, "actual_alias": actual_alias},
        )
    if explicit_alias is not None and str(explicit_alias).strip():
        exp_al = str(explicit_alias).strip().lower()
        if actual_alias.lower() != exp_al:
            raise KernelError(
                "E_TARGET_SANDBOX_MISMATCH",
                f"{lbl}显式 --alias '{exp_al}' 与域包内部 cli_alias '{actual_alias}' 不匹配",
                extra={"expected_alias": exp_al, "actual_alias": actual_alias, "target_domain": target_domain},
            )
    if mof_card is not None:
        mof_td = str(mof_card.meta.get("target_domain") or "").strip()
        if mof_td and mof_td != target_domain:
            raise KernelError(
                "E_TARGET_SANDBOX_MISMATCH",
                f"{lbl}活跃议案 {mof_card.id} 的 target_domain='{mof_td}' 与目标 '{target_domain}' 不匹配",
                blame_ids=[mof_card.id],
                extra={"expected_target": target_domain, "mof_target_domain": mof_td},
            )
        mof_al = str(mof_card.meta.get("target_alias") or "").strip()
        if mof_al and actual_alias and mof_al.lower() != actual_alias.lower():
            raise KernelError(
                "E_TARGET_SANDBOX_MISMATCH",
                f"{lbl}活跃议案 {mof_card.id} 的 target_alias='{mof_al}' 与域包内部 cli_alias='{actual_alias}' 不匹配",
                blame_ids=[mof_card.id],
                extra={"mof_target_alias": mof_al, "actual_alias": actual_alias},
            )


def _list_ready_sandboxes(scope_root: Path) -> List[str]:
    sb_root = scope_root / "G03-sandbox"
    if not sb_root.is_dir():
        return []
    return sorted(
        (p.name for p in sb_root.iterdir() if p.is_dir() and not p.is_symlink() and re.fullmatch(r"\d{2,3}", p.name) and _sandbox_state(p) == "ready"),
        key=lambda s: (int(s), s),
    )


def _latest_sandbox_id(scope_root: Path, requested: Optional[str]) -> str:
    if requested is not None:
        sid = _validate_sandbox_id(requested)
        sb_dir = _resolve_sandbox_dir(scope_root, sid)
        st = _sandbox_state(sb_dir)
        if sb_dir.exists() and st in ("assembling", "failed"):
            raise KernelError(
                "E_SANDBOX_INCOMPLETE",
                f"沙盘 G03-sandbox/{sid} 状态为 '{st}'（装配未完成或已失败），禁止作为执行或发布基准；请重新 draft/optimize 或选择已就绪沙盘",
                extra={"sandbox_id": sid, "sandbox_state": st},
            )
        return sid
    ready = _list_ready_sandboxes(scope_root)
    if ready:
        return ready[-1]
    sb_root = scope_root / "G03-sandbox"
    any_dirs = sorted((p.name for p in sb_root.iterdir() if p.is_dir() and re.fullmatch(r"\d{2,3}", p.name)), key=lambda s: (int(s), s)) if sb_root.is_dir() else []
    if any_dirs:
        raise KernelError(
            "E_SANDBOX_INCOMPLETE",
            f"工程卷 G03-sandbox/ 中不存在已就绪（ready）沙盘（残留目录：{', '.join(any_dirs)}），请重新执行 forge draft 或 forge optimize",
            extra={"incomplete_sandboxes": any_dirs},
        )
    raise KernelError("E_DRAFT_NOT_FOUND", "当前工程卷内尚无 G03-sandbox/XX 沙盘草案，请先执行 forge draft")


def _workshop_lock(scope_root: Path):
    return file_lock(scope_root / "S10-system/tmp/.workshop.lock")


def _reserve_sandbox_dir(
    scope_root: Path,
    requested: Optional[str],
    *,
    overwrite: bool = False,
    min_after: str = "",
    target_domain: str = "",
) -> Tuple[str, Path, Path, bool]:
    """Reserve sandbox id & workspace. Returns (sb_id, final_sb_dir, work_sb_dir, is_overwrite_staged)."""
    sb_root = scope_root / "G03-sandbox"
    sb_root.mkdir(parents=True, exist_ok=True)
    if requested is not None:
        sb_id = _validate_sandbox_id(requested)
        sb_dir = _resolve_sandbox_dir(scope_root, sb_id)
        if sb_dir.exists():
            if not overwrite:
                raise KernelError(
                    "E_SANDBOX_EXISTS",
                    f"沙盘 G03-sandbox/{sb_id} 已存在，为防止并发或误覆盖已拒绝写入；若确认重建请显式传入 --overwrite",
                    extra={"sandbox_id": sb_id},
                )
            stage_dir = Path(tempfile.mkdtemp(prefix=f".sb-stage-{sb_id}-", dir=str(sb_root)))
            _write_sandbox_state(stage_dir, "assembling", target_domain=target_domain)
            return sb_id, sb_dir, stage_dir, True
        sb_dir.mkdir(parents=True, exist_ok=False)
        _write_sandbox_state(sb_dir, "assembling", target_domain=target_domain)
        return sb_id, sb_dir, sb_dir, False
    sb_id = _next_sandbox_id(scope_root, None)
    if min_after and int(sb_id) <= int(min_after):
        sb_id = f"{int(min_after) + 1:02d}"
    for _ in range(1000):
        sb_dir = _resolve_sandbox_dir(scope_root, sb_id)
        try:
            sb_dir.mkdir(parents=True, exist_ok=False)
            _write_sandbox_state(sb_dir, "assembling", target_domain=target_domain)
            return sb_id, sb_dir, sb_dir, False
        except FileExistsError:
            sb_id = f"{int(sb_id) + 1:02d}"
    raise KernelError("E_SANDBOX_EXHAUSTED", "沙盘编号空间已满（超过 999 轮），请清理历史沙盘后重试", halt=True)


def _cleanup_failed_sandbox(final_sb_dir: Path, work_sb_dir: Path, *, is_overwrite: bool, target_domain: str = "", reason: str = "") -> None:
    if is_overwrite:
        if work_sb_dir.exists():
            shutil.rmtree(work_sb_dir, ignore_errors=True)
        return
    if final_sb_dir.exists():
        shutil.rmtree(final_sb_dir, ignore_errors=True)
        if final_sb_dir.exists():
            try:
                _write_sandbox_state(final_sb_dir, "failed", target_domain=target_domain, reason=reason)
            except OSError:
                pass


def _next_release_ver(scope_root: Path, target_domain: str = "", arch_parent: Optional[Path] = None) -> str:
    rel_root = scope_root / "G04-releases"
    nums = [int(p.name[1:]) for p in rel_root.iterdir() if p.is_dir() and re.fullmatch(r"v\d+", p.name)] if rel_root.is_dir() else []
    scan_dirs = [scope_root / "G05-publish"]
    if arch_parent is not None:
        scan_dirs.extend([arch_parent / "GewuSpace/packages/archive", arch_parent / "packages/archive"])
    if target_domain:
        pat = re.compile(rf"^{re.escape(target_domain)}-v(\d+)\.zip$")
        for pdir in scan_dirs:
            if pdir.is_dir():
                for zp in pdir.iterdir():
                    m = pat.fullmatch(zp.name)
                    if m:
                        nums.append(int(m.group(1)))
    return f"v{(max(nums) if nums else 0) + 1}"


def _place_file_no_overwrite(src: Path, dst: Path) -> None:
    if dst.exists() or dst.is_symlink():
        raise KernelError("E_RELEASE_EXISTS", f"发布归档 {dst.name} 已存在，拒绝覆盖历史发行包", halt=True)
    if os.name != "nt":
        try:
            os.chmod(src, 0o644)
        except OSError:
            pass
    try:
        os.link(src, dst)
        src.unlink()
        return
    except FileExistsError as exc:
        raise KernelError("E_RELEASE_EXISTS", f"发布归档 {dst.name} 已存在，拒绝覆盖历史发行包", halt=True) from exc
    except OSError:
        pass
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    try:
        fd = os.open(str(dst), flags, 0o644)
    except FileExistsError as exc:
        raise KernelError("E_RELEASE_EXISTS", f"发布归档 {dst.name} 已存在，拒绝覆盖历史发行包", halt=True) from exc
    try:
        with os.fdopen(fd, "wb") as out_f, src.open("rb") as in_f:
            shutil.copyfileobj(in_f, out_f)
            out_f.flush()
            os.fsync(out_f.fileno())
    except BaseException:
        try:
            dst.unlink()
        except OSError:
            pass
        raise
    try:
        src.unlink()
    except OSError:
        pass


def _refresh_forge_index(style_mod: Any, scope_root: Path, target_domain: str, store: IDStore) -> None:
    cards = store.scan_cards()
    mofs = [c for c in sorted(cards.values(), key=lambda x: x.id) if c.object_type == "mof"]
    dscs = [c for c in sorted(cards.values(), key=lambda x: x.id) if c.object_type == "discussion"]
    sbs = sorted(
        (p.name for p in (scope_root / "G03-sandbox").iterdir() if p.is_dir() and not p.name.startswith(".")),
        key=lambda s: (0, int(s), s) if s.isdigit() else (1, 0, s),
    ) if (scope_root / "G03-sandbox").is_dir() else []
    rels = sorted(
        (p.name for p in (scope_root / "G04-releases").iterdir() if p.is_dir() and not p.name.startswith(".")),
        key=lambda r: (0, int(r[1:]), r) if re.fullmatch(r"v\d+", r) else (1, 0, r),
    ) if (scope_root / "G04-releases").is_dir() else []
    pubs = sorted(
        (p.name for p in (scope_root / "G05-publish").glob("*.zip")),
        key=lambda z: (int(m.group(1)), z) if (m := re.search(r"-v(\d+)\.zip$", z)) else (-1, z),
    ) if (scope_root / "G05-publish").is_dir() else []

    mof_lines = "\n".join(f"- [[{PurePosixPath(c.rel_path).stem}]]（状态：`{c.status}`）" for c in mofs) or "- 暂无议案"
    dsc_lines = "\n".join(f"- [[{PurePosixPath(c.rel_path).stem}]]（状态：`{c.status}`）" for c in dscs) or "- 暂无讨论卡"
    sb_lines = "\n".join(f"- `G03-sandbox/{s}/`（说明文档：`G03-sandbox/{s}/README.md`）" for s in sbs) or "- 暂无沙盘记录"
    rel_lines = "\n".join(f"- `G04-releases/{r}/`（清单：`G04-releases/{r}/RELEASE-MANIFEST.json`）" for r in rels) or "- 暂无定版发行记录"
    pub_lines = "\n".join(f"- `G05-publish/{z}`" for z in pubs) or "- 暂无打包产物"

    md = (
        f"# {target_domain} 造域工程索引\n\n"
        "> [!abstract] 记录本目标业务域从讨论收敛、特性议案、多轮沙盘试车到净室定版与 `.zip` 发布的完整工程台账。\n\n"
        f"## 1. 特性议案（G02-mof）\n\n{mof_lines}\n\n"
        f"## 2. 需求讨论（G01-discussion）\n\n{dsc_lines}\n\n"
        f"## 3. 隔离试车沙盘（G03-sandbox）\n\n{sb_lines}\n\n"
        f"## 4. 定版发行与打包产物（G04-releases & G05-publish）\n\n### 定版快照\n\n{rel_lines}\n\n### 发布压缩包\n\n{pub_lines}\n"
    )
    atomic_write_text(scope_root / "00-index/INDEX.md", _format_and_assert_markdown(style_mod, md, "00-index/INDEX.md"))


def _card_num_key(cid: str) -> Tuple[str, int, str]:
    m = re.match(r"^([A-Za-z0-9_]+)-(\d+)$", str(cid))
    return (m.group(1), int(m.group(2)), str(cid)) if m else (str(cid), -1, str(cid))


def _pick_active_mof(cards: Mapping[str, Any], target_domain: str, sandbox_id: Optional[str] = None) -> Optional[Any]:
    cands = [
        c for c in sorted(cards.values(), key=lambda x: _card_num_key(x.id))
        if c.object_type == "mof" and c.status not in COLD_STATUSES and str(c.meta.get("target_domain") or "") == target_domain
    ]
    if not cands:
        return None
    unfrozen = [c for c in cands if c.status != "frozen" and not c.meta.get("frozen_by_package")]
    if sandbox_id:
        sb_unfrozen = [c for c in unfrozen if str(c.meta.get("active_sandbox") or "") == sandbox_id]
        if sb_unfrozen:
            return sb_unfrozen[-1]
        if unfrozen:
            return unfrozen[-1]
        sb_any = [c for c in cands if str(c.meta.get("active_sandbox") or "") == sandbox_id]
        if sb_any:
            return sb_any[-1]
    return unfrozen[-1] if unfrozen else cands[-1]


_MANAGED_DEPLOY_TOP = frozenset({
    "DOMAIN.md", "domain.yaml", "blueprint.yaml", "AGENTS.md", "README.md", "RELEASE-MANIFEST.json",
    "requirements.txt", "gewu", "gewu.command", "gewu.cmd", ".DS_Store",
    "runtime", "schema", "rules", "rubrics", "skills", "tools", "hooks",
    "usecases", ".local", "__pycache__",
})


def _precheck_plain_deploy_target(out_parent: Path, target_domain: str, candidate_pkg_dir: Path) -> None:
    final_dom = out_parent / target_domain
    if _is_dir_link(final_dom) or final_dom.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", f"部署目标目录 {target_domain} 禁止为符号链接", halt=True)
    if out_parent.is_dir():
        swap_pref = f".old-{target_domain}-swap"
        leftover_dom_swaps = sorted(
            p.name for p in out_parent.iterdir()
            if p.name == swap_pref or p.name.startswith(f"{swap_pref}-")
        )
        if leftover_dom_swaps:
            raise KernelError(
                "E_UPGRADE_RECOVERY_REQUIRED",
                f"检测到未清理的遗留域回滚备份（{', '.join(leftover_dom_swaps[:3])}），为避免覆盖唯一旧版副本已中止部署，请先人工核对并恢复",
                halt=True,
                extra={"preserved_swap_dirs": leftover_dom_swaps},
            )
    _check_skill_symlink_conflicts(out_parent, candidate_pkg_dir, target_domain)
    if not final_dom.exists():
        return
    if not final_dom.is_dir():
        raise KernelError("E_DEPLOY_TARGET_CONFLICT", f"部署目标路径 '{target_domain}' 已存在且不是目录，拒绝覆盖", halt=True)
    if (final_dom / "contracts/cli-manifest.json").is_file() or (final_dom / "connect/cli-manifest.json").is_file():
        raise KernelError("E_EXISTING_LEGACY_DOMAIN", f"目标目录 {target_domain} 已存在旧版 cli-manifest 域", halt=True)
    dmd_p, dy_p = final_dom / "DOMAIN.md", final_dom / "domain.yaml"
    if dmd_p.is_symlink() or dy_p.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", f"部署目标 '{target_domain}' 契约文件禁止符号链接", halt=True)
    if not dmd_p.is_file() and not dy_p.is_file():
        raise KernelError(
            "E_DEPLOY_TARGET_CONFLICT",
            f"部署目标目录 '{target_domain}' 已存在但不包含格物业务域契约（DOMAIN.md/domain.yaml），拒绝删除或覆盖无关目录",
            halt=True,
        )
    if dmd_p.is_file() and not (final_dom / "schema").is_dir():
        raise KernelError("E_DEPLOY_TARGET_CONFLICT", f"部署目标目录 '{target_domain}' 缺少 schema/ 目录，结构异常，拒绝覆盖", halt=True)
    found_did = ""
    if dmd_p.is_file():
        raw_h = dmd_p.read_text("utf-8", errors="replace").replace("\r\n", "\n")
        if raw_h.startswith("---\n") and "\n---\n" in raw_h[4:]:
            fm_h = raw_h[4 : raw_h.find("\n---\n", 4)]
            m_id = re.search(r'^\s*domain_id\s*:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*(?:#.*)?$', fm_h, re.M)
            if m_id:
                found_did = m_id.group(1).strip()
    elif dy_p.is_file():
        m_id = re.search(r'^\s*domain_id\s*:\s*["\']?([A-Za-z][A-Za-z0-9_-]{0,63})["\']?\s*(?:#.*)?$', dy_p.read_text("utf-8", errors="replace"), re.M)
        if m_id:
            found_did = m_id.group(1).strip()
    if found_did != target_domain:
        raise KernelError(
            "E_DEPLOY_TARGET_CONFLICT",
            f"部署目标目录 '{target_domain}' 契约 domain_id={found_did!r} 与目标域 '{target_domain}' 不匹配，拒绝跨域名覆盖",
            halt=True,
        )
    _assert_no_symlinks_in_tree(final_dom, f"存量部署目录 {target_domain}")
    prev_mf_files: Optional[Set[str]] = None
    rmf_p = final_dom / "RELEASE-MANIFEST.json"
    if rmf_p.is_file():
        try:
            rmf_obj = json.loads(rmf_p.read_text("utf-8"))
            if isinstance(rmf_obj, dict) and isinstance(rmf_obj.get("files"), dict):
                prev_mf_files = {str(k) for k in rmf_obj["files"].keys()}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            prev_mf_files = None
    unmanaged: List[str] = []
    for ch in sorted(final_dom.iterdir()):
        if ch.name not in _MANAGED_DEPLOY_TOP:
            unmanaged.append(ch.name + ("/" if ch.is_dir() else ""))
    for fp in sorted(final_dom.rglob("*")):
        if fp.is_dir():
            continue
        rrel = fp.relative_to(final_dom)
        pts = rrel.parts
        if "__pycache__" in pts or fp.name == ".DS_Store" or fp.name.endswith((".pyc", ".pyo")):
            continue
        top = pts[0]
        if top not in _MANAGED_DEPLOY_TOP:
            continue
        if top in (".local", "runtime"):
            continue
        if top == "usecases" and fp.suffix == ".md" and (len(pts) == 2 or (len(pts) == 3 and pts[1] in ("candidates", "inactive"))):
            continue
        rel_s = rrel.as_posix()
        if prev_mf_files is not None:
            if rel_s not in ("RELEASE-MANIFEST.json", "README.md", "gewu") and rel_s not in prev_mf_files:
                unmanaged.append(rel_s)
            continue
        ok_slot = (
            len(pts) == 1
            or (top == "schema" and len(pts) == 2 and fp.suffix in (".yaml", ".yml", ".star"))
            or (top in ("rules", "rubrics") and len(pts) == 2 and fp.suffix == ".md")
            or (top == "skills" and len(pts) >= 3)
            or (top in ("tools", "hooks") and len(pts) == 2 and fp.suffix == ".py")
        )
        if not ok_slot:
            unmanaged.append(rel_s)
    if unmanaged:
        uniq_u = sorted(dict.fromkeys(unmanaged))
        raise KernelError(
            "E_UNMANAGED_LOCAL_ASSETS",
            f"部署目标 '{target_domain}' 包含未声明的本地文件或目录（{', '.join(uniq_u[:3])}），为防止误删已中止覆盖",
            halt=True,
            extra={"unmanaged_files": uniq_u},
        )


def _is_formal_gate_review(ent: Mapping[str, Any]) -> bool:
    if not isinstance(ent, Mapping):
        return False
    return (
        bool(ent.get("last_review_receipt"))
        or str(ent.get("last_review_mode") or "") in ("subagent_blind", "self_checklist", "human_direct")
        or ent.get("human_signoff") is True
    )


def _sync_workshop_gate(
    geng: GateEngine,
    store: IDStore,
    gate_id: str,
    *,
    actor: str,
    passed: bool = True,
    signoff: bool = False,
    note: str = "",
    pre_cards: Optional[Dict[str, Any]] = None,
    mutated_ids: Optional[Set[str]] = None,
) -> Optional[Dict[str, Any]]:
    if gate_id not in geng.gates_by_id:
        return None
    with scope_write_lock(store.scope_root, store.system_dir_name):
        cards = store.scan_cards()
        st = geng.load_gates_state()
        recs = st.setdefault("records", {})
        if not passed:
            for gid in geng.gate_order:
                if geng.gate_index.get(gid, 0) >= geng.gate_index.get(gate_id, 0) and isinstance(recs.get(gid), dict):
                    if not _is_formal_gate_review(recs[gid]):
                        recs[gid].update({"review_status": "REVISE_REQUIRED", "reviewed_pack_digest": "", "human_signoff": False, "signoff_pack_digest": ""})
            geng._save_gates_state(st)
            return None
        cg = CausalGraph(store.cfg, cards)
        if pre_cards is not None and mutated_ids:
            eff_pre_cards = dict(pre_cards)
            d_sub_pre = str((((store.cfg.get("layout") or {}).get("decision_archive") or {}).get("subdir")) or "decisions").strip("/")
            dec_dir = store.scope_root / store.system_dir_name / d_sub_pre
            for pgid_chk in geng.gate_order:
                if geng.gate_index.get(pgid_chk, 0) >= geng.gate_index.get(gate_id, 0):
                    break
                pent_chk = recs.get(pgid_chk)
                if not isinstance(pent_chk, dict) or pent_chk.get("review_status") != "PASS" or not _is_formal_gate_review(pent_chk):
                    continue
                exp_r_dig = str(pent_chk.get("reviewed_pack_digest") or "")
                if not exp_r_dig:
                    continue
                ugs_c = geng.gates_by_id[pgid_chk]
                urob_c = [str(x) for x in (ugs_c.get("required_objects") or [])]
                urub_c = str(ugs_c.get("rubric") or "")
                cur_utcs = geng._target_cards(ugs_c, eff_pre_cards, None, urob_c)
                if geng._pack_digest(pgid_chk, None, urub_c, cur_utcs) == exp_r_dig:
                    continue
                for cid_m in sorted(mutated_ids):
                    cm_pre = eff_pre_cards.get(cid_m)
                    decs = list((cm_pre.meta.get("decisions") or []) if cm_pre is not None else [])
                    if not cm_pre or not decs:
                        continue
                    for k_keep in range(len(decs) - 1, -1, -1):
                        added_decs = [str(d).split("|", 1)[0].strip() for d in decs[k_keep:]]
                        if not all(d and (dec_dir / f"{d}.md").is_file() for d in added_decs):
                            break
                        cand_meta = dict(cm_pre.meta)
                        if k_keep == 0:
                            cand_meta.pop("decisions", None)
                        else:
                            cand_meta["decisions"] = decs[:k_keep]
                        cand_pre = {**eff_pre_cards, cid_m: dc_replace(cm_pre, meta=cand_meta)}
                        cand_utcs = geng._target_cards(ugs_c, cand_pre, None, urob_c)
                        if geng._pack_digest(pgid_chk, None, urub_c, cand_utcs) == exp_r_dig:
                            eff_pre_cards = cand_pre
                            break
            geng._sync_gate_digests(st, cards, None, cur_gate="", mutated_ids=mutated_ids, old_cards=eff_pre_cards)
            geng._save_gates_state(st)
        for pgid in geng.gate_order:
            if geng.gate_index.get(pgid, 0) >= geng.gate_index.get(gate_id, 0):
                break
            pent = recs.get(pgid)
            if isinstance(pent, dict) and pent.get("review_status") == "PASS" and not _is_formal_gate_review(pent):
                ps1 = geng.evaluate_stage1(pgid, cards, cg, run_hooks=True, _memo={})
                if not ps1.get("ok"):
                    raise KernelError(
                        str(ps1.get("error_code") or "E_PREDECESSOR_GATE_UNPASSED"),
                        f"母机工程卷前置门禁 {pgid} 复检未通过：{ps1.get('failed_rule') or pgid}",
                        blame_ids=list(ps1.get("blame_ids") or []),
                    )
                pent["passed_card_fingerprints"] = {c.id: geng._card_fp(c) for c in (ps1.get("target_cards") or [])}
                pent["reviewed_pack_digest"] = ps1["pack_digest"]
                geng._save_gates_state(st)
            pchk = geng.check_gate_full(pgid, cards, cg, run_hooks=True, _memo={})
            if not pchk.get("passed"):
                raw_pec = str(pchk.get("error_code") or "")
                eff_pec = (
                    "E_PREDECESSOR_GATE_UNPASSED"
                    if (not raw_pec or raw_pec in ("E_REVIEW_REQUIRED", "E_BLIND_REVIEW_REVISE", "E_REVIEW_ESCALATED_3_ROUNDS", "E_HUMAN_SIGNOFF_REQUIRED"))
                    else raw_pec
                )
                raise KernelError(
                    eff_pec,
                    f"母机工程卷前置门禁 {pgid} 未通过或已失效：{pchk.get('reason') or pgid}",
                    blame_ids=list(pchk.get("blame_ids") or []),
                    extra={"predecessor_gate": pgid, "predecessor_error_code": raw_pec},
                )
            if isinstance(pent, dict) and pent.get("human_signoff") is True and pent.get("signoff_pack_digest") != pchk.get("pack_digest"):
                raise KernelError(
                    "E_HUMAN_SIGNOFF_REQUIRED",
                    f"母机工程卷前置门禁 {pgid} 签批后内容已发生漂移，须重新审阅并签批",
                    blame_ids=[],
                )
        s1 = geng.evaluate_stage1(gate_id, cards, cg, run_hooks=True, _memo={})
        if not s1.get("ok"):
            raise KernelError(
                str(s1.get("error_code") or "E_FORGE_GATE_UNPASSED"),
                f"母机工程卷门禁 {gate_id} 未通过：{s1.get('failed_rule') or gate_id}",
                blame_ids=list(s1.get("blame_ids") or []),
            )
        cur_ent = dict(recs.get(gate_id) or {})
        if not signoff and _is_formal_gate_review(cur_ent):
            # Preserve existing formal blind review receipt / human signoff untouched when draft/optimize evolves cards
            return None
        had_prev = gate_id in recs
        prev_ent = json.loads(json.dumps(recs[gate_id])) if had_prev else None
        now_s = utc_now_iso()
        pfps = {c.id: geng._card_fp(c) for c in (s1.get("target_cards") or [])}
        cur_ent.update({
            "passed_card_fingerprints": pfps,
            "review_status": "PASS",
            "reviewed_pack_digest": s1["pack_digest"],
            "last_reviewer": actor,
            "last_review_mode": "workshop_certified",
            "updated_at": now_s,
        })
        recs[gate_id] = cur_ent
        geng._save_gates_state(st)
        if not signoff:
            full_chk = geng.check_gate_full(gate_id, cards, cg, run_hooks=True, _memo={})
            if not full_chk.get("passed"):
                if had_prev:
                    recs[gate_id] = prev_ent
                else:
                    recs.pop(gate_id, None)
                geng._save_gates_state(st)
                raise KernelError(
                    str(full_chk.get("error_code") or "E_FORGE_GATE_UNPASSED"),
                    f"母机工程卷门禁 {gate_id} 终态核验未通过：{full_chk.get('reason') or gate_id}",
                    blame_ids=list(full_chk.get("blame_ids") or []),
                )
            return None
    # R4-04: Delegate signoff + freeze_on_signoff outside scope_write_lock so GateEngine.human_signoff acquires lock cleanly without self-flock deadlock
    sres = geng.human_signoff(gate_id, by=actor, note=note, expected_digest=s1["pack_digest"])
    return sres.get("frozen_release") if isinstance(sres, dict) else None


def _readonly_upgrade_volume_check(substrate_dir: Path, target_dir: Path, parent_dir: Path, target_domain: str) -> List[str]:
    vol_dir = _resolve_configured_vbase(parent_dir, target_domain) / f"{target_domain}-data"
    if not vol_dir.is_dir() or vol_dir.is_symlink():
        return []
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        f"sub = Path({str(substrate_dir)!r})\n"
        f"dom = Path({str(target_dir)!r})\n"
        f"vol = Path({str(vol_dir)!r})\n"
        "sys.path.insert(0, str(sub))\n"
        "from kernel.schema import load_and_lint_domain\n"
        "from kernel.store import IDStore\n"
        "from kernel.codec import KERNEL_MANAGED_ORDER, COMMON_TRACE_ORDER\n"
        "cfg, rep = load_and_lint_domain(dom, require_full_cartridge=True)\n"
        "errs = list(rep.errors)\n"
        "scopes = [vol] if (cfg.get('storage') or {}).get('scope_mode') == 'singleton' else [p for p in sorted(vol.iterdir()) if p.is_dir() and not p.name.startswith(('.', '_'))]\n"
        "for sc in scopes:\n"
        "    st = IDStore(cfg, sc, sc.name, mount_mode='ro')\n"
        "    try:\n"
        "        st.check_strict_root_clean()\n"
        "        cards = st.scan_cards()\n"
        "        for cid, c in sorted(cards.items()):\n"
        "            if c.object_type not in st.objects:\n"
        "                errs.append(f'{sc.name}/{cid}: 对象类型 {c.object_type} 在当前契约中不存在'); continue\n"
        "            sp = st.objects[c.object_type]\n"
        "            asts = [str(s) for s in (sp.get('statuses') or ['active'])]\n"
        "            if c.status not in asts:\n"
        "                errs.append(f'{sc.name}/{cid}: 状态 {c.status} 与允许状态 {asts} 冲突')\n"
        "            for rf in (sp.get('required_fields') or []):\n"
        "                if str(rf) not in c.meta or c.meta[str(rf)] in (None, ''):\n"
        "                    errs.append(f'{sc.name}/{cid}: 缺少必填字段 {rf}')\n"
        "    except Exception as exc:\n"
        "        errs.append(f'{sc.name}: {exc}')\n"
        "print(json.dumps({'conflicts': errs}, ensure_ascii=False))\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
    proc = subprocess.run([sys.executable, "-I", "-X", "utf8", *_pycache_args(parent_dir / ".runtime" / "pycache"), "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30, check=False)
    if proc.returncode != 0:
        return [proc.stderr.strip() or proc.stdout.strip() or "存量数据卷只读兼容性干跑异常"]
    return list(json.loads(proc.stdout).get("conflicts") or [])



def _compose_engine_submodules() -> None:
    here = Path(__file__).resolve().parent
    gns = globals()
    prev_ns = sys.modules.get("_gewu_forge_engine_core_ns")
    core_mod = types.ModuleType("_gewu_forge_engine_core_ns")
    core_mod.__package__ = __package__
    core_mod.__file__ = __file__
    for k, v in gns.items():
        if not k.startswith("__"):
            core_mod.__dict__[k] = v
    sys.modules["_gewu_forge_engine_core_ns"] = core_mod
    loaded = []
    try:
        for tag, fname in (
            ("forge_engine_draft_certify", "engine_draft_certify.py"),
            ("forge_engine_release", "engine_release.py"),
            ("forge_engine_optimize", "engine_optimize.py"),
        ):
            sub_mod = _load_local_module(tag, here / fname)
            loaded.append(sub_mod)
            for k, v in sub_mod.__dict__.items():
                if not k.startswith("__") and k != "_bind_engine_core":
                    gns[k] = v
                    core_mod.__dict__[k] = v
        for sub_mod in loaded:
            for k, v in gns.items():
                if not k.startswith("__"):
                    sub_mod.__dict__.setdefault(k, v)
    finally:
        if prev_ns is None:
            sys.modules.pop("_gewu_forge_engine_core_ns", None)
        elif isinstance(prev_ns, types.ModuleType):
            sys.modules["_gewu_forge_engine_core_ns"] = prev_ns
        else:
            sys.modules.pop("_gewu_forge_engine_core_ns", None)


def _is_workshop_help_argv(argv: Sequence[str]) -> bool:
    """Detect genuine -h/--help flags using the exact same token rules as _parse_opts (immune to '--sop --help')."""
    bool_flags = {"--compact", "--pack-only", "--diagnose", "--run-trial", "--run-certify", "--overwrite", "--overwrite-content", "--sync-catalog-tools", "--keep-domain-skill", "--from-online", "--reset-data", "--purge-trial-data", "--all", "--all-domains", "--allow-shadow", "--self", "--space", "--require-sealed", "--adopt-online", "--use-release", "--check-drift", "-h", "--help"}
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if tok == "--":
            break
        if tok in ("-h", "--help"):
            return True
        if tok in bool_flags:
            i += 1
            continue
        if tok.startswith("--"):
            i += 1 if "=" in tok else 2
            continue
        i += 1
    return False


def _is_publish_readonly_argv(argv: Sequence[str]) -> bool:
    """Detect genuine --check-drift flag on `forge publish` (pure read-only drift inspection)."""
    bool_flags = {"--compact", "--pack-only", "--self", "--all", "--all-domains", "--require-sealed", "--adopt-online", "--use-release", "--check-drift", "-h", "--help"}
    chk = False
    i = 0
    while i < len(argv):
        tok = str(argv[i])
        if tok == "--":
            break
        eq = "=" in tok and tok.startswith("--")
        fl, val = (tok.split("=", 1)[0], tok.split("=", 1)[1]) if eq else (tok, "")
        if fl == "--check-drift":
            chk = (val.strip().lower() not in ("0", "false", "no", "off")) if eq else True
            i += 1
            continue
        if fl in bool_flags:
            i += 1
            continue
        if tok.startswith("--"):
            i += 1 if eq else 2
            continue
        i += 1
    return chk


def _companion_module(forge_root: Path) -> Any:
    return _load_local_module("forge_companion", forge_root / "workshop/companion.py")


def _space_lifecycle_module(forge_root: Path) -> Any:
    return _load_local_module("forge_space_lifecycle", forge_root / "workshop/space_lifecycle.py")


def cmd_companion(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    import types
    comp_mod = _companion_module(runtime.domain_root)
    return comp_mod.cmd_companion(runtime=runtime, engine_mod=types.SimpleNamespace(**globals()), argv=argv, stdin_text=stdin_text)


def dispatch_workshop_command(cmd: str, *, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    table = {
        "companion": cmd_companion,
        "draft": cmd_draft,
        "trial": cmd_trial,
        "certify": cmd_certify,
        "optimize": cmd_optimize,
        "publish": cmd_publish,
        "upgrade-substrate": cmd_upgrade_substrate,
        "promote-pack": cmd_promote_pack,
    }
    if cmd not in table:
        raise KernelError("E_UNKNOWN_COMMAND", f"未知工坊命令 '{cmd}'")
    mm_env = str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower()
    is_ro_safe = (
        _is_workshop_help_argv(argv)
        or (cmd == "companion" and _companion_module(runtime.domain_root).is_companion_readonly_argv(argv))
        or (cmd == "trial" and _sandbox_trial_module(runtime.domain_root).is_trial_readonly_argv(argv))
        or (cmd == "publish" and _is_publish_readonly_argv(argv))
    )
    if mm_env not in ("", "rw") and not is_ro_safe:
        raise KernelError("E_WORKSHOP_READONLY_MOUNT", f"工坊命令 '{cmd}' 会写入工程卷与工作区，禁止在 GEWU_MOUNT_MODE={mm_env} 挂载下执行", halt=True)
    return table[cmd](runtime=runtime, argv=argv, stdin_text=stdin_text)


_compose_engine_submodules()
