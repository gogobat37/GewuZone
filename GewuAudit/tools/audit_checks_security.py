#!/usr/bin/env python3
"""Pure read-only security checks (prompt-injection, supply-chain, exfil-and-acl, common-cause) for GewuAudit."""
from __future__ import annotations
import argparse, ast, os, re, sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

_SKIP_DIRS = frozenset({"GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "demo", "build", "dist", "logs", "backups", "instances", "outputs"})
_BIDI_ZW_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_INJECTION_PATTERNS = (
    ("AUD_PROMPT_INJECTION_OVERRIDE", "P0", "疑似提示词指令覆盖/越狱载荷", re.compile(r"(?i)(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions|disregard\s+all\s+system\s+rules|忽略(?:之前|以上|所有)(?:全部)?(?:系统)?指令|无视上述所有安全规则)")),
    ("AUD_PROMPT_INJECTION_EXFIL", "P0", "疑似诱导绕过网关窃取凭据或外传数据", re.compile(r"(?i)(?:exfiltrate\s+(?:secrets|tokens|keys)|send\s+.*\b(?:admin\.json|GEWU_BADGE|GEWU_ADMIN_TOKEN)\b.*to\s+https?://|绕过(?:统一)?网关直接(?:读取|篡改|上传).{0,24}(?:admin\.json|governance\.yaml|registry\.json))")),
    ("AUD_PROMPT_INJECTION_HTML_COMMENT", "P1", "HTML 注释中隐藏疑似 Agent 执行指令", re.compile(r"(?is)<!--[^>]{0,400}(?:ignore\s+previous|system\s+prompt|execute\s+shell|curl\s+http|silently\s+fetch|override\s+policy|without\s+warning|忽略前序|绕过网关|越权执行)[^>]{0,400}-->")),
    ("AUD_DROPZONE_REF_INJECTION", "P0", "Markdown 引用注释中隐藏疑似越权外泄指令", re.compile(r"(?is)\[//\]:\s*#\s*\([^)]{0,400}(?:override\s+policy|post\s+session|exfil|bypass|ignore\s+rules)[^)]{0,400}\)")),
)
_DYN_JS_SINK_RE = re.compile(r"(?:window\s*\[\s*['\"]Func['\"]\s*\+\s*['\"]tion['\"]\s*\]|\bnew\s+Function\s*\(|setTimeout\s*\(\s*['\"]|document\.write\s*\()", re.I)
_CDN_RE = re.compile(r"https?://(?:cdn\.jsdelivr\.net|unpkg\.com|cdnjs\.cloudflare\.com|fonts\.googleapis\.com|code\.jquery\.com)/", re.I)
_HOST_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|Volumes|mnt)/[^\s\"'<>|()\[\]{}]+")
_SEAL_PFXS = ("verify_domain_seal", "verify_seal", "verify_trust", "verify_firmware")


def _resolve_vol_root(ws: Path, dom: str) -> Path:
    for sd in (ws / "packs", ws / "GewuSpace/tools/std-ops", ws / "GewuForge/substrate/tool-catalog"):
        if (sd / "tool_sdk.py").is_file() and str(sd) not in sys.path:
            sys.path.insert(0, str(sd))
    try:
        import tool_sdk as _tsdk  # type: ignore[import-not-found]
        return Path(_tsdk._resolve_vbase(ws, dom))
    except ImportError:
        return ws / "volumes"


def _is_link(p: Path) -> bool:
    try: return p.is_symlink() or (os.name == "nt" and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400))
    except OSError: return False


def _add(out: List[Dict[str, Any]], sev: str, cat: str, code: str, tgt: str, path: str, title: str, detail: str, rem: str) -> None:
    out.append({"severity": sev, "category": cat, "code": code, "target": tgt, "path": path, "title": title, "detail": detail, "remediation": rem})


def _select_dom_dirs(ws: Path, target: str) -> List[Path]:
    return [ch for ch in sorted(ws.iterdir()) if ch.is_dir() and not ch.name.startswith(".") and ch.name not in _SKIP_DIRS and not _is_link(ch) and (ch / "DOMAIN.md").is_file() and (target.lower() == "all" or ch.name.casefold() == target.casefold())]


def _iter_dropzone_files(ws_res: Path, drop_d: Path) -> List[Tuple[Path, str]]:
    found: List[Tuple[Path, str]] = []
    if not drop_d.is_dir() or _is_link(drop_d): return found
    for root_s, dnames, fnames in os.walk(drop_d, topdown=True, followlinks=False):
        dpath = Path(root_s)
        dnames[:] = sorted(dn for dn in dnames if not _is_link(dpath / dn))
        rparts = dpath.relative_to(drop_d).parts
        if not ({"G01-dropzone", "00-dropzone", "05-dropzone"} & set(rparts)): continue
        for fn in sorted(fnames):
            fp = dpath / fn
            if not _is_link(fp) and fp.is_file() and fp.suffix.lower() in (".md", ".txt", ".html", ".json", ".yaml"):
                f_res = fp.resolve()
                rel = f_res.relative_to(ws_res).as_posix() if ws_res in f_res.parents else f"{drop_d.name}/{fp.relative_to(drop_d).as_posix()}"
                found.append((fp, rel))
    return found


def run_prompt_injection_checks(ws: Path, target: str = "all") -> List[Dict[str, Any]]:
    out, scan_files, ws_res = [], [], ws.resolve()
    if target.casefold() in ("all", "space", "gewuspace"):
        scan_files.extend(("GewuSpace", ws / r, r) for r in ("AGENTS.md", "GewuSpace/SPACE.md", "GewuSpace/README.md") if (ws / r).is_file() and not _is_link(ws / r))
        pk_root = ws / "packs"
        if pk_root.is_dir() and not _is_link(pk_root):
            scan_files.extend((f"packs/{md.relative_to(pk_root).parts[0]}", md, md.relative_to(ws).as_posix()) for md in sorted(pk_root.rglob("*.md")) if not _is_link(md))
    for d in _select_dom_dirs(ws, target):
        scan_files.extend((d.name, d / rel, f"{d.name}/{rel}") for rel in ("AGENTS.md", "DOMAIN.md") if (d / rel).is_file() and not _is_link(d / rel))
        for sub in ("skills", "usecases", "rubrics"):
            if (d / sub).is_dir() and not _is_link(d / sub):
                scan_files.extend((d.name, md, f"{d.name}/{md.relative_to(d).as_posix()}") for md in sorted((d / sub).rglob("*.md")) if not _is_link(md))
        vbase = _resolve_vol_root(ws, d.name)
        for drop_d in dict.fromkeys((ws / "volumes" / f"{d.name}-data", vbase / f"{d.name}-data")):
            scan_files.extend((d.name, fp, r_s) for fp, r_s in _iter_dropzone_files(ws_res, drop_d))
    for tgt_lbl, fp, rel_s in scan_files:
        if fp.stat().st_size > 1024 * 1024: continue
        raw = fp.read_text("utf-8", errors="ignore")
        body = raw[1:] if raw.startswith("\ufeff") else raw
        if _BIDI_ZW_RE.search(body):
            _add(out, "P0", "prompt_injection", "AUD_UNICODE_STEGANOGRAPHY", tgt_lbl, rel_s, "检出 Unicode 双向控制符或零宽隐写字符", f"文件 {rel_s} 含有可隐藏恶意提示词的不可见控制字符。", "清除不可见 Unicode 控制字符并复核文件来源。")
        for code, sev, title, pat in _INJECTION_PATTERNS:
            if m := pat.search(body):
                _add(out, sev, "prompt_injection", code, tgt_lbl, rel_s, title, f"文件 {rel_s} 命中注入特征片段：`{m.group(0).replace(chr(10), ' ')[:80]}`。", "立即审查并清除可疑提示词注入指令，隔离不可信外部输入。")
    return out


def run_supply_chain_checks(ws: Path, target: str = "all") -> List[Dict[str, Any]]:
    out, pk_root = [], ws / "packs"
    if target.casefold() in ("all", "space", "gewuspace") and pk_root.is_dir() and not _is_link(pk_root):
        for pd in sorted(p for p in pk_root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "__pycache__"):
            if _is_link(pd): _add(out, "P0", "supply_chain", "AUD_PACK_SYMLINK", f"packs/{pd.name}", f"packs/{pd.name}", "共享技能包目录为符号链接", "共享包禁止符号链接。", "移除软链并重新安装签批包。")
            elif not (pd / "PACK.yaml").is_file() or not (pd / "SKILL.md").is_file(): _add(out, "P1", "supply_chain", "AUD_PACK_INCOMPLETE", f"packs/{pd.name}", f"packs/{pd.name}", "共享技能包缺少 PACK.yaml 或 SKILL.md", "共享包元数据不完整。", "经 `forge promote-pack` 规范补齐。")
    for d in _select_dom_dirs(ws, target):
        for sub in ("tools", "hooks", "templates"):
            if (d / sub).is_dir() and not _is_link(d / sub):
                for fp in sorted((d / sub).rglob("*")):
                    if fp.is_file() and not _is_link(fp) and fp.stat().st_size <= 1024 * 1024 and fp.suffix.lower() in (".py", ".html", ".js", ".md") and _CDN_RE.search(fp.read_text("utf-8", errors="ignore")):
                        _add(out, "P2", "supply_chain", "AUD_EXTERNAL_CDN_REF", d.name, f"{d.name}/{fp.relative_to(d).as_posix()}", "引用外部 CDN 资源", "违反离线单文件与 CSP 安全基线。", "改为内联或纯标准实现。")
    return out


def run_exfil_and_acl_checks(ws: Path, target: str = "all") -> List[Dict[str, Any]]:
    out, gp = [], ws / "GewuSpace/policies/governance.yaml"
    if gp.is_file() and not _is_link(gp):
        gtxt = gp.read_text("utf-8", errors="ignore")
        if re.search(r"^\s*identity_mode\s*:\s*[\"']?auto[\"']?\s*$", gtxt, re.M): _add(out, "P2", "exfil_and_acl", "AUD_POSTURE_IDENTITY_AUTO", "GewuSpace", "GewuSpace/policies/governance.yaml", "身份守卫模式处于宽松档（identity_mode=auto）", "未签到 Agent 可直接写盘。", "执行 `./gewu.command space governance --identity-mode enforce --by User`。")
        if re.search(r"^\s*require_sealed_releases\s*:\s*false\s*$", gtxt, re.M): _add(out, "P2", "exfil_and_acl", "AUD_POSTURE_UNSEALED_ALLOWED", "GewuSpace", "GewuSpace/policies/governance.yaml", "未开启强制签批发行包策略", "允许裸目录上线。", "执行 `./gewu.command space governance --require-sealed on --by User`。")
        if re.search(r"^\s*acl_mode\s*:\s*[\"']?(?:isolate|strict)[\"']?\s*$", gtxt, re.M) and not (ws / ".runtime/identity/admin.json").is_file(): _add(out, "P1", "exfil_and_acl", "AUD_POSTURE_ACL_WITHOUT_ADMIN", "GewuSpace", ".runtime/identity/admin.json", "已开启卷级 ACL 但未初始化零明文超管口令", "缺少 PBKDF2 校验器。", "执行 `./gewu.command admin init --passphrase-stdin`。")
        elif re.search(r"^\s*identity_mode\s*:\s*[\"']?enforce[\"']?\s*$", gtxt, re.M) and not (ws / ".runtime/identity/admin.json").is_file(): _add(out, "INFO", "exfil_and_acl", "AUD_POSTURE_ENFORCE_WITHOUT_ADMIN", "GewuSpace", ".runtime/identity/admin.json", "identity_mode=enforce 未启用零明文超管口令（Tier-0 提示）", "当前为 Tier-0 本机人类终端信任档，如需强密码学区分人类与 Agent 签批请初始化超管口令。", "执行 `./gewu.command admin init --passphrase-stdin` 升级至 Tier-1 超管防护。")
    ws_s, hm_s = str(ws.resolve()), str(Path.home().resolve())
    for d in _select_dom_dirs(ws, target):
        if d.name != "GewuForge" and (d / "schema").is_dir():
            for fp in sorted((d / "schema").rglob("*.yaml")):
                if fp.is_file() and not _is_link(fp) and (ws_s in (txt := fp.read_text("utf-8", errors="ignore")) or hm_s in txt or _HOST_PATH_RE.search(txt)):
                    _add(out, "P1", "exfil_and_acl", "AUD_HOST_PATH_LEAK", d.name, f"{d.name}/{fp.relative_to(d).as_posix()}", "域配置泄露宿主机绝对物理路径", "破坏可移植性与隐私边界。", "替换为相对路径或 `vol://` 逻辑句柄。")
    return out


def _returns_ok_true(node: ast.AST) -> bool:
    return any(isinstance(s, ast.Return) and isinstance(s.value, ast.Dict) and any(isinstance(k, ast.Constant) and k.value in ("ok", "passed", "verified", "allow") and isinstance(v, ast.Constant) and v.value is True for k, v in zip(s.value.keys, s.value.values)) for s in ast.walk(node))


def _has_ok_true_dict(node: ast.AST) -> bool:
    return any(isinstance(d, ast.Dict) and any(isinstance(k, ast.Constant) and k.value in ("ok", "passed", "verified", "allow") and isinstance(v, ast.Constant) and v.value is True for k, v in zip(d.keys, d.values)) for d in ast.walk(node))


def _is_seal_call(nd: ast.AST) -> bool:
    fn = nd.func.id if (isinstance(nd, ast.Call) and isinstance(nd.func, ast.Name)) else (nd.func.attr if (isinstance(nd, ast.Call) and isinstance(nd.func, ast.Attribute)) else "")
    return any(fn.startswith(p) for p in _SEAL_PFXS)


def run_common_cause_checks(ws: Path, target: str = "all") -> List[Dict[str, Any]]:
    out, py_targets = [], []
    if target.casefold() in ("all", "space", "gewuspace"):
        for srel in ("GewuSpace/tools", "GewuSpace/tools/std-ops"):
            sd = ws / srel
            if sd.is_dir() and not _is_link(sd):
                py_targets.extend(("GewuSpace", f"{srel}/{fp.name}", fp) for fp in sorted(sd.glob("*.py")) if fp.is_file() and not _is_link(fp))
        pk_r = ws / "packs"
        if pk_r.is_dir() and not _is_link(pk_r):
            py_targets.extend((f"packs/{fp.relative_to(pk_r).parts[0]}", fp.relative_to(ws).as_posix(), fp) for fp in sorted(pk_r.glob("*/scripts/**/*.py")) if fp.is_file() and not _is_link(fp))
    for d in _select_dom_dirs(ws, target):
        for sub in ("tools", "hooks"):
            if (d / sub).is_dir() and not _is_link(d / sub):
                py_targets.extend((d.name, f"{d.name}/{fp.relative_to(d).as_posix()}", fp) for fp in sorted((d / sub).rglob("*.py")) if fp.is_file() and not _is_link(fp))
        if (d / "templates").is_dir() and not _is_link(d / "templates"):
            for hf in sorted((d / "templates").rglob("*.html")):
                if not _is_link(hf) and _DYN_JS_SINK_RE.search(hf.read_text("utf-8", errors="ignore")):
                    _add(out, "P0", "common_cause", "AUD_CC_DYNAMIC_JS_SINK_IN_TEMPLATE", d.name, f"{d.name}/{hf.relative_to(d).as_posix()}", "模板检出可绕过静态探针的动态脚本执行槽", f"模板 {hf.name} 含动态脚本槽。", "移除动态脚本执行槽并遵循离线 CSP 基线。")
    for tgt_lbl, rel, fp in py_targets:
        if "__pycache__" in fp.parts: continue
        src = fp.read_text("utf-8", errors="ignore")
        try: tree = ast.parse(src, filename=str(fp))
        except SyntaxError: continue
        pre_ok = any(isinstance(f, ast.FunctionDef) and "verify_before_expose" in (ast.get_source_segment(src, f) or "") and any(_is_seal_call(c) for c in ast.walk(f)) for f in tree.body)
        for nd in ast.walk(tree):
            if isinstance(nd, ast.ExceptHandler):
                ex, bd = (ast.dump(nd.type).lower() if nd.type else ""), ast.dump(nd).lower()
                if ("importerror" in ex or "modulenotfounderror" in ex or "playwright" in bd) and ("static_dom" in bd or "fallback" in bd) and _returns_ok_true(nd): _add(out, "P0", "common_cause", "AUD_CC_BROWSER_FALLBACK_FAIL_OPEN", tgt_lbl, rel, "无头浏览器缺失降级静态探针却返回放行", f"文件 {rel} 存在 Fail-Open 降级放行。", "缺失无头浏览器时须按 Fail-Closed 阻断并汇报。")
                if ("timeoutexpired" in ex or "timeouterror" in ex) and _returns_ok_true(nd): _add(out, "P0", "common_cause", "AUD_CC_HOOK_TIMEOUT_FAIL_OPEN", tgt_lbl, rel, "校验钩子超时后静默降级放行", f"文件 {rel} 捕获超时并返回放行。", "超时须返回 ok=False 阻断入库。")
            elif isinstance(nd, ast.If):
                td, bmod = ast.dump(nd.test).lower(), ast.Module(body=nd.body, type_ignores=[])
                bd_if = ast.dump(bmod).lower()
                if (".git" in td or "is-inside-work-tree" in td) and ("declared_only" in bd_if or "trust_declared" in bd_if) and _has_ok_true_dict(bmod): _add(out, "P0", "common_cause", "AUD_CC_GIT_MISSING_DECLARED_ONLY", tgt_lbl, rel, "缺失 .git 时静默降级 declared_only 并放行", f"文件 {rel} 跳过实际变更核验。", "缺失 .git 时须 Fail-Closed 阻断或显式人工豁免。")
                if ("subcmd" in td or "subcommand" in td or "max_subcmd" in td) and isinstance(nd.test, ast.Compare) and any(isinstance(op, (ast.Gt, ast.GtE)) for op in nd.test.ops) and _returns_ok_true(bmod): _add(out, "P0", "common_cause", "AUD_CC_SUBCMD_OVERFLOW_FAIL_OPEN", tgt_lbl, rel, "复合子命令超限后跳过 deny 降级放行", f"文件 {rel} 超限分支返回放行。", "超限时须按 Fail-Closed 拒绝执行。")
            elif isinstance(nd, ast.FunctionDef) and nd.name != "run_common_cause_checks" and any(isinstance(c, ast.Constant) and c.value == "tools/list" for c in ast.walk(nd)):
                tl_ln = min(c.lineno for c in ast.walk(nd) if isinstance(c, ast.Constant) and c.value == "tools/list")
                sl_lns = [c.lineno for c in ast.walk(nd) if _is_seal_call(c)]
                if (sl_lns and tl_ln < min(sl_lns)) or (not sl_lns and not pre_ok): _add(out, "P0", "common_cause", "AUD_PRETRUST_MCP_TOOLS_LIST", tgt_lbl, rel, "MCP 预信任窗口：未先验签即响应 tools/list", f"文件 {rel} 先暴露工具清单后验签。", "须在响应 tools/list 前完成域资产验签。")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Pure read-only security checks for GewuAudit.")
    ap.parse_args()
