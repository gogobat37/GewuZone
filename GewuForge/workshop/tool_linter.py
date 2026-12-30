"""Static AST, security & dual-layer anti-bloat budget linter for domain tools/*.py and hooks/*.py (kernel-04 §2.3)."""
from __future__ import annotations
from contextlib import contextmanager
import ast, concurrent.futures, hashlib, io, json, os, re, shutil, subprocess, sys, tempfile, tokenize
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple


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

MAX_TOOL_LINES = 150
MAX_STD_EFFECTIVE_LINES = 150
MAX_STD_PHYSICAL_LINES = 200
MAX_HEAVY_EFFECTIVE_LINES = 260
MAX_HEAVY_PHYSICAL_LINES = 320
MAX_STD_OPS_EFFECTIVE_LINES = 360
MAX_STD_OPS_PHYSICAL_LINES = 450
MAX_FREE_DOCSTRING_LINES = 24
MAX_HEAVY_TOOLS_PER_DOMAIN = 2
MAX_ASSISTED_TOOLS_PER_DOMAIN = 6
MAX_ASSISTED_EFFECTIVE_LINES_PER_DOMAIN = 800
MAX_DECLARATIVE_HOOKS_PER_DOMAIN = 2
MAX_DOMAIN_AGENTS_MD_BYTES = 6500
MAX_DECLARATIVE_SKILLS = 10
MAX_DECLARATIVE_DOMAIN_FILES = 40
MAX_DECLARATIVE_DOMAIN_BYTES = 180_000
MAX_ASSISTED_SKILLS = 14
MAX_ASSISTED_DOMAIN_FILES = 55
MAX_ASSISTED_DOMAIN_BYTES = 450_000
BUDGET_HEADER_SCAN_LINES = 10
BUDGET_DIRECTIVE_RE = re.compile(r"^\s*#\s*gewu-budget:\s*([A-Za-z0-9_-]+)\s*$")

STD_OPS_TOOLS = frozenset({
    "assets_tidy.py",
    "workbench.py",
    "volume_git.py",
    "usecase_store.py",
    "cockpit_stage.py",
    "trial_drive.py",
    "diag_drive.py",
    "doc2md.py",
    "md_style.py",
    "mermaid_lint.py",
    "obsidian_sync.py",
    "base_kanban.py",
    "system_layout.py",
    "tool_sdk.py",
    "sys_git_verify.py",
})
GENERIC_SKILL_SUFFIXES = frozenset({
    "style",
    "mermaid",
    "obsidian",
    "usecase",
    "volume-git",
    "trial",
    "fmt-convert",
    "walkthrough",
    "diagnose",
    "base-kanban",
    "system-layout",
    "workbench",
})
DEFAULT_CATALOG_TOOLS = STD_OPS_TOOLS | frozenset({
    "check_proto_dom.py",
    "check_ticket_vol.py",
})
# Pre-expansion legacy scripts in online domains & packs/ tracked for transparent AST warnings
# without breaking `forge check --target all` or `pack-catalog`; any NEW script outside this
# legacy set is strictly blocked from semicolon-golfing (`E_SEMICOLON_GOLF_FORBIDDEN`).
_LEGACY_PRE_EXPANSION_SCRIPTS = frozenset({
    "bundle_export.py", "handoff_archive.py", "handoff_contracts.py", "tour_player.py",
    "draft_pack.py", "fmt_batch.py", "fmt_convert.py", "fmt_pdf.py", "fmt_sanitize.py",
    "corpus_scan.py", "graph_engine.py", "graph_search.py", "moc_weave.py",
    "slice_batch.py", "slice_blocks.py", "slice_build.py", "slice_impact.py", "slice_query.py",
    "url_helper.py", "web_harvest.py",
    "check_card_style.py", "check_report_citations.py",
    "audit_checks_compliance.py", "audit_checks_naming.py", "audit_runner.py",
    "check_acceptance_receipt.py", "check_proto_dom.py", "fixture_check.py", "intake_dropzone.py", "proto_replay.py",
})
FORBIDDEN_IMPORTS = frozenset({
    "runtime", "kernel", "l1_kernel", "l2_adapters", "builtins", "importlib", "runpy",
    "ctypes", "_ctypes", "cffi", "pty", "timeit", "pydoc", "pkgutil", "code", "codeop",
    "cProfile", "profile", "pdb", "bdb", "doctest", "zipimport", "marshal", "pickle",
    "_pickle", "shelve", "imp", "modulefinder", "trace", "inspect", "gc", "_socket",
    "concurrent", "multiprocessing", "_posixsubprocess",
})
FORBIDDEN_HOOK_IMPORTS = frozenset({
    "subprocess", "multiprocessing", "_posixsubprocess", "socket", "_socket", "ssl",
    "urllib", "http", "ftplib", "smtplib", "telnetlib", "xmlrpc", "webbrowser",
    "asyncio", "concurrent", "threading", "socketserver", "shutil", "tempfile",
})
ALLOWED_HOOK_IMPORTS = frozenset({
    "__future__", "argparse", "collections", "csv", "dataclasses", "datetime",
    "difflib", "enum", "fnmatch", "functools", "hashlib", "html", "io", "ipaddress",
    "itertools", "json", "math", "os", "pathlib", "re", "stat", "statistics",
    "string", "sys", "textwrap", "time", "typing", "unicodedata", "xml", "zipfile",
})
FORBIDDEN_CALLS = frozenset({
    "eval", "exec", "compile", "__import__", "breakpoint",
    "vars", "globals", "locals", "setattr", "delattr", "attrgetter", "methodcaller",
    "system", "popen", "posix_spawn", "posix_spawnp",
})
FORBIDDEN_ATTR_CALLS = frozenset({
    "eval", "exec", "compile", "__import__", "import_module", "exec_module", "run_module", "run_path",
    "system", "popen", "popen2", "popen3", "popen4", "posix_spawn", "posix_spawnp",
    "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe",
    "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe", "fork", "forkpty",
    "attrgetter", "methodcaller",
})
FORBIDDEN_DUNDER_ATTRS = frozenset({
    "__builtins__", "__subclasses__", "__loader__", "__spec__",
    "__dict__", "__globals__", "__locals__", "__class__", "__bases__", "__mro__",
    "__code__", "__closure__", "__func__", "__self__",
    "__getattribute__", "__setattr__", "__delattr__", "__reduce__", "__reduce_ex__", "__init_subclass__",
})
_SUBPROC_FUNCS = frozenset({"run", "Popen", "call", "check_call", "check_output"})
_HOOK_FS_WRITE_ATTRS = frozenset({"write_text", "write_bytes", "unlink", "rmdir", "rename", "chmod", "mkdir", "makedirs", "removedirs", "symlink_to", "hardlink_to", "touch"})
_OS_WRITE_ATTRS = frozenset({
    "remove", "replace", "unlink", "rmdir", "rename", "renames", "chmod", "fchmod",
    "chown", "lchown", "fchown", "mkdir", "makedirs", "removedirs", "symlink", "link",
    "truncate", "ftruncate", "open", "write", "pwrite", "writev", "fdopen", "mkfifo",
    "mknod", "utime", "sendfile", "copy_file_range", "dup", "dup2",
})
_IO_WRITE_ATTRS = frozenset({"FileIO", "BufferedWriter", "BufferedRandom", "BufferedRWPair"})
_WRITE_MODE_CHARS = ("w", "a", "+", "x")
PARTITION_MD_WRITE_RE = re.compile(r"(?:^|/)(?:10|20|30|40|50|70|80)-[A-Za-z0-9_-]+/.*\.md\b")
DIRECT_VOL_PATH_RE = re.compile(
    r"(?:^|/)(?:00-index|(?:10|20|30|40|50|70|80)-[A-Za-z0-9_-]+|90-system/(?:state|fixtures|assets|decisions|reports|archives|attachments|slices))(?:/|$|\.[A-Za-z0-9]+)"
)
_PARTITION_MD_PRECHECK_RE = re.compile(r"(?:10|20|30|40|50|70|80)-[A-Za-z0-9_-]+/.*\.md")
_DIRECT_VOL_PRECHECK_RE = re.compile(
    r"(?:00-index|(?:10|20|30|40|50|70|80)-[A-Za-z0-9_-]+|90-system/(?:state|fixtures|assets|decisions|reports|archives|attachments|slices))"
)
_SHUTIL_WRITE_DST2_ATTRS = frozenset({"copy", "copy2", "copyfile", "copytree", "move"})
_ATOMIC_WRITE_HELPER_NAMES = frozenset({"atomic_write", "_atomic_write", "atomic_write_text", "_atomic_write_text", "atomic_write_bytes", "_atomic_write_bytes"})
_DOC_TOOL_REF_RE = re.compile(r"(?<![A-Za-z0-9_./<>-])([A-Za-z0-9_-]+/)?(tools|hooks)/([a-z][a-z0-9_]*\.py)\b")
_DOC_MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_DOC_LOCAL_PREFIXES = ("skills/", "rules/", "tools/", "hooks/", "rubrics/", "usecases/", "schema/")
_PROBE_ENV_KEEP = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "LC_ALL")


def _sha16_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


_CATALOG_HASH_SNAP: Optional[Tuple[Tuple[Tuple[str, int, int], ...], Dict[str, str]]] = None
_LINTER_SELF_SHA16: Optional[str] = None
_TOOL_LINT_CACHE_LOADED = False
_TOOL_LINT_OK_CACHE: Dict[str, Dict[str, Any]] = {}
_TOOL_LINT_DIRTY = False
_IMPORT_MODS_BY_SHA: Dict[str, List[str]] = {}


def _linter_self_sha16() -> str:
    global _LINTER_SELF_SHA16
    if _LINTER_SELF_SHA16 is None:
        try:
            _LINTER_SELF_SHA16 = _sha16_bytes(Path(__file__).resolve().read_bytes())
        except OSError:
            _LINTER_SELF_SHA16 = "v1"
    return _LINTER_SELF_SHA16


def _tool_lint_cache_file() -> Path:
    return Path(__file__).resolve().parents[2] / ".runtime" / "pycache" / "tool-lint-v1.json"


def _load_tool_lint_cache() -> None:
    global _TOOL_LINT_CACHE_LOADED
    if _TOOL_LINT_CACHE_LOADED:
        return
    _TOOL_LINT_CACHE_LOADED = True
    cf = _tool_lint_cache_file()
    if not cf.is_file() or cf.is_symlink():
        return
    try:
        obj = json.loads(cf.read_text("utf-8"))
        if (
            isinstance(obj, dict)
            and obj.get("schema") == "gewu.tool-lint-cache/v1"
            and str(obj.get("linter_sha16") or "") == _linter_self_sha16()
        ):
            entries = obj.get("ok_entries") or {}
            if isinstance(entries, dict):
                for k, v in entries.items():
                    if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("metrics"), dict):
                        _TOOL_LINT_OK_CACHE[k] = v
            imp_map = obj.get("imports_by_sha") or {}
            if isinstance(imp_map, dict):
                for sk, sv in imp_map.items():
                    if isinstance(sk, str) and isinstance(sv, list):
                        _IMPORT_MODS_BY_SHA[sk] = [str(x) for x in sv]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass


def _flush_tool_lint_cache() -> None:
    global _TOOL_LINT_DIRTY
    if not _TOOL_LINT_DIRTY:
        return
    if str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() not in ("", "rw"):
        return
    cf = _tool_lint_cache_file()
    if not cf.parent.is_dir() or cf.parent.is_symlink():
        return
    try:
        keep_entries = dict(list(_TOOL_LINT_OK_CACHE.items())[-1024:])
        keep_imps = dict(list(_IMPORT_MODS_BY_SHA.items())[-1024:])
        tmp_f = cf.parent / f".{cf.name}.{os.getpid()}.tmp"
        tmp_f.write_text(
            json.dumps(
                {
                    "schema": "gewu.tool-lint-cache/v1",
                    "linter_sha16": _linter_self_sha16(),
                    "ok_entries": keep_entries,
                    "imports_by_sha": keep_imps,
                },
                ensure_ascii=False,
            ) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_f, cf)
        _TOOL_LINT_DIRTY = False
    except OSError:
        pass


def _catalog_tool_hashes() -> Dict[str, str]:
    global _CATALOG_HASH_SNAP
    cat_dir = Path(__file__).resolve().parents[1] / "substrate" / "tool-catalog"
    if not cat_dir.is_dir():
        return {}
    sig_items: List[Tuple[str, int, int]] = []
    files_list: List[Path] = []
    for p in sorted(cat_dir.glob("*.py")):
        if p.is_file() and not p.is_symlink():
            st = p.stat()
            sig_items.append((p.name, int(st.st_mtime_ns), int(st.st_size)))
            files_list.append(p)
    sig = tuple(sig_items)
    if _CATALOG_HASH_SNAP is not None and _CATALOG_HASH_SNAP[0] == sig:
        return dict(_CATALOG_HASH_SNAP[1])
    out = {p.name: _sha16_bytes(p.read_bytes()) for p in files_list}
    _CATALOG_HASH_SNAP = (sig, out)
    return dict(out)


def _collect_docstring_spans(tree: ast.AST) -> Set[Tuple[Tuple[int, int], Tuple[int, int]]]:
    spans: Set[Tuple[Tuple[int, int], Tuple[int, int]]] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
                and first.end_lineno is not None
                and first.end_col_offset is not None
            ):
                spans.add(((first.lineno, first.col_offset), (first.end_lineno, first.end_col_offset)))
                spans.add(((first.value.lineno, first.value.col_offset), (first.value.end_lineno or first.end_lineno, first.value.end_col_offset or first.end_col_offset)))
    return spans


def measure_tool_budget(raw: str, tree: Optional[ast.AST] = None) -> Dict[str, Any]:
    norm = raw.replace("\r\n", "\n")
    lines = norm.splitlines()
    physical_lines = len(lines)
    tier = "standard"
    tier_error = ""
    for ln in lines[:BUDGET_HEADER_SCAN_LINES]:
        m = BUDGET_DIRECTIVE_RE.match(ln)
        if m:
            raw_tier = m.group(1).strip().lower()
            if raw_tier in ("standard", "heavy", "std-ops"):
                tier = raw_tier
            else:
                tier_error = f"未知的 gewu-budget 档位 '{m.group(1)}'（仅支持 standard | heavy | std-ops）"
            break

    parsed = tree if tree is not None else ast.parse(norm)
    ast_statements = sum(1 for n in ast.walk(parsed) if isinstance(n, ast.stmt))
    doc_spans = _collect_docstring_spans(parsed)
    code_lines: Set[int] = set()
    doc_lines: Set[int] = set()
    semicolon_count = 0
    skip_types = {
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.COMMENT,
        tokenize.ENDMARKER,
        tokenize.ENCODING,
    }
    for tok in tokenize.generate_tokens(io.StringIO(norm).readline):
        if tok.type in skip_types:
            continue
        if tok.type == tokenize.OP and tok.string == ";":
            semicolon_count += 1
        if tok.type == tokenize.STRING and (tok.start, tok.end) in doc_spans:
            for lno in range(tok.start[0], tok.end[0] + 1):
                doc_lines.add(lno)
            continue
        for lno in range(tok.start[0], tok.end[0] + 1):
            code_lines.add(lno)

    pure_doc_lines = len(doc_lines - code_lines)
    extra_doc_lines = max(0, pure_doc_lines - MAX_FREE_DOCSTRING_LINES)
    effective_lines = len(code_lines) + extra_doc_lines

    if tier == "std-ops":
        max_eff, max_phys = MAX_STD_OPS_EFFECTIVE_LINES, MAX_STD_OPS_PHYSICAL_LINES
    elif tier == "heavy":
        max_eff, max_phys = MAX_HEAVY_EFFECTIVE_LINES, MAX_HEAVY_PHYSICAL_LINES
    else:
        max_eff, max_phys = MAX_STD_EFFECTIVE_LINES, MAX_STD_PHYSICAL_LINES
    logical_effective_lines = max(effective_lines, ast_statements)
    ast_budget_exceeded = ast_statements > max_eff
    warnings: List[str] = []
    if ast_budget_exceeded:
        warnings.append(
            f"W_AST_BUDGET_EXCEEDED: AST 语句数超出档位有效行上限（ast_statements={ast_statements} > {max_eff}，物理有效行={effective_lines}，档位={tier}）"
        )
    if semicolon_count > 0:
        warnings.append(
            f"W_SEMICOLON_PACKING_DETECTED: 检出 {semicolon_count} 处分号 ';' 单行语句拼接（ast_statements={ast_statements}）"
        )
    return {
        "tier": tier,
        "tier_error": tier_error,
        "effective_lines": effective_lines,
        "logical_effective_lines": logical_effective_lines,
        "docstring_lines": pure_doc_lines,
        "physical_lines": physical_lines,
        "ast_statements": ast_statements,
        "ast_budget_exceeded": ast_budget_exceeded,
        "semicolon_count": semicolon_count,
        "max_effective_lines": max_eff,
        "max_physical_lines": max_phys,
        "warnings": warnings,
    }


def _is_vol_path_literal(s: str) -> bool:
    return bool(s and "(?:" not in s and "\\b" not in s and DIRECT_VOL_PATH_RE.search(s))


def inspect_tool_file(
    py_path: Path,
    rel_label: str,
    *,
    run_help_probe: bool = True,
    enforce_stateless_sandbox: bool = False,
    io_mode: str = "",
    forbid_semicolons: Optional[bool] = None,
    enforce_ast_budget: Optional[bool] = None,
    _defer_cache_flush: bool = False,
) -> Tuple[List[str], Dict[str, Any]]:
    global _TOOL_LINT_DIRTY
    errors: List[str] = []
    empty_metrics: Dict[str, Any] = {
        "tier": "standard",
        "tier_error": "",
        "effective_lines": 0,
        "logical_effective_lines": 0,
        "docstring_lines": 0,
        "physical_lines": 0,
        "ast_statements": 0,
        "ast_budget_exceeded": False,
        "semicolon_count": 0,
        "max_effective_lines": MAX_STD_EFFECTIVE_LINES,
        "max_physical_lines": MAX_STD_PHYSICAL_LINES,
        "warnings": [],
    }
    if py_path.is_symlink():
        return [f"{rel_label}: 禁止使用符号链接脚本"], empty_metrics
    stem_has_dash = "-" in py_path.stem
    if stem_has_dash:
        errors.append(f"{rel_label}: 脚本文件名连接符须使用 '_'，禁止使用 '-'")
    is_hook = rel_label.startswith("hooks/") or py_path.parent.name == "hooks"
    is_init_name = py_path.name == "__init__.py"
    is_cat_std = (
        py_path.parent.name in ("tool-catalog", "std-ops", "_bundled_std_ops")
        or rel_label.startswith(("tool-catalog/", "std-ops/", "GewuSpace/tools/std-ops/"))
        or (py_path.name == "tool_sdk.py" and py_path.parent.name == "packs")
    )
    eff_no_semi = bool(forbid_semicolons) if forbid_semicolons is not None else is_cat_std
    eff_ast_strict = bool(enforce_ast_budget) if enforce_ast_budget is not None else is_cat_std
    raw_bytes = py_path.read_bytes()
    raw_sha = _sha16_bytes(raw_bytes)
    _load_tool_lint_cache()
    cache_key = (
        f"py{sys.version_info[0]}.{sys.version_info[1]}|{'1' if is_init_name else '0'}|"
        f"{'1' if is_hook else '0'}|{'1' if enforce_stateless_sandbox else '0'}|"
        f"{'1' if is_cat_std else '0'}|{'1' if eff_no_semi else '0'}|"
        f"{'1' if eff_ast_strict else '0'}|{io_mode}|{raw_sha}"
    )
    if not stem_has_dash and cache_key in _TOOL_LINT_OK_CACHE:
        cached_m = dict(_TOOL_LINT_OK_CACHE[cache_key]["metrics"])
        is_empty_init_c = is_init_name and int(cached_m.get("effective_lines", 0)) == 0
        if run_help_probe and not is_empty_init_c:
            return _run_help_probe(py_path, rel_label), cached_m
        return [], cached_m

    raw = raw_bytes.decode("utf-8")
    norm = raw.replace("\r\n", "\n")
    try:
        tree = ast.parse(norm, filename=rel_label)
    except SyntaxError as exc:
        return [f"{rel_label}: Python 语法错误（L{exc.lineno}: {exc.msg}）"], {**empty_metrics, "physical_lines": len(norm.splitlines())}

    metrics = measure_tool_budget(norm, tree)
    metrics["warnings"] = [f"{rel_label}: {w}" for w in (metrics.get("warnings") or [])]
    if metrics["tier_error"]:
        errors.append(f"{rel_label}: {metrics['tier_error']}")
    if metrics["tier"] == "std-ops" and not (is_cat_std and py_path.name in STD_OPS_TOOLS):
        errors.append(f"{rel_label}: gewu-budget 档位 'std-ops' 仅限空间共享标准运维工具使用（业务域请使用 standard | heavy）")
    if (eff_no_semi or metrics["tier"] == "std-ops") and metrics["semicolon_count"] > 0:
        errors.append(
            f"{rel_label}: E_SEMICOLON_PACKING_FORBIDDEN: 禁止使用分号 ';' 单行压行拼写（检出 {metrics['semicolon_count']} 处），请恢复清晰多行结构"
        )
    if (eff_ast_strict or metrics["tier"] == "std-ops") and metrics["ast_statements"] > metrics["max_effective_lines"]:
        errors.append(
            f"{rel_label}: E_AST_BUDGET_EXCEEDED: AST 逻辑语句数超限（{metrics['ast_statements']} > {metrics['max_effective_lines']} 语句上限，档位={metrics['tier']}）"
        )
    if (
        not is_cat_std
        and metrics["tier"] != "std-ops"
        and py_path.name not in _LEGACY_PRE_EXPANSION_SCRIPTS
        and metrics["semicolon_count"] > 0
        and metrics["ast_statements"] > metrics["max_effective_lines"]
    ):
        errors.append(
            f"{rel_label}: E_SEMICOLON_GOLF_FORBIDDEN: 禁止新增脚本使用分号 ';' 压行高尔夫绕过代码预算（检出分号={metrics['semicolon_count']}，AST 语句={metrics['ast_statements']}/{metrics['max_effective_lines']}）"
        )
    if metrics["effective_lines"] > metrics["max_effective_lines"]:
        errors.append(
            f"{rel_label}: 有效代码行超限（{metrics['effective_lines']} > {metrics['max_effective_lines']} 行上限，档位={metrics['tier']}）"
        )
    if metrics["physical_lines"] > metrics["max_physical_lines"]:
        errors.append(
            f"{rel_label}: 物理总行数超限（{metrics['physical_lines']} > {metrics['max_physical_lines']} 行上限，档位={metrics['tier']}）"
        )

    is_empty_pkg_init = is_init_name and metrics["effective_lines"] == 0
    has_help_support = ("argparse" in norm) or ("--help" in norm) or ("-h" in norm)
    if not is_empty_pkg_init and not has_help_support:
        errors.append(f"{rel_label}: 缺少无副作用 --help 参数处理（建议使用 argparse）")

    all_forbidden_syms = FORBIDDEN_CALLS | FORBIDDEN_ATTR_CALLS | FORBIDDEN_DUNDER_ATTRS
    re_names: Set[str] = set()
    os_names: Set[str] = set()
    shutil_names: Set[str] = set()
    io_names: Set[str] = set()
    open_fn_names: Set[str] = {"open"}
    zipfile_names: Set[str] = set()
    zipfile_cls_names: Set[str] = set()
    has_zipfile_import = False
    subproc_names: Set[str] = set()
    subproc_fns: Set[str] = set()
    shadowed_names: Set[str] = set()
    tainted_vol_vars: Set[str] = set()
    direct_getattr_func_ids: Set[int] = set()
    assign_nodes: List[ast.Assign] = []
    cand_import_mods: Set[str] = set()
    has_vol_lit_in_file = bool(_DIRECT_VOL_PRECHECK_RE.search(norm))
    has_part_lit_in_file = bool(_PARTITION_MD_PRECHECK_RE.search(norm))
    has_write_or_open = ("write" in norm) or ("open(" in norm)

    for pre in ast.walk(tree):
        if isinstance(pre, ast.Import):
            for al in pre.names:
                top_m = al.name.split(".", 1)[0]
                cand_import_mods.add(top_m)
                bnd = al.asname or top_m
                if al.name == "re":
                    re_names.add(bnd)
                else:
                    shadowed_names.add(bnd)
                if al.name == "os":
                    os_names.add(bnd)
                if al.name == "shutil":
                    shutil_names.add(bnd)
                if al.name == "io":
                    io_names.add(bnd)
                if al.name == "zipfile":
                    zipfile_names.add(bnd)
                    has_zipfile_import = True
                if al.name == "subprocess":
                    subproc_names.add(bnd)
        elif isinstance(pre, ast.ImportFrom):
            if pre.module:
                cand_import_mods.add(pre.module.split(".", 1)[0])
            for al in pre.names:
                cand_import_mods.add(al.name)
                bnd = al.asname or al.name
                shadowed_names.add(bnd)
                if (pre.module or "") == "subprocess" and al.name in _SUBPROC_FUNCS:
                    subproc_fns.add(bnd)
                if (pre.module or "") == "io" and al.name == "open":
                    open_fn_names.add(bnd)
                if (pre.module or "") == "zipfile":
                    has_zipfile_import = True
                    if al.name == "ZipFile":
                        zipfile_cls_names.add(bnd)
        elif isinstance(pre, ast.Assign):
            assign_nodes.append(pre)
            has_vol_lit = has_vol_lit_in_file and any(
                isinstance(sn, ast.Constant) and isinstance(sn.value, str) and _is_vol_path_literal(sn.value)
                for sn in ast.walk(pre.value)
            )
            for tgt in pre.targets:
                if isinstance(tgt, ast.Name):
                    shadowed_names.add(tgt.id)
                    if has_vol_lit:
                        tainted_vol_vars.add(tgt.id)
        elif isinstance(pre, ast.Call) and isinstance(pre.func, ast.Name) and pre.func.id == "getattr":
            direct_getattr_func_ids.add(id(pre.func))

    if raw_sha not in _IMPORT_MODS_BY_SHA:
        _IMPORT_MODS_BY_SHA[raw_sha] = sorted(cand_import_mods)
        _TOOL_LINT_DIRTY = True

    if tainted_vol_vars and assign_nodes:
        for _ in range(3):
            added = False
            for pre in assign_nodes:
                if any(isinstance(sn, ast.Name) and sn.id in tainted_vol_vars for sn in ast.walk(pre.value)):
                    for tgt in pre.targets:
                        if isinstance(tgt, ast.Name) and tgt.id not in tainted_vol_vars:
                            tainted_vol_vars.add(tgt.id)
                            added = True
            if not added:
                break

    def _expr_targets_protected_vol(expr: Optional[ast.AST]) -> Optional[str]:
        if expr is None or (not has_vol_lit_in_file and not tainted_vol_vars):
            return None
        for sn in ast.walk(expr):
            if has_vol_lit_in_file and isinstance(sn, ast.Constant) and isinstance(sn.value, str) and _is_vol_path_literal(sn.value):
                return sn.value
            if tainted_vol_vars and isinstance(sn, ast.Name) and sn.id in tainted_vol_vars:
                return f"${sn.id}"
        return None
    safe_re_names = re_names - shadowed_names

    def _is_unsafe_open_mode(m_node: Optional[ast.AST]) -> bool:
        if m_node is None:
            return False
        if not isinstance(m_node, ast.Constant) or not isinstance(m_node.value, str):
            return True
        return any(ch in m_node.value for ch in _WRITE_MODE_CHARS)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top in FORBIDDEN_IMPORTS:
                    errors.append(f"{rel_label}: 禁止 import 受限或封存微内核模块 '{alias.name}'")
                elif is_hook and (top in FORBIDDEN_HOOK_IMPORTS or top not in ALLOWED_HOOK_IMPORTS):
                    errors.append(f"{rel_label}: 只读门禁探针 hooks/ 禁止 import '{alias.name}'")
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".", 1)[0]
            if any(al.name == "*" for al in node.names):
                errors.append(f"{rel_label}: 禁止使用通配符导入 'from {node.module} import *'")
            if top in FORBIDDEN_IMPORTS:
                errors.append(f"{rel_label}: 禁止 from '{node.module}' import 受限或封存微内核模块")
            elif is_hook and (top in FORBIDDEN_HOOK_IMPORTS or (top and top not in ALLOWED_HOOK_IMPORTS)):
                errors.append(f"{rel_label}: 只读门禁探针 hooks/ 禁止 from '{node.module}' import")
            for alias in node.names:
                if alias.name in (FORBIDDEN_CALLS | FORBIDDEN_ATTR_CALLS | FORBIDDEN_DUNDER_ATTRS):
                    errors.append(f"{rel_label}: 禁止导入高危动态执行或系统命令符号 '{alias.name}'")
                elif is_hook and top == "os" and alias.name in _OS_WRITE_ATTRS:
                    errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止从 os 导入写盘或底层 fd 函数 '{alias.name}'")
                elif is_hook and top == "io" and alias.name in _IO_WRITE_ATTRS:
                    errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止从 io 导入底层写盘类 '{alias.name}'")
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_DUNDER_ATTRS:
                errors.append(f"{rel_label}: 禁止访问受限反射属性 '{node.attr}'")
            elif is_hook and (
                node.attr in _HOOK_FS_WRITE_ATTRS
                or (node.attr in _OS_WRITE_ATTRS and isinstance(node.value, ast.Name) and node.value.id in os_names)
                or (node.attr in _IO_WRITE_ATTRS and isinstance(node.value, ast.Name) and node.value.id in io_names)
            ):
                errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止调用写盘方法 '.{node.attr}'")
            elif node.attr in FORBIDDEN_ATTR_CALLS:
                is_re_compile = (
                    node.attr == "compile"
                    and isinstance(node.value, ast.Name)
                    and node.value.id in safe_re_names
                )
                if not is_re_compile:
                    errors.append(f"{rel_label}: 禁止访问或调用动态执行/系统命令属性 '.{node.attr}'")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_DUNDER_ATTRS:
                errors.append(f"{rel_label}: 禁止访问受限内置命名空间 '{node.id}'")
            elif node.id in FORBIDDEN_CALLS:
                errors.append(f"{rel_label}: 禁止引用或调用动态代码执行或反射函数 '{node.id}'")
            elif node.id == "getattr" and id(node) not in direct_getattr_func_ids:
                errors.append(f"{rel_label}: 禁止将 getattr 作为值别名传递或间接调用")
        elif isinstance(node, ast.Call):
            if (
                (isinstance(node.func, ast.Attribute) and node.func.attr == "TemporaryDirectory")
                or (isinstance(node.func, ast.Name) and node.func.id == "TemporaryDirectory")
            ):
                errors.append(
                    f"{rel_label}: E_UNSAFE_TEMPDIR_FORBIDDEN: 禁止在工具/钩子/技能包中直接使用 tempfile.TemporaryDirectory（Windows 沙箱受限 ACL 退出清理会触发 PermissionError 崩溃），请改用 tool_sdk.safe_temp_dir()"
                )
            if isinstance(node.func, ast.Name) and node.func.id == "getattr":
                if len(node.args) < 2 or not (isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
                    errors.append(f"{rel_label}: getattr() 属性名须为静态字符串字面量，禁止动态反射调用")
                elif node.args[1].value in all_forbidden_syms or node.args[1].value.startswith("__"):
                    errors.append(f"{rel_label}: 禁止通过 getattr() 获取高危或双下划线符号 '{node.args[1].value}'")
                elif is_hook and node.args[1].value in (_HOOK_FS_WRITE_ATTRS | _OS_WRITE_ATTRS | _IO_WRITE_ATTRS | frozenset({"open", "replace", "ZipFile"})):
                    errors.append(f"{rel_label}: 只读门禁探针 hooks/ 禁止通过 getattr() 获取写盘或文件写入方法 '{node.args[1].value}'")
            is_subproc_call = (
                (isinstance(node.func, ast.Attribute) and node.func.attr in _SUBPROC_FUNCS and isinstance(node.func.value, ast.Name) and node.func.value.id in subproc_names)
                or (isinstance(node.func, ast.Name) and node.func.id in subproc_fns)
            )
            for kw in node.keywords:
                if kw.arg is None and is_subproc_call:
                    errors.append(f"{rel_label}: 禁止向 subprocess 调用传入 **kwargs 动态解包参数")
                elif kw.arg == "shell" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False):
                    errors.append(f"{rel_label}: 禁止在子进程调用中开启 shell=True")
            if is_subproc_call and len(node.args) >= 8:
                errors.append(f"{rel_label}: subprocess 调用位置参数过多（请显式使用命名关键字参数）")
            if isinstance(node.func, ast.Attribute) and node.func.attr in ("write_text", "write_bytes"):
                if io_mode == "read_only":
                    errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: read_only 技能包禁止调用 '.{node.func.attr}'")
                if has_part_lit_in_file:
                    for sub_n in ast.walk(node.func.value):
                        if isinstance(sub_n, ast.Constant) and isinstance(sub_n.value, str) and PARTITION_MD_WRITE_RE.search(sub_n.value):
                            errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止在盒外脚本硬编码直写业务卡片分区 '{sub_n.value}'")
                if enforce_stateless_sandbox and (v_hit := _expr_targets_protected_vol(node.func.value)):
                    errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本直写正式数据卷路径 '{v_hit}'")
            if enforce_stateless_sandbox and isinstance(node.func, ast.Attribute):
                fa = node.func.attr
                if fa in ("unlink", "rmdir", "touch") and (v_hit := _expr_targets_protected_vol(node.func.value)):
                    errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本直接删除或修改正式数据卷路径 '{v_hit}'")
                elif fa == "replace" and len(node.args) == 1 and not node.keywords and (v_hit := _expr_targets_protected_vol(node.args[0])):
                    errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本 replace 覆写正式数据卷路径 '{v_hit}'")
                elif isinstance(node.func.value, ast.Name) and node.func.value.id in os_names:
                    if fa in ("replace", "rename", "renames") and len(node.args) >= 2 and (v_hit := _expr_targets_protected_vol(node.args[1])):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本 os.{fa} 写入正式数据卷路径 '{v_hit}'")
                    elif fa in ("unlink", "remove", "rmdir", "removedirs") and node.args and (v_hit := _expr_targets_protected_vol(node.args[0])):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本 os.{fa} 删除正式数据卷路径 '{v_hit}'")
                elif isinstance(node.func.value, ast.Name) and node.func.value.id in shutil_names:
                    if io_mode == "read_only" and fa in (*_SHUTIL_WRITE_DST2_ATTRS, "rmtree"):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: read_only 技能包禁止调用 'shutil.{fa}'")
                    if fa in _SHUTIL_WRITE_DST2_ATTRS and len(node.args) >= 2 and (v_hit := _expr_targets_protected_vol(node.args[1])):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本 shutil.{fa} 写入正式数据卷路径 '{v_hit}'")
                    elif fa == "rmtree" and node.args and (v_hit := _expr_targets_protected_vol(node.args[0])):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本 shutil.rmtree 删除正式数据卷路径 '{v_hit}'")
                elif fa == "atomic_write_sandbox":
                    if io_mode == "read_only":
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: read_only 技能包禁止调用 'atomic_write_sandbox'")
                    elif len(node.args) >= 2 and (v_hit := _expr_targets_protected_vol(node.args[1])):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止向正式数据卷路径调用写盘函数 '{v_hit}'")
            if enforce_stateless_sandbox and isinstance(node.func, ast.Name) and node.func.id in _ATOMIC_WRITE_HELPER_NAMES and node.args:
                if io_mode == "read_only":
                    errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: read_only 技能包禁止调用 '{node.func.id}'")
                elif v_hit := _expr_targets_protected_vol(node.args[0]):
                    errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本向正式数据卷写入 '{v_hit}'")
            if isinstance(node.func, ast.Name) and node.func.id in open_fn_names:
                has_star_kw = any(kw.arg is None for kw in node.keywords)
                mode_kw = next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
                m_node = node.args[1] if len(node.args) >= 2 else mode_kw
                if is_hook and (has_star_kw or _is_unsafe_open_mode(m_node)):
                    errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止以写模式或动态模式调用 {node.func.id}()")
                if io_mode == "read_only" and (has_star_kw or _is_unsafe_open_mode(m_node)):
                    errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: read_only 技能包禁止以写模式调用 {node.func.id}()")
                if len(node.args) >= 1 and _is_unsafe_open_mode(m_node):
                    a0 = node.args[0]
                    if isinstance(a0, ast.Constant) and isinstance(a0.value, str) and PARTITION_MD_WRITE_RE.search(a0.value):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止在盒外脚本硬编码直写业务卡片分区 '{a0.value}'")
                    elif enforce_stateless_sandbox and (v_hit := _expr_targets_protected_vol(a0)):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本 open() 直写正式数据卷路径 '{v_hit}'")
            if enforce_stateless_sandbox and not is_hook and isinstance(node.func, ast.Attribute) and node.func.attr == "open":
                mode_kw = next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
                m_node = (node.args[0] if (node.args and not has_zipfile_import) else (node.args[1] if len(node.args) >= 2 else mode_kw))
                if _is_unsafe_open_mode(m_node):
                    if io_mode == "read_only":
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: read_only 技能包禁止以写模式调用 .open()")
                    elif v_hit := _expr_targets_protected_vol(node.func.value):
                        errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 禁止盒外脚本 Path.open() 直写正式数据卷路径 '{v_hit}'")
            if is_hook and isinstance(node.func, ast.Attribute) and node.func.attr == "open":
                has_star_kw = any(kw.arg is None for kw in node.keywords)
                mode_kw = next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
                if isinstance(node.func.value, ast.Name) and node.func.value.id in io_names:
                    m_node = node.args[1] if len(node.args) >= 2 else mode_kw
                    if has_star_kw or _is_unsafe_open_mode(m_node):
                        errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止以写模式或动态模式调用 io.open()")
                elif not (isinstance(node.func.value, ast.Name) and node.func.value.id in os_names):
                    # Covers Path.open(mode=...) and ZipFile.open(name, mode=...)
                    if has_star_kw or _is_unsafe_open_mode(mode_kw):
                        errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止以写模式或动态模式调用 .open()")
                    elif not has_zipfile_import:
                        if node.args and _is_unsafe_open_mode(node.args[0]):
                            errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止以写模式或动态模式调用 Path.open()")
                    else:
                        if len(node.args) >= 2 and _is_unsafe_open_mode(node.args[1]):
                            errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止以写模式或动态模式调用 .open()")
                        elif len(node.args) == 1 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str) and len(node.args[0].value) <= 4 and any(ch in node.args[0].value for ch in _WRITE_MODE_CHARS):
                            errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止以写模式调用 .open()")
            if is_hook and isinstance(node.func, ast.Attribute) and node.func.attr == "replace" and len(node.args) == 1 and not node.keywords:
                errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止调用写盘方法 'Path.replace()'")
            if is_hook and (
                (isinstance(node.func, ast.Attribute) and node.func.attr == "ZipFile" and isinstance(node.func.value, ast.Name) and node.func.value.id in zipfile_names)
                or (isinstance(node.func, ast.Name) and node.func.id in zipfile_cls_names)
            ):
                has_star_kw = any(kw.arg is None for kw in node.keywords)
                mode_kw = next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
                m_node = node.args[1] if len(node.args) >= 2 else mode_kw
                if has_star_kw or _is_unsafe_open_mode(m_node):
                    errors.append(f"{rel_label}: E_HOOK_WRITE_FORBIDDEN: 只读门禁探针 hooks/ 禁止以写模式或动态模式调用 ZipFile()")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if has_part_lit_in_file and has_write_or_open and PARTITION_MD_WRITE_RE.search(node.value):
                errors.append(f"{rel_label}: E_DIRECT_VOLUME_WRITE_FORBIDDEN: 检出硬编码业务分区 Markdown 路径字面量 '{node.value}'")
            if enforce_stateless_sandbox and "volumes-config.json" in node.value:
                errors.append(f"{rel_label}: E_RAW_VOLUME_RESOLVE: 禁止业务脚本硬编码解析 .runtime/volumes-config.json，请统一通过 tool_sdk.resolve_scope_root() 解析")

    if not errors and not stem_has_dash:
        _TOOL_LINT_OK_CACHE[cache_key] = {"metrics": dict(metrics)}
        _TOOL_LINT_DIRTY = True
        if not _defer_cache_flush:
            _flush_tool_lint_cache()

    if run_help_probe and not is_empty_pkg_init and not errors:
        errors.extend(_run_help_probe(py_path, rel_label))
    return errors, metrics


_HELP_PROBE_OK_KEYS: Set[str] = set()
_HELP_PROBE_CACHE_LOADED = False


def _help_probe_cache_file() -> Path:
    return Path(__file__).resolve().parents[2] / ".runtime" / "pycache" / "help-probe-v1.json"


def _extract_import_mods_cached(py_path: Path, raw_bytes: Optional[bytes] = None) -> Tuple[Optional[List[str]], bytes]:
    global _TOOL_LINT_DIRTY
    data = raw_bytes if raw_bytes is not None else py_path.read_bytes()
    rsha = _sha16_bytes(data)
    _load_tool_lint_cache()
    cached = _IMPORT_MODS_BY_SHA.get(rsha)
    if cached is not None:
        return cached, data
    try:
        src = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        tree = ast.parse(src, filename=py_path.name)
    except SyntaxError:
        return None, data
    cand_mods: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for al in node.names:
                cand_mods.add(al.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                cand_mods.add(node.module.split(".", 1)[0])
            for al in node.names:
                cand_mods.add(al.name)
    res = sorted(cand_mods)
    _IMPORT_MODS_BY_SHA[rsha] = res
    _TOOL_LINT_DIRTY = True
    return res, data


def _collect_local_sibling_deps(
    py_path: Path,
    *,
    dir_files_cache: Optional[Dict[Path, Dict[str, Path]]] = None,
    bytes_cache: Optional[Dict[Path, bytes]] = None,
) -> List[Path]:
    """Return sorted local sibling .py files in py_path.parent transitively imported by py_path."""
    parent = py_path.parent
    if not parent.is_dir() or parent.is_symlink():
        return []
    if dir_files_cache is not None and parent in dir_files_cache:
        all_in_dir = dir_files_cache[parent]
    else:
        all_in_dir = {
            p.stem: p
            for p in sorted(parent.glob("*.py"))
            if p.is_file() and not p.is_symlink()
        }
        if dir_files_cache is not None:
            dir_files_cache[parent] = all_in_dir
    sib_map = {st: p for st, p in all_in_dir.items() if p.name != py_path.name}
    if not sib_map:
        return []
    visited: Set[str] = set()
    queue: List[Path] = [py_path]
    deps: List[Path] = []
    while queue:
        cur = queue.pop()
        try:
            raw_b = bytes_cache.get(cur) if bytes_cache is not None else None
            mods, loaded_b = _extract_import_mods_cached(cur, raw_b)
            if bytes_cache is not None and cur not in bytes_cache:
                bytes_cache[cur] = loaded_b
        except OSError:
            if cur != py_path:
                deps.append(cur)
            continue
        if mods is None:
            if cur != py_path:
                deps.append(cur)
            continue
        for mod_name in mods:
            if mod_name in sib_map and mod_name not in visited:
                visited.add(mod_name)
                dep_p = sib_map[mod_name]
                deps.append(dep_p)
                queue.append(dep_p)
    return sorted(deps, key=lambda p: p.name)


def _help_probe_key(
    py_path: Path,
    *,
    dir_files_cache: Optional[Dict[Path, Dict[str, Path]]] = None,
    bytes_cache: Optional[Dict[Path, bytes]] = None,
    sdk_sha16: Optional[str] = None,
) -> str:
    h = hashlib.sha256()
    h.update(f"py{sys.version_info[0]}.{sys.version_info[1]}|".encode("utf-8"))
    if bytes_cache is not None and py_path in bytes_cache:
        main_b = bytes_cache[py_path]
    else:
        main_b = py_path.read_bytes()
        if bytes_cache is not None:
            bytes_cache[py_path] = main_b
    h.update(py_path.name.encode("utf-8") + b"\x00" + main_b + b"\x00")
    for sib in _collect_local_sibling_deps(py_path, dir_files_cache=dir_files_cache, bytes_cache=bytes_cache):
        if bytes_cache is not None and sib in bytes_cache:
            sb = bytes_cache[sib]
        else:
            sb = sib.read_bytes()
            if bytes_cache is not None:
                bytes_cache[sib] = sb
        h.update(sib.name.encode("utf-8") + b":" + _sha16_bytes(sb).encode("ascii") + b"|")
    if sdk_sha16 is None:
        sdk = Path(__file__).resolve().parents[2] / "packs" / "tool_sdk.py"
        if sdk.is_file() and not sdk.is_symlink():
            sdk_sha16 = _sha16_bytes(sdk.read_bytes())
        else:
            sdk_sha16 = ""
    if sdk_sha16:
        h.update(b"sdk:" + sdk_sha16.encode("ascii"))
    return h.hexdigest()[:24]


def _load_help_probe_cache() -> None:
    global _HELP_PROBE_CACHE_LOADED
    if _HELP_PROBE_CACHE_LOADED:
        return
    _HELP_PROBE_CACHE_LOADED = True
    cf = _help_probe_cache_file()
    if not cf.is_file() or cf.is_symlink():
        return
    try:
        obj = json.loads(cf.read_text("utf-8"))
        if isinstance(obj, dict) and obj.get("schema") == "gewu.help-probe-cache/v1":
            for k in (obj.get("ok_keys") or []):
                if isinstance(k, str) and len(k) == 24:
                    _HELP_PROBE_OK_KEYS.add(k)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass


def _flush_help_probe_cache() -> None:
    if str(os.environ.get("GEWU_MOUNT_MODE") or "rw").strip().lower() not in ("", "rw"):
        return
    cf = _help_probe_cache_file()
    if not cf.parent.is_dir() or cf.parent.is_symlink():
        return
    try:
        keys_list = sorted(_HELP_PROBE_OK_KEYS)[-512:]
        tmp_f = cf.parent / f".{cf.name}.{os.getpid()}.tmp"
        tmp_f.write_text(
            json.dumps({"schema": "gewu.help-probe-cache/v1", "ok_keys": keys_list}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_f, cf)
    except OSError:
        pass


def _record_help_probe_ok(key: str) -> None:
    _HELP_PROBE_OK_KEYS.add(key)
    _flush_help_probe_cache()


def _exec_single_help_probe(py_path: Path, rel_label: str) -> List[str]:
    errs: List[str] = []
    with _safe_temp_dir(prefix="gw-hlp-") as probe_tmp:
        env = {k: os.environ[k] for k in _PROBE_ENV_KEEP if k in os.environ}
        env.update({
            "HOME": probe_tmp,
            "USERPROFILE": probe_tmp,
            "TMPDIR": probe_tmp,
            "TEMP": probe_tmp,
            "TMP": probe_tmp,
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", "-B", str(py_path.resolve()), "--help"],
                cwd=probe_tmp,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0 and "No module named 'tool_sdk'" in (proc.stderr or ""):
                sdk_dir = Path(__file__).resolve().parents[1] / "substrate" / "tool-catalog"
                if (sdk_dir / "tool_sdk.py").is_file() and not (sdk_dir / "tool_sdk.py").is_symlink():
                    proc = subprocess.run(
                        [
                            sys.executable, "-I", "-X", "utf8", "-B", "-c",
                            "import runpy, sys; sys.path.insert(0, sys.argv[1]); sys.argv = [sys.argv[2], '--help']; runpy.run_path(sys.argv[0], run_name='__main__')",
                            str(sdk_dir), str(py_path.resolve()),
                        ],
                        cwd=probe_tmp,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        env=env,
                        timeout=10,
                        check=False,
                    )
            if proc.returncode != 0:
                errs.append(f"{rel_label}: 执行 --help 返回非零退出码 {proc.returncode}")
        except subprocess.TimeoutExpired:
            errs.append(f"{rel_label}: 执行 --help 超时（>10s）")
    return errs


def _run_help_probe(py_path: Path, rel_label: str) -> List[str]:
    _load_help_probe_cache()
    pkey = ""
    try:
        pkey = _help_probe_key(py_path)
    except OSError:
        pkey = ""
    if pkey and pkey in _HELP_PROBE_OK_KEYS:
        return []
    errs = _exec_single_help_probe(py_path, rel_label)
    if not errs and pkey:
        _record_help_probe_ok(pkey)
    return errs


def _run_help_probes_batch(targets: Sequence[Tuple[Path, str]]) -> List[str]:
    if not targets:
        return []
    _load_help_probe_cache()
    dir_files_cache: Dict[Path, Dict[str, Path]] = {}
    bytes_cache: Dict[Path, bytes] = {}
    sdk = Path(__file__).resolve().parents[2] / "packs" / "tool_sdk.py"
    sdk_sha16 = _sha16_bytes(sdk.read_bytes()) if (sdk.is_file() and not sdk.is_symlink()) else ""
    misses: List[Tuple[int, Path, str, str]] = []
    for idx, (py_p, rel_l) in enumerate(targets):
        pkey = ""
        try:
            pkey = _help_probe_key(py_p, dir_files_cache=dir_files_cache, bytes_cache=bytes_cache, sdk_sha16=sdk_sha16)
        except OSError:
            pkey = ""
        if pkey and pkey in _HELP_PROBE_OK_KEYS:
            continue
        misses.append((idx, py_p, rel_l, pkey))
    if not misses:
        return []
    errs_by_idx: Dict[int, List[str]] = {}
    ok_keys_new: List[str] = []
    if len(misses) == 1:
        idx0, p0, r0, k0 = misses[0]
        e0 = _exec_single_help_probe(p0, r0)
        if e0:
            errs_by_idx[idx0] = e0
        elif k0:
            ok_keys_new.append(k0)
    else:
        max_w = min(6, len(misses), max(2, os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_w) as pool:
            futs = {pool.submit(_exec_single_help_probe, p_m, r_m): (i_m, k_m) for i_m, p_m, r_m, k_m in misses}
            for fut in concurrent.futures.as_completed(futs):
                i_m, k_m = futs[fut]
                e_m = fut.result()
                if e_m:
                    errs_by_idx[i_m] = e_m
                elif k_m:
                    ok_keys_new.append(k_m)
    if ok_keys_new:
        _HELP_PROBE_OK_KEYS.update(ok_keys_new)
        _flush_help_probe_cache()
    out_errs: List[str] = []
    for idx in sorted(errs_by_idx):
        out_errs.extend(errs_by_idx[idx])
    return out_errs


def lint_tool_file(
    py_path: Path,
    rel_label: str,
    *,
    run_help_probe: bool = True,
    enforce_stateless_sandbox: bool = False,
    io_mode: str = "",
) -> List[str]:
    errs, _ = inspect_tool_file(
        py_path,
        rel_label,
        run_help_probe=run_help_probe,
        enforce_stateless_sandbox=enforce_stateless_sandbox,
        io_mode=io_mode,
    )
    return errs


def _check_doc_tool_and_link_refs(domain_dir: Path) -> List[str]:
    """Verify AGENTS.md and skills/*/SKILL.md do not reference missing local tools/hooks or broken local links."""
    dom_name = domain_dir.name
    dom_real = domain_dir.resolve()
    docs: List[Path] = []
    ag = domain_dir / "AGENTS.md"
    if ag.is_file() and not ag.is_symlink():
        docs.append(ag)
    sk_root = domain_dir / "skills"
    if sk_root.is_dir() and not sk_root.is_symlink():
        docs.extend(p for p in sorted(sk_root.glob("*/SKILL.md")) if p.is_file() and not p.is_symlink())
    errs: List[str] = []
    for doc in docs:
        rel_doc = doc.relative_to(domain_dir).as_posix()
        raw = doc.read_text("utf-8", errors="replace").replace("\r\n", "\n")
        in_fence = False
        seen: Set[Tuple[str, str, str]] = set()
        for line in raw.splitlines():
            if re.match(r"^\s*```", line):
                in_fence = not in_fence
                continue
            for m in _DOC_TOOL_REF_RE.finditer(line):
                pfx, kind, fname = (m.group(1) or ""), m.group(2), m.group(3)
                if pfx and pfx.rstrip("/") != dom_name:
                    continue
                ref_k = (rel_doc, kind, fname)
                if ref_k not in seen and not (domain_dir / kind / fname).is_file():
                    seen.add(ref_k)
                    errs.append(f"{rel_doc}: 引用了未物化或不存在的本域脚本 {kind}/{fname}")
            if in_fence:
                continue
            for m in _DOC_MD_LINK_RE.finditer(line):
                tgt = m.group(1).strip()
                if any(tgt.startswith(s) for s in ("http://", "https://", "mailto:", "#", "vol://", "file://")):
                    continue
                if any(ch in tgt for ch in ("{{", "<", ">", "*")):
                    continue
                base = tgt.split("#", 1)[0].split("?", 1)[0].strip()
                if not base:
                    continue
                if base.startswith("../"):
                    try:
                        cand = (doc.parent / base).resolve()
                    except OSError:
                        continue
                    if dom_real in cand.parents and not cand.exists():
                        ref_k = (rel_doc, "link", base)
                        if ref_k not in seen:
                            seen.add(ref_k)
                            errs.append(f"{rel_doc}: 引用了不存在的本域文档链接 '{base}'")
                elif base == "DOMAIN.md" or base.startswith(_DOC_LOCAL_PREFIXES):
                    if not (domain_dir / base).exists() and not (doc.parent / base).exists():
                        ref_k = (rel_doc, "link", base)
                        if ref_k not in seen:
                            seen.add(ref_k)
                            errs.append(f"{rel_doc}: 引用了不存在的本域文档链接 '{base}'")
    return errs


def _read_domain_tier_meta(domain_dir: Path) -> Tuple[str, bool, str, str]:
    dmd = domain_dir / "DOMAIN.md"
    if not dmd.is_file() or dmd.is_symlink():
        dy = domain_dir / "domain.yaml"
        if dy.is_file() and not dy.is_symlink():
            hdr_y = dy.read_text("utf-8", errors="ignore")
            md_id = re.search(r'^\s*domain_id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr_y, re.M)
            ma_id = re.search(r'^\s*cli_alias\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr_y, re.M)
            return "assisted", False, (md_id.group(1).strip() if md_id else domain_dir.name), (ma_id.group(1).strip() if ma_id else "")
        return "assisted", False, domain_dir.name, ""
    raw = dmd.read_text("utf-8", errors="ignore").replace("\r\n", "\n")
    if not raw.startswith("---\n") or "\n---\n" not in raw[4:]:
        return "declarative", False, domain_dir.name, ""
    hdr = raw[4 : raw.find("\n---\n", 4)]
    mt = re.search(r'^\s*domain_tier\s*:\s*["\']?([A-Za-z_]+)["\']?\s*$', hdr, re.M)
    md_id = re.search(r'^\s*domain_id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)
    ma_id = re.search(r'^\s*cli_alias\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)
    tier = mt.group(1).strip() if mt else "declarative"
    has_retired_legacy_flag = bool(re.search(r"^\s*legacy_budget\s*:", hdr, re.M))
    return tier, has_retired_legacy_flag, (md_id.group(1).strip() if md_id else domain_dir.name), (ma_id.group(1).strip() if ma_id else "")


def _check_domain_antiproliferation(
    domain_dir: Path,
    *,
    domain_tier: str,
    domain_id: str,
    cli_alias: str,
    enforce_blueprint: bool = True,
) -> Tuple[List[str], Dict[str, int]]:
    errs: List[str] = []
    sk_root = domain_dir / "skills"
    skill_count = 0
    if sk_root.is_dir() and not sk_root.is_symlink():
        for sd in sorted(sk_root.iterdir()):
            if not sd.is_dir() or sd.name.startswith(".") or sd.is_symlink():
                continue
            if (sd / "SKILL.md").is_file():
                skill_count += 1
            sfx = ""
            if cli_alias and sd.name.startswith(f"{cli_alias}-"):
                sfx = sd.name[len(cli_alias) + 1 :]
            elif sd.name in GENERIC_SKILL_SUFFIXES:
                sfx = sd.name
            if sfx in GENERIC_SKILL_SUFFIXES:
                errs.append(
                    f"skills/{sd.name}: E_GENERIC_SKILL_COPY_FORBIDDEN: 禁止在业务域内复制跨城通用运维技能 '{sd.name}'，请统一通过 './gewu.command {cli_alias or '<alias>'} tool --list' 按需调用共享工具"
                )

    has_v3_schema = (domain_dir / "DOMAIN.md").is_file() and (
        (domain_dir / "schema").is_dir() or (domain_dir / "blueprint.yaml").is_file()
    )
    if enforce_blueprint and has_v3_schema:
        try:
            from workshop import blueprint_compiler as _bp_mod
        except ImportError:
            import importlib.util as _ilu_bp
            _bp_sp = _ilu_bp.spec_from_file_location("_gw_tl_bp", str(Path(__file__).resolve().parent / "blueprint_compiler.py"))
            assert _bp_sp and _bp_sp.loader
            _bp_mod = _ilu_bp.module_from_spec(_bp_sp)
            _bp_sp.loader.exec_module(_bp_mod)
        bp_errs = _bp_mod.verify_blueprint_sync(domain_dir)
        if isinstance(bp_errs, dict):
            if not bp_errs.get("ok"):
                errs.extend(str(e) for e in (bp_errs.get("errors") or []))
        else:
            errs.extend(str(e) for e in bp_errs)

    ag_p = domain_dir / "AGENTS.md"
    ag_bytes = ag_p.stat().st_size if (ag_p.is_file() and not ag_p.is_symlink()) else 0
    if ag_bytes > MAX_DOMAIN_AGENTS_MD_BYTES:
        errs.append(
            f"AGENTS.md: E_DOMAIN_BLOAT_BUDGET_EXCEEDED: 冷启动文档字节超限（{ag_bytes} > {MAX_DOMAIN_AGENTS_MD_BYTES} B 上限），请瘦身并通过 './gewu.command {cli_alias or '<alias>'} describe' 按需自省"
        )

    has_bp = (domain_dir / "blueprint.yaml").is_file() and not (domain_dir / "blueprint.yaml").is_symlink()
    skip_tops = {"runtime", "tests", "__pycache__", ".venv", ".local", ".runtime", ".git"}
    if domain_id == "GewuForge" or domain_dir.name == "GewuForge":
        skip_tops |= {"workshop", "substrate", "references"}
    dom_files = 0
    dom_bytes = 0
    compiled_files = 0
    compiled_bytes = 0
    for fp in sorted(domain_dir.rglob("*")):
        if fp.is_symlink() or not fp.is_file():
            continue
        rel = fp.relative_to(domain_dir)
        pts = rel.parts
        if not pts or pts[0] in skip_tops or any(p.startswith(".") or p == "__pycache__" for p in pts):
            continue
        if fp.name in (".DS_Store", "RELEASE-MANIFEST.json") or fp.suffix.lower() in (".pyc", ".pyo"):
            continue
        if pts[0] == "usecases" and fp.suffix.lower() == ".md":
            continue
        if has_bp and pts[0] == "schema" and len(pts) == 2:
            try:
                if fp.read_text("utf-8", errors="ignore").startswith("# gewu-compiled-from: blueprint.yaml"):
                    compiled_files += 1
                    compiled_bytes += fp.stat().st_size
                    continue
            except OSError:
                pass
        dom_files += 1
        dom_bytes += fp.stat().st_size

    if has_v3_schema:
        max_sk = MAX_DECLARATIVE_SKILLS if domain_tier == "declarative" else MAX_ASSISTED_SKILLS
        max_df = MAX_DECLARATIVE_DOMAIN_FILES if domain_tier == "declarative" else MAX_ASSISTED_DOMAIN_FILES
        max_db = MAX_DECLARATIVE_DOMAIN_BYTES if domain_tier == "declarative" else MAX_ASSISTED_DOMAIN_BYTES
        if skill_count > max_sk:
            errs.append(
                f"skills/: E_DOMAIN_BLOAT_BUDGET_EXCEEDED: {domain_tier} 档业务域技能目录数超限（{skill_count} > {max_sk} 个上限）"
            )
        if dom_files > max_df:
            errs.append(
                f"E_DOMAIN_BLOAT_BUDGET_EXCEEDED: {domain_tier} 档业务域受控文件总数超限（{dom_files} > {max_df} 个上限）"
            )
        if dom_bytes > max_db:
            errs.append(
                f"E_DOMAIN_BLOAT_BUDGET_EXCEEDED: {domain_tier} 档业务域受控文件总字节超限（{dom_bytes} > {max_db} B 上限）"
            )
    return errs, {
        "agents_md_bytes": ag_bytes,
        "skill_count": skill_count,
        "controlled_files": dom_files,
        "controlled_bytes": dom_bytes,
        "compiled_schema_files": compiled_files,
        "compiled_schema_bytes": compiled_bytes,
    }


def lint_domain_tools_and_hooks(
    domain_dir: Path,
    *,
    run_help_probe: bool = True,
    enforce_blueprint: bool = True,
) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []
    checked: List[str] = []
    heavy_files: List[str] = []
    ast_over_budget_files: List[str] = []
    custom_files: List[str] = []
    custom_tools_and_scripts: List[str] = []
    custom_hooks: List[Tuple[str, int]] = []
    total_eff = 0
    total_phys = 0
    total_ast = 0
    total_semi = 0
    custom_eff = 0
    catalog_hashes = _catalog_tool_hashes()
    domain_tier, has_retired_legacy_flag, domain_id, cli_alias = _read_domain_tier_meta(domain_dir)
    if has_retired_legacy_flag:
        errors.append("DOMAIN.md: E_LEGACY_BUDGET_RETIRED: legacy_budget 过渡豁免开关已永久废止，请使用 declarative 或 assisted 档无状态架构")

    scan_roots: List[Tuple[Path, str]] = []
    for sub in ("tools", "hooks"):
        if (domain_dir / sub).is_dir():
            scan_roots.append((domain_dir / sub, sub))
    sk_dir = domain_dir / "skills"
    if sk_dir.is_dir() and not sk_dir.is_symlink():
        for sc_dir in sorted(sk_dir.glob("*/scripts")):
            if sc_dir.is_dir():
                scan_roots.append((sc_dir, sc_dir.relative_to(domain_dir).as_posix()))

    # Two-pass security gate: Pass 1 runs static AST & budget inspection on ALL files BEFORE any --help subprocess runs.
    probe_targets: List[Tuple[Path, str]] = []
    for sdir, sub in scan_roots:
        for entry in sorted(sdir.rglob("*")):
            rel_sub = entry.relative_to(sdir)
            if "__pycache__" in rel_sub.parts or entry.name == ".DS_Store":
                continue
            if any(pt.startswith(".") and pt != ".DS_Store" for pt in rel_sub.parts):
                errors.append(f"{sub}/{rel_sub.as_posix()}: 禁止在 {sub}/ 下放置点目录或隐藏文件")
                if not (entry.is_file() and entry.suffix == ".py"):
                    continue
            if not (entry.is_file() or entry.is_symlink()) or entry.suffix != ".py":
                continue
            py = entry
            rel = f"{sub}/{rel_sub.as_posix()}"
            checked.append(rel)
            if sub == "tools" and len(rel_sub.parts) == 1 and (
                py.name in STD_OPS_TOOLS
                or (py.name in catalog_hashes and not py.is_symlink() and _sha16_bytes(py.read_bytes()) == catalog_hashes[py.name])
            ):
                errors.append(
                    f"{rel}: E_CATALOG_TOOL_COPY_FORBIDDEN: 禁止在业务域 tools/ 内复制标准运维脚本 '{py.name}'，请统一通过 './gewu.command {cli_alias or '<alias>'} tool {py.stem}' 调用 GewuSpace/tools/std-ops/"
                )
            is_catalog = (
                sub == "hooks"
                and len(rel_sub.parts) == 1
                and py.name in catalog_hashes
                and not py.is_symlink()
                and _sha16_bytes(py.read_bytes()) == catalog_hashes[py.name]
            )
            f_errs, mets = inspect_tool_file(
                py,
                rel,
                run_help_probe=False,
                enforce_stateless_sandbox=(not is_catalog),
                _defer_cache_flush=True,
            )
            errors.extend(f_errs)
            warnings.extend(str(w) for w in (mets.get("warnings") or []))
            eff = int(mets["effective_lines"])
            phys = int(mets["physical_lines"])
            ast_c = int(mets.get("ast_statements") or 0)
            semi_c = int(mets.get("semicolon_count") or 0)
            total_eff += eff
            total_phys += phys
            total_ast += ast_c
            total_semi += semi_c
            if mets.get("ast_budget_exceeded"):
                ast_over_budget_files.append(rel)
            if mets["tier"] == "heavy":
                heavy_files.append(rel)
            is_empty_init = py.name == "__init__.py" and eff == 0
            if not is_empty_init:
                probe_targets.append((py, rel))
            if not is_empty_init and not is_catalog:
                custom_files.append(rel)
                custom_eff += eff
                if sub == "hooks":
                    custom_hooks.append((rel, eff))
                else:
                    custom_tools_and_scripts.append(rel)

    if run_help_probe and not errors:
        errors.extend(_run_help_probes_batch(probe_targets))
    _flush_tool_lint_cache()

    errors.extend(_check_doc_tool_and_link_refs(domain_dir))
    anti_errs, anti_metrics = _check_domain_antiproliferation(
        domain_dir,
        domain_tier=domain_tier,
        domain_id=domain_id,
        cli_alias=cli_alias,
        enforce_blueprint=enforce_blueprint,
    )
    errors.extend(anti_errs)

    if len(heavy_files) > MAX_HEAVY_TOOLS_PER_DOMAIN:
        errors.append(
            f"盒外工具 heavy 档配额超限（{len(heavy_files)} > {MAX_HEAVY_TOOLS_PER_DOMAIN} 个上限：{', '.join(heavy_files)}）"
        )
    if domain_tier == "declarative":
        max_files_cap = MAX_DECLARATIVE_HOOKS_PER_DOMAIN
        max_eff_cap = MAX_DECLARATIVE_HOOKS_PER_DOMAIN * MAX_STD_EFFECTIVE_LINES
        if custom_tools_and_scripts:
            errors.append(
                f"E_DOMAIN_TIER_BUDGET_EXCEEDED: declarative 声明式业务域禁止包含私有工具或技能脚本（检出 {len(custom_tools_and_scripts)} 个：{', '.join(custom_tools_and_scripts)}）；请改用共享 packs/ 或显式声明 domain_tier: \"assisted\""
            )
        if len(custom_hooks) > MAX_DECLARATIVE_HOOKS_PER_DOMAIN:
            errors.append(
                f"E_DOMAIN_TIER_BUDGET_EXCEEDED: declarative 声明式业务域私有只读门禁 hooks 数量超限（{len(custom_hooks)} > {MAX_DECLARATIVE_HOOKS_PER_DOMAIN} 个上限）"
            )
        for h_rel, h_eff in custom_hooks:
            if h_eff > MAX_STD_EFFECTIVE_LINES:
                errors.append(
                    f"E_DOMAIN_TIER_BUDGET_EXCEEDED: declarative 声明式业务域只读探针 {h_rel} 有效行超限（{h_eff} > {MAX_STD_EFFECTIVE_LINES} 行上限）"
                )
    else:
        max_files_cap = MAX_ASSISTED_TOOLS_PER_DOMAIN
        max_eff_cap = MAX_ASSISTED_EFFECTIVE_LINES_PER_DOMAIN
        if len(custom_files) > max_files_cap:
            errors.append(
                f"E_DOMAIN_TIER_BUDGET_EXCEEDED: assisted 档业务域自有工具与探针数量超限（{len(custom_files)} > {max_files_cap} 个上限，禁止横向无限拆脚本）"
            )
        if custom_eff > max_eff_cap:
            errors.append(
                f"E_DOMAIN_TIER_BUDGET_EXCEEDED: assisted 档业务域自有工具与探针总有效代码行超限（{custom_eff} > {max_eff_cap} 行上限）"
            )

    return {
        "ok": not errors,
        "checked_files": checked,
        "errors": errors,
        "warnings": warnings,
        "budget": {
            "domain_tier": domain_tier,
            "total_files": len(checked),
            "custom_files": len(custom_files),
            "max_custom_files": max_files_cap,
            "heavy_files": heavy_files,
            "max_heavy_files": MAX_HEAVY_TOOLS_PER_DOMAIN,
            "total_effective_lines": total_eff,
            "total_physical_lines": total_phys,
            "total_ast_statements": total_ast,
            "total_semicolons": total_semi,
            "ast_over_budget_files": ast_over_budget_files,
            "ast_warnings": warnings,
            "custom_effective_lines": custom_eff,
            "max_custom_effective_lines": max_eff_cap,
            **anti_metrics,
        },
    }


def parse_pack_yaml(pack_yaml: Path) -> Dict[str, Any]:
    raw = pack_yaml.read_text("utf-8").replace("\r\n", "\n")
    out: Dict[str, Any] = {"entrypoints": {}, "python_packages": []}
    in_ep = False
    for ln in raw.splitlines():
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if in_ep and ln.startswith("  ") and ":" in ln:
            ek, ev = ln.strip().split(":", 1)
            out["entrypoints"][ek.strip()] = ev.strip().strip("\"'")
            continue
        in_ep = False
        if ":" not in ln or ln[0].isspace():
            continue
        k, v = ln.split(":", 1)
        k, v = k.strip(), v.strip()
        if k == "entrypoints" and not v:
            in_ep = True
        elif v.startswith("[") and v.endswith("]"):
            out[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")]
        else:
            out[k] = v.strip("\"'")
    return out


def lint_pack_dir(pack_dir: Path, *, run_help_probe: bool = True) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []
    checked: List[str] = []
    heavy_files: List[str] = []
    ast_over_budget_files: List[str] = []
    total_ast = 0
    total_semi = 0
    if not pack_dir.is_dir() or pack_dir.is_symlink():
        return {"ok": False, "errors": [f"技能包目录不存在或为符号链接：{pack_dir.name}"], "warnings": [], "checked_files": []}
    for p in sorted(pack_dir.rglob("*")):
        if p.is_symlink():
            errors.append(f"{pack_dir.name}/{p.relative_to(pack_dir).as_posix()}: 共享技能包内禁止符号链接")
    py_f, sk_f = pack_dir / "PACK.yaml", pack_dir / "SKILL.md"
    if not py_f.is_file():
        return {"ok": False, "errors": [f"{pack_dir.name}: 缺少 PACK.yaml"], "checked_files": []}
    if not sk_f.is_file():
        errors.append(f"{pack_dir.name}: 缺少 SKILL.md")
    elif len(sk_f.read_text("utf-8").splitlines()) > 50:
        errors.append(f"{pack_dir.name}/SKILL.md: 行数超过 50 行预算上限")
    pmeta = parse_pack_yaml(py_f)
    pid = str(pmeta.get("pack_id") or "").strip()
    io_mode = str(pmeta.get("io_mode") or "").strip()
    if pid != pack_dir.name or not re.fullmatch(r"[a-z][a-z0-9-]{1,47}", pid):
        errors.append(f"{pack_dir.name}/PACK.yaml: pack_id {pid!r} 须与目录名一致且遵循小写连字符规范")
    if io_mode not in ("read_only", "workbench_transform", "export_only"):
        errors.append(f"{pack_dir.name}/PACK.yaml: io_mode {io_mode!r} 非法（允许：read_only | workbench_transform | export_only）")
    eps = pmeta.get("entrypoints") or {}
    if not isinstance(eps, dict) or not eps:
        errors.append(f"{pack_dir.name}/PACK.yaml: entrypoints 不能为空")
    else:
        for ek, ev in eps.items():
            if not str(ev).startswith("scripts/") or ".." in str(ev) or not (pack_dir / str(ev)).is_file():
                errors.append(f"{pack_dir.name}/PACK.yaml: entrypoint '{ek}' 指向不存在或越界脚本 '{ev}'")
    sdir = pack_dir / "scripts"
    probe_targets: List[Tuple[Path, str]] = []
    if sdir.is_dir():
        for py in sorted(sdir.rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            rel = f"{pack_dir.name}/{py.relative_to(pack_dir).as_posix()}"
            checked.append(rel)
            f_errs, mets = inspect_tool_file(
                py, rel, run_help_probe=False, enforce_stateless_sandbox=True, io_mode=io_mode, _defer_cache_flush=True
            )
            errors.extend(f_errs)
            warnings.extend(str(w) for w in (mets.get("warnings") or []))
            total_ast += int(mets.get("ast_statements") or 0)
            total_semi += int(mets.get("semicolon_count") or 0)
            if mets.get("ast_budget_exceeded"):
                ast_over_budget_files.append(rel)
            if mets["tier"] == "heavy":
                heavy_files.append(rel)
            if not (py.name == "__init__.py" and int(mets["effective_lines"]) == 0):
                probe_targets.append((py, rel))
    if len(heavy_files) > MAX_HEAVY_TOOLS_PER_DOMAIN:
        errors.append(f"{pack_dir.name}: heavy 脚本超过 {MAX_HEAVY_TOOLS_PER_DOMAIN} 个上限")
    if run_help_probe and not errors:
        errors.extend(_run_help_probes_batch(probe_targets))
    _flush_tool_lint_cache()
    return {
        "ok": not errors,
        "pack_id": pid,
        "io_mode": io_mode,
        "meta": pmeta,
        "checked_files": checked,
        "errors": errors,
        "warnings": warnings,
        "budget": {
            "total_ast_statements": total_ast,
            "total_semicolons": total_semi,
            "ast_over_budget_files": ast_over_budget_files,
            "ast_warnings": warnings,
        },
    }
