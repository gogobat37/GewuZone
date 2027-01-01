"""GewuForge workshop draft, trial & cleanroom certification module (split from engine.py)."""
from __future__ import annotations
from contextlib import nullcontext
from dataclasses import replace as dc_replace
from datetime import datetime, timezone
import hashlib, importlib.util, json, os, re, secrets, shutil, stat, subprocess, sys, tempfile, threading, time, types, zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from kernel.codec import sha256_16
from kernel.cli import KernelRuntime, _check_vbase_path, resolve_volume_and_scope, sanitize_paths, verify_kernel_admin_if_initialized
from kernel.gates import GateEngine
from kernel.graph import COLD_STATUSES, CausalGraph
from kernel.schema import load_and_lint_domain as _rt_load_and_lint_domain
from kernel.store import IDStore, KernelError, assert_within_fence, atomic_write_text, file_lock, is_link_or_junction, scope_write_lock, utc_now_iso, verify_substrate_manifest



def _bind_engine_core(ns: Dict[str, Any]) -> None:
    core_ns = sys.modules.get("_gewu_forge_engine_core_ns")
    if isinstance(core_ns, types.ModuleType):
        for k, v in core_ns.__dict__.items():
            if not k.startswith("__"):
                ns.setdefault(k, v)
        return
    if isinstance(core_ns, dict):
        for k, v in core_ns.items():
            if not k.startswith("__"):
                ns.setdefault(k, v)
        return
    ep = Path(__file__).resolve().with_name("engine.py")
    sp = importlib.util.spec_from_file_location("_gewu_forge_engine_core", str(ep))
    if sp and sp.loader:
        core = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(core)
        for k, v in core.__dict__.items():
            if not k.startswith("__"):
                ns.setdefault(k, v)


_bind_engine_core(globals())

def _cmd_draft_from_online(*, runtime: Any, opts: Dict[str, Any], stdin_text: str, target_domain: str) -> Dict[str, Any]:
    src_dom = runtime.workspace_root / target_domain
    if src_dom.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", f"在线业务域目录 '{target_domain}' 禁止为符号链接", halt=True)
    if not src_dom.is_dir() or (not (src_dom / "DOMAIN.md").is_file() and not (src_dom / "domain.yaml").is_file()):
        raise KernelError("E_ONLINE_DOMAIN_NOT_FOUND", f"工作区未找到在线业务域 '{target_domain}'，无法执行 --from-online 受管导入")
    _assert_no_symlinks_in_tree(src_dom, f"在线业务域 {target_domain}")
    target_cfg, lint_report = load_and_lint_domain(src_dom, require_full_cartridge=True)
    if not lint_report.ok:
        raise KernelError("E_DRAFT_LINT_FAILED", f"在线域 {target_domain} 契约静态体检未通过：" + "; ".join(lint_report.errors))
    _assert_target_binding(target_domain, target_cfg, explicit_alias=opts.get("alias"), context=f"在线域 {target_domain}")
    cli_alias = str(target_cfg.get("cli_alias") or _derive_alias(target_domain, opts.get("alias"))).strip().lower()
    if not _ALIAS_RE.fullmatch(cli_alias) or cli_alias.casefold() in _RESERVED_ALIASES:
        raise KernelError("E_FORBIDDEN_ALIAS", f"非法或保留命令别名 {cli_alias!r}")

    linter_mod = _tool_linter_module(runtime.domain_root)
    style_mod = _style_module(runtime.domain_root)
    substrate_dir = runtime.domain_root / "substrate"
    forge_scope = _forge_scope_for_target(target_domain, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    actor = str(opts.get("actor") or "ForgeArchitect")
    store, geng, scope_root = _open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
    _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
        scope_root, forge_scope, target_domain=target_domain, target_kind="domain",
        project_status="drafting", actor=actor, rehearsal=opts.get("rehearsal"),
    )
    with _workshop_lock(scope_root):
        _assert_scope_single_target(store, scope_root, target_domain)
        sb_id, final_sb_dir, sb_dir, is_overwrite = _reserve_sandbox_dir(
            scope_root, opts.get("sandbox"), overwrite=bool(opts.get("overwrite")), target_domain=target_domain
        )
        old_sb_swap: Optional[Path] = None
        swapped_overwrite = False
        try:
            pkg_dir = sb_dir / "domain_pkg"
            trial_dir = sb_dir / "trial_data"
            trial_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src_dom, pkg_dir, ignore=_ignore_cleanroom, symlinks=True)
            for strip_rel in ("runtime", "RELEASE-MANIFEST.json"):
                sp_strip = pkg_dir / strip_rel
                if sp_strip.is_dir() and not sp_strip.is_symlink():
                    shutil.rmtree(sp_strip, ignore_errors=True)
                elif sp_strip.exists() or sp_strip.is_symlink():
                    sp_strip.unlink()
            _assert_no_symlinks_in_tree(pkg_dir, f"沙盘 G03-sandbox/{sb_id}/domain_pkg")
            if opts.get("sync_catalog_tools"):
                cat_dir = substrate_dir / "tool-catalog"
                if (pkg_dir / "tools").is_dir():
                    for tp in sorted((pkg_dir / "tools").glob("*.py")):
                        if tp.name in linter_mod.STD_OPS_TOOLS:
                            tp.unlink()
                if (pkg_dir / "hooks").is_dir():
                    for hp in sorted((pkg_dir / "hooks").glob("*.py")):
                        csrc = cat_dir / hp.name
                        if csrc.is_file() and not csrc.is_symlink():
                            _write_stage_text(hp, csrc.read_text("utf-8"))
                if (pkg_dir / "skills").is_dir():
                    for sdir_c in sorted((pkg_dir / "skills").iterdir()):
                        if sdir_c.is_dir() and not sdir_c.is_symlink() and sdir_c.name.startswith(f"{cli_alias}-") and sdir_c.name[len(cli_alias) + 1 :] in linter_mod.GENERIC_SKILL_SUFFIXES:
                            shutil.rmtree(sdir_c, ignore_errors=True)
            tlint = linter_mod.lint_domain_tools_and_hooks(pkg_dir, run_help_probe=True)
            if not tlint["ok"]:
                raise KernelError("E_TOOL_LINT_FAILED", f"在线域 {target_domain} 盒外工具 AST 体检未通过：" + "; ".join(tlint["errors"]))
            inject_sealed_runtime(substrate_dir, pkg_dir, target_cfg)
            _write_stage_text(pkg_dir / "gewu", DOMAIN_LAUNCHER_STUB, mode=0o755)

            rendered_files = sorted(
                p.relative_to(pkg_dir).as_posix()
                for p in pkg_dir.rglob("*")
                if p.is_file() and not p.is_symlink() and not p.relative_to(pkg_dir).as_posix().startswith("runtime/")
            )
            sel_tools = sorted(p.name for p in (pkg_dir / "tools").glob("*.py") if p.is_file()) if (pkg_dir / "tools").is_dir() else []
            sel_hooks = sorted(p.name for p in (pkg_dir / "hooks").glob("*.py") if p.is_file()) if (pkg_dir / "hooks").is_dir() else []
            sb_readme = (
                f"# {target_domain} 沙盘草案说明（轮次 {sb_id} · 在线域受管导入）\n\n"
                f"> [!abstract] 由 `forge draft --target {target_domain} --from-online` 从工作区在线域受管净室导入，并注入最新封存微内核固件。\n\n"
                "## 1. 导入与静态体检摘要\n\n"
                f"- 目标域与别名：`{target_domain}`（`{cli_alias}`）\n"
                f"- 受控对象：{', '.join(f'`{k}`' for k in target_cfg['objects'].keys())}\n"
                f"- 门禁拓扑：{' -> '.join(f'`{g}`' for g in lint_report.gate_order)}\n"
                f"- 盒外工具与探针：`tools={len(sel_tools)}` 个，`hooks={len(sel_hooks)}` 个\n"
            )
            atomic_write_text(sb_dir / "README.md", _format_and_assert_markdown(style_mod, sb_readme, f"G03-sandbox/{sb_id}/README.md"))
            _write_sandbox_state(sb_dir, "ready", target_domain=target_domain)

            existing = store.scan_cards()
            active_ex = [c for c in sorted(existing.values(), key=lambda x: _card_num_key(x.id)) if c.status not in COLD_STATUSES and str(c.meta.get("target_domain") or "") == target_domain]
            used_ids: Set[str] = set(existing.keys())

            def _find_disc(cat_p: str) -> Optional[Any]:
                cs = [c for c in active_ex if c.object_type == "discussion" and (c.id.startswith(f"{cat_p}-") or str(c.meta.get("category") or "") == cat_p)]
                return cs[-1] if cs else None

            def _alloc_disc(cat_p: str, def_id: str) -> str:
                if def_id not in used_ids:
                    used_ids.add(def_id)
                    return def_id
                nid = store.allocate_next_id("discussion", used_ids, prefix_hint=cat_p)
                used_ids.add(nid)
                return nid

            ex_dom, ex_sch, ex_tol = _find_disc("domain"), _find_disc("schema"), _find_disc("tool")
            d_dom_id = ex_dom.id if ex_dom is not None else _alloc_disc("domain", "domain-0001")
            d_sch_id = ex_sch.id if ex_sch is not None else _alloc_disc("schema", "schema-0001")
            d_tol_id = ex_tol.id if ex_tol is not None else _alloc_disc("tool", "tool-0001")
            ex_mof = _pick_active_mof(existing, target_domain)
            mof_is_frozen = ex_mof is not None and (ex_mof.status == "frozen" or bool(ex_mof.meta.get("frozen_by_package")))
            if ex_mof is None or mof_is_frozen:
                mof_id = "mof-0001" if "mof-0001" not in used_ids else store.allocate_next_id("mof", used_ids, prefix_hint="mof")
                used_ids.add(mof_id)
            else:
                mof_id = ex_mof.id

            explicit_sop = str(opts.get("sop") or stdin_text or "").strip() or f"从工作区在线业务域 `{target_domain}` 受管导入演进契约与工具集，执行隔离沙盘重认证。"
            d_dom_body = _format_and_assert_markdown(style_mod, f"# {d_dom_id} · {target_domain} 领域定位与方法论边界\n\n> [!abstract] 记录 `{target_domain}`（别名 `{cli_alias}`）在线演进契约的受管重认证基线。\n\n## 1. 演进基线\n\n{explicit_sop}\n", f"G01-discussion/{d_dom_id}.md")
            d_sch_body = _format_and_assert_markdown(style_mod, f"# {d_sch_id} · {target_domain} 开放词典与门禁设计\n\n> [!abstract] 同步 `{target_domain}` 在线契约对象与门禁拓扑。\n\n## 1. 对象与门禁清单\n\n- 业务对象：{', '.join(f'`{k}`' for k in target_cfg['objects'].keys())}\n- 门禁顺序：{' -> '.join(f'`{g}`' for g in lint_report.gate_order)}\n", f"G01-discussion/{d_sch_id}.md")
            d_tol_body = _format_and_assert_markdown(style_mod, f"# {d_tol_id} · {target_domain} 盒外工具与探针选型\n\n> [!abstract] 同步 `{target_domain}` 在线工具与只读门禁探针清单。\n\n## 1. 选配清单\n\n- `tools/`：{', '.join(f'`{x}`' for x in sel_tools) if sel_tools else '无'}\n- `hooks/`：{', '.join(f'`{x}`' for x in sel_hooks) if sel_hooks else '无'}\n", f"G01-discussion/{d_tol_id}.md")

            tpl_fam = str((ex_mof.meta.get("template_family") if ex_mof is not None else "") or "general-stage-gate")
            prior_rel_links: List[str] = []
            if ex_mof is not None:
                for m_rl in re.finditer(r"^\s*-\s*定版发行[^\n]*\[\[G04-releases/[^\]\n]+\]\]\s*$", ex_mof.body, flags=re.M):
                    ln_rl = m_rl.group(0).strip()
                    if ln_rl not in prior_rel_links:
                        prior_rel_links.append(ln_rl)
            lineage_lines = (f"- 前代定版议案：[[{ex_mof.id}]]\n" + ("\n".join(prior_rel_links) + "\n" if prior_rel_links else "")) if (mof_is_frozen and ex_mof is not None) else ""
            gate_flow = " --> ".join(f'{gid}["{gid}"]' for gid in lint_report.gate_order)
            mof_raw = (
                f"# {mof_id} · {target_domain} 在线演进重认证议案\n\n"
                f"> [!abstract] 基于工作区在线域 `{target_domain}` 净室导入沙盘 `G03-sandbox/{sb_id}/` 的重认证特性议案。\n\n"
                f"## 1. 演进契约与布局基线\n\n目标域 `{target_domain}`（命令别名 `{cli_alias}`）采用声明式分区路径布局（`{target_cfg.get('schema_version', 'gewu.kernel/v3')}`），声明 `{len(target_cfg['objects'])}` 类受控对象。\n\n"
                f"## 2. 阶段门禁拓扑\n\n```mermaid\nflowchart LR\n    {gate_flow}\n```\n\n"
                "## 3. 关联讨论与沙盘双链\n\n"
                f"- 前置讨论：[[{d_dom_id}]]、[[{d_sch_id}]]、[[{d_tol_id}]]\n"
                + lineage_lines
                + f"- 关联沙盘：[[G03-sandbox/{sb_id}/README]]\n"
            )
            mof_fresh_body = _format_and_assert_markdown(style_mod, mof_raw, f"G02-mof/{mof_id}.md")

            batch_ops: List[Dict[str, Any]] = []
            for did_c, cat_c, ttl_c, fresh_b, ex_c in (
                (d_dom_id, "domain", f"{target_domain} 领域定位与方法论边界", d_dom_body, ex_dom),
                (d_sch_id, "schema", f"{target_domain} 开放词典与门禁设计", d_sch_body, ex_sch),
                (d_tol_id, "tool", f"{target_domain} 盒外工具与探针选型", d_tol_body, ex_tol),
            ):
                if ex_c is None:
                    batch_ops.append({"id": did_c, "type": "discussion", "set": {"title": ttl_c, "category": cat_c, "status": "converged", "target_domain": target_domain}, "body": fresh_b})
                elif ex_c.status != "converged" and not ex_c.meta.get("frozen_by_package"):
                    batch_ops.append({"id": did_c, "type": "discussion", "set": {"status": "converged"}})

            up_list = list(dict.fromkeys([*(ex_mof.meta.get("upstream_ids") or [] if (ex_mof and ex_mof.id == mof_id) else []), d_dom_id, d_sch_id, d_tol_id]))
            if ex_mof is not None and ex_mof.id == mof_id and not bool(opts.get("overwrite_content")):
                sb_link_tok = f"G03-sandbox/{sb_id}/README"
                preserved_b = ex_mof.body
                if sb_link_tok not in preserved_b:
                    preserved_b = preserved_b.rstrip() + f"\n- 演进沙盘 ({sb_id})：[[{sb_link_tok}]]\n"
                final_mof_b = _format_and_assert_markdown(style_mod, preserved_b, f"G02-mof/{mof_id}.md")
                mof_title = ex_mof.title
            else:
                final_mof_b = mof_fresh_body
                mof_title = f"{target_domain} 在线演进重认证议案"

            batch_ops.append({
                "id": mof_id,
                "type": "mof",
                "set": {
                    "title": mof_title,
                    "status": "linted",
                    "target_domain": target_domain,
                    "target_alias": cli_alias,
                    "template_family": tpl_fam,
                    "active_sandbox": sb_id,
                    "tools_selected": sel_tools,
                    "hooks_selected": sel_hooks,
                    "upstream_ids": up_list,
                },
                "body": final_mof_b,
            })
            if is_overwrite:
                old_sb_swap = final_sb_dir.parent / f".sb-old-{sb_id}-{secrets.token_hex(3)}"
                _rename_with_retry(final_sb_dir, old_sb_swap)
                _rename_with_retry(sb_dir, final_sb_dir)
                swapped_overwrite = True
            put_res = store.put_batch(batch_ops, actor=actor)
            forge_card_ids = list(dict.fromkeys([d_dom_id, d_sch_id, d_tol_id, *put_res["saved_ids"]]))
            _refresh_forge_index(style_mod, scope_root, target_domain, store)
            _sync_workshop_gate(geng, store, "G01", actor=actor, passed=True)
            _sync_workshop_gate(geng, store, "G02", actor=actor, passed=True)
            _sync_workshop_gate(geng, store, "G03", actor=actor, passed=False)
            if old_sb_swap is not None and old_sb_swap.exists():
                shutil.rmtree(old_sb_swap, ignore_errors=True)
        except BaseException as exc:
            if swapped_overwrite and old_sb_swap is not None and old_sb_swap.exists():
                if final_sb_dir.exists():
                    shutil.rmtree(final_sb_dir, ignore_errors=True)
                try:
                    _rename_with_retry(old_sb_swap, final_sb_dir)
                except OSError:
                    pass
            else:
                _cleanup_failed_sandbox(final_sb_dir, sb_dir, is_overwrite=is_overwrite, target_domain=target_domain, reason=str(exc))
            raise

    mat_skills = sorted(p.parent.name for p in (final_sb_dir / "domain_pkg/skills").glob("*/SKILL.md")) if (final_sb_dir / "domain_pkg/skills").is_dir() else []
    return {
        "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "draft",
        "data": {
            "mode": "from_online", "target_domain": target_domain, "cli_alias": cli_alias, "sandbox_id": sb_id,
            "rendered_files": rendered_files, "materialized_tools": sel_tools, "materialized_hooks": sel_hooks,
            "materialized_skills": mat_skills, "lint_metrics": lint_report.metrics,
            "tool_lint_checked": tlint["checked_files"], "tool_budget": tlint.get("budget") or {},
            "gate_order": lint_report.gate_order, "forge_cards": forge_card_ids,
            "sandbox_uri": f"vol://GewuForge/{forge_scope}/G03-sandbox/{sb_id}/domain_pkg",
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已从在线域受管导入 {target_domain}（alias={cli_alias}）至沙盘 G03-sandbox/{sb_id}/（议案 {mof_id}），通过契约、AST 与防伪签章校验",
            "orbit_next": [
                f"./gewu.command forge trial start --target {target_domain}",
                f"./gewu.command forge certify --target {target_domain} --scope {forge_scope}",
            ],
        },
    }


def cmd_draft(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    allowed = {"--target", "--alias", "--title", "--template", "--scope-prefix", "--id-mode", "--dicts", "--scope", "--sandbox", "--overwrite", "--overwrite-content", "--sync-catalog-tools", "--tools", "--hooks", "--sop", "--from-online", "--from-trial", "--space-version", "--space-name", "--rehearsal", "--actor", "-h", "--help"}
    opts = _parse_opts(argv, allowed, "draft")
    if opts.get("help") or opts.get("h"):
        return {"ok": True, "command": "draft", "allowed_flags": sorted(allowed)}

    trial_handoff: Optional[Dict[str, Any]] = None
    if opts.get("from_trial"):
        trial_handoff = _forge_objects_module(runtime.domain_root).load_trial_handoff_bundle(runtime.workspace_root, str(opts["from_trial"]))
        bp_t = trial_handoff.get("blueprint") or {}
        if not opts.get("target") and (bp_t.get("target_domain") or bp_t.get("candidate_domain")):
            opts["target"] = str(bp_t.get("target_domain") or bp_t.get("candidate_domain")).strip()
        if not opts.get("alias") and bp_t.get("cli_alias"):
            opts["alias"] = str(bp_t["cli_alias"]).strip()
        if not opts.get("title") and bp_t.get("title"):
            opts["title"] = str(bp_t["title"]).strip()
        if not opts.get("template") and bp_t.get("template"):
            opts["template"] = str(bp_t["template"]).strip()

    target_domain = str(opts.get("target") or "").strip()
    if target_domain == "GewuSpace":
        import types
        return _space_lifecycle_module(runtime.domain_root).draft_space(
            runtime=runtime, engine_mod=types.SimpleNamespace(**globals()), opts=opts, stdin_text=stdin_text,
        )
    if not target_domain or not re.fullmatch(r"[A-Z][A-Za-z0-9_-]{2,40}", target_domain):
        raise KernelError("E_INVALID_TARGET", "draft 须通过 --target 指定大驼峰域名（如 --target GewuContract 或 --target GewuSpace）")
    if target_domain == "GewuForge" or target_domain.casefold() in _RESERVED_ALIASES:
        raise KernelError("E_FORBIDDEN_TARGET", f"禁止以母机自身或网关保留标识 '{target_domain}' 作为造域目标")
    if opts.get("from_online"):
        return _cmd_draft_from_online(runtime=runtime, opts=opts, stdin_text=stdin_text, target_domain=target_domain)

    cli_alias = _derive_alias(target_domain, opts.get("alias"))
    if not _ALIAS_RE.fullmatch(cli_alias):
        raise KernelError("E_INVALID_ALIAS", f"非法命令别名 {cli_alias!r}（须匹配 ^[a-z][a-z0-9_-]{{1,31}}$，禁止路径分隔符或 '..'）")
    if cli_alias.casefold() in _RESERVED_ALIASES:
        raise KernelError("E_FORBIDDEN_ALIAS", f"命令别名 {cli_alias!r} 为母机或网关保留命令，禁止占用")
    scan_roots = [runtime.workspace_root]
    dis_scan = (runtime.workspace_root / "GewuSpace/packages/disabled") if (runtime.workspace_root / "GewuSpace").is_dir() else (runtime.workspace_root / "packages/disabled")
    if dis_scan.is_dir() and not dis_scan.is_symlink():
        scan_roots.append(dis_scan)
    skip_ws_dirs = {"GewuSpace", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "instances", "build", "dist", "logs", "backups"}
    tgt_cf, al_cf = target_domain.casefold(), cli_alias.casefold()
    for sroot_w in scan_roots:
        for sib in sorted(sroot_w.iterdir()):
            if not sib.is_dir() or sib.is_symlink() or sib.name.startswith(".") or sib.name in skip_ws_dirs:
                continue
            dmd_sib, dy_sib = sib / "DOMAIN.md", sib / "domain.yaml"
            raw_sib = ""
            if dmd_sib.is_file() and not dmd_sib.is_symlink():
                raw_sib = dmd_sib.read_text("utf-8", errors="ignore")
            elif dy_sib.is_file() and not dy_sib.is_symlink():
                raw_sib = dy_sib.read_text("utf-8", errors="ignore")
            else:
                continue
            m_did = re.search(r'^domain_id:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', raw_sib, flags=re.M)
            m_al = re.search(r'^cli_alias:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', raw_sib, flags=re.M)
            sib_did_cf = (m_did.group(1).strip() if m_did else sib.name).casefold()
            sib_al_cf = (m_al.group(1).strip() if m_al else sib.name.lower()).casefold()
            if sib_did_cf == tgt_cf:
                continue
            sib_sels = {sib_did_cf, sib.name.casefold(), sib_al_cf}
            if al_cf in sib_sels:
                raise KernelError("E_ALIAS_CONFLICT", f"命令别名 {cli_alias!r} 与工作区域 '{sib.name}' 选择器冲突")
            if tgt_cf in sib_sels:
                raise KernelError("E_ALIAS_CONFLICT", f"目标域名 {target_domain!r} 与工作区域 '{sib.name}' 命令选择器冲突")

    template_name = str(opts.get("template") or "general-stage-gate").strip().replace("_", "-")
    substrate_dir = runtime.domain_root / "substrate"
    seed_root = substrate_dir / "seed-templates"
    catalog = json.loads((seed_root / "catalog.json").read_text("utf-8")).get("templates") or {}
    if template_name not in catalog:
        raise KernelError("E_UNKNOWN_SEED_TEMPLATE", f"未知的起步种子模板 '{template_name}'（可选：{', '.join(sorted(catalog.keys()))}）")

    tpl_meta = catalog[template_name]
    domain_title = re.sub(r"[\r\n\x00]+", " ", str(opts.get("title") or f"{target_domain} {tpl_meta['title'].replace('模板', '')}")).strip()
    if not domain_title:
        raise KernelError("E_INVALID_TITLE", "领域标题 --title 不能为空")
    yaml_domain_title = json.dumps(domain_title, ensure_ascii=False)[1:-1]
    scope_prefix = str(opts.get("scope_prefix") or tpl_meta.get("default_scope_prefix") or "CASE").strip().upper()
    if not _SCOPE_PREFIX_RE.fullmatch(scope_prefix):
        raise KernelError("E_INVALID_SCOPE_PREFIX", f"非法作用域前缀 {scope_prefix!r}（须匹配 ^[A-Z][A-Za-z0-9_-]{{0,15}}$）")
    if opts.get("id_mode") is not None and str(opts["id_mode"]).strip() not in _VALID_ID_MODES:
        raise KernelError("E_INVALID_ID_MODE", f"非法主键模式 {opts['id_mode']!r}（可选：compact_hash | yymm_hash | sequential）")
    raw_dicts: List[str] = []
    if opts.get("dicts"):
        for dname in [x.strip().replace("_", "-") for x in str(opts["dicts"]).split(",") if x.strip()]:
            if not _DICT_NAME_RE.fullmatch(dname):
                raise KernelError("E_INVALID_DICT_NAME", f"非法受控词表名称 {dname!r}（须匹配 ^[a-z][a-z0-9-]{{0,31}}$）")
            raw_dicts.append(dname)
    raw_sel_tools = [x.strip() for x in str(opts["tools"]).split(",") if x.strip()] if opts.get("tools") else list(tpl_meta.get("default_tools") or [])
    for tf in raw_sel_tools:
        if not _SCRIPT_STEM_RE.fullmatch(tf):
            raise KernelError("E_INVALID_TOOL_NAME", f"非法工具脚本名 {tf!r}（仅允许字母数字与下划线的单文件名）")
    sel_tools: List[str] = []
    for _rt in raw_sel_tools:
        _rtn = _rt if _rt.endswith(".py") else f"{_rt}.py"
        if not (substrate_dir / "tool-catalog" / _rtn).is_file() and not (runtime.workspace_root / "GewuSpace/tools/std-ops" / _rtn).is_file():
            raise KernelError("E_TOOL_CATALOG_MISSING", f"tool-catalog 中不存在工具脚本 '{_rtn}'")
        if _rtn not in sel_tools:
            sel_tools.append(_rtn)
    sel_hooks = [x.strip() for x in str(opts["hooks"]).split(",") if x.strip()] if opts.get("hooks") else list(tpl_meta.get("default_hooks") or [])
    for hf in sel_hooks:
        if not _SCRIPT_STEM_RE.fullmatch(hf):
            raise KernelError("E_INVALID_HOOK_NAME", f"非法探针脚本名 {hf!r}（仅允许字母数字与下划线的单文件名）")

    forge_scope = _forge_scope_for_target(target_domain, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    actor = str(opts.get("actor") or "ForgeArchitect")
    style_mod = _style_module(runtime.domain_root)
    linter_mod = _tool_linter_module(runtime.domain_root)

    store, geng, scope_root = _open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
    with _workshop_lock(scope_root):
        res_draft = _draft_in_lock(
            runtime=runtime, opts=opts, stdin_text=stdin_text, target_domain=target_domain,
            cli_alias=cli_alias, template_name=template_name, substrate_dir=substrate_dir,
            seed_root=seed_root, tpl_meta=tpl_meta, domain_title=domain_title,
            yaml_domain_title=yaml_domain_title, scope_prefix=scope_prefix, raw_dicts=raw_dicts,
            sel_tools=sel_tools, sel_hooks=sel_hooks, forge_scope=forge_scope, actor=actor,
            style_mod=style_mod, linter_mod=linter_mod, store=store, geng=geng, scope_root=scope_root,
        )
        sb_done = str((res_draft.get("data") or {}).get("sandbox_id") or "")
        if trial_handoff is not None and sb_done:
            gr_dst = scope_root / "G03-sandbox" / sb_done / "trial_data/golden_replay"
            gr_dst.mkdir(parents=True, exist_ok=True)
            gm_obj = trial_handoff.get("golden_manifest") or {}
            if gm_obj:
                atomic_write_text(gr_dst / "golden-manifest.json", json.dumps(gm_obj, ensure_ascii=False, indent=2) + "\n")
            smp_src = trial_handoff["bundle_dir"] / "samples"
            if smp_src.is_dir() and not smp_src.is_symlink():
                shutil.copytree(smp_src, gr_dst / "samples", dirs_exist_ok=True)
            res_draft["data"]["source_trial_id"] = trial_handoff["trial_id"]
            res_draft["data"]["source_trial_uri"] = trial_handoff["uri"]
        _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, title=domain_title, target_domain=target_domain,
            cli_alias=cli_alias, target_kind="domain", project_status="drafting",
            source_trial_id=(trial_handoff["trial_id"] if trial_handoff else ""),
            latest_sandbox=sb_done, actor=actor, rehearsal=opts.get("rehearsal"),
        )
        return res_draft


_SKILL_TOOL_DEPS: Dict[str, Tuple[str, ...]] = {
    "style": ("md_style.py",),
    "mermaid": ("mermaid_lint.py",),
    "obsidian": ("obsidian_sync.py", "base_kanban.py", "tool_sdk.py"),
    "usecase": ("usecase_store.py",),
    "volume-git": ("volume_git.py",),
    "trial": ("trial_drive.py", "cockpit_stage.py"),
}


def _prune_agents_missing_skills(agents_path: Path, cli_alias: str, skipped_bases: Sequence[str], kept_std_skills: Sequence[str], style_mod: Any) -> None:
    if not skipped_bases or not agents_path.is_file() or agents_path.is_symlink():
        return
    txt = agents_path.read_text("utf-8")
    skipped_names = {f"{cli_alias}-{b}" for b in skipped_bases}
    new_lines: List[str] = []
    for ln in txt.splitlines():
        if any(f"(skills/{sn}/SKILL.md)" in ln for sn in skipped_names):
            # If this is the standard cross-domain skill bullet line, rewrite with only kept standard skills (or drop if none)
            if ln.lstrip().startswith("- ") and ("排版" in ln or "数据卷 Git" in ln) and "：" in ln:
                if kept_std_skills:
                    prefix = ln.split("：", 1)[0]
                    links = "、".join(f"[{sn}](skills/{sn}/SKILL.md)" for sn in kept_std_skills)
                    new_lines.append(f"{prefix}：{links}")
                continue
            cleaned = ln
            for sn in skipped_names:
                cleaned = cleaned.replace(f"[{sn}](skills/{sn}/SKILL.md)", f"`{sn}`")
            new_lines.append(cleaned)
        else:
            new_lines.append(ln)
    norm = _format_and_assert_markdown(style_mod, "\n".join(new_lines) + "\n", "AGENTS.md")
    atomic_write_text(agents_path, norm)


def _draft_in_lock(
    *,
    runtime: Any, opts: Dict[str, Any], stdin_text: str, target_domain: str,
    cli_alias: str, template_name: str, substrate_dir: Path, seed_root: Path,
    tpl_meta: Mapping[str, Any], domain_title: str, yaml_domain_title: str,
    scope_prefix: str, raw_dicts: List[str], sel_tools: List[str], sel_hooks: List[str],
    forge_scope: str, actor: str, style_mod: Any, linter_mod: Any,
    store: IDStore, geng: GateEngine, scope_root: Path,
) -> Dict[str, Any]:
    _assert_scope_single_target(store, scope_root, target_domain)
    sb_id, final_sb_dir, sb_dir, is_overwrite = _reserve_sandbox_dir(
        scope_root, opts.get("sandbox"), overwrite=bool(opts.get("overwrite")), target_domain=target_domain
    )
    old_sb_swap: Optional[Path] = None
    swapped_overwrite = False
    try:
        pkg_dir = sb_dir / "domain_pkg"
        trial_dir = sb_dir / "trial_data"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        trial_dir.mkdir(parents=True, exist_ok=True)

        replacements = {
            "{{DOMAIN_ID}}": target_domain,
            "{{DOMAIN_DIR}}": target_domain,
            "{{CLI_ALIAS}}": cli_alias,
            "{{DOMAIN_TITLE}}": domain_title,
            "{{SCOPE_PREFIX}}": scope_prefix,
        }
        yaml_replacements = {**replacements, "{{DOMAIN_TITLE}}": yaml_domain_title}
        _repl_re = re.compile("|".join(re.escape(k) for k in replacements))

        def _sub_placeholders(raw_text: str, *, is_yaml_hdr: bool = False) -> str:
            if is_yaml_hdr and raw_text.startswith("---\n") and "\n---\n" in raw_text[4:]:
                ei = raw_text.find("\n---\n", 4)
                hdr_part = _repl_re.sub(lambda m: yaml_replacements[m.group(0)], raw_text[:ei])
                body_part = _repl_re.sub(lambda m: replacements[m.group(0)], raw_text[ei:])
                return hdr_part + body_part
            table = yaml_replacements if is_yaml_hdr else replacements
            return _repl_re.sub(lambda m: table[m.group(0)], raw_text)

        tpl_dir = seed_root / template_name
        rendered_files: List[str] = []
        for src_p in sorted(tpl_dir.rglob("*")):
            if not src_p.is_file() or src_p.is_symlink() or src_p.name.startswith("."):
                continue
            rel = src_p.relative_to(tpl_dir)
            parts = list(rel.parts)
            if len(parts) >= 2 and parts[0] == "skills" and not parts[1].startswith(f"{cli_alias}-"):
                parts[1] = f"{cli_alias}-{parts[1]}"
            dst_p = assert_within_fence(pkg_dir, pkg_dir.joinpath(*parts))
            rel_posix = dst_p.relative_to(pkg_dir).as_posix()
            text = _sub_placeholders(src_p.read_text("utf-8"), is_yaml_hdr=(rel_posix == "DOMAIN.md" or dst_p.suffix in (".yaml", ".yml")))
            if opts.get("id_mode") and rel_posix == "schema/layout.yaml":
                idm = str(opts["id_mode"]).strip()
                text = re.sub(r'^id_mode:\s*.+$', f'id_mode: "{idm}"', text, count=1, flags=re.M) if "id_mode:" in text else f'id_mode: "{idm}"\n' + text
            if dst_p.suffix == ".md":
                text = _format_and_assert_markdown(style_mod, text, rel_posix)
            _write_stage_text(dst_p, text)
            rendered_files.append(rel_posix)

        for dname in raw_dicts:
            if dname in ("layout", "meta", "gates", "lifecycle"): continue
            dp = assert_within_fence(pkg_dir / "schema", pkg_dir / "schema" / f"{dname}.yaml")
            if not dp.exists():
                _write_stage_text(dp, f'# 按需生成的领域受控词表（挂载为 dicts.{dname}）\ncategories: ["default"]\n')
                rendered_files.append(f"schema/{dname}.yaml")

        # Materialize tools from substrate/tool-catalog/
        tool_cat = substrate_dir / "tool-catalog"
        sel_tool_names: List[str] = []
        for tf in sel_tools:
            tname = tf if tf.endswith(".py") else f"{tf}.py"
            if tname in linter_mod.STD_OPS_TOOLS:
                sel_tool_names.append(tname)
                continue
            tsrc = assert_within_fence(tool_cat, tool_cat / tname)
            if not tsrc.is_file() or tsrc.is_symlink():
                raise KernelError("E_TOOL_CATALOG_MISSING", f"tool-catalog 中不存在工具脚本 '{tname}'")
            tdst = assert_within_fence(pkg_dir / "tools", pkg_dir / "tools" / tname)
            _write_stage_text(tdst, tsrc.read_text("utf-8"))
            rendered_files.append(f"tools/{tname}")
            sel_tool_names.append(tname)
        for hf in sel_hooks:
            hname = hf if hf.endswith(".py") else f"{hf}.py"
            hsrc = assert_within_fence(tool_cat, tool_cat / hname)
            if not hsrc.is_file() or hsrc.is_symlink():
                raise KernelError("E_HOOK_CATALOG_MISSING", f"tool-catalog 中不存在探针脚本 '{hname}'")
            hdst = assert_within_fence(pkg_dir / "hooks", pkg_dir / "hooks" / hname)
            _write_stage_text(hdst, hsrc.read_text("utf-8"))
            rendered_files.append(f"hooks/{hname}")

        mat_std_skills: List[str] = []
        _bp_draft_mod = _load_local_module("forge_bp_compiler", runtime.domain_root / "workshop/blueprint_compiler.py")
        if not (pkg_dir / "blueprint.yaml").is_file():
            bp_txt = _bp_draft_mod.bootstrap_blueprint_from_existing_schema(pkg_dir)
            _write_stage_text(pkg_dir / "blueprint.yaml", bp_txt)
            rendered_files.append("blueprint.yaml")
        bp_comp = _bp_draft_mod.compile_domain_blueprint(pkg_dir, check_only=False)
        for _cf in (bp_comp.get("written") or bp_comp.get("written_files") or []):
            if _cf not in rendered_files:
                rendered_files.append(_cf)

        uc_src_py = next((p for p in (pkg_dir / "tools/usecase_store.py", substrate_dir / "tool-catalog/usecase_store.py") if p.is_file() and not p.is_symlink()), None)
        if uc_src_py is not None and (pkg_dir / "usecases").is_dir():
            uc_mod = _load_local_module("forge_draft_uc_store", uc_src_py)
            uc_mod.sync_readme(pkg_dir, pkg_dir / "usecases")
            uc_readme = pkg_dir / "usecases/README.md"
            if uc_readme.is_file():
                uc_txt = uc_readme.read_text("utf-8").replace("# domain_pkg 实战路书索引", f"# {target_domain} 实战路书索引", 1)
                _write_stage_text(uc_readme, _format_and_assert_markdown(style_mod, uc_txt, "usecases/README.md"))
                if "usecases/README.md" not in rendered_files:
                    rendered_files.append("usecases/README.md")

        _assert_no_symlinks_in_tree(pkg_dir, f"沙盘 G03-sandbox/{sb_id}/domain_pkg")
        # Static schema_linter & tool_linter checks
        target_cfg, lint_report = load_and_lint_domain(pkg_dir, require_full_cartridge=True)
        if not lint_report.ok:
            raise KernelError("E_DRAFT_LINT_FAILED", "沙盘契约静态检查未通过：" + "; ".join(lint_report.errors), extra={"lint_errors": lint_report.errors, "metrics": lint_report.metrics})
        _assert_target_binding(target_domain, target_cfg, explicit_alias=cli_alias, context=f"沙盘 G03-sandbox/{sb_id}")

        tlint = linter_mod.lint_domain_tools_and_hooks(pkg_dir, run_help_probe=True)
        if not tlint["ok"]:
            raise KernelError("E_TOOL_LINT_FAILED", "盒外 tools/hooks 静态 AST 检查未通过：" + "; ".join(tlint["errors"]), extra={"tool_lint_errors": tlint["errors"]})
        _assert_naming_clarity(runtime, pkg_dir, context=f"草拟沙盘 G03-sandbox/{sb_id}")

        # Inject sealed 16-hex single-layer runtime into G03-sandbox/<NN>/domain_pkg/runtime/
        rt_manifest = inject_sealed_runtime(substrate_dir, pkg_dir, target_cfg)
        _write_stage_text(pkg_dir / "gewu", DOMAIN_LAUNCHER_STUB, mode=0o755)

        # Write G03-sandbox/<NN>/README.md first so G02-mof wikilink resolves cleanly
        sb_readme = (
            f"# {target_domain} 沙盘草案（轮次 {sb_id}）\n\n"
            f"> [!abstract] 基于 `{template_name}` 模板装配的单层微内核可运行沙盘草案，待执行试车认证。\n\n"
            "## 1. 装配概览\n\n"
            f"- 目标域名：`{target_domain}`（命令别名：`{cli_alias}`，实例前缀：`{scope_prefix}`）\n"
            f"- 封存内核版本：`v{rt_manifest['substrate_version']}`（锁定文件数：`{len(rt_manifest['files'])}`）\n"
            f"- 物化工具：{', '.join(f'`{x}`' for x in sel_tools) if sel_tools else '无'}\n"
            f"- 过门探针：{', '.join(f'`{x}`' for x in sel_hooks) if sel_hooks else '无'}\n"
            "- 沙盘结构：`domain_pkg/` 存放纯净业务域草案，`trial_data/` 存放隔离试车数据卷。\n"
        )
        atomic_write_text(sb_dir / "README.md", _format_and_assert_markdown(style_mod, sb_readme, f"G03-sandbox/{sb_id}/README.md"))
        _write_sandbox_state(sb_dir, "ready", target_domain=target_domain)

        # Record G01-discussion & G02-mof inside Forge's engineering volume while preserving co-created prose & release history (R4-05)
        existing = store.scan_cards()
        active_ex = [c for c in sorted(existing.values(), key=lambda x: _card_num_key(x.id)) if c.status not in COLD_STATUSES and str(c.meta.get("target_domain") or "") == target_domain]
        used_ids: Set[str] = set(existing.keys())
        overwrite_content = bool(opts.get("overwrite_content"))
        explicit_sop = str(opts.get("sop") or stdin_text or "").strip()

        def _find_active_disc(pref_cat: str) -> Optional[Any]:
            cands_d = [c for c in active_ex if c.object_type == "discussion" and c.id.startswith(f"{pref_cat}-")]
            return cands_d[-1] if cands_d else None

        def _alloc_disc_id(pref_cat: str, default_id: str) -> str:
            if default_id not in used_ids:
                used_ids.add(default_id)
                return default_id
            nid = store.allocate_next_id("discussion", used_ids, prefix_hint=pref_cat)
            used_ids.add(nid)
            return nid

        ex_dom = _find_active_disc("domain")
        ex_sch = _find_active_disc("schema")
        ex_tol = _find_active_disc("tool")
        ex_mof = _pick_active_mof(existing, target_domain)
        mof_is_frozen = ex_mof is not None and (ex_mof.status == "frozen" or bool(ex_mof.meta.get("frozen_by_package")))

        # Discussion cards: never overwrite frozen or existing co-created bodies unless --overwrite-content on unfrozen card
        if ex_dom is not None and (not bool(ex_dom.meta.get("frozen_by_package")) or not explicit_sop):
            d_dom_id = ex_dom.id
        else:
            d_dom_id = _alloc_disc_id("domain", "domain-0001")
        d_sch_id = ex_sch.id if ex_sch is not None else _alloc_disc_id("schema", "schema-0001")
        d_tol_id = ex_tol.id if ex_tol is not None else _alloc_disc_id("tool", "tool-0001")

        # MOF card: allocate a new generation MOF when previous MOF is frozen; otherwise preserve & evolve active MOF body
        if ex_mof is None or mof_is_frozen:
            if "mof-0001" not in used_ids:
                mof_id = "mof-0001"
                used_ids.add(mof_id)
            else:
                mof_id = store.allocate_next_id("mof", used_ids, prefix_hint="mof")
                used_ids.add(mof_id)
        else:
            mof_id = ex_mof.id

        sop_excerpt = explicit_sop or f"依据 `{template_name}` 模板为 `{target_domain}` 建立受控协作账本与阶段门禁。"
        d_dom_body = _format_and_assert_markdown(style_mod, f"# {d_dom_id} · {target_domain} 领域定位与方法论边界\n\n> [!abstract] 明确 `{target_domain}`（别名 `{cli_alias}`）的业务边界与输入依据。\n\n## 1. 业务背景与输入基线\n\n{sop_excerpt}\n", f"G01-discussion/{d_dom_id}.md")
        d_sch_body = _format_and_assert_markdown(style_mod, f"# {d_sch_id} · {target_domain} 开放词典与门禁设计\n\n> [!abstract] 定义 `{target_domain}` 的分区净空、字段白名单与门禁拓扑。\n\n## 1. 对象与门禁清单\n\n- 业务对象：{', '.join(f'`{k}`' for k in target_cfg['objects'].keys())}\n- 门禁顺序：{' -> '.join(f'`{g}`' for g in lint_report.gate_order)}\n", f"G01-discussion/{d_sch_id}.md")
        std_sk_disp = "、".join(f"`{x}`" for x in mat_std_skills) if mat_std_skills else "无"
        d_tol_body = _format_and_assert_markdown(style_mod, f"# {d_tol_id} · {target_domain} 盒外工具与探针选型\n\n> [!abstract] 从母本工具库选配物化盒外工具与过门只读探针。\n\n## 1. 选配结果\n\n- `tools/`：{', '.join(f'`{x}`' for x in sel_tools) if sel_tools else '无'}\n- `hooks/`：{', '.join(f'`{x}`' for x in sel_hooks) if sel_hooks else '无'}\n- 跨领域技能：{std_sk_disp}\n", f"G01-discussion/{d_tol_id}.md")

        prior_rel_links: List[str] = []
        if ex_mof is not None:
            for m_rl in re.finditer(r"^\s*-\s*定版发行[^\n]*\[\[G04-releases/[^\]\n]+\]\]\s*$", ex_mof.body, flags=re.M):
                ln_rl = m_rl.group(0).strip()
                if ln_rl not in prior_rel_links:
                    prior_rel_links.append(ln_rl)
        lineage_lines = ""
        if mof_is_frozen and ex_mof is not None:
            lineage_lines = f"- 前代定版议案：[[{ex_mof.id}]]\n" + ("\n".join(prior_rel_links) + "\n" if prior_rel_links else "")

        gate_flow = " --> ".join(f'{gid}["{gid}"]' for gid in lint_report.gate_order)
        mof_raw = (
            f"# {mof_id} · {target_domain} 造域特性议案\n\n"
            f"> [!abstract] 驱动 `{target_domain}` 沙盘生成与试车认证的完整特性议案（Map of Features）。\n\n"
            f"## 1. 领域定位与方法论总纲\n\n目标域 `{target_domain}`（命令别名 `{cli_alias}`，作用域前缀 `{scope_prefix}`）采用 `{template_name}` 结构演进。\n\n"
            f"## 2. 数据卷分区拓扑\n\n启用 `strict_root_clean: true`，采用声明式区域与路径键模板布局（`{target_cfg.get('schema_version', 'gewu.kernel/v3')}`）。\n\n"
            f"## 3. 字段白名单、受控词表与状态转移\n\n启用 `strict_fields: true`，共声明 `{len(target_cfg['objects'])}` 类受控对象与行业词表 `{', '.join(lint_report.metrics.get('methodology_dicts') or ['无'])}`。\n\n"
            f"## 4. 阶段门禁条件与评分标准\n\n```mermaid\nflowchart LR\n    {gate_flow}\n```\n\n"
            "| 体检项 | 实测值 | 上限约束 |\n| :--- | :--- | :--- |\n"
            f"| `schema/layout.yaml` 行数 | `{lint_report.metrics.get('layout_yaml_lines', 0)}` | `<= 80` |\n"
            f"| `schema/meta.yaml` 行数 | `{lint_report.metrics.get('meta_yaml_lines', 0)}` | `<= 150` |\n"
            f"| `schema/gates.yaml` 行数 | `{lint_report.metrics.get('gates_yaml_lines', 0)}` | `<= 120` |\n"
            f"| `AGENTS.md` 字节数 | `{lint_report.metrics.get('agents_md_bytes', 0)}` | `<= 12000` |\n"
            f"| 自有盒外工具预算 | `{(tlint.get('budget') or {}).get('custom_files', 0)} 个 / {(tlint.get('budget') or {}).get('custom_effective_lines', 0)} 有效行` | `<= 25 个 / <= 3000 有效行` |\n\n"
            f"## 5. 盒外工具与探针选配清单\n\n- 物化工具：{', '.join(f'`{x}`' for x in sel_tools) if sel_tools else '无'}\n- 只读探针：{', '.join(f'`{x}`' for x in sel_hooks) if sel_hooks else '无'}\n\n"
            f"## 6. 关联讨论与沙盘双链\n\n- 前置讨论：[[{d_dom_id}]]、[[{d_sch_id}]]、[[{d_tol_id}]]\n"
            + lineage_lines
            + f"- 关联沙盘：[[G03-sandbox/{sb_id}/README]]\n"
        )
        mof_fresh_body = _format_and_assert_markdown(style_mod, mof_raw, f"G02-mof/{mof_id}.md")

        batch_ops: List[Dict[str, Any]] = []
        for did_c, cat_c, ttl_c, fresh_b, ex_c, extra_note in (
            (d_dom_id, "domain", f"{target_domain} 领域定位与方法论边界", d_dom_body, ex_dom if (ex_dom and ex_dom.id == d_dom_id) else None, (f"## 补充输入基线（沙盘 {sb_id}）\n\n{explicit_sop}" if explicit_sop else "")),
            (d_sch_id, "schema", f"{target_domain} 开放词典与门禁设计", d_sch_body, ex_sch if (ex_sch and ex_sch.id == d_sch_id) else None, ""),
            (d_tol_id, "tool", f"{target_domain} 盒外工具与探针选型", d_tol_body, ex_tol if (ex_tol and ex_tol.id == d_tol_id) else None, ""),
        ):
            if ex_c is None:
                batch_ops.append({"id": did_c, "type": "discussion", "set": {"title": ttl_c, "category": cat_c, "status": "converged", "target_domain": target_domain}, "body": fresh_b})
            elif not ex_c.meta.get("frozen_by_package"):
                if overwrite_content:
                    batch_ops.append({"id": did_c, "type": "discussion", "set": {"title": ttl_c, "category": cat_c, "status": "converged", "target_domain": target_domain}, "body": fresh_b})
                elif extra_note and explicit_sop not in ex_c.body:
                    merged_db = _format_and_assert_markdown(style_mod, ex_c.body.rstrip() + f"\n\n{extra_note}\n", f"G01-discussion/{did_c}.md")
                    batch_ops.append({"id": did_c, "type": "discussion", "set": {"status": "converged"}, "body": merged_db})

        up_list = list(dict.fromkeys([*(ex_mof.meta.get("upstream_ids") or [] if (ex_mof and ex_mof.id == mof_id and not overwrite_content) else []), d_dom_id, d_sch_id, d_tol_id]))
        if ex_mof is not None and ex_mof.id == mof_id and not overwrite_content:
            sb_link_tok = f"G03-sandbox/{sb_id}/README"
            preserved_mof_b = ex_mof.body
            if sb_link_tok not in preserved_mof_b:
                preserved_mof_b = preserved_mof_b.rstrip() + f"\n- 演进沙盘 ({sb_id})：[[{sb_link_tok}]]\n"
            final_mof_body = _format_and_assert_markdown(style_mod, preserved_mof_b, f"G02-mof/{mof_id}.md")
        else:
            final_mof_body = mof_fresh_body

        batch_ops.append(
            {
                "id": mof_id,
                "type": "mof",
                "set": {
                    "title": (ex_mof.title if (ex_mof is not None and ex_mof.id == mof_id and not overwrite_content) else f"{target_domain} 造域特性议案"),
                    "status": "linted",
                    "target_domain": target_domain,
                    "target_alias": cli_alias,
                    "template_family": template_name,
                    "active_sandbox": sb_id,
                    "tools_selected": sel_tools,
                    "hooks_selected": sel_hooks,
                    "upstream_ids": up_list,
                },
                "body": final_mof_body,
            }
        )

        if is_overwrite:
            old_sb_swap = final_sb_dir.parent / f".sb-old-{sb_id}-{secrets.token_hex(3)}"
            _rename_with_retry(final_sb_dir, old_sb_swap)
            _rename_with_retry(sb_dir, final_sb_dir)
            swapped_overwrite = True

        put_res = store.put_batch(batch_ops, actor=actor)
        forge_card_ids = list(dict.fromkeys([d_dom_id, d_sch_id, d_tol_id, *put_res["saved_ids"]]))
        _refresh_forge_index(style_mod, scope_root, target_domain, store)
        _sync_workshop_gate(geng, store, "G01", actor=actor, passed=True)
        _sync_workshop_gate(geng, store, "G02", actor=actor, passed=True)
        _sync_workshop_gate(geng, store, "G03", actor=actor, passed=False)
        if old_sb_swap is not None and old_sb_swap.exists():
            shutil.rmtree(old_sb_swap, ignore_errors=True)
    except BaseException as exc:
        if swapped_overwrite and old_sb_swap is not None and old_sb_swap.exists():
            if final_sb_dir.exists():
                shutil.rmtree(final_sb_dir, ignore_errors=True)
            try:
                _rename_with_retry(old_sb_swap, final_sb_dir)
            except OSError:
                pass
        else:
            _cleanup_failed_sandbox(final_sb_dir, sb_dir, is_overwrite=is_overwrite, target_domain=target_domain, reason=str(exc))
        raise

    mat_skills = sorted(p.parent.name for p in (final_sb_dir / "domain_pkg/skills").glob("*/SKILL.md")) if (final_sb_dir / "domain_pkg/skills").is_dir() else []
    return {
        "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "draft",
        "data": {
            "target_domain": target_domain, "cli_alias": cli_alias, "template": template_name, "sandbox_id": sb_id,
            "rendered_files": sorted(dict.fromkeys(rendered_files)), "materialized_tools": sel_tools, "materialized_hooks": sel_hooks,
            "materialized_skills": mat_skills,
            "lint_metrics": lint_report.metrics, "tool_lint_checked": tlint["checked_files"], "tool_budget": tlint.get("budget") or {},
            "gate_order": lint_report.gate_order, "forge_cards": forge_card_ids,
            "sandbox_uri": f"vol://GewuForge/{forge_scope}/G03-sandbox/{sb_id}/domain_pkg",
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已在工程卷 {forge_scope} 生成 {target_domain}（alias={cli_alias}）议案 {mof_id} 与沙盘 G03-sandbox/{sb_id}/，通过契约、AST 与 style 校验",
            "orbit_next": [
                f"./gewu.command forge trial start --target {target_domain}",
                f"./gewu.command forge certify --target {target_domain} --scope {forge_scope}",
            ],
        },
    }


def _verify_forge_self_kernel_parity(forge_root: Path) -> Tuple[str, int, Dict[str, str], bool]:
    substrate_dir = forge_root / "substrate"
    src_k = substrate_dir / "kernel"
    rt_dir = forge_root / "runtime"
    rt_k = rt_dir / "kernel"
    if not src_k.is_dir() or not rt_k.is_dir():
        raise KernelError("E_SUBSTRATE_INCOMPLETE", "母机缺少 substrate/kernel 或 runtime/kernel 目录", halt=True)
    verify_substrate_manifest(forge_root)
    sub_ver = (substrate_dir / "VERSION").read_text("utf-8").strip() if (substrate_dir / "VERSION").is_file() else "2.0.0"
    src_map: Dict[str, str] = {}
    total_lines = 0
    for p in sorted(src_k.rglob("*")):
        rrel = p.relative_to(src_k)
        if "__pycache__" in rrel.parts or p.is_dir():
            continue
        if p.is_symlink() or p.suffix != ".py":
            raise KernelError("E_FIRMWARE_TAMPERED", f"substrate/kernel 存在非法条目：{rrel.as_posix()}", halt=True)
        raw_b = p.read_bytes()
        src_map[rrel.as_posix()] = sha256_16(raw_b)
        total_lines += len(raw_b.decode("utf-8", errors="replace").splitlines())
    rt_map: Dict[str, str] = {}
    for p in sorted(rt_k.rglob("*")):
        rrel = p.relative_to(rt_k)
        if "__pycache__" in rrel.parts or p.is_dir():
            continue
        if p.is_symlink() or p.suffix != ".py":
            raise KernelError("E_FIRMWARE_TAMPERED", f"runtime/kernel 存在非法条目：{rrel.as_posix()}", halt=True)
        rt_map[rrel.as_posix()] = sha256_16(p.read_bytes())
    if src_map != rt_map:
        verify_substrate_manifest(forge_root)
        pending_upgrade = True
    else:
        pending_upgrade = False
    if total_lines > 16500:
        raise KernelError("E_KERNEL_BUDGET_EXCEEDED", f"微内核总行数 {total_lines} 超出 16500 行标准 PEP 8 预算上限", halt=True)
    return sub_ver, total_lines, src_map, pending_upgrade


def _compute_forge_self_sha16(forge_root: Path) -> Tuple[str, str, Dict[str, str]]:
    _assert_no_symlinks_in_tree(forge_root, "母机 GewuForge")
    sub_ver, _, _, _ = _verify_forge_self_kernel_parity(forge_root)
    files_map: Dict[str, str] = {}
    for fp in sorted(forge_root.rglob("*")):
        if not fp.is_file():
            continue
        rparts = fp.relative_to(forge_root).parts
        rel = fp.relative_to(forge_root).as_posix()
        if (
            not rparts
            or rel == "RELEASE-MANIFEST.json"
            or any(pt in _CLEANROOM_SKIP_NAMES or pt.startswith(".") for pt in rparts)
            or fp.name.endswith((".pyc", ".pyo"))
        ):
            continue
        files_map[rel] = sha256_16(fp.read_bytes())
    cand_sha16 = sha256_16(json.dumps({"substrate_version": sub_ver, "self_files": files_map}, ensure_ascii=False, sort_keys=True))
    return cand_sha16, sub_ver, files_map


def _trial_self_in_lock(
    *,
    runtime: Any, opts: Dict[str, Any], forge_scope: str, actor: str,
    style_mod: Any, linter_mod: Any, store: IDStore, geng: GateEngine, scope_root: Path,
) -> Dict[str, Any]:
    raw_scen = str(opts.get("self_scenario") or "release").strip()
    self_only_pat = ""
    if ":" in raw_scen:
        if not str(opts.get("rehearsal") or "").strip():
            raise KernelError("E_INVALID_TRIAL_MODE", "正式环境母机自检禁止按单测子集过滤，仅 --rehearsal 演练允许 smoke:<pattern>")
        base_sc, self_only_pat = raw_scen.split(":", 1)
        self_scenario = base_sc.strip().lower()
    else:
        self_scenario = raw_scen.lower()
    if self_scenario not in ("release", "smoke"):
        raise KernelError("E_INVALID_TRIAL_MODE", f"未知母机自检场景 '{self_scenario}'（可选：release | smoke）")
    cur_depth = int(os.environ.get("GEWU_SELF_TRIAL_DEPTH") or "0")
    if cur_depth >= 2:
        raise KernelError("E_SELF_TRIAL_RECURSION", "检测到嵌套母机自举试车超过深度上限（>=2），已阻断递归调用", halt=True)

    forge_root = runtime.domain_root
    if not bool(str(opts.get("rehearsal") or "").strip()):
        _bp_self_mod = _load_local_module("forge_bp_compiler_self", forge_root / "workshop/blueprint_compiler.py")
        _cat_self = _bp_self_mod.sync_workspace_catalogs(runtime.workspace_root, forge_root, check_only=False)
        if _cat_self.get("changed"):
            _bp_self_mod.auto_reseal_if_sys_authorized(runtime.workspace_root, [forge_root])
    sub_ver, kernel_lines, _, pending_k_upg = _verify_forge_self_kernel_parity(forge_root)
    forge_cfg, lint_rep = load_and_lint_domain(forge_root, require_full_cartridge=True)
    if not lint_rep.ok:
        raise KernelError("E_TRIAL_LINT_FAILED", "母机契约静态体检未通过：" + "; ".join(lint_rep.errors))
    tlint = linter_mod.lint_domain_tools_and_hooks(forge_root, run_help_probe=True)
    if not tlint["ok"]:
        raise KernelError("E_TOOL_LINT_FAILED", "母机盒外工具 AST 体检未通过：" + "; ".join(tlint["errors"]))

    cand_sha16_pre, _, _ = _compute_forge_self_sha16(forge_root)
    ev_p = scope_root / "S10-system/tmp/.self-test-evidence.json"
    cand_ev_keys = _candidate_seal_keys_for_scope(scope_root, ws_root=runtime.workspace_root)
    verified_ev: Optional[Dict[str, Any]] = None
    if not self_only_pat and ev_p.is_file() and not is_link_or_junction(ev_p) and cand_ev_keys:
        try:
            ev_obj = json.loads(ev_p.read_text("utf-8"))
            if (
                isinstance(ev_obj, dict)
                and ev_obj.get("ok") is True
                and ev_obj.get("zero_path_leak") is True
                and str(ev_obj.get("scenario") or "") == self_scenario
                and str(ev_obj.get("candidate_sha16") or "") == cand_sha16_pre
            ):
                p_ev = int(ev_obj.get("passed") or 0)
                n_ev = str(ev_obj.get("nonce") or "").strip()
                t_ev = str(ev_obj.get("evidence_token") or "").strip()
                if p_ev > 0 and n_ev and any(
                    t_ev == sha256_16(f"{skey_ev}:self-test:{self_scenario}:{cand_sha16_pre}:{p_ev}:{n_ev}")
                    for skey_ev in cand_ev_keys
                ):
                    verified_ev = ev_obj
        except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
            verified_ev = None

    if verified_ev is not None:
        suite_ok = True
        has_leak = False
        passed_cnt = int(verified_ev["passed"])
        rc_suite = 0
        err_tail_raw = ""
    else:
        test_script = forge_root / "tests/run_forge_tests.py"
        if not test_script.is_file() or test_script.is_symlink():
            raise KernelError("E_SELF_TEST_MISSING", "缺少母机 L3 回归测试套件 GewuForge/tests/run_forge_tests.py", halt=True)
        clean_env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_")) and k not in ("GEWU_VOLUME_MAP", "GEWU_MOUNTS_FILE", "GEWU_CARTRIDGE_PATH", "GEWU_WORKSPACE_ROOT", "GEWU_ACTOR", "GEWU_BADGE")},
            "GEWU_SELF_TRIAL_DEPTH": str(cur_depth + 1),
            **({"GEWU_SELF_TRIAL_PENDING_KERNEL_UPGRADE": "1"} if pending_k_upg else {}),
        }
        par_n = "1" if self_only_pat else str(max(1, min(6, os.cpu_count() or 4)))
        extra_t_args = ["--only", self_only_pat] if self_only_pat else []
        proc = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", *_pycache_args(runtime.workspace_root / ".runtime" / "pycache"), str(test_script), "--scenario", self_scenario, "--parallel", par_n, "--quiet", *extra_t_args],
            cwd=str(runtime.workspace_root),
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
            check=False,
        )
        test_res: Dict[str, Any] = {}
        if proc.stdout.strip():
            try:
                parsed_t = json.loads(proc.stdout)
                if isinstance(parsed_t, dict):
                    test_res = parsed_t
            except json.JSONDecodeError:
                test_res = {}
        rc_suite = proc.returncode
        suite_ok = (rc_suite == 0) and bool(test_res.get("ok"))
        has_leak = bool(_OPT_PATH_RE.search(proc.stdout or "")) or (str(runtime.workspace_root) in (proc.stdout or ""))
        passed_cnt = int(test_res.get("passed") or 0) if isinstance(test_res.get("passed"), int) else len(test_res.get("passed") or [])
        fail_entries = [
            f"{r.get('test')}: {str(r.get('error') or 'FAIL')[:120]}"
            for r in (test_res.get("results") or [])
            if isinstance(r, dict) and r.get("status") != "PASS"
        ]
        err_tail_raw = "; ".join(fail_entries[:3]) if fail_entries else (proc.stderr or proc.stdout or "")[-400:].strip()

    metrics = {
        "mode": "self",
        "self_scenario": self_scenario,
        "kernel_lines": kernel_lines,
        "zero_deadlock_rate": 100 if suite_ok else 0,
        "param_fix_rate": 0.0,
        "zero_path_leak_rate": 0 if has_leak else 100,
        "blind_review_rounds": 1,
        "failed_calls_count": 0 if suite_ok else 1,
        "workloads": [
            {"name": "自检 1 · 微内核母本与运行固件 16 位镜像及行数预算", "status": "PASS", "detail": f"kernel_lines={kernel_lines} <= 16500"},
            {"name": "自检 2 · 母机契约、盒外工具 AST 与文档排版校验", "status": "PASS", "detail": f"checked_tools={len(tlint['checked_files'])}"},
            {"name": f"自检 3 · 母机 L3 回归套件（scenario={self_scenario}）", "status": "PASS" if suite_ok else "FAIL", "detail": f"rc={rc_suite}, passed={passed_cnt}"},
        ],
    }
    certified = suite_ok and not has_leak
    cand_sha16, _, self_files = _compute_forge_self_sha16(forge_root)

    existing = store.scan_cards()
    active_ex = [c for c in sorted(existing.values(), key=lambda x: _card_num_key(x.id)) if c.status not in COLD_STATUSES and str(c.meta.get("target_domain") or "") == "GewuForge"]
    used_ids: Set[str] = set(existing.keys())
    ex_disc = next((c for c in reversed(active_ex) if c.object_type == "discussion"), None)
    if ex_disc is None:
        disc_id = "architecture-0001" if "architecture-0001" not in used_ids else store.allocate_next_id("discussion", used_ids, prefix_hint="architecture")
        used_ids.add(disc_id)
        disc_body = _format_and_assert_markdown(style_mod, f"# {disc_id} · GewuForge 母机自举定版基线\n\n> [!abstract] 记录母机 `GewuForge` 全树哈希锁定与 L3 回归自检基线。\n\n## 1. 自举范围\n\n以当前母机源码树、封存微内核固件及参考规范为准执行 L3 回归认证。\n", f"G01-discussion/{disc_id}.md")
        store.put_batch([{"id": disc_id, "type": "discussion", "set": {"title": "GewuForge 母机自举定版基线", "category": "architecture", "status": "converged", "target_domain": "GewuForge"}, "body": disc_body}], actor=actor)
    else:
        disc_id = ex_disc.id
        if not ex_disc.meta.get("frozen_by_package") and ("\\n\\n" in ex_disc.body or ex_disc.status != "converged"):
            fixed_db = _format_and_assert_markdown(style_mod, ex_disc.body.replace("\\n\\n", "\n\n"), f"G01-discussion/{disc_id}.md")
            store.put_batch([{"id": disc_id, "type": "discussion", "set": {"status": "converged"}, "body": fixed_db}], actor=actor)

    existing = store.scan_cards()
    ex_mof = _pick_active_mof(existing, "GewuForge")
    mof_is_frozen = ex_mof is not None and (ex_mof.status == "frozen" or bool(ex_mof.meta.get("frozen_by_package")))
    if ex_mof is None or mof_is_frozen:
        mof_id = "mof-0001" if "mof-0001" not in used_ids else store.allocate_next_id("mof", used_ids, prefix_hint="mof")
        lineage = f"- 前代定版议案：[[{ex_mof.id}]]\n" if (mof_is_frozen and ex_mof is not None) else ""
        mof_raw = (
            f"# {mof_id} · GewuForge 母机 L3 自举认证议案\n\n"
            "> [!abstract] 驱动母机 `GewuForge` 通过自身 L3 回归套件、固件镜像一致性与净室全树哈希锁定的定版议案。\n\n"
            "## 1. 自举认证拓扑\n\n"
            "```mermaid\nflowchart LR\n    A[\"母机全树源码与微内核\"] --> B[\"固件镜像与静态 AST 体检\"]\n    B --> C[\"L3 回归测试套件\"]\n    C --> D[\"签批产出 GewuForge-vN.zip\"]\n```\n\n"
            "## 2. 关联讨论\n\n"
            f"- 前置讨论：[[{disc_id}]]\n"
            + lineage
        )
        mof_body = _format_and_assert_markdown(style_mod, mof_raw, f"G02-mof/{mof_id}.md")
        mof_title = "GewuForge 母机 L3 自举认证议案"
        up_list = [disc_id]
    else:
        mof_id = ex_mof.id
        mof_body = _format_and_assert_markdown(style_mod, ex_mof.body, f"G02-mof/{mof_id}.md")
        mof_title = ex_mof.title
        up_list = list(dict.fromkeys([*(ex_mof.meta.get("upstream_ids") or []), disc_id]))

    store.put_batch([{
        "id": mof_id,
        "type": "mof",
        "set": {
            "title": mof_title,
            "status": "linted",
            "target_domain": "GewuForge",
            "target_alias": str(forge_cfg.get("cli_alias") or "forge"),
            "template_family": "general-stage-gate",
            "active_sandbox": "self",
            "upstream_ids": up_list,
        },
        "body": mof_body,
    }], actor=actor)
    _sync_workshop_gate(geng, store, "G01", actor=actor, passed=True)
    _sync_workshop_gate(geng, store, "G02", actor=actor, passed=True)
    pre_trial_cards = store.scan_cards()
    store.put_batch([{
        "id": mof_id,
        "type": "mof",
        "set": {
            "status": "certified" if certified else "linted",
            "active_sandbox": "self",
            "zero_deadlock_rate": metrics["zero_deadlock_rate"],
            "param_fix_rate": metrics["param_fix_rate"],
            "zero_path_leak_rate": metrics["zero_path_leak_rate"],
            "blind_review_rounds": metrics["blind_review_rounds"],
        },
    }], actor=actor)
    _sync_workshop_gate(geng, store, "G03", actor=actor, passed=certified, pre_cards=pre_trial_cards, mutated_ids={mof_id})
    _refresh_forge_index(style_mod, scope_root, "GewuForge", store)

    rep_path = scope_root / "S10-system/state/self-trial-report.json"
    rep_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        rep_path,
        json.dumps({
            "certified": certified,
            "mode": "self",
            "self_scenario": self_scenario,
            "target_domain": "GewuForge",
            "mof_id": mof_id,
            "candidate_sha16": cand_sha16,
            "substrate_version": sub_ver,
            "self_file_count": len(self_files),
            "metrics": metrics,
            "tested_at": utc_now_iso(),
        }, ensure_ascii=False, indent=2) + "\n",
    )
    if not certified:
        raise KernelError("E_SELF_TRIAL_FAILED", f"母机 GewuForge 自举回归试车未通过（scenario={self_scenario}, leak={has_leak}）：{_clean_opt_text(err_tail_raw, 160)}")
    return {
        "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "certify",
        "data": {
            "mode": "self", "self_scenario": self_scenario, "target_domain": "GewuForge",
            "certified": True, "candidate_sha16": cand_sha16, "substrate_version": sub_ver,
            "self_file_count": len(self_files), "mof_id": mof_id, "metrics": metrics,
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"母机 GewuForge L3 自举回归认证通过（scenario={self_scenario}，候选全树指纹={cand_sha16}，微内核行数={kernel_lines}/16500）",
            "orbit_next": [f"./gewu.command forge publish --self --scope {forge_scope} --expected-sha {cand_sha16} --by <签批人> --note \"<签批说明>\" --pack-only"],
        },
    }


def cmd_certify(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    """Machine-automated factory certification (`forge certify`): standard 3-workload domain cert, GewuSpace cert, or Forge --self L3 cert."""
    allowed = {"--target", "--alias", "--scope", "--sandbox", "--self", "--self-scenario", "--probe-script", "--rehearsal", "--actor", "-h", "--help"}
    opts = _parse_opts(argv, allowed, "certify")
    if opts.get("help") or opts.get("h"):
        return {"ok": True, "command": "certify", "allowed_flags": sorted(allowed)}

    style_mod = _style_module(runtime.domain_root)
    linter_mod = _tool_linter_module(runtime.domain_root)
    actor = str(opts.get("actor") or "ForgeCertifyHarness")
    if opts.get("self"):
        raw_t = str(opts.get("target") or "").strip()
        if raw_t and raw_t != "GewuForge":
            raise KernelError("E_INVALID_TARGET", f"certify --self 仅用于母机 GewuForge 自举认证，禁止同时指定 --target {raw_t}")
        forge_scope_s = _forge_scope_for_target("GewuForge", opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
        store_s, geng_s, scope_root_s = _open_forge_volume(runtime, forge_scope_s, opts.get("rehearsal"))
        with _workshop_lock(scope_root_s):
            res_ts = _trial_self_in_lock(
                runtime=runtime, opts=opts, forge_scope=forge_scope_s, actor=actor,
                style_mod=style_mod, linter_mod=linter_mod, store=store_s, geng=geng_s, scope_root=scope_root_s,
            )
            _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
                scope_root_s, forge_scope_s, title="GewuForge 母机自举工程", target_domain="GewuForge",
                cli_alias="forge", target_kind="forge_self", project_status="certified",
                actor=actor, rehearsal=opts.get("rehearsal"),
            )
            return res_ts

    target_domain = str(opts.get("target") or "").strip()
    if target_domain == "GewuSpace":
        import types
        res_sp = _space_lifecycle_module(runtime.domain_root).trial_space(
            runtime=runtime, engine_mod=types.SimpleNamespace(**globals()), opts=opts,
        )
        res_sp["action"] = "certify"
        return res_sp
    if not target_domain:
        raise KernelError("E_MISSING_TARGET", "certify 须通过 --target 指定待出厂认证域名或 GewuSpace（母机自举认证请用 --self）")
    if target_domain == "GewuForge":
        raise KernelError("E_FORBIDDEN_TARGET", "母机 GewuForge 禁止走普通业务域合成沙盘认证通道，请改用 ./gewu.command forge certify --self", recovery=["forge", "certify", "--self"])
    forge_scope = _forge_scope_for_target(target_domain, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))

    store, geng, scope_root = _open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
    with _workshop_lock(scope_root):
        res_cert = _trial_in_lock(
            runtime=runtime, opts=opts, target_domain=target_domain, tmode="certify",
            forge_scope=forge_scope, actor=actor, style_mod=style_mod, linter_mod=linter_mod,
            store=store, geng=geng, scope_root=scope_root,
        )
        tr_d = res_cert.get("data") or {}
        _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, target_domain=target_domain, target_kind="domain",
            project_status=("certified" if tr_d.get("certified") else "drafting"),
            latest_sandbox=str(tr_d.get("sandbox_id") or ""), actor=actor, rehearsal=opts.get("rehearsal"),
        )
        return res_cert


def _sandbox_trial_module(forge_root: Path) -> Any:
    return _load_local_module("forge_sandbox_trial", forge_root / "workshop/sandbox_trial.py")


def cmd_trial(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    """Sandbox live-trial lifecycle (`forge trial`): mount sandbox domain + AGENTS.md/skills to workspace, record issues & teardown."""
    import types
    st_mod = _sandbox_trial_module(runtime.domain_root)
    return st_mod.cmd_trial(runtime=runtime, engine_mod=types.SimpleNamespace(**globals()), argv=argv, stdin_text=stdin_text)


def _trial_in_lock(
    *,
    runtime: Any, opts: Dict[str, Any], target_domain: str, tmode: str,
    forge_scope: str, actor: str, style_mod: Any, linter_mod: Any,
    store: IDStore, geng: GateEngine, scope_root: Path,
) -> Dict[str, Any]:
    sb_id = _latest_sandbox_id(scope_root, opts.get("sandbox"))
    _assert_scope_single_target(store, scope_root, target_domain, skip_sandbox=sb_id)
    sb_dir = _resolve_sandbox_dir(scope_root, sb_id)
    pkg_dir = sb_dir / "domain_pkg"
    trial_dir = sb_dir / "trial_data"
    if not (pkg_dir / "DOMAIN.md").is_file() and not (pkg_dir / "domain.yaml").is_file():
        raise KernelError("E_DRAFT_NOT_FOUND", f"沙盘 G03-sandbox/{sb_id}/domain_pkg 未找到契约文件，请先执行 forge draft", recovery=["forge", "draft", "--target", target_domain])
    _assert_no_symlinks_in_tree(pkg_dir, f"沙盘 G03-sandbox/{sb_id}/domain_pkg")
    _verify_sandbox_provenance(scope_root, sb_dir, sb_id, target_domain)

    target_cfg, lint_report = load_and_lint_domain(pkg_dir, require_full_cartridge=True)
    if not lint_report.ok:
        raise KernelError("E_TRIAL_LINT_FAILED", "试车前契约体检未通过：" + "; ".join(lint_report.errors))
    pre_cards = store.scan_cards()
    pre_mof = _pick_active_mof(pre_cards, target_domain, sandbox_id=sb_id)
    _assert_target_binding(target_domain, target_cfg, explicit_alias=opts.get("alias"), mof_card=pre_mof, context=f"试车沙盘 G03-sandbox/{sb_id}")
    tlint = linter_mod.lint_domain_tools_and_hooks(pkg_dir, run_help_probe=True)
    if not tlint["ok"]:
        raise KernelError("E_TOOL_LINT_FAILED", "沙盘盒外工具 AST 体检未通过：" + "; ".join(tlint["errors"]))
    _assert_naming_clarity(runtime, pkg_dir, context=f"沙盘 G03-sandbox/{sb_id}")

    substrate_dir = runtime.domain_root / "substrate"
    if not _is_sealed_runtime_current(substrate_dir, pkg_dir, target_domain):
        inject_sealed_runtime(substrate_dir, pkg_dir, target_cfg)

    if tmode in ("interactive", "diagnose"):
        restore_trial_dir: Optional[Path] = None
        if opts.get("restore_sandbox"):
            rsb = _resolve_sandbox_dir(scope_root, str(opts["restore_sandbox"]))
            if (rsb / "trial_data").is_dir():
                restore_trial_dir = rsb / "trial_data"
        trial_dir.mkdir(parents=True, exist_ok=True)
        diag_res = _execute_diagnostic_trial(
            pkg_dir=pkg_dir,
            substrate_dir=substrate_dir,
            trial_data_dir=trial_dir,
            restore_trial_dir=restore_trial_dir,
            target_cfg=target_cfg,
            gate_order=lint_report.gate_order,
            paths_csv=str(opts.get("paths") or ""),
            segment=str(opts.get("segment") or ""),
            checkpoints_csv=str(opts.get("checkpoints") or ""),
            actor=actor,
            cache_dir=runtime.workspace_root / ".runtime" / "pycache",
        )
        cand_sha16, sub_ver, _ = _compute_candidate_sha16(pkg_dir, substrate_dir)
        atomic_write_text(
            trial_dir / "diag-trial-report.json",
            json.dumps({"mode": "interactive", "target_domain": target_domain, "sandbox_id": sb_id, "candidate_sha16": cand_sha16, "substrate_version": sub_ver, **diag_res, "tested_at": utc_now_iso()}, ensure_ascii=False, indent=2) + "\n",
        )
        d_ok = bool(diag_res.get("all_paths_ok"))
        first_sc = str((diag_res.get("scopes") or ["DIAG-01"])[0])
        return {
            "ok": d_ok, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "trial",
            "data": {"mode": "interactive", "target_domain": target_domain, "sandbox_id": sb_id, "candidate_sha16": cand_sha16, "substrate_version": sub_ver, **diag_res},
            "capsule": {
                "tag": "[DELIVERY_GATE]",
                "summary": f"{target_domain} 沙盘 {sb_id} 交互试车走查{'已就绪' if d_ok else '存在阻断'}（路径={','.join(diag_res['paths_run'])}，路段={diag_res['segment']['label']}，评估点={','.join(diag_res['checkpoints'])}，待逐项 A..E 走查={diag_res['total_queue_items']} 项）",
                "orbit_next": [
                    f"./gewu.command forge optimize --target {target_domain} --scope {forge_scope} --from-sandbox {sb_id} --source-scope {first_sc}",
                    f"./gewu.command forge certify --target {target_domain} --scope {forge_scope} --sandbox {sb_id}",
                ],
            },
        }

    saved_golden_bytes: Optional[bytes] = None
    gp_prev = trial_dir / "golden_replay/golden-manifest.json"
    if gp_prev.is_file() and not gp_prev.is_symlink():
        saved_golden_bytes = gp_prev.read_bytes()
    if trial_dir.exists():
        shutil.rmtree(trial_dir)
    trial_dir.mkdir(parents=True, exist_ok=True)
    if saved_golden_bytes is not None:
        (trial_dir / "golden_replay").mkdir(parents=True, exist_ok=True)
        (trial_dir / "golden_replay/golden-manifest.json").write_bytes(saved_golden_bytes)
    existing = store.scan_cards()
    mof_card = _pick_active_mof(existing, target_domain, sandbox_id=sb_id)
    if mof_card is None:
        raise KernelError("E_MOF_CARD_MISSING", f"未找到 {target_domain} 的活跃 G02-mof 议案卡，请先执行 forge draft")
    fbp_tr = str(mof_card.meta.get("frozen_by_package") or "").strip()
    if fbp_tr:
        if fbp_tr != "GATE-G04":
            raise KernelError("E_CARD_FROZEN", f"议案卡片 {mof_card.id} 已被外部交付包 '{fbp_tr}' 冻结，须先解冻后再试车", blame_ids=[mof_card.id])
        verify_kernel_admin_if_initialized(
            runtime.workspace_root,
            ipc_mode=bool(getattr(runtime, "_ipc_mode", False)),
            consume_once=True,
            domain_root=runtime.domain_root,
        )
        geng.reopen_revision("G04", by=actor, note=f"forge trial sandbox {sb_id}")
        existing = store.scan_cards()
        mof_card = existing[mof_card.id]
    pre_trial_cards = store.scan_cards()

    metrics = _execute_sandbox_certification(
        pkg_dir=pkg_dir,
        trial_data_dir=trial_dir,
        target_cfg=target_cfg,
        gate_order=lint_report.gate_order,
        probe_script=str(opts.get("probe_script") or ""),
        cache_dir=runtime.workspace_root / ".runtime" / "pycache",
    )
    wlogs = list(metrics.get("workloads") or [])
    gr_meta = metrics.get("golden_replay")
    gr_passed = bool(gr_meta.get("passed")) if isinstance(gr_meta, Mapping) else True
    sandbox_certified = (
        metrics["zero_deadlock_rate"] == 100
        and metrics["param_fix_rate"] < 10
        and metrics["zero_path_leak_rate"] == 100
        and metrics["blind_review_rounds"] <= 2
        and int(metrics.get("failed_calls_count") or 0) == 0
        and bool(metrics.get("coverage_complete", True))
        and gr_passed
        and bool(wlogs)
        and all(str(w.get("status") or "") in ("PASS", "NOT_APPLICABLE") for w in wlogs)
    )
    cand_sha16, sub_ver, _ = _compute_candidate_sha16(pkg_dir, substrate_dir)

    def _render_trial_readme(is_cert: bool, gate_err: str = "") -> str:
        blk_sec = f"\n## 3. 母机工程卷门禁阻断\n\n- 阻断原因：{gate_err}\n" if gate_err else ""
        raw_md = (
            f"# {target_domain} 沙盘试车报告（轮次 {sb_id}）\n\n"
            f"> [!abstract] 关联议案 `[[{PurePosixPath(mof_card.rel_path).stem}]]` 的隔离沙盘试车结果：`{'CERTIFIED' if is_cert else 'FAILED'}`（候选包指纹：`{cand_sha16}`）。\n\n"
            "## 1. 试车量化指标\n\n"
            "| 认证指标 | 实测结果 | 认证要求 | 结论 |\n| :--- | :--- | :--- | :--- |\n"
            f"| 流程零死锁率 | `{metrics['zero_deadlock_rate']}%` | `= 100%` | `{'PASS' if metrics['zero_deadlock_rate'] == 100 else 'FAIL'}` |\n"
            f"| `PARAM_FIX` 触发率 | `{metrics['param_fix_rate']}%` | `< 10%` | `{'PASS' if metrics['param_fix_rate'] < 10 else 'FAIL'}` |\n"
            f"| 宿主机路径零泄露率 | `{metrics['zero_path_leak_rate']}%` | `= 100%` | `{'PASS' if metrics['zero_path_leak_rate'] == 100 else 'FAIL'}` |\n"
            f"| 聚焦盲审收敛轮次 | `{metrics['blind_review_rounds']}` 轮 | `<= 2` 轮 | `{'PASS' if metrics['blind_review_rounds'] <= 2 else 'FAIL'}` |\n\n"
            "## 2. 工况执行明细\n\n"
            + "\n".join(f"- **{w['name']}**：`{w['status']}`（{w['detail']}）" for w in metrics["workloads"])
            + "\n"
            + blk_sec
        )
        return _format_and_assert_markdown(style_mod, raw_md, f"G03-sandbox/{sb_id}/README.md")

    def _put_mof_trial_status(st_val: str) -> None:
        store.put_batch(
            [
                {
                    "id": mof_card.id,
                    "type": "mof",
                    "set": {
                        "status": st_val,
                        "active_sandbox": sb_id,
                        "zero_deadlock_rate": metrics["zero_deadlock_rate"],
                        "param_fix_rate": metrics["param_fix_rate"],
                        "zero_path_leak_rate": metrics["zero_path_leak_rate"],
                        "blind_review_rounds": metrics["blind_review_rounds"],
                    },
                }
            ],
            actor=actor,
        )

    certified = sandbox_certified
    atomic_write_text(sb_dir / "README.md", _render_trial_readme(certified))
    _put_mof_trial_status("certified" if certified else "linted")
    _refresh_forge_index(style_mod, scope_root, target_domain, store)
    if certified:
        try:
            _sync_workshop_gate(geng, store, "G03", actor=actor, passed=True, pre_cards=pre_trial_cards, mutated_ids={mof_card.id})
        except KernelError as exc:
            _put_mof_trial_status("linted")
            _sync_workshop_gate(geng, store, "G03", actor=actor, passed=False)
            atomic_write_text(sb_dir / "README.md", _render_trial_readme(False, f"`{exc.code}` · {_clean_opt_text(exc.message, 120)}"))
            _refresh_forge_index(style_mod, scope_root, target_domain, store)
            atomic_write_text(
                trial_dir / "trial-report.json",
                json.dumps(
                    {
                        "certified": False,
                        "sandbox_metrics_certified": True,
                        "forge_gate_blocker": {"error_code": exc.code, "message": exc.message, "blame_ids": list(exc.blame_ids or [])},
                        "target_domain": target_domain,
                        "sandbox_id": sb_id,
                        "candidate_sha16": cand_sha16,
                        "substrate_version": sub_ver,
                        "metrics": metrics,
                        "tested_at": utc_now_iso(),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
            )
            raise
    else:
        _sync_workshop_gate(geng, store, "G03", actor=actor, passed=False)

    mdp_fp = {
        "firmware_sha16": str(metrics.get("firmware_files_sha16") or ""),
        "candidate_sha16": cand_sha16,
        "substrate_version": sub_ver,
        "sandbox_id": sb_id,
    }
    atomic_write_text(
        trial_dir / "trial-report.json",
        json.dumps(
            {
                "certified": certified,
                "target_domain": target_domain,
                "sandbox_id": sb_id,
                "candidate_sha16": cand_sha16,
                "substrate_version": sub_ver,
                "mdp_fingerprint": mdp_fp,
                "metrics": metrics,
                "tested_at": utc_now_iso(),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )

    return {
        "ok": certified, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "certify",
        "data": {"target_domain": target_domain, "sandbox_id": sb_id, "certified": certified, "candidate_sha16": cand_sha16, "substrate_version": sub_ver, "mdp_fingerprint": mdp_fp, "mof_id": mof_card.id, "metrics": metrics},
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"{target_domain} 沙盘 {sb_id} 出厂量化认证{'达标通过' if certified else '未达标'}（候选指纹={cand_sha16}，零死锁={metrics['zero_deadlock_rate']}%，PARAM_FIX={metrics['param_fix_rate']}%，零路径泄露={metrics['zero_path_leak_rate']}%，盲审={metrics['blind_review_rounds']}轮）",
            "orbit_next": [f"./gewu.command forge publish --target {target_domain} --scope {forge_scope} --expected-sha {cand_sha16} --by <签批人> --note \"<签批说明>\""] if certified else [f"./gewu.command forge draft --target {target_domain} --scope {forge_scope}"],
        },
    }


def _snapshot_formal_volume(scope_dir: Path, sys_dir_name: str = "90-system", exp_dir_name: str = "60-exports") -> Tuple[Dict[str, str], int]:
    if not scope_dir.is_dir():
        return {}, 0
    skip_prefixes = (f"{sys_dir_name}/tmp/", f"{sys_dir_name}/logs/", f"{exp_dir_name}/", "_shadows/", "_rehearsals/")
    fmap: Dict[str, str] = {}
    for fp in sorted(scope_dir.rglob("*")):
        if not fp.is_file() or fp.is_symlink() or fp.name == ".DS_Store":
            continue
        rel = fp.relative_to(scope_dir).as_posix()
        if rel.startswith(skip_prefixes):
            continue
        fmap[rel] = sha256_16(fp.read_bytes())
    dl_p = scope_dir / sys_dir_name / "logs/devlog.jsonl"
    dl_cnt = len([ln for ln in dl_p.read_text("utf-8", errors="ignore").splitlines() if ln.strip()]) if (dl_p.is_file() and not dl_p.is_symlink()) else 0
    return fmap, dl_cnt


def _assert_no_shadow_storage_write(
    before: Tuple[Dict[str, str], int],
    after: Tuple[Dict[str, str], int],
    script_label: str,
    *,
    scope_dir: Optional[Path] = None,
    sys_dir_name: str = "90-system",
) -> None:
    b_map, b_dl = before
    a_map, a_dl = after
    if b_map == a_map:
        return
    changed = sorted({k for k in (set(b_map) | set(a_map)) if b_map.get(k) != a_map.get(k)})
    if a_dl <= b_dl or scope_dir is None:
        raise KernelError(
            "E_SHADOW_STORAGE_WRITE",
            f"盒外脚本 '{script_label}' 运行期间发生未在 devlog.jsonl 登记网关事务的正式卷写盘（违规文件：{', '.join(changed[:5])}）",
            halt=True,
        )

    # Verify EVERY changed formal-volume file is accounted for by new kernel devlog transactions
    dl_p = scope_dir / sys_dir_name / "logs/devlog.jsonl"
    new_dl_lines: List[str] = []
    if dl_p.is_file() and not dl_p.is_symlink():
        all_dl = [ln for ln in dl_p.read_text("utf-8", errors="ignore").splitlines() if ln.strip()]
        new_dl_lines = all_dl[b_dl:]
    logged_ids: Set[str] = set()
    id_tok_re = re.compile(r"\b[A-Za-z][A-Za-z0-9_]*-[A-Za-z0-9]{4,16}\b")
    for raw_ln in new_dl_lines:
        try:
            ent = json.loads(raw_ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(ent, dict):
            continue
        for k_id in ("saved_ids", "targets", "ids", "relocated_ids"):
            vals = ent.get(k_id)
            if isinstance(vals, list):
                logged_ids.update(str(x).strip() for x in vals if str(x).strip())
        for k_s in ("id", "card_id", "target"):
            if ent.get(k_s):
                logged_ids.add(str(ent[k_s]).strip())
        summ = str(ent.get("summary") or "")
        for m_id in id_tok_re.finditer(summ):
            logged_ids.add(m_id.group(0))

    stems_p = scope_dir / sys_dir_name / "state/card-stems.json"
    known_stems: Dict[str, str] = {}
    if stems_p.is_file() and not stems_p.is_symlink():
        try:
            st_obj = json.loads(stems_p.read_text("utf-8"))
            if isinstance(st_obj, dict):
                known_stems = {str(k): str(v) for k, v in st_obj.items()}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            known_stems = {}
    known_stem_vals = set(known_stems.values())

    allowed_sys_prefixes = (
        f"{sys_dir_name}/state/",
        f"{sys_dir_name}/decisions/",
        f"{sys_dir_name}/history/",
        "00-index/",
    )
    from kernel.codec import parse_card_markdown
    rogue_files: List[str] = []
    for rel in changed:
        if rel.startswith(allowed_sys_prefixes):
            continue
        fp = scope_dir / rel
        if not fp.is_file() or fp.is_symlink() or fp.suffix.lower() != ".md":
            # Any deleted or non-markdown formal file must correspond to a logged card ID
            stem_del = PurePosixPath(rel).stem
            if not any(lid and (stem_del == lid or stem_del.startswith(f"{lid}-")) for lid in logged_ids):
                rogue_files.append(rel)
            continue
        try:
            c_meta, c_body, _ = parse_card_markdown(fp.read_text("utf-8"))
        except Exception:
            rogue_files.append(rel)
            continue
        cid = str(c_meta.get("id") or "").strip()
        uid = str(c_meta.get("uid") or cid).strip()
        bsha = str(c_meta.get("body_sha256") or "").strip()
        calc_sha = sha256_16(c_body.strip())
        stem_f = PurePosixPath(rel).stem
        in_stems = (
            (cid in known_stems or uid in known_stems)
            and (rel in known_stem_vals or stem_f in known_stem_vals)
        )
        in_devlog = bool(cid and (cid in logged_ids or uid in logged_ids))
        if not (in_devlog and in_stems and bsha and bsha == calc_sha):
            rogue_files.append(rel)

    if rogue_files:
        raise KernelError(
            "E_SHADOW_STORAGE_WRITE",
            f"盒外脚本 '{script_label}' 运行期间发生未在 devlog.jsonl 登记或账本失配的正式卷旁路写盘（违规文件：{', '.join(rogue_files[:5])}）",
            halt=True,
        )


def _execute_sandbox_certification(
    *,
    pkg_dir: Path,
    trial_data_dir: Path,
    target_cfg: Dict[str, Any],
    gate_order: List[str],
    probe_script: str = "",
    cache_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    target_domain = str(target_cfg["domain_id"])
    st_cfg = target_cfg.get("storage") or {}
    is_singleton = str(st_cfg.get("scope_mode") or "scoped_instance") == "singleton"
    sys_dir_name = str(st_cfg.get("system_dir") or "90-system").strip("/")
    exp_dir_name = str(st_cfg.get("exports_dir") or "60-exports").strip("/")
    scope_prefix = str(st_cfg.get("scope_prefix") or "CASE")
    test_scope = "default" if is_singleton else f"{scope_prefix}-0001"
    scope_dir = (trial_data_dir / f"{target_domain}-data") if is_singleton else (trial_data_dir / f"{target_domain}-data" / test_scope)
    objects: Dict[str, Dict[str, Any]] = dict(target_cfg.get("objects") or {})
    gates_by_id: Dict[str, Dict[str, Any]] = {str(g["id"]): g for g in (target_cfg.get("gates") or []) if isinstance(g, dict)}

    total_calls, param_fix_calls, deadlocks, path_leaks, max_review_rounds = 0, 0, 0, 0, 1
    workloads_log: List[Dict[str, str]] = []
    failed_calls: List[Dict[str, Any]] = []
    cli_py = pkg_dir / "runtime/kernel/cli.py"
    vol_map = json.dumps({target_domain: str(trial_data_dir)})
    # Cache must live OUTSIDE trial_data_dir: the certification leak scan reads every trial file,
    # and bytecode embeds source paths (would trip the host-path needles).
    pc_args = _pycache_args(cache_dir if cache_dir is not None else trial_data_dir.parent / ".pycache")
    leak_needles = {str(trial_data_dir), os.path.realpath(trial_data_dir), str(pkg_dir), os.path.realpath(pkg_dir), os.path.expanduser("~")}
    forge_self_root = Path(__file__).resolve().parents[1]
    _, _, _, pending_k_upg = _verify_forge_self_kernel_parity(forge_self_root) if (forge_self_root / "substrate/VERSION").is_file() else ("", 0, {}, True)
    cert_rt: Optional[KernelRuntime] = None
    if not pending_k_upg:
        with _CERT_INPROC_LOCK:
            prev_init_env = {k: os.environ.get(k) for k in ("GEWU_CARTRIDGE_PATH", "GEWU_WORKSPACE_ROOT", "GEWU_VOLUME_MAP", "GEWU_EPHEMERAL_ROOT", "GEWU_MOUNT_MODE", "GEWU_ISOLATION_TIER", "GEWU_TRACE_DIR")}
            os.environ["GEWU_CARTRIDGE_PATH"] = str(pkg_dir)
            os.environ["GEWU_WORKSPACE_ROOT"] = str(trial_data_dir)
            os.environ["GEWU_VOLUME_MAP"] = vol_map
            os.environ["GEWU_EPHEMERAL_ROOT"] = str(trial_data_dir)
            for _ck in ("GEWU_MOUNT_MODE", "GEWU_ISOLATION_TIER", "GEWU_TRACE_DIR"):
                os.environ.pop(_ck, None)
            try:
                cert_rt = KernelRuntime(pkg_dir, trial_data_dir)
            finally:
                for _ek, _ev in prev_init_env.items():
                    if _ev is None:
                        os.environ.pop(_ek, None)
                    else:
                        os.environ[_ek] = _ev

    def _record_fail(stage: str, args: Sequence[str], rc: int, cap: Mapping[str, Any]) -> None:
        nonlocal deadlocks
        deadlocks += 1
        failed_calls.append({
            "stage": stage,
            "argv": list(args),
            "rc": rc,
            "error_code": str(cap.get("error_code") or ""),
            "message": str(cap.get("message") or cap.get("failed_rule") or "")[:160],
        })

    def _call(args: List[str], stdin_data: str = "", *, subproc: bool = False) -> Tuple[int, Dict[str, Any]]:
        nonlocal total_calls, param_fix_calls, deadlocks, path_leaks
        total_calls += 1
        if subproc or cert_rt is None:
            env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
            env.update({
                "GEWU_CARTRIDGE_PATH": str(pkg_dir),
                "GEWU_WORKSPACE_ROOT": str(trial_data_dir),
                "GEWU_VOLUME_MAP": vol_map,
                "GEWU_EPHEMERAL_ROOT": str(trial_data_dir),
                "GEWU_DEFER_COCKPIT_STAGE": "1",
                "GEWU_CERTIFY_FAST_HOOK_CACHE": "1",
            })
            try:
                proc = subprocess.run([sys.executable, "-I", "-X", "utf8", *pc_args, str(cli_py), *args], input=stdin_data, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=45, check=False)
            except subprocess.TimeoutExpired:
                deadlocks += 1
                failed_calls.append({"stage": "timeout", "argv": list(args), "rc": 2, "error_code": "E_TIMEOUT", "message": "CLI 超时"})
                return 2, {"ok": False, "error_code": "E_TIMEOUT"}
            raw_out = proc.stdout.strip()
            raw_err = proc.stderr.strip()
            for nd in leak_needles:
                if nd and len(nd) > 3 and (nd in raw_out or nd in raw_err):
                    path_leaks += 1
            try:
                cap = json.loads(raw_out)
            except json.JSONDecodeError:
                deadlocks += 1
                failed_calls.append({"stage": "non_json", "argv": list(args), "rc": proc.returncode, "error_code": "E_NON_JSON_STDOUT", "message": raw_out[:120]})
                return 2, {"ok": False, "error_code": "E_NON_JSON_STDOUT"}
            if cap.get("status") == "GUARD: PARAM_FIX" or cap.get("guard") == "GUARD: PARAM_FIX":
                param_fix_calls += 1
            return proc.returncode, cap
        with _CERT_INPROC_LOCK:
            prev_call_env = {k: os.environ.get(k) for k in ("GEWU_CARTRIDGE_PATH", "GEWU_WORKSPACE_ROOT", "GEWU_VOLUME_MAP", "GEWU_EPHEMERAL_ROOT", "GEWU_DEFER_COCKPIT_STAGE", "GEWU_CERTIFY_FAST_HOOK_CACHE", "GEWU_MOUNT_MODE", "GEWU_ISOLATION_TIER", "GEWU_TRACE_DIR")}
            os.environ["GEWU_CARTRIDGE_PATH"] = str(pkg_dir)
            os.environ["GEWU_WORKSPACE_ROOT"] = str(trial_data_dir)
            os.environ["GEWU_VOLUME_MAP"] = vol_map
            os.environ["GEWU_EPHEMERAL_ROOT"] = str(trial_data_dir)
            os.environ["GEWU_DEFER_COCKPIT_STAGE"] = "1"
            os.environ["GEWU_CERTIFY_FAST_HOOK_CACHE"] = "1"
            for _ck in ("GEWU_MOUNT_MODE", "GEWU_ISOLATION_TIER", "GEWU_TRACE_DIR"):
                os.environ.pop(_ck, None)
            try:
                try:
                    rc_in, payload_in = cert_rt.execute_request(args, stdin_text=stdin_data)
                except KernelError as exc:
                    gtag = "GUARD: HALTED" if exc.halt else "DELIVERY_GATE"
                    rc_in = 2
                    payload_in = sanitize_paths(
                        {"ok": False, "guard": gtag, "status": gtag, "terminal": exc.halt, "error_code": exc.code, "message": exc.message, **exc.extra},
                        domain_id=pkg_dir.name,
                        scope_id="",
                        workspace_root=trial_data_dir,
                    )
                except Exception as exc:  # noqa: BLE001
                    rc_in = 2
                    payload_in = sanitize_paths(
                        {"ok": False, "guard": "GUARD: HALTED", "status": "GUARD: HALTED", "terminal": True, "error_code": "E_KERNEL_INTERNAL", "message": f"kernel internal error: {type(exc).__name__}"},
                        domain_id=pkg_dir.name,
                        scope_id="",
                        workspace_root=trial_data_dir,
                    )
            finally:
                for _ek, _ev in prev_call_env.items():
                    if _ev is None:
                        os.environ.pop(_ek, None)
                    else:
                        os.environ[_ek] = _ev
        raw_out = json.dumps(payload_in, ensure_ascii=False)
        for nd in leak_needles:
            if nd and len(nd) > 3 and nd in raw_out:
                path_leaks += 1
        cap = json.loads(raw_out)
        if cap.get("status") == "GUARD: PARAM_FIX" or cap.get("guard") == "GUARD: PARAM_FIX":
            param_fix_calls += 1
        return rc_in, cap

    def _run_audited_script(label: str, cmd_argv: List[str], env_s: Dict[str, str], timeout_s: int = 15) -> subprocess.CompletedProcess[str]:
        snap_before = _snapshot_formal_volume(scope_dir, sys_dir_name, exp_dir_name)
        proc_s = subprocess.run(cmd_argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env_s, timeout=timeout_s, check=False)
        snap_after = _snapshot_formal_volume(scope_dir, sys_dir_name, exp_dir_name)
        _assert_no_shadow_storage_write(snap_before, snap_after, label, scope_dir=scope_dir, sys_dir_name=sys_dir_name)
        return proc_s

    # Cold-start + active_workbenches check + dynamic shadow-write sandbox audit
    wb_tool = pkg_dir / "tools/workbench.py"
    if not wb_tool.is_file():
        wb_tool = forge_self_root / "substrate/tool-catalog/workbench.py"
    wb_checked = True
    env_wb = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
    env_wb["GEWU_VOLUME_MAP"] = vol_map
    env_wb["GEWU_TRIAL_SCOPE_ROOT"] = str(scope_dir)
    env_wb["GEWU_CARTRIDGE_PATH"] = str(pkg_dir)
    if wb_tool.is_file() and not is_singleton:
        p_wb = _run_audited_script("tools/workbench.py", [sys.executable, "-I", "-X", "utf8", *pc_args, str(wb_tool), "open", "--domain", target_domain, "--scope", test_scope, "--title", "trial-intake"], env_wb)
        if p_wb.returncode == 0:
            wb_id = json.loads(p_wb.stdout)["data"]["id"]
            rc_st, cap_st = _call(["status", "--scope", test_scope])
            p_wbc = _run_audited_script("tools/workbench.py", [sys.executable, "-I", "-X", "utf8", *pc_args, str(wb_tool), "close", "--domain", target_domain, "--scope", test_scope, "--id", wb_id], env_wb)
            wb_checked = rc_st == 0 and p_wbc.returncode == 0 and any(w.get("id") == wb_id for w in (cap_st.get("data", {}).get("active_workbenches") or []))
        else:
            wb_checked = False
            rc_st, cap_st = _call(["status", "--scope", test_scope])
    else:
        rc_st, cap_st = _call(["status", "--scope", test_scope])
    if probe_script.strip():
        ps_raw = probe_script.strip()
        ps_argv = list(json.loads(ps_raw)) if ps_raw.startswith("[") else [ps_raw]
        rel_sp = str(ps_argv[0]).strip().lstrip("/")
        sp_path = assert_within_fence(pkg_dir, pkg_dir / rel_sp, allow_missing_leaf=False)
        _run_audited_script(rel_sp, [sys.executable, "-I", "-X", "utf8", *pc_args, str(sp_path), *[str(x) for x in ps_argv[1:]]], env_wb, timeout_s=30)
    rc_br, cap_br = _call(["query", "--scope", test_scope, "--brief", "新增核心业务条款核验"])
    rc_uc, cap_uc = _call(["query", "--scope", test_scope, "--usecase", "冷启动"])
    rc_fw, cap_fw = _call(["ops", "--scope", test_scope, "--mode", "verify-firmware"], subproc=True)
    cold_ok = True
    for stg, rc_x, cap_x, av_x in (
        ("cold_status", rc_st, cap_st, ["status", "--scope", test_scope]),
        ("cold_brief", rc_br, cap_br, ["query", "--scope", test_scope, "--brief"]),
        ("cold_usecase", rc_uc, cap_uc, ["query", "--scope", test_scope, "--usecase"]),
        ("cold_verify_fw", rc_fw, cap_fw, ["ops", "--scope", test_scope, "--mode", "verify-firmware"]),
    ):
        if rc_x != 0:
            cold_ok = False
            _record_fail(stg, av_x, rc_x, cap_x)
    if not wb_checked:
        cold_ok = False
        _record_fail("cold_workbench", ["workbench.py"], 2, {"error_code": "E_WORKBENCH_CHECK_FAILED", "message": "workbench open/close 校验失败"})

    is_tkt = (target_cfg.get("governance") == "ticket") or any(isinstance(sp.get("status_buckets"), Mapping) and sp["status_buckets"] for sp in objects.values())
    golden_mf = _load_golden_replay_manifest(trial_data_dir)
    batch_items, role_ids = _synthesize_cards_batch(objects, gates_by_id, stateful_open=is_tkt, golden_manifest=golden_mf, pkg_dir=pkg_dir)
    rc_put, cap_put = _call(["put", "--scope", test_scope, "--batch", "-", "--actor", "AuthorAgent"], stdin_data=json.dumps(batch_items, ensure_ascii=False))
    if rc_put != 0:
        _record_fail("batch_put", ["put", "--scope", test_scope, "--batch", "-"], rc_put, cap_put)
        not_run_w = [
            "工况 2 · 上游 #anchor 局部改动标脏与复核清零",
            "工况 3 · 疑问阻断、外置 DEC 归档与 2 轮聚焦盲审收敛",
        ]
        workloads_log.append({"name": "工况 1 · 全阶段门禁闯关与冻结", "status": "FAIL", "detail": str(cap_put.get("message"))})
        for nr in not_run_w:
            workloads_log.append({"name": nr, "status": "NOT_RUN", "detail": "因前置 batch_put 失败提前终止，未执行"})
        return {
            "total_cli_calls": total_calls, "zero_deadlock_rate": 0,
            "param_fix_rate": round(param_fix_calls * 100 / max(1, total_calls), 1),
            "zero_path_leak_rate": 100 if path_leaks == 0 else 0,
            "blind_review_rounds": 0,
            "failed_calls_count": len(failed_calls), "failed_calls": failed_calls[:10],
            "coverage_complete": False, "aborted_stage": "batch_put",
            "not_run_workloads": not_run_w, "not_run_gates": list(gate_order),
            "workload_counts": {"planned": 3, "executed": 1, "passed": 0, "failed": 1, "not_applicable": 0, "not_run": 2},
            "workloads": workloads_log,
        }

    alias_map: Dict[str, str] = cap_put["data"]["alias_map"]
    tkt_prep_ok = True
    if is_tkt:
        t_sts: Dict[str, str] = role_ids.get("target_statuses") or {}
        for ot in role_ids.get("created_order") or []:
            cid = alias_map.get(f"${ot}")
            if not cid: continue
            pref = str(objects[ot].get("prefix") or "").upper()
            if pref == "SYS":
                rc_qs, qs = _call(["query", "--scope", test_scope, "--id", cid])
                q_items = (qs.get("data") or {}).get("items") or []
                if rc_qs != 0 or not q_items:
                    tkt_prep_ok = False
                    _record_fail("tkt_sys_query", ["query", "--scope", test_scope, "--id", cid], rc_qs, qs)
                    continue
                pa_cmd = ["put", "--scope", test_scope, "--id", cid, "--actor", "TrialApprover", "--expected-sha", q_items[0]["approval_sha256"], "--set", "pre_review_status=approved"]
                rc_pa, cap_pa = _call(pa_cmd)
                if rc_pa != 0:
                    tkt_prep_ok = False
                    _record_fail("tkt_sys_pre_approve", pa_cmd, rc_pa, cap_pa)
            if t_sts.get(ot, "open") == "done":
                if pref == "MSG":
                    mc = ["put", "--scope", test_scope, "--id", cid, "--actor", "AuthorAgent", "--set", "status=done"]
                    rc_m, cap_m = _call(mc)
                    if rc_m != 0:
                        tkt_prep_ok = False
                        _record_fail("tkt_msg_done", mc, rc_m, cap_m)
                else:
                    ic = ["put", "--scope", test_scope, "--id", cid, "--actor", "AuthorAgent", "--set", "status=in_progress"]
                    rc_i, cap_i = _call(ic)
                    if rc_i != 0:
                        tkt_prep_ok = False
                        _record_fail("tkt_in_progress", ic, rc_i, cap_i)
                    dcmd = ["put", "--scope", test_scope, "--id", cid, "--actor", "AuthorAgent", "--set", "status=done"]
                    if pref == "SYS":
                        dcmd += ["--set", "complete_l1=true", "--set", "finish_commit=1111111", "--append-body", "完成反馈：沙盘试车验收通过"]
                    rc_d, cap_d = _call(dcmd)
                    if rc_d != 0:
                        tkt_prep_ok = False
                        _record_fail("tkt_done", dcmd, rc_d, cap_d)
    else:
        tr_steps_map: Dict[str, List[str]] = role_ids.get("transition_steps") or {}
        for ot in role_ids.get("created_order") or []:
            cid = alias_map.get(f"${ot}")
            if not cid:
                continue
            for st_step in tr_steps_map.get(ot) or []:
                scmd = ["put", "--scope", test_scope, "--id", cid, "--actor", "AuthorAgent", "--set", f"status={st_step}"]
                rc_tr_s, cap_tr_s = _call(scmd)
                if rc_tr_s != 0:
                    tkt_prep_ok = False
                    _record_fail("card_status_advance", scmd, rc_tr_s, cap_tr_s)
                    break

    pkg_type = role_ids.get("package_type")
    pkg_id = alias_map.get(f"${pkg_type}") if pkg_type else None
    root_id = alias_map.get(f"${role_ids['root_type']}")
    down_id = alias_map.get(f"${role_ids['first_downstream_type']}")
    if not _attach_synthetic_slices_sidecars(_call, test_scope, scope_dir, sys_dir_name, objects, [(ot, alias_map.get(f"${ot}") or "") for ot in (role_ids.get("created_order") or [])], touch_stale=True):
        tkt_prep_ok = False
        _record_fail("attach_slices_sidecars", ["put", "--scope", test_scope, "--attach", "slices"], 2, {"error_code": "E_SLICE_SIDECAR_ATTACH_FAILED", "message": "试车伴生语义切片挂载失败"})

    # Workload 3: 2-round focused carried_pass blind review (BEFORE locking rev_g) + open_questions gate block + DEC archive
    rev_g = gate_order[0]
    rev_ga = ["--package", pkg_id] if (gates_by_id[rev_g].get("gate_scope") == "package" and pkg_id) else []
    rev2_ok = False
    rev2_state = "FAIL"
    rp1_cmd = ["gate", "--scope", test_scope, "--id", rev_g, "--mode", "review-pack", *rev_ga]
    rc_rp1, rp1 = _call(rp1_cmd)
    c_rp1 = [c["id"] for c in (rp1.get("data", {}).get("cards") or [])]
    if rc_rp1 != 0:
        _record_fail("w3_review_pack_1", rp1_cmd, rc_rp1, rp1)
    elif c_rp1:
        fc = c_rp1[0]
        rr1_cmd = ["gate", "--scope", test_scope, "--id", rev_g, "--mode", "record-review", "--actor", "BlindReviewer", "--payload", "-", *rev_ga]
        rc_rr1, cap_rr1 = _call(
            rr1_cmd,
            stdin_data=json.dumps({
                "pack_digest": rp1["data"]["pack_digest"], "reviewer": "BlindReviewer", "reviewer_ref": "forge-trial-certifier", "author": "AuthorAgent",
                "verdicts": {c["id"]: {"verdict": ("revise" if c["id"] == fc else "pass"), "note": (f"沙盘反例挑战 {c.get('object_type', i)} 要求补充边界条款" if c["id"] == fc else f"沙盘首轮核验 {c.get('object_type', i)}《{c.get('title', i)}》条款一致")} for i, c in enumerate(rp1.get("data", {}).get("cards") or [])},
            }, ensure_ascii=False),
        )
        r1_revise_ok = (rc_rr1 == 2 and cap_rr1.get("error_code") == "E_BLIND_REVIEW_REVISE") or (cap_rr1.get("data", {}).get("review_status") == "REVISE_REQUIRED")
        if not r1_revise_ok:
            _record_fail("w3_record_review_1", rr1_cmd, rc_rr1, cap_rr1)
        rp2_cmd = ["gate", "--scope", test_scope, "--id", rev_g, "--mode", "review-pack", "--focused", *rev_ga]
        rc_rp2, rp2 = _call(rp2_cmd)
        if rc_rp2 != 0:
            _record_fail("w3_review_pack_2", rp2_cmd, rc_rp2, rp2)
        unc2 = list(rp2.get("data", {}).get("uncarried_card_ids") or [])
        if r1_revise_ok and rc_rp2 == 0 and fc in unc2:
            v2 = {c["id"]: {"verdict": "pass", "note": f"沙盘次轮聚焦核验 {c.get('object_type', i)}《{c.get('title', i)}》返修闭环"} for i, c in enumerate(rp2.get("data", {}).get("cards") or []) if not c.get("carried_pass")}
            rr2_cmd = ["gate", "--scope", test_scope, "--id", rev_g, "--mode", "record-review", "--actor", "BlindReviewer", "--payload", "-", *rev_ga]
            rc_rr2, cap_rr2 = _call(
                rr2_cmd,
                stdin_data=json.dumps({"pack_digest": rp2["data"]["pack_digest"], "reviewer": "BlindReviewer", "reviewer_ref": "forge-trial-certifier", "author": "AuthorAgent", "verdicts": v2}, ensure_ascii=False),
            )
            rev2_ok = (rc_rr2 == 0)
            rev2_state = "PASS" if rev2_ok else "FAIL"
            if not rev2_ok:
                _record_fail("w3_record_review_2", rr2_cmd, rc_rr2, cap_rr2)
        elif r1_revise_ok and rc_rp2 == 0:
            _record_fail("w3_focused_uncarried", rp2_cmd, 2, {"error_code": "E_FOCUSED_MISSING_CARD", "message": f"次轮聚焦审阅包未包含待修卡片 {fc}"})
    else:
        rev2_ok = True
        rev2_state = "NOT_APPLICABLE"

    eff_autonomy = str(target_cfg.get("autonomy_level") or (target_cfg.get("review_policy") or {}).get("autonomy_level") or "").strip()
    non_sink_gids = {str(d) for g_it in gates_by_id.values() for d in (g_it.get("depends_on") or [])}
    sink_gids = {gid_k for gid_k in gates_by_id if gid_k not in non_sink_gids} or ({gate_order[-1]} if gate_order else set())

    def _is_enforced_h_gate(gid_cand: str) -> bool:
        gs_c = gates_by_id[gid_cand]
        if str(gs_c.get("question_policy") or "H") != "H":
            return False
        if gs_c.get("freeze_on_signoff") or gs_c.get("human_signoff_required") or gid_cand in sink_gids:
            return True
        exp_e = str(gs_c.get("enforcement") or "").strip()
        if exp_e in ("enforce", "warn_only"):
            return exp_e == "enforce"
        if eff_autonomy == "A1":
            return False
        return True

    h_gate = next((gid for gid in gate_order if _is_enforced_h_gate(gid)), gate_order[-1])
    q_tid = down_id or root_id
    assert q_tid is not None
    q_txt = f"[D->{h_gate}] 关键边界阈值是否包含等于号？ | 暂按闭区间推进建模" if h_gate != gate_order[0] else "关键边界阈值是否包含等于号？"
    w3_prep_ok = True
    oq_cmd = ["put", "--scope", test_scope, "--id", q_tid, "--set", f"open_questions={json.dumps([q_txt], ensure_ascii=False)}", "--actor", "AuthorAgent"]
    rc_oq, cap_oq = _call(oq_cmd)
    if rc_oq != 0:
        w3_prep_ok = False
        _record_fail("w3_put_question", oq_cmd, rc_oq, cap_oq)
    for gid in gate_order:
        if gid == h_gate:
            break
        gs = gates_by_id[gid]
        ga = ["--package", pkg_id] if (gs.get("gate_scope") == "package" and pkg_id) else []
        is_warn_mid = (not gs.get("freeze_on_signoff")) and (not gs.get("human_signoff_required")) and (gid not in sink_gids) and (
            str(gs.get("enforcement") or "").strip() == "warn_only"
            or (eff_autonomy == "A1" and str(gs.get("enforcement") or "").strip() != "enforce")
        )
        if is_warn_mid:
            pg_chk = ["gate", "--scope", test_scope, "--id", gid, "--mode", "check", *ga]
            rc_pg_chk, cap_pg_chk = _call(pg_chk)
            if rc_pg_chk != 0:
                w3_prep_ok = False
                _record_fail(f"w3_pre_{gid}_chk", pg_chk, rc_pg_chk, cap_pg_chk)
            continue
        pg_rp = ["gate", "--scope", test_scope, "--id", gid, "--mode", "review-pack", "--focused", *ga]
        rc_pg_rp, rp = _call(pg_rp)
        if rc_pg_rp != 0 or not rp.get("ok"):
            w3_prep_ok = False
            _record_fail(f"w3_pre_{gid}_rp", pg_rp, rc_pg_rp, rp)
        else:
            vmap_g = {c["id"]: {"verdict": "pass", "note": f"沙盘试车核验 {c.get('object_type', i)}《{c.get('title', i)}》条款与锚点一致"} for i, c in enumerate(rp.get("data", {}).get("cards") or []) if not c.get("carried_pass")}
            if vmap_g or not rp.get("data", {}).get("carried_pass_ids"):
                pg_rr = ["gate", "--scope", test_scope, "--id", gid, "--mode", "record-review", "--actor", "BlindReviewer", "--payload", "-", *ga]
                rc_pg_rr, cap_pg_rr = _call(pg_rr, stdin_data=json.dumps({"pack_digest": rp["data"]["pack_digest"], "reviewer": "BlindReviewer", "reviewer_ref": "forge-trial-certifier", "author": "AuthorAgent", "verdicts": vmap_g}, ensure_ascii=False))
                if rc_pg_rr != 0:
                    w3_prep_ok = False
                    _record_fail(f"w3_pre_{gid}_rr", pg_rr, rc_pg_rr, cap_pg_rr)
        if gs.get("human_signoff_required"):
            pg_hs = ["gate", "--scope", test_scope, "--id", gid, "--mode", "human-signoff", "--by", "TrialPM", "--note", "ok", *ga]
            rc_pg_hs, cap_pg_hs = _call(pg_hs)
            if rc_pg_hs != 0:
                w3_prep_ok = False
                _record_fail(f"w3_pre_{gid}_hs", pg_hs, rc_pg_hs, cap_pg_hs)

    ha = ["--package", pkg_id] if (gates_by_id[h_gate].get("gate_scope") == "package" and pkg_id) else []
    qb_cmd = ["gate", "--scope", test_scope, "--id", h_gate, "--mode", "check", *ha]
    rc_qb, cap_qb = _call(qb_cmd)
    q_blk_ok = (rc_qb != 0 and cap_qb.get("error_code") == "E_OPEN_QUESTIONS_BLOCKED")
    if not q_blk_ok:
        _record_fail("w3_question_block", qb_cmd, rc_qb, cap_qb)
    q_exp_args: List[str] = []
    if is_tkt:
        rc_qq, cap_qq = _call(["query", "--scope", test_scope, "--id", q_tid])
        qq_items = (cap_qq.get("data") or {}).get("items") or []
        if rc_qq == 0 and qq_items and qq_items[0].get("approval_sha256"):
            q_exp_args = ["--expected-sha", str(qq_items[0]["approval_sha256"])]
    qr_cmd = ["put", "--scope", test_scope, "--id", q_tid, *q_exp_args, "--resolve-question", "0", "--answer", "包含等于号，按闭区间执行校验", "--by", "TrialLead"]
    rc_qr, cap_qr = _call(qr_cmd)
    if rc_qr != 0:
        _record_fail("w3_resolve_question", qr_cmd, rc_qr, cap_qr)
    darch_cfg = ((target_cfg.get("layout") or {}).get("decision_archive") or {})
    d_sub_w3 = str(darch_cfg.get("subdir") or "decisions").strip("/")
    d_pfx_w3 = str(darch_cfg.get("prefix") or "DEC").strip()
    dec_dir = scope_dir / sys_dir_name / d_sub_w3
    dec_ok = dec_dir.is_dir() and any(dec_dir.glob(f"{d_pfx_w3}-*.md"))
    if not dec_ok:
        _record_fail("w3_dec_archive", qr_cmd, 2, {"error_code": "E_DEC_ARCHIVE_MISSING", "message": f"未生成外置 {d_pfx_w3}-*.md 决议记录"})
    w3_ok = q_blk_ok and rc_qr == 0 and dec_ok and rev2_ok and w3_prep_ok
    rev2_disp: Any = True if rev2_state == "PASS" else (False if rev2_state == "FAIL" else rev2_state)
    workloads_log.append({"name": "工况 3 · 疑问阻断、外置 DEC 归档与 2 轮聚焦盲审收敛", "status": "PASS" if w3_ok else "FAIL", "detail": f"阻断码={cap_qb.get('error_code')}，DEC-0001={dec_ok}，2轮聚焦盲审={rev2_disp}，草稿台接班={wb_checked}"})

    # Workload 2: Upstream #S0001 anchor edit -> STALE_UPSTREAM -> --touch-fresh
    if root_id and down_id and root_id != down_id:
        w2_calls_ok = True
        ed_cmd = ["put", "--scope", test_scope, "--id", root_id, "--replace-section", "## S0001 核心条款", "--section-content", "更新后的上游核心条款正文（触发局部子锚点复核）。"]
        rc_ed, cap_ed = _call(ed_cmd)
        if rc_ed != 0:
            w2_calls_ok = False
            _record_fail("w2_replace_section", ed_cmd, rc_ed, cap_ed)
        elif not _attach_synthetic_slices_sidecars(_call, test_scope, scope_dir, sys_dir_name, objects, [(role_ids["root_type"], root_id)], touch_stale=False):
            w2_calls_ok = False
            _record_fail("w2_refresh_slices", ["put", "--scope", test_scope, "--id", root_id, "--attach", "slices"], 2, {"error_code": "E_SLICE_SIDECAR_ATTACH_FAILED", "message": "上游正文更新后刷新语义切片失败"})
        st0_cmd = ["query", "--scope", test_scope, "--stale-only"]
        rc_cs0, cs0 = _call(st0_cmd)
        if rc_cs0 != 0:
            w2_calls_ok = False
            _record_fail("w2_query_stale0", st0_cmd, rc_cs0, cs0)
        stale_det = down_id in (cs0.get("data", {}).get("stale_cards") or {})
        for _ in range(3):
            rc_cs, cs = _call(st0_cmd)
            if rc_cs != 0:
                w2_calls_ok = False
                _record_fail("w2_query_stale_loop", st0_cmd, rc_cs, cs)
                break
            sids = list((cs.get("data", {}).get("stale_cards") or {}).keys())
            if not sids:
                break
            for sid in sids:
                tf_cmd = ["put", "--scope", test_scope, "--id", sid, "--touch-fresh"]
                rc_tf, cap_tf = _call(tf_cmd)
                if rc_tf != 0:
                    w2_calls_ok = False
                    _record_fail("w2_touch_fresh", tf_cmd, rc_tf, cap_tf)
        rc_csa, csa = _call(st0_cmd)
        if rc_csa != 0:
            w2_calls_ok = False
            _record_fail("w2_query_stale_after", st0_cmd, rc_csa, csa)
        stale_clr = (rc_csa == 0 and csa.get("data", {}).get("count") == 0)
        if w2_calls_ok and not (stale_det and stale_clr):
            _record_fail("w2_stale_assertion", st0_cmd, 2, {"error_code": "E_STALE_ASSERT_FAILED", "message": f"标脏={stale_det}, 清零={stale_clr}"})
        w2_ok = w2_calls_ok and stale_det and stale_clr
        workloads_log.append({"name": "工况 2 · 上游 #anchor 局部改动标脏与复核清零", "status": "PASS" if w2_ok else "FAIL", "detail": f"标脏 {down_id}={stale_det}，复核清零={stale_clr}"})
    else:
        workloads_log.append({"name": "工况 2 · 上游局部改动复核", "status": "NOT_APPLICABLE", "detail": "单层对象无上下游拓扑，跳过局部锚点标脏复核"})

    # Workload 1 completion: walk all gates to final freeze_on_signoff & verify freeze lock
    frozen_ok = cold_ok and tkt_prep_ok
    aborted_stage = ""
    not_run_gates: List[str] = []
    for g_idx, gid in enumerate(gate_order):
        gs = gates_by_id[gid]
        ga = ["--package", pkg_id] if (gs.get("gate_scope") == "package" and pkg_id) else []
        f_rp_cmd = ["gate", "--scope", test_scope, "--id", gid, "--mode", "review-pack", "--focused", *ga]
        rc_rp, rp = _call(f_rp_cmd)
        if rc_rp != 0:
            frozen_ok = False
            aborted_stage = f"w1_{gid}_rp"
            not_run_gates = list(gate_order[g_idx + 1 :])
            _record_fail(aborted_stage, f_rp_cmd, rc_rp, rp)
            break
        f_rr_cmd = ["gate", "--scope", test_scope, "--id", gid, "--mode", "record-review", "--actor", "BlindReviewer", "--payload", "-", *ga]
        rc_rr, cap_rr = _call(f_rr_cmd, stdin_data=json.dumps({"pack_digest": rp["data"]["pack_digest"], "reviewer": "BlindReviewer", "reviewer_ref": "forge-trial-certifier", "author": "AuthorAgent", "verdicts": {c["id"]: {"verdict": "pass", "note": f"沙盘终验核验 {c.get('object_type', i)}《{c.get('title', i)}》基线合规通过"} for i, c in enumerate(rp["data"]["cards"])}}, ensure_ascii=False))
        if rc_rr != 0:
            frozen_ok = False
            aborted_stage = f"w1_{gid}_rr"
            not_run_gates = list(gate_order[g_idx + 1 :])
            _record_fail(aborted_stage, f_rr_cmd, rc_rr, cap_rr)
            break
        if gs.get("human_signoff_required"):
            f_hs_cmd = ["gate", "--scope", test_scope, "--id", gid, "--mode", "human-signoff", "--by", "TrialApprover", "--note", "沙盘终验签批", *ga]
            rc_hs, cap_hs = _call(f_hs_cmd)
            if rc_hs != 0:
                frozen_ok = False
                aborted_stage = f"w1_{gid}_hs"
                not_run_gates = list(gate_order[g_idx + 1 :])
                _record_fail(aborted_stage, f_hs_cmd, rc_hs, cap_hs)
                break
            if gs.get("freeze_on_signoff"):
                fids = (cap_hs.get("data", {}).get("frozen_release") or {}).get("frozen_ids") or []
                if fids:
                    frz_cmd = ["put", "--scope", test_scope, "--id", fids[0], "--set", "title=非法篡改冻结卡"]
                    rc_m, cap_m = _call(frz_cmd)
                    if rc_m == 0 or cap_m.get("error_code") != "E_CARD_FROZEN":
                        frozen_ok = False
                        _record_fail("w1_freeze_lock", frz_cmd, rc_m, cap_m)
                fin_st_cmd = ["status", "--scope", test_scope, *ga]
                rc_sf, st_fin = _call(fin_st_cmd)
                if rc_sf != 0 or not (st_fin.get("position") or {}).get("all_gates_passed"):
                    frozen_ok = False
                    _record_fail("w1_final_status", fin_st_cmd, rc_sf, st_fin)

    # Optionaleval_buckets directory isolation guard (trial record --bucket induction vs scoring buckets)
    eb_dir = trial_data_dir / "eval_buckets"
    if eb_dir.is_dir() and not eb_dir.is_symlink():
        eb_ind_hashes: Set[str] = set()
        eb_ind_ids: Set[str] = set()
        eb_score_hashes: Set[str] = set()
        eb_score_ids: Set[str] = set()
        for b_name in ("induction", "validation", "adversarial", "long_tail"):
            bfp = eb_dir / f"{b_name}.jsonl"
            if not bfp.is_file() or bfp.is_symlink():
                continue
            for bln in bfp.read_text("utf-8", errors="ignore").splitlines():
                if not bln.strip():
                    continue
                bobj = json.loads(bln)
                b_sh = str(bobj.get("sample_sha16") or "").strip()
                b_id = str(bobj.get("item_id") or "").strip()
                if b_name == "induction":
                    if b_sh:
                        eb_ind_hashes.add(b_sh)
                    if b_id:
                        eb_ind_ids.add(b_id)
                else:
                    if b_sh:
                        eb_score_hashes.add(b_sh)
                    if b_id:
                        eb_score_ids.add(b_id)
        eb_leak = sorted((eb_ind_hashes & eb_score_hashes) | (eb_ind_ids & eb_score_ids))
        if eb_leak:
            raise KernelError(
                "E_INDUCTION_BUCKET_LEAK",
                f"四桶物理隔离违规：induction 归纳桶样本 {eb_leak[:3]} 混入认证计分桶（validation/adversarial/long_tail）",
                halt=True,
            )

    # Optional companion 4-Bucket Isolated Golden Replay (validation + adversarial + long_tail; induction strictly excluded)
    golden_replay_info: Optional[Dict[str, Any]] = None
    if golden_mf and (golden_mf.get("positive_batch") or golden_mf.get("negative_probes") or golden_mf.get("buckets")):
        buckets_map = golden_mf.get("buckets") if isinstance(golden_mf.get("buckets"), Mapping) else {}
        ind_b = buckets_map.get("induction") if isinstance(buckets_map.get("induction"), Mapping) else {}
        val_b = buckets_map.get("validation") if isinstance(buckets_map.get("validation"), Mapping) else {}
        adv_b = buckets_map.get("adversarial") if isinstance(buckets_map.get("adversarial"), Mapping) else {}
        lt_b = buckets_map.get("long_tail") if isinstance(buckets_map.get("long_tail"), Mapping) else {}
        if buckets_map and (not ind_b or ind_b.get("certify_scoring_forbidden") is not True):
            raise KernelError("E_INDUCTION_BUCKET_LEAK", "induction 归纳桶必须显式声明并保持 certify_scoring_forbidden=true，禁止进入 forge certify 计分", halt=True)

        pos_b = list(val_b.get("positive_batch") or golden_mf.get("positive_batch") or [])
        neg_list = list(adv_b.get("negative_probes") or golden_mf.get("negative_probes") or [])
        lt_list = list(lt_b.get("batch") or [])

        if buckets_map:
            ind_hashes = {
                str(x).strip()
                for x in [*(ind_b.get("sample_hashes") or []), *(ind_b.get("body_hashes") or [])]
                if str(x).strip()
            }
            ind_ids = {str(x).strip() for x in (ind_b.get("sample_ids") or []) if str(x).strip()}
            score_hashes: Set[str] = set()
            score_ids: Set[str] = set()
            for sb_obj in (val_b, adv_b, lt_b):
                score_hashes.update(str(x).strip() for x in (sb_obj.get("sample_hashes") or []) if str(x).strip())
                score_ids.update(str(x).strip() for x in (sb_obj.get("sample_ids") or []) if str(x).strip())
            for it_b in [*pos_b, *neg_list, *lt_list]:
                b_raw = str(it_b.get("body") or "")
                if b_raw:
                    score_hashes.add(sha256_16(b_raw))
                    if b_raw.strip():
                        score_hashes.add(sha256_16(b_raw.strip()))
            leaked_toks = sorted((ind_hashes & score_hashes) | (ind_ids & score_ids))
            if leaked_toks:
                raise KernelError(
                    "E_INDUCTION_BUCKET_LEAK",
                    f"四桶物理隔离违规：induction 归纳桶样本指纹或编号 {leaked_toks[:3]} 混入 forge certify 计分桶",
                    halt=True,
                )

        def _make_bucket_runner(b_tag: str) -> Tuple[Any, Path]:
            if not is_singleton:
                return _call, trial_data_dir
            b_vdir = trial_data_dir / "_singleton_buckets" / b_tag
            b_vdir.mkdir(parents=True, exist_ok=True)
            b_vmap = json.dumps({target_domain: str(b_vdir)})
            leak_needles.update({str(b_vdir), os.path.realpath(b_vdir)})

            def _bcall(b_args: List[str], stdin_data: str = "") -> Tuple[int, Dict[str, Any]]:
                nonlocal total_calls, param_fix_calls, deadlocks, path_leaks
                total_calls += 1
                env_b = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
                env_b.update({
                    "GEWU_CARTRIDGE_PATH": str(pkg_dir),
                    "GEWU_WORKSPACE_ROOT": str(b_vdir),
                    "GEWU_VOLUME_MAP": b_vmap,
                    "GEWU_EPHEMERAL_ROOT": str(b_vdir),
                    "GEWU_DEFER_COCKPIT_STAGE": "1",
                    "GEWU_CERTIFY_FAST_HOOK_CACHE": "1",
                })
                proc_b = subprocess.run([sys.executable, "-I", "-X", "utf8", *pc_args, str(cli_py), *b_args], input=stdin_data, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env_b, timeout=45, check=False)
                raw_b_out = proc_b.stdout.strip()
                for nd in leak_needles:
                    if nd and len(nd) > 3 and (nd in raw_b_out or nd in proc_b.stderr):
                        path_leaks += 1
                try:
                    cap_b = json.loads(raw_b_out)
                except json.JSONDecodeError:
                    deadlocks += 1
                    failed_calls.append({"stage": f"singleton_bucket_{b_tag}", "argv": list(b_args), "rc": proc_b.returncode, "error_code": "E_NON_JSON_STDOUT", "message": raw_b_out[:120]})
                    return 2, {"ok": False, "error_code": "E_NON_JSON_STDOUT"}
                if cap_b.get("status") == "GUARD: PARAM_FIX" or cap_b.get("guard") == "GUARD: PARAM_FIX":
                    param_fix_calls += 1
                return proc_b.returncode, cap_b

            return _bcall, b_vdir

        val_call, val_vdir = _make_bucket_runner("val")
        val_scope = "default" if is_singleton else f"{scope_prefix}-VAL"
        g_pos_ok = True
        g_amap: Dict[str, str] = dict(alias_map)
        if pos_b:
            rc_gp, cap_gp = val_call(["put", "--scope", val_scope, "--batch", "-", "--actor", "AuthorAgent"], stdin_data=json.dumps(pos_b, ensure_ascii=False))
            if rc_gp != 0:
                g_pos_ok = False
                _record_fail("golden_validation_batch", ["put", "--scope", val_scope, "--batch", "-"], rc_gp, cap_gp)
            else:
                g_amap = dict(cap_gp["data"]["alias_map"])
                g_tsts = golden_mf.get("target_statuses") or {}
                for p_it in pos_b:
                    p_ot = str(p_it.get("type") or "")
                    p_cid = g_amap.get(str(p_it.get("alias") or f"${p_ot}"))
                    t_st = str(g_tsts.get(p_ot) or "")
                    if p_cid and t_st and t_st != str((p_it.get("set") or {}).get("status") or ""):
                        rc_gs, cap_gs = val_call(["put", "--scope", val_scope, "--id", p_cid, "--actor", "AuthorAgent", "--set", f"status={t_st}"])
                        if rc_gs != 0:
                            g_pos_ok = False
                            _record_fail("golden_status_advance", ["put", "--scope", val_scope, "--id", p_cid], rc_gs, cap_gs)
                g_sroot = (val_vdir / f"{target_domain}-data") if is_singleton else (val_vdir / f"{target_domain}-data" / val_scope)
                _attach_synthetic_slices_sidecars(val_call, val_scope, g_sroot, sys_dir_name, objects, [(str(p_it.get("type") or ""), g_amap.get(str(p_it.get("alias") or f"${p_it.get('type') or ''}")) or "") for p_it in pos_b], touch_stale=True)
                g_pkg_ot = str(golden_mf.get("package_object") or pkg_type or "")
                g_pkg_id = g_amap.get(f"${g_pkg_ot}") if g_pkg_ot else None
                for gid_g in gate_order:
                    gs_g = gates_by_id[gid_g]
                    ga_g = ["--package", g_pkg_id] if (gs_g.get("gate_scope") == "package" and g_pkg_id) else []
                    rc_grp, cap_grp = val_call(["gate", "--scope", val_scope, "--id", gid_g, "--mode", "review-pack", *ga_g])
                    if rc_grp != 0:
                        g_pos_ok = False
                        _record_fail(f"golden_gate_{gid_g}", ["gate", "--scope", val_scope, "--id", gid_g, "--mode", "review-pack"], rc_grp, cap_grp)
                        break
                    v_g = {c["id"]: {"verdict": "pass", "note": "独立验证桶门禁重放核验通过"} for c in (cap_grp.get("data", {}).get("cards") or []) if not c.get("carried_pass")}
                    rc_grr, cap_grr = val_call(
                        ["gate", "--scope", val_scope, "--id", gid_g, "--mode", "record-review", "--actor", "BlindReviewer", "--payload", "-", *ga_g],
                        stdin_data=json.dumps({"pack_digest": cap_grp["data"]["pack_digest"], "reviewer": "BlindReviewer", "reviewer_ref": "golden-replay", "author": "AuthorAgent", "verdicts": v_g}, ensure_ascii=False),
                    )
                    if rc_grr != 0:
                        g_pos_ok = False
                        _record_fail(f"golden_gate_rr_{gid_g}", ["gate", "--scope", val_scope, "--id", gid_g, "--mode", "record-review"], rc_grr, cap_grr)
                        break
                    if gs_g.get("human_signoff_required") and gid_g != gate_order[-1]:
                        rc_ghs, cap_ghs = val_call(["gate", "--scope", val_scope, "--id", gid_g, "--mode", "human-signoff", "--by", "TrialApprover", "--note", "golden ok", *ga_g])
                        if rc_ghs != 0:
                            g_pos_ok = False
                            _record_fail(f"golden_gate_hs_{gid_g}", ["gate", "--scope", val_scope, "--id", gid_g, "--mode", "human-signoff"], rc_ghs, cap_ghs)
                            break

        neg_blocked = 0
        adv_call, _ = _make_bucket_runner("adv")
        adv_scope = "default" if is_singleton else f"{scope_prefix}-ADV"
        adv_amap: Dict[str, str] = dict(g_amap)
        if neg_list and pos_b:
            rc_ap, cap_ap = adv_call(["put", "--scope", adv_scope, "--batch", "-", "--actor", "AuthorAgent"], stdin_data=json.dumps(pos_b, ensure_ascii=False))
            if rc_ap == 0:
                adv_amap = dict(cap_ap["data"]["alias_map"])
            elif not is_singleton:
                adv_scope = val_scope
        elif not pos_b:
            adv_call = _call
            adv_scope = test_scope
        for np_item in neg_list:
            np_ot = str(np_item.get("object_type") or "")
            if np_ot not in objects:
                neg_blocked += 1
                continue
            raw_set = dict(np_item.get("template_set") or np_item.get("standalone_set") or {"title": "反例探针"})
            resolved_set: Dict[str, Any] = {}
            for sk, sv in raw_set.items():
                if isinstance(sv, list):
                    new_l: List[str] = []
                    for item_s in sv:
                        s_tok = str(item_s)
                        if s_tok.startswith("$"):
                            al_k, _, anc = s_tok.partition("#")
                            real_id = adv_amap.get(al_k) or alias_map.get(al_k) or ""
                            if real_id:
                                new_l.append(f"{real_id}#{anc}" if anc else real_id)
                        else:
                            new_l.append(s_tok)
                    resolved_set[sk] = new_l
                else:
                    resolved_set[sk] = sv
            sp_np = objects[np_ot]
            enums_np = sp_np.get("enums") or {}
            for rf_np in (sp_np.get("required_fields") or []):
                rfs = str(rf_np)
                if rfs in resolved_set or rfs in ("title", "status"):
                    continue
                if rfs in enums_np and enums_np[rfs]:
                    resolved_set[rfs] = str(enums_np[rfs][0])
                elif rfs == "upstream_ids":
                    ups_np = [str(u) for u in (sp_np.get("upstream_types") or [])]
                    uid_np = next((adv_amap.get(f"${u}") or alias_map.get(f"${u}") for u in ups_np if (adv_amap.get(f"${u}") or alias_map.get(f"${u}"))), root_id or "")
                    resolved_set[rfs] = [f"{uid_np}#S0001"] if uid_np else []
                elif rfs == "member_ids":
                    mid_np = down_id or root_id or ""
                    resolved_set[rfs] = [mid_np] if mid_np else []
                else:
                    resolved_set[rfs] = f"PROBE-{rfs.upper()}"
            np_batch = [{"type": np_ot, "set": resolved_set, "body": str(np_item.get("body") or "## S0001\n")}]
            rc_np, cap_np = adv_call(["put", "--scope", adv_scope, "--batch", "-", "--actor", "AuthorAgent"], stdin_data=json.dumps(np_batch, ensure_ascii=False))
            if rc_np != 0:
                neg_blocked += 1
            else:
                _record_fail(f"golden_negative_{np_item.get('name', np_ot)}", ["put", "--scope", adv_scope, "--batch", "-"], rc_np, {"error_code": "E_NEGATIVE_PROBE_UNBLOCKED", "message": f"反例探针未被 rules.star 拦截：{np_item.get('reason', '')}"})

        lt_ok = True
        lt_call, lt_vdir = _make_bucket_runner("ltail")
        lt_scope = "default" if is_singleton else f"{scope_prefix}-LTAIL"
        if lt_list:
            rc_lt, cap_lt = lt_call(["put", "--scope", lt_scope, "--batch", "-", "--actor", "AuthorAgent"], stdin_data=json.dumps(lt_list, ensure_ascii=False))
            if rc_lt != 0:
                lt_ok = False
                _record_fail("golden_long_tail_batch", ["put", "--scope", lt_scope, "--batch", "-"], rc_lt, cap_lt)
            else:
                lt_amap = dict(cap_lt["data"]["alias_map"])
                g_tsts = golden_mf.get("target_statuses") or {}
                for lt_it in lt_list:
                    lt_ot = str(lt_it.get("type") or "")
                    lt_cid = lt_amap.get(str(lt_it.get("alias") or f"${lt_ot}"))
                    t_st = str(g_tsts.get(lt_ot) or "")
                    if lt_cid and t_st and t_st != str((lt_it.get("set") or {}).get("status") or ""):
                        rc_ls, cap_ls = lt_call(["put", "--scope", lt_scope, "--id", lt_cid, "--actor", "AuthorAgent", "--set", f"status={t_st}"])
                        if rc_ls != 0:
                            lt_ok = False
                            _record_fail("golden_long_tail_status", ["put", "--scope", lt_scope, "--id", lt_cid], rc_ls, cap_ls)
                lt_sroot = (lt_vdir / f"{target_domain}-data") if is_singleton else (lt_vdir / f"{target_domain}-data" / lt_scope)
                _attach_synthetic_slices_sidecars(lt_call, lt_scope, lt_sroot, sys_dir_name, objects, [(str(lt_it.get("type") or ""), lt_amap.get(str(lt_it.get("alias") or f"${lt_it.get('type') or ''}")) or "") for lt_it in lt_list], touch_stale=True)
                lt_pkg_ot = str(golden_mf.get("package_object") or pkg_type or "")
                lt_pkg_id = lt_amap.get(f"${lt_pkg_ot}") if lt_pkg_ot else None
                term_gid_lt = gate_order[-1]
                term_ga_lt = ["--package", lt_pkg_id] if (gates_by_id[term_gid_lt].get("gate_scope") == "package" and lt_pkg_id) else []
                for mid_gid in gate_order[:-1]:
                    mid_gs = gates_by_id[mid_gid]
                    mid_ga = ["--package", lt_pkg_id] if (mid_gs.get("gate_scope") == "package" and lt_pkg_id) else []
                    is_warn_lt = (not mid_gs.get("freeze_on_signoff")) and (not mid_gs.get("human_signoff_required")) and (mid_gid not in sink_gids) and (
                        str(mid_gs.get("enforcement") or "").strip() == "warn_only"
                        or (eff_autonomy == "A1" and str(mid_gs.get("enforcement") or "").strip() != "enforce")
                    )
                    if is_warn_lt:
                        rc_mchk, cap_mchk = lt_call(["gate", "--scope", lt_scope, "--id", mid_gid, "--mode", "check", *mid_ga])
                        if rc_mchk != 0:
                            lt_ok = False
                            _record_fail(f"golden_lt_mid_{mid_gid}", ["gate", "--scope", lt_scope, "--id", mid_gid, "--mode", "check"], rc_mchk, cap_mchk)
                        continue
                    rc_mrp, cap_mrp = lt_call(["gate", "--scope", lt_scope, "--id", mid_gid, "--mode", "review-pack", *mid_ga])
                    if rc_mrp == 0:
                        v_m = {c["id"]: {"verdict": "pass", "note": "长尾批次过程门核验通过"} for c in (cap_mrp.get("data", {}).get("cards") or []) if not c.get("carried_pass")}
                        lt_call(
                            ["gate", "--scope", lt_scope, "--id", mid_gid, "--mode", "record-review", "--actor", "BlindReviewer", "--payload", "-", *mid_ga],
                            stdin_data=json.dumps({"pack_digest": cap_mrp["data"]["pack_digest"], "reviewer": "BlindReviewer", "reviewer_ref": "long-tail", "author": "AuthorAgent", "verdicts": v_m}, ensure_ascii=False),
                        )
                        if mid_gs.get("human_signoff_required"):
                            lt_call(["gate", "--scope", lt_scope, "--id", mid_gid, "--mode", "human-signoff", "--by", "TrialApprover", "--note", "lt ok", *mid_ga])
                rc_lt_chk, cap_lt_chk = lt_call(["gate", "--scope", lt_scope, "--id", term_gid_lt, "--mode", "check", *term_ga_lt])
                if rc_lt_chk == 0 or cap_lt_chk.get("error_code") != "E_OPEN_QUESTIONS_BLOCKED":
                    lt_ok = False
                    _record_fail("golden_long_tail_exit_block", ["gate", "--scope", lt_scope, "--id", term_gid_lt, "--mode", "check"], rc_lt_chk, cap_lt_chk)

        golden_all_ok = g_pos_ok and (neg_blocked == len(neg_list)) and lt_ok
        golden_replay_info = {
            "enabled": True,
            "passed": golden_all_ok,
            "four_bucket_isolated": bool(buckets_map),
            "induction_excluded_from_scoring": True,
            "validation_origin": str(val_b.get("validation_origin") or golden_mf.get("validation_origin") or ""),
            "statistical_holdout_verified": bool(val_b.get("statistical_holdout_verified") if "statistical_holdout_verified" in val_b else golden_mf.get("statistical_holdout_verified", False)),
            "positive_cards": len(pos_b),
            "negative_probes_total": len(neg_list),
            "negative_probes_blocked": neg_blocked,
            "long_tail_cards": len(lt_list),
            "long_tail_exit_blocked": lt_ok,
            "scopes": {
                "validation": ("_singleton_buckets/val:default" if is_singleton else val_scope),
                "adversarial": ("_singleton_buckets/adv:default" if is_singleton else adv_scope),
                "long_tail": (("_singleton_buckets/ltail:default" if is_singleton else lt_scope) if lt_list else ""),
            },
        }

    # Derive blind_review_rounds strictly from persisted gate state & real review execution (never hardcoded)
    gs_file = scope_dir / sys_dir_name / "state/gates.json"
    if gs_file.is_file() and not gs_file.is_symlink():
        try:
            gstate_obj = json.loads(gs_file.read_text("utf-8"))
            for rec in (gstate_obj.get("records") or {}).values():
                if not isinstance(rec, dict):
                    continue
                crounds = rec.get("card_rounds") or {}
                r_vals = [int(v) for v in crounds.values() if isinstance(v, (int, float))]
                if r_vals:
                    r_max = max(r_vals)
                    eff_r = (r_max + 1) if rec.get("review_status") == "PASS" else max(r_max + 1, 3)
                    if eff_r > max_review_rounds:
                        max_review_rounds = eff_r
                elif rec.get("review_status") == "ESCALATED":
                    max_review_rounds = max(max_review_rounds, 3)
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    if c_rp1 and not rev2_ok:
        max_review_rounds = max(max_review_rounds, 3)

    for gf in trial_data_dir.rglob("*"):
        if gf.is_file() and not gf.is_symlink() and gf.name != "trial-report.json":
            txt = gf.read_text("utf-8", errors="ignore")
            for nd in leak_needles:
                if nd and len(nd) > 3 and nd in txt: path_leaks += 1

    workloads_log.insert(0, {"name": "工况 1 · 全阶段门禁闯关、终门基线冻结与防篡改锁核验", "status": "PASS" if frozen_ok else "FAIL", "detail": f"共调命令 {total_calls} 次，终门冻结={frozen_ok}"})
    zdr = 100 if deadlocks == 0 else min(99, max(0, int((total_calls - deadlocks) * 100 // max(1, total_calls))))
    w_pass = sum(1 for w in workloads_log if w.get("status") == "PASS")
    w_fail = sum(1 for w in workloads_log if w.get("status") == "FAIL")
    w_na = sum(1 for w in workloads_log if w.get("status") == "NOT_APPLICABLE")
    w_nrun = sum(1 for w in workloads_log if w.get("status") == "NOT_RUN")
    fw_sha16 = ""
    mf_p = pkg_dir / "runtime/substrate-manifest.json"
    if mf_p.is_file() and not mf_p.is_symlink():
        try:
            mf_obj = json.loads(mf_p.read_text("utf-8"))
            if isinstance(mf_obj, dict) and isinstance(mf_obj.get("files"), dict):
                fw_sha16 = sha256_16(json.dumps(mf_obj["files"], ensure_ascii=False, sort_keys=True))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            fw_sha16 = ""
    return {
        "firmware_files_sha16": fw_sha16,
        "total_cli_calls": total_calls,
        "zero_deadlock_rate": zdr,
        "param_fix_rate": round(param_fix_calls * 100.0 / max(1, total_calls), 2),
        "zero_path_leak_rate": 100 if path_leaks == 0 else 0,
        "blind_review_rounds": max_review_rounds,
        "blind_review_status": rev2_state,
        "failed_calls_count": len(failed_calls),
        "failed_calls": failed_calls[:10],
        "coverage_complete": (not aborted_stage and not not_run_gates and w_nrun == 0),
        "aborted_stage": aborted_stage,
        "not_run_workloads": [w["name"] for w in workloads_log if w.get("status") == "NOT_RUN"],
        "not_run_gates": not_run_gates,
        "workload_counts": {"planned": len(workloads_log), "executed": w_pass + w_fail, "passed": w_pass, "failed": w_fail, "not_applicable": w_na, "not_run": w_nrun},
        "workloads": workloads_log,
        **({"golden_replay": golden_replay_info} if golden_replay_info is not None else {}),
    }

