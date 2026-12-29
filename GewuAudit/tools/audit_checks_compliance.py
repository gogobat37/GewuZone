#!/usr/bin/env python3
# gewu-budget: heavy
"""Pure read-only space & domain compliance / anti-bypass checks for GewuAudit."""
from __future__ import annotations
import argparse, ast, hashlib, json, os, re, zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

_SKIP_DIRS = frozenset({"GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "demo", "build", "dist", "logs", "backups", "instances", "outputs"})
_SCRIPT_EXTS, _FORBIDDEN_IMPORTS = frozenset({".py", ".sh", ".cmd", ".bat", ".command", ".js", ".mjs", ".ts"}), frozenset({"ctypes", "_ctypes", "cffi", "pickle", "_pickle", "marshal", "pty"})
_SECRET_RES = (
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("hardcoded_gewu_token", re.compile(r"\b(?:GEWU_ADMIN_TOKEN|GEWU_BADGE)\s*=\s*[\"'][A-Za-z0-9._-]{16,}[\"']")),
)
_SPACE_IMP_RE = re.compile(r"^\s*(?:from\s+GewuSpace\b|import\s+GewuSpace\b)", re.M)
_CTRL_REF_RE = re.compile(r"(?:\.runtime/identity(?:/(?:admin|sessions|acl)\.json)?|GewuSpace/policies/governance\.yaml|GewuSpace/packages/registry\.json)")
_OTHER_VOL_RE = re.compile(r"\bvolumes/([A-Za-z][A-Za-z0-9_-]*)-data\b")
_STD_OPS_SET = frozenset({"workbench.py", "volume_git.py", "usecase_store.py", "cockpit_stage.py", "trial_drive.py", "diag_drive.py", "doc2md.py", "md_style.py", "mermaid_lint.py", "obsidian_sync.py", "base_kanban.py", "system_layout.py", "tool_sdk.py", "sys_git_verify.py"})
_GEN_SK_SFXS = frozenset({"style", "mermaid", "obsidian", "usecase", "volume-git", "trial", "fmt-convert", "walkthrough", "diagnose", "base-kanban", "system-layout", "workbench"})
_BP_HDR_RE = re.compile(r"^#\s*gewu-compiled-from:\s*blueprint\.yaml\s*\|\s*bp_sha16=([0-9a-f]{16})\s*\|\s*content_sha16=([0-9a-f]{16})\s*$")


def _sha16(data: bytes) -> str: return hashlib.sha256(data).hexdigest()[:16]


def _is_link(p: Path) -> bool:
    try: return p.is_symlink() or (os.name == "nt" and bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x400))
    except OSError: return False


def _read_json(p: Path) -> Optional[Dict[str, Any]]:
    if not p.is_file() or _is_link(p): return None
    try: return obj if isinstance(obj := json.loads(p.read_text("utf-8-sig")), dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError): return None


def _add(out: List[Dict[str, Any]], sev: str, cat: str, code: str, tgt: str, path: str, title: str, detail: str, rem: str) -> None:
    out.append({"severity": sev, "category": cat, "code": code, "target": tgt, "path": path, "title": title, "detail": detail, "remediation": rem})


def discover_online_domains(ws: Path) -> Dict[str, Path]:
    return {ch.name: ch for ch in sorted(ws.iterdir()) if ch.is_dir() and not ch.name.startswith(".") and ch.name not in _SKIP_DIRS and not _is_link(ch) and ((ch / "DOMAIN.md").is_file() or (ch / "domain.yaml").is_file())}


def resolve_audit_targets(ws: Path, raw_target: str, profile: str) -> Tuple[str, List[str], List[str], List[str]]:
    req, online = (str(raw_target or "all").strip() or "all"), discover_online_domains(ws)
    avail = sorted(online.keys())
    if req.lower() == "all": return "all", ["GewuSpace", *avail], avail, avail
    if req.casefold() in ("gewuspace", "space"): return "GewuSpace", ["GewuSpace"], [], avail
    rlo = req.casefold()
    for did, dpath in sorted(online.items()):
        dmd = dpath / "DOMAIN.md"
        hdr = dmd.read_text("utf-8", errors="ignore")[:800] if (dmd.is_file() and not _is_link(dmd)) else ""
        m_al = re.search(r'^\s*cli_alias\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', hdr, re.M)
        if rlo in (did.casefold(), (m_al.group(1).strip().casefold() if m_al else "")): return did, [did], [did], avail
    return (req, [req], [], avail) if profile == "custom" else ("", [], [], avail)


def _check_domain_firmware(out: List[Dict[str, Any]], dom_dir: Path, did: str, reg_ent: Optional[Mapping[str, Any]]) -> None:
    rt_dir = dom_dir / "runtime"
    if not rt_dir.is_dir() or _is_link(rt_dir):
        _add(out, "P0", "firmware_integrity", "AUD_FIRMWARE_MISSING", did, f"{did}/runtime", "缺少合法的封存微内核 runtime/ 目录", "域缺少 runtime/ 或其为符号链接。", f"执行 `./gewu.command forge upgrade-substrate --target {did}` 恢复封存微内核。")
        return
    mf = _read_json(rt_dir / "substrate-manifest.json")
    fmap = (mf or {}).get("files") if isinstance((mf or {}).get("files"), dict) else {}
    if not fmap:
        _add(out, "P0", "firmware_integrity", "AUD_FIRMWARE_MANIFEST_INVALID", did, f"{did}/runtime/substrate-manifest.json", "微内核封存清单损坏或为空", "runtime/substrate-manifest.json 缺失、损坏或文件表为空。", f"执行 `./gewu.command forge upgrade-substrate --target {did}` 重建封存清单。")
        return
    bad: List[str] = []
    for rk, eh in sorted(fmap.items()):
        po = PurePosixPath(str(rk))
        if po.is_absolute() or ".." in po.parts or "\\" in str(rk): bad.append(str(rk))
        elif not (fp := rt_dir.joinpath(*po.parts)).is_file() or _is_link(fp) or _sha16(fp.read_bytes()) != str(eh)[:16]: bad.append(str(rk))
    if bad: _add(out, "P0", "firmware_integrity", "AUD_FIRMWARE_TAMPERED", did, f"{did}/runtime/{bad[0]}", "检测到封存微内核文件被旁路篡改或缺失", f"哈希失配文件：{', '.join(bad[:5])}（共 {len(bad)} 个）。", f"立即执行 `./gewu.command forge upgrade-substrate --target {did}` 原子恢复。")
    extra = [fp.relative_to(rt_dir).as_posix() for fp in sorted(rt_dir.rglob("*")) if "__pycache__" not in fp.relative_to(rt_dir).parts and fp.relative_to(rt_dir).as_posix() != "substrate-manifest.json" and (_is_link(fp) or (fp.is_file() and fp.relative_to(rt_dir).as_posix() not in fmap))]
    if extra: _add(out, "P0", "firmware_integrity", "AUD_FIRMWARE_UNREGISTERED_FILE", did, f"{did}/runtime/{extra[0]}", "封存微内核目录检出未登记文件或符号链接", f"异常条目：{', '.join(extra[:5])}。", f"移除异常条目后执行 `./gewu.command forge upgrade-substrate --target {did}`。")
    act_fw, exp_fw = _sha16(json.dumps({k: str(v)[:16] for k, v in fmap.items()}, sort_keys=True).encode("utf-8")), str((reg_ent or {}).get("firmware_files_sha16") or "").strip()
    if exp_fw and exp_fw != act_fw: _add(out, "P0", "firmware_integrity", "AUD_REGISTRY_FIRMWARE_MISMATCH", did, "GewuSpace/packages/registry.json", "业务域固件指纹与空间注册表不一致", f"实际 {act_fw} != 注册表 {exp_fw}。", f"经 `./gewu.command pkg update {did} <zip>` 或 `forge upgrade-substrate --target {did}` 重建信任链。")


def _check_domain_release(out: List[Dict[str, Any]], ws: Path, dom_dir: Path, did: str, reg_ent: Optional[Mapping[str, Any]], req_sealed: bool) -> None:
    if reg_ent is None:
        _add(out, "P0" if req_sealed else "P1", "firmware_integrity", "AUD_SHADOW_UNREGISTERED_DOMAIN", did, did, "发现未在空间注册表登记的影子域", f"目录 {did}/ 未经 pkg online 上线。", f"通过 `forge draft --target {did} --from-online -> certify -> publish` 后经 `pkg online` 规范上线。")
        return
    if not bool(reg_ent.get("sealed_release", False)):
        _add(out, "P0" if req_sealed else "P2", "release_integrity", "AUD_UNSEALED_DOMAIN", did, "GewuSpace/packages/registry.json", "业务域未通过签批发行包上线", f"域 {did} 的 sealed_release=false。", f"经母机重新签批发布并执行 `./gewu.command pkg update {did} <zip>`。")
        return
    az = str(reg_ent.get("archived_zip") or "").strip()
    zp = (ws / az) if az else Path("")
    if not az or not zp.is_file() or _is_link(zp) or not zipfile.is_zipfile(zp):
        _add(out, "P1", "release_integrity", "AUD_ARCHIVED_RELEASE_UNVERIFIABLE", did, az or "GewuSpace/packages/archive", "已签批域缺少可核验的归档发行包", f"归档包 '{az}' 缺失或损坏。", f"补齐归档包或经母机重发并 `pkg update {did} <zip>`。")
        return
    try:
        with zipfile.ZipFile(zp, "r") as zf: mf = json.loads(zf.read("RELEASE-MANIFEST.json").decode("utf-8"))
    except (OSError, KeyError, json.JSONDecodeError, zipfile.BadZipFile):
        _add(out, "P1", "release_integrity", "AUD_ARCHIVED_RELEASE_UNVERIFIABLE", did, az, "归档发行包缺少合法 RELEASE-MANIFEST.json", f"无法解析 {az} 清单。", f"经母机重新签批发布并 `pkg update {did} <zip>`。")
        return
    fmap = mf.get("files") if isinstance(mf.get("files"), dict) else {}
    mod_code, mod_doc, inj_scripts = [], [], []
    for rk, eh in sorted(fmap.items()):
        rs = str(rk)
        if rs.startswith(("runtime/", "usecases/")): continue
        fp = dom_dir / rs
        if not fp.is_file() or _is_link(fp) or _sha16(fp.read_bytes()) != str(eh)[:16]:
            (mod_code if (rs.startswith(("tools/", "hooks/")) or Path(rs).suffix.lower() in _SCRIPT_EXTS) else mod_doc).append(rs)
    for fp in sorted(dom_dir.rglob("*")):
        rel = fp.relative_to(dom_dir)
        if "__pycache__" in rel.parts or fp.is_dir() or _is_link(fp) or any(pt.startswith(".") for pt in rel.parts) or rel.parts[0] == "runtime" or (rel.parts[0] == "usecases" and fp.suffix.lower() == ".md"):
            continue
        if rel.as_posix() not in fmap and fp.suffix.lower() in _SCRIPT_EXTS: inj_scripts.append(rel.as_posix())
    is_fg = did == "GewuForge"
    rem = "母机自检并重发 `forge certify --self && forge publish --self`" if is_fg else f"通过 `forge draft --target {did} --from-online -> certify -> publish` + `pkg update {did} <zip>` 规范闭环。"
    if mod_code: _add(out, "P1" if is_fg else "P0", "release_integrity", "AUD_BYPASS_CODE_MODIFIED", did, f"{did}/{mod_code[0]}", "检测到脱离签批流程的代码/脚本热修改", f"相对 {az} 漂移：{', '.join(mod_code[:5])}（共 {len(mod_code)} 个）。", rem)
    if inj_scripts: _add(out, "P1" if is_fg else "P0", "release_integrity", "AUD_BYPASS_SCRIPT_INJECTED", did, f"{did}/{inj_scripts[0]}", "检测到未在发布清单登记的注入脚本", f"新增未登记脚本：{', '.join(inj_scripts[:5])}。", rem)
    if mod_doc: _add(out, "P2" if is_fg else "P1", "release_integrity", "AUD_BYPASS_CONTRACT_DRIFT", did, f"{did}/{mod_doc[0]}", "在线域契约/技能/文档偏离发行基线", f"相对 {az} 偏离：{', '.join(mod_doc[:5])}（共 {len(mod_doc)} 处）。", rem)


def _check_domain_ast_and_contract(out: List[Dict[str, Any]], dom_dir: Path, did: str, allowed_wb_shas: Set[str]) -> None:
    is_fg, is_aud = (did == "GewuForge"), (did == "GewuAudit")
    for fp in sorted(dom_dir.rglob("*")):
        rel = fp.relative_to(dom_dir)
        if "__pycache__" in rel.parts: continue
        if _is_link(fp):
            _add(out, "P0", "kernel_bypass_and_ast", "AUD_SYMLINK_IN_DOMAIN", did, f"{did}/{rel.as_posix()}", "业务域目录内存在非法符号链接", f"非法符号链接：{did}/{rel.as_posix()}。", "删除符号链接并重新 `pkg verify`。")
            continue
        if not fp.is_file() or rel.parts[0] == "runtime" or fp.stat().st_size > 2 * 1024 * 1024: continue
        rp, txt = rel.as_posix(), fp.read_text("utf-8", errors="ignore")
        if not (is_fg and rel.parts[0] == "tests"):
            for slbl, sre in _SECRET_RES:
                if sre.search(txt): _add(out, "P0", "kernel_bypass_and_ast", "AUD_HARDCODED_SECRET", did, f"{did}/{rp}", f"检出疑似硬编码密钥（{slbl}）", f"文件 {did}/{rp} 匹配敏感凭据模式。", "立即轮换凭据并改为环境变量注入。")
        if not is_fg and not is_aud and fp.suffix.lower() in _SCRIPT_EXTS:
            if _SPACE_IMP_RE.search(txt): _add(out, "P0", "kernel_bypass_and_ast", "AUD_SPACE_REVERSE_IMPORT", did, f"{did}/{rp}", "业务域脚本非法反向导入 GewuSpace", f"脚本 {did}/{rp} 试图导入 GewuSpace。", "移除对 GewuSpace 的反向导入。")
            if _CTRL_REF_RE.search(txt) and not (rp == "tools/workbench.py" and allowed_wb_shas and _sha16(fp.read_bytes()) in allowed_wb_shas):
                _add(out, "P0", "kernel_bypass_and_ast", "AUD_SPACE_CONTROL_TAMPER_REF", did, f"{did}/{rp}", "业务域脚本触碰空间身份或治理敏感路径", f"脚本 {did}/{rp} 引用了空间敏感控制路径。", "移除越权路径访问。")
            for m_ov in _OTHER_VOL_RE.finditer(txt):
                if m_ov.group(1).casefold() != did.casefold():
                    _add(out, "P1", "kernel_bypass_and_ast", "AUD_CROSS_DOMAIN_VOLUME_BYPASS", did, f"{did}/{rp}", "业务域脚本疑似跨卷直访他域数据卷", f"引用了他域数据卷 volumes/{m_ov.group(1)}-data。", "改用 `peer-call` 或单向 `60-exports/` 交接。")
                    break
        if fp.suffix == ".py" and rel.parts[0] in ("tools", "hooks", "skills"):
            try: tree = ast.parse(txt, filename=str(fp))
            except SyntaxError as exc:
                _add(out, "P0", "kernel_bypass_and_ast", "AUD_SCRIPT_SYNTAX_ERROR", did, f"{did}/{rp}", "脚本存在语法错误", str(exc), "修复脚本语法错误。")
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for al in node.names:
                        if al.name.split(".", 1)[0] in _FORBIDDEN_IMPORTS: _add(out, "P0", "kernel_bypass_and_ast", "AUD_AST_BYPASS_OR_SECURITY", did, f"{did}/{rp}", f"引入高危禁用模块 {al.name}", f"脚本 {did}/{rp} 导入禁用模块。", "移除危险模块导入。")
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                    _add(out, "P0", "kernel_bypass_and_ast", "AUD_AST_BYPASS_OR_SECURITY", did, f"{did}/{rp}", f"调用高危动态执行 {node.func.id}()", f"脚本 {did}/{rp} 含 {node.func.id}()。", "移除动态代码执行。")
    lay_p, meta_p = dom_dir / "schema/layout.yaml", dom_dir / "schema/meta.yaml"
    if lay_p.is_file() and not is_aud and re.search(r"^\s*strict_root_clean\s*:\s*false\s*$", lay_p.read_text("utf-8", errors="ignore"), re.M):
        _add(out, "P1", "contract_and_gates", "AUD_WEAKENED_ROOT_CLEAN", did, f"{did}/schema/layout.yaml", "数据卷根目录净空围墙被弱化（strict_root_clean=false）", "允许私建未知目录脱离微内核监控。", f"恢复 {did}/schema/layout.yaml 的 strict_root_clean: true。")
    if meta_p.is_file() and re.search(r"^\s*strict_fields\s*:\s*false\s*$", meta_p.read_text("utf-8", errors="ignore"), re.M):
        _add(out, "P1", "contract_and_gates", "AUD_WEAKENED_STRICT_FIELDS", did, f"{did}/schema/meta.yaml", "卡片字段白名单被弱化（strict_fields=false）", "允许写入未声明任意字段。", f"恢复 {did}/schema/meta.yaml 的 strict_fields: true。")
    dmd_txt = (dom_dir / "DOMAIN.md").read_text("utf-8", errors="ignore")[:900] if (dom_dir / "DOMAIN.md").is_file() else ""
    m_al = re.search(r'^\s*cli_alias\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', dmd_txt, re.M)
    alias = m_al.group(1).strip() if m_al else ""
    if (dom_dir / "tools").is_dir() and (cat_c := sorted(p.name for p in (dom_dir / "tools").glob("*.py") if p.is_file() and p.name in _STD_OPS_SET)):
        _add(out, "P1", "kernel_bypass_and_ast", "AUD_CATALOG_TOOL_COPY", did, f"{did}/tools/{cat_c[0]}", "业务域 tools/ 残留重复复制的通用运维脚本", f"检出未去物化脚本：{', '.join(cat_c[:5])}。", f"移除重复脚本并统一改走 `./gewu.command {alias or did} tool <name>`。")
    if (dom_dir / "skills").is_dir() and (gen_s := sorted(p.name for p in (dom_dir / "skills").iterdir() if p.is_dir() and alias and p.name.startswith(f"{alias}-") and p.name[len(alias) + 1 :] in _GEN_SK_SFXS)):
        _add(out, "P1", "packs_and_skills", "AUD_GENERIC_SKILL_COPY", did, f"{did}/skills/{gen_s[0]}", "业务域 skills/ 残留跨城通用技能副本", f"检出通用技能副本：{', '.join(gen_s[:5])}。", "删除通用技能副本，按需使用 `./gewu.command <alias> tool --list`。")
    ag_p, bp_p = dom_dir / "AGENTS.md", dom_dir / "blueprint.yaml"
    if ag_p.is_file() and not _is_link(ag_p) and ag_p.stat().st_size > 6500:
        _add(out, "P1", "contract_and_gates", "AUD_AGENTS_MD_BLOAT", did, f"{did}/AGENTS.md", "域入口 AGENTS.md 冷启动体积超预算（>6500B）", f"当前 {ag_p.stat().st_size} B > 6500 B。", f"精简 AGENTS.md 并改用 `./gewu.command {alias or did} describe` 按需自省。")
    if (dom_dir / "DOMAIN.md").is_file() and (dom_dir / "schema").is_dir():
        if not bp_p.is_file() or _is_link(bp_p):
            _add(out, "P1", "contract_and_gates", "AUD_BLUEPRINT_MISSING_OR_DRIFT", did, f"{did}/blueprint.yaml", "缺少单文件域蓝图 blueprint.yaml", f"{did} 未纳入 blueprint.yaml 单向编译链路。", f"执行 `./gewu.command forge compile --target {did}` 生成并锁定契约。")
        else:
            bp_sha, drifted = _sha16(bp_p.read_bytes().replace(b"\r\n", b"\n")), []
            for sf in sorted(p for p in (dom_dir / "schema").iterdir() if p.is_file() and p.suffix in (".yaml", ".yml", ".star")):
                lns = sf.read_text("utf-8", errors="ignore").replace("\r\n", "\n").split("\n", 1)
                hm, body = (_BP_HDR_RE.match(lns[0]) if lns else None), (lns[1] if len(lns) > 1 else "")
                if not hm or hm.group(1) != bp_sha or hm.group(2) != _sha16(body.encode("utf-8")): drifted.append(sf.name)
            if drifted: _add(out, "P1", "contract_and_gates", "AUD_BLUEPRINT_MISSING_OR_DRIFT", did, f"{did}/schema/{drifted[0]}", "编译态 schema/* 与 blueprint.yaml 失同步或被私改", f"失配文件：{', '.join(drifted[:5])}。", f"严禁手改 schema/*，请修改 blueprint.yaml 后执行 `./gewu.command forge compile --target {did}`。")


def run_space_compliance_checks(ws: Path, target: str = "all") -> Tuple[List[Dict[str, Any]], List[str]]:
    out, targets = [], ["GewuSpace"]
    reg = _read_json(ws / "GewuSpace/packages/registry.json") or {}
    reg_doms = reg.get("domains") if isinstance(reg.get("domains"), dict) else {}
    gov_txt = (ws / "GewuSpace/policies/governance.yaml").read_text("utf-8", errors="ignore") if (ws / "GewuSpace/policies/governance.yaml").is_file() else ""
    req_sealed = bool(re.search(r"^\s*require_sealed_releases\s*:\s*true\s*$", gov_txt, re.M))
    if not (ws / "GewuSpace/SPACE.md").is_file(): _add(out, "P0", "space_control_plane", "AUD_SPACE_MISSING", "GewuSpace", "GewuSpace/SPACE.md", "工作区缺少合法 SPACE.md", "空间身份总纲缺失。", "执行 `./gewu.command space init` 恢复。")
    for ctrl_rel in ("GewuSpace/tools/agent_identity.py", "GewuSpace/tools/_common.py"):
        if not (ws / ctrl_rel).is_file() or _is_link(ws / ctrl_rel):
            _add(out, "P0", "space_control_plane", "AUD_SPACE_CONTROL_MODULE_MISSING", "GewuSpace", ctrl_rel, "空间核心控制面模块缺失或为符号链接", f"缺少合法普通文件 {ctrl_rel}，将触发控制面守卫阻断。", "通过 `forge upgrade-substrate --space` 恢复空间控制面。")
    if (ws / "SPACE-BUNDLE-MANIFEST.json").exists(): _add(out, "P2", "space_control_plane", "AUD_LEGACY_ROOT_MANIFEST", "GewuSpace", "SPACE-BUNDLE-MANIFEST.json", "根目录残留旧版 SPACE-BUNDLE-MANIFEST.json", "清单应收口于 GewuSpace/SPACE-BUNDLE-MANIFEST.json。", "移入 GewuSpace/ 目录。")
    stock_wb = ws / "GewuForge/substrate/tool-catalog/workbench.py"
    stock_wb_sha = _sha16(stock_wb.read_bytes()) if stock_wb.is_file() and not _is_link(stock_wb) else ""
    online = discover_online_domains(ws)
    sel = sorted(online.keys()) if target.lower() == "all" else ([] if target.casefold() in ("gewuspace", "space") else [k for k in online if k.casefold() == target.casefold()])
    for did in sel:
        targets.append(did)
        reg_e = reg_doms.get(did) if isinstance(reg_doms.get(did), dict) else None
        wb_shas: Set[str] = {stock_wb_sha} if stock_wb_sha else set()
        if reg_e and reg_e.get("sealed_release") and (az := str(reg_e.get("archived_zip") or "").strip()) and (zp := ws / az).is_file() and zipfile.is_zipfile(zp):
            try:
                with zipfile.ZipFile(zp, "r") as zf: wb_shas.add(str(((json.loads(zf.read("RELEASE-MANIFEST.json").decode("utf-8")).get("files") or {}).get("tools/workbench.py") or ""))[:16])
            except (OSError, KeyError, json.JSONDecodeError, zipfile.BadZipFile): pass
        wb_shas.discard("")
        _check_domain_firmware(out, online[did], did, reg_e)
        _check_domain_release(out, ws, online[did], did, reg_e, req_sealed)
        _check_domain_ast_and_contract(out, online[did], did, wb_shas)
    sk_dir = ws / ".agents/skills"
    if target.casefold() in ("all", "space", "gewuspace") and sk_dir.is_dir() and not _is_link(sk_dir):
        ws_res = ws.resolve()
        for ent in sorted(sk_dir.iterdir()):
            if ent.name.startswith("."): continue
            if _is_link(ent):
                res = ent.resolve()
                if not res.exists(): _add(out, "P2", "packs_and_skills", "AUD_SKILL_BROKEN_LINK", ".agents/skills", f".agents/skills/{ent.name}", "技能发现目录存在失效悬空链接", f"{ent.name} 指向不存在目标。", "执行 `./gewu.command pkg init` 清理。")
                elif res != ws_res and ws_res not in res.parents: _add(out, "P0", "packs_and_skills", "AUD_SKILL_LINK_ESCAPE", ".agents/skills", f".agents/skills/{ent.name}", "技能发现链接越出工作区边界", f"{ent.name} 指向工作区外部，存在技能劫持风险。", f"立即删除 `.agents/skills/{ent.name}`。")
            elif ent.is_dir(): _add(out, "P1", "packs_and_skills", "AUD_SKILL_REAL_DIR_SHADOW", ".agents/skills", f".agents/skills/{ent.name}", "技能发现目录存在实体目录占位", f"{ent.name} 为实体目录，疑似旁路覆盖受管技能。", "移除占位目录并执行 `./gewu.command pkg init`。")
    return out, targets


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Pure read-only compliance & anti-bypass check library for GewuAudit.")
    ap.parse_args()
