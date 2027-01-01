"""GewuForge workshop diagnostic trial, signal attribution, optimize & pack promotion module (split from engine.py)."""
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

def _load_golden_replay_manifest(trial_data_dir: Path) -> Dict[str, Any]:
    gp = trial_data_dir / "golden_replay/golden-manifest.json"
    if not gp.is_file() or gp.is_symlink():
        return {}
    try:
        obj = json.loads(gp.read_text("utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _attach_synthetic_slices_sidecars(
    call_fn: Any,
    scope: str,
    sroot: Path,
    sys_dir_name: str,
    objects: Mapping[str, Mapping[str, Any]],
    card_ids: Sequence[Tuple[str, str]],
    *,
    touch_stale: bool = False,
) -> bool:
    ok_all = True
    tmp_dir = sroot / sys_dir_name / "tmp/wb-cert-slices"
    created_tmp = False
    try:
        for ot, cid in card_ids:
            sp_o = objects.get(ot) or {}
            si_o = sp_o.get("subitem_index") if isinstance(sp_o.get("subitem_index"), Mapping) else {}
            slots = sp_o.get("attachments") or {}
            sname = str(si_o.get("slot") or "").strip()
            if not isinstance(slots, Mapping) or not sname or sname not in slots or not cid:
                continue
            scfg = slots[sname]
            akind = str(scfg.get("kind") or "file").strip() if isinstance(scfg, Mapping) else "file"
            rc_q, cap_q = call_fn(["query", "--scope", scope, "--id", cid])
            items = (cap_q.get("data") or {}).get("items") or []
            if rc_q != 0 or not items:
                ok_all = False
                continue
            it0 = items[0]
            body = str(it0.get("body") or "").replace("\r\n", "\n")
            bsha = str(it0.get("body_sha256") or "")
            tot_l = max(1, len(body.splitlines()))
            s1_txt = body if body.strip() else "# empty\n"
            s1_sha = sha256_16(s1_txt.encode("utf-8"))
            idx_obj = {
                "schema": "gewu.source-slices/v2",
                "source_id": cid,
                "edition_sha16": bsha,
                "total_lines": tot_l,
                "covered_lines": tot_l,
                "total_chars": len(s1_txt),
                "truncated": False,
                "slice_count": 1,
                "bundles": 0,
                "over_budget_count": 0,
                "slices": [{
                    "id": "S0001", "anchor": "S0001", "full_id": f"{cid}-S0001", "index": 0,
                    "chapter": "全文", "first": 1, "last": tot_l, "chars": len(s1_txt),
                    "budget_exceeded": False, "is_bundle": False,
                    "sha16": s1_sha, "summary": "认证试车语义切片", "text": s1_txt,
                }],
            }
            tmp_dir.mkdir(parents=True, exist_ok=True)
            created_tmp = True
            if akind == "dir":
                rel_sl = f"{sys_dir_name}/tmp/wb-cert-slices/{cid}-slices"
                s_out = sroot / rel_sl
                s_out.mkdir(parents=True, exist_ok=True)
                idx_f = str(si_o.get("index_file") or (scfg.get("json_index_file") if isinstance(scfg, Mapping) else "") or "index.json")
                atomic_write_text(s_out / idx_f, json.dumps(idx_obj, ensure_ascii=False, indent=2) + "\n")
                atomic_write_text(s_out / f"{cid}-TOC.md", f"---\nid: \"{cid}-TOC\"\nsource_id: \"{cid}\"\nslice_count: 1\n---\n# {cid} 切片目录\n\n- [[{cid}-S0001]]\n")
                atomic_write_text(s_out / f"{cid}-S0001.md", f"---\nid: \"{cid}-S0001\"\nsource_id: \"{cid}\"\nslice_id: \"S0001\"\nsha16: \"{s1_sha}\"\n---\n> [[{cid}-TOC|目录]]\n\n{s1_txt}")
            else:
                rel_sl = f"{sys_dir_name}/tmp/wb-cert-slices/{cid}-slices.json"
                atomic_write_text(sroot / rel_sl, json.dumps(idx_obj, ensure_ascii=False, indent=2) + "\n")
            rc_att, _ = call_fn(["put", "--scope", scope, "--id", cid, "--actor", "AuthorAgent", "--attach", f"{sname}={rel_sl}"])
            if rc_att != 0:
                ok_all = False
    finally:
        if created_tmp:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    if touch_stale:
        for _ in range(3):
            rc_st, cap_st = call_fn(["query", "--scope", scope, "--stale-only"])
            sids = list(((cap_st.get("data") or {}).get("stale_cards") or {}).keys()) if rc_st == 0 else []
            if not sids:
                break
            for sid in sids:
                call_fn(["put", "--scope", scope, "--id", sid, "--actor", "AuthorAgent", "--touch-fresh"])
    return ok_all


def _synthesize_cards_batch(objects: Dict[str, Dict[str, Any]], gates_by_id: Dict[str, Dict[str, Any]], *, stateful_open: bool = False, branch_hint: str = "", golden_manifest: Optional[Mapping[str, Any]] = None, pkg_dir: Optional[Path] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    conv_st: Dict[str, str] = {}
    cov_reqs: Dict[str, List[str]] = {}
    for g in gates_by_id.values():
        for ot, alw in (g.get("status_in") or {}).items():
            if isinstance(alw, list) and alw:
                nc = [str(s) for s in alw if str(s) not in ("offline", "retired", "declined", "deferred")]
                conv_st[ot] = nc[0] if nc else str(alw[0])
        for cb in (g.get("covered_by") or []):
            if isinstance(cb, Mapping):
                ev_t = str(cb.get("every") or "").split("[", 1)[0].strip()
                by_t = str(cb.get("by") or "").split("[", 1)[0].strip()
                if ev_t in objects and by_t in objects and ev_t != by_t and ev_t not in cov_reqs.get(by_t, []):
                    cov_reqs.setdefault(by_t, []).append(ev_t)
    trial_seed: Dict[str, Any] = {}
    if pkg_dir is not None and (pkg_dir / "templates/trial-seed.json").is_file() and not (pkg_dir / "templates/trial-seed.json").is_symlink():
        try:
            parsed_ts = json.loads((pkg_dir / "templates/trial-seed.json").read_text("utf-8"))
            if isinstance(parsed_ts, dict):
                trial_seed = parsed_ts
        except (OSError, json.JSONDecodeError):
            trial_seed = {}
    order, rem = [], list(objects.keys())
    while rem:
        prog = False
        for ot in list(rem):
            ups = list(dict.fromkeys([
                *(str(u) for u in (objects[ot].get("upstream_types") or []) if str(u) in objects and str(u) != ot),
                *(u for u in cov_reqs.get(ot, []) if u in objects and u != ot),
            ]))
            if objects[ot].get("role") == "package" and [o for o in rem if o != ot and ot not in [str(u) for u in (objects[o].get("upstream_types") or [])]]:
                continue
            if all(u in order for u in ups):
                order.append(ot)
                rem.remove(ot)
                prog = True
        if not prog:
            order.extend(rem)
            break
    constraints = [ot for ot in order if objects[ot].get("role") == "constraint"]
    roots = [ot for ot in order if not [u for u in (objects[ot].get("upstream_types") or []) if str(u) in objects and str(u) != ot] and objects[ot].get("role") not in ("constraint", "package")]
    pkg_type = next((ot for ot in order if objects[ot].get("role") == "package"), "")
    first_down = next((ot for ot in order if [u for u in (objects[ot].get("upstream_types") or []) if str(u) in objects and str(u) != ot] and ot != pkg_type), roots[0] if roots else order[0])
    dups = [str(u) for u in (objects[first_down].get("upstream_types") or []) if str(u) in roots]
    chosen_root = dups[0] if dups else (roots[0] if roots else order[0])

    _forb_init = COLD_STATUSES | frozenset({"done", "completed", "closed", "cancelled", "archived", "frozen", "approved", "handed_off", "released", "certified"})
    batch, t_sts, tr_steps = [], {}, {}
    for idx, ot in enumerate(order):
        sp, prior = objects[ot], order[:idx]
        sts = [str(s) for s in (sp.get("statuses") or ["active"])]
        if ot in conv_st:
            tst = conv_st[ot]
        elif sp.get("role") != "package":
            _ss = [str(s) for s in (sp.get("settled_statuses") or []) if str(s) not in _forb_init]
            tst = _ss[0] if _ss else sts[0]
        else:
            tst = sts[0]
        if tst == "frozen" and len(sts) > 1: tst = "approved" if "approved" in sts else sts[0]
        t_sts[ot] = tst
        trs_map = sp.get("transitions") or {}
        if stateful_open and "open" in sts:
            ist = "open"
        elif tst != sts[0] and (tst in _forb_init or (trs_map and tst not in [str(x) for x in (trs_map.get(sts[0]) or [])])):
            ist = sts[0]
            if trs_map:
                q_bfs: List[Tuple[str, List[str]]] = [(ist, [])]
                seen_bfs = {ist}
                found_p: List[str] = []
                while q_bfs:
                    cur_s, cur_p = q_bfs.pop(0)
                    for nx_s in (str(x) for x in (trs_map.get(cur_s) or [])):
                        if nx_s == tst:
                            found_p = [*cur_p, nx_s]
                            q_bfs.clear()
                            break
                        if nx_s not in seen_bfs:
                            seen_bfs.add(nx_s)
                            q_bfs.append((nx_s, [*cur_p, nx_s]))
                tr_steps[ot] = found_p or [tst]
            else:
                tr_steps[ot] = [tst]
        else:
            ist = tst
        flds: Dict[str, Any] = {"title": f"{ot} 标准试车样例卡", "status": ist}
        if stateful_open and str(sp.get("prefix") or "").upper() == "SYS": flds["start_commit"] = "0000000"
        enums = sp.get("enums") or {}
        opt_fields = {str(x) for x in (sp.get("optional_fields") or [])}
        for rf_s in (str(r) for r in (sp.get("required_fields") or [])):
            if rf_s in ("title", "status"): continue
            if rf_s == "created_by": flds["created_by"] = "AuthorAgent"
            elif rf_s in enums and enums[rf_s]:
                ev_list = [str(x) for x in enums[rf_s]]
                flds[rf_s] = branch_hint if (branch_hint and branch_hint in ev_list) else ev_list[0]
            elif rf_s == "upstream_ids":
                ups = list(dict.fromkeys([
                    *(str(u) for u in (sp.get("upstream_types") or []) if str(u) in prior),
                    *(u for u in cov_reqs.get(ot, []) if u in prior),
                ]))
                flds["upstream_ids"] = [(f"${u}#S0001" if (u in roots or bool((objects.get(u) or {}).get("subitem_index"))) else f"${u}") for u in ups] or ([f"${chosen_root}#S0001"] if chosen_root != ot else [])
            elif rf_s == "constraint_ids":
                flds["constraint_ids"] = [(f"${c}#S0001" if bool((objects.get(c) or {}).get("subitem_index")) else f"${c}") for c in constraints] if constraints else ([f"${chosen_root}#S0001"] if chosen_root != ot else [])
            elif rf_s == "anchors": flds["anchors"] = ["trial-anchor-main"]
            elif rf_s == "requirement_ids":
                rqs = [f"${m}" for m in prior if m == "requirement"]
                flds["requirement_ids"] = rqs or [f"${m}" for m in prior][:1]
            elif rf_s == "member_ids":
                ms = [f"${m}" for m in prior if objects[m].get("role") != "constraint" and m not in roots]
                flds["member_ids"] = ms or [f"${m}" for m in prior][:1]
            elif rf_s == "delivery_reason": flds["delivery_reason"] = "用户明确不用画：诊断直交分支核验" if branch_hint == "direct" else "默认绘制交互原型交付核验"
            elif rf_s == "write_scope": flds["write_scope"] = ["README.md"]
            else: flds[rf_s] = f"SAMPLE-{rf_s.upper()}"
        if sp.get("role") == "package":
            if "requirement_ids" not in flds and "requirement_ids" in opt_fields and "requirement" in prior:
                flds["requirement_ids"] = ["$requirement"]
            if "member_ids" not in flds and "member_ids" in opt_fields:
                pp_sp = sp.get("package_policy") if isinstance(sp.get("package_policy"), Mapping) else {}
                fm_t = [str(m) for fr in (pp_sp.get("freeze_rules") or []) if isinstance(fr, Mapping) and fr.get("lock") for m in (fr.get("types") or []) if str(m) in prior]
                ms_opt = [f"${m}" for m in fm_t] or [f"${m}" for m in prior if objects[m].get("role") != "constraint" and m not in roots]
                if ms_opt:
                    flds["member_ids"] = ms_opt
        if "upstream_ids" not in flds and (sp.get("upstream_types") or cov_reqs.get(ot)):
            ups_avail = [str(u) for u in (sp.get("upstream_types") or []) if str(u) in prior]
            cov_avail = [u for u in cov_reqs.get(ot, []) if u in prior]
            chosen_ups: List[str] = list(cov_avail)
            if sp.get("role") == "package":
                for u in ups_avail:
                    if u not in chosen_ups:
                        chosen_ups.append(u)
            else:
                if chosen_root in ups_avail and chosen_root not in chosen_ups:
                    chosen_ups.append(chosen_root)
                elif ups_avail and not chosen_ups:
                    chosen_ups.append(ups_avail[0])
            if chosen_ups:
                flds["upstream_ids"] = [(f"${u}#S0001" if (u in roots or bool((objects.get(u) or {}).get("subitem_index"))) else f"${u}") for u in chosen_ups]
        seed_obj = (trial_seed.get("objects") or {}).get(ot) if isinstance(trial_seed.get("objects"), Mapping) else None
        if isinstance(seed_obj, Mapping) and isinstance(seed_obj.get("set"), Mapping):
            for sk_f, sv_f in seed_obj["set"].items():
                if str(sk_f) not in ("status",):
                    flds[str(sk_f)] = sv_f
        bparts = [
            "## S0001 核心条款\n\n本卡用于隔离沙盘端到端认证测试，核验主键寻址与局部子锚点溯源。",
            "## S0002 补充说明\n\n未引用独立章节，用于核验局部修改不触发无关下游重审。",
        ]
        if ot == "theme" and pkg_dir is not None and (pkg_dir / "templates/design-md").is_dir():
            dmd_dir = pkg_dir / "templates/design-md"
            sf_slug = str(flds.get("style_family") or "").strip().replace("_", "-")
            cand_dmds = ([dmd_dir / f"{sf_slug}.md"] if sf_slug else []) + sorted(dmd_dir.glob("*.md"))
            chosen_dmd = next((p for p in cand_dmds if p.is_file() and not p.is_symlink()), None)
            if chosen_dmd is not None:
                dmd_txt = chosen_dmd.read_text("utf-8", errors="replace").replace("\r\n", "\n")
                m_h2 = re.search(r"^##\s+", dmd_txt, flags=re.M)
                if m_h2:
                    bparts.append(dmd_txt[m_h2.start():].strip())
        if sp.get("require_mermaid"):
            bparts.append("## 状态拓扑\n\n```mermaid\nstateDiagram-v2\n    [*] --> open\n    open --> confirmed : 校验通过\n    confirmed --> [*]\n```")
        if ot == "prototype":
            bparts.append('## 离线原型片段\n\n```html\n<div id="trial-anchor-main" data-anchor="trial-anchor-main"><button>提交核验</button></div>\n```')
        bparts.append("## 验收与底线对照表\n\n| 编号 | 输入工况 | 预期动作与修订或拒绝底线 |\n| :--- | :--- | :--- |\n| C-01 | 标准合规输入 | 允许通过 |\n| C-02 | 越界或违规条款 | 拒绝并按底线修订 (reject) |")
        if isinstance(seed_obj, Mapping) and isinstance(seed_obj.get("extra_sections"), list):
            for sec_s in seed_obj["extra_sections"]:
                if str(sec_s).strip():
                    bparts.append(str(sec_s).strip())
        if golden_manifest:
            for req_sec in ((golden_manifest.get("must_sections_by_object") or {}).get(ot) or []):
                if req_sec and req_sec not in "\n\n".join(bparts):
                    h_sec = req_sec if str(req_sec).startswith("#") else f"## {req_sec}"
                    bparts.append(f"{h_sec}\n\n已按伴游纠偏规则补齐本章节核验说明。")
        body_txt = "\n\n".join(bparts) + "\n"
        if golden_manifest:
            for fw_tok in ((golden_manifest.get("forbid_words_by_object") or {}).get(ot) or []):
                if fw_tok:
                    body_txt = body_txt.replace(str(fw_tok), "已确认")
        if flds.get("delivery_mode") == "direct":
            if "delivery_reason" in flds: flds["delivery_reason"] = "用户明确不用画：诊断直交分支核验"
            if "direct_challenge_status" in opt_fields: flds["direct_challenge_status"] = "pass"
            if "direct_challenge_by" in opt_fields: flds["direct_challenge_by"] = "DiagChallenger"
            if "direct_challenge_sha256" in opt_fields: flds["direct_challenge_sha256"] = sha256_16(body_txt.strip())
        batch.append({"alias": f"${ot}", "type": ot, "set": flds, "body": body_txt})
    return batch, {"root_type": chosen_root, "first_downstream_type": first_down, "package_type": pkg_type, "created_order": order, "target_statuses": t_sts, "transition_steps": tr_steps}


_OPT_PATH_RE = re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home|root|private|var/folders|tmp|opt|etc|Volumes|mnt|data)/[^\s\"'<>|]+|(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\s\"'<>|]+")
_OPT_BAD_SCOPE_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\s]')


def _clean_opt_text(raw: Any, max_len: int = 96) -> str:
    s = _OPT_PATH_RE.sub("<redacted-path>", str(raw or ""))
    s = re.sub(r"[`|\r\n\t]+", " ", s)
    for bad_w, rep_w in (("不是", "避免"), ("而是", "改为"), ("底层逻辑", "规则机制"), ("闭环赋能", "流程衔接"), ("深度赋能", "辅助支撑"), ("丝滑体验", "顺畅交互"), ("综上所述", "汇总如下")):
        s = s.replace(bad_w, rep_w)
    s = re.sub(r"[一二三四五六七八九十两双多全百千万]+(?:大|重|维|层|步走|位一体|核心|支柱|抓手|法则|范式|矩阵|引擎|底座|闭环|赋能|抓手)", "关键项", s)
    s = re.sub(r"\s+", " ", s).strip(" -;:，。；：")
    return s[:max_len]


def _execute_diagnostic_trial(
    *,
    pkg_dir: Path,
    substrate_dir: Path,
    trial_data_dir: Path,
    restore_trial_dir: Optional[Path],
    target_cfg: Dict[str, Any],
    gate_order: List[str],
    paths_csv: str,
    segment: str,
    checkpoints_csv: str,
    actor: str,
    cache_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    diag_py = pkg_dir / "tools/trial_drive.py"
    if not diag_py.is_file():
        diag_py = substrate_dir / "tool-catalog/trial_drive.py"
    diag_mod = _load_local_module("forge_trial_drive", diag_py)
    dmeta = diag_mod._parse_contract(pkg_dir)
    try:
        plan = diag_mod.plan_diag(dmeta, paths_csv, segment, checkpoints_csv)
    except ValueError as exc:
        ec = str(exc).split(":", 1)[0].strip() if str(exc).startswith("E_") else "E_INVALID_DIAG_PLAN"
        raise KernelError(ec, str(exc)) from exc

    target_domain = str(target_cfg["domain_id"])
    st_cfg = target_cfg.get("storage") or {}
    is_singleton = str(st_cfg.get("scope_mode") or "scoped_instance") == "singleton"
    sys_dir_name = str(st_cfg.get("system_dir") or "90-system").strip("/")
    scope_prefix = str(st_cfg.get("scope_prefix") or "CASE")
    objects: Dict[str, Dict[str, Any]] = dict(target_cfg.get("objects") or {})
    gates_by_id: Dict[str, Dict[str, Any]] = {str(g["id"]): g for g in (target_cfg.get("gates") or []) if isinstance(g, dict)}
    is_tkt = (target_cfg.get("governance") == "ticket") or any(isinstance(sp.get("status_buckets"), Mapping) and sp["status_buckets"] for sp in objects.values())
    cli_py = pkg_dir / "runtime/kernel/cli.py"
    vol_map = json.dumps({target_domain: str(trial_data_dir)})
    env_base = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "DYLD_", "LD_"))}
    env_base.update({"GEWU_CARTRIDGE_PATH": str(pkg_dir), "GEWU_WORKSPACE_ROOT": str(trial_data_dir), "GEWU_VOLUME_MAP": vol_map, "GEWU_EPHEMERAL_ROOT": str(trial_data_dir)})

    diag_pc = _pycache_args(cache_dir if cache_dir is not None else trial_data_dir.parent / ".pycache")
    forge_self_root_d = Path(__file__).resolve().parents[1]
    _, _, _, pending_k_upg_d = _verify_forge_self_kernel_parity(forge_self_root_d) if (forge_self_root_d / "substrate/VERSION").is_file() else ("", 0, {}, True)
    diag_rt: Optional[KernelRuntime] = None
    if not pending_k_upg_d:
        with _CERT_INPROC_LOCK:
            prev_dinit_env = {k: os.environ.get(k) for k in ("GEWU_CARTRIDGE_PATH", "GEWU_WORKSPACE_ROOT", "GEWU_VOLUME_MAP", "GEWU_EPHEMERAL_ROOT", "GEWU_MOUNT_MODE", "GEWU_ISOLATION_TIER", "GEWU_TRACE_DIR")}
            os.environ["GEWU_CARTRIDGE_PATH"] = str(pkg_dir)
            os.environ["GEWU_WORKSPACE_ROOT"] = str(trial_data_dir)
            os.environ["GEWU_VOLUME_MAP"] = vol_map
            os.environ["GEWU_EPHEMERAL_ROOT"] = str(trial_data_dir)
            for _ck in ("GEWU_MOUNT_MODE", "GEWU_ISOLATION_TIER", "GEWU_TRACE_DIR"):
                os.environ.pop(_ck, None)
            try:
                diag_rt = KernelRuntime(pkg_dir, trial_data_dir)
            finally:
                for _ek, _ev in prev_dinit_env.items():
                    if _ev is None:
                        os.environ.pop(_ek, None)
                    else:
                        os.environ[_ek] = _ev

    def _kcall(args: List[str], stdin_data: str = "") -> Tuple[int, Dict[str, Any]]:
        if diag_rt is None:
            p = subprocess.run([sys.executable, "-I", "-X", "utf8", *diag_pc, str(cli_py), *args], input=stdin_data, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env_base, timeout=45, check=False)
            return p.returncode, (json.loads(p.stdout) if p.stdout.strip().startswith("{") else {"ok": False, "raw": p.stdout})
        with _CERT_INPROC_LOCK:
            prev_dcall_env = {k: os.environ.get(k) for k in ("GEWU_CARTRIDGE_PATH", "GEWU_WORKSPACE_ROOT", "GEWU_VOLUME_MAP", "GEWU_EPHEMERAL_ROOT", "GEWU_MOUNT_MODE", "GEWU_ISOLATION_TIER", "GEWU_TRACE_DIR")}
            os.environ["GEWU_CARTRIDGE_PATH"] = str(pkg_dir)
            os.environ["GEWU_WORKSPACE_ROOT"] = str(trial_data_dir)
            os.environ["GEWU_VOLUME_MAP"] = vol_map
            os.environ["GEWU_EPHEMERAL_ROOT"] = str(trial_data_dir)
            for _ck in ("GEWU_MOUNT_MODE", "GEWU_ISOLATION_TIER", "GEWU_TRACE_DIR"):
                os.environ.pop(_ck, None)
            try:
                try:
                    rc_k, pl_k = diag_rt.execute_request(args, stdin_text=stdin_data)
                except KernelError as exc:
                    gtag = "GUARD: HALTED" if exc.halt else "DELIVERY_GATE"
                    rc_k = 2
                    pl_k = sanitize_paths(
                        {"ok": False, "guard": gtag, "status": gtag, "terminal": exc.halt, "error_code": exc.code, "message": exc.message, **exc.extra},
                        domain_id=pkg_dir.name,
                        scope_id="",
                        workspace_root=trial_data_dir,
                    )
            finally:
                for _ek, _ev in prev_dcall_env.items():
                    if _ev is None:
                        os.environ.pop(_ek, None)
                    else:
                        os.environ[_ek] = _ev
        return rc_k, json.loads(json.dumps(pl_k, ensure_ascii=False))

    def _dcall(args: List[str]) -> Tuple[int, Dict[str, Any]]:
        cmd_args = [args[0], "--domain-dir", str(pkg_dir), *args[1:]] if args else ["--domain-dir", str(pkg_dir)]
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", *diag_pc, str(diag_py), *cmd_args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env_base, timeout=30, check=False)
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip().startswith("{") else {"ok": False, "raw": p.stdout})

    paths_list = list(plan["paths"])
    seg_gates = list(plan["segment"]["gates"])
    up_sp = str(plan["segment"]["upstream_savepoint"] or "")
    scopes_run: List[str] = []
    path_reports: List[Dict[str, Any]] = []
    total_q_items = 0
    all_ok = True

    for p_id in paths_list:
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", p_id).strip("-").upper() or "DEFAULT"
        dsc = "default" if is_singleton else (f"{scope_prefix}-DIAG" if len(paths_list) == 1 else f"{scope_prefix}-DIAG-{slug}")
        scopes_run.append(dsc)
        sroot = (trial_data_dir / f"{target_domain}-data") if is_singleton else (trial_data_dir / f"{target_domain}-data" / dsc)
        if up_sp and restore_trial_dir is not None and not (sroot / sys_dir_name / "tmp/savepoints" / up_sp).is_dir():
            ext_sr = (restore_trial_dir / f"{target_domain}-data") if is_singleton else (restore_trial_dir / f"{target_domain}-data" / dsc)
            if not (ext_sr / sys_dir_name / "tmp/savepoints" / up_sp).is_dir() and (restore_trial_dir / f"{target_domain}-data").is_dir():
                cands_sp = [p for p in sorted((restore_trial_dir / f"{target_domain}-data").iterdir()) if p.is_dir() and (p / sys_dir_name / "tmp/savepoints" / up_sp).is_dir()]
                if cands_sp:
                    ext_sr = cands_sp[0]
            if (ext_sr / sys_dir_name / "tmp/savepoints" / up_sp).is_dir():
                (sroot / sys_dir_name / "tmp/savepoints").mkdir(parents=True, exist_ok=True)
                shutil.copytree(ext_sr / sys_dir_name / "tmp/savepoints" / up_sp, sroot / sys_dir_name / "tmp/savepoints" / up_sp, dirs_exist_ok=True)

        rc_st, cap_st = _dcall(["start", "--scope", dsc, "--path-id", p_id, "--paths", ",".join(paths_list), "--segment", plan["segment"]["label"], "--checkpoints", ",".join(plan["checkpoints"]), "--actor", actor])
        restored_sp = str((cap_st.get("data") or {}).get("restored_from_savepoint") or "")
        pkg_id: Optional[str] = None
        if not restored_sp:
            batch_items, role_ids = _synthesize_cards_batch(objects, gates_by_id, stateful_open=is_tkt, branch_hint=p_id, golden_manifest=_load_golden_replay_manifest(trial_data_dir), pkg_dir=pkg_dir)
            rc_put, cap_put = _kcall(["put", "--scope", dsc, "--batch", "-", "--actor", "AuthorAgent"], stdin_data=json.dumps(batch_items, ensure_ascii=False))
            if rc_put != 0:
                all_ok = False
                path_reports.append({"path_id": p_id, "scope": dsc, "ok": False, "error": str(cap_put.get("message") or cap_put.get("error_code"))})
                continue
            amap = cap_put["data"]["alias_map"]
            if is_tkt:
                t_sts: Dict[str, str] = role_ids.get("target_statuses") or {}
                for ot in role_ids.get("created_order") or []:
                    cid = amap.get(f"${ot}")
                    if not cid:
                        continue
                    pref = str(objects[ot].get("prefix") or "").upper()
                    if pref == "SYS":
                        _, qs = _kcall(["query", "--scope", dsc, "--id", cid])
                        _kcall(["put", "--scope", dsc, "--id", cid, "--actor", "TrialApprover", "--expected-sha", qs["data"]["items"][0]["approval_sha256"], "--set", "pre_review_status=approved"])
                    if t_sts.get(ot, "open") == "done":
                        if pref == "MSG":
                            _kcall(["put", "--scope", dsc, "--id", cid, "--actor", "AuthorAgent", "--set", "status=done"])
                        else:
                            _kcall(["put", "--scope", dsc, "--id", cid, "--actor", "AuthorAgent", "--set", "status=in_progress"])
                            dcmd = ["put", "--scope", dsc, "--id", cid, "--actor", "AuthorAgent", "--set", "status=done"]
                            if pref == "SYS":
                                dcmd += ["--set", "complete_l1=true", "--set", "finish_commit=1111111", "--append-body", "完成反馈：诊断试车通过"]
                            _kcall(dcmd)
            else:
                d_tr_steps: Dict[str, List[str]] = role_ids.get("transition_steps") or {}
                for ot in role_ids.get("created_order") or []:
                    cid = amap.get(f"${ot}")
                    if not cid:
                        continue
                    for st_step in d_tr_steps.get(ot) or []:
                        _kcall(["put", "--scope", dsc, "--id", cid, "--actor", "AuthorAgent", "--set", f"status={st_step}"])
            _attach_synthetic_slices_sidecars(_kcall, dsc, sroot, sys_dir_name, objects, [(ot, amap.get(f"${ot}") or "") for ot in (role_ids.get("created_order") or [])], touch_stale=True)
            pkg_t = role_ids.get("package_type")
            pkg_id = amap.get(f"${pkg_t}") if pkg_t else None
            if up_sp:
                for pre_g in gate_order[: gate_order.index(seg_gates[0])]:
                    gs_p = gates_by_id[pre_g]
                    ga_p = ["--package", pkg_id] if (gs_p.get("gate_scope") == "package" and pkg_id) else []
                    _, rp_p = _kcall(["gate", "--scope", dsc, "--id", pre_g, "--mode", "review-pack", "--focused", *ga_p])
                    if rp_p.get("ok"):
                        vp = {c["id"]: {"verdict": "pass", "note": f"前置门禁 {pre_g} 基线核验 {c['id']} 合规通过"} for c in (rp_p.get("data", {}).get("cards") or []) if not c.get("carried_pass")}
                        if vp or not rp_p.get("data", {}).get("carried_pass_ids"):
                            _kcall(["gate", "--scope", dsc, "--id", pre_g, "--mode", "record-review", "--actor", "DiagReviewer", "--payload", "-", *ga_p], stdin_data=json.dumps({"pack_digest": rp_p["data"]["pack_digest"], "reviewer": "DiagReviewer", "reviewer_ref": "diag-pre", "author": "AuthorAgent", "verdicts": vp}, ensure_ascii=False))
                    if gs_p.get("human_signoff_required"):
                        _kcall(["gate", "--scope", dsc, "--id", pre_g, "--mode", "human-signoff", "--by", "DiagPM", "--note", "baseline", *ga_p])
                    _dcall(["savepoint", "--scope", dsc, "--gate", pre_g])
        else:
            pkg_t = next((ot for ot, sp in objects.items() if sp.get("role") == "package"), "")
            if pkg_t:
                _, qp = _kcall(["query", "--scope", dsc, "--type", pkg_t])
                hits = (qp.get("data") or {}).get("hits") or []
                if hits:
                    pkg_id = str(hits[0]["id"])

        p_ok = (rc_st == 0)
        if not p_ok:
            all_ok = False
        ckpt_queues: Dict[str, Any] = {}
        for gid in seg_gates:
            gs = gates_by_id[gid]
            ga = ["--package", pkg_id] if (gs.get("gate_scope") == "package" and pkg_id) else []
            rc_rp, rp = _kcall(["gate", "--scope", dsc, "--id", gid, "--mode", "review-pack", "--focused", *ga])
            if rc_rp != 0:
                p_ok = False
                all_ok = False
                break
            vmap = {c["id"]: {"verdict": "pass", "note": f"诊断路段 {gid} 核验 {c.get('object_type', idx)}《{c.get('title', idx)}》合规"} for idx, c in enumerate(rp["data"]["cards"]) if not c.get("carried_pass")}
            if vmap or not rp["data"].get("carried_pass_ids"):
                rc_rr, _ = _kcall(["gate", "--scope", dsc, "--id", gid, "--mode", "record-review", "--actor", "DiagReviewer", "--payload", "-", *ga], stdin_data=json.dumps({"pack_digest": rp["data"]["pack_digest"], "reviewer": "DiagReviewer", "reviewer_ref": f"diag-{gid}", "author": "AuthorAgent", "verdicts": vmap}, ensure_ascii=False))
                if rc_rr != 0:
                    p_ok = False
                    all_ok = False
                    break
            if gs.get("human_signoff_required"):
                rc_hs, _ = _kcall(["gate", "--scope", dsc, "--id", gid, "--mode", "human-signoff", "--by", "DiagApprover", "--note", f"diag {gid}", *ga])
                if rc_hs != 0:
                    p_ok = False
                    all_ok = False
                    break
            rc_sp, _ = _dcall(["savepoint", "--scope", dsc, "--gate", gid])
            if rc_sp != 0:
                p_ok = False
                all_ok = False
                break
            if gid in plan["checkpoints"]:
                rc_q, dq_cap = _dcall(["queue", "--scope", dsc, "--checkpoint", gid, "--path-id", p_id])
                if rc_q != 0:
                    p_ok = False
                    all_ok = False
                    break
                dq_data = dq_cap.get("data") or {}
                q_items = list(dq_data.get("items") or [])
                ckpt_queues[gid] = {"count": len(q_items), "item_ids": [it["item_id"] for it in q_items]}
                if gid == plan["checkpoints"][-1]:
                    total_q_items += len(q_items)
        path_reports.append({
            "path_id": p_id,
            "scope": dsc,
            "ok": p_ok,
            "restored_from_savepoint": restored_sp,
            "checkpoints": ckpt_queues,
            "cockpit_rel": f"{target_domain}-data/{sys_dir_name}/tmp/cockpit.html" if is_singleton else f"{target_domain}-data/{dsc}/{sys_dir_name}/tmp/cockpit.html",
            "queue_rel": f"{target_domain}-data/{sys_dir_name}/tmp/diag-queue.json" if is_singleton else f"{target_domain}-data/{dsc}/{sys_dir_name}/tmp/diag-queue.json",
        })

    return {
        "all_paths_ok": all_ok,
        "paths_run": paths_list,
        "scopes": scopes_run,
        "segment": plan["segment"],
        "checkpoints": plan["checkpoints"],
        "total_queue_items": total_q_items,
        "path_reports": path_reports,
    }


def _upsert_markdown_bullets(md_path: Path, section_title: str, bullets: List[str], *, max_lines: int, style_mod: Any, label: str) -> Dict[str, Any]:
    clean_b = [b for b in dict.fromkeys(_clean_opt_text(x, 88) for x in bullets) if b]
    if not clean_b or not md_path.is_file() or md_path.is_symlink():
        return {"applied": False, "status": "skipped", "kept_bullets": [], "dropped_bullets": [], "line_cap": max_lines, "actual_lines": 0, "reason": ""}
    raw = md_path.read_text("utf-8-sig").replace("\r\n", "\n")
    fm, body = "", raw
    if raw.startswith("---\n") and "\n---\n" in raw[4:]:
        ei = raw.find("\n---\n", 4)
        fm, body = raw[: ei + 5], raw[ei + 5 :]
    sec_hdr = f"## {section_title}"
    if sec_hdr in body:
        pre, rest = body.split(sec_hdr, 1)
        trimmed_rest = rest.lstrip("\n")
        m_nxt = re.search(r"^##\s+", trimmed_rest, flags=re.M)
        tail = ("\n\n" + trimmed_rest[m_nxt.start() :].strip()) if m_nxt else ""
        existing_b = [ln[2:].strip().rstrip("。") for ln in (trimmed_rest[: m_nxt.start()] if m_nxt else trimmed_rest).splitlines() if ln.strip().startswith("- ")]
        merged_b = list(dict.fromkeys([*existing_b, *(x.rstrip("。") for x in clean_b)]))
        new_only = [x for x in (b.rstrip("。") for b in clean_b) if x not in existing_b]
        base_body = pre.rstrip() + tail
    else:
        existing_b = []
        merged_b = list(dict.fromkeys(x.rstrip("。") for x in clean_b))
        new_only = list(merged_b)
        base_body = body.rstrip()

    for keep_n in range(min(4, len(merged_b)), 0, -1):
        chosen = merged_b[-keep_n:]
        sec_block = f"\n\n{sec_hdr}\n\n" + "\n".join(f"- {x}。" if not x.endswith(("。", "）", "`")) else f"- {x}" for x in chosen) + "\n"
        cand_body = base_body.rstrip() + sec_block
        cand_full = (fm + "\n" + cand_body.lstrip("\n")) if fm else cand_body.lstrip("\n")
        norm = style_mod.normalize_text(cand_full)
        norm_lines = len(norm.splitlines())
        if norm_lines <= max_lines and not style_mod.check_text(norm, tier=1):
            atomic_write_text(md_path, norm)
            dropped = [b for b in merged_b if b not in chosen]
            st_s = "partial" if dropped else "applied"
            rsn = f"触及 {max_lines} 行反膨胀上限，保留最新 {len(chosen)} 条并溢出 {len(dropped)} 条待人工归并" if dropped else ""
            return {"applied": True, "status": st_s, "kept_bullets": chosen, "dropped_bullets": dropped, "line_cap": max_lines, "actual_lines": norm_lines, "reason": rsn}
    cur_lines = len(raw.splitlines())
    return {
        "applied": False,
        "status": "blocked",
        "kept_bullets": [],
        "dropped_bullets": new_only or merged_b,
        "line_cap": max_lines,
        "actual_lines": cur_lines,
        "reason": f"原文件已达 {cur_lines} 行（反膨胀上限 {max_lines} 行），自动追加被拦截，须人工精简归并",
    }


def _collect_optimization_signals(
    *,
    runtime: Any,
    target_domain: str,
    target_cfg: Dict[str, Any],
    base_sb_dir: Optional[Path],
    source_scope: str,
    feedback_file: str,
    stdin_text: str,
    explicit_note: str,
    terminal_gate: str,
    actor: str = "",
    extra_trial_dvol: Optional[Path] = None,
    scope_root: Optional[Path] = None,
) -> Dict[str, Any]:
    from kernel.cli import _read_trace_entries, _summarize_debug_traces

    st_cfg = target_cfg.get("storage") or {}
    is_singleton = str(st_cfg.get("scope_mode") or "scoped_instance") == "singleton"
    sdir = str(st_cfg.get("system_dir") or "90-system").strip("/")
    cli_alias = str(target_cfg.get("cli_alias") or "").strip()
    if source_scope:
        if source_scope.startswith(("vol://",)):
            source_scope = (source_scope[6:].split("/", 1) + [""])[1].strip("/")
        if not source_scope or source_scope.startswith((".", "_")) or ".." in source_scope or _OPT_BAD_SCOPE_RE.search(source_scope):
            raise KernelError("E_INVALID_SCOPE_ID", f"非法 --source-scope 参数：{source_scope!r}")

    id_mod: Any = None
    id_py = (
        (runtime.workspace_root / "GewuSpace/tools/agent_identity.py")
        if (runtime.workspace_root / "GewuSpace/tools/agent_identity.py").is_file()
        else (runtime.workspace_root / "wstools/agent_identity.py")
    )
    if id_py.is_file() and not id_py.is_symlink():
        try:
            id_mod = _load_local_module("forge_opt_identity", id_py)
        except Exception:
            id_mod = None

    def _can_read_live_scope(sc_id: str) -> Tuple[bool, str, str]:
        if id_mod is None or not hasattr(id_mod, "check_target_scope_read_acl"):
            return True, "", ""
        return id_mod.check_target_scope_read_acl(
            runtime.workspace_root,
            os.environ,
            actor=actor,
            domain_id=target_domain,
            domain_alias=cli_alias,
            target_scope=sc_id,
        )

    trial_dvol = (base_sb_dir / "trial_data" / f"{target_domain}-data") if base_sb_dir is not None else None
    live_dvol = _resolve_configured_vbase(runtime.workspace_root, target_domain) / f"{target_domain}-data"
    cand_dvols: List[Tuple[bool, Path]] = []
    if extra_trial_dvol is not None and extra_trial_dvol.is_dir() and not extra_trial_dvol.is_symlink():
        cand_dvols.append((False, extra_trial_dvol))
    if trial_dvol is not None and trial_dvol.is_dir() and not trial_dvol.is_symlink():
        cand_dvols.append((False, trial_dvol))
    if live_dvol.is_dir() and not live_dvol.is_symlink():
        cand_dvols.append((True, live_dvol))

    # Enforce target-domain per-scope read ACL before touching live scopes (also blocks existence probing)
    if source_scope:
        in_trial = bool(trial_dvol is not None and trial_dvol.is_dir() and (is_singleton or ((trial_dvol / source_scope).is_dir() and not (trial_dvol / source_scope).is_symlink())))
        in_live = bool(live_dvol.is_dir() and not live_dvol.is_symlink() and (is_singleton or ((live_dvol / source_scope).is_dir() and not (live_dvol / source_scope).is_symlink())))
        if in_live or not in_trial:
            ok_acl, code_acl, msg_acl = _can_read_live_scope("default" if is_singleton else source_scope)
            if not ok_acl:
                raise KernelError(code_acl or "E_ACL_DENIED", msg_acl or f"无权读取目标域数据卷 vol://{target_domain}/{source_scope}")

    scope_dirs: List[Tuple[str, str, Path]] = []
    skipped_acl_scopes: List[str] = []
    seen_sr: Set[str] = set()
    for is_live, dv in cand_dvols:
        if dv.is_symlink():
            continue
        vol_kind = "live" if is_live else "trial"
        if is_singleton:
            if is_live:
                ok_acl, code_acl, msg_acl = _can_read_live_scope("default")
                if not ok_acl:
                    if source_scope:
                        raise KernelError(code_acl or "E_ACL_DENIED", msg_acl or f"无权读取目标域数据卷 vol://{target_domain}/default")
                    skipped_acl_scopes.append("default")
                    continue
            rk = str(dv.resolve())
            if rk not in seen_sr:
                seen_sr.add(rk)
                scope_dirs.append((vol_kind, "default", dv))
        elif source_scope:
            sp = dv / source_scope
            if sp.is_dir() and not sp.is_symlink() and str(sp.resolve()) not in seen_sr:
                seen_sr.add(str(sp.resolve()))
                scope_dirs.append((vol_kind, source_scope, sp))
        else:
            for sp in sorted(dv.iterdir()):
                if sp.is_dir() and not sp.is_symlink() and not sp.name.startswith((".", "_")) and str(sp.resolve()) not in seen_sr:
                    if is_live:
                        ok_acl, _, _ = _can_read_live_scope(sp.name)
                        if not ok_acl:
                            skipped_acl_scopes.append(sp.name)
                            continue
                    seen_sr.add(str(sp.resolve()))
                    scope_dirs.append((vol_kind, sp.name, sp))

    traces: List[Dict[str, Any]] = []
    revise_notes: List[Dict[str, str]] = []
    feedbacks: List[Dict[str, Any]] = []
    scanned_scopes: List[str] = []
    for vol_kind, sc_name, sr in scope_dirs:
        scanned_scopes.append(sc_name)
        es, _ = _read_trace_entries(sr / sdir / "logs/trace-debug.jsonl")
        traces.extend(es)
        seen_rev: Set[Tuple[str, str]] = set()
        rv_dir = sr / sdir / "state/reviews"
        for rf in (sorted(rv_dir.glob("*.json")) if rv_dir.is_dir() else []):
            if rf.is_symlink():
                continue
            gid_r = rf.stem.split("-", 1)[0]
            try:
                robj = json.loads(rf.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for cid, vd in ((robj.get("verdicts") or {}).items()):
                vst = vd.get("verdict") if isinstance(vd, dict) else vd
                if str(vst or "").lower() == "revise":
                    nt = _clean_opt_text(vd.get("note") if isinstance(vd, dict) else "", 88)
                    seen_rev.add((gid_r, str(cid)))
                    revise_notes.append({"gate_id": gid_r, "card_id": str(cid), "note": nt or "盲审要求补充边界与证据", "volume_kind": vol_kind, "source_scope": sc_name})
        for te in es:
            if str(te.get("error_code") or "") in ("E_BLIND_REVIEW_REVISE", "E_REVIEW_ESCALATED_3_ROUNDS"):
                av = list(te.get("argv") or [])
                gid_t = str(av[av.index("--id") + 1]) if ("--id" in av and av.index("--id") + 1 < len(av)) else terminal_gate
                nt_t = _clean_opt_text(te.get("summary") or te.get("failed_rule") or "", 88) or "历史盲审打回返修信号"
                for bid in (list(te.get("blame_ids") or []) or [gid_t]):
                    if (gid_t, str(bid)) not in seen_rev:
                        seen_rev.add((gid_t, str(bid)))
                        revise_notes.append({"gate_id": gid_t, "card_id": str(bid), "note": nt_t, "volume_kind": vol_kind, "source_scope": sc_name})
        fb_f = sr / sdir / "logs/diag-feedback.jsonl"
        if fb_f.is_file() and not fb_f.is_symlink():
            for ln in fb_f.read_text("utf-8", errors="replace").splitlines():
                if ln.strip():
                    try:
                        fo = json.loads(ln)
                        if isinstance(fo, dict):
                            fo_c = dict(fo)
                            fo_c["_source_scope"] = str(fo_c.get("scope") or sc_name)
                            fo_c["_vol_kind"] = str(fo_c.get("volume_kind") or vol_kind)
                            feedbacks.append(fo_c)
                    except json.JSONDecodeError:
                        pass

    if feedback_file:
        if feedback_file == "-":
            raw_fb = stdin_text
        else:
            fp = Path(feedback_file)
            if fp.is_absolute():
                if runtime._is_tier_locked():
                    raise KernelError("E_TIER_HOST_FILE_FORBIDDEN", "Tier>=2 隔离下 --feedback-file 禁止读取宿主机绝对路径", halt=True)
                raise KernelError("E_BOUNDARY_ESCAPE", "参数 '--feedback-file' 禁止读取作用域围墙外绝对路径，请改用作用域内相对路径或 '-' 走标准输入", halt=True)
            fb_fence = scope_root if scope_root is not None else runtime.workspace_root
            fp_safe = assert_within_fence(fb_fence, fb_fence / feedback_file, allow_missing_leaf=False)
            if not fp_safe.is_file():
                raise KernelError("E_INPUT_FILE_READ", "--feedback-file 目标不是普通文件")
            raw_fb = fp_safe.read_text("utf-8-sig")
        ext_fbs: List[Dict[str, Any]] = []
        try:
            stripped_fb = raw_fb.strip()
            if stripped_fb.startswith("["):
                arr = json.loads(stripped_fb)
                if isinstance(arr, list):
                    ext_fbs.extend(x for x in arr if isinstance(x, dict))
            elif stripped_fb:
                try:
                    single_obj = json.loads(stripped_fb)
                    if isinstance(single_obj, dict):
                        ext_fbs.append(single_obj)
                    elif isinstance(single_obj, list):
                        ext_fbs.extend(x for x in single_obj if isinstance(x, dict))
                except json.JSONDecodeError:
                    for ln in raw_fb.splitlines():
                        if ln.strip():
                            fo = json.loads(ln)
                            if isinstance(fo, dict):
                                ext_fbs.append(fo)
        except json.JSONDecodeError as exc:
            raise KernelError("E_INVALID_FEEDBACK_JSON", f"--feedback-file 内容不是合法 JSON 或 JSONL：{exc}") from exc
        for efb in ext_fbs:
            efc = dict(efb)
            efc["_source_scope"] = str(efc.get("scope") or "external")
            efc["_vol_kind"] = str(efc.get("volume_kind") or "external")
            feedbacks.append(efc)

    if explicit_note.strip():
        feedbacks.append({
            "_source_scope": "cli-note",
            "_vol_kind": "cli",
            "path_id": "cli-note",
            "item_id": f"{terminal_gate}-NOTE",
            "checkpoint": terminal_gate,
            "choice": "E",
            "choice_label": "其他建议",
            "target": "custom_mof",
            "is_other": True,
            "note": _clean_opt_text(explicit_note, 96),
            "by": "User",
        })

    # Phase 3: Aggregate implicit user corrections & Watchdog halts from `.runtime/copilot-ledger/*.jsonl` (read-only, ACL-checked)
    cp_signals: Dict[str, Any] = {"turns_scanned": 0, "interrupted_count": 0, "watchdog_kills": 0, "correction_count": 0, "turn_ids": []}
    cp_ldir = runtime.workspace_root / ".runtime/copilot-ledger"
    cp_corr_re = re.compile(r"(?:不对|错了|重做|重新来|别改|不要改|不要这么|撤销|改错了|理解错了|不是这样|(?i:\b(?:wrong|revert|undo|stop doing|don'?t do that)\b))")
    if cp_ldir.is_dir() and not is_link_or_junction(cp_ldir):
        cp_added = 0
        for cp_f in sorted(cp_ldir.glob("*.jsonl")):
            if not cp_f.is_file() or is_link_or_junction(cp_f):
                continue
            for cp_ln in cp_f.read_text("utf-8", errors="replace").splitlines():
                if not cp_ln.strip().startswith("{"):
                    continue
                try:
                    co = json.loads(cp_ln)
                except json.JSONDecodeError:
                    continue
                if not isinstance(co, dict):
                    continue
                if str(co.get("domain") or "").strip().casefold() != target_domain.casefold():
                    continue
                c_sc = str(co.get("scope") or "default").strip() or "default"
                if source_scope and c_sc != source_scope:
                    continue
                ok_ca, _, _ = _can_read_live_scope(c_sc)
                if not ok_ca:
                    if c_sc not in skipped_acl_scopes:
                        skipped_acl_scopes.append(c_sc)
                    continue
                cp_signals["turns_scanned"] += 1
                c_tid = str(co.get("turn_id") or "")
                if bool(co.get("interrupted")):
                    cp_signals["interrupted_count"] += 1
                c_wd = co.get("watchdog") if isinstance(co.get("watchdog"), Mapping) else {}
                if c_wd.get("triggered") or c_wd.get("action") == "kill":
                    cp_signals["watchdog_kills"] += 1
                    if c_tid:
                        cp_signals["turn_ids"].append(c_tid)
                    if cp_added < 4:
                        cp_added += 1
                        feedbacks.append({
                            "_source_scope": c_sc,
                            "_vol_kind": "copilot",
                            "path_id": "copilot-watchdog",
                            "item_id": f"WD-{c_tid or cp_added}",
                            "checkpoint": terminal_gate,
                            "choice": "B",
                            "choice_label": "Watchdog熔断防线",
                            "target": "skill_rule",
                            "note": _clean_opt_text(f"副驾熔断({c_wd.get('code') or 'WD'}): {c_wd.get('detail') or ''}", 88),
                            "by": "Watchdog",
                        })
                u_p = str(co.get("user_prompt") or "").strip()
                if u_p and not u_p.startswith("/") and cp_corr_re.search(u_p):
                    cp_signals["correction_count"] += 1
                    if c_tid and c_tid not in cp_signals["turn_ids"]:
                        cp_signals["turn_ids"].append(c_tid)
                    if cp_added < 4:
                        cp_added += 1
                        feedbacks.append({
                            "_source_scope": c_sc,
                            "_vol_kind": "copilot",
                            "path_id": "copilot-correction",
                            "item_id": f"CP-{c_tid or cp_added}",
                            "checkpoint": terminal_gate,
                            "choice": "C",
                            "choice_label": "副驾隐性纠偏",
                            "target": "usecase_skill",
                            "note": _clean_opt_text(f"用户纠偏({c_tid or 'turn'}): {u_p[:72]}", 88),
                            "by": "User",
                        })

    # R3-09: Deduplicate strictly within (volume_kind, source_scope, path_id, checkpoint, item_id) so trial vs live same-name scopes never collide
    latest_by_key: Dict[Tuple[str, str, str, str, str], Dict[str, Any]] = {}
    for idx_f, fb in enumerate(feedbacks):
        vol_k = str(fb.get("_vol_kind") or fb.get("volume_kind") or "external")
        sc_k = str(fb.get("_source_scope") or fb.get("scope") or "external")
        path_k = str(fb.get("path_id") or "default")
        ckpt_k = str(fb.get("checkpoint") or "")
        iid_k = str(fb.get("item_id") or f"fb-{idx_f}")
        latest_by_key[(vol_k, sc_k, path_k, ckpt_k, iid_k)] = fb
    dedup_fb = [
        {k: v for k, v in f.items() if k not in ("_source_scope", "_vol_kind")}
        | {"source_scope": str(f.get("_source_scope") or "external"), "volume_kind": str(f.get("_vol_kind") or f.get("volume_kind") or "external")}
        for f in latest_by_key.values()
    ]
    actionable_fb = [f for f in dedup_fb if str(f.get("choice") or "A").upper() != "A" or str(f.get("note") or "").strip()]
    return {
        "scanned_scopes": list(dict.fromkeys(scanned_scopes)),
        "scanned_scope_sources": [{"volume_kind": vk, "scope": sn} for vk, sn, _ in scope_dirs],
        "skipped_acl_scopes": list(dict.fromkeys(skipped_acl_scopes)),
        "trace_diagnostics": _summarize_debug_traces(traces),
        "revise_notes": revise_notes,
        "feedback_raw_total": len(feedbacks),
        "feedback_total": len(dedup_fb),
        "feedback_dedup_replaced": len(feedbacks) - len(dedup_fb),
        "actionable_feedback": actionable_fb,
        "copilot_signals": cp_signals,
    }


def cmd_optimize(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    allowed = {
        "--target", "--scope", "--source-scope", "--from-sandbox", "--sandbox", "--overwrite",
        "--feedback-file", "--from-trial", "--from-audit", "--note", "--trial", "--run-trial", "--run-certify", "--segment",
        "--paths", "--checkpoints", "--space-version", "--rehearsal", "--actor", "-h", "--help",
    }
    opts = _parse_opts(argv, allowed, "optimize")
    if opts.get("help") or opts.get("h"):
        return {"ok": True, "command": "optimize", "allowed_flags": sorted(allowed)}

    target_domain = str(opts.get("target") or "").strip()
    if target_domain == "GewuSpace":
        import types
        return _space_lifecycle_module(runtime.domain_root).optimize_space(
            runtime=runtime, engine_mod=types.SimpleNamespace(**globals()), opts=opts,
        )
    if not target_domain or not re.fullmatch(r"[A-Z][A-Za-z0-9_-]{2,40}", target_domain):
        raise KernelError("E_INVALID_TARGET", "optimize 须通过 --target 指定合法业务域名或 GewuSpace")
    if target_domain == "GewuForge":
        raise KernelError("E_FORBIDDEN_TARGET", "禁止以母机自身 GewuForge 作为 optimize 目标")

    extra_notes: List[str] = [str(opts.get("note") or "").strip()] if opts.get("note") else []
    src_trial_id = ""
    src_audit_id = ""
    extra_trial_dvol: Optional[Path] = None
    if opts.get("from_trial"):
        th = _forge_objects_module(runtime.domain_root).load_trial_handoff_bundle(runtime.workspace_root, str(opts["from_trial"]), allow_live_run=True)
        src_trial_id = th["trial_id"]
        if th.get("trial_runs_dir"):
            cand_td = Path(th["trial_runs_dir"]) / f"{target_domain}-data"
            if cand_td.is_dir() and not cand_td.is_symlink():
                extra_trial_dvol = cand_td
        fb_t = th.get("feedback") or {}
        if fb_t.get("summary"):
            extra_notes.append(f"SandboxTrial({src_trial_id}): {fb_t['summary']}")
        for it in (fb_t.get("recommendations") or [])[:5]:
            extra_notes.append(str(it))
    if opts.get("from_audit"):
        aud_rep, aud_uri = _forge_objects_module(runtime.domain_root).load_audit_handoff_report(
            runtime.workspace_root, from_audit_ref=str(opts["from_audit"]), target_domain=target_domain
        )
        src_audit_id = str(opts["from_audit"]).strip()
        for rem in (aud_rep.get("remediation_summary") or [])[:5]:
            extra_notes.append(f"GewuAudit({aud_uri}): {rem}")
    if extra_notes:
        opts["note"] = "；".join(x for x in extra_notes if x)[:600]

    raw_tmode = str(opts.get("trial") or ("certify" if (opts.get("run_certify") or opts.get("run_trial")) else ("trial" if (opts.get("segment") or opts.get("paths") or opts.get("checkpoints")) else "none"))).strip().lower()
    trial_mode = {"full": "certify", "diagnose": "trial"}.get(raw_tmode, raw_tmode)
    if trial_mode not in ("none", "certify", "trial"):
        raise KernelError("E_INVALID_TRIAL_MODE", f"未知的 --trial 取值 '{raw_tmode}'（可选：none | trial | certify）")

    forge_scope = _forge_scope_for_target(target_domain, opts.get("scope"), runtime=runtime, rehearsal=opts.get("rehearsal"))
    actor = str(opts.get("actor") or "ForgeOptimizer")
    style_mod = _style_module(runtime.domain_root)
    linter_mod = _tool_linter_module(runtime.domain_root)
    substrate_dir = runtime.domain_root / "substrate"
    store, geng, scope_root = _open_forge_volume(runtime, forge_scope, opts.get("rehearsal"))
    with _workshop_lock(scope_root):
        opt_res = _optimize_in_lock(
            runtime=runtime, opts=opts, stdin_text=stdin_text, target_domain=target_domain,
            forge_scope=forge_scope, actor=actor, style_mod=style_mod, linter_mod=linter_mod,
            substrate_dir=substrate_dir, store=store, geng=geng, scope_root=scope_root,
            extra_trial_dvol=extra_trial_dvol,
        )
        _forge_objects_module(runtime.domain_root).sync_forge_scope_meta(
            scope_root, forge_scope, target_domain=target_domain, cli_alias=str(opt_res.get("cli_alias") or ""),
            target_kind="domain", project_status="drafting",
            source_trial_id=src_trial_id, source_audit_id=src_audit_id,
            latest_sandbox=str(opt_res.get("sandbox_id") or ""), actor=actor, rehearsal=opts.get("rehearsal"),
        )
    base_sb_id = opt_res["base_sandbox_id"]
    next_sb_id = opt_res["sandbox_id"]
    cli_alias = opt_res["cli_alias"]
    disc_id = opt_res["discussion_id"]
    mof_id = opt_res["mof_id"]
    rt_manifest = opt_res["rt_manifest"]
    sigs = opt_res["sigs"]
    tdiag = sigs["trace_diagnostics"]
    act_fb = sigs["actionable_feedback"]
    rev_notes = sigs["revise_notes"]
    applied_changes = opt_res["applied_changes"]
    deferred_changes = opt_res["deferred_changes"]
    opt_status = opt_res["optimization_status"]

    trial_out: Optional[Dict[str, Any]] = None
    if trial_mode != "none":
        t_argv = ["--target", target_domain, "--scope", forge_scope, "--sandbox", next_sb_id, "--actor", actor]
        if opts.get("rehearsal"):
            t_argv.extend(["--rehearsal", str(opts["rehearsal"])])
        if trial_mode == "trial":
            if base_sb_id:
                t_argv.extend(["--restore-sandbox", base_sb_id])
            for fk, fn in (("segment", "--segment"), ("paths", "--paths"), ("checkpoints", "--checkpoints")):
                if opts.get(fk):
                    t_argv.extend([fn, str(opts[fk])])
            trial_out = cmd_trial(runtime=runtime, argv=t_argv)
        else:
            trial_out = cmd_certify(runtime=runtime, argv=t_argv)

    ok_ret = True if trial_out is None else bool(trial_out.get("ok", True))
    nxt_cmds = (
        list((trial_out.get("capsule") or {}).get("orbit_next") or [])
        if trial_out is not None
        else [
            f"./gewu.command forge trial start --target {target_domain} --scope {forge_scope} --sandbox {next_sb_id}",
            f"./gewu.command forge certify --target {target_domain} --scope {forge_scope} --sandbox {next_sb_id}",
        ]
    )
    return {
        "ok": ok_ret,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": forge_scope,
        "action": "optimize",
        "data": {
            "target_domain": target_domain,
            "cli_alias": cli_alias,
            "base_sandbox_id": base_sb_id,
            "sandbox_id": next_sb_id,
            "discussion_id": disc_id,
            "mof_id": mof_id,
            "substrate_version": rt_manifest["substrate_version"],
            "scanned_scopes": sigs["scanned_scopes"],
            "scanned_scope_sources": sigs.get("scanned_scope_sources") or [],
            "skipped_acl_scopes": sigs.get("skipped_acl_scopes") or [],
            "signals": {
                "sampled_traces": tdiag["sampled_entries"],
                "param_fix_count": tdiag["param_fix_count"],
                "param_fix_rate": tdiag["param_fix_rate"],
                "error_codes": tdiag["error_codes"],
                "blind_revise_count": len(rev_notes),
                "feedback_raw_total": sigs.get("feedback_raw_total", sigs["feedback_total"]),
                "feedback_total": sigs["feedback_total"],
                "feedback_dedup_replaced": sigs.get("feedback_dedup_replaced", 0),
                "actionable_feedback_count": len(act_fb),
                "copilot_turns_scanned": int((sigs.get("copilot_signals") or {}).get("turns_scanned") or 0),
                "copilot_interrupted": int((sigs.get("copilot_signals") or {}).get("interrupted_count") or 0),
                "copilot_watchdog_kills": int((sigs.get("copilot_signals") or {}).get("watchdog_kills") or 0),
                "copilot_corrections": int((sigs.get("copilot_signals") or {}).get("correction_count") or 0),
            },
            "optimization_status": opt_status,
            "applied_changes": applied_changes,
            "deferred_changes": deferred_changes,
            "sandbox_uri": f"vol://GewuForge/{forge_scope}/G03-sandbox/{next_sb_id}/domain_pkg",
            **({"trial_result": trial_out["data"]} if trial_out is not None else {}),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": f"已聚合轨迹与走查反馈生成 {target_domain} 优化议案 {disc_id} 及沙盘 G03-sandbox/{next_sb_id}/（状态={opt_status}，落盘变更 {len(applied_changes)} 项{f'，超预算待人工归并 {len(deferred_changes)} 项' if deferred_changes else ''}，联动试车={trial_mode}）",
            "orbit_next": nxt_cmds,
        },
    }


def _optimize_in_lock(
    *,
    runtime: Any, opts: Dict[str, Any], stdin_text: str, target_domain: str,
    forge_scope: str, actor: str, style_mod: Any, linter_mod: Any,
    substrate_dir: Path, store: IDStore, geng: GateEngine, scope_root: Path,
    extra_trial_dvol: Optional[Path] = None,
) -> Dict[str, Any]:
    _assert_scope_single_target(store, scope_root, target_domain)
    pre_cards = store.scan_cards()
    pre_mof = _pick_active_mof(pre_cards, target_domain)
    if pre_mof is not None and pre_mof.meta.get("frozen_by_package"):
        if str(pre_mof.meta.get("frozen_by_package") or "").strip() != "GATE-G04":
            raise KernelError("E_CARD_FROZEN", f"议案卡片 {pre_mof.id} 已被外部交付包冻结，须先解冻后再演进", blame_ids=[pre_mof.id])
        verify_kernel_admin_if_initialized(
            runtime.workspace_root,
            ipc_mode=bool(getattr(runtime, "_ipc_mode", False)),
            consume_once=False,
            domain_root=runtime.domain_root,
        )

    sb_cands = _list_ready_sandboxes(scope_root)
    base_sb_id = ""
    base_sb_dir: Optional[Path] = None
    if opts.get("from_sandbox"):
        base_sb_id = _latest_sandbox_id(scope_root, opts["from_sandbox"])
        base_sb_dir = _resolve_sandbox_dir(scope_root, base_sb_id)
        _verify_sandbox_provenance(scope_root, base_sb_dir, base_sb_id, target_domain)
        src_pkg_dir = base_sb_dir / "domain_pkg"
    elif sb_cands:
        base_sb_id = sb_cands[-1]
        base_sb_dir = _resolve_sandbox_dir(scope_root, base_sb_id)
        _verify_sandbox_provenance(scope_root, base_sb_dir, base_sb_id, target_domain)
        src_pkg_dir = base_sb_dir / "domain_pkg"
    else:
        src_pkg_dir = assert_within_fence(runtime.workspace_root, runtime.workspace_root / target_domain)
    if not (src_pkg_dir / "DOMAIN.md").is_file() and not (src_pkg_dir / "domain.yaml").is_file():
        raise KernelError("E_OPTIMIZE_SOURCE_MISSING", f"未找到 {target_domain} 的基准沙盘或在线域包，请先执行 forge draft", recovery=["forge", "draft", "--target", target_domain])
    _assert_no_symlinks_in_tree(src_pkg_dir, f"{target_domain} 优化基准目录")

    base_cfg, base_rep = load_and_lint_domain(src_pkg_dir, require_full_cartridge=True)
    if not base_rep.ok:
        raise KernelError("E_OPTIMIZE_BASE_INVALID", "基准域契约存在错误：" + "; ".join(base_rep.errors[:3]))
    _assert_target_binding(target_domain, base_cfg, mof_card=pre_mof, context=f"优化基准 {base_sb_id or 'online'}")

    gate_order = list(base_rep.gate_order)
    gates_by_id: Dict[str, Dict[str, Any]] = {str(g["id"]): g for g in (base_cfg.get("gates") or []) if isinstance(g, dict)}
    cli_alias = str(base_cfg.get("cli_alias") or target_domain.lower())
    sigs = _collect_optimization_signals(
        runtime=runtime,
        target_domain=target_domain,
        target_cfg=base_cfg,
        base_sb_dir=base_sb_dir,
        source_scope=str(opts.get("source_scope") or "").strip(),
        feedback_file=str(opts.get("feedback_file") or "").strip(),
        stdin_text=stdin_text,
        explicit_note=str(opts.get("note") or ""),
        terminal_gate=gate_order[-1],
        actor=actor,
        extra_trial_dvol=extra_trial_dvol,
        scope_root=scope_root,
    )
    tdiag = sigs["trace_diagnostics"]
    act_fb: List[Dict[str, Any]] = sigs["actionable_feedback"]
    rev_notes: List[Dict[str, str]] = sigs["revise_notes"]

    next_sb_id, final_sb_dir, next_sb_dir, is_overwrite = _reserve_sandbox_dir(
        scope_root,
        opts.get("sandbox"),
        overwrite=bool(opts.get("overwrite")),
        min_after=(base_sb_id if not opts.get("sandbox") else ""),
        target_domain=target_domain,
    )
    old_sb_swap: Optional[Path] = None
    swapped_overwrite = False
    try:
        new_pkg_dir = next_sb_dir / "domain_pkg"
        new_trial_dir = next_sb_dir / "trial_data"
        shutil.copytree(src_pkg_dir, new_pkg_dir, ignore=_ignore_cleanroom, symlinks=False)
        new_trial_dir.mkdir(parents=True, exist_ok=True)
        if base_sb_dir is not None and (base_sb_dir / "trial_data/golden_replay/golden-manifest.json").is_file():
            (new_trial_dir / "golden_replay").mkdir(parents=True, exist_ok=True)
            shutil.copy2(base_sb_dir / "trial_data/golden_replay/golden-manifest.json", new_trial_dir / "golden_replay/golden-manifest.json")

        applied_changes: List[Dict[str, str]] = []
        deferred_changes: List[Dict[str, Any]] = []
        if (new_pkg_dir / "tools").is_dir():
            for _tp in sorted((new_pkg_dir / "tools").glob("*.py")):
                if _tp.name in linter_mod.STD_OPS_TOOLS:
                    _tp.unlink()
                    applied_changes.append({"file": f"tools/{_tp.name}", "reason": "去物化通用运维工具（统一走 GewuSpace/tools/std-ops/）"})
        if (new_pkg_dir / "skills").is_dir():
            for _sd in sorted((new_pkg_dir / "skills").iterdir()):
                if _sd.is_dir() and not _sd.is_symlink() and _sd.name.startswith(f"{cli_alias}-") and _sd.name[len(cli_alias) + 1 :] in linter_mod.GENERIC_SKILL_SUFFIXES:
                    shutil.rmtree(_sd, ignore_errors=True)
                    applied_changes.append({"file": f"skills/{_sd.name}", "reason": "去物化跨城通用运维技能"})
        if not (new_pkg_dir / "blueprint.yaml").is_file() and (new_pkg_dir / "DOMAIN.md").is_file() and (new_pkg_dir / "schema").is_dir():
            _bp_opt_mod = _load_local_module("forge_bp_compiler_opt", runtime.domain_root / "workshop/blueprint_compiler.py")
            atomic_write_text(new_pkg_dir / "blueprint.yaml", _bp_opt_mod.bootstrap_blueprint_from_existing_schema(new_pkg_dir))
            _bp_opt_mod.compile_domain_blueprint(new_pkg_dir, check_only=False)
            applied_changes.append({"file": "blueprint.yaml", "reason": "生成单文件域蓝图并锁定编译态 schema/*"})

        rubric_bullets_by_gate: Dict[str, List[str]] = {}
        skill_bullets: List[str] = []
        for rn in rev_notes[:4]:
            gid_r = rn["gate_id"] if rn["gate_id"] in gates_by_id else gate_order[0]
            rubric_bullets_by_gate.setdefault(gid_r, []).append(f"盲审高频返修核查：{rn['note']}")

        for ec, cnt in list((tdiag.get("error_codes") or {}).items())[:4]:
            if ec == "E_UNKNOWN_FIELD":
                skill_bullets.append(f"字段防错（历史触发 {cnt} 次 {ec}）：落盘前先调 put --template 核对受控字段白名单")
            elif ec in ("E_ILLEGAL_TRANSITION", "E_ILLEGAL_INITIAL_STATUS"):
                skill_bullets.append(f"状态防错（历史触发 {cnt} 次 {ec}）：严格按声明式状态流转跃迁，禁止越态直改")
            elif ec == "E_OPEN_QUESTIONS_BLOCKED":
                skill_bullets.append("过门前先以 resolve-question 清零必答疑问并生成外置决议记录")
            else:
                skill_bullets.append(f"高频报错避坑（{ec} 触发 {cnt} 次）：按返回胶囊 recovery_argv 校准命令参数")

        for fb in act_fb:
            ch = str(fb.get("choice") or "E").upper()
            tgt = str(fb.get("target") or "custom_mof")
            ck = str(fb.get("checkpoint") or gate_order[-1])
            if ck not in gates_by_id:
                ck = gate_order[-1]
            nt = _clean_opt_text(fb.get("note") or fb.get("choice_label") or "", 84)
            cid = _clean_opt_text(fb.get("card_id") or fb.get("object_type") or ck, 24)
            if tgt == "upstream_schema_and_gate" or (ch == "C" and ck == gate_order[-1] and len(gate_order) >= 2):
                up_idx = max(0, gate_order.index(ck) - 1)
                up_g = gate_order[up_idx]
                rubric_bullets_by_gate.setdefault(up_g, []).append(f"上游溯源补强（源自 {cid} 反馈）：{nt or '禁止放行缺少关键依据与边界的单薄卡片'}")
                skill_bullets.append(f"源头采集补强（关联 {up_g}）：{nt or '在源头与中游卡片补齐关键属性后再推进终稿'}")
            elif tgt in ("skills_and_rubric_terminal", "schema_meta_and_skill"):
                rubric_bullets_by_gate.setdefault(ck, []).append(f"交付口径校准（{cid}）：{nt or '核对结构颗粒度与排版完整性'}")
                skill_bullets.append(f"创作颗粒度校准（{ck}）：{nt or '统一拆卡粒度与终稿合成表达规范'}")
            elif tgt in ("rubric_and_hook", "gates_and_dicts"):
                rubric_bullets_by_gate.setdefault(ck, []).append(f"边界反例严审（{cid}）：{nt or '须覆盖异常分支与反例证据，严禁臆造放行'}")
            elif tgt == "simplify_transitions_and_gates":
                skill_bullets.append(f"精简流转提示（{ck}）：{nt or '优先采用 put --batch 批量合并写卡以减少往返步骤'}")
            else:
                rubric_bullets_by_gate.setdefault(ck, []).append(f"专项优化要求（{cid}）：{nt or '按用户走查建议校准验收标准'}")
                if nt:
                    skill_bullets.append(f"用户专项建议（{ck}）：{nt}")

        if not rubric_bullets_by_gate and not skill_bullets:
            skill_bullets.append("常规巡检收敛：保持批量制卡前核对模板与上游锚点新鲜度")

        for gid_b, r_bullets in rubric_bullets_by_gate.items():
            r_rel = str((gates_by_id.get(gid_b) or {}).get("rubric") or "")
            if r_rel:
                rp = assert_within_fence(new_pkg_dir, new_pkg_dir / r_rel)
                up_r = _upsert_markdown_bullets(rp, "诊断校准补充", r_bullets, max_lines=38, style_mod=style_mod, label=r_rel)
                if up_r["applied"]:
                    applied_changes.append({"file": r_rel, "reason": f"依据 {gid_b} 走查与盲审信号收紧评分细则"})
                if up_r["dropped_bullets"]:
                    deferred_changes.append({
                        "file": r_rel,
                        "status": up_r["status"],
                        "line_cap": up_r["line_cap"],
                        "actual_lines": up_r["actual_lines"],
                        "reason": up_r["reason"],
                        "dropped_bullets": up_r["dropped_bullets"],
                    })

        std_sk_names = {_std_skill_name(cli_alias, s) for s in ("style", "mermaid", "obsidian", "usecase", "volume-git", "trial")} | {f"{cli_alias}-diagnose"}
        sk_cands = sorted((new_pkg_dir / "skills").glob("*/SKILL.md")) if (new_pkg_dir / "skills").is_dir() else []
        prim_sk = next((p for p in sk_cands if p.parent.name not in std_sk_names), (sk_cands[0] if sk_cands else None))
        if prim_sk is not None and skill_bullets:
            sk_rel = prim_sk.relative_to(new_pkg_dir).as_posix()
            up_sk = _upsert_markdown_bullets(prim_sk, "试车反馈校准", skill_bullets, max_lines=48, style_mod=style_mod, label=sk_rel)
            if up_sk["applied"]:
                applied_changes.append({"file": sk_rel, "reason": "依据 PARAM_FIX 轨迹与走查选项校准创作指引"})
            if up_sk["dropped_bullets"]:
                deferred_changes.append({
                    "file": sk_rel,
                    "status": up_sk["status"],
                    "line_cap": up_sk["line_cap"],
                    "actual_lines": up_sk["actual_lines"],
                    "reason": up_sk["reason"],
                    "dropped_bullets": up_sk["dropped_bullets"],
                })

        if (substrate_dir / "tool-catalog/usecase_store.py").is_file() and (tdiag.get("error_count", 0) > 0 or act_fb or rev_notes):
            rows_uc: List[str] = []
            for ec, cnt in list((tdiag.get("error_codes") or {}).items())[:3]:
                rows_uc.append(f"| `{ec}`（{cnt} 次） | 参数或状态未对齐契约 | 先调 `put --template` 或 `status` 按 `recovery_argv` 直通执行 |")
            for fb in act_fb[:3]:
                ch = str(fb.get("choice") or "E").upper()
                ck = str(fb.get("checkpoint") or gate_order[-1])
                nt = _clean_opt_text(fb.get("note") or fb.get("choice_label") or "走查校准", 56)
                rows_uc.append(f"| `{ck}` 选项 `{ch}` | {nt} | 按更新后的评分标准与创作技能逐项自检 |")
            if not rows_uc:
                rows_uc.append("| 盲审返修摩擦 | 边界条款或反例缺失 | 提审前对照门禁评分标准补齐正反例验收表 |")
            uc_md = (
                "# UC-90：诊断试车高频摩擦与走查避坑路书\n\n"
                "## 1. 适用场景与触发信号\n\n"
                f"汇总 `{target_domain}` 试车轨迹与人类评估点反馈沉淀的实操避坑清单。\n\n"
                "## 2. 高频损耗与直通对策\n\n"
                "| 信号来源 | 暴露问题 | 直通对策 |\n| :--- | :--- | :--- |\n"
                + "\n".join(rows_uc)
                + "\n\n## 3. 最短执行流水线与验收锚点\n\n"
                f"1. 开启分段交互试车：`./gewu.command {cli_alias} tool trial_drive start --scope <实例>`。\n"
                "2. 制卡过门后执行 `queue` 与 `answer` 完成评估点闭环。\n"
            )
            uc_norm = _format_and_assert_markdown(style_mod, uc_md, "usecases/UC-90-diag-remediation.md")
            p_uc = subprocess.run(
                [
                    sys.executable, "-I", "-X", "utf8", "-B", str(substrate_dir / "tool-catalog/usecase_store.py"),
                    "upsert", "--domain-dir", str(new_pkg_dir), "--id", "UC-90-diag-remediation",
                    "--title", "诊断试车高频摩擦与走查避坑路书", "--scenarios", "诊断试车避坑与门禁返修收敛",
                    "--tags", "诊断,避坑,门禁", "--by", actor, "--body-file", "-",
                ],
                input=uc_norm, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False,
            )
            if p_uc.returncode == 0:
                uc_rd = new_pkg_dir / "usecases/README.md"
                if uc_rd.is_file():
                    rd_t = uc_rd.read_text("utf-8").replace("# domain_pkg 实战路书索引", f"# {target_domain} 实战路书索引", 1)
                    atomic_write_text(uc_rd, _format_and_assert_markdown(style_mod, rd_t, "usecases/README.md"))
                applied_changes.append({"file": "usecases/UC-90-diag-remediation.md", "reason": "沉淀机器轨迹与走查反馈避坑路书"})

        _assert_no_symlinks_in_tree(new_pkg_dir, f"沙盘 G03-sandbox/{next_sb_id}/domain_pkg")
        new_cfg, new_rep = load_and_lint_domain(new_pkg_dir, require_full_cartridge=True)
        if not new_rep.ok:
            raise KernelError("E_OPTIMIZE_LINT_FAILED", "优化后沙盘契约检查未通过：" + "; ".join(new_rep.errors), extra={"lint_errors": new_rep.errors})
        _assert_target_binding(target_domain, new_cfg, context=f"优化沙盘 G03-sandbox/{next_sb_id}")
        tlint = linter_mod.lint_domain_tools_and_hooks(new_pkg_dir, run_help_probe=True)
        if not tlint["ok"]:
            raise KernelError("E_TOOL_LINT_FAILED", "优化后盒外工具 AST 检查未通过：" + "; ".join(tlint["errors"]), extra={"tool_lint_errors": tlint["errors"]})
        _assert_naming_clarity(runtime, new_pkg_dir, context=f"优化沙盘 G03-sandbox/{next_sb_id}")

        rt_manifest = inject_sealed_runtime(substrate_dir, new_pkg_dir, new_cfg)
        launcher = new_pkg_dir / "gewu"
        atomic_write_text(launcher, DOMAIN_LAUNCHER_STUB)
        os.chmod(launcher, 0o755)

        chg_lines = "\n".join(f"- `{c['file']}`：{c['reason']}" for c in applied_changes) or "- 已完成最新微内核与诊断套件同步"
        def_lines = "\n".join(
            f"- `{d['file']}`（{d['reason']}）：" + "；".join(_clean_opt_text(x, 72) for x in d["dropped_bullets"][:4])
            for d in deferred_changes
        )
        sb_def_sec = f"\n## 3. 待人工精简归并项\n\n{def_lines}\n" if deferred_changes else ""
        sb_readme = (
            f"# {target_domain} 优化沙盘草案（轮次 {next_sb_id}）\n\n"
            f"> [!abstract] 基于基准沙盘 `{base_sb_id or 'online'}` 的轨迹与人类评估点反馈定向演进产物。\n\n"
            "## 1. 输入信号汇总\n\n"
            f"- 扫描作用域：{', '.join(f'`{s}`' for s in sigs['scanned_scopes']) if sigs['scanned_scopes'] else '外部反馈输入'}\n"
            f"- 轨迹采样：`{tdiag['sampled_entries']}` 条（`PARAM_FIX` `{tdiag['param_fix_count']}` 次，门禁阻断 `{tdiag['delivery_gate_fail_count']}` 次，盲审返修 `{len(rev_notes)}` 条）\n"
            f"- 人类评估点反馈：共 `{sigs['feedback_total']}` 条（待优化项 `{len(act_fb)}` 条）\n\n"
            "## 2. 本轮契约与资产变更\n\n"
            f"{chg_lines}\n"
            + sb_def_sec
        )
        atomic_write_text(next_sb_dir / "README.md", _format_and_assert_markdown(style_mod, sb_readme, f"G03-sandbox/{next_sb_id}/README.md"))
        _write_sandbox_state(next_sb_dir, "ready", target_domain=target_domain)

        existing = store.scan_cards()
        mof_card = _pick_active_mof(existing, target_domain)
        if mof_card is not None and mof_card.meta.get("frozen_by_package"):
            fbp_o = str(mof_card.meta.get("frozen_by_package") or "").strip()
            if fbp_o != "GATE-G04":
                raise KernelError("E_CARD_FROZEN", f"议案卡片 {mof_card.id} 已被外部交付包 '{fbp_o}' 冻结，须先解冻后再演进", blame_ids=[mof_card.id])
            verify_kernel_admin_if_initialized(
                runtime.workspace_root,
                ipc_mode=bool(getattr(runtime, "_ipc_mode", False)),
                consume_once=True,
                domain_root=runtime.domain_root,
            )
            geng.reopen_revision("G04", by=actor, note=f"forge optimize sandbox {next_sb_id}")
            existing = store.scan_cards()
            mof_card = existing.get(mof_card.id)

        disc_id = next(f"gate-{i:04d}" for i in range(1, 10000) if f"gate-{i:04d}" not in existing)
        fb_bullets = "\n".join(
            f"- 评估点 `{f.get('checkpoint', gate_order[-1])}` · `{_clean_opt_text(f.get('card_id') or f.get('item_id') or '项', 24)}`：选择 `{f.get('choice', 'E')}`（{_clean_opt_text(f.get('note') or f.get('choice_label') or '建议优化', 72)}）"
            for f in act_fb[:8]
        ) or "- 本轮主要依据机器轨迹与盲审返修记录自动归因"
        disc_def_sec = f"\n## 4. 待人工精简归并项\n\n{def_lines}\n" if deferred_changes else ""
        disc_raw = (
            f"# {disc_id} · {target_domain} 诊断走查与轨迹归因（轮次 {next_sb_id}）\n\n"
            f"> [!abstract] 聚合 `trace-debug.jsonl`、盲审返修评语与 `diag-feedback.jsonl` 选择题走查结论，驱动沙盘 `G03-sandbox/{next_sb_id}` 演进。\n\n"
            "## 1. 机器摩擦与盲审信号\n\n"
            f"- 采样命令数：`{tdiag['sampled_entries']}`（`PARAM_FIX` 率 `{tdiag['param_fix_rate']}%`，错误码 `{len(tdiag['error_codes'])}` 类）\n"
            f"- 盲审打回记录：`{len(rev_notes)}` 条\n\n"
            "## 2. 人类评估点选择题与建议\n\n"
            f"{fb_bullets}\n\n"
            "## 3. 归因落盘明细\n\n"
            f"{chg_lines}\n"
            + disc_def_sec
        )
        disc_body = _format_and_assert_markdown(style_mod, disc_raw, f"G01-discussion/{disc_id}.md")

        sel_tools = sorted(p.name for p in (new_pkg_dir / "tools").glob("*.py")) if (new_pkg_dir / "tools").is_dir() else []
        sel_hooks = sorted(p.name for p in (new_pkg_dir / "hooks").glob("*.py")) if (new_pkg_dir / "hooks").is_dir() else []
        batch_forge: List[Dict[str, Any]] = [
            {
                "id": disc_id,
                "type": "discussion",
                "set": {"title": f"{target_domain} 诊断走查与轨迹归因（轮次 {next_sb_id}）", "category": "gate", "status": "converged", "target_domain": target_domain},
                "body": disc_body,
            }
        ]
        if mof_card is None:
            mof_id = next(f"mof-{i:04d}" for i in range(1, 10000) if f"mof-{i:04d}" not in existing)
            gflow = " --> ".join(f'{g}["{g}"]' for g in new_rep.gate_order)
            mof_raw = (
                f"# {mof_id} · {target_domain} 演进特性议案\n\n"
                f"> [!abstract] 存量域 `{target_domain}` 诊断优化演进特性议案。\n\n"
                "## 1. 阶段门禁拓扑\n\n"
                f"```mermaid\nflowchart LR\n    {gflow}\n```\n\n"
                "## 2. 关联讨论与沙盘双链\n\n"
                f"- 诊断归因：[[{disc_id}]]\n- 关联沙盘：[[G03-sandbox/{next_sb_id}/README]]\n"
            )
            batch_forge.append({
                "id": mof_id,
                "type": "mof",
                "set": {
                    "title": f"{target_domain} 演进特性议案",
                    "status": "linted",
                    "target_domain": target_domain,
                    "target_alias": cli_alias,
                    "template_family": "general-stage-gate",
                    "active_sandbox": next_sb_id,
                    "tools_selected": sel_tools,
                    "hooks_selected": sel_hooks,
                    "upstream_ids": [disc_id],
                },
                "body": _format_and_assert_markdown(style_mod, mof_raw, f"G02-mof/{mof_id}.md"),
            })
        else:
            mof_id = mof_card.id
            up_ids = list(dict.fromkeys([*(mof_card.meta.get("upstream_ids") or []), disc_id]))
            opt_line = f"- 诊断演进（轮次 {next_sb_id}）：[[{disc_id}]] 驱动沙盘 [[G03-sandbox/{next_sb_id}/README]]"
            new_mof_b = (mof_card.body.rstrip() + f"\n{opt_line}\n") if f"G03-sandbox/{next_sb_id}/README" not in mof_card.body else mof_card.body
            batch_forge.append({
                "id": mof_id,
                "type": "mof",
                "set": {
                    "status": "linted",
                    "active_sandbox": next_sb_id,
                    "tools_selected": sel_tools,
                    "hooks_selected": sel_hooks,
                    "upstream_ids": up_ids,
                },
                "body": _format_and_assert_markdown(style_mod, new_mof_b, f"G02-mof/{mof_id}.md"),
            })

        if is_overwrite:
            old_sb_swap = final_sb_dir.parent / f".sb-old-{next_sb_id}-{secrets.token_hex(3)}"
            _rename_with_retry(final_sb_dir, old_sb_swap)
            _rename_with_retry(next_sb_dir, final_sb_dir)
            swapped_overwrite = True

        store.put_batch(batch_forge, actor=actor)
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
            _cleanup_failed_sandbox(final_sb_dir, next_sb_dir, is_overwrite=is_overwrite, target_domain=target_domain, reason=str(exc))
        raise
    return {
        "base_sandbox_id": base_sb_id,
        "sandbox_id": next_sb_id,
        "cli_alias": cli_alias,
        "discussion_id": disc_id,
        "mof_id": mof_id,
        "rt_manifest": rt_manifest,
        "sigs": sigs,
        "optimization_status": "partial" if deferred_changes else "applied",
        "applied_changes": applied_changes,
        "deferred_changes": deferred_changes,
    }


def cmd_promote_pack(*, runtime: Any, argv: Sequence[str], stdin_text: str = "") -> Dict[str, Any]:
    allowed = {"--from", "--skill", "--pack-id", "--io-mode", "--version", "--sandbox", "--scope", "--keep-domain-skill", "--actor", "-h", "--help"}
    opts = _parse_opts(argv, allowed, "promote-pack")
    if opts.get("help") or opts.get("h"):
        return {"ok": True, "command": "promote-pack", "allowed_flags": sorted(allowed)}

    from_domain = str(opts.get("from") or "").strip()
    if not from_domain or not _DOMAIN_ID_RE.fullmatch(from_domain):
        raise KernelError("E_INVALID_DOMAIN_ID", f"promote-pack 须通过 --from 指定合法源业务域标识：{from_domain!r}")
    raw_skill = str(opts.get("skill") or "").strip()
    if not raw_skill or "/" in raw_skill or "\\" in raw_skill or ".." in raw_skill:
        raise KernelError("E_INVALID_SKILL_NAME", f"promote-pack 须通过 --skill 指定待晋升技能名：{raw_skill!r}")

    ws_root = runtime.workspace_root.resolve()
    substrate_dir = runtime.domain_root / "substrate"
    style_mod = _style_module(runtime.domain_root)
    linter_mod = _tool_linter_module(runtime.domain_root)

    online_dom = ws_root / from_domain
    is_sandbox_mode = bool(opts.get("sandbox")) or not online_dom.is_dir()
    sb_dir_prom: Optional[Path] = None
    forge_scope_prom = ""
    sb_id_prom = ""
    cm_prom: Any = None
    has_online_seal = False
    if is_sandbox_mode:
        forge_scope_prom = _forge_scope_for_target(from_domain, opts.get("scope"), runtime=runtime)
        _, _, scope_root = _open_forge_volume(runtime, forge_scope_prom, None)
        sb_id_prom = _latest_sandbox_id(scope_root, opts.get("sandbox"))
        sb_dir_prom = _resolve_sandbox_dir(scope_root, sb_id_prom)
        _verify_sandbox_provenance(scope_root, sb_dir_prom, sb_id_prom, from_domain)
        dom_dir = sb_dir_prom / "domain_pkg"
    else:
        verify_kernel_admin_if_initialized(
            runtime.workspace_root,
            ipc_mode=bool(getattr(runtime, "_ipc_mode", False)),
            domain_root=runtime.domain_root,
        )
        dom_dir = online_dom
        cm_p = ws_root / "GewuSpace/tools/_common.py"
        if cm_p.is_file() and not cm_p.is_symlink():
            cm_prom = _load_local_module("forge_prom_common", cm_p)
        seal_fp = ws_root / "GewuSpace/packages/seals" / f"{from_domain}.json"
        has_online_seal = seal_fp.is_file() and not seal_fp.is_symlink()
        if cm_prom is not None and has_online_seal and hasattr(cm_prom, "verify_domain_controlled_assets"):
            da_err = cm_prom.verify_domain_controlled_assets(ws_root, dom_dir, from_domain)
            if da_err is not None:
                raise KernelError(da_err[0], da_err[2], halt=True, extra={"tampered_files": da_err[1]})
            dfg_m = str((cm_prom.read_space_governance(ws_root) or {}).get("domain_files_guard") or "off").strip().lower() if hasattr(cm_prom, "read_space_governance") else "off"
            if dfg_m == "strict" or has_online_seal:
                bp_mod = _load_local_module("forge_prom_bp", runtime.domain_root / "workshop/blueprint_compiler.py")
                if not bp_mod.has_active_approved_sys_lease(ws_root, from_domain, cm=cm_prom):
                    raise KernelError(
                        "E_SYS_LEASE_REQUIRED",
                        f"线上已封存域 '{from_domain}' 执行 promote-pack 变更前须持有覆盖 '{from_domain}' 的已批准 SYS 工单，或传入 --sandbox 在沙盘内预演",
                        halt=True,
                    )
    if not (dom_dir / "DOMAIN.md").is_file() or dom_dir.is_symlink():
        raise KernelError("E_DOMAIN_NOT_FOUND", f"未找到源业务域目录或 DOMAIN.md：{from_domain}")
    _assert_no_symlinks_in_tree(dom_dir, f"源业务域 {from_domain}")

    dom_cfg, dom_rep = load_and_lint_domain(dom_dir, require_full_cartridge=True)
    if not dom_rep.ok:
        raise KernelError("E_CONTRACT_INVALID", f"源业务域契约校验未通过：{'; '.join(dom_rep.errors)}")
    cli_alias = str(dom_cfg["cli_alias"])

    cands_sk = [dom_dir / "skills" / raw_skill, dom_dir / "skills" / f"{cli_alias}-{raw_skill}"]
    sk_src = next((c for c in cands_sk if c.is_dir() and not c.is_symlink() and (c / "SKILL.md").is_file()), None)
    if sk_src is None:
        raise KernelError("E_SKILL_NOT_FOUND", f"未在 {from_domain}/skills/ 下找到技能 '{raw_skill}'")
    scripts_src = sk_src / "scripts"
    py_scripts = sorted(p for p in scripts_src.glob("*.py") if p.is_file() and not p.is_symlink()) if scripts_src.is_dir() else []
    if not py_scripts:
        raise KernelError("E_PACK_SCRIPTS_MISSING", f"待晋升技能 '{sk_src.name}' 缺少 scripts/*.py 可执行无状态脚本")

    default_pid = raw_skill[len(cli_alias) + 1 :] if raw_skill.startswith(f"{cli_alias}-") else (sk_src.name[len(cli_alias) + 1 :] if sk_src.name.startswith(f"{cli_alias}-") else raw_skill)
    pack_id = str(opts.get("pack_id") or default_pid).strip()
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,47}", pack_id):
        raise KernelError("E_INVALID_PACK_ID", f"非法共享技能包标识 {pack_id!r}（须匹配 ^[a-z][a-z0-9-]{{1,47}}$）")
    ver = str(opts.get("version") or "1.0.0").strip()

    io_mode = str(opts.get("io_mode") or "").strip()
    if not io_mode:
        combined_src = "\n".join(p.read_text("utf-8", errors="ignore") for p in py_scripts)
        if "resolve_workbench_dir" in combined_src:
            io_mode = "workbench_transform"
        elif "resolve_exports_dir" in combined_src and "write" in combined_src:
            io_mode = "export_only"
        elif any(tok in combined_src for tok in (".write_text(", ".write_bytes(", "atomic_write_sandbox(")):
            io_mode = "workbench_transform"
        else:
            io_mode = "read_only"
    if io_mode not in ("read_only", "workbench_transform", "export_only"):
        raise KernelError("E_INVALID_IO_MODE", f"非法 --io-mode {io_mode!r}（可选：read_only | workbench_transform | export_only）")

    with _safe_temp_dir(prefix=f"gw-prom-{pack_id}-") as tdir:
        if (substrate_dir / "tool-catalog/tool_sdk.py").is_file():
            shutil.copy2(substrate_dir / "tool-catalog/tool_sdk.py", Path(tdir) / "tool_sdk.py")
        stg_pack = Path(tdir) / pack_id
        (stg_pack / "scripts").mkdir(parents=True, exist_ok=True)
        for p in py_scripts:
            shutil.copy2(p, stg_pack / "scripts" / p.name)
        sk_txt = (sk_src / "SKILL.md").read_text("utf-8")
        sk_txt = re.sub(r"^name:\s*.+$", f"name: {pack_id}", sk_txt, count=1, flags=re.M)
        atomic_write_text(stg_pack / "SKILL.md", _format_and_assert_markdown(style_mod, sk_txt, f"packs/{pack_id}/SKILL.md"))
        if (sk_src / "PACK.yaml").is_file():
            shutil.copy2(sk_src / "PACK.yaml", stg_pack / "PACK.yaml")
        else:
            ep_lines = "\n".join(f'  {p.stem.replace("_", "-")}: "scripts/{p.name}"' for p in py_scripts)
            pack_yaml_txt = (
                f'pack_id: "{pack_id}"\n'
                f'version: "{ver}"\n'
                f'io_mode: "{io_mode}"\n'
                f"python_packages: []\n"
                f"entrypoints:\n{ep_lines}\n"
            )
            atomic_write_text(stg_pack / "PACK.yaml", pack_yaml_txt)

        plint = linter_mod.lint_pack_dir(stg_pack, run_help_probe=True)
        if not plint["ok"]:
            raise KernelError("E_TOOL_LINT_FAILED", f"晋升共享技能包 '{pack_id}' 无状态沙箱校验未通过：" + "; ".join(plint["errors"]))

        pack_files_sha16 = {
            fp.relative_to(stg_pack).as_posix(): sha256_16(fp.read_bytes())
            for fp in sorted(stg_pack.rglob("*"))
            if fp.is_file() and not fp.is_symlink()
        }

        dst_roots = (
            (sb_dir_prom / "promoted_packs",)
            if (is_sandbox_mode and sb_dir_prom is not None)
            else (substrate_dir / "pack-catalog", ws_root / "packs")
        )
        for dst_root in dst_roots:
            dst_root.mkdir(parents=True, exist_ok=True)
            if not is_sandbox_mode and dst_root == (ws_root / "packs") and (substrate_dir / "tool-catalog/tool_sdk.py").is_file():
                atomic_write_text(dst_root / "tool_sdk.py", (substrate_dir / "tool-catalog/tool_sdk.py").read_text("utf-8"))
            dst_p = dst_root / pack_id
            if dst_p.exists() and dst_p.is_symlink():
                raise KernelError("E_SYMLINK_REFUSED", f"目标技能包路径禁止符号链接：{dst_p.name}", halt=True)
            tmp_dst = Path(tempfile.mkdtemp(prefix=f".prom-{pack_id}-", dir=str(dst_root)))
            try:
                shutil.copytree(stg_pack, tmp_dst, dirs_exist_ok=True, symlinks=False)
                if dst_p.exists():
                    shutil.rmtree(dst_p)
                _rename_with_retry(tmp_dst, dst_p)
            finally:
                if tmp_dst.exists():
                    shutil.rmtree(tmp_dst, ignore_errors=True)

    # Update source domain DOMAIN.md uses_packs & remove promoted private skill unless --keep-domain-skill
    dmd_p = dom_dir / "DOMAIN.md"
    dmd_raw = dmd_p.read_text("utf-8").replace("\r\n", "\n")
    end_fm = dmd_raw.find("\n---\n", 4)
    fm_txt, body_txt = dmd_raw[4:end_fm], dmd_raw[end_fm + 5 :]
    cur_packs = list(dict.fromkeys([*(dom_cfg.get("uses_packs") or []), pack_id]))
    packs_line = "uses_packs: [" + ", ".join(f'"{x}"' for x in cur_packs) + "]"
    if re.search(r"^uses_packs\s*:", fm_txt, re.M):
        lines_fm: List[str] = []
        skip_list = False
        for ln in fm_txt.splitlines():
            if re.match(r"^uses_packs\s*:", ln):
                lines_fm.append(packs_line)
                skip_list = not ln.split(":", 1)[1].strip()
                continue
            if skip_list and ln.lstrip().startswith("- "):
                continue
            skip_list = False
            lines_fm.append(ln)
        fm_txt = "\n".join(lines_fm)
    else:
        fm_txt = fm_txt.rstrip() + "\n" + packs_line
    atomic_write_text(dmd_p, f"---\n{fm_txt.strip()}\n---\n{body_txt}")

    if not opts.get("keep_domain_skill"):
        rel_sk = f"skills/{sk_src.name}/SKILL.md"
        shutil.rmtree(sk_src)
        ag_p = dom_dir / "AGENTS.md"
        if ag_p.is_file() and not ag_p.is_symlink():
            ag_txt = ag_p.read_text("utf-8")
            if rel_sk in ag_txt:
                ag_txt = re.sub(rf"\[([^\]]+)\]\({re.escape(rel_sk)}\)", f"`packs/{pack_id}`", ag_txt)
                atomic_write_text(ag_p, _format_and_assert_markdown(style_mod, ag_txt, "AGENTS.md"))
        if not is_sandbox_mode:
            disc = ws_root / ".agents/skills"
            if disc.is_dir() and not _is_dir_link(disc):
                old_lk = disc / sk_src.name
                if _is_dir_link(old_lk):
                    _remove_dir_link(old_lk)
                pk_lk = disc / pack_id
                if not pk_lk.exists() and not _is_dir_link(pk_lk):
                    _create_dir_link(pk_lk, Path("../../packs") / pack_id, (ws_root / "packs" / pack_id).resolve())

    resealed_online = False
    if not is_sandbox_mode and has_online_seal and cm_prom is not None and hasattr(cm_prom, "write_domain_assets_seal"):
        cm_prom.write_domain_assets_seal(ws_root, dom_dir, from_domain)
        resealed_online = True

    return {
        "ok": True,
        "guard": "DELIVERY_GATE",
        "domain": "GewuForge",
        "scope": from_domain,
        "action": "promote-pack",
        "data": {
            "from_domain": from_domain,
            "promoted_skill": sk_src.name,
            "pack_id": pack_id,
            "version": ver,
            "io_mode": io_mode,
            "uses_packs": cur_packs,
            "sandbox_isolated": is_sandbox_mode,
            **({"sandbox_pack_uri": f"vol://GewuForge/{forge_scope_prom}/G03-sandbox/{sb_id_prom}/promoted_packs/{pack_id}"} if is_sandbox_mode else {}),
            **({"resealed_online_domain": True} if resealed_online else {}),
            "files": pack_files_sha16,
            "pack_sha16": sha256_16(json.dumps(pack_files_sha16, sort_keys=True)),
        },
        "capsule": {
            "tag": "[DELIVERY_GATE]",
            "summary": (
                f"已在沙盘隔离区将 {from_domain}/skills/{sk_src.name} 预演晋升为共享技能包 {pack_id}（io_mode={io_mode}，宿主零污染）"
                if is_sandbox_mode
                else f"已将 {from_domain}/skills/{sk_src.name} 晋升为共享无状态技能包 packs/{pack_id}（io_mode={io_mode}）并切换 uses_packs"
            ),
            "orbit_next": [f"./gewu.command {cli_alias} capabilities"],
        },
    }

