"""GewuForge workshop release publishing, drift detection & substrate upgrade module (split from engine.py)."""
from __future__ import annotations
from contextlib import contextmanager, nullcontext
from dataclasses import replace as dc_replace
from datetime import datetime, timezone
import hashlib, importlib.util, json, os, re, secrets, shutil, stat, subprocess, sys, tempfile, threading, time, types, zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from kernel.codec import sha256_16
from kernel.cli import KernelRuntime, _check_vbase_path, resolve_volume_and_scope, sanitize_paths, verify_kernel_admin_if_initialized
from kernel.gates import GateEngine
from kernel.graph import COLD_STATUSES, CausalGraph
from kernel.schema import load_and_lint_domain as _rt_load_and_lint_domain
from kernel.store import IDStore, KernelError, assert_within_fence, atomic_write_text, file_lock, is_link_or_junction, scope_write_lock, utc_now_iso, verify_substrate_manifest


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

def _publish_self_in_lock(
    *,
    runtime: Any, opts: Dict[str, Any], signer: str, note: str,
    style_mod: Any, linter_mod: Any, forge_scope: str,
    store: IDStore, geng: GateEngine, scope_root: Path,
) -> Dict[str, Any]:
    forge_root = runtime.domain_root
    target_domain = "GewuForge"
    is_rehearsal = bool(str(opts.get("rehearsal") or "").strip())
    out_opt = opts.get("deploy_to") or opts.get("output_dir")
    eff_pack_only = bool(opts.get("pack_only")) or not out_opt
    if out_opt and is_rehearsal:
        p_opt = Path(str(out_opt))
        out_res = p_opt.resolve() if p_opt.is_absolute() else (runtime.workspace_root / p_opt).resolve()
        ws_real = runtime.workspace_root.resolve()
        if out_res == ws_real or ws_real in out_res.parents or out_res in ws_real.parents:
            raise KernelError("E_REHEARSAL_DEPLOY_FORBIDDEN", "演练模式禁止部署覆盖真实工作区", halt=True)

    forge_cfg, lint_rep = load_and_lint_domain(forge_root, require_full_cartridge=True)
    if not lint_rep.ok:
        raise KernelError("E_PUBLISH_LINT_FAILED", "母机发布前静态复检未通过：" + "; ".join(lint_rep.errors))
    tlint = linter_mod.lint_domain_tools_and_hooks(forge_root, run_help_probe=False)
    if not tlint["ok"]:
        raise KernelError("E_TOOL_LINT_FAILED", "母机发布前盒外工具 AST 复检未通过：" + "; ".join(tlint["errors"]))

    store.check_strict_root_clean()
    cards = store.scan_cards()
    mof_card = _pick_active_mof(cards, target_domain, sandbox_id="self")
    rep_file = scope_root / "S10-system/state/self-trial-report.json"
    tr_data: Dict[str, Any] = {}
    if rep_file.is_file() and not rep_file.is_symlink():
        try:
            parsed = json.loads(rep_file.read_text("utf-8"))
            if isinstance(parsed, dict):
                tr_data = parsed
        except (OSError, json.JSONDecodeError):
            tr_data = {}
    tr_ok = bool(tr_data.get("certified")) and str(tr_data.get("mode") or "") == "self" and str(tr_data.get("target_domain") or "") == target_domain
    if mof_card is None or not tr_ok or mof_card.status not in ("certified", "released", "frozen") or str(mof_card.meta.get("active_sandbox") or "") != "self":
        raise KernelError("E_TRIAL_NOT_CERTIFIED", "母机 GewuForge 尚未通过 forge trial --self 自举认证，禁止越门禁定版发布", recovery=["forge", "trial", "--self"])
    if not is_rehearsal and str(tr_data.get("self_scenario") or "") != "release":
        raise KernelError(
            "E_SELF_TRIAL_SCENARIO_INSUFFICIENT",
            "正式签批定版母机须先通过完整 release 回归试车（forge trial --self --self-scenario release），禁止以 smoke 快速试车替代正式定版认证",
            recovery=["forge", "trial", "--self", "--self-scenario", "release"],
        )
    fbp_pub = str(mof_card.meta.get("frozen_by_package") or "").strip()
    if fbp_pub and fbp_pub != "GATE-G04":
        raise KernelError("E_CARD_FROZEN", f"议案卡片 {mof_card.id} 已被外部交付包 '{fbp_pub}' 冻结", blame_ids=[mof_card.id])

    cg_forge = CausalGraph(store.cfg, cards)
    for req_gid in ("G01", "G02", "G03"):
        if req_gid in geng.gates_by_id:
            gchk = geng.check_gate_full(req_gid, cards, cg_forge, run_hooks=True, _memo={})
            if not gchk.get("passed"):
                raise KernelError(str(gchk.get("error_code") or "E_FORGE_GATE_UNPASSED"), f"母机工程卷前置门禁 {req_gid} 未通过：{gchk.get('reason') or req_gid}")

    cur_sha, cur_sub_ver, _ = _compute_forge_self_sha16(forge_root)
    rep_sha = str(tr_data.get("candidate_sha16") or "").strip().lower()
    rep_ver = str(tr_data.get("substrate_version") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{16}", rep_sha) or rep_sha != cur_sha or (rep_ver and rep_ver != cur_sub_ver):
        raise KernelError("E_CANDIDATE_DRIFT", f"母机源码树在 trial --self 后发生变更（认证指纹={rep_sha or 'missing'}，当前指纹={cur_sha}），请重新执行 forge trial --self", recovery=["forge", "trial", "--self"])

    exp_sha = str(opts.get("expected_sha") or "").strip().lower()
    if not exp_sha:
        raise KernelError("E_EXPECTED_SHA_REQUIRED", f"母机自发布须传入 16 位 --expected-sha {cur_sha}", input_required=True)
    if not re.fullmatch(r"[0-9a-f]{16}", exp_sha) or exp_sha != cur_sha:
        raise KernelError("E_VERSION_MISMATCH", f"母机签批指纹不匹配（期望 {cur_sha}，实际传入 {exp_sha}）", input_required=True)

    rel_ver = _next_release_ver(scope_root, target_domain, None if is_rehearsal else runtime.workspace_root)
    rel_link = f"- 定版发行 ({rel_ver})：[[G04-releases/{rel_ver}/README]]"
    new_mof_body = mof_card.body.rstrip() + f"\n{rel_link}\n" if f"G04-releases/{rel_ver}/README" not in mof_card.body else mof_card.body
    new_mof_body = _format_and_assert_markdown(style_mod, new_mof_body, f"G02-mof/{mof_card.id}.md")

    rel_root = scope_root / "G04-releases"
    rel_root.mkdir(parents=True, exist_ok=True)
    rel_dir = rel_root / rel_ver
    pub_dir = scope_root / "G05-publish"
    pub_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"{target_domain}-{rel_ver}.zip"
    zip_path = pub_dir / zip_name
    if rel_dir.exists() or zip_path.exists():
        raise KernelError("E_RELEASE_EXISTS", f"发行版本 {rel_ver} 目录或归档包 {zip_name} 已存在，拒绝覆盖历史发行件", halt=True)

    stage_rel = Path(tempfile.mkdtemp(prefix=f".rel-{rel_ver}-", dir=str(rel_root)))
    fd_z, tmp_zip_str = tempfile.mkstemp(prefix=f".{zip_name}-", suffix=".tmp", dir=str(pub_dir))
    os.close(fd_z)
    tmp_zip_out = Path(tmp_zip_str)
    try:
        stg_dom = stage_rel / target_domain
        shutil.copytree(forge_root, stg_dom, ignore=_ignore_cleanroom, symlinks=True)
        if (stg_dom / "RELEASE-MANIFEST.json").exists():
            (stg_dom / "RELEASE-MANIFEST.json").unlink()
        _assert_no_symlinks_in_tree(stg_dom, f"定版候选 {rel_ver}/{target_domain}")
        _, _, _, pending_pub_k = _verify_forge_self_kernel_parity(forge_root)
        if pending_pub_k:
            inject_sealed_runtime(forge_root / "substrate", stg_dom, forge_cfg)
        verify_substrate_manifest(stg_dom)
        rt_manifest = json.loads((stg_dom / "runtime/substrate-manifest.json").read_text("utf-8-sig"))
        for rfp in (stg_dom / "runtime").rglob("*"):
            if rfp.is_file() and not rfp.is_symlink():
                os.chmod(rfp, 0o644)
        launcher_p = stg_dom / "gewu"
        _write_stage_text(launcher_p, DOMAIN_LAUNCHER_STUB, mode=0o755)
        probe = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", *_pycache_args(runtime.workspace_root / ".runtime" / "pycache"), str(stg_dom / "runtime/kernel/cli.py"), "capabilities"],
            env={**{k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_")) and k not in ("GEWU_VOLUME_MAP", "GEWU_MOUNTS_FILE")}, "GEWU_CARTRIDGE_PATH": str(stg_dom), "GEWU_WORKSPACE_ROOT": str(stage_rel)},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
        )
        if probe.returncode != 0:
            raise KernelError("E_PUBLISH_SMOKE_FAILED", f"母机定版包独立自检 capabilities 失败：{probe.stdout or probe.stderr}")

        rel_files_sha16: Dict[str, str] = {
            fp.relative_to(stg_dom).as_posix(): sha256_16(fp.read_bytes())
            for fp in sorted(stg_dom.rglob("*")) if fp.is_file() and not fp.is_symlink()
        }
        rel_manifest: Dict[str, Any] = {
            "schema": "gewu.release-manifest/v2",
            "domain_id": target_domain,
            "cli_alias": forge_cfg["cli_alias"],
            "version": rel_ver,
            "substrate_version": rt_manifest["substrate_version"],
            "candidate_sha256_16": cur_sha,
            "hash_bits": 64,
            "signed_by": signer,
            "note": note,
            "released_at": utc_now_iso(),
            "files": rel_files_sha16,
        }
        _write_stage_text(stage_rel / "RELEASE-MANIFEST.json", json.dumps(rel_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        pack_sha16 = sha256_16(json.dumps(rel_files_sha16, ensure_ascii=False, sort_keys=True))
        rel_readme = (
            f"# {target_domain} 正式发行说明（{rel_ver}）\n\n"
            f"> [!abstract] 由 `{signer}` 核对母机 L3 自举候选指纹 `{cur_sha}` 签批定版的净室母机发行包（包指纹：`{pack_sha16}`）。\n\n"
            "## 1. 发行清单与兼容性\n\n"
            f"- 域名与别名：`{target_domain}`（`./gewu.command {forge_cfg['cli_alias']} ...`）\n"
            f"- 微内核版本：`v{rt_manifest['substrate_version']}`（母本与运行固件统一 16 位哈希锁定）\n"
            f"- 受控对象：{', '.join(f'`{k}`' for k in forge_cfg['objects'].keys())}\n"
            f"- 阶段门禁：{' -> '.join(f'`{g}`' for g in lint_rep.gate_order)}\n"
            f"- 签批备注：{note}\n"
        )
        _write_stage_text(stage_rel / "README.md", _format_and_assert_markdown(style_mod, rel_readme, f"G04-releases/{rel_ver}/README.md"))
        with zipfile.ZipFile(tmp_zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(stage_rel / "README.md", "README.md")
            zf.write(stage_rel / "RELEASE-MANIFEST.json", "RELEASE-MANIFEST.json")
            for fp in sorted(stg_dom.rglob("*")):
                if fp.is_file() and not fp.is_symlink():
                    zf.write(fp, f"{target_domain}/{fp.relative_to(stg_dom).as_posix()}")
        _rename_with_retry(stage_rel, rel_dir)
        try:
            _place_file_no_overwrite(tmp_zip_out, zip_path)
        except BaseException:
            if rel_dir.exists():
                shutil.rmtree(rel_dir, ignore_errors=True)
            raise
    finally:
        if stage_rel.exists():
            shutil.rmtree(stage_rel, ignore_errors=True)
        if tmp_zip_out.exists():
            try:
                tmp_zip_out.unlink()
            except OSError:
                pass

    zip_sha16 = sha256_16(zip_path.read_bytes())
    if fbp_pub == "GATE-G04":
        geng.reopen_revision("G04", by=signer, note=f"publish {rel_ver}")
    pre_pub_cards = store.scan_cards()
    store.put_batch([{"id": mof_card.id, "type": "mof", "set": {"status": "released", "latest_release": rel_ver}, "body": new_mof_body}], actor=signer)
    frozen_rel_info = _sync_workshop_gate(geng, store, "G04", actor=signer, passed=True, signoff=True, note=note, pre_cards=pre_pub_cards, mutated_ids={mof_card.id})
    _sync_workshop_gate(geng, store, "G05", actor=signer, passed=True)
    _refresh_forge_index(style_mod, scope_root, target_domain, store)
    return {
        "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "publish",
        "data": {
            "mode": "self", "target_domain": target_domain, "cli_alias": forge_cfg["cli_alias"], "version": rel_ver,
            "mof_id": mof_card.id, "substrate_version": rt_manifest["substrate_version"],
            "candidate_sha256_16": cur_sha, "sealed_firmware_files": len(rt_manifest["files"]),
            "release_files": len(rel_files_sha16), "zip_file": f"vol://GewuForge/{forge_scope}/G05-publish/{zip_name}",
            "zip_sha256_16": zip_sha16, "deployed": False, "pack_only": eff_pack_only, "signed_by": signer,
            **({"frozen_release": frozen_rel_info} if frozen_rel_info else {}),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已签批定版母机 {target_domain} {rel_ver} 并产出正式台账 G04-releases/{rel_ver} 与净室包 G05-publish/{zip_name}（指纹={zip_sha16}）",
            "orbit_next": [f"./gewu.command forge publish --bundle workspace --with-domains GewuForge --by {signer}"],
        },
    }


def _load_release_manifest_from_zip(zip_path: Path) -> Optional[Dict[str, Any]]:
    if not zip_path.is_file() or zip_path.is_symlink() or not zipfile.is_zipfile(zip_path):
        return None
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            if "RELEASE-MANIFEST.json" not in zf.namelist():
                return None
            zi = zf.getinfo("RELEASE-MANIFEST.json")
            if zi.file_size > 10 * 1024 * 1024:
                return None
            mf = json.loads(zf.read(zi).decode("utf-8-sig"))
            return mf if isinstance(mf, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
        return None


def _resolve_latest_release_manifest(
    ws_root: Path,
    target_domain: str,
    *,
    forge_root: Optional[Path] = None,
    rehearsal: str = "",
) -> Tuple[Optional[Dict[str, Any]], str, str]:
    """Return (manifest_dict, version_str, source_label) for target_domain's latest release."""
    has_space = (ws_root / "GewuSpace").is_dir() and not (ws_root / "GewuSpace").is_symlink()
    pkg_rel = "GewuSpace/packages" if has_space else "packages"
    forge_vdir = _resolve_configured_vbase(ws_root, "GewuForge") / "GewuForge-data"
    if forge_root is not None and (forge_root / "workshop/forge_objects.py").is_file():
        fobj_mod = _forge_objects_module(forge_root)
        reh_zips, formal_zips = fobj_mod.find_domain_publish_zips(forge_vdir, target_domain, rehearsal=rehearsal)
        for cand_list in (reh_zips, formal_zips):
            if not cand_list:
                continue
            for zp in reversed(cand_list):
                m_v = re.fullmatch(rf"{re.escape(target_domain)}-(v\d+)\.zip", zp.name)
                if not m_v:
                    continue
                led_p = zp.parent.parent / "G04-releases" / m_v.group(1) / "RELEASE-MANIFEST.json"
                if led_p.is_file() and not led_p.is_symlink():
                    try:
                        mf = json.loads(led_p.read_text("utf-8-sig"))
                        if isinstance(mf, dict):
                            return mf, str(mf.get("version") or m_v.group(1)), f"G04-releases/{m_v.group(1)}"
                    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                        pass
            zp_last = cand_list[-1]
            mf_z = _load_release_manifest_from_zip(zp_last)
            if mf_z is not None:
                return mf_z, str(mf_z.get("version") or ""), zp_last.name
    reg_p = ws_root / pkg_rel / "registry.json"
    if reg_p.is_file() and not reg_p.is_symlink():
        try:
            reg = json.loads(reg_p.read_text("utf-8-sig"))
            ent = (reg.get("domains") or {}).get(target_domain) if isinstance(reg, dict) else None
            if isinstance(ent, dict):
                az = str(ent.get("archived_zip") or "").strip()
                if az:
                    zp_a = ws_root / az
                    mf_a = _load_release_manifest_from_zip(zp_a)
                    if mf_a is not None:
                        return mf_a, str(mf_a.get("version") or ent.get("version") or ""), az
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
    arch_dir = ws_root / pkg_rel / "archive"
    if arch_dir.is_dir() and not arch_dir.is_symlink():
        def _vk(p: Path) -> Tuple[int, str]:
            m = re.fullmatch(rf"{re.escape(target_domain)}-v(\d+)\.zip", p.name)
            return (int(m.group(1)) if m else -1, p.name)
        cands_a = sorted((p for p in arch_dir.glob(f"{target_domain}-v*.zip") if p.is_file() and not p.is_symlink() and _vk(p)[0] >= 1), key=_vk)
        if cands_a:
            mf_a2 = _load_release_manifest_from_zip(cands_a[-1])
            if mf_a2 is not None:
                return mf_a2, str(mf_a2.get("version") or ""), f"{pkg_rel}/archive/{cands_a[-1].name}"
    return None, "", ""


def detect_online_release_drift(
    ws_root: Path,
    target_domain: str,
    *,
    release_manifest: Optional[Mapping[str, Any]] = None,
    release_version: str = "",
    release_source: str = "",
    forge_root: Optional[Path] = None,
    rehearsal: str = "",
) -> Dict[str, Any]:
    """Compare live workspace `<ws>/<target_domain>/` against its latest sealed RELEASE-MANIFEST.json."""
    dom_dir = ws_root / target_domain
    if not dom_dir.is_dir() or dom_dir.is_symlink():
        return {
            "domain_id": target_domain,
            "online_exists": False,
            "has_release": bool(release_manifest is not None),
            "release_version": release_version,
            "release_source": release_source,
            "in_sync": True,
            "modified": [],
            "added": [],
            "deleted": [],
            "runtime_changed": [],
            "total_changes": 0,
            "sample_changes": [],
        }

    eff_mf = dict(release_manifest) if release_manifest is not None else None
    eff_ver = release_version
    eff_src = release_source
    if eff_mf is None:
        eff_mf, eff_ver, eff_src = _resolve_latest_release_manifest(
            ws_root, target_domain, forge_root=forge_root, rehearsal=rehearsal
        )
    else:
        eff_ver = eff_ver or str(eff_mf.get("version") or "")

    if eff_mf is None:
        return {
            "domain_id": target_domain,
            "online_exists": True,
            "has_release": False,
            "release_version": "",
            "release_source": "",
            "in_sync": False,
            "modified": [],
            "added": ["<尚无历史定版 release>"],
            "deleted": [],
            "runtime_changed": [],
            "total_changes": 1,
            "sample_changes": ["A:<尚无历史定版 release>"],
        }

    fmap = eff_mf.get("files") if isinstance(eff_mf.get("files"), Mapping) else {}
    modified: List[str] = []
    added: List[str] = []
    deleted: List[str] = []
    runtime_changed: List[str] = []
    checked_rels: Set[str] = set()

    for rel_k, exp_sha in sorted(fmap.items()):
        rel_str = str(rel_k)
        if rel_str == "runtime/substrate-manifest.json":
            # Compare actual runtime/kernel/*.py files instead of substrate-manifest.json injected_at timestamp
            checked_rels.add(rel_str)
            continue
        if rel_str.startswith("usecases/") and rel_str.endswith(".md"):
            checked_rels.add(rel_str)
            continue
        p_obj = PurePosixPath(rel_str)
        if p_obj.is_absolute() or ".." in p_obj.parts or "\\" in rel_str:
            continue
        checked_rels.add(rel_str)
        fp = dom_dir.joinpath(*p_obj.parts)
        is_rt = rel_str.startswith("runtime/")
        if not fp.is_file() or fp.is_symlink():
            (runtime_changed if is_rt else deleted).append(rel_str)
            continue
        if sha256_16(fp.read_bytes()) != str(exp_sha)[:16]:
            (runtime_changed if is_rt else modified).append(rel_str)

    for fp in sorted(dom_dir.rglob("*")):
        rel = fp.relative_to(dom_dir)
        if (
            not fp.is_file()
            or fp.is_symlink()
            or any(pt in _CLEANROOM_SKIP_NAMES or pt.startswith(".") for pt in rel.parts)
            or fp.name.endswith((".pyc", ".pyo"))
        ):
            continue
        rp = rel.as_posix()
        if rp in ("RELEASE-MANIFEST.json", "runtime/substrate-manifest.json"):
            continue
        if rp.startswith("usecases/") and rp.endswith(".md"):
            continue
        if rp not in checked_rels:
            if rp.startswith("runtime/"):
                runtime_changed.append(rp)
            else:
                added.append(rp)

    total_changes = len(modified) + len(added) + len(deleted) + len(runtime_changed)
    sample = (
        [f"M:{x}" for x in modified]
        + [f"A:{x}" for x in added]
        + [f"D:{x}" for x in deleted]
        + [f"RT:{x}" for x in runtime_changed]
    )[:8]
    return {
        "domain_id": target_domain,
        "online_exists": True,
        "has_release": True,
        "release_version": eff_ver,
        "release_source": eff_src,
        "in_sync": total_changes == 0,
        "modified": modified,
        "added": added,
        "deleted": deleted,
        "runtime_changed": runtime_changed,
        "total_changes": total_changes,
        "sample_changes": sample,
    }


def _collect_clean_domain_non_runtime_hashes(dom_dir: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not dom_dir.is_dir() or dom_dir.is_symlink():
        return out
    for fp in sorted(dom_dir.rglob("*")):
        rel = fp.relative_to(dom_dir)
        if (
            not fp.is_file()
            or fp.is_symlink()
            or any(pt in _CLEANROOM_SKIP_NAMES or pt.startswith(".") for pt in rel.parts)
            or fp.name.endswith((".pyc", ".pyo"))
        ):
            continue
        rp = rel.as_posix()
        if rp == "RELEASE-MANIFEST.json" or rp.startswith("runtime/") or (rp.startswith("usecases/") and rp.endswith(".md")):
            continue
        out[rp] = sha256_16(fp.read_bytes())
    return out


def _online_differs_from_pkg(online_dir: Path, pkg_dir: Path) -> bool:
    return _collect_clean_domain_non_runtime_hashes(online_dir) != _collect_clean_domain_non_runtime_hashes(pkg_dir)


def _build_online_drift_error(
    drifted_list: Sequence[Mapping[str, Any]],
    *,
    is_workspace_bundle: bool,
    with_domains_csv: str = "",
    target_domain: str = "",
) -> KernelError:
    parts: List[str] = []
    for d in drifted_list:
        did = str(d.get("domain_id") or "")
        rver = str(d.get("release_version") or "无历史定版")
        cnt = int(d.get("total_changes") or 0)
        samp = ", ".join(str(x) for x in (d.get("sample_changes") or [])[:4])
        parts.append(f"{did}（release={rver}，线上差异 {cnt} 项：{samp}）")
    if is_workspace_bundle:
        base_cmd = f"./gewu.command forge publish --bundle workspace{f' --with-domains {with_domains_csv}' if with_domains_csv else ''}"
        opt_a = f"{base_cmd} --adopt-online --by <签批人> --note \"采用线上版本重新打包发布\""
        opt_b = f"{base_cmd} --use-release --by <签批人> --note \"沿用已有定版 release\""
        msg = (
            f"检测到线上业务域与已封存 release 不一致，暂停打包待人类决定：{'；'.join(parts)}。"
            f"请选择：A) 采用线上版本先认证打包新 release 再打空间包（追加 --adopt-online，或 --adopt-domains <域名>）；"
            f"B) 沿用已有定版 release、忽略线上未封存改动（追加 --use-release）。"
        )
        rec = ["forge", "publish", "--bundle", "workspace", *(["--with-domains", with_domains_csv] if with_domains_csv else []), "--adopt-online"]
    else:
        opt_a = f"./gewu.command forge publish --target {target_domain} --adopt-online --by <签批人> --note \"采用线上版本认证封存\""
        opt_b = f"./gewu.command forge publish --target {target_domain} --expected-sha <沙盘指纹> --use-release --by <签批人> --note \"忽略线上改动按沙盘发布\""
        msg = (
            f"检测到线上域 {target_domain} 存在未封存改动且与当前待发布沙盘不一致，暂停发布以防误覆盖：{'；'.join(parts)}。"
            f"请选择：A) 采用线上版本重新认证并打包新 release（追加 --adopt-online）；"
            f"B) 确认放弃线上未封存改动并按当前沙盘发布（追加 --use-release）。"
        )
        rec = ["forge", "publish", "--target", target_domain, "--adopt-online"]
    return KernelError(
        "E_ONLINE_RELEASE_DRIFT",
        msg,
        input_required=True,
        recovery=rec,
        extra={
            "drifted_domains": [dict(x) for x in drifted_list],
            "choices": [
                {"key": "A", "label": "采用线上版本并认证打包新 release", "flag": "--adopt-online", "command": opt_a},
                {"key": "B", "label": "沿用已有定版 release / 当前沙盘（忽略线上改动）", "flag": "--use-release", "command": opt_b},
            ],
        },
    )


def _adopt_online_and_publish_domain(
    *,
    runtime: Any,
    target_domain: str,
    signer: str,
    note: str,
    style_mod: Any,
    linter_mod: Any,
    opts: Mapping[str, Any],
    pack_only: bool = False,
) -> Dict[str, Any]:
    """Run controlled from-online -> certify -> publish pipeline for a domain adopted from live workspace."""
    reh_val = opts.get("rehearsal")
    if target_domain == "GewuForge":
        _, _, _, pending_k_upg = _verify_forge_self_kernel_parity(runtime.domain_root)
        if pending_k_upg:
            raise KernelError(
                "E_KERNEL_SIGNOFF_REQUIRED",
                "检测到母机微内核源码（substrate/kernel）相对 runtime/kernel 存在变更；按治理红线须先由人类亲自批签 SYS 工单，再执行 forge certify --self --self-scenario release 与 forge publish --self",
                input_required=True,
                recovery=["forge", "certify", "--self", "--self-scenario", "release"],
            )
        fsc_s = _forge_scope_for_target("GewuForge", None, runtime=runtime, rehearsal=reh_val)
        st_s, ge_s, sr_s = _open_forge_volume(runtime, fsc_s, reh_val)
        with _workshop_lock(sr_s):
            self_scen = "smoke" if str(reh_val or "").strip() else "release"
            tr_s = _trial_self_in_lock(
                runtime=runtime,
                opts={"self": True, "self_scenario": self_scen, "rehearsal": reh_val, "actor": signer},
                forge_scope=fsc_s,
                actor=signer,
                style_mod=style_mod,
                linter_mod=linter_mod,
                store=st_s,
                geng=ge_s,
                scope_root=sr_s,
            )
            new_sha_s = str((tr_s.get("data") or {}).get("candidate_sha16") or "")
            res_ps = _publish_self_in_lock(
                runtime=runtime,
                opts={"self": True, "expected_sha": new_sha_s, "pack_only": True, "rehearsal": reh_val},
                signer=signer,
                note=note,
                style_mod=style_mod,
                linter_mod=linter_mod,
                forge_scope=fsc_s,
                store=st_s,
                geng=ge_s,
                scope_root=sr_s,
            )
            _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
                sr_s, fsc_s, title="GewuForge 母机自举工程", target_domain="GewuForge",
                cli_alias="forge", target_kind="forge_self", project_status="released",
                latest_release=str((res_ps.get("data") or {}).get("version") or ""), actor=signer, rehearsal=reh_val,
            )
            return res_ps

    sub_scope = opts.get("scope") if str(opts.get("bundle") or "domain") != "workspace" else None
    draft_opts: Dict[str, Any] = {
        "target": target_domain,
        "from_online": True,
        "actor": signer,
        **({"scope": sub_scope} if sub_scope else {}),
        **({"rehearsal": reh_val} if reh_val else {}),
        **({"alias": opts["alias"]} if opts.get("alias") and str(opts.get("bundle") or "domain") != "workspace" else {}),
    }
    dr_res = _cmd_draft_from_online(runtime=runtime, opts=draft_opts, stdin_text="", target_domain=target_domain)
    sb_id = str((dr_res.get("data") or {}).get("sandbox_id") or "")
    fsc = str(dr_res.get("scope") or _forge_scope_for_target(target_domain, sub_scope, runtime=runtime, rehearsal=reh_val))
    st, ge, sr = _open_forge_volume(runtime, fsc, reh_val)
    with _workshop_lock(sr):
        tr_res = _trial_in_lock(
            runtime=runtime,
            opts={"target": target_domain, "sandbox": sb_id, **({"rehearsal": reh_val} if reh_val else {})},
            target_domain=target_domain,
            tmode="certify",
            forge_scope=fsc,
            actor=signer,
            style_mod=style_mod,
            linter_mod=linter_mod,
            store=st,
            geng=ge,
            scope_root=sr,
        )
        tr_d = tr_res.get("data") or {}
        if not tr_d.get("certified"):
            raise KernelError(
                "E_TRIAL_NOT_CERTIFIED",
                f"采用线上版本 {target_domain} 进行出厂认证未通过（sandbox={sb_id}），已中止打包发布",
                recovery=["forge", "certify", "--target", target_domain, "--scope", fsc],
                extra={"certify_data": tr_d},
            )
        new_sha = str(tr_d.get("candidate_sha16") or "")
        explicit_exp = str(opts.get("expected_sha") or "").strip().lower() if str(opts.get("bundle") or "domain") != "workspace" else ""
        if explicit_exp and explicit_exp != new_sha:
            raise KernelError("E_VERSION_MISMATCH", f"线上版本认证后候选指纹为 {new_sha}，与传入 --expected-sha {explicit_exp} 不一致", input_required=True)
        pub_opts: Dict[str, Any] = {
            **dict(opts),
            "target": target_domain,
            "bundle": "domain",
            "sandbox": sb_id,
            "expected_sha": new_sha,
            "use_release": True,
            "pack_only": bool(pack_only or opts.get("pack_only")),
        }
        pub_opts.pop("adopt_online", None)
        pub_opts.pop("adopt_domains", None)
        if str(opts.get("bundle") or "domain") == "workspace":
            pub_opts.pop("deploy_to", None)
            pub_opts.pop("output_dir", None)
        res_pb = _publish_in_lock(
            runtime=runtime,
            opts=pub_opts,
            signer=signer,
            note=note,
            style_mod=style_mod,
            linter_mod=linter_mod,
            target_domain=target_domain,
            forge_scope=fsc,
            store=st,
            geng=ge,
            scope_root=sr,
        )
        _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            sr, fsc, target_domain=target_domain,
            cli_alias=str((res_pb.get("data") or {}).get("cli_alias") or ""),
            target_kind="domain", project_status="released",
            latest_release=str((res_pb.get("data") or {}).get("version") or ""), actor=signer, rehearsal=reh_val,
        )
        return res_pb


def _cmd_publish_check_drift(*, runtime: Any, opts: Mapping[str, Any]) -> Dict[str, Any]:
    ws_root = runtime.workspace_root
    reh_tok = str(opts.get("rehearsal") or "").strip()
    targets: List[str] = []
    if str(opts.get("with_domains") or "").strip():
        targets = [d.strip() for d in str(opts["with_domains"]).split(",") if d.strip()]
    elif str(opts.get("target") or "").strip():
        targets = [str(opts["target"]).strip()]
    else:
        skip_d = {"GewuSpace", "GewuWeb", "GewuTrack", "wstools", "ObPack", "volumes", "packages", "packs", "vendor", "instances", "build", "dist", "logs", "backups"}
        for ch in sorted(ws_root.iterdir()):
            if ch.is_dir() and not ch.is_symlink() and not ch.name.startswith(".") and ch.name not in skip_d:
                if (ch / "DOMAIN.md").is_file() or (ch / "domain.yaml").is_file():
                    targets.append(ch.name)
    reports = [
        detect_online_release_drift(ws_root, dm, forge_root=runtime.domain_root, rehearsal=reh_tok)
        for dm in targets
    ]
    drifted = [r for r in reports if not r["in_sync"]]
    orbit_next: List[str] = []
    if drifted:
        csv_d = ",".join(r["domain_id"] for r in drifted)
        orbit_next.append(f"./gewu.command forge publish --target {drifted[0]['domain_id']} --adopt-online --by <签批人> --note \"采用线上版本认证封存\"")
        orbit_next.append(f"./gewu.command forge publish --bundle workspace --with-domains {csv_d} --adopt-online --by <签批人> --note \"采用线上版本打包空间包\"")
    return {
        "ok": True,
        "guard": "QA_GATE",
        "domain": "GewuForge",
        "scope": "workspace",
        "action": "publish:check-drift",
        "data": {
            "checked_domains": targets,
            "all_in_sync": len(drifted) == 0,
            "drifted_count": len(drifted),
            "drifted_domains": [r["domain_id"] for r in drifted],
            "reports": reports,
        },
        "capsule": {
            "tag": "[QA_GATE]",
            "summary": (
                f"线上域与已封存 release 全部一致（已检查 {len(reports)} 个域）"
                if not drifted
                else f"检出 {len(drifted)}/{len(reports)} 个线上域存在未封存改动：{', '.join(r['domain_id'] for r in drifted)}（打包或发布时将提醒由人类选择 --adopt-online 或 --use-release）"
            ),
            "orbit_next": orbit_next,
        },
    }


def _deploy_published_self_all(
    *,
    runtime: Any,
    scope_root: Path,
    res_ps: Dict[str, Any],
) -> Dict[str, Any]:
    ws_root = runtime.workspace_root.resolve()
    pdata = res_ps.get("data") or {}
    rel_ver = str(pdata.get("version") or "").strip()
    rel_dir = scope_root / "G04-releases" / rel_ver
    zip_path = scope_root / "G05-publish" / f"GewuForge-{rel_ver}.zip"
    if not rel_ver or not rel_dir.is_dir() or not zip_path.is_file():
        raise KernelError("E_DEPLOY_SOURCE_MISSING", f"未找到母机定版产物 G04-releases/{rel_ver} 或 GewuForge-{rel_ver}.zip", halt=True)
    cm_mod = None
    cm_p = ws_root / "GewuSpace/tools/_common.py"
    if cm_p.is_file() and not cm_p.is_symlink():
        cm_mod = _load_local_module("forge_self_deploy_common", cm_p)
    gpkg = next((p for p in (ws_root / "GewuSpace/tools/gewu_pkg", ws_root / "wstools/gewu_pkg") if p.is_file() and not p.is_symlink()), None)
    if gpkg is None or not (ws_root / "gewu").is_file():
        raise KernelError("E_PKG_TOOL_MISSING", "当前工作区缺少 gewu 网关或 gewu_pkg，无法执行 --all 全域部署", halt=True)
    dep_env = {
        k: v for k, v in os.environ.items()
        if k not in ("OPENCODE", "CLAUDECODE", "AI_AGENT", "AGENT", "GEMINI_CLI", "GEWU_ACTOR", "GEWU_BADGE", "GEWU_VOLUME_MAP")
        and not k.startswith(("PYTHON", "DYLD_", "LD_", "OPENCODE_", "CLAUDE_", "CODEX_", "CURSOR_", "ANTIGRAVITY_", "WINDSURF_", "TRAE_", "CLINE_", "ROO_CODE_", "GEMINI_CLI_", "COPILOT_AGENT_", "GH_COPILOT_", "AIDER_", "OPENHANDS_", "QODER_", "LINGMA_", "QWEN_CODE_", "CODEBUDDY_", "COMATE_", "KIMI_CLI_", "KIMI_CODE_", "KIMI_AGENT", "DEEPSEEK_CLI_", "DEEPSEEK_AGENT", "CODEGEEX_", "AUTOGLM_", "CODEARTS_", "CATPAW_", "IFLYCODE_"))
    }
    supports_direct_rel = "--archive-zip" in gpkg.read_text("utf-8", errors="ignore")
    pkg_cmd = [
        sys.executable, "-I", "-X", "utf8", *_pycache_args(ws_root / ".runtime" / "pycache"),
        str(gpkg), "update", "GewuForge",
        *([str(rel_dir), "--archive-zip", str(zip_path)] if supports_direct_rel else [str(zip_path)]),
        "--by", "User",
    ]
    p_dep = subprocess.run(pkg_cmd, cwd=str(ws_root), env=dep_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, check=False)
    if p_dep.returncode != 0:
        raise KernelError("E_DEPLOY_FAILED", f"调用 gewu_pkg update GewuForge 部署失败：{p_dep.stdout or p_dep.stderr}", halt=True)

    other_doms: List[str] = []
    reg_p = ws_root / "GewuSpace/packages/registry.json"
    if reg_p.is_file() and not reg_p.is_symlink():
        try:
            reg_obj = json.loads(reg_p.read_text("utf-8-sig"))
            for did, dent in sorted((reg_obj.get("domains") or {}).items()):
                if did != "GewuForge" and isinstance(dent, dict) and str(dent.get("status") or "active") == "active" and (ws_root / did / "DOMAIN.md").is_file():
                    other_doms.append(did)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass
    for ch in sorted(ws_root.iterdir()):
        if ch.is_dir() and not ch.is_symlink() and ch.name not in ("GewuForge", "GewuSpace", *other_doms) and (ch / "DOMAIN.md").is_file() and (ch / "runtime/substrate-manifest.json").is_file():
            other_doms.append(ch.name)

    # SEC-5: Pre-verify existing controlled-asset seals BEFORE upgrading or resealing any online domain
    if cm_mod is not None and hasattr(cm_mod, "verify_domain_controlled_assets"):
        for did in other_doms:
            ddir = ws_root / did
            seal_f = ws_root / "GewuSpace/packages/seals" / f"{did}.json"
            if ddir.is_dir() and not ddir.is_symlink() and seal_f.is_file() and not seal_f.is_symlink():
                da_err = cm_mod.verify_domain_controlled_assets(ws_root, ddir, did)
                if da_err is not None:
                    raise KernelError(
                        da_err[0],
                        f"全域升级前检测到线上域 '{did}' 既有受控资产封条已漂移，已熔断阻断升级以防重签洗白：{da_err[2]}",
                        halt=True,
                        extra={"domain": did, "tampered_files": da_err[1]},
                    )

    upgraded_doms: List[str] = []
    for did in other_doms:
        cmd_upgrade_substrate(runtime=runtime, argv=["--target", did, "--sync-catalog-tools"])
        upgraded_doms.append(did)

    sealed_doms: List[str] = []
    if cm_mod is not None and hasattr(cm_mod, "write_domain_assets_seal") and (ws_root / "GewuSpace/packages/seals").is_dir():
        for did in ["GewuForge", *upgraded_doms]:
            ddir = ws_root / did
            if ddir.is_dir() and not ddir.is_symlink():
                cm_mod.write_domain_assets_seal(ws_root, ddir, did)
                sealed_doms.append(did)

    pdata["deployed"] = True
    pdata["pack_only"] = False
    pdata["upgraded_domains"] = upgraded_doms
    pdata["sealed_domains"] = sealed_doms
    cap = res_ps.get("capsule")
    if isinstance(cap, dict):
        cap["summary"] = (
            f"已签批定版并上线母机 GewuForge {rel_ver}，原子升级 {len(upgraded_doms)} 个在线域微内核固件并重封 {len(sealed_doms)} 个域受控基线"
        )
        cap["orbit_next"] = ["./gewu.command forge audit --strict --no-report", "./gewu.command space doctor"]
    return res_ps


def cmd_publish(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    allowed = {"--target", "--alias", "--scope", "--sandbox", "--self", "--all", "--all-domains", "--expected-sha", "--by", "--note", "--output-dir", "--deploy-to", "--pack-only", "--bundle", "--with-domains", "--space-name", "--require-sealed", "--adopt-online", "--adopt-domains", "--use-release", "--check-drift", "--rehearsal", "--compact", "--trace", "-h", "--help"}
    opts = _parse_opts(argv, allowed, "publish")
    if opts.get("help") or opts.get("h"):
        return {"ok": True, "command": "publish", "allowed_flags": sorted(allowed)}
    if opts.get("check_drift"):
        return _cmd_publish_check_drift(runtime=runtime, opts=opts)

    bundle_kind = str(opts.get("bundle") or "domain").strip()
    signer = str(opts.get("by") or "").strip()
    note = str(opts.get("note") or "签批定版发布").strip()
    if not signer:
        raise KernelError("E_PUBLISH_SIGNOFF_REQUIRED", "定版发布属于人类签批门禁（G04），请通过 --expected-sha <候选指纹> --by <签批人> --note \"<授权指令>\" 签批", input_required=True)
    verify_kernel_admin_if_initialized(runtime.workspace_root, ipc_mode=bool(getattr(runtime, "_ipc_mode", False)), domain_root=runtime.domain_root)

    if opts.get("adopt_online") and opts.get("use_release"):
        raise KernelError("E_CONFLICTING_FLAGS", "--adopt-online 与 --use-release 互斥，请择一指定")

    style_mod = _style_module(runtime.domain_root)
    linter_mod = _tool_linter_module(runtime.domain_root)

    if bundle_kind == "workspace":
        forge_scope_wb = _forge_scope_for_target("WorkspaceBundle", opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
        _, _, scope_root_wb = _open_forge_volume(runtime, forge_scope_wb, opts.get("rehearsal"))
        with _workshop_lock(scope_root_wb):
            res_wb = _publish_workspace_bundle(runtime=runtime, opts=opts, signer=signer, note=note, forge_scope=forge_scope_wb, scope_root=scope_root_wb)
            _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
                scope_root_wb, forge_scope_wb, title="WorkspaceBundle 工作区整包发行", target_domain="WorkspaceBundle",
                target_kind="workspace_bundle", project_status="released",
                latest_release=str((res_wb.get("data") or {}).get("version") or ""), actor=signer, rehearsal=opts.get("rehearsal"),
            )
            return res_wb

    if opts.get("self"):
        raw_t = str(opts.get("target") or "").strip()
        if raw_t and raw_t != "GewuForge":
            raise KernelError("E_INVALID_TARGET", f"publish --self 仅用于母机 GewuForge 自举定版，禁止同时指定 --target {raw_t}")
        forge_scope_s = _forge_scope_for_target("GewuForge", opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
        store_s, geng_s, scope_root_s = _open_forge_volume(runtime, forge_scope_s, opts.get("rehearsal"))
        fobj_mod = _forge_objects_module(runtime.domain_root)
        with _workshop_lock(scope_root_s):
            res_ps = _publish_self_in_lock(
                runtime=runtime, opts=opts, signer=signer, note=note,
                style_mod=style_mod, linter_mod=linter_mod, forge_scope=forge_scope_s,
                store=store_s, geng=geng_s, scope_root=scope_root_s,
            )
            fobj_mod.sync_forge_scope_meta(
                scope_root_s, forge_scope_s, title="GewuForge 母机自举工程", target_domain="GewuForge",
                cli_alias="forge", target_kind="forge_self", project_status="released",
                latest_release=str((res_ps.get("data") or {}).get("version") or ""), actor=signer, rehearsal=opts.get("rehearsal"),
            )
        if (opts.get("all") or opts.get("all_domains")) and not opts.get("pack_only") and not bool(str(opts.get("rehearsal") or "").strip()):
            res_ps = _deploy_published_self_all(runtime=runtime, scope_root=scope_root_s, res_ps=res_ps)
        return res_ps

    target_domain = str(opts.get("target") or "").strip()
    if target_domain == "GewuSpace":
        import types
        return _space_lifecycle_module(runtime.domain_root).publish_space(
            runtime=runtime, engine_mod=types.SimpleNamespace(**globals()), opts=opts, signer=signer, note=note,
        )
    if not target_domain or not re.fullmatch(r"[A-Z][A-Za-z0-9_-]{2,40}", target_domain):
        raise KernelError("E_MISSING_TARGET", "publish 须通过 --target 指定合法大驼峰域名或 GewuSpace（母机自发布请用 --self）")
    if target_domain == "GewuForge":
        raise KernelError("E_FORBIDDEN_TARGET", "母机 GewuForge 禁止走普通业务域沙盘发布通道，请先执行 forge certify --self 再使用 forge publish --self", recovery=["forge", "certify", "--self"])
    if opts.get("adopt_online"):
        drift_pre = detect_online_release_drift(
            runtime.workspace_root, target_domain, forge_root=runtime.domain_root, rehearsal=str(opts.get("rehearsal") or "")
        )
        res_ad = _adopt_online_and_publish_domain(
            runtime=runtime,
            target_domain=target_domain,
            signer=signer,
            note=note,
            style_mod=style_mod,
            linter_mod=linter_mod,
            opts=opts,
            pack_only=bool(opts.get("pack_only")),
        )
        res_ad["data"]["adopted_online"] = True
        res_ad["data"]["drift_before_adopt"] = drift_pre
        return res_ad
    forge_scope = _forge_scope_for_target(target_domain, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    store, geng, scope_root = _open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
    with _workshop_lock(scope_root):
        res_pb = _publish_in_lock(
            runtime=runtime, opts=opts, signer=signer, note=note,
            style_mod=style_mod, linter_mod=linter_mod, target_domain=target_domain,
            forge_scope=forge_scope, store=store, geng=geng, scope_root=scope_root,
        )
        _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, target_domain=target_domain,
            cli_alias=str((res_pb.get("data") or {}).get("cli_alias") or ""),
            target_kind="domain", project_status="released",
            latest_release=str((res_pb.get("data") or {}).get("version") or ""), actor=signer, rehearsal=opts.get("rehearsal"),
        )
        return res_pb


def _publish_in_lock(
    *,
    runtime: Any, opts: Dict[str, Any], signer: str, note: str,
    style_mod: Any, linter_mod: Any, target_domain: str,
    forge_scope: str, store: IDStore, geng: GateEngine, scope_root: Path,
) -> Dict[str, Any]:
    sb_id = _latest_sandbox_id(scope_root, opts.get("sandbox"))
    _assert_scope_single_target(store, scope_root, target_domain, skip_sandbox=sb_id)
    sb_dir = _resolve_sandbox_dir(scope_root, sb_id)
    pkg_dir = sb_dir / "domain_pkg"
    tr_file = sb_dir / "trial_data/trial-report.json"
    if not (pkg_dir / "DOMAIN.md").is_file() and not (pkg_dir / "domain.yaml").is_file():
        raise KernelError("E_DRAFT_NOT_FOUND", f"沙盘 G03-sandbox/{sb_id}/domain_pkg 未找到契约文件，请先执行 forge draft", recovery=["forge", "draft", "--target", target_domain])
    _assert_no_symlinks_in_tree(pkg_dir, f"沙盘 G03-sandbox/{sb_id}/domain_pkg")

    is_rehearsal = bool(str(opts.get("rehearsal") or "").strip())
    out_opt = opts.get("deploy_to") or opts.get("output_dir")
    eff_pack_only = bool(opts.get("pack_only")) or (is_rehearsal and not out_opt)
    out_parent_resolved: Optional[Path] = None
    if not eff_pack_only:
        if out_opt:
            p_opt = Path(str(out_opt))
            out_parent_resolved = p_opt.resolve() if p_opt.is_absolute() else (runtime.workspace_root / p_opt).resolve()
        else:
            out_parent_resolved = runtime.workspace_root.resolve()
        if is_rehearsal:
            ws_real = runtime.workspace_root.resolve()
            if out_parent_resolved == ws_real or ws_real in out_parent_resolved.parents or out_parent_resolved in ws_real.parents:
                raise KernelError(
                    "E_REHEARSAL_DEPLOY_FORBIDDEN",
                    "演练模式（--rehearsal）禁止部署或覆盖真实工作区目录；请省略 --deploy-to（默认仅在演练卷内打包）或指向工作区外独立目录",
                    halt=True,
                )

    target_cfg, lint_report = load_and_lint_domain(pkg_dir, require_full_cartridge=True)
    if not lint_report.ok:
        raise KernelError("E_PUBLISH_LINT_FAILED", "发布前静态复检未通过：" + "; ".join(lint_report.errors))
    store.check_strict_root_clean()
    cards = store.scan_cards()
    mof_card = _pick_active_mof(cards, target_domain, sandbox_id=sb_id)
    _assert_target_binding(target_domain, target_cfg, explicit_alias=opts.get("alias"), mof_card=mof_card, context=f"发布沙盘 G03-sandbox/{sb_id}")

    substrate_dir = runtime.domain_root / "substrate"
    cur_sha, cur_sub_ver, _ = _compute_candidate_sha16(pkg_dir, substrate_dir)
    tr_data: Dict[str, Any] = {}
    if tr_file.is_file() and not tr_file.is_symlink():
        try:
            parsed_tr = json.loads(tr_file.read_text("utf-8"))
            if isinstance(parsed_tr, dict): tr_data = parsed_tr
        except (OSError, json.JSONDecodeError):
            tr_data = {}
    tr_ok = (
        bool(tr_data.get("certified"))
        and str(tr_data.get("sandbox_id") or "") == sb_id
        and str(tr_data.get("target_domain") or target_domain) == target_domain
    )
    if mof_card is None or not tr_ok or mof_card.status not in ("certified", "released", "frozen") or str(mof_card.meta.get("active_sandbox") or "") != sb_id:
        raise KernelError("E_TRIAL_NOT_CERTIFIED", f"目标域 {target_domain} 尚未在活跃沙盘 {sb_id} 通过 forge certify 出厂认证，禁止越门禁定版发布", recovery=["forge", "certify", "--target", target_domain])
    fbp_pub = str(mof_card.meta.get("frozen_by_package") or "").strip()
    if fbp_pub and fbp_pub != "GATE-G04":
        raise KernelError("E_CARD_FROZEN", f"议案卡片 {mof_card.id} 已被外部交付包 '{fbp_pub}' 冻结，须先执行 reopen-revision 解冻后再发布", blame_ids=[mof_card.id])
    _verify_sandbox_provenance(scope_root, sb_dir, sb_id, target_domain)

    cg_forge = CausalGraph(store.cfg, cards)
    for req_gid in ("G01", "G02", "G03"):
        if req_gid in geng.gates_by_id:
            gchk = geng.check_gate_full(req_gid, cards, cg_forge, run_hooks=True, _memo={})
            if not gchk.get("passed"):
                raise KernelError(
                    str(gchk.get("error_code") or "E_FORGE_GATE_UNPASSED"),
                    f"母机工程卷前置门禁 {req_gid} 未通过或已失效，禁止越门禁定版发布：{gchk.get('reason') or req_gid}",
                    blame_ids=list(gchk.get("blame_ids") or []),
                    recovery=["forge", "certify", "--target", target_domain, "--scope", forge_scope],
                )

    rep_sha = str(tr_data.get("candidate_sha16") or "").strip().lower()
    rep_ver = str(tr_data.get("substrate_version") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{16}", rep_sha) or rep_sha != cur_sha or (rep_ver and rep_ver != cur_sub_ver):
        raise KernelError(
            "E_CANDIDATE_DRIFT",
            f"目标域 {target_domain} 沙盘 {sb_id} 包内容或微内核母本在出厂认证后发生变更（认证指纹={rep_sha or 'missing'}，当前指纹={cur_sha}），禁止未重新认证定版发布",
            recovery=["forge", "certify", "--target", target_domain],
        )

    exp_sha = str(opts.get("expected_sha") or "").strip().lower()
    if not exp_sha:
        raise KernelError("E_EXPECTED_SHA_REQUIRED", f"定版发布须由人类核对出厂认证候选指纹后传入 16 位 --expected-sha {cur_sha}", input_required=True)
    if not re.fullmatch(r"[0-9a-f]{16}", exp_sha) or exp_sha != cur_sha:
        raise KernelError("E_VERSION_MISMATCH", f"定版发布 16 位候选签批指纹不匹配（期望 {cur_sha}，实际传入 {exp_sha}）", input_required=True)

    tlint = linter_mod.lint_domain_tools_and_hooks(pkg_dir, run_help_probe=False)
    if not tlint["ok"]:
        raise KernelError("E_TOOL_LINT_FAILED", "发布前工具 AST 复检未通过：" + "; ".join(tlint["errors"]))
    _assert_naming_clarity(runtime, pkg_dir, context=f"发布沙盘 G03-sandbox/{sb_id}")

    # M-W7: Verify sandbox runtime/ matches trial-certified kernel hashes and reuse it directly without re-injecting drifted substrate
    verify_substrate_manifest(pkg_dir)
    sb_rt_mf = json.loads((pkg_dir / "runtime/substrate-manifest.json").read_text("utf-8"))
    sb_kmap: Dict[str, str] = {}
    for p in sorted((pkg_dir / "runtime").rglob("*")):
        rrel = p.relative_to(pkg_dir / "runtime")
        if "__pycache__" in rrel.parts or p.is_dir() or rrel.as_posix() == "substrate-manifest.json":
            continue
        if p.is_symlink() or not rrel.as_posix().startswith("kernel/") or p.suffix != ".py":
            raise KernelError("E_FIRMWARE_TAMPERED", f"沙盘 runtime/ 禁止符号链接或非授权文件：{rrel.as_posix()}", halt=True)
        sb_kmap[rrel.as_posix()[len("kernel/") :]] = sha256_16(p.read_bytes())
    sub_kmap: Dict[str, str] = {}
    for p in sorted((substrate_dir / "kernel").rglob("*")):
        rrel = p.relative_to(substrate_dir / "kernel")
        if "__pycache__" in rrel.parts or p.is_dir():
            continue
        if p.is_symlink() or p.suffix != ".py":
            raise KernelError("E_FIRMWARE_TAMPERED", f"substrate/kernel/ 禁止符号链接或非 .py 文件：{rrel.as_posix()}", halt=True)
        sub_kmap[rrel.as_posix()] = sha256_16(p.read_bytes())
    if not sb_kmap or sb_kmap != sub_kmap or str(sb_rt_mf.get("substrate_version") or "") != cur_sub_ver:
        raise KernelError(
            "E_CANDIDATE_DRIFT",
            f"沙盘 {sb_id} 内封存微内核与认证母本哈希不一致，请重新执行 forge certify 认证",
            recovery=["forge", "certify", "--target", target_domain],
        )

    # R4-01: Pre-validate plain directory deploy target BEFORE creating G04-releases/vN or G05-publish/*.zip
    if not eff_pack_only:
        pre_out_parent = out_parent_resolved if out_parent_resolved is not None else runtime.workspace_root.resolve()
        if (
            not bool(opts.get("use_release"))
            and pre_out_parent == runtime.workspace_root.resolve()
            and (runtime.workspace_root / target_domain).is_dir()
            and not (runtime.workspace_root / target_domain).is_symlink()
        ):
            live_drift = detect_online_release_drift(
                runtime.workspace_root,
                target_domain,
                forge_root=runtime.domain_root,
                rehearsal=str(opts.get("rehearsal") or ""),
            )
            if (
                live_drift.get("online_exists")
                and live_drift.get("has_release")
                and not live_drift.get("in_sync")
                and _online_differs_from_pkg(runtime.workspace_root / target_domain, pkg_dir)
            ):
                raise _build_online_drift_error([live_drift], is_workspace_bundle=False, target_domain=target_domain)
        pre_gpkg = next((p for p in (pre_out_parent / "GewuSpace/tools/gewu_pkg", pre_out_parent / "wstools/gewu_pkg", pre_out_parent / "gewu_pkg") if p.is_file()), pre_out_parent / "GewuSpace/tools/gewu_pkg")
        if not (pre_gpkg.is_file() and (pre_out_parent / "gewu").is_file()):
            _precheck_plain_deploy_target(pre_out_parent, target_domain, pkg_dir)

    rel_ver = _next_release_ver(scope_root, target_domain, out_parent_resolved if not eff_pack_only else None)
    rel_link = f"- 定版发行 ({rel_ver})：[[G04-releases/{rel_ver}/README]]"
    new_mof_body = mof_card.body.rstrip() + f"\n{rel_link}\n" if f"G04-releases/{rel_ver}/README" not in mof_card.body else mof_card.body
    new_mof_body = _format_and_assert_markdown(style_mod, new_mof_body, f"G02-mof/{mof_card.id}.md")
    if "G04" in geng.gates_by_id:
        sim_cards = dict(cards)
        sim_cards[mof_card.id] = dc_replace(
            mof_card,
            status="released",
            body=new_mof_body,
            body_sha256=sha256_16(new_mof_body),
            meta={**mof_card.meta, "status": "released", "latest_release": rel_ver, "frozen_by_package": ""},
        )
        # Allow the soon-to-be-created G04-releases/<rel_ver>/README auxiliary stem during G3 pre-check
        g3_memo: Dict[str, Any] = {
            "__tmap__": {**{cr.id: cr.id for cr in sim_cards.values()}, **{Path(cr.rel_path).stem: cr.id for cr in sim_cards.values()}},
            "__aux__": {*store.aux_markdown_stems(), f"G04-releases/{rel_ver}/README", "README"},
        }
        g3_pre = geng.evaluate_stage1("G04", sim_cards, CausalGraph(store.cfg, sim_cards), run_hooks=True, _visited={"G01", "G02", "G03"}, _memo=g3_memo)
        if not g3_pre.get("ok"):
            raise KernelError(
                str(g3_pre.get("error_code") or "E_FORGE_GATE_UNPASSED"),
                f"母机工程卷 G04 定版门禁预检未通过：{g3_pre.get('failed_rule') or 'G04'}",
                blame_ids=list(g3_pre.get("blame_ids") or []),
            )
    rel_root = scope_root / "G04-releases"
    rel_root.mkdir(parents=True, exist_ok=True)
    rel_dir = rel_root / rel_ver
    pub_dir = scope_root / "G05-publish"
    pub_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"{target_domain}-{rel_ver}.zip"
    zip_path = pub_dir / zip_name
    if rel_dir.exists() or zip_path.exists():
        raise KernelError("E_RELEASE_EXISTS", f"发行版本 {rel_ver} 目录或归档包 {zip_name} 已存在，拒绝覆盖历史发行件", halt=True)

    stage_rel = Path(tempfile.mkdtemp(prefix=f".rel-{rel_ver}-", dir=str(rel_root)))
    fd_z, tmp_zip_str = tempfile.mkstemp(prefix=f".{zip_name}-", suffix=".tmp", dir=str(pub_dir))
    os.close(fd_z)
    tmp_zip_out = Path(tmp_zip_str)
    rt_manifest = dict(sb_rt_mf)
    try:
        stg_dom = stage_rel / target_domain
        shutil.copytree(pkg_dir, stg_dom, ignore=_ignore_cleanroom, symlinks=True)
        _assert_no_symlinks_in_tree(stg_dom, f"定版候选 {rel_ver}/{target_domain}")
        verify_substrate_manifest(stg_dom)
        for rfp in (stg_dom / "runtime").rglob("*"):
            if rfp.is_file() and not rfp.is_symlink():
                os.chmod(rfp, 0o644)
        launcher_p = stg_dom / "gewu"
        _write_stage_text(launcher_p, DOMAIN_LAUNCHER_STUB, mode=0o755)

        probe = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", *_pycache_args(runtime.workspace_root / ".runtime" / "pycache"), str(stg_dom / "runtime/kernel/cli.py"), "capabilities"],
            env={**{k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_")) and k not in ("GEWU_VOLUME_MAP", "GEWU_MOUNTS_FILE")}, "GEWU_CARTRIDGE_PATH": str(stg_dom), "GEWU_WORKSPACE_ROOT": str(stage_rel)},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
        )
        if probe.returncode != 0:
            raise KernelError("E_PUBLISH_SMOKE_FAILED", f"定版包独立自检 capabilities 失败：{probe.stdout or probe.stderr}")

        rel_files_sha16: Dict[str, str] = {}
        for fp in sorted(stg_dom.rglob("*")):
            if fp.is_file() and not fp.is_symlink():
                rel_p = fp.relative_to(stg_dom).as_posix()
                rel_files_sha16[rel_p] = sha256_16(fp.read_bytes())

        uses_packs: List[str] = [str(x).strip() for x in (target_cfg.get("uses_packs") or []) if str(x).strip()]
        bundled_pack_files: Dict[str, str] = {}
        if uses_packs:
            bp_stage = stage_rel / "_bundled_packs"
            bp_stage.mkdir(parents=True, exist_ok=True)
            sdk_src = substrate_dir / "tool-catalog/tool_sdk.py"
            if sdk_src.is_file() and not sdk_src.is_symlink():
                _write_stage_text(bp_stage / "tool_sdk.py", sdk_src.read_text("utf-8"))
            for pid in uses_packs:
                if not re.fullmatch(r"[a-z][a-z0-9-]{1,47}", pid):
                    raise KernelError("E_INVALID_PACK_ID", f"非法共享技能包标识 {pid!r}")
                p_src = next(
                    (c for c in (runtime.workspace_root / "packs" / pid, substrate_dir / "pack-catalog" / pid) if c.is_dir() and not c.is_symlink()),
                    None,
                )
                if p_src is None:
                    raise KernelError("E_PACK_NOT_FOUND", f"未找到 DOMAIN.md uses_packs 声明的共享技能包 '{pid}'")
                plint = linter_mod.lint_pack_dir(p_src, run_help_probe=False)
                if not plint["ok"]:
                    raise KernelError("E_TOOL_LINT_FAILED", f"共享技能包 '{pid}' 无状态校验未通过：" + "; ".join(plint["errors"]))
                shutil.copytree(p_src, bp_stage / pid, ignore=_ignore_cleanroom, symlinks=True)
                _assert_no_symlinks_in_tree(bp_stage / pid, f"随包共享技能包 {pid}")
            for fp in sorted(bp_stage.rglob("*")):
                if fp.is_file() and not fp.is_symlink():
                    bundled_pack_files[fp.relative_to(bp_stage).as_posix()] = sha256_16(fp.read_bytes())

        rel_manifest: Dict[str, Any] = {
            "schema": "gewu.release-manifest/v2",
            "domain_id": target_domain,
            "cli_alias": target_cfg["cli_alias"],
            "version": rel_ver,
            "substrate_version": rt_manifest["substrate_version"],
            "candidate_sha256_16": cur_sha,
            "hash_bits": 64,
            "signed_by": signer,
            "note": note,
            "released_at": utc_now_iso(),
            "files": rel_files_sha16,
            **({"bundled_packs": uses_packs, "bundled_pack_files": bundled_pack_files} if uses_packs else {}),
        }
        _write_stage_text(stage_rel / "RELEASE-MANIFEST.json", json.dumps(rel_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        pack_sha16 = sha256_16(json.dumps(rel_files_sha16, ensure_ascii=False, sort_keys=True))

        rel_readme = (
            f"# {target_domain} 正式发行说明（{rel_ver}）\n\n"
            f"> [!abstract] 由 `{signer}` 核对试车候选指纹 `{cur_sha}` 签批定版的净室独立业务域发行包（包指纹：`{pack_sha16}`）。\n\n"
            "## 1. 发行清单与兼容性\n\n"
            f"- 域名与别名：`{target_domain}`（`./gewu.command {target_cfg['cli_alias']} ...`）\n"
            f"- 微内核版本：`v{rt_manifest['substrate_version']}`（统一 16 位哈希锁定）\n"
            f"- 受控对象：{', '.join(f'`{k}`' for k in target_cfg['objects'].keys())}\n"
            f"- 阶段门禁：{' -> '.join(f'`{g}`' for g in lint_report.gate_order)}\n"
            + (f"- 随包共享技能包：{', '.join(f'`{p}`' for p in uses_packs)}\n" if uses_packs else "")
            + f"- 签批备注：{note}\n"
        )
        _write_stage_text(stage_rel / "README.md", _format_and_assert_markdown(style_mod, rel_readme, f"G04-releases/{rel_ver}/README.md"))

        with zipfile.ZipFile(tmp_zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(stage_rel / "README.md", "README.md")
            zf.write(stage_rel / "RELEASE-MANIFEST.json", "RELEASE-MANIFEST.json")
            for fp in sorted(stg_dom.rglob("*")):
                if fp.is_file() and not fp.is_symlink():
                    arc = f"{target_domain}/{fp.relative_to(stg_dom).as_posix()}"
                    zf.write(fp, arc)
            if uses_packs and (stage_rel / "_bundled_packs").is_dir():
                for fp in sorted((stage_rel / "_bundled_packs").rglob("*")):
                    if fp.is_file() and not fp.is_symlink():
                        zf.write(fp, f"_bundled_packs/{fp.relative_to(stage_rel / '_bundled_packs').as_posix()}")
        if rel_dir.exists() or zip_path.exists():
            raise KernelError("E_RELEASE_EXISTS", f"发行版本 {rel_ver} 目录或归档包 {zip_name} 已存在，拒绝覆盖历史发行件", halt=True)
        _rename_with_retry(stage_rel, rel_dir)
        try:
            _place_file_no_overwrite(tmp_zip_out, zip_path)
        except BaseException:
            if rel_dir.exists():
                shutil.rmtree(rel_dir, ignore_errors=True)
            raise
    finally:
        if stage_rel.exists():
            shutil.rmtree(stage_rel, ignore_errors=True)
        if tmp_zip_out.exists():
            try: tmp_zip_out.unlink()
            except OSError: pass
    clean_dom = rel_dir / target_domain
    zip_sha16 = sha256_16(zip_path.read_bytes())

    deployed = False
    synced_skills: Optional[List[str]] = None
    frozen_rel_info: Optional[Dict[str, Any]] = None
    try:
        if not eff_pack_only:
            out_parent = out_parent_resolved if out_parent_resolved is not None else runtime.workspace_root.resolve()
            out_parent.mkdir(parents=True, exist_ok=True)
            if out_parent.resolve() == runtime.workspace_root.resolve():
                import types
                _sandbox_trial_module(runtime.domain_root).teardown_domain_if_mounted(
                    out_parent, types.SimpleNamespace(**globals()), target_domain
                )
            gpkg = next((p for p in (out_parent / "GewuSpace/tools/gewu_pkg", out_parent / "wstools/gewu_pkg", out_parent / "gewu_pkg") if p.is_file()), out_parent / "GewuSpace/tools/gewu_pkg")
            if gpkg.is_file() and (out_parent / "gewu").is_file():
                sub_op = "update" if (out_parent / target_domain).is_dir() else "online"
                dep_env = {
                    k: v for k, v in os.environ.items()
                    if k not in ("OPENCODE", "CLAUDECODE", "AI_AGENT", "AGENT", "GEMINI_CLI", "GEWU_ACTOR", "GEWU_BADGE", "GEWU_VOLUME_MAP")
                    and not k.startswith(("PYTHON", "DYLD_", "LD_", "OPENCODE_", "CLAUDE_", "CODEX_", "CURSOR_", "ANTIGRAVITY_", "WINDSURF_", "TRAE_", "CLINE_", "ROO_CODE_", "GEMINI_CLI_", "COPILOT_AGENT_", "GH_COPILOT_", "AIDER_", "OPENHANDS_", "QODER_", "LINGMA_", "QWEN_CODE_", "CODEBUDDY_", "COMATE_", "KIMI_CLI_", "KIMI_CODE_", "KIMI_AGENT", "DEEPSEEK_CLI_", "DEEPSEEK_AGENT", "CODEGEEX_", "AUTOGLM_", "CODEARTS_", "CATPAW_", "IFLYCODE_"))
                }
                supports_direct_rel = "--archive-zip" in gpkg.read_text("utf-8", errors="ignore")
                if supports_direct_rel:
                    cmd_args = [
                        sys.executable, "-I", "-X", "utf8", *_pycache_args(out_parent / ".runtime" / "pycache"),
                        str(gpkg), sub_op,
                        *([target_domain, str(rel_dir)] if sub_op == "update" else [str(rel_dir)]),
                        "--archive-zip", str(zip_path),
                        "--by", "User",
                    ]
                    p_dep = subprocess.run(cmd_args, cwd=str(out_parent), env=dep_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, check=False)
                else:
                    # Legacy fallback for older external workspaces without --archive-zip support
                    stage_zd = Path(tempfile.mkdtemp(prefix=".stage-pub-", dir=str(out_parent)))
                    try:
                        tmp_zip = stage_zd / zip_name
                        shutil.copy2(zip_path, tmp_zip)
                        cmd_args = [
                            sys.executable, "-I", "-X", "utf8", *_pycache_args(out_parent / ".runtime" / "pycache"),
                            str(gpkg), sub_op,
                            *([target_domain, str(tmp_zip)] if sub_op == "update" else [str(tmp_zip)]),
                            "--by", "User",
                        ]
                        p_dep = subprocess.run(cmd_args, cwd=str(out_parent), env=dep_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, check=False)
                    finally:
                        shutil.rmtree(stage_zd, ignore_errors=True)
                if p_dep.returncode != 0:
                    raise KernelError("E_DEPLOY_FAILED", f"调用 gewu_pkg {sub_op} 部署失败：{p_dep.stdout or p_dep.stderr}")
                deployed = True
            else:
                _precheck_plain_deploy_target(out_parent, target_domain, clean_dom)
                final_dom = out_parent / target_domain
                stage_d = Path(tempfile.mkdtemp(prefix=f".pub-{target_domain}-", dir=str(out_parent)))
                old_dom_swap: Optional[Path] = None
                can_rm_dom_swap = False
                try:
                    shutil.copytree(clean_dom, stage_d, dirs_exist_ok=True, symlinks=True)
                    if final_dom.is_dir():
                        old_local = final_dom / ".local"
                        if old_local.is_dir() and not old_local.is_symlink():
                            _assert_no_symlinks_in_tree(old_local, f"{target_domain}/.local")
                            shutil.copytree(old_local, stage_d / ".local", dirs_exist_ok=True, symlinks=False)
                        if (final_dom / "usecases").is_dir():
                            (stage_d / "usecases").mkdir(parents=True, exist_ok=True)
                            for uc in sorted((final_dom / "usecases").rglob("*.md")):
                                rel_uc = uc.relative_to(final_dom / "usecases")
                                if uc.name.lower() == "readme.md" or uc.is_symlink() or any(pt.startswith(".") for pt in rel_uc.parts):
                                    continue
                                if len(rel_uc.parts) > 2 or (len(rel_uc.parts) == 2 and rel_uc.parts[0] not in ("candidates", "inactive")):
                                    continue
                                dst_uc = stage_d / "usecases" / rel_uc
                                dst_uc.parent.mkdir(parents=True, exist_ok=True)
                                if not dst_uc.exists():
                                    shutil.copy2(uc, dst_uc)
                                elif sha256_16(uc.read_bytes()) != sha256_16(dst_uc.read_bytes()):
                                    shutil.copy2(uc, dst_uc.parent / f"{uc.stem}-local-preserved.md")
                            _uc_pub = stage_d / "tools/usecase_store.py" if (stage_d / "tools/usecase_store.py").is_file() else (substrate_dir / "tool-catalog/usecase_store.py")
                            if _uc_pub.is_file():
                                subprocess.run([sys.executable, "-I", "-X", "utf8", *_pycache_args(out_parent / ".runtime" / "pycache"), str(_uc_pub), "sync", "--domain-dir", str(stage_d)], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
                    os.chmod(stage_d / "gewu", 0o755)
                    swap_pref = f".old-{target_domain}-swap"
                    if final_dom.exists():
                        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(3)
                        old_dom_swap = out_parent / f"{swap_pref}-{ts_tag}"
                        _rename_with_retry(final_dom, old_dom_swap)
                    try:
                        _rename_with_retry(stage_d, final_dom)
                        synced_skills = _sync_skill_symlinks(out_parent, final_dom)
                        can_rm_dom_swap = True
                    except BaseException as exc:
                        if final_dom.exists() and (old_dom_swap is None or old_dom_swap.exists()):
                            shutil.rmtree(final_dom, ignore_errors=True)
                        if old_dom_swap and old_dom_swap.exists() and not final_dom.exists():
                            try:
                                _rename_with_retry(old_dom_swap, final_dom)
                                try:
                                    _sync_skill_symlinks(out_parent, final_dom)
                                except BaseException:
                                    pass
                            except BaseException as rb_exc:
                                raise KernelError(
                                    "E_UPGRADE_ROLLBACK_FAILED",
                                    f"域切换失败（{exc}）且自动回滚重命名异常（{rb_exc}）；唯一旧版副本已完整保留于 {old_dom_swap.name}",
                                    halt=True,
                                    extra={"preserved_swap_dir": old_dom_swap.name},
                                ) from rb_exc
                        elif old_dom_swap is None and (out_parent / ".agents/skills").is_dir():
                            for ep in list((out_parent / ".agents/skills").iterdir()):
                                if _is_dir_link(ep) and (f"/{target_domain}/skills/" in _read_dir_link(ep) or _read_dir_link(ep).startswith(f"../../{target_domain}/skills/")):
                                    try:
                                        _remove_dir_link(ep)
                                    except OSError:
                                        pass
                        raise
                    deployed = True
                finally:
                    if can_rm_dom_swap and old_dom_swap and old_dom_swap.exists():
                        shutil.rmtree(old_dom_swap, ignore_errors=True)
                    if stage_d.exists():
                        shutil.rmtree(stage_d, ignore_errors=True)

        if fbp_pub == "GATE-G04":
            geng.reopen_revision("G04", by=signer, note=f"publish {rel_ver}")
        pre_pub_cards = store.scan_cards()
        store.put_batch(
            [{"id": mof_card.id, "type": "mof", "set": {"status": "released", "latest_release": rel_ver}, "body": new_mof_body}],
            actor=signer,
        )
        frozen_rel_info = _sync_workshop_gate(
            geng, store, "G04", actor=signer, passed=True, signoff=True, note=note,
            pre_cards=pre_pub_cards, mutated_ids={mof_card.id},
        )
        _sync_workshop_gate(geng, store, "G05", actor=signer, passed=True)
        _refresh_forge_index(style_mod, scope_root, target_domain, store)
    except BaseException as exc:
        if not deployed:
            if rel_dir.exists():
                shutil.rmtree(rel_dir, ignore_errors=True)
            if zip_path.is_file():
                try: zip_path.unlink()
                except OSError: pass
            raise
        raise KernelError(
            "E_PUBLISH_POST_SYNC_FAILED",
            f"发行包 {rel_ver} 已生成并完成部署，但工程卷台账或 G04 门禁后置同步失败：{exc}",
            halt=True,
            extra={
                "packaged": True,
                "deployed": True,
                "version": rel_ver,
                "zip_file": f"vol://GewuForge/{forge_scope}/G05-publish/{zip_name}",
                "zip_sha256_16": zip_sha16,
            },
        ) from exc

    return {
        "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "publish",
        "data": {
            "target_domain": target_domain, "cli_alias": target_cfg["cli_alias"], "version": rel_ver,
            "mof_id": mof_card.id, "substrate_version": rt_manifest["substrate_version"],
            "candidate_sha256_16": cur_sha,
            "sealed_firmware_files": len(rt_manifest["files"]), "release_files": len(rel_files_sha16),
            "zip_file": f"vol://GewuForge/{forge_scope}/G05-publish/{zip_name}", "zip_sha256_16": zip_sha16,
            "deployed": deployed, "pack_only": eff_pack_only, "signed_by": signer,
            **({"frozen_release": frozen_rel_info} if frozen_rel_info else {}),
            **({"skills_synced": synced_skills} if synced_skills is not None else {}),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已签批定版 {target_domain} {rel_ver} 并产出净室包 G05-publish/{zip_name}（候选指纹={cur_sha}，包指纹={zip_sha16}，deployed={deployed}）",
            "orbit_next": [f"./gewu.command {target_cfg['cli_alias']} capabilities", f"./gewu.command {target_cfg['cli_alias']} status"] if deployed else [f"./gewu.command pkg online <path-to-{zip_name}>"],
        },
    }


def _next_workspace_bundle_ver(pub_dir: Path) -> str:
    nums: List[int] = []
    if pub_dir.is_dir():
        for zp in pub_dir.iterdir():
            m = re.fullmatch(r"GewuWorkspace-bundle-v(\d+)\.zip", zp.name)
            if m:
                nums.append(int(m.group(1)))
    return f"v{(max(nums) if nums else 0) + 1}"


def _publish_workspace_bundle(
    *,
    runtime: Any,
    opts: Mapping[str, Any],
    signer: str,
    note: str,
    forge_scope: Optional[str] = None,
    scope_root: Optional[Path] = None,
) -> Dict[str, Any]:
    ws_root = runtime.workspace_root
    forge_scope = forge_scope or str(opts.get("scope") or "WorkspaceBundle")
    if scope_root is None:
        _, _, scope_root = _open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
    pub_dir = scope_root / "G05-publish"
    pub_dir.mkdir(parents=True, exist_ok=True)
    with_doms = [d.strip() for d in str(opts.get("with_domains") or "").split(",") if d.strip()]
    for dm in with_doms:
        if not _DOMAIN_ID_RE.fullmatch(dm):
            raise KernelError("E_INVALID_DOMAIN_ID", f"--with-domains 包含非法业务域名：{dm!r}")
    wb_ver = _next_workspace_bundle_ver(pub_dir)
    zip_name = f"GewuWorkspace-bundle-{wb_ver}.zip"
    zip_path = pub_dir / zip_name
    if zip_path.exists() or zip_path.is_symlink():
        raise KernelError("E_RELEASE_EXISTS", f"工作区空间包 {zip_name} 已存在，拒绝覆盖历史发行包", halt=True)

    style_mod = _style_module(runtime.domain_root)
    ws_parent_fallback = Path(__file__).resolve().parents[2]
    pkg_script = next(
        (
            p
            for p in (
                ws_root / "GewuSpace/tools/gewu_pkg",
                ws_root / "wstools/gewu_pkg",
                ws_parent_fallback / "GewuSpace/tools/gewu_pkg",
                ws_parent_fallback / "wstools/gewu_pkg",
            )
            if p.is_file() and not p.is_symlink()
        ),
        ws_root / "GewuSpace/tools/gewu_pkg",
    )
    if not pkg_script.is_file() or pkg_script.is_symlink():
        raise KernelError("E_PKG_TOOL_MISSING", "缺少 GewuSpace/tools/gewu_pkg 验签模块，拒绝生成未验签空间包", halt=True)
    pkg_mod = _load_local_module("forge_ws_bundle_gewu_pkg", pkg_script)

    has_space = (ws_root / "GewuSpace").is_dir() and not (ws_root / "GewuSpace").is_symlink()
    tools_rel = "GewuSpace/tools" if has_space else "wstools"
    pkg_rel = "GewuSpace/packages" if has_space else "packages"
    space_top_dirs = {"GewuSpace", "GewuWeb", "packs", "volumes", "docs"} if has_space else {"wstools", "packages", "packs", "volumes", "docs"}

    with_set = set(with_doms)
    adopt_all = bool(opts.get("adopt_online"))
    use_rel_all = bool(opts.get("use_release"))
    adopt_doms = {d.strip() for d in str(opts.get("adopt_domains") or "").split(",") if d.strip()}
    for adm in adopt_doms:
        if not _DOMAIN_ID_RE.fullmatch(adm):
            raise KernelError("E_INVALID_DOMAIN_ID", f"--adopt-domains 包含非法业务域名：{adm!r}")
    if (adopt_all or adopt_doms) and use_rel_all:
        raise KernelError("E_CONFLICTING_FLAGS", "--adopt-online/--adopt-domains 与 --use-release 互斥，请择一指定")

    linter_mod = _tool_linter_module(runtime.domain_root)
    forge_vdir = _resolve_configured_vbase(ws_root, "GewuForge") / "GewuForge-data"
    arch_dir_ws = ws_root / pkg_rel / "archive"
    reh_tok = str(opts.get("rehearsal") or "").strip()
    fobj_mod = _forge_objects_module(runtime.domain_root)

    def _ver_key(p: Path) -> Tuple[int, str]:
        m = re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*-v(\d+)\.zip", p.name)
        return (int(m.group(1)) if m else -1, p.name)

    def _select_and_verify_prebundled(dm: str) -> Optional[Tuple[Path, str, bool, Dict[str, Any], Dict[str, Any]]]:
        tiers: List[Tuple[List[Path], bool]] = []
        reh_zips, formal_zips = fobj_mod.find_domain_publish_zips(forge_vdir, dm, rehearsal=reh_tok)
        if reh_zips:
            tiers.append((reh_zips, True))
        if formal_zips:
            tiers.append((formal_zips, True))
        if arch_dir_ws.is_dir():
            tiers.append((sorted((p for p in arch_dir_ws.glob(f"{dm}-v*.zip") if p.is_file() and not p.is_symlink() and _ver_key(p)[0] >= 1), key=_ver_key), False))
        tiers = [(tc, fv) for tc, fv in tiers if tc]
        if not tiers:
            return None
        tier_cands, cand_from_forge_vol = tiers[0]
        chosen: Optional[Path] = None
        ledger_mf: Optional[Dict[str, Any]] = None
        if cand_from_forge_vol:
            for p_lv in reversed(tier_cands):
                m_lv = re.fullmatch(rf"{re.escape(dm)}-(v\d+)\.zip", p_lv.name)
                if not m_lv:
                    continue
                rel_ledger_p = p_lv.parent.parent / "G04-releases" / m_lv.group(1) / "RELEASE-MANIFEST.json"
                if not rel_ledger_p.is_file() or rel_ledger_p.is_symlink():
                    continue
                try:
                    ledger_mf = json.loads(rel_ledger_p.read_text("utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise KernelError("E_RELEASE_MANIFEST_CORRUPT", f"工程卷定版台账 G04-releases/{m_lv.group(1)}/RELEASE-MANIFEST.json 损坏：{exc}", halt=True) from exc
                chosen = p_lv
                break
        if chosen is None:
            chosen = tier_cands[-1]
        ledger_registered = ledger_mf is not None
        if bool(opts.get("require_sealed")) and not ledger_registered:
            raise KernelError(
                "E_RELEASE_LEDGER_REQUIRED",
                f"开启 --require-sealed 时，预置域 '{dm}' 须具备 G04-releases/ 正式签批定版台账（候选包 '{chosen.name}' 无定版台账）",
                halt=True,
            )
        allowed_roots = (ws_root.resolve(), forge_vdir.resolve())
        if chosen.is_symlink() or not any(ar in chosen.resolve().parents for ar in allowed_roots):
            raise KernelError("E_SYMLINK_REFUSED", f"预置域 '{dm}' 的发行包禁止符号链接或越界路径", halt=True)
        m_zver = re.fullmatch(rf"{re.escape(dm)}-(v\d+)\.zip", chosen.name)
        if not m_zver:
            raise KernelError("E_DOMAIN_BUNDLE_INVALID", f"预置域包文件名 '{chosen.name}' 不符合 <Domain>-vN.zip 规范")
        exp_ver = m_zver.group(1)
        info_v: Dict[str, Any] = {}
        rel_mf_v: Optional[Dict[str, Any]] = None
        with _safe_temp_dir(prefix="gw-wb-ver-") as v_tdir:
            try:
                pkg_mod._safe_extract_zip(chosen, Path(v_tdir))
                dom_dir_v, rel_mf_v = pkg_mod._locate_domain_in_bundle(Path(v_tdir))
                if not isinstance(rel_mf_v, dict):
                    raise RuntimeError(f"E_RELEASE_MANIFEST_MISSING: 预置域包 '{chosen.name}' 缺少 RELEASE-MANIFEST.json")
                if str(rel_mf_v.get("domain_id") or "") != dm or str(rel_mf_v.get("version") or "") != exp_ver:
                    raise RuntimeError(f"E_RELEASE_MANIFEST_TAMPERED: 预置域包 '{chosen.name}' 清单 domain_id/version 与文件名不一致")
                if ledger_mf is not None and rel_mf_v != ledger_mf:
                    raise RuntimeError(f"E_RELEASE_MANIFEST_TAMPERED: 预置域包 '{chosen.name}' 清单与工程卷 G04-releases/{exp_ver} 台账不一致")
                info_v = pkg_mod._verify_domain_tree(ws_root, dom_dir_v, rel_mf_v, ignore_domain=dm, allow_online_same_domain=True)
            except (RuntimeError, ValueError, OSError, zipfile.BadZipFile) as exc:
                msg_v = str(exc)
                ec_v = msg_v.split(":", 1)[0].strip() if (":" in msg_v and msg_v.startswith("E_")) else "E_INVALID_PREBUNDLED_ZIP"
                raise KernelError(ec_v, f"空间包预置域 '{dm}'（{chosen.name}）验签失败：{msg_v}", halt=True) from exc
        return chosen, exp_ver, ledger_registered, info_v, rel_mf_v

    # Phase 1: Verify candidate zips & detect online-vs-release drift BEFORE creating bundle archive.
    resolved_domains: List[Tuple[str, Optional[Tuple[Path, str, bool, Dict[str, Any], Dict[str, Any]]]]] = []
    unresolved_drifts: List[Dict[str, Any]] = []
    domains_to_adopt: List[str] = []
    used_release_drifts: List[Dict[str, Any]] = []
    for dm in with_doms:
        want_adopt = adopt_all or (dm in adopt_doms)
        sel = _select_and_verify_prebundled(dm)
        if sel is None:
            online_d = ws_root / dm
            if want_adopt and online_d.is_dir() and not online_d.is_symlink():
                domains_to_adopt.append(dm)
                resolved_domains.append((dm, None))
                continue
            hint = f"（检测到线上目录 {dm}/，可追加 --adopt-online 自动认证并打包首次 release）" if (online_d.is_dir() and not online_d.is_symlink()) else ""
            raise KernelError("E_DOMAIN_ZIP_NOT_FOUND", f"未找到预置域 '{dm}' 的已发布 .zip 包，请先执行 forge publish --target {dm}{hint}")
        chosen_p, exp_v, _, _, rel_mf_v = sel
        drift = detect_online_release_drift(ws_root, dm, release_manifest=rel_mf_v, release_version=exp_v, release_source=chosen_p.name)
        if not drift["in_sync"]:
            if want_adopt:
                domains_to_adopt.append(dm)
            elif use_rel_all:
                used_release_drifts.append(drift)
            else:
                unresolved_drifts.append(drift)
        resolved_domains.append((dm, sel))

    if unresolved_drifts:
        raise _build_online_drift_error(
            unresolved_drifts,
            is_workspace_bundle=True,
            with_domains_csv=",".join(with_doms),
        )

    adopted_online_domains: List[Dict[str, Any]] = []
    if domains_to_adopt:
        adopted_set = set(domains_to_adopt)
        updated_resolved: List[Tuple[str, Optional[Tuple[Path, str, bool, Dict[str, Any], Dict[str, Any]]]]] = []
        for dm, sel in resolved_domains:
            if dm in adopted_set:
                ad_res = _adopt_online_and_publish_domain(
                    runtime=runtime,
                    target_domain=dm,
                    signer=signer,
                    note=f"{note}（空间包打包自动采用线上版本）",
                    style_mod=style_mod,
                    linter_mod=linter_mod,
                    opts=opts,
                    pack_only=bool(reh_tok),
                )
                sel_new = _select_and_verify_prebundled(dm)
                if sel_new is None:
                    raise KernelError("E_DOMAIN_ZIP_NOT_FOUND", f"采用线上版本发布 {dm} 后未定位到新发行包", halt=True)
                adopted_online_domains.append({
                    "domain_id": dm,
                    "version": str((ad_res.get("data") or {}).get("version") or sel_new[1]),
                    "zip_name": sel_new[0].name,
                })
                updated_resolved.append((dm, sel_new))
            else:
                updated_resolved.append((dm, sel))
        resolved_domains = updated_resolved

    root_files = ("AGENTS.md", "README.md", "INSTALL.md", "LICENSE", ".gitignore", ".gitattributes", "gewu", "gewu.command", "gewu.cmd")
    bundled_top_allow = {rf for rf in root_files if (ws_root / rf).is_file()} | space_top_dirs
    pruned_agents_links: List[str] = []
    sp_id_val = ""
    fd_wb, tmp_wb_str = tempfile.mkstemp(prefix=".ws-bundle-", suffix=".tmp", dir=str(pub_dir))
    os.close(fd_wb)
    tmp_wb_zip = Path(tmp_wb_str)
    zip_file_count = 0
    entry_hashes: Dict[str, str] = {}
    included_zips: List[str] = []
    prebundled_info: List[Dict[str, Any]] = []
    manifest_zip_rel = "GewuSpace/SPACE-BUNDLE-MANIFEST.json" if has_space else "SPACE-BUNDLE-MANIFEST.json"

    def _zw_file(zf_h: zipfile.ZipFile, src_p: Path, arc: str) -> None:
        nonlocal zip_file_count
        raw_b = src_p.read_bytes()
        zi = zipfile.ZipInfo.from_file(src_p, arc)
        zf_h.writestr(zi, raw_b, compress_type=zipfile.ZIP_DEFLATED)
        entry_hashes[arc] = sha256_16(raw_b)
        zip_file_count += 1

    def _zw_str(zf_h: zipfile.ZipFile, arc: str, txt: str) -> None:
        nonlocal zip_file_count
        raw_b = txt.encode("utf-8")
        zf_h.writestr(arc, raw_b)
        entry_hashes[arc] = sha256_16(raw_b)
        zip_file_count += 1

    try:
        with zipfile.ZipFile(tmp_wb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rf in root_files:
                p = ws_root / rf
                if not p.is_file() or p.is_symlink(): continue
                if rf == "AGENTS.md":
                    raw_ag = p.read_text("utf-8")
                    try:
                        spans = pkg_mod._validate_agents_anchors(raw_ag)
                    except RuntimeError as exc:
                        ec_a = str(exc).split(":", 1)[0].strip() if str(exc).startswith("E_") else "E_CORRUPT_AGENTS_ANCHOR"
                        raise KernelError(ec_a, str(exc), halt=True) from exc
                    # Strip managed entry blocks in reverse span order (init re-injects selected online domains dynamically)
                    cleaned = raw_ag
                    for _, s_pos, e_pos in reversed(spans):
                        cleaned = cleaned[:s_pos] + cleaned[e_pos:]
                    md_link_re = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
                    kept_lines: List[str] = []
                    for ln in cleaned.splitlines():
                        if ln.startswith("# ") and "GewuForge" not in with_set:
                            kept_lines.append("# 格物工作区入口（GewuSpace + 受管业务域）" if has_space else "# Gewu 工作区入口（受管业务域 + wstools）")
                            continue
                        bad_targets: List[str] = []
                        for m_lk in md_link_re.finditer(ln):
                            tgt = m_lk.group(2).strip()
                            if any(tgt.startswith(px) for px in ("http://", "https://", "mailto:", "#", "vol://", "file://")):
                                continue
                            base_t = tgt.split("#", 1)[0].split("?", 1)[0].strip().lstrip("./")
                            if not base_t:
                                continue
                            top_seg = base_t.split("/", 1)[0]
                            if "/" in base_t:
                                if top_seg not in with_set and top_seg not in space_top_dirs:
                                    bad_targets.append(base_t)
                            elif top_seg not in bundled_top_allow and top_seg not in with_set:
                                bad_targets.append(base_t)
                        if bad_targets:
                            pruned_agents_links.extend(bad_targets)
                            if ln.lstrip().startswith(("- ", "* ")):
                                continue
                            def _strip_unselected_link(m_obj: re.Match[str]) -> str:
                                t_raw = m_obj.group(2).strip()
                                b_t = t_raw.split("#", 1)[0].split("?", 1)[0].strip().lstrip("./")
                                if b_t in bad_targets:
                                    return f"`{m_obj.group(1)}`"
                                return m_obj.group(0)
                            ln = md_link_re.sub(_strip_unselected_link, ln)
                        kept_lines.append(ln)
                    cleaned_md = _format_and_assert_markdown(style_mod, "\n".join(kept_lines) + "\n", "AGENTS.md")
                    _zw_str(zf, "AGENTS.md", cleaned_md)
                else:
                    _zw_file(zf, p, rf)
            req_sealed_wb = bool(opts.get("require_sealed"))
            explicit_sname = str(opts.get("space_name") or "").strip()
            if explicit_sname and (any(ch in explicit_sname for ch in ("\r", "\n", "\x00")) or "---" in explicit_sname or len(explicit_sname) > 80):
                raise KernelError("E_INVALID_SPACE_NAME", f"非法空间名称 {explicit_sname!r}（禁止超过 80 字符、含换行或 '---'）")
            space_ver_val = "1.0.1"
            if has_space:
                sp_id_val = ""
                dmm_val = "rw"
                sp_md_p = ws_root / "GewuSpace/SPACE.md"
                if sp_md_p.is_file() and not sp_md_p.is_symlink():
                    raw_sp_md = sp_md_p.read_text("utf-8", errors="ignore")[:2048]
                    m_sid = re.search(r'^\s*space_id\s*:\s*["\']?([A-Za-z0-9_-]+)["\']?\s*$', raw_sp_md, re.M)
                    if m_sid:
                        sp_id_val = m_sid.group(1).strip()
                    m_sv = re.search(r'^\s*space_version\s*:\s*["\']?([0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9]+)*)["\']?\s*$', raw_sp_md, re.M)
                    if m_sv:
                        space_ver_val = m_sv.group(1).strip()
                    m_dmm = re.search(r'^\s*default_mount_mode\s*:\s*["\']?(rw|ro)["\']?\s*$', raw_sp_md, re.M)
                    if m_dmm:
                        dmm_val = m_dmm.group(1).strip()
                if explicit_sname:
                    raw_slug = re.sub(r"[^a-z0-9]+", "", explicit_sname.lower())[:8]
                    slug = "space" if not raw_slug else (f"s{raw_slug}" if len(raw_slug) == 1 else raw_slug)
                    fp16 = sha256_16(f"{explicit_sname}:{wb_ver}:{utc_now_iso()}:{secrets.token_hex(4)}")
                    sp_id_val = f"sp-{slug}-{fp16[:8]}"
                    sname_json = json.dumps(explicit_sname, ensure_ascii=False)
                    fresh_sp_md = (
                        "---\n"
                        'schema_version: "gewu.space/v1"\n'
                        f'space_version: "{space_ver_val}"\n'
                        f'space_id: "{sp_id_val}"\n'
                        f"space_name: {sname_json}\n"
                        f'space_fingerprint: "{fp16}"\n'
                        f'default_mount_mode: "{dmm_val}"\n'
                        "---\n\n"
                        f"# {explicit_sname} · 格物统一工作空间\n\n"
                        "本空间采用单一同构 `GewuSpace` 骨架（不区分域空间与数据空间），由 `GewuSpace/` 统一收口空间身份总纲、治理策略（`policies/governance.yaml`）、业务域程序包台账（`packages/`）、数据卷与数据源目录（`catalog/`）及空间级运维工具（`tools/`）。\n"
                    )
                    _zw_str(zf, "GewuSpace/SPACE.md", fresh_sp_md)
                elif sp_md_p.is_file() and not sp_md_p.is_symlink():
                    _zw_file(zf, sp_md_p, "GewuSpace/SPACE.md")

                for sfile in ("README.md", "release-note.md", "catalog/sources.yaml"):
                    sp = ws_root / "GewuSpace" / sfile
                    if sp.is_file() and not sp.is_symlink():
                        _zw_file(zf, sp, f"GewuSpace/{sfile}")
                ref_dir = ws_root / "GewuSpace/references"
                if ref_dir.is_dir() and not ref_dir.is_symlink():
                    for rfp in sorted(ref_dir.glob("*.md")):
                        if rfp.is_file() and not rfp.is_symlink():
                            _zw_file(zf, rfp, f"GewuSpace/references/{rfp.name}")
                # Obsidian config pack & domain root Homepage init pack shipped with the space
                obpack_zip = ws_root / "GewuSpace/obpack.zip"
                if obpack_zip.is_file() and not obpack_zip.is_symlink():
                    _zw_file(zf, obpack_zip, "GewuSpace/obpack.zip")
                homepages_zip = ws_root / "GewuSpace/homepages.zip"
                if homepages_zip.is_file() and not homepages_zip.is_symlink():
                    _zw_file(zf, homepages_zip, "GewuSpace/homepages.zip")

                gov_sp = ws_root / "GewuSpace/policies/governance.yaml"
                if req_sealed_wb:
                    cm_p = ws_root / "GewuSpace/tools/_common.py"
                    cm_mod = _load_local_module("forge_wb_space_common", cm_p) if (cm_p.is_file() and not cm_p.is_symlink()) else None
                    cur_gov = cm_mod.read_space_governance(ws_root) if cm_mod is not None else {}
                    anti_g = cur_gov.get("anti_exfiltration") if isinstance(cur_gov.get("anti_exfiltration"), Mapping) else {}
                    id_m = str(cur_gov.get("identity_mode") or "enforce").strip().lower()
                    if id_m not in ("enforce", "remind", "auto"): id_m = "enforce"
                    acl_m = str(cur_gov.get("acl_mode") or "off").strip().lower()
                    if acl_m not in ("off", "isolate", "strict"): acl_m = "off"
                    rb_m = bool(cur_gov.get("require_badge", False))
                    hcl_m = str(cur_gov.get("human_control_level") or "delegated").strip().lower()
                    if hcl_m not in ("delegated", "human_only"): hcl_m = "delegated"
                    dom_hcl_g = cur_gov.get("domain_human_control_levels") if isinstance(cur_gov.get("domain_human_control_levels"), Mapping) else {}
                    dom_hcl_clean = {
                        str(k).strip(): str(v).strip().lower()
                        for k, v in dom_hcl_g.items()
                        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", str(k).strip()) and str(v).strip().lower() in ("delegated", "human_only")
                    }
                    dom_hcl_blk = (
                        "domain_human_control_levels:\n" + "".join(f'  {dk}: "{dom_hcl_clean[dk]}"\n' for dk in sorted(dom_hcl_clean))
                        if dom_hcl_clean
                        else "domain_human_control_levels: {}\n"
                    )
                    raw_aud_g = cur_gov.get("audit_readonly_domains")
                    aud_blk = ""
                    if isinstance(raw_aud_g, list):
                        aud_clean = [
                            str(x).strip()
                            for x in raw_aud_g
                            if isinstance(x, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", str(x).strip())
                        ]
                        aud_blk = "audit_readonly_domains: [" + ", ".join(f'"{x}"' for x in dict.fromkeys(aud_clean)) + "]\n"
                    t3_g: List[str] = []
                    if "tier3_roles" in anti_g:
                        if cm_mod is not None and hasattr(cm_mod, "_parse_tier3_roles"):
                            t3_g = list(cm_mod._parse_tier3_roles(anti_g.get("tier3_roles")))
                        elif isinstance(anti_g.get("tier3_roles"), list):
                            t3_g = [str(r).strip().lower() for r in anti_g["tier3_roles"] if str(r).strip().lower() in ("main", "reviewer", "worker", "*")]
                    t3_blk = ("  tier3_roles: [" + ", ".join(f'"{r}"' for r in t3_g) + "]\n") if t3_g else ""
                    gov_txt = (
                        'schema: "gewu.governance/v1"\n'
                        f'identity_mode: "{id_m}"\n'
                        f"require_badge: {'true' if rb_m else 'false'}\n"
                        f'acl_mode: "{acl_m}"\n'
                        f'human_control_level: "{hcl_m}"\n'
                        f"{dom_hcl_blk}"
                        "require_sealed_releases: true\n"
                        f"{aud_blk}\n"
                        "anti_exfiltration:\n"
                        f"  max_cards_per_query: {int(anti_g.get('max_cards_per_query') or 15)}\n"
                        f"  max_lines_per_window: {int(anti_g.get('max_lines_per_window') or 250)}\n"
                        f"  max_egress_bytes_per_min: {int(anti_g.get('max_egress_bytes_per_min') or 262144)}\n"
                        f"{t3_blk}"
                    )
                    _zw_str(zf, "GewuSpace/policies/governance.yaml", gov_txt)
                elif gov_sp.is_file() and not gov_sp.is_symlink():
                    _zw_file(zf, gov_sp, "GewuSpace/policies/governance.yaml")

                _zw_str(
                    zf,
                    "GewuSpace/catalog/volumes-registry.json",
                    json.dumps({"schema": "gewu.volumes-registry/v1", "space_id": sp_id_val, "volumes": []}, ensure_ascii=False, indent=2) + "\n",
                )
            init_dir = ws_root / tools_rel
            if init_dir.is_dir() and not init_dir.is_symlink():
                for fp in sorted(init_dir.rglob("*")):
                    rel_w = fp.relative_to(init_dir)
                    if (
                        fp.is_file()
                        and not fp.is_symlink()
                        and "__pycache__" not in rel_w.parts
                        and not fp.name.endswith((".pyc", ".pyo"))
                        and not any(pt.startswith(".") for pt in rel_w.parts[:-1])
                        and (fp.name == ".gitattributes" or not fp.name.startswith("."))
                    ):
                        _zw_file(zf, fp, f"{tools_rel}/{rel_w.as_posix()}")
            packs_dir = ws_root / "packs"
            if packs_dir.is_dir() and not packs_dir.is_symlink():
                for fp in sorted(packs_dir.rglob("*")):
                    rel_pk = fp.relative_to(packs_dir)
                    if (
                        fp.is_file()
                        and not fp.is_symlink()
                        and "__pycache__" not in rel_pk.parts
                        and not fp.name.endswith((".pyc", ".pyo"))
                        and not any(pt.startswith(".") for pt in rel_pk.parts)
                    ):
                        _zw_file(zf, fp, f"packs/{rel_pk.as_posix()}")
            docs_dir = ws_root / "docs"
            if docs_dir.is_dir() and not docs_dir.is_symlink():
                for fp in sorted(docs_dir.rglob("*")):
                    rel_doc = fp.relative_to(docs_dir)
                    if (
                        fp.is_file()
                        and not fp.is_symlink()
                        and "__pycache__" not in rel_doc.parts
                        and not fp.name.endswith((".pyc", ".pyo"))
                        and not any(pt.startswith(".") for pt in rel_doc.parts)
                    ):
                        _zw_file(zf, fp, f"docs/{rel_doc.as_posix()}")
            _zw_str(zf, f"{pkg_rel}/registry.json", json.dumps({"schema": "gewu.pkg-registry/v2", "domains": {}}, ensure_ascii=False, indent=2) + "\n")
            for dm, sel in resolved_domains:
                assert sel is not None
                chosen, exp_ver, ledger_registered, info_v, _ = sel
                _zw_file(zf, chosen, f"{pkg_rel}/archive/{chosen.name}")
                included_zips.append(chosen.name)
                prebundled_info.append({
                    "domain_id": dm, "zip_name": chosen.name, "version": exp_ver,
                    "cli_alias": str(info_v.get("cli_alias") or ""),
                    "pack_sha256_16": str(info_v.get("pack_sha256_16") or ""),
                    "ledger_registered": ledger_registered,
                })
            # Seal a 16-hex integrity manifest over every entry in the same write pass (zero re-extraction).
            space_mf = {
                "schema": "gewu.space-bundle-manifest/v1",
                "bundle": "workspace",
                "version": wb_ver,
                "space_version": space_ver_val,
                "space_id": sp_id_val,
                "created_at": utc_now_iso(),
                "signed_by": signer,
                "note": note,
                "prebundled_domains": prebundled_info,
                "file_count": len(entry_hashes),
                "files": entry_hashes,
            }
            zf.writestr(manifest_zip_rel, json.dumps(space_mf, ensure_ascii=False, indent=2) + "\n")
            zip_file_count += 1
        _place_file_no_overwrite(tmp_wb_zip, zip_path)
    finally:
        if tmp_wb_zip.exists():
            try: tmp_wb_zip.unlink()
            except OSError: pass

    zsha = sha256_16(zip_path.read_bytes())
    deploy_info: Optional[Dict[str, Any]] = None
    deploy_to_raw = str(opts.get("deploy_to") or "").strip()
    if deploy_to_raw:
        try:
            deploy_info = _deploy_workspace_bundle(ws_root=ws_root, zip_path=zip_path, deploy_to=deploy_to_raw, prebundled_info=prebundled_info, pkg_mod=pkg_mod)
        except KernelError as exc_d:
            exc_d.extra = {**exc_d.extra, "packaged": True, "zip_file": f"vol://GewuForge/{forge_scope}/G05-publish/{zip_name}", "zip_sha256_16": zsha}
            raise
    return {
        "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": forge_scope, "action": "publish",
        "data": {
            "bundle": "workspace", "version": wb_ver, "space_version": space_ver_val, "zip_name": zip_name,
            "zip_file": f"vol://GewuForge/{forge_scope}/G05-publish/{zip_name}", "zip_sha256_16": zsha,
            "file_count": zip_file_count, "space_manifest": manifest_zip_rel,
            "prebundled_domains": included_zips, "prebundled_info": prebundled_info,
            "pruned_agents_links": sorted(dict.fromkeys(pruned_agents_links)),
            "signed_by": signer, "note": note,
            **({"adopted_online_domains": adopted_online_domains} if adopted_online_domains else {}),
            **({"used_release_with_online_drift": used_release_drifts} if used_release_drifts else {}),
            **({"deploy": deploy_info} if deploy_info else {}),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已产出纯净工作区空间包 {zip_name}（不含宿主机 .venv/.local/.runtime，预置域包：{len(included_zips)} 个，完整性清单已封存{'，部署自举通过' if deploy_info else ''}）",
            "orbit_next": (["./gewu.command space verify-bundle <zip>"] if not deploy_info else ["./gewu.command space doctor"]) if has_space else ["./wstools/gewu_pkg.command init"],
        },
    }


def _deploy_workspace_bundle(
    *,
    ws_root: Path,
    zip_path: Path,
    deploy_to: str,
    prebundled_info: Sequence[Mapping[str, Any]],
    pkg_mod: Any,
) -> Dict[str, Any]:
    """Bootstrap a published workspace bundle into a fresh directory outside the source workspace.

    Fail-closed: target must be new/empty, outside the source workspace and its data-volume root;
    any extraction/init/doctor/capabilities failure rolls the whole target back (zip is preserved).
    """
    target = Path(deploy_to).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    if target.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", "--deploy-to 目标目录禁止符号链接", halt=True)
    target = target.resolve()
    ws_res = ws_root.resolve()
    vbase_res = _resolve_configured_vbase(ws_root).resolve()
    if target == ws_res or ws_res in target.parents or target in ws_res.parents:
        raise KernelError("E_DEPLOY_TARGET_INVALID", "--deploy-to 目标禁止等于源工作区、位于其内部或为其祖先目录", halt=True)
    if target == vbase_res or vbase_res in target.parents:
        raise KernelError("E_DEPLOY_TARGET_INVALID", "--deploy-to 目标禁止位于数据卷根目录内部，避免污染工程卷", halt=True)
    if target.exists():
        if not target.is_dir():
            raise KernelError("E_DEPLOY_TARGET_INVALID", "--deploy-to 目标已存在且不是目录，拒绝覆盖", halt=True)
        if any(target.iterdir()):
            raise KernelError("E_DEPLOY_TARGET_NOT_EMPTY", "--deploy-to 目标目录非空，拒绝覆盖未知内容（请指定新建或空目录）", halt=True)
    created_ancestors: List[Path] = []
    anc_p = target.parent
    while not anc_p.exists():
        created_ancestors.append(anc_p)
        anc_p = anc_p.parent
    # Fresh clone has no .runtime identity; strip caller session/actor env so bootstrap runs as local operator.
    boot_env = {
        k: v for k, v in os.environ.items()
        if k not in ("OPENCODE", "CLAUDECODE", "AI_AGENT", "AGENT", "GEMINI_CLI")
        and not k.startswith(("GEWU_", "PYTHON", "DYLD_", "LD_", "OPENCODE_", "CLAUDE_", "CODEX_", "CURSOR_", "ANTIGRAVITY_", "WINDSURF_", "TRAE_", "CLINE_", "ROO_CODE_", "GEMINI_CLI_", "COPILOT_AGENT_", "GH_COPILOT_", "AIDER_", "OPENHANDS_", "QODER_", "LINGMA_", "QWEN_CODE_", "CODEBUDDY_", "COMATE_", "KIMI_CLI_", "KIMI_CODE_", "KIMI_AGENT", "DEEPSEEK_CLI_", "DEEPSEEK_AGENT", "CODEGEEX_", "AUTOGLM_", "CODEARTS_", "CATPAW_", "IFLYCODE_"))
    }
    steps: List[Dict[str, Any]] = []

    def _rollback() -> None:
        shutil.rmtree(target, ignore_errors=True)
        for ap in created_ancestors:
            try:
                if ap.is_dir() and not any(ap.iterdir()):
                    ap.rmdir()
            except OSError:
                pass

    def _run_boot(argv: List[str], timeout_s: int, step_name: str) -> Dict[str, Any]:
        p_b = subprocess.run(argv, cwd=str(target), env=boot_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s, check=False)
        out_b = (p_b.stdout or "").strip()
        payload_b: Dict[str, Any] = {}
        if "{" in out_b:
            try:
                payload_b = json.loads(out_b[out_b.index("{"):])
            except json.JSONDecodeError:
                payload_b = {}
        ok_b = p_b.returncode == 0 and bool(payload_b.get("ok"))
        steps.append({"step": step_name, "ok": ok_b})
        if not ok_b:
            detail_b = str(payload_b.get("message") or payload_b.get("error_code") or (p_b.stderr or out_b or "无输出"))
            raise RuntimeError(f"{step_name} 失败：{_OPT_PATH_RE.sub('<redacted-path>', detail_b)[:400]}")
        return payload_b

    try:
        target.mkdir(parents=True, exist_ok=True)
        pkg_mod._safe_extract_zip(zip_path, target)
        gpkg_t = next((p for p in (target / "GewuSpace/tools/gewu_pkg", target / "wstools/gewu_pkg") if p.is_file() and not p.is_symlink()), None)
        if gpkg_t is None or not (target / "gewu").is_file():
            raise RuntimeError("空间包缺少 gewu 网关或 gewu_pkg 管理工具，无法自举")
        boot_pc = _pycache_args(target / ".runtime" / "pycache")
        _run_boot([sys.executable, "-I", "-X", "utf8", *boot_pc, str(gpkg_t), "init", "--by", "User"], 900, "pkg init")
        pl_doc = _run_boot([sys.executable, "-I", "-X", "utf8", *boot_pc, str(target / "gewu"), "space", "doctor"], 120, "space doctor")
        if int(pl_doc.get("checks_passed") or 0) != int(pl_doc.get("checks_total") or -1):
            raise RuntimeError(f"space doctor 未全数通过（{pl_doc.get('checks_passed')}/{pl_doc.get('checks_total')}）")
        for pi in prebundled_info:
            al_d = str(pi.get("cli_alias") or "").strip()
            if not al_d:
                raise RuntimeError(f"预置域 '{pi.get('domain_id')}' 缺少 cli_alias，无法冒烟")
            _run_boot([sys.executable, "-I", "-X", "utf8", *boot_pc, str(target / "gewu"), al_d, "capabilities"], 60, f"{al_d} capabilities")
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired, zipfile.BadZipFile) as exc:
        _rollback()
        raise KernelError(
            "E_DEPLOY_BOOTSTRAP_FAILED",
            f"空间包部署自举失败，目标目录已整体回滚（发行包保留于 G05-publish）：{_OPT_PATH_RE.sub('<redacted-path>', str(exc))[:400]}",
            halt=True,
        ) from exc
    return {
        "deployed": True,
        "target_name": target.name,
        "space_id": str(pl_doc.get("space_id") or ""),
        "steps": steps,
        "online_domains": [str(pi.get("domain_id") or "") for pi in prebundled_info],
    }


def _check_skill_symlink_conflicts(ws_root: Path, domain_dir: Path, domain_id: str) -> None:
    disc = ws_root / ".agents/skills"
    ssrc = domain_dir / "skills"
    if not disc.is_dir() or not ssrc.is_dir():
        return
    for sk_md in sorted(ssrc.glob("*/SKILL.md")):
        sname = sk_md.parent.name
        link_p = disc / sname
        if _is_dir_link(link_p):
            target_s = _read_dir_link(link_p)
            if target_s == f"../../{domain_id}/skills/{sname}" or f"/{domain_id}/skills/" in target_s:
                continue
            target_p = Path(target_s) if Path(target_s).is_absolute() else (disc / target_s)
            if target_p.exists():
                raise KernelError("E_SKILL_CONFLICT", f"技能 '.agents/skills/{sname}' 已归属其他在线域（{target_s}），禁止劫持覆盖")
        elif link_p.exists():
            raise KernelError("E_SKILL_CONFLICT", f"技能路径 '.agents/skills/{sname}' 已被非符号链接实体占用")


def _sync_skill_symlinks(ws_root: Path, domain_dir: Path) -> List[str]:
    disc = ws_root / ".agents/skills"
    ssrc = domain_dir / "skills"
    synced: List[str] = []
    if disc.is_dir() and ssrc.is_dir():
        dom_name = domain_dir.name
        wanted = {sk_md.parent.name for sk_md in sorted(ssrc.glob("*/SKILL.md"))}
        _check_skill_symlink_conflicts(ws_root, domain_dir, dom_name)
        for existing_p in sorted(disc.iterdir()):
            if _is_dir_link(existing_p):
                ts = _read_dir_link(existing_p)
                if (f"/{dom_name}/skills/" in ts or ts.startswith(f"../../{dom_name}/skills/")) and existing_p.name not in wanted:
                    try:
                        _remove_dir_link(existing_p)
                    except OSError as exc:
                        raise KernelError("E_SKILL_SYNC_FAILED", f"清理过期技能链接 '.agents/skills/{existing_p.name}' 失败：{exc}", halt=True) from exc
        for sname in sorted(wanted):
            link_p = disc / sname
            try:
                if _is_dir_link(link_p):
                    _remove_dir_link(link_p)
                if link_p.exists():
                    raise KernelError("E_SKILL_CONFLICT", f"技能路径 '.agents/skills/{sname}' 已被非链接实体占用")
                _create_dir_link(link_p, Path("../..") / dom_name / "skills" / sname, (ssrc / sname).resolve())
                synced.append(sname)
            except KernelError:
                raise
            except OSError as exc:
                raise KernelError("E_SKILL_SYNC_FAILED", f"同步技能链接 '.agents/skills/{sname}' 失败：{exc}", halt=True) from exc
    return synced


def cmd_upgrade_substrate(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    allowed = {"--target", "--space", "--from", "--target-workspace", "--output-dir", "--sync-catalog-tools", "--actor", "-h", "--help"}
    opts = _parse_opts(argv, allowed, "upgrade-substrate")
    if opts.get("help") or opts.get("h"):
        return {"ok": True, "command": "upgrade-substrate", "allowed_flags": sorted(allowed)}
    verify_kernel_admin_if_initialized(runtime.workspace_root, ipc_mode=bool(getattr(runtime, "_ipc_mode", False)), domain_root=runtime.domain_root)

    target_domain = str(opts.get("target") or "").strip()
    if opts.get("space") or target_domain == "GewuSpace":
        import types
        return _space_lifecycle_module(runtime.domain_root).upgrade_space(
            runtime=runtime, engine_mod=types.SimpleNamespace(**globals()), opts=opts,
        )
    if not target_domain or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", target_domain):
        raise KernelError("E_MISSING_TARGET", "upgrade-substrate 须通过 --target 指定合法存量域名，或传入 --space 升级 GewuSpace 控制面")
    if opts.get("output_dir"):
        out_p = Path(str(opts["output_dir"]))
        parent_dir = out_p.resolve() if out_p.is_absolute() else (runtime.workspace_root / out_p).resolve()
    else:
        parent_dir = runtime.workspace_root
    target_dir = assert_within_fence(parent_dir, parent_dir / target_domain)
    if target_dir.is_symlink():
        raise KernelError("E_SYMLINK_REFUSED", f"目标业务域 '{target_domain}' 禁止为符号链接", halt=True)
    if not (target_dir / "DOMAIN.md").is_file() and not (target_dir / "domain.yaml").is_file():
        raise KernelError("E_TARGET_DOMAIN_NOT_FOUND", f"未找到受管格物域 '{target_domain}'")

    # SEC-5: When domain_files_guard=strict, verify existing controlled-asset seal before replacing runtime/
    seal_fp_u = parent_dir / "GewuSpace/packages/seals" / f"{target_domain}.json"
    cm_p_u = parent_dir / "GewuSpace/tools/_common.py"
    if seal_fp_u.is_file() and not seal_fp_u.is_symlink() and cm_p_u.is_file() and not cm_p_u.is_symlink():
        cm_u = _load_local_module("forge_upg_common", cm_p_u)
        dfg_u = str((cm_u.read_space_governance(parent_dir) or {}).get("domain_files_guard") or "off").strip().lower() if hasattr(cm_u, "read_space_governance") else "off"
        if dfg_u == "strict" and hasattr(cm_u, "verify_domain_controlled_assets"):
            da_err_u = cm_u.verify_domain_controlled_assets(parent_dir, target_dir, target_domain)
            if da_err_u is not None:
                raise KernelError(
                    da_err_u[0],
                    f"微内核升级前检测到 '{target_domain}' 既有受控资产封条已漂移，已熔断阻断升级：{da_err_u[2]}",
                    halt=True,
                    extra={"domain": target_domain, "tampered_files": da_err_u[1]},
                )

    substrate_dir = runtime.domain_root / "substrate"
    target_cfg, lint_report = load_and_lint_domain(target_dir, require_full_cartridge=True)
    if not lint_report.ok:
        raise KernelError("E_UPGRADE_INCOMPATIBLE", f"{target_domain} 契约与当前母本不兼容：" + "; ".join(lint_report.errors))
    _assert_target_binding(target_domain, target_cfg, context="微内核升级目录")
    vol_conflicts = _readonly_upgrade_volume_check(substrate_dir, target_dir, parent_dir, target_domain)
    if vol_conflicts:
        raise KernelError("E_UPGRADE_VOLUME_INCOMPATIBLE", f"{target_domain} 存量数据卷与新版微内核不兼容（共 {len(vol_conflicts)} 处冲突）：" + "; ".join(vol_conflicts[:3]), extra={"conflicts": vol_conflicts})

    sync_cat = bool(opts.get("sync_catalog_tools"))
    planned_syncs: List[Tuple[Path, str, bytes, bytes, str]] = []
    synced_catalog_tools: List[str] = []
    skipped_customized_tools: List[str] = []
    unchanged_catalog_tools: List[str] = []
    if sync_cat:
        stock_shas = _collect_stock_catalog_shas(substrate_dir, parent_dir)
        cat_dir = substrate_dir / "tool-catalog"
        for sub_d in ("hooks",):
            s_dir = target_dir / sub_d
            if not s_dir.is_dir():
                continue
            for py_f in sorted(s_dir.glob("*.py")):
                if py_f.is_symlink():
                    raise KernelError("E_SYMLINK_REFUSED", f"{target_domain}/{sub_d}/{py_f.name} 禁止符号链接", halt=True)
                cat_src = cat_dir / py_f.name
                if not cat_src.is_file() or cat_src.is_symlink():
                    continue
                rel_p = f"{sub_d}/{py_f.name}"
                old_b = py_f.read_bytes()
                new_b = cat_src.read_bytes()
                old_h, new_h = sha256_16(old_b), sha256_16(new_b)
                if old_h == new_h:
                    unchanged_catalog_tools.append(rel_p)
                elif old_h in stock_shas.get(py_f.name, set()):
                    planned_syncs.append((py_f, rel_p, old_b, new_b, new_h))
                    synced_catalog_tools.append(rel_p)
                else:
                    skipped_customized_tools.append(rel_p)

    before_owned = _hash_domain_owned_files(target_dir)
    launcher = target_dir / "gewu"
    orig_launcher = launcher.read_bytes() if (launcher.is_file() and not launcher.is_symlink()) else None
    after_holder: Dict[str, Dict[str, str]] = {}
    expected_synced = {rel_p: new_h for _, rel_p, _, _, new_h in planned_syncs}

    def _post_verify() -> None:
        wrote_tools: List[Tuple[Path, bytes]] = []
        try:
            if launcher.is_file() and not launcher.is_symlink():
                atomic_write_text(launcher, DOMAIN_LAUNCHER_STUB)
                os.chmod(launcher, 0o755)
            for dst_f, _, old_b, new_b, _ in planned_syncs:
                atomic_write_text(dst_f, new_b.decode("utf-8"))
                wrote_tools.append((dst_f, old_b))
            if planned_syncs:
                tl_mod = _tool_linter_module(runtime.domain_root)
                sync_errs = [e for dst_f, rel_p, _, _, _ in planned_syncs for e in tl_mod.lint_tool_file(dst_f, rel_p, run_help_probe=True)]
                if sync_errs:
                    raise KernelError("E_TOOL_LINT_FAILED", "同步母本工具后 AST 体检未通过：" + "; ".join(sync_errs))
            after_owned = _hash_domain_owned_files(target_dir)
            after_holder["owned"] = after_owned
            if (
                {k: v for k, v in before_owned.items() if k != "gewu" and k not in expected_synced}
                != {k: v for k, v in after_owned.items() if k != "gewu" and k not in expected_synced}
            ) or any(after_owned.get(rk) != rh for rk, rh in expected_synced.items()):
                raise KernelError("E_DOMAIN_OWNED_MUTATED", "微内核升级异常触碰了业务域自有文件，已自动回滚并阻断", halt=True)
            probe = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", *_pycache_args(parent_dir / ".runtime" / "pycache"), str(target_dir / "runtime/kernel/cli.py"), "ops", "--mode", "verify-firmware"],
                env={**{k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_")) and k not in ("GEWU_VOLUME_MAP", "GEWU_MOUNTS_FILE")}, "GEWU_CARTRIDGE_PATH": str(target_dir), "GEWU_WORKSPACE_ROOT": str(parent_dir)},
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
            )
            if probe.returncode != 0:
                raise KernelError("E_UPGRADE_SMOKE_FAILED", f"升级后固件自检未通过（已自动回滚）：{probe.stdout or probe.stderr}")
        except BaseException:
            for dst_f, old_b in reversed(wrote_tools):
                try:
                    atomic_write_text(dst_f, old_b.decode("utf-8"))
                except OSError:
                    pass
            if orig_launcher is not None and launcher.exists() and not launcher.is_symlink():
                try:
                    launcher.write_bytes(orig_launcher)
                    os.chmod(launcher, 0o755)
                except OSError:
                    pass
            raise

    manifest = inject_sealed_runtime(substrate_dir, target_dir, target_cfg, post_swap_verify=_post_verify)
    after_owned = after_holder.get("owned") or _hash_domain_owned_files(target_dir)
    sync_extra = {
        "synced_catalog_tools": synced_catalog_tools,
        "skipped_customized_tools": skipped_customized_tools,
        "unchanged_catalog_tools": unchanged_catalog_tools,
    } if sync_cat else {}
    sync_note = f"，同步母本工具 {len(synced_catalog_tools)} 个（跳过定制 {len(skipped_customized_tools)} 个）" if sync_cat else ""

    return {
        "ok": True, "guard": "DELIVERY_GATE", "domain": "GewuForge", "scope": "upgrade", "action": "upgrade-substrate",
        "data": {
            "target_domain": target_domain, "substrate_version": manifest["substrate_version"],
            "sealed_firmware_files": len(manifest["files"]), "owned_files_preserved": len(after_owned) - len(synced_catalog_tools),
            "zero_merge_conflict": True,
            **sync_extra,
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已整块原子替换 {target_domain}/runtime/ 至微内核 v{manifest['substrate_version']}（域自有资产原样保留{sync_note}，零代码合并冲突）",
            "orbit_next": [f"./gewu.command {target_cfg['cli_alias']} capabilities"],
        },
    }

