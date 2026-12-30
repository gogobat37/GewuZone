"""Prepare local workspace gitignore, per-domain volume Git, ticket scope, Obsidian config pack deployment, and isolated Node/Playwright browser."""
import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile

NODE_MIRROR = "https://registry.npmmirror.com/-/binary/node"
NPM_REGISTRY = "https://registry.npmmirror.com"
DEFAULT_PLAYWRIGHT_PKG = "playwright@1.52.0"


_COMMON_MOD = None
_COMMON_LOADED = False


def _load_common():
    global _COMMON_MOD, _COMMON_LOADED
    if _COMMON_LOADED:
        return _COMMON_MOD
    cp = Path(__file__).resolve().parent / "_common.py"
    if not cp.is_file() or cp.is_symlink():
        _COMMON_LOADED = True
        return None
    sp = importlib.util.spec_from_file_location("gewu_ws_tools_common", str(cp))
    if sp is None or sp.loader is None:
        _COMMON_LOADED = True
        return None
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    _COMMON_MOD = mod
    _COMMON_LOADED = True
    return mod


def _is_link(path: Path) -> bool:
    cm = _load_common()
    if cm is not None and hasattr(cm, "is_link_or_junction"):
        return bool(cm.is_link_or_junction(path))
    return path.is_symlink()


@contextmanager
def _safe_temp_dir(prefix: str = "gw-", dir=None):
    cm = _load_common()
    if cm is not None and hasattr(cm, "safe_temp_dir"):
        with cm.safe_temp_dir(prefix=prefix, dir=dir) as td:
            yield td
        return
    tdir = tempfile.mkdtemp(prefix=prefix, dir=dir)
    try:
        yield tdir
    finally:
        try:
            shutil.rmtree(tdir, ignore_errors=True)
        except OSError:
            pass


def _effective_mount_mode(root: Path) -> str:
    cm = _load_common()
    if cm is not None and hasattr(cm, "resolve_effective_mount_mode"):
        return str(cm.resolve_effective_mount_mode(root, os.environ))
    return "rw"


def _atomic_write(path: Path, text: str) -> None:
    cm = _load_common()
    if cm is not None and hasattr(cm, "atomic_write_text"):
        cm.atomic_write_text(path, text)
        return
    path.write_text(text, encoding="utf-8")


def _redact(text: str, root: Path) -> str:
    cm = _load_common()
    if cm is not None and hasattr(cm, "redact_host_paths"):
        return str(cm.redact_host_paths(text, ws_root=root, env=os.environ))
    return str(text).replace(str(root), ".")


def _pycache_args(root: Path) -> list:
    """Bytecode cache outside source trees (keeps sealed runtime/ free of __pycache__); fall back to -B if unwritable."""
    cache = root / ".runtime" / "pycache"
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ["-B"]
    return ["-X", f"pycache_prefix={cache}"]


def _resolve_ws_volumes_root(root: Path, domain_id: str = "") -> Path:
    cm = _load_common()
    if cm is not None and hasattr(cm, "resolve_volumes_root"):
        return cm.resolve_volumes_root(root, os.environ, domain_id)
    return (root / "volumes").resolve()


def _resolve_ws_volumes_info(root: Path, domain_id: str = "") -> tuple:
    cm = _load_common()
    if cm is not None and hasattr(cm, "resolve_volumes_info"):
        return cm.resolve_volumes_info(root, os.environ, domain_id)
    return (root / "volumes").resolve(), "default", "volumes"


def _vdisp_join(vdisp: str, sub: str) -> str:
    return f"{vdisp}{sub}" if vdisp.endswith("/") else f"{vdisp}/{sub}"


def _has_symlink_under(path: Path, anchor: Path) -> bool:
    """Check only path components strictly under anchor (or path itself) for symlinks/junctions without tripping on /var->/private/var or relative paths."""
    anc_abs = Path(os.path.abspath(str(anchor)))
    cand_abs = Path(os.path.abspath(str(path)))
    try:
        rel_parts = cand_abs.relative_to(anc_abs).parts
        cur = anc_abs
    except ValueError:
        rel_parts = ()
        cur = cand_abs
    if _is_link(cur):
        return True
    for pt in rel_parts:
        cur = cur / pt
        if _is_link(cur):
            return True
    return False


GITIGNORE_RULES = (
    ".DS_Store",
    "[Tt]humbs.db",
    "[Ee]hthumbs.db",
    "[Dd]esktop.ini",
    "__pycache__/",
    "*.py[cod]",
    ".[Tt][Rr][Aa][Ss][Hh]/",
    ".[Tt][Rr][Aa][Ss][Hh][Ee][Ss]/",
    ".[Tt][Rr][Aa][Ss][Hh]-[0-9]*/",
    "$[Rr][Ee][Cc][Yy][Cc][Ll][Ee].[Bb][Ii][Nn]/",
    ".obsidian/",
    "/volumes/",
    "/.agents/",
    "/.local/",
    "/.runtime/",
    "/INSTALL_RECEIPT.json",
    "/INSTALL_FAILURE.json",
    "/GewuSpace/packages/.pkg.lock",
    "/GewuSpace/packages/archive/*.zip",
    "/GewuSpace/packages/archive/.*.zip",
    "/GewuSpace/packages/disabled/*",
)


def ensure_gitignore(root, check_only=False):
    gitignore = root / ".gitignore"
    if _is_link(gitignore):
        raise ValueError(f".gitignore 不能是符号链接：{gitignore}")
    existed = gitignore.is_file()
    existing_text = gitignore.read_text(encoding="utf-8") if existed else ""
    existing_lines = {line.strip() for line in existing_text.splitlines()}
    missing = [rule for rule in GITIGNORE_RULES if rule not in existing_lines]
    if check_only:
        return {
            "path": ".gitignore",
            "status": "present" if (existed and not missing) else "missing-rules",
            "missing": missing,
        }
    if not missing:
        return {"path": ".gitignore", "status": "already-present", "added": []}
    marker = "# Managed by GewuSpace/tools (recycle bins, runtime & package caches)"
    chunks = []
    if existing_text:
        chunks.append(existing_text.rstrip("\r\n") + "\n")
    if marker not in existing_lines:
        chunks.append(marker + "\n")
    chunks.extend(f"{rule}\n" for rule in missing)
    _atomic_write(gitignore, "".join(chunks))
    return {
        "path": ".gitignore",
        "status": "updated" if existed else "created",
        "added": missing,
    }


def rename_with_retry(src, dst, attempts=20, delay=0.5):
    for attempt in range(attempts):
        try:
            src.rename(dst)
            return
        except PermissionError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(min(delay * (attempt + 1), 2.0))


def install_browser(stage):
    sys_map = {"Darwin": "darwin", "Linux": "linux", "Windows": "win"}
    arch_map = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}
    raw_sys = platform.system()
    raw_arch = platform.machine().lower()
    if raw_sys not in sys_map or raw_arch not in arch_map:
        raise ValueError(f"当前平台或架构不受内置浏览器工具链支持：{raw_sys}/{raw_arch}")
    system = sys_map[raw_sys]
    arch = arch_map[raw_arch]
    mirror = os.environ.get("GEWU_NODE_MIRROR", NODE_MIRROR).strip().rstrip("/")
    if not mirror.startswith("https://"):
        raise ValueError(f"GEWU_NODE_MIRROR 仅允许使用 https:// 协议：{mirror}")
    npm_reg = os.environ.get("GEWU_NPM_REGISTRY", NPM_REGISTRY).strip()
    if not npm_reg.startswith("https://"):
        raise ValueError(f"GEWU_NPM_REGISTRY 仅允许使用 https:// 协议：{npm_reg}")
    channel = mirror + "/latest-v22.x"
    with urllib.request.urlopen(channel + "/SHASUMS256.txt", timeout=60) as response:
        checksums = response.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
    suffix = ".zip" if system == "win" else ".tar.gz"
    pattern = r"^([0-9a-f]{64})\s+(node-v22\.\d+\.\d+-" + system + "-" + arch + re.escape(suffix) + r")$"
    match = re.search(pattern, checksums, re.M)
    if not match:
        raise ValueError("Node 镜像缺少匹配当前平台的 LTS 22 安装包")
    checksum, filename = match.groups()
    version = filename.split("-")[1]
    archive = stage / filename
    with urllib.request.urlopen(f"{mirror}/{version}/{filename}", timeout=120) as response, archive.open("wb") as out:
        shutil.copyfileobj(response, out)
    h = hashlib.sha256()
    with archive.open("rb") as af:
        for chunk in iter(lambda: af.read(262144), b""):
            h.update(chunk)
    if h.hexdigest() != checksum:
        raise ValueError("Node 安装包 SHA-256 校验失败")
    prefix = filename[:-len(suffix)] + "/"
    windows = system == "win"
    node = stage / ("node.exe" if windows else "node")
    executable = "node.exe" if windows else "bin/node"
    npm_prefix = ("node_modules" if windows else "lib/node_modules") + "/npm/"
    npm_root = (stage / "npm").resolve()
    total_extracted = 0
    max_total_extracted = 512 * 1024 * 1024
    with (zipfile.ZipFile(archive) if windows else tarfile.open(archive)) as bundle:
        for entry in (bundle.infolist() if windows else bundle):
            name = entry.filename if windows else entry.name
            if windows:
                unix_mode = (entry.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    raise ValueError(f"Node 归档包含非法符号链接条目：{name}")
                if entry.is_dir():
                    continue
            else:
                if not entry.isfile():
                    continue
            if not name.startswith(prefix):
                continue
            rel = name[len(prefix):]
            if rel == executable:
                dest = node
            elif rel.startswith(npm_prefix):
                rel_npm = rel[len(npm_prefix):]
                if ".." in Path(rel_npm).parts or Path(rel_npm).is_absolute():
                    raise ValueError("无效的 npm 归档路径")
                dest = (stage / "npm" / rel_npm).resolve()
                if dest != npm_root and npm_root not in dest.parents:
                    raise ValueError("无效的 npm 归档路径")
            else:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with (bundle.open(entry) if windows else bundle.extractfile(entry)) as src, dest.open("wb") as out:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    total_extracted += len(chunk)
                    if total_extracted > max_total_extracted:
                        raise ValueError("Node/npm 归档解压总大小超过上限")
                    out.write(chunk)
    archive.unlink()
    node.chmod(0o755)
    env = dict(os.environ, PATH=str(stage) + os.pathsep + os.environ.get("PATH", ""),
               PLAYWRIGHT_BROWSERS_PATH=str(stage / "browsers"), npm_config_cache=str(stage / "npm-cache"))
    npm = stage / "npm/bin/npm-cli.js"
    pw_pkg = os.environ.get("GEWU_PLAYWRIGHT_PKG", DEFAULT_PLAYWRIGHT_PKG).strip() or DEFAULT_PLAYWRIGHT_PKG
    if not re.fullmatch(r"playwright@[0-9]+(?:\.[0-9]+){0,2}", pw_pkg):
        raise ValueError(f"非法的 Playwright 版本声明：{pw_pkg}")
    subprocess.run([node, npm, "install", "--prefix", stage, "--registry", npm_reg,
                    "--ignore-scripts", "--no-audit", "--no-fund", "--save-exact", pw_pkg],
                   env=env, stdout=sys.stderr, timeout=300, check=True)
    subprocess.run([node, stage / "node_modules/playwright/cli.js", "install", "chromium"],
                   env=env, stdout=sys.stderr, timeout=600, check=True)
    subprocess.run([node, "-e", "require('playwright').chromium.launch().then(b=>b.close()).catch(e=>{console.error(e);process.exit(1)})"],
                   cwd=stage, env=env, timeout=120, check=True)


def prepare_git(root, check_only=False, skip_git_init=False, read_only=False):
    """Verify outer code repository ignores /volumes/ and delegate volume Git to each domain's tools/volume_git.py."""
    if os.name == "nt":
        p_git_cmd = root / ".runtime/install-env/git/cmd"
        if (p_git_cmd / "git.exe").is_file() and not _is_link(p_git_cmd):
            cur_p = os.environ.get("PATH", "")
            if str(p_git_cmd).casefold() not in {x.strip().casefold() for x in cur_p.split(os.pathsep) if x.strip()}:
                os.environ["PATH"] = str(p_git_cmd) + (os.pathsep + cur_p if cur_p else "")
    if not shutil.which("git"):
        return {"layout": "per-domain", "action": "skipped-no-git", "domains": {}}
    if not (root / ".git").exists():
        if skip_git_init or read_only:
            return {"layout": "per-domain", "action": "skipped-readonly" if read_only else "skipped-no-toolchain", "domains": {}}
        raise ValueError("缺少外层代码 Git 仓，请先运行常规初始化")
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root:
        raise ValueError("外层代码 Git 仓根与工作区不一致")
    tracked = subprocess.run(["git", "ls-files", "--", "volumes"], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    if tracked.stdout.strip():
        raise ValueError("外层代码仓已跟踪 volumes，请先核对并分离业务数据")
    ign = subprocess.run(["git", "check-ignore", "--no-index", "-q", "--", "volumes/"], cwd=root, capture_output=True, timeout=15)
    if ign.returncode != 0:
        raise ValueError("外层代码仓必须忽略 /volumes/，请核对根 .gitignore")

    skip_names = {"GewuSpace", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor"}
    dom_states = {}
    for child in sorted(root.iterdir()):
        if not child.is_dir() or _is_link(child) or child.name.startswith(".") or child.name in skip_names:
            continue
        vgit = child / "tools/volume_git.py"
        if not vgit.is_file() or _is_link(vgit):
            continue
        sub_cmd = "status" if (check_only or skip_git_init or read_only) else "init"
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", *_pycache_args(root), str(vgit), sub_cmd], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        if p.returncode != 0:
            raise ValueError(f"{child.name} 本域数据卷 Git 检查失败：{p.stdout or p.stderr}")
        pl = json.loads(p.stdout).get("data") or {}
        dom_states[child.name] = pl
    action = "skipped-readonly" if read_only else ("skipped-flag" if skip_git_init else ("checked" if check_only else "ready"))
    return {"layout": "per-domain", "action": action, "domains": dom_states}


OBPACK_ZIP_REL = "GewuSpace/obpack.zip"
OBPACK_TARGET_NAME = ".obsidian"
# This Claudian build keeps its settings in <volumes root>/.claudian/claudian-settings.json and starts agents in the
# vault root unless a launch directory is configured, so seed the workspace root once, on a fresh deployment only.
_CLAUDIAN_PLUGIN_REL = "plugins/realclaudian/manifest.json"
_CLAUDIAN_SETTINGS_REL = ".claudian/claudian-settings.json"


def _seed_claudian_launch_dir(root, vbase, members):
    """Write Claudian's launch-directory preset and return its relpath, or "" when nothing was written.

    Nothing is written when the pack does not ship the plugin, settings already exist, or the workspace root has no
    expressible relative path from the volumes root (different drives on Windows).
    """
    if _CLAUDIAN_PLUGIN_REL not in members:
        return ""
    try:
        launch_dir = os.path.relpath(root, vbase).replace(os.sep, "/") + "/"
    except ValueError:
        return ""
    settings = vbase / _CLAUDIAN_SETTINGS_REL
    if settings.exists() or _is_link(settings) or _is_link(settings.parent):
        return ""
    settings.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(settings, json.dumps({"workingDirectoryRelativePath": launch_dir}, ensure_ascii=False, indent=2) + "\n")
    return _CLAUDIAN_SETTINGS_REL


def _obpack_zip_limits():
    cm = _load_common()
    if cm is not None and hasattr(cm, "zip_limits"):
        return cm.zip_limits()

    def _env_int(name, default):
        raw = str(os.environ.get(name) or "").strip()
        try:
            v = int(raw) if raw else default
            return min(default, max(1, v))
        except ValueError:
            return default

    return (
        _env_int("GEWU_ZIP_MAX_FILES", 5000),
        _env_int("GEWU_ZIP_MAX_FILE_BYTES", 64 * 1024 * 1024),
        _env_int("GEWU_ZIP_MAX_TOTAL_BYTES", 512 * 1024 * 1024),
        _env_int("GEWU_ZIP_MAX_RATIO", 100),
    )


def _safe_extract_obpack_zip(zip_path, dst_dir):
    cm = _load_common()
    if cm is not None and hasattr(cm, "safe_extract_zip"):
        try:
            return cm.safe_extract_zip(zip_path, dst_dir, allow_exec_scripts=False, label=f"{OBPACK_ZIP_REL} ")
        except RuntimeError as exc:
            if str(exc).startswith("E_ZIP_"):
                raise ValueError(str(exc)) from exc
            raise
    raise ValueError("E_COMMON_MODULE_MISSING: 缺少 GewuSpace/tools/_common.py 安全解压模块")


def _collect_domain_volume_targets(root: Path, vbase: Path, vdisp: str) -> list:
    """Collect (domain_volume_path, display_path) for all online domains and existing <Domain>-data volumes."""
    if _is_link(vbase):
        raise ValueError(f"{vdisp} 禁止符号链接")
    cm = _load_common()
    if cm is not None and hasattr(cm, "_online_domain_ids"):
        online_ids = list(cm._online_domain_ids(root))
    else:
        skip_dirs = {
            "GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor",
            "instances", "build", "dist", "logs", "backups",
        }
        online_ids = []
        for child in sorted(root.iterdir()):
            if not child.is_dir() or _is_link(child) or child.name.startswith(".") or child.name in skip_dirs:
                continue
            if (child / "DOMAIN.md").is_file() or (child / "domain.yaml").is_file():
                online_ids.append(child.name)

    items = []
    seen_abs = set()
    for did in online_ids:
        dvbase, _, dvdisp = _resolve_ws_volumes_info(root, did)
        if _is_link(dvbase):
            raise ValueError(f"{dvdisp} 禁止符号链接")
        dname = f"{did}-data"
        dvol = dvbase / dname
        dvol_disp = _vdisp_join(dvdisp, dname)
        if _is_link(dvol):
            raise ValueError(f"{dvol_disp} 禁止符号链接")
        if dvol.exists() and not dvol.is_dir():
            raise ValueError(f"{dvol_disp} 已存在且不是目录")
        key = os.path.abspath(str(dvol))
        if key not in seen_abs:
            seen_abs.add(key)
            items.append((dvol, dvol_disp))

    if vbase.is_dir() and not _is_link(vbase):
        for entry in sorted(vbase.iterdir()):
            if not entry.name.endswith("-data") or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", entry.name[:-5]):
                continue
            edisp = _vdisp_join(vdisp, entry.name)
            if _is_link(entry):
                raise ValueError(f"{edisp} 禁止符号链接")
            if not entry.is_dir():
                continue
            key = os.path.abspath(str(entry))
            if key not in seen_abs:
                seen_abs.add(key)
                items.append((entry, edisp))
    items.sort(key=lambda item: item[1])
    return items


def _copy_tree_no_links(src_dir: Path, dst_dir: Path, dst_label: str) -> None:
    """Copy extracted .obsidian files into a domain data volume root while refusing symlinks anywhere on path."""
    if _is_link(dst_dir.parent):
        raise ValueError(f"{dst_label} 父目录禁止符号链接")
    if _is_link(dst_dir):
        raise ValueError(f"{dst_label} 禁止符号链接")
    dst_dir.mkdir(parents=True, exist_ok=True)
    if _is_link(dst_dir):
        raise ValueError(f"{dst_label} 禁止符号链接")
    dst_real = dst_dir.resolve()
    for cur_s, dnames, fnames in os.walk(src_dir, followlinks=False):
        cur_src = Path(cur_s)
        rel_dir = cur_src.relative_to(src_dir)
        cur_dst = dst_dir
        for pt in rel_dir.parts:
            cur_dst = cur_dst / pt
            if cur_dst.exists() and _is_link(cur_dst):
                raise ValueError(f"E_ZIP_SLIP_BLOCKED: 目标路径含符号链接 '{dst_label}/{rel_dir.as_posix()}'")
        cur_dst.mkdir(parents=True, exist_ok=True)
        for dname in sorted(dnames):
            sd = cur_src / dname
            rel_d = sd.relative_to(src_dir)
            if _is_link(sd):
                raise ValueError(f"E_ZIP_SLIP_BLOCKED: 配置包源目录含符号链接 '{rel_d.as_posix()}'")
            dd = dst_dir.joinpath(*rel_d.parts)
            if dd.exists() and _is_link(dd):
                raise ValueError(f"E_ZIP_SLIP_BLOCKED: 目标路径含符号链接 '{dst_label}/{rel_d.as_posix()}'")
            dd_real = dd.resolve()
            if dd_real != dst_real and dst_real not in dd_real.parents:
                raise ValueError(f"E_ZIP_SLIP_BLOCKED: 拷贝路径越出目标目录 '{dst_label}/{rel_d.as_posix()}'")
            dd.mkdir(parents=True, exist_ok=True)
        for fname in sorted(fnames):
            sf = cur_src / fname
            rel_f = sf.relative_to(src_dir)
            if _is_link(sf):
                raise ValueError(f"E_ZIP_SLIP_BLOCKED: 配置包源文件为符号链接 '{rel_f.as_posix()}'")
            df = dst_dir.joinpath(*rel_f.parts)
            if df.exists() and _is_link(df):
                raise ValueError(f"E_ZIP_SLIP_BLOCKED: 目标文件为符号链接 '{dst_label}/{rel_f.as_posix()}'")
            df_real = df.resolve()
            if df_real != dst_real and dst_real not in df_real.parents:
                raise ValueError(f"E_ZIP_SLIP_BLOCKED: 拷贝路径越出目标目录 '{dst_label}/{rel_f.as_posix()}'")
            df.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sf, df)
            try:
                os.chmod(df, 0o644)
            except OSError:
                pass


def _is_non_empty_dir(path: Path) -> bool:
    return path.is_dir() and not _is_link(path) and any(path.iterdir())


def inspect_obpack_targets(root):
    """Inspect GewuSpace/obpack.zip and report which .obsidian targets are currently non-empty."""
    root = Path(root).resolve()
    vbase, _, vdisp = _resolve_ws_volumes_info(root)
    zip_path = root / OBPACK_ZIP_REL
    target = vbase / OBPACK_TARGET_NAME
    root_target_disp = _vdisp_join(vdisp, OBPACK_TARGET_NAME)
    if _is_link(zip_path):
        raise ValueError(f"{OBPACK_ZIP_REL} 禁止符号链接")
    dom_vols = _collect_domain_volume_targets(root, vbase, vdisp)
    domain_target_disps = [f"{d_disp}/{OBPACK_TARGET_NAME}" for _, d_disp in dom_vols]
    if _is_link(target):
        raise ValueError(f"{root_target_disp} 禁止符号链接")
    all_pairs = [(target, root_target_disp)]
    for dvol, d_disp in dom_vols:
        dtarget = dvol / OBPACK_TARGET_NAME
        ddisp = f"{d_disp}/{OBPACK_TARGET_NAME}"
        if _is_link(dtarget):
            raise ValueError(f"{ddisp} 禁止符号链接")
        all_pairs.append((dtarget, ddisp))
    non_empty = [disp for p, disp in all_pairs if _is_non_empty_dir(p)]
    empty = [disp for p, disp in all_pairs if not _is_non_empty_dir(p)]
    return {
        "source": OBPACK_ZIP_REL,
        "has_pack": zip_path.is_file(),
        "target": root_target_disp,
        "domain_targets": domain_target_disps,
        "targets": [root_target_disp, *domain_target_disps],
        "non_empty_targets": non_empty,
        "empty_targets": empty,
    }


def prompt_obpack_overwrite(root, *, policy="auto", interactive=None, prompt_fn=None) -> bool:
    """Resolve whether deploy_obpack should overwrite pre-existing non-empty .obsidian directories."""
    if policy == "overwrite":
        return True
    if policy == "skip-existing":
        return False
    info = inspect_obpack_targets(root)
    if not info["has_pack"] or not info["non_empty_targets"]:
        return True
    is_tty = bool(sys.stdin.isatty() and sys.stderr.isatty()) if interactive is None else bool(interactive)
    if policy == "auto" and not is_tty:
        return True
    if not is_tty:
        return False
    targets_text = ", ".join(info["non_empty_targets"])
    msg = (
        f"检测到非空 .obsidian 目录（{targets_text}）。\n"
        f"是否使用 {OBPACK_ZIP_REL} 覆盖已有 .obsidian 配置？[y/N]: "
    )
    try:
        if prompt_fn is not None:
            ans = str(prompt_fn(msg) or "")
        else:
            print(msg, end="", file=sys.stderr, flush=True)
            ans = sys.stdin.readline()
    except (EOFError, KeyboardInterrupt, OSError):
        return False
    return ans.strip().lower() in ("y", "yes")


def deploy_obpack(root, check_only=False, read_only=False, overwrite_existing=True):
    """Deploy GewuSpace/obpack.zip into <volumes root>/.obsidian and each domain's <Domain>-data/.obsidian.

    When overwrite_existing is False, pre-existing non-empty .obsidian directories are preserved untouched while
    missing or empty .obsidian directories are still populated from the pack.
    A workspace without the archive is reported as absent, not an error.
    """
    root = Path(root).resolve()
    vbase, _, vdisp = _resolve_ws_volumes_info(root)
    zip_path = root / OBPACK_ZIP_REL
    target = vbase / OBPACK_TARGET_NAME
    root_target_disp = _vdisp_join(vdisp, OBPACK_TARGET_NAME)
    if _is_link(zip_path):
        raise ValueError(f"{OBPACK_ZIP_REL} 禁止符号链接")
    dom_vols = _collect_domain_volume_targets(root, vbase, vdisp)
    domain_target_disps = [f"{d_disp}/{OBPACK_TARGET_NAME}" for _, d_disp in dom_vols]
    result = {
        "source": OBPACK_ZIP_REL,
        "target": root_target_disp,
        "domain_targets": domain_target_disps,
        "targets": [root_target_disp, *domain_target_disps],
        "status": "absent",
        "files": 0,
        "presets": [],
    }
    if not zip_path.is_file():
        return result
    if _is_link(target):
        raise ValueError(f"{root_target_disp} 禁止符号链接")
    for dvol, d_disp in dom_vols:
        dtarget = dvol / OBPACK_TARGET_NAME
        if _is_link(dtarget):
            raise ValueError(f"{d_disp}/{OBPACK_TARGET_NAME} 禁止符号链接")
    if read_only:
        result["status"] = "skipped-readonly"
        return result
    if check_only:
        result["status"] = "pending"
        return result
    if not overwrite_existing:
        all_pairs = [(target, root_target_disp)] + [
            (dvol / OBPACK_TARGET_NAME, f"{d_disp}/{OBPACK_TARGET_NAME}") for dvol, d_disp in dom_vols
        ]
        empty_pairs = [(p, d) for p, d in all_pairs if not _is_non_empty_dir(p)]
        skipped_disps = [d for p, d in all_pairs if _is_non_empty_dir(p)]
        if not empty_pairs:
            result["status"] = "skipped-existing"
            result["skipped_targets"] = skipped_disps
            return result
        with _safe_temp_dir(prefix="gewu-obpack-stage-") as td:
            stage_dir = Path(td)
            try:
                file_cnt, members = _safe_extract_obpack_zip(zip_path, stage_dir)
                result["files"] = file_cnt
            except zipfile.BadZipFile as exc:
                raise ValueError(f"{OBPACK_ZIP_REL} 不是合法的 zip 压缩包") from exc
            for tpath, tdisp in empty_pairs:
                _copy_tree_no_links(stage_dir, tpath, tdisp)
        result["status"] = "deployed-empty-only" if skipped_disps else "deployed"
        if skipped_disps:
            result["skipped_targets"] = skipped_disps
        seeded = _seed_claudian_launch_dir(root, vbase, members)
        if seeded:
            result["presets"].append(_vdisp_join(vdisp, seeded))
        return result
    try:
        file_cnt, members = _safe_extract_obpack_zip(zip_path, target)
        result["files"] = file_cnt
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{OBPACK_ZIP_REL} 不是合法的 zip 压缩包") from exc
    for dvol, d_disp in dom_vols:
        _copy_tree_no_links(target, dvol / OBPACK_TARGET_NAME, f"{d_disp}/{OBPACK_TARGET_NAME}")
    result["status"] = "deployed"
    seeded = _seed_claudian_launch_dir(root, vbase, members)
    if seeded:
        result["presets"].append(_vdisp_join(vdisp, seeded))
    return result


HOMEPAGES_ZIP_REL = "GewuSpace/homepages.zip"


def _load_homepages_pack(root: Path, stage_dir: Path) -> dict:
    """Safely extract GewuSpace/homepages.zip into stage_dir and return {domain_id: extracted_path}."""
    zip_path = root / HOMEPAGES_ZIP_REL
    if _is_link(zip_path):
        raise ValueError(f"{HOMEPAGES_ZIP_REL} 禁止符号链接")
    if not zip_path.is_file():
        return {}
    cm = _load_common()
    if cm is None or not hasattr(cm, "safe_extract_zip"):
        raise ValueError("E_COMMON_MODULE_MISSING: 缺少 GewuSpace/tools/_common.py 安全解压模块")
    try:
        _, members = cm.safe_extract_zip(zip_path, stage_dir, allow_exec_scripts=False, label=f"{HOMEPAGES_ZIP_REL} ")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{HOMEPAGES_ZIP_REL} 不是合法的 zip 压缩包") from exc
    except RuntimeError as exc:
        if str(exc).startswith("E_ZIP_"):
            raise ValueError(str(exc)) from exc
        raise
    out = {}
    for m in sorted(members):
        parts = m.split("/")
        if len(parts) == 2 and parts[1] == "Homepage.md" and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", parts[0]):
            fp = stage_dir / parts[0] / parts[1]
            if fp.is_file() and not _is_link(fp):
                out[parts[0]] = fp
    return out


def deploy_homepages(root, check_only=False, read_only=False, domain_ids=None):
    """Seed <Domain>-data/Homepage.md from GewuSpace/homepages.zip (fallback: <Domain>/templates/Homepage.md).

    Existing non-empty user Homepage.md files are preserved; symlinks anywhere on source or destination are refused.
    """
    root = Path(root).resolve()
    cm = _load_common()
    if domain_ids is not None:
        online_ids = [str(d).strip() for d in domain_ids if str(d).strip()]
    elif cm is not None and hasattr(cm, "_online_domain_ids"):
        online_ids = list(cm._online_domain_ids(root))
    else:
        skip_dirs = {
            "GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor",
            "instances", "build", "dist", "logs", "backups",
        }
        online_ids = [
            child.name
            for child in sorted(root.iterdir())
            if child.is_dir() and not _is_link(child) and not child.name.startswith(".") and child.name not in skip_dirs
            and ((child / "DOMAIN.md").is_file() or (child / "domain.yaml").is_file())
        ]
    seeded = []
    present = []
    pending = []
    with _safe_temp_dir(prefix="gewu-hp-stage-") as td:
        pack_map = _load_homepages_pack(root, Path(td))
        for did in sorted(dict.fromkeys(online_ids)):
            dom_dir = root / did
            hp_tpl = pack_map.get(did)
            if hp_tpl is None:
                cand = dom_dir / "templates/Homepage.md"
                if _is_link(dom_dir) or _is_link(dom_dir / "templates") or _is_link(cand):
                    raise ValueError(f"{did}/templates/Homepage.md 禁止符号链接")
                if cand.is_file():
                    hp_tpl = cand
            if hp_tpl is None:
                continue
            dvbase, _, dvdisp = _resolve_ws_volumes_info(root, did)
            if _is_link(dvbase):
                raise ValueError(f"{dvdisp} 禁止符号链接")
            dvol = dvbase / f"{did}-data"
            dvol_disp = _vdisp_join(dvdisp, f"{did}-data")
            hp_dst = dvol / "Homepage.md"
            hp_disp = _vdisp_join(dvol_disp, "Homepage.md")
            if _is_link(dvol) or _is_link(hp_dst):
                raise ValueError(f"{hp_disp} 禁止符号链接")
            if hp_dst.is_file() and hp_dst.stat().st_size > 0:
                present.append(hp_disp)
                continue
            if read_only or check_only:
                pending.append(hp_disp)
                continue
            dvol.mkdir(parents=True, exist_ok=True)
            _atomic_write(hp_dst, hp_tpl.read_text(encoding="utf-8"))
            seeded.append(hp_disp)
    status = (
        "skipped-readonly"
        if read_only and pending
        else ("pending" if check_only and pending else ("seeded" if seeded else ("present" if present else "absent")))
    )
    return {
        "source": HOMEPAGES_ZIP_REL if (root / HOMEPAGES_ZIP_REL).is_file() else "domain-templates",
        "status": status,
        "seeded": seeded,
        "present": present,
        "pending": pending,
    }


def prepare(root, with_browser=False, check_only=False, offline=False, skip_git_init=False, obpack_policy="auto"):
    root = root.resolve()
    read_only = _effective_mount_mode(root) == "ro"
    volume = _resolve_ws_volumes_root(root, "GewuTicket") / "GewuTicket-data"
    gitignore_status = ensure_gitignore(root, check_only=(check_only or read_only))
    ticket = "not-present"
    has_kernel_ticket = (
        ((root / "GewuTicket/DOMAIN.md").is_file() and (root / "GewuTicket/runtime/kernel/cli.py").is_file())
        or ((root / "GewuTicket/domain.yaml").is_file() and (root / "GewuTicket/runtime/l1_kernel/facade_cli.py").is_file())
    )
    if has_kernel_ticket:
        has_scope = volume.is_dir() and any(
            p.is_dir() and not p.name.startswith((".", "_")) for p in volume.iterdir()
        )
        if check_only or read_only:
            ticket = "present" if has_scope else ("readonly-not-initialized" if read_only else "not-initialized")
        else:
            if not has_scope:
                admin_cfg = root / ".runtime/identity/admin.json"
                if admin_cfg.is_file() and not os.environ.get("GEWU_ADMIN_TOKEN") and not os.environ.get("GEWU_ACTOR"):
                    ticket = "admin-protected-not-initialized"
                else:
                    init_actor = os.environ.get("GEWU_ACTOR", "").strip() or "User"
                    proc = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", *_pycache_args(root), root / "gewu", "ticket", "ops", "--scope", "WS-0001", "--mode", "init-scope", "--actor", init_actor],
                        cwd=root,
                        capture_output=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                    )
                    try:
                        ok_init = proc.returncode == 0 and bool(json.loads(proc.stdout or "{}").get("ok"))
                    except json.JSONDecodeError:
                        ok_init = False
                    if not ok_init:
                        raise ValueError("工单卷初始化失败，请检查 ticket capabilities")
                    ticket = "initialized"
            else:
                ticket = "present"
    research_vol_status = "not-present"
    has_kernel_research = (root / "GewuResearch/DOMAIN.md").is_file() and (root / "GewuResearch/runtime/kernel/cli.py").is_file()
    if has_kernel_research:
        research_vol = _resolve_ws_volumes_root(root, "GewuResearch") / "GewuResearch-data"
        has_research_bases = (research_vol / "00-index/00-工作台导航.base").is_file() and (research_vol / "90-system/scope.json").is_file()
        if check_only or read_only:
            research_vol_status = "present" if has_research_bases else ("readonly-not-initialized" if read_only else "not-initialized")
        else:
            admin_cfg = root / ".runtime/identity/admin.json"
            if not has_research_bases and admin_cfg.is_file() and not os.environ.get("GEWU_ADMIN_TOKEN") and not os.environ.get("GEWU_ACTOR"):
                research_vol_status = "admin-protected-not-initialized"
            else:
                if not has_research_bases:
                    init_actor = os.environ.get("GEWU_ACTOR", "").strip() or "User"
                    aproc = subprocess.run(
                        [sys.executable, "-I", "-X", "utf8", *_pycache_args(root), root / "gewu", "research", "ops", "--scope", "default", "--mode", "init-scope", "--actor", init_actor],
                        cwd=root,
                        capture_output=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=30,
                    )
                    try:
                        ok_ainit = aproc.returncode == 0 and bool(json.loads(aproc.stdout or "{}").get("ok"))
                    except json.JSONDecodeError:
                        ok_ainit = False
                    if not ok_ainit:
                        raise ValueError("知识库卷 GewuResearch-data 初始化失败，请检查 research capabilities")
                    research_vol_status = "initialized"
                else:
                    research_vol_status = "present"
    vol_git = prepare_git(root, check_only, skip_git_init, read_only=read_only)
    ob_overwrite = True if (check_only or read_only) else prompt_obpack_overwrite(root, policy=obpack_policy)
    obpack = deploy_obpack(root, check_only=check_only, read_only=read_only, overwrite_existing=ob_overwrite)
    homepages = deploy_homepages(root, check_only=check_only, read_only=read_only)
    parent = root / ".runtime/install-env/js"
    dest = parent / "toolchain"
    if _has_symlink_under(dest, root):
        raise ValueError("隔离工具目录包含符号链接")
    if not check_only and not read_only:
        parent.mkdir(parents=True, exist_ok=True)
    if with_browser and not dest.exists() and not check_only and not read_only:
        if offline:
            raise ValueError("离线模式无法首次下载浏览器环境")
        tmp = Path(tempfile.mkdtemp(dir=parent))
        try:
            stage = tmp / "toolchain"
            stage.mkdir()
            install_browser(stage)
            rename_with_retry(stage, dest)
        finally:
            for attempt in range(5):
                try:
                    if tmp.exists():
                        shutil.rmtree(tmp)
                        break
                except PermissionError:
                    if attempt == 4:
                        shutil.rmtree(tmp, ignore_errors=True)
                    else:
                        time.sleep(0.5)
    ready = (dest / ("node.exe" if os.name == "nt" else "node")).is_file() and (dest / "node_modules/playwright/cli.js").is_file() and (dest / "browsers").is_dir()
    if with_browser and not ready and not read_only:
        raise ValueError("隔离浏览器工具链尚未就绪")
    return {
        "ticket_volume": ticket,
        "research_volume": research_vol_status,
        "volume_git": vol_git,
        "obpack": obpack,
        "homepages": homepages,
        "browser": "installed" if ready else "not-installed",
        "gitignore": gitignore_status,
        "mount_mode": "ro" if read_only else "rw",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--with-browser", dest="with_browser", action="store_true", default=False)
    parser.add_argument("--skip-browser", dest="with_browser", action="store_false")
    for option in ("check-only", "offline", "skip-git-init"):
        parser.add_argument("--" + option, action="store_true")
    parser.add_argument(
        "--obpack-policy",
        choices=("auto", "ask", "overwrite", "skip-existing"),
        default="auto",
    )
    args = parser.parse_args()
    try:
        result = prepare(
            args.workspace,
            args.with_browser,
            args.check_only,
            args.offline,
            args.skip_git_init,
            obpack_policy=args.obpack_policy,
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(_redact(str(exc), args.workspace.resolve()), file=sys.stderr)
        raise SystemExit(2)
    print(json.dumps(result))
