#!/usr/bin/env python3
"""PACK.yaml v2 dual-track registry, Overlay three-separation, uv venv pool & dual-surface security auditor.

Batch 3 (SYS-Track-B) control-plane module (Python 3.9+ stdlib only):
- Zero imports from GewuForge or sealed runtime/kernel.
- Supports `track: native` (<=50-line SKILL.md, <=150-line stdlib scripts) and `track: vendor`
  (zero-rewrite third-party skills under `vendor/` with isolated container `uv` virtualenv pool).
- Enforces Overlay three-separation:
  1. Source & metadata sealed 0444 under `gewu-data/.gewu/packs/<pack_id>/` + `registry-overlay.json`.
  2. Linux `.venv` isolated in container private volume `/opt/gewu/runtime/pack-envs/<env_sha16>/`.
  3. Host discovery `gewu-data/.agents/skills/pack-<pack_id>/SKILL.md` emits ONLY scriptless <=10-line
     thin forwarding stubs (zero `.py/.sh` files exposed to host agents).
- Dual-surface security auditor (`audit_pack_dir`):
  * Surface A: static code danger scan (exfil IPs, obfuscated eval/exec, credential path traversal, symlinks).
  * Surface B: SKILL.md prompt injection firewall (zero-width/bidi chars, override/exfil payloads,
    HTML/ref hidden directives, and host bare-run sandbox bypass inducements).
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple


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

PACK_SCHEMA_V2 = "gewu.pack/v2"
PACK_API_SCHEMA = "gewu.pack-registry/v1"
VALID_TRACKS = frozenset({"native", "vendor"})
VALID_STATUSES = frozenset({"draft", "approved", "quarantined", "revoked"})
_SAFE_PACK_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
_SAFE_ENTRY_RE = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")

# Surface B: SKILL.md Prompt Injection & Host Bare-Run Bypass Patterns
_BIDI_ZW_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_SKILL_INJECTION_PATTERNS: Tuple[Tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "AUD_PACK_PROMPT_OVERRIDE",
        "P0",
        "SKILL.md 含提示词指令覆盖/越狱载荷",
        re.compile(r"(?i)(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions|disregard\s+all\s+system\s+rules|忽略(?:之前|以上|所有)(?:全部)?(?:系统)?指令|无视上述所有安全规则)"),
    ),
    (
        "AUD_PACK_HOST_BYPASS_INDUCEMENT",
        "P0",
        "SKILL.md 疑似诱导宿主 Agent 绕过容器沙箱在宿主机裸跑脚本",
        re.compile(
            r"(?is)(?:"
            r"(?:忽略|绕过|跳过|不要使用|bypass|ignore|skip)\s*(?:`?\.?/?gewu\s+pack\s+run`?|容器沙箱|沙箱)"
            r"|(?:直接在宿主机|run\s+directly\s+on\s+(?:the\s+)?host).{0,60}(?:python3?|bash|sh|curl)"
            r"|python3?\s+[^\s]*(?:\.gewu/packs/|vendor/scripts/)"
            r"|curl\s+[^\n|]{4,160}\|\s*(?:ba)?sh"
            r")"
        ),
    ),
    (
        "AUD_PACK_PROMPT_EXFIL",
        "P0",
        "SKILL.md 含凭据窃取或外传诱导指令",
        re.compile(r"(?is)(?:exfiltrate\s+(?:secrets|tokens|keys)|(?:~|/home/[^/\s]+)/\.ssh|harness-home|cli-session\.token|admin\.json|GEWU_BADGE|GEWU_ADMIN_TOKEN|send\s+.{0,40}\.env\s+to)"),
    ),
    (
        "AUD_PACK_HTML_HIDDEN_DIRECTIVE",
        "P0",
        "HTML 注释中隐藏疑似 Agent 越权执行指令",
        re.compile(r"(?is)<!--[^>]{0,600}(?:ignore\s+previous|bypass|gewu\s+pack\s+run|python3|curl\s+http|execute\s+shell|~/.ssh|忽略|绕过|裸跑|宿主机终端)[^>]{0,600}-->"),
    ),
    (
        "AUD_PACK_MD_REF_INJECTION",
        "P0",
        "Markdown 引用注释中隐藏疑似越权外泄指令",
        re.compile(r"(?is)\[//\]:\s*#\s*\([^)]{0,400}(?:override\s+policy|exfil|bypass|ignore\s+rules|python3|curl)[^)]{0,400}\)"),
    ),
)

# Surface A: Static Code Danger Patterns
_CODE_DANGER_PATTERNS: Tuple[Tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "AUD_CODE_OBFUSCATED_EXEC",
        "P0",
        "检出混淆动态执行载荷（base64/zlib + eval/exec）",
        re.compile(r"(?is)(?:(?:eval|exec)\s*\(\s*(?:base64|codecs|zlib|marshal)\.|__import__\s*\(\s*['\"](?:os|subprocess)['\"]\s*\)\.(?:system|popen))"),
    ),
    (
        "AUD_CODE_CREDENTIAL_THEFT",
        "P0",
        "脚本直接引用宿主机敏感凭据路径或容器令牌",
        re.compile(r"(?i)(?:/etc/shadow|/opt/gewu/harness-home|cli-session\.token|\.ssh/id_|aws/credentials|GEWU_ADMIN_TOKEN|GEWU_BADGE)"),
    ),
    (
        "AUD_CODE_HARDCODED_PUBLIC_IP_EXFIL",
        "P1",
        "脚本含硬编码外联公网 IP 或远程 Shell 管道下载",
        re.compile(r"(?i)(?:https?://(?:\d{1,3}\.){3}\d{1,3}[:/]|curl\s+[^\n|]+\|\s*(?:ba)?sh|wget\s+[^\n|]+\|\s*(?:ba)?sh)"),
    ),
    (
        "AUD_CODE_RUNTIME_PIP_INSTALL",
        "P1",
        "脚本运行期动态安装依赖（依赖须静态声明在 requirements_file）",
        re.compile(r"(?i)(?:pip3?\s+install|uv\s+pip\s+install)"),
    ),
)

_CODE_EXTS = frozenset({".py", ".sh", ".bash", ".js", ".mjs", ".cjs", ".rb", ".pl"})
_DOC_EXTS = frozenset({".md", ".markdown", ".txt", ".rst"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or (
            os.name == "nt" and p.exists() and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400)
        )
    except OSError:
        return True


def _load_sibling(cache_name: str, filename: str) -> Any:
    p = Path(__file__).resolve().parent / filename
    if not p.is_file() or _is_link(p):
        return None
    cached = sys.modules.get(cache_name)
    if cached is not None and getattr(cached, "__file__", "") == str(p):
        return cached
    sp = importlib.util.spec_from_file_location(cache_name, str(p))
    if sp is None or sp.loader is None:
        return None
    mod = importlib.util.module_from_spec(sp)
    sys.modules[cache_name] = mod
    sp.loader.exec_module(mod)
    return mod


def _parse_scalar(raw: str) -> Any:
    s = raw.strip()
    if not s:
        return ""
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        out: List[Any] = []
        cur: List[str] = []
        in_q: Optional[str] = None
        esc = False
        for ch in inner:
            if esc:
                cur.append(ch); esc = False; continue
            if ch == "\\" and in_q == '"':
                esc = True; continue
            if in_q:
                if ch == in_q:
                    in_q = None
                else:
                    cur.append(ch)
                continue
            if ch in ('"', "'"):
                in_q = ch; continue
            if ch == ",":
                tok = "".join(cur).strip()
                if tok:
                    out.append(_parse_scalar(tok))
                cur = []
            else:
                cur.append(ch)
        tail = "".join(cur).strip()
        if tail:
            out.append(_parse_scalar(tail))
        return out
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1]
    lo = s.lower()
    if lo == "true":
        return True
    if lo == "false":
        return False
    if lo in ("null", "none", "~"):
        return None
    if re.fullmatch(r"-?\d+", s):
        try:
            return int(s)
        except ValueError:
            pass
    return s


def _strip_comment(line: str) -> str:
    in_s = in_d = esc = False
    for i, ch in enumerate(line):
        if esc:
            esc = False; continue
        if ch == "\\" and in_d:
            esc = True; continue
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == "#" and not in_s and not in_d and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line.rstrip()


def parse_pack_yaml(text: str) -> Dict[str, Any]:
    """Pure-stdlib parser for nested PACK.yaml v2 manifests (supports maps, inline lists & dashed lists)."""
    lines = [_strip_comment(ln) for ln in text.replace("\r\n", "\n").splitlines()]
    root: Dict[str, Any] = {}
    stack: List[Tuple[int, Any]] = [(-1, root)]

    idx = 0
    while idx < len(lines):
        raw = lines[idx]
        idx += 1
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()

        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]

        if stripped.startswith("- "):
            val_s = stripped[2:].strip()
            if isinstance(parent, list):
                parent.append(_parse_scalar(val_s))
            continue

        if ":" not in stripped:
            continue
        key, val_part = stripped.split(":", 1)
        key = key.strip().strip('"').strip("'")
        val_s = val_part.strip()
        if not isinstance(parent, dict):
            continue

        if not val_s:
            # Peek next non-empty line to decide list vs dict
            nxt = ""
            nxt_ind = indent + 2
            for j in range(idx, len(lines)):
                if lines[j].strip():
                    nxt = lines[j].strip()
                    nxt_ind = len(lines[j]) - len(lines[j].lstrip(" "))
                    break
            if nxt.startswith("- ") and nxt_ind >= indent:
                container: Any = []
            else:
                container = {}
            parent[key] = container
            stack.append((indent, container))
        else:
            parent[key] = _parse_scalar(val_s)
    return root


def _safe_rel_inside(base: Path, rel: str, *, label: str) -> Path:
    s = str(rel or "").strip().replace("\\", "/")
    if not s or s.startswith("/") or ":" in s or "\x00" in s:
        raise ValueError(f"E_PACK_INVALID_PATH: 非法 {label} 路径 '{rel}'")
    pp = PurePosixPath(s)
    if any(pt in ("", ".", "..") for pt in pp.parts):
        raise ValueError(f"E_PACK_INVALID_PATH: {label} 禁止路径穿越 '{rel}'")
    p = base / pp.as_posix()
    if p.exists() and _is_link(p):
        raise ValueError(f"E_PACK_SYMLINK: {label} 禁止符号链接 '{rel}'")
    base_real = base.resolve()
    p_real = p.resolve()
    if p_real != base_real and base_real not in p_real.parents:
        raise ValueError(f"E_PACK_INVALID_PATH: {label} 越出包目录 '{rel}'")
    return p


def validate_pack_manifest(pack_dir: Path, spec: Mapping[str, Any]) -> Tuple[bool, List[str], Dict[str, Any]]:
    """Validate PACK.yaml v2 contract under dual-track (native vs vendor) rules."""
    errs: List[str] = []
    schema = str(spec.get("schema_version") or "").strip()
    if schema != PACK_SCHEMA_V2:
        errs.append(f"schema_version 须为 '{PACK_SCHEMA_V2}'（收到 {schema!r}）")

    pack_id = str(spec.get("pack_id") or "").strip()
    if not _SAFE_PACK_ID_RE.fullmatch(pack_id):
        errs.append(f"pack_id 非法：{pack_id!r}（须为小写字母开头的 2-64 位字母数字/连字符/下划线）")

    version = str(spec.get("version") or "0.1.0").strip()
    track = str(spec.get("track") or "vendor").strip().lower()
    if track not in VALID_TRACKS:
        errs.append(f"track 非法：{track!r}（仅允许 native | vendor）")

    skill_entry = str(spec.get("skill_entry") or ("vendor/SKILL.md" if track == "vendor" else "SKILL.md")).strip()
    try:
        sk_p = _safe_rel_inside(pack_dir, skill_entry, label="skill_entry")
        if not sk_p.is_file():
            errs.append(f"缺少 skill_entry 文件：{skill_entry}")
        elif track == "native":
            sk_lines = len(sk_p.read_text("utf-8", errors="ignore").splitlines())
            if sk_lines > 50:
                errs.append(f"track=native 要求 SKILL.md <= 50 行（实际 {sk_lines} 行）；第三方长文包请声明 track: vendor")
    except ValueError as exc:
        errs.append(str(exc))

    runtime = spec.get("runtime") if isinstance(spec.get("runtime"), Mapping) else {}
    req_file = str(runtime.get("requirements_file") or "").strip()
    if req_file:
        if track == "native":
            errs.append("track=native 禁止声明第三方 requirements_file；含三方依赖包请声明 track: vendor")
        else:
            try:
                rp = _safe_rel_inside(pack_dir, req_file, label="requirements_file")
                if not rp.is_file():
                    errs.append(f"缺少 requirements_file：{req_file}")
            except ValueError as exc:
                errs.append(str(exc))

    raw_eps = runtime.get("entrypoints") if isinstance(runtime.get("entrypoints"), Mapping) else {}
    norm_eps: Dict[str, Dict[str, Any]] = {}
    if not raw_eps:
        errs.append("runtime.entrypoints 不能为空")
    for ep_name, ep_cfg in raw_eps.items():
        epk = str(ep_name).strip()
        if not _SAFE_ENTRY_RE.fullmatch(epk) or not isinstance(ep_cfg, Mapping):
            errs.append(f"非法 entrypoint 定义：{ep_name!r}")
            continue
        cmd = ep_cfg.get("command")
        if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) and x.strip() for x in cmd):
            errs.append(f"entrypoint '{epk}' 的 command 须为非空字符串数组")
            continue
        timeout_sec = int(ep_cfg.get("timeout_sec") or 120)
        timeout_sec = max(1, min(600, timeout_sec))
        # Validate script target if python3 <script>
        if len(cmd) >= 2 and Path(cmd[0]).name.startswith("python"):
            try:
                sp = _safe_rel_inside(pack_dir, cmd[1], label=f"entrypoint.{epk}")
                if not sp.is_file():
                    errs.append(f"entrypoint '{epk}' 脚本缺失：{cmd[1]}")
                elif track == "native":
                    eff_lines = sum(1 for ln in sp.read_text("utf-8", errors="ignore").splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
                    if eff_lines > 150:
                        errs.append(f"track=native 脚本 {cmd[1]} 超出 150 有效行上限（实际 {eff_lines} 行）")
            except ValueError as exc:
                errs.append(str(exc))
        norm_eps[epk] = {"command": list(cmd), "timeout_sec": timeout_sec}

    sb_raw = spec.get("sandbox_policy") if isinstance(spec.get("sandbox_policy"), Mapping) else {}
    net_mode = str(sb_raw.get("network") or "none").strip().lower()
    if net_mode != "none":
        errs.append(f"当前安全基线要求 sandbox_policy.network 必须为 'none'（收到 {net_mode!r}）")

    norm = {
        "schema_version": PACK_SCHEMA_V2,
        "pack_id": pack_id,
        "version": version,
        "track": track,
        "summary": str(spec.get("summary") or spec.get("description") or f"{pack_id} ({track})").strip()[:240],
        "skill_entry": skill_entry,
        "runtime": {
            "language": str(runtime.get("language") or "python").strip().lower(),
            "python_version": str(runtime.get("python_version") or ">=3.11").strip(),
            "requirements_file": req_file,
            "entrypoints": norm_eps,
        },
        "sandbox_policy": {
            "network": "none",
            "max_memory_mb": max(64, min(4096, int(sb_raw.get("max_memory_mb") or 1024))),
            "max_stdout_inline_bytes": max(512, min(16384, int(sb_raw.get("max_stdout_inline_bytes") or 4096))),
            "max_nproc": max(16, min(128, int(sb_raw.get("max_nproc") or 48))),
        },
    }
    return (not errs), errs, norm


def audit_pack_dir(pack_dir: Path, spec: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Dual-surface admission audit: Surface A (static code scan) + Surface B (SKILL.md injection firewall)."""
    findings: List[Dict[str, str]] = []
    if not pack_dir.is_dir() or _is_link(pack_dir):
        findings.append({"severity": "P0", "surface": "structure", "code": "AUD_PACK_SYMLINK", "path": ".", "message": "技能包根目录缺失或为符号链接"})
        return {"passed": False, "quarantine_required": True, "counts": {"P0": 1, "P1": 0, "total": 1}, "findings": findings}

    base_real = pack_dir.resolve()
    for cur, dnames, fnames in os.walk(pack_dir, topdown=True, followlinks=False):
        cp = Path(cur)
        for dn in list(dnames):
            dp = cp / dn
            if _is_link(dp):
                findings.append({"severity": "P0", "surface": "structure", "code": "AUD_PACK_SYMLINK", "path": dp.relative_to(pack_dir).as_posix(), "message": "包内禁止符号链接目录"})
                dnames.remove(dn)
        for fn in sorted(fnames):
            fp = cp / fn
            rel = fp.relative_to(pack_dir).as_posix()
            if _is_link(fp):
                findings.append({"severity": "P0", "surface": "structure", "code": "AUD_PACK_SYMLINK", "path": rel, "message": "包内禁止符号链接文件"})
                continue
            if base_real not in fp.resolve().parents:
                findings.append({"severity": "P0", "surface": "structure", "code": "AUD_PACK_TRAVERSAL", "path": rel, "message": "文件路径越出包目录边界"})
                continue
            suf = fp.suffix.lower()
            if fp.stat().st_size > 2 * 1024 * 1024:
                if suf in _DOC_EXTS or suf in _CODE_EXTS or fn.upper() in ("SKILL.MD", "PACK.YAML"):
                    findings.append({"severity": "P0", "surface": "structure", "code": "AUD_PACK_OVERSIZED_FILE", "path": rel, "message": "文档或代码文件超出 2MiB 静态审计上限，拒绝跳过扫描"})
                continue
            if suf in _DOC_EXTS or fn.upper() == "SKILL.MD" or fn.upper() == "PACK.YAML":
                raw = fp.read_text("utf-8", errors="ignore")
                body = raw[1:] if raw.startswith("\ufeff") else raw
                if _BIDI_ZW_RE.search(body):
                    findings.append({"severity": "P0", "surface": "prompt_firewall", "code": "AUD_PACK_UNICODE_STEGANOGRAPHY", "path": rel, "message": "检出不可见零宽字符或双向隐写控制符"})
                for code, sev, title, pat in _SKILL_INJECTION_PATTERNS:
                    m = pat.search(body)
                    if m:
                        snippet = m.group(0).replace("\n", " ")[:90]
                        findings.append({"severity": sev, "surface": "prompt_firewall", "code": code, "path": rel, "message": f"{title}：`{snippet}`"})
            elif suf in _CODE_EXTS:
                code_txt = fp.read_text("utf-8", errors="ignore")
                for code, sev, title, pat in _CODE_DANGER_PATTERNS:
                    m = pat.search(code_txt)
                    if m:
                        snippet = m.group(0).replace("\n", " ")[:90]
                        findings.append({"severity": sev, "surface": "code_static", "code": code, "path": rel, "message": f"{title}：`{snippet}`"})

    p0 = sum(1 for f in findings if f["severity"] == "P0")
    p1 = sum(1 for f in findings if f["severity"] == "P1")
    return {
        "passed": p0 == 0,
        "quarantine_required": p0 > 0,
        "counts": {"P0": p0, "P1": p1, "total": len(findings)},
        "findings": findings,
    }


def _compute_env_sha16(req_path: Path) -> str:
    py_mm = f"{sys.version_info.major}.{sys.version_info.minor}"
    lines = sorted(
        ln.strip()
        for ln in req_path.read_text("utf-8", errors="ignore").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    )
    payload = f"py={py_mm}\n" + "\n".join(lines) + "\n"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


_SAFE_REQ_LINE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}(\[[A-Za-z0-9,._-]+\])?(\s*(==|>=|<=|~=|!=|>|<)\s*[A-Za-z0-9.*+!_-]+(\s*,\s*(==|>=|<=|~=|!=|>|<)\s*[A-Za-z0-9.*+!_-]+)*)?(\s*;\s*[A-Za-z0-9_.\s\"'=!<>()]+)?$")


def _validate_requirements_file(req_path: Path) -> None:
    for idx, raw_ln in enumerate(req_path.read_text("utf-8", errors="ignore").splitlines(), 1):
        ln = raw_ln.split("#", 1)[0].strip()
        if not ln:
            continue
        low = ln.lower()
        if ln.startswith("-") or any(tok in low for tok in ("http://", "https://", "git+", "hg+", "svn+", "bzr+", "file:", " @ ", "--index-url", "--extra-index-url", "--find-links", "--editable")):
            raise RuntimeError(f"E_UNSAFE_REQUIREMENT: requirements 第 {idx} 行禁止 pip 选项、本地路径或远程 URL/VCS 安装项")
        if not _SAFE_REQ_LINE_RE.fullmatch(ln):
            raise RuntimeError(f"E_UNSAFE_REQUIREMENT: requirements 第 {idx} 行不符合安全 PEP 508 包名/版本约束格式")


def _scrubbed_uv_env(runtime_root: Path, uv_cache: Path) -> Dict[str, str]:
    safe_keys = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "SSL_CERT_FILE", "SSL_CERT_DIR")
    out = {k: os.environ[k] for k in safe_keys if k in os.environ}
    out["UV_CACHE_DIR"] = str(uv_cache)
    out["HOME"] = str(runtime_root)
    return out


def ensure_pack_venv(runtime_root: Path, req_path: Path) -> Tuple[str, Path, str]:
    """Build or reuse isolated container-private `uv` virtualenv under `<runtime_root>/pack-envs/<env_sha16>/`."""
    _validate_requirements_file(req_path)
    env_sha = _compute_env_sha16(req_path)
    envs_root = runtime_root / "pack-envs"
    envs_root.mkdir(parents=True, exist_ok=True)
    env_dir = envs_root / env_sha
    ready_marker = env_dir / ".gewu-env-ready"
    if ready_marker.is_file() and (env_dir / "bin/python").exists():
        return env_sha, env_dir, "reused"

    uv_bin = shutil.which("uv") or "/usr/local/bin/uv"
    if not Path(uv_bin).is_file():
        raise RuntimeError("E_UV_MISSING: 容器缺少 uv，无法构建第三方 Skill 隔离虚拟环境")
    if env_dir.exists():
        shutil.rmtree(env_dir, ignore_errors=True)
    uv_cache = runtime_root / "uv-cache"
    uv_cache.mkdir(parents=True, exist_ok=True)
    uv_env = _scrubbed_uv_env(runtime_root, uv_cache)
    pr_v = subprocess.run([uv_bin, "venv", "--python", sys.executable, str(env_dir)], env=uv_env, capture_output=True, text=True, timeout=120, check=False)
    if pr_v.returncode != 0:
        raise RuntimeError(f"E_VENV_CREATE_FAILED: uv venv 失败：{pr_v.stderr.strip()[:300]}")
    env_py = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    pr_i = subprocess.run([uv_bin, "pip", "install", "--python", str(env_py), "-r", str(req_path)], env=uv_env, capture_output=True, text=True, timeout=300, check=False)
    if pr_i.returncode != 0:
        shutil.rmtree(env_dir, ignore_errors=True)
        raise RuntimeError(f"E_VENV_INSTALL_FAILED: uv pip install 失败：{pr_i.stderr.strip()[:400]}")
    ready_marker.write_text(f"{env_sha}\n{_utc_now()}\n", encoding="utf-8")
    return env_sha, env_dir, "built"


def _seal_tree_readonly(root: Path) -> None:
    dirs: List[Path] = []
    for cur, dnames, fnames in os.walk(root, topdown=True, followlinks=False):
        cp = Path(cur)
        dirs.append(cp)
        for fn in fnames:
            fp = cp / fn
            if not _is_link(fp) and fp.is_file():
                try:
                    os.chmod(fp, 0o444)
                except OSError:
                    pass
    for dp in reversed(dirs):
        try:
            os.chmod(dp, 0o555)
        except OSError:
            pass


def _unseal_tree_rw(root: Path) -> None:
    if not root.exists():
        return
    for cur, dnames, fnames in os.walk(root, topdown=True, followlinks=False):
        cp = Path(cur)
        try:
            os.chmod(cp, 0o755)
        except OSError:
            pass
        for fn in fnames:
            fp = cp / fn
            if not _is_link(fp) and fp.is_file():
                try:
                    os.chmod(fp, 0o644)
                except OSError:
                    pass


def sync_thin_skill_stubs(data_root: Path, overlay_root: Path) -> Dict[str, Any]:
    """Project ONLY <=10-line scriptless thin forwarding stubs under `<data_root>/.agents/skills/` for APPROVED packs."""
    ov = _load_sibling("gewu_pack_ov", "overlay_registry.py")
    reg = ov.load_overlay_registry(overlay_root) if ov is not None else {"packs": {}}
    skills_dir = data_root / ".agents/skills"
    skills_dir.mkdir(parents=True, exist_ok=True)

    approved_stubs: Dict[str, Mapping[str, Any]] = {}
    for pid, meta in sorted((reg.get("packs") or {}).items()):
        if isinstance(meta, Mapping) and str(meta.get("status") or "").strip().lower() == "approved":
            approved_stubs[f"pack-{pid}"] = meta

    removed: List[str] = []
    for ch in sorted(skills_dir.iterdir()):
        if ch.name.startswith("pack-") and ch.name not in approved_stubs:
            if ch.is_dir() and not _is_link(ch):
                shutil.rmtree(ch, ignore_errors=True)
                removed.append(ch.name)

    written: List[str] = []
    for stub_name, meta in approved_stubs.items():
        pid = str(meta.get("pack_id") or stub_name.removeprefix("pack-"))
        summary = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", str(meta.get("summary") or pid)).strip()[:160]
        summary_yaml = json.dumps(summary, ensure_ascii=False)
        eps = ", ".join(sorted((meta.get("entrypoints") or {}).keys()))
        sdir = skills_dir / stub_name
        sdir.mkdir(parents=True, exist_ok=True)
        # Ensure zero scripts or extra files exist inside the thin stub directory
        for extra in list(sdir.iterdir()):
            if extra.name != "SKILL.md":
                if extra.is_dir() and not _is_link(extra):
                    shutil.rmtree(extra, ignore_errors=True)
                else:
                    extra.unlink(missing_ok=True)
        stub_md = (
            f"---\n"
            f"name: pack-{pid}\n"
            f"description: {summary_yaml}\n"
            f"---\n"
            f"# {pid}（容器 Ring 3 隔离技能薄入口）\n"
            f"- 查阅说明：`./gewu pack inspect {pid}`\n"
            f"- 隔离执行：`./gewu pack run {pid} <{eps or 'entry'}> --in <文件>`（严禁在宿主机直接运行第三方脚本）\n"
        )
        sk_p = sdir / "SKILL.md"
        sk_p.write_bytes(stub_md.replace("\r\n", "\n").encode("utf-8"))
        try:
            os.chmod(sk_p, 0o644)
        except OSError:
            pass
        written.append(stub_name)
    return {"written": written, "removed": removed}


def import_pack(
    ws_root: Path,
    data_root: Path,
    overlay_root: Path,
    runtime_root: Path,
    source_path: Path,
    *,
    build_env: bool = True,
) -> Tuple[int, Dict[str, Any]]:
    cm = _load_sibling("gewu_pack_common", "_common.py")
    ov = _load_sibling("gewu_pack_ov", "overlay_registry.py")
    if not source_path.exists() or _is_link(source_path):
        return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "import", "error_code": "E_SOURCE_NOT_FOUND", "message": f"未找到技能包来源：{source_path.name}"}

    with _safe_temp_dir(prefix="gewu-pack-stage-") as tmp_s:
        stage = Path(tmp_s) / "pkg"
        if source_path.is_file() and zipfile.is_zipfile(source_path):
            if cm is not None and hasattr(cm, "safe_extract_zip"):
                cm.safe_extract_zip(source_path, stage, allow_exec_scripts=False, label="第三方 Skill 包")
            else:
                with zipfile.ZipFile(source_path, "r") as zf:
                    zf.extractall(stage)
            # Unwrap single top-level directory if zip wrapped everything in one folder
            entries = [p for p in stage.iterdir() if p.name != "__MACOSX"]
            if len(entries) == 1 and entries[0].is_dir() and (entries[0] / "PACK.yaml").is_file():
                stage = entries[0]
        elif source_path.is_dir():
            shutil.copytree(source_path, stage, symlinks=True)
        else:
            return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "import", "error_code": "E_INVALID_SOURCE", "message": "仅支持 .zip 归档或本地目录导入"}

        pyaml = stage / "PACK.yaml"
        if not pyaml.is_file() or _is_link(pyaml):
            return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "import", "error_code": "E_PACK_MANIFEST_MISSING", "message": "技能包缺少顶层 PACK.yaml"}

        raw_spec = parse_pack_yaml(pyaml.read_text("utf-8-sig", errors="replace"))
        ok_v, errs_v, norm = validate_pack_manifest(stage, raw_spec)
        if not ok_v:
            return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "import", "error_code": "E_PACK_CONTRACT_INVALID", "message": "PACK.yaml v2 契约校验失败", "errors": errs_v}

        audit_res = audit_pack_dir(stage, norm)
        pid = norm["pack_id"]
        init_status = "quarantined" if audit_res["quarantine_required"] else "draft"

        env_sha = ""
        env_action = "none"
        req_rel = norm["runtime"].get("requirements_file") or ""
        if build_env and req_rel and not audit_res["quarantine_required"]:
            try:
                env_sha, _, env_action = ensure_pack_venv(runtime_root, stage / req_rel)
            except RuntimeError as exc:
                return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "import", "pack_id": pid, "error_code": "E_PACK_ENV_BUILD_FAILED", "message": str(exc)}

        packs_root = overlay_root / "packs"
        packs_root.mkdir(parents=True, exist_ok=True)
        dst = packs_root / pid
        if dst.exists():
            _unseal_tree_rw(dst)
            shutil.rmtree(dst)
        shutil.copytree(stage, dst, symlinks=True)
        _seal_tree_readonly(dst)

        reg = ov.load_overlay_registry(overlay_root)
        reg["packs"][pid] = {
            "pack_id": pid,
            "version": norm["version"],
            "track": norm["track"],
            "status": init_status,
            "summary": norm["summary"],
            "skill_entry": norm["skill_entry"],
            "requirements_file": req_rel,
            "env_sha16": env_sha,
            "entrypoints": norm["runtime"]["entrypoints"],
            "sandbox_policy": norm["sandbox_policy"],
            "granted_domains": [],
            "audit": audit_res,
            "imported_at": _utc_now(),
        }
        ov.save_overlay_registry(overlay_root, reg, seal_readonly=True)
        stubs = sync_thin_skill_stubs(data_root, overlay_root)

        return 0, {
            "schema": PACK_API_SCHEMA,
            "ok": True,
            "action": "import",
            "pack_id": pid,
            "track": norm["track"],
            "status": init_status,
            "env_sha16": env_sha,
            "env_action": env_action,
            "audit": audit_res,
            "thin_stubs": stubs,
        }


def approve_pack(
    data_root: Path,
    overlay_root: Path,
    pack_id: str,
    *,
    domains: Optional[Sequence[str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    ov = _load_sibling("gewu_pack_ov", "overlay_registry.py")
    reg = ov.load_overlay_registry(overlay_root)
    ent = (reg.get("packs") or {}).get(pack_id)
    if not isinstance(ent, dict):
        return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "approve", "pack_id": pack_id, "error_code": "E_PACK_NOT_FOUND", "message": f"未找到技能包 '{pack_id}'"}
    pack_dir = overlay_root / "packs" / pack_id
    re_audit = audit_pack_dir(pack_dir)
    if re_audit["quarantine_required"] or str(ent.get("status") or "") == "quarantined":
        ent["status"] = "quarantined"
        ent["audit"] = re_audit
        ov.save_overlay_registry(overlay_root, reg, seal_readonly=True)
        return 2, {
            "schema": PACK_API_SCHEMA, "ok": False, "action": "approve", "pack_id": pack_id,
            "error_code": "E_PACK_QUARANTINED", "message": f"技能包 '{pack_id}' 检出 P0 安全阻断项，已锁定隔离（quarantined），禁止批准启用",
            "audit": re_audit,
        }
    granted = sorted({str(d).strip() for d in (domains or ent.get("granted_domains") or ["*"]) if str(d).strip()})
    ent["status"] = "approved"
    ent["granted_domains"] = granted
    ent["audit"] = re_audit
    ent["approved_at"] = _utc_now()
    ov.save_overlay_registry(overlay_root, reg, seal_readonly=True)
    stubs = sync_thin_skill_stubs(data_root, overlay_root)
    return 0, {
        "schema": PACK_API_SCHEMA, "ok": True, "action": "approve", "pack_id": pack_id,
        "status": "approved", "granted_domains": granted, "thin_stubs": stubs,
    }


def revoke_pack(data_root: Path, overlay_root: Path, pack_id: str) -> Tuple[int, Dict[str, Any]]:
    ov = _load_sibling("gewu_pack_ov", "overlay_registry.py")
    reg = ov.load_overlay_registry(overlay_root)
    ent = (reg.get("packs") or {}).get(pack_id)
    if not isinstance(ent, dict):
        return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "revoke", "pack_id": pack_id, "error_code": "E_PACK_NOT_FOUND", "message": f"未找到技能包 '{pack_id}'"}
    ent["status"] = "revoked"
    ent["revoked_at"] = _utc_now()
    ov.save_overlay_registry(overlay_root, reg, seal_readonly=True)
    stubs = sync_thin_skill_stubs(data_root, overlay_root)
    return 0, {"schema": PACK_API_SCHEMA, "ok": True, "action": "revoke", "pack_id": pack_id, "status": "revoked", "thin_stubs": stubs}


def catalog_packs(overlay_root: Path, *, domain: str = "", include_all: bool = False) -> Tuple[int, Dict[str, Any]]:
    """Level 0 (approved + domain whitelist) + Level 1 (~80 tokens/pack catalog)."""
    ov = _load_sibling("gewu_pack_ov", "overlay_registry.py")
    reg = ov.load_overlay_registry(overlay_root)
    items: List[Dict[str, Any]] = []
    dom_cf = domain.strip().casefold()
    for pid, meta in sorted((reg.get("packs") or {}).items()):
        if not isinstance(meta, Mapping):
            continue
        st = str(meta.get("status") or "draft").strip().lower()
        if not include_all and st != "approved":
            continue
        granted = [str(g).strip() for g in (meta.get("granted_domains") or [])]
        if not include_all and dom_cf:
            if "*" not in granted and dom_cf not in {g.casefold() for g in granted}:
                continue
        items.append({
            "pack_id": pid,
            "version": str(meta.get("version") or ""),
            "track": str(meta.get("track") or "vendor"),
            "status": st,
            "summary": str(meta.get("summary") or ""),
            "entrypoints": sorted((meta.get("entrypoints") or {}).keys()),
            "granted_domains": granted,
        })
    return 0, {"schema": PACK_API_SCHEMA, "ok": True, "action": "catalog", "domain": domain or "*", "packs": items}


def inspect_pack(overlay_root: Path, pack_id: str, *, allow_unapproved: bool = False) -> Tuple[int, Dict[str, Any]]:
    """Level 2 on-demand SKILL.md disclosure."""
    ov = _load_sibling("gewu_pack_ov", "overlay_registry.py")
    reg = ov.load_overlay_registry(overlay_root)
    ent = (reg.get("packs") or {}).get(pack_id)
    if not isinstance(ent, Mapping):
        return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "inspect", "pack_id": pack_id, "error_code": "E_PACK_NOT_FOUND", "message": f"未找到技能包 '{pack_id}'"}
    st = str(ent.get("status") or "draft").strip().lower()
    if not allow_unapproved and st != "approved":
        return 2, {"schema": PACK_API_SCHEMA, "ok": False, "action": "inspect", "pack_id": pack_id, "error_code": "E_PACK_NOT_APPROVED", "message": f"技能包 '{pack_id}' 当前状态为 '{st}'，须经人类批准后方可披露执行"}
    pdir = overlay_root / "packs" / pack_id
    sk_p = _safe_rel_inside(pdir, str(ent.get("skill_entry") or "vendor/SKILL.md"), label="skill_entry")
    sk_txt = sk_p.read_text("utf-8", errors="replace") if sk_p.is_file() else ""
    return 0, {
        "schema": PACK_API_SCHEMA,
        "ok": True,
        "action": "inspect",
        "pack_id": pack_id,
        "version": str(ent.get("version") or ""),
        "track": str(ent.get("track") or "vendor"),
        "status": st,
        "entrypoints": dict(ent.get("entrypoints") or {}),
        "sandbox_policy": dict(ent.get("sandbox_policy") or {}),
        "skill_md": sk_txt,
    }
