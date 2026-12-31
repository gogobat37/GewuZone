#!/usr/bin/env python3
"""CLI Harness Engine Drivers Mixin (Antigravity / Codex / DeepSeek subprocess & catalog)."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import http.client
import importlib.util
import json
import locale
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple


def _load_svc_mod(cache_name: str, filename: str) -> Any:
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


_LEDGER_MOD = _load_svc_mod("_gewu_svc_copilot_ledger", "copilot_ledger.py")
globals().update({k: v for k, v in _LEDGER_MOD.__dict__.items() if not k.startswith("__")})

_DSH_RUNTIME_MODELS_CACHE: Dict[str, Tuple[int, Dict[str, List[Dict[str, Any]]]]] = {}
_DSH_SAFE_PROVIDER_CFG_KEYS = frozenset({
    "enabled", "displayName", "api", "apiKeyEnv", "baseURL", "compat",
    "models", "modelOverrides", "defaultContextWindow", "defaultMaxTokens",
})


def _safe_is_file(p: Path) -> bool:
    try:
        return p.is_file() and not p.is_symlink()
    except OSError:
        return False


def _safe_is_dir(p: Path) -> bool:
    try:
        return p.is_dir() and not p.is_symlink()
    except OSError:
        return False


def _decode_cli_bytes(raw: bytes) -> str:
    """Decode CLI output bytes: strict UTF-8 first, then Windows local codepage (GB18030/CP936)."""
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    seen: set = {"utf-8", "utf8"}
    for enc in (locale.getpreferredencoding(False) or "", "gb18030", "cp936"):
        norm = enc.strip().lower().replace("_", "-")
        if not norm or norm in seen:
            continue
        seen.add(norm)
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _split_win_cmd_tokens(line: str) -> List[str]:
    tokens: List[str] = []
    cur: List[str] = []
    in_q = False
    for ch in line:
        if ch == '"':
            in_q = not in_q
            continue
        if not in_q and ch.isspace():
            if cur:
                tokens.append("".join(cur))
                cur = []
            continue
        cur.append(ch)
    if cur:
        tokens.append("".join(cur))
    return tokens


def _unwrap_windows_cmd_shim(bin_p: str, env: Mapping[str, str], *, force_parse: bool = False) -> Tuple[List[str], Dict[str, str]]:
    """Bypass Windows .cmd/.bat shims (npm / Electron-as-Node / exe wrappers) to invoke native .exe directly.

    Avoids cmd.exe's 8191-byte limit, multi-line/angle-bracket argument corruption, and GBK error output.
    """
    p = Path(bin_p)
    if (not force_parse and os.name != "nt") or p.suffix.lower() not in (".cmd", ".bat") or not p.is_file():
        return [bin_p], {}
    try:
        raw_txt = _decode_cli_bytes(p.read_bytes())
    except OSError:
        return [bin_p], {}

    bin_dir = p.resolve().parent
    dp0_sep = str(bin_dir) + ("\\" if "\\" in str(bin_dir) else os.sep)
    vars_map: Dict[str, str] = {"dp0": str(bin_dir)}
    extra_env: Dict[str, str] = {}
    internal_vars = frozenset({
        "dp0", "_prog", "dir", "basedir", "bindir", "script", "node_exe",
        "pathext", "comspec", "errorlevel",
    })

    def _expand(s: str) -> str:
        out = re.sub(r"%~dp0[\\/]*", lambda _: dp0_sep, s, flags=re.I)
        out = re.sub(r"%dp0%[\\/]+", lambda _: dp0_sep, out, flags=re.I)
        for _ in range(3):
            prev = out
            def _sub(m: re.Match) -> str:
                k = m.group(1).lower()
                if k in vars_map:
                    return vars_map[k]
                for ek, ev in env.items():
                    if ek.lower() == k:
                        return str(ev)
                return m.group(0)
            out = re.sub(r"%([A-Za-z0-9_]+)%", _sub, out)
            if out == prev:
                break
        return out

    exec_line = ""
    for raw_ln in raw_txt.splitlines():
        s = raw_ln.strip()
        if not s or s.lower().startswith(("rem ", "::")):
            continue
        m_set = re.match(r'^@?set\s+"?([A-Za-z0-9_]+)=([^"\r\n]*)"?$', s, flags=re.I)
        if m_set:
            vk = m_set.group(1)
            vk_l = vk.lower()
            vv = _expand(m_set.group(2).strip())
            # For npm shim `IF EXIST node.exe SET _prog=... ELSE SET _prog=node`, keep existing file path.
            if vk_l == "_prog" and "_prog" in vars_map and Path(vars_map["_prog"]).is_file():
                continue
            vars_map[vk_l] = vv
            if vk_l not in internal_vars and "%" not in vv:
                extra_env[vk] = vv
            continue
        if "%*" in s:
            exec_line = s

    if not exec_line:
        return [bin_p], {}

    # Strip npm preamble like `endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "..." %*`
    if "&" in exec_line:
        exec_line = exec_line.rsplit("&", 1)[-1].strip()
    exec_line = re.sub(r"^@?(?:call\s+)?", "", exec_line, flags=re.I)
    exec_line = re.sub(r'\s+"?%\*"?\s*$', "", exec_line).strip()
    expanded = _expand(exec_line)
    tokens = _split_win_cmd_tokens(expanded)
    if not tokens:
        return [bin_p], {}

    prog = tokens[0]
    resolved_prog = ""
    if Path(prog).is_file():
        resolved_prog = str(Path(prog).resolve())
    else:
        search_path = str(env.get("PATH") or "")
        w = shutil.which(prog, path=search_path)
        if w and Path(w).suffix.lower() not in (".cmd", ".bat"):
            resolved_prog = w
        elif prog.lower() in ("node", "node.exe"):
            for cand in (
                bin_dir / "node.exe",
                bin_dir.parent / "node.exe",
                bin_dir.parent / "node" / "node.exe",
                bin_dir.parent.parent / "node" / "node.exe",
            ):
                if cand.is_file():
                    resolved_prog = str(cand.resolve())
                    break

    if not resolved_prog:
        return [bin_p], {}

    resolved_args: List[str] = []
    for tok in tokens[1:]:
        tp = Path(tok)
        resolved_args.append(str(tp.resolve()) if tp.exists() else tok)
    return [resolved_prog, *resolved_args], extra_env


def _strip_dsh_yaml_comment(line: str) -> str:
    in_sq = False
    in_dq = False
    esc = False
    for idx, ch in enumerate(line):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_dq:
            esc = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == "#" and not in_sq and not in_dq:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _split_dsh_yaml_kv(text: str) -> Optional[Tuple[str, str]]:
    in_sq = False
    in_dq = False
    esc = False
    depth = 0
    for idx, ch in enumerate(text):
        if esc:
            esc = False
            continue
        if ch == "\\" and in_dq:
            esc = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif not in_sq and not in_dq:
            if ch in ("[", "{"):
                depth += 1
            elif ch in ("]", "}") and depth > 0:
                depth -= 1
            elif ch == ":" and depth == 0:
                if idx + 1 == len(text) or text[idx + 1].isspace():
                    k = text[:idx].strip()
                    if len(k) >= 2 and ((k[0] == k[-1] == '"') or (k[0] == k[-1] == "'")):
                        k = k[1:-1]
                    if k:
                        return k, text[idx + 1:].strip()
    return None


def _split_top_level_csv(inner: str) -> List[str]:
    parts: List[str] = []
    buf: List[str] = []
    in_sq = False
    in_dq = False
    esc = False
    depth = 0
    for ch in inner:
        if esc:
            buf.append(ch)
            esc = False
            continue
        if ch == "\\" and in_dq:
            buf.append(ch)
            esc = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            buf.append(ch)
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
            buf.append(ch)
        elif not in_sq and not in_dq:
            if ch in ("[", "{"):
                depth += 1
                buf.append(ch)
            elif ch in ("]", "}") and depth > 0:
                depth -= 1
                buf.append(ch)
            elif ch == "," and depth == 0:
                tok = "".join(buf).strip()
                if tok:
                    parts.append(tok)
                buf = []
            else:
                buf.append(ch)
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_dsh_yaml_scalar(raw: str) -> Any:
    s = raw.strip()
    if not s or s in ("null", "Null", "NULL", "~"):
        return None
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return s[1:-1]
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        return [_parse_dsh_yaml_scalar(x) for x in _split_top_level_csv(inner)] if inner else []
    if s.startswith("{") and s.endswith("}"):
        inner = s[1:-1].strip()
        out_d: Dict[str, Any] = {}
        if inner:
            for part in _split_top_level_csv(inner):
                kv = _split_dsh_yaml_kv(part)
                if kv is not None:
                    out_d[kv[0]] = _parse_dsh_yaml_scalar(kv[1])
        return out_d
    if re.fullmatch(r"-?\d+", s):
        try:
            return int(s)
        except ValueError:
            pass
    if re.fullmatch(r"-?\d+\.\d+", s):
        try:
            return float(s)
        except ValueError:
            pass
    return s


def _parse_dsh_yaml(text: str) -> Any:
    """Pure-stdlib indentation-aware YAML/JSON parser for DeepSeek Harness settings & Cordis patches."""
    cleaned_raw = str(text or "").lstrip("\ufeff").replace("\r\n", "\n")
    stripped = cleaned_raw.strip()
    if not stripped:
        return {}
    if stripped[0] in ("{", "["):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass
    entries: List[Tuple[int, str]] = []
    for raw_ln in cleaned_raw.splitlines():
        ln = _strip_dsh_yaml_comment(raw_ln.expandtabs(2))
        st = ln.lstrip(" ")
        if not st or st in ("---", "..."):
            continue
        entries.append((len(ln) - len(st), st))
    if not entries:
        return {}

    def _parse_map_entries(idx: int, map_indent: int, dest: Dict[str, Any]) -> int:
        while idx < len(entries):
            ind, txt = entries[idx]
            if ind < map_indent:
                break
            if ind > map_indent:
                idx += 1
                continue
            if txt == "-" or txt.startswith("- "):
                break
            kv = _split_dsh_yaml_kv(txt)
            if kv is None:
                idx += 1
                continue
            k, v_rest = kv
            idx += 1
            if v_rest:
                if v_rest in ("|", ">", "|-", ">-", "|+", ">+"):
                    blk: List[str] = []
                    while idx < len(entries) and entries[idx][0] > map_indent:
                        blk.append(entries[idx][1])
                        idx += 1
                    dest[k] = "\n".join(blk)
                else:
                    dest[k] = _parse_dsh_yaml_scalar(v_rest)
            else:
                if idx < len(entries) and (
                    entries[idx][0] > map_indent
                    or (entries[idx][0] == map_indent and (entries[idx][1] == "-" or entries[idx][1].startswith("- ")))
                ):
                    child_v, idx = _parse_node(idx, entries[idx][0])
                    dest[k] = child_v
                else:
                    dest[k] = {}
        return idx

    def _parse_node(idx: int, base_indent: int) -> Tuple[Any, int]:
        if idx >= len(entries) or entries[idx][0] < base_indent:
            return {}, idx
        ind0, txt0 = entries[idx]
        if txt0 == "-" or txt0.startswith("- "):
            out_list: List[Any] = []
            while idx < len(entries):
                ind, txt = entries[idx]
                if ind != ind0 or not (txt == "-" or txt.startswith("- ")):
                    break
                rest = txt[1:].lstrip(" ")
                col = ind + (len(txt) - len(rest)) if rest else (ind + 2)
                if not rest:
                    idx += 1
                    if idx < len(entries) and entries[idx][0] > ind:
                        sub_v, idx = _parse_node(idx, entries[idx][0])
                        out_list.append(sub_v)
                    else:
                        out_list.append(None)
                    continue
                kv = _split_dsh_yaml_kv(rest)
                if kv is not None:
                    k, v_rest = kv
                    item_d: Dict[str, Any] = {}
                    idx += 1
                    if v_rest:
                        item_d[k] = _parse_dsh_yaml_scalar(v_rest)
                    else:
                        if idx < len(entries) and (
                            entries[idx][0] > col
                            or (entries[idx][0] == col and (entries[idx][1] == "-" or entries[idx][1].startswith("- ")))
                        ):
                            sub_v, idx = _parse_node(idx, entries[idx][0])
                            item_d[k] = sub_v
                        else:
                            item_d[k] = {}
                    idx = _parse_map_entries(idx, col, item_d)
                    out_list.append(item_d)
                else:
                    out_list.append(_parse_dsh_yaml_scalar(rest))
                    idx += 1
            return out_list, idx
        out_map: Dict[str, Any] = {}
        idx = _parse_map_entries(idx, ind0, out_map)
        return out_map, idx

    parsed, _ = _parse_node(0, entries[0][0])
    return parsed


def _scan_dsh_credential_keys(dsh_home: Path, env: Mapping[str, str]) -> Tuple[set, set]:
    """Return (credential_provider_keys, env_var_keys) by inspecting ONLY key names (zero secret values stored)."""
    cred_keys: set = set()
    env_keys: set = set()
    cred_p = dsh_home / ".credentials.yaml"
    if _safe_is_file(cred_p):
        try:
            stack: List[Tuple[int, str]] = []
            for raw_ln in cred_p.read_text("utf-8-sig", errors="replace").splitlines():
                ln = _strip_dsh_yaml_comment(raw_ln.expandtabs(2))
                st = ln.lstrip(" ")
                if not st or st in ("---", "...") or st.startswith("-"):
                    continue
                ind = len(ln) - len(st)
                kv = _split_dsh_yaml_kv(st)
                if kv is None:
                    continue
                k, v_rest = kv
                while stack and stack[-1][0] >= ind:
                    stack.pop()
                v_clean = v_rest.strip()
                is_empty_val = v_clean in ("", "null", "Null", "~", "{}", "[]", '""', "''")
                if not is_empty_val:
                    cred_keys.add(k)
                    for _p_ind, p_k in stack:
                        cred_keys.add(p_k)
                    if stack:
                        anc_slash = "/".join([*(x[1] for x in stack), k])
                        anc_colon = ":".join([*(x[1] for x in stack), k])
                        cred_keys.add(anc_slash)
                        cred_keys.add(anc_colon)
                    if "/" in k:
                        cred_keys.add(k.rsplit("/", 1)[-1])
                    if ":" in k:
                        cred_keys.add(k.rsplit(":", 1)[-1])
                else:
                    stack.append((ind, k))
        except OSError:
            pass

    dotenv_p = dsh_home / ".env"
    if _safe_is_file(dotenv_p):
        try:
            for raw_ln in dotenv_p.read_text("utf-8-sig", errors="replace").splitlines():
                st = raw_ln.strip()
                if not st or st.startswith("#"):
                    continue
                if st.startswith("export "):
                    st = st[7:].strip()
                if "=" not in st:
                    continue
                ek, ev = st.split("=", 1)
                ek_s = ek.strip()
                ev_s = ev.strip().strip("\"'")
                if ek_s and ev_s and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", ek_s):
                    env_keys.add(ek_s)
        except OSError:
            pass

    for ek, ev in env.items():
        ek_s = str(ek or "").strip()
        if ek_s and str(ev or "").strip():
            if ek_s.endswith(("_API_KEY", "_TOKEN", "_KEY", "_SECRET")) or ek_s.startswith(("DEEPSEEK_", "QWEN_", "BAILIAN_", "DASHSCOPE_", "MODELSTUDIO_")):
                env_keys.add(ek_s)
    return cred_keys, env_keys


def _sanitize_dsh_provider_patch_cfg(raw_cfg: Mapping[str, Any]) -> Dict[str, Any]:
    """Copy only non-secret declarative llm-pi-ai provider fields for headless `--patch` forwarding."""
    out: Dict[str, Any] = {}
    for k in _DSH_SAFE_PROVIDER_CFG_KEYS:
        if k in raw_cfg and raw_cfg[k] is not None:
            out[k] = raw_cfg[k]
    raw_ak = raw_cfg.get("apiKey")
    if isinstance(raw_ak, str) and re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", raw_ak.strip()):
        out["apiKey"] = raw_ak.strip()
    return out


def _dump_dsh_yaml_lines(val: Any, indent: int = 0) -> List[str]:
    pad = " " * indent
    if isinstance(val, Mapping):
        if not val:
            return [f"{pad}{{}}"]
        lines: List[str] = []
        for k, v in val.items():
            if v is None:
                continue
            ks = str(k)
            k_out = ks if re.fullmatch(r"[A-Za-z0-9._/-]+", ks) else json.dumps(ks, ensure_ascii=False)
            if isinstance(v, Mapping):
                if not v:
                    lines.append(f"{pad}{k_out}: {{}}")
                else:
                    lines.append(f"{pad}{k_out}:")
                    lines.extend(_dump_dsh_yaml_lines(v, indent + 2))
            elif isinstance(v, list):
                if not v:
                    lines.append(f"{pad}{k_out}: []")
                else:
                    lines.append(f"{pad}{k_out}:")
                    lines.extend(_dump_dsh_yaml_lines(v, indent + 2))
            elif isinstance(v, bool):
                lines.append(f"{pad}{k_out}: {'true' if v else 'false'}")
            elif isinstance(v, (int, float)):
                lines.append(f"{pad}{k_out}: {v}")
            else:
                lines.append(f"{pad}{k_out}: {json.dumps(str(v), ensure_ascii=False)}")
        return lines
    if isinstance(val, list):
        lines_l: List[str] = []
        for it in val:
            if isinstance(it, Mapping) and it:
                sub_lines = _dump_dsh_yaml_lines(it, indent + 2)
                first = sub_lines[0].lstrip(" ")
                lines_l.append(f"{pad}- {first}")
                lines_l.extend(sub_lines[1:])
            elif isinstance(it, bool):
                lines_l.append(f"{pad}- {'true' if it else 'false'}")
            elif isinstance(it, (int, float)):
                lines_l.append(f"{pad}- {it}")
            elif it is not None:
                lines_l.append(f"{pad}- {json.dumps(str(it), ensure_ascii=False)}")
        return lines_l
    return [f"{pad}{json.dumps(val, ensure_ascii=False)}"]


def _probe_dsh_runtime_builtin_models(bin_p: str) -> Dict[str, List[Dict[str, Any]]]:
    """Fast zero-subprocess scan of installed `dsh` runtime `pi-ai` catalog for built-in Qwen Token Plan models."""
    if not bin_p:
        return {}
    bp = Path(bin_p)
    if not _safe_is_file(bp):
        return {}
    try:
        b_mt = int(bp.stat().st_mtime_ns)
    except OSError:
        return {}
    cached = _DSH_RUNTIME_MODELS_CACHE.get(bin_p)
    if cached is not None and cached[0] == b_mt:
        return cached[1]

    cand_files: List[Path] = []
    roots_to_check: List[Path] = []
    resolved_bases = [bp]
    try:
        resolved_bases.append(bp.resolve())
    except OSError:
        pass
    for p_base in resolved_bases:
        cur = p_base.parent
        for _ in range(5):
            if cur not in roots_to_check:
                roots_to_check.append(cur)
            if cur.parent == cur:
                break
            cur = cur.parent
    rel_cands = (
        "node_modules/@mariozechner/pi-ai/dist/models.generated.js",
        "node_modules/@mariozechner/pi-ai/dist/models.generated.mjs",
        "node_modules/@mariozechner/pi-ai/dist/models.json",
        "app.asar.unpacked/node_modules/@mariozechner/pi-ai/dist/models.generated.js",
        "runtime/node_modules/@mariozechner/pi-ai/dist/models.generated.js",
    )
    for rt in roots_to_check:
        for rc in rel_cands:
            cf = rt / rc
            if _safe_is_file(cf) and cf not in cand_files:
                cand_files.append(cf)

    found: Dict[str, List[Dict[str, Any]]] = {}
    for cf in cand_files[:2]:
        try:
            if cf.stat().st_size > 12 * 1024 * 1024:
                continue
            raw_js = cf.read_text("utf-8", errors="replace")
        except OSError:
            continue
        for prov_id in _DSH_BUILTIN_PROVIDER_MODELS:
            for marker in (f'"{prov_id}":', f"'{prov_id}':"):
                pos = raw_js.find(marker)
                if pos < 0:
                    continue
                brace_start = raw_js.find("{", pos + len(marker))
                if brace_start < 0:
                    continue
                depth = 0
                end_idx = -1
                in_str = ""
                esc = False
                limit_end = min(len(raw_js), brace_start + 260_000)
                for i in range(brace_start, limit_end):
                    ch = raw_js[i]
                    if esc:
                        esc = False
                        continue
                    if ch == "\\" and in_str:
                        esc = True
                        continue
                    if in_str:
                        if ch == in_str:
                            in_str = ""
                        continue
                    if ch in ('"', "'"):
                        in_str = ch
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            end_idx = i
                            break
                if end_idx <= brace_start:
                    continue
                blk = raw_js[brace_start:end_idx + 1]
                p_models: List[Dict[str, Any]] = []
                seen_m: set = set()
                # Brace-depth-aware scanner so model entries with nested `cost: { ... }` / `compat: { ... }` objects parse cleanly
                bi = 1
                blen = len(blk)
                b_in_str = ""
                b_esc = False
                b_depth = 1
                obj_start = -1
                while bi < blen - 1:
                    ch_b = blk[bi]
                    if b_esc:
                        b_esc = False
                        bi += 1
                        continue
                    if ch_b == "\\" and b_in_str:
                        b_esc = True
                        bi += 1
                        continue
                    if b_in_str:
                        if ch_b == b_in_str:
                            b_in_str = ""
                        bi += 1
                        continue
                    if ch_b in ('"', "'", "`"):
                        b_in_str = ch_b
                    elif ch_b == "{":
                        b_depth += 1
                        if b_depth == 2:
                            obj_start = bi
                    elif ch_b == "}":
                        if b_depth == 2 and obj_start >= 0:
                            sub = blk[obj_start:bi + 1]
                            m_id = re.search(r'\bid\s*:\s*["\']([^"\']+)["\']', sub)
                            if m_id:
                                mid = m_id.group(1).strip()
                                if mid and mid not in seen_m and _SAFE_MODEL_RE.fullmatch(mid):
                                    m_nm = re.search(r'\bname\s*:\s*["\']([^"\']+)["\']', sub)
                                    m_rs = re.search(r'\breasoning\s*:\s*(true|false)\b', sub)
                                    is_rs = (m_rs.group(1) == "true") if m_rs else True
                                    effs = (["low", "high"] if mid.startswith("deepseek-") else ["low", "medium", "high"]) if is_rs else []
                                    seen_m.add(mid)
                                    p_models.append({"id": mid, "name": (m_nm.group(1).strip() if m_nm else mid), "variants": effs})
                            obj_start = -1
                        b_depth -= 1
                    bi += 1
                if p_models:
                    found[prov_id] = p_models
                    break
        if found:
            break

    _DSH_RUNTIME_MODELS_CACHE[bin_p] = (b_mt, found)
    return found


class HarnessCliDriversMixin:
    """CLI binary discovery, async model catalog cache & live watchdog subprocess streaming."""

    def _cli_bridges_cfg_path(self) -> Path:
        return self.runtime_root / "harness-bridges.json"

    def _load_cli_bridges_cfg(self) -> Dict[str, Dict[str, Any]]:
        p = self._cli_bridges_cfg_path()
        if not p.is_file() or p.is_symlink():
            return {}
        try:
            obj = json.loads(p.read_text("utf-8"))
            if isinstance(obj, Mapping):
                return {str(k).lower(): dict(v) for k, v in obj.items() if isinstance(v, Mapping)}
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save_cli_bridges_cfg(self, data: Mapping[str, Any]) -> None:
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        cfg_p = self._cli_bridges_cfg_path()
        fd, tmp = tempfile.mkstemp(prefix=".hbr-", suffix=".tmp", dir=str(self.runtime_root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                fp.write(json.dumps(dict(data), ensure_ascii=False, indent=2) + "\n")
                fp.flush()
                os.fsync(fp.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, cfg_p)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def _sanitize_display_path(raw_path: str) -> str:
        s = str(raw_path or "").strip()
        if not s:
            return ""
        home_s = str(Path.home())
        if home_s and s.startswith(home_s):
            return "~" + s[len(home_s):]
        if s.startswith("/Applications/"):
            return f"<app>/{Path(s).name}"
        if s.startswith(("/usr/", "/opt/", "/Library/", "/System/", "/private/", "/Users/", "/home/")):
            return f"<bin>/{Path(s).name}"
        return s

    def _ensure_session_actor(self, sess: Dict[str, Any], engine: str, model: str = "") -> str:
        """Auto-checkin a session-bound Gewu duty actor once per WebOS chat session to eliminate cold-start friction."""
        existing = str(sess.get("gewu_actor") or "").strip()
        if existing:
            return existing
        eng_client_map = {
            "opencode": "opencode",
            "antigravity": "antigravity",
            "codex": "codex",
            "deepseek": "deepseek",
            "openclaw": "openclaw",
        }
        cli_id = eng_client_map.get(str(engine or "").strip().lower(), "")
        if not cli_id:
            return ""
        sid = str(sess.get("session_id") or sess.get("id") or "webos").strip()
        sess_key_val = f"webos-{sid}"
        try:
            id_path = (self.ws_root or Path(__file__).resolve().parents[2]) / "GewuSpace/tools/agent_identity.py"
            if not id_path.is_file() or id_path.is_symlink():
                return ""
            id_mod = sys.modules.get("gewu_hb_identity")
            if id_mod is None or getattr(id_mod, "__file__", "") != str(id_path):
                spec = importlib.util.spec_from_file_location("gewu_hb_identity", str(id_path))
                if not spec or not spec.loader:
                    return ""
                id_mod = importlib.util.module_from_spec(spec)
                sys.modules["gewu_hb_identity"] = id_mod
                spec.loader.exec_module(id_mod)
            fake_env = dict(os.environ)
            fake_env["GEWU_SESSION_ID"] = sess_key_val
            eff_ws = self.ws_root or Path(__file__).resolve().parents[2]
            checkin_kwargs: Dict[str, Any] = {
                "client": "custom" if cli_id == "openclaw" else cli_id,
                "model": str(model or engine)[:60],
                "role": "main",
            }
            if cli_id == "openclaw":
                checkin_kwargs["custom_client"] = "openclaw"
            res = id_mod.checkin(eff_ws, fake_env, **checkin_kwargs)
            actor = str(res.get("actor") or "").strip()
            badge = str(res.get("badge_token") or res.get("badge") or "").strip()
            if actor:
                sess["gewu_actor"] = actor
                sess["gewu_session_id"] = sess_key_val
                if badge:
                    sess["gewu_badge"] = badge
                self._save_persisted_sessions()
                return actor
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _build_cli_env(self, sess: Optional[Mapping[str, Any]] = None, *, engine: str = "", turn_id: str = "") -> Dict[str, str]:
        env = dict(os.environ)
        # Strip WebOS/admin/cross-engine secrets from child CLI processes
        for secret_k in (
            "GEWU_ADMIN_TOKEN", "GEWU_OPENCODE_PASSWORD", "OPENCODE_SERVER_PASSWORD",
            "GEWU_WEB_TOKEN", "GEWU_CLI_SESSION_TOKEN",
        ):
            env.pop(secret_k, None)
        eng_l = str(engine or (sess.get("engine") if isinstance(sess, Mapping) else "") or "").strip().lower()
        if eng_l and eng_l != "deepseek":
            env.pop("DEEPSEEK_API_KEY", None)
        if eng_l and eng_l != "codex":
            env.pop("OPENAI_API_KEY", None)
        home = Path.home()
        extra_dirs = [
            str(home / ".local" / "bin"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
            str(home / ".opencode" / "bin"),
            str(home / ".openclaw" / "bin"),
            str(home / ".openclaw" / "npm" / "bin"),
            str(home / ".bun" / "bin"),
            str(home / ".cargo" / "bin"),
            str(home / ".npm-global" / "bin"),
        ]
        cur_path = env.get("PATH") or ""
        parts = [p for p in cur_path.split(os.pathsep) if p]
        for ed in extra_dirs:
            if ed not in parts and _safe_is_dir(Path(ed)):
                parts.append(ed)
        env["PATH"] = os.pathsep.join(parts)
        env.setdefault("HOME", str(home))
        env.setdefault("TERM", "dumb")
        env.setdefault("NO_COLOR", "1")
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        if isinstance(sess, Mapping):
            if sess.get("gewu_session_id"):
                env["GEWU_SESSION_ID"] = str(sess["gewu_session_id"])
            if sess.get("session_id"):
                env["GEWU_COPILOT_SESSION_ID"] = str(sess["session_id"])
            if sess.get("copilot_depth") is not None:
                try:
                    env["GEWU_COPILOT_DEPTH"] = str(int(sess["copilot_depth"]) + 1)
                except (TypeError, ValueError):
                    pass
            if sess.get("gewu_actor"):
                env["GEWU_ACTOR"] = str(sess["gewu_actor"])
            if sess.get("gewu_badge"):
                env["GEWU_BADGE"] = str(sess["gewu_badge"])
        if turn_id:
            env["GEWU_TURN_ID"] = str(turn_id)[:64]
        return env

    def _find_cli_binary(self, engine: str) -> str:
        eng = str(engine or "").strip().lower()
        cfg = self._load_cli_bridges_cfg().get(eng) or {}
        custom = str(cfg.get("cli_path") or "").strip()
        if custom:
            cand = Path(custom).expanduser()
            if _safe_is_file(cand) and os.access(cand, os.X_OK):
                return str(cand)
            if _safe_is_dir(cand) and eng == "deepseek":
                for sub in ("Contents/Resources/runtime/cli/bin/dsh", "resources/runtime/cli/bin/dsh.cmd"):
                    sp = cand / sub
                    if _safe_is_file(sp):
                        return str(sp)
        home = Path.home()
        search_path = self._build_cli_env().get("PATH", "")
        candidates: List[str] = []
        if eng == "opencode":
            w = shutil.which("opencode", path=search_path)
            if w:
                candidates.append(w)
            candidates.extend(["/opt/homebrew/bin/opencode", "/usr/local/bin/opencode", str(home / ".opencode/bin/opencode"), str(home / ".local/bin/opencode")])
        elif eng == "antigravity":
            w = shutil.which("agy", path=search_path)
            if w:
                candidates.append(w)
            candidates.extend([str(home / ".local/bin/agy"), "/opt/homebrew/bin/agy", "/usr/local/bin/agy"])
        elif eng == "codex":
            w = shutil.which("codex", path=search_path)
            if w:
                candidates.append(w)
            candidates.extend([
                "/opt/homebrew/bin/codex",
                "/usr/local/bin/codex",
                str(home / ".local/bin/codex"),
                "/Applications/Codex.app/Contents/Resources/codex",
                str(home / "Applications/Codex.app/Contents/Resources/codex"),
            ])
        elif eng == "deepseek":
            w = shutil.which("dsh", path=search_path)
            if w:
                candidates.append(w)
            candidates.extend([
                str(home / "Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"),
                "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh",
                str(home / ".local/bin/dsh"),
                "/opt/homebrew/bin/dsh",
                "/usr/local/bin/dsh",
            ])
            local_app = os.environ.get("LOCALAPPDATA") or ""
            if local_app:
                candidates.append(str(Path(local_app) / "Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd"))
        elif eng == "openclaw":
            w = shutil.which("openclaw", path=search_path)
            if w:
                candidates.append(w)
            candidates.extend([
                str(home / ".openclaw/bin/openclaw"),
                str(home / ".openclaw/npm/bin/openclaw"),
                "/opt/homebrew/bin/openclaw",
                "/usr/local/bin/openclaw",
                str(home / ".local/bin/openclaw"),
            ])
            local_app = os.environ.get("LOCALAPPDATA") or ""
            if local_app:
                candidates.append(str(Path(local_app) / "Programs/OpenClaw/openclaw.exe"))
        for c in candidates:
            if not c:
                continue
            p = Path(c)
            try:
                is_exec_file = p.is_file() and (os.access(p, os.X_OK) or p.suffix.lower() in (".cmd", ".exe", ".bat"))
            except OSError:
                is_exec_file = False
            if is_exec_file:
                return str(p)
        return ""

    @staticmethod
    def _dsh_home_dir() -> Path:
        return Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh")).expanduser()

    @staticmethod
    def _openclaw_home_dir() -> Path:
        return Path(os.environ.get("OPENCLAW_HOME") or (Path.home() / ".openclaw")).expanduser()

    def _openclaw_read_config(self) -> Dict[str, Any]:
        cfg_p = self._openclaw_home_dir() / "openclaw.json"
        if not cfg_p.is_file():
            return {}
        try:
            raw = json.loads(cfg_p.read_text("utf-8", errors="replace"))
            return dict(raw) if isinstance(raw, Mapping) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _openclaw_ws_agent_id(ws_dir: str) -> str:
        norm = str(ws_dir or "").strip()
        if not norm:
            return "gewu-default"
        return "gewu-" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:8]

    def _openclaw_config_fingerprint(self, bin_p: str = "") -> str:
        cfg_p = self._openclaw_home_dir() / "openclaw.json"
        c_mt, c_sz = 0, 0
        if cfg_p.is_file():
            try:
                st = cfg_p.stat()
                c_mt, c_sz = int(st.st_mtime_ns), int(st.st_size)
            except OSError:
                pass
        b_mt = 0
        if bin_p and _safe_is_file(Path(bin_p)):
            try:
                b_mt = int(Path(bin_p).stat().st_mtime_ns)
            except OSError:
                pass
        return hashlib.sha256(f"oc:v1:{c_mt}:{c_sz}:{b_mt}".encode("utf-8")).hexdigest()[:16]

    def _probe_openclaw_status(self, bin_p: str = "") -> Dict[str, Any]:
        cfg = self._openclaw_read_config()
        gw = cfg.get("gateway") if isinstance(cfg.get("gateway"), Mapping) else {}
        try:
            gw_port = int(gw.get("port") or 18789)
        except (TypeError, ValueError):
            gw_port = 18789
        gw_up = _tcp_alive("127.0.0.1", gw_port, timeout=0.15) if bin_p else False
        ag_defs = (cfg.get("agents") or {}).get("defaults") if isinstance(cfg.get("agents"), Mapping) else {}
        def_m = str((ag_defs or {}).get("model") or "").strip() if isinstance(ag_defs, Mapping) else ""
        models_cfg = cfg.get("models") if isinstance(cfg.get("models"), Mapping) else {}
        providers_cfg = models_cfg.get("providers") if isinstance(models_cfg.get("providers"), Mapping) else {}
        auth_ready = bool(providers_cfg or cfg.get("auth") or def_m or gw_up)
        ws_dir = self._effective_workspace_dir("ring1_local") if hasattr(self, "_effective_workspace_dir") else str(self.ws_root or self.data_root)
        ws_agent_id = self._openclaw_ws_agent_id(ws_dir)
        return {
            "installed": bool(bin_p),
            "gateway_online": gw_up,
            "gateway_port": gw_port,
            "auth_ready": auth_ready,
            "default_model": def_m,
            "ws_agent_id": ws_agent_id,
        }

    def _default_openclaw_models_from_cfg(self) -> Tuple[List[Dict[str, Any]], str]:
        cfg = self._openclaw_read_config()
        efforts = list(_ENGINE_THINKING_DEFAULTS["openclaw"])
        models: List[Dict[str, Any]] = []
        seen: set = set()
        ag_defs = (cfg.get("agents") or {}).get("defaults") if isinstance(cfg.get("agents"), Mapping) else {}
        def_m = str((ag_defs or {}).get("model") or "").strip() if isinstance(ag_defs, Mapping) else ""

        def _push(raw_key: str, label: str = "") -> None:
            rk = str(raw_key or "").strip()
            if not rk or rk in seen:
                return
            seen.add(rk)
            if "/" in rk:
                pid, mid = rk.split("/", 1)
            else:
                pid, mid = "openclaw", rk
            models.append({
                "raw_id": rk,
                "provider_id": pid,
                "model_id": mid,
                "name": str(label or mid),
                "family": pid,
                "variants": efforts,
            })

        if def_m:
            _push(def_m)
        if isinstance(ag_defs, Mapping) and isinstance(ag_defs.get("models"), Mapping):
            for mk, mv in ag_defs["models"].items():
                lbl = str(mv.get("alias") or "") if isinstance(mv, Mapping) else ""
                _push(str(mk), lbl)
        provs = ((cfg.get("models") or {}).get("providers") or {}) if isinstance(cfg.get("models"), Mapping) else {}
        if isinstance(provs, Mapping):
            for pid, pcfg in provs.items():
                if not isinstance(pcfg, Mapping):
                    continue
                plist = pcfg.get("models")
                if isinstance(plist, list):
                    for it in plist:
                        if isinstance(it, Mapping) and it.get("id"):
                            _push(f"{pid}/{it['id']}", str(it.get("name") or it["id"]))
                        elif isinstance(it, str) and it.strip():
                            _push(f"{pid}/{it.strip()}")
                elif isinstance(plist, Mapping):
                    for mid, mobj in plist.items():
                        lbl = str(mobj.get("name") or mid) if isinstance(mobj, Mapping) else str(mid)
                        _push(f"{pid}/{mid}", lbl)
        if not def_m and models:
            def_m = models[0]["raw_id"]
        return models, def_m

    def _probe_openclaw_models_sync(self, bin_p: str) -> Tuple[List[Dict[str, Any]], str]:
        efforts = list(_ENGINE_THINKING_DEFAULTS["openclaw"])
        models: List[Dict[str, Any]] = []
        default_m = ""
        try:
            r = subprocess.run(
                [bin_p, "models", "list", "--json"],
                capture_output=True, text=True, timeout=12,
                stdin=subprocess.DEVNULL, env=self._build_cli_env(engine="openclaw"),
            )
            if r.returncode == 0 and r.stdout.strip():
                parsed = self._parse_openclaw_json_output(r.stdout)
                items = parsed.get("models") if isinstance(parsed, Mapping) and isinstance(parsed.get("models"), list) else []
                for it in items:
                    if not isinstance(it, Mapping):
                        continue
                    rk = str(it.get("key") or it.get("id") or "").strip()
                    if not rk:
                        continue
                    if it.get("available") is False:
                        continue
                    if "/" in rk:
                        pid, mid = rk.split("/", 1)
                    else:
                        pid, mid = "openclaw", rk
                    tags = [str(t).lower() for t in (it.get("tags") or []) if t]
                    if not default_m and "default" in tags:
                        default_m = rk
                    models.append({
                        "raw_id": rk,
                        "provider_id": pid,
                        "model_id": mid,
                        "name": str(it.get("name") or mid),
                        "family": pid,
                        "context_window": int(it.get("contextWindow") or 0),
                        "variants": efforts,
                    })
        except (OSError, subprocess.SubprocessError):
            pass
        if not models:
            return self._default_openclaw_models_from_cfg()
        if not default_m:
            cfg = self._openclaw_read_config()
            ag_defs = (cfg.get("agents") or {}).get("defaults") if isinstance(cfg.get("agents"), Mapping) else {}
            cfg_def = str((ag_defs or {}).get("model") or "").strip() if isinstance(ag_defs, Mapping) else ""
            if cfg_def and any(m["raw_id"] == cfg_def for m in models):
                default_m = cfg_def
            else:
                default_m = models[0]["raw_id"]
        return models, default_m

    @staticmethod
    def _collect_gewu_skill_dirs(ws_path: Path) -> List[str]:
        """Collect real (non-symlink) Gewu domain skills/ and packs/ directories under ws_root."""
        dirs: List[str] = []
        if not ws_path.is_dir():
            return dirs
        try:
            for ch in sorted(ws_path.iterdir()):
                if not ch.is_dir() or ch.is_symlink() or ch.name.startswith("."):
                    continue
                sk_dir = ch / "skills"
                if sk_dir.is_dir() and not sk_dir.is_symlink():
                    if any((d / "SKILL.md").is_file() for d in sk_dir.iterdir() if d.is_dir()):
                        dirs.append(str(sk_dir.resolve()))
            packs_dir = ws_path / "packs"
            if packs_dir.is_dir() and not packs_dir.is_symlink():
                if any((d / "SKILL.md").is_file() for d in packs_dir.iterdir() if d.is_dir()):
                    dirs.append(str(packs_dir.resolve()))
        except OSError:
            pass
        return dirs

    def _sync_openclaw_agent_workspace(self, agent_ws: Path, ws_path: Path, agent_id: str) -> None:
        """Keep OpenClaw's isolated persona workspace synced with Gewu AGENTS.md without polluting ws_root."""
        try:
            agent_ws.mkdir(parents=True, exist_ok=True)
            # Remove BOOTSTRAP.md so OpenClaw never hijacks Turn 1 with onboarding ("Who am I?")
            boot_p = agent_ws / "BOOTSTRAP.md"
            if boot_p.is_file():
                boot_p.unlink(missing_ok=True)
            # Pre-seed IDENTITY.md if missing or still default blank template
            ident_p = agent_ws / "IDENTITY.md"
            need_ident = not ident_p.is_file()
            if not need_ident:
                try:
                    cur_i = ident_p.read_text("utf-8", errors="replace")
                    if "fill this in during your first conversation" in cur_i.lower() or "*(pick something you like)*" in cur_i.lower():
                        need_ident = True
                except OSError:
                    need_ident = True
            if need_ident:
                ident_p.write_text(
                    f"# IDENTITY.md\n\n"
                    f"- **Name:** Gewu Copilot ({agent_id})\n"
                    f"- **Role:** 格物工作区（Gewu Workspace）原生副驾助手\n"
                    f"- **Working Directory:** `{ws_path}`\n"
                    f"- **Subagent Policy:** 在格物内需要创建子代理或调用其他引擎（如 `codex`/`opencode`/`antigravity`/`deepseek`/`openclaw`）时，优先执行 `./gewu.command space copilot-run --engine <引擎> [--model <模型>] [--domain <域>] [--scope <作用域>] --prompt \"<任务>\"`（不传 `--model` 自动用该引擎默认模型），使子代理会话统一纳入格物副驾与「实时任务」全程监控。\n"
                    f"- **Note:** 你已直接运行在格物工作区根目录内，请直接响应用户需求，无需执行初次自我介绍或询问起名流程。\n",
                    encoding="utf-8",
                )
            # Sync AGENTS.md from Gewu workspace root so OpenClaw injects the real Gewu AGENTS.md natively
            src_agents = ws_path / "AGENTS.md"
            dst_agents = agent_ws / "AGENTS.md"
            if src_agents.is_file() and not src_agents.is_symlink():
                src_bytes = src_agents.read_bytes()
                dst_bytes = dst_agents.read_bytes() if dst_agents.is_file() else b""
                if src_bytes != dst_bytes:
                    dst_agents.write_bytes(src_bytes)
        except OSError:
            pass

    def _ensure_openclaw_workspace_agent(self, bin_p: str, ws_dir: str) -> str:
        """Ensure an isolated OpenClaw agent whose cwd is ws_root, AGENTS.md is synced, and Gewu skills load cleanly."""
        if not ws_dir:
            return "main"
        ws_path = Path(ws_dir).resolve()
        norm_ws = str(ws_path)
        agent_id = self._openclaw_ws_agent_id(norm_ws)
        agent_ws = (self._openclaw_home_dir() / "agents" / agent_id / "workspace").resolve()
        norm_agent_ws = str(agent_ws)

        # Always keep AGENTS.md synced and BOOTSTRAP.md absent in OpenClaw's isolated workspace
        self._sync_openclaw_agent_workspace(agent_ws, ws_path, agent_id)

        cfg = self._openclaw_read_config()
        entries = (cfg.get("agents") or {}).get("entries") if isinstance(cfg.get("agents"), Mapping) else {}
        cur_entry = entries.get(agent_id) if isinstance(entries, Mapping) else None
        agent_exists = isinstance(cur_entry, Mapping)
        ws_ok = agent_exists and str(cur_entry.get("workspace") or "").rstrip("/") == norm_agent_ws.rstrip("/")
        cwd_ok = agent_exists and str(cur_entry.get("cwd") or "").rstrip("/") == norm_ws.rstrip("/")

        skills_load = (cfg.get("skills") or {}).get("load") if isinstance(cfg.get("skills"), Mapping) else {}
        cur_targets = [str(t) for t in (skills_load.get("allowSymlinkTargets") or []) if str(t).strip()] if isinstance(skills_load, Mapping) else []
        cur_extra = [str(d) for d in (skills_load.get("extraDirs") or []) if str(d).strip()] if isinstance(skills_load, Mapping) else []
        gewu_skill_dirs = self._collect_gewu_skill_dirs(ws_path)
        symlink_ok = any(t.rstrip("/") == norm_ws.rstrip("/") for t in cur_targets)
        extra_ok = all(any(e.rstrip("/") == d.rstrip("/") for e in cur_extra) for d in gewu_skill_dirs)

        if ws_ok and cwd_ok and symlink_ok and extra_ok:
            self._openclaw_ws_agents[norm_ws] = agent_id
            return agent_id

        env = self._build_cli_env(engine="openclaw")
        if not agent_exists:
            try:
                subprocess.run(
                    [bin_p, "agents", "add", "--non-interactive", "--workspace", norm_agent_ws, agent_id, "--json"],
                    cwd=norm_ws, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=15, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            # Re-sync after `agents add` in case OpenClaw seeded BOOTSTRAP.md / default AGENTS.md
            self._sync_openclaw_agent_workspace(agent_ws, ws_path, agent_id)
        elif not ws_ok:
            try:
                subprocess.run(
                    [bin_p, "config", "set", f"agents.entries.{agent_id}.workspace", norm_agent_ws],
                    cwd=norm_ws, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=12, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

        if not cwd_ok:
            try:
                subprocess.run(
                    [bin_p, "config", "set", f"agents.entries.{agent_id}.cwd", norm_ws],
                    cwd=norm_ws, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=12, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

        if not symlink_ok:
            merged_targets: List[str] = list(cur_targets)
            if not any(t.rstrip("/") == norm_ws.rstrip("/") for t in merged_targets):
                merged_targets.append(norm_ws)
            try:
                subprocess.run(
                    [bin_p, "config", "set", "skills.load.allowSymlinkTargets", json.dumps(merged_targets, ensure_ascii=False), "--strict-json"],
                    cwd=norm_ws, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=12, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

        if not extra_ok and gewu_skill_dirs:
            merged_extra: List[str] = list(cur_extra)
            for d in gewu_skill_dirs:
                if not any(e.rstrip("/") == d.rstrip("/") for e in merged_extra):
                    merged_extra.append(d)
            try:
                subprocess.run(
                    [bin_p, "config", "set", "skills.load.extraDirs", json.dumps(merged_extra, ensure_ascii=False), "--strict-json"],
                    cwd=norm_ws, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=12, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

        self._openclaw_ws_agents[norm_ws] = agent_id
        return agent_id

    @staticmethod
    def _parse_openclaw_json_output(raw_text: str) -> Optional[Dict[str, Any]]:
        s = str(raw_text or "").strip()
        if not s:
            return None
        try:
            obj = json.loads(s)
            if isinstance(obj, Mapping):
                return dict(obj)
        except json.JSONDecodeError:
            pass
        dec = json.JSONDecoder()
        for idx, ch in enumerate(s):
            if ch != "{":
                continue
            try:
                obj, _end = dec.raw_decode(s, idx)
                if isinstance(obj, Mapping):
                    return dict(obj)
            except json.JSONDecodeError:
                continue
        return None

    def _deepseek_config_fingerprint(self, bin_p: str = "") -> str:
        dsh_home = self._dsh_home_dir()
        cfg = self._load_cli_bridges_cfg().get("deepseek") or {}
        forced_route = str(cfg.get("route") or "auto").strip()
        cred_keys, env_keys = _scan_dsh_credential_keys(dsh_home, os.environ)
        watched = (
            "profiles/headless/cordis.patch.yml",
            "profiles/web/cordis.patch.yml",
            "profiles/desktop/cordis.patch.yml",
            "cordis.patch.yml",
            "settings.yaml",
            ".credentials.yaml",
            ".env",
        )
        fstats: List[Tuple[str, int, int]] = []
        for rel in watched:
            fp = dsh_home / rel
            if _safe_is_file(fp):
                try:
                    st = fp.stat()
                    fstats.append((rel, int(st.st_mtime_ns), int(st.st_size)))
                except OSError:
                    pass
        bin_mt = 0
        if bin_p and _safe_is_file(Path(bin_p)):
            try:
                bin_mt = int(Path(bin_p).stat().st_mtime_ns)
            except OSError:
                pass
        payload = json.dumps({
            "rev": DSH_CATALOG_CACHE_REV,
            "route": forced_route,
            "bin_mt": bin_mt,
            "files": fstats,
            "cred_keys": sorted(cred_keys),
            "env_keys": sorted(env_keys),
        }, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def _inspect_deepseek_harness(self, bin_p: str = "") -> Dict[str, Any]:
        """Discover all configured providers, models & auth across $DSH_HOME layers + built-in Qwen Token Plan catalog."""
        dsh_home = self._dsh_home_dir()
        cfg = self._load_cli_bridges_cfg().get("deepseek") or {}
        raw_route = str(cfg.get("route") or "auto").strip()
        forced_route = "auto" if (not raw_route or raw_route.lower() == "auto") else raw_route
        cred_keys, env_keys = _scan_dsh_credential_keys(dsh_home, os.environ)

        providers_cfg: Dict[str, Dict[str, Any]] = {}
        providers_in_headless: set = set()
        providers_disabled: set = set()
        providers_order: List[str] = []
        def_provider = ""
        def_model = ""
        def_effort = ""
        acct_disabled = False

        def _register_provider(pid_raw: str, p_cfg: Mapping[str, Any], *, is_global_or_headless: bool, plugin_disabled: bool = False) -> None:
            pid = str(pid_raw or "").strip()
            if not pid or not _SAFE_DSH_PROVIDER_RE.fullmatch(pid):
                return
            if pid not in providers_order:
                providers_order.append(pid)
            merged = dict(providers_cfg.get(pid) or {})
            sanitized = _sanitize_dsh_provider_patch_cfg(p_cfg)
            for k_s, v_s in sanitized.items():
                if k_s in ("models", "modelOverrides") and isinstance(v_s, Mapping) and isinstance(merged.get(k_s), Mapping):
                    merged[k_s] = {**dict(merged[k_s]), **dict(v_s)}
                else:
                    merged[k_s] = v_s
            providers_cfg[pid] = merged
            if is_global_or_headless:
                providers_in_headless.add(pid)
            if plugin_disabled or p_cfg.get("enabled") is False or p_cfg.get("disabled") is True:
                providers_disabled.add(pid)
            elif p_cfg.get("enabled") is True or p_cfg.get("disabled") is False:
                providers_disabled.discard(pid)

        def _walk_cordis_entries(node: Any, *, is_global_or_headless: bool) -> None:
            nonlocal def_provider, def_model, def_effort, acct_disabled
            if not isinstance(node, list):
                return
            for item in node:
                if not isinstance(item, Mapping):
                    continue
                if isinstance(item.get("insert"), list):
                    _walk_cordis_entries(item["insert"], is_global_or_headless=is_global_or_headless)
                eid = str(item.get("id") or "").strip()
                ename = str(item.get("name") or "").strip()
                edis = item.get("disabled") is True
                ecfg = item.get("config") if isinstance(item.get("config"), Mapping) else {}
                if eid == "deepseek-account" or ename.endswith("deepseek-account"):
                    if item.get("disabled") is True and is_global_or_headless:
                        acct_disabled = True
                    elif item.get("disabled") is False:
                        acct_disabled = False
                if eid == "agent-default-model" or ename.endswith("agent-default-model"):
                    if not edis:
                        if str(ecfg.get("provider") or "").strip():
                            def_provider = str(ecfg["provider"]).strip()
                        if str(ecfg.get("model") or "").strip():
                            def_model = str(ecfg["model"]).strip()
                        if str(ecfg.get("reasoningEffort") or "").strip():
                            def_effort = str(ecfg["reasoningEffort"]).strip()
                if eid == "llm-pi-ai" or ename in ("@deepseek-ai/dsh-llm-pi-ai", "dsh-llm-pi-ai"):
                    p_map = ecfg.get("providers") if isinstance(ecfg.get("providers"), Mapping) else {}
                    for pk, pv in p_map.items():
                        if isinstance(pv, Mapping):
                            _register_provider(str(pk), pv, is_global_or_headless=is_global_or_headless, plugin_disabled=edis)
                elif ename in ("@deepseek-ai/dsh-llm-pi-ai/provider", "dsh-llm-pi-ai/provider"):
                    pk_single = str(ecfg.get("provider") or eid or "").strip()
                    if pk_single:
                        _register_provider(pk_single, ecfg, is_global_or_headless=is_global_or_headless, plugin_disabled=edis)

        patch_layers = (
            ("web", dsh_home / "profiles/web/cordis.patch.yml", False),
            ("desktop", dsh_home / "profiles/desktop/cordis.patch.yml", False),
            ("home", dsh_home / "cordis.patch.yml", True),
            ("headless", dsh_home / "profiles/headless/cordis.patch.yml", True),
        )
        for _lname, lp, is_gh in patch_layers:
            if _safe_is_file(lp):
                try:
                    parsed_l = _parse_dsh_yaml(lp.read_text("utf-8-sig", errors="replace"))
                    if isinstance(parsed_l, list):
                        _walk_cordis_entries(parsed_l, is_global_or_headless=is_gh)
                    elif isinstance(parsed_l, Mapping) and isinstance(parsed_l.get("plugins"), list):
                        _walk_cordis_entries(parsed_l["plugins"], is_global_or_headless=is_gh)
                except OSError:
                    pass

        settings_p = dsh_home / "settings.yaml"
        if _safe_is_file(settings_p):
            try:
                s_doc = _parse_dsh_yaml(settings_p.read_text("utf-8-sig", errors="replace"))
                if isinstance(s_doc, Mapping):
                    adm = s_doc.get("agent-default-model")
                    if isinstance(adm, Mapping):
                        adm_cfg = adm.get("config") if isinstance(adm.get("config"), Mapping) else adm
                        if str(adm_cfg.get("provider") or "").strip():
                            def_provider = str(adm_cfg["provider"]).strip()
                        if str(adm_cfg.get("model") or "").strip():
                            def_model = str(adm_cfg["model"]).strip()
                        if str(adm_cfg.get("reasoningEffort") or "").strip():
                            def_effort = str(adm_cfg["reasoningEffort"]).strip()
                    lpa = s_doc.get("llm-pi-ai")
                    if isinstance(lpa, Mapping):
                        lpa_cfg = lpa.get("config") if isinstance(lpa.get("config"), Mapping) else lpa
                        p_map = lpa_cfg.get("providers") if isinstance(lpa_cfg.get("providers"), Mapping) else {}
                        for pk, pv in p_map.items():
                            if isinstance(pv, Mapping):
                                _register_provider(str(pk), pv, is_global_or_headless=True)
            except OSError:
                pass

        # Auto-discover built-in Qwen Token Plan providers referenced in credentials, agent-default-model, or forced route
        for bp_id in _DSH_BUILTIN_PROVIDER_MODELS:
            in_creds = (
                bp_id in cred_keys
                or f"llm-pi-ai/{bp_id}" in cred_keys
                or f"llm-pi-ai:{bp_id}" in cred_keys
                or f"{bp_id}/default" in cred_keys
            )
            if bp_id not in providers_cfg and (in_creds or def_provider == bp_id or forced_route == bp_id):
                _register_provider(bp_id, {"enabled": True}, is_global_or_headless=False)

        if def_provider and _SAFE_DSH_PROVIDER_RE.fullmatch(def_provider) and def_provider not in ("deepseek-account", "deepseek-official") and def_provider not in providers_cfg:
            _register_provider(def_provider, {"enabled": True}, is_global_or_headless=False)

        def _is_provider_authed(pid: str) -> bool:
            if pid == "deepseek-account":
                return (not acct_disabled) and (
                    "deepseek-account-platform/default" in cred_keys
                    or "deepseek-account" in cred_keys
                )
            if pid == "deepseek-official":
                return ("DEEPSEEK_API_KEY" in env_keys) or ("deepseek-official" in cred_keys)
            if pid in cred_keys or f"llm-pi-ai/{pid}" in cred_keys or f"llm-pi-ai:{pid}" in cred_keys or f"{pid}/default" in cred_keys:
                return True
            pcfg = providers_cfg.get(pid) or {}
            ak_env = str(pcfg.get("apiKeyEnv") or "").strip()
            if ak_env and ak_env in env_keys:
                return True
            raw_ak = str(pcfg.get("apiKey") or "").strip()
            if raw_ak.startswith("${") and raw_ak.endswith("}") and raw_ak[2:-1] in env_keys:
                return True
            for def_ek in _DSH_PROVIDER_DEFAULT_ENV_KEYS.get(pid, ()):
                if def_ek in env_keys:
                    return True
            base_u = str(pcfg.get("baseURL") or "").lower()
            if any(dom_k in base_u for dom_k in ("qianwenaiapi", "qwencloudapi", "dashscope", "aliyuncs")):
                if any(ek in env_keys for ek in ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "QWEN_API_KEY", "MODELSTUDIO_API_KEY")):
                    return True
            return False

        active_pi_providers = [p for p in providers_order if p not in providers_disabled]
        has_acct = _is_provider_authed("deepseek-account")
        has_off = _is_provider_authed("deepseek-official")

        # Determine effective route
        if forced_route != "auto":
            eff_route = forced_route
        elif def_provider and def_provider not in providers_disabled and (_is_provider_authed(def_provider) or def_provider in active_pi_providers or def_provider in ("deepseek-account", "deepseek-official")):
            eff_route = def_provider
        else:
            authed_pi = [p for p in active_pi_providers if _is_provider_authed(p)]
            if authed_pi:
                eff_route = authed_pi[0]
            elif has_acct:
                eff_route = "deepseek-account"
            elif has_off:
                eff_route = "deepseek-official"
            elif active_pi_providers:
                eff_route = active_pi_providers[0]
            else:
                eff_route = "deepseek-account"

        auth_ready = _is_provider_authed(eff_route) or any(_is_provider_authed(p) for p in active_pi_providers) or has_acct or has_off

        # Assemble ordered list of providers whose models should appear in the catalog
        catalog_providers: List[str] = []
        for cand_p in [eff_route, def_provider, *active_pi_providers]:
            if cand_p and cand_p not in providers_disabled and cand_p not in catalog_providers and _SAFE_DSH_PROVIDER_RE.fullmatch(cand_p):
                catalog_providers.append(cand_p)
        if has_acct and "deepseek-account" not in catalog_providers:
            catalog_providers.append("deepseek-account")
        if has_off and "deepseek-official" not in catalog_providers:
            catalog_providers.append("deepseek-official")
        if not catalog_providers:
            catalog_providers.append("deepseek-account")

        rt_builtins = _probe_dsh_runtime_builtin_models(bin_p) if any(p in _DSH_BUILTIN_PROVIDER_MODELS for p in catalog_providers) else {}

        models_out: List[Dict[str, Any]] = []
        seen_raw_ids: set = set()

        def _infer_family(mid_s: str, pid_s: str) -> str:
            ml = mid_s.lower()
            for fam in ("qwen", "deepseek", "glm", "kimi", "minimax", "claude", "gpt", "gemini"):
                if fam in ml:
                    return fam
            return pid_s.split("-", 1)[0].lower() or "deepseek"

        def _add_model_entry(pid_s: str, mid_s: str, mname_s: str, variants_l: List[str]) -> None:
            mid_c = str(mid_s or "").strip()
            if not mid_c or not _SAFE_MODEL_RE.fullmatch(mid_c):
                return
            raw_id = f"{pid_s}/{mid_c}"
            if raw_id in seen_raw_ids:
                return
            seen_raw_ids.add(raw_id)
            models_out.append({
                "raw_id": raw_id,
                "provider_id": pid_s,
                "model_id": mid_c,
                "name": str(mname_s or mid_c).strip() or mid_c,
                "family": _infer_family(mid_c, pid_s),
                "variants": list(variants_l),
            })

        for pid in catalog_providers:
            if pid in ("deepseek-account", "deepseek-official"):
                if def_provider == pid and def_model:
                    _add_model_entry(pid, def_model, def_model, ["low", "high"])
                for mid_k, mname_k in _DEEPSEEK_KNOWN_MODELS:
                    _add_model_entry(pid, mid_k, mname_k, ["low", "high"])
                continue

            pcfg = providers_cfg.get(pid) or {}
            overrides = pcfg.get("modelOverrides") if isinstance(pcfg.get("modelOverrides"), Mapping) else {}
            explicit_models = pcfg.get("models") if isinstance(pcfg.get("models"), list) else []

            if explicit_models:
                for em in explicit_models:
                    if isinstance(em, str):
                        em_id = em.strip()
                        ov = overrides.get(em_id) if isinstance(overrides.get(em_id), Mapping) else {}
                        if ov.get("enabled") is False:
                            continue
                        effs = ["low", "high"] if em_id.startswith("deepseek-") else ["low", "medium", "high"]
                        _add_model_entry(pid, em_id, str(ov.get("name") or em_id), effs)
                    elif isinstance(em, Mapping):
                        em_id = str(em.get("id") or em.get("model") or "").strip()
                        if not em_id:
                            continue
                        ov = overrides.get(em_id) if isinstance(overrides.get(em_id), Mapping) else {}
                        if em.get("enabled") is False or ov.get("enabled") is False:
                            continue
                        rs_val = ov.get("reasoning") if "reasoning" in ov else em.get("reasoning", True)
                        effs = ([] if rs_val is False else (["low", "high"] if em_id.startswith("deepseek-") else ["low", "medium", "high"]))
                        m_disp = str(ov.get("name") or em.get("name") or em.get("displayName") or em_id)
                        _add_model_entry(pid, em_id, m_disp, effs)
            else:
                # Built-in catalog provider (e.g., qwen-token-plan*) or Qwen Token Plan compatible endpoint without explicit `models:`
                base_u = str(pcfg.get("baseURL") or "").lower()
                builtin_tuples: List[Tuple[str, str, List[str]]] = []
                if pid in rt_builtins:
                    for rm in rt_builtins[pid]:
                        builtin_tuples.append((rm["id"], rm["name"], list(rm.get("variants") or [])))
                for bm_id, bm_name, bm_vars in _DSH_BUILTIN_PROVIDER_MODELS.get(pid, ()):
                    if not any(x[0] == bm_id for x in builtin_tuples):
                        builtin_tuples.append((bm_id, bm_name, list(bm_vars)))
                if not builtin_tuples and any(k in base_u for k in ("token-plan.maas.qianwenaiapi", "token-plan.maas.qwencloudapi")):
                    builtin_tuples = list(_DSH_QWEN_PERSONAL_MODELS)

                for bm_id, bm_name, bm_vars in builtin_tuples:
                    ov = overrides.get(bm_id) if isinstance(overrides.get(bm_id), Mapping) else {}
                    if ov.get("enabled") is False:
                        continue
                    effs = ([] if ov.get("reasoning") is False else (list(bm_vars) or ["low", "medium", "high"]))
                    _add_model_entry(pid, bm_id, str(ov.get("name") or bm_name), effs)

                for ov_id, ov_cfg in overrides.items():
                    if isinstance(ov_cfg, Mapping) and ov_cfg.get("enabled") is not False:
                        ov_s = str(ov_id).strip()
                        effs = [] if ov_cfg.get("reasoning") is False else (["low", "high"] if ov_s.startswith("deepseek-") else ["low", "medium", "high"])
                        _add_model_entry(pid, ov_s, str(ov_cfg.get("name") or ov_s), effs)

            if def_provider == pid and def_model:
                effs_def = ["low", "high"] if def_model.startswith("deepseek-") else ["low", "medium", "high"]
                _add_model_entry(pid, def_model, def_model, effs_def)

        # Resolve default_model raw_id (`<provider>/<model>`)
        resolved_def = ""
        if forced_route != "auto":
            if def_provider == forced_route and def_model and f"{forced_route}/{def_model}" in seen_raw_ids:
                resolved_def = f"{forced_route}/{def_model}"
            elif def_model and f"{forced_route}/{def_model}" in seen_raw_ids:
                resolved_def = f"{forced_route}/{def_model}"
            else:
                resolved_def = next((m["raw_id"] for m in models_out if m["provider_id"] == forced_route), "")
        if not resolved_def and def_provider and def_model and f"{def_provider}/{def_model}" in seen_raw_ids:
            resolved_def = f"{def_provider}/{def_model}"
        if not resolved_def and def_model:
            resolved_def = next((m["raw_id"] for m in models_out if m["model_id"] == def_model), "")
        if not resolved_def and models_out:
            resolved_def = models_out[0]["raw_id"]
        if not resolved_def:
            resolved_def = f"{eff_route}/deepseek-flash"

        avail_routes: List[str] = ["auto"]
        for r_cand in [*active_pi_providers, eff_route, "deepseek-account", "deepseek-official"]:
            if r_cand and r_cand not in avail_routes and _SAFE_DSH_PROVIDER_RE.fullmatch(r_cand):
                avail_routes.append(r_cand)

        headless_patch_providers: Dict[str, Dict[str, Any]] = {}
        for pid in active_pi_providers:
            if pid not in providers_in_headless:
                headless_patch_providers[pid] = dict(providers_cfg.get(pid) or {"enabled": True})

        return {
            "effective_route": eff_route,
            "auth_ready": auth_ready,
            "default_model": resolved_def,
            "default_effort": def_effort,
            "models": models_out,
            "available_routes": avail_routes,
            "providers_detected": active_pi_providers,
            "headless_patch_providers": headless_patch_providers,
        }

    def _detect_deepseek_route_and_auth(self) -> Tuple[str, bool, str]:
        """Return (effective_route, auth_ready, default_model) for DeepSeek Harness without touching secrets."""
        info = self._inspect_deepseek_harness(self._find_cli_binary("deepseek"))
        return str(info["effective_route"]), bool(info["auth_ready"]), str(info["default_model"])

    def _cli_catalog_disk_path(self) -> Path:
        return self.runtime_root / "cli-catalog-cache.json"

    def _load_cli_catalog_disk(self) -> None:
        if self._cli_disk_loaded:
            return
        self._cli_disk_loaded = True
        p = self._cli_catalog_disk_path()
        if not p.is_file() or p.is_symlink():
            return
        try:
            obj = json.loads(p.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(obj, Mapping):
            return
        now_w = time.time()
        now_m = time.monotonic()
        engines_map = obj.get("engines") if isinstance(obj.get("engines"), Mapping) else {}
        for eng_k, rec in engines_map.items():
            if not isinstance(rec, Mapping):
                continue
            eng_l = str(eng_k).lower()
            if eng_l == "deepseek":
                if int(rec.get("rev") or 0) != DSH_CATALOG_CACHE_REV:
                    continue
                self._dsh_catalog_fp = str(rec.get("fingerprint") or "")
            elif eng_l == "openclaw":
                self._openclaw_catalog_fp = str(rec.get("fingerprint") or "")
            saved_at = float(rec.get("saved_at") or 0.0)
            models = rec.get("models") if isinstance(rec.get("models"), list) else []
            def_m = str(rec.get("default_model") or "")
            age = max(0.0, now_w - saved_at)
            if models:
                # Map wall-clock age back into monotonic cache timestamp so TTL works across restarts
                self._cli_catalog_cache[eng_l] = (now_m - min(age, 3600.0), list(models), def_m)

    def _save_cli_catalog_disk(self, eng: str, models: List[Dict[str, Any]], default_m: str, *, extra_meta: Optional[Mapping[str, Any]] = None) -> None:
        p = self._cli_catalog_disk_path()
        with self._io_lock:
            cur: Dict[str, Any] = {}
            if p.is_file() and not p.is_symlink():
                try:
                    raw = json.loads(p.read_text("utf-8"))
                    if isinstance(raw, Mapping) and isinstance(raw.get("engines"), Mapping):
                        cur = dict(raw["engines"])
                except (OSError, json.JSONDecodeError):
                    cur = {}
            entry_rec: Dict[str, Any] = {"saved_at": time.time(), "models": list(models), "default_model": str(default_m or "")}
            if isinstance(extra_meta, Mapping):
                entry_rec.update(dict(extra_meta))
            cur[eng] = entry_rec
            try:
                self.runtime_root.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=".clicat-", suffix=".tmp", dir=str(self.runtime_root))
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                        fp.write(json.dumps({"schema": "gewu.cli-catalog-cache/v1", "engines": cur}, ensure_ascii=False, indent=2) + "\n")
                        fp.flush()
                    os.chmod(tmp, 0o600)
                    os.replace(tmp, p)
                except Exception:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
            except OSError:
                pass

    def _default_antigravity_models(self) -> Tuple[List[Dict[str, Any]], str]:
        efforts = list(_ENGINE_THINKING_DEFAULTS["antigravity"])
        models = [
            {"raw_id": mid, "provider_id": "antigravity", "model_id": mid, "name": mname, "family": mid.split("-")[0], "variants": efforts}
            for mid, mname in (
                ("gemini-4-neon-high", "Gemini Neon (High)"),
                ("gemini-4-hydrogen-medium", "Gemini Hydrogen (Medium)"),
                ("gemini-4-carbon-medium", "Gemini Carbon (Medium)"),
                ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
            )
        ]
        return models, "gemini-4-hydrogen-medium"

    def _probe_antigravity_models_sync(self, bin_p: str) -> Tuple[List[Dict[str, Any]], str]:
        efforts = list(_ENGINE_THINKING_DEFAULTS["antigravity"])
        models: List[Dict[str, Any]] = []
        try:
            r = subprocess.run(
                [bin_p, "models"],
                capture_output=True, text=True, timeout=8,
                stdin=subprocess.DEVNULL, env=self._build_cli_env(),
            )
            if r.returncode == 0 and r.stdout.strip():
                for ln in r.stdout.splitlines():
                    s = ln.strip()
                    if not s or "\t" not in s:
                        continue
                    mid, mname = [x.strip() for x in s.split("\t", 1)]
                    if not mid:
                        continue
                    models.append({
                        "raw_id": mid,
                        "provider_id": "antigravity",
                        "model_id": mid,
                        "name": mname or mid,
                        "family": mid.split("-")[0],
                        "variants": efforts,
                    })
        except (OSError, subprocess.SubprocessError):
            pass
        if not models:
            return self._default_antigravity_models()
        default_m = next((m["raw_id"] for m in models if "hydrogen-medium" in m["raw_id"] or "neon-medium" in m["raw_id"]), models[0]["raw_id"])
        return models, default_m

    def _kick_bg_cli_catalog_refresh(self, eng: str, bin_p: str) -> None:
        with self._lock:
            if eng in self._cli_refreshing:
                return
            self._cli_refreshing.add(eng)

        def _worker() -> None:
            try:
                if eng == "antigravity":
                    models, def_m = self._probe_antigravity_models_sync(bin_p)
                    self._cli_catalog_cache[eng] = (time.monotonic(), models, def_m)
                    self._save_cli_catalog_disk(eng, models, def_m)
                    if self.event_hub is not None:
                        self.event_hub.publish("harness.catalog_updated", {"engine": eng, "count": len(models)})
                elif eng == "openclaw":
                    models, def_m = self._probe_openclaw_models_sync(bin_p)
                    oc_fp = self._openclaw_config_fingerprint(bin_p)
                    self._openclaw_catalog_fp = oc_fp
                    self._cli_catalog_cache[eng] = (time.monotonic(), models, def_m)
                    self._save_cli_catalog_disk(eng, models, def_m, extra_meta={"fingerprint": oc_fp})
                    if self.event_hub is not None:
                        self.event_hub.publish("harness.catalog_updated", {"engine": eng, "count": len(models)})
            finally:
                with self._lock:
                    self._cli_refreshing.discard(eng)

        threading.Thread(target=_worker, daemon=True, name=f"cli-cat-{eng}").start()

    def _get_cli_engine_catalog(self, engine: str, *, force_refresh: bool = False) -> Tuple[List[Dict[str, Any]], str]:
        eng = str(engine or "").strip().lower()
        self._load_cli_catalog_disk()
        now = time.monotonic()
        bin_p_probe = self._find_cli_binary(eng) if eng == "deepseek" else ""
        dsh_fp_cur = self._deepseek_config_fingerprint(bin_p_probe) if eng == "deepseek" else ""
        if eng == "deepseek" and dsh_fp_cur != getattr(self, "_dsh_catalog_fp", ""):
            force_refresh = True
        oc_fp_cur = self._openclaw_config_fingerprint(self._find_cli_binary("openclaw")) if eng == "openclaw" else ""
        if eng == "openclaw" and oc_fp_cur and oc_fp_cur != getattr(self, "_openclaw_catalog_fp", ""):
            # Config changed -> refresh async unless explicitly forced
            pass
        cached = self._cli_catalog_cache.get(eng)
        if not force_refresh and cached is not None and (now - cached[0]) < 600.0:
            if eng in ("antigravity", "openclaw") and (
                (now - cached[0]) > 180.0
                or (eng == "openclaw" and oc_fp_cur != getattr(self, "_openclaw_catalog_fp", ""))
            ):
                bin_p_bg = self._find_cli_binary(eng)
                if bin_p_bg:
                    self._kick_bg_cli_catalog_refresh(eng, bin_p_bg)
            return list(cached[1]), cached[2]

        bin_p = bin_p_probe if eng == "deepseek" else self._find_cli_binary(eng)
        models: List[Dict[str, Any]] = []
        default_m = ""
        if not bin_p:
            self._cli_catalog_cache[eng] = (now, [], "")
            return [], ""

        if eng == "antigravity":
            if force_refresh:
                models, default_m = self._probe_antigravity_models_sync(bin_p)
                self._cli_catalog_cache[eng] = (now, models, default_m)
                self._save_cli_catalog_disk(eng, models, default_m)
                return list(models), default_m
            # Non-blocking stale-while-revalidate: return disk cache or built-in defaults in <2ms, refresh async
            if cached is not None and cached[1]:
                models, default_m = list(cached[1]), cached[2]
            else:
                models, default_m = self._default_antigravity_models()
                self._cli_catalog_cache[eng] = (now - 500.0, models, default_m)
            self._kick_bg_cli_catalog_refresh(eng, bin_p)
            return list(models), default_m

        elif eng == "codex":
            cache_p = Path.home() / ".codex" / "models_cache.json"
            if _safe_is_file(cache_p):
                try:
                    raw_c = json.loads(cache_p.read_text("utf-8", errors="replace"))
                    items = raw_c.get("models") if isinstance(raw_c, Mapping) else (raw_c if isinstance(raw_c, list) else [])
                    for it in items:
                        if not isinstance(it, Mapping):
                            continue
                        slug = str(it.get("slug") or it.get("id") or "").strip()
                        if not slug:
                            continue
                        if it.get("visibility") == "hide":
                            continue
                        dname = str(it.get("display_name") or slug).strip()
                        raw_lvls = it.get("supported_reasoning_levels") or []
                        lvls = [str(lv.get("effort")).strip() for lv in raw_lvls if isinstance(lv, Mapping) and lv.get("effort")]
                        if not lvls:
                            lvls = list(_ENGINE_THINKING_DEFAULTS["codex"])
                        models.append({
                            "raw_id": slug,
                            "provider_id": "openai-codex",
                            "model_id": slug,
                            "name": dname,
                            "family": "codex",
                            "variants": lvls,
                        })
                except (OSError, json.JSONDecodeError):
                    pass
            if not models:
                lvls = list(_ENGINE_THINKING_DEFAULTS["codex"])
                for slug, dname in (("gpt-5.6-terra", "GPT-5.6-Terra"), ("gpt-5.6-luna", "GPT-5.6-Luna"), ("gpt-6-luna", "GPT-6-Luna")):
                    models.append({"raw_id": slug, "provider_id": "openai-codex", "model_id": slug, "name": dname, "family": "codex", "variants": lvls})
            # Check config.toml for configured model
            cfg_toml = Path.home() / ".codex" / "config.toml"
            if _safe_is_file(cfg_toml):
                try:
                    m_cfg = re.search(r'^\s*model\s*=\s*"([^"]+)"', cfg_toml.read_text("utf-8", errors="replace"), re.M)
                    if m_cfg:
                        default_m = m_cfg.group(1).strip()
                except OSError:
                    pass
            if not default_m and models:
                default_m = next((m["raw_id"] for m in models if "codex-auto-review" not in m["raw_id"]), models[0]["raw_id"])

        if eng == "openclaw":
            if force_refresh:
                models, default_m = self._probe_openclaw_models_sync(bin_p)
                self._openclaw_catalog_fp = oc_fp_cur
                self._cli_catalog_cache[eng] = (now, models, default_m)
                self._save_cli_catalog_disk(eng, models, default_m, extra_meta={"fingerprint": oc_fp_cur})
                return list(models), default_m
            if cached is not None and cached[1]:
                models, default_m = list(cached[1]), cached[2]
            else:
                models, default_m = self._default_openclaw_models_from_cfg()
                self._cli_catalog_cache[eng] = (now - 500.0, models, default_m)
            self._kick_bg_cli_catalog_refresh(eng, bin_p)
            return list(models), default_m

        extra_disk_meta: Optional[Dict[str, Any]] = None
        if eng == "deepseek":
            dsh_info = self._inspect_deepseek_harness(bin_p)
            models = list(dsh_info.get("models") or [])
            default_m = str(dsh_info.get("default_model") or (models[0]["raw_id"] if models else "deepseek-account/deepseek-flash"))
            self._dsh_catalog_fp = dsh_fp_cur
            extra_disk_meta = {"rev": DSH_CATALOG_CACHE_REV, "fingerprint": dsh_fp_cur}

        self._cli_catalog_cache[eng] = (now, models, default_m)
        self._save_cli_catalog_disk(eng, models, default_m, extra_meta=extra_disk_meta)
        return list(models), default_m

    def start_auth_flow(self, engine: str, *, mode: str = "device_code", provider: str = "") -> Dict[str, Any]:
        eng = str(engine or "").strip().lower()
        if eng not in ("opencode", "codex"):
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_INVALID_ENGINE", "message": "仅支持 opencode 或 codex 认证流"}
        bin_exists = bool(shutil.which(eng) or _safe_is_file(Path(f"/usr/local/bin/{eng}")))
        flow_id = f"auth-{eng}-{secrets.token_hex(4)}"
        if not bin_exists:
            return {
                "schema": HARNESS_SCHEMA,
                "ok": True,
                "action": "auth_flow",
                "flow_id": flow_id,
                "engine": eng,
                "state": "binary_not_bundled",
                "vault_path": "/opt/gewu/harness-home (0700 uid=1002)",
                "instruction": f"当前镜像未内置 {eng} 二进制；将 linux/arm64 {eng} 放入 deploy/docker/bin/arm64/ 重建 full 镜像，或直接使用内置 Local Bridge / External Host 模式。",
            }
        # In full image with binary installed, instruct Ring 1 (uid=1002) login command
        return {
            "schema": HARNESS_SCHEMA,
            "ok": True,
            "action": "auth_flow",
            "flow_id": flow_id,
            "engine": eng,
            "mode": mode,
            "provider": provider or ("openai" if eng == "codex" else "default"),
            "state": "ready_for_ring1_login",
            "vault_path": "/opt/gewu/harness-home (0700 uid=1002)",
            "instruction": (
                "凭证将独占写入 Ring 1 的 0700 gewu_harness_auth 隔离卷（对 Ring 0 与 Ring 3 物理不可见）。"
                f"在宿主机可执行 `docker exec -it -u 1002:1002 <container> {eng} auth login` 完成 OAuth 设备码授权。"
            ),
        }

    def _build_cli_prompt(
        self,
        sess: Dict[str, Any],
        prompt: str,
        *,
        active_file: str = "",
        permission_mode: str = "normal",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
        is_first: bool = True,
    ) -> Tuple[str, List[str]]:
        """Build unified Gewu WebOS context block for CLI harnesses (Antigravity / Codex / Pi / DeepSeek)."""
        saved = self.get_settings()["settings"]
        ctx_blocks: List[str] = []
        linked_files: List[str] = []
        if is_first:
            sys_p = str(saved.get("system_prompt") or "").strip()
            if sys_p:
                ctx_blocks.append(f"<user_instructions>\n{sys_p}\n</user_instructions>")
            prior_blk = self._build_prior_turns_context(sess) if hasattr(self, "_build_prior_turns_context") else ""
            if prior_blk:
                ctx_blocks.append(prior_blk)
        anchor_blk = self._build_fast_anchor_context(sess, eff_perm=permission_mode, mode="ring1_local", is_first=is_first)
        if anchor_blk:
            ctx_blocks.append(anchor_blk)
        if link_active_file and active_file:
            linked_files.append(active_file)
            cur_sha = self._file_sha16(active_file)
            if is_first or active_file != sess.get("last_cli_file") or cur_sha != sess.get("last_cli_file_sha"):
                excerpt = self._read_linked_excerpt(active_file, max_chars=3200)
                if excerpt:
                    ctx_blocks.append(f'<linked_content path="{active_file}">\n{excerpt}\n</linked_content>')
                else:
                    ctx_blocks.append(f'<linked_content path="{active_file}" />')
                sess["last_cli_file"] = active_file
                sess["last_cli_file_sha"] = cur_sha
            else:
                ctx_blocks.append(f'<linked_content path="{active_file}" />')
        sel_clean = str(selection_text or "").strip()
        if sel_clean:
            ctx_blocks.append(f'<editor_selection path="{active_file or "current"}">\n{sel_clean[:2500]}\n</editor_selection>')
        d_blk = self._format_domain_context_block(domain_context, sess=sess, is_first=is_first)
        if d_blk:
            ctx_blocks.append(d_blk)
        eff_text = (prompt + "\n\n" + "\n\n".join(ctx_blocks)) if ctx_blocks else prompt
        return eff_text, linked_files

    def _stream_cli_turn(
        self,
        sid: str,
        sess: Dict[str, Any],
        prompt: str,
        emit_chunk: Callable[[Dict[str, Any]], None],
        *,
        active_file: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Unified NDJSON streaming runner for Antigravity (agy), Codex, and DeepSeek Harness (dsh)."""
        with self._lock:
            if sid in self._active_turns:
                msg = "当前会话正在生成中，请等待完成或先点击停止。"
                done_obj = {"type": "done", "schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_BUSY", "action": "turn_done", "session_id": sid, "engine": str(sess.get("engine") or ""), "reply": msg, "message": msg}
                emit_chunk(done_obj)
                return done_obj
            self._active_turns.add(sid)
            self._interrupted_sids.discard(sid)
        try:
            return self._stream_cli_turn_inner(
                sid, sess, prompt, emit_chunk,
                active_file=active_file, model=model, thinking=thinking,
                permission_mode=permission_mode, link_active_file=link_active_file,
                selection_text=selection_text, domain_context=domain_context,
            )
        finally:
            with self._lock:
                self._active_turns.discard(sid)

    def _stream_cli_turn_inner(
        self,
        sid: str,
        sess: Dict[str, Any],
        prompt: str,
        emit_chunk: Callable[[Dict[str, Any]], None],
        *,
        active_file: str = "",
        model: str = "",
        thinking: str = "",
        permission_mode: str = "",
        link_active_file: bool = True,
        selection_text: str = "",
        domain_context: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        engine = str(sess.get("engine") or "").strip().lower()
        bin_p = self._find_cli_binary(engine)
        if not bin_p:
            msg = f"未检测到 {engine} CLI 可执行文件，请在「⚙️ 设置与引擎」中配置路径或安装后重试。"
            done_obj = {"type": "done", "schema": HARNESS_SCHEMA, "ok": False, "action": "turn_done", "session_id": sid, "engine": engine, "reply": msg, "message": msg}
            emit_chunk(done_obj)
            return done_obj

        saved = self.get_settings()["settings"]
        models_list, def_m = self._get_cli_engine_catalog(engine)
        saved_m_by_e = saved.get("selected_model_by_engine") if isinstance(saved.get("selected_model_by_engine"), Mapping) else {}
        eff_model = str(model or saved_m_by_e.get(engine) or def_m or (models_list[0]["raw_id"] if models_list else "")).strip()
        eff_think = str(thinking or (saved.get("thinking_by_model") or {}).get(f"{engine}:{eff_model}") or (saved.get("thinking_by_model") or {}).get(eff_model) or "").strip().lower()
        eff_perm = str(permission_mode or saved.get("permission_mode") or "normal").strip().lower()
        if eff_perm not in ("plan", "normal", "auto"):
            eff_perm = "normal"

        cur_dom = str(sess.get("domain") or "GewuResearch").strip()
        eff_sc = self._resolve_effective_scope(cur_dom, str(sess.get("scope") or sess.get("project") or "default").strip())
        sess["scope"] = eff_sc
        if eff_sc not in ("default", "0000-default"):
            sess["project"] = eff_sc

        self._ensure_session_actor(sess, engine, eff_model)
        has_remote_sid = bool(
            (engine == "antigravity" and sess.get("agy_conversation_id"))
            or (engine == "codex" and sess.get("codex_thread_id"))
            or (engine == "deepseek" and sess.get("dsh_session_id"))
            or (engine == "openclaw" and sess.get("openclaw_session_id"))
        )
        eff_text, linked_files = self._build_cli_prompt(
            sess,
            prompt,
            active_file=active_file,
            permission_mode=eff_perm,
            link_active_file=link_active_file,
            selection_text=selection_text,
            domain_context=domain_context,
            is_first=not has_remote_sid,
        )
        cwd = self._effective_workspace_dir("ring1_local") if hasattr(self, "_effective_workspace_dir") else str(self.ws_root or self.data_root)
        ext_data_dir = self._external_data_root_if_disjoint() if hasattr(self, "_external_data_root_if_disjoint") else ""
        before_snap = self._snapshot_writable_hashes(active_file, cur_dom, eff_sc)

        tmp_patch_path: Optional[Path] = None
        stdin_payload: Optional[str] = None
        cmd: List[str] = []
        if engine == "antigravity":
            mode_flag = "plan" if eff_perm == "plan" else ("auto" if eff_perm == "auto" else "accept-edits")
            cmd = [bin_p, "--output-format", "stream-json", "--mode", mode_flag]
            if ext_data_dir:
                cmd.extend(["--add-dir", ext_data_dir])
            agy_model = eff_model
            agy_effort = eff_think if (eff_think and eff_think != "default" and eff_think in ("none", "low", "medium", "high", "xhigh", "max")) else ""
            if agy_model and re.search(r"-(none|low|medium|high|xhigh|max)$", agy_model):
                if agy_effort:
                    cand_slug = re.sub(r"-(none|low|medium|high|xhigh|max)$", f"-{agy_effort}", agy_model)
                    known_ids = {str(m.get("raw_id") or "") for m in models_list}
                    if cand_slug in known_ids:
                        agy_model = cand_slug
                agy_effort = ""
            if agy_model and _SAFE_MODEL_RE.fullmatch(agy_model):
                cmd.extend(["--model", agy_model])
            if agy_effort:
                cmd.extend(["--effort", agy_effort])
            if sess.get("agy_conversation_id"):
                cmd.extend(["--conversation", str(sess["agy_conversation_id"])])
            if eff_perm == "auto":
                cmd.append("--dangerously-skip-permissions")
            else:
                if eff_perm == "plan":
                    agy_allow = [
                        r"command(regex:(?:\./|\.\\)?gewu(?:\.command|\.cmd)? (?:whoami|space (?:doctor|status|whoami)|[a-z0-9_-]+ (?:status|describe|search|query)(?: .*)?))",
                        "command(git status)",
                        "command(git diff)",
                        "command(git log)",
                    ]
                else:
                    agy_allow = [
                        "command(./gewu.command)",
                        "command(./gewu)",
                        "command(gewu)",
                        "command(bash ./gewu.command)",
                        "command(sh ./gewu.command)",
                        r"command(regex:(?:\./|\.\\)?gewu(?:\.command|\.cmd)?(?: .*)?)",
                        "command(python3)",
                        "command(python)",
                        r"command(regex:python3?(?: .*)?)",
                        "command(git)",
                        "command(node)",
                        "command(npm)",
                        "command(npx)",
                        "command(cd)",
                        "command(cat)",
                        "command(head)",
                        "command(tail)",
                        "command(wc)",
                        "command(echo)",
                        "command(mkdir)",
                        "command(cp)",
                        "command(rg)",
                        "command(sed)",
                        "command(awk)",
                        "command(sort)",
                        "command(uniq)",
                        "command(curl)",
                    ]
                agy_settings = {
                    "artifactReviewPolicy": "always-proceed",
                    "permissions": {"allow": agy_allow},
                }
                self.runtime_root.mkdir(parents=True, exist_ok=True)
                fd_agy, tname_agy = tempfile.mkstemp(prefix=".agy-settings-", suffix=".json", dir=str(self.runtime_root))
                with os.fdopen(fd_agy, "w", encoding="utf-8", newline="\n") as afp:
                    afp.write(json.dumps(agy_settings, ensure_ascii=False) + "\n")
                try:
                    os.chmod(tname_agy, 0o600)
                except OSError:
                    pass
                tmp_patch_path = Path(tname_agy)
                cmd.extend(["--settings", str(tmp_patch_path)])
            safe_agy_txt = (" " + eff_text) if eff_text.startswith("-") else eff_text
            cmd.extend(["-p", safe_agy_txt])
        elif engine == "codex":
            sandbox_mode = "read-only" if eff_perm == "plan" else ("danger-full-access" if eff_perm == "auto" else "workspace-write")
            stdin_payload = eff_text
            if sess.get("codex_thread_id"):
                cmd = [
                    bin_p, "exec", "resume", "--json", "--skip-git-repo-check",
                    "-c", f'sandbox_mode="{sandbox_mode}"',
                    "-c", 'approval_policy="never"',
                ]
                if eff_model and _SAFE_MODEL_RE.fullmatch(eff_model):
                    cmd.extend(["-m", eff_model])
                if eff_think and eff_think != "default":
                    cmd.extend(["--effort", eff_think])
                cmd.extend([str(sess["codex_thread_id"]), "-"])
            else:
                cmd = [
                    bin_p, "exec", "--json", "--skip-git-repo-check",
                    "-C", cwd, "--sandbox", sandbox_mode,
                    "-c", 'approval_policy="never"',
                ]
                if ext_data_dir:
                    cmd.extend(["--add-dir", ext_data_dir])
                if eff_model and _SAFE_MODEL_RE.fullmatch(eff_model):
                    cmd.extend(["-m", eff_model])
                if eff_think and eff_think != "default":
                    cmd.extend(["--effort", eff_think])
                cmd.append("-")
        elif engine == "deepseek":
            dsh_info = self._inspect_deepseek_harness(bin_p)
            dsh_route = str(dsh_info.get("effective_route") or "deepseek-account")
            dsh_def_m = str(dsh_info.get("default_model") or f"{dsh_route}/deepseek-flash")
            cand_m = (eff_model or dsh_def_m or "deepseek-flash").strip()
            target_prov = dsh_route
            target_mid = cand_m
            if "/" in cand_m:
                p_part, m_part = cand_m.split("/", 1)
                if _SAFE_DSH_PROVIDER_RE.fullmatch(p_part.strip()) and _SAFE_MODEL_RE.fullmatch(m_part.strip()):
                    target_prov = p_part.strip()
                    target_mid = m_part.strip()
            else:
                hit_cat = next(
                    (m for m in models_list if m.get("model_id") == cand_m and m.get("provider_id") == dsh_route),
                    next((m for m in models_list if m.get("model_id") == cand_m), None),
                )
                if hit_cat is not None:
                    target_prov = str(hit_cat.get("provider_id") or dsh_route)
                    target_mid = str(hit_cat.get("model_id") or cand_m)
            if not _SAFE_DSH_PROVIDER_RE.fullmatch(target_prov):
                target_prov = "deepseek-account"
            if not _SAFE_MODEL_RE.fullmatch(target_mid):
                target_mid = "deepseek-flash"
            eff_model = f"{target_prov}/{target_mid}"

            hit_entry = next(
                (m for m in models_list if m.get("raw_id") == eff_model),
                next((m for m in models_list if m.get("model_id") == target_mid), None),
            )
            if hit_entry is not None and isinstance(hit_entry.get("variants"), list):
                allowed_efforts = [str(v).lower() for v in hit_entry["variants"]]
            else:
                allowed_efforts = ["low", "high"] if target_mid.startswith("deepseek-") else ["low", "medium", "high"]
            dsh_effort = ""
            if eff_think and eff_think != "default" and allowed_efforts:
                if eff_think in allowed_efforts:
                    dsh_effort = eff_think
                elif eff_think in ("medium", "xhigh", "max") and "high" in allowed_efforts:
                    dsh_effort = "high"

            # Always enable credentials & authorization in `--profile headless` so `.credentials.yaml` keys work
            patch_lines: List[str] = [
                "- id: authorization",
                "  disabled: false",
                "- id: credentials",
                "  disabled: false",
            ]
            if target_prov == "deepseek-account":
                patch_lines.extend([
                    "- id: deepseek-account",
                    "  disabled: false",
                ])
            hp_provs = dsh_info.get("headless_patch_providers") if isinstance(dsh_info.get("headless_patch_providers"), Mapping) else {}
            if target_prov in hp_provs:
                p_block = dict(hp_provs[target_prov] or {})
                p_block.setdefault("enabled", True)
                patch_lines.extend(_dump_dsh_yaml_lines([{
                    "id": "llm-pi-ai",
                    "disabled": False,
                    "config": {"providers": {target_prov: p_block}},
                }]))
            adm_cfg_out: Dict[str, Any] = {"provider": target_prov, "model": target_mid}
            if dsh_effort:
                adm_cfg_out["reasoningEffort"] = dsh_effort
            patch_lines.extend(_dump_dsh_yaml_lines([{"id": "agent-default-model", "config": adm_cfg_out}]))

            self.runtime_root.mkdir(parents=True, exist_ok=True)
            fd, tname = tempfile.mkstemp(prefix=".dsh-patch-", suffix=".yml", dir=str(self.runtime_root))
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as tfp:
                tfp.write("\n".join(patch_lines) + "\n")
            try:
                os.chmod(tname, 0o600)
            except OSError:
                pass
            tmp_patch_path = Path(tname)
            perm_flag = "read-only" if eff_perm == "plan" else "workspace-write"
            cmd = [
                bin_p, "--profile", "headless", "--patch", str(tmp_patch_path),
                "--json", "--permission-mode", perm_flag, "--approval-policy", "never",
            ]
            if ext_data_dir and eff_perm != "plan":
                cmd.extend(["--add-dir", ext_data_dir])
            if sess.get("dsh_session_id"):
                cmd.extend(["--session-id", str(sess["dsh_session_id"])])
            dsh_eff = eff_text
            if os.name == "nt" and len(dsh_eff) > 26000:
                dsh_eff = dsh_eff[:26000] + "\n...(内容过长已截断以适配 Windows 命令行上限)"
            safe_dsh_txt = (" " + dsh_eff) if dsh_eff.startswith("-") else dsh_eff
            cmd.append(safe_dsh_txt)
        elif engine == "openclaw":
            oc_agent_id = self._ensure_openclaw_workspace_agent(bin_p, cwd)
            oc_claw_sid = str(sess.get("openclaw_session_id") or "").strip()
            if not oc_claw_sid:
                oc_claw_sid = f"{secrets.token_hex(4)}-{secrets.token_hex(2)}-4{secrets.token_hex(2)[1:]}-a{secrets.token_hex(2)[1:]}-{secrets.token_hex(6)}"
            sess["openclaw_agent_id"] = oc_agent_id
            sess["openclaw_session_id"] = oc_claw_sid
            oc_status = self._probe_openclaw_status(bin_p)
            cmd = [
                bin_p, "agent", "--agent", oc_agent_id,
                "--session-id", oc_claw_sid,
                "--json", "--message-file", "-",
            ]
            if not oc_status.get("gateway_online"):
                cmd.append("--local")
            if eff_model and _SAFE_MODEL_RE.fullmatch(eff_model):
                cmd.extend(["--model", eff_model])
            if eff_think and eff_think != "default" and eff_think in ("off", "minimal", "low", "medium", "high", "xhigh", "adaptive", "max", "ultra"):
                cmd.extend(["--thinking", eff_think])
            stdin_payload = eff_text

        turn_id = f"trn-{secrets.token_hex(6)}"
        ts_start = _utc_now()
        t_turn_start = time.monotonic()

        emit_chunk({
            "type": "meta",
            "session_id": sid,
            "turn_id": turn_id,
            "engine": engine,
            "scope": eff_sc,
            "model": eff_model or engine,
            "thinking": eff_think or "default",
            "permission_mode": eff_perm,
        })

        reasoning_parts: List[str] = []
        text_parts: List[str] = []
        tools_by_id: Dict[str, Dict[str, Any]] = {}
        tools_order: List[str] = []
        tokens_norm: Dict[str, int] = {}
        live_model = eff_model
        turn_err = ""
        t_reason_start = 0.0
        t_reason_end = 0.0
        stderr_lines: List[str] = []
        wd_consec_errs = 0
        wd_kill_hit: Optional[Dict[str, str]] = None
        wd_warnings: List[Dict[str, str]] = []
        wd_seen_eval: set = set()
        wd_escalation: Optional[Dict[str, Any]] = None

        def _record_tool(tc: Dict[str, Any]) -> None:
            nonlocal wd_consec_errs, wd_kill_hit, wd_escalation
            tid = str(tc.get("id") or f"t-{len(tools_order) + 1}")
            tc["id"] = tid
            if tid not in tools_by_id:
                tools_order.append(tid)
            tools_by_id[tid] = tc
            emit_chunk({"type": "tool_call", "tool": tc})
            st_l = str(tc.get("status") or "").lower()
            is_err_tc = (tc.get("ok") is False) or (st_l in ("error", "failed", "denied")) or (tc.get("exit_code") not in (None, 0))
            eval_key = f"{tid}:{st_l}:{str(tc.get('command') or '')[:80]}"
            if eval_key in wd_seen_eval:
                return
            wd_seen_eval.add(eval_key)
            if is_err_tc:
                wd_consec_errs += 1
            elif st_l in ("completed", "done", "succeeded", "ok") or tc.get("ok") is True:
                wd_consec_errs = 0
            hit = evaluate_watchdog_tool(tc, permission_mode=eff_perm, consecutive_errors=wd_consec_errs)
            if hit is None:
                return
            if hit["action"] == "kill" and wd_kill_hit is None:
                wd_kill_hit = dict(hit)
                wd_escalation = {
                    "type": "watchdog_halt",
                    "severity": hit["severity"],
                    "code": hit["code"],
                    "title": hit["title"],
                    "detail": hit["detail"],
                    "turn_id": turn_id,
                    "session_id": sid,
                }
                emit_chunk({"type": "escalation_card", "data": wd_escalation})
                self._emit(sid, "turn.escalation_card", wd_escalation)
                if proc is not None:
                    _terminate_proc_tree(proc, wait_sec=0.8)
            elif hit["action"] == "warn" and len(wd_warnings) < 8:
                wd_warnings.append(dict(hit))
                emit_chunk({"type": "tool_activity", "tool": f"Watchdog[{hit['code']}]: {hit['title']}", "status": "warn", "ok": False})

        proc: Optional[subprocess.Popen] = None
        codex_emitted_len: Dict[str, int] = {}
        codex_msg_count = 0
        openclaw_raw_lines: List[str] = []
        openclaw_raw_chars = 0
        _MAX_OPENCLAW_RAW_CHARS = 16 * 1024 * 1024
        was_interrupted = False
        try:
            cli_env = self._build_cli_env(sess, engine=engine, turn_id=turn_id)
            if os.name == "nt" and cmd:
                unwrapped, shim_env = _unwrap_windows_cmd_shim(cmd[0], cli_env)
                if unwrapped:
                    cmd = [*unwrapped, *cmd[1:]]
                if shim_env:
                    cli_env.update(shim_env)
            popen_kw: Dict[str, Any] = {
                "cwd": cwd,
                "env": cli_env,
                "stdin": subprocess.PIPE if stdin_payload is not None else subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": False,
                "start_new_session": (os.name == "posix"),
            }
            if os.name == "nt":
                popen_kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            proc = subprocess.Popen(cmd, **popen_kw)
            with self._lock:
                self._active_procs[sid] = proc

            err_t: Optional[threading.Thread] = None
            out_t: Optional[threading.Thread] = None
            stop_read = threading.Event()

            def _drain_stderr() -> None:
                if proc is None or proc.stderr is None:
                    return
                try:
                    for raw_b in proc.stderr:
                        if stop_read.is_set():
                            break
                        if len(stderr_lines) < 40:
                            stderr_lines.append(_decode_cli_bytes(raw_b).rstrip("\r\n"))
                except (OSError, ValueError):
                    pass

            err_t = threading.Thread(target=_drain_stderr, daemon=True)
            err_t.start()

            out_q: "queue.Queue[Optional[str]]" = queue.Queue(maxsize=2048)

            def _put_q(item: Optional[str]) -> bool:
                while not stop_read.is_set():
                    try:
                        out_q.put(item, timeout=0.5)
                        return True
                    except queue.Full:
                        continue
                return False

            def _read_stdout() -> None:
                if proc is None or proc.stdout is None:
                    _put_q(None)
                    return
                try:
                    for raw_b in proc.stdout:
                        if not _put_q(_decode_cli_bytes(raw_b)):
                            break
                except (OSError, ValueError):
                    pass
                finally:
                    _put_q(None)

            out_t = threading.Thread(target=_read_stdout, daemon=True)
            out_t.start()

            # Write stdin asynchronously AFTER starting stdout/stderr readers to avoid >64KB bidirectional pipe deadlock
            if stdin_payload is not None and proc.stdin is not None:
                def _feed_stdin() -> None:
                    try:
                        if proc is not None and proc.stdin is not None:
                            proc.stdin.write(stdin_payload.encode("utf-8"))
                            proc.stdin.flush()
                            proc.stdin.close()
                    except (OSError, ValueError):
                        pass
                threading.Thread(target=_feed_stdin, daemon=True).start()

            cli_deadline = time.monotonic() + 600.0
            while True:
                rem = cli_deadline - time.monotonic()
                if rem <= 0:
                    turn_err = f"{engine} 执行超时（>600s），已自动终止"
                    _terminate_proc_tree(proc, wait_sec=1.5)
                    break
                try:
                    raw_ln = out_q.get(timeout=min(15.0, rem))
                except queue.Empty:
                    emit_chunk({"type": "ping"})
                    continue
                if raw_ln is None:
                    break
                if wd_kill_hit is not None:
                    turn_err = f"[{wd_kill_hit['code']}] {wd_kill_hit['title']}：{wd_kill_hit['detail']}"
                    _terminate_proc_tree(proc, wait_sec=1.0)
                    break
                if engine == "openclaw":
                    if openclaw_raw_chars < _MAX_OPENCLAW_RAW_CHARS:
                        openclaw_raw_lines.append(raw_ln)
                        openclaw_raw_chars += len(raw_ln)
                    continue
                ln = raw_ln.strip()
                if not ln:
                    continue
                if not ln.startswith("{"):
                    continue
                try:
                    ev = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, Mapping):
                    continue

                if engine == "antigravity":
                    et = str(ev.get("event") or "")
                    if et == "init":
                        cid = str(ev.get("conversation_id") or "").strip()
                        if cid:
                            sess["agy_conversation_id"] = cid
                        init_obj = ev.get("init") if isinstance(ev.get("init"), Mapping) else {}
                        if init_obj.get("model"):
                            live_model = str(init_obj["model"])
                            emit_chunk({"type": "meta", "model": live_model, "thinking": eff_think or "default", "permission_mode": eff_perm})
                    elif et == "step_update":
                        su = ev.get("step_update") if isinstance(ev.get("step_update"), Mapping) else {}
                        cid = str(su.get("conversation_id") or "").strip()
                        if cid:
                            sess["agy_conversation_id"] = cid
                        stype = str(su.get("step_type") or "").lower()
                        sstate = str(su.get("state") or "").lower()
                        sidx = str(su.get("step_index") or "")
                        tdlt = str(su.get("text_delta") or "")
                        rdlt = str(su.get("thinking_delta") or su.get("thought_delta") or su.get("reasoning_delta") or "")
                        if rdlt:
                            if not t_reason_start:
                                t_reason_start = time.monotonic()
                            t_reason_end = time.monotonic()
                            reasoning_parts.append(rdlt)
                            emit_chunk({"type": "reasoning_delta", "delta": rdlt})
                        if stype in ("thinking", "thought", "reasoning") and tdlt:
                            if not t_reason_start:
                                t_reason_start = time.monotonic()
                            t_reason_end = time.monotonic()
                            reasoning_parts.append(tdlt)
                            emit_chunk({"type": "reasoning_delta", "delta": tdlt})
                        elif stype == "agent_response" and tdlt:
                            text_parts.append(tdlt)
                            emit_chunk({"type": "text_delta", "delta": tdlt})
                        elif stype not in ("user_input", "agent_response", "thinking", "thought", "reasoning", ""):
                            tname = str(su.get("tool_name") or stype)
                            st_norm = "completed" if sstate == "done" else ("error" if sstate in ("error", "failed") else "running")
                            su_in = su.get("input") if isinstance(su.get("input"), Mapping) else (su.get(stype) if isinstance(su.get(stype), Mapping) else {})
                            _record_tool(self._normalize_oc_tool_part({
                                "id": f"agy-{sidx}-{tname}",
                                "name": tname,
                                "state": {"status": st_norm, "input": su_in, "output": str(su.get("output") or tdlt or "")},
                            }))
                            if wd_kill_hit is not None:
                                break
                        u = su.get("usage")
                        if isinstance(u, Mapping):
                            tokens_norm = {
                                "input": int(u.get("input_tokens") or 0),
                                "output": int(u.get("output_tokens") or 0),
                                "reasoning": int(u.get("thinking_tokens") or 0),
                                "cache_read": int(u.get("cache_read_tokens") or 0),
                            }
                    elif et == "result":
                        res_o = ev.get("result") if isinstance(ev.get("result"), Mapping) else {}
                        if res_o.get("conversation_id"):
                            sess["agy_conversation_id"] = str(res_o["conversation_id"])
                        if str(res_o.get("status") or "").upper() not in ("", "SUCCESS", "OK"):
                            turn_err = str(res_o.get("error") or res_o.get("message") or f"Antigravity 执行状态：{res_o.get('status')}")
                        if not text_parts and res_o.get("response"):
                            resp_t = str(res_o["response"])
                            text_parts.append(resp_t)
                            emit_chunk({"type": "text_delta", "delta": resp_t})
                        u = res_o.get("usage")
                        if isinstance(u, Mapping):
                            tokens_norm = {
                                "input": int(u.get("input_tokens") or 0),
                                "output": int(u.get("output_tokens") or 0),
                                "reasoning": int(u.get("thinking_tokens") or 0),
                                "cache_read": int(u.get("cache_read_tokens") or 0),
                            }

                elif engine == "codex":
                    et = str(ev.get("type") or "")
                    if et == "thread.started":
                        tid = str(ev.get("thread_id") or "").strip()
                        if tid:
                            sess["codex_thread_id"] = tid
                    elif et in ("item.started", "item.updated", "item.completed"):
                        it = ev.get("item") if isinstance(ev.get("item"), Mapping) else {}
                        itype = str(it.get("type") or "").lower()
                        iid = str(it.get("id") or f"cx-{len(tools_order) + 1}")
                        st_n = "completed" if et == "item.completed" else "running"
                        if itype == "reasoning":
                            rtxt = str(it.get("text") or "")
                            if rtxt and et in ("item.updated", "item.completed"):
                                rkey = f"r:{iid}"
                                prev_n = codex_emitted_len.get(rkey, 0)
                                dlt_r = rtxt[prev_n:] if len(rtxt) > prev_n else ""
                                if dlt_r:
                                    codex_emitted_len[rkey] = len(rtxt)
                                    if not t_reason_start:
                                        t_reason_start = time.monotonic()
                                    t_reason_end = time.monotonic()
                                    reasoning_parts.append(dlt_r)
                                    emit_chunk({"type": "reasoning_delta", "delta": dlt_r})
                        elif itype == "agent_message":
                            atxt = str(it.get("text") or "")
                            if atxt and et in ("item.updated", "item.completed"):
                                akey = f"a:{iid}"
                                prev_n = codex_emitted_len.get(akey, 0)
                                if prev_n == 0 and codex_msg_count > 0:
                                    text_parts.append("\n\n")
                                    emit_chunk({"type": "text_delta", "delta": "\n\n"})
                                if prev_n == 0:
                                    codex_msg_count += 1
                                dlt_a = atxt[prev_n:] if len(atxt) > prev_n else ""
                                if dlt_a:
                                    codex_emitted_len[akey] = len(atxt)
                                    text_parts.append(dlt_a)
                                    emit_chunk({"type": "text_delta", "delta": dlt_a})
                        elif itype == "command_execution":
                            exit_c = it.get("exit_code") if isinstance(it.get("exit_code"), int) else None
                            st_c = "error" if (exit_c is not None and exit_c != 0) else st_n
                            _record_tool({
                                "id": iid, "kind": "shell", "tool_name": "shell", "status": st_c,
                                "command": str(it.get("command") or ""), "exit_code": exit_c,
                                "output": str(it.get("aggregated_output") or "")[:8000],
                            })
                        elif itype == "file_change":
                            chgs = it.get("changes") if isinstance(it.get("changes"), list) else []
                            paths = [str(c.get("path") or "") for c in chgs if isinstance(c, Mapping) and c.get("path")]
                            _record_tool({
                                "id": iid, "kind": "edit", "tool_name": "file_change", "status": st_n,
                                "path": paths[0] if paths else "", "output": "\n".join(paths),
                            })
                        elif itype in ("mcp_tool_call", "web_search"):
                            _record_tool({
                                "id": iid, "kind": "web" if itype == "web_search" else "other",
                                "tool_name": str(it.get("tool") or itype), "status": st_n,
                                "target": str(it.get("query") or ""),
                                "summary": str(it.get("server") or it.get("query") or ""),
                                "output": str(it.get("result") or "")[:2400],
                            })
                    elif et == "turn.completed":
                        u = ev.get("usage")
                        if isinstance(u, Mapping):
                            tokens_norm = {
                                "input": int(u.get("input_tokens") or 0),
                                "output": int(u.get("output_tokens") or 0),
                                "reasoning": int(u.get("reasoning_output_tokens") or 0),
                                "cache_read": int(u.get("cached_input_tokens") or 0),
                            }
                    elif et in ("turn.failed", "error"):
                        eo = ev.get("error")
                        turn_err = str((eo.get("message") if isinstance(eo, Mapping) else eo) or ev.get("message") or "Codex 执行失败")

                elif engine == "deepseek":
                    et = str(ev.get("type") or "")
                    if et == "session":
                        dsid = str(ev.get("sessionId") or "").strip()
                        if dsid:
                            sess["dsh_session_id"] = dsid
                    elif et == "thinking":
                        dlt = str(ev.get("text") or ev.get("delta") or "")
                        if dlt:
                            if not t_reason_start:
                                t_reason_start = time.monotonic()
                            t_reason_end = time.monotonic()
                            reasoning_parts.append(dlt)
                            emit_chunk({"type": "reasoning_delta", "delta": dlt})
                    elif et == "text":
                        dlt = str(ev.get("text") or ev.get("delta") or "")
                        if dlt:
                            text_parts.append(dlt)
                            emit_chunk({"type": "text_delta", "delta": dlt})
                    elif et in ("tool_call", "tool_start", "tool_result", "tool_end", "tool"):
                        tid = str(ev.get("callId") or ev.get("toolCallId") or ev.get("id") or f"dsh-t-{len(tools_order) + 1}")
                        tname = str(ev.get("name") or ev.get("toolName") or ev.get("tool") or "tool")
                        st_n = "error" if ev.get("isError") else ("completed" if et in ("tool_result", "tool_end") else "running")
                        inp = ev.get("input") if isinstance(ev.get("input"), Mapping) else (ev.get("args") if isinstance(ev.get("args"), Mapping) else {})
                        out_s = str(ev.get("output") or ev.get("result") or "")
                        _record_tool(self._normalize_oc_tool_part({"id": tid, "name": tname, "state": {"status": st_n, "input": inp, "output": out_s}}))
                    elif et == "status":
                        u = ev.get("usage")
                        if isinstance(u, Mapping):
                            tokens_norm = {
                                "input": int(u.get("inputTokens") or 0),
                                "output": int(u.get("outputTokens") or 0),
                                "reasoning": int(u.get("reasoningTokens") or 0),
                                "cache_read": int(u.get("cacheReadTokens") or 0),
                            }
                        rsn = ev.get("reason")
                        if isinstance(rsn, Mapping) and rsn.get("kind") == "error":
                            eo = rsn.get("error")
                            turn_err = str((eo.get("message") if isinstance(eo, Mapping) else eo) or "DeepSeek Harness 执行失败")
                    elif et == "final":
                        if ev.get("sessionId"):
                            sess["dsh_session_id"] = str(ev["sessionId"])
                        rsn = ev.get("reason")
                        if isinstance(rsn, Mapping) and rsn.get("kind") == "error":
                            eo = rsn.get("error")
                            turn_err = str((eo.get("message") if isinstance(eo, Mapping) else eo) or turn_err or "DeepSeek Harness 执行失败")
                        if not text_parts and ev.get("text"):
                            ft = str(ev["text"])
                            text_parts.append(ft)
                            emit_chunk({"type": "text_delta", "delta": ft})

            rc = proc.wait(timeout=15)
            err_t.join(timeout=2)
            if engine == "openclaw" and openclaw_raw_lines:
                oc_raw = "".join(openclaw_raw_lines)
                oc_obj = self._parse_openclaw_json_output(oc_raw)
                if isinstance(oc_obj, Mapping):
                    res_blk = oc_obj.get("result") if isinstance(oc_obj.get("result"), Mapping) else oc_obj
                    meta_blk = res_blk.get("meta") if isinstance(res_blk.get("meta"), Mapping) else (oc_obj.get("meta") if isinstance(oc_obj.get("meta"), Mapping) else {})
                    ag_meta = meta_blk.get("agentMeta") if isinstance(meta_blk.get("agentMeta"), Mapping) else {}
                    # Session ID
                    oc_sid_ret = str(ag_meta.get("sessionId") or res_blk.get("sessionId") or oc_obj.get("sessionId") or "").strip()
                    if oc_sid_ret:
                        sess["openclaw_session_id"] = oc_sid_ret
                    # Model / Provider
                    oc_prov = str(ag_meta.get("provider") or res_blk.get("provider") or oc_obj.get("provider") or "").strip()
                    oc_mod = str(ag_meta.get("model") or res_blk.get("model") or oc_obj.get("model") or "").strip()
                    if oc_mod:
                        live_model = f"{oc_prov}/{oc_mod}" if (oc_prov and "/" not in oc_mod) else oc_mod
                        emit_chunk({"type": "meta", "model": live_model, "thinking": eff_think or "default", "permission_mode": eff_perm})
                    # Payloads / Final text
                    payloads = res_blk.get("payloads") if isinstance(res_blk.get("payloads"), list) else (oc_obj.get("payloads") if isinstance(oc_obj.get("payloads"), list) else [])
                    pl_texts: List[str] = []
                    for pl in payloads:
                        if not isinstance(pl, Mapping):
                            continue
                        rt_pl = str(pl.get("reasoning") or pl.get("thinking") or "").strip()
                        if rt_pl:
                            reasoning_parts.append(rt_pl)
                            emit_chunk({"type": "reasoning_delta", "delta": rt_pl})
                        tt_pl = str(pl.get("text") or "").strip()
                        if tt_pl:
                            pl_texts.append(tt_pl)
                    reply_oc = "\n\n".join(pl_texts).strip() or str(res_blk.get("final") or oc_obj.get("final") or res_blk.get("reply") or "").strip()
                    if reply_oc:
                        text_parts.append(reply_oc)
                        emit_chunk({"type": "text_delta", "delta": reply_oc})
                    # Tool summary (when reported)
                    tsum = res_blk.get("toolSummary") if isinstance(res_blk.get("toolSummary"), Mapping) else (oc_obj.get("toolSummary") if isinstance(oc_obj.get("toolSummary"), Mapping) else {})
                    if isinstance(tsum.get("tools"), list):
                        for idx_t, tnm in enumerate(tsum["tools"][:16], 1):
                            tnm_s = str(tnm or "").strip()
                            if tnm_s:
                                _record_tool(self._normalize_oc_tool_part({"id": f"oc-t-{idx_t}", "name": tnm_s, "state": {"status": "completed", "input": {}, "output": ""}}))
                    # Usage tokens
                    u_oc = ag_meta.get("usage") if isinstance(ag_meta.get("usage"), Mapping) else (res_blk.get("usage") if isinstance(res_blk.get("usage"), Mapping) else oc_obj.get("usage"))
                    if isinstance(u_oc, Mapping):
                        tokens_norm = {
                            "input": int(u_oc.get("input") or u_oc.get("inputTokens") or 0),
                            "output": int(u_oc.get("output") or u_oc.get("outputTokens") or 0),
                            "reasoning": int(u_oc.get("reasoningTokens") or u_oc.get("reasoning") or 0),
                            "cache_read": int(u_oc.get("cacheRead") or u_oc.get("cache_read") or 0),
                        }
                    # Error status
                    st_oc = str(oc_obj.get("status") or res_blk.get("status") or "").lower()
                    if oc_obj.get("ok") is False or st_oc in ("error", "failed"):
                        eo = oc_obj.get("error") or res_blk.get("error")
                        turn_err = str((eo.get("message") if isinstance(eo, Mapping) else eo) or oc_obj.get("summary") or "OpenClaw 执行失败")
                elif rc == 0 and oc_raw.strip():
                    text_parts.append(oc_raw.strip())
                    emit_chunk({"type": "text_delta", "delta": oc_raw.strip()})
            with self._lock:
                was_interrupted = sid in self._interrupted_sids
                self._interrupted_sids.discard(sid)
            if rc != 0 and not turn_err and not was_interrupted:
                err_tail = "\n".join(stderr_lines[-6:]).strip()
                turn_err = err_tail or f"{engine} 进程异常退出（exit {rc}）"
            # Auto-clear stale remote session ID if the CLI reports session/thread not found
            if turn_err and re.search(r"not\s+found|no\s+such\s+(?:session|thread|conversation)|invalid\s+(?:session|thread|conversation)", turn_err, re.I):
                for rk in ("agy_conversation_id", "codex_thread_id", "dsh_session_id", "openclaw_session_id"):
                    sess.pop(rk, None)
        except Exception as exc:  # noqa: BLE001
            turn_err = f"{engine} 执行异常：{exc}"
        finally:
            try:
                stop_read.set()
            except NameError:
                pass
            with self._lock:
                if self._active_procs.get(sid) is proc:
                    self._active_procs.pop(sid, None)
                self._interrupted_sids.discard(sid)
            if proc is not None:
                _terminate_proc_tree(proc, wait_sec=1.5)
                for pipe in (proc.stdout, proc.stderr, proc.stdin):
                    if pipe is not None:
                        try:
                            pipe.close()
                        except OSError:
                            pass
            for _th in (locals().get("out_t"), locals().get("err_t")):
                if isinstance(_th, threading.Thread) and _th.is_alive():
                    _th.join(timeout=1.5)
            if tmp_patch_path is not None:
                try:
                    tmp_patch_path.unlink(missing_ok=True)
                except OSError:
                    pass

        final_txt = "".join(text_parts).strip()
        final_reasoning = "".join(reasoning_parts).strip()
        reasoning_ms = int((t_reason_end - t_reason_start) * 1000) if (t_reason_start and t_reason_end >= t_reason_start) else 0
        final_tools = [tools_by_id[tid] for tid in tools_order if tid in tools_by_id]

        after_snap = self._snapshot_writable_hashes(active_file, cur_dom, eff_sc)
        changed_files = sorted(rp for rp, h in after_snap.items() if before_snap.get(rp) != h)
        deleted_files = sorted(rp for rp in before_snap if rp not in after_snap)
        if active_file and active_file.lstrip("/") in after_snap:
            sess["last_cli_file_sha"] = self._file_sha16(active_file) or after_snap[active_file.lstrip("/")]
        for rp in changed_files:
            sha_c = self._file_sha16(rp)
            self.event_hub.publish("workbench.file_changed", {"rel_path": rp, "sha16": sha_c, "source": engine})
            emit_chunk({"type": "tool_activity", "tool": f"热同步编辑区: {rp.split('/')[-1]}", "status": "synced", "ok": True})
        for rp in deleted_files:
            self.event_hub.publish("workbench.file_deleted", {"rel_path": rp, "source": engine})

        if wd_kill_hit is not None and not turn_err:
            turn_err = f"[{wd_kill_hit['code']}] {wd_kill_hit['title']}：{wd_kill_hit['detail']}"
        wd_record: Optional[Dict[str, Any]] = None
        if wd_kill_hit is not None or wd_warnings:
            wd_record = {
                "triggered": wd_kill_hit is not None,
                "action": "kill" if wd_kill_hit is not None else "warn",
                **({"code": wd_kill_hit["code"], "severity": wd_kill_hit["severity"], "detail": wd_kill_hit["detail"]} if wd_kill_hit else {}),
                **({"warnings": wd_warnings} if wd_warnings else {}),
            }

        with self._lock:
            sess["updated_at"] = _utc_now()
            sess["last_oc_model"] = live_model or eff_model or engine
            if tokens_norm:
                sess["cli_usage_tokens"] = dict(tokens_norm)
            if final_txt or turn_err or was_interrupted or final_tools or changed_files or deleted_files:
                sess["turns"].append({
                    "ts": _utc_now(),
                    "turn_id": turn_id,
                    "user": prompt,
                    "assistant": final_txt or turn_err or ("（已由用户中断）" if was_interrupted else ""),
                    "reasoning": final_reasoning,
                    "reasoning_ms": reasoning_ms,
                    "tools": final_tools,
                    "changed_files": changed_files,
                    "deleted_files": deleted_files,
                    "tokens": tokens_norm,
                    "model": live_model or engine,
                    "linked_files": linked_files,
                    "interrupted": was_interrupted,
                    "error": turn_err,
                    "escalation": wd_escalation,
                    "watchdog": wd_record,
                })
        self._save_persisted_sessions()
        self._append_copilot_ledger(
            sess,
            turn_id=turn_id,
            ts_start=ts_start,
            duration_ms=int((time.monotonic() - t_turn_start) * 1000),
            engine=engine,
            model=live_model or eff_model or engine,
            thinking=eff_think or "default",
            permission_mode=eff_perm,
            active_file=active_file,
            linked_files=linked_files,
            user_prompt=prompt,
            assistant_reply=final_txt or turn_err or ("（已由用户中断）" if was_interrupted else ""),
            reasoning=final_reasoning,
            reasoning_ms=reasoning_ms,
            tools=final_tools,
            changed_files=changed_files,
            deleted_files=deleted_files,
            tokens=tokens_norm,
            ok=(not bool(turn_err)) and (not was_interrupted) and (wd_kill_hit is None),
            interrupted=was_interrupted,
            error=turn_err,
            escalation=wd_escalation,
            watchdog=wd_record,
        )
        usage = self.get_session_usage(sid)

        done_obj = {
            "type": "done",
            "schema": HARNESS_SCHEMA,
            "ok": (not bool(turn_err)) and (not was_interrupted) and (wd_kill_hit is None),
            "interrupted": was_interrupted,
            "watchdog_triggered": wd_kill_hit is not None,
            **({"watchdog": wd_record} if wd_record else {}),
            **({"escalation": wd_escalation} if wd_escalation else {}),
            "action": "turn_done",
            "session_id": sid,
            "turn_id": turn_id,
            "engine": engine,
            "model": live_model or eff_model or engine,
            "thinking": eff_think or "default",
            "permission_mode": eff_perm,
            "usage": usage,
            "tokens": tokens_norm,
            "tools": final_tools,
            "reasoning_ms": reasoning_ms,
            "changed_files": changed_files,
            "deleted_files": deleted_files,
            "reply": final_txt or turn_err or ("（已由用户中断）" if was_interrupted else "（无正文输出）"),
            "reasoning": final_reasoning,
            "message": turn_err,
        }
        emit_chunk(done_obj)
        return done_obj

    def resolve_engine_and_model(self, *, engine: str = "", model: str = "") -> Dict[str, Any]:
        """Resolve effective engine and model (explicit or saved/catalog default) for managed copilot calls."""
        saved = self.get_settings()["settings"]
        eng_req = str(engine or "").strip().lower()
        eng_info = self.list_engines()
        engines_by_id = {str(e.get("id") or ""): e for e in (eng_info.get("engines") or [])}
        if eng_req:
            if eng_req not in ("opencode", "antigravity", "codex", "deepseek", "openclaw", "local-gateway"):
                return {"ok": False, "error_code": "E_UNSUPPORTED_ENGINE", "message": f"不支持的引擎：{eng_req}"}
            eff_eng = eng_req
        else:
            eff_eng = str(eng_info.get("default_engine") or "local-gateway").strip().lower()

        req_m = str(model or "").strip()
        if req_m and not _SAFE_MODEL_RE.fullmatch(req_m):
            return {"ok": False, "error_code": "E_INVALID_MODEL", "message": f"非法模型名：{req_m[:80]}"}

        saved_by_e = saved.get("selected_model_by_engine") if isinstance(saved.get("selected_model_by_engine"), Mapping) else {}
        models_list: List[Dict[str, Any]] = []
        cat_default = ""
        if eff_eng in _CLI_HARNESS_ENGINES:
            models_list, cat_default = self._get_cli_engine_catalog(eff_eng)
        elif eff_eng == "opencode":
            cat = self.get_catalog()
            models_list = list(cat.get("models") or [])
            cat_default = str(cat.get("default_model") or "")

        if req_m:
            eff_model = req_m
            model_source = "explicit"
        else:
            saved_m = str(saved_by_e.get(eff_eng) or (saved.get("selected_model") if eff_eng == "opencode" else "") or "").strip()
            if saved_m:
                eff_model = saved_m
                model_source = "engine_setting"
            elif cat_default:
                eff_model = cat_default
                model_source = "engine_default"
            elif models_list:
                eff_model = str(models_list[0].get("raw_id") or "")
                model_source = "engine_default"
            else:
                eff_model = eff_eng
                model_source = "engine_default"

        return {
            "ok": True,
            "engine": eff_eng,
            "engine_online": bool((engines_by_id.get(eff_eng) or {}).get("online")),
            "engine_status": str((engines_by_id.get(eff_eng) or {}).get("status") or ""),
            "model": eff_model,
            "model_source": model_source,
            "default_model": cat_default or (str(models_list[0].get("raw_id") or "") if models_list else ""),
            "available_models": [
                {"id": str(m.get("raw_id") or ""), "name": str(m.get("name") or m.get("raw_id") or ""), "variants": list(m.get("variants") or [])}
                for m in models_list
            ],
        }

    def copilot_run(
        self,
        *,
        prompt: str,
        engine: str = "",
        model: str = "",
        thinking: str = "",
        domain: str = "GewuResearch",
        scope: str = "default",
        permission_mode: str = "normal",
        title: str = "",
        session_id: str = "",
        parent_session_id: str = "",
        spawn_source: str = "copilot-run",
        depth: int = 0,
        max_depth: int = 3,
        async_mode: bool = False,
        via: str = "local_harness",
    ) -> Dict[str, Any]:
        """Managed subagent / cross-engine Copilot turn entry with recursion guard, model resolution & live SSE."""
        text = str(prompt or "").strip()
        if not text:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_EMPTY_PROMPT", "message": "prompt 不能为空"}
        cur_depth = max(0, int(depth or 0))
        eff_max_depth = max(1, min(5, int(max_depth or 3)))
        sid_req = str(session_id or "").strip()
        parent_req = str(parent_session_id or "").strip()
        existing_sess: Optional[Dict[str, Any]] = None
        with self._lock:
            if sid_req:
                existing_sess = self._sessions.get(sid_req)
            if existing_sess is not None:
                cur_depth = max(cur_depth, int(existing_sess.get("copilot_depth") or 0))
                if not parent_req:
                    parent_req = str(existing_sess.get("parent_session_id") or "").strip()
            if parent_req and parent_req != sid_req:
                p_sess = self._sessions.get(parent_req)
                if p_sess is not None:
                    cur_depth = max(cur_depth, int(p_sess.get("copilot_depth") or 0) + 1)
                walk_id = parent_req
                seen_anc: set = {sid_req} if sid_req else set()
                hops = 0
                while walk_id and walk_id not in seen_anc and hops < 8:
                    seen_anc.add(walk_id)
                    anc_s = self._sessions.get(walk_id)
                    if not isinstance(anc_s, Mapping):
                        break
                    hops += 1
                    cur_depth = max(cur_depth, int(anc_s.get("copilot_depth") or 0) + hops)
                    walk_id = str(anc_s.get("parent_session_id") or "").strip()

        if sid_req and existing_sess is None:
            return {"schema": HARNESS_SCHEMA, "ok": False, "error_code": "E_SESSION_NOT_FOUND", "message": f"未找到会话 '{sid_req}'"}

        if cur_depth >= eff_max_depth:
            return {
                "schema": HARNESS_SCHEMA,
                "ok": False,
                "error_code": "E_COPILOT_MAX_DEPTH",
                "message": f"子代理递归深度已达上限（depth={cur_depth} >= max_depth={eff_max_depth}），已拦截防无限套娃",
                "depth": cur_depth,
                "max_depth": eff_max_depth,
            }

        eff_eng_req = str(engine or (existing_sess.get("engine") if existing_sess else "") or "").strip().lower()
        res_em = self.resolve_engine_and_model(engine=eff_eng_req, model=model)
        if not res_em.get("ok"):
            return {"schema": HARNESS_SCHEMA, **res_em}
        eff_eng = str(res_em["engine"])
        eff_model = str(res_em["model"])
        model_source = str(res_em["model_source"])
        if eff_eng in _LIVE_HARNESS_ENGINES and not res_em.get("engine_online"):
            return {
                "schema": HARNESS_SCHEMA,
                "ok": False,
                "error_code": "E_ENGINE_OFFLINE",
                "message": f"目标引擎 '{eff_eng}' 当前未就绪（status={res_em.get('engine_status') or 'offline'}）",
                "engine": eff_eng,
                "model": eff_model,
            }

        eff_perm = str(permission_mode or "normal").strip().lower()
        if eff_perm not in ("plan", "normal", "auto"):
            eff_perm = "normal"

        if existing_sess is not None:
            sid = sid_req
            dom = str(existing_sess.get("domain") or domain or "GewuResearch").strip()
            eff_sc = str(existing_sess.get("scope") or scope or "default").strip()
            with self._lock:
                existing_sess["requested_model"] = eff_model
        else:
            dom = str(domain or "GewuResearch").strip() or "GewuResearch"
            sc = str(scope or "default").strip() or "default"
            ttl = str(title or "").strip() or f"[{spawn_source}] {text[:24]}"
            s_res = self.create_session(
                engine=eff_eng,
                domain=dom,
                scope=sc,
                force_new=True,
                title=ttl,
                parent_session_id=parent_session_id,
                spawn_source=spawn_source,
                copilot_depth=cur_depth,
            )
            sess_obj = s_res.get("session") or {}
            sid = str(sess_obj.get("session_id") or "")
            eff_sc = str(sess_obj.get("scope") or sc)
            with self._lock:
                if sid in self._sessions:
                    self._sessions[sid]["requested_model"] = eff_model

        self.event_hub.publish("session.updated", {
            "session_id": sid,
            "engine": eff_eng,
            "model": eff_model,
            "domain": dom,
            "scope": eff_sc,
            "status": "running",
            "spawn_source": spawn_source,
            "parent_session_id": str(parent_session_id or ""),
        })

        def _exec_and_collect() -> Dict[str, Any]:
            done_box: Dict[str, Any] = {}

            def _emit(chunk: Dict[str, Any]) -> None:
                ct = str(chunk.get("type") or "")
                if ct == "text_delta":
                    self.event_hub.publish("harness.bg_text_delta", {"session_id": sid, "delta": str(chunk.get("delta") or "")})
                elif ct == "reasoning_delta":
                    self.event_hub.publish("harness.bg_reasoning_delta", {"session_id": sid, "delta": str(chunk.get("delta") or "")})
                elif ct == "done":
                    done_box.clear()
                    done_box.update(chunk)

            self.stream_turn(
                sid,
                text,
                _emit,
                model=eff_model,
                thinking=str(thinking or "").strip().lower(),
                permission_mode=eff_perm,
                link_active_file=False,
            )
            self.event_hub.publish("harness.bg_turn_done", {
                "session_id": sid,
                "engine": eff_eng,
                "model": str(done_box.get("model") or eff_model),
                "ok": bool(done_box.get("ok")),
                "domain": dom,
                "scope": eff_sc,
            })
            self.event_hub.publish("session.updated", {
                "session_id": sid,
                "engine": eff_eng,
                "model": str(done_box.get("model") or eff_model),
                "domain": dom,
                "scope": eff_sc,
                "status": "idle",
            })
            return {
                "schema": HARNESS_SCHEMA,
                "ok": bool(done_box.get("ok")),
                "action": "copilot_run",
                "via": via,
                "session_id": sid,
                "turn_id": str(done_box.get("turn_id") or ""),
                "parent_session_id": str(parent_session_id or ""),
                "spawn_source": str(spawn_source or "copilot-run"),
                "depth": cur_depth,
                "engine": eff_eng,
                "model": str(done_box.get("model") or eff_model),
                "requested_model": eff_model,
                "model_source": model_source,
                "thinking": str(done_box.get("thinking") or thinking or "default"),
                "permission_mode": eff_perm,
                "domain": dom,
                "scope": eff_sc,
                "reply": str(done_box.get("reply") or ""),
                "tools": list(done_box.get("tools") or []),
                "changed_files": list(done_box.get("changed_files") or []),
                "tokens": dict(done_box.get("tokens") or {}) if isinstance(done_box.get("tokens"), Mapping) else {},
                "watchdog_triggered": bool(done_box.get("watchdog_triggered")),
                "interrupted": bool(done_box.get("interrupted")),
                "message": str(done_box.get("message") or ""),
            }

        if async_mode:
            threading.Thread(target=_exec_and_collect, daemon=True, name=f"copilot-run-{sid[:10]}").start()
            return {
                "schema": HARNESS_SCHEMA,
                "ok": True,
                "action": "copilot_run_async",
                "async": True,
                "via": via,
                "session_id": sid,
                "parent_session_id": str(parent_session_id or ""),
                "spawn_source": str(spawn_source or "copilot-run"),
                "depth": cur_depth,
                "engine": eff_eng,
                "model": eff_model,
                "model_source": model_source,
                "permission_mode": eff_perm,
                "domain": dom,
                "scope": eff_sc,
            }

        return _exec_and_collect()

